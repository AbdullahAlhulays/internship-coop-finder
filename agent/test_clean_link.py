#!/usr/bin/env python3
"""Offline tests for clean_link.py.

Run with:
    python test_clean_link.py
"""

from _console import use_utf8_stdout
from clean_link import clean_new_link, strip_stray_ending
from link_probe import DEAD, LINKEDIN, OK, UNKNOWN, Probe

use_utf8_stdout()

results: list[bool] = []


def check(label: str, condition: bool) -> None:
    mark = "pass" if condition else "FAIL"
    print(f"  [{mark}] {label}")
    results.append(condition)


print("stray endings")
ATKINS = "https://www.careers.atkinsrealis.com/en/jobs/intern-r-163162"
for dirty, clean in (
    (ATKINS + "%D8%B1", ATKINS),
    (ATKINS + "ر", ATKINS),
    ("https://forms.gle/AbC123للتقديم", "https://forms.gle/AbC123"),
    ("https://a.com/jobs/1،", "https://a.com/jobs/1"),
    ("https://a.com/jobs/1).", "https://a.com/jobs/1"),
    ("https://a.com/jobs/1؟", "https://a.com/jobs/1"),
    ("https://a.com/jobs/1\u200f", "https://a.com/jobs/1"),
    ("https://a.com/jobs/و", "https://a.com/jobs/"),
    ("https://a.com/apply?id=7ر", "https://a.com/apply?id=7"),
    ("https://a.com/job/(coop)،", "https://a.com/job/(coop)"),
):
    check(dirty, strip_stray_ending(dirty) == clean)

print("\nendings that belong to the link")
for link in (
    "https://a.com/jobs/1",
    "https://a.com/jobs/",
    "https://a.com/وظائف",
    "https://a.com/jobs/coop-تدريب",
    "https://sgs.gov.sa/%D8%A7%D9%84%D9%85%D8%AA%D8%AF%D8%B1%D8%A8",
    "https://a.com/job/COOP-%28Internship%29",
    "https://a.com/job/x_(coop)",
    "https://a.com/f?id=abc==",
    "https://a.com/search/?q=",
):
    check(link, strip_stray_ending(link) == link)

print("\nonly used when the cleaned link works")
DIRTY, CLEAN = "https://a.com/jobs/1ر", "https://a.com/jobs/1"


def answer(result, seen=None):
    def probe_fn(link):
        if seen is not None:
            seen.append(link)
        return result

    return probe_fn


check("it opens: cleaned", clean_new_link(DIRTY, answer(Probe(OK, ""))) == CLEAN)
for result in (Probe(DEAD, ""), Probe(UNKNOWN, "Timed out", failed=True), Probe(UNKNOWN, "Needs sign-in"), Probe(LINKEDIN, "")):
    check(f"{result.status} {result.detail}: original kept", clean_new_link(DIRTY, answer(result)) == DIRTY)
check(
    "a Google form that asks for sign-in exists: cleaned",
    clean_new_link("https://forms.gle/abcر", answer(Probe(UNKNOWN, "Needs sign-in"))) == "https://forms.gle/abc",
)
seen = []
clean_new_link(CLEAN, answer(Probe(OK, ""), seen))
check("a clean link is not opened at all", seen == [])

passed, total = sum(results), len(results)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    raise SystemExit(1)
