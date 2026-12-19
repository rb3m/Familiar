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

struct Persuasion {
    std::uint64_t seq{};
    std::string npc_name;
    float delta{};
    std::int32_t disposition{};
    bool in_persuasion{};
};

struct Snapshot {
    std::string session;
    bool connected{};
    Pool health;
    Pool magicka;
    Pool fatigue;
    unsigned level{};
    std::int64_t gold{};
    bool in_combat{};
    bool sneaking{};
    bool interior{};
    float game_hour{};
    std::int32_t fame{};
    std::int32_t infamy{};
    std::int32_t bounty{};
    bool ready_to_level{};
    bool in_se_world{};
    bool over_encumbered{};
    bool riding_horse{};
    bool sleeping{};
    std::int32_t menu_mode{};
    std::vector<std::string> menus;
    std::string cell;
    std::string world;
    std::string region;
    std::array<float, 3> position{};
    // Strength, Intelligence, Willpower, Agility, Speed, Endurance, Personality, Luck.
    std::array<std::int32_t, 8> attributes{};
    // Armorer through Speechcraft, in Oblivion's actor value order.
    std::array<float, 21> skills{};
    std::uint32_t days_passed{};
    std::uint32_t oblivion_gates_shut{};
    std::uint32_t quests_completed{};
    std::uint32_t murders{};
    std::optional<Book> book;
    std::optional<Persuasion> persuasion;
};

// Truncates to ~1200 bytes on a UTF-8 character boundary.
std::string_view book_excerpt(std::string_view text);
std::string format_snapshot(const Snapshot& snapshot);

}  // namespace familiar
