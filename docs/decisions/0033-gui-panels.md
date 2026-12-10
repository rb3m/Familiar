# 0033: Plugin GUI panels

Date: 2026-12-10
Status: Accepted

## Context

The Commander wants a GUI panel to manage podcast feeds (ADR 0032): list shows with unplayed
counts and aliases, add a feed by RSS URL, edit aliases, remove a show, refresh. The GUI lives in
core (`familiar/gui`), which never imports plugin packages, while the podcast store lives in the
`familiar_music` plugin. Feed URLs carry private tokens. The GUI may be open while a voice session
in another process holds the same SQLite file.

## Options

- **A.** Entry point `familiar.gui_panels`: a plugin object answers plain-JSON actions and ships
  its own `panel.js`; core lists panels, dispatches actions behind the token and serves the
  plugin's static files.
- **B.** Declarative schema rendered generically by core.
- **C.** A podcast-specific protocol with endpoints and UI written in core.

## Decision

**A**, with these rules.

- `GuiPanel` protocol in `familiar.interfaces`: `name`, `title`, `api_version`,
  `__init__(config)` (the `AppConfig`, as commands receive it), `async handle(action, payload)
  -> dict`, `static_dir() -> Path`, optional `async close()`. `PanelError(message, status=400)`
  carries user-facing errors. Plugin API 2.7 (additive).
- Loading: like command plugins, a broken panel is logged and skipped. `name` must equal the
  entry-point name, match `^[a-z0-9][a-z0-9_-]{0,39}$` and not be a core view (`play`,
  `personas`).
- Routes: `GET /api/panels` → `{"panels": [{"name", "title"}]}`; `POST
  /api/panels/{name}/{action}` (action `^[a-z][a-z0-9_]{0,31}$`, JSON object in and out), behind
  the token and Origin check; one lock per panel; a 120 s timeout. Unknown panel or action → 404.
  `PanelError` → its status and message. Anything else → 500 `{"error": "Panel action failed"}`,
  logged with exception type, panel and action only, never the message or body (feed and
  database errors can contain tokenised URLs). Static files at `/panels/{name}/`, without a token
  like core static, from the resolved directory with symlinks refused, registered before the
  core static route.
- Front end: `app.js` adds a nav tab per panel and imports `/panels/{name}/panel.js`, which exports
  `mount(container, call)` and may return `{onShow, unmount}`. `call(action, payload)` adds the
  token; the module never receives it. After boot `app.js` strips `?token=` from the address bar
  and history, keeping it in `sessionStorage` for that tab so a reload still works.
- Podcast panel: shows are identified by integer id; responses carry title, aliases, unplayed
  count and last refresh, never feed or enclosure URLs; the URL only travels in the add request.
  Removing asks for confirmation in the page. No 409 while a session runs.
- SQLite shared by two processes: `journal_mode=WAL`, `busy_timeout=5000`, state directory 0700
  so the WAL files stay private; store calls run in a worker thread; feeds are fetched outside
  transactions.

## Consequences

- A plugin's `panel.js` runs same-origin with full DOM access and could read `sessionStorage`.
  Plugins are already trusted Python code; stripping the token mainly keeps it out of the
  address bar and browser history on disk.
- Panels keep the launcher's look by using `style.css` classes; drift is possible.
- A running voice session learns about added or removed feeds at its next refresh or restart.

## Who agreed

- Grok (grok-4.7, high, via Copilot) and agy (gemini-4-neon, medium) both chose A. Grok: integer
  ids, `PanelError`, generic 500s that never echo exception text, WAL plus busy timeout, symlink
  refusal, stripping the token from the URL, a lock per panel. agy: `name` equals the entry name and
  avoids core views, construct with config, `close()`, `{onShow, unmount}` hooks, a 0700 state
  dir, register static before core static, minor API bump (Grok preferred no bump; the project's
  practice is a minor bump for additive interfaces).
- Coordinator (Claude): merged the above; build delegated to Codex.
