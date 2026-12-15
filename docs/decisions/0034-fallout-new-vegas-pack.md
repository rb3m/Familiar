# 0034. Fallout: New Vegas Pack

Date: 2026-12-12
Status: Accepted

## Context

Familiar is expanding beyond vehicle sims toward RPG companion commentary (M7 in
`docs/roadmap.md`). Fallout: New Vegas runs on a 32-bit Gamebryo engine under Steam Proton,
with no built-in telemetry or log stream. With `xNVSE` and `JIP LN NVSE` installed (plus the
4 GB patcher so Steam auto-loads xNVSE), JIP's Script Runner executes plain-text `.txt` scripts
from `Data/NVSE/plugins/scripts/` with zero `.esp` plugins, zero save-file impact, and no
32-bit C++ build toolchain.

## Decision

1. **Separate workspace package `packages/familiar-fnv/`** (`familiar_fnv`), registering the
   `fnv` game adapter (`familiar.games`) and two CLI commands (`fnv-install`, `fnv-probe`)
   under `familiar.commands`.
2. **JIP Script Runner telemetry bridge** (`ln_familiar.txt` on load/new game, `gr_familiar.txt`
   once on game restart, `xm_familiar.txt` on exit to main menu, `gx_familiar.txt` on exit):
   - Registers a `SetGameMainLoopCallback` (~0.5 s cadence, modeFlag `11`) that writes a flat,
     pipe-delimited snapshot file (`familiar_telemetry.txt`) with a per-load `SESSION` ID and an
     `END` sentinel via `WriteStringToFile ... "%z" sOut`.
   - Registers an `OnAdd` event handler in `gr_familiar.txt` that appends high-value/notable
     item pickups to `familiar_events.txt` so big discoveries are never missed between polls.
   - Pipe-delimited key/value lines with an `END` marker avoid NVSE JSON escaping bugs and let
     the reader reject partial/mid-write snapshots safely.
3. **Dialogue and menu quiet manners:** When `menu_mode` reports NPC dialogue, pause/main menu,
   loading, terminal, lockpick, or Pip-Boy menus, `snapshot()` reports `paused = True`, which
   tells the Director to drop ambient events and pause crew banter, and `EventDetector` defers
   non-critical game events until gameplay resumes so the crew does not talk over NPC dialogue.
   *Amended 2026-12-14:* menu modes listed in `banter_menu_modes` (Pip-Boy Inventory, Stats and
   Data, Container, Barter, Repair) still defer events but no longer pause banter; the Skyrim
   pack does the same with `banter_menus`.
4. **Data-driven game facts (`familiar_fnv/data/*.yaml`):** Steam/Proton discovery paths,
   event thresholds, companion factual blurbs (leaving opinions to each persona), the 13 FNV
   skills with governing S.P.E.C.I.A.L. stats, and faction reputation tiers/stances live in
   packaged YAML loaded via `load_data` with user overrides under
   `~/.config/familiar/data/familiar_fnv/`.
5. **Read-only query actions (`Actuator`):** Exposes `character_build`, `party_status`, and
   `faction_standings` with `read_only=True` so any crew member can inspect skills, party
   members, or faction standing on player turns (for example, when advising on level-up skills).

## Consequences

- Zero `.esp` load-order footprint and zero save-file contamination; removing the three `.txt`
  files restores a completely stock setup.
- Live telemetry works on Linux/Proton and Windows identically; replay/mock snapshots work in
  tests without launching the game.
- `GetLoadedTypeArray 104` discovers all loaded `REPU` forms dynamically (base game, all DLCs,
  and any mods) without hardcoding faction FormIDs.
