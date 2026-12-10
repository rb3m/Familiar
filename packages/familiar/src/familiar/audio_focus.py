"""One audio source at a time across companion services (ADR 0032).

Core hands the same `AudioFocus` to every service that plays audio, as `settings["audio_focus"]`.
A service registers a release callback once and claims focus right before it starts playing;
every other holder is released (paused, place kept). Nothing resumes on its own.

Claim outside your own locks: a release callback takes its service's lock, and claims are
serialised here, so claiming while holding your lock can deadlock against another claimant.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

_LOG = logging.getLogger(__name__)

Release = Callable[[], Awaitable[None]]
RELEASE_TIMEOUT_S = 8.0


class AudioFocus:
    def __init__(self, release_timeout_s: float = RELEASE_TIMEOUT_S) -> None:
        self._releases: dict[str, Release] = {}
        self._lock = asyncio.Lock()
        self.release_timeout_s = release_timeout_s
        self.owner: str | None = None

    def register(self, name: str, release: Release) -> None:
        self._releases[name] = release

    async def claim(self, name: str) -> list[str]:
        """Release every other source; returns the ones that failed (the claimant should not play).

        A failed or hung release never blocks the claim: it is timed out and reported.
        """
        async with self._lock:
            failed = [other for other in self._releases if other != name]
            failed = [other for other in failed if not await self._release(other)]
            if not failed:
                self.owner = name
            return failed

    async def _release(self, name: str) -> bool:
        try:
            async with asyncio.timeout(self.release_timeout_s):
                await self._releases[name]()
            return True
        except Exception:
            _LOG.warning("Audio source %s did not release focus", name, exc_info=True)
            return False
