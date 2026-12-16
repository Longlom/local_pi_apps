"""Helpers for adding posts to the collection by hand."""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import parse_qs, urlsplit

import config

HOSTS = ("vk.ru", "vk.com", "m.vk.com", "www.vk.com")
_REF_RE = re.compile(r"wall(-?\d+)_(\d+)")


def _post_id_from_ref(ref: str) -> Optional[int]:
    m = _REF_RE.fullmatch(ref)
    if m and int(m.group(1)) == config.OWNER_ID:
        return int(m.group(2))
    return None


def parse_post_link(url: str) -> Optional[int]:
    """Post id from a beingadik wall link, or None for anything else."""
    url = (url or "").strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or host not in HOSTS:
        return None
    pid = _post_id_from_ref(parts.path.strip("/"))
    if pid is not None:
        return pid
    for w in parse_qs(parts.query).get("w", []):
        pid = _post_id_from_ref(w)
        if pid is not None:
            return pid
    return None


MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGES = 10
IMAGE_NAME_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def image_ext(data: bytes) -> Optional[str]:
    """jpg|png|webp from magic bytes, or None."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None
