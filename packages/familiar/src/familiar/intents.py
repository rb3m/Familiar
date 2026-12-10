"""Spot player requests that are a crew role's job, from a data phrase list (ADR 0028)."""

import re
from functools import cache

from familiar.interfaces import load_data


@cache
def _patterns(language: str) -> tuple[tuple[str, re.Pattern], ...]:
    data = load_data("familiar", "action_phrases").value
    lists = {
        role: [phrase for phrase, on in (phrases.get(language) or {}).items() if on]
        for role, phrases in data.items()
    }
    # A role with every phrase switched off has no pattern: an empty one would match anything.
    return tuple((role, _pattern(words)) for role, words in lists.items() if words)


def _pattern(phrases: list[str]) -> re.Pattern:
    words = "|".join(
        re.escape(phrase.casefold()) for phrase in sorted(phrases, key=len, reverse=True)
    )
    return re.compile(rf"(?<!\w)(?:{words})(?!\w)")


# A correction says so up front ("Uh, no, I mean…"): only the opening words are checked.
CORRECTION_WORDS = 6


@cache
def _correction(language: str, kind: str) -> re.Pattern | None:
    """The language's correction openings or blockers ("corrections" / "blockers")."""
    data = load_data("familiar", "correction_phrases").value
    phrases = ((data.get(language) or {}).get(kind)) or {}
    words = [phrase for phrase, on in phrases.items() if on]
    return _pattern(words) if words else None


def action_roles(
    text: str, language: str, previous: frozenset[str] = frozenset()
) -> frozenset[str]:
    """Roles whose job the request names, e.g. {"dj"} for "Ruslana, play some funk".

    A turn naming no job that opens as a correction keeps the previous turn's job:
    "Uh, no, I mean the daily tech news show" after "Let's listen to TTNS".
    """
    folded = text.casefold()
    named = frozenset(role for role, pattern in _patterns(language) if pattern.search(folded))
    if named or not previous or "?" in folded:
        return named
    blockers = _correction(language, "blockers")
    if blockers is not None and blockers.search(folded):
        return named  # a question or a cancellation, even without its question mark
    correction = _correction(language, "corrections")
    opening = " ".join(re.findall(r"\w+", folded)[:CORRECTION_WORDS])
    if correction is not None and correction.search(opening):
        return previous
    return named
