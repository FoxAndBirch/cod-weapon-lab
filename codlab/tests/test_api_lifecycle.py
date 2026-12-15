"""FastAPI HTTP lifecycle, diff/edit correctness, and concurrency tests (zero httpx dep)."""

from __future__ import annotations

import concurrent.futures
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import uvicorn

from codlab.model import Delta, Op, StatChange, Weapon
from codlab.server import create_app


def _sample_weapons() -> dict[str, Weapon]:
    w = Weapon(
        name="iw5_m4_mp",
        display="M4A1",
        category="assault",
        master={"damage": 40, "minDamage": 20, "fireTime": 0.08, "clipSize": 30},
        attachments=["xmags"],
        deltas={"xmags": Delta("xmags", {"clipSize": StatChange(Op.MUL, 1.5)})},
    )
    w.overrides[w.name] = {"damage": 32}
    return {"iw5_m4_mp": w}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _req(base: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        finally:
            exc.close()


class ApiLifecycleTests(unittest.TestCase):
    def test_startup_shutdown_edits_diffs_and_concurrency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            api = create_app(Path(td) / "ws")
            app = api.state.lab
            app.config.paths["iw5"].install = None
            app.config.paths["iw5"].storage = None
            stock_profs = {
                "specialty_marksman": Delta("specialty_marksman", {"damage": StatChange(Op.MUL, 1.0)})
            }
            port = _free_port()
            base = f"http://127.0.0.1:{port}"
            server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=port, log_level="error"))
            thread_exc: list[BaseException] = []

            def _run() -> None:
                try:
                    server.run()
                except BaseException as exc:  # noqa: BLE001
                    thread_exc.append(exc)

            with (
                mock.patch.object(app, "import_stock", side_effect=lambda _g, force=False: _sample_weapons()),
                mock.patch.object(app, "_hydrate", return_value=None),
                mock.patch.object(app.adapter("iw5").__class__, "_attachments", return_value={}),
                mock.patch.object(app.adapter("iw5").__class__, "stock_proficiencies", return_value=stock_profs),
            ):
                t = threading.Thread(target=_run, daemon=True)
                t.start()
                deadline = time.monotonic() + 10.0
                while not server.started and t.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(server.started, f"uvicorn failed to start: {thread_exc}")

                try:
                    code, data = _req(base, "POST", "/api/mods", {"name": "Test Mod", "game": "iw5", "fromStock": True})
                    self.assertEqual(code, 200, data)
                    mod_id = data["id"]

                    code, _ = _req(base, "POST", "/api/session/open", {"modId": mod_id})
                    self.assertEqual(code, 200)

                    # Delete a delta (removing its outer dict entry too), an override,
                    # and a proficiency -> all three must appear in diff.
                    code, resp = _req(
                        base, "POST", "/api/session/delta/clear",
                        {"weapon": "iw5_m4_mp", "attachment": "xmags", "field": "clipSize"},
                    )
                    self.assertEqual(code, 200, resp)
                    app.project.weapons["iw5_m4_mp"].deltas.pop("xmags", None)
                    code, resp = _req(
                        base, "POST", "/api/session/override",
                        {"variant": "iw5_m4_mp", "field": "damage", "value": None},
                    )
                    self.assertEqual(code, 200, resp)
                    code, _ = _req(
                        base, "POST", "/api/session/proficiency/clear",
                        {"token": "specialty_marksman", "field": "damage"},
                    )
                    self.assertEqual(code, 200)

                    code, diff = _req(base, "GET", "/api/session/diff?scope=session")
                    self.assertEqual(code, 200)
                    w_kinds = {c["kind"] for c in diff["weapons"]["iw5_m4_mp"]["changes"]}
                    self.assertIn("delta", w_kinds)
                    self.assertIn("override", w_kinds)
                    self.assertIn("specialty_marksman", diff["proficiencies"])

                    # bulk_scale touching 0 fields must not clear dirty=True.
                    code, b = _req(base, "POST", "/api/session/bulk", {"field": "nonexistentField", "factor": 2.0})
                    self.assertEqual(code, 200)
                    self.assertEqual(b["changed"], 0)
                    _, sess = _req(base, "GET", "/api/session")
                    self.assertTrue(sess["dirty"])

                    # Persist bot settings on the mod across saves.
                    code, bs = _req(base, "POST", "/api/bots/settings", {"mode": "absolute", "convergence": "soft"})
                    self.assertEqual(code, 200, bs)
                    self.assertEqual(bs, {"mode": "absolute", "convergence": "soft"})

                    code, sv = _req(base, "POST", "/api/session/save", {"label": "v2"})
                    self.assertEqual(code, 200, sv)
                    self.assertEqual(sv["session"]["botMode"], "absolute")
                    self.assertEqual(sv["session"]["botConvergence"], "soft")

                    # Deleting the currently open version is refused with HTTP 400 + {"error": ...}.
                    code, d_open = _req(base, "DELETE", f"/api/mods/{mod_id}/versions/2")
                    self.assertEqual(code, 400)
                    self.assertIn("error", d_open)

                    # Deleting an older non-open version succeeds cleanly.
                    code, _ = _req(base, "DELETE", f"/api/mods/{mod_id}/versions/1")
                    self.assertEqual(code, 200)

                    # Concurrent reads + writes + status polls must not race or crash.
                    def worker(i: int) -> bool:
                        c1, _ = _req(
                            base, "POST", "/api/session/master",
                            {"weapon": "iw5_m4_mp", "field": "damage", "value": 40 + (i % 5)},
                        )
                        c2, _ = _req(base, "GET", "/api/session/diff/counts")
                        c3, _ = _req(base, "GET", "/api/install/status")
                        return c1 == 200 and c2 == 200 and c3 == 200

                    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                        results = list(pool.map(worker, range(24)))
                    self.assertTrue(all(results))
                finally:
                    server.should_exit = True
                    t.join(timeout=10)

            # Verify clean shutdown raised zero exceptions (e.g. no lifespan AttributeError).
            self.assertEqual(thread_exc, [])

    def test_create_mod_rejects_missing_or_invalid_game_without_orphans(self) -> None:
        from codlab.app import SessionError

        with tempfile.TemporaryDirectory() as td:
            api = create_app(Path(td) / "ws")
            app = api.state.lab
            app.config.paths["iw5"].install = None
            app.config.paths["iw5"].storage = None

            # Direct App.create_mod calls with missing or unknown game raise SessionError
            # and leave zero orphaned mod folders on disk.
            for bad_game in (None, "", "no_such_game"):
                with self.assertRaises(SessionError):
                    app.create_mod("Broken Mod", bad_game, from_stock=True)  # type: ignore[arg-type]
                self.assertEqual(list(app.store.mods_dir.iterdir()), [])
                self.assertEqual(app.list_mods(), [])

            # Even if stock import fails for a valid game, no 0-version folder is left behind.
            with mock.patch.object(app, "import_stock", side_effect=SessionError("missing stock files")):
                with self.assertRaises(SessionError):
                    app.create_mod("Import Failed", "iw5", from_stock=True)
                self.assertEqual(list(app.store.mods_dir.iterdir()), [])
                self.assertEqual(app.list_mods(), [])

            # Verify HTTP POST /api/mods surfaces a clean 400 error and leaves 0 orphaned folders.
            port = _free_port()
            base = f"http://127.0.0.1:{port}"
            server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=port, log_level="error"))
            t = threading.Thread(target=server.run, daemon=True)
            t.start()
            deadline = time.monotonic() + 10.0
            while not server.started and t.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(server.started)
            try:
                for bad_game in (None, "", "no_such_game"):
                    code, resp = _req(base, "POST", "/api/mods", {"name": "Broken Mod", "game": bad_game, "fromStock": True})
                    self.assertEqual(code, 400, resp)
                    self.assertIn("error", resp)
                    self.assertEqual(list(app.store.mods_dir.iterdir()), [])
            finally:
                server.should_exit = True
                t.join(timeout=10)


if __name__ == "__main__":
    unittest.main()
