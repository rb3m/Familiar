"""RSS podcast feeds: fetch and parse into plain episode records.

Feed and enclosure URLs may carry private tokens (e.g. Patreon): never log them.
"""

import hashlib
import html
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
# Common suffixes that only name the format, dropped from spoken show titles.
FORMAT_SUFFIX = re.compile(r"\s*[\(\[](audio|mp3|aac|video|hd|sd)[\)\]]\s*$", re.IGNORECASE)


class RedactQueries(logging.Filter):
    """httpx logs each request URL at INFO; feed tokens live in query strings (e.g. ?auth=)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = tuple(_redact(arg) for arg in record.args)
        return True


def _redact(value):
    text = str(value)
    if "?" not in text:
        return value
    return text.split("?", 1)[0] + "?…"


_REDACT = RedactQueries()
if _REDACT not in logging.getLogger("httpx").filters:
    logging.getLogger("httpx").addFilter(_REDACT)


class FeedError(Exception):
    """The feed could not be fetched or is not a podcast RSS feed."""


@dataclass(frozen=True)
class Episode:
    guid: str
    title: str
    url: str
    published: datetime
    duration_s: float | None
    notes: str


@dataclass(frozen=True)
class Feed:
    title: str
    episodes: tuple[Episode, ...]  # newest first


async def fetch(url: str, settings: dict) -> Feed:
    headers = {"User-Agent": settings["user_agent"]}
    try:
        async with httpx.AsyncClient(
            timeout=settings["fetch_timeout_s"], follow_redirects=True, headers=headers
        ) as client:
            response = await client.get(url)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise FeedError(f"feed answered HTTP {exc.response.status_code}") from None
    except httpx.HTTPError as exc:
        raise FeedError(f"feed unreachable ({type(exc).__name__})") from None
    return parse(response.content)


def parse(content: bytes) -> Feed:
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise FeedError(f"not valid XML: {exc}") from None
    channel = root.find("channel")
    if channel is None:
        raise FeedError("not an RSS feed (no channel)")
    episodes = [episode for item in channel.findall("item") if (episode := _episode(item))]
    episodes.sort(key=lambda episode: episode.published, reverse=True)
    return Feed(show_title(channel.findtext("title") or "Untitled"), tuple(episodes))


def show_title(title: str) -> str:
    return FORMAT_SUFFIX.sub("", title.strip()) or title.strip()


def _episode(item: ET.Element) -> Episode | None:
    enclosure = item.find("enclosure")
    url = enclosure.get("url", "") if enclosure is not None else ""
    if not url:
        return None
    title = (item.findtext("title") or "").strip() or "Untitled episode"
    guid = (item.findtext("guid") or "").strip() or _stable_id(item, title)
    return Episode(
        guid,
        title,
        url,
        _published(item.findtext("pubDate")),
        duration(item.findtext(f"{ITUNES}duration")),
        plain_text(_notes(item)),
    )


def _stable_id(item: ET.Element, title: str) -> str:
    """No guid: title and date, never the enclosure URL (signed URLs rotate)."""
    key = f"{title}\n{(item.findtext('pubDate') or '').strip()}"
    return "familiar:" + hashlib.sha256(key.encode()).hexdigest()[:24]


def _notes(item: ET.Element) -> str:
    for tag in (f"{CONTENT}encoded", "description", f"{ITUNES}summary"):
        text = item.findtext(tag)
        if text and text.strip():
            return text
    return ""


def _published(value: str | None) -> datetime:
    try:
        published = parsedate_to_datetime(value or "")
    except (TypeError, ValueError):
        return datetime.fromtimestamp(0, UTC)
    if published.tzinfo is None:
        return published.replace(tzinfo=UTC)
    return published.astimezone(UTC)


def duration(value: str | None) -> float | None:
    """itunes:duration as seconds, from "1697", "28:17" or "3:21:10"."""
    if not value or not value.strip():
        return None
    try:
        parts = [float(part) for part in value.strip().split(":")]
    except ValueError:
        return None
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds or None


def plain_text(markup: str) -> str:
    """Show notes as plain text: tags out, entities decoded, whitespace collapsed."""
    text = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", markup, flags=re.IGNORECASE)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    lines = (re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)
