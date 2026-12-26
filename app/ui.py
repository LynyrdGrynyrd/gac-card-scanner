"""Data-team web UI (/ui) + JSON API. Only ADDS routes (and takes over the legacy page URLs, which now redirect to /ui
so every path goes through the same checks). /api/scan contract untouched.
UI state (batches, hashes, archive, audit history, duplicate decisions, undo snapshots, exports, field sources)
lives in extra tables in the same SQLite DB so store.py stays unchanged."""

import asyncio, collections, copy, heapq, io, os, re, json, sqlite3, time, uuid, hashlib, datetime, threading
from concurrent.futures import ThreadPoolExecutor
from fastapi import APIRouter, Body, HTTPException, UploadFile, File, Form, Request
from fastapi.responses import Response, JSONResponse
from . import store, mctrade_sync, auth, crm_source, demo, reader, textclean
from .mctrade_sync import business_only


def _scope_guard(request: Request):
    """v0.4.6 #1 (reviewer privacy): ONE server rule for every card and photo URL. A reviewer reaches only cards in their own
    batches (and their own cards with no batch); anything else is 404, the same answer as a card that does not exist."""
    u = getattr(request.state, "user", None)
    if not scoped(u):
        return
    p_ = request.scope["path"]
    m_ = re.match(r"^/api/cards/(\d{1,10})(?:/|$)", p_)
    if m_ and store.get(int(m_.group(1))) and not can_see(u, int(m_.group(1))):
        raise HTTPException(404, "Card not found")
    if p_.startswith("/img/"):
        nm_ = os.path.basename(p_[5:])
        r_ = (
            db()
            .execute(
                "SELECT id FROM cards WHERE image=? UNION SELECT card_id FROM card_meta WHERE back_image=?", (nm_, nm_)
            )
            .fetchall()
        )
        if not any(can_see(u, x[0]) for x in r_):
            raise HTTPException(404, "No such photo")


from fastapi import Depends as _Depends

from .jsonio import CleanText as _CleanText

router = APIRouter(dependencies=[_Depends(_scope_guard)], route_class=_CleanText)


def is_admin(u):
    return (u or {}).get("role") == "admin"


def scoped(u):
    """v0.4.6 #1: True when the own-batches rule applies (a signed-in reviewer; admins see all; the public demo is exempt,
    like exports)."""
    return bool(u) and not is_admin(u) and not demo.enabled()


def _ob(n):
    return "in another batch" if n == 1 else "in other batches"  # v0.4.7 #9: '47 more in other batches'


def _first_scans():
    """{batch: initials that scanned its first card}. One grouped query (SQLite takes the other columns from the row with
    the MIN): asking 'the first scan of THIS batch' once per row made the batch list slower with the square of the cards."""
    return {
        r[0]: r[1]
        for r in db().execute("""SELECT m.batch, h.reviewer, MIN(h.id) FROM card_meta m
          JOIN card_history h ON h.card_id=m.card_id AND h.action='scanned' WHERE m.batch IS NOT NULL GROUP BY m.batch""")
    }


def own_batches(u):
    """v0.4.6 #1: the batches a person owns, by the same rule as the export check (exporting._batch_refused): the batch_owners
    row (user id); for a batch nobody claimed, the user whose initials scanned its first card."""
    owners = {r[0]: r[1] for r in db().execute("SELECT batch, user_id FROM batch_owners")}
    first = _first_scans()
    by_ini = {}
    for r_ in auth.db().execute("SELECT id, initials FROM users"):
        by_ini.setdefault(str(r_[1] or "").upper(), []).append(r_[0])
    uid, ini = u.get("id"), u.get("initials") or ""
    out = set()
    for b_ in set(owners) | set(first):
        if b_ in owners:
            ok = owners[b_] == uid
        else:
            rv_ = first.get(b_) or ""
            ids_ = by_ini.get(rv_.upper(), [])
            if rv_ and len(ids_) == 1:
                ok = ids_[0] == uid
            else:
                ok = bool(rv_) and rv_ == ini
        if ok:
            out.add(b_)
    return out


def _no_batch_mine(u):
    return {
        r[0]
        for r in db().execute(
            """SELECT c.id FROM cards c LEFT JOIN card_meta m ON m.card_id=c.id WHERE m.batch IS NULL AND c.created>=?
          AND (SELECT h.reviewer FROM card_history h WHERE h.card_id=c.id AND h.action='scanned' ORDER BY h.id LIMIT 1)=?""",
            # 2026-12: scanned before this account was made = by somebody else who had the same initials
            (u.get("created") or 0, u.get("initials") or ""),
        )
    }


def visible_ids(u):
    """v0.4.6 #1: None = sees everything (admin). Else the set of card ids this person may list, open, see a photo of, or change."""
    if not scoped(u):
        return None
    own = own_batches(u)
    ids = {r[0] for r in db().execute("SELECT card_id, batch FROM card_meta WHERE batch IS NOT NULL") if r[1] in own}
    return ids | _no_batch_mine(u)


def can_see(u, cid):
    if not scoped(u):
        return True
    b_ = (meta(cid) or {}).get("batch")
    if b_:
        return b_ in own_batches(u)
    return cid in _no_batch_mine(u)


def panel_vis(c, vis, metas=None, memo=None):
    """v0.4.7 #1: of the cards a reviewer may open (vis), the ones a card's panels may name: the same batch only.
    A card with no batch names none (count only). memo: a dict kept for one request (same vis, same metas), so a list
    works this out once per batch and not once per card."""
    if vis is None:
        return None
    m_ = (metas or {}).get(c["id"]) or meta(c["id"]) or {}
    bx = m_.get("batch")
    if not bx:
        return {c["id"]}
    memo = {} if memo is None else memo
    if ("panel", bx) not in memo:
        if metas:
            same = {i for i in vis if ((metas.get(i) or {}).get("batch")) == bx}
        else:
            same = {r[0] for r in db().execute("SELECT card_id FROM card_meta WHERE batch=?", (bx,))} & set(vis)
        memo["panel", bx] = same
    return memo["panel", bx] | {c["id"]}


_TEXT_HAS_VALUES = {
    "needs_admin",
    "edited",
    "scanned",
    "exported",
    "redownloaded",
    "hard_check_override",
    "decision",
    "back_to_pending",
    "ai_checked",
    "ai_suggestion",
    "confirmed",
}  # their '#12' is a value (an address), not a card
_IDRUN = re.compile(r"#\d+(?:(?:, and |, | and )#\d+)*")


def _scrub_ids_text(t, vis):
    """v0.4.7 #1 (MC Trade N1): a run of card numbers in a History line keeps only those the reviewer may open; the rest
    becomes 'N other card(s)'."""

    def one(m_):
        ids = [int(x) for x in re.findall(r"#(\d+)", m_.group(0))]
        keep = [f"#{i}" for i in ids if i in vis]
        n_ = len(ids) - len(keep)
        if not n_:
            return m_.group(0)
        oc = f"{n_} other card" + ("s" if n_ != 1 else "")
        return ", ".join(keep) + " and " + oc if keep else oc

    return _IDRUN.sub(one, t or "")


def scope_dupes(d, vis):
    """v0.4.6 #1: look-alikes a reviewer may not see become a count ('Looks like 1 card in another batch'): no ids, no names."""
    if vis is None:
        return d
    d = dict(d)
    hid = [x for x in d.get("queue") or [] if x["card_id"] not in vis]
    d["queue"] = [x for x in d.get("queue") or [] if x["card_id"] in vis]
    d["open"] = [x for x in d.get("open") or [] if x["card_id"] in vis]
    d["lookalikes_elsewhere"] = [i for i in d.get("lookalikes_elsewhere") or [] if i in vis]
    d["unresolved_queue"] = any(x["blocking"] for x in d["open"])
    d["_hidden"] = hid
    d["hidden_n"] = len(hid)
    d["hidden_open"] = sum(1 for x in hid if not x.get("kept_apart"))
    # 'Same person: reject this copy' is offered only while another copy is still there to keep
    d["hidden_live"] = sum(1 for x in hid if not x.get("kept_apart") and x.get("other_status") != "rejected")
    return d


def scrub_history(hist, vis):
    """v0.4.6 #1: History lines name no card a reviewer can't open (a count instead)."""
    if vis is None:
        return hist
    for h in hist or []:
        dt = h.get("detail")
        if isinstance(dt, dict):
            for k_ in ("cards", "kept", "others"):
                if isinstance(dt.get(k_), list):
                    keep = [i for i in dt[k_] if isinstance(i, int) and i in vis]
                    n_ = len(dt[k_]) - len(keep)
                    dt[k_] = keep
                    if n_:
                        dt[k_ + "_hidden"] = n_
            if isinstance(dt.get("note"), str):
                dt["note"] = re.sub(
                    r"#\d+", lambda m_: m_.group(0) if int(m_.group(0)[1:]) in vis else "a card", dt["note"]
                )
            if isinstance(dt.get("card"), int) and dt["card"] not in vis:
                dt["card"] = None
                h["text"] = h.get("text") or (h.get("action") or "").replace("_", " ")
            # v0.4.8 #4 (skeptic N4): every other card number in the detail data too ("details merged from #35", undo "Merge card #266 into #1")
            for k_, v_ in list(dt.items()):
                if k_ in ("cards", "kept", "others", "note", "card") or k_.endswith("_hidden"):
                    continue
                if (
                    isinstance(v_, int)
                    and not isinstance(v_, bool)
                    and any(w in k_ for w in ("card", "target", "into", "merge", "other", "src", "dst"))
                    and v_ not in vis
                ):
                    dt[k_] = None
                elif (
                    isinstance(v_, list)
                    and v_
                    and all(isinstance(i, int) and not isinstance(i, bool) for i in v_)
                    and any(w in k_ for w in ("card", "ids", "other", "merge"))
                ):
                    keep = [i for i in v_ if i in vis]
                    dt[k_] = keep
                    if len(keep) < len(v_):
                        dt[k_ + "_hidden"] = len(v_) - len(keep)
                elif isinstance(v_, str) and h.get("action") not in _TEXT_HAS_VALUES:
                    dt[k_] = re.sub(
                        r"#(\d+)", lambda m_: m_.group(0) if int(m_.group(1)) in vis else "another card", v_
                    )
        if h.get("action") not in _TEXT_HAS_VALUES:
            h["text"] = _scrub_ids_text(h.get("text"), vis)  # v0.4.7 #1: the ready-made text too (it listed 22 ids)
    return hist


# ---- round 13 (skeptic r11 R11-1/2/3): ONE strict card-id rule for every endpoint -----------------------------------
# Accepted: a JSON int (not a bool) or a string of digits only, 1 .. 2**31. Everything else (true, 266.0, null, "abc",
# " 266", "1e3", 2**70) is refused with 422, never coerced and never a 500.
from typing import Annotated
from pydantic import BeforeValidator

MAX_CARD_ID = 2**31


class BadId(Exception):
    def __init__(self, what, value):
        self.what, self.value = what, value


def strict_id(x, what="card id"):
    if type(x) is int:
        n = x
    elif type(x) is str and x.isascii() and x.isdigit() and len(x) <= 10:
        n = int(x)
    else:
        raise BadId(what, x)
    if not 1 <= n <= MAX_CARD_ID:
        raise BadId(what, x)
    return n


def _path_id(x):
    try:
        return strict_id(x)
    except BadId:
        raise ValueError("must be a whole card number from 1 to 2147483648")


CardId = Annotated[int, BeforeValidator(_path_id)]  # used for every {cid} path parameter


def bad_id_response(e):
    got = "bytes" if isinstance(e.value, bytes) else json.dumps(e.value)[:40]
    return JSONResponse(
        {"error": f"{e.what} must be a whole card number (1 to {MAX_CARD_ID}); got {got}.", "need": "bad_id"}, 422
    )


STATIC = os.path.join(os.path.dirname(__file__), "static")
from . import paths

DATA = paths.DATA
UP = os.path.join(DATA, "uploads")
EXP = os.path.join(DATA, "exports")

# accepted-but-not-yet-read uploads; survives a crash/restart and is re-queued at start
INBOX = os.path.join(DATA, "inbox")
# small result records so an open browser can still look a job up after a restart (24 h)
DONE = os.path.join(DATA, "jobs_done")
for _d in (UP, EXP, INBOX, DONE):
    os.makedirs(_d, exist_ok=True)

# ---------------------------------------------------------------- extra tables
# v0.4.9 #6: ONE wording for a card edited after it went to MC Trade (History, save warning, dialog, README)
EDITED_AFTER = "Edited after export, so it is not in the next file unless an admin includes it."
META_COLS = [
    "card_id",
    "batch",
    "batch_label",
    "filename",
    "sha256",
    "archived",
    "dup_resolution",
    "crm_action",
    "exported",
    "field_sources",
    "image_deleted",
    "ai_status",
    "ai_detail",
    "override",
    "reexport",
    "back_image",
    "kept_apart",
    "ai_rejected",
    "needs_admin",
    "job_id",
    "crm_seen",
]


def _add_column(c, table, col, typ):
    if col in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}:
        return
    try:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    except Exception as e:  # another thread added it first
        if "duplicate column" not in str(e):
            raise


def _init_ui(c):
    c.execute("""CREATE TABLE IF NOT EXISTS card_meta(card_id INTEGER PRIMARY KEY, batch TEXT, batch_label TEXT,
      filename TEXT, sha256 TEXT, archived INTEGER DEFAULT 0, dup_resolution TEXT, crm_action TEXT, exported REAL)""")
    for col, typ in (
        ("field_sources", "TEXT"),
        ("image_deleted", "REAL"),
        ("ai_status", "TEXT"),
        ("ai_detail", "TEXT"),
        ("override", "TEXT"),
        ("reexport", "REAL"),
        ("back_image", "TEXT"),
        ("kept_apart", "TEXT"),
        ("ai_rejected", "TEXT"),
        ("needs_admin", "TEXT"),
        ("job_id", "TEXT"),  # the upload this card came from, see _job_card
        ("crm_seen", "TEXT"),  # store._step_3
    ):
        _add_column(c, "card_meta", col, typ)
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_meta_job ON card_meta(job_id)")  # one upload = at most one card
    c.execute("""CREATE TABLE IF NOT EXISTS card_history(id INTEGER PRIMARY KEY, card_id INTEGER, ts REAL, reviewer TEXT,
      action TEXT, from_status TEXT, to_status TEXT, detail TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS actions(id INTEGER PRIMARY KEY, ts REAL, user_id INTEGER, username TEXT, label TEXT,
      snapshot TEXT, undone REAL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS exports(id INTEGER PRIMARY KEY, ts REAL, username TEXT, initials TEXT, kind TEXT,
      filter TEXT, count INTEGER, filename TEXT, card_ids TEXT, stored TEXT)""")
    _add_column(c, "exports", "batch_label", "TEXT")
    _add_column(c, "exports", "people", "TEXT")  # v0.4.8 #2: who is in each MC Trade import file
    _add_column(c, "exports", "listed_ids", "TEXT")  # v0.4.12: every card the export's files list
    _add_column(c, "actions", "refused", "REAL")  # v0.4.4 #10: an action Undo can no longer take back
    c.execute(
        "CREATE TABLE IF NOT EXISTS drafts(user_id INTEGER, card_id INTEGER, vals TEXT, version TEXT, ts REAL, PRIMARY KEY(user_id, card_id))"
    )  # v0.4.4 #10
    # 2026-12: files of cards deleted on request that are still on the disk (privacy._remove_listed): folder/name
    c.execute("CREATE TABLE IF NOT EXISTS files_to_delete(path TEXT PRIMARY KEY, ts REAL)")
    # v0.4.3 #8: owner by user id
    c.execute("CREATE TABLE IF NOT EXISTS batch_owners(batch TEXT PRIMARY KEY, user_id INTEGER, ts REAL)")
    for name, ix in (
        ("ix_hist_card", "card_history(card_id, id)"),
        ("ix_hist_action", "card_history(action, reviewer)"),
        ("ix_meta_batch", "card_meta(batch)"),
        ("ix_meta_sha", "card_meta(sha256)"),
        ("ix_actions_user", "actions(user_id, undone)"),
        ("ix_exports_file", "exports(filename)"),
    ):
        c.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {ix}")


def _migrate_batch_owners(c):
    """v0.4.5 #9: older batches (before v0.4.3) get a user-id owner once: the one user whose initials scanned the batch's
    first card. 2026-12: a batch with no such single user is written down as nobody's (user_id 0, admins only). It used to be
    looked at again at every start, and went to whoever had those initials by then."""
    try:
        rows = c.execute("""SELECT m.batch, h.reviewer, h.ts, MIN(h.id) FROM card_meta m
                              JOIN card_history h ON h.card_id=m.card_id AND h.action='scanned'
                            WHERE m.batch IS NOT NULL AND m.batch NOT IN (SELECT batch FROM batch_owners) GROUP BY m.batch""").fetchall()
        now = time.time()
        for b_, ini, scanned, _ in rows:
            # an account made after the scan is somebody else with the same initials
            u = c.execute(
                "SELECT id FROM users WHERE UPPER(initials)=UPPER(?) AND created<=?", (ini, scanned)
            ).fetchall()
            c.execute(
                "INSERT OR IGNORE INTO batch_owners(batch,user_id,ts) VALUES(?,?,?)",
                (b_, u[0][0] if len(u) == 1 else 0, now),
            )
        if rows:
            c.commit()
    except Exception:
        pass


def _repair_pending_exported(c):
    """v0.4.4 #13 (skeptic: #797, made before the v0.4.3 undo fix): a card that is back to pending after an export
    but has no "export it again" mark gets that mark and a history line, the same as an edit after export. No data is reset."""
    try:
        rows = c.execute("""SELECT m.card_id FROM card_meta m JOIN cards k ON k.id=m.card_id
                            WHERE m.exported IS NOT NULL AND m.reexport IS NULL AND k.status='pending'""").fetchall()
    except Exception:
        return
    now = time.time()
    for (cid,) in rows:
        c.execute("UPDATE card_meta SET reexport=? WHERE card_id=?", (now, cid))
        c.execute(
            "INSERT INTO card_history(card_id,ts,reviewer,action,from_status,to_status,detail) VALUES(?,?,?,?,?,?,?)",
            (
                cid,
                now,
                "system",
                "reexport_needed",
                None,
                None,
                json.dumps({"why": "status changed after export (repair)"}),
            ),
        )
    if rows:
        c.commit()


def db():
    """Audit 2026-10 P0-4: schema set-up runs once per database file, not on every connection."""
    c = store.db()
    store.once("ui", _init_ui)
    return c


def sent_ids():
    """v0.4.9 #2: cards that were in an MC Trade import file (the 'Sent to MC Trade' record; a CSV doesn't count)."""
    from . import exporting

    try:
        return exporting.sent_ids()
    except Exception:
        return set()


def meta(cid):
    r = db().execute("SELECT * FROM card_meta WHERE card_id=?", (cid,)).fetchone()
    return dict(r) if r else {k: None for k in META_COLS} | {"card_id": cid, "archived": 0}


def set_meta(cid, **kw):
    """Audit 2026-10 P0-1: write ONLY the given columns. The old read-whole-row / INSERT OR REPLACE put back stale values
    of every other column, so a background writer (AI check, export marking, retention) could undo a reviewer's change."""
    cols = [k for k in kw if k in META_COLS and k != "card_id"]
    with db() as c:
        c.execute("INSERT INTO card_meta(card_id) VALUES(?) ON CONFLICT(card_id) DO NOTHING", (cid,))
        if cols:
            c.execute(
                f"UPDATE card_meta SET {','.join(k + '=?' for k in cols)} WHERE card_id=?",
                (*(kw[k] for k in cols), cid),
            )


def log(cid, reviewer, action, frm=None, to=None, detail=None):
    with db() as c:
        c.execute(
            "INSERT INTO card_history(card_id,ts,reviewer,action,from_status,to_status,detail) VALUES(?,?,?,?,?,?,?)",
            (cid, time.time(), reviewer, action, frm, to, json.dumps(detail) if detail is not None else None),
        )


def _seen_ids(body, f):
    """The MC Trade contacts that were on the page when a person chose (body crm_seen), as far as they match the card. An
    update is for one of them. None named (another client, a page from before): the export asks again."""
    rows, ids = crm_source.real(), body.get("crm_seen")
    if not rows or not isinstance(ids, list):
        return []
    known = {str(x["profile_id"]) for x in _exporting.crm_hits(f, rows)}
    ids = [i for i in dict.fromkeys(str(x) for x in ids if isinstance(x, (str, int))) if i in known]
    return ids[:1] if body["crm_action"] == "update_existing" else ids


AS_NEW_AUTO = {"choice": "create_new", "auto": True}  # history: the MC Trade answer that nobody gave
EXPORTED_EDIT_NOTE = "Saved. " + EDITED_AFTER


def history(cid):
    out = [
        dict(r) | {"detail": json.loads(r["detail"]) if r["detail"] else None}
        for r in db().execute("SELECT * FROM card_history WHERE card_id=? ORDER BY id", (cid,))
    ]
    for h in out:
        h["text"] = _audit_text(h["action"], h["from_status"], h["to_status"], h["detail"])
    return out


def all_metas():
    return {r["card_id"]: dict(r) for r in db().execute("SELECT * FROM card_meta")}


def sources(cid):
    try:
        return json.loads(meta(cid).get("field_sources") or "{}")
    except Exception:
        return {}


# ---------------------------------------------------------------- undo (snapshot before every change)
def snapshot(ids, user, label):
    snap = []
    for i in ids:
        r = db().execute("SELECT * FROM cards WHERE id=?", (i,)).fetchone()
        m = db().execute("SELECT * FROM card_meta WHERE card_id=?", (i,)).fetchone()
        if r:
            snap.append(
                {
                    "card": dict(r),
                    "meta": dict(m) if m else None,
                    "hist_max": db()
                    .execute("SELECT COALESCE(MAX(id),0) FROM card_history WHERE card_id=?", (i,))
                    .fetchone()[0],
                }
            )
    with db() as c:
        aid = c.execute(
            "INSERT INTO actions(ts,user_id,username,label,snapshot) VALUES(?,?,?,?,?)",
            (time.time(), user["id"], user["username"], label, json.dumps(snap)),
        ).lastrowid
    _unsealed().append(aid)
    return aid


# audit 2026-10 P1: per THREAD (= per request), so one request's _seal() never seals another request's snapshot before
# that request has written (Undo then saw before == after and "undid" nothing while reporting success)
_SEAL_TLS = threading.local()


def _unsealed():
    if not hasattr(_SEAL_TLS, "ids"):
        _SEAL_TLS.ids = []
    return _SEAL_TLS.ids


def _row_state(i):
    r = db().execute("SELECT * FROM cards WHERE id=?", (i,)).fetchone()
    m = db().execute("SELECT * FROM card_meta WHERE card_id=?", (i,)).fetchone()
    return (dict(r) if r else None), (dict(m) if m else None)


def _seal():
    """Round 9 (skeptic R9-1): once the action has been written, store each card's state AFTER it, so Undo can tell
    which values the action changed and which were changed later by someone else."""
    pend = _unsealed()
    while pend:
        aid = pend.pop()
        r = db().execute("SELECT snapshot FROM actions WHERE id=?", (aid,)).fetchone()
        if not r:
            continue
        snap = json.loads(r[0])
        for s_ in snap:
            cd, md = _row_state(s_["card"]["id"])
            s_["after"] = {"card": cd, "meta": md}
        with db() as c:
            c.execute("UPDATE actions SET snapshot=? WHERE id=?", (json.dumps(snap), aid))


def _s(n, w):  # round 21: '1 card' / '3 cards' instead of 'card(s)'
    return w if n == 1 else w + "s"


def _who(request):
    return request.state.user["initials"]


# ---------------------------------------------------------------- validation & attention (single source of truth)
EMAIL = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$")


def _digits(s):
    return re.sub(r"\D", "", s or "")


def phone_ok(n):
    from .parser import phone_digits_ok  # the scanner and the checks on the page use one rule

    return phone_digits_ok(n)


def _nm(f):
    return mctrade_sync.name_key(f"{(f or {}).get('first_name', '')} {(f or {}).get('last_name', '')}")


def _no_name(f, msg):
    """{field: what to do} for a card without a first name, {} when it needs none. msg: the words for a card with no company
    to go by, either."""
    if (f.get("first_name") or "").strip() or business_only(f):
        return {}
    if (f.get("last_name") or "").strip():
        return {"name": "First name is required."}
    if f.get("no_person") is True:
        return {"company": "Business only needs the company: type its name from the card."}
    if (f.get("company") or "").strip():
        return {"name": "No person found. If the card names nobody, tick Business only."}
    return {"name": msg}


def validate(f):
    err = _no_name(f, "Name is required.")
    bad = [e for e in f.get("emails", []) if email_syntax(e)]
    if bad:
        err["emails"] = "Not a valid email: " + ", ".join(bad)
    badp = [p["number"] for p in f.get("phones", []) if not phone_ok(p.get("number"))]
    if badp:
        from .mctrade_export import EXT

        err["phones"] = (
            "Phone number has too many digits (a foreign number starts with +): "
            if len(_digits(EXT.sub("", badp[0]))) > 10
            else "Phone number looks incomplete: "
        ) + ", ".join(badp)
    if not f.get("emails") and not f.get("phones"):
        err.setdefault("emails", "Add at least an email or a phone number.")
    return err


# Round 7: RFC-style rules (mctrade-r4 R4-4). Local part: the RFC 5322 'atext' characters (so ann&co@ and ann#1@ pass) and
# letters, no leading = + - @ . ' (formula / junk), no '..'. Domain: letter/digit/hyphen labels (no '_', no '..', no leading or
# trailing '-'), and a top-level domain of 2+ letters (or xn--). These are HARD errors: 'Approve anyway' can't bypass them.
_LOCAL_OK = re.compile(r"^[\w!#$%&'*+/=?^`{|}~.-]+$")
_LABEL = re.compile(r"^(?!-)[^\W_](?:[^\W_]|-){0,62}(?<!-)$")


def email_syntax(e):
    """None if e is a usable email address, else a short reason."""
    e = (e or "").strip()
    if e.count("@") != 1:
        return "needs exactly one @"
    lp, dom = e.rsplit("@", 1)
    if not lp or len(lp) > 64 or not _LOCAL_OK.match(lp):
        return "the part before @ has characters an address can't have"
    if lp[0] in "=+-@.'" or lp[-1] == "." or ".." in lp:
        return "the part before @ starts or ends badly or has '..'"
    if not dom or len(dom) > 253 or dom.endswith(".") or ".." in dom:
        return "the domain is incomplete"
    labels = dom.split(".")
    if len(labels) < 2:
        return "the domain has no ending (.com, .org …)"
    if not all(_LABEL.match(l) for l in labels):
        return "the domain has characters a web address can't have (e.g. _)"
    tld = labels[-1]
    if not (tld.isalpha() and len(tld) >= 2) and not tld.lower().startswith("xn--"):
        return "the domain ending (.com, .org …) is not valid"
    return None


ZW = re.compile("[\u200b-\u200f\u2060-\u2064\ufeff\u202a-\u202e\u00ad]")


def clean_note(n):
    """Round 10 (skeptic R9-3): invisible characters are removed from the note, and a note that a spreadsheet could run as
    a formula (= + - @ at the start, also after spaces or a tab) gets a leading apostrophe, like the CSV export does."""
    n = ZW.sub("", n or "")
    if re.match(r"^[\s]*[=+\-@\t]", n) and not re.match(r"^\s*-\s", n):
        n = "'" + n.lstrip()
    return n


REASON_MAX = 300


def clean_reason(r):
    """Round 22 (skeptic r21 L1): an 'approve anyway' reason: invisible characters removed, at least 3 real letters/digits,
    at most 300 characters, no formula start or HTML. Returns (clean text, problem or None)."""
    if not isinstance(r, str):
        return "", "The reason must be text."
    r = re.sub(r"\s+", " ", ZW.sub("", r).replace("\u00a0", " ")).strip()
    if len(re.findall(r"\w", r)) < 3:
        return r, "Write a short reason (at least 3 letters)."
    if len(r) > REASON_MAX:
        return r, f"The reason is too long (at most {REASON_MAX} characters)."
    if re.match(r"^[=+\-@]", r) or re.search(r"<\s*[a-z/!]|&#|javascript:", r, re.I):
        return r, "The reason can't contain formulas or HTML code."
    return r, None


TEXT_FIELDS = (
    "first_name",
    "last_name",
    "credentials",
    "title",
    "company",
    "department",
    "website",
    "address",
    "other_address",
)
FIELD_MAX = 1000  # fuzz 2026-11: no printed card value comes near this; a 65,000-letter company kept /api/validate busy for more than 10 s (the email pattern is quadratic on one long word)
LIST_MAX = 50  # 2026-12: emails, phones or profiles on one card; 20,000 of them kept every queue load busy for seconds
NOTE_MAX = 5000


def fields_shape_problem(fields):
    """Fuzz 2026-10: 'fields' must be what the review page sends (text values; emails/social lists of text; phones a list of
    {type, number}). fields: [...], phones: true or phones: [null] crashed the save/validate code with a 500."""
    if fields is None:
        return None
    if not isinstance(fields, dict):
        return "fields must be an object of card values."
    # review 2026-11: the aliases _apply_fields takes, too (a dict there was saved as its str() form)
    for k in TEXT_FIELDS + ("x_department", "x_credentials", "x_other_address"):
        if fields.get(k) is not None and not isinstance(fields[k], str):
            return f"{_field_label(k.removeprefix('x_'))} must be text."
    if fields.get("no_person") is not None and not isinstance(fields["no_person"], bool):
        return f"{LABEL['no_person']} must be true or false."
    for k in ("emails", "social"):
        v = fields.get(k)
        if v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            return f"{LABEL.get(k, k)} must be a list of text values."
    v = fields.get("phones")
    if v is not None and not (
        isinstance(v, list)
        and all(isinstance(p, dict) and all(isinstance(p.get(x, ""), str) for x in ("type", "number")) for p in v)
    ):
        return "Phone numbers must be a list of {type, number} with text values."

    # exactly what _apply_fields can turn into card text (the shapes were checked above); anything else it ignores
    def _texts(k, v):
        if isinstance(v, str):
            return [v]  # under any key: it also takes x_department and any text value the card already has
        if k in ("emails", "social"):
            return v or []
        if k == "phones":
            return [p.get(x, "") for p in v or [] for x in ("type", "number")]
        return []

    for k, v in fields.items():
        if any(len(x) > FIELD_MAX for x in _texts(k, v)):
            return f"{_field_label(k.removeprefix('x_'))} is too long (at most {FIELD_MAX} characters)."
        if k in ("emails", "phones", "social") and len(v or []) > LIST_MAX:
            return f"{_field_label(k)}: at most {LIST_MAX} on one card."
    return None


def _field_label(k):
    return LABEL.get(k, k.replace("_", " ").capitalize())


def payload_problems(fields):
    """Shared server-side check for every endpoint that writes card values (save, approve, merge, AI accept, validate):
    only the values being sent are checked. HTML, formula text, invisible characters, impossible emails/phones."""
    if not isinstance(fields, dict) or not fields:
        return {}
    f = {k: v for k, v in fields.items() if k in TEXT_FIELDS + ("emails", "phones", "social")}
    out = {}
    from . import mctrade_export as _mx

    if isinstance(fields.get("note"), str) and fields["note"]:
        f["note"] = fields["note"]  # skeptic R8-3: the note is checked too
    for k, msg in _mx.content_problems(f).items():
        out[k] = msg[0].upper() + msg[1:]
    bad = [
        e
        for e in (f.get("emails") or [])
        if isinstance(e, str) and e.strip() and email_syntax(e) and re.search(r"[<>=]|@.*@", e)
    ]
    if bad:
        out.setdefault("emails", "Not an email address: " + ", ".join(bad))
    return out


def hard_errors(f):
    """Problems that 'Approve anyway' can NOT override: a blank first name, and values that are certainly not an email / phone number.
    When the check itself fails, that is a problem too: the lists showed such a card as not blocked."""
    try:
        return _hard_errors(f)
    except Exception as e:  # logged without the error's text: it can hold a person's details
        import traceback

        at = traceback.extract_tb(e.__traceback__)[-1]
        print(f"card check failed: {type(e).__name__} at {os.path.basename(at.filename)}:{at.lineno}", flush=True)
        # 'card' is not a field, so nobody can confirm it with 'This is correct'
        return {"card": "This card could not be checked. Compare every field with the photo and correct the odd one."}


def _hard_errors(f):
    err = _no_name(f, "Name is required (at least a first name).")
    bad = [f"{e} ({email_syntax(e)})" for e in f.get("emails", []) if email_syntax(e)]
    if bad:
        err["emails"] = "Not a valid email address: " + ", ".join(bad) + ". Fix or delete it."
    letp = [p["number"] for p in f.get("phones", []) if _phone_has_letter(p.get("number"))]
    badp = [
        p["number"]
        for p in f.get("phones", [])
        if not _phone_has_letter(p.get("number")) and len(_digits(p.get("number"))) < 7
    ]
    if letp:
        err["phones"] = (
            "Phone " + ", ".join(f"“{x}”" for x in letp) + " has a letter in it. Check the photo and fix it."
        )
    elif badp:
        err["phones"] = "Not a phone number (too few digits): " + ", ".join(badp) + ". Fix or delete it."
    else:  # round 23 (mctrade-admin r22 M3): '555-0100' (7 digits, no area code) can't go to MC Trade
        shortp = [
            p["number"]
            for p in f.get("phones", [])
            if not _phone_has_letter(p.get("number")) and phone_no_area(p.get("number"))
        ]
        if shortp:
            err["phones"] = (
                "Phone "
                + ", ".join(f"“{x}”" for x in shortp)
                + " has no area code. Add it from the card, or delete it."
            )
    from . import mctrade_export as _mx

    for k, msg in _mx.content_problems(f).items():
        err.setdefault(k, msg[0].upper() + msg[1:] + ". Fix it: it can't go into MC Trade.")
    for k, msg in garbled_errors(f).items():
        err.setdefault(k, msg)
    return err


_MIXNUM = re.compile(r"\b\d+[oOlI]+(?:\d+[A-Za-z]*|\b|(?=[A-Z]))")  # round 21: '38ooEmbassy Pkwy' too
_GARB_SYM = re.compile(r"[@#%|¦~€!$^*_=<>{}\\\[\]]")
# 0/O and 1/l swaps inside or starting a word: 'J0hn', 'Gr0up', 'Mar1a', '0livia'; 'Test3', 'Person0', 'Manager1792' are not swaps
_GARB_MIX = re.compile(r"(?<=[A-Za-z])[01]{1,2}(?=[A-Za-z])|\b[01](?=[a-z]{2})")
_GARB_LOOK = re.compile(r"\b(?:[A-Z][a-z]*[Il][a-z]*\|)|[a-z]\|[a-z]")


def name_garbled(v, allow_digits=False):
    """Round 21 (reviewer r20 HIGH): 'M@r#ia%%', 'Vlce Pres|dent ¦¦ ~~ Comm€rc!al', 'J0hn'. None if clean, else the bad bit."""
    v = str(v or "")
    if not v.strip():
        return None
    m = _GARB_SYM.search(v)
    if m:
        return m.group(0)
    if not allow_digits:
        m = _GARB_MIX.search(v)
        if m:
            return m.group(0)
    return None


# v0.4.7 #6 (skeptic F2): real names that have a digit in a word
from .plausibility import DIGIT_NAMES_OK, digit_brand_ok  # v0.4.8 #9: one list

_DIG_IN_WORD = re.compile(r"(?<=[a-z])(\d)(?=[a-z])|\b[A-Z](\d)(?=[a-z]{2,})|\b(\d)(?!(?:st|nd|rd|th)\b)(?=[a-z]{3,})")


def digit_for_letter(v):
    """v0.4.6 #5 (reviewer/skeptic): 'Rubb3r', 'Partn3rs', 'L3gal', 'Own3r', '4nalytics': a digit inside a word is a misread.
    '3M', 'B2B', 'H2O', '21st', '4th', 'Level 3', 'Q3' are fine."""
    v = str(v or "")
    for m_ in _DIG_IN_WORD.finditer(v):
        a_, b_ = m_.start(), m_.end()
        while a_ > 0 and (v[a_ - 1].isalnum() or v[a_ - 1] == "-"):
            a_ -= 1
        while b_ < len(v) and (v[b_].isalnum() or v[b_] == "-"):
            b_ += 1
        if v[a_:b_].lower() in DIGIT_NAMES_OK or digit_brand_ok(v[a_:b_]):
            continue
        return next(g for g in m_.groups() if g)
    return None


# v0.4.7 #6: OCR look-alike words with one clear correction ('Rnbber' -> 'Rubber') block, like a digit misread. Words that are
# also real words or names ('Manger', 'Mian', 'Flor') stay a suggestion only.
LOOKALIKE_SOFT = {"manger", "mian", "flor", "sute", "salse", "ofice", "steet"}


def lookalike_word(v, title_words=True):
    """title_words=False (a company name): a job-title word with a dropped or swapped letter ('Managr Inc') may be a brand,
    so it stays a suggestion (v0.4.9 #9)."""
    from . import plausibility as _pl

    for w in re.findall(r"[A-Za-z]{3,}", str(v or "")):
        fix = _pl.LOOKALIKE.get(w.lower())
        if not title_words and w.lower() in _pl.TITLE_VARIANTS:
            continue
        if fix and w.lower() not in LOOKALIKE_SOFT:
            return w, (fix.capitalize() if w[0].isupper() else fix)
    return None


def garbled_errors(f):
    """Round 20 (coordinator r19): misreads that reached the export with only a soft hint now BLOCK approval until fixed:
    a house number with a letter in it ('118o S Main St'), a garbled website ('wwwsummit…', 'wvw.c0m.xq'), and an email
    domain that is 1-2 letters off the website ('pembertn.com' vs 'pemberton.com')."""
    from . import plausibility as _pl

    err = {}
    for k, lab in (
        ("first_name", "First name"),
        ("last_name", "Last name"),
        ("title", "Job title"),
        ("company", "Company"),
        ("department", "Department"),
    ):  # round 22 (reviewer r21 HIGH): company/department too
        v_ = f.get(k)
        if k in ("company", "department"):
            v_ = re.sub(r"!+\s*$", "", str(v_ or ""))  # 'Yahoo!' is a real name
            # round 23 (mctrade-admin r22 M1): 'E*Trade' is a real name
            v_ = re.sub(r"(?<=[A-Za-z])\*(?=[A-Za-z])", "", v_)
        if k in ("title", "company", "department"):
            # v0.4.7 #6: 'Manager | Sales' (a separator), not 'Sa|es'
            v_ = re.sub(r"(?<=\S) \| (?=\S)", " ", str(v_ or ""))
            # v0.4.8 #9: 'Owner|Founder' is a separator too
            v_ = re.sub(r"(?<=[a-z])\|(?=[A-Z][a-z])", " ", v_)
        bad = name_garbled(v_, allow_digits=(k == "title"))
        # round 23 (part-timer r22 HIGH): 'Morg4n': a digit in a name is always a misread
        if not bad and k in ("first_name", "last_name"):
            m_ = re.search(r"\d", str(v_ or ""))
            bad = m_.group(0) if m_ else None
        # v0.4.9 #9: 'Rnbert' in any of these fields; 'Rnjak', 'Nrupen' are real names
        nm_ = None if bad else _pl.name_misread(v_)
        # v0.4.6 #5: a digit standing in for a letter ('Rubb3r', 'L3gal', 'Own3r')
        if not bad and k in ("title", "company", "department"):
            bad = digit_for_letter(v_)
        # round 22 (newcomer r21): 'Acc0unt Manager' (a 0/1 inside a word); '1st', 'Level 3' are fine
        if not bad and k == "title":
            m_ = re.search(r"(?<=[A-Za-z])[01]{1,2}(?=[A-Za-z])", str(v_ or ""))
            bad = m_.group(0) if m_ else None
        ek = "name" if k == "first_name" else k
        if bad:
            err[ek] = f"{lab} “{f.get(k)}” has “{bad}” in it: a misread. Check the photo and fix it."
        elif nm_:
            err[ek] = f"{lab} “{f.get(k)}”: “{nm_[0]}” looks misread (“{nm_[1]}”?). Check the photo and fix it."
        elif k in ("title", "company", "department"):
            lw_ = lookalike_word(v_, title_words=(k != "company"))
            if lw_:
                err[k] = f"{lab} “{f.get(k)}”: “{lw_[0]}” looks misread (“{lw_[1]}”?). Check the photo and fix it."
    for p_ in f.get("phones") or []:
        n_ = str((p_ or {}).get("number") or "")
        if re.search(
            r"(?<![A-Za-z])[oOlI](?=\d)|(?<=\d)[oOlI](?![A-Za-z])|\d[oOlIsS]+\d|\([\doOlI]*[oOlI][\doOlI]*\)|\d{3}\)?[ .-]?\d{2,3}[oOlI]",
            n_,
        ):
            err["phones"] = f"Phone “{n_}” has a letter inside the number (0/o, 1/l). Check the photo and fix it."
            break
    for k in ("address", "other_address"):
        v = str(f.get(k) or "")
        # round 21 (mctrade-admin r20): S0uth, l18
        m = _MIXNUM.search(v) or re.search(r"\b[A-Za-z]+0[A-Za-z]*\b|\bl\d+\b", v)
        if m:
            err[k] = f"“{m.group(0)}” has letters mixed with digits. Check the photo."
        # round 22: 'g W Exchange St' (house number read as a letter)
        elif re.match(r"^\s*[a-z]\s+(?:[NSEW]\.?\s+)?[A-Z]", v):
            err[k] = (
                f"{LABEL[k]} starts with “{v.strip()[0]}” where the house number should be."  # v0.4.6 #8: short, no quoted address
            )
        else:
            m = re.search(r"[|¦~€!$^*_=<>{}\\\[\]]", v)  # round 22: garbled symbols in the address
            if m:
                err[k] = f"{LABEL[k]} has “{m.group(0)}” in it: a misread."
    # round 22 (newcomer r21): a gibberish company ('Higneniscdaie CoffeeCa') blocks
    if "company" not in err and f.get("company"):
        try:
            # round 23 (r22 reviewer/newcomer/datamanager): 'CoffeeCo.' is run-together, not gibberish
            if company_gibberish(f.get("company")):
                err["company"] = f"Company “{f.get('company')}” looks misread. Check the photo."
        except Exception:
            pass
    w = str(f.get("website") or "").strip()
    wd = _site_domain(w)
    ems = [e for e in f.get("emails") or [] if "@" in str(e)]
    eds = [str(e).lower().rsplit("@", 1)[-1].strip() for e in ems]
    # round 22 (datamanager r21 M2): a lost dot is caught with no website too ('…hardwexample.com', '…comcom.com')
    for ed in eds:
        m_ = re.search(r"^(.{4,}?)(example|com|net|org)$", ed.rsplit(".", 1)[0].split(".")[-1])
        if m_ and _lost_dot(m_, ed, [wd]):  # v0.4.1 #8: 'bestexample.com' is a real name
            err["emails"] = f"Email domain “{ed}” looks like a dot is missing. Check the photo and fix it."
            break
    if w:
        m_ = re.search(r"^(.{4,}?)(example|com|net|org)$", wd.rsplit(".", 1)[0].split(".")[-1])
        # round 24 (datamanager r23 M1): the website gets the same lost-dot check as emails
        if "." in wd and m_ and _lost_dot(m_, wd, eds):
            err["website"] = f"Website “{w}” looks like a dot is missing. Check the photo and fix it."
        elif re.match(r"^(https?://)?(www(?![.\d])|wvw\.|vvww?\.)", w, re.I) or ".." in w or not plausible_site(w, ems):
            err["website"] = f"Website “{w}” looks misread. Check the photo and fix it, or clear it."
        else:
            for ed in eds:
                if ed == wd or ed.endswith("." + wd) or wd.endswith("." + ed):
                    continue
                # round 21 (datamanager r20 HIGH): a dot lost in the domain ('firestoneparkhardwexample.com' vs 'example.com')
                if len(wd) >= 6 and (ed.endswith(wd) or ed.replace(".", "") == wd.replace(".", "")):
                    head = ed[: -len(wd)] if ed.endswith(wd) else ""
                    err["emails"] = (
                        f"Email domain “{ed}” looks like the website “{wd}” with a dot missing: a misread. Fix it (e.g. “…{head}.{wd}”)."
                    )
                    break
                a_, b_ = ed.rsplit(".", 1)[0], wd.rsplit(".", 1)[0]
                if a_.replace("-", "") == b_.replace("-", ""):
                    continue  # acmegroup.com vs acme-group.com
                # 'same' vs 'acme' is two companies; 'pembertn' vs 'pemberton' is a misread
                dd = _lev(a_, b_) if a_ and b_ else 9
                shorter = min(len(a_), len(b_))
                if (dd == 1 and shorter >= 5) or (dd == 2 and shorter >= 8):
                    err.setdefault(
                        "emails",
                        f"Email domain “{ed}” and website “{wd}” differ by a letter or two: one is misread. Fix the wrong one.",
                    )
                    break
    # round 23: only confirmations that pass today's rules (re-checked everywhere, also at export)
    ok = valid_confirmations(f)
    for k in list(err):  # round 21 (mctrade-admin r20): a reviewer said 'This is correct' for exactly this value
        fk = "first_name" if k == "name" else k
        if fk in ok and json.dumps(f.get(fk), sort_keys=True) == ok[fk]:
            err.pop(k)
    return err


def _site_domain(w):
    """'https://www.Acme.com/about' -> 'acme.com'."""
    return re.sub(r"^[a-z]+://", "", w.lower()).split("/")[0].removeprefix("www.")


# round 24 (mctrade-admin r23 L1): '33o-555-0100' has a letter, not a missing area code
def _phone_has_letter(n):
    from . import mctrade_export as _mx

    return bool(re.search(r"[A-Za-z]", _mx.EXT.sub("", str(n or ""))))


def phone_no_area(n):
    """Round 23: a US-style number with 7-9 digits (extension removed): the area code is missing. '+' numbers are left alone."""
    n = str(n or "").strip()
    if n.startswith("+"):
        return False
    from . import mctrade_export as _mx

    d = _digits(_mx.EXT.sub("", n))
    return 7 <= len(d) <= 9


_CO_TAIL = {"Co", "Inc", "Ltd", "Corp", "Llc", "Lp", "Pc", "Pa", "Plc"}


def company_gibberish(c):
    """Round 23: a company word that can't be a word ('Higneniscdaie', 'CoffeeCa'). 'CoffeeCo.' (two words run together,
    ending in a usual company abbreviation) is only a spacing hint, never a block."""
    from . import plausibility as _pl

    for w_ in re.findall(r"[A-Za-z]+", str(c or "")):
        rare = sum(1 for i in range(len(w_) - 1) if w_[i : i + 2].lower() in _pl._RARE2)
        if (len(w_) >= 10 and rare >= 1) or rare >= 2 or re.search(r"[bcdfghjklmnpqrstvwxz]{5,}", w_.lower()):
            return w_
        if w_ in _pl.CAMEL_OK or w_ in (
            "QuickBooks",
            "LinkedIn",
            "HubSpot",
            "PayPal",
            "DoorDash",
            "SoundCloud",
            "GitHub",
            "DropBox",
            "MailChimp",
        ):
            continue  # round 24 (mctrade-admin r23 M1)
        m_ = re.search(r"[a-z]{3,}([A-Z][a-z]?)$", w_)
        if m_ and m_.group(1).capitalize() not in _CO_TAIL:
            return w_
    return None


def company_soft_hint(f):
    """v0.4.1 #8: the soft 'Company … looks misread' suggestion (not a block), or None."""
    try:
        from . import plausibility, mctrade_export as _mx

        if _mx.content_problems({"company": f.get("company")}):
            return None
        for sg in plausibility.check(json.loads(json.dumps(f))):
            if sg.get("field") == "company":
                return sg.get("text") or "looks misread"
    except Exception:
        return None
    return None


CONFIRM_FIELDS = (
    "first_name",
    "last_name",
    "title",
    "company",
    "department",
    "address",
    "other_address",
    "website",
    "emails",
)


def valid_confirmations(f):
    """Round 23 (mctrade-admin r22 H1, datamanager r22 H1): the 'This is correct' confirmations that still count, re-checked
    against today's rules every time (save, approve, export): one field each, a known person, a reason, admin-only fields
    confirmed by an admin, the exact saved value, and never a phone, a formula or HTML. Older confirmations (before r23:
    no author/reason recorded) no longer count, so those values block again until fixed or confirmed again."""
    ok = f.get("confirmed_ok") if isinstance(f.get("confirmed_ok"), dict) else {}
    cm = f.get("confirmed_meta") if isinstance(f.get("confirmed_meta"), dict) else {}
    out = {}
    from . import mctrade_export as _mx

    cp = _mx.content_problems({k: v for k, v in f.items() if k in CONFIRM_FIELDS})
    for fk, val in ok.items():
        m = cm.get(fk) if isinstance(cm.get(fk), dict) else None
        k = "name" if fk == "first_name" else fk
        if fk not in CONFIRM_FIELDS or not m or not m.get("user") or not m.get("reason") or m.get("value") != val:
            continue
        if json.dumps(f.get(fk), sort_keys=True) != val or fk in cp or k in cp:
            continue
        if k in ADMIN_OVERRIDE and m.get("role") != "admin":
            continue
        if _formula_or_html(f.get(fk)):
            continue
        out[fk] = val
    return out


def _formula_or_html(v):
    """A value (a list or dict as its JSON text) that a spreadsheet could run as a formula, or that holds HTML."""
    vs = v if isinstance(v, str) else json.dumps(v)
    return bool(re.search(r"(^|[\s\"])[=+@]|^\s*-|<[a-z/!]", vs, re.I))


# round 22: phones are never overridable (a letter in a phone number is never right)
def _lost_dot(m_, dom=None, others=()):
    """v0.4.2 #7 (reviewer L3: 'theperfectexample.com' was blocked): '…example' alone is a lost dot only when the part before
    it ends in a cut-off word ('hardw', three consonants in a row), not a whole one ('perfect', 'best', 'counter').
    A website that shows the same name with the dot is still caught by the email/website comparison."""
    pre, end = m_.group(1), m_.group(2)
    if re.search(r"(com|net|org)$", pre):
        return True
    if end != "example":
        return False
    if len(pre) >= 8 and not re.search(r"[aeiouy]", pre[-3:]):
        return True
    # v0.4.3 #5 (mctrade-admin M1: 'goodyearheightsfamexample.com' passed): a whole-word '…example' domain passes only when the
    # card shows it twice: the email domain and the website are the same name
    return not (dom and dom in {o for o in others if o})


OVERRIDABLE = ("name", "last_name", "title", "company", "department", "address", "other_address", "website", "emails")
# v0.4.5 #2 (user rule): ONLY admins confirm ANY blocked field; reviewer confirmations never count
ADMIN_OVERRIDE = OVERRIDABLE + ("first_name",)


def overridable(f):
    """Fields whose hard check can be confirmed with 'This is correct': only garbled-looking values, never formula/HTML."""
    from . import mctrade_export as _mx

    try:
        g = garbled_errors({**f, "confirmed_ok": {}})
        cp = _mx.content_problems(f)
    except Exception:
        return []  # hard_errors says the card could not be checked: there is no single value to confirm
    out = []
    for k in g:
        fk = "first_name" if k == "name" else k
        if k in OVERRIDABLE and k not in cp and fk not in cp and not _formula_or_html(f.get(fk)):
            out.append(k)
    return out


def _lev(a, b):
    if abs(len(a) - len(b)) > 2:
        return 9
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def address_validates(a):
    """Round 10 (part-timer r3): an address that splits cleanly into street, city, a real state and a zip is readable,
    whatever score the OCR gave it."""
    from . import mctrade_export as _mx

    if not (a or "").strip():
        return False
    # round 11 (part-timer r4): "Akron. OH" / "Pkwy.Akron" is still a misread (it exports fine, but the card should say so)
    if _mx.fix_separators(_mx.clean(a)) != _mx.clean(a):
        return False
    p = _mx.split_address(a)
    return _mx.address_split_ok(a) and bool(re.match(r"^(\d+\w?\s|p\.?\s*o\.?\s*box)", p["address1"] or "", re.I))


def calibrated_conf(f):
    c = dict(f.get("confidence") or {})
    if c.get("address") is not None and 0.45 <= c["address"] < 0.8 and address_validates(f.get("address")):
        c["address"] = 0.8
    return c


def _done_fields(src):
    """The fields a person already edited or explicitly confirmed (e.g. 'Keep current' on an AI suggestion)."""
    done = {k for k, v in (src or {}).items() if str(v).startswith(("edited", "confirmed"))}
    if "first_name" in done or "last_name" in done:
        done.add("name")
    return done


def low_fields(f, src=None):
    """Fields the reviewer should double-check: low confidence, listed in the parser's needs_review, or set by the AI (source 'ai', until a person edits it).
    A field in _done_fields is not listed."""
    done = _done_fields(src)
    # a very poor read (< 45 %) is still listed
    ok_addr = ((f.get("confidence") or {}).get("address") or 1) >= 0.45 and address_validates(f.get("address"))
    out = [
        k
        for k in (f.get("needs_review") or [])
        if isinstance(k, str) and k not in done and not (k == "address" and ok_addr)
    ]
    for n, v in calibrated_conf(f).items():
        if v is None or v >= 0.6 or n in done:
            continue
        val = f.get(n) if n != "name" else (f.get("first_name") or f.get("last_name"))
        if (val or n in ("name", "company", "emails")) and n not in out:
            out.append(n)
    # AIFILL: every field the AI set stays "Check" until a person edits it (the source then becomes edited:*)
    for k, v in (src or {}).items():
        # the one "name" flag stays while EITHER part is still the AI's
        n = "name" if k in ("first_name", "last_name") else k
        if str(v).startswith("ai") and n != "social" and n not in out:
            out.append(n)  # social has no Check mark on the screen
    return out


def _ai_detail(m):
    try:
        det = json.loads((m or {}).get("ai_detail") or "{}")
    except Exception:
        det = {}
    return det if isinstance(det, dict) else {}


def _ai_read(v):
    """The AI's own answer in the fields merge.other_readings compares, to keep with the card: the merge stores one value per
    field, so a reading it did not take was lost and nobody could see that the AI and the scan disagree."""
    if not isinstance(v, dict) or v.get("_error"):
        return {}
    text = ("first_name", "last_name", "title", "company", "website", "address")
    out = {k: v[k][:200] for k in text if isinstance(v.get(k), str)}
    out["emails"] = [e[:200] for e in v.get("emails") or [] if isinstance(e, str)][:10]
    out["phones"] = [{"number": str(p.get("number"))[:40]} for p in v.get("phones") or [] if isinstance(p, dict)][:10]
    return out


def _other_readings(f, src, read):
    """merge.other_readings without another reading of a value that came from the card's QR code: that value is exact."""
    from . import merge

    exact = {"name" if k in ("first_name", "last_name") else k for k, v in (src or {}).items() if v == "qr"}
    return {k: x for k, x in merge.other_readings(f, read).items() if not (x and k in exact)}


def _ai_other(f, src, m):
    """{field: what the last finished AI check read there and the card does not hold} ("" = it read the same), compared with
    the card as it is now. Without the fields a person already decided and those the AI made a suggestion for."""
    det = _ai_detail(m)
    if m.get("ai_status") not in ("checked", "suggested") or not det.get("read"):
        return {}
    offered = {} if det.get("applied") else dict.fromkeys(det.get("diff") or {}, "edited")
    skip = _done_fields((src or {}) | offered)
    return {k: x for k, x in _other_readings(f, src, det["read"]).items() if k not in skip}


def _ai_differs(f, src, read):
    """For the history row: the names (never the values) of the fields where the scan was kept over another AI reading."""
    from . import merge

    k_ = merge.disputed(f, _other_readings(f, src, read))
    return {"differs": k_} if k_ else {}


def _low_after_ai(f, src, m):
    """Yellow 'Please check' flags. When a second AI check read the card and suggested nothing, the flags of the fields it
    read exactly as the card has them are dropped (newcomer F5: yellow next to 'no changes needed' was a mixed signal)."""
    low = low_fields(f, src)
    det = _ai_detail(m)
    other = _ai_other(f, src, m)
    # AIFILL: an applied reading keeps its Check flags (rules and model may still disagree)
    if m.get("ai_status") == "checked" and not det.get("diff") and det.get("finished") and not det.get("applied"):
        try:  # reviewer r8: a rule-based hint (Rnbber, Mian ...) keeps its field flagged whatever the AI said
            from . import plausibility as _pl

            hinted = {x.get("field") for x in _pl.check(json.loads(json.dumps(f)))}
        except Exception:
            hinted = set()
        if "name" in hinted:
            hinted |= {"first_name", "last_name"}
        ai_ = {
            "name" if k in ("first_name", "last_name") else k for k, v in (src or {}).items() if str(v).startswith("ai")
        }  # a field the AI set stays Check whatever a later reading said
        same = {k for k, x in other.items() if not x}
        if "read" not in det:  # checked before the reading was kept: what the AI read there is not known any more
            same = {"name", "title", "company", "emails", "phones", "website", "address"}
        if "name" in same:
            same |= {"first_name", "last_name"}
        low = [k for k in low if k in hinted or k in ai_ or k not in same]
    # the AI only suggests on a card somebody worked on, so its doubt is not in the stored confidences
    from . import merge

    return low + [k for k in merge.disputed(f, other) if k not in low]


def _open_checks(c, m):
    """(the fields of a card that still carry a Check, whether the AI filled one of them)"""
    try:
        src = json.loads(m.get("field_sources") or "{}")
    except Exception:
        src = {}
    low = _low_after_ai(c["fields"], src, m)
    ai_ = {"name" if k in ("first_name", "last_name") else k for k, v in src.items() if str(v).startswith("ai")}
    return low, bool(ai_ & set(low))


def unseen_checks(c, hist):
    """The fields that carried a Check when the card was approved in bulk, as long as nobody has had it open since (an edit,
    or an approval of its own). After an Undo nobody knows what is left of an edit, so it counts as not seen."""
    low, seen = [], False
    for h in hist:
        if h["action"] == "decision" and h["to_status"] == "approved":
            low, seen = (h["detail"] or {}).get("check") or [], False
        elif h["action"] in ("edited", "undo"):
            seen = h["action"] == "edited"
    return low if c["status"] == "approved" and not seen else []


def _carry_check(tf, tsrc, f, src, low, k, added=False):
    """Field k was copied from fields f into tf: its Check mark and its source come along (without them a doubtful value
    looked checked on the other card). low: the marked fields of f. added: put beside values tf had, so an open mark stays."""
    n = "name" if k in ("first_name", "last_name") else k
    marked = n in low or k in low
    if added and not marked:
        return
    was, new = (tf.get("confidence") or {}).get(n), (f.get("confidence") or {}).get(n)
    if new is not None and new < 0.6 and not marked:
        new = None  # a poor read that a person or the AI has confirmed
    if n == "name" or added:  # one mark for two values
        new = min((x for x in (was, new) if x is not None), default=None)
    tf["confidence"] = {x: v for x, v in (tf.get("confidence") or {}).items() if x != n}
    if new is not None:
        tf["confidence"][n] = new
    old = tf.get("needs_review") or []
    keep = [x for x in old if x != n or n == "name"]
    tf["needs_review"] = keep + ([n] if marked and n not in keep else [])
    tsrc.pop(k, None)
    if src.get(k):
        tsrc[k] = src[k]


def _as_row(c):
    f = c["fields"]
    return {
        "profile_id": f"card:{c['id']}",
        "first_name": f.get("first_name", ""),
        "last_name": f.get("last_name", ""),
        "organization": f.get("company", ""),
        "email": (f.get("emails") or [""])[0],
        "phone": (f.get("phones") or [{"number": ""}])[0]["number"],
        "phones": [p_.get("number") or "" for p_ in f.get("phones") or []],
        "emails": list(f.get("emails") or []),
        "website": f.get("website") or "",
        "address": f.get("address") or "",
    }


# round 14 (speed, /api/cards 2.5-5.6 s at ~330 cards): (1) a blocking index so each card is only compared with cards that
# share a phone, an email, a name start, a company word, a website, an address or the photo; (2) the look-alike list of
# every card is cached until any card, status or look-alike-relevant meta field changes (one fingerprint per request).
_DK = ("batch", "sha256", "archived", "kept_apart", "dup_resolution", "crm_action")
_DC = {"refs": {}, "ctx": None}
_DCL = threading.Lock()
_DBUILD = threading.Lock()


def _bkeys(f, m):
    k = set()
    al = lambda x: re.sub(r"[^a-z0-9@]", "", (x or "").lower())
    for p_ in f.get("phones") or []:
        from . import mctrade_export as _mx

        for d_ in (_digits(p_.get("number") or ""), _digits(_mx.EXT.sub("", p_.get("number") or ""))):
            if len(d_) >= 7:
                k.add("p:" + d_[-7:])
    for e in f.get("emails") or []:
        if al(e):
            k.add("e:" + al(mctrade_sync.norm_email(e)))
            k.add("u:" + al(e).split("@")[0][:6])
    for nm, t in ((f.get("last_name"), "l:"), (f.get("first_name"), "f:")):
        if al(nm)[:2]:
            k.add(t + al(nm)[:2])
    for w in re.findall(r"[a-z0-9]{3,}", (f.get("company") or "").lower())[:2]:
        k.add("c:" + w)
    if al(f.get("website"))[:6]:
        k.add("w:" + re.sub(r"^(https?)?(www)?", "", al(f.get("website")))[:10])
    if al(f.get("address"))[:8]:
        k.add("a:" + al(f.get("address"))[:12])
    if m.get("sha256"):
        k.add("h:" + m["sha256"])
    return k


def _dctx(others, metas):
    """One look-alike context per data fingerprint. Each request gets a context whose index and result cache belong to
    exactly the data it passed in (requests run in parallel threads: one request never reads or fills another's)."""
    now = time.time()
    sig = getattr(others, "sig", None)  # a list from _active() brings its fingerprint, worked out when it was read
    known = sig is not None
    with _DCL:  # the SAME list/dict objects within 3 s = one request; they are held here, so their ids can't be reused
        hit = None if known else _DC["refs"].get(id(others))
        if hit and hit[0] is others and hit[1] is metas and hit[2] == len(others) and now - hit[3] < 3:
            return hit[4]
        ctx = _DC["ctx"]
    if not known:
        sig = hashlib.sha1(
            json.dumps(
                [
                    [o["id"], o["status"], o["fields"], [(metas.get(o["id"]) or {}).get(k_) for k_ in _DK]]
                    for o in others
                ],
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
    if not ctx or ctx["sig"] != sig:
        # v0.4.5 #1 (skeptic C1, OOM at 4 GB): parallel requests each built their OWN index and result cache for the same data
        # (about 160 MB each, seconds of work each), so a few polling tabs piled up gigabytes. Now one builds; the rest wait and share it.
        with _DBUILD:
            ctx = _DC["ctx"]
            if not ctx or ctx["sig"] != sig:
                idx = {}
                for o in others:
                    m_ = metas.get(o["id"]) or {}
                    if m_.get("archived"):
                        continue  # never a look-alike (_dupes), so the open card and the list share one index
                    for k_ in _bkeys(o["fields"], m_):
                        idx.setdefault(k_, []).append(o["id"])
                ctx = {"sig": sig, "idx": idx, "res": {}}
                with _DCL:
                    _DC["ctx"] = ctx
    with _DCL:
        _DC["refs"] = {k_: v for k_, v in _DC["refs"].items() if now - v[3] < 3}
        if not known:
            _DC["refs"][id(others)] = (others, metas, len(others), now, ctx)
        _DC["ctx"] = ctx
    return ctx


def _cands(c, others, metas, ctx):
    seen = set()
    for k_ in _bkeys(c["fields"], metas.get(c["id"]) or {}):
        seen.update(ctx["idx"].get(k_, ()))
    if isinstance(others, _Loaded):  # newest first, like the list itself, without walking all the cards for each card
        if "by_id" not in others.memo:
            others.memo["by_id"] = {o["id"]: o for o in others}
        return [others.memo["by_id"][i] for i in sorted(seen, reverse=True)]
    return [o for o in others if o["id"] in seen]  # same order as before


def _alike(c, others, metas):
    """The few cards that can share a photo, an email or a phone with card c, so _cross_batch need not read them all."""
    return _cands(c, others, metas, _dctx(others, metas))


_CRM_IX = {"rows": None, "ix": None}
_CRM_IXL = threading.Lock()


def _crm_index(rows):
    """One mctrade_sync.Index per contacts list object (the list is cached by crm_source until the file changes)."""
    with _CRM_IXL:
        if _CRM_IX["rows"] is not rows:
            _CRM_IX.update(rows=rows, ix=mctrade_sync.Index(rows))
        return _CRM_IX["ix"]


def _updates_on(others):
    """The admin setting 'update existing MC Trade contact': read once per request, not once per listed card."""
    memo = getattr(others, "memo", {})
    if "updates" not in memo:
        memo["updates"] = auth.get_setting("mctrade_updates_enabled") == "1"
    return memo["updates"]


def _crm_part(c, m, others):
    """The MC Trade half of dupes(): the contacts this card may be, the contact an update would go to first, and what the
    export does with it as things stand (exporting.crm_state; nothing to decide for practice contacts)."""
    rows, sample = crm_source.rows_for_hints()
    crm = [d | {"sample": sample} for d in _exporting.crm_hits(c["fields"], rows, sample)]
    if business_only(c["fields"]):
        crm = []  # never imported, so "update or add as new?" is no question
    on = _updates_on(others)
    out = {"crm": crm, "updates_enabled": on, "crm_state": "", "crm_chosen": m.get("crm_action") or ""}
    out["crm_sure"], out["crm_same"] = None, False
    if crm and not sample:
        out["crm_state"], out["crm_chosen"], out["crm_sure"], out["crm_same"] = _exporting.crm_state(
            c, m, rows, crm, on
        )
        crm.sort(key=lambda d: str(d["profile_id"]) != out["crm_sure"])
    return out


def _crm_reason(c, d):
    """The queue's line about a contact, in step with what the MC Trade file does (d["crm_state"])."""
    x, chose, real = d["crm"][0], d["crm_chosen"], not d["crm"][0]["sample"]
    maybe = f"May already be in MC Trade: {x['name']}"
    if real and d["crm_state"] == "same":
        t = f"Already in MC Trade: {x['name']}. The MC Trade file leaves this card out"
        t += " until you choose to update them." if d["updates_enabled"] and not chose else "."
    elif real and d["crm_state"] == "ask":
        t = f"{maybe}. The MC Trade file leaves this card out" + ("." if chose else " until you say who it is.")
    elif not d["crm_action"]:
        t = maybe
    elif not real and "email exact" in x["why"]:  # newcomer r8 N6: still a match after 'add as new'
        # round 9 (newcomer r9 N1): say what the export really does with SAMPLE data
        t = f"{maybe} (same email; practice contacts only). The export lists it under To check."
    elif c["status"] == "pending" and chose:
        did = "update that contact" if chose == "update_existing" else "add as new"
        t = f"Similar to MC Trade contact {x['name']} (you chose: {did})"
    elif c["status"] == "pending":
        t = maybe
    else:
        return []
    return [{"code": "dup_crm", "text": t} | ({"field": "emails"} if "email exact" in x["why"] else {})]


def dupes(c, others, metas):
    f = c["fields"]
    m = metas.get(c["id"]) or {}
    part = _crm_part(c, m, others)
    ctx = _dctx(others, metas)
    # the card's OWN meta is part of the key: approval_check() changes it in place (kept_apart) before asking again
    ck = (
        c["id"],
        c["status"]
        == "rejected",  # all _dupes() asks of the status: 'pending' and 'would be approved' share one answer
        json.dumps(f, sort_keys=True, default=str),
        json.dumps([m.get(k_) for k_ in _DK], default=str),
    )
    if ck in ctx["res"]:
        r = copy.deepcopy(ctx["res"][ck])
        return r | part | {"meta": m}
    r = _dupes(c, _cands(c, others, metas, ctx), metas, part["crm"])
    ctx["res"][ck] = copy.deepcopy({k_: v for k_, v in r.items() if k_ not in ("crm", "meta")})
    return r | part


def _dupes(c, others, metas, crm):
    f = c["fields"]
    m = metas.get(c["id"]) or {}
    # round 14 (reviewer r12): a rejected card keeps its look-alike hints, incl. rejected ones
    rej = c["status"] == "rejected"
    _gone = lambda o: (
        (metas.get(o["id"]) or {}).get("archived")
        or str((metas.get(o["id"]) or {}).get("dup_resolution") or "").startswith("merged_into")
    )
    # round 15 (reviewer r14): a pending card still shows rejected look-alikes as hints (never blocking). Before, bulk-rejecting
    # one twin dropped "May be the same person as #N" from the other card.
    rows = [_as_row(o) for o in others if o["id"] != c["id"] and not _gone(o)]
    # round 7 (coordinator r1 #3): a very similar name + the same company counts too (the email/phone may be misread or missing)
    q = [
        d | {"card_id": int(d["profile_id"].split(":")[1])}
        for d in mctrade_sync.match(f, rows, near_names=True)
        if d["score"] >= 0.5
        or (
            d["score"] >= 0.39
            and any(w.startswith("name~") and float(w[5:]) >= 0.9 for w in d["why"])
            and any(w.startswith("org~") and float(w[4:]) >= 0.85 for w in d["why"])
        )
        or _name_plus(d, f, rows)
    ]
    # round 10 (newcomer r9): ONE look-alike source. Approved cards in other batches with the same email/phone (what the
    # approve warning and the READ-ME use) are always in this list too.
    for x in _cross_batch(c, f, others, metas):
        hit = next((d for d in q if d["card_id"] == x["card_id"]), None)
        if hit:
            hit["why"] = hit["why"] + [w for w in x["why"] if w not in hit["why"] and w != "same photo"]
        elif {"same email", "same phone"} & set(x["why"]):
            o = next(o for o in others if o["id"] == x["card_id"])
            of = o["fields"]
            q.append(
                {
                    "card_id": x["card_id"],
                    "profile_id": f"card:{x['card_id']}",
                    "name": f"{of.get('first_name', '')} {of.get('last_name', '')}".strip(),
                    "organization": of.get("company", ""),
                    "score": 0.5,
                    "why": list(x["why"]),
                }
            )
    h = m.get("sha256")
    if h:
        same = [
            o["id"]
            for o in others
            if o["id"] != c["id"] and (metas.get(o["id"]) or {}).get("sha256") == h and not _gone(o)
        ]
        for sid in same:
            hit = next((d for d in q if d["card_id"] == sid), None)
            if hit and "same photo" not in hit["why"]:
                hit["why"] = ["same photo"] + hit["why"]  # 'already scanned' and review name the same card
            if not hit:
                q.insert(
                    0,
                    {
                        "card_id": sid,
                        "profile_id": f"card:{sid}",
                        "name": "",
                        "organization": "",
                        "score": 1.0,
                        "why": ["same photo"],
                    },
                )
    # one order everywhere (newcomer r7 F4)
    q.sort(key=lambda d: ("same photo" not in d["why"], -d["score"], d["card_id"]))
    res = m.get("dup_resolution")
    # round 14: a rejected card keeps its look-alikes as hints (never blocking, see below) so it does not read "Looks good"
    _sc = scanners([c["id"]] + [x["card_id"] for x in q]) if q else {}
    for x in q:
        o = next((o for o in others if o["id"] == x["card_id"]), None)
        x["same_user"] = bool(_sc.get(c["id"])) and _sc.get(c["id"]) == _sc.get(x["card_id"])
        x["match"] = match_score(x)
        x["strong"] = is_true_duplicate(x, m, metas.get(x["card_id"]) or {}, f, (o or {}).get("fields"))
        x["kept_apart"] = (not x["strong"]) and (
            x["card_id"] in _kept(m)
            or c["id"] in _kept(metas.get(x["card_id"]) or {})
            or (res == "keep_both" and not _kept(m))
        )  # legacy all-matches choice
        if o:
            x["other_status"] = o["status"]
        om = metas.get(x["card_id"]) or {}
        x["same_batch"] = bool(m.get("batch")) and m.get("batch") == om.get("batch")
        other_rej = (o or {}).get("status") == "rejected"
        x["blocking"] = (x["strong"] or x["same_batch"]) and not rej and not other_rej  # a rejected twin only warns
        # v0.4.3 #8: Same (merge) toward your own OLDER batch only on a strong match (same photo, email or phone)
        # v0.4.5 #3: Same (merge) only inside the current batch. Never into a rejected card: a merge rejects this one, so
        # the good rescan of a rejected photo would be lost with it
        x["can_same"] = x["same_user"] and x["same_batch"] and not other_rej  # and the batch is yours: card_route
    open_q = [x for x in q if not x["kept_apart"]]
    return {
        "crm": crm,
        "queue": q,
        "open": open_q,
        "unresolved_queue": any(x["blocking"] for x in open_q),
        "lookalikes_elsewhere": [x["card_id"] for x in open_q if not x["blocking"]],
        "resolution": res,
        "crm_action": m.get("crm_action"),
        "meta": m,
    }


def _name_plus(d, f, rows):
    """Round 10 (coordinator r3 1): with no company, a very similar name (>= 0.9) plus the same phone, or plus a similar
    email (>= 0.8, e.g. jsmith@ vs j.smith@ or a misread letter), is enough to flag a look-alike."""
    ns = next((float(w[5:]) for w in d["why"] if w.startswith("name~")), 0.0)
    if ns < 0.9:
        return False
    if re.search(r"\d", f"{f.get('first_name', '')}{f.get('last_name', '')}{d.get('name', '')}"):
        return False  # numbered test names ("Test1 Person1"), not people
    if "phone exact" in d["why"]:
        return True
    r = next((r for r in rows if r["profile_id"] == d["profile_id"]), None)
    # round 11 (coordinator r4 #1, the Farid pair): a truncated or partly misread phone still ties them when the last 7
    # digits agree ("555-0165" vs "(330) 555-0165")
    op = _digits((r or {}).get("phone") or "")
    if len(op) >= 7 and any(
        len(_digits(p_.get("number") or "")) >= 7 and _digits(p_.get("number") or "")[-7:] == op[-7:]
        for p_ in f.get("phones") or []
    ):
        return True
    import difflib

    sim = lambda x, y: difflib.SequenceMatcher(None, x, y).ratio()
    r = r or {}
    # round 12 (coordinator r4 #1): the name plus ANY other field that agrees: any phone (last 7 digits), any email,
    # the website or the street address, each allowing for a misread character or a lost dot/space
    ops = {_digits(x)[-7:] for x in r.get("phones") or [r.get("phone") or ""] if len(_digits(x)) >= 7}
    if ops & {
        _digits(p_.get("number") or "")[-7:]
        for p_ in f.get("phones") or []
        if len(_digits(p_.get("number") or "")) >= 7
    }:
        return True
    key = lambda x: re.sub(r"[^a-z0-9@]", "", (x or "").lower())
    oes = [key(e) for e in (r.get("emails") or [r.get("email") or ""]) if e]
    if any(sim(key(e), oe) >= 0.8 for e in f.get("emails") or [] if e for oe in oes):
        return True
    site = lambda x: re.sub(r"^(https?)?(www)?", "", key(x))
    if (
        f.get("website")
        and r.get("website")
        and len(site(f["website"])) >= 6
        and sim(site(f["website"]), site(r["website"])) >= 0.85
    ):
        return True
    street = lambda x: key((x or "").split(",")[0])[:24]
    if (
        f.get("address")
        and r.get("address")
        and len(street(f["address"])) >= 8
        and sim(street(f["address"]), street(r["address"])) >= 0.85
    ):
        return True
    return False


def scanners(ids):
    """v0.4.1 #2: who scanned each card (initials of its first 'scanned' history row)."""
    ids = [int(i) for i in ids]
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    return {
        r[0]: r[1]
        for r in db().execute(
            f"""SELECT h.card_id, h.reviewer FROM card_history h WHERE h.action='scanned' AND h.card_id IN ({q})
        AND h.id=(SELECT MIN(h2.id) FROM card_history h2 WHERE h2.card_id=h.card_id AND h2.action='scanned')""",
            ids,
        )
    }


def match_score(x):
    """v0.4.1 #2: how alike two cards are, from name, email and phone (0..3). Used to pick the 'Same person?' card."""
    why = x.get("why") or []
    nm = max([float(w[5:]) for w in why if w.startswith("name~")] + [1.0 if "name exact" in why else 0.0])
    return round(
        nm
        + (1.0 if ("email exact" in why or "same email" in why) else 0.0)
        + (1.0 if ("phone exact" in why or "same phone" in why) else 0.0)
        + (1.0 if "same photo" in why else 0.0),
        3,
    )


def _batch_of(cid):
    return (meta(cid) or {}).get("batch")


def merge_refusal(c, f2, tgt, user=None):
    """v0.4.1 #2: a merge needs the target in this card's look-alike list and both cards scanned by the same person."""
    cs_, metas_ = _active()
    ids = {x["card_id"] for f_ in (c["fields"], f2) for x in dupes(c | {"fields": f_}, cs_, metas_)["queue"]}
    if tgt["id"] not in ids:
        return {
            "error": f"Card #{tgt['id']} doesn't look like this card, so it can't be merged into.",
            "need": "merge_unrelated",
        }
    # v0.4.5 #3 (shared qa-admin login merged into #516): whoever is signed in, the target must be in THIS card's batch
    if _batch_of(tgt["id"]) != _batch_of(c["id"]) or not _batch_of(c["id"]):
        return {
            "error": f"Card #{tgt['id']} is in another batch, so it can't be merged into. Use Different.",
            "need": "merge_other_batch",
        }
    # v0.4.4 #1 (data-manager REGRESSION: merged into another tester's #516): the target's batch must be YOURS, by user id.
    # Initials alone matched two different people. Applies to admins too: a merge edits the target card.
    if user is not None:
        for cid_ in (tgt["id"], c["id"]):
            oid = batch_owner_id(_batch_of(cid_))
            if oid and oid != user.get("id"):
                return {
                    "error": f"Card #{cid_} is in someone else's batch, so it can't be merged. Use Different.",
                    "need": "merge_other_user",
                }
            if not oid and _batch_of(cid_) and cid_ == tgt["id"]:
                return {
                    "error": f"Card #{tgt['id']} has no known owner, so it can't be merged into. Use Different.",
                    "need": "merge_other_user",
                }
    sc = scanners([c["id"], tgt["id"]])
    # v0.4.2 #11 (skeptic L2): two cards with NO scan record are not "the same scanner" (None == None)
    if not sc.get(c["id"]) or sc.get(c["id"]) != sc.get(tgt["id"]):
        return {
            "error": f"Card #{tgt['id']} was scanned by someone else. Use Different, or ask them.",
            "need": "merge_other_user",
        }
    if tgt["status"] == "rejected":
        return {
            "error": f"Card #{tgt['id']} was rejected. Approve this one, or move #{tgt['id']} back to pending first.",
            "need": "merge_rejected",
        }
    hit = next(
        (
            x
            for f_ in (c["fields"], f2)
            for x in dupes(c | {"fields": f_}, cs_, metas_)["queue"]
            if x["card_id"] == tgt["id"] and x.get("can_same")
        ),
        None,
    )
    if not hit:  # v0.4.3 #8
        return {
            "error": f"Card #{tgt['id']} is in an older batch and only looks similar. Use Different, or fix this card by hand.",
            "need": "merge_weak",
        }
    return None


def _kept(m):
    try:
        return set(json.loads(m.get("kept_apart") or "[]"))
    except Exception:
        return set()


def is_true_duplicate(x, m, om, f, of=None):
    """Same batch and the same photo, or the same email/phone under the same (or a very similar) name: almost certainly the
    same card scanned twice. These can't be cleared with 'keep both'; merge or reject one of them.
    Two clearly different names are two people: colleagues hand over cards with one office mailbox (info@ ...) or phone, and
    merging or rejecting either would lose a contact. They stay a look-alike, so somebody still has to say 'Different'.
    of: the other card's fields."""
    same_batch = bool(m.get("batch")) and m.get("batch") == om.get("batch")
    why = x.get("why", [])
    if "same photo" in why:
        return same_batch  # a deliberate "Scan it anyway" in another batch can be kept apart
    if not same_batch or not any(w in ("email exact", "phone exact") for w in why):
        return False
    if business_only(f) or business_only(of):
        # here an empty name is no missing one: the same card is the same business, not a colleague's card or another shop
        return _nm(f) == _nm(of) and any(w.startswith("org~") and float(w[4:]) >= 0.85 for w in why)
    # 'name~' is mctrade_sync.match's own "similar name"; a card read without a name can't show that it is somebody else
    return any(w.startswith("name~") for w in why) or not _nm(f) or not (x.get("name") or "").strip()


WHY = {
    "email exact": "same email",
    "phone exact": "same phone",
    "same photo": "same photo uploaded",
    "nickname": "same last name, another form of the first name",
}


def _why_text(w):
    if w in WHY:
        return WHY[w]
    if w.startswith("name"):
        return "similar name"
    if w.startswith("org"):
        return "similar company"
    return w


def _why(ws):  # round 16 (reviewer r15 #4): each reason once ('same email, same phone', never twice)
    return ", ".join(dict.fromkeys(_why_text(w) for w in ws or []))


LABEL = {
    "name": "Name",
    "title": "Job title",
    "company": "Company",
    "emails": "Email",
    "phones": "Phone",
    "website": "Website",
    "address": "Address",
    "department": "Department",
    "other_address": "Other address",
    "first_name": "First name",
    "last_name": "Last name",
    "no_person": "Business only",
    "credentials": "Credentials",
    "social": "Social profiles",
    "note": "Note",
}


def _ids10(ids, n=10):
    """Round 17 (reviewer/newcomer r16): every look-alike id list shows the first 10, then '…and N more'."""
    ids = list(ids)
    t = ", ".join(f"#{i}" for i in ids[:n])
    return t + (f" …and {len(ids) - n} more" if len(ids) > n else "")


CHECKS_MAX = 5000


def _field_checks(f, cards=None, text=None):
    """The checks shown next to a card. They depend on its values and the text read (text) alone, and working them out again
    was most of the time of every list. So the answers are kept (next to the shared copy of the cards, _ROWS) per exact
    values: any edit, confirmation or AI change is other values and is checked afresh. Only for showing: a save, an
    approval and an export run the checks themselves."""
    kept = getattr(cards, "checks", {})  # a plain list: nothing is kept
    k = hashlib.sha1(json.dumps([f, text], default=str).encode()).digest()
    r = kept.get(k)
    if r is None:
        from . import consistency, plausibility

        r = {"errors": validate(f), "consistency": consistency.check(copy.deepcopy(f))[1], "hard": hard_errors(f)}
        r["several"] = consistency.several_cards(f, text)
        failed = "card" in r["hard"]
        try:
            r["confirmed"] = set(valid_confirmations(f))
            r["hints"] = plausibility.check(json.loads(json.dumps(f)))
        except Exception:
            r["hints"], failed = [], True
        if len(kept) >= CHECKS_MAX:
            kept.clear()
        if not failed:  # a check that failed is tried again the next time
            kept[k] = r
    return r


def _several(found, f, src):
    """What shows that this photo holds more than one card, or None (found: consistency.several_cards). A person who edited
    or confirmed the email (without one: the website or the address) has looked at the photo and settled it."""
    return found[0] if found and not (_done_fields(src) | set(valid_confirmations(f))) & set(found[1]) else None


PHOTO_NOTES = {  # f["photo"]["note"] (app/ocr.py): advice, it never blocks anything
    "blurred": "This photo looks blurred. Take it again if you still have the card.",
    "small": "The text on this photo is very small. Take it again from closer if you still have the card.",
    "empty": "Hardly any text could be read on this photo. Take it again if you still have the card.",
}


def attention(c, d, cards=None, names=None):
    f = c["fields"]
    r = []
    chk = _field_checks(f, cards, c.get("raw_text"))
    v = chk["errors"]
    for k, msg in v.items():
        r.append({"code": "invalid", "field": k, "text": msg})
    # round 21 (datamanager/part-timer r20): hard problems are in To check as soon as the card opens, not only at Approve
    hard = {k: m_ for k, m_ in chk["hard"].items() if k not in v and not (k == "name" and "name" in v)}
    for k, msg in hard.items():
        r.append({"code": "hard", "field": "first_name" if k == "name" else k, "text": "Blocks approval: " + msg})
    hard_f = {"first_name" if k == "name" else k for k in hard} | set(v)
    try:
        _src = json.loads((d.get("meta") or {}).get("field_sources") or "{}")
    except Exception:
        _src = {}
    if several := _several(chk["several"], f, _src):
        r.append(
            {
                "code": "several",
                "field": None,
                "text": f"This photo seems to hold more than one card: it shows {several}. "
                "Scan each card on its own, then reject this one. If it really is one card, check it against the photo "
                "and approve it here.",
            }
        )
    note = PHOTO_NOTES.get((f.get("photo") or {}).get("note"))
    if note and c["status"] == "pending":  # once a person has decided, a new photo is no longer the question
        r.append({"code": "photo", "field": None, "text": note})
    # round 22: ONE line for 'hard to read' and 'missing' (they used to be several lines)
    lows_ = [k for k in low_fields(f, _src) if k not in v and k not in hard_f]
    # round 13 (reviewer r11): decided cards keep their checks and hints (a rejected card no longer turns "Looks good")
    # re-checked live, so a fix by the reviewer clears it
    for fl in chk["consistency"]:
        r.append({"code": "consistency", "field": fl["fields"][0], "text": fl["text"]})
    try:
        for sg in chk["hints"]:
            if sg.get("field") in hard_f:
                continue  # round 21: never 'Suggestion' AND 'blocks' for one value
            if sg.get("field") in chk["confirmed"]:
                continue  # round 24 (coordinator r23): a confirmed value gets no second note
            if sg.get("field") in {x_.get("field") for x_ in r if x_.get("code") == "hint"}:
                continue  # round 24 (newcomer r23 'CoffeeCo' twice): one note per field
            r.append(
                {
                    "code": "hint",
                    "field": sg.get("field"),
                    "text": "Suggestion: " + (sg.get("text") or ""),
                    "suggestion": sg.get("suggestion"),
                }
            )
    except Exception:
        pass
    # the AI's reading differs in a way that matters, or on a field marked Check: say what it read, so the reviewer can compare
    from . import merge

    other = _ai_other(f, _src, d.get("meta") or {})
    for k, x in other.items():
        if x and (k in lows_ or k in merge.disputed(f, other)):
            x = ", ".join(x) if isinstance(x, list) else x
            r.append(
                {"code": "hint", "field": k, "text": f"Suggestion: the AI read “{x}” for {LABEL[k]}. Check the photo."}
            )
    # round 7 (coordinator r1 #4): 'Looks good' needs company, email and website
    miss = [
        LABEL[k]
        for k in ("company", "emails", "website")
        if not (f.get(k) if k != "emails" else [e for e in f.get("emails") or [] if e])
    ]
    if not [p_ for p_ in f.get("phones") or [] if (p_.get("number") or "").strip()]:
        miss.append(LABEL.get("phones", "Phone"))  # round 14 (coordinator r6 #5)
    parts_ = ([f"Hard to read: {', '.join(LABEL.get(k, k) for k in lows_)}"] if lows_ else []) + (
        ["Missing: " + ", ".join(miss)] if miss else []
    )
    if parts_:
        if lows_:
            first_ = lows_[0]
        elif "Company" in miss:
            first_ = "company"
        elif "Email" in miss:
            first_ = "emails"
        else:
            first_ = "website"
        r.append(
            {
                "code": "low" if lows_ else "missing",
                "field": first_,
                "fields": lows_,
                "text": " · ".join(parts_) + ". Check the photo.",
            }
        )  # round 23: shorter
    t_ = str(f.get("title") or "").strip()  # round 22: a job title that stops mid-phrase ('Director of', 'Sales &')
    if t_ and "title" not in hard_f and re.search(r"(?:[&,/+-]|\b(?:of|and|for|the|to|in|at|&amp))$", t_, re.I):
        r.append(
            {"code": "hint", "field": "title", "text": f"Suggestion: Job title “{t_}” looks cut off. Check the photo."}
        )
    if d["unresolved_queue"]:
        r.append(
            {
                "code": "dup_queue",
                "text": "May be the same person as card " + _ids10(x["card_id"] for x in d["open"] if x["blocking"]),
            }
        )
    # round 11 (reviewer r10 blocker 2): 'Looks good' never shows while a card has ANY open look-alike or MC Trade match
    # round 17 (reviewer r16 NO-GO #1): a same-batch look-alike that no longer blocks (it, or this card, was rejected) gets
    # its OWN line. Before, it shared one 5-id list with the other-batch look-alikes and was cut off when a person had been
    # scanned in many earlier batches, so after a bulk reject the in-batch twin vanished from the queue and "Why...".
    decided = d.get("resolution") == "keep_both"  # round 21: 'Different person' silences every duplicate line
    nb = [] if decided else [x for x in d["open"] if not x["blocking"]]
    sb_ = [x for x in nb if x.get("same_batch")]
    if sb_:
        rj = all(x.get("other_status") == "rejected" for x in sb_)
        r.append(
            {
                "code": "dup_other",
                "text": "May be the same person as card "
                + _ids10(x["card_id"] for x in sb_)
                + (" (rejected, this batch)" if rj else " (this batch)")
                + (": a hint only, it doesn't block" if c["status"] != "rejected" else ""),
            }
        )
    ob_ = [x for x in nb if not x.get("same_batch")]
    # v0.4.6 #1: other people's cards, as a count
    hid_ = [] if decided else [x for x in d.get("_hidden") or [] if not x.get("kept_apart")]
    # round 21: short; the Seen-before box has the details
    if not d["unresolved_queue"] and (ob_ or hid_) and c["status"] == "pending":
        # v0.4.6 #6 (newcomer): only when the company or email is the same; a similar name alone stays in the look-alike box
        if any(_same_co_or_email(x) for x in ob_ + hid_):
            r.append(
                {"code": "dup_other", "text": f"Seen before: similar to {plural(len(ob_) + len(hid_), 'other card')}"}
            )
        ob_ = []
        hid_ = []
    if hid_ and not d["unresolved_queue"]:
        r.append({"code": "dup_other", "text": f"Looks like {plural(len(hid_), 'card')} {_ob(len(hid_))}"})
    # only a decided card gets here: a pending card's other-batch look-alikes were summed up above
    if not d["unresolved_queue"] and ob_:
        rej_all = all(x.get("other_status") == "rejected" for x in ob_)
        tag = ", ".join(t for t in ("rejected" if rej_all else "", "another batch") if t)
        # round 22 (part-timer r21): a decided card shows a count, not 28 card numbers
        if len(ob_) > 3:
            r.append({"code": "dup_other", "text": f"Looks like {plural(len(ob_), 'other card')} ({tag})"})
        else:
            tail = ": a hint only, it doesn't block" if rej_all and c["status"] != "rejected" else ""
            r.append(
                {
                    "code": "dup_other",
                    "text": ("May be the same person as card " if rej_all else "Looks like card ")
                    + _ids10(x["card_id"] for x in ob_)
                    + f" ({tag})"
                    + tail,
                }
            )
    if d["crm"]:
        r.extend(_crm_reason(c, d))
    m = d.get("meta") or {}
    if m.get("ai_rejected"):  # reviewer r8: 'Keep current' over an AI suggestion is not 'Looks good'
        # round 16 (coordinator r15 #3): a field the person has since set to the AI's value themselves is no longer "kept"
        _n = lambda v: (
            re.sub(r"\s+", " ", json.dumps(v, sort_keys=True) if not isinstance(v, str) else v).strip().lower()
        )
        try:
            rj = [LABEL.get(k, k) for k, v in json.loads(m["ai_rejected"] or "{}").items() if _n(f.get(k)) != _n(v)]
        except Exception:
            rj = []
        if rj:
            r.append(
                {
                    "code": "ai_overridden",
                    "field": None,
                    "text": "AI suggested a different "
                    + ", ".join(rj)
                    + " (you kept the current value): check against the photo",
                }
            )
    if c["status"] == "approved" and m.get("override"):
        r.append({"code": "override", "text": "Approved anyway: " + (_ov(m).get("reason") or "")})
    if m.get("reexport") and c["id"] in sent_ids():
        r.append({"code": "reexport", "text": EDITED_AFTER})
    # round 15 (reviewer r14): each reason once (duplicate reasons used to repeat themselves)
    seen_t, uniq = set(), []
    for x in r:
        t = x.get("text") or ""
        if t in seen_t:
            continue
        seen_t.add(t)
        uniq.append(x)
    r = uniq
    # round 15 (mctrade r14 M1): same first+last as another approved card or an MC Trade contact (review hint)
    nm = _nm(f)
    if nm and " " in nm and c["status"] in ("pending", "approved"):
        _la = {x["card_id"] for x in d.get("queue") or []}
        hidden_ = {y["card_id"] for y in d.get("_hidden") or []}
        pool = names.get(nm) if names is not None else [x for x in (cards or []) if _nm(x.get("fields")) == nm]
        twins = [
            x
            for x in (pool or [])
            if x["id"] != c["id"] and x["id"] not in _la and x["id"] not in hidden_ and x["status"] != "rejected"
        ]
        vis_ = d.get("_vis")  # v0.4.6 #1: a reviewer gets a count for other people's cards
        tv = [x for x in twins if vis_ is None or x["id"] in vis_]
        th = len(twins) - len(tv)
        if twins:
            who = []
            if tv:
                who.append("card " + ", ".join("#" + str(x["id"]) for x in tv[:5]))
            if th:
                who.append(plural(th, "card") + " " + _ob(th))
            r.append(
                {
                    "code": "same_name",
                    "field": "name",
                    "text": "Same first and last name as "
                    + ", ".join(who)
                    + ": MC Trade may merge them. Check they are different people.",
                }
            )
    return r


def _same_co_or_email(x):
    w = x.get("why") or []
    return any(
        y in ("email exact", "same email", "org exact") or (y.startswith("org~") and float(y[4:] or 0) >= 0.85)
        for y in w
    )


def _ov(m):
    try:
        return json.loads(m.get("override") or "{}")
    except Exception:
        return {}


class _Loaded(list):
    """The cards of one request, newest first (_active). sig: fingerprint of the data they come from (_dctx). checks: see
    _field_checks. memo: answers that hold for the whole request."""

    def __init__(self, cards, rows):
        super().__init__(cards)
        self.sig = rows["sig"]
        self.checks = rows["checks"]
        self.memo = {}


# Every list, open card, save and export reads both tables whole. sqlite3 gives up Python's lock at each row, so requests
# of several people fought over it row by row (five people: ten times the work each), and each decoded every card again.
# Now one decoded copy is shared. It is used only while SQLite's data_version says that no other connection has committed
# since it was read; the connection asked never writes, so a change by any path (this app, a script, a restored file)
# is seen by the next read.
_ROWS = {"key": None, "conn": None, "ver": None, "data": None}
_ROWSL = threading.Lock()


def _read_rows(c, old=None):
    """Both tables as connection c sees them. A card whose stored text is still that of `old` keeps its decoded fields."""
    was = old["text"] if old else {}
    metas = {r["card_id"]: dict(r) for r in c.execute("SELECT * FROM card_meta").fetchall()}
    cards, text, sig = [], {}, hashlib.sha1()
    for r in c.execute("SELECT * FROM cards ORDER BY id DESC").fetchall():
        d = dict(r)
        t = d["fields"]
        had = was.get(d["id"])
        d["fields"] = had[1] if had and had[0] == t else store.fields_of(t)
        text[d["id"]] = (t, d["fields"])
        m = metas.get(d["id"]) or {}
        if not m.get("archived"):
            sig.update(repr((d["id"], d["status"], t, [m.get(k) for k in _DK])).encode())
        cards.append(d)
    checks = old["checks"] if old else {}  # forget_cards() drops these too, also for a request that still runs
    return {"cards": cards, "metas": metas, "text": text, "sig": sig.hexdigest(), "checks": checks}


def _rows():
    c = db()
    # inside a transaction that has changed something, only its own connection sees those changes
    changed = c.in_transaction and not (isinstance(c, store._TxConn) and c.total_changes == 0)
    key = None if changed else store._ident(store.DB)
    if key is None:
        return _read_rows(c, _ROWS["data"])
    with _ROWSL:  # one reads, the others wait for its copy
        if _ROWS["key"] != key:  # first use, or another file
            if _ROWS["conn"] is not None:
                _ROWS["conn"].close()
            _ROWS.update(key=None, conn=None, ver=None, data=None)
            _ROWS.update(conn=store.connect(any_thread=True), key=key)
        s = _ROWS["conn"]
        if _ROWS["data"] is None or s.execute("PRAGMA data_version").fetchone()[0] != _ROWS["ver"]:
            s.execute("BEGIN")  # the version and both tables from one moment
            try:
                ver = s.execute("PRAGMA data_version").fetchone()[0]
                _ROWS.update(data=_read_rows(s, _ROWS["data"]), ver=ver)
            finally:
                s.rollback()
        return _ROWS["data"]


def _active(include_archived=False):
    """(cards newest first, {card id: meta}). A request may set values on the cards, their fields and the metas it gets here
    (approval_check does); the lists and dicts INSIDE the fields are shared with other requests, so never change those."""
    d = _rows()
    metas = {i: dict(m) for i, m in d["metas"].items()}
    cards = (
        c | {"fields": dict(c["fields"])}
        for c in d["cards"]
        if include_archived or not (metas.get(c["id"]) or {}).get("archived")
    )
    return _Loaded(cards, d), metas


def _shown_conf(f, a, src=None):
    """Confidence shown in lists (part-timer r1: 90 % next to a blank name). Capped below 'high' while a required field is
    blank or a check/hint is open, so a high number never sits next to a problem."""
    v = f.get("overall_confidence")
    if v is None:
        return v
    # Round 9 (coordinator N2): the old cap returned a flat 0.55 for almost every card (nearly all have a hint or a
    # low field), so the list showed 55 % whatever the photo. Now the card's own read score is kept, held below the
    # "looks good" band (0.6) and lowered a little per open problem, so two cards with different reads show different numbers.
    probs = [x for x in a if x["code"] in ("invalid", "hint", "consistency", "low", "missing", "several")]
    if not (f.get("first_name") or "").strip() and not business_only(f):
        probs = probs + [{"code": "missing"}]
    if probs:
        # round 12 (coordinator r4 #7): min(v, 0.59) put every well-read card with one flag at exactly 56 %. The read score is
        # now SCALED into the band below "looks good" (so a clear card still shows higher than a blurred one), then lowered per problem
        return round(max(0.05, 0.6 * min(v, 0.99) - 0.03 * min(len(probs), 5)), 2)
    # round 20 (datamanager r19): the chip is about the CURRENT data. A card a person has edited or confirmed, with no
    # open problem left, is no longer "Unclear" because of the original photo read.
    if v < 0.6 and any(str(x).startswith(("edited", "confirmed")) for x in (src or {}).values()):
        return 0.8
    return v


def enrich(c, cards, metas, full=False, names=None, vis=None, viewer=None):
    """vis (v0.4.6 #1): the card ids the viewer may see (None = all). Look-alikes outside it are counts only.
    v0.4.7 #1: for a reviewer the look-alike panels, the merge list, 'exported before' and History name only cards of the
    card's OWN batch (the batch being reviewed). The reviewer's older batches count as 'another batch' too: shared logins
    own dozens of old batches, and those showed in full as "(someone else's card)"."""
    if vis is not None:
        vis = panel_vis(c, vis, metas, getattr(cards, "memo", None))
    d = dupes(c, cards, metas)
    if vis is not None:
        d = scope_dupes(d, vis)
        d["_vis"] = vis
    m = metas.get(c["id"]) or meta(c["id"])
    a = attention(c, d, cards, names)
    f = c["fields"]
    try:
        src = json.loads(m.get("field_sources") or "{}")
    except Exception:
        src = {}
    out = {
        "id": c["id"],
        "status": c["status"],
        "image": c["image"],
        "created": c["created"],
        "name": f"{f.get('first_name', '')} {f.get('last_name', '')}".strip(),
        "company": f.get("company", ""),
        "email": (f.get("emails") or [""])[0],
        "conf": _shown_conf(f, a, src),
        "reviewer": c.get("reviewer"),
        "attention": a,
        "needs_attention": bool(a)
        or bool(c["status"] == "pending" and (d.get("hidden_open") or [x for x in d["open"] if not x["blocking"]])),
        "version": card_version(c),
        "dup": bool(d["queue"] or d["crm"] or d.get("hidden_n")),
        "lookalikes_elsewhere": d["lookalikes_elsewhere"],
        "batch": m.get("batch"),
        "batch_label": m.get("batch_label"),
        "filename": m.get("filename"),
        "archived": bool(m.get("archived")),
        "exported": m.get("exported"),
        "qr": "qr" in src.values(),
        "image_deleted": m.get("image_deleted"),
        "ai_status": m.get("ai_status"),
        "ai_detail": calm_ai_detail(json.loads(m["ai_detail"])) if m.get("ai_detail") else None,
        "override": _ov(m) or None,
        "reexport": m.get("reexport"),
        "back_image": m.get("back_image"),
        "ai_progress": ai_progress(c["id"]) if m.get("ai_status") in ("queued", "checking") else None,
        "needs_admin": _na(m),
    }
    # round 23 (datamanager r22 M3): the chip never says OK on a blocked card
    out["blocked"] = c["status"] == "pending" and bool(_field_checks(f, cards, c.get("raw_text"))["hard"])
    if full:
        d = {k: v for k, v in d.items() if k not in ("meta", "_hidden", "_vis")}
        # v0.4.9 #5: 'Exported before' comes from the ONE 'Sent to MC Trade' record (MC Trade import files only): shown only
        # when this person (this card, or the same email / same name at the same company) was in an earlier import file, so
        # the next file leaves them out. The file is named only when it was the viewer's own export; otherwise the date only.
        out["exported_elsewhere"] = []
        if c["status"] in ("pending", "approved") and not business_only(f):  # that one goes in no next file
            from . import exporting as _ex

            try:
                p_ = _ex.prior_export(c, metas) or {}
            except Exception:
                p_ = {}
            # an approved card shows it only while a question is open that the next export would list as 'to decide'
            if p_.get("held") and (c["status"] == "pending" or p_["ask"]):
                ex_, own_ = p_["ex"], p_["own"]
                mid_ = c["id"] if own_ else next(iter(p_["cards"]), None)
                o_ = next((o for o in cards if o["id"] == mid_), None)
                of_ = (o_ or {}).get("fields", {})
                mine_ = bool(viewer and (ex_.get("user") or "") == viewer.get("username"))
                x_ = {
                    "card_id": mid_,
                    "name": f"{of_.get('first_name') or ''} {of_.get('last_name') or ''}".strip(),
                    "why": ["same person"],
                    "last_ts": ex_.get("ts"),
                    "last_file": ex_.get("file") if mine_ or viewer is None else None,
                    "times": 1,
                    # marked Different, and still left out: one name with one address is one person (exporting.prior_export)
                    "kept_apart": any(
                        i in _kept(m) or c["id"] in _kept(metas.get(i) or {}) for i in ([] if own_ else p_["cards"])
                    ),
                    "this_card": own_,
                    "ask": bool(p_["ask"]),  # 'Different' would let this card into the next file
                    "other_name": p_["kind"] == "ask",
                }
                if vis is not None and (
                    mid_ is None or mid_ not in vis or (metas.get(mid_) or {}).get("batch") != m.get("batch")
                ):
                    x_ = {
                        "hidden": True,
                        "times": 1,
                        "why": ["same person"],
                        "last_ts": ex_.get("ts"),
                        "last_file": x_["last_file"] if own_ else None,
                    } | {k: x_[k] for k in ("kept_apart", "this_card", "ask", "other_name")}
                out["exported_elsewhere"] = [x_]
        out["dup_decided"] = m.get("dup_resolution") == "keep_both"
        # v0.4.4 #3 (reviewer: page 34 vs History 12): the page counts what History logged
        out["kept_n"] = len(_kept(m))
        try:  # round 22: hard blocks + which of them 'This is correct' may confirm, so the card shows them (and the button) on open
            # the page hides admin-only ones (ADMIN_OVERRIDE) for reviewers; the server checks the role anyway
            hard_ = hard_errors(f)
            out |= {
                "hard": hard_,
                "overridable": [k for k in overridable(f) if k in hard_],
                "admin_override": list(ADMIN_OVERRIDE),
            }
            # round 23: confirmed values are marked on Review
            _cm = f.get("confirmed_meta") if isinstance(f.get("confirmed_meta"), dict) else {}
            out["confirmed"] = {
                k: {"by": _cm[k].get("by"), "reason": _cm[k].get("reason")} for k in valid_confirmations(f)
            }
        except Exception:
            pass
        out |= {
            "version": card_version(c),
            "card": c | {"fields": f | {"confidence": calibrated_conf(f)}},
            "dupes": d,
            "history": scrub_history(history(c["id"]), panel_vis(c, vis, metas)),
            "errors": validate(f),
            "low": _low_after_ai(
                f, src if c["status"] == "pending" else {k: v for k, v in src.items() if not str(v).startswith("ai")}, m
            ),
            "sources": src,
        }
        # approved in bulk: the export sends people here to check these fields, and above the marks of the AI are dropped
        out["low"] += [k for k in unseen_checks(c, out["history"]) if k not in out["low"]]
        for x in d["queue"]:
            o = store.get(x["card_id"])
            if o:
                x |= {
                    "name": f"{o['fields'].get('first_name', '')} {o['fields'].get('last_name', '')}".strip(),
                    "organization": o["fields"].get("company", ""),
                    "status": o["status"],
                    "why_text": _why(x["why"]),
                }
        for x in d["crm"]:
            x["why_text"] = _why(x["why"])
    return out


# ---------------------------------------------------------------- async scan jobs
SCAN_WORKERS = max(1, int(os.environ.get("SCAN_WORKERS", "1")))


def _person(j):
    """Whose upload this is: the user number (initials only for an upload stored by an older version)."""
    return j.get("who") if j.get("uid") is None else j["uid"]


class _ReadLine(ThreadPoolExecutor):
    """The reading line. People with photos waiting take turns, each person's photos in the order they came, so one large
    PDF no longer keeps everybody else waiting until its last card is read (audit 2026-10 C5; same idea as the AI line)."""

    def __init__(self, n):
        super().__init__(max_workers=n)
        self._line, self._turn, self._n, self._line_lock = [], {}, 0, threading.Lock()

    def submit(self, fn, jid, data, **kw):
        with self._line_lock:
            if not self._line:
                self._turn.clear()  # nobody is waiting: earlier turns no longer count
            who = _person(kw)
            # someone who joins later starts at the current turn, not at turn 1
            self._turn[who] = t = max(self._turn.get(who, 0), self._line[0][0] - 1 if self._line else 0) + 1
            self._n += 1
            heapq.heappush(self._line, (t, self._n, fn, jid, data, kw))
        return super().submit(self._next)

    def _next(self):
        with self._line_lock:
            _, _, fn, jid, data, kw = heapq.heappop(self._line)
        return fn(jid, data, **kw)


POOL = _ReadLine(SCAN_WORKERS)
# Caps how many photos are read (OCR) at the same time across ALL entry points (the /ui job pool, /api/scan, back-of-card),
# so a burst of uploads queues instead of multiplying RAM use.
SCAN_SEM = threading.BoundedSemaphore(SCAN_WORKERS)
OCR_CHILD = os.environ.get("OCR_CHILD", "1") == "1"  # round 21 (skeptic r20 M1): OCR runs in the capped reader child


def scan_limited(*a, **k):
    from . import pipeline

    with SCAN_SEM:
        if OCR_CHILD and not k.get("use_vlm") and isinstance(a[0], (bytes, bytearray)):
            return reader.run_ocr(
                bytes(a[0]),
                a[1] if len(a) > 1 else k.get("engine"),
                key=k.pop("key", None),
                vlm_result=k.get("vlm_result"),
            )
        k.pop("key", None)
        return pipeline.scan(*a, **k)


def _calm_read_error(ex):
    """Round 22: never show exception class names (e.g. 'ReaderError') to the user."""
    print("read error:", type(ex).__name__, str(ex)[:200], flush=True)
    # the card was read, but saving it failed (busy database, full disk)
    if isinstance(ex, (sqlite3.OperationalError, OSError)) and not isinstance(ex, FileNotFoundError):
        return "Couldn't save this card: the computer is busy or its disk is full. Nothing is wrong with the photo: try again."
    if isinstance(ex, reader.ReaderError) and str(ex) and str(ex) != reader.CALM:
        return str(ex)
    return "Couldn't read this page. Try again, or use a photo or a smaller PDF."


MEM_MIN_MB = int(os.environ.get("MEM_MIN_MB", "1000"))  # round 21 (skeptic r20): pause new reads below ~1 GB free


def mem_free_mb():
    from . import reader

    return reader.free_mb() or 10**6  # unknown: don't hold reads back


MEM_LONG_S = 900
# Windows and macOS (reader.SWAPS): a desktop computer can be short of memory all day (the AI helper keeps its model
# loaded), so a read is held back a minute at most, once per MEM_LONG_S, and then goes ahead. This check never worked
# there before 2026-12, and it must not stop a scanner that did read.
MEM_SWAP_WAIT_S = 60
_MEM_GO = {"until": 0.0}


def wait_for_memory(jid=None, max_s=None):
    """Hold a read while the computer is short of memory ('Waiting for memory…'), so the server and AI stay safe.
    Round 22 (skeptic r21 L4): never reads anyway after 15 min; it keeps waiting with a calm message (Windows and macOS:
    see MEM_SWAP_WAIT_S). With max_s (tests) it gives up (False) instead of reading."""
    from . import reader

    t0 = time.time()
    while mem_free_mb() < MEM_MIN_MB:
        if reader.STOPPING.is_set() or (max_s is not None and time.time() - t0 >= max_s):
            return False
        if reader.SWAPS:
            if time.time() - t0 >= MEM_SWAP_WAIT_S:
                _MEM_GO["until"] = time.time() + MEM_LONG_S
            if time.time() < _MEM_GO["until"]:
                break
        if jid:
            with JLOCK:
                j = JOBS.get(jid) or {}
                if j.get("state") == "cancelled":
                    return False
                j["waiting_memory"] = True
                if time.time() - t0 > MEM_LONG_S:
                    j["waiting_memory_msg"] = (
                        "Still waiting for free memory. Nothing is lost: this starts by itself, or Cancel it."
                    )
        reader.STOPPING.wait(2)
    if jid:
        with JLOCK:
            j = JOBS.get(jid) or {}
            j.pop("waiting_memory", None)
            j.pop("waiting_memory_msg", None)
    return True


JOBS, JLOCK = {}, threading.Lock()


def _trim_mem():
    """v0.4.4 #10 (memory 734 -> 1077 MB in 40 min): finished jobs were kept forever (each with its whole card), and freed
    image/OCR buffers stayed in glibc's per-thread arenas. Drop jobs finished over 2 h ago (their done record is on disk)
    and hand freed memory back to the system after each read."""
    cut = time.time() - 7200
    with JLOCK:
        for k in [k for k, j in JOBS.items() if j.get("finished") and j["finished"] < cut]:
            JOBS.pop(k, None)
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def forget_cards():
    """No copy of card details stays in memory (a delete on request, the memory guard); the next request reads them again."""
    with _ROWSL:
        _ROWS.update(ver=None, data=None)
    with _DCL:
        _DC["refs"] = {}
        _DC["ctx"] = None


def drop_caches():
    """The memory guard (app.main._mem_watch): forget the look-alike caches and hand freed memory back."""
    forget_cards()
    _trim_mem()


# audit 2026-10 F09: jobs from before a demo wipe; a worker still reading one never creates its card
DEAD_JOBS: set = set()


def reset_jobs():
    """Public demo wipe: every job (queued, reading, finished) belongs to the old generation. Running readers are stopped,
    queued work is cancelled, finished results lose their card data, and the AI queue is emptied."""
    with JLOCK:
        for jid, j in JOBS.items():
            DEAD_JOBS.add(jid)
            reader.stop(jid)
            JOBS[jid] = {
                "id": jid,
                "state": "cancelled",
                "batch": "",
                "file": "",
                "created": j.get("created"),
                "finished": time.time(),
            }
        CANCELLED_BATCH.clear()
    AI_WAIT.clear()
    try:
        while True:
            AI_Q.get_nowait()
    except _queue.Empty:
        pass
    with _BATCH_LOCK:
        BATCH_OWNER.clear()


CANCELLED_BATCH = {}  # (who, batch) -> time Cancel was pressed: an upload that lands just after it is not scanned (round 21)
MAX_BYTES = 25 * 1024 * 1024

# Only plain raster formats are decoded (no EPS/PDF/etc. plugins, which can shell out to external tools), and images above
# MAX_PIXELS are refused before decoding (decompression bombs: a small file that expands to gigabytes of pixels).
FORMATS = ["JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "MPO"]
MAX_PIXELS = 60_000_000  # ~60 MP: above any phone camera


def _check_image(data):
    import warnings
    from PIL import Image, ImageStat

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            im = Image.open(io.BytesIO(data), formats=FORMATS)
            if im.size[0] * im.size[1] > MAX_PIXELS:
                raise Image.DecompressionBombError("too many pixels")
            im.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return "This picture is far too large (too many pixels). Use a normal phone photo."
    except Exception:
        return "This file isn't a photo the scanner can open (use JPG, PNG, HEIC or PDF)."
    w, h = im.size
    if w < 200 or h < 100:
        return f"Photo is too small ({w}×{h} pixels). Take the picture closer to the card."
    g = im.convert("L")
    g.thumbnail((400, 400))
    if ImageStat.Stat(g).stddev[0] < 6:
        return "Photo looks blank (one solid colour). Please retake it."
    return None


QR_KEYS = (
    "first_name",
    "last_name",
    "title",
    "company",
    "department",
    "emails",
    "phones",
    "website",
    "address",
    "social",
)


class _Cancelled(Exception):
    pass


def _job_card(jid):
    """The card this upload already made, if any. The upload's number is saved with the card, in one step and only once, so an
    upload that is read again (after a crash, or by a second copy of the app) can't make a second card."""
    r = db().execute("SELECT card_id FROM card_meta WHERE job_id=?", (jid,)).fetchone()
    return r[0] if r else None


def ingest(data, engine, ext, jid=None, meta_kw=None, who=None, detail=None):
    """Image -> card using the shared pipeline (QR/vCard decode + OCR + parser). Returns (card_id, field_sources).
    who, detail: the card's 'scanned' history line, saved together with the card."""
    from . import formats, qr

    r = scan_limited(
        data,
        None if engine in (None, "", "auto", "standard", "tesseract") else engine,
        use_vlm=False,
        **({"key": jid} if jid else {}),
    )
    f = r["fields"]
    if turn := (f.get("photo") or {}).get("turn"):  # saved upright: the field boxes, the zoom and later AI reads fit it
        data, ext = formats.turned(data, turn), ".jpg"
    src = {}
    qrv = None
    if (f.get("sources") or {}).get("qr"):
        for t in qr.decode(data):
            qrv = qr.parse_vcard(t)
            if qrv:
                break
    for k in QR_KEYS:
        if f.get(k):
            src[k] = "qr" if qrv and qr.carries(qrv, f, k) else "ocr"
    # round 22 (newcomer r21 HIGH): Cancel is atomic: a job cancelled up to here makes no card; from here on ("saving") Cancel
    # leaves it alone. The database is written outside JLOCK (audit 2026-10 C6): while it is busy (up to 30 s) the upload
    # list, new uploads and Cancel used to wait too.
    with JLOCK:
        if jid and (jid in DEAD_JOBS or (JOBS.get(jid) or {}).get("state") == "cancelled"):
            raise _Cancelled()
        if jid and jid in JOBS:
            JOBS[jid]["saving"] = True
    # the photo is stored only now, and goes again if no card comes of it: a cancelled or failed read used to leave it in
    # uploads/, where nobody could see or delete it. An upload read again after a crash writes the same file again
    name = (hashlib.sha256(f"photo {jid}".encode()).hexdigest()[:32] if jid else uuid.uuid4().hex) + ext
    path = os.path.join(UP, name)
    try:
        with open(path, "wb") as fh:
            fh.write(data)
        with WRITE_LOCK, store.tx():  # the card, its batch, its upload number and its history line: all or nothing
            if jid and jid in DEAD_JOBS:
                raise _Cancelled()  # the public demo was wiped meanwhile
            cid = store.add(r["engine"], r["text"], f, name)
            set_meta(cid, field_sources=json.dumps(src), **(meta_kw or {}), **({"job_id": jid} if jid else {}))
            if who:
                log(cid, who, "scanned", None, "pending", (detail or {}) | {"qr": "qr" in src.values()})
    except BaseException:
        try:
            if not (jid and _job_card(jid)):  # never the photo of a card that is there
                os.remove(path)
        except (OSError, sqlite3.Error):
            pass
        with JLOCK:
            if jid and jid in JOBS:
                JOBS[jid]["saving"] = False
        raise
    with JLOCK:
        if jid and jid in JOBS:
            JOBS[jid]["card_id"] = cid
    return cid, src


def _run(jid, data, engine, ext, batch, label, fname, sha, who, skip_ai=False, uid=None):  # noqa: PLR0913
    _trim_mem()
    wait_for_memory(jid)
    with JLOCK:
        # round 19: cancelled while waiting in line; or the app is closing (the file stays in the inbox for the next start)
        if reader.STOPPING.is_set() or (JOBS.get(jid) or {}).get("state") != "queued":
            return
        JOBS[jid]["state"] = "reading"
        JOBS[jid]["started"] = time.time()
    final = None
    try:
        open(_inbox(jid, ".reading"), "w").close()  # still there at the next start = the app crashed on it
        cid = _job_card(jid)  # already there: the app stopped after saving the card, so only the rest is left to do
        if cid is None:
            if data is None:  # queued jobs keep only a file on disk, not the photo bytes in memory
                with open(_inbox(jid, ".bin"), "rb") as fh:
                    data = fh.read()
            cid = ingest(
                data,
                engine,
                ext,
                jid=jid,
                meta_kw={"batch": batch, "batch_label": label, "filename": fname, "sha256": sha},
                who=who,
                detail={"file": fname, "batch": label},
            )[0]
            data = None
        with JLOCK:
            if jid in JOBS:
                JOBS[jid]["card_id"] = cid
        bp = _inbox(jid, ".back")
        if os.path.isfile(bp) and not meta(cid).get("back_image"):  # phone mode: front + back sent together
            _run_back(cid, bp, who)
        if not store.get(cid):
            raise _Cancelled()  # deleted permanently meanwhile (drop_upload): nothing of it is kept or tried again
        if not meta(cid).get("ai_status"):
            if skip_ai:
                set_meta(
                    cid,
                    ai_status="skipped",
                    ai_detail=json.dumps({"note": f"AI check skipped at scan by {who} (Skip AI)"}),
                )
            else:
                maybe_ai_check(cid)
        cards, metas = _active()
        e = enrich(store.get(cid), cards, metas)
        final = {"state": "done", "card": e, "card_id": cid, "finished": time.time()}
    except Exception as ex:
        final = _run_failed(jid, ex)
    if final is None:  # the app is closing: the photo was not read, so it waits in line for the next start
        _inbox_clear(jid, (".reading",))
        with JLOCK:
            JOBS[jid]["state"] = "queued"
        return
    # the final state is published only after the done record is written and the inbox files (.reading included) are
    # gone, so nobody polling the job sees "done" while the reader still owns its files (flaky on Windows CI)
    with JLOCK:
        j = {"id": jid} | (JOBS.get(jid) or {}) | final  # it can have left the list while it was read
    _done_record(jid, j)
    if final["state"] == "error":
        _keep_failed(jid)
    else:
        _inbox_clear(jid)
    with JLOCK:
        j = JOBS.get(jid)
        if j is None:
            return
        if j["state"] == "cancelled":  # also in the last moment: no details of a deleted card in the list
            final = {"state": "cancelled", "finished": time.time()}
        j |= final


OTHER_BACK = "The back photo looks like a different person's card. Nothing was added."


def _run_back(cid, path, who):
    """The back photo sent with the front. The card itself is saved, so a back that can't be read is noted in its history;
    it doesn't turn the whole upload into a failure."""
    with open(path, "rb") as fh:
        data = fh.read()
    if _check_image(data):
        return
    try:
        r = attach_back(cid, data, ".jpg", who, confirm_other_person=False)
        # the answer of attach_back has both names in it: they don't belong in a history that outlives the two cards
        why = None if not isinstance(r, tuple) else OTHER_BACK if r[0].get("need") else r[0].get("error", "")
    except Exception as ex:
        if reader.STOPPING.is_set():
            raise
        why = _calm_read_error(ex)
    if why is not None and store.get(cid):
        log(cid, who, "back_skipped", detail={"why": why[:200]})


def _run_failed(jid, ex):
    """The job's final state after an error; None = the app is closing and the photo goes back in line."""
    with JLOCK:
        j = JOBS.get(jid) or {}
        stopped = j.get("state") == "cancelled" or isinstance(ex, _Cancelled)
        j["saving"] = True  # decided: too late for Cancel
    if stopped:
        return {"state": "cancelled", "finished": time.time()}
    if reader.STOPPING.is_set():
        return None
    try:
        cid = _job_card(jid)
    except Exception:
        cid = None
    if cid is not None:  # only something after the card failed (its AI check, the list): never "couldn't read this"
        print(f"scan job {jid}: card #{cid} is saved, but: {type(ex).__name__}: {str(ex)[:200]}", flush=True)
        return {"state": "done", "card_id": cid, "finished": time.time()}
    return {"state": "error", "error": _calm_read_error(ex), "finished": time.time()}


@router.post("/api/jobs")
async def create_job(
    request: Request,
    image: UploadFile = File(...),
    engine: str = Form("auto"),
    batch: str = Form(""),
    batch_label: str = Form(""),
    allow_duplicate: str = Form(""),
    skip_ai: str = Form(""),
):
    from starlette.concurrency import run_in_threadpool

    # when the request STARTED (app/bodylimit.py): FastAPI has read the whole photo before this line runs, which can take a
    # while on a slow Wi-Fi; Cancel stops what was on its way when it was pressed
    t0 = request.scope.get("gac_started") or time.time()
    data = await image.read()
    fname = image.filename or "photo"
    # its database work can wait for another writer: never on the event loop, or everyone's page stands still meanwhile
    batch = await run_in_threadpool(_upload_batch, batch, batch_label, request.state.user, t0)
    if isinstance(batch, Response):
        return batch
    return await enqueue_upload(
        data,
        fname,
        engine=engine,
        batch=batch,
        batch_label=batch_label,
        allow_duplicate=allow_duplicate,
        who=_who(request),
        t0=t0,
        skip_ai=skip_ai.strip().lower() in ("1", "true", "yes", "on"),
        uid=request.state.user.get("id"),
    )


def _upload_batch(batch, batch_label, u_, t0):
    """The batch a new upload of user u_ goes to (claimed for them), or the answer that refuses it."""
    if batch in ("__all__", "__none__", "all"):  # what the pages send for "every batch" and "no batch"
        return JSONResponse({"error": "This batch id is reserved. Start a new batch on Scan."}, 422)
    # v0.4.3 #8 (skeptic L2): no cards into another person's batch
    if batch and u_.get("role") != "admin" and not demo.enabled():
        # v0.4.4: checked BEFORE the label may reroute it, so both paths refuse the same way
        oid = batch_owner_id(batch)
        if oid is not None and oid != u_.get("id"):
            return JSONResponse(
                {
                    "error": "This batch belongs to someone else. Start your own batch on Scan.",
                    "need": "not_your_batch",
                },
                403,
            )
    # v0.4.7 #7 (mctrade-admin N6): a name with no batch id makes (or reuses) a batch
    if not batch and clean_batch_label(batch_label or ""):
        # v0.4.8 #12 (skeptic N7): your OWN batch with this name is reused (no "(2)" twin); otherwise a new one
        lb_ = clean_batch_label(batch_label).lower()
        own_ = (
            db()
            .execute(
                """SELECT m.batch FROM card_meta m JOIN batch_owners o ON o.batch=m.batch WHERE o.user_id=? AND lower(m.batch_label)=?
                               ORDER BY m.card_id DESC LIMIT 1""",
                (u_.get("id"), lb_),
            )
            .fetchone()
        )
        if own_:
            batch = own_[0]
        else:
            batch = "B" + time.strftime("%Y%m%d") + "-" + hashlib.sha1(f"{u_.get('id')}|{lb_}".encode()).hexdigest()[:8]
    batch = batch_for(batch, batch_label, u_["initials"])
    claim_batch(batch, u_)
    if _cancelled_since(u_["initials"], batch, t0):  # round 21: landed just after Cancel -> not scanned
        return JSONResponse(NOT_SCANNED, 409)
    return batch


def _cancelled_since(who, batch, t0=None):
    """Round 23 (part-timer r22 HIGH): an upload is not scanned when Cancel was pressed for its batch while it was on its
    way (t0 = when its request started: e.g. a photo still being sent, or a multi-card photo still being cut up). A photo
    added after Cancel is scanned (audit 2026-10 C6: everything in the next 8 s used to be dropped without a word); the
    half second covers a photo sent together with the Cancel request."""
    ct = CANCELLED_BATCH.get((who, batch or ""))
    return bool(ct) and t0 is not None and ct >= t0 - 0.5


def batch_owner_id(batch):
    """v0.4.3 #8 (skeptic L2, mctrade-admin L2): who owns a batch, by user id (not initials, which can change or be reused).
    0 = nobody we know of, for admins only (_migrate_batch_owners); None = no owner written down, e.g. a new batch.
    Older batches (before the table): the user whose initials scanned the first card, if exactly one user has them."""
    if not batch:
        return None
    r = db().execute("SELECT user_id FROM batch_owners WHERE batch=?", (batch,)).fetchone()
    if r:
        return r[0]
    r = (
        db()
        .execute(
            """SELECT h.reviewer FROM card_meta m JOIN card_history h ON h.card_id=m.card_id AND h.action='scanned'
        WHERE m.batch=? ORDER BY h.id LIMIT 1""",
            (batch,),
        )
        .fetchone()
    )
    if not r or not r[0]:
        return None
    us = auth.db().execute("SELECT id FROM users WHERE UPPER(initials)=UPPER(?)", (r[0],)).fetchall()
    return us[0][0] if len(us) == 1 else None


def claim_batch(batch, user):
    if batch and user and user.get("id"):
        with db() as c_:
            c_.execute(
                "INSERT OR IGNORE INTO batch_owners(batch,user_id,ts) VALUES(?,?,?)", (batch, user["id"], time.time())
            )


BATCH_OWNER = {}
_BATCH_LOCK = threading.Lock()


def batch_for(batch, label, who=""):
    """Round 13 (part-timer r5 HIGH): two people who started a batch in the same second got the SAME batch id, so one
    batch showed the other's cards (export dialog, queue filter). A batch id belongs to the first person (and name) that
    used it; anyone else, or another name, gets a derived id of their own. The page also adds a random suffix."""
    if not batch:
        return batch
    lb = clean_batch_label(label).lower()

    def owner(b_):
        if b_ in BATCH_OWNER:
            return BATCH_OWNER[b_]
        r = (
            db()
            .execute(
                """SELECT m.batch_label, (SELECT h.reviewer FROM card_history h WHERE h.card_id=m.card_id AND h.action='scanned' LIMIT 1)
                            FROM card_meta m WHERE m.batch=? ORDER BY m.card_id LIMIT 1""",
                (b_,),
            )
            .fetchone()
        )
        return None if r is None else (str(r[1] or ""), " ".join(str(r[0] or "").split()).lower())

    with _BATCH_LOCK:
        cand = batch
        for n in range(50):
            o = owner(cand)
            if o is None:
                BATCH_OWNER[cand] = (who, lb)
                return cand
            if not lb:
                return cand  # no name given (API/legacy): keep
            if who and o[0]:
                if o[0] == who:
                    return cand  # your own batch (whatever name you typed)
            elif not o[1] or o[1] == lb:
                return cand  # owner unknown: same name = same batch
            cand = batch + "-" + hashlib.sha1(f"{who}|{lb}|{n}".encode()).hexdigest()[:6]
        return batch + "-" + uuid.uuid4().hex[:8]


def clean_batch_label(s):
    """Round 8 (newcomer r8 N2): the batch name is kept as typed; only control characters and markup brackets are removed,
    spaces collapsed and the length capped at 120. Nothing is appended (no time, no initials)."""
    s = re.sub(r"[\x00-\x1f\x7f<>]", "", str(s or ""))
    return " ".join(s.split())[:120]


def unique_batch_label(label, batch, extra_taken=()):
    """Round 9 (R8-7): a phone batch's name must not match another batch's name. If the label is already used by a
    different batch (or another live phone pairing), " (2)", " (3)" … is added, the same way desktop batches are."""
    label = clean_batch_label(label)
    rows = (
        db()
        .execute(
            "SELECT DISTINCT batch_label FROM card_meta WHERE COALESCE(batch,'')<>? AND batch_label IS NOT NULL",
            (batch or "",),
        )
        .fetchall()
    )
    taken = {(r[0] or "").strip().lower() for r in rows} | {str(x).strip().lower() for x in extra_taken if x}
    if label.lower() not in taken:
        return label
    return _numbered_label(label, taken)


def _numbered_label(label, taken):
    """The first of 'label (2)', 'label (3)' … not in taken (lower-case names)."""
    k = 2
    while f"{label} ({k})".lower() in taken:
        k += 1
    return f"{label} ({k})"


MAX_PARTS = 400  # round 18: most cards one upload (PDF pages x cards per page) may create


def batch_label_for(batch, label):
    """v0.4.1 #7 (reviewer #2): batch names are unique. A batch keeps its first name; a NEW batch whose name another batch
    already uses gets ' (2)', ' (3)' … (the server decides, so two pages or a stale list can't make twins)."""
    if not batch or not label:
        return label
    try:
        r = (
            db()
            .execute("SELECT batch_label FROM card_meta WHERE batch=? AND batch_label IS NOT NULL LIMIT 1", (batch,))
            .fetchone()
        )
        if r and r[0]:
            return r[0]
        used = {
            str(x[0]).strip().lower()
            for x in db().execute(
                "SELECT DISTINCT batch_label FROM card_meta WHERE batch<>? AND batch_label IS NOT NULL", (batch,)
            )
        }
    except Exception:
        return label
    if label.strip().lower() not in used:
        return label
    return _numbered_label(label, used)


# each uploaded file is opened in a reader child process of its own; several people uploading stacks at once started 15 or
# more of them, and a difficult file may use 1,200 MB (reader.py). One limit for the whole app: the phone listener has its own
# event loop, but shares this pool.
PREP_POOL = ThreadPoolExecutor(
    max_workers=max(1, int(os.environ.get("GAC_PHOTO_PARALLEL", "2"))), thread_name_prefix="photo-prep"
)


async def _in_prep_pool(fn, *args):
    """Uploads over the limit wait here: none is refused, and none holds one of the threads that answer other requests."""
    return await asyncio.get_running_loop().run_in_executor(PREP_POOL, fn, *args)


async def enqueue_upload(
    data,
    fname,
    engine="auto",
    batch="",
    batch_label="",
    allow_duplicate="",
    who="?",
    back=None,
    _part=False,
    t0=None,
    skip_ai=False,
    uid=None,
):
    """Shared by the desktop upload (/api/jobs) and phone mode (app/phone.py). back = optional back-of-card photo bytes,
    attached to the new card after it is read (same rules as "Add back of card").
    Round 18: a HEIC/HEIF photo is converted to JPEG first; a PDF becomes one card per page; a page or flatbed scan
    holding several cards becomes one card per card (app/formats.py). Several cards answer {"job": first, "jobs": [...]}."""
    if len(data) > MAX_BYTES:
        return JSONResponse({"error": "File is larger than 25 MB."}, 422)
    if not data:
        return JSONResponse({"error": "File is empty."}, 422)
    from starlette.concurrency import run_in_threadpool

    batch_label = await run_in_threadpool(batch_label_for, batch, clean_batch_label(batch_label))
    fname = textclean.clean(fname)  # a NUL in it stopped the reader process from starting (500)

    if not _part:
        from . import formats

        if formats.is_pdf(data):
            # round 20 (skeptic H1): pages are COUNTED here (in the reader child, no rendering); one background job
            # then renders them one at a time and adds a card job per card as it goes (progress + Cancel work)
            try:
                n = await _in_prep_pool(reader.run_count, data)
            except reader.ReaderError as e:
                return JSONResponse({"error": str(e)}, 422)
            return await run_in_threadpool(
                _enqueue_pdf,
                data,
                fname,
                n,
                engine,
                batch,
                batch_label,
                allow_duplicate,
                who,
                bool(back),
                t0,
                skip_ai,
                uid,
            )
        try:
            parts = await _in_prep_pool(reader.run_photo, data, fname)
        except reader.ReaderError as e:
            return JSONResponse({"error": str(e)}, 422)
        if parts is not None and len(parts) > MAX_PARTS:
            return JSONResponse(
                {
                    "error": f"This file holds {len(parts)} cards; the limit is {MAX_PARTS} per upload. Split it into smaller files."
                },
                422,
            )
        if parts is not None and len(parts) == 1:
            data, fname = parts[0]
        elif parts:
            jobs = []
            for pdata, label in parts:
                jobs.append(
                    _part_result(
                        label,
                        await run_in_threadpool(
                            _enqueue_one,
                            pdata,
                            label,
                            engine,
                            batch,
                            batch_label,
                            allow_duplicate,
                            who,
                            None,
                            t0,
                            skip_ai,
                            uid,
                        ),
                    )
                )
            ok = [j for j in jobs if j.get("job")]
            if not ok:
                return JSONResponse(
                    {
                        "error": f"None of the {len(parts)} cards in this file could be added: " + jobs[0]["error"],
                        "jobs": jobs,
                    },
                    409 if all(j["status"] == 409 for j in jobs) else 422,
                )
            return {
                "job": ok[0]["job"],
                "jobs": jobs,
                "state": "queued",
                "ahead": ok[0]["ahead"],
                "batch": batch,
                "batch_label": batch_label,
                "source": os.path.basename(fname or ""),
                "back_skipped": bool(back),
            }
    return await run_in_threadpool(
        _enqueue_one, data, fname, engine, batch, batch_label, allow_duplicate, who, back, t0, skip_ai, uid
    )


def _part_result(label, r):
    if isinstance(r, Response):
        try:
            body = json.loads(r.body)
        except Exception:
            body = {}
        return {
            "file": label,
            "status": r.status_code,
            "error": body.get("error") or "Not added.",
            "duplicate_of": body.get("duplicate_of"),
        }
    return {"file": label, "job": r["job"], "ahead": r.get("ahead", 0)}


def _same_photo(sha, batch):
    """The answer that refuses a photo which is already a card of this batch; None when it isn't."""
    # the OLDEST active, non-rejected card with this photo: the same one the review screen lists as "same photo"
    # round 7 (coordinator r1 #1): refused only inside the SAME batch; another person's / batch's copy only warns (review box)
    r = (
        db()
        .execute(
            "SELECT m.card_id, c.created, m.batch_label FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.sha256=? AND m.archived=0 "
            "AND COALESCE(m.batch,'')=? ORDER BY (c.status='rejected'), c.id ASC",
            (sha, batch or ""),
        )
        .fetchone()
    )
    if r:
        h = db().execute("SELECT reviewer FROM card_history WHERE card_id=? ORDER BY id LIMIT 1", (r[0],)).fetchone()
        by = (h[0] if h and h[0] not in (None, "system") else None) or "someone"
        when = (
            datetime.datetime.fromtimestamp(r[1]).strftime("%b %d, %I:%M %p").replace(" 0", " ") if r[1] else "earlier"
        )
        return JSONResponse(
            {
                "error": f"This exact photo is already in this batch: scanned by {by} on {when} (card #{r[0]}"
                + (f", batch {r[2]}" if r[2] else "")
                + ").",
                "duplicate_of": r[0],
                "by": by,
                "when": r[1],
            },
            409,
        )
    return None


IN_LINE_ALREADY = {"error": "This exact photo is already in this upload.", "duplicate_of": None}


def _in_line_already(sha, batch, who):
    """This photo is waiting or being read: the same person's same batch only (reviewer-r8). The caller holds JLOCK."""
    return any(
        j.get("sha") == sha
        and j["state"] in ("queued", "reading")
        and (j.get("batch") or "") == (batch or "")
        and _person(j) == who
        for j in JOBS.values()
    )


def _enqueue_one(  # noqa: PLR0913
    data, fname, engine, batch, batch_label, allow_duplicate, who, back, t0=None, skip_ai=False, uid=None, jid=None
):
    """One card photo -> one queued job (sync; the checks of round 7-19 unchanged)."""
    from . import formats

    data = formats.prepare_for_ocr(data)  # round 20: photos above 16 MP are downscaled before they are stored/queued
    problem = _check_image(data)
    if problem:
        return JSONResponse({"error": problem}, 422)
    # audit 2026-10 F09: asked per card, not once per request: one photo of many cards got past the public demo's cap
    if demo.enabled() and demo.capacity_left() <= 0:
        return JSONResponse({"error": f"Public demo is full ({demo.max_cards()} cards)."}, 429)
    sha = hashlib.sha256(data).hexdigest()
    once = allow_duplicate.strip().lower() in ("", "0", "false", "no")
    refused = _same_photo(sha, batch) if once else None
    if refused:
        return refused
    jid = jid or uuid.uuid4().hex[:12]
    ext = os.path.splitext(fname)[1].lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"):
        ext = ".jpg"
    args = dict(
        engine=engine, ext=ext, batch=batch or None, label=batch_label or None, fname=fname, sha=sha, who=who, uid=uid
    )
    if skip_ai:
        args["skip_ai"] = True  # round 23 (coordinator r22 #7): 'Skip AI' for this scan
    me = _person(args)
    with JLOCK:
        if once and _in_line_already(sha, batch, me):
            return JSONResponse(IN_LINE_ALREADY, 409)
        # round 23: Cancel was pressed while this upload was on its way
        if t0 is not None and _cancelled_since(who, batch, t0):
            return JSONResponse(NOT_SCANNED, 409)
        # audit 2026-10 F09, again 2026-12: asked where the job is added. Photos sent at the same moment had all passed the
        # check at the door (demo.refuse) before the first of them counted
        if demo.enabled() and demo.capacity_left(locked=True) <= 0:
            return JSONResponse({"error": f"Public demo is full ({demo.max_cards()} cards)."}, 429)
        mine = sum(1 for j in JOBS.values() if _in_line(j) and _person(j) == me)
        ahead = mine + _others_ahead(me, mine + 1)
        JOBS[jid] = {
            "id": jid,
            "state": "queued",
            "file": fname,
            "batch": batch,
            "sha": sha,
            "created": time.time(),
            "ahead": ahead,
            "who": who,
            "uid": uid,
        }
    refused = _store_upload(jid, args, {".bin": data} | ({".back": back} if back else {}))
    if refused:
        return refused
    _line_up(jid, args)
    # v0.4.3 #8: the page shows the stored name
    return {"job": jid, "state": "queued", "ahead": ahead, "batch": batch, "batch_label": batch_label}


NOT_SCANNED = {"error": "Not scanned: the upload was cancelled.", "cancelled": True}


def _in_line(j):
    return j.get("state") in ("queued", "reading") and j.get("kind") != "pdf"


def _others_ahead(who, n):
    """How many cards of OTHER people are read before this person's n-th waiting card (people take turns, see _ReadLine).
    The caller holds JLOCK."""
    waiting = collections.Counter(_person(j) for j in JOBS.values() if _in_line(j))
    return sum(min(k, n) for p, k in waiting.items() if p != who)


# ---- the inbox: every accepted upload waits as files in data/inbox until it is a card, so nothing is lost when the app
# stops: <job>.bin or .pdf (and .back) = what was sent, .json = how to read it, .reading = it is being read right now,
# .failed = the .json of a file that couldn't be read, kept a day for "Try again"
def _inbox(jid, ext):
    return os.path.join(INBOX, jid + ext)


def _inbox_write(jid, ext, data):
    with open(_inbox(jid, ext), "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())  # on the disk before the .json says so, also after a power cut


def _rename(src, dst):
    """os.replace; on Windows a virus scanner may hold a file that was just written for a moment."""
    for left in range(9, -1, -1):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if not left:
                raise
            time.sleep(0.1)


def _save_args(jid, args):
    """The .json is there completely or not at all: it decides whether the next start knows the upload."""
    _inbox_write(jid, ".tmp", json.dumps(args).encode())
    _rename(_inbox(jid, ".tmp"), _inbox(jid, ".json"))


def _store_upload(jid, args, files):
    """Writes a new upload (already in JOBS) to the inbox, the .json last. Returns the refusal, or None when it is in."""
    try:
        for ext, data in files.items():
            _inbox_write(jid, ext, data)
        _save_args(jid, args)
    except OSError as e:  # full disk: no half job may stay behind that nothing will ever read
        print("upload not stored:", type(e).__name__, str(e)[:200], flush=True)
        with JLOCK:
            JOBS.pop(jid, None)
        _inbox_clear(jid)
        return JSONResponse({"error": NO_ROOM}, 507)
    with JLOCK:
        cancelled = (JOBS.get(jid) or {}).get("state") == "cancelled"  # while the files were being written
    if cancelled:
        _inbox_clear(jid)
        return JSONResponse(NOT_SCANNED, 409)
    return None


NO_ROOM = (
    "The scanner's computer couldn't store this file: its disk may be full. Free some space there, then try again."
)


def _line_up(jid, args):
    """Into the reading line (a PDF: into the line of files to be split)."""
    try:
        if args.get("kind") == "pdf":
            SPLIT_POOL.submit(_split_pdf, jid, None, who=args.get("who"), uid=args.get("uid"))
        else:
            POOL.submit(_run, jid, None, **{k: v for k, v in args.items() if k != "tries"})
    except RuntimeError:
        pass  # Python is shutting down: the file is in the inbox and is read at the next start


# round 20: PDFs are rendered here, one page at a time, never in a request; people take turns page by page
SPLIT_POOL = _ReadLine(1)
MAX_CRASHES = 3  # times the app may die while it reads the same file (or PDF page) before that is left out
CALM_POISON_PAGE = (
    f"The scanner stopped {MAX_CRASHES} times while reading this page, so it was left out. Add it as a photo."
)
CALM_POISON = f"The scanner stopped {MAX_CRASHES} times while reading this file, so it was set aside. Try again, or save it as JPG or a smaller PDF."


def _enqueue_pdf(  # noqa: PLR0913
    data, fname, n, engine, batch, batch_label, allow_duplicate, who, had_back, t0=None, skip_ai=False, uid=None
):
    # audit 2026-10 P1 (F09): a PDF in the public demo reads only as many pages as the cap still allows
    if demo.enabled():
        n = min(n, demo.capacity_left())
        if n <= 0:
            return JSONResponse({"error": f"Public demo is full ({demo.max_cards()} cards)."}, 429)
    jid = uuid.uuid4().hex[:12]
    args = dict(
        kind="pdf",
        engine=engine,
        batch=batch or "",
        label=batch_label or "",
        fname=fname,
        pages=n,
        allow_duplicate=allow_duplicate,
        who=who,
        uid=uid,
        skip_ai=bool(skip_ai),
    )
    with JLOCK:
        if t0 is not None and _cancelled_since(who, batch, t0):
            return JSONResponse(NOT_SCANNED, 409)
        JOBS[jid] = _pdf_job(jid, args)
    refused = _store_upload(jid, args, {".pdf": data})
    if refused:
        return refused
    _line_up(jid, args)
    return {
        "job": jid,
        "pdf": True,
        "pages": n,
        "state": "queued",
        "ahead": 0,
        "batch": batch,
        "batch_label": batch_label,
        "source": os.path.basename(fname or ""),
        "back_skipped": had_back,
    }


def _pdf_job(jid, args):
    return {
        "id": jid,
        "kind": "pdf",
        "state": "queued",
        "file": args["fname"],
        "batch": args["batch"] or "",
        "created": time.time(),
        "who": args.get("who"),
        "uid": args.get("uid"),
        "pages": args.get("pages"),
        "page": args.get("next", 0),
        "children": list(args.get("children") or []),
    }


def _inbox_clear(jid, exts=(".json", ".failed", ".bin", ".back", ".pdf", ".tmp", ".reading")):
    # the .json goes first: a crash half-way must not bring a finished or cancelled upload back
    for x in exts:
        try:
            os.remove(_inbox(jid, x))
        except OSError:  # not there; or held by another program (Windows): the next start sees that the card is there
            pass


def _keep_failed(jid):
    """The upload couldn't be read: what was sent stays for a day, so 'Try again' (retry_job) needs no new photo."""
    try:
        _rename(_inbox(jid, ".json"), _inbox(jid, ".failed"))
        os.utime(_inbox(jid, ".failed"))
    except OSError:
        _inbox_clear(jid)
    _inbox_clear(jid, (".reading",))


def drop_upload(jid):
    """A card is deleted on request: if its upload is not finished yet (its back photo, its AI check, or the app was stopped
    just after the card was saved), it ends here. It would be read again and make a new card of the same person."""
    with JLOCK:
        j = JOBS.get(jid) or {}
        if j.get("state") == "reading":
            j |= {"state": "cancelled", "file": ""}  # _run ends it; the file's name may be the person's
        else:
            JOBS.pop(jid, None)
    _inbox_clear(jid)
    _done_record(jid, {"id": jid, "state": "done"})  # without a card: an open page says that the card was removed


def drop_failed(sha, jid):
    """A card is deleted on request: a kept copy of the same photo, or of the PDF it came from (jid = the card's upload), goes
    too, or 'Try again' would bring the person back."""
    for fn in os.listdir(INBOX):
        k, ext = os.path.splitext(fn)
        if ext != ".failed":
            continue
        try:
            with open(_inbox(k, ext)) as fh:
                a = json.load(fh)
        except (OSError, ValueError):
            continue
        if (sha and a.get("sha") == sha) or (jid and jid in [c.get("job") for c in a.get("children") or []]):
            _inbox_clear(k)
            with JLOCK:
                JOBS.pop(k, None)
            try:
                os.remove(os.path.join(DONE, k + ".json"))  # holds the file's name
            except OSError:
                pass


def prune_inbox(now=None):
    """At the start and every hour, whatever the photo setting is: results of finished uploads and files that couldn't be
    read go after a day; what is left of an upload without its .json (the app was stopped while it was being sent or
    cancelled: nobody waits for it) after an hour."""
    now = now or time.time()
    for fn in os.listdir(DONE):
        if 0 < _mtime(os.path.join(DONE, fn)) < now - FAILED_KEEP_S:
            try:
                os.remove(os.path.join(DONE, fn))
            except OSError:
                pass
    with JLOCK:
        live = set(JOBS)
    names = set(os.listdir(INBOX))
    for fn in names:
        jid, ext = os.path.splitext(fn)
        old = 0 < _mtime(os.path.join(INBOX, fn)) < now - (FAILED_KEEP_S if ext == ".failed" else 3600)
        if ext == ".failed" and old:
            _inbox_clear(jid)
        elif old and jid not in live and not {jid + ".json", jid + ".failed"} & names:
            _inbox_clear(jid, (ext,))
    reader.prune_temp()


FAILED_KEEP_S = 86400


def _mtime(path):
    """0 when the file is gone: uploads come and go while the inbox is looked through."""
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def _done_record(jid, j):
    try:
        with open(os.path.join(DONE, jid + ".json"), "w") as fh:
            json.dump(
                {
                    k: j.get(k)
                    for k in (
                        "id",
                        "kind",
                        "state",
                        "file",
                        "batch",
                        "error",
                        "created",
                        "started",
                        "finished",
                        "pages",
                        "page",
                        "children",
                    )
                }
                | {"card_id": j.get("card_id") or (j.get("card") or {}).get("id")},
                fh,
            )
    except Exception:
        pass


def _split_pdf(jid, _data=None, who=None, uid=None):
    """Round 20: render one page at a time in the reader child (memory-limited), add each page's cards as jobs at once.
    One call = one page; then the PDF goes to the back of the line, so other people's files take turns with it. What is
    done is saved in the PDF's .json after every page: after a restart it goes on with the next page."""
    with JLOCK:
        j = JOBS.get(jid) or {}
        st = j.get("state")
        if st in ("queued", "splitting"):
            if reader.STOPPING.is_set():
                j["state"] = "queued"
                return
            if st == "queued":
                j |= {"state": "splitting", "started": time.time()}
    if st not in ("queued", "splitting"):
        if st == "cancelled":  # between two pages: nothing else cleans up
            _inbox_clear(jid)
            reader.CANCELLED.discard(jid)
        return

    def cancelled():
        with JLOCK:
            return JOBS[jid]["state"] == "cancelled"

    try:
        with open(_inbox(jid, ".json")) as fh:
            a = json.load(fh)
        a = {"next": 0, "made": 0, "children": [], "note": None} | a
        if a["next"] < a["pages"]:
            open(_inbox(jid, ".reading"), "w").close()  # still there at the next start = the app crashed on this page
            _split_page(jid, a)
            if not cancelled():
                _save_args(jid, a)
                _inbox_clear(jid, (".reading",))
        if a["next"] < a["pages"] and not a["note"] and not cancelled():
            return _line_up(jid, a)
        ok = [c for c in a["children"] if c.get("job")]
        if ok or not a["children"]:
            final = {"state": "split", "note": a["note"]}
        else:
            final = {
                "state": "error",
                "error": f"None of the {len(a['children'])} cards in this file could be added: "
                + a["children"][0]["error"],
            }
    except Exception as ex:
        if reader.STOPPING.is_set() and not cancelled():  # the app is closing: this page is read at the next start
            _inbox_clear(jid, (".reading",))
            with JLOCK:
                JOBS[jid]["state"] = "queued"
            return
        print("pdf split error:", type(ex).__name__, ex)
        final = {
            "state": "error",
            "error": NO_ROOM
            if isinstance(ex, OSError) and not isinstance(ex, FileNotFoundError)
            else "This PDF couldn't be read. Save it again and retry.",
        }
        if not cancelled():
            _keep_failed(jid)  # 'Try again' goes on with the page that failed
    with JLOCK:
        j = JOBS[jid]
        j["saving"] = True  # too late for Cancel
        jj = dict(j) | ({} if j["state"] == "cancelled" else final) | {"finished": time.time()}
    _done_record(jid, jj)
    if not os.path.exists(_inbox(jid, ".failed")):
        _inbox_clear(jid)
    reader.CANCELLED.discard(jid)
    with JLOCK:
        JOBS[jid] |= jj


def _split_page(jid, a):
    """Reads the next page of a PDF and queues its cards; a (the PDF's saved state) is brought up to date."""
    i, n = a["next"], a["pages"]

    def cancelled():
        with JLOCK:
            if JOBS[jid]["state"] == "cancelled":
                return True
            JOBS[jid] |= {"page": i + 1, "children": list(a["children"])}
            return False

    if cancelled():
        return
    with open(_inbox(jid, ".pdf"), "rb") as fh:
        data = fh.read()
    try:
        parts = reader.run_page(data, i, n, a["fname"], key=jid)
    except reader.ReaderError as e:
        if cancelled():
            return
        if reader.STOPPING.is_set():
            raise
        a["children"].append(_page_failed(a, str(e)))
        parts = []
    for k, (pdata, label) in enumerate(parts):
        if a["made"] >= MAX_PARTS:
            a["note"] = (
                f"This file holds more than {MAX_PARTS} cards; the first {MAX_PARTS} were added. Split it to add the rest."
            )
            break
        if cancelled():
            return
        # the same page always gives the same job numbers: cards queued just before a crash aren't queued a second time
        kid = hashlib.sha256(f"{jid} {i} {k}".encode()).hexdigest()[:12]
        r = {"job": kid}
        if not _job_known(kid):
            r = _enqueue_one(
                pdata,
                label,
                a["engine"],
                a["batch"],
                a["label"],
                a["allow_duplicate"],
                a["who"],
                None,
                JOBS[jid].get("created"),
                bool(a.get("skip_ai")),
                a.get("uid"),
                kid,
            )
            if isinstance(r, JSONResponse) and r.status_code == 507:
                raise OSError("no room for the cards of this PDF")
        a["children"].append(_part_result(label, r))
        a["made"] += 1
    a |= {"next": i + 1, "tries": 0}
    cancelled()  # shows the page's cards


def _page_failed(a, why):
    name = os.path.splitext(os.path.basename(a["fname"]))[0]
    return {"file": f"{name}.pdf (page {a['next'] + 1} of {a['pages']})", "status": 422, "error": why}


def _job_known(jid):
    """This upload is in line, was read, or was set aside, now or in an earlier run of the app."""
    with JLOCK:
        if jid in JOBS:
            return True
    kept = (_inbox(jid, ".json"), _inbox(jid, ".failed"), os.path.join(DONE, jid + ".json"))
    return any(os.path.exists(p) for p in kept) or _job_card(jid) is not None


def _owns(j, user):
    """Is this the user's own upload? By user number: initials can be given to somebody else later."""
    return _person(j) == user.get("initials" if j.get("uid") is None else "id")


@router.post("/api/jobs/{jid}/retry")
def retry_job(jid: str, request: Request):
    return read_again(jid, request.state.user)


def read_again(jid, u):
    """'Try again' on a photo or PDF that couldn't be read (here and in phone mode): reads the copy that is still here (a
    day), so nobody has to find and send it again. The job keeps its number: every page that shows it follows it."""
    gone = JSONResponse({"error": "This file is no longer kept here. Add it again."}, 404)
    if not re.fullmatch(r"[0-9a-f]{12}", jid):
        return gone
    try:
        with open(_inbox(jid, ".failed")) as fh:
            args = json.load(fh)
        if not (_owns(args, u) or u.get("role") == "admin"):
            return gone
        if demo.enabled() and demo.capacity_left() <= 0:
            return JSONResponse({"error": f"Public demo is full ({demo.max_cards()} cards)."}, 429)
        refused = _same_photo(args["sha"], args.get("batch")) if args.get("sha") else None
        if refused:  # somebody added the photo again meanwhile
            _inbox_clear(jid)
            return refused
        with JLOCK:
            if args.get("sha") and _in_line_already(args["sha"], args.get("batch"), _person(args)):
                return JSONResponse(IN_LINE_ALREADY, 409)  # this copy stays: that read may fail too
        _rename(_inbox(jid, ".failed"), _inbox(jid, ".json"))  # pressed twice: only one of them gets it
    except (OSError, ValueError):
        with JLOCK:
            j = JOBS.get(jid) or {}
            again = _owns(j, u) and j.get("state") in ("queued", "reading", "splitting")
        return {"job": jid, "state": "queued"} if again else gone
    try:
        os.remove(os.path.join(DONE, jid + ".json"))
    except OSError:
        pass
    _requeue(jid, args)
    return {"job": jid, "state": "queued"}


@router.post("/api/jobs/cancel")
async def cancel_jobs(request: Request):
    """Round 19: Cancel on the Scan screen. Cards still waiting in line are dropped; cards already read (or being read) stay.
    Only your own jobs are cancelled (an admin may cancel anyone's)."""
    from starlette.concurrency import run_in_threadpool

    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):  # null, a list or a number was a 500
        body = {}
    # job files, the job lock and the database (each can wait for others): never on the event loop
    return await run_in_threadpool(_cancel_jobs, request.state.user, body)


def _cancel_jobs(user, body):
    ids = body.get("ids")
    ids = [x for x in ids if isinstance(x, str)][:2000] if isinstance(ids, list) else []
    me = user["initials"]
    n = 0
    bt = str(body.get("batch") or "")
    waiting = ("queued", "reading", "splitting")
    with JLOCK:
        # round 21 (part-timer r20): Cancel stops EVERY waiting card of the batch
        if body.get("all_waiting") is True and bt:
            CANCELLED_BATCH[(me, bt)] = time.time()
            ids = list(
                dict.fromkeys(
                    ids
                    + [
                        k
                        for k, j in JOBS.items()
                        if j.get("batch") == bt and _owns(j, user) and j.get("state") in waiting
                    ]
                )
            )
        for jid in ids:
            j = JOBS.get(jid)
            # round 22: a card being READ is cancelled too (atomic with card creation, see ingest), unless its card exists or
            # is just being saved
            if not j or j.get("state") not in waiting or j.get("card_id") or j.get("saving"):
                continue
            if not _owns(j, user) and user.get("role") != "admin":
                continue  # round 20 (skeptic M1): recovered jobs keep their owner
            was = j["state"]
            j |= {"state": "cancelled", "finished": None}
            n += 1
            if was in ("splitting", "reading"):
                reader.stop(jid)  # stops the page / OCR being run now
    for jid in ids:
        with JLOCK:
            st = (JOBS.get(jid) or {}).get("state")
        if st != "cancelled":
            continue
        with JLOCK:
            jj = dict(JOBS.get(jid) or {})
        if os.path.exists(_inbox(jid, ".reading")):
            _inbox_clear(jid, (".json",))  # a crash now must not bring it back
            continue  # the reader thread finishes up
        if jj.get("kind") == "pdf":
            _inbox_clear(jid)
            continue
        try:
            with open(os.path.join(DONE, jid + ".json"), "w") as fh:
                json.dump({"id": jid, "state": "cancelled", "card_id": None}, fh)
        except Exception:
            pass
        _inbox_clear(jid)
    # round 23 (skeptic/part-timer r22): ONE final, truthful count: wait until no job of this upload is still being read
    # (a cancelled read stops; one that already made its card finishes), then count the cards THIS upload made
    sess = [str(x) for x in (body.get("session") or []) if isinstance(x, str)][:2000] or ids

    def _sess_jobs():
        with JLOCK:
            out_ = []
            for jid in sess:
                j = JOBS.get(jid)
                if not j:
                    continue
                out_.append(dict(j))
                if j.get("kind") == "pdf":
                    out_ += [dict(JOBS.get(c_["job"]) or {}) for c_ in j.get("children") or [] if c_.get("job")]
            return out_

    for _ in range(60):
        if not any(
            j.get("state") in ("reading", "splitting")
            or (j.get("state") == "cancelled" and os.path.exists(_inbox(str(j.get("id")), ".reading")))
            for j in _sess_jobs()
        ):
            break
        time.sleep(0.25)
    kept_ids = set()
    for jid in sess:  # jobs of an earlier server run are in the done records
        try:
            with open(os.path.join(DONE, jid + ".json")) as fh:
                d_ = json.load(fh)
            if d_.get("card_id"):
                kept_ids.add(int(d_["card_id"]))
        except Exception:
            pass
    for j in _sess_jobs():
        cid_ = j.get("card_id") or (j.get("card") or {}).get("id")
        if cid_:
            kept_ids.add(int(cid_))
    kept_ids = {i for i in kept_ids if store.get(i)}
    if n:  # round 20 (reviewer r19): Cancel leaves an audit row
        log(
            None,
            me,
            "upload_cancelled",
            detail={
                "not_scanned": n,
                "kept": len(kept_ids),
                "batch": clean_batch_label(body.get("batch_label") or "") or str(body.get("batch") or "")[:80],
            },
        )
    return {"cancelled": n, "kept": len(kept_ids), "kept_ids": sorted(kept_ids)}


def _waiting_since_restart(jid):
    """The app was started a moment ago and has not come to this upload yet (or the old copy is still closing): it is in the
    inbox, so it is waiting, not lost."""
    try:
        with open(_inbox(jid, ".json")) as fh:
            a = json.load(fh)
    except (OSError, ValueError):
        return None
    j = _pdf_job(jid, a) if a.get("kind") == "pdf" else {"id": jid, "state": "queued", "file": a.get("fname")}
    return j | {"batch": a.get("batch") or "", "recovered": True}


@router.get("/api/jobs")
def list_jobs(request: Request, ids: str = "", batch: str = ""):
    want = set(filter(None, ids.split(",")))
    u_ = getattr(request.state, "user", None) or {}
    adm_ = u_.get("role") == "admin"
    with JLOCK:  # round 21 (skeptic r20 L4): listing by batch shows only your own jobs (an admin sees all)
        js = [
            dict(j)
            for j in JOBS.values()
            if (j["id"] in want) or (batch and j["batch"] == batch and (adm_ or _owns(j, u_)))
        ]
        missing = want - set(JOBS)
    for jid in missing:  # finished before a restart: answer from the result record
        if not re.fullmatch(r"[0-9a-f]{12}", jid):
            continue
        try:
            with open(os.path.join(DONE, jid + ".json")) as fh:
                r = json.load(fh)
        except (FileNotFoundError, ValueError):
            r = _waiting_since_restart(jid)
            if not r:
                continue
        js.append(r)
    for j in js:
        if j.get("state") == "error":
            j["can_retry"] = os.path.isfile(_inbox(j["id"], ".failed"))
        elif j.get("state") == "done" and not j.get("card"):
            c_ = store.get(j["card_id"]) if j.get("card_id") else None
            j |= {"card": enrich(c_, *_active())} if c_ else {"state": "error", "error": "This card was removed."}
    with JLOCK:
        done = [j["finished"] - j["started"] for j in JOBS.values() if j.get("finished") and j.get("started")]
    avg = sum(done[-10:]) / len(done[-10:]) if done else None
    for j in js:
        j.pop("sha", None)
        j.pop("uid", None)
        j.pop("saving", None)
    # v0.4.6 #1: a reviewer's scan results name no other person's card
    if scoped(u_) and any(j.get("card") for j in js):
        vis_ = visible_ids(u_)
        cards_, metas_ = _active()
        for j in js:
            cid_ = (j.get("card") or {}).get("id")
            if cid_ and store.get(cid_):
                j["card"] = (
                    enrich(store.get(cid_), cards_, metas_, vis=vis_) if cid_ in vis_ else {"id": cid_, "hidden": True}
                )
    # round 14 (newcomer r12): cards waiting to be read ahead of these (the reading line is shared, people take turns)
    mine = [j for j in js if _in_line(j)]
    ahead = 0
    if mine:
        with JLOCK:
            own = JOBS.get(mine[0]["id"]) or mine[0]
            last = max(j.get("created") or 0 for j in mine)
            ahead = _others_ahead(_person(own), len(mine)) + sum(
                1
                for j in JOBS.values()
                if j["id"] not in want and _in_line(j) and _person(j) == _person(own) and (j.get("created") or 0) < last
            )
    return {"jobs": js, "avg_seconds": avg, "queue_ahead": ahead}


# ---------------------------------------------------------------- AI double-check (optional local vision model)
# Fast path is OCR+rules+QR. If a card looks uncertain and the local vision server (llama.cpp, VLM_URL, default
# 127.0.0.1:8090) is running, a second pass runs in the background on its own single worker and merges results
# (app/merge.py rules). It only changes cards that are still pending and not edited by a person; otherwise it is skipped.
import queue as _queue, itertools as _it

# (priority, seq, cid, why): 0 = asked for by a person, 1 = background
AI_Q: "_queue.PriorityQueue" = _queue.PriorityQueue()
AI_SEQ = _it.count()
AI_WAIT: dict = {}  # cid -> (priority, seq) while waiting

# round 15 (reviewer r14): back-of-card OCR pauses the AI queue so it is not stuck ~5 min behind
BACK_BUSY = threading.Event()
AI_TIMES: list = []  # recent run times (s), for the progress estimate
AI_RUNNING: dict = {}
AI_TURN: dict = {}  # batch -> checks queued so far (round-robin priority)
AI_RETRIES: dict = {}  # cid -> automatic retries after connection refused
# background checks waiting longer than this are skipped (AIFILL: every card is read, ~3 min each on the office laptop: a 38-card stack needs ~1 h 45 min, so 30 min skipped most of it)
AI_MAX_WAIT = int(os.environ.get("AI_MAX_WAIT", "14400"))


def _ai_worker():
    """Audit 2026-10 P0-3: one failing card (e.g. 'database is locked') must not end the thread and stop every later check."""
    while True:
        if reader.STOPPING.is_set():  # closing: the cards keep their place, the next start goes on with them
            time.sleep(1)
            continue
        try:
            _ai_worker_step()
        except Exception as e:
            print("AI worker error (continuing):", repr(e), flush=True)
            time.sleep(1)


def _ai_worker_step():
    prio, seq, cid, why = AI_Q.get()
    while BACK_BUSY.is_set():
        time.sleep(0.25)  # yield to a person's back-of-card OCR
    if AI_WAIT.get(cid) != (prio, seq):
        return  # superseded (e.g. re-queued as manual)
    try:
        c = store.get(cid)
        m = meta(cid)
        det = json.loads(m.get("ai_detail") or "{}")
    except Exception:
        c, m, det = None, {}, {}
    manual = bool(det.get("manual"))
    if not c or c["status"] != "pending":
        why_skip = "the card was already decided"
    elif manual:
        why_skip = None
    elif m.get("exported"):
        why_skip = "the card was already exported"
    elif time.time() - (det.get("queued_at") or time.time()) > AI_MAX_WAIT:
        why_skip = "the AI was busy for too long"
    else:
        why_skip = None
    if not why_skip and not _ai_ready():
        AI_Q.put((prio, seq, cid, why))  # same place in the line
        return
    if AI_WAIT.get(cid) != (prio, seq):
        return  # skipped by an admin, or asked for again, while the model was being asked
    AI_WAIT.pop(cid, None)
    if why_skip:
        if c:
            set_meta(cid, ai_status="skipped", ai_detail=json.dumps({"why": why, "note": why_skip}))
        return
    t0 = time.time()
    AI_RUNNING.update(cid=cid, since=t0)
    later = False
    try:
        later = _ai_run(cid, why) == "later"
    finally:
        if not later:  # a refused request says nothing about how long a check takes
            AI_TIMES.append(time.time() - t0)
            del AI_TIMES[:-10]
        AI_RUNNING.clear()


# A cloud service that limits requests: the whole line waits, because the next card would be refused too.
AI_PAUSE = {"until": 0.0, "n": 0}  # n: how often in a row the service refused
AI_PAUSE_MAX, AI_PAUSE_TRIES = 600, 5  # s, and then the cards say so instead of waiting for hours


def _ai_pause_left():
    """Seconds until the cloud service is asked again; 0 when nothing waits for it (also after a switch back to the local AI)."""
    from . import cloud

    left = AI_PAUSE["until"] - time.time()
    try:
        return left if left > 0 and cloud.selected() else 0
    except Exception:
        return 0


def _ai_later(cid, e, why, det):
    """The service didn't take the card: back in the line, first of the cards nobody asked for by hand. False: it refused too
    often in a row, so the card gives up and says why."""
    if e.kind == "limited":
        if time.time() - AI_PAUSE["until"] > AI_PAUSE_MAX:
            AI_PAUSE["n"] = 0  # long ago: this is a new limit
        AI_PAUSE["n"] += 1
        n = AI_PAUSE["n"]
        if n > AI_PAUSE_TRIES:
            return False
        # what the service asks for, or a minute; longer each time it refuses again
        wait = max(60 if e.wait is None else e.wait, 30 * 2 ** (n - 1) if n > 1 else 0)
        AI_PAUSE["until"] = time.time() + min(AI_PAUSE_MAX, wait)
        print(f"AI check: the cloud service limits requests, waiting {min(AI_PAUSE_MAX, wait):.0f} s", flush=True)
    with WRITE_LOCK, store.tx():
        if meta(cid).get("ai_status") != "checking":
            return True  # decided or skipped meanwhile
        keep = {k: det[k] for k in ("manual", "retry") if k in det}
        d = {"why": why, "queued_at": det.get("queued_at") or time.time()} | keep
        set_meta(cid, ai_status="queued", ai_detail=json.dumps(d))
    key = (0, next(AI_SEQ))
    AI_WAIT[cid] = key
    AI_Q.put((*key, cid, why))
    return True


AI_GRACE = 600  # s the line waits for a model that nothing seems to be starting
AI_DOWN = {"since": 0.0, "last": 0.0}


def _ai_ready():
    """Does the model answer? While it is loading (a minute or more after every start) or being restarted, the cards keep
    their place in the line; they used to be marked 'AI not available' for good. Only when nothing is starting it for 10
    minutes do they say so."""
    if left := _ai_pause_left():
        reader.STOPPING.wait(min(3, left))
        return False
    if ai_available():
        AI_DOWN["last"] = 0.0
        return True
    now = time.time()
    if now - AI_DOWN["last"] > 60:
        AI_DOWN["since"] = now
    AI_DOWN["last"] = now
    if now - AI_DOWN["since"] > AI_GRACE and not ai_coming():
        for cid in list(AI_WAIT):
            AI_WAIT.pop(cid, None)
            set_meta(cid, ai_status="unavailable")
    reader.STOPPING.wait(3)
    return False


def _ai_recover():
    """After a restart: the cards that were waiting for the AI, or being read by it, go back in line, also the ones that were
    about to be tried again. Runs before the worker takes its first card."""
    rows = db().execute(
        "SELECT card_id, ai_detail FROM card_meta WHERE ai_status IN ('queued','checking') "
        "OR (ai_status='failed' AND ai_detail LIKE '%\"retrying\": true%') ORDER BY card_id"
    )
    for cid, detail in rows.fetchall():
        if cid in AI_WAIT:
            continue  # asked for since this start
        try:
            d = json.loads(detail or "{}")
            asked = "requested" in (d.get("why") or []) or (d.get("manual") and "retry" not in d)
            set_meta(cid, ai_status=None)
            maybe_ai_check(cid, force=bool(asked), waited=True)
        except Exception as e:
            print("ai recovery error:", cid, repr(e), flush=True)


def _ai_thread():
    try:
        _ai_recover()
    except Exception as e:
        print("ai recovery error:", repr(e), flush=True)
    _ai_worker()


# started by start_workers() from the served app's lifespan, never on import (mctrade-r3 incident)
def ai_progress(cid):
    """Where a card is in the AI line and how long a check usually takes."""
    w = AI_WAIT.get(cid)
    typical = round(sum(AI_TIMES) / len(AI_TIMES)) if AI_TIMES else None
    ahead = sum(1 for v in list(AI_WAIT.values()) if v < w) if w else 0
    run_for = round(time.time() - AI_RUNNING["since"]) if AI_RUNNING.get("since") else 0
    busy = run_for > max(2 * (typical or 45), 120)  # the model is slow right now (e.g. shared with other jobs)
    t = typical or 60  # round 14: same default as the header (measured ~1 card/min on the pilot box)
    if w:
        # waiting: line ahead + the running one + itself
        eta = ahead * t + (max(5, t - run_for) if AI_RUNNING.get("since") else 0) + t + _ai_pause_left()
        position = ahead + 1
    elif AI_RUNNING.get("cid") == cid:
        eta = max(5, t - run_for)
        position = 0
    else:
        eta = None
        position = None
    return {
        "ahead": ahead,
        "position": position,
        "typical_seconds": typical,
        "eta_seconds": round(eta) if eta is not None else None,
        "busy": busy,
        "current_running_seconds": run_for,
    }


def ai_queue():
    """Whole AI line for the header indicator: how many cards wait, and when the last one should be done."""
    typical = round(sum(AI_TIMES) / len(AI_TIMES)) if AI_TIMES else None
    t = typical or 45
    run_for = round(time.time() - AI_RUNNING["since"]) if AI_RUNNING.get("since") else 0

    # round 14 (coordinator r6 #4): count only cards that will really be checked (still pending, not archived; decided or
    # merged ones are skipped in a second), and with no timing history use the measured ~1 card/min, not a guess per card
    def _live(i):
        c_ = store.get(i)
        return bool(c_ and c_["status"] == "pending" and not meta(i).get("archived"))

    waiting = sum(1 for i in list(AI_WAIT) if _live(i))
    running = 1 if AI_RUNNING.get("since") else 0
    if typical is None:
        t = 60
    paused = _ai_pause_left() if waiting else 0
    eta = waiting * t + (max(5, t - run_for) if running else 0) + paused
    return {
        "waiting": waiting,
        "running": running,
        "typical_seconds": typical,
        "eta_seconds": round(eta) if (waiting or running) else 0,
    } | ({"paused_seconds": max(1, round(paused))} if paused else {})


KEY_FIELDS = ("name", "company", "title", "emails", "phones")


def ai_reason(f):
    k = f.get("confidence") or {}
    if (f.get("sources") or {}).get("qr"):
        return None  # QR data is already exact
    low = [x for x in KEY_FIELDS if k.get(x) is not None and k[x] < 0.75] + [
        x for x in (f.get("needs_review") or []) if x in KEY_FIELDS
    ]
    if not (f.get("first_name") or f.get("last_name")):
        low.append("name")
    if not f.get("company"):
        low.append("company")
    ov = f.get("overall_confidence")

    # round 21 (datamanager r20): faster AI line. A field that proves itself (a valid email on the website's domain, a full
    # 10-digit phone, an address that splits into street/city/state/zip) doesn't need the slow AI look
    def _proven(x):
        try:
            if x == "emails":
                d_ = _site_domain(str(f.get("website") or ""))
                return (
                    bool(d_)
                    and bool(f.get("emails"))
                    and all(
                        not email_syntax(e) and (e.lower().rsplit("@", 1)[1] == d_ or e.lower().endswith("." + d_))
                        for e in f["emails"]
                    )
                )
            if x == "phones":
                return (
                    bool(f.get("phones"))
                    and all(len(_digits(p.get("number"))) in (10, 11) for p in f["phones"])
                    and "phones" not in hard_errors(f)
                )
            if x == "address":
                return address_validates(f.get("address")) and "address" not in garbled_errors(f)
        except Exception:
            return False
        return False

    low = [x for x in low if not _proven(x)]
    if low or (ov is not None and ov < 0.8):
        return sorted(set(low)) or ["overall"]
    return None


AI_OFF = "AI check is off right now. Scanning still works."
_RAW = re.compile(r"URLError|Errno|refused|Traceback|Exception|Error:|urlopen|HTTPConnection|socket", re.I)


def calm_ai_detail(d):
    """Round 20 (a): older cards may still hold a raw error ('URLError Errno 111 ...'); show the calm line instead.
    The AI's own answer stays on the server: attention() tells the page what differs."""
    if isinstance(d, dict):
        d = {k: x for k, x in d.items() if k != "read"}
    if isinstance(d, dict) and isinstance(d.get("error"), str) and _RAW.search(d["error"]):
        d = dict(d, error=AI_OFF, offline=True)
    return d


def ai_available():
    try:
        from . import vlm

        return vlm.available(timeout=1.0)
    except Exception:
        return False


def ai_coming():
    """The model doesn't answer yet, but its server is there and loading it."""
    from . import cloud, vlm, ai_helper

    if cloud.selected():
        return False  # the model on this computer isn't asked
    return ai_helper.running() or vlm.loading()


def maybe_ai_check(cid, force=False, waited=False):
    """waited: the card was in the AI line before a restart, so it goes back in line whether or not the AI answers already."""
    if auth.get_setting("ai_check_enabled") != "1" and not force:
        return "off"
    c = store.get(cid)
    if not c or c["status"] != "pending" or not c.get("image"):
        return "skip"
    # AIFILL: every pending card with a photo is read in full (not only the doubted ones); QR cards are exact already
    if not force and (c["fields"].get("sources") or {}).get("qr"):
        return "not needed"
    why = ["requested"] if force else (ai_reason(c["fields"]) or ["read"])
    if not (waited or ai_available() or ai_coming()):
        set_meta(cid, ai_status="unavailable")
        return "unavailable"
    if meta(cid).get("ai_status") == "checking":
        return "queued"
    # round 7 (reviewer r7): automatic checks must not starve behind manual ones. Priority = the card's turn in ITS batch
    # (round-robin across people, round 13); a manual request jumps 3 turns ahead, not ahead of everything.
    # round 13 (coordinator r5 N1): the turn is counted per PERSON (whoever scanned the card), so one tester's big stack
    # can't push everyone else's cards back; inside one person's line the oldest card goes first (queue order).
    if cid in AI_WAIT:  # round 14 (skeptic r12): asking again never moves a waiting card back or uses up another turn
        old = AI_WAIT[cid]
        d_ = json.loads(meta(cid).get("ai_detail") or "{}")
        if force and not d_.get("manual"):  # a manual request on an automatic check: same 3 turns ahead, once
            AI_WAIT[cid] = (max(0, old[0] - 3), old[1])
            AI_Q.put((AI_WAIT[cid][0], old[1], cid, ["requested"]))
            set_meta(cid, ai_detail=json.dumps(d_ | {"manual": True}))
        return "already"
    r_ = (
        db()
        .execute("SELECT reviewer FROM card_history WHERE card_id=? AND action='scanned' ORDER BY id LIMIT 1", (cid,))
        .fetchone()
    )
    b = "u:" + (r_[0] if r_ and r_[0] else (meta(cid).get("batch") or ""))
    # a late starter joins at the current turn
    AI_TURN[b] = max(AI_TURN.get(b, 0), min((v[0] for v in list(AI_WAIT.values())), default=0)) + 1
    prio = max(0, AI_TURN[b] - (3 if force else 0))
    key = (prio, next(AI_SEQ))
    if cid in AI_WAIT and AI_WAIT[cid][0] <= key[0] and not force:
        return "queued"
    AI_WAIT[cid] = key
    set_meta(
        cid, ai_status="queued", ai_detail=json.dumps({"why": why, "queued_at": time.time(), "manual": bool(force)})
    )
    AI_Q.put((prio, key[1], cid, why))
    return "queued"


def _ai_blocker(cid, c, v0):
    """AIFILL: why may the model's reading NOT be written to the card ("" = it may; else it is only suggested)? Asked twice: before
    the re-OCR and under WRITE_LOCK. The answer is a short code, never a card value. Only the first, untouched reading applies: a person's edit or confirmation, an unsaved draft, a changed
    version, a decided/archived/exported card, or anything in the history beyond the scan (a merge from a duplicate, a back
    photo, an earlier applied reading: pipeline.scan(front photo) would silently drop those details) means suggestions."""
    m = meta(cid)
    f = c["fields"]
    if c["status"] != "pending":
        return "decided"
    if m.get("archived"):
        return "archived"
    if m.get("exported") or cid in sent_ids():
        return "exported"
    if card_version(c) != v0:
        return "version"
    if f.get("confirmed_ok"):
        return "confirmed"  # confirmed_ok: "This is correct" (confirm_correct) leaves no field_sources mark
    if any(str(x).startswith(("edited", "confirmed")) for x in sources(cid).values()):
        return "edited"
    if db().execute("SELECT 1 FROM drafts WHERE card_id=?", (cid,)).fetchone():
        return "draft"
    for a_, d_ in db().execute("SELECT action, detail FROM card_history WHERE card_id=?", (cid,)):
        if a_ == "scanned":
            continue
        try:
            applied = bool(json.loads(d_ or "null").get("applied"))
        except Exception:
            applied = True
        if a_ != "ai_checked" or applied:
            return "history"
    return ""


_nv = lambda v: (
    None if v is None or (isinstance(v, (str, list)) and not v) else v
)  # only None, "" and [] are empty (0 and False are values)
# compared as JSON text: False is not 0
_same = lambda a, b: json.dumps(_nv(a), sort_keys=True, default=str) == json.dumps(_nv(b), sort_keys=True, default=str)
_AI_META = (
    "confidence",
    "overall_confidence",
    "needs_review",
    "ocr_conf",
    "fallback_reason",
    "sources",
    "email_evidence",
    "consistency",
    "consistency_notes",
    "suggestions",
    "vlm_fields",
    "auto_fixed",
    "boxes",
    "photo",
)  # what pipeline.scan computes ABOUT the values


def _ai_apply(cid, c, r, why, secs, read=None, by=None):
    """AIFILL: the card's fields become what pipeline.scan(photo, vlm_result=answer) gave (merge confidences and needs_review
    included, so fields where rules and model disagree show 'Check'). Each changed field's source is 'ai': low_fields counts
    only edited*/confirmed*, and lists every 'ai' field as Check, so a person still has to look. Caller holds WRITE_LOCK + tx and has checked _ai_blocker."""
    f = c["fields"]
    g = dict(r["fields"]) if isinstance(r, dict) and isinstance(r.get("fields"), dict) else {}
    if (
        not all(k in g for k in ("first_name", "last_name", "emails", "phones"))
        or not isinstance(g["emails"], list)
        or not isinstance(g["phones"], list)
    ):
        return False  # a re-read without the core keys is not a reading to store: suggestions instead
    if fields_shape_problem({k: v for k, v in g.items() if k in TEXT_FIELDS + ("emails", "phones", "social")}):
        return False  # the shape every written value must have
    # a line break in the AI's address is a separator, never glue ('State RdCuyahoga')
    for k in ("address", "other_address"):
        if isinstance(g.get(k), str):
            g[k] = re.sub(r"\s*[\r\n]+\s*", ", ", g[k]).strip(" ,")
    # what the first reading found out about the photo stays: the photo it saved is upright, so this one saw no turn
    photo = g.pop("photo", None) or {}
    if photo.pop("turn", None):
        g["boxes"] = {}  # a card from before photos were saved upright: read turned, but its photo stays as it is
    if f.get("photo") or photo:
        g["photo"] = f.get("photo") or photo
    changed = {
        k: {"from": f.get(k), "to": g.get(k)}
        for k in QR_KEYS + ("credentials", "other_address")
        if not _same(f.get(k), g.get(k))
    }
    # the whole fields map is replaced, so every VALUE key that differs (also one outside the review form that the re-read drops)
    # is recorded with its before value in the history row; only scan metadata (confidences, flags, boxes ...) is left out
    lost = {
        k: {"from": f.get(k), "to": g.get(k)}
        for k in (f.keys() | g.keys()) - set(_AI_META) - set(changed)
        if not _same(f.get(k), g.get(k))
    }
    if payload_problems({k: v["to"] for k, v in changed.items() if v["to"]}):
        return False  # same check as every other write of a value; suggestions instead
    src = sources(cid)
    for k in changed:
        src[k] = "ai"
    store.update(cid, fields=g)
    set_meta(
        cid,
        field_sources=json.dumps(src),
        ai_status="checked",
        ai_detail=json.dumps(
            {
                "why": why,
                "diff": changed,
                "changed": list(changed),
                "applied": True,
                "seconds": secs,
                "finished": time.time(),
                "read": read or {},
            }
        ),
    )
    log(
        cid,
        "AI",
        "ai_checked",
        detail={"changed": changed | lost, "applied": True, "seconds": secs} | _ai_differs(g, src, read) | (by or {}),
    )
    return True


def _ai_sent(cid, by):
    """A cloud service got the card but no reading came back: the history says so, once for each service."""
    try:
        if by and not any((h["detail"] or {}).get("service") == by["service"] for h in history(cid)):
            log(cid, "AI", "ai_checked", detail={"changed": {}, "failed": True} | by)
    except Exception as e:  # the card must still leave the state "checking"
        print(f"AI check: history of card {cid} not written: {e!r}", flush=True)


def _ai_run(cid, why):
    """Runs the vision model on the whole card (AIFILL: all fields, no hints, so one answer serves both outcomes). If the card
    is still untouched the reading is APPLIED (_ai_blocker); otherwise the differences are stored as SUGGESTIONS only: the
    reviewer accepts or keeps each value in the review screen (so typed, unsaved edits can never be overwritten)."""
    from . import vlm, merge

    by = {}  # {"service": name} when a cloud service got the card
    det = {}  # when it was put in the line, and who asked: kept if it has to go back there
    try:
        started = time.time()
        try:
            det = json.loads(meta(cid).get("ai_detail") or "{}")
        except ValueError:
            pass
        set_meta(cid, ai_status="checking", ai_detail=json.dumps({"why": why, "started": started}))
        c = store.get(cid)
        p = os.path.join(UP, os.path.basename(c.get("image") or ""))
        if not os.path.isfile(p):
            set_meta(cid, ai_status="skipped", ai_detail=json.dumps({"why": why, "note": "photo missing"}))
            return
        v0 = card_version(c)  # the card as the read starts: a change meanwhile turns the result into suggestions
        with open(p, "rb") as fh:
            data = fh.read()
        vlm.LAST.pop("service", None)
        try:
            v = vlm.extract(data, c["raw_text"] or "")
        finally:
            if vlm.LAST.get("service"):
                by = {"service": vlm.LAST["service"]}
        if by:
            AI_PAUSE["n"] = 0  # the service answers again
        read = _ai_read(v)
        r = None
        why_not = ""  # why_not: a short code (never a card value) for a reading that was NOT applied: kept in ai_detail, the history row and the console
        if not v or not isinstance(v, dict) or v.get("_error"):  # {}: the answer had no JSON in it
            why_not = "bad_answer"
        elif blk := _ai_blocker(cid, store.get(cid), v0):
            why_not = "touched:" + blk  # cheap pre-check: no re-OCR for a card that will only get suggestions
        else:
            try:
                # the pipeline's own merge and the steps after it (outside the lock)
                r = scan_limited(data, None, vlm_result=v) or None
            except Exception as e:
                if reader.STOPPING.is_set():
                    raise
                print(f"AI apply: re-read failed on card {cid}: {type(e).__name__}: {str(e)[:200]}", flush=True)
            if r is None:
                why_not = "reread_failed"
        secs = round(time.time() - started, 1)
        with WRITE_LOCK, store.tx():
            # cancelled meanwhile (the card was approved/rejected during the check)
            if meta(cid).get("ai_status") != "checking":
                log(
                    cid,
                    "AI",
                    "ai_checked",
                    detail={"changed": {}, "suggested": [], "seconds": secs, "cancelled": True} | by,
                )
                return
            c = store.get(cid)
            if r is not None:
                blocker = _ai_blocker(cid, c, v0)
                if blocker:
                    why_not = "touched_during:" + blocker
                elif _ai_apply(cid, c, r, why, secs, read, by):
                    AI_RETRIES.pop(cid, None)
                    return
                else:
                    why_not = "bad_value"
            if why_not:
                print(f"AI reading not applied on card {cid}: {why_not}", flush=True)
            f = c["fields"]
            g = merge.merge(f, v, c["raw_text"] or "")
            # a line break in the AI's address is a separator, never glue ('State RdCuyahoga')
            for k in ("address", "other_address"):
                if isinstance(g.get(k), str):
                    g[k] = re.sub(r"\s*[\r\n]+\s*", ", ", g[k]).strip(" ,")
            from . import consistency as _cons, plausibility as _plaus

            _cons.apply(g)
            _plaus.apply(g)  # audit 2026-10: flags describe the merged values (merge() is pure: f is untouched)
            src = sources(cid)
            edited = {k for k, x in src.items() if str(x).startswith("edited")}
            if "first_name" in edited or "last_name" in edited:
                edited.add("name")
            try:
                rej = json.loads(meta(cid).get("ai_rejected") or "{}")
            except Exception:
                rej = {}
            # round 7 (reviewer r7): a value the person already declined ("Keep current") is not offered again
            changed = {
                k: {"from": f.get(k), "to": g.get(k), "edited_by_person": k in edited}
                for k in QR_KEYS + ("credentials", "other_address")
                if k in g
                and g.get(k) != f.get(k)
                and json.dumps(rej.get(k), sort_keys=True) != json.dumps(g.get(k), sort_keys=True)
                and not (k in garbled_errors(dict(f, **{k: g.get(k)})) and k not in garbled_errors(f))
            }  # round 20: never offer a garbled value over a clean one
            set_meta(
                cid,
                ai_status="suggested" if changed else "checked",
                ai_detail=json.dumps(
                    {
                        "why": why,
                        "diff": changed,
                        "changed": [],
                        "applied": False,
                        "seconds": secs,
                        "finished": time.time(),
                        "read": read,
                    }
                    | ({"not_applied": why_not} if why_not else {})
                ),
            )
            log(
                cid,
                "AI",
                "ai_checked",
                detail={"changed": {}, "suggested": list(changed), "seconds": secs}
                | ({"not_applied": why_not} if why_not else {})
                | _ai_differs(f, src, read)
                | by,
            )
    except Exception as e:
        if getattr(e, "sent", True):
            _ai_sent(cid, by)
        if reader.STOPPING.is_set():
            return  # the app is closing (and the AI with it): still 'checking', so the next start reads this card
        kind = getattr(e, "kind", None)
        if kind in ("limited", "off") and _ai_later(cid, e, why, det):  # off: switched off while the card was prepared
            return "later"
        slow = isinstance(e, TimeoutError) or "timed out" in str(e).lower()
        refused = (
            "refused" in str(e).lower()
            or "urlerror" in type(e).__name__.lower()
            or "connection" in str(e).lower()
            or getattr(e, "code", None) == 503  # the server is there but still loading the model
        )
        # technical detail: console only
        print(f"AI check error on card {cid}: {type(e).__name__}: {str(e)[:200]}", flush=True)
        # round 20 (a): never show 'URLError Errno 111' on a card
        if kind == "limited":
            msg, refused = "The cloud service is limiting requests. Nothing changed. Try again later.", False
        elif slow:
            msg = "The AI was too busy to answer. Nothing changed. Try again later."
        elif refused:
            msg = AI_OFF
        else:
            msg = "The AI check hit a problem. Nothing changed. Scanning still works."
        n = AI_RETRIES.get(cid, 0)
        if refused and n < 3:  # round 7: the AI server restarting -> retry by itself, and say so
            AI_RETRIES[cid] = n + 1
            wait = 60 * (n + 1)
            set_meta(
                cid,
                ai_status="failed",
                ai_detail=json.dumps({"why": why, "error": AI_OFF, "offline": True, "retrying": True}),
            )

            def _again(cid=cid, why=why, n=n):
                c_ = store.get(cid)
                if c_ and c_["status"] == "pending" and meta(cid).get("ai_status") == "failed":
                    key = (0, next(AI_SEQ))
                    AI_WAIT[cid] = key
                    set_meta(
                        cid,
                        ai_status="queued",
                        ai_detail=json.dumps({"why": why, "queued_at": time.time(), "manual": True, "retry": n + 1}),
                    )
                    AI_Q.put((0, key[1], cid, why))

            t_ = threading.Timer(wait, _again)
            t_.daemon = True
            t_.start()
        else:
            set_meta(
                cid,
                ai_status="busy" if slow else "failed",
                ai_detail=json.dumps({"why": why, "error": msg, "offline": refused}),
            )
        return
    AI_RETRIES.pop(cid, None)


AI_MANUAL = {}  # user id -> recent manual-check times (round 13 rate limit)
AI_MANUAL_MAX, AI_MANUAL_WINDOW = 6, 600


@router.post("/api/cards/{cid}/ai-check")
def ai_check_now(cid: CardId, request: Request):
    # round 13 (skeptic r11 R11-3): only cards the person can see in the queue (exists, not archived), and a per-user limit
    if not store.get(cid):
        return JSONResponse({"error": "Card not found."}, 404)
    if auth.get_setting("ai_check_enabled") != "1":
        return JSONResponse(
            {"error": "The AI double-check is switched off (Admin → Settings → AI double-check).", "need": "ai_off"},
            409,
        )
    if meta(cid).get("archived"):
        return JSONResponse({"error": f"Card #{cid} is archived: it can't be AI-checked.", "need": "archived"}, 409)
    u = (getattr(request.state, "user", None) or {}).get("id")
    now = time.time()
    t_ = [x for x in AI_MANUAL.get(u, []) if now - x < AI_MANUAL_WINDOW]
    # round 14: asking again for a card already in line is never limited
    again = cid in AI_WAIT or meta(cid).get("ai_status") == "checking"
    if len(t_) >= AI_MANUAL_MAX and not again:
        return JSONResponse(
            {
                "error": f"You asked for {AI_MANUAL_MAX} AI checks in the last {AI_MANUAL_WINDOW // 60} minutes. Wait a few minutes; the AI checks cards one at a time.",
                "need": "rate_limited",
            },
            429,
        )
    r = maybe_ai_check(cid, force=True)
    if r not in ("unavailable", "skip", "already") and not again:
        t_.append(now)
    if r == "already":
        r = "queued"
    AI_MANUAL[u] = t_
    if r == "unavailable":
        return JSONResponse(
            {"error": "The AI double-check isn't running on this computer (vision server not started)."}, 503
        )
    if r == "skip":
        return JSONResponse({"error": "Only pending cards with a photo can be AI-checked."}, 409)
    return {"status": r} | ai_progress(cid)


@router.post("/api/cards/{cid}/ai-decide")
def ai_decide(cid: CardId, request: Request, body: dict = Body(...)):
    with WRITE_LOCK, store.tx():
        try:
            return _ai_decide(cid, request, body)
        finally:
            _seal()


def _ai_decide(cid, request, body):
    """body: {choices: {field: "accept"|"reject"}, version}. 'accept' puts the AI value in, 'reject' keeps/restores the earlier value.
    Goes through the normal edit path (snapshot, undo, history, re-export flag). Round 7: needs the card version; an empty or
    unknown choice list changes nothing (skeptic R7-6: all([]) used to mark a queued check as 'checked')."""
    c = store.get(cid)
    m = meta(cid)
    if not c:
        raise HTTPException(404, "Card not found")
    if m.get("archived"):
        return _archived_409(cid)
    ch_ = (
        {k: v for k, v in (body.get("choices") or {}).items() if v in ("accept", "reject")}
        if isinstance(body.get("choices"), dict)
        else {}
    )
    if not ch_:
        return JSONResponse({"error": "No AI suggestion was chosen: nothing changed.", "need": "choices"}, 400)
    vp = _version_problem(c, body.get("version"), cid)
    if vp is not None:
        return vp
    try:
        det = json.loads(m.get("ai_detail") or "{}")
    except Exception:
        det = {}
    # the AI filled this card in: there is nothing to decide, a person edits the field to change it
    if det.get("applied"):
        return JSONResponse(
            {
                "error": "The AI already filled this card in: nothing to decide. Edit a field to change it.",
                "need": "stale_suggestion",
                "fields": list(ch_),
            },
            409,
        )
    diff = det.get("diff") or {}
    fields = {}
    made = {}
    stale = []
    for k, choice in (body.get("choices") or {}).items():
        if k not in diff or choice not in ("accept", "reject"):
            continue
        # a suggestion expires once decided, once the card is decided, or once the value it was made for has changed (R6-6)
        # skeptic R8-6: already decided -> stale, like a repeated accept
        if choice == "reject" and k in (det.get("decided") or {}):
            stale.append(k)
            continue
        if (
            choice == "accept"
            and (c["status"] != "pending" or k in (det.get("decided") or {}) or c["fields"].get(k) != diff[k]["from"])
            and not (body.get("record_only") and k not in (det.get("decided") or {}) and c["status"] == "pending")
        ):
            stale.append(k)
            continue
        if (
            choice == "accept"
            and body.get("record_only")
            and c["fields"].get(k) != diff[k]["from"]
            and c["fields"].get(k) != diff[k]["to"]
        ):
            stale.append(k)
            continue  # record_only can't skip the value-changed expiry
        want = diff[k]["to"] if choice == "accept" else diff[k]["from"]
        if choice == "accept" and c["fields"].get(k) != want:
            fields[k] = want
        det.setdefault("decided", {})[k] = choice
        made[k] = choice
    if not made and not stale:  # skeptic R8-6: choices only for fields the AI made no suggestion for
        return JSONResponse(
            {
                "error": "The AI made no suggestion for that field: nothing changed.",
                "need": "stale_suggestion",
                "fields": list(ch_),
            },
            409,
        )
    bad = payload_problems(fields)
    if bad:
        return JSONResponse({"error": "The AI value can't be used: " + "; ".join(bad.values()), "need": "fix"}, 422)
    # record_only: the browser put the value in the form; the person saves it
    if fields and not body.get("record_only"):
        r = _update(cid, request, {"fields": fields, "note": c.get("note")}, internal=True)
        if isinstance(r, JSONResponse):
            return r
    src = sources(cid)
    rv = request.state.user["initials"]
    try:
        rej = json.loads(m.get("ai_rejected") or "{}")
    except Exception:
        rej = {}
    for k, ch in made.items():
        if ch == "reject":
            if not str(src.get(k, "")).startswith("edited"):
                src[k] = "confirmed:" + rv
            rej[k] = diff[k]["to"]
    set_meta(cid, ai_rejected=json.dumps(rej))
    set_meta(cid, field_sources=json.dumps(src))
    det["resolved"] = bool(diff) and all(k in det.get("decided", {}) for k in diff)
    set_meta(cid, ai_detail=json.dumps(det), ai_status=("checked" if det["resolved"] else meta(cid).get("ai_status")))
    _ai_settle(cid)
    if made:
        log(cid, rv, "ai_suggestion", detail=made)
    if stale and not made:
        return JSONResponse(
            {
                "error": "This AI suggestion is out of date. Nothing changed. Check with AI again if needed.",
                "need": "stale_suggestion",
                "fields": stale,
            },
            409,
        )
    return card(cid, request.state.user) | ({"stale": stale} if stale else {})


def _ai_settle(cid, saved=False):
    """Round 9 (coordinator N5): a card no longer stays at ai_status 'suggested' once nothing is left to decide.
    A suggestion is open while it is undecided AND the field still holds the value it was made for. A person's Save
    (after 'Keep current' or editing) records every still-open suggestion as kept, and a decided card has none open."""
    m = meta(cid)
    if m.get("ai_status") != "suggested":
        return
    c = store.get(cid)
    if not c:
        return
    try:
        det = json.loads(m.get("ai_detail") or "{}")
    except Exception:
        return
    diff = det.get("diff") or {}
    dec = det.setdefault("decided", {})
    still = [k for k in diff if k not in dec and c["fields"].get(k) == diff[k]["from"]]
    if still and (saved or c["status"] != "pending"):
        for k in still:
            dec[k] = "kept"
        still = []
    for k in diff:
        if k not in dec and c["fields"].get(k) != diff[k]["from"]:
            dec[k] = "accepted" if c["fields"].get(k) == diff[k]["to"] else "changed"
    if not still:
        det["resolved"] = True
        set_meta(cid, ai_status="checked", ai_detail=json.dumps(det))


@router.post("/api/validate")
def validate_api(request: Request, body: dict = Body(...)):
    """Same checks as approval, for every field approval checks (skeptic R7-7: other_address, department, credentials, social)."""
    f = {
        "first_name": "",
        "last_name": "",
        "title": "",
        "company": "",
        "website": "",
        "address": "",
        "department": "",
        "credentials": "",
        "other_address": "",
        "note": "",
        "emails": [],
        "phones": [],
        "social": [],
    }
    bad = fields_shape_problem(body.get("fields"))
    if bad:
        return JSONResponse({"error": bad, "need": "fix"}, 422)
    _apply_fields(f, body.get("fields") or {})
    if isinstance(body.get("note"), str):
        f["note"] = body["note"]
    try:  # round 21: values a reviewer confirmed as correct ('This is correct') stay confirmed while unchanged
        c_ = store.get(int(body.get("card_id"))) if str(body.get("card_id") or "").isdigit() else None
        if c_ and can_see(getattr(request.state, "user", None), c_["id"]):
            for k_ in ("confirmed_ok", "confirmed_meta"):
                if isinstance(c_["fields"].get(k_), dict):
                    f[k_] = c_["fields"][k_]
    except Exception:
        pass
    hard = hard_errors(f)
    adm = (getattr(request.state, "user", None) or {}).get("role") == "admin"
    admin_can = [k for k in overridable(f) if k in hard]  # v0.4.7 #4: what an admin could confirm
    over = [k for k in admin_can if adm or k not in ADMIN_OVERRIDE]
    return {"errors": validate(f), "hard": hard, "overridable": over, "admin_can": admin_can}


@router.post("/api/cards/{cid}/confirm-correct")
def confirm_correct(cid: CardId, request: Request, body: dict = Body(...)):
    """Round 21 (mctrade-admin r20): a hard 'looks misread' check can be wrong (www2., smithlaw/smithlaws). The reviewer
    says 'This is correct' for one field: that exact saved value is accepted from then on, and the audit says who did it."""
    # Round 22 (skeptic r21 M1/M2, mctrade-admin r21 M1/M2): body {field, value, version}; archived cards and stale versions
    # are refused; the exact value the reviewer saw must still be the saved one; admin-only for email/website/address.
    with WRITE_LOCK, store.tx():
        c = store.get(cid)
        if not c:
            return JSONResponse({"error": "Card not found."}, 404)
        if meta(cid).get("archived"):
            return _archived_409(cid)
        k = str(body.get("field") or "")
        fk = "first_name" if k == "name" else k
        if k not in OVERRIDABLE:
            return JSONResponse({"error": "This check can't be overridden."}, 400)
        u = request.state.user
        f = c["fields"]
        g = garbled_errors({**f, "confirmed_ok": {}})
        # v0.4.1 #8 (reviewer #5): a company that only LOOKS misread can be confirmed too
        soft_ = k == "company" and k not in g and company_soft_hint(f)
        if soft_:
            g = dict(g, company=soft_)
        # v0.4.7 #4 (skeptic F6): "An admin needs to confirm this." only when there IS something to confirm on the saved card
        if k in g and k in ADMIN_OVERRIDE and u.get("role") != "admin":
            auth.alog(
                u.get("username"),
                f"#{cid} {LABEL.get(fk, fk)}: reviewer confirm refused (an admin needs to confirm this)",
            )  # v0.4.7 #9: card kind, card id
            return JSONResponse({"error": "An admin needs to confirm this.", "need": "admin"}, 403)
        vp = _version_problem(c, body.get("version"), cid)
        if vp:
            return vp
        if "value" not in body or json.dumps(body.get("value"), sort_keys=True) != json.dumps(
            f.get(fk), sort_keys=True
        ):
            return JSONResponse(
                {
                    "error": "The saved value is different from the one you checked. Reload the card and check again.",
                    "need": "stale",
                },
                409,
            )
        if k not in g:
            return JSONResponse(
                {"error": "Nothing to confirm: save the card first, then confirm the saved value."}, 409
            )
        if not soft_ and k not in overridable(f):
            return JSONResponse(
                {"error": "This value can't be confirmed (it looks like a formula or code). Fix it."}, 400
            )
        ok = dict(f.get("confirmed_ok") or {})
        val = json.dumps(f.get(fk), sort_keys=True)
        cm = dict(f.get("confirmed_meta") or {})
        if ok.get(fk) == val and fk in valid_confirmations(f):
            # replay: no duplicate audit rows
            return {"ok": True, "field": fk, "already": True, "version": card_version(c)}
        # round 23 (datamanager r22 H1): a reason is always required
        why_, bad_ = clean_reason(body.get("reason") or "")
        if bad_:
            return JSONResponse(
                {
                    "error": bad_
                    if body.get("reason")
                    else "Say why it is correct (e.g. “printed like this on the card”).",
                    "need": "reason",
                },
                422,
            )
        ok[fk] = val
        cb = dict(f.get("confirmed_by") or {})
        cb[fk] = u["initials"]
        cm[fk] = {
            "user": u["username"],
            "by": u["initials"],
            "role": u.get("role"),
            "reason": why_,
            "value": val,
            "ts": time.time(),
        }
        store.update(
            cid,
            fields=f | {"confirmed_ok": ok, "confirmed_by": cb, "confirmed_meta": cm},
            status=c["status"],
            reviewer=c.get("reviewer"),
            note=c.get("note"),
        )
        rv = _who(request)
        log(
            cid,
            rv,
            "hard_check_override",
            detail={"field": fk, "value": f.get(fk), "check": g[k], "reason": why_, "user": u["username"]},
        )
        na_settle(cid, rv)
        # round 24 (datamanager/mctrade-admin r23 L2): one audit row per confirm (the card-history row above)
        return {"ok": True, "field": fk, "version": card_version(store.get(cid))}


@router.post("/api/cards/{cid}/needs-admin")
def needs_admin(cid: CardId, request: Request, body: dict = Body(default={})):
    """v0.4.6 #3: one click on a blocked card: 'Needs admin' flags it, with the reason, for the admin's 'Needs admin' filter.
    {clear: true} takes the flag off (whoever set it, or an admin). Approving or rejecting the card clears it too."""
    if not isinstance(body, dict):
        return JSONResponse({"error": "Send a JSON object."}, 422)
    u = request.state.user
    with WRITE_LOCK, store.tx():
        c = store.get(cid)
        if not c:
            return JSONResponse({"error": "Card not found."}, 404)
        if meta(cid).get("archived"):
            return _archived_409(cid)
        cur = _na(meta(cid))
        if body.get("clear") is True:
            if cur and not is_admin(u) and cur.get("user") != u.get("username"):
                return JSONResponse({"error": "Only an admin can take this off."}, 403)
            if cur:
                set_meta(cid, needs_admin=None)
                log(cid, u["initials"], "needs_admin_cleared")  # v0.4.8 #6: one audit row (the card history)
            return {"ok": True, "needs_admin": None}
        if c["status"] != "pending":
            return JSONResponse({"error": "Only a pending card can be sent to an admin."}, 409)
        hard = hard_errors(c["fields"])
        # v0.4.7 #4: the default reason is short and whole ("Email, Website: looks misread"), never cut mid-sentence;
        # a second, different reason is ADDED to the first one, not put in its place
        why = (
            clean_note(str(body.get("reason") or "").strip()[:300])
            or clean_note(na_reason(hard, c["fields"]))
            or "asked for an admin"
        )
        if cur and why in [x.strip() for x in str(cur.get("reason") or "").split(" · ")]:
            return {"ok": True, "needs_admin": cur, "already": True}
        if cur and cur.get("reason"):
            why = (cur["reason"] + " · " + why)[:1000]
        v = {
            "reason": why,
            "by": u["initials"],
            "user": u.get("username"),
            "ts": time.time(),
            "fields": sorted(set(hard) | set((cur or {}).get("fields") or [])),
        }
        set_meta(cid, needs_admin=json.dumps(v))
        log(cid, u["initials"], "needs_admin", detail={"reason": why})  # v0.4.8 #6: one audit row
        return {"ok": True, "needs_admin": v}


def clip(s, n=40):
    """v0.4.9 #10: shorten to about n characters at a word boundary, ending in '…' (never mid-word)."""
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    if len(s) <= n:
        return s
    cut = s[: n + 1].rsplit(" ", 1)[0] if " " in s[: n + 1] else s[:n]
    return cut.rstrip(" ,;:·-") + "…"


def na_reason(hard, f=None):
    """v0.4.7 #4: 'First name “Morg4n”, Email: looks misread' (short: field names and short values, never cut mid-sentence)."""
    if not hard:
        return ""

    def one(k):
        fk = "first_name" if k == "name" else k
        v = (f or {}).get(fk)
        v = v[0] if isinstance(v, list) and v and isinstance(v[0], str) else v
        if not (isinstance(v, str) and v.strip()):
            return LABEL.get(fk, fk)
        # v0.4.9 #10 (mctrade-admin F3): cut at a word with "…", and the misread word itself is never the part cut off
        bad_ = [w for w in re.findall(r"“([^”]{2,40})”", str(hard.get(k) or "")) if w in v and w != v]
        cv = clip(v, 40)
        if bad_ and bad_[-1] not in cv:
            cv = clip(v, max(8, 38 - len(bad_[-1]))).rstrip("…").rstrip() + " … " + bad_[-1]
        return LABEL.get(fk, fk) + f" “{cv}”"

    fields_ = ", ".join(dict.fromkeys(one(k) for k in hard))
    if all("misread" in str(v) or "missing" in str(v) for v in hard.values()):
        return fields_ + ": looks misread"
    return fields_ + ": check the photo"


def na_settle(cid, who="system"):
    """v0.4.7 #4 (mctrade-admin N3, skeptic F3): 'Needs admin' comes off by itself once nothing blocks the card any more
    (an admin confirmed it, or someone fixed it). Returns True when it was cleared."""
    m_ = meta(cid)
    na_ = _na(m_) or {}
    if not m_.get("needs_admin"):
        return False
    # a flag set without a block stays until someone takes it off; v0.4.8 #6 (#906): an OLD flag (v0.4.6, no "fields" kept) goes once nothing blocks
    if not na_.get("fields") and "fields" in na_:
        return False
    c_ = store.get(cid)
    if not c_ or hard_errors(c_["fields"]):
        return False
    set_meta(cid, needs_admin=None)
    log(cid, who, "needs_admin_cleared", detail={"why": "nothing left to confirm"})
    return True


def na_sweep():
    """v0.4.8 #6 (mctrade-admin: #906 still counted in "4 waiting for admin"): at start, flags with nothing left to confirm come off."""
    n = 0
    try:
        rows = (
            db()
            .execute(
                "SELECT m.card_id FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.needs_admin IS NOT NULL AND c.status='pending'"
            )
            .fetchall()
        )
        for (cid,) in rows:
            with WRITE_LOCK, store.tx():
                if na_settle(cid):
                    n += 1
    except Exception as e:
        print("needs-admin sweep skipped:", e)
    return n


def confirmed_lines(f):
    """Round 23: '#621 Email confirmed by QA: x (reason)' lines for the READ-ME / extra columns: only confirmations that
    still pass today's rules (valid_confirmations), with the value in plain words."""
    ok = valid_confirmations(f)
    cm = f.get("confirmed_meta") if isinstance(f.get("confirmed_meta"), dict) else {}
    return [
        f"{LABEL.get(k, k)} confirmed by {cm[k].get('by')}: {_fmtv(f.get(k))} ({cm[k].get('reason')})"
        for k in sorted(ok)
    ]


@router.post("/api/admin/ai/skip-waiting")
def ai_skip_waiting(request: Request):
    """Round 22: busy event: an admin skips every AI check that is still WAITING (a running one finishes). Cards stay
    pending and can still be checked one by one with 'Ask the AI'."""
    n = 0
    for cid in list(AI_WAIT):
        AI_WAIT.pop(cid, None)
        n += 1
        set_meta(cid, ai_status="skipped", ai_detail=json.dumps({"note": "AI check skipped by an admin (busy event)"}))
    auth.alog(request.state.user["username"], f"skipped {n} waiting AI {'check' if n == 1 else 'checks'} (busy event)")
    return {"ok": True, "skipped": n}


@router.get("/api/ai/status")
def ai_status():
    from . import cloud

    return {
        "enabled": auth.get_setting("ai_check_enabled") == "1",
        "available": ai_available(),
        "queue": ai_queue(),
        "cloud_service": cloud.service(),
    }


# ---------------------------------------------------------------- cards
def _name_index(cards):
    """Round 15 (speed): one first+last index for the whole list, so attention() is O(1) per card instead of O(n)."""
    by = {}
    for c in cards:
        n = _nm(c.get("fields"))
        if n and " " in n:
            by.setdefault(n, []).append(c)
    return by


def _search_text(c, m):
    """What the queue's search looks through: every text on the card as name_key writes it (no accents, capitals or
    punctuation), and its phones without spaces, with the country code ('13305557391x204'). Not from name_key's cache: that
    would keep the details of a deleted card in memory."""
    f, words = c["fields"], [c.get("note"), m.get("filename")]
    for k in LABEL:
        if k not in ("name", "note", "phones"):
            words += f[k] if isinstance(f.get(k), list) else [f.get(k)]
    nums = [str(p.get("number") or "").strip() for p in f.get("phones") or []]
    nums = [("" if n.startswith(("+", "1")) else "1") + re.sub(r"[\W_]", "", n.lower()) for n in nums if n]
    # an extension is found as x204 and as ext. 204, whichever the card has
    nums += [f"x{m[1]} ext{m[1]}" for n in nums if (m := re.search(r"[a-z](\d+)$", n))]
    return " ".join([_search_key(" ".join(str(w) for w in words if w)), *nums])


def _search_key(s):
    return mctrade_sync.name_key.__wrapped__(s.replace("´", ""))  # typed for an apostrophe; NFKD makes it a space


def _search(cards, metas, q):
    """The cards that have every word of q somewhere, in any order. '#12' is card 12 only; '12' also finds it."""
    n = re.fullmatch(r"(#?)\s*(\d+)", q.strip())
    if n and n[1]:
        return [c for c in cards if str(c["id"]) == n[2]]
    words = {w for w in map(_search_key, q.split()) if w}

    def hit(c):
        t = _search_text(c, metas.get(c["id"]) or {})
        return all(w in t for w in words)

    return [c for c in cards if (n and str(c["id"]) == n[2]) or hit(c)]


@router.get("/api/cards")
def cards(request: Request, status: str | None = None, batch: str | None = None, archived: bool = False, q: str = ""):
    if status not in (None, "", "pending", "approved", "rejected"):
        return JSONResponse(
            {"error": "status must be pending, approved, rejected, or empty (all).", "need": "bad_status"}, 422
        )
    # v0.4.5 #1 guard: a few list builds at a time; the rest wait (or get a calm 503)
    if not _LIST_SEM.acquire(timeout=30):
        return JSONResponse({"error": "The server is busy. Try again in a moment.", "need": "busy"}, 503)
    try:
        return _cards(request, status, batch, archived, q)
    finally:
        _LIST_SEM.release()


_LIST_SEM = threading.BoundedSemaphore(int(os.environ.get("GAC_LIST_PARALLEL", "3")))


def _cards(request, status, batch, archived, q=""):
    cs, metas = _active(include_archived=archived)
    u_ = getattr(request.state, "user", None)
    vis = visible_ids(u_)
    # v0.4.6 #1: another person's batch
    if vis is not None and batch and batch != "__none__" and batch not in own_batches(u_):
        return JSONResponse({"error": "That batch belongs to someone else.", "need": "not_your_batch"}, 403)

    # round 15 (manager r14: ~6 s under load): filter BEFORE the expensive enrich, so a one-batch queue only enriches its own cards
    def _b(c):
        return (metas.get(c["id"]) or {}).get("batch")

    sel = [
        c
        for c in cs
        if (not status or c["status"] == status)
        and (not batch or (not _b(c) if batch == "__none__" else _b(c) == batch))
        and (vis is None or c["id"] in vis)
    ]
    if request.query_params.get("needs_admin") == "1":
        sel = [c for c in sel if (metas.get(c["id"]) or {}).get("needs_admin")]  # v0.4.6 #3
    if archived:
        sel = [c for c in sel if (metas.get(c["id"]) or {}).get("archived")]  # round 16 (skeptic r15 M1): BEFORE paging
    if q.strip():
        sel = _search(sel, metas, q)
    names = _name_index(cs)
    # round 15 (skeptic): optional pagination. Default page size 200 when listing ALL batches (the one-batch path is small).
    # The queue always asks with ?batch=, so it never paginates. ?limit=&offset= is for the rare "All batches" and scripts.
    try:  # round 16 (skeptic r15 L2): limit=abc is a 422, not a silent default; X-Limit reports the limit really used
        lim = int(request.query_params.get("limit") or (0 if batch else 200))
        off = int(request.query_params.get("offset") or 0)
        if lim < 0 or off < 0:
            raise ValueError
    except Exception:
        return JSONResponse(
            {"error": "limit and offset must be whole numbers (limit=0 means all cards).", "need": "bad_limit"}, 422
        )
    total = len(sel)
    if lim > 0:
        lim = min(lim, 500)
        sel = sel[off : off + lim]
    out = [enrich(c, cs, metas, names=names, vis=vis) for c in sel]
    sent = sent_ids()
    for c, o in zip(sel, out):
        m = metas.get(c["id"]) or {}
        # like the export page: a CSV is no MC Trade file, and a card changed since its file must go into another one
        o["in_mctrade_file"] = c["id"] in sent and not m.get("reexport")
        o["business_only"] = business_only(c["fields"])  # goes in no such file, so it is not still to do
        if batch:  # the page has the whole batch and searches it by itself
            o["search"] = _search_text(c, m)
    if lim > 0:
        r = JSONResponse(out)
        r.headers["X-Total"] = str(total)
        r.headers["X-Offset"] = str(off)
        r.headers["X-Limit"] = str(lim)
        return r
    return out


def _my_batches(ini):
    return {
        r[0]
        for r in db().execute(
            """SELECT DISTINCT m.batch FROM card_history h JOIN card_meta m ON m.card_id=h.card_id
       WHERE h.action='scanned' AND h.reviewer=? AND m.batch IS NOT NULL""",
            (ini,),
        )
    }


@router.get("/api/counts")
def counts(request: Request, batch: str = ""):
    """Round 15 (part-timer r14): cheap counts for the nav badge (SQL only, no look-alike work). 'mine' = pending cards in the
    batches the signed-in person scanned; 'everyone' = all pending; 'batch' = counts of one batch."""
    # v0.4.6 #8 (reviewer: badge 5 vs batch 2): 'mine' = pending cards in the batches you OWN (the same rule as the queue)
    u_ = request.state.user
    mine = own_batches(u_)
    sc_ = scoped(u_)
    if sc_ and batch and batch != "__none__" and batch not in mine:
        batch = "\x00"  # v0.4.6 #1: another person's batch counts nothing
    rows = (
        db()
        .execute("""SELECT m.batch b, c.status s, COUNT(*) n FROM cards c LEFT JOIN card_meta m ON m.card_id=c.id
       WHERE COALESCE(m.archived,0)=0 GROUP BY m.batch, c.status""")
        .fetchall()
    )
    out = {"mine_pending": 0, "everyone_pending": 0, "batch": {"pending": 0, "approved": 0, "rejected": 0, "all": 0}}
    nob = _no_batch_mine(u_) if sc_ else None
    for r in rows:
        if r["s"] == "pending":
            out["everyone_pending"] += r["n"]
            if r["b"] in mine:
                out["mine_pending"] += r["n"]
        if batch and ((r["b"] or "__none__") == batch) and not (sc_ and not r["b"]):
            out["batch"][r["s"]] = out["batch"].get(r["s"], 0) + r["n"]
            out["batch"]["all"] += r["n"]
    if sc_ and batch == "__none__" and nob:
        for c_ in (store.get(i) for i in nob):
            if c_ and not (meta(c_["id"]) or {}).get("archived"):
                out["batch"][c_["status"]] = out["batch"].get(c_["status"], 0) + 1
                out["batch"]["all"] += 1

    def nob_pending():
        """Pending, not archived, among your own cards with no batch. Read afresh at each use."""
        return sum(
            1
            for c_ in (store.get(i) for i in (nob or []))
            if c_ and c_["status"] == "pending" and not (meta(c_["id"]) or {}).get("archived")
        )

    # v0.4.7 #8: the badge = the pending cards in the batch list (your batches + your cards with no batch)
    if sc_ and nob:
        out["mine_pending"] += nob_pending()
    if sc_:  # v0.4.8 #7: a reviewer's badge = the pending cards of the ONE batch the queue shows (that batch, else the newest own one)
        out["own_pending"] = out["mine_pending"]
        bb_ = batch if batch and batch != "\x00" and (batch in mine or batch == "__none__") else None
        if bb_ is None and mine:
            r_ = (
                db()
                .execute(
                    f"SELECT m.batch FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.batch IN ({','.join('?' * len(mine))}) AND COALESCE(m.archived,0)=0 GROUP BY m.batch ORDER BY MAX(c.created) DESC LIMIT 1",
                    tuple(mine),
                )
                .fetchone()
            )
            bb_ = r_[0] if r_ else None
        if bb_ == "__none__":
            out["mine_pending"] = nob_pending()
        elif bb_:
            out["mine_pending"] = next((r["n"] for r in rows if r["b"] == bb_ and r["s"] == "pending"), 0)
        else:
            out["mine_pending"] = 0
        out["badge_batch"] = bb_
        out["badge_label"] = None
        if bb_ and bb_ != "__none__":
            r_ = (
                db()
                .execute("SELECT batch_label FROM card_meta WHERE batch=? AND batch_label IS NOT NULL LIMIT 1", (bb_,))
                .fetchone()
            )
            out["badge_label"] = r_[0] if r_ else None
        out.pop("everyone_pending")  # v0.4.6 #1: a reviewer gets no totals for other people's batches
    if is_admin(u_):
        out["needs_admin"] = (
            db()
            .execute(
                "SELECT COUNT(*) FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.needs_admin IS NOT NULL AND c.status='pending' AND COALESCE(m.archived,0)=0"
            )
            .fetchone()[0]
        )
    return out


def _archived_batches():
    """What can be brought back, newest first: every batch with archived cards ('__none__' = the cards without a batch)."""
    return [
        dict(r)
        for r in db().execute(
            """SELECT COALESCE(m.batch,'__none__') batch, MAX(m.batch_label) batch_label, COUNT(*) n, MIN(c.created) started
       FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.archived=1 GROUP BY 1 ORDER BY started DESC"""
        )
    ]


@router.get("/api/batches")
def batches(request: Request, archived: bool = False):
    """Batches, newest first. archived=1 (admins): the archived ones instead, for 'Bring back'. Round 7: per batch also 'ready' (approved and not yet exported, or changed after export: what
    'Approved, not yet exported' would export), 'approved', and 'mine' (the signed-in person scanned cards in it)."""
    if archived:
        if request.state.user["role"] != "admin":
            return JSONResponse({"error": "Only an admin can bring back an archived batch."}, 403)
        return _archived_batches()
    rows = db().execute("""SELECT m.batch, m.batch_label, COUNT(*) n, SUM(c.status='pending') pending, SUM(c.status='approved') approved,
       SUM(c.status='approved' AND (m.exported IS NULL OR m.reexport IS NOT NULL)) ready, MIN(c.created) started
       FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.archived=0 AND m.batch IS NOT NULL GROUP BY m.batch ORDER BY started DESC""")
    out = [dict(r) for r in rows]
    ini = request.state.user["initials"]
    mine = _my_batches(ini)
    # round 15 (part-timer r14): 'own' = YOU scanned the batch's first card. The default batch (queue, export) is your newest
    # OWN batch, never one of someone else's that you only added a card to.
    firsts = _first_scans()
    own = {b_ for b_, ini_ in firsts.items() if ini_ == ini}
    uid_ = request.state.user.get("id")  # v0.4.3 #8: ownership by user id; initials only for batches nobody claimed
    # v0.4.7 #8: the same rule as the badge and the queue
    ob_ = own_batches(request.state.user) if scoped(request.state.user) else None
    for r in out:
        oid = batch_owner_id(r["batch"])
        r["mine"] = r["batch"] in mine
        if ob_ is not None:
            r["own"] = r["batch"] in ob_
        elif oid is not None:
            r["own"] = oid == uid_
        else:
            r["own"] = r["batch"] in own
    # v0.4.2 #4 (reviewer: "(0 ready)" next to "2 will be exported"): 'ready' from the export's own card set, not a second SQL rule
    # v0.4.9 #1: 'N ready' is the number of ROWS the import file would get (the Export page's own count, one source)
    try:
        from . import exporting as _ex

        cs_, ms_ = _active()
        cand = {}
        sent_ = sent_ids()
        t0_ = time.time()
        for c in cs_:
            m = ms_.get(c["id"]) or {}
            if c["status"] == "approved" and (c["id"] not in sent_ or m.get("reexport")):
                cand.setdefault(m.get("batch"), []).append(c)
        vis_b = None if not scoped(request.state.user) else (ob_ or set())
        idx_ = _ex.import_index()
        for r in out:
            sel_ = cand.get(r["batch"]) or []
            if not sel_:
                r["ready"] = 0
                continue
            if (vis_b is None or r["batch"] in vis_b) and time.time() - t0_ < 3:
                sc_ = _ex.counts_for(sel_, ms_, "approved_new", False, waiting=_ex.waiting_ids(r["batch"], (cs_, ms_)))
                r["ready"] = sc_.get("rows", 0)
                r["already"] = len(sc_.get("changed_ids") or []) + len(sc_.get("repeat_ids") or [])
            else:  # too many batches to build now: the cards not already in an import file
                chg_, rep_, _c = _ex.held_cards(sel_, ms_, idx_)
                r["ready"] = len(sel_) - len(chg_) - len(rep_)
    except Exception:
        pass
    # round 24 (reviewer r23): the owner's name, for the "this batch belongs to …" warning
    try:
        names = {
            u_["initials"]: (u_["display"] or u_["initials"])
            for u_ in auth.db().execute("SELECT initials, display FROM users")
        }
        nobody = {
            r[0] for r in db().execute("SELECT batch FROM batch_owners WHERE user_id=0")
        }  # initials prove nothing there
        for r in out:
            if r["batch"] in firsts and r["batch"] not in nobody:
                ini_ = firsts[r["batch"]]
                r["owner"] = names.get(ini_, ini_)
    except Exception:
        pass
    nob, nobp = (
        db()
        .execute(
            "SELECT COUNT(*), SUM(c.status='pending') FROM cards c LEFT JOIN card_meta m ON m.card_id=c.id WHERE m.batch IS NULL AND COALESCE(m.archived,0)=0"
        )
        .fetchone()
    )
    if scoped(request.state.user):  # v0.4.6 #1: only YOUR cards with no batch
        cs_n = [
            c_
            for c_ in (store.get(i) for i in _no_batch_mine(request.state.user) if not (meta(i) or {}).get("archived"))
            if c_
        ]
        nob, nobp = len(cs_n), sum(1 for c_ in cs_n if c_["status"] == "pending")
    if nob:
        out.append({"batch": "__none__", "batch_label": "Earlier cards (no batch)", "n": nob, "pending": nobp or 0})
    # v0.4.5 #9 (mctrade-admin: a reviewer listed 187 batches with other people's labels and names): reviewers see their own only
    if request.state.user.get("role") != "admin":
        out = [r for r in out if r.get("own") or r.get("batch") == "__none__"]
        for r in out:
            r.pop("owner", None)
    return out


def card_version(c):
    """Short fingerprint of what the reviewer sees (fields, status, note). Saves send it back; a mismatch means the form is stale."""
    return hashlib.sha1(
        json.dumps([c.get("fields"), c.get("status"), c.get("note") or ""], sort_keys=True, default=str).encode()
    ).hexdigest()[:12]


def card(cid: CardId, user=None):
    """user (v0.4.6 #1): a reviewer's view (other people's look-alikes as counts); None = full view (admins, internal)."""
    c = store.get(cid)
    if not c:
        raise HTTPException(404, "Card not found")
    vis = visible_ids(user) if user is not None else None
    if vis is not None and cid not in vis:
        raise HTTPException(404, "Card not found")
    cs, metas = _active(include_archived=True)
    return enrich(c, cs, metas, full=True, vis=vis, viewer=user)


def _na(m):
    try:
        return json.loads(m.get("needs_admin")) if m.get("needs_admin") else None
    except Exception:
        return None


def merged_copies(cid):
    """The cards that were merged into this one, and those merged into them."""
    rows = db().execute(
        "WITH RECURSIVE m(id) AS (SELECT ? UNION SELECT k.card_id FROM card_meta k JOIN m "
        "ON k.dup_resolution='merged_into:'||m.id) SELECT id FROM m JOIN cards USING(id) WHERE id!=? ORDER BY id",
        (cid, cid),
    )
    return [r[0] for r in rows]


@router.get("/api/cards/{cid}")
def card_route(cid: CardId, request: Request):
    out = card(cid, getattr(request.state, "user", None))
    u = getattr(request.state, "user", None) or {}
    if is_admin(u):  # the question before Delete permanently names them: they keep the photo and all details
        out["merged_copies"] = merged_copies(cid)
    # a merge in somebody else's batch, or in one of nobody's, is refused (merge_refusal), so no "Same" button for an admin
    if u.get("id") and batch_owner_id(out["batch"]) != u["id"]:
        for x in out["dupes"]["queue"]:
            x["can_same"] = False
    # v0.4.5 #9: a reviewer never sees other people's export file names or batch names in History
    if u.get("role") != "admin":
        for h in out.get("history") or []:
            if h.get("reviewer") != u.get("initials") and h.get("action") in (
                "exported",
                "exported_list",
                "redownloaded",
                "scanned",
                "moved",
            ):
                if isinstance(h.get("detail"), dict):
                    h["detail"] = {k: v for k, v in h["detail"].items() if k not in ("file", "batch", "files")}
                h["text"] = {
                    "exported": "exported (another user's export)",
                    "exported_list": "put in a contacts list (another user's)",
                    "redownloaded": "re-downloaded by another user",
                    "scanned": "scanned by another user",
                }.get(h["action"], h.get("text"))
    r = None
    if u.get("id"):
        r = (
            db()
            .execute("SELECT vals, version, ts FROM drafts WHERE user_id=? AND card_id=?", (u["id"], cid))
            .fetchone()
        )
    if r:  # v0.4.4 #10: your own server-side draft (kept at an idle sign-out; the browser copy is cleared at every sign-out)
        try:
            out["my_draft"] = {"vals": json.loads(r["vals"]), "version": r["version"], "ts": r["ts"] * 1000}
        except Exception:
            pass
    return out


@router.post("/api/cards/{cid}/draft")
def save_draft(cid: CardId, request: Request, body: dict = Body(...)):
    """v0.4.4 #10: keep unsaved edits on the server for the signed-in person only (never shown to anyone else)."""
    if not store.get(cid):
        return JSONResponse({"error": "Card not found."}, 404)
    vals = body.get("vals") if isinstance(body, dict) else None
    if (
        not isinstance(vals, dict)
        or not all(isinstance(k, str) and isinstance(v, str) and len(k) < 40 and len(v) < 4000 for k, v in vals.items())
        or len(vals) > 40
    ):
        return JSONResponse({"error": "vals must be a small object of text fields."}, 422)
    if not vals:  # an empty draft = discard it
        with db() as c_:
            c_.execute("DELETE FROM drafts WHERE user_id=? AND card_id=?", (request.state.user["id"], cid))
        return {"ok": True, "deleted": True}
    with db() as c_:
        c_.execute(
            "INSERT OR REPLACE INTO drafts(user_id,card_id,vals,version,ts) VALUES(?,?,?,?,?)",
            (request.state.user["id"], cid, json.dumps(vals), str(body.get("version") or "")[:40], time.time()),
        )
    return {"ok": True}


def _apply_fields(f, body_fields):
    changed = {}
    for k, v in body_fields.items():
        if isinstance(k, str) and k.startswith("x_") and k[2:] in ("department", "credentials", "other_address"):
            k = k[2:]  # v0.4.6 #5 (skeptic: 'x_department' was dropped silently)
        if k in (
            "confidence",
            "overall_confidence",
            "ocr_conf",
            "fallback_reason",
            "edited",
            "sources",
            "boxes",
            "auto_fixed",
            "photo",
        ):
            continue  # v0.4: boxes come from OCR only
        if k in ("emails", "social"):
            v = [str(x).strip() for x in (v or []) if str(x).strip()]
        elif k == "phones":
            v = [
                {
                    "type": str(p.get("type", "work")),
                    "number": str(p.get("number", "")).strip(),
                    "valid": phone_ok(str(p.get("number", ""))),
                }
                for p in (v or [])
                if str(p.get("number", "")).strip()
            ]
            old = [
                {"type": p.get("type"), "number": p.get("number"), "valid": phone_ok(p.get("number"))}
                for p in f.get("phones", [])
            ]
            if old == v:
                continue
        elif k == "no_person":
            continue  # below, once the names are known
        elif k in f and isinstance(f[k], str) or k in TEXT_FIELDS:
            if v is not None and not isinstance(v, str):
                continue  # review 2026-11: a number or dict is never a text value (its str() form also got past FIELD_MAX)
            v = str(v or "").strip()
        else:
            continue
        if f.get(k) != v:
            changed[k] = {"from": f.get(k), "to": v}
            f[k] = v
    # "Business only": there only while it is ticked, and a name always takes the tick off
    was = f.pop("no_person", None) is True
    now = body_fields.get("no_person", was) is True and not (f.get("first_name") or f.get("last_name"))
    if now:
        f["no_person"] = True
    if now != was:
        changed["no_person"] = {"from": "yes" if was else "no", "to": "yes" if now else "no"}
    if changed:
        f["edited"] = True
    return changed


# Round 7 (skeptic R7-2/R7-3): REAL optimistic locking. Every writer of a card (save, merge, bulk, AI accept/reject, the AI
# worker) holds WRITE_LOCK while it compares the version and writes, so "check version, then write" is one atomic step: of
# two saves sent with the same version exactly one wins and the other gets 409 'stale'. A missing / empty / 0 version is
# refused (409 'version'), so old tabs and scripts can't overwrite blindly.
WRITE_LOCK = threading.RLock()


def _version_problem(c, v, cid):
    if v in (None, "", 0, "0", False) or not isinstance(v, str):
        return JSONResponse(
            {
                "error": "Nothing was saved: the page is out of date. Reload the card and save again.",
                "need": "version",
                "version": card_version(c),
            },
            409,
        )
    if v != card_version(c):
        return JSONResponse(
            {
                "error": f"Card #{cid} changed since you opened it. Nothing was saved. Reload, check and save again.",
                "need": "stale",
                "version": card_version(c),
            },
            409,
        )
    return None


def exported_stays(c):
    """v0.4.4 #7 (data-manager L1): an exported card is in the MC Trade file; rejecting it here would not take it out. The
    status doesn't matter: a card moved back to Pending first is in that file just the same. (A pending card that was only in
    a contacts list, CSV or vCard, is not in MC Trade and may be rejected.)"""
    if c["status"] == "approved" and meta(c["id"]).get("exported"):
        return True
    return c["status"] != "rejected" and c["id"] in sent_ids()


def _archived_409(cid):
    """Round 14 (skeptic r12): an archived card is read-only everywhere (save, approve, reject, merge, back side, AI, bulk)."""
    return JSONResponse(
        {
            "error": f"Card #{cid} is archived, so it can't be changed. An admin can bring its batch back: Review queue, Show archived.",
            "need": "archived",
        },
        409,
    )


@router.post("/api/cards/{cid}")
def update(cid: CardId, request: Request, body: dict = Body(...)):
    """body: card_id, version (required), fields?, status?, note?, override_reason?, confirm_redecide?, dup_resolution?,
    merge_into?, crm_action?, confirm_cross_batch?. The reviewer is always the signed-in user."""
    with WRITE_LOCK, store.tx():
        try:
            return _update(cid, request, body, internal=False)
        finally:
            _seal()


def _update(cid, request, body, internal=False):
    c = store.get(cid)
    if not c:
        raise HTTPException(404, "Card not found")
    if not internal and meta(cid).get("archived"):
        return _archived_409(cid)
    if not internal and "override_reason" in body and body.get("override_reason") not in (None, ""):
        why_, bad_ = clean_reason(body.get("override_reason"))
        # hard problems are reported first (approval_check); a bad reason is refused only where a reason is needed
        body = dict(body, override_reason="" if bad_ else why_, _reason_bad=bad_)
    if not isinstance(body, dict):
        return JSONResponse({"error": "Send a JSON object."}, 422)
    # client can't hide an edit (skeptic R6-2)
    body = {k: v for k, v in body.items() if k != "_via_ai"}
    if isinstance(body.get("note"), str):
        body["note"] = clean_note(body["note"])  # skeptic R9-3
        if len(body["note"]) > NOTE_MAX and body["note"] != c.get("note"):
            return JSONResponse({"error": f"Note is too long (at most {NOTE_MAX} characters).", "need": "fix"}, 422)
    for k_ in ("confirm_cross_batch", "confirm_redecide"):  # round 11 (skeptic R10-2)
        if k_ in body:
            body[k_] = body[k_] is True
    shape = fields_shape_problem(body.get("fields"))
    if shape:
        return JSONResponse({"error": shape, "need": "fix"}, 422)
    # round 13 (skeptic r11 R11-1): ids in the body follow the same strict rule as the path
    if body.get("card_id") not in (None, ""):
        body["card_id"] = strict_id(body["card_id"], "card_id")
    if "merge_into" in body:
        mi = strict_id(body["merge_into"], "merge_into")
        if mi == cid:
            return JSONResponse(
                {
                    "error": f"Card #{cid} can't be merged into itself. Open the OTHER card (the duplicate) and merge it into #{cid}.",
                    "need": "merge_self",
                },
                422,
            )
        # v0.4.6 #1: another person's card is 'not found'
        if not store.get(mi) or (not internal and not can_see(request.state.user, mi)):
            return JSONResponse({"error": f"Card #{mi} to merge into was not found.", "need": "merge_missing"}, 422)
        if meta(mi).get("archived"):
            return JSONResponse(
                {"error": f"Card #{mi} is archived: it can't receive a merge.", "need": "merge_archived"}, 422
            )
        body["merge_into"] = mi
    if isinstance(body.get("keep_apart"), list):
        body["keep_apart"] = [strict_id(x, "keep_apart id") for x in body["keep_apart"]]
    user = request.state.user
    rv = user["initials"]
    # round 6 (newcomer F1): the page says which card and which version it is showing; refuse a save meant for another card
    # or made from an out-of-date form (another tab, an AI suggestion applied, a teammate's edit)
    if body.get("card_id") not in (None, "") and str(body.get("card_id")) != str(cid):
        return JSONResponse(
            {
                "error": f"This save was meant for card #{body.get('card_id')}, not #{cid}. Nothing was saved; reload the card.",
                "need": "wrong_card",
            },
            409,
        )
    if not internal:
        vp = _version_problem(c, body.get("version"), cid)
        if vp is not None:
            return vp
    ka = body.get("keep_apart")  # skeptic R9-5: keep_apart:true used to crash (500)
    if ka not in (None, False, "", "all") and not (isinstance(ka, list) and all(str(x).isdigit() for x in ka)):
        return JSONResponse({"error": 'keep_apart must be "all" or a list of card numbers.', "need": "fix"}, 422)
    f = c["fields"]
    if body.get("crm_action") == "update_existing" and auth.get_setting("mctrade_updates_enabled") != "1":
        return JSONResponse(
            {
                "error": "'Update existing MC Trade contact' is switched off (Admin → Settings). Choose 'add as new contact', or ask an admin.",
                "need": "updates_off",
            },
            409,
        )
    # round 7: ONE shared check for every value a person can write (save, approve, merge, AI accept): markup / formula /
    # invisible characters are refused at SAVE too, not only at approval (reviewer r7: 'Save stores invalid values')
    bad = payload_problems(
        {
            **(body.get("fields") or {}),
            **({"note": body["note"]} if isinstance(body.get("note"), str) and body["note"] else {}),
        }
    )
    # list everything that blocks approval together (not one problem per try)
    if bad and body.get("status") == "approved":
        try:
            bad = {**hard_errors({**f, **(body.get("fields") or {})}), **bad}
        except Exception:
            pass
    if bad:
        return JSONResponse(
            {
                "error": "Some values can't be saved: " + "; ".join(bad.values()),
                "need": "fix",
                "errors": bad,
                "hard": list(bad),
            },
            422,
        )
    st = body.get("status")
    st = st if st in ("pending", "approved", "rejected") else None
    # dry-run the checks before taking a snapshot so refused requests don't create undo entries
    f2 = copy.deepcopy(f)
    changes = _apply_fields(f2, body.get("fields") or {})
    # round 13 (reviewer r11, R10 regression): a save that BLANKS the first name is refused (a card read without one can still be saved)
    if (
        "first_name" in (body.get("fields") or {})
        and not (f2.get("first_name") or "").strip()
        and (f.get("first_name") or "").strip()
        and not business_only(f2)
    ):
        if "company" in (no_ := _no_name(f2, "")):  # ticked, but no company to keep the card under
            return JSONResponse({"error": no_["company"], "need": "fix", "errors": no_, "hard": list(no_)}, 422)
        # round 16 (reviewer r15 #7): list EVERY problem on the form, not only the blank first name
        all_e = {"name": "First name is required."} | {
            k: v for k, v in (validate(f2) | hard_errors(f2)).items() if k != "name"
        }
        return JSONResponse(
            {
                "error": "First name is required: it can't be cleared. Type the first name from the card, or tick Business "
                "only if the card names nobody."
                + (" Also: " + "; ".join(v for k, v in all_e.items() if k != "name") if len(all_e) > 1 else ""),
                "need": "fix",
                "errors": all_e,
                "hard": ["name"] + [k for k in hard_errors(f2) if k != "name"],
            },
            422,
        )
    # round 15 (part-timer): never let a blank typed value silently wipe a filled field (a save fired while the form was still empty after a reload)
    bf = body.get("fields") or {}
    wiped = []
    for k in ("last_name", "title", "company", "website", "address", "department", "credentials", "other_address"):
        if k == "last_name" and f2.get("no_person"):
            continue  # the tick empties the name
        if k in bf and not str(bf.get(k) or "").strip() and str(f.get(k) or "").strip():
            wiped.append(k)
    for k in ("emails", "phones", "social"):
        if k in bf and not (bf.get(k) or []) and (f.get(k) or []):
            wiped.append(k)
    # round 15: only refuse a MASS wipe (empty form after reload). Clearing one field on purpose is fine.
    # r15int: "whole form" = the page's collect() shape (it always sends all of these keys). A partial API edit that names
    # six fields and clears two on purpose (e2e_r10) is not a form wipe and is allowed.
    _form = all(
        k in bf
        for k in ("first_name", "last_name", "title", "company", "website", "address", "emails", "phones", "social")
    )
    # a whole form sent (the page), not a deliberate partial API edit
    if len(wiped) >= 2 and _form and body.get("_allow_blank") is not True:
        return JSONResponse(
            {
                "error": "This save would clear "
                + ", ".join(LABEL.get(k, k) for k in wiped)
                + " (the form was probably still empty when Save was clicked). Nothing was saved: wait for the card to finish loading, then try again.",
                "need": "blank_wipe",
                "fields": wiped,
            },
            409,
        )
    # v0.4.12 (review F3): merging it into another card rejects it too, so the same rule applies to a merge.
    if (st == "rejected" or body.get("merge_into")) and exported_stays(c) and not internal:
        return JSONResponse(
            {
                "error": f"Card #{cid} was already exported, so it can't be rejected here. If it shouldn't be in MC Trade, remove it there and add a note on the card.",
                "need": "exported_reject",
            },
            409,
        )
    if st and st != c["status"] or body.get("merge_into"):
        if c["status"] != "pending" and not body.get("confirm_redecide"):
            return JSONResponse(
                {
                    "error": f"This card was already {c['status']} by {c.get('reviewer') or 'someone'}. Change it?",
                    "need": "confirm_redecide",
                    "previous": {"status": c["status"], "reviewer": c.get("reviewer")},
                },
                409,
            )
    # EVERY approval (new or re-sent on an approved card) is checked
    apart_ = bool(body.get("keep_apart") or body.get("dup_resolution") == "keep_both")
    if st == "approved" or apart_:
        # read once, before the first write: under the write lock the OTHER cards can't change while this one is saved
        cs_, metas_ = _active()
    if st == "approved" and not body.get("merge_into"):
        refused = approval_check(c, f2, body, changes, loaded=(cs_, metas_))
        if refused is not None:
            return refused if internal else scrub_refusal(refused, request.state.user, c)
    if apart_:
        strong = [
            x["card_id"]
            for x in dupes(c | {"fields": f2}, cs_, metas_)["queue"]
            if x["strong"] and x["card_id"] in _req_ids(c, f2, cs_, metas_, body)
        ]
        if strong:
            r_ = JSONResponse(
                {
                    "error": f"Card #{strong[0]} is the same photo, or the same name and email/phone in the same batch: that's a duplicate scan, "
                    "not a different person. Merge or reject one of them.",
                    "need": "true_duplicate",
                    "other": strong[0],
                },
                409,
            )
            return r_ if internal else scrub_refusal(r_, request.state.user, c)
    if body.get("merge_into") and str(body["merge_into"]).strip() == str(cid):  # round 11 (part-timer r4 CRITICAL)
        return JSONResponse(
            {
                "error": f"Card #{cid} can't be merged into itself. Open the OTHER card (the duplicate) and merge it into #{cid}.",
                "need": "merge_self",
            },
            422,
        )
    merge_tgt = store.get(int(body["merge_into"])) if body.get("merge_into") else None
    if body.get("merge_into") and not merge_tgt:
        return JSONResponse({"error": "Card to merge into was not found.", "need": "merge_missing"}, 422)
    if (
        merge_tgt
        and c["status"] == "rejected"
        and (meta(cid) or {}).get("dup_resolution") == f"merged_into:{merge_tgt['id']}"
    ):
        # v0.4.2 #11 (skeptic L1): replaying a merge added the note to the target a second time (and into the export)
        return JSONResponse(
            {"error": f"Card #{cid} is already merged into #{merge_tgt['id']}.", "need": "merge_done"}, 409
        )
    # v0.4.1 #2 (skeptic M1): only into a listed look-alike, and only between cards the same person scanned
    if merge_tgt:
        refused = merge_refusal(c, f2, merge_tgt, None if internal else request.state.user)
        if refused:
            return JSONResponse(refused, 422)
    if merge_tgt:
        label = f"Merge card #{cid} into #{merge_tgt['id']}"
    elif body.get("crm_action") and not st:
        label = f"MC Trade choice on card #{cid}"
    elif body.get("dup_resolution") and not st:
        label = f"Keep-both choice on card #{cid}"
    else:
        verb = {"approved": "Approve", "rejected": "Reject", "pending": "Move to pending"}.get(st, "Edit")
        label = f"{verb} card #{cid}"
    # round 14 (skeptic r12): a save that changes nothing makes no undo entry
    _noop = (
        not changes
        and (st is None or st == c["status"])
        and not merge_tgt
        and body.get("note", c.get("note")) == c.get("note")
        and not any(body.get(k_) for k_ in ("crm_action", "dup_resolution", "keep_apart", "override_reason"))
    )
    if not _noop:
        snapshot([cid] + ([merge_tgt["id"]] if merge_tgt else []), user, label)

    f = f2
    note = body.get("note", c.get("note"))
    if changes:
        src = sources(cid)
        for k in changes:
            src[k] = "edited:" + rv
        if business_only(f):  # the tick is a person's answer about the name, also when that was empty already
            src["first_name"] = src["last_name"] = "edited:" + rv
        set_meta(cid, field_sources=json.dumps(src))
    if body.get("crm_action") in ("update_existing", "create_new", "undecided"):
        # (update_existing is refused earlier unless an admin switched it on)
        # crm_auto: with updates off the page sends the only possible answer itself. That is no choice of the reviewer, and
        # an answer stored before is no new one.
        # 'undecided' takes a choice back.
        auto_, act_ = body.get("crm_auto") is True, body["crm_action"]
        if not (auto_ and meta(cid).get("crm_action") == act_):
            # manager-r8 L-r8-5: this call sat inside the comment
            log(cid, rv, "mc_trade_choice", detail=AS_NEW_AUTO if auto_ and act_ == "create_new" else act_)
            seen_ = None if auto_ or act_ == "undecided" else json.dumps(_seen_ids(body, f2))
            set_meta(cid, crm_action=None if act_ == "undecided" else act_, crm_seen=seen_)
    if apart_:
        ids = _keep_ids(c, f2, cs_, metas_, body)
        set_meta(cid, kept_apart=json.dumps(sorted(_kept(meta(cid)) | set(ids))), dup_resolution="keep_both")
        log(cid, rv, "duplicate_kept_both", detail={"cards": ids})
    if merge_tgt:
        tf = merge_tgt["fields"]
        filled = {}
        replaced = {}
        unkept = []
        # v0.4.3 #6: the person may choose per field
        mk_ = body.get("merge_keep") if isinstance(body.get("merge_keep"), dict) else {}
        src_, tsrc = sources(cid), sources(merge_tgt["id"])
        low_ = _low_after_ai(f, src_, meta(cid))

        for k in TEXT_FIELDS:  # every text field, so a new one can't be left out of a merge
            pk = merge_pick(tf, f, k)
            if pk and mk_.get(k) in ("src", "tgt") and f.get(k):
                pk = mk_[k]
            lab_ = _field_label(k)
            if pk == "src":
                if tf.get(k):
                    replaced[k] = tf[k]
                    # v0.4.4 #2 (data-manager M2, coordinator): the REPLACED value goes to the note too ('Regional Owner', the old address)
                    if _merge_ws(tf[k]) != _merge_ws(f[k]) and not _merge_unreadable(k, tf[k]):
                        unkept.append(f"{lab_}: {tf[k]}")
                filled[k] = f[k]
                tf[k] = f[k]
                _carry_check(tf, tsrc, f, src_, low_, k)
            elif f.get(k) and tf.get(k) and _merge_ws(f[k]) != _merge_ws(tf[k]) and not _merge_unreadable(k, f[k]):
                unkept.append(f"{lab_}: {f[k]}")  # v0.4.3 #6: never dropped silently; it goes to the note
        for k in ("emails", "social"):
            add = [x for x in f.get(k, []) if x not in tf.get(k, [])]
            # round 9 (part-timer r3): a misread email is REPLACED by the valid look-alike, not kept beside it
            if add and k == "emails":
                keep_, rep_ = email_replacements(tf, add, f)
                # round 11 (coordinator r4 N1): a near-copy of an email the target keeps is a misread, not a second address
                add = [
                    a_ for a_ in add if any(a_ == n_ for _, n_ in rep_) or not email_is_misread_copy(a_, keep_, tf, f)
                ]
                # round 12 (coordinator r4 #3)
                add = [a_ for a_ in add if any(a_ == n_ for _, n_ in rep_) or not email_fails_check(a_, tf, f)]
                if rep_:
                    replaced["emails"] = [o_ for o_, _ in rep_]
                    sc_ = (f.get("confidence") or {}).get("emails")
                    if sc_ is not None:
                        tf["confidence"] = dict(tf.get("confidence") or {}, emails=sc_)
                tf["emails"] = keep_
            if add:
                _carry_check(tf, tsrc, f, src_, low_, k, added=bool(tf.get(k)))
                tf[k] = tf.get(k, []) + add
                filled[k] = add
        nums = {_digits(p["number"]) for p in tf.get("phones", [])}
        # round 9 (coordinator r3 N1): a truncated copy of a number already there ("555-0165" vs "(330) 555-0165") is not added
        addp = [
            p
            for p in f.get("phones", [])
            if _digits(p["number"]) not in nums
            and not any(n_.endswith(_digits(p["number"])) for n_ in nums if _digits(p["number"]))
            and not payload_problems({"phones": [p]})
            and _phone_ok(p)
        ]  # round 10 (coordinator r3 6): a truncated number is never added
        if addp:
            # round 14 (coordinator r6 #3): the full number REPLACES a truncated copy on the kept card ("555-0165" -> "(330) 555-0165")
            full = [_digits(p["number"]) for p in addp]
            keep_p = [
                q
                for q in tf.get("phones", [])
                if not (
                    len(_digits(q["number"])) >= 7
                    and any(d_ != _digits(q["number"]) and d_.endswith(_digits(q["number"])) for d_ in full)
                )
            ]
            _carry_check(tf, tsrc, f, src_, low_, "phones", added=bool(keep_p))
            tf["phones"] = keep_p + addp
            filled["phones"] = addp
        dn = (body.get("note") if body.get("note") is not None else c.get("note") or "").strip()
        # v0.4.4 #2: every value not kept (title included) is in `unkept` above; no second 'Also titled' line
        for u_ in unkept:
            if u_ not in dn:
                dn = (dn + " | Also: " + u_).strip(" |")
        if dn and dn not in (merge_tgt.get("note") or ""):
            tn = ((merge_tgt.get("note") or "") + f" | From #{cid}: {dn}").strip(" |")
            with db() as conn:
                conn.execute("UPDATE cards SET note=? WHERE id=?", (tn, merge_tgt["id"]))
            filled["note"] = dn
        # round 23: a merged-in value is never 'confirmed'
        for k_ in ("confirmed_ok", "confirmed_meta", "confirmed_by"):
            if isinstance(tf.get(k_), dict):
                tf[k_] = {x: y for x, y in tf[k_].items() if x not in filled and x not in replaced}
        store.update(merge_tgt["id"], fields=tf)
        set_meta(merge_tgt["id"], field_sources=json.dumps(tsrc))
        log(
            merge_tgt["id"],
            rv,
            "merged_from",
            detail={"card": cid, "added": filled} | ({"replaced": replaced} if replaced else {}),
        )
        sb, tb = meta(cid).get("back_image"), meta(merge_tgt["id"]).get("back_image")
        if sb and not tb:  # carry the back photo over with the back's details
            set_meta(merge_tgt["id"], back_image=sb)
            set_meta(cid, back_image=None)
            log(merge_tgt["id"], rv, "back_added", detail={"filled": [], "from_card": cid, "file": sb})
        if merge_tgt["status"] == "approved":
            _recheck_approved(merge_tgt["id"], tf, rv, f"details merged from #{cid}")
        if filled and merge_tgt["id"] in sent_ids():  # target already went out: it must be exported again
            set_meta(merge_tgt["id"], reexport=time.time())
            log(merge_tgt["id"], rv, "reexport_needed", detail={"why": f"details merged from #{cid}"})
        st = "rejected"
        note = f"Duplicate of #{merge_tgt['id']} (details merged)"
        set_meta(cid, dup_resolution=f"merged_into:{merge_tgt['id']}")
    # re-approved after a merge: the note is no longer true
    if st == "approved" and not merge_tgt and STALE_DUP.search(note or ""):
        note = STALE_DUP.sub("", note).strip(" |")
        set_meta(cid, dup_resolution=None)
    store.update(cid, fields=f, status=st, reviewer=rv if st else c.get("reviewer"), note=note)
    na_settle(cid, rv)
    # v0.4.4 #10: saved, so your server-side draft of this card is done
    if not internal and getattr(request.state, "user", None):
        with db() as c_:
            c_.execute("DELETE FROM drafts WHERE user_id=? AND card_id=?", (request.state.user["id"], cid))
    # part-timer r2: cancel cleanly, running or not
    if st in ("approved", "rejected") and meta(cid).get("ai_status") in ("queued", "checking"):
        AI_WAIT.pop(cid, None)
        set_meta(
            cid,
            ai_status="skipped",
            ai_detail=json.dumps({"note": "the card was decided before the AI check finished (check cancelled)"}),
        )
    # every approval past a cross-batch look-alike leaves a confirm row (also via 'none are the same person')
    if st == "approved":
        xb = [
            x
            for x in _cross_batch(c, f, _alike(c | {"fields": f}, cs_, metas_), metas_)
            if {"same email", "same phone"} & set(x["why"])
        ]
        ka_ = _keep_apart_ids(body)
        xb_ = (
            [x["card_id"] for x in xb]
            if body.get("confirm_cross_batch")
            else [x["card_id"] for x in xb if x["card_id"] in ka_ | _kept(meta(cid) or {})]
        )
        if xb_:
            log(
                cid,
                rv,
                "cross_batch_confirmed",
                detail={
                    "note": "approved although an approved look-alike exists in another batch",
                    "cards": xb_,
                    "via": "confirm" if body.get("confirm_cross_batch") else "none are the same person",
                    "kept": sorted(set(xb_) & (ka_ | _kept(meta(cid) or {}))),
                },
            )  # v0.4.3 #3: History tells Different apart
    if st == "approved":
        try:
            save_correction(cid, f)
        except Exception as e:
            print("correction capture failed:", e)
        errs_now = validate(f)
        why = (body.get("override_reason") or "").strip()
        # re-sent, nothing changed: keep the reason
        keep_why = not why and not changes and c["status"] == "approved" and meta(cid).get("override") and errs_now
        if not keep_why:
            set_meta(
                cid,
                override=json.dumps({"reason": why, "problems": list(errs_now.values()), "by": rv})
                if errs_now and why
                else None,
            )
    elif st:
        set_meta(cid, override=None)
    note_changed = "note" in body and (note or "") != (c.get("note") or "")
    # v0.4.12 (review F4): also while it is back in Pending (moved there after export): the edit must reach MC Trade once it
    # is approved again, and approved_new only offers an exported card that is marked for re-export
    if (
        (changes or note_changed)
        and st in (None, "approved")
        and c["status"] in ("approved", "pending")
        and cid in sent_ids()
    ):  # skeptic R7-5, R8-3 (note too)
        set_meta(cid, reexport=time.time())
        log(cid, rv, "reexport_needed", detail={"why": "edited after export"})
        exp_notice = True  # v0.4.8 #3: say it at save time
    else:
        exp_notice = False
    moved = False
    if changes and not st and c["status"] == "approved":
        moved = _recheck_approved(cid, f, rv, "edited after approval")
    if not st and (note or "") != (c.get("note") or ""):
        with db() as conn:
            conn.execute("UPDATE cards SET note=? WHERE id=?", (note, cid))
    if (note or "") != (c.get("note") or "") and not merge_tgt and "note" in body:
        changes = dict(changes)
        changes["note"] = {"from": c.get("note") or "", "to": note or ""}
    if changes:
        log(cid, rv, "edited", detail=changes)  # every edit has a history row (AI accepts too: from -> to)
    if st and st != c["status"]:
        detail = {"override": body["override_reason"]} if body.get("override_reason") else {}
        review_ms = body.get("review_ms")
        if not internal and st == "approved" and type(review_ms) is int and 0 < review_ms <= 86_400_000:
            detail["review_ms"] = review_ms
        log(cid, rv, "decision", c["status"], st, detail or None)
    if not internal:
        _ai_settle(cid, saved=True)
    if st in ("approved", "rejected") and meta(cid).get("needs_admin"):
        set_meta(cid, needs_admin=None)  # v0.4.6 #3: decided = handled
    # (audit 2026-10 P2: a never-firing "stale after save" check was removed; the check under WRITE_LOCK above is the real one)
    out = card(cid, None if internal else request.state.user)
    if not st and changes:
        out["save_problems"] = validate(f) | hard_errors(f)  # saved, but tell the person what still blocks approval
    if exp_notice and not moved:
        out["notice"] = EXPORTED_EDIT_NOTE
    # v0.4.9 (data-manager): an approved card edited into a blocked value says plainly that it is back in Pending, and why
    if moved:  # DM1 (v0.4.9): one short line that says the state changed and which fields to fix
        ks_ = list(
            dict.fromkeys(LABEL.get("first_name" if k == "name" else k, k) for k in (validate(f) | hard_errors(f)))
        )
        out["notice"] = (
            "Moved back to Pending: fix "
            + (", ".join(ks_[:3]) if ks_ else "the problems shown")
            + " to approve it again."
        )
    return out


def scrub_refusal(ref, user, c=None):
    """v0.4.6 #1: a reviewer's 'approved card in another batch' answer names no card they can't open.
    v0.4.7 #1: nor any card outside the batch being reviewed (the reviewer's own older batches included)."""
    if not scoped(user):
        return ref
    try:
        b = json.loads(ref.body)
    except Exception:
        return ref
    vis = visible_ids(user)
    if c is not None:
        vis = panel_vis(c, vis)
    if (
        b.get("need") in ("resolve_duplicate", "true_duplicate")
        and b.get("other") is not None
        and b["other"] not in vis
    ):
        b["error"] = (
            "A card in another batch looks like the same person and is already approved. Mark this one Different, or reject it."
        )
        b["other"] = None
        return JSONResponse(b, ref.status_code)
    if b.get("need") != "confirm_cross_batch":
        return ref
    oth = [i for i in b.get("others") or [] if i in vis]
    n_ = len(b.get("others") or [])
    b["error"] = (
        f"{plural(n_, 'approved card')} {_ob(n_)} {'looks' if n_ == 1 else 'look'} like the same person"
        + (" (exported before)" if b.get("exported") else "")
        + ". Approving may send the same person to MC Trade twice."
    )
    b["others"] = oth
    b["other"] = oth[0] if oth else None
    b["hidden_n"] = n_ - len(oth)
    return JSONResponse(b, ref.status_code)


# 2026-12: runs on every note; each blank can match in one way only, or a long gap would keep the server busy for minutes
STALE_DUP = re.compile(r"(?<!\s)\s*(?:\|\s*)?Duplicate of #\d+ \(details merged\)")


def _keep_apart_ids(body):
    """The card numbers listed in body['keep_apart'] ('none of these are the same person'); empty unless it is a list."""
    ka = body.get("keep_apart")
    return {int(x) for x in ka if str(x).isdigit()} if isinstance(ka, list) else set()


def approval_check(c, f2, body, changes=None, loaded=None):
    """The one validator for approving a card. Returns a JSONResponse refusing it, or None.
    loaded: what _active() gave this request, when the caller has it already (a bulk approve checks up to thousands of cards)."""
    cid = c["id"]
    hard = hard_errors(f2)
    if hard:  # list every problem at once; the hard ones can't be overridden
        all_e = validate(f2) | hard
        return JSONResponse(
            {
                "error": "Some values can't be approved even with a reason: " + "; ".join(all_e.values()),
                "need": "fix",
                "errors": all_e,
                "hard": list(hard),
            },
            422,
        )
    errs = validate(f2)
    kept_override = c["status"] == "approved" and meta(cid).get("override") and not changes
    if errs and body.get("_reason_bad"):
        return JSONResponse(
            {"error": body["_reason_bad"], "need": "reason", "errors": {"override_reason": body["_reason_bad"]}}, 422
        )
    if errs and not (body.get("override_reason") or "").strip() and not kept_override:
        return JSONResponse(
            {"error": "Please fix: " + "; ".join(errs.values()), "need": "fix_or_override", "errors": errs}, 422
        )
    cs, metas = loaded or _active()
    if body.get("dup_resolution") == "keep_both" or body.get("keep_apart"):
        metas.setdefault(cid, {})["kept_apart"] = json.dumps(
            sorted(_kept(metas.get(cid) or {}) | set(_keep_ids(c, f2, cs, metas, body)))
        )
    if body.get("crm_action"):
        act_ = body["crm_action"]
        metas.setdefault(cid, {})["crm_action"] = None if act_ == "undecided" else act_
    d = dupes(c | {"fields": f2, "status": "approved"}, cs, metas)
    appr = [
        x
        for x in d["open"]
        if x["card_id"] != cid and x["blocking"] and (store.get(x["card_id"]) or {}).get("status") == "approved"
    ]
    if appr:
        x = appr[0]
        how = (
            "Merge this card into it, or reject this card."
            if x.get("strong")
            else "Use the choices in the orange box: merge into that card, or mark them as different people."
        )
        return JSONResponse(
            {
                "error": f"Card #{x['card_id']} for what looks like the same person is already approved. {how}",
                "need": "resolve_duplicate",
                "other": x["card_id"],
                "strong": bool(x.get("strong")),
            },
            409,
        )
    # round 7: approved cards in OTHER batches with the same email or the same phone (any format; skeptic R7-4) need an explicit
    # confirm. A same-photo match alone only warns (it is shown in the box; newcomer r7 F2). Kept-apart pairs were already decided.
    kept_ = _kept(metas.get(cid) or {})
    ka_ = _keep_apart_ids(body)
    other = (
        []
        if (metas.get(cid) or {}).get("dup_resolution") == "keep_both"
        else [
            x
            for x in _cross_batch(c, f2, _alike(c | {"fields": f2}, cs, metas), metas)
            if {"same email", "same phone"} & set(x["why"]) and x["card_id"] not in kept_ | ka_
        ]
    )
    if other and not body.get("confirm_cross_batch"):  # skeptic R8-1: keep_apart only covers the cards it names
        x = other[0]
        ex_ = any(o["exported"] for o in other)
        lst = ", ".join(
            f"#{o['card_id']} ({', '.join(o['why'])}{', exported' if o['exported'] else ''})" for o in other
        )
        return JSONResponse(
            {
                "error": f"Approved cards in another batch look like the same person: {lst}"
                + ". Approving this one too may send the same person to MC Trade twice.",
                "need": "confirm_cross_batch",
                "other": x["card_id"],
                "others": [o["card_id"] for o in other],
                "exported": bool(ex_),
            },
            409,
        )
    # with updates on there is a choice: one that was about another contact is asked again
    again = (
        d["crm_state"] in ("ask", "same")
        and d["updates_enabled"]
        and not d["crm_chosen"]
        and not body.get("crm_action")
    )
    if d["crm"] and (not d["crm_action"] or again):
        return JSONResponse(
            {
                "error": f"{d['crm'][0]['name']} may already be in MC Trade.",
                "need": "crm_choice",
                "matches": [x | {"why_text": _why(x["why"])} for x in d["crm"]],
                "sure": d["crm_sure"],
                "state": d["crm_state"],
            },
            409,
        )
    return None


def _field_flagged(fl, k):
    """True when the field fails validation or has a rule-based hint (plausibility)."""
    from . import plausibility as _pl

    key = "name" if k in ("first_name", "last_name") else k
    try:
        hs = {x.get("field") for x in _pl.check(json.loads(json.dumps(fl)))}
    except Exception:
        hs = set()
    return key in hs or k in hs or key in validate(fl)


def _phone_ok(p):
    from . import mctrade_export as _mx

    d = _digits(_mx.EXT.sub("", p.get("number") or ""))
    return len(d) >= 10 or (str(p.get("number") or "").strip().startswith("+") and len(d) >= 8)


def email_replacements(tf, add, sf=None):
    """(emails kept on the target, [(misread target email, valid look-alike that replaces it)]). Same rule for the merge and its preview.
    Round 11 (part-timer r4): the target's email counts as misread when it fails a check, OR it was read with low confidence
    (< 60 %) while the other card's was read well, OR the card's website domain matches the look-alike but not it."""
    from difflib import SequenceMatcher as _SM

    keep_, rep = [], []
    ct = (tf.get("confidence") or {}).get("emails")
    cs = (sf.get("confidence") or {}).get("emails") if sf else None
    site = re.sub(r"^(https?://)?(www\.)?", "", (tf.get("website") or (sf or {}).get("website") or "").lower()).split(
        "/"
    )[0]
    dom = lambda e: e.lower().rsplit("@", 1)[-1]
    for t_ in tf.get("emails", []) or []:
        twin = next((a_ for a_ in add if _SM(None, t_.lower(), a_.lower()).ratio() >= 0.8), None)
        if not twin or _field_flagged(dict(tf, emails=[twin]), "emails"):
            keep_.append(t_)
            continue
        bad = (
            _field_flagged(dict(tf, emails=[t_]), "emails")
            or (ct is not None and ct < 0.6 and (cs is None or cs >= 0.8))
            or (site and dom(twin) == site and dom(t_) != site)
        )
        if bad:
            rep.append((t_, twin))
        else:
            keep_.append(t_)
    return keep_, rep


def email_fails_check(a_, tf, sf):
    """Round 12 (coordinator r4 #3): the other card's email fails validation or plausibility (checked against the merged
    card's website, name and company), so a merge never adds it."""
    ctx = dict(tf, emails=[a_], website=tf.get("website") or (sf or {}).get("website") or "")
    return _field_flagged(ctx, "emails")


def email_is_misread_copy(a_, keep_, tf, sf):
    """Round 11 (coordinator r4 N1): the other card's email is a near-copy of one the target keeps AND it is the worse read
    (fails a check, or a lower read score). Then it is not added as a second address."""
    from difflib import SequenceMatcher as _SM2

    if not any(_SM2(None, a_.lower(), t_.lower()).ratio() >= 0.8 for t_ in keep_):
        return False
    if _field_flagged(dict(tf, emails=[a_]), "emails"):
        return True
    cs = ((sf or {}).get("confidence") or {}).get("emails")
    ct = (tf.get("confidence") or {}).get("emails")
    return cs is not None and ct is not None and cs < ct


def _garbled_addr(v):
    """An OCR-garbled street address: a letter o/O/l/I glued to digits ("380oEmbassy", "12l0 Main") or a number run into the word."""
    v = str(v or "")
    return bool(re.search(r"\d[oOlI](?=[A-Za-z\d])|\d[oOlI]\b|\d{2,}[A-Za-z]{4,}", v))


def _merge_ws(v):
    return re.sub(r"[\s,.]+", " ", str(v or "")).strip().lower()


def _merge_unreadable(k, v):
    """v0.4.5 #8: a value that fails a check (misread, garbled) is not copied into the note of the kept card."""
    try:
        g_ = garbled_errors({k: v, "confirmed_ok": {}})
        return bool(g_.get("name" if k == "first_name" else k))
    except Exception:
        return False


def merge_pick(tf, sf, k):
    """Which value a merge keeps for field k: 'src' (this card's), 'tgt' (the target's) or None (nothing to take).
    Round 8 (part-timer r2): the target's value wins unless it is empty, or it is flagged (validation / hint) and the other
    card's value is not ('Akron, OH' beats 'Akron. OH')."""
    a, b = tf.get(k), sf.get(k)
    if not b or a == b:
        return None
    if k == "website" and (
        re.match(r"^(https?://)?www(?!\.)", str(b), re.I)
        or not plausible_site(b, list(tf.get("emails") or []) + list(sf.get("emails") or []))
    ):
        return None  # round 11 (coordinator r4 N1): a garbled website ("wwwsummit…") is never carried over
    t2 = dict(tf)
    t2[k] = b
    tf = dict(tf, confirmed_ok={})
    t2["confirmed_ok"] = {}  # round 23 (mctrade-admin r22 H1): a confirmation never rides a merge
    # round 20 (coordinator r19): a garbled value never replaces a clean one ('118o' over '1180')
    if k in garbled_errors(t2):
        if not a:
            return None
        if k not in garbled_errors(tf):
            return "tgt"
    # round 12 (coordinator r4 #3): the other card's value is taken only when it passes validation and plausibility
    if k != "title" and _field_flagged(t2, k):
        return "tgt" if a else None
    if not a:
        return "src"
    if _field_flagged(tf, k) and not _field_flagged(t2, k):
        return "src"
    # v0.4.3 #6 (coordinator/data-manager): the fuller value wins
    if k in ("address", "company", "department") and not _field_flagged(t2, k):
        wa, wb = set(re.sub(r"\W+", " ", str(a).lower()).split()), set(re.sub(r"\W+", " ", str(b).lower()).split())
        if wa < wb:
            return "src"
    if k == "address" and _garbled_addr(a) and not _garbled_addr(b):
        return "src"  # round 14 (coordinator r6 #3): "380oEmbassy" loses to "3800 Embassy"
    # round 10 (coordinator r3 2): for the title, the fuller one wins ("VP" < "VP, Sales & Marketing"); when they say
    # different things, the target keeps its title and the other one goes into the note (see the merge code)
    if k == "title" and not _field_flagged(t2, k):
        na, nb = re.sub(r"\W+", " ", a.lower()).split(), re.sub(r"\W+", " ", b.lower()).split()
        # round 15 (coordinator r14 #5): the longer title wins only when it is a clean, verified read (QR/edited) or the
        # target's own title was hard to read; otherwise the target's (cleaner) title is kept and the other goes to the note
        if (
            len(b) > len(a)
            and set(na) <= set(nb)
            and (
                len(na) == 1
                and len(a) <= 4
                or ((tf.get("confidence") or {}).get("title") or 1) < 0.6
                or ((sf.get("confidence") or {}).get("title") or 0) >= 0.9
            )
        ):
            return "src"
    return "tgt"


@router.post("/api/cards/{cid}/merge-preview")
def merge_preview(cid: CardId, request: Request, body: dict = Body(...)):
    """Read-only: what merging this card's (typed) fields into card `into` would keep, per field (same rule as the merge)."""
    t = store.get(strict_id(body.get("into") if isinstance(body, dict) else None, "into"))  # round 13: strict id
    _u = getattr(request.state, "user", None)
    if t and not can_see(_u, t["id"]):
        t = None  # v0.4.6 #1
    if t and scoped(_u) and store.get(cid) and t["id"] not in panel_vis(store.get(cid), {t["id"]}):
        t = None  # v0.4.7 #1: this batch only
    if not t:
        return JSONResponse({"error": "Card to merge into was not found."}, 404)
    shape = fields_shape_problem(body.get("fields"))
    if shape:
        return JSONResponse({"error": shape, "need": "fix"}, 422)
    f = body.get("fields") or (store.get(cid) or {}).get("fields") or {}
    tf = t["fields"]
    _sq = lambda v: re.sub(r"\s+|(?<=\w),(?=\s)", "", str(v or "").lower())
    _ws = lambda v: " ".join(str(v or "").replace(" ,", ",").split()).lower()
    out = []
    for k in TEXT_FIELDS:
        pk = merge_pick(tf, f, k)
        if pk == "tgt" and tf.get(k) and _ws(tf.get(k)) == _ws(f.get(k)):
            continue  # round 13: only extra spaces / capitals differ
        # round 14 (coordinator r6): words joined/split: shown, not hidden
        if pk and tf.get(k) and _sq(tf.get(k)) == _sq(f.get(k)):
            # v0.4.1 #5 (datamanager #5): the row says what the merge REALLY keeps (it said "kept: #703's" while this card's was used)
            row = {"why": "spacing" if pk == "tgt" else "fuller", "to_note": False}
        elif pk:
            # round 13 (coordinator r5 N3): the real reason the other value wins
            why = ""
            if pk == "src" and tf.get(k):
                why = "fails_check" if _field_flagged(tf, k) else "fuller"
            if k == "title":
                to_note = (f.get(k) or "").lower() not in (tf.get(k) or "").lower()
            else:
                to_note = bool(tf.get(k))
            row = {"why": why, "to_note": to_note and pk == "tgt"}
        elif f.get(k) and _ws(tf.get(k)) != _ws(f.get(k)):
            # a value that fails a check never moves over; without this row the page would say 'nothing is lost'
            pk = "tgt" if tf.get(k) else "none"
            row = {"why": "not_kept", "to_note": bool(tf.get(k)) and not _merge_unreadable(k, f[k])}
        else:
            continue
        out.append({"field": k, "target": tf.get(k) or "", "this": f.get(k) or "", "keep": pk} | row)
    add = [x for x in f.get("emails") or [] if x not in (tf.get("emails") or [])]
    # round 11 (part-timer r4): the preview says REPLACE for a misread email
    keep_, rep = email_replacements(tf, add, f)
    drop = [
        a_
        for a_ in add
        if not any(a_ == n_ for _, n_ in rep)
        and (email_is_misread_copy(a_, keep_, tf, f) or email_fails_check(a_, tf, f))
    ]
    # round 13 (coordinator r5 N2)
    why_ = {
        a_.lower(): "misread" if email_is_misread_copy(a_, keep_, tf, f) and (tf.get("emails") or []) else "fails_check"
        for a_ in drop
    }
    return {
        "rows": out,
        "email_replace": [{"old": o_, "new": n_} for o_, n_ in rep],
        "email_drop": drop,
        "email_drop_why": why_,
    }


def _cross_batch(c, f, cs, metas):
    """Approved, non-archived cards in OTHER batches sharing this card's photo, an email (case/space-insensitive) or a phone
    (digits, extension ignored). Ordered: same photo first, then by card number (the order everywhere in the UI)."""
    from . import mctrade_export as _mx

    m = metas.get(c["id"]) or {}
    b = m.get("batch")

    def ph(fl):
        return {
            d[-10:]
            for d in (_digits(_mx.EXT.sub("", p.get("number") or "")) for p in fl.get("phones") or [])
            if len(d) >= 10
        }

    def em(fl):
        # v0.4.9 #3: '+tag' ignored
        return {mctrade_sync.norm_email(e) for e in fl.get("emails") or [] if (e or "").strip()}

    e0, p0, out = em(f), ph(f), []
    _sent = sent_ids()
    for o in cs:
        if o["id"] == c["id"] or o["status"] != "approved":
            continue
        om = metas.get(o["id"]) or {}
        if om.get("archived") or (b and om.get("batch") == b):
            continue
        why = []
        if m.get("sha256") and om.get("sha256") == m.get("sha256"):
            why.append("same photo")
        if e0 & em(o["fields"]):
            why.append("same email")
        if p0 & ph(o["fields"]):
            why.append("same phone")
        if why:
            out.append({"card_id": o["id"], "why": why, "exported": o["id"] in _sent})
    return sorted(out, key=lambda x: ("same photo" not in x["why"], x["card_id"]))


def _req_ids(c, f2, cs, metas, body):
    # "none of these are the same person": every look-alike that isn't a duplicate scan
    if body.get("keep_apart") == "all":
        return {x["card_id"] for x in dupes(c | {"fields": f2}, cs, metas)["queue"] if not x["strong"]}
    if body.get("keep_apart"):
        return {int(x) for x in body["keep_apart"] if str(x).isdigit()}
    return {x["card_id"] for x in dupes(c | {"fields": f2}, cs, metas)["queue"]}  # legacy: all current matches


def _keep_ids(c, f2, cs, metas, body):
    from . import exporting

    q = dupes(c | {"fields": f2}, cs, metas)["queue"]
    want = _req_ids(c, f2, cs, metas, body)
    ids = [x["card_id"] for x in q if x["card_id"] in want and not x["strong"]]
    # earlier exported cards that keep this one out of the next file until somebody says who it is: they may be archived,
    # so in no look-alike list, but the same answer is about them
    ask = (exporting.prior_export(c | {"fields": f2}, metas) or {}).get("ask") or []
    picked = isinstance(body.get("keep_apart"), list)
    return ids + [i for i in ask if i not in ids and (not picked or i in want)]


def _reason_covers(cid, f):
    """An 'approve anyway' that Undo gave back stands when its reason was given for the same problems. No reason ever covers
    a hard error."""
    errs = validate(f)
    return bool(errs) and not hard_errors(f) and set(errs.values()) <= set(_ov(meta(cid)).get("problems") or [])


def _recheck_approved(cid, f, rv, why):
    """An approved card that was edited or merged into is checked again; if it no longer passes it goes back to pending."""
    errs = validate(f) | hard_errors(f)
    if not errs:
        return False
    store.update(cid, status="pending", reviewer=rv, note=(store.get(cid) or {}).get("note"))
    set_meta(cid, override=None)
    log(cid, rv, "back_to_pending", "approved", "pending", {"why": why, "problems": list(errs.values())})
    return True


# ---------------------------------------------------------------- reviewer corrections -> labelled benchmark data
CORR = os.environ.get(
    "CORRECTIONS_DIR",
    paths.data("corrections")
    if os.environ.get("GAC_DATA_DIR")
    else os.path.join(os.path.dirname(__file__), "..", "bench", "corrections"),
)
GT_KEYS = ("first_name", "last_name", "title", "company", "department", "emails", "phones", "website", "address")


def save_correction(cid, final):
    """When a card a person edited is approved, keep (photo, approved fields) as a labelled example in bench/corrections/.
    Off with setting corrections_enabled=0. Photos here follow the same photo-retention period (see purge)."""
    if auth.get_setting("corrections_enabled") != "1":
        return
    src = sources(cid)
    edited = sorted(k for k, v in src.items() if str(v).startswith(("edited", "ai")))
    if not edited:
        return
    c = store.get(cid)
    img = c.get("image") or ""
    p = os.path.join(UP, os.path.basename(img))
    if not img or not os.path.isfile(p):
        return
    os.makedirs(CORR, exist_ok=True)
    name = f"card{cid}_{(meta(cid).get('sha256') or uuid.uuid4().hex)[:8]}{os.path.splitext(img)[1] or '.jpg'}"
    import shutil

    shutil.copyfile(p, os.path.join(CORR, name))
    gp = os.path.join(CORR, "gt.json")
    try:
        with open(gp) as fh:
            gt = json.load(fh)
    except (FileNotFoundError, ValueError):
        gt = {}
    gt = {k: v for k, v in gt.items() if not k.startswith(f"card{cid}_")}
    gt[name] = {k: final.get(k) or ([] if k in ("emails", "phones") else "") for k in GT_KEYS} | {
        "phones": [
            {"type": p_.get("type", "work"), "number": p_.get("number", "")} for p_ in final.get("phones") or []
        ],
        "cat": ["correction"],
        "corrected_fields": edited,
        "saved": time.time(),
    }
    with open(gp + ".tmp", "w") as fh:
        json.dump(gt, fh, indent=1)
    os.replace(gp + ".tmp", gp)


# ---------------------------------------------------------------- back of the card (optional second photo)
@router.post("/api/cards/{cid}/back")
async def add_back(cid: CardId, request: Request, image: UploadFile = File(...), confirm_other_person: str = Form("")):
    from starlette.concurrency import run_in_threadpool
    from . import formats

    if not await run_in_threadpool(store.get, cid):
        raise HTTPException(404, "Card not found")
    if (await run_in_threadpool(meta, cid)).get("archived"):
        return _archived_409(cid)
    data = await image.read()
    if not data or len(data) > MAX_BYTES:
        return JSONResponse({"error": "File is empty or larger than 25 MB."}, 422)

    try:
        data = await run_in_threadpool(formats.normalize_photo, data)
    except formats.FormatError as e:
        return JSONResponse({"error": str(e)}, 422)
    problem = await run_in_threadpool(_check_image, data)
    if problem:
        return JSONResponse({"error": problem}, 422)
    r = await run_in_threadpool(
        attach_back,
        cid,
        data,
        (".jpg" if formats.is_jpeg(data) else os.path.splitext(image.filename or "")[1].lower()),
        request.state.user["initials"],
        bool(confirm_other_person),
        request.state.user,
    )
    if isinstance(r, tuple):
        return JSONResponse(*r)
    return r


def attach_back(cid, data, ext, initials, confirm_other_person=False, user=None):
    """Reads a back-of-card photo and fills gaps on card cid. Returns a dict, or (error_body, status) on refusal."""
    from . import formats

    c = store.get(cid)
    if not c:
        return BACK_GONE
    # round 15 (reviewer r14): pause the AI double-check queue while this OCR runs
    BACK_BUSY.set()
    try:
        r = scan_limited(data, None, False)
    finally:
        BACK_BUSY.clear()
    f0, b0 = c["fields"], r["fields"]
    if not confirm_other_person and _other_person(f0, b0):
        who_b = f"{b0.get('first_name', '')} {b0.get('last_name', '')}".strip() or b0.get("company") or "someone else"
        return (
            {
                "error": f"This back photo looks like a different person's card ({who_b}), not "
                f"{(f0.get('first_name', '') + ' ' + f0.get('last_name', '')).strip() or 'this card'}. Nothing was added. "
                "Scan it as its own card, or confirm that it really is the back of this card.",
                "need": "confirm_other_person",
                "back_name": who_b,
            },
            409,
        )
    if turn := (b0.get("photo") or {}).get("turn"):  # saved upright, like the front (ingest)
        data, ext = formats.turned(data, turn), ".jpg"
    name = uuid.uuid4().hex + "_back" + (ext if ext in (".jpg", ".jpeg", ".png", ".webp") else ".jpg")
    with open(os.path.join(UP, name), "wb") as fh:
        fh.write(data)
    # audit 2026-10: a replaced back photo is no longer deleted here (Undo restores the old one and needs the file); it is
    # unreferenced from now on, so the retention clean-up removes it with its thumbnails as an orphan
    try:
        with WRITE_LOCK, store.tx():
            if store.get(cid):
                return _attach_back_write(cid, c, r, name, initials, user)
        remove_photo(name)  # the card was deleted permanently while its back was being read
        return BACK_GONE
    except BaseException:
        remove_photo(name)
        raise


BACK_GONE = ({"error": "This card was deleted in the meantime. The photo was not kept."}, 404)


from . import parser as _P

SITE_TLDS = _P.KNOWN_TLDS | set(
    "com net org edu gov mil us io co info biz ca uk de fr it es nl be ch at au nz jp cn in br mx ie se no dk fi pl pt "
    "app dev ai tv me health law pro global group tech online site store shop church school example".split()
)  # audit 2026-10: one list with the parser


def plausible_site(w, emails=()):
    """Round 10 (skeptic R9-4): a website read from the back of a card is only filled in when its domain matches an email
    domain on the card, or it is a normal-looking domain with a known ending (OCR junk like 'wvw.c0m.xq' is dropped)."""
    d = _site_domain(str(w or "").strip()).split(":")[0]
    if re.search(r"[^\x00-\x7f]", d):  # v0.4.7 #9: an IDN website ('www.müller.de') is checked as its punycode form
        try:
            d = d.encode("idna").decode("ascii")
        except (UnicodeError, ValueError):
            return False
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", d):
        return False
    root = ".".join(d.split(".")[-2:])
    if _mail_on(root, emails):
        return True
    parts = d.split(".")
    name = parts[-2]
    return (
        parts[-1] in SITE_TLDS
        and len(name) >= 2
        and not name.isdigit()
        and not name.startswith("-")
        and not name.endswith("-")
    )


def site_matches_email(w, emails):
    root = ".".join(_site_domain(str(w or "").strip()).split(".")[-2:])
    return bool(root) and _mail_on(root, emails)


def _mail_on(root, emails):
    """An email whose domain is root or one of its subdomains."""
    doms = (str(e).lower().rsplit("@", 1)[-1] for e in emails if "@" in str(e))
    return any(ed == root or ed.endswith("." + root) for ed in doms)


def _attach_back_write(cid, c0, r, name, initials, user):
    """Skeptic R8-2: the slow OCR runs outside the lock; the gap-fill is applied to the card AS IT IS NOW (a save made
    meanwhile is kept), unsafe OCR values are dropped, and an approved card is re-checked / flagged for re-export."""
    from . import pipeline

    c = store.get(cid)
    f = c["fields"]
    b = dict(r["fields"])
    filled = {}
    src = sources(cid)
    low_, back_ = low_fields(b), dict.fromkeys(QR_KEYS + ("credentials", "other_address"), "back")
    held = {}
    # round 11 (skeptic R10-1): only emails that are literally printed on the back are added (the parser can guess one
    # from a name + website line, e.g. st@strandline-analytics.net); a guessed one is reported, not saved
    txt_ = re.sub(r"\s+", "", (r.get("text") or "").lower())
    if b.get("emails"):
        lit = [e for e in b["emails"] if re.sub(r"\s+", "", str(e).lower()) in txt_]
        if len(lit) != len(b["emails"]):
            held["emails"] = [e for e in b["emails"] if e not in lit]
        b["emails"] = lit
    # round 11 (skeptic R10-4): a website from the back is filled only when it matches an email domain on the card; with
    # no email at all, a normal-looking domain printed on the back is used. Anything else is reported, not saved.
    if b.get("website") and not f.get("website"):
        em_ = list(f.get("emails") or []) + list(b.get("emails") or [])
        w_ = b["website"]
        has_mail = any("@" in str(e) for e in em_)
        dom_ok = plausible_site(w_, em_) and (not has_mail or site_matches_email(w_, em_))
        printed = re.sub(r"^(https?://)?(www\.)?", "", str(w_).lower()).split("/")[0] in txt_
        if not (dom_ok and printed):
            held["website"] = w_
            b.pop("website")
    for k in QR_KEYS + ("credentials", "other_address"):
        if (
            b.get(k)
            and not f.get(k)
            and not str(src.get(k, "")).startswith("edited")
            and not payload_problems({k: b[k]})
        ):
            if k == "website" and not plausible_site(b[k], list(f.get("emails") or []) + list(b.get("emails") or [])):
                continue  # skeptic R9-4
            f[k] = b[k]
            filled[k] = b[k]
            _carry_check(f, src, b, back_, low_, k)
    for k in ("emails", "phones"):
        if f.get(k) and b.get(k):
            have = {json.dumps(x, sort_keys=True) for x in f[k]}
            add = [
                x
                for x in b[k]
                if json.dumps(x, sort_keys=True) not in have
                and (k != "phones" or _digits(x["number"]) not in {_digits(y["number"]) for y in f[k]})
            ]
            add = [x for x in add if not payload_problems({k: [x]})]
            if add:
                f[k] = f[k] + add
                filled[k] = add
                src[k] = src.get(k) or "back"
                _carry_check(f, src, b, back_, low_, k, added=True)
    if filled and (f.get("photo") or {}).get("note") == "empty" and pipeline.read_enough(f):
        del f["photo"]["note"]  # only a logo on the front: the details are on the back, and they were read
    if user:
        snapshot([cid], user, f"Add back of card #{cid}")
    store.update(cid, fields=f)
    if filled and c["status"] == "approved":
        if cid in sent_ids():
            set_meta(cid, reexport=time.time())
            log(cid, initials, "reexport_needed", detail={"why": "back of card added after export"})
        _recheck_approved(cid, f, initials, "back of card added after approval")
    with db() as x:
        x.execute(
            "UPDATE cards SET raw_text=? WHERE id=?",
            ((c.get("raw_text") or "") + "\n\n--- back of card ---\n" + r["text"], cid),
        )
    # the file names (random numbers): a photo that is replaced or undone belongs to no card any more, and a delete on
    # request has to find it all the same. `replaced`: it may be from before 2026-12, when no name was written down
    files = {k: v for k, v in (("file", name), ("replaced", meta(cid).get("back_image"))) if v}
    set_meta(cid, back_image=name, field_sources=json.dumps(src))
    log(cid, initials, "back_added", detail={"filled": list(filled)} | ({"not_added": held} if held else {}) | files)
    _seal()
    return {"filled": list(filled), "not_added": held, "card": card(cid, user)}


def _other_person(f, b):
    """The back names a different person (both sides have a last name and they differ), or a different company with
    no name in common. A plain back (logo, services list) never counts as another person."""
    fl, bl = mctrade_sync.name_key(f.get("last_name")), mctrade_sync.name_key(b.get("last_name"))
    ff, bf = mctrade_sync.name_key(f.get("first_name")), mctrade_sync.name_key(b.get("first_name"))
    if bl and fl and bl != fl:
        return True
    if bf and ff and bl and bf != ff and bf[:1] != ff[:1]:
        return True
    return False


@router.post("/api/cards-bulk")
def bulk(request: Request, body: dict = Body(...)):
    # round 11 (skeptic R10-2): only a real true confirms ("no" is not yes)
    for k_ in ("confirm_cross_batch", "confirm_redecide"):
        if k_ in body:
            body[k_] = body[k_] is True
    if body.get("dry_run") is True:
        return _bulk(
            request, body
        )  # only reads (the real approval checks everything again): nobody's save waits for it
    with WRITE_LOCK, store.tx():
        try:
            return _bulk(request, body)
        finally:
            _seal()


def _bulk(request, body):
    if not isinstance(body, dict):
        return JSONResponse({"error": "Send a JSON object."}, 422)
    """body: ids, status, versions {id: version} (round 7: required per card; a stale or missing one skips that card)."""
    st = body.get("status")
    user = request.state.user
    rv = user["initials"]
    if st not in ("pending", "approved", "rejected"):
        raise HTTPException(400, "bad status")
    # round 13 (skeptic r11 R11-2): a list of strict card ids (empty = nothing to do), all valid, no repeats; else 422 and nothing changes
    raw = body.get("ids")
    if not isinstance(raw, list) or len(raw) > 5000:
        return JSONResponse({"error": "ids must be a list of card numbers.", "need": "bad_id"}, 422)
    ids = [strict_id(i, "ids entry") for i in raw]
    if len(set(ids)) != len(ids):
        return JSONResponse({"error": "ids lists a card more than once.", "need": "bad_id"}, 422)
    vis_ = visible_ids(user)  # v0.4.6 #1: another person's card is 'doesn't exist' for a reviewer
    miss = [i for i in ids if not store.get(i) or (vis_ is not None and i not in vis_)]
    if miss:
        return JSONResponse(
            {"error": "These cards don't exist: " + ", ".join(f"#{i}" for i in miss[:20]), "need": "bad_id"}, 422
        )
    arc = [i for i in ids if meta(i).get("archived")]
    if arc:
        return JSONResponse(
            {
                "error": "These cards are archived and can't be changed: "
                + ", ".join(f"#{i}" for i in arc[:20])
                + ". Nothing was changed.",
                "need": "archived",
            },
            409,
        )
    # round 15 (newcomer r14 BLOCKER): a bulk action made from a one-batch queue only touches THAT batch
    sb = body.get("batch")
    if isinstance(sb, str) and sb and sb != "all":
        out_ = [i for i in ids if ((meta(i).get("batch") or "__none__") != sb)]
        if out_:
            return JSONResponse(
                {
                    "error": f"{len(out_)} selected {_s(len(out_), 'card')} are not in the batch shown ({', '.join(f'#{i}' for i in out_[:20])}). Nothing was changed: reload the queue and select again.",
                    "need": "wrong_batch",
                    "ids": out_,
                },
                409,
            )
    from . import consistency

    todo, skipped, warnings, as_new, crm_new, to_check = [], [], [], set(), [], {}
    vers = body.get("versions") if isinstance(body.get("versions"), dict) else {}
    # read once for all cards (this used to happen again for each one): nothing is written before the last check
    cs, metas = _active()
    for i in ids:
        c = store.get(i)
        if not c or c["status"] == st:
            continue
        v_ = vers.get(str(i), vers.get(i))
        if not v_ or v_ != card_version(c):
            skipped.append(
                {
                    "id": i,
                    "need": "stale",
                    "why": "changed since the list was loaded (or no version sent): reload and try again",
                }
            )
            continue
        if c["status"] != "pending" and not body.get("confirm_redecide"):
            skipped.append({"id": i, "why": f"already {c['status']}"})
            continue
        # confirm_redecide covers a whole selection, so it can't mean "also the person who asked not to be contacted" or "also
        # the copy whose details are on another card". Those are approved one at a time, after a move back to pending.
        merged_ = str((metas.get(i) or {}).get("dup_resolution") or "").startswith("merged_into:")
        if st == "approved" and (merged_ or c["status"] == "rejected"):
            skipped.append(
                {
                    "id": i,
                    "need": "merged" if merged_ else "rejected",
                    "why": "merged into another card as a duplicate (open it to change that)"
                    if merged_
                    else "was rejected (to approve it, open it and move it back to pending first)",
                }
            )
            continue
        # v0.4.12 (review F3): the one-card rule
        if st == "rejected" and exported_stays(c):
            skipped.append(
                {
                    "id": i,
                    "need": "exported_reject",
                    "why": "already exported (it is in an MC Trade file), so it can't be rejected here",
                }
            )
            continue
        if st == "approved":
            _e = {**validate(c["fields"]), **hard_errors(c["fields"])}  # round 14 (coordinator r6 #1): name the problem
            if _e:
                skipped.append({"id": i, "why": "; ".join(dict.fromkeys(_e.values()))[:300]})
                continue
            # several people read as one card: their details are mixed, and nobody has looked at the photo yet
            found = consistency.several_cards(c["fields"], c.get("raw_text"))
            if found and _several(found, c["fields"], sources(i)):
                skipped.append(
                    {
                        "id": i,
                        "need": "several",
                        "why": "the photo seems to hold more than one card (open it: scan each card on its own, or approve "
                        "it there if it is one)",
                    }
                )
                continue
            # cross-batch look-alikes: approved, with a warning
            ref = approval_check(c, c["fields"], {"confirm_cross_batch": True}, loaded=(cs, metas))
            if ref is not None and json.loads(ref.body).get("need") == "crm_choice" and not _updates_on(cs):
                # round 20 (newcomer r19): with updating switched off there is no choice to make: bulk adds the person as new
                # (stored with the approval below: a dry run and a "nothing was changed yet" answer store nothing)
                metas.setdefault(i, {})["crm_action"] = "create_new"
                as_new.add(i)
                ref = approval_check(c, c["fields"], {"confirm_cross_batch": True}, loaded=(cs, metas))
            if ref is not None:  # say WHICH check stopped it (newcomer r6: the old reason was vague)
                rb = json.loads(ref.body)
                need, oth = rb.get("need"), rb.get("other")
                skipped.append(
                    {
                        "id": i,
                        "need": need,
                        "why": {
                            "crm_choice": "MC Trade choice needed (open it: update existing or add as new)",
                            "confirm_cross_batch": f"an approved card #{oth} in another batch looks like the same person (open it to confirm)",
                            "resolve_duplicate": f"possible duplicate of approved card #{oth} (open it to merge or keep both)",
                        }.get(need, "possible duplicate (open it)"),
                    }
                )
                continue
            d = dupes(c, cs, metas)
            if d["unresolved_queue"]:  # round 15: name WHICH cards
                bl = [x for x in d["open"] if x["blocking"]]
                skipped.append(
                    {
                        "id": i,
                        "need": "resolve_duplicate",
                        "others": [x["card_id"] for x in bl],
                        "why": "possible duplicate of "
                        + ", ".join(
                            f"#{x['card_id']}"
                            + (f" {x.get('name')}" if x.get("name") else "")
                            + f" ({', '.join(x.get('why') or [])})"
                            for x in bl[:5]
                        )
                        + " (open it to merge or keep both)",
                    }
                )
                continue
            _mi = metas.get(i) or {}
            xb = (
                []
                if _mi.get("dup_resolution") == "keep_both"
                else [
                    x
                    for x in _cross_batch(c, c["fields"], _alike(c, cs, metas), metas)
                    if x["card_id"] not in _kept(_mi)
                ]
            )  # round 21
            if xb:
                warnings.append(
                    {
                        "id": i,
                        "others": [x["card_id"] for x in xb],
                        "why": "approved cards in another batch look like the same person: "
                        + ", ".join(
                            f"#{x['card_id']} ({_why(x['why'] + (['already exported'] if x.get('exported') else []))})"
                            for x in xb[:10]
                        )
                        + (f" …and {len(xb) - 10} more" if len(xb) > 10 else ""),
                    }
                )
            if i in as_new and d["crm"]:
                x = d["crm"][0]  # held: the MC Trade file leaves the card out, "as new" is not a person's answer here
                held = d["crm_state"] in ("ask", "same")
                crm_new.append({"id": i, "name": x["name"], "sample": bool(x.get("sample")), "held": held})
            low, ai_ = _open_checks(c, _mi)
            if low:
                to_check[i] = {"id": i, "fields": low, "ai": ai_}
        todo.append(c)
    W_, S_ = _bulk_scrub(
        warnings, skipped, vis_, metas
    )  # v0.4.6 #1: what a reviewer is TOLD (the audit keeps the real ids)
    # round 14 (coordinator r6): everything the ONE confirmation dialog needs, nothing changed
    if body.get("dry_run") is True:
        return {
            "dry_run": True,
            "would_approve": [c["id"] for c in todo],
            "skipped": S_,
            "lookalikes": W_,
            "to_check": list(to_check.values()),  # approved all the same if the person says so
            "crm_new": crm_new,
            "ai_pending": [
                c["id"] for c in todo if (metas.get(c["id"]) or {}).get("ai_status") in ("queued", "checking")
            ],
        }
    # Round 9 (coordinator N7): ask BEFORE approving, like the single-card path. Nothing is changed until the person
    # confirms (confirm_cross_batch) or leaves those cards out (the browser re-sends without them).
    if st == "approved" and warnings and not body.get("confirm_cross_batch"):
        return JSONResponse(
            {
                "error": f"{len(warnings)} of these {_s(len(warnings), 'card')} look like a person already approved in another batch. Nothing was changed yet.",
                "need": "confirm_cross_batch",
                "lookalikes": W_,
                "would_approve": [c["id"] for c in todo],
                "skipped": S_,
            },
            409,
        )
    done_ids = {c["id"] for c in todo}
    if todo:
        snapshot(
            [c["id"] for c in todo],
            user,
            f"Bulk {({'approved': 'approve', 'rejected': 'reject', 'pending': 'move to pending'})[st]} {len(todo)} {_s(len(todo), 'card')}",
        )
        for c in todo:
            if c["id"] in as_new:
                set_meta(c["id"], crm_action="create_new", crm_seen=None)
                log(c["id"], rv, "mc_trade_choice", detail=AS_NEW_AUTO)
            nt = c.get("note")
            if st == "approved" and STALE_DUP.search(nt or ""):
                nt = STALE_DUP.sub("", nt).strip(" |")
                set_meta(c["id"], dup_resolution=None)
            store.update(c["id"], status=st, reviewer=rv, note=nt)
            open_ = to_check.get(c["id"])
            log(
                c["id"], rv, "decision", c["status"], st, {"bulk": True} | ({"check": open_["fields"]} if open_ else {})
            )
            if st in ("approved", "rejected") and meta(c["id"]).get("ai_status") == "queued":
                AI_WAIT.pop(c["id"], None)
                set_meta(
                    c["id"],
                    ai_status="skipped",
                    ai_detail=json.dumps({"note": "the card was decided before the AI got to it"}),
                )
        for w_ in warnings:
            if w_["id"] in done_ids:
                log(
                    w_["id"],
                    rv,
                    "cross_batch_confirmed",
                    detail={"note": "bulk approve although " + w_["why"], "cards": w_["others"], "via": "bulk"},
                )
    return {"updated": [c["id"] for c in todo], "skipped": S_, "warnings": [w_ for w_ in W_ if w_["id"] in done_ids]}


def _bulk_scrub(warnings, skipped, vis_, metas=None):
    if vis_ is None:
        return warnings, skipped
    memo = {}
    W, S = copy.deepcopy(warnings), copy.deepcopy(skipped)
    for w_ in W:  # v0.4.7 #1: 'another batch' is never named to a reviewer (their own older batches included)
        _c = store.get(w_["id"])
        pv_ = panel_vis(_c, vis_, metas, memo) if _c else set()
        n_ = len(w_["others"])
        w_["others"] = [o for o in w_["others"] if o in pv_]
        if n_ > len(w_["others"]):
            w_["why"] = f"{plural(n_, 'approved card')} {_ob(n_)} look like the same person"
    for s_ in S:
        if s_.get("need") == "confirm_cross_batch":
            s_["why"] = "an approved card in another batch looks like the same person (open it to confirm)"
        if s_.get("need") == "resolve_duplicate":
            _c = store.get(s_["id"])
            pv_ = panel_vis(_c, vis_, metas, memo) if _c else set()
            oth_ = s_.get("others") or []
            if any(o not in pv_ for o in oth_):
                s_["others"] = [o for o in oth_ if o in pv_]
                s_["why"] = "possible duplicate (open it to merge or mark Different)"
    return W, S


@router.post("/api/batches/archive")
def archive(request: Request, body: dict = Body(...)):
    user = request.state.user
    rv = user["initials"]
    b = body.get("batch")
    if user["role"] != "admin":
        return JSONResponse({"error": "Only an admin can archive a batch (see the privacy note)."}, 403)
    if not isinstance(b, str) or not b:
        # fuzz 2026-10: batch: {} was a 500
        return JSONResponse({"error": "Choose the batch to archive (batch: its name)."}, 422)
    dry = body.get("dry_run") is True
    if b == "__all__":
        if body.get("confirm") != "CLEAR" and not dry:
            return JSONResponse({"error": "Type CLEAR (capital letters) to confirm archiving everything."}, 422)
        ids = [c["id"] for c in store.all_(None)]
    elif b == "__none__":
        ids = [
            r[0]
            for r in db().execute(
                "SELECT c.id FROM cards c LEFT JOIN card_meta m ON m.card_id=c.id WHERE m.batch IS NULL"
            )
        ]
    else:
        ids = [r[0] for r in db().execute("SELECT card_id FROM card_meta WHERE batch=?", (b,))]
    with WRITE_LOCK, store.tx():  # audit 2026-10 P1: like every other card change (snapshot, write, seal as one step)
        ids = [i for i in ids if not meta(i).get("archived")]
        if dry:  # for the question: an archived card can't be exported, so say what never was, before it happens
            sent_, cs_ = sent_ids(), {i: store.get(i) or {} for i in ids}
            st_ = {i: c.get("status") for i, c in cs_.items()}
            return {
                "would_archive": len(ids),
                "not_exported": sum(
                    1
                    for i in ids
                    if st_[i] == "approved"
                    and i not in sent_
                    and not meta(i).get("exported")
                    and not business_only(cs_[i].get("fields"))  # it goes in no import file
                ),
                "pending": sum(1 for i in ids if st_[i] == "pending"),
            }
        try:
            if ids:
                snapshot(ids, user, f"Archive {len(ids)} {_s(len(ids), 'card')}")
            for i in ids:
                set_meta(i, archived=1)
                log(i, rv, "archived", detail={"batch": b})
        finally:
            _seal()
    if b == "__all__":
        auth.alog(
            user["username"],
            f"Clear all test data: archived {len(ids)} {_s(len(ids), 'card')} (nothing deleted; Undo restores them): "
            + ", ".join(f"#{i}" for i in ids[:200]),
        )
    return {"archived": len(ids)}


@router.post("/api/batches/unarchive")
def unarchive(request: Request, body: dict = Body(...)):
    """Bring one archived batch back into the queue and the exports, any time later (Undo reaches back two hours only)."""
    user = request.state.user
    b = body.get("batch")
    if user["role"] != "admin":
        return JSONResponse({"error": "Only an admin can bring back an archived batch."}, 403)
    if not isinstance(b, str) or not b:
        return JSONResponse({"error": "Choose the batch to bring back (batch: its name)."}, 422)
    with WRITE_LOCK, store.tx():
        ids = [
            r[0]
            for r in db().execute(
                "SELECT m.card_id FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.archived=1 AND COALESCE(m.batch,'__none__')=? ORDER BY 1",
                (b,),
            )
        ]
        if not ids:
            return JSONResponse({"error": "That batch has no archived cards."}, 404)
        try:
            snapshot(ids, user, f"Bring back {len(ids)} {_s(len(ids), 'card')}")
            for i in ids:
                set_meta(i, archived=0)
                log(i, user["initials"], "unarchived", detail={"batch": b})
        finally:
            _seal()
    return {"brought_back": len(ids)}


# ---------------------------------------------------------------- undo
UNDO_WINDOW = int(os.environ.get("GAC_UNDO_MINUTES", "120")) * 60  # v0.4.5 #6: Undo reaches back this far, no further


KEPT_NAMES = LABEL | {
    "status": "Status",
    "meta:crm_action": "MC Trade answer",
    "meta:back_image": "Back photo",
}


def _undo_span():
    """UNDO_WINDOW in words, for the message: '2 hours', '45 minutes' (undoTitle in header.js says it the same way)."""
    m = UNDO_WINDOW // 60
    return f"{m // 60} hours" if m >= 120 and m % 60 == 0 else f"{m} minutes"


def _undo_batches(a):
    try:
        snap = json.loads(a["snapshot"])
    except Exception:
        return set()
    return {_batch_of(s_["card"]["id"]) for s_ in snap if s_.get("card")}


def _current_batch(user):
    """v0.4.7 #5: a reviewer's current batch = the own batch with the newest card."""
    mine = own_batches(user)
    if not mine:
        return None
    r = (
        db()
        .execute(
            f"SELECT m.batch FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.batch IN ({','.join('?' * len(mine))}) ORDER BY c.created DESC, c.id DESC LIMIT 1",
            list(mine),
        )
        .fetchone()
    )
    return r[0] if r else None


def _admin_undo_batch(user):
    """v0.4.8 #11 (mctrade-admin F5): an admin in the All view undoes only in the batch of their newest open action."""
    r = (
        db()
        .execute(
            "SELECT * FROM actions WHERE user_id=? AND undone IS NULL AND refused IS NULL AND ts>=? ORDER BY id DESC LIMIT 1",
            (user["id"], time.time() - UNDO_WINDOW),
        )
        .fetchone()
    )
    bs = _undo_batches(r) if r else set()
    return bs if len(bs) == 1 else {None}


def _undo_since(user):
    """The oldest action Undo still reaches. v0.4.9 #10: nothing from before this sign-in (a fresh sign-in shows no stale
    "Undo Edit #…")."""
    return max(time.time() - UNDO_WINDOW, float(user.get("_signed_in") or 0) - 1)


def _undo_archiving(a):
    """Did action `a` only put cards away (archive) or bring them back?"""
    try:
        snap = json.loads(a["snapshot"])
    except Exception:
        return False
    flag = lambda x: bool(((x or {}).get("meta") or {}).get("archived"))
    return bool(snap) and all("after" in s_ and flag(s_) != flag(s_["after"]) for s_ in snap)


def _undo_pick(user, batch, aid=None, peek=False):
    """v0.4.5 #6 (skeptic L1: Undo reached back hours into other batches): the newest open action of this person from the
    last UNDO_WINDOW, and, when a batch is given, only one whose cards are all in that batch. Exported-since ones are closed.
    v0.4.6 #2: the button (peek) and the click use the SAME rule (window + batch), also when the click names an action id."""
    # v0.4.7 #5 (skeptic F4): no batch given (the "All" view, or a hand-made request naming an id) is NOT "any batch":
    # a reviewer gets their current batch (newest own batch) and their no-batch cards only
    allow = {batch} if batch else ({_current_batch(user), None} if scoped(user) else _admin_undo_batch(user))
    q = (
        "SELECT * FROM actions WHERE user_id=? AND undone IS NULL AND refused IS NULL AND ts>=?"
        + (" AND id=?" if aid is not None else "")
        + " ORDER BY id DESC LIMIT 50"
    )
    args = (user["id"], _undo_since(user)) + ((aid,) if aid is not None else ())
    for n, r in enumerate(db().execute(q, args).fetchall()):
        if allow is not None:
            bs = _undo_batches(r)
            # "Archive all test data" spans batches, so there is no one batch to open for it: as an admin's newest action (or
            # named by its number) it is offered everywhere: its dialog promises Undo. Any other action stays in its batch.
            all_away = n == 0 and len(bs) > 1 and not scoped(user) and _undo_archiving(r)
            if not (bs and bs <= allow) and not all_away:
                continue
        if _undo_exported(r):
            if peek:
                continue  # peeking never writes; the button never promises an undo that will be refused
            with db() as c_:
                c_.execute("UPDATE actions SET refused=? WHERE id=?", (time.time(), r["id"]))
            if aid is not None:
                return r
            continue
        return r
    return None


@router.get("/api/undo")
def undo_peek(request: Request, batch: str = ""):
    r = _undo_pick(request.state.user, batch or None, peek=True)
    if not r:
        return {}
    bs = _undo_batches(r)
    b = next(iter(bs)) if len(bs) == 1 else None
    out = {
        "id": r["id"],
        "ts": r["ts"],
        "label": r["label"],
        "batch": b,
        "age_min": max(0, int((time.time() - r["ts"]) // 60)),
    }
    # v0.4.7 #5: the batch name for everyone (only your own actions are listed)
    out["batch_label"] = (metas_one(b) if b else None) or b or ""
    out["short"] = re.sub(r"\bcards? #", "#", r["label"] or "")[:40]  # v0.4.8 #11: 'Approve #935' on the button
    out["batch_short"] = (out["batch_label"] or "").split(" · ")[0].strip()[:24]
    out["window_min"] = UNDO_WINDOW // 60
    return out


def metas_one(batch):
    r = (
        db()
        .execute("SELECT batch_label FROM card_meta WHERE batch=? AND batch_label IS NOT NULL LIMIT 1", (batch,))
        .fetchone()
    )
    return r[0] if r else None


def _undo_exported(a):
    """Cards of action `a` that were exported after it (v0.4.3 #1)."""
    try:
        snap = json.loads(a["snapshot"])
    except Exception:
        return []
    return [
        s_["card"]["id"]
        for s_ in snap
        if s_.get("card")
        and db()
        .execute(
            "SELECT 1 FROM card_history WHERE card_id=? AND action='exported' AND ts>=? LIMIT 1",
            (s_["card"]["id"], a["ts"]),
        )
        .fetchone()
    ]


def _undo_refused(a, xp):
    """Refuse action a because cards xp were exported after it, and mark it so it is never offered again (v0.4.4 #10)."""
    with db() as c_:
        c_.execute("UPDATE actions SET refused=? WHERE id=?", (time.time(), a["id"]))
    return JSONResponse(
        {
            "error": f"Can't undo: card {', '.join('#' + str(i) for i in xp)} was exported after this. Edit the card instead.",
            "need": "exported",
            "cards": xp,
        },
        409,
    )


@router.post("/api/undo")
def undo(request: Request, body: dict = Body(default={})):
    user = request.state.user
    if not isinstance(body, dict):
        return JSONResponse({"error": "Send a JSON object."}, 422)
    # round 11 (skeptic R10-3): a given id must be a real action number; it never falls back to "latest"
    if "id" in body:
        aid = body["id"]
        try:
            aid = strict_id(aid, "id")  # round 13: same strict rule (2**63 used to give 500)
        except BadId:
            aid = None
        if aid is None:
            return JSONResponse({"error": "id must be the number of an action from your undo list."}, 422)
    batch_ = str(body.get("batch") or "") or None
    if (
        "id" not in body
        and batch_
        and db()
        .execute(
            "SELECT 1 FROM actions WHERE user_id=? AND undone IS NULL AND refused IS NULL AND ts>=?",
            (user["id"], _undo_since(user)),
        )
        .fetchone()
        and not _undo_pick(user, batch_)
        and not _undo_pick(user, None)
    ):
        # v0.4.5 #6: in this batch there is nothing to undo, but there is elsewhere. Never undo a cross-batch action by accident.
        return JSONResponse(
            {"error": "That action is in another batch. Open that batch to undo it.", "need": "wrong_batch"}, 409
        )
    if "id" in body:
        # v0.4.6 #2: a named action is checked for the batch and the 2-hour window too
        a = _undo_pick(user, batch_, aid)
        if a is not None and _undo_exported(a):
            with db() as c_:
                c_.execute("UPDATE actions SET refused=? WHERE id=?", (time.time(), a["id"]))
            return JSONResponse(
                {
                    "error": f"Can't undo: card {', '.join('#' + str(i) for i in _undo_exported(a))} was exported after this. Edit the card instead.",
                    "need": "exported",
                    "cards": _undo_exported(a),
                },
                409,
            )
    else:
        a = _undo_pick(user, batch_)
    if not a:
        old_ = db().execute(
            "SELECT * FROM actions WHERE user_id=? AND undone IS NULL AND refused IS NULL AND ts<? ORDER BY id DESC LIMIT 50",
            (user["id"], _undo_since(user)),
        )
        if "id" not in body and batch_ and any(_undo_batches(r) == {batch_} for r in old_.fetchall()):
            # there is one, here, but out of reach: "in another batch" sent people looking for it elsewhere
            return JSONResponse(
                {
                    "error": f"Too old to undo: Undo works for {_undo_span()}, and only since you signed in. Open the card to change it.",
                    "need": "too_old",
                },
                409,
            )
        return JSONResponse({"error": f"Nothing to undo in this batch from the last {_undo_span()}."}, 404)
    if time.time() - a["ts"] > 24 * 3600:
        return JSONResponse({"error": "That action is more than a day old and can't be undone here."}, 409)
    snap = json.loads(a["snapshot"])
    # Round 9 (skeptic R9-1): undo only what THAT action changed. Each value is put back only while it still holds
    # what the action wrote; a value someone changed afterwards is kept and reported as a conflict.
    CARD_COLS = ("status", "raw_text", "reviewer", "note", "decided")
    conflicts = {}
    restored = {}
    later = {}  # {card id: who approved it after the action}
    # v0.4.3 #1 (skeptic M1): a card exported AFTER this action is in an MC Trade file already; undoing it here would make
    # the app disagree with that file silently. Refused: change it by hand (a later edit marks it for re-export).
    xp = _undo_exported(a)
    if xp:
        return _undo_refused(a, xp)
    with WRITE_LOCK, store.tx():  # the restore and the check of the restored approvals are one step
        # v0.4.12 (review F5): again under the lock: an export that marked the cards while Undo waited counts
        xp = _undo_exported(a)
        if xp:
            return _undo_refused(a, xp)
        # nor is it certain that the action is still there: Undo pressed twice, or its card deleted on request meanwhile
        if not db().execute("SELECT 1 FROM actions WHERE id=? AND undone IS NULL", (a["id"],)).fetchone():
            return JSONResponse(
                {"error": "This was undone already, or its card has been deleted.", "need": "undone"}, 409
            )
        snap = [s_ for s_ in snap if store.get(s_["card"]["id"])]  # no new rows about a card that is gone
        if any("after" not in s_ for s_ in snap):
            return JSONResponse(
                {"error": "This can't be undone safely. Edit the card instead.", "need": "legacy_action"}, 409
            )
        with db() as c:
            for s_ in snap:
                b_c, b_m = s_["card"], s_["meta"] or {}
                a_c, a_m = s_["after"]["card"] or {}, s_["after"]["meta"] or {}
                n_c, n_m = _row_state(b_c["id"])
                n_c = n_c or {}
                n_m = n_m or {}
                cid_ = b_c["id"]
                conf_ = []
                done_ = []
                bf, af, nf = (json.loads(x.get("fields") or "{}") for x in (b_c, a_c, n_c))
                newf = dict(nf)
                for k in set(bf) | set(af):
                    if bf.get(k) == af.get(k):
                        continue
                    if nf.get(k) == af.get(k):
                        if k in bf:
                            newf[k] = bf[k]
                        else:
                            newf.pop(k, None)
                        done_.append(k)
                    else:
                        conf_.append(k)
                sets = {"fields": json.dumps(newf)}
                for k in CARD_COLS:
                    if b_c.get(k) == a_c.get(k):
                        continue
                    if n_c.get(k) == a_c.get(k):
                        sets[k] = b_c.get(k)
                        done_.append(k)
                    else:
                        conf_.append(k)
                c.execute(
                    "UPDATE cards SET " + ",".join(f"{k}=?" for k in sets) + " WHERE id=?", list(sets.values()) + [cid_]
                )
                msets = {}
                for k in META_COLS:
                    if k == "card_id" or b_m.get(k) == a_m.get(k):
                        continue
                    if n_m.get(k) == a_m.get(k):
                        msets[k] = b_m.get(k)
                    else:
                        conf_.append("meta:" + k)
                if msets:
                    if not n_m:
                        c.execute("INSERT OR IGNORE INTO card_meta(card_id) VALUES(?)", (cid_,))
                    c.execute(
                        "UPDATE card_meta SET " + ",".join(f"{k}=?" for k in msets) + " WHERE card_id=?",
                        list(msets.values()) + [cid_],
                    )
                c.execute(
                    "INSERT INTO card_history(card_id,ts,reviewer,action,detail) VALUES(?,?,?,?,?)",
                    (
                        cid_,
                        time.time(),
                        user["initials"],
                        "undo",
                        json.dumps({"undid": a["label"], "restored": done_, "kept_later_changes": conf_}),
                    ),
                )
                restored[cid_] = done_
                if (
                    set(done_) & set(LABEL)
                    and n_c.get("status") == "approved"
                    and n_c.get("decided") != a_c.get("decided")
                ):
                    later[cid_] = n_c.get("reviewer") or "someone"
                if conf_:
                    conflicts[cid_] = conf_
            c.execute("UPDATE actions SET undone=? WHERE id=?", (time.time(), a["id"]))
        moved = [
            s["card"]["id"]
            for s in snap
            if s["card"]["status"] == "approved"
            and restored.get(s["card"]["id"])  # an undone archive gave nothing back that needs a new check
            and (store.get(s["card"]["id"]) or {}).get("status") == "approved"
            and not _reason_covers(s["card"]["id"], store.get(s["card"]["id"])["fields"])
            and _recheck_approved(
                s["card"]["id"],
                store.get(s["card"]["id"])["fields"],
                user["initials"],
                "undo restored an approval that no longer passes the checks",
            )
        ]
        # approved after the action, with the values Undo has just taken away: nobody approved the card as it is now
        later = {i: by for i, by in later.items() if store.get(i)["status"] == "approved"}
        for i, by in later.items():
            store.update(i, status="pending", reviewer=user["initials"], note=store.get(i).get("note"))
            set_meta(i, override=None)
            why_ = {"why": f"Undo changed it after {by} approved it", "problems": ["check it again"]}
            log(i, user["initials"], "back_to_pending", "approved", "pending", why_)
    out = {
        "undone": a["label"],
        "cards": [s["card"]["id"] for s in snap],
        "moved_to_pending": moved + list(later),
        "restored": restored,
    }
    notes = []
    if conflicts:
        out["kept_later_changes"] = conflicts
        # only what a person knows by name, not the app's bookkeeping about the card
        said = {i: [KEPT_NAMES[k] for k in v if k in KEPT_NAMES] for i, v in conflicts.items()}
        if any(said.values()):
            notes.append(
                "Some values were changed after that action, so they were kept: "
                + "; ".join(f"#{i}: {', '.join(v)}" for i, v in said.items() if v)
                + ("." if moved or later else "")
            )
    if moved:  # the page shows the notice: without it "Undone" sounded as if the card was approved again
        notes.append(
            f"{', '.join('#' + str(i) for i in moved)} no longer {'passes' if len(moved) == 1 else 'pass'} the checks and went back to pending: open and approve again."
        )
    for i, by in later.items():
        notes.append(f"#{i} was approved by {by} after that action, so it went back to pending: please check it again.")
    if notes:
        out["notice"] = " ".join(notes)
    return out


def recover():
    """After a crash or restart: re-queue uploads that were accepted but not yet read (same job id, so an open browser
    keeps tracking them). Runs while the app already takes new uploads. AI checks: _ai_recover."""
    n = 0
    jids = sorted(
        (f[:-5] for f in os.listdir(INBOX) if f.endswith(".json")),
        key=lambda j: _mtime(_inbox(j, ".bin")) or _mtime(_inbox(j, ".pdf")),
    )
    # a file the app may have crashed on goes last: it can't hold up the others
    for jid in sorted(jids, key=lambda j: os.path.exists(_inbox(j, ".reading"))):
        try:
            n += _recover_one(jid)
        except Exception as e:  # e.g. the file is locked by a virus scanner: the next start tries again
            print("upload recovery error:", jid, type(e).__name__, e, flush=True)
    if n:
        print(f"recovered {n} unfinished upload(s)")
    return n


def _recover_one(jid):
    """One upload of an earlier run -> back in line. Returns 1, or 0 when there is nothing to do."""
    with JLOCK:
        if jid in JOBS:
            return 0  # sent since this start
    try:
        with open(_inbox(jid, ".json")) as fh:
            args = json.load(fh)
        pdf = args.get("kind") == "pdf"
        if not os.path.isfile(_inbox(jid, ".pdf" if pdf else ".bin")):
            raise FileNotFoundError(jid)
    except (FileNotFoundError, ValueError):
        _inbox_clear(jid)
        return 0
    if "uid" not in args and not pdf and os.path.exists(_inbox(jid, ".reading")):
        # stored by a version before 2026-12, whose cards don't have the number of their upload yet: its card may be there
        r = (
            db()
            .execute(
                "SELECT m.card_id FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.job_id IS NULL AND m.sha256=? "
                "AND COALESCE(m.batch,'')=? AND c.created>=? ORDER BY m.card_id DESC LIMIT 1",
                (args.get("sha"), args.get("batch") or "", _mtime(_inbox(jid, ".json")) - 5),
            )
            .fetchone()
        )
        if r:
            set_meta(r[0], job_id=jid)
    # the app died while it was reading this file (with its card already there, only the rest is left to do: _run). Usually
    # that was a power cut or somebody ending the app, not the file: it is read again. Only a file that was being read
    # MAX_CRASHES times is set aside (round 20, skeptic C1: one that really crashes the app must not do so for ever)
    if os.path.exists(_inbox(jid, ".reading")) and _job_card(jid) is None:
        args["tries"] = args.get("tries", 0) + 1
        if args["tries"] >= MAX_CRASHES and pdf:  # only the page it died on is left out
            args = {"next": 0, "children": []} | args
            args["children"].append(_page_failed(args, CALM_POISON_PAGE))
            args |= {"next": args["next"] + 1, "tries": 0}
        _save_args(jid, args)
        if args["tries"] >= MAX_CRASHES:
            j = {
                "id": jid,
                "state": "error",
                "file": args.get("fname"),
                "batch": args.get("batch") or "",
                "error": CALM_POISON,
                "finished": time.time(),
            }
            _done_record(jid, j)
            _keep_failed(jid)
            print("set aside a file that was being read every time the scanner stopped:", jid)
            return 0
    _inbox_clear(jid, (".reading",))
    return _requeue(jid, args)


def _requeue(jid, args):
    """An upload that is in the inbox goes (back) in line. Returns 1, or 0 when it is there already."""
    with JLOCK:
        if (JOBS.get(jid) or {"state": "error"})["state"] != "error":
            return 0
        if args.get("kind") == "pdf":
            JOBS[jid] = _pdf_job(jid, args)
        else:
            JOBS[jid] = {
                "id": jid,
                "state": "queued",
                "file": args["fname"],
                "batch": args["batch"] or "",
                "sha": args["sha"],
                "created": time.time(),
                "ahead": 0,
                "who": args.get("who"),  # round 20 (M1): keep the owner
                "uid": args.get("uid"),
            }
        JOBS[jid]["recovered"] = True
    _line_up(jid, args)
    return 1


def stop_reading(wait=8):
    """The app is closing: what is being read goes back in line in the inbox, and the next start reads it. Returns when
    nothing is being read any more (a card that is just being saved is finished first), at the latest after `wait` seconds.
    Before this, closing either waited for the whole line or counted the file being read as the one that broke the app."""
    reader.stop_all()
    end = time.time() + wait
    while True:
        with JLOCK:
            busy = [j for j in JOBS.values() if j.get("state") in ("reading", "splitting")]
            if not busy or time.time() > end:
                for jid in [k for k, j in JOBS.items() if j.get("state") == "queued"]:
                    JOBS.pop(jid)  # they are in the inbox: recover() finds them there
                return not busy
        time.sleep(0.05)


# ---------------------------------------------------------------- background workers (round 6)
# Importing app.ui (a script, a test, an offline check) must NOT touch data/inbox or run jobs: in round 5 an offline import
# re-queued the live inbox and lost an upload. Workers start only from the served app's startup (app/main.py lifespan),
# and only in the ONE process that holds an exclusive file lock on the data dir.
WORKERS = {"started": False, "lock_fd": None, "why": "not started (module imported, not served)"}
LOCK_PATH = os.path.join(DATA, ".workers.lock")


def _take_lock(path=None):
    """Non-blocking exclusive flock on data/.workers.lock -> open fd, or None if another process holds it."""
    path = path or LOCK_PATH
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    if not paths.try_lock(fd):
        os.close(fd)
        return None
    if os.name == "nt":
        os.lseek(fd, 1, 0)
        os.write(fd, f" {os.getpid()}\n".encode())
        return fd  # byte 0 is the locked byte on Windows
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    return fd


def start_workers():
    """Start upload recovery, the AI double-check worker and the retention loop once. Returns True if this process runs them."""
    if WORKERS["started"]:
        return True
    fd = _take_lock()
    if fd is None:
        try:
            other = open(LOCK_PATH).read().strip()
        except Exception:
            other = "?"
        WORKERS["why"] = f"another process (pid {other}) already runs the workers on this data dir"
        print(
            "\n"
            + "!" * 78
            + "\nWORKERS NOT STARTED: "
            + WORKERS["why"]
            + ".\nUploads to THIS server are read, but crash recovery,"
            " AI double-checks and retention run only in the other process until it ends.\n" + "!" * 78 + "\n",
            flush=True,
        )
        return False
    _run_workers(fd)
    return True


def workers_when_free():
    """For the served app when start_workers() said no: the other process is usually this app's last run, still closing
    (window closed and opened again at once). It is asked again until the lock is free; it used to be asked once, so the
    reopened app had no recovery, AI checks, photo deletion or nightly backup until it was next restarted."""

    def wait():
        while not reader.STOPPING.wait(3):
            fd = _take_lock()
            if fd is not None:
                print("The other process has ended: this one runs the workers now.", flush=True)
                return _run_workers(fd)

    threading.Thread(target=wait, daemon=True, name="wait-for-workers").start()


def _run_workers(fd):
    WORKERS.update(started=True, lock_fd=fd, why="running")
    threading.Thread(target=_ai_thread, daemon=True, name="ai-check").start()
    threading.Thread(target=_retention_loop, daemon=True, name="retention").start()
    threading.Thread(target=recover, daemon=True, name="recover").start()
    try:
        apply_tombstones()
    except Exception as e:
        print("re-applying removal requests failed:", e, flush=True)
    try:  # round 8: nightly backup (02:30, 7 kept); GAC_BACKUP=0 turns it off
        from . import backup as _bk

        _bk.start()
    except Exception as e:
        print("backup scheduler not started:", e)


# ---------------------------------------------------------------- audit 2026-10 P2: modules split out of this file
# They are imported last (they use this module's names as U.<name> at call time) and their names are re-exported here,
# so `from app import ui; ui.<name>` keeps working everywhere.
from . import pages as _pages  # noqa: E402,F401  (module handle, e.g. for tests that patch it)
from .pages import (  # noqa: E402,F401
    PLACEHOLDER,
    THUMBS,
    THUMB_SIZES,
    _thumb,
    app_alias,
    drop_thumbs,
    legacy_card,
    legacy_card_post,
    legacy_csv,
    legacy_home,
    legacy_queue,
    legacy_scan,
    legacy_sync,
    legacy_vcf,
    legacy_xlsx,
    privacy,
    remove_photo,
    strip_admin,
    ui,
)
from . import privacy as _privacy  # noqa: E402,F401  (module handle, e.g. for tests that patch it)
from .privacy import (  # noqa: E402,F401
    JOB_KEEP_S,
    TOMBSTONES,
    _add_tombstone,
    _hard_delete,
    _redact,
    _retention_loop,
    _tombstones,
    _unmerge,
    _vals,
    apply_tombstones,
    hard_delete,
    prune_memory,
    purge,
    purge_preview,
    run_purge,
)
from . import exporting as _exporting  # noqa: E402,F401  (module handle, e.g. for tests that patch it)
from .exporting import (  # noqa: E402,F401
    COMPANION,
    EXPORT_BUSY,
    FILTERS,
    HANDLE,
    MT,
    NUMBERISH,
    PLAINNUM,
    REVIEWER_FILTERS,
    SUSPECT_WEB,
    _EXL,
    _bname,
    _do_export_real,
    _export_claim,
    _export_release,
    _export_set,
    _filter_refused,
    _batch_refused,
    BATCH_MSG,
    _fname,
    _note,
    _slug,
    _stale_export,
    _wdom,
    _when,
    build_export,
    comp_name,
    crm_look,
    do_export,
    export_again,
    export_check,
    export_companion,
    export_history,
    export_summary,
    export_versions,
    ids3,
    plural,
    readme_totals,
    safe_cell,
    same_names,
    strict_profile_id,
    website_warnings,
)
from . import audit_log as _audit_log  # noqa: E402,F401  (module handle, e.g. for tests that patch it)
from .audit_log import (  # noqa: E402,F401
    NAMES,
    _audit_text,
    _fmtv,
    audit,
)
from . import admin_files as _admin_files  # noqa: E402,F401  (module handle, e.g. for tests that patch it)
from .admin_files import (  # noqa: E402,F401
    TPL_BAKS,
    _check_contacts,
    _check_template,
    _last_admin_change,
    _refused,
    _rotate_bak,
    _safe_fname,
    contacts_info,
    contacts_version,
    export_dryrun,
    file_version,
    mctrade_source,
    remove_contacts,
    revert_template,
    stale_admin,
    template_info,
    template_version,
    upload_contacts,
    upload_template,
)
