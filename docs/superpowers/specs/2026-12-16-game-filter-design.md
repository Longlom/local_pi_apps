# Game filter — short design (replaces group-by-game view)

**Why:** after a big update the user wants to pick one game and read only its posts, the same way they pick New/Used/Skipped. The grouped view (`group=1`) didn't fit that and is removed.

**Approved by the user 2026-12-16.**

## What
- A **Game** `<select name="game">` in the filter form, next to the status select. It auto-submits on change, like the status select does.
  - First option is `All games` (value empty, default). This is today's flat list.
  - Then one option per known game, A→Z by slug, then `Other` (value `other`).
  - Each label shows the count of posts for that game under the current status + search, e.g. `summersgone (3)`. `All games` shows no count. Games with 0 posts are still listed.
  - The selected option stays selected after submit.
- `?game=<slug>` shows only posts whose `games.game_of(text, known)` equals the slug. `?game=other` shows posts where it is None. An unknown or empty value means All games.
- It combines with status and search. Status-change forms carry `game` through the redirect (as they did with `group`).
- The game filter applies **before** the 200-post cap (my call), so older posts of the chosen game aren't cut off.
- Game of a post and `known` games: unchanged from `games.py` (suffix `_status|_art|_custom` tags mark a game; bare tag counts only when known; lowercase slug).

## Removed
- The `group=1` checkbox, the grouped sections and jump links, `group_posts`, and their tests/CSS. Old `?group=1` links just show the normal list.

## Non-goals
- Popularity ranking, readable game titles, multi-select, collector or DB changes.
