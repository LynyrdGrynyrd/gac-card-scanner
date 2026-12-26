"""Exports: CSV, vCard and the MC Trade Excel, sign-off versions, export history and re-download. Split out of app/ui.py (audit 2026-10 P2)."""

import io, os, re, csv, json, time, uuid, hashlib, datetime, threading
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response, JSONResponse
from . import store, export, mctrade_sync, auth, crm_source, textclean
from .mctrade_sync import business_only
from . import ui as U

# ---------------------------------------------------------------- exports (reviewer, duplicate guard, history)
FILTERS = {
    "approved_new": "approved, not yet exported",
    "approved": "all approved",
    "all": "all cards",
    "pending": "pending only",
    "rejected": "rejected only",
}


def _in_batch(m, batch):
    """The card (by its meta) is in this batch; no batch given = every batch. Cards without a batch are '__none__'."""
    return not batch or ((m or {}).get("batch") or "__none__") == batch


def _export_set(status, batch="", loaded=None):
    """loaded: what U._active() gave this request, when the caller asks for several batches."""
    cs, metas = loaded or U._active()
    mm = lambda c: metas.get(c["id"]) or {}
    # v0.4.9 #2: 'not yet exported' = not yet in an MC Trade import file (a contacts list doesn't count), or edited since
    if status == "approved_new":
        sent = sent_ids()
        sel = [c for c in cs if c["status"] == "approved" and (c["id"] not in sent or mm(c).get("reexport"))]
    else:
        sel = [c for c in cs if status == "all" or c["status"] == status]
    if batch:
        sel = [c for c in sel if _in_batch(mm(c), batch)]
    probs = []
    # a batch export is only blocked by look-alikes inside the same batch; other people's batches don't block it
    if batch:
        inb = {c["id"] for c in cs if _in_batch(mm(c), batch)}
    for c in sel:  # all batches: look-alikes anywhere in the active queue (pending ones too)
        d = U.dupes(c, cs, metas)
        if batch:
            d["open"] = [x for x in d["open"] if x["card_id"] in inb]
        # round 15 (reviewer r14): rejected look-alikes stay as review hints but never block an export
        clash = [x["card_id"] for x in d["open"] if (store.get(x["card_id"]) or {}).get("status") != "rejected"]
        if clash:
            probs.append(
                {
                    "id": c["id"],
                    "with": clash,
                    "strong": [
                        x["card_id"]
                        for x in d["open"]
                        if x.get("strong") and (store.get(x["card_id"]) or {}).get("status") != "rejected"
                    ],
                    "batch": mm(c).get("batch_label") or mm(c).get("batch") or "",
                }
            )
    return sel, metas, probs


REVIEWER_FILTERS = ("approved_new", "approved")  # anything else (rejected, any free text) is admin-only


def _filter_refused(status, user):
    if user["role"] == "admin":
        return status not in FILTERS and status != "rejected"
    return status not in REVIEWER_FILTERS


BATCH_MSG = "You can export only your own batch. Ask an admin to export other batches or all batches."


def _batch_refused(batch, user):
    """v0.4.2 #1 (mctrade-admin M1): enforced here, not only in the page. A reviewer exports only a batch they started;
    another person's batch, cards with no batch and all batches are admin-only."""
    if user.get("role") == "admin":
        return False
    from . import demo

    if demo.enabled():
        return False  # public demo: every export is a preview of fictional cards
    if not batch or batch == "__none__":
        return True
    oid = U.batch_owner_id(batch)  # v0.4.3 #8: by user id
    return oid is None or oid != user.get("id")  # a batch nobody owns is for admins


PLAINNUM = re.compile(r"[+-]\d+(?:\.\d+)?")
HANDLE = re.compile(r"@[A-Za-z0-9_.]{1,40}(?:\s+@[A-Za-z0-9_.]{1,40})*")

# 2026-12: the look-ahead finds the first digit, so no part can match the same characters in several ways (slow on long text)
NUMBERISH = re.compile(r"[+-](?=[\s().-]*\d)[\d\s().-]+(?:(?:x|ext\.?|extension|#)\s*\d+)?", re.I)


def safe_cell(v):
    """CSV formula-injection guard. A leading ' is added ONLY when a spreadsheet would evaluate the text: it starts with
    = or @ or TAB/CR, or with + / - followed by something that is not a plain phone number or number
    ('+1 330-555-0181' and '-5' stay as they are; '+SUM(1)' and '-2+3' get the '). XLSX cells are always typed as text,
    so the Excel file needs (and gets) no prefix at all."""
    if not isinstance(v, str) or not v:
        return v
    if HANDLE.fullmatch(v):
        return " " + v  # '@gachamber' (social handle): a leading space keeps it text without a stray '
    if v[0] in "=@\t\r":
        return "'" + v
    if v[0] in "+-":
        if PLAINNUM.fullmatch(v):
            return v  # '-5', '+3.5': a number either way, nothing changes
        if NUMBERISH.fullmatch(v) and re.search(r"[\s()]", v) and not re.search(r"\d\s+[+-]\s*\d|\s[+-]\s", v):
            return v  # '+1 330-555-0181' stays; '+1 -1' is arithmetic
        return "'" + v  # '+1-330-555-0182', '+1-1', '+SUM(1)': Excel WOULD calculate it
    return v


def _when(t):
    return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M") if t else ""


def _slug(s, n=40):
    return re.sub(r"[^A-Za-z0-9]+", "-", s or "").strip("-")[:n].strip("-")


def _bname(label):
    """Batch name for file names. Round 8: names are stored as typed; labels from before round 8 had ' · <date/time> · <initials>'
    appended by the page, and only that old suffix is dropped."""
    return re.sub(r"(?: · [^·]*\d{1,2}:\d{2}\s*[AP]M)(?: · [A-Z]{1,4})?$", "", label or "")


def _fname(kind, status, ext, batch_label=""):
    tag = {"approved_new": "new", "approved": "approved", "all": "all", "pending": "pending"}.get(status, _slug(status))
    if batch_label:
        tag += "-" + _slug(_bname(batch_label), 28)
    kind = {"contacts-for-MC-Trade": "MCTrade"}.get(kind, kind)
    # v0.4.6 #7: seconds in the name (a second export in the same minute no longer gets a confusing '-2'), and the MC Trade
    # import file says so: IMPORT-ME_… (its companions are NOT-FOR-IMPORT_…, see comp_name)
    fn = (
        "IMPORT-ME_" if kind == "MCTrade" else ""
    ) + f"GAC-{kind}-{tag}-{datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')}.{ext}"
    # round 15 (manager r14 M-1): two exports never share a file name ("-2", "-3" ... when the name was used before)
    try:
        used = {
            r[0]
            for r in U.db().execute("SELECT filename FROM exports WHERE filename LIKE ?", (fn.rsplit(".", 1)[0] + "%",))
        }
    except Exception:
        used = set()
    n = 2
    base, dot = fn.rsplit(".", 1)
    while fn in used:
        fn = f"{base}-{n}.{dot}"
        n += 1
    return fn


def plural(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


def ids3(ids, k=3):
    """Round 20: '#4, #9, #12 and 7 more' (never a wall of ids)."""
    ids = list(ids)
    h = ", ".join("#" + str(i) for i in ids[:k])
    return h + (f" and {len(ids) - k} more" if len(ids) > k else "")


def same_names(sel, contacts_from=None):
    """Round 15 (mctrade r14 M1): rows of one export that share a first + last name with another row of the export or with
    an MC Trade contact (real export only). MC Trade's import may treat same first+last as one duplicate: review first."""

    def by_name(cards):
        by = {}
        for c in cards:
            n = U._nm(c["fields"])
            if n and " " in n:
                f = c["fields"]  # the name shown is the first card's own: the key has no accents or apostrophes
                shown = " ".join(f"{f.get('first_name') or ''} {f.get('last_name') or ''}".split())
                by.setdefault(n, (shown, []))[1].append(c["id"])
        return by

    by = by_name(sel)
    out = [{"name": nm, "cards": ids, "with": "export"} for nm, ids in by.values() if len(ids) > 1]
    # round 20: the MC Trade match looks at every exported card, the 'twice' check at file rows
    if contacts_from is not None:
        by = by_name(contacts_from)
    rows = crm_source.real()
    if rows:
        have = {}
        for r in rows:
            n = mctrade_sync.name_key(r.get("name") or f"{r.get('first_name', '')} {r.get('last_name', '')}")
            if n:
                have.setdefault(n, []).append(str(r.get("profile_id") or r.get("id") or ""))
        for n, (nm, ids) in by.items():
            if n in have:
                out.append({"name": nm, "cards": ids, "with": "contacts", "profiles": have[n][:5]})
    return out


@U.router.get("/api/export/check")
def export_check(request: Request, status: str = "approved_new", batch: str = ""):
    if _filter_refused(status, request.state.user):
        return JSONResponse(
            {"error": "Only an admin can export pending, rejected or all cards.", "admin_only": True}, 403
        )
    if _batch_refused(batch, request.state.user):
        return JSONResponse({"error": BATCH_MSG, "admin_only": True}, 403)
    loaded = U._active()
    sel, metas, probs = _export_set(status, batch, loaded)
    flagged = [c["id"] for c in sel if (metas.get(c["id"]) or {}).get("override") or U.validate(c["fields"])]
    rows_, held_, sc_, stop_ = None, [], None, ""
    if sel and len(sel) <= 500:  # v0.4.2 #4: ONE source: the page line uses the sheet's own "to check" list
        try:
            sc_ = counts_for(sel, metas, status, _inc(request), waiting=waiting_ids(batch, loaded) if batch else None)
            flagged = sc_["check_ids"]
            rows_ = sc_.get("rows")
            held_ = (sc_.get("changed_ids") or []) + (sc_.get("repeat_ids") or [])
        except HTTPException as e:  # the contacts list can't be read
            stop_ = e.detail
        except Exception:
            sc_ = None
    ok_batches = []
    if probs and not batch:  # all batches is blocked: say which single batches can be exported right now
        for b in sorted({(metas.get(c["id"]) or {}).get("batch") or "__none__" for c in sel}):
            s2, m2, p2 = _export_set(status, b, loaded)
            if s2 and not p2:
                ok_batches.append(
                    {"batch": b, "label": (m2.get(s2[0]["id"]) or {}).get("batch_label") or b, "count": len(s2)}
                )
    cs_, metas_ = loaded
    pend = [
        {
            "id": c["id"],
            "name": f"{c['fields'].get('first_name', '')} {c['fields'].get('last_name', '')}".strip() or "(no name)",
        }
        for c in cs_
        if c["status"] == "pending" and _in_batch(metas_.get(c["id"]), batch)
    ]
    # v0.4.9 #1: a batch whose approved cards all went out already says so (not "Approve some cards first")
    sent_before = 0
    if not sel and status == "approved_new":
        sid_ = sent_ids()
        sent_before = sum(
            1 for c in cs_ if c["status"] == "approved" and c["id"] in sid_ and _in_batch(metas_.get(c["id"]), batch)
        )
    if sent_before:
        why_ = f"{plural(sent_before, 'card')} already exported. Nothing new to import."
    elif stop_:
        why_, rows_ = stop_, 0
    elif sc_ or not sel:
        why_ = why_line(sc_, len(sel))
    else:
        why_ = ""
    return {
        "count": len(sel),
        "rows": rows_,
        "held": len(held_),
        "decide": (sc_ or {}).get("decide_ids") or [],  # so the page can link the cards it says are 'to decide'
        "sent_before": sent_before,
        "ready": (sc_ or {}).get("ready"),
        "why": why_,
        "xlsx_only": bool(stop_),  # that line is about the MC Trade file: a CSV or vCard can still be made
        "duplicates": probs,
        "flagged": flagged,
        "same_names": same_names(sel),
        "ok_batches": ok_batches,
        "pending": pend[:200],
        "pending_count": len(pend),
        "cards": [
            {"id": c["id"], "name": f"{c['fields'].get('first_name', '')} {c['fields'].get('last_name', '')}".strip()}
            for c in sel[:300]
        ],
        "admin_only": _filter_refused(status, request.state.user),
        "versions": export_versions(sel),
    }


def strict_profile_id(c, existing=None, hits=None):
    """MC Trade Profile ID for an 'update existing' card, ONLY when certain (round 6, R3-8): the card's email matches the
    profile exactly and the name fits (2026-12: an office mailbox used to be enough, and the update then renamed a colleague),
    or the exact same name + the same phone with a high score. Two different certain candidates, or anything weaker (e.g. a
    similar name + a shared office line) -> None, and the card goes to review. hits: match() of this card, when known."""
    sure = []
    existing = existing if existing is not None else crm_source.real()
    if existing is None:
        return None  # round 7: never a Profile ID from SAMPLE data
    ix = U._crm_index(existing)
    for m_ in ix.match(c["fields"]) if hits is None else hits:
        exact_name = mctrade_sync.name_key(m_["name"]) == mctrade_sync.name_key(
            f"{c['fields'].get('first_name', '')} {c['fields'].get('last_name', '')}"
        )
        mine = "email exact" in m_["why"] and mctrade_sync.name_fits(c["fields"], ix.byid[str(m_["profile_id"])])
        if mine or (exact_name and "phone exact" in m_["why"] and m_["score"] >= 0.5):
            sure.append(m_["profile_id"])
    sure = list(dict.fromkeys(sure))
    return sure[0] if len(sure) == 1 else None


def crm_look(c, existing=None, hits=None):
    """Round 8: everything classify() needs about one card vs the REAL MC Trade contacts (see mctrade_export.classify)."""
    existing = existing if existing is not None else crm_source.real()
    if existing is None:
        return {}
    f = c["fields"]
    nm = mctrade_sync.name_key(f"{f.get('first_name', '')} {f.get('last_name', '')}")
    ix = U._crm_index(existing)
    hits = ix.match(f) if hits is None else hits
    email, strong, name, same = [], [], [], []
    for m_ in hits:
        pid = str(m_["profile_id"])
        exact = bool(nm) and mctrade_sync.name_key(m_["name"]) == nm
        if "email exact" in m_["why"]:
            email.append(pid)
            strong.append(pid)
            if mctrade_sync.name_fits(f, ix.byid[pid]):
                same.append(pid)
        elif exact and ("phone exact" in m_["why"] or any(w.startswith("org~") for w in m_["why"])):
            strong.append(pid)
        elif exact:
            name.append(pid)
    email, strong, name, same = (list(dict.fromkeys(x)) for x in (email, strong, name, same))
    sure = None if len(email) > 1 else strict_profile_id(c, existing, hits)
    pe = ((ix.byid.get(str(sure)) or {}).get("email") or "").strip().lower() if sure else ""
    return {
        "email": email,
        "strong": strong,
        "name": name,
        "same": same,
        "sure": sure,
        # round 11 (mctrade-r7 F1): the UPDATES row writes the card's FIRST email; any difference from the profile's email
        # holds the card back (a match on the card's second email would otherwise overwrite the profile email)
        "email_differs": bool(sure and pe and (f.get("emails") or [""])[0].strip().lower() not in ("", pe)),
    }


def crm_seen(m):
    """The MC Trade profiles a person had on the screen when choosing "update" or "add as new"; None = no person chose."""
    try:
        return [str(x) for x in json.loads((m or {}).get("crm_seen") or "null")]
    except (TypeError, ValueError):
        return None


def crm_state(c, m, rows, hits, updates_on):
    """What the MC Trade file does with a card that may be one of the real contacts, for the page and the queue: the export's
    own decision. -> (state, choice, profile an update would go to or None, is it the contact itself by name and email).
    state: 'new' | 'update' | 'ask' (left out until a person says who it is) | 'same' (left out: this is the contact).
    choice: what a person chose, '' when it was about other contacts than today's."""
    from . import mctrade_export as mx

    seen, act = crm_seen(m), m.get("crm_action") or ""
    lk = crm_look(c, rows, hits) | {"seen": seen}
    cat = mx.classify(c, act, {}, True, updates_on, lambda _c: lk)[0]
    if act == "update_existing":
        fits = lk["sure"] in (None, *(seen or ())) and set(seen or ()) & {str(x["profile_id"]) for x in hits}
    else:
        fits = {*lk["email"], *lk["strong"], *lk["name"]} <= set(seen or ())
    if cat == mx.REVIEW:
        cat = "same" if lk["same"] else "ask"
    return cat, act if seen is not None and fits else "", lk["sure"], bool(lk["same"])


def crm_hits(f, rows, sample=False):
    """The contacts to show for a card. A real one with the exact name counts whatever its score: the export holds it."""
    nm = mctrade_sync.name_key(f"{f.get('first_name', '')} {f.get('last_name', '')}")
    return [
        x
        for x in U._crm_index(rows).match(f)
        if x["score"] >= 0.3 or (not sample and nm and mctrade_sync.name_key(x["name"]) == nm)
    ]


def _note(c):
    """Note as exported: a stale 'Duplicate of #N (details merged)' on a card that is no longer rejected is dropped."""
    n = c.get("note") or ""
    return U.STALE_DUP.sub("", n).strip(" |") if c.get("status") != "rejected" else n


# v0.4.8 #1-3: one plain sentence per reason a card is not in the import file
CHANGED_WHY = "Edited after export, so it is not in this file unless an admin includes it."  # v0.4.9 #6: one wording
REPEAT_WHY = "Already exported, so it is not in this file."
CSV_ONLY = "Sent before only in a contacts list (CSV), not to MC Trade."


def _nm(s):
    return mctrade_sync.name_key(s).replace(" ", "")  # the stored form has no spaces


def person_keys(first, last, company, emails):
    """v0.4.8 #2: one person = the same email, or the same first + last name at the same company.
    v0.4.9 #3: case, punctuation, a '+tag' in the email and company suffixes (Co / Co. / Company / Inc / LLC ...) are ignored."""
    out = {"e:" + mctrade_sync.norm_email(str(e)) for e in emails or [] if "@" in str(e or "")}
    nm = _nm(f"{first or ''}{last or ''}")
    co = mctrade_sync.norm_company(str(company or ""))
    if nm and co:
        out.add("n:" + nm + "|" + co)
    return out


def _canon(k):
    """A key stored by an older version, in today's form (so 'Test Co.' in an old file matches 'Test Co' today)."""
    if k.startswith("e:"):
        return "e:" + mctrade_sync.norm_email(k[2:])
    if k.startswith("n:") and "|" in k:
        nm, co = k[2:].split("|", 1)
        return "n:" + _nm(nm) + "|" + mctrade_sync.norm_company(co)
    return k


def card_keys(c):
    f = c["fields"]
    return person_keys(f.get("first_name"), f.get("last_name"), f.get("company"), f.get("emails") or [])


def _old_name_keys(c):
    """This card's name key as versions before 2026-12 stored it: only a-z and 0-9 were kept ('Łukasz' -> 'ukasz'), so
    today's key can't be worked out from the stored one (knot 5). A set, like card_keys: empty without a name or company."""
    f = c["fields"]
    nm = re.sub(r"[^a-z0-9]+", "", mctrade_sync.fold(f"{f.get('first_name') or ''}{f.get('last_name') or ''}").lower())
    co = mctrade_sync.norm_company(str(f.get("company") or ""))
    return {"n:" + nm + "|" + co} if nm and co else set()


def keys_of(cards):
    """-> has(k): a stored key, in any form a version stored it, is one of these cards' keys (delete on request)."""
    ks = set()
    for c in cards:
        ks |= card_keys(c) | _old_name_keys(c)
    return lambda k: k in ks or _canon(k) in ks


_PEOPLE_CACHE = {}
_IDX_CACHE = {"sig": None, "val": None}


def forget_people():
    """Delete on request (privacy.hard_delete): the cached person keys hold the deleted person's name and emails."""
    _IDX_CACHE.update(sig=None, val=None)
    _PEOPLE_CACHE.clear()
    U.forget_cards()


def _file_people(path):
    """Person keys of the rows of an earlier import file (older exports didn't store them)."""
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True)
    ws = wb.active
    it = ws.iter_rows(values_only=True)
    hdr = [str(h or "") for h in next(it, [])]
    ix = {h: i for i, h in enumerate(hdr)}
    g = lambda r, k: (r[ix[k]] if k in ix and ix[k] < len(r) else "") or ""
    out = set()
    for r in it:
        out |= person_keys(
            g(r, "IndFirstName"), g(r, "IndLastName"), g(r, "OrgName"), [g(r, "IndEmail"), g(r, "IndEmail2")]
        )
    wb.close()
    return out


def import_index():
    """v0.4.9 #2: THE 'Sent to MC Trade' record. Only MC Trade import files (IMPORT-ME, xlsx) count; a contacts list (CSV)
    never does. -> (people {key: [exports]}, cards {card id: export}); export = {id, file, ts, user, batch, ids, keys}.
    Exports made before v0.4.8 are read from their stored file (or, when the copy is gone, from the cards they listed)."""
    sig = tuple(U.db().execute("SELECT COUNT(*), MAX(id) FROM exports WHERE kind='xlsx'").fetchone())
    if _IDX_CACHE["sig"] == sig and _IDX_CACHE["val"] is not None:
        return _IDX_CACHE["val"]
    people, cards = {}, {}
    rows = (
        U.db()
        .execute(
            "SELECT id, ts, username, batch_label, filename, card_ids, stored, people FROM exports WHERE kind='xlsx' ORDER BY id"
        )
        .fetchall()
    )
    cs = None
    for r in rows:
        ex = {
            "id": r["id"],
            "file": r["filename"],
            "ts": r["ts"],
            "user": r["username"],
            "batch": r["batch_label"] or "",
        }
        try:
            ids = [int(i) for i in json.loads(r["card_ids"] or "[]")]
        except Exception:
            ids = []
        keys = None
        if r["people"]:
            try:
                keys = {_canon(k) for k in json.loads(r["people"])}
            except Exception:
                keys = None
        ex["full"] = False  # True: today's keys of its people are known, not only the stored ones
        if keys is None or r["stored"]:
            if r["id"] not in _PEOPLE_CACHE:
                p = os.path.join(U.EXP, r["stored"]) if r["stored"] else ""
                try:
                    fk = _file_people(p) if p and os.path.isfile(p) else None
                except Exception:
                    fk = None
                if fk is None and keys is None:
                    if cs is None:
                        cs = {c["id"]: c for c in store.all_()}
                    fk = set().union(*[card_keys(cs[i]) for i in ids if i in cs]) if cs else set()
                _PEOPLE_CACHE[r["id"]] = fk
            # knot 5: the stored file gives today's keys, so a name an older version's key cut short ('Łukasz' -> 'ukasz') is found
            keys = (keys or set()) | (_PEOPLE_CACHE[r["id"]] or set())
            ex["full"] = bool(_PEOPLE_CACHE[r["id"]])
        # before v0.4.8 card_ids also listed cards left out of the file: keep only the people in it
        if not r["people"] and keys:
            if cs is None:
                cs = {c["id"]: c for c in store.all_()}
            ids = [i for i in ids if i not in cs or not card_keys(cs[i]) or card_keys(cs[i]) & keys]
        ex["ids"] = set(ids)
        ex["keys"] = keys
        for k in keys:
            people.setdefault(k, []).append(ex)  # every one: colleagues on one mailbox go out in different exports
        for i in ids:
            cards[i] = ex  # the LATEST import file a card was in
    _IDX_CACHE.update(sig=sig, val=(people, cards))
    return people, cards


def sent_ids():
    """Card ids that were in an MC Trade import file (the card itself, not just the same person)."""
    return set(import_index()[1])


def _prior_kind(c, o, metas, shared):
    """What an earlier exported card `o` with the same key says about card `c` (a key is an email, or name + company; a
    mailbox like info@ belongs to a whole office, so an equal key is not yet the same person):
    'same'   surely one person: the same photo, or the same name with a shared address (or phone, see mctrade_export.identical).
    'likely' the same name at the same company, nothing else shared.
    'ask'    the same address under another (or no) name: a misread name, or somebody else. A person must say.
    'other'  only an office mailbox is shared and the names have nothing in common: another person."""
    from . import mctrade_export as mx

    h, f, g = (metas.get(c["id"]) or {}).get("sha256"), c["fields"], o["fields"]
    if (h and h == (metas.get(o["id"]) or {}).get("sha256")) or mx.identical(f, g):
        return "same"
    na, nb = U._nm(f), U._nm(g)
    if not na or not nb:
        return "ask"
    own = any(e.split("@")[0] not in mx.ROLE for e in shared)
    ratio = mctrade_sync._name_ratio(na, nb)
    if shared and (na == nb or (own and ratio > 0.85)):  # 0.85: mctrade_sync.match's own 'similar name'
        return "same"
    if na == nb:
        return "likely"
    if own or ratio > 0.6 or set(na.split()) & set(nb.split()) or not (" " in na and " " in nb):
        return "ask"
    return "other"


def prior_export(c, metas, idx=None, seen=None):
    """THE rule for "is this card, or this person, in MC Trade already?" (held_cards, sent_record and the review page).
    None = no. Else {ex, own, kind, held, kept, cards, ask, email}: `ex` the earlier import file; own = this very card was in
    it; kind, see _prior_kind (own cards: 'same'); cards = the earlier cards it is about; ask = the earlier cards an answer
    'Different person' would still release it from; email = tied by an address.
    held = it stays out of the next file. 'Different person' (kept) answers 'likely' and 'ask', never 'same': for a look-alike
    in another batch that button is what lets a card be approved, so it can't also mean 'add this person a second time'.
    seen = a dict shared by the calls of one request, so each earlier card is read once."""
    people, sent = idx if idx is not None else import_index()
    if c["id"] in sent:
        no_ = {"kept": False, "cards": [], "ask": [], "email": False}
        return {"ex": sent[c["id"]], "own": True, "kind": "same", "held": True} | no_
    seen = {} if seen is None else seen

    def card_(i):
        if i not in seen:
            o = store.get(i)
            seen[i] = o and (o, card_keys(o))
        return seen[i]

    mine, m = card_keys(c), metas.get(c["id"]) or {}
    apart = lambda i: i in U._kept(m) or c["id"] in U._kept(metas.get(i) or {})
    hits = []
    # knot 5: once a record's stored file has expired, a name with 'ł' or 'ß' is only left in the form older versions stored
    old_ = _old_name_keys(c) - mine
    for k in sorted(mine) + sorted(old_):
        for ex in people.get(k) or []:
            if k in old_ and ex["full"]:
                continue
            ids = sorted(i for i in ex["ids"] if i != c["id"])
            # the cards the key came from, not the whole export
            have = [i for i in ids if card_(i) and k in (_old_name_keys(card_(i)[0]) if k in old_ else card_(i)[1])]
            for i in have:
                o, ks = card_(i)
                kind = _prior_kind(c, o, metas, {x[2:] for x in mine & ks if x.startswith("e:")})
                hits.append((kind, apart(i), ex, [i], k.startswith("e:")))
            if not have:
                # the card that gave the key was changed since, so its name can't be compared: held as it always was
                ek = ("edited since", ex["id"])
                if ek not in seen:
                    q = "SELECT card_id FROM card_history WHERE action IN ('edited','merged_from') AND ts>=?"
                    seen[ek] = {r[0] for r in U.db().execute(q, (ex["ts"],))}
                ids = [i for i in ids if i in seen[ek]] or ids
                hits.append(("likely", bool(ids) and all(map(apart, ids)), ex, ids, k.startswith("e:")))
    if not hits:
        return None
    order = ("same", "likely", "ask", "other")
    held = lambda h_: h_[0] == "same" or (h_[0] != "other" and not h_[1])
    hits.sort(key=lambda h_: (not held(h_), order.index(h_[0]), h_[2]["id"]))
    kind, kept, ex, _ids, mail = hits[0]
    of = lambda ok: sorted({i for h_ in hits if ok(h_) for i in h_[3]})
    return {
        "ex": ex,
        "own": False,
        "kind": kind,
        "held": held(hits[0]),
        "kept": kept,
        "cards": of(lambda h_: h_[0] == kind and held(h_) == held(hits[0])),
        "ask": of(lambda h_: h_[0] != "same" and held(h_)),
        "email": mail,
    }


def sent_record(c, metas, idx=None):
    """v0.4.9 #2/#5: the earlier MC Trade import file that keeps this card out of the next one, or None.
    -> (export, own): own = this very card was in it."""
    p = prior_export(c, metas, idx)
    return (p["ex"], p["own"]) if p and p["held"] else (None, False)


def _priors(sel, metas, idx=None):
    """{card id: prior_export()} of the cards that have one. An update of an existing profile is not a new row, and neither
    is a card that names nobody."""
    idx = idx if idx is not None else import_index()
    seen, out = {}, {}
    for c in sel:
        if (metas.get(c["id"]) or {}).get("crm_action") == "update_existing" or business_only(c["fields"]):
            continue
        p = prior_export(c, metas, idx, seen)
        if p:
            out[c["id"]] = p
    return out


def held_cards(sel, metas, idx=None, priors=None):
    """v0.4.8 #1/#2: cards that would be a second 'create new' in MC Trade, so they are not in the import file:
    'changed' = THIS card was in an import file and was edited since; 'repeat' = this card or this person is already in an
    earlier import file. -> (changed [(card, export)], repeat [(card, export)], csv_only {card id}).
    v0.4.9 #2: only import files count; a card sent only in a contacts list (CSV) is csv_only, never 'edited after export'."""
    priors = priors if priors is not None else _priors(sel, metas, idx)
    chg, rep, csv_only = [], [], set()
    for c in sel:
        m, p = metas.get(c["id"]) or {}, priors.get(c["id"])
        if p and p["held"]:
            (chg if p["own"] and m.get("reexport") else rep).append((c, p["ex"]))
        elif m.get("exported") and m.get("crm_action") != "update_existing" and not business_only(c["fields"]):
            csv_only.add(c["id"])
    return chg, rep, csv_only


def _day(ex):
    """'Oct 28', or '' when the date is unknown."""
    t = datetime.datetime.fromtimestamp(ex["ts"]) if ex and ex.get("ts") else None
    return f"{t:%b} {t.day}" if t else ""  # no "%-d": it is glibc-only and raises on Windows


def when_where(ex, user=None):
    """v0.4.9 #4: 'in an earlier export (Oct 28)'; the file name only for the viewer's OWN export."""
    d = _day(ex)
    own = bool(user and ex and (ex.get("user") or "") == (user.get("username") if isinstance(user, dict) else user))
    if own and ex.get("file"):
        return f"in {ex['file']} ({d})"
    if d:
        return f"in an earlier export ({d})"
    return "in an earlier export"


def build_export(
    kind,
    sel,
    metas,
    status,
    who,
    batch_label="",
    preview=False,
    include_changed=False,
    waiting=None,
    vis=None,
    viewer=None,
):
    """include_changed: an admin's choice to put cards exported before in anyway: True (all of them) or a set of card ids.
    A card that waits for an answer ('to decide') is not one of them: 'Different' on the card is that answer."""

    def flag(c):
        m = metas.get(c["id"]) or {}
        ov = U._ov(m)
        errs = U.validate(c["fields"])
        out = []
        if ov:
            out.append(f"APPROVED ANYWAY by {ov.get('by')}: {ov.get('reason')}")
        if errs:
            out.append("CHECK: " + "; ".join(errs.values()))
        out += U.confirmed_lines(c["fields"])  # round 22: hard-check overrides are visible to the importer
        if kind == "csv":  # the import file's own CSV gets it from _warn below, only for the cards that go in
            out += _unseen(U.unseen_checks(c, U.history(c["id"])))
        xb = (
            U.db()
            .execute(
                "SELECT detail FROM card_history WHERE card_id=? AND action='cross_batch_confirmed' ORDER BY id DESC LIMIT 1",
                (c["id"],),
            )
            .fetchone()
        )
        if xb:
            try:
                oth = (json.loads(xb[0] or "{}") or {}).get("cards") or []
            except Exception:
                oth = []
            # v0.4.2 #3 (data-manager): look-alikes later answered 'Different' are not a double-import risk
            kp_ = set(U._kept(m))
            oth = [o for o in oth if o not in kp_ and c["id"] not in set(U._kept(metas.get(o) or {}))]
            if oth or not (U._kept(m) or m.get("dup_resolution") == "keep_both"):
                lst_ = f" ({_oth_list(c['id'], oth)})" if oth else ""
                out.append("Also in another batch: approved over a look-alike" + lst_ + ": check for a double import")
        return " | ".join(out)

    def _unseen(low):
        labs = dict.fromkeys(U.LABEL.get(k, k) for k in low)
        return ["Approved in bulk, still marked Check: " + ", ".join(labs)] if low else []

    def _oth_list(cid, oth):  # v0.4.8 #4: a reviewer sees only same-batch numbers, the rest as a count
        if vis is None:
            return ", ".join("#" + str(o) for o in oth)
        bx_ = (metas.get(cid) or {}).get("batch")
        sh_ = [o for o in oth if bx_ and o in vis and (metas.get(o) or U.meta(o) or {}).get("batch") == bx_]
        nh_ = len(oth) - len(sh_)
        return ", ".join(
            ["#" + str(o) for o in sh_] + ([f"{nh_} card{'s' if nh_ != 1 else ''} {U._ob(nh_)}"] if nh_ else [])
        )

    def aud(c):
        m = metas.get(c["id"]) or {}
        return [
            c["id"],
            c.get("reviewer") or "",
            _when(c.get("decided")),
            m.get("batch_label") or "",
            "not imported (business only)"
            if business_only(c["fields"])
            else {"update_existing": "update existing", "create_new": "create new"}.get(
                m.get("crm_action"), "create new (no MC Trade match)" if c["status"] == "approved" else ""
            ),
            flag(c),
        ]  # round 13 (newcomer r11 #6): never blank for an exported new profile

    def more(c):
        f = c["fields"]
        return [
            f.get("credentials") or "",
            f.get("department") or "",
            f.get("other_address") or "",
            "; ".join(f.get("emails") or []),
            "; ".join(f"{p.get('type')}: {p.get('number')}" for p in f.get("phones") or []),
            _note(c),
        ]

    if kind == "csv":
        b = io.StringIO()
        w = csv.writer(b)
        w.writerow(
            export.COLS
            + [
                "credentials",
                "department",
                "other_address",
                "all_emails",
                "all_phones",
                "note",
                "reviewed_by",
                "decided_at",
                "batch",
                "mc_trade_action",
                "needs_attention",
            ]
        )
        for c in sel:
            r = export._flat(c)
            a = aud(c)
            w.writerow([safe_cell(x) for x in [r[k] for k in export.COLS] + more(c) + a[1:]])
        # BOM: Excel opens UTF-8 correctly
        return (
            ("\ufeff" + textclean.mend(b.getvalue())).encode(),
            "text/csv",
            _fname("contacts", status, "csv", batch_label),
        )
    if kind == "vcf":
        return export.to_vcard(sel).encode(), "text/vcard", _fname("contacts", status, "vcf", batch_label)
    # MC Trade import file: template columns only, one sheet, one row per person (see mctrade_export.py)
    if kind == "xlsx":
        from openpyxl import Workbook
        from . import mctrade_export as mx

        aff = auth.get_setting("mctrade_affcode") or ""
        style = auth.get_setting("phone_format") or "gac"

        def _kept_pair(a, b_):
            return b_ in U._kept(metas.get(a) or {}) or a in U._kept(metas.get(b_) or {})

        _real, bad_ = crm_source.real_checked()
        if bad_:  # never without a word against no list, or the practice one
            raise HTTPException(409, crm_source.UNREADABLE)
        _hint_rows, _ = crm_source.rows_for_hints()

        def _hint(c):
            m_ = U._crm_index(_hint_rows).match(c["fields"])
            return f"{m_[0]['name']} ({m_[0]['organization']})" if m_ else None

        # v0.4.8 #1/#2: cards already sent to MC Trade (edited since, or unchanged / the same person again) are not new rows
        _prior = _priors(sel, metas)
        _chgp, _repp, _csv_only = held_cards(sel, metas, priors=_prior)
        _held_all = [(c, ex, "changed") for c, ex in _chgp] + [
            (c, ex, "ask" if _prior[c["id"]]["kind"] == "ask" else "repeat") for c, ex in _repp
        ]
        _put_in = lambda i: include_changed is True or i in (include_changed or ())

        def _tied(i, p):
            # by card number only: another card's name in a file would outlive a delete on request of that card
            d_ = _day(p["ex"])
            return (
                f"same {'email' if p['email'] else 'name and company'} as {_oth_list(i, p['cards'])}, exported"
                f" {d_ or 'before'}"
            )

        # the same address under another name: neither 'already exported' nor new until somebody says who it is
        _ask = [c for c, _x, k in _held_all if k == "ask"]
        _held = [x for x in _held_all if x[2] != "ask" and not _put_in(x[0]["id"])]
        _chg = [c for c, _x, k in _held if k == "changed"]
        _rep = [c for c, _x, k in _held if k == "repeat"]
        _chg_ids = {c["id"] for c in _chg}
        _rep_ids = {c["id"] for c in _rep}
        _held_ids = _chg_ids | _rep_ids
        # left out by mx.classify, with nothing to decide
        _biz_ids = {c["id"] for c in sel if business_only(c["fields"])}
        # v0.4.9 #4: an earlier export is named by its date; the file name only when it is the viewer's own export
        _chg_files = {c["id"]: when_where(_x, viewer) for c, _x, _k in _held}
        res = mx.build(
            [c for c in sel if c["id"] not in _held_ids | {x["id"] for x in _ask}],
            aff,
            style,
            U.hard_errors,
            kept=_kept_pair,
            confirmed=lambda f_: list(U.valid_confirmations(f_)),
            crm_look=lambda c: crm_look(c, _real) | {"seen": crm_seen(metas.get(c["id"]))},
            crm_real=_real is not None,
            crm_hint=_hint,
            updates_on=auth.get_setting("mctrade_updates_enabled") == "1",
            action=lambda c: "" if c["id"] in _biz_ids else (metas.get(c["id"]) or {}).get("crm_action") or "",
        )
        for c, _x, k in _held:  # in neither import file; listed in the README, the summary and the CSV
            w_ = CHANGED_WHY if k == "changed" else REPEAT_WHY
            res["left"].append((c, w_))
            res["decisions"][c["id"]] = (mx.LEFT, w_)
        for c in _ask:
            w_ = (
                f"NEEDS REVIEW: {_tied(c['id'], _prior[c['id']])}, but under another name. "
                "If this is somebody else, open the card and press Different. If it is the same person, reject this card"
            )
            res["left"].append((c, w_))
            res["decisions"][c["id"]] = (mx.REVIEW, w_)
        hdr, source, rows, left, upd = res["headers"], res["source"], res["rows"], res["left"], res["updates"]

        def _xlsx(title, table):
            wb = Workbook()
            ws = wb.active
            ws.title = title
            for rw in table:
                ws.append(textclean.clean(rw))  # one control character makes openpyxl refuse the whole file
            for rw in ws.iter_rows():
                for cell in rw:
                    if isinstance(cell.value, str):
                        cell.data_type = "s"  # plain text, never a formula; no ' prefix needed
            b_ = io.BytesIO()
            wb.save(b_)
            return b_.getvalue()

        def _book(rws):
            return _xlsx("Sheet1", [hdr] + [mx.cells(hdr, r_) for _c, r_ in rws])

        body_x = _book(rows)
        fn = _fname("contacts-for-MC-Trade", status, "xlsx", batch_label)
        # round 10 (coordinator r3 3c): the READ-ME names the files as they are saved
        rfn = preview_name(fn) if preview else fn
        # companion files (not for import): every non-template column + rows left out, and the READ ME notes
        e = io.StringIO()
        w = csv.writer(e)
        w.writerow(
            [
                "ScanCardID",
                "InImportFile",
                "Why left out",
                "FirstName",
                "LastName",
                "Email2",
                "Website",
                "Credentials",
                "Department",
                "OtherAddress",
                "AllEmails",
                "AllPhones",
                "Social",
                "Note",
                "ReviewedBy",
                "DecidedAt",
                "Batch",
                "MCTradeAction",
                "Check",
            ]
        )
        why = {c["id"]: r for c, r in left}
        cinfo = crm_source.info()
        _smp = []  # round 9 (newcomer r9 N1): cards in the new file that match a SAMPLE contact by email (SAMPLE data only)
        if not cinfo["real"]:
            _sr = crm_source.sample_rows()
            _in = {x["id"] for x, _ in rows}
            _smp = [
                c_["id"]
                for c_ in sel
                if c_["id"] in _in and any("email exact" in m_["why"] for m_ in mctrade_sync.match(c_["fields"], _sr))
            ]
        updids = {c["id"] for c, _ in upd}
        # two cards of one person: one row
        _row_of = {x: t for t, ids_ in (res.get("merged") or {}).items() for x in ids_}
        # 2026-12: what the review page said about a real contact goes along too. By profile number: a contact's name in a
        # stored file would outlive a delete on request of that person
        _maybe = {}
        _new = {x["id"] for x, _ in rows}
        for c in sel if _real is not None else ():
            if _row_of.get(c["id"], c["id"]) not in _new or not (hits_ := crm_hits(c["fields"], _real)):
                continue
            t_ = "; ".join(
                f"profile {x['profile_id']} ({U._why(x['why'])}{', inactive there' if x.get('inactive') else ''})"
                for x in hits_[:3]
            )
            m_ = metas.get(c["id"]) or {}
            by_ = ", added as new by choice" if m_.get("crm_action") == "create_new" and crm_seen(m_) else ""
            _maybe[c["id"]] = f"May already be in MC Trade: {t_}{by_}"
        # v0.4.3 #4 (mctrade-admin L3): a possible MC Trade match is a note in the CSV Check column too
        _mcn = {i: "May already be in MC Trade (practice contacts only)" for i in _smp} | {
            i: "May already be in MC Trade" for i in res["possible"] if i not in _smp
        }  # v0.4.8 #8: capital M
        _mcn |= _maybe
        _cap = lambda t_: t_[:1].upper() + t_[1:]

        def aud(c, _a=aud):
            a_ = _a(c)
            if c["id"] in _mcn and _mcn[c["id"]] not in a_[-1]:
                a_[-1] = " | ".join(x for x in (a_[-1], _cap(_mcn[c["id"]])) if x)
            return a_

        _imp_ids = {c["id"] for c, _ in rows} | {c["id"] for c, _ in upd}
        _flagged = {c["id"] for c in sel if aud(c)[-1]}
        xb_ids, unseen_ = {}, {}
        # cards approved over a cross-batch look-alike warning (coordinator r1 #6): risk of a double import
        for c in sel:
            hist_ = U.history(c["id"])
            low_, row_ = U.unseen_checks(c, hist_), _row_of.get(c["id"], c["id"])
            if low_ and row_ in _imp_ids:
                unseen_.setdefault(row_, []).extend(low_)
            for h in hist_:
                if h["action"] == "cross_batch_confirmed":
                    d_ = h.get("detail") if isinstance(h.get("detail"), dict) else {}
                    xb_ids[c["id"]] = d_.get("cards") or []
            # v0.4.1 #5 (datamanager #4): 'Different' reaches the export: look-alikes marked different are not a double-import risk
            kp_ = set(U._kept(metas.get(c["id"]) or {}))
            if c["id"] in xb_ids:
                xb_ids[c["id"]] = [
                    o for o in xb_ids[c["id"]] if o not in kp_ and c["id"] not in set(U._kept(metas.get(o) or {}))
                ]
                if not xb_ids[c["id"]] or (metas.get(c["id"]) or {}).get("dup_resolution") == "keep_both" and not kp_:
                    xb_ids.pop(c["id"])
        tpl_real = source == "GAC template file"
        # round 22 (mctrade-admin r21 H1): ONE source for every count (README, sign-off, dry run)
        cnt_ = mx.counts(res["decisions"])
        conf_ = [(c["id"], ln) for c in sel for ln in U.confirmed_lines(c["fields"])]
        ovr_ = [c["id"] for c in sel if U._ov(metas.get(c["id"]) or {})]
        # v0.3.2 (newcomer v0.3.1): short and plain; empty/zero lines left out; ONE warning line per card
        _warn = {}
        for i in _smp:
            _warn.setdefault(i, []).append("may already be in MC Trade (practice contacts only)")
        for i in res["possible"]:
            if i not in _smp:
                _warn.setdefault(i, []).append("may already be in MC Trade")
        for i, t_ in _maybe.items():
            _warn.setdefault(_row_of.get(i, i), []).append(t_[:1].lower() + t_[1:])
        # an update can't be taken back in MC Trade: whatever is odd about it is said
        _old = {str(r_["profile_id"]): r_ for r_ in _real or ()}
        _renamed = []
        for c_, r_ in upd:
            pid_, f_ = r_["ProfileID"], c_["fields"]
            o_, w_ = _old.get(pid_) or {}, _warn.setdefault(c_["id"], [])
            for k_, lab_ in (("last_name", "last name"), ("first_name", "first name")):
                if mctrade_sync.name_key(o_.get(k_)) != mctrade_sync.name_key(f_.get(k_)):
                    w_.append(f"changes the {lab_} in MC Trade profile {pid_} from {o_.get(k_)} to {f_.get(k_)}")
                    if k_ == "last_name":
                        _renamed.append(c_["id"])
            if mctrade_sync.norm_email(o_.get("email")) not in [
                mctrade_sync.norm_email(x) for x in f_.get("emails") or []
            ]:
                w_.append(
                    f"matched MC Trade profile {pid_} by name and phone only (no email to compare): a relative with the "
                    "same name?"
                )
            if o_.get("inactive"):
                w_.append(f"MC Trade profile {pid_} is marked Inactive")
            if not w_:
                del _warn[c_["id"]]
        for i in xb_ids:
            _warn.setdefault(i, []).append("may match someone approved in another batch")
        for c_, _x, _k in _held_all:
            if _k != "ask" and _put_in(c_["id"]):  # "Include all anyway" leaves the cards to decide out
                _warn.setdefault(c_["id"], []).append("already exported: may be added twice")
        # a person who shares an address with somebody exported earlier goes in as new, but never without a word:
        # an import can't be undone
        _going = _imp_ids | {x for ids_ in (res.get("merged") or {}).values() for x in ids_}
        for i, p_ in sorted(_prior.items()):
            if i in _going and not p_["held"]:
                _warn.setdefault(i, []).append(_tied(i, p_) + (", marked different" if p_["kept"] else ""))
        _in_rows = {c_["id"] for c_, _ in rows}
        for c_, _ in rows + upd:  # 2026-12: a street in the City column (or an empty one) no longer counts as clean
            if mx.IND["city"] in hdr and not mx.address_split_ok(c_["fields"].get("address")):
                _warn.setdefault(c_["id"], []).append(
                    "the address could not be split into street, city, state and ZIP: check the address columns"
                )
        for i in sorted(_csv_only & _in_rows):
            _warn.setdefault(i, []).append(CSV_ONLY[0].lower() + CSV_ONLY[1:].rstrip("."))
        for i in _biz_ids:
            _warn.pop(i, None)  # about importing somebody twice
        # new last names first, and all of them: MC Trade may match an update on the last name
        _wl = [
            f"Check #{i}: {_cap(' and '.join(v))}."
            for i, v in sorted(_warn.items(), key=lambda x: (x[0] not in _renamed, x[0]))
        ]
        _wn = max(10, len(_renamed))
        # after _wl: about half the cards carry a Check, so the READ-ME gets one line with a number instead of one per card
        for i, low_ in unseen_.items():
            _warn.setdefault(i, []).extend(x[:1].lower() + x[1:] for x in _unseen(low_))
        # v0.4.9 #2: the CSV "Check" column carries every note the READ-ME points to ('see the CSV'), the 'Already exported'
        # and contacts-list-only notes included
        _hw = {
            c_["id"]: (CHANGED_WHY if k_ == "changed" else REPEAT_WHY).replace(
                ", so it is not in this file",
                f" ({_chg_files.get(c_['id']) or 'in an earlier export'}), so it is not in this file",
            )
            for c_, _x, k_ in _held
        }
        for c in sel:
            f_ = c["fields"]
            a = list(aud(c))
            em = f_.get("emails") or []
            notes_ = [x for x in str(a[-1] or "").split(" | ") if x]
            for t_ in (
                [_cap(x) for x in _warn.get(c["id"], [])]
                + ([_hw[c["id"]].rstrip(".")] if c["id"] in _hw else [])
                + ([CSV_ONLY.rstrip(".")] if c["id"] in _csv_only and c["id"] not in _in_rows else [])
            ):
                if t_.lower() not in " | ".join(notes_).lower():
                    notes_.append(t_)
            a[-1] = " | ".join(notes_)
            if c["id"] in updids:
                inimp = "updates file"
            elif c["id"] in why:
                inimp = "no"
            else:
                inimp = "yes"
            w.writerow(
                [
                    safe_cell(x)
                    for x in [
                        c["id"],
                        inimp,
                        why.get(c["id"], ""),
                        mx.clean(f_.get("first_name")),
                        mx.clean(f_.get("last_name")),
                        em[1] if len(em) > 1 else "",
                        mx.clean(f_.get("website")),
                    ]
                    + [mx.clean(x) for x in more(c)[:5]]
                    + [" ".join(f_.get("social") or []), mx.clean(_note(c))]
                    + a[1:]
                ]
            )
        _web = website_warnings(sel, metas, rows + upd, res.get("merged"))
        _review = {int(k) for k, v in res["decisions"].items() if v[0] == mx.REVIEW}
        _named = set(_warn) | {i for i, _ in conf_[:20]} | set(ovr_) | {i for i, _w, _y in _web} | _review
        _more = _flagged - _named - _biz_ids
        # v0.4.4 #3 (data-manager M1, reviewer): ONE 'To check' set: the Check-line cards + the cards a person must decide (NEEDS REVIEW).
        # Screen, Save dialog, READ-ME Totals, dry run and Preview all use it.
        _chk0 = set(_warn) | {i for i, _ in conf_} | set(ovr_) | _flagged | {i for i, _w, _y in _web}
        _tc = (_chk0 | _review) - _biz_ids
        # v0.4.5 #8 (data-manager: Why said only "see the READ-ME"): the real reasons, so the summary works on its own
        _why = {i: list(v) for i, v in _warn.items()}
        _cl = {}  # v0.4.7 #9 (data-manager): short why, "Email, website confirmed" (the full lines stay in the READ-ME)
        for i, ln in conf_:
            _cl.setdefault(i, []).append(str(ln).split(" confirmed by ")[0].strip())
        for i, labs in _cl.items():
            labs = list(dict.fromkeys(labs))
            t_ = ", ".join([labs[0]] + [x[:1].lower() + x[1:] for x in labs[1:]]) + " confirmed"
            _why.setdefault(i, []).append(t_)
        for i in ovr_:
            _why.setdefault(i, []).append("approved with a reason despite a warning")
        for i, w_, y_ in _web:
            _why.setdefault(i, []).append(f"website {w_}: {y_}")
        for k, v in res["decisions"].items():
            if v[0] == mx.REVIEW:
                _why.setdefault(int(k), []).append(
                    "needs a decision: " + str(v[1] or "possible match in MC Trade").rstrip(".")
                )
        for c in sel:
            if c["id"] in _flagged and c["id"] not in _why:
                _why[c["id"]] = [str(aud(c)[-1]).rstrip(".")]
        _has_web = any(mx.canonical(h) in ("Website", "IndWebsite") for h in hdr if h)
        # One row count for the screen, READ-ME, summary sheet and dry run.
        # v0.4.7 #3: rows = clean + to_check (in the file); cards to check that are NOT in the file are counted apart
        _merged_in = {x for t_, ids_ in (res.get("merged") or {}).items() if t_ in _imp_ids for x in ids_}
        # v0.4.8 #1: only these are marked exported (and listed in the export's card_ids)
        _in_file = _imp_ids | _merged_in
        _fix = {c["id"] for c, w_ in left if str(w_).startswith("FIX FIRST")}
        _waiting = [i for i in (waiting or []) if i not in _in_file]
        # The same source information travels with the counts on the page, at sign-off and after Save.
        sources = (
            "Uploaded MC Trade template." if tpl_real else "Default columns. Check them against MC Trade's template."
        )
        if res["unknown_cols"]:
            sources += f" The scanner leaves {plural(len(res['unknown_cols']), 'template column')} blank."
        if cinfo["real"]:
            sources += f" Compared with {plural(cinfo['people'], 'person', 'people')} in the contacts file."
        else:
            sources += " No MC Trade contacts file. Check for existing members before importing."
        _ready = {
            "sources": sources,
            "rows": len(rows) + len(upd),
            "clean": len(_imp_ids - _tc),
            "to_check": len(_imp_ids & _tc),
            "outside": len(_tc - _in_file - _held_ids),
            "changed": len(_chg),
            "repeat": len(_rep),
            "fix": len(_fix - _held_ids),
            "business": len(_biz_ids),
            "waiting": len(_waiting),
            "files": (4 + bool(upd)) if (rows or upd) else 0,
        }

        def _one_file(ids):  # the earlier export these cards were in, when it is the same one for all of them
            files = {_chg_files[i] for i in ids}
            return files.pop() if len(files) == 1 else ""

        _chg_from, _rep_from = _one_file(_chg_ids), _one_file(_rep_ids)
        if res["unknown_cols"]:
            _tpl_note = f"Template columns the scanner leaves blank: {', '.join(res['unknown_cols'])}."
        elif tpl_real:
            _tpl_note = "Columns from the uploaded MC Trade template."
        else:
            _tpl_note = "The column names have not been checked against MC Trade's own import template."
        # Keep the primary workbook for existing clients even on update-only exports. Only name files with rows.
        if preview:
            import_note = "These are preview copies: import none of them."
        elif rows:
            import_note = f"Import only: {rfn}"
            if upd:
                import_note += f" and, separately, {comp_name(rfn, '-UPDATES.xlsx')}"
        elif upd:
            import_note = f"Import only: {comp_name(rfn, '-UPDATES.xlsx')}. Skip the empty new contacts file"
        else:
            import_note = ""
        if not preview and import_note:
            import_note += ". The NOT-FOR-IMPORT files are for reading."
        # v0.4.7 #9 (data-manager L5): no summary row at the end of the CSV (it read as a blank row); the Ready line is in the READ-ME and summary
        readme = "\n".join(
            [
                *(
                    [
                        "*** PREVIEW: import none of these files. Nothing was marked as exported; use Export for the real file. ***"
                    ]
                    if preview
                    else []
                ),
                "GAC Card Scanner: MC Trade import file"
                if not preview
                else "GAC Card Scanner: MC Trade preview (not for import)",
                ready_line(_ready) if not preview else "",
                readme_totals(cnt_, len(_imp_ids & _tc), notin=notin_parts(_ready))
                if preview
                else f"New contacts: {len(rows)}. Updates: {len(upd)}.",
                *(
                    [
                        f"{ids3(sorted(_chg_ids))}: "
                        + (
                            CHANGED_WHY
                            if len(_chg) == 1
                            else CHANGED_WHY.replace("so it is", "so they are").replace("includes it", "includes them")
                        )
                        + (f" Sent {_chg_from}." if _chg_from else "")
                    ]
                    if _chg
                    else []
                ),  # v0.4.9 #6: one wording
                *(
                    [
                        f"{ids3(sorted(_rep_ids))}: Already exported, so not in this file"
                        + (f", {_rep_from}" if _rep_from else "")
                        + "."
                    ]
                    if _rep
                    else []
                ),
                *([f"{ids3(_waiting)}: Waiting for an admin, so not in this file."] if _waiting else []),
                (
                    ""
                    if preview
                    else ("Before importing: read the “Check” lines. " if _tc else "")
                    + "An import can't be undone. The scanner only creates files."
                ),
                f"Made by GAC Card Scanner {_ver()} on {_when(time.time())} by {who}"
                + (f" · batch {batch_label}" if batch_label else "")
                + f" · {plural(len(sel), 'card')}.",
                # v0.4.6 #7 (READ-ME said "DO NOT IMPORT" and "Import this file only"): a preview names no file to import
                _tpl_note,
                (
                    "Compared with MC Trade contacts: " + cinfo["source"] + "."
                    if cinfo["real"]
                    else "No list of MC Trade contacts is loaded, so the scanner could not check who is already in MC Trade."
                ),
                (
                    "Before the first full import, have an admin test 2 rows in an approved test environment: "
                    "one fictional new contact and one update to a fictional member. "
                    "Check the employer links, affiliation and member-since date. Leave out any rows already imported."
                    if not preview and (rows or upd)
                    else ""
                ),
                import_note,
                *[f"Check: #{i} {ln}" for i, ln in conf_[:20]],
                (f"… and {len(conf_) - 20} more confirmed values in the CSV." if len(conf_) > 20 else ""),
                (f"Check: {plural(len(ovr_), 'card')} approved anyway (see the CSV)." if ovr_ else ""),
                (
                    f"Updates: {comp_name(rfn, '-UPDATES.xlsx')} ({plural(len(upd), 'row')}). MemberSince is left blank: after the 2-row test, check that MC Trade kept the member's date."
                    if upd
                    else ""
                ),
                (f"Not in this template (CSV only): {', '.join(res['unfilled'])}." if res["unfilled"] else ""),
                (f"Every row gets the group code '{aff}'. It must already exist in MC Trade." if aff else ""),
                ("" if _has_web else "Websites: this template has no website column, so websites are only in the CSV."),
                (f"Combined with another row: {ids3(sorted(_merged_in))}." if _merged_in else ""),
                (
                    f"To fix first, not in this file: {ids3(sorted(_fix - _held_ids))}. The CSV says why."
                    if _fix - _held_ids
                    else ""
                ),
                (
                    f"Business only, not in this file: {ids3(sorted(_biz_ids))}. MC Trade imports people; the CSV has them."
                    if _biz_ids
                    else ""
                ),
                # round 20 (mctrade-admin r19 F1): 'in this export N times' only when 2+ ROWS of the import files share the name
                *[
                    f"Check, same name: {g['name']} is on {plural(len(g['cards']), 'card')} {ids3(g['cards'])}"
                    + (
                        f" ({plural(len(g['cards']), 'row')} in this export)"
                        if g["with"] == "export"
                        else f" and already in MC Trade (profile {', '.join(g.get('profiles') or [])})"
                    )
                    + ". MC Trade may merge people with the same name: check they are different, or merge them."
                    for g in same_names([c for c, _ in rows] + [c for c, _ in upd], contacts_from=sel)
                ],
                (
                    f"Check, to review: {cnt_[mx.REVIEW]} {U._s(cnt_[mx.REVIEW], 'card')} ({ids3([k for k, v in res['decisions'].items() if v[0] == mx.REVIEW])}) "
                    "are in neither file: a person must decide (the CSV says why)."
                    if cnt_[mx.REVIEW]
                    else ""
                ),
                (
                    f"Check: {plural(len(unseen_), 'card was', 'cards were')} approved in bulk with fields still marked Check: {ids3(sorted(unseen_))}. "
                    f"Compare {'it' if len(unseen_) == 1 else 'them'} with the photo (the CSV says which fields)."
                    if unseen_
                    else ""
                ),
                *_wl[:_wn],
                (f"… and {len(_wl) - _wn} more cards to check (see the CSV)." if len(_wl) > _wn else ""),
                *(
                    ["Check, marked different but identical: " + x for x in res["conflicts"]]
                    if len(res["conflicts"]) <= 3
                    else [
                        f"Check, marked different but identical: {len(res['conflicts'])} cards, each exported once (the CSV says which)."
                    ]
                ),
                *[f"Check website: #{i} has {w} ({why}). Compare it with the photo." for i, w, why in _web],
                # v0.4.2 #4 (coordinator L): plain wording; the same cards are in the sheet's "To check" count
                # v0.4.3 #8 (data-manager/newcomer): "More notes" counts only cards NOT already named on a Check line above
                (
                    f"More notes: {plural(len(_more), 'other card')} {'has' if len(_more) == 1 else 'have'} a note in the CSV “Check” column. Read them before importing."
                    if _more
                    else ""
                ),
                "Second emails and phones, notes and reviewer are in the CSV, not in the import file.",
            ]
        )
        readme = "\n".join(x for x in readme.split("\n") if x.strip())
        _seen = set()
        # round 24: each warning once
        readme = "\n".join(x for x in readme.split("\n") if not x.strip() or not (x in _seen or _seen.add(x)))
        extra, readme = textclean.mend(e.getvalue()), textclean.mend(readme)
        comp = {"extra.csv": ("\ufeff" + extra).encode(), "readme.txt": readme.encode()}
        if upd:
            comp["updates.xlsx"] = _book(upd)
        # v0.4.4 #8 (data-manager): the summary sheet is back, as its own workbook (the import file stays one template sheet)
        _summary_rows = (
            ["GAC Card Scanner export summary (not for import)"],
            [ready_line(_ready)],
            ["Batch", batch_label or "All batches"],
            ["Cards", len(sel)],
            ["New contacts", cnt_[mx.NEW]],
            ["Updates", cnt_[mx.UPDATE]],
            ["Rows to check", len(_imp_ids & _tc)],
            ["Cards to decide", _ready["outside"]],
            *([["Edited after export (not in this file)", len(_chg)]] if _chg else []),
            *([["Already exported (not in this file)", len(_rep)]] if _rep else []),
            *([["Waiting for admin", len(_waiting)]] if _waiting else []),
            [],
            ["Card", "Why to check it"],
            *[
                [
                    f"#{i}",
                    _cap(
                        "; ".join(dict.fromkeys(_why.get(i, []))) or (_mcn.get(i) or "a note in the CSV Check column")
                    ),
                ]
                for i in sorted(_tc)
            ],
            *(
                [[], ["Card", "Not in this file", "Earlier export"]]
                + [
                    [f"#{c['id']}", CHANGED_WHY if k == "changed" else REPEAT_WHY, _chg_files.get(c["id"]) or ""]
                    for c, _x, k in _held
                ]
                if _held
                else []
            ),
        )
        comp["summary.xlsx"] = _xlsx(
            "Summary", [[safe_cell(x) if isinstance(x, str) else x for x in rw_] for rw_ in _summary_rows]
        )
        # round 9 (mctrade-r6): what each update row would overwrite in MC Trade, old value next to new
        _byid = {str(r_["profile_id"]): r_ for r_ in (crm_source.real() or [])}
        _udiff = []
        # round 13 (mctrade-r8 R2): only columns that are really in the file (no phantom IndWebsite)
        _inhdr = {mx.canonical(h) for h in hdr if h}
        for c_, r_ in upd:
            old_ = _byid.get(str(r_.get("ProfileID"))) or {}
            f_ = c_["fields"]
            pairs = [
                (
                    "Name",
                    f"{old_.get('first_name', '')} {old_.get('last_name', '')}".strip(),
                    f"{f_.get('first_name', '')} {f_.get('last_name', '')}".strip(),
                ),
                ("Organization", old_.get("organization", ""), f_.get("company", "")),
                ("Email", old_.get("email", ""), (f_.get("emails") or [""])[0]),
                ("Phone", old_.get("phone", ""), ((f_.get("phones") or [{}])[0] or {}).get("number", "")),
            ]
            _udiff.append(
                {
                    "card": c_["id"],
                    "profile_id": str(r_.get("ProfileID")),
                    "fields": [
                        {
                            "field": k,
                            "old": o or "",
                            "new": n or "",
                            "changes": U._digits(o) != U._digits(n)
                            if k == "Phone"
                            else (o or "").strip().lower() != (n or "").strip().lower(),
                        }
                        for k, o, n in pairs
                    ]
                    # round 11 (mctrade-r7 F2): EVERY other column the UPDATES row writes is listed too. The contacts export
                    # doesn't hold MC Trade's current value for these, so it is shown as unknown (old=None).
                    + [
                        {"field": h_, "old": None, "new": str(v_), "changes": None}
                        for h_, v_ in r_.items()
                        if v_ not in (None, "")
                        and mx.canonical(h_) in _inhdr
                        and h_
                        not in (
                            "ProfileID",
                            "MemberSince",
                            "OrgInd",
                            "IndFirstName",
                            "IndLastName",
                            "OrgName",
                            "IndEmail",
                            "IndPhone",
                        )
                    ],
                }
            )
        _ready["text"] = ready_line(_ready)
        summ = {
            "ready": _ready,
            "mc_possible": {str(k): v for k, v in sorted(_mcn.items())},
            "check_ids": sorted(_chk0),
            "to_check_ids": sorted(_tc),  # v0.4.1 #4: the cards behind the READ-ME "Check" lines
            "new_rows": len(rows),
            "update_rows": len(upd),
            "cards": len(_in_file),
            "left_out": len(left),
            "sample_email_matches": _smp,
            "changed_ids": sorted(_chg_ids),
            "repeat_ids": sorted(_rep_ids),
            "held_files": {str(k): v for k, v in _chg_files.items()},
            "csv_only_ids": sorted(_csv_only),
            "in_file_ids": sorted(_in_file),
            "people": sorted(
                set().union(*[card_keys(c_) for c_ in sel if c_["id"] in _in_file and c_["id"] not in updids])
            ),
            "waiting_ids": _waiting,
            "left_ids": [c["id"] for c, _ in left if c["id"] not in _in_file and c["id"] not in _held_ids],
            "review": res["review"],
            "possible": res["possible"],
            "crm_real": cinfo["real"],
            "decisions": {str(k): v[0] for k, v in res["decisions"].items()},
            "counts": cnt_,
            # v0.4.2 #3 (reviewer Med): the preview says which new rows may already be in MC Trade, instead of a plain "new profile"
            "_view": {
                "headers": list(hdr),
                "rows": [mx.cells(hdr, r_) for _, r_ in rows],
                "row_notes": [_cap("; ".join(_warn.get(c["id"], []))) for c, _ in rows],
                "row_ids": [c["id"] for c, _ in rows],
                "updates": [mx.cells(hdr, r_) for _, r_ in upd],
                "update_diff": _udiff,
                "left": [[c["id"], why_] for c, why_ in left],
                "source_text": f"Columns: {source}. MC Trade contacts: {cinfo['source']}.",
                "warnings": [
                    f"#{i}: approved although look-alikes ({_oth_list(i, os_)}) were approved in another batch"
                    for i, os_ in xb_ids.items()
                ]
                + [f"#{i}: check the website {w} ({why})" for i, w, why in _web],
            },
        }
        return body_x, MT["xlsx"], fn, comp, summ
    raise HTTPException(404)


def _ver():
    try:
        from . import updates

        return updates.current_version()
    except Exception:
        return ""


def notin_parts(r):
    """v0.4.8 #1: why cards are not in the file, one short reason each ('1 edited after export')."""
    return [
        x
        for x in (
            f"{r['changed']} edited after export" if r.get("changed") else "",
            f"{r['repeat']} already exported" if r.get("repeat") else "",
            f"{r['outside']} to decide" if r.get("outside") else "",
            f"{r['fix']} to fix first" if r.get("fix") else "",
            f"{r['business']} business only" if r.get("business") else "",
            f"{r['waiting']} waiting for admin" if r.get("waiting") else "",
        )
        if x
    ]


def ready_line(r):
    """The API's 'clean' count means rows without flags. Only MC Trade can confirm an import."""
    t = (
        f"In the file: {plural(r['rows'], 'row')} ({r['clean']} without flags, {r['to_check']} to check)."
        if r["rows"]
        else "Nothing new to import."
    )
    p = notin_parts(r)
    if p:
        t += " Not in the file: " + ", ".join(p) + "."
    return t + (" Test 2 rows first." if r["rows"] > 2 else "")


def preview_name(fn):
    return "PREVIEW-NOT-FOR-IMPORT_" + re.sub(r"^(?:PREVIEW-)?(?:NOT-FOR-IMPORT_|IMPORT-ME_)?", "", fn)


def readme_totals(cnt, to_check=None, outside=0, notin=None):
    """v0.4.8 #8: plain totals: 'In the file: 3 new contacts (1 to check). Not in the file: 1 left out, 2 to decide.'
    to_check = rows of the file to check (None: the dry run, where cards to decide are counted instead)."""
    from . import mctrade_export as mx

    t = (
        f"In the file: {plural(cnt[mx.NEW], 'new contact')}"
        + (f", {plural(cnt[mx.UPDATE], 'update')}" if cnt[mx.UPDATE] else "")
        + (f" ({to_check} to check)" if to_check else "")
        + "."
    )
    if notin is None:
        notin = [
            x
            for x in (
                f"{cnt[mx.LEFT]} left out" if cnt[mx.LEFT] else "",
                f"{cnt[mx.REVIEW]} to decide" if to_check is None and cnt[mx.REVIEW] else "",
                f"{outside} to decide" if outside else "",
            )
            if x
        ]
    return t + (" Not in the file: " + ", ".join(notin) + "." if notin else "")


def comp_name(fn, suf):
    """Companion file name. The UPDATES file never says '-new-' (it holds updates of EXISTING profiles, not new ones)."""
    base = os.path.splitext(fn)[0]
    if suf == "-UPDATES.xlsx":
        base = base.replace("-MCTrade-new-", "-MCTrade-")
    # v0.4.6 #7: the import files say IMPORT-ME, every other file says NOT-FOR-IMPORT (older exports keep their names)
    if base.startswith("PREVIEW-"):
        return preview_name(base) + suf
    if base.startswith("IMPORT-ME_"):
        return ("IMPORT-ME-UPDATES_" if suf == "-UPDATES.xlsx" else "NOT-FOR-IMPORT_") + base[len("IMPORT-ME_") :] + suf
    return base + suf


# round 15 (second-round bots): only ONE real export of a batch (or of overlapping cards) runs at a time. A second one
# started while the first is still building gets 409 'export_busy' instead of exporting (and marking) the same cards twice.
EXPORT_BUSY = {}
_EXL = threading.Lock()


def _export_claim(key, ids, who):
    with _EXL:
        for k, (ids2, w2, t2) in EXPORT_BUSY.items():
            if k == key or (ids & ids2):
                return {"by": w2, "since": t2}
        EXPORT_BUSY[key] = (ids, who, time.time())
        return None


def _export_release(key):
    with _EXL:
        EXPORT_BUSY.pop(key, None)


def export_versions(sel, ms=None):
    """Round 16 (manager/coordinator r15 H1): what an export sign-off was reviewed against: the template, the contacts file
    and the exact cards (id + version). The page sends these back with the real export; if any changed meanwhile the
    export is refused (409 'stale_review') instead of building a file nobody looked at."""
    # v0.4.12 (review F6): plus the card settings that decide which file a row goes to, or whether it is held back
    ms = U.all_metas() if ms is None else ms
    mv = lambda i: "|".join(
        str((ms.get(i) or {}).get(k) or "") for k in ("crm_action", "crm_seen", "kept_apart", "needs_admin")
    )
    cv = hashlib.sha256(
        ",".join(f"{c['id']}:{U.card_version(c)}:{mv(c['id'])}" for c in sorted(sel, key=lambda c: c["id"])).encode()
    ).hexdigest()[:12]
    # the admin settings that shape a row (group code, phone style) or decide its file (updates on or off): changed after the
    # sign-off, the file would not be the one somebody looked at
    st = json.dumps([auth.get_setting(k) for k in ("mctrade_affcode", "phone_format", "mctrade_updates_enabled")])
    return {
        "template": U.template_version(),
        "contacts": U.contacts_version(),
        "cards": cv,
        "settings": hashlib.sha256(st.encode()).hexdigest()[:12],
    }


SUSPECT_WEB = re.compile(
    r"phish|login|verify|secure-?|account|update-?info|signin|wallet|bit\.ly|tinyurl|xn--|^\d+\.\d+\.\d+\.\d+$", re.I
)


def _wdom(w):
    w = re.sub(r"^[a-z]+://", "", str(w or "").strip().lower()).split("/")[0].split(":")[0]
    return w[4:] if w.startswith("www.") else w


def website_warnings(sel, metas, rows=None, merged=None):
    """Round 16 (mctrade r15 M2): a website that does not match the card's email domain(s) AND either came in through a
    merge or looks like a phishing / login / short-link / IP address domain. -> [(card id, website, why)] for the READ-ME."""
    merged_into = {}
    for cid_, m_ in (metas or {}).items():
        d_ = str((m_ or {}).get("dup_resolution") or "")
        if d_.startswith("merged_into:"):
            try:
                merged_into.setdefault(int(d_.split(":", 1)[1]), []).append(cid_)
            except ValueError:
                pass
    for tgt, ids_ in (merged or {}).items():  # round 17 (mctrade r16): rows merged at export time count as merges too
        for x_ in ids_:
            if x_ not in merged_into.get(tgt, []):
                merged_into.setdefault(tgt, []).append(x_)
    out = []
    # round 17 (mctrade r16): with the export's rows, only cards that ARE in an import file are listed, under the exported
    # row's card id, with the website the row really carries (it may have come from a merged-away card)
    items = (
        [(c, str(r_.get("Website") or r_.get("IndWebsite") or "")) for c, r_ in rows]
        if rows is not None
        else [(c, c["fields"].get("website") or "") for c in sel]
    )
    for c, w in items:
        w = (w or "").strip()
        d = _wdom(w)
        if not d:
            continue
        eds = {e.split("@")[-1].strip().lower() for e in c["fields"].get("emails") or [] if "@" in e}
        if any(d == e or d.endswith("." + e) or e.endswith("." + d) for e in eds):
            continue
        why = []
        if SUSPECT_WEB.search(d):
            why.append("the domain looks like a phishing, login or short-link address")
        if c["id"] in merged_into:
            why.append("it came in through a merge (from #" + ", #".join(str(x) for x in merged_into[c["id"]]) + ")")
        if why:
            out.append(
                (
                    c["id"],
                    w,
                    "; ".join(why) + (f"; it doesn't match the email domain {', '.join(sorted(eds))}" if eds else ""),
                )
            )
    return out


def waiting_ids(batch="", loaded=None):
    """v0.4.7 #4 / v0.4.8 #8: pending cards waiting for an admin in this batch (all batches when none is given)."""
    cs_, m_ = loaded or U._active()
    return sorted(
        c["id"]
        for c in cs_
        if c["status"] == "pending" and (m_.get(c["id"]) or {}).get("needs_admin") and _in_batch(m_.get(c["id"]), batch)
    )


@U.router.get("/api/export/summary")
def export_summary(request: Request, status: str = "approved_new", batch: str = "", kind: str = "xlsx"):
    """v0.4 #5: the counts for the export sheet ("12 new, 1 to check"), from the same server re-check the export runs.
    Counts only: no names, no file, nothing marked as exported."""
    if _filter_refused(status, request.state.user):
        return JSONResponse(
            {"error": "Only an admin can export pending, rejected or all cards.", "admin_only": True}, 403
        )
    if _batch_refused(batch, request.state.user):
        return JSONResponse({"error": BATCH_MSG, "admin_only": True}, 403)
    loaded = U._active()
    sel, metas, probs = _export_set(status, batch, loaded)
    w_ = waiting_ids(batch, loaded)
    u_ = request.state.user or {}
    # v0.4.8 #12: an admin also sees how many wait in ALL batches (one list across batches)
    na_all = len(waiting_ids("", loaded)) if u_.get("role") == "admin" else None
    try:
        sc_ = counts_for(sel, metas, status, _inc(request), waiting=w_ if batch else None)
    except HTTPException:  # the contacts list can't be read. A CSV or vCard isn't compared with it: the count is enough
        if kind not in ("csv", "vcf"):
            raise
        sc_ = {"count": len(sel)}
    return {
        "blocked": bool(probs),
        "needs_admin": len(w_),
        "needs_admin_all": na_all,
        "why": why_line(sc_, len(sel)),
    } | sc_


def summary_counts(sel, metas, status, include_changed=False, waiting=None):
    """v0.4.2 #4: the one count source for the Export page line, the sheet, the README and the CSV Check column."""
    out = {
        "count": len(sel),
        "new": 0,
        "updated": 0,
        "to_check": 0,
        "left_out": 0,
        "need_decision": 0,
        "check_ids": [],
        "changed_ids": [],
    }
    if sel:
        res = build_export(
            "xlsx", sel, metas, status, "summary", "", preview=True, include_changed=include_changed, waiting=waiting
        )
        sm = res[4] if len(res) > 4 else {}
        view = sm.get("_view") or {}
        # v0.4.1 #4 (mctrade-admin H1): the view's decisions have STRING keys ('647'); the left-out ids are numbers
        dz = {str(k): v for k, v in (sm.get("decisions") or view.get("decisions") or {}).items()}
        left = view.get("left") or []
        rv = {x[0] for x in left if dz.get(str(x[0])) == "review"}
        chk = set(sm.get("check_ids") or [])
        out["ready"] = sm.get("ready")
        rd = sm.get("ready") or {}
        held = sm.get("held_files") or {}
        changed = sm.get("changed_ids") or []
        inf = set(sm.get("in_file_ids") or [])
        # v0.4.9 #1: 'to check' = rows IN the file to check (the Ready line's number); cards to decide are counted apart
        out |= {
            "new": len(view.get("rows") or []),
            "updated": len(view.get("updates") or []),
            "to_check": rd.get("to_check", 0),
            "left_out": len(left) - len(rv),
            "need_decision": rd.get("outside", 0),
            "check_ids": sorted(i for i in set(sm.get("to_check_ids") or []) if i in inf),
            "decide_ids": sorted(rv),
            "changed_ids": changed,
            "repeat_ids": sm.get("repeat_ids") or [],
            "held_files": held,
            "rows": rd.get("rows", 0),
            "changed_file": next((x for x in (held.get(str(i)) for i in changed[:5]) if x), ""),
        }
    return out


_RC = {}
_RCL = threading.Lock()


def counts_for(sel, metas, status, include_changed=False, waiting=None):
    """v0.4.9 #1: THE count source (batch list, Export page, Save dialog, README, SUMMARY, dry run): summary_counts,
    cached per exact card set + template + contacts + export settings + earlier import files + cards waiting for an admin."""
    v = export_versions(sel, metas)
    sig = _IDX_CACHE["sig"] or tuple(
        U.db().execute("SELECT COUNT(*), MAX(id) FROM exports WHERE kind='xlsx'").fetchone()
    )
    # card metadata (kept apart, needs admin, re-export ...) and the newest history row (cross-batch confirms) are part of the key
    mh = hashlib.sha256(
        json.dumps(
            [metas.get(c["id"]) for c in sorted(sel, key=lambda c: c["id"])], default=str, sort_keys=True
        ).encode()
    ).hexdigest()[:12]
    hmax = U.db().execute("SELECT MAX(id) FROM card_history").fetchone()[0]
    k = (
        status,
        v["cards"],
        v["template"],
        v["contacts"],
        v["settings"],
        tuple(sig),
        tuple(waiting or []),
        include_changed if isinstance(include_changed, bool) else tuple(sorted(include_changed)),
        len(sel),
        mh,
        hmax,
    )
    with _RCL:
        if k in _RC:
            return _RC[k]
    out = summary_counts(sel, metas, status, include_changed, waiting=waiting)
    with _RCL:
        if len(_RC) > 300:
            _RC.clear()
        _RC[k] = out
    return out


def why_line(sc, count):
    """v0.4.9 #1 / data-manager: one short line saying why nothing (or less) goes into the import file, and what to do."""
    r = (sc or {}).get("ready") or {}
    if not count:
        return "Nothing to export yet. Approve some cards first."
    p = notin_parts(r)
    if r.get("rows"):
        return ("Not in the file: " + ", ".join(p) + ". See the Left-out list in the Save dialog.") if p else ""
    held = (r.get("changed") or 0) + (r.get("repeat") or 0)
    if held and held == count:
        return f"{plural(held, 'card')} already exported. Nothing new to import."
    if not p:
        return "Nothing new to import."
    todo = notin_parts({**r, "business": 0})  # a business-only card is done as it is
    return "Nothing new to import: " + ", ".join(p) + "." + (" Open those cards to fix or decide them." if todo else "")


def _inc(request):
    """v0.4.7 #2: an admin may put cards exported before back in the import file as new (the dialog's option): all of them
    (include_changed=1, -> True) or only the ones ticked (include_ids=3,4, -> a set), so sending one again doesn't send the rest."""
    if (request.state.user or {}).get("role") != "admin":
        return False
    if request.query_params.get("include_changed") == "1":
        return True
    ids = str(request.query_params.get("include_ids") or "").split(",")
    return frozenset(int(x) for x in ids if re.fullmatch(r"[0-9]{1,10}", x)) or False


MT = {
    "csv": "text/csv",
    "vcf": "text/vcard",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@U.router.get("/api/export/{kind}")
@U.router.post("/api/export/{kind}")
def do_export(kind: str, request: Request, status: str = "approved_new", batch: str = "", preview: bool = False):
    """preview=1: build and return the file(s) but change nothing (no 'exported' marks, no history, no stored copy).
    A real export is a POST (2026-12): it marks the cards as sent, so opening a link must not start one."""
    if kind == "dryrun":
        return U.export_dryrun(request, status, batch)  # same URL family; defined at the end of this module
    if kind not in MT:
        raise HTTPException(404)
    if not preview and request.method == "GET":  # also a page that was open while the scanner was updated
        return JSONResponse(
            {"error": "Nothing was exported: reload the page, then export again.", "need": "reload"},
            405,
            headers={"Allow": "POST"},
        )
    from . import demo

    if demo.enabled():
        preview = True  # public demo: every export (incl. the MC Trade Excel) is a dry-run preview
    if _filter_refused(status, request.state.user):
        return JSONResponse(
            {"error": "Only an admin can export pending, rejected or all cards. Reviewers export approved cards."}, 403
        )
    if _batch_refused(batch, request.state.user):
        return JSONResponse({"error": BATCH_MSG, "admin_only": True}, 403)
    # skeptic R6-1: no all-batches contact dump for reviewers
    if preview and not batch and request.state.user.get("role") != "admin":
        return JSONResponse(
            {"error": "Choose one batch under “Batch” to preview. Only admins can preview all batches."}, 403
        )
    sel, metas, probs = _export_set(status, batch)
    if probs and not preview:  # a preview changes nothing, so look-alikes don't block it
        msg = (
            "Some cards in this batch look like the same person. Resolve them in the review screen before exporting."
            if batch
            else "With “All batches”, look-alikes from anyone's batch block the export. Choose your batch under “Batch”, "
            "or ask an admin to resolve the cards listed."
        )
        return JSONResponse({"error": msg, "duplicates": probs}, 409)
    if not sel:
        return JSONResponse({"error": "No cards to export."}, 404)
    user = request.state.user
    if not preview:
        seen_ = {k: request.query_params.get("seen_" + k) for k in _DRIFT_WORDS}
        # round 17 (manager r16 L-1): refused rows name the cards
        _cl = ": cards " + ", ".join(f"#{c['id']}" for c in sel[:500])
        # round 17 (manager r16 M-1, skeptic L1): the sign-off versions are REQUIRED for a real export
        if not all(seen_.values()):
            miss = [k for k, v in seen_.items() if not v]
            auth.alog(
                user["username"],
                _refused_prefix(kind, batch)
                + "sent without the sign-off versions ("
                + ", ".join("seen_" + k for k in miss)
                + "); nothing was exported"
                + _cl,
            )
            return JSONResponse(
                {
                    "error": "Nothing was exported: the sign-off check is missing. Export from the Export page.",
                    "need": "version_required",
                    "missing": ["seen_" + k for k in miss],
                },
                428,
            )  # round 21 (skeptic r20 L1): no versions in a 428
        now_ = export_versions(sel)
        drift = [k for k, v in seen_.items() if v and v != now_[k]]
        if drift:
            auth.alog(
                user["username"],
                _refused_prefix(kind, batch)
                + "changed since the sign-off was shown: "
                + ", ".join(_DRIFT_WORDS[k] for k in drift)
                + "; nothing was exported"
                + _cl,
            )
            return JSONResponse(
                {
                    "error": "Since you opened the export sign-off, "
                    + " and ".join(_DRIFT_WORDS[k] for k in drift)
                    + " changed. Nothing was exported: check the sign-off again, then export.",
                    "need": "stale_review",
                    "changed": drift,
                    "now": now_,
                },
                409,
            )
        xkey = "batch:" + (batch or "__all__")
        busy_ = _export_claim(xkey, {c["id"] for c in sel}, user["username"])
        if busy_:
            since = time.strftime("%H:%M:%S", time.localtime(busy_["since"]))
            auth.alog(
                user["username"],
                _refused_prefix(kind, batch)
                + f"another export of these cards was running (started by {busy_['by']} at {since}); nothing was exported"
                + _cl,
            )
            return JSONResponse(
                {
                    "error": f"Another export of these cards is running right now (started by {busy_['by']} at {since}). Nothing was exported: wait for it to finish, then check the export history before exporting again.",
                    "need": "export_busy",
                },
                409,
            )
        try:
            return _do_export_real(kind, request, status, batch, sel, metas, user, seen_)
        finally:
            _export_release(xkey)
    # only a preview gets here: a real export returned above
    blabel = next(((metas.get(c["id"]) or {}).get("batch_label") or "" for c in sel), "") if batch else ""
    res = build_export(
        kind,
        sel,
        metas,
        status,
        f"{user['display']} ({user['initials']})",
        blabel,
        preview=preview,
        include_changed=_inc(request),
        waiting=waiting_ids(batch) if batch else None,
        vis=U.visible_ids(user),
        viewer=user,
    )
    body, mt, fn = res[:3]
    extras = res[3] if len(res) > 3 else {}
    view, summ_h = None, {}
    if len(res) > 4:
        view = res[4].pop("_view", None)
        res[4].pop("people", None)
        summ_h = {"X-Summary": json.dumps(res[4])}
    if view is not None and request.query_params.get("view") == "1":  # on-screen preview (no file)
        auth.alog(
            user["username"],
            f"viewed the PREVIEW of the MC Trade files on screen ({len(sel)} {U._s(len(sel), 'card')}"
            + (f", batch {blabel or batch}" if batch else ", all batches")
            + "): "
            + ", ".join(f"#{c['id']}" for c in sel[:500]),
        )
        return view | res[4] | {"versions": export_versions(sel)}
    fn = preview_name(fn)
    if request.query_params.get("companion") and request.query_params["companion"] not in extras:  # mctrade-r5 F1
        return JSONResponse(
            {"error": "There is no such file in this export (for example no update rows, so no UPDATES file)."}, 404
        )
    nm_ = request.query_params.get("companion") or "main file"
    auth.alog(
        user["username"],
        f"downloaded the PREVIEW {kind} ({nm_}) of {len(sel)} {U._s(len(sel), 'card')}, {FILTERS.get(status, status)}"
        + (f", batch {blabel or batch}" if batch else ", all batches")
        + ": "
        + ", ".join(f"#{c['id']}" for c in sel[:500])
        + ("…" if len(sel) > 500 else ""),
    )
    hdrs = {
        "Content-Disposition": f'attachment; filename="{fn}"',
        "X-Card-Count": str(len(sel)),
        "X-Preview": "1",
        "X-Companions": ",".join(extras),
    } | summ_h
    if request.query_params.get("companion"):
        nm = request.query_params["companion"]
        mt2, suf = COMPANION[nm]
        return Response(
            extras[nm],
            media_type=mt2,
            headers=hdrs | {"Content-Disposition": f'attachment; filename="{comp_name(fn, suf)}"'},
        )
    return Response(body, media_type=mt, headers=hdrs)


_DRIFT_WORDS = {
    "template": "the MC Trade template",
    "contacts": "the MC Trade contacts file",
    "cards": "the cards (edited, approved or rejected)",
    "settings": "the export settings (Admin → Settings)",
}


def _refused_prefix(kind, batch):
    """Start of the audit row for an export that was refused: 'refused export (xlsx, batch b1): '."""
    return f"refused export ({kind}, " + (f"batch {batch}" if batch else "all batches") + "): "


def _stale_export(kind, batch, user, sel, changed, now_, when):
    auth.alog(
        user["username"],
        _refused_prefix(kind, batch)
        + f"changed {when}: "
        + ", ".join(_DRIFT_WORDS[k] for k in changed)
        + "; nothing was exported: cards "
        + ", ".join(f"#{c['id']}" for c in sel[:500]),
    )
    return JSONResponse(
        {
            "error": f"{' and '.join(_DRIFT_WORDS[k] for k in changed).capitalize()} changed {when}. Nothing was exported: check the sign-off again, then export.",
            "need": "stale_review",
            "changed": changed,
            "now": now_,
        },
        409,
    )


def _do_export_real(kind, request, status, batch, sel, metas, user, seen=None):
    # re-read the set INSIDE the claim: cards exported by a run that just finished are not exported again by accident
    sel, metas, probs = _export_set(status, batch)
    if probs:
        return JSONResponse(
            {
                "error": "Some cards in this batch look like the same person. Resolve them in the review screen before exporting.",
                "duplicates": probs,
            },
            409,
        )
    if not sel:
        return JSONResponse(
            {"error": "No cards to export (they may have just been exported by someone else: see the export history)."},
            404,
        )
    # audit 2026-10 P0-2 / F01: the re-read set must still be exactly what the sign-off showed (a card approved in between
    # would otherwise be exported without anyone having looked at it on the sign-off)
    built_v = export_versions(sel)
    if seen:
        drift = [k for k, v in seen.items() if v and v != built_v[k]]
        if drift:
            return _stale_export(kind, batch, user, sel, drift, built_v, "since the sign-off was shown")
    blabel = next(((metas.get(c["id"]) or {}).get("batch_label") or "" for c in sel), "") if batch else ""
    res = build_export(
        kind,
        sel,
        metas,
        status,
        f"{user['display']} ({user['initials']})",
        blabel,
        include_changed=_inc(request),
        waiting=waiting_ids(batch) if batch else None,
        vis=U.visible_ids(user),
        viewer=user,
    )
    body, mt, fn = res[:3]
    extras = res[3] if len(res) > 3 else {}
    people_, infile = [], {c["id"] for c in sel}
    if len(res) > 4:
        res[4].pop("_view", None)
        people_ = res[4].pop("people", [])  # stored with the export, not sent back in a header
        infile = set(res[4]["in_file_ids"])
    if kind == "xlsx" and len(res) > 4 and not res[4]["ready"]["rows"]:
        # v0.4.8 #1: nothing new to import: no IMPORT-ME file, no export row, nothing marked exported
        auth.alog(
            user["username"],
            f"export ({kind}, "
            + (f"batch {blabel or batch}" if batch else "all batches")
            + "): nothing new to import, no file made: "
            + res[4]["ready"]["text"],
        )
        return JSONResponse(
            {
                "nothing": True,
                "message": "Nothing new to import.",
                "ready": res[4]["ready"],
                "changed_ids": res[4]["changed_ids"],
                "repeat_ids": res[4]["repeat_ids"],
            }
        )
    msel = [c for c in sel if c["id"] in infile]
    summ_h = {"X-Summary": json.dumps(res[4])} if len(res) > 4 else {}
    stored = uuid.uuid4().hex + "_" + fn
    with open(os.path.join(U.EXP, stored), "wb") as fh:
        fh.write(body)
    for nm, data in extras.items():
        with open(os.path.join(U.EXP, stored + "." + nm), "wb") as fh:
            fh.write(data)
    now = time.time()
    # audit 2026-10 P0-2: mark the cards only if nothing changed while the file was being built (an edit made meanwhile
    # is not in the file; marking it exported would hide it from the next export). Checked and written under WRITE_LOCK,
    # in one transaction, so no save can slip in between; the export id comes from this insert (F02), not MAX(id).
    with U.WRITE_LOCK:
        cur = [store.get(c["id"]) for c in sel]
        now_v = export_versions([x for x in cur if x]) if all(cur) else None
        if now_v != built_v:
            for p_ in [stored] + [stored + "." + nm for nm in extras]:
                try:
                    os.remove(os.path.join(U.EXP, p_))
                except OSError:
                    pass
            return _stale_export(
                kind,
                batch,
                user,
                sel,
                [k for k in built_v if not now_v or now_v[k] != built_v[k]],
                now_v,
                "while the file was being built",
            )
        curm = U.all_metas()
        tv = U.template_version()
        with U.db() as c:
            # v0.4.12 (review F1): card_ids = the cards IN the import file; listed_ids = every card the export's files mention
            # (the extra-columns CSV, READ-ME and SUMMARY also list the left-out ones), so delete-on-request finds every copy
            eid = c.execute(
                "INSERT INTO exports(ts,username,initials,kind,filter,count,filename,card_ids,stored,batch_label,people,listed_ids) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    now,
                    user["username"],
                    user["initials"],
                    kind,
                    status,
                    len(msel),
                    fn,
                    json.dumps([x["id"] for x in msel]),
                    stored,
                    blabel if batch else "",
                    json.dumps(people_) if kind == "xlsx" and len(res) > 4 else None,
                    json.dumps(sorted({x["id"] for x in sel} | {x["id"] for x in msel})),
                ),
            ).lastrowid
            for x in msel:  # v0.4.8 #1: only the cards really in the file are marked exported
                m = curm.get(x["id"]) or {}
                c.execute("INSERT INTO card_meta(card_id) VALUES(?) ON CONFLICT(card_id) DO NOTHING", (x["id"],))
                if not m.get("exported"):
                    c.execute("UPDATE card_meta SET exported=? WHERE card_id=?", (now, x["id"]))
                # v0.4.9 #2: only an MC Trade import file is 'sent to MC Trade'. A contacts list (CSV/vCard) never clears
                # 'Edited after export' and is logged as its own kind of export.
                if kind == "xlsx" and m.get("reexport"):
                    c.execute("UPDATE card_meta SET reexport=NULL WHERE card_id=?", (x["id"],))
                c.execute(
                    "INSERT INTO card_history(card_id,ts,reviewer,action,from_status,to_status,detail) VALUES(?,?,?,?,?,?,?)",
                    (
                        x["id"],
                        now,
                        user["initials"],
                        "exported" if kind == "xlsx" else "exported_list",
                        None,
                        None,
                        json.dumps(
                            {"file": fn, "template_version": tv} if kind == "xlsx" else {"file": fn, "kind": kind}
                        ),
                    ),
                )
    return Response(
        body,
        media_type=mt,
        headers={
            "Content-Disposition": f'attachment; filename="{fn}"',
            "X-Card-Count": str(len(msel)),
            "X-Export-Id": str(eid),
            "X-Companions": ",".join(extras),
        }
        | summ_h,
    )


COMPANION = {
    "extra.csv": ("text/csv", "-extra-columns.csv"),
    "readme.txt": ("text/plain", "-READ-ME.txt"),
    "updates.xlsx": (MT["xlsx"], "-UPDATES.xlsx"),
    "summary.xlsx": (MT["xlsx"], "-SUMMARY.xlsx"),
}


@U.router.get("/api/exports/{eid}/companion/{name}")
def export_companion(eid: int, name: str, request: Request):
    """Companion files of an MC Trade import file: the non-template columns + rows left out, and the READ ME notes."""
    if name not in COMPANION:
        raise HTTPException(404)
    # fuzz 2026-10: a huge id was a 500
    r = U.db().execute("SELECT * FROM exports WHERE id=?", (eid,)).fetchone() if 0 < eid < 2**63 else None
    u = request.state.user
    if r and u["role"] != "admin" and r["username"] != u["username"]:
        return JSONResponse({"error": "Only the person who made this export (or an admin) can download it."}, 403)
    p = os.path.join(U.EXP, (r["stored"] or "") + "." + name) if r and r["stored"] else ""
    if not p or not os.path.isfile(p):
        return JSONResponse({"error": "No such file (it may have been removed by the retention policy)."}, 404)
    mt, suf = COMPANION[name]
    ids_ = json.loads(r["card_ids"] or "[]")
    auth.alog(
        u["username"],
        f"downloaded the {suf.strip('-')} companion of export #{eid} ({r['filename']}; cards "
        + ", ".join(f"#{i}" for i in ids_[:500])
        + ("…" if len(ids_) > 500 else "")
        + ")",
    )
    return FileResponse(p, media_type=mt, filename=comp_name(r["filename"], suf))


@U.router.get("/api/exports")
def export_history(request: Request):
    out = []
    u = request.state.user
    for r in U.db().execute("SELECT * FROM exports ORDER BY id DESC LIMIT 200"):
        d = dict(r)
        d["available"] = bool(d["stored"]) and os.path.isfile(os.path.join(U.EXP, d["stored"]))
        d["filter_text"] = FILTERS.get(d["filter"], d["filter"])
        d["own"] = d["username"] == u["username"]
        d["mine"] = u["role"] == "admin" or d["own"]
        if not d["mine"]:
            continue  # v0.4.3 #8 (mctrade-admin): a reviewer sees only their own export history
        d["companions"] = [
            n for n in COMPANION if d["available"] and os.path.isfile(os.path.join(U.EXP, d["stored"] + "." + n))
        ]
        d["card_ids"] = json.loads(d["card_ids"] or "[]")
        d.pop("stored")
        out.append(d)
    return out


@U.router.get("/api/exports/{eid}/download")
def export_again(eid: int, request: Request):
    # fuzz 2026-10: a huge id was a 500
    r = U.db().execute("SELECT * FROM exports WHERE id=?", (eid,)).fetchone() if 0 < eid < 2**63 else None
    if not r or not r["stored"] or not os.path.isfile(os.path.join(U.EXP, r["stored"])):
        return JSONResponse({"error": "That file is no longer stored. Export again."}, 404)
    u = request.state.user
    if u["role"] != "admin" and r["username"] != u["username"]:
        return JSONResponse({"error": "Only the person who made this export (or an admin) can download it again."}, 403)
    ids = json.loads(r["card_ids"] or "[]")
    auth.alog(
        request.state.user["username"],
        f"re-downloaded export #{eid} ({r['filename']}; {len(ids)} {U._s(len(ids), 'card')}: "
        + ", ".join(f"#{i}" for i in ids[:500])
        + (" …" if len(ids) > 500 else "")
        + ")",
    )
    for i in ids:
        U.log(i, request.state.user["initials"], "redownloaded", detail={"export_id": eid, "file": r["filename"]})
    return FileResponse(os.path.join(U.EXP, r["stored"]), media_type=MT.get(r["kind"]), filename=r["filename"])
