"""Installs everything the desktop app is built from into the Python that runs this: the app's packages
(requirements.lock.txt) and the build tools (requirements-desktop.txt). .github/workflows/release.yml runs it on Windows and
Mac.   python packaging/install_packages.py

Every package is an exact version. A build tool is taken only when its checksum is right: these tools write the installer,
so a changed file on PyPI would end up in every office."""

import os, platform, subprocess, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
WORK = os.path.join(ROOT, "packaging", "build")


def pip(name, lines, *options):
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, name)
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    # --no-deps: the lists name every package; `pip check` at the end would notice a missing one
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", *options, "-r", path], check=True)


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.readlines()


def main():
    app, tools = read("requirements.lock.txt"), read("packaging", "requirements-desktop.txt")
    if (sys.platform, platform.machine()) == ("darwin", "x86_64"):
        # onnxruntime has no files for Intel Macs after 1.23, so there it comes from the second list
        app = [line for line in app if not line.startswith("onnxruntime==")]
    pip("app.txt", app)
    # setuptools first, and then no separate build folder: pip builds the one package that is only published as source with
    # this setuptools, and does not fetch the newest one for it
    first = next(i for i, line in enumerate(tools) if line.startswith("setuptools=="))
    last = next(i for i, line in enumerate(tools) if i >= first and not line.rstrip().endswith("\\"))
    pip("setuptools.txt", tools[first : last + 1], "--require-hashes")
    pip("tools.txt", tools, "--require-hashes", "--no-build-isolation")
    subprocess.run([sys.executable, "-m", "pip", "check"], check=True)


if __name__ == "__main__":
    main()
