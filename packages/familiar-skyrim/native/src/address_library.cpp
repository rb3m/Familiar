#include "address_library.h"

#include "skse64_common/skse_version.h"

#include <Windows.h>

#include <array>
#include <filesystem>
#include <format>

namespace familiar {
namespace {

struct Header {
    std::uint32_t format;
    std::array<std::uint32_t, 4> version;
    std::array<char, 64> module;
    std::uint32_t pointer_size;
    std::uint32_t reserved;
    std::uint32_t count;
};
static_assert(sizeof(Header) == 0x60);

}  // namespace

AddressLibrary::AddressLibrary(std::uint32_t runtime_version)
{
    const std::array version{
        GET_EXE_VERSION_MAJOR(runtime_version), GET_EXE_VERSION_MINOR(runtime_version),
        GET_EXE_VERSION_BUILD(runtime_version), GET_EXE_VERSION_SUB(runtime_version),
    };
    std::wstring executable(32768, L'\0');
    const auto length = GetModuleFileNameW(nullptr, executable.data(),
                                           static_cast<DWORD>(executable.size()));
    if (length == 0 || length == executable.size()) {
        return;
    }
    executable.resize(length);
    const auto filename = std::format(L"versionlib-{}-{}-{}-0.bin", version[0], version[1], version[2]);
    const auto directory = std::filesystem::path(executable).parent_path();
    file_.open(directory / L"Data" / L"SKSE" / L"Plugins" / filename,
               std::ios::binary | std::ios::ate);
    if (!file_) {
        return;
    }

    const auto size = file_.tellg();
    Header header{};
    constexpr std::array<char, 64> module{'S', 'k', 'y', 'r', 'i', 'm', 'S', 'E', '.', 'e', 'x', 'e'};
    if (!file_.seekg(0).read(reinterpret_cast<char*>(&header), sizeof(header)) ||
        header.format != 5 || header.version != version || header.module != module ||
        header.pointer_size != 8 ||
        size != std::streampos(sizeof(Header) + std::uint64_t{header.count} * sizeof(std::uint32_t))) {
        return;
    }
    count_ = header.count;
}

std::uint32_t AddressLibrary::rva(std::uint32_t id)
{
    if (id >= count_) {
        return 0;
    }
    std::uint32_t offset{};
    const auto entry = sizeof(Header) + std::uint64_t{id} * sizeof(offset);
    if (!file_.seekg(entry).read(reinterpret_cast<char*>(&offset), sizeof(offset))) {
        return 0;
    }
    return offset;
}

}  // namespace familiar
