#pragma once

#include <cstdint>
#include <fstream>

namespace familiar {

class AddressLibrary {
public:
    explicit AddressLibrary(std::uint32_t runtime_version);
    // Zero means the file or the requested entry is unavailable.
    std::uint32_t rva(std::uint32_t id);

private:
    std::ifstream file_;
    std::uint32_t count_{};
};

}  // namespace familiar
