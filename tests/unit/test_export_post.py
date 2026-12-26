"""A real export marks cards as sent, so opening a link must not start one: it is a POST, and GET only gives previews."""

import pytest
from fastapi.testclient import TestClient
from test_app import mk


@pytest.fixture
def batch(env, request):
    """(batch, card number, the query of the Export page with its sign-off codes)"""
    kind, b = request.param, f"xp-{request.param}"
    cid = mk(env["ui"], env["store"], first_name="Paula", last_name=f"Post{kind}", emails=[f"paula@{b}.example.com"])
    env["ui"].set_meta(cid, batch=b, batch_label=b)
    env["store"].update(cid, status="approved", reviewer="AA", note="")
    q = {"status": "approved_new", "batch": b}
    seen = env["adm"].get("/api/export/check", params=q).json()["versions"]
    return kind, cid, q | {"seen_" + k: v for k, v in seen.items()}


def _marked(env, cid):
    n = env["ui"].db().execute("SELECT COUNT(*) FROM exports WHERE card_ids LIKE ?", (f"%{cid}%",)).fetchone()[0]
    return bool((env["ui"].meta(cid) or {}).get("exported")), n


@pytest.mark.parametrize("batch", ["csv", "vcf", "xlsx"], indirect=True)
def test_a_link_never_starts_a_real_export(env, batch):
    kind, cid, q = batch
    adm = env["adm"]
    # the address of a page that was opened before the update, codes included (the tests' own client would send a POST)
    r = TestClient.request(adm, "GET", f"/api/export/{kind}", params=q)
    assert r.status_code == 405 and r.json()["error"] == "Nothing was exported: reload the page, then export again."
    assert _marked(env, cid) == (False, 0)
    r = TestClient.request(adm, "GET", f"/api/export/{kind}", params=q | {"preview": 1})
    assert r.status_code == 200 and r.headers["X-Preview"] == "1" and _marked(env, cid) == (False, 0)
    r = TestClient.request(
        adm,
        "POST",
        f"/api/export/{kind}",
        params=q,
        headers={"Origin": "http://testserver", "X-CSRF-Token": adm.cookies.get("gac_csrf")},
    )
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    assert _marked(env, cid) == (True, 1)


@pytest.mark.parametrize("batch", ["csv"], indirect=True)
def test_another_page_can_not_send_it_either(env, batch):
    kind, cid, q = batch
    q = {"status": "approved", "batch": q["batch"], **{k: v for k, v in q.items() if k.startswith("seen_")}}
    before = _marked(env, cid)
    for h in ({"Origin": "http://elsewhere.example"}, {"Origin": "http://testserver", "X-CSRF-Token": "guessed"}, {}):
        r = TestClient.request(env["adm"], "POST", f"/api/export/{kind}", params=q, headers=h)
        assert r.status_code == 403, h
    assert _marked(env, cid) == before


def test_unknown_kinds_are_still_unknown(env):
    for m in ("GET", "POST"):
        assert env["adm"].request(m, "/api/export/doc", params={"_nov": 1}).status_code == 404
