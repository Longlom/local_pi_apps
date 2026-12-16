# AVN updates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Collect new posts (text, images, links) from the closed VK group `vk.ru/beingadik` every hour on the Raspberry Pi, and browse them at `http://avn-updates.local/`.

**Architecture:**
- An hourly systemd oneshot runs `collector.py`.
- The collector drives the system Chromium through Playwright, using a persistent profile that is already logged in to VK. It captures the `wall.get` JSON that VK's own page loads, scrolling until it reaches already-saved posts. It stores the posts in SQLite and downloads images over plain HTTP.
- A FastAPI + Jinja page reads the same database. Caddy routes `avn-updates.local` to it.

**Tech Stack:** Python 3.13, Playwright (pip, used with `/usr/bin/chromium`), FastAPI, uvicorn, Jinja2, SQLite (stdlib `sqlite3`), `unittest`, systemd, Caddy, avahi mDNS.

**Spec:** `docs/superpowers/specs/2026-12-16-vk-collector-design.md`. Read it before starting any task.

## Global Constraints

- App folder `apps/avn-updates/`, installed to `/opt/rasp/apps/avn-updates`, running as `longlom`.
- Web port `8091`, mDNS name `avn-updates.local`.
- Group: `GROUP_URL=https://vk.ru/beingadik`, `OWNER_ID=-192514672`.
- Post URL format: `https://vk.ru/wall-192514672_<id>`.
- Chromium: `executable_path="/usr/bin/chromium"`. Profile: `data/profile/`. Lock: `data/profile.lock`. DB: `data/avn.sqlite`. Images: `data/images/<post_id>/<n>.jpg`.
- First run (empty DB) saves only the first page (10 newest). Later runs save every post with `id > last_id`.
- Pause 3–6 s at random between scrolls. Cap at 20 pages per run; reaching the cap records `gap_possible`.
- Never log or print access tokens, cookie values, `hash`, `access_key`, `track_code` or `web_view_token`.
- Tests use `unittest`, as in `apps/budget`. Run them from `apps/avn-updates` with `.venv/bin/python -m unittest -v`.
- Work on branch `avn-updates`, off `master`. Do not stage the user's uncommitted `README.md` change. Leave it as is until Task 7, which edits README.
- Pi access: `ssh -i ~/.ssh/id_ed25519_evrika longlom@192.168.3.42`. The VK spike lives in `/home/longlom/vk-spike/`, which has `profile/`, `captures2/wall_01.json` and `captures2/wall_03.json`.

## Review Focus

1. **VK login expired:** the page redirects to a login URL. Expect the run to be recorded as `login_expired`, no posts changed, the banner shown, and exit code 0 so the timer doesn't spam failures. Test: `test_run_records_login_expired` (Task 4).
2. **Pinned old post at the top:** it must not stop pagination early, and must not be counted as "new" again. Tests: `test_pinned_old_post_does_not_stop` and `test_pinned_post_not_resaved_as_new` (Task 3).
3. **Re-collecting a post the user already marked Used:** its `status` and `note` must stay unchanged. Test: `test_upsert_keeps_status_and_note` (Task 2).
4. **An image download fails (timeout or 404):** the post is still saved, and the image is retried next run while less than 7 days old. Tests: `test_failed_download_left_pending` (Task 4) and `test_pending_images_age_limit` (Task 2).
5. **A post with an empty text, only a repost, or only a video:** it must still render a card and not crash extraction. Tests: `test_parse_repost_uses_copy_history` and `test_parse_video_only_post` (Task 1), and `test_index_renders_empty_text_post` (Task 5).

---

### Task 1: Scaffold, fixtures and post extraction

**Files:**
- Create: `apps/avn-updates/extract.py`, `apps/avn-updates/requirements.txt`, `apps/avn-updates/tests/__init__.py`, `apps/avn-updates/tests/test_extract.py`, `apps/avn-updates/tests/fixtures/wall_page1.json`, `apps/avn-updates/tests/fixtures/wall_page2.json`, `apps/avn-updates/tests/fixtures/make_fixtures.py`
- Modify: `.gitignore`. Add `apps/avn-updates/config.env`, `apps/avn-updates/data/` and `apps/avn-updates/.venv/`.

**Interfaces:**
- Produces:

```python
@dataclass
class ImageRef:
    position: int
    vk_url: str
    width: int
    height: int
    kind: str  # "photo" | "link" | "video_preview"

@dataclass
class LinkRef:
    url: str
    source: str  # "text" | "attachment" | "vk_markup" | "repost" | "video"
    title: str = ""

@dataclass
class ParsedPost:
    post_id: int
    owner_id: int
    date: int
    text: str
    vk_url: str
    likes: int
    views: int
    reposts: int
    comments: int
    is_repost: bool
    is_pinned: bool
    images: list[ImageRef]
    links: list[LinkRef]
    raw_json: str

def parse_post(item: dict) -> ParsedPost
def extract_links(text: str) -> list[LinkRef]
def largest_size(sizes: list[dict]) -> dict | None
```

- `requirements.txt`: `playwright>=1.49`, `fastapi>=0.115.0`, `uvicorn[standard]>=0.32.0`, `jinja2>=3.1.4`, `python-multipart>=0.0.12`, `httpx>=0.27` (httpx is for the TestClient).

- [ ] **Step 1: Create the branch and venv.**
  - `git checkout -b avn-updates`
  - `cd apps/avn-updates && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
- [ ] **Step 2: Write `tests/fixtures/make_fixtures.py`.**
  - It reads a captured spike file (shape `{"url","status","json":{"response":{...}}}`) and writes only `{"response": {"items": [...], "next_from": ...}}`.
  - It deletes the keys `profiles`, `groups`, `access_key`, `hash`, `track_code`, `web_view_token`, `reaction_sets` and `header` recursively.
  - Copy `~/vk-spike/captures2/wall_01.json` and `wall_03.json` from the Pi with `scp` into a scratch folder, and run the script to produce `wall_page1.json` and `wall_page2.json`.
  - Check `grep -c access_token tests/fixtures/*.json` returns 0. If the spike file's top-level shape differs, adapt the reader and say how in the commit message.
- [ ] **Step 3: Write the failing tests in `tests/test_extract.py`.**

```python
def test_parse_first_fixture_post():
    item = load("wall_page1.json")["response"]["items"]  # first non-pinned item
    p = parse_post(first_non_pinned(item))
    assert p.owner_id == -192514672
    assert p.vk_url == f"https://vk.ru/wall-192514672_{p.post_id}"
    assert p.date > 1_700_000_000 and isinstance(p.text, str)

def test_post_111319_has_five_photos_largest_size():
    item = find(items_all(), 111319)
    p = parse_post(item)
    assert [i.kind for i in p.images] == ["photo"] * 5
    for img, att in zip(p.images, item["attachments"]):
        best = max(att["photo"]["sizes"], key=lambda s: s["width"] * s["height"])
        assert (img.vk_url, img.width, img.height) == (best["url"], best["width"], best["height"])

def test_extract_links_raw_urls_and_vk_markup():
    links = extract_links("see https://store.steampowered.com/app/1/ and [club123|Name] [id5|Bob] https://vk.cc/abc https://store.steampowered.com/app/1/")
    assert [(l.url, l.source) for l in links] == [
        ("https://store.steampowered.com/app/1/", "text"),
        ("https://vk.cc/abc", "text"),
        ("https://vk.ru/club123", "vk_markup"),
        ("https://vk.ru/id5", "vk_markup"),
    ]

def test_trailing_punctuation_trimmed():
    assert extract_links("(https://patreon.com/x).")[0].url == "https://patreon.com/x"

def test_parse_repost_uses_copy_history():
    item = {"id": 1, "owner_id": -192514672, "date": 1, "text": "",
            "copy_history": [{"id": 9, "owner_id": -5, "text": "orig https://a.b/c",
                              "attachments": [photo_att(800, 600)]}]}
    p = parse_post(item)
    assert p.is_repost and p.text == "orig https://a.b/c"
    assert ("https://vk.ru/wall-5_9", "repost") in [(l.url, l.source) for l in p.links]
    assert len(p.images) == 1

def test_parse_link_attachment():
    item = base_item(attachments=[{"type": "link", "link": {"url": "https://x.y/z", "title": "T",
            "photo": {"sizes": [size(100, 50), size(1000, 500)]}}}])
    p = parse_post(item)
    assert LinkRef("https://x.y/z", "attachment", "T") in p.links
    assert p.images[0].kind == "link" and p.images[0].width == 1000

def test_parse_video_only_post():
    item = base_item(text="", attachments=[{"type": "video", "video": {"owner_id": -1, "id": 2,
            "image": [{"url": "u1", "width": 320, "height": 240}, {"url": "u2", "width": 1280, "height": 720}]}}])
    p = parse_post(item)
    assert p.images[0].kind == "video_preview" and p.images[0].vk_url == "u2"
    assert ("https://vk.ru/video-1_2", "video") in [(l.url, l.source) for l in p.links]

def test_missing_counts_default_zero():
    p = parse_post(base_item())  # no likes/views keys
    assert (p.likes, p.views, p.reposts, p.comments) == (0, 0, 0, 0)
```

  Define the small helpers (`load`, `base_item`, `photo_att`, `size`, `find`) in the test file.

  Expected link order: text URLs in order of appearance, then VK markup, then attachments, then repost or video. Remove duplicates by URL, keeping the first.
- [ ] **Step 4: Run the tests and confirm they fail.** Run `.venv/bin/python -m unittest tests.test_extract -v`. They should fail with ImportError.
- [ ] **Step 5: Implement `extract.py` with the interfaces above.**
  - Find URLs with the regex `https?://[^\s<>\]\[]+`, then strip any trailing `.,;:!?)»"'`.
  - Match VK markup with `\[(club|public|id)(\d+)\|[^\]]*\]`. `public` maps to `https://vk.ru/public<n>`.
  - Photo sizes are taken from `photo.sizes`, the link photo from `link.photo.sizes`, and video previews from `video.image`.
  - `largest_size` picks the size with the biggest `width*height`.
  - `raw_json` is `json.dumps(item, ensure_ascii=False)` of the original item.
- [ ] **Step 6: Run the tests and confirm they pass.** Same command. Expected: all PASS.
- [ ] **Step 7: Commit.** `git add .gitignore apps/avn-updates && git commit -m "avn-updates: post extraction with fixtures"`

### Task 2: Database

**Files:**
- Create: `apps/avn-updates/db.py`, `apps/avn-updates/tests/test_db.py`

**Interfaces:**
- Consumes: `ParsedPost`, `ImageRef` and `LinkRef` from `extract.py`.
- Produces:

```python
def connect(path: Path) -> sqlite3.Connection          # creates schema, row_factory=sqlite3.Row, WAL
def max_post_id(conn) -> int | None                    # highest post_id among is_pinned=0 rows, else any row, else None
def has_post(conn, post_id: int) -> bool
def upsert_post(conn, p: ParsedPost, now: int) -> bool # True if newly inserted
def pending_images(conn, now: int, max_age_s: int = 7*86400) -> list[sqlite3.Row]  # local_path IS NULL and post first_seen >= now-max_age_s
def mark_image_downloaded(conn, image_id: int, local_path: str, now: int) -> None
def start_run(conn, now: int) -> int
def finish_run(conn, run_id: int, now: int, ok: bool, pages: int, posts_new: int, images_new: int, error: str | None) -> None
def last_run(conn) -> sqlite3.Row | None
def last_ok_run(conn) -> sqlite3.Row | None
def list_posts(conn, q: str = "", status: str = "new") -> list[dict]  # newest first; status "all" disables filter; each dict has "images" and "links" lists
def set_status(conn, post_id: int, status: str) -> None  # status in ("new","used","skipped") else ValueError
```

- Schema: the tables `posts`, `images` (plus an `id INTEGER PRIMARY KEY`), `links` and `runs` (plus `id`), exactly as in the spec's Data table. Add the unique constraints `images(post_id, position)` and `links(post_id, url)`.

- [ ] **Step 1: Write the failing tests in `tests/test_db.py`.**
  - `test_upsert_inserts_then_updates`:
    - the first call returns True;
    - the second call, with changed `text` and `likes`, returns False;
    - the row has the new text and likes, and `last_seen` has been updated.
  - `test_upsert_keeps_status_and_note`: `set_status(…, "used")`, set the `note` by hand with SQL, upsert the same post again, then check that `status == "used"` and the note is unchanged.
  - `test_upsert_does_not_duplicate_images_or_links`: upserting twice gives the same row counts.
  - `test_max_post_id_ignores_pinned`:
    - with an old pinned post (id 50, `is_pinned`) and a newer normal post (id 40), it returns 40;
    - with only the pinned post, it returns 50;
    - on an empty DB, it returns None.
  - `test_pending_images_age_limit`: an image on a post first seen 8 days ago is not returned. One seen 1 day ago is returned. Once marked downloaded, it is not returned.
  - `test_list_posts_search_and_filter`:
    - `q` matches the text case-insensitively, and also Cyrillic: "эпизод" finds "Эпизода";
    - results are newest-first by `date`;
    - `status="all"` returns everything.
  - `test_set_status_rejects_unknown`: raises ValueError.
  - `test_runs_last_ok`: after one failed and one ok run, `last_ok_run` returns the ok one and `last_run` returns the latest.

  Note on Cyrillic search: SQLite `LIKE` is ASCII-only for case folding. Filter in Python with `str.casefold()`, or register a `casefold` SQL function.
- [ ] **Step 2: Run the tests and confirm they fail.** Run `.venv/bin/python -m unittest tests.test_db -v`. Expected: ImportError.
- [ ] **Step 3: Implement `db.py`.**
- [ ] **Step 4: Run all the tests and confirm they pass.** Run `.venv/bin/python -m unittest -v`.
- [ ] **Step 5: Commit.** `git commit -am "avn-updates: sqlite storage"` (add `db.py` and the tests first).

### Task 3: Pagination stop rule

**Files:**
- Create: `apps/avn-updates/paging.py`, `apps/avn-updates/tests/test_paging.py`

**Interfaces:**
- Produces:

```python
def should_load_more(page_items: list[dict], last_id: int | None, pages_loaded: int, max_pages: int = 20) -> bool
def posts_to_save(all_items: list[dict], last_id: int | None, known_ids: set[int]) -> list[dict]
```

- Rules:
  - `should_load_more`:
    - returns False if `last_id is None` (first run: one page only);
    - returns False if `pages_loaded >= max_pages`;
    - returns False if `len(page_items) < 10` (end of wall);
    - returns False if any item with no `is_pinned` has `id <= last_id`;
    - otherwise True.
  - `posts_to_save`:
    - the first run (`last_id is None`) returns all the first page's items;
    - otherwise it returns non-pinned items with `id > last_id`, plus pinned items whose id isn't in `known_ids`;
    - remove duplicates by id.

- [ ] **Step 1: Write the failing tests.**
  - `test_first_run_one_page`
  - `test_stops_when_known_post_reached`
  - `test_continues_when_all_new`
  - `test_pinned_old_post_does_not_stop`: the page is `[pinned id 5, 30..21]` with `last_id=20`, so it continues.
  - `test_pinned_post_not_resaved_as_new`: pinned id 5 is in `known_ids`, so it is excluded.
  - `test_cap_reached`: `pages_loaded=20` returns False.
  - `test_short_page_stops`
  - `test_posts_to_save_dedupes_across_pages`

  Build items as `{"id": n}` or `{"id": n, "is_pinned": 1}`.
- [ ] **Step 2: Run the tests and confirm they fail.** Run `.venv/bin/python -m unittest tests.test_paging -v`.
- [ ] **Step 3: Implement `paging.py`.**
- [ ] **Step 4: Run the tests and confirm they pass.**
- [ ] **Step 5: Commit.** `git commit -m "avn-updates: pagination stop rule"`

### Task 4: Collector run (browser, lock, images)

**Files:**
- Create: `apps/avn-updates/lock.py`, `apps/avn-updates/images.py`, `apps/avn-updates/collector.py`, `apps/avn-updates/config.py`, `apps/avn-updates/tests/test_collector.py`

**Interfaces:**
- Consumes: `extract.parse_post`, all of `db`, and `paging`.
- Produces:

```python
# config.py — reads env (loaded by run scripts from config.env) with defaults:
DATA_DIR: Path            # env DATA_DIR, default <app>/data
DB_PATH, PROFILE_DIR, LOCK_PATH, IMAGES_DIR: Path
GROUP_URL = os.environ.get("GROUP_URL", "https://vk.ru/beingadik")
OWNER_ID = int(os.environ.get("OWNER_ID", "-192514672"))
CHROMIUM = os.environ.get("CHROMIUM", "/usr/bin/chromium")

# lock.py
class ProfileBusy(Exception): ...
@contextmanager
def profile_lock(path: Path, holder: str)  # fcntl.flock LOCK_EX|LOCK_NB; writes holder ("collector"/"login") into file; raises ProfileBusy
def lock_holder(path: Path) -> str | None  # holder name if currently locked, else None (probe with a non-blocking flock)

# images.py
def download_image(url: str, dest: Path, timeout: float = 30) -> bool  # urllib, User-Agent "Mozilla/5.0", atomic write via .part, False on any error

# collector.py
class Fetcher(Protocol):
    def pages(self) -> Iterator[list[dict]]  # yields wall.get item lists, first page then one per scroll
@dataclass
class RunResult: ok: bool; pages: int; posts_new: int; images_new: int; error: str | None
def run_once(conn, fetcher_factory: Callable[[], ContextManager[Fetcher]], now: Callable[[], int], download: Callable[[str, Path], bool], images_dir: Path) -> RunResult
def main() -> int  # takes profile_lock("collector"); on ProfileBusy records error "busy"; always returns 0
class LoginExpired(Exception): ...
class NoWallData(Exception): ...
class PlaywrightFetcher  # real Fetcher
```

- **`PlaywrightFetcher` behaviour:**
  - It uses `launch_persistent_context(PROFILE_DIR, executable_path=CHROMIUM, headless=True)` and registers a `response` listener that keeps JSON bodies of URLs containing `/method/wall.get` whose `response.items[*].owner_id == OWNER_ID`.
  - It goes to `GROUP_URL` and waits for `networkidle`.
  - If the URL path contains `login`, or a password input is present, it raises `LoginExpired`.
  - The first page is the first captured response. If there is none, it parses the inline preload in `page.content()`: find `"wall.get"`, then the following `"response":{...}` object with a balanced-brace scan and `json.loads`. If that also fails, it raises `NoWallData`.
  - Each later page: `page.evaluate("window.scrollTo(0, document.body.scrollHeight)")`, sleep `random.uniform(3, 6)`, then wait up to 10 s for a new captured response. If none arrives, the generator ends.
- **`run_once` flow:**
  1. `last_id = db.max_post_id`.
  2. Iterate the fetcher's pages while `paging.should_load_more` holds.
  3. Pick posts with `paging.posts_to_save`, then `parse_post` and `upsert_post` each.
  4. For `db.pending_images`, download to `images_dir/<post_id>/<position>.jpg`.
  5. If the cap was hit and the last page still had only new posts, set `error="gap_possible"` with `ok=True`.
  6. `LoginExpired` gives `error="login_expired"`, `NoWallData` gives `error="no_wall_data"`, any other exception gives `error="network"` (message logged). These three set `ok=False`, and no posts are written in these cases.

- [ ] **Step 1: Write the failing tests in `tests/test_collector.py`.** Use a `FakeFetcher` built from the fixtures and a temporary DB.
  - `test_first_run_saves_first_page_only`: `FakeFetcher([page1, page2])`, so the DB has exactly `len(page1 items)` posts, `pages == 1`, and the downloads were requested for every image.
  - `test_second_run_collects_until_known`:
    - seed the DB with page 1 minus its 3 newest non-pinned posts;
    - the run saves exactly those 3, with `pages == 1`.
  - `test_run_walks_pages_when_gap_large`: seed with only the oldest post of page 2. The run loads 2 pages and saves all newer posts.
  - `test_run_records_login_expired`: a fetcher that raises `LoginExpired` gives a `last_run` error of `login_expired`, `ok=0`, and an unchanged post count.
  - `test_failed_download_left_pending`: with a download that returns False, the post is saved and the image's `local_path` stays NULL. The next run, with a successful download, fills it.
  - `test_profile_lock_busy`: holding `profile_lock(p, "login")`, entering `profile_lock(p, "collector")` raises `ProfileBusy`, and `lock_holder(p) == "login"`.
  - `test_download_image_writes_file`: serve a file from `http.server` on `127.0.0.1` in a thread. It returns True and writes the file. A 404 URL returns False and leaves no `.part` file.
- [ ] **Step 2: Run the tests and confirm they fail.** Run `.venv/bin/python -m unittest tests.test_collector -v`.
- [ ] **Step 3: Implement `config.py`, `lock.py`, `images.py` and `collector.py`.** `main()` logs one line per run to stdout, for example `run ok pages=1 new=3 images=4` or `run failed error=login_expired`, with no secrets.
- [ ] **Step 4: Run all the tests and confirm they pass.** Run `.venv/bin/python -m unittest -v`.
- [ ] **Step 5: Commit.** `git commit -m "avn-updates: collector run with lock and image downloads"`

### Task 5: Web page

**Files:**
- Create: `apps/avn-updates/app.py`, `apps/avn-updates/templates/index.html`, `apps/avn-updates/static/style.css`, `apps/avn-updates/static/app.js`, `apps/avn-updates/tests/test_app.py`

**Interfaces:**
- Consumes: `db.list_posts`, `db.set_status`, `db.last_run`, `db.last_ok_run`, `lock.lock_holder`, and `config`.
- Produces these routes:
  - `GET /?q=&status=new|used|skipped|all` returns HTML. The default status is `new`.
  - `POST /posts/{post_id}/status` with form `status` returns a 303 redirect back to `/` with the same `q` and `status`.
  - `POST /collect` starts `subprocess.Popen([sys.executable, "collector.py"], cwd=app_dir, start_new_session=True)` unless `lock_holder` is not None. It returns a 303 redirect to `/`.
  - `GET /images/...` is a static mount of `IMAGES_DIR`.
  - `GET /static/...` serves the static files.
  - `app.state` holds the DB path, so tests can point it at a temporary DB through an env var `DATA_DIR`.

- **The page content follows the spec's card sketch:**
  - Each card has:
    - a status select or buttons;
    - the local date and time (`Europe/Moscow`);
    - ♥ likes and 👁 views;
    - an "open on VK ↗" link to `vk_url`;
    - the full text with URLs turned into `<a target=_blank rel=noopener>`. Escape the HTML first, then linkify;
    - thumbnails of the local images (`/images/<post_id>/<n>.jpg`, with `loading=lazy`), each linking to the full file;
    - a links list;
    - **Copy text** and **Copy links** buttons, which use `navigator.clipboard`. Fall back to a hidden textarea plus `execCommand("copy")`, because the page is plain HTTP and the clipboard API isn't available on non-secure origins.
  - The header has:
    - search;
    - the status filter;
    - "last collected HH:MM ✓" from `last_ok_run`;
    - a red banner when `last_run.error` is in `login_expired`/`no_wall_data`. The banner text is: `VK login expired. From SSH run: /opt/rasp/apps/avn-updates/login.sh — then log in over VNC at 192.168.3.42:5900`;
    - a yellow banner for `gap_possible`, "Collect is running" or "Login window open" (from `lock_holder`);
    - the **Collect now** button.
  - The footer shows the size of `data/images` in MB or GB.
  - The layout is a single column that works on a phone. Style it plainly, like the budget app.

- [ ] **Step 1: Write the failing tests in `tests/test_app.py`.** Use `fastapi.testclient.TestClient` with a temporary `DATA_DIR`, seeding through `db.upsert_post` with parsed fixture posts.
  - `test_index_lists_new_posts_newest_first`: the first card has the highest date.
  - `test_index_renders_empty_text_post`: it returns 200.
  - `test_text_is_escaped_and_linkified`: text `<b>x</b> https://a.b/c` renders `&lt;b&gt;` and `<a href="https://a.b/c"`.
  - `test_set_status_moves_post_out_of_new`: posting status `used` makes the post disappear from `/`, and it appears in `/?status=used`.
  - `test_login_banner_shown`: after `finish_run(... error="login_expired")`, the page contains `login.sh`.
  - `test_collect_refused_when_locked`: hold the lock as "login", POST `/collect`, and check that no subprocess was started (patch `subprocess.Popen`) and that the page shows "Login window open".
  - `test_search_cyrillic`: `/?q=эпизод&status=all` finds the fixture post with "Эпизода".
- [ ] **Step 2: Run the tests and confirm they fail.** Run `.venv/bin/python -m unittest tests.test_app -v`.
- [ ] **Step 3: Implement the page.**
- [ ] **Step 4: Run all the tests and confirm they pass.**
- [ ] **Step 5: Commit.** `git commit -m "avn-updates: browsing page"`

### Task 6: Login window, run scripts, services and install

**Files:**
- Create: `apps/avn-updates/login.py`, `apps/avn-updates/login.sh`, `apps/avn-updates/run-web.sh`, `apps/avn-updates/run-collect.sh`, `apps/avn-updates/config.env.example`, `apps/avn-updates/avn-updates-web.service`, `apps/avn-updates/avn-updates-collect.service`, `apps/avn-updates/avn-updates-collect.timer`, `apps/avn-updates/install.sh`

**Interfaces:**
- Consumes: `config` and `lock.profile_lock("login")`.
- `login.py`:
  - takes the lock as `"login"`, or exits with "collector is running, try again in a minute";
  - opens a headed `launch_persistent_context` with `--ozone-platform=wayland` and `--start-maximized`, at `https://vk.ru/login`;
  - waits until the window is closed (`context.on("close")` or all pages closed), at most 15 minutes, then closes the context.
- `login.sh`: `export WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR=/run/user/1000`, then source `config.env`, then `exec .venv/bin/python login.py`. It refuses to run as root.
- `run-web.sh` and `run-collect.sh` follow `apps/budget/run.sh`:
  - copy `config.env` from the example if missing;
  - source it;
  - `run-web.sh` runs `exec .venv/bin/uvicorn app:app --host $HOST --port $PORT`;
  - `run-collect.sh` runs `exec .venv/bin/python collector.py`.
- `config.env.example`: `HOST=0.0.0.0`, `PORT=8091`, `DATA_DIR=data`, `GROUP_URL=https://vk.ru/beingadik`, `OWNER_ID=-192514672`, `CHROMIUM=/usr/bin/chromium`.
- Units:
  - the web unit is `Type=simple` with `Restart=always`, like `budget.service`;
  - the collect unit is `Type=oneshot` with `TimeoutStartSec=15min`;
  - the timer has `OnCalendar=hourly`, `RandomizedDelaySec=5min`, `Persistent=true` and `WantedBy=timers.target`.
- `install.sh` follows `apps/budget/install.sh`:
  - it must run under sudo, and the user is `SUDO_USER`;
  - apt installs `python3-venv` only (Chromium is already present; do not install another);
  - it creates the venv and runs `pip install -r requirements.txt`;
  - it creates `data/`;
  - it runs `chown -R` to the user;
  - for each unit, it rewrites `/opt/rasp/apps/avn-updates` to `APP_DIR` and injects `User=`/`Group=` with awk;
  - then `systemctl daemon-reload`, `enable --now avn-updates-web.service avn-updates-collect.timer`;
  - it does **not** start a collect run itself.

- [ ] **Step 1: Write the files.**
- [ ] **Step 2: Check the shell scripts.** Run `bash -n` on each `.sh`, and `systemd-analyze verify` on the units if it's available on the Mac (otherwise do this in Task 7 on the Pi). Expected: no errors.
- [ ] **Step 3: Commit.** `git commit -m "avn-updates: login window, services and installer"`

### Task 7: Gateway, quiet hours and README

**Files:**
- Modify: `apps/gateway/Caddyfile`. Add a `@avn host avn-updates.local` handle that reverse-proxies to `127.0.0.1:8091`, before the example block.
- Modify: `apps/gateway/mdns-names.txt`. Add `avn-updates.local`.
- Modify: `apps/gateway/www/index.html`. Add a card that copies the budget card's markup, with `href="http://avn-updates.local/"` and the title "AVN updates".
- Modify: `apps/gateway/install.sh`. Add the echo line `AVN:    http://avn-updates.local/`.
- Modify: `apps/quiet-hours/quiet-hours.sh`. Add `avn-updates-web.service` to `SERVICES=(…)` and to the start loop in `leave_quiet`. Do not add the timer.
- Modify: `README.md`. Add an `avn-updates.local` row to the table, and an "AVN updates" section covering: what it collects, the hourly timer, where the data lives, how to re-login (`/opt/rasp/apps/avn-updates/login.sh`, then VNC), logs (`journalctl -u avn-updates-collect -n 50`, `journalctl -u avn-updates-web -f`), and the redeploy rsync command (`--exclude .venv/ --exclude data/ --exclude config.env`).
  - Before editing, show the user's uncommitted README diff with `git diff README.md`. Keep their changes, and commit them together only if they're unrelated cosmetic edits. Otherwise, stage only your hunk with `git add -p`.

- [ ] **Step 1: Make the edits.**
- [ ] **Step 2: Check them.** Run `bash -n apps/quiet-hours/quiet-hours.sh`, and `grep -n avn` across the changed files. Expected: each file shows the new entry.
- [ ] **Step 3: Commit.** `git commit -m "avn-updates: gateway route, quiet hours, docs"`

### Task 8: Deploy and verify on the Pi

Nothing in this task changes the repo unless a fix is needed. Any fix goes back through the task that owns the code.

- [ ] **Step 1: Copy to the Pi.**
  - `rsync -az --exclude .venv/ --exclude data/ --exclude config.env --exclude __pycache__ apps/avn-updates/ longlom@192.168.3.42:/tmp/avn-updates/`
  - Then over SSH: `sudo mkdir -p /opt/rasp/apps/avn-updates && sudo rsync -a /tmp/avn-updates/ /opt/rasp/apps/avn-updates/`
  - Do the same for `apps/gateway` and `apps/quiet-hours`, to wherever they're currently installed. Check with `systemctl cat mdns-publish caddy quiet-hours-start` which paths are in use, and update those paths.
- [ ] **Step 2: Install.** `sudo /opt/rasp/apps/avn-updates/install.sh`, then the gateway's `sudo ./install.sh`, then quiet-hours' `sudo ./install.sh`. Expected: no errors, and `systemctl is-active avn-updates-web` gives `active`.
- [ ] **Step 3: Run the unit tests on the Pi.** `cd /opt/rasp/apps/avn-updates && .venv/bin/python -m unittest -v`. Expected: all pass.
- [ ] **Step 4: Move the logged-in profile.**
  - Check `pgrep -f vk-spike` is empty.
  - `mv /home/longlom/vk-spike/profile /opt/rasp/apps/avn-updates/data/profile` and `chown -R longlom:longlom` it.
- [ ] **Step 5: Run the first collection.** `sudo systemctl start avn-updates-collect.service`, then `journalctl -u avn-updates-collect -n 20`. Expected: `run ok pages=1 new=10 images=N`.
  - Check: `sqlite3`-free count via `.venv/bin/python -c "import db,config;c=db.connect(config.DB_PATH);print(c.execute('select count(*) from posts').fetchone()[0], c.execute('select count(*) from images where local_path is not null').fetchone()[0])"`. It should print 10, plus a number of images greater than 0.
  - If it reports `login_expired`, stop and report: the user must run `login.sh`.
- [ ] **Step 6: Check the second run.** Start the service again. Expected: `run ok pages=1 new=0` (or a few new posts if VK posted in between), and no duplicates.
- [ ] **Step 7: Check the timer.** `systemctl list-timers avn-updates-collect.timer`. Expected: the next run within the hour.
- [ ] **Step 8: Check the page from another device.**
  - From the Mac: `curl -s -o /dev/null -w '%{http_code}\n' http://avn-updates.local/` gives `200`, and `curl -s http://avn-updates.local/ | grep -c 'open on VK'` gives `10`.
  - Fetch one `/images/...` URL from the page. It should return 200 `image/jpeg`.
  - Also check `http://pi.local/` shows the AVN updates card.
- [ ] **Step 9: Clean up the spike.** Only after Step 5 passed: `rm -rf /home/longlom/vk-spike`.
- [ ] **Step 10: Report.** Include the outputs of Steps 5–8, for the user to open `http://avn-updates.local/` on their phone.
