#!/usr/bin/env python3
"""Tests for backup.py, with real gpg and a fake database.
(The database's side is in test_supabase_db.py.)

Run: python agent/test_backup.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import backup
import storage
from storage import StorageError

REPO = Path(__file__).resolve().parents[1]
passed = failed = 0


def check(label: str, condition: bool) -> None:
    global passed, failed
    print(f"{'PASS' if condition else 'FAIL'}  {label}")
    passed, failed = passed + bool(condition), failed + (not condition)


def raises(fn, *args) -> str:
    """The error's text, or '' when there was none."""
    try:
        fn(*args)
    except StorageError as exc:
        return str(exc)
    return ""


PASSWORD = "correct horse battery staple é 42"
PRIVATE = "Private Company | شركة"
DATA = {
    "format": 1, "taken_at": "2027-01-01T02:07:09.123+00:00",
    "tables": {**{name: [] for name in backup.TABLES}, "opportunities": [{"id": 1, "name": "One"}],
               "pending_cards": [{"id": "CH:1", "record": {"company": PRIVATE}}], "bot_settings": [{"writer": "supabase"}]},
}
calls = []


def fake_rpc(name, **args):
    calls.append((name, args))
    return DATA if name == "bot_backup" else {**DATA, "tables": args["backup"]["tables"]}


storage.rpc = fake_rpc
mode = {"storage": "supabase"}
storage.settings = lambda: mode
os.environ.update(BACKUP_PASSWORD=PASSWORD, SUPABASE_SECRET_KEY="k")

with tempfile.TemporaryDirectory() as folder:
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        path = backup.make(folder)
    locked = path.read_bytes()
    check("the file name says when it was made", path.name == "fursati-backup-2027-01-01T0207Z.json.gpg")
    check("only the encrypted file is on disk", [p.name for p in Path(folder).iterdir()] == [path.name])
    check("nothing in the file can be read without the password", all(t.encode() not in locked for t in (PRIVATE, "pending_cards", "opportunities", PASSWORD)))
    check("nor in the job's public log", PRIVATE not in log.getvalue() and PASSWORD not in log.getvalue() and "1 rows" in log.getvalue())
    packets = subprocess.run(["gpg", "--batch", "--list-packets", "--pinentry-mode", "loopback", "--passphrase-fd", "0"],
                             input=PASSWORD.encode() + b"\n" + locked, capture_output=True).stdout.decode()
    check("it is AES-256 with a slowed-down password and tamper protection",
          "cipher 9" in packets and "s2k 3, hash 10" in packets and "count 65011712" in packets and "mdc_method: 2" in packets)
    check("the right password opens it", json.loads(backup.decrypt(locked)) == DATA)

    os.environ["BACKUP_PASSWORD"] = PASSWORD + "x"
    check("a wrong password doesn't", "gpg failed" in raises(backup.decrypt, locked))
    os.environ["BACKUP_PASSWORD"] = PASSWORD
    damaged = locked[:-30] + bytes([locked[-30] ^ 1]) + locked[-29:]
    check("a changed file is refused", "gpg failed" in raises(backup.decrypt, damaged))

    with contextlib.redirect_stdout(io.StringIO()):
        mode["storage"] = "github"
        backup.restore(str(path))
    check("a restore sends the backup and today's switch", calls[-1] == ("bot_restore", {"backup": DATA, "new_writer": "github"}))

    before = len(calls)
    for value in ("short", "a" * 23, "a" * 30 + "\n" + "b" * 30):
        os.environ["BACKUP_PASSWORD"] = value
        check(f"a weak password is refused before anything is read ({len(value)} characters)", "at least 24" in raises(backup.make, folder) and len(calls) == before)
    for name in ("BACKUP_PASSWORD", "SUPABASE_SECRET_KEY"):
        os.environ.update(BACKUP_PASSWORD=PASSWORD, SUPABASE_SECRET_KEY="k")
        os.environ[name] = ""
        mode["storage"] = "github"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            skipped = backup.make(folder) is None
        check(f"before the switch, a missing {name} is a warning", skipped and f"::warning::No backup made: {name}" in out.getvalue())
        mode["storage"] = "supabase"
        check(f"after it, a missing {name} fails the job", name in raises(backup.make, folder))
    os.environ.update(BACKUP_PASSWORD=PASSWORD, SUPABASE_SECRET_KEY="k")
    for label, tables in {"no listings": {**DATA["tables"], "opportunities": []}, "a missing table": {k: v for k, v in DATA["tables"].items() if k != "seen_posts"}}.items():
        storage.rpc = lambda name, tables=tables, **args: {**DATA, "tables": tables}
        check(f"a backup with {label} is not stored", bool(raises(backup.make, folder)))
    check("after all of that there is still one file", len(list(Path(folder).iterdir())) == 1)

workflow = (REPO / ".github/workflows/backup.yml").read_text(encoding="utf-8")
uploads = [line.strip() for line in workflow.splitlines() if line.strip().startswith("path:")]
check("the workflow uploads only encrypted files", uploads == ["path: backup/*.json.gpg", "path: restore"])

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
