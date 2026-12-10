"""Long show notes summarised by a local Ollama model; any failure falls back to the notes."""

import logging

import httpx

_LOG = logging.getLogger(__name__)


class Summarizer:
    def __init__(self, settings: dict):
        self.settings = settings

    @property
    def enabled(self) -> bool:
        return bool(self.settings["enabled"])

    async def summarize(self, notes: str) -> str | None:
        if not self.enabled or not notes.strip():
            return None
        body = {
            "model": self.settings["model"],
            "think": False,
            "stream": False,
            "options": {"num_ctx": self.settings["num_ctx"]},
            "messages": [
                {"role": "system", "content": self.settings["prompt"]},
                {"role": "user", "content": notes},
            ],
        }
        url = self.settings["url"].rstrip("/") + "/api/chat"
        try:
            async with httpx.AsyncClient(timeout=self.settings["timeout_s"]) as client:
                response = await client.post(url, json=body)
                response.raise_for_status()
            text = response.json()["message"]["content"].strip()
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            _LOG.info("Show-notes summary unavailable (%s); using the notes", type(exc).__name__)
            return None
        return text or None
