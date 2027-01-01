#!/usr/bin/env python3
"""Add the reviewed Tamheer listings in supabase/loads/tamheer_listings.json.

  python agent/add_listings.py             open each link and say what would happen
  python agent/add_listings.py --save      also add the ones that are open

`--save` runs inside storage.py (the Storage workflow), which saves to the
main storage. It refuses to run until the sorted listings are loaded.

Each link is opened again right before its listing is added. A closed one is
skipped. So is one that can't be confirmed: the page didn't open, or doesn't
say Tamheer. Running it again tries those again, and never adds a listing
that is already on the site.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _console import use_utf8_stdout
from link_probe import DEAD, OK, UNKNOWN, Probe, fetch_page, probe, probe_all
from sort_listing import _is_public, read_page
from sort_listings import RESULTS_PATH, apply_results
from storage import COMPANIES_PATH, _checked, by_link, put_card, read_records

use_utf8_stdout()

LISTINGS_PATH = "supabase/loads/tamheer_listings.json"
RIYADH = timezone(timedelta(hours=3))
_TAMHEER = re.compile(r"\btamh?ee+r\b|تمهير", re.IGNORECASE)

ADDED, ON_SITE, CLOSED, UNSURE = "Added", "Already on the site", "Skipped: closed", "Skipped: couldn't confirm it is open"


def check_link(link: str, retry: bool = True, fetch=fetch_page, is_public=_is_public) -> Probe:
    """The daily checker's answer, and the page must also say Tamheer. Each
    page is fetched once and used for both."""
    pages = {}

    def remember(session, url):
        pages[url] = fetch(session, url)
        return pages[url]

    result = probe(link, fetch=remember, retry=retry)
    if result.status != OK:
        return result
    text = read_page(link, fetch=lambda session, url: pages[url], is_public=is_public)
    return result if _TAMHEER.search(text) else Probe(UNKNOWN, "The page doesn't say Tamheer")


def add_listings(source: str, listings: list[dict], now: datetime, check=check_link) -> tuple[str, list[tuple[str, dict, str]]]:
    """companies.js with the open listings added, and [(outcome, listing, detail)]."""
    cards = by_link(read_records(source))
    new = [card for card in listings if card["applicationLink"] not in cards]
    answers = probe_all([card["applicationLink"] for card in new], probe_fn=check)
    outcomes = []
    for card in listings:
        link = card["applicationLink"]
        if link in cards:
            outcomes.append((ON_SITE, card, ""))
            continue
        answer = answers[link]
        if answer.status != OK:
            outcomes.append((CLOSED if answer.status == DEAD else UNSURE, card, answer.detail))
            continue
        cards[link] = {**card, "addedAt": now.isoformat(timespec="seconds")}
        source = put_card(source, None, cards[link])
        outcomes.append((ADDED, card, ""))
    return (_checked(source, cards) if any(outcome[0] == ADDED for outcome in outcomes) else source), outcomes


def as_table(outcomes: list[tuple[str, dict, str]], saved: bool) -> str:
    """The outcomes as Markdown, for the page of the GitHub run."""
    lines = ["| Company | Role | Result |", "| --- | --- | --- |"]
    for outcome, card, detail in outcomes:
        result = "Open, would be added" if outcome == ADDED and not saved else outcome
        cells = [card["name"], ", ".join(card.get("roles", [])), f"{result} ({detail})" if detail else result]
        lines.append("| " + " | ".join(cell.replace("|", "/") for cell in cells) + " |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, check=check_link) -> int:
    parser = argparse.ArgumentParser(description="Add the reviewed Tamheer listings that are still open.")
    parser.add_argument("--save", action="store_true", help="write them into companies.js")
    parser.add_argument("--listings", default=LISTINGS_PATH)
    parser.add_argument("--sorted", default=RESULTS_PATH)
    parser.add_argument("--companies", default=COMPANIES_PATH)
    args = parser.parse_args(argv)
    source = Path(args.companies).read_text(encoding="utf-8")
    listings = json.loads(Path(args.listings).read_text(encoding="utf-8"))

    missing = apply_results(source, json.loads(Path(args.sorted).read_text(encoding="utf-8")))[1]
    if missing and args.save:
        print(f"FAILED: {missing} sorted listings aren't loaded yet. Run Storage > load the sorted listings (STEP 3) first. Nothing was added.", file=sys.stderr)
        return 1

    source, outcomes = add_listings(source, listings, datetime.now(RIYADH), check)
    if args.save:
        Path(args.companies).write_text(source, encoding="utf-8")
    table = as_table(outcomes, args.save)
    if args.save and (summary := os.environ.get("GITHUB_STEP_SUMMARY")):
        Path(summary).write_text(table, encoding="utf-8")
    print(table)
    added = sum(outcome[0] == ADDED for outcome in outcomes)
    print(f"{added} {'added' if args.save else 'would be added'}, {len(outcomes) - added} not")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
