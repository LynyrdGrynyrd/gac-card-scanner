"""Marks a field "Check" when the two text readers do not back each other up on it. Never changes a value.

Every printed line is read twice (PP-OCR gives the letters, Tesseract the word spacing), and a phone photo is read once
more after the card is cut out. Those extra readings used to be thrown away, so "Cowrtney Joseph" was shown as sure
although the other reader had "Courtney". Now a value is *backed* when BOTH readers saw it, letter for letter, on at
least one of the two passes, and *disputed* when one reader saw it and the other read the same line differently.

What that means differs per field. Share of wrong values among the disputed ones, on generated cards (rules only):
name 9 in 10, website, company and address about half, phone 1 in 7 (Tesseract misreads digits PP-OCR has right). So:
* name: marked when it is not backed, also when the second reader saw nothing at all;
* phone: marked for inconsistent numbers, labels, extensions and incomplete extension markers;
* title, company, department, website, address: marked when disputed. For a website also when the two passes found
  different ones.
Emails have their own rule (email_evidence.py). Switch off with READ_CHECK=0."""

import re
import unicodedata

from rapidfuzz import fuzz

from . import parser as P
from .merge import digits
from .surecheck import lower

SAME_LINE = 60  # % alike: from here on it is the same text read differently; below it the reader missed the line
MAX_MIDDLE = 2  # words between first and last name that the parser leaves out ("John Q. Smith")

# letters and digits that look the same in small print; only used where such a mix-up says nothing about the value
_STREET = str.maketrans({"0": "o", "1": "l", "i": "l", "|": "l", "5": "s"})
_DIGITS = str.maketrans(
    dict.fromkeys("oq", "0") | dict.fromkeys("il|]", "1") | dict.fromkeys("s§", "5") | {"z": "2", "b": "8"}
)


def _norm(text):
    """Lower case, without accents: the second reader knows English only and reads "Jürgen" as "Jurgen"."""
    text = unicodedata.normalize("NFKD", str(text or "").casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def _words(text, fold=None):
    """Runs of letters and runs of digits ("OH44308" is two words: PP-OCR often drops the space)."""
    return [w.translate(fold) if fold else w for w in re.findall(r"[^\W\d_]+|\d+", _norm(text))]


def _alike(value, line):
    """How much of `value` is in `line`, 0-99 (both already reduced to letters and digits)."""
    if not value or not line:
        return 0
    return min(99, fuzz.partial_ratio(value, line) if len(line) >= len(value) else fuzz.ratio(value, line))


# ---- how well a value fits a line: 100 = it is on the line letter for letter
def _match_text(value, line, fold=None):
    v, words = "".join(_words(value, fold)), _words(line, fold)
    joined, edges = "".join(words), {0}
    for w in words:
        edges.add(max(edges) + len(w))
    at = joined.find(v) if v else -1
    while at >= 0:
        if at in edges and at + len(v) in edges:  # whole words only: "epare Data" is not on the line "Prepare Data"
            return 100
        at = joined.find(v, at + 1)
    return _alike(v, joined)


def _match_street(value, line):
    return _match_text(value, line, _STREET)


def _match_digits(value, line):
    v, seen = value, re.sub(r"\D", "", _norm(line).translate(_DIGITS))
    return 100 if v and v in seen else _alike(v, seen)


def _match_name(value, line):
    """First and last name both there as whole words, in either order, with at most a middle name between them. In
    "Luke Taylor, Esq." the word after the comma is not a surname, so only "Taylor, Luke" may have a comma."""
    first, last = (r"[\W_]+".join(map(re.escape, _words(x))) for x in value)
    middle = rf"(?:[^\w,]+[^\W\d_]+){{0,{MAX_MIDDLE}}}[^\w,]+"
    if re.search(rf"\b{first}{middle}{last}\b|\b{last}\s*,?\s+{first}\b", _norm(line)):
        return 100
    return _match_text(" ".join(value), line)


def _units(lines):
    """One pass as [(first reader's text, [second reader's texts])]: every line, then every two neighbours joined (a long
    company name or job title is often printed on two lines)."""
    one = [(l["text"], l["second"]) for l in lines or [] if "second" in l]
    if not any(second for _, second in one):
        return []  # the second reader did not run, or failed on every line: that says nothing about the values
    return one + [(a + " " + c, [" ".join(p) for p in zip(b, d)]) for (a, b), (c, d) in zip(one, one[1:])]


class _Seen:
    """What the two readers saw of one value, over both passes."""

    def __init__(self, value, passes, match):
        self.first = self.second = near = False
        lines = exact = 0  # passes that have the value's line / passes where the first reader saw exactly the value
        for units in passes:
            fits = [(match(value, text), max((match(value, t) for t in second), default=0)) for text, second in units]
            here = any(a == 100 for a, _ in fits)
            self.first |= here
            self.second |= any(b == 100 for _, b in fits)
            near |= any(b >= SAME_LINE for _, b in fits)
            lines += any(max(f) >= SAME_LINE for f in fits)
            exact += here
        self.backed = self.first and self.second
        self.disputed = lines > 0 and not self.backed and (near or not self.first)
        self.wavers = exact < lines


# ---- the fields
def _address_parts(address):
    """Street, city and ZIP one by one. The state is left out: it comes from a fixed list."""
    out = []
    for part in re.split(r"[,\n]", address or ""):
        part = re.sub(r"\b[A-Z]{2}\.?(?=\s+\d{5}\b)", " ", part)
        zip_ = re.search(r"(?<!^)\b\d{5}(?:-\d{4})?\s*$", part)
        out += [part[: zip_.start()], zip_.group()] if zip_ else [part]
    return [p for p in out if len("".join(_words(p))) > 2]


def _name_doubt(f, passes):
    first, last = f.get("first_name") or "", f.get("last_name") or ""
    if not (_words(first) and _words(last)):
        return False  # a single word has a low confidence of its own
    s = _Seen((first, last), passes, _match_name)
    # one reader is enough when the email spells out the same full name
    logins = {"".join(_words(e.split("@")[0])) for e in f.get("emails") or []}
    in_email = logins & {"".join(_words(first + last)), "".join(_words(last + first))}
    return not (s.backed or in_email and (s.first or s.second))


def _phone_doubt(f, passes, cropped):
    def detail(number):
        phone = number.get("number") or ""
        ext = re.search(r"(?i)(?:ext?\.?|x|#)\s*(\d+)\s*$", phone)
        return (re.sub(r"^1(?=\d{10}$)", "", digits(phone)), number.get("type") or "work", ext[1] if ext else "")

    # Two passes can agree on every digit of a switchboard while disagreeing about who it reaches.
    phones = f.get("phones") or []
    numbers = {detail(p)[0] for p in phones}
    alternate = cropped.get("phones") or []
    other = [detail(phone) for phone in alternate]
    if numbers and any(p.get("valid") and detail(p)[0] not in numbers for p in alternate):
        return "number"
    for p in phones:
        current = detail(p)
        if current not in other:
            for alt in other:
                if alt[0] == current[0]:
                    return "extension" if alt[2] != current[2] else "label"
        if len(current[0]) >= 7 and not current[2]:
            for units in passes:
                for text, _ in units:
                    if re.search(r"(?i)\d\s*(?:ex(?:t(?:ension)?)?|x|#)[.:]?\s*$", text) and digits(text).endswith(
                        current[0]
                    ):
                        return "extension"
        s = _Seen(digits(p.get("number")), passes, _match_digits)
        if s.disputed and s.wavers:
            return "digits"


def _site(url):
    return re.sub(r"(?i)^(https?://)?(www\.)?|/+$", "", url or "")


def _checks(f, passes, cropped):
    """The fields the readers do not back up. passes: the lines of each pass (ocr.hybrid_ocr); cropped: the fields parsed
    from the second pass. Empty with an OCR engine that has no second reader."""
    passes = [u for u in map(_units, passes) if u]
    if not passes:
        return {}
    # "northfieldpolymers.com" is not another reading of the company line "Northfield Polymers"
    prose = [[u for u in units if not re.search(r"(?i)@|www", u[0]) and not P.URL.search(u[0])] for units in passes]

    def disputed(values, match=_match_text, passes=prose):
        return any(_Seen(v, passes, match).disputed for v in values if v and v.strip())

    def differs(left, right):
        a, b = ("".join(_words(x)) for x in (left, right))
        return bool(a and b and a != b)

    cropped = cropped or {}
    site, other = _site(f.get("website")), _site(cropped.get("website"))
    return {
        "name": _name_doubt(f, prose),
        "title": disputed((f.get("title") or "").split(",")) or differs(f.get("title"), cropped.get("title")),
        "company": disputed([f.get("company")]),
        "department": disputed([f.get("department")]),
        "phones": _phone_doubt(f, passes, cropped),
        "website": disputed([site], passes=passes) or differs(site, other),
        "address": disputed(_address_parts(f.get("address")), _match_street),
    }


def doubts(f, passes, cropped=None):
    """Field names only, without changing the form."""
    return [k for k, doubt in _checks(f, passes, cropped).items() if doubt]


def apply(f, passes, cropped=None, skip=(), *, clipped=False):
    """Mark the fields in doubt "Check". skip: fields whose value the readers did not supply (a QR code, the AI: a field the
    AI set is "Check" anyway). Returns f (changed in place)."""
    checks = _checks(f, passes, cropped)
    if clipped and passes:
        from .ocr import near_right_edge

        # Both readers can agree on a fragment when the rest is outside the original image.
        edge = [line["text"] for line in passes[0] or [] if near_right_edge(line)]
        for k in ("company", "title", "department", "website", "address"):
            if f.get(k) and any(_match_text(f[k], text) == 100 for text in edge):
                checks[k] = True
        if f.get("last_name") and any("@" not in text and _match_text(f["last_name"], text) == 100 for text in edge):
            checks["name"] = True
    if checks.get("phones") and "phones" not in skip:
        f["phone_note"] = checks["phones"]
    return lower(f, [k for k, doubt in checks.items() if doubt and k not in skip])
