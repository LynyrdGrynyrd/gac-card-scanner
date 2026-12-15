"""Knots untangled in 2026-12 (docs/knots.md): one test per knot whose fix can be seen from outside."""
import csv, os, subprocess, sys
from app import mctrade_export as M

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def test_dryrun_reads_the_check_column(tmp_path):
    """Knot 1: the export renamed NeedsAttention to Check in v0.3.0; the dry run kept reading the old name, so a card
    approved anyway was never NEEDS REVIEW in its plan."""
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.append(M.FALLBACK)
    ws.append([{"IndFirstName": "Ann", "IndLastName": "Lawson", "OrgName": "L Co", "IndEmail": "ann@lco.example"}.get(h, "") for h in M.FALLBACK])
    wb.save(tmp_path / "GAC-MCTrade-x.xlsx")
    with open(tmp_path / "GAC-MCTrade-x-extra-columns.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["ScanCardID", "InImportFile", "FirstName", "LastName", "AllEmails", "MCTradeAction", "Check"])
        w.writerow([26, "yes", "Ann", "Lawson", "ann@lco.example", "create new", "APPROVED ANYWAY by DT: mobile smudged"])
    out = subprocess.run([sys.executable, os.path.join(ROOT, "mctrade-dryrun", "dryrun.py"), "--export", str(tmp_path / "GAC-MCTrade-x.xlsx"),
                          "--out", str(tmp_path / "o"), "--run", "t"], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    md = open(tmp_path / "o" / "t" / "match_report.md", encoding="utf-8").read()
    assert "Scanner flagged this card: APPROVED ANYWAY by DT: mobile smudged" in md, md

def test_contacts_name_hint_follows_the_loaded_list(env, monkeypatch):
    """Knot 3: the same-name hint cached the MC Trade contacts under id(list) without holding the list, so a later list
    that reused a freed list's id got the old names (people from a removed contacts file). Forcing equal ids shows it."""
    from test_app import mk
    from app import crm_source
    ui, store = env["ui"], env["store"]
    cid = mk(ui, store, first_name="Quintus", last_name="Marlowe", emails=["qm@knot3.example"], company="Knot Three Co")
    def hint(rows):
        monkeypatch.setattr(crm_source, "real", lambda: rows)
        c = store.get(cid); d = ui.dupes(c, *ui._active())
        return " ".join(x["text"] for x in ui.attention(c, d) if x["code"] == "same_name")
    row = {"organization": "Elsewhere Ltd", "email": "q@elsewhere.example", "phone": ""}
    old = [row | {"profile_id": "A-1", "first_name": "Quintus", "last_name": "Marlowe"}]
    new = [row | {"profile_id": "B-2", "first_name": "Quintus", "last_name": "Marlowe"}]
    monkeypatch.setattr(ui, "id", lambda o: 1, raising=False)   # every list gets the same id(), as a recycled one can
    assert "profile A-1" in hint(old)
    h = hint(new); assert "profile B-2" in h and "A-1" not in h, h

def test_importing_main_starts_no_memory_watcher_and_ui_drops_its_own_caches():
    """Knot 6: importing app.main started the memory-watch thread (CLAUDE.md: importing app.main has no side effects) and
    the watcher reset ui's private caches itself. It now starts with serving, and ui.drop_caches() does the reset."""
    import importlib, sys, threading
    from app import main, ui  # noqa: F401  (loaded once, so the re-import below is the one measured)
    had = {t.ident for t in threading.enumerate() if t.name == "mem-watch"}
    saved = sys.modules.pop("app.main")
    try:
        importlib.import_module("app.main")
        assert not [t for t in threading.enumerate() if t.name == "mem-watch" and t.ident not in had]
    finally:
        sys.modules["app.main"] = saved
    ui._DC["ctx"] = {"sig": "x"}; ui.drop_caches()
    assert ui._DC["ctx"] is None and ui._DC["refs"] == {}

def test_browser_core_imports_no_page():
    """Knot 7: core/api.js imported the Scan page and core/store.js the Review page, a loop through every page; pages
    now register their part with core (onSignInLost, onDraftVals) instead."""
    import glob, re
    core = os.path.join(ROOT, "app", "static", "ui", "core")
    bad = [(os.path.basename(p), m) for p in glob.glob(os.path.join(core, "*.js"))
           for m in re.findall(r'^import .* from "([^"]+)"', open(p, encoding="utf-8").read(), re.M) if not m.startswith("./")]
    assert not bad, bad


def test_privacy_clears_export_and_phone_state_through_their_owners(env):
    """Knot 11: privacy.py cleared exporting's person-key caches and pruned phone's throttle table by reaching into them;
    each module now does its own (exporting.forget_people, phone.prune_bad). A delete on request must still empty the
    caches that hold the person's keys, and memory pruning must still drop old throttle entries only."""
    import time
    from test_app import mk
    from app import exporting, phone
    ui, st, adm = env["ui"], env["store"], env["adm"]
    cid = mk(ui, st, first_name="Knot", last_name="Eleven", emails=["k11@knot11.example"])
    exporting._PEOPLE_CACHE[-11] = {"e:k11@knot11.example"}; exporting._IDX_CACHE.update(sig=("k11",), val=([], []))
    assert adm.post(f"/api/admin/cards/{cid}/delete", json={"confirm": cid}).status_code == 200
    assert -11 not in exporting._PEOPLE_CACHE and exporting._IDX_CACHE["sig"] is None
    now = time.time(); phone._BAD.update({"10.11.0.1": [now - 120], "10.11.0.2": [now - 5]})
    try:
        ui.prune_memory(now)
        assert "10.11.0.1" not in phone._BAD and "10.11.0.2" in phone._BAD
    finally:
        for ip in ("10.11.0.1", "10.11.0.2"): phone._BAD.pop(ip, None)


def test_no_switched_off_conditions():
    """Knot 12: 'if True:' blocks and 'and False' / 'or True' clauses were left over from old switches. None come back."""
    import glob, re
    hits = [f"{os.path.basename(p)}:{i}" for p in glob.glob(os.path.join(ROOT, "app", "*.py"))
            for i, ln in enumerate(open(p, encoding="utf-8"), 1) if re.search(r"\bif (True|False):|\band False\b|\bor True\b", ln.split("  #")[0])]
    assert not hits, hits

def test_health_reports_memory_on_every_system(env):
    """Knot 2: app/main.py read memory from /proc only, so on Windows and macOS the memory guard never fired and /health
    said rss_mb null. It now uses reader._rss_mb, which reads memory on all three."""
    import app.main
    from fastapi.testclient import TestClient
    r = TestClient(app.main.app).get("/health").json()["rss_mb"]
    assert isinstance(r, int) and r > 0, r
