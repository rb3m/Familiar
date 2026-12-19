#include "snapshot.h"

#include <iostream>
#include <locale>
#include <string_view>

namespace {

class CommaDecimal : public std::numpunct<char> {
    char do_decimal_point() const override { return ','; }
};

bool expect(std::string_view test, const familiar::Snapshot& snapshot, std::string_view expected)
{
    const auto actual = familiar::format_snapshot(snapshot);
    if (actual == expected) {
        return true;
    }
    std::cerr << test << " failed\nExpected:\n" << expected << "Actual:\n" << actual;
    return false;
}

}  // namespace

int main()
{
    std::locale::global(std::locale(std::locale::classic(), new CommaDecimal));
    familiar::Snapshot snapshot{
        .session = "a|b\nc\r",
        .connected = true,
        .health = {89.126f, 100.0f},
        .magicka = {37.5f, 105.0f},
        .fatigue = {97.75f, 120.0f},
        .level = 9,
        .gold = 314,
        .in_combat = true,
        .game_hour = 13.25f,
        .fame = 12,
        .infamy = 3,
        .bounty = 40,
        .ready_to_level = true,
        .riding_horse = true,
        .menu_mode = 1007,
        .menus = {"Dialogue Menu", "Custom;|Menu\r\n", "HUD Menu"},
        .cell = "Cell|name",
        .world = "Tamriel",
        .region = "Colovian\nHighlands",
        .position = {-12.5f, 0, 407.124f},
        .attributes = {40, 41, 42, 43, 44, 45, 46, 47},
        .skills = {11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31},
        .days_passed = 57,
        .oblivion_gates_shut = 2,
        .quests_completed = 14,
        .murders = 1,
    };

    const std::string header = "FORMAT|1\nSESSION|a b c \nSTATE|connected\n";
    const std::string tail =
        "POS|-12.50|0.00|407.12\n"
        "ATTRIBUTES|40|41|42|43|44|45|46|47\n"
        "SKILLS|11.00|12.00|13.00|14.00|15.00|16.00|17.00|18.00|19.00|20.00|21.00"
        "|22.00|23.00|24.00|25.00|26.00|27.00|28.00|29.00|30.00|31.00\n"
        "STATS|57|2|14|1\nEND\n";

    bool ok = expect("connected", snapshot, header +
        "PLAYER|89.13|100.00|37.50|105.00|97.75|120.00|9|314|1|0|0|13.25|12|3|40|1|0|0|1|0\n"
        "MENUS|1007|Dialogue Menu;Custom  Menu  ;HUD Menu\n"
        "CELL|Cell name\nWORLD|Tamriel\nREGION|Colovian Highlands\n" + tail);

    snapshot.interior = true;
    snapshot.sneaking = true;
    snapshot.over_encumbered = true;
    snapshot.sleeping = true;
    snapshot.in_se_world = true;
    snapshot.menu_mode = 0;
    snapshot.menus.clear();
    snapshot.cell.clear();
    snapshot.world.clear();
    snapshot.region.clear();
    ok &= expect("interior with empty names", snapshot, header +
        "PLAYER|89.13|100.00|37.50|105.00|97.75|120.00|9|314|1|1|1|13.25|12|3|40|1|1|1|1|1\n"
        "MENUS|0|\nCELL|\nWORLD|\nREGION|\n" + tail);

    const std::string long_text = std::string(1199, 'a') + "\xC3\xA9" + "tail";
    snapshot.book = familiar::Book{
        .form_id = 0x000A1B2C,
        .title = "Real|Barenziah\n",
        .teaches = "speechcraft",
        .from_world = true,
        .text = "Line one\r\nLine|two",
    };
    snapshot.persuasion = familiar::Persuasion{
        .seq = 3, .npc_name = "Bob|the\nNPC", .delta = -2.5f, .disposition = 47.0f, .in_persuasion = true};
    const std::string tail_start = tail.substr(0, tail.size() - 4);
    ok &= expect("book and persuasion", snapshot, header +
        "PLAYER|89.13|100.00|37.50|105.00|97.75|120.00|9|314|1|1|1|13.25|12|3|40|1|1|1|1|1\n"
        "MENUS|0|\nCELL|\nWORLD|\nREGION|\n" + tail_start +
        "BOOK|000A1B2C|Real Barenziah |speechcraft|1\n"
        "BOOKTEXT|Line one  Line two\n"
        "PERSUASION|3|Bob the NPC|-2.50|47.00|1\nEND\n");

    snapshot.book->teaches.clear();
    snapshot.book->from_world = false;
    snapshot.book->text = long_text;
    snapshot.persuasion.reset();
    ok &= expect("book excerpt cuts on a character boundary", snapshot, header +
        "PLAYER|89.13|100.00|37.50|105.00|97.75|120.00|9|314|1|1|1|13.25|12|3|40|1|1|1|1|1\n"
        "MENUS|0|\nCELL|\nWORLD|\nREGION|\n" + tail_start +
        "BOOK|000A1B2C|Real Barenziah ||0\n"
        "BOOKTEXT|" + std::string(1199, 'a') + "\nEND\n");

    snapshot.connected = false;
    snapshot.session = "next";
    ok &= expect("disconnected", snapshot, "FORMAT|1\nSESSION|next\nSTATE|disconnected\nEND\n");
    if (!ok) {
        return 1;
    }
    std::cout << "Formatter test passed (connected, interior, book, persuasion, disconnected).\n";
}
