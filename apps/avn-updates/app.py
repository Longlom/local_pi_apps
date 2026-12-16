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

from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from urllib.parse import urlencode

import config
import db
import games
from extract import trim_url
from lock import lock_holder

APP_DIR = Path(__file__).resolve().parent
MSK = ZoneInfo("Europe/Moscow")
MAX_POSTS = 200
VIEWS = ("new", "used", "skipped", "all")
LOGIN_ERRORS = ("login_expired", "no_wall_data")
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
              game: str = ""):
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

    @app.post("/collect")
    def collect():
        if lock_holder(lock_path) is None:
            subprocess.Popen([sys.executable, "collector.py"], cwd=str(APP_DIR),
                             start_new_session=True)
        return RedirectResponse("/", status_code=303)

    return app


app = make_app(config.DATA_DIR)
