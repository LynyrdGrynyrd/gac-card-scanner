"""Audit 2026-10 (CI / release, Docker, Space): static checks on the build and packaging files, so the fixes can't
quietly regress (unpinned actions, write permissions everywhere, a partial lock, unverified downloads, ...)."""

import os, re
import pytest
from app import ai_helper as AH

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def read(*p):
    return open(os.path.join(ROOT, *p), encoding="utf-8").read()


def code(text, comment=("#",)):  # the lines that do something (comments dropped)
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(comment))


def lock_pins():
    pins = {}
    for line in read("requirements.lock.txt").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"([A-Za-z0-9_.\-]+)==([^\s;]+)\s*(;.*)?", line)
        assert m, f"not an exact pin: {line!r}"
        pins[re.sub(r"[-_.]+", "-", m.group(1)).lower()] = m.group(2)
    return pins


def test_lock_is_a_full_pin_set_without_the_headless_opencv():
    pins = lock_pins()
    assert "opencv-python" in pins and "opencv-python-headless" not in pins
    assert "opencv-python-headless" not in read("requirements.txt").split("#")[0]
    # every direct requirement is pinned ...
    for line in read("requirements.txt").splitlines():
        name = re.split(r"[<>=!~;\s#]", line.strip(), maxsplit=1)[0]
        if name:
            assert re.sub(r"[-_.]+", "-", name).lower() in pins, name
    # ... and so is every dependency of every pinned package (for this platform), as installed here
    from importlib import metadata
    from packaging.requirements import Requirement

    missing = []
    for name in pins:
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        for r in dist.requires or []:
            req = Requirement(r)
            if req.marker and not req.marker.evaluate({"extra": ""}):
                continue
            if re.sub(r"[-_.]+", "-", req.name).lower() not in pins:
                missing.append(f"{name} -> {req.name}")
    assert not missing, missing


def test_ranges_hold_back_the_updates_that_do_not_fit():
    """2026-12: the lock is made from these ranges, and start.command / start.bat fall back to them, so what must not come in
    is kept out here: other card readings, other name matching, OpenCV files for macOS 15 only, an unsafe Starlette."""
    from packaging.requirements import Requirement

    lines = (l.split("#", 1)[0].strip() for l in read("requirements.txt").splitlines())
    spec = {r.name: r.specifier for r in map(Requirement, filter(None, lines))}
    for name, refused in (
        ("rapidocr-onnxruntime", "1.4.4"),
        ("rapidfuzz", "4.0.1"),
        ("opencv-python", "5.1.0.95"),
        ("starlette", "1.3.0"),
    ):
        assert name in spec and not spec[name].contains(refused), name
    pins = lock_pins()
    assert not [n for n, s in spec.items() if not s.contains(pins[n])]


def test_ci_checks_the_lock_against_the_macos_we_promise():
    """2026-12: an OpenCV update needed macOS 15 while the README promises 14, and nothing noticed: CI and the release build
    on newer Macs. CI now asks PyPI for the files a Mac with the promised version can install."""
    promised = re.search(r"Apple silicon[^|]*macOS (\d+) or newer", read("README.md")).group(1)
    runs = [str(st.get("run", "")) for j in _workflow("ci.yml")[1]["jobs"].values() for st in j["steps"]]
    step = next((r for r in runs if "--platform macosx_" in r), "")
    assert f"--platform macosx_{promised}_0_arm64" in step and "-r requirements.lock.txt" in step
    # --ignore-installed: otherwise a package the runner already has counts as found
    assert "--only-binary=:all:" in step and "--ignore-installed" in step


def _workflow(name):
    yaml = pytest.importorskip("yaml")
    return read(".github", "workflows", name), yaml.safe_load(read(".github", "workflows", name))


def _run(wf, job):
    """What a job runs, in one text."""
    return "\n".join(str(st.get("run", "")) for st in wf["jobs"][job]["steps"])


@pytest.mark.parametrize("name", ["ci.yml", "release.yml", "weekly.yml"])
def test_actions_pinned_by_sha_and_checkout_without_credentials(name):
    text, wf = _workflow(name)
    uses = re.findall(r"uses:\s*([^\s#]+)", text)
    assert uses
    for u in uses:
        assert re.fullmatch(r"[\w.\-]+/[\w.\-/]+@[0-9a-f]{40}", u), f"not pinned to a commit SHA: {u}"
    for job in wf["jobs"].values():
        for st in job.get("steps", []):
            if str(st.get("uses", "")).startswith("actions/checkout@"):
                assert st.get("with", {}).get("persist-credentials") is False


def test_release_permissions_version_check_and_pins():
    text, wf = _workflow("release.yml")
    assert wf["permissions"] == {"contents": "read"}
    writers = {n for n, j in wf["jobs"].items() if (j.get("permissions") or {}).get("contents") == "write"}
    assert writers == {"release"}
    assert wf["jobs"]["provenance"]["permissions"] == {"contents": "read", "id-token": "write", "attestations": "write"}
    assert "VERSION" in str(wf["jobs"]["check"]) and "--notes-file" in text
    assert re.fullmatch(r"[0-9a-f]{64}", wf["env"]["WEBVIEW2_SHA256"]) and "Get-FileHash" in text
    assert "sign.ps1" in text and "sign_notarize.sh" in text


def test_the_build_tools_have_checksums():
    """2026-12: PyInstaller and pywebview had a version, but what they bring along was whatever PyPI had that day, and a
    part of it ends up in the apps."""
    lines = code(read("packaging", "requirements-desktop.txt")).replace("\\\n", " ").splitlines()
    tools = {}
    for line in lines:
        m = re.fullmatch(r"([a-z0-9-]+)==(\S+)( ; [^-]+?)?((?: +--hash=sha256:[0-9a-f]{64})+) *", line)
        assert m, line
        tools[m.group(1)] = m.group(2)
    wanted = dict(re.findall(r"^([a-z-]+)==(\S+)", read("packaging", "requirements-desktop.in"), re.M))
    assert {"pyinstaller", "pyinstaller-hooks-contrib", "pywebview", "onnxruntime"} == set(wanted)
    assert {n: tools[n] for n in wanted} == wanted and "setuptools" in tools
    # A package on both lists would be installed twice, with two versions after the next update of one list. onnxruntime is
    # the exception: Intel Macs need an older one (install_packages.py).
    assert set(tools) & set(lock_pins()) == {"onnxruntime"}
    wf = _workflow("release.yml")[1]
    for job in ("windows", "macos"):
        run = _run(wf, job)
        assert "python packaging/install_packages.py" in run and "pip install" not in run, job
        # into the Python that goes into the app, not the one of actions/setup-python
        assert -1 < run.find("packaging/fetch_python.py") < run.index("packaging/install_packages.py"), job


def test_a_release_uses_no_shared_cache_and_no_unchecked_language_data():
    text, wf = _workflow("release.yml")
    steps = [st for j in wf["jobs"].values() for st in j["steps"]]
    assert not [st for st in steps if "cache" in str(st.get("uses")) or "cache" in str(st.get("with"))]
    assert "fetch_tessdata.py" in _run(wf, "windows") and "traineddata" not in text
    mac = code(read("packaging", "macos", "bundle_tesseract.sh"))
    assert "fetch_tessdata.py" in mac and "brew install cmake\n" in mac and "--prefix tesseract" not in mac
    # CI on Windows fetches the same file when the installer leaves it out
    eng = re.search(r'"eng\.traineddata": "([0-9a-f]{64})"', read("packaging", "fetch_tessdata.py")).group(1)
    assert eng in read(".github", "workflows", "ci.yml")


def test_nothing_is_released_without_proof_of_origin():
    """2026-12: the step was allowed to fail, so a release could go out without it and look fine. The list of checksums had
    no proof at all."""
    text, wf = _workflow("release.yml")
    assert "continue-on-error" not in text
    names = [str(st.get("uses", st.get("run"))).split("@")[0] for st in wf["jobs"]["provenance"]["steps"]]
    assert "SHA256SUMS.txt" in names[1] and names[2:] == ["actions/attest-build-provenance", "actions/upload-artifact"]
    assert wf["jobs"]["provenance"]["steps"][2]["with"]["subject-path"] == "out/*"
    assert "provenance" in wf["jobs"]["release"]["needs"]
    assert "sha256sum --check --strict SHA256SUMS.txt" in _run(wf, "release")
    assert "SHA256SUMS.txt)" not in _run(wf, "release")  # not made again: only the list with the proof is published


def test_release_waits_for_green_ci():
    """v0.4.11: 0.4.5-0.4.10 were released while CI was red (pip-audit). Every build job needs `check`, and `check` only
    passes a tag whose commit has a successful ci.yml run."""
    text, wf = _workflow("release.yml")
    chk = wf["jobs"]["check"]
    assert chk["permissions"] == {"contents": "read", "actions": "read"}
    gate = next(st for st in chk["steps"] if st.get("name") == "CI is green for the tagged commit")
    assert (
        gate["if"] == "github.ref_type == 'tag'"
        and "workflows/ci.yml/runs?head_sha=$GITHUB_SHA" in gate["run"]
        and "= success" in gate["run"]
    )
    for name in ("windows", "macos"):
        assert wf["jobs"][name]["needs"] == "check"


def test_the_mac_app_says_which_macos_it_needs():
    """2026-12: the app promised nothing itself, and the release only printed the version its small starter needs. Now the
    app carries the number from the README, and the release compares every bundled file with it."""
    readme = read("README.md")
    apple = re.search(r"Apple silicon[^|]*macOS (\d+) or newer", readme).group(1)
    intel = re.search(r"Intel processor, macOS (\d+) or newer", readme).group(1)
    assert f"macOS {apple} or newer; Intel Macs need macOS {intel}" in read("QUICKSTART.md")
    spec = code(read("packaging", "gac.spec"))
    assert re.search(rf'min_macos = "{apple}\.0" if .* == "arm64" else "{intel}\.0"', spec)
    assert '"LSMinimumSystemVersion": min_macos' in spec
    assert f'MIN_MACOS="${{GAC_MIN_MACOS:-{apple}.0}}"' in read("packaging", "macos", "bundle_tesseract.sh")
    run = _run(_workflow("release.yml")[1], "macos")
    assert run.index("gac.spec") < run.index("check_min_macos.py") < run.index("make_dmg.sh")


def test_known_security_holes_are_looked_for_in_ci_the_release_and_every_week():
    """2026-12: only a push looked for them, and a release trusted a CI run that could be weeks old."""
    for name, job in (("ci.yml", "pip-audit"), ("release.yml", "check"), ("weekly.yml", "audit")):
        run = _run(_workflow(name)[1], job)
        assert "scripts/audit_packages.sh" in run and "pip install pip-audit==2.10.1" in run, name
        assert "requirements.lock.txt" in run and "packaging/requirements-desktop.txt" in run, name
    text, wf = _workflow("weekly.yml")
    on = wf[True]  # YAML reads the word "on" as true
    assert set(on) == {"schedule", "workflow_dispatch"}  # never part of a pull request
    # only the job that writes the issue may do so, and it runs nobody else's code
    assert wf["permissions"] == {"contents": "read"} and "permissions" not in wf["jobs"]["audit"]
    assert wf["jobs"]["report"]["permissions"] == {"issues": "write"}
    assert not [st for st in wf["jobs"]["report"]["steps"] if "uses" in st or "pip " in st["run"]]


def test_ci_tries_safaris_engine_and_a_card_in_the_container():
    wf = _workflow("ci.yml")[1]
    webkit = next(st for st in wf["jobs"]["e2e"]["steps"] if (st.get("env") or {}).get("GAC_E2E_BROWSER") == "webkit")
    assert "tests/e2e/test_flows.py" in webkit["run"] and "chromium webkit" in _run(wf, "e2e")
    assert "GAC_E2E_BROWSER" in read("tests", "e2e", "conftest.py")
    assert "tests/docker_restore.sh" in _run(wf, "docker") and "/api/scan" in read("tests", "docker_restore.sh")


def test_docker_image_uses_the_lock_and_ships_what_the_app_reads():
    t = code(read("Dockerfile"))
    assert "pip install -r requirements.lock.txt" in t and "requirements.txt" not in t.replace(
        "requirements.lock.txt", ""
    )
    assert re.search(r"^COPY .*VERSION", t, re.M) and re.search(r"^COPY .*mctrade-dryrun", t, re.M)
    assert re.search(r"^FROM python:3\.12-slim@sha256:[0-9a-f]{64}$", t, re.M)
    ign = [l.strip() for l in read(".dockerignore").splitlines() if l.strip() and not l.startswith("#")]
    for p in ("VERSION", "mctrade-dryrun", "app", "requirements.lock.txt"):
        assert p not in ign


def test_the_ai_model_comes_from_a_pinned_revision():
    assert re.search(r"/resolve/[0-9a-f]{40}/$", AH._HF)


def test_installer_and_signing_scripts():
    iss = code(read("packaging", "windows", "installer.iss"), (";",))
    assert re.search(r'^\[InstallDelete\]\s*\nType: filesandordirs; Name: "\{app\}\\_internal"', iss, re.M)
    assert "/IM llama-server.exe" not in iss and "ai-helper" in iss
    sn = read("packaging", "macos", "sign_notarize.sh")
    for line in sn.splitlines():
        if "codesign" in line and "--sign" in line:
            assert "|| true" not in line and "2>/dev/null" not in line, line
    for f in ("start-ai-checker.command",):
        assert '[ -n "$SRV" ]' in read(f)  # no 'exec "./"' when no llama-server was found
    assert 'if not exist "%SRV%"' in read("start-ai-checker.bat")


def _dependabot():
    return pytest.importorskip("yaml").safe_load(read(".github", "dependabot.yml"))


def test_dependabot_does_not_propose_python_image_upgrades():
    """2026-11: the images stay on the Python the lock is compiled for (the FROM check above), so a Dependabot PR that bumps
    the image tag can only fail this suite. Digest updates of the same tag still come."""
    docker = read(".github", "dependabot.yml").split("package-ecosystem: docker", 1)[1]
    assert re.search(
        r'ignore:\n(?:\s*#.*\n)*\s*- dependency-name: python\n\s*update-types: \["version-update:semver-major", "version-update:semver-minor"\]',
        docker,
    )


def test_dependabot_splits_python_updates_and_leaves_the_held_ones_alone():
    """2026-12: every weekly pull request mixed all updates, so one that could not be installed blocked the rest."""
    pip = next(u for u in _dependabot()["updates"] if u["package-ecosystem"] == "pip")
    groups = pip["groups"]
    assert list(groups) == ["test-tools", "web", "file-readers", "other"]  # the first match wins, so "*" comes last
    assert groups["test-tools"]["dependency-type"] == "development" and groups["other"]["patterns"] == ["*"]
    pins = lock_pins()
    for g in ("web", "file-readers"):
        assert not [n for n in groups[g]["patterns"] if n not in pins], g
    ignored = {i["dependency-name"]: i.get("versions") for i in pip["ignore"]}
    assert ignored["rapidocr-onnxruntime"] is None
    assert ignored["rapidfuzz"] == [">=4"] and ignored["opencv-python"] == [">=5.1"]  # as in requirements.txt
    for n in ("pydantic", "pydantic-core", "schemathesis", "jsonschema-rs", "graphql-core", "pyee"):
        assert n in ignored and ignored[n] is None, n
    assert pip["versioning-strategy"] == "increase-if-necessary"  # the ranges in requirements.txt stay as written
    # Its folder is read too unless it is left out. Dependabot would make that list again for Linux only, without the parts
    # for Windows and Mac, and every pull request with it would fail.
    assert pip["exclude-paths"] == ["packaging/**"]


def test_the_certificate_for_phones_is_accepted(tmp_path, capsys):
    """2026-12: app/make_cert.py is all the app uses `cryptography` for, and nothing ran it, so a new major version could
    have broken the office Wi-Fi mode unseen. A client that trusts the certificate connects by name and by address."""
    import ssl
    from app import make_cert

    make_cert.main(str(tmp_path))
    cert = str(tmp_path / "cert.pem")
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, str(tmp_path / "key.pem"))
    client = ssl.create_default_context(cafile=cert)
    for host in ("localhost", "127.0.0.1"):
        a, b = ssl.MemoryBIO(), ssl.MemoryBIO()
        ends = [client.wrap_bio(a, b, server_hostname=host), server.wrap_bio(b, a, server_side=True)]
        for _ in range(10):
            for end in list(ends):
                try:
                    end.do_handshake()
                    ends.remove(end)
                except ssl.SSLWantReadError:
                    pass
        assert not ends, host


def test_the_readme_says_how_to_remove_the_app_and_its_data_from_a_mac():
    """2026-12: dragging the app to the Trash leaves every card, photo and backup on the Mac."""
    t = " ".join(read("README.md").split())
    steps = t[t.index("Removing it from a Mac") : t.index("**File → Backups and passwords** puts")]
    name = re.search(r'^APP = "(.+)"', read("packaging", "launcher.py"), re.M).group(1)
    assert 'os.path.expanduser("~/Library/Application Support")' in read("packaging", "launcher.py")
    assert "`~/Library/Application Support`" in steps
    assert f"`{name}`" in steps and f"`{name} Backups`" in steps
    bundle = re.search(r'bundle_identifier="([^"]+)"', read("packaging", "gac.spec")).group(1)
    ours = re.findall(r"org\.gac\.\w+", steps)
    assert len(ours) == 5 and set(ours) == {bundle}
