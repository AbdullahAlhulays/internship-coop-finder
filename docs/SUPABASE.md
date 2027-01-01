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
| `BACKUP_PASSWORD` (you create it, see [Daily backup](#daily-backup)) | GitHub, the same place. Not in Vercel. Keep a copy in your password manager | **Yes** |
| Project address and `sb_publishable_…` key | In `state/storage.json` | No, they are made to be public |

Copy the secret key from Supabase: Project Settings → API Keys → Secret keys. Never put it in a file, a chat, or a variable that starts with `VITE_` (that would publish it in the website).

The website never uses the secret key. As a safety net, `npm run build` stops, and Vercel publishes nothing, if a `VITE_` variable or any finished file of the site contains it (`scripts/check-secrets.mjs`).

## Switch over

1. Merge the code. Nothing changes yet: the switch still says `github`.
2. Add `SUPABASE_SECRET_KEY` in both places above, and redeploy Vercel once so the bot can see it. Add `BACKUP_PASSWORD` in GitHub, then run Actions → **Database backup** once and check that the run has a file under Artifacts.
3. Wait until every job in the Actions tab has finished.
4. GitHub → Actions → **Storage** → Run workflow on `main`:
   - `dry-run sync to Supabase` does the sync, compares every field of every listing, card, link check, history entry and seen post with the files, and undoes it. Then it tests that the key can save, with one test row in `pending_cards` that it removes again. It must end with `The dry run passed`. Differences under "Supabase now" are normal, since the bot kept working; those under "as the sync would leave it" must be 0.
   - `switch to Supabase` does a final sync, checks that both sides are equal, changes the switch, and then opens Supabase for changes.
5. Vercel rebuilds the site by itself. Test with one Approve in Telegram.

Jobs running during the switch are safe. GitHub refuses their save, and they start again on Supabase.

## Switch back

GitHub → Actions → **Storage** → Run workflow on `main` → `switch back to GitHub`. It stops changes in Supabase, copies everything back to the files (**including pending cards, which are then public again in this repository**), and changes the switch.

If Supabase can't be reached, use `switch back to GitHub (Supabase is down)`. Listings are up to date, because `companies.js` is updated after each change. Pending cards, edits, link checks and seen posts saved since the switch are not included; a post may be sent for review a second time. When Supabase works again, switching to it needs `discard_supabase_changes`, because that replaces its newer data.

A browser tab that was already open keeps its old source until it is reloaded.

## Daily backup

Every day at about 05:07 in Riyadh, **Database backup** copies every table, encrypts the copy with `BACKUP_PASSWORD` (AES-256), opens it again to check it, and stores it for 90 days under the run's Artifacts. The repository is public, so anyone signed in to GitHub can download that file. The password is what protects it:

- Let your password manager create it: 40 random characters. Fewer than 24 are refused.
- Keep it there too. GitHub never shows it again, and nobody can open the backups without it.
- After a change, older backups still need the old password.

Until both keys are set the job only prints a warning, as long as GitHub is the main storage. After the switch, a missing key makes it fail, and GitHub emails you.

**Restore:** open the run of the backup you want and copy the long number at the end of its address (`/actions/runs/<number>`). Wait until all other jobs have finished. Then Actions → **Database backup** → Run workflow on `main` → `restore a backup`, paste the number and type `REPLACE`. It first backs up the current data, so a restore can be undone, then replaces everything or nothing. Anything saved after that backup is gone from Supabase; listings changed since then are still in `companies.js`, and **Storage** → `import hand edits of companies.js` brings them back.

**Open one yourself:** unzip the download, then `gpg --decrypt fursati-backup-….json.gpg > backup.json`. This file contains private cards: don't put it in the repository.

The backups live in the same GitHub account as the code. Download one now and then and keep it somewhere else.

## Changing listings by hand while Supabase is the main storage

Edit the `opportunities` table in Supabase (Table Editor). The site shows it within minutes, and the next bot job updates `companies.js`. To close a listing set `is_closed` to true. Leave `status` as `published`: closed listings are still listed as closed, and page addresses are numbered by the published ones. `application_link` can't be changed.

If you edit `companies.js` instead, nothing is lost, but the site keeps showing Supabase. Jobs print a warning, and **Storage** → `import hand edits of companies.js` copies the edits into Supabase.

## Who can do what

Row Level Security is on for every table. Visitors (the publishable key) can read the public columns of published listings and nothing else, and can't change anything. Pending cards, link checks, publishing history, seen posts and settings are only readable with the secret key. There is no student login.

| Table | Contents |
| --- | --- |
| `opportunities` | Listings, plus `program`, `title`, `fields`, `roles`, `all_majors`, `majors_specified` (see [Program, fields and roles](MAINTAINING_LISTINGS.md#program-fields-and-roles)). `expires_at` is calculated from the deadline |
| `companies` | One row per company name, filled automatically |
| `pending_cards` | Cards waiting for Approve or Reject |
| `link_checks` | The daily check's history and close reasons |
| `published_posts`, `seen_posts` | Which posts were published or already read |
| `bot_settings` | Which side the bot may write to |

Every change to the database is a file in `supabase/migrations/`. Apply a new one to the live project before merging the code that needs it. `supabase/rollback/` undoes STEP 3's changes: the functions and the program rule.

## How saving works

`agent/storage.py run -- <script>` gets the current data, runs the script on the usual files, and saves only what changed. Each changed record carries the version it was based on. If another job saved it first, nothing is saved and the script runs again on the new data. `bot_settings.writer` makes the database refuse changes while GitHub is the main storage, and refuse a sync while Supabase is.

## Tests

```sh
python agent/test_storage.py      # saving, collisions, the dry run, both switch directions (no network)
python agent/test_backup.py       # the encrypted backup (needs gpg)
npm run test:secrets              # the secret key can't reach the website
npm run test:webhook              # the Telegram bot in both modes
npm run test:listings             # the website, including Supabase being down (needs Chrome)
npm run test:filters              # field filters and /tamheer, from Supabase and from the backup (needs Chrome)
```

The security rules need a local database. With Docker running, in an empty folder outside this repository: `npx supabase init`, copy `supabase/migrations` into its `supabase` folder, `npx supabase start`. Then set `SUPABASE_URL`, `SUPABASE_SECRET_KEY` and `PUBLISHABLE_KEY` to the local values it prints and run `python agent/test_supabase_db.py`. It refuses any address that isn't local. The first two tests above also use that database when these variables are set.

To see the site running from Supabase without switching: `VITE_LISTINGS_SOURCE=supabase npm run dev`.
