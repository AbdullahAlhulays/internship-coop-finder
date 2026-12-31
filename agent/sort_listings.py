#!/usr/bin/env python3
"""Sort the listings that were published before STEP 3.

  python agent/sort_listings.py sort     ask Groq, save the results to a file
  python agent/sort_listings.py report   count them and write a CSV to review
  python agent/sort_listings.py apply    write them into companies.js
  python agent/sort_listings.py retry    sort what is still missing, into another file

`sort` changes nothing on the site. It takes open listings first, a few per
call, and saves after every call, so it can be stopped at any moment and
continues where it stopped. At Groq's daily limit it stops by itself. A
listing whose application page didn't open is tried again on the next run.

`apply` runs inside storage.py (the Storage and "Retry application pages"
workflows), which saves to the main storage. It fills in only listings that
have no fields yet, so it never undoes a later edit.

`retry` is for GitHub Actions, where pages open that some networks block. It
takes the listings that still have no field and whose page didn't open, or
that are newer than the results file, and writes only what it found.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _console import use_utf8_stdout
from check_listings import deadline_passed
from extract import ModelError
from read_companies import read_companies
from sort_listing import FIELDS, BOTH, INTERNSHIP, MAX_TEXT, PROGRAM_NAMES, TAMHEER, Sorting, ask, hide_name, plain, program_of, program_of_page, read_page
from state import _read_json, _write_json_atomic
from storage import COMPANIES_PATH, _checked, by_link, put_card, read_records

use_utf8_stdout()

RESULTS_PATH = "supabase/loads/step3_sorting.json"
REVIEW_PATH = "tmp/step3-review.csv"
RIYADH = timezone(timedelta(hours=3))

BATCH = 4
BATCH_TEXT = 9000  # characters per call, to stay inside one minute's tokens
TOKENS_PER_MINUTE = 8000  # Groq's free limit for the model
STOP_AFTER = 180  # seconds; a longer wait means the daily limit


class DailyLimit(RuntimeError):
    """Groq wants a long pause. Everything so far is saved."""


def texts_of(card: dict) -> tuple[str, str]:
    """(the text to sort, everything the ad says). The two languages are
    translations of each other, so one is enough for Groq."""
    description = card.get("description") or {}
    if isinstance(description, str):
        return description, description
    return description.get("en") or description.get("ar") or "", "\n".join(filter(None, description.values()))


def batches(items: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
    """[(link, text)] in groups small enough for one call."""
    groups, size = [], 0
    for link, text in items:
        length = min(len(text), MAX_TEXT)
        if not groups or len(groups[-1]) == BATCH or size + length > BATCH_TEXT:
            groups.append([])
            size = 0
        groups[-1].append((link, text))
        size += length
    return groups


def ask_all(items: list[tuple[str, str]], model_fn, sleep) -> dict[str, Sorting]:
    """Sort one batch. What can't be sorted is left out and tried again on
    the next run."""
    if not items:
        return {}
    sleep((sum(len(text) for _, text in items) / 3 + 2200) / TOKENS_PER_MINUTE * 60)
    for _ in range(4):
        try:
            return dict(zip([link for link, _ in items], ask([text for _, text in items], model_fn)))
        except ModelError as exc:
            if exc.status_code == 429:
                if exc.retry_after_seconds is not None and exc.retry_after_seconds > STOP_AFTER:
                    raise DailyLimit(f"Groq asks to wait {exc.retry_after_seconds / 60:.0f} minutes") from exc
                sleep((exc.retry_after_seconds or 20) + 1)
                continue
            if exc.status_code in (401, 403, 404, 410):
                raise
            if len(items) == 1:
                print(f"    could not sort {items[0][0]}: {exc}")
                return {}
            break
    else:
        raise DailyLimit("Groq kept answering with a rate limit")
    return {link: result for item in items for link, result in ask_all([item], model_fn, sleep).items()}


def sort_listings(cards: list[dict], results: dict, save, model_fn=None, read_page_fn=read_page, sleep=time.sleep) -> None:
    now = datetime.now(RIYADH)
    is_open = {c["applicationLink"]: not c.get("isClosed") and not deadline_passed(c, now) for c in cards}
    by = {c["applicationLink"]: c for c in cards}
    todo = [link for link in sorted(by, key=lambda link: not is_open[link]) if link not in results or results[link].get("page_failed")]
    print(f"{len(todo)} listings to sort ({sum(is_open[link] for link in todo)} open), {len(by) - len(todo)} already done")
    failed: set[str] = set()  # their page didn't open

    def hidden(link: str, text: str) -> str:
        return hide_name(text, by[link]["name"])

    for group in batches([(link, hidden(link, texts_of(by[link])[0])) for link in todo]):
        empty = [link for link, text in group if not plain(text)]
        found = ask_all([(link, text) for link, text in group if link not in empty], model_fn, sleep)
        found.update({link: Sorting() for link in empty})
        # Closed listings' pages are gone, so only open ones are read.
        pages = {link: read_page_fn(link, on_failure=lambda link=link: failed.add(link)) for link, result in found.items() if is_open[link] and not result.specified}
        pages = {link: text for link, text in pages.items() if plain(text)}
        for small in batches([(link, hidden(link, text)) for link, text in pages.items()]):
            for link, second in ask_all(small, model_fn, sleep).items():
                second.roles = found[link].roles or second.roles
                second.source = "page"
                found[link] = second
        for link, result in found.items():
            everything = texts_of(by[link])[1]
            result.program = program_of(everything) if plain(everything) else program_of_page(pages.get(link, ""))
            if result.program == BOTH:
                result.reasons["program"] = "Tamheer and student training in one ad"
            results[link] = {"name": by[link]["name"], "open": is_open[link], "described": bool(everything), **asdict(result)}
            if link in failed:
                results[link]["page_failed"] = True
        save(results)
        print(f"  {len(results)} of {len(by)} done")


# ------------------------------------------------------------- report


def why(result: dict) -> str:
    """The reason for a result in one line."""
    where = "" if result["source"] == "ad" else " (on the application page)"
    names = {**{key: name["en"] for key, name in FIELDS.items()}, "all_majors": "All majors", "program": "Program"}
    said = [f"{names[key]}: “{words}”" for key, words in result["reasons"].items()]
    if said:
        return "; ".join(said) + where
    if result["roles"]:
        return "It names a role, but no major we could match"
    if not result["described"]:
        return "The listing has no description, and its page " + ("didn't open" if result.get("page_failed") else "named no major or role")
    if result.get("page_failed"):
        return "The ad names no major or role, and its page didn't open"
    return "The ad names no major or role we could confirm"


def field_names(result: dict) -> str:
    names = [FIELDS[key]["en"] for key in result["fields"]] + (["All majors"] if result["all_majors"] else [])
    return ", ".join(names) or "Not specified"


def report(results: dict) -> None:
    rows = list(results.values())

    def count(label: str, test) -> None:
        print(f"{label:<28}{sum(bool(r['open'] and test(r)) for r in rows):>6}{sum(bool(test(r)) for r in rows):>6}")

    print(f"{'':<28}{'open':>6}{'all':>6}")
    count("Listings sorted", lambda r: True)
    for key, name in FIELDS.items():
        count(name["en"], lambda r: key in r["fields"])
    count("All majors", lambda r: r["all_majors"])
    count("Not specified", lambda r: not r["fields"] and not r["all_majors"])
    count("(page didn't open)", lambda r: r.get("page_failed"))
    count("Tamheer only", lambda r: r["program"] == TAMHEER)
    count("Tamheer and CO-OP", lambda r: r["program"] == BOTH)
    Path(REVIEW_PATH).parent.mkdir(parents=True, exist_ok=True)
    with open(REVIEW_PATH, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Company", "Open", "Program", "Fields", "Roles", "Reason", "Link"])
        for link, r in results.items():
            row = [r["name"], "yes" if r["open"] else "no", PROGRAM_NAMES[r["program"]], field_names(r), ", ".join(r["roles"]), why(r), link]
            # A spreadsheet must not read an ad's text as a formula.
            writer.writerow([f"'{cell}" if cell[:1] in "=+-@" else cell for cell in row])
    print(f"\nEvery listing with its reason: {REVIEW_PATH}")


# -------------------------------------------------------------- retry


def retry(cards: list[dict], results: dict, save, **options) -> dict:
    """Sort what is still missing. Returns and saves only the new results."""
    missing = [card for card in cards if not card.get("fields") and not card.get("allMajors")]
    work = dict(results)

    def new() -> dict:
        return {link: result for link, result in work.items() if result != results.get(link) and not result.get("page_failed")}

    save(new())
    sort_listings(missing, work, lambda _: save(new()), **options)
    failed = sum(bool(work[card["applicationLink"]].get("page_failed")) for card in missing if card["applicationLink"] in work)
    print(f"{failed} application pages still didn't open")
    return new()


def as_table(results: dict) -> str:
    """The results as Markdown, for the page of the GitHub run."""
    def cell(text: str) -> str:
        return re.sub(r"[\s|]+", " ", html.escape(text)).strip()

    lines = ["| Company | Program | Fields | Roles | Reason |", "| --- | --- | --- | --- | --- |"]
    for r in results.values():
        program = PROGRAM_NAMES[r["program"]]
        lines.append(f"| {' | '.join(map(cell, [r['name'], program, field_names(r), ', '.join(r['roles']), why(r)]))} |")
    return "\n".join(lines if results else ["Nothing new was found."]) + "\n"


# -------------------------------------------------------------- apply


def apply_results(source: str, results: dict) -> tuple[str, int]:
    """companies.js with the results filled in, and how many changed."""
    cards = by_link(read_records(source))
    changed = 0
    for link, result in results.items():
        card = cards.get(link)
        if card is None or card.get("fields") or card.get("allMajors"):
            continue
        untouched = not card.get("program") and not card.get("roles")
        new = {
            **card,
            **({"program": result["program"]} if untouched and result["program"] in (TAMHEER, BOTH) else {}),
            **({"fields": [key for key in FIELDS if key in result["fields"]]} if result["fields"] else {}),
            **({"roles": result["roles"]} if result["roles"] and not card.get("roles") else {}),
            **({"allMajors": True} if result["all_majors"] else {}),
        }
        if new != card:
            source = put_card(source, card, new)
            cards[link] = new
            changed += 1
    return (_checked(source, cards) if changed else source), changed


# ---------------------------------------------------------------- cli


def main() -> int:
    parser = argparse.ArgumentParser(description="Sort already published listings into fields and roles.")
    parser.add_argument("action", choices=["sort", "report", "apply", "retry"])
    parser.add_argument("--results", default=RESULTS_PATH)
    parser.add_argument("--companies", default=COMPANIES_PATH)
    parser.add_argument("--output", help="where retry writes what it found")
    args = parser.parse_args()
    results = _read_json(args.results)

    if args.action == "sort":
        try:
            sort_listings(read_companies(args.companies), results, lambda data: _write_json_atomic(Path(args.results), data))
        except DailyLimit as exc:
            print(f"Stopped at a limit, run this again later: {exc}")
        except ModelError as exc:
            print(f"FAILED: {exc}", file=sys.stderr)
            return 1
    elif args.action == "retry":
        if not args.output:
            parser.error("retry needs --output")
        try:
            retry(read_companies(args.companies), results, lambda data: _write_json_atomic(Path(args.output), data))
        except DailyLimit as exc:
            print(f"Stopped at a limit, run this again later: {exc}")
        found = _read_json(args.output)
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            Path(summary).write_text(as_table(found), encoding="utf-8")
        print(as_table(found))
        return 0
    elif not results:
        print(f"FAILED: {args.results} has no results yet", file=sys.stderr)
        return 1
    if args.action == "apply":
        source, changed = apply_results(Path(args.companies).read_text(encoding="utf-8"), results)
        Path(args.companies).write_text(source, encoding="utf-8")
        print(f"{changed} listings filled in")
    else:
        report(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
