// Read-only monitoring. Only fetch canonical public pages from the configured host.
import { readFile } from "node:fs/promises";
import { setTimeout as pause } from "node:timers/promises";
import { SITE_ORIGIN } from "../src/utils/companyRoutes.js";

const all = process.argv.includes("--all");
const compare = process.argv.includes("--compare-build");
const preflight = process.argv.includes("--check-retirements");
const failures = [];
const visited = [];
async function get(url) {
  const result = await fetch(url, { redirect: "manual", signal: AbortSignal.timeout(15000) });
  if ([429, 503].includes(result.status)) throw new Error("Host busy, stop and retry later");
  if (result.status !== 200) failures.push([url, result.status]);
  return result;
}
const sitemap = await (await get(SITE_ORIGIN + "/sitemap.xml")).text();
const robots = await (await get(SITE_ORIGIN + "/robots.txt")).text();
if (!robots.includes("Sitemap: " + SITE_ORIGIN + "/sitemap.xml") || /^Disallow:\s*\/\s*$/mi.test(robots))
  failures.push(["robots.txt", "Check sitemap or site-wide block"]);

const urls = [...sitemap.matchAll(/<loc>([^<]+)<\/loc>/g)].map(m => m[1]);
if (!urls.length || new Set(urls).size !== urls.length) throw new Error("Empty or duplicated sitemap");
if (preflight) {
  // Compare against deployed URLs, even when the checked-in sitemap is stale.
  // Keep this separate from the offline build. Never rewrite a retired route.
  const local = await readFile(new URL("../dist/sitemap.xml", import.meta.url), "utf8");
  const proposed = new Set([...local.matchAll(/<loc>([^<]+)<\/loc>/g)].map(m => m[1]));
  const removed = urls.filter(url => !proposed.has(url));
  const current = new Set(urls);
  const added = [...proposed].filter(url => !current.has(url));
  console.log(JSON.stringify({ deployed: current.size, proposed: proposed.size, removed, added, failures }, null, 2));
  process.exitCode = removed.length || failures.length ? 1 : 0;
} else {
  if (compare) {
    const local = await readFile(new URL("../dist/sitemap.xml", import.meta.url), "utf8");
    if (sitemap.replaceAll("\r","") !== local.replaceAll("\r","")) failures.push(["sitemap.xml", "Differs from build"]);
  }
  const sample = new Set([SITE_ORIGIN + "/", SITE_ORIGIN + "/ar", ...urls.filter(u => u.includes("/companies/")).slice(-4)]);
  for (const url of all ? urls : sample) {
    const { pathname, origin } = new URL(url);
    if (origin !== SITE_ORIGIN || origin + pathname !== url ||
        !/^\/(?:ar(?:\/|$))?(?:companies\/[a-z0-9-]+|[a-z0-9-]*)$/.test(pathname) ||
        pathname.includes("build-cv")) throw new Error("Unexpected URL in sitemap");
    await pause(250);
    const response = await get(url);
    const html = await response.text();
    const ar = /^\/ar(?:\/|$)/.test(pathname);
    const enPath = ar ? pathname.slice(3) || "/" : pathname;
    const arabic = enPath === "/" ? "/ar" : "/ar" + enPath;
    const required = [
      '<link rel="canonical" href="' + url + '"',
      'hreflang="en" href="' + origin + enPath + '"',
      'hreflang="ar" href="' + origin + arabic + '"',
      'hreflang="x-default" href="' + origin + enPath + '"',
      ar ? '<html lang="ar" dir="rtl">' : '<html lang="en" dir="ltr">',
      '<h1', '<title>', 'name="description"',
    ];
    const missing = required.filter(s => !html.includes(s));
    if (missing.length) failures.push([pathname, missing]);
    if (/noindex/i.test(response.headers.get("x-robots-tag") || "") || /<meta [^>]*noindex/i.test(html))
      failures.push([pathname, "noindex"]);
    if (compare) {
      const file = pathname === "/" ? "index.html" : pathname.slice(1) + ".html";
      const local = await readFile(new URL("../dist/" + file, import.meta.url), "utf8");
      const metadata = doc => doc.match(/<title>.*?<\/title>|<meta (?:name|property)="(?:description|og:[^"]+|twitter:[^"]+)"[^>]*>|<script type="application\/ld\+json"[^>]*>.*?<\/script>/gs);
      if (JSON.stringify(metadata(local)) !== JSON.stringify(metadata(html))) failures.push([pathname, "Metadata differs from build"]);
    }
    visited.push({pathname, status: response.status, cache: response.headers.get("x-vercel-cache")});
  }
  console.log(JSON.stringify({listed:urls.length, checked:visited.length, failures, visited}, null, 2));
  if (failures.length) process.exitCode = 1;
}
