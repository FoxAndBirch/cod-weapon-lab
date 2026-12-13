# CoD Weapon Lab

**Visual weapon tuning and true-engine ballistics workbench for Call of Duty: Modern Warfare 3 (Plutonium IW5).**

Inspect, compare, and rebalance every MW3 multiplayer gun using real engine recoil, spread, damage drop-off, and TTK charts. Build clean, reversible weapon mods with one click, test them in LAN right away, and keep **Bot Warfare Reborn** bots automatically calibrated to your custom gun stats.

---

## Two Themes for Your Viewing Pleasure

Switch anytime between two built-in themes with distinct layouts and visual styles:

### Field Unit
Tactile test-bench hardware with rotary dials, LED readouts, and an interactive phosphor wireframe scope.

![CoD Weapon Lab Field Unit theme showing FAD rotary controls and 3D wireframe scope](assets/theme-field-unit.jpg)

### Acid
High-contrast brutalist HUD with interactive attachment callouts, live TTK & damage curves, and an animated hip-spread target.

![CoD Weapon Lab Acid theme showing G36C attachment HUD, TTK and damage charts, and hip spread readout](assets/theme-acid.jpg)

---

## Headline Features

- **True-Engine Ballistics & Charts:** Compare damage drop-off over distance, shots-to-kill, time-to-kill (TTK), fire rate, hip/ADS spread, recoil kick, reload timing, and attachment modifiers side by side.
- **Every MW3 & Plutonium Weapon:** Edit all MW3 multiplayer guns plus Plutonium's **AK-74u** and **Intervention**, complete with attachments and interactive **3D wireframe weapon previews** loaded directly from your game files.
- **Visual Editor, Lobby Simulator & Snapshots:** Tune single guns or full balance overhauls with named snapshots, instant diffs against stock MW3 stats, a built-in **Lobby Simulator** to preview bot weapon variety, and switchable *Field Unit* and *Acid* UI themes.
- **Clean, Reversible Installs & Server Export:** Install as an isolated **Mod Folder** (`mods/<slug>/mod.ff`, leaving base game files untouched), apply a reversible **Core Patch** (with automatic backup and one-click restore to stock), or export a dedicated server package.
- **Automatic Bot Warfare Reborn Sync:** Mod Folder installs and server exports automatically write a calibration file (`botcal.dat`) beside your mod so **Bot Warfare Reborn** bots adjust their burst length, preferred range, and handling to match your custom guns.
- **Standalone Windows App:** Runs in its own lightweight desktop window (`CodLab.exe`) with no terminal setup required, or in your browser when running from source.

---

## 3-Step Install (Windows)

1. **Close MW3 / Plutonium completely** before installing a weapon mod.
2. **Download & run `CodLab-<ver>-Setup.exe`** from [GitHub Releases](https://github.com/FoxAndBirch/cod-weapon-lab/releases/latest) (or extract `CodLab-<ver>-Portable.zip` and run `CodLab.exe`).
   - *Windows SmartScreen note:* Because this is an unsigned open-source indie release, Windows Defender SmartScreen may show *"Windows protected your PC"* on first launch. Click **More info -> Run anyway** (optional: you can verify the download against `SHA256SUMS.txt` on the Releases page).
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

- **[Bot Warfare Reborn](https://github.com/FoxAndBirch/bot-warfare-reborn):** Native C++ MW3 bot AI that pairs directly with CoD Weapon Lab. Use the **Mod Folder** install route or server export and BWR bots automatically adapt to your custom weapon balance on map load.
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
