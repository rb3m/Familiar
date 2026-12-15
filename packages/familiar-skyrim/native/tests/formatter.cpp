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
        .stamina = {97.75f, 120.0f},
        .level = 9,
        .gold = 314,
        .in_combat = true,
        .game_hour = 13.25f,
        .dragon_souls = 3,
        .menus = {"Dialogue Menu", "Custom|Menu\r\n", "HUD Menu"},
        .cell = "Cell|name",
        .world = "Tamriel",
        .location = "\xc3\x89" "pervine\nGate",
        .position = {-12.5f, 0, 407.124f},
        .skills = {11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28},
    };

    bool ok = expect("connected", snapshot,
        "FORMAT|1\nSESSION|a b c \nSTATE|connected\n"
        "PLAYER|89.13|100.00|37.50|105.00|97.75|120.00|9|314|1|0|0|13.25|3.00\n"
        "MENUS|Dialogue Menu;Custom Menu  ;HUD Menu\n"
        "CELL|Cell name\nWORLD|Tamriel\nLOCATION|\xc3\x89" "pervine Gate\n"
        "POS|-12.50|0.00|407.12\n"
        "SKILLS|11.00|12.00|13.00|14.00|15.00|16.00|17.00|18.00|19.00"
        "|20.00|21.00|22.00|23.00|24.00|25.00|26.00|27.00|28.00\nEND\n");

    snapshot.interior = true;
    snapshot.sneaking = true;
    snapshot.menus.clear();
    snapshot.cell.clear();
    snapshot.location.clear();
    ok &= expect("interior with empty menus", snapshot,
        "FORMAT|1\nSESSION|a b c \nSTATE|connected\n"
        "PLAYER|89.13|100.00|37.50|105.00|97.75|120.00|9|314|1|1|1|13.25|3.00\n"
        "MENUS|\nPOS|-12.50|0.00|407.12\n"
        "SKILLS|11.00|12.00|13.00|14.00|15.00|16.00|17.00|18.00|19.00"
        "|20.00|21.00|22.00|23.00|24.00|25.00|26.00|27.00|28.00\nEND\n");

    snapshot.menus = {"Book Menu", "HUD Menu"};
    const std::string reading =
        "FORMAT|1\nSESSION|a b c \nSTATE|connected\n"
        "PLAYER|89.13|100.00|37.50|105.00|97.75|120.00|9|314|1|1|1|13.25|3.00\n"
        "MENUS|Book Menu;HUD Menu\nPOS|-12.50|0.00|407.12\n"
        "SKILLS|11.00|12.00|13.00|14.00|15.00|16.00|17.00|18.00|19.00"
        "|20.00|21.00|22.00|23.00|24.00|25.00|26.00|27.00|28.00\n";
    ok &= expect("open menu without an identified book", snapshot, reading + "END\n");

    snapshot.book = familiar::Book{
        .form_id = 0x1afdf,
        .title = "A|Book\r\n",
        .teaches = "spell:Fire|ball\r\n",
        .from_world = true,
        .text = "<p align=\"center\">A|Book\r\n<br>[pagebreak]",
    };
    ok &= expect("world book with sanitized fields", snapshot, reading +
        "BOOK|0001AFDF|A Book  |spell:Fire ball  |1\n"
        "BOOKTEXT|<p align=\"center\">A Book  <br>[pagebreak]\nEND\n");

    snapshot.book->teaches = "skill:Smithing";
    snapshot.book->from_world = false;
    snapshot.book->text.clear();
    ok &= expect("inventory skill book without text", snapshot,
        reading + "BOOK|0001AFDF|A Book  |skill:Smithing|0\nEND\n");

    snapshot.book->teaches.clear();
    const auto inventory_book = reading + "BOOK|0001AFDF|A Book  ||0\n";

    constexpr std::string_view multibyte = "\xf0\x9f\x93\x96";
    const std::string exact = std::string(4092, 'x') + std::string(multibyte);
    snapshot.book->text = exact + "y";
    ok &= expect("complete UTF-8 character at the limit", snapshot,
        inventory_book + "BOOKTEXT|" + exact + "\nEND\n");

    const std::string prefix(4093, 'x');
    snapshot.book->text = prefix + std::string(multibyte) + "y";
    ok &= expect("UTF-8 character crossing the limit", snapshot,
        inventory_book + "BOOKTEXT|" + prefix + "\nEND\n");

    snapshot.connected = false;
    snapshot.session = "next";
    ok &= expect("disconnected", snapshot, "FORMAT|1\nSESSION|next\nSTATE|disconnected\nEND\n");
    if (!ok) {
        return 1;
    }
    std::cout << "Formatter test passed (connected, interior, books, UTF-8 limit, disconnected).\n";
}
