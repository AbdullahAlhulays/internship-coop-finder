#!/usr/bin/env python3
"""Offline tests for check_listings.py, undo_close.py and the summary
message. Temp files and stubs only: no network, no Telegram, no real
site or state files.

Run with:
    python test_check_listings.py
"""

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _console import use_utf8_stdout
from check_listings import (
    DAILY_LIMIT,
    PublishError,
    deadline_passed,
    listing_id,
    mark_notified,
    notify_closures,
    plan_day,
    plan_from,
    reopen_after_update,
    replace_checked,
    run_probes,
    unsent_closures,
    write_closures,
)
from link_probe import DEAD, LINKEDIN, OK, UNKNOWN, Probe
from notify import NotifyError, closure_messages, send_text
from publish import set_closed
from read_companies import read_companies
from state import StateError, load_link_checks, save_link_checks
from undo_close import MESSAGES, send_outcome, undo_close

use_utf8_stdout()

results: list[bool] = []


def check(label: str, condition: bool) -> None:
    mark = "pass" if condition else "FAIL"
    print(f"  [{mark}] {label}")
    results.append(condition)


def check_raises(label: str, exc_type, fn) -> None:
    try:
        fn()
        check(label, False)
    except exc_type:
        check(label, True)


RIYADH = timezone(timedelta(hours=3))
NOW = datetime(2026, 12, 31, 6, 43, tzinfo=RIYADH)
LINK = "https://a.com/jobs/1"


def card(link=LINK, days_old=5, **extra):
    base = {"name": f"Co {link[-6:]}", "applicationLink": link}
    if days_old is not None:
        base["addedAt"] = (NOW - timedelta(days=days_old)).isoformat()
    return {**base, **extra}


def day(cards, checks, answer, offset=0, **kwargs):
    """One daily run where every link gives the same answer."""
    now = NOW + timedelta(days=offset)
    return plan_day(cards, checks, {c["applicationLink"]: answer for c in cards}, now, **kwargs)


GONE = Probe(DEAD, "Page not found (404)")
UP = Probe(OK, "Page is up")
BLOCKED = Probe(UNKNOWN, "Site answered 403")
LI = Probe(LINKEDIN, "")

print("deadlines")
check("yesterday has passed", deadline_passed({"deadline": "2026-12-30"}, NOW))
check("today has not passed", not deadline_passed({"deadline": "2026-12-31"}, NOW))
check("deadlineTime is respected", deadline_passed({"deadline": "2026-12-31", "deadlineTime": "06:00"}, NOW))
check("an unreadable deadline is no deadline", not deadline_passed({"deadline": "soon"}, NOW))
late = [card(f"https://a.com/{i}", deadline="2026-12-24") for i in range(40)]
plan = plan_day(late, {}, {}, NOW)
check("all passed deadlines close at once, over the limit", len(plan.closures) == 40)
check("they need no link check", all(c.kind == "deadline" for c in plan.closures))
mixed = late + [card(f"https://www.linkedin.com/{i}", days_old=40 + i) for i in range(20)]
plan = day(mixed, {}, LI)
others = [c for c in plan.closures if c.kind != "deadline"]
check("deadline closes don't use up the daily limit", len(others) == DAILY_LIMIT and len(plan.closures) == 40 + DAILY_LIMIT)
check("oldest close first", [c.age_days for c in others] == list(range(59, 44, -1)))
check("the rest wait for another day", len(plan.over_limit) == 5)

print("\ndead links need two different days")
one = [card()]
first = day(one, {}, GONE)
check("first dead check closes nothing", not first.closures and len(first.second_check) == 1)
check("a second check on the same day closes nothing", not day(one, first.checks, GONE).closures)
second = day(one, first.checks, GONE, 1)
check("a second day closes it, with the reason", [c.reason for c in second.closures] == ["Page not found (404)"])
back = day(one, first.checks, UP, 1)
check("an ok in between starts over", not day(one, back.checks, GONE, 2).closures)
blocked = day(one, first.checks, BLOCKED, 1)
check("unknown in between closes nothing", not blocked.closures)
check("...but doesn't erase the first dead check", len(day(one, blocked.checks, GONE, 2).closures) == 1)

print("\n30-day rule")
check("LinkedIn at 29 days stays", not day([card(days_old=29)], {}, LI).closures)
check("LinkedIn at 30 days closes on the first check", len(day([card(days_old=30)], {}, LI).closures) == 1)
check("LinkedIn with a future deadline stays", not day([card(days_old=90, deadline="2027-02-01")], {}, LI).closures)
check("a page that is up never ages out", not day([card(days_old=400)], {}, UP).closures)
old = [card(days_old=40)]
first = day(old, {}, BLOCKED)
check("one blocked check closes nothing", not first.closures and len(first.second_check) == 1)
check("blocked on a second day closes after 30 days", day(old, first.checks, BLOCKED, 1).closures[0].kind == "age")
check("blocked but recent stays", not day([card(days_old=3)], day([card(days_old=2)], {}, BLOCKED).checks, BLOCKED, 1).closures)
undated = [card(days_old=None)]
first = day(undated, {}, LI)
check("no addedAt: counts from the first check", not first.closures and not day(undated, first.checks, LI, 29).closures)
check("no addedAt: closes 30 days after it", len(day(undated, first.checks, LI, 30).closures) == 1)

print("\nother safeguards")
check("a closed listing is ignored", not day([card(isClosed=True)], {}, GONE).checks)
many = [card(f"https://b.com/{i}", days_old=50) for i in range(20)]
ran = day(many, {}, LI)
rest = [{**c, "isClosed": True} if ran.checks[c["applicationLink"]].get("closed") else c for c in many]
check("a second run on the same day keeps to the limit", not day(rest, ran.checks, LI).closures)
check("the next day continues", len(day(rest, ran.checks, LI, 1).closures) == 5)
check("history of removed listings is dropped", day(one, {"https://gone.com": {"id": "x"}}, UP).checks.keys() == {LINK})
check("inputs are not modified", "closed" not in first.checks[LINK] and first.checks[LINK]["first_checked"] == "2026-12-31")
by_hand = {LINK: {"id": listing_id(LINK), "closed": {"on": "2026-12-30", "kind": "age"}}}
reopened = day(old, by_hand, LI)
check("a listing reopened by hand is left alone", not reopened.closures and reopened.checks[LINK]["protected_until"] == "2027-01-30")

probes = json.loads(json.dumps(run_probes(old, NOW, lambda links: {link: LI for link in links})))
check("saved answers survive JSON", len(plan_from(probes, old, {}, NOW).closures) == 1)
edited = [{**old[0], "location": "Jeddah"}]
check("a listing edited after the check is not closed", not plan_from(probes, edited, {}, NOW).closures)
check("only running listings are opened", run_probes([card(isClosed=True), late[0]], NOW, lambda links: dict.fromkeys(links, UP))["results"] == {})

down = Probe(UNKNOWN, "Timed out", failed=True)
outage = run_probes(old, NOW, lambda links: {link: down for link in links})
recorded = plan_from(outage, old, first.checks, NOW)
check("during an outage a failure is not recorded", "unknown_dates" not in recorded.checks.get(LINK, {}))
check("...and a warning is kept", len(outage["warnings"]) == 1)

print("\nfiles")
LONG = "https://a.com/coop"
SOURCE = """const companyRecords = [
  {
    name: "First",
    applicationLink: "https://a.com/coop",
    description: {"en": "Apply {here}: https://a.com/coop", "ar": "التقديم https://a.com/coop"},
    addedAt: "2026-10-01T00:00:00+03:00",
  },
  {
    name: "Second",
    applicationLink: "https://a.com/coop/training",
    isClosed: true,
    addedAt: "2026-10-01T00:00:00+03:00",
  },];

export const companies = companyRecords.map((company) => company);
"""
hidden = set_closed(SOURCE, LONG, True)
check("a link repeated in the description still matches one card", hidden.count("isClosed: true") == 2)
check("only one line is added", hidden.replace('coop",\n    isClosed: true,', 'coop",', 1) == SOURCE)
check("closing twice changes nothing more", set_closed(hidden, LONG, True) == hidden)
check("reopening restores the exact file", set_closed(hidden, LONG, False) == SOURCE)
check_raises("an unknown link is refused", PublishError, lambda: set_closed(SOURCE, "https://a.com", True))

with tempfile.TemporaryDirectory() as tmp:
    site, state = Path(tmp) / "companies.js", Path(tmp) / "state" / "link_checks.json"
    site.write_text(SOURCE, encoding="utf-8")
    cards = read_companies(site)
    plan = day(cards, {}, LI)
    write_closures(plan.closures, site)
    save_link_checks(plan.checks, state)
    after = read_companies(site)
    check("the listing is hidden, not deleted", len(after) == 2 and after[0]["isClosed"] is True)
    check("links are untouched", [c["applicationLink"] for c in after] == [c["applicationLink"] for c in cards])
    saved = site.read_bytes()
    check_raises(
        "an edit that would change anything else is refused",
        PublishError,
        lambda: replace_checked(site, SOURCE.replace("Second", "Other"), after),
    )
    check("...and the file is put back", site.read_bytes() == saved)

    print("\nTelegram summary")
    sent = []
    checks = load_link_checks(state)
    receipts = Path(tmp) / "receipts.json"
    count = notify_closures(checks, after, receipts, lambda text, keyboard: sent.append((text, keyboard)))
    button = sent[0][1]["inline_keyboard"][0][0]
    check("one message, one Undo button", count == 1 and len(sent[0][1]["inline_keyboard"]) == 1)
    check("the button carries only the short id", button["callback_data"] == f"reopen:{listing_id(LONG)}")
    check("company, reason and age are shown", all(part in sent[0][0] for part in ("First", "LinkedIn", "91 days old")))
    mark_notified(checks, json.loads(receipts.read_text(encoding="utf-8")))
    check("nothing is announced twice", unsent_closures(checks, after) == ([], []))

    print("\nUndo")
    soon = NOW + timedelta(hours=1)
    outcome = undo_close(listing_id(LONG), soon, site, state)
    check("reopens the listing", outcome == {"status": "reopened", "name": "First"})
    check("the site file is back to how it was", site.read_text(encoding="utf-8") == SOURCE)
    check("a second tap is harmless", undo_close(listing_id(LONG), soon, site, state)["status"] == "already_open")
    check("an unknown id is reported", undo_close("0" * 12, soon, site, state)["status"] == "not_found")
    check_raises("a malformed id is refused", StateError, lambda: undo_close("../x", soon, site, state))
    checks, cards = load_link_checks(state), read_companies(site)
    check("no automatic close for 30 days", not day(cards, checks, LI, 29).closures)
    check("then the rules apply again", len(day(cards, checks, LI, 30).closures) == 1)
    dated = [{**cards[0], "deadline": "2027-01-02"}]
    check("a passed deadline still closes it", day(dated, checks, LI, 5).closures[0].kind == "deadline")
    site.write_text(set_closed(SOURCE, LONG, True), encoding="utf-8")
    check("a listing closed by hand stays closed", undo_close(listing_id(LONG), soon, site, state)["status"] == "closed_by_hand")

print("\nsummary message")
listed = [{"id": listing_id(str(i)), "name": "شركة <b>" + "x" * 90, "link": "https://a.com/?a=1&b=2" + "y" * 380,
           "reason": "r" * 300, "age_days": 40} for i in range(20)]
messages = closure_messages(listed, 33)
check("long lists are split", [len(m["ids"]) for m in messages] == [15, 5])
check("deadlines are one line, once", sum("33 listings closed because the deadline passed." in m["text"] for m in messages) == 1)
check("names are escaped", "<b>x" not in messages[0]["text"] and "&lt;b&gt;" in messages[0]["text"])
visible = messages[0]["text"].split("</b>", 1)[1]
visible = "".join(part.split(">", 1)[-1] for part in visible.split("<"))
check("visible text fits in one Telegram message", len(visible) < 4096)
buttons = [row[0]["callback_data"] for m in messages for row in m["keyboard"]["inline_keyboard"]]
check("button data fits in 64 bytes", max(len(b.encode()) for b in buttons) <= 64 and len(set(buttons)) == 20)
only_deadlines = closure_messages([], 1)
check("deadlines only: one line, no buttons", only_deadlines[0]["keyboard"] is None and "1 listing closed" in only_deadlines[0]["text"])
check("nothing closed: no message", closure_messages([], 0) == [])
warned = closure_messages([], 0, ["Google Forms: 9 of 13 <down>"])
check("a warning is sent even when nothing closed", len(warned) == 1 and "⚠️ Google Forms: 9 of 13 &lt;down&gt;" in warned[0]["text"])

workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "check-listings.yml").read_text(encoding="utf-8")
steps = workflow.split("      - name: ")[1:]
writing = [s for s in steps if "--probe" in s or "--apply" in s or "--notify" in s or "--receipts" in s]
check("the schedule is a dry run unless CHECKER_MODE is live", "DRY_RUN: ${{ vars.CHECKER_MODE != 'live' ||" in workflow)
check("every step that writes or sends is off in a dry run", len(writing) == 4 and all("if: env.DRY_RUN != 'true'" in s for s in writing))

payloads = []


def transport(url, payload):
    payloads.append(payload)
    return {"ok": True}


send_text("hi", None, transport, "t", "1")
send_text("hi", messages[1]["keyboard"], transport, "t", "1")
check("buttons are sent only when there are any", "reply_markup" not in payloads[0] and "reply_markup" in payloads[1])

with tempfile.TemporaryDirectory() as tmp:
    links = [f"https://c.com/{i}" for i in range(20)]
    checks = {
        link: {"id": listing_id(link), "closed": {"kind": "age", "reason": "r", "age_days": 31, "notified": False}}
        for link in links
    }
    calls = []

    def second_fails(text, keyboard):
        calls.append(text)
        if len(calls) == 2:
            raise NotifyError("down")

    receipts = Path(tmp) / "r.json"
    cards = [card(link) for link in links]
    check_raises("a Telegram failure is reported", NotifyError, lambda: notify_closures(checks, cards, receipts, second_fails))
    mark_notified(checks, json.loads(receipts.read_text(encoding="utf-8")))
    check("only what didn't arrive is sent again", len(unsent_closures(checks, cards)[0]) == 5)

print("\napproving a newer post for a listing the check closed")


def closed_entry(kind):
    return {LONG: {"id": listing_id(LONG), "closed": {"on": "2026-12-30", "kind": kind}}}


source, done = reopen_after_update(hidden, LONG, {"location": "Riyadh"}, closed_entry("dead"), NOW)
check("dead or old: reopened", done and source == SOURCE)
check("deadline, no new one: stays closed", not reopen_after_update(hidden, LONG, {}, closed_entry("deadline"), NOW)[1])
check("deadline, new one passed: stays closed", not reopen_after_update(hidden, LONG, {"deadline": "2026-12-30"}, closed_entry("deadline"), NOW)[1])
check("deadline extended: reopened", reopen_after_update(hidden, LONG, {"deadline": "2027-01-30"}, closed_entry("deadline"), NOW)[1])
check("closed by hand: stays closed", not reopen_after_update(hidden, LONG, {"deadline": "2027-01-30"}, {}, NOW)[1])

outcomes = []
for status in MESSAGES:
    send_outcome({"status": status, "name": "A & B"}, outcomes.append)
check("every Undo outcome has an escaped message", len(outcomes) == 6 and all("A &amp; B" in text for text in outcomes))

passed, total = sum(results), len(results)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    raise SystemExit(1)
