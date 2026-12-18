# Familiar Oblivion Remastered telemetry

`FamiliarTelemetry.dll` is an OBSE64 plugin for Oblivion Remastered (runtime
**1.512.105**, the `OBSE::RUNTIME_LATEST` of the pinned CommonLibOB64). Install it
in `OblivionRemastered/Binaries/Win64/OBSE/Plugins/` and launch the game through OBSE64.

## Linux build

Install Python 3.12+, Git, CMake 3.24+, Ninja, LLVM (`clang-cl`, `lld-link`,
`llvm-lib`, `llvm-rc`, `llvm-mt`) and 64-bit Wine. Use xwin to splat the x86-64 MSVC
CRT and Windows SDK to `~/.local/share/xwin`, or pass `--xwin DIR`.

```sh
python3 packages/familiar-oblivion/native/build.py --clean
```

The script fetches the commits pinned in `deps.toml` into `.deps/` (CommonLibOB64 with
its `commonlib-shared` submodule, and spdlog), builds `build/FamiliarTelemetry.dll`
with a static CRT, and runs `build/formatter_test.exe` under Wine. CommonLibOB64
normally builds with xmake; `CMakeLists.txt` assembles it from its source lists instead.

## Output

The plugin writes `FORMAT|1` snapshots to `OBSE/Plugins/Familiar/telemetry.txt` next to
the DLL (resolved from the DLL's own path), through `telemetry.txt.tmp` and an atomic
replace. A `STATE|disconnected` snapshot is written as soon as OBSE reports PostLoad or
DataLoaded, so a probe sees the plugin on the title screen.

OBSE64 has no task interface, so the plugin hooks `PlayerCharacter::Update` (vtable slot
`0x99`) and samples on the main thread at most every 0.5 s. OBSE sends no load-game or
new-game message; a gap of more than 3 s between updates (main menu, load) starts a new
`SESSION`. Reads are null-guarded, and `STATE|disconnected` is written when the player
or its cell is unavailable.

## Values that need live verification

CommonLibOB64 does not name everything, so these are best guesses (see `src/game.cpp`):

- Actor value indices for Health, Magicka, Fatigue (classic 8, 9, 10; the library's enum
  lists Magicka as 8).
- Whether `GetActorFloatValue` returns current or maximum pools; maximum is derived from
  the player's damage modifiers.
- `sneaking` is `secondSneaking > 0`.
- `miscStats` indices for gates shut, quests completed and murders.
- `MENUS` lists only the interface manager's top menu; `REGION` is the region's editor ID.
