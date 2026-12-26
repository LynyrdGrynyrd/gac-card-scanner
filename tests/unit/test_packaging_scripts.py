"""2026-12 (CARDSCAN-31): the scripts that build, check and start the scanner, run for real with stand-ins for the parts
that need a Mac, the internet or GitHub. What the build files say is checked in test_packaging_files.py."""

import os, plistlib, shutil, struct, subprocess, sys, venv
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
