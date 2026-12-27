import { getEnglishCompanyName } from "../data/companyLogos.js";
import { getLocalizedCompanyDescription, getLocalizedLocation } from "./locale.js";

// Metadata-only editorial aliases. Match the whole employer, never a substring
// (for example, Al Rajhi Takaful is not Alrajhi Bank). Prefer the listing's own Arabic name.
const arabicNames = new Map([
  ["Alinma Bank", "بنك الإنماء"],
  ["Alrajhi Bank", "مصرف الراجحي"],
  ["Aramco", "أرامكو السعودية"],
  ["SABIC", "سابك"],
  ["SDAIA", "سدايا"],
  ["Tamara", "تمارا"],
  ["Mobily", "موبايلي"],
  ["KACST", "مدينة الملك عبدالعزيز للعلوم والتقنية"],
  ["Saudi Food and Drug Authority (SFDA)", "الهيئة العامة للغذاء والدواء"],
  ["Emdad by Elm", "إمداد التابعة لعلم"],
  ["Nahdi Medical Company", "النهدي الطبية"],
  ["Saudi Azm", "عزم السعودية"],
  ["Panda Retail Company", "بنده للتجزئة"],
  ["Derayah Financial", "دراية المالية"],
  ["Amazon Web Services", "أمازون ويب سيرفيسز"],
  ["Amazon", "أمازون"],
  ["Moyasar", "ميسر"],
  ["BCG", "مجموعة بوسطن الاستشارية"],
  ["Saudi Aramco Base Oil Company (Luberef)", "لوبريف"],
  ["SASO", "الهيئة السعودية للمواصفات والمقاييس والجودة"],
  ["Confidential", "جهة غير معلنة"],
]);

const englishNames = new Map([
  ["Saudi Authority for Accredited Residents", "Saudi Authority for Accredited Valuers"],
  ["النهدي الطبية", "Nahdi Medical"],
  ["أكاديمية واس", "SPA Academy"],
  ["الصندوق_الثقافي", "Cultural Development Fund"],
  ["دليل للمحاماة والاستشارات القانونية- فرع الرياض", "Daleel Law"],
  ["المركز_الوطني_لنظم الموارد الحكومية", "National Center for Government Resources Systems"],
  ["رابطة الدوري السعودي للمحترفين", "Saudi Pro League"],
]);

function localizedName(company, locale) {
  const name = getEnglishCompanyName(company.name);
  if (locale !== "ar") return englishNames.get(name) || name;
  if (name === "Saudi Commission for Health Specialties") return "الهيئة السعودية للتخصصات الصحية";
  const listed = company.name.split("|").map(part => part.trim()).find(part => /\p{Script=Arabic}/u.test(part));
  return (listed || arabicNames.get(name) || name).replaceAll("_", " ");
}

function program(company, locale) {
  const ar = locale === "ar";
  const text = ["ar", "en"].map(lang => getLocalizedCompanyDescription(company, lang)
    .replaceAll("_", " ").slice(0, 400)).join("\n");
  if (/^Program\nHuman Resources CO-OP Intern/im.test(text)) return ar ? "تدريب تعاوني في الموارد البشرية" : "HR CO-OP";
  if (/^University CO-OP training in fintech/im.test(text)) return ar ? "تدريب تعاوني في التقنية المالية" : "Fintech CO-OP";
  if (/^Research healthcare, digital-health/im.test(text)) return ar ? "فرصة في أبحاث السوق" : "Market Research Role";
  if (/^Tamara Internship Program\b/im.test(text)) return ar ? "تدريب" : "Internship";
  if (/\/university-and-vocational-college-internship-programs\//.test(company.applicationLink || "")) return ar ? "تدريب جامعي" : "University Internship";
  if (/does not explicitly identify|not (?:a |an )?(?:co-op|internship)|previous internship, co-op or project experience|ليس تدريبًا تعاونيًا/i.test(text)) {
    return ar ? "فرصة مهنية" : "Career Opportunity";
  }
  const source = company.applicationLink?.split(/[?#]/)[0] || "";
  const coop = /تدريب (?:ال)?تعاوني|\bco[- ]?op\b|\bcooperative training\b/i.test(text)
    || /(?:\/coop(?:\/|$)|(?:\/|-)coop(?:erative)?-training(?:\/|-|$))/i.test(source);
  const tamheer = /فرصة تمهير|\(تمهير\)|\btamheer\b/i.test(text);
  const summer = /summer (?:\d{4} )?(?:legal )?internship|تدريب الصيفي/i.test(text);
  // A multi-track announcement need not be a single internship or a single CO-OP.
  if (Number(coop) + Number(tamheer) + Number(summer) === 1 && !/co-op or credit hours/i.test(text)) {
    if (tamheer) return ar ? "تمهير" : "Tamheer";
    if (summer) return ar ? "تدريب صيفي" : "Summer Internship";
    if (coop) {
      const year = text.match(/(?:COOP Training Program|التدريب التعاوني(?: \(COOP\))?|CO-OP Program)\s+(20\d\d)\b|(?:\b(20\d\d) CO-OP Trainee Programme)/i);
      return (ar ? "تدريب تعاوني" : "CO-OP Training") + (year ? " " + (year[1] || year[2]) : "");
    }
  }
  if (/\binternship\b/i.test(text + " " + source) && !summer && !tamheer) return ar ? "تدريب" : "Internship";
  if (coop || tamheer || summer || /تدريب|متدرب|\b(?:intern|trainee|training)\b/i.test(text + " " + source)) {
    return ar ? "تدريب" : "Training";
  }
  return ar ? "فرصة مهنية" : "Career Opportunity";
}

function shortLocation(company, locale) {
  const value = company.location?.trim();
  if (!value) return "";
  if (value === "Remote" || value === "Saudi Arabia (remote)") return locale === "ar" ? "عن بُعد" : "Remote";
  const label = getLocalizedLocation(value === "Jeddah, Makkah, Saudi Arabia" ? "Jeddah, Saudi Arabia" : value, locale)
    .replace(/(?:، المملكة العربية السعودية|, Saudi Arabia)$/, "");
  if (label.length > 30 || /\p{Script=Arabic}/u.test(label) !== (locale === "ar")) return "";
  return label;
}

export function getCompanyPageTitle(company, locale = "en") {
  const name = localizedName(company, locale);
  const type = program(company, locale);
  const place = shortLocation(company, locale);
  const base = locale === "ar" ? type + " لدى " + name : name + " " + type;
  const location = place && base.length + place.length <= 54 ? " – " + place : "";
  return base + location + (locale === "ar" ? " | فرصتي" : " | Fursati");
}

// Do not copy dated calls to apply into snippets. These can survive long after expiry.
const promotional = /\b(?:opens?|opened|opening|available for|accepts applications|join the|apply now|announces?|is hiring|register now|we (?:have |are )?(?:receive|looking|provide))\b|فتح باب|تعلن|يعلن|أعلنت|تفتح|متاح|تستقبل|نستقبل|نبحث|تتيح|نوفر/i;
const dateLine = /deadline|application period|applications close|آخر موعد|فترة التقديم|موعد التقديم/i;
function detailFrom(text) {
  const lines = text.split(/(?:\n|&#10;)+/)
    .map(line => line.replace(/^[\s•*-]+/, "").trim())
    .filter(line => line.length >= 20 && !/https?:|www\.|#|@\w/i.test(line)
      && !promotional.test(line) && !dateLine.test(line));
  return (lines.find(line => line.length >= 45) || lines[0] || "").replace(/[.!?؟:]+$/, "");
}

function singleDeadline(company) {
  const { deadline, addedAt } = company;
  if (!deadline || !/^\d{4}-\d{2}-\d{2}$/.test(deadline)) return "";
  const text = getLocalizedCompanyDescription(company, "en");
  // Avoid flattening separate intake dates, or amplifying implausibly distant dates.
  if (/application deadlines:/i.test(text) || Date.parse(deadline) - Date.parse(addedAt) > 180 * 86400000) return "";
  return deadline;
}

export function getCompanyPageDescription(company, locale = "en") {
  const ar = locale === "ar";
  const name = localizedName(company, locale);
  const location = shortLocation(company, locale);
  const place = location ? " – " + location : "";
  const type = program(company, locale);
  const intro = ar ? type + " لدى " + name + place : name + " " + type + place;
  // Static HTML may outlive a deadline. Use the recorded date, never a rolling
  // "open" claim or a guessed deadline for undated announcements.
  const deadline = singleDeadline(company);
  const status = company.isClosed ? (ar ? "التقديم مغلق" : "Applications closed")
    : deadline ? (ar ? "آخر موعد للتقديم " : "Application deadline ") + deadline
    : company.addedAt ? (ar ? "أضيفت إلى فرصتي في " : "Listed on Fursati ") + company.addedAt.slice(0, 10)
    : "";
  const detail = detailFrom(getLocalizedCompanyDescription(company, locale));
  const fallback = ar ? "راجع تفاصيل البرنامج ومتطلبات الجهة في الإعلان" : "Review the programme details and requirements in the announcement";
  const summary = [intro, status, detail || fallback].filter(Boolean).join(". ") + ".";
  if (summary.length <= 160) return summary;
  return summary.slice(0, 159).replace(/\s+\S*$/, "").replace(/[.،,;:]+$/, "") + "…";
}
