"""Collector run: capture VK wall.get pages in a logged-in browser and store posts."""
from __future__ import annotations

import json
import random
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, ContextManager, Iterator, Optional

import config
import db
import paging
from extract import parse_post
from images import download_image
from lock import ProfileBusy, profile_lock

MAX_PAGES = 20


class LoginExpired(Exception):
    pass


class NoWallData(Exception):
    pass


class VkError(Exception):
    """VK answered wall.get with an error object; .args[0] is the stored code."""


_URL_QUERY_RE = re.compile(r"(https?://[^\s?#]+)[?#]\S*")


def scrub(text: str) -> str:
    """Drop query strings / fragments from any URL in a message (tokens live there)."""
    return _URL_QUERY_RE.sub(r"\1", text)


def vk_error_code(data) -> Optional[str]:
    if isinstance(data, dict) and "error" in data:
        err = data["error"]
        code = err.get("error_code") if isinstance(err, dict) else None
        return "captcha" if code == 14 else "vk_error"
    return None


def classify_exception(e: BaseException) -> str:
    if isinstance(e, (TimeoutError, ConnectionError)) or type(e).__name__ == "TimeoutError":
        return "network"
    if "net::ERR_" in str(e):
        return "network"
    return "internal"


class Incomplete(Exception):
    pass


def _log_error(what: str, e: BaseException) -> None:
    print("%s: %s: %s" % (what, type(e).__name__, scrub(str(e))[:300]), file=sys.stderr, flush=True)


@dataclass
class RunResult:
    ok: bool
    pages: int
    posts_new: int
    images_new: int
    error: Optional[str]


def download_pending(conn, now: Callable[[], int], download: Callable[[str, Path], bool],
                     images_dir: Path) -> int:
    images_new = 0
    for row in db.pending_images(conn, now()):
        try:
            rel = "%d/%d.jpg" % (row["post_id"], row["position"])
            if download(row["vk_url"], images_dir / rel):
                db.mark_image_downloaded(conn, row["id"], rel, now())
                images_new += 1
        except Exception as e:  # noqa: BLE001
            _log_error("image download", e)
    return images_new


def run_once(conn, fetcher_factory: Callable[[], ContextManager], now: Callable[[], int],
             download: Callable[[str, Path], bool], images_dir: Path) -> RunResult:
    run_id = db.start_run(conn, now())
    pages = 0
    try:
        last_id = db.max_post_id(conn)
        all_items: list = []
        last_page: list = []
        exhausted = True
        with fetcher_factory() as fetcher:
            for page in fetcher.pages():
                pages += 1
                all_items.extend(page)
                last_page = page
                if not paging.should_load_more(page, last_id, pages, MAX_PAGES):
                    exhausted = False
                    break
        gap = False
        if (last_id is not None and exhausted
                and paging.should_load_more(last_page, last_id, 0, MAX_PAGES)):
            # paging ended early: saving now would move max_post_id past a hole
            if db.recent_errors(conn, run_id, 2) == ["incomplete", "incomplete"]:
                gap = True
            else:
                raise Incomplete()
        known = {it["id"] for it in all_items if db.has_post(conn, it["id"])}
        posts_new = 0
        to_save = paging.posts_to_save(all_items, last_id, known)
        for item in sorted(to_save, key=lambda it: it["id"]):  # oldest first: partial commit = prefix
            if db.upsert_post(conn, parse_post(item), now()):
                posts_new += 1
        images_new = download_pending(conn, now, download, images_dir)
        error = "gap_possible" if gap else None
        if pages >= MAX_PAGES and paging.should_load_more(last_page, last_id, 0, MAX_PAGES):
            error = "gap_possible"
        result = RunResult(True, pages, posts_new, images_new, error)
    except LoginExpired:
        result = RunResult(False, pages, 0, 0, "login_expired")
    except NoWallData:
        result = RunResult(False, pages, 0, 0, "no_wall_data")
    except VkError as e:
        result = RunResult(False, pages, 0, 0, str(e.args[0]))
    except Incomplete:
        result = RunResult(False, pages, 0, 0, "incomplete")
    except Exception as e:  # noqa: BLE001
        _log_error("collector error", e)
        result = RunResult(False, pages, 0, 0, classify_exception(e))
    db.finish_run(conn, run_id, now(), result.ok, result.pages, result.posts_new,
                  result.images_new, result.error)
    return result


def _balanced_object(text: str, start: int) -> Optional[str]:
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def parse_inline_wall(html: str) -> Optional[dict]:
    idx = html.find('"wall.get"')
    while idx != -1:
        r = html.find('"response":', idx)
        if r == -1:
            return None
        brace = html.find("{", r)
        obj = _balanced_object(html, brace) if brace != -1 else None
        if obj:
            try:
                data = json.loads(obj)
                if isinstance(data, dict) and isinstance(data.get("items"), list):
                    return data
            except ValueError:
                pass
        idx = html.find('"wall.get"', idx + 1)
    return None


def parse_inline_post(html: str) -> Optional[dict]:
    """The `response` object of the wall.getById preload embedded in a post page."""
    idx = html.find('{"method":"wall.getById"')
    if idx == -1:
        return None
    obj = _balanced_object(html, idx)
    if not obj:
        return None
    try:
        data = json.loads(obj)
    except ValueError:
        return None
    resp = data.get("response") if isinstance(data, dict) else None
    if isinstance(resp, dict) and isinstance(resp.get("items"), list):
        return resp
    return None


def fetch_one(conn, post_id: int, fetch_html: Callable[[int], str], now: Callable[[], int],
              download: Callable[[str, Path], bool], images_dir: Path) -> str:
    """Add a single post by id. Returns "added", "exists" or "notfound"."""
    if db.has_post(conn, post_id):
        return "exists"
    resp = parse_inline_post(fetch_html(post_id))
    items = resp["items"] if resp else []
    if not items or items[0].get("id") != post_id or items[0].get("owner_id") != config.OWNER_ID:
        return "notfound"
    db.upsert_post(conn, parse_post(items[0]), now(), source="link")
    download_pending(conn, now, download, images_dir)
    return "added"


class PlaywrightFetcher:
    def __init__(self) -> None:
        self._pw = None
        self._ctx = None
        self._page = None
        self._captured: list = []
        self._error: Optional[str] = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright  # lazy: tests need no browser
        self._pw = sync_playwright().start()
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(config.PROFILE_DIR), executable_path=config.CHROMIUM, headless=True,
                args=["--no-first-run"], viewport={"width": 1280, "height": 900},
                user_agent=config.USER_AGENT)
            self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
            self._page.on("response", self._on_response)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        try:
            if self._ctx:
                self._ctx.close()
        finally:
            if self._pw:
                self._pw.stop()
        return False

    def _on_response(self, resp) -> None:
        if "/method/wall.get" not in resp.url:
            return
        try:
            data = resp.json()
            err = vk_error_code(data)
            if err:
                self._error = err
                return
            items = data["response"]["items"]
            if items and all(it.get("owner_id") == config.OWNER_ID for it in items):
                self._captured.append(items)
        except Exception:  # noqa: BLE001
            pass

    def post_html(self, post_id: int) -> str:
        self._page.goto("https://vk.ru/wall%d_%d" % (config.OWNER_ID, post_id),
                        wait_until="domcontentloaded")
        try:
            self._page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:  # noqa: BLE001
            pass
        return self._page.content()

    def pages(self) -> Iterator[list]:
        page = self._page
        page.goto(config.GROUP_URL, wait_until="domcontentloaded")
        try:
            page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:  # noqa: BLE001
            pass
        if "login" in page.url.split("?")[0] or page.query_selector("input[type=password]"):
            raise LoginExpired()
        if self._error and not self._captured:
            raise VkError(self._error)
        if self._captured:
            first = self._captured[0]
        else:
            inline = parse_inline_wall(page.content())
            if not inline or not inline.get("items"):
                raise NoWallData()
            first = inline["items"]
            self._captured.append(first)
        yield first
        seen = 1
        while True:
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            time.sleep(random.uniform(3, 6))
            deadline = time.time() + 10
            while len(self._captured) <= seen and not self._error and time.time() < deadline:
                page.wait_for_timeout(500)
            if self._error:
                raise VkError(self._error)
            if len(self._captured) <= seen:
                return
            yield self._captured[seen]
            seen += 1


def main_post(post_id: int) -> int:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = db.connect(config.DB_PATH)
    try:
        with profile_lock(config.LOCK_PATH, "collector"):
            with PlaywrightFetcher() as fetcher:
                res = fetch_one(conn, post_id, fetcher.post_html, lambda: int(time.time()),
                                download_image, config.IMAGES_DIR)
    except ProfileBusy:
        print("post %d busy" % post_id, flush=True)
        return 4
    except Exception as e:  # noqa: BLE001
        _log_error("post fetch error", e)
        print("post %d error" % post_id, flush=True)
        return 1
    finally:
        conn.close()
    if res == "notfound":
        print("post %d notfound" % post_id, flush=True)
        return 3
    n = 0
    if res == "added":
        c = db.connect(config.DB_PATH)
        try:
            n = c.execute("SELECT COUNT(*) FROM images WHERE post_id=?", (post_id,)).fetchone()[0]
        finally:
            c.close()
    print("post %d %s images=%d" % (post_id, res, n), flush=True)
    return 0


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--post":
        if not sys.argv[2].isdigit():
            return 1
        return main_post(int(sys.argv[2]))
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = db.connect(config.DB_PATH)
    try:
        try:
            with profile_lock(config.LOCK_PATH, "collector"):
                result = run_once(conn, PlaywrightFetcher, lambda: int(time.time()),
                                  download_image, config.IMAGES_DIR)
        except ProfileBusy:
            t = int(time.time())
            rid = db.start_run(conn, t)
            db.finish_run(conn, rid, t, False, 0, 0, 0, "busy")
            result = RunResult(False, 0, 0, 0, "busy")
    finally:
        conn.close()
    if result.ok:
        line = "run ok pages=%d new=%d images=%d" % (result.pages, result.posts_new, result.images_new)
        if result.error:
            line += " warning=%s" % result.error
    else:
        line = "run failed error=%s" % result.error
    print(line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
