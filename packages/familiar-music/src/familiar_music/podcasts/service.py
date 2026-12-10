"""Podcast companion service: voice tools, places kept, quiet while playing (ADR 0032)."""

import asyncio
import logging
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial

from familiar.interfaces import (
    PLUGIN_API_VERSION,
    GameEvent,
    SceneContext,
    ServiceTool,
    ToolSpec,
    spoken,
)

from ..settings import podcast_settings
from .feeds import FeedError, fetch
from .matching import best_match
from .player import PodcastPlayer
from .store import EpisodeRow, PodcastStore, default_path
from .summary import Summarizer

_LOG = logging.getLogger(__name__)

FINISHED = (
    'The crew just finished listening together to the podcast {show}, episode "{title}". '
    "React as listeners: what stood out, opinions, agreement or disagreement, from the show "
    "notes below. If none of it interests you, admit you were bored."
)
BORING = (
    'The crew just finished listening together to the podcast {show}, episode "{title}". '
    "There is nothing in the show notes to discuss: grumble briefly about how boring it was."
)
RESUME_OFFER = (
    'Last session the crew was listening to the podcast {show}, episode "{title}", and stopped '
    "{position} in{left}. Mention it in one short line and offer to continue it; do not start it."
)
ALREADY_PLAYED = (
    "Every episode of this show was already played. Tell the Commander we already listened to "
    "it; play the newest again only if they insist (call again with insist true)."
)


@dataclass(frozen=True)
class Start:
    """A tool decided to play: focus is claimed outside the service lock, then playback starts."""

    episode: EpisodeRow | None  # None: resume the episode already loaded
    start_s: float = 0.0


# Questions anyone in the crew may answer; the rest is the DJ's job (ADR 0018).
EVERYONE = frozenset({"list_podcasts", "podcast_status"})
WAITS_FOR_SILENCE = (
    "The episode starts the moment you stop talking: answer in one short sentence, "
    "and don't describe it."
)


def spoken_date(iso: str) -> str:
    moment = datetime.fromisoformat(iso)
    return f"{moment:%B} {moment.day}, {moment.year}"


class PodcastService:
    name = "podcasts"
    api_version = PLUGIN_API_VERSION
    capabilities = frozenset({"tools", "events", "speech_state"})

    def __init__(
        self,
        settings,
        *,
        store=None,
        player=None,
        fetcher=fetch,
        summarizer=None,
        clock=time.monotonic,
        sleeper=asyncio.sleep,
    ):
        self.settings = podcast_settings(settings)
        self.store = store or PodcastStore(default_path(self.settings))
        self.player = player or PodcastPlayer(self.settings)
        self.fetch = fetcher
        self.summarizer = summarizer or Summarizer(self.settings["summary"])
        self.clock, self.sleep = clock, sleeper
        self.current: EpisodeRow | None = None
        self.playing = False  # False with an episode loaded: the Commander paused it
        self._speech_busy = False
        self._speech_paused = False  # we paused it for someone speaking
        self._position = 0.0
        self._duration: float | None = None
        self._saved_at = float("-inf")
        self._seen_playing = False
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._summaries: dict[int, asyncio.Task] = {}
        self._resume_task: asyncio.Task | None = None
        self._started_at: float | None = None
        self._offered = False
        self._offer_id: int | None = None  # unfinished at start: the previous session's episode
        self._focus = settings.get("audio_focus")
        if self._focus is not None:
            self._focus.register("podcasts", self._release_focus)

    # Context for the Director and prompts

    def quiet_reason(self):
        if self.current is not None and self.playing:
            return "podcast playing"
        return None

    def describe(self):
        if self.current is None:
            return ""
        state = {True: "Podcast playing", False: "Podcast paused"}[self.playing]
        return f'{state}: {self.current.show}, "{self.current.title}" ({self._progress()}).'

    def _progress(self):
        """'12 minutes in of 36 minutes, 24 minutes left'; only the place if length is unknown."""
        where = spoken(self._position, "s") + " in"
        if not self._duration:
            return where
        left = spoken(max(0.0, self._duration - self._position), "s")
        return f"{where} of {spoken(self._duration, 's')}, {left} left"

    def scene_context(self):
        return SceneContext("", ())

    # Tools

    def service_tools(self):
        string = {"type": "string"}
        definitions = {
            "play_podcast": (
                "Play a podcast show: continues its unfinished episode, else its oldest "
                "unplayed one. When every episode was played it answers so; set insist true "
                "only when the Commander insists, to replay the newest.",
                {"show": string, "insist": {"type": "boolean"}},
                ["show"],
            ),
            "resume_podcast": ("Continue the paused or unfinished podcast episode", {}, []),
            "pause_podcast": ("Pause the podcast", {}, []),
            "skip_podcast": (
                "Skip the current podcast episode: marks it played and stops; names the next "
                "unplayed episode without starting it",
                {},
                [],
            ),
            "list_podcasts": ("List podcast shows and their unplayed episodes", {}, []),
            "podcast_status": (
                "The loaded podcast episode: show, title, how far in, its length and time left",
                {},
                [],
            ),
        }
        return [
            ServiceTool(
                ToolSpec(
                    name,
                    description,
                    {
                        "type": "object",
                        "properties": properties,
                        "required": required,
                        "additionalProperties": False,
                    },
                ),
                partial(self._execute, name),
                role=None if name in EVERYONE else "dj",
            )
            for name, (description, properties, required) in definitions.items()
        ]

    async def _execute(self, name, **arguments):
        handlers = {
            "play_podcast": self._play,
            "resume_podcast": self._resume,
            "pause_podcast": self._pause,
            "skip_podcast": self._skip,
            "list_podcasts": self._list,
            "podcast_status": self._status,
        }
        try:
            async with self._lock:
                outcome = await handlers[name](**arguments)
            if isinstance(outcome, Start):
                return await self._begin(outcome)
            return outcome
        except Exception as exc:
            _LOG.debug("Podcast tool %s failed", name, exc_info=True)
            return {"error": f"Podcast player unavailable: {str(exc) or type(exc).__name__}"}

    async def _play(self, show, insist=False):
        match = best_match(show, self.store.shows())
        if match is None:
            names = [row.title for row in self.store.shows()]
            return {"error": f"No podcast matches {show!r}", "shows": names}
        if self.current is not None and self.current.feed_id == match.id:
            return self._resume_loaded()
        episode = self.store.unfinished(match.id) or self.store.oldest_unplayed(match.id)
        if episode is None and not insist:
            newest = self.store.newest(match.id)
            return {
                "status": "already played",
                "show": match.title,
                "newest": newest.title if newest else None,
                "note": ALREADY_PLAYED,
            }
        start = 0.0
        if episode is None:
            episode = self.store.newest(match.id)
        if episode is None:
            return {"error": f"{match.title} has no episodes yet"}
        if episode.position_s > 0:
            start = episode.position_s
        return Start(episode, start)

    async def _resume(self):
        if self.current is not None:
            return self._resume_loaded()
        episode = self.store.unfinished()
        if episode is None:
            return {"error": "No unfinished podcast episode"}
        return Start(episode, episode.position_s)

    def _resume_loaded(self):
        if self.playing:
            return self._now_playing("already playing", resumed=False)
        return Start(None)

    async def _begin(self, start):
        """Claim the speakers outside our lock (ADR 0032), then play only if the music let go."""
        if await self._claim():
            return {"error": "The music did not pause, so the podcast stays off; try again"}
        async with self._lock:
            if start.episode is not None:
                await self._start(start.episode, start.start_s)
                return self._now_playing("playing", resumed=start.start_s > 0)
            if self.current is None:
                return {"error": "No podcast episode is loaded"}
            if not self.playing:
                self.playing = True
                self._speech_paused = True  # resumes once nobody is speaking
                self._resume_when_quiet()
            return self._now_playing("resumed", resumed=True)

    async def _pause(self):
        if self.current is None or not self.playing:
            return {"error": "No podcast is playing"}
        await self._hold()
        return {"status": "Podcast paused", "at": spoken(self._position, "s")}

    async def _skip(self):
        if self.current is None:
            return {"error": "No podcast episode is loaded"}
        skipped = self.current
        await self._stop()
        self._cancel_resume()
        self.current, self.playing, self._speech_paused = None, False, False
        self.store.mark_played(skipped.id)
        following = self.store.oldest_unplayed(skipped.feed_id, exclude=skipped.id)
        return {
            "status": "Skipped and marked played; nothing started",
            "skipped": skipped.title,
            "next_unplayed": following.title if following else None,
        }

    async def _stop(self):
        """Stop, or confirm mpv stopped anyway (a lost reply); otherwise raise for a retry."""
        try:
            await self.player.stop()
        except Exception:
            if not (await self.player.playback()).idle:
                raise

    async def _status(self):
        if self.current is None:
            return {"status": "No podcast episode is loaded"}
        playback = None
        with suppress(Exception):  # the last known place still answers if mpv is slow
            playback = await self._refresh_position()
        if playback is not None and playback.idle and (self._seen_playing or playback.ended):
            # Ended or failed since the last poll: the poll records it (and its finish scene).
            return {"status": "The episode has just stopped", "episode": self.current.title}
        result = self._now_playing({True: "playing", False: "paused"}[self.playing], resumed=False)
        result["position"] = spoken(self._position, "s")
        if self._duration:
            result["time_left"] = spoken(max(0.0, self._duration - self._position), "s")
        result.pop("note", None)
        return result

    async def _list(self):
        shows = [
            {"show": row.title, "unplayed": row.unplayed, "aliases": list(row.aliases)}
            for row in self.store.shows()
        ]
        return {"shows": shows, "now": self.describe() or "No podcast loaded"}

    def _now_playing(self, status, *, resumed):
        episode = self.current
        result = {
            "status": status,
            "show": episode.show,
            "episode": episode.title,
            "published": spoken_date(episode.published),
            "length": spoken(self._duration, "s"),
            "unplayed_in_show": self._unplayed(episode.feed_id),
        }
        if resumed and self._position > 0:
            result["continuing_from"] = spoken(self._position, "s")
        if self._speech_paused:
            result["note"] = WAITS_FOR_SILENCE
        return result

    def _unplayed(self, feed_id):
        return next((row.unplayed for row in self.store.shows() if row.id == feed_id), 0)

    # Playback

    async def _claim(self):
        """Sources that failed to pause; claim only outside our lock (ADR 0032)."""
        if self._focus is None:
            return []
        return await self._focus.claim("podcasts")

    async def _release_focus(self):
        async with self._lock:
            if self.current is not None and self.playing:
                await self._hold()

    async def _start(self, episode, start):
        self._save_place()
        self._cancel_resume()
        await self.player.load(episode.url, start, paused=self._speech_busy)
        self._offered = True  # a chosen episode replaces the "last time" offer
        self.current, self.playing = episode, True
        self._speech_paused = self._speech_busy
        self._position, self._duration = start, episode.duration_s
        self._seen_playing, self._loaded_at = False, self.clock()
        self._saved_at = self.clock()
        self._summarize_later(episode)

    async def _hold(self):
        """The Commander's pause, or music taking over: keep the place, resume only on request."""
        self._cancel_resume()
        await self.player.pause()
        await self._refresh_position()
        self.playing = False
        self._speech_paused = False
        self._save_place()

    async def _refresh_position(self):
        playback = await self.player.playback()
        if playback.position_s is not None:
            self._position = playback.position_s
        if playback.duration_s:
            self._duration = playback.duration_s
        return playback

    def _save_place(self):
        if self.current is None or self._position <= 0:
            return
        self.store.save_position(self.current.id, self._position)
        self._saved_at = self.clock()

    def _summarize_later(self, episode):
        long_notes = len(episode.notes) > self.settings["summarize_over_chars"]
        known = episode.summary or episode.id in self._summaries
        if not long_notes or known or not self.summarizer.enabled:
            return
        self._summaries[episode.id] = self._spawn(self._summarize(episode))

    async def _summarize(self, episode):
        summary = await self.summarizer.summarize(episode.notes)
        if summary:
            self.store.save_summary(episode.id, summary)

    def _spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def poll(self):
        """One playback check; returns the end-of-episode event when it just finished."""
        async with self._lock:
            finished = await self._check_playback()
        if finished is None:
            return None
        await self._await_summary(finished.id)  # outside the lock: tools stay responsive
        return self._finished_event(self.store.episode(finished.id) or finished)

    async def _check_playback(self):
        if self.current is None:
            return None
        playback = await self._refresh_position()
        self._seen_playing |= playback.position_s is not None
        if not playback.idle:
            due = self.clock() - self._saved_at >= self.settings["position_save_s"]
            if self.playing and due:
                self._save_place()
            return None
        opening = self.clock() - self._loaded_at < 15
        if not self._seen_playing and playback.ended is None and opening:
            return None  # mpv still opening the stream
        return self._ended(playback.ended)

    def _ended(self, reason):
        """Finished means mpv reached the end (eof) of a stream that played, near its length."""
        episode = self.current
        finished = self._finished(reason)
        if not finished:
            _LOG.warning("Podcast %s stopped early (%s); place kept", episode.show, reason)
            self._save_place()
        self._cancel_resume()
        self.current, self.playing, self._speech_paused = None, False, False
        if not finished:
            return None
        self.store.mark_played(episode.id)
        return episode

    def _finished(self, reason):
        """eof: finished, unless we saw it playing far from the end (a stream cut short).

        No reason (mpv without entry ids): only a stream seen playing, near its end.
        """
        if reason not in {"eof", None}:
            return False
        if reason is None and not self._seen_playing:
            return False
        if not self._seen_playing or self._duration is None:
            return reason == "eof"
        margin = min(self.settings["finished_margin_s"], self._duration * 0.1)
        return self._position >= self._duration - margin

    async def _await_summary(self, episode_id):
        task = self._summaries.get(episode_id)
        if task is None:
            return
        # asyncio.wait neither raises on timeout nor on the task's own failure, but our own
        # cancellation (the session stopping) still propagates.
        await asyncio.wait({task}, timeout=self.settings["summary_wait_s"])

    def _finished_event(self, episode):
        # Boredom is judged on the notes themselves; a summary is short by design.
        boring = len(episode.notes.strip()) < self.settings["notes_min_chars"]
        notes = (episode.summary or episode.notes).strip()[: self.settings["notes_max_chars"]]
        template = {True: BORING, False: FINISHED}[boring]
        data = {
            "summary": template.format(show=episode.show, title=episode.title),
            "scene": True,
            "cue": True,
            "companion_service": True,
            "lean": "dj",
            "ttl_s": 180,
        }
        if not boring:
            data["facts"] = [notes]
        return GameEvent("podcast_finished", "notable", data, datetime.now(UTC))

    def _resume_offer(self):
        self._offered = True
        episode = self.store.episode(self._offer_id) if self._offer_id is not None else None
        if episode is None or episode.position_s <= 0:
            return None
        left = ""
        if episode.duration_s:
            left = f" ({spoken(episode.duration_s - episode.position_s, 's')} left)"
        summary = RESUME_OFFER.format(
            show=episode.show,
            title=episode.title,
            position=spoken(episode.position_s, "s"),
            left=left,
        )
        data = {
            "summary": summary,
            "cue": True,
            "companion_service": True,
            "speaker": "dj",
            "ttl_s": 120,
        }
        return GameEvent("podcast_resume_offer", "ambient", data, datetime.now(UTC))

    def _capture_offer(self):
        """The episode left unfinished by the previous session, if any."""
        unfinished = self.store.unfinished()
        self._offer_id = unfinished.id if unfinished is not None else None

    def _offer_due(self):
        """Once per session, after the delay, while nothing is loaded."""
        delay = self.settings["resume_offer_delay_s"]
        waited = self.clock() - self._started_at >= delay
        return not self._offered and self.current is None and waited

    # Feeds

    async def refresh(self):
        for show in self.store.shows():
            try:
                feed = await self.fetch(show.url, self.settings)
            except FeedError as exc:
                _LOG.warning("Podcast feed %s not refreshed: %s", show.title, exc)
                continue
            added = self.store.merge(show.id, feed)
            if added:
                _LOG.info("Podcast %s: %d new episode(s)", show.title, added)

    async def _refresh_forever(self):
        while True:
            try:
                await self.refresh()
            except Exception:
                _LOG.warning("Podcast refresh failed", exc_info=True)
            await self.sleep(self.settings["refresh_s"])

    # Service lifecycle

    async def events(self):
        self._started_at = self.clock()
        self._capture_offer()
        self._spawn(self._refresh_forever())
        while True:
            event = None
            try:
                event = await self.poll()
                if event is None and self._offer_due():
                    event = self._resume_offer()
            except Exception:
                _LOG.debug("Podcast poll failed", exc_info=True)
            if event is not None:
                yield event
            await self.sleep(self.settings["poll_interval_s"])

    async def speech_state(self, state):
        busy = state.listening or state.speaking or state.critical
        async with self._lock:
            self._speech_busy = busy
            if busy:
                self._cancel_resume()
            if self.current is None or not self.playing:
                return
            if busy and not self._speech_paused:
                self._speech_paused = True
                await self.player.pause()
                await self._refresh_position()
                return
            if not busy and self._speech_paused:
                self._resume_when_quiet()

    def _resume_when_quiet(self):
        """Push-to-talk hands over to the reply with a brief all-clear: wait out the gap."""
        if self._resume_task is None and not self._speech_busy:
            self._resume_task = asyncio.create_task(self._resume_after_speech())

    def _cancel_resume(self):
        if self._resume_task is not None:
            self._resume_task.cancel()
            self._resume_task = None

    async def _resume_after_speech(self):
        await self.sleep(self.settings["resume_grace_s"])
        async with self._lock:
            self._resume_task = None
            if self._speech_busy or not self._speech_paused or not self.playing:
                return
            if self.current is None:
                return
            self._speech_paused = False
            await self.player.seek_back(self.settings["rewind_s"])
            await self.player.resume()

    async def aclose(self):
        self._cancel_resume()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        try:
            if self.current is not None:
                with suppress(Exception):
                    await self._refresh_position()
                self._save_place()
            await self.player.aclose()
        finally:
            self.store.close()
