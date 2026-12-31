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
import { getCompanyStatus } from "../src/utils/status.js";

const DB = "https://listings.test";
const outDir = await mkdtemp(join(tmpdir(), "filters-"));
const root = realpathSync.native(process.cwd());

// Real listings with known fields, so the test doesn't depend on today's data.
const entries = getCompanyPageEntries(companies);
const open = entries.filter(({ company }) => getCompanyStatus(company, new Date()).key === "open" && hasPublishableCompanyContent(company));
const [tech, both, finance, every, hr, tamheer] = open;
const sorting = new Map([
  [tech, { fields: ["tech"], roles: ["Data Analyst"] }],
  [both, { fields: ["tech", "finance"], allMajors: true }],
  [finance, { fields: ["finance"] }],
  [every, { allMajors: true }],
  [hr, { fields: ["hr"] }],
  [tamheer, { fields: ["tech"], program: "tamheer" }],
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
const chip = (page, name) => page.locator(".field-chips .filter").filter({ hasText: name });
const count = async (page, name) => Number(await chip(page, name).locator(".filter-count").innerText());
/** [[heading, number of cards], ...] as shown on the page. */
const groups = (page) => page.locator("main").evaluate((main) => [...main.querySelectorAll(".field-group-heading")]
  .map((heading) => [heading.firstChild.textContent, heading.nextElementSibling.querySelectorAll(".company-card").length]));
const names = (page) => page.locator(".company-card h2").evaluateAll((all) => all.map((item) => item.title));
const links = (page) => page.locator(".company-card a.card-details-link").evaluateAll((all) => all.map((item) => item.getAttribute("href")));

for (const source of ["Supabase", "backup"]) {
  test(`${source}: chips, counts and the order of the groups`, async () => {
    const { page, errors, close } = await visit(source, "/");
    const total = await page.locator(".company-card").count();
    assert.deepEqual([await count(page, "Technology"), await count(page, "Finance"), await count(page, "Human")], [2, 2, 1]);
    assert.equal(await page.locator(".field-chips .filter").count(), 3, "fields nobody asks for are not offered");
    assert.equal(await page.locator(".field-group-heading").count(), 0);

    await chip(page, "Technology").click();
    assert.deepEqual(await groups(page), [["Matches your fields", 2], ["Open to all majors", 1], ["Field not specified", total - 5]]);
    const shown = await names(page);
    assert.deepEqual(new Set(shown.slice(0, 2)), new Set([tech.company.name, both.company.name]));
    assert.equal(shown[2], every.company.name);
    assert.ok(!(await links(page)).includes(`/companies/${hr.slug}`), "an ad for other majors only is hidden");

    await shot(page, `${source}-desktop`);
    await chip(page, "Human").click();
    assert.equal((await groups(page))[0][1], 3, "several fields can be chosen");
    assert.equal(await chip(page, "Human").getAttribute("aria-pressed"), "true");
    await page.locator(".search-bar input").fill("no such company");
    await page.locator(".empty-state").waitFor();
    await page.locator(".search-bar input").fill("");
    await page.getByRole("button", { name: "Clear" }).click();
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
    await page.waitForFunction(() => document.querySelectorAll(".company-card").length === 1);
    assert.deepEqual(await links(page), [path]);
    assert.equal(await count(page, "Technology"), 1);
    assert.match(await page.title(), /^Tamheer/);
    assert.equal(await page.locator('link[rel="canonical"]').getAttribute("href"), "https://internship-coop-finder.vercel.app/tamheer");
    assert.equal(await page.locator(".primary-nav a.active").innerText(), "Tamheer");

    await page.locator(".company-card a.card-details-link").click();
    await page.locator(".company-detail-card").waitFor();
    assert.equal(new URL(page.url()).pathname, path, "the company keeps its address");
    assert.match(await page.locator("h1").innerText(), /Tamheer/);
    assert.equal(await page.locator(".primary-nav a.active").innerText(), "Tamheer");
    await page.locator(".back-link").click();
    await page.waitForURL("**/tamheer");
    await page.locator(".company-card").waitFor();
    await page.locator(".language-switcher").first().click();
    await page.waitForURL("**/ar/tamheer");
    await page.locator('html[lang="ar"] .company-card').waitFor();
    assert.deepEqual(await links(page), [`/ar${path}`]);
    await chip(page, "التقنية").click();
    assert.deepEqual((await groups(page))[0], ["مطابقة لاختيارك", 1]);
    assert.deepEqual(errors, []);
    await close();
  });
}

test("Tamheer with few or no open listings shows a friendly note", async () => {
  const note = (page) => page.locator(".tamheer-note");
  const { page, errors, close } = await visit("Supabase", "/tamheer");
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
    const empty = await visit("Supabase", path, { viewport: { width: 360, height: 780 } }, sorted.filter((company) => company.program !== "tamheer"));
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
  for (const [entry, expected] of [[tech, ["Technology", "Data Analyst"]], [every, ["All majors"]], [open[6], ["Not specified"]]]) {
    const { page, close } = await visit("Supabase", `/companies/${entry.slug}`);
    const facts = await page.locator(".company-facts").innerText();
    for (const text of expected) assert.ok(facts.includes(text), `${entry.slug}: ${text}`);
    await close();
  }
});

test("phones: nothing sticks out sideways, and every chip can be reached", async () => {
  for (const path of ["/", "/ar", "/tamheer", "/ar/tamheer", `/ar/companies/${tamheer.slug}`]) {
    const { page, close } = await visit("Supabase", path, { viewport: { width: 360, height: 780 }, isMobile: true, hasTouch: true });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), path);
    if (await page.locator(".field-chips .filter").count()) {
      await page.locator(".field-chips .filter").last().tap();
      assert.equal(await page.locator(".field-chips .filter").last().getAttribute("aria-pressed"), "true", path);
      await shot(page, `phone${path.replaceAll("/", "-")}`);
    }
    await close();
  }
});
