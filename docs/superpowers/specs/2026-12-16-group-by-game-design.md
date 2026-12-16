# AVN updates: group posts by game (short design)

Date: 2026-12-16. Status: draft for approval. Builds on `2026-12-16-vk-collector-design.md`.

## Intent

After a big update, the user wants to go through posts game by game instead of in one long timeline. Ranking games by popularity comes later and is out of scope here.

## Behaviour

- **Game of a post:**
  - Look at the post's text (for a repost, the reposted text) for a hashtag matching `#<slug>_(status|art|custom)@beingadik` and take its `<slug>`. The first match wins.
  - If none matches, look for a bare `#<slug>@beingadik` whose slug is a known game. A known game is any slug seen with one of those endings in any stored post.
  - If still none, the post goes to **Other**.
  - Character tags (`#sasha@beingadik`) and meta tags (`#art`, `#vnblog_awards`, `#new_games`) never count as games.
- **Name shown:** the slug as written in the hashtag, for example `elmwooduniversity`. This is the user's choice. Other is shown as `Other`.
- **Page:** a **Group by game** checkbox in the header filter form, sent as `group=1`.
  - It combines with the status filter and the search.
  - When it is on, posts are shown under one heading per game: `elmwooduniversity — 3 posts`.
  - Groups are sorted **A→Z by slug**, with **Other** last. Inside a group, newest first.
  - The existing 200-post cap applies before grouping.
  - When it is off, the page behaves exactly as it does today.
- Group headings are links (`#game-<slug>`). The page starts with a compact list of these links, so the user can jump to a game on a phone.

## Approaches

1. **Work out the game when the page is shown (chosen).** A pure function runs over the posts being displayed. There is no schema change, and the posts already collected group straight away. Cost: a regex pass over at most 200 posts per page load, which is negligible.
2. **Store a `game` column when the collector saves a post.** It would allow sorting and filtering in SQL, but it needs a migration and a backfill, and changes to the grouping rule would mean recomputing. That isn't worth it before the popularity feature exists.

## Non-goals

- Popularity ranking (likes, views or post count). Readable game titles (for example "Milfheim: The Twisted" from `_status` lines). Filtering to a single game. Any change to the collector or the database.

## Anti-goals

- Character or meta tags showing up as games.
- Grouping changing what the existing filters show.

## Builder notes

- New module `games.py`: `game_of(text: str, known: set[str]) -> str | None`, `known_games(texts) -> set[str]`, `group_posts(posts) -> list[tuple[str, list[dict]]]`, with Other last. Unit tests use the real tag shapes from the fixtures. Cases to cover:
  - a `_status`, an `_art` and a `_custom` post of one game group together;
  - a post with a character tag;
  - an `#art`-only post;
  - an empty post;
  - a repost.
- `app.py` reads `group`, and the template renders grouped or flat. Add `test_app` cases for `group=1` with and without a status filter.
- Deploy: rsync and the web restart together, in one step (the user runs the sudo restart). Then check the page from the Mac.
