# Third-party notices
GAC Card Scanner is licensed **GPL-3.0-or-later** (see `LICENSE`). It is built on the open-source components below; each one keeps its own license. The desktop installers and the Docker images ship this file and `LICENSE`.

**Where the license texts are:** in the desktop apps (versions after 0.4.15) in the app's `licenses` folder, one folder per Python package (`packaging/licence_files.py` collects them when the app is built), and Tesseract's in the `tesseract` folder. In a source install and in the Docker images they are where the package manager puts them: in each package's `*.dist-info` folder, and for OpenCV and ONNX Runtime in `cv2/` and `onnxruntime/`. Three packages come without a text of their own: gender-guesser (GPL-3.0, see `LICENSE`), RapidOCR and flatbuffers (Apache-2.0, apache.org/licenses/LICENSE-2.0.txt). For everything else, see the linked project.

**GPL components:** gender-guesser (GPL-3.0), the x265 encoder inside the pillow-heif wheel (GPL-2.0-or-later) and, in the **Mac app only**, the FFmpeg inside the OpenCV wheel (built as GPL-3.0-or-later) with x264, x265, Rubber Band and vid.stab (all GPL-2.0-or-later). They are compatible with the project's own GPL-3.0-or-later license. Anyone who redistributes the installers or images must follow GPL-3.0. The source of the scanner itself is this repository at the release tag; the source of the GPL and LGPL libraries is listed under "Source code of the GPL and LGPL libraries" below. GPL/AGPL components are flagged whenever they are added (see OSS-SURVEY.md; for example paperless-ngx GPL-3.0 and MinerU AGPL-derived were reviewed for ideas only, and no code was copied).

## Python runtime dependencies (requirements.txt)
The exact version of every package is in `requirements.lock.txt`.

| Component | License | Project |
|---|---|---|
| FastAPI | MIT | github.com/fastapi/fastapi |
| Starlette | BSD-3-Clause | github.com/Kludex/starlette |
| Pydantic | MIT | github.com/pydantic/pydantic |
| Uvicorn | BSD-3-Clause | github.com/encode/uvicorn |
| python-multipart | Apache-2.0 | github.com/Kludex/python-multipart |
| pytesseract | Apache-2.0 | github.com/madmaze/pytesseract |
| phonenumbers (port of Google libphonenumber) | Apache-2.0 | github.com/daviddrysdale/python-phonenumbers |
| Pillow | MIT-CMU (HPND) | github.com/python-pillow/Pillow |
| openpyxl | MIT | foss.heptapod.net/openpyxl/openpyxl |
| NumPy | BSD-3-Clause (+ bundled 0BSD/MIT/Zlib/CC0 parts) | github.com/numpy/numpy |
| OpenCV (opencv-python) | Apache-2.0; the wheel bundles third-party libraries listed in `cv2/LICENSE-3RD-PARTY.txt`, including FFmpeg and, in the Linux wheel, Qt 5 (LGPL-3.0). FFmpeg is LGPL-2.1-or-later in the Linux wheel and, as OpenCV states in that file, in the Windows wheel. In the **macOS wheel** it is a build with the GPL parts switched on (GPL-3.0-or-later) and comes with **x264**, **x265**, **Rubber Band** and **vid.stab** (GPL-2.0-or-later) and about 90 other libraries (LGPL or permissive) | github.com/opencv/opencv-python |
| ONNX Runtime (onnxruntime) | MIT (third-party notices in `onnxruntime/ThirdPartyNotices.txt`) | github.com/microsoft/onnxruntime |
| RapidOCR (rapidocr-onnxruntime) + bundled PP-OCR ONNX models (PaddleOCR) | Apache-2.0 | github.com/RapidAI/RapidOCR, github.com/PaddlePaddle/PaddleOCR |
| zxing-cpp | Apache-2.0 | github.com/zxing-cpp/zxing-cpp |
| cryptography | Apache-2.0 OR BSD-3-Clause | github.com/pyca/cryptography |
| RapidFuzz (duplicate matching) | MIT | github.com/rapidfuzz/RapidFuzz |
| qrcode (phone-mode pairing QR code, app/phone.py) | BSD-3-Clause | github.com/lincolnloop/python-qrcode |
| **gender-guesser** (first-name lexicon for name ordering, app/parser.py) | **GPL-3.0** (the code) | github.com/lead-ratings/gender-guesser |
| - **nam_dict.txt** (the list of first names inside gender-guesser) | **GFDL-1.2-or-later**, no invariant sections or cover texts. Copyright 2007-2008 Jörg Michael. Used unchanged; a changed list must be published under the same license. License text: `app/static/licenses/GFDL-1.2.txt` | in the gender-guesser package |
| **pillow-heif** (HEIC/HEIF photo input, app/formats.py) | **GPL-2.0-or-later** as shipped (the binary wheel bundles the **x265** encoder); Python bindings BSD-3-Clause | github.com/bigcat88/pillow_heif |
| - **libheif** (bundled in the pillow-heif wheel) | **LGPL-3.0** | github.com/strukturag/libheif |
| - **libde265** (bundled in the pillow-heif wheel) | **LGPL-3.0** | github.com/strukturag/libde265 |
| - **x265** (bundled in the pillow-heif wheel) | **GPL-2.0-or-later** | bitbucket.org/multicoreware/x265_git |
| pypdfium2 (PDF input, app/formats.py) | Apache-2.0 / BSD-3-Clause; bundles PDFium (BSD-3-Clause / Apache-2.0) and its deps (FreeType, ICU, libjpeg-turbo, OpenJPEG, libpng, zlib, lcms: permissive) | github.com/pypdfium2-team/pypdfium2 |

### Installed with them (transitive packages in requirements.lock.txt)
First listed with `pip-licenses` from a clean install of `requirements.lock.txt`; `tests/unit/test_guides.py` checks that no locked package is missing here.

| Package | License | Needed by |
|---|---|---|
| annotated-doc | MIT | fastapi |
| annotated-types | MIT | pydantic |
| anyio | MIT | starlette |
| cffi | MIT-0 | cryptography |
| click | BSD-3-Clause | uvicorn |
| colorama (Windows only) | BSD-3-Clause | qrcode, click |
| et-xmlfile | MIT | openpyxl |
| flatbuffers | Apache-2.0 | onnxruntime |
| h11 | MIT | uvicorn |
| idna | BSD-3-Clause | anyio |
| opentelemetry-api | Apache-2.0 | fastapi |
| packaging | Apache-2.0 OR BSD-2-Clause | onnxruntime, pytesseract |
| protobuf | BSD-3-Clause | onnxruntime |
| pyclipper | MIT (Clipper library: BSL-1.0) | rapidocr-onnxruntime |
| pycparser | BSD-3-Clause | cffi |
| pydantic-core | MIT | pydantic |
| PyYAML | MIT | rapidocr-onnxruntime |
| shapely (bundles GEOS, LGPL-2.1) | BSD-3-Clause | rapidocr-onnxruntime |
| six | MIT | rapidocr-onnxruntime |
| typing-extensions | PSF-2.0 | pydantic, fastapi, ... |
| typing-inspection | MIT | pydantic, fastapi |

### Source code of the GPL and LGPL libraries
They come inside the ready-made packages (wheels) of OpenCV and pillow-heif from pypi.org, unchanged. The versions below were read from opencv-python 5.0.0.93 (macOS, Apple silicon) and pillow-heif 1.9.0.
- FFmpeg in the macOS OpenCV wheel: 7.1.1, built by Homebrew: ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz
- x264 (library version 164): code.videolan.org/videolan/x264
- x265 (library version 215 in OpenCV, 217 in pillow-heif): bitbucket.org/multicoreware/x265_git
- Rubber Band: breakfastquay.com/rubberband; vid.stab: github.com/georgmartius/vid.stab
- libheif 1.23.7: github.com/strukturag/libheif; libde265: github.com/strukturag/libde265
- FFmpeg and Qt 5 in the Windows and Linux wheels: built by the OpenCV project, see github.com/opencv/opencv-python and github.com/opencv/opencv_3rdparty
- GEOS (in shapely): github.com/libgeos/geos

## Desktop installers (Windows .exe, macOS .dmg): also bundled
| Component | License | Notes |
|---|---|---|
| CPython 3.12 (the Python runtime, with its standard library and the libraries it ships: OpenSSL, SQLite, zlib, libffi, expat, bzip2, xz/liblzma, mpdecimal) | PSF-2.0 (OpenSSL: Apache-2.0; SQLite: public domain; the others MIT/BSD-style) | python.org; license text: docs.python.org/3/license.html |
| PyInstaller bootloader (the small program that starts the bundled app) | GPL-2.0-or-later **with the bootloader exception**, which allows distributing it with programs under any license | pyinstaller.org. PyInstaller itself is only a build tool and is not shipped; the runtime hooks from pyinstaller-hooks-contrib that are bundled are Apache-2.0 |
| pywebview (the app window) | BSD-3-Clause | github.com/r0x0r/pywebview. With it: bottle (MIT), proxy_tools (MIT), typing_extensions (PSF-2.0); on Windows pythonnet + clr_loader (MIT), on macOS PyObjC (MIT) |
| **Tesseract OCR** 5 + eng/osd traineddata | Apache-2.0 | github.com/tesseract-ocr/tesseract. **Bundled** with the libraries it is built with: Leptonica (BSD-2-Clause-style), libarchive, libpng, libjpeg-turbo, libtiff, libwebp, OpenJPEG, giflib, zlib, ICU and others (permissive licenses), and in the Windows build also the DLLs of the training tools (Pango, cairo, GLib, HarfBuzz, FreeType, fontconfig: LGPL-2.1+/MIT/FreeType licenses). Windows: the UB-Mannheim build; its documentation and license files are in the app's `tesseract` folder. macOS (since 0.4.14): Tesseract 5.5.4 built from source with Leptonica 1.87.0 and libpng 1.6.59 into one program (system zlib), language data from Homebrew; their license files are in `tesseract/licenses/` |
| Microsoft Edge **WebView2** Evergreen bootstrapper (Windows installer only) | Microsoft software license terms (proprietary; Microsoft allows redistributing the bootstrapper with applications) | Runs only when the WebView2 runtime is missing and installs it from Microsoft. Not covered by the GPL. macOS uses the system's WKWebView |
| Inno Setup (the Windows installer and uninstaller engine) | Inno Setup License (permissive) | jrsoftware.org/isinfo.php |

## Docker images (Dockerfile, Dockerfile.space)
Based on the official `python:3.12-slim` image (Debian). Tesseract, its English data and Leptonica come from Debian packages (Apache-2.0 / BSD-2-Clause-style); each Debian package's license is in `/usr/share/doc/<package>/copyright` inside the image. The Python packages are the ones in requirements.lock.txt (above).

## Optional AI double-check (downloaded on request, NOT bundled)
| Component | License | Notes |
|---|---|---|
| llama.cpp `llama-server` (with ggml) | MIT | github.com/ggml-org/llama.cpp. The desktop AI helper and the demo Space download a pinned release and check its SHA-256. The JSON-schema-to-grammar feature is used for strict VLM output |
| **Qwen3-VL-4B-Instruct** (GGUF Q4_K_M + mmproj Q8_0; default model) | Apache-2.0 | huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF (pinned revision, SHA-256 checked) |
| Qwen2.5-VL-3B-Instruct (documented fallback only, `GAC_VLM=qwen25-3b`) | **Qwen Research License: non-commercial / research use only** | do not use for Chamber operations without checking the license |

## Development, build and test tools (not shipped)
pytest (MIT), httpx (BSD-3-Clause), ruff (MIT), pip-audit (Apache-2.0), uv (MIT OR Apache-2.0), pip-licenses (MIT), PyInstaller (GPL-2.0-or-later with the bootloader exception; build tool), Playwright (Apache-2.0), axe-playwright-python (MIT) with the axe-core it carries (MPL-2.0). The experiments in iteration 10 also used GLiNER (Apache-2.0; the urchade *-v2.1 weights are Apache-2.0), docTR (Apache-2.0), RapidOCR v3 (Apache-2.0), rembg (MIT), usaddress (MIT), probablepeople (MIT) and PyTorch (BSD-3-Clause). None of them was adopted, so none is shipped.

## Public repository and demo
- **This project's own code is licensed GPL-3.0-or-later** (see `LICENSE`). That choice is compatible with gender-guesser (GPL-3.0) and with every other dependency above (MIT, BSD, Apache-2.0, HPND, PSF, LGPL are all GPL-3.0-compatible).
- **Fonts:** Lato (app/static/fonts) and the fonts in tests/fonts are SIL Open Font License 1.1 (Google Fonts); they keep that license.
- **Greater Akron Chamber name and logo** (`app/static/brand/GAC_logo.png`) are the Chamber's marks. They are **not** covered by the GPL; forks should replace the logo and name.
- **MC Trade / MemberClicks** is a trademark of its owner; this project only produces import files in its documented layout and is not affiliated with or endorsed by it. Snapshots of its API documentation were removed from the public repository.
- **Test and demo cards** (tests/cards, tests/synth2, qa/fixtures) are synthetic, generated by tests/gen_*.py with fictional people and 555 numbers. Real card photos used during the pilot benchmark (Wikimedia Commons) are **not** included; `bench/fetch_commons.py` can download a benchmark set yourself (check each file's license).
- **Hugging Face Space:** `Dockerfile.space` downloads llama.cpp (MIT) at build time and `space/start.sh` downloads Qwen3-VL-4B-Instruct GGUF (Apache-2.0) at start, both pinned and SHA-256 checked; neither is stored in this repository.
