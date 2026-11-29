#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Backup / restauração do estado do Vivaldi (Windows, Linux e macOS).

Salva o que importa: interface, layout, painéis, barras, temas, plano de fundo,
favoritos, notas, menus, sessões/janelas/workspaces, extensões e os dados/configs
delas. NÃO salva cache, histórico, cookies, senhas nem autofill.

Uso:  python vivaldi_backup.py
O backup vai para um .zip na mesma pasta deste script.
Feche o Vivaldi antes de usar.
"""

import datetime
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import zipfile
from pathlib import Path

FORMAT_VERSION = 1
SCRIPT_DIR = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# O que entra no backup (relativo à pasta do perfil, ex.: "User Data/Default")
# ---------------------------------------------------------------------------
PROFILE_FILES = [
    "Preferences",          # configs do Vivaldi: interface, temas, barras, painéis, atalhos...
    "Secure Preferences",   # registro das extensões instaladas
    "Bookmarks", "Bookmarks.bak",
    "Favicons",             # ícones dos favoritos / speed dial
    "Notes", "Notes.bak",
    "contextmenu.json", "contextmenu.bak",
    "mainmenu.json", "mainmenu.bak",
    "file_mapping.json",    # imagens de fundo / tema
    "Calendar", "Contacts",
    "Vivaldi Profile.ico",
]

PROFILE_DIRS = [
    "Sessions",                    # janelas, abas, workspaces, sessões salvas
    "VivaldiThumbnails",           # miniaturas do speed dial
    "VivaldiDirectMatchIcons",
    "SyncedFiles",                 # imagens do tema / plano de fundo
    "Local App Settings",          # dados da própria interface do Vivaldi
    "Sync App Settings",
    "Extensions",                  # código das extensões da loja
    "Local Extension Settings",    # configs das extensões (chrome.storage.local)
    "Sync Extension Settings",
    "Managed Extension Settings",
    "Extension State",
    "Extension Rules",
    "Extension Scripts",
    "DNR Extension Rules",
    "Storage/ext",                 # armazenamento das extensões
]

# Arquivos criptografados com chave da máquina: não funcionam em outro PC.
# Na restauração eles são movidos para o backup de segurança para o Vivaldi
# recriar a partir das versões sem criptografia.
MACHINE_BOUND = {
    "Bookmarks": ["EncryptedBookmarks2", "EncryptedBookmarks2.bak", "EncryptedAccountBookmarks2"],
    "Sessions": ["Sessions_Encrypted"],
}

EXT_LOCATION_UNPACKED = 4
EXT_LOCATION_COMPONENT = 5


# ---------------------------------------------------------------------------
# Utilidades de interação
# ---------------------------------------------------------------------------
def ask_choice(question, options, default=None):
    """options: lista de (chave, texto). Retorna a chave escolhida."""
    print()
    print(question)
    for i, (_, label) in enumerate(options, 1):
        mark = "  (padrão)" if default is not None and options[i - 1][0] == default else ""
        print(f"  {i}) {label}{mark}")
    while True:
        ans = input("> ").strip()
        if not ans and default is not None:
            return default
        if ans.isdigit() and 1 <= int(ans) <= len(options):
            return options[int(ans) - 1][0]
        print("Opção inválida, tente de novo.")


def ask_yes_no(question, default=False):
    suffix = " [S/n] " if default else " [s/N] "
    while True:
        ans = input(question + suffix).strip().lower()
        if not ans:
            return default
        if ans in ("s", "sim", "y", "yes"):
            return True
        if ans in ("n", "nao", "não", "no"):
            return False


def detect_os():
    s = platform.system()
    return {"Windows": "windows", "Linux": "linux", "Darwin": "mac"}.get(s)


def timestamp():
    return datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


# ---------------------------------------------------------------------------
# Localização do Vivaldi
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
    options.append(("__custom__", "Outro caminho (digitar)"))
    if len(options) == 2 and existing:
        print(f"\nPasta do Vivaldi encontrada: {existing[0]}")
        if ask_yes_no("Usar essa pasta?", default=True):
            return existing[0]
        choice = "__custom__"
    else:
        choice = ask_choice("Qual pasta de dados do Vivaldi usar?", options, default=options[0][0])
    if choice == "__custom__":
        choice = input("Caminho da pasta 'User Data' do Vivaldi: ").strip().strip('"')
    path = Path(choice).expanduser()
    if must_exist and not path.is_dir():
        sys.exit(f"Pasta não encontrada: {path}")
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
        print("(Não consegui verificar se o Vivaldi está aberto. Confira manualmente.)")
        return False


def ensure_closed(os_choice):
    while vivaldi_running(os_choice):
        print("\n⚠  O Vivaldi está aberto. Feche TODAS as janelas dele (e confira a bandeja do sistema).")
        input("Pressione Enter quando tiver fechado...")


# ---------------------------------------------------------------------------
# Extensões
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
    """Lista (id, nome, location, caminho_absoluto_se_local)."""
    settings = {}
    for f in ("Preferences", "Secure Preferences"):
        settings.update(load_json(profile_dir / f).get("extensions", {}).get("settings", {}))
    result = []
    for ext_id, info in settings.items():
        manifest = info.get("manifest") or {}
        loc = info.get("location")
        path = info.get("path", "")
        if loc == EXT_LOCATION_UNPACKED and path and not manifest:
            # extensões locais não guardam o manifest nas preferências: lê do disco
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
        if not dirs and not files:  # preserva pastas vazias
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
        sys.exit("Nenhum perfil encontrado nessa pasta.")
    print(f"\nPerfis encontrados: {', '.join(profiles)}")
    if len(profiles) > 1:
        sel = ask_choice("Quais perfis salvar?",
                         [("all", "Todos")] + [(p, p) for p in profiles], default="all")
        if sel != "all":
            profiles = [sel]

    print("\nO 'Local Storage' guarda configs de algumas extensões antigas, mas também")
    print("dados de sites (que podem incluir sessões/logins). Por padrão fica de fora.")
    include_ls = ask_yes_no("Incluir 'Local Storage'?", default=False)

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

    print(f"\nCriando {out.name} ...")
    try:
        _write_backup_zip(out, user_data, profiles, include_ls, meta, stats, ext_report)
    except BaseException:
        # nunca deixar um zip incompleto parecendo um backup válido
        try:
            out.unlink()
        except OSError:
            pass
        print(f"\n✖ Backup FALHOU — o arquivo incompleto {out.name} foi apagado.")
        raise

    size_mb = out.stat().st_size / 1024 / 1024
    print(f"\n✔ Backup criado: {out}")
    print(f"  {stats['files']} arquivos, {stats['bytes'] / 1024 / 1024:.1f} MB originais, zip com {size_mb:.1f} MB")
    if stats["errors"]:
        print(f"\n⚠ {len(stats['errors'])} item(ns) não puderam ser lidos:")
        for e in stats["errors"][:20]:
            print("   -", e)


def _write_backup_zip(out, user_data, profiles, include_ls, meta, stats, ext_report):
    # strict_timestamps=False: arquivos com data anterior a 1980 (comum em extensões)
    # são gravados com data 1980 em vez de dar erro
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
            ext_report.append(f"===== Perfil: {prof} =====")
            unpacked = []
            for ext_id, name, loc, upath in exts:
                if upath:
                    ext_report.append(f"[LOCAL] {name}  ({ext_id})  -> {upath}")
                    src = Path(upath)
                    if src.is_dir():
                        print(f"  + extensão local: {name}")
                        add_path_to_zip(zf, src, f"unpacked_extensions/{prof}/{ext_id}", stats)
                        unpacked.append({"id": ext_id, "name": name, "original_path": upath})
                    else:
                        stats["errors"].append(f"Extensão local não encontrada: {upath}")
                else:
                    ext_report.append(f"{name}  ->  https://chromewebstore.google.com/detail/{ext_id}")
            ext_report.append("")
            meta["unpacked_extensions"][prof] = unpacked

        # nomes/ícones dos perfis (sem nada de criptografia do Local State)
        info_cache = load_json(user_data / "Local State").get("profile", {}).get("info_cache", {})
        zf.writestr("local_state_profiles.json",
                    json.dumps({p: info_cache[p] for p in profiles if p in info_cache},
                               indent=2, ensure_ascii=False))
        zf.writestr("extensoes.txt", "\n".join(ext_report))
        zf.writestr("metadata.json", json.dumps(meta, indent=2, ensure_ascii=False))


# ---------------------------------------------------------------------------
# RESTAURAÇÃO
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
            title="Selecione o backup do Vivaldi",
            initialdir=str(SCRIPT_DIR),
            filetypes=[("Backup do Vivaldi", "*.zip"), ("Todos os arquivos", "*")],
        )
        root.destroy()
        return Path(path) if path else None
    except Exception:
        print("(Janela de seleção indisponível — no Linux instale o pacote python3-tk.)")
        p = input("Digite o caminho do arquivo .zip: ").strip().strip('"')
        return Path(p).expanduser() if p else None


def safe_target(base, rel):
    target = (base / rel).resolve()
    base_r = base.resolve()
    if target != base_r and base_r not in target.parents:
        raise ValueError(f"Caminho suspeito no zip: {rel}")
    return target


def unit_of(rel, units):
    for u in units:
        if rel == u or rel.startswith(u + "/"):
            return u
    return None


def extract_prefix(zf, prefix, dest, units=None):
    """Extrai os membros sob 'prefix'. Com 'units', só os que pertencem a essas unidades."""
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


# Dados/configs das extensões (ficam em pastas separadas por ID da extensão)
EXT_DATA_DIRS = ("Local Extension Settings", "Sync Extension Settings", "Storage/ext")

# Só funcionam no MESMO PC: o registro das extensões em 'Secure Preferences' é assinado
# com uma chave da máquina, e em outro PC o Vivaldi descarta. Lá as extensões são
# reinstaladas pela loja e depois os dados delas são restaurados (passo 2).
SAME_MACHINE_ONLY = {"Secure Preferences", "Extensions", "Extension State",
                     "Extension Rules", "Extension Scripts", "DNR Extension Rules"}


def is_ext_data_unit(u):
    return u in EXT_DATA_DIRS or u.startswith("IndexedDB/chrome-extension_")


def open_backup():
    zpath = pick_zip()
    if not zpath or not zpath.is_file():
        sys.exit("Nenhum arquivo selecionado.")
    zf = zipfile.ZipFile(zpath)
    try:
        meta = json.loads(zf.read("metadata.json"))
    except KeyError:
        zf.close()
        sys.exit("Esse zip não parece ser um backup feito por este script (falta metadata.json).")
    print(f"\nBackup de {meta.get('created')}  |  origem: {meta.get('source_os')} / "
          f"{meta.get('source_host')}  |  Vivaldi {meta.get('vivaldi_version') or '?'}")
    print(f"Perfis no backup: {', '.join(meta['profiles'])}")
    return zpath, zf, meta


def select_profiles(meta, verb):
    profiles = list(meta["profiles"])
    if len(profiles) > 1:
        sel = ask_choice(f"Quais perfis {verb}?",
                         [("all", "Todos")] + [(p, p) for p in profiles], default="all")
        if sel != "all":
            profiles = [sel]
    return profiles


def confirm_safety(user_data):
    safety = user_data.parent / f"Vivaldi_antes_da_restauracao_{timestamp()}"
    print(f"\nOs arquivos atuais que serão substituídos vão ser MOVIDOS para:\n  {safety}")
    print("(Se algo der errado, feche o Vivaldi e copie-os de volta.)")
    if not ask_yes_no("Continuar?", default=True):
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
        print(f"  {n} arquivos restaurados")


def store_links(zf, profiles):
    """Lê extensoes.txt e devolve [(nome, url)] das extensões da loja dos perfis escolhidos."""
    import re
    names = set(zf.namelist())
    # aceita backups da versão em português (extensoes.txt) e em inglês (extensions.txt)
    fname = next((n for n in ("extensoes.txt", "extensions.txt") if n in names), None)
    if not fname:
        return []
    text = zf.read(fname).decode("utf-8")
    current, seen, out = None, set(), []
    for line in text.splitlines():
        m = re.match(r"===== (?:Perfil|Profile): (.+) =====", line)
        if m:
            current = m.group(1)
            continue
        m = re.match(r"(.*?)\s+->\s+(https://chromewebstore\.google\.com/detail/[a-p]{32})\s*$", line)
        if m and current in profiles and m.group(2) not in seen:
            seen.add(m.group(2))
            out.append((m.group(1), m.group(2)))
    return out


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


def banner(title):
    print("\n" + "=" * 72)
    print(f"  {title}")
    print("=" * 72)


def pause(msg="Pressione Enter para continuar..."):
    input(f"\n{msg}")


def store_id(url):
    return url.rstrip("/").rsplit("/", 1)[-1]


def installed_ext_ids(user_data, profiles):
    ids = set()
    for p in profiles:
        if (user_data / p).is_dir():
            ids.update(e[0] for e in read_extensions(user_data / p))
    return ids


def merge_local_state(zf, user_data, profiles, safety):
    """Nomes/ícones dos perfis no Local State (mescla, sem tocar em criptografia)."""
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
    dest_root = zpath.parent / f"extensoes_locais_{timestamp()}"
    for prof, e in items:
        safe_name = "".join(c if c.isalnum() or c in " -_." else "_" for c in e["name"]).strip() or e["id"]
        d = dest_root / prof / safe_name
        extract_prefix(zf, f"unpacked_extensions/{prof}/{e['id']}/", d)
        out.append((e["name"], d))
    return out


def print_unpacked_instructions(unpacked):
    if not unpacked:
        print("Nenhuma extensão local no backup — nada a fazer aqui.")
        return
    print("Estas extensões NÃO vêm da loja nem do Sync. O script copiou as pastas delas para:\n")
    for name, d in unpacked:
        print(f"  • {name}\n      {d}")
    print("""
Dica: antes de instalar, mova cada pasta para um lugar definitivo — se a pasta
for apagada depois, a extensão para de funcionar.

Para instalar cada uma:
  1. No Vivaldi, abra o endereço  vivaldi://extensions
  2. Ligue o 'Modo do desenvolvedor' (chave no canto superior direito)
  3. Clique em 'Carregar sem compactação' e escolha a pasta da extensão

Obs.: as configurações de extensões locais podem não voltar, porque o ID delas
depende da pasta onde estão. Se precisar, configure-as de novo.""")


def wait_for_extensions(os_choice, user_data, profiles, links, uses_sync):
    """Espera o usuário instalar as extensões e confere o que já está instalado."""
    expected = {store_id(u): (n, u) for n, u in links}
    while True:
        pause("Quando terminar, FECHE o Vivaldi e pressione Enter aqui...")
        ensure_closed(os_choice)
        installed = installed_ext_ids(user_data, profiles)
        missing = [v for k, v in expected.items() if k not in installed]
        print(f"\n{len(expected) - len(missing)} de {len(expected)} extensões do backup estão instaladas.")
        if not missing:
            print("✔ Todas instaladas!")
            return True
        print("Ainda faltam:")
        for n, _ in missing:
            print(f"  - {n}")
        choice = ask_choice("O que fazer?", [
            ("wait", "Abrir o Vivaldi de novo e esperar mais (o Sync pode ainda estar baixando)"),
            ("open", "Abrir as páginas da loja só das que faltam"),
            ("go", "Seguir assim mesmo (restaurar os dados das que estão instaladas)"),
            ("skip", "Pular a restauração dos dados das extensões"),
        ], default="wait" if uses_sync else "open")
        if choice == "go":
            return True
        if choice == "skip":
            return False
        open_in_vivaldi(os_choice, user_data, [u for _, u in missing] if choice == "open" else [])


def open_in_vivaldi(os_choice, user_data, urls):
    exe = find_vivaldi_exe(os_choice, user_data)
    if exe:
        kwargs = {"start_new_session": True} if os_choice != "windows" else \
            {"creationflags": getattr(subprocess, "DETACHED_PROCESS", 0)}
        subprocess.Popen([exe] + urls, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        print("\n→ Abri o Vivaldi.")
    elif urls:
        print("\n(Não achei o executável do Vivaldi; abrindo no navegador padrão.)")
        import webbrowser
        for u in urls:
            webbrowser.open(u)
    else:
        print("\n→ Não achei o executável do Vivaldi. Abra o Vivaldi manualmente.")


RESTORE_OVERVIEW = """\
Como funciona (deixe esta janela aberta até o fim, o script vai guiando):

  ETAPA 1  Restaura as configurações: interface, layout, tema, plano de fundo,
           favoritos, notas, janelas/abas/workspaces.
  ETAPA 2  Você abre o Vivaldi e as extensões são reinstaladas — pelo Sync
           (automático) ou pela loja (o script abre as páginas).
           Por quê? O registro das extensões é preso ao PC original e o
           Vivaldi o descarta em outro computador.
  ETAPA 3  Com o Vivaldi fechado, o script restaura as CONFIGURAÇÕES/dados
           das extensões por cima das recém-instaladas.
  ETAPA 4  Mostra como instalar as extensões locais (que não são da loja).

Antes de começar: instale o Vivaldi, abra uma vez e feche.
Tudo que for substituído é guardado antes, então dá para desfazer."""


def do_restore(os_choice):
    banner("RESTAURAR BACKUP")
    print(RESTORE_OVERVIEW)
    pause()

    zpath, zf, meta = open_backup()
    with zf:
        if meta.get("source_os") != os_choice:
            print("⚠ Backup de outro sistema operacional: configurações devem funcionar,")
            print("  mas caminhos (pasta de downloads etc.) podem precisar de ajuste.")

        user_data = choose_user_data(os_choice, must_exist=False)
        if not user_data.is_dir():
            print(f"\nA pasta {user_data} não existe.")
            print("O ideal é abrir o Vivaldi uma vez (para ele criar o perfil) e fechar.")
            if not ask_yes_no("Criar a pasta e continuar mesmo assim?", default=False):
                return
            user_data.mkdir(parents=True)

        same_machine = meta.get("source_host") == socket.gethostname()
        profiles = select_profiles(meta, "restaurar")
        safety = confirm_safety(user_data)
        if not safety:
            return
        ensure_closed(os_choice)

        banner("ETAPA 1/4 — Restaurando configurações")
        restore_units(zf, meta, user_data, profiles,
                      lambda u: same_machine or u not in SAME_MACHINE_ONLY, safety)
        merge_local_state(zf, user_data, profiles, safety)
        unpacked = extract_unpacked(zf, zpath, meta, profiles)
        links = store_links(zf, profiles)
        print("\n✔ Configurações restauradas.")

        if same_machine:
            print("\nBackup do MESMO PC: as extensões foram restauradas junto.")
            print("Se alguma aparecer como 'corrompida', clique em 'Reparar'.")
        elif links:
            banner(f"ETAPA 2/4 — Reinstalar as {len(links)} extensões da loja")
            uses_sync = ask_yes_no("Você usa o Vivaldi Sync (conta Vivaldi) com extensões?", default=True)
            if uses_sync:
                print("""
Faça agora no Vivaldi:
  1. Entre na sua conta Vivaldi (Configurações > Sync) se ainda não estiver.
  2. Espere o Sync reinstalar as extensões — acompanhe em  vivaldi://extensions
  3. Aproveite e confira se interface, tema, favoritos e abas voltaram.""")
                open_in_vivaldi(os_choice, user_data, [])
            else:
                print(f"""
Vou abrir as páginas das {len(links)} extensões na loja. Em cada aba, clique em
'Usar no Chrome' e depois em 'Adicionar extensão'.
Aproveite e confira se interface, tema, favoritos e abas voltaram.""")
                open_in_vivaldi(os_choice, user_data, [u for _, u in links])

            if wait_for_extensions(os_choice, user_data, profiles, links, uses_sync):
                banner("ETAPA 3/4 — Restaurando configurações/dados das extensões")
                restore_units(zf, meta, user_data, profiles, is_ext_data_unit,
                              safety / "etapa3_dados_das_extensoes")
                print("\n✔ Dados das extensões restaurados.")
            else:
                print("\nDados das extensões NÃO restaurados. Para fazer depois: rode o script e")
                print("escolha 'Restaurar só os dados das extensões'.")

    banner("ETAPA 4/4 — Extensões locais")
    print_unpacked_instructions(unpacked)

    banner("PRONTO!")
    print(f"""Abra o Vivaldi e confira.

• Se o tema não for o esperado: o Vivaldi pode trocar o tema conforme o modo
  claro/escuro do sistema (Configurações > Temas > Agendamento).
• Os arquivos que estavam antes da restauração foram guardados em:
    {safety}
  Se algo deu errado, feche o Vivaldi e copie-os de volta. Se deu tudo certo,
  pode apagar essa pasta.""")


def do_restore_ext_data(os_choice):
    banner("RESTAURAR SÓ OS DADOS DAS EXTENSÕES")
    print("Restaura as configurações/dados das extensões por cima das que já estão")
    print("instaladas. Use quando as extensões já foram reinstaladas (Sync ou loja).")
    zpath, zf, meta = open_backup()
    with zf:
        user_data = choose_user_data(os_choice, must_exist=True)
        profiles = select_profiles(meta, "restaurar")
        safety = confirm_safety(user_data)
        if not safety:
            return
        ensure_closed(os_choice)
        links = store_links(zf, profiles)
        if links:
            installed = installed_ext_ids(user_data, profiles)
            missing = [n for n, u in links if store_id(u) not in installed]
            if missing:
                print(f"\n⚠ {len(missing)} extensão(ões) do backup não estão instaladas (os dados delas")
                print("  ficam guardados, mas só serão usados se você instalá-las):")
                for n in missing:
                    print(f"  - {n}")
        restore_units(zf, meta, user_data, profiles, is_ext_data_unit, safety)
    print("\n✔ Dados das extensões restaurados. Abra o Vivaldi.")


# ---------------------------------------------------------------------------
INTRO = """\
Este script salva e restaura o "estado" do Vivaldi que o Sync NÃO leva:
interface/layout, painéis, barras, temas, plano de fundo, favoritos, notas,
janelas/abas/workspaces, menus, extensões e as configurações delas.
NÃO salva: cache, histórico, cookies, senhas nem autofill.

  • BACKUP     gera um .zip na mesma pasta deste script.
  • RESTAURAR  escolhe um .zip e guia você passo a passo.

Feche o Vivaldi antes de começar."""


def main():
    banner("Backup / Restauração do Vivaldi")
    print(INTRO)
    detected = detect_os()
    os_choice = ask_choice("Qual sistema é este?",
                           [("windows", "Windows"), ("linux", "Linux"), ("mac", "macOS")],
                           default=detected)
    if detected and os_choice != detected:
        print(f"⚠ Detectei '{detected}', mas você escolheu '{os_choice}'. Os caminhos podem não existir.")
    action = ask_choice("O que deseja fazer?",
                        [("backup", "Fazer backup"),
                         ("restore", "Restaurar um backup (guiado, passo a passo)"),
                         ("extdata", "Restaurar só os dados das extensões (se pulou essa etapa antes)")])
    if action == "backup":
        banner("FAZER BACKUP")
        do_backup(os_choice)
    elif action == "restore":
        do_restore(os_choice)
    else:
        do_restore_ext_data(os_choice)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelado.")
    except SystemExit as e:
        if e.code not in (None, 0):
            print(f"\n{e.code}")
    except Exception:
        import traceback
        print("\n✖ Ocorreu um erro:\n")
        traceback.print_exc()
    finally:
        if platform.system() == "Windows":
            input("\nPressione Enter para sair...")
