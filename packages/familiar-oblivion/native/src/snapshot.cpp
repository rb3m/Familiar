#include "snapshot.h"

#include <cmath>
#include <iomanip>
#include <locale>
#include <sstream>
#include <string_view>

namespace familiar {
namespace {

void write_text(std::ostream& out, std::string_view value, bool strip_semicolon = false)
{
    for (char ch : value) {
        const bool reserved = ch == '|' || ch == '\r' || ch == '\n' || (strip_semicolon && ch == ';');
        out.put(reserved ? ' ' : ch);
    }
}

void write_float(std::ostream& out, float value)
{
    // A non-finite engine value cannot be represented as a decimal.
    out << (std::isfinite(value) ? value : 0.0f);
}

void write_float_field(std::ostream& out, float value)
{
    out << '|';
    write_float(out, value);
}

void write_text_record(std::ostream& out, std::string_view record, std::string_view value)
{
    out << record << '|';
    write_text(out, value);
    out << '\n';
}

void write_player(std::ostream& out, const Snapshot& snapshot)
{
    out << "PLAYER";
    for (const auto& pool : {snapshot.health, snapshot.magicka, snapshot.fatigue}) {
        write_float_field(out, pool.current);
        write_float_field(out, pool.maximum);
    }
    out << '|' << snapshot.level << '|' << snapshot.gold
        << '|' << snapshot.in_combat << '|' << snapshot.sneaking << '|' << snapshot.interior;
    write_float_field(out, snapshot.game_hour);
    out << '|' << snapshot.fame << '|' << snapshot.infamy << '|' << snapshot.bounty
        << '|' << snapshot.ready_to_level << '|' << snapshot.in_se_world
        << '|' << snapshot.over_encumbered << '|' << snapshot.riding_horse
        << '|' << snapshot.sleeping << '\n';
}

void write_menus(std::ostream& out, const Snapshot& snapshot)
{
    out << "MENUS|" << snapshot.menu_mode << '|';
    bool first = true;
    for (const auto& menu : snapshot.menus) {
        if (!first) {
            out << ';';
        }
        write_text(out, menu, true);
        first = false;
    }
    out << '\n';
}

}  // namespace

std::string format_snapshot(const Snapshot& snapshot)
{
    std::ostringstream out;
    out.imbue(std::locale::classic());
    out << std::fixed << std::setprecision(2);
    out << "FORMAT|1\nSESSION|";
    write_text(out, snapshot.session);
    if (!snapshot.connected) {
        out << "\nSTATE|disconnected\nEND\n";
        return out.str();
    }

    out << "\nSTATE|connected\n";
    write_player(out, snapshot);
    write_menus(out, snapshot);
    write_text_record(out, "CELL", snapshot.cell);
    write_text_record(out, "WORLD", snapshot.world);
    write_text_record(out, "REGION", snapshot.region);

    out << "POS";
    for (float coordinate : snapshot.position) {
        write_float_field(out, coordinate);
    }
    out << "\nATTRIBUTES";
    for (auto attribute : snapshot.attributes) {
        out << '|' << attribute;
    }
    out << "\nSKILLS";
    for (float skill : snapshot.skills) {
        write_float_field(out, skill);
    }
    out << "\nSTATS|" << snapshot.days_passed << '|' << snapshot.oblivion_gates_shut << '|' << snapshot.quests_completed
        << '|' << snapshot.murders << "\nEND\n";
    return out.str();
}

}  // namespace familiar
