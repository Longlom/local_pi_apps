# Group by game Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a "Group by game" view to `avn-updates.local`: posts are grouped under the game hashtag slug, groups are sorted A→Z, and Other comes last.

**Architecture:** A new pure module `games.py` derives the game from post text at render time. `app.py` passes grouped posts to the template when `group=1`. No collector or database changes.

**Tech Stack:** Python 3.9 on the Mac and 3.13 on the Pi, FastAPI, Jinja2, unittest.

**Spec:** `docs/superpowers/specs/2026-12-16-group-by-game-design.md`

## Global Constraints

- Game regex. Suffixed form: `#([0-9A-Za-z]+)_(status|art|custom)@beingadik`. Bare form: `#([0-9A-Za-z]+)@beingadik`. The bare form counts only when its slug is a known game.
- The displayed name is the slug exactly as written. Other is labelled `Other` and always comes last. Groups are sorted A→Z by slug. Inside a group, newest first (keep the list order you were given).
- Query param `group=1` turns the view on. When it is off, output is unchanged.
- Keep `from __future__ import annotations`. No 3.10+ runtime syntax.
- Never `git add README.md` (the user has uncommitted edits there). Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Run tests from `apps/avn-updates` with `.venv/bin/python -m unittest -v`.

## Review Focus

1. A post with only a character tag (`#sasha@beingadik`) must land in Other, not in a game called `sasha`. Test: `test_character_tag_is_not_a_game`.
2. A repost takes its game from `copy_history[0].text`. Posts store the reposted text in `posts.text` (`extract.parse_post` does this), so no special case is needed. Test: `test_repost_text_grouped` uses the stored text.
3. With grouping on, the status filter and search must still apply. Test: `test_group_respects_status_filter`.
4. A post with empty text goes to Other. Test: `test_empty_text_other`.
5. A slug in mixed case (`#ElmwoodUniversity_status@beingadik`) is normalised to lowercase, so variants group together. Test: `test_slug_case_insensitive`.

---

### Task 1: games.py and the grouped page

**Files:**
- Create: `apps/avn-updates/games.py`, `apps/avn-updates/tests/test_games.py`
- Modify: `apps/avn-updates/app.py` (index route), `apps/avn-updates/templates/index.html`, `apps/avn-updates/static/style.css`, `apps/avn-updates/tests/test_app.py`

**Interfaces:**
- Produces:

```python
OTHER = "Other"
def known_games(texts: Iterable[str]) -> set[str]          # lowercase slugs seen with _status/_art/_custom
def game_of(text: str, known: set[str]) -> str | None       # suffixed match first, else bare match in known, else None
def group_posts(posts: list[dict], known: set[str]) -> list[tuple[str, list[dict]]]  # [(slug|OTHER, posts)], A→Z, OTHER last, stable order within
```

- `known` for the page comes from **all** stored post texts, so an `_art` post can mark a game for a bare-tag post outside the current filter. Add `db.all_texts(conn) -> list[str]` (`SELECT text FROM posts`).

- [ ] **Step 1: Create the branch.** `git checkout -b group-by-game`. It may already exist; if so, skip.
- [ ] **Step 2: Write the failing tests in `tests/test_games.py`.**
  - `test_suffix_tags_group_together`: `_status`, `_art` and `_custom` texts for `herotherside` all give `herotherside`.
  - `test_bare_tag_needs_known_game`: `game_of("#dreamland@beingadik", {"dreamland"}) == "dreamland"`, and with `set()` it gives None.
  - `test_character_tag_is_not_a_game`: `game_of("#herotherside_custom@beingadik #sasha@beingadik", known) == "herotherside"`, and `game_of("#sasha@beingadik", {"herotherside"}) is None`.
  - `test_meta_tags_other`: `#art@beingadik`, `#vnblog_awards@beingadik` and `#new_games@beingadik` with an empty `known` all give None.
  - `test_empty_text_other`
  - `test_slug_case_insensitive`
  - `test_group_order`:
    - input posts dated newest first, with games b, a, none, a;
    - output keys are `["a", "b", "Other"]`;
    - group `a` keeps its newest-first order.
  - `test_fixture_posts_grouped`:
    - parse every item from both fixtures;
    - every post whose text contains `_status@beingadik` gets a non-None game;
    - `#art@beingadik`-only posts get None.
- [ ] **Step 3: Run and confirm they fail.** `.venv/bin/python -m unittest tests.test_games -v`. Expected: ImportError.
- [ ] **Step 4: Implement `games.py`.**
- [ ] **Step 5: Run and confirm they pass.**
- [ ] **Step 6: Write the failing tests in `tests/test_app.py`.** Seed posts from the fixtures.
  - `test_group_view_headings`: `/?status=all&group=1` contains `id="game-` headings in A→Z order and `Other` after the last game.
  - `test_group_respects_status_filter`: mark one game's only post `used`. `/?group=1` (status new) has no heading for that game.
  - `test_group_off_unchanged`: `/?status=all` has no `id="game-`.
  - `test_group_kept_in_status_forms`: with `group=1`, the status-change forms keep `group=1` on their redirect. Add a hidden `group` field, and have the `back()` redirect keep it.
- [ ] **Step 7: Implement.**
  - `app.index` takes `group: str = ""`, and grouping is on when `group == "1"`. It computes `known = games.known_games(db.all_texts(conn))` and passes `groups` to the template.
  - Template:
    - a `Group by game` checkbox in the filter form (`name="group" value="1"`, checked when on);
    - when on, a line of jump links (`<a href="#game-<slug>">slug (n)</a>`) followed by a `<section id="game-<slug>"><h2>slug — n posts</h2>` per group, reusing the existing card markup. Move the card into a Jinja macro so it isn't duplicated;
    - the Other section id is `game-other`.
  - The `post_status` handler and `back()` carry `group` through.
  - Style: headings are sticky-free and plain; the jump links wrap on a phone.
- [ ] **Step 8: Run the full suite.** All tests pass, with no warnings.
- [ ] **Step 9: Commit.** `git add` only the files listed above, then `git commit -m "avn-updates: group posts by game"`.

### Task 2: Deploy and verify

- [ ] **Step 1: Stage on the Pi.** Copy the committed tree with no sudo: run `git archive group-by-game apps/avn-updates | tar -x` into a scratch folder, then rsync it to `/home/longlom/rasp/apps/avn-updates/` (excluding `.venv/`, `data/` and `config.env`). In the **same message** that reports the rsync, give the user the restart command `ssh -t -i ~/.ssh/id_ed25519_evrika longlom@192.168.3.42 'sudo systemctl restart avn-updates-web'`.
  - Run the rsync only when the user is ready to restart straight away. Otherwise stage into a separate folder, `/home/longlom/avn-stage/`, and have the user's command do `rsync` + `restart` together.
- [ ] **Step 2: After the restart, check from the Mac.** `curl -s -o /dev/null -w '%{http_code}' 'http://avn-updates.local/?status=all&group=1'` returns `200`, and the page has `id="game-` headings and `Other`.
