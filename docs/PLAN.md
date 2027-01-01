# Fursati plan

Work goes one step at a time. Each step starts with a short plan and waits for
the owner's OK before any code is written.

## STEP 1 - Remove dead opportunities

- Daily check of open listings, with a dry-run mode.
- Close when the deadline passes. The site already shows these as closed, so
  they all close at once, don't count in the daily limit, and appear as one
  line in the summary without Undo buttons.
- Close on 404/410, a redirect to a general careers page, or closed text
  ("no longer available", "انتهى التقديم", "التقديم مغلق"), after 2 checks on
  different days.
- For forms, also close when the form says it is no longer accepting responses
  (English or Arabic), after the same 2 checks. Detect a closed Google Form
  even when the open form needs sign-in. If a Microsoft Form's state can't be
  read reliably, it is unknown.
- 403, 429, timeout or login page = unknown, not closed.
- Retry connection failures 3 times with a pause, and space out requests to the
  same site. If more than 20% of links, or most links on one site, fail to
  connect, don't count those failures and warn the owner.
- Don't fetch LinkedIn pages.
- LinkedIn or unknown links with no deadline: close 30 days after addedAt. If
  addedAt is missing, count from the first check. This includes forms that need
  sign-in.
- Max 15 closes a day (not counting deadlines), oldest first. Hide, never
  delete. Save the reason.
- Send the owner a Telegram summary with an Undo button for each of these
  closes. Telegram allows 64 bytes of button data, so Undo uses a short ID.

- The daily run is a dry run until the repository variable CHECKER_MODE is set
  to live. A dry run changes no listings and records no failed checks.
- New links: remove stray Arabic letters or punctuation from the end, but only
  if the cleaned link works. Published links are never changed.

## STEP 2 - Supabase (free plan)

- Tables: opportunities, companies, link_checks, plus bot state. Include
  program, title, fields, roles, all_majors, majors_specified, status,
  expires_at, source.
- Row Level Security: public reads published listings only. No student login.
- Migration with dry run and before/after counts. Keep companies.js as backup
  until the owner confirms. Keep SEO pages. CVs stay in the browser.
- One switch, state/storage.json, changed only by the Storage workflow, which
  also switches back. Everything else is in SUPABASE.md.
- Daily encrypted backup, with a way to restore it.

## STEP 3 - Filters and Tamheer

**Done.** Merged on January 1, 2027.

- Fields: tech, engineering, finance, business, hr, marketing, sales,
  supply_chain, law, health, design, science_other. Arabic + English.
- Groq picks only from this list and code rejects anything else. Copy roles
  from the ad, never invent them.
- No roles or majors in the post: read the application page or the form's
  questions, only to find them. This must never block publishing. Still none:
  "Not specified / غير محدد". Never guess from the company.
- One "Field / المجال" button next to the search box opens a list of
  checkboxes, on phones a panel from the bottom. Each field shows its number of
  open listings, highest first; fields with 0 are hidden and "Not specified" is
  last. The chosen fields show as tags with ✕ and "Clear all", and stay chosen
  when the student opens a listing and comes back.
- Under a field show exact matches, then "All majors", then "Not specified" in
  its own group.
- Separate /tamheer page and navbar link in both languages, with the same
  button once 5 or more listings are open there. A listing that offers both
  Tamheer and CO-OP is on both pages.

## STEP 4 - Logos and duplicates

- One logo per company, reused through Arabic/English aliases.
- Order: saved logo, current finder, Brandfetch (hotlink only), initials. The
  owner can also send a logo to the bot.
- Skip the same link without tracking parameters, or the same LinkedIn job ID.
  Never skip only because the company is already listed.

## STEP 5 - Link safety

Skip opportunities whose only way to apply is an email address. If there is
also a link, keep it and use the link.

### Trusted forms

- Google Forms and Microsoft Forms are trusted when they come from the 3
  Telegram channels, or are linked from a company career page the owner
  approved: publish them without checking the form's questions and without link
  scanning. (STEP 3 may read questions, only to find roles or majors.)
- Forms from any other source: send to the owner with Approve / Reject.
- They still go through the normal duplicate, Saudi location, program type and
  deadline rules.
- Short links (forms.gle, bit.ly) count as a form only if they really lead to
  Google Forms or Microsoft Forms.
- Form cards show a small note: "Applies through an online form. Check with the
  company before sharing your ID." + Arabic.
- Undo in Telegram hides the listing and stops the same form from being
  published again.

### All other links

- Follow redirects (max 5), block private IPs, judge the final URL.
- Any page asking for passwords, OTP, Absher/Nafath codes, card details, IBAN
  or fees = reject.
- Company links must match the company's official domain or a known hiring
  system naming that company. Otherwise hold for the owner's approval; drop
  after 7 days.
- Scan with Google Web Risk or Safe Browsing, then VirusTotal (4/min,
  500/day). A Google match or 2+ VirusTotal flags = reject. If a scanner is
  down, retry later.

Never submit a form.

## STEP 6 - New sources

- LinkedIn job alert emails from a dedicated Gmail inbox, read once every 24
  hours over IMAP. Verify the sender. Save links as
  https://www.linkedin.com/jobs/view/{jobId}/
- JSearch: max 6 requests a day, to find jobs and fill missing descriptions.
  If nothing matches: "See details on LinkedIn".
- Daily check of company career pages from a list the owner approves once. Use
  public job feeds when available and respect robots.txt.
- Automatic Tamheer search on companies' own hiring pages. In the search done by
  hand for STEP 3, this found the open listings; sites that collect
  opportunities mostly did not.
  - Search the public job boards of hiring systems (Workable, SmartRecruiters)
    for "Tamheer" and "تمهير" in Saudi Arabia, and read the career pages that
    use Teamtailor or the company's own system, from the approved list.
  - Save the company's original link, never the link of another site.
  - Keep a job only if its page says Tamheer and it is open now. Hold it for
    the owner when the page also asks for a current CO-OP student, doesn't name
    the employer, or is older than 6 months.
  - Write the description from the original page, in our own words.
  - Respect robots.txt and terms. No login, no paid content, no getting around
    blocks. Start from agent/add_listings.py, which already checks these pages.
- Keep the 3 Telegram channels. Saudi internship, COOP, summer training and
  Tamheer only.

## STEP 7 - Autopilot

- AUTO_PUBLISH=off/shadow/on. Start with shadow for a week while the owner
  keeps approving manually.
- When on: publish what passes, then send the owner each one with an Undo
  button.
- Max 25 publishes a day. Daily summary of published, closed, held, skipped
  and errors. Alert the owner if a source finds nothing for 3 days.

## Not in the plan

Companies directory page, "Notify me", submission forms.

## Rules

- Never change applicationLink on a published listing; students' "applied"
  marks depend on it.
- The repo is public: secrets only in GitHub secrets and Vercel env.
- Free plans only.
- New branch for each step. Don't push, merge, run production workflows or
  send real Telegram messages without asking the owner.
- Add tests like agent/test_*.py and run them all.
