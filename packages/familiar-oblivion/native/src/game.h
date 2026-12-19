#pragma once

namespace familiar {

struct Snapshot;

// Fills a connected snapshot from the live game. Returns false (leaving the snapshot
// untouched) while the player or the world is not available, e.g. during a load.
// Must run on the game's main thread.
// Installs the book and disposition vtable hooks. Safe to call more than once; failures are
// logged and never thrown.
void install_hooks();

bool read_game(Snapshot& snapshot);

}  // namespace familiar
