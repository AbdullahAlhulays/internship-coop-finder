// Read-only triage. Findings are prompts for source review, never closure or merge decisions.
import { companies } from "../src/data/companies.js";
import overviews from "../src/data/companyOverviews.json" with { type: "json" };
import { getEnglishCompanyName } from "../src/data/companyLogos.js";
import { getCompanyCities } from "../src/utils/cities.js";
import { isFeaturedClosedCompany } from "../src/utils/closedCompanies.js";
import { getCompanyPageEntries, hasPublishableCompanyContent } from "../src/utils/companyRoutes.js";
import { getLocalizedCompanyDescription } from "../src/utils/locale.js";
import { getCompanyStatus } from "../src/utils/status.js";

const usage = "node scripts/audit-inventory.mjs [--json] [--as-of=YYYY-MM-DD]";
const args = process.argv.slice(2);
if (args.includes("--help")) {
  console.log(usage);
  console.log("Checks the current bundled listings at the current time or noon in Riyadh on the given date.");
  console.log("Age uses lastVerifiedAt or addedAt as a fallback. --json includes full slug lists.");
  process.exit(0);
}

// getCompanyStatus interprets deadlines in local time. Fix the audit clock across CI and desktops.
process.env.TZ = "Asia/Riyadh";
const dates = args.filter(arg => arg.startsWith("--as-of="));
const date = dates[0]?.slice("--as-of=".length);
const now = dates.length ? new Date(date + "T12:00:00+03:00") : new Date();
function validDate(value) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && Number.isFinite(Date.parse(value)) &&
    new Date(value).toISOString().slice(0, 10) === value;
}
if (dates.length > 1 || args.some(arg => arg !== "--json" && arg !== dates[0]) ||
    (dates.length && !validDate(date))) {
  console.error(usage);
  process.exit(2);
}

const DAY = 86_400_000;
const slugs = rows => rows.map(row => row.slug).sort();
const tally = values => {
  const counts = new Map();
  for (const key of values) counts.set(key, (counts.get(key) ?? 0) + 1);
  return Object.fromEntries([...counts].sort(([a], [b]) => a.localeCompare(b, "en")));
};

// Keep the original application link intact. Students' applied history uses the exact string.
function sourceKey(link) {
  let url;
  try { url = new URL(link); } catch { return null; }
  if (!["https:", "http:"].includes(url.protocol)) return null;
  if (/(^|\.)linkedin\.com$/i.test(url.hostname)) {
    const match = url.pathname.match(/^\/jobs\/view\/(?:[^/]+-)?(\d+)\/?$/i);
    if (match) return "linkedin:" + match[1];
  }
  for (const key of [...url.searchParams.keys()]) {
    if (/^(utm_.+|fbclid|gclid)$/i.test(key)) url.searchParams.delete(key);
  }
  url.searchParams.sort();
  return url.href;
}

function collisions(rows, getKey) {
  const groups = new Map();
  for (const row of rows) {
    const key = getKey(row);
    if (!key) continue;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  // Return just slugs. Application links may include form parameters.
  return [...groups.values()].filter(group => group.length > 1).map(slugs);
}

function arabicWords(text) {
  return text.normalize("NFKD").replace(/[\p{Mark}ـ]/gu, "")
    .replace(/ة/g, "ه").match(/\p{Script=Arabic}{3,}/gu) ?? [];
}

// Arabic-only names can share the generated "company" base. A reassigned slug may
// silently attach an unrelated overview. No token overlap is a warning, not proof.
function reviewOverview({ company, slug }) {
  if (!/^company(?:-\d+)?$/.test(slug) || !overviews[slug]?.ar) return false;
  const tokens = arabicWords(company.name);
  const body = new Set(arabicWords(overviews[slug].ar));
  return tokens.length > 0 && !tokens.some(token => body.has(token));
}

const rows = getCompanyPageEntries(companies).map(({ company, slug }) => ({
  company, slug,
  status: getCompanyStatus(company, now).key,
  published: hasPublishableCompanyContent(company),
  age: (now - Date.parse(company.lastVerifiedAt || company.addedAt)) / DAY,
  source: sourceKey(company.applicationLink),
}));
const details = rows.filter(r => r.published);
const open = details.filter(r => r.status === "open");
const undated = open.filter(r => !r.company.deadline);
const cityTags = open.filter(r => !/\bmany\b/i.test(r.company.location))
  .flatMap(r => getCompanyCities(r.company));

const summary = {
  clock: now.toISOString(),
  timeZone: process.env.TZ,
  cards: rows.length,
  byStatus: tally(rows.map(r => r.status)),
  details: details.length,
  detailStatus: tally(details.map(r => r.status)),
  closedOutsideDirectory: details.filter(r => r.status === "closed" && !isFeaturedClosedCompany(r.company)).length,
  bothLanguages: details.filter(r => ["en", "ar"].every(locale =>
    getLocalizedCompanyDescription(r.company, locale))).length,
  withArabicName: details.filter(r => /\p{Script=Arabic}/u.test(r.company.name)).length,
  verifiedDatePresent: details.filter(r => r.company.lastVerifiedAt).length,
  numberedSlugs: details.filter(r => /-\d+$/.test(r.slug)).length,
  openWithoutDeadline: undated.length,
  openCityTagsExcludingMany: tally(cityTags),
};
const review = {
  possibleOverviewMismatch: slugs(details.filter(reviewOverview)),
  repeatedApplicationSource: collisions(rows, r => r.source),
  repeatedEmployerLabel: collisions(details, r => getEnglishCompanyName(r.company.name).toLowerCase()),
  nonHttpsApplication: slugs(rows.filter(r => !/^https:\/\//i.test(r.company.applicationLink))),
  missingTranslation: slugs(details.filter(r => ["en", "ar"].some(locale =>
    !getLocalizedCompanyDescription(r.company, locale)))),
  unpinnedGenericSlug: slugs(details.filter(r => /^company(?:-\d+)?$/.test(r.slug) && !r.company.pageSlug)),
  openWithoutDetail: slugs(rows.filter(r => !r.published && r.status === "open")),
  openWithoutLocation: slugs(open.filter(r => !r.company.location?.trim())),
  noDeadlineAgeUnknown: slugs(undated.filter(r => !Number.isFinite(r.age))),
  noDeadlineOver90Days: slugs(undated.filter(r => r.age > 90)),
  noDeadlineOver30Through90Days: slugs(undated.filter(r => r.age > 30 && r.age <= 90)),
  invalidApplicationDates: slugs(rows.filter(({ company: c }) =>
    [c.openingDate, c.deadline].some(d => d !== undefined && !validDate(d)) ||
    (c.openingDate && c.deadline && c.openingDate > c.deadline))),
  deadlineOver180DaysAfterListing: slugs(details.filter(({ company: c }) =>
    Date.parse(c.deadline) - Date.parse(c.addedAt) > 180 * DAY)),
  deadlinePassedWithoutManualFlag: slugs(details.filter(r => r.status === "closed" && !r.company.isClosed)),
};
if (args.includes("--json")) {
  console.log(JSON.stringify({ summary, review }, null, 2));
} else {
  console.log("Riyadh inventory at", summary.clock, "(UTC)");
  console.log(summary.cards, "cards", summary.byStatus, "|", summary.details, "details", summary.detailStatus);
  console.log(summary.openWithoutDeadline, "open details without deadlines |", summary.verifiedDatePresent, "details with verification dates");
  console.log("Review groups and records. Counts overlap. Run with --json for all slugs.");
  for (const [key, items] of Object.entries(review)) {
    if (!items.length) continue;
    const examples = items.slice(0, 3).map(item => Array.isArray(item) ? item.join(" + ") : item);
    console.log(key, items.length, "|", examples.join(", "), items.length > 3 ? "…" : "");
  }
}
