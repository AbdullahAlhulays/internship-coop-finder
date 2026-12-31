#!/usr/bin/env python3
"""Where the bot keeps its data: the GitHub files or Supabase.

`"storage"` in state/storage.json is the one switch. The workflows, the
Telegram webhook and the website all follow it.

The other scripts don't know about any of this. They always read and edit
the same files (companies.js and state/*.json); `run` puts the current data
in those files before a script, and saves what it changed afterwards:

  python agent/storage.py run -m "commit message" -- python agent/process_approval.py ...

  github    The files are the data. Saving is a commit and push. If another
            job pushed first, the script runs again on the new files.
  supabase  The files are a working copy of the database. Only the changed
            records are saved, all or nothing. If another job changed one of
            them first, the script runs again on fresh data. companies.js is
            then updated and pushed too: it is the site's backup and the
            source of its search-engine pages. Pending cards, link checks
            and the other bot data are never committed.

Switching (done by .github/workflows/storage.yml, see docs/SUPABASE.md):

  python agent/storage.py check         compare both sides, change nothing
  python agent/storage.py sync --dry-run
                                        compare every field with what a sync
                                        would leave, and test saving
  python agent/storage.py to-supabase   final sync, then switch
  python agent/storage.py to-github     copy everything back, then switch
  python agent/storage.py to-github --supabase-is-down
  python agent/storage.py import-edits  bring hand edits of companies.js in
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests

from _console import use_utf8_stdout
from dedupe import Decision
from publish import (
    PublishError,
    _find_array_bounds,
    _find_object_bounds,
    _to_js_literal,
    apply_decision,
    validate_js_syntax,
)
from state import (
    LINK_CHECKS_PATH,
    PENDING_PATH,
    PUBLISHED_PATH,
    SEEN_PATH,
    StateError,
    _read_json,
    _write_json_atomic,
)

use_utf8_stdout()

STORAGE_PATH = "state/storage.json"
COMPANIES_PATH = "src/data/companies.js"
LOGOS_PATH = "public/company-logos"
RECORD_FILES = {"pending": PENDING_PATH, "link_checks": LINK_CHECKS_PATH, "published": PUBLISHED_PATH}

BUSY = 75  # exit code of `run`: the script worked, but its changes were not saved
TIMEOUT = 60
TIME_FIELDS = ("addedAt", "contentUpdatedAt", "lastVerifiedAt")
# Written only when they say something: these values mean the same as nothing.
DEFAULTS = {"isClosed": False, "program": "internship_coop", "fields": [], "roles": [], "allMajors": False}
CARD_FIELDS = {
    "name", "logo", "location", "applicationLink", "isClosed", "openingDate", "deadline",
    "deadlineTime", "bio", "description", "requiresLetter", "pageSlug", "program", "fields", "roles", "allMajors",
    *TIME_FIELDS,
}


class StorageError(RuntimeError):
    """The data could not be read or saved safely."""


class Conflict(StorageError):
    """Someone else saved first. Start again from fresh data."""


class NoAnswer(StorageError):
    """Supabase did not answer, so a save may or may not have happened."""


# ------------------------------------------------------------ settings


def settings(path: str = STORAGE_PATH) -> dict:
    data = _read_json(path)
    if data.get("storage") not in ("github", "supabase"):
        raise StorageError(f'{path} must say "storage": "github" or "supabase"')
    return data


def _write_storage(storage: str) -> None:
    text = json.dumps({**settings(), "storage": storage}, indent=2) + "\n"
    Path(STORAGE_PATH).write_text(text, encoding="utf-8")


# ------------------------------------------------------------ Supabase


def call(method: str, path: str, body=None):
    """One request to the database with the secret key."""
    key = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    if not key:
        raise StorageError("SUPABASE_SECRET_KEY is missing (GitHub: Settings -> Secrets and variables -> Actions)")
    url = os.environ.get("SUPABASE_URL") or settings()["supabase_url"]
    try:
        response = requests.request(
            method, f"{url.rstrip('/')}/rest/v1/{path}", json=body, headers={"apikey": key}, timeout=TIMEOUT
        )
    except requests.RequestException as exc:
        raise NoAnswer(f"Supabase did not answer ({type(exc).__name__})") from None
    if response.ok:
        return response.json() if response.content else None
    try:
        message = response.json().get("message", "")
    except ValueError:
        message = ""
    if response.status_code == 409:
        raise Conflict(message)
    error = NoAnswer if response.status_code >= 500 else StorageError
    raise error(f"Supabase refused {method} {path.split('?')[0]} ({response.status_code}): {message}")


def rpc(name: str, **args):
    """Call one of the bot's database functions."""
    return call("POST", f"rpc/{name}", args)


# --------------------------------------------------------------- cards


def read_records(source: str) -> list[dict]:
    """The cards exactly as written in companies.js, without the
    descriptions the site fills in from companyDescriptions.js."""
    start, end = _find_array_bounds(source)
    script = f"process.stdout.write(JSON.stringify({source[start:end + 1]}));"
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8") as f:
        f.write(script)
    try:
        result = subprocess.run(["node", f.name], capture_output=True, text=True, encoding="utf-8", timeout=20)
    finally:
        Path(f.name).unlink(missing_ok=True)
    if result.returncode != 0:
        raise StorageError(f"node couldn't read the listings:\n{result.stderr.strip()}")
    return json.loads(result.stdout)


def canon(card: dict | None) -> dict | None:
    """A card in one comparable form. "Not closed" can be written two
    ways (see DEFAULTS), and the same moment in any time zone."""
    if card is None:
        return None
    out = {k: v for k, v in card.items() if v is not None and not (k in DEFAULTS and v == DEFAULTS[k])}
    for field in TIME_FIELDS:
        if field in out:
            moment = datetime.fromisoformat(out[field].replace("Z", "+00:00"))
            out[field] = moment.astimezone(timezone.utc).isoformat(timespec="seconds")
    return out


def by_link(cards: list[dict]) -> dict[str, dict]:
    links = {card["applicationLink"]: card for card in cards}
    if len(links) != len(cards):
        raise StorageError("two listings have the same applicationLink")
    return links


def _check_fields(cards: list[dict]) -> None:
    for card in cards:
        unknown = set(card) - CARD_FIELDS
        if unknown:
            raise StorageError(f"{card['name']}: Supabase has no column for {sorted(unknown)}")


def _field_span(card_text: str, field: str) -> tuple[int, int] | None:
    """Where `field` is written in one card, whole lines, however many
    lines its value takes (some hand-written descriptions take dozens)."""
    match = re.search(rf"^[ \t]*{field}\s*:", card_text, re.MULTILINE)
    if not match:
        return None
    depth, i, quote = 0, match.end(), None
    while i < len(card_text):
        ch = card_text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
        elif ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth -= 1
        elif ch == "," and depth == 0:
            end = card_text.index("\n", i) + 1
            if card_text[i + 1 : end].strip():
                break
            return match.start(), end
        i += 1
    raise StorageError(f"can't tell where {field!r} ends in a card; edit it by hand")


def put_card(source: str, current: dict | None, card: dict) -> str:
    """companies.js with one card made equal to `card`. Only the fields
    that differ are rewritten, so the diff stays readable."""
    link = card["applicationLink"]
    if current is None:
        source = apply_decision(source, Decision("add", "from Supabase"), card)
        current = next(c for c in read_records(source) if c["applicationLink"] == link)
    before, after = canon(current), canon(card)
    start, end = _find_object_bounds(source, 0, len(source), link)
    text = source[start:end]
    for field in sorted(set(before) | set(after)):
        if before.get(field) == after.get(field):
            continue
        span = _field_span(text, field)
        line = ""
        if field in after:
            link_span = _field_span(text, "applicationLink")
            indent = re.match(r"[ \t]*", text[link_span[0]:]).group()
            line = f"{indent}{field}: {_to_js_literal(card[field])},\n"
            span = span or (link_span[1], link_span[1])
        text = text[: span[0]] + line + text[span[1] :]
    return source[:start] + text + source[end:]


def _checked(source: str, expected: dict[str, dict]) -> str:
    """Refuse a result that isn't exactly what we meant to write."""
    validate_js_syntax(source)
    written = {link: canon(card) for link, card in by_link(read_records(source)).items()}
    if written != {link: canon(card) for link, card in expected.items()}:
        raise StorageError("the edited companies.js doesn't match the intended listings; nothing was written")
    return source


def working_source(source: str, listings: list[dict]) -> str:
    """companies.js as the scripts must see it: every listing exactly as
    in Supabase, plus any card that so far exists only in the file."""
    cards = by_link(read_records(source))
    changed = False
    for item in listings:
        card, link = item["card"], item["card"]["applicationLink"]
        if canon(cards.get(link)) != canon(card):
            source, changed = put_card(source, cards.get(link), card), True
        cards[link] = card
    return _checked(source, cards) if changed else source


def mirror_source(source: str, listings: list[dict]) -> tuple[str, list[dict], list[str]]:
    """Bring the backup file up to date with Supabase. Returns the new
    text, the cards now in it, and warnings.

    A card someone edited in GitHub is left alone and reported: neither
    version is thrown away without the owner deciding."""
    cards = by_link(read_records(source))
    original = source
    mirrored, warnings = [], []
    for item in listings:
        card, link = item["card"], item["card"]["applicationLink"]
        here, database, last = canon(cards.get(link)), canon(card), canon(item["mirror"])
        if here == database:
            if last != database:
                mirrored.append(card)
        elif here == last:
            source = put_card(source, cards.get(link), card)
            cards[link] = card
            mirrored.append(card)
        elif here is None:
            warnings.append(f"{card['name']}: removed from companies.js by hand, still in Supabase")
        else:
            warnings.append(f"{card['name']}: edited by hand in companies.js, not in Supabase")
    known = {item["card"]["applicationLink"] for item in listings}
    warnings += [f"{c['name']}: added by hand to companies.js, not in Supabase" for l, c in cards.items() if l not in known]
    if source != original:
        _checked(source, cards)
    return source, mirrored, warnings


# --------------------------------------------------------------- files


def _read_source() -> str:
    return Path(COMPANIES_PATH).read_text(encoding="utf-8")


def read_files() -> dict:
    """Everything the bot stores, from the files."""
    data = {kind: _read_json(path) for kind, path in RECORD_FILES.items()}
    return {**data, "seen": _read_json(SEEN_PATH), "listings": read_records(_read_source())}


def write_state_files(snapshot: dict) -> None:
    for kind, path in RECORD_FILES.items():
        _write_json_atomic(path, {key: item["record"] for key, item in snapshot[kind].items()})
    _write_json_atomic(SEEN_PATH, snapshot["seen"])


def materialize(snapshot: dict) -> None:
    write_state_files(snapshot)
    source = _read_source()
    working = working_source(source, snapshot["listings"])
    if working != source:
        Path(COMPANIES_PATH).write_text(working, encoding="utf-8")


def find_changes(before: dict, after: dict, snapshot: dict) -> dict:
    """What a script changed, in the form bot_apply() takes. Every change
    carries the version it was based on (null: it didn't exist yet)."""
    changes: dict = {}
    versions = {item["card"]["applicationLink"]: item["version"] for item in snapshot["listings"]}
    old, new = by_link(before["listings"]), by_link(after["listings"])
    if set(old) - set(new):
        raise StorageError("a listing disappeared; listings are only ever hidden, never deleted")
    listings = [
        {"card": card, "version": versions.get(link)}
        for link, card in new.items() if canon(card) != canon(old.get(link))
    ]
    if listings:
        _check_fields([item["card"] for item in listings])
        changes["listings"] = listings
    for kind in RECORD_FILES:
        keys = {k for k in before[kind].keys() | after[kind].keys() if before[kind].get(k) != after[kind].get(k)}
        if keys:
            changes[kind] = {
                k: {"record": after[kind].get(k), "version": snapshot[kind].get(k, {}).get("version")}
                for k in sorted(keys)
            }
    seen = {c: sorted(set(ids) - set(before["seen"].get(c, []))) for c, ids in after["seen"].items()}
    seen = {channel: ids for channel, ids in seen.items() if ids}
    if seen:
        changes["seen"] = seen
    return changes


def already_saved(changes: dict, snapshot: dict) -> bool:
    cards = {i["card"]["applicationLink"]: canon(i["card"]) for i in snapshot["listings"]}
    return (
        all(cards.get(i["card"]["applicationLink"]) == canon(i["card"]) for i in changes.get("listings", []))
        and all(
            snapshot[kind].get(key, {}).get("record") == item["record"]
            for kind in RECORD_FILES for key, item in changes.get(kind, {}).items()
        )
        and all(set(ids) <= set(snapshot["seen"].get(c, [])) for c, ids in changes.get("seen", {}).items())
    )


def save_to_supabase(changes: dict) -> None:
    try:
        rpc("bot_apply", changes=changes)
    except NoAnswer:
        # The answer got lost. Running the script again after a save that
        # did work would report a failure to Telegram, so look first.
        time.sleep(3)
        if not already_saved(changes, rpc("bot_snapshot")):
            raise Conflict("the save got no answer and didn't happen") from None


# ----------------------------------------------------------------- git


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8")
    if check and result.returncode != 0:
        raise StorageError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result


def _branch() -> str:
    return os.environ.get("GITHUB_REF_NAME") or git("branch", "--show-current").stdout.strip()


def fetch_latest() -> dict:
    """Throw away this checkout's changes and take the newest commit."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise StorageError("this discards local changes, so it only runs inside GitHub Actions")
    git("fetch", "origin", _branch())
    git("reset", "--hard", f"origin/{_branch()}")
    return settings()


def commit_and_push(message: str, *paths: str) -> bool:
    """True when pushed or when there was nothing to push."""
    # Name the files: anything else a job leaves behind never gets committed.
    git("add", "--", *(p for p in paths if Path(p).exists()))
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        print("Nothing to commit.")
        return True
    git("commit", "-m", message)
    if git("push", "origin", f"HEAD:{_branch()}", check=False).returncode == 0:
        print("Pushed successfully.")
        return True
    print("Push rejected: another job pushed first.")
    return False


def _pause() -> None:
    time.sleep(float(os.environ.get("STORAGE_RETRY_SECONDS") or random.uniform(2, 7)))


# --------------------------------------------------------- run a script


def mirror(message: str, attempts: int = 8) -> None:
    """Update the backup in GitHub. The change itself is already saved in
    Supabase, so a problem here is a warning; the next job repairs it."""
    logos = {
        line[3:].strip('"'): None
        for line in git("status", "--porcelain", "-uall", "--", LOGOS_PATH).stdout.splitlines()
    }
    logos = {path: Path(path).read_bytes() for path in logos if Path(path).exists()}
    snapshot = None
    try:
        for _ in range(attempts):
            storage = fetch_latest()["storage"]
            snapshot = rpc("bot_snapshot")
            if storage != "supabase":
                return  # just switched back; the switch copied everything
            for path, content in logos.items():
                Path(path).write_bytes(content)
            source = _read_source()
            new_source, mirrored, warnings = mirror_source(source, snapshot["listings"])
            if new_source != source:
                Path(COMPANIES_PATH).write_text(new_source, encoding="utf-8")
            if commit_and_push(message, COMPANIES_PATH, LOGOS_PATH):
                for warning in warnings:
                    print(f"::warning::{warning}")
                if mirrored:
                    rpc("bot_mirrored", cards=mirrored)
                return
            _pause()
        print("::warning::The backup in GitHub could not be updated; the next job tries again.")
    except (StorageError, PublishError) as exc:
        print(f"::warning::Saved in Supabase, but the GitHub backup was not updated: {exc}")
    finally:
        # Later steps of the same job read these files.
        if snapshot is not None:
            materialize(snapshot)


def pull() -> dict | None:
    """Put the current data in the files. Returns the Supabase snapshot."""
    if fetch_latest()["storage"] == "github":
        return None
    snapshot = rpc("bot_snapshot")
    materialize(snapshot)
    return snapshot


def _attempt(message: str, command: list[str]) -> int | None:
    """One full try. None means "someone else saved first, try again"."""
    snapshot = pull()
    before = read_files() if snapshot else None
    # The same Python as this one, whatever "python" means on this computer.
    command = [sys.executable, *command[1:]] if command[0] == "python" else command
    code = subprocess.run(command).returncode
    if code != 0:
        return code
    if snapshot is None:
        paths = (*RECORD_FILES.values(), SEEN_PATH, COMPANIES_PATH, LOGOS_PATH)
        return 0 if commit_and_push(message, *paths) else None
    changes = find_changes(before, read_files(), snapshot)
    if changes:
        save_to_supabase(changes)
        print("Saved in Supabase:", ", ".join(f"{len(v)} {k}" for k, v in changes.items()))
    else:
        print("Nothing to save.")
    mirror(message)
    return 0


def run(message: str, command: list[str], attempts: int) -> int:
    """The script's own exit code, or BUSY when its work couldn't be saved."""
    for attempt in range(1, attempts + 1):
        print(f"Attempt {attempt} of {attempts}", flush=True)
        try:
            code = _attempt(message, command)
            if code is not None:
                return code
        except (Conflict, NoAnswer) as exc:
            print(f"Not saved, starting again: {exc}")
        except StorageError as exc:
            print(f"FAILED: {exc}", file=sys.stderr)
            return BUSY
        if attempt < attempts:
            _pause()
    print(f"Could not save after {attempts} attempts.", file=sys.stderr)
    return BUSY


# ----------------------------------------------------- sync and switch


def _same(a, b) -> bool:
    """Equal down to the type: Python alone calls True and 1 equal."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _values(item) -> int:
    """How many single values a card or record holds."""
    if isinstance(item, (dict, list)):
        return sum(map(_values, item.values() if isinstance(item, dict) else item))
    return 1


def _where(a, b, path: str = "") -> list[str]:
    """The names of the fields that differ, never their contents: this
    prints in a public log."""
    if isinstance(a, dict) and isinstance(b, dict):
        names = []
        for k in sorted(a.keys() | b.keys()):
            name = f"{path}.{k}" if path else k
            names += _where(a[k], b[k], name) if k in a and k in b else [name]
        return names
    return [] if _same(a, b) else [path or "everything"]


def compare(files: dict, snapshot: dict) -> tuple[list[tuple[str, int, int, int]], list[str]]:
    """For each kind of data: its name, the count on both sides and how many
    values were compared. Then every difference in words."""
    here, there = by_link(files["listings"]), by_link([item["card"] for item in snapshot["listings"]])
    rows = [("listings", len(here), len(there), sum(_values(canon(card)) for card in here.values()))]
    differences = [f"listing only in GitHub: {here[l]['name']}" for l in here if l not in there]
    differences += [f"listing only in Supabase: {there[l]['name']}" for l in there if l not in here]
    for link in (l for l in here if l in there):
        fields = _where(canon(here[link]), canon(there[link]))
        if fields:
            differences.append(f"listing differs in {', '.join(fields)}: {here[link]['name']}")
    if not differences and list(here) != list(there):
        differences.append("the listings are in a different order")
    for kind in RECORD_FILES:
        a, b = files[kind], {k: i["record"] for k, i in snapshot[kind].items()}
        rows.append((kind, len(a), len(b), _values(a)))
        for key in sorted(a.keys() | b.keys()):
            if key not in b or key not in a:
                differences.append(f"{kind} only in {'GitHub' if key in a else 'Supabase'}: {key}")
            elif not _same(a[key], b[key]):
                differences.append(f"{kind} differs in {', '.join(_where(a[key], b[key]))}: {key}")
    a, b = ({(c, i) for c, ids in side["seen"].items() for i in ids} for side in (files, snapshot))
    rows.append(("seen", len(a), len(b), len(a)))
    differences += [f"seen post only in {'GitHub' if post in a else 'Supabase'}: {post[0]}:{post[1]}" for post in sorted(a ^ b)]
    return rows, differences


def print_comparison(rows, differences) -> None:
    print(f"{'':<14}{'GitHub':>8}{'Supabase':>10}{'values compared':>18}")
    for name, a, b, values in rows:
        print(f"{name:<14}{a:>8}{b:>10}{values:>18}")
    print(f"Differences: {len(differences)}")
    for line in differences[:50]:
        print(f"  {line}")
    if len(differences) > 50:
        print(f"  ... and {len(differences) - 50} more")


def try_saving() -> None:
    """Prove that the key can add, change, read and remove, with a row made
    for this test. pending_cards is private, and while GitHub is the main
    storage nothing reads it."""
    row = f"storage-test-{uuid.uuid4().hex}"
    where = f"pending_cards?id=eq.{row}"
    try:
        call("POST", "pending_cards", {"id": row, "record": {"test": 1}})
        call("PATCH", where, {"record": {"test": 2}})
        saved = call("GET", f"{where}&select=record")
    finally:
        try:
            call("DELETE", where)
            left = call("GET", f"{where}&select=id")
        except StorageError as exc:
            raise StorageError(f"could not remove the test row {row} from pending_cards ({exc}); the next sync removes it") from exc
    if saved != [{"record": {"test": 2}}]:
        raise StorageError("the test row was not saved")
    if left:
        raise StorageError(f"the test row {row} is still in pending_cards; the next sync removes it")
    print("Saving works: a test row was added, changed, read back and removed.")


def sync(dry_run: bool) -> dict:
    """Make Supabase equal to these files. The database refuses unless
    GitHub is the main storage, so this never overwrites newer data.

    A dry run does the same sync, compares its result, and undoes it."""
    files = read_files()
    _check_fields(files["listings"])
    by_link(files["listings"])
    commit = git("rev-parse", "HEAD").stdout.strip()
    if dry_run:
        print("Supabase now, before a sync:")
        print_comparison(*compare(files, rpc("bot_snapshot")))
        report = rpc("bot_preview_sync", payload=files, commit_sha=commit)
        result = report["result"]
    else:
        report = rpc("bot_sync", payload=files, commit_sha=commit, dry_run=False)
        result = rpc("bot_snapshot")
    print(f"\n{'Dry run' if dry_run else 'Synced'} at commit {commit[:7]}")
    for name in ("listings", *RECORD_FILES, "seen"):
        print(f"  {name:<12}" + "  ".join(f"{k} {report[name][k]}" for k in ("before", "added", "changed", "removed", "after")))
    print(f"\nSupabase {'as the sync would leave it' if dry_run else 'after the sync'}:")
    rows, differences = compare(files, result)
    print_comparison(rows, differences)
    if differences:
        raise StorageError("Supabase doesn't match the files after the sync")
    if dry_run:
        print()
        try_saving()
        print("The dry run passed. No listings or bot data were changed.")
    return report


def to_supabase(discard: bool = False, attempts: int = 8) -> None:
    for _ in range(attempts):
        storage = fetch_latest()["storage"]
        writer = rpc("bot_snapshot")["writer"]
        if storage == "supabase" and writer == "supabase":
            print("Supabase is already the main storage.")
            return
        if storage == "supabase" and writer == "switching_back":
            rpc("bot_set_writer", expected="switching_back", wanted="supabase")
            print("The unfinished switch back was cancelled. Supabase is still the main storage.")
            return
        if storage == "github" and writer != "github":
            if writer == "supabase" and not discard:
                raise StorageError(
                    "Supabase has changes from before the emergency switch to GitHub that were never copied back. "
                    "Run this again with --discard-supabase-changes to replace them with the GitHub data."
                )
            rpc("bot_set_writer", expected=writer, wanted="github")
        sync(dry_run=False)
        if storage == "github":
            _write_storage("supabase")
            # A webhook edit that is already on its way names the old
            # version of this file. Changing it makes GitHub refuse that
            # edit, and the webhook tries again on the right side.
            pending = Path(PENDING_PATH)
            text = pending.read_text(encoding="utf-8")
            pending.write_text(text.rstrip("\n") + ("\n" if text.endswith("\n\n") else "\n\n"), encoding="utf-8")
            if not commit_and_push("Switch main storage to Supabase", STORAGE_PATH, PENDING_PATH):
                _pause()
                continue
        rpc("bot_set_writer", expected="github", wanted="supabase")
        print("Supabase is now the main storage.")
        return
    raise StorageError("other jobs kept pushing; nothing was switched, please run this again")


def to_github(supabase_is_down: bool = False, attempts: int = 8) -> None:
    if fetch_latest()["storage"] == "github":
        if not supabase_is_down and rpc("bot_snapshot")["writer"] == "switching_back":
            rpc("bot_set_writer", expected="switching_back", wanted="github")
        print("GitHub is already the main storage.")
        return
    snapshot = None
    if not supabase_is_down and rpc("bot_snapshot")["writer"] != "github":  # "github": it never fully switched
        # From here on Supabase accepts no changes, so nothing can be missed.
        snapshot = rpc("bot_set_writer", expected="supabase", wanted="switching_back")
    switched = False
    try:
        for _ in range(attempts):
            if snapshot:
                write_state_files(snapshot)
                source, _, warnings = mirror_source(_read_source(), snapshot["listings"])
                Path(COMPANIES_PATH).write_text(source, encoding="utf-8")
                for warning in warnings:
                    print(f"::warning::{warning}")
            _write_storage("github")
            if commit_and_push(
                "Switch main storage to GitHub", STORAGE_PATH, *RECORD_FILES.values(), SEEN_PATH, COMPANIES_PATH
            ):
                switched = True
                break
            _pause()
            fetch_latest()
    finally:
        if snapshot and not switched:
            rpc("bot_set_writer", expected="switching_back", wanted="supabase")
    if not switched:
        raise StorageError("other jobs kept pushing; nothing was switched, please run this again")
    if snapshot:
        rpc("bot_set_writer", expected="switching_back", wanted="github")
    print("GitHub is now the main storage.")
    if supabase_is_down:
        print("Cards, edits and checks saved only in Supabase since the switch are not included.")


def import_edits() -> None:
    """Take cards edited or added by hand in companies.js into Supabase."""
    if fetch_latest()["storage"] != "supabase":
        raise StorageError("GitHub is the main storage, so hand edits already count")
    items = {i["card"]["applicationLink"]: i for i in rpc("bot_snapshot")["listings"]}
    wanted, both = [], []
    for card in read_records(_read_source()):
        item = items.get(card["applicationLink"])
        if item is None:
            wanted.append({"card": card, "version": None})
        elif canon(card) not in (canon(item["card"]), canon(item["mirror"])):
            if canon(item["card"]) == canon(item["mirror"]):
                wanted.append({"card": card, "version": item["version"]})
            else:
                both.append(card["name"])
    _check_fields([item["card"] for item in wanted])
    if wanted:
        save_to_supabase({"listings": wanted})
        rpc("bot_mirrored", cards=[item["card"] for item in wanted])
    for item in wanted:
        print(f"Imported: {item['card']['name']}")
    for name in both:
        print(f"::warning::{name}: changed on both sides, fix it by hand in Supabase")
    print(f"{len(wanted)} imported, {len(both)} skipped.")


# ----------------------------------------------------------------- cli


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read and save the bot's data in the current main storage.")
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", help="run a script on the current data and save its changes")
    run_parser.add_argument("-m", "--message", required=True)
    run_parser.add_argument("--attempts", type=int, default=5)
    run_parser.add_argument("script", nargs=argparse.REMAINDER)
    commands.add_parser("pull", help="only put the current data in the files")
    commands.add_parser("check", help="compare GitHub and Supabase, change nothing")
    sync_parser = commands.add_parser("sync", help="copy GitHub to Supabase without switching; --dry-run only compares and tests saving")
    sync_parser.add_argument("--dry-run", action="store_true")
    on = commands.add_parser("to-supabase", help="final sync, then make Supabase the main storage")
    on.add_argument("--discard-supabase-changes", action="store_true")
    off = commands.add_parser("to-github", help="copy back, then make GitHub the main storage")
    off.add_argument("--supabase-is-down", action="store_true")
    commands.add_parser("import-edits", help="copy hand edits of companies.js into Supabase")
    args = parser.parse_args(argv)

    try:
        if args.command == "run":
            script = args.script[1:] if args.script[:1] == ["--"] else args.script
            if not script:
                parser.error("a script to run is needed after --")
            return run(args.message, script, args.attempts)
        if args.command == "pull":
            pull()
        elif args.command == "check":
            print(f"Main storage: {settings()['storage']}")
            print_comparison(*compare(read_files(), rpc("bot_snapshot")))
        elif args.command == "sync":
            sync(args.dry_run)
        elif args.command == "to-supabase":
            to_supabase(args.discard_supabase_changes)
        elif args.command == "to-github":
            to_github(args.supabase_is_down)
        else:
            import_edits()
    except (StorageError, StateError, PublishError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
