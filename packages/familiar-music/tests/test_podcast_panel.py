from datetime import UTC, datetime

import pytest
from familiar.config import AppConfig
from familiar.interfaces import PanelError
from familiar_music.podcasts import feeds, panel

FEED_URL = "https://example.org/podcast?token=private"
SECOND_URL = "https://example.org/other?token=other"
ENCLOSURE_URL = "https://example.org/audio?token=private"


def episode(guid, title, day):
    return feeds.Episode(guid, title, ENCLOSURE_URL, datetime(2026, 12, day, tzinfo=UTC), None, "")


@pytest.fixture
def podcast_panel(monkeypatch, tmp_path):
    monkeypatch.setattr(
        panel, "default_path", lambda settings: tmp_path / "state" / "podcasts.sqlite"
    )
    fetched = {
        FEED_URL: feeds.Feed("A show", (episode("new", "Newest", 2), episode("old", "Older", 1))),
        SECOND_URL: feeds.Feed("Other show", (episode("other", "Other episode", 1),)),
    }

    async def fetch(url, settings):
        result = fetched[url]
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(feeds, "fetch", fetch)
    return panel.PodcastPanel(AppConfig(podcasts={"enabled": False})), fetched


async def test_add_list_and_duplicate(podcast_panel):
    plugin, fetched = podcast_panel
    assert await plugin.handle("list", {}) == {"shows": []}
    added = await plugin.handle("add", {"url": FEED_URL, "aliases": [" a ", "", "a", "b"]})
    assert added["newest"] == "Newest"
    show = added["show"]
    assert show == {
        "id": show["id"],
        "title": "A show",
        "aliases": ["a", "b"],
        "unplayed": 1,
        "refreshed_at": show["refreshed_at"],
    }
    assert isinstance(show["id"], int)
    assert datetime.fromisoformat(show["refreshed_at"]).tzinfo is not None
    assert await plugin.handle("list", {}) == {"shows": [show]}
    fetched[FEED_URL] = feeds.FeedError("Unavailable")
    with pytest.raises(PanelError, match="^That feed is already subscribed$") as error:
        await plugin.handle("add", {"url": FEED_URL})
    assert error.value.status == 409


async def test_alias_and_remove(podcast_panel):
    plugin, _ = podcast_panel
    added = await plugin.handle("add", {"url": FEED_URL, "aliases": ["initial"]})
    show_id = added["show"]["id"]
    updated = await plugin.handle(
        "alias", {"id": show_id, "aliases": [" name ", "", "name", "alt"]}
    )
    assert updated["show"]["aliases"] == ["name", "alt"]
    assert await plugin.handle("list", {}) == {"shows": [updated["show"]]}
    assert await plugin.handle("remove", {"id": show_id}) == {"ok": True}
    assert await plugin.handle("list", {}) == {"shows": []}
    for action in ["alias", "remove"]:
        with pytest.raises(PanelError, match="^No such show$") as error:
            await plugin.handle(action, {"id": show_id, "aliases": []})
        assert error.value.status == 404


async def test_refresh_returns_each_result(podcast_panel):
    plugin, fetched = podcast_panel
    await plugin.handle("add", {"url": FEED_URL})
    await plugin.handle("add", {"url": SECOND_URL})
    feed = fetched[FEED_URL]
    fetched[FEED_URL] = feeds.Feed(feed.title, (episode("next", "Next", 3), *feed.episodes))
    fetched[SECOND_URL] = feeds.FeedError("Feed unavailable")
    response = await plugin.handle("refresh", {})
    assert response == {
        "results": [
            {"title": "A show", "added": 1},
            {"title": "Other show", "error": "Feed unavailable"},
        ]
    }
    shows = await plugin.handle("list", {})
    assert [show["unplayed"] for show in shows["shows"]] == [2, 1]


@pytest.mark.parametrize(
    ("action", "payload"),
    [
        ("add", {"url": "file:///etc/passwd"}),
        ("add", {"url": "https://"}),
        ("add", {"url": "https://example.org:bad"}),
        ("add", {"url": FEED_URL, "aliases": "one"}),
        ("alias", {"id": True, "aliases": []}),
        ("alias", {"id": 1, "aliases": [1]}),
        ("remove", {"id": "1"}),
    ],
)
async def test_invalid_payload(podcast_panel, action, payload):
    plugin, _ = podcast_panel
    with pytest.raises(PanelError) as error:
        await plugin.handle(action, payload)
    assert error.value.status == 400


async def test_feed_failure_and_unknown_action(podcast_panel):
    plugin, fetched = podcast_panel
    fetched[FEED_URL] = feeds.FeedError("Feed unavailable")
    with pytest.raises(PanelError, match="^Could not add the feed: Feed unavailable$") as error:
        await plugin.handle("add", {"url": FEED_URL})
    assert error.value.status == 400
    with pytest.raises(PanelError, match="^Unknown panel action$") as error:
        await plugin.handle("unknown", {})
    assert error.value.status == 404
