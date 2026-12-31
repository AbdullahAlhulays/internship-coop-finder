#!/usr/bin/env python3
"""A daily encrypted copy of the whole database, and the way back.

Run by .github/workflows/backup.yml, see docs/SUPABASE.md. This repository
is public, so anyone can download what its jobs store. The copy is encrypted
with BACKUP_PASSWORD (AES-256, by gpg) before it is written to disk, and
only numbers of rows are printed.

  python agent/backup.py make FOLDER
  python agent/backup.py restore FILE --replace-everything

Any computer with gpg can open a backup without this script:

  gpg --decrypt fursati-backup-....json.gpg > backup.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import storage
from storage import StorageError

TABLES = ("companies", "opportunities", "pending_cards", "link_checks", "published_posts", "seen_posts")
MIN_PASSWORD = 24  # anyone may try to guess it, for as long as they like


def password() -> str:
    value = os.environ.get("BACKUP_PASSWORD", "").strip()
    if not value:
        raise StorageError("BACKUP_PASSWORD is missing (GitHub: Settings -> Secrets and variables -> Actions)")
    if len(value) < MIN_PASSWORD or "\n" in value:
        raise StorageError(f"BACKUP_PASSWORD must be one line of at least {MIN_PASSWORD} characters")
    return value


def _gpg(data: bytes, *args: str) -> bytes:
    # The password goes in through stdin, ahead of the data: never on the
    # command line, never in a file.
    command = ["gpg", "--batch", "--quiet", "--no-symkey-cache", "--pinentry-mode", "loopback", "--passphrase-fd", "0", *args]
    result = subprocess.run(command, input=password().encode() + b"\n" + data, capture_output=True)
    if result.returncode != 0:
        raise StorageError(f"gpg failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def encrypt(data: bytes) -> bytes:
    return _gpg(data, "--symmetric", "--cipher-algo", "AES256", "--s2k-digest-algo", "SHA512", "--s2k-count", "65011712")


def decrypt(data: bytes) -> bytes:
    return _gpg(data, "--decrypt")


def check(backup: dict) -> dict:
    tables = backup.get("tables") or {}
    missing = [name for name in TABLES if name not in tables]
    if missing:
        raise StorageError(f"the backup has no {', '.join(missing)}")
    if not tables["opportunities"]:
        raise StorageError("the backup has no listings")
    return backup


def make(folder: str) -> Path | None:
    missing = [name for name in ("SUPABASE_SECRET_KEY", "BACKUP_PASSWORD") if not os.environ.get(name, "").strip()]
    if missing:
        problem = f"No backup made: {' and '.join(missing)} not set (GitHub: Settings -> Secrets and variables -> Actions)"
        if storage.settings()["storage"] != "github":
            raise StorageError(problem)
        print(f"::warning::{problem}. GitHub is still the main storage.")
        return None
    password()  # before anything is read
    backup = check(storage.rpc("bot_backup"))
    plain = json.dumps(backup, ensure_ascii=False).encode()
    locked = encrypt(plain)
    if decrypt(locked) != plain:
        raise StorageError("the encrypted backup could not be opened again; nothing was stored")
    stamp = backup["taken_at"][:16].replace(":", "")
    path = Path(folder) / f"fursati-backup-{stamp}Z.json.gpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(locked)
    print(f"{path.name}: {len(locked) // 1024} KB, encrypted, opened again and checked")
    for name, rows in backup["tables"].items():
        print(f"  {name:<18}{len(rows):>6} rows")
    return path


def restore(path: str) -> None:
    """Replace the data in Supabase with a backup, all or nothing."""
    backup = check(json.loads(decrypt(Path(path).read_bytes())))
    print(f"Restoring the backup of {backup['taken_at']}")
    after = storage.rpc("bot_restore", backup=backup, new_writer=storage.settings()["storage"])

    def rows(source: dict, table: str) -> list[str]:
        return sorted(json.dumps(row, sort_keys=True) for row in source["tables"][table])

    different = [name for name in TABLES if rows(backup, name) != rows(after, name)]
    for name in TABLES:
        print(f"  {name:<18}{len(after['tables'][name]):>6} rows")
    if different:
        raise StorageError(f"restored, but not identical to the backup: {', '.join(different)}")
    print("Every row is identical to the backup.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Back up the database, or restore a backup.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("make").add_argument("folder")
    restore_parser = commands.add_parser("restore")
    restore_parser.add_argument("file")
    restore_parser.add_argument("--replace-everything", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        make(args.folder) if args.command == "make" else restore(args.file)
    except (StorageError, OSError, ValueError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
