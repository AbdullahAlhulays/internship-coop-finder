# Fursati | فرصتي

A bilingual internship and CO-OP directory with a browser-based CV workspace and a human-reviewed opportunity pipeline.

[Live site](https://internship-coop-finder.vercel.app/) · [Arabic](https://internship-coop-finder.vercel.app/ar) · [CV workspace](https://internship-coop-finder.vercel.app/build-cv) · [Architecture](docs/ARCHITECTURE.md)

![Fursati application preview](public/fursati-preview.png)

## Product and engineering

- **English and Arabic:** localized routes, RTL layout, stable company slugs and a language switcher that preserves the current page.
- **Opportunity discovery:** searchable listings, application destinations and date-aware availability. Described listings receive detail pages; source-backed company backgrounds stay separate from announcement requirements.
- **CV workspace:** saved resumes, three templates, independent document/interface languages, live preview and PDF export. Resume data stays in the visitor's browser; the workspace does not require a remote database.
- **Reviewed automation:** Python reads Telegram channel posts, extracts structured candidates, checks duplicates and queues review cards. A human approval step controls publication; extraction is not automatic verification of an employer's claims.
- **Search presentation:** generated localized HTML, canonical/hreflang metadata, structured data and a sitemap, with a dedicated verification script.

## Architecture at a glance

React 19 and Vite serve the directory and CV interface. Python handles extraction, review state and publication. GitHub Actions schedules scanning and processes Telegram dispatches. External AI performs structured extraction; translation and verified logo retrieval are separate steps. Failed delivery remains queued for recovery.

The scanner currently has provider-related failures. See [scanner investigation](docs/SCANNER_OPERATIONS.md) for evidence and proposed remediation; a red workflow must not be presented as healthy automation.

## Development and verification

Use Node.js 22.12+ for Vite 7 and Python 3.11 for the automation.

```sh
npm ci --ignore-scripts
npm run dev
npm run build
npm run check:seo
npm run test:cv:model
```

Browser suites additionally require their Playwright browser setup. Run automation tests with a local Python environment and the dependencies in `agent/requirements.txt`; do not run the production scanner or approval commands merely to test documentation.

## Technical documentation

- [System architecture and data boundaries](docs/ARCHITECTURE.md)
- [Listing schema, localization, metadata and maintenance](docs/MAINTAINING_LISTINGS.md)
- [Supabase: the storage switch, keys and security rules](docs/SUPABASE.md)
- [CV implementation](docs/BUILD_CV.md)
- [Performance methodology](docs/PERFORMANCE.md)
- [Scanner incident and recovery considerations](docs/SCANNER_OPERATIONS.md)

## Scope and limitations

Listings can become outdated; applicants should verify details at the linked source. Missing deadlines do not prove an opportunity remains open. Client-side data refresh does not regenerate static SEO pages: new routes require a rebuild. Browser resume storage is device/profile specific and can be lost when browser data is cleared. No hiring outcomes or extraction accuracy metrics are claimed.

The existing repository slug and deployment URLs are retained to protect integrations. Maintained by [Abdullah Alhulays](https://github.com/AbdullahAlhulays).
