from __future__ import annotations

import unittest

from paging import posts_to_save, should_load_more


def page(*ids, pinned=()):
    return [{"id": n, "is_pinned": 1} if n in pinned else {"id": n} for n in ids]


class TestShouldLoadMore(unittest.TestCase):
    def test_first_run_one_page(self):
        self.assertFalse(should_load_more(page(*range(30, 20, -1)), None, 1))

    def test_stops_when_known_post_reached(self):
        self.assertFalse(should_load_more(page(*range(30, 20, -1)), 25, 1))

    def test_continues_when_all_new(self):
        self.assertTrue(should_load_more(page(*range(30, 20, -1)), 20, 1))

    def test_pinned_old_post_does_not_stop(self):
        items = page(5, *range(30, 20, -1), pinned=(5,))
        self.assertTrue(should_load_more(items, 20, 1))

    def test_cap_reached(self):
        self.assertFalse(should_load_more(page(*range(30, 20, -1)), 20, 20))

    def test_short_page_stops(self):
        self.assertFalse(should_load_more(page(*range(30, 25, -1)), 20, 1))


class TestPostsToSave(unittest.TestCase):
    def test_first_run_returns_all(self):
        items = page(3, 2, 1)
        self.assertEqual(posts_to_save(items, None, set()), items)

    def test_pinned_post_not_resaved_as_new(self):
        items = page(5, 30, 29, pinned=(5,))
        self.assertEqual([p["id"] for p in posts_to_save(items, 20, {5})], [30, 29])

    def test_new_pinned_saved(self):
        items = page(5, 30, pinned=(5,))
        self.assertEqual([p["id"] for p in posts_to_save(items, 20, set())], [5, 30])

    def test_filters_old(self):
        self.assertEqual([p["id"] for p in posts_to_save(page(30, 20, 10), 20, set())], [30])

    def test_posts_to_save_dedupes_across_pages(self):
        items = page(30, 29) + page(29, 28)
        self.assertEqual([p["id"] for p in posts_to_save(items, 20, set())], [30, 29, 28])


if __name__ == "__main__":
    unittest.main()
