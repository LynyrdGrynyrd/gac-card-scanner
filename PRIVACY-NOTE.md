# Card Scanner: privacy note for the Greater Akron Chamber
*Plain-English summary for the pilot. It describes how the software works, not a legal policy. Please review it with GAC leadership before using the scanner more widely.*

## What it collects
When staff scan a business card, the scanner keeps:
- a **photo of the card**, and
- the **details printed on it**: name, job title, company, email, phone, website, address, plus any notes a reviewer adds.

It also keeps the **text the scanner read** from the card (before any correction), the file name of the photo, a history of each card (who scanned, edited, approved, merged or exported it, when, and what was changed), and what somebody typed and has not saved yet (unsaved changes). It records staff sign-ins, including the computer's network address.

## Where it lives
Everything stays **on the one office computer that runs the scanner**, in its data folder and its backups. Unless an admin switches cloud reading on (see "What goes online"), no card data goes to the internet: no cloud service, no outside AI company, and nothing is sent to MC Trade automatically. The optional AI check runs on the same computer. (IT can set it up on another computer in the office for busy events; then the card photos and the text read from them go to that computer.)

## What goes online
Apart from cloud reading (below), the scanner itself uses the internet for two things. Neither sends any card data; as with any website, the other side sees the office's internet address.
- **Looking for a new version.** When it starts and once a day, the scanner asks GitHub whether there is a newer version. It never installs anything by itself. This is on by default; an admin can turn it off under **Admin → Settings → Advanced → Check for new versions once a day**.
- **Fetching the AI helper**, only if an admin presses **Download AI helper**. The files come from GitHub and Hugging Face.

**The one exception is cloud reading, which is off by default.** An admin can choose **Cloud service** under Admin → Settings → AI check → "Where cards are read"; it needs an API key and a ticked consent box. From then on, the photo of each card and the text read from it are sent to that service, which reads the card for the scanner. A card with a QR code is sent only if someone asks for it. The scanner names the service at the bottom of every page and in its Privacy note. Use a key whose project has billing switched on: on Google's free tier, what you send is used to improve Google's products and may be read by reviewers, and Google's terms say not to send personal information there. Your organisation is responsible for having permission to send the cards. The key is kept in the data folder, is never shown again and is not in the backups. Restoring a backup doesn't switch cloud reading on.

## Who can see it
Only Chamber staff with their own scanner login:
- **Reviewers** scan, check and approve cards, and export the approved ones. They see and export only the cards in their own batches. When a card of theirs looks like one in another batch, they are told that there is one, not whose it is.
- **Admins** see every card. They can also manage logins, change the privacy settings, archive batches, export unreviewed cards, read the audit log, and permanently delete a card.

Each person should use their own login and their own browser (or browser profile). The scanner warns you if your browser was signed in as someone else.

## How long it is kept
| What | How long |
|---|---|
| Card photos (and small cached thumbnails of them in `data/thumbs`, used by the review queue) | Deleted automatically after **30 days** (admins can change this); thumbnails are deleted together with the photo. The photo of a card that is still pending is kept until the card is decided |
| A photo or PDF that couldn't be read | Kept **1 day** so it can be tried again without sending it again, then deleted (whatever the setting above is) |
| Copies of exported files kept for re-download | Deleted after **30 days** |
| "Undo" copies of card details | Cleared after **2 days** (whatever the setting above is) |
| Unsaved changes | Deleted after **30 days**, or when the card is saved or deleted |
| The copy of the card database made when a new version of the scanner changes it | Deleted after **30 days**, and at once when a card is deleted permanently |
| Typed contact details | Kept, because they become part of the Chamber's contact records. Old batches can be archived (hidden), or a card can be **deleted permanently** |
| The MC Trade contacts file an admin uploads (it names existing members and contacts) | Kept until an admin removes it or uploads a newer one. It is not in the backups |
| Audit log and sign-in records | Kept for accountability. After a removal request the card's audit rows stay (who, what action, when, card number) but the personal details in them are removed |
| Test examples (`bench/corrections`) | **Off by default.** If an admin turns on "Keep corrected cards as test examples", a copy of the photo and approved details of each card a person corrected is saved there to measure accuracy. Those photos follow the card-photo period (30 days), and are deleted with the card on a removal request. |
| Private test set (`bench/real`) | Exists only if someone runs `bench/score_my_cards.py` to measure accuracy on your own cards. It holds copies of those photos and approved details on that computer, also after the 30 days. The scanner does **not** clean it: a deleted card leaves it at the next run of that script. On a removal request, run the script again or delete the folder. |

## Exports
Exported spreadsheets go to the staff member's **Downloads** folder. Treat them like any member list: don't email them outside the Chamber, and **delete them once they are imported into MC Trade**. Rows that were "approved anyway" are marked so they can be checked first.

## If someone asks to be removed
1. An admin finds the card in the scanner (search by name) and chooses **Delete permanently**. This erases the photo, the details, any test-example copy and any stored export copies, also where its details or its back photo were merged into another card. A file that is in use at that moment is removed later; the scanner says so and tries again every hour. If other copies of the card had been merged into it, the scanner lists them first: delete each of them too. The card's audit rows are kept for accountability (who scanned, approved or exported it and when) with the personal details (names, contact details, file names, notes) removed.
2. Also remove the person from **MC Trade**, and delete any exported spreadsheets that contain them.
3. The scanner's backups from before still hold the person. The message after the delete, and the audit log, say how many and until when. They run out by themselves (see Backups), and restoring one does not bring the person back. Copies of the backups that you made yourself have to be deleted by hand.
4. If the card was sent to a cloud service (see "What goes online"), ask that service to delete the photo and the text too, at the contact in its privacy policy. The history of the card names the service. It stays in the audit log after the delete, also when cloud reading has been switched off since.
5. Note the request in your usual records.

## Backups
The scanner makes one full backup every night, with all card photos and details. It keeps the newest **7**, and none for longer than **30 days**: older ones are deleted when the next backup is made. Only the newest one with cards in it always stays, in case the cards were lost by accident. So when the scanner is not used for a while, or backups are switched off, old ones stay until you delete them; and if you empty the scanner on purpose, delete its older backups yourself.

Store the backups as securely as the office computer. If you also back up the scanner's `data` folder or its backups in another way, keep those copies for no longer than 30 days. Restoring a backup keeps the data from before in a `before-restore` folder: delete it once the cards are checked.

## Good practice
- Turn on disk encryption on the scanner computer (BitLocker on Windows, FileVault on Mac).
- Use **Scan with phone** only on the office Wi-Fi, not on public networks: the photos go straight from the phone to the scanner computer, but they are not encrypted on the way.
- Remove logins for staff who leave (Admin → Reviewers → Deactivate).
