from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import db
from app import make_app
from extract import parse_post
from lock import profile_lock

FIX = Path(__file__).parent / "fixtures"


def fixture_posts():
    items = json.loads((FIX / "wall_page1.json").read_text(encoding="utf-8"))["response"]["items"]
    return [parse_post(i) for i in items]


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.conn = db.connect(self.data / "avn.sqlite")
        self.addCleanup(self.conn.close)
        self.posts = fixture_posts()
        for p in self.posts:
            db.upsert_post(self.conn, p, 100)
        self.client = TestClient(make_app(self.data))

    def test_index_lists_new_posts_newest_first(self):
        html = self.client.get("/").text
        newest = max(self.posts, key=lambda p: (p.date, p.post_id))
        oldest = min(self.posts, key=lambda p: (p.date, p.post_id))
        self.assertLess(html.index('id="post-%d"' % newest.post_id),
                        html.index('id="post-%d"' % oldest.post_id))

    def test_index_renders_empty_text_post(self):
        p = self.posts[0]
        self.conn.execute("UPDATE posts SET text='' WHERE post_id=?", (p.post_id,))
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_text_is_escaped_and_linkified(self):
        self.conn.execute("UPDATE posts SET text=? WHERE post_id=?",
                          ("<b>x</b> https://a.b/c", self.posts[0].post_id))
        html = self.client.get("/?status=all").text
        self.assertIn("&lt;b&gt;", html)
        self.assertNotIn("<b>x</b>", html)
        self.assertIn('<a href="https://a.b/c"', html)

    def test_set_status_moves_post_out_of_new(self):
        pid = self.posts[0].post_id
        r = self.client.post("/posts/%d/status" % pid,
                             data={"status": "used", "q": "", "view": "new"},
                             follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertNotIn('id="post-%d"' % pid, self.client.get("/").text)
        self.assertIn('id="post-%d"' % pid, self.client.get("/?status=used").text)

    def test_login_banner_shown(self):
        rid = db.start_run(self.conn, 10)
        db.finish_run(self.conn, rid, 11, False, 0, 0, 0, "login_expired")
        self.assertIn("login.sh", self.client.get("/").text)

    def test_collect_refused_when_locked(self):
        with profile_lock(self.data / "profile.lock", "login"):
            with mock.patch("app.subprocess.Popen") as popen:
                r = self.client.post("/collect", follow_redirects=False)
                self.assertEqual(r.status_code, 303)
                popen.assert_not_called()
            self.assertIn("Login window open", self.client.get("/").text)

    def test_collect_starts_when_free(self):
        with mock.patch("app.subprocess.Popen") as popen:
            self.client.post("/collect", follow_redirects=False)
            popen.assert_called_once()

    def test_search_cyrillic(self):
        html = self.client.get("/?q=эпизод&status=all").text
        self.assertIn("Эпизода", html)


if __name__ == "__main__":
    unittest.main()
