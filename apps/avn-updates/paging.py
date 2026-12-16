"""Pagination stop rule and save selection for the VK wall collector."""
from __future__ import annotations

from typing import Optional

PAGE_SIZE = 10


def should_load_more(
    page_items: list[dict],
    last_id: Optional[int],
    pages_loaded: int,
    max_pages: int = 20,
) -> bool:
    if last_id is None:
        return False
    if pages_loaded >= max_pages:
        return False
    if len(page_items) < PAGE_SIZE:
        return False
    for item in page_items:
        if not item.get("is_pinned") and item["id"] <= last_id:
            return False
    return True


def posts_to_save(
    all_items: list[dict],
    last_id: Optional[int],
    known_ids: set[int],
) -> list[dict]:
    result: list[dict] = []
    seen: set[int] = set()
    for item in all_items:
        pid = item["id"]
        if pid in seen:
            continue
        if last_id is not None:
            if item.get("is_pinned"):
                if pid in known_ids:
                    continue
            elif pid <= last_id:
                continue
        seen.add(pid)
        result.append(item)
    return result
