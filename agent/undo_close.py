#!/usr/bin/env python3
"""What happens when Abood taps Undo under a listing that the daily
check closed. Run by .github/workflows/undo-close.yml.

Like process_approval.py, this only edits files; the workflow commits
and pushes, and only then sends the outcome:

  python agent/undo_close.py <listing id> --outcome FILE
  python agent/undo_close.py --notify FILE
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from _console import use_utf8_stdout
from check_listings import (
    COMPANIES_JS_PATH,
    PROTECTED_DAYS,
    RIYADH,
    deadline_passed,
    reopen_entry,
    replace_checked,
)
from notify import NotifyError, _esc, send_text
from publish import PublishError, set_closed, validate_js_syntax
from read_companies import ReadCompaniesError, read_companies
from state import LINK_CHECKS_PATH, StateError, load_link_checks, save_link_checks

use_utf8_stdout()


def undo_close(
    listing_id: str,
    now: datetime,
    companies_path: str | Path = COMPANIES_JS_PATH,
    checks_path: str | Path = LINK_CHECKS_PATH,
) -> dict:
    """Reopen one listing. Returns {"status", "name"} for the message.
    Safe to repeat: a second tap finds it open and changes nothing."""
    if not re.fullmatch(r"[0-9a-f]{12}", listing_id):
        raise StateError(f"{listing_id!r} is not a listing id")
    checks = load_link_checks(checks_path)
    cards = read_companies(companies_path)
    link = next((link for link, entry in checks.items() if entry.get("id") == listing_id), None)
    card = next((card for card in cards if card["applicationLink"] == link), None)
    if link is None or card is None:
        return {"status": "not_found", "name": listing_id}
    if not card.get("isClosed"):
        return {"status": "already_open", "name": card["name"]}
    if "closed" not in checks[link]:
        return {"status": "closed_by_hand", "name": card["name"]}
    if deadline_passed(card, now):
        return {"status": "expired", "name": card["name"]}

    path = Path(companies_path)
    source = set_closed(path.read_text(encoding="utf-8"), link, False)
    validate_js_syntax(source)
    expected = [
        {k: v for k, v in other.items() if k != "isClosed"} if other is card else other for other in cards
    ]
    replace_checked(path, source, expected)
    reopen_entry(checks[link], now.date())
    save_link_checks(checks, checks_path)
    return {"status": "reopened", "name": card["name"]}


def listing_name(listing_id: str) -> str:
    """The listing's name for a failure message, or the id if unknown."""
    try:
        checks = load_link_checks()
        cards = read_companies(COMPANIES_JS_PATH)
    except (StateError, ReadCompaniesError):
        return listing_id
    return next(
        (c["name"] for c in cards if checks.get(c["applicationLink"], {}).get("id") == listing_id), listing_id
    )


MESSAGES = {
    "reopened": "↩️ Open again: {name}\nIt won't be closed automatically for "
    f"{PROTECTED_DAYS} days, unless its deadline passes.",
    "already_open": "This listing is already open: {name}",
    "closed_by_hand": "You closed this listing yourself, so Undo left it closed: {name}",
    "expired": "Its deadline has passed since then, so it stays closed: {name}",
    "not_found": "Couldn't find this listing any more: {name}",
    "failed": "❌ Undo failed for {name}. The listing is still closed — please tap Undo again.",
}


def send_outcome(outcome: dict, send_fn=send_text) -> None:
    send_fn(MESSAGES[outcome["status"]].format(name=_esc(outcome["name"])))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reopen a listing closed by the daily check.")
    parser.add_argument("listing_id", nargs="?")
    parser.add_argument("--outcome", metavar="FILE", help="where to save what happened")
    parser.add_argument("--notify", metavar="FILE", help="send a saved outcome to Telegram")
    parser.add_argument("--failed", action="store_true", help="tell Telegram the change could not be saved")
    args = parser.parse_args(argv)
    try:
        if args.notify:
            send_outcome(json.loads(Path(args.notify).read_text(encoding="utf-8")))
        elif not args.listing_id:
            parser.error("a listing id is needed")
        elif args.failed:
            send_outcome({"status": "failed", "name": listing_name(args.listing_id)})
        else:
            outcome = undo_close(args.listing_id, datetime.now(RIYADH))
            print(outcome)
            if args.outcome:
                Path(args.outcome).write_text(json.dumps(outcome, ensure_ascii=False), encoding="utf-8")
    except (PublishError, ReadCompaniesError, StateError, NotifyError, OSError, ValueError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
