import { FIELD_KEYS, getFieldName } from "../utils/fields.js";
import { formatNumber } from "../utils/locale.js";

export default function FieldFilter({ selected, counts, onChange, locale, messages }) {
  // A chosen field stays visible at zero, so it can always be turned off.
  const visible = FIELD_KEYS.filter((key) => counts[key] || selected.has(key));
  if (!visible.length) return null;

  function toggle(key) {
    const next = new Set(selected);
    if (!next.delete(key)) next.add(key);
    onChange(next);
  }

  return (
    <div className="field-filter" role="group" aria-label={messages.fields.choose}>
      <span className="filter-label">{messages.fields.label}</span>
      <div className="field-chips">
        {visible.map((key) => {
          const count = formatNumber(counts[key] ?? 0, locale);
          return (
            <button
              key={key}
              type="button"
              className={selected.has(key) ? "filter active" : "filter"}
              aria-pressed={selected.has(key)}
              onClick={() => toggle(key)}
            >
              <span>{getFieldName(key, locale)}</span>
              <span className="filter-count" aria-label={messages.filters.count(count)}>
                {count}
              </span>
            </button>
          );
        })}
        {selected.size > 0 && (
          <button type="button" className="field-clear" onClick={() => onChange(new Set())}>
            {messages.fields.clear}
          </button>
        )}
      </div>
    </div>
  );
}
