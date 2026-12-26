"""Cross-field consistency checks (no extra hardware): fields that agree with each other raise confidence, fields
that disagree lower it and get a plain-language flag the reviewer sees. Never changes field values.
  - email domain  vs website domain     (same -> both more trustworthy; near-identical -> probably an OCR typo)
  - email domain  vs company name       (company words in the domain -> company more trustworthy)
  - email local part vs person's name   (jane.doe@ vs "Jane Doe"; one letter off -> probably an OCR misread of the email)
  - phone area code vs address state    (330 = Ohio vs "Akron, OH 44308")"""

import re, functools
from difflib import SequenceMatcher

FREE = {
    "gmail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "aol.com",
    "icloud.com",
    "me.com",
    "live.com",
    "msn.com",
    "comcast.net",
    "att.net",
    "sbcglobal.net",
    "protonmail.com",
    "ymail.com",
    "mail.com",
    "zoho.com",
}
GENERIC = {
    "info",
    "sales",
    "contact",
    "office",
    "admin",
    "hello",
    "mail",
    "team",
    "support",
    "service",
    "help",
    "inquiries",
    "enquiries",
    "frontdesk",
    "reception",
    "marketing",
    "hr",
    "jobs",
    "careers",
    "billing",
    "accounts",
    "orders",
}
STOP = {
    "inc",
    "llc",
    "ltd",
    "co",
    "corp",
    "company",
    "the",
    "and",
    "of",
    "group",
    "services",
    "llp",
    "pc",
    "pllc",
    "associates",
    "partners",
}
STATES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "Washington D.C.",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}
NAME2ABBR = {v.lower(): k for k, v in STATES.items()}


def _dom(s):
    s = (s or "").lower().strip()
    s = re.sub(r"^https?://", "", s).split("/")[0]
    return s[4:] if s.startswith("www.") else s


def reg(d):
    """Round 22: registrable domain (last two labels; three for co.uk-style endings): mail.acme.com and shop.acme.com match."""
    p = (d or "").lower().strip(".").split(".")
    return (
        ".".join(p[-3:])
        if len(p) >= 3 and p[-2] in ("co", "com", "org", "net", "ac", "gov") and len(p[-1]) == 2
        else ".".join(p[-2:])
    )


def lost_dot(ed, web):
    """Round 22: 'firestoneparkhardwexample.com' is 'firestoneparkhardw.example.com' with a dot lost."""
    return (
        len(web) >= 6
        and ed != web
        and (ed.endswith(web) and not ed.endswith("." + web) or ed.replace(".", "") == web.replace(".", ""))
    )


def cut_front(ed, web):
    """v0.4.13 (real cards): website 'field.edu' when the email says 'northfield.edu' lost its first word (the card
    printed 'North Field.edu' with a space). Not a cut when the email itself looks like a lost dot ('…hardwexample.com',
    '…comexample.com'): that email is blocked on its own and the website is then the right one."""
    re_, rw = reg(ed), reg(web)
    if not rw or re_ == rw or not re_.endswith(rw) or re_.endswith("." + rw):
        return False
    pre = re_[: -len(rw)]
    if "." in pre or len(pre) < 2 or len(rw.split(".")[0]) < 2:
        return False
    return not (re.search(r"(com|net|org)$", pre) or (len(pre) >= 8 and not re.search(r"[aeiouy]", pre[-3:])))


def _core(d):
    return d.rsplit(".", 1)[0] if "." in d else d  # acme-widgets.com -> acme-widgets


def _alpha(s):
    return re.sub(r"[^a-z]", "", (s or "").lower())


def _sim(a, b):
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _misspelt(seen, name):
    """Two spellings of one word: much alike, but not the same. A login cut short ("smit" for Smith) is not a misread."""
    return seen != name and min(len(seen), len(name)) >= 4 and not name.startswith(seen) and _sim(seen, name) >= 0.6


def _login_fit(first, last, login):
    """How a name fits the part of an email before the @:
    "match": a usual pattern of exactly these letters (jane.doe, jdoe, doej, jane, doe, jqdoe);
    "clash": one half fits and the other is the same word spelled differently ("Michelle Cunstrong", michelle.armstrong@):
             one of the two was misread;
    "": anything else (a nickname, a maiden name, a shared mailbox) says nothing about the reading."""
    from .parser import _first_name

    fn, ln, la = _alpha(first), _alpha(last), _alpha(login)
    if not (fn and ln and la):
        return ""
    i = fn[0]
    parts = [p for p in re.split(r"[^a-z]+", login.lower()) if p]
    if la in {fn + ln, ln + fn, i + ln, ln + i, fn + ln[0], fn, ln}:
        return "match"
    if len(parts) != 2 and la.endswith(ln) and la[: -len(ln)][:-1] in (i, fn):
        return "match"  # a middle initial: jqdoe@, jane.q.doe@
    if not (first + last).isascii():
        return ""  # "Müller" is mueller@ or muller@: spelled differently on purpose
    surnames = {_alpha(w) for w in re.split(r"[\s-]+", last)} | {ln}  # "de la Cruz", "Smith-Jones": cruz@, jones@
    known = _first_name(first)  # a first name nobody has ("Oraig") is probably the misread half itself
    if len(parts) > 1:
        pairs = [(parts[0], parts[-1]), (parts[-1], parts[0])]
    else:
        pairs = [(la[0], la[1:])] + ([(fn, la[len(fn) :])] if la.startswith(fn) else [])
    for a, b in pairs:
        if b in surnames:
            if not known and (len(a) == 1 and a != i or _misspelt(a, fn)):
                return "clash"
        elif (a in (fn, i) or len(a) == 1 and not known) and _misspelt(b, ln):
            return "clash"
    return ""


def _one_swap(a, b):
    """Same length and one letter replaced or two neighbours swapped (an inserted middle initial is not a misread)."""
    if len(a) != len(b) or a == b:
        return False
    d = [i for i in range(len(a)) if a[i] != b[i]]
    return len(d) == 1 or (len(d) == 2 and d[1] == d[0] + 1 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]])


def address_state(addr):
    if not addr:
        return None
    m = re.search(r"\b([A-Z]{2})\.?\s*,?\s*\d{5}(?:-\d{4})?\b", addr) or re.search(r",\s*([A-Z]{2})\s*$", addr.strip())
    if m and m.group(1) in STATES:
        return m.group(1)
    for name, ab in NAME2ABBR.items():
        if re.search(r"\b" + re.escape(name) + r"\b", addr.lower()):
            return ab
    return None


# audit 2026-10 P1: pure lookup, ran for every phone of every card on every list request
@functools.lru_cache(maxsize=8192)
def phone_state(number):
    try:
        import phonenumbers
        from phonenumbers import geocoder

        p = phonenumbers.parse(number, "US")
        if phonenumbers.region_code_for_number(p) != "US":
            return None
        d = geocoder.description_for_number(p, "en")
    except Exception:
        return None
    if not d:
        return None
    st = d.split(",")[-1].strip()
    return st if st in STATES else NAME2ABBR.get(st.lower())


def _adj(conf, k, delta, cap=0.97, floor=None):
    v = conf.get(k)
    if v is None:
        return
    if delta > 0 and v < 0.6:
        return  # agreement never un-flags a field the reader already found hard to read
    if delta > 0:
        conf[k] = round(min(cap, v + delta), 2)
    else:
        lowest = floor if floor is not None else 0.0
        conf[k] = round(max(lowest, min(v, v + delta)), 2)


def _own_login(la, fn, ln):
    """The login can be this person's (letters only, see _alpha). mike.miller@ is not John Miller's: a shared last name
    counts only with nothing else, the same initial or a short form of the first name next to it."""
    if fn and ln and la in (fn + ln[0], ln + fn[0]) or len(fn) >= 3 and fn in la:
        return True
    if len(ln) >= 3 and ln in la:
        rest = la.replace(ln, "", 1)
        return not rest or not fn or rest[0] == fn[0] or rest in fn
    return max(_sim(la, fn + ln), _sim(la, fn[:1] + ln), _sim(la, ln)) >= 0.8  # misread


_MAIL = re.compile(r"(?<![\w.+-])[\w.+-]+\s?@\s?[A-Za-z0-9-]+(?:\s?\.\s?[A-Za-z0-9-]+)+")  # a reader may add spaces
_ZIP = re.compile(rf"\b(?:{'|'.join([*STATES, *STATES.values()])})[.,]?\s*(\d{{5}})(?!\d)")


# Departments that have a mailbox of their own, next to GENERIC (which also counts when a name is checked against an email)
SHARED = GENERIC | set(
    "accounting accountspayable accountsreceivable appointments booking bookings catering claims customercare "
    "customerservice design development dispatch engineering estimates estimating events general leasing maintenance "
    "manager membership news operations parts payroll permits production projects purchasing quotes receiving "
    "registration rentals repairs reservations safety scheduling shipping shop store studio training warehouse".split()
)


def _one_firm(a, b):
    """Two domains can be one firm's: the same, a part or a longer form of the other, or one of them misread."""
    a, b = _core(reg(a)), _core(reg(b))
    return a in b or b in a or _sim(a, b) >= 0.75


def several_cards(f, text):
    """Does this ONE card hold the text of several? Cards that could not be cut apart (white cards on a white scanner bed)
    are read as one, with the details of several people mixed. Returns None, or (what the photo shows, the fields that
    settle it once a person has checked one of them).
    Judged on the text read, not on the fields: a QR code fills those with its own person and hides the others."""
    text = (text or "").split("--- back of card ---")[0]
    many = 40  # more than any page of cards holds: each one is compared with the others, and a PDF can hold thousands
    found = _MAIL.findall(text)[:many] if text.count("@") > 1 else []
    mails = [re.sub(r"\s+", "", m).lower().strip(".+-_") for m in found]
    # 1. personal emails of more than one person
    fn, ln, company = _alpha(f.get("first_name")), _alpha(f.get("last_name")), _alpha(f.get("company"))
    people, shared, own = {}, {}, set()  # own: the domains of the mailboxes that are not shared
    for e in mails:
        login, dom = e.split("@", 1)
        la = _alpha(login)
        # info@ (or a misread "infoe@"), and akronbakery@gmail.com at the Akron Bakery, are nobody's own address
        if any(_sim(la, g) >= 0.85 for g in SHARED):
            shared.setdefault(dom, e)
            continue
        own.add(dom)
        if len(la) < 2 or (len(la) > 4 and la in company):
            continue
        # one address read twice, or one person's two addresses. The logins decide: two colleagues share the rest. Logins
        # that are only alike (mark@, mary@) are one address only at one firm
        if not any(
            _sim(la, o) >= 0.9 or ((_sim(la, o) >= 0.75 or la in o or o in la) and _one_firm(dom, x.split("@", 1)[1]))
            for o, x in people.items()
        ):
            people[la] = e
    if len(people) > 1 and not all(_own_login(la, fn, ln) for la in people):
        shown = ", ".join([*people.values()][:4]) + (" …" if len(people) > 4 else "")
        return f"{len(people)} people's emails ({shown})", ("emails",)
    # 2. a shared mailbox is nobody's, but it names a firm: is it another one than everybody else's on the photo?
    doms = [e.split("@", 1)[1] for e in mails]
    for d, e in shared.items():
        others = [x for x, o in zip(mails, doms) if not {d, o} & FREE and not _one_firm(d, o)]
        if others and not any(_one_firm(d, o) for o in own):
            return f"emails of 2 companies ({e}, {others[0]})", ("emails",)
    # 3. cards without an email: two unrelated websites AND two ZIP codes. Neither is enough alone: many a card names two
    # offices, and 4 in 100 single cards seem to show two websites (one is a misread email)
    if len(set(_ZIP.findall(text))) < 2:
        return None
    from .parser import EMAIL, SOCIAL, URL, URL_ANY

    sites = []
    plain = SOCIAL.sub("", EMAIL.sub("", re.sub(r"\bwww\s*\.\s*", "www.", text, flags=re.I)))
    for d in [m.group(0) for x in (URL, URL_ANY) for m in x.finditer(plain)][:many] + doms:
        d = reg(_dom(d))
        if d not in FREE and not any(_one_firm(d, o) for o in sites):
            sites.append(d)
    if len(sites) < 2:
        return None
    return f"{len(sites)} websites ({', '.join(sites[:4])}) and more than one address", ("website", "address")


def check(f):
    """Returns (confidence_adjustments_applied: dict, flags: list[{code, fields, text}]). Mutates f['confidence']."""
    conf = f.setdefault("confidence", {})
    flags = []
    notes = {}
    emails = [e for e in (f.get("emails") or []) if "@" in e]
    edoms = [_dom(e.split("@", 1)[1]) for e in emails]
    biz = [d for d in edoms if d not in FREE]
    web = _dom(f.get("website"))
    # 1. email domain vs website
    if biz and web:
        best = max(biz, key=lambda d: _sim(_core(d), _core(web)))
        s = _sim(_core(best), _core(web))
        cut = next((d for d in biz if cut_front(d, web)), None)
        if cut and not any(d == web or reg(d) == reg(web) for d in biz):
            if conf.get("website") is not None:
                conf["website"] = min(conf["website"], 0.45)
            flags.append(
                {
                    "code": "website_cut",
                    "fields": ["website"],
                    "text": f"Website “{web}” may be missing its start: the email says “{cut}”",
                }
            )
            notes["email_web"] = "cut"
        elif (
            best == web
            or best.endswith("." + web)
            or web.endswith("." + best)
            or reg(best) == reg(web)
            or lost_dot(best, web)
        ):
            _adj(conf, "emails", +0.1)
            _adj(conf, "website", +0.1)
            notes["email_web"] = "match"
        elif s >= 0.75:
            for k in ("emails", "website"):
                _adj(conf, k, -1, floor=0.45)
                conf[k] = min(conf.get(k) or 0.45, 0.45) if conf.get(k) is not None else None
            flags.append(
                {
                    "code": "email_web_typo",
                    "fields": ["emails", "website"],
                    "text": f"Email domain “{best}” and website “{web}” are almost the same: one may be misread",
                }
            )
            notes["email_web"] = "near"
        else:
            notes["email_web"] = "different"
    # 2. email domain vs company
    comp = [w for w in re.findall(r"[a-z0-9]+", (f.get("company") or "").lower()) if w not in STOP and len(w) >= 3]
    if biz and comp:
        cores = [_alpha(_core(d).split(".")[-1]) for d in biz]
        if (
            any(w in c for w in comp for c in cores)
            or any(_sim("".join(comp), c) >= 0.7 for c in cores)
            or any(len(c) >= 2 and c == "".join(w[0] for w in comp) for c in cores)
        ):
            _adj(conf, "company", +0.1)
            notes["email_company"] = "match"
    # 3. email local part vs name
    fn, ln = _alpha(f.get("first_name")), _alpha(f.get("last_name"))
    if emails and (fn or ln):
        hits = 0
        personal = 0
        near = None
        fits = {}
        # v0.4.13 (real cards): one letter off a full name pattern ("jsmlth@" for John Smith) is the classic OCR misread of
        # the email, so it lowers the email instead of counting as a match (the 0.8 similarity below passed it at 0.97). Same
        # test as plausibility's email_name hint; skipped when the name has digits (then the name is the misread part).
        full = (
            {fn + ln, fn[:1] + ln, ln + fn[:1], ln + fn}
            if fn and ln and not re.search(r"\d", f"{f.get('first_name') or ''}{f.get('last_name') or ''}")
            else set()
        )
        for e in emails:
            lp = e.split("@", 1)[0].lower()
            la = _alpha(lp)
            if la in GENERIC or not la:
                continue
            personal += 1
            if la not in full | {fn, ln, fn + ln[:1]} and any(len(p) >= 5 and _one_swap(la, p) for p in full):
                near = near or e
                continue
            fits[_login_fit(f.get("first_name") or "", f.get("last_name") or "", lp)] = e
            if (
                (len(ln) >= 3 and ln in la)
                or (len(fn) >= 3 and fn in la)
                or (fn and ln and la in (fn[0] + ln, fn + ln[0], ln + fn[0]))
                or max(_sim(la, fn + ln), _sim(la, fn[:1] + ln), _sim(la, ln)) >= 0.8
            ):
                hits += 1
        if near:
            if conf.get("emails") is not None:
                conf["emails"] = min(conf["emails"], 0.45)
            flags.append(
                {
                    "code": "email_name_typo",
                    "fields": ["emails"],
                    "text": f"Email “{near}” is one letter off the name “{f.get('first_name', '')} {f.get('last_name', '')}”: one may be misread",
                }
            )
            notes["email_name"] = "near"
        elif "clash" in fits and "match" not in fits:
            # "Michelle Cunstrong" next to michelle.armstrong@ used to RAISE the name to 0.97, because half of it fits
            if conf.get("name") is not None:
                conf["name"] = min(conf["name"], 0.5)
            flags.append(
                {
                    "code": "name_email_spelling",
                    "fields": ["name"],
                    "text": f"The name “{f.get('first_name', '')} {f.get('last_name', '')}” and the email “{fits['clash']}” are spelled differently: one may be misread",
                }
            )
            notes["email_name"] = "clash"
        elif hits:
            if "match" in fits:  # half a name ("rown" in cbrown@) is no proof of the whole
                _adj(conf, "name", +0.1)
            _adj(conf, "emails", +0.05)
            notes["email_name"] = "match"
        elif personal and re.search(r"[a-z]{2,}[._-][a-z]{2,}", emails[0].split("@")[0].lower()):
            # looks like firstname.lastname@ but matches neither name -> name or email is probably misread
            _adj(conf, "name", -1, floor=0.5)
            conf["name"] = min(conf["name"], 0.5) if conf.get("name") is not None else None
            flags.append(
                {
                    "code": "email_name",
                    "fields": ["name", "emails"],
                    "text": f"Email “{emails[0]}” doesn't match the name “{f.get('first_name', '')} {f.get('last_name', '')}”",
                }
            )
            notes["email_name"] = "mismatch"
    # 4. area code vs address state
    st = address_state(f.get("address"))
    if st and f.get("phones"):
        work = [p for p in f["phones"] if p.get("type") in ("work", "fax", None, "")] or f["phones"]
        pst = [phone_state(p.get("number", "")) for p in work]
        pst = [x for x in pst if x]
        if pst:
            if st in pst:
                _adj(conf, "phones", +0.05)
                _adj(conf, "address", +0.05)
                notes["area_state"] = "match"
            else:
                flags.append(
                    {
                        "code": "area_state",
                        "fields": ["phones", "address"],
                        "text": f"Phone area code is in {STATES.get(pst[0], pst[0])} but the address is in {STATES[st]}",
                    }
                )
                _adj(conf, "phones", -0.1, floor=0.55)
                notes["area_state"] = "mismatch"
    return notes, flags


def apply(f):
    """Run the checks, store flags in f['consistency'], recompute overall confidence and needs_review."""
    notes, flags = check(f)
    f["consistency"] = flags
    f["consistency_notes"] = notes
    conf = f.get("confidence") or {}
    vals = [v for v in conf.values() if v is not None]
    if vals:
        f["overall_confidence"] = round(min(sum(vals) / len(vals), min(vals) + 0.25), 2)
    nr = [k for k, v in conf.items() if v is not None and v < 0.6]
    f["needs_review"] = sorted(set(nr) | {x for fl in flags for x in fl["fields"]} & set(conf))
    return f
