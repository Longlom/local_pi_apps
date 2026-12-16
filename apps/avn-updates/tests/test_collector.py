from __future__ import annotations

import http.server
import json
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path

import db
from collector import LoginExpired, run_once
from extract import parse_post
from images import download_image
from lock import ProfileBusy, lock_holder, profile_lock

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))["response"]["items"]


class FakeFetcher:
    def __init__(self, pages=None, exc=None):
        self._pages = pages or []
        self._exc = exc
        self.yielded = 0

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def pages(self):
        if self._exc:
            raise self._exc
        for p in self._pages:
            self.yielded += 1
            yield p


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.conn = db.connect(self.dir / "t.sqlite")
        self.addCleanup(self.conn.close)
        self.page1 = load("wall_page1.json")
        self.page2 = load("wall_page2.json")
        self.downloads = []

    def ok_dl(self, url, dest):
        self.downloads.append(url)
        return True

    def run_it(self, fetcher, dl=None):
        return run_once(self.conn, fetcher, lambda: 1_000_000, dl or self.ok_dl, self.dir / "img")

    def count(self):
        return self.conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]

    def seed(self, items):
        for it in items:
            db.upsert_post(self.conn, parse_post(it), 1_000_000)


class CollectorTests(Base):
    def test_first_run_saves_first_page_only(self):
        r = self.run_it(FakeFetcher([self.page1, self.page2]))
        self.assertTrue(r.ok)
        self.assertEqual(self.count(), len(self.page1))
        self.assertEqual(r.pages, 1)
        n_img = self.conn.execute("SELECT COUNT(*) FROM images").fetchone()[0]
        self.assertEqual(len(self.downloads), n_img)
        self.assertEqual(r.images_new, n_img)
        self.assertEqual(db.last_run(self.conn)["ok"], 1)

    def test_second_run_collects_until_known(self):
        nonpinned = sorted((i for i in self.page1 if not i.get("is_pinned")),
                           key=lambda i: i["id"], reverse=True)
        newest = {i["id"] for i in nonpinned[:3]}
        self.seed([i for i in self.page1 if i["id"] not in newest])
        r = self.run_it(FakeFetcher([self.page1, self.page2]))
        self.assertEqual(r.pages, 1)
        self.assertEqual(r.posts_new, 3)
        self.assertEqual(self.count(), len(self.page1))

    def test_run_walks_pages_when_gap_large(self):
        oldest = min((i for i in self.page2 if not i.get("is_pinned")), key=lambda i: i["id"])
        self.seed([oldest])
        r = self.run_it(FakeFetcher([self.page1, self.page2]))
        self.assertEqual(r.pages, 2)
        newer = {i["id"] for i in self.page1 + self.page2
                 if i["id"] > oldest["id"] or i["id"] == oldest["id"]}
        self.assertTrue(newer <= {x["post_id"] for x in self.conn.execute("SELECT post_id FROM posts")})

    def test_run_records_login_expired(self):
        r = self.run_it(FakeFetcher(exc=LoginExpired()))
        self.assertFalse(r.ok)
        run = db.last_run(self.conn)
        self.assertEqual(run["error"], "login_expired")
        self.assertEqual(run["ok"], 0)
        self.assertEqual(self.count(), 0)

    def test_failed_download_left_pending(self):
        self.run_it(FakeFetcher([self.page1]), dl=lambda u, d: False)
        n = self.conn.execute("SELECT COUNT(*) FROM images").fetchone()[0]
        self.assertGreater(n, 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM images WHERE local_path IS NULL").fetchone()[0], n)
        r = self.run_it(FakeFetcher([self.page1]))
        self.assertEqual(r.images_new, n)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM images WHERE local_path IS NULL").fetchone()[0], 0)
        lp = self.conn.execute("SELECT local_path FROM images LIMIT 1").fetchone()[0]
        self.assertRegex(lp, r"^\d+/\d+\.jpg$")


class LockTests(unittest.TestCase):
    def test_profile_lock_busy(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "profile.lock"
            self.assertIsNone(lock_holder(p))
            with profile_lock(p, "login"):
                with self.assertRaises(ProfileBusy):
                    with profile_lock(p, "collector"):
                        pass
                self.assertEqual(lock_holder(p), "login")
            self.assertIsNone(lock_holder(p))


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/ok.jpg":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"jpegdata")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


class ImageTests(unittest.TestCase):
    def test_download_image_writes_file(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = "http://127.0.0.1:%d" % srv.server_port
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "1" / "0.jpg"
            self.assertTrue(download_image(base + "/ok.jpg", dest))
            self.assertEqual(dest.read_bytes(), b"jpegdata")
            bad = Path(d) / "2" / "0.jpg"
            self.assertFalse(download_image(base + "/nope.jpg", bad))
            self.assertFalse(bad.exists())
            self.assertEqual(list(Path(d).rglob("*.part")), [])


if __name__ == "__main__":
    unittest.main()
