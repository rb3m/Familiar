# GUI launcher API (contract between `packages/familiar/src/familiar/gui/server.py` and `static/`)

`familiar gui [--port 8765] [--no-browser] [--config PATH] [--session PATH]` starts an aiohttp
server bound to 127.0.0.1 only, generates a random per-launch token, and opens
`http://127.0.0.1:PORT/?token=T` (an app-mode window via chromium/google-chrome/brave/msedge
`--app=URL` when available, else the default browser). Static files (`index.html`, `app.js`,
`style.css`, `familiar.svg`) are served from `/` without a token. `--session` chooses the
session file the launcher edits and starts with (default `~/.config/familiar/session.toml`).

## Auth
Every `/api/*` request must carry header `X-Familiar-Token: T` (EventSource: query `?token=T`).
Requests with a wrong/missing token, or an `Origin` header that is not this server's own origin,
get `403`. The frontend reads the token from `location.search` once, keeps it in memory and in
`sessionStorage` (so a reload of that tab works), and then removes it from the address bar.
After boot it removes the token from the address bar before loading plugin panels.

## Errors
Non-2xx responses have JSON `{"error": "human readable message"}`.

## Endpoints
- `GET /api/ptt` → `{"bindings": [{"backend", "settings", "label"}], "detectable": bool,
  "kinds": ["mouse", "key"], "kind": "mouse" | "key" | "joystick" | null}`.
  Labels include `Mouse button 4`, `BTN_TRIGGER on Thrustmaster`, `Key Ctrl+F12`, and
  `Terminal (Enter)`. `kinds` lists platform detection options (macOS: mouse/key;
  Linux: joystick/key/mouse; others: empty); `kind` is the first option or null for older clients.
- `POST /api/ptt/detect` body `{"timeout": 30, "kind": "key"}` (optional, positive seconds, at most 60)
  → waits for one press and returns one proposal: `{"backend", "settings", "label",
  "detectable", "kind", "kinds"}`,
  without saving. `409` while a session or detection is running; `408` on timeout.
  Optional `kind` defaults to the first platform kind; unsupported kinds return `400`.
  Key detection consumes only F1-F20/keypad keys and passes other keys through; it records
  held modifiers, e.g. `{"key": 111, "modifiers": ["control"]}`.
  Mouse detection consumes spare buttons to prevent back/forward navigation.
- `PUT /api/ptt` body `{"bindings": [{"backend", "settings"}, ...]}` → validates and saves to the server's config
  path, reloads its PTT config, and returns the same shape as GET. Mouse requires an integer
  `button >= 2` and optional boolean `consume` (default true). Key requires an integer
  `key` in the F1-F20/keypad virtual-keycode mapping, optional `modifiers` (a list of
  `control`, `option`, `shift`, `command`; matched exactly, so plain F12 stays free when Ctrl+F12
  is assigned) and optional boolean `consume` (default true), with no other settings; evdev requires nonempty
  `device` and `button` strings; terminal accepts empty settings. `400` on invalid input,
  `409` while a session or detection runs. Session start is also blocked during detection.
  The list must be nonempty, with no duplicate effective bindings; terminal must be the sole
  binding. Assignment adds a proposal; Save appends it (replacing the terminal default), and
  Remove saves the remaining list. The last binding cannot be removed. Terminal-only sessions
  cannot start from the GUI. Saves replace legacy PTT tables with `[[ptt.bindings]]` tables.
  All PTT endpoints use the token and origin checks described above.
- `GET /api/state` → `{"games": [{"id": "ats", "name": "American Truck Simulator", "icon": "🚛"}, ...],
  "personas": [PersonaSummary], "languages": [{"id": "en", "name": "English"}, ...],
  "defaults": {"game": "ats" | null, "persona": "mira", "language": "en"},
  "session": Session, "quota": {"used": 120, "limit": 10000} | null}`
  - `PersonaSummary` = `{"id", "display_name", "source", "truthfulness", "chattiness",
    "languages": ["en", "ja"], "roles": {"elite": "the ship's onboard AI", ...},
    "aliases": {"en": ["Mira"], ...}, "builtin": bool, "overrides_builtin": bool}`;
    `roles` maps game ids to the persona's role in that game (shown in the crew picker);
    `aliases` maps languages to the names the crew answers to. `builtin` = shipped
    in `packages/familiar/src/familiar/personas/` (read-only; editing saves a user copy with the same id, which then
    takes precedence); `overrides_builtin` = a user copy shadowing a shipped persona (DELETE
    restores the original, so the UI labels it "Reset to built-in").
  - `Session` = `{"running": bool, "game": str | null, "persona": str | null, "language": str | null,
    "crew": [str, ...] | null, "carrier": str | null, "dj": str | null, "banter": int | null,
    "started_at": ISO-8601 | null, "exit_code": int | null}`. `persona` mirrors `carrier` for
    older clients; a legacy start reports a crew of one with `banter` null.
  - Game names: ats "American Truck Simulator", ets2 "Euro Truck Simulator 2"; unknown ids
    title-cased. The list comes from installed `familiar.games` plugins.
- `GET /api/languages` → `[{"id": "en", "name": "English", "native": "English"}, ...]`
  from packaged data plus user overrides, read afresh. `/api/state` includes the same catalog.
- `POST /api/languages` body `{"code": "pt-BR", "name": "Portuguese", "native": "Português" (optional)}`
  → `200 {"id": "pt-BR", "name": "Portuguese", "native": "Português"}`; native defaults to name.
  Codes use 2–3 letters with an optional uppercase two-letter or three-digit region. Names must
  be non-empty strings. Invalid input returns `400`; the usual token and origin checks apply.
  Saves only user changes to `~/.config/familiar/data/familiar/languages.yaml` (or
  `$FAMILIAR_DATA_DIR/familiar/languages.yaml`), preserving other overrides. Enable the language
  and configure its voices in each persona that will use it.
- `GET /api/personas/{id}` → full persona as JSON (same keys as the YAML) + `"builtin": bool`
  and `"overrides_builtin": bool`. This includes optional `tastes`, e.g.
  `{"music": ["70s city pop"]}`; the editor's "Music taste" box edits `tastes.music` and keeps
  other topics.
- `PUT /api/personas/{id}` body = full persona JSON → validated with the persona loader rules;
  saved as YAML in the user personas dir; `200` → PersonaSummary; `400` on validation error.
  The id in the URL wins over any id in the body. Ids: `^[a-z0-9][a-z0-9_-]{0,39}$`.
- `DELETE /api/personas/{id}` → user personas only (`400` for a builtin without a user copy);
  deleting a user copy of a builtin restores the builtin.
- `POST /api/personas/draft` body `{"character": "Sherlock Holmes", "source": "Arthur Conan Doyle"
  (optional), "notes": "..." (optional)}` → the LLM drafts a persona (JSON in the same shape,
  validated, NOT saved) → `200` persona JSON; `502` with error if the LLM output is unusable.
  Draft voices: Gemini names outside the known list become "Kore"; ElevenLabs is always null
  (the LLM cannot know the user's voice library).
- `GET /api/voices` → `{"gemini": ["Achernar", "Kore", ...30 names], "elevenlabs":
  [{"id", "name", "labels": {...}}] , "elevenlabs_error": str | null, "local": [voice ids] |
  null, "local_error": str | null}`. `local` comes from the voice server's `/v1/status`
  (cached 10 s, as `/api/local-voice`); `null` when no `local` TTS backend is configured,
  `[]` plus `local_error` when the server can't be asked. The persona editor shows a Local
  column when `local` is not null or the persona already names a local voice. Each enabled
  language row can preview its voices and request a new in-character line.
- `POST /api/voices/test` body `{"backend": "elevenlabs" | "gemini" | "local", "voice":
  "id-or-name", "language": "en", "text": "optional sample", "persona": {...}, "new_line": true}`.
  With a persona, the LLM writes a greeting in the selected language using the editor's current
  values, including unsaved edits. Invalid personas return `400`. The line is reused across voices
  and restarts for the same name, prompt, style rules, truthfulness, and language. Set `new_line`
  to `true` to replace it. Omit `persona` to speak `text` directly. If generation fails, the
  supplied `text` plays with `fallback: true`.
  `200 {"ok": true, "text": "line as written", "fallback": false, "cached": false}`.
  Playback uses this machine's speakers and waits for a local model to load when needed.
  The disk cache in `$XDG_CACHE_HOME/familiar/voice-samples` (default
  `~/.cache/familiar/voice-samples`) stores the generated lines and up to 200 audio files.
  `cached: true` means the audio matched the backend, voice, language, and spoken text and
  played without a TTS request.
- `GET /api/session/settings` → the launcher's saved selections. With no session file: derived
  defaults (`200 {"version": 3, "game", "crew": [config persona], "language", "carrier",
  "dj": [config persona], "banter": 2, "stereo": false, "seats": {"<carrier>": 0.0}, "problems": []}`). With a valid
  file: its values plus `"problems": []` (version 1 files load with `"stereo": false` and
  default seats; files without `dj` report the carrier). With an
  invalid file: `200` with the raw values that parsed plus `"problems": [...]` (schema and
  persona problems, reported together) so the UI can show and repair them. Never writes.
- `PUT /api/session/settings` body `{"version": 3, "game": "ats" | null, "crew": ["mira", ...1-3
  unique persona ids], "language": "en", "carrier": "<a crew member>", "dj": "<a crew member>"
  (optional, defaults to the carrier), "banter": 0-10,
  "stereo": bool, "seats": {"<crew id>": pan}}` — `stereo` (optional, default `false`) turns on
  spatial placement; `seats` (optional) maps crew ids to a pan from -1.0 (left) to 1.0 (right),
  with missing members defaulted (carrier 0.0, others alternating +0.7, -0.7 in roster order) and
  non-crew keys rejected →
  validated with the session-settings rules (all problems at once, including personas without a
  voice for the language) → `400 {"error", "problems": [...]}` or an atomic save (always written
  as version 2) → `200` with the saved settings.
- `POST /api/session/start` with no body (or `{}`): load and validate the session file; `400
  {"error", "problems": [...]}` if missing or invalid; otherwise spawn `familiar voice
  --session PATH [--config ...]` — the file is the single source, so no `--persona`/`--game`/
  `--language` flags are passed → `200` Session; `409` if one is already running. The legacy
  body `{"game": "ats" | null, "persona": "mira", "language": "en"}` still works: it starts a
  crew of one via CLI flags and writes nothing.
- `POST /api/session/stop` → `200` Session (graceful SIGINT, then terminate after 20 s and kill
  after another 2 s; the grace period includes the trip summary's 15-second deadline).
- `POST /api/shutdown` → stops any session and exits the server (`200` then exit).
- `GET /api/events?token=T` (Server-Sent Events). Event types:
  - `line`: `{"stream": "stdout" | "stderr", "text": "...", "ts": ISO-8601}`, one per output line
    of the session. Lines look like `You: ...`, `Mira: ...`, `Mira (event: fuel_low): ...`,
    `listening…`, `Voice error: ...`, or other diagnostics.
  - `session`: Session (sent on connect and whenever it changes).
  - `ping`: `{}` every 15 s.
  On connect the server first replays the last 200 `line` events of the current/last session.

## Plugin panels

- `GET /api/panels` returns `{"panels": [{"name", "title"}]}` for the installed launcher panels.
- `POST /api/panels/{name}/{action}` accepts a JSON object and returns a JSON object. Action names
  match `^[a-z][a-z0-9_]{0,31}$`. Requests use the standard token and origin checks. The server
  serializes actions per panel and applies a 120-second timeout. Unknown panels or actions return
  `404`. A `PanelError` supplies its own status and message. Unexpected failures return
  `500 {"error": "Panel action failed"}`.
- `GET /panels/{name}/panel.js` serves the panel's JavaScript without a token. Symlinks are refused
  anywhere within the panel's static directory.

The Podcasts panel manages subscriptions while a session is running. Its `list` action returns
`{"shows": [...]}` with each show's `id`, `title`, `aliases`, `unplayed` count and ISO 8601
`refreshed_at` timestamp (or null). `add` accepts `{"url", "aliases"}` with optional aliases and
returns `{"show", "newest"}`. `alias` replaces aliases for an integer `id`, `remove` deletes the
show and its listening history by `id`, and `refresh` returns `{"results": [...]}` with an added
count or error for each show. Feed and enclosure URLs are excluded from responses.

## Lifecycle
The server owns at most one session subprocess (`python -m familiar voice ...`, unbuffered). It
survives page reloads. If no EventSource client has been connected for 10 minutes and no session
is running, the server exits. Closing the server always stops the session.
