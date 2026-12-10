# 0032: Podcasts beside the DJ, with audio focus and a quiet mode

Date: 2026-12-10
Status: Accepted

## Context

The Commander's podcast listening suffers on long trips. The Commander asked for a small
player driven by voice, fed by RSS feeds the Commander supplies:

- On import, every episode except the newest counts as played.
- "Play This Week in Tech" plays the oldest unplayed episode, so a show not heard in a while
  is caught up in order. When nothing is unplayed the companion says "we already listened to that
  one"; if the Commander insists, it plays the newest anyway.
- Pause, resume and skip. A skip marks the episode played. Nothing autoplays: at the end the
  Commander chooses music or the next episode.
- A stopped episode continues from the same point, also in a later session; a companion may say
  "Last time we were listening to…" and the Commander can ask to continue.
- At the end the companions comment, from the show notes (none of the six feeds carries a
  `<podcast:transcript>` tag, checked 2026-12-10). With nothing to comment on, they grumble about
  being bored. Very long notes are summarised by a local Ollama model first.
- No banter during an episode, and other non-critical remarks (game events) are dropped.
  Critical alerts still speak and pause the episode. Anyone speaking pauses it; it resumes about
  5 s back.

## Options

1. Placement: a new package; inside `familiar-music` as a second service; inside `MusicService`.
2. Music/podcast coordination: the podcast service imports the music service; a core audio-focus
   registry handed to both through settings.
3. Silence during an episode: a hard-coded check in the Director for the podcast service; a
   generic, optional `quiet_reason()` on any companion service.
4. End-of-episode commentary: one companion's interjection; a crew scene on a given topic.
5. Long notes: truncate; summarise with the session's LLM; summarise with local Ollama.

## Decision

- **A second service in `familiar-music`** (entry point `podcasts`, enabled with
  `[podcasts] enabled = true`). It reuses the mpv IPC client (a second mpv on its own socket,
  streaming the enclosure URL) without breaking the rule that plugins depend only on
  `familiar.interfaces`, and its event loop is independent of Pear's health parking.
  Subscriptions, episodes, played flags, positions and summaries live in SQLite
  (`familiar/podcasts/podcasts.sqlite` under the state dir: directory 0700, file 0600, WAL,
  5 s busy timeout, `AUTOINCREMENT` ids that are never reused, `user_version` 1). Feed URLs
  (some carry private tokens) never enter the repo; httpx request logs have query strings
  redacted. Items without a guid are keyed by title and date, never the signed enclosure URL.
- **Core `AudioFocus`** (`familiar/audio_focus.py`), passed as `settings["audio_focus"]` like
  `taste_read`. A service registers a release callback and claims focus, outside its own locks,
  before it plays. Claims are serialised and each release is timed out; `claim()` returns the
  sources that failed to pause, and the claimant then refuses to play. Playing an episode pauses
  the music, forgets any pause the DJ meant to undo after speech, and stops autonomous picks and
  idle radio top-ups; choosing music (only when the player is healthy) pauses the episode and
  saves its place. Nothing resumes on its own when focus is lost.
- **Quiet mode.** A service may offer `quiet_reason() -> str | None`. While any service is quiet
  the Director drops every non-critical event (queued and new) and skips banter; quiet time does
  not count as idle time. Events marked `data["requested"]` (an answer the player asked for,
  e.g. a research result) still speak. Podcasts are quiet only while an episode plays or is
  paused for speech; a paused episode is not. Additive, plugin API 2.6.
- **Scene events.** `data["scene"] = True` with a summary makes the interjection a crew scene on
  that topic (the banter scene writer with a fixed topic). It falls back to one companion when
  the crew has one member, when banter is blocked (e.g. a pending action) or when no usable scene
  comes back, and it does not spend the banter budget. The end of an episode emits one as a
  notable cue; the notes, or the Ollama summary when they exceed `summarize_over_chars`, are the
  facts. The summary is made in the background when the episode starts and cached; the finish
  waits up to `summary_wait_s` for one still being written, then uses truncated notes.
- **Tools, DJ role** (relayed by other members, ADR 0027): `play_podcast(show, insist)`,
  `resume_podcast`, `pause_podcast`, `skip_podcast`, `list_podcasts`, and
  `podcast_status` (place, length, time left; like `list_podcasts`, open to the whole crew). The
  prompt context line carries the same place, length and time left. Shows are matched
  loosely by title or alias. A show with an unfinished episode continues it.
- **Skip stops** first (a failed stop changes nothing, for a retry), then marks the episode played
  and names the next unplayed one, so the companion can offer it; it does not start it.
- **Played** means finished or skipped. Finished: mpv's `end-file` event for this load (matched
  by `playlist_entry_id`) says `eof`, the stream actually played, and the place is within
  `finished_margin_s` (at most 10 % of the length) of the end. Errors, replacements and early
  ends keep the place. A replay of a played episode keeps its place too.
- **Speech.** Any of listening, speaking or critical pauses the episode. It resumes `rewind_s`
  back once nobody has spoken for `resume_grace_s`, only if Familiar paused it: push-to-talk
  hands over to the reply with a brief all-clear, which must not resume and rewind twice. Voice
  notifies services concurrently, so a slow player cannot delay the pause.
- **Resume offer.** Once per session, `resume_offer_delay_s` after start, while nothing is
  loaded, the DJ gets an ambient cue about the episode left unfinished by the previous session.
  Starting any episode first cancels the offer.
- Feeds refresh at start and every `refresh_s`; new episodes arrive unplayed. CLI:
  `familiar podcast add|list|alias|remove|refresh`.

## Consequences

- Needs mpv 0.38 or later (`loadfile` with an index and `start=`).
- Every voice reply during an episode pauses it, including the reply that started it; a 5 s
  rewind makes that harmless.
- Ollama is optional: without it long notes are cut at `notes_max_chars`. The model name and URL
  are data (`podcasts.yaml`), not code.
- Any later service (audiobooks, radio) can use audio focus, quiet mode and scene events without
  core changes.

## Who agreed

- Commander: behaviour above (import, catch-up order, insist, pause-and-rewind, drop game
  remarks, resume across sessions, show notes with boredom fallback, DJ role, Ollama for long
  notes).
- Quartermaster (Claude): placement, audio focus, quiet mode, scene events, skip-stops and
  played semantics. The consensus round and review were first skipped (wrongly: schema, API
  contract and concurrency all call for one) and held after the Commander asked.
- agy (gemini-4-neon, medium): agreed with all three core decisions, with changes adopted:
  serialise claims and time out releases; claim outside the service lock; quiet time not idle;
  an exemption for requested results; busy timeout, `user_version`, a private directory. Not
  adopted: "published sorts wrongly" and "the newest is assumed first" (both already normalised).
- Codex (gpt-6.2-sol, medium) review: 12 blocking findings. Fixed as above, except "the resume
  offer can speak over music" (speaking over ducked music is normal); the httpx log leak was
  latent (Familiar configures no logging) and is now redacted. Its re-review found 8 fixes
  partial and 4 new issues; fixed: a closed YouTube Music blocking podcasts, a stale DJ turn
  taking focus, a track-change top-up, per-service speech chains in voice, an end event
  beating the load reply, a lost stop reply, an eof between polls, the offer spent by a failed
  load, short notes judged boring (now only empty notes), and the summary wait swallowing
  shutdown. Left as designed, confirmed by the Commander on 2026-12-10: starting the next episode during the
  summary wait drops the previous episode's comment; a cue whose LLM call is quota-blocked is
  lost, as every event is today.
