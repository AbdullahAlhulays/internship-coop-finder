import fieldNames from "../data/fields.json" with { type: "json" };
import { DEFAULT_LOCALE, localizePathname, stripLocaleFromPathname } from "./locale.js";

export const FIELD_KEYS = Object.keys(fieldNames);
const TAMHEER_PATH = "/tamheer";

export function getFieldName(key, locale = DEFAULT_LOCALE) {
  return fieldNames[key][locale];
}

function knownFields(company) {
  return (company.fields ?? []).filter((key) => Object.hasOwn(fieldNames, key));
}

/** Where a listing goes when fields are chosen: "exact" first, then ads
 * open to "all" majors, then ads that name "none". Null: other fields. */
export function getFieldGroup(company, selected) {
  if (!selected.size) return "exact";
  const fields = knownFields(company);
  if (fields.some((key) => selected.has(key))) return "exact";
  if (company.allMajors) return "all";
  return fields.length ? null : "none";
}

/** "Technology, Finance & accounting, All majors", or "" when the ad
 * names no major. */
export function getFieldSummary(company, locale, messages) {
  return [
    ...knownFields(company).map((key) => getFieldName(key, locale)),
    ...(company.allMajors ? [messages.fields.allMajors] : []),
  ].join(locale === "ar" ? "، " : ", ");
}

export function isTamheer(company) {
  return company?.program === "tamheer";
}

export function getTamheerPath(locale = DEFAULT_LOCALE) {
  return localizePathname(TAMHEER_PATH, locale);
}

export function isTamheerPath(pathname) {
  return stripLocaleFromPathname(pathname) === TAMHEER_PATH;
}
