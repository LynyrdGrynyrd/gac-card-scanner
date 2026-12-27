"""View an aggregate benchmark in Admin. The file stays in the browser."""

import json
from playwright.sync_api import expect
from test_flows import signed_in_admin


def test_local_report_compares_methods_and_clears_old_scores(new_page):
    page = signed_in_admin(new_page)
    page.goto("/ui#admin")
    page.get_by_role("button", name="Quality", exact=True).click()
    page.locator("#qualityBench > summary").click()
    file = page.locator("#scoreFile")
    view = page.locator("#scoreView")
    report = {
        "schema": "gac-reading-v1",
        "mode": "plan-ai",
        "scored": 10,
        "printed": 80,
        "excluded": {"qr": 1, "missing": 0, "read_failed": 0, "ai_failed": 0, "other": 0},
        "ocr": {"right": 74, "whole": 6, "contact": 8, "unmarked": 2, "checked_right": 4},
        "plan": {"calls": 4, "avoided": 6, "incorrect_contacts_skipped": 1, "unmarked_skipped": 1},
    }
    sent = []
    page.on("request", lambda r: sent.append(r.url) if r.method != "GET" else None)

    def choose(data, encoding="utf-8"):
        file.set_input_files(
            {"name": "counts.json", "mimeType": "application/json", "buffer": json.dumps(data).encode(encoding)}
        )

    choose(report)
    expect(view).to_contain_text("74 / 80")
    expect(view).to_contain_text("6 of 10")
    expect(page.locator("#scoreStatus")).to_contain_text("QR 1")
    expect(view.locator("tbody tr")).to_have_count(1)
    report.update(mode="compare-ai", ai=dict(report["ocr"], right=77), selective=dict(report["ocr"], right=76))
    choose(report, "utf-16")
    expect(view.locator("tbody tr")).to_have_count(3)
    expect(view).to_contain_text("76 / 80")
    page.get_by_role("button", name="Clear report").click()
    expect(view).to_be_empty()
    choose(report)
    expect(view).to_contain_text("77 / 80")
    choose(dict(report, printed=2))
    expect(page.locator("#scoreStatus")).to_contain_text("Choose a valid")
    expect(view).to_be_empty()
    assert not sent
