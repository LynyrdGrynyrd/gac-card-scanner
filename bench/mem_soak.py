"""Exercise the scanner for half an hour with nine reviewers' polling loops and one frequent admin login.

    python bench/mem_soak.py --minutes 30

By default a temporary folder holds 100 synthetic pending cards owned by the test reviewer.
For a different workload, --data DIR must be a throwaway copy. It gains two test accounts.
Use --card ID (repeatable) to select pending cards visible to soakrev in that copy.
At least 4 minutes are needed for two independent windows after warm-up.
"""

import argparse
import http.cookiejar
import json
import math
import multiprocessing
import os
import socket
import statistics
import sys
import tempfile
import threading
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.reader import _rss_mb

PW = "soak-pass-12345"
POLLERS = 9
INTERVAL = 15
WARMUP = 8
WINDOW = 4


def serve(listener, data, synthetic):
    """Use a separate process so imports, SQLite connections and RSS belong to this instance."""
    os.environ.update(
        GAC_DATA_DIR=str(data),
        GAC_DB=str(data / "cards.db"),
        GAC_BACKUP="0",
        GAC_BACKUP_DIR=str(data / "backups"),
        GAC_UPDATE_CHECK="0",
        GAC_DEMO="0",
        VLM_URL="http://127.0.0.1:9",
    )
    import uvicorn

    from app import auth, store, ui
    from app.main import app

    for username, role in (("soakrev", "reviewer"), ("soakadm", "admin")):
        if not auth.db().execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            auth.create_user(username, username, PW, role=role)
    if synthetic:
        reviewer = dict(auth.db().execute("SELECT id, initials FROM users WHERE username='soakrev'").fetchone())
        ui.db()
        with store.tx():
            ui.claim_batch("soak", reviewer)
            for i in range(100):
                fields = {
                    "first_name": "Sam",
                    "last_name": f"Example{i}",
                    "emails": [f"sam{i}@example.com"],
                    "phones": [{"type": "work", "number": f"330-555-01{i:02}"}],
                }
                cid = store.add("fixture", "", fields, "")
                ui.set_meta(cid, batch="soak", batch_label="Soak")
                ui.log(cid, reviewer["initials"], "scanned")
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    server.run(sockets=[listener])


def login(base, user):
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    req = urllib.request.Request(
        base + "/api/auth/login",
        data=json.dumps({"username": user, "password": PW}).encode(),
        headers={"Content-Type": "application/json", "Origin": base},
    )
    with op.open(req, timeout=30) as response:
        info = json.load(response)
    expected = "admin" if user == "soakadm" else "reviewer"
    if not info.get("ok") or info["user"]["role"] != expected:
        raise ValueError(f"Expected a {expected} login")
    return op


PENDING = "/api/cards?status=pending"
EXPORTS = "/api/exports"
HEALTH = "/health"


def read_once(op, base, cards):
    """Count a round only after every request produced the expected response."""

    def get(path):
        try:
            with op.open(base + path, timeout=30) as response:
                return json.load(response)
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"GET {path} failed: {exc}") from exc

    rows = get(PENDING)
    if (
        not isinstance(rows, list)
        or not rows
        or any(not isinstance(c, dict) or c.get("status") != "pending" for c in rows)
    ):
        raise ValueError(f"GET {PENDING} failed: expected a nonempty pending queue visible to soakrev")
    for cid in cards:
        row = get(f"/api/cards/{cid}")
        if not isinstance(row, dict) or row.get("id") != cid or row.get("status") != "pending":
            raise ValueError(f"GET /api/cards/{cid} failed: expected a pending card visible to soakrev")
    if not isinstance(get(EXPORTS), list):
        raise ValueError(f"GET {EXPORTS} failed: invalid export history")
    health = get(HEALTH)
    if not isinstance(health, dict) or health.get("ok") is not True:
        raise ValueError(f"GET {HEALTH} failed: invalid health response")
    return len(rows)


def run_worker(base, cards, stop):
    # Admin signs in every three seconds. Each reviewer signs in again after thirty seconds.
    completed = 0
    try:
        while not stop.is_set():
            if cards:
                op = login(base, "soakrev")
                started = time.monotonic()
                while time.monotonic() - started < 30 and not stop.is_set():
                    read_once(op, base, cards)
                    completed += 1
                    stop.wait(6)
            else:
                login(base, "soakadm")
                completed += 1
                stop.wait(3)
    except Exception:
        stop.set()
        raise
    return completed


def report_workload(cards, rounds, logins):
    """A worker raises on its first failed request. Only successful timed rounds reach this report."""
    total = sum(rounds)
    print(f"complete_rounds={total} min_per_poller={min(rounds)} admin_logins={logins}")
    if not min(rounds) or not logins:
        raise ValueError("Incomplete workload")
    paths = [PENDING, *(f"/api/cards/{cid}" for cid in cards), EXPORTS, HEALTH]
    for path, visits in Counter(paths).items():
        print(f"GET {path} success={total * visits} failed=0")


def check_samples(samples, max_mb, max_growth_mb):
    if len(samples) < WARMUP + 2 * WINDOW:
        raise ValueError(f"Insufficient samples: need {WARMUP + 2 * WINDOW} including warm-up")
    if min(samples) <= 0:
        raise ValueError("Missing resident memory measurement")
    growth = statistics.mean(samples[-WINDOW:]) - statistics.mean(samples[WARMUP : WARMUP + WINDOW])
    print(f"samples={len(samples)} peak={max(samples):.1f} MiB growth_after_warmup={growth:.1f} MiB")
    if max(samples) > max_mb or growth > max_growth_mb:
        raise ValueError("Memory budget exceeded")


def exercise(server, base, args):
    for _ in range(120):
        if not server.is_alive():
            raise RuntimeError("Scanner exited during startup")
        try:
            with urllib.request.urlopen(base + HEALTH, timeout=2) as response:
                if json.load(response).get("ok") is True:
                    break
        except OSError:
            pass
        time.sleep(0.5)
    else:
        raise RuntimeError("Scanner startup timed out")

    cards = args.card or [1, 2]
    login(base, "soakadm")
    count = read_once(login(base, "soakrev"), base, cards)
    print(f"{time.strftime('%H:%M:%S')} preflight OK: {count} pending on first page, checking {cards}", flush=True)
    samples = []
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=POLLERS + 1) as pool:
        workers = [pool.submit(run_worker, base, cards, stop) for _ in range(POLLERS)]
        signer = pool.submit(run_worker, base, None, stop)
        try:
            start = time.monotonic()
            end = start + args.minutes * 60
            next_sample = start + INTERVAL
            while not stop.wait(max(0, min(next_sample, end) - time.monotonic())):
                if not server.is_alive():
                    raise RuntimeError("Scanner exited during workload")
                if next_sample > end:
                    break
                rss = _rss_mb(server.pid)
                samples.append(rss)
                print(time.strftime("%H:%M:%S"), f"{rss:.1f} MiB", flush=True)
                if not 0 < rss <= args.max_mb:
                    raise ValueError("Missing RSS or memory budget exceeded")
                next_sample += INTERVAL
        finally:
            stop.set()
    report_workload(cards, [worker.result() for worker in workers], signer.result())
    check_samples(samples, args.max_mb, args.max_growth_mb)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path)
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--port", type=int, default=8811)
    ap.add_argument("--max-mb", type=int, default=900, help="Peak server RSS in MiB (default 900)")
    ap.add_argument("--max-growth-mb", type=int, default=150, help="Post-warm-up growth in MiB (default 150)")
    ap.add_argument("--card", type=int, action="append")
    args = ap.parse_args()
    if not math.isfinite(args.minutes) or args.minutes <= 0:
        ap.error("minutes must be positive and finite")
    with tempfile.TemporaryDirectory(prefix="gac-soak-") as tmp, socket.socket() as listener:
        data = args.data.resolve() if args.data else Path(tmp)
        listener.bind(("127.0.0.1", args.port))
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = multiprocessing.get_context("spawn").Process(target=serve, args=(listener, data, args.data is None))
        server.start()
        try:
            exercise(server, base, args)
        finally:
            server.terminate()
            server.join(10)
            if server.is_alive():
                server.kill()
                server.join()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(f"FAIL: {exc}")
    print("PASS")
