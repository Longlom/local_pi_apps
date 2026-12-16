"""Turn a raw VK wall.get item into a ParsedPost."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

VK = "https://vk.ru"
_URL_RE = re.compile(r"https?://[^\s<>\]\[]+")
_MARKUP_RE = re.compile(r"\[(club|public|id)(\d+)\|[^\]]*\]")
_TRAIL = ".,;:!?)»\"'"


@dataclass
class ImageRef:
    position: int
    vk_url: str
    width: int
    height: int
    kind: str  # "photo" | "link" | "video_preview"


@dataclass
class LinkRef:
    url: str
    source: str  # "text" | "attachment" | "vk_markup" | "repost" | "video"
    title: str = ""


@dataclass
class ParsedPost:
    post_id: int
    owner_id: int
    date: int
    text: str
    vk_url: str
    likes: int
    views: int
    reposts: int
    comments: int
    is_repost: bool
    is_pinned: bool
    images: list[ImageRef] = field(default_factory=list)
    links: list[LinkRef] = field(default_factory=list)
    raw_json: str = ""


def largest_size(sizes: list[dict]) -> dict | None:
    sizes = [s for s in (sizes or []) if s.get("url")]
    if not sizes:
        return None
    return max(sizes, key=lambda s: s.get("width", 0) * s.get("height", 0))


_ENTITY_END_RE = re.compile(r"&(?:#\d+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);$")


def trim_url(url: str, html_escaped: bool = False) -> str:
    """Strip trailing punctuation; keep balanced ')' and (if html_escaped) entity ';'."""
    while url and url[-1] in _TRAIL:
        if url[-1] == ")" and url.count("(") >= url.count(")"):
            break
        if html_escaped and url[-1] == ";" and _ENTITY_END_RE.search(url):
            break
        url = url[:-1]
    return url


_trim = trim_url


def extract_links(text: str) -> list[LinkRef]:
    found: list[LinkRef] = []
    for m in _URL_RE.finditer(text or ""):
        url = _trim(m.group(0))
        if url:
            found.append(LinkRef(url, "text"))
    for m in _MARKUP_RE.finditer(text or ""):
        found.append(LinkRef(f"{VK}/{m.group(1)}{m.group(2)}", "vk_markup"))
    return _dedupe(found)


def _dedupe(links: list[LinkRef]) -> list[LinkRef]:
    seen: set[str] = set()
    out = []
    for l in links:
        if l.url not in seen:
            seen.add(l.url)
            out.append(l)
    return out


def _count(item: dict, key: str) -> int:
    v = item.get(key)
    if isinstance(v, dict):
        return int(v.get("count") or 0)
    return int(v or 0)


def _attachments(attachments: list[dict]) -> tuple[list[ImageRef], list[LinkRef]]:
    images: list[ImageRef] = []
    links: list[LinkRef] = []

    def add_image(sizes, kind):
        best = largest_size(sizes)
        if best:
            images.append(ImageRef(len(images), best["url"], best.get("width", 0), best.get("height", 0), kind))

    for att in attachments or []:
        t = att.get("type")
        if t == "photo":
            add_image((att.get("photo") or {}).get("sizes"), "photo")
        elif t == "link":
            link = att.get("link") or {}
            if link.get("url"):
                links.append(LinkRef(link["url"], "attachment", link.get("title", "")))
            add_image((link.get("photo") or {}).get("sizes"), "link")
        elif t == "video":
            v = att.get("video") or {}
            if v.get("owner_id") is not None and v.get("id") is not None:
                links.append(LinkRef(f"{VK}/video{v['owner_id']}_{v['id']}", "video", v.get("title", "")))
            add_image(v.get("image"), "video_preview")
    return images, links


def parse_post(item: dict) -> ParsedPost:
    post_id, owner_id = item["id"], item["owner_id"]
    copy = (item.get("copy_history") or [None])[0]
    src = copy or item
    text = src.get("text", "") or ""

    images, att_links = _attachments(src.get("attachments", []))
    links = extract_links(text) + att_links
    if copy:
        links.append(LinkRef(f"{VK}/wall{copy['owner_id']}_{copy['id']}", "repost"))
    # order: text, markup, attachment, repost/video
    order = {"text": 0, "vk_markup": 1, "attachment": 2, "repost": 3, "video": 3}
    links.sort(key=lambda l: order[l.source])

    return ParsedPost(
        post_id=post_id,
        owner_id=owner_id,
        date=item.get("date", 0),
        text=text,
        vk_url=f"{VK}/wall{owner_id}_{post_id}",
        likes=_count(item, "likes"),
        views=_count(item, "views"),
        reposts=_count(item, "reposts"),
        comments=_count(item, "comments"),
        is_repost=bool(copy),
        is_pinned=bool(item.get("is_pinned")),
        images=images,
        links=_dedupe(links),
        raw_json=json.dumps(item, ensure_ascii=False),
    )
