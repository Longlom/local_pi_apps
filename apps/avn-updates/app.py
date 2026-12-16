"""LAN browsing page for collected VK posts."""
from __future__ import annotations

import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from typing import List

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from urllib.parse import urlencode

import config
import addpost
import db
import games
from extract import extract_links, trim_url
from lock import lock_holder

APP_DIR = Path(__file__).resolve().parent
MSK = ZoneInfo("Europe/Moscow")
MAX_POSTS = 200
VIEWS = ("new", "used", "skipped", "all")
LOGIN_ERRORS = ("login_expired", "no_wall_data")
ADDED_MESSAGES = {
    "link_added": ("ok", "Post added."),
    "link_exists": ("ok", "That post is already in the list."),
    "link_notfound": ("warn", "Post not found, or no access to it."),
    "link_busy": ("warn", "Browser is busy (collect or login running). Try again in a minute."),
    "link_error": ("warn", "Could not fetch the post. Try again later."),
    "link_bad": ("warn", "Not a beingadik post link."),
    "manual_added": ("ok", "Post added."),
    "manual_bad": ("warn", "Post not saved: add text or a valid image (jpg, png, webp, up to 10 MB each)."),
}
LINK_RESULTS = {0: "link_added", 3: "link_notfound", 4: "link_busy"}
URL_RE = re.compile(r"https?://(?:(?!&lt;|&gt;|&#34;)[^\s<])+")


def linkify(text: Optional[str]) -> Markup:
    escaped = str(escape(text or ""))

    def repl(m):
        raw = m.group(0)
        url = trim_url(raw, html_escaped=True)
        tail = raw[len(url):]
        return '<a href="%s" target="_blank" rel="noopener">%s</a>%s' % (url, url, tail)

    return Markup(URL_RE.sub(repl, escaped))


def fmt_ts(ts: int) -> str:
    return datetime.fromtimestamp(ts, MSK).strftime("%d.%m.%Y %H:%M")


def dir_size(path: Path) -> int:
    total = 0
    if path.is_dir():
        for f in path.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                pass
    return total


def http_url(url: Optional[str]) -> bool:
    return (url or "").lower().startswith(("http://", "https://"))


def fmt_when(ts: float, now: float) -> str:
    d, n = datetime.fromtimestamp(ts, MSK), datetime.fromtimestamp(now, MSK)
    return d.strftime("%H:%M") if d.date() == n.date() else d.strftime("%d.%m %H:%M")


STALE_S = 2 * 3600
GAP_WINDOW_S = 24 * 3600
DIR_SIZE_TTL_S = 600


def fmt_size(n: int) -> str:
    if n >= 1024 ** 3:
        return "%.2f GB" % (n / 1024 ** 3)
    return "%.1f MB" % (n / 1024 ** 2)


def make_app(data_dir: Path, now: Callable[[], float] = time.time) -> FastAPI:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    images_dir = data_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "avn.sqlite"
    lock_path = data_dir / "profile.lock"

    app = FastAPI()
    app.state.db_path = db_path
    app.state.lock_path = lock_path
    app.state.images_dir = images_dir
    templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
    templates.env.filters["linkify"] = linkify
    templates.env.filters["fmt_ts"] = fmt_ts
    templates.env.tests["http_url"] = http_url
    size_cache: dict = {"at": None, "value": 0}

    def images_size() -> str:
        t = now()
        if size_cache["at"] is None or t - size_cache["at"] >= DIR_SIZE_TTL_S:
            size_cache["value"] = dir_size(images_dir)
            size_cache["at"] = t
        return fmt_size(size_cache["value"])

    app.mount("/images", StaticFiles(directory=str(images_dir)), name="images")
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def back(q: str, view: str, game: str = "") -> RedirectResponse:
        params = {}
        if q:
            params["q"] = q
        if view != "new":
            params["status"] = view
        if game:
            params["game"] = game
        url = "/" + ("?" + urlencode(params) if params else "")
        return RedirectResponse(url, status_code=303)

    @app.get("/")
    def index(request: Request, q: str = "", status: str = "new",
              game: str = "", added: str = ""):
        if status not in VIEWS:
            status = "new"
        t = now()
        conn = db.connect(db_path)
        try:
            posts = db.list_posts(conn, q=q.strip(), status=status, limit=None)
            known = games.known_games(db.all_texts(conn))
            last = db.last_run(conn)
            last_ok = db.last_ok_run(conn)
            gap_possible = db.has_run_error_since(conn, "gap_possible", int(t - GAP_WINDOW_S))
        finally:
            conn.close()
        options = games.game_counts(posts, known)
        valid = {slug for slug, _ in options}
        if game not in valid:
            game = ""
        if game == games.OTHER:
            posts = [p for p in posts if games.game_of(p["text"], known) is None]
        elif game:
            posts = [p for p in posts if games.game_of(p["text"], known) == game]
        truncated = len(posts) > MAX_POSTS
        posts = posts[:MAX_POSTS]
        holder = lock_holder(lock_path)
        error = last["error"] if last is not None else None
        login_error = error in LOGIN_ERRORS
        ok_ts = (last_ok["finished_at"] or last_ok["started_at"]) if last_ok is not None else None
        problem = None
        if last is not None and not login_error:
            failed = last["ok"] == 0 and error != "busy"
            stale = ok_ts is None or t - ok_ts > STALE_S
            if failed or stale:
                problem = {"error": error if failed and error else "no recent successful run",
                           "last_ok": fmt_when(ok_ts, t) if ok_ts is not None else "never"}
        ctx = {
            "posts": posts,
            "game": game,
            "game_options": options,
            "truncated": truncated,
            "shown": len(posts),
            "q": q,
            "status": status,
            "views": VIEWS,
            "holder": holder,
            "login_error": login_error,
            "problem": problem,
            "gap_possible": gap_possible,
            "last_ok": fmt_when(ok_ts, t) if ok_ts is not None else None,
            "images_size": images_size(),
            "added_msg": ADDED_MESSAGES.get(added),
        }
        return templates.TemplateResponse(request, "index.html", ctx)

    @app.post("/posts/{post_id}/status")
    def post_status(post_id: int, status: str = Form(...), q: str = Form(""),
                    view: str = Form("new"), game: str = Form("")):
        conn = db.connect(db_path)
        try:
            db.set_status(conn, post_id, status)
        finally:
            conn.close()
        return back(q, view if view in VIEWS else "new", game)

    def added_redirect(key: str, post_id: Optional[int] = None) -> RedirectResponse:
        if post_id is not None and key in ("link_added", "link_exists"):
            return RedirectResponse("/?status=all&added=%s#post-%d" % (key, post_id),
                                    status_code=303)
        return RedirectResponse("/?added=%s" % key, status_code=303)

    @app.post("/add/link")
    def add_link(url: str = Form("")):
        post_id = addpost.parse_post_link(url)
        if post_id is None:
            return added_redirect("link_bad")
        conn = db.connect(db_path)
        try:
            exists = db.has_post(conn, post_id)
        finally:
            conn.close()
        if exists:
            return added_redirect("link_exists", post_id)
        try:
            proc = subprocess.run([sys.executable, "collector.py", "--post", str(post_id)],
                                  cwd=str(APP_DIR), timeout=90, stdin=subprocess.DEVNULL)
        except (subprocess.TimeoutExpired, OSError):
            return added_redirect("link_error")
        return added_redirect(LINK_RESULTS.get(proc.returncode, "link_error"), post_id)

    def save_manual(text: str, links_field: str, uploads: List[UploadFile]) -> str:
        text = text.strip()
        uploads = [u for u in uploads if u.filename]
        if len(uploads) > addpost.MAX_IMAGES:
            return "manual_bad"
        blobs = []
        for u in uploads:
            data = u.file.read()
            ext = addpost.image_ext(data)
            if (len(data) > addpost.MAX_IMAGE_BYTES or ext is None
                    or not u.filename.lower().endswith(addpost.IMAGE_NAME_EXTS)):
                return "manual_bad"
            blobs.append((data, ext))
        if not text and not blobs:
            return "manual_bad"
        urls: list = []
        for cand in [ln.strip() for ln in links_field.splitlines()] + \
                [l.url for l in extract_links(text)]:
            if http_url(cand) and cand not in urls:
                urls.append(cand)
        manual_dir = images_dir / "manual"
        written: list = []
        conn = db.connect(db_path)
        try:
            post_id = db.next_manual_id(conn)
            images = []
            try:
                manual_dir.mkdir(parents=True, exist_ok=True)
                for i, (data, ext) in enumerate(blobs):
                    dest = manual_dir / ("%d_%d.%s" % (-post_id, i, ext))
                    dest.write_bytes(data)
                    written.append(dest)
                    images.append(("manual/" + dest.name, None, None))
                db.insert_manual_post(conn, text, urls, images, int(now()))
            except Exception:
                for f in written:
                    f.unlink(missing_ok=True)
                raise
        finally:
            conn.close()
        return "manual_added"

    @app.post("/add/manual")
    def add_manual(text: str = Form(""), links: str = Form(""),
                   images: List[UploadFile] = File(default=[])):
        return added_redirect(save_manual(text, links, images))

    @app.post("/collect")
    def collect():
        if lock_holder(lock_path) is None:
            subprocess.Popen([sys.executable, "collector.py"], cwd=str(APP_DIR),
                             start_new_session=True)
        return RedirectResponse("/", status_code=303)

    return app


app = make_app(config.DATA_DIR)
