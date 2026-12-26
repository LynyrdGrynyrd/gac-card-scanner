# Scan with phone (phone mode)

**What it does:** on *Scan cards*, open **More** and click **📱 Scan with phone**. A QR code appears. Scan it with a phone on the same
Wi-Fi; the phone opens a small page where you photograph the front (and optionally the back) of each card and tap
**Send card to computer**. Cards land in this computer's job queue / review queue, in a batch of their own with the
batch name typed on *Scan cards* ("(2)" is added if that name is taken), attributed to the person who showed the QR code.
A new code from the same person with the same batch name goes on in the same batch, for 12 hours after its first card.
Another name typed on the phone starts another batch, also between two cards. The phone remembers that name until a code
with another batch name is scanned.

**How long a code works:** 15 minutes, and each photo that arrives starts the 15 minutes again, up to 4 hours after the code
was shown. When it has ended, the phone keeps the photo and says so: show a new code, scan it, go back to the first page
on the phone and tap **Send card to computer** again. If the phone opens the new code in another browser than the first page, take the photo again there.

**If the computer restarts during a send**, reopen the scanner and show a new code under the same account and batch name. Check the batch on the computer before resending. The new phone page only shows photos sent through that pairing. If a retry says the photo is already there, check the original in the batch. Finish by counting the cards against the stack and checking both sides where applicable.

## Security model
- The main app keeps listening on `127.0.0.1` only. Clicking "Scan with phone" starts a **second, upload-only server**
  on this computer's LAN address, port **8766** (`PHONE_PORT`). It stops at once when you click **Stop** or when an admin
  turns phone mode off, and 5 minutes after the last code has expired. In those 5 minutes it accepts no photo; it only
  tells the phone to scan a new code.
- A code expires 15 minutes after the last photo (`PHONE_TOKEN_MINUTES`), at the latest 4 hours after it was shown
  (`PHONE_MAX_MINUTES`). A phone that gets lost can add photos until then, but only from the same network address: click
  **Stop**. Signing out on the computer does not end the code.
- That server answers only: the phone page, its icons/manifest/service worker, `POST /m/api/upload`, and the progress
  (state words only) of that phone's own uploads. No card data, queue, exports or admin pages are reachable.
- Pairing token: 128-bit random, single live code per user, moved into an HttpOnly SameSite=Strict cookie on first open
  (removed from the address bar). Expired/invalid tokens are refused; >10 bad attempts/min from one IP → 1-minute block.
- Uploads need a same-origin `Origin` header + a CSRF double-submit header; max 20 cards/min and 300 per code
  (`PHONE_RATE_PER_MIN`, `PHONE_MAX_UPLOADS`); same 25 MB / image-format / duplicate-photo checks as the desktop.
- Admin → Settings → "Allow Scan with phone" turns the feature off (and closes any open code at once). Default: allowed,
  but nothing listens on the LAN until someone shows a QR code. Each QR shown is written to the audit log.
- The firewall may ask to allow incoming connections the first time (Windows Defender / macOS). Allow on **private** networks only.
- `PHONE_HOST=<ip>` overrides the auto-detected LAN address (e.g. a computer with several network cards).

## Camera limitations over plain http (no HTTPS on the LAN)
Browsers only allow **live camera access (`getUserMedia`) and service workers in a secure context** (https or
localhost). The LAN page is plain http, so:
- The phone page uses `<input type="file" accept="image/*" capture="environment">`: tapping **📷 Front** opens the
  phone's normal camera app (iOS Safari, Android Chrome) and works over http. This is the normal path.
- Live preview with a "card fills the frame" guide (turns green; lightweight edge check, no library) is used
  automatically only when the page *is* in a secure context. The phone listener itself never uses https (`app/phone.py`;
  the `certs/` folder is for the main app only), so today this doesn't happen on a phone.
- Edge detection / perspective crop is done on the computer after upload (`ocr.crop_card`), so a slightly tilted photo is fine.
- "Add to Home Screen" works from the browser menu (manifest + icons are served). Without a secure context the service
  worker doesn't run, so it behaves like a bookmark (needs the computer to be on and a fresh QR code after expiry).
- jscanify (MIT) was evaluated for in-browser edge detection; it needs OpenCV.js (~8–10 MB, Apache-2.0) on the phone and,
  without live preview over http, would only run on the still photo, which the server already crops. Not bundled.

## Docker
Phone scanning is **not available** in Docker. The phone listener opens on the same address that goes into the QR code.
A container on Docker's own network can't listen on the computer's address, and phones can't reach the container's
address, so publishing port 8766 or setting `PHONE_HOST` doesn't help. Use the desktop app or the normal start scripts
for phone scanning.

## Troubleshooting
- "No Wi-Fi connection found. Connect this computer to Wi-Fi.": the computer has no network address.
- "Couldn't start phone scanning. Restart the scanner or ask IT.": the port is taken, or `PHONE_HOST` is not an address
  of this computer.
- Phone can't open the link: phone on guest Wi-Fi / client isolation, or firewall blocking port 8766.
- "This pairing has expired": show a new code (a code lasts until 15 minutes after the last photo, at most 4 hours).
- "Can't reach the computer" on the phone: the phone left the Wi-Fi, or the code ended more than 5 minutes ago. The photo is
  still on the page: connect again or scan a new code, go back to the page and tap **Send card to computer** again.
