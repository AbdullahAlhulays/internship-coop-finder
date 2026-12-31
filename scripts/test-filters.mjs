// The field filters and the Tamheer page in a real browser, once with the
// listings from a fake Supabase and once from the backup in companies.js
// while Supabase is down. Both must behave the same.
// Run: npm run test:filters
import assert from "node:assert/strict";
import { realpathSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { after, before } from "node:test";
import { chromium } from "@playwright/test";
import { build, preview } from "vite";
import { companies } from "../src/data/companies.js";
import { getCompanyPageEntries, hasPublishableCompanyContent } from "../src/utils/companyRoutes.js";
import { isFeaturedClosedCompany } from "../src/utils/closedCompanies.js";
import { getCompanyStatus } from "../src/utils/status.js";

const DB = "https://listings.test";
const outDir = await mkdtemp(join(tmpdir(), "filters-"));
const root = realpathSync.native(process.cwd());

// Real listings with known fields, so the test doesn't depend on today's data.
const entries = getCompanyPageEntries(companies);
const open = entries.filter(({ company }) => getCompanyStatus(company, new Date()).key === "open" && hasPublishableCompanyContent(company));
const [tech, both, finance, every, hr, tamheer, mixed, ...others] = open;
const moreTamheer = others.slice(1, 5); // enough for the Field button on /tamheer
// A closed listing in a field that no open listing has.
const closed = entries.find(({ company }) => company.isClosed && isFeaturedClosedCompany(company));
const sorting = new Map([
  [tech, { fields: ["tech"], roles: ["Data Analyst"] }],
  [both, { fields: ["tech", "finance"], allMajors: true }],
  [finance, { fields: ["finance"] }],
  [every, { allMajors: true }],
  [hr, { fields: ["hr"] }],
  [tamheer, { fields: ["tech"], program: "tamheer" }],
  [mixed, { fields: ["law"], program: "both" }],
  ...moreTamheer.map((entry) => [entry, { fields: ["sales"], program: "tamheer" }]),
  [closed, { fields: ["health", "tech"] }],
].map(([{ company }, value]) => [company.applicationLink, value]));
const strip = ({ program, fields, roles, allMajors, ...company }) => company;
const sorted = companies.map((company) => ({ ...strip(company), ...sorting.get(company.applicationLink) }));

const useSorting = {
  name: "test-sorting",
  transform(code, id) {
    if (!id.replaceAll("\\", "/").endsWith("/src/data/companies.js")) return null;
    const start = "export const companies = companyRecords.map(";
    assert.ok(code.includes(start));
    return code.replace(start, `const SORTING = new Map(${JSON.stringify([...sorting])});
      export const companies = companyRecords.map(({ program, fields, roles, allMajors, ...company }) => ({ ...company, ...SORTING.get(company.applicationLink) })).map(`);
  },
};
const row = (company, index) => ({
  name: company.name, logo: company.logo ?? null, location: company.location ?? null, applicationLink: company.applicationLink,
  isClosed: Boolean(company.isClosed), openingDate: company.openingDate ?? null, deadline: company.deadline ?? null,
  deadlineTime: company.deadlineTime ?? null, bio: null, description: company.description ?? null,
  requiresLetter: company.requiresLetter ?? null, pageSlug: company.pageSlug ?? null, addedAt: company.addedAt ?? null,
  contentUpdatedAt: null, lastVerifiedAt: null, updated_at: `2026-12-31T00:00:00.${String(index).padStart(6, "0")}+00:00`,
  program: company.program ?? "internship_coop", fields: company.fields ?? [], roles: company.roles ?? [], allMajors: company.allMajors ?? false,
});

let server, browser, base;
before(async () => {
  Object.assign(process.env, {
    VITE_LISTINGS_SOURCE: "supabase", VITE_SUPABASE_URL: DB, VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_test",
  });
  await build({ root, configLoader: "runner", logLevel: "error", plugins: [useSorting], build: { outDir, emptyOutDir: true } });
  server = await preview({ root, configLoader: "runner", logLevel: "error", build: { outDir }, preview: { port: 0, host: "127.0.0.1" } });
  base = server.resolvedUrls.local[0].replace(/\/$/, "");
  browser = await chromium.launch({ channel: "chrome", headless: true });
});
after(async () => {
  await browser?.close();
  await server?.close();
  await rm(outDir, { recursive: true, force: true });
});

async function visit(source, path, options = {}, listings = sorted) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, ...options });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route((url) => !url.href.startsWith(base), (route) => {
    if (!route.request().url().startsWith(DB) || source === "backup") return route.abort();
    return route.fulfill({ json: listings.map(row), headers: { "access-control-allow-origin": "*" } });
  });
  await page.goto(base + path);
  await page.locator("main").waitFor();
  if (source === "backup") await page.locator(".data-note.error").waitFor({ timeout: 12_000 });
  else await page.waitForTimeout(500);
  return { page, errors, close: () => context.close() };
}
const shot = (page, name) => process.env.SHOTS && page.screenshot({ path: join(process.env.SHOTS, `${name}.png`) });
const button = (page) => page.locator(".field-button");
const option = (page, key) => page.locator(`.field-option input[value="${key}"]`);
const tags = (page) => page.locator(".field-tag");
/** [[field, count], ...] as listed, top to bottom. */
const options = (page) => page.locator(".field-option").evaluateAll((all) => all.map((item) =>
  [item.querySelector("input").value, Number(item.querySelector(".filter-count").textContent)]));
const isOpen = (page) => page.locator("#field-panel").evaluate((panel) => panel.open);
async function choose(page, ...keys) {
  await button(page).click();
  for (const key of keys) await option(page, key).check();
  await page.locator(".field-done").click();
  assert.equal(await isOpen(page), false);
}
/** [[heading, number of cards], ...] as shown on the page. */
const groups = (page) => page.locator("main").evaluate((main) => [...main.querySelectorAll(".field-group-heading")]
  .map((heading) => [heading.firstChild.textContent, heading.nextElementSibling.querySelectorAll(".company-card").length]));
const names = (page) => page.locator(".company-card h2").evaluateAll((all) => all.map((item) => item.title));
const links = (page) => page.locator(".company-card a.card-details-link").evaluateAll((all) => all.map((item) => item.getAttribute("href")));

for (const source of ["Supabase", "backup"]) {
  test(`${source}: the Field list, its counts and the order of the groups`, async () => {
    const { page, errors, close } = await visit(source, "/");
    const total = await page.locator(".company-card").count();
    assert.equal(await button(page).innerText(), "Field");
    await button(page).click();
    const listed = await options(page);
    assert.deepEqual(listed.slice(0, 2), [["tech", 2], ["finance", 2]]);
    assert.deepEqual(listed.slice(2).map(([, n]) => n), [1, 1, total - 6], "highest first");
    assert.equal(listed.at(-1)[0], "none", "Not specified is last");
    assert.ok(!listed.some(([key]) => key === "health"), "a field without open listings is never offered");
    assert.equal(await page.locator(".field-group-heading").count(), 0);

    await option(page, "tech").check();
    assert.ok(await isOpen(page), "the list stays open");
    assert.deepEqual(await groups(page), [["Matches your fields", 2], ["Open to all majors", 1], ["Field not specified", total - 6]]);
    const shown = await names(page);
    assert.deepEqual(new Set(shown.slice(0, 2)), new Set([tech.company.name, both.company.name]));
    assert.equal(shown[2], every.company.name);
    assert.ok(!(await links(page)).includes(`/companies/${hr.slug}`), "an ad for other majors only is hidden");

    await shot(page, `${source}-desktop`);
    await page.locator(".field-panel .field-clear").click();
    assert.equal(await page.locator(".company-card").count(), total);
    await page.keyboard.press("Escape");
    await page.locator(".controls .filter-group .filter").nth(1).click();
    await page.waitForFunction((n) => document.querySelectorAll(".company-card").length !== n, total);
    await button(page).click();
    assert.deepEqual((await options(page)).filter(([key]) => key !== "none"), [["tech", 1]], "counts follow the view");
    await page.keyboard.press("Escape");
    await page.locator(".controls .filter-group .filter").nth(0).click();
    await choose(page, "tech", "hr");
    assert.equal((await groups(page))[0][1], 3, "several fields can be chosen");
    assert.equal(await button(page).innerText(), "Field (2)");
    assert.deepEqual(await tags(page).allInnerTexts(), ["Technology", "Human resources"]);
    await page.locator(".search-bar input").fill("no such company");
    await page.locator(".empty-state").waitFor();
    await page.locator(".search-bar input").fill("");
    await page.getByRole("button", { name: "Remove Technology" }).click();
    assert.equal((await groups(page))[0][1], 1);
    assert.equal(await button(page).evaluate((item) => item === document.activeElement), true);
    await page.locator(".field-tags .field-clear").click();
    assert.equal(await tags(page).count(), 0);

    await choose(page, "none");
    assert.deepEqual(await groups(page), [["Field not specified", total - 6]], "only the ads without a field");
    await page.locator(".field-tags .field-clear").click();
    assert.equal(await page.locator(".company-card").count(), total);
    assert.deepEqual(errors, []);
    await close();
  });

  test(`${source}: Tamheer has its own page, in both languages`, async () => {
    const { page, errors, close } = await visit(source, "/");
    const path = `/companies/${tamheer.slug}`;
    assert.ok(!(await links(page)).includes(path), "not on the main page");
    await page.getByRole("link", { name: "Tamheer", exact: true }).click();
    await page.waitForURL("**/tamheer");
    await page.waitForFunction(() => document.querySelectorAll(".company-card").length === 6);
    assert.deepEqual(new Set(await links(page)), new Set([tamheer, mixed, ...moreTamheer].map(({ slug }) => `/companies/${slug}`)));
    await button(page).click();
    assert.deepEqual(await options(page), [["sales", 4], ["tech", 1], ["law", 1]]);
    await page.keyboard.press("Escape");
    assert.match(await page.title(), /^Tamheer/);
    assert.equal(await page.locator('link[rel="canonical"]').getAttribute("href"), "https://internship-coop-finder.vercel.app/tamheer");
    assert.equal(await page.locator(".primary-nav a.active").innerText(), "Tamheer");

    await page.locator(`.company-card a.card-details-link[href="${path}"]`).click();
    await page.locator(".company-detail-card").waitFor();
    assert.equal(new URL(page.url()).pathname, path, "the company keeps its address");
    assert.match(await page.locator("h1").innerText(), /Tamheer/);
    assert.equal(await page.locator(".primary-nav a.active").innerText(), "Tamheer");
    await page.locator(".back-link").click();
    await page.waitForURL("**/tamheer");
    await page.locator(".company-card").first().waitFor();
    await page.locator(".language-switcher").first().click();
    await page.waitForURL("**/ar/tamheer");
    await page.locator('html[lang="ar"] .company-card').first().waitFor();
    assert.ok((await links(page)).includes(`/ar${path}`));
    await choose(page, "tech");
    assert.equal(await button(page).innerText(), "المجال (١)");
    assert.deepEqual((await groups(page))[0], ["مطابقة لاختيارك", 1]);
    assert.deepEqual(errors, []);
    await close();
  });
}

test("a listing that offers both programs is on both lists, and leads back to the right one", async () => {
  const path = `/companies/${mixed.slug}`;
  for (const [list, active] of [["/tamheer", "Tamheer"], ["/", "CO-OP Training Opportunities"]]) {
    const { page, errors, close } = await visit("Supabase", list);
    await page.locator(`.company-card a.card-details-link[href="${path}"]`).click();
    await page.locator(".company-detail-card").waitFor();
    assert.equal(await page.locator(".primary-nav a.active").innerText(), active);
    assert.doesNotMatch(await page.locator("h1").innerText(), /Tamheer/);
    await page.locator(".back-link").click();
    await page.locator(".company-card").first().waitFor();
    assert.equal(new URL(page.url()).pathname, list);
    assert.deepEqual(errors, []);
    await close();
  }
});

test("the Field list: closing it, the keyboard, screen readers, and coming back", async () => {
  const { page, errors, close } = await visit("Supabase", "/");
  const focused = () => page.evaluate(() => document.activeElement.value || document.activeElement.className);
  await button(page).focus();
  assert.equal(await button(page).getAttribute("aria-expanded"), "false");
  await page.keyboard.press("Enter");
  assert.equal(await button(page).getAttribute("aria-expanded"), "true");
  assert.equal(await focused(), "tech", "focus starts on the first field");
  await page.keyboard.press("ArrowDown");
  assert.equal(await focused(), "finance");
  await page.keyboard.press("Space");
  await page.keyboard.press("End");
  assert.equal(await focused(), "none");
  assert.equal(await page.getByRole("dialog", { name: "Filter by field" }).count(), 1);
  assert.equal(await page.getByRole("checkbox", { name: "Finance & accounting, 2 opportunities" }).isChecked(), true);
  assert.equal(await page.locator(".field-status").innerText(), "2 opportunities");
  await page.keyboard.press("Escape");
  assert.equal(await isOpen(page), false);
  assert.equal(await focused(), "field-button active", "focus goes back to the button");

  await button(page).click();
  assert.ok(await page.locator(".field-done").evaluate((item) => item.getBoundingClientRect().bottom <= innerHeight), "Done is in view");
  await page.locator("main").click({ position: { x: 5, y: 5 } });
  assert.equal(await isOpen(page), false, "a click outside closes it");
  await button(page).click();
  await page.locator(".search-bar input").click();
  assert.equal(await isOpen(page), false);
  assert.ok(await page.locator(".search-bar input").evaluate((item) => item === document.activeElement), "and doesn't take the focus back");
  await button(page).click();
  await page.locator(".field-done").focus();
  await page.keyboard.press("Tab");
  assert.equal(await isOpen(page), false, "so does moving on with Tab");
  assert.notEqual(await focused(), "field-button active");
  await button(page).click();
  await button(page).click();
  assert.equal(await isOpen(page), false, "and the button itself");

  await page.locator(`.company-card a.card-details-link[href="/companies/${finance.slug}"]`).click();
  await page.locator(".company-detail-card").waitFor();
  await page.locator(".back-link").click();
  await page.locator(".company-card").first().waitFor();
  assert.equal(await button(page).innerText(), "Field (1)", "the choice is still there");
  await page.goto(`${base}/companies/${finance.slug}`);
  await page.locator(".company-detail-card").waitFor();
  await page.goto(`${base}/`);
  await page.locator(".company-card").first().waitFor();
  assert.equal(await button(page).innerText(), "Field (1)", "also after a full page load");
  assert.deepEqual(errors, []);
  await close();
});

test("Tamheer with fewer than 5 open listings has no Field button, and a choice from the main page hides nothing", async () => {
  const few = sorted.filter((company) => company.applicationLink !== mixed.company.applicationLink && company.applicationLink !== moreTamheer[0].company.applicationLink);
  const { page, errors, close } = await visit("Supabase", "/", {}, few);
  await choose(page, "tech");
  await page.getByRole("link", { name: "Tamheer", exact: true }).click();
  await page.waitForURL("**/tamheer");
  await page.waitForFunction(() => document.querySelectorAll(".company-card").length === 4);
  assert.equal(await button(page).count(), 0);
  assert.equal(await tags(page).count(), 0);
  assert.equal(await page.locator(".field-group-heading").count(), 0);
  assert.deepEqual(errors, []);
  await close();
});

test("Tamheer with few or no open listings shows a friendly note", async () => {
  const note = (page) => page.locator(".tamheer-note");
  const { page, errors, close } = await visit("Supabase", "/tamheer", {}, sorted.filter((company) => !["tamheer", "both"].includes(company.program) || company.applicationLink === tamheer.company.applicationLink));
  await page.locator(".company-card").waitFor();
  assert.match(await note(page).innerText(), /Only a few Tamheer opportunities/);
  await shot(page, "tamheer-few");
  await page.getByRole("button", { name: "Mark applied" }).click();
  await page.waitForFunction(() => !document.querySelector(".company-card"));
  assert.equal(await page.locator(".empty-state").count(), 1, "only the note, no advice to search again");
  await page.locator(".controls .filter-group .filter").nth(2).click();
  await page.locator(".company-card").waitFor();
  assert.equal(await note(page).count(), 0, "only on the open list");
  await page.goto(new URL("/", page.url()).href);
  await page.locator(".company-card").first().waitFor();
  assert.equal(await note(page).count(), 0, "never on the main page");
  assert.deepEqual(errors, []);
  await close();

  for (const [path, title, home] of [["/tamheer", /No Tamheer opportunities are open/, "/"], ["/ar/tamheer", /لا توجد فرص تمهير/, "/ar"]]) {
    const empty = await visit("Supabase", path, { viewport: { width: 360, height: 780 } }, sorted.filter((company) => !["tamheer", "both"].includes(company.program)));
    await note(empty.page).waitFor();
    assert.match(await note(empty.page).innerText(), title);
    assert.equal(await empty.page.locator(".empty-state").count(), 1);
    await shot(empty.page, `empty${path.replaceAll("/", "-")}`);
    await note(empty.page).getByRole("link").click();
    await empty.page.locator(".company-card").first().waitFor();
    assert.equal(new URL(empty.page.url()).pathname, home);
    assert.deepEqual(empty.errors, []);
    await empty.close();
  }
});

test("a listing's page shows its field and roles", async () => {
  for (const [entry, expected] of [[tech, ["Technology", "Data Analyst"]], [every, ["All majors"]], [others[0], ["Not specified"]]]) {
    const { page, close } = await visit("Supabase", `/companies/${entry.slug}`);
    const facts = await page.locator(".company-facts").innerText();
    for (const text of expected) assert.ok(facts.includes(text), `${entry.slug}: ${text}`);
    await close();
  }
});

test("phones: the Field list is a panel from the bottom, and nothing sticks out sideways", async () => {
  for (const path of ["/", "/ar", "/tamheer", "/ar/tamheer", `/ar/companies/${tamheer.slug}`]) {
    const { page, errors, close } = await visit("Supabase", path, { viewport: { width: 360, height: 780 }, isMobile: true, hasTouch: true });
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    assert.ok(await fits(), path);
    if (!path.includes("companies")) {
      await button(page).tap();
      await page.waitForTimeout(300);
      const panel = await page.locator("#field-panel").evaluate((item) => ({ modal: item.matches(":modal"), ...item.getBoundingClientRect().toJSON() }));
      assert.ok(panel.modal && panel.width === 360 && Math.abs(panel.bottom - 780) < 1, `${path}: ${JSON.stringify(panel)}`);
      const heights = await page.locator(".field-option, .field-done").evaluateAll((all) => all.map((item) => item.offsetHeight));
      assert.ok(Math.min(...heights) >= 48, "large tap areas");
      await page.locator(".field-option").first().tap();
      const n = Number((await options(page))[0][1]) || 0;
      const label = await page.locator(".field-done").innerText();
      if (!path.startsWith("/ar")) assert.equal(label, `Show ${n} ${n === 1 ? "opportunity" : "opportunities"}`);
      else assert.equal(label, path === "/ar" ? "عرض فرصتين" : "عرض ٤ فرص");
      assert.equal(await page.locator("#field-panel").evaluate((item) => getComputedStyle(item).direction), path.startsWith("/ar") ? "rtl" : "ltr");
      await shot(page, `phone${path.replaceAll("/", "-")}`);
      await page.locator(".field-done").tap();
      assert.equal(await isOpen(page), false);
      assert.equal(await tags(page).count(), 1);
      await button(page).tap();
      await page.touchscreen.tap(180, 20);
      assert.equal(await isOpen(page), false, "a tap above the panel closes it");
      assert.ok(await fits(), path);
    }
    assert.deepEqual(errors, []);
    await close();
  }
});
