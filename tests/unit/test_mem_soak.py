"""The memory measurement only counts if the workload ran successfully."""

import subprocess
import sys
import threading

import pytest

from bench import mem_soak


def test_missing_detail_fails_the_soak_at_preflight():
    """The old benchmark printed PASS even when every card lookup returned 404."""
    result = subprocess.run(
        [sys.executable, "bench/mem_soak.py", "--port", "0", "--card", "999", "--minutes", "0.01"],
        check=False,
        text=True,
        capture_output=True,
        timeout=90,
    )
    assert result.returncode != 0 and "PASS" not in result.stdout
    assert "GET /api/cards/999 failed" in result.stderr and "404" in result.stderr, result.stderr


def test_request_failure_after_preflight_stops_the_workload(monkeypatch):
    def failed_read(*args):
        raise RuntimeError("card request failed")

    stop = threading.Event()
    monkeypatch.setattr(mem_soak, "login", lambda *args: None)
    monkeypatch.setattr(mem_soak, "read_once", failed_read)
    with pytest.raises(RuntimeError, match="card request failed"):
        mem_soak.run_worker("test", [1, 2], stop)
    assert stop.is_set()


def test_completed_rounds_report_every_timed_get_and_exclude_preflight(capsys):
    mem_soak.report_workload([2, 5, 2], [2, 3], 7)
    assert capsys.readouterr().out.splitlines() == [
        "complete_rounds=5 min_per_poller=2 admin_logins=7",
        "GET /api/cards?status=pending success=5 failed=0",
        "GET /api/cards/2 success=10 failed=0",
        "GET /api/cards/5 success=5 failed=0",
        "GET /api/exports success=5 failed=0",
        "GET /health success=5 failed=0",
    ]
    with pytest.raises(ValueError, match="Incomplete workload"):
        mem_soak.report_workload([2], [5, 0], 7)
    assert "failed=0" not in capsys.readouterr().out


def test_soak_needs_two_complete_windows_after_warmup():
    samples = [500] * 8 + [100] * 4 + [200] * 4
    mem_soak.check_samples(samples, 500, 100)
    with pytest.raises(ValueError, match="Insufficient samples"):
        mem_soak.check_samples(samples[:-1], 500, 100)
    with pytest.raises(ValueError, match="Memory budget"):
        mem_soak.check_samples(samples, 499, 100)
    with pytest.raises(ValueError, match="Memory budget"):
        mem_soak.check_samples(samples, 500, 99)
    with pytest.raises(ValueError, match="Missing resident"):
        mem_soak.check_samples(samples + [0], 500, 100)
