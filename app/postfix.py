"""Real-card post-processing (realcards prototype). Pure clean-ups of the merged fields; runs after OCR(+VLM) merge.
Each rule only fires on a narrow, verifiable pattern. Env REALCARD_POSTFIX=0 disables."""

import re
from .consistency import FREE
from .parser import WEBMAIL


# rule 7: single known OCR confusions in an email local part
PAIRS = [
    ("i", "l"),
    ("l", "i"),
    ("cl", "d"),
    ("d", "cl"),
    ("rn", "m"),
    ("m", "rn"),
    ("0", "o"),
    ("1", "l"),
    ("vv", "w"),
]


def _n(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _d(s):
    return re.sub(r"\D", "", s or "")


def _no_ext(num):
    """The digits of a phone number without its extension."""
    return _d(re.split(r"(?i)\b(ext|x)\b", num)[0])


def _ed(a, b):
    if abs(len(a) - len(b)) > 2:
        return 9
    p = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        q = [i]
        for j, cb in enumerate(b, 1):
            q.append(min(p[j] + 1, q[j - 1] + 1, p[j - 1] + (ca != cb)))
        p = q
    return p[-1]


def _lookalike_fix(lo, pats):
    """The first single look-alike swap in the email local part lo that turns it into one of the name patterns, or None."""
    for a_, b_ in PAIRS:
        for m in re.finditer(re.escape(a_), lo):
            i = m.start()
            c = lo[:i] + b_ + lo[i + len(a_) :]
            if c in pats:
                return c
    return None


def _dom(s):
    s = re.sub(r"^(https?://)?(www\.)?", "", (s or "").strip().lower())
    return s.split("/")[0]


# 2026-12: more mailbox providers than consistency.FREE lists; an address there never belongs to the company's own domain
PUBLIC_MAIL = (
    FREE
    | {f"{w}.com" for w in WEBMAIL}
    | set(
        "aim.com bellsouth.net charter.net cox.net earthlink.net frontier.com fuse.net gmx.com gmx.de gmx.net hey.com juno.com "
        "mac.com neo.rr.com netzero.net optonline.net pm.me proton.me roadrunner.com rocketmail.com rr.com spectrum.net "
        "verizon.net web.de windstream.net yandex.com".split()
    )
)


def _public_mail(dom):
    return dom in PUBLIC_MAIL or dom.split(".")[0] in WEBMAIL  # yahoo.co.uk, hotmail.fr


def _spells(company, dom):
    """Is the domain's own name written in the company name ('hillco.com': 'Hillco Tools'; 'gmc.com': 'Green Mountain Co')?"""
    core = _n(dom.rsplit(".", 1)[0])
    initials = "".join(w[0] for w in re.findall(r"[a-z0-9]+", (company or "").lower()))
    return len(core) >= 3 and (core in _n(company) or core == initials)


def apply(f: dict) -> dict:
    phones = f.get("phones") or []
    addr_d = _d(f.get("address")) + " " + _d(f.get("other_address"))
    # 1. a postal code read as a phone (Japanese "〒187-8531")
    phones = [
        p
        for p in phones
        if not (len(_d(p.get("number"))) <= 8 and not p.get("valid", True) and _d(p.get("number")) in addr_d)
    ]
    # 2. the same number twice, once with an extension: keep the one with the extension
    out = []
    for p in phones:
        d = _no_ext(p.get("number", ""))
        if any(
            q is not p and _no_ext(q.get("number", "")) == d and len(_d(q["number"])) > len(_d(p["number"]))
            for q in phones
        ):
            continue
        if any(_d(q.get("number")) == _d(p.get("number")) for q in out):
            continue
        out.append(p)
    # v0.4.5 #10 (data-manager: "(234)555-0153" next to "(234) 555-0153"): one space after the area code, every number
    f["phones"] = [
        dict(p, number=re.sub(r"^(\s*\(\d{3}\))(?=\d)", r"\1 ", p["number"])) if isinstance(p.get("number"), str) else p
        for p in out
    ]
    # 3. title that repeats the name or ends with the company
    t = f.get("title") or ""
    fn, ln = f.get("first_name") or "", f.get("last_name") or ""
    if t and fn and ln and fn.isascii() and ln.isascii():
        m = re.match(r"^\s*" + re.escape(fn) + r"\b.*?\b" + re.escape(ln) + r"\b[^,|]*[,|]\s*", t, re.I)
        if m and t[m.end() :].strip():
            t = t[m.end() :].strip()
    co = f.get("company") or ""
    if co and "," in t and _n(t.rsplit(",", 1)[1]) == _n(co):
        t = t.rsplit(",", 1)[0].strip()
    if t != (f.get("title") or ""):
        f["title"] = t
    # 4. a leading "|" misread into the website; or email and website domains one or two letters apart. 2026-12: one of the two
    # was misread, and the website is as likely the wrong one. The email only takes the website's spelling when the company
    # name has it too; both are marked for a check in every case. A public mailbox (gmail.com, aol.com) is never "misread".
    wd = _dom(f.get("website"))
    if wd and "." in wd:
        em, near = [], False
        for e in f.get("emails") or []:
            loc, _, dom = e.partition("@")
            dom = dom.lower()
            if not dom or _public_mail(dom):
                pass
            elif wd[1:] == dom and wd[0] in "il1|":
                f["website"] = re.sub(re.escape(wd), dom, f["website"], flags=re.I)
                wd = dom
            elif 0 < _ed(dom, wd) <= 2 and dom.rsplit(".", 1)[-1] == wd.rsplit(".", 1)[-1]:
                near = True
                if _spells(co, wd) and not _spells(co, dom):
                    e = loc + "@" + wd
            em.append(e)
        f["emails"] = em
        if near:
            for k in ("emails", "website"):
                f.setdefault("confidence", {})[k] = 0.5  # not min(): the pipeline undoes an unchanged first-pass score
    # 5. company garbled from a stylised logo while the email domain spells it
    doms = {e.split("@")[-1].lower().split(".")[0] for e in f.get("emails") or [] if "@" in e}
    if co and " " not in co.strip():
        for dm in doms:
            if len(dm) >= 5 and 0 < _ed(_n(co), dm) <= 2:
                f["company"] = dm.capitalize() if co.islower() or co.isupper() or co[0].islower() else co
                break
    # 6. address that starts with the company name
    a = f.get("address") or ""
    co = f.get("company") or ""
    if co and a and "," in a and _n(a.split(",", 1)[0]) == _n(co):
        f["address"] = a.split(",", 1)[1].strip()
    # 7. look-alike letters in an email local part: only single known OCR confusions (i/l, cl/d, rn/m, 0/o, 1/l, vv/w),
    #    and only when the swap turns the local into an exact name pattern (jdoe, john.doe, johndoe, doej). Never deletes letters.
    fn, ln = f.get("first_name") or "", f.get("last_name") or ""
    # 2026-12: not when the name itself is marked: 'Carneron' would turn a correct cameron.hale@ into carneron.hale@
    sure = ((f.get("confidence") or {}).get("name") or 1) >= 0.6
    if fn and ln and fn.isascii() and ln.isascii():
        F, L = re.sub(r"[^a-z]", "", fn.lower()), re.sub(r"[^a-z]", "", ln.lower())
        pats = {F[:1] + L, F + L, L + F[:1], F + "." + L, F[:1] + "." + L, F + "_" + L, L}
        em = []
        for e in f.get("emails") or []:
            loc, _, dom = e.partition("@")
            if dom and sure and loc.lower() not in pats:
                hit = _lookalike_fix(loc.lower(), pats)
                if hit:
                    e = hit + "@" + dom
            em.append(e)
        f["emails"] = em
        # ß restore from email ("GroBhauser" + "grosshauser@")
        if "B" in ln and any("ss" in x.split("@")[0].lower() for x in f["emails"]):
            trial = re.sub(r"(?<=[a-z])B(?=[a-z])", "ß", ln)
            if trial != ln and any(
                re.sub(r"[^a-z]", "", trial.replace("ß", "ss").lower()) in x.split("@")[0].lower() for x in f["emails"]
            ):
                f["last_name"] = trial
    # 8. look-alike: letter O for digit 0 inside a street number ("1O E. Firestone")
    a = f.get("address") or ""
    if a:
        a2 = re.sub(r"(?<=\d)O(?=\s|[A-Za-z]|\.|$)", "0", a)
        a2 = re.sub(r"(^|[\s,])O(?=\d)", r"\g<1>0", a2)
        if a2 != a:
            f["address"] = a2
    return f
