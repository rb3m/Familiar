# Familiar

A voice companion with a personality for sim games and the desk. Hold a push-to-talk button,
talk, and your familiar answers out loud. In games it also speaks up on its own when something
worth mentioning happens: a famous landmark near your truck, fuel running low, a long night drive.

- **Push-to-talk voice loop** with barge-in: press the button while it talks to interrupt.
- **Personas as YAML**: prompt, style rules, chattiness, voices per language, and a truthfulness
  mode (`strict` never invents facts; `playful` may exaggerate in character). The core ships one
  original persona, **Mira**, a small lantern-spirit familiar.
- **Voice crews** of one to three personas share a conversation and memory. Address a member
  by name or a configured alias; follow-ups stay with the last speaker for 30 seconds.
  One member takes the game controls and one runs the music (the same one, if you like);
  everyone can use read-only queries.
- **Plugins for everything**: LLM, speech-to-text, text-to-speech, push-to-talk devices, game
  adapters and CLI commands are discovered through Python entry points. Gemini and ElevenLabs
  are built in; adding another provider is a small class (see `docs/plugins.md`).
- **Game packs** install separately. `familiar-scs` adds American Truck Simulator and
  Euro Truck Simulator 2: live telemetry, a hand-checked landmark pack and town lookup.
  `familiar-ksp` adds Kerbal Space Program flight telemetry, mission events and resource warnings
  through the kRPC mod (enable auto-start servers and auto-accept clients).
  `familiar-skyrim` (early) reads Skyrim Special Edition 1.7.104 through a small SKSE plugin
  built from source (`uv run familiar skyrim-install`, then `skyrim-probe`) and comments on level-ups,
  dragon souls, skill milestones, hard fights, new places and the book you are reading, staying
  quiet during dialogue.
- **Launcher GUI** (`familiar gui`): pick the game and crew, who takes the controls and who
  plays the music, assign push-to-talk, watch the conversation, and create or edit personas, with optional AI drafting and voice previews.
- **Desk companion** (`familiar-desk`): a local feed of your surroundings (time of day,
  sunrise/sunset and, optionally, the weather), so the companion has something to remark on at
  the desk or beside a game without telemetry. Game sessions never get it: the game brings its
  own time and weather.
- **Voice-set telemetry alerts** in KSP, ATS and ETS2: ask “tell me at 4,000 metres”,
  “warn me when we're 50 km out” or “tell me when fuel drops under 25%”. Alerts fire once,
  last for the session and can be listed or cancelled by voice. Configure `[alerts]` in TOML.
- **Hands** (Linux): ask Mira to act in game. ATS/ETS2 by pressing your own key bindings
  (read from your profile): beacon, hazards, lights, wipers, engine, parking brake, cruise
  control and more. KSP through kRPC: stage, SAS modes, RCS, gear, throttle, time warp. Risky
  actions (engine off, staging, warp, trailer) wait for a spoken "yes". Configure `[hands]`.
  SCS bindings rescan automatically before presses; inspect them with `familiar scs bindings ats|ets2`.
- **Trip memory**: remembers earlier places and trip events across personas, answers questions
  about previous visits, and occasionally recalls a distinctive moment when you return.
  Facts stay in a local SQLite database; `[memory]` controls storage and recall frequency.
- **Elite Dangerous hands**: gear, lights, cargo scoop, ship/suit night vision and power
  distribution use your active keyboard bindings with status read-back; experimental docking
  requests use a configurable Contacts sequence and report the journal outcome without retries.
- **Elite Dangerous exploration**: on request, two or three interesting systems within jump
  range and the least-reported directions to explore, from EDSM's public data (cached, read-only).
  Crew know ship health, shields, fuel and cargo; `system_info` adds current-system bodies,
  stations and services to local scans. Nearby searches can filter by market or rescue services.

Status: early and personal, but working. Linux (KDE Wayland) is the daily driver; macOS on Apple
Silicon runs the GUI with mouse-button push-to-talk, the desk feed and YouTube Music. See `docs/roadmap.md`.

## Install

Familiar needs Python 3.12 and [uv](https://docs.astral.sh/uv/) (or pip).

```bash
git clone https://github.com/rb3m/Familiar.git
cd Familiar
uv sync --all-packages        # core + ATS/ETS2 and KSP packs
cp config.example.toml config.toml
```

Or install with pip, core only or core plus the truck pack:

```bash
REPO=git+https://github.com/rb3m/Familiar.git
pip install "familiar @ $REPO#subdirectory=packages/familiar"
pip install "familiar @ $REPO#subdirectory=packages/familiar" \
            "familiar-scs @ $REPO#subdirectory=packages/familiar-scs"
```

Always name the core explicitly like this: the name `familiar` on PyPI belongs to an unrelated
project, so a bare `familiar-scs` install would pull the wrong package.

### Keys

Secrets live in environment variables; `config.toml` only names them.
Language, confirmation-word and model defaults can be overridden in
`~/.config/familiar/data/familiar/*.yaml` (`FAMILIAR_DATA_DIR` changes the root); write only keys you change.

| Service | Variable (default) | Used for |
|---|---|---|
| Gemini API (free tier works) | `GEMINI_API_KEY` | LLM, fallback STT/TTS |
| ElevenLabs (free tier works) | `ELEVENLABS_API_KEY` | Fast STT and TTS (needs Text to Speech and Speech to Text access) |
| Local voice server (optional) | `FAMILIAR_VOICE_TOKEN` | Local TTS on a LAN Mac (see below) |

Without ElevenLabs, point `[stt]` and `[tts]` at `gemini` in `config.toml`.

### Optional: local voice server

On Apple Silicon you can run the voices locally, which saves TTS credits. `voice-server/`
(its own uv project) runs Qwen3-TTS through mlx-audio on a Mac on your LAN and clones each
persona's voice from a short sample. It loads the model only while some Familiar is running
and unloads it afterwards. Familiar's `local` backend uses it first, falling back sentence by
sentence:

```toml
[tts]
backend = "local"
fallback = ["elevenlabs", "gemini"]

[tts.local]
url = "http://voice-server.local:8765"   # token from FAMILIAR_VOICE_TOKEN
```

Personas name a server voice per language (`voices: {local: sarah, elevenlabs: ...}`); the
GUI persona editor lists the server's voices in a Local column. Each ▶ plays a cached,
in-character greeting in that row's language, so you hear a voice before choosing it.
The GUI shows the server's state in a card above the ElevenLabs meter, and underlines each
spoken sentence in the colour of the backend that voiced it (green local, blue ElevenLabs,
amber Gemini). On macOS, Local Network privacy blocks Familiar.app from LAN hosts ("No route
to host"), and the app can't be granted that permission. Install the SSH tunnel daemon and point
Familiar at loopback (ADR 0030):

```sh
sudo packaging/macos/install-voice-tunnel.sh you@voice-server-ip ~/.ssh/your_key
# then in config.toml: [tts.local] url = "http://127.0.0.1:8766"
```
Setup and the HTTP API are in `voice-server/README.md` and `docs/voice-server.md`. Measurements
and model choice are in `docs/local-tts.md` and ADR 0029.

## Use

```bash
uv run familiar gui                                # launcher window
uv run familiar chat                               # text chat in the terminal
uv run familiar voice --game ats --persona mira    # voice, with ATS telemetry
uv run familiar voice --session path/to/session.toml  # saved crew selection
uv run familiar ptt-setup                          # add a push-to-talk control (--replace to start over)
uv run familiar plugins                            # list installed backends and game packs
```

On Linux, `packaging/linux/install.sh` adds Familiar to the applications menu. On macOS,
`packaging/macos/install.sh` builds `~/Applications/Familiar.app`, which opens the launcher.

Voice loads `~/.config/familiar/session.toml` when present (`XDG_CONFIG_HOME` is respected).
For example, after creating a user persona named `copilot` with voices for English:

```toml
version = 3
crew = ["mira", "copilot"]
language = "en"
carrier = "mira"     # takes the game controls
dj = "copilot"       # runs the music (optional; defaults to the carrier)
banter = 0
game = "elite"  # omit for desk use
```

Asked for something outside their job, a crew member hands it to whoever holds it, in the same
reply: "gear down and play something" gets the gear from the carrier and the music from the DJ.

CLI flags override the saved selection; `--persona` selects a crew of one. Without a session
file, the existing config defaults apply. With two or more members, `banter = 1` through `10`
replaces idle remarks with occasional short crew scenes, also in desk mode. Level 1 allows
at most two scenes per rolling hour after 20 quiet minutes; level 5 allows five after seven
minutes; level 10 allows ten after two minutes. Mean crew chattiness scales the quiet gap.
Level 0 or a crew of one keeps ordinary idle remarks. Push-to-talk and critical alerts cut
scenes short; pending confirmations, busy game events, paused/disconnected games and LLM
budget pressure suppress them. Fully heard scenes, and crew lines you answer directly within
30 seconds, can become shared crew memories. Ask “remember when…” to recall them; banter may
occasionally call back to older moments. These stay labelled as things the crew said, never
as game facts. Persona YAML
supports language-specific `aliases`, event-kind/prefix `interests`, optional one-line
`relationships`, and `tastes` (e.g. `music: ["70s city pop", "quiet folk"]`, hints for the
DJ's own music picks) in your own persona files; see Mira's YAML for examples. Each language
can also carry `spoken`, a respelling table for the voice only: `{"bozhe moj": "боже мой",
"*net*": "*нет*"}`. Keys match whole words regardless of case and diacritics, and a key in
asterisks matches only an emphasised word (for words that are also English). Transcripts keep
what was written.

ATS/ETS2 telemetry comes from a local TruckSim GPS telemetry server (default
`http://localhost:31377`); see `[games.ats]` in `config.example.toml`.

For KSP, install the kRPC mod and enable **Auto-start servers** and **Auto-accept new clients**.
kRPC 0.7 ships with no server defined: in the Space Center open the kRPC window, **Add server**
(Protobuf over TCP, localhost, RPC port 50000, stream port 50001) and start it once; it is saved
and auto-started afterwards. Check with `uv run familiar ksp-probe`.
Run `familiar ksp-probe` to inspect a snapshot or `familiar ksp-record flight.jsonl` to record one.
Select KSP with `familiar voice --game ksp --persona mira`. Live flight verification is pending.

Memory is enabled by default at `$XDG_DATA_HOME/familiar/memory.db`, falling back to
`~/.local/share/familiar/memory.db`. Set `[memory] enabled = false` to disable it, or `path`
to choose another database. Retrieval is local; clean shutdown asks the configured LLM for a
short factual summary of sessions with at least four user/assistant utterances (15-second limit).

### Your own personas

Create them in the GUI (Personas tab) or copy
`packages/familiar/src/familiar/personas/mira.yaml` to `~/.config/familiar/personas/<id>.yaml`.
Personas there override built-in ones with the same id. Please keep personas of copyrighted
characters in your own folder rather than contributing them here.

## Documentation

- `docs/architecture.md`: modules, interfaces and the Director's speaking rules.
- `docs/plugins.md`: adding an LLM/STT/TTS provider, a command, or a game pack.
- `docs/knowledge-packs.md`: landmark packs and the `familiar landmarks` workflow.
- `docs/gui-api.md`: the launcher's local HTTP API.
- `docs/decisions/`: architecture decision records.

## Development

```bash
uv sync --all-packages
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

Place data in the SCS pack comes from the US Census Gazetteer (public domain); landmark facts
were checked against Wikipedia articles.

## License

MIT, see `LICENSE`.

### Companion DJ (optional)

The DJ blends your **local music library** (played by **mpv**) with **YouTube Music** (played by
Pear Desktop), roughly 70% library, 20% the DJ persona's own taste, 10% discovery
(`blend` in `familiar_music/music.yaml`). Ask for a source by voice ("from my library",
"something new on YouTube").

- **Local library:** install `mpv`. The library is your XDG Music folder unless you set
  `[music] library_paths = ["..."]`. Familiar scans it in the background at start-up; run
  `familiar music scan` to index it by hand, `familiar music enrich` to fetch genre tags for new
  artists from MusicBrainz (1 request/s, cached; `--retry-failed`, `--refresh`), and
  `familiar music status` for counts, top tags and your most played/skipped artists. Files are
  never modified; Apple DRM (`.m4p`) files are skipped.
- **YouTube Music:** install **Pear Desktop**, enable its **API Server** plugin, set the
  hostname to `127.0.0.1`, then fully restart the app and **play a song once**. On first use,
  click **Allow** for the `familiar` client. The token stays private in the user state directory.

Enable `[music]` with `enabled = true` and `service = "blend"` (or `"pear"` for YouTube Music
only). Ask for music, a skip, calmer music, more like this, likes/dislikes or volume changes in
any game or desk voice mode. The crew's DJ controls playback; everyone can ask what's playing.
Every 8-12 songs the DJ may pick something unprompted; every third of those picks goes to
another crew member instead, in turn, guided by that member's `tastes.music`
(`guest_pick_every`, 0: off).
Music ducks during speech, pauses for critical events and rare track remarks, and remembers
dislikes when memory is enabled. Local picks learn from what you play through or skip early;
remarks use only facts from your tags. See `config.example.toml` for tuning and data overrides.

**Podcasts** (ADR 0032): enable `[podcasts]`, install `mpv`, and subscribe with
`familiar podcast add <rss-url> --alias twit` (all episodes but the newest start as played;
`list`, `alias`, `remove` and `refresh` manage them). Say "play This Week in Tech": an unfinished
episode continues, otherwise the oldest unplayed one plays. When every episode was played the DJ
says so and replays the newest only if you insist. Pause, resume, skip (marks it played and
starts nothing) and ask how long is left, by voice; music pauses while an episode plays, and nothing autoplays afterwards.
While an episode plays there is no banter and other remarks are dropped; critical alerts still
speak. Anyone speaking pauses it, and it resumes 5 s back. At the end the crew talks about it
from the show notes (long notes are summarised by a local Ollama model if one is running), and
the next session the DJ offers to continue an unfinished episode.
The launcher's **Podcasts** tab lets you add and remove feeds, edit aliases, and refresh subscriptions.

### macOS launcher and push-to-talk

Run `uv run familiar gui` (the macOS app installer opens this launcher by default).
In the launcher's **Push-to-talk** panel, choose **Assign mouse button…** or **Assign key…**,
press a spare mouse/trackball button or an F1-F20/keypad key (modifiers count: Ctrl+F12
leaves plain F12 to Chrome's DevTools), then **Save**. Each Save adds a binding, so a key, a
mouse button and a controller button can all be push-to-talk at once; **Remove** drops one.
On Linux an unplugged device doesn't end the session: it waits and resumes on re-plug. Left and right clicks cannot be assigned. Alternatively,
run `uv run familiar ptt-setup --kind mouse` or `--kind key` and press the same control
twice to confirm.

Grant **System Settings > Privacy & Security > Accessibility** to the app running Familiar:
**Terminal** when launched there, or **Familiar.app** when launched from the installed app.
Retry assignment after granting permission. The assigned button is consumed while listening,
so a back/forward button will not also navigate your browser.

Remap a keyboard knob or spare key to **F13** for a dedicated PTT control (for example,
Keychron via VIA/Keychron Launcher, or Elecom Fn buttons via Elecom's software).
macOS Secure Input (such as password fields) pauses keyboard taps.

### Desk feed (optional)

Enable `[desk]` with `enabled = true`; add `latitude` and `longitude` for sunrise, sunset and
dusk (computed offline), otherwise day periods follow the clock. Voice sessions start the
`familiar desk-feed` helper, which writes `desk-feed.json` to a private runtime folder
(`$XDG_RUNTIME_DIR/familiar/`, or the per-user temp folder on macOS) and stops with the session.
The companion knows the local time and may remark when the evening starts or sunset is near.
Run `familiar desk-feed --once` to write a single snapshot by hand.

Add weather with `sources = ["clock", "weather"]`. It is fetched hourly from
[Open-Meteo](https://open-meteo.com/) (free, no key) at your `latitude`/`longitude`, with an
airport METAR as the fallback when you name a nearby `station`:

```toml
[desk]
enabled = true
sources = ["clock", "weather"]
latitude = 20.59
longitude = -100.39
location = "Querétaro"

[desk.weather]
station = "MMQT"      # METAR fallback: current conditions only
remark_every_h = 6    # unprompted temperature reports; 0 = never
```

The companion always knows the current conditions and today's outlook, but only brings them up
on its own sparingly: a morning outlook, when rain starts or stops, and a temperature report
every `remark_every_h` hours, at any hour by default (narrow it with `active_hours`).
Providers are plugins (`familiar_desk.weather_providers`), so another service can replace
either one.

### Research (optional)

Ask about something saved in your Obsidian vault or a quick fact from the web ("which hotel am
I in at Sendai?", "is the airport train running?"). The companion says it will look, the
lookup runs in the background through the [Antigravity CLI](https://antigravity.google/)
(`agy`), and the answer comes back as a short remark, typically 15–45 s later. Follow-ups
answer from the session's cache or continue the same lookup. It works at the desk and in
games, and only ever speaks when asked.

Needs `agy` on `PATH`, signed in, with your vault's MCP servers configured in agy (Familiar
never sees the vault path). Then:

```toml
[research]
enabled = true
```

and run `familiar research check` once (again after each agy update). It asks agy to write a
file and run a command under each permission profile, first unrestricted in a throwaway folder
to prove the model really tries, then restricted; lookups stay off until both scopes pass.
Lookups are read-only by agy deny rules; booking codes and ticket numbers are masked from
speech. The model, permission profiles, MCP tool names and mask patterns are in
`familiar_research/data/agy.yaml`; override them in
`~/.config/familiar/data/familiar_research/agy.yaml`. See ADR 0023 for the limits (Gemini's
own web tools are not covered by agy's permissions).

#### Watched topics

Keep an eye on something for a while, such as an upcoming trip: put a topic file in
`~/.config/familiar/topics/` (start from `familiar_research/data/topic.example.yaml`). It holds an
end date, two daily check times, a short private context, and areas, each with a question,
whether it may ever speak up, and the official sites that can confirm an action. With research
enabled, each check is one agy web search covering every area, run whenever Familiar is on (a
missed time is caught up once). Ask "anything new on the watch?" for the findings and what was
searched; an empty answer is never an all clear. To hear urgent items unprompted at the desk, add
`"topics"` to `[desk] sources`: the companion only speaks when the model's "action" is confirmed
by rules (an allowed area, an official site, your dates or places, first seen), and says the
watch *flagged* a notice worth checking rather than stating it as fact. The watch switches off at
its end date. Topic files and their state stay on your machine (ADR 0024).

### System health (optional)

Ask "how hot is my GPU?", "how much disk is left?" or "how's the machine doing?" at any time, in
games too. With `[system] enabled = true` the companion also speaks up once when something
crosses a line: a drive at its own warning temperature, the CPU or GPU near its limit, or a
local filesystem under 10% free (re-armed above 12%). A reading must stay over the line for two
samples, each part speaks at most once every 15 minutes, and these notices never cut into a
game's urgent callouts. Nothing goes into the prompt.

Readings come from hwmon on Linux and need no root; on macOS v1 reports load, memory, disk
space and uptime (no temperatures). Which sensors count, their limits and the spoken names are
in `familiar_system/data/sensors.yaml`: the device's own published limit is used first, then the
file's fallback. Run `familiar system sensors` to see every sensor found, which rule matched and
where it alerts; add rules for other hardware in
`~/.config/familiar/data/familiar_system/sensors.yaml`. Network mounts are never probed (ADR 0025).
