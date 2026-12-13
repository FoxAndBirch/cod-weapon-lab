# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build specification for CoD Weapon Lab (Windows portable one-dir build)."""

import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).resolve()

datas = [
    (str(ROOT / "codlab" / "web"), "codlab/web"),
    (str(ROOT / "codlab" / "version.json"), "codlab"),
    (str(ROOT / "codlab" / "games" / "iw5" / "archetypes_snapshot.json"), "codlab/games/iw5"),
    (str(ROOT / "codlab" / "games" / "iw5" / "weapondef_offsets.json"), "codlab/games/iw5"),
    (str(ROOT / "codlab" / "schema"), "codlab/schema"),
    (str(ROOT / "tools" / "iw5ff.py"), "tools"),
]
# Bundle OpenAssetTools (Linker.exe, Unlinker.exe, raw/, LICENSE, README.md) under
# _internal/tools/oat/ so codlab/games/oat.py's _VENDORED path finds them out of the box.
# Fail loudly if the binaries or raw templates are absent so a release build can never
# silently ship unable to read fastfiles or build mods (opt out only via
# CODLAB_ALLOW_MISSING_OAT=1 for bare local test freezes).
oat_dir = ROOT / "tools" / "oat"
allow_missing_oat = os.environ.get("CODLAB_ALLOW_MISSING_OAT") == "1"
missing_oat = []
for _oat_file in ("Linker.exe", "Unlinker.exe", "LICENSE", "README.md"):
    _oat_path = oat_dir / _oat_file
    if _oat_path.is_file():
        datas.append((str(_oat_path), "tools/oat"))
    elif _oat_file in ("Linker.exe", "Unlinker.exe"):
        missing_oat.append(str(_oat_path))
if (oat_dir / "raw" / "iw5").is_dir():
    datas.append((str(oat_dir / "raw"), "tools/oat/raw"))
else:
    missing_oat.append(str(oat_dir / "raw" / "iw5"))
if missing_oat and not allow_missing_oat:
    raise FileNotFoundError(
        "Missing required OpenAssetTools release assets under tools/oat/: "
        + ", ".join(missing_oat)
        + " (stage Linker.exe, Unlinker.exe, and tools/oat/raw/ before freezing, "
        + "or set CODLAB_ALLOW_MISSING_OAT=1 for an OAT-less test freeze)"
    )
datas += collect_data_files("webview")
datas += collect_data_files("pythonnet")

binaries = []
binaries += collect_dynamic_libs("webview")
binaries += collect_dynamic_libs("pythonnet")

hiddenimports = [
    "webview",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
    "pythonnet",
    "pyzstd",
    "fastapi",
    "starlette",
    "multipart",
    "python_multipart",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "codlab.games.iw5.adapter",
    "codlab.games.iw5.botcal",
    "codlab.games.iw5.export",
    "codlab.games.iw5.gameconsole",
    "codlab.games.iw5.lobbysim",
    "codlab.updater",
    "iw5ff",
]

excludes = [
    "numpy",
    "scipy",
    "matplotlib",
    "shapely",
    "playwright",
    "capstone",
    "textual",
    "pytest",
    "tkinter",
    "unittest",
]

icon_path = ROOT / "codlab" / "web" / "static" / "weaponlab.ico"

a = Analysis(
    [str(ROOT / "run.py")],
    pathex=[str(ROOT), str(ROOT / "tools")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CodLab",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(icon_path) if icon_path.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="CodLab",
)
