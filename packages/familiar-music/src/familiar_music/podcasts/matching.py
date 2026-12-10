"""Spoken show names against feed titles and aliases, forgiving speech-to-text spelling."""

import re
from difflib import SequenceMatcher

from .store import ShowRow

FILLER = frozenset({"the", "show", "podcast", "a", "an", "episode", "latest", "new"})
MIN_SCORE = 0.6


def normalize(text: str) -> str:
    words = re.sub(r"[^\w\s]", " ", text.lower()).split()
    return " ".join(word for word in words if word not in FILLER)


def acronym(text: str) -> str:
    return "".join(word[0] for word in re.sub(r"[^\w\s]", " ", text.lower()).split())


def _score(query: str, name: str) -> float:
    target = normalize(name)
    if not query or not target:
        return 0.0
    if query == target or query.replace(" ", "") == acronym(name):
        return 1.0
    if query in target or target in query:
        return 0.9
    return SequenceMatcher(None, query, target).ratio()


def best_match(spoken: str, shows: list[ShowRow]) -> ShowRow | None:
    query = normalize(spoken)
    scored = [
        (max(_score(query, name) for name in (show.title, *show.aliases)), show) for show in shows
    ]
    scored = [(score, show) for score, show in scored if score >= MIN_SCORE]
    if not scored:
        return None
    return max(scored, key=lambda pair: pair[0])[1]
