#!/usr/bin/env python3
"""Remove a stray Arabic letter or punctuation mark stuck to the end of
a new link, as in https://example.com/jobs/123ر -- posts often run the
link straight into the next word.

Used only on new links, before the duplicate check. Published links are
never changed: students' "applied" marks depend on them. The cleaned
link is used only if it really opens; otherwise the original is kept.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

from link_probe import OK, Probe, probe, site_of

_ARABIC = r"\u0600-\u06ff\u0750-\u077f\ufb50-\ufdff\ufe70-\ufeff"
_INVISIBLE = r"\u200b-\u200f\u202a-\u202e\u2066-\u2069"
_PUNCTUATION = re.escape(""".,;:!?'"*)]}>”“’»…""")
_TAIL = re.compile(rf"[{_ARABIC}{_INVISIBLE}{_PUNCTUATION}]+$")
_ENCODED_TAIL = re.compile(r"(?:%[89A-Fa-f][0-9A-Fa-f])+$")  # non-ASCII letters only
_PAIRS = {")": "(", "]": "[", "}": "{"}


def strip_stray_ending(link: str) -> str:
    """The link without its stray ending, or the link itself if the
    ending belongs there. Opens nothing.

    Real Arabic addresses are left alone: a whole Arabic word after "/"
    or "-" (/وظائف, /coop-تدريب) is part of the page's name. Stray text is
    glued to a Latin letter or digit, or is one lone letter after "/"."""
    encoded = _ENCODED_TAIL.search(link)
    plain = link[: encoded.start()] + unquote(encoded.group(0)) if encoded else link
    match = _TAIL.search(plain)
    if not match or not match.start():
        return link
    head, tail = plain[: match.start()], match.group(0)
    # "(...)" that closes inside the link is part of it.
    while tail and tail[0] in _PAIRS and head.count(_PAIRS[tail[0]]) > head.count(tail[0]):
        head, tail = head + tail[0], tail[1:]
    letters = re.sub(rf"[{_INVISIBLE}{_PUNCTUATION}،؛؟]", "", tail)
    if letters and not re.search(r"[A-Za-z0-9]$", head) and not (head.endswith("/") and len(letters) == 1):
        return link
    return head if tail and re.match(r"https?://[^/]+\.[A-Za-z]{2,}", head) else link


def _works(link: str, result: Probe) -> bool:
    # Google answers "not found" for a wrong form, so being asked to sign
    # in proves the form exists. Other sites ask before looking.
    signs_in = result.detail == "Needs sign-in" and site_of(link) == "Google Forms"
    return result.status == OK or signs_in


def clean_new_link(link: str, probe_fn=probe) -> str:
    cleaned = strip_stray_ending(link)
    if cleaned == link:
        return link
    if _works(cleaned, probe_fn(cleaned)):
        print(f"  [link]    removed a stray ending: {link} -> {cleaned}")
        return cleaned
    print(f"  [link]    kept {link}: the cleaned link could not be confirmed")
    return link
