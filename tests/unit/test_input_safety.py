"""2026-12: odd input and the trust boundaries. Characters that can't be stored or exported, text patterns that must stay fast,
limits on lists and notes, what the desktop page can reach, who counts as "this computer", the audit download, file rights."""

import csv, io, json, os, re, shutil, sqlite3, stat, subprocess, sys, tempfile, threading, time, types
import urllib.error, urllib.request
import pytest
from conftest import Client
from fastapi.testclient import TestClient
from test_app import mk
from test_frontend_desktop import _launcher
from test_r6_features import IMG, _pair, _up, phone  # noqa: F401 (phone is a fixture)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
HALF = "\ud83d"  # half of an emoji
posix_only = pytest.mark.skipif(os.name != "posix", reason="Windows has no such file rights")


def _raw_card(env, batch, **fields):
    """A card exactly as an older version stored it: straight into the table, nothing cleaned."""
    cid = mk(env["ui"], env["store"], first_name="Nora", last_name="Field")
    f = env["store"].get(cid)["fields"] | fields
    with env["store"].db() as c:
        c.execute("UPDATE cards SET fields=? WHERE id=?", (json.dumps(f), cid))
    env["ui"].set_meta(cid, batch=batch, batch_label=batch)
    return cid


def _rows(r):
    return list(csv.reader(io.StringIO(r.text)))


# ---------------------------------------------------------------- characters
def test_clean_removes_what_excel_json_and_xml_refuse_and_nothing_else():
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from app import textclean as t

    everything = "".join(map(chr, range(0x300))) + "\ufffe\uffff" + HALF
    out = t.clean(everything)
    assert not ILLEGAL_CHARACTERS_RE.search(out) and not re.search("[\x7f\ufffe\uffff]", out)
    out.encode()  # no lone surrogate left
    assert all(c in out for c in "\t\n\r Aé\x85\xa0")
    assert t.clean("a\ud83d\ude00b") == "a\U0001f600b" and t.clean(HALF) == "\ufffd"
    assert t.clean("Oak\x0bHill") == "Oak Hill" and t.clean("Ac\x00me") == "Acme"
    odd = {"a\x01": ["x\x02", {"n": "\x7f"}], "ok": [1, None, True, 2.5]}
    assert t.clean(odd) == {"a": ["x", {"n": ""}], "ok": [1, None, True, 2.5]}


def test_the_quick_test_on_stored_json_misses_nothing():
    from app import textclean as t

    for c in map(chr, [*range(0x300), 0xD800, 0xDBFF, 0xDC00, 0xDFFF, 0xFFFD, 0xFFFE, 0xFFFF]):
        if t.clean(c) != c:
            assert t.needs_clean(json.dumps({"x": c})), hex(ord(c))
    assert not t.needs_clean(json.dumps({"x": 'Zoë "Zo" O\'Neil\n12 Oak St\tAkron'}))


@pytest.mark.parametrize("bad", [HALF, "\x01", "\x0b", "\uffff"])
def test_a_stored_card_with_a_bad_character_hides_nothing_and_exports(env, bad):
    """One such card kept the whole queue empty, and the MC Trade file of its batch could not be made or opened."""
    from openpyxl import load_workbook

    b = f"odd-{ord(bad):x}"
    cid = _raw_card(env, b, company=f"Lake{bad}view Print", title=f"Owner{bad}", emails=["nora@lakeview.example"])
    other = mk(env["ui"], env["store"], first_name="Paul", last_name="Green", company="Green Tools")
    env["ui"].set_meta(other, batch=b, batch_label=b)
    q = env["adm"].get("/api/cards")
    assert q.status_code == 200 and {cid, other} <= {c["id"] for c in q.json()}
    assert bad not in env["adm"].get(f"/api/cards/{cid}").json()["card"]["fields"]["company"]
    with env["store"].db() as c:
        c.execute("UPDATE cards SET status='approved', reviewer='AA', decided=1 WHERE id IN (?,?)", (cid, other))
    for kind in ("csv", "vcf"):
        r = env["adm"].get(f"/api/export/{kind}", params={"status": "all", "batch": b})
        assert r.status_code == 200 and "Print" in r.text and bad not in r.text, kind
    data = env["ui"].build_export("xlsx", *env["ui"]._export_set("all", b)[:2], "all", "AA")[0]
    cells = [str(v) for row in load_workbook(io.BytesIO(data)).active.iter_rows(values_only=True) for v in row if v]
    assert any("Print" in v for v in cells) and not any(bad in v for v in cells)


def test_the_export_cleans_by_itself_too():
    from app import mctrade_export as mx

    assert mx.clean("Oak\x0bHill \x01Inc") == "Oak Hill Inc"
    r = mx.row(
        {"company": "A\x02cme", "emails": ["ann\x03@acme.example"], "phones": [{"number": "330-555-0101\x04"}]},
        "",
        "gac",
    )
    assert (
        r["OrgName"] == "Acme" and r["IndEmail"] == "ann@acme.example" and not re.search("[\x00-\x08]", str(r.values()))
    )


def test_a_save_cleans_the_values_the_note_and_the_history(env):
    cid = mk(env["ui"], env["store"])
    body = {"fields": {"company": f"Acme\x0bTools {HALF}", "emails": ["ann@acme.example\x01"]}, "note": "call\x02 back"}
    body["version"] = env["rev"].get(f"/api/cards/{cid}").json()["version"]
    r = env["rev"].post(  # json.dumps escapes the half emoji, as a browser does
        f"/api/cards/{cid}", content=json.dumps(body), headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 200, r.text
    c = env["store"].get(cid)
    assert c["fields"]["company"] == "Acme Tools \ufffd" and c["fields"]["emails"] == ["ann@acme.example"]
    assert c["note"] == "call back"
    stored = env["store"].db().execute("SELECT fields FROM cards WHERE id=?", (cid,)).fetchone()[0]
    ed = next(h for h in env["ui"].history(cid) if h["action"] == "edited")
    assert json.loads(stored)["company"] == json.loads(json.dumps(ed["detail"]))["company"]["to"] == "Acme Tools \ufffd"


def test_old_history_with_half_an_emoji_can_be_read(env):
    cid = mk(env["ui"], env["store"])
    env["ui"].log(cid, "RR", "edited", detail={"company": {"from": "", "to": "Old " + HALF}})
    assert env["adm"].get(f"/api/cards/{cid}").status_code == 200
    assert env["adm"].get("/api/admin/audit").status_code == 200
    r = env["adm"].get("/api/admin/audit?fmt=csv")
    assert r.status_code == 200 and "Old \ufffd" in r.text


def test_delete_on_request_finds_a_merged_value_that_was_cleaned_since(env):
    """The history of an old merge has the value as it was typed; the card itself no longer has the bad character."""
    ui, store = env["ui"], env["store"]
    gone, kept = mk(ui, store, first_name="Gale"), mk(ui, store, first_name="Kim", website="oak\x01hill.example")
    ui.log(kept, "RR", "merged_from", detail={"card": gone, "added": {"website": "oak\x01hill.example"}})
    store.update(kept, fields=store.get(kept)["fields"])
    ui.log(kept, "RR", "edited", detail={"website": {"from": "oakhill.example", "to": "x.example"}})
    r = env["adm"].post(f"/api/admin/cards/{gone}/delete", json={"confirm": gone})
    assert r.status_code == 200, r.text
    assert store.get(kept)["fields"]["website"] == ""
    left = store.db().execute("SELECT detail FROM card_history WHERE card_id=?", (kept,)).fetchall()
    assert not any("oakhill.example" in (x[0] or "") for x in left)


def test_broken_text_and_wrong_bodies_are_answered_plainly(env):
    from app import main

    c = TestClient(main.app)  # raises on a 500
    o = {"Origin": "http://testserver", "Content-Type": "application/json"}
    r = c.post("/api/auth/login", content='{"username": "\\ud83d", "password": "\\ud83d"}', headers=o)
    assert r.status_code == 401
    r = env["adm"].post("/api/batches/archive", content='{"batch": "\\ud83d"}', headers=o)
    assert r.status_code < 500
    for body in (
        "null",
        "[1, 2]",
        "7",
        "1" * 5000,
        "{",
        '{"ids": 5}',
        '{"ids": true}',
        '{"ids": {"a": 1}}',
        '{"ids": [7]}',
    ):
        r = env["rev"].post("/api/jobs/cancel", content=body, headers=o)
        assert r.status_code == 200 and r.json()["cancelled"] == 0, body[:9]


def test_a_password_keeps_its_characters():
    from app import jsonio, textclean

    assert jsonio.MendedText is not jsonio.CleanText
    assert textclean.mend("pass\x01word\x7f") == "pass\x01word\x7f"


# ---------------------------------------------------------------- QR codes
def _vc(*lines):
    return "\n".join(("BEGIN:VCARD", "VERSION:3.0", *lines, "END:VCARD"))


def test_qr_code_text_is_cleaned_and_capped():
    from app import qr

    f = qr.parse_vcard(
        _vc(
            "N:Field;Nora;;;",
            "ORG;CHARSET=unicode_escape;ENCODING=QUOTED-PRINTABLE:Lakeview =5Cud83d",
            "TITLE;CHARSET=undefined;ENCODING=QUOTED-PRINTABLE:Man=61ger",  # a codec that always raises
            "TEL:330-555-0101" + " " * 900 + "9",
            "ADR:;;" + "1 Oak St " * 400 + ";Akron;OH;44308;",
            "NOTE:x",
            *(f"EMAIL:a{i}@acme.example" for i in range(200)),
        )
    )
    json.dumps(f, ensure_ascii=False).encode()
    assert f["company"] == "Lakeview \ufffd" and f["title"] == "Manager" and f["first_name"] == "Nora"
    assert f["phones"][0]["number"] == "330-555-0101 9"
    assert len(f["address"]) <= qr.TEXT_MAX and len(f["emails"]) == qr.LIST_MAX
    f = qr.parse_vcard("MECARD:N:Field,Nora;ORG:Oak\x01 Hill;EMAIL:nora@oak.example;;")
    assert f["company"] == "Oak Hill"


def test_qr_limits_are_the_limits_of_a_save():
    from app import qr, ui

    assert (qr.TEXT_MAX, qr.LIST_MAX) == (ui.FIELD_MAX, ui.LIST_MAX)


def test_qr_codes_in_other_character_sets_still_read():
    from app import qr

    for cs, raw, want in (
        ("ISO-8859-2", "=A3uk", "Łuk"),
        ("Shift_JIS", "=8E=52=93=63", "山田"),
        ("UTF-8", "Zo=C3=AB", "Zoë"),
    ):
        assert qr.parse_vcard(_vc(f"ORG;CHARSET={cs};ENCODING=QUOTED-PRINTABLE:{raw}"))["company"] == want, cs


def test_an_ai_answer_is_cleaned_too(monkeypatch):
    from app import vlm

    said = json.dumps({"company": f"Oak\x01 Hill {HALF}", "emails": ["nora@oak.example\x00"]})
    answer = json.dumps({"choices": [{"message": {"content": said}}]}).encode()
    monkeypatch.setattr(vlm, "_open", lambda *a, **kw: io.BytesIO(answer))
    assert vlm.extract(IMG) == {"company": "Oak Hill \ufffd", "emails": ["nora@oak.example"]}


# ---------------------------------------------------------------- speed
@pytest.mark.parametrize("gap", [" ", "1 ", "\t", "-", "1"])
def test_long_odd_values_are_checked_quickly(env, gap):
    """A gap of 1,000 blanks inside a phone number took 25 s on every queue load (the work grew with the cube of its length)."""
    from app import exporting, mctrade_export as mx

    ui = env["ui"]
    s = ("+330-555-01" + gap * 1000)[: ui.FIELD_MAX - 2] + "7a"
    t0 = time.process_time()
    ui.hard_errors({"first_name": "Ann", "phones": [{"type": "work", "number": s}]})
    mx.phone(s), mx.looks_formula(s), exporting.safe_cell(s), ui.phone_ok(s)
    assert time.process_time() - t0 < 1


@pytest.mark.parametrize("gap", [" ", "\n", " |", "Duplicate of #"])
def test_a_long_gap_in_a_note_is_no_delay(gap):
    """The export and Approve look for a stale "Duplicate of" in each note: 3,000 blanks held up everyone for 7 to 10 s."""
    from app import ui

    note = ("call back" + gap * ui.NOTE_MAX)[: ui.NOTE_MAX - 1] + "."
    t0 = time.process_time()
    assert ui._exporting._note({"note": note, "status": "approved"}) == note
    assert time.process_time() - t0 < 0.5


def test_the_old_duplicate_note_is_still_found():
    from app import ui

    d = "Duplicate of #12 (details merged)"
    for t, want in {
        d: "",
        f"call back | {d}": "call back",
        f"call back |{d} | VIP": "call back | VIP",
        f"call back  {d}": "call back",
        f"a |  | {d}": "a |",
        f"{d} {d}": "",
        "Duplicate of #12": "Duplicate of #12",
    }.items():
        assert ui.STALE_DUP.sub("", t) == want, t


def test_a_long_run_of_digits_in_a_company_is_no_delay():
    from app import plausibility as pl

    t0 = time.process_time()
    pl.check({"first_name": "Ann", "last_name": "Lee", "company": "O" + "1" * 990 + "a"})
    assert time.process_time() - t0 < 0.5
    for w, want in {"R1O": "R10", "C0LUMBUS": "COLUMBUS", "1O4th": "104th", "Oak1l": "Oak11", "O1": "01"}.items():
        assert pl._digit_reading(w) == want, w


def test_phone_patterns_still_read_the_same_numbers(env):
    from app import exporting as ex, mctrade_export as mx

    for t, want in {
        "330-555-0170 x4271": "330-555-0170 x4271",
        "330-555-0170, ext. 42": "330-555-0170 x42",
        "(330) 555-0170 extension: 7": "330-555-0170 x7",
        "330 555 0170 , x : 42": "330-555-0170 x42",
        "330.555.0170#9 ": "330-555-0170 x9",
        "+1 330-555-0170 ext 5": "330-555-0170 x5",
        "330-555-0170": "330-555-0170",
    }.items():
        assert mx.phone(t) == want, t
    for t in ("+1 330-555-0181", "+1 (330) 555-0181 x42", "+1 330 555 0181 ext. 9"):
        assert ex.safe_cell(t) == t and not mx.looks_formula("+1 330-555-0181")
    for t in ("+SUM(1)", "-2+3", "+1-1", "+1 -1", "+ ()", "=1+2", "+1 330 x"):
        assert ex.safe_cell(t) == "'" + t, t


# ---------------------------------------------------------------- limits
def test_lists_and_notes_have_a_limit(env):
    ui, cid = env["ui"], mk(env["ui"], env["store"])
    many = [f"a{i}@acme.example" for i in range(ui.LIST_MAX + 1)]
    for f in ({"emails": many}, {"social": many}, {"phones": [{"type": "work", "number": "330-555-0101"}] * len(many)}):
        r = env["rev"].post(f"/api/cards/{cid}", json={"fields": f})
        assert r.status_code == 422 and f"at most {ui.LIST_MAX}" in r.json()["error"]
    assert env["rev"].post(f"/api/cards/{cid}", json={"fields": {"emails": many[:5]}}).status_code == 200
    r = env["rev"].post(f"/api/cards/{cid}", json={"note": "n" * (ui.NOTE_MAX + 1)})
    assert r.status_code == 422 and "Note is too long" in r.json()["error"]
    env["store"].update(
        cid, status="pending", note="n" * (ui.NOTE_MAX + 1)
    )  # kept from before: other changes still save
    r = env["rev"].post(f"/api/cards/{cid}", json={"fields": {"title": "CEO"}, "note": "n" * (ui.NOTE_MAX + 1)})
    assert r.status_code == 200, r.text
    html = open(os.path.join(os.path.dirname(ui.__file__), "static", "ui", "index.html"), encoding="utf-8").read()
    assert f'<input id="note" maxlength="{ui.NOTE_MAX}"' in html


def test_reserved_batch_ids_and_other_peoples_confirmations(env):
    for b in ("__all__", "__none__", "all"):
        r = env["rev"].post("/api/jobs", files={"image": ("a.jpg", IMG)}, data={"batch": b})
        assert r.status_code == 422 and "reserved" in r.json()["error"], b
    ui, store = env["ui"], env["store"]
    cid = mk(ui, store, company="Acme .com Inc Inc", by="AA")  # an admin's card, in the admin's batch
    ui.set_meta(cid, batch="b-of-the-admin", batch_label="b-of-the-admin")
    f = store.get(cid)["fields"]
    seen = []
    real = ui.hard_errors
    try:
        ui.hard_errors = lambda f_: seen.append(f_.get("confirmed_ok")) or real(f_)
        store.update(cid, fields=f | {"confirmed_ok": {"company": f["company"]}})
        for who in ("adm", "rev"):
            assert env[who].post("/api/validate", json={"card_id": cid, "fields": f}).status_code == 200
    finally:
        ui.hard_errors = real
    assert seen[0] and seen[-1] is None


def test_a_nul_in_the_file_name_is_no_error(env):
    """The reader child process gets the name as an argument, and no argument can hold a NUL."""
    parts = 'filename="ca\x00rd.jpg"\r\nContent-Type: image/jpeg', "", "not a photo", "--b--", ""
    body = '--b\r\nContent-Disposition: form-data; name="image"; ' + "\r\n".join(parts)
    r = env["rev"].post("/api/jobs", content=body, headers={"Content-Type": "multipart/form-data; boundary=b"})
    assert r.status_code == 422 and r.json()["error"], r.text


def test_at_most_two_uploads_are_checked_at_once(env, monkeypatch):
    from app import reader

    lock, now, most = threading.Lock(), [0], [0]

    def check(data, fname, key=None):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.2)
        with lock:
            now[0] -= 1
        raise reader.ReaderError("not a photo")

    monkeypatch.setattr(reader, "run_photo", check)
    got = []
    ts = [
        threading.Thread(
            target=lambda i=i: got.append(
                env["rev"].post("/api/jobs", files={"image": (f"{i}.jpg", b"x")}, data={"batch": "b-par"}).status_code
            )
        )
        for i in range(6)
    ]
    [t.start() for t in ts], [t.join() for t in ts]
    assert got == [422] * 6 and most[0] == 2


def test_a_sheet_with_an_impossible_row_number_is_read_quickly(tmp_path):
    import zipfile
    from openpyxl import Workbook
    from app import crm_source

    src, bad = tmp_path / "ok.xlsx", tmp_path / "bad.xlsx"
    wb = Workbook()
    wb.active.append(["ProfileID", "FirstName", "LastName", "Email"])
    wb.active.append([5001, "Ann", "Lee", "ann@acme.example"])
    wb.save(src)
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(bad, "w") as b:
        for n in a.namelist():
            x = a.read(n)
            if n.endswith("sheet1.xml"):
                x = re.sub(rb"<dimension[^>]*/>", b"", x)
                x = x.replace(
                    b"</sheetData>", b'<row r="999999999999"><c r="A999999999999"><v>1</v></c></row></sheetData>'
                )
            b.writestr(n, x)
    out = []
    t = threading.Thread(target=lambda: out.append(crm_source.parse(str(bad))), daemon=True)
    t.start()
    t.join(30)
    assert out and [r["profile_id"] for r in out[0][0]] == ["5001"] == [
        r["profile_id"] for r in crm_source.parse(str(src))[0]
    ]


# ---------------------------------------------------------------- the desktop window
class _FakeWindow:
    """Looks up a call from the page as pywebview 6.2.1 does (webview/util.py, js_bridge_call): the exposed functions first,
    then the object given as js_api."""

    def __init__(self, js_api):
        self._js_api, self._functions = js_api, {}
        self.gui = types.SimpleNamespace(os=os)

    def expose(self, *fs):
        self._functions.update({f.__name__: f for f in fs})

    def from_page(self, name):
        if name in self._functions:
            return self._functions[name]
        o = self._js_api
        for a in name.split("."):
            o = getattr(o, a, None)
            if o is None:
                return None
        return o


def test_the_page_reaches_only_the_functions_it_needs(tmp_path):
    L = _launcher()
    api = L.Api("http://127.0.0.1:1/ui", str(tmp_path))
    fake = types.SimpleNamespace(create_window=lambda title, url, js_api=None, **kw: _FakeWindow(js_api))
    win = L.open_window(fake, api, api.url)
    assert api.win is win  # Save dialogs and the menu still find the window
    assert sorted(win._functions) == ["open_url", "pick_folder", "save_file"]
    assert win.from_page("open_url")("/etc/passwd") is False
    assert win._js_api is None
    for p in ("win", "_win", "win.gui", "d", "url", "open_data_folder", "save_file.__self__", "__dict__"):
        assert win.from_page(p) is None, p


def test_the_page_scripts_use_only_exposed_functions():
    ui_dir = os.path.join(os.path.dirname(__file__), "..", "..", "app", "static", "ui")
    used = set()
    for dp, _, fs in os.walk(ui_dir):
        for n in fs:
            if n.endswith((".js", ".html")):
                used |= set(re.findall(r"pywebview\.api\.(\w+)", open(os.path.join(dp, n), encoding="utf-8").read()))
    assert used == set(_launcher().Api.PAGE)


# ---------------------------------------------------------------- who is "this computer"
def _req(host="localhost:8765", ip="127.0.0.1", **h):
    hd = {"host": host} | {k.replace("_", "-"): v for k, v in h.items()}
    return types.SimpleNamespace(headers=hd, client=types.SimpleNamespace(host=ip))


def test_a_visitor_through_a_proxy_is_not_this_computer(monkeypatch):
    from app import auth

    monkeypatch.delenv("GAC_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("GAC_ALLOW_REMOTE_SETUP", raising=False)
    ok = lambda r: (auth._loopback_trusted(r), auth._setup_from_here(r))
    assert ok(_req()) == (True, True) and ok(_req(ip="192.168.1.20")) == (False, False)
    for h in ("x_forwarded_for", "x_forwarded_proto", "x_forwarded_host", "x_real_ip", "forwarded", "via"):
        assert ok(_req(**{h: "127.0.0.1"})) == (False, False), h
    monkeypatch.setenv(
        "GAC_ALLOWED_HOSTS", "cards.office.example"
    )  # a proxy that adds no header; the visitor picks the Host
    assert ok(_req("cards.office.example")) == (False, False) and ok(_req("localhost")) == (False, False)
    monkeypatch.setenv("GAC_ALLOW_REMOTE_SETUP", "1")  # the admin's own choice still counts
    assert ok(_req("cards.office.example")) == (False, True)


def test_setup_and_scan_through_a_proxy_are_refused(tmp_path, monkeypatch):
    from app import main, store
    from conftest import Client

    monkeypatch.setattr(store, "DB", str(tmp_path / "fresh.db"))
    monkeypatch.delenv("GAC_ALLOW_REMOTE_SETUP")
    c = Client(main.app, client=("127.0.0.1", 50000))
    assert c.get("/api/auth/state").json()["setup_allowed"] is False
    r = c.post("/api/auth/setup", json={"username": "eve", "display": "Eve", "password": "long-enough-pass-1"})
    assert r.status_code == 403 and "app.admin create-admin" in r.json()["error"]
    files = {"image": ("a.jpg", b"x")}
    assert c.post("/api/scan", files=files).status_code == 401
    assert c.post("/api/scan", files=files, headers={"Origin": ""}).status_code == 403


# ---------------------------------------------------------------- audit log
def test_every_column_of_the_audit_download_is_safe_in_a_spreadsheet(env):
    from app import auth

    auth.alog('=HYPERLINK("http://x.example","a")', "login_failed", None)  # as an older version stored it
    rows = _rows(env["adm"].get("/api/admin/audit?fmt=csv&limit=100000"))
    assert any(r[1].startswith("'=HYPERLINK") for r in rows)
    assert not [x for r in rows for x in r if x[:1] in ("=", "@", "\t") or re.match(r"[+-](?!\d)", x)]


def test_a_failed_sign_in_never_stores_what_is_not_a_username(env):
    from app import auth, main
    from conftest import Client

    c = Client(main.app)
    last = lambda: tuple(auth.db().execute("SELECT username, event FROM auth_log ORDER BY id DESC LIMIT 1").fetchone())
    try:
        for un in ("=1+1", "n" * 100_000, "my pass word!"):
            assert c.post("/api/auth/login", json={"username": un, "password": "x"}).status_code == 401
            assert last() == ("(not a valid username)", "login_failed")
        assert max(len(k[0]) for k in auth._fails) <= 64
        assert c.post("/api/auth/login", json={"username": "no.such-person", "password": "x"}).status_code == 401
        assert last() == ("no.such-person", "login_failed")
    finally:
        auth._fails.clear()
    with pytest.raises(ValueError, match="at most 64"):
        auth.create_user("n" * 65, "N", "long-enough-pass-1")


def test_the_audit_search_and_download_use_the_whole_line(env):
    cid = mk(env["ui"], env["store"])
    long = "Greater Lakes Regional Foundation and Research Institute " * 3
    env["ui"].log(
        cid,
        "RR",
        "edited",
        detail={
            "company": {"from": long, "to": long + "II"},
            "address": {"from": "", "to": "77 Tailfin Road, Akron"},
            "emails": {"from": ["old@acme.example"], "to": ["new.address@acme.example"]},
        },
    )
    adm = env["adm"]
    line = next(r for r in adm.get("/api/admin/audit").json() if r["card"] == cid and r["what"].startswith("edited"))
    assert "new.address@acme.example" in line["what"] and "Tailfin" not in line["what"] and "full" not in line
    hit = adm.get("/api/admin/audit", params={"q": "tailfin"}).json()
    assert [r["card"] for r in hit] == [cid] and "Tailfin" in hit[0]["what"]
    assert "Tailfin" in adm.get("/api/admin/audit?fmt=csv").text


# ---------------------------------------------------------------- phone uploads
def test_a_phone_upload_without_pairing_is_refused_before_it_is_read(env, phone, monkeypatch):  # noqa: F811
    from starlette.formparsers import MultiPartParser

    j, tok, pc = _pair(env, phone)
    parsed = []
    real = MultiPartParser.parse
    monkeypatch.setattr(MultiPartParser, "parse", lambda self: parsed.append(1) or real(self))
    stranger = TestClient(phone.phone_app, base_url=f"http://127.0.0.1:{phone.PORT}")
    r = _up(stranger, phone, tok, data=IMG)
    assert r.status_code == 401 and r.json()["need"] == "pair" and r.headers["x-content-type-options"] == "nosniff"
    pc.get("/m?t=" + tok)
    assert _up(pc, phone, tok, csrf=False).status_code == 403
    assert not parsed
    assert _up(pc, phone, tok, data=b"not an image").status_code == 422 and parsed
    for _ in range(phone.BAD_PER_MIN + 1):
        r = _up(stranger, phone, tok, data=b"x")
    assert r.status_code == 429
    phone._BAD.clear()


def test_who_may_open_a_page_goes_by_the_path_the_routes_use(env, monkeypatch):
    """The web address of a request is put together by the library. The routes go by the path alone, so the checks do too:
    whatever the address says, the page that opens is the page that was checked."""
    from starlette.datastructures import URL
    from starlette.requests import Request
    from app import demo, main

    ui, store = env["ui"], env["store"]
    cid = store.add("t", "", {"first_name": "Not", "last_name": "Hers"}, "")
    ui.set_meta(cid, batch="path-check", batch_label="path-check")
    anon = Client(main.app)
    monkeypatch.setattr(Request, "url", property(lambda self: URL("http://testserver/static/x")))
    assert anon.get(f"/api/cards/{cid}").status_code == 401
    assert env["rev"].get("/api/admin/users").status_code == 403
    assert env["rev"].get(f"/api/cards/{cid}").status_code == 404
    assert (
        env["rev"].post(f"/api/cards/{cid}/needs-admin", json={}).status_code == 404
    )  # only the check before the route
    assert env["adm"].get(f"/api/cards/{cid}").status_code == 200
    monkeypatch.setenv("GAC_DEMO", "1")
    assert env["adm"].post("/api/admin/users", json={}).json()["error"] == "Disabled in the public demo."


# ---------------------------------------------------------------- file rights, command line
@posix_only
def test_docker_says_what_to_do_when_the_https_key_cannot_be_read(tmp_path):
    """mkcert makes a key for its owner only, and the container runs as someone else: it stopped with a Python error, again
    and again. It must not go on with plain http either."""
    # root reads everything, so there the script runs as another account, which needs a folder it can enter
    other = {"user": 65534} if os.geteuid() == 0 else {}
    here = tempfile.mkdtemp(prefix="gac-entry-") if other else str(tmp_path)
    try:
        os.chmod(here, 0o755)
        for d in ("certs", "bin"):
            os.mkdir(os.path.join(here, d))
        shutil.copy(os.path.join(ROOT, "docker-entrypoint.sh"), here)
        os.chmod(os.path.join(here, "docker-entrypoint.sh"), 0o644)
        py = os.path.join(here, "bin", "python")
        with open(py, "w") as fh:
            fh.write('#!/bin/sh\necho "started: $*"\n')
        os.chmod(py, 0o755)

        def start():
            env = dict(os.environ, PATH=os.path.join(here, "bin") + os.pathsep + os.environ["PATH"])
            r = subprocess.run(
                ["sh", "docker-entrypoint.sh"], cwd=here, env=env, capture_output=True, text=True, timeout=30, **other
            )
            return r.returncode, r.stdout, r.stderr

        assert "started" in start()[1] and "--ssl" not in start()[1]  # no certificate: plain http, as before
        for name in ("cert.pem", "key.pem"):
            with open(os.path.join(here, "certs", name), "w"):
                pass
            os.chmod(os.path.join(here, "certs", name), 0o644)
        assert "--ssl-keyfile certs/key.pem" in start()[1]
        for shut in ("certs/key.pem", "certs/cert.pem", "certs"):
            p = os.path.join(here, shut)
            was = stat.S_IMODE(os.stat(p).st_mode)
            os.chmod(p, 0)
            rc, out, err = start()
            os.chmod(p, was)
            assert rc == 1 and "started" not in out, shut
            assert f"sudo chown 10001 {shut}\n" in err and "HTTPS" in err, (shut, err)
    finally:
        if other:
            shutil.rmtree(here)


@posix_only
def test_the_https_key_is_for_this_account_only(tmp_path, capsys):
    from app import make_cert

    key = tmp_path / "key.pem"
    key.write_text("old")
    key.chmod(0o644)
    old = os.open(key, os.O_RDONLY)  # keeps the old file's number in use
    make_cert.main(str(tmp_path))
    # a new file, not the old one written over: Docker's user may own that one, and then only that user can write to it
    assert key.stat().st_ino != os.fstat(old).st_ino
    os.close(old)
    assert stat.S_IMODE(key.stat().st_mode) == 0o600 and b"PRIVATE KEY" in key.read_bytes()
    assert "chown 10001" in capsys.readouterr().out


@posix_only
def test_the_data_folder_is_closed_to_other_accounts(tmp_path, monkeypatch):
    from app import paths

    monkeypatch.setattr(paths, "DATA", str(tmp_path))
    mode = lambda: stat.S_IMODE(tmp_path.stat().st_mode)
    tmp_path.chmod(0o755)
    paths.keep_private()
    assert mode() == 0o755  # no card database in it: not ours to change
    (tmp_path / "cards.db").write_bytes(b"")
    for was, now in ((0o755, 0o700), (0o775, 0o700), (0o750, 0o750), (0o770, 0o770), (0o700, 0o700)):
        tmp_path.chmod(was)
        paths.keep_private()
        assert mode() == now, oct(was)


def test_the_desktop_app_closes_its_folder_and_believes_no_address_header(tmp_path):
    """The real start-up, in a process of its own: both rules are one line each there, and easy to lose."""
    d = tmp_path / "data"
    d.mkdir()
    d.chmod(0o755)
    L = _launcher()
    port = L.free_port()
    p = subprocess.Popen(
        [sys.executable, L.__file__, "--headless", "--port", str(port)],
        env=os.environ | {"GAC_DATA_DIR": str(d), "GAC_UPDATE_CHECK": "0"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        url = f"http://127.0.0.1:{port}"
        h = {"Origin": url, "Content-Type": "application/json", "X-Forwarded-For": "203.0.113.9"}
        rq = urllib.request.Request(url + "/api/auth/login", b'{"username": "nobody", "password": "x"}', h)
        for _ in range(240):
            try:
                urllib.request.urlopen(rq, timeout=20)
            except urllib.error.HTTPError as e:
                assert e.code == 401
                break
            except OSError:  # not up yet
                assert p.poll() is None, "the app stopped"
                time.sleep(0.25)
        c = sqlite3.connect(d / "cards.db")
        try:
            got = c.execute("SELECT ip FROM auth_log WHERE username='nobody' AND event='login_failed'").fetchall()
        finally:
            c.close()
        assert got == [("127.0.0.1",)]
        if os.name == "posix":
            assert stat.S_IMODE(d.stat().st_mode) == 0o700
    finally:
        p.kill()
        p.wait(20)


def test_admin_list_shows_everyone(env, capsys):
    from app import admin

    assert admin.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "adm admin active" in out and "rev reviewer active" in out and "rev2 reviewer active" in out
