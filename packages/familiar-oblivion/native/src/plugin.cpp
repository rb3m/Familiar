#include "game.h"
#include "snapshot.h"

#include <OBSE/OBSE.h>
#include <RE/Oblivion.h>
#include <UE/UnrealGlobal.h>

#include <windows.h>

// wingdi.h defines ERROR as 0, which breaks REX::ERROR.
#undef ERROR

#include <atomic>
#include <chrono>
#include <filesystem>
#include <format>
#include <mutex>
#include <string>
#include <thread>

namespace familiar {
namespace {

constexpr auto period = std::chrono::milliseconds(500);

std::filesystem::path telemetry_dir;
std::uint64_t process_stamp{};
std::uint64_t session_counter{};
bool was_connected = false;
std::atomic<bool> task_pending{false};
DWORD last_error = ERROR_SUCCESS;

std::string session_id()
{
    return std::format("{:x}-{:x}-{:x}", process_stamp, GetCurrentProcessId(), session_counter);
}

// The DLL lives in OBSE/Plugins, so the output never depends on the working directory.
std::filesystem::path locate_telemetry_dir()
{
    HMODULE module{};
    const auto flags = GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT;
    if (!GetModuleHandleExW(flags, reinterpret_cast<LPCWSTR>(&locate_telemetry_dir), &module)) {
        return {};
    }
    wchar_t path[MAX_PATH];
    const DWORD length = GetModuleFileNameW(module, path, MAX_PATH);
    if (length == 0 || length >= MAX_PATH) {
        return {};
    }
    return std::filesystem::path(path).parent_path() / L"Familiar";
}

// Zero means written successfully.
DWORD publish(const Snapshot& snapshot)
{
    const auto text = format_snapshot(snapshot);
    const auto target = telemetry_dir / L"telemetry.txt";
    const auto temporary = telemetry_dir / L"telemetry.txt.tmp";
    if (!CreateDirectoryW(telemetry_dir.c_str(), nullptr) && GetLastError() != ERROR_ALREADY_EXISTS) {
        return GetLastError();
    }

    HANDLE file = CreateFileW(temporary.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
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

    if (error == ERROR_SUCCESS && MoveFileExW(temporary.c_str(), target.c_str(), MOVEFILE_REPLACE_EXISTING)) {
        return ERROR_SUCCESS;
    }
    if (error == ERROR_SUCCESS) {
        error = GetLastError();
    }
    DeleteFileW(temporary.c_str());
    return error;
}

void write_snapshot(Snapshot& snapshot)
{
    snapshot.session = session_id();
    const DWORD error = publish(snapshot);
    if (error != ERROR_SUCCESS && error != last_error) {
        REX::ERROR("Could not write telemetry.txt (Win32 {})", error);
    }
    last_error = error;
}

void write_disconnected()
{
    Snapshot snapshot;
    write_snapshot(snapshot);
}

void sample_on_game_thread()
{
    Snapshot snapshot;
    if (!read_game(snapshot)) {
        snapshot = Snapshot{};
    }
    if (snapshot.connected && !was_connected) {
        ++session_counter;
    }
    was_connected = snapshot.connected;
    write_snapshot(snapshot);
}

void start_poller()
{
    REX::INFO("Starting UE GameThread telemetry poller");
    std::thread([]() {
        for (;;) {
            std::this_thread::sleep_for(period);
            bool expected = false;
            if (!task_pending.compare_exchange_strong(expected, true)) {
                continue;
            }
            const bool queued = UE::AsyncTask(UE::ENamedThreads::GameThread, []() {
                try {
                    sample_on_game_thread();
                } catch (...) {
                    REX::ERROR("Telemetry sampling threw an exception");
                }
                task_pending.store(false);
            });
            if (!queued) {
                task_pending.store(false);
            }
        }
    }).detach();
}

void OBSEAPI on_message(OBSE::MessagingInterface::Message* message)
{
    static std::once_flag poller_started;
    if (!message || (message->type != OBSE::MessagingInterface::kPostLoad &&
                     message->type != OBSE::MessagingInterface::kPostPostLoad &&
                     message->type != OBSE::MessagingInterface::kDataLoaded)) {
        return;
    }
    try {
        // Written before any save loads so a probe sees the plugin on the title screen.
        write_disconnected();
        install_hooks();
        std::call_once(poller_started, start_poller);
    } catch (...) {
        REX::ERROR("Could not handle an OBSE lifecycle message");
    }
}

}  // namespace
}  // namespace familiar

OBSE_PLUGIN_VERSION = []() noexcept {
    OBSE::PluginVersionData version{};
    version.PluginVersion({1, 0, 0, 0});
    version.PluginName("FamiliarTelemetry");
    version.AuthorName("Familiar");
    version.UsesAddressLibrary(true);
    version.IsLayoutDependent(true);
    version.CompatibleVersions({OBSE::RUNTIME_LATEST});
    return version;
}();

OBSE_PLUGIN_LOAD(const OBSE::LoadInterface* a_obse)
{
    using namespace familiar;
    OBSE::Init(a_obse);

    telemetry_dir = locate_telemetry_dir();
    if (telemetry_dir.empty()) {
        REX::ERROR("Could not locate the plugin directory");
        return false;
    }
    FILETIME time;
    GetSystemTimeAsFileTime(&time);
    process_stamp = (std::uint64_t{time.dwHighDateTime} << 32) | time.dwLowDateTime;

    const auto* messaging = OBSE::GetMessagingInterface();
    if (!messaging || !messaging->RegisterListener(on_message)) {
        REX::ERROR("Could not register the OBSE message listener");
        return false;
    }
    return true;
}
