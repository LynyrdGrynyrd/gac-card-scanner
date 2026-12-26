"""Public demo mode (GAC_DEMO=1): banner, shared login, caps, preview-only exports, wipe + re-seed, no visitor audit.
Runs against its own temporary DB and data folders so it never touches the other tests' state or data/."""

import asyncio, io, os, time, pytest
from conftest import Client


@pytest.fixture()
def folder(tmp_path, monkeypatch):
    """An empty data folder of its own, demo off."""
    from app import store, ui, demo as D

    monkeypatch.delenv("GAC_DEMO", raising=False)
    monkeypatch.setattr(D, "_loop", lambda: None)

    monkeypatch.setattr(store, "DB", str(tmp_path / "demo.db"))
    for k in ("UP", "EXP", "THUMBS", "INBOX", "DONE"):
        d = tmp_path / k
        d.mkdir()
        monkeypatch.setattr(ui, k, str(d))
    return tmp_path


@pytest.fixture()
def demo(folder, monkeypatch):
    from app import store, ui, demo as D, main

    monkeypatch.setenv("GAC_DEMO", "1")
    monkeypatch.setenv("GAC_DEMO_MAX_MB", "1")
    monkeypatch.setenv("GAC_DEMO_MAX_CARDS", "14")
    monkeypatch.setenv("GAC_DEMO_SEED", "12")
    from app import auth

    auth.set_setting("corrections_enabled", "0")
    D.ensure_user()
    n = D.wipe()
    c = Client(main.app)
    r = c.post("/api/auth/login", json={"username": D.user(), "password": D.password()})
    assert r.status_code == 200, r.text
    return {"c": c, "D": D, "n": n, "ui": ui, "store": store, "tmp": folder, "main": main}


def test_seeded_synthetic_cards_only(demo):
    assert demo["n"] == 12
    cards = demo["store"].all_()
    assert len(cards) == 12 and all(c["engine"] == "demo-seed" for c in cards)
    assert all("555" in "".join(p["number"] for p in c["fields"]["phones"]) for c in cards if c["fields"].get("phones"))
    assert len(os.listdir(demo["ui"].UP)) == 12


def test_banner_and_shared_login_shown(demo):
    anon = Client(demo["main"].app)
    lp = anon.get("/login").text
    assert "Public demo" in lp and demo["D"].user() in lp and demo["D"].password() in lp
    assert "Public demo" in demo["c"].get("/ui").text
    assert anon.get("/api/demo").json()["demo"] is True


def test_admin_setup_and_password_change_refused(demo):
    c = demo["c"]
    assert c.post("/api/me/password", json={"old": demo["D"].password(), "new": "x" * 20}).status_code == 403
    assert (
        c.post("/api/admin/users", json={"username": "evil", "display": "E", "password": "p" * 12}).status_code == 403
    )
    assert c.post("/api/auth/setup", json={"username": "x", "display": "x", "password": "p" * 12}).status_code == 403
    assert c.get("/api/me").json()["role"] == "reviewer"


def test_upload_size_and_count_caps(demo):
    c = demo["c"]
    big = b"\xff\xd8" + b"0" * (1024 * 1024 + 10)
    r = c.post("/api/jobs", files={"image": ("big.jpg", io.BytesIO(big), "image/jpeg")})
    assert r.status_code == 413
    for i in range(2):
        demo["store"].add("t", "", {"first_name": "Filler"}, "")
    small = open(os.path.join(os.path.dirname(__file__), "..", "cards", "card1_left.jpg"), "rb").read()
    r = c.post("/api/jobs", files={"image": ("c.jpg", io.BytesIO(small), "image/jpeg")})
    assert r.status_code == 429, r.text


def test_exports_are_preview_only(demo):
    c = demo["c"]
    ui = demo["ui"]
    st = demo["store"]
    card = st.all_()[0]
    cid = card["id"]
    st.update(cid, status="approved", reviewer="DEMO")
    b = (ui.meta(cid) or {}).get("batch") or "__none__"  # since r15 a reviewer exports/previews one batch at a time
    for kind in ("xlsx", "csv"):
        r = c.get(f"/api/export/{kind}?status=approved&batch={b}")
        assert r.status_code == 200, r.text
        assert r.headers.get("X-Preview") == "1" and "PREVIEW-" in r.headers["Content-Disposition"]
    assert os.listdir(ui.EXP) == []
    assert ui.db().execute("SELECT COUNT(*) FROM exports").fetchone()[0] == 0
    assert not (ui.meta(cid) or {}).get("exported")


def test_no_visitor_ip_recorded(demo):
    from app import auth

    rows = (
        auth.db().execute("SELECT ip FROM auth_log").fetchall()
        + auth.db().execute("SELECT ip FROM sessions").fetchall()
    )
    assert rows and all(not r[0] for r in rows)
    assert auth.get_setting("corrections_enabled") == "0"


def test_wipe_removes_uploads_and_reseeds(demo):
    D, st, ui = demo["D"], demo["store"], demo["ui"]
    open(os.path.join(ui.UP, "visitor.jpg"), "wb").write(b"x")
    st.add("t", "", {"first_name": "Visitor"}, "visitor.jpg")
    open(os.path.join(ui.EXP, "x.csv"), "w").write("x")
    assert "Visitor" in repr(ui._active()) and "Visitor" in repr(ui._ROWS["data"])
    assert D.wipe() == 12
    assert "Visitor" not in repr(ui._ROWS["data"]), "nor a copy in memory"
    assert not any(c["fields"].get("first_name") == "Visitor" for c in st.all_())
    assert "visitor.jpg" not in os.listdir(ui.UP) and os.listdir(ui.EXP) == []
    assert len(st.all_()) == 12


def test_demo_off_by_default(monkeypatch):
    from app import demo as D

    monkeypatch.delenv("GAC_DEMO", raising=False)
    assert not D.enabled()


def test_cap_counts_every_card_of_one_photo(demo, monkeypatch):
    """One photo or PDF page with many cards used to get past the cap: it was asked once per file, not per card."""
    import random
    from PIL import Image

    ui, D = demo["ui"], demo["D"]
    monkeypatch.setattr(ui, "_line_up", lambda *a: None)  # they stay in line
    room = D.capacity_left()
    got = []
    for i in range(room + 3):
        b = io.BytesIO()
        Image.frombytes("L", (60, 34), random.Random(i).randbytes(60 * 34)).resize((600, 340)).save(b, "PNG")
        got.append(ui._enqueue_one(b.getvalue(), f"c{i}.png", "auto", "demo-many", "", "", "DEMO", None))
    try:
        assert room > 0 and [isinstance(r, dict) for r in got] == [True] * room + [False] * 3
        assert got[-1].status_code == 429 and D.capacity_left() == 0
    finally:
        ui.JOBS.clear()


# ---------------------------------------------------------------- the demo and a folder in use
def _users():
    from app import auth

    return {u["username"]: (u["role"], u["active"], u["must_change"]) for u in auth.list_users()}


def _sign_in(username, password):
    from app import main

    return (
        Client(main.app).post("/api/auth/login", json={"username": username, "password": password}).status_code == 200
    )


def _start_serving(monkeypatch):
    """What serving does first (main._lifespan), up to the start of the AI helper. True: it got that far."""
    from app import main

    class Reached(Exception):
        pass

    def stop():
        raise Reached

    monkeypatch.setattr(main, "_ai_banner", lambda: None)
    monkeypatch.setattr(main._aih, "autostart", stop)
    try:
        asyncio.run(main._lifespan(main.app).__aenter__())
    except Reached:
        return True


def test_the_demo_leaves_a_scanner_in_use_alone(folder, monkeypatch):
    """Trying the demo in the normal data folder deleted every card, photo and export at once."""
    from app import auth, store, ui, demo as D

    auth.create_user("erin", "Erin Example", "her-own-password", "admin")
    auth.set_setting("corrections_enabled", "1")
    cid = store.add("t", "", {"first_name": "Riley"}, "card.jpg")
    for d in (ui.UP, ui.EXP):
        with open(os.path.join(d, "card.jpg"), "w") as fh:
            fh.write("x")
    monkeypatch.setenv("GAC_DEMO", "1")
    with pytest.raises(D.FolderInUse, match="GAC_DATA_DIR"):
        _start_serving(monkeypatch)
    assert [c["id"] for c in store.all_()] == [cid]
    assert os.listdir(ui.UP) == os.listdir(ui.EXP) == ["card.jpg"]
    assert list(_users()) == ["erin"] and auth.get_setting("corrections_enabled") == "1"


def test_an_own_account_with_the_name_of_the_demo_login_counts_as_in_use(folder, monkeypatch):
    from app import auth, demo as D

    auth.create_user("demo", "Dana Emory", "her-own-password", "admin")
    monkeypatch.setenv("GAC_DEMO", "1")
    with pytest.raises(D.FolderInUse):
        D.start()
    assert _sign_in("demo", "her-own-password")


def test_the_demo_starts_in_an_empty_folder_and_again_in_its_own(folder, monkeypatch):
    from app import store, demo as D

    monkeypatch.setenv("GAC_DEMO", "1")
    for _ in range(2):
        assert _start_serving(monkeypatch)
        assert len(store.all_()) == 12 and _sign_in(D.user(), D.password())


def test_a_normal_start_switches_the_published_login_off(folder, monkeypatch):
    """A folder in which the demo once ran kept the login that stands in the guide, for as long as it was used."""
    from app import auth, demo as D

    auth.create_user("erin", "Erin Example", "her-own-password", "admin")
    D.ensure_user()
    assert _sign_in("demo", D.password())
    assert _start_serving(monkeypatch)
    assert not _sign_in("demo", D.password()) and _sign_in("erin", "her-own-password")
    assert _users()["demo"][1] == 0
    c = auth.db()
    uid = c.execute("SELECT id FROM users WHERE username='demo'").fetchone()[0]
    assert not c.execute("SELECT 1 FROM sessions WHERE user_id=?", (uid,)).fetchone(), "and whoever used it is out"
    assert c.execute("SELECT 1 FROM auth_log WHERE username='demo' AND event LIKE '%demo password%'").fetchone()


def test_a_folder_only_the_demo_used_starts_with_the_first_setup(folder, monkeypatch):
    """Switched off as the only account, it would leave a sign-in page and nobody who can sign in."""
    from app import auth, demo as D

    D.ensure_user()
    assert _start_serving(monkeypatch)
    assert auth.user_count() == 0


def test_a_normal_start_leaves_other_accounts_alone(folder, monkeypatch):
    from app import auth, demo as D

    auth.create_user("demo", "Dana Emory", "her-own-password", "reviewer")  # the name alone is no reason
    auth.create_user("erin", "Erin Example", D.password(), "admin")
    before = _users()
    assert _start_serving(monkeypatch)
    assert _users() == before and _sign_in("demo", "her-own-password")


def test_the_only_admin_is_not_locked_out(folder, monkeypatch):
    """Somebody typed the login from the guide into the first setup: they are asked for a new password instead."""
    from app import auth, demo as D, main

    auth.create_user("demo", "Dana Emory", D.password(), "admin")
    auth.create_user("rae", "Rae Example", "her-own-password", "reviewer")
    assert _start_serving(monkeypatch)
    assert _users()["demo"] == ("admin", 1, 1)
    c = Client(main.app)
    assert c.post("/api/auth/login", json={"username": "demo", "password": D.password()}).status_code == 200
    assert c.get("/api/admin/users").json()["need"] == "change_password"  # it stands in the guide
    assert c.post("/api/me/password", json={"old": D.password(), "new": "her-own-password"}).status_code == 200
    assert c.get("/api/admin/users").status_code == 200
    assert _start_serving(monkeypatch) and _users()["demo"] == ("admin", 1, 0)
