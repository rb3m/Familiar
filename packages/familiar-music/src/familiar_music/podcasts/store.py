"""Subscriptions, episodes, played flags and places in SQLite (ADR 0032).

The file holds feed URLs, some with private tokens: it is created mode 0600, and the default
directory (familiar/podcasts under the state dir) is created 0700, so SQLite's -wal/-shm files
stay private too. WAL and a busy timeout let the GUI
or CLI write while a voice session holds the file. IDs are never reused (AUTOINCREMENT), so a
removed show's late writes cannot land on a new one.
"""

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .feeds import Feed

SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '[]',
    added_at TEXT NOT NULL,
    refreshed_at TEXT
);
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
    guid TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    published TEXT NOT NULL,
    duration_s REAL,
    notes TEXT NOT NULL DEFAULT '',
    summary TEXT,
    played INTEGER NOT NULL DEFAULT 0,
    position_s REAL NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE (feed_id, guid)
);
CREATE INDEX IF NOT EXISTS episodes_unplayed ON episodes (feed_id, played, published);
"""
SCHEMA_VERSION = 1
BUSY_TIMEOUT_MS = 5000

EPISODE_COLUMNS = (
    "e.id, e.feed_id, f.title, e.title, e.url, e.published, e.duration_s, e.notes, e.summary, "
    "e.played, e.position_s"
)


@dataclass(frozen=True)
class ShowRow:
    id: int
    url: str
    title: str
    aliases: tuple[str, ...]
    unplayed: int
    refreshed_at: str | None


@dataclass(frozen=True)
class EpisodeRow:
    id: int
    feed_id: int
    show: str
    title: str
    url: str
    published: str
    duration_s: float | None
    notes: str
    summary: str | None
    played: bool
    position_s: float


def default_path(settings: dict) -> Path:
    if settings.get("database"):
        return Path(settings["database"]).expanduser()
    root = Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser()
    return root / "familiar" / "podcasts" / "podcasts.sqlite"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class PodcastStore:
    def __init__(self, path: Path):
        # Only a directory we create is made private; never chmod someone else's (e.g. home).
        if not path.parent.exists():
            path.parent.mkdir(parents=True)
            os.chmod(path.parent, 0o700)
        path.touch(mode=0o600, exist_ok=True)
        os.chmod(path, 0o600)
        self.db = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, check_same_thread=False)
        self.db.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA foreign_keys = ON")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise sqlite3.DatabaseError(f"Podcast database is newer (v{version}) than this code")
        self.db.executescript(SCHEMA)
        self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        self.db.close()

    # Subscriptions

    def add_feed(self, url: str, feed: Feed) -> int:
        """Subscribe; every episode except the newest starts as played."""
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO feeds (url, title, added_at, refreshed_at) VALUES (?, ?, ?, ?)",
                (url, feed.title, _now(), _now()),
            )
            feed_id = cursor.lastrowid
            self._insert(feed_id, feed, played=True)
            newest = feed.episodes[0].guid if feed.episodes else None
            self.db.execute(
                "UPDATE episodes SET played = 0 WHERE feed_id = ? AND guid = ?", (feed_id, newest)
            )
        return feed_id

    def merge(self, feed_id: int, feed: Feed) -> int:
        """New episodes arrive unplayed; known ones refresh their URL and notes, keeping state.

        A show removed while its feed was being fetched is left alone (returns 0).
        """
        with self.db:
            if not self.db.execute("SELECT 1 FROM feeds WHERE id = ?", (feed_id,)).fetchone():
                return 0
            before = self._count(feed_id)
            self._insert(feed_id, feed, played=False)
            for episode in feed.episodes:
                self.db.execute(
                    "UPDATE episodes SET title = ?, url = ?, notes = ?, duration_s = ? "
                    "WHERE feed_id = ? AND guid = ?",
                    (
                        episode.title,
                        episode.url,
                        episode.notes,
                        episode.duration_s,
                        feed_id,
                        episode.guid,
                    ),
                )
            self.db.execute(
                "UPDATE feeds SET title = ?, refreshed_at = ? WHERE id = ?",
                (feed.title, _now(), feed_id),
            )
            return self._count(feed_id) - before

    def _insert(self, feed_id: int, feed: Feed, *, played: bool) -> None:
        self.db.executemany(
            "INSERT OR IGNORE INTO episodes (feed_id, guid, title, url, published, duration_s, "
            "notes, played, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    feed_id,
                    episode.guid,
                    episode.title,
                    episode.url,
                    episode.published.isoformat(),
                    episode.duration_s,
                    episode.notes,
                    int(played),
                    _now(),
                )
                for episode in feed.episodes
            ],
        )

    def _count(self, feed_id: int) -> int:
        query = "SELECT COUNT(*) FROM episodes WHERE feed_id = ?"
        return self.db.execute(query, (feed_id,)).fetchone()[0]

    def shows(self) -> list[ShowRow]:
        rows = self.db.execute(
            "SELECT f.id, f.url, f.title, f.aliases, "
            "(SELECT COUNT(*) FROM episodes e WHERE e.feed_id = f.id AND e.played = 0), "
            "f.refreshed_at FROM feeds f ORDER BY f.title"
        ).fetchall()
        return [
            ShowRow(id_, url, title, tuple(json.loads(aliases)), unplayed, refreshed)
            for id_, url, title, aliases, unplayed, refreshed in rows
        ]

    def set_aliases(self, feed_id: int, aliases: list[str]) -> None:
        with self.db:
            self.db.execute(
                "UPDATE feeds SET aliases = ? WHERE id = ?", (json.dumps(aliases), feed_id)
            )

    def remove_feed(self, feed_id: int) -> None:
        with self.db:
            self.db.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))

    # Episodes

    def episode(self, episode_id: int) -> EpisodeRow | None:
        return self._one("e.id = ?", (episode_id,), "e.id")

    def oldest_unplayed(self, feed_id: int, *, exclude: int | None = None) -> EpisodeRow | None:
        return self._one(
            "e.feed_id = ? AND e.played = 0 AND e.id IS NOT ?", (feed_id, exclude), "e.published"
        )

    def newest(self, feed_id: int) -> EpisodeRow | None:
        return self._one("e.feed_id = ?", (feed_id,), "e.published DESC")

    def unfinished(self, feed_id: int | None = None) -> EpisodeRow | None:
        """The most recently touched episode left part-way, in one show or any.

        A replay of a played episode counts too: finishing or skipping clears its place.
        """
        where = "e.position_s > 0"
        if feed_id is None:
            return self._one(where, (), "e.updated_at DESC")
        return self._one(where + " AND e.feed_id = ?", (feed_id,), "e.updated_at DESC")

    def _one(self, where: str, params: tuple, order: str) -> EpisodeRow | None:
        row = self.db.execute(
            f"SELECT {EPISODE_COLUMNS} FROM episodes e JOIN feeds f ON f.id = e.feed_id "
            f"WHERE {where} ORDER BY {order} LIMIT 1",
            params,
        ).fetchone()
        if row is None:
            return None
        return EpisodeRow(*row[:9], bool(row[9]), row[10])

    def save_position(self, episode_id: int, position_s: float) -> None:
        with self.db:
            self.db.execute(
                "UPDATE episodes SET position_s = ?, updated_at = ? WHERE id = ?",
                (max(0.0, position_s), _now(), episode_id),
            )

    def mark_played(self, episode_id: int) -> None:
        with self.db:
            self.db.execute(
                "UPDATE episodes SET played = 1, position_s = 0, updated_at = ? WHERE id = ?",
                (_now(), episode_id),
            )

    def save_summary(self, episode_id: int, summary: str) -> None:
        with self.db:
            self.db.execute("UPDATE episodes SET summary = ? WHERE id = ?", (summary, episode_id))
