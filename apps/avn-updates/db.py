"""SQLite storage for collected VK posts."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from extract import ParsedPost

STATUSES = ("new", "used", "skipped")

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    post_id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    date INTEGER NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    vk_url TEXT NOT NULL,
    likes INTEGER NOT NULL DEFAULT 0,
    views INTEGER NOT NULL DEFAULT 0,
    reposts INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    is_repost INTEGER NOT NULL DEFAULT 0,
    is_pinned INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'new',
    note TEXT,
    first_seen INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    raw_json TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'wall'
);
CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY,
    post_id INTEGER NOT NULL REFERENCES posts(post_id),
    position INTEGER NOT NULL,
    vk_url TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    kind TEXT NOT NULL,
    local_path TEXT,
    downloaded_at INTEGER,
    UNIQUE (post_id, position)
);
CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY,
    post_id INTEGER NOT NULL REFERENCES posts(post_id),
    url TEXT NOT NULL,
    source TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    UNIQUE (post_id, url)
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    ok INTEGER,
    pages INTEGER NOT NULL DEFAULT 0,
    posts_new INTEGER NOT NULL DEFAULT 0,
    images_new INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_posts_date ON posts(date);
"""


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(posts)")]
    if "source" not in cols:
        conn.execute("ALTER TABLE posts ADD COLUMN source TEXT NOT NULL DEFAULT 'wall'")
    return conn


def max_post_id(conn: sqlite3.Connection) -> int | None:
    row = conn.execute(
        "SELECT MAX(post_id) FROM posts WHERE is_pinned=0 AND source='wall'").fetchone()
    if row[0] is not None:
        return row[0]
    return conn.execute("SELECT MAX(post_id) FROM posts WHERE source='wall'").fetchone()[0]


def has_post(conn: sqlite3.Connection, post_id: int) -> bool:
    return conn.execute("SELECT 1 FROM posts WHERE post_id=?", (post_id,)).fetchone() is not None


def next_manual_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT MIN(post_id) FROM posts").fetchone()
    return min(0, row[0] if row[0] is not None else 0) - 1


def insert_manual_post(conn: sqlite3.Connection, text: str, links: list[str],
                       images: list[tuple[str, int | None, int | None]], now: int) -> int:
    """Store a hand-written post (negative id) in one transaction; returns its id.
    images are (local_path relative to the images dir, width, height)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        post_id = next_manual_id(conn)
        conn.execute(
            "INSERT INTO posts (post_id, owner_id, date, text, vk_url, first_seen, last_seen,"
            " raw_json, source) VALUES (?,?,?,?,?,?,?,?,?)",
            (post_id, 0, now, text, "", now, now, "", "manual"))
        for i, (path, w, h) in enumerate(images):
            conn.execute(
                "INSERT INTO images (post_id, position, vk_url, width, height, kind,"
                " local_path, downloaded_at) VALUES (?,?,?,?,?,?,?,?)",
                (post_id, i, "", w, h, "upload", path, now))
        for url in links:
            conn.execute(
                "INSERT OR IGNORE INTO links (post_id, url, source, title) VALUES (?,?,?,?)",
                (post_id, url, "manual", ""))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return post_id


def upsert_post(conn: sqlite3.Connection, p: ParsedPost, now: int, source: str = "wall") -> bool:
    """Insert or refresh a post; status, note and source are never touched on update.
    True if new."""
    conn.execute("BEGIN")
    try:
        is_new = not has_post(conn, p.post_id)
        if is_new:
            conn.execute(
                "INSERT INTO posts (post_id, owner_id, date, text, vk_url, likes, views,"
                " reposts, comments, is_repost, is_pinned, first_seen, last_seen, raw_json, source)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (p.post_id, p.owner_id, p.date, p.text, p.vk_url, p.likes, p.views,
                 p.reposts, p.comments, int(p.is_repost), int(p.is_pinned), now, now, p.raw_json, source),
            )
        else:
            conn.execute(
                "UPDATE posts SET text=?, likes=?, views=?, reposts=?, comments=?,"
                " is_repost=?, is_pinned=?, last_seen=?, raw_json=? WHERE post_id=?",
                (p.text, p.likes, p.views, p.reposts, p.comments, int(p.is_repost),
                 int(p.is_pinned), now, p.raw_json, p.post_id),
            )
        for im in p.images:
            conn.execute(
                "INSERT OR IGNORE INTO images (post_id, position, vk_url, width, height, kind)"
                " VALUES (?,?,?,?,?,?)",
                (p.post_id, im.position, im.vk_url, im.width, im.height, im.kind),
            )
        for ln in p.links:
            conn.execute(
                "INSERT OR IGNORE INTO links (post_id, url, source, title) VALUES (?,?,?,?)",
                (p.post_id, ln.url, ln.source, ln.title),
            )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return is_new


def pending_images(conn: sqlite3.Connection, now: int, max_age_s: int = 7 * 86400) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT i.* FROM images i JOIN posts p ON p.post_id = i.post_id"
        " WHERE i.local_path IS NULL AND p.first_seen >= ? ORDER BY i.id",
        (now - max_age_s,),
    ).fetchall()


def mark_image_downloaded(conn: sqlite3.Connection, image_id: int, local_path: str, now: int) -> None:
    conn.execute(
        "UPDATE images SET local_path=?, downloaded_at=? WHERE id=?",
        (local_path, now, image_id),
    )


def start_run(conn: sqlite3.Connection, now: int) -> int:
    return conn.execute("INSERT INTO runs (started_at) VALUES (?)", (now,)).lastrowid


def finish_run(conn: sqlite3.Connection, run_id: int, now: int, ok: bool, pages: int,
               posts_new: int, images_new: int, error: str | None) -> None:
    conn.execute(
        "UPDATE runs SET finished_at=?, ok=?, pages=?, posts_new=?, images_new=?, error=?"
        " WHERE id=?",
        (now, int(ok), pages, posts_new, images_new, error, run_id),
    )


def recent_errors(conn: sqlite3.Connection, before_run_id: int, n: int) -> list:
    rows = conn.execute("SELECT error FROM runs WHERE id<? ORDER BY id DESC LIMIT ?",
                        (before_run_id, n)).fetchall()
    return [r["error"] for r in rows]


def has_run_error_since(conn: sqlite3.Connection, error: str, since: int) -> bool:
    return conn.execute("SELECT 1 FROM runs WHERE error=? AND started_at>=? LIMIT 1",
                        (error, since)).fetchone() is not None


def last_run(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()


def last_ok_run(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM runs WHERE ok=1 ORDER BY id DESC LIMIT 1").fetchone()


def list_posts(conn: sqlite3.Connection, q: str = "", status: str = "new",
               limit: int | None = None) -> list[dict]:
    sql = ("SELECT post_id, owner_id, date, text, vk_url, source, likes, views, reposts, comments,"
           " is_repost, is_pinned, status, note, first_seen, last_seen FROM posts")
    args: list = []
    if status != "all":
        sql += " WHERE status=?"
        args.append(status)
    sql += " ORDER BY date DESC, post_id DESC"
    needle = q.casefold()
    posts = []
    for row in conn.execute(sql, args).fetchall():
        if needle and needle not in (row["text"] or "").casefold():
            continue
        posts.append(dict(row))
    if limit is not None:
        posts = posts[:limit]  # slice before loading images/links
    for post in posts:
        post["images"] = [dict(r) for r in conn.execute(
            "SELECT position, vk_url, width, height, kind, local_path FROM images"
            " WHERE post_id=? ORDER BY position", (post["post_id"],))]
        post["links"] = [dict(r) for r in conn.execute(
            "SELECT url, source, title FROM links WHERE post_id=? ORDER BY id",
            (post["post_id"],))]
    return posts


def all_texts(conn: sqlite3.Connection) -> list[str]:
    return [r["text"] or "" for r in conn.execute("SELECT text FROM posts")]


def set_status(conn: sqlite3.Connection, post_id: int, status: str) -> None:
    if status not in STATUSES:
        raise ValueError("unknown status: %r" % (status,))
    conn.execute("UPDATE posts SET status=? WHERE post_id=?", (status, post_id))
