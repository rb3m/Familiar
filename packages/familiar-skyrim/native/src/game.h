#pragma once

#include <cstdint>

namespace familiar {

struct Snapshot;

void observe_menus(void (*on_main_menu)() noexcept);
void initialize_book_telemetry(std::uint32_t runtime_version) noexcept;
void read_game(Snapshot& snapshot);
void log_error(const char* message, unsigned long error = 0) noexcept;

}  // namespace familiar
