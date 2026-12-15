#include "game.h"
#include "snapshot.h"

#include "skse64/PluginAPI.h"
#include "skse64/gamethreads.h"
#include "skse64_common/skse_version.h"

#include <ShlObj.h>
#include <process.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <filesystem>
#include <format>
#include <memory>
#include <mutex>
#include <optional>
#include <thread>
#include <utility>

namespace familiar {
namespace {

constexpr auto period = std::chrono::milliseconds(500);
constexpr auto folder = L"Data\\SKSE\\Plugins\\Familiar";
constexpr auto target = L"Data\\SKSE\\Plugins\\Familiar\\telemetry.txt";
constexpr auto temporary = L"Data\\SKSE\\Plugins\\Familiar\\telemetry.txt.tmp";
constexpr std::uint64_t game_loaded = 1;

// The low bit is the load state. The remaining bits identify the load attempt.
std::atomic<std::uint64_t> lifecycle{0};
std::atomic<bool> task_pending{false};
const SKSETaskInterface* task_interface{};
std::filesystem::path log_path;
std::uint64_t process_stamp{};

struct Sample {
    std::uint64_t lifecycle{};
    Snapshot snapshot;
};

std::mutex sample_mutex;
std::optional<Sample> completed_sample;

void enter_main_menu() noexcept
{
    lifecycle.fetch_and(~game_loaded);
}

void begin_session(bool loaded) noexcept
{
    auto previous = lifecycle.load();
    do {
        const auto next = ((previous & ~game_loaded) + 2) | (loaded ? game_loaded : 0);
        if (lifecycle.compare_exchange_weak(previous, next)) {
            return;
        }
    } while (true);
}

void initialize_log()
{
    wchar_t documents[MAX_PATH];
    if (FAILED(SHGetFolderPathW(nullptr, CSIDL_PERSONAL, nullptr, SHGFP_TYPE_CURRENT, documents))) {
        log_error("Could not find the SKSE log directory");
        return;
    }
    auto directory = std::filesystem::path(documents) / L"My Games" / L"Skyrim Special Edition" / L"SKSE";
    std::error_code error;
    std::filesystem::create_directories(directory, error);
    if (error) {
        log_error("Could not create the SKSE log directory", error.value());
        return;
    }
    log_path = directory / L"FamiliarTelemetry.log";
}

// Zero means written successfully or superseded by a newer lifecycle state.
DWORD publish(const Sample& sample)
{
    const auto text = format_snapshot(sample.snapshot);
    if (!CreateDirectoryW(folder, nullptr) && GetLastError() != ERROR_ALREADY_EXISTS) {
        return GetLastError();
    }

    HANDLE file = CreateFileW(temporary, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                              FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) {
        return GetLastError();
    }

    const auto size = static_cast<DWORD>(text.size());
    DWORD written = 0;
    DWORD error = ERROR_SUCCESS;
    if (!WriteFile(file, text.data(), size, &written, nullptr)) {
        error = GetLastError();
    } else if (written != size) {
        error = ERROR_WRITE_FAULT;
    }
    if (!CloseHandle(file) && error == ERROR_SUCCESS) {
        error = GetLastError();
    }

    // A load may have started while this sample was being written to the temporary file.
    if (error == ERROR_SUCCESS && lifecycle.load() == sample.lifecycle) {
        if (MoveFileExW(temporary, target, MOVEFILE_REPLACE_EXISTING)) {
            return ERROR_SUCCESS;
        }
        error = GetLastError();
    }
    DeleteFileW(temporary);
    return error;
}

class ReadTask final : public TaskDelegate {
public:
    void Run() noexcept override
    {
        try {
            Sample sample;
            sample.lifecycle = lifecycle.load();
            if ((sample.lifecycle & game_loaded) == 0) {
                return;
            }
            observe_menus(enter_main_menu);
            read_game(sample.snapshot);
            std::lock_guard lock(sample_mutex);
            completed_sample = std::move(sample);
        } catch (...) {
            log_error("Could not read game telemetry");
        }
    }

    void Dispose() noexcept override
    {
        delete this;
        task_pending.store(false);
    }
};

void queue_read()
{
    if (task_pending.exchange(true)) {
        return;
    }
    try {
        auto task = std::make_unique<ReadTask>();
        task_interface->AddTask(task.get());
        task.release();
    } catch (...) {
        task_pending.store(false);
        throw;
    }
}

std::optional<Sample> next_sample(std::optional<std::uint64_t> last_published)
{
    std::optional<Sample> sample;
    {
        std::lock_guard lock(sample_mutex);
        sample.swap(completed_sample);
    }
    const auto state = lifecycle.load();
    if ((state & game_loaded) != 0) {
        queue_read();
        if (sample && sample->lifecycle == state) {
            return sample;
        }
        if (last_published == state) {
            return std::nullopt;
        }
    }
    return Sample{.lifecycle = state};
}

unsigned __stdcall worker(void*) noexcept
{
    using Clock = std::chrono::steady_clock;
    std::optional<std::uint64_t> last_published;
    DWORD last_error = ERROR_SUCCESS;
    auto next_tick = Clock::now();
    for (;;) {
        try {
            auto sample = next_sample(last_published);
            if (sample) {
                sample->snapshot.session = std::format("{:x}-{:x}-{:x}", process_stamp,
                                                       GetCurrentProcessId(), sample->lifecycle >> 1);
                const DWORD error = publish(*sample);
                if (error == ERROR_SUCCESS) {
                    last_published = sample->lifecycle;
                } else if (last_error != error) {
                    log_error("Could not write telemetry.txt", error);
                }
                last_error = error;
            }
        } catch (...) {
            log_error("Telemetry worker caught an exception");
        }
        next_tick += period;
        next_tick = std::max(next_tick, Clock::now());
        std::this_thread::sleep_until(next_tick);
    }
}

void start_worker() noexcept
{
    // SKSE keeps a successfully loaded plugin resident for the lifetime of the process.
    const auto thread = _beginthreadex(nullptr, 0, worker, nullptr, 0, nullptr);
    if (thread == 0) {
        log_error("Could not start the telemetry worker");
        return;
    }
    CloseHandle(reinterpret_cast<HANDLE>(thread));
}

void on_skse_message(SKSEMessagingInterface::Message* message) noexcept
{
    try {
        switch (message->type) {
        case SKSEMessagingInterface::kMessage_PostLoad:
            start_worker();
            break;
        case SKSEMessagingInterface::kMessage_DataLoaded:
        case SKSEMessagingInterface::kMessage_InputLoaded:
            observe_menus(enter_main_menu);
            break;
        case SKSEMessagingInterface::kMessage_PreLoadGame:
            begin_session(false);
            break;
        case SKSEMessagingInterface::kMessage_PostLoadGame:
            // SKSE encodes the bool result in the pointer itself.
            if (message->data != nullptr) {
                lifecycle.fetch_or(game_loaded);
            } else {
                enter_main_menu();
            }
            break;
        case SKSEMessagingInterface::kMessage_NewGame:
            begin_session(true);
            break;
        }
    } catch (...) {
        log_error("Could not handle an SKSE lifecycle message");
    }
}

}  // namespace

void log_error(const char* message, unsigned long error) noexcept
{
    char line[256];
    const int length = error == 0 ? std::snprintf(line, sizeof(line), "%s\n", message)
                                  : std::snprintf(line, sizeof(line), "%s (Win32 %lu)\n", message, error);
    OutputDebugStringA(line);
    if (log_path.empty() || length <= 0 || length >= sizeof(line)) {
        return;
    }
    const auto log = CreateFileW(log_path.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                 nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (log != INVALID_HANDLE_VALUE) {
        DWORD written;
        WriteFile(log, line, static_cast<DWORD>(length), &written, nullptr);
        CloseHandle(log);
    }
}

}  // namespace familiar

extern "C" {

__declspec(dllexport) SKSEPluginVersionData SKSEPlugin_Version{
    .dataVersion = SKSEPluginVersionData::kVersion,
    .pluginVersion = 1,
    .name = "FamiliarTelemetry",
    .author = "Familiar",
    .compatibleVersions = {RUNTIME_VERSION_1_7_104, 0},
    .seVersionRequired = PACKED_SKSE_VERSION,
};

__declspec(dllexport) bool SKSEPlugin_Load(const SKSEInterface* skse) noexcept
{
    using namespace familiar;
    try {
        initialize_log();
        if (!skse || skse->isEditor || skse->runtimeVersion != RUNTIME_VERSION_1_7_104) {
            log_error("FamiliarTelemetry requires Skyrim SE runtime 1.7.104");
            return false;
        }

        const auto* messaging = static_cast<const SKSEMessagingInterface*>(
            skse->QueryInterface(kInterface_Messaging));
        task_interface = static_cast<const SKSETaskInterface*>(skse->QueryInterface(kInterface_Task));
        if (!messaging || messaging->interfaceVersion < SKSEMessagingInterface::kInterfaceVersion ||
            !task_interface || task_interface->interfaceVersion < SKSETaskInterface::kInterfaceVersion) {
            log_error("Required SKSE messaging or task interface is unavailable");
            return false;
        }

        FILETIME time;
        GetSystemTimeAsFileTime(&time);
        process_stamp = (std::uint64_t{time.dwHighDateTime} << 32) | time.dwLowDateTime;
        initialize_book_telemetry(skse->runtimeVersion);
        if (!messaging->RegisterListener(skse->GetPluginHandle(), "SKSE", on_skse_message)) {
            log_error("Could not register the SKSE message listener");
            return false;
        }
        return true;
    } catch (...) {
        log_error("FamiliarTelemetry initialization failed");
        return false;
    }
}

}  // extern "C"
