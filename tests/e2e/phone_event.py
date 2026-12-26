"""Opt-in rehearsal with real OCR. Run: python -m pytest -q -s tests/e2e/phone_event.py

Two isolated browser contexts stand in for the scanner operator and a paired phone on loopback.
Uses a fresh database, synthetic photos, and a temporary backup. Takes several minutes.
"""

import hashlib
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from conftest import ADMIN, ROOT, _free_port, serve
from playwright.sync_api import expect


def _post(desk, base, path, body):
    headers = {"Origin": base}
    if path != "/api/auth/setup":
        headers["X-CSRF-Token"] = next(c["value"] for c in desk.cookies() if c["name"] == "gac_csrf")
    result = desk.request.post(base + path, data=body, headers=headers)
    assert result.ok, (path, result.status)
    return result.json()


def _pair(desk, base, page):
    pair = _post(desk, base, "/api/phone/start", {"batch_label": "Local rehearsal"})
    page.goto(pair["url"])
    expect(page.locator("#who")).to_contain_text("Connected to")
    return pair["batch"]


def _send(page):
    with page.expect_response("**/m/api/upload") as sent:
        page.locator("#send").click()
    return sent.value


def _inventory(data):
    photos = data / "uploads"
    with closing(sqlite3.connect(data / "cards.db")) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT c.*, m.sha256, m.batch, m.job_id FROM cards c LEFT JOIN card_meta m ON c.id=m.card_id"
        ).fetchall()
    assert len({r["sha256"] for r in rows}) == len(rows), "More than one card was created for the same photo"
    assert {p.name for p in photos.iterdir()} == {r["image"] for r in rows}
    # A rotated card's stored photo can differ from its input. Compare the stored bytes across the restore.
    return {
        r["sha256"]: dict(r, stored_hash=hashlib.sha256((photos / r["image"]).read_bytes()).hexdigest()) for r in rows
    }


def _wait_for_cards(desk, base, jobs):
    # OCR runs at low priority. On a shared computer time out a stalled queue, even on the last job.
    done = 0
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        reply = desk.request.get(base + "/api/jobs?ids=" + ",".join(jobs))
        assert reply.ok, reply.status
        states = {j["id"]: j["state"] for j in reply.json()["jobs"]}
        assert set(states.values()) <= {"queued", "reading", "done"}, states
        finished = sum(states.get(job) == "done" for job in jobs)
        if finished == len(jobs):
            return
        if finished > done:
            done = finished
            deadline = time.monotonic() + 240
            print(f"{done}/{len(jobs)} cards read.", flush=True)
        time.sleep(1)
    raise AssertionError(f"No card finished for four minutes: {states}")


def _backup(settings, *args):
    subprocess.run(
        [sys.executable, "-m", "app.backup", *args],
        check=True,
        env=os.environ | settings,
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
    )


def _check_and_delete(desk, base, settings, batch, hashes, jobs):
    data = Path(settings["GAC_DATA_DIR"])
    _wait_for_cards(desk, base, jobs)
    saved = _inventory(data)
    assert set(saved) == set(hashes)
    for digest, job in zip(hashes, jobs, strict=True):
        assert saved[digest]["batch"] == batch and saved[digest]["job_id"] == job
    cid = saved[hashes[0]]["id"]
    card = desk.request.get(base + f"/api/cards/{cid}").json()["card"]
    assert card["fields"]["last_name"] == "Delgado" and card["engine"].startswith("ppocr")
    print("All 20 jobs matched their original photo in one batch. Real OCR read the reference card.", flush=True)
    _backup(settings)
    (archive,) = Path(settings["GAC_BACKUP_DIR"]).glob("*.tgz")
    _backup(settings, "--verify", archive)
    removed = _post(desk, base, f"/api/admin/cards/{cid}/delete", {"confirm": cid})
    assert removed["deleted"] == cid
    del saved[hashes[0]]
    assert _inventory(data) == saved
    return archive, saved


def _restore_and_check(settings, archive, saved):
    start = time.monotonic()
    _backup(settings, "--restore", archive)
    with serve(**settings):
        assert _inventory(Path(settings["GAC_DATA_DIR"])) == saved
        print(f"Restore and restart in {time.monotonic() - start:.1f}s. Deleted card and photo absent. 19 matched.")


def test_phone_event(browser, tmp_path):
    photos = [Path(ROOT, "tests/cards/card1_left.jpg"), *sorted(Path(ROOT, "tests/synth2").glob("*.jpg"))[:19]]
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in photos]
    assert len(set(hashes)) == 20
    data, backups = tmp_path / "data", tmp_path / "backups"
    settings = {
        "GAC_DATA_DIR": str(data),
        "GAC_DB": str(data / "cards.db"),
        "GAC_BACKUP_DIR": str(backups),
        "PHONE_HOST": "127.0.0.1",
        "PHONE_PORT": str(_free_port()),
        "SCAN_WORKERS": "1",
        "OCR_THREADS": "1",
        "OPENCV_FOR_THREADS_NUM": "1",
    }
    with browser.new_context() as desk, browser.new_context() as phone:
        page = phone.new_page()
        with serve(**settings) as server:
            base = server["base"]
            _post(desk, base, "/api/auth/setup", ADMIN)
            batch = _pair(desk, base, page)
            # The server receives the photo but the phone never gets its receipt.
            page.evaluate("""() => {
                const original = window.fetch;
                window.fetch = async (...args) => {
                    const response = await original(...args);
                    if (args[0] === '/m/api/upload') {
                        window.fetch = original;
                        await response.arrayBuffer();
                        throw new TypeError('Lost connection');
                    }
                    return response;
                };
            }""")
            page.set_input_files("#fFront", photos[0])
            first = _send(page)
            assert first.ok, first.status
            jobs = [first.json()["job"]]
            expect(page.locator("#msg")).to_contain_text("Can't reach the computer")
            expect(page.locator("#send")).to_be_enabled()
        assert (data / "inbox" / (jobs[0] + ".json")).is_file(), "The restart missed the unfinished upload"

        restart = time.monotonic()
        with serve(**settings) as server:
            base = server["base"]
            # A new code opens in a second tab. Send the retained photo from the original tab.
            resumed = _pair(desk, base, phone.new_page())
            retry = _send(page)
            assert (resumed == batch, retry.status) == (True, 409), "The retry must find the original upload"
            expect(page.locator("#msg")).to_contain_text("already")
            print(
                f"Restarted, re-paired and detected the original photo in {time.monotonic() - restart:.1f}s.",
                flush=True,
            )
            for i, photo in enumerate(photos[1:], 2):
                page.set_input_files("#fFront", photo)
                if i == 10:
                    # This interruption happens before the request reaches the scanner.
                    page.route("**/m/api/upload", lambda route: route.abort(), times=1)
                    page.locator("#send").click()
                    expect(page.locator("#msg")).to_contain_text("Can't reach the computer")
                result = _send(page)
                assert result.ok, (i, result.status)
                jobs.append(result.json()["job"])
            assert len(set(jobs)) == 20
            print("20 distinct uploads accepted, including the retry after a lost request.", flush=True)
            archive, saved = _check_and_delete(desk, base, settings, batch, hashes, jobs)
        _restore_and_check(settings, archive, saved)
