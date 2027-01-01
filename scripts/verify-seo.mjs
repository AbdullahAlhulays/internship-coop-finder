import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { companies } from "../src/data/companies.js";
import { getCompanyOverview } from "../src/data/companyOverviews.js";
import {
  getCanonicalUrl,
  getCompanyPath,
  getCompanyPageEntries,
  hasPublishableCompanyContent,
  getPublishableCompanyPageEntries,
} from "../src/utils/companyRoutes.js";
import { getTamheerPath, isOnMainList, isTamheer } from "../src/utils/fields.js";
import { getSitePageEntries } from "../src/utils/siteRoutes.js";

const dist = fileURLToPath(new URL("../dist", import.meta.url));
const published = getPublishableCompanyPageEntries(companies);
const paths = [
  "/",
  "/ar",
  getTamheerPath("en"),
  getTamheerPath("ar"),
  ...getSitePageEntries().map(({ path: pagePath }) => pagePath),
  ...published.flatMap(({ slug }) => [
    getCompanyPath(slug, "en"),
    getCompanyPath(slug, "ar"),
  ]),
];
const sitemap = await readFile(path.join(dist, "sitemap.xml"), "utf8");
const robots = await readFile(path.join(dist, "robots.txt"), "utf8");
assert.match(robots, /Sitemap: https:\/\/internship-coop-finder\.vercel\.app\/sitemap\.xml/);
const listedUrls = [...sitemap.matchAll(/<loc>(.*?)<\/loc>/g)].map((match) => match[1]);
assert.equal(listedUrls.length, paths.length, "Sitemap URL count");
assert.deepEqual(new Set(listedUrls), new Set(paths.map(getCanonicalUrl)));

function htmlFile(pagePath) {
  return pagePath === "/"
    ? "index.html"
    : `${pagePath.slice(1)}.html`;
}

const descriptions = { en: new Set(), ar: new Set() };
const titles = new Set();
const publishedBySlug = new Map(published.map((entry) => [entry.slug, entry.company]));
for (const pagePath of paths) {
  const html = await readFile(path.join(dist, htmlFile(pagePath)), "utf8");
  const canonical = getCanonicalUrl(pagePath);
  const locale = pagePath === "/ar" || pagePath.startsWith("/ar/") ? "ar" : "en";
  const enPath = locale === "ar" ? pagePath.slice(3) || "/" : pagePath;
  const arPath = enPath === "/" ? "/ar" : "/ar" + enPath;
  const title = html.match(/<title>(.*?)<\/title>/s)?.[1];
  const snippet = html.match(/<meta name="description" content="([^"]+)"/)?.[1];
  assert.ok(title && snippet && !titles.has(title), pagePath + ": missing metadata or duplicate title");
  titles.add(title);
  assert.equal((html.match(/rel="canonical"/g) ?? []).length, 1, pagePath);
  assert.equal((html.match(/hreflang="/g) ?? []).length, 3, pagePath);
  assert.ok(html.includes('dir="' + (locale === "ar" ? "rtl" : "ltr") + '"'), pagePath);
  assert.doesNotMatch(html, /<meta [^>]*noindex/i, pagePath);
  for (const [lang, target] of [["ar", arPath], ["en", enPath], ["x-default", enPath]]) {
    assert.ok(html.includes('hreflang="' + lang + '" href="' + getCanonicalUrl(target) + '"'), pagePath);
  }
  for (const [key, value] of [["title", title], ["description", snippet]]) {
    assert.ok(html.includes('property="og:' + key + '" content="' + value + '"'), pagePath);
    assert.ok(html.includes('name="twitter:' + key + '" content="' + value + '"'), pagePath);
  }
  const schemas = [...html.matchAll(/<script type="application\/ld\+json"[^>]*>(.*?)<\/script>/gs)];
  assert.equal(schemas.length, 1, pagePath);
  if (enPath !== "/") {
    const schema = JSON.parse(schemas[0][1]);
    const home = locale === "ar" ? "/ar" : "/";
    assert.equal(schema["@type"], "WebPage");
    assert.equal(schema.inLanguage, locale);
    assert.equal(schema.url, canonical);
    assert.equal(schema.breadcrumb["@type"], "BreadcrumbList");
    assert.deepEqual(schema.breadcrumb.itemListElement.map(x => [x.position, x.item]),
      [[1, getCanonicalUrl(home)], [2, canonical]]);
    assert.ok(html.includes('href="' + home + '"'), pagePath + ": home link");
  }
  assert.match(html, new RegExp(`<html lang="${locale}"`), pagePath);
  assert.ok(html.includes(`<link rel="canonical" href="${canonical}" />`), pagePath);
  assert.ok(html.includes(`<meta property="og:url" content="${canonical}" />`), pagePath);
  assert.ok(html.includes('<meta property="og:site_name" content="Fursati" />'), pagePath);
  assert.equal((html.match(/<h1\b/g) ?? []).length, 1, `${pagePath}: one H1`);
  assert.ok(html.includes('hreflang="en"') && html.includes('hreflang="ar"'), pagePath);
  assert.ok(html.includes('content="summary_large_image"'), pagePath);
  assert.ok(html.includes('/fursati-preview.png'), pagePath);
  if (pagePath.includes("/companies/")) {
    const slug = pagePath.split("/").at(-1);
    const company = publishedBySlug.get(slug);
    if (company.isClosed) assert.ok(snippet.includes(locale === "ar" ? "التقديم مغلق" : "Applications closed"), pagePath);
    assert.doesNotMatch(snippet, /https?:\/\/|&#10;|&amp;#10;|undefined|\[object Object\]/, pagePath);
    const description = html.match(/<meta name="description" content="([^"]+)"/s)?.[1];
    assert.ok(description && description.length > 50, `${pagePath}: description`);
    assert.ok(!descriptions[locale].has(description), `${pagePath}: unique description`);
    descriptions[locale].add(description);
    assert.ok(!html.includes('id="website-schema"'), `${pagePath}: homepage schema only`);
    assert.ok(html.includes("<section>"), `${pagePath}: crawlable details`);
    const overview = getCompanyOverview(slug, locale);
    // Opportunity requirements qualify a page independently of the optional
    // company background. Validate the background and its source when present.
    if (overview) {
      assert.ok(overview.text && overview.sourceUrl, `${pagePath}: sourced company overview`);
      assert.ok(html.includes("<hr />"), `${pagePath}: overview divider`);
      assert.ok(html.includes(overview.sourceUrl.replace(/&/g, "&amp;")), `${pagePath}: overview source`);
    }
  }
}

for (const { company, slug } of getCompanyPageEntries(companies)) {
  if (hasPublishableCompanyContent(company)) continue;
  for (const locale of ["en", "ar"]) {
    const pagePath = getCompanyPath(slug, locale);
    assert.ok(!paths.includes(pagePath), `${pagePath}: no empty detail route`);
    assert.ok(!listedUrls.includes(getCanonicalUrl(pagePath)), `${pagePath}: excluded from sitemap`);
    await assert.rejects(readFile(path.join(dist, htmlFile(pagePath))), { code: "ENOENT" });
  }
}

// Every company page is linked from its list, or from both.
for (const [file, tamheer] of [["index.html", false], ["ar.html", false], ["tamheer.html", true], ["ar/tamheer.html", true]]) {
  const html = await readFile(path.join(dist, file), "utf8");
  const prefix = file.startsWith("ar") ? "/ar" : "";
  const linked = [...html.matchAll(/<a href="([^"]*\/companies\/[^"]+)"/g)].map(m => m[1]);
  const expected = published.filter(({ company }) => (tamheer ? isTamheer(company) : isOnMainList(company))).map(({ slug }) => prefix + "/companies/" + slug);
  assert.deepEqual(linked.sort(), expected.sort(), file);
  assert.ok(html.includes(`href="${tamheer ? prefix || "/" : prefix + "/tamheer"}"`), file + ": link to the other list");
}

for (const homepage of ["index.html", "ar.html"]) {
  const html = await readFile(path.join(dist, homepage), "utf8");
  const schema = JSON.parse(html.match(/<script type="application\/ld\+json" id="website-schema">(.*?)<\/script>/s)?.[1] ?? "null");
  assert.equal(schema["@type"], "WebSite");
  assert.equal(schema.name, "Fursati");
  assert.deepEqual(schema.alternateName, ["فرصتي"]);
  assert.equal(schema.url, getCanonicalUrl("/"));
  assert.ok(html.includes(`hreflang="en" href="${getCanonicalUrl("/")}"`));
  assert.ok(html.includes(`hreflang="ar" href="${getCanonicalUrl("/ar")}"`));
}
const arabicHome = await readFile(path.join(dist, "ar.html"), "utf8");
assert.ok(arabicHome.includes("<title>فرصتي | التدريب التعاوني والصيفي في السعودية</title>"));
assert.ok(arabicHome.includes(`<link rel="canonical" href="${getCanonicalUrl("/ar")}" />`));
assert.ok(!/<meta[^>]+name="robots"[^>]+noindex/i.test(arabicHome));
assert.ok(arabicHome.includes("طلاب الجامعات في السعودية"));
assert.ok(arabicHome.includes("التدريب العملي والتدريب التعاوني"));

const preview = await readFile(path.join(dist, "fursati-preview.png"));
assert.equal(preview.readUInt32BE(16), 1200);
assert.equal(preview.readUInt32BE(20), 630);
const favicon = await readFile(path.join(dist, "favicon-48.png"));
assert.equal(favicon.readUInt32BE(16), 48);
assert.equal(favicon.readUInt32BE(20), 48);
const largeIcon = await readFile(path.join(dist, "fursati-icon-512.png"));
assert.equal(largeIcon.readUInt32BE(16), 512);
assert.equal(largeIcon.readUInt32BE(20), 512);
const ico = await readFile(path.join(dist, "favicon.ico"));
assert.equal(ico.readUInt16LE(2), 1);

console.log(`Verified ${paths.length} crawlable URLs, ${published.length} bilingual company pages, sitemap, schema, and images.`);
