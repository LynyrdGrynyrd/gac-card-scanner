# Security

## Report a problem
Please report it privately, not in a public issue: a public report tells everyone before there is a fix.

1. Open **[Report a vulnerability](https://github.com/LynyrdGrynyrd/gac-card-scanner/security/advisories/new)** (GitHub sign-in needed; only
   the maintainers can read it).
2. Say which version you use (it is at the bottom of every page of the app), what you did, and what someone could see or change that they
   should not.
3. Use made-up cards in examples and pictures. Please don't send real people's contact details.

If GitHub shows you no report form, open a [normal issue](https://github.com/LynyrdGrynyrd/gac-card-scanner/issues/new) that says only "I found a
security problem, please open a private way to report it", with no details.

This is a small project with one maintainer. There is no guaranteed answer time and no reward.

## Supported version
Only the [latest release](https://github.com/LynyrdGrynyrd/gac-card-scanner/releases/latest) gets fixes. There are no fixes for older versions: install
the newest one, your cards stay.

## What the app is built for, and what it is not
The scanner is made for **one office**: one computer, a handful of people with their own sign-in, and phones on the same Wi-Fi.

- **Not for the open internet.** Don't give it a public address, forward a router port to it, or put it on a public server with real cards. It
  is a pilot that has not been hardened or independently tested for that.
- By default only the computer it runs on can reach it. "Scan with phone" opens one small upload page on the office network while a code is
  active; use it on a Wi-Fi network you trust.
- Card photos and contact details are stored unencrypted in the data folder, and so are the backups. Anyone who can open those folders can
  read them: use disk encryption (BitLocker or FileVault) and a computer account with a password.
- [Demo mode](docs/DEVELOPING.md#demo-mode) is for made-up cards on your own computer, not for a public website.
- The installers are not code-signed yet. Each release lists the checksums of its files in `SHA256SUMS.txt`.

What the scanner stores, who can see it and for how long: [PRIVACY-NOTE.md](PRIVACY-NOTE.md).
