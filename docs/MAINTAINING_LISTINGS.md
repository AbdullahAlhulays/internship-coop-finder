# Maintaining Fursati listings

This guide describes current source and review boundaries. The root [opportunity data specification](../OPPORTUNITY_DATA_SPEC.md) is a historical snapshot; its old counts and workflow assumptions are not current operating instructions.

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
