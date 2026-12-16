# Add post manually — short design

**Why:** the user wants posts the hourly run doesn't have: older beingadik posts (before the first 10) or ones it missed, and their own notes typed in. All of them are then worked on like any other post (status, search, Game dropdown).

## Approaches
- **A. Paste a beingadik post link** → the collector fetches that one post with the logged-in profile on the Pi and saves it like the hourly run does.
- **B. Write a post by hand** → form with text, links, uploaded images.
- The user asked for both. Links from other VK groups are out for now (post numbers repeat across groups; would need a key change).

## Design
- **"Add post" button** at the top opens a panel with two tabs: **Paste link** and **Write**.
- **Source of a post:** new column `posts.source` = `wall` (hourly, default for existing rows) | `link` | `manual`. `db.max_post_id` only looks at `source='wall'`, so a pasted newer link never makes the hourly run skip posts. Schema migration: `ALTER TABLE` on startup if the column is missing.
- **Paste link:**
  - Accept `vk.ru`/`vk.com`/`m.vk.com` URLs containing `wall-192514672_<n>` (also `?w=wall-192514672_<n>`). Anything else → inline error "only Being a DIK post links".
  - Already stored → just say so and jump to it.
  - Otherwise run `collector.py --post <n>` synchronously with a 90 s timeout. It takes the same profile lock; if the hourly run holds it → "collector busy, try again in a minute". Result shown on the page: added / not found or no access / error. Images download as usual.
  - Saved through `extract.parse_post` + `db.upsert_post` with `source='link'`; the post keeps its real VK id, date and "open on VK" link.
- **Write:**
  - Fields: text (required unless an image is given), links (one per line, http/https only), images (file upload, several, jpg/png/webp, ≤ 10 MB each).
  - `post_id` is negative (`min(0, MIN(post_id)) - 1`), `owner_id 0`, `date` = now, `vk_url` empty, `source='manual'`. Images saved under `data/images/` like VK ones; links stored with source `manual`.
  - The card shows a **manual** label and no "open on VK" link. Status, search and Game dropdown (from `#game@beingadik` tags in the text) work as for any post.
- **Out of scope:** editing or deleting posts, other VK groups, comments.
