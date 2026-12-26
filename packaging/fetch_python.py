"""Downloads the Python that goes into the desktop apps, checks it, and puts it first for the next steps of the release.
python packaging/fetch_python.py <folder>

python.org stopped making installers for Python 3.12 at 3.12.10 (April 2025), and actions/setup-python uses those on Windows
and Mac: the apps would never get a security fix of Python 3.12 or of its OpenSSL again. These builds come from
https://github.com/astral-sh/python-build-standalone, the ones `uv python install` uses. To take a newer one, change VERSION,
BUILD and the three checksums (SHA256SUMS of that release)."""

import os, platform, subprocess, sys, tarfile

from fetch_tessdata import download

VERSION, BUILD = "3.12.16", "20261215"
URL = f"https://github.com/astral-sh/python-build-standalone/releases/download/{BUILD}/"
SHA256 = {
    "aarch64-apple-darwin": "608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255",
    "x86_64-apple-darwin": "c6383b7e07bfda82bde259e716b1a66b57e794601bc883c4a60a14d5685fa995",
    "x86_64-pc-windows-msvc": "51ce1061f62891598a63d3adefd55d4e6381ac82f2d2dbc7fe352511789831da",
}
SYSTEMS = {
    ("darwin", "arm64"): "aarch64-apple-darwin",
    ("darwin", "x86_64"): "x86_64-apple-darwin",
    ("win32", "AMD64"): "x86_64-pc-windows-msvc",
}


def main(folder):
    system = SYSTEMS[sys.platform, platform.machine()]
    os.makedirs(folder, exist_ok=True)
    archive = os.path.join(folder, "python.tar.gz")
    download(f"{URL}cpython-{VERSION}%2B{BUILD}-{system}-install_only_stripped.tar.gz", SHA256[system], archive)
    with tarfile.open(archive) as t:
        t.extractall(folder, filter="data")
    home = os.path.join(os.path.abspath(folder), "python")
    windows = sys.platform == "win32"
    python = os.path.join(home, "python.exe" if windows else "bin/python3")
    show = "import ssl, sys; print(sys.version, ssl.OPENSSL_VERSION); sys.exit(sys.version.split()[0] != sys.argv[1])"
    subprocess.run([python, "-c", show, VERSION], check=True)
    with open(os.environ["GITHUB_PATH"], "a", encoding="utf-8") as f:  # the last line comes first on the PATH
        f.write(
            "".join(
                p + "\n" for p in ([os.path.join(home, "Scripts"), home] if windows else [os.path.join(home, "bin")])
            )
        )


if __name__ == "__main__":
    main(sys.argv[1])
