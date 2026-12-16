"""Group posts by the game hashtag (#<game>@beingadik)."""
from __future__ import annotations

import re
from typing import Iterable, Optional

OTHER = "Other"

SUFFIXED_RE = re.compile(r"#([0-9A-Za-z]+)_(?i:status|art|custom)@(?i:beingadik)")
BARE_RE = re.compile(r"#([0-9A-Za-z]+)@(?i:beingadik)")


def known_games(texts: Iterable[str]) -> set:
    """Lowercase slugs seen with a _status/_art/_custom tag."""
    known = set()
    for text in texts:
        for m in SUFFIXED_RE.finditer(text or ""):
            known.add(m.group(1).lower())
    return known


def game_of(text: Optional[str], known: set) -> Optional[str]:
    text = text or ""
    m = SUFFIXED_RE.search(text)
    if m:
        return m.group(1).lower()
    for m in BARE_RE.finditer(text):
        slug = m.group(1).lower()
        if slug in known:
            return slug
    return None


def group_posts(posts: list, known: set) -> list:
    """[(slug|OTHER, posts)], A-Z, OTHER last, input order kept within a group."""
    buckets: dict = {}
    for p in posts:
        buckets.setdefault(game_of(p.get("text"), known) or OTHER, []).append(p)
    keys = sorted(k for k in buckets if k != OTHER)
    if OTHER in buckets:
        keys.append(OTHER)
    return [(k, buckets[k]) for k in keys]
