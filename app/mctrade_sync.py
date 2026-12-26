"""Compares cards with the MC Trade contacts file and with each other: the 'same name / email / company' keys and the
duplicate score. No network calls: nothing here (or anywhere in the app) talks to MC Trade. RESEARCH.md section 2 has what
the public docs say about the MC Trade API (sign-in, create, update, search), in case a real sync is ever built."""

import csv, os, re

try:  # RapidFuzz (MIT): faster, and token_sort handles swapped first/last name order
    from rapidfuzz import fuzz as _fz

    def _ratio(a, b):
        return _fz.ratio(a, b) / 100

    def _name_ratio(a, b):
        return _fz.token_sort_ratio(a, b) / 100
except ImportError:
    from difflib import SequenceMatcher

    def _ratio(a, b):
        return SequenceMatcher(None, a, b).ratio()

    def _name_ratio(a, b):
        return _ratio(" ".join(sorted(a.split())), " ".join(sorted(b.split())))


SAMPLE = os.path.join(os.path.dirname(__file__), "..", "data", "existing_contacts.csv")

from functools import lru_cache


def _digits(s):
    return re.sub(r"\D", "", s or "")[-10:]


# round 13 (reviewer r11): pure string helpers are cached; the queue list called them ~100k times
@lru_cache(maxsize=65536)
def fold(s):
    """Round 11 (mctrade-r7 F3): accents are folded before names are compared ('María Délgado' = 'Maria Delgado')."""
    import unicodedata

    return "".join(ch for ch in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(ch))


# Latin letters NFKD does not split into a plain letter and an accent, as English lists (and the OCR) spell them. Without
# this, 'Søren' and 'Soren' at one company were too far apart to stop the second Approve.
_PLAIN = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe", "ı": "i", "ħ": "h"})


@lru_cache(maxsize=65536)
def name_key(s):
    """THE 'same name' key (knot 5, 2026-12: four copies had drifted apart): accents folded (José = Jose, Łukasz = Lukasz),
    case, punctuation and spacing ignored (Straße = Strasse, O'Brien = OBrien), letters of every script kept (two Chinese
    names stay different)."""
    import unicodedata

    s = unicodedata.normalize("NFKD", str(s or "")).casefold().translate(_PLAIN)
    return " ".join("".join(ch for ch in s if ch.isalnum() or ch.isspace()).split())


# Forms of one first name, one group between two commas: 'Bob' on the card is often 'Robert' in MC Trade. A name may be in
# several groups (Pat = Patricia or Patrick). A hint only, never proof of one person: see match() and mctrade-dryrun/dryrun.py.
_FORMS = """
abigail abby gail, abraham abe, albert al bert, alexander alex al, alexandra alex sandra allie, alexis alex lexi,
alfred al fred, alison allison allie ally, amanda mandy, andrew andy drew, angela angie, anthony tony, antonio tony,
arthur art, barbara barb barbie, benjamin ben benny, bernard bernie, beverly bev, bradley brad, bradford brad,
calvin cal, cameron cam, caroline carolyn carol carrie, catherine katherine kathryn cathy kathy kate katie cate kay,
charles charlie chuck chas, charlotte charlie lottie, christine christina chris chrissy tina, christopher chris topher,
clifford cliff, clifton cliff, curtis curt, cynthia cindy, daniel dan danny, danielle dani, david dave davey,
deborah debra debbie deb, dennis denny, diana diane di, donald don donnie, dorothy dot dottie, douglas doug,
edward ed eddie ted ned, edwin ed eddie, eleanor ellie nell, elizabeth liz lizzie beth betsy betty eliza libby,
eugene gene, evelyn evie, florence flo, frances fran frannie, francis frank fran, franklin frank, frederick fred freddie,
gabriel gabe, gabrielle gabby, gerald gerry jerry, gerard gerry jerry, gregory greg, harold hal harry, henry hank harry,
howard howie, isabella bella izzy, isabel bella izzy, jacob jake, jacqueline jackie, james jim jimmy jamie, janet jan,
janice jan, jeffrey geoffrey jeff geoff, jennifer jen jenny jenn, jerome jerry, jessica jess jessie, john johnny jack,
jonathan jon, joseph joe joey, joshua josh, judith judy, kenneth ken kenny, kimberly kim, kristen kristin kristina kris,
lawrence laurence larry, leonard len lenny leo, leslie les, lillian lily, louis lewis lou louie, louise lou, lucille lucy,
madeline maddie, margaret maggie peggy meg marge margie, martin marty, matthew matt, maxwell max, megan meg,
melissa missy mel, melanie mel, michael mike mick mickey, mitchell mitch, natalie nat, nathan nate nat,
nathaniel nate nat nathan, nicholas nick, nicole nikki nicky, norman norm, pamela pam, patricia pat patty patti trish,
patrick pat paddy, peter pete, philip phillip phil, phyllis phyl, randall randy, randolph randy, raymond ray,
rebecca becky becca, regina gina, reginald reggie reg, richard rick ricky rich richie dick, robert bob bobby rob robbie,
roberta bobbie, rodney rod, ronald ron ronnie, russell russ, samantha sam, samuel sam sammy, sandra sandy, sarah sara sally,
sebastian seb, solomon sol, stanley stan, stephanie steph, steven stephen steve, stuart stewart stu, susan sue susie,
suzanne sue susie, tamara tammy, terence terrence terry, teresa theresa terry tess, theodore ted teddy theo,
thomas tom tommy, timothy tim timmy, tobias toby, valerie val, veronica ronnie, victor vic, victoria vicky vicki tori,
vincent vince vinny, virginia ginny, walter walt wally, wesley wes, william bill billy will willie liam, zachary zach zack
"""
_GROUPS = {}
for _i, _g in enumerate(_FORMS.split(",")):
    for _n in _g.split():
        _GROUPS.setdefault(_n, set()).add(_i)


@lru_cache(maxsize=65536)
def first_forms(s):
    """What a first name is compared by: itself, plus the group numbers of the names it is a form of."""
    k = name_key(s).replace(" ", "")
    return frozenset({k} | _GROUPS.get(k, set()))


def same_first(a, b):
    """The same first name, or two forms of it (Bob = Robert)."""
    return bool(first_forms(a) & first_forms(b))


def name_fits(fields, r):
    """Can contact r be the person on the card, once a mailbox or a phone matches? Several people share those. The first name
    has to be the same (or a form of it), and the last name too, unless a mailbox of that person's own ties them (a new last
    name after a wedding)."""
    from .mctrade_export import ROLE

    a, b = _given(fields.get("first_name")), _given(r.get("first_name"))
    if not a or not b or not same_first(a, b):
        return False
    last = _last(fields.get("last_name"))
    if last and last == _last(r.get("last_name")):
        return True
    mail = norm_email(r.get("email"))
    return "@" in mail and mail.split("@")[0] not in ROLE and mail in map(norm_email, fields.get("emails") or [])


def _given(s):
    """The first name without a middle name or initials: 'Robert James' and 'J. Robert' -> 'robert'."""
    w = name_key(s).split()
    return next((x for x in w if len(x) > 1), w[0] if w else "")


def _last(s):
    return name_key(s).replace(" ", "")


def _somebody_else(fields, r):
    """The contact is a colleague, not this person: no part of one first name fits the other (a form of it, its beginning, its
    initial, or a letter misread in a longer name), and either the whole names are nothing alike or both have a mailbox of
    their own at one domain. Without this the office's main phone line made 4 in 10 new people of a listed company 'already
    in MC Trade' (test list, 2026-12)."""
    a, b = name_key(fields.get("first_name")), name_key(r.get("first_name"))
    la, lb = name_key(fields.get("last_name")), name_key(r.get("last_name"))
    # in reading order too: the ratio sorts the words, and 'rnaria miles' sorts the other way round than 'maria miles'
    alike = max(
        _name_ratio(f"{a} {la}", f"{b} {lb}"), _name_ratio((a + la).replace(" ", ""), (b + lb).replace(" ", ""))
    )
    # a missing name, first and last name swapped, or '王伟' against 'Wei Wang': nothing to tell them apart by
    if not a or not b or alike > 0.99 or (a + la).isascii() != (b + lb).isascii():
        return False
    fits = lambda x, y: x.startswith(y) or y.startswith(x) or same_first(x, y) or _name_ratio(x, y) >= 0.8
    if any(fits(x, y) for x in a.split() for y in b.split()):
        return False
    if la and lb and alike < 0.6:  # a misread name stays well above this
        return True
    from .mctrade_export import ROLE

    box, _, dom = norm_email(r.get("email")).rpartition("@")
    mine = [m for m, _, d in (norm_email(e).rpartition("@") for e in fields.get("emails") or []) if d == dom]
    if not box or box in ROLE or box in mine:
        return False
    # joan.miller@ is Joan's own mailbox, not John's. But 'Jobn' with john.rniller@ may be John, badly read: then the
    # mailbox does not carry the name on the card, or looks much like his
    return any(
        m not in ROLE and (any(w in m for w in a.split() if len(w) > 2) or _name_ratio(m, box) < 0.7) for m in mine
    )


# v0.4.9 #3 (skeptic: 'Co' vs 'Co.', '+gac' emails slipped past): one normaliser for emails and company names
@lru_cache(maxsize=65536)
def norm_email(e):
    """'D.Lawson+gac@X.com ' -> 'd.lawson@x.com' (case, spaces and a '+tag' ignored)."""
    e = (e or "").strip().lower()
    if "@" not in e:
        return e
    loc, _, dom = e.rpartition("@")
    return re.split(r"[+\s]", loc, maxsplit=1)[0] + "@" + dom.strip()


CO_SUFFIX = {
    "co",
    "company",
    "inc",
    "incorporated",
    "llc",
    "lc",
    "ltd",
    "limited",
    "corp",
    "corporation",
    "plc",
    "lp",
    "llp",
    "pllc",
    "pc",
    "gmbh",
    "the",
}


@lru_cache(maxsize=65536)
def norm_company(s):
    """'The Acme Co.' = 'Acme Company' = 'ACME, Inc' -> 'acme' (case, punctuation, '&'/'and' and legal suffixes ignored)."""
    w = re.sub(r"[^a-z0-9]+", " ", fold(s).lower().replace("&", " and ").replace("l.l.c", "llc")).split()
    w = [x for x in w if x != "and"]
    core = list(w)
    while core and core[-1] in CO_SUFFIX:
        core.pop()
    while core and core[0] == "the":
        core.pop(0)
    return "".join(core or w)


def business_only(f):
    """A card that names nobody: a reviewer ticked "Business only", the company is filled in and the name is empty. A name
    always wins over the tick, whatever wrote it (an edit, the back of the card, a merge)."""
    f = f or {}
    has = lambda k: bool((f.get(k) or "").strip())
    return f.get("no_person") is True and has("company") and not has("first_name") and not has("last_name")


def load_existing(path=SAMPLE):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def match(fields, existing=None, near_names=False):
    """Who this card may be, best first. near_names: cards against cards (the Same / Different question); without it, the card
    against the MC Trade contacts, where two more rules hold: a colleague on the same main phone line is left out, and another
    form of the first name counts ('nickname'). That is a hint for a person: a held-back export needs the same email or the
    exact name (exporting.crm_look), a Profile ID a name that fits as well (exporting.strict_profile_id)."""
    existing = existing if existing is not None else load_existing()
    emails = {norm_email(e) for e in fields.get("emails", [])}
    phones = {_digits(p["number"]) for p in fields.get("phones", [])}
    name = name_key(fields.get("first_name", "") + " " + fields.get("last_name", ""))
    first, last = _given(fields.get("first_name")), _last(fields.get("last_name"))
    co = norm_company(fields.get("company", ""))
    res = []
    for r in existing:
        score, why = 0.0, []
        if emails & {norm_email(x) for x in (r.get("emails") or [r.get("email")]) if x}:
            score += 0.6
            why.append("email exact")
        elif not near_names and _somebody_else(fields, r):
            continue
        d = _digits(r["phone"])
        if d and d in phones:
            score += 0.25
            why.append("phone exact")
        ns = _name_ratio(name, name_key(r["first_name"] + " " + r["last_name"])) if name else 0
        if ns > 0.85:
            score += 0.25 * ns
            why.append(f"name~{ns:.2f}")
        elif not near_names and last and last == _last(r["last_name"]) and same_first(first, _given(r["first_name"])):
            score += 0.2  # not enough alone: it takes a similar company or the same phone as well
            why.append("nickname")
        cs = _ratio(co, norm_company(r["organization"])) if co else 0
        if cs > 0.7:
            score += 0.15 * cs
            why.append(f"org~{cs:.2f}")
        # round 9 (mctrade-r6 F1): an exact First+Last alone (0.25) is a match too
        if score >= 0.3 or ns >= 0.99 or (near_names and ns >= 0.9):
            res.append(
                {
                    "profile_id": r["profile_id"],
                    "name": f"{r['first_name']} {r['last_name']}",
                    "organization": r["organization"],
                    "score": round(min(score, 1), 2),
                    "why": why,
                }
                | ({"inactive": True} if r.get("inactive") else {})
            )
    return sorted(res, key=lambda x: -x["score"])


class Index:
    """Audit 2026-10 P1: the review list compared every card with EVERY contact (16-19 s for a 200-card batch against a
    10,000-row MC Trade export). A contact can only reach match()'s threshold through the same email, the same phone, a
    name similarity above 0.85 or the same last name with a form of the first (company similarity alone tops out at 0.15),
    so those four lookups find every candidate; match() then scores just those, exactly as before. Built once per file."""

    def __init__(self, rows):
        self.rows = rows
        self.by_email = {}
        self.by_phone = {}
        self.by_forms = {}
        self.byid = {str(r["profile_id"]): r for r in rows}
        self.names = [name_key(r.get("first_name", "") + " " + r.get("last_name", "")) for r in rows]
        for i, r in enumerate(rows):
            for x in {norm_email(x) for x in (r.get("emails") or [r.get("email")]) if x}:
                self.by_email.setdefault(x, []).append(i)
            d = _digits(r.get("phone"))
            if d:
                self.by_phone.setdefault(d, []).append(i)
            for k in self._forms(r):
                self.by_forms.setdefault(k, []).append(i)

    @staticmethod
    def _forms(f):
        last = _last(f.get("last_name"))
        return [(last, k) for k in first_forms(_given(f.get("first_name")))] if last else []

    def candidates(self, fields):
        hit = set()
        for e in fields.get("emails", []):
            hit.update(self.by_email.get(norm_email(e), ()))
        for p in fields.get("phones", []):
            hit.update(self.by_phone.get(_digits(p.get("number")), ()))
        for k in self._forms(fields):
            hit.update(self.by_forms.get(k, ()))
        name = name_key(fields.get("first_name", "") + " " + fields.get("last_name", ""))
        if name:
            try:
                from rapidfuzz import process, fuzz

                hit.update(
                    i
                    for _, _, i in process.extract(
                        name, self.names, scorer=fuzz.token_sort_ratio, score_cutoff=85, limit=None
                    )
                )
            except ImportError:
                return self.rows  # no RapidFuzz: compare with everything, as before
        return [self.rows[i] for i in sorted(hit)]

    def match(self, fields, near_names=False):
        return match(fields, self.candidates(fields), near_names=near_names)
