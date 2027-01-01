#!/usr/bin/env python3
"""Open one application link and say whether it still looks alive.

Four possible answers:

  ok        the page answered normally
  dead      404/410, a redirect to a general careers page, or visible
            text saying applications are closed
  unknown   blocked, rate limited, timed out, or a sign-in page -- this
            is never evidence that a listing is closed
  linkedin  a LinkedIn link; those pages are never fetched

This only reads public pages. It never signs in and never submits a
form. It decides nothing about the site: check_listings.py does that.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

OK, DEAD, UNKNOWN, LINKEDIN = "ok", "dead", "unknown", "linkedin"

MAX_REDIRECTS = 5
TIMEOUT = (8, 12)  # connect, read
MAX_SECONDS = 20  # per page, for servers that drip-feed a response
MAX_BYTES = 3_000_000
RETRY_PAUSES = (2, 5, 10)  # seconds before each of 3 retries, connection failures only
GIVE_UP_AFTER = 3  # links in a row on one site; the rest get one try each
SITE_PAUSE = 1.5  # seconds between requests to the same site
WORKERS = 8

# When this much fails to connect, the likely cause is our own network or
# a site blocking us, so those failures say nothing about the listings.
MAX_FAILED_SHARE = 0.20
MAX_FAILED_SITE_SHARE = 0.50
MIN_SITE_LINKS = 3  # "most links on one site" means nothing for 1 or 2 links
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; link-check/1.0)",
    "Accept-Language": "en,ar;q=0.8",
}


@dataclass
class Probe:
    status: str
    detail: str
    failed: bool = False  # never got an answer: connection failure or timeout


@dataclass
class Page:
    status: int
    url: str
    body: bytes


# ----------------------------------------------------------- the URL


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _is_host(url: str, *domains: str) -> bool:
    host = _host(url)
    return any(host == d or host.endswith("." + d) for d in domains)


def site_of(url: str) -> str:
    """Links that end up at the same servers count as one site."""
    if _is_host(url, "forms.gle") or _is_google_form(url):
        return "Google Forms"
    if _is_microsoft_form(url):
        return "Microsoft Forms"
    return _host(url)


def is_linkedin(url: str) -> bool:
    return _is_host(url, "linkedin.com", "lnkd.in")


def _is_google_form(url: str) -> bool:
    return _is_host(url, "docs.google.com") and urlsplit(url).path.startswith("/forms/")


def _is_microsoft_form(url: str) -> bool:
    return _is_host(url, "forms.office.com", "forms.cloud.microsoft", "forms.microsoft.com")


_LOCALE = re.compile(r"[a-z]{2}(?:[-_][a-z]{2,4})?")
_GENERAL_SEGMENTS = {
    "home", "index", "default", "career", "careers", "job", "jobs", "all-jobs", "search",
    "search-jobs", "job-search", "search-results", "job-search-results", "openings",
    "open-positions", "positions", "vacancies", "opportunities", "join-us", "work-with-us",
    "saudi-arabia", "ksa", "global", "الوظائف", "وظائف",
}
_APPLY_SEGMENTS = {"apply", "apply-now", "application", "form"}
# A short link always "redirects", and may always have pointed at a
# general page, so where it lands says nothing about the listing.
_SHORTENERS = ("share.google", "bit.ly", "forms.gle", "wkf.ms", "t.co", "tinyurl.com", "cutt.ly", "goo.gl")


def _segments(url: str) -> list[str]:
    path = unquote(urlsplit(url).path).lower()
    return [re.sub(r"\.(html?|aspx|php)$", "", part) for part in path.split("/") if part]


def _is_general(url: str) -> bool:
    return all(part in _GENERAL_SEGMENTS or _LOCALE.fullmatch(part) for part in _segments(url))


def redirected_to_general_page(original: str, final: str) -> bool:
    """True when a link to one specific job now lands on the company's
    home page, job list, or an explicit "not found" version of them."""
    before, after = _segments(original), _segments(final)
    if before == after or _is_general(original) or _is_host(original, *_SHORTENERS):
        return False
    query = parse_qs(urlsplit(final).query)
    if any(query.get(key, [""])[0].lower() == "true" for key in ("not_found", "error")):
        return True
    if _is_general(final):
        return True
    # /company/j/AB12 -> /company: the job's own part of the path is gone.
    dropped = [part for part in before[len(after):] if part not in _APPLY_SEGMENTS]
    return (
        _host(original) == _host(final)
        and before[: len(after)] == after
        and any(re.search(r"\d|-", part) for part in dropped)
    )


def _is_login(url: str) -> bool:
    if _is_host(url, "accounts.google.com", "login.microsoftonline.com", "login.live.com"):
        return True
    return any(part in ("login", "signin", "sign-in", "log-in") for part in _segments(url))


# ---------------------------------------------------------- the text

_CLOSED_TEXT = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"no longer available",
        r"no longer accepting (?:applications|applicants|responses|submissions|candidates)",
        r"no longer accepts? (?:applications|responses)",
        r"applications? (?:are|is|have|has)(?: now| been)* closed",
        r"(?:position|job|vacancy|role) (?:has been|is)(?: now| already)? (?:filled|closed|expired)",
        r"job (?:posting )?has expired",
        r"(?:position|job|vacancy|role) is no longer active",
        r"انتهى التقديم",
        r"انتهت (?:فترة|مدة) التقديم",
        r"التقديم مغلق",
        r"تم [اإ]غلاق (?:باب )?التقديم",
        r"لم يعد النموذج.{0,200}?يقبل ردود",
        r"(?:لم يعد|لا) يقبل (?:هذا )?(?:النموذج )?(?:[أا]ي )?(?:ال)?ردود",
    )
]
_TASHKEEL = re.compile(r"[\u064b-\u0652\u0640]")


def visible_text(body: bytes) -> str:
    """What a visitor could read. Pages ship every message they might
    ever show inside scripts and hidden blocks, "no longer accepting
    applicants" included, so those must not count. Neither do form
    choices and collapsed sections: job boards offer "applications are
    closed" as an option in their "report this ad" form on every job."""
    try:
        html = body.decode("utf-8")
    except UnicodeDecodeError:
        html = body  # not UTF-8 (or cut off mid-letter): let the parser work it out
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "template", "noscript", "head"]):
        tag.decompose()
    for tag in soup.select(
        '[hidden], [aria-hidden="true"], [style*="display:none"], [style*="display: none"], '
        "label, select, details:not([open])"
    ):
        if not tag.decomposed:
            tag.decompose()
    return _TASHKEEL.sub("", " ".join(soup.get_text(" ").split()))


def closed_phrase(text: str) -> str | None:
    for pattern in _CLOSED_TEXT:
        match = pattern.search(text)
        if match:
            return match.group(0)[:80]
    return None


# ---------------------------------------------------------- fetching


class Pacer:
    """Keeps requests to one site at least SITE_PAUSE seconds apart,
    counting redirects and retries, across all worker threads."""

    def __init__(self, pause: float = SITE_PAUSE, clock=time.monotonic, sleep=time.sleep):
        self.pause, self.clock, self.sleep = pause, clock, sleep
        self.next_slot: dict[str, float] = {}
        self.lock = threading.Lock()

    def wait(self, site: str) -> None:
        with self.lock:
            now = self.clock()
            slot = max(now, self.next_slot.get(site, now))
            self.next_slot[site] = slot + self.pause
        if slot > now:
            self.sleep(slot - now)


_PACER = Pacer()


def fetch_page(session: requests.Session, url: str) -> Page:
    """One GET, no redirects followed, bounded in time and size."""
    _PACER.wait(site_of(url))
    with session.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=False, stream=True) as response:
        location = response.headers.get("location")
        if response.is_redirect and location:
            return Page(response.status_code, urljoin(url, location), b"")
        body, started = b"", time.monotonic()
        for chunk in response.iter_content(65536):
            body += chunk
            if len(body) >= MAX_BYTES or time.monotonic() - started > MAX_SECONDS:
                break
        return Page(response.status_code, url, body)


def _microsoft_form(session, page: Page, fetch) -> Probe:
    """Microsoft Forms draws its page with JavaScript, so the closed
    message is not in the HTML. The page does name the public address it
    loads its data from, and that address answers "This form is closed"
    for a closed form. Only that status is looked at. Anything
    unexpected is unknown."""
    unreadable = Probe(UNKNOWN, "Microsoft Forms did not say whether the form is open")
    match = re.search(rb'"prefetchFormUrl"\s*:\s*("[^"]+")', page.body)
    if not match:
        return unreadable
    try:
        data_url = json.loads(match.group(1))
        if not _is_microsoft_form(data_url) or urlsplit(data_url).scheme != "https":
            return unreadable
        answer = fetch(session, data_url)
        data = json.loads(answer.body)
    except (ValueError, requests.RequestException):
        return unreadable
    if not isinstance(data, dict):
        return unreadable
    error = data.get("error")
    if isinstance(error, dict):
        if re.search(r"form is closed|no longer accept", str(error.get("message")), re.IGNORECASE):
            return Probe(DEAD, "Form no longer accepts responses")
        return unreadable
    form = data.get("form") if isinstance(data.get("form"), dict) else data
    if answer.status == 200 and form.get("status") == "Active":
        return Probe(OK, "Form is open")
    return unreadable


def _judge(session, original: str, page: Page, fetch) -> Probe:
    google_form = _is_google_form(page.url)
    if google_form and "closedform" in _segments(page.url):
        return Probe(DEAD, "Form no longer accepts responses")
    if page.status in (404, 410):
        return Probe(DEAD, f"Page not found ({page.status})")
    if google_form and page.status in (401, 403) and closed_phrase(visible_text(page.body)):
        return Probe(DEAD, "Form no longer accepts responses")
    if _is_login(page.url) and not _is_login(original):
        return Probe(UNKNOWN, "Needs sign-in")
    if page.status == 401:
        return Probe(UNKNOWN, "Needs sign-in")
    if page.status != 200:
        return Probe(UNKNOWN, f"Site answered {page.status}")
    if redirected_to_general_page(original, page.url):
        return Probe(DEAD, "Redirects to a general careers page")
    if _is_microsoft_form(page.url):
        return _microsoft_form(session, page, fetch)
    phrase = closed_phrase(visible_text(page.body))
    if phrase:
        return Probe(DEAD, "Form no longer accepts responses" if google_form else f"Page says “{phrase}”")
    return Probe(OK, "Page is up")


def _fetch_patiently(session, url: str, fetch, sleep, retry: bool) -> Page:
    """One request, retried after a pause when the connection fails. Only
    this request is retried, not the redirects that led to it."""
    for pause in RETRY_PAUSES if retry else ():
        try:
            return fetch(session, url)
        except requests.RequestException as exc:
            if isinstance(exc, ValueError):  # malformed address: retrying can't help
                raise
            sleep(pause)
    return fetch(session, url)


def probe(link: str, fetch=fetch_page, sleep=time.sleep, retry: bool = True) -> Probe:
    """Check one link. `fetch` is replaceable so tests need no network."""

    def patient_fetch(session, url):
        return _fetch_patiently(session, url, fetch, sleep, retry)

    url = link
    with requests.Session() as session:
        try:
            for _ in range(MAX_REDIRECTS + 1):
                if is_linkedin(url):
                    return Probe(LINKEDIN, "LinkedIn pages are not checked")
                if urlsplit(url).scheme not in ("http", "https"):
                    return Probe(UNKNOWN, "Not a web link")
                page = patient_fetch(session, url)
                if not 300 <= page.status < 400 or page.url == url:
                    return _judge(session, link, page, patient_fetch)
                url = page.url
            return Probe(UNKNOWN, "Too many redirects")
        except ValueError:
            return Probe(UNKNOWN, "The link is not a valid address")
        except requests.Timeout:
            return Probe(UNKNOWN, "Timed out", failed=True)
        except requests.RequestException:
            return Probe(UNKNOWN, "Could not connect", failed=True)


def probe_all(links: list[str], probe_fn=probe, workers: int = WORKERS) -> dict[str, Probe]:
    """Check links in parallel, but never two on the same site at once.
    Once a site keeps failing, its other links are not retried."""
    by_host = defaultdict(list)
    for link in dict.fromkeys(links):
        by_host[site_of(link)].append(link)
    results: dict[str, Probe] = {}
    lock = threading.Lock()

    def run(group: list[str]) -> None:
        failures = 0
        for link in group:
            try:
                result = probe_fn(link, retry=failures < GIVE_UP_AFTER)
            except Exception as exc:  # one odd page must not stop the daily check
                result = Probe(UNKNOWN, f"Check failed ({type(exc).__name__})")
            failures = failures + 1 if result.failed else 0
            with lock:
                results[link] = result

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(run, by_host.values()))
    return results


def discard_outages(results: dict[str, Probe]) -> tuple[dict[str, Probe], list[str]]:
    """Drop connection failures that look like an outage rather than dead
    listings. Returns (results to trust, warnings). A dropped link is
    treated as not checked at all today."""
    checked = {link: result for link, result in results.items() if result.status != LINKEDIN}
    failed = {link for link, result in checked.items() if result.failed}
    if checked and len(failed) / len(checked) > MAX_FAILED_SHARE:
        warning = (
            f"{len(failed)} of {len(checked)} links could not be reached. "
            "This looks like a network problem, so none of these failures were counted."
        )
        return {link: result for link, result in results.items() if link not in failed}, [warning]

    warnings, dropped = [], set()
    by_site = defaultdict(list)
    for link in checked:
        by_site[site_of(link)].append(link)
    for site, links in sorted(by_site.items()):
        down = failed.intersection(links)
        if len(links) >= MIN_SITE_LINKS and len(down) / len(links) > MAX_FAILED_SITE_SHARE:
            dropped |= down
            warnings.append(
                f"{site}: {len(down)} of {len(links)} links could not be reached. "
                "The site may be blocking the checker, so these failures were not counted."
            )
    return {link: result for link, result in results.items() if link not in dropped}, warnings
