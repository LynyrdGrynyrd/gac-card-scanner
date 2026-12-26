"""The licence texts of the Python packages that go into the desktop installers (used by gac.spec).

BSD, MIT and Apache licences ask for their text in copies of the program, and PyInstaller only brings the ones that one of
its hooks happens to collect. Some packages keep the text in their own folder instead of their metadata (cv2, onnxruntime),
so every file a package installed is looked at."""

import os, re
from importlib.metadata import distributions

_NAME = re.compile(r"licen[cs]e|copying|notice|copyright", re.I)
_TEXT = {"", ".txt", ".md", ".rst", ".apache", ".bsd"}


def licence_files():
    """[(file, folder inside the app)] for PyInstaller's `datas`: licenses/<package>/..."""
    out = []
    for d in distributions():
        for f in d.files or []:
            # "licenses": a package's collected third-party texts can have any name in there (pypdfium2: Apache-2.0.txt)
            if not (_NAME.search(f.name) or "licenses" in str(f.parent).lower()) or f.suffix.lower() not in _TEXT:
                continue
            src = str(f.locate())
            if os.path.isfile(src):
                sub = [p for p in f.parent.parts if p != ".." and not p.endswith(".dist-info")]
                out.append((src, os.path.join("licenses", d.metadata["Name"], *sub)))
    return sorted(set(out))
