# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build specification for CoD Weapon Lab (Windows portable one-dir build)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).resolve()

datas = [
    (str(ROOT / "codlab" / "web"), "codlab/web"),
    (str(ROOT / "codlab" / "games" / "iw5" / "archetypes_snapshot.json"), "codlab/games/iw5"),
    (str(ROOT / "codlab" / "games" / "iw5" / "weapondef_offsets.json"), "codlab/games/iw5"),
    (str(ROOT / "codlab" / "schema"), "codlab/schema"),
    (str(ROOT / "tools" / "iw5ff.py"), "tools"),
]
# Bundle OpenAssetTools (Linker.exe, Unlinker.exe, raw/, LICENSE, README.md) under
# _internal/tools/oat/ so codlab/games/oat.py's _VENDORED path finds them out of the box.
oat_dir = ROOT / "tools" / "oat"
for _oat_file in ("Linker.exe", "Unlinker.exe", "LICENSE", "README.md"):
    if (oat_dir / _oat_file).is_file():
        datas.append((str(oat_dir / _oat_file), "tools/oat"))
if (oat_dir / "raw").is_dir():
    datas.append((str(oat_dir / "raw"), "tools/oat/raw"))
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
