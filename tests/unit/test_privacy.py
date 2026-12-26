"""Delete on request and the daily clean-up (2026-12): nothing of the person is left in any table or file, a file that is in
use is removed later, and the answer says what the backups still hold. Made-up people only."""

import io, json, os, re, sqlite3, time, uuid, zipfile
import pytest
from PIL import Image
from test_app import mk


@pytest.fixture(scope="module", autouse=True)
def _nothing_left_in_line(env):
    """Photos that tests of other files sent are read first. On a busy computer they were still in line here, got the
    stand-in's answer below, and its made-up person turned up on a card that no test here had deleted."""
    end = time.time() + 120
    while time.time() < end:
        if not any(j.get("state") in ("queued", "reading", "splitting") for j in list(env["ui"].JOBS.values())):
            break
        time.sleep(0.1)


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
def test_nothing_is_left_after_merges_exports_retakes_corrections_and_undo(p):
    from app import auth

    ui, st, rev = p["ui"], p["store"], p["rev"]
    auth.set_setting("corrections_enabled", "1")
    a = person(p, "pra", "met at the owl gala", **ZEB)
    b = person(
        p, "pra", first_name="Orla", last_name="Pennant", company="Harbour Tools", emails=["orla@harbour.example.com"]
    )
    c = person(p, "pra", first_name="Ida", last_name="Moss", company="Moss Mill", emails=["ida@mossmill.example.com"])
    before = set(os.listdir(ui.UP)) - {st.get(a)["image"]}
    add_back(p, a, address="12 Quixworth Lane, Akron, OH 44308")
    add_back(p, a, address="12 Quixworth Lane, Akron, OH 44308")  # the first one was blurred
    merge(p, a, b)
    ok(rev.post("/api/undo", json={"batch": "pra"}))
    merge(p, a, b)
    merge(p, b, c)
    now = st.get(c)
    assert now["fields"]["title"] == ZEB["title"] and "Marblefinch" in now["note"] and "owl gala" in now["note"]
    assert ui.meta(c)["back_image"], "the back photo travels with the merges"
    ok(rev.post(f"/api/cards/{c}/draft", json={"vals": {"title": "Vice Quartermaster (typing)"}}))
    f = now["fields"]
    save(p, c, fields={"title": "Vice Quartermaster II"})
    save(
        p,
        c,
        fields={"title": ZEB["title"], "phones": f["phones"][:-1] + [{"type": "work", "number": "+1 330 555 8123"}]},
    )
    save(p, c, status="approved")
    export(p, "pra")
    assert found(p, *WORDS)
    r = delete(p, a)
    assert set(r["merged_into"]) == {b, c} and r["files_left"] == 0
    assert found(p, *WORDS) == []
    left = set(os.listdir(ui.UP)) - before
    assert left == set() and ui.meta(c)["back_image"] is None
    # what the other two had themselves is still there
    assert st.get(c)["fields"]["emails"] == ["ida@mossmill.example.com", "orla@harbour.example.com"]
    assert "Harbour Tools" in st.get(c)["note"] and st.get(c)["image"] in os.listdir(ui.UP)
    h = [h["detail"] for h in ui.history(c) if h["action"] == "merged_from"]
    assert h[0]["card"] == b and h[0]["added"]["emails"] == ["orla@harbour.example.com"]
    assert st.get(b)["fields"]["emails"] == ["orla@harbour.example.com"] and st.get(b)["fields"]["title"] == ""


def test_the_last_card_of_a_chain_forgets_the_email_and_phone(p):
    ui, st = p["ui"], p["store"]
    a = person(p, "prb", emails=["zebulon@marblefinch.example.com"], phones=ZEB["phones"], first_name="Zebulon")
    b = person(p, "prb", emails=["orla@harbour.example.com"], first_name="Orla")
    c = person(p, "prb", emails=["ida@mossmill.example.com"], first_name="Ida")
    merge(p, a, b)
    merge(p, b, c)
    delete(p, a)
    left = json.dumps([h | {"ts": 0} for h in ui.history(c)])  # (a time can hold the digits of the phone by chance)
    assert "marblefinch" not in left and "8123" not in left
    assert st.get(c)["fields"]["emails"] == ["ida@mossmill.example.com", "orla@harbour.example.com"]


def test_a_card_that_is_reached_twice_is_cleaned_twice(p):
    ui, st = p["ui"], p["store"]
    a = person(p, "prc", "met at the owl gala", first_name="Zebulon", emails=["zebulon@marblefinch.example.com"])
    has = lambda i: sum("zebulon@" in json.dumps(h["detail"]) for h in ui.history(i) if h["action"] == "merged_from")
    b, c, e = (person(p, "prc", first_name=n, emails=[f"{n.lower()}@prc.example.com"]) for n in ("Orla", "Ida", "Una"))
    merge(p, a, b)
    merge(p, b, c)
    save(p, b, status="pending", confirm_redecide=True)
    merge(p, b, e)
    save(p, c, fields={"emails": ["ida@prc.example.com"]})
    merge(p, e, c)
    assert has(c) == 2
    delete(p, a)
    assert found(p, "owl gala", "marblefinch") == []
    assert st.get(c)["fields"]["emails"] == ["ida@prc.example.com", "una@prc.example.com", "orla@prc.example.com"]


def test_values_the_kept_cards_had_themselves_stay(p):
    ui, st = p["ui"], p["store"]
    mail = "office@prd.example.com"
    a = person(p, "prd", first_name="Zebulon", title="Buyer", emails=[mail], phones=ZEB["phones"])
    b = person(p, "prd", first_name="Orla", emails=[mail, "orla@prd.example.com"])
    c = person(p, "prd", first_name="Ida", title="Buyer", phones=ZEB["phones"])
    merge(p, a, b)
    merge(p, b, c)
    delete(p, a)
    f = st.get(c)["fields"]
    assert f["title"] == "Buyer" and [x["number"] for x in f["phones"]] == ["330-555-8123"]
    assert f["emails"] == [mail, "orla@prd.example.com"], "both were on card B before the merge"
    d = next(h["detail"] for h in ui.history(c) if h["action"] == "merged_from")
    assert d["added"]["emails"] == f["emails"]


def test_a_title_the_merge_had_replaced_comes_back(p):
    st = p["store"]
    a = person(p, "pre", first_name="Zebulon", address="12 Quixworth Lane, Akron, OH 44308")
    b = person(p, "pre", first_name="Orla")
    c = person(p, "pre", first_name="Ida", address="Akron, OH")
    merge(p, a, b)
    merge(p, b, c)
    assert st.get(c)["fields"]["address"].startswith("12 Quixworth")
    delete(p, a)
    assert st.get(c)["fields"]["address"] == "Akron, OH" and found(p, "quixworth") == []


def test_the_check_mark_of_a_merged_value_goes_with_it(p):
    st = p["store"]
    low = {"needs_review": ["title"], "confidence": {"title": 0.4}}
    a = person(p, "pre", first_name="Zebulon", title="Zinnobermeister", **low)
    p["ui"].set_meta(a, field_sources=json.dumps({"title": "ai"}))
    b = person(p, "pre", first_name="Ida", title="")
    merge(p, a, b)
    f = st.get(b)["fields"]
    assert f["title"] and "title" in f["needs_review"] and p["ui"].sources(b) == {"title": "ai"}
    delete(p, a)
    f = st.get(b)["fields"]
    assert not f["title"] and "title" not in f["needs_review"] and "title" not in f["confidence"]
    assert p["ui"].sources(b) == {}


def test_a_merge_undone_before_the_next_one_carries_nothing_on(p):
    ui, st, rev = p["ui"], p["store"], p["rev"]
    a = person(p, "prf", first_name="Zebulon", phones=ZEB["phones"])
    b = person(p, "prf", first_name="Orla")
    c = person(p, "prf", first_name="Ida")
    merge(p, a, b)
    ok(rev.post("/api/undo", json={"batch": "prf"}))
    save(p, b, fields={"phones": ZEB["phones"]})  # typed in from B's own paper card
    merge(p, b, c)
    r = delete(p, a)
    assert r["merged_into"] == [] and [x["number"] for x in st.get(c)["fields"]["phones"]] == ["330-555-8123"]


def test_confirmations_reasons_and_unsaved_typing_that_quote_a_merged_value_go_too(p):
    ui, st = p["ui"], p["store"]
    title = "Zinnobermeister Prägewerk"  # the accent: JSON stores it as a code
    a = person(p, "prx", first_name="Zebulon", title=title)
    b = person(p, "prx", first_name="Orla")
    merge(p, a, b)
    f = st.get(b)["fields"]
    assert f["title"] == title
    marks = ("confirmed_ok", "confirmed_meta", "confirmed_by")
    st.update(b, fields=f | {k: {"title": title, "company": "Mill"} for k in marks})
    ui.set_meta(b, **{k: json.dumps({"reason": f"{title} is right"}) for k in ("override", "needs_admin")})
    ok(p["rev"].post(f"/api/cards/{b}/draft", json={"vals": {"title": title + " II"}}))
    places = {t for t, *_ in found(p, "zinnobermeister")}
    assert {"cards", "card_meta", "drafts"} <= places
    delete(p, a)
    assert found(p, "zinnobermeister") == []
    assert all(st.get(b)["fields"][k] == {"company": "Mill"} for k in marks) and "is right" in ui.meta(b)["override"]


def test_the_merged_part_of_a_note_goes_whole_when_it_was_edited(p):
    """Nobody can tell which of the words are about the person who asked. A line below an untouched part stays."""
    st = p["store"]
    for edit, left in ((("gala", "gala 2026"), "vip"), (("", ""), "vip\nCall on Monday")):
        a = person(p, "pry", "met at the gala", first_name="Zebulon")
        b = person(p, "pry", "vip", first_name="Orla")
        merge(p, a, b)
        save(p, b, note=st.get(b)["note"].replace(*edit) + "\nCall on Monday")
        r = delete(p, a)
        assert st.get(b)["note"] == left and r["merged_into"] == [b]


def test_the_keys_a_card_was_exported_under_go_too(p):
    """The name and the email were corrected after the export. The other person in the same file stays."""
    ui = p["ui"]
    co = {"company": "Quillfern Works"}
    a = person(p, "prg", first_name="Zebadiah", last_name="Quilfurn", emails=["zebadja@quillfern.example.com"], **co)
    b = person(p, "prg", first_name="Olga", last_name="Pine", emails=["olga@quillfern.example.com"], **co)
    ui.set_meta(b, sha256="another photo")
    for i in (a, b):
        save(p, i, status="approved")
    eid = export(p, "prg")
    people = lambda: ui.db().execute("SELECT people FROM exports WHERE id=?", (eid,)).fetchone()[0]
    assert "zebadja" in people() and "quilfurn" in people()
    save(p, a, fields={"last_name": "Quillfern", "emails": ["zebadiah@quillfern.example.com"]})
    delete(p, a)
    assert json.loads(people()) == ["e:olga@quillfern.example.com", "n:olgapine|quillfernworks"]


# ---------------------------------------------------------------- photos of the back
def test_a_back_photo_carried_over_by_a_merge_goes_with_the_person(p):
    ui = p["ui"]
    a, b, c = (person(p, "prh", first_name=n, emails=[f"{n.lower()}@prh.example.com"]) for n in ("Zeb", "Orla", "Ida"))
    back = add_back(p, a)
    merge(p, a, b)
    merge(p, b, c)
    assert ui.meta(c)["back_image"] == back
    delete(p, a)
    assert ui.meta(c)["back_image"] is None and back not in os.listdir(ui.UP)
    # a back photo of the kept card's own stays
    a = person(p, "prh", first_name="Zed", emails=["zed@prh.example.com"])
    first = add_back(p, a)
    merge(p, a, c)
    own = add_back(p, c)
    delete(p, a)
    assert ui.meta(c)["back_image"] == own and own in os.listdir(ui.UP) and first not in os.listdir(ui.UP)


def test_back_photos_carried_over_by_older_versions(p):
    """Their history rows have no file name."""
    ui = p["ui"]
    d, e = (person(p, "prv", first_name=n, emails=[f"{n.lower()}@prv.example.com"]) for n in ("Dora", "Elsa"))
    other = add_back(p, d)
    a, b, c = (person(p, "pri", first_name=n, emails=[f"{n.lower()}@pri.example.com"]) for n in ("Zeb", "Orla", "Ida"))
    back = add_back(p, a)
    merge(p, a, b)
    merge(p, d, e)
    merge(p, b, c)
    with ui.db() as x:
        x.execute("UPDATE card_history SET detail=json_remove(detail, '$.file') WHERE action='back_added'")
        x.execute("UPDATE card_history SET detail=json_remove(detail, '$.replaced') WHERE action='back_added'")
    r = delete(p, a)
    assert ui.meta(c)["back_image"] is None and back not in os.listdir(ui.UP)
    assert set(r["merged_into"]) >= {c} and "back photo" in " ".join(h["text"] for h in ui.history(c))
    assert ui.meta(e)["back_image"] == other and other in os.listdir(ui.UP), "somebody else's"


@pytest.mark.parametrize("how", ["taken twice", "undone"])
def test_an_earlier_back_photo_goes_with_the_card(p, how):
    ui = p["ui"]
    a = person(p, "prj", first_name="Zebulon")
    backs = {add_back(p, a)}
    if how == "undone":
        ok(p["rev"].post("/api/undo", json={"batch": "prj"}))
        assert ui.meta(a)["back_image"] is None
    else:
        backs.add(add_back(p, a))
    assert backs <= set(os.listdir(ui.UP))
    delete(p, a)
    assert not backs & set(os.listdir(ui.UP))


@pytest.mark.parametrize("since", ["", "own back photo", "merged into another card"])
def test_a_back_photo_that_undo_gave_back_stays_with_its_card(p, since):
    """Merged into the wrong card and undone: that card's history still names the photo, but it is somebody else's."""
    ui = p["ui"]
    a = person(p, "prw", first_name="Zebulon", emails=["zebulon@prw.example.com"])
    e = person(p, "prw", first_name="Elsa", emails=["elsa@prw.example.com"])
    back = add_back(p, e)
    merge(p, e, a)
    assert ui.meta(a)["back_image"] == back
    ok(p["rev"].post("/api/undo", json={"batch": "prw"}))
    assert ui.meta(e)["back_image"] == back and ui.meta(a)["back_image"] is None
    own, holder = None, e
    if since == "own back photo":
        own = add_back(p, a)
    elif since:
        holder = person(p, "prw", first_name="Orla", emails=["orla@prw.example.com"])
        merge(p, e, holder)
    delete(p, a)
    assert ui.meta(holder)["back_image"] == back and back in os.listdir(ui.UP)
    assert own not in os.listdir(ui.UP)
    delete(p, e)
    assert back not in os.listdir(ui.UP), "it goes with its own person"


def test_a_back_photo_that_is_read_while_the_card_is_deleted(p, monkeypatch):
    ui = p["ui"]
    a = person(p, "prk", first_name="Zebulon")
    before = set(os.listdir(ui.UP)) - {p["store"].get(a)["image"]}

    def slow(*_, **k):
        delete(p, a)
        return {"engine": "t", "text": "x", "fields": {}}

    monkeypatch.setattr(ui, "scan_limited", slow)
    r = p["rev"].post(f"/api/cards/{a}/back", files={"image": ("back.jpg", jpeg())})
    assert r.status_code == 404 and "deleted" in r.json()["error"], r.text
    assert set(os.listdir(ui.UP)) == before
    assert [h["action"] for h in ui.history(a)][-1] == "deleted_on_request"


def test_the_back_of_another_persons_card_leaves_no_names_in_the_history(p):
    """The names used to stay in the history of both cards, also after either person was deleted."""
    ui = p["ui"]
    a = person(p, "prl", first_name="Zebulon", last_name="Quixworth")
    p["back"] = {"text": "Orla Pennant", "fields": {"first_name": "Orla", "last_name": "Pennant"}}
    path = os.path.join(ui.DATA, "prl_back.jpg")
    with open(path, "wb") as fh:
        fh.write(jpeg())
    ui._run_back(a, path, "RR")
    os.remove(path)
    row = ui.history(a)[-1]
    assert row["action"] == "back_skipped" and "different person" in row["detail"]["why"]
    assert not re.search("Pennant|Quixworth", json.dumps(row))
    # what older versions wrote goes with the card
    ui.log(
        a,
        "RR",
        "back_skipped",
        detail={"why": "This back photo looks like Orla Pennant's card, not Zebulon Quixworth."},
    )
    delete(p, a)
    assert found(p, "pennant's card") == []


def test_names_in_old_back_skipped_rows_are_cleaned_once(tmp_path, monkeypatch):
    from app import store

    c = sqlite3.connect(tmp_path / "t.db")
    c.execute("CREATE TABLE card_history(id INTEGER PRIMARY KEY, card_id INTEGER, action TEXT, detail TEXT)")
    for why in (
        "This back photo looks like a different person's card (Orla Pennant), not Zeb.",
        "The photo is too dark.",
    ):
        c.execute("INSERT INTO card_history(action, detail) VALUES('back_skipped', ?)", (json.dumps({"why": why}),))
    store._step_2(c)
    rows = [json.loads(r[0])["why"] for r in c.execute("SELECT detail FROM card_history ORDER BY id")]
    c.close()
    assert "different person" in rows[0] and "Orla" not in rows[0] and rows[1] == "The photo is too dark."


# ---------------------------------------------------------------- files that are in use, damaged lists
def test_a_locked_photo_does_not_stop_the_delete_and_goes_later(p, monkeypatch):
    from app import auth

    ui, st = p["ui"], p["store"]
    who = ("Tobias", "Fennimore", "Ptarmigan Press")
    a = person(
        p, "prm", emails=["tobias@ptarmigan.example.com"], **dict(zip(("first_name", "last_name", "company"), who))
    )
    img = st.get(a)["image"]
    ok_ = p["adm"].get(f"/img/{img}?w=160")
    assert ok_.status_code == 200
    save(p, a, status="approved")
    eid = export(p, "prm")
    stored = ui.db().execute("SELECT stored FROM exports WHERE id=?", (eid,)).fetchone()[0]
    held = locked(monkeypatch, img)
    r = delete(p, a)
    assert r["deleted"] == a and r["files_left"] == 1
    assert img in os.listdir(ui.UP) and not [f for f in os.listdir(ui.EXP) if f.startswith(stored)]
    assert not [f for f in os.listdir(ui.THUMBS) if f.startswith(img)]
    assert found(p, "tobias", "fennimore", "ptarmigan") == []
    ev = [r[0] for r in auth.db().execute("SELECT event FROM auth_log WHERE event LIKE ?", (f"%card #{a}%",))]
    assert any("could not be removed yet" in e for e in ev), ev
    ui.purge()
    assert img in os.listdir(ui.UP)
    held.clear()
    auth.set_setting("retention_enabled", "0")  # the switch is about old photos, not about requests
    ui.purge()
    assert img not in os.listdir(ui.UP)
    assert ui.db().execute("SELECT COUNT(*) FROM files_to_delete").fetchone()[0] == 0


def test_a_crash_right_after_the_delete_leaves_nothing_behind(p, monkeypatch):
    from app import privacy

    ui, st = p["ui"], p["store"]
    a = person(p, "prn", first_name="Zebulon")
    img = st.get(a)["image"]

    def crash(*a):
        raise KeyboardInterrupt

    with monkeypatch.context() as m, pytest.raises(BaseException):
        m.setattr(privacy, "_remove_listed", crash)
        delete(p, a)
    assert st.get(a) is None and img in os.listdir(ui.UP)
    ui.purge()  # the first thing the clean-up does after the start
    assert img not in os.listdir(ui.UP)


@pytest.mark.parametrize("body", ['{"card1_x.jpg": {"last_name": "Quixw', "[1, 2]"])
def test_a_damaged_list_of_test_examples_does_not_block_the_delete(p, body):
    ui = p["ui"]
    a = person(p, "pro", first_name="Zebulon")
    gt = os.path.join(ui.CORR, "gt.json")
    with open(gt, "w") as fh:
        fh.write(body)
    with open(os.path.join(ui.CORR, f"card{a}_x.jpg"), "wb") as fh:
        fh.write(b"x")
    assert delete(p, a)["files_left"] == 0
    with open(gt) as fh:
        assert json.load(fh) == {}
    assert not [f for f in os.listdir(ui.CORR) if f.startswith(f"card{a}_")]


def test_a_list_of_test_examples_that_is_in_use_is_cleaned_later(p, monkeypatch):
    ui = p["ui"]
    a, b = person(p, "prp", first_name="Zebulon"), person(p, "prp", first_name="Orla")
    gt = os.path.join(ui.CORR, "gt.json")
    with open(gt, "w") as fh:
        json.dump({f"card{i}_x.jpg": {"first_name": n} for i, n in ((a, "Zebulon"), (b, "Orla"))}, fh)
    with open(os.path.join(ui.CORR, f"card{b}_x.jpg"), "wb") as fh:
        fh.write(b"x")
    real = os.replace

    def replace(src, dst):
        if dst == gt:
            raise PermissionError(13, "in use")
        return real(src, dst)

    with monkeypatch.context() as m:
        m.setattr(os, "replace", replace)
        assert delete(p, a)["files_left"] == 1
    ui.purge()
    with open(gt) as fh:
        assert list(json.load(fh)) == [f"card{b}_x.jpg"]


# ---------------------------------------------------------------- the daily clean-up
def _old(ui, cid, days=400):
    with ui.db() as c:
        c.execute("UPDATE cards SET created=?, status='approved' WHERE id=?", (time.time() - days * 86400, cid))


def test_one_locked_photo_does_not_stop_the_clean_up(p, monkeypatch):
    ui, st = p["ui"], p["store"]
    ids = [person(p, "prq", first_name=n) for n in ("One", "Two", "Three")]
    for i in ids:
        _old(ui, i)
    imgs = [st.get(i)["image"] for i in ids]
    old = [f"{uuid.uuid4().hex}.jpg" for _ in range(2)]  # photos without a card
    for n in old:
        with open(os.path.join(ui.UP, n), "wb") as fh:
            fh.write(b"x")
        os.utime(os.path.join(ui.UP, n), (1, 1))
    held = locked(monkeypatch, imgs[0], old[0])
    r = ui.purge()
    assert r["images"] >= 2 and r["failed"] == 2
    assert [st.get(i)["image"] for i in ids] == [imgs[0], "", ""]
    assert old[1] not in os.listdir(ui.UP)
    held.clear()
    r = ui.purge()
    assert r["images"] == 1 and "failed" not in r and st.get(ids[0])["image"] == ""
    assert not {*imgs, *old} & set(os.listdir(ui.UP))


def test_copies_nobody_can_reach_go_also_with_photo_clean_up_off(p):
    from app import auth

    ui = p["ui"]
    a = person(p, "prr", first_name="Orla")
    gone = person(p, "prr", first_name="Zebulon")
    now = time.time()
    with ui.db() as c:
        act = c.execute("INSERT INTO actions(ts, snapshot) VALUES(?, '[1]')", (now - 3 * 86400,)).lastrowid
        for u, cid, ts in ((901, a, now - 31 * 86400), (902, a, now - 86400), (903, gone, now)):
            c.execute("INSERT INTO drafts(user_id, card_id, vals, ts) VALUES(?,?,'{}',?)", (u, cid, ts))
        c.execute("DELETE FROM cards WHERE id=?", (gone,))
        c.execute("INSERT INTO exports(ts, kind, stored) VALUES(?, 'csv', 'prr_named.csv')", (1,))
    for n, t in (("prr_named.csv", 1), ("prr_named.csv.extra.csv", 1), ("prr_left.xlsx", 1), ("prr_left.xlsx.extra.csv", 1),
                 ("prr_being_made.xlsx", now)):  # fmt: skip
        with open(os.path.join(ui.EXP, n), "w") as fh:
            fh.write("x")
        os.utime(os.path.join(ui.EXP, n), (t, t))
    auth.set_setting("retention_enabled", "0")
    ui.purge()
    assert ui.db().execute("SELECT snapshot FROM actions WHERE id=?", (act,)).fetchone()[0] == "[]"
    assert [r[0] for r in ui.db().execute("SELECT user_id FROM drafts WHERE user_id > 900")] == [902]
    assert sorted(f for f in os.listdir(ui.EXP) if f.startswith("prr_")) == [
        "prr_being_made.xlsx", "prr_named.csv", "prr_named.csv.extra.csv",
    ]  # fmt: skip


def test_details_of_a_test_example_go_with_its_photo(p):
    ui = p["ui"]
    for n, t in (("card900001_a.jpg", 1), ("card900002_b.jpg", time.time())):
        with open(os.path.join(ui.CORR, n), "wb") as fh:
            fh.write(b"x")
        os.utime(os.path.join(ui.CORR, n), (t, t))
    gt = os.path.join(ui.CORR, "gt.json")
    with open(gt, "w") as fh:
        json.dump({"card900001_a.jpg": {}, "card900002_b.jpg": {}}, fh)
    ui.purge()
    with open(gt) as fh:
        assert list(json.load(fh)) == ["card900002_b.jpg"]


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
@pytest.fixture
def backups(p, tmp_path, monkeypatch):
    """Backups made 40, 10 and 2 days ago."""
    from app import backup

    monkeypatch.setenv("GAC_BACKUP_DIR", str(tmp_path / "b"))
    os.makedirs(tmp_path / "b")
    t0 = time.time()
    for days in (40, 10, 2):
        n = time.strftime("%Y%m%d-%H%M%S", time.localtime(t0 - days * 86400))
        (tmp_path / "b" / f"gac-backup-{n}.tgz").write_bytes(b"x")
    until = time.strftime("%Y-%m-%d", time.localtime(t0 - 2 * 86400 + backup.KEEP_S))
    return until, tmp_path / "b"


def test_the_answer_says_how_many_backups_still_hold_the_person_and_until_when(p, backups):
    from app import auth

    until, _ = backups
    a, b, c = (person(p, "prw", first_name=n) for n in ("Zeb", "Orla", "Ida"))
    _old(p["ui"], a, 20)
    _old(p["ui"], b, 5)
    r = delete(p, a)["backups"]
    text = f"2 backups from before still hold these details, the last one until the first new backup after {until}."
    assert r == {"count": 2, "text": text}
    ev = auth.db().execute("SELECT event FROM auth_log ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert ev.startswith(f"deleted card #{a} on request") and text in ev
    assert delete(p, b)["backups"]["text"].startswith(
        "1 backup from before still holds these details, the last one until"
    )
    assert delete(p, c)["backups"] == {"count": 0, "text": ""}  # scanned after the last backup


def test_no_date_is_promised_when_backups_are_off_or_out_of_reach(p, backups, monkeypatch):
    from app import backup

    _, folder = backups
    a, b = (person(p, "prx", first_name=n) for n in ("Zeb", "Orla"))
    _old(p["ui"], a, 20)
    _old(p["ui"], b, 20)
    with monkeypatch.context() as m:
        m.setenv("GAC_BACKUP", "0")
        text = delete(p, a)["backups"]["text"]
    assert "does not delete them by itself" in text and str(folder) in text and "until" not in text
    monkeypatch.setenv("GAC_BACKUP_DIR", str(folder / "unplugged"))
    monkeypatch.setattr(backup, "_saved", lambda: {"last_ok": time.time()})
    assert "can't be opened now" in delete(p, b)["backups"]["text"]


def test_the_page_lists_the_copies_merged_into_a_card(p):
    a, b, c, d = (
        person(p, "pru", first_name=n, emails=[f"{n.lower()}@pru.example.com"]) for n in ("Zeb", "Orla", "Ida", "Una")
    )
    merge(p, a, b)
    merge(p, b, c)
    merge(p, d, c)
    assert ok(p["adm"].get(f"/api/cards/{c}"))["merged_copies"] == [a, b, d]
    assert ok(p["adm"].get(f"/api/cards/{a}"))["merged_copies"] == []
    assert "merged_copies" not in ok(p["rev"].get(f"/api/cards/{c}"))  # only an admin deletes
