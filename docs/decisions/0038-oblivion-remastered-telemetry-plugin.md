# 0038. Oblivion Remastered: Own OBSE64 Telemetry Plugin

Date: 2026-12-17
Status: Accepted

## Context

The Elder Scrolls IV: Oblivion Remastered (Steam AppID `2623190`, Build `19115871` / runtime
`1.512.105`) is the next Bethesda RPG pack after Fallout: New Vegas (ADR 0034) and Skyrim Special
Edition (ADR 0036). The game uses a hybrid "two engines in a trenchcoat" architecture: a 64-bit
Gamebryo backend handles all RPG state (stats, skills, attributes, quests, cells, regions,
factions, fame/infamy, bounty, weather, calendar, inventory), while Unreal Engine 5.3.2
(`/Script/Altar`) handles rendering and UI.

Options weighed:

1. **UE4SS Lua script (Unreal Engine 5 layer).** Plain Lua with `io.open` and easy access to UE5
   ViewModels (`VHUDMainViewModel`, `VDialogueMenuViewModel`, `VBookMenuViewModel`), but deep RPG
   state lives in Gamebryo rather than UE5. Under Proton, UE4SS also requires DLL proxy overrides
   (`WINEDLLOVERRIDES`), risks cell-transition deadlocks on async Lua callbacks, and conflicts with
   OBSE64 unless bridged.
2. **Raw `ianpatt/obse64` C++ plugin.** Mirrors `familiar-skyrim`, but `obse64` (`v0.2.2`) is still
   thin (56 files) and does not wrap most Gamebryo classes.
3. **Our own OBSE64 plugin built with `libxse/commonlibob64` + Address Library for OBSE Plugins.**
   `CommonLibOB64` is actively maintained, exposes 730 headers covering both Gamebryo (`RE::`) and
   Unreal (`UE::`) in one process, uses the Address Library (`versionlib-1-512-105-0.bin`) so the
   DLL stays version-independent across patches, and cross-compiles cleanly on Linux with our
   existing `clang-cl` + `lld-link` + `xwin` + CMake + Ninja toolchain (requiring only `spdlog
   v1.16.0` with `SPDLOG_USE_STD_FORMAT=ON` and `SPDLOG_WCHAR_FILENAMES=OFF`, no `xmake`).

## Decision

1. **Own OBSE64 plugin `FamiliarTelemetry.dll`** in `packages/familiar-oblivion/native/`, built
   from pinned `libxse/commonlibob64` (with its `commonlib-shared` submodule) and `gabime/spdlog`
   (`v1.16.0`), fetched by `build.py` into `.deps/` and never vendored.
2. **Main-thread polling via `UE::AsyncTask`:** OBSE64 exposes `Messaging` and `Trampoline`
   interfaces but no `TaskInterface`, and `PlayerCharacter::Update` is not dispatched through
   `VTABLE::PlayerCharacter[0]` slot `0x99`. Instead, `CommonLibOB64` exposes Unreal's native
   `UE::AsyncTask(UE::ENamedThreads::GameThread, ...)` (Address Library ID `106836`). The plugin
   writes an initial `STATE|disconnected` snapshot on OBSE load (so `oblivion-probe` confirms the
   DLL loaded even on the title screen before any save exists), and runs a 500 ms timer thread that
   dispatches sampling onto `GameThread` (guarded by an in-flight atomic flag), writing atomic
   pipe-delimited snapshots (`FORMAT|1` ... `END`) into
   `OblivionRemastered/Binaries/Win64/OBSE/Plugins/Familiar/telemetry.txt`.
3. **Same Linux cross-compilation toolchain as Skyrim:** `clang-cl`, `lld-link`, and MSVC CRT/SDK
   from `xwin`, with a standalone `formatter_test.exe` run under Wine as part of `build.py`.
4. **`packages/familiar-oblivion/`** mirrors `familiar-skyrim`: Steam/Proton discovery via
   `familiar.interfaces.discover_steam_game_dir`, game facts in YAML via `load_data`, a snapshot
   reader, and `oblivion-install` / `oblivion-probe` commands. The probe milestone (M1) comes
   first; events, the adapter, and commentary (M2) follow once live probing confirms which fields
   (and any UE5 ViewModels for books/dialogue) are reliable in game.

## Consequences

- Zero `.esp`/`.esm` plugins and zero save-file impact; removing the DLL restores a stock setup.
- OBSE64 (`v0.2.2`) and Address Library for OBSE Plugins (`versionlib-1-512-105-0.bin`) are
  runtime prerequisites in `OblivionRemastered/Binaries/Win64/`.
- Both Gamebryo (`RE::`) and Unreal (`UE::`) types are available from the same C++ plugin if M2
  needs UE5 ViewModel data (such as open book text or live subtitles).
