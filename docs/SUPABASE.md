# Supabase

Listings and bot data can live in two places. **One file decides which: [state/storage.json](../state/storage.json)**, `"storage": "github"` or `"storage": "supabase"`. The scheduled jobs, the Telegram bot and the website all follow it. Don't edit it by hand: the **Storage** workflow copies the data first and then changes it.

## What is where

| | `github` | `supabase` |
| --- | --- | --- |
| Pending cards, link checks, seen posts, publishing history | `state/*.json` | Supabase only, never committed |
| Listings the bot reads and changes | `companies.js` | Supabase |
| Listings visitors see | Built into the site | Supabase, or the built-in backup when it can't be reached |
| Company pages, sitemap | Built from `companies.js` | The same: the bot keeps `companies.js` up to date after each change |

CVs are not part of this. They stay in the visitor's browser.

## Keys

| Name | Where | Secret? |
| --- | --- | --- |
| `SUPABASE_SECRET_KEY` (starts with `sb_secret_`) | GitHub: Settings → Secrets and variables → Actions → **Secrets** → New repository secret | **Yes** |
| `SUPABASE_SECRET_KEY` (the same value) | Vercel: Project → Settings → Environment Variables → **Production**, then redeploy | **Yes** |
| Project address and `sb_publishable_…` key | In `state/storage.json` | No, they are made to be public |

Copy the secret key from Supabase: Project Settings → API Keys → Secret keys. Never put it in a file, a chat, or a variable that starts with `VITE_` (that would publish it in the website).

## Switch over

1. Merge the code. Nothing changes yet: the switch still says `github`.
2. Add `SUPABASE_SECRET_KEY` in both places above, and redeploy Vercel once so the bot can see it.
3. Wait until every job in the Actions tab has finished.
4. GitHub → Actions → **Storage** → Run workflow on `main`:
   - `dry-run sync to Supabase` prints before/after counts and changes nothing.
   - `switch to Supabase` does a final sync, checks that both sides are equal, changes the switch, and then opens Supabase for changes.
5. Vercel rebuilds the site by itself. Test with one Approve in Telegram.

Jobs running during the switch are safe. GitHub refuses their save, and they start again on Supabase.

## Switch back

GitHub → Actions → **Storage** → Run workflow on `main` → `switch back to GitHub`. It stops changes in Supabase, copies everything back to the files (**including pending cards, which are then public again in this repository**), and changes the switch.

If Supabase can't be reached, use `switch back to GitHub (Supabase is down)`. Listings are up to date, because `companies.js` is updated after each change. Pending cards, edits, link checks and seen posts saved since the switch are not included; a post may be sent for review a second time. When Supabase works again, switching to it needs `discard_supabase_changes`, because that replaces its newer data.

A browser tab that was already open keeps its old source until it is reloaded.

## Changing listings by hand while Supabase is the main storage

Edit the `opportunities` table in Supabase (Table Editor). The site shows it within minutes, and the next bot job updates `companies.js`. To close a listing set `is_closed` to true. Leave `status` as `published`: closed listings are still listed as closed, and page addresses are numbered by the published ones. `application_link` can't be changed.

If you edit `companies.js` instead, nothing is lost, but the site keeps showing Supabase. Jobs print a warning, and **Storage** → `import hand edits of companies.js` copies the edits into Supabase.

## Who can do what

Row Level Security is on for every table. Visitors (the publishable key) can read the public columns of published listings and nothing else, and can't change anything. Pending cards, link checks, publishing history, seen posts and settings are only readable with the secret key. There is no student login.

| Table | Contents |
| --- | --- |
| `opportunities` | Listings, plus `program`, `title`, `fields`, `roles`, `all_majors`, `majors_specified` for STEP 3. `expires_at` is calculated from the deadline |
| `companies` | One row per company name, filled automatically |
| `pending_cards` | Cards waiting for Approve or Reject |
| `link_checks` | The daily check's history and close reasons |
| `published_posts`, `seen_posts` | Which posts were published or already read |
| `bot_settings` | Which side the bot may write to |

Every change to the database is a file in `supabase/migrations/`.

## How saving works

`agent/storage.py run -- <script>` gets the current data, runs the script on the usual files, and saves only what changed. Each changed record carries the version it was based on. If another job saved it first, nothing is saved and the script runs again on the new data. `bot_settings.writer` makes the database refuse changes while GitHub is the main storage, and refuse a sync while Supabase is.

## Tests

```sh
python agent/test_storage.py      # saving, collisions, both switch directions (no network)
npm run test:webhook              # the Telegram bot in both modes
npm run test:listings             # the website, including Supabase being down (needs Chrome)
```

The security rules need a local database. With Docker running, in an empty folder outside this repository: `npx supabase init`, copy `supabase/migrations` into its `supabase` folder, `npx supabase start`. Then set `SUPABASE_URL`, `SUPABASE_SECRET_KEY` and `PUBLISHABLE_KEY` to the local values it prints and run `python agent/test_supabase_db.py`. It refuses any address that isn't local. The first two tests above also use that database when these variables are set.

To see the site running from Supabase without switching: `VITE_LISTINGS_SOURCE=supabase npm run dev`.
