"""Launcher actions for managing podcast subscriptions."""

import asyncio
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import TypeVar
from urllib.parse import urlsplit

from familiar.interfaces import PLUGIN_API_VERSION, PanelError

from familiar_music.settings import podcast_settings

from . import feeds
from .store import PodcastStore, ShowRow, default_path

T = TypeVar("T")


def _summary(show: ShowRow) -> dict:
    return {
        "id": show.id,
        "title": show.title,
        "aliases": list(show.aliases),
        "unplayed": show.unplayed,
        "refreshed_at": show.refreshed_at,
    }


def _show(store: PodcastStore, show_id: int) -> ShowRow:
    show = next((show for show in store.shows() if show.id == show_id), None)
    if show is None:
        raise PanelError("No such show", 404)
    return show


def _show_id(payload: dict) -> int:
    show_id = payload.get("id")
    if type(show_id) is not int:
        raise PanelError("Show id must be an integer")
    return show_id


def _aliases(value: object) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(alias, str) for alias in value):
        raise PanelError("Aliases must be a list of strings")
    return list(dict.fromkeys(alias.strip() for alias in value if alias.strip()))


def _feed_url(value: object) -> str:
    if not isinstance(value, str):
        raise PanelError("Enter an HTTP or HTTPS feed URL")
    url = value.strip()
    try:
        parsed = urlsplit(url)
        valid = parsed.scheme in {"http", "https"} and parsed.hostname and parsed.port != 0
    except ValueError:
        valid = False
    if not valid or any(character.isspace() or ord(character) < 32 for character in url):
        raise PanelError("Enter an HTTP or HTTPS feed URL")
    return url


def _subscribed(store: PodcastStore, url: str) -> bool:
    return any(show.url == url for show in store.shows())


def _add(store: PodcastStore, url: str, feed: feeds.Feed, aliases: list[str]) -> dict:
    try:
        show_id = store.add_feed(url, feed)
    except sqlite3.IntegrityError as exc:
        if not _subscribed(store, url):
            raise
        raise PanelError("That feed is already subscribed", 409) from exc
    if aliases:
        store.set_aliases(show_id, aliases)
    newest = store.newest(show_id)
    return {"show": _summary(_show(store, show_id)), "newest": newest.title if newest else None}


def _set_aliases(store: PodcastStore, show_id: int, aliases: list[str]) -> dict:
    _show(store, show_id)
    store.set_aliases(show_id, aliases)
    return {"show": _summary(_show(store, show_id))}


def _remove(store: PodcastStore, show_id: int) -> None:
    _show(store, show_id)
    store.remove_feed(show_id)


class PodcastPanel:
    name = "podcasts"
    title = "Podcasts"
    api_version = PLUGIN_API_VERSION

    def __init__(self, config) -> None:
        self.settings = podcast_settings(
            {k: v for k, v in config.podcasts.items() if k != "enabled"}
        )
        self.path = default_path(self.settings)

    def static_dir(self) -> Path:
        return Path(__file__).parent / "panel_static"

    async def handle(self, action: str, payload: dict) -> dict:
        handler = {
            "list": self._list,
            "add": self._add,
            "alias": self._alias,
            "remove": self._remove,
            "refresh": self._refresh,
        }.get(action)
        if handler is None:
            raise PanelError("Unknown panel action", 404)
        return await handler(payload)

    async def _store_call(self, operation: Callable[..., T], *args) -> T:
        def run() -> T:
            with closing(PodcastStore(self.path)) as store:
                return operation(store, *args)

        return await asyncio.to_thread(run)

    async def _list(self, payload: dict) -> dict:
        shows = await self._store_call(PodcastStore.shows)
        return {"shows": [_summary(show) for show in shows]}

    async def _add(self, payload: dict) -> dict:
        url = _feed_url(payload.get("url"))
        aliases = _aliases(payload.get("aliases", []))
        if await self._store_call(_subscribed, url):
            raise PanelError("That feed is already subscribed", 409)
        try:
            feed = await feeds.fetch(url, self.settings)
        except feeds.FeedError as exc:
            raise PanelError(f"Could not add the feed: {exc}", 400) from exc
        return await self._store_call(_add, url, feed, aliases)

    async def _alias(self, payload: dict) -> dict:
        return await self._store_call(
            _set_aliases, _show_id(payload), _aliases(payload.get("aliases"))
        )

    async def _remove(self, payload: dict) -> dict:
        await self._store_call(_remove, _show_id(payload))
        return {"ok": True}

    async def _refresh_show(self, show: ShowRow) -> dict:
        try:
            feed = await feeds.fetch(show.url, self.settings)
        except feeds.FeedError as exc:
            return {"title": show.title, "error": str(exc)}
        added = await self._store_call(PodcastStore.merge, show.id, feed)
        return {"title": show.title, "added": added}

    async def _refresh(self, payload: dict) -> dict:
        shows = await self._store_call(PodcastStore.shows)
        return {"results": [await self._refresh_show(show) for show in shows]}
