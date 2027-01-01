# Changelog: CoD Weapon Lab

All notable player-facing changes to **CoD Weapon Lab** for Call of Duty: Modern Warfare 3 (Plutonium IW5).

---

## v1.2.0: Shooting Range Stances, Movable Spray Wall & Exact ADS Alignment

### Shooting Range Upgrades
- **Stand, Crouch & Prone Stances:** Switch stances live in the 3D Shooting Range using toolbar buttons or hotkeys (`C` crouch, `Z` or tap `Ctrl` prone, `Space` stand). Eye height (`60 / 40 / 11 u`), hipfire spread bounds and decay, hipfire viewmodel offsets, and LMG/Sniper crouch and prone recoil scaling match stock MW3 behavior, and weapons flagged `blocksProne` automatically block going prone.
- **Engine-Accurate Idle Breathing Sway:** Added IW5 idle breathing sway in hipfire and ADS (with stance scaling and ADS sway ramp-in) feeding directly into both the 3D viewmodel and ADS shot trajectories, plus engine-accurate ADS spread blending.
- **Movable 5m-40m Spray Wall:** Slide the recoil spray wall along its floor rail from 5m to 40m using the toolbar slider or `[` / `]` keys (hold `Shift` for 5m steps). Bullet holes track with the wall, and the wall depth-sorts cleanly in front of or behind range targets.
- **Range Controls & HUD Polish:** Canvas click and pointer lock now blur focused sliders so hotkeys (`X`, `C`, `Z`, `R`, `Space`, `[`, `]`) never get swallowed, Reset moved to `Backspace` to free `C` for crouch, and the HUD now shows active stance, live hip spread degrees, and spray wall distance.

### 3D Sight Alignment & UI Polish
- **Exact In-Game ADS & Hipfire Pose Extraction:** Extracts IW5 `adsUpAnim` and `idleAnim` poses from `common_mp.ff` (`FORMAT 10`) and composes full `tag_torso * tag_weapon` fire animations, matching in-game ADS/hipfire sight alignment and fixing cross-weapon fire-animation swap offsets with a smooth 50 ms return to rest.
- **Cleaner Viewer & Theme Tooltips:** Removed the redundant Test Fire button from the Field Unit and Acid 3D model headers (live firing is now unified in the Range tab), improved theme-aware chart tooltip contrast and padding, and improved `config_mp.cfg` detection for unquoted `seta` settings and profile folders.

---

## v1.1.0: Interactive 3D Shooting Range, True-Engine Recoil Preview & Plutonium Patch Guard

### Interactive 3D Shooting Range
- **New Range Tab:** Fire any edited MW3 weapon live inside an interactive 3D shooting range right inside Weapon Lab—switch between **Hip** and **ADS** aim, choose target distances, test full-auto / burst / semi-auto fire, and compare modified recoil, spread, damage drop-off, and TTK directly against stock without launching the game.
- **Engine-Accurate Visual Recoil & Gun-Kick Preview:** Added a 5 ms spring-damper simulation (`recoil.py`) modeling both **gun-kick** and **view-kick** alongside real-time recoil charts and live 3D weapon animation in the viewer and shooting range.
- **ADS Fire-Animation Picker & Field Search:** Preview and swap IW5 ADS fire animations directly from extracted zone data (`zonepeek.py`), with faster field search and weapon art extraction across the workbench and Acid / Field Unit themes.

### Plutonium Reliability & Workspace Fixes
- **Plutonium `plutonium_common_mp.ff` Auto-Reapply Guard:** Detects when a Plutonium launcher update overwrites a patched `plutonium_common_mp.ff` (Core Patch mode) and safely re-applies your active patch on top of the updated base file with SHA-256 verification instead of silently reverting AK-74u / Intervention edits.
- **Player-Name Fallback & Freshness Fixes:** Fixed Plutonium player-name resolution and LAN launch/profile freshness edge cases so custom player names and stats load reliably.
- **Shared Installed Workspace & Launcher Cleanup:** Defaults to the shared installed workspace cleanly when run from source or `Weapon-Lab.bat` (renamed from `Weapon Lab.bat`), with cleaner startup and theme styling across Acid and Field Unit.

---

## v1.0.4: New Mod Creation Hotfix

### Bug Fixes
- **Empty-Screen "New mod" Button Fix:** Clicking **New mod** on the empty welcome screen now populates the game picker before opening the dialog (matching the top-bar button) and falls back to the active game when submitting, fixing the `"no adapter for game None"` error on first launch.
- **No Orphaned Mod Folders on Failed Create:** `App.create_mod` now validates the selected game and loads stock weapon data before creating the mod directory on disk, so a missing game selection, invalid game ID, or failed stock import never leaves behind an empty 0-version folder.

---

## v1.0.3: Full Plutonium AK-74u & Intervention Support + Install View Fix

### Plutonium-Added Weapons (AK-74u & Intervention)
- **Full Stat Recovery & Editing:** Unmasks Plutonium's `plutonium_common_mp.ff` weapon and techset headers so **AK-74u (`iw5_ak74u_mp`)** and **Intervention (`iw5_cheytac_mp`)** import with all 772 weapon fields (including fire rate, clip size, ADS times, zoom FOV, recoil center speeds, and attachments `cheytacscope` and `cheytacscopevz`), with accurate ballistics charts and Bot Warfare Reborn calibration (`botcal.dat`).
- **Mod Folder, Core Patch & Server Export:** In **Mod Folder** and **Server Export**, links edited AK-74u and Intervention definitions cleanly into `mods/<slug>/mod.ff` using references to Plutonium's models, animations, sounds, and effects. In **Core Patch** mode, patches `storage/iw5/zone/plutonium_common_mp.ff` in-place (with full SHA-256 backup and 1-click Uninstall restore, adding 0 entries to the map asset pool). Existing saved mods automatically backfill the previously missing fields without overwriting saved edits.
- **3D Wireframe Preview Models:** Extracts the AK-74u (`weapon_ak74u_iw5`), Intervention (`weapon_cheytac_no_attach`), and CheyTac Scope (`weapon_cheytac_scope`) directly from Plutonium's zone so both guns render real 3D previews with mounted optics and attachments instead of placeholders.

### Packaging & Install Dialog Polish
- **Bundled `tools/iw5ff.py`:** Included `tools/iw5ff.py` inside the packaged `CodLab.exe` build, fixing the `No module named 'iw5ff'` error when opening the Install view or reading Plutonium's fastfiles.
- **Cleaner Install Dialog:** Folded verbose build steps, stabilized the oscilloscope layout across delivery routes, surfaced install-protection status clearly with a quick unlock button, and eliminated phantom scrollbars when content fits.

---

## v1.0.2: Standalone Bot Calibration, Ballistics Fixes & Theme Polish

### Standalone Bot Warfare Reborn Calibration
- **Wired `botcal.dat` Generation Everywhere:** Mod Folder installs (`mods/<slug>/mod.ff`), Server Exports, and the Bots tab **Calibrate** button now automatically generate and verify `mods/<slug>/botcal.dat` (`BOTCAL-DATA 1`) on standalone PCs without needing a Bot Warfare source checkout.
- **Persistent Calibration Settings & Honest Status:** Baseline (`relative`/`absolute`) and Pick Lean (`convergence`) now save per mod version, the Bots tab and top-bar dot read `botcal.dat` status accurately, false constant-drift warnings on standalone PCs are gone, and Uninstall cleanly removes `botcal.dat`.

### Reliability, Security & Ballistics Fixes
- **Ballistics & Lobby Sim Accuracy:** Fixed burst fire-rate TTK (`burstFireDelay`), multi-pellet shotgun STK/TTK (`shotCount`), ADS/hip spread scaling (`adsSpread`), bolt-action cycle timing (`rechamberTime`), Akimbo reload/sprint timers, and synced Lobby Sim loadout rank with Bot Warfare.
- **Safer Installs & Startup:** Fixed frozen `--browser` / `--no-browser` startup when no console is attached, eliminated shutdown crash, prevented `.ff` imports from overwriting stock snapshots, added running-game checks and atomic backups/rollbacks for Mod Folder installs, and hardened mod import paths, slug validation, and UI HTML escaping.

### UI & Performance Polish (Field Unit & Acid)
- **Lower Idle GPU Usage:** Focus-gated continuous canvas/WebGL loops when the window is in the background, exposed Save and Graphs attachment/proficiency bars in Acid, and fixed live theme switching in Settings.

---

## v1.0.1: Bundled Fonts, Install Receipts & Smarter Game Detection

### UI & Packaging Fixes
- **Bundled Offline Web Fonts:** Included all 12 bundled `.woff2` web fonts inside the packaged `CodLab.exe` bundle and portable zip so the workbench renders with crisp, consistent typography completely offline.

### Install Safety & Mod Discovery
- **Cross-Workspace Install Receipt:** Writes a `.weaponlab-installed.json` receipt inside Plutonium's game storage folder on install (and clears it on uninstall) so a fresh or upgraded workspace detects active external or legacy core patches and never silently imports patched `common_mp.ff` / `patch_mp.ff` files as stock.
- **Plutonium Mods Scanner:** Lists built `mods/*/mod.ff` fastfiles directly from Plutonium's `storage/iw5/mods/` folder in the UI for quick visibility of installed mods.

### Game & Zone Detection Upgrades
- **Steam Registry Discovery:** Automatically discovers Steam install folders and library paths from the Windows Registry (`SteamPath` / `InstallPath`) in addition to default install locations.
- **Multi-Language Zone Support:** Detects non-English MW3 zone folders (supporting 11 common languages plus automatic discovery) and prefers folders that actually contain retail `common_mp.ff` / `patch_mp.ff` files.
- **Clearer 64-Bit `iw5mp.exe` Guidance:** Displays plain-English instructions when pointed at Steam's 64-bit `iw5mp.exe` rebuild and points directly to Plutonium's configured 32-bit MW3 folder when detected.

---

## v1.0.0: Public Release (MW3 / Plutonium IW5)

### Weapon Workbench & True-Engine Ballistics
- **Visual Weapon Editor:** Browse, search, compare, and tune MW3 multiplayer weapons with clear side-by-side diffs against stock IW5 values.
- **True-Engine Charts:** Real-time visualization of damage drop-off over distance, shots-to-kill, time-to-kill (TTK), fire rate, hip and ADS spread, recoil kick curves, reload timing, and attachment modifiers.
- **Mod Versioning & Snapshots:** Save named mod snapshots, organize full weapon overhauls, and export/import clean mod configurations without touching retail game files.
- **Standalone Lobby Simulator:** Preview bot loadouts, weapon distribution, and lobby personality rosters directly inside the app with zero external repository dependencies.

### Clean, Reversible Mod Building & Companion Sync
- **Per-Mod Bot Warfare Reborn Calibration (`botcal.dat`):** Every build automatically generates a `botcal.dat` calibration file alongside your mod (`mods/<slug>/botcal.dat`), allowing **Bot Warfare Reborn** bots to immediately adapt burst pacing, recoil control, and effective ranges to your custom weapons while vanilla MW3 stays on stock calibration.
- **Two Safe Install Routes:**
  - **Mod Folder (`mods/<slug>/mod.ff`):** Clean isolated mod folder loaded by Plutonium without altering base game files.
  - **Core Patch (`patch_mp.ff`):** Optional backed-up patch install with SHA-256 hash verification and one-click stock restore.
- **Built-In LAN Testing Shortcut:** Click **Launch MW3 (LAN)** directly from the app to test weapon changes safely offline without ever reading account tokens or writing to game memory.

### Standalone Windows Packaging & Reliability
- **Self-Contained Desktop App (`CodLab.exe`):** Ships with a lightweight native desktop window (with optional `--browser` mode), single-instance guard, clean `%LOCALAPPDATA%\CodLab\workspace` storage, and automatic crash logging to `%LOCALAPPDATA%\CodLab\logs\codlab.log`.
- **Frozen Hot-Apply Support:** Live LAN tuning works seamlessly both from packaged `CodLab.exe` builds and from source (`python run.py`).
- **Installer & Verification:** Ships as `CodLab-<ver>-Setup.exe`, `CodLab-<ver>-Portable.zip`, and `SHA256SUMS.txt` using OpenAssetTools (`Linker.exe` / `Unlinker.exe`, GPL-3.0).

> **Game Scope Note:** CoD Weapon Lab v1.0 supports **Call of Duty: Modern Warfare 3 (Plutonium IW5)** exclusively.
