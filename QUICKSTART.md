# Card Scanner: Quick start
*Greater Akron Chamber*

The Card Scanner turns photos of business cards into a contact list you can check and import into MC Trade. Everything runs on one office computer. Card photos and contact details are **never sent to the internet**.

---

## 1. Start the scanner (the person who looks after it)

**You need:** a Windows 10/11 (64-bit) PC or a Mac (macOS 14 or newer; Intel Macs need macOS 15), and about 5 minutes. Nothing else to install: the app includes the card-reading engine.

1. **Download the installer** for your computer from https://github.com/LynyrdGrynyrd/gac-card-scanner/releases/latest:
   - **Windows:** `GAC-Card-Scanner-Setup-x.y.z.exe`
   - **Mac with Apple silicon (M1-M4):** `GAC-Card-Scanner-x.y.z-macos-arm64.dmg`; **Mac with Intel:** `…-macos-x86_64.dmg`
2. **Install it.**
   - **Windows:** double-click the setup file. If a blue **"Windows protected your PC"** box appears, click **More info → Run anyway** (the installer isn't code-signed yet). No administrator rights needed.
   - **Mac:** open the `.dmg` and drag **GAC Card Scanner** onto **Applications**. Open it from Applications. The first time, macOS stops it because Apple hasn't checked the app. Close that message, then open **System Settings → Privacy & Security**, scroll down to **Security** and click **Open Anyway** (the button is there for about an hour). Confirm with **Open**; macOS may ask for your Mac password. After that it opens normally.
3. Open **GAC Card Scanner** (Start menu / Applications). It opens in its own window. The first time, it asks you to **create the admin account**.

![First-time setup](app/static/ui/help-img/00_first_time_setup.webp)

4. Go to **Admin → Reviewers** and add an account for each person on the data team. Give each person their username and temporary password; they choose their own password at first sign-in. Create **at least two admins**, so one can reset the other's password.

**Other ways to run it** (for IT; most offices don't need them): from the source code with `start.command` (Mac) / `start.bat` (Windows), which need Python 3.12 and Tesseract installed, or with Docker. See docs/DEVELOPING.md ("Run from source", "Run with Docker"). Then the scanner is at **http://localhost:8765** in your browser, and the black window must stay open while you work.

Backups: while it runs, the app makes a backup every night (or about 10 minutes after it starts, if it missed one) into a folder next to its data folder (Windows: `%LOCALAPPDATA%\GAC Card Scanner Backups`; Mac: `~/Library/Application Support/GAC Card Scanner Backups`). Copy that folder to another drive now and then. To put a backup back, choose **File → Backups and passwords** in the menu of the scanner window.

## 2. Scan cards (anyone with an account)

1. Open the **GAC Card Scanner** app (or, for a shared install, the address IT gave you) and sign in.
2. Optional: type a **batch name**, for example "Oct 15 Business After Hours".
3. Click **Scan** and choose the photos (JPG, PNG, HEIC or PDF), or drag photos or a whole folder onto the box. **Choose a folder** is under **More**.
4. Watch each card being read. **Needs a look** = check it against the photo. **Blocked** = something must be fixed first. **Not added** = skipped, with the reason (blank photo, not a photo, or already scanned).
   If you really want a second copy of an **already scanned** photo, click **Scan it anyway** on that row.

You see your own batches. An admin sees everyone's.

![Scanning a batch](app/static/ui/help-img/02_scan_page.webp)

## 3. Review and approve

Click **Review batch →**. On each card, compare **every field** with the photo and fix anything wrong, then **Approve** (**Enter**) or **Reject** (**R**). The arrow keys move to the next and previous card, and **Undo** (Ctrl+Z, on a Mac ⌘Z) takes back your last change.

![Review screen](app/static/ui/help-img/06_review_card.webp)

- **Yellow** = check this field against the photo. **A field without a mark can be wrong too:** on sharp photos of real cards, about one field in six without a mark was wrong. So read every field, not only the yellow ones.
- **Red box** = fix this first. A card without a first name, or with an email or phone number that can't be right, can't be approved. If the card really says so, press **Needs admin** in the red box.
- The optional **AI check** reads each card a second time, in the background, about 3 minutes per card on the office laptop. If nobody has worked on the card yet, it fills in the form and shows what it changed; if you already did, it only makes suggestions. It can be wrong as well, so compare with the photo. You don't need to wait for it. It runs on this computer, unless an admin switched on cloud reading: then the photo and the text of each card go to that service.
- **from QR code** means the detail came from the card's QR code, which is very reliable.
- **Same person?** means the card looks like another one. Answer **Same** (one card is kept, with the new details added) or **Different** (both are kept).

## 4. Export for MC Trade

1. Open **Export**. Your batch is chosen, and **Cards** says **Ready to export**.
2. **Preview** shows the rows and which cards are left out. **Look up in MC Trade** shows what the import would do for each card. Neither changes anything.
3. Click the big **Export** button, then **Save**. The files go to your **Downloads** folder.
4. Import only the file that starts with **`IMPORT-ME_`** in MC Trade; the **Next steps** box names it. If there is also one that starts with `IMPORT-ME-UPDATES_`, that is a separate import. Files that start with `NOT-FOR-IMPORT_` are for reading: open the READ-ME first.

The first time, an admin uploads GAC's own import template (**Admin → Settings → MC Trade files**), and you import **two rows first**. DATA-TEAM-GUIDE.md explains each file.

![Export](app/static/ui/help-img/19_export_page.webp)

## Using a phone (optional)
Open **Scan cards → More → Scan with phone** and scan the QR code with a phone on the same office Wi-Fi. The phone takes the photos and sends them to this computer. Nothing to install (details: docs/PHONE-MODE.md). It doesn't work when the scanner runs in Docker.

## Help
- **Forgot password:** ask an admin (Admin → Reviewers → Reset password).
- **No admin can sign in:** on the scanner computer, choose **File → Backups and passwords** in the menu of the scanner window. (Docker or source code: "Locked out" in DATA-TEAM-GUIDE.md.)
- **New version:** **Admin → Settings** says when there is one. Close the scanner, download the installer and install it as in part 1. Your cards and settings stay.
- **Something looks wrong:** take a screenshot and note the card number (#).
