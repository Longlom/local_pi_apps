"""Filter posts by the game hashtag (#<game>@beingadik)."""
from __future__ import annotations

import re
from typing import Iterable, Optional

OTHER = "other"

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


def game_counts(posts: list, known: set) -> list:
    """[(slug, n)] for every known game A-Z (0 allowed), then ("other", n)."""
    counts = {k: 0 for k in known}
    other = 0
    for p in posts:
        g = game_of(p.get("text"), known)
        if g is None:
            other += 1
        else:
            counts[g] = counts.get(g, 0) + 1
    return [(k, counts[k]) for k in sorted(counts)] + [("other", other)]
