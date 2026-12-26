"""People who may already be in MC Trade (2026-12): a mailbox or a phone line alone never gives somebody else's Profile ID,
only the contact a person saw is updated, "Add as new" counts when a person pressed it, every possible match in the file has
a Check line, and an unreadable contacts list stops the MC Trade export. Made-up people only."""

import csv, io, itertools, json, os, time

import pytest
from test_app import mk
from test_schema import _restart, _sql, db  # noqa: F401 (fixture)
from app import auth, crm_source, mctrade_sync as ms

HEAD = "ProfileId,OrgInd,OrgName,FirstName,LastName,MainRelatedProfileName,Email,WorkPhone,Inactive"
_N = itertools.count(1)


@pytest.fixture
def crm(env, tmp_path, monkeypatch):
    """Load a contacts list (rows of HEAD), and switch updates on or off for this test."""
    p = tmp_path / "list.csv"
    monkeypatch.setenv("MCTRADE_CRM_EXPORT", str(p))

    def load(*rows):
        p.write_text("\n".join([HEAD, *rows]) + "\n", encoding="utf-8")
        os.utime(p, (next(_N) * 100,) * 2)  # another list in the same second is another list
        return p

    keep = auth.get_setting("mctrade_updates_enabled")
    load.updates = lambda on: auth.set_setting("mctrade_updates_enabled", "1" if on else "0")
    load.updates(False)
    yield load
    for i in Card.made:  # the next test uses the same people again
        env["ui"].set_meta(i, archived=1)
    Card.made.clear()
    auth.set_setting("mctrade_updates_enabled", keep)


BOB = "501,FALSE,,Bob,Stone,Acme Widgets,info@acmewidgets.example,330-555-0301,FALSE"
ANN = "503,FALSE,,Ann,Vale,Vale Co,ann@valeco.example,330-555-0303,FALSE"


class Card:
    made = []

    def __init__(self, env, first, last, company="", email="", phone="", **kw):
        self.env, self.tag = env, f"mcu{next(_N)}"
        f = dict(title="", website="", address="", emails=[email] if email else [], phones=[])
        if phone:
            f["phones"] = [{"type": "work", "number": phone}]
        self.id = mk(env["ui"], env["store"], first_name=first, last_name=last, company=company, **(f | kw))
        self.made.append(self.id)
        env["ui"].set_meta(self.id, batch=self.tag, batch_label=self.tag, sha256=self.tag)

    def post(self, **body):
        body = {"override_reason": "no email on the card"} | body if body.get("status") == "approved" else body
        r = self.env["rev"].post(f"/api/cards/{self.id}", json=body)
        assert r.status_code == 200, r.text
        return self

    def page(self):
        return self.env["rev"].get(f"/api/cards/{self.id}").json()

    def shown(self):
        return [x["profile_id"] for x in self.page()["dupes"]["crm"]]

    def by_page(self):
        """Approve as the page does it while there is nothing to choose: nobody looked."""
        return self.post(status="approved", crm_action="create_new", crm_auto=True)

    def by_person(self, action, seen=None):
        self.post(crm_action=action, crm_seen=self.shown() if seen is None else seen)
        return self.post(status="approved", crm_action=action, crm_auto=True)  # the page sends the stored choice again

    def view(self):
        r = self.env["adm"].get(f"/api/export/xlsx?status=approved&batch={self.tag}&preview=1&view=1")
        assert r.status_code == 200, r.text
        return r.json()

    def decided(self):
        return self.view()["decisions"][str(self.id)]

    def why(self):
        return dict(self.view()["left"])[self.id]

    def comp(self, name):
        u = f"/api/export/xlsx?status=approved&batch={self.tag}&preview=1&companion={name}"
        return self.env["adm"].get(u).content.decode("utf-8-sig")

    def check(self):
        return next(csv.DictReader(io.StringIO(self.comp("extra.csv"))))["Check"]

    def updates(self):
        v = self.view()
        return [dict(zip(v["headers"], u))["ProfileID"] for u in v["updates"]]


# ---- 1. whose profile
@pytest.mark.parametrize(
    "who, fits",
    [
        (("Tara", "Quill", "info@acmewidgets.example"), False),  # a colleague on the office mailbox
        (("Bob", "Quill", "info@acmewidgets.example"), False),  # another Bob there
        (("Robert", "Stone", "info@acmewidgets.example"), True),
        (("Tara", "Stone", "info@acmewidgets.example"), False),  # his wife
        (("", "", "info@acmewidgets.example"), False),
    ],
)
def test_a_shared_mailbox_gives_no_profile_unless_the_name_fits(env, who, fits):
    first, last, email = who
    f = {"first_name": first, "last_name": last, "company": "Acme Widgets", "emails": [email], "phones": []}
    bob = dict(profile_id="501", first_name="Bob", last_name="Stone", organization="Acme Widgets", phone="")
    ex = [bob | {"email": "info@acmewidgets.example"}]
    assert env["ui"].strict_profile_id({"fields": f}, ex) == ("501" if fits else None)
    look = env["ui"].crm_look({"fields": f}, ex)
    assert look["email"] == ["501"] and look["same"] == (["501"] if fits else [])


def test_a_new_last_name_needs_a_mailbox_of_her_own():
    ann = {"first_name": "Ann", "last_name": "Vale", "email": "ann@valeco.example"}
    f = {"first_name": "Annie", "last_name": "Vale", "emails": ["Ann+work@valeco.example"]}
    assert ms.name_fits(f | {"first_name": "Ann", "last_name": "Newlast"}, ann)
    assert not ms.name_fits(f | {"first_name": "Ann", "last_name": "Newlast"}, ann | {"email": "Info+x@valeco.example"})
    assert not ms.name_fits(f | {"first_name": "Gus"}, ann)


def test_colleagues_email_does_not_overwrite_the_colleague(env, crm):
    crm.updates(True)
    crm(BOB)
    c = Card(env, "Tara", "Quill", "Acme Widgets", "info@acmewidgets.example").by_person("update_existing")
    assert c.decided() == "review" and c.updates() == []
    assert "501" in c.why() and "another name" in c.why()


# ---- 2. only the contact that was on the screen
def test_update_goes_only_to_the_contact_that_was_shown(env, crm):
    crm.updates(True)
    crm(ANN)
    c = Card(env, "Ann", "Vale", "Vale Co", "ann@valeco.example").by_person("update_existing")
    assert c.updates() == ["503"] and c.page()["dupes"]["crm_state"] == "update"
    # a newer list: the mailbox belongs to another Ann Vale's profile now
    crm("777,FALSE,,Ann,Vale,Other Co,ann@valeco.example,330-555-0777,FALSE")
    assert c.updates() == [] and c.decided() == "review"
    assert "503" in c.why() and "777" in c.why()
    d = c.page()["dupes"]
    assert d["crm_state"] == "same" and not d["crm_chosen"] and d["crm_sure"] == "777"  # asked again
    c.post(status="pending", confirm_redecide=True)
    r = env["rev"].post(f"/api/cards/{c.id}", json={"status": "approved"})
    assert r.status_code == 409 and r.json()["need"] == "crm_choice"
    assert [x["profile_id"] for x in r.json()["matches"]] == ["777"] and r.json()["sure"] == "777"
    c.post(status="approved", crm_action="update_existing", crm_seen=["777"])
    assert c.updates() == ["777"]


@pytest.mark.parametrize("new, update", [(True, False), (False, True), (True, True)])
def test_readme_names_only_populated_workbooks_after_the_trial_instructions(env, crm, new, update):
    from openpyxl import load_workbook

    crm.updates(True)
    crm(ANN)
    cards = []
    if new:
        cards.append(Card(env, "Pia", "Mint", "Mint Co", "pia@mint.example").by_page())
    if update:
        cards.append(Card(env, "Ann", "Vale", "Vale Co", "ann@valeco.example").by_person("update_existing"))
    ui = env["ui"]
    sel = [env["store"].get(c.id) for c in cards]
    main, _, name, extras, summary = ui.build_export("xlsx", sel, ui.all_metas(), "approved_new", "RR", "Test")
    expected = []
    for filename, data in [(name, main), (ui.comp_name(name, "-UPDATES.xlsx"), extras.get("updates.xlsx"))]:
        if data:
            workbook = load_workbook(io.BytesIO(data))
            if workbook.active.max_row > 1:
                expected.append(filename)
            workbook.close()
    assert len(expected) == new + update == summary["ready"]["rows"]
    note = extras["readme.txt"].decode()
    assert summary["ready"]["text"] in note and "without flags" in note
    assert f"New contacts: {int(new)}. Updates: {int(update)}." in note
    assert (
        note.index("Before the first full import")
        < note.index("approved test environment")
        < note.index("Import only:")
    )
    instruction = next(line for line in note.splitlines() if line.startswith("Import only:"))
    assert all(f in instruction for f in expected)
    assert (name in instruction) == new
    assert ("Skip the empty new contacts file" in instruction) == (not new)


def test_sources_match_the_template_and_contacts_used_for_the_export(env, crm, tmp_path, monkeypatch):
    from app import mctrade_export
    from test_r15ui import _tpl_bytes

    crm(ANN)
    template = tmp_path / "template.xlsx"
    monkeypatch.setattr(mctrade_export, "TEMPLATE_XLSX", str(template))
    card = Card(env, "Sal", "Fields", "Field Co", "sal@field.example").by_page()
    assert "Default columns" in card.view()["ready"]["sources"]
    template.write_bytes(_tpl_bytes("Private category"))
    expected = card.view()["ready"]["sources"]
    assert "Uploaded MC Trade template" in expected and "leaves 1 template column blank" in expected
    assert "1 person in the contacts file" in expected
    for route in ("check", "summary"):
        assert env["adm"].get(f"/api/export/{route}?batch={card.tag}").json()["ready"]["sources"] == expected


def test_two_profile_rehearsal_preserves_the_uploaded_column_order_and_target(env, crm, tmp_path, monkeypatch):
    """Inspect both workbooks as a recipient would. Only MC Trade can confirm the stored date and link."""
    from openpyxl import Workbook, load_workbook
    from app import mctrade_export

    template = tmp_path / "trial.xlsx"
    headers = ("IndEmail", "OrgName", "IndLastName", "ProfileID", "MemberSince", "IndFirstName", "AffCode1")
    book = Workbook()
    book.active.append(headers)
    book.save(template)
    book.close()
    monkeypatch.setattr(mctrade_export, "TEMPLATE_XLSX", str(template))
    crm(ANN)
    crm.updates(True)
    new = Card(env, "Pia", "Mint", "Mint Co", "pia@mint.example").by_page()
    existing = Card(env, "Ann", "Vale", "Vale Co", "ann@valeco.example").by_person("update_existing")
    ui = env["ui"]
    selected = [env["store"].get(c.id) for c in (new, existing)]
    main, _, _, extras, summary = ui.build_export("xlsx", selected, ui.all_metas(), "approved_new", "RR", "Trial")
    crm.updates(False)
    assert summary["ready"]["rows"] == 2 and "Uploaded MC Trade template" in summary["ready"]["sources"]
    affiliation = auth.get_setting("mctrade_affcode")
    assert affiliation
    for data, expected in (
        (main, ("pia@mint.example", "Mint Co", "Mint", None, None, "Pia", affiliation)),
        (extras["updates.xlsx"], ("ann@valeco.example", "Vale Co", "Vale", "503", None, "Ann", affiliation)),
    ):
        workbook = load_workbook(io.BytesIO(data))
        assert len(workbook.worksheets) == 1
        assert list(workbook.active.values) == [headers, expected]
        workbook.close()


def test_update_without_a_shown_contact_is_held(env, crm):
    """Chosen in an older version, or by a page that was still open: nobody can say which contact it was."""
    crm.updates(True)
    crm(ANN)
    c = Card(env, "Ann", "Vale", "Vale Co", "ann@valeco.example").by_person("update_existing", seen=[])
    assert c.updates() == [] and c.decided() == "review"
    for junk in ("503", {"a": 1}, [None, {"x": 1}, ["503"]], ["999"]):  # not a list, or a contact that doesn't match
        c.post(crm_action="update_existing", crm_seen=junk)
        assert c.updates() == []


def test_a_new_choice_makes_the_sign_off_old(env, crm):
    crm(BOB)
    c = Card(env, "Tara", "Quill", "Acme Widgets", "info@acmewidgets.example").by_page()
    v = env["ui"].export_versions([env["store"].get(c.id)])
    c.post(crm_action="create_new", crm_seen=["501"])
    assert env["ui"].export_versions([env["store"].get(c.id)])["cards"] != v["cards"]


# ---- 3. "add as new": a person or the page
@pytest.mark.parametrize(
    "who",
    [
        ("Tara", "Quill", "Acme Widgets", "info@acmewidgets.example"),  # only the office mailbox
        ("Bob", "Stone", "Copperline Robotics", "bob@copperline.example"),  # only the name
        ("Bob", "Stone", "Acme Widgets", "bob.jr@acmewidgets.example"),  # the son: name and company
    ],
)
def test_add_as_new_counts_when_a_person_pressed_it(env, crm, who):
    crm(BOB)
    c = Card(env, *who)
    assert c.shown() == ["501"] and c.page()["dupes"]["crm_state"] == "ask"
    c.by_page()
    assert c.decided() == "review" and c.page()["dupes"]["crm_state"] == "ask"
    # on the approved card, without moving it back to pending
    c.post(crm_action="create_new", crm_seen=["501"])
    assert c.decided() == "new" and env["store"].get(c.id)["status"] == "approved"
    assert "May already be in MC Trade: profile 501" in c.check() and "added as new by choice" in c.check()
    assert f"Check #{c.id}: May already be in MC Trade: profile 501" in c.comp("readme.txt")
    assert c.view()["ready"]["to_check"] == 1 and c.view()["ready"]["clean"] == 0
    d = c.page()["dupes"]
    assert d["crm_state"] == "new" and d["crm_chosen"] == "create_new"
    # taken back: it waits for somebody again
    c.post(crm_action="undecided")
    assert c.decided() == "review" and not c.page()["dupes"]["crm_chosen"]


def test_the_same_person_never_goes_out_as_new(env, crm):
    crm(ANN)
    c = Card(env, "Ann", "Vale", "New Job Inc", "ann@valeco.example").by_person("create_new")
    assert c.decided() == "review" and c.page()["dupes"]["crm_state"] == "same"


def test_add_as_new_answers_for_the_contacts_that_were_shown(env, crm):
    crm(BOB)
    c = Card(env, "Tara", "Quill", "Acme Widgets", "info@acmewidgets.example").by_person("create_new")
    assert c.decided() == "new"
    crm(
        BOB, "900,FALSE,,Tara,Quill,Elsewhere,tq@elsewhere.example,330-555-0999,FALSE"
    )  # she is in the next list herself
    assert c.decided() == "review" and not c.page()["dupes"]["crm_chosen"]


def test_a_choice_made_on_practice_contacts_says_nothing_about_real_ones(env, crm, monkeypatch):
    c = Card(env, "Tara", "Quill", "Cuyahoga Falls Tire Co.", "jokafor@cftire.com")  # practice contact 1002
    c.by_person("create_new")
    assert json.loads(env["ui"].meta(c.id)["crm_seen"]) == []
    crm("1002,FALSE,,Gus,Orr,Orr Co,jokafor@cftire.com,330-555-0888,FALSE", BOB)
    env["store"].update(c.id, fields=env["store"].get(c.id)["fields"] | {"emails": ["info@acmewidgets.example"]})
    assert c.decided() == "review"


def test_bulk_approve_says_which_ones_the_file_leaves_out(env, crm):
    crm(BOB, "81001,FALSE,,Robert,Zelinka,Millrace Tool Co,robert.zelinka@millrace.example,330-555-0341,FALSE")
    tara = Card(env, "Tara", "Quill", "Acme Widgets", "info@acmewidgets.example")
    nick = Card(env, "Bob", "Zelinka", "Millrace Tool", "bob@zelinka.example")
    env["ui"].set_meta(nick.id, batch=tara.tag)
    r = (
        env["rev"]
        .post("/api/cards-bulk", json={"ids": [tara.id, nick.id], "status": "approved", "dry_run": True})
        .json()
    )
    assert {x["id"]: x["held"] for x in r["crm_new"]} == {tara.id: True, nick.id: False}
    r = env["rev"].post("/api/cards-bulk", json={"ids": [tara.id, nick.id], "status": "approved"}).json()
    assert r["updated"] == [tara.id, nick.id]
    assert env["ui"].meta(tara.id)["crm_seen"] is None
    dec = tara.view()["decisions"]
    assert dec == {str(tara.id): "review", str(nick.id): "new"}


def test_queue_reason_is_what_the_file_does(env, crm):
    crm(BOB, ANN)
    said = lambda c: " | ".join(x["text"] for x in c.page()["attention"] if x["code"] == "dup_crm")
    tara = Card(env, "Tara", "Quill", "Acme Widgets", "info@acmewidgets.example").by_page()
    assert (
        said(tara)
        == "May already be in MC Trade: Bob Stone. The MC Trade file leaves this card out until you say who it is."
    )
    ann = Card(env, "Ann", "Vale", "Vale Co", "ann@valeco.example").by_page()
    assert said(ann) == "Already in MC Trade: Ann Vale. The MC Trade file leaves this card out."


# ---- 4. a hint on the page is a Check line in the file
def test_a_possible_match_goes_out_with_a_check_line(env, crm):
    crm("81001,FALSE,,Robert,Zelinka,Millrace Tool Co,robert.zelinka@millrace.example,330-555-0341,FALSE")
    c = Card(env, "Bob", "Zelinka", "Millrace Tool", "bob@zelinka.example").by_page()
    v = c.view()
    assert v["decisions"][str(c.id)] == "new" and (v["ready"]["clean"], v["ready"]["to_check"]) == (0, 1)
    assert "May already be in MC Trade: profile 81001" in c.check() and "by choice" not in c.check()
    assert f"Check #{c.id}: May already be in MC Trade: profile 81001" in c.comp("readme.txt")
    # a contact's name in the stored files would outlive a delete on request
    assert "Robert" not in c.comp("extra.csv") + c.comp("readme.txt")
    other = Card(env, "Nia", "Brooks", "Brooks Bakery", "nia@brooks.example").by_page()
    assert other.check() == "" and other.view()["ready"]["clean"] == 1


# ---- 5. a list that can't be read
def test_a_locked_list_stops_the_export_until_it_is_free(env, crm, monkeypatch):
    crm(BOB)
    monkeypatch.setattr(crm_source, "RETRY", 0)
    c = Card(env, "Tara", "Quill", "Acme Widgets", "info@acmewidgets.example").by_page()
    p, real_parse = crm(BOB), crm_source.parse

    def locked(path):
        if path == str(p):
            raise PermissionError("in use by another program")
        return real_parse(path)

    monkeypatch.setattr(crm_source, "parse", locked)
    adm, q = env["adm"], f"status=approved&batch={c.tag}"
    assert crm_source.real_checked() == (None, True)
    for url in (f"/api/export/xlsx?{q}", f"/api/export/xlsx?{q}&preview=1&view=1", f"/api/export/dryrun?{q}"):
        r = adm.get(url)
        assert r.status_code == 409 and "can't be read" in r.json()["detail"], (url, r.text)
    ck = adm.get(f"/api/export/check?{q}").json()
    assert ck["rows"] == 0 and "can't be read" in ck["why"]
    assert adm.get(f"/api/export/summary?{q}").status_code == 409
    sm = adm.get(f"/api/export/summary?{q}&kind=csv").json()  # the page asks this before a contacts list, too
    assert sm["count"] == 1 and "to_check" not in sm and ck["xlsx_only"]
    assert adm.get(f"/api/export/csv?{q}&preview=1").status_code == 200  # a contacts list is not compared with MC Trade
    assert c.page()["dupes"]["crm"] == []  # no practice contacts instead
    info = crm_source.info()
    assert (
        not info["real"]
        and info["unreadable"]
        and "can't be read" in info["source"]
        and "Test data" not in info["source"]
    )
    monkeypatch.setattr(crm_source, "parse", real_parse)  # free again; the file itself did not change
    assert c.decided() == "review" and not crm_source.real_checked()[1]


def test_a_damaged_list_is_not_read_again_for_every_card(crm, monkeypatch):
    p, n = crm(BOB), []
    monkeypatch.setattr(crm_source, "parse", lambda path: n.append(path) or 1 / 0)
    assert [crm_source.real() for _ in range(5)] == [None] * 5 and n == [str(p)]


def test_a_list_that_cannot_be_opened_still_has_a_version(env, crm, monkeypatch):
    crm(BOB)

    def locked(p):
        raise PermissionError("in use")

    from app import admin_files

    monkeypatch.setattr(admin_files, "file_version", locked)
    assert env["ui"].contacts_version() == "unreadable"


def test_the_list_shows_its_year_and_age(env, tmp_path, monkeypatch):
    p = tmp_path / "loader.json"
    monkeypatch.setattr(crm_source, "loader_path", lambda: str(p))
    at = time.mktime((2025, 3, 9, 14, 5, 0, 0, 0, -1))
    p.write_text(json.dumps({"by": "Erin Admin (erin)", "at": at}))
    for days, age in ((0, "today"), (1, "1 day ago"), (430, "430 days ago")):
        monkeypatch.setattr(crm_source.time, "time", lambda d=days: at + d * 86400 + 60)
        assert crm_source.loader() == f"loaded by Erin Admin (erin) on Mar 09, 2025 14:05, {age}"


# ---- 6. organizations and people who left
def test_a_row_without_a_persons_name_is_an_organization(env, crm):
    crm(
        "2001,Organization,Cafe Co,,,,info@cafeco.example,330-555-0100,FALSE",
        "2002,Organization,Cafe Co, , ,,hello@cafeco.example,330-555-0100,FALSE",
        "51,Individual,,Al,Roe,Cafe Co,al@roe.example,330-555-0104,FALSE",
    )
    assert [r["profile_id"] for r in crm_source.real()] == ["51"]
    c = Card(env, "Tara", "Quill", "Cafe Co", "info@cafeco.example").by_page()
    assert c.shown() == [] and c.decided() == "new"


def test_an_inactive_profile_is_to_check(env, crm):
    crm.updates(True)
    crm("506,FALSE,,Paul,Dixon,Tire Co,paul@tire.example,330-555-0306,TRUE")
    c = Card(env, "Paul", "Dixon", "Tire Co", "paul@tire.example")
    assert c.page()["dupes"]["crm"][0]["inactive"]
    c.by_person("update_existing")
    assert c.updates() == ["506"] and "MC Trade profile 506 is marked Inactive" in c.check()
    assert c.view()["ready"]["to_check"] == 1
    report = env["adm"].get(f"/api/export/dryrun?status=approved&batch={c.tag}").text
    assert "TO CHECK (in the UPDATES file)" in report
    assert "TO CHECK (in the new-profiles file)" not in report


# ---- 7. the READ-ME
def test_every_new_last_name_is_in_the_read_me(env, crm):
    """MC Trade can't take an import back, and may match an update on the last name."""
    crm.updates(True)
    names = "Alder Birch Cedar Dogwood Elder Fir Ginkgo Hazel Ivy Juniper Kapok Larch".split()
    crm(*(f"{600 + i},FALSE,,{n},Vale,{n} Co,{n}@{n}co.example,330-555-06{i:02d},FALSE" for i, n in enumerate(names)))
    cs = [Card(env, n, f"{n}son", f"{n} Co", f"{n}@{n}co.example") for n in names]
    for c in cs:
        env["ui"].set_meta(c.id, batch=cs[0].tag)
        c.by_person("update_existing")
    assert len(cs[0].updates()) == 12
    readme = cs[0].comp("readme.txt")
    for i, c in enumerate(cs):
        assert (
            f"Check #{c.id}: Changes the last name in MC Trade profile {600 + i} from Vale to {names[i]}son" in readme
        )
    assert "can't overwrite a member's real date" not in readme and "MemberSince" in readme


@pytest.mark.parametrize("on_card, in_mctrade", [("carl.jr@hoyt.example", ""), ("", "carl@hoyt.example"), ("", "")])
def test_an_update_that_rests_on_name_and_phone_is_to_check(env, crm, on_card, in_mctrade):
    """The son with his father's name, on the firm's one phone line."""
    crm.updates(True)
    crm(f"504,FALSE,,Carl,Hoyt,Hoyt Roofing,{in_mctrade},330-555-0304,FALSE")
    c = Card(env, "Carl", "Hoyt", "Hoyt Roofing", on_card, "330-555-0304").by_person("update_existing")
    assert c.updates() == ["504"]
    assert "Matched MC Trade profile 504 by name and phone only" in c.check()


def test_a_right_update_has_no_check(env, crm):
    crm.updates(True)
    crm(ANN)
    c = Card(env, "Ann", "Vale", "Vale Co", "ann@valeco.example", "330-555-0303").by_person("update_existing")
    assert c.updates() == ["503"] and c.check() == ""


# ---- the database
def test_a_choice_from_an_older_database_names_no_contact(db, monkeypatch):  # noqa: F811
    from app import ui

    ui.set_meta(1, crm_action="update_existing", crm_seen='["501"]')
    _sql(db, "ALTER TABLE card_meta DROP COLUMN crm_seen")
    _sql(db, "PRAGMA user_version=2")
    _restart(monkeypatch)
    m = ui.meta(1)
    assert m["crm_action"] == "update_existing" and m["crm_seen"] is None
