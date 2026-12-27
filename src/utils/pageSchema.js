import { getMessages } from "../locales/messages.js";
import { getHomePath, getLocaleFromPathname } from "./locale.js";

// Shared by the static generator and React navigation. A listing describes
// one public page. It doesn't establish an employer-posted vacancy.
export function getPageSchema({ canonicalUrl, title, description, modifiedAt }) {
  const url = new URL(canonicalUrl);
  const locale = getLocaleFromPathname(url.pathname);
  const home = new URL(getHomePath(locale), url).href;
  if (canonicalUrl === home) return null;

  return {
    "@context": "https://schema.org",
    "@type": "WebPage",
    url: canonicalUrl,
    name: title,
    description,
    inLanguage: locale,
    ...(modifiedAt ? { dateModified: modifiedAt } : {}),
    breadcrumb: {
      "@type": "BreadcrumbList",
      itemListElement: [
        { "@type": "ListItem", position: 1, name: getMessages(locale).companyPage.allOpportunities, item: home },
        { "@type": "ListItem", position: 2, name: title.split(" | ")[0], item: canonicalUrl },
      ],
    },
  };
}
