from __future__ import annotations

import json
import unittest
from pathlib import Path

from extract import parse_post
from games import OTHER, game_of, group_posts, known_games

FIX = Path(__file__).parent / "fixtures"


def fixture_posts():
    out = []
    for name in ("wall_page1.json", "wall_page2.json"):
        items = json.loads((FIX / name).read_text(encoding="utf-8"))["response"]["items"]
        out.extend(parse_post(i) for i in items)
    return out


class GamesTest(unittest.TestCase):
    def test_suffix_tags_group_together(self):
        for suffix in ("status", "art", "custom"):
            text = "x #herotherside_%s@beingadik" % suffix
            self.assertEqual(game_of(text, set()), "herotherside")

    def test_bare_tag_needs_known_game(self):
        self.assertEqual(game_of("#dreamland@beingadik", {"dreamland"}), "dreamland")
        self.assertIsNone(game_of("#dreamland@beingadik", set()))

    def test_character_tag_is_not_a_game(self):
        known = {"herotherside"}
        self.assertEqual(
            game_of("#herotherside_custom@beingadik #sasha@beingadik", known), "herotherside")
        self.assertIsNone(game_of("#sasha@beingadik", known))

    def test_meta_tags_other(self):
        for t in ("#art@beingadik", "#vnblog_awards@beingadik", "#new_games@beingadik"):
            self.assertIsNone(game_of(t, set()))

    def test_empty_text_other(self):
        self.assertIsNone(game_of("", set()))
        self.assertIsNone(game_of(None, set()))

    def test_slug_case_insensitive(self):
        self.assertEqual(game_of("#HeroTherSide_Status@beingadik", set()), "herotherside")
        self.assertEqual(known_games(["#Foo_art@beingadik"]), {"foo"})
        self.assertEqual(game_of("#FOO@beingadik", {"foo"}), "foo")

    def test_group_order(self):
        posts = [{"id": 1, "text": "#b_status@beingadik"},
                 {"id": 2, "text": "#a_status@beingadik"},
                 {"id": 3, "text": "nothing"},
                 {"id": 4, "text": "#a_art@beingadik"}]
        groups = group_posts(posts, known_games(p["text"] for p in posts))
        self.assertEqual([k for k, _ in groups], ["a", "b", OTHER])
        self.assertEqual([p["id"] for p in groups[0][1]], [2, 4])

    def test_fixture_posts_grouped(self):
        posts = fixture_posts()
        known = known_games(p.text for p in posts)
        for p in posts:
            if "_status@beingadik" in p.text:
                self.assertIsNotNone(game_of(p.text, known), p.post_id)
        art_only = [p for p in posts if p.text.count("@beingadik") == 1
                    and "#art@beingadik" in p.text]
        self.assertTrue(art_only)
        for p in art_only:
            self.assertIsNone(game_of(p.text, known))


if __name__ == "__main__":
    unittest.main()
