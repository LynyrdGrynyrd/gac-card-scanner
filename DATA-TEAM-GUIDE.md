# Card Scanner: Data team guide
*Greater Akron Chamber*

This guide covers what the data team does day to day. For first-time installation see **QUICKSTART.md**. The short version, with pictures, is in the app: **Help** at the top of every page.

## Contents
1. Accounts and roles
2. Scanning cards
3. The review queue
4. Reviewing a card
5. Duplicates
6. Undo and changing decisions
7. Exporting to MC Trade
8. Privacy, photo deletion and the audit log
9. Phones
10. Troubleshooting

---

## 1. Accounts and roles
| Role | Can do |
|---|---|
| **Reviewer** | Scan, review, approve and reject, export the approved cards of their own batches, add the back of a card, undo their own actions. A reviewer works with their own batches only |
| **Admin** | Everything a reviewer can, in every batch, plus: add and deactivate reviewers, reset passwords, confirm a blocked field, change settings, read the audit log, archive batches, export all batches at once, and **delete a card permanently** (removal requests) |

- Everyone signs in with their **own** account. Your initials are recorded on every card you approve or reject and appear in exports.
- Passwords need at least 10 characters. After 5 wrong attempts, sign-in pauses for 5 minutes.
- After **30 minutes** without a click you are signed out, with a warning one minute before. Edits you haven't saved are kept as a draft. Uploads are not interrupted. Use **Sign out** on shared computers.
- **Admin → Reviewers:** add a person (they get a temporary password), reset a password, deactivate someone who left (their past work stays in the audit log), or change a role.

![Reviewers](app/static/ui/help-img/23_admin_reviewers.webp)

## 2. Scanning cards
- **One card per photo is safest.** Lay the card flat on a dark, plain surface, fill the frame, and avoid glare.
- **Several cards on one photo or scanned page:** the scanner makes one card of each, but only if every card stands out clearly from a plain background: a plain dark table works; wood grain, or white cards on a white page, often doesn't. What is printed outside the cards it found becomes one more card, named **rest of the photo** or **rest of the page**. Count the cards afterwards.
- **This photo seems to hold more than one card** means the scanner could not cut the photo up, and the details of several people may be mixed. **Approve selected** skips such a card. Scan each card on its own, then reject the mixed one. If it really is one card (some cards name two people), check it against the photo and approve it as usual.
- A card photographed sideways or upside down is turned upright by itself.
- **This photo looks blurred. Take it again if you still have the card** (or: the text is very small, or hardly any text could be read) means many details may be wrong or missing. Take a new photo and reject the bad one. If the card is gone, fill it in from the photo as usual: the message blocks nothing. The phone shows it too, a few seconds after you send the card.
- Name each **batch** after the event. Batches let you review, export and archive one event at a time.
- Click **Scan** to choose photos (JPG, PNG, HEIC or PDF), or drag photos or a whole folder onto the box. **More** has **Choose a folder** and **Scan with phone**.
- Cards are read one after another. The screen shows how long your batch still needs. You can review earlier cards while later ones are being read.
- What the list says about a card: **Looks good**, **Needs a look** (check it against the photo) or **Blocked** (something must be fixed first).
- **Not added** means the photo was skipped, and says why: it isn't a photo, it is too small or blank, the file is empty, or it was **already scanned**. For an already scanned photo there is a link to that card and **Scan it anyway**.
- If a card has a **QR code** with contact details, the scanner reads it. Those fields show **from QR code** and are almost always correct.

## 3. The review queue
- Tabs: **Pending / Approved / Rejected / All** (with counts).
- Filters: **Batch**, **Needs attention**, **Duplicates**, **Needs admin**, **Not in an MC Trade file yet** (a CSV download does not count), and a search box. It finds a card by anything on it: name, company, job title, any email, phone number or note. Type the words in any order, with or without accents, or **#12** for card 12. Under **All batches** (admins) it searches every batch.
- The **Needs a look** column lists the reasons in words, for example *Name is required* or *May already be in MC Trade*.
- Your filters stay when you refresh the page.
- **Approve or reject several cards:** tick them, then **Approve selected** or **Reject selected**. Before anything changes, the scanner lists the cards that can't be approved yet. Those are skipped and stay pending. It also says how many cards have something to check. **Approve the other …** approves the rest and leaves those pending, so you can open them one by one. If you approve them all, the export counts them as **to check**. Open such a card to see the marked fields. To clear it, correct a field and **Save**, or click **Move back to pending** and approve the card again. **Save** without a change does not clear it.
- **AI check failed** or **AI check skipped** next to a card: “Looks good” is then only what the scanner says. **Not read by the AI** means that the AI was off when the card was scanned.
- When your other batches still have pending cards, a line under the list says how many, with a link to each batch.

## 4. Reviewing a card
- The photo is on the left, the fields on the right. Tap a field to see where it was read.
- **Compare every field with the photo, also the ones without a mark.** The scanner marks what it is unsure of (yellow, **Check**), but it can also be wrong without noticing. In a test on sharp photos of real cards, about **one field in six** without a mark was wrong. The AI check finds some of those, not all.
- Marks on a field: **from QR code**, **changed** (the scanner or the AI corrected it; hover to see what it read), **edited by XX**.
- **Approve** checks the card first and lists every problem at once.
  - **Must be fixed:** a blank first name, an email that isn't an email address, a phone number with a letter, too few digits or no area code, and any field with garbled text or program code in it. A reason doesn't help here. If the card really says so, press **Needs admin** in the red box; an admin can confirm some of these fields.
  - **Can be approved with a reason:** a card with no email and no phone, or a phone number of an unusual length. Click **Approve anyway** and type why. The reason is saved, and the card is marked to check in the export.
- Changing an **approved** card (or merging another card into it) checks it again. If it no longer passes, it goes back to **pending**, and the message says so.
- **Details that don't agree** (for example the email domain and the website) are listed above the fields.
- **Add back…** under the photo reads the other side of the card and fills only empty fields. If it shows another person's name, the scanner asks first.
- **More → History** shows who scanned, edited, approved, exported or undid what, and when.
- Keys (when not typing in a field): **Enter** approve · **R** reject · **→** or **J** next · **←** or **K** previous · **Ctrl+Z** (Mac: **⌘Z**) undo · **Esc** leaves a field.

## 5. Duplicates
1. **Same person?** The card looks like another scanned card, and you see both side by side.
   - **Same:** one card is kept, with the new details added. This one is rejected as a duplicate.
   - **Different:** both are kept.
   - In the **same batch**, the same photo, email or phone counts as scanned twice. Then you can only merge the two or reject one.
   - Cards are merged only within one batch. For a look-alike in another batch, say **Different** if it is another person. If it is the same person, reject the copy you don't need.
2. **May already be in MC Trade.** The scanner found the person in the list of MC Trade contacts.
   The box names everybody it may be, and says what the MC Trade file does with the card.
   - **"The MC Trade file leaves this card out until you say who it is"**: the email or the full name is the same as in GAC's real contacts file. Until somebody answers, the card is **left out of the import file** and the export counts it as **to decide**. Is it another person, for example a colleague who shares the office mailbox? Press **Somebody else: add as new**. The card then goes into the import file with a **Check** line. Is it the same person? Then change the contact by hand in MC Trade. You can do this on an approved card too, until it is exported. **Change** takes a choice back.
   - **"Already in MC Trade"**: the name and the email are both the same. The card stays out of the file, so nobody gets into MC Trade twice. Change the contact by hand in MC Trade.
   - **"Approve adds it as new, marked Check"**: only a similar name and company, or the same phone. The export lists it under **Check**.
   - If an admin has switched on **Allow updating existing contacts**, you can also choose **Same person: update their MC Trade contact**. Only the contact you saw is updated. If the contacts file is replaced and the card now matches somebody else, the scanner asks again.

If the person was approved or exported before in another batch, **Approve** asks once. Two cards of the same person in one batch block the export until you answer.

> "Already in MC Trade" is checked against a file. Until an admin uploads GAC's real contacts (**Admin → Settings → Contacts file**), it is a **sample** list of 5 made-up people, and no Profile IDs are filled in.

## 6. Undo and changing decisions
- **Undo** (top bar, or the *Undo* link in the message, or **Ctrl+Z**) takes back your **last changes since you signed in, for up to 2 hours**, in the batch you are working in: an approval, rejection, edit, merge, bulk action or archive. Press it again to go further back. A card that was exported since can't be undone.
- Later than that you can still correct a card: open it, then **Move back to pending**, or edit it and **Save**. An exported card can be edited, but not rejected.
- Changing an already approved or rejected card asks you to confirm and keeps the earlier decision in the history.

## 7. Exporting to MC Trade
1. Open **Export**. Your batch is chosen, and **Cards** says **Ready to export**.
2. Click **Preview** to see the rows and which cards are left out, and why. Nothing is marked as exported.
3. Click the big **Export** button, read the summary, then **Save**. The files go to **Downloads**. The **Next steps** box names the one to import:

| File | What it is for |
|---|---|
| `IMPORT-ME_GAC-MCTrade-new-….xlsx` | **Import this one in MC Trade.** One row per person, only the columns of MC Trade's template |
| `IMPORT-ME-UPDATES_GAC-MCTrade-…-UPDATES.xlsx` | Only when some cards update existing MC Trade contacts. A **separate** import |
| `NOT-FOR-IMPORT_…-READ-ME.txt` | What to check before importing |
| `NOT-FOR-IMPORT_…-SUMMARY.xlsx` | The same, as a table |
| `NOT-FOR-IMPORT_…-extra-columns.csv` | Everything the template has no column for (second email, note, reviewer, batch …) and the cards that were left out, with the reason |

4. **Look up in MC Trade** (under the Export button) shows for each card what the import would do: update, create or needs review. It works offline and sends nothing.
5. Import the file in MC Trade (Admin → Import Profiles). **Try two rows first:** an import can't be undone. Then **delete the files from Downloads**.

- People who were in an earlier import file are left out, so nobody is sent twice. A card edited after its export is left out too, unless an admin ticks **Include anyway**.
- Under **Format** there are also **Spreadsheet (CSV)** and **Contacts (vCard)** for Outlook or phones. These don't count as sent to MC Trade.
- **Export history** (bottom of the page) lists your exports. You can download a copy again while it is kept.
- An admin sets the phone style and the affiliation code under **Admin → Settings → Advanced**, and uploads GAC's own import template under **MC Trade files**.
- In the CSV files a cell that a spreadsheet would run as a formula starts with a `'`. Phone numbers such as `+1 330-555-0181` stay as they are.

## 8. Privacy, photo deletion and the audit log
- Read the **Privacy** note (link at the bottom of every page).
- **Admin → Settings → Photos & privacy:** card photos and the copies of exported files are deleted automatically after **30 days** (an admin can change each number). Photos of cards still pending are never deleted. The contact details stay. **Delete old photos now** does it at once.
- **Archive batch** (admins: Review queue → choose the batch) hides test or finished batches. Archived cards are not deleted: tick **Show archived** to look at them. They can't be changed or exported while they are archived. **Undo** puts the batch back for up to 2 hours. **Admin → Settings → Archive all test data…** hides every card at once. Don't count on **Undo** for that one: it doesn't work reliably when the cards are in more than one batch.
- **Admin → Audit log:** every sign-in, decision, edit, merge, export, download, undo, setting change and deletion, with who and when. Search it (for example `#17` for card 17), or **Download as CSV**. After a removal request the card's lines stay, without the personal details.
- **Keep corrected cards as test examples** (Settings → Advanced) is **off** by default. Turned on, it keeps a copy of corrected card photos in the `corrections` folder of the scanner's data; they are deleted on the same schedule as photos. To measure accuracy on your own cards, see *Your own cards, with one command* in `bench/README.md`.

![Audit log](app/static/ui/help-img/26_admin_audit.webp)

## 9. Phones
1. Open **Scan cards → More → Scan with phone** and scan the QR code with a phone on the **same office Wi-Fi**.
2. Take the photos on the phone. They arrive in a **batch of their own**, with the batch name you typed; if that name is already used, **(2)** is added. Click **Stop** when done. The code stops working 15 minutes after the last photo anyway, and after 4 hours at most.
3. The phone says the code has ended? Click **Scan with phone** again, scan the new code, go back to the first page on the phone and tap **Send card to computer** again: the photo is still there. With the same batch name the cards go into the same batch.
- Windows may ask about the firewall: allow **Private networks** only.
- An admin can switch phones off: **Admin → Settings → Phone scanning → Allow "Scan with phone"**.
- Not available when the scanner runs in Docker.

## 10. Troubleshooting
| Problem | Fix |
|---|---|
| Browser says "can't connect" | The scanner window was closed. Double-click start again. |
| Every card fails to scan | Tesseract isn't installed (the start window says so). This happens only when the scanner runs from the source code; the Windows and Mac apps include it. Ask IT to install it. |
| Scanning is slow | Leave the batch running and review the finished cards. For a busy event, tick **Skip the AI double-check** under **More** before you scan. |
| "Please sign in" appears | You were signed out after 30 minutes without a click, or an admin reset your password. Sign in again. |
| **Locked out** (no admin can sign in) | Windows and Mac app: on the scanner computer choose **File → Backups and passwords** in the menu of the scanner window, then **Reset password…**. Run from the source code: open a terminal in the scanner folder and run `.venv/bin/python -m app.admin reset-password <username>` (Mac) or `.venv\Scripts\python -m app.admin reset-password <username>` (Windows). Docker: `docker compose exec scanner python -m app.admin reset-password <username>`. With `create-admin <username> "Full Name"` in place of `reset-password <username>` these commands make a new admin. |
| Photo shows "Photo deleted" | Photos are deleted after the number of days set in Settings. The contact details are still there. |
| Need a backup | The scanner makes one every night while it runs. QUICKSTART.md says where the files are: copy that folder to another drive now and then. To put one back, choose **File → Backups and passwords** in the Windows or Mac app; the admin Help says how it is done in other installations. |

## "AI checking…" / "AI-checked"
- When the AI check is on, a local AI model reads every card a second time, in the background. It runs on this computer, and nothing is sent anywhere, unless an admin has switched on cloud reading (see below). You can keep working and never need to wait for it.
- **If nobody has worked on the card yet, the AI's reading fills in the form.** The review screen lists what it changed, with the earlier value. Those fields show **Check** until you edit them. To change a value, just edit it.
- **If you already worked on the card, nothing changes.** Differences appear as suggestions: use the AI's value or keep yours.
- A card with a QR code is not sent to the AI. A card with a photo of its back only gets suggestions.
- It takes about **3 minutes per card** on the office laptop, one card at a time. A card that would have to wait more than 4 hours is skipped and keeps what was scanned.
- The AI can be wrong too, so compare with the photo. You still approve every card.
- Use one browser per person. If someone else signs in in the same browser, open tabs show a red warning.

### When an admin has switched on cloud reading
It is off by default (Admin → Settings → AI check → "Where cards are read"). While it is on, the line at the top says **AI check: cloud**, for everyone.
- **What is sent:** the photo of the card and the text the scanner read from it. Not the file name, the batch, notes or who scanned it.
- **To whom:** the service named at the bottom of every page and in the Privacy note.
- **When:** soon after a card is scanned. Not if you tick **Skip the AI double-check** before you scan, and a card with a QR code only if someone presses **Check with AI**.
- **AI check: cloud, waiting** means that the service is limiting how many cards it takes. The cards wait and are read later, by themselves. If the service goes on refusing, they say so; use **Check with AI** later.
- **If someone asks to be removed:** the card's history says which service got the card. After **Delete permanently**, also ask that service to delete the photo and the text; its privacy policy says whom to write to. The audit log keeps the name of the service, so you can still look it up later.
