#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace familiar {

struct Pool {
    float current{};
    float maximum{};
};

struct Book {
    std::uint32_t form_id{};
    std::string title;
    std::string teaches;
    bool from_world{};
    std::string text;
};

struct Snapshot {
    std::string session;
    bool connected{};
    Pool health;
    Pool magicka;
    Pool stamina;
    unsigned level{};
    std::int64_t gold{};
    bool in_combat{};
    bool sneaking{};
    bool interior{};
    float game_hour{};
    float dragon_souls{};
    std::vector<std::string> menus;
    std::string cell;
    std::string world;
    std::string location;
    std::array<float, 3> position{};
    // OneHanded through Enchanting, in Skyrim's actor value order.
    std::array<float, 18> skills{};
    std::optional<Book> book;
};

std::string_view book_excerpt(std::string_view text);
std::string format_snapshot(const Snapshot& snapshot);

}  // namespace familiar
