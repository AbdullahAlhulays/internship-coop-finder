#!/usr/bin/env python3
"""Step 5d: materialize a manually-created card (built through the
Telegram /new conversation) into a real pending candidate.

Not called by the webhook directly -- same separation as
process_approval.py. The webhook (TypeScript) only collects the six
fields conversationally (company, type, link, location, deadline,
letter) and, once all are answered, tells GitHub via
repository_dispatch (event_type "telegram-create"); this script is
what a GitHub Actions job runs in response.

Deliberately reuses the exact same dedupe.decide(), state.add_pending(),
and notify.send_candidate() a real extracted post goes through -- a
manually-typed company/link is just as capable of duplicating an
existing card as an AI-extracted one, and Abood still gets the
identical Approve/Reject/Set deadline/Edit review card either way,
not a second, less-tested path. This script never touches
companies.js/App.jsx itself -- that still only happens later, in
process_approval.py, after Abood approves the resulting card.

Usage (as GitHub Actions would call it):
    python create_candidate.py manual:171234 "Some Co" internship \
        https://example.com/apply --location "Riyadh, Saudi Arabia" \
        --deadline 2026-09-15 --requires-letter
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone

from clean_link import clean_new_link, strip_stray_ending
from dedupe import decide
from extract import Extracted, to_card
from notify import send_candidate, send_result
from sort_listing import sort_extracted
from read_companies import ReadCompaniesError, read_companies
from state import (
    DELIVERY_QUEUED,
    DELIVERY_SENT,
    PENDING_PATH,
    PUBLISHED_PATH,
    StateError,
    add_pending,
    delivery_status_of,
    load_ledger,
    load_pending,
    mark_delivery_sent,
    record_to_extracted,
)

from _console import use_utf8_stdout

use_utf8_stdout()

RIYADH = timezone(timedelta(hours=3))

COMPANIES_JS_PATH = "src/data/companies.js"


class CreateError(RuntimeError):
    """Something about creating this candidate failed. Abood is always
    notified on Telegram before this is raised -- the card he just
    typed in should never just silently vanish."""


def create_candidate(
    draft_id: str,
    company: str,
    type_: str,
    url: str,
    location: str | None = None,
    deadline: str | None = None,
    requires_letter: bool = False,
    defer_send: bool = False,
    companies_js_path: str = COMPANIES_JS_PATH,
    pending_path: str = PENDING_PATH,
    ledger_path: str = PUBLISHED_PATH,
    read_companies_fn=read_companies,
    load_ledger_fn=load_ledger,
    load_pending_fn=load_pending,
    decide_fn=decide,
    add_pending_fn=add_pending,
    mark_delivery_fn=mark_delivery_sent,
    send_candidate_fn=send_candidate,
    send_result_fn=send_result,
    clean_link_fn=clean_new_link,
    sort_fn=sort_extracted,
) -> None:
    """The injectable *_fn parameters exist for the same reason every
    other step in this pipeline has them: offline testing against
    stand-ins, no real repo file or network call needed to verify the
    logic. See test_create_candidate.py.

    defer_send=True queues the Telegram review card in pending.json but
    does not send it yet. If a later git push fails (another approval
    landed first), the workflow retries against fresh state without ever
    exposing a phantom card. Once the push succeeds, deliver_pending.py
    sends it and records Telegram's receipt; an outage leaves it queued
    for a future hourly run.
    """
    extracted = Extracted(
        is_opportunity=True,
        reason_excluded=None,
        type=type_,
        company=company,
        title=None,
        url=url,
        contact=None,
        requires_letter=requires_letter,
        deadline=deadline,
        deadline_raw=None,
        location=location,
        confidence=1.0,  # human-entered, not a model guess -- see extract.py's confidence routing
        evidence={"note": "created manually via Telegram /new"},
    )

    # Raises ValueError if type_ isn't one of the three real site
    # values -- shouldn't happen, since the bot only ever offers those
    # three via buttons, never free text (see webhook-logic.ts's
    # CONSTRAINED_CHOICES). Validate even on an idempotent workflow
    # rerun so corrupted saved state cannot turn invalid input into a
    # false success.
    card = to_card(extracted)

    # A workflow can be re-run after its first step committed the
    # candidate but the second (Telegram delivery) step failed. Treat
    # the exact same draft and fields as an idempotent success so the
    # workflow reaches its delivery step again. A reused id with different
    # fields is still a hard failure; never overwrite or guess.
    try:
        existing_record = load_pending_fn(pending_path).get(draft_id)
    except StateError as exc:
        detail = f"couldn't read {pending_path}: {exc}"
        send_result_fn(draft_id, applied=False, detail=detail)
        raise CreateError(detail) from exc
    if existing_record is not None:
        try:
            existing_extracted = record_to_extracted(existing_record)
        except Exception as exc:
            detail = f"{draft_id} already exists but its saved data is invalid: {exc}"
            send_result_fn(draft_id, applied=False, detail=detail)
            raise CreateError(detail) from exc
        if existing_extracted.url == strip_stray_ending(url):
            extracted.url = existing_extracted.url  # cleaned the first time
        for name in ("program", "fields", "roles", "all_majors"):  # sorted the first time
            setattr(extracted, name, getattr(existing_extracted, name))
        if existing_extracted != extracted:
            detail = f"{draft_id} already exists with different fields -- refusing to overwrite it"
            send_result_fn(draft_id, applied=False, detail=detail)
            raise CreateError(detail)
        if not defer_send and delivery_status_of(existing_record) == DELIVERY_QUEUED:
            response = send_candidate_fn(existing_extracted, draft_id, post=existing_record.get("post"))
            message_id = response.get("result", {}).get("message_id") if isinstance(response, dict) else None
            mark_delivery_fn(draft_id, message_id, path=pending_path)
        return

    try:
        existing = read_companies_fn(companies_js_path)
    except ReadCompaniesError as exc:
        detail = f"couldn't read {companies_js_path}: {exc}"
        send_result_fn(draft_id, applied=False, detail=detail)
        raise CreateError(detail) from exc

    extracted.url = clean_link_fn(extracted.url)
    card = to_card(extracted)
    ledger = load_ledger_fn(ledger_path)
    now_iso = datetime.now(RIYADH).isoformat(timespec="seconds")
    decision = decide_fn(card, now_iso, existing, ledger)

    if decision.action == "skip":
        # A genuine duplicate of something already on the site -- still
        # worth telling Abood plainly, rather than silently dropping
        # the card he just spent a minute typing in.
        detail = f"this looks like a duplicate of an existing card on the site: {decision.reason}"
        send_result_fn(draft_id, applied=False, detail=detail)
        raise CreateError(detail)

    # There is no ad text, so this reads the application page.
    sort_fn(extracted, "")

    post = {"channel": "manual", "message_id": None, "posted_at": now_iso, "permalink": None}

    try:
        add_pending_fn(
            draft_id, extracted, post, decision,
            path=pending_path, delivery_status=DELIVERY_QUEUED,
        )
    except StateError as exc:
        send_result_fn(draft_id, applied=False, detail=str(exc))
        raise

    if not defer_send:
        response = send_candidate_fn(extracted, draft_id, post=post)
        message_id = response.get("result", {}).get("message_id") if isinstance(response, dict) else None
        mark_delivery_fn(draft_id, message_id, path=pending_path)


def send_pending_candidate(
    draft_id: str,
    pending_path: str = PENDING_PATH,
    load_pending_fn=load_pending,
    send_candidate_fn=send_candidate,
    mark_delivery_fn=mark_delivery_sent,
) -> bool:
    """Send one queued card idempotently from committed pending state.

    Kept as a focused CLI/manual-recovery helper. Production workflows
    use deliver_pending.py, which adds batch retries, receipt files, and
    automatic recovery on the next hourly run.
    """
    pending = load_pending_fn(pending_path)
    record = pending.get(draft_id)
    if record is None:
        raise CreateError(f"{draft_id} isn't in {pending_path} -- can't send a card for a draft that was never committed")

    if delivery_status_of(record) == DELIVERY_SENT:
        return False

    extracted = record_to_extracted(record)
    response = send_candidate_fn(extracted, draft_id, post=record.get("post"))
    message_id = response.get("result", {}).get("message_id") if isinstance(response, dict) else None
    mark_delivery_fn(draft_id, message_id, path=pending_path)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Turn a completed /new draft into a real pending candidate.")
    parser.add_argument("draft_id")
    parser.add_argument("company", nargs="?", default=None)
    parser.add_argument("type", nargs="?", default=None)
    parser.add_argument("url", nargs="?", default=None)
    parser.add_argument("--location", default="")
    parser.add_argument("--deadline", default="")
    parser.add_argument("--requires-letter", action="store_true")
    parser.add_argument(
        "--defer-send", action="store_true",
        help="queue the Telegram card in pending.json; deliver_pending.py sends it only after the commit is pushed",
    )
    parser.add_argument(
        "--send-only", action="store_true",
        help="manual recovery helper: send one queued review card from committed pending state",
    )
    args = parser.parse_args()

    try:
        if args.send_only:
            send_pending_candidate(args.draft_id)
        else:
            if args.company is None or args.type is None or args.url is None:
                parser.error("company, type, and url are required unless --send-only is given")
            create_candidate(
                args.draft_id, args.company, args.type, args.url,
                location=args.location or None,
                deadline=args.deadline or None,
                requires_letter=args.requires_letter,
                defer_send=args.defer_send,
            )
    except (CreateError, StateError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
