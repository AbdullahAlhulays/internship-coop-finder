import assert from "node:assert/strict";
import { test } from "node:test";
import { getCompanyPageTitle as title, getCompanyPageDescription as snippet } from "../src/utils/listingMetadata.js";
import { getCompanyPageTitles } from "../src/utils/companyRoutes.js";
import { getPageSchema } from "../src/utils/pageSchema.js";

const data = { name: "Alinma Bank", description: { ar: "برنامج التدريب التعاوني 2027", en: "COOP Training Program 2027" } };
test("localize exact employers, respect supplied names, never change the card record", () => {
  const names = { "Alrajhi Bank": "مصرف الراجحي", "Alinma Bank": "بنك الإنماء", Aramco: "أرامكو", SABIC: "سابك", SDAIA: "سدايا" };
  for (const [name, alias] of Object.entries(names)) {
    const company = Object.freeze({ ...data, name });
    assert.ok(title(company, "ar").includes(alias));
    assert.ok(snippet(company, "ar").includes(alias));
    assert.ok(title(company, "en").includes(name));
  }
  assert.match(title({ ...data, name: "Alinma Bank | الإنماء" }, "ar"), /لدى الإنماء/);
  assert.doesNotMatch(title({ ...data, name: "Aramco Partner" }, "ar"), /أرامكو/);
});

test("avoid treating related experience or Tamheer as a CO-OP opening", () => {
  assert.match(title(data, "ar"), /تدريب تعاوني 2027/);
  assert.match(title({ ...data, description: { en: "Tamheer Marketing Trainee" } }, "ar"), /تمهير/);
  assert.match(title({ ...data, description: { en: "Summer Internship Program" } }), /Summer Internship/);
  for (const en of ["Previous internship, CO-OP or project experience is helpful",
    "The posting does not explicitly identify the role as a CO-OP internship.",
    "Fresh graduate opportunity", "This is not a co-op"]) {
    assert.doesNotMatch(title({ name: "Example", description: { en } }), /CO-OP/);
  }
});

test("avoid stale calls to apply, guessed dates and misleading single deadlines", () => {
  const company = { name: "Example", isClosed: true, description: {
    en: "We have opened registration for the training programme.\nStudents studying accounting qualify.",
    ar: "تفتح الشركة باب التقديم للطلاب والخريجين.\nالبرنامج مخصص لطلاب المحاسبة.",
  } };
  assert.match(snippet(company), /Applications closed.*accounting/);
  assert.doesNotMatch(snippet(company), /opened/);
  assert.match(snippet(company, "ar"), /التقديم مغلق.*المحاسبة/);
  assert.doesNotMatch(snippet(company, "ar"), /تفتح/);
  assert.doesNotMatch(snippet(data), /deadline|open/i);
  const dated = { ...data, addedAt: "2026-12-01", deadline: "2026-12-31" };
  assert.match(snippet(dated, "ar"), /2026-12-31/);
  assert.doesNotMatch(snippet({ ...dated, deadline: "2027-12-31" }), /deadline/i);
  assert.doesNotMatch(snippet({ ...dated, description: {en: "Application deadlines:\nIT and Finance have different deadlines."} }), /2026-12-31/);
});

test("breadcrumbs follow the local back link and never invent a modification date", () => {
  const base = "https://internship-coop-finder.vercel.app";
  const schema = getPageSchema({ canonicalUrl: base + "/ar/companies/alinma-bank", title: title(data, "ar") });
  assert.equal(schema.breadcrumb.itemListElement[0].item, base + "/ar");
  assert.equal("dateModified" in schema, false);
  assert.equal(getPageSchema({ canonicalUrl: base + "/ar" }), null);
});

test("alike listings of one employer get different titles, and the first keeps its own", () => {
  const listing = (addedAt) => ({ name: "Ministry of Tourism | وزارة السياحة", description: { en: "CO-OP" }, ...(addedAt ? { addedAt } : {}) });
  const entries = [listing("2026-11-07"), listing("2026-12-30"), listing("2026-12-31"), listing(), listing(),
    { ...listing("2026-12-30"), description: undefined }]
    .map((company, index) => ({ company, slug: String(index) }));
  for (const locale of ["en", "ar"]) {
    const titles = getCompanyPageTitles(entries, locale);
    assert.equal(titles.get("0"), title(entries[0].company, locale));
    assert.equal(new Set(titles.values()).size, 5);
    assert.ok(!titles.has("5"), "a listing without a page has no title");
    for (const text of titles.values()) assert.match(text, / \| (Fursati|فرصتي)$/);
  }
  assert.equal(getCompanyPageTitles(entries).get("1"), "Ministry of Tourism CO-OP Training – December 2026 | Fursati");
});
