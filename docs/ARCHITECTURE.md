# Architecture

## Directory and CV interface

React renders English routes at / and Arabic routes under /ar. Tamheer listings have their own list at /tamheer and /ar/tamheer; company page addresses are the same for both. Listing data starts in src/data/companies.js. When state/storage.json says supabase, the client loads listings from Supabase and keeps the bundled file as its backup (see SUPABASE.md); otherwise an optional VITE_COMPANIES_DATA_URL refreshes the client with the same fallback. Build scripts generate company pages, localized metadata and sitemap entries. Changing remote JSON alone cannot create new static pages.

The CV workspace under src/cv separates resume editing, templates and PDF rendering. Its storage belongs to the browser profile. Interface language and document language are independent. See BUILD_CV.md for component boundaries and test commands.

## Opportunity workflow

Public channel posts → structured extraction → validation and duplicate checks → sorting into program, fields and roles → durable pending state → Telegram human review → approved listing publication.

The scanner commits pending/seen state before sending review cards. Delivery receipts are persisted separately; failed deliveries remain queued. Every job saves through agent/storage.py, which writes to GitHub or Supabase and runs the job again on fresh data when another one saved first. Only approved candidates reach listing publication. External model output and external links are untrusted input, not evidence of accuracy.

A separate daily check hides published listings that are over and reports them to Telegram with an Undo button. It writes only the listing data and its own state file, saves before it announces, and retries on push collisions without reopening the links. See MAINTAINING_LISTINGS.md for the rules.

## Data and service boundaries

Provider keys and bot credentials belong in server/workflow secrets, never client VITE_ variables. Workflow state is operational data and should not be reproduced in portfolio screenshots. CV browser storage and automation state are separate systems. Extraction, translation and logo retrieval use different external services and failure paths.

## Integration constraints

Preserve the repository slug until GitHub dispatch clients, webhook settings, hosting linkage and external URLs are inventoried. Preserve stable company slugs, localized paths and canonical URLs. No deployment or webhook settings were changed during this documentation update.
