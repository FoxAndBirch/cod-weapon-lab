"""Reading dvar defaults straight out of iw5mp.exe.

Several proficiency effects are just global dvars, and their stock values are
sitting in the executable. Rather than hardcode numbers that might be wrong for
a given build, we read them from the copy of the game on this machine.

The registration sites look like this in MW3's x86 build::

    fld  dword ptr [min]
    fstp dword ptr [esp+4]
    fld  dword ptr [default]
    fstp dword ptr [esp]
    push offset "perk_quickDrawSpeedScale"
    call Dvar_RegisterFloat

Arguments are written into the reserved stack slots rather than pushed, so the
value we want is the operand of the **last** ``fld`` before the ``push`` of the
name. Integer dvars use ``push imm8`` instead. Anything we cannot read
confidently is simply left out; the caller falls back to a documented default.
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path

# fld dword ptr [imm32]
_FLD = re.compile(rb"\xd9\x05(....)", re.S)
# push imm8
_PUSH8 = re.compile(rb"\x6a(.)", re.S)
# How far back from the name push to look for the argument setup.
_WINDOW = 80


@dataclass(slots=True)
class _Image:
    data: bytes
    base: int
    sections: list[tuple[int, int, int, int]]  # (vaddr, vsize, rawptr, rawsize)

    def off_to_va(self, off: int) -> int | None:
        for va, vsz, ptr, rsz in self.sections:
            if ptr <= off < ptr + rsz:
                return self.base + va + (off - ptr)
        return None

    def va_to_off(self, va: int) -> int | None:
        rel = va - self.base
        for vaddr, vsz, ptr, rsz in self.sections:
            if vaddr <= rel < vaddr + max(vsz, rsz):
                off = ptr + (rel - vaddr)
                return off if 0 <= off < len(self.data) else None
        return None

    def f32(self, va: int) -> float | None:
        off = self.va_to_off(va)
        if off is None or off + 4 > len(self.data):
            return None
        return struct.unpack_from("<f", self.data, off)[0]


def _load(path: Path) -> _Image | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) < 0x40 or data[:2] != b"MZ":
        return None
    try:
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            return None
        nsec = struct.unpack_from("<H", data, pe + 6)[0]
        optsz = struct.unpack_from("<H", data, pe + 20)[0]
        base = struct.unpack_from("<I", data, pe + 24 + 28)[0]
        secs = []
        for i in range(nsec):
            o = pe + 24 + optsz + i * 40
            vsz, va, rsz, ptr = struct.unpack_from("<IIII", data, o + 8)
            secs.append((va, vsz, ptr, rsz))
    except (struct.error, IndexError):
        return None
    return _Image(data, base, secs)


def read_defaults(exe: Path, names: list[str]) -> dict[str, float]:
    """Best-effort ``{dvar: default}``. Names that cannot be read are omitted."""
    img = _load(exe)
    if img is None:
        return {}
    out: dict[str, float] = {}
    for name in names:
        off = img.data.find(name.encode() + b"\0")
        if off < 0:
            continue
        va = img.off_to_va(off)
        if va is None:
            continue
        site = img.data.find(b"\x68" + struct.pack("<I", va))
        if site < 0:
            continue
        window = img.data[max(0, site - _WINDOW):site]
        pushes = [struct.unpack("<b", m.group(1))[0] for m in _PUSH8.finditer(window)]

        # Integer dvars set their arguments with push imm8 and never touch the
        # FPU. Prefer that reading for the ones we know are counts, otherwise a
        # float constant belonging to a neighbouring registration can be picked
        # up by mistake -- "extra bullets per clip" is not 0.75.
        if _is_int_dvar(name) and pushes:
            # push max, push min, push default, then push name.
            out[name] = float(pushes[-1])
            continue

        flds = [struct.unpack("<I", m.group(1))[0] for m in _FLD.finditer(window)]
        if flds:
            value = img.f32(flds[-1])
            if value is not None and _plausible(value):
                out[name] = round(value, 6)
                continue
        if pushes:
            out[name] = float(pushes[-1])
    return out


def _is_int_dvar(name: str) -> bool:
    return name.endswith("Ammo") or name.endswith("Count")


def _plausible(v: float) -> bool:
    """Reject FLT_MAX sentinels and anything that is obviously not a default."""
    return v == v and abs(v) < 1e9


#: The dvars worth reading for proficiency work.
PERK_DVARS = [
    "perk_bulletPenetrationMultiplier",
    "perk_extraBreath",
    "perk_improvedExtraBreath",
    "perk_fastSnipeScale",
    "perk_quickDrawSpeedScale",
    "perk_weapRateMultiplier",
    "perk_weapReloadMultiplier",
    "perk_weapSpreadMultiplier",
    "perk_sprintMultiplier",
    "perk_lightWeightViewBobScale",
    "perk_sprintRecoveryMultiplierActual",
    "perk_sprintRecoveryMultiplierVisual",
    "perk_extendedMagsRifleAmmo",
    "perk_extendedMagsSMGAmmo",
    "perk_extendedMagsPistolAmmo",
    "perk_extendedMagsMGAmmo",
    "perk_extendedMagsSpreadAmmo",
]


#: PE COFF machine types. IW5 as Plutonium loads it is always the 32-bit build.
PE_I386 = 0x014C
PE_AMD64 = 0x8664


def pe_machine(exe: Path) -> int | None:
    """The PE machine type of *exe*, or None if it is not a readable PE image.

    Cheap enough to call on every pre-flight: it reads two short headers, not
    the 5 MB body that :func:`read_defaults` scans.
    """
    try:
        with exe.open("rb") as fh:
            dos = fh.read(0x40)
            if len(dos) < 0x40 or dos[:2] != b"MZ":
                return None
            fh.seek(int.from_bytes(dos[0x3C:0x40], "little"))
            sig = fh.read(6)
            if len(sig) < 6 or sig[:2] != b"PE" or sig[2:4] != bytes(2):
                return None
            return int.from_bytes(sig[4:6], "little")
    except OSError:
        return None


def cached_defaults(exe: Path, cache_dir: Path, *, write: bool = True) -> dict[str, float]:
    """Read once per install and remember, since scanning a 5 MB image is slow.

    ``write=False`` is for a reader of the workspace: what is remembered is
    used, and what has to be read again is read and not remembered.
    """
    cache = cache_dir / "perk-dvars.json"
    try:
        stamp = f"{exe.stat().st_size}:{int(exe.stat().st_mtime)}"
    except OSError:
        stamp = "missing"
    if cache.exists():
        try:
            blob = json.loads(cache.read_text("utf-8"))
            if blob.get("stamp") == stamp:
                return {k: float(v) for k, v in blob.get("values", {}).items()}
        except (OSError, ValueError):
            pass
    values = read_defaults(exe, PERK_DVARS)
    if not write:
        return values
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"stamp": stamp, "values": values}, indent=1),
                         encoding="utf-8")
    except OSError:
        pass
    return values
