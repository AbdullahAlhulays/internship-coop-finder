// The website reading its listings from Supabase, in a real browser with a
// fake database: the same cards as companies.js, few downloads, and the
// bundled backup whenever anything is wrong.
// Run: npm run test:listings
import assert from "node:assert/strict";
import { realpathSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { after, before } from "node:test";
import { chromium } from "@playwright/test";
import { build, preview } from "vite";
import { companies } from "../src/data/companies.js";

const DB = "https://listings.test";
const outDir = await mkdtemp(join(tmpdir(), "listings-"));
// Vite on Windows needs the drive letter in its real case.
const root = realpathSync.native(process.cwd());
let server, browser, base;

before(async () => {
  Object.assign(process.env, {
    VITE_LISTINGS_SOURCE: "supabase", VITE_SUPABASE_URL: DB, VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_test",
  });
  await build({ root, configLoader: "runner", logLevel: "error", build: { outDir, emptyOutDir: true } });
  server = await preview({ root, configLoader: "runner", logLevel: "error", build: { outDir }, preview: { port: 0, host: "127.0.0.1" } });
  base = server.resolvedUrls.local[0].replace(/\/$/, "");
  browser = await chromium.launch({ channel: "chrome", headless: true });
});
after(async () => {
  await browser?.close();
  await server?.close();
  await rm(outDir, { recursive: true, force: true });
});

const row = (company, index) => ({
  name: company.name, logo: company.logo ?? null, location: company.location ?? null,
  applicationLink: company.applicationLink, isClosed: Boolean(company.isClosed),
  openingDate: company.openingDate ?? null, deadline: company.deadline ?? null, deadlineTime: null, bio: null,
  description: company.description ?? null, requiresLetter: company.requiresLetter ?? null, pageSlug: company.pageSlug ?? null,
  addedAt: company.addedAt ? new Date(company.addedAt).toISOString() : null,
  contentUpdatedAt: company.contentUpdatedAt ? new Date(company.contentUpdatedAt).toISOString() : null,
  lastVerifiedAt: company.lastVerifiedAt ?? null, updated_at: `2026-12-31T00:00:00.${String(index).padStart(6, "0")}+00:00`,
});

async function open(answer, { path = "/", applied = [] } = {}) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const requests = [], errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.addInitScript((links) => localStorage.setItem("internship-coop-applied", JSON.stringify(links)), applied);
  await page.route((url) => !url.href.startsWith(base), async (route) => {
    const request = route.request();
    if (!request.url().startsWith(DB)) return route.abort();
    const url = new URL(request.url());
    requests.push({ url, headers: request.headers() });
    const rows = answer.rows;
    if (answer.hang) return;
    if (answer.status) return route.fulfill({ status: answer.status, body: "{}" });
    if (answer.down) return route.abort("connectionrefused");
    const cors = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-expose-headers": "Content-Range" };
    if (url.searchParams.get("limit") === "1") {
      const newest = rows.map((item) => item.updated_at).sort().at(-1);
      return route.fulfill({ json: [{ updated_at: newest }], headers: { ...cors, "content-range": `0-0/${rows.length}` } });
    }
    const offset = Number(url.searchParams.get("offset"));
    return route.fulfill({ json: rows.slice(offset, offset + 1000), headers: cors });
  });
  await page.goto(base + path);
  await page.locator(path === "/" ? ".company-card" : "main").first().waitFor();
  return { page, requests, errors, close: () => context.close() };
}
const titles = (page) => page.locator(".company-card h2").evaluateAll((all) => all.map((item) => item.getAttribute("title")));
const note = (page) => page.locator(".data-note.error").count();
const settle = (page) => page.waitForTimeout(700);
// The page refreshes when it becomes visible again, at most once a minute.
const refresh = async (page) => {
  await page.evaluate(() => {
    const now = Date.now;
    Date.now = () => now() + 90_000;
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await settle(page);
};

test("shows exactly the same cards as the bundled file, in the same order", async () => {
  const backup = await open({ down: true });
  await settle(backup.page);
  const live = await open({ rows: companies.map(row) });
  await settle(live.page);
  const expected = await titles(backup.page);
  assert.ok(expected.length > 20);
  assert.deepEqual(await titles(live.page), expected);
  assert.equal(await note(live.page), 0);
  assert.equal(live.requests[0].headers.apikey, "sb_publishable_test");
  assert.equal(live.requests[0].headers.authorization, undefined);
  assert.deepEqual([...backup.errors, ...live.errors], []);
  await Promise.all([backup.close(), live.close()]);
});

test("a new listing appears without a rebuild, applied marks stay, and refreshes are small", async () => {
  const openLink = companies.find((company) => !company.isClosed && !company.deadline).applicationLink;
  const answer = { rows: [...companies.map(row), row({ name: "Brand New Co", applicationLink: "https://example.com/new" }, 999)] };
  const { page, requests, errors, close } = await open(answer, { applied: [openLink] });
  await page.locator('.company-card h2[title="Brand New Co"]').waitFor();
  assert.deepEqual(await page.evaluate(() => JSON.parse(localStorage.getItem("internship-coop-applied"))), [openLink]);
  assert.equal(requests.length, 1);

  await refresh(page);
  assert.equal(requests.length, 2);
  assert.equal(requests[1].url.searchParams.get("limit"), "1");

  answer.rows = answer.rows.map((item) => (item.name === "Brand New Co" ? { ...item, isClosed: true, updated_at: "2027-01-01T00:00:00+00:00" } : item));
  await refresh(page);
  assert.equal(requests.length, 4);
  assert.equal(await page.locator('.company-card h2[title="Brand New Co"]').count(), 0);

  answer.down = true;
  await refresh(page);
  assert.equal(await note(page), 0, "a failed refresh keeps the newer listings on screen");
  assert.deepEqual(errors, []);
  await close();
});

test("more than 1000 listings are all loaded", async () => {
  const extra = Array.from({ length: 900 }, (_, i) => row({ name: `Extra ${i}`, applicationLink: `https://example.com/x${i}` }, 1000 + i));
  const { page, requests, close } = await open({ rows: [...companies.map(row), ...extra] });
  await page.locator('.company-card h2[title="Extra 899"]').waitFor({ state: "attached" });
  assert.equal(requests.length, 2);
  await close();
});

const good = companies.map(row);
const problems = {
  "Supabase can't be reached": { down: true },
  "Supabase answers with an error": { status: 503 },
  "the answer is empty": { rows: [] },
  "a listing is broken": { rows: [{ ...good[0], applicationLink: null }, ...good.slice(1)] },
  "two listings claim the same page": { rows: [{ ...good[0], pageSlug: "same" }, { ...good[1], pageSlug: "same" }] },
  "Supabase never answers": { hang: true },
};
for (const [problem, answer] of Object.entries(problems)) {
  test(`backup listings when ${problem}`, { concurrency: true }, async () => {
    const { page, errors, close } = await open(answer);
    assert.ok((await titles(page)).length > 20, "the backup shows at once");
    await page.locator(".data-note.error").waitFor({ timeout: 12_000 });
    assert.ok((await titles(page)).length > 20);
    assert.deepEqual(errors, []);
    await close();
  });
}

test("a company page opens from Supabase data", async () => {
  const slug = companies.find((company) => company.pageSlug && company.description).pageSlug;
  const { page, errors, close } = await open({ rows: good }, { path: `/companies/${slug}` });
  await settle(page);
  assert.ok((await page.locator("h1").innerText()).length > 1);
  assert.deepEqual(errors, []);
  await close();
});
