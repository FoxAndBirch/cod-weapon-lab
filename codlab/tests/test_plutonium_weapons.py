from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from codlab.games.base import Paths
from codlab.games.iw5 import weaponart, zonepeek
from codlab.games.iw5.adapter import IW5Adapter, _repair_overrides
from codlab.games.weaponfile import WeaponFile
from codlab.model import AttachmentRules, Weapon


def _minimal_zone(body: bytes) -> bytes:
    """Build a minimal IW5 raw zone header (0 strings, 0 assets) + body."""
    header = bytearray(60)
    struct.pack_into("<II", header, 0, len(body) + 52, 0)
    struct.pack_into("<iIiI", header, 44, 0, 0, 0, 0)
    return bytes(header) + body


def _plausible_weapondef(damage: int = 49) -> bytes:
    buf = bytearray(zonepeek.WEAPDEF_SIZE)
    struct.pack_into("<i", buf, zonepeek.FIELDS["damage"]["off"], damage)
    struct.pack_into("<i", buf, zonepeek.FIELDS["weaponClass"]["off"], 0)
    struct.pack_into("<i", buf, zonepeek.FIELDS["weaponType"]["off"], 0)
    struct.pack_into("<i", buf, zonepeek.FIELDS["playerAnimType"]["off"], 0)
    return bytes(buf)


class PlutoniumWeaponsTests(unittest.TestCase):
    def test_decrypt_plutonium_zone_known_good_techset_and_weapon(self) -> None:
        # Construct one valid 228-byte techset + one 184-byte WeaponCompleteDef
        ts_plain = bytearray(zonepeek.TECHSET_SIZE)
        struct.pack_into("<I", ts_plain, 0, 0xFFFFFFFF)
        struct.pack_into("<I", ts_plain, 28, 0xFFFFFFFF)
        ts_enc = bytes(ts_plain[i] ^ zonepeek.PLUTONIUM_TECHSET_KEY[i % 72]
                       for i in range(zonepeek.TECHSET_SIZE))

        w_plain = bytearray(zonepeek.COMPLETE_SIZE)
        struct.pack_into("<II", w_plain, 0, 0xFFFFFFFF, 0xFFFFFFFF)
        struct.pack_into("<i", w_plain, 84, 30)   # clipSize
        struct.pack_into("<i", w_plain, 92, 75)   # fireTime ms
        w_enc = bytes(w_plain[i] ^ zonepeek.PLUTONIUM_WEAPON_KEY[i % 72]
                      for i in range(zonepeek.COMPLETE_SIZE))

        body = (
            ts_enc + b"2d\x00" + b"\x00" * 16
            + w_enc + b"iw5_ak74u_mp\x00" + _plausible_weapondef(49)
        )
        zone = _minimal_zone(body)
        dec, n_ts, n_w = zonepeek.decrypt_plutonium_zone(zone)
        self.assertEqual((n_ts, n_w), (1, 1))
        self.assertEqual(dec[60 : 60 + zonepeek.TECHSET_SIZE], bytes(ts_plain))
        w_off = 60 + zonepeek.TECHSET_SIZE + len(b"2d\x00") + 16
        self.assertEqual(dec[w_off : w_off + zonepeek.COMPLETE_SIZE], bytes(w_plain))

    def test_decrypt_plutonium_zone_known_bad_leaves_bytes_untouched(self) -> None:
        # Random / already-plain zone without valid masked headers must not be mutated
        bad_body = b"\xAA\x55" * 400
        zone = _minimal_zone(bad_body)
        dec, n_ts, n_w = zonepeek.decrypt_plutonium_zone(zone)
        self.assertEqual((n_ts, n_w), (0, 0))
        self.assertEqual(dec, zone)

    def test_rewrap_rejects_truncated_header(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "bad.ff"
            src.write_bytes(b"IWffu100")
            with self.assertRaises(zonepeek.ZoneError):
                zonepeek.rewrap_plutonium_fastfile(src, Path(td) / "out.ff")

    def test_repair_overrides_drops_unpaired_notetrack_rumble_lines(self) -> None:
        wf = WeaponFile(values={
            "fxOverrides": "silencer none view_flash ,muzzleflashes/m4m203_silencer none",
            "notetrackRumbleMap": (
                "melee_knife_stab viewmodel_small\n"
                "weap_cheytac_bolt_open_plr\n"
                "weap_cheytac_lift_plr viewmodel_small\n"
                "weap_motiontracker_open_plr"
            ),
        })
        fixed = _repair_overrides(wf)
        self.assertEqual(
            fixed.values["fxOverrides"],
            "silencer none view_flash muzzleflashes/m4m203_silencer none",
        )
        self.assertEqual(
            fixed.values["notetrackRumbleMap"],
            "melee_knife_stab viewmodel_small\nweap_cheytac_lift_plr viewmodel_small",
        )

    def test_hydrate_backfills_previously_partial_plutonium_weapon(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            adapter = IW5Adapter(Paths(), root / "cache")
            stock_w = Weapon(
                name="iw5_ak74u_mp",
                display="AK-74u",
                category="SMG",
                master={"damage": 49, "fireTime": 0.075, "clipSize": 30, "attachments": "rof"},
                attachments=["rof"],
            )
            saved_partial = Weapon(
                name="iw5_ak74u_mp",
                display="AK-74u",
                category="SMG",
                master={"damage": 55},  # user edit preserved, missing fireTime/clipSize
                attachments=[],
            )
            weapons = {"iw5_ak74u_mp": saved_partial}
            with mock.patch.object(adapter, "_attachments", return_value={}):
                adapter.hydrate_project(weapons, {"iw5_ak74u_mp": stock_w})
            self.assertEqual(weapons["iw5_ak74u_mp"].master["damage"], 55)
            self.assertEqual(weapons["iw5_ak74u_mp"].master["fireTime"], 0.075)
            self.assertEqual(weapons["iw5_ak74u_mp"].master["clipSize"], 30)

    def test_patch_plutonium_fastfile_in_place_known_good_and_known_bad(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Known-bad: retail v1 header must be refused by in-place Plutonium patcher
            bad = root / "retail.ff"
            bad.write_bytes(b"IWff0100" + struct.pack("<IBQ", 1, 0, 0) + b"\x00" * 32)
            with self.assertRaises(zonepeek.ZoneError):
                zonepeek.patch_plutonium_fastfile(bad, root / "out.ff", weapon_edits={"iw5_ak74u_mp": {"damage": 60}})

            # Known-good: synthetic v2000 zstd fastfile with WeaponCompleteDef + WeaponDef + hitlocs + attachment
            w_plain = bytearray(zonepeek.COMPLETE_SIZE)
            struct.pack_into("<II", w_plain, 0, 0xFFFFFFFF, 0xFFFFFFFF)
            struct.pack_into("<i", w_plain, zonepeek.COMPLETE_FIELDS["clipSize"]["off"], 30)
            struct.pack_into("<i", w_plain, zonepeek.COMPLETE_FIELDS["fireTime"]["off"], 75)
            struct.pack_into("<f", w_plain, zonepeek.COMPLETE_FIELDS["adsZoomFov"]["off"], 55.0)
            w_enc = bytes(w_plain[i] ^ zonepeek.PLUTONIUM_WEAPON_KEY[i % 72]
                          for i in range(zonepeek.COMPLETE_SIZE))

            hitlocs = [1.0] * 19
            hitlocs[2] = 1.4  # locHead
            att_plain = bytearray(zonepeek.ATTACHMENT_SIZE)
            struct.pack_into("<II", att_plain, 0, 0xFFFFFFFF, 0xFFFFFFFF)
            struct.pack_into("<f", att_plain, zonepeek.ATTACHMENT_SCALE_OFFSETS["damageScale"], 0.0)

            body = (
                w_enc + b"iw5_ak74u_mp\x00" + _plausible_weapondef(49)
                + b"\x00" * 32 + struct.pack("<19f", *hitlocs)
                + bytes(att_plain) + b"cheytacscope\x00"
            )
            zone = _minimal_zone(body)
            head = b"IWffu100" + struct.pack("<IBQ", 2000, 0, 0)
            src = root / "plutonium_common_mp.ff"
            src.write_bytes(head + zonepeek._compress_zstd(zone))

            dst = root / "patched.ff"
            stock_map = {k: hitlocs[i] for i, k in enumerate(zonepeek.HITLOC_FIELDS)}
            report = zonepeek.patch_plutonium_fastfile(
                src, dst,
                weapon_edits={"iw5_ak74u_mp": {
                    "damage": 62, "clipSize": 35, "fireTime": 0.07,
                    "adsZoomFov": 50.0, "locHead": 1.6, "attachments": "rof",
                }},
                stock_weapons={"iw5_ak74u_mp": stock_map},
                attachment_edits={"cheytacscope": {"damageScale": 1.15}},
            )
            self.assertEqual(report["patched_weapons"], ["iw5_ak74u_mp"])
            self.assertEqual(report["patched_attachments"], ["cheytacscope"])
            self.assertEqual(report["patched_fields"], 6)
            self.assertEqual(report["unpatched"], ["iw5_ak74u_mp.attachments"])

            # Inflate & decrypt patched file to verify exact bytes!
            out_zone = zonepeek.inflate(dst)
            self.assertEqual(len(out_zone), len(zone))
            dec, _, n_w = zonepeek.decrypt_plutonium_zone(out_zone)
            self.assertEqual(n_w, 1)
            name_pos = dec.find(b"iw5_ak74u_mp\x00")
            comp = dec[name_pos - zonepeek.COMPLETE_SIZE : name_pos]
            wdef_base = name_pos + len(b"iw5_ak74u_mp\x00")
            self.assertEqual(struct.unpack_from("<i", dec, wdef_base + zonepeek.FIELDS["damage"]["off"])[0], 62)
            self.assertEqual(struct.unpack_from("<i", comp, zonepeek.COMPLETE_FIELDS["clipSize"]["off"])[0], 35)
            self.assertEqual(struct.unpack_from("<i", comp, zonepeek.COMPLETE_FIELDS["fireTime"]["off"])[0], 70)
            self.assertAlmostEqual(struct.unpack_from("<f", comp, zonepeek.COMPLETE_FIELDS["adsZoomFov"]["off"])[0], 50.0)
            # Check patched locHead & cheytacscope damageScale
            loc_off = wdef_base + zonepeek.WEAPDEF_SIZE + 32
            self.assertAlmostEqual(struct.unpack_from("<f", dec, loc_off + 2 * 4)[0], 1.6, places=5)
            att_pos = dec.find(b"cheytacscope\x00")
            self.assertAlmostEqual(
                struct.unpack_from("<f", dec, att_pos - zonepeek.ATTACHMENT_SIZE + zonepeek.ATTACHMENT_SCALE_OFFSETS["damageScale"])[0],
                1.15, places=5,
            )

    def test_core_patch_patches_plutonium_in_place_and_mod_folder_allows_all(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            install_dir = root / "game"
            (install_dir / "zone" / "english").mkdir(parents=True)
            storage_dir = root / "pluto" / "storage" / "iw5"
            (storage_dir / "zone").mkdir(parents=True)
            pluto_ff = storage_dir / "zone" / "plutonium_common_mp.ff"
            pluto_ff.write_bytes(b"IWffu100" + b"\x00" * 32)

            adapter = IW5Adapter(Paths(install=install_dir, storage=storage_dir), root / "cache")
            stock_ak = WeaponFile(values={"damage": "49", "fireTime": "0.075", "clipSize": "30"})
            stock_m4 = WeaponFile(values={"damage": "42", "fireTime": "0.075", "clipSize": "30"})
            weapons = {
                "iw5_ak74u_mp": Weapon(
                    name="iw5_ak74u_mp", display="AK-74u", category="SMG",
                    master={"damage": 60, "fireTime": 0.075, "clipSize": 30},
                ),
                "iw5_m4_mp": Weapon(
                    name="iw5_m4_mp", display="M4A1", category="AR",
                    master={"damage": 42, "fireTime": 0.075, "clipSize": 30},
                ),
            }
            with (
                mock.patch.object(adapter, "_stock_files", return_value={"iw5_ak74u_mp": stock_ak, "iw5_m4_mp": stock_m4}),
                mock.patch.object(adapter, "_attachments", return_value={}),
                mock.patch.object(adapter, "_proficiency_specs", return_value=[]),
            ):
                # Mod folder plans cleanly for iw5_ak74u_mp with zero partial warnings
                adapter.prefer_core_patch = False
                mod_plan = adapter.plan(weapons, AttachmentRules())
                self.assertFalse(mod_plan.blocked_reason)
                self.assertEqual(mod_plan.method, "mod_folder")
                self.assertFalse(any("partial" in w.lower() for w in mod_plan.warnings))

                # Core patch now patches plutonium_common_mp.ff in-place (NOT blocked!)
                adapter.prefer_core_patch = True
                core_plan = adapter.plan(weapons, AttachmentRules())
                self.assertEqual(core_plan.method, "core_patch")
                self.assertFalse(core_plan.blocked_reason)
                self.assertIn(pluto_ff, core_plan.outputs)
                self.assertEqual(core_plan.outputs, [pluto_ff])

                # Mixed edits (retail M4 + Plutonium AK-74u) target all 3 core zones
                weapons["iw5_m4_mp"].master["damage"] = 50
                mixed_plan = adapter.plan(weapons, AttachmentRules())
                self.assertFalse(mixed_plan.blocked_reason)
                out_names = [p.name for p in mixed_plan.outputs]
                self.assertEqual(out_names, ["common_mp.ff", "patch_mp.ff", "plutonium_common_mp.ff"])

    def test_weaponart_cheytacscope_tag_and_shifted_base_vertex_glb(self) -> None:
        import json

        self.assertEqual(weaponart.attachment_tag("cheytacscope"), "tag_cheytac_scope")
        self.assertEqual(weaponart.attachment_tag("cheytacscopevz"), "tag_cheytac_scope")

        # Build a tiny valid GLB with 2 meshes sharing 6 vertices (0..2 and 3..5),
        # where mesh 1's indices are shifted by +10 (13, 14, 15) like weapon_cheytac_no_attach.
        verts = [
            (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0),
        ]
        vbytes = b"".join(struct.pack("<3f", *v) for v in verts)
        i0 = struct.pack("<3H", 0, 1, 2)
        i1 = struct.pack("<3H", 13, 14, 15)  # shifted by +10 from next_base=3
        bin_blob = vbytes + i0 + i1
        while len(bin_blob) % 4:
            bin_blob += b"\x00"
        doc = {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(bin_blob)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": len(vbytes)},
                {"buffer": 0, "byteOffset": len(vbytes), "byteLength": len(i0)},
                {"buffer": 0, "byteOffset": len(vbytes) + len(i0), "byteLength": len(i1)},
            ],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 6, "type": "VEC3"},
                {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
                {"bufferView": 2, "componentType": 5123, "count": 3, "type": "SCALAR"},
            ],
            "meshes": [
                {"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]},
                {"primitives": [{"attributes": {"POSITION": 0}, "indices": 2}]},
            ],
        }
        jbytes = json.dumps(doc).encode("utf-8")
        while len(jbytes) % 4:
            jbytes += b" "
        glb = (
            b"glTF" + struct.pack("<II", 2, 12 + 8 + len(jbytes) + 8 + len(bin_blob))
            + struct.pack("<I", len(jbytes)) + b"JSON" + jbytes
            + struct.pack("<I", len(bin_blob)) + b"BIN\x00" + bin_blob
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "weapon_cheytac_test_lod0.glb"
            p.write_bytes(glb)
            mesh = weaponart.process_model(p)
            self.assertEqual(mesh["tris"], 2)
            self.assertEqual(mesh["bounds"], [0.0, 0.0, 0.0, 1.0, 1.0, 1.0])

    def test_ensure_plutonium_patch_reapplies_reverted_and_guards_upstream_update(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "workspace"
            storage = root / "pluto" / "storage" / "iw5"
            (storage / "zone").mkdir(parents=True)
            bk_dir = ws / "backups" / "iw5" / "20261222-155731"
            bk_dir.mkdir(parents=True)

            head = b"IWffu100" + struct.pack("<IBQ", 2000, 0, 0)
            stock_bytes = head + b"STOCK-PLUTONIUM-COMMON-BYTES"
            patched_bytes = head + b"PATCHED-AK74U-SPREAD-ZERO-BYTES"
            upstream_bytes = head + b"NEW-UPSTREAM-PLUTONIUM-UPDATE-BYTES"

            live = storage / "zone" / "plutonium_common_mp.ff"
            backup = bk_dir / "stock_plutonium_common_mp.ff"
            saved_patched = bk_dir / "patched-plutonium_common_mp.ff"
            backup.write_bytes(stock_bytes)
            saved_patched.write_bytes(patched_bytes)

            patched_sha = zonepeek._sha256_file(saved_patched)
            stock_sha = zonepeek._sha256_file(backup)

            entry = {
                "game": "iw5",
                "modId": "mw3-mod-1",
                "version": 65,
                "method": "core_patch",
                "written": [str(live)],
                "backups": {str(live): str(backup)},
                "patchedFiles": {
                    str(live): {
                        "source": str(saved_patched),
                        "sha256": patched_sha,
                        "backup": str(backup),
                        "backupSha256": stock_sha,
                    }
                },
            }
            (ws / "installed.json").write_text(
                json.dumps({"schema": 1, "entries": [entry]}), encoding="utf-8"
            )
            (storage / ".weaponlab-installed.json").write_text(
                json.dumps({
                    "game": "iw5", "modId": "mw3-mod-1", "version": 65,
                    "method": "core_patch", "workspace": str(ws),
                    "patchedFiles": entry["patchedFiles"],
                }),
                encoding="utf-8",
            )

            # 1. Known-good: live already patched -> state=ok, reapplied=False
            live.write_bytes(patched_bytes)
            st_ok = zonepeek.ensure_plutonium_patch(storage=storage)
            self.assertIsNotNone(st_ok)
            self.assertEqual(st_ok["state"], "ok")
            self.assertFalse(st_ok["reapplied"])

            # 2. Reverted to stock by Plutonium launcher -> inspect says reverted, ensure re-applies!
            live.write_bytes(stock_bytes)
            st_rev = zonepeek.inspect_plutonium_patch(storage=storage)
            self.assertEqual(st_rev["state"], "reverted")
            st_fixed = zonepeek.ensure_plutonium_patch(storage=storage)
            self.assertEqual(st_fixed["state"], "ok")
            self.assertTrue(st_fixed["reapplied"])
            self.assertEqual(live.read_bytes(), patched_bytes)

            # 3. Known-bad / safety guard: Plutonium ships a newer upstream file -> NEVER overwrite!
            live.write_bytes(upstream_bytes)
            st_up = zonepeek.ensure_plutonium_patch(storage=storage)
            self.assertEqual(st_up["state"], "updated_upstream")
            self.assertFalse(st_up["reapplied"])
            self.assertEqual(live.read_bytes(), upstream_bytes)

            # 4. Legacy install fallback (no patchedFiles key; uses cache/iw5/build-core-patch/)
            cache_built = ws / "cache" / "iw5" / "build-core-patch" / "plutonium_common_mp.ff"
            cache_built.parent.mkdir(parents=True)
            cache_built.write_bytes(patched_bytes)
            legacy_entry = {k: v for k, v in entry.items() if k != "patchedFiles"}
            (ws / "installed.json").write_text(
                json.dumps({"schema": 1, "entries": [legacy_entry]}), encoding="utf-8"
            )
            (storage / ".weaponlab-installed.json").write_text(
                json.dumps({
                    "game": "iw5", "modId": "mw3-mod-1", "version": 65,
                    "method": "core_patch", "workspace": str(ws),
                }),
                encoding="utf-8",
            )
            live.write_bytes(stock_bytes)
            st_leg = zonepeek.ensure_plutonium_patch(storage=storage)
            self.assertEqual(st_leg["state"], "ok")
            self.assertTrue(st_leg["reapplied"])
            self.assertEqual(live.read_bytes(), patched_bytes)


if __name__ == "__main__":
    unittest.main()
