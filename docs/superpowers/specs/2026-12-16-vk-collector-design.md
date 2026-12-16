# AVN updates (VK post collector): design

Date: 2026-12-16. Status: draft for approval.

## Intent

Collect posts from the VKontakte group **Being a DIK | Summer's Gone | vnBlog** (https://vk.ru/beingadik, id 192514672, closed group, about 12k members, about 10 posts a day). Keep each post's **text, images and every link** on the Raspberry Pi. Browse them on a page on the LAN at **http://avn-updates.local/**. The posts are source material for the user's own Telegram posts for a brand (not Nha Trang Insider).

## Goals

- **First run:** save the group's **10 newest posts** as the starting point.
- **Every run after that (hourly):** save **every post published since the newest one already saved**, with no gaps, even when more than 10 posts appeared since the last run.
- For each post, store:
  - the full text;
  - all images, as local copies in the largest size;
  - every link;
  - the date, a link to the original post, and likes, views and reposts.
- The browsing page at `avn-updates.local` (the "CRM"):
  - newest first;
  - text with links that can be clicked;
  - image thumbnails that open full size;
  - **Copy text** and **Copy links** buttons;
  - a status per post: **New / Used / Skipped**;
  - a text search.
- The page shows the time of the last successful collection and a clear warning when the VK login has expired.

## Non-goals (for now)

- Posting to Telegram, or any rewriting or AI step. The stored data must be easy to use for that later: text, local image files and a list of links per post.
- Other groups, comments, audio and video files, and backfilling posts older than the first 10.
- Access from outside the LAN, or multiple users.

## Anti-goals

- Touching the user's own Chromium profile or desktop session.
- Hammering VK. A run makes one page load and only the scrolls needed to reach already-saved posts, with human-like pauses. Getting the account flagged would make this a failure even if it technically works.
- Storing a VK password, token or cookie values in the repo or in logs.

## Constraints and facts (verified on the Pi on 2026-12-16)

- **Host:** the Raspberry Pi 4 at 192.168.3.42, running Debian 13 aarch64 with 8 GB RAM, about 49 GB free and Python 3.13.
- **The group is closed.** Logged out, VK shows no posts, and the official API needs a user token, which the user could not get.
- **The browser route works.**
  - The spike used Playwright from pip with the system Chromium (`/usr/bin/chromium` 149) and a separate persistent profile.
  - The user logged in once over VNC. A headless run then loaded `https://vk.ru/beingadik` logged in, with no captcha.
- **Where the posts come from:**
  - The page itself POSTs to `https://web.api.vk.ru/method/wall.get`. The response JSON has `items`, `profiles`, `groups` and `next_from`.
  - The first call on page load returns the **10 newest posts**. It is also preloaded inline in the page HTML.
  - **Paging:** scrolling to the bottom (`window.scrollTo(0, document.body.scrollHeight)`) makes the page request the next 10. The request carries `start_from` equal to the previous response's `next_from` (10, 20, 30, ...), with `offset=0`. This was verified for two pages, with no captcha or flood errors.
- **Post fields:**
  - basic: `id`, `owner_id` (-192514672), `date` (unix), `text`, `attachments[]`;
  - counts: `likes.count`, `views.count`, `reposts.count`, `comments.count`;
  - extra: `is_pinned` when present, and `copy_history` for reposts (not seen yet).
- **Photos:**
  - `sizes[]` entries have `type`, `width`, `height` and `url` on `sun9-NN.vkuserphoto.ru`.
  - Use the largest by width×height. It's usually `w`, up to 2048×2560.
  - Plain curl from the Pi with no cookies returned HTTP 200 `image/jpeg` (1.9 MB).
  - How long a URL stays valid is untested, so images are downloaded in the same run.
- **Links:**
  - In the sample, links are raw URLs in the text, such as Steam, Patreon and Reddit.
  - VK markup like `[club123|name]` and `vk.cc` short links may appear.
  - `link` attachments weren't in the sample, but are handled.
- **Quiet hours:** LAN web apps stop at 01:00 and start at 08:00 (Moscow time).
- **Repo pattern:**
  - Each app lives in `apps/<name>/` with `install.sh`, `run.sh`, `*.service`, `config.env.example` and a gitignored `data/`.
  - It's installed under `/home/longlom/rasp/apps/<name>` and routed by Caddy through an mDNS name.
  - The budget app is FastAPI + Jinja + SQLite, with no login.

## Approaches considered

1. **A separate Playwright browser profile, logged in once over VNC, run headless. (Chosen by the user.)** It reads the post JSON that VK's own page loads. It's robust to layout changes and isolated from the user's browser. Each run uses about 300–500 MB of RAM for a short time.
2. **Attach to the user's running Chromium through a debugging port.** No new login, but it depends on the desktop session, interferes with the user's browsing and breaks on restarts.
3. **Plain HTTP with the exported session cookie.** Light, but the cookies are encrypted by the keyring, the session expires and HTML parsing is fragile.

The official VK API with a user token was dropped: the user couldn't get a token.

## Design

### App layout

The repo folder is `apps/avn-updates/`, installed to `/home/longlom/rasp/apps/avn-updates`:

- `collector.py`: one run (algorithm below).
- `login.py` + `login.sh`: open a headed window of the same profile on the Pi's desktop. `login.sh` sets `WAYLAND_DISPLAY=wayland-0` and `XDG_RUNTIME_DIR=/run/user/1000`, and Chromium gets `--ozone-platform=wayland`. The user logs in over VNC and closes the window.
- `app.py` + `templates/` + `static/`: the FastAPI web page on port **8091**.
- `db.py`: SQLite at `data/avn.sqlite`.
- Images go in `data/images/<post_id>/<n>.jpg`. The browser profile lives in `data/profile/`.
- systemd units:
  - `avn-updates-web.service` runs the web page;
  - `avn-updates-collect.service` (oneshot) + `avn-updates-collect.timer` run the collector **every hour**.
  - This is the "cron job". It uses a systemd timer, like the rest of the repo, so its logs go to `journalctl`.
- Gateway: a Caddy `handle` block for `avn-updates.local`, a line in `mdns-names.txt` and a card on the index page.
- Everything runs as `longlom`, who owns the profile and the Wayland session.

### Collector run

1. Take the lock `data/profile.lock`. If the login window or another run holds it, exit and record `busy`.
2. Open the group page headless. Capture each `wall.get` response whose items have `owner_id == -192514672`. The first page falls back to the inline preload in the HTML.
3. Decide when to stop:
   - **Empty database (first run):** stop after the first page and save its 10 newest posts.
   - **Otherwise:** let `last_id` be the highest post id already saved. Keep scrolling to load the next page until a page holds a non-pinned post with `id <= last_id`, or the last page comes back short.
   - Pinned posts are ignored when deciding to stop. A pinned post is still saved if it's new.
   - Wait 3–6 s at random between scrolls.
   - A safety cap of **20 pages (200 posts)** applies. Hitting it records a `gap_possible` warning, which the page shows.
   - If paging ends early (the fetcher runs out of pages although the last page still held only newer posts), the run records `incomplete` (`ok=0`) and saves nothing, so the next run retries from the same newest id. After 3 consecutive `incomplete` runs the posts are saved and the run records `ok=1`, `gap_possible`. A `wall.get` error response records `captcha` (error_code 14) or `vk_error`; unexpected exceptions record `network` (timeouts, connection errors) or `internal`.
4. Upsert every non-pinned post with `id > last_id`, and the pinned post if new. Download missing images. Record the run.

### Data

| Table | Fields |
| --- | --- |
| `posts` | `post_id` PK, `owner_id`, `date`, `text`, `vk_url` (`https://vk.ru/wall-192514672_<id>`), `likes`, `views`, `reposts`, `comments`, `is_repost`, `is_pinned`, `status` (`new`/`used`/`skipped`, default `new`), `note`, `first_seen`, `last_seen`, `raw_json` |
| `images` | `post_id`, `position`, `vk_url`, `width`, `height`, `kind` (`photo`/`link`/`video_preview`), `local_path`, `downloaded_at` |
| `links` | `post_id`, `url`, `source` (`text`/`attachment`/`vk_markup`/`repost`/`video`), `title` |
| `runs` | `started_at`, `finished_at`, `ok`, `pages`, `posts_new`, `images_new`, `error` (`login_expired`, `no_wall_data`, `captcha`, `vk_error`, `network`, `internal`, `busy`, `incomplete`, `gap_possible`, other) |

`raw_json` keeps the original item, so fields can be added later without collecting again. A post that appears again (for example, the pinned one) updates its text, counts and `last_seen`, never its `status` or `note`.

### Content extraction

- **Reposts:** if `copy_history` is present, take the text, photos and links from `copy_history[0]`. Set `is_repost=1` and add the original post's URL as a link with `source='repost'`.
- **Images:**
  - save `photo` attachments, the photo inside a `link` attachment, and the largest preview of a `video` attachment;
  - for a video, also add its URL `https://vk.ru/video<owner>_<id>` as a link;
  - skip docs, polls and audio.
- **Links:**
  - take `https?://` URLs from the text;
  - expand VK markup: `[club123|name]` becomes `https://vk.ru/club123`, and `[id123|name]` becomes `https://vk.ru/id123`;
  - store `vk.cc` links as they are;
  - add `link` attachments;
  - remove duplicates within a post.
- **Image downloads:** plain HTTP, no cookies, the largest size. A failed download is retried on later runs: each run retries images with no `local_path` that are less than 7 days old.

### Schedule

- **Every hour, around the clock**, with a random delay of up to 5 minutes. The collector is not a LAN web app, so quiet hours don't stop it.
- `avn-updates-web.service` is added to the service lists in `apps/quiet-hours/quiet-hours.sh`, so the page goes off from 01:00 to 08:00 like the other apps.

### Login health

- If the page lands on a login URL, or no `wall.get` data appears, the run records `login_expired` or `no_wall_data` and changes nothing.
- The page then shows a red banner with the fix: from SSH, run `/home/longlom/rasp/apps/avn-updates/login.sh`, then log in over VNC at `192.168.3.42:5900`.

### Web page (`avn-updates.local`)

Each post is a card in a single column that works on a phone:

```
[New ▾]  15 Dec 12:00 · ♥ 340 · 👁 12k · open on VK ↗
Elmwood University — статус разработки Эпизода 6 …  (full text, links clickable)
[img][img][img]
Links: store.steampowered.com/… · patreon.com/…
[Copy text] [Copy links] [Used] [Skip]
```

The header has:
- a search box;
- a status filter (New / Used / Skipped / All);
- "last collected 14:05 ✓", or the red banner for a login problem, a possible gap or a run in progress;
- a **Collect now** button that starts one run. It is refused while a run or the login window holds the lock.

There's no login on the page: it's LAN only, like `budget.local`.

### Retention

Keep posts and images forever. At about 10 posts a day this is roughly 10–20 GB of images a year, against 49 GB free. The page footer shows the disk usage of `data/images`, and cleanup can be added later if needed.

### Testing and deploy

- **Unit tests:**
  - cover link extraction, repost handling, picking the largest image, the stop rule and the upsert rule;
  - run against a fixture copied from the spike (`~/vk-spike/captures2/wall_01.json` and `wall_03.json`);
  - strip `profiles`, `access_key`, `hash`, `track_code` and `web_view_token` from the fixture before committing.
- **Deploy and verify on the Pi over SSH**, done by Sonnet agents:
  1. install;
  2. move the logged-in profile from `~/vk-spike/profile` to `/home/longlom/rasp/apps/avn-updates/data/profile`;
  3. run the collector once and confirm 10 posts and their images;
  4. open `http://avn-updates.local/` from another LAN device;
  5. confirm the timer is scheduled.
- Delete `~/vk-spike` only after the installed collector has completed a successful run.

## How it gets built

This session designs and reviews. Implementation, deploy and checks on the Pi are delegated to Sonnet agents.

## Left to the builder

- Exact parsing code, template styling (plain and readable, like the budget app) and test layout.
- Log format and rotation.
