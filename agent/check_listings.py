#!/usr/bin/env python3
"""Daily check that hides opportunities which are over.

A listing is closed (isClosed: true -- hidden, never deleted) when:

  deadline  its deadline has passed, Riyadh time. The site already shows
            these as closed, so they are all closed at once and don't
            count in the daily limit.
  dead      its link was dead on two different days.
  age       it has no deadline, its link is on LinkedIn or could not be
            read on two different days, and it was added 30+ days ago.

At most 15 dead/age closes happen per day, oldest first, and each can be
undone from Telegram (undo_close.py).

It runs in separate stages so that a git push collision never repeats
the web requests, and Telegram never hears about an unsaved change:

  python agent/check_listings.py --dry-run            print only
  python agent/check_listings.py --probe FILE         open the links
  python agent/check_listings.py --apply FILE         edit files on disk
  python agent/check_listings.py --notify RECEIPTS --warnings-from FILE
                                                      after the push
  python agent/check_listings.py --receipts RECEIPTS  record what was sent

When too many links fail to connect, those failures are ignored for the
day and reported as a warning (link_probe.discard_outages).

It writes only companies.js and state/link_checks.json.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from _console import use_utf8_stdout
from link_probe import DEAD, LINKEDIN, OK, UNKNOWN, Probe, discard_outages, probe_all
from notify import NotifyError, closure_messages, send_text
from publish import PublishError, set_closed, validate_js_syntax
from read_companies import ReadCompaniesError, read_companies
from state import LINK_CHECKS_PATH, StateError, load_link_checks, save_link_checks

use_utf8_stdout()

RIYADH = timezone(timedelta(hours=3))
COMPANIES_JS_PATH = "src/data/companies.js"
DAILY_LIMIT = 15
MAX_AGE_DAYS = 30
CHECKS_NEEDED = 2
PROTECTED_DAYS = 30  # after an Undo


@dataclass
class Closure:
    link: str
    id: str
    name: str
    kind: str  # "deadline" | "dead" | "age"
    reason: str
    age_days: int | None


@dataclass
class Plan:
    closures: list[Closure]
    over_limit: list[Closure]  # due, but the daily limit is used up
    second_check: list[Closure]  # would close if a later day agrees
    checks: dict[str, dict]


def listing_id(link: str) -> str:
    """Short, stable id for Telegram buttons (64-byte limit)."""
    return hashlib.sha256(link.encode("utf-8")).hexdigest()[:12]


def fingerprint(card: dict) -> str:
    return hashlib.sha256(json.dumps(card, sort_keys=True).encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------- dates


def _deadline(card: dict) -> datetime | None:
    """Same reading as src/utils/status.js: an unreadable deadline is no
    deadline, and without a time the whole day still counts."""
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", card.get("deadline") or "")
    if not match:
        return None
    try:
        day = date(*map(int, match.groups()))
        clock = time.fromisoformat(card["deadlineTime"]) if card.get("deadlineTime") else time(23, 59, 59)
    except ValueError:
        return None
    return datetime.combine(day, clock, RIYADH)


def deadline_passed(card: dict, now: datetime) -> bool:
    deadline = _deadline(card)
    return deadline is not None and deadline < now


def _day(value: str | None) -> date | None:
    try:
        parsed = datetime.fromisoformat(value) if value else None
    except ValueError:
        return None
    if parsed is None:
        return None
    return (parsed.astimezone(RIYADH) if parsed.tzinfo else parsed).date()


# ---------------------------------------------------------- deciding


def reopen_entry(entry: dict, today: date) -> None:
    """Forget the close and leave the listing alone for a while."""
    for key in ("closed", "dead_dates", "dead_detail", "unknown_dates"):
        entry.pop(key, None)
    entry["protected_until"] = (today + timedelta(days=PROTECTED_DAYS)).isoformat()


def _record(entry: dict, result: Probe, today: str) -> None:
    entry.setdefault("first_checked", today)
    entry["last_checked"] = today
    entry["result"], entry["detail"] = result.status, result.detail
    if result.status == DEAD:
        entry["dead_detail"] = result.detail
    if result.status == OK:
        for key in ("dead_dates", "dead_detail", "unknown_dates"):
            entry.pop(key, None)
    elif result.status in (DEAD, UNKNOWN):
        # Only the first and the latest day matter. A dead day survives a
        # later "unknown": being blocked doesn't mean the page came back.
        key = f"{result.status}_dates"
        entry[key] = sorted({*entry.get(key, [])[:1], today})


def plan_day(
    cards: list[dict],
    checks: dict[str, dict],
    results: dict[str, Probe],
    now: datetime,
    fingerprints: dict[str, str] | None = None,
    limit: int = DAILY_LIMIT,
) -> Plan:
    """Decide what to close today. Pure: returns updated copies.

    `fingerprints` are the cards as they were when the links were opened.
    A card that changed since (an approval landed meanwhile) is only
    recorded, and judged again tomorrow."""
    today = now.date()
    links = {card["applicationLink"] for card in cards}
    checks = {link: copy.deepcopy(entry) for link, entry in checks.items() if link in links}
    closures, due, second_check = [], [], []
    used = sum(
        1
        for entry in checks.values()
        if entry.get("closed", {}).get("on") == today.isoformat() and entry["closed"]["kind"] != "deadline"
    )

    for card in cards:
        link = card["applicationLink"]
        if card.get("isClosed"):
            continue
        entry = checks.get(link)
        if entry and "closed" in entry:  # reopened by hand in companies.js
            reopen_entry(entry, today)
        added = _day(card.get("addedAt"))

        def closure(kind: str, reason: str, since: date | None) -> Closure:
            age = max((today - since).days, 0) if since else None
            return Closure(link, listing_id(link), card["name"], kind, reason, age)

        if deadline_passed(card, now):
            entry = checks.setdefault(link, {"id": listing_id(link)})
            closures.append(closure("deadline", f"Deadline passed ({card['deadline']})", added))
            continue

        result = results.get(link)
        if result is None:
            continue
        entry = checks.setdefault(link, {"id": listing_id(link)})
        _record(entry, result, today.isoformat())
        if today.isoformat() < entry.get("protected_until", ""):
            continue
        if fingerprints is not None and fingerprints.get(link) != fingerprint(card):
            continue

        since = added or date.fromisoformat(entry["first_checked"])
        old = _deadline(card) is None and (today - since).days >= MAX_AGE_DAYS
        if result.status == DEAD:
            confirmed = len(entry["dead_dates"]) >= CHECKS_NEEDED
            (due if confirmed else second_check).append(closure("dead", result.detail, since))
        elif old and result.status == LINKEDIN:
            due.append(closure("age", "LinkedIn listing with no deadline, over 30 days old", since))
        elif old and result.status == UNKNOWN:
            item = closure("age", f"Link can't be checked ({result.detail}), no deadline, over 30 days old", since)
            confirmed = len(entry["unknown_dates"]) >= CHECKS_NEEDED
            (due if confirmed else second_check).append(item)
        elif entry.get("dead_dates"):  # seen dead before, unreadable today
            second_check.append(closure("dead", entry["dead_detail"], since))

    due.sort(key=lambda item: -(item.age_days or 0))
    room = max(limit - used, 0)
    closures += due[:room]
    for item in closures:
        checks[item.link]["closed"] = {
            "on": today.isoformat(),
            "kind": item.kind,
            "reason": item.reason,
            "age_days": item.age_days,
            "notified": False,
        }
    return Plan(closures, due[room:], second_check, checks)


# ------------------------------------------------------ files on disk


def write_closures(closures: list[Closure], path: str | Path) -> None:
    """Hide the listings, then re-read the result and prove that nothing
    except isClosed changed before the file is replaced."""
    if not closures:
        return
    path = Path(path)
    before = read_companies(path)
    source = path.read_text(encoding="utf-8")
    for item in closures:
        source = set_closed(source, item.link, True)
    validate_js_syntax(source)
    closed = {item.link for item in closures}
    expected = [{**card, "isClosed": True} if card["applicationLink"] in closed else card for card in before]
    replace_checked(path, source, expected)


def replace_checked(path: Path, source: str, expected: list[dict]) -> None:
    """Write `source`, but restore the old file if it doesn't read back
    as exactly `expected`."""
    original = path.read_bytes()
    path.write_text(source, encoding="utf-8")
    try:
        if read_companies(path) != expected:
            raise PublishError("editing companies.js changed more than isClosed -- nothing was saved")
    except Exception:
        path.write_bytes(original)
        raise


def run_probes(cards: list[dict], now: datetime, probe_all_fn=probe_all) -> dict:
    """Open every listing that is still running. JSON-ready."""
    open_cards = [card for card in cards if not card.get("isClosed") and not deadline_passed(card, now)]
    results, warnings = discard_outages(probe_all_fn([card["applicationLink"] for card in open_cards]))
    return {
        "warnings": warnings,
        "results": {link: asdict(result) for link, result in results.items()},
        "fingerprints": {card["applicationLink"]: fingerprint(card) for card in open_cards},
    }


def plan_from(probes: dict, cards: list[dict], checks: dict, now: datetime) -> Plan:
    results = {link: Probe(**value) for link, value in probes["results"].items()}
    return plan_day(cards, checks, results, now, probes["fingerprints"])


def reopen_after_update(
    source: str, link: str, changes: dict, checks: dict[str, dict], now: datetime
) -> tuple[str, bool]:
    """Called when Abood approves a newer post for a published listing.
    Reopens it if the daily check had closed it. Listings closed by hand
    stay closed, and so does one whose deadline is still in the past."""
    entry = checks.get(link)
    if not entry or "closed" not in entry:
        return source, False
    new_deadline = {"deadline": changes.get("deadline")}
    if entry["closed"]["kind"] == "deadline" and not _deadline(new_deadline):
        return source, False
    if deadline_passed(new_deadline, now):
        return source, False
    reopen_entry(entry, now.date())
    return set_closed(source, link, False), True


# ---------------------------------------------------------- Telegram


def unsent_closures(checks: dict[str, dict], cards: list[dict]) -> tuple[list[dict], list[str]]:
    """(closes to list with an Undo button, ids closed by deadline) that
    Telegram has not been told about yet, including any left over from a
    day when Telegram was down."""
    names = {card["applicationLink"]: card["name"] for card in cards}
    listed, deadline_ids = [], []
    for link, entry in checks.items():
        closed = entry.get("closed")
        if not closed or closed.get("notified") or link not in names:
            continue
        if closed["kind"] == "deadline":
            deadline_ids.append(entry["id"])
        else:
            listed.append(
                {"id": entry["id"], "name": names[link], "link": link,
                 "reason": closed["reason"], "age_days": closed["age_days"]}
            )
    listed.sort(key=lambda item: -(item["age_days"] or 0))
    return listed, deadline_ids


def notify_closures(
    checks: dict, cards: list[dict], receipts_path: str | Path, send_fn=send_text, warnings: list[str] = ()
) -> int:
    """Send the summary. Receipts are saved after every message, so a
    failure halfway never repeats the messages that did arrive."""
    listed, deadline_ids = unsent_closures(checks, cards)
    sent: list[str] = []
    messages = closure_messages(listed, len(deadline_ids), warnings)
    for index, message in enumerate(messages):
        send_fn(message["text"], message["keyboard"])
        sent += message["ids"] + (deadline_ids if index == 0 else [])
        Path(receipts_path).write_text(json.dumps(sent), encoding="utf-8")
    return len(messages)


def mark_notified(checks: dict[str, dict], ids: list[str]) -> None:
    for entry in checks.values():
        if entry.get("id") in ids and "closed" in entry:
            entry["closed"]["notified"] = True


# --------------------------------------------------------------- cli


def _print_group(title: str, items: list[Closure]) -> None:
    print(f"\n{title}: {len(items)}")
    for item in items:
        age = "age unknown" if item.age_days is None else f"{item.age_days} days old"
        print(f"  - {item.name}\n      {item.link}\n      {item.reason} | {age}")


def print_plan(plan: Plan) -> None:
    _print_group("Deadline passed (not counted in the limit)", [c for c in plan.closures if c.kind == "deadline"])
    _print_group(f"Closing today (limit {DAILY_LIMIT})", [c for c in plan.closures if c.kind != "deadline"])
    _print_group("Due, waiting for a later day because of the limit", plan.over_limit)
    _print_group("Waiting for a second check on another day", plan.second_check)
    counts: dict[str, int] = {}
    for entry in plan.checks.values():
        if "result" in entry:
            counts[entry["result"]] = counts.get(entry["result"], 0) + 1
    print("\nLinks checked: " + (", ".join(f"{n} {name}" for name, n in sorted(counts.items())) or "none"))


def print_warnings(warnings: list[str]) -> None:
    for warning in warnings:
        # "::warning::" also puts it on the GitHub run's summary page.
        print(("::warning::" if os.environ.get("GITHUB_ACTIONS") else "WARNING: ") + warning)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hide opportunities that are over.")
    stage = parser.add_mutually_exclusive_group(required=True)
    stage.add_argument("--dry-run", action="store_true", help="open the links and print the plan; write nothing")
    stage.add_argument("--probe", metavar="FILE", help="open the links and save what they answered")
    stage.add_argument("--apply", metavar="FILE", help="close listings on disk, using saved answers")
    stage.add_argument("--notify", metavar="RECEIPTS", help="send the Telegram summary")
    stage.add_argument("--receipts", metavar="RECEIPTS", help="record which closes were announced")
    parser.add_argument("--warnings-from", metavar="FILE", help="with --notify: the --probe file, for its warnings")
    parser.add_argument("--companies", default=COMPANIES_JS_PATH)
    parser.add_argument("--checks", default=LINK_CHECKS_PATH)
    args = parser.parse_args(argv)
    now = datetime.now(RIYADH)

    try:
        cards, checks = read_companies(args.companies), load_link_checks(args.checks)
        if args.dry_run:
            probes = run_probes(cards, now)
            print_plan(plan_from(probes, cards, checks, now))
            print_warnings(probes["warnings"])
            print("\nDry run: nothing was changed or sent.")
        elif args.probe:
            probes = run_probes(cards, now)
            Path(args.probe).write_text(json.dumps(probes, ensure_ascii=False), encoding="utf-8")
            print_warnings(probes["warnings"])
        elif args.apply:
            plan = plan_from(json.loads(Path(args.apply).read_text(encoding="utf-8")), cards, checks, now)
            write_closures(plan.closures, args.companies)
            save_link_checks(plan.checks, args.checks)
            print_plan(plan)
        elif args.notify:
            warnings = []
            if args.warnings_from:
                warnings = json.loads(Path(args.warnings_from).read_text(encoding="utf-8"))["warnings"]
            print(f"Sent {notify_closures(checks, cards, args.notify, warnings=warnings)} message(s).")
        else:
            mark_notified(checks, json.loads(Path(args.receipts).read_text(encoding="utf-8")))
            save_link_checks(checks, args.checks)
    except (PublishError, ReadCompaniesError, StateError, NotifyError, OSError, ValueError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
