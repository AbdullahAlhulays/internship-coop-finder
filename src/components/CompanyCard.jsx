import { memo } from "react";
import CompanyLogo from "./CompanyLogo.jsx";
import InternalLink from "./InternalLink.jsx";
import {
  getCompanyDisplayName,
} from "../data/companyLogos.js";
import {
  getCompanyPath,
  hasPublishableCompanyContent,
} from "../utils/companyRoutes.js";
import {
  formatNumber,
  getLocalizedLocation,
} from "../utils/locale.js";
import { getFieldSummary } from "../utils/fields.js";
import { formatDeadline } from "../utils/status.js";

function getDeadlineContent(
  company,
  statusKey,
  statusDaysLeft,
  isUrgent,
  locale,
  messages,
) {
  if (statusKey === "closed") {
    return { label: null, value: messages.card.applicationsClosed };
  }

  if (statusKey === "open-soon" && company.openingDate) {
    return {
      label: messages.card.applicationsOpen,
      value:
        formatDeadline(company.openingDate, undefined, locale) ||
        messages.card.deadlineUnavailable,
    };
  }

  if (!company.deadline) {
    return { label: null, value: messages.card.openUntilFilled };
  }

  if (isUrgent) {
    if (statusDaysLeft <= 0) {
      return { label: null, value: messages.card.closesToday };
    }

    if (statusDaysLeft === 1) {
      return { label: null, value: messages.card.closesTomorrow };
    }

    return {
      label: null,
      value: messages.card.closesInDays(
        formatNumber(statusDaysLeft, locale),
      ),
    };
  }

  return {
    label: messages.card.deadline,
    value:
      formatDeadline(company.deadline, company.deadlineTime, locale) ||
      messages.card.deadlineUnavailable,
  };
}

function CompanyCard({
  company,
  slug,
  statusKey,
  statusDaysLeft,
  isUrgent,
  isApplied = false,
  onAppliedToggle,
  navigate,
  locale,
  messages,
}) {
  const isOpenSoon = statusKey === "open-soon";
  const isClosed = statusKey === "closed";
  const canApply = statusKey === "open";
  const requiresLetter = Boolean(company.requiresLetter);
  const hasLocation = Boolean(company.location?.trim());
  const deadlineContent = getDeadlineContent(
    company,
    statusKey,
    statusDaysLeft,
    isUrgent,
    locale,
    messages,
  );
  const displayName = getCompanyDisplayName(company.name);
  const fields = getFieldSummary(company, locale, messages);
  const hasDescription = hasPublishableCompanyContent(company);

  return (
    <article
      className={`company-card ${isOpenSoon ? "is-open-soon" : ""} ${
        isUrgent ? "is-urgent" : ""
      } ${isClosed ? "is-closed" : ""} ${isApplied ? "is-applied" : ""}`}
    >
      <div className="company-identity">
        <CompanyLogo company={company} messages={messages} />
        <div className="company-heading">
          <h2 dir="auto" title={company.name} aria-label={company.name}>
            {displayName}
          </h2>
          {hasLocation && (
            <p className="location" dir="auto">
              {getLocalizedLocation(company.location, locale)}
            </p>
          )}
        </div>
      </div>

      <div className="deadline-line" aria-label={deadlineContent.value}>
        <span className="deadline-dot" aria-hidden="true" />
        {deadlineContent.label && <span>{deadlineContent.label}</span>}
        <strong>{deadlineContent.value}</strong>
        {requiresLetter && (
          <span className="letter-requirement" role="img" aria-label={messages.card.letterRequired} title={messages.card.letterRequired} tabIndex={0}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z" />
              <path d="M14 3v6h6M8 13h8M8 17h5" />
            </svg>
          </span>
        )}
      </div>

      <div className="card-summary">
      <p className={fields ? "card-fields" : "card-fields unspecified"} title={fields || undefined}>
        {fields || messages.fields.cardNotSpecified}
      </p>
      {hasDescription ? (
        <InternalLink
          className="card-details-link"
          href={getCompanyPath(slug, locale)}
          navigate={navigate}
          aria-label={messages.card.descriptionLabel(displayName)}
        >
          <span className="card-copy-full">{messages.card.details}</span>
          <span className="card-copy-mobile">{messages.card.detailsShort}</span>
          <span aria-hidden="true">{locale === "ar" ? "\u2190" : "\u2192"}</span>
        </InternalLink>
      ) : (
        <span className="card-details-link unavailable" aria-disabled="true" aria-label={messages.card.detailsUnavailable}>
          <span className="card-copy-full">{messages.card.detailsUnavailable}</span>
          <span className="card-copy-mobile">{messages.card.detailsUnavailableShort}</span>
        </span>
      )}
      </div>

      <div className="card-actions">
        <a
          className={canApply ? "apply-button" : "apply-button disabled"}
          href={canApply ? company.applicationLink : undefined}
          target="_blank"
          rel="noreferrer"
          aria-disabled={!canApply}
          tabIndex={canApply ? 0 : -1}
        >
          {isClosed
            ? messages.card.closed
            : isOpenSoon
              ? messages.card.opensSoon
              : isApplied
                ? messages.card.viewApplication
                : messages.card.applyNow}
        </a>

        {canApply && (
          <button
            type="button"
            className={isApplied ? "applied-button active" : "applied-button"}
            aria-pressed={isApplied}
            onClick={() => onAppliedToggle(company.applicationLink)}
          >
            {isApplied
              ? `\u2713 ${messages.card.applied}`
              : messages.card.markApplied}
          </button>
        )}
      </div>
    </article>
  );
}

export default memo(CompanyCard);
