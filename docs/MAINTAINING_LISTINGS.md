# Maintaining Fursati listings

This guide describes current source and review boundaries. The root [opportunity data specification](../OPPORTUNITY_DATA_SPEC.md) is a historical snapshot; its old counts and workflow assumptions are not current operating instructions.

These steps are for editing the files while `state/storage.json` says `github`. When it says `supabase`, edit listings in Supabase instead; see [SUPABASE.md](SUPABASE.md).

## Data and ownership boundaries

| Source | Role |
| --- | --- |
| `src/data/companies.js` | Bundled opportunity records and application destinations |
| `src/data/companyDescriptions.js` | Maintained announcement text used by the data module |
| `src/data/companyOverviews.json` | Separately sourced English/Arabic company backgrounds, keyed by page slug |
| `src/utils/companyRoutes.js` | Slug generation, explicit `pageSlug` overrides and detail-page eligibility |
| `src/utils/locale.js` | Localized descriptions, locations and route handling |
| `src/services/companiesApi.js` | Optional remote JSON loading, validation and change comparison |
| `agent/` and `state/` | Extraction, deduplication, human review and delivery/publication receipts |

Company background is separate from an announcement's requirements. Adding an overview does not make an empty opportunity detail page eligible. Do not infer application conditions or hiring outcomes from general company information.

## Editing a listing

1. Verify the employer/source announcement and application destination. Extraction produces candidates; it does not establish factual accuracy.
2. Preserve the existing `applicationLink` identity and page slug when updating a record. Duplicate names can receive numbered slugs; review route effects before renaming/reordering records or changing `pageSlug`.
3. Follow current validators for dates and optional fields. An omitted `deadline` differs from `null`; a missing deadline does not establish that applications remain open. Check `openingDate`, `deadlineTime` and `isClosed` against the source.
4. Use an `{ en, ar }` description object for bilingual announcement text. A plain string is treated as the default locale only. Inspect both generated locales instead of assuming fallback provides complete translated content.
5. When adding an optional company overview, keep it factual, provide both languages and a real `sourceUrl`. Use primary employer/institution sources; do not invent background to satisfy a checker.
6. Review the diff and run the checks below before publishing. Live scanner and approval operations are separate credentialed actions.

The remote loader accepts an array or `{ "companies": [...] }`, requires string `name` and `applicationLink` fields and validates supported optional fields. Consult the actual validator and publication code for the complete contract.

## Program, fields and roles

A listing carries these keys only when they differ from the default:

| Key | Meaning |
| --- | --- |
| `program: "tamheer"` | Shown on `/tamheer` and not on the main page |
| `program: "both"` | The ad offers Tamheer and student training (CO-OP, internship). Shown on both pages |
| `fields: ["tech", "law"]` | Keys from `src/data/fields.json`, in that order. Nothing else is accepted |
| `roles: ["Data Analyst"]` | Copied from the ad, never invented |
| `allMajors: true` | The ad says it is open to every major. An ad that lists majors and accepts all others has both keys |

When an ad names no major, a clear role decides the field (a Government Relations intern is `business`). No `fields` and no `allMajors` means "Not specified": neither a major nor a clear role. Never guess a field from the company. The site offers a field as a filter only while it has open listings.

**New posts** are sorted by `agent/sort_listing.py`. Groq has to quote the words it relied on, and the code drops any field whose words aren't in the ad. It adds a field only when those quoted words or the roles clearly name one of its majors. When the ad names no major or role, the application page or the form's questions are read. LinkedIn is never opened. If sorting fails, the card still arrives as "Not specified". The Telegram review card has Edit buttons for the program, fields and roles.

**Older listings** are sorted once with `agent/sort_listings.py`:

1. `python agent/sort_listings.py sort` needs `GROQ_API_KEY`. It changes nothing on the site, saves after every call, and continues where it stopped. Run it again after a daily limit, or to retry pages that didn't open.
2. `python agent/sort_listings.py report` counts the results and writes `tmp/step3-review.csv`. Correct mistakes in `supabase/loads/step3_sorting.json`.
3. After the review, commit that file and run GitHub → Actions → **Storage** → `load the sorted listings (STEP 3)`. It fills in only listings that aren't sorted yet, so it never undoes a later edit.

**Pages that didn't open** (some networks block Google Forms) are read by GitHub instead, after step 3:

1. Actions → **Retry application pages** → `find and show me`. It has no access to the database and saves nothing. The results are a table on the run's page.
2. If they are right, run it again with `save the results I checked` and the long number from that run's address (`/actions/runs/<number>`). It stores exactly those results, and only for listings that still have no field.

**Tamheer listings found by hand** are in `supabase/loads/tamheer_listings.json`, with descriptions in our own words from each company's own page. `python agent/add_listings.py` opens every link and says what would happen, without saving. To add them, run Actions → **Storage** → `add the Tamheer listings (after the sorted ones)`. It refuses to run before the sorted listings are loaded, opens each link again, and skips listings that closed, can't be confirmed, or are already on the site. They have no deadline, so the daily check watches them like any other listing.

`SORT_MODEL` chooses the Groq model. It differs from the scanner's model so that sorting doesn't use up the scanner's daily limit.

## Automatic closing

`agent/check_listings.py` runs daily (`check-listings.yml`) and hides listings that are over by adding `isClosed: true`. It never deletes a listing or changes its `applicationLink`.

| Closed because | When | Daily limit and Undo |
| --- | --- | --- |
| Deadline passed | Immediately, Riyadh time | No limit, no Undo button |
| Dead link: 404/410, redirect to a general careers page, closed text, closed form | Second dead check on a different day | Max 15 a day, with Undo |
| No deadline, and the link is on LinkedIn or can't be checked | 30 days after `addedAt`, or after the first check when it is missing. Links that can't be checked also need two different days | Max 15 a day, with Undo |

Blocked, rate-limited, timed-out and sign-in pages are "can't be checked", never "dead". LinkedIn pages are never opened. History and close reasons are in `state/link_checks.json`, or the `link_checks` table in Supabase.

Undo in Telegram (`undo-close.yml`) reopens a listing and stops automatic closing for 30 days, except when its deadline passes. Reopening by hand in `companies.js` does the same. Approving a newer post for a listing the check closed also reopens it. Listings closed by hand stay closed.

Connection failures are retried 3 times. When more than 20% of links, or more than half of the links on one site (with at least 3 links there), cannot be reached, those failures are ignored for the day and reported as a warning.

The daily run is a dry run until the GitHub repository variable `CHECKER_MODE` is `live`. A dry run prints its plan in the workflow log; it changes no listing, records no failed checks and sends nothing. Preview locally with `python agent/check_listings.py --dry-run`.

## Routes and search metadata

Detail-page eligibility requires a nonempty localized announcement description. The build generates localized HTML, canonical/hreflang metadata and the sitemap. Client-side remote-data refresh does not rebuild static routes; route changes need a deliberate rebuild through the existing deployment workflow.

```sh
npm ci --ignore-scripts
npm run build
npm run check:seo
npm run test:cv:model
```

The December 6 listing refresh aligned `check:seo` with the app's optional company-background section. It checks every opportunity page's announcement content and metadata, and validates the source and rendered background whenever an overview exists. A missing optional overview does not prevent a verified opportunity description from being published.

## Automation and operational safety

Human review controls publication. Pending candidates, delivery status and receipts must remain durable when extraction or Telegram delivery fails. Do not mark failed posts seen to suppress errors, run live approvals for documentation testing or add credentials to tracked files.

The [scanner investigation](SCANNER_OPERATIONS.md) records provider failures and offline checks. Controlled live remediation requires reviewing provider limits and retry classification; this guide does not authorize additional API spending or messages.

See [architecture](ARCHITECTURE.md), [CV implementation](BUILD_CV.md) and [performance methodology](PERFORMANCE.md) for other system boundaries.
