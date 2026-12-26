"""Matching against the Chamber's MC Trade contacts (2026-12): the shipped practice contacts are known by who is in them, a
nickname is a hint, a colleague on the main phone line is not, and the dry-run tool compares names like the app.
Made-up people only."""

import importlib.util, json, os, random, subprocess, sys
import pytest
from test_app import mk
from app import auth, crm_source, mctrade_sync as ms

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
SHIPPED = os.path.join(ROOT, "data", "existing_contacts.csv")
SIMPLE = "profile_id,first_name,last_name,organization,email,phone"
MCTRADE = "ProfileId,FirstName,LastName,MainRelatedProfileName,Email,WorkPhone"


def _list(path, head=SIMPLE, n=20):
    """A contacts file as an admin would have it: 20 made-up members."""
    rows = [
        f"{71000 + i},Pia,Member{chr(97 + i)},Alder Tools {i},pia{i}@alder.example,216-555-{i:04d}" for i in range(n)
    ]
    path.write_text("\n".join([head] + rows) + "\n", encoding="utf-8")
    return str(path)


@pytest.fixture
def replaced(tmp_path, monkeypatch):
    """data/existing_contacts.csv replaced with the real export, as three guides used to advise."""
    p = _list(tmp_path / "existing_contacts.csv")
    monkeypatch.setattr(crm_source, "SAMPLE", p)
    return p


@pytest.fixture
def no_upload(env):
    env["adm"].post("/api/admin/mctrade-contacts/remove", json={})
    yield
    env["adm"].post("/api/admin/mctrade-contacts/remove", json={})


def _up(adm, path, name="contacts.csv"):
    with open(path, "rb") as fh:
        return adm.post("/api/admin/mctrade-contacts", files={"image": (name, fh.read())})


# ---- the practice contacts
def test_shipped_practice_contacts_are_the_ones_the_app_knows():
    rows = ms.load_existing(SHIPPED)
    assert {r["email"]: r["profile_id"] for r in rows} == crm_source.SAMPLE_PEOPLE
    assert crm_source.looks_like_sample(rows)
    assert crm_source.sample_rows() == rows


def test_real_contacts_can_be_uploaded_after_the_practice_file_was_replaced(env, replaced, no_upload):
    r = _up(env["adm"], replaced)
    assert r.status_code == 200, r.text
    assert r.json()["real"] and r.json()["people"] == 20 and r.json()["skipped_sample_rows"] == 0
    c = {"fields": {"first_name": "Pia", "last_name": "Memberc", "emails": ["pia2@alder.example"]}}
    assert env["ui"].strict_profile_id(c) == "71002"


def test_uploaded_contacts_stay_real_when_the_practice_file_is_replaced_later(env, tmp_path, monkeypatch, no_upload):
    p = _list(tmp_path / "existing_contacts.csv")
    assert _up(env["adm"], p).status_code == 200
    monkeypatch.setattr(crm_source, "SAMPLE", p)
    monkeypatch.setitem(crm_source._cache, "key", None)  # as after a restart
    assert len(crm_source.real()) == 20


def test_practice_contacts_are_refused_whatever_the_file_holds(env, replaced, no_upload):
    r = _up(env["adm"], SHIPPED)
    assert r.status_code == 422 and "SAMPLE" in r.json()["error"]
    assert crm_source.real() is None


@pytest.mark.parametrize("head", [SIMPLE, MCTRADE])
def test_a_replaced_practice_file_gives_hints_only_and_says_so(env, tmp_path, monkeypatch, no_upload, head):
    """With MC Trade's own column names the review page used to stop with an error."""
    ui, st, rev, adm = env["ui"], env["store"], env["rev"], env["adm"]
    monkeypatch.setattr(crm_source, "SAMPLE", _list(tmp_path / "existing_contacts.csv", head))
    cid = mk(ui, st, first_name="Pia", last_name="Memberd", company="Alder Tools 3", emails=["pia3@alder.example"])
    ui.set_meta(cid, batch="cmrep" + head[:3], batch_label="CMREP")
    r = rev.get(f"/api/cards/{cid}")
    assert r.status_code == 200, r.text
    assert r.json()["dupes"]["crm"][0]["profile_id"] == "71003"
    assert ui.strict_profile_id(st.get(cid)) is None
    info = adm.get("/api/admin/mctrade-contacts").json()
    assert not info["real"] and "existing_contacts.csv (20 people)" in info["source"] and "Upload" in info["source"]


def test_an_unreadable_practice_file_gives_no_hints(tmp_path, monkeypatch):
    p = tmp_path / "existing_contacts.csv"
    p.write_text("Name;Mail\nPia;pia@alder.example\n", encoding="utf-8")
    monkeypatch.setattr(crm_source, "SAMPLE", str(p))
    assert crm_source.sample_rows() == []


# ---- nicknames
def _who(first, last="Kowalski", company="Lakeview Tool Co", email="", phone="", pid="81001"):
    return {
        "profile_id": pid,
        "first_name": first,
        "last_name": last,
        "organization": company,
        "email": email,
        "phone": phone,
    }


def _card(first, last="Kowalski", company="Lakeview Tool", emails=(), phones=()):
    return {
        "first_name": first,
        "last_name": last,
        "company": company,
        "emails": list(emails),
        "phones": [{"type": "work", "number": n} for n in phones],
    }


def _ids(card, rows):
    a, b = ms.match(card, rows), ms.Index(rows).match(card)
    assert a == b  # the index must find what the full comparison finds
    return [x["profile_id"] for x in a if x["score"] >= 0.3]  # what the review page shows


NEW = {"emails": ["bob@elsewhere.example"], "phones": ["614-555-0100"]}


def test_nickname_with_a_new_email_and_phone_is_a_hint():
    robert = [_who("Robert", email="robert.kowalski@lakeview.example", phone="330-555-0101")]
    assert _ids(_card("Bob", **NEW), robert) == ["81001"]
    assert _ids(_card("Bobby", **NEW), [_who("Robert James")]) == ["81001"]
    assert _ids(_card("Robert", **NEW), [_who("Bob")]) == ["81001"]
    assert _ids(_card("Bob", company="", phones=["330-555-0101"]), robert) == ["81001"]  # same phone instead of company
    # not enough: another company, another last name, another first name
    assert _ids(_card("Bob", company="Harbor Dental", **NEW), robert) == []
    assert _ids(_card("Bob", last="Novak", **NEW), robert) == []
    assert _ids(_card("Bill", **NEW), robert) == []


def test_nickname_never_matches_two_cards_with_each_other():
    """Only the contacts are searched by nickname; the Same / Different question between cards is unchanged."""
    m = ms.match(_card("Bob", phones=["330-555-0101"]), [_who("Robert", phone="330-555-0101")], near_names=True)
    assert m and "nickname" not in m[0]["why"]


def test_nickname_is_shown_but_gives_no_profile_id_and_holds_nothing_back(env, tmp_path, monkeypatch):
    ui, st, rev, adm = env["ui"], env["store"], env["rev"], env["adm"]
    p = tmp_path / "real.csv"
    p.write_text(
        SIMPLE + "\n81001,Robert,Kowalski,Lakeview Tool Co,robert.kowalski@lakeview.example,330-555-0101\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MCTRADE_CRM_EXPORT", str(p))
    cid = mk(ui, st, **_card("Bob", **NEW), title="", website="", address="")
    ui.set_meta(cid, batch="cmnick", batch_label="CMNICK")
    hint = rev.get(f"/api/cards/{cid}").json()["dupes"]["crm"]
    assert [x["name"] for x in hint] == ["Robert Kowalski"]
    assert "another form of the first name" in hint[0]["why_text"]
    assert ui.strict_profile_id(st.get(cid)) is None
    for act, rows in (("create_new", 1), ("update_existing", 0)):
        ui.set_meta(cid, crm_action=act)
        st.update(cid, status="approved", reviewer="RR", note="")
        s = json.loads(adm.get("/api/export/xlsx?status=approved&batch=cmnick&preview=1").headers["X-Summary"])
        assert (s["new_rows"], s["update_rows"]) == (rows, 0), (act, s)


# ---- colleagues on the main phone line
def test_colleague_on_the_main_line_is_not_already_in_mc_trade():
    line = "330-555-0150"
    john = [_who("John", "Miller", email="john.miller@lakeview.example", phone=line)]
    joan = _card("Joan", "Miller", emails=["joan.miller@lakeview.example"], phones=[line])
    assert _ids(joan, john) == []
    assert _ids(_card("Vera", "Moss", phones=[line]), john) == []  # no email on the card, but nothing alike either
    # the same person all the same
    assert _ids(_card("John", "Miller", emails=["jmiller@lakeview.example"], phones=[line]), john) == ["81001"]
    assert _ids(_card("Jack", "Miller", emails=["jack@lakeview.example"], phones=[line]), john) == ["81001"]
    assert _ids(_card("J.", "Miller", emails=["jm@lakeview.example"], phones=[line]), john) == ["81001"]
    assert _ids(_card("Miller", "John", emails=["jm@lakeview.example"], phones=[line]), john) == ["81001"]
    assert _ids(_card("Joan", "Miller", emails=["john.miller@lakeview.example"]), john) == ["81001"]


def test_unclear_people_on_the_main_line_are_still_shown():
    line = "330-555-0150"
    john = [_who("John", "Miller", email="info@lakeview.example", phone=line)]
    assert _ids(_card("Joan", "Miller", emails=["joan@lakeview.example"], phones=[line]), john) == ["81001"]
    assert _ids(_card("", "", phones=[line]), john) == ["81001"]  # no name read
    assert _ids(_card("Jonn", "Mi1ler", phones=[line]), john) == ["81001"]  # misread
    john_m = [_who("John", "Miller", email="john.miller@lakeview.example", phone=line)]
    for first, mail in (("Jobn", "john.rniller"), ("J0hn", "john.mi11er")):  # both misread
        assert _ids(_card(first, "Miller", emails=[mail + "@lakeview.example"], phones=[line]), john_m) == ["81001"], (
            first
        )
    maria = [_who("Maria", "Miles", email="mmiles@lakeview.example", phone=line)]
    for first, mail in (("rnaria", "rnmiles"), ("Mar1a", "mrniles"), ("Marla", "marla.miles")):
        assert _ids(_card(first, "Miles", emails=[mail + "@lakeview.example"], phones=[line]), maria) == ["81001"], (
            first
        )
    assert _ids(_card("伟", "王", phones=[line]), [_who("Wei", "Wang", phone=line)]) == ["81001"]


def test_colleagues_among_the_scanned_cards_are_still_asked_about():
    line = "330-555-0150"
    john = [_who("John", "Miller", email="john.miller@lakeview.example", phone=line)]
    joan = _card("Joan", "Miller", emails=["joan.miller@lakeview.example"], phones=[line])
    assert ms.match(joan, john, near_names=True)


def test_index_equals_full_comparison_with_nicknames_and_colleagues():
    rnd = random.Random(7)
    first = ["Bob", "Robert", "Robert James", "Rob", "Mike", "Michael", "Vera", "J. Robert", "王伟", ""]
    last = ["Kowalski", "Smith-Jones", "Smith Jones", "Moss", ""]
    mails = ["info@lakeview.example", "bob@lakeview.example", "vera@lakeview.example", "bob@else.example", ""]
    co = ["Lakeview Tool", "Lakeview Tool Co", "Harbor Dental", ""]
    one = lambda: (
        rnd.choice(first),
        rnd.choice(last),
        rnd.choice(co),
        rnd.choice(mails),
        f"330-555-{rnd.randrange(9):04d}",
    )
    rows = [_who(*one(), pid=str(82000 + i)) for i in range(400)]
    for _ in range(300):
        f, l, c, m, p = one()
        _ids(_card(f, l, c, [m] if m else [], [p]), rows)


# ---- the dry-run tool
def _dryrun():
    spec = importlib.util.spec_from_file_location("gac_dryrun_t", os.path.join(ROOT, "mctrade-dryrun", "dryrun.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _decide(dr, card, person):
    c = {"title": "", "website": "", "address": "", "flag": "", "action": ""} | {
        k: card[k] for k in ("first_name", "last_name", "company", "emails")
    }
    c["phones"] = {"work": card["phones"][0]["number"]} if card["phones"] else {}
    p = {k: "" for k in dr.ALIASES} | {"profile_id": person["profile_id"], "first_name": person["first_name"], "last_name": person["last_name"], "related_name": person["organization"], "email": person["email"], "work_phone": person["phone"]}  # fmt: skip
    dec, reasons, *_ = dr.decide(c, [p], [])
    return dec, " ".join(reasons)


def test_dryrun_compares_names_like_the_app():
    dr, line = _dryrun(), "330-555-0150"
    for a, b in ((("José", "Muñoz"), ("Jose", "Munoz")), (("Ann", "Smith-Jones"), ("Ann", "Smith Jones")), (("伟", "王"), ("伟", "王")), (("Sean", "O’Brien"), ("Sean", "OBrien"))):  # fmt: skip
        assert _decide(dr, _card(*a, phones=[line]), _who(*b, phone=line))[0] == "UPDATE", (a, b)
    # its old rule kept only a-z: two people whose names have no such letter were 'the same name'
    assert _decide(dr, _card("伟", "王", phones=[line]), _who("娜", "李", phone=line))[0] == "CREATE"


def test_dryrun_asks_about_a_nickname_and_never_updates_by_it():
    dr, line = _dryrun(), "330-555-0150"
    dec, why = _decide(dr, _card("Bob", phones=[line]), _who("Robert", phone=line))
    assert dec == "NEEDS REVIEW" and "81001 Robert Kowalski" in why, why
    # MC Trade's import compares First + Last name: it stops a second Robert, not Bob, so the report must not promise that
    own = "MC Trade's own import duplicate checker"
    assert own not in why, why
    dec, why = _decide(dr, _card("Robert", company="Harbor Dental"), _who("Robert"))
    assert dec == "NEEDS REVIEW" and own in why, why
    # the same email is still proof
    m = "bob.kowalski@lakeview.example"
    assert _decide(dr, _card("Bob", emails=[m]), _who("Robert", email=m))[0] == "UPDATE"


def test_dryrun_finds_one_person_twice_in_the_export_with_and_without_accents(tmp_path, capsys):
    exp = tmp_path / "cards.csv"
    exp.write_text(
        "id,status,first_name,last_name,company,email,work_phone\n"
        "1,approved,José,Muñoz,Lakeview Tool,jose@lakeview.example,330-555-0101\n"
        "2,approved,Jose,Munoz,Lakeview Tool,jmunoz@else.example,330-555-0102\n",
        encoding="utf-8",
    )
    _dryrun().main(["--export", str(exp), "--out", str(tmp_path / "out")])
    out = capsys.readouterr().out
    assert "CREATE 1 (" in out and "NEEDS REVIEW 1\n" in out, out


def test_dryrun_starts_from_a_terminal_in_any_folder(tmp_path):
    fx = os.path.join(ROOT, "mctrade-dryrun", "fixtures", "FIXTURE_scanner_export_approved.xlsx")
    r = subprocess.run(
        [sys.executable, os.path.join(ROOT, "mctrade-dryrun", "dryrun.py"), "--export", fx, "--out", str(tmp_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=os.environ | {"PYTHONIOENCODING": "utf-8"},
    )
    assert r.returncode == 0, r.stderr
    assert "16 approved cards" in r.stdout
