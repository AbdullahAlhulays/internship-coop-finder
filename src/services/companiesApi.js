import storage from "../../state/storage.json";
import { companies as fallbackCompanies } from "../data/companies.js";
import { getCompanyDescription } from "../data/companyDescriptions.js";
import { getCompanyPageEntries } from "../utils/companyRoutes.js";

// state/storage.json is the one switch between GitHub and Supabase. The
// variable is only for previewing the other side locally.
const USE_SUPABASE =
  (import.meta.env.VITE_LISTINGS_SOURCE || storage.storage) === "supabase";
// Visitors' address and key. The key is meant to be public: the database
// only lets it read published listings.
const SUPABASE_URL = import.meta.env.VITE_SUPABASE_URL || storage.supabase_url;
const SUPABASE_KEY =
  import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY || storage.supabase_publishable_key;
const SUPABASE_TIMEOUT_MS = 8000;
const SUPABASE_PAGE_SIZE = 1000;
const SUPABASE_COLUMNS = [
  "name",
  "logo",
  "location",
  "applicationLink:application_link",
  "isClosed:is_closed",
  "openingDate:opening_date",
  "deadline",
  "deadlineTime:deadline_time",
  "bio",
  "description",
  "requiresLetter:requires_letter",
  "pageSlug:page_slug",
  "addedAt:added_at",
  "contentUpdatedAt:content_updated_at",
  "lastVerifiedAt:last_verified_at",
  "program",
  "fields",
  "roles",
  "allMajors:all_majors",
  "updated_at",
].join(",");

const DATA_URL = import.meta.env.VITE_COMPANIES_DATA_URL;
const COMPANY_FIELDS = [
  "name",
  "logo",
  "addedAt",
  "contentUpdatedAt",
  "lastVerifiedAt",
  "bio",
  "description",
  "isClosed",
  "requiresLetter",
  "location",
  "openingDate",
  "deadlineTime",
  "applicationLink",
  "deadline",
  "program",
  "fields",
  "roles",
  "allMajors",
];

export const hasRemoteCompanies = USE_SUPABASE || Boolean(DATA_URL);

function isValidDescription(description) {
  return (
    description === undefined ||
    typeof description === "string" ||
    (description !== null &&
      typeof description === "object" &&
      (description.en === undefined || typeof description.en === "string") &&
      (description.ar === undefined || typeof description.ar === "string"))
  );
}

function isValidLogo(logo) {
  return (
    logo === undefined ||
    (logo !== null &&
      typeof logo === "object" &&
      typeof logo.domain === "string" &&
      typeof logo.file === "string")
  );
}

function isTextList(value) {
  return value === undefined ||
    (Array.isArray(value) && value.every((item) => typeof item === "string"));
}

function isValidCompany(company) {
  return (
    company &&
    typeof company.name === "string" &&
    isValidLogo(company.logo) &&
    (company.addedAt === undefined || typeof company.addedAt === "string") &&
    (company.contentUpdatedAt === undefined ||
      typeof company.contentUpdatedAt === "string") &&
    (company.lastVerifiedAt === undefined ||
      typeof company.lastVerifiedAt === "string") &&
    (company.bio === undefined || typeof company.bio === "string") &&
    isValidDescription(company.description) &&
    (company.isClosed === undefined || typeof company.isClosed === "boolean") &&
    (company.requiresLetter === undefined ||
      typeof company.requiresLetter === "boolean") &&
    (company.location === undefined || typeof company.location === "string") &&
    (company.openingDate === undefined || typeof company.openingDate === "string") &&
    (company.deadlineTime === undefined || typeof company.deadlineTime === "string") &&
    (company.program === undefined || typeof company.program === "string") &&
    isTextList(company.fields) &&
    isTextList(company.roles) &&
    (company.allMajors === undefined || typeof company.allMajors === "boolean") &&
    typeof company.applicationLink === "string" &&
    (company.deadline === undefined || typeof company.deadline === "string")
  );
}

async function fetchListings(query, signal, headers) {
  const response = await fetch(
    `${SUPABASE_URL}/rest/v1/opportunities?${query}`,
    { headers: { apikey: SUPABASE_KEY, ...headers }, cache: "no-store", signal },
  );

  if (!response.ok) {
    throw new Error("Could not load the latest opportunities.");
  }

  return response;
}

// companies.js writes dates in Riyadh time, and pages show their first ten
// characters, so keep the same day here.
function toRiyadhTime(value) {
  const riyadh = new Date(new Date(value).getTime() + 3 * 60 * 60 * 1000);
  return `${riyadh.toISOString().slice(0, 19)}+03:00`;
}

function toCompany({ updated_at: _updatedAt, ...row }) {
  const company = Object.fromEntries(
    Object.entries(row).filter(([, value]) => value !== null),
  );

  // companies.js leaves out whatever says nothing; do the same here.
  if (!company.isClosed) delete company.isClosed;
  if (!company.allMajors) delete company.allMajors;
  if (!company.fields?.length) delete company.fields;
  if (!company.roles?.length) delete company.roles;
  if (company.program === "internship_coop") delete company.program;
  if (company.deadlineTime) {
    company.deadlineTime = company.deadlineTime.slice(0, 5);
  }
  for (const field of ["addedAt", "contentUpdatedAt", "lastVerifiedAt"]) {
    if (company[field]) company[field] = toRiyadhTime(company[field]);
  }

  // The same fallback as companies.js.
  const description = company.description ?? getCompanyDescription(company.name);
  return description ? { ...company, description } : company;
}

let loaded = null; // { stamp, companies }

async function loadFromSupabase(signal) {
  if (loaded) {
    // Refreshes happen every few minutes. Ask for one small row first and
    // download the whole list only when something changed.
    const response = await fetchListings(
      "select=updated_at&order=updated_at.desc&limit=1",
      signal,
      { Prefer: "count=exact" },
    );
    const count = response.headers.get("content-range")?.split("/")[1];
    const [newest] = await response.json();

    if (`${count}:${newest?.updated_at}` === loaded.stamp) {
      return loaded.companies;
    }
  }

  const rows = [];
  let page;
  do {
    const response = await fetchListings(
      `select=${SUPABASE_COLUMNS}&order=position,id&limit=${SUPABASE_PAGE_SIZE}&offset=${rows.length}`,
      signal,
    );
    page = await response.json();
    rows.push(...page);
  } while (page.length === SUPABASE_PAGE_SIZE);

  const companies = rows.map(toCompany);
  if (!companies.length || !companies.every(isValidCompany)) {
    throw new Error("The opportunities data format is invalid.");
  }
  getCompanyPageEntries(companies); // throws on clashing page addresses

  const newest = rows.map((row) => row.updated_at).sort().at(-1);
  loaded = { stamp: `${rows.length}:${newest}`, companies };
  return companies;
}

async function getSupabaseCompanies(signal) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  const timeoutId = setTimeout(abort, SUPABASE_TIMEOUT_MS);
  signal?.addEventListener("abort", abort);

  try {
    return await loadFromSupabase(controller.signal);
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new Error("Could not load the latest opportunities.", { cause: error });
  } finally {
    clearTimeout(timeoutId);
    signal?.removeEventListener("abort", abort);
  }
}

export async function getCompanies({ signal } = {}) {
  if (USE_SUPABASE) {
    return getSupabaseCompanies(signal);
  }

  if (!DATA_URL) {
    return fallbackCompanies;
  }

  const response = await fetch(DATA_URL, {
    headers: {
      Accept: "application/json",
    },
    cache: "no-cache",
    signal,
  });

  if (!response.ok) {
    throw new Error("Could not load the latest opportunities.");
  }

  const data = await response.json();
  const companies = Array.isArray(data) ? data : data.companies;

  if (!Array.isArray(companies) || !companies.every(isValidCompany)) {
    throw new Error("The opportunities data format is invalid.");
  }

  return companies;
}

export function haveSameCompanies(firstCompanies, secondCompanies) {
  if (firstCompanies === secondCompanies) {
    return true;
  }

  if (firstCompanies.length !== secondCompanies.length) {
    return false;
  }

  const firstCompaniesByLink = new Map(
    firstCompanies.map((company) => [company.applicationLink, company]),
  );

  return secondCompanies.every((company) => {
    const matchingCompany = firstCompaniesByLink.get(company.applicationLink);

    return (
      matchingCompany &&
      COMPANY_FIELDS.every((field) => {
        if (["description", "logo", "fields", "roles"].includes(field)) {
          return (
            JSON.stringify(matchingCompany[field]) ===
            JSON.stringify(company[field])
          );
        }

        return matchingCompany[field] === company[field];
      })
    );
  });
}
