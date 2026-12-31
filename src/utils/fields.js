import fieldNames from "../data/fields.json" with { type: "json" };
import { getMessages } from "../locales/messages.js";
import { DEFAULT_LOCALE, localizePathname, stripLocaleFromPathname } from "./locale.js";

export const FIELD_KEYS = Object.keys(fieldNames);
/** The choice for ads that name no major and no clear role. */
export const NOT_SPECIFIED = "none";
const TAMHEER_PATH = "/tamheer";

export function getFieldName(key, locale = DEFAULT_LOCALE) {
  return key === NOT_SPECIFIED ? getMessages(locale).fields.notSpecified : fieldNames[key][locale];
}

function knownFields(company) {
  return (company.fields ?? []).filter((key) => Object.hasOwn(fieldNames, key));
}

/** Where a listing goes when fields are chosen: "exact" first, then ads
 * open to "all" majors, then ads that name "none". Null: other fields.
 * With only "Not specified" chosen, the ads open to all majors are left out. */
export function getFieldGroup(company, selected) {
  if (!selected.size) return "exact";
  const fields = knownFields(company);
  if (fields.some((key) => selected.has(key))) return "exact";
  if (company.allMajors) return selected.size === 1 && selected.has(NOT_SPECIFIED) ? null : "all";
  return fields.length ? null : "none";
}

/** The choices for the Field list, most listings first and "Not specified"
 * last. A field is offered only while it has open listings. */
export function getFieldOptions(companies, openCompanies) {
  const count = (list, key) => list.filter((company) =>
    (key === NOT_SPECIFIED ? !company.allMajors && !knownFields(company).length : company.fields?.includes(key))).length;
  return [...FIELD_KEYS, NOT_SPECIFIED]
    .map((key) => ({ key, count: count(companies, key) }))
    .filter(({ key, count: found }) => found && count(openCompanies, key))
    .sort((a, b) => (a.key === NOT_SPECIFIED) - (b.key === NOT_SPECIFIED) || b.count - a.count);
}

const STORAGE_KEY = "fursati-fields";

/** The fields chosen earlier in this browser tab. */
export function getSavedFields() {
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(STORAGE_KEY));
    return new Set((Array.isArray(saved) ? saved : []).filter((key) => key === NOT_SPECIFIED || FIELD_KEYS.includes(key)));
  } catch {
    return new Set();
  }
}

export function saveFields(selected) {
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify([...selected]));
  } catch {
    // Remembering is optional.
  }
}

/** "Technology, Finance & accounting, All majors", or "" when the ad
 * names no major. */
export function getFieldSummary(company, locale, messages) {
  return [
    ...knownFields(company).map((key) => getFieldName(key, locale)),
    ...(company.allMajors ? [messages.fields.allMajors] : []),
  ].join(locale === "ar" ? "، " : ", ");
}

/** On /tamheer. A listing that offers both programs is on both lists. */
export function isTamheer(company) {
  return company?.program === "tamheer" || company?.program === "both";
}

export function isOnMainList(company) {
  return company?.program !== "tamheer";
}

export function getTamheerPath(locale = DEFAULT_LOCALE) {
  return localizePathname(TAMHEER_PATH, locale);
}

export function isTamheerPath(pathname) {
  return stripLocaleFromPathname(pathname) === TAMHEER_PATH;
}
