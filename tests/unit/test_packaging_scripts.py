"""2026-12: the scripts that build, check and start the scanner, run for real with stand-ins for the parts
that need a Mac, the internet or GitHub. What the build files say is checked in test_packaging_files.py."""

import importlib.util, os, plistlib, re, shutil, struct, subprocess, sys, tarfile, venv
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
WINDOWS = os.name == "nt"


def write(path, text, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode:
        path.chmod(mode)


# ---- the macOS check of the release ----

ARM, INTEL = 0x0100000C, 0x01000007


def macho(cpu, major, minor=0, old_style=False):
    """The start of a macOS library that needs this version, as the linker writes it."""
    version = major << 16 | minor << 8
    needs = (
        struct.pack("<IIII", 0x24, 16, version, 0) if old_style else struct.pack("<IIIIII", 0x32, 24, 1, version, 0, 0)
    )
    other = struct.pack("<II", 0x1B, 24) + b"\0" * 16  # some other entry before it (LC_UUID)
    head = struct.pack("<IIIIIIII", 0xFEEDFACF, cpu, 0, 6, 2, len(other + needs), 0, 0)
    return head + other + needs


def both(*files):
    """One file for several processors."""
    out, at = struct.pack(">II", 0xCAFEBABE, len(files)), 8 + 20 * len(files)
    for f in files:
        out += struct.pack(">IIIII", struct.unpack_from("<I", f, 4)[0], 0, at, len(f), 0)
        at += len(f)
    return out + b"".join(files)


def check_app(tmp_path, promised, **libs):
    app = tmp_path / "Scanner.app" / "Contents"
    (app / "MacOS").mkdir(parents=True)
    (app / "Frameworks").mkdir()
    plist = {"CFBundleExecutable": "Scanner"} | ({"LSMinimumSystemVersion": promised} if promised else {})
    (app / "Info.plist").write_bytes(plistlib.dumps(plist))
    (app / "MacOS" / "Scanner").write_bytes(macho(ARM, 11))
    (app / "Frameworks" / "notes.txt").write_bytes(b"not a program")
    for name, data in libs.items():
        (app / "Frameworks" / f"{name}.dylib").write_bytes(data)
    script = os.path.join(ROOT, "packaging", "macos", "check_min_macos.py")
    r = subprocess.run([sys.executable, script, str(app.parent)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def test_a_library_that_needs_a_newer_macos_stops_the_release(tmp_path):
    code, out = check_app(tmp_path, "14.0", fine=macho(ARM, 14), too_new=macho(ARM, 15, 2))
    assert code == 1 and "too_new.dylib needs macOS 15.2" in out and "fine.dylib" not in out


def test_the_macos_check_reads_old_and_shared_files(tmp_path):
    code, out = check_app(tmp_path / "a", "14.0", old=macho(ARM, 14, 1, old_style=True))
    assert code == 1 and "old.dylib needs macOS 14.1" in out
    # the half for the other processor is never run, so it may need anything
    shared = both(macho(INTEL, 99), macho(ARM, 13))
    code, out = check_app(tmp_path / "b", "14.0", shared=shared, other=macho(INTEL, 99))
    assert code == 0 and "2 files checked: they run on macOS 13.0" in out
    code, out = check_app(tmp_path / "c", "14.0", shared=both(macho(INTEL, 10), macho(ARM, 26)))
    assert code == 1 and "shared.dylib needs macOS 26.0" in out
    assert check_app(tmp_path / "d", None)[0] == 1  # an app that promises nothing can't be checked


# ---- what goes into the desktop apps ----


def tool(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "packaging", f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("system", [("darwin", "arm64"), ("darwin", "x86_64"), ("win32", "AMD64")])
def test_build_tools_are_installed_with_checksums(tmp_path, monkeypatch, system):
    m, calls = tool("install_packages"), []
    monkeypatch.setattr(m, "WORK", str(tmp_path))
    monkeypatch.setattr(m.sys, "platform", system[0])
    monkeypatch.setattr(m.platform, "machine", lambda: system[1])
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, check: calls.append((cmd[3:], check)))
    m.main()
    app, setuptools, tools = (tmp_path / n for n in ("app.txt", "setuptools.txt", "tools.txt"))
    assert calls == [
        (["install", "--no-deps", "-r", str(app)], True),
        (["install", "--no-deps", "--require-hashes", "-r", str(setuptools)], True),
        (["install", "--no-deps", "--require-hashes", "--no-build-isolation", "-r", str(tools)], True),
        (["check"], True),
    ]
    assert ("\nonnxruntime==" in app.read_text()) == (system != ("darwin", "x86_64"))
    assert len([n for n in app.read_text().splitlines() if "==" in n]) > 35
    only = setuptools.read_text().splitlines()  # one package with all its checksums
    assert only[0].startswith("setuptools==") and len(only) > 1 and all("--hash=" in n for n in only[1:])


def test_wrong_language_data_stops_the_build(tmp_path, monkeypatch):
    m = tool("fetch_tessdata")

    def download(cmd, check):
        assert check and cmd[0] == "curl" and "/4.1.0/" in cmd[-1]
        with open(cmd[cmd.index("-o") + 1], "wb") as f:
            f.write(b"changed")

    monkeypatch.setattr(m.subprocess, "run", download)
    with pytest.raises(SystemExit, match="eng.traineddata: wrong checksum"):
        m.main(str(tmp_path / "tessdata"))
    assert not os.listdir(tmp_path / "tessdata")


@pytest.mark.parametrize("system", [("darwin", "arm64"), ("darwin", "x86_64"), ("win32", "AMD64")])
def test_the_apps_get_a_current_python_with_a_checksum(tmp_path, monkeypatch, system):
    """2026-12: python.org's last installer for 3.12 is 3.12.10, so the apps got no security fix of Python any more."""
    monkeypatch.syspath_prepend(os.path.join(ROOT, "packaging"))
    m, runs = tool("fetch_python"), []

    def download(url, sha256, path):
        assert "/python-build-standalone/releases/download/" in url and re.fullmatch("[0-9a-f]{64}", sha256)
        assert m.SYSTEMS[system] in url and sha256 == m.SHA256[m.SYSTEMS[system]]
        with tarfile.open(path, "w:gz") as t:
            t.addfile(tarfile.TarInfo("python/LICENSE.txt"))

    monkeypatch.setattr(m, "download", download)
    monkeypatch.setattr(m.sys, "platform", system[0])
    monkeypatch.setattr(m.platform, "machine", lambda: system[1])
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, check: runs.append((cmd[0], cmd[-1], check)))
    monkeypatch.setenv("GITHUB_PATH", str(tmp_path / "path"))
    m.main(str(tmp_path / "new"))
    home = str(tmp_path / "new" / "python")
    windows = system[0] == "win32"
    assert (tmp_path / "path").read_text().splitlines()[-1] == (home if windows else os.path.join(home, "bin"))
    # started once: a build for another system, or another version than it says, stops the release
    assert runs == [(os.path.join(home, "python.exe" if windows else "bin/python3"), m.VERSION, True)]
    assert m.VERSION.startswith("3.12.") and int(m.VERSION.split(".")[2]) > 10


# ---- known security holes ----

HOLE = "Name | Version | ID | Fix Versions\n--- | --- | --- | ---\nholey | 1.0 | CVE-2000-1 | 1.1"
FAKE_AUDIT = f"""#!/bin/sh
[ -z "$OFFLINE" ] || {{ echo "no answer" >&2; exit 1; }}
while [ $# -gt 0 ]; do [ "$1" = -r ] && list=$2; shift; done
cat "$list" >>"$ASKED"
if grep -q '^holey==1.0$' "$list"; then echo '{HOLE}'; echo "Found 1" >&2; exit 1; fi
echo "No known vulnerabilities found" >&2
"""
needs_shell = pytest.mark.skipif(WINDOWS, reason="runs on GitHub's Linux computers only")


@needs_shell
@pytest.mark.parametrize("installed", [True, False])
def test_bundle_tesseract_only_installs_missing_cmake(tmp_path, installed):
    """Use a disposable build folder and stop at the first download. Never run Homebrew."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("uname", "mkdir", "rm"):
        (bin_dir / name).symlink_to(shutil.which(name))
    write(bin_dir / "sysctl", "#!/bin/sh\necho 2\n", 0o755)
    write(bin_dir / "curl", "#!/bin/sh\nexit 72\n", 0o755)
    write(bin_dir / "brew", '#!/bin/sh\necho "$@" > "$LOG"\n', 0o755)
    if installed:
        write(bin_dir / "cmake", "#!/bin/sh\nexit 0\n", 0o755)
    log = tmp_path / "brew.log"
    script = os.path.join(ROOT, "packaging", "macos", "bundle_tesseract.sh")
    run = subprocess.run(
        [shutil.which("bash"), script], cwd=tmp_path, env=dict(os.environ, PATH=str(bin_dir), LOG=str(log))
    )
    assert run.returncode == 72
    if installed:
        assert not log.exists()
    else:
        assert log.read_text().strip() == "install cmake"


def audit(tmp_path, *lists, **env):
    write(tmp_path / "bin" / "pip-audit", FAKE_AUDIT, 0o755)
    names = []
    for i, text in enumerate(lists):
        write(tmp_path / f"list{i}.txt", text)
        names.append(str(tmp_path / f"list{i}.txt"))
    asked = tmp_path / "asked"
    env = dict(os.environ, PATH=f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}", ASKED=str(asked)) | env
    script = os.path.join(ROOT, "scripts", "audit_packages.sh")
    r = subprocess.run([script, *names], capture_output=True, text=True, env=env)
    return r.returncode, r.stdout, asked.read_text().split() if asked.exists() else []


@needs_shell
def test_the_audit_also_looks_at_packages_of_other_systems(tmp_path):
    """pip-audit leaves out what the computer it runs on would not install, but the Windows and Mac apps carry it."""
    lock = "# list\ngood==2.0   # via app\nholey==1.0 ; sys_platform == 'win32'  # via app\n"
    code, out, asked = audit(tmp_path, lock, "tool==3.1 ; sys_platform == 'darwin' \\\n    --hash=sha256:00\n")
    assert code == 1 and "CVE-2000-1" in out
    assert asked == ["good==2.0", "holey==1.0", "tool==3.1"]


@needs_shell
def test_an_audit_that_did_not_run_is_not_a_clean_one(tmp_path):
    assert audit(tmp_path, "good==2.0\n")[:2] == (0, "")
    assert audit(tmp_path, "good==2.0\n", OFFLINE="1")[:2] == (2, "")
    assert audit(tmp_path, "# nothing\n")[0] == 2


# ---- the weekly check (.github/workflows/weekly.yml) ----

FAKE_GH = """#!/bin/sh
# keeps one issue in a folder; answers the calls of the workflow
echo "$*" >>"$STATE/calls"
for a in "$@"; do case $a in body=*) body=${a#body=} ;; title=*) echo "${a#title=}" >"$STATE/title" ;; esac; done
case "$*" in
  *state=open*) [ -z "$GH_DOWN" ] || exit 1; [ -f "$STATE/open" ] && echo 7; exit 0 ;;
  *state=closed*) rm "$STATE/open" ;;
  */comments*) printf '%s' "$body" >"$STATE/comment" ;;
  *"--jq .body"*) cat "$STATE/open" ;;
  *) printf '%s' "$body" >"$STATE/open" ;;
esac
"""


def step(name, job, step_id):
    yaml = pytest.importorskip("yaml")
    with open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8") as f:
        return next(
            s["run"] for s in yaml.safe_load(f)["jobs"][job]["steps"] if step_id in (s.get("id"), s.get("name"))
        )


def weekly(tmp_path, main, release, **env):
    """Both jobs of the workflow, one after the other: (the first job worked, what `gh` was asked for)."""
    write(tmp_path / "bin" / "pip-audit", FAKE_AUDIT, 0o755)
    write(tmp_path / "bin" / "gh", FAKE_GH, 0o755)
    repo, state, output = tmp_path / "repo", tmp_path / "state", tmp_path / "output"
    write(repo / "scripts" / "audit_packages.sh", "", None)
    shutil.copy2(os.path.join(ROOT, "scripts", "audit_packages.sh"), repo / "scripts" / "audit_packages.sh")
    for name in ("requirements.lock.txt", "requirements-dev.txt", "packaging/requirements-desktop.txt"):
        write(repo / name, main)
    write(repo / "release" / "requirements.lock.txt", release)
    write(output, "")
    write(state / "calls", "")
    path = f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"
    env = dict(os.environ, PATH=path, STATE=str(state), ASKED=os.devnull, GITHUB_OUTPUT=str(output), TAG="v1") | env
    env |= {"GITHUB_REPOSITORY": "o/r", "TITLE": "Holes"}
    run = lambda text: subprocess.run(["bash", "-e", "-c", text], cwd=repo, env=env, capture_output=True, text=True)
    r = run(step("weekly.yml", "audit", "audit"))
    if r.returncode:
        return False, r.stdout
    name, _, rest = output.read_text().partition("<<")
    end, _, rest = rest.partition("\n")
    env["REPORT"] = rest[: rest.index(f"\n{end}\n")]
    assert name == "report"
    r = run(step("weekly.yml", "report", "Open, update or close the issue"))
    assert r.returncode == 0 or env.get("GH_DOWN"), r.stderr
    return r.returncode == 0, (state / "calls").read_text()


@needs_shell
def test_the_weekly_check_keeps_one_issue(tmp_path):
    good, bad = "good==2.0\n", "holey==1.0\n"
    issue, comment = tmp_path / "state" / "open", tmp_path / "state" / "comment"
    assert weekly(tmp_path, good, good)[0] and not issue.exists()  # nothing known: no issue
    weekly(tmp_path, good, bad)
    text = issue.read_text()
    assert "### Version v1, the latest release" in text and "CVE-2000-1" in text and "### The code on main" not in text
    calls = weekly(tmp_path, good, bad)[1]  # the same a week later: nobody is told twice
    assert "PATCH" not in calls and not comment.exists() and issue.read_text() == text
    weekly(tmp_path, bad, bad)
    assert "### The code on main" in issue.read_text() and "changed" in comment.read_text()
    weekly(tmp_path, good, good)
    assert not issue.exists() and "closed" in comment.read_text()


@needs_shell
def test_the_weekly_check_does_not_close_the_issue_when_it_could_not_look(tmp_path):
    weekly(tmp_path, "good==2.0\n", "holey==1.0\n")
    worked, out = weekly(tmp_path, "good==2.0\n", "holey==1.0\n", OFFLINE="1")
    assert not worked and "Not checked" in out and (tmp_path / "state" / "open").exists()


@needs_shell
def test_the_weekly_check_opens_no_second_issue_when_it_could_not_look_for_the_first(tmp_path):
    weekly(tmp_path, "good==2.0\n", "holey==1.0\n")
    for release in ("holey==1.0\n", "good==2.0\n"):
        worked, calls = weekly(tmp_path, "good==2.0\n", release, GH_DOWN="1")
        assert not worked and len(calls.splitlines()) == 1


# ---- start.command and start.bat ----


def start(tmp_path, version, installable="", says=""):
    """The start script of this system with a Python that says it is `version` and a pip that can install only that list."""
    name = "start.bat" if WINDOWS else "start.command"
    shutil.copy2(os.path.join(ROOT, name), tmp_path / name)
    venv.create(tmp_path / ".venv", with_pip=False)
    lib = (
        tmp_path
        / ".venv"
        / ("Lib/site-packages" if WINDOWS else "lib/python%d.%d/site-packages" % sys.version_info[:2])
    )
    log = "import os, sys\nopen(os.environ['CALLS'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
    write(lib / "pip" / "__main__.py", log + f"sys.exit('-r' in sys.argv and sys.argv[-1] != {installable!r})\n")
    write(lib / "uvicorn" / "__main__.py", log)
    # Python runs such a line when it starts
    write(lib / "version.pth", f"import platform, sys; sys.version_info = {version!r}; {says}\n")
    for tool, does in (("curl", "exit 1"), ("open", ":"), ("sleep", ":")):  # no scanner running, no browser, no waiting
        write(tmp_path / "bin" / tool, f"#!/bin/sh\n{does}\n", 0o755)
    calls = tmp_path / "calls"
    env = dict(os.environ, CALLS=str(calls), PATH=f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    env.pop("GAC_HOST", None)
    cmd = ["cmd", "/c", str(tmp_path / name)] if WINDOWS else ["bash", name]
    r = subprocess.run(cmd, cwd=tmp_path, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    installs = [c.split("-r ")[1] for c in calls.read_text().splitlines() if "-r " in c]
    return r.returncode, installs, r.stdout.decode(errors="replace"), calls.read_text()


@pytest.mark.parametrize("version", [(3, 12, 4), (3, 13, 0)])
def test_start_scripts_stop_when_the_tested_versions_do_not_install(tmp_path, version):
    """They used to install the newest versions of everything instead, after a lost connection too."""
    code, installs, out, calls = start(tmp_path, version)
    assert installs == ["requirements.lock.txt"] and code == 1
    assert "internet connection" in out and "app.main" not in calls


def test_start_scripts_fall_back_only_on_another_python(tmp_path):
    code, installs, out, calls = start(tmp_path, (3, 14, 0))
    assert installs == ["requirements.lock.txt", "requirements.txt"] and code == 1 and "app.main" not in calls


@pytest.mark.skipif(WINDOWS, reason="start.bat opens a real browser when it gets this far")
def test_start_command_starts_with_the_tested_versions(tmp_path):
    _code, installs, _out, calls = start(tmp_path, (3, 12, 4), installable="requirements.lock.txt")
    assert installs == ["requirements.lock.txt"] and "app.main:app" in calls


@pytest.mark.skipif(WINDOWS, reason="only on a Mac")
@pytest.mark.parametrize("machine, starts", [("x86_64", True), ("arm64", False)])
def test_start_command_still_starts_on_an_intel_mac(tmp_path, machine, starts):
    """The tested onnxruntime has no file for Intel Macs, so there the tested versions never install, with or without
    internet. The versions in requirements.txt do."""
    mac = f"sys.platform = 'darwin'; platform.machine = lambda: {machine!r}"
    _code, installs, _out, calls = start(tmp_path, (3, 12, 4), installable="requirements.txt", says=mac)
    assert installs == ["requirements.lock.txt", "requirements.txt"][: 1 + starts]
    assert ("app.main:app" in calls) == starts
