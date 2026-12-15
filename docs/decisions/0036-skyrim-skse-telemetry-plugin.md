# 0036. Skyrim Special Edition: Own SKSE Telemetry Plugin

Date: 2026-12-14
Status: Accepted

## Context

Skyrim Special Edition is the next RPG pack after Fallout: New Vegas (ADR 0034), with the same
companion commentary minus the radio. The Steam runtime is 1.7.104 (August 2026), running under
Proton. Skyrim has no telemetry or log stream and, unlike FNV, no plain-text script runner that
works without a plugin file. Every route goes through the Skyrim Script Extender (SKSE64 2.3.1,
which supports 1.7.104).

Options tried or weighed:

1. **Skyrim Platform** (TypeScript plugins, from the SkyMP project). The Nexus builds only
   support 1.5/1.6. The CI build from the commit that added 1.7.104 support
   (`9fb3913`, 2026-12-02) stops the game at start-up: its pinned CommonLibSSE-NG
   (`b93280e8`, the latest upstream commit, September 2024) classifies runtimes by the minor
   version number (`6` = AE, anything else = SE), so it looks for an SE-format
   `version-1-7-104-0.bin` Address Library file that does not exist. It also bundles Chromium,
   warns it "conflicts with many mods" and can break saves when updated or removed.
2. **Papyrus quest script + a small `.esl` + a file-writing library.** Works on any runtime the
   library supports, but bakes scripts into save files and PapyrusUtil removed `WriteToFile`.
3. **Our own SKSE plugin built from the SKSE 2.3.1 source.** SKSE's headers hard-code the game
   addresses for 1.7.104, so no Address Library and no CommonLib are needed.

## Decision

1. **Own SKSE plugin `FamiliarTelemetry.dll`** in `packages/familiar-skyrim/native/`, built from
   `ianpatt/skse64` tag `v2.3.1` and `ianpatt/common` (pinned, fetched by `build.py`, never
   vendored). It reads game state on the main thread through SKSE's task interface every 0.5 s
   and writes a pipe-delimited snapshot (`FORMAT|1` … `END`) to
   `Data/SKSE/Plugins/Familiar/telemetry.txt`, replacing the file atomically.
2. **Built on Linux with clang-cl, lld-link and the MSVC CRT/Windows SDK from `xwin`.** The game
   is an MSVC binary, so MinGW is not an option. A formatter unit test runs under Wine as part of
   the build.
3. **`packages/familiar-skyrim/`** mirrors `familiar-fnv`: Steam/Proton discovery and game facts in
   YAML via `load_data`, a snapshot reader, and `skyrim-install` / `skyrim-probe` commands. The
   probe milestone comes first; events, the adapter and commentary follow once the probe shows
   which fields are reliable in game.
4. **Quiet manners carry over from ADR 0034:** the snapshot lists open menus by name, and the
   adapter will report `paused` while any menu in `rules.yaml`'s quiet list (Dialogue Menu among
   them) is open.

## Consequences

- No `.esp`/`.esl`, nothing in save files; removing the DLL restores a stock game.
- Every Skyrim runtime update needs a new SKSE release and a rebuild against its source. Bethesda
  patches Skyrim rarely, and SKSE usually follows within days.
- The SKSE licence requires plugins that include SKSE source to publish their source; the
  repository is public, so this is met.
- Steam library discovery is now duplicated in `familiar-fnv` and `familiar-skyrim`; extract it
  into `familiar.interfaces` when a third pack needs it.
- Skyrim Platform remains an option if it gains a working 1.7.x build; the snapshot format would
  stay the same.

## Amendment (2026-12-14): book records and the Address Library

SKSE 2.3.1 does not expose which book the Book Menu shows. CommonLibSSE-NG finds it through
Address Library IDs 405835 (the open `TESObjectBOOK*`) and 405840 (the world reference, null when
opened from the inventory). The plugin now reads the Address Library file for the running runtime
(`Data/SKSE/Plugins/versionlib-1-7-104-0.bin`, format 5: a flat table of offsets indexed by ID)
for those two IDs only, and writes optional `BOOK` and `BOOKTEXT` records while a book is open.
The snapshot format stays at 1 because older readers ignore unknown records.

- The Address Library is an **optional** dependency: without the file, or with a format the
  plugin doesn't know, it logs one line and writes every other record as before.
- Every other address still comes from the pinned SKSE source.
- The `Book Menu` left the quiet list so the crew can remark while the player reads
  (`book_opened` event in `familiar-skyrim`).
