# 0037. Subnautica: Own BepInEx 5 Telemetry Plugin

Date: 2026-12-15
Status: Accepted

## Context

Subnautica (original 2018 release, 2.0 "Living Large" and later updates) runs on Unity's Mono
runtime (`net472`, `Subnautica.exe` x64) under Steam/Proton on Linux. Like Skyrim SE (ADR 0036),
it has no built-in telemetry API or log stream. Unlike Skyrim, its game logic lives in managed C#
(`Assembly-CSharp.dll`), and the standard modding loader is BepInEx 5 (Windows x64, enabled under
Proton with `WINEDLLOVERRIDES="winhttp=n,b" %command%`).

We want Subnautica 1 first while keeping the door open for *Subnautica: Below Zero* later as a
separate pack. We need both periodic state (vitals, depth, biome, vehicles, crush depth, Cyclops
systems, equipped fins for dry-land checks, and PDA/radio quiet flags) and instantaneous hooks
(reactive damage with attacker/Leviathan identity, scans, eating/rotten food, and Cyclops
`VoiceNotificationManager.PlayVO` lines such as *"Welcome aboard, Captain"*).

Options weighed (cross-vendor consensus: Codex `gpt-6.2-sol`, Copilot `grok-4.7`, and Antigravity):

1. **Wire format:** Single atomic pipe-delimited snapshot (`FORMAT|1` … `EVENT|seq|ts|kind|…` … `END`)
   with a bounded ring buffer of hook events vs. `telemetry.json` + append-only `events.jsonl`.
   Unity `net472` has no `System.Text.Json`, `JsonUtility` cannot model mixed hook payloads cleanly,
   and bundling a JSON library adds extra DLLs. Separate `events.jsonl` risks `session_id` tearing
   and file-rotation sharing violations under Wine/Proton. The single pipe-delimited file matches
   `familiar-skyrim` (ADR 0036) and rejects torn reads via `END`.
2. **Build references:** Pin `BepInEx.Core` (5.4.x) and publicized `Subnautica.GameLibs` from NuGet
   for reproducible Linux `dotnet build` runs, with an optional `GameManagedDir` MSBuild override if
   `Subnautica.GameLibs` lags a game patch. Never vendor game assemblies.
3. **Shared Steam discovery:** ADR 0036 scheduled extracting Steam library discovery into
   `familiar.interfaces` when a third Steam/Proton pack arrived. Adding `steam_libraries()` and
   `discover_steam_game_dir()` to `familiar.interfaces.steam` removes duplication across
   `familiar-fnv`, `familiar-skyrim`, `familiar-elite` (VDF parsing), and `familiar-subnautica`.
   Keeping `PLUGIN_API_VERSION` at `"2.7"` avoids unnecessary test churn because utility helpers
   are additive and not a plugin protocol change.

## Decision

1. **Own BepInEx 5 plugin `FamiliarSubnautica.dll`** in `packages/familiar-subnautica/native/`,
   compiled on Linux via `build.py` (`dotnet build -c Release`, `net472`) against pinned
   `BepInEx.Core` 5.4.x and `Subnautica.GameLibs` (optional `GameManagedDir` override).
   - Reads game state on the Unity main thread every ~0.5 s and captures instantaneous Harmony
     hooks (`LiveMixin.TakeDamage`, `PDAScanner`/`PDAEncyclopedia`, `Survival.Eat`,
     `VoiceNotificationManager.PlayVO`) into a bounded ring buffer (64 entries, monotonic `seq`,
     coalescing damage per dealer per flush).
   - Writes a sibling temp file (`telemetry.txt.tmp`, open-write-close, `FileShare.ReadWrite`) and
     atomically replaces `BepInEx/plugins/Familiar/telemetry.txt` (retrying on next tick if Proton
     reports a transient sharing violation).
2. **`packages/familiar-subnautica/`** mirrors `familiar-skyrim`:
   - Milestone 1 (probe): YAML defaults in `data/paths.yaml`, `TelemetryReader` with
     `(session_id, last_seq)` deduplication and ring-gap reporting, `subnautica-install` (backups
     via `.bak-YYYYMMDD`, BepInEx check, Proton launch-option hint), and `subnautica-probe`.
   - Milestone 2 (after live probe verification): `GameAdapter`, `Watchable` (depth, crush-depth
     margin, oxygen, vehicle power, food/water), events, and Subnautica 1 data packs (`foods.yaml`,
     `biomes.yaml`, `rules.yaml`).
3. **Shared Steam discovery in `familiar.interfaces.steam`**: export `steam_libraries` and
   `discover_steam_game_dir` from `familiar.interfaces` without bumping `PLUGIN_API_VERSION`, and
   migrate `familiar-fnv`, `familiar-skyrim`, and `familiar-elite` in the same milestone.
4. **Quiet manners:** report pause menu, PDA UI, `Subtitles.HasQueued()`, and active PDA/Radio/
   Cyclops voice playback in the snapshot so Milestone 2 can suppress non-critical banter over
   in-game voice lines.

## Consequences

- Zero save-file footprint: no Nautilus dependency, no custom items or save data; removing
  `FamiliarSubnautica.dll` leaves a stock game.
- Builds natively on Linux with `/usr/bin/dotnet` and no Wine/MSVC toolchain.
- Subnautica 1 IDs, paths, and flavour data stay in YAML so a future `familiar-belowzero` pack can
  reuse the same architecture cleanly.
- A crash can lose hook events queued since the last 0.5 s flush; acceptable for companion
  commentary.
