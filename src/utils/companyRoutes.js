import { getEnglishCompanyName } from "../data/companyLogos.js";
import { getMessages } from "../locales/messages.js";
import { getCompanyPageTitle } from "./listingMetadata.js";
import {
  DEFAULT_LOCALE,
  getLocalizedCompanyDescription,
  localizePathname,
  normalizePathname,
  stripLocaleFromPathname,
} from "./locale.js";

export const SITE_ORIGIN = "https://internship-coop-finder.vercel.app";

// These older listings retain their original localized name formatting.
// They follow the same nonempty-description rule as every other detail page.
const RESTORED_COMPANY_SLUGS = new Set([
  "tamara",
  "ministry-of-tourism",
  "petro-rabigh",
  "emdad",
  "sami",
  "alfalak",
  "saudi-railway-polytechnic",
  "roland-berger",
  "saudi-azm",
  "al-rajhi-takaful",
  "barakah",
  "saudi-power-procurement-company-sppc",
]);

export function createCompanySlug(name = "") {
  const englishName = getEnglishCompanyName(name);

  return (
    englishName
      .normalize("NFKD")
      .toLowerCase()
      .replace(/&/g, " and ")
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "") || "company"
  );
}

export function getCompanyPageEntries(companies = []) {
  const slugCounts = new Map();
  const usedSlugs = new Set();

  return companies.map((company) => {
    const baseSlug = createCompanySlug(company.name);
    let slugCount = (slugCounts.get(baseSlug) ?? 0) + 1;
    let slug = slugCount === 1 ? baseSlug : `${baseSlug}-${slugCount}`;

    if (company.pageSlug) {
      slug = company.pageSlug;
    } else {
      while (usedSlugs.has(slug)) {
        slugCount += 1;
        slug = `${baseSlug}-${slugCount}`;
      }
    }

    if (usedSlugs.has(slug)) {
      throw new Error(`Duplicate company page slug: ${slug}`);
    }

    slugCounts.set(baseSlug, slugCount);
    usedSlugs.add(slug);

    return { company, slug };
  });
}

export function hasPublishableCompanyContent(company) {
  return ["en", "ar"].some((locale) =>
    Boolean(getLocalizedCompanyDescription(company, locale)),
  );
}

export function hasRestoredCompanyPage(company) {
  return RESTORED_COMPANY_SLUGS.has(createCompanySlug(company?.name));
}

export function getRestoredArabicCompanyName(company) {
  return (
    company?.name
      ?.split("|")
      .map((part) => part.trim())
      .find((part) => /[\u0600-\u06ff]/.test(part)) ??
    getEnglishCompanyName(company?.name)
  );
}

export function getPublishableCompanyPageEntries(companies = []) {
  return getCompanyPageEntries(companies).filter(({ company }) =>
    hasPublishableCompanyContent(company),
  );
}

/** Page titles by slug, all different. When one employer has several alike
 * listings, the first keeps its title and the later ones add the month they
 * were listed, plus a number when even that is the same. */
export function getCompanyPageTitles(entries, locale = DEFAULT_LOCALE) {
  const titles = new Map();
  const uses = new Map();
  const month = new Intl.DateTimeFormat(locale === "ar" ? "ar-SA-u-ca-gregory-nu-latn" : "en-US", {
    month: "long", year: "numeric", timeZone: "Asia/Riyadh",
  });
  const isNew = (title) => {
    uses.set(title, (uses.get(title) ?? 0) + 1);
    return uses.get(title) === 1;
  };

  for (const { company, slug } of entries) {
    if (!hasPublishableCompanyContent(company)) continue;
    let title = getCompanyPageTitle(company, locale);
    if (!isNew(title)) {
      const [base, site] = title.split(" | ");
      const dated = company.addedAt ? `${base} – ${month.format(new Date(company.addedAt))}` : base;
      title = `${dated} | ${site}`;
      if (!company.addedAt || !isNew(title)) title = `${dated} (${uses.get(title)}) | ${site}`;
    }
    titles.set(slug, title);
  }
  return titles;
}

export function getCompanySlugFromPathname(pathname = "/") {
  const match = stripLocaleFromPathname(pathname).match(
    /^\/companies\/([^/]+)$/,
  );

  if (!match) {
    return null;
  }

  try {
    return decodeURIComponent(match[1]).toLowerCase();
  } catch {
    return null;
  }
}

export function isCompanyPath(pathname = "/") {
  return stripLocaleFromPathname(pathname).startsWith("/companies/");
}

export function getCompanyPath(slug, locale = DEFAULT_LOCALE) {
  return localizePathname(`/companies/${slug}`, locale);
}

export { getCompanyPageDescription } from "./listingMetadata.js";

export function getHomePageTitle(locale = DEFAULT_LOCALE) {
  return getMessages(locale).seo.homeTitle;
}

export function getHomePageDescription(locale = DEFAULT_LOCALE) {
  return getMessages(locale).seo.homeDescription;
}

export function getCanonicalUrl(pathname = "/") {
  return new URL(normalizePathname(pathname), SITE_ORIGIN).href;
}
