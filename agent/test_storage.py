#!/usr/bin/env python3
"""Tests for storage.py: saving, collisions, the backup file and both
directions of the switch. Uses real git repositories in a temporary folder.

The database is a small fake, unless SUPABASE_URL points to a local stack
(see docs/SUPABASE.md); then the same tests run against the real functions.

Run: python agent/test_storage.py
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import requests

import storage
from storage import BUSY, Conflict, NoAnswer, StorageError, canon

REPO = Path(__file__).resolve().parents[1]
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


# ------------------------------------------------------------ database


class FakeDb:
    """The database functions of supabase/migrations, in memory."""

    def __init__(self):
        self.d = {"writer": "github", "synced_commit": None, "listings": [], "pending": {}, "link_checks": {}, "published": {}, "seen": {}}

    def __call__(self, name, **args):
        return copy.deepcopy(getattr(self, name)(**copy.deepcopy(args)))

    def need(self, writer):
        if self.d["writer"] != writer:
            raise Conflict(f"writer is {self.d['writer']}")

    def bot_snapshot(self):
        return self.d

    def bot_sync(self, payload, commit_sha, dry_run):
        self.need("github")
        zero = {"before": 0, "added": 0, "changed": 0, "removed": 0, "after": 0}
        if not dry_run:
            self.d["listings"] = [{"card": c, "version": 1, "mirror": c} for c in payload["listings"]]
            for kind in storage.RECORD_FILES:
                self.d[kind] = {k: {"record": r, "version": 1} for k, r in payload[kind].items()}
            self.d.update(seen=payload["seen"], synced_commit=commit_sha)
        return {k: zero for k in payload}

    def bot_preview_sync(self, payload, commit_sha):
        before = copy.deepcopy(self.d)
        report = self.bot_sync(payload, commit_sha, False)
        result, self.d = self.d, before
        return {**report, "result": result}

    def call(self, method, path, body=None):
        """The table requests of storage.try_saving()."""
        rows = self.d["pending"]
        key = path.split("id=eq.")[-1].split("&")[0]
        if method == "POST":
            rows[body["id"]] = {"record": body["record"], "version": 1}
        elif method == "PATCH":
            rows[key]["record"] = body["record"]
        elif method == "DELETE":
            rows.pop(key, None)
        else:
            return [{"record": rows[key]["record"]} if "select=record" in path else {"id": key}] if key in rows else []

    def bot_apply(self, changes):
        self.need("supabase")
        new = copy.deepcopy(self.d)
        for item in changes.get("listings", []):
            link = item["card"]["applicationLink"]
            old = next((i for i in new["listings"] if i["card"]["applicationLink"] == link), None)
            if (old or {}).get("version") != item["version"]:
                raise Conflict(link)
            if old:
                old.update(card=item["card"], version=old["version"] + 1)
            else:
                new["listings"].append({"card": item["card"], "version": 1, "mirror": None})
        for kind in storage.RECORD_FILES:
            for key, item in changes.get(kind, {}).items():
                if new[kind].get(key, {}).get("version") != item["version"]:
                    raise Conflict(key)
                if item["record"] is None:
                    del new[kind][key]
                else:
                    new[kind][key] = {"record": item["record"], "version": (item["version"] or 0) + 1}
        for channel, ids in changes.get("seen", {}).items():
            new["seen"][channel] = sorted(set(new["seen"].get(channel, [])) | set(ids))
        self.d = new

    def bot_set_writer(self, expected, wanted):
        if self.d["writer"] not in (expected, wanted):
            raise Conflict(self.d["writer"])
        self.d["writer"] = wanted
        return self.d

    def bot_mirrored(self, cards):
        for card in cards:
            for item in self.d["listings"]:
                if item["card"]["applicationLink"] == card["applicationLink"]:
                    item["mirror"] = card


LOCAL = urlsplit(os.environ.get("SUPABASE_URL", "")).hostname in ("127.0.0.1", "localhost")
if LOCAL:
    print("Using the local Supabase")
    db = storage.rpc

    def force_writer(value):
        requests.patch(f"{os.environ['SUPABASE_URL']}/rest/v1/bot_settings?id=is.true", json={"writer": value},
                       headers={"apikey": os.environ["SUPABASE_SECRET_KEY"]}).raise_for_status()
else:
    db = FakeDb()
    storage.rpc, storage.call = db, db.call

    def force_writer(value):
        db.d["writer"] = value

force_writer("github")

# --------------------------------------------- editing the real listings
source = (REPO / "src/data/companies.js").read_text(encoding="utf-8")
cards = storage.read_records(source)
check("every real card uses only fields Supabase has", not storage._check_fields(cards))
check("a matching file is not touched", storage.working_source(source, [{"card": c} for c in cards]) == source)

values = {
    "name": "New | جديد", "logo": {"domain": "x.com", "file": "x.png"}, "location": 'A "quoted", place', "isClosed": True,
    "openingDate": "2027-01-01", "deadline": "2027-02-02", "deadlineTime": "13:30", "bio": "b",
    "description": {"en": "line\nline", "ar": "سطر"}, "requiresLetter": False, "pageSlug": "p", "addedAt": "2027-01-01T00:00:00+03:00",
    "contentUpdatedAt": "2027-01-02T00:00:00+03:00", "lastVerifiedAt": "2027-01-03T00:00:00+03:00",
}
full = [{**values, "applicationLink": c["applicationLink"]} for c in cards]
bare = [{"name": c["name"], "applicationLink": c["applicationLink"]} for c in cards]
for label, wanted in (("set or replaced", full), ("removed", bare)):
    edited = source
    for old, new in zip(cards, wanted):
        edited = storage.put_card(edited, old, new)
    check(f"every field of all {len(cards)} real listings can be {label}",
          [canon(c) for c in storage.read_records(edited)] == [canon(c) for c in wanted])
one_edit = storage.put_card(source, cards[0], {**cards[0], "location": "Jeddah"})
check("changing one field changes one line", sum(a != b for a, b in zip(source.split("\n"), one_edit.split("\n"))) == 1)
check("a new card can carry every field", canon(storage.read_records(storage.put_card(source, None, {**values, "applicationLink": "https://new"}))[-1])
      == canon({**values, "applicationLink": "https://new"}))
check("the same moment in two time zones is not a difference", canon({"addedAt": "2026-11-30T21:00:00.000Z"}) == canon({"addedAt": "2026-12-01T00:00:00+03:00", "isClosed": False}))
check("a field Supabase doesn't know is refused", raises(StorageError, storage._check_fields, [{"name": "x", "salary": 1}]))

# ------------------------------------------------------ git test bench
SMALL = """import { getCompanyDescription } from "./companyDescriptions.js";
const companyRecords = [
  {
    name: "One",
    applicationLink: "https://example.com/1",
    addedAt: "2026-12-01T00:00:00+03:00",
  },
  {
    name: "Two",
    applicationLink: "https://example.com/2",
    deadline: "2027-01-31",
  },
];
export const companies = companyRecords;
"""
work = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
root = Path(work.name)
os.environ.update(GITHUB_ACTIONS="true", GITHUB_REF_NAME="main", STORAGE_RETRY_SECONDS="0", PYTHONUTF8="1",
                  GIT_CONFIG_GLOBAL=str(root / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
(root / "gitconfig").write_text("[user]\nname = t\nemail = t@example.com\n[core]\nautocrlf = false\n[init]\ndefaultBranch = main\n")


def git(where, *args):
    return subprocess.run(["git", *args], cwd=root / where, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def write(where, path, value):
    target = root / where / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8", newline="\n")


for folder in ("remote", "job", "other"):
    (root / folder).mkdir()
git("remote", "init", "--bare", "-q")
git("other", "clone", "-q", "../remote", ".")
write("other", "src/data/companies.js", SMALL)
write("other", "state/pending.json", {"CH:1": {"a": 1}, "CH:2": {"a": 2}})
write("other", "state/published.json", {})
write("other", "state/seen.json", {"CH": [1, 2]})
write("other", "state/link_checks.json", {})
write("other", "state/storage.json", {"storage": "github", "supabase_url": "http://127.0.0.1:1"})
write("other", "public/company-logos/one.png", "logo")
git("other", "add", "-A")
git("other", "commit", "-qm", "start")
git("other", "push", "-q", "origin", "HEAD:main")
git("job", "clone", "-q", "../remote", ".")
os.chdir(root / "job")


def push_other(path, value, message="other job"):
    git("other", "pull", "-q", "origin", "main")
    write("other", path, value)
    git("other", "commit", "-qam", message)
    git("other", "push", "-q", "origin", "HEAD:main")


def remote(path):
    return git("remote", "show", f"main:{path}")


def head():
    return git("remote", "rev-parse", "main")


def files_changed(since):
    return set(git("remote", "diff", "--name-only", since, "main").split())


def script(body):
    """A stand-in for one of the agent's scripts. It counts its runs."""
    text = (
        "import json, re, subprocess, sys\nfrom pathlib import Path\n"
        "runs = Path('../runs'); n = int(runs.read_text()) + 1 if runs.exists() else 1; runs.write_text(str(n))\n"
        "def edit(path, fn):\n    p = Path(path); d = json.loads(p.read_text(encoding='utf-8')); fn(d); p.write_text(json.dumps(d), encoding='utf-8')\n"
        "def swap(a, b):\n    p = Path('src/data/companies.js'); t = p.read_text(encoding='utf-8'); assert a in t; p.write_text(t.replace(a, b), encoding='utf-8')\n"
    )
    (root / "script.py").write_text(text + body, encoding="utf-8")
    (root / "runs").unlink(missing_ok=True)
    return [sys.executable, str(root / "script.py")]


def runs():
    return int((root / "runs").read_text())


def pending():
    return {k: i["record"] for k, i in db("bot_snapshot")["pending"].items()}


APPROVE = "edit('state/pending.json', lambda d: d.pop('CH:1'))\nswap('name: \"One\",', 'name: \"One\",\\n    location: \"Riyadh\",')\n"

# --------------------------------------------------------- GitHub mode
start = head()
code = storage.run("approve", script(APPROVE + "Path('junk.txt').write_text('x')\n"), 3)
check("GitHub: a change is committed and pushed", code == 0 and "Riyadh" in remote("src/data/companies.js") and "CH:1" not in remote("state/pending.json"))
check("GitHub: nothing else a job leaves behind is committed", files_changed(start) == {"src/data/companies.js", "state/pending.json"})
(root / "job/junk.txt").unlink()
start = head()
check("GitHub: no change, no commit", storage.run("nothing", script(""), 3) == 0 and head() == start)
check("GitHub: a failing script saves nothing and keeps its exit code",
      storage.run("fail", script("edit('state/pending.json', lambda d: d.clear())\nsys.exit(3)"), 3) == 3 and head() == start)

real_pull, collisions = storage.pull, []


def pull_then_collide():
    snapshot = real_pull()
    if collisions:
        collisions.pop(0)()
    return snapshot


storage.pull = pull_then_collide
collisions[:] = [lambda: push_other("state/pending.json", {"CH:2": {"a": 2}, "CH:3": {"a": 3}})]
code = storage.run("collide", script("edit('state/pending.json', lambda d: d.pop('CH:2'))"), 3)
check("GitHub: if another job pushed first, the script runs again on its data", code == 0 and runs() == 2 and json.loads(remote("state/pending.json")) == {"CH:3": {"a": 3}})
collisions[:] = [lambda i=i: push_other("state/seen.json", {"CH": [1, 2, 10 + i]}) for i in range(2)]
check("GitHub: endless collisions end with the 'not saved' code",
      storage.run("busy", script("edit('state/pending.json', lambda d: d.clear())"), 2) == BUSY and json.loads(remote("state/pending.json")) == {"CH:3": {"a": 3}})
del os.environ["GITHUB_ACTIONS"]
check("it refuses to throw away changes on someone's own computer", raises(StorageError, storage.fetch_latest))
os.environ["GITHUB_ACTIONS"] = "true"

# --------------------------------------------- comparing and the dry run
sample = {
    "listings": [{**values, "applicationLink": "https://a"}, {"name": "B", "applicationLink": "https://b"}],
    "pending": {"CH:1": {"status": "pending", "extracted": {"company": "X", "links": ["l"], "note": None}, "message_id": 1}},
    "link_checks": {"https://a": {"id": "0123456789ab", "fails": 0, "closed": False}},
    "published": {"https://a": {"channel": "CH", "message_id": 1, "posted_at": "t"}},
    "seen": {"CH": [1, 2], "OTHER": [2]},
}


def as_snapshot(data):
    data = copy.deepcopy(data)
    return {"listings": [{"card": c} for c in data["listings"]], "seen": data["seen"],
            **{kind: {k: {"record": r} for k, r in data[kind].items()} for kind in storage.RECORD_FILES}}


def leaves(item, path=()):
    """Every place in the data that holds one value."""
    if isinstance(item, (dict, list)) and item:
        for key, value in item.items() if isinstance(item, dict) else enumerate(item):
            yield from leaves(value, (*path, key))
    else:
        yield path


check("comparing equal data finds nothing", storage.compare(sample, as_snapshot(sample))[1] == [])
missed, places = [], list(leaves(sample))
for *parents, last in places:
    for change in ("other value", "missing"):
        changed = copy.deepcopy(sample)
        target = changed
        for step in parents:
            target = target[step]
        if change == "missing":
            if last == "applicationLink":
                continue  # the database can't store a listing without one
            del target[last]
        else:
            old = target[last]
            target[last] = 987 if parents[0] == "seen" else (not old if isinstance(old, bool) else bool(old) if isinstance(old, int) else "2026-05-05" if last in storage.TIME_FIELDS else f"{old}!")
        if not storage.compare(sample, as_snapshot(changed))[1]:
            missed.append((change, *parents, last))
check(f"a change in any single one of {len(places)} values is found {missed or ''}", not missed)
secret = copy.deepcopy(sample)
secret["pending"]["CH:1"]["extracted"]["company"] = "PRIVATE"
lines = storage.compare(sample, as_snapshot(secret))[1]
check("a difference names the field, not its contents", lines == ["pending differs in extracted.company: CH:1"])
swapped = {**sample, "listings": sample["listings"][::-1]}
check("a different order is found", storage.compare(sample, as_snapshot(swapped))[1] == ["the listings are in a different order"])

storage.fetch_latest()
state = db("bot_snapshot")
report = storage.sync(dry_run=True)
check("the dry run compares the result of a sync with the files", storage.compare(storage.read_files(), report["result"])[1] == [])
check("the dry run leaves nothing behind, its test row included", db("bot_snapshot") == state)
real_call, methods = storage.call, []


def broken(method, path, body=None):
    methods.append(method)
    if method == "PATCH":
        raise StorageError("refused")
    return real_call(method, path, body)


storage.call = broken
check("the dry run fails if the key can't save", raises(StorageError, storage.sync, dry_run=True))
check("and still removes its test row", "DELETE" in methods and db("bot_snapshot") == state)
storage.call = real_call
real_rpc = storage.rpc


def lossy(name, **args):
    answer = real_rpc(name, **args)
    if name == "bot_preview_sync":
        answer["result"]["listings"][0]["card"]["name"] = "Wrong"
    return answer


storage.rpc = lossy
check("the dry run fails if one field would be stored differently", raises(StorageError, storage.sync, dry_run=True))
storage.rpc = real_rpc

# ------------------------------------------------- switching to Supabase
real_push = storage.commit_and_push


def push_after(action):
    def push(*args):
        storage.commit_and_push = real_push
        action()
        return real_push(*args)
    storage.commit_and_push = push


blob = git("remote", "rev-parse", "main:state/pending.json")
push_after(lambda: push_other("state/pending.json", {"CH:3": {"a": 3}, "CH:4": {"a": 4}}, "a last-second card"))
storage.to_supabase()
check("switch: main now says supabase", json.loads(remote("state/storage.json"))["storage"] == "supabase")
check("switch: a card saved at the last second is included", pending() == {"CH:3": {"a": 3}, "CH:4": {"a": 4}})
check("switch: both sides are equal", storage.compare(storage.read_files(), db("bot_snapshot"))[1] == [])
check("switch: an old webhook write to pending.json would now be refused", git("remote", "rev-parse", "main:state/pending.json") != git("remote", "rev-parse", "main~1:state/pending.json"))
check("switch: Supabase accepts changes only now", db("bot_snapshot")["writer"] == "supabase")
start = head()
storage.to_supabase()
check("switch: doing it twice changes nothing", head() == start)

# ------------------------------------------------------- Supabase mode
code = storage.run("card", script("edit('state/pending.json', lambda d: d.update({'CH:5': {'a': 5}}))\nedit('state/seen.json', lambda d: d['CH'].append(99))"), 3)
check("Supabase: bot data is saved there", code == 0 and pending().get("CH:5") == {"a": 5} and 99 in db("bot_snapshot")["seen"]["CH"])
check("Supabase: and never committed to the public repo", head() == start)
check("Supabase: later steps of the job still see it", "CH:5" in json.loads(Path("state/pending.json").read_text(encoding="utf-8")))

code = storage.run("Telegram approve: CH:5", script(
    "edit('state/pending.json', lambda d: d.pop('CH:5'))\nswap('];', '  {\\n    name: \"Five\",\\n    applicationLink: \"https://example.com/5\",\\n  },\\n];')\n"
    "Path('public/company-logos/five.png').write_text('new')\nPath('public/company-logos/one.png').write_text('better')"), 3)
check("Supabase: a new listing is saved", code == 0 and db("bot_snapshot")["listings"][-1]["card"]["name"] == "Five" and "CH:5" not in pending())
check("Supabase: the backup gets the listing and logos, nothing else",
      files_changed(start) == {"src/data/companies.js", "public/company-logos/five.png", "public/company-logos/one.png"} and '"Five"' in remote("src/data/companies.js"))

both = [lambda: db("bot_apply", changes={"pending": {"CH:4": {"record": {"a": "newer"}, "version": db("bot_snapshot")["pending"]["CH:4"]["version"]}}})]
collisions[:] = both
code = storage.run("edit", script("edit('state/pending.json', lambda d: d['CH:4'].update(b=1))"), 3)
check("Supabase: if someone saved first, the script runs again on their data", code == 0 and runs() == 2 and pending()["CH:4"] == {"a": "newer", "b": 1})

start = head()
collisions[:] = [lambda: push_other("README.md", "x") if (root / "other/README.md").exists() else (write("other", "README.md", "x"), git("other", "pull", "-q", "origin", "main"), git("other", "add", "-A"), git("other", "commit", "-qm", "readme"), git("other", "push", "-q", "origin", "HEAD:main"))]
code = storage.run("close", script("swap('applicationLink: \"https://example.com/2\",', 'applicationLink: \"https://example.com/2\",\\n    isClosed: true,')"), 3)
check("Supabase: a push collision only redoes the backup, not the script", code == 0 and runs() == 1 and "isClosed" in remote("src/data/companies.js"))

storage_rpc = storage.rpc


def lose_answer(saved):
    def rpc(name, **args):
        if name == "bot_apply":
            storage.rpc = storage_rpc
            if saved:
                storage_rpc(name, **args)
            raise NoAnswer("timeout")
        return storage_rpc(name, **args)
    storage.rpc = rpc


storage.time.sleep = lambda s: None
for saved, times in ((True, 1), (False, 2)):
    lose_answer(saved)
    code = storage.run("lost", script(f"edit('state/pending.json', lambda d: d.update({{'L{times}': {{}}}}))"), 3)
    check(f"Supabase: a lost answer {'after a save is not saved twice' if saved else 'without a save is retried'}", code == 0 and runs() == times and f"L{times}" in pending())


def down(name, **args):
    raise NoAnswer("Supabase did not answer")


storage.rpc, start = down, head()
check("Supabase down: the job reports 'not saved' and touches nothing", storage.run("down", script(APPROVE), 2) == BUSY and head() == start and not (root / "runs").exists())
storage.rpc = storage_rpc

# ------------------------------------------------- hand edits in GitHub
text = remote("src/data/companies.js").replace('"Riyadh"', '"Dammam"').replace("];", '  {\n    name: "Hand",\n    applicationLink: "https://example.com/hand",\n  },\n];')
push_other("src/data/companies.js", text + "\n", "edited by hand")
code = storage.run("close two", script("swap('name: \"Two\",', 'name: \"Two\",\\n    location: \"Abha\",')"), 3)
now = remote("src/data/companies.js")
check("a hand edit in GitHub is neither lost nor taken over silently", '"Dammam"' in now and '"Hand"' in now and '"Abha"' in now
      and db("bot_snapshot")["listings"][0]["card"]["location"] == "Riyadh")
storage.import_edits()
listings = {i["card"]["name"]: i["card"] for i in db("bot_snapshot")["listings"]}
check("importing brings hand edits and hand-added cards in", listings["One"]["location"] == "Dammam" and "Hand" in listings)
storage.fetch_latest()
check("after that the backup equals Supabase", storage.mirror_source(storage._read_source(), db("bot_snapshot")["listings"])[1:] == ([], []))

if LOCAL:  # needs the real bot_restore()
    old_backup = db("bot_backup")
    storage.run("after the backup", script("swap('\"Abha\"', '\"Tabuk\"')\nedit('state/pending.json', lambda d: d.update({'CH:late': {}}))"), 3)
    db("bot_restore", backup=old_backup, new_writer="supabase")
    check("restore: the data is back to the day of the backup", "CH:late" not in pending() and '"Tabuk"' not in json.dumps(db("bot_snapshot")["listings"]))
    storage.run("next job", script(""), 3)
    check("restore: newer listing changes are still in the backup file", '"Tabuk"' in remote("src/data/companies.js"))
    storage.import_edits()
    check("restore: and can be imported", '"Tabuk"' in json.dumps([i["card"] for i in db("bot_snapshot")["listings"]]))

# ------------------------------------------------- switching back
push_after(lambda: push_other("README.md", "y"))
before = db("bot_snapshot")
storage.to_github()
check("back: main says github", json.loads(remote("state/storage.json"))["storage"] == "github")
check("back: everything saved in Supabase is in the files", json.loads(remote("state/pending.json")) == {k: i["record"] for k, i in before["pending"].items()}
      and json.loads(remote("state/seen.json")) == before["seen"] and storage.compare(storage.read_files(), db("bot_snapshot"))[1] == [])
check("back: Supabase accepts no more changes", raises(Conflict, db, "bot_apply", changes={"seen": {"CH": [500]}}))
check("back: the bot works on GitHub again", storage.run("after", script("edit('state/pending.json', lambda d: d.update({'CH:7': {}}))"), 3) == 0 and "CH:7" in remote("state/pending.json"))

storage.to_supabase()
check("the switch can be used again", "CH:7" in pending() and db("bot_snapshot")["writer"] == "supabase")
storage.commit_and_push = lambda *a: False
check("back: if pushing keeps failing, Supabase stays the main storage", raises(StorageError, storage.to_github, attempts=2)
      and db("bot_snapshot")["writer"] == "supabase" and json.loads(remote("state/storage.json"))["storage"] == "supabase")
storage.commit_and_push = real_push

storage.run("only in Supabase", script("edit('state/pending.json', lambda d: d.update({'CH:8': {}}))"), 3)
storage.rpc = down
storage.to_github(supabase_is_down=True)
storage.rpc = storage_rpc
check("emergency: switches to GitHub without Supabase", json.loads(remote("state/storage.json"))["storage"] == "github")
check("emergency: no silent overwrite of the newer Supabase data later", raises(StorageError, storage.to_supabase) and "CH:8" in pending())
storage.to_supabase(discard=True)
check("emergency: overwriting it needs the explicit option", "CH:8" not in pending() and db("bot_snapshot")["writer"] == "supabase")

force_writer("github")
storage.to_supabase()
check("a switch that stopped halfway is finished by running it again", db("bot_snapshot")["writer"] == "supabase")
force_writer("github")
storage.to_github()
check("or taken back", json.loads(remote("state/storage.json"))["storage"] == "github" and db("bot_snapshot")["writer"] == "github")

os.chdir(REPO)
work.cleanup()
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
