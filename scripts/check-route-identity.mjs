// Offline regression check. A slug can survive while its employer or intake changes.
// Keep the reviewed snapshot in Git. Additions are safe, removals and reuse need review.
import { readFile } from "node:fs/promises";
import { companies } from "../src/data/companies.js";
import { getPublishableCompanyPageEntries } from "../src/utils/companyRoutes.js";

const entries = getPublishableCompanyPageEntries(companies);
const current = new Map(entries.map(({ slug, company }) =>
  [slug, { name: company.name, addedAt: company.addedAt || null }]));
if (process.argv.includes("--snapshot")) {
  console.log("[\n" + [...current.keys()].sort().map(slug =>
    "  " + JSON.stringify({ slug, ...current.get(slug) })).join(",\n") + "\n]");
} else {
  const previous = JSON.parse(await readFile(new URL("./reviewed-routes.json", import.meta.url), "utf8"));
  const issues = [];
  const seen = new Set();
  for (const { slug, name, addedAt } of previous) {
    if (seen.has(slug)) throw new Error("Duplicate reviewed route " + slug);
    seen.add(slug);
    const now = current.get(slug);
    if (!now) issues.push({ slug, reason: "Removed in both languages", name });
    else if (name !== now.name || addedAt !== now.addedAt) {
      issues.push({ slug, reason: "Employer or intake changed", previous: { name, addedAt }, now });
    }
  }
  const additions = [...current.keys()].filter(slug => !seen.has(slug));
  console.log("Reviewed", previous.length, "listing identities. Additions:", additions.length);
  if (additions.length) console.log("New listing slugs", additions);
  if (issues.length) {
    console.error("Review affected URLs and their sourced overviews before release.", issues);
    process.exitCode = 1;
  }
}
