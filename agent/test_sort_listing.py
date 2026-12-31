#!/usr/bin/env python3
"""Offline tests for sort_listing.py and sort_listings.py. Groq and every
web page are stand-ins.

Run: python test_sort_listing.py
"""

import json
import tempfile
from dataclasses import asdict
from pathlib import Path

from _console import use_utf8_stdout
from create_candidate import create_candidate
from extract import Extracted, ModelError, to_card
from link_probe import Page
from notify import format_card_message
from sort_listing import (
    BOTH, FIELDS, INTERNSHIP, SYSTEM_PROMPT, TAMHEER, Sorting, _is_public, ask, complete, hide_name, is_role, program_of, read_page, says, sort_ad, sort_extracted,
)
from sort_listings import BATCH, DailyLimit, apply_results, as_table, batches, retry, sort_listings, why
from state import load_pending, record_to_extracted
from storage import canon, put_card, read_records

use_utf8_stdout()
results: list[bool] = []


def check(label: str, condition: bool) -> None:
    print(f"  [{'pass' if condition else 'FAIL'}] {label}")
    results.append(bool(condition))


def replies(*answers):
    """A Groq stand-in: one answer per call, and the prompts it got."""
    queue, prompts = list(answers), []

    def model(prompt: str) -> str:
        prompts.append(prompt)
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps({"results": [{"id": n, **item} for n, item in enumerate(answer, 1)]}, ensure_ascii=False)

    model.prompts = prompts
    return model


def found(*fields, roles=(), all_majors=None) -> dict:
    return {"fields": [{"field": f, "quote": q} for f, q in fields], "roles": list(roles), "all_majors": all_majors}


NOTHING = found()
no_page = lambda link: ""
quiet = lambda seconds: None

print("only what the ad says is kept")
AD = "نبحث عن متدربين في تخصصات الحاسب والمحاسبة. Marketing Trainee, Data Analyst. Finance or related."
sorted_ = ask([AD], replies([found(
    ("tech", "الحاسب"), ("finance", "المحاسبة"), ("law", "القانون"), ("cooking", "Finance"), ("design", None), ("hr", ""),
    roles=["Data Analyst", "data analyst", "Lawyer", 5, "Marketing  Trainee"], all_majors="جميع التخصصات")]))[0]
check("fields with a real quote are kept, in the list's order", sorted_.fields == ["tech", "finance", "marketing"])
check("a field outside the list, or with an invented quote, is dropped", not {"law", "cooking", "design", "hr"} & set(sorted_.fields))
check("roles are copied from the ad, once each, never invented", sorted_.roles == ["Data Analyst", "Marketing Trainee"])
check("all majors needs its own words in the ad", sorted_.all_majors is False)
check("the reason is the ad's own words", sorted_.reasons == {"tech": "الحاسب", "finance": "المحاسبة", "marketing": "Marketing Trainee"})
both = ask(["Accounting, IT and all other majors"], replies([found(("finance", "Accounting"), all_majors="all other majors")]))[0]
check("listed majors and all majors can both be true", both.fields == ["finance"] and both.all_majors and both.specified)
check("part of a word is not a quote", not says("We need bright people", "right") and says("في المالية، والإدارة", "الادارة"))
vague = ["No specific specializations have been identified", "التخصصات غير محددة", "لم يتم تحديد تخصص"]
check("no majors named is not all majors", not any(ask([v], replies([found(all_majors=v)]))[0].all_majors for v in vague))
check("strange answers don't crash", ask(["x"], replies([{"fields": "tech", "roles": None, "all_majors": 7}]))[0].specified is False)
check("the prompt names exactly the fields in the list", all(f"\n  {key} " in SYSTEM_PROMPT for key in FIELDS) and len(FIELDS) == 12)

print("the employer is never a hint")
check("both of its names are hidden", hide_name("SAMI and الشركة_السعودية للصناعات hire. Samir too", "SAMI | الشركة السعودية للصناعات") == "[employer] and [employer] hire. Samir too")
model = replies([found(("law", "Atkins Law"))])


def completed(roles=(), **reasons) -> list[str]:
    sorting = Sorting(roles=list(roles), reasons=dict(reasons))
    complete(sorting)
    return sorting.fields


check("every clear major in a quoted list counts", completed(finance="Finance, Business Administration, Insurance, Cybersecurity, Law and Islamic Sharia") == ["tech", "finance", "business", "law"])
check("in Arabic too", completed(business="إدارة الأعمال، المحاسبة، والموارد البشرية وهندسة البرمجيات") == ["tech", "finance", "business", "hr"])
check("a role can name its field", completed(["Data Analyst"]) == ["tech"] and completed(["مهندس موقع"]) == [])
check("software engineering is not engineering", completed(tech="Software Engineering") == ["tech"] and completed(tech="Software Engineering and Civil Engineering") == ["tech", "engineering"])
check("parts of words don't count", completed(design="Lawn and salesforce design") == ["design"])
check("the kind of training is not a role", not any(map(is_role, ["COOP Trainee", "On-site CO-OP training", "برنامج تمهير", "التدريب التعاوني", "متدربة", "Paid full-time internship"])))
check("a real role is", all(map(is_role, ["Data Analyst", "Human Resources CO-OP Intern", "متدرب محاسبة", "Visiting Associate program"])))
result = sort_ad("Atkins Law is hiring trainees", "Atkins Law", "https://a.example/1", model_fn=model, read_page_fn=no_page, sleep=quiet)
check("the name never reaches Groq, so it can't be a quote", "Atkins" not in model.prompts[0] and result.fields == [])
check("[employer] itself is not evidence", ask(["[employer] hires"], replies([found(("law", "[employer]"))]))[0].fields == [])

print("Tamheer only when the ad says so")
check("Arabic and English", program_of("فرصة تمهير") == TAMHEER and program_of("Tamheer trainee") == TAMHEER)
check("graduates alone are not Tamheer", program_of("Fresh graduates program") == INTERNSHIP)
check("an ad with CO-OP and Tamheer is both",
      program_of("CO-OP, Summer Internship, and Tamheer") == program_of("تدريب تعاوني وتمهير") == BOTH)
check("CO-OP as past experience is not an offer", program_of("Tamheer engineer. Internships or co-op placements are a plus") == TAMHEER)
check("saying it is not Tamheer doesn't count", {program_of("CO-OP training, not Tamheer"), program_of("تدريب تعاوني، لا يشمل برنامج تمهير")} == {INTERNSHIP})

print("the application page is read only when the ad names nothing")
opened = []
page = lambda link: opened.append(link) or "Major\nNursing\nPharmacy"
result = sort_ad("Accounting trainee", "Co", "https://a.example/1", model_fn=replies([found(("finance", "Accounting"))]), read_page_fn=page, sleep=quiet)
check("not opened when the ad is enough", opened == [] and result.source == "ad")
result = sort_ad("Apply now", "Co", "https://a.example/1", model_fn=replies([NOTHING], [found(("health", "Nursing"))]), read_page_fn=page, sleep=quiet)
check("opened when it isn't", opened == ["https://a.example/1"] and result.fields == ["health"] and result.source == "page")
result = sort_ad("Apply now", "Co", "https://a.example/1", model_fn=replies([NOTHING]), read_page_fn=no_page, sleep=quiet)
check("still nothing: Not specified", not result.specified and result.roles == [])
side = lambda link: "Jobs\nBank\nTeller\nOther jobs: Tamheer at X"
check("Tamheer in a list of other jobs doesn't count", sort_ad("", "Co", "u", model_fn=replies([NOTHING]), read_page_fn=side, sleep=quiet).program == INTERNSHIP)
top = lambda link: "Tamheer program form\nYour major"
check("Tamheer in the form's title does", sort_ad("", "Co", "u", model_fn=replies([NOTHING]), read_page_fn=top, sleep=quiet).program == TAMHEER)

pair = lambda link: "برنامج التدريب التعاوني/ تمهير\nالتخصص"
check("a form for both is both", sort_ad("", "Co", "u", model_fn=replies([NOTHING]), read_page_fn=pair, sleep=quiet).program == BOTH)

print("a failure never stops a post")
modes: list[bool] = []


def strict_fails(prompt, json_mode=True):
    modes.append(json_mode)
    if json_mode:
        raise ModelError("bad JSON", status_code=400, error_code="json_validate_failed")
    return replies([found(("finance", "Accounting"))])(prompt)


check("broken JSON is retried without Groq's JSON mode", sort_ad("Accounting", "Co", "u", model_fn=strict_fails, read_page_fn=no_page, sleep=quiet).fields == ["finance"] and modes == [True, False])
waits = []
limited = lambda seconds: ModelError("rate limit", retry_after_seconds=seconds, status_code=429)
result = sort_ad("Accounting", "Co", "u", model_fn=replies(limited(3), [found(("finance", "Accounting"))]), read_page_fn=no_page, sleep=waits.append)
check("a short rate limit is waited out once", result.fields == ["finance"] and waits == [4])
result = sort_ad("تمهير", "Co", "u", model_fn=replies(limited(900)), read_page_fn=no_page, sleep=waits.append)
check("a long one leaves it Not specified, and Tamheer is still found", not result.specified and result.program == TAMHEER and waits == [4])
broken = lambda prompt: "not json"
check("an unusable answer too", not sort_ad("Accounting", "Co", "u", model_fn=broken, read_page_fn=no_page, sleep=quiet).specified)


def boom(*_args):
    raise RuntimeError("anything")


check("any other error too", not sort_ad("Accounting", "Co", "u", model_fn=boom, read_page_fn=boom, sleep=quiet).specified)

print("reading pages")


class Web:
    """Pages by address; remembers what was opened."""

    def __init__(self, pages: dict):
        self.pages, self.opened = pages, []

    def __call__(self, _session, url: str) -> Page:
        self.opened.append(url)
        status, target, body = self.pages[url]
        return Page(status, target or url, body.encode())


def read(pages: dict, link: str, is_public=lambda url: "10.0.0" not in url) -> tuple[str, list[str]]:
    web = Web(pages)
    return read_page(link, fetch=web, is_public=is_public), web.opened


check("LinkedIn is never opened", read({}, "https://www.linkedin.com/jobs/view/1") == ("", []))
text, opened = read({"https://bit.ly/a": (302, "https://sa.linkedin.com/jobs/1", "")}, "https://bit.ly/a")
check("nor through a short link", text == "" and opened == ["https://bit.ly/a"])
text, opened = read({"https://a.example/x": (302, "http://10.0.0.5/admin", "")}, "https://a.example/x")
check("a redirect into a private network is not followed", text == "" and opened == ["https://a.example/x"])
check("private and odd addresses are refused", not any(map(_is_public, (
    "http://127.0.0.1/", "http://169.254.169.254/latest", "http://[::1]/", "http://192.168.1.1/", "file:///etc/passwd", "http://localhost/"))))
loop = {f"https://a.example/{n}": (302, f"https://a.example/{n + 1}", "") for n in range(20)}
check("at most 5 redirects", len(read(loop, "https://a.example/0")[1]) == 6)
form = "https://docs.google.com/forms/d/e/1/viewform"
data = [None, ["Apply", [[1, "التخصص", None, 2, [[9, [["تمريض"], ["صيدلة"]]]]], [2, "Your name"]]]]
text, _ = read({form: (200, None, f"<script>var FB_PUBLIC_LOAD_DATA_ = {json.dumps(data)};</script>")}, form)
check("a Google Form's questions and choices are read", "التخصص" in text and "تمريض" in text)
office, office_data = "https://forms.office.com/r/1", "https://forms.office.com/data"
info = json.dumps({"Choices": [{"Description": "Law"}, {"Description": "Finance"}]})
text, _ = read({
    office: (200, None, f'<script>{{"prefetchFormUrl":"{office_data}"}}</script>'),
    office_data: (200, None, json.dumps({"form": {"title": "Coop", "questions": [{"title": "Major", "questionInfo": info}]}})),
}, office)
check("a Microsoft Form's too", text == "Coop\nMajor\nLaw\nFinance")
evil = office_data.replace("forms.office.com", "evil.example")
check("but not from another site", read({office: (200, None, f'{{"prefetchFormUrl":"{evil}"}}')}, office) == ("", [office]))
job = "https://jobs.example/1-trainee"
ld = json.dumps({"@type": "JobPosting", "title": "Law Trainee", "description": "&lt;p&gt;LLB students&lt;/p&gt;"})
text, _ = read({job: (200, None, f'<script type="application/ld+json">{ld}</script><p>Other jobs: Nurse</p>')}, job)
check("a job site's own description is used without its other jobs", "LLB students" in text and "Nurse" not in text)
text, _ = read({job: (200, None, "<title>Trainee</title><nav>Engineering jobs</nav><p>For IT students</p>")}, job)
check("menus are left out of ordinary pages", "IT students" in text and "Engineering" not in text)
check("a general careers page says nothing", read({job: (302, "https://jobs.example/careers", ""), "https://jobs.example/careers": (200, None, "Law, IT")}, job)[0] == "")
check("a missing page or a broken one says nothing", read({job: (404, None, "Law")}, job)[0] == "" and read({}, job)[0] == "")

print("the card")
extracted = Extracted(True, None, "tamheer", "Co", None, "https://a.example/1", None, False, None, None, None, 0.9)
check("an unsorted card says Not specified", "Program: Internship / CO-OP\nFields: Not specified\nRoles: Not specified" in format_card_message(extracted))
check("and publishes no empty keys", not {"program", "fields", "roles", "allMajors"} & set(to_card(extracted)))
sort_extracted(extracted, "تمهير IT, all majors. <b>Analyst</b>", model_fn=replies([found(("tech", "IT"), roles=["Analyst"], all_majors="all majors")]), sleep=quiet)
check("a sorted card shows it", "Program: Tamheer\nFields: Technology, All majors\nRoles: Analyst" in format_card_message(extracted))
card = to_card(extracted)
check("and publishes it", (card["program"], card["fields"], card["roles"], card["allMajors"]) == ("tamheer", ["tech"], ["Analyst"], True))
check("Tamheer posts are now published", extracted.route == "publish")
old = {k: v for k, v in asdict(extracted).items() if k not in ("program", "fields", "roles", "all_majors")}
check("cards queued before this change still open", record_to_extracted({"extracted": old}).program == INTERNSHIP)

print("/new cards are sorted from the application page")
with tempfile.TemporaryDirectory() as tmp:
    pending = str(Path(tmp) / "pending.json")
    calls = []

    def sort_fn(card, text):
        calls.append((card.url, text))
        card.fields = ["law"]

    options = dict(
        defer_send=True, pending_path=pending, ledger_path=str(Path(tmp) / "l.json"), clean_link_fn=lambda link: link,
        read_companies_fn=lambda _p: [], send_result_fn=lambda *a, **k: calls.append("failed"), sort_fn=sort_fn,
    )
    for _ in range(2):
        create_candidate("manual:1", "Co", "internship_or_coop", "https://a.example/1", **options)
    check("sorted once, and a workflow rerun is recognised", calls == [("https://a.example/1", "")])
    check("the fields are saved on the card", load_pending(pending)["manual:1"]["extracted"]["fields"] == ["law"])

print("sorting the existing listings")
cards = [
    {"name": "Closed", "applicationLink": "c", "isClosed": True, "description": {"en": "Law"}},
    {"name": "Closed empty", "applicationLink": "ce", "isClosed": True},
    {"name": "Open", "applicationLink": "o", "description": {"en": "Accounting", "ar": "المحاسبة تمهير"}},
    {"name": "Open empty", "applicationLink": "oe"},
    {"name": "Past", "applicationLink": "p", "deadline": "2020-01-01", "description": {"en": "Nursing"}},
]
saves, opened, done = [], [], {}
check("batches stay small", [len(b) for b in batches([(str(n), "x") for n in range(9)])] == [BATCH, BATCH, 1]
      and [len(b) for b in batches([("a", "x" * 5000), ("b", "x" * 5000)])] == [1, 1])


def smart(prompt: str) -> str:
    """Finds one field per ad by a word in it."""
    words = {"Accounting": "finance", "HR": "hr", "Law": "law", "Nursing": "health"}
    smart.calls += 1
    if smart.calls == smart.stop_at:
        raise limited(3600)
    return json.dumps({"results": [{"id": ad["id"], **found(*[(f, w) for w, f in words.items() if w in ad["text"]])} for ad in json.loads(prompt)]})


smart.calls, smart.stop_at = 0, 3
many = cards + [{"name": f"N{n}", "applicationLink": f"n{n}", "isClosed": True, "description": {"en": "Law"}} for n in range(6)]


def save(data):
    saves.append(dict(data))


options = dict(model_fn=smart, read_page_fn=lambda link, on_failure: opened.append(link) or "HR form", sleep=quiet)
try:
    sort_listings(many, done, save, **options)
    stopped = False
except DailyLimit:
    stopped = True
check("it stops at the daily limit with its work saved", stopped and saves and saves[-1] == done and 0 < len(done) < len(many))
check("open listings come first", {"o", "oe"} <= set(done) and "n5" not in done)
first = dict(done)
smart.stop_at = 0
sort_listings(many, done, save, **options)
check("the next run continues and finishes", len(done) == len(many) and all(done[k] == v for k, v in first.items()))
check("only an open listing's page is opened", opened == ["oe"] and done["oe"]["fields"] == ["hr"] and done["oe"]["source"] == "page")
check("a passed deadline counts as closed", done["p"]["open"] is False)
check("Tamheer is found in either language", done["o"]["program"] == TAMHEER)
check("each result has its reason", why(done["o"]) == "Finance & accounting: “Accounting”" and "no description" in why(done["ce"]))
calls_before = smart.calls
sort_listings(many, done, save, **options)
check("running it again asks nothing", smart.calls == calls_before)
half = lambda prompt: json.dumps({"results": []}) if len(json.loads(prompt)) > 1 else smart(prompt)
retried: dict = {}
sort_listings(many[:3], retried, save, model_fn=half, read_page_fn=lambda link, on_failure: "", sleep=quiet)
check("a bad batch answer is retried one by one", set(retried) == {"c", "ce", "o"} and retried["c"]["fields"] == ["law"])
later: dict = {}
only = [card for card in cards if card["applicationLink"] == "oe"]
sort_listings(only, later, save, model_fn=smart, read_page_fn=lambda link, on_failure: on_failure() or "", sleep=quiet)
check("a page that didn't open is marked", later["oe"]["page_failed"] and "didn't open" in why(later["oe"]))
sort_listings(only, later, save, **options)
check("and read on the next run", later["oe"]["fields"] == ["hr"] and "page_failed" not in later["oe"])


def reset(_session, _url):
    raise ConnectionError("reset")


failures: list[str] = []
check("a broken connection is reported, not raised", read_page("https://a.example/1", fetch=reset, is_public=lambda url: True, on_failure=lambda: failures.append("x")) == "" and failures == ["x"])

print("trying the missing ones again")
known = {
    "c": {**retried["c"]}, "oe": {"name": "OE", "open": True, "described": False, **asdict(Sorting()), "page_failed": True},
}
stock = [c for c in cards if c["applicationLink"] in ("c", "oe")] + [
    {"name": "New | <b>", "applicationLink": "new", "description": {"en": "Accounting"}},
    {"name": "Edited", "applicationLink": "edited", "description": {"en": "Law"}, "fields": ["design"]},
]
kept: list[dict] = []
found_now = retry(stock, known, lambda data: kept.append(dict(data)), model_fn=smart, read_page_fn=lambda link, on_failure: "HR form", sleep=quiet)
check("only missing and new listings are tried", set(found_now) == {"oe", "new"} and found_now["oe"]["fields"] == ["hr"])
check("the reviewed results stay as they were", known["oe"]["page_failed"] and "new" not in known and kept[0] == {} and kept[-1] == found_now)
same = retry(stock[:2], known, lambda data: None, model_fn=smart, read_page_fn=lambda link, on_failure: on_failure() or "", sleep=quiet)
check("a page that still doesn't open is no result", same == {})
table = as_table(found_now)
check("the table is safe to show", table.count("\n") == 4 and "New &lt;b&gt;" in table and "Human resources" in table)
check("an empty result says so", "Nothing new" in as_table({}))

print("loading the results")
SOURCE = '''const companyRecords = [
  {
    name: "Open",
    applicationLink: "o",
    description: {"en": "Accounting"},
  },
  {
    name: "Edited",
    applicationLink: "e",
    fields: ["design"],
  },
  {
    name: "Unknown",
    applicationLink: "u",
  },
];
export const companies = companyRecords;
'''
blank = {"program": INTERNSHIP, "fields": [], "roles": [], "all_majors": False}
load = {
    "o": {**blank, "program": TAMHEER, "fields": ["law", "tech"], "roles": ["محلل", 'A "B"'], "all_majors": True},
    "e": {**blank, "fields": ["law"]}, "u": blank, "gone": {**blank, "fields": ["law"]},
}
new, changed = apply_results(SOURCE, load)
after = {c["applicationLink"]: c for c in read_records(new)}
check("one listing is filled in", changed == 1 and after["o"] == {
    "name": "Open", "applicationLink": "o", "description": {"en": "Accounting"}, "program": "tamheer",
    "fields": ["tech", "law"], "roles": ["محلل", 'A "B"'], "allMajors": True})
check("a listing that already has fields is left alone", after["e"]["fields"] == ["design"] and "program" not in after["u"])
check("loading twice changes nothing", apply_results(new, load) == (new, 0))
both = {"u": {**blank, "program": BOTH, "fields": ["law"]}}
check("both programs are saved", {c["applicationLink"]: c for c in read_records(apply_results(SOURCE, both)[0])}["u"]["program"] == "both")
half_done = {"u": {**blank, "roles": ["Clerk"]}}
once, _ = apply_results(SOURCE, half_done)
later_found = {"u": {**blank, "program": TAMHEER, "fields": ["law"], "roles": ["Other"]}}
card_u = {c["applicationLink"]: c for c in read_records(apply_results(once, later_found)[0])}["u"]
check("a field found later is added without changing the rest", card_u["fields"] == ["law"] and card_u["roles"] == ["Clerk"] and "program" not in card_u)
check("empty values mean the same as none", canon({"applicationLink": "x", "fields": [], "allMajors": False, "program": INTERNSHIP}) == {"applicationLink": "x"})
back = put_card(new, after["o"], {"name": "Open", "applicationLink": "o", "description": {"en": "Accounting"}})
check("they can be taken out again", read_records(back)[0] == {"name": "Open", "applicationLink": "o", "description": {"en": "Accounting"}})

print(f"\n{sum(results)}/{len(results)} checks passed")
raise SystemExit(0 if all(results) else 1)
