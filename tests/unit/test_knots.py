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
