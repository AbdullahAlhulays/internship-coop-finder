#!/usr/bin/env python3
"""Offline tests for link_probe.py. Every page is a stub -- no network.

Run with:
    python test_link_probe.py
"""

import json

import requests

from _console import use_utf8_stdout
from link_probe import (
    DEAD,
    LINKEDIN,
    OK,
    UNKNOWN,
    Pacer,
    Page,
    Probe,
    closed_phrase,
    discard_outages,
    probe,
    probe_all,
    redirected_to_general_page,
    visible_text,
)

use_utf8_stdout()

results: list[bool] = []


def check(label: str, condition: bool) -> None:
    mark = "pass" if condition else "FAIL"
    print(f"  [{mark}] {label}")
    results.append(condition)


def site(pages: dict):
    """A fake web: url -> Page args, or an exception to raise."""
    visited = []

    def fetch(session, url):
        visited.append(url)
        answer = pages[url]
        if isinstance(answer, Exception):
            raise answer
        status, target_or_body = answer
        if 300 <= status < 400:
            return Page(status, target_or_body, b"")
        return Page(status, url, target_or_body.encode("utf-8"))

    fetch.visited = visited
    return fetch


def run(url, pages):
    return probe(url, fetch=site(pages), sleep=lambda seconds: None)


JOB = "https://careers.example.com/en/jobs/coop-12345"

print("status codes")
check("200 is ok", run(JOB, {JOB: (200, "<p>Apply now</p>")}).status == OK)
for code in (404, 410):
    check(f"{code} is dead", run(JOB, {JOB: (code, "")}).status == DEAD)
for code in (401, 403, 429, 500, 503):
    check(f"{code} is unknown, never dead", run(JOB, {JOB: (code, "no longer available")}).status == UNKNOWN)
check("timeout is unknown", run(JOB, {JOB: requests.Timeout()}) == Probe(UNKNOWN, "Timed out", failed=True))
check("connection error is unknown", run(JOB, {JOB: requests.ConnectionError()}).status == UNKNOWN)

flaky = iter([requests.ConnectionError(), Page(200, JOB, b"<p>Apply</p>")])


def flaky_fetch(session, url):
    answer = next(flaky)
    if isinstance(answer, Exception):
        raise answer
    return answer


check("a connection error is retried", probe(JOB, fetch=flaky_fetch, sleep=lambda s: None).status == OK)
fetch, pauses = site({JOB: requests.ConnectionError()}), []
check("a failure is marked as a connection failure", probe(JOB, fetch=fetch, sleep=pauses.append).failed)
check("3 retries, each after a longer pause", len(fetch.visited) == 4 and pauses == [2, 5, 10])
fetch = site({JOB: requests.ConnectionError()})
probe(JOB, fetch=fetch, sleep=pauses.append, retry=False)
check("retries can be switched off", len(fetch.visited) == 1)
script = iter([Page(302, "https://a.com/2", b""), requests.ConnectionError(), Page(200, "https://a.com/2", b"")])
asked = []


def shaky_second_hop(session, url):
    asked.append(url)
    answer = next(script)
    if isinstance(answer, Exception):
        raise answer
    return answer


again = probe("https://bit.ly/x", fetch=shaky_second_hop, sleep=lambda s: None)
check("after a redirect only the failed request is retried", again.status == OK and asked == ["https://bit.ly/x"] + ["https://a.com/2"] * 2)
check("a malformed address is not retried", not run("https://[bad", {}).failed)
fetch = site({JOB: (503, "")})
check("a real answer is not retried", not probe(JOB, fetch=fetch).failed and len(fetch.visited) == 1)

clock, slept = [0.0], []
pacer = Pacer(1.5, lambda: clock[0], slept.append)
for name in ("a", "a", "b", "a"):
    pacer.wait(name)
check("requests to one site are spaced out, other sites don't wait", slept == [1.5, 3.0])

print("\nLinkedIn is never fetched")
for link in (
    "https://www.linkedin.com/jobs/view/1/",
    "https://sa.linkedin.com/jobs/view/1",
    "https://lnkd.in/abc",
):
    fetch = site({})
    check(link, probe(link, fetch=fetch).status == LINKEDIN and fetch.visited == [])
fetch = site({"https://bit.ly/x": (302, "https://www.linkedin.com/jobs/view/1/")})
check(
    "a short link that leads to LinkedIn stops before LinkedIn",
    probe("https://bit.ly/x", fetch=fetch).status == LINKEDIN and fetch.visited == ["https://bit.ly/x"],
)
check(
    "a site that only mentions linkedin in its query is checked normally",
    run("https://a.com/job/1?utm_source=linkedin.com", {"https://a.com/job/1?utm_source=linkedin.com": (200, "")}).status == OK,
)

print("\nredirects")
GENERAL = [
    (JOB, "https://careers.example.com/en/jobs"),
    ("https://careers.x.com.sa/en/saudi-arabia/jobs/coop-training-110/", "https://careers.x.com.sa/en/home/"),
    ("https://jobs.x.com/de/stelle/riad/engineer-coop/9", "https://jobs.x.com/en"),
    ("https://apply.workable.com/co-3/j/BE8B2DD65F/", "https://apply.workable.com/co-3/?not_found=true"),
    ("https://boards.x.com/acme/j/BE8B2DD65F", "https://boards.x.com/acme"),
]
for before, after in GENERAL:
    check(f"general: {after}", redirected_to_general_page(before, after))
SPECIFIC = [
    ("https://www.amazon.jobs/en/jobs/10573069/data-center", "https://atoz.amazon/en-us/jobs/job/10573069"),
    ("https://t.gov.sa/jobs/detail/abc-37", "https://t.gov.sa/en/jobs/detail/abc-lm-37"),
    ("http://adra.sa/", "https://adra.sa/"),
    ("https://x.com/careers", "https://www.x.com/en/careers/"),
    ("https://x.com/jobs/12345/apply", "https://x.com/jobs/12345"),
    ("https://share.google/abc123", "https://x.com/careers"),
    (JOB, JOB + "?utm_source=a"),
]
for before, after in SPECIFIC:
    check(f"still the same job: {after}", not redirected_to_general_page(before, after))
check(
    "a dead redirect is reported as such",
    run(JOB, {JOB: (301, "/x"), "/x": (200, "")}).status == UNKNOWN,  # not a web link
)
check(
    "redirect to the job list is dead",
    run(JOB, {JOB: (302, "https://careers.example.com/en/jobs"), "https://careers.example.com/en/jobs": (200, "")})
    == Probe(DEAD, "Redirects to a general careers page"),
)
check(
    "redirect to a login page is unknown",
    run(JOB, {JOB: (302, "https://careers.example.com/login"), "https://careers.example.com/login": (200, "")}).status == UNKNOWN,
)
loop = {f"https://a.com/{i}": (302, f"https://a.com/{i + 1}") for i in range(9)}
check("more than 5 redirects is unknown", run("https://a.com/0", loop) == Probe(UNKNOWN, "Too many redirects"))

print("\nclosed text")
for text in (
    "This job is no longer available.",
    "We are no longer accepting applications",
    "Applications are now closed",
    "This position is no longer active",
    "انتهى التقديم على البرنامج",
    "التقديم مغلق",
    "التقديـــم مُغلق",
    "تم إغلاق التقديم",
):
    check(text, run(JOB, {JOB: (200, f"<h1>{text}</h1>")}).status == DEAD)
for text in ("سينتهي التقديم يوم الخميس", "ينتهي التقديم 20 يناير", "Applications close on 5 January", "التقديم مفتوح"):
    check(f"still open: {text}", closed_phrase(text) is None)
hidden = """<html><head><title>x</title></head><script>{"closed":"No longer accepting applicants"}</script>
<template>انتهى التقديم</template><div hidden>no longer available</div>
<div style="display:none">no longer available</div><p>Apply</p></html>"""
check("text a visitor can't see is ignored", run(JOB, {JOB: (200, hidden)}).status == OK)
report = """<p>قدّم الآن</p><details class="se-report"><summary>إبلاغ</summary><form>
<label><input type="radio"> الإعلان منتهي أو التقديم مغلق</label></form></details>"""
check("a job board's report form doesn't count", run(JOB, {JOB: (200, report)}).status == OK)
check("a closed Apply button does count", run(JOB, {JOB: (200, "<button disabled>التقديم مغلق</button>")}).status == DEAD)
check("visible text is kept", visible_text(hidden.encode()) == "Apply")

print("\nGoogle Forms")
FORM = "https://docs.google.com/forms/d/e/1FAI/viewform"
CLOSED = "https://docs.google.com/forms/d/e/1FAI/closedform"
NO_MORE = Probe(DEAD, "Form no longer accepts responses")
check("open form is ok", run(FORM, {FORM: (200, "<p>Name</p>")}).status == OK)
check("sign-in form is unknown", run(FORM, {FORM: (401, "يُرجى تسجيل الدخول")}) == Probe(UNKNOWN, "Needs sign-in"))
check("closedform redirect is dead", run(FORM, {FORM: (302, CLOSED), CLOSED: (200, "")}) == NO_MORE)
check("closedform is dead even behind sign-in", run(FORM, {FORM: (302, CLOSED), CLOSED: (401, "")}) == NO_MORE)
check("Arabic closed text is dead", run(FORM, {FORM: (200, "<p>لم يعد النموذج تدريب يقبل ردودًا.</p>")}) == NO_MORE)
check(
    "English closed text is dead",
    run(FORM, {FORM: (200, "<p>The form Training is no longer accepting responses.</p>")}) == NO_MORE,
)
SHORT = "https://forms.gle/abc"
check("forms.gle is followed", run(SHORT, {SHORT: (302, FORM), FORM: (302, CLOSED), CLOSED: (200, "")}) == NO_MORE)

print("\nMicrosoft Forms")
MS = "https://forms.cloud.microsoft/pages/responsepage.aspx?id=abc"
DATA = "https://forms.cloud.microsoft/formapi/api/t/users/u/light/runtimeForms('abc')"
PAGE = '<script>window.info = {"prefetchFormUrl":%s}</script>'
shell = PAGE % json.dumps(DATA)


def microsoft(status, body):
    return run(MS, {MS: (200, shell), DATA: (status, body)})


check("active form is ok", microsoft(200, '{"form": {"status": "Active"}}').status == OK)
check("closed form is dead", microsoft(403, '{"error": {"code": "5000", "message": "This form is closed."}}') == NO_MORE)
check("another error is unknown", microsoft(403, '{"error": {"message": "Sign in"}}').status == UNKNOWN)
check("an unreadable answer is unknown", microsoft(200, "<html>").status == UNKNOWN)
check("a page without the address is unknown", run(MS, {MS: (200, "<p>x</p>")}).status == UNKNOWN)
elsewhere = PAGE % json.dumps("https://evil.example.com/x")
check("an address on another site is not followed", run(MS, {MS: (200, elsewhere)}).status == UNKNOWN)

print("\nprobe_all")


def odd(link, retry):
    if link == "b":
        raise RuntimeError("boom")
    return Probe(OK, "")


answers = probe_all(["a", "b", "a"], probe_fn=odd)
check("every link gets one answer", set(answers) == {"a", "b"})
check("a crash on one link is unknown, not fatal", answers["b"].status == UNKNOWN and answers["a"].status == OK)

tries = []


def down(link, retry):
    tries.append(retry)
    return Probe(UNKNOWN, "Timed out", failed=True)


probe_all([f"https://forms.gle/{i}" for i in range(5)], probe_fn=down)
check("after 3 failures in a row a site's other links are tried once", tries == [True, True, True, False, False])

print("\noutages")
FAILED = Probe(UNKNOWN, "Could not connect", failed=True)


def day_of(**sites):
    """{"a": "ooff"} -> site a.com with two ok and two failed links."""
    answers = {"o": Probe(OK, ""), "f": FAILED, "s": Probe(UNKNOWN, "Needs sign-in"), "d": Probe(DEAD, "404")}
    return {
        f"https://{'forms.gle' if name == 'forms' else name + '.com'}/{i}": answers[letter]
        for name, letters in sites.items()
        for i, letter in enumerate(letters)
    }


def dropped(results):
    kept, warnings = discard_outages(results)
    return len(results) - len(kept), len(warnings)


check("exactly 20% failing is still counted", dropped(day_of(a="oooo", b="oooo", c="f", d="f")) == (0, 0))
check("more than 20% failing: all ignored, one warning", dropped(day_of(a="oooo", b="oooo", c="f", d="f", e="f")) == (3, 1))
mostly = day_of(a="o" * 40, forms="ffsf", c="f")
kept, warnings = discard_outages(mostly)
check("most of one site failing: only that site is ignored", len(mostly) - len(kept) == 3 and "https://c.com/0" in kept)
check("...its real answers still count", "https://forms.gle/2" in kept)
check("...and the warning names it", len(warnings) == 1 and warnings[0].startswith("Google Forms: 3 of 4"))
check("half of one site failing is still counted", dropped(day_of(a="o" * 40, forms="ffss")) == (0, 0))
check("a lone link on its own site is still counted", dropped(day_of(a="o" * 40, c="f")) == (0, 0))
check("dead pages are never treated as an outage", dropped(day_of(a="dddd")) == (0, 0))
linkedin = {f"https://www.linkedin.com/{i}": Probe(LINKEDIN, "") for i in range(50)}
check("LinkedIn links don't dilute the 20%", dropped({**linkedin, **day_of(a="oo", b="f")}) == (1, 1))
check("nothing checked: no warning", dropped(linkedin) == (0, 0))

passed, total = sum(results), len(results)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    raise SystemExit(1)
