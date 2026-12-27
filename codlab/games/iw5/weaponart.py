"""Weapon models for the scopes, pulled out of the user's own game.

The Field Unit look draws the open weapon as a wireframe on an oscilloscope,
and it draws it from the game's own model. Nothing extracted ships with Weapon
Lab: the first time a scope asks, this runs OpenAssetTools' Unlinker over the
stock common_mp.ff on this machine, keeps only the models a weapon or an
attachment names, reduces each to what a line drawing needs, and deletes the
rest of the export: stylised line drawings may be cached locally, while raw
game geometry stays on the machine it came from.

Verified IW5 weapon-model facts this rests on:

- ``Unlinker --include-assets xmodel --model-format GLB`` writes every model in
  the zone -- 1,330 in common_mp, three LODs each, ~290 MB, ~14 s. It has no
  filter by name, so the export is all or nothing and gets thrown away.
  patch_mp lists its models as references (``xmodel, ,name``): they all live
  in common_mp.
- The GLB is Y-up with the muzzle toward +X, in game units (inches). Vertex
  positions are already in that frame. The tags hang under ``tag_weapon``,
  whose -90 degree turn about X is the game's Z-up turned into glTF's Y-up.
- A gun's picture is its ``worldModel``. A grenade's ``worldModel`` is the
  scavenger bag, so equipment uses ``projectileModel``; the Trophy's folded
  model is the wrong shape and its deployed one is used instead.
- Equipment is not built on gun axes: it is viewed along its thinnest extent,
  and the flashbang and concussion then read upside down.
- An attachment names its own ``worldModels``. Which weapon tag it mounts on
  is inferred from the names (``silencer`` on ``tag_silencer``), not read from
  the engine, and was checked by eye on a render -- it is a picture, not a
  claim about how the game attaches anything.

The AK-74u, the Intervention, and the CheyTac scope live in Plutonium's own
``plutonium_common_mp.ff`` zone; Weapon Lab unmasks and rewraps that zone via
:mod:`zonepeek` so OAT exports their models right alongside ``common_mp.ff``.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import shutil
import struct
import subprocess
import sys
import threading
import time
from array import array
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..oat import OatError, _no_window, find_unlinker

#: Bump when the processed mesh changes shape or the set of weapons drawn
#: changes; the cache key carries it.
FORMAT = 6
#: The detail level kept. LOD0 is what a player sees up close; the scope is
#: a few hundred pixels wide, and LOD0's edges are what make it read as a gun.
LOD = 0

#: Lethal and tactical equipment worth drawing. Everything else in the
#: equipment group (airdrop markers, killstreak laptops, the briefcase) gets
#: the placeholder.
EQUIPMENT = frozenset({
    "frag_grenade_mp", "semtex_mp", "throwingknife_mp", "bouncingbetty_mp",
    "claymore_mp", "c4_mp", "flash_grenade_mp", "concussion_grenade_mp",
    "smoke_grenade_mp", "emp_grenade_mp", "scrambler_mp", "portable_radar_mp",
    "trophy_mp",
})
#: The folded Trophy is a transport pose far bigger than the deployed one.
MODEL_OVERRIDE = {"trophy_mp": "mp_trophy_system"}
#: Viewed along their thinnest axis these two stand on their fuze caps.
HALF_TURN = frozenset({"flash_grenade_mp", "concussion_grenade_mp"})
#: The models are built for first person, which sees a gun from its left, and
#: that side is the detailed one. A GLB is X forward and Y up with the gun's
#: right side toward +Z: all 28 meshes whose tag_brass is off the centreline
#: have it there. And 58 of the 72 weapon_ meshes have more triangles facing
#: -Z (the SA80 has 448 vs 287 triangles). So the view turns half round
#: about the vertical and the muzzle points left. Equipment turns too (the
#: Bouncing Betty then shows its top, 232 triangles to 70), bar these: the
#: riot shield already shows the side its player sees, the back with its
#: handle and brace (396 to 335); turned, it is a blank plate.
NEAR_SIDE = frozenset({"riotshield_mp"})

#: Attachment token -> the weapon tag its model hangs on, by name. Checked,
#: in order, as "the token is this or starts with it", so ``acogsmg`` finds
#: ``acog`` and ``silencer02`` finds ``silencer``.
ATTACH_TAGS: tuple[tuple[str, str], ...] = (
    ("acog", "tag_acog_2"), ("eotech", "tag_eotech"), ("reflex", "tag_red_dot"),
    ("thermal", "tag_thermal_scope"), ("hamrhybrid", "tag_hamr_hybrid"),
    ("hybrid", "tag_hamr_hybrid"), ("silencer", "tag_silencer"),
    ("gp25", "tag_gp25"), ("m320", "tag_m320"), ("shotgun", "tag_shotgun"),
    ("heartbeat", "tag_heartbeat"), ("cheytacscope", "tag_cheytac_scope"),
)
#: Two faces meeting flatter than this are one surface: the diagonal of a
#: split quad, never an outline, so the edge is not sent at all.
COPLANAR = math.cos(math.radians(1.5))


def attachment_tag(token: str) -> str | None:
    for stem, tag in ATTACH_TAGS:
        if token == stem or token.startswith(stem):
            return tag
    return None


def drawable(name: str, master: Mapping[str, Any]) -> bool:
    """A gun or a piece of lethal or tactical equipment: what gets a picture.

    By the weapon's own fields, not its sidebar group: a gun no multiplayer
    menu offers is filed under "notmp" there, and is still a gun here.
    """
    from .adapter import GUN_CATEGORIES, _categorise
    return name in EQUIPMENT or _categorise(name, master) in GUN_CATEGORIES


def weapon_model(name: str, master: Mapping[str, Any]) -> str | None:
    """The model a weapon is drawn from, or None for the placeholder."""
    if not drawable(name, master):
        return None
    if name in MODEL_OVERRIDE:
        return MODEL_OVERRIDE[name]
    if name in EQUIPMENT:
        return str(master.get("projectileModel") or master.get("worldModel") or "") or None
    return str(master.get("worldModel") or "") or None


def attachment_model(data: Mapping[str, Any]) -> str | None:
    """The first world model an attachment names (one per camo, all alike)."""
    for m in data.get("worldModels") or ():
        if m:
            return str(m)
    return None


def weapon_viewmodel(name: str, master: Mapping[str, Any]) -> str | None:
    """The first-person ``gunModel`` (``viewmodel_*``) for down-the-sights preview."""
    if not drawable(name, master) or name in EQUIPMENT:
        return None
    return str(master.get("gunModel") or "") or None


def attachment_viewmodel(data: Mapping[str, Any]) -> str | None:
    """The first-person viewmodel an attachment names (falls back to worldModels)."""
    for key in ("viewModels", "worldModels"):
        for m in data.get(key) or ():
            if m:
                return str(m)
    return None


# -- reading a GLB ----------------------------------------------------------------

_COMPONENT = {5126: ("f", 4), 5125: ("I", 4), 5123: ("H", 2), 5121: ("B", 1)}
_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _read_glb(path: Path) -> tuple[dict[str, Any], bytes]:
    b = path.read_bytes()
    if b[:4] != b"glTF":
        raise ValueError(f"{path.name} is not a GLB")
    jlen = struct.unpack_from("<I", b, 12)[0]
    doc = json.loads(b[20:20 + jlen])
    off = 20 + jlen
    blen = struct.unpack_from("<I", b, off)[0]
    return doc, b[off + 8:off + 8 + blen]


def _accessor(doc: Mapping[str, Any], binary: bytes, i: int) -> list[tuple]:
    a = doc["accessors"][i]
    view = doc["bufferViews"][a["bufferView"]]
    base = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    n = _WIDTH[a["type"]]
    fmt, size = _COMPONENT[a["componentType"]]
    stride = view.get("byteStride", n * size)
    unpack = struct.Struct("<" + fmt * n).unpack_from
    return [unpack(binary, base + k * stride) for k in range(a["count"])]


def _mat_trs(node: Mapping[str, Any]) -> list[list[float]]:
    """A glTF node's local matrix (4x4, row-major)."""
    if "matrix" in node:
        m = node["matrix"]  # column-major
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    tx, ty, tz = node.get("translation", (0.0, 0.0, 0.0))
    qx, qy, qz, qw = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    sx, sy, sz = node.get("scale", (1.0, 1.0, 1.0))
    r = [[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
         [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
         [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]]
    return [[r[0][0] * sx, r[0][1] * sy, r[0][2] * sz, tx],
            [r[1][0] * sx, r[1][1] * sy, r[1][2] * sz, ty],
            [r[2][0] * sx, r[2][1] * sy, r[2][2] * sz, tz],
            [0.0, 0.0, 0.0, 1.0]]


def _mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _node_worlds(doc: Mapping[str, Any]) -> dict[int, list[list[float]]]:
    ident = [[float(i == j) for j in range(4)] for i in range(4)]
    nodes = doc.get("nodes", [])
    out: dict[int, list[list[float]]] = {}

    def walk(i: int, parent: list[list[float]]) -> None:
        m = _mul(parent, _mat_trs(nodes[i]))
        out[i] = m
        for c in nodes[i].get("children", ()):
            walk(c, m)
    roots = [n for s in doc.get("scenes", []) for n in s.get("nodes", [])] or list(range(len(nodes)))
    for r in roots:
        walk(r, ident)
    return out


#: Bone names toggled when an optic/scope is mounted on a weapon.
#: ``tag_sight_on`` holds the iron sights / carry handle (shown on bare irons,
#: hidden when an optic is mounted); ``tag_sight_off`` (folded-down iron sights)
#: and ``tag_rail`` (optic rail mount) are hidden on bare irons and shown when
#: an optic is mounted.
_SIGHT_ON_BONES = frozenset({"tag_sight_on"})
_SIGHT_OFF_BONES = frozenset({"tag_sight_off", "tag_rail"})


def _joint_groups(doc: Mapping[str, Any]) -> list[int]:
    """Per-joint visibility group for skins[0]: 0=body, 1=sight_on, 2=sight_off/rail."""
    skins = doc.get("skins") or []
    if not skins:
        return []
    nodes = doc.get("nodes") or []
    parent_of: dict[int, int] = {}
    for ni, nd in enumerate(nodes):
        for ch in nd.get("children", ()):
            parent_of[ch] = ni
    out: list[int] = []
    for ni in skins[0].get("joints") or ():
        grp = 0
        cur: int | None = ni
        while cur is not None:
            nm = nodes[cur].get("name", "") if 0 <= cur < len(nodes) else ""
            if nm in _SIGHT_ON_BONES:
                grp = 1
                break
            if nm in _SIGHT_OFF_BONES:
                grp = 2
                break
            cur = parent_of.get(cur)
        out.append(grp)
    return out


def process_model(path: Path) -> dict[str, Any]:
    """One GLB -> welded vertices, triangles, outline edges and tag mounts."""
    doc, binary = _read_glb(path)
    j_groups = _joint_groups(doc)
    has_sight_groups = any(g != 0 for g in j_groups)
    key_of: dict[tuple[int, int, int, int], int] = {}
    pos: list[tuple[float, float, float]] = []
    vert_group: list[int] = []
    tris_by_group: list[list[tuple[int, int, int]]] = [[], [], []]
    next_base_by_acc: dict[int, int] = {}
    for mesh in doc.get("meshes", []):
        for prim in mesh.get("primitives", []):
            attrs = prim.get("attributes", {})
            if prim.get("mode", 4) != 4 or "POSITION" not in attrs:
                continue
            pos_acc = attrs["POSITION"]
            p = _accessor(doc, binary, pos_acc)
            # Determine each vertex's sight-toggle group (0=body, 1=sight_on, 2=sight_off/rail).
            p_groups: list[int] | None = None
            if has_sight_groups and "JOINTS_0" in attrs and "WEIGHTS_0" in attrs:
                js = _accessor(doc, binary, attrs["JOINTS_0"])
                ws = _accessor(doc, binary, attrs["WEIGHTS_0"])
                n_j = len(j_groups)
                p_groups = []
                for jv, wv in zip(js, ws):
                    bi = 0
                    bw = wv[0]
                    for k in (1, 2, 3):
                        if wv[k] > bw:
                            bw = wv[k]
                            bi = k
                    ji = jv[bi] if bw > 0 else -1
                    p_groups.append(j_groups[ji] if 0 <= ji < n_j else 0)
            # Weld on (position, group): the export splits vertices wherever a normal or
            # a UV seam differs, and keeping groups distinct prevents crease edges from
            # welding across removable sight / rail seams.
            remap = []
            for vi, v in enumerate(p):
                g = p_groups[vi] if p_groups is not None else 0
                k = (round(v[0] * 1000), round(v[1] * 1000), round(v[2] * 1000), g)
                j = key_of.get(k)
                if j is None:
                    j = key_of[k] = len(pos)
                    pos.append((v[0], v[1], v[2]))
                    vert_group.append(g)
                remap.append(j)
            idx = ([t[0] for t in _accessor(doc, binary, prim["indices"])]
                   if "indices" in prim else list(range(len(p))))
            if idx:
                lo, hi = min(idx), max(idx)
                next_base = next_base_by_acc.get(pos_acc, 0)
                if hi >= len(remap) and lo > next_base:
                    shift = lo - next_base
                    if hi - shift < len(remap):
                        idx = [v - shift for v in idx]
                        hi -= shift
                if hi < len(remap):
                    next_base_by_acc[pos_acc] = max(next_base, hi + 1)
            n_remap = len(remap)
            for k in range(0, len(idx) - 2, 3):
                ia, ib, ic = idx[k], idx[k + 1], idx[k + 2]
                if not (0 <= ia < n_remap and 0 <= ib < n_remap and 0 <= ic < n_remap):
                    continue
                a, b, c = remap[ia], remap[ib], remap[ic]
                if a != b and b != c and a != c:
                    ga, gb, gc = vert_group[a], vert_group[b], vert_group[c]
                    tg = 1 if (ga == 1 or gb == 1 or gc == 1) else (2 if (ga == 2 or gb == 2 or gc == 2) else 0)
                    tris_by_group[tg].append((a, b, c))
    tris = tris_by_group[0] + tris_by_group[1] + tris_by_group[2]
    if not tris:
        raise ValueError(f"{path.name} has no triangles")

    edges = array("I")
    edge_normals = array("f")
    edge_group_counts: list[int] = []
    for g_tris in tris_by_group:
        normals = []
        for a, b, c in g_tris:
            pa, pb, pc = pos[a], pos[b], pos[c]
            ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
            vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            normals.append((nx / ln, ny / ln, nz / ln))
        faces_of: dict[tuple[int, int], list[int]] = {}
        for f, (a, b, c) in enumerate(g_tris):
            for e in ((a, b), (b, c), (c, a)):
                faces_of.setdefault((min(e), max(e)), []).append(f)
        g_edges = 0
        for (i, j), fs in faces_of.items():
            n1 = normals[fs[0]]
            if len(fs) == 2:
                n2 = normals[fs[1]]
                if n1[0] * n2[0] + n1[1] * n2[1] + n1[2] * n2[2] > COPLANAR:
                    continue
            else:
                # An open edge, or three faces on one edge: always drawn. The
                # shader draws an edge whose two normals disagree in sign.
                n2 = (-n1[0], -n1[1], -n1[2])
            edges.extend((i, j))
            edge_normals.extend(n1 + n2)
            g_edges += 1
        edge_group_counts.append(g_edges)

    # Tags as mount matrices: the tag's world transform, with the Z-up -> Y-up
    # turn that tag_weapon carries undone, so an attachment's own (already
    # Y-up) vertices go straight through it.
    worlds = _node_worlds(doc)
    names = {i: n.get("name", "") for i, n in enumerate(doc.get("nodes", []))}
    undo = [[float(i == j) for j in range(4)] for i in range(4)]
    for i, nm in names.items():
        if nm == "tag_weapon" and i in worlds:
            r = [[worlds[i][a][b] for b in range(3)] for a in range(3)]
            undo = [[r[b][a] for b in range(3)] + [0.0] for a in range(3)] + [[0.0, 0.0, 0.0, 1.0]]
    tags = {}
    for i, nm in names.items():
        if nm.startswith("tag_") and nm != "tag_weapon" and i in worlds:
            m = _mul(worlds[i], undo)
            tags[nm] = [round(m[r][c], 5) for r in range(3) for c in range(4)]

    # Compute bounds from bare-weapon vertices (body + sight_on) so hidden
    # sight_off / rail geometry does not skew framing or sight heights.
    base_pos = [v for v, g in zip(pos, vert_group) if g != 2] or pos
    xs, ys, zs = zip(*base_pos)
    small = len(pos) < 65536
    out: dict[str, Any] = {
        "format": FORMAT,
        "name": path.stem.rsplit("_lod", 1)[0],
        "tris": len(tris),
        "bounds": [round(min(xs), 4), round(min(ys), 4), round(min(zs), 4),
                   round(max(xs), 4), round(max(ys), 4), round(max(zs), 4)],
        "pos": _b64(array("f", [c for v in pos for c in v])),
        "idx": _b64(array("H" if small else "I", [i for t in tris for i in t])),
        "idxType": "u16" if small else "u32",
        "edges": _b64(array("H" if small else "I", edges)),
        "edgeNormals": _b64(edge_normals),
        "edgeCount": len(edges) // 2,
        "tags": tags,
    }
    if tris_by_group[1] or tris_by_group[2]:
        out["groups"] = {
            "tris": [len(tris_by_group[0]), len(tris_by_group[1]), len(tris_by_group[2])],
            "edges": edge_group_counts,
        }
    return out


def _quat_to_euler_deg(qx: int, qy: int, qz: int) -> tuple[float, float, float]:
    """Signed 16-bit quaternion (x, y, z) -> CoD Z-up (roll, pitch, yaw) in degrees."""
    x, y, z = qx / 32767.0, qy / 32767.0, qz / 32767.0
    w = math.sqrt(max(0.0, 1.0 - x * x - y * y - z * z))
    roll = math.degrees(math.atan2(2.0 * (w * x + y * z), 1.0 - 2.0 * (x * x + y * y)))
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, 2.0 * (w * y - z * x)))))
    yaw = math.degrees(math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z)))
    return roll, pitch, yaw


def _interp_track(keys: list[tuple[int, tuple[float, float, float]]], nf: int) -> list[tuple[float, float, float]]:
    """Expand sparse (frame, (a, b, c)) keyframes into dense per-frame tuples."""
    if not keys:
        return [(0.0, 0.0, 0.0)] * nf
    if len(keys) == 1:
        return [keys[0][1]] * nf
    out: list[tuple[float, float, float]] = []
    ki = 0
    last = len(keys) - 1
    for f in range(nf):
        while ki < last and keys[ki + 1][0] <= f:
            ki += 1
        f0, v0 = keys[ki]
        if ki == last or f <= f0:
            out.append(v0)
        else:
            f1, v1 = keys[ki + 1]
            u = (f - f0) / max(1, f1 - f0)
            out.append((v0[0] + (v1[0] - v0[0]) * u,
                        v0[1] + (v1[1] - v0[1]) * u,
                        v0[2] + (v1[2] - v0[2]) * u))
    return out


def parse_fire_anim(path: Path) -> dict[str, Any] | None:
    """Parse an OAT XANIM_BIN v17 file and return tag_weapon's per-frame recoil delta.

    Returns ``{"fps": int, "frames": [[tx, ty_up, tz_right, upDeg, rightDeg, rollDeg], ...]}``
    in GLB Y-up gun space relative to frame 0, or ``None`` if tag_weapon is static
    or the file is not a supported v17 XAnim.
    """
    try:
        b = path.read_bytes()
        if len(b) < 20:
            return None
        ver, nf, nb = struct.unpack_from("<HHH", b, 0)
        if ver != 17 or nf < 2 or nb < 1 or nb > 512:
            return None
        fps = struct.unpack_from("<H", b, 8)[0] or 30
        msz = (nb + 7) // 8
        m2 = b[10 + msz:10 + 2 * msz]  # 2D Z-rotation bitmask (int16 qz = 2 bytes/key)
        off = 10 + 2 * msz
        bones: list[str] = []
        for _ in range(nb):
            end = b.index(b"\x00", off)
            bones.append(b[off:end].decode("ascii", errors="replace"))
            off = end + 1
        if "tag_weapon" not in bones:
            return None
        cur = off
        idx_sz = 1 if nf <= 255 else 2
        tw_rots: list[tuple[int, tuple[float, float, float]]] = []
        tw_poss: list[tuple[int, tuple[float, float, float]]] = []
        for bi, nm in enumerate(bones):
            is_2d = bool((m2[bi // 8] >> (bi % 8)) & 1)
            rc = struct.unpack_from("<H", b, cur)[0]
            cur += 2
            rots: list[tuple[int, tuple[float, float, float]]] = []
            if rc > 0:
                if rc == 1:
                    rframes = [0]
                elif rc == nf:
                    rframes = list(range(nf))
                else:
                    rframes = (list(b[cur:cur + rc]) if idx_sz == 1
                               else list(struct.unpack_from(f"<{rc}H", b, cur)))
                    cur += rc * idx_sz
                for fr in rframes:
                    if is_2d:
                        qz = struct.unpack_from("<h", b, cur)[0]
                        cur += 2
                        if nm == "tag_weapon":
                            rots.append((fr, _quat_to_euler_deg(0, 0, qz)))
                    else:
                        qx, qy, qz = struct.unpack_from("<3h", b, cur)
                        cur += 6
                        if nm == "tag_weapon":
                            rots.append((fr, _quat_to_euler_deg(qx, qy, qz)))
            pc = struct.unpack_from("<H", b, cur)[0]
            cur += 2
            poss: list[tuple[int, tuple[float, float, float]]] = []
            if pc == 1:
                xyz = struct.unpack_from("<3f", b, cur)
                cur += 12
                if nm == "tag_weapon":
                    poss.append((0, xyz))
            elif pc > 1:
                if pc == nf:
                    pframes = list(range(nf))
                else:
                    pframes = (list(b[cur:cur + pc]) if idx_sz == 1
                               else list(struct.unpack_from(f"<{pc}H", b, cur)))
                    cur += pc * idx_sz
                qt = b[cur]
                cur += 1
                mins = struct.unpack_from("<3f", b, cur)
                cur += 12
                scale = struct.unpack_from("<3f", b, cur)
                cur += 12
                denom = 255.0 if qt == 1 else 65535.0
                for fr in pframes:
                    if qt == 1:
                        qx, qy, qz = struct.unpack_from("<3B", b, cur)
                        cur += 3
                    else:
                        qx, qy, qz = struct.unpack_from("<3H", b, cur)
                        cur += 6
                    if nm == "tag_weapon":
                        poss.append((fr, (
                            mins[0] + (qx / denom) * scale[0],
                            mins[1] + (qy / denom) * scale[1],
                            mins[2] + (qz / denom) * scale[2],
                        )))
            if nm == "tag_weapon":
                tw_rots = rots
                tw_poss = poss
                break
        if len(tw_rots) <= 1 and len(tw_poss) <= 1:
            return None
        d_rots = _interp_track(tw_rots, nf)
        d_poss = _interp_track(tw_poss, nf)
        r0 = d_rots[0]
        p0 = d_poss[0]
        frames: list[list[float]] = []
        peak = 0.0
        for (rx, ry, rz), (px, py, pz) in zip(d_rots, d_poss):
            # CoD Z-up (+X fwd, +Y left, +Z up) -> GLB Y-up (+X fwd, +Y up, +Z right)
            tx = round(px - p0[0], 3)
            ty = round(pz - p0[2], 3)
            tz = round(-(py - p0[1]), 3)
            up_deg = round(-(ry - r0[1]), 2)
            right_deg = round(-(rz - r0[2]), 2)
            roll_deg = round(rx - r0[0], 2)
            peak = max(peak, abs(tx), abs(ty), abs(tz), abs(up_deg), abs(right_deg), abs(roll_deg))
            frames.append([tx, ty, tz, up_deg, right_deg, roll_deg])
        if peak < 0.01:
            return None
        return {"fps": int(fps), "frames": frames}
    except Exception:
        return None


def _b64(a: array) -> str:
    if sys.byteorder != "little":
        a = array(a.typecode, a)
        a.byteswap()
    return base64.b64encode(a.tobytes()).decode("ascii")


def view_basis(name: str, master: Mapping[str, Any], bounds: list[float]) -> list[float]:
    """Row-major 3x3 turning a model into the scope's side view (X across, Y up).

    Guns are built on it already. Equipment is looked at along its thinnest
    extent, keeping Y up whenever Y is not the thin one. Then all but
    NEAR_SIDE turn half round about the vertical, to their detailed side.
    """
    from .adapter import _categorise
    if name not in EQUIPMENT and _categorise(name, master) != "riot":
        m = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    else:
        ext = [bounds[3 + k] - bounds[k] for k in range(3)]
        thin = ext.index(min(ext))
        across, up = {0: (2, 1), 1: (0, 2), 2: (0, 1)}[thin]
        m = [0.0] * 9
        m[0 * 3 + across] = 1.0
        m[1 * 3 + up] = 1.0
        # The third row points at the viewer; keep the basis right-handed.
        ax, uy = [0.0] * 3, [0.0] * 3
        ax[across], uy[up] = 1.0, 1.0
        cz = [ax[1] * uy[2] - ax[2] * uy[1], ax[2] * uy[0] - ax[0] * uy[2], ax[0] * uy[1] - ax[1] * uy[0]]
        m[6:9] = cz
    if name in HALF_TURN:
        m = [-m[0], -m[1], -m[2], -m[3], -m[4], -m[5], m[6], m[7], m[8]]
    if name not in NEAR_SIDE:
        m = [-m[0], -m[1], -m[2], m[3], m[4], m[5], -m[6], -m[7], -m[8]]
    return m


# -- the library: extraction state and the processed models on disk ------------

class ModelLibrary:
    """Extracted, processed weapon models for one game's stock zone.

    One per App. Extraction runs on a background thread; every call here is
    safe from request threads.
    """

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = Path(cache_dir)
        self.root = self.cache_dir / "models"
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = {"state": "idle", "message": "", "done": 0, "total": 0}
        self._memo: dict[str, dict[str, Any]] = {}
        self._fire_anims: dict[str, dict[str, Any]] | None = None

    # -- keys ------------------------------------------------------------------

    @staticmethod
    def key_for(zone: Path, unlinker: Path, extra_zones: Iterable[Path] = ()) -> str:
        parts = []
        for p in (zone, unlinker, *extra_zones):
            st = p.stat()
            parts.append(f"{p.name}:{st.st_size}:{st.st_mtime_ns}")
        parts.append(f"format{FORMAT}:lod{LOD}")
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]

    def index(self) -> dict[str, Any]:
        try:
            return json.loads((self.root / "index.json").read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def is_current(self, key: str) -> bool:
        return self.index().get("key") == key

    # -- reading ---------------------------------------------------------------

    def model(self, name: str) -> dict[str, Any] | None:
        if not name or "/" in name or "\\" in name or name.startswith("."):
            return None
        with self._lock:
            hit = self._memo.get(name)
        if hit is not None:
            return hit
        f = self.root / (name + ".json")
        try:
            data = json.loads(f.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        with self._lock:
            self._memo[name] = data
        return data

    def fire_anim(self, name: str | None) -> dict[str, Any] | None:
        if not name:
            return None
        key = str(name).strip().lower()
        if not key:
            return None
        with self._lock:
            cache = self._fire_anims
        if cache is None:
            try:
                cache = json.loads((self.root / "fire_anims.json").read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                cache = {}
            with self._lock:
                self._fire_anims = cache
        return cache.get(key)

    def status(self) -> dict[str, Any]:
        with self._lock:
            out = dict(self._state)
        idx = self.index()
        out["models"] = len(idx.get("models", []))
        out["cachedKey"] = idx.get("key")
        return out

    # -- extracting ------------------------------------------------------------

    def start(self, zone: Path, wanted: Callable[[], Iterable[str]], *,
              extra_zones: Iterable[Path] = (),
              unlinker: Path | None = None, retry: bool = False) -> bool:
        """Begin extracting unless it is running or already current. True if running.

        ``wanted`` is called here, on the caller's thread, so the background
        job touches nothing but files. A failed extraction is not started
        again on its own -- every scope would otherwise relaunch it on every
        weapon -- until the inputs change or ``retry`` asks.
        """
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
        exe = unlinker or find_unlinker()
        extras = tuple(p for p in extra_zones if p and Path(p).is_file())
        key = self.key_for(zone, exe, extras)
        if self.is_current(key):
            return False
        with self._lock:
            if self._state.get("state") == "error" and self._state.get("key") == key and not retry:
                return False
        names = set(wanted())
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._state = {"state": "extracting", "message": "Reading the game's models…",
                           "done": 0, "total": 0, "started": time.time(), "key": key}
            self._thread = threading.Thread(
                target=self._run, args=(zone, exe, key, names, extras), name="weapon-models", daemon=True)
            self._thread.start()
        return True

    def _set(self, **kw: Any) -> None:
        with self._lock:
            self._state.update(kw)

    def _run(self, zone: Path, exe: Path, key: str, wanted: set[str],
             extra_zones: tuple[Path, ...] = ()) -> None:
        try:
            self.extract(zone, exe, key, wanted, extra_zones=extra_zones)
            self._set(state="ready", message="")
        except Exception as exc:          # noqa: BLE001 - reported to the scope, never raised
            self._set(state="error", message=f"{type(exc).__name__}: {exc}")

    def extract(self, zone: Path, exe: Path, key: str, wanted: set[str],
                progress: Callable[[str], None] | None = None, *,
                extra_zones: Iterable[Path] = ()) -> dict[str, Any]:
        """Export, keep what is wanted, process it, swap it in whole."""
        say = progress or (lambda m: self._set(message=m))
        export = self.cache_dir / "models.export"
        fresh = self.cache_dir / "models.fresh"
        stale = self.cache_dir / "models.stale"
        for d in (export, fresh, stale):
            if d.exists():
                shutil.rmtree(d)
        say("Exporting models and fire animations from " + zone.name + "…")
        t0 = time.time()
        cmd = [str(exe), "--output-folder", str(export), "--include-assets", "xmodel,xanim",
               "--model-format", "GLB", str(zone)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900,
                                  creationflags=_no_window())
        except subprocess.TimeoutExpired as e:
            raise OatError(f"Unlinker timed out exporting models from {zone.name}") from e
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-6:]
            raise OatError(f"Unlinker failed on {zone.name} (exit {proc.returncode}): " + " | ".join(tail))
        exported = {f.name[: -len(f"_lod{LOD}.glb")]: f
                    for f in export.rglob(f"*_lod{LOD}.glb")}
        xanims: dict[str, Path] = {}
        for f in export.rglob("viewmodel_*fire*"):
            if f.is_file() and "." not in f.name:
                xanims.setdefault(f.name.lower(), f)
        # Also pull any still-missing wanted models (e.g. Plutonium's AK-74u,
        # Intervention, and CheyTac scope) and their fire anims from extra zones.
        for extra_idx, extra_zone in enumerate(extra_zones):
            if not (wanted - set(exported)):
                break
            extra_out = export / f"extra_{extra_idx}"
            say("Exporting models from " + extra_zone.name + "…")
            try:
                eproc = subprocess.run(
                    [str(exe), "--output-folder", str(extra_out), "--include-assets", "xmodel,xanim",
                     "--model-format", "GLB", str(extra_zone)],
                    capture_output=True, text=True, timeout=900, creationflags=_no_window(),
                )
                if eproc.returncode == 0:
                    for f in extra_out.rglob(f"*_lod{LOD}.glb"):
                        mname = f.name[: -len(f"_lod{LOD}.glb")]
                        exported.setdefault(mname, f)
                    for f in extra_out.rglob("viewmodel_*fire*"):
                        if f.is_file() and "." not in f.name:
                            xanims.setdefault(f.name.lower(), f)
            except (OSError, subprocess.TimeoutExpired):
                continue
        todo = sorted(wanted & set(exported))
        fresh.mkdir(parents=True)
        made, failed = [], {}
        for n, name in enumerate(todo, 1):
            self._set(done=n, total=len(todo))
            say(f"Drawing {name}")
            try:
                data = process_model(exported[name])
            except Exception as exc:      # noqa: BLE001 - one bad model is a placeholder
                failed[name] = f"{type(exc).__name__}: {exc}"
                continue
            (fresh / (name + ".json")).write_text(json.dumps(data, separators=(",", ":")), "utf-8")
            made.append(name)
        fire_anims: dict[str, dict[str, Any]] = {}
        for aname, apath in sorted(xanims.items()):
            parsed = parse_fire_anim(apath)
            if parsed is not None:
                fire_anims[aname] = parsed
        (fresh / "fire_anims.json").write_text(json.dumps(fire_anims, separators=(",", ":")), "utf-8")
        index = {
            "key": key, "format": FORMAT, "lod": LOD, "zone": zone.name,
            "exported": len(exported), "models": made, "fireAnims": len(fire_anims),
            "failed": failed,
            "missing": sorted(wanted - set(exported)),
            "seconds": round(time.time() - t0, 1),
        }
        (fresh / "index.json").write_text(json.dumps(index, indent=1), "utf-8")
        # Swapped in whole, so no reader sees half of one extraction.
        if self.root.exists():
            self.root.rename(stale)
        fresh.rename(self.root)
        shutil.rmtree(stale, ignore_errors=True)
        shutil.rmtree(export, ignore_errors=True)
        with self._lock:
            self._memo.clear()
            self._fire_anims = None
        return index


# -- the soldier beside the hipfire cone ------------------------------------------

#: Where a stock soldier is, in the order tried: a map's zone, a body and a
#: head. The ordinary soldiers are not in common_mp, which has only the
#: Juggernaut's full body; each map carries its own factions'. Listed with
#: ``Unlinker --list``; all three are base-game maps.
FIGURE_SOURCES = (
    ("mp_seatown.ff", "mp_body_sas_urban_assault", "head_sas_a"),
    ("mp_dome.ff", "mp_body_delta_elite_assault_aa", "head_delta_elite_a"),
    ("mp_bravo.ff", "mp_body_pmc_africa_assault_a", "head_pmc_africa_a"),
)


def _joint(path: Path, name: str) -> list[list[float]]:
    doc, _ = _read_glb(path)
    worlds = _node_worlds(doc)
    for i, n in enumerate(doc.get("nodes", [])):
        if n.get("name") == name and i in worlds:
            return worlds[i]
    raise ValueError(f"{path.name} has no joint {name}")


def _rigid_inverse(m: list[list[float]]) -> list[list[float]]:
    r = [[m[c][r] for c in range(3)] for r in range(3)]
    t = [-(r[i][0] * m[0][3] + r[i][1] * m[1][3] + r[i][2] * m[2][3]) for i in range(3)]
    return [r[i] + [t[i]] for i in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def compose_figure(body: Path, head: Path) -> dict[str, Any]:
    """A body with its head on, as one standing mesh in game units, Y up.

    The head is a model of its own with a small skeleton of its own, rooted
    at ``j_spine4`` at the origin, and its vertices sit in that joint's
    frame: it goes on through the body's ``j_spine4`` and the inverse of the
    head's. Put on through ``j_head`` instead, it floats a head above the
    neck. The SAS soldier stands 72.4 units tall with it on,
    against the 72 the charts' player box has always assumed. The bind pose
    stands with the arms about 45 degrees down; the soldier faces +X.

    Positions and triangles only: the client prints it in halftone and never
    outlines it, so no edges are kept.
    """
    fit = _mul(_joint(body, "j_spine4"), _rigid_inverse(_joint(head, "j_spine4")))
    pos: list[float] = []
    tris: list[int] = []
    for path, m in ((body, None), (head, fit)):
        data = process_model(path)
        p = array("f")
        p.frombytes(base64.b64decode(data["pos"]))
        ix = array("H" if data["idxType"] == "u16" else "I")
        ix.frombytes(base64.b64decode(data["idx"]))
        base = len(pos) // 3
        for i in range(0, len(p), 3):
            x, y, z = p[i], p[i + 1], p[i + 2]
            if m is not None:
                x, y, z = (m[r][0] * x + m[r][1] * y + m[r][2] * z + m[r][3] for r in range(3))
            pos.extend((x, y, z))
        tris.extend(base + i for i in ix)
    xs, ys, zs = pos[0::3], pos[1::3], pos[2::3]
    small = len(pos) // 3 < 65536
    return {
        "format": FORMAT,
        "name": body.stem.rsplit("_lod", 1)[0],
        "head": head.stem.rsplit("_lod", 1)[0],
        "tris": len(tris) // 3,
        "bounds": [round(min(xs), 3), round(min(ys), 3), round(min(zs), 3),
                   round(max(xs), 3), round(max(ys), 3), round(max(zs), 3)],
        "height": round(max(ys) - min(ys), 3),
        "facing": "+x",
        "pos": _b64(array("f", pos)),
        "idx": _b64(array("H" if small else "I", tris)),
        "idxType": "u16" if small else "u32",
    }


class FigureLibrary:
    """The soldier the hipfire charts measure against, per machine.

    Extracted once from the first map zone in :data:`FIGURE_SOURCES` this
    install has, on a background thread (about 5 s and 60 MB of export,
    thrown away), and cached beside the weapon models, keyed to that zone
    file. The same rule as the weapons: only a stylised print leaves this
    machine's copy of the game.
    """

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = Path(cache_dir)
        self.path = self.cache_dir / "figure.json"
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = {"state": "idle"}
        self._memo: dict[str, Any] | None = None

    def _cached(self) -> dict[str, Any]:
        with self._lock:
            if self._memo is not None:
                return self._memo
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        with self._lock:
            self._memo = data
        return data

    def get(self, zone_dir: Path, *, unlinker: Path | None = None, retry: bool = False) -> dict[str, Any]:
        """The soldier, or where getting him stands ("extracting", "none", "error")."""
        source = next(((zone_dir / z, b, h) for z, b, h in FIGURE_SOURCES if (zone_dir / z).exists()), None)
        if source is None:
            return {"state": "none", "reason": "None of the maps a soldier is read from is installed."}
        zone, body, head = source
        exe = unlinker or find_unlinker()
        key = ModelLibrary.key_for(zone, exe) + ":figure"
        cached = self._cached()
        if cached.get("key") == key:
            return {"state": "ready", "figure": cached["figure"]}
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return {"state": "extracting"}
            if self._state.get("state") == "error" and self._state.get("key") == key and not retry:
                return dict(self._state)
            self._state = {"state": "extracting", "key": key}
            self._thread = threading.Thread(target=self._run, args=(zone, exe, key, body, head),
                                            name="figure-model", daemon=True)
            self._thread.start()
        return {"state": "extracting"}

    def _run(self, zone: Path, exe: Path, key: str, body: str, head: str) -> None:
        export = self.cache_dir / "figure.export"
        try:
            shutil.rmtree(export, ignore_errors=True)
            cmd = [str(exe), "--output-folder", str(export), "--include-assets", "xmodel",
                   "--model-format", "GLB", str(zone)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                                  creationflags=_no_window())
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-4:]
                raise OatError(f"Unlinker failed on {zone.name} (exit {proc.returncode}): " + " | ".join(tail))
            glb = {f.name: f for f in export.rglob(f"*_lod{LOD}.glb")}
            b, h = glb.get(f"{body}_lod{LOD}.glb"), glb.get(f"{head}_lod{LOD}.glb")
            if b is None or h is None:
                raise OatError(f"{zone.name} has no {body if b is None else head}")
            figure = compose_figure(b, h)
            tmp = self.path.with_suffix(".fresh")
            tmp.write_text(json.dumps({"key": key, "zone": zone.name, "figure": figure},
                                      separators=(",", ":")), "utf-8")
            tmp.replace(self.path)
            with self._lock:
                self._memo = None
                self._state = {"state": "ready", "key": key}
        except Exception as exc:          # noqa: BLE001 - reported to the chart, never raised
            with self._lock:
                self._state = {"state": "error", "key": key, "message": f"{type(exc).__name__}: {exc}"}
        finally:
            shutil.rmtree(export, ignore_errors=True)


# -- what the scope asks for -------------------------------------------------------

def wanted_models(weapons: Mapping[str, Any], attachments: Mapping[str, Mapping[str, Any]]) -> set[str]:
    out: set[str] = set()
    for w in weapons.values():
        m = weapon_model(w.name, w.master)
        if m:
            out.add(m)
        vm = weapon_viewmodel(w.name, w.master)
        if vm:
            out.add(vm)
    for data in attachments.values():
        m = attachment_model(data)
        if m:
            out.add(m)
        vm = attachment_viewmodel(data)
        if vm:
            out.add(vm)
    return out


def plan(weapon: Any, attachments: Mapping[str, Mapping[str, Any]],
         library: ModelLibrary) -> dict[str, Any]:
    """Everything a scope needs to draw one weapon, bar the attachments' meshes."""
    if not drawable(weapon.name, weapon.master):
        return {"state": "none", "weapon": weapon.name,
                "reason": "Weapon Lab only draws guns and lethal or tactical equipment."}
    model = weapon_model(weapon.name, weapon.master)
    if not model:
        return {"state": "none", "weapon": weapon.name,
                "reason": "Its model is in Plutonium's own zone, which OpenAssetTools cannot open."}
    mesh = library.model(model)
    if mesh is None:
        missing = model in library.index().get("missing", [])
        return {"state": "none", "weapon": weapon.name, "model": model,
                "reason": (f"{model} is not in common_mp; Plutonium adds this weapon in its own zone."
                           if missing else f"{model} could not be read.")}
    mounts = {}
    for token in weapon.attachments:
        data = attachments.get(token)
        tag = attachment_tag(token)
        am = attachment_model(data) if data else None
        if am and tag and tag in mesh.get("tags", {}) and library.model(am) is not None:
            mounts[token] = {"model": am, "tag": tag}
    vm_name = weapon_viewmodel(weapon.name, weapon.master)
    vm_mesh = library.model(vm_name) if vm_name else None
    vm_mounts = {}
    if vm_mesh is not None:
        for token in weapon.attachments:
            data = attachments.get(token)
            tag = attachment_tag(token)
            am = attachment_viewmodel(data) if data else None
            if am and tag and tag in vm_mesh.get("tags", {}) and library.model(am) is not None:
                vm_mounts[token] = {"model": am, "tag": tag}
    raw_ads = weapon.master.get("adsFireAnim")
    raw_hip = weapon.master.get("fireAnim")
    ads_anim = library.fire_anim(raw_ads) if raw_ads else None
    hip_anim = library.fire_anim(raw_hip) if raw_hip else None
    return {
        "state": "ready", "weapon": weapon.name, "display": weapon.display, "model": model,
        "basis": view_basis(weapon.name, weapon.master, mesh["bounds"]),
        "mesh": mesh, "attachments": mounts,
        "viewModel": vm_name if vm_mesh is not None else None,
        "viewMesh": vm_mesh, "viewAttachments": vm_mounts,
        "adsFireAnim": ads_anim, "hipFireAnim": hip_anim,
        "adsFireAnimName": str(raw_ads or "").strip().lower() or None,
        "hipFireAnimName": str(raw_hip or "").strip().lower() or None,
    }


# -- command line ------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Extract and process weapon models for the scopes.")
    ap.add_argument("--workspace", default=str(Path(__file__).resolve().parents[3] / "workspace"))
    ap.add_argument("--extract", action="store_true", help="export and process now, in the foreground")
    ap.add_argument("--weapon", help="print the drawing plan for one weapon (e.g. iw5_ak47_mp)")
    args = ap.parse_args(argv)
    from ...app import App
    # No mod is opened here, so the crash journal is never touched.
    app = App(args.workspace)
    a = app.adapter("iw5")
    lib = ModelLibrary(a.cache_dir)
    if args.extract:
        zone = next(z for z in a.source_files() if z.name == "common_mp.ff")
        wrapped_pluto = a._wrapped_plutonium_common()
        extras = (wrapped_pluto,) if wrapped_pluto is not None else ()
        weapons = app.import_stock("iw5")
        exe = find_unlinker()
        idx = lib.extract(zone, exe, ModelLibrary.key_for(zone, exe, extras),
                          wanted_models(weapons, a._attachments()),
                          progress=print, extra_zones=extras)
        print(json.dumps({k: v for k, v in idx.items() if k != "models"}, indent=1))
        print(len(idx["models"]), "models")
    if args.weapon:
        weapons = app.import_stock("iw5")
        p = plan(weapons[args.weapon], a._attachments(), lib)
        if "mesh" in p:
            p["mesh"] = {k: v for k, v in p["mesh"].items() if k not in ("pos", "idx", "edges", "edgeNormals")}
        print(json.dumps(p, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
