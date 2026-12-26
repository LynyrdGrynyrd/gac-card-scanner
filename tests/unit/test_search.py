"""Finding a card in the review queue: the search the server does for "All batches" (GET /api/cards?q=…), the text it sends for the
search inside one batch, the filter "Not in an MC Trade file yet", what Undo says, and what the server log keeps of a search."""

import logging, time
import pytest
from test_app import mk, sent


def _card(env, batch, **f):
    cid = mk(env["ui"], env["store"], **f)
    env["ui"].set_meta(cid, batch=batch, batch_label=batch, filename=f.get("file", ""))
    return cid


def _found(env, q, who="adm", **more):
    r = env[who].get("/api/cards", params={"q": q, "limit": 500, **more})
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()]


def test_a_card_that_is_not_on_the_first_page_is_found(env):
    old = _card(env, "srch-old", first_name="Wilhelmina", last_name="Farback", emails=["w@farback.example"])
    for i in range(3):
        _card(env, "srch-new", first_name="Newer", last_name=f"Page{'abc'[i]}", emails=[f"n{i}@newer.example"])
    r = env["adm"].get("/api/cards", params={"q": "farback", "limit": 2, "offset": 0})
    assert [c["id"] for c in r.json()] == [old] and r.headers["X-Total"] == "1"


@pytest.fixture(scope="module")
def zelma(env):
    ui, st = env["ui"], env["store"]
    cid = _card(
        env,
        "srch-z",
        first_name="Jürgen",
        last_name="O’Quillfeather-Smythe",
        credentials="PhD",
        title="Extrusion Planner",
        department="Tooling Wing",
        company="Müllerhaus GmbH",
        emails=["jq@mullerhaus.example", "home.jq@quillpost.example"],
        phones=[{"type": "work", "number": "(330) 555-7391 x204"}, {"type": "mobile", "number": "+44 20 7946 0991"}],
        website="www.mullerhaus.example",
        address="77 Dovetail Row, Akron, OH 44308",
        social=["linkedin.com/in/jquillf"],
        file="IMG_7741.JPG",
    )
    st.update(cid, status="pending", note="Asked for a gasket quote")
    _card(env, "srch-z", first_name="Somebody", last_name="Else", company="Other Place", emails=["s@elsewhere.example"])
    return cid


TYPED = [
    "Jurgen",
    "jürgen MÜLLERHAUS",
    "muller o'quill",
    "OQuillfeather",
    "Smythe  Jürgen",
    "Quillfeather Smythe",
    "extrusion",
    "tooling",
    "gasket quote",
    "home.jq@quillpost.example",
    "@quillpost",
    "330-555-7391",
    "(330) 555-7391",
    "+1 330 555 7391",
    "+13305557391",
    "3305557391",
    "5557391",
    "7946 0991",
    "(330) 555-7391 x204",
    "330.555.7391 ext. 204",
    "330-555-7391x204",
    "img_7741",
    "dovetail",
    "jquillf",
    "www.mullerhaus.example",
]


@pytest.mark.parametrize("q", TYPED)
def test_a_card_is_found_by_anything_on_it(env, zelma, q):
    assert _found(env, q, batch="srch-z") == [zelma]


def test_a_phone_is_found_as_the_card_has_it(env):
    """The extension is part of the number people read off the card or copy from the app."""
    ways = ["(330) 555-7364 x204", "330.555.7364 ext. 204", "330-555-7364 Ext 204", "+1 330 555 7364 extension 204"]
    ids = [
        _card(env, "srch-ext", first_name="Extie", last_name=f"Line{x}", phones=[{"type": "work", "number": n}])
        for x, n in zip("abcd", ways)
    ]
    for q in [*ways[:3], "330-555-7364", "+13305557364", "x204", "ext 204"]:
        assert _found(env, q, batch="srch-ext") == ids[::-1], q
    assert _found(env, "330-555-7364 x205", batch="srch-ext") == []


def test_an_accent_typed_as_an_apostrophe_is_one(env):
    ids = [_card(env, "srch-ap", first_name="Nell", last_name=n) for n in ("O’Brackenby", "O´Brackenby")]
    for q in ("O'Brackenby", "O´Brackenby", "o`brackenby", "obrackenby"):
        assert _found(env, q, batch="srch-ap") == ids[::-1], q


def test_every_word_must_be_on_the_card(env, zelma):
    assert zelma not in _found(env, "Jürgen gasket sprocket")
    assert zelma not in _found(env, "330-555-7392")


def test_a_number_finds_that_card(env, zelma):
    assert zelma in _found(env, str(zelma)) and zelma in _found(env, f"# {zelma}")
    assert _found(env, f"#{zelma}") == [zelma]  # with # only the card itself, not a phone with these digits
    assert _found(env, "#") == _found(env, "")  # half typed: no search yet


def test_search_stays_within_what_a_reviewer_may_see(env):
    ui = env["ui"]
    cid = _card(env, "srch-other", first_name="Secluded", last_name="Person", by="XX")
    with ui.db() as c:
        c.execute("INSERT OR REPLACE INTO batch_owners(batch,user_id,ts) VALUES('srch-other',0,?)", (time.time(),))
    assert _found(env, "secluded") == [cid] and _found(env, "secluded", "rev") == []


def test_one_batch_gets_the_searchable_text(env, zelma):
    """Inside one batch the page has every card and searches by itself, in the text the server's own search uses."""
    (c,) = [c for c in env["adm"].get("/api/cards?batch=srch-z").json() if c["id"] == zelma]
    assert "oquillfeathersmythe" in c["search"] and "13305557391" in c["search"] and "gasket" in c["search"]


def test_a_csv_does_not_count_as_an_mc_trade_file(env):
    """The filter said "exported" after a CSV, while the export page still had the card as new to import."""
    ui = env["ui"]
    new, csv, imported, edited = (_card(env, "srch-nx", first_name=f"File{x}", last_name="Kept") for x in "abcd")
    ui.set_meta(csv, exported=time.time())
    sent(ui, imported, edited)
    ui.set_meta(edited, reexport=time.time())
    got = {c["id"]: c["in_mctrade_file"] for c in env["adm"].get("/api/cards?batch=srch-nx").json()}
    assert got == {new: False, csv: False, imported: True, edited: False}


def _undo_after(env, first, later):
    ui, st = env["ui"], env["store"]
    cid = _card(env, "srch-undo", first_name="Una", last_name="Doe", title="Clerk")
    ui.db().execute("UPDATE actions SET undone=1 WHERE undone IS NULL")
    ui.db().commit()
    assert env["rev"].post(f"/api/cards/{cid}", json=first).status_code == 200
    aid = ui.db().execute("SELECT MAX(id) FROM actions").fetchone()[0]
    assert env["adm"].post(f"/api/cards/{cid}", json=later).status_code == 200
    r = env["rev"].post("/api/undo", json={"id": aid, "batch": "srch-undo"})
    assert r.status_code == 200, r.text
    return cid, r.json()


def test_undo_names_the_fields_people_see(env):
    cid, r = _undo_after(
        env,
        {"fields": {"title": "Head Clerk", "company": "Doe Works"}},
        {"fields": {"title": "Chief Clerk"}},
    )
    assert r["notice"] == f"Some values were changed after that action, so they were kept: #{cid}: Job title"
    assert env["store"].get(cid)["fields"]["title"] == "Chief Clerk"


def test_undo_says_nothing_about_its_own_bookkeeping(env):
    """Another field was corrected in between: nothing a person knows was kept, so there is nothing to say."""
    cid, r = _undo_after(env, {"fields": {"title": "Head Clerk"}}, {"fields": {"website": "una-doe.example"}})
    assert any(k.startswith("meta:") for k in r["kept_later_changes"][str(cid)])  # the card's history has it all
    assert "notice" not in r
    assert env["store"].get(cid)["fields"]["title"] == "Clerk"


def test_the_server_log_has_no_search_text(env):
    """uvicorn writes the whole address of every request; a search is a person's name. That the running server uses this is
    checked in tests/e2e/test_search.py: starting and stopping the app in here would stop reading for the tests after it."""
    from app.main import _log_no_query
    from uvicorn.logging import AccessFormatter

    line = AccessFormatter('%(client_addr)s "%(request_line)s" %(status_code)s', use_colors=False)
    for url in ("/api/cards?q=Quillfeather", "/api/admin/audit?q=Quillfeather&x=1", "/health"):
        args = ("127.0.0.1:5", "GET", url, "1.1", 200)  # what uvicorn logs, see its protocols/http
        rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
        assert _log_no_query(rec)
        assert f'"GET {url.split("?")[0]} HTTP/1.1"' in line.format(rec)
