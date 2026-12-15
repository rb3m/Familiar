#include "snapshot.h"

#include <cmath>
#include <format>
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

std::string_view book_excerpt(std::string_view text)
{
    constexpr std::size_t max_bytes = 4096;
    if (text.size() <= max_bytes) {
        return text;
    }
    auto end = max_bytes;
    // If the first excluded byte is a continuation, omit its whole character.
    while (end > 0 && (static_cast<unsigned char>(text[end]) & 0xc0) == 0x80) {
        --end;
    }
    return text.substr(0, end);
}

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
    out << '\n';
    if (snapshot.book) {
        const auto& book = *snapshot.book;
        out << "BOOK|" << std::format("{:08X}", book.form_id) << '|';
        write_text(out, book.title);
        out << '|';
        write_text(out, book.teaches);
        out << '|' << book.from_world << '\n';
        write_name_record(out, "BOOKTEXT", book_excerpt(book.text));
    }
    out << "END\n";
    return out.str();
}

}  // namespace familiar
