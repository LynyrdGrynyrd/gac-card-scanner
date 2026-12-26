"""An export from the Export page, which sends it as a POST: every file arrives, in the browser and through the desktop app's
Save dialog, and a page from before the update is told to reload. Made-up cards only."""

import importlib.util, json, os, types
from conftest import ROOT
from playwright.sync_api import expect
from test_flows import card_json, signed_in_admin
from test_lookalikes import _who
from test_v045 import _scan_one, _set


def _approved(page, server, photo, batch, who):
    cid = _scan_one(page, server, photo, batch)
    _set(server, cid, fields=who, status="approved")
    return cid


def _export(page):
    page.goto("/ui#export")
    expect(page.locator("#exGo")).to_be_enabled(timeout=15000)
    page.locator("#exGo").click()
    page.locator("#dlg[open]").get_by_role("button", name="Save", exact=True).click()


def _whole_set(names):
    names = sorted(n.split("_")[0] for n in names)
    assert len(names) == 4 and names[0] == "IMPORT-ME" and set(names[1:]) == {"NOT-FOR-IMPORT"}, names


def test_an_open_page_from_before_the_update_marks_nothing(new_page, server):
    page = signed_in_admin(new_page)
    cid = _approved(
        page, server, "s2_32_footer-row_cream.jpg", "E2E old page", _who("Otto", "Pageworth", "pw.example", 81)
    )
    page.route("**/api/export/xlsx?status*", lambda r: r.continue_(method="GET"))  # what such a page sends
    _export(page)
    expect(page.locator("#exDone")).to_contain_text("reload the page, then export again")
    assert not card_json(page, cid).get("exported")
    page.unroute("**/api/export/xlsx?status*")
    got = []
    page.on("download", lambda d: got.append(d.suggested_filename))
    expect(page.locator("#exFormat")).to_have_text("MC Trade import (Excel)")
    page.set_viewport_size({"width": 1366, "height": 768})
    page.evaluate("window.scrollTo(0, 0)")
    for button in ("#exPreview", "#exGo"):
        expect(page.locator(button)).to_be_in_viewport(ratio=1)
    expect(page.locator("#exPreview")).to_be_enabled()
    expect(page.locator("#exSources")).to_contain_text("Default columns")
    expect(page.locator("#exSources")).to_contain_text("No MC Trade contacts file")
    _export(page)
    expect(page.locator("#exSaved")).to_contain_text("4 files")
    expect(page.locator("#exDone")).to_contain_text("No MC Trade contacts file")
    expect(page.locator("#exDone")).to_be_in_viewport()
    steps = page.locator("#exNext").inner_text()
    assert steps.index("test 2 rows") < steps.index("Import this one file")
    for _ in range(20):
        if len(got) == 4:
            break
        page.wait_for_timeout(250)
    _whole_set(got)
    assert card_json(page, cid)["exported"]
    page.locator("#v-export summary", has_text="Format").click()
    page.get_by_label("Spreadsheet (CSV)").check()
    expect(page.locator("#exFormat")).to_have_text("Spreadsheet (CSV)")
    expect(page.locator("#exPreview")).to_be_hidden()
    expect(page.locator("#exDone")).to_be_hidden()
    expect(page.locator("#exSources")).to_be_hidden()


def test_the_desktop_app_saves_every_file(new_page, server, tmp_path):
    """The page with the launcher's own save_file behind it; only the Save dialog itself is made up."""
    spec = importlib.util.spec_from_file_location("launcher", os.path.join(ROOT, "packaging", "launcher.py"))
    L = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(L)
    api, folder = L.Api(server["base"] + "/ui", str(tmp_path)), tmp_path / "Saved"
    folder.mkdir()
    dialog = lambda kind, directory, save_filename: str(folder / save_filename)
    api.win = types.SimpleNamespace(create_file_dialog=dialog)
    page = signed_in_admin(new_page)
    cid = _approved(
        page, server, "s2_34_logo-band_cream.jpg", "E2E desktop", _who("Dora", "Deskwell", "dw.example", 82)
    )
    page.expose_function("fromPage", lambda name, args: getattr(api, name)(*args))
    page.add_init_script(
        "window.pywebview = {api: Object.fromEntries(%s.map(n => [n, (...a) => window.fromPage(n, a)]))}"
        % json.dumps(L.Api.PAGE)
    )
    page.goto("/login")  # a new page, so the script runs before the app's own
    _export(page)
    expect(page.locator("#exSaved")).to_contain_text(f"Saved 4 files to {folder}")
    _whole_set(os.listdir(folder))
    assert all(os.path.getsize(folder / n) for n in os.listdir(folder)) and card_json(page, cid)["exported"]
