# Bilingual search checks

The directory and details ship as static files and then render with React. Keep the HTML generator, navigation hook and route helpers in agreement. These commands need the project's existing dependencies. No Search Console login or write access is needed.

## Local release checks

1. Run `npm run build` from the repository root. The prebuild updates `public/sitemap.xml`. Include the regenerated file when shipping changed listings. Keep dates tied to actual changes to content, links or markup.
2. Run `npm run check:seo`. This checks the generated HTML, locale pairs, schemas, titles and snippets, the inventory of reviewed URLs and fixtures. Resolve duplicate titles with genuine program differences. Never add a made-up date, city or numeric keyword to force uniqueness.
3. Run `npm run audit:inventory`. Use `node scripts/audit-inventory.mjs --as-of=YYYY-MM-DD --json` to review all flagged rows at noon in Riyadh. The script never edits data. Check unknown deadlines and review sources before treating a record as open or assigning a new type. Slug, employer, application ID and intake must agree before reusing an overview.
4. With Vite running locally, run `npm run test:navigation`. Override `NAV_TEST_URL` when the dev server uses a different port. This checks head tags on detail, back and private CV navigation, along with the existing UX checks.
5. With network access, run `npm run check:routes` before release. It compares only the proposed and live public sitemap inventories and reads robots.txt. Investigate removals, including both languages. A nonzero result requires review, not automatic redirection.

## Maintain URL identity

`scripts/reviewed-routes.json` records public slugs, employer labels and listing timestamps at the last review. A timestamp is an intake clue, not an official job publication date. A name edit or timestamp correction can create a false alarm. Additions are reported. Removing or reassigning a reviewed URL fails the offline check. Same-name replacements with the same timestamp need manual inspection. The snapshot is never served to the browser.

After reviewing the diff against publisher records and previously indexed URLs, generate a candidate with `node scripts/check-route-identity.mjs --snapshot`. Save the output as UTF-8 JSON only after reviewing the proposed changes. Keep the previous snapshot in Git history. Use a stable explicit pageSlug when a record could drift. Never reassign a retired slug to a different employer. Do not mass redirect retired pages to a homepage.

## After the normal deployment

Use `npm run check:production` for both homes and a small bilingual sample. Use `npm run check:production -- --all --compare-build` for a release audit against the exact deployed build. This reads one public URL at a time, checks response codes, index directives, canonical, languages and metadata, and stops on rate limiting or a busy host. A mismatch may mean newer editorial changes shipped during verification. Never run it against an untrusted origin. The monitor uses the configured public origin only.

Keep uploads and analytics exports outside this repository. Review coverage, indexing lag, high-click retired URLs and mobile Saudi searches after release. Record URL inspection results without submitting indexing requests. Never infer job eligibility from Fursati's addedAt field or create JobPosting data from an employer name alone.
