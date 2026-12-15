# Familiar Skyrim telemetry

`FamiliarTelemetry.dll` targets Skyrim Special Edition **Steam runtime 1.7.104**
with **SKSE64 2.3.1**. Install the DLL in the game's `Data/SKSE/Plugins/`
directory and launch Skyrim through SKSE.

## Linux build

Install Python 3.12+, Git, CMake 3.24+, Ninja, LLVM (`clang-cl`, `lld-link`,
`llvm-lib`, `llvm-rc`, and `llvm-mt`), and 64-bit Wine. Use xwin to splat the
x86-64 MSVC CRT and Windows SDK to `~/.local/share/xwin`, or pass `--xwin DIR`.

From the repository root, run:

```sh
python3 packages/familiar-skyrim/native/build.py --clean
```

The script checks out the dependencies pinned in `deps.toml` under `.deps/`.
It builds `build/FamiliarTelemetry.dll` with a static CRT and checks the exact
version 1 record format with `build/formatter_test.exe` under Wine.
`--clean` removes the previous build and its Wine prefix. Dependency checkouts
are reused.

## Game state

An SKSE task copies game state on the main thread, with at most one task
pending. A worker polls every 0.5 s and publishes UTF-8 snapshots through
`Data/SKSE/Plugins/Familiar/telemetry.txt.tmp` and an atomic replacement of
`telemetry.txt`. SKSE load and new-game messages control the session ID.

Snapshots include actor value pools and skills, level, inventory gold, combat
and sneak flags, game hour, dragon souls, position, and cell, worldspace and
location names when available. The first gameplay sample resolves actor values
by name through SKSE. An unresolved name is logged once and its value is
reported as zero. `LOCATION` comes from the current cell's
associated location. The menu event dispatcher supplies open menu
names, including mod menus that emit open/close events. Follower records are
omitted. Plugin errors go to `FamiliarTelemetry.log` in the SKSE log directory
under Documents.

While the Book Menu is open, `BOOK` reports the book's form ID, title, any
skill or spell it teaches, and whether it was opened from the world.
`BOOKTEXT` carries up to 4096 UTF-8 bytes of the book's text with game markup
preserved. These optional records use the existing `FORMAT|1`.

Book records require the optional Address Library file
`Data/SKSE/Plugins/versionlib-1-7-104-0.bin` (format 5). If the file is
unavailable or unsupported, the plugin logs one startup message and
continues publishing the other records.

The build compiles SKSE's `GameAPI.cpp` and `Relocation.cpp` and generates
a translation unit with lookup and book helpers from the pinned SKSE
sources, including the runtime-specific description function address.
Make this plugin's source available when
distributing the DLL, as required by the
[SKSE readme](https://github.com/ianpatt/skse64/blob/v2.3.1/skse64_readme.txt).
See the pinned checkouts for the
[SKSE source notice](https://github.com/ianpatt/skse64/blob/v2.3.1/skse64_license.txt)
and the [common zlib license](https://github.com/ianpatt/common/blob/64e233c096735551f6ac9a773726a8a3960e46cd/LICENSE).
