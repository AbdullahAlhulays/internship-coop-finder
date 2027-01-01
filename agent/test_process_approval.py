#!/usr/bin/env python3
"""Offline tests for process_approval.py. Everything runs against
temp files and stub Telegram/state functions -- no network, no real
GROQ/Telegram credentials, no real repo files touched.

Run with:
    python test_process_approval.py
"""

import tempfile
from dataclasses import replace
from pathlib import Path

from dedupe import Decision
from extract import Extracted
from process_approval import ApprovalError, process_approval
from state import StateError, add_pending, save_link_checks

from _console import use_utf8_stdout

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


def stub_calls():
    """Records every call made to it; returns a dict-like recorder plus
    the three stand-in functions themselves."""
    calls = {"result": [], "rejected": [], "published": []}

    def send_result_fn(candidate_id, applied, detail=""):
        calls["result"].append({"candidate_id": candidate_id, "applied": applied, "detail": detail})

    def send_rejected_fn(candidate_id):
        calls["rejected"].append(candidate_id)

    def record_published_fn(link, posted_at, message_id, channel, path=None):
        calls["published"].append({"link": link, "posted_at": posted_at, "message_id": message_id, "channel": channel})

    return calls, send_result_fn, send_rejected_fn, record_published_fn


ARAMCO = Extracted(
    is_opportunity=True, reason_excluded=None, type="internship",
    company="Saudi Aramco", title="Summer Internship",
    url="https://careers.aramco.com/job/999", contact=None,
    requires_letter=False, deadline="2026-09-15", deadline_raw="١٥ سبتمبر",
    location="Dhahran, Saudi Arabia", confidence=0.95,
    description={
        "en": "Role\nSupport the engineering team.",
        "ar": "الدور\nدعم الفريق الهندسي.",
    }, evidence={},
)

APP_JSX = '''import React from "react";
const LAST_UPDATED = "June 2, 2026";
function App() { return <div>{LAST_UPDATED}</div>; }
export default App;
'''

COMPANIES_JS = '''export const companies = [
  {
    name: "SSCL",
    applicationLink: "https://forms.office.com/pages/abc",
    type: "CO-OP Training",
  },
];
'''


def make_temp_repo():
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    (root / "src" / "data").mkdir(parents=True)
    companies_path = root / "src" / "data" / "companies.js"
    app_path = root / "src" / "App.jsx"
    companies_path.write_text(COMPANIES_JS, encoding="utf-8")
    app_path.write_text(APP_JSX, encoding="utf-8")
    pending_path = root / "state" / "pending.json"
    ledger_path = root / "state" / "published.json"
    return tmp, companies_path, app_path, pending_path, ledger_path


print("reject: no files touched, no publish, distinct notification")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:1", ARAMCO, {"channel": "@SALTRAI", "message_id": 1}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    process_approval(
        "SALTRAI:1", "reject",
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
    )
    check("send_rejected_fn was called exactly once", calls["rejected"] == ["SALTRAI:1"])
    check("send_result_fn (success/failure) was never called for a reject", calls["result"] == [])
    check("companies.js untouched", companies_path.read_text(encoding="utf-8") == COMPANIES_JS)
    check("App.jsx untouched", app_path.read_text(encoding="utf-8") == APP_JSX)
    check("nothing recorded to the published ledger", calls["published"] == [])


print("\napprove (add): files updated correctly, ledger recorded, success notified")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:2", ARAMCO, {"channel": "@SALTRAI", "message_id": 2, "posted_at": "2026-08-07T11:00:00+00:00"}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    process_approval(
        "SALTRAI:2", "approve",
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
    )

    new_companies = companies_path.read_text(encoding="utf-8")
    check("new card was actually added to companies.js", "Saudi Aramco" in new_companies)
    check(
        "two manually supplied descriptions are preserved",
        '"en": "Role\\nSupport the engineering team."' in new_companies
        and '"ar": "الدور\\nدعم الفريق الهندسي."' in new_companies,
    )
    check("original SSCL card is untouched", "SSCL" in new_companies)

    new_app = app_path.read_text(encoding="utf-8")
    check("App.jsx is untouched because its date comes from company records", new_app == APP_JSX)

    check("success was reported for this candidate", calls["result"] == [{"candidate_id": "SALTRAI:2", "applied": True, "detail": ""}])
    check("published ledger got exactly one entry, for the right link",
          len(calls["published"]) == 1 and calls["published"][0]["link"] == "https://careers.aramco.com/job/999")


print("\napprove adds verified logo metadata without trusting the model for an image")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:logo", ARAMCO, {"channel": "@SALTRAI", "message_id": 24}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()
    logo_calls = []
    logos_dir = Path(tmp.name) / "public" / "company-logos"

    def resolve_logo_fn(company, application_url, *, output_dir):
        logo_calls.append((company, application_url, output_dir))
        return {"domain": "aramco.com", "file": "saudi-aramco.png"}

    process_approval(
        "SALTRAI:logo", "approve",
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn,
        record_published_fn=record_published_fn,
        resolve_logo_fn=resolve_logo_fn, logos_dir=str(logos_dir),
    )

    new_companies = companies_path.read_text(encoding="utf-8")
    check(
        "resolver receives only the reviewed company and application URL",
        logo_calls == [("Saudi Aramco", "https://careers.aramco.com/job/999", str(logos_dir))],
    )
    check(
        "logo metadata reaches the published company card",
        'logo: {"domain": "aramco.com", "file": "saudi-aramco.png"},' in new_companies,
    )


print("\nlogo lookup failure never blocks an approved opportunity")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:no-logo", ARAMCO, {"channel": "@SALTRAI", "message_id": 25}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    process_approval(
        "SALTRAI:no-logo", "approve",
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn,
        record_published_fn=record_published_fn,
        resolve_logo_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("logo host offline")),
    )

    new_companies = companies_path.read_text(encoding="utf-8")
    check("approved company is still published", "Saudi Aramco" in new_companies)
    check("failed lookup leaves logo metadata out", "logo:" not in new_companies)


print("\napprove translates the final Telegram-edited source text before publishing")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    edited = replace(
        ARAMCO,
        company="Edited Description Co",
        url="https://example.com/edited-description",
        description={"en": "Final text after my Telegram edit."},
    )
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:translated", edited, {"channel": "@SALTRAI", "message_id": 22}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()
    translation_inputs = []

    def translate_description_fn(extracted):
        translation_inputs.append(extracted.description)
        return replace(
            extracted,
            description={
                "en": extracted.description["en"],
                "ar": "النص النهائي بعد تعديلي في تيليجرام.",
            },
        )

    process_approval(
        "SALTRAI:translated", "approve",
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn,
        record_published_fn=record_published_fn,
        translate_description_fn=translate_description_fn,
    )

    new_companies = companies_path.read_text(encoding="utf-8")
    check(
        "translator receives the final pending value",
        translation_inputs == [{"en": "Final text after my Telegram edit."}],
    )
    check(
        "both final language versions reach the website",
        'description: {"en": "Final text after my Telegram edit.", "ar": "النص النهائي بعد تعديلي في تيليجرام."},' in new_companies,
    )


print("\napprove stops safely when the final description cannot be translated")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    single_language = replace(
        ARAMCO,
        company="Translation Failure Co",
        url="https://example.com/translation-failure",
        description={"en": "Final reviewed description."},
    )
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:translation-failure", single_language, {"channel": "@SALTRAI", "message_id": 23}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    check_raises(
        "translation failure aborts approval",
        ApprovalError,
        lambda: process_approval(
            "SALTRAI:translation-failure", "approve",
            companies_js_path=str(companies_path), app_jsx_path=str(app_path),
            pending_path=str(pending_path), ledger_path=str(ledger_path),
            send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn,
            record_published_fn=record_published_fn,
            translate_description_fn=lambda _extracted: (_ for _ in ()).throw(RuntimeError("translator unavailable")),
        ),
    )
    check("companies.js remains unchanged", companies_path.read_text(encoding="utf-8") == COMPANIES_JS)
    check("App.jsx remains unchanged", app_path.read_text(encoding="utf-8") == APP_JSX)
    check(
        "Telegram receives the translation failure reason",
        calls["result"] and calls["result"][0]["applied"] is False
        and "translator unavailable" in calls["result"][0]["detail"],
    )


print("\napprove (update): fills in a missing deadline on an existing card")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    sscl_extracted = Extracted(
        is_opportunity=True, reason_excluded=None, type="coop",
        company="SSCL", title=None, url="https://forms.office.com/pages/abc",
        contact=None, requires_letter=False, deadline="2026-09-01", deadline_raw=None,
        location=None, confidence=0.9, evidence={},
    )
    decision = Decision("update", "existing card has no deadline, this post has one", existing_index=0, changes={"deadline": "2026-09-01"})
    add_pending("SALTRAI:3", sscl_extracted, {"channel": "@SALTRAI", "message_id": 3}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    process_approval(
        "SALTRAI:3", "approve",
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
    )
    new_companies = companies_path.read_text(encoding="utf-8")
    check("deadline was filled in on the existing SSCL card", 'deadline: "2026-09-01",' in new_companies)
    check("an updated card records a timestamp for the site's Last updated display", 'contentUpdatedAt: "' in new_companies)
    check("no second SSCL card was created", new_companies.count('name: "SSCL"') == 1)
    check("success reported", calls["result"][0]["applied"] is True)


print("\napprove (update): approval-time translation is included in a description update")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    arabic_description = "المتطلبات: طالب جامعي ومهارات تواصل جيدة."
    sscl_extracted = Extracted(
        is_opportunity=True, reason_excluded=None, type="coop",
        company="SSCL", title=None, url="https://forms.office.com/pages/abc",
        contact=None, requires_letter=False, deadline=None, deadline_raw=None,
        location=None, confidence=0.95,
        description={"ar": arabic_description}, evidence={},
    )
    decision = Decision(
        "update",
        "existing card has no description, this post provides verified details",
        existing_index=0,
        changes={"description": {"ar": arabic_description}},
    )
    add_pending("SALTRAI:description-update", sscl_extracted, {"channel": "@SALTRAI", "message_id": 33}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    def translate_description_fn(extracted):
        return replace(
            extracted,
            description={
                "ar": extracted.description["ar"],
                "en": "Requirements: university student with good communication skills.",
            },
        )

    process_approval(
        "SALTRAI:description-update", "approve",
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn,
        record_published_fn=record_published_fn,
        translate_description_fn=translate_description_fn,
    )

    new_companies = companies_path.read_text(encoding="utf-8")
    check(
        "translated pair replaces the original one-language dedupe change",
        'description: {"ar": "المتطلبات: طالب جامعي ومهارات تواصل جيدة.", "en": "Requirements: university student with good communication skills."},' in new_companies,
    )


print("\napprove, but companies.js doesn't match the expected structure -- must fail loudly, change nothing")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    companies_path.write_text("export const somethingElse = [];\n", encoding="utf-8")  # no 'companies' array at all
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:4", ARAMCO, {"channel": "@SALTRAI", "message_id": 4}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    check_raises(
        "raises ApprovalError instead of silently doing nothing or guessing",
        ApprovalError,
        lambda: process_approval(
            "SALTRAI:4", "approve",
            companies_js_path=str(companies_path), app_jsx_path=str(app_path),
            pending_path=str(pending_path), ledger_path=str(ledger_path),
            send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
        ),
    )
    check("Abood was still notified of the failure, with the real reason", calls["result"] and calls["result"][0]["applied"] is False and "companies" in calls["result"][0]["detail"])
    check("the broken file was never touched further", companies_path.read_text(encoding="utf-8") == "export const somethingElse = [];\n")
    check("App.jsx also untouched -- both-or-neither, not a half-applied state", app_path.read_text(encoding="utf-8") == APP_JSX)
    check("nothing recorded to the published ledger on failure", calls["published"] == [])


print("\napprove, but the candidate isn't pending at all (stale / already-handled tap)")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()
    check_raises(
        "raises StateError, doesn't silently do nothing",
        StateError,
        lambda: process_approval(
            "GHOST:1", "approve",
            companies_js_path=str(companies_path), app_jsx_path=str(app_path),
            pending_path=str(pending_path), ledger_path=str(ledger_path),
            send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
        ),
    )
    check("Abood is still told something, not left wondering why nothing happened",
          calls["result"] and calls["result"][0]["applied"] is False)


print("\ndefer_notice: files still change, but nothing is announced until the caller pushes")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:6", ARAMCO, {"channel": "@SALTRAI", "message_id": 6}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    process_approval(
        "SALTRAI:6", "approve", defer_notice=True,
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
    )
    check("the card really was written to companies.js", "Saudi Aramco" in companies_path.read_text(encoding="utf-8"))
    check("but no 'Applied' message was sent — the push hasn't happened yet", calls["result"] == [])

print("\ndefer_notice on a reject: also stays quiet until the caller confirms")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:7", ARAMCO, {"channel": "@SALTRAI", "message_id": 7}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    process_approval(
        "SALTRAI:7", "reject", defer_notice=True,
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
    )
    check("no 'Rejected' message sent yet", calls["rejected"] == [])

print("\ndefer_notice does NOT suppress failure messages — a failure aborts, so there's no 'later' to send them")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    companies_path.write_text("export const somethingElse = [];\n", encoding="utf-8")
    decision = Decision("add", "no existing card has this application link")
    add_pending("SALTRAI:8", ARAMCO, {"channel": "@SALTRAI", "message_id": 8}, decision, path=pending_path)
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    check_raises(
        "still raises",
        ApprovalError,
        lambda: process_approval(
            "SALTRAI:8", "approve", defer_notice=True,
            companies_js_path=str(companies_path), app_jsx_path=str(app_path),
            pending_path=str(pending_path), ledger_path=str(ledger_path),
            send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
        ),
    )
    check("Abood is still told it failed, even with defer_notice on",
          calls["result"] and calls["result"][0]["applied"] is False)


print("\ntest-mode decisions exercise state but can never publish")
for test_action in ("approve", "reject"):
    tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
    with tmp:
        candidate_id = f"test:{test_action}-1"
        add_pending(
            candidate_id,
            ARAMCO,
            {"channel": "manual", "message_id": None},
            Decision("add", "synthetic test"),
            path=pending_path,
        )
        companies_before = companies_path.read_bytes()
        app_before = app_path.read_bytes()
        calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()
        test_results = []

        process_approval(
            candidate_id,
            test_action,
            companies_js_path=str(companies_path), app_jsx_path=str(app_path),
            pending_path=str(pending_path), ledger_path=str(ledger_path),
            send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn,
            send_test_result_fn=lambda cid, action: test_results.append((cid, action)),
            record_published_fn=record_published_fn,
        )

        from state import load_pending
        check(f"test {test_action} removes the pending card", candidate_id not in load_pending(pending_path))
        check(f"test {test_action} leaves companies.js byte-for-byte unchanged", companies_path.read_bytes() == companies_before)
        check(f"test {test_action} leaves App.jsx byte-for-byte unchanged", app_path.read_bytes() == app_before)
        check(f"test {test_action} never creates or edits the published ledger", not ledger_path.exists() and calls["published"] == [])
        check(f"test {test_action} uses only the explicit test confirmation", test_results == [(candidate_id, test_action)] and calls["result"] == [] and calls["rejected"] == [])

print("\ntest-mode defer_notice waits for the workflow push")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    add_pending("test:deferred", ARAMCO, {"channel": "manual"}, Decision("add", "synthetic test"), path=pending_path)
    test_results = []
    process_approval(
        "test:deferred", "approve", defer_notice=True,
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_test_result_fn=lambda cid, action: test_results.append((cid, action)),
    )
    check("test confirmation is deferred until after the state-removal push", test_results == [])


print("\nmany independent candidates: answering one never disturbs the others")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    from dataclasses import replace as dc_replace
    from state import load_pending

    for n in (1, 2, 3):
        add_pending(
            f"SALTRAI:{100 + n}",
            dc_replace(ARAMCO, company=f"Company {n}", url=f"https://example.com/apply/{n}"),
            {"channel": "@SALTRAI", "message_id": 100 + n},
            Decision("add", "no existing card has this application link"),
            path=pending_path,
        )
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    # Approve the middle one only.
    process_approval(
        "SALTRAI:102", "approve",
        companies_js_path=str(companies_path), app_jsx_path=str(app_path),
        pending_path=str(pending_path), ledger_path=str(ledger_path),
        send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
    )
    new_companies = companies_path.read_text(encoding="utf-8")
    check("only the approved company was published", "Company 2" in new_companies)
    check("the unanswered ones were NOT published", "Company 1" not in new_companies and "Company 3" not in new_companies)
    remaining = load_pending(pending_path)
    check("the other two are still pending, ready to answer whenever", sorted(remaining) == ["SALTRAI:101", "SALTRAI:103"])


print("\nunknown action")
tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
with tmp:
    calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()

    def pop_pending_fn_should_not_be_called(*a, **k):
        raise AssertionError("pop_pending_fn must not be called for an invalid action")

    check_raises(
        "an invalid action is rejected before ever touching state",
        ApprovalError,
        lambda: process_approval(
            "SALTRAI:5", "maybe",
            companies_js_path=str(companies_path), app_jsx_path=str(app_path),
            pending_path=str(pending_path), ledger_path=str(ledger_path),
            pop_pending_fn=pop_pending_fn_should_not_be_called,
            send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
        ),
    )


print("\napprove (update): a listing the daily check had closed is reopened")
for closed_by_check in (True, False):
    tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
    with tmp:
        link = "https://forms.office.com/pages/abc"
        companies_path.write_text(
            COMPANIES_JS.replace(f'"{link}",\n', f'"{link}",\n    isClosed: true,\n'), encoding="utf-8"
        )
        checks_path = Path(tmp.name) / "state" / "link_checks.json"
        if closed_by_check:
            save_link_checks({link: {"id": "0" * 12, "closed": {"on": "2026-08-01", "kind": "dead"}}}, checks_path)
        decision = Decision("update", "newer repost", existing_index=0, changes={"location": "Riyadh"})
        add_pending("SALTRAI:77", replace(ARAMCO, url=link), {"channel": "@SALTRAI", "message_id": 77}, decision, path=pending_path)
        calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()
        process_approval(
            "SALTRAI:77", "approve",
            companies_js_path=str(companies_path), app_jsx_path=str(app_path),
            pending_path=str(pending_path), ledger_path=str(ledger_path), link_checks_path=str(checks_path),
            send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
            translate_description_fn=lambda extracted: extracted,
        )
        text = companies_path.read_text(encoding="utf-8")
        if closed_by_check:
            check("closed by the check: visible again", "isClosed" not in text and 'location: "Riyadh"' in text)
            check("...and protected from the next check", "protected_until" in checks_path.read_text(encoding="utf-8"))
        else:
            check("closed by hand: stays closed", "isClosed: true" in text and 'location: "Riyadh"' in text)

print("\napprove: program, fields and roles from the card")
LINK = "https://forms.office.com/pages/abc"
for name, sorting, before, expected, absent in (
    ("an update brings its fields along", {"fields": ["law"], "roles": ["محلل"], "program": "tamheer"}, "",
     ['fields: ["law"]', 'roles: ["محلل"]', 'program: "tamheer"', "allMajors: false"], []),
    ("they replace the old ones as a whole", {"all_majors": True}, '    fields: ["tech"],\n',
     ["fields: []", "allMajors: true"], ["tech"]),
    ("Not specified never erases known fields", {}, '    fields: ["tech"],\n    program: "tamheer",\n',
     ['fields: ["tech"]', 'program: "tamheer"'], ["allMajors"]),
):
    tmp, companies_path, app_path, pending_path, ledger_path = make_temp_repo()
    with tmp:
        companies_path.write_text(COMPANIES_JS.replace(f'"{LINK}",\n', f'"{LINK}",\n{before}'), encoding="utf-8")
        decision = Decision("update", "newer repost", existing_index=0, changes={"location": "Riyadh"})
        add_pending("SALTRAI:78", replace(ARAMCO, url=LINK, **sorting), {"channel": "@SALTRAI", "message_id": 78}, decision, path=pending_path)
        calls, send_result_fn, send_rejected_fn, record_published_fn = stub_calls()
        process_approval(
            "SALTRAI:78", "approve",
            companies_js_path=str(companies_path), app_jsx_path=str(app_path),
            pending_path=str(pending_path), ledger_path=str(ledger_path),
            link_checks_path=str(Path(tmp.name) / "state" / "link_checks.json"),
            send_result_fn=send_result_fn, send_rejected_fn=send_rejected_fn, record_published_fn=record_published_fn,
            translate_description_fn=lambda extracted: extracted,
        )
        text = companies_path.read_text(encoding="utf-8")
        check(name, all(part in text for part in expected) and not any(part in text for part in absent))


passed = sum(results)
total = len(results)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    raise SystemExit(1)
