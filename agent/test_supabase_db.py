#!/usr/bin/env python3
"""The database's rules, tested on a LOCAL Supabase only: what visitors can
and can't do, and that jobs saving at the same time never lose anything.

Skipped unless SUPABASE_URL, SUPABASE_SECRET_KEY and PUBLISHABLE_KEY point
to a local stack (see docs/SUPABASE.md). It wipes the data there.

Run: python agent/test_supabase_db.py
"""

from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import requests

import storage
from storage import Conflict, StorageError, rpc

URL = os.environ.get("SUPABASE_URL", "")
if urlsplit(URL).hostname not in ("127.0.0.1", "localhost"):
    print("SKIPPED: needs a local Supabase")
    raise SystemExit(0)

ANON = {"apikey": os.environ["PUBLISHABLE_KEY"]}
SECRET = {"apikey": os.environ["SUPABASE_SECRET_KEY"]}
REST = f"{URL}/rest/v1"
passed = failed = 0


def check(label: str, condition: bool) -> None:
    global passed, failed
    print(f"{'PASS' if condition else 'FAIL'}  {label}")
    passed, failed = passed + bool(condition), failed + (not condition)


def raises(error, fn, *args, **kwargs) -> bool:
    try:
        fn(*args, **kwargs)
    except error:
        return True
    return False


def card(n: int, **extra) -> dict:
    return {"name": f"Company {n}", "applicationLink": f"https://example.com/{n}", **extra}


def snapshot() -> dict:
    return rpc("bot_snapshot")


def writer(value: str) -> None:
    requests.patch(f"{REST}/bot_settings?id=is.true", json={"writer": value}, headers=SECRET).raise_for_status()


DATA = {
    "listings": [
        card(1, deadline="2027-01-31", addedAt="2026-12-01T00:00:00+03:00", requiresLetter=False),
        card(2, isClosed=True, logo={"domain": "a.com", "file": "a.png"}, addedAt="2026-11-30T21:00:00.000Z"),
        card(3, description={"en": "x", "ar": "س"}, pageSlug="three"),
    ],
    "pending": {"CH:1": {"extracted": {"company": "Private"}}, "CH:2": {"extracted": {}}},
    "link_checks": {"https://example.com/1": {"id": "0123456789ab", "result": "ok"}},
    "published": {"https://example.com/1": {"channel": "CH", "message_id": 1, "posted_at": "2026-12-01T00:00:00+00:00"}},
    "seen": {"CH": [1, 2, 3]},
}

# ------------------------------------------------- sync, safe to repeat
writer("github")
rpc("bot_sync", payload={**DATA, "listings": [card(99)]}, commit_sha="old", dry_run=False)
before = snapshot()
report = rpc("bot_sync", payload=DATA, commit_sha="new", dry_run=True)
check("a dry run reports what would change", report["listings"] == {"before": 1, "added": 3, "changed": 0, "removed": 1, "after": 3})
check("a dry run changes nothing", snapshot() == before)
preview = rpc("bot_preview_sync", payload=DATA, commit_sha="new")
check("a preview shows what the sync would leave", storage.compare(DATA, preview["result"])[1] == [] and preview["listings"] == report["listings"])
check("a preview changes nothing", snapshot() == before)
rpc("bot_sync", payload=DATA, commit_sha="new", dry_run=False)
first = snapshot()
check("a sync makes both sides equal", storage.compare(DATA, first)[1] == [])
again = rpc("bot_sync", payload=DATA, commit_sha="new", dry_run=False)
check("a second sync changes nothing", all(again[k]["changed"] + again[k]["added"] + again[k]["removed"] == 0 for k in DATA))
check("and leaves versions alone", snapshot() == first)
check("an empty listing file is refused", raises(StorageError, rpc, "bot_sync", payload={**DATA, "listings": []}, commit_sha="x", dry_run=False))
bad = {**DATA, "pending": {}, "listings": [*DATA["listings"], card(4, deadline="not a date")]}
check("a bad value stops the sync", raises(StorageError, rpc, "bot_sync", payload=bad, commit_sha="x", dry_run=False))
check("and nothing of it is saved", snapshot() == first)

row = requests.get(f"{REST}/opportunities?select=expires_at,source&application_link=eq.https://example.com/1", headers=SECRET).json()[0]
check("expires_at is the end of the deadline day in Riyadh", row["expires_at"] == "2027-01-31T20:59:59+00:00")
check("source comes from the publishing history", row["source"]["channel"] == "CH")

# ------------------------------------------------------------- visitors
hidden = f"{REST}/opportunities?application_link=eq.https://example.com/3"
requests.patch(hidden, json={"status": "draft"}, headers=SECRET).raise_for_status()
rows = requests.get(f"{REST}/opportunities?select=application_link,is_closed", headers=ANON).json()
check("visitors read published listings, closed ones too", {r["application_link"][-1] for r in rows} == {"1", "2"})
check("an unpublished listing looks closed in the backup file", snapshot()["listings"][2]["card"].get("isClosed") is True)
requests.patch(hidden, json={"status": "published"}, headers=SECRET).raise_for_status()
for column in ("source", "mirror_card", "version", "company_id", "*"):
    check(f"visitors can't read opportunities.{column}", requests.get(f"{REST}/opportunities?select={column}", headers=ANON).status_code in (401, 403))

state = snapshot()
key_columns = {"pending_cards": "id", "link_checks": "id", "published_posts": "id", "seen_posts": "channel",
               "bot_settings": "id", "companies": "name", "opportunities": "name"}
for table, column in key_columns.items():
    url = f"{REST}/{table}"
    if table != "opportunities":
        response = requests.get(url, headers=ANON)
        check(f"visitors can't read {table}", response.status_code in (401, 403) and "Private" not in response.text)
    everything = f"{url}?{column}=not.is.null"
    value = True if table == "bot_settings" else "x"
    codes = [
        requests.post(url, json={column: value}, headers=ANON).status_code,
        requests.patch(everything, json={column: value}, headers=ANON).status_code,
        requests.delete(everything, headers=ANON).status_code,
    ]
    check(f"visitors can't add, change or delete in {table} {codes}", all(code in (401, 403) for code in codes))
for name, args in {
    "bot_snapshot": {}, "bot_apply": {"changes": {}}, "bot_mirrored": {"cards": []}, "bot_fill_sources": {},
    "bot_sync": {"payload": DATA, "commit_sha": "x", "dry_run": False},
    "bot_set_writer": {"expected": "github", "wanted": "supabase"},
    "bot_put_listing": {"card": card(9), "new_position": 9},
    "bot_preview_sync": {"payload": DATA, "commit_sha": "x"},
    "bot_backup": {},
    "bot_restore": {"backup": {}, "new_writer": "github"},
}.items():
    response = requests.post(f"{REST}/rpc/{name}", json=args, headers=ANON)
    check(f"visitors can't call {name}", response.status_code in (401, 403, 404) and "Private" not in response.text)
check("after all of that nothing changed", snapshot() == state)
check("no key at all gets no more than a visitor", requests.get(f"{REST}/pending_cards?select=id").status_code == 401)

# ------------------------------------------------- only one main storage
check("the bot can't save while GitHub is the main storage", raises(Conflict, rpc, "bot_apply", changes={"seen": {"CH": [9]}}))
rpc("bot_set_writer", expected="github", wanted="supabase")
check("a sync can't overwrite Supabase once it is the main storage", raises(Conflict, rpc, "bot_sync", payload=DATA, commit_sha="x", dry_run=False))
rpc("bot_set_writer", expected="supabase", wanted="switching_back")
check("nothing can be saved while switching back", raises(Conflict, rpc, "bot_apply", changes={"seen": {"CH": [9]}}))
check("nor synced", raises(Conflict, rpc, "bot_sync", payload=DATA, commit_sha="x", dry_run=False))
check("the gate can't jump from an unexpected state", raises(Conflict, rpc, "bot_set_writer", expected="github", wanted="supabase"))
rpc("bot_set_writer", expected="switching_back", wanted="supabase")

# ------------------------------------------------------ saving, collisions
one = {i["card"]["applicationLink"]: i for i in snapshot()["listings"]}["https://example.com/1"]
closed = {"card": {**one["card"], "isClosed": True}, "version": one["version"]}
rpc("bot_apply", changes={"listings": [closed], "pending": {"CH:2": {"record": None, "version": snapshot()["pending"]["CH:2"]["version"]}}, "seen": {"CH": [3, 4], "NEW": [7]}})
now = snapshot()
check("a listing is changed", now["listings"][0]["card"]["isClosed"] is True and now["listings"][0]["version"] == one["version"] + 1)
check("a card is removed", list(now["pending"]) == ["CH:1"])
check("seen posts are added once", now["seen"] == {"CH": [1, 2, 3, 4], "NEW": [7]})
stale = {"listings": [closed], "pending": {"CH:3": {"record": {}, "version": None}}, "seen": {"CH": [55]}}
check("a change based on old data is refused", raises(Conflict, rpc, "bot_apply", changes=stale))
check("and nothing else in that save happens", snapshot() == now)
check("adding a card that already exists is refused", raises(Conflict, rpc, "bot_apply", changes={"pending": {"CH:1": {"record": {}, "version": None}}}))
check("adding a listing that already exists is refused", raises(Conflict, rpc, "bot_apply", changes={"listings": [{"card": card(2), "version": None}]}))
rpc("bot_apply", changes={"listings": [{"card": card(5), "version": None}]})
check("a new listing goes last", snapshot()["listings"][-1]["card"]["name"] == "Company 5")
moved = requests.patch(f"{REST}/opportunities?name=eq.Company 5", json={"application_link": "https://other.com"}, headers=SECRET)
check("a published applicationLink can never change, even with the secret key", moved.status_code >= 400)

# -------------------------------------------- program, fields and roles
sorted_card = card(5, program="tamheer", fields=["tech", "law"], roles=["محلل بيانات", 'A "B"'], allMajors=True)


def five() -> dict:
    return next(i for i in snapshot()["listings"] if i["card"]["name"] == "Company 5")


def five_row() -> dict:
    return requests.get(f"{REST}/opportunities?name=eq.Company 5&select=program,fields,roles,all_majors,majors_specified", headers=ANON).json()[0]


check("an unsorted listing has no new keys", five()["card"] == card(5) and five_row() == {
    "program": "internship_coop", "fields": [], "roles": [], "all_majors": False, "majors_specified": False})
rpc("bot_apply", changes={"listings": [{"card": sorted_card, "version": five()["version"]}]})
check("program, fields and roles come back exactly", five()["card"] == sorted_card)
check("visitors can read them", five_row() == {
    "program": "tamheer", "fields": ["tech", "law"], "roles": ["محلل بيانات", 'A "B"'], "all_majors": True, "majors_specified": True})
check("a field that isn't in the list is refused", raises(StorageError, rpc, "bot_apply", changes={"listings": [
    {"card": card(5, fields=["cooking"]), "version": five()["version"]}]}) and five()["card"] == sorted_card)
rpc("bot_apply", changes={"listings": [{"card": card(5, program="both"), "version": five()["version"]}]})
check("a listing can offer both programs", five()["card"] == card(5, program="both") and five_row()["program"] == "both")
check("but no unknown program", raises(StorageError, rpc, "bot_apply", changes={"listings": [
    {"card": card(5, program="other"), "version": five()["version"]}]}))
rpc("bot_apply", changes={"listings": [{"card": card(5), "version": five()["version"]}]})
check("and they can be cleared", five()["card"] == card(5) and five_row()["majors_specified"] is False)

base = snapshot()["pending"]["CH:1"]["version"]


def save(n: int) -> bool:
    try:
        rpc("bot_apply", changes={"pending": {"CH:1": {"record": {"n": n}, "version": base}}})
        return True
    except Conflict:
        return False


with ThreadPoolExecutor(12) as pool:
    results = list(pool.map(save, range(12)))
check("of 12 saves at the same moment exactly one wins", results.count(True) == 1)
check("and it is the one that was stored", results[snapshot()["pending"]["CH:1"]["record"].get("n", 0)])

# --------------------------------------------------- backup and restore
def tables() -> dict:
    return rpc("bot_backup")["tables"]


def ordered(data: dict) -> dict:
    return {name: sorted(rows, key=str) for name, rows in data.items() if name != "bot_settings"}


requests.patch(f"{REST}/opportunities?name=eq.Company 5", headers=SECRET, json={
    "title": "عنوان", "fields": ["tech", "law"], "roles": ["a"], "all_majors": True, "status": "hidden", "program": "tamheer",
    "description": {"en": None, "ar": "س"}}).raise_for_status()
saved = rpc("bot_backup")
openapi = requests.get(f"{REST}/", headers=SECRET).json()["definitions"]
check("the backup has every table", set(saved["tables"]) == set(openapi))
check("and every column", all(set(rows[0]) == set(openapi[name]["properties"]) for name, rows in saved["tables"].items() if rows))
state = snapshot()
rpc("bot_apply", changes={"listings": [{"card": card(6), "version": None}], "pending": {"CH:1": {"record": None, "version": state["pending"]["CH:1"]["version"]}},
                          "seen": {"CH": [777]}})
requests.patch(f"{REST}/opportunities?name=eq.Company 5", json={"title": "damaged", "status": "published"}, headers=SECRET).raise_for_status()
check("(the data is now different)", ordered(tables()) != ordered(saved["tables"]))
after = rpc("bot_restore", backup=saved, new_writer="supabase")
check("a restore brings back every row and column", ordered(tables()) == ordered(saved["tables"]) == ordered(after["tables"]))
check("the bot sees the same data and versions as before", snapshot() == state)
rpc("bot_apply", changes={"listings": [{"card": card(7), "version": None}]})
check("new listings can be saved after a restore", snapshot()["listings"][-1]["card"]["name"] == "Company 7")
now = tables()
for label, broken in {
    "without listings": {**saved, "tables": {**saved["tables"], "opportunities": []}},
    "without a table": {**saved, "tables": {k: v for k, v in saved["tables"].items() if k != "pending_cards"}},
    "with an unknown table": {**saved, "tables": {**saved["tables"], "students": []}},
    "in another format": {**saved, "format": 2},
    "with a bad row at the end": {**saved, "tables": {**saved["tables"], "seen_posts": [{"channel": "CH", "message_id": None}]}},
}.items():
    refused = raises(StorageError, rpc, "bot_restore", backup=broken, new_writer="supabase")
    check(f"a backup {label} is refused and nothing is lost", refused and tables() == now)
rpc("bot_restore", backup=saved, new_writer="github")
check("the write gate follows today's switch, not the backup's", snapshot()["writer"] == "github" and saved["tables"]["bot_settings"][0]["writer"] == "supabase")
older = {**saved, "tables": {**saved["tables"], "opportunities": [{k: v for k, v in row.items() if k != "roles"} for row in saved["tables"]["opportunities"]]}}
rpc("bot_restore", backup=older, new_writer="github")
check("a column added after the backup gets its default", all(row["roles"] == [] for row in tables()["opportunities"]))

writer("github")
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
