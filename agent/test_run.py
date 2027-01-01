#!/usr/bin/env python3
"""Offline tests for read_companies.py and run.py. No network, no
Groq key, no Telegram credentials -- the model is a stub and Telegram
is a recorder.

Requires node (same as publish.py's validation step does).

Run with:
    python test_run.py
"""

import json
import tempfile
from datetime import datetime
from functools import partial
from pathlib import Path

from check_listings import RIYADH
from extract import ModelError
from read_companies import ReadCompaniesError, read_companies
from run import MAX_PAGES, RunError, as_plain_text, fetch_new_posts, has_usable_external_link, is_usable_external_link, retry_delay_seconds, run
from state import DELIVERY_QUEUED, DELIVERY_SENT, delivery_status_of, load_pending, load_seen

from _console import use_utf8_stdout

# Sorting has its own tests; without this it would call the real Groq.
run = partial(run, sort_fn=lambda extracted, text: None)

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


print("retry timing: provider guidance is honored without unbounded waits")
check("ordinary failures use exponential fallback", retry_delay_seconds(ValueError("bad JSON"), 2) == 4)
check(
    "Groq Retry-After gets one safety second",
    retry_delay_seconds(ModelError("rate limited", retry_after_seconds=17.25), 1) == 18.25,
)
check(
    "provider delays are capped to keep the hourly job bounded",
    retry_delay_seconds(ModelError("rate limited", retry_after_seconds=3600), 1) == 60,
)


# Deliberately awkward: a trailing comma, a URL containing brackets and
# a comma, an Arabic name, a nested-looking string -- all the things a
# regex-based parser would get wrong.
COMPANIES_JS = '''// The site's opportunity data.
export const companies = [
  {
    name: "Saudi Water Authority | الهيئة السعودية للمياه",
    location: "Many, Saudi Arabia",
    applicationLink: "https://www.swa.gov.sa/ar/services?a=[1,2]&b=x,y",
    deadline: "2026-05-18",
    type: "CO-OP Training",
    isClosed: true,
    addedAt: "2026-05-14T00:00:00+03:00",
  },
  {
    name: "SSCL",
    applicationLink: "https://forms.office.com/pages/abc",
    type: "CO-OP Training",
    requiresLetter: true,
  },
];
'''


def write_companies(dirpath: Path, source: str = COMPANIES_JS) -> Path:
    p = dirpath / "companies.js"
    p.write_text(source, encoding="utf-8")
    return p


def stub_model(response: dict):
    def _fn(prompt: str) -> str:
        return json.dumps(response, ensure_ascii=False)
    return _fn


def opportunity_json(**overrides) -> dict:
    base = {
        "is_opportunity": True, "reason_excluded": None, "type": "internship",
        "company": "New Co", "title": "Summer Internship",
        "description": None,
        "url": "https://newco.example.com/apply", "contact": None,
        "requires_letter": False, "deadline": None, "deadline_raw": None,
        "location": "Riyadh, Saudi Arabia", "confidence": 0.9, "evidence": {},
    }
    base.update(overrides)
    return base


POST = {"channel": "@SALTRAI", "message_id": 5478, "permalink": "https://t.me/SALTRAI/5478",
        "posted_at": "2026-08-07T12:00:00+00:00", "text": "some post text",
        "links": ["https://newco.example.com/apply"], "has_media": False}


print("read_companies: node does the parsing, not a regex")
with tempfile.TemporaryDirectory() as tmp:
    path = write_companies(Path(tmp))
    cards = read_companies(path)
    check("read both cards", len(cards) == 2)
    check("Arabic name survives intact", cards[0]["name"].endswith("الهيئة السعودية للمياه"))
    check("a URL containing brackets and commas is read correctly, not truncated",
          cards[0]["applicationLink"] == "https://www.swa.gov.sa/ar/services?a=[1,2]&b=x,y")
    check("booleans come through as real booleans", cards[0]["isClosed"] is True and cards[1]["requiresLetter"] is True)
    check("a card without an optional field simply lacks the key", "deadline" not in cards[1])

with tempfile.TemporaryDirectory() as tmp:
    check_raises("missing file raises rather than returning []", ReadCompaniesError,
                 lambda: read_companies(Path(tmp) / "nope.js"))

    broken = Path(tmp) / "broken.js"
    broken.write_text("export const companies = [ {name: 'x'", encoding="utf-8")
    check_raises("syntactically broken JS raises", ReadCompaniesError, lambda: read_companies(broken))

    wrong = Path(tmp) / "wrong.js"
    wrong.write_text("export const companies = { not: 'an array' };", encoding="utf-8")
    check_raises("a non-array export raises", ReadCompaniesError, lambda: read_companies(wrong))

    nolink = Path(tmp) / "nolink.js"
    nolink.write_text('export const companies = [{ name: "X", type: "Internship" }];', encoding="utf-8")
    check_raises("a card missing applicationLink raises — dedupe would be unsafe without it",
                 ReadCompaniesError, lambda: read_companies(nolink))


print("\npre-Groq link gate")
check("a normal HTTPS application URL is usable", is_usable_external_link("https://careers.example.com/apply"))
check(
    "the source Telegram permalink is not an application URL",
    not is_usable_external_link("https://t.me/nobthacv1/2063"),
)
check(
    "Telegram subdomains are excluded too",
    not is_usable_external_link("https://www.t.me/nobthacv1"),
)
check("non-HTTP values are rejected", not is_usable_external_link("HR@example.com"))

with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    model_calls = []
    no_link_posts = [
        {
            **POST,
            "message_id": 2064,
            "text": "فرصة تدريب تعاوني — للتقديم HR@khita.tech",
            "links": [],
        },
        {
            **POST,
            "message_id": 2062,
            "text": "",
            "links": [],
            "has_media": True,
        },
        {
            **POST,
            "message_id": 2061,
            "links": ["https://t.me/nobthacv1"],
        },
    ]
    summary = run(
        "@nobthacv1", no_link_posts, str(companies),
        pending_path=str(tmpp / "pending.json"), ledger_path=str(tmpp / "published.json"),
        seen_path=str(tmpp / "seen.json"),
        model_fn=lambda prompt: model_calls.append(prompt)
        or (_ for _ in ()).throw(AssertionError("Groq must not be called")),
        send_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("Telegram must not be called")
        ),
    )
    check("text, media-only, and Telegram-link-only posts are pre-skipped", summary["skipped_no_link"] == 3)
    check("pre-skipped posts make zero Groq calls", model_calls == [])
    check("pre-skipped posts create no pending candidates", load_pending(tmpp / "pending.json") == {})
    check(
        "pre-skipped posts are marked seen once",
        load_seen(tmpp / "seen.json") == {"nobthacv1": [2061, 2062, 2064]},
    )

check(
    "the Lumi-style post passes the prefilter",
    has_usable_external_link(
        {"links": ["https://careers.lumirental.com/job/Co-op-Trainee/857246923/"]}
    ),
)


print("\nrun: a brand new opportunity gets sent for review")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    sent = []
    summary = run(
        "@SALTRAI", [POST], str(companies),
        pending_path=str(tmpp / "pending.json"), ledger_path=str(tmpp / "published.json"),
        seen_path=str(tmpp / "seen.json"),
        model_fn=stub_model(opportunity_json()),
        send_fn=lambda extracted, cid, post=None: sent.append(cid),
    )
    check("exactly one card was sent", summary["sent"] == 1 and sent == ["SALTRAI:5478"])
    check("it's now recorded as pending, awaiting an answer", "SALTRAI:5478" in load_pending(tmpp / "pending.json"))
    check("a successful immediate send is recorded", delivery_status_of(load_pending(tmpp / "pending.json")["SALTRAI:5478"]) == DELIVERY_SENT)
    check("the post is marked seen so the next run skips it", load_seen(tmpp / "seen.json") == {"SALTRAI": [5478]})


print("\nrun: re-running the same post sends nothing the second time")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    paths = {"pending_path": str(tmpp / "pending.json"), "ledger_path": str(tmpp / "published.json"),
             "seen_path": str(tmpp / "seen.json")}
    sent = []
    send_fn = lambda extracted, cid, post=None: sent.append(cid)
    run("@SALTRAI", [POST], str(companies), model_fn=stub_model(opportunity_json()), send_fn=send_fn, **paths)
    second = run("@SALTRAI", [POST], str(companies), model_fn=stub_model(opportunity_json()), send_fn=send_fn, **paths)
    check("nothing sent on the second run", second["sent"] == 0)
    check("counted as already handled", second["skipped_seen"] == 1)
    check("still only one message ever sent", sent == ["SALTRAI:5478"])


print("\nrun --defer-send: state is durable before any Telegram message")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    sent = []
    summary = run(
        "@SALTRAI", [POST], str(companies), defer_send=True,
        pending_path=str(tmpp / "pending.json"), ledger_path=str(tmpp / "published.json"),
        seen_path=str(tmpp / "seen.json"),
        model_fn=stub_model(opportunity_json()),
        send_fn=lambda extracted, cid, post=None: sent.append(cid),
    )
    check("deferred run sends nothing before the git push", sent == [] and summary["sent"] == 0)
    check("deferred run reports the queued candidate", summary["queued"] == 1 and summary["candidate_ids"] == ["SALTRAI:5478"])
    check("queued candidate is already durable in pending state", "SALTRAI:5478" in load_pending(tmpp / "pending.json"))
    check("deferred candidate is marked for automatic delivery", delivery_status_of(load_pending(tmpp / "pending.json")["SALTRAI:5478"]) == DELIVERY_QUEUED)
    check("queued post is marked seen in the same transaction", load_seen(tmpp / "seen.json") == {"SALTRAI": [5478]})


print("\nrun: an opportunity already published under the same link is a duplicate, not re-sent")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    sent = []
    summary = run(
        "@SALTRAI", [POST], str(companies),
        pending_path=str(tmpp / "pending.json"), ledger_path=str(tmpp / "published.json"),
        seen_path=str(tmpp / "seen.json"),
        # same applicationLink as SSCL, already on the site
        model_fn=stub_model(opportunity_json(company="SSCL", url="https://forms.office.com/pages/abc", type="coop")),
        send_fn=lambda extracted, cid, post=None: sent.append(cid),
    )
    check("nothing sent", sent == [])
    check("counted as a duplicate", summary["duplicate"] == 1)


print("\nrun: posts that aren't opportunities, or can't be published, are filtered out quietly")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    paths = {"pending_path": str(tmpp / "p.json"), "ledger_path": str(tmpp / "l.json"), "seen_path": str(tmpp / "s.json")}

    sent = []
    s1 = run("@SALTRAI", [POST], str(companies),
             model_fn=stub_model(opportunity_json(is_opportunity=False, reason_excluded="paid course ad", type=None, company=None, url=None)),
             send_fn=lambda e, c, post=None: sent.append(c), **paths)
    check("a paid-course ad is not sent", sent == [] and s1["not_opportunity"] == 1)

    sent2 = []
    s2 = run("@SALTRAI", [{**POST, "message_id": 5479}], str(companies),
             model_fn=stub_model(opportunity_json(url=None, contact={"type": "whatsapp", "value": "+966531058202"})),
             send_fn=lambda e, c, post=None: sent2.append(c), **paths)
    check("a WhatsApp-only post is not sent", sent2 == [] and s2["unpublishable"] == 1)

    sent3 = []
    s3 = run("@SALTRAI", [{**POST, "message_id": 5480}], str(companies),
             model_fn=stub_model(opportunity_json(type="job")),
             send_fn=lambda e, c, post=None: sent3.append(c), **paths)
    check("a plain job posting is not sent", sent3 == [] and s3["unpublishable"] == 1)


print("\nrun: a post the model mangles is counted as failed, never guessed at")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    sent = []
    model_calls = []
    summary = run(
        "@SALTRAI", [POST], str(companies),
        pending_path=str(tmpp / "p.json"), ledger_path=str(tmpp / "l.json"), seen_path=str(tmpp / "s.json"),
        model_fn=lambda prompt: model_calls.append(prompt) or "this isn't json at all",
        send_fn=lambda e, c, post=None: sent.append(c),
        extraction_attempts=2,
    )
    check("nothing sent", sent == [])
    check("counted as failed", summary["failed"] == 1)
    check("retried extraction before giving up", len(model_calls) == 2)
    check("failed extraction is not marked seen, so the next hourly run retries it", load_seen(tmpp / "s.json") == {})


print("\nrun: permanent provider errors stop further model calls but leave posts unseen")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    model_calls = []

    def denied_model(prompt):
        model_calls.append(prompt)
        raise ModelError("Groq rejected GROQ_API_KEY (HTTP 401)", retryable=False)

    summary = run(
        "@SALTRAI", [POST, {**POST, "message_id": 5479}], str(companies),
        pending_path=str(tmpp / "p.json"), ledger_path=str(tmpp / "l.json"), seen_path=str(tmpp / "s.json"),
        model_fn=denied_model, extraction_attempts=3,
    )
    check("only one provider request was made", len(model_calls) == 1)
    check("the provider block is reported", summary["provider_blocked"] and summary["failed"] == 1)
    check("both posts remain eligible after the key is fixed", load_seen(tmpp / "s.json") == {})


print("\nrun: per-post json_validate_failed does not block subsequent posts")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    model_calls = []
    sent = []

    def flaky_json_model(prompt, json_mode=True):
        model_calls.append(prompt)
        if "poison post" in prompt:
            raise ModelError(
                "Groq returned HTTP 400 (json_validate_failed): model output did not validate as JSON.",
                retryable=True,
                status_code=400,
                error_code="json_validate_failed",
            )
        return json.dumps(opportunity_json(company="Healthy Co"), ensure_ascii=False)

    summary = run(
        "@nobthacv1",
        [
            {**POST, "channel": "@nobthacv1", "message_id": 2368, "text": "poison post"},
            {**POST, "channel": "@nobthacv1", "message_id": 2369, "text": "good post"},
        ],
        str(companies),
        pending_path=str(tmpp / "p.json"), ledger_path=str(tmpp / "l.json"), seen_path=str(tmpp / "s.json"),
        model_fn=flaky_json_model,
        send_fn=lambda extracted, cid, post=None: sent.append(cid),
        extraction_attempts=2,
    )
    check("poison post retried twice then skipped without blocking provider", not summary["provider_blocked"] and summary["failed"] == 1)
    check("subsequent post was still extracted and sent", summary["sent"] == 1 and sent == ["nobthacv1:2369"])
    check("only the succeeded post is marked seen", load_seen(tmpp / "s.json") == {"nobthacv1": [2369]})
    check("the reason is kept for the workflow", summary["failures"] == [
        "nobthacv1:2368: Groq returned HTTP 400 (json_validate_failed): model output did not validate as JSON."])


def scan(folder: Path, posts: list[dict], model_fn, **options) -> dict:
    return run(
        "@SALTRAI", posts, str(write_companies(folder)), pending_path=str(folder / "p.json"),
        ledger_path=str(folder / "l.json"), seen_path=str(folder / "s.json"), model_fn=model_fn,
        send_fn=lambda extracted, cid, post=None: None, **options)


print("\nrun: a post whose JSON always fails is read without Groq's JSON mode")
with tempfile.TemporaryDirectory() as tmp:
    modes = []

    def strict_fails(prompt, json_mode=True):
        modes.append(json_mode)
        if json_mode:
            raise ModelError("bad JSON", status_code=400, error_code="json_validate_failed")
        if modes.count(False) < 4:
            raise ModelError("slow down", status_code=429, error_code="rate_limit_exceeded")
        return json.dumps(opportunity_json(), ensure_ascii=False)

    summary = scan(Path(tmp), [POST], strict_fails, extraction_attempts=3)
    check("it turns JSON mode off, waits out the rate limit and succeeds",
          modes == [True, False, False, False, False] and summary["sent"] == 1 and summary["failed"] == 0)

print("\nrun: a burst of posts is spread over several runs")
with tempfile.TemporaryDirectory() as tmp:
    burst = [{**POST, "message_id": n, "links": [f"https://newco.example.com/{n}"]} for n in range(1, 8)]
    burst.insert(4, {**POST, "message_id": 100, "links": []})
    asked = []

    def plain_course(prompt):
        asked.append(prompt)
        return json.dumps(opportunity_json(is_opportunity=False), ensure_ascii=False)

    first = scan(Path(tmp), burst, plain_course, max_extractions=3)
    check("the first run stops at its limit and says how many are left", len(asked) == 3 and first["waiting"] == 4)
    check("nothing after that point is marked handled", load_seen(Path(tmp) / "s.json") == {"SALTRAI": [1, 2, 3]})
    scan(Path(tmp), burst, plain_course, max_extractions=3)
    last = scan(Path(tmp), burst, plain_course, max_extractions=3)
    check("the next runs finish it, reading each post once", len(asked) == 7 and last["waiting"] == 0)

print("\nrun: a post whose deadline has passed sends no card")
for now, kept, label in [
    (datetime(2026, 12, 4, 0, 1, tzinfo=RIYADH), 0, "the day after the deadline it is dropped"),
    (datetime(2026, 12, 3, 23, 0, tzinfo=RIYADH), 1, "on the last day it is still sent"),
]:
    with tempfile.TemporaryDirectory() as tmp:
        late = stub_model(opportunity_json(deadline="2026-12-03", deadline_raw="3 Dec"))
        summary = scan(Path(tmp), [POST], late, now=now)
        check(label, summary["sent"] == kept and summary["expired"] == 1 - kept and len(load_pending(Path(tmp) / "p.json")) == kept)
        check("and it isn't read again", load_seen(Path(tmp) / "s.json") == {"SALTRAI": [5478]})

print("\nfetch_new_posts: posts older than the first page aren't missed")


class Channel:
    def __init__(self, newest: int, broken_at: int = 0):
        self.newest, self.broken_at, self.calls = newest, broken_at, 0

    def __call__(self, channel, limit, before=None):
        self.calls += 1
        if self.calls == self.broken_at:
            raise RunError("Telegram is down")
        end = (before or self.newest + 1) - 1
        return [{"message_id": n} for n in range(max(1, end - limit + 1), end + 1)]


def ids(feed: Channel, seen: list[int], pages: int = 3) -> list[int]:
    return [post["message_id"] for post in fetch_new_posts("@SALTRAI", 20, {"SALTRAI": seen} if seen else {}, pages, fetch=feed)]


feed = Channel(500)
check("it always looks 3 pages back, so an old gap is found", ids(feed, list(range(1, 501))) == list(range(441, 501)) and feed.calls == 3)
feed = Channel(500)
check("after a long break it goes back to the last handled post", ids(feed, [390]) == list(range(381, 501)))
feed = Channel(5000)
check("but not forever", len(ids(feed, [1])) == 20 * MAX_PAGES and feed.calls == MAX_PAGES)
feed = Channel(500)
check("a new channel starts with one page", len(ids(feed, [])) == 20 and feed.calls == 1)
check("the start of a channel is fine", ids(Channel(25), [25]) == list(range(1, 26)))
check("an older page that fails doesn't lose the newest posts", ids(Channel(500, broken_at=2), [500]) == list(range(481, 501)))


print("\nrun: repeated 429 exhaustion trips rate-limit circuit breaker while preserving earlier progress")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    model_calls = []
    sent = []

    def rate_limited_after_first(prompt):
        model_calls.append(prompt)
        if "first post" in prompt:
            return json.dumps(opportunity_json(company="First Co"), ensure_ascii=False)
        raise ModelError(
            "Rate limit hit.",
            retry_after_seconds=10,
            retryable=True,
            status_code=429,
            error_code="rate_limit_exceeded",
        )

    posts = [
        {**POST, "message_id": 1, "text": "first post"},
        {**POST, "message_id": 2, "text": "second post"},
        {**POST, "message_id": 3, "text": "third post"},
        {**POST, "message_id": 4, "text": "fourth post"},
    ]
    summary = run(
        "@SALTRAI",
        posts,
        str(companies),
        pending_path=str(tmpp / "p.json"), ledger_path=str(tmpp / "l.json"), seen_path=str(tmpp / "s.json"),
        model_fn=rate_limited_after_first,
        send_fn=lambda extracted, cid, post=None: sent.append(cid),
        extraction_attempts=2,
        max_consecutive_rate_limit_failures=2,
    )
    check("first post still succeeded and was sent", summary["sent"] == 1 and sent == ["SALTRAI:1"])
    check("circuit breaker tripped after 2 consecutive 429 failures", summary["rate_limited"] and not summary["provider_blocked"])
    check("fourth post was never attempted after circuit breaker tripped", len(model_calls) == 1 + 2 + 2)
    check("first post is marked seen while rate-limited posts stay unseen", load_seen(tmpp / "s.json") == {"SALTRAI": [1]})


print("\nrun: consistently missing an essential company field is handled once, not retried forever")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    model_calls = []
    summary = run(
        "@SALTRAI", [POST], str(companies),
        pending_path=str(tmpp / "p.json"), ledger_path=str(tmpp / "l.json"), seen_path=str(tmpp / "s.json"),
        model_fn=lambda prompt: model_calls.append(prompt) or json.dumps(
            opportunity_json(company=None), ensure_ascii=False
        ),
        extraction_attempts=3,
    )
    check("the model gets multiple chances before the post is skipped", len(model_calls) == 3)
    check("consistently unpublishable data is not a provider failure", summary["failed"] == 0)
    check("the unsafe card is counted as unpublishable", summary["unpublishable"] == 1)
    check("the post is marked handled so it cannot consume quota every hour", load_seen(tmpp / "s.json") == {"SALTRAI": [5478]})


print("\na stray letter at the end of a new link")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    opened = []

    def cleaner(link):
        opened.append(link)
        return "https://a.com/jobs/1"

    run(
        "@SALTRAI", [POST], str(companies), defer_send=True, clean_link_fn=cleaner,
        pending_path=str(tmpp / "p.json"), ledger_path=str(tmpp / "l.json"), seen_path=str(tmpp / "s.json"),
        model_fn=stub_model(opportunity_json()),
    )
    record = next(iter(json.loads((tmpp / "p.json").read_text(encoding="utf-8")).values()))
    check("the review card gets the cleaned link", len(opened) == 1 and record["extracted"]["url"] == "https://a.com/jobs/1")


print("\nas_plain_text: the dry-run preview is readable in a terminal")
sample = 'Name: A &amp; B\nLink: <a href="https://x.example.com/a">https://x.example.com/a</a>\n⚠️ check this'
plain = as_plain_text(sample)
check("link tags are unwrapped to just the URL", "https://x.example.com/a" in plain and "<a href" not in plain)
check("the URL isn't duplicated", plain.count("https://x.example.com/a") == 1)
check("escaped entities are turned back into real characters", "A & B" in plain)
check("no HTML tags remain at all", "<" not in plain and ">" not in plain)


print("\nrun --dry-run: sends nothing and writes nothing at all")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    sent = []
    summary = run(
        "@SALTRAI", [POST], str(companies), dry_run=True,
        pending_path=str(tmpp / "pending.json"), ledger_path=str(tmpp / "published.json"),
        seen_path=str(tmpp / "seen.json"),
        model_fn=stub_model(opportunity_json()),
        send_fn=lambda e, c, post=None: sent.append(c),
    )
    check("reports what it would have sent", summary["sent"] == 1)
    check("but sent nothing", sent == [])
    check("wrote no pending file", not (tmpp / "pending.json").exists())
    check("wrote no seen file — a dry run must be repeatable", not (tmpp / "seen.json").exists())

print("\nrun: a post is sorted only when it will be shown, and before it is saved")
with tempfile.TemporaryDirectory() as tmp:
    tmpp = Path(tmp)
    companies = write_companies(tmpp)
    paths = {"pending_path": str(tmpp / "pending.json"), "ledger_path": str(tmpp / "published.json"),
             "seen_path": str(tmpp / "seen.json")}
    asked = []

    def sort_fn(extracted, text):
        asked.append(text)
        extracted.fields = ["engineering"]

    sent = []
    run("@SALTRAI", [POST], str(companies), sort_fn=sort_fn, model_fn=stub_model(opportunity_json()),
        send_fn=lambda e, c, post=None: sent.append(e.fields), **paths)
    check("the original post text is what gets sorted", asked == [POST["text"]])
    check("the card shows the fields and they are saved", sent == [["engineering"]]
          and load_pending(tmpp / "pending.json")["SALTRAI:5478"]["extracted"]["fields"] == ["engineering"])
    run("@SALTRAI", [{**POST, "message_id": 1}], str(companies), sort_fn=sort_fn,
        model_fn=stub_model(opportunity_json(url="https://forms.office.com/pages/abc")), **paths)
    check("a duplicate costs no second Groq call", len(asked) == 1)


passed = sum(results)
total = len(results)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    raise SystemExit(1)
