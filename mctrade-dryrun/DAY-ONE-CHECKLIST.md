# Day one: when GAC has a real MC Trade export (and, later, an API key)
*Greater Akron Chamber · Card Scanner pilot. Tick each box. Nothing here needs a developer until Part C.*

## Part A: first real import with Excel (no API needed)
**Before you start**
- [ ] Pick one person to own the import (an MC Trade admin) and one to double-check.
- [ ] In MC Trade, **Admin → Manage Codes**: create the Affiliation Code **`CardScan-Pilot`** (exact spelling). Files that use a code MC Trade doesn't have are rejected. *(H1)*
- [ ] Decide with the membership lead: should event contacts come in as **Prospects** or **Neither**? *(H2: the Import screen asks Members / Prospects / Neither)*

**Get the real template and export**
- [ ] **Admin → Import Profiles → Download Template Here** in MC Trade. *(H1)* In the scanner: **Admin → Settings → MC Trade files → Upload template (.xlsx)**. It is saved as `mctrade_template.xlsx` in the scanner's data folder (the ONE template location); every export then copies its header row exactly, and Settings lists any template column the scanner doesn't fill.
- [ ] **The file you import is the scanner's own export**: Export → **MC Trade import (Excel)** gives `IMPORT-ME_GAC-MCTrade-….xlsx` (one sheet, template columns only, one row per person). Import that file. If it comes with `IMPORT-ME-UPDATES_GAC-MCTrade-…-UPDATES.xlsx`, that is a **separate** import (updates of existing profiles). The `-READ-ME.txt` and `-extra-columns.csv` are never imported.
- [ ] Before importing, on the Export page click **Look up in MC Trade** (the dry run): it shows UPDATE / CREATE / NEEDS REVIEW for every card, offline, without a terminal. Resolve every NEEDS REVIEW card in the scanner first. (The command-line `dryrun.py` below is optional, for a real MC Trade profile export.)
- [ ] **Profile Selector**: search all **active Individuals** → **Actions → Export All System Columns** (allow pop-ups for app.atlasams.com). *(H5)* Save the CSV on the scanner computer only.
- [ ] Do the same for **Organizations**, or one export with both if Org Indication is included.
- [ ] Optional (developer/IT): `python3 mctrade-dryrun/dryrun.py --export <scanner Excel> --crm "<MC Trade export.csv>"` does a similar check outside the scanner (keep the `-extra-columns.csv` of the same export in the same folder) and writes the match report as files. When the two disagree, go by the one in the app. If it stops with "could not find columns", add the real header names to `ALIASES` in `dryrun.py` (one line each).
- [ ] Upload the export of the individuals in the scanner: **Admin → Settings → MC Trade files → Upload contacts file (.xlsx or .csv)**. It needs the columns ProfileId, FirstName, LastName and Email. From then on the scanner spots existing members and fills in Profile IDs; before that it only knows 5 made-up sample contacts. Upload a fresh export before each import, and remove it afterwards.

**Rehearse**
- [ ] Open the match report (Export → **Look up in MC Trade**). Fix every **FIX FIRST** row in the scanner (blank name, bad email or phone, odd characters) and merge cards that are the same person twice; re-export and re-run. Then work through every other **NEEDS REVIEW** row in MC Trade first (search the name/email, decide, fix the card in the scanner or merge in MC Trade).
- [ ] Check 5 **UPDATE** rows by hand (there are none while updates are switched off, see the next steps): is it really the same person? Are the "old → new" changes right? (MC Trade overwrites every filled cell. Blank cells don't erase anything.) *(H3)*
- [ ] Check 5 **CREATE** rows by searching MC Trade by last name and email.
- [ ] **Make one update row for the test.** The scanner makes no updates file while **Admin → Settings → Allow updating existing contacts** is off, and it is off at the start. Switch it on. Open the card of one member whose member-since date you know, choose **Same person: update their MC Trade contact**, approve it and export. Then switch it off again, and leave it off until the test below has been checked in MC Trade.
- [ ] **Test with 2 rows** first: keep one row in a copy of each file (one new person, one member to update), import both copies and check the two profiles. If needed, delete the new test profile by hand afterwards, but never the member's. *(H1, H2: imports cannot be undone)* Look at these two points in particular; neither is settled yet:
  - **Open question for GAC: the member-since date of an updated member.** The scanner leaves **MemberSince** blank in the updates file. MemberClicks' help says two things: write `1/1/1900` there so the real date isn't overwritten *(H1, H2)*, and blank cells never erase anything *(H3)*. Note the date of the member in your update row before the import and look again after it. If it changed, stop: leave **Allow updating existing contacts** off and import no updates until the scanner is changed. Write the result in Part B.
  - **Is the new person linked to their employer?** How MC Trade makes that link from the import file is not confirmed (DOCS-NOTES.md §6). If the company is missing on the test profile, solve that before you import the rest.

**Import, in this order** (separate imports, as MC Trade requires *(H1)*)
- [ ] Before the full import, delete the rows you already imported in the test from the two files, so that nobody goes in twice.
- [ ] New organizations, if any: create them in MC Trade first (the dry-run report lists organizations it couldn't find).
- [ ] `IMPORT-ME_GAC-MCTrade-….xlsx` (the scanner's export) → Individuals, new profiles; relationship **Employer-Employee**; decide on "Main Contact as primary" (usually **no** for event contacts). In the duplicate checker, keep **Create new** only when you're sure it's a different person; otherwise **Ignore** the row and investigate. *(H2, H3)*
- [ ] `IMPORT-ME-UPDATES_GAC-MCTrade-…-UPDATES.xlsx` (if there is one) → Individuals, **updates**: rows match on Profile ID, so **Overwrite** is pre-selected. Check it. *(H3)*
- [ ] Wait for MC Trade's results email. Spot-check 10 profiles. **Profile Selector → Affiliation Code = CardScan-Pilot** lists everything imported. *(H1)*
- [ ] Delete the export and import files from Downloads and the desktop. Keep only the match report in the pilot folder.

## Part B: write down what you learned (10 minutes)
- [ ] Which template headers differed from ours (send them to the developer: they belong in `column_map.json` and the scanner's export).
- [ ] What the real export headers are (for `ALIASES`).
- [ ] How many NEEDS REVIEW rows were real duplicates vs false alarms.
- [ ] What the 2-row test showed about the member-since date and the employer link.

## Part C: when MemberClicks sends API credentials
*Developer work. Still: no writes until a person approves.*
- [ ] Request (GAC sends it): Client ID, Secret, **Tenant**, **API Base URI**, a **sandbox tenant**, rate limits, any fee. *(D1)*
- [ ] Create a dedicated, least-privilege MC Trade **user/group** for the integration; the token gets its permissions. *(D3)*
- [ ] Store the secret outside the code (environment / OS keychain). Never in the zip, the repo, or an email.
- [ ] Token: `POST https://www.weblinkauth.com/connect/token` (client_credentials, `scope=PublicWebApi`, `acr_values=tenant:<Tenant>`). Renew before `expires_in` (docs say 3600 s in one place and 24 h in another). *(D1, D2)*
- [ ] **Read-only first**: replace the CSV duplicate check with `GET Profiles?Email=…&RestrictToIndividual=true` and `GET Profiles?FirstName=…&LastName=…`, headers `Authorization: Bearer …` and `x-tenant`. Compare its answers with this dry run on 20 cards. *(D1, D4)*
- [ ] Find out on the **sandbox**: is `Email` search exact? Does `PUT Profile/{id}` clear omitted fields? Does `POST Profiles` with `MainRelatedProfileId` create the employer link, or is `PUT ProfileRelations` needed? Which `RelationTypeID` is Employer-Employee (`GET RelationTypes`)? *(D5–D7)*
- [ ] Writes only for approved cards, after a second "Send to MC Trade" click: `POST Profiles` (new) / `PUT Profile/{id}` (update) → `PUT ProfileRelations` → `POST Affiliations/AddProfilesToAffiliation?affCode=CardScan-Pilot`. Log every request and response in the audit log. *(D5–D8)*
- [ ] Optional: `POST Contacts` to record "met at <event>" on the profile. *(D3)*
- [ ] Undo plan: profiles tagged `CardScan-Pilot` can be listed with `GET Profiles?AffCodesAny=CardScan-Pilot`. Deleting is manual in MC Trade. *(D4, H2)*

Sources (H1–H8, D1–D9): see DOCS-NOTES.md §1.
