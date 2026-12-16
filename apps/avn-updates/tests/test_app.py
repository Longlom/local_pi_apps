from __future__ import annotations

import json
import time
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import db
from app import linkify, make_app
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

    def _run(self, started, ok, error=None):
        rid = db.start_run(self.conn, started)
        db.finish_run(self.conn, rid, started + 5, ok, 1, 0, 0, error)

    def _client(self, now):
        return TestClient(make_app(self.data, now=lambda: now))

    def test_last_collected_shows_date_when_not_today(self):
        now = 1_800_000_000
        self._run(now - 3 * 86400, True)
        html = self._client(now).get("/").text
        from app import fmt_ts
        stamp = fmt_ts(now - 3 * 86400 + 5)  # dd.mm.YYYY HH:MM
        self.assertIn("last collected " + stamp[:5], html)
        self._run(now - 60, True)
        html = self._client(now).get("/").text
        self.assertRegex(html, r"last collected \d\d:\d\d ")

    def test_collector_problem_banner_on_failed_run(self):
        now = 1_800_000_000
        self._run(now - 1800, True)
        self._run(now - 600, False, "internal")
        html = self._client(now).get("/").text
        self.assertIn("Collector problem: internal", html)
        self.assertIn("last OK run", html)
        self.assertNotIn("login.sh", html)

    def test_login_error_keeps_red_banner_only(self):
        now = 1_800_000_000
        self._run(now - 600, False, "login_expired")
        html = self._client(now).get("/").text
        self.assertIn("login.sh", html)
        self.assertNotIn("Collector problem", html)

    def test_stale_ok_run_shows_yellow_banner(self):
        now = 1_800_000_000
        self._run(now - 3 * 3600, True)
        self.assertIn("Collector problem", self._client(now).get("/").text)
        self._run(now - 600, True)
        self.assertNotIn("Collector problem", self._client(now).get("/").text)

    def test_runs_but_never_ok_shows_banner(self):
        now = 1_800_000_000
        self._run(now - 600, False, "busy")
        self.assertIn("Collector problem", self._client(now).get("/").text)

    def test_gap_banner_persists_24h(self):
        now = 1_800_000_000
        self._run(now - 5 * 3600, True, "gap_possible")
        self._run(now - 600, True)
        self.assertIn("missed posts", self._client(now).get("/").text)
        self.assertNotIn("missed posts", self._client(now + 25 * 3600).get("/").text)

    def test_only_http_links_rendered_as_hrefs(self):
        pid = self.posts[0].post_id
        self.conn.execute("INSERT OR REPLACE INTO links (post_id, url, source, title) VALUES (?,?,?,?)",
                          (pid, "javascript:alert(1)", "attachment", "evil"))
        self.conn.execute("UPDATE images SET local_path=NULL, vk_url='file:///etc/passwd' WHERE post_id=?", (pid,))
        html = self.client.get("/?status=all").text
        self.assertNotIn('href="javascript:', html)
        self.assertNotIn('href="file:', html)
        self.assertIn("evil", html)

    def test_linkify_balanced_parens_and_entities(self):
        out = str(linkify("see https://en.wikipedia.org/wiki/X_(game) now"))
        self.assertIn('href="https://en.wikipedia.org/wiki/X_(game)"', out)
        out = str(linkify("(https://a.b/c)."))
        self.assertIn('href="https://a.b/c"', out)
        self.assertTrue(out.endswith("</a>).") or out.endswith(").") )
        out = str(linkify("go https://a.b/?x=1&y=2;"))
        self.assertIn('href="https://a.b/?x=1&amp;y=2"', out)
        self.assertIn("</a>;", out)
        out = str(linkify("https://a.b/?x=1&y=2&"))
        self.assertIn('href="https://a.b/?x=1&amp;y=2&amp;"', out)

    def test_index_passes_limit(self):
        with mock.patch("app.db.list_posts", wraps=db.list_posts) as lp:
            self.client.get("/")
        self.assertEqual(lp.call_args.kwargs.get("limit"), 201)

    def test_dir_size_cached(self):
        now = [1_800_000_000]
        c = TestClient(make_app(self.data, now=lambda: now[0]))
        with mock.patch("app.dir_size", return_value=1) as ds:
            c.get("/"); c.get("/")
            self.assertEqual(ds.call_count, 1)
            now[0] += 601
            c.get("/")
            self.assertEqual(ds.call_count, 2)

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


    def _headings(self, html):
        import re
        return re.findall(r'<section id="game-([^"]+)"', html)

    def test_group_view_headings(self):
        html = self.client.get("/?status=all&group=1").text
        slugs = self._headings(html)
        self.assertIn("herotherside", slugs)
        self.assertEqual(slugs[-1], "other")
        games = slugs[:-1]
        self.assertEqual(games, sorted(games))
        self.assertGreater(html.index('id="game-other"'), html.index('id="game-%s"' % games[-1]))

    def test_group_respects_status_filter(self):
        row = self.conn.execute("SELECT post_id FROM posts WHERE text LIKE '%#artemis_status@%'").fetchone()
        self.conn.execute("UPDATE posts SET status='used' WHERE post_id=?", (row["post_id"],))
        self.assertNotIn("game-artemis", self.client.get("/?group=1").text)
        self.assertIn("game-artemis", self.client.get("/?group=1&status=used").text)

    def test_group_off_unchanged(self):
        self.assertNotIn('id="game-', self.client.get("/?status=all").text)

    def test_group_kept_in_status_forms(self):
        html = self.client.get("/?group=1").text
        self.assertIn('name="group" value="1"', html)
        r = self.client.post("/posts/%d/status" % self.posts[0].post_id,
                             data={"status": "used", "q": "", "view": "new", "group": "1"},
                             follow_redirects=False)
        self.assertEqual(r.headers["location"], "/?group=1")
        r = self.client.post("/posts/%d/status" % self.posts[1].post_id,
                             data={"status": "used", "q": "", "view": "new"},
                             follow_redirects=False)
        self.assertEqual(r.headers["location"], "/")


if __name__ == "__main__":
    unittest.main()
