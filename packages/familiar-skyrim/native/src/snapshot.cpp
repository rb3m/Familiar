#include "snapshot.h"

#include <cmath>
#include <iomanip>
#include <locale>
#include <sstream>
#include <string_view>

namespace familiar {
namespace {

void write_text(std::ostream& out, std::string_view value)
{
    for (char ch : value) {
        out.put(ch == '|' || ch == '\r' || ch == '\n' ? ' ' : ch);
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

void write_name_record(std::ostream& out, std::string_view record, std::string_view value)
{
    if (value.empty()) {
        return;
    }
    out << record << '|';
    write_text(out, value);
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

    out << "\nSTATE|connected\nPLAYER";
    for (const auto& pool : {snapshot.health, snapshot.magicka, snapshot.stamina}) {
        write_float_field(out, pool.current);
        write_float_field(out, pool.maximum);
    }
    out << '|' << snapshot.level << '|' << snapshot.gold
        << '|' << snapshot.in_combat << '|' << snapshot.sneaking << '|' << snapshot.interior;
    write_float_field(out, snapshot.game_hour);
    write_float_field(out, snapshot.dragon_souls);

    out << "\nMENUS|";
    bool first = true;
    for (const auto& menu : snapshot.menus) {
        if (!first) {
            out << ';';
        }
        write_text(out, menu);
        first = false;
    }
    out << '\n';
    write_name_record(out, "CELL", snapshot.cell);
    if (!snapshot.interior) {
        write_name_record(out, "WORLD", snapshot.world);
    }
    write_name_record(out, "LOCATION", snapshot.location);

    out << "POS";
    for (float coordinate : snapshot.position) {
        write_float_field(out, coordinate);
    }
    out << "\nSKILLS";
    for (float skill : snapshot.skills) {
        write_float_field(out, skill);
    }
    out << "\nEND\n";
    return out.str();
}

}  // namespace familiar
