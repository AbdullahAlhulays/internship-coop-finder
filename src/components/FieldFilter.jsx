import { useEffect, useRef, useState } from "react";
import { getFieldName } from "../utils/fields.js";
import { formatNumber } from "../utils/locale.js";

const PHONE = "(max-width: 680px)";
const MIN_HEIGHT = 300;

function without(selected, key) {
  const next = new Set(selected);
  next.delete(key);
  return next;
}

/** The "Field" button and its list. `options` is [{ key, count }] in the
 * order to show. On phones the list is a panel from the bottom. */
export default function FieldFilter({ options, selected, matchCount, onChange, locale, messages, buttonRef }) {
  const boxRef = useRef(null);
  const panelRef = useRef(null);
  const [open, setOpen] = useState(false);
  const [isSheet, setIsSheet] = useState(false);
  const text = messages.fields;
  const matches = text.count(matchCount, formatNumber(matchCount, locale));

  function openPanel() {
    const phone = window.matchMedia(PHONE).matches;
    setIsSheet(phone);
    setOpen(true);
    if (phone) {
      panelRef.current.showModal();
      return;
    }
    // As high as the space under the button, so "Done" is always in view.
    const space = window.innerHeight - boxRef.current.getBoundingClientRect().bottom - 24;
    panelRef.current.style.setProperty("--panel-height", `${Math.max(space, MIN_HEIGHT)}px`);
    panelRef.current.show();
  }

  function closePanel() {
    panelRef.current?.close();
  }

  useEffect(() => {
    if (!open) return undefined;

    // Closing gives focus back to the button, unless the visitor has
    // already moved to something else on the page.
    function closeFromOutside(event) {
      if (boxRef.current.contains(event.target)) return;
      const focused = document.activeElement;
      panelRef.current.close();
      if (focused !== document.body && !boxRef.current.contains(focused)) focused.focus({ preventScroll: true });
    }
    function closeOnEscape(event) {
      if (event.key === "Escape") panelRef.current.close();
    }

    const phone = window.matchMedia(PHONE);
    phone.addEventListener("change", closePanel);
    document.addEventListener("click", closeFromOutside);
    document.addEventListener("focusin", closeFromOutside);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      phone.removeEventListener("change", closePanel);
      document.removeEventListener("click", closeFromOutside);
      document.removeEventListener("focusin", closeFromOutside);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  function toggle(key) {
    onChange(selected.has(key) ? without(selected, key) : new Set(selected).add(key));
  }

  function moveWithArrows(event) {
    const boxes = [...event.currentTarget.querySelectorAll("input")];
    const now = boxes.indexOf(event.target);
    const next = { ArrowDown: now + 1, ArrowUp: now - 1, Home: 0, End: boxes.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    boxes[(next + boxes.length) % boxes.length].focus();
  }

  return (
    <div className="field-filter" ref={boxRef}>
      <button
        ref={buttonRef}
        type="button"
        className={selected.size ? "field-button active" : "field-button"}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls="field-panel"
        onClick={() => (open ? closePanel() : openPanel())}
      >
        <span>{selected.size ? text.selected(formatNumber(selected.size, locale)) : text.label}</span>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
      </button>
      <dialog
        ref={panelRef}
        id="field-panel"
        className="field-panel"
        aria-labelledby="field-panel-title"
        onClose={() => setOpen(false)}
        onClick={(event) => {
          // On phones, a tap on the dimmed page behind the panel.
          if (event.target === panelRef.current) closePanel();
        }}
      >
        <div className="field-panel-body">
          <h2 id="field-panel-title">{text.choose}</h2>
          <div className="field-options" onKeyDown={moveWithArrows}>
            {options.map(({ key, count }) => (
              <label key={key} className="field-option">
                <input
                  type="checkbox"
                  value={key}
                  checked={selected.has(key)}
                  onChange={() => toggle(key)}
                  aria-label={`${getFieldName(key, locale)}, ${text.count(count, formatNumber(count, locale))}`}
                />
                <span className="field-option-name">{getFieldName(key, locale)}</span>
                <span className="filter-count">{formatNumber(count, locale)}</span>
              </label>
            ))}
            {!options.length && <p className="field-empty">{text.empty}</p>}
          </div>
          <div className="field-panel-actions">
            {selected.size > 0 && (
              <button
                type="button"
                className="field-clear"
                onClick={() => {
                  onChange(new Set());
                  panelRef.current.querySelector("input, .field-done").focus();
                }}
              >
                {text.clear}
              </button>
            )}
            <button type="button" className="field-done" onClick={closePanel}>
              {isSheet ? text.show(matches) : text.done}
            </button>
          </div>
          <p className="field-status" role="status">{open ? matches : ""}</p>
        </div>
      </dialog>
    </div>
  );
}

/** The chosen fields as small tags. After removing one, focus goes back to
 * the Field button, which says how many are left. */
export function FieldTags({ selected, onChange, locale, messages, buttonRef }) {
  if (!selected.size) return null;

  function change(next) {
    onChange(next);
    buttonRef.current?.focus({ preventScroll: true });
  }

  return (
    <div className="field-tags" role="group" aria-label={messages.fields.chosen}>
      {[...selected].map((key) => (
        <button
          key={key}
          type="button"
          className="field-tag"
          aria-label={messages.fields.remove(getFieldName(key, locale))}
          onClick={() => change(without(selected, key))}
        >
          <span>{getFieldName(key, locale)}</span>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="m7 7 10 10M17 7 7 17" /></svg>
        </button>
      ))}
      <button type="button" className="field-clear" onClick={() => change(new Set())}>{messages.fields.clear}</button>
    </div>
  );
}
