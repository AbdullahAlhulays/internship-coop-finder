#!/usr/bin/env python3
"""Offline tests for add_listings.py. Every web page is a stand-in.

Run: python test_add_listings.py
"""

import contextlib
import io
import json
import tempfile
from datetime import datetime
from pathlib import Path

from _console import use_utf8_stdout
from add_listings import ADDED, CLOSED, LISTINGS_PATH, ON_SITE, RIYADH, UNSURE, add_listings, as_table, check_link, main
from link_probe import DEAD, OK, UNKNOWN, Page, Probe
from sort_listing import FIELDS
from storage import read_records

use_utf8_stdout()
results: list[bool] = []
ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2027, 1, 2, 9, 30, tzinfo=RIYADH)


def check(label: str, condition: bool) -> None:
    print(f"  [{'pass' if condition else 'FAIL'}] {label}")
    results.append(bool(condition))


def card(link: str, **more) -> dict:
    return {"name": "شركة | Co", "applicationLink": link, "program": "tamheer", "fields": ["hr"], "roles": ["HR | Trainee"], "description": {"en": "a", "ar": "ب"}, **more}


def answers(**by_word):
    """A link check that answers by the last word of the link, and what it was asked."""
    asked = []

    def probe(link, retry=True):
        asked.append(link)
        return by_word[link.rsplit("/", 1)[1]]

    probe.asked = asked
    return probe


SOURCE = """export const companies = [
  {
    name: "Old",
    applicationLink: "https://a.com/old",
    addedAt: "2026-12-01T00:00:00+03:00",
  },
];
"""
UP, GONE, BLOCKED = Probe(OK, "Page is up"), Probe(DEAD, "Page not found (404)"), Probe(UNKNOWN, "Site answered 403")

print("each link is opened right before adding")
URL = "https://jobs.example.com/jobs/12-hr-trainee"


def look(body: str, status: int = 200):
    calls = []

    def fetch(session, url):
        calls.append(url)
        return Page(status, url, body.encode())

    return check_link(URL, fetch=fetch, is_public=lambda url: True), calls


answer, calls = look("<h1>HR Trainee - Tamheer Program</h1><p>Apply now</p>")
check("an open Tamheer page passes, and is fetched once", answer.status == OK and len(calls) == 1)
check("Arabic counts too", look("<h1>متدرب تمهير</h1>")[0].status == OK)
check("a page that doesn't say Tamheer isn't confirmed", look("<h1>HR Manager</h1>")[0].status == UNKNOWN)
for notice in ("This position is no longer active", "Sorry, this job has expired", "This job is no longer available."):
    check(f"closed: {notice}", look(f"<h1>Tamheer trainee</h1><p>{notice}</p>")[0].status == DEAD)
check("a removed page is closed", look("Tamheer", 410)[0].status == DEAD)
check("a blocked page isn't confirmed", look("Tamheer", 403)[0].status == UNKNOWN)

print("only open, new listings are added")
listings = [card("https://a.com/old"), card("https://b.com/up"), card("https://c.com/gone"), card("https://d.com/blocked")]
probe = answers(up=UP, gone=GONE, blocked=BLOCKED)
source, outcomes = add_listings(SOURCE, listings, NOW, probe)
check("closed, unconfirmed and known ones are skipped", [o[0] for o in outcomes] == [ON_SITE, ADDED, CLOSED, UNSURE])
check("a listing already on the site isn't even opened", "https://a.com/old" not in probe.asked)
cards = read_records(source)
check("the card is saved exactly, with today's time", cards[1] == {**listings[1], "addedAt": "2027-01-02T09:30:00+03:00"} and len(cards) == 2)
check("the old card is untouched", cards[0] == read_records(SOURCE)[0])
again, outcomes = add_listings(source, listings, NOW, answers(up=UP, gone=GONE, blocked=UP))
check("running again adds only what was missing", [o[0] for o in outcomes] == [ON_SITE, ON_SITE, CLOSED, ADDED] and len(read_records(again)) == 3)
check("nothing open changes nothing", add_listings(SOURCE, listings[2:3], NOW, probe)[0] == SOURCE)
check("a name can't break the table", "| شركة / Co | HR / Trainee | Skipped: closed (Page not found (404)) |" in as_table([(CLOSED, listings[1], GONE.detail)], True))

print("the sorted listings come first")
with tempfile.TemporaryDirectory() as folder:
    companies, chosen, sorted_ = (Path(folder) / name for name in ("companies.js", "listings.json", "sorted.json"))
    chosen.write_text(json.dumps(listings[1:2]), encoding="utf-8")
    sorted_.write_text(json.dumps({"https://a.com/old": {"fields": ["tech"], "roles": [], "all_majors": False, "program": "internship_coop"}}), encoding="utf-8")
    paths = ["--companies", str(companies), "--listings", str(chosen), "--sorted", str(sorted_)]

    def go(text: str, *more) -> tuple[int, str]:
        companies.write_text(text, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = main([*paths, *more], check=answers(up=UP))
        return code, companies.read_text(encoding="utf-8")

    loaded = SOURCE.replace('    addedAt', '    fields: ["tech"],\n    addedAt')
    check("it refuses before they are loaded, and changes nothing", go(SOURCE, "--save") == (1, SOURCE))
    code, text = go(loaded, "--save")
    check("it adds after they are loaded", code == 0 and len(read_records(text)) == 2)
    check("without --save nothing is written", go(loaded) == (0, loaded))

print("the prepared listings")
prepared = json.loads((ROOT / LISTINGS_PATH).read_text(encoding="utf-8"))
links = [item["applicationLink"] for item in prepared]
check("11 listings with different links", len(prepared) == len(set(links)) == 11)
check("only Tamheer, with known fields", all(item["program"] == "tamheer" and item["fields"] and set(item["fields"]) <= set(FIELDS) for item in prepared))
check("no deadline and no logo", not any({"deadline", "logo"} & set(item) for item in prepared))
check("both languages name Tamheer", all("Tamheer" in item["description"]["en"] and "تمهير" in item["description"]["ar"] for item in prepared))
check("the company's own or hiring page, never a listing site", not any(site in link for link in links for site in ("linkedin", "darbak", "3atabah", "careersksa", "t.me")))
workflow = (ROOT / ".github/workflows/storage.yml").read_text(encoding="utf-8")
check("the Storage button saves them", workflow.count("add the Tamheer listings (after the sorted ones)") == 2 and "agent/add_listings.py --save" in workflow)

print(f"\n{sum(results)}/{len(results)} passed")
raise SystemExit(0 if all(results) else 1)
