# Changelog

## Unreleased

### Review and pilot results
- On a pending card, **Check another reading** compares one or two more photos of the front. See where the views agree, check the crops and choose each change. The scanner keeps no extra photos with the card.
- **Email and company on this photo** uses two small local models to find other printed readings, including employers split across two lines. Choices only enter the form when you select them.
- Optional [Japanese and Korean readings](docs/LANGUAGES.md) can show names, organizations, roles, departments and addresses in the printed script.
- After you save a card, Approve and Reject stay disabled until the card is ready. A quick click can no longer land on a button that looks ready but ignores the decision.
- Select a field in **To check** to move to it and zoom in when the photo has a matching crop. Editing one field leaves the other reminders in place. Restoring the original value brings its reminder back.
- **Admin → Quality** shows where staff edited approved cards, how many bulk approvals carried a Check and how long individual approvals took. Choose an active or archived batch and calculate verified contacts per staff-hour.
- Open an accuracy report in the Quality tab to compare the scanner with local AI. The report stays in your browser. Edit counts alone cannot tell you how many cards were right.
- The [accuracy tool](bench/README.md) can estimate how many AI checks could be skipped and replay that choice on the same photos. This leaves scanning preferences unchanged. Phone types must now match exactly, including home and work.
- The photo reader uses fewer processing threads by default on supported systems to reduce the time spent waiting for a scan.

### Reading business cards
- The scanner recognizes more job titles printed separately from a name. It leaves uncertain readings for review and skips some advertising phrases and domain-matched company names when looking for a job title.
- A vCard QR code can now supply a phone extension from a telephone link. Different extensions on the same main number stay separate, and conflicting printed numbers remain available for review.
- If the scanner misses a small QR code, it can retry on a sharpened close-up. Clear codes read on the first pass skip the extra processing. Retake a photo if part of the code is outside the frame.
- The review screen explains when a phone extension appears cut off, a label is in doubt or the cropped photo shows a different number. A field at the edge of a clipped photo can need a check even when both readers agree.
- Missing contact details appear once in the review summary. A missing phone reminder now appears beside the phone field.
- The scanner checks tiny email periods against the photo. It can restore a split mailbox or a missing website dot when other text on the card confirms the reading. Recovered contact details stay marked for review.
- The scanner keeps more company names with ampersands intact, separates more job titles from names and departments, and keeps phone labels out of postal addresses. A cropped reading can restore a street separated from its city by a website.
- When a stylized name is hard to read, the scanner can try the name line again at two sizes. A different spelling needs support from the card and its email. The form marks recovered names for review. A clear name confirmed by both readers takes priority over a conflicting mailbox.
- The scanner separates more job titles from departments and recognizes additional cases where a space cuts an email or a web address in two. A second reading can also help recover a street, phone extension or phone label. Check these fields against the original photo.
- A warning asks for a wider photo when contact text appears to run off the edge. Differences between the full photo and the cropped card can now flag job titles, website endings, phone types and extensions.
- The local score tool can compare the same approved photos with and without the AI helper. It reports how many readings improved and how many got worse. See [the accuracy guide](bench/README.md).

### Review, phone recovery and MC Trade
- Export shows the selected format, **Preview**, the template used and whether the scanner could compare with a contacts file. The row count says how many have flags. Reviewers can see the same checks before saving and in the saved instructions.
- **Next steps** puts the two-profile trial first and names only workbooks with rows. For an updates-only export, skip the empty new contacts workbook. If a save stops, retry the missing files from the same export. The offline lookup now points flagged updates to the updates workbook.
- A standalone social handle no longer lowers email confidence or shows up as the email crop. Conflicting readings of an address still appear for comparison. Older scans keep their stored confidence.
- If the scanner restarts while reading the first phone photo, reconnecting under the same account and batch name finds that photo. A retry after a lost reply can no longer start a second batch for it. Other reviewers' batches with the same name stay separate.
- If a queue refresh fails, the page shows that progress may be stale and retries automatically. The selection, filter and keyboard focus stay in place. The browser skips downloading the rows again when a batch is unchanged. On first setup the cursor starts in the full name field.
- AI wait estimates use completed checks on this computer. While the scanner measures, it shows queue progress. It warns when an automatic check may hit the wait limit and distinguishes a skipped check from a completed one. Counting waiting cards now uses one database query for up to 500 cards.

### Checking the pilot
- Scoring reports show median and p95 reading times, time on the final approval visit when recorded, contact matches and correct printed values marked for review. Reopened cards and old copies outside the named batch no longer count in that batch's score.
- The memory test starts with 100 visible synthetic cards by default. It checks that requests succeed and refuses a passing verdict with too few samples. A separate phone exercise covers interrupted sends, restart, deletion and restore with 20 synthetic photos. See [the benchmark guide](bench/README.md).

### The AI reads every card and fills in the review form
- **The AI double-check now reads every card in full**, not only the cards the scanner was unsure about (cards read from a QR code are still skipped). On a card nobody has worked on, **its reading fills in the review form**. Fields where the scanner and the AI disagree show **Check**, and so does every field the AI changed, until you edit it. The review screen lists what the AI changed (earlier value and AI value). To change a filled-in value, just edit it. A person still approves every card.
- If someone already edited, confirmed or started typing into the card, or the card was decided, exported, archived, merged or changed while the AI was reading, nothing on the card changes: the AI's values appear as suggestions, as before.
- A card you have open updates by itself when the AI finishes. Typing you have not saved is kept (it is now also kept on the server a moment after you type, so the AI does not overwrite it).
- On a test of 36 real cards this reads 331 of 360 fields correctly, against 274 for the scanner alone and 293 for the earlier AI double-check with every suggestion accepted.
- The AI line now waits up to 4 hours (it was 30 minutes) before skipping a card, because a stack of 38 cards takes about 1 hour 45 minutes. A card skipped this way keeps its scanned values. Set `AI_MAX_WAIT` (seconds) to change it.

- The scanner reads lines in batches and keeps both parts of a name recovered from a cropped photo.
- When two OCR readings disagree about an email, the review form shows the readings and the matching part of the original photo when available.
- A source-only PP-OCRv6 pilot and expanded benchmarks support comparing complete cards, missed warnings, scan speed, memory and time spent reviewing.
- Large phone photos scan faster. The scanner now looks only for QR codes on the photo instead of every kind of barcode; on a 12-megapixel photo with no code that search took longer than reading the text. Other 2D codes (Data Matrix, Aztec, PDF417) are no longer read.
- A card detail longer than 1,000 characters is refused with a message. Before, one extremely long word pasted into a field (tens of thousands of letters) could keep the scanner busy for more than 10 seconds.
- The MC Trade dry run (`mctrade-dryrun/dryrun.py`) marks a card NEEDS REVIEW again when the export's Check column has a note (for example "APPROVED ANYWAY"). Since v0.3.0 the export called that column Check while the dry run still looked for NeedsAttention, so those cards went into its plan without a review note. It also finds the extra-columns file and the updates file under the names they are downloaded with (NOT-FOR-IMPORT_… and IMPORT-ME-UPDATES_…). Before, it read no Check notes from a real download. Keep the files of one export in the same folder; if the extra-columns file is missing, the dry run says which notes it could not read.
- The "Same first and last name as MC Trade contact" hint always uses the contacts file loaded now. Before, after an admin removed the contacts file and loaded another, it could (rarely) still name someone from the removed file.
- The memory guard now works in the Windows and macOS apps, and `/health` shows the memory in use (`rss_mb`) there. Before, both read memory in a way that only works on Linux, so the guard never dropped its caches on a desktop computer and `/health` said `null`.
- Names are now compared one way everywhere. Accents, capitals and punctuation never make two names different (José O'Brien and Jose OBrien get the "Same first and last name" hint), and letters such as ł, ø, đ, æ and ı count as their plain spelling (Łukasz = Lukasz, Søren = Soren), so a second card of the same person at the same company is stopped at Approve. Łukasz Nowak and Ukasz Nowak at one company are two people, and a name in Chinese or Cyrillic is now checked against the MC Trade contacts. Before, four checks each had their own rule. Export records made by older versions are left as they are. Delete on request also removes the person from export records that older versions wrote.

### Smaller fixes
- The "Check, same name" line in an export's READ-ME shows the name as it is on the card (José O'Brien), so you can search for it in the files.
- The Windows and macOS apps now notice when the computer is short of memory. A new read then waits up to a minute ("Waiting for memory…") and goes ahead; the reads of the next 15 minutes start at once. Before, only Linux checked this.
- If the check for problems on a card fails, the card is shown as Blocked with "This card could not be checked". Before, it looked fine in the list and Approve ended in an error.
- When the computer runs out of memory while reading a PDF or an iPhone (HEIC) photo, the message no longer says that the file is damaged. Reading a PDF with several pages needs less memory.
- Admin → Settings says "Couldn't check this now. Reload the page to try again." when the AI, template or contacts status can't be read. Before, the line stayed empty or on "Checking…".
- The Undo button and its message give the time that is set with `GAC_UNDO_MINUTES`. Before, the message always said 2 hours.
- `scripts/serve.sh` now uses https when `certs/cert.pem` and `certs/key.pem` are there, like the other ways to start the scanner. **If you start the scanner this way and have a certificate, its address changes from http:// to https://**: update bookmarks and any proxy that points at it. Without a certificate nothing changes, except a warning when the scanner is open to the network.
- `python -m app.admin list` lists every user (it stopped after the first). A role that doesn't exist is refused, and the log no longer says it was set.

### Fewer wrong details marked as sure
- **A detail the scanner read in two different ways now shows "Check".** The scanner reads every line with two text readers, and a phone photo a second time after cutting out the card. When these readings don't agree on a name, job title, company, department, phone, website or address, the field shows **Check**. In a test on 156 made-up cards, 78 of 92 wrong details were marked, against 44 before. More cards show a Check than before (58 of 100 instead of 45 on our standard test cards), and almost all of the extra ones have something to correct. To turn this off, start the scanner with `READ_CHECK=0`.
- **A name the email spells differently shows "Check".** "Michelle Cunstrong" next to michelle.armstrong@... used to count as confirmed by the email. Now the note shows both spellings. Nicknames, maiden names and shortened logins are still fine.
- **An address without its street shows "Check"**, and so does one with "Bivd" for "Blvd". Addresses with directions, a phone number or a second address in them now really show the mark; before, it was missing on addresses that otherwise looked complete.
- An email or other detail found only on the cut-out card is now marked when the reading was a guess. Before, it always looked sure.
- Nothing is changed or removed: the same details are filled in, only the marks are different.

### The AI tells you when it reads something else
- When the AI reads another email, phone number or website than the scanner, or another house number or ZIP, the field shows **Check** and you see what the AI read. Before, most of these differences were dropped without a word. The scanned value stays until you change it.
- **"Check again with AI" no longer clears a Check it should keep.** The mark goes away only where the AI read exactly what is on the card. If it read something else, or nothing, the mark stays. History says so too, instead of "no changes needed".

### Duplicates, merging and Undo
- **A new person on a shared mailbox is exported.** Colleagues often have one address such as info@ on their cards. Before, the second person was called "already exported" and never reached MC Trade. Now the name counts too: the same person is still left out, a clearly different person goes in with a "to check" note, and an unclear case waits under "To decide" until someone opens the card and answers.
- Two colleagues who share one mailbox in the same batch can be marked **Different** and are both exported. Before, one of them had to be merged or rejected.
- **Different** no longer switches off the "already exported" protection. If the same name with the same email was exported before, the card stays out of the next file, and the review page keeps saying so.
- When a card looks like one in another batch, there are now two answers: **Different**, or **Same person: reject this copy**.
- **A rejected bad scan no longer blocks the good one.** After you rejected a blurred photo and scanned the card again, the new card could not be approved, and "Same" rejected both. Now the rejected scan is only a hint, and nothing can be merged into a rejected card.
- **Approving many cards at once leaves rejected cards and merged copies alone** and says why. To approve one of them, open it and press "Move back to pending" first.
- Merging two cards keeps Credentials and Other address. The merge question also says when a value is not copied because it fails a check.
- A card that is in an MC Trade file can't be rejected or merged away, even after it was moved back to pending.
- **Deleting a card on request says what else changed.** If its details had been merged into another card, the message names that card, its history shows which details were removed, and it goes back to pending if it can no longer be approved. A merge that you had undone is left alone.
- If somebody approved a card after your edit and you then undo the edit, the card goes back to pending and the message says so. Before, it stayed approved with the old value.
- Undoing a mistaken Reject gives an "approve anyway" approval back with its reason, or says that the card needs to be approved again. An Undo that is too old now says that, instead of "in another batch".

### Archive
- **Archived batches can be brought back at any time.** An admin ticks "Show archived" in the Review queue and presses **Bring back**. Undo now also works after archiving several batches at once.
- Before archiving, the question says how many approved cards were not exported yet and how many cards are still pending.

### Export
- **Include anyway** works for single cards: with several cards left out, choose which ones to send again.
- When the check before an export fails, the page says so and saves nothing. Before, it showed an empty "Ready to save" box, and Save still exported the cards.
- If an admin changes the group code, the phone format or the updates switch between the check and Save, the export stops and names the change. The counts on the Export page follow these settings at once.

### Nothing you scanned gets lost when the scanner stops
- **Closing, restarting or a crash no longer loses photos.** The photo being read goes back in line and is read at the next start, and a PDF goes on with the page it was at. Before, the scanner set that file aside with "This file stopped the scanner", and the rest of a PDF was gone. A file is now set aside only when the scanner stopped three times while reading it.
- **A photo is never turned into two cards** because the app was closed and opened again, or crashed just after saving a card.
- Closing the desktop app no longer leaves it reading in the background. If you open it again right away, the new window takes over AI checks, clean-up and backups as soon as the old one is gone. Before, they did not run until the next restart.
- **"Try again" for a photo or PDF that couldn't be read**, on the Scan page and on the phone. The scanner keeps such a file for one day, so you don't have to find it or take the photo again. After that it is deleted.
- Cards waiting for the AI double-check keep their place when the app restarts, and cards scanned while the AI is still loading wait for it. Before, they were marked "AI not available" for good.
- **People take turns.** One person's long PDF no longer keeps everybody else waiting.
- Cancel stops only the photos that were already on their way. A photo you add right after pressing Cancel is scanned; before, it was dropped without a message for 8 seconds.
- The photo of a cancelled upload is no longer left in the data folder.
- **"Delete permanently" also removes the card's own upload when it was not finished yet**, and a copy kept for "Try again". Before, such a photo could be read again and the person came back as a new card.
- When the scanner's disk is full, the upload says so, and the same photo can be added again once there is room.
- The upload list and Cancel keep working while the database is busy, for example during a backup.
- Public demo: the card limit now counts every card in a photo or PDF page.

### Backups you can rely on
- **Admins see a bar on every page when there is a problem with the backups**: the last one failed, there has been none for more than 3 days, the scanner has far fewer cards than a backup, or a file could not be read. You can dismiss it until the next day. Before, this was only shown in Admin → Settings and forgotten when the scanner was restarted.
- **If the scanner is always closed again within a few minutes, it now tells you** that it makes its backup about 10 minutes after it starts, so leave it open until then. Before, such a scanner never got another backup and nobody was told.
- **A computer that is off at night now gets a backup every working day**, about 10 minutes after the scanner starts. Before, it was every second working day.
- **Backups without cards never push out good ones.** If the cards are suddenly gone or far fewer, the last backup from before is kept for 30 days.
- One file that can't be read no longer stops the whole backup: it is left out and named.
- A failed backup no longer leaves readable copies of the contacts in the backup folder, and the free space is checked first.
- A backup folder inside the data folder no longer makes every backup twice as big as the last one. Corrected test cards are no longer backed up. The public demo makes no backups.

### Restoring a backup
- **A backup is checked completely before anything is changed.** A damaged or empty one is refused and your data stays as it is. If the computer stops in the middle of a restore, the next start of the scanner finishes it.
- The data from before a restore is kept. It holds contact details, so delete it once the cards are checked; Admin → Settings reminds you.
- **Restoring now works in Docker**: the commands are at the top of `docker-compose.yml`.
- People removed on request stay removed after a restore, and staff who were deactivated stay deactivated. Accounts and passwords are otherwise as they were at the time of the backup: check Admin → Reviewers.
- `python -m app.backup --list` shows the backups with their date and number of cards.

### For whoever builds the pilot zip
- The pilot zip now holds only the files of the last commit, so card photos, contacts and settings in the project folder can't end up in it.

### Odd characters and very long text no longer cause trouble
- **One card can no longer make the review queue come up empty.** Half an emoji or an invisible control character, from a QR code or a paste, could make the queue fail for everyone, or make the Excel files of a batch fail. Such characters are now removed when text comes in and again when files are made. Cards saved by an older version are cleaned when they are opened.
- **Very long gaps no longer slow the scanner down for everyone.** A long gap inside a phone number or a note, or a very long number in a company name, could keep the scanner busy for seconds each time the queue was opened, a card was approved or a file was exported.
- A card holds at most 50 emails, phones or profiles, and a note at most 5,000 characters. A longer note saved earlier stays as it is.
- A phone that is not paired is refused before its photo is stored.
- Loading a large contacts file no longer makes other people wait, and a damaged one no longer keeps the scanner busy.

### Safer by default
- **Desktop app: the window can use only the three functions it needs** (save a file, pick a folder, open a link).
- **Behind a proxy, visitors no longer count as sitting at the scanner's computer.** If you run the scanner behind a proxy or have set `GAC_ALLOWED_HOSTS`, create the first admin with `python -m app.admin create-admin <username>`; the open `/api/scan` address then needs a sign-in. Nothing changes for the desktop app, or if you use neither.
- **Mac and Linux: other accounts on the computer can no longer read the cards or the key of the HTTPS certificate.** If you chose the rights of the data folder yourself, they stay. If you use Docker on Linux with your own certificate and make it again with `python -m app.make_cert`, run `sudo chown 10001 certs/key.pem` afterwards; the tool reminds you.
- **Audit log: every column of the download is now safe to open in a spreadsheet**, and search and download use the full text of each change. Before, a changed email could be missing when two long values were changed in the same save. After a failed sign-in, text that can't be a username is no longer kept, because it may be a password typed into the wrong box. New usernames have at most 64 characters.

### Names, addresses and phone numbers are read more carefully
- **Letters after a name are saved as credentials, not as the last name.** "Karen Walsh, IOM" is Karen Walsh with the credentials IOM (before: Karen Iom), and "John Smith, CPA, Partner" is John Smith, CPA, with the title Partner. Real short last names such as Ma, Do or Cole stay last names.
- **The email no longer changes a correctly printed name.** Steven Miller with steve.miller@ stays Steven. When a last name was clearly misread and the email spells it out, the scanner uses the email's spelling, marks the name "Check" and shows what was read.
- **Van, De, Von, St. and similar words stay part of the last name**, also when the card is printed in capitals. Double first names (Mary Jo) and two last names (Garcia Lopez) are kept; when a word has to be left out and the email does not settle it, the name shows "Check".
- A job title printed beside the name ("Dana Whitman Owner") goes into the title. Last names that are also jobs, such as Baker or Pastor, stay last names when the email shows them. A shop's name is less often taken for the person, and a card with two people shows "Check".
- **MC Trade file: addresses land in the right columns** when they are printed on one line, with the state written out ("Ohio"), with "USA" at the end or with a dash or bullet before the city. An address that cannot be split for certain stays whole in the street column, and the card is listed under "to check" before the export. Before, part of the street could end up in the City column and the card still counted as clean.
- A street is no longer lost when its house number was misread or stuck to the street name. A second office goes into the other address and shows "Check".
- Phone, email and website printed on one line are separated.
- **A US phone number with one digit too many is no longer accepted.** The message now says that the number has too many digits. Numbers from other countries need their + or the 0 in front.
- A "Fax" label printed on its own line is used for the number below it. When it is not clear which number is the fax, the phones show "Check".
- **Gmail, AOL, MSN and other public email addresses are never changed to the company's domain.** When the email and the website differ by a letter or two, both show "Check".
- A misread name no longer changes a correct email address, and no email address is made up from the website when the card has none.
- **Contact QR codes no longer remove printed phone numbers and emails.** The code's values come first and the printed ones stay; if they disagree, the field shows "Check". A company's own QR code no longer replaces the person's name.
- Websites with unusual endings (such as .jobs) are kept and show "Check".

### Comparing cards with the MC Trade contacts
- **The contacts upload in Admin works whatever is in `data/existing_contacts.csv`.** Three guides said to replace that file with MC Trade's export. After that the scanner took your real contacts for its own practice people: it refused the upload or kept nobody, and never filled in a Profile ID. The scanner now knows its five practice contacts by who they are. A file you put in that place is used for hints only, and Settings says so. The guides now send you to **Admin → Settings → Upload contacts file**.
- **The review page notices nicknames.** Bob Smith on a card and Robert Smith in MC Trade, at a similar company or with the same phone number, now shows "May already be in MC Trade" even when the email is new. It is only a hint: you decide, and no Profile ID is filled in because of it.
- **Colleagues who share the office's main phone line are no longer shown as already in MC Trade.** If the names are clearly different people, the shared number alone does not count. Names that are hard to read are still shown.
- The MC Trade dry run (`mctrade-dryrun/dryrun.py`) compares names the way the scanner does: José and Jose are the same name, and names in Chinese or Cyrillic are compared properly. A nickname without the same email is now NEEDS REVIEW, not an update, and the report says MC Trade's own import would catch a double only when the first and last name are the same.

### Faster with thousands of cards
- **Approving many cards at once is much faster.** In a test with 2,000 cards, approving 20 took about 7 seconds; it now takes about a tenth of a second. Other people's saves no longer wait for that long.
- **The review queue, an open card and the Export page open faster.** With 2,000 cards the batch list took about 3 seconds and the export check of all batches more than 1 second; both now take about 0.1 second or less. The difference is largest when several people work at the same time.
- **An upload no longer makes everyone wait.** When somebody uploaded a photo while a long save was running, every page of every user could stand still until that save was done. The same is fixed for Cancel, the back of a card, phone uploads and the two MC Trade files in Settings.
- **At most two uploaded photos are prepared at the same moment, for everyone together.** Before, five people uploading stacks of photos could start 15 at once and use about 2 GB of memory. The other photos wait their turn; none is refused. Set `GAC_PHOTO_PARALLEL` to change the number.
- With "update existing contact" switched off, approving several cards at once adds people who are already in MC Trade as new. That choice is now saved only when the cards are really approved, and Undo takes it back. Before, it was already saved, with a History line, while the page was still asking you to confirm.

### Safer updates of the card database
- **The card database now knows which version of the scanner it belongs to.** If you start an older version of the scanner on a computer where a newer one was used (or restore a backup from a newer one), it says so and does not open the cards. Nothing is changed; install the newest version to go on. Before, the older version opened them without a word and could lose details it didn't know. Version 0.4.15 and older don't have this check.
- When a new version needs to change the database, it does so once, at the first start, and keeps the database from before next to it as `cards.db.before-upgrade`. If the computer is switched off or the disk is full halfway, your cards stay as they were and the next start tries again. The copy is deleted after 30 days, or at once when a card is deleted permanently, and it is not part of the backups.
- If the desktop app can't start, it now says why in its window. Before, it waited 30 seconds and showed an empty page.
- A card that was moved back to Pending after an export, without any edit, is no longer marked "Edited after export" when the scanner restarts.

### Accounts and batches
- **Batches belong to a person, not to initials.** A batch from before v0.4.3 whose scanner is unknown now stays with the admins for good. Before, someone added later with the same initials could get it, with the contact details on its cards. Phone batches belong to the person who showed the code right away, not only after the next start.
- **AI, API and SYS are kept for the scanner itself**, which signs its own work with them. A new Andrew Ingram becomes AI2, and choosing one of these initials is refused with the reason. Someone who has them already gets a number at the next start (it is in the sign-in log) and keeps their batches. Before, the audit log could show the AI's work under that person's name.
- Resetting a password on the command line (`python -m app.admin reset-password`) now does what **Reset password** in Admin does: at least 10 characters, everyone signed in to that account is signed out, the person chooses a new password at the next sign-in, and a lock after wrong passwords is lifted. A deactivated account stays deactivated, and the command says so.
- Phone scanning follows the computer to another network. Before, a new QR code could still point to the old address, which no phone could open.
- A phone link or code with special characters in it gets the normal "not valid" answer instead of an error page.
- Public demo: photos sent at the same moment no longer get past the card limit, and `/api/scan` is off there.
- Cards added by a script through `/api/scan` belong to no batch: admins find them under "Earlier cards (no batch)", and reviewers don't see them. This was already so and is now written down.

### Guides and help
- **The staff guides, the help pages and the printable guides describe the scanner as it is today.** Undo works for your own changes of the last 2 hours since you signed in (some texts said 24 hours), you are signed out after 30 minutes without a click, and the names of buttons, settings and export files match the screen.
- **The guides now say plainly that a field without a mark can be wrong too.** On sharp photos of real cards, about one unmarked field in six was wrong. Compare every field with the photo, not only the yellow ones.
- **The two printable guides (PDF) are made again from the help pages.** They still gave old steps for the first MC Trade import.
- The checklists for the first MC Trade import can be followed as written: create the CardScan-Pilot code first, make one update row for the test, switch updates off again, and don't import the two test rows a second time. Two questions that only a test in MC Trade can answer are marked as open: the member-since date and the link to the employer.
- The privacy page says how long you can undo a change, and what stays on the computer when an admin switches automatic deletion off.
- The hint on the AI badge says what the AI does today: it reads every card and fills in the form.
- **Mac:** the note in the installer and the guides explain the first start on current macOS (System Settings → Privacy & Security → Open Anyway). Right-click → Open no longer works from macOS 15 on.
- Scanning with a phone is not available when the scanner runs in Docker. The guide described a setup that could not work.
- The licence notices name every part that ships, including the GPL parts of the Mac app and the name list, and the desktop apps now contain the licence texts of the packages in them.

### Easier to read and to use without a mouse
- **The dark theme is readable everywhere.** The selected tab, the Export button and Undo in a message were white on a light colour, and parts of the help pages could not be read at all. All text now has enough contrast in the light and the dark theme, and so do the edges of text boxes and the ring that shows where the keyboard is.
- A button that can't be used yet is flat grey instead of see-through, so you can still read it.
- **Settings ask before unsaved changes are dropped.** If you change something under Admin, Settings and go to another page without saving, the scanner asks first. Uploading a file or pressing "Delete old photos now" keeps what you typed, and the question before deleting says that unsaved changes don't count.
- Change password: Enter works, and if the password is refused, the box stays open with what you typed.
- First-time setup marks the box the message is about. Before, it always marked Password.
- The letter keys on a card (A approve, R reject, J next, K back, U undo) can be switched off for your browser, under More. They stay on unless you do. Enter, the arrows and Ctrl+Z always work.
- In the queue, a click just beside the small tick box ticks the card. Before, it opened the card.
- On a phone or a narrow window the batch list in the queue has its own line. Before, only its arrow was visible.
- Tabs, menu links and Undo in a message are bigger, and "More", "Format" and similar lines show an arrow again.
- With the keyboard only: both MC Trade uploads in Settings can be reached with Tab, and the focus stays on a button after it has done its work. Screen readers now read out the reason at every card field with a problem, and why a new reviewer or a new password was refused.
- If you press Approve and open another card right away, the red marks and the message of the first card no longer appear on the second one. The scanner says that the first card was not saved.

### A clearer front page
- **The project's front page is new and much shorter:** what the scanner does, how well it reads real cards and where it fails, how to install it, and what goes online. The pictures show today's app.
- **The AI helper needs a computer with at least 12 GB of memory.** It used up to 6.4 GB in a test; the page recommended 8 GB before.
- **The privacy note now mentions the check for a newer version:** when it starts, the scanner asks GitHub (an admin can turn this off). No card data is sent.
- There is now a page that says how to report a security problem privately and what the scanner is not built for (`SECURITY.md`).
- Instructions for developers (running from source, Docker, HTTPS, tests, building the installers) moved to `docs/DEVELOPING.md`.

### Newer versions of the parts it is built from
- The libraries the app uses are up to date, including the ones that open PDF files and iPhone photos (HEIC). How cards are read does not change: on our 57 test cards every detail came out the same as before.
- The Docker version starts from a newer system image with the latest security fixes.

### An honest accuracy score
- The accuracy score now counts only what is printed on a card. Before, an empty field on the card gave a point for reading nothing, which made the score look better than it was.
- The automatic checks now also stop a change that makes the scanner fill in more wrong values without a "Check" mark, or read fewer whole cards correctly.
- 36 new made-up test cards show how well the scanner reads cards its rules were not written for: 258 of 293 printed values right, against 374 of 387 on the older test cards.
- New: one command measures how well the scanner reads your own cards (`bench/score_my_cards.py`, steps in `bench/README.md`). It prints totals only, for the batch you choose. The photos and names stay on your computer, and a card you deleted from the app is removed from the test folder at the next run.
- The accuracy scripts no longer write details of real cards to the computer's shared temporary folder.

### Restore and lost password in the installed app
- **Put a backup back from the Windows or Mac app.** **File → Backups and passwords** lists the backups with date, number of cards and size, and can also use a file from another drive. Choose one, let the scanner close, and open it again. The data you had is kept next to it as a safety copy. Before, the installed app made backups but had no way to put one back.
- **No admin can sign in?** On the scanner computer, **File → Backups and passwords → Reset password…** gives an admin a temporary password. The old one stops working, everyone signed in with it is signed out, and the audit log says it was reset. This works only in the app on that computer, not over the network.
- If the scanner can't start, for example because its database is damaged, the message now offers the backups too.
- **Admin → Settings** says when a new version is available, with a link to it. The scanner looks when it starts and once a day (it looked only at the start, and showed the result nowhere). It never installs anything, and you can still turn the check off.
- The help pages and guides give the steps for a restore and for a lockout for each kind of installation (Windows and Mac app, Docker, source code), and ask you to create at least two admins.

### Several cards on one photo or page
- **Nobody is dropped without a word any more.** When the scanner cuts a photo or a scanned page into cards, text it could not match to a card (for example a white card on a white page) now becomes one more card, named "rest of the photo" or "rest of the page". Before, that card was lost and the page said "3 cards found" as if that were all.
- **A photo that was read as one card but holds several people now says so:** "This photo seems to hold more than one card", with the emails or websites it saw. **Approve selected** skips such a card until someone has checked its email. Before, it could say "Looks good" and one person's name went to MC Trade with another person's company or phone. Scan each card on its own, then reject the mixed one. If it really is one card, check it against the photo and approve it there.
- Cards you approved earlier can show this message too. If you see it on an approved card, compare that card with its photo.
- A single card with large pictures on it is no longer cut into its pictures.
- The phone page now says when a back photo was not used, because the front photo held several cards or was a PDF.
- The Scan page, the help page and the team guide say that one card per photo is safest, and what happens with several.

### Slow or broken connections, and the phone
- **Photos are no longer lost when the page reloads or the scanner is updated during an upload.** The page asks before it closes while photos are still waiting, and after an update it shows a bar instead of reloading by itself. If you reload anyway, the list says which photos may have arrived and which to add again.
- You can go on to another card or page while Approve is still working. You stay where you are, and a message says "#12 approved" with Undo, or why the card was not approved. Before, the page could jump to another card or say "Nothing changed" although the card was approved.
- When the connection drops during a save, the scanner looks at the card again before it says anything about it.
- When the connection drops during an export, the page says "The file was made but did not arrive. Download it below." Before, it said the export had failed, and a second try found nothing new.
- If signing out does not work, the page says "You are still signed in. Try again." and keeps your unsaved changes.
- The Undo button on the Scan cards and Export pages undoes the action it names. Before, it was refused there.
- J and K also work while the next card is still loading. A late check no longer shows its warnings on another card, a saved card no longer comes back with an old unsaved edit, and the cursor stays where it is when a card is read again.
- **Scan with phone: a code works for as long as photos keep arriving.** Each photo gives 15 more minutes, up to 4 hours after the code was shown. A code without photos still ends after 15 minutes, and Stop still ends it at once. Set `PHONE_MAX_MINUTES` to change the 4 hours.
- The phone keeps a card that could not be sent, front and back together. When the code has ended, scan a new one, go back to the first page on the phone and tap Send again. The phone now says this instead of showing the browser's error page.
- A new phone code with the same batch name goes on in the same batch (within 12 hours). Before, every new code started another batch: "Fair", "Fair (2)", "Fair (3)".
- Another batch name typed on the phone starts another batch, also between two cards. Before, the cards after it stayed in the first batch.
- When a new phone code has another batch name on the computer, the phone shows that name. Before, it went on showing the name typed on the phone for the earlier event.
- When you take a photo again on the phone, Send waits until the new one is ready, so the old one is never sent. While a card is being sent, the photo buttons wait too.

### Approving many cards at once
- **Bulk approve says how many cards still need a check.** Before it approves, it tells you how many of the selected cards have a field marked **Check** (and how many of those the AI filled in), with a list. **Approve the other …** approves the rest and leaves those pending. You can still approve all of them. Before, it only asked "Approve 6 cards?".
- Bulk approve also says which cards may already be in MC Trade and are added as new. The line about people approved in another batch now says that; before, it said "may already be in MC Trade".
- **The export counts those cards as "to check".** A card approved in bulk with a field still marked Check is no longer counted as clean. The CSV names the fields, and the READ-ME has one line with the number. Open the card and the fields are still marked. Correcting the card, or moving it back to pending and approving it by itself, clears it.
- The history of a card says which fields were still marked Check when it was approved in bulk, and when "add as new MC Trade contact" was automatic and not somebody's choice.
- **A detail copied from another card keeps its Check.** When you merge two cards or add the back of a card, a doubtful email or phone number stays marked. Before, it looked checked on the card you kept.
- **"All done" is only shown when it is true.** When a batch is finished and your other batches still have pending cards, the queue says so, with a link to each, and the number next to Review queue stays. Before, the number went away.
- The queue shows **AI check failed** or **AI check skipped** on a pending card, so "Looks good" is not mistaken for the AI's answer.

### Delete on request, and how long things are kept
- **Delete permanently now finds the person everywhere in the scanner.** Before, traces could stay: in the history of a card that got the details through two merges, under the name or email the card was exported with before a correction, and in back photos that had been retaken, undone or moved to another card by a merge. Details and photos of the other card's own stay. One exception: if somebody has edited the part of a note that came from the deleted card, that whole part goes, with the lines below it.
- A file that is in use no longer stops Delete permanently. The card is deleted, the message says how many files could not be removed yet, and the scanner tries again at the next start and every hour. A damaged list of test examples doesn't stop it either.
- **Delete permanently says which backups still hold the person, and until when.** The audit log keeps the sentence. Restoring one of those backups does not bring the person back.
- **Backups older than 30 days are deleted.** Seven are still kept, but on a scanner that is not used every day the oldest could be a year old. The newest backup with cards always stays. If you want to keep an older backup, copy it to another folder.
- The question before Delete permanently lists the copies that were merged into the card. They are cards of their own, with the photo and all details, and have to be deleted too.
- The daily clean-up goes on when a photo or file is in use, and tries that one again an hour later. Undo copies (after 2 days), unsaved typing (after 30 days) and forgotten export files are now deleted also when automatic photo deletion is switched off.
- When the back photo sent with a card looks like somebody else's card, the history says so without the names. Older lines are corrected once, at the first start.
- Undo leaves a card alone that has been deleted meanwhile, and pressing Undo twice no longer says that it worked twice.
- The privacy note is corrected: reviewers see only the cards in their own batches, the photo of a pending card is kept until the card is decided, and it lists what else the scanner stores and how long backups are kept.

### Turned and blurry photos
- **A card photographed sideways or upside down is now turned upright by itself**, before it is read and before the photo is saved, front and back. Before, only photos that carry the phone's own direction mark were turned; on others the name, the title or the street often ended up in the wrong field, and you had to tilt your head to compare. Cards that are already saved stay as they are.
- **The scanner now says when a photo is the problem**: "This photo looks blurred. Take it again if you still have the card." There are similar messages when the text is very small or when hardly any text could be read. You see it in the queue, on the card and on the phone, a few seconds after you send the card. It is advice only and blocks nothing; it goes away once the card is approved or rejected. A card with only a logo on its front doesn't get the message once its QR code or its back has given the contact details.

### The AI helper on the computer (Admin → Settings)
- **The page says when a computer is probably too small for the AI.** With less than 12 GB of memory you see a warning before Download and before Start. You can still go on. We recommend 16 GB of memory and 5 GB of free disk space. Scanning works without the AI.
- **The download no longer fills up the disk.** If there is not enough room, it does not start and tells you how much is needed. If the disk fills up meanwhile, the unfinished file is deleted, so the scanner can still save cards.
- **An interrupted download goes on by itself** ("Connection lost, continuing"). Before, it could throw away up to 3 GB and start again with a message that sounded like a damaged file. If you close the app while it checks the finished download, the next try now works.
- **After a crash, the AI no longer stays behind in memory.** The next start of the app ends the old one and starts a new one. Stop and Remove work on it too. Before, only restarting the computer helped.
- If another program is in the way of the AI helper, the page says so.
- **Update AI helper** appears when the app comes with a newer version of it. The large model file is not downloaded again.
- **Remove AI helper** is also there for an unfinished download.
- The AI now works on computers that use an office proxy. Before, it looked switched off there.
- A slow computer now gets 10 minutes for a card (it was 4). Before, a card that took longer was not read.

### What the AI fills in
- The AI no longer replaces a company name with the web address.
- An office and a cell number that end in the same seven digits are kept apart. Before, both could become "mobile", or one was lost.
- A name the AI made up no longer replaces a rare name that was read correctly. The field still shows **Check**.
- **Two email addresses of different companies on one card show Check**, because the second one is often from a sticker or small print. If a card has a work and a private address, have a quick look and go on.
- **Not read by the AI** marks cards that were scanned while the AI was off, in the Review queue and on the card. Before, they looked like cards it had read.

### The demo, and Docker
- **Trying the demo can no longer delete your cards.** Demo mode clears its data folder when it starts. It now refuses to start in a folder that belongs to a scanner in use, and says how to give it an empty folder. Before, starting it once in the normal folder deleted every card, photo and export there.
- **The demo login ends with the demo.** If the demo was ever started in your scanner's folder, its login, whose password is public, kept working there. The next normal start switches it off. If somebody used that login for the only admin account, it stays on and asks for a new password.
- Docker: when the scanner cannot read the https key or certificate, it stops and shows the command that fixes it. Before, it stopped with a Python error, or served plain http without a word when the whole `certs` folder was closed. The https steps are in HANDOFF.md.
- The guide and the files for publishing a demo on the internet are removed: there is no hosted version. Demo mode stays, for trying the scanner on your own computer (docs/DEVELOPING.md, "Demo mode").

### Installers and start files
- The Mac app now says which macOS it needs (macOS 14 on Apple silicon, macOS 15 on Intel), and a release is stopped if any part of it needs a newer one. Before, an app could be released that did not start on a macOS version we promise.
- The Windows and Mac apps are built with a current Python 3.12 (3.12.16). Before, they had 3.12.10 from April 2025, which gets no more security fixes.
- Every week the project looks for security holes that became known in the parts of the latest release, and keeps one public issue about them.
- `start.command` and `start.bat` stop with a message when the installation fails, for example because the connection was lost. Before, they went on and installed versions nobody had tested. With a Python other than 3.12 or 3.13, and on Macs with an Intel processor, they still try the newest matching versions, because the tested ones do not fit there.
- Everything that goes into the installers is a fixed version. The build tools, Python and Tesseract's language data are also compared with a checksum. A release without proof of where it was built is no longer published, and the list of checksums (`SHA256SUMS.txt`) has that proof too.
- README says how to remove the app and all its data from a Mac. Dragging it to the Trash keeps the cards, photos and backups.

### MC Trade updates
- **A shared office mailbox no longer changes the wrong person in MC Trade.** An update used to need only the same email address. Now the name has to fit as well. Otherwise the card waits, and the review page shows both names.
- **An update goes only to the contact you saw.** If the contacts file is replaced and the card now matches somebody else, the scanner holds the card and asks again.
- **"Add as new" now works for a look-alike.** For a colleague on the same mailbox or somebody with the same name, press **Somebody else: add as new**. The card goes into the import file with a **Check** line. You can also do this on an approved card until it is exported, and take it back with **Change**.
- **The page says what the MC Trade file does with the card.** It used to say "Approve adds it as new" for cards that were then left out of the file. The review page, the queue and the bulk approve question now say so.
- **A possible match is marked Check in the export too.** If the review page says that a person may already be in MC Trade, the READ-ME and the CSV say it as well, with the MC Trade number. An update that rests on the name and phone only, with no email to compare, is marked Check too.
- **A contacts file that can't be read stops the MC Trade export.** Before, everybody counted as new until the file was uploaded again. Now the export says what is wrong and works again as soon as the file is free. Spreadsheet (CSV) and vCard exports still work meanwhile.
- The settings show the year and the age of the MC Trade contacts file, and say so when the file can't be read.
- Organizations in the contacts file are no longer taken for people, and contacts marked Inactive are shown as such.
- The READ-ME lists every update that changes a last name, and no longer promises that MC Trade keeps the member-since date.

### Cards that name no person
- **A shop's card can now be approved without inventing a person.** Tick **No person on this card (business only)** under the name. The card then needs a company but no name, and you can approve it alone or in bulk. Typing a name takes the tick off.
- **A business-only card stays in the scanner, the CSV and the contact file, under the company name.** It is not in the MC Trade files, because MC Trade imports people. The Save dialog, the Preview and the READ-ME list it as "Business only: no person to import".
- **The scanner no longer makes a person of a shop's name.** "Rose Garden" above "Fine Chinese Dining" used to become a contact called Rose Garden. Now it is the company, marked **Check**, and the name stays empty. This also works when the shop's name is printed on two lines.
- **A name that nothing else on the card backs up now shows "Check"**: no job title the scanner knows, no letters after the name and no email that fits it. The name itself is kept, unless it reads like a shop's name and no other line is clearly the company.
- When a card has a company but no name, it now says what to do: "No person found. If the card names nobody, tick Business only."
- Two businesses without a name are no longer taken for the same person.

### Privacy texts and documentation
- **The privacy page and the privacy note now say what goes online.** When it starts and once a day, the scanner asks GitHub whether there is a newer version (an admin can turn this off under Admin → Settings → Advanced), and the AI helper is downloaded from GitHub and Hugging Face if an admin asks for it. Neither sends any card data. The privacy page in the app did not mention this before.
- The privacy note now also says that photos sent with **Scan with phone** are not encrypted on their way over the office Wi-Fi, and how long the uploaded MC Trade contacts file is kept.
- The README gives the accuracy figures in one place and says plainly how often the scanner is wrong: on sharp photos of printed cards it got 73% of the fields right without the AI, and only one photo in five completely right. Every card needs a look.
- `start-ai-checker.command` no longer offers the older AI model Qwen2.5-VL-3B (`GAC_VLM=qwen25-3b`): its licence forbids commercial use. It starts the model the app downloads, Qwen3-VL-4B.

### Finding a card in the review queue
- **Search finds a card by anything on it**: name, company, job title, any of its emails, phone number, website, address, note or file name. Type the words in any order, with or without accents ("muller jurgen" finds Jürgen Müller). A phone number can be typed with or without spaces, dashes, country code or extension. **#12** still finds card 12.
- **Under "All batches", search and "Needs admin" now look at every card.** Before, they looked only at the first 200 and said "No cards match", as if the person had never been scanned.
- An empty list now says what was looked at, for example "No match in the first 200 of 640 cards. Load more to look further."
- The "needs admin" badge at the top is now a link to exactly those cards.
- The filter "Not exported" is now **"Not in an MC Trade file yet"** and agrees with the Export page. A CSV download no longer counts as exported there, and a card changed after its MC Trade file is shown again.
- Clicking "Review queue" a second time while its cards are loading no longer leaves an empty list.
- Reviewers no longer see "Show archived". It could not show them anything; an admin can bring a batch back.
- When Undo keeps a change somebody made later, the message names the field ("Job title") instead of an internal name, and says nothing when there is nothing to tell.
- What you type in a search is no longer written to the server log.

### Temporary passwords and exports
- **A temporary password must now be replaced before anything else.** If an admin gave you a password (new account or reset), the scanner asks for your own at the next sign-in, and nothing works until you have chosen one. The box used to have a "Later" button; it now has "Sign out". The temporary password itself is not accepted as the new one. Anyone who pressed "Later" before is asked once after the update.
- A new password, or an admin deactivating an account, now also ends that person's "Scan with phone" connection. The phone says to scan a new code. A sign-in with the old password that was under way at that moment no longer gets through.
- Five wrong tries in the "Current password" box now lock it for 5 minutes, as on the sign-in page, and are listed in the audit log.
- **Opening a link can no longer start an export.** Only the Export page can make the files and mark the cards as sent; a link shows a preview at most. If the Export page was open while the scanner was updated, it says "reload the page, then export again", and nothing is marked. If you have a script of your own that exports by link, it stops working.

### More tests
- (Section for developers; nothing changes for users.) More of the scanner's safety rules now have a test that fails when the rule is missing: signing in and out, deleting a person on request, merging, Undo and what goes into an export. Of 186 deliberately planted mistakes the tests now notice 169, against 126 before.
- Deleting a person on request takes only the card's own number as the confirmation. Before, a script that sent `true` could delete card number 1. The page always sent the number.
- If a card is deleted permanently while the photo of its back is still being read, that photo is no longer saved at all. Before, it was saved and removed again a moment later.

## v0.4.15 (2026-11-12)

### Fewer wrong details marked as sure
- **Details the card doesn't back up are flagged "Check" instead of marked sure.** In a test on 441 cards (real and made-up), the AI often filled in a department on cards that have none, picked up a person's name on company-only cards, or ran a phone number or directions into the address, and these went out as sure. Now these are flagged "Check":
  - a department that is part of the title line, starts with a job title, or (on cards with no email or website) is a trade line rather than a department,
  - a name that is printed only in the email, doesn't look like a person's name, or comes from a company line or a line with two people,
  - an address that has a phone number, directions ("between ...", "near ...") or two addresses run together,
  - a company that is a web address or just the person's own name.
- Nothing is changed or removed: the same details are filled in, only fewer of them are marked sure.
- To turn this off, start the scanner with `SURE_CHECK=0`.

### Docs
- Help pages, printable guides, training deck, cheat sheet and the demo video are remade for 0.4.15. The guides and demo video are attached to this release.

## v0.4.14 (2026-11-12)

- **The Apple-silicon Mac installer is back.** GitHub retired the Mac build machine it used, and on the new one the built-in text reader (Tesseract) would not start. Tesseract is now built into the app as one program for macOS 14 or newer. Intel Macs need macOS 15. No changes to how cards are read.
- Help pages, printable guides and the demo video are remade for 0.4.14. The guides and demo video are attached to this release.

## v0.4.13 (2026-11-11)

### Fewer wrong details marked as sure
- **An email misread by one letter is no longer marked as sure.** On a real card, a "d" before the @ was read as "c" and the email went out at 97 % with no warning: the check against the person's name counted "one letter off" as a match. Now an email one letter off the name (or with two neighbouring letters swapped) is flagged "Check" with "one may be misread", and an email the AI read differently at the same address is no longer marked as sure either. A middle initial in the email is still a match.
- **A website missing its first word is no longer marked as sure.** On a real card, a web address printed with a space in it ("Northfield College.edu"-style) was read without its first word, and went out at 95 % because the email domain ended with the same letters. Now it is flagged "Check" with "may be missing its start". The same happens when the AI read the longer address, or when a word sits between "http://" or "www." and the address. Nothing is changed for the reviewer to undo.

### Docs
- Help pages, printable guides and the demo video are remade for 0.4.13. The guides and demo video are attached to this release.

## v0.4.12 (2026-10-30)

### Fixes from a review of the 0.4 changes (data and privacy)
- **Delete on request removes every copy of the person.** Since 0.4.8 an export's record listed only the cards in the import file, but its stored side files (extra-columns CSV, READ-ME, SUMMARY) also list the cards left out of it. Deleting such a card on request left its details in those stored files (downloadable from the export history). Exports now record every card their files list, and older exports are found through their stored CSV.
- **Delete on request also removes** the person's email and name from the "Sent to MC Trade" record (kept for any other card in the same export that has them too) and any unsaved draft of the card.
- **An exported card can't be rejected by bulk reject or by merging it into another card** (a single-card reject was already refused since 0.4.4): it is in an MC Trade file, and rejecting it in the app would not take it out.
- **Edits after moving an exported card back to Pending reach MC Trade:** they mark the card "Edited after export", so the next import file offers it again once it is approved. Before, the changed details silently never went out.
- **Undo can't slip in during an export:** the "exported after this action?" check now runs again while holding the write lock, so an export that finished while Undo waited counts.
- **Export sign-off notices changed card settings:** a change to the MC Trade choice, "Different person" or "Needs admin" between the check and the export now asks for the check again, like a changed card already did.
- Third-party notices list Pillow 13.0.0. Help pages show 0.4.12 (the printable guides still say 0.4.10).

## v0.4.11 (2026-10-30)

### Security update
- **Pillow 12.3.0 → 13.0.0.** Pillow opens every card photo (uploads, phone mode, PDF and HEIC pages). 12.3.0 has published vulnerabilities in its image decoders (the 2026-10 Pillow advisories, all fixed in 13.0.0). Versions 0.4.5 to 0.4.10 shipped with 12.3.0 because the release build did not wait for the CI security check; that is fixed too (a release now needs a green CI run for its commit).
- Test tools: certifi 2026.10.23 (advisory fixed in 2026.10.18).
- No other changes from 0.4.10; the help pages show 0.4.11 (the printable guides still say 0.4.10).

## v0.4.10 (2026-10-28)

### Windows fix
- **Windows:** the Export check, the "Exported before" line and the left-out list crashed in the Windows app when a card had already been sent to MC Trade (the date of the earlier export used a format Windows does not support). The date is now built the same way on Windows, macOS and Linux.
- Version, help, guides and demo video updated to 0.4.10. No other changes from 0.4.9.

## v0.4.9 (2026-10-28)

### One set of counts, a real "Sent to MC Trade" record, shorter help (from the v0.4.8 bot reports)
- **Counts agree everywhere:** the batch list, Export page, Save dialog, "Ready to import" line, READ-ME, SUMMARY and dry run all use one computed count. When nothing can be exported the page says why in one line (e.g. "5 cards already exported. Nothing new to import.") and points to the Left-out list.
- **Sent to MC Trade:** only IMPORT-ME files count as sent. A contacts CSV never clears "Edited after export" and never counts as an MC Trade import. The CSV Check column carries the "Already exported" notes.
- **Same person:** company suffixes (Co / Co. / Company / Inc / LLC), punctuation, case and "+tag" emails are matched across batches.
- **Privacy:** another person's export file name, batch or initials are never shown; "in an earlier export (date)" instead.
- **Exported before** shows only when it applies, in one short line: "This person will be left out of the next file."
- **One wording:** "Edited after export, so it is not in this file unless an admin includes it."
- **Batch name:** a typed name is kept when you press New batch.
- **Needs admin:** the blocked message names the button that really exists; "Seen before" shows once; editing an approved card into a blocked value says it moved back to Pending.
- **Misreads:** "Rnbert" and "Vice Presdient" are blocked; "Rnjak" and "Managr Inc" are not. Run-together or misspelled company names get a "check spelling" hint.
- **Smaller fixes:** "Reconnecting" only after a real disconnect; a plain Next steps box after export; no stale Undo after signing in; one toast after approve; audit lines capped; cut-offs end at a word; plain words in the READ-ME.
- **Help:** shorter Reviewer Start Here and Admin guide with "More" sections, a link to the demo video, and a note that the MC Trade import has not been checked against MC Trade's real template (import 2 rows first).

## v0.4.8 (2026-10-28)

### No empty or duplicate import files, plain wording, tighter reviewer privacy (from the v0.4.7 bot reports)
- **Nothing new to import:** an export whose only cards were edited after export makes no IMPORT-ME file and marks nothing. The card keeps its "Changed after export" warning and is not listed as exported. The page says "Nothing new to import." and gives the reason. With other cards, the file holds only the real rows.
- **No duplicates from "All approved":** each row is checked against all earlier IMPORT-ME files by person (name and company, or email), whatever the filter. Repeats are listed as "Already exported", not put in the file; admins can tick "Include anyway". Cards that only went out in an earlier contacts CSV are included as new, and the READ-ME says so.
- **Plain wording:** "Edited after export, so it is not in this file." everywhere (dialog, More, READ-ME, SUMMARY, checklist). Saving an already-exported card says the edit won't be exported again unless an admin includes it. "Update it in MC Trade by hand" is gone.
- **Privacy:** the CSV Check column and History details list only card numbers from the reviewer's own batch.
- **Exported before** shows only when the same person was exported, and names the person and date (no bare count on every card).
- **Needs admin:** a real Needs admin button on the card. Approve stops saying "click Needs admin" once it was clicked. Old flags with nothing left to confirm clear at start. One audit row per action.
- **Review badge** counts the pending cards of the batch the queue shows.
- **Typing during Approve:** the last keystroke is saved too ("Your last edit was saved too.").
- **Misreads:** E2open and 4ward Logistics pass, "Owner|Founder" is a separator, and Vlce, Managr, Accountnt and Rnbert are caught. The misread eval has 34 cases.
- **Undo** shows the action and a short batch name ("Undo Approve #935 (Spring Fair)"). The hover gives the real minutes and the 2-hour limit. An admin in the All view also undoes only in the current batch.
- **Smaller fixes:** one short AI + exported-before message. "Wait for the AI" always ends with a message. The export page shows one message, not two. Uploading with your own batch name reuses that batch. The sign-in page says "30 minutes" and why you were signed out. The queue Status column no longer clips. Buttons scrolled into view stay below the top bar. Capital "May already be in MC Trade". Guides updated.

## v0.4.7 (2026-10-28)

### Look-alikes only from the current batch, no double imports after edits, Needs admin fixes (from the v0.4.6 bot reports)
- **Privacy (high):** a reviewer sees full details, links and merge only for look-alikes in the card's own current batch. Cards in the reviewer's other batches, other people's batches or no batch are a count ("in another batch"), with no id, no link and no merge. Exported-elsewhere warnings and History lines follow the same rule. Root cause: v0.4.6 showed every batch the account owned, and the shared qa-* logins own many older batches.
- **Exported, then edited:** such a card is left out of the next IMPORT-ME file (it would be added to MC Trade twice). The Save dialog, READ-ME and SUMMARY list it with the earlier file. Admins can still put it in as new.
- **Ready to import** counts only rows in the file ("3 rows (2 clean, 1 to check)"); cards to check that are not in the file are counted apart. The CSV no longer ends with a summary row.
- **Needs admin:** the flag clears when nothing is left to confirm; the reason names the field and value and a second reason is added, not replaced. "An admin needs to confirm this." shows only when there is something an admin can confirm, and up front on Approve. Admins see "N waiting for admin" in the Export dialog with a link to a filter across batches. Refused confirms are card rows in the audit log.
- **Undo** names the batch and time on the button and works on the current batch only, also for cards with no batch.
- **Misreads:** names like 4imprint, E2open, 4thought, 3M, Q3 and "Manager | Sales" pass. Vice Pres|dent, Manag|ng and Sa|es are still caught, and look-alike letters (Rnbber) are flagged when a close fix exists.
- **Uploads** with a batch name but no batch id now get a batch.
- **Reviewers:** no "Show everyone's exports" and no "All batches" options; the badge counts pending cards in their own batches.
- **Approve then type:** a value typed while Approve is being sent is saved to the card it was typed on, never carried to the next card.
- **Export:** a three-step import checklist after a real export; "Of these, to check" in the Save dialog.
- **Wording:** the Exported-before title isn't repeated in the body; "Pick Different first." names the misread; short why-text ("Email, website confirmed"); "47 more in other batches"; one sign-in idle line; the guides say Undo works on the current batch only; "Your admin: ask the front desk" only when no admin contact is set. Websites with non-ASCII names are checked in their punycode form.

## v0.4.6 (2026-10-28)

### Reviewer privacy everywhere, Needs admin flag, misread digits, clearer export (from the v0.4.5 tester reports)
- **Privacy:** one server rule for reviewers on the list, card page, photos, batch actions, look-alikes, History and Undo. Another batch's card is refused (404). A look-alike in another batch shows as a count only, with Different. No other batch ids in the merge list or the batch filter.
- **Undo** only covers your current batch and the last 2 hours, for the button and the click. The button hides when there is nothing to undo; admins see the batch name.
- **Blocked cards:** a reviewer's Approve says "An admin needs to confirm this." Reviewers see "Ask an admin." instead of Confirm on admin-only hints. New **Needs admin** button (with a reason); admins get a badge and a filter. Refused confirms are in the audit log.
- **Misreads:** a digit inside a word (Morg4n, Partn3rs, L3gal) in name, title, company or department, and "|" in title or department, are flagged. The toast names the misread.
- **Exported before:** one dialog, "Exported before (N). Approve anyway?", with Cancel focused. Different is remembered per pair ("Marked different"). "Seen before" only when the company or email is the same.
- **Export:** IMPORT-ME_ and NOT-FOR-IMPORT_ file names with seconds; the file count matches the downloads; one "Ready to import: X of Y clean, Z to check." line on screen, in the READ-ME, the summary and the CSV. The batch picker drops duplicate names and empty batches; reviewers see "All my batches".
- **Wording:** shorter address messages, one "ask an admin" line, the Review badge counts your own batches, the scan legend moved to Help, /health shows one commit. Guides name the misread fields and the email/website/address checks; the admin contact line can be filled at build time (GAC_ADMIN_CONTACT).

## v0.4.5 (2026-10-27)

### Memory fix, admin-only confirm for every field, safer merge and undo (from the v0.4.4 tester reports)
- **Memory leak fixed:** the app opened a new database connection on every lookup, and dropped connections weren't freed promptly. A few people polling the queue at once piled up thousands of them: about 4 GB in minutes, then the system stopped the app. Each worker now reuses one connection. Under the same load the app stays at about 350–400 MB. A 30-minute soak test (bench/mem_soak.py) checks it.
- **Guards:** at most 10 open sign-ins per person, at most 2 password checks at once, at most 3 queue lists built at once, and a memory watchdog that clears caches and logs a line above 1.5 GB. /health shows uptime and memory.
- **Only admins may Confirm** a blocked field, any field (name, title, company, department, email, website, address). Confirmations made earlier by reviewers no longer count at export. Each problem tells a reviewer: "Fix it, or ask an admin if the card is right."
- **Same (merge)** only inside the card's own batch, whoever is signed in.
- **Approve** always says when this person was exported before, also after Different, in one dialog where Cancel has the focus. An MC Trade look-alike alone no longer asks "Approve as a new person?". In the "AI check not finished" dialog, Cancel has the focus and Enter never approves.
- **Wait for the AI** now continues when the check is done (one message).
- **Undo** works only on the batch you are in and on the last 2 hours, and says what it will undo and when.
- **Export:** the READ-ME names the one file to import; the SUMMARY's "Why" column gives the real reasons. Your own batches are listed without "More batches…". Export can't be pressed while it is loading. Values that failed a check don't go into the merge note.
- **Privacy:** reviewers see only their own batches, and History doesn't show other people's export file names. Older batches get an owner by user id.
- **Smaller fixes:** card links have names for screen readers; History counts match their lists; "MC Trade" keeps its capitals in the dry run; one "Summary" link in Export history; mobile numbers get a space after the area code; shorter duplicate box.
- **Shorter wording:** the "AI check not finished" dialog no longer repeats its title; Different on one card says "(exported before)".
- **Guides:** a line for your admin's name and contact.

## v0.4.4 (2026-10-16)

### Admin-only confirm, safer merge, one "To check" number (from the v0.4.3 tester reports)
- **Only admins may Confirm** a blocked or misread email, website or address. Reviewers see the red box with "An admin needs to confirm this." The server enforces it. (This undoes the v0.4.3 staff-confirm change.)
- **Same (merge)** never writes into another person's card or batch (checked by the server). Every value that isn't kept, address included, goes into the note, and the note goes to the CSV Note column. Each row in the merge dialog shows what goes to the note.
- **One "To check" number** on the screen, in the Save dialog, the READ-ME totals, the dry run, the Preview and History. One wording: "May already be in MC Trade". The READ-ME only asks you to read "Check" lines when there are some.
- **After Different:** one dialog (AI, exported before, MC Trade) with Cancel. Approving again doesn't ask again; Enter still approves when nothing is new.
- **Website and company clean-ups** are marked "changed" again.
- **Export:** the batch picker no longer shows counts from another batch and says "Loading…" while it loads. A line says "Export marks these cards as exported. Preview doesn't." A summary workbook (-SUMMARY.xlsx) comes with the import file.
- **Reject on an exported card** says why it can't be rejected. "Reconnecting" clears when the server is back.
- **Queue badge** reads "63 · 4 reading".
- **Undo** moves on when an action is refused. Drafts are cleared from the browser at every sign-out; an idle sign-out keeps your draft on the server, for you only. Finished upload jobs are released from memory.
- **Help:** signed out, the page has no app menu. The heading shows the running version.
- **Hints:** no "one letter off the name" hint when the name itself is misread.
- **Old test data:** cards left pending after an export get the "export it again" mark and a history line (no reset).

## v0.4.3 (2026-10-16)

### Safer undo, sign-out and duplicates (from the v0.4.2 tester reports)
- **Undo** is refused once the card was exported after that action ("Change it by hand; it is then marked for re-export"). After Undo a short "Undone: …" message shows.
- **Idle sign-out on the server:** a session ends after the idle time even when the tab was closed. Background polling doesn't count as activity. The "Still there?" question names a card with unsaved changes and keeps them as your draft.
- **Approve after Different** still asks once when the person was exported before. History now says "approved (marked different from N cards)".
- **May already be in MC Trade** is treated the same everywhere: To check on the page, a "Needs review" list in the Preview, NEEDS REVIEW in the dry run, and a note in the CSV Check column. The batch list's "ready" count matches the check on first load.
- **"…example" email domains** pass only when the card's website has the same domain (theperfectexample.com with its website passes; goodyearheightsfamexample.com is blocked).
- **Same (merge):** the fuller address, company or department wins, and you can pick which value to keep per field. A value that isn't kept goes into the note, never dropped silently.
- **Blocked cards:** any staff member may Confirm a red box with a reason, which is logged. No more "Ask an admin".
- **Smaller fixes:** no uploads into another person's batch (checked by the server); batch owners matched by user id, not initials; the duplicate headline has no counts; one "AI check not finished" message, and "Wait for the AI" really waits; "Reconnecting" only on a real disconnect; no "changed" tag when nothing changed; the READ-ME "More notes" count no longer double counts; Scan shows the stored batch name; "Not you?" says it signs you out; Same isn't offered toward your own older batches unless the match is strong; reviewers see only their own export history; the signed-out help page has no app menu.

## v0.4.2 (2026-10-16)

### Who may export, who is signed in (from the v0.4.1 tester reports)
- **Export rights are enforced by the server:** a reviewer can export only their own batch. Other people's batches and **All batches** are for admins. The guides say the same.
- **You are: NAME** shows on every screen, with **Not you?**. After 30 minutes with no clicks the app signs out (never while photos are uploading). Admins can change the time with `GAC_IDLE_MINUTES` (0 = off).
- **Approve after Different** still asks once when the person was exported before or may already be in MC Trade. "Different" now removes the "check for a double import" note from the CSV and READ-ME. The Preview marks rows that may already be in MC Trade.
- **One count everywhere:** the Export page, the batch list ("ready"), the Ready-to-save sheet and the READ-ME use the same list. The READ-ME's "Other warnings" line is now "More notes: N other cards have a note in the CSV Check column".
- **Batch names** carry the date and your initials ("After Hours · Oct 16 · RR"); no more "(2) (1)". The batch name field is on the Scan page, not under More. A saved batch from another day or another person is never reused.
- **Someone else's batch** (admins): a clear warning line on the page and a named question before export.
- **Checks:** theperfectexample.com and similar whole-word names are no longer blocked.
- **Duplicates:** shorter text ("Same person? #520 and 24 more", no exported count), MC Trade is one line in the same box, other people's look-alikes say "Looks like #N", the box turns plain once answered, "Blocked" is in the legend, and the nested More in Ready to save is gone.
- **Undo** shows on screen right after Approve.
- **Help** opens at /help even when signed out. **/health** names the public release commit. The reviewer guide cover no longer promises an AI section.
- **Merges:** replaying a merge is refused (no doubled note); cards with no scan record are not treated as "same scanner".
- **Upload:** a photo can no longer sit on "Waiting to upload" forever (send errors offer Retry, a stuck request times out, and a photo lost to a page reload says so).

## v0.4.1 (2026-10-16)

### Safer review (from the v0.4.0 tester reports)
- **Enter:** a held key no longer approves card after card. There's a short pause after the next card loads. Enter never approves while you're typing in a field ("Esc, then Enter to approve") or while "Same person?" is unanswered. "Exported before" now defaults to **Cancel**.
- **Same person?** compares the best match (same scanner and batch first, then name, email and phone). The server refuses to merge unrelated cards or another reviewer's cards.
- **Phones:** look-alike letters (O, I, l) next to digits are read as digits. Digits are never dropped without a mark, and numbers that look off are flagged. "changed" now shows for every automatic change, including website and company.
- **Counts:** "To check", "Ready to save" and the export preview now agree, and "To check" lists the card numbers.
- **Merge:** the Same preview matches the result, Different carries into the export, a merged card no longer shows a red box, and each duplicate is asked about only once.
- **Reject** asks first and keeps an unsaved note.
- **Export:** your current batch is selected by default, the screen names the batch owner, and batch names stay unique.
- **Checks:** bestexample.com is no longer blocked; the "Morg4n" warning is back; Save and Reject are back on the bar; Confirm buttons stay after Save; a company that only looks misread can be confirmed.
- **Layout:** the side-by-side panel fits at 1280 px, the wrapping and spacing bugs are fixed, the preview table is roomier, the Same box and the links have names for screen readers, and tap targets are 44 px. Zoom shows nothing for a field that has no box.
- **Docs:** the guides, in-app help and demo video were remade from this version. They now say the same thing about Enter, Same/Different and who may export.

## v0.4.0 (2026-10-16)

### Calmer, faster review (Apple-style screens)
- **Tap a field to zoom:** clicking or tabbing into a field zooms the photo to where it was read. Esc shows the whole photo. When the place isn't known, the whole photo stays.
- **Review card:** photo left, fields right, one big **Approve** and **Skip**. Save, Reject, Delete, the AI check, the text read and the history are under **More**. Approve stays in view on long cards.
- **Shaky fields** get a soft yellow highlight and a short "Check" tag instead of a banner. The rules that block approval are unchanged.
- **Keys:** Enter approves, Tab goes to the next field, ←/→ change card, Ctrl+Z / ⌘Z undoes. Enter never approves while a dialog is open, while there are unsaved edits, or while an error shows.
- **Export:** one Export button (format under Format), then a "Ready to save" sheet with New contacts / Updated / To check, counted by the same server check as the export.
- **Scan:** one big drop area and one Scan button; batch name, folder, phone and the AI option are under More.
- **Duplicates:** "Same person?" with both cards side by side, differences highlighted, and Same / Different.
- **Light and dark** follow the computer's setting; the ◐ button in the header switches. Colours checked for 4.5:1 contrast.
- **Changed mark:** fields the automatic clean-up or the AI check changed show "changed" (hover to see what was read). No undo yet.
- Gentle motion between cards and for dialogs; none when the computer asks for reduced motion.

## v0.3.2 (2026-10-15)

### Plainer screens (from the newcomer test of 0.3.1)
- **Duplicate / MC Trade box:** one line ("Matches #9 Maria Delgado and 49 others", "Maybe in MC Trade: Maria Delgado (same email, same phone)"), details behind More, and only one **Different person** button on the card. "Merge", "+49", square brackets and "Profile ID" are gone from the box.
- **Export sign-off:** Format, Cards and Batch on separate lines; "new contacts" instead of "new-profile rows"; "may already be in MC Trade (test list)".
- **Fix:** right after an export the page said "Nothing to export yet. Approve some cards first."; it now says "All cards in this batch are exported."
- The "test 2 rows first" advice shows only when there are more than 2 rows. Export history rows are short: Excel · batch, then Download · READ-ME · Extra details.
- **READ-ME:** shorter and plain. Empty and zero lines are left out, each card gets one warning line, the columns note is said once, and the phone format moved to the Admin guide.
- **Labels:** sign-in says just "Card Scanner"; "Skip AI" is now **More → Skip the AI double-check**; "Reading method" is "Scan quality"; "Read quality" is "Scan"; the queue badge says "4 waiting in your batches"; the review page shows the shortcut keys (A, R, J, K, U) without opening anything.

## v0.3.1 (2026-10-15)

### Accuracy on real cards, reading fixes, more tests
#### Reading cards
- An address line with its label in front (**"Visitors and deliveries: 47 N Main St"**, **"Mailing address: PO Box 12"**) keeps its street, and the label no longer ends up in the address. A visitors/deliveries address on a card that also has a main address goes to *Other address*; when it is the card's only address, it is the address.
- A street number with a misread letter (**"25o8 Jonathan Terrace Ave"**) no longer loses the whole street line; **"P.0. Box"** is read as "P.O. Box".
- A phone number on the same line as an email address (**"E: mary@jones.com | T: 330-555-0102"**) is no longer dropped.
- Malformed requests to the scanner's API (wrong value types, ids too large) get a clear error instead of a server error.

#### Accuracy and testing
- **`bench/extract_eval_set.py`** turns the pilot's approved cards into a labelled test set for `bench/eval_bench.py` and prints, per field, how often reviewers had to fix what the scan read and whether the confidence score warned about it. It reads the database only, keeps cards approved unchanged (otherwise the set holds only failures), tags bulk-approved cards as weaker labels, and writes to the same folder as "Keep corrected cards as test examples", so photo retention and delete-on-request also clean its copies.
- New test layers: property tests for the card reader (Hypothesis), fuzzing of every API endpoint (Schemathesis) and browser tests of scan → review → approve → export (Playwright), all run by CI. `CLAUDE.md` describes the project's rules for AI coding agents.

### Audit fixes, part 3 (structure)
From the code audit in `docs/AUDIT-2026-10-15.md` (P2 items). Mostly invisible to users; it makes the code easier and safer to change.

- **A save is all-or-nothing.** If something fails half-way through saving a card (an approve with a merge, a bulk action, an AI accept), nothing of it is kept, instead of half of it.
- **`/api/scan`** (scripts on the scanner computer) records cards like the Scan page does, so the duplicate-photo check sees them.
- Starting the app in a script or test no longer starts the AI helper or wipes the public demo; that happens only when the scanner is actually served.
- **Code layout:**
  - `app/ui.py` (3,700 lines) is split into `pages`, `privacy`, `exporting`, `audit_log` and `admin_files`. `ui.<name>` still works.
  - `ui.js` (1,500 lines) is split into ES modules under `app/static/ui/{core,ui,views}`, with no build step.
  - Dead code removed; `tests/unit/README.md` maps features to test files.

### Audit fixes, part 2 (reliability, accuracy, speed, release)
From the code audit in `docs/AUDIT-2026-10-15.md` (P1 items).

#### Reading cards
- **"John Smith, CEO"** keeps CEO as the title; **"Smith, John"** is read as John Smith; names with **van / de / la** and compound surnames ("van der Meer", "de la Cruz") stay whole.
- **"P 330… / F 330…"** on one line: the second number is the fax, not a second work phone.
- A **"3rd Floor" / "Suite" line** between the street and the city stays in the address.
- **Two people on one card** ("John & Jane Smith") are flagged for review instead of producing a confident wrong name.
- Email addresses with a label glued on ("tom@hillco.com.tel") are cleaned up; newer web endings (.tech, .legal, .law …) are recognised.
- **QR codes:** escaped commas, folded lines and the address parts of a vCard are read correctly.
- The **AI double-check** now looks at the cropped card (sharper text), its suggestions for phone types are no longer lost, and the warnings shown after it describe the AI's values.

#### Speed
- **The review list is much faster with a real MC Trade contacts file:** about 2 seconds instead of 16-19 seconds for a 200-card batch against 10,000 contacts. The results are the same.
- "All batches" in the review queue loads 200 cards at a time ("Load more").
- The upload list stays fast with hundreds of photos (small thumbnails, only changed rows redrawn).

#### Reliability
- **Undo** always undoes the right change, even when two people save at the same moment.
- **Backups:** a failed backup is retried after 10 minutes (it used to wait for the next night) and shown in Admin → Settings, with the date of the last good backup.
- **Restoring an older backup no longer brings back cards deleted on request**; they are deleted again when the scanner starts.
- Uploading a new MC Trade template or contacts file keeps the old one until the new one is fully saved.
- After a crash, an upload whose card had already been saved is shown as done (it used to be blamed on the file).
- PDF and photo reading has a memory limit on Windows and Mac too (it was Linux-only).
- Signing in: wrong passwords typed on another computer no longer lock you out. Sessions end 7 days after sign-in at the latest.
- Two people can no longer get the same initials (a later account gets a number, e.g. AB2); this kept their batches and uploads apart.

#### Scan, review and export pages
- **Session expired while uploading:** the photos wait instead of failing. Sign in again in a new tab and they continue. Failed photos get a **Retry** button.
- **Desktop app:** the export message lists what was actually saved, and which files were cancelled in the Save dialog.
- Desktop folder pick includes PDFs, skips files over 25 MB and stops at 500 files / 300 MB.
- The "Export it" button and the "reload the page" link work again (they were blocked by the security policy).
- Screen readers are no longer flooded by the AI progress line; the Undo toast stays while you're in it.
- Phone: the camera turns off when the page is hidden; "Use camera app (sharper photo)" is always offered; the phone page always loads its newest code.

#### Security
- vCard exports can't be broken by a line break hidden in a phone, email or website (a phone with a line break can't be approved).
- Public demo: no phone pairing, no cancelling other visitors' uploads, and the card cap counts uploads still being read; a wipe also clears uploads in progress.
- The local AI helper requires a key (and keeps fewer copies of what it read).

#### Install and release
- CI tests on Windows, macOS and Linux, lints, checks dependencies for known vulnerabilities, and fails when recognition accuracy drops.
- The dependency lock file pins every package; Docker and the start scripts use it.
- Releases: read-only permissions except for publishing, the tag must match `VERSION`, notes come from this changelog, signing runs when certificates are configured, and the Windows upgrade removes old program files.

### Audit fixes, part 1 (data safety)
From the code audit in `docs/AUDIT-2026-10-15.md` (P0 items).

#### Your data
- **Changes are no longer silently undone.** A background job (AI check, export, retention) could write back an old copy of a card's settings over a reviewer's change (for example the MC Trade "create new / update existing" choice). Each writer now saves only what it changed.
- **Exports never mark cards they didn't contain.** If someone edits or approves a card while an export is being built, or between the sign-off and the export, the export is refused ("check the sign-off again") instead of marking the changed card as exported without its latest details. The export number shown after an export is always that export's own.
- **Card numbers are never reused** after a card is permanently deleted.
- **Permanent delete** is now one step: the card, its history clean-up and the audit-log entry are saved together, and both sides' photos and all their thumbnails are removed.
- **The AI double-check keeps running** after a database hiccup (it used to stop until the scanner was restarted).
- The database waits for a busy moment to pass instead of failing ("database is locked") and lets reviewers read while someone saves.

#### Admin
- **A refused settings or user change saves nothing.** Before, a bad value could leave the earlier settings saved, and changing your own password together with something refused still reset the password.

#### Backups
- **Desktop app: backups are kept next to the data folder** (`GAC Card Scanner Backups`), not inside the installed program, where an upgrade deleted them. **Backups made by v0.3 or older desktop builds are inside the program folder**: copy any you want to keep before upgrading.
- Backups no longer include the 3 GB AI helper, the app window's browser profile or log files.
- Docker: backups go to their own `gac-backups` volume (they failed before: the folder wasn't writable).
- A photo deleted while a backup runs no longer makes the whole backup fail.

#### Security
- First-time setup, and the open scan API for scripts on the same computer, now refuse requests that come through another website's name (DNS rebinding). Open the scanner by address (`localhost`, an IP address or this computer's name); a reverse proxy or fixed office name goes in `GAC_ALLOWED_HOSTS`.
- Upload size limits count the bytes actually received, not the size a request claims.
- Only plain photo formats are opened inside the web server process; oversized pictures are refused before they are decoded.

#### Scan page
- Starting a new batch while photos of the previous batch are still uploading is refused with a message. Before, the waiting photos were filed under the new batch.

#### Developers
- The unit tests write only to a temporary folder (no more "run from a copy").

## v0.3.0 (2026-10-15)
Brings the desktop app up to date with the pilot's review rounds 18–24.

### New inputs
- **PDF and iPhone HEIC/HEIF photos** can be scanned (each PDF page becomes a card). The desktop builds now bundle pypdfium2 and pillow-heif.
- **Cancel** a long scan: "Stopped. N kept, M not scanned"; nothing arrives late.
- **Skip AI** per scan, for busy events.

### Review
- Clear misreads **block approval** until fixed: a digit in a name, a phone with a letter or without an area code, a garbled company, an email or website with a lost dot, a house number with a letter in it.
- A value that really is printed that way can be **confirmed with a reason** (email, website and address by an admin). One audit row per confirmation.
- Real brand names such as LinkedIn, HubSpot, QuickBooks and E*Trade are no longer blocked.
- Each warning is shown once; plainer wording throughout.

### Batches and export
- The Review queue and Export open on **your newest batch**, and stay on it after an export.
- Exporting **someone else's batch** (or all batches) asks first and names the owner.
- The READ-ME is plain: totals first, "Check" lines, no internal jargon; "1 row" for a one-row file.

### Help
- Help is split into **Reviewer Start Here** and the **Admin & MC Trade Guide** (in-app pages and printable PDFs).

## v0.2.1 (2026-10-14)
Hotfix for the desktop app (Windows, Mac).

- **Exports save again in the desktop app.** In v0.2.0 the app's security policy blocked the desktop helper script, so the Excel/CSV/READ-ME files of an export (and other downloads) never reached your computer. They now open a Save dialog, one file after another, each starting in the folder you picked last. The app also no longer drops downloads it can't route through the Save dialog.
- **If you exported with v0.2.0**, the cards were marked exported and the scanner kept its own copy: your files are in the app data folder (File → Open data folder) under `exports`, and on the Export page under past exports.
- **Help PDF links work in the desktop app.** The printable guide opens in your normal browser.
- **The version line shows the build's commit** instead of "version 0.2.0 (unknown)".
- The example phone number in the docs and tests is now the made-up `330-555-0170 x4271`.
- Public demo mode: the review page no longer reloads itself over and over.

## v0.2.0 (2026-10-14)
Brings the desktop app up to date with the pilot's review rounds 6–17. Highlights from rounds 15–17:

### Safer admin changes and exports
- **Versions are required for admin changes.** Template upload/revert/remove, contacts-file upload/remove and settings saves must send the version they were based on. A missing version gets `428 version_required`, an outdated one `409 stale_admin`; nothing is changed and the refusal is written to the audit log.
- **Export sign-off checks.** The Export page sends back the template, contacts and card versions it showed. A real CSV / Excel / vCard export without them gets `428 version_required`; if anything changed since the sign-off it gets `409 stale_review` naming what changed. Nothing is exported or marked as exported. Previews and the dry run need no versions.
- Refused attempts (stale versions, busy export, stale review) appear in the audit log as "refused …" rows.

### Review screen fixes
- Pagination: the archived filter is applied before paging (correct `X-Total`), invalid `limit` values get `422 bad_limit`, `X-Limit` reports the limit used.
- An in-batch look-alike stays visible after a bulk reject ("May be the same person as card #N (rejected, this batch)").
- Approve checks the whole form first and lists every problem; duplicate reasons are shown once.
- The approve dialog no longer closes by itself while an AI check is running; counter and Prev/Next/J/K use the batch's real pending list; toast, save and navigation fixes.
- Reviewer pages no longer contain admin-only markup; the audit log shows the reviewer's username.

### Export content
- Phone extensions are exported as `330-555-0170 x4271`.
- International phone numbers are kept in the MC Trade Excel.
- Exported rows whose website could not be confirmed carry a **CHECK WEBSITE** warning.

### Also since v0.1.0
- Real-card accuracy rules (departments, international phones, look-alike email/O↔0, postfix clean-ups).
- Phone mode (scan with a phone on the same Wi-Fi), optional in-app update check against GitHub Releases, AI queue indicator.
- MC Trade template and contacts upload in Admin → Settings, backups, help guide.
- Desktop builds now bundle `VERSION` and the MC Trade column map.

## v0.1.0 (2026-10-14)
First public release: Windows installer and macOS disk images.
