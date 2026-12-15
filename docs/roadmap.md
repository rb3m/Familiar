# Roadmap

| Milestone | Goal | Done when |
|---|---|---|
| **M0 Foundation** | Repo, interfaces, plugin loader, config, personas, Gemini LLM, text chat | `uv run familiar chat` streams a persona reply from Gemini; tests and ruff pass |
| **M1 Voice loop** | Push-to-talk → Gemini STT → LLM → Gemini TTS, ElevenLabs as 2nd TTS; Linux + Mac | Spoken round trip under ~2 s on both machines |
| **M2 ATS** (done 2026-11-15) | ATS adapter (TruckSim GPS server :31377), Director, first knowledge pack | Companion mentions a POI and low fuel during a real drive without spamming |
| **M3 Memory** (in progress; recall live in ETS2 2026-11-17) | Local per-game trip memory: places, jobs and notable moments, session summaries; recall when asked ("have we been here before?") and, rarely, unprompted | "Remember last trip to Reno?" works; spontaneous recall is occasional, never every visit |
| **M4 More games** (ETS2 live 2026-11-16: countries, towns, landmarks; KSP live 2026-11-17, ADR 0006: flight events, navball/target speed, quotes; voice-set alerts ADR 0007; Elite built 2026-11-17, ADR 0010: journal events, written binds, hands; EDSM nearby-system and exploration hints built 2026-11-17; live flight 2026-11-18 OK (gear, cargo scoop, nearby systems); ship/system awareness and `system_info` added 2026-11-18, live check pending) | ETS2 (shares ATS adapter), KSP (kRPC; flight events + rare paraphrased astronaut quotes), then MSFS, Elite (journal + EDSM), Minecraft (see below) | Each has an adapter + knowledge pack |
| **M5 Hands** (built 2026-11-17, ADR 0009; KSP kRPC actions live 2026-11-17; ATS/ETS2 & Elite key presses live 2026-12-12) | uinput actions as LLM tools, kRPC actions for KSP, Touch Portal sync (both ways, see below) | Voice command toggles something in-game |
| **M6 Crew** (phases 1-3 built 2026-11-17, ADR 0011; crew turns and banter live in KSP 2026-11-17; stereo positioning live in ETS2 2026-11-17; Touch Portal part of phase 3 deferred) | Up to three personas at once: launcher picks game, crew, language, action-carrier, DJ (ADR 0018, 2026-11-20) and banter level into `session.toml`; one speaker at a time; banter scenes; shared memory with speaker attribution. Phases: 1 session + speaker selection, 2 banter, 3 stereo/callbacks/Touch Portal | Ask Frieren a question by name and she answers in her voice; Megumin teases her on a long quiet stretch; Mira handles the gear |

| **M7 Beyond sims** (planned 2026-11-18, see below) | Two new companion roles: advisor (strategy games, from save snapshots) and commentator (RPGs, from coarse context or screen vision) | Mira briefs a real Vic3/CK3 session from autosave diffs, and riffs on an RPG scene without talking over dialogue or spoiling the plot |

Planned (M7): **companion roles beyond sims** (idea discussed with the Commander 2026-11-18).
Games sort by the job the companion does, and each job needs less precise data than the last:
| Role | Genres | Job | Data |
|---|---|---|---|
| Copilot (today) | ATS/ETS2, Elite, KSP, racing, flight | Timely, useful callouts | Live telemetry |
| Advisor | Grand strategy, colony sims | Filter the notification noise; answer questions about the world | Snapshots every few minutes |
| Commentator | RPGs, story games | MST3K-style banter and reactions | Coarse context: place, quest, combat |
Steps, in order:
1. **Screen vision, on demand first** (the Commander's pick 2026-11-18). "What's that?",
   "what does that sign say?", "which one is the fuel gauge?" in any game, sims included.
   - Capture a frame at each push-to-talk press (the moment of asking), kept in memory only,
     never written to disk. The LLM gets a `look_at_screen` tool; only when it calls it is the
     frame sent with that one request, otherwise the frame is discarded.
   - Telemetry first, eyes second: packs answer what they know exactly (Elite `ShipTargeted`,
     nav destination; SCS nearest landmark), vision fills the gaps (rings, a station's shape, a
     road sign, a building in Skyrim). "That" defaults to screen centre, crosshair or what is
     highlighted.
   - Not knowing is fine and expected: unknown things are part of play. How a persona guesses
     follows its existing `truthfulness`: `strict` personas (Frieren, Mira) say what they can
     actually see and plainly admit what they can't identify; `playful` ones (Megumin) may
     speculate ("it looks like...") as long as it is clearly a guess. Never state a visual guess
     as fact.
   - Capture on KDE Wayland via Spectacle background mode or KWin's screenshot interface (not
     the portal that asks each time); test fullscreen Proton games first. Expect about 0.5-1.5 s
     extra on turns that look; a frame costs a few hundred tokens.
   - Then the **periodic** variant for commentator mode: the same capture as a companion service
     (ADR 0012 contract, so it runs beside the game adapter) that describes the scene every N
     seconds as a low-priority event. Too slow for copilot callouts, enough for commentary; tells
     us cheaply whether commentator mode is fun before writing game mods. Watch cost per hour on
     the free tier and capture-to-remark time.
2. **Commentator manners in the Director.** A hard-quiet flag while dialogue or a cutscene
   plays (like the hands gate), a smaller remark budget than sims (riffs land because they're
   sparse; crew banter carries it better than solo lines), and spoiler guarding: the persona is
   told not to foreshadow, and the plot knowledge it gets is limited to quests the player has finished.
   Fourth-wall gallery, not in-world NPC (Skyrim already has Mantella/CHIM for that).
3. **Paradox save-diff adapter, Victoria 2 first** (the Commander's pick 2026-11-18). Vic2
   saves are plain-text Clausewitz (Windows-1252, CRLF, ~20-30 MB), so no binary parser is
   needed. Autosave → parse → diff against the previous save → events ("Russia and the UK
   allied", "war in China", "Africa war ended in white peace"). Talk while the game is paused.
   Tools for "chat with your save" ("who might declare on me?", "why is my industry flat?").
   The Commander's setup: Steam + Proton, mod California Destiny; saves in the Proton prefix
   under `Documents/Paradox Interactive/Victoria II/<mod user_dir>/save games/`, rotating
   `autosave.v2` → `oldautosave.v2` → `olderautosave.v2`; autosave is `YEARLY` in the mod's
   `settings.txt` (use a shorter interval if the game offers one, or diff manual saves).
   Paths, mod and save folder go in config with a rescan; country and province names come from
   the game's and the active mod's `localisation/*.csv` (mod overrides base), never from code.
   First diff targets: alliances (`alliance=`), wars started/ended (`active_war=`,
   `previous_war=`), great-power ranking, crises, rebellions, elections, the player's own
   date/government changes. Check parse time on a 30 MB save (pure Python vs targeted scan).
   Later the same pipeline serves Victoria 3, Crusader Kings 3 (court gossip suits a
   companion), Stellaris and EU5, which have compressed/binary saves (pdx.tools' `jomini`
   covers Paradox formats). Personas: foreign minister, spymaster; crew can split diplomacy,
   economy and military. Needs agy/codex/Copilot consensus and an ADR on the parser and the
   `familiar-paradox` package shape.
4. **Per-game mods where vision falls short.** Skyrim: started 2026-12-14 as our own SKSE
   plugin (ADR 0036; probe verified live, adapter, events and dialogue quiet verified live; book comments awaiting live). Solasta: Unity Mod Manager mod dumping the combat
   log (dice rolls are perfect riff material). RimWorld (C#/Harmony) and Dwarf Fortress (DFHack
   Lua) are drama generators that fit both the advisor and commentator roles.
Also good copilot fits for M4: racing sims (F1 series and ACC UDP telemetry; race-engineer
persona) and Factorio (Lua mod API can write files; "your iron belt has starved for 10 min").

Planned: **how the companion addresses the user.** A name or nickname the user picks (e.g.
"Skipper"), plus a formality level (casual, polite, formal) set globally in `config.toml` /
the GUI and overridable per persona. Each language maps the level to its own register:
Japanese plain form vs です/ます vs 敬語 and honorifics (さん, 様), Spanish tú vs usted, German
du vs Sie. English mostly changes tone.

Nice to have: **the companion as DJ** (in every game; design agreed with the Commander
2026-11-18, ADR 0012). Phase 1 (built 2026-11-18, live OK 2026-11-19 with ADR 0014 remarks and carrier picks): YouTube Music through Pear Desktop's API, search
via `ytmusicapi`, seed + radio, duck/pause, voice commands, dislikes in memory. Phase 2 (built
2026-11-19, ADR 0015, live OK 2026-12-12): local library via mpv, SQLite index, MusicBrainz
genres, 70/20/10 blend, taste weighting from plays. Later: ListenBrainz similar artists,
regional flavour, YouTube Music history import and tag fingerprinting. The crew's DJ (the carrier unless the session names another member, ADR 0018)
picks music for the moment and comments on it; every third DJ pick is a guest pick by another
crew member in rotation (built 2026-11-20, live OK 2026-12-12); the rest of the crew react through
banter. Play, skip and queue are DJ-only actions.
- **Sources:** a local library on this PC (~12,000 tracks: MP3, FLAC, Apple-bought AAC; some
  old CD rips lack tags) through a local player such as MPD; YouTube Music for discovery, in the
  browser if MPRIS plus opening a track link covers playing a chosen song, else a desktop
  YouTube Music app (YouTube Music only). No Spotify. Apple Music: now-playing only.
- **Now playing:** MPRIS over D-Bus for any player; a track change is an event.
- **Choosing:** about 70% the Commander's library, 20% where the DJ persona's taste (new
  persona field) overlaps, 10% discovery from similar artists (ListenBrainz/MusicBrainz).
  Taste comes from the library, play counts and YouTube Music likes/history (read-only).
  "Occasional" genres (e.g. cumbia, salsa) get a low weight and a cooldown. The game moment
  (night drive, launch, supercruise) sets the mood.
- **Voice feedback:** "skip it, I don't like this one" (dislike stored in memory; a repeat
  dislike of the same artist counts against the artist), "more like this", "who sings this?",
  "something calmer", volume.
- **Audio:** same speakers as the game. Duck the music while anyone speaks; talk over intros or
  between tracks, never over vocals. Stop the music on alerts and urgent events (e.g. an Elite
  interdiction).
- **Tags:** a scan that identifies untagged tracks by audio fingerprint (AcoustID/MusicBrainz)
  and proposes tags for approval, never rewriting files silently.
- Facts about songs (artist, year, album) come from tags and MusicBrainz, never from the model.
- **Regional flavour** (the Commander's idea 2026-11-18; phase 2): the music follows where the
  player is. ETS2: Spanish bands in Spain, German in Germany, Eastern European in Eastern
  Europe; ATS: country/Tejano in Texas, zydeco/Cajun in Louisiana, Nashville in Tennessee. The
  place comes from the adapter's `whereabouts()` (country/state already tracked); a border
  crossing re-seeds and gives the DJ a natural line. Place-to-flavour hints (search phrases,
  genres, example artists) live in a data file per game with user overrides, never in code.
  A blend, not a takeover: a configurable regional share (e.g. 40%) mixed with the usual
  selection, and still filtered by dislikes.

Nice to have, research first: **phone notifications as desk alerts** (the Commander's idea
2026-11-18). In desk sessions, the companion voices selected phone notifications in persona
("your pizza is almost here"). Delivery apps (Uber Eats, Rappi, DiDi Food) have no public
order-tracking API, so the source is the phone's own notifications, not the service.
- **Devices:** the Commander has both platforms: Android + this PC, iPhone + the Mac Mini.
- **Android → PC:** KDE Connect mirrors notifications and exposes them on D-Bus (app, title,
  text). Likely the easy path.
- **iPhone → Mac:** iOS keeps other apps' notifications from third-party apps; research
  macOS-side options (iPhone Mirroring / notification forwarding, the Notification Center
  database, ANCS) and whether any is reliable.
- **Shape:** a service plugin feeding the desk Director; an allowlist of apps in a data file
  with user overrides; only allowlisted notifications reach the LLM, the rest are dropped
  unlogged; block two-factor codes. Open: desk-only or also low-priority in games.

Planned (M5, after the first hands): **Touch Portal sync, both directions.** Familiar's actions and
state (alerts, fuel, last action) update panel buttons, and panel buttons trigger Familiar (talk,
status report, set an alert). Needs a Touch Portal plugin connection; see the `touchportal-builder`
skill for panel layouts. Also follow-up: a window-focus check for key presses (KWin scripting on
KDE Wayland) so presses never land in another app.

Done 2026-11-17: **SCS actions as data, with rescan.** The catalogue, default keys, key names,
projections and regions are YAML in `familiar_scs/data/`, overridable in
`~/.config/familiar/data/familiar_scs/`. Bindings reload when the profile file changes.
`familiar scs bindings ats|ets2 [--suggest]` lists keys and unused bound controls; drafts are
written disabled until reviewed. Open: confirm in game that mid-session reload picks up a rebind.

Done 2026-11-17: **outside-owned data moved out of code** (rule in `AGENTS.md`). Shared loader
`familiar.interfaces.data` (packaged YAML + user override). Moved: languages, yes/no words, model
IDs (core); SCS catalogue, keys, projections, regions; KSP resource names, with propellants also
discovered from the engines at runtime (modded fuels work without edits). Open: fly a modded-fuel
stage to confirm discovery live.

Dropped 2026-11-17: **Japanese practice mode.** The Commander chose to practise in SwiftBlade
(the Mac Mini chat front end for CLI agents) and add a way to read its output aloud, instead of
building a tutor into Familiar. The old plan and its pronunciation notes are in
`docs/archive/japanese-practice-mode.md`. ADR 0008's pointer to "the SwiftBlade note, M5" now
lands here.

Planned (M4, later): **Minecraft (Java).** Mod loaders (Forge, NeoForge, Fabric) don't
publish game data, so this needs our own small read-only client mod. The user plays 26.3 in
Prism Launcher on NeoForge (Sodium, Iris, Distant Horizons, Xaero's Minimap). Steps:
1. No mod: tail `logs/latest.log` (vanilla too) for deaths with causes, advancements, chat and
   world joins.
2. A NeoForge client mod serving local JSON, like TruckSim GPS: dimension, biome, position,
   nearby structure, time, weather, light, health/hunger/armour/oxygen, effects, damage source,
   nearby hostiles, held item and durability, advancements, first visits (for memory). Modded
   content appears as registry IDs. Watchables for voice alerts ("warn me under 4 hearts").
3. Later: Fabric via Architectury; actions as tool calls through the mod (Xaero waypoints,
   commands in creative) instead of key injection.
Rebuild per Minecraft version (keep the mod small). It is the first Java code in the project,
so get agy/codex consensus and an ADR first. Bedrock's `/connect` WebSocket gives events with no
mod, but only helps if Bedrock is played.

Done 2026-11-17: **add new languages.** Languages come from `familiar/data/languages.yaml`; the
GUI's Add language control saves to the user override (`POST /api/languages`). Open: check that
each backend (Gemini, ElevenLabs STT/TTS) accepts a newly added code.

Planned: **Mac desk companion with alerts.** Familiar on the Mac as a desk assistant that
speaks up about notifications and events, not games. Core already runs without a game pack;
which alerts matter most is still undecided, so pick sources before building. Steps:
1. Built 2026-11-20, **live check pending**: macOS push-to-talk on a **mouse button** (`mouse`
   backend, ADR 0017), assigned in the GUI panel or `ptt-setup`. Check which Elecom HUGE
   buttons reach macOS without Elecom's driver (the Fn buttons may need mapping there first)
   and that the Accessibility grant to Familiar.app survives. A keyboard hotkey is the fallback.
2. Built 2026-11-20, **live check pending**: the `familiar-desk` pack, a `CompanionService`
   (not a `GameAdapter`, ADR 0016) fed by the `familiar desk-feed` helper. The clock source
   (time of day, sunrise/sunset) is done. Weather (Open-Meteo, METAR fallback; ADR 0019) built
   2026-11-21, **live check pending**. Further sources, each a feed source:
   - Local webhook (`POST` to localhost) as the core: scripts, cron, Home Assistant, Claude
     Code / agy / codex hooks ("build finished") and CI can all hand Mira something to say.
     No permissions needed.
   - Calendar (Google Calendar API, or EventKit for local calendars), Gmail (filtered), GitHub
     via `gh` (reviews, failed runs), and system state (battery, disk space, network/Tailscale).
3. Manners: respect Focus/Do Not Disturb, stay quiet while another app uses the mic (calls),
   and keep quiet hours.
4. Done 2026-11-22: the desk feed (clock and weather) runs in desk sessions only, never beside
   a game (ADR 0022). Games bring their own time and weather (MSFS: the destination airport).
Not planned: reading other apps' notifications from Notification Center's private database. It
needs Full Disk Access, the format is undocumented and it breaks across macOS versions. If a
permission like that is ever needed, put it in a small signed Swift helper rather than granting
it to Terminal/Python. Get agy/codex consensus and an ADR on the pack design first.

Next, in this order (the Commander's plan 2026-11-22):
1. **Research through agy** (ADR 0023; built 2026-11-22, **live voice check pending**): `research(question, scope)` says a holding
   line, agy looks it up in the vault or on the web in the background, and the answer comes back
   as a 2–3 sentence remark; follow-ups use the session cache, then resume the agy conversation.
   Read-only by agy deny rules plus a self-test; booking codes masked. Phase 2: OS sandbox.
2. **Watched topics** (ADR 0024; built 2026-11-22, Japan trip watch running, **live voice check pending**): private topic files with an active window (the
   Japan trip watch switches off at departure, 2027-01-13), checked twice a day whenever
   Familiar runs by one agy web call covering every area, with per-area coverage. New means a
   new source URL; the model proposes severity and rules in the topic file confirm `action`
   (official domains, trip dates/places, first seen). Remarks only for confirmed action items,
   desk only, worded as "the watch flagged … worth checking"; everything else through
   `topic_status`. Trip weather is out (a separate app). RSS deferred.
   Desk-feed notes from the first 2026-11-22 consensus round, for system health and later RSS:
   per-source independent switches `context` / `remarks` / `lookup` (not a ladder), in
   `[desk.<name>]` tables beside `[desk.weather]`; lookups read the last snapshot and report its
   age; fix `feed.py` so a failed sample keeps the last good observation time; RSS dedupe
   persisted outside the runtime file (capped JSON in the state dir), first fetch silent,
   title-only keywords, titles plus short plain snippets to the LLM (feed text is untrusted),
   cooldowns and per-hour caps.
3. **System health** (built 2026-11-22, **live voice check pending**; ADR 0025: its own `system` service in desk and game sessions, lookups plus once-per-crossing alerts; supersedes the desk-source plan below): disk/NVMe, CPU, GPU and RAM
   temperatures (hwmon on Linux, no root; unprivileged readers on macOS), free space, load,
   uptime. Reader protocol with a Linux/macOS map, every field optional. Optional alerts with
   hysteresis, cooldown, never on the first or a stale sample. Deferred: SMART health, pending
   updates.

Planned (the Commander's request 2026-11-22): **keyboard and mouse push-to-talk on Linux**,
beside the HOTAS. The `evdev` backend already accepts any device and any `EV_KEY` code
(`KEY_PAUSE`, `KEY_F13`, `BTN_SIDE`), but:
- **Access:** the user is not in the `input` group; only devices that udev tags `uaccess` are
  readable (the Razer Tartarus V2 today; not the BY Tech keyboard or the HUGE PLUS trackball).
  Prefer a narrow udev rule for the chosen device over joining `input`, which lets any process
  read every keystroke. Document the rule; it needs root, so the Commander installs it.
- **Several bindings at once:** PTT is one backend with one device/button today. Allow a list
  (HOTAS button *or* a key, either one talks), keeping the current `device`/`button` keys
  valid. Linux only; macOS `mouse`/`key` backends unchanged.
- **Setup:** `ptt-setup` on Linux detects joystick buttons only; add `--kind key|mouse` there,
  ignoring keys already held and ordinary typing keys.

Outside this project, research first: **Elecom HUGE trackball Fn1–Fn3.** On the Mac those
buttons weren't readable without Elecom's software, which doesn't exist for Linux. Look for an
alternative (whether they show up in evdev/hidraw on Linux at all, community HID mappings);
failing that, build a bridge like the ones for the Tartarus and the Thrustmaster HOTAS, so
Familiar sees ordinary button events.

Planned, **test before building: expressive speech with ElevenLabs Eleven v3.** v3 acts out
inline audio tags (`[excited]`, `[sighs]`, `[whispers]`, `[laughs]`), so the LLM could tag each
line with its emotion. Today every line goes to Flash v2.5 with default voice settings, so
emotion comes only from wording and punctuation. v3 is slower than Flash; ElevenLabs recommends
Flash for live agents. First run a test: time tagged v3 lines against Flash on the user's
connection and listen in en/es/ja. Only build if the delay is acceptable, and then possibly
only for event remarks, keeping Flash for alert callouts. A build would also strip tags from
transcripts and before the Gemini TTS fallback.

In progress, **local TTS (pilot 2026-11-23; results in `docs/local-tts.md`).** The goal is to
stop spending ElevenLabs credits (desk ~3,100 characters an hour, gaming ~6,200) and get
more control over inflection. On the M4, Qwen3-TTS 1.7B VoiceDesign via mlx-audio starts speaking
in 251 ms (ElevenLabs 268 ms), scored 4.22/5 blind in en/es/ja, and needs 3.8 GiB. Steps:
1. Done 2026-11-23: round 2 scored. VoiceDesign is still top (4.50); 0.6B Base cloning is next
   (4.39) and is the option when a persona's ElevenLabs voice identity matters. Respelling
   Ruslana's Russian made no clear difference.
   Ruslana round 2: Cyrillic beats transliterated and phonetic spelling, and 0.6B Base cloning of
   her ElevenLabs voice scored 5.00 with it.
2. Ruslana's persona prompt: Slavic words in Cyrillic. Tune voice descriptions and instructions
   so "sleepy" delivery stays clear; try a shorter cloning sample to cut the delay.
3. ADR 0029 (proposed 2026-11-23): a lease supervisor on the M1 Mac Mini loads the voice while
   any Familiar holds a lease and frees it when the last lease ends. The `local` TTS backend
   is an HTTP client; the chain is local → ElevenLabs → Gemini, with a per-sentence
   first-audio deadline. Gate passed 2026-11-23 (ADR accepted). With an 8–9 s cloning sample,
   98% of sentences start within 1 s, there are no mid-sentence gaps, and memory is freed
   within 2 s of the worker exiting. Built 2026-11-23 (`voice-server/`, `backends/local/`), and
   verified end to end from the Mac: first audio 750–840 ms over the LAN, busy answers 503, the
   worker unloads 60 s after the last lease, and a persona without a local voice falls back per
   sentence. Live OK 2026-12-12 (full session on Mac and Linux direct LAN). Next: cache the
   reference prompt per sentence to remove the ~0.7 s re-read.
4. Desk mode on the M4 first. Later, serve the Linux PC from the same server over the LAN or from
   a dedicated Mac Mini (16 GB, newer than M1; the 8 GB M1 runs the 1.7B model at real time with
   no margin).

Later options: Gemini Live speech-to-speech `Conversation` backend, local backends (whisper.cpp
Vulkan, Kokoro, Ollama), note taker to an Obsidian vault, standard SCS telemetry
plugin for users without the TruckSim GPS port.

Before publishing to PyPI: rename the distributions (`familiar` is taken there by an unrelated
project), e.g. `familiar-companion` and `familiar-companion-scs`.

SCS events added 2026-11-16 (ATS and ETS2): tolls, inferred traffic jams, hard braking and
trailer collisions, after-rest check-in, time of day from sun height, rain hint from wipers.
The telemetry has no traffic, AI-vehicle or weather data; these are inferred from the player's
own truck. Open checks: solar-noon hour (`SOLAR_NOON_HOUR`), UK projection branch, Iceland map
(not in the gazetteer or landmarks yet), jam thresholds.
