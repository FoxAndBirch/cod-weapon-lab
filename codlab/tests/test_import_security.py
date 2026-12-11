"""Security and data-integrity tests for modstore, modimport, config, and fastfile import."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from codlab import modimport
from codlab.app import App
from codlab.config import CONFIG_NAME, Config
from codlab.model import Weapon
from codlab.modstore import ModStore, ModVersion, _slug, is_safe_mod_slug


class ImportSecurityAndStoreTests(unittest.TestCase):
    def test_mod_slug_validation_blocks_unsafe_names(self) -> None:
        for ok in ("my-mod", "mod_1.2", "A", "x" * 64):
            self.assertTrue(is_safe_mod_slug(ok), ok)
        for bad in (
            "",
            ".hidden",
            "trailing.",
            "a..b",
            "../escape",
            "a/b",
            "a\\b",
            "x" * 65,
            "CON",
            "nul.txt",
            "com1",
            "LPT9",
        ):
            self.assertFalse(is_safe_mod_slug(bad), bad)
        self.assertTrue(is_safe_mod_slug(_slug("CON")))
        self.assertTrue(is_safe_mod_slug(_slug("a" * 100)))

    def test_copy_mod_folder_rejects_version_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            secret = root / "secret.txt"
            secret.write_text("sensitive", encoding="utf-8")

            src = root / "evil-mod"
            (src / "versions").mkdir(parents=True)
            (src / "mod.json").write_text(
                json.dumps({
                    "id": "evil",
                    "name": "Evil",
                    "game": "iw5",
                    "versions": [{"number": 1, "label": "v1", "created": "", "file": "../../secret.txt"}],
                }),
                encoding="utf-8",
            )
            store = ModStore(root / "ws")
            found = modimport.Inspection(
                kind="weaponlab",
                path=src,
                name="Evil",
                game="iw5",
                detail="test",
            )
            with self.assertRaises(modimport.ImportError_):
                modimport.import_weaponlab(found, store)
            self.assertEqual(store.list_mods(), [])

    def test_list_mods_ignores_corrupt_mod_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ModStore(Path(td))
            good = store.create_mod("Good Mod", "iw5")
            bad_dir = store.mods_dir / "broken-mod"
            bad_dir.mkdir(parents=True)
            (bad_dir / "mod.json").write_text("{not valid json", encoding="utf-8")
            mods = store.list_mods()
            self.assertEqual([m.mod_id for m in mods], [good.mod_id])

    def test_config_load_does_not_overwrite_corrupt_or_non_dict_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            cfg_path = ws / CONFIG_NAME
            raw_text = "[1, 2, 3]"
            cfg_path.write_text(raw_text, encoding="utf-8")
            cfg = Config.load(ws)
            self.assertIn("iw5", cfg.paths)
            self.assertEqual(cfg_path.read_text("utf-8"), raw_text)

    def test_modversion_distinguishes_missing_vs_empty_proficiencies(self) -> None:
        base = {
            "schema": 1,
            "info": {"number": 1, "label": "v1", "created": "", "note": "", "file": "0001-v1.json"},
            "game": "iw5",
            "rules": {},
            "weapons": {},
        }
        v_missing = ModVersion.from_json(dict(base))
        self.assertFalse(v_missing.has_proficiencies)

        v_empty = ModVersion.from_json({**base, "proficiencies": {}})
        self.assertTrue(v_empty.has_proficiencies)
        self.assertEqual(v_empty.proficiencies, {})

    def test_fastfile_import_keeps_v1_stock_unmodified(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ff = Path(td) / "mod.ff"
            ff.write_bytes(b"fake")
            app = App(ws)
            app.config.paths["iw5"].install = None
            app.config.paths["iw5"].storage = None
            stock = {
                "iw5_m4_mp": Weapon(
                    name="iw5_m4_mp",
                    display="M4A1",
                    category="assault",
                    master={"damage": 40, "fireTime": 0.08},
                )
            }
            found = modimport.Inspection(
                kind="fastfile",
                path=ff,
                name="Imported FF",
                game="iw5",
                detail="fastfile",
            )
            with mock.patch.object(app.adapter("iw5").__class__, "_attachments", return_value={}):
                real_schema = app.schema("iw5")
            fake_adapter = mock.MagicMock()
            fake_adapter._stock_files.return_value = {"iw5_m4_mp": ff}
            fake_adapter.stock_proficiencies.return_value = {}
            fake_adapter.schema.return_value = real_schema
            with (
                mock.patch.object(app, "adapter", return_value=fake_adapter),
                mock.patch.object(app, "import_stock", return_value=stock),
                mock.patch.object(
                    modimport,
                    "read_fastfile_edits",
                    return_value=({"iw5_m4_mp": {"damage": 55}}, []),
                ),
            ):
                res = app._import_fastfile(found, name="FF Test", game_id="iw5")
            mod_id = res["mod"]["id"]
            v1 = app.store.load_version(mod_id, 1)
            v2 = app.store.load_version(mod_id, 2)
            self.assertEqual(v1.weapons["iw5_m4_mp"].master["damage"], 40)
            self.assertEqual(v2.weapons["iw5_m4_mp"].master["damage"], 55)


if __name__ == "__main__":
    unittest.main()
