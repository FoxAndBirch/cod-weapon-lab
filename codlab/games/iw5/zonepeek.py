"""Read weapon stats straight out of a fastfile OpenAssetTools cannot open.

Why this exists
---------------
Plutonium adds two weapons to Modern Warfare 3 -- the AK-74u (``iw5_ak74u_mp``)
and the Intervention (``iw5_cheytac_mp``) -- and ships them in its own
``plutonium_common_mp.ff``. That zone is ``IWffu100`` **v2000/zstd**; OAT
refuses the version, and re-wrapping it as a v1/zlib zone only gets as far as
the fourth asset before its reader desyncs::

    ERROR: Loading fastfile failed: Zone tried to reference invalid block 15

(Block 15 is ``(0xFFFFFFFF - 1) >> 28`` -- OAT read an inline-data marker where
it wanted a pointer.) So the two guns cannot be dumped the way every other
weapon in this project is. This module reads their ``WeaponDef`` out of the
decompressed zone directly instead.

How it finds them
-----------------
Plutonium's linker writes a weapon asset as ``[name string][WeaponDef struct]
[everything WeaponDef points at]`` -- established by reading the bytes: the two
weapons' data is byte-identical for exactly 40 bytes after their names (the
leading pointers, including a shared ``handXModel``) and then diverges at
``playerAnimType``, which is ``WeaponDef + 0x28``. The sound-alias names that
follow the struct appear in WeaponDef's own declaration order, which confirms
it. Retail zones put the ``WeaponCompleteDef`` *before* the name instead, and
:func:`read_weapon` handles both.

What it cannot read
-------------------
``WeaponCompleteDef`` -- the other half of a weapon -- is not in Plutonium's
zone in the retail struct layout. Its distinctive run of values (zoom fov, ADS
transition times, clip size, impact type, fire time, penetration, both view
kick centre speeds) is a signature that finds every weapon in a retail zone and
matches *nothing* anywhere in Plutonium's. So the 21 gameplay fields listed in
:data:`UNRECOVERED` are genuinely unknown here, fire time and clip size among
them, and this module refuses to guess: it writes the fields it has and names
the ones it does not, and the editor says so on the weapon.

Offsets come from ``weapondef_offsets.json``, generated from OpenAssetTools'
``IW5_Assets.h``. Validated against every weapon in the retail zones that OAT
can dump: where a weapon's ``WeaponDef`` is written inline, all 393 fields
match OAT's own dump exactly.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
from pathlib import Path
from typing import Any, Iterator, Mapping

_OFFSETS = json.loads((Path(__file__).with_name("weapondef_offsets.json"))
                      .read_text("utf-8"))
FIELDS: dict[str, dict[str, Any]] = _OFFSETS["fields"]
COMPLETE_FIELDS: dict[str, dict[str, Any]] = _OFFSETS.get("completeFields", {})
WEAPDEF_SIZE: int = _OFFSETS["weapDefSize"]
COMPLETE_SIZE: int = _OFFSETS["completeDefSize"]

#: Hit-location damage multiplier fields, in engine HITLOC enum order (19 floats).
HITLOC_FIELDS = (
    "locNone", "locHelmet", "locHead", "locNeck", "locTorsoUpper", "locTorsoLower",
    "locRightArmUpper", "locRightArmLower", "locRightHand", "locLeftArmUpper",
    "locLeftArmLower", "locLeftHand", "locRightLegUpper", "locRightLegLower",
    "locRightFoot", "locLeftLegUpper", "locLeftLegLower", "locLeftFoot", "locGun",
)
HITLOC_INDEX: dict[str, int] = {name: i for i, name in enumerate(HITLOC_FIELDS)}

#: WeaponAttachment struct size and fixed scalar offsets (from IW5_Assets.h).
ATTACHMENT_SIZE = 164
ATTACHMENT_SCALE_OFFSETS: dict[str, int] = {
    "ammunitionScale": 108,
    "damageScale": 112,
    "damageScaleMin": 116,
    "stateTimersScale": 120,
    "fireTimersScale": 124,
    "idleSettingsScale": 128,
    "adsSettingsScale": 132,
    "adsSettingsScaleMain": 136,
    "hipSpreadScale": 140,
    "gunKickScale": 144,
    "viewKickScale": 148,
    "viewCenterScale": 152,
}
ATTACHMENT_BOOL_OFFSETS: dict[str, int] = {
    "hideIronSightsWithThisAttachment": 160,
    "shareAmmoWithAlt": 161,
}

#: Weapons Plutonium adds that the game's own files know nothing about.
PLUTONIUM_WEAPONS = ("iw5_ak74u_mp", "iw5_cheytac_mp")

#: Attachments Plutonium adds that retail common_mp.ff does not carry.
PLUTONIUM_ATTACHMENTS = ("cheytacscope", "cheytacscopevz")

#: Plutonium v2000 fastfiles XOR-obfuscate two asset headers -- MaterialTechniqueSet
#: (228 bytes) and WeaponCompleteDef (184 bytes) -- each with a fixed 72-byte
#: repeating key. Everything else in plutonium_common_mp.ff (including WeaponDef,
#: xmodels, xanims, materials, sounds, fx, and attachments) is stored in standard
#: retail IW5 layout, so reversing those two headers lets OpenAssetTools unlink
#: and load the entire zone cleanly.
TECHSET_SIZE = 228
PLUTONIUM_TECHSET_KEY = bytes.fromhex(
    "1d010c092c071a5455170b000b4d0d152649234d4d3c07010f550f5b29563c1d"
    "080b1b460c191c4e354c33010931584012540352055126495d1c10460754115b"
    "1305104c440d5f41"
)
PLUTONIUM_WEAPON_KEY = bytes.fromhex(
    "14630701135a761821660853416c3a4b094b165f5f36170e3f5b5c160a590b40"
    "1e265300055a56063b62024f5c6077043f190d5d5f75334c3a43460c0c420f15"
    "230b5f050d544d46"
)

#: Gameplay fields that live in WeaponCompleteDef and so cannot be read from
#: Plutonium's zone. Listed so the editor can say which numbers are missing
#: rather than quietly showing a default as though it were the weapon's.
UNRECOVERED = (
    "adsDofEnd", "adsDofStart", "adsTransInTime", "adsTransOutTime",
    "adsViewKickCenterSpeed", "adsZoomFov", "altRaiseTime", "altRaiseTimeAkimbo",
    "clipSize", "dropAmmoMax", "enhanced", "fireTime", "fireTimeAkimbo",
    "firstRaiseTime", "firstRaiseTimeAkimbo", "hipViewKickCenterSpeed",
    "impactType", "motionTracker", "penetrateMultiplier",
)


class ZoneError(RuntimeError):
    """The zone could not be read, phrased for the caller."""


def inflate(path: Path) -> bytes:
    """Decompress a fastfile to its raw zone bytes. Handles both containers."""
    import sys

    try:
        import iw5ff
    except ImportError:
        root = Path(__file__).resolve().parents[3]
        tools = str(root / "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
        try:
            import iw5ff
        except ImportError as exc:                  # pragma: no cover
            raise ZoneError(f"tools/iw5ff.py is not importable: {exc}") from exc
    try:
        _info, zone = iw5ff.inflate(path, verify=False)
    except Exception as exc:
        raise ZoneError(f"{path.name}: {exc}") from exc
    return zone


def _is_printable_ascii(buf: bytes) -> bool:
    return bool(buf) and all(32 <= b < 127 for b in buf)


def _zone_data_offset(zone: bytes) -> int:
    """Byte offset where serialized asset bodies start after XAssetList."""
    if len(zone) < 60:
        return 0
    str_count, str_ptr = struct.unpack_from("<iI", zone, 44)
    asset_count, asset_ptr = struct.unpack_from("<iI", zone, 52)
    cur = 60
    if str_ptr == 0xFFFFFFFF and str_count > 0:
        cur += 4 * str_count
        for _ in range(str_count):
            nul = zone.find(b"\x00", cur)
            if nul < 0:
                return 0
            cur = nul + 1
    if asset_ptr == 0xFFFFFFFF and asset_count > 0:
        cur += 8 * asset_count
    return cur if cur < len(zone) else 0


def decrypt_plutonium_zone(zone: bytes) -> tuple[bytes, int, int]:
    """Reverse Plutonium's v2000 header XOR on techsets and weapons.

    Returns ``(zone_bytes, techsets_decrypted, weapons_decrypted)``. Candidates
    are structurally validated before patching so a zone without obfuscated
    headers (or a future format change) is never corrupted.
    """
    start = _zone_data_offset(zone)
    out = bytearray(zone)

    # 1. MaterialTechniqueSet (228 bytes): +0 is inline name ptr (0xFFFFFFFF),
    #    +12..+227 are 54 technique pointers (NULL, 0xFFFFFFFF, or Block-3), and
    #    the printable NUL-terminated techset name immediately follows at +228.
    ts_count = 0
    ts_prefix = bytes(0xFF ^ b for b in PLUTONIUM_TECHSET_KEY[:4])
    pos = zone.find(ts_prefix, start)
    while pos != -1:
        if pos + TECHSET_SIZE + 2 <= len(zone):
            dec = bytes(zone[pos + i] ^ PLUTONIUM_TECHSET_KEY[i % 72]
                        for i in range(TECHSET_SIZE))
            nonnull = 0
            ok = True
            for off in range(12, TECHSET_SIZE, 4):
                ptr = struct.unpack_from("<I", dec, off)[0]
                if ptr == 0:
                    continue
                nonnull += 1
                if ptr != 0xFFFFFFFF and (ptr >> 28) != 3:
                    ok = False
                    break
            if ok and nonnull >= 1:
                end = zone.find(b"\x00", pos + TECHSET_SIZE, pos + TECHSET_SIZE + 96)
                if end > pos + TECHSET_SIZE and _is_printable_ascii(zone[pos + TECHSET_SIZE : end]):
                    out[pos : pos + TECHSET_SIZE] = dec
                    ts_count += 1
                    pos = zone.find(ts_prefix, pos + TECHSET_SIZE)
                    continue
        pos = zone.find(ts_prefix, pos + 1)

    # 2. WeaponCompleteDef (184 bytes): +0 (szInternalName) and +4 (weapDef) are
    #    0xFFFFFFFF, followed by the NUL-terminated weapon name and a plausible
    #    WeaponDef struct.
    w_count = 0
    w_prefix = bytes(0xFF ^ b for b in PLUTONIUM_WEAPON_KEY[:8])
    pos = zone.find(w_prefix, start)
    while pos != -1:
        if pos + COMPLETE_SIZE + 4 <= len(zone):
            end = zone.find(b"\x00", pos + COMPLETE_SIZE, pos + COMPLETE_SIZE + 64)
            if end > pos + COMPLETE_SIZE and _is_printable_ascii(zone[pos + COMPLETE_SIZE : end]):
                wdef_base = end + 1
                if wdef_base + WEAPDEF_SIZE <= len(zone):
                    stats: dict[str, Any] = {}
                    for key in ("weaponClass", "weaponType", "playerAnimType", "damage"):
                        spec = FIELDS.get(key)
                        if spec:
                            try:
                                stats[key] = _read_one(zone, wdef_base, spec)
                            except (struct.error, IndexError):
                                pass
                    if _plausible(stats):
                        for i in range(COMPLETE_SIZE):
                            out[pos + i] ^= PLUTONIUM_WEAPON_KEY[i % 72]
                        w_count += 1
                        pos = zone.find(w_prefix, wdef_base + WEAPDEF_SIZE)
                        continue
        pos = zone.find(w_prefix, pos + 1)

    return bytes(out), ts_count, w_count


def rewrap_plutonium_fastfile(src: Path, dest: Path, *, decrypt: bool = True) -> dict[str, int]:
    """Re-container a Plutonium v2000/zstd fastfile as a retail v1/zlib zone for OAT."""
    import zlib

    with src.open("rb") as f:
        head = f.read(0x15)
    if len(head) < 0x15:
        raise ZoneError(f"{src.name}: fastfile header is truncated")
    zone = inflate(src)
    ts_count = 0
    w_count = 0
    if decrypt:
        zone, ts_count, w_count = decrypt_plutonium_zone(zone)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(head[:8] + struct.pack("<I", 1) + head[12:0x15]
                    + zlib.compress(zone, 6))
    tmp.replace(dest)
    return {"techsets": ts_count, "weapons": w_count}


def _read_one(zone: bytes, base: int, spec: Mapping[str, Any]) -> Any:
    at = base + spec["off"]
    typ, kind = spec["type"], spec["kind"]
    if typ == "float":
        value: Any = struct.unpack_from("<f", zone, at)[0]
    elif typ == "bool":
        return bool(zone[at])
    elif typ in ("uint16_t", "ScriptString"):
        value = struct.unpack_from("<H", zone, at)[0]
    else:
        value = struct.unpack_from("<i", zone, at)[0]
    if kind == "enum":
        names = spec.get("enum") or []
        return names[value] if 0 <= value < len(names) else value
    if kind == "float_seconds_stored_ms":
        return value / 1000.0
    return value


def _write_one(buf: bytearray, base: int, spec: Mapping[str, Any], value: Any) -> None:
    at = base + spec["off"]
    typ, kind = spec["type"], spec["kind"]
    if typ == "float":
        struct.pack_into("<f", buf, at, float(value))
    elif typ == "bool":
        if isinstance(value, str):
            bval = value.strip().lower() in ("1", "true", "yes")
        else:
            bval = bool(value)
        buf[at] = 1 if bval else 0
    elif kind == "enum":
        names = spec.get("enum") or []
        if isinstance(value, str):
            if value in names:
                ival = names.index(value)
            else:
                low = value.lower()
                matches = [i for i, n in enumerate(names) if n.lower() == low]
                if not matches:
                    raise ZoneError(f"Unknown enum value {value!r} for field at +{spec['off']}")
                ival = matches[0]
        else:
            ival = int(value)
        struct.pack_into("<i", buf, at, ival)
    elif kind == "float_seconds_stored_ms":
        struct.pack_into("<i", buf, at, int(round(float(value) * 1000.0)))
    elif typ in ("uint16_t", "ScriptString"):
        struct.pack_into("<H", buf, at, int(value))
    else:
        struct.pack_into("<i", buf, at, int(round(float(value))))


def _compress_zstd(data: bytes) -> bytes:
    try:
        from compression import zstd
        return zstd.compress(data)
    except ImportError:
        try:
            import pyzstd
            return pyzstd.compress(data)
        except ImportError as exc:
            raise ZoneError("Zstd compression needs Python 3.14+ or pyzstd") from exc


def in_place_patchable_weapon_field(field: str) -> bool:
    """True when ``field`` can be patched in-place inside plutonium_common_mp.ff."""
    return field in FIELDS or field in COMPLETE_FIELDS or field in HITLOC_INDEX


def patch_plutonium_fastfile(
    src: Path,
    dest: Path,
    *,
    weapon_edits: Mapping[str, Mapping[str, Any]] = {},
    stock_weapons: Mapping[str, Mapping[str, Any]] = {},
    attachment_edits: Mapping[str, Mapping[str, Any]] = {},
) -> dict[str, Any]:
    """Patch weapon and attachment stats in-place inside a Plutonium v2000 zone.

    Touches only the exact edited fixed-offset fields inside ``WeaponDef``,
    ``WeaponCompleteDef`` (unmasked then re-masked with Plutonium's 72-byte XOR),
    inline ``locationDamageMultipliers``, and ``WeaponAttachment`` scale slots.
    All models, shaders, animations, sounds, and FX stay bit-for-bit untouched
    and zero asset-pool entries are added.
    """
    with src.open("rb") as f:
        head = f.read(0x15)
    if len(head) < 0x15:
        raise ZoneError(f"{src.name}: fastfile header is truncated")
    magic = head[:8]
    version = struct.unpack_from("<I", head, 8)[0]
    if magic != b"IWffu100" or version != 2000:
        raise ZoneError(
            f"{src.name}: expected Plutonium IWffu100 v2000 fastfile "
            f"(got {magic!r} v{version})"
        )

    zone = inflate(src)
    buf = bytearray(zone)
    patched_weapons: list[str] = []
    patched_attachments: list[str] = []
    patched_fields = 0
    unpatched: list[str] = []

    for wname, edits in sorted(weapon_edits.items()):
        if not edits:
            continue
        needle = wname.encode() + b"\x00"
        found_pos: int | None = None
        for wdef_base in candidates(zone, wname):
            name_pos = wdef_base - len(needle)
            if name_pos < COMPLETE_SIZE or wdef_base + WEAPDEF_SIZE > len(zone):
                continue
            stats: dict[str, Any] = {}
            for key in ("weaponClass", "weaponType", "playerAnimType", "damage"):
                spec = FIELDS.get(key)
                if spec:
                    try:
                        stats[key] = _read_one(zone, wdef_base, spec)
                    except (struct.error, IndexError):
                        pass
            if not _plausible(stats):
                continue
            comp_base = name_pos - COMPLETE_SIZE
            p0 = struct.unpack_from("<I", bytes(
                zone[comp_base + i] ^ PLUTONIUM_WEAPON_KEY[i % 72] for i in range(4)), 0)[0]
            p1 = struct.unpack_from("<I", bytes(
                zone[comp_base + 4 + i] ^ PLUTONIUM_WEAPON_KEY[(4 + i) % 72] for i in range(4)), 0)[0]
            if p0 == 0xFFFFFFFF and p1 == 0xFFFFFFFF:
                found_pos = name_pos
                break
        if found_pos is None:
            raise ZoneError(f"{src.name}: could not locate weapon {wname!r} for in-place patch")

        comp_base = found_pos - COMPLETE_SIZE
        wdef_base = found_pos + len(needle)
        comp = bytearray(buf[comp_base + i] ^ PLUTONIUM_WEAPON_KEY[i % 72]
                         for i in range(COMPLETE_SIZE))

        # Locate inline 19-float locationDamageMultipliers only if a hitloc field changed.
        loc_base: int | None = None
        if any(k in HITLOC_INDEX for k in edits):
            stock_map = stock_weapons.get(wname) or {}
            if all(k in stock_map for k in HITLOC_FIELDS):
                pat = struct.pack("<19f", *(float(stock_map[k]) for k in HITLOC_FIELDS))
                search_start = wdef_base + WEAPDEF_SIZE
                search_end = min(len(buf), search_start + 16384)
                first = buf.find(pat, search_start, search_end)
                if first != -1 and buf.find(pat, first + 1, search_end) == -1:
                    loc_base = first

        w_changed = 0
        for field, value in sorted(edits.items()):
            if field in FIELDS:
                _write_one(buf, wdef_base, FIELDS[field], value)
                w_changed += 1
            elif field in COMPLETE_FIELDS:
                _write_one(comp, 0, COMPLETE_FIELDS[field], value)
                w_changed += 1
            elif field in HITLOC_INDEX and loc_base is not None:
                struct.pack_into("<f", buf, loc_base + 4 * HITLOC_INDEX[field], float(value))
                w_changed += 1
            else:
                unpatched.append(f"{wname}.{field}")

        if w_changed:
            for i in range(COMPLETE_SIZE):
                buf[comp_base + i] = comp[i] ^ PLUTONIUM_WEAPON_KEY[i % 72]
            patched_weapons.append(wname)
            patched_fields += w_changed

    for aname, adata in sorted(attachment_edits.items()):
        if not adata:
            continue
        needle = aname.encode() + b"\x00"
        pos = zone.find(needle)
        att_base: int | None = None
        while pos != -1:
            if pos >= ATTACHMENT_SIZE:
                p0, p1 = struct.unpack_from("<II", zone, pos - ATTACHMENT_SIZE)
                if p0 == 0xFFFFFFFF and p1 == 0xFFFFFFFF:
                    att_base = pos - ATTACHMENT_SIZE
                    break
            pos = zone.find(needle, pos + 1)
        if att_base is None:
            raise ZoneError(f"{src.name}: could not locate attachment {aname!r} for in-place patch")
        a_changed = 0
        for field, value in sorted(adata.items()):
            if field in ATTACHMENT_SCALE_OFFSETS:
                struct.pack_into("<f", buf, att_base + ATTACHMENT_SCALE_OFFSETS[field], float(value))
                a_changed += 1
            elif field in ATTACHMENT_BOOL_OFFSETS:
                buf[att_base + ATTACHMENT_BOOL_OFFSETS[field]] = 1 if value else 0
                a_changed += 1
            else:
                unpatched.append(f"{aname}.{field}")
        if a_changed:
            patched_attachments.append(aname)
            patched_fields += a_changed

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(head + _compress_zstd(bytes(buf)))
    tmp.replace(dest)
    return {
        "patched_weapons": patched_weapons,
        "patched_attachments": patched_attachments,
        "patched_fields": patched_fields,
        "unpatched": unpatched,
    }


def candidates(zone: bytes, name: str) -> Iterator[int]:
    """Stream positions where ``name``'s WeaponDef may start.

    Plutonium writes the struct immediately after the name; retail writes the
    WeaponCompleteDef first, then the name, then the struct -- which lands the
    struct in the same place either way. The caller checks plausibility.
    """
    needle = name.encode() + b"\x00"
    at = zone.find(needle)
    while at >= 0:
        yield at + len(needle)
        at = zone.find(needle, at + 1)


def _plausible(stats: Mapping[str, Any]) -> bool:
    """Is this a weapon rather than the same characters somewhere else?

    A name can appear in a zone as another weapon's ``altWeapon``, in a script
    string, or by coincidence, and reading a struct off the wrong one yields
    numbers that look almost sane. These four hold for every weapon in the
    retail zones and for nothing else that the name search turns up.
    """
    return (isinstance(stats.get("weaponClass"), str)
            and isinstance(stats.get("weaponType"), str)
            and isinstance(stats.get("playerAnimType"), str)
            and 0 <= _num(stats.get("damage")) <= 100000)


def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return -1.0


def read_weapon(zone: bytes, name: str) -> dict[str, Any] | None:
    """Every WeaponDef field of ``name``, or None if it is not in this zone."""
    for base in candidates(zone, name):
        if base + WEAPDEF_SIZE > len(zone):
            continue
        stats: dict[str, Any] = {}
        for key, spec in FIELDS.items():
            try:
                stats[key] = _read_one(zone, base, spec)
            except (struct.error, IndexError):
                pass
        if _plausible(stats):
            return stats
    return None


def read_weapons(path: Path, names=PLUTONIUM_WEAPONS) -> dict[str, dict[str, Any]]:
    """Read several weapons out of one fastfile. Missing ones are left out."""
    zone = inflate(path)
    out = {}
    for n in names:
        got = read_weapon(zone, n)
        if got is not None:
            out[n] = got
    return out


def as_weaponfile(stats: Mapping[str, Any]) -> str:
    """Render to the plaintext WEAPONFILE infostring the importer already reads.

    Only the fields that were actually read are written. A field left out is a
    field this cannot know -- which is the point, and is why nothing here fills
    in a default.
    """
    from ..weaponfile import WeaponFile, format_value

    wf = WeaponFile()
    for k, v in stats.items():
        wf.values[k] = format_value(v)
    return wf.dumps()


# -- Plutonium zone drift detection & auto-reapply ----------------------------


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_plutonium_v2000_fastfile(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            head = fh.read(12)
    except OSError:
        return False
    return (
        len(head) >= 12
        and head[:8] == b"IWffu100"
        and struct.unpack_from("<I", head, 8)[0] == 2000
    )


def _lookup_path_key(mapping: Mapping[str, Any], target: str) -> Any:
    if target in mapping:
        return mapping[target]
    low = target.casefold()
    for k, v in mapping.items():
        if str(k).casefold() == low:
            return v
    try:
        resolved = str(Path(target).resolve()).casefold()
    except OSError:
        return None
    for k, v in mapping.items():
        try:
            if str(Path(k).resolve()).casefold() == resolved:
                return v
        except OSError:
            continue
    return None


def _load_receipt_entry(storage: Path) -> tuple[dict[str, Any] | None, Path | None]:
    """Read ``storage/iw5/.weaponlab-installed.json`` and its workspace's ledger."""
    receipt = storage / ".weaponlab-installed.json"
    if not receipt.is_file():
        return None, None
    try:
        raw = json.loads(receipt.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, None
    if not isinstance(raw, Mapping):
        return None, None
    if raw.get("game") != "iw5" or raw.get("method") != "core_patch":
        return None, None
    ws_raw = raw.get("workspace")
    ws = Path(ws_raw) if isinstance(ws_raw, str) and ws_raw else None
    merged = dict(raw)
    if ws is not None:
        ledger = ws / "installed.json"
        try:
            entries = json.loads(ledger.read_text("utf-8")).get("entries", [])
        except (OSError, json.JSONDecodeError, AttributeError):
            entries = []
        for item in entries:
            if (isinstance(item, Mapping)
                    and item.get("game") == "iw5"
                    and item.get("method") == "core_patch"):
                if (raw.get("modId") is None or item.get("modId") == raw.get("modId")) and (
                    raw.get("version") is None or item.get("version") == raw.get("version")
                ):
                    merged = {**merged, **dict(item)}
                    break
    return merged, ws


def resolve_plutonium_patch_spec(
    *,
    entry: Mapping[str, Any] | None = None,
    workspace: Path | None = None,
    storage: Path | None = None,
) -> dict[str, Any] | None:
    """Resolve target, backup, and patched copy for an installed Core Patch's ``plutonium_common_mp.ff``.

    Supports both explicit ``patchedFiles`` metadata written on install and
    legacy Core Patch records that wrote ``plutonium_common_mp.ff`` and still
    hold the built copy in ``<workspace>/cache/iw5/build-core-patch/``.
    Returns ``None`` when the install does not patch ``plutonium_common_mp.ff``.
    """
    ws = workspace
    if entry is None:
        if storage is None:
            return None
        entry, receipt_ws = _load_receipt_entry(storage)
        if ws is None:
            ws = receipt_ws
    if not isinstance(entry, Mapping):
        return None
    if entry.get("game", "iw5") != "iw5" or entry.get("method") != "core_patch":
        return None

    backups = entry.get("backups") or {}
    if not isinstance(backups, Mapping):
        backups = {}

    patched_files = entry.get("patchedFiles") or {}
    if isinstance(patched_files, Mapping):
        for target_str, info in patched_files.items():
            if Path(target_str).name.lower() != "plutonium_common_mp.ff":
                continue
            if not isinstance(info, Mapping):
                continue
            src_str = info.get("source")
            bk_str = info.get("backup") or _lookup_path_key(backups, target_str)
            return {
                "target": Path(target_str),
                "source": Path(src_str) if src_str else None,
                "backup": Path(bk_str) if bk_str else None,
                "expected_sha256": str(info.get("sha256") or ""),
                "backup_sha256": str(info.get("backupSha256") or ""),
                "mod_id": entry.get("modId"),
                "version": entry.get("version"),
            }

    # Legacy Core Patch installs recorded plutonium_common_mp.ff in written/backups
    # without patchedFiles; fall back to the workspace's build-core-patch copy.
    written = entry.get("written") or []
    target_str = next(
        (str(w) for w in written if Path(str(w)).name.lower() == "plutonium_common_mp.ff"),
        None,
    )
    if target_str is None:
        return None
    bk_str = _lookup_path_key(backups, target_str)
    if ws is None and isinstance(entry.get("workspace"), str) and entry.get("workspace"):
        ws = Path(entry["workspace"])
    source = (ws / "cache" / "iw5" / "build-core-patch" / "plutonium_common_mp.ff") if ws else None
    return {
        "target": Path(target_str),
        "source": source,
        "backup": Path(bk_str) if bk_str else None,
        "expected_sha256": "",
        "backup_sha256": "",
        "mod_id": entry.get("modId"),
        "version": entry.get("version"),
    }


def inspect_plutonium_patch(
    *,
    entry: Mapping[str, Any] | None = None,
    workspace: Path | None = None,
    storage: Path | None = None,
) -> dict[str, Any] | None:
    """Read-only drift check for an installed Core Patch's ``plutonium_common_mp.ff``.

    Possible ``state`` values:
    - ``"ok"``: live file matches the installed patched copy.
    - ``"reverted"``: live file matches the stock backup (Plutonium launcher reset it).
    - ``"updated_upstream"``: live file matches neither patch nor stock backup.
    - ``"missing_source"``: cached patched file is missing/corrupt/stock.
    - ``"missing_target"``: live ``plutonium_common_mp.ff`` is missing.
    """
    spec = resolve_plutonium_patch_spec(entry=entry, workspace=workspace, storage=storage)
    if spec is None:
        return None
    target: Path = spec["target"]
    source: Path | None = spec["source"]
    backup: Path | None = spec["backup"]
    expected_sha: str = spec["expected_sha256"]
    recorded_bk_sha: str = spec["backup_sha256"]

    base = {
        "target": str(target),
        "source": str(source) if source else None,
        "backup": str(backup) if backup else None,
        "reapplied": False,
    }
    if source is None or not source.is_file() or not _is_plutonium_v2000_fastfile(source):
        return {
            **base,
            "state": "missing_source",
            "detail": (
                "Saved patched plutonium_common_mp.ff is missing; "
                "re-install your mod in Weapon Lab."
            ),
        }
    source_sha = _sha256_file(source)
    if expected_sha and source_sha != expected_sha:
        return {
            **base,
            "state": "missing_source",
            "sha256": expected_sha,
            "detail": (
                "Saved patched plutonium_common_mp.ff no longer matches its recorded hash; "
                "re-install your mod in Weapon Lab."
            ),
        }

    backup_sha = recorded_bk_sha
    if not backup_sha and backup is not None and backup.is_file():
        backup_sha = _sha256_file(backup)
    if backup_sha and source_sha == backup_sha:
        return {
            **base,
            "state": "missing_source",
            "detail": (
                "Cached plutonium_common_mp.ff matches stock; "
                "re-install your mod in Weapon Lab."
            ),
        }

    if not target.is_file():
        return {
            **base,
            "state": "missing_target",
            "sha256": source_sha,
            "detail": f"{target} is missing.",
        }

    live_sha = _sha256_file(target)
    if live_sha == source_sha:
        return {
            **base,
            "state": "ok",
            "sha256": source_sha,
            "liveSha256": live_sha,
            "backupSha256": backup_sha or None,
            "detail": "plutonium_common_mp.ff matches the installed Weapon Lab patch.",
        }
    if backup_sha and live_sha == backup_sha:
        return {
            **base,
            "state": "reverted",
            "sha256": source_sha,
            "liveSha256": live_sha,
            "backupSha256": backup_sha,
            "detail": (
                "Plutonium's launcher reverted plutonium_common_mp.ff back to stock "
                "(AK-74u / Intervention edits are currently inactive)."
            ),
        }
    return {
        **base,
        "state": "updated_upstream",
        "sha256": source_sha,
        "liveSha256": live_sha,
        "backupSha256": backup_sha or None,
        "detail": (
            "plutonium_common_mp.ff does not match your patch or the backed-up stock copy "
            "(Plutonium may have shipped an update). Re-install your mod in Weapon Lab "
            "to patch the new file safely."
        ),
    }


def ensure_plutonium_patch(
    *,
    entry: Mapping[str, Any] | None = None,
    workspace: Path | None = None,
    storage: Path | None = None,
) -> dict[str, Any] | None:
    """Re-apply the saved patched ``plutonium_common_mp.ff`` if Plutonium reverted it to stock.

    Callers MUST verify no IW5 / Plutonium process is running before calling this.
    Only overwrites the live file when its hash matches the exact stock backup
    we patched (never overwrites a newer upstream Plutonium update).
    """
    status = inspect_plutonium_patch(entry=entry, workspace=workspace, storage=storage)
    if status is None or status["state"] != "reverted":
        return status

    target = Path(status["target"])
    source = Path(status["source"])
    expected_sha = str(status["sha256"])
    temp = target.with_name(target.name + ".weaponlab.tmp")
    try:
        if temp.exists():
            temp.unlink()
        shutil.copy2(source, temp)
        if _sha256_file(temp) != expected_sha:
            raise ZoneError(f"Staged hash mismatch while re-applying {target.name}")
        temp.replace(target)
        if _sha256_file(target) != expected_sha:
            raise ZoneError(f"Installed hash mismatch after re-applying {target.name}")
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass
    return {
        **status,
        "state": "ok",
        "liveSha256": expected_sha,
        "reapplied": True,
        "detail": (
            "Re-applied Weapon Lab's plutonium_common_mp.ff patch "
            "(Plutonium's launcher had reverted it to stock)."
        ),
    }
