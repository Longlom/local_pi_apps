# Game filter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Replace the group-by-game view with a Game dropdown filter on `avn-updates.local`.

**Architecture:** `app.index` fetches posts for status+search with no limit, computes each post's game via `games.game_of`, builds per-game counts for the dropdown, filters by `game`, then applies the 200 cap. No DB/collector change.

**Tech Stack:** Python 3.9 (Mac) / 3.13 (Pi), FastAPI, Jinja2, unittest.

**Spec:** `docs/superpowers/specs/2026-12-16-game-filter-design.md`

## Global Constraints
- Query param `game`: empty/unknown → all; `other` → posts with no game; else a known lowercase slug.
- Dropdown: `All games` first (no count), games A→Z as `slug (n)`, then `Other (n)`; counts under current status + search; zero-count known games still listed.
- Game filter before the 200 cap.
- Remove `group` param, grouped template, jump links, `games.group_posts` and its tests/CSS.
- Keep `from __future__ import annotations`; no 3.10+ runtime syntax.
- Never `git add README.md`. Commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Tests: from `apps/avn-updates`, `.venv/bin/python -m unittest -v`.

## Review Focus
1. A character-only post (`#sasha@beingadik`) is in Other, never a `sasha` option. Test `test_game_options_exclude_character_tags`.
2. Game filter + status filter combine. Test `test_game_filter_respects_status`.
3. A game's old posts survive the 200 cap: seed >200 posts of another game plus 1 old post of `x`; `?status=all&game=x` shows it. Test `test_game_filter_before_cap` (can lower the cap via a module constant if one exists; otherwise seed 201).
4. Status-change POST keeps `game` in the redirect. Test `test_status_form_keeps_game`.
5. Unknown `?game=nope` shows all posts and no error. Test `test_unknown_game_shows_all`.

---

### Task 1: Game dropdown filter

**Files:** Modify `apps/avn-updates/games.py`, `app.py`, `templates/index.html`, `static/style.css`, `tests/test_games.py`, `tests/test_app.py`.

**Interfaces:**
- `games.py`: keep `OTHER`, `known_games`, `game_of`; remove `group_posts`; add `game_counts(posts: list[dict], known: set) -> list[tuple[str, int]]` returning every known game A→Z with its count (0 allowed), then `("other", n)`.
- `app.back(q, view, game="")` adds `game` to the redirect when non-empty; `post_status` takes `game: str = Form("")`.

- [ ] Step 1: Write failing tests: in `test_games.py` replace group_posts tests with `test_game_counts_order_and_zero` (known {"b","a"}, posts a,a,None → `[("a",2),("b",0),("other",1)]`). In `test_app.py` replace group tests with the five Review Focus tests plus `test_dropdown_lists_games` (page has `<select name="game"`, `All games`, options A→Z, `Other`, the selected option has `selected`).
- [ ] Step 2: Run, confirm RED.
- [ ] Step 3: Implement. Template: the select auto-submits like the status select; card macro stays; remove grouped markup.
- [ ] Step 4: Full suite GREEN with `-W error`.
- [ ] Step 5: Commit `avn-updates: game dropdown filter (replaces grouped view)` (stage only the listed files plus the spec and plan docs).

### Task 2: Deploy and verify
- [ ] Stage to `~/avn-stage` on the Pi (rsync `--delete`), run tests there with the live venv; reuse `~/avn-stage/apply.sh` (keep it; exclude it from the delete). User runs `ssh -t ... 'sudo /home/longlom/avn-stage/apply.sh'`.
- [ ] From the Mac: `/?status=all&game=summersgone` 200 with only summersgone cards; dropdown present.
