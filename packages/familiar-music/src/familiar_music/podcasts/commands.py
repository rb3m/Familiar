"""`familiar podcast`: subscribe, list, alias, remove and refresh feeds (ADR 0032).

Feed URLs may carry private tokens: output names shows, never URLs.
"""

import argparse
import sqlite3

from familiar.interfaces import PLUGIN_API_VERSION

from ..settings import podcast_settings
from .feeds import FeedError, fetch
from .matching import best_match
from .store import PodcastStore, default_path


async def _add(store, settings, args):
    try:
        feed = await fetch(args.url, settings)
    except FeedError as exc:
        print(f"Could not add the feed: {exc}")
        return 1
    try:
        feed_id = store.add_feed(args.url, feed)
    except sqlite3.IntegrityError:
        print("That feed is already subscribed.")
        return 1
    if args.alias:
        store.set_aliases(feed_id, args.alias)
    newest = feed.episodes[0].title if feed.episodes else "no episodes yet"
    print(f"Added {feed.title}: {len(feed.episodes)} episodes, all played except the newest.")
    print(f"Unplayed: {newest}")
    return 0


def _list(store, _settings, _args):
    shows = store.shows()
    if not shows:
        print("No podcasts yet: familiar podcast add <rss-url>")
    for show in shows:
        aliases = f"  (aliases: {', '.join(show.aliases)})" if show.aliases else ""
        print(f"{show.title}: {show.unplayed} unplayed{aliases}")
    return 0


def _find(store, name):
    show = best_match(name, store.shows())
    if show is None:
        print(f"No podcast matches {name!r}.")
    return show


def _alias(store, _settings, args):
    show = _find(store, args.show)
    if show is None:
        return 1
    store.set_aliases(show.id, args.alias)
    print(f"{show.title} aliases: {', '.join(args.alias) or '(none)'}")
    return 0


def _remove(store, _settings, args):
    show = _find(store, args.show)
    if show is None:
        return 1
    store.remove_feed(show.id)
    print(f"Removed {show.title} and its listening history.")
    return 0


async def _refresh(store, settings, _args):
    for show in store.shows():
        try:
            feed = await fetch(show.url, settings)
        except FeedError as exc:
            print(f"{show.title}: not refreshed ({exc})")
            continue
        print(f"{show.title}: {store.merge(show.id, feed)} new episode(s)")
    return 0


HANDLERS = {"add": _add, "list": _list, "alias": _alias, "remove": _remove, "refresh": _refresh}


class PodcastCommand:
    name = "podcast"
    api_version = PLUGIN_API_VERSION
    help = "Manage podcast subscriptions"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="subcommand", required=True)
        add = sub.add_parser("add", help="Subscribe to an RSS feed (all but the newest played)")
        add.add_argument("url")
        add.add_argument("--alias", action="append", default=[], help="Spoken name; repeatable")
        sub.add_parser("list", help="Shows and unplayed counts")
        alias = sub.add_parser("alias", help="Replace a show's spoken aliases")
        alias.add_argument("show")
        alias.add_argument("alias", nargs="*")
        remove = sub.add_parser("remove", help="Unsubscribe and forget its history")
        remove.add_argument("show")
        sub.add_parser("refresh", help="Fetch every feed now")

    async def run(self, args: argparse.Namespace, config) -> int:
        settings = podcast_settings(
            {k: v for k, v in getattr(config, "podcasts", {}).items() if k != "enabled"}
        )
        store = PodcastStore(default_path(settings))
        try:
            result = HANDLERS[args.subcommand](store, settings, args)
            if hasattr(result, "__await__"):
                result = await result
            return result
        finally:
            store.close()
