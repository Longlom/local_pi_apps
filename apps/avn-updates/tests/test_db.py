from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import db
from extract import ImageRef, LinkRef, ParsedPost

DAY = 86400


def make_post(post_id=1, date=1000, text="hello", likes=1, pinned=False, images=1, links=1):
    return ParsedPost(
        post_id=post_id, owner_id=-192514672, date=date, text=text,
        vk_url="https://vk.ru/wall-192514672_%d" % post_id,
        likes=likes, views=10, reposts=0, comments=0,
        is_repost=False, is_pinned=pinned,
        images=[ImageRef(i, "https://img/%d_%d.jpg" % (post_id, i), 100, 50, "photo") for i in range(images)],
        links=[LinkRef("https://example.com/%d" % i, "text", "t") for i in range(links)],
        raw_json="{}",
    )


class DbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "t.db")
        self.addCleanup(self.conn.close)

    def count(self, table):
        return self.conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]

    def test_upsert_inserts_then_updates(self):
        self.assertTrue(db.upsert_post(self.conn, make_post(), 100))
        p2 = make_post(text="changed", likes=99)
        self.assertFalse(db.upsert_post(self.conn, p2, 200))
        row = self.conn.execute("SELECT * FROM posts WHERE post_id=1").fetchone()
        self.assertEqual(row["text"], "changed")
        self.assertEqual(row["likes"], 99)
        self.assertEqual(row["last_seen"], 200)
        self.assertEqual(row["first_seen"], 100)
        self.assertTrue(db.has_post(self.conn, 1))
        self.assertFalse(db.has_post(self.conn, 2))

    def test_upsert_keeps_status_and_note(self):
        db.upsert_post(self.conn, make_post(), 100)
        db.set_status(self.conn, 1, "used")
        self.conn.execute("UPDATE posts SET note='keep me' WHERE post_id=1")
        db.upsert_post(self.conn, make_post(text="x"), 200)
        row = self.conn.execute("SELECT * FROM posts WHERE post_id=1").fetchone()
        self.assertEqual(row["status"], "used")
        self.assertEqual(row["note"], "keep me")

    def test_upsert_does_not_duplicate_images_or_links(self):
        p = make_post(images=2, links=2)
        db.upsert_post(self.conn, p, 100)
        db.upsert_post(self.conn, p, 200)
        self.assertEqual(self.count("images"), 2)
        self.assertEqual(self.count("links"), 2)

    def test_max_post_id_ignores_pinned(self):
        self.assertIsNone(db.max_post_id(self.conn))
        db.upsert_post(self.conn, make_post(post_id=50, pinned=True), 100)
        self.assertEqual(db.max_post_id(self.conn), 50)
        db.upsert_post(self.conn, make_post(post_id=40), 100)
        self.assertEqual(db.max_post_id(self.conn), 40)

    def test_pending_images_age_limit(self):
        now = 100 * DAY
        db.upsert_post(self.conn, make_post(post_id=1), now - 8 * DAY)
        db.upsert_post(self.conn, make_post(post_id=2), now - 1 * DAY)
        rows = db.pending_images(self.conn, now)
        self.assertEqual([r["post_id"] for r in rows], [2])
        db.mark_image_downloaded(self.conn, rows[0]["id"], "images/2_0.jpg", now)
        self.assertEqual(db.pending_images(self.conn, now), [])

    def test_list_posts_search_and_filter(self):
        db.upsert_post(self.conn, make_post(post_id=1, date=100, text="Old Hello"), 1)
        db.upsert_post(self.conn, make_post(post_id=2, date=300, text="Статус Эпизода 6"), 1)
        db.upsert_post(self.conn, make_post(post_id=3, date=200, text="hello again"), 1)
        db.set_status(self.conn, 3, "used")
        self.assertEqual([p["post_id"] for p in db.list_posts(self.conn)], [2, 1])
        self.assertEqual([p["post_id"] for p in db.list_posts(self.conn, status="all")], [2, 3, 1])
        self.assertEqual([p["post_id"] for p in db.list_posts(self.conn, q="HELLO", status="all")], [3, 1])
        found = db.list_posts(self.conn, q="эпизод")
        self.assertEqual([p["post_id"] for p in found], [2])
        post = found[0]
        self.assertNotIn("raw_json", post)
        self.assertEqual(post["images"][0]["position"], 0)
        self.assertIn("local_path", post["images"][0])
        self.assertEqual(post["links"][0]["url"], "https://example.com/0")

    def test_list_posts_limit(self):
        for i in range(1, 6):
            db.upsert_post(self.conn, make_post(post_id=i, date=i * 10, text="t%d" % i), 1)
        got = db.list_posts(self.conn, limit=2)
        self.assertEqual([p["post_id"] for p in got], [5, 4])
        self.assertEqual(len(got[0]["images"]), 1)
        self.assertEqual(len(db.list_posts(self.conn)), 5)
        self.assertEqual([p["post_id"] for p in db.list_posts(self.conn, q="t", limit=1)], [5])

    def test_has_run_error_since(self):
        rid = db.start_run(self.conn, 1000)
        db.finish_run(self.conn, rid, 1001, True, 1, 0, 0, "gap_possible")
        self.assertTrue(db.has_run_error_since(self.conn, "gap_possible", 900))
        self.assertFalse(db.has_run_error_since(self.conn, "gap_possible", 1001))
        self.assertFalse(db.has_run_error_since(self.conn, "incomplete", 0))

    def test_set_status_rejects_unknown(self):
        db.upsert_post(self.conn, make_post(), 1)
        with self.assertRaises(ValueError):
            db.set_status(self.conn, 1, "bogus")

    def test_runs_last_ok(self):
        self.assertIsNone(db.last_run(self.conn))
        self.assertIsNone(db.last_ok_run(self.conn))
        r1 = db.start_run(self.conn, 100)
        db.finish_run(self.conn, r1, 110, True, 2, 3, 4, None)
        r2 = db.start_run(self.conn, 200)
        db.finish_run(self.conn, r2, 210, False, 0, 0, 0, "captcha")
        self.assertEqual(db.last_ok_run(self.conn)["id"], r1)
        self.assertEqual(db.last_run(self.conn)["id"], r2)
        self.assertEqual(db.last_run(self.conn)["error"], "captcha")


if __name__ == "__main__":
    unittest.main()


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.sqlite"

    def test_max_post_id_ignores_link_and_manual(self):
        conn = db.connect(self.path)
        self.addCleanup(conn.close)
        db.upsert_post(conn, make_post(100), 1)
        db.upsert_post(conn, make_post(200), 1, source="link")
        db.upsert_post(conn, make_post(300, pinned=True), 1)
        self.assertEqual(db.max_post_id(conn), 100)
        conn2 = db.connect(Path(self.tmp.name) / "u.sqlite")
        self.addCleanup(conn2.close)
        db.upsert_post(conn2, make_post(50), 1, source="link")
        self.assertIsNone(db.max_post_id(conn2))

    def test_source_set_on_insert_only(self):
        conn = db.connect(self.path)
        self.addCleanup(conn.close)
        db.upsert_post(conn, make_post(7), 1, source="link")
        db.upsert_post(conn, make_post(7), 2)
        row = conn.execute("SELECT source FROM posts WHERE post_id=7").fetchone()
        self.assertEqual(row["source"], "link")

    def test_connect_migrates_source_column(self):
        import sqlite3
        old = sqlite3.connect(str(self.path))
        old.executescript("""
            CREATE TABLE posts (post_id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL,
              date INTEGER NOT NULL, text TEXT NOT NULL DEFAULT '', vk_url TEXT NOT NULL,
              likes INTEGER NOT NULL DEFAULT 0, views INTEGER NOT NULL DEFAULT 0,
              reposts INTEGER NOT NULL DEFAULT 0, comments INTEGER NOT NULL DEFAULT 0,
              is_repost INTEGER NOT NULL DEFAULT 0, is_pinned INTEGER NOT NULL DEFAULT 0,
              status TEXT NOT NULL DEFAULT 'new', note TEXT, first_seen INTEGER NOT NULL,
              last_seen INTEGER NOT NULL, raw_json TEXT NOT NULL DEFAULT '');
            INSERT INTO posts (post_id, owner_id, date, vk_url, first_seen, last_seen, text)
              VALUES (5, -1, 10, 'u', 1, 1, 'keep me');
        """)
        old.commit()
        old.close()
        conn = db.connect(self.path)
        self.addCleanup(conn.close)
        row = conn.execute("SELECT text, source FROM posts WHERE post_id=5").fetchone()
        self.assertEqual((row["text"], row["source"]), ("keep me", "wall"))
        db.connect(self.path).close()  # idempotent


class ManualPostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "t.db")
        self.addCleanup(self.conn.close)

    def test_manual_ids_negative_and_decreasing(self):
        db.upsert_post(self.conn, make_post(5), 100)
        self.assertEqual(db.next_manual_id(self.conn), -1)
        a = db.insert_manual_post(self.conn, "one", [], [], 100)
        b = db.insert_manual_post(self.conn, "two", [], [], 101)
        self.assertEqual((a, b), (-1, -2))
        self.assertEqual(db.next_manual_id(self.conn), -3)

    def test_insert_manual_post_rows(self):
        pid = db.insert_manual_post(
            self.conn, "hi", ["https://a.b/c"],
            [("manual/-1_0.png", 3, 4), ("manual/-1_1.jpg", None, None)], 500)
        row = self.conn.execute("SELECT * FROM posts WHERE post_id=?", (pid,)).fetchone()
        self.assertEqual((row["owner_id"], row["date"], row["vk_url"], row["source"], row["status"]),
                         (0, 500, "", "manual", "new"))
        ims = self.conn.execute("SELECT * FROM images ORDER BY position").fetchall()
        self.assertEqual([(i["position"], i["kind"], i["vk_url"], i["local_path"], i["downloaded_at"])
                          for i in ims],
                         [(0, "upload", "", "manual/-1_0.png", 500), (1, "upload", "", "manual/-1_1.jpg", 500)])
        lk = self.conn.execute("SELECT url, source FROM links").fetchall()
        self.assertEqual([(l["url"], l["source"]) for l in lk], [("https://a.b/c", "manual")])
        self.assertIsNone(db.max_post_id(self.conn))
