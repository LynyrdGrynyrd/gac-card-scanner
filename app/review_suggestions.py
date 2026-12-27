"""Rank complete OCR readings for review, without changing a field or its confidence.

See bench/train_review_suggestions.py for the fit on fictional transcripts.
"""

import math
import re
from typing import NamedTuple

from rapidfuzz.fuzz import ratio

from . import _review_weights, boxes, parser
from .postfix import _dom, _public_mail
from .consistency import SHARED


class Candidate(NamedTuple):
    value: str
    source: str
    box: list | None
    reason: str
    features: tuple
    eligible: bool = True
    extends: bool = False


def _key(text):
    return "".join(c for c in (text or "").casefold() if c.isalnum())


def _box(line):
    b = line.get("box")
    if (
        isinstance(b, (list, tuple))
        and len(b) == 4
        and all(isinstance(x, (int, float)) and 0 <= x <= 1 for x in b)
        and min(b[2:]) > 0
        and b[0] + b[2] <= 1.0001
        and b[1] + b[3] <= 1.0001
    ):
        return list(b)
    return None


# Searching for a substring can turn a space inside a name, or an illegal
# character, into a plausible but wrong mailbox. Require the whole reading.
_MAIL = re.compile(
    r"(?:(?:e-?mail|mail|e)\s*:\s*)?"
    r"([a-z0-9_+'-]+(?:\.[a-z0-9_+'-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24})",
    re.I | re.ASCII,
)


def _named(login, first, last):
    return bool(
        first
        and len(last) >= 3
        and _key(login) in (first + last, first[:1] + last, last + first, last, first + last[:1])
    )


def _weaker_email(f, original, alternative):
    """Repeated OCR errors can outvote one good reading of a name or domain."""
    if not _MAIL.fullmatch(original):
        return False
    before, host = original.split("@")
    new, new_host = alternative.split("@")
    first, last = (_key(f.get(k)) for k in ("first_name", "last_name"))
    if before != new and (before in SHARED or _named(before, first, last)):
        if new not in SHARED and not _named(new, first, last):
            return True
    return host != new_host and _dom(f.get("website")) != new_host and host.rsplit(".", 1)[1] in parser.KNOWN_TLDS


def _emails(f, lines):
    site = _dom(f.get("website"))
    first, last = (_key(f.get(k)) for k in ("first_name", "last_name"))
    for line in lines:
        reads = line.get("readings") or [line.get("text")]
        supported = {}
        printed = {}
        for i, text in enumerate(reads[:3]):
            if text and len(text) <= 280 and (m := _MAIL.fullmatch(text.strip())):
                address = m[1].lower()
                if len(address) <= 254 and len(address.split("@")[0]) <= 64:
                    supported.setdefault(address, []).append(i)
                    printed.setdefault(address, m[1])
        for address, readers in supported.items():
            login, host = address.split("@")
            named = _named(login, first, last)
            same_site = site == host
            repeated = len(readers) >= 2
            if not (repeated or same_site or named):
                continue
            features = (
                repeated,
                len(readers) == 3,
                same_site,
                bool(site and not same_site),
                named,
                bool(first and last and not named),
                host.rsplit(".", 1)[1] in parser.KNOWN_TLDS,
                len(supported) > 1,
            )
            if repeated:
                reason = "More than one reading shows this address."
            elif same_site:
                reason = "The domain matches the website."
            else:
                reason = "The mailbox matches the name."
            yield Candidate(printed[address], "email", _box(line), reason, features)


def _near(a, b):
    """Stack lines only if the x ranges overlap and the text is of similar size."""
    x, y, w, h = a
    xx, yy, ww, hh = b
    return (
        0.5 * h <= yy - y <= h + 1.25 * max(h, hh)
        and min(x + w, xx + ww) - max(x, xx) >= 0.35 * min(w, ww)
        and 0.5 <= h / hh <= 2
    )


def _line_text(line, exclude):
    text = (line.get("text") or "").strip()
    if (
        not text
        or len(text) > 100
        or not text.isprintable()
        or len(text.split()) > 9
        or re.search(r"[@:/!?<>]|\d{3}|\b(?:our|your|we|you|since)\b", text, re.I)
        or parser.URL.search(text)
        or parser.STREET.search(text)
        or parser.LABEL.match(text)
        or parser._ROLE.search(text)
        or _key(text) in exclude
    ):
        return ""
    return text


def _companies(f, lines):
    domains = [_dom(f.get("website"))] + [a.rsplit("@", 1)[-1].casefold() for a in (f.get("emails") or [])[:4]]
    brands = {_key(d.split(".")[0]) for d in domains if "." in d and not _public_mail(d)}
    brands = {s for s in brands if len(s) >= 4}
    exclude = {_key(f.get(k)) for k in ("title", "department", "address", "other_address", "first_name", "last_name")}
    exclude.add(_key(f.get("first_name")) + _key(f.get("last_name")))
    texts = [_line_text(line, exclude) for line in lines]
    current = _key(f.get("company"))
    for i, (line, text) in enumerate(zip(lines, texts)):
        if not text:
            continue
        box = _box(line)
        spans = [(text, "line", box)]
        if i + 1 < len(lines) and texts[i + 1] and line.get("col") == lines[i + 1].get("col"):
            other = _box(lines[i + 1])
            if box and other and _near(box, other):
                spans.append((text + " " + texts[i + 1], "adjacent", boxes._union([box, other])))
        for value, source, area in spans:
            key = _key(value)
            if len(key) < 4 or key in exclude or len(value) > 100:
                continue
            firm = bool(parser.COMPANY.search(value))
            similar = max((ratio(key, b) / 100 for b in brands), default=0)
            pair = source == "adjacent"
            matched = key in brands
            # A tagline below a plausible company name should not be appended
            # simply because it is nearby. Look for evidence in the second line.
            suffix = pair and bool(
                parser.COMPANY.search(texts[i + 1])
                or re.search(
                    r"\b(?:cooperative|machining|manufacturers)$",
                    texts[i + 1],
                    re.I,
                )
            )
            features = (
                firm,
                similar,
                matched,
                any(key.startswith(b) for b in brands),
                bool(brands),
                pair,
                suffix,
                len(spans) > 1 and not pair,
                min(5, len(value.split())) / 5,
                min(2, line.get("rel_h") or 1) / 2,
            )
            if pair:
                extends = current in (_key(text), _key(texts[i + 1])) and (matched or _key(text) in brands)
                yield Candidate(
                    value, source, area, "Two nearby lines in the same column.", features, matched or suffix, extends
                )
            else:
                reason = "The name matches a contact domain." if matched else "Another possible company line."
                yield Candidate(
                    value, source, area, reason, features, similar >= 0.8 or firm and len(value.split()) > 1
                )


def _score(c, weights):
    logit = weights[0] + sum(w * x for w, x in zip(weights[1:], c.features, strict=True))
    return 1 / (1 + math.exp(-logit))


def _uncertain(f, k):
    conf = (f.get("confidence") or {}).get(k)
    return (
        not f.get(k)
        or k in (f.get("needs_review") or [])
        or (isinstance(conf, (int, float)) and conf < 0.6)
        or (k == "emails" and bool(f.get("email_evidence")))
    )


def suggest(fields, lines, *, skip=()):
    """At most two mailbox readings and one employer from upright, full-frame OCR."""
    if not lines:
        return []
    options = []
    for k, candidates, weights in (
        ("emails", _emails, _review_weights.EMAIL),
        ("company", _companies, _review_weights.COMPANY),
    ):
        uncertain = _uncertain(fields, k)
        if k in skip or (k == "emails" and not uncertain):
            continue
        current = fields.get(k)
        if k == "emails":
            if current and len(current) > 1:
                continue
            current = current[0] if current else ""
        normalize = str.casefold if k == "emails" else _key
        original = normalize(current or "")
        seen = set()
        ranked = sorted(candidates(fields, lines[:80]), key=lambda c: _score(c, weights), reverse=True)
        for c in ranked:
            key = normalize(c.value)
            if key == original or _score(c, weights) < 0.8:
                break
            # A domain-backed two-line employer may extend even a confidently
            # read fragment. All other suggestions require uncertainty.
            if key in seen or not c.eligible or not (uncertain or c.extends):
                continue
            if k == "emails" and _weaker_email(fields, original, key):
                continue
            options.append(dict(field=k, value=c.value, source=c.source, box=c.box, reason=c.reason))
            seen.add(key)
            if k == "company" or len(seen) >= 2:
                break
    return options
