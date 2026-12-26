"""Delete on request and the daily clean-up (2026-12): nothing of the person is left in any table or file, a file that is in
use is removed later, and the answer says what the backups still hold. Made-up people only."""

import io, json, os, re, sqlite3, time, uuid, zipfile
import pytest
from PIL import Image
from test_app import mk


@pytest.fixture
def p(env, monkeypatch):
    """env, with a stand-in for reading a photo (p["back"] = what is on the back of the card)."""
    from app import auth

    ui, d = env["ui"], dict(env, back={"text": "", "fields": {}})
    monkeypatch.setattr(ui, "scan_limited", lambda *a, **k: {"engine": "t"} | d["back"])
    monkeypatch.setattr(ui, "CORR", os.path.join(ui.DATA, "corrections"))
    os.makedirs(ui.CORR, exist_ok=True)
    yield d
    for k in ("retention_enabled", "corrections_enabled"):
        auth.set_setting(k, auth.DEFAULTS[k])
    gt = os.path.join(ui.CORR, "gt.json")
    if os.path.exists(gt):
        os.remove(gt)


def jpeg():
    b = io.BytesIO()
    Image.effect_noise((600, 340), 60).convert("RGB").save(b, "JPEG")
    return b.getvalue()


def photo(ui, suffix=""):
    name = uuid.uuid4().hex + suffix + ".jpg"
    with open(os.path.join(ui.UP, name), "wb") as fh:
        fh.write(jpeg())
    return name


def person(d, tag, note="", **f):
    """A card with a photo; the cards of one tag are scans of one photo in one batch, so they can be merged."""
    ui, st = d["ui"], d["store"]
    base = {k: "" for k in ("title", "website", "address")} | {"phones": [], "emails": []}
    cid = mk(ui, st, **(base | f))
    with ui.db() as c:
        c.execute(
            "UPDATE cards SET image=?, note=?, raw_text=? WHERE id=?", (photo(ui), note, " ".join(map(str, f.values())), cid)
        )  # fmt: skip
    ui.set_meta(cid, batch=tag, batch_label=tag, sha256=tag + "-photo")
    return cid


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def save(d, cid, **body):
    return ok(d["rev"].post(f"/api/cards/{cid}", json=body))


def merge(d, cid, into):
    return save(d, cid, merge_into=into)


def add_back(d, cid, **fields):
    d["back"] = {"text": " ".join(str(v) for v in fields.values()), "fields": fields}
    ok(d["rev"].post(f"/api/cards/{cid}/back", files={"image": ("back.jpg", jpeg())}))
    return d["ui"].meta(cid)["back_image"]


def delete(d, cid):
    return ok(d["adm"].post(f"/api/admin/cards/{cid}/delete", json={"confirm": cid}))


def export(d, tag):
    r = d["rev"].get(f"/api/export/xlsx?status=approved_new&batch={tag}")
    assert r.status_code == 200 and "X-Export-Id" in r.headers, r.text[:300]
    return int(r.headers["X-Export-Id"])


def found(d, *words):
    """Every place that still has one of the words: all tables, all files of the scanner (spreadsheets unpacked)."""
    ui, st, out = d["ui"], d["store"], []
    hit = lambda text: [w for w in words if w.lower() in text.lower()]
    c = sqlite3.connect(st.DB)
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        out += [(t, w, str(r)[:300]) for r in c.execute(f"SELECT * FROM {t}") for w in hit(str(r))]
    c.close()
    files = [os.path.join(dp, f) for dp, _, fs in os.walk(ui.DATA) for f in fs]
    for path in files + [st.DB, st.DB + "-wal"]:
        if not os.path.isfile(path):
            continue
        with open(path, "rb") as fh:
            body = fh.read()
        parts = [body]
        if body[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                parts = [z.read(n) for n in z.namelist()]
        out += [(os.path.basename(path), w) for b in parts for w in hit(b.decode("latin-1"))]
    return out


def locked(monkeypatch, *names):
    """These files are open in another program: Windows refuses to delete them. -> the set, to 'close' them again"""
    held, real = set(names), os.remove

    def remove(path, *a, **k):
        if os.path.basename(str(path)) in held and os.path.exists(path):
            raise PermissionError(13, "in use", str(path))
        return real(path, *a, **k)

    monkeypatch.setattr(os, "remove", remove)
    return held


ZEB = dict(
    first_name="Zebulon",
    last_name="Quixworth",
    company="Marblefinch Works",
    title="Vice Quartermaster",
    department="Gravel Desk",
    emails=["zebulon@marblefinch.example.com"],
    phones=[{"type": "work", "number": "330-555-8123"}],
)
WORDS = ("quixworth", "zebulon", "marblefinch", "quartermaster", "gravel desk", "555-8123", "3305558123", "owl gala")


# ---------------------------------------------------------------- the search over every table and file


# ---------------------------------------------------------------- photos of the back


# ---------------------------------------------------------------- files that are in use, damaged lists


# ---------------------------------------------------------------- the daily clean-up
def _old(ui, cid, days=400):
    with ui.db() as c:
        c.execute("UPDATE cards SET created=?, status='approved' WHERE id=?", (time.time() - days * 86400, cid))


# ---------------------------------------------------------------- Undo and a card that is gone
def test_undo_leaves_a_deleted_card_alone(p, monkeypatch):
    ui, st, rev = p["ui"], p["store"], p["rev"]
    a, b = (person(p, "prs", first_name=n, emails=[f"{n.lower()}@prs.example.com"]) for n in ("Zeb", "Orla"))
    r = ok(rev.post("/api/cards-bulk", json={"ids": [a, b], "status": "rejected"}))
    assert r["updated"] == [a, b]
    real, calls = ui._undo_exported, []

    def meanwhile(act):
        calls.append(act["id"])
        if calls.count(act["id"]) == 2:  # the action is picked
            with ui.db() as c:
                c.execute("DELETE FROM cards WHERE id=?", (a,))
                c.execute("DELETE FROM card_meta WHERE card_id=?", (a,))
        return real(act)

    monkeypatch.setattr(ui, "_undo_exported", meanwhile)
    ok(rev.post("/api/undo", json={"batch": "prs"}))
    assert st.get(b)["status"] == "pending"
    assert not ui.db().execute("SELECT 1 FROM card_meta WHERE card_id=?", (a,)).fetchone()
    assert "undo" not in [h["action"] for h in ui.history(a)]


@pytest.mark.parametrize("what", ["deleted", "undone"])
def test_undo_that_comes_second(p, monkeypatch, what):
    """Undo picked the action, then waited for the delete (or for the same Undo pressed twice)."""
    ui, st, rev = p["ui"], p["store"], p["rev"]
    a = person(p, "prt", first_name="Zebulon")
    save(p, a, fields={"title": "Quartermaster"})
    real, first = ui._undo_exported, []

    def meanwhile(act):
        if not first:
            first.append(1)
            if what == "deleted":
                delete(p, a)
            else:
                ok(rev.post("/api/undo", json={"batch": "prt"}))
        return real(act)

    monkeypatch.setattr(ui, "_undo_exported", meanwhile)
    act = ui.db().execute("SELECT MAX(id) FROM actions").fetchone()[0]
    monkeypatch.setattr(
        ui, "_undo_pick", lambda *a, **k: ui.db().execute("SELECT * FROM actions WHERE id=?", (act,)).fetchone()
    )
    r = rev.post("/api/undo", json={"batch": "prt"})
    assert r.status_code == 409 and r.json()["need"] == "undone", r.text
    n = [h["action"] for h in ui.history(a)].count("undo")
    assert n == (0 if what == "deleted" else 1)
    assert not ui.db().execute("SELECT 1 FROM card_meta m WHERE card_id=? AND NOT EXISTS (SELECT 1 FROM cards WHERE id=?)", (a, a)).fetchone()  # fmt: skip


# ---------------------------------------------------------------- copies merged into the card
