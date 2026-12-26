"""Finding a card in the review queue: the search the server does for "All batches" (GET /api/cards?q=…), the text it sends for the
search inside one batch, the filter "Not in an MC Trade file yet", what Undo says, and what the server log keeps of a search."""

import logging
from test_app import mk


def _card(env, batch, **f):
    cid = mk(env["ui"], env["store"], **f)
    env["ui"].set_meta(cid, batch=batch, batch_label=batch, filename=f.get("file", ""))
    return cid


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
