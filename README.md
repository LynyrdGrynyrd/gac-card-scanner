# GAC Card Scanner

**Photograph a stack of business cards, check what the scanner read, and export a clean contact list.**
A pilot made for the data team of the **Greater Akron Chamber**, for the pile of cards that comes back from every event. It
runs on one ordinary office computer, and no card photo or contact detail is sent to the internet, unless an admin switches on
the optional cloud reading (off by default).

**[Download for Windows or Mac](https://github.com/LynyrdGrynyrd/gac-card-scanner/releases/latest)** ·
[2-minute demo video](https://github.com/LynyrdGrynyrd/gac-card-scanner/releases/latest/download/GAC-Card-Scanner-demo.mp4) ·
[What's new](CHANGELOG.md)

![Review screen: the photo of a business card on the left, the details read from it on the right. Company and job title are yellow, because the scanner is not sure it read them right.](docs/screenshots/review.webp)

*Doubtful fields are yellow, marked "Check". Here the scanner lost the space in "Director of Engineering".*

| 1. Scan a batch | 2. Same person? | 3. Export |
|---|---|---|
| ![Scan page after reading a batch of six card photos: each one shows the name that was read; four are marked Needs a look, two Looks good.](docs/screenshots/scan.webp) | ![The question Same person? with two cards of one person side by side. Job title, phone, email and website differ and are highlighted. The buttons say Different and Same.](docs/screenshots/same-person.webp) | ![Export page: five rows of the batch are ready, with a large Export button and a Preview button below it.](docs/screenshots/export.webp) |

*All pictures: made-up people, the app's demo mode, AI off.*

## Results

| On 36 real business cards (360 fields) | Scanner alone | With the optional local AI |
|---|---|---|
| Fields read correctly | 274 (76%) | **331 (92%)** |
| Cards with name, email and phone all right | 22 | **32** |
| Wrong fields without a warning | 34 | **10** |
| Time per card | a few seconds | about 3 minutes on a laptop, in the background |

Read these numbers with their limits:
- **It is a small private set.** The 36 cards come from one pilot and show real people, so they can't be published and nobody outside
  can repeat the test. Source: [PR #36](https://github.com/LynyrdGrynyrd/gac-card-scanner/pull/36).
- **Other cards can score much lower.** 41 public cards from the US and Canada, old ones among them, scored 67% with an earlier
  version and its AI ([PR #31](https://github.com/LynyrdGrynyrd/gac-card-scanner/pull/31)).
- **Generated test cards score much higher** and are used only to catch regressions: 97% of the fields on the 48 cards the reading
  rules were developed on, 90% on 36 others (26 December 2026, without the AI). On 114 sharp photos of 57 printed cards from a public
  set (Stanford Mobile Visual Search, 2010), the scanner alone got 73% of the fields right, and only 20% of the photos completely
  right. That was measured with the reading rules of November 2026.
- **In all of these, a field that is not on the card and stays empty counts as right.**
- **That is why every card needs a look:** a person compares it with the photo and approves it.

The AI column is newer than version 0.4.15, the latest download in December 2026: there the AI suggests changes, and does not
fill in the form yet.

## How it works
1. **Scan.** Drop photos or a PDF on the page, or take the pictures with a phone on the same Wi-Fi. Two text readers and a set of
   rules find the name, title, company, email, phones, website and address. A contact QR code on the card is used when there is one.
2. **Check.** Every card waits in a review queue. Doubtful fields are marked, a likely duplicate is shown side by side, and values that
   can't be right block approval. The optional AI reads each card in full and fills in the form of cards nobody has touched yet.
3. **Export.** Approved cards become a spreadsheet (CSV), contacts (vCard), or an Excel import file for **MC Trade**, the
   Chamber's member database, based on its public import guide. The guide gives only a few of the column names, the others are a
   best guess, and the file has not been tried in the Chamber's own MC Trade yet. The scanner never writes to MC Trade itself.

Under the hood: Python (FastAPI), SQLite and plain JavaScript, with Tesseract and RapidOCR for the text. Architecture, tests, Docker and
demo mode: [docs/DEVELOPING.md](docs/DEVELOPING.md).

## How this was built
The project owner set the goals, the rules and the trade-offs. Most of the code was written by AI coding agents (Claude Code) working
under the rules in [CLAUDE.md](CLAUDE.md), and some changes were challenged by other AI models. Product decisions since November 2026
are written down in [DECISIONS.md](DECISIONS.md), with the reasons behind them. Every change runs the
[automatic tests](https://github.com/LynyrdGrynyrd/gac-card-scanner/actions/workflows/ci.yml).

## Download and install
Pick your file from the **[latest release](https://github.com/LynyrdGrynyrd/gac-card-scanner/releases/latest)**. The text readers are
included; there is nothing else to install.

| Your computer | File |
|---|---|
| Windows 10 / 11 (64-bit) | `GAC-Card-Scanner-Setup-x.y.z.exe` |
| Mac with Apple silicon (M1 or newer), macOS 14 or newer | `GAC-Card-Scanner-x.y.z-macos-arm64.dmg` |
| Mac with an Intel processor, macOS 15 or newer | `GAC-Card-Scanner-x.y.z-macos-x86_64.dmg` |

The installers are not code-signed yet, so Windows and macOS warn you the first time.

**Windows**
1. Double-click the file. If a blue **"Windows protected your PC"** box appears, click **More info → Run anyway**.
2. Click through the installer (no administrator rights needed). If Microsoft's WebView2 is missing, it
   is downloaded and installed too.
3. Open **GAC Card Scanner** from the Start menu. It has its own window. The first time, create the admin account.

**Mac**
1. Double-click the `.dmg` and drag **GAC Card Scanner** onto **Applications**.
2. Open it from Applications. macOS refuses the first time: click **Done**, go to **System Settings → Privacy & Security**, scroll down
   and click **Open Anyway**. (On macOS 14 you can also right-click the app and choose **Open** twice.)
3. The first time, create the admin account.

**Good to know**
- **Optional AI:** *Admin → Settings → Download AI helper (3 GB)*. Scanning works without it. It used up to
  6.4 GB of memory in a test: use it on a computer with 16 GB (at least 12 GB) and 5 GB of free disk space.
- **Your data** is in `%LOCALAPPDATA%\GAC Card Scanner` (Windows) or `~/Library/Application Support/GAC Card Scanner` (Mac);
  **File → Open data folder** shows it. Uninstalling the app keeps it: delete that folder and the `GAC Card Scanner Backups` folder next to it to
  remove the cards too. This can't be undone.
- **Removing it from a Mac**, with all cards:
  1. Quit the scanner (after a crash, restart the Mac first). Drag **GAC Card Scanner** from Applications to the Trash.
  2. In the Finder choose **Go → Go to Folder…**, enter `~/Library/Application Support`, and move `GAC Card Scanner` (cards, photos, AI helper)
     and `GAC Card Scanner Backups` to the Trash.
  3. Do the same with what macOS kept for the app's window, such as the sign-in. Not every Mac has all of these: `~/Library/WebKit/org.gac.cardscanner`,
     `~/Library/Caches/org.gac.cardscanner`, everything in `~/Library/HTTPStorages` that starts with `org.gac.cardscanner`,
     `~/Library/Preferences/org.gac.cardscanner.plist` and `~/Library/Saved Application State/org.gac.cardscanner.savedState`.
  4. Empty the Trash. Exports you saved, and copies of the backups on another drive or in Time Machine, stay until you delete them there.
- **File → Backups and passwords** puts a backup back, and gives an admin a new password when no admin can sign in.
- **File → Open in browser** opens the same scanner in your normal browser, for printing or if the window misbehaves.
- Guides for the people who use it: [QUICKSTART.md](QUICKSTART.md) and [DATA-TEAM-GUIDE.md](DATA-TEAM-GUIDE.md).

## Privacy
- **Card photos and contact details stay on the computer that runs the scanner.** No online text reading, no usage statistics.
- **What does go online:** when it starts and once a day, the app asks GitHub whether there is a newer version (an admin can turn this off). If an admin
  downloads the AI helper, it comes from GitHub and Hugging Face. Neither sends any card data.
- **Photos of approved and rejected cards, and the stored copies of exports, are deleted after 30 days** (an admin can change this). An
  admin can delete a card for good when someone asks. Details: [PRIVACY-NOTE.md](PRIVACY-NOTE.md).
- **This repository holds no real personal data.** Test, demo and screenshot cards are generated, with fictional people and 555 numbers.

It is made for one office, not for the open internet. Limits, and how to report a security problem: [SECURITY.md](SECURITY.md).

## License and credits
**GPL-3.0-or-later**, see [LICENSE](LICENSE). The license follows from a component the scanner uses to recognize first names,
[gender-guesser](https://github.com/lead-ratings/gender-guesser) (GPL-3.0). The Greater Akron Chamber name and logo are not covered by the
license; replace them in a fork.

Built on open source, above all [Tesseract](https://github.com/tesseract-ocr/tesseract), [RapidOCR](https://github.com/RapidAI/RapidOCR) with
[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) models, [zxing-cpp](https://github.com/zxing-cpp/zxing-cpp),
[python-phonenumbers](https://github.com/daviddrysdale/python-phonenumbers), [FastAPI](https://github.com/fastapi/fastapi),
[llama.cpp](https://github.com/ggml-org/llama.cpp) and [Qwen3-VL](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF). The full list with
licenses: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). What was tried and turned down: [OSS-SURVEY.md](OSS-SURVEY.md); research notes:
[RESEARCH.md](RESEARCH.md).
