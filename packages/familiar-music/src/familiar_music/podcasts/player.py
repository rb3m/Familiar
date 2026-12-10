"""A second mpv, on its own socket, that streams one episode at a time (mpv 0.38+).

mpv's `end-file` event says why a file stopped (`eof`, `error`, `stop`, ...). Only the event for
the file we loaded last counts, matched by the `playlist_entry_id` that `loadfile` returns.
"""

from dataclasses import dataclass

from ..mpv import MpvError, MpvPlayer

_LOADING = object()  # the loadfile reply (with its entry id) has not arrived yet


@dataclass(frozen=True)
class Playback:
    idle: bool
    paused: bool
    position_s: float | None
    duration_s: float | None
    ended: str | None = None  # end-file reason of the current load, once it stopped


class PodcastPlayer(MpvPlayer):
    def __init__(self, settings: dict):
        super().__init__({"socket_name": settings["socket_name"]}, resolver=lambda uri: None)
        self._entry = None
        self._early: dict = {}  # end-file events seen before our loadfile reply was handled
        self.ended: str | None = None

    async def load(self, url: str, start_s: float, *, paused: bool) -> None:
        self.ended, self._entry, self._early = None, _LOADING, {}
        await self._request("set_property", "pause", paused)
        data = await self._request("loadfile", url, "replace", -1, f"start={max(0.0, start_s):.1f}")
        self._entry = data.get("playlist_entry_id") if isinstance(data, dict) else None
        # A very short file can end before this coroutine resumes: its event waits here.
        self.ended = self._early.pop(self._entry, None) if self._entry is not None else None
        self._early = {}

    async def playback(self) -> Playback:
        idle = await self._get_optional("idle-active")
        return Playback(
            idle=bool(idle),
            paused=bool(await self._get_optional("pause")),
            position_s=await self._get_optional("time-pos"),
            duration_s=await self._get_optional("duration"),
            ended=self.ended,
        )

    async def seek_back(self, seconds: float) -> None:
        try:
            await self._request("seek", -abs(seconds), "relative")
        except MpvError:  # nothing seekable loaded yet
            return

    async def stop(self) -> None:
        await self._request("stop")

    def _deliver(self, message):
        if message.get("event") == "end-file":
            self._end_file(message)
            return
        super()._deliver(message)

    def _end_file(self, message):
        if self._entry is _LOADING:
            # The replaced file, or ours if it ended very fast; sorted out once the id is known.
            self._early[message.get("playlist_entry_id")] = message.get("reason") or "unknown"
            return
        if self._entry is not None and message.get("playlist_entry_id") != self._entry:
            return
        self.ended = message.get("reason") or "unknown"
