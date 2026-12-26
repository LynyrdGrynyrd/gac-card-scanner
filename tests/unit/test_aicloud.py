"""AICLOUD (2026-11-20): an admin can send card photos to a cloud model instead of the local one. OFF by default; nothing leaves
the computer unless an admin switches it on with the consent tick and a key. A stand-in HTTP server on 127.0.0.1 plays the
provider: no test ever calls a real service. Cards are the generated test cards."""

import base64, io, json, os, queue, sqlite3, stat, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CARD1 = os.path.join(ROOT, "tests", "cards", "card1_left.jpg")
KEY = "sk-test-0123456789abcdef"
RAW = "RAW-PROVIDER-TEXT"
ANS = {
    "first_name": "Maria",
    "last_name": "Delgado",
    "title": "Vice President, Commercial Lending",
    "company": "Summit Valley Bank",
    "department": "",
    "emails": ["mdelgado@summitvalleybank.com"],
    "phones": [],
    "website": "www.summitvalleybank.com",
    "address": "200 S Main St, Suite 400, Akron, OH 44308",
}


class Stub(BaseHTTPRequestHandler):
    log = []
    status = 200
    limit = None  # (how many reads it allows, the status after that, more headers, the answer's text)
    raw = None  # log: every request that reaches the "provider": (path, headers, body); raw: a 200 answer sent as is

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.log.append((self.path, dict(self.headers), body))
        if Stub.limit and len(self.log) > Stub.limit[0]:
            _, code, headers, text = Stub.limit
            self.send_response(code)
            for k, v in (headers | {"Content-Length": str(len(text))}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(text.encode())
            return
        if Stub.raw is not None and Stub.status == 200:
            self.send_response(200)
            self.send_header("Content-Length", str(len(Stub.raw)))
            self.end_headers()
            self.wfile.write(Stub.raw)
            return
        out = json.dumps(
            {"choices": [{"message": {"content": json.dumps(ANS)}}]}
            if Stub.status == 200
            else {"error": RAW + " " + KEY}
        ).encode()
        self.send_response(Stub.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):  # the local server's /health
        self.log.append((self.path, dict(self.headers), b""))
        out = b'{"status": "ok"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


class Other(Stub):
    log = []  # a second server that must never receive anything (a redirect target, a proxy)


class Redirect(BaseHTTPRequestHandler):
    target = ""

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(302)
        self.send_header("Location", Redirect.target + "/chat/completions")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST


def _serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.fixture(scope="module")
def provider():
    srv, url = _serve(Stub)
    yield url
    srv.shutdown()


@pytest.fixture(scope="module")
def other():
    srv, url = _serve(Other)
    yield url
    srv.shutdown()


@pytest.fixture(scope="module")
def redirector(other):
    srv, url = _serve(Redirect)
    Redirect.target = other
    yield url
    srv.shutdown()


@pytest.fixture(autouse=True)
def reset(env, monkeypatch):
    from app import auth, cloud
    import urllib.request as ur

    real = ur.OpenerDirector.open

    def only_here(
        self, req, *a, **k
    ):  # a test can never reach a real service (every urlopen and every opener goes through here)
        url = req if isinstance(req, str) else req.full_url
        assert url.startswith("http://127.0.0.1"), "a test tried to call " + url
        return real(self, req, *a, **k)

    monkeypatch.setattr(ur.OpenerDirector, "open", only_here)
    Stub.log.clear()
    Other.log.clear()
    Stub.status = 200
    Stub.raw = Stub.limit = None
    yield
    for k, v in (
        ("read_source", "local"),
        ("cloud_base_url", cloud.DEFAULT_BASE),
        ("cloud_model", cloud.DEFAULT_MODEL),
    ):
        auth.set_setting(k, v)
    cloud.clear_key()


def turn_on(base, key=KEY, model="gemini-3.8-flash"):
    """Cloud on the way the Settings page does it (consent ticked, key typed)."""
    from app import auth, cloud

    auth.set_setting("read_source", "cloud")
    auth.set_setting("cloud_base_url", base)
    auth.set_setting("cloud_model", model)
    if key:
        cloud.set_key(key)


def save(adm, **kw):
    cur = adm.get("/api/admin/settings").json()
    return adm.post("/api/admin/settings", json=kw | {"_seen": {k: v for k, v in cur.items() if not k.startswith("_")}})


def audit_text(adm):
    return json.dumps(adm.get("/api/admin/audit").json())


def test_off_by_default_and_cloud_off_is_the_local_request(env, provider, monkeypatch):
    from app import auth, cloud, vlm

    s = env["adm"].get("/api/admin/settings").json()
    assert (
        s["read_source"] == "local"
        and s["cloud_key_set"] is False
        and s["cloud_base_url"].startswith("https://generativelanguage.googleapis.com")
        and s["cloud_model"] == "gemini-3.8-flash"
    )
    assert not cloud.active() and not cloud.selected()
    auth.set_setting("cloud_base_url", provider)
    cloud.set_key(KEY)  # everything for the cloud is in place, but the source is "local"
    monkeypatch.setattr(vlm, "URL", provider + "/llama")  # a stand-in for llama-server
    out = vlm.extract(open(CARD1, "rb").read(), "OCR TEXT")
    path, hdr, raw = Stub.log[-1]
    body = json.loads(raw)
    assert (
        out["first_name"] == "Maria" and path == "/llama/v1/chat/completions" and len(Stub.log) == 1
    )  # one request, to the local address
    assert (
        body["cache_prompt"] is True
        and "model" not in body
        and "reasoning_effort" not in body
        and body["max_tokens"] == vlm.MAX_TOKENS
    )
    assert "Authorization" not in hdr and KEY not in json.dumps(hdr)  # the cloud key is not sent to the local server
    assert (
        vlm.available() is True and Stub.log[-1][0] == "/llama/health" and KEY not in json.dumps(Stub.log[-1][1])
    )  # "available" asks the local server, not the cloud


def test_only_an_admin_can_change_the_cloud_settings(env, provider):
    from app import auth

    r = env["rev"].post(
        "/api/admin/settings", json={"read_source": "cloud", "cloud_consent": True, "cloud_api_key": KEY, "_seen": {}}
    )
    assert r.status_code == 403 and auth.get_setting("read_source") == "local"
    from app import cloud

    assert cloud.key_state() == "none" and env["rev"].get("/api/admin/settings").status_code == 403


def test_cloud_needs_the_consent_tick(env, provider):
    from app import auth, cloud

    adm = env["adm"]
    r = save(
        adm, read_source="cloud", cloud_base_url=provider, cloud_model="gemini-3.8-flash", cloud_api_key=KEY
    )  # no tick
    assert (
        r.status_code == 422
        and r.json()["need"] == "cloud_consent"
        and auth.get_setting("read_source") == "local"
        and cloud.key_state() == "none"
        and not Stub.log
    )
    r = save(
        adm,
        read_source="cloud",
        cloud_base_url=provider,
        cloud_model="gemini-3.8-flash",
        cloud_api_key=KEY,
        cloud_consent=False,
    )
    assert r.status_code == 422
    r = save(
        adm,
        read_source="cloud",
        cloud_base_url=provider,
        cloud_model="gemini-3.8-flash",
        cloud_api_key=KEY,
        cloud_consent="true",
    )
    assert r.status_code == 422  # a real true only
    assert auth.get_setting("read_source") == "local"
    r = save(
        adm,
        read_source="cloud",
        cloud_base_url=provider,
        cloud_model="gemini-3.8-flash",
        cloud_api_key=KEY,
        cloud_consent=True,
    )
    assert r.status_code == 200, r.text
    assert auth.get_setting("read_source") == "cloud" and cloud.active()
    a = audit_text(adm)
    assert (
        "Where cards are read: On this computer" in a
        and "Cloud service" in a
        and "cloud reading switched ON" in a
        and "API key set" in a
        and KEY not in a
    )
    # pointing the service at another address needs the tick again; the same address does not
    r = save(adm, cloud_base_url=provider + "/v2")
    assert (
        r.status_code == 422 and r.json()["need"] == "cloud_consent" and auth.get_setting("cloud_base_url") == provider
    )
    assert save(adm, cloud_base_url=provider + "/v2", cloud_consent=True).status_code == 200
    assert save(adm, read_source="local").status_code == 200 and not cloud.active()  # off needs no tick
    assert "On this computer" in audit_text(adm)


def test_the_key_is_never_returned_logged_or_shown(env, provider, capsys):
    from app import auth, cloud, vlm

    adm = env["adm"]
    r = save(
        adm,
        read_source="cloud",
        cloud_base_url=provider,
        cloud_model="gemini-3.8-flash",
        cloud_api_key=KEY,
        cloud_consent=True,
    )
    texts = [
        r.text,
        adm.get("/api/admin/settings").text,
        env["rev"].get("/api/ai/status").text,
        adm.get("/api/ai/status").text,
        audit_text(adm),
    ]
    with auth.db() as c:
        texts.append(
            json.dumps(
                [list(x) for x in c.execute("SELECT * FROM auth_log")]
                + [list(x) for x in c.execute("SELECT * FROM settings")]
            )
        )
    assert all(KEY not in t for t in texts)
    assert (
        adm.get("/api/admin/settings").json()["cloud_key_set"] is True
        and "cloud_api_key" not in adm.get("/api/admin/settings").json()
    )
    assert open(cloud.KEY_FILE).read() == KEY
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(cloud.KEY_FILE).st_mode) == 0o600  # owner only
    bad = save(adm, cloud_api_key="has space and \n newline")
    assert bad.status_code == 422 and "has space" not in bad.text  # refused, and not echoed
    assert cloud.get_key() == KEY
    # a provider error: calm text, no provider text, no key, nowhere (message, chained exception, console)
    Stub.status = 401
    with pytest.raises(vlm.CloudError) as e:
        vlm.extract(open(CARD1, "rb").read(), "x")
    assert (
        str(e.value) == "cloud service answered HTTP 401" and e.value.__cause__ is None and e.value.__suppress_context__
    )
    out = capsys.readouterr()
    assert KEY not in out.out + out.err and RAW not in out.out + out.err
    assert (
        save(adm, cloud_clear_key=True).status_code == 200
        and cloud.key_state() == "none"
        and not os.path.exists(cloud.KEY_FILE)
    )
    assert "API key removed" in audit_text(adm) and KEY not in audit_text(adm)


def test_failed_check_in_the_ai_run_is_calm(env, provider, capsys):
    from app import vlm

    ui, st = env["ui"], env["store"]
    turn_on(provider)
    Stub.status = 500
    cid, _ = ui.ingest(
        open(CARD1, "rb").read(),
        None,
        ".jpg",
        meta_kw={"batch": "cl", "batch_label": "BATCH-SECRET", "filename": "FILE-SECRET.jpg"},
    )
    ui._ai_run(cid, ["read"])
    m = ui.meta(cid)
    blob = m["ai_detail"] + capsys.readouterr().out
    assert (
        m["ai_status"] in ("failed", "busy")
        and RAW not in blob
        and KEY not in blob
        and "HTTP 500" not in m["ai_detail"]
    )


def test_the_cloud_request_carries_only_the_image_the_text_and_the_instructions(env, provider):
    from app import vlm

    ui = env["ui"]
    turn_on(provider)
    cid, _ = ui.ingest(
        open(CARD1, "rb").read(),
        None,
        ".jpg",
        meta_kw={"batch": "cl2", "batch_label": "BATCH-SECRET", "filename": "FILE-SECRET.jpg"},
    )
    ui.log(cid, "SECRETREVIEWER", "scanned", None, "pending", {"file": "FILE-SECRET.jpg"})
    ui._ai_run(cid, ["read"])
    reqs = [x for x in Stub.log if x[0] == "/chat/completions"]
    assert reqs
    path, hdr, raw = reqs[0]
    body = json.loads(raw)
    assert hdr["Authorization"] == "Bearer " + KEY and set(body) == {
        "model",
        "messages",
        "temperature",
        "max_tokens",
        "response_format",
        "reasoning_effort",
    }
    assert (
        body["model"] == "gemini-3.8-flash"
        and body["temperature"] == 0
        and body["reasoning_effort"] == "low"
        and body["max_tokens"] >= 2000
        and "cache_prompt" not in body
    )
    assert body["response_format"]["type"] == "json_schema" and body["response_format"]["json_schema"]["strict"] is True
    parts = body["messages"][0]["content"]
    assert [p["type"] for p in parts] == ["image_url", "text"] and parts[0]["image_url"]["url"].startswith(
        "data:image/jpeg;base64,"
    )
    assert (
        "business card photo" in parts[1]["text"].lower() and "given name only" in parts[1]["text"]
    )  # the app's prompt, with the OCR text
    for secret in ("BATCH-SECRET", "FILE-SECRET", "SECRETREVIEWER", "cl2"):
        assert secret not in raw.decode()
    assert vlm.CLOUD_TIMEOUT == 60


def test_available_in_cloud_mode_means_on_and_a_key_with_no_request(env, provider):
    from app import auth, cloud, vlm

    auth.set_setting("read_source", "cloud")
    auth.set_setting("cloud_base_url", provider)
    assert vlm.available() is False and env["ui"].ai_available() is False  # no key yet
    cloud.set_key(KEY)
    assert vlm.available() is True and env["ui"].ai_available() is True
    assert not Stub.log  # never a provider call per card


def test_saving_the_cloud_settings_makes_one_text_only_check(env, provider):
    adm = env["adm"]
    body = dict(
        read_source="cloud",
        cloud_base_url=provider,
        cloud_model="gemini-3.8-flash",
        cloud_api_key=KEY,
        cloud_consent=True,
    )
    r = save(adm, **body).json()
    assert r["cloud_check"]["ok"] is True and r["cloud_check"]["note"].startswith("OK") and len(Stub.log) == 1
    path, hdr, raw = Stub.log[0]
    assert (
        path == "/chat/completions" and "image_url" not in raw.decode() and "business card" not in raw.decode().lower()
    )  # text only
    assert (
        save(adm, cloud_model="gemini-4-hydrogen").json()["cloud_check"]["ok"] and len(Stub.log) == 2
    )  # a changed model is checked again
    assert (
        "cloud_check" not in save(adm, cloud_model="gemini-4-hydrogen").json() and len(Stub.log) == 2
    )  # nothing changed: no request
    Stub.status = 401
    r = save(adm, cloud_model="x-model").json()
    assert (
        r["cloud_check"] == {"ok": False, "note": "The service refused the key."} and r["cloud_model"] == "x-model"
    )  # saved either way
    r = save(adm, cloud_base_url="http://127.0.0.1:1", cloud_consent=True).json()
    assert (
        r["cloud_check"] == {"ok": False, "note": "Could not reach the service."}
        and r["cloud_base_url"] == "http://127.0.0.1:1"
    )
    n = len(Stub.log)
    save(adm, read_source="local")
    assert len(Stub.log) == n  # switching off asks nobody


def test_https_only(env, provider):
    from app import auth, cloud, vlm

    ok = ("https://api.example.com/v1", "https://api.example.com/v1/", "http://127.0.0.1:8081/v1")
    bad = (
        "http://api.example.com/v1",
        "http://localhost:8081/v1",
        "ftp://api.example.com",
        "https://user:pw@api.example.com/v1",
        "https://api.example.com/v1?key=1",
        "https://api.example.com/v1#x",
        "api.example.com",
        "",
    )
    assert all(cloud.safe_base(u) for u in ok) and not any(cloud.safe_base(u) for u in bad)
    for u in bad:
        r = save(env["adm"], read_source="cloud", cloud_base_url=u, cloud_api_key=KEY, cloud_consent=True)
        assert r.status_code == 422, u
    assert auth.get_setting("read_source") == "local" and cloud.key_state() == "none"
    turn_on("http://api.example.com/v1")  # even if a bad address got into the settings, no request is made
    assert not cloud.active() and vlm.available() is False
    with pytest.raises(vlm.CloudError):
        vlm.extract(open(CARD1, "rb").read(), "x")
    assert not Stub.log


def test_never_in_demo_mode(env, provider, monkeypatch):
    from app import cloud, demo, vlm

    monkeypatch.setattr(demo, "enabled", lambda: True)
    r = save(env["adm"], read_source="cloud", cloud_base_url=provider, cloud_api_key=KEY, cloud_consent=True)
    assert r.status_code == 403
    turn_on(provider)  # forced into the settings anyway
    assert not cloud.selected() and not cloud.active()
    monkeypatch.setattr(vlm, "URL", provider + "/llama")
    vlm.extract(open(CARD1, "rb").read(), "x")
    assert [x[0] for x in Stub.log] == ["/llama/v1/chat/completions"]  # the local path, never the cloud one


def test_skip_the_ai_double_check_still_works_with_cloud_on(env, provider):
    ui = env["ui"]
    turn_on(provider)
    jid = "c1c1c1c1c1c1"
    me = (env["rev"].get("/api/me").json().get("user") or {}).get("initials") or "RR"
    ui.JOBS[jid] = {"id": jid, "state": "queued", "file": "x.jpg", "batch": "clsk", "created": time.time(), "who": me}
    ui._run(jid, open(CARD1, "rb").read(), "auto", ".jpg", "clsk", None, "x.jpg", "sha-clsk", me, skip_ai=True)
    cid = ui.JOBS[jid]["card_id"]
    assert ui.meta(cid)["ai_status"] == "skipped" and not Stub.log
    ui.JOBS.pop(jid, None)


def test_only_the_cloud_service_is_asked_for_the_given_name_alone(env, provider, monkeypatch):
    """The local model gets the same words with cloud reading off as before there was a cloud service."""
    from app import vlm

    monkeypatch.setattr(vlm, "URL", provider + "/llama")
    asked = []
    for cloud_on in (False, True):
        if cloud_on:
            turn_on(provider)
        vlm.extract(open(CARD1, "rb").read(), "OCR TEXT")
        asked.append(json.loads(Stub.log[-1][2])["messages"][0]["content"][1]["text"])
    assert "given name" not in asked[0] and asked[1] == asked[0] + vlm.GIVEN_NAME


def test_the_key_file_is_not_in_a_backup(env, tmp_path):
    import sqlite3, tarfile
    from app import backup

    data = tmp_path / "data"
    (data / "cloud").mkdir(parents=True)
    (data / "uploads").mkdir()
    (data / "cloud" / "api-key").write_text(KEY)
    (data / "uploads" / "p.jpg").write_bytes(b"photo")
    db = data / "cards.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE cards(id INTEGER PRIMARY KEY)")
    c.commit()
    c.close()
    t = tarfile.open(backup.make(dest=str(tmp_path / "bk"), data=str(data), db=str(db)))
    assert "data/uploads/p.jpg" in t.getnames() and not [n for n in t.getnames() if "cloud" in n or "api-key" in n]


# ---- outside review round 1 (2026-11-20)
def test_k1_a_redirect_never_hands_the_key_to_another_address(env, provider, other, redirector):
    from app import cloud, vlm

    r = save(
        env["adm"],
        read_source="cloud",
        cloud_base_url=redirector,
        cloud_model="gemini-3.8-flash",
        cloud_api_key=KEY,
        cloud_consent=True,
    ).json()
    assert r["cloud_check"] == {
        "ok": False,
        "note": "The service answered with a redirect. Check the web address.",
    }  # not "OK" from the other host
    with pytest.raises(vlm.CloudError) as e:
        vlm.extract(open(CARD1, "rb").read(), "x")
    assert str(e.value) == "cloud service answered with a redirect" and e.value.kind == "redirect"
    assert Other.log == [] and Stub.log == []  # the second server saw nothing: no request, no Authorization header


def test_k2_loopback_never_goes_through_a_proxy(env, provider, other, monkeypatch):
    from app import vlm

    for k in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.setenv(k, other)  # the "proxy" is another stand-in
    for k in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(k, raising=False)
    turn_on(provider)
    out = vlm.extract(open(CARD1, "rb").read(), "x")
    assert (
        out["first_name"] == "Maria" and len(Stub.log) == 1 and Other.log == []
    )  # straight to the address, the proxy saw nothing


def test_k3_any_new_address_needs_the_tick_and_config_is_one_read(env, provider, monkeypatch):
    from app import auth, cloud

    adm = env["adm"]
    assert auth.get_setting("read_source") == "local"
    r = save(adm, cloud_base_url=provider + "/v9")
    assert (
        r.status_code == 422 and r.json()["need"] == "cloud_consent"
    )  # cloud is OFF: a new address still needs the tick
    assert auth.get_setting("cloud_base_url") != provider + "/v9"
    r = save(adm, read_source="local", cloud_base_url=provider + "/v9", cloud_consent=False)
    assert r.status_code == 422
    assert (
        save(adm, cloud_base_url=provider + "/v9", cloud_consent=True).status_code == 200
        and auth.get_setting("cloud_base_url") == provider + "/v9"
    )
    turn_on(provider)
    monkeypatch.setattr(auth, "get_setting", lambda k: (_ for _ in ()).throw(AssertionError("per-setting read")))
    assert (
        cloud.config() == (provider, "gemini-3.8-flash", KEY) and cloud.selected()
    )  # source, address and model come from one read


def test_k4_the_key_file_goes_first_and_a_failure_saves_nothing(env, provider, monkeypatch):
    from app import auth, cloud

    adm = env["adm"]
    body = dict(
        read_source="cloud",
        cloud_base_url=provider,
        cloud_model="gemini-3.8-flash",
        cloud_api_key=KEY,
        cloud_consent=True,
    )
    audit0 = audit_text(adm)
    real_replace = os.replace
    monkeypatch.setattr(cloud.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    r = save(adm, **body)
    assert r.status_code == 500 and "Nothing was saved" in r.json()["error"] and KEY not in r.text
    assert (
        auth.get_setting("read_source") == "local"
        and cloud.key_state() == "none"
        and not os.path.exists(cloud.KEY_FILE + ".tmp")
        and audit_text(adm) == audit0
        and not Stub.log
    )
    monkeypatch.setattr(cloud.os, "replace", real_replace)
    assert save(adm, **body).status_code == 200 and cloud.key_state() == "set"
    audit1 = audit_text(adm)  # removing: the file operation fails, the key stays and so do the settings
    monkeypatch.setattr(cloud.os, "remove", lambda p: (_ for _ in ()).throw(PermissionError("no")))
    r = save(adm, cloud_clear_key=True, read_source="local")
    assert (
        r.status_code == 500
        and cloud.key_state() == "set"
        and auth.get_setting("read_source") == "cloud"
        and audit_text(adm) == audit1
    )
    monkeypatch.undo()
    cloud.clear_key()
    cloud.clear_key()  # "no key file" is not an error


def test_k5_no_query_or_fragment_not_even_an_empty_one_and_the_audit_names_only_the_host(env, provider):
    from app import auth, cloud

    for u in (
        "https://api.example.com/v1?",
        "https://api.example.com/v1#",
        "https://api.example.com/v1?key=1",
        "https://api.example.com/v1/#x",
        "https://api.example.com?",
    ):
        assert cloud.safe_base(u) is None, u
        assert save(env["adm"], cloud_base_url=u, cloud_consent=True).status_code == 422, u
    assert (
        save(
            env["adm"],
            read_source="cloud",
            cloud_base_url=provider + "/v1/PATHMARK",
            cloud_api_key=KEY,
            cloud_consent=True,
        ).status_code
        == 200
    )
    a = audit_text(env["adm"])
    assert "127.0.0.1" in a and "PATHMARK" not in a and KEY not in a
    assert (
        "must not contain your key"
        in open(os.path.join(ROOT, "app", "static", "ui", "index.html"), encoding="utf-8").read()
    )


@pytest.mark.parametrize("raw", [b'{"hello": 1}', b"not json", b"[1, 2]", b'{"choices": "x"}'])
def test_k6_ok_only_for_a_reply_with_a_choices_list(env, provider, raw):
    Stub.raw = raw
    r = save(
        env["adm"],
        read_source="cloud",
        cloud_base_url=provider,
        cloud_model="gemini-3.8-flash",
        cloud_api_key=KEY,
        cloud_consent=True,
    ).json()
    assert (
        r["cloud_check"] == {"ok": False, "note": "The service answered, but not in the expected format."}
        and r["read_source"] == "cloud"
    )  # saved anyway
    Stub.raw = None
    assert save(env["adm"], cloud_model="gemini-4-hydrogen").json()["cloud_check"]["ok"] is True


# ---- before real use (2026-12): say what is sent and to whom
def test_everyone_is_told_which_service_reads_the_cards_and_nothing_else(env, provider):
    from app import auth, cloud

    nobody = TestClient(env["adm"].app)  # the privacy page is open without signing in

    def told():
        policy = nobody.get("/api/auth/policy").json()
        status = env["rev"].get("/api/ai/status").json()
        assert policy["cloud_service"] == status["cloud_service"]
        assert KEY not in json.dumps([policy, status]) and "PATHMARK" not in json.dumps([policy, status])
        return policy["cloud_service"]

    assert told() is None
    turn_on(provider + "/PATHMARK")
    assert told() == "127.0.0.1"
    auth.set_setting("cloud_base_url", cloud.DEFAULT_BASE)
    assert told() == "Google Gemini (generativelanguage.googleapis.com)"
    cloud.clear_key()
    assert told() is None  # nothing can be sent


def card_in(env, batch):
    c, _ = env["ui"].ingest(open(CARD1, "rb").read(), None, ".jpg", meta_kw={"batch": batch, "filename": "f.jpg"})
    return c


def ai_rows(env, cid):
    return [h for h in env["ui"].history(cid) if h["action"] == "ai_checked"]


def test_the_history_says_which_service_read_the_card_also_after_a_removal(env, provider, monkeypatch):
    from app import vlm

    ui, adm = env["ui"], env["adm"]
    cid = card_in(env, "clh")
    monkeypatch.setattr(vlm, "URL", provider + "/llama")
    ui._ai_run(cid, ["read"])  # on this computer: the row is as it always was
    (local,) = ai_rows(env, cid)
    assert "service" not in local["detail"] and "read by" not in local["text"]
    turn_on(provider)
    ui._ai_run(cid, ["requested"])
    row = ai_rows(env, cid)[-1]
    assert row["detail"]["service"] == "127.0.0.1" and row["text"].endswith("; read by 127.0.0.1")
    assert adm.post(f"/api/admin/cards/{cid}/delete", json={"confirm": cid}).status_code == 200
    a, b = ai_rows(env, cid)
    assert "service" not in a["detail"] and b["detail"]["service"] == "127.0.0.1"
    assert b["text"] == "double-check, sent to 127.0.0.1 [personal details removed on request]"
    assert "Summit" not in json.dumps([a, b]) and "Maria" not in json.dumps([a, b])


def test_a_card_that_was_sent_without_getting_a_reading_says_so_once(env, provider, monkeypatch):
    """The photo has left the computer whatever came back, so a removal request has to go to that service too."""
    from app import vlm

    ui = env["ui"]
    turn_on(provider)
    cid = card_in(env, "clf")
    Stub.status = 500
    ui._ai_run(cid, ["read"])
    ui._ai_run(cid, ["read"])
    (row,) = ai_rows(env, cid)
    assert row["detail"]["service"] == "127.0.0.1"
    assert row["text"] == "double-check: sent to 127.0.0.1, no reading came back"
    Stub.status = 200  # it doesn't keep a later reading from filling in the form
    ui._ai_run(cid, ["read"])
    filled = ai_rows(env, cid)[-1]
    assert filled["detail"]["applied"] is True and filled["detail"]["service"] == "127.0.0.1"
    other = card_in(env, "clf2")
    # (the retry a minute later would put this card into the line of whatever test runs by then)
    monkeypatch.setattr(ui.threading, "Timer", lambda *a: SimpleNamespace(start=lambda: None))
    turn_on("http://127.0.0.1:1")  # nobody there: nothing was sent
    ui._ai_run(other, ["read"])
    monkeypatch.setattr(vlm, "extract", lambda *a, **k: 1 / 0)
    ui._ai_run(other, ["read"])
    assert ai_rows(env, other) == []


@pytest.fixture
def line(env, monkeypatch):
    """An AI line of this test alone: nothing else waits, and the clock moves only when the test (or a pause) says so."""
    from app import vlm

    ui = env["ui"]
    clock = [time.time()]
    monkeypatch.setattr("app.ai_check.time", SimpleNamespace(**(vars(time) | {"time": lambda: clock[0]})))
    monkeypatch.setattr(ui, "AI_Q", queue.PriorityQueue())
    monkeypatch.setattr(ui, "AI_WAIT", {})
    monkeypatch.setattr(ui, "AI_TIMES", [])
    monkeypatch.setattr(ui, "AI_PAUSE", {"until": 0.0, "n": 0})
    monkeypatch.setattr(ui.reader.STOPPING, "wait", lambda s=None: clock.__setitem__(0, clock[0] + (s or 0)))
    monkeypatch.setattr(
        vlm,
        "extract",
        lambda data, text="", **k: (
            vlm._cloud_post({"messages": [{"content": [{"type": "image_url"}, {"type": "text", "text": "x"}]}]})
            and json.loads(json.dumps(ANS))
        ),
    )  # the request without the slow part before it
    scan = ui.scan_limited  # nor the second look at the photo
    monkeypatch.setattr(ui, "scan_limited", lambda *a, **k: None if k.get("vlm_result") else scan(*a, **k))
    return clock


def waiting_cards(env, batch, n):
    ids = [card_in(env, batch) for _ in range(n)]
    for i in ids:
        assert env["ui"].maybe_ai_check(i, waited=True) == "queued"
    return ids


def state(env, ids):
    return [env["ui"].meta(i)["ai_status"] for i in ids]


@pytest.mark.parametrize(
    "code, headers, text, wait",
    [
        (429, {"Retry-After": "20"}, "{}", 20),
        (503, {}, "busy", 60),  # nothing said: a minute
        (429, {}, '[{"error": {"details": [{"@type": "x/google.rpc.RetryInfo", "retryDelay": "34.5s"}]}}]', 34.5),
        (429, {"Retry-After": "86400"}, "{}", 600),  # never longer than 10 minutes
        (429, {"Retry-After": "soon"}, "{}", 60),
    ],
)
def test_when_the_service_limits_requests_the_line_waits_and_every_card_is_read(
    env, provider, line, code, headers, text, wait
):
    """After two cards the service said "too many requests", and every card after that was given up."""
    ui = env["ui"]
    turn_on(provider)
    ids = waiting_cards(env, f"clq{wait}{code}", 4)
    Stub.limit = (2, code, headers, text)
    for _ in range(3):
        ui._ai_worker_step()
    assert set(state(env, ids)[:2]) <= {"checked", "suggested"} and state(env, ids)[2:] == ["queued"] * 2
    assert ui.AI_PAUSE["until"] - line[0] == pytest.approx(wait, abs=0.01)
    sent = len(Stub.log)
    ui._ai_worker_step()  # still waiting: nothing is sent, and the page can say for how long
    q = env["rev"].get("/api/ai/status").json()["queue"]
    assert len(Stub.log) == sent and q["waiting"] == 2 and 0 < q["paused_seconds"] <= wait
    assert ui.ai_progress(ids[2])["eta_seconds"] >= q["paused_seconds"] and ui.ai_progress(ids[2])["ahead"] == 0
    Stub.limit = None  # the minute is over at the service too
    line[0] = ui.AI_PAUSE["until"]
    ui._ai_worker_step()
    ui._ai_worker_step()
    assert set(state(env, ids)) <= {"checked", "suggested"} and not ui.AI_WAIT and ui.AI_PAUSE["n"] == 0
    assert "paused_seconds" not in env["rev"].get("/api/ai/status").json()["queue"]


def test_a_date_as_waiting_time():
    from email.utils import formatdate
    from app import cloud

    assert cloud._waiting_time(formatdate(time.time() + 90, usegmt=True), b"") == pytest.approx(90, abs=2)
    assert cloud._waiting_time(formatdate(time.time() - 90, usegmt=True), b"") == 0
    assert cloud._waiting_time("Mon, 99 Foo 99999 99:99:99 GMT", b"") is None
    assert cloud._waiting_time("9" * 5000, b'"retryDelay": "x"') is None


def test_a_service_that_goes_on_refusing_is_asked_a_few_times_and_the_card_says_why(env, provider, line):
    ui = env["ui"]
    turn_on(provider)
    a, b = waiting_cards(env, "clgive", 2)
    Stub.limit = (0, 429, {"Retry-After": "1"}, "{}")
    t0, waits = line[0], []
    while ui.meta(a)["ai_status"] == "queued":
        ui._ai_worker_step()
        waits.append(round(max(0, ui.AI_PAUSE["until"] - line[0])))
        line[0] = max(line[0], ui.AI_PAUSE["until"])
    assert waits == [1, 60, 120, 240, 480, 0] and len(Stub.log) == 6  # longer each time, then no more
    det = ui.meta(a)
    assert det["ai_status"] == "failed" and "The cloud service is limiting requests" in det["ai_detail"]
    assert len(ai_rows(env, a)) == 1  # sent six times, said once
    ui._ai_worker_step()  # the next card doesn't start the whole wait again
    assert state(env, [b]) == ["failed"] and len(Stub.log) == 7
    line[0] += ui.AI_PAUSE_MAX + 1  # much later: a new card gets its tries again
    (c,) = waiting_cards(env, "clgive", 1)
    ui._ai_worker_step()
    assert state(env, [c]) == ["queued"] and ui.AI_PAUSE["n"] == 1


def test_skip_waiting_and_a_decision_work_while_the_line_waits(env, provider, line):
    ui, adm = env["ui"], env["adm"]
    turn_on(provider)
    ids = waiting_cards(env, "clskip", 3)
    Stub.limit = (0, 429, {}, "{}")
    ui._ai_worker_step()
    assert state(env, ids) == ["queued"] * 3
    assert adm.post("/api/admin/ai/skip-waiting", json={}).json()["skipped"] == 3
    line[0] = ui.AI_PAUSE["until"]
    while not ui.AI_Q.empty():
        ui._ai_worker_step()
    assert state(env, ids) == ["skipped"] * 3 and len(Stub.log) == 1  # nothing more is sent
    # decided while the service was refusing it: it doesn't come back into the line
    (cid,) = waiting_cards(env, "clskip", 1)
    line[0] += 2000
    real = ui._ai_later
    ui._ai_later = lambda *a: (ui.set_meta(cid, ai_status="skipped"), real(*a))[1]
    try:
        ui._ai_worker_step()
    finally:
        ui._ai_later = real
    assert state(env, [cid]) == ["skipped"] and not ui.AI_WAIT


def test_a_card_that_waits_keeps_its_place_and_who_asked(env, provider, line):
    ui = env["ui"]
    turn_on(provider)
    a, b = waiting_cards(env, "clplace", 2)
    asked = json.loads(ui.meta(a)["ai_detail"])
    line[0] += 100
    Stub.limit = (0, 503, {}, "")
    ui._ai_worker_step()
    now = json.loads(ui.meta(a)["ai_detail"])
    assert (now["queued_at"], now["manual"], now["why"]) == (asked["queued_at"], False, asked["why"])
    assert ui.AI_WAIT[a] < ui.AI_WAIT[b] and ui.AI_TIMES == []  # not a time to count for "about N minutes"


def test_switching_back_to_this_computer_ends_the_wait(env, provider, line, monkeypatch):
    from app import auth, vlm

    ui = env["ui"]
    turn_on(provider)
    (a,) = waiting_cards(env, "clback", 1)
    Stub.limit = (0, 429, {}, "{}")
    ui._ai_worker_step()
    assert ui._ai_pause_left() > 0
    auth.set_setting("read_source", "local")
    assert ui._ai_pause_left() == 0
    monkeypatch.setattr(ui, "ai_available", lambda: True)
    monkeypatch.setattr(vlm, "extract", lambda *x, **k: dict(ANS))
    ui._ai_worker_step()
    assert state(env, [a])[0] in ("checked", "suggested")


def test_a_card_caught_by_the_switch_back_to_this_computer_is_read_there(env, provider, line, monkeypatch):
    from app import cloud, vlm

    ui = env["ui"]
    turn_on(provider)
    (a,) = waiting_cards(env, "cloff", 1)
    with monkeypatch.context() as m:
        m.setattr(cloud, "config", lambda: None)  # switched off between "is it on?" and the request
        ui._ai_run(a, ["read"])
    assert state(env, [a]) == ["queued"] and not Stub.log and ui._ai_pause_left() == 0


def test_saving_during_a_limit_says_that_the_key_was_not_checked(env, provider):
    Stub.limit = (0, 429, {}, "{}")
    r = save(env["adm"], read_source="cloud", cloud_base_url=provider, cloud_api_key=KEY, cloud_consent=True).json()
    assert r["cloud_check"]["ok"] is False and "too many requests" in r["cloud_check"]["note"]


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com@other.example/v1",  # which of the two gets the cards?
        "https://api.example.com:pw@other.example/v1",
        "https://@api.example.com/v1",
        "https://api.example.com//other.example/v1",
        "https://api.example.com/v1//",
        "https://api.example.com\\@other.example/v1",
        "https://api.example.com/v1/../x",
        "https://api.example.com/v1 x",
        "https://api.example.com/v1\nX",
        "https://api.ex\u0430mple.com/v1",  # a letter that only looks like an a
        "https://api..example.com/v1",
        "https://[::1]/v1",
        "https://api.example.com:99999/v1",
        "https://api.example.com:/v1",
        "https:///v1",
        "http://127.0.0.1.example.com/v1",
    ],
)
def test_an_address_that_can_be_read_in_two_ways_is_refused(env, url):
    from app import auth, cloud

    assert cloud.safe_base(url) is None
    r = save(env["adm"], cloud_base_url=url, cloud_consent=True)
    assert r.status_code == 422 and auth.get_setting("cloud_base_url") == cloud.DEFAULT_BASE


def test_the_audit_log_names_only_the_host(env, provider):
    """Also for an address that got into the settings in another way."""
    from app import auth

    adm = env["adm"]
    port, t0 = provider.rsplit(":", 1)[1], time.time()
    auth.set_setting("cloud_base_url", "https://USERMARK:PWMARK@old.example.com:8443/PATHMARK")
    r = save(adm, read_source="cloud", cloud_base_url=provider + "/PATHMARK", cloud_api_key=KEY, cloud_consent=True)
    assert r.status_code == 200
    text = json.dumps([e for e in adm.get("/api/admin/audit").json() if e["ts"] >= t0], ensure_ascii=False)
    assert "now go to 127.0.0.1" in text and "→ 127.0.0.1" in text
    for secret in ("USERMARK", "PWMARK", "PATHMARK", ":" + port, KEY):
        assert secret not in text, secret


class NoSave:
    """The settings database refuses the new values, e.g. because the disk is full."""

    def __init__(self, c):
        self.c = c

    def execute(self, sql, *a):
        if sql.startswith("INSERT OR REPLACE INTO settings"):
            raise sqlite3.OperationalError("database or disk is full")
        return self.c.execute(sql, *a)

    def __enter__(self):
        self.c.__enter__()
        return self

    def __exit__(self, *a):
        return self.c.__exit__(*a)

    def __getattr__(self, k):
        return getattr(self.c, k)


@pytest.mark.parametrize("old", [KEY, None])
@pytest.mark.parametrize("change", [{"cloud_api_key": "sk-new-0123456789"}, {"cloud_clear_key": True}])
def test_the_old_key_comes_back_when_the_settings_can_not_be_saved(env, provider, monkeypatch, old, change):
    from app import auth, cloud

    adm = env["adm"]
    if old:
        cloud.set_key(old)
    audit0 = audit_text(adm)
    real = auth.db
    with monkeypatch.context() as m:
        m.setattr(auth, "db", lambda: NoSave(real()))
        with pytest.raises(sqlite3.OperationalError):
            save(adm, cloud_base_url=provider, cloud_consent=True, **change)
    assert cloud.get_key() == (old or "") and audit_text(adm) == audit0


@pytest.mark.parametrize("how", ["not text", "not allowed"])
def test_a_key_file_that_can_not_be_read_is_not_called_no_key(env, provider, monkeypatch, how):
    import builtins
    from app import cloud

    adm = env["adm"]
    turn_on(provider)
    if how == "not text":
        with open(cloud.KEY_FILE, "wb") as f:
            f.write(b"\xff\xfe\x00key")
    else:
        real = builtins.open

        def refuse(p, *a, **k):
            if p == cloud.KEY_FILE:
                raise PermissionError(13, "Permission denied")
            return real(p, *a, **k)

        monkeypatch.setattr(builtins, "open", refuse)
    s = adm.get("/api/admin/settings").json()
    assert s["cloud_key_set"] is False and s["cloud_key_unreadable"] is True
    assert not cloud.active() and "can't be read" in cloud.check()["note"] and not Stub.log
    r = save(adm, cloud_clear_key=True)  # it was answered "removed", and the file stayed
    assert r.status_code == 200 and not os.path.exists(cloud.KEY_FILE)
    assert "API key removed" in audit_text(adm)
    monkeypatch.undo()
    s = adm.get("/api/admin/settings").json()
    assert s["cloud_key_set"] is False and s["cloud_key_unreadable"] is False


@pytest.mark.parametrize("status", [200, 400, 429])
def test_an_endless_answer_is_not_read_to_the_end(env, provider, monkeypatch, status):
    from app import cloud
    import urllib.request as ur

    turn_on(provider)
    sizes = []
    real = ur.OpenerDirector.open

    def watch(*a, **k):
        try:
            r = real(*a, **k)
        except ur.HTTPError as e:
            r = e
        read = r.read
        r.read = lambda n=-1: sizes.append(n) or read(n)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(ur.OpenerDirector, "open", watch)
    big = b'{"choices": [' + b" " * cloud.ANSWER_MAX + b"]}"
    if status == 200:
        Stub.raw = big
    else:
        Stub.limit = (0, status, {}, big.decode())
    with pytest.raises(cloud.CloudError) as e:
        cloud.post(provider, "/chat/completions", {}, KEY, 10)
    assert e.value.kind == {200: "format", 400: "http", 429: "limited"}[status]
    assert all(0 < n <= cloud.ANSWER_MAX + 1 for n in sizes)


def test_an_answer_of_very_many_brackets_is_a_calm_error(env, provider):
    from app import cloud

    Stub.raw = b'{"choices": ' + b"[" * 200_000 + b"]" * 200_000 + b"}"
    with pytest.raises(cloud.CloudError) as e:
        cloud.post(provider, "/chat/completions", {}, KEY, 10)
    assert e.value.kind == "format"


def sent_photo():
    url = json.loads(Stub.log[-1][2])["messages"][0]["content"][0]["image_url"]["url"]
    return base64.b64decode(url.split(",", 1)[1])


def test_a_hidden_comment_in_the_photo_is_not_sent(env, provider, monkeypatch):
    from PIL import Image
    from app import vlm

    b = io.BytesIO()
    exif = Image.Exif()
    exif[0x010E] = "EXIFMARK"
    Image.open(CARD1).save(b, "JPEG", comment=b"COMMENTMARK", exif=exif, quality=90)
    monkeypatch.setattr(vlm, "URL", provider + "/llama")
    for crop in ("0", "1"):
        monkeypatch.setenv("VLM_CROP", crop)
        turn_on(provider)
        vlm.extract(b.getvalue(), "x")
        cloud_photo = sent_photo()
        assert b"COMMENTMARK" not in cloud_photo and b"EXIFMARK" not in cloud_photo
        from app import auth

        auth.set_setting("read_source", "local")
        vlm.extract(b.getvalue(), "x")  # the same picture stays on this computer as it always was
        assert Image.open(io.BytesIO(cloud_photo)).tobytes() == Image.open(io.BytesIO(sent_photo())).tobytes()


def test_no_settings_no_reading(env, monkeypatch):
    from app import cloud, vlm

    monkeypatch.setattr(cloud, "_settings", lambda: 1 / 0)
    assert vlm.available() is False


@pytest.mark.parametrize("now, then", [("local", "cloud"), ("cloud", "local"), (None, "cloud"), ("broken", "cloud")])
def test_a_restore_does_not_switch_cloud_reading_on_or_send_to_an_older_address(tmp_path, now, then):
    """The key isn't in a backup but stays on the computer, so an old setting would send cards again without anyone's tick."""
    from app import restore

    def make(name, source, base):
        folder = tmp_path / name
        folder.mkdir()
        with sqlite3.connect(folder / "cards.db") as c:
            c.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
            if source:
                rows = [("read_source", source), ("cloud_base_url", base), ("retention_enabled", name)]
                c.executemany("INSERT INTO settings VALUES(?,?)", rows)
        c.close()
        return str(folder), str(folder / "cards.db")

    data, db = make("now", now, "https://now.example.com")
    new, new_db = make("then", then, "https://then.example.com")
    if now == "broken":
        with open(db, "wb") as f:
            f.write(b"not a database" * 100)
    restore._carry_over(data, db, new, new_db, "restored")
    c = sqlite3.connect(new_db)
    got = dict(c.execute("SELECT key, value FROM settings"))
    c.close()
    assert got.pop("retention_enabled") == "then"  # every other setting is the backup's
    kept = {"read_source": now, "cloud_base_url": "https://now.example.com"} if now in ("local", "cloud") else {}
    assert got == kept


def test_reading_a_card_without_the_app_makes_no_database(env, provider, monkeypatch, tmp_path):
    """The scripts in bench/ use the reader alone."""
    from app import store, vlm

    monkeypatch.setattr(store, "DB", str(tmp_path / "none.db"))
    monkeypatch.setattr(vlm, "URL", provider + "/llama")
    assert vlm.available() and vlm.extract(open(CARD1, "rb").read(), "x")["first_name"] == "Maria"
    assert os.listdir(tmp_path) == []


def test_the_line_does_not_wait_for_the_local_model_while_the_cloud_is_chosen(env, provider, monkeypatch):
    """The AI helper can run on this computer without being asked: then nothing would ever have ended the waiting."""
    from app import ai_helper, cloud, vlm

    ui = env["ui"]
    monkeypatch.setattr(ai_helper, "running", lambda: True)
    monkeypatch.setattr(vlm, "loading", lambda *a, **k: True)
    assert ui.ai_coming() is True
    turn_on(provider)
    cloud.clear_key()
    assert ui.ai_coming() is False and ui.maybe_ai_check(card_in(env, "clcome")) == "unavailable"


def test_a_note_that_is_not_json_does_not_stop_the_reading(env, provider):
    ui = env["ui"]
    turn_on(provider)
    cid = card_in(env, "clnote")
    ui.set_meta(cid, ai_status="queued", ai_detail="{broken")
    ui._ai_run(cid, ["read"])
    assert state(env, [cid])[0] in ("checked", "suggested")


def test_a_service_whose_certificate_is_refused_has_not_got_the_card(env, monkeypatch):
    import ssl, urllib.error
    import urllib.request as ur
    from app import cloud

    def bad(*a, **k):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("self-signed certificate"))

    monkeypatch.setattr(ur.OpenerDirector, "open", bad)
    with pytest.raises(cloud.CloudError) as e:
        cloud.post("http://127.0.0.1:9", "/chat/completions", {}, KEY, 1)
    assert e.value.sent is False
