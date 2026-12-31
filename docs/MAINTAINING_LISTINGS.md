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
