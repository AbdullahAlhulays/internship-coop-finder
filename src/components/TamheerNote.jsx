import InternalLink from "./InternalLink.jsx";
import { getHomePath } from "../utils/locale.js";

// Shown on /tamheer while few or no opportunities are open there.
export default function TamheerNote({ openCount, navigate, locale, messages }) {
  const { fewTitle, noneTitle, comeBack, student } = messages.tamheer;
  return (
    <section className="empty-state tamheer-note">
      <h2>{openCount ? fewTitle : noneTitle}</h2>
      <p>{comeBack}</p>
      <InternalLink href={getHomePath(locale)} navigate={navigate}>{student}</InternalLink>
    </section>
  );
}
