from __future__ import annotations

import unittest

import addpost
from addpost import parse_post_link


class ParseLinkTests(unittest.TestCase):
    def test_parse_post_link_accepts(self):
        for url in ("https://vk.ru/wall-192514672_111295",
                    "https://vk.com/beingadik?w=wall-192514672_111295",
                    "m.vk.com/wall-192514672_111295",
                    "  http://www.vk.com/wall-192514672_111295?x=1 "):
            self.assertEqual(parse_post_link(url), 111295, url)

    def test_parse_post_link_rejects(self):
        for url in ("https://vk.ru/wall-1_5",
                    "https://vk.ru/wall192514672_5",
                    "https://evil.com/?w=wall-192514672_5",
                    "https://evil.com/wall-192514672_5",
                    "https://vk.com.evil.com/wall-192514672_5",
                    "javascript:alert(1)//vk.com/wall-192514672_5",
                    "ftp://vk.com/wall-192514672_5",
                    "https://vk.ru/wall-192514672_",
                    "https://vk.ru/wall-192514672_5x",
                    "", "hello"):
            self.assertIsNone(parse_post_link(url), url)


class ImageExtTest(unittest.TestCase):
    def test_image_ext(self):
        self.assertEqual(addpost.image_ext(b"\xff\xd8\xff\xe0abc"), "jpg")
        self.assertEqual(addpost.image_ext(b"\x89PNG\r\n\x1a\nxx"), "png")
        self.assertEqual(addpost.image_ext(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "webp")
        self.assertIsNone(addpost.image_ext(b"GIF89a"))
        self.assertIsNone(addpost.image_ext(b"not an image"))
        self.assertIsNone(addpost.image_ext(b""))
