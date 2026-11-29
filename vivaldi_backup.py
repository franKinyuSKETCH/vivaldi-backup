#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Vivaldi browser state backup / restore (Windows, Linux and macOS).

Saves what Vivaldi Sync does NOT carry over: UI layout, panels, toolbars,
themes, background images, bookmarks, notes, menus, windows/tabs/workspaces,
extensions and their settings/data.
Does NOT save cache, history, cookies, passwords or autofill.

Usage:  python vivaldi_backup.py
The backup is written to a .zip next to this script.
Close Vivaldi before running it.
"""

import datetime
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import zipfile
from pathlib import Path

FORMAT_VERSION = 1
SCRIPT_DIR = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# What goes into the backup (relative to the profile folder, e.g. "User Data/Default")
# ---------------------------------------------------------------------------
PROFILE_FILES = [
    "Preferences",          # Vivaldi settings: UI, themes, toolbars, panels, shortcuts...
    "Secure Preferences",   # registry of installed extensions
    "Bookmarks", "Bookmarks.bak",
    "Favicons",             # bookmark / speed dial icons
    "Notes", "Notes.bak",
    "contextmenu.json", "contextmenu.bak",
    "mainmenu.json", "mainmenu.bak",
    "file_mapping.json",    # background / theme images
    "Calendar", "Contacts",
    "Vivaldi Profile.ico",
]

PROFILE_DIRS = [
    "Sessions",                    # windows, tabs, workspaces, saved sessions
    "VivaldiThumbnails",           # speed dial thumbnails
    "VivaldiDirectMatchIcons",
    "SyncedFiles",                 # theme / background images
    "Local App Settings",          # data of Vivaldi's own UI
    "Sync App Settings",
    "Extensions",                  # code of Web Store extensions
    "Local Extension Settings",    # extension settings (chrome.storage.local)
    "Sync Extension Settings",
    "Managed Extension Settings",
    "Extension State",
    "Extension Rules",
    "Extension Scripts",
    "DNR Extension Rules",
    "Storage/ext",                 # extension storage
]

# Files encrypted with a machine-specific key: useless on another computer.
# On restore they are moved to the safety folder so Vivaldi rebuilds them
# from the unencrypted versions.
MACHINE_BOUND = {
    "Bookmarks": ["EncryptedBookmarks2", "EncryptedBookmarks2.bak", "EncryptedAccountBookmarks2"],
    "Sessions": ["Sessions_Encrypted"],
}

# Extension settings/data (stored in per-extension-ID folders)
EXT_DATA_DIRS = ("Local Extension Settings", "Sync Extension Settings", "Storage/ext")

# Only valid on the SAME computer: the extension registry in 'Secure Preferences'
# is signed with a machine key, and Vivaldi discards it on another computer.
# There, extensions are reinstalled (Sync or Web Store) and then their data restored.
SAME_MACHINE_ONLY = {"Secure Preferences", "Extensions", "Extension State",
                     "Extension Rules", "Extension Scripts", "DNR Extension Rules"}

EXT_LOCATION_UNPACKED = 4
EXT_LOCATION_COMPONENT = 5


# ---------------------------------------------------------------------------
# Interaction helpers
# ---------------------------------------------------------------------------
def ask_choice(question, options, default=None):
    """options: list of (key, label). Returns the chosen key."""
    print()
    print(question)
    for i, (_, label) in enumerate(options, 1):
        mark = "  (default)" if default is not None and options[i - 1][0] == default else ""
        print(f"  {i}) {label}{mark}")
    while True:
        ans = input("> ").strip()
        if not ans and default is not None:
            return default
        if ans.isdigit() and 1 <= int(ans) <= len(options):
            return options[int(ans) - 1][0]
        print("Invalid option, try again.")


def ask_yes_no(question, default=False):
    suffix = " [Y/n] " if default else " [y/N] "
    while True:
        ans = input(question + suffix).strip().lower()
        if not ans:
            return default
        if ans in ("y", "yes", "s", "sim"):
            return True
        if ans in ("n", "no", "nao", "não"):
            return False


def banner(title):
    print("\n" + "=" * 72)
    print(f"  {title}")
    print("=" * 72)


def pause(msg="Press Enter to continue..."):
    input(f"\n{msg}")


def detect_os():
    s = platform.system()
    return {"Windows": "windows", "Linux": "linux", "Darwin": "mac"}.get(s)


def timestamp():
    return datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


# ---------------------------------------------------------------------------
# Locating Vivaldi
# ---------------------------------------------------------------------------
def user_data_candidates(os_choice):
    home = Path.home()
    if os_choice == "windows":
        local = os.environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        return [Path(local) / "Vivaldi" / "User Data"]
    if os_choice == "mac":
        return [home / "Library" / "Application Support" / "Vivaldi"]
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    return [
        cfg / "vivaldi",
        cfg / "vivaldi-snapshot",
        home / ".var" / "app" / "com.vivaldi.Vivaldi" / "config" / "vivaldi",  # flatpak
        home / "snap" / "vivaldi" / "current" / ".config" / "vivaldi",         # snap
    ]


def choose_user_data(os_choice, must_exist):
    cands = user_data_candidates(os_choice)
    existing = [c for c in cands if c.is_dir()]
    options = [(str(c), str(c)) for c in (existing if existing else cands[:1])]
    options.append(("__custom__", "Other path (type it)"))
    if len(options) == 2 and existing:
        print(f"\nVivaldi data folder found: {existing[0]}")
        if ask_yes_no("Use this folder?", default=True):
            return existing[0]
        choice = "__custom__"
    else:
        choice = ask_choice("Which Vivaldi data folder should be used?", options, default=options[0][0])
    if choice == "__custom__":
        choice = input("Path to Vivaldi's 'User Data' folder: ").strip().strip('"')
    path = Path(choice).expanduser()
    if must_exist and not path.is_dir():
        sys.exit(f"Folder not found: {path}")
    return path


def list_profiles(user_data):
    profs = []
    for d in sorted(user_data.iterdir()):
        if d.is_dir() and (d / "Preferences").is_file() and d.name not in ("Guest Profile", "System Profile"):
            profs.append(d.name)
    return profs


def vivaldi_running(os_choice):
    try:
        if os_choice == "windows":
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq vivaldi.exe"],
                                 capture_output=True, text=True, errors="ignore").stdout
            return "vivaldi.exe" in out.lower()
        pattern = "Vivaldi" if os_choice == "mac" else "vivaldi(-bin|-stable|-snapshot)?"
        r = subprocess.run(["pgrep", "-i", "-x", pattern], capture_output=True, text=True)
        return r.returncode == 0
    except FileNotFoundError:
        print("(Could not check whether Vivaldi is running. Please make sure it is closed.)")
        return False


def ensure_closed(os_choice):
    while vivaldi_running(os_choice):
        print("\n⚠  Vivaldi is running. Close ALL its windows (and check the system tray).")
        input("Press Enter once it is closed...")


def find_vivaldi_exe(os_choice, user_data):
    if os_choice == "windows":
        cands = [user_data.parent / "Application" / "vivaldi.exe",
                 Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Vivaldi" / "Application" / "vivaldi.exe"]
    elif os_choice == "mac":
        cands = [Path("/Applications/Vivaldi.app/Contents/MacOS/Vivaldi")]
    else:
        cands = [Path(p) for p in (shutil.which(n) for n in ("vivaldi", "vivaldi-stable", "vivaldi-snapshot")) if p]
    for c in cands:
        if c.is_file():
            return str(c)
    return None


def open_in_vivaldi(os_choice, user_data, urls):
    exe = find_vivaldi_exe(os_choice, user_data)
    if exe:
        kwargs = {"start_new_session": True} if os_choice != "windows" else \
            {"creationflags": getattr(subprocess, "DETACHED_PROCESS", 0)}
        subprocess.Popen([exe] + urls, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        print("\n→ Vivaldi has been opened.")
    elif urls:
        print("\n(Vivaldi executable not found; opening in the default browser.)")
        import webbrowser
        for u in urls:
            webbrowser.open(u)
    else:
        print("\n→ Vivaldi executable not found. Please open Vivaldi manually.")


# ---------------------------------------------------------------------------
# Extensions
# ---------------------------------------------------------------------------
def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def resolve_ext_name(name, ext_dir, manifest):
    if not name.startswith("__MSG_") or not ext_dir:
        return name
    key = name[6:-2]
    locale = manifest.get("default_locale", "en")
    msgs = load_json(ext_dir / "_locales" / locale / "messages.json")
    for k, v in msgs.items():
        if k.lower() == key.lower():
            return v.get("message", name)
    return name


def read_extensions(profile_dir):
    """List of (id, name, location, absolute_path_if_unpacked)."""
    settings = {}
    for f in ("Preferences", "Secure Preferences"):
        settings.update(load_json(profile_dir / f).get("extensions", {}).get("settings", {}))
    result = []
    for ext_id, info in settings.items():
        manifest = info.get("manifest") or {}
        loc = info.get("location")
        path = info.get("path", "")
        if loc == EXT_LOCATION_UNPACKED and path and not manifest:
            # unpacked extensions don't store their manifest in preferences: read it from disk
            manifest = load_json(Path(path) / "manifest.json") or {"name": Path(path).name}
        if not manifest or loc == EXT_LOCATION_COMPONENT:
            continue
        ext_dir = None
        if loc == EXT_LOCATION_UNPACKED:
            ext_dir = Path(path)
        elif path:
            ext_dir = profile_dir / "Extensions" / path
        name = resolve_ext_name(manifest.get("name", ext_id), ext_dir, manifest)
        result.append((ext_id, name, loc, path if loc == EXT_LOCATION_UNPACKED else None))
    return sorted(result, key=lambda e: e[1].lower())


def installed_ext_ids(user_data, profiles):
    ids = set()
    for p in profiles:
        if (user_data / p).is_dir():
            ids.update(e[0] for e in read_extensions(user_data / p))
    return ids


def store_id(url):
    return url.rstrip("/").rsplit("/", 1)[-1]


def store_links(zf, profiles):
    """Reads the extension list from the zip and returns [(name, url)] for the chosen profiles."""
    names = set(zf.namelist())
    # accepts backups from the English (extensions.txt) and Portuguese (extensoes.txt) versions
    fname = next((n for n in ("extensions.txt", "extensoes.txt") if n in names), None)
    if not fname:
        return []
    text = zf.read(fname).decode("utf-8")
    current, seen, out = None, set(), []
    for line in text.splitlines():
        m = re.match(r"===== (?:Profile|Perfil): (.+) =====", line)
        if m:
            current = m.group(1)
            continue
        m = re.match(r"(.*?)\s+->\s+(https://chromewebstore\.google\.com/detail/[a-p]{32})\s*$", line)
        if m and current in profiles and m.group(2) not in seen:
            seen.add(m.group(2))
            out.append((m.group(1), m.group(2)))
    return out


# ---------------------------------------------------------------------------
# BACKUP
# ---------------------------------------------------------------------------
def collect_units(profile_dir, include_local_storage):
    units = [f for f in PROFILE_FILES if (profile_dir / f).is_file()]
    units += [d for d in PROFILE_DIRS if (profile_dir / d).is_dir()]
    idb = profile_dir / "IndexedDB"
    if idb.is_dir():
        units += [f"IndexedDB/{c.name}" for c in sorted(idb.iterdir())
                  if c.name.startswith("chrome-extension_")]
    if include_local_storage and (profile_dir / "Local Storage").is_dir():
        units.append("Local Storage")
    return units


def add_path_to_zip(zf, src, arc_base, stats):
    if src.is_file():
        try:
            zf.write(src, arc_base)
            stats["files"] += 1
            stats["bytes"] += src.stat().st_size
        except (OSError, ValueError) as e:
            stats["errors"].append(f"{src}: {e}")
        return
    for root, dirs, files in os.walk(src):
        root_p = Path(root)
        rel_root = root_p.relative_to(src).as_posix()
        if not dirs and not files:  # keep empty folders
            zf.writestr((arc_base if rel_root == "." else f"{arc_base}/{rel_root}") + "/", b"")
            continue
        for name in files:
            fp = root_p / name
            arc = f"{arc_base}/{name}" if rel_root == "." else f"{arc_base}/{rel_root}/{name}"
            try:
                zf.write(fp, arc)
                stats["files"] += 1
                stats["bytes"] += fp.stat().st_size
            except (OSError, ValueError) as e:
                stats["errors"].append(f"{fp}: {e}")


def do_backup(os_choice):
    user_data = choose_user_data(os_choice, must_exist=True)
    profiles = list_profiles(user_data)
    if not profiles:
        sys.exit("No profile found in this folder.")
    print(f"\nProfiles found: {', '.join(profiles)}")
    if len(profiles) > 1:
        sel = ask_choice("Which profiles should be backed up?",
                         [("all", "All")] + [(p, p) for p in profiles], default="all")
        if sel != "all":
            profiles = [sel]

    print("\n'Local Storage' holds settings of some older extensions, but also website")
    print("data (which may include sessions/logins). It is excluded by default.")
    include_ls = ask_yes_no("Include 'Local Storage'?", default=False)

    ensure_closed(os_choice)

    out = SCRIPT_DIR / f"vivaldi_backup_{socket.gethostname()}_{timestamp()}.zip"
    meta = {
        "format_version": FORMAT_VERSION,
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
        "source_os": os_choice,
        "source_host": socket.gethostname(),
        "vivaldi_version": (user_data / "Last Version").read_text(errors="ignore").strip()
        if (user_data / "Last Version").is_file() else "",
        "profiles": {},
        "unpacked_extensions": {},
    }
    stats = {"files": 0, "bytes": 0, "errors": []}
    ext_report = []

    print(f"\nCreating {out.name} ...")
    try:
        _write_backup_zip(out, user_data, profiles, include_ls, meta, stats, ext_report)
    except BaseException:
        # never leave an incomplete zip that looks like a valid backup
        try:
            out.unlink()
        except OSError:
            pass
        print(f"\n✖ Backup FAILED — the incomplete file {out.name} was deleted.")
        raise

    size_mb = out.stat().st_size / 1024 / 1024
    print(f"\n✔ Backup created: {out}")
    print(f"  {stats['files']} files, {stats['bytes'] / 1024 / 1024:.1f} MB uncompressed, zip is {size_mb:.1f} MB")
    if stats["errors"]:
        print(f"\n⚠ {len(stats['errors'])} item(s) could not be read:")
        for e in stats["errors"][:20]:
            print("   -", e)


def _write_backup_zip(out, user_data, profiles, include_ls, meta, stats, ext_report):
    # strict_timestamps=False: files dated before 1980 (common in extensions)
    # are stored as 1980 instead of raising an error
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6,
                         allowZip64=True, strict_timestamps=False) as zf:
        for prof in profiles:
            pdir = user_data / prof
            units = collect_units(pdir, include_ls)
            meta["profiles"][prof] = units
            print(f"\n[{prof}]")
            for u in units:
                print(f"  + {u}")
                add_path_to_zip(zf, pdir / u, f"profiles/{prof}/{u}", stats)

            exts = read_extensions(pdir)
            ext_report.append(f"===== Profile: {prof} =====")
            unpacked = []
            for ext_id, name, loc, upath in exts:
                if upath:
                    ext_report.append(f"[LOCAL] {name}  ({ext_id})  -> {upath}")
                    src = Path(upath)
                    if src.is_dir():
                        print(f"  + unpacked extension: {name}")
                        add_path_to_zip(zf, src, f"unpacked_extensions/{prof}/{ext_id}", stats)
                        unpacked.append({"id": ext_id, "name": name, "original_path": upath})
                    else:
                        stats["errors"].append(f"Unpacked extension not found: {upath}")
                else:
                    ext_report.append(f"{name}  ->  https://chromewebstore.google.com/detail/{ext_id}")
            ext_report.append("")
            meta["unpacked_extensions"][prof] = unpacked

        # profile names/icons (nothing encryption-related from Local State)
        info_cache = load_json(user_data / "Local State").get("profile", {}).get("info_cache", {})
        zf.writestr("local_state_profiles.json",
                    json.dumps({p: info_cache[p] for p in profiles if p in info_cache},
                               indent=2, ensure_ascii=False))
        zf.writestr("extensions.txt", "\n".join(ext_report))
        zf.writestr("metadata.json", json.dumps(meta, indent=2, ensure_ascii=False))


# ---------------------------------------------------------------------------
# RESTORE
# ---------------------------------------------------------------------------
def pick_zip():
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        path = filedialog.askopenfilename(
            title="Select the Vivaldi backup",
            initialdir=str(SCRIPT_DIR),
            filetypes=[("Vivaldi backup", "*.zip"), ("All files", "*")],
        )
        root.destroy()
        return Path(path) if path else None
    except Exception:
        print("(File picker unavailable — on Linux install the python3-tk package.)")
        p = input("Type the path to the .zip file: ").strip().strip('"')
        return Path(p).expanduser() if p else None


def safe_target(base, rel):
    target = (base / rel).resolve()
    base_r = base.resolve()
    if target != base_r and base_r not in target.parents:
        raise ValueError(f"Suspicious path in zip: {rel}")
    return target


def unit_of(rel, units):
    for u in units:
        if rel == u or rel.startswith(u + "/"):
            return u
    return None


def extract_prefix(zf, prefix, dest, units=None):
    """Extracts members under 'prefix'. With 'units', only those belonging to these units."""
    count = 0
    for info in zf.infolist():
        if not info.filename.startswith(prefix):
            continue
        rel = info.filename[len(prefix):]
        if not rel:
            continue
        if units is not None and unit_of(rel.rstrip("/"), units) is None:
            continue
        target = safe_target(dest, rel)
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
        count += 1
    return count


def move_aside(src, safety_root, rel):
    if not src.exists():
        return False
    dst = safety_root / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return True


def is_ext_data_unit(u):
    return u in EXT_DATA_DIRS or u.startswith("IndexedDB/chrome-extension_")


def open_backup():
    zpath = pick_zip()
    if not zpath or not zpath.is_file():
        sys.exit("No file selected.")
    zf = zipfile.ZipFile(zpath)
    try:
        meta = json.loads(zf.read("metadata.json"))
    except KeyError:
        zf.close()
        sys.exit("This zip does not look like a backup made by this script (metadata.json is missing).")
    print(f"\nBackup from {meta.get('created')}  |  source: {meta.get('source_os')} / "
          f"{meta.get('source_host')}  |  Vivaldi {meta.get('vivaldi_version') or '?'}")
    print(f"Profiles in backup: {', '.join(meta['profiles'])}")
    return zpath, zf, meta


def select_profiles(meta):
    profiles = list(meta["profiles"])
    if len(profiles) > 1:
        sel = ask_choice("Which profiles should be restored?",
                         [("all", "All")] + [(p, p) for p in profiles], default="all")
        if sel != "all":
            profiles = [sel]
    return profiles


def confirm_safety(user_data):
    safety = user_data.parent / f"Vivaldi_before_restore_{timestamp()}"
    print(f"\nCurrent files that will be replaced are MOVED to:\n  {safety}")
    print("(If something goes wrong, close Vivaldi and copy them back.)")
    if not ask_yes_no("Continue?", default=True):
        return None
    return safety


def restore_units(zf, meta, user_data, profiles, unit_filter, safety):
    for prof in profiles:
        units = [u for u in meta["profiles"][prof] if unit_filter(u)]
        pdir = user_data / prof
        pdir.mkdir(parents=True, exist_ok=True)
        print(f"\n[{prof}]")
        to_move = list(units)
        for plain, encs in MACHINE_BOUND.items():
            if plain in units:
                to_move += encs
        for u in to_move:
            move_aside(pdir / u, safety / prof, u)
        n = extract_prefix(zf, f"profiles/{prof}/", pdir, units)
        print(f"  {n} files restored")


def merge_local_state(zf, user_data, profiles, safety):
    """Profile names/icons in Local State (merged, encryption keys untouched)."""
    try:
        backup_cache = json.loads(zf.read("local_state_profiles.json"))
    except KeyError:
        return
    backup_cache = {p: v for p, v in backup_cache.items() if p in profiles}
    if not backup_cache:
        return
    ls_path = user_data / "Local State"
    if ls_path.is_file():
        safety.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ls_path, safety / "Local State")
    ls = load_json(ls_path)
    cache = ls.setdefault("profile", {}).setdefault("info_cache", {})
    for p, v in backup_cache.items():
        cache.setdefault(p, {}).update(v)
    with open(ls_path, "w", encoding="utf-8") as f:
        json.dump(ls, f, ensure_ascii=False)


def extract_unpacked(zf, zpath, meta, profiles):
    items = [(p, e) for p in profiles for e in meta.get("unpacked_extensions", {}).get(p, [])]
    out = []
    if not items:
        return out
    dest_root = zpath.parent / f"local_extensions_{timestamp()}"
    for prof, e in items:
        safe_name = "".join(c if c.isalnum() or c in " -_." else "_" for c in e["name"]).strip() or e["id"]
        d = dest_root / prof / safe_name
        extract_prefix(zf, f"unpacked_extensions/{prof}/{e['id']}/", d)
        out.append((e["name"], d))
    return out


def print_unpacked_instructions(unpacked):
    if not unpacked:
        print("No unpacked extensions in this backup — nothing to do here.")
        return
    print("These extensions do NOT come from the Web Store or Sync. Their folders were copied to:\n")
    for name, d in unpacked:
        print(f"  • {name}\n      {d}")
    print("""
Tip: move each folder to a permanent location before installing — if the folder
is deleted later, the extension stops working.

To install each one:
  1. In Vivaldi, open  vivaldi://extensions
  2. Turn on 'Developer mode' (toggle in the top right corner)
  3. Click 'Load unpacked' and pick the extension's folder

Note: settings of unpacked extensions may not come back, because their ID
depends on the folder they live in. Reconfigure them if needed.""")


def wait_for_extensions(os_choice, user_data, profiles, links, uses_sync):
    """Waits for the user to install the extensions and checks what is installed."""
    expected = {store_id(u): (n, u) for n, u in links}
    while True:
        pause("When you're done, CLOSE Vivaldi and press Enter here...")
        ensure_closed(os_choice)
        installed = installed_ext_ids(user_data, profiles)
        missing = [v for k, v in expected.items() if k not in installed]
        print(f"\n{len(expected) - len(missing)} of {len(expected)} extensions from the backup are installed.")
        if not missing:
            print("✔ All installed!")
            return True
        print("Still missing:")
        for n, _ in missing:
            print(f"  - {n}")
        choice = ask_choice("What now?", [
            ("wait", "Open Vivaldi again and wait longer (Sync may still be downloading)"),
            ("open", "Open the Web Store pages for the missing ones only"),
            ("go", "Continue anyway (restore data for the installed ones)"),
            ("skip", "Skip restoring extension data"),
        ], default="wait" if uses_sync else "open")
        if choice == "go":
            return True
        if choice == "skip":
            return False
        open_in_vivaldi(os_choice, user_data, [u for _, u in missing] if choice == "open" else [])


RESTORE_OVERVIEW = """\
How it works (keep this window open until the end, the script guides you):

  STEP 1  Restores settings: UI, layout, theme, background image,
          bookmarks, notes, windows/tabs/workspaces.
  STEP 2  You open Vivaldi and the extensions get reinstalled — by Sync
          (automatic) or from the Web Store (the script opens the pages).
          Why? The extension registry is tied to the original computer and
          Vivaldi discards it on another machine.
  STEP 3  With Vivaldi closed, the script restores the extensions'
          SETTINGS/data on top of the freshly installed ones.
  STEP 4  Shows how to install unpacked extensions (not from the Web Store).

Before starting: install Vivaldi, open it once and close it.
Everything that gets replaced is saved first, so it can be undone."""


def do_restore(os_choice):
    banner("RESTORE BACKUP")
    print(RESTORE_OVERVIEW)
    pause()

    zpath, zf, meta = open_backup()
    with zf:
        if meta.get("source_os") != os_choice:
            print("⚠ Backup from another operating system: settings should work, but paths")
            print("  (downloads folder etc.) may need adjusting.")

        user_data = choose_user_data(os_choice, must_exist=False)
        if not user_data.is_dir():
            print(f"\nThe folder {user_data} does not exist.")
            print("Ideally, open Vivaldi once (so it creates the profile) and close it.")
            if not ask_yes_no("Create the folder and continue anyway?", default=False):
                return
            user_data.mkdir(parents=True)

        same_machine = meta.get("source_host") == socket.gethostname()
        profiles = select_profiles(meta)
        safety = confirm_safety(user_data)
        if not safety:
            return
        ensure_closed(os_choice)

        banner("STEP 1/4 — Restoring settings")
        restore_units(zf, meta, user_data, profiles,
                      lambda u: same_machine or u not in SAME_MACHINE_ONLY, safety)
        merge_local_state(zf, user_data, profiles, safety)
        unpacked = extract_unpacked(zf, zpath, meta, profiles)
        links = store_links(zf, profiles)
        print("\n✔ Settings restored.")

        if same_machine:
            print("\nBackup from the SAME computer: extensions were restored as well.")
            print("If any shows up as 'corrupted', click 'Repair'.")
        elif links:
            banner(f"STEP 2/4 — Reinstall the {len(links)} Web Store extensions")
            uses_sync = ask_yes_no("Do you use Vivaldi Sync (Vivaldi account) with extensions?", default=True)
            if uses_sync:
                print("""
Do this in Vivaldi now:
  1. Sign in to your Vivaldi account (Settings > Sync) if you aren't already.
  2. Wait for Sync to reinstall the extensions — watch  vivaldi://extensions
  3. Meanwhile, check that UI, theme, bookmarks and tabs are back.""")
                open_in_vivaldi(os_choice, user_data, [])
            else:
                print(f"""
I'll open the Web Store pages of the {len(links)} extensions. In each tab, click
'Add to Chrome' and then 'Add extension'.
Meanwhile, check that UI, theme, bookmarks and tabs are back.""")
                open_in_vivaldi(os_choice, user_data, [u for _, u in links])

            if wait_for_extensions(os_choice, user_data, profiles, links, uses_sync):
                banner("STEP 3/4 — Restoring extension settings/data")
                restore_units(zf, meta, user_data, profiles, is_ext_data_unit,
                              safety / "step3_extension_data")
                print("\n✔ Extension data restored.")
            else:
                print("\nExtension data was NOT restored. To do it later: run the script and")
                print("choose 'Restore extension data only'.")

    banner("STEP 4/4 — Unpacked extensions")
    print_unpacked_instructions(unpacked)

    banner("DONE!")
    print(f"""Open Vivaldi and check everything.

• If the theme isn't what you expected: Vivaldi can switch themes based on the
  system's light/dark mode (Settings > Themes > Schedule).
• The files that existed before the restore were saved to:
    {safety}
  If something went wrong, close Vivaldi and copy them back. If all is fine,
  you can delete that folder.""")


def do_restore_ext_data(os_choice):
    banner("RESTORE EXTENSION DATA ONLY")
    print("Restores the extensions' settings/data on top of the extensions that are")
    print("already installed. Use it once the extensions were reinstalled (Sync or Web Store).")
    zpath, zf, meta = open_backup()
    with zf:
        user_data = choose_user_data(os_choice, must_exist=True)
        profiles = select_profiles(meta)
        safety = confirm_safety(user_data)
        if not safety:
            return
        ensure_closed(os_choice)
        links = store_links(zf, profiles)
        if links:
            installed = installed_ext_ids(user_data, profiles)
            missing = [n for n, u in links if store_id(u) not in installed]
            if missing:
                print(f"\n⚠ {len(missing)} extension(s) from the backup are not installed (their data")
                print("  is restored too, but only used if you install them):")
                for n in missing:
                    print(f"  - {n}")
        restore_units(zf, meta, user_data, profiles, is_ext_data_unit, safety)
    print("\n✔ Extension data restored. Open Vivaldi.")


# ---------------------------------------------------------------------------
INTRO = """\
This script backs up and restores the Vivaldi "state" that Sync does NOT carry:
UI/layout, panels, toolbars, themes, background images, bookmarks, notes,
windows/tabs/workspaces, menus, extensions and their settings.
It does NOT save: cache, history, cookies, passwords or autofill.

  • BACKUP   creates a .zip in the same folder as this script.
  • RESTORE  pick a .zip and get guided step by step.

Close Vivaldi before starting."""


def main():
    banner("Vivaldi Backup / Restore")
    print(INTRO)
    detected = detect_os()
    os_choice = ask_choice("Which operating system is this?",
                           [("windows", "Windows"), ("linux", "Linux"), ("mac", "macOS")],
                           default=detected)
    if detected and os_choice != detected:
        print(f"⚠ Detected '{detected}', but you chose '{os_choice}'. Paths may not exist.")
    action = ask_choice("What do you want to do?",
                        [("backup", "Create a backup"),
                         ("restore", "Restore a backup (guided, step by step)"),
                         ("extdata", "Restore extension data only (if you skipped that step)")])
    if action == "backup":
        banner("CREATE BACKUP")
        do_backup(os_choice)
    elif action == "restore":
        do_restore(os_choice)
    else:
        do_restore_ext_data(os_choice)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")
    except SystemExit as e:
        if e.code not in (None, 0):
            print(f"\n{e.code}")
    except Exception:
        import traceback
        print("\n✖ An error occurred:\n")
        traceback.print_exc()
    finally:
        if platform.system() == "Windows":
            input("\nPress Enter to exit...")
