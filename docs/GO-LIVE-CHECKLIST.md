# Pre-go-live checklist (GAC Card Scanner)

Do these steps, in order, before the first real event. Tick each one off and note who did it and when. The names in bold are what the screen says.

Record the date, tester, computer and OS, app version and exact installer (release URL and checksum, or source commit plus any local changes). Two builds can show the same version. Use a disposable installation with fictional cards for the checks below.

- [ ] On both Windows and macOS, verify the signature against [the signing guide](SIGNING.md) and record any warnings. Install the previous build, scan two test batches and back up to another disk. Close the app, upgrade, reopen and compare logins, counts, photos, decisions and export history. Restore into a separate test installation and compare again. Keep the original backup.
- [ ] In that test installation, archive both batches together and immediately press **Undo**. Check both counts. Archive again, sign out and back in, then use **Show archived → Bring back** for each batch. Record which actions the build supports. If a step fails, keep that build out of the pilot.

## 1. Logins: one per person
- [ ] In **Admin → Reviewers → Add a reviewer**, create an account for each staff member who scans or reviews cards. Use their real name and initials, because the initials are what the audit log and exports record. Give each person a temporary password; they are asked to change it when they first sign in.
- [ ] Create **at least two admins**, so one can reset the other's password.
- [ ] Make only the people who manage settings, templates, contacts and backups **Admin**. Everyone else is a **Reviewer** and works with their own batches.
- [ ] **Deactivate** every shared test login (the list marks accounts whose name starts with `qa-`). Their past actions stay in the audit log.
- [ ] If someone forgets their password, use **Admin → Reviewers → Reset password**. This sets a temporary password, signs them out everywhere and lifts the wrong-password lock. If no admin can sign in: **File → Backups and passwords** in the Windows or Mac app, on the scanner computer. With Docker or from the source code: the command under "Locked out" in DATA-TEAM-GUIDE.md.
- [ ] When someone leaves, **Deactivate** their account the same day.

## 2. Remove test data
- [ ] Check that there is a fresh backup in the backup folder (section 3). The scanner makes one every night while it is open, and soon after it starts if it missed one. On a source install you can also run `scripts/backup.sh`.
- [ ] Hide the test cards: in the **Review queue**, choose a test batch under **Batch** and click **Archive batch**. Repeat this for each test batch. The cards no longer show in the queue or in exports, but they are still stored. Wrong batch? **Undo** brings it back for up to 2 hours.
- [ ] If **every** card is a test card and the installed build passed the two-batch check, **Admin → Settings → Archive all test data…** (type CLEAR) hides them together. This build supports **Undo** across batches for that action. On older builds that lack the repair, archive one batch at a time.
- [ ] To remove test cards and photos for good, either delete them one at a time (open the card → **More → Delete…**), or start with an empty scanner: close it, move its data folder aside, start it again and create the admin account. The data folder is `%LOCALAPPDATA%\GAC Card Scanner` (Windows app), `~/Library/Application Support/GAC Card Scanner` (Mac app) or `data` (source install).

## 3. Computer, network and backups
- [ ] The scanner normally answers only on the computer it runs on. Leave it that way: don't set `GAC_HOST` unless the whole scanner really must be reachable from the network.
- [ ] Do you start it from the source code (`start.bat` or `start.command`)? Then the start window must say **Listening on this computer only**. If it says that the whole scanner is reachable from the network, remove the setting `GAC_HOST` and start the scanner again.
- [ ] Phones use **Scan cards → More → Scan with phone**. This opens only the phone's upload page, until 15 minutes after the last photo (4 hours at most). If you don't want it, switch it off: **Admin → Settings → Allow "Scan with phone"**.
- [ ] Put the backups on another disk, such as a USB drive or network share: set `GAC_BACKUP_DIR` to that folder. **Admin → Settings** warns while they are on the same computer. Without it they are in a folder next to the data folder (desktop app), in the `gac-backups` volume (Docker) or in `backups/` (source install).
- [ ] Know the way back: **File → Backups and passwords** in the Windows or Mac app lists the backups and puts one back. The admin Help (section 2, **More: backups**) has the steps for Docker and the source code.
- [ ] Practise a removal in the disposable installation. After backing up 20 fictional contacts to another disk, delete one via the scanner. Restore that backup in the **same test installation** and verify the remaining 19 contacts and their photos. The scanner can use the local deletion history. When restoring an older backup on a replacement computer, check removal requests made since the backup and reapply any missing deletions before giving access. Check downloaded copies separately.
- [ ] Decide on the update check: **Admin → Settings → Advanced → Check for new versions once a day**. It only looks; it never installs anything. **Admin → Settings** says when there is a new version.
- [ ] Decide on the **AI check** (optional; scanning, review and export work without it). In the desktop app an admin opens **Admin → Settings → AI check → Download AI helper (3 GB)**, then **Start AI helper**. Use a computer with 16 GB of memory and 5 GB of free disk space; under 12 GB it is probably too slow, and the page says so. The badge at the top must say **AI check: on** or **AI check: off**, as you intended.

## 4. MC Trade
- [ ] In MC Trade, **Admin → Manage Codes**: create the affiliation code **`CardScan-Pilot`**, spelled exactly like that. The scanner writes it on every row, and MC Trade refuses a file with a code it doesn't know. (Another code? Change it first in **Admin → Settings → Advanced → MC Trade affiliation code**.)
- [ ] In **Admin → Settings → MC Trade files**: upload GAC's own import template (**Upload template**) and upload GAC's real contacts (**Upload contacts file**; columns ProfileId, FirstName, LastName and Email).
- [ ] Leave **Allow updating existing contacts** off, except to make the test file in the next step. While it is off, the scanner makes no updates file.
- [ ] Arrange a **2-row test import** with an authorized admin in an approved test environment. Use its own template, contacts and affiliation code, one fictional new contact and one fictional existing member. For the update, switch on **Allow updating existing contacts**, choose **Same person: update their MC Trade contact**, approve it and export. **Then switch it off again**, and leave it off until you have checked both profiles, their employer links, affiliation and member-since dates. An import can't be undone. Use the [day-one checklist](../mctrade-dryrun/DAY-ONE-CHECKLIST.md) to record the results.
- [ ] Before you import updates, read the table **What the updates change in MC Trade** in the **Export** dialog.

## 5. One practice run
- [ ] Scan a few cards, review them, **Preview**, export and read the READ-ME. Agree who looks at the lines that start with **Check** before each import.
- [ ] Tell reviewers what a refused save means: **"Card #N changed since you opened it. Nothing was saved."** Reload the card, check it and save again. Nothing is ever half-saved. An export says the same when a card changed after you opened the export dialog.
- [ ] Tell reviewers that a field without a mark can still be wrong: compare every field with the photo.
