"""LAN browsing page for collected VK posts."""
from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from urllib.parse import urlencode

import config
import db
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
        url = m.group(0)
        tail = ""
        while url and url[-1] in ".,;:!?)":
            tail = url[-1] + tail
            url = url[:-1]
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


def fmt_size(n: int) -> str:
    if n >= 1024 ** 3:
        return "%.2f GB" % (n / 1024 ** 3)
    return "%.1f MB" % (n / 1024 ** 2)


def make_app(data_dir: Path) -> FastAPI:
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

    app.mount("/images", StaticFiles(directory=str(images_dir)), name="images")
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def back(q: str, view: str) -> RedirectResponse:
        params = {}
        if q:
            params["q"] = q
        if view != "new":
            params["status"] = view
        url = "/" + ("?" + urlencode(params) if params else "")
        return RedirectResponse(url, status_code=303)

    @app.get("/")
    def index(request: Request, q: str = "", status: str = "new"):
        if status not in VIEWS:
            status = "new"
        conn = db.connect(db_path)
        try:
            posts = db.list_posts(conn, q=q.strip(), status=status)
            last = db.last_run(conn)
            last_ok = db.last_ok_run(conn)
        finally:
            conn.close()
        total = len(posts)
        posts = posts[:MAX_POSTS]
        holder = lock_holder(lock_path)
        error = last["error"] if last is not None else None
        ctx = {
            "posts": posts,
            "total": total,
            "shown": len(posts),
            "q": q,
            "status": status,
            "views": VIEWS,
            "holder": holder,
            "login_error": error in LOGIN_ERRORS,
            "gap_possible": error == "gap_possible",
            "last_ok": (datetime.fromtimestamp(last_ok["finished_at"] or last_ok["started_at"], MSK)
                        .strftime("%H:%M")) if last_ok is not None else None,
            "images_size": fmt_size(dir_size(images_dir)),
        }
        return templates.TemplateResponse(request, "index.html", ctx)

    @app.post("/posts/{post_id}/status")
    def post_status(post_id: int, status: str = Form(...), q: str = Form(""),
                    view: str = Form("new")):
        conn = db.connect(db_path)
        try:
            db.set_status(conn, post_id, status)
        finally:
            conn.close()
        return back(q, view if view in VIEWS else "new")

    @app.post("/collect")
    def collect():
        if lock_holder(lock_path) is None:
            subprocess.Popen([sys.executable, "collector.py"], cwd=str(APP_DIR),
                             start_new_session=True)
        return RedirectResponse("/", status_code=303)

    return app


app = make_app(config.DATA_DIR)
