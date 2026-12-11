# CoD Weapon Lab

**Visual weapon tuning and true-engine ballistics workbench for Call of Duty: Modern Warfare 3 (Plutonium IW5).**

Inspect, compare, and rebalance every MW3 multiplayer gun using real engine recoil, spread, damage drop-off, and TTK charts. Build clean, reversible weapon mods with one click, test them in LAN right away, and keep **Bot Warfare Reborn** bots automatically calibrated to your custom gun stats.

> **v1.0 Game Support:** CoD Weapon Lab v1.0 supports **Call of Duty: Modern Warfare 3 (Plutonium IW5)** exclusively.

---

## Online & Anti-Cheat Safety (Read First)

> **Zero Game Memory Writes: Pure Offline Mod Builder**
>
> - **No injectors, no DLLs, no memory tampering:** CoD Weapon Lab never injects into MW3, never writes to game memory, and never reads Plutonium account tokens.
> - **Standard fastfile output only:** It builds ordinary IW5 mod files (`mods/<mod>/mod.ff` or backed-up `patch_mp.ff`) using OpenAssetTools (`Linker.exe` / `Unlinker.exe`).
> - **LAN / Private Match testing:** Use the built-in **Launch MW3 (LAN)** shortcut to test your weapon mods offline without touching online servers.
> - **Safe & reversible:** Original game files are automatically backed up with SHA-256 verification before any install, and restored cleanly on uninstall.

---

## Headline Features

- **True-Engine Ballistics & Charts:** Visualize damage drop-off over distance, shots-to-kill, time-to-kill (TTK), fire rate, hip/ADS spread, recoil kick, reload timing, and attachment modifiers side by side.
- **Full MW3 & Plutonium Weapon Support (Incl. AK-74u & Intervention):** Edit every MW3 multiplayer gun plus Plutonium's **AK-74u** and **Intervention** (all 772 weapon fields, attachments, and real **3D wireframe weapon preview models** extracted directly from your game files).
- **Visual Weapon Editor, Lobby Simulator & Mod Versioning:** Tune individual weapons or full overhauls with named snapshots, instant diffs against stock MW3 stats, a built-in **Lobby Simulator** for previewing bot weapon distribution, and switchable *Field Unit* and *Acid* UI themes.
- **Two Reversible Install Routes + Server Export:**
  - **Mod Folder (`mods/<slug>/mod.ff`):** Clean isolated mod folder loaded via Plutonium's mod loader, leaving base game files completely untouched (including custom AK-74u and Intervention edits).
  - **Core Patch (`patch_mp.ff` & `plutonium_common_mp.ff`):** Optional hash-verified patch install with cross-workspace install protection receipts and one-click restore to stock.
- **Automatic Bot Warfare Reborn Sync (`botcal.dat`):** Every time you build or install a weapon mod via Mod Folder or Server Export, CoD Weapon Lab writes a per-mod `botcal.dat` (`BOTCAL-DATA 1`) calibration file right beside your mod. **Bot Warfare Reborn** automatically reads it so bots adapt their burst length, preferred engagement range, and weapon handling to your custom guns, while vanilla MW3 stays on stock calibration.
- **Standalone Windows App:** Runs in its own lightweight desktop window (`CodLab.exe`) with bundled offline fonts, automatic Steam and multi-language zone detection, or in your browser (`python run.py --browser`) with zero terminal setup required.

---

## 3-Step Install (Windows)

1. **Close MW3 / Plutonium completely** before installing a weapon mod.
2. **Download & run `CodLab-<ver>-Setup.exe`** from GitHub Releases (or extract `CodLab-<ver>-Portable.zip` and run `CodLab.exe`).
   - *Windows SmartScreen note:* Because this is an unsigned open-source indie release, Windows Defender SmartScreen may show *"Windows protected your PC"* on first launch. Verify the download against `SHA256SUMS.txt`, then click **More info -> Run anyway**.
3. **Point CoD Weapon Lab at your MW3 / Plutonium install**, edit any weapon, click **Build & Install**, and press **Launch MW3 (LAN)** to test your changes in game.

### Running from Source (Developers)

```powershell
# Python 3.11 - 3.13 recommended
pip install -r requirements-runtime.txt
python run.py              # opens native desktop window (127.0.0.1:8770)
python run.py --browser    # or open in your default browser
```

Workspace data is stored in `%LOCALAPPDATA%\CodLab\workspace` for packaged builds (and `./workspace` when running from source). Crash logs for packaged builds are written to `%LOCALAPPDATA%\CodLab\logs\codlab.log`.

---

## Companion Projects: Bot Warfare Reborn & BWR Map Studio

- **[Bot Warfare Reborn](https://github.com/FoxAndBirch/bot-warfare-reborn):** Native C++ MW3 bot AI that pairs directly with CoD Weapon Lab. Turn a slow LMG into a rapid-fire CQB beast or tune snipers for tight quickscoping: Mod Folder installs and server package exports write a per-mod `mods/<slug>/botcal.dat` file that BWR reads automatically on map load without repacking `z_svr_bots.iwd`. (Note: **Core Patch** installs run with empty `fs_game` so vanilla matches keep stock bot behavior; use the **Mod Folder** install route when you want automatic `botcal.dat` bot calibration.)
- **[BWR Map Studio](https://github.com/FoxAndBirch/bwr-map-studio):** Bake any custom or ported MW3 map under `usermaps/` into a bot-ready map for Bot Warfare Reborn in minutes.

---

## Uninstall & FAQ

### How do I restore stock MW3 weapons?
Inside CoD Weapon Lab, click **Restore Stock / Uninstall Mod** while MW3 is closed. To remove CoD Weapon Lab itself, run the Windows uninstaller from **Apps & Features** (or delete the portable folder).

### Does CoD Weapon Lab ship any Activision game files?
No. You must own a legal copy of Call of Duty: Modern Warfare 3 on PC with Plutonium IW5 installed. CoD Weapon Lab reads weapon definitions locally from your own installation into your private workspace.

### Why didn't my changes show up in game?
Make sure MW3 was fully closed before building/installing, and verify you launched in **LAN mode** with your selected mod active (if using the `mods/<slug>/mod.ff` install route).

---

## Credits & Licensing

- **OpenAssetTools (`Linker.exe` / `Unlinker.exe`):** Licensed under **GPL-3.0**. CoD Weapon Lab ships OpenAssetTools binaries for IW5 fastfile unlinking and linking (see [`tools/oat/LICENSE`](tools/oat/LICENSE) and [`tools/oat/README.md`](tools/oat/README.md) for full GPL-3.0 license text, patch details, and upstream source link).
- **Plutonium Team:** Plutonium IW5 platform (`https://plutonium.pw/`).
- **Companion Projects:** [Bot Warfare Reborn](https://github.com/FoxAndBirch/bot-warfare-reborn) and [BWR Map Studio](https://github.com/FoxAndBirch/bwr-map-studio).

Original CoD Weapon Lab source code is licensed under the **MIT License** (see [`LICENSE`](LICENSE)).

*Built with AI-assisted development and testing using Google Gemini.*
