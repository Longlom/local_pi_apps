import json
import unittest
from pathlib import Path

from extract import LinkRef, extract_links, parse_post

FIX = Path(__file__).parent / "fixtures"


def load(name):
    with open(FIX / name, encoding="utf-8") as f:
        return json.load(f)


def items_all():
    return load("wall_page1.json")["response"]["items"] + load("wall_page2.json")["response"]["items"]


def first_non_pinned(items):
    return next(i for i in items if not i.get("is_pinned"))


def find(items, post_id):
    return next(i for i in items if i["id"] == post_id)


def size(w, h, url=None):
    return {"url": url or f"https://img/{w}x{h}", "width": w, "height": h}


def photo_att(w, h):
    return {"type": "photo", "photo": {"sizes": [size(w // 2, h // 2), size(w, h)]}}


def base_item(**kw):
    item = {"id": 1, "owner_id": -192514672, "date": 1_700_000_001, "text": "hello"}
    item.update(kw)
    return item


class ExtractTests(unittest.TestCase):
    def test_parse_first_fixture_post(self):
        p = parse_post(first_non_pinned(load("wall_page1.json")["response"]["items"]))
        self.assertEqual(p.owner_id, -192514672)
        self.assertEqual(p.vk_url, f"https://vk.ru/wall-192514672_{p.post_id}")
        self.assertTrue(p.date > 1_700_000_000 and isinstance(p.text, str))

    def test_post_111319_has_five_photos_largest_size(self):
        item = find(items_all(), 111319)
        p = parse_post(item)
        self.assertEqual([i.kind for i in p.images], ["photo"] * 5)
        for img, att in zip(p.images, item["attachments"]):
            best = max(att["photo"]["sizes"], key=lambda s: s["width"] * s["height"])
            self.assertEqual((img.vk_url, img.width, img.height), (best["url"], best["width"], best["height"]))

    def test_extract_links_raw_urls_and_vk_markup(self):
        links = extract_links("see https://store.steampowered.com/app/1/ and [club123|Name] [id5|Bob] https://vk.cc/abc https://store.steampowered.com/app/1/")
        self.assertEqual([(l.url, l.source) for l in links], [
            ("https://store.steampowered.com/app/1/", "text"),
            ("https://vk.cc/abc", "text"),
            ("https://vk.ru/club123", "vk_markup"),
            ("https://vk.ru/id5", "vk_markup"),
        ])

    def test_trailing_punctuation_trimmed(self):
        self.assertEqual(extract_links("(https://patreon.com/x).")[0].url, "https://patreon.com/x")

    def test_public_markup(self):
        self.assertEqual(extract_links("[public9|X]")[0].url, "https://vk.ru/public9")

    def test_parse_repost_uses_copy_history(self):
        item = {"id": 1, "owner_id": -192514672, "date": 1, "text": "",
                "copy_history": [{"id": 9, "owner_id": -5, "text": "orig https://a.b/c",
                                  "attachments": [photo_att(800, 600)]}]}
        p = parse_post(item)
        self.assertTrue(p.is_repost)
        self.assertEqual(p.text, "orig https://a.b/c")
        self.assertIn(("https://vk.ru/wall-5_9", "repost"), [(l.url, l.source) for l in p.links])
        self.assertEqual(len(p.images), 1)

    def test_parse_link_attachment(self):
        item = base_item(attachments=[{"type": "link", "link": {"url": "https://x.y/z", "title": "T",
                "photo": {"sizes": [size(100, 50), size(1000, 500)]}}}])
        p = parse_post(item)
        self.assertIn(LinkRef("https://x.y/z", "attachment", "T"), p.links)
        self.assertEqual(p.images[0].kind, "link")
        self.assertEqual(p.images[0].width, 1000)

    def test_parse_video_only_post(self):
        item = base_item(text="", attachments=[{"type": "video", "video": {"owner_id": -1, "id": 2,
                "image": [{"url": "u1", "width": 320, "height": 240}, {"url": "u2", "width": 1280, "height": 720}]}}])
        p = parse_post(item)
        self.assertEqual(p.images[0].kind, "video_preview")
        self.assertEqual(p.images[0].vk_url, "u2")
        self.assertIn(("https://vk.ru/video-1_2", "video"), [(l.url, l.source) for l in p.links])

    def test_missing_counts_default_zero(self):
        p = parse_post(base_item())
        self.assertEqual((p.likes, p.views, p.reposts, p.comments), (0, 0, 0, 0))

    def test_counts_and_flags_from_fixture_shape(self):
        p = parse_post(base_item(likes={"count": 3}, views={"count": 40}, reposts={"count": 2},
                                 comments={"count": 1}, is_pinned=1))
        self.assertEqual((p.likes, p.views, p.reposts, p.comments), (3, 40, 2, 1))
        self.assertTrue(p.is_pinned)
        self.assertFalse(p.is_repost)
        self.assertEqual(json.loads(p.raw_json)["id"], 1)

    def test_malformed_attachments_are_skipped(self):
        item = base_item(attachments=[
            {"type": "photo"},
            {"type": "video", "video": {"image": [size(320, 240, "vp")]}},
            {"type": "link"},
            photo_att(800, 600),
        ])
        p = parse_post(item)
        self.assertEqual([(i.kind, i.vk_url) for i in p.images],
                         [("video_preview", "vp"), ("photo", "https://img/800x600")])
        self.assertEqual([i.position for i in p.images], [0, 1])
        self.assertEqual([l for l in p.links if l.source == "video"], [])

    def test_balanced_paren_kept_in_url(self):
        self.assertEqual(extract_links("x https://en.wikipedia.org/wiki/X_(game).")[0].url,
                         "https://en.wikipedia.org/wiki/X_(game)")


if __name__ == "__main__":
    unittest.main()
