# Vivaldi Backup & Restore

A single-file Python script that backs up and restores the parts of your
[Vivaldi](https://vivaldi.com) browser that **Vivaldi Sync doesn't carry over**:
your UI layout, panels, toolbars, themes, background images, windows/tabs/workspaces,
extensions and their settings. It works on **Windows, Linux and macOS**.

> 🇧🇷 **Português:** veja a [seção em português](#-português) mais abaixo.
> The script also comes in a Brazilian Portuguese version: `vivaldi_backup_pt-BR.py`.

## Why?

Copying Vivaldi's whole profile folder to a new computer also brings gigabytes of
cache and machine-bound data, and extensions often come back broken (missing icons,
"this extension may have been corrupted"). This script copies only what matters and
guides you through putting extensions back properly.

## What is saved

| Saved ✅ | Not saved ❌ |
|---|---|
| Settings, UI layout, panels, toolbars, keyboard shortcuts | Cache, code cache, GPU cache |
| Themes, background images, speed dial thumbnails | Browsing history |
| Bookmarks (with icons), notes, custom menus | Cookies |
| Windows, tabs, workspaces, saved sessions | Saved passwords |
| Web Store extensions and their settings/data | Autofill data |
| Unpacked ("load unpacked") extensions, including their source folder | |
| *Optional:* `Local Storage` (older extensions' settings, but also website data/logins; off by default) | |

## Tested

- Backup on Windows 11, restore into a fresh Vivaldi install in Windows Sandbox
  (settings, theme, sessions, Sync-reinstalled extensions plus their data, and an unpacked extension).
- Linux and macOS: the code paths exist, but they haven't been tested on real
  machines yet. Feedback and issues are welcome!

## Requirements

- Python 3.8+ (standard library only, no `pip install` needed)
- `tkinter` for the file picker (bundled with Python on Windows/macOS;
  on Linux install `python3-tk`). Without it, the script asks you to type the path.

## Usage

**Close Vivaldi first**, then run:

```bash
python vivaldi_backup.py
```

The script asks which OS you're on (it detects it for you) and what you want to do.

### Backup

Creates `vivaldi_backup_<computer>_<date>.zip` in the script's folder.
Expect a few hundred MB, depending on your extensions.

### Restore (guided)

Install Vivaldi on the target computer, open it once and close it. Then run the
script and pick **Restore**. A file picker asks for the backup `.zip`, and the script
walks you through four steps:

1. **Settings.** Restores UI, theme, bookmarks, tabs and so on.
2. **Extensions.** Asks whether you use Vivaldi Sync.
   - **Yes:** it opens Vivaldi, you sign in to Sync, and Sync reinstalls the extensions.
   - **No:** it opens every extension's Web Store page so you can add them.

   Close Vivaldi when you're done. The script checks which extensions are installed
   and lists any that are still missing.
3. **Extension data.** Restores each extension's settings over the fresh installs.
4. **Unpacked extensions.** Extracts their folders and tells you how to load them.

Every file the restore replaces is **moved** to a `Vivaldi_before_restore_<date>`
folder first, so you can undo everything.

A third menu option, **Restore extension data only**, repeats step 3 by itself in
case you skipped it.

## Why extensions need a reinstall

Chromium-based browsers keep the list of installed extensions in `Secure Preferences`.
That file is signed with a key tied to the computer, so on a different machine
Vivaldi silently throws the list away. You can't forge that signature, and Chromium
won't install extensions silently by design.

Each extension's *data*, though, lives in separate folders keyed by the extension ID.
The ID stays the same when you reinstall from the Web Store, so the script does
**reinstall first (Sync or Web Store), then restore the data**. Restoring on the
*same* computer brings the extensions back directly.

## Notes & tips

- **Theme looks different?** Vivaldi can switch themes with the OS light/dark mode
  (Settings → Themes → Schedule). Windows Sandbox, for example, starts in light mode.
- **Encrypted files.** Newer Vivaldi versions also keep encrypted copies of bookmarks
  and sessions (`EncryptedBookmarks2`, `Sessions_Encrypted`) that only work on the
  original machine. The script restores the plain versions and lets Vivaldi rebuild
  the encrypted ones.
- **Unpacked extensions** get a new ID when loaded from a different folder, so
  their settings may not carry over.
- **Cross-OS restores** (e.g. Windows → Linux) work, but absolute paths in settings,
  such as the downloads folder, may need adjusting.
- **Try it safely first.** On Windows, [Windows Sandbox](https://learn.microsoft.com/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-overview)
  is a great place to test a restore without touching your real install.
  It doesn't ship with Python. To install it in the Sandbox (PowerShell):

  ```powershell
  $ProgressPreference='SilentlyContinue'; $f="$env:TEMP\python-installer.exe"; Invoke-WebRequest "https://www.python.org/ftp/python/3.13.1/python-3.13.1-amd64.exe" -OutFile $f; Start-Process $f -ArgumentList '/quiet InstallAllUsers=1 PrependPath=1 Include_tcltk=1' -Wait
  ```

  Then open a **new** PowerShell window.
- Backups made with the English and Portuguese versions are interchangeable.
- **Keep your backups private.** They contain your bookmarks, open tabs and extension
  data. Some extensions keep account tokens in that data.

## Default data folder locations

| OS | Path |
|---|---|
| Windows | `%LOCALAPPDATA%\Vivaldi\User Data` |
| macOS | `~/Library/Application Support/Vivaldi` |
| Linux | `~/.config/vivaldi` (also checks `vivaldi-snapshot`, Flatpak and Snap) |

You can always type a custom path, for example for a standalone install.

## Disclaimer

This is an unofficial tool, not affiliated with Vivaldi Technologies. It only touches
files inside Vivaldi's data folder, and it moves what it replaces into a safety folder
instead of deleting it. Still, use it at your own risk and keep a copy of your backup.

## License

[MIT](LICENSE)

---

## 🇧🇷 Português

Script em Python (um arquivo só) que faz backup e restaura o que o **Vivaldi Sync
não sincroniza**: interface, layout, painéis, barras, temas, plano de fundo,
janelas/abas/workspaces, extensões e as configurações delas.
Funciona no **Windows, Linux e macOS**. Use o arquivo **`vivaldi_backup_pt-BR.py`**.

**Não salva:** cache, histórico, cookies, senhas nem autofill.

### Como usar

Feche o Vivaldi e rode:

```bash
python vivaldi_backup_pt-BR.py
```

- **Backup:** gera `vivaldi_backup_<pc>_<data>.zip` na pasta do script.
- **Restaurar:** instale o Vivaldi, abra uma vez e feche. Rode o script, escolha
  o `.zip` e siga o passo a passo:
  1. **Configurações:** restaura interface, tema, favoritos, abas etc.
  2. **Extensões:** pergunta se você usa o Vivaldi Sync.
     - **Sim:** abre o Vivaldi, você entra no Sync e ele reinstala as extensões.
     - **Não:** abre a página de cada extensão na loja para você adicionar.

     Quando terminar, feche o Vivaldi. O script confere quais extensões estão
     instaladas e mostra as que faltam.
  3. **Dados das extensões:** restaura as configurações de cada extensão por cima.
  4. **Extensões locais:** extrai as pastas delas e explica como carregar.

Tudo que é substituído vai antes para a pasta `Vivaldi_antes_da_restauracao_<data>`,
então dá para desfazer.

**Por que reinstalar as extensões?** A lista de extensões instaladas fica no
`Secure Preferences`, que é assinado com uma chave ligada ao PC. Em outro computador
o Vivaldi descarta essa lista. Os dados de cada extensão, porém, ficam em pastas
separadas pelo ID da extensão, e o ID continua o mesmo quando você reinstala pela
loja. Por isso o script reinstala primeiro e restaura os dados depois.

**Tema diferente?** O Vivaldi pode trocar o tema conforme o modo claro/escuro do
sistema (Configurações → Temas → Agendamento).

Precisa de Python 3.8 ou mais novo, só com a biblioteca padrão. No Linux, instale
o `python3-tk` para ter a janela de escolher o arquivo.
