# Contributing to CoD Weapon Lab

Thanks for helping improve CoD Weapon Lab! This guide covers setting up a local development environment, running the test suite, building the standalone desktop executable, and keeping changes safe and clean before opening a pull request.

---

## Prerequisites

- **Windows 10 / 11 (64-bit)**
- **Python 3.11 - 3.13**
- **Call of Duty: Modern Warfare 3 (PC) with Plutonium IW5** (only needed for live import, fastfile linking, and in-game LAN testing; unit tests run offline)
- **OpenAssetTools (`Linker.exe` / `Unlinker.exe`, GPL-3.0):**
  - Needed locally only if you test fastfile unlinking/linking (`mods/<slug>/mod.ff` or Core Patch). See [`tools/oat/README.md`](tools/oat/README.md) for the exact upstream commit and patch included in `tools/oat/patches/`.

---

## Running from Source

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-runtime.txt

# Launch the native desktop window (127.0.0.1:8770)
python run.py

# Or open in your default web browser
python run.py --browser
```

When running from a source checkout, workspace data defaults to `./workspace` (packaged builds use `%LOCALAPPDATA%\CodLab\workspace`).

---

## Running Checks & Tests

Before opening a pull request, verify syntax and run the offline unit test suite:

```powershell
# 1. Bytecode syntax check across the launcher and app package
python -m compileall -q run.py codlab

# 2. Run the offline unit tests (ballistics, standalone botcal, API lifecycle,
#    import security, Plutonium AK-74u/Intervention support, install detection)
python -m unittest discover -s codlab/tests -v
```

---

## Building the Standalone Executable (`CodLab.exe`)

Packaged builds freeze the app with PyInstaller using `codlab.spec` (matching `.github/workflows/release.yml`):

```powershell
pip install pyinstaller
pyinstaller --clean --noconfirm codlab.spec
```

The one-folder output lands in `dist/CodLab/CodLab.exe`. To compile the Windows installer (`CodLab-<ver>-Setup.exe`), install Inno Setup 6 and run:

```powershell
ISCC.exe /DAppVersion=v1.0.3 /DDistDir=dist\CodLab /Orelease-out installer\codlab.iss
```

---

## Style & Safety Rules

- **Pure offline mod builder:** Never add memory writing, DLL injection, process hooking, or code that reads Plutonium account tokens or process command lines.
- **No retail game assets:** Never commit Activision fastfiles (`.ff`), extracted weapon dumps, or `workspace/` files.
- **Keep both install routes reversible:** Any change to Mod Folder (`mods/<slug>/mod.ff`) or Core Patch (`patch_mp.ff` / `plutonium_common_mp.ff`) installs must preserve SHA-256 backups, running-game guards, and clean one-click stock restore.
- **Keep `botcal.dat` standalone:** Bot calibration generation and the Lobby Simulator must work without requiring a local Bot Warfare Reborn source checkout.
- **Preserve line endings and offline assets:** Keep existing LF line endings on Python/web files, avoid external CDN dependencies (fonts and scripts must work completely offline), and keep both *Field Unit* and *Acid* themes readable.

---

## Pull Request Checklist

- [ ] `python -m compileall -q run.py codlab` passes cleanly
- [ ] `python -m unittest discover -s codlab/tests` passes with 0 failures
- [ ] UI changes verified in both *Field Unit* and *Acid* themes (no phantom scrollbars or clipped controls)
- [ ] Install/export changes tested in LAN mode with clean rollback to stock
- [ ] No personal paths, credentials, `workspace/` files, or extracted retail game assets included
