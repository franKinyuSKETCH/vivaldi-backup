# AGENTS.md - Vivaldi Backup

Context for AI coding agents working on this repo. User docs are in `README.md`; this file covers what was decided and why.

## What it is

Single-file Python script that backs up and restores what Vivaldi Sync does not carry, so a profile can move to another PC without copying gigabytes of cache and machine-bound data (copying the whole profile also breaks extensions). MIT, published 2026-11-29.

- `vivaldi_backup.py` (English) and `vivaldi_backup_pt-BR.py` (Portuguese). **Same logic in both: change one, change the other.**
- Python 3.8+, standard library only. `tkinter` for the folder picker; without it the script asks for a typed path.
- Vivaldi must be closed while it runs.

## What it saves

- Saves: settings, layout, panels, toolbars, keyboard shortcuts, themes, background images, Speed Dial thumbnails, bookmarks with favicons, notes, menus, windows, tabs, workspaces, sessions, store extensions with their data, and unpacked ("load unpacked") extensions with their source folder.
- Optional, off by default: `Local Storage` (old extension settings, but also site data and logins).
- Never saves: cache, history, cookies, passwords, autofill.

## Decisions and why

- **Zip timestamps:** some extension files are dated 1979 and zip only accepts 1980+. Older dates are clamped to 1980. If the backup fails, the partial zip is deleted. The error used to be hidden because the "Press Enter" prompt came before it.
- **Unpacked extensions:** their manifest is not stored in the preferences, so the script reads it from the extension's own folder.
- **Extensions cannot be restored directly:** the extension list lives in `Secure Preferences`, signed per machine, and Vivaldi discards it on another PC. No workaround. So Vivaldi Sync reinstalls the extensions, and the script restores their data afterwards.
- **Guided restore in one window**, explaining every step, so it works months later without remembering anything:
  1. restore settings, theme, bookmarks and tabs;
  2. ask whether Vivaldi Sync is used. Yes: open Vivaldi and wait for the extensions to arrive. No: open each extension's store page;
  3. check what is installed ("39 of 41, missing X and Y");
  4. restore extension data once they are installed;
  5. unpacked extensions come back through "Load unpacked", using the `extensoes_locais_...` / `local_extensions_...` folder the script creates next to the zip.
- Without Sync each store extension takes 2 clicks: Chromium forbids installing without the user. Registry routes (forced policy, external install) were rejected as worse.
- After restore the theme may look light: it follows Windows light/dark mode. Not a bug.

## Testing

- Tested: backup on Windows 11, restore into a fresh Vivaldi in Windows Sandbox. Linux and macOS code paths exist but are untested.
- Windows Sandbox has no Python or winget: the README has the command to download the python.org installer (with `Include_tcltk=1`).

## Working rules

- **Never commit a backup zip** (personal data). `.gitignore` blocks `*.zip` and the restore folders; keep it that way.
- **Never push, release or comment before the owner has tested and said it can be published.**
- Commit with the GitHub noreply e-mail, never a personal e-mail.
- Public text (README, release notes): English first, then Portuguese.
- Work only in this clone. Copies of this folder elsewhere (cloud mirror, other PC) are one-way sync targets: never edit them, changes travel through git.
