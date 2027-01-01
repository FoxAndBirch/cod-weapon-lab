"""HTTP shell around :class:`codlab.app.App`.

Everything here is transport: unwrap JSON, call one App method, wrap the result.
No logic lives in this file, on purpose -- if you can do it in the UI you can do
it from a Python prompt too.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .app import App, SessionError
from .config import crt_mode
from .ballistics import analysis
from .updater import UpdaterManager

WEB_DIR = Path(__file__).parent / "web"

# The page's own stylesheets and scripts, as index.html names them.
_STATIC_REF = re.compile(r'((?:src|href)="/static/)([^"?#]+)"')


class _AskFirst(StaticFiles):
    """Static files a browser must check with the server before reusing.

    Sent with no Cache-Control, a browser judges freshness for itself from
    Last-Modified, and a stale stylesheet can be served alongside a newer
    app.js. no-cache keeps the copy but asks first; the ETag makes the answer a 304.
    """

    async def get_response(self, path: str, scope: Any) -> Any:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _index_html() -> str:
    """index.html with each /static reference stamped with its file's mtime.

    A changed file is then a new URL, so even a copy cached before the
    no-cache header existed -- still fresh by the browser's own reckoning --
    is never used for it again. Optional stylesheet/script tags whose file
    is absent from this build are omitted cleanly so no 404 is requested.
    """
    html = (WEB_DIR / "index.html").read_text("utf-8")
    kept_lines: list[str] = []
    for line in html.splitlines(keepends=True):
        m = _STATIC_REF.search(line)
        if m and not (WEB_DIR / "static" / m.group(2)).is_file():
            if line.lstrip().startswith(("<link ", "<script ")):
                continue
        kept_lines.append(line)
    html = "".join(kept_lines)

    def stamp(m: re.Match[str]) -> str:
        try:
            v = int((WEB_DIR / "static" / m.group(2)).stat().st_mtime)
        except OSError:
            return m.group(0)
        return f'{m.group(1)}{m.group(2)}?v={v}"'
    return _STATIC_REF.sub(stamp, html)


def create_app(workspace: str | Path) -> FastAPI:
    app_state = App(workspace)
    updater_mgr = UpdaterManager()

    @asynccontextmanager
    async def lifespan(_api):
        updater_mgr.start_background_check(delay_s=2.0)
        yield

    api = FastAPI(lifespan=lifespan, title="CoD Weapon Lab", docs_url="/api/docs", openapi_url="/api/openapi.json")
    api.state.lab = app_state
    api.state.updater = updater_mgr
    api.state.request_shutdown = None

    @api.exception_handler(SessionError)
    async def _session_error(_request, exc: SessionError):  # noqa: ANN001
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @api.exception_handler(ValueError)
    async def _value_error(_request, exc: ValueError):  # noqa: ANN001
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @api.exception_handler(RuntimeError)
    async def _runtime_error(_request, exc: RuntimeError):  # noqa: ANN001
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @api.exception_handler(KeyError)
    async def _key_error(_request, exc: KeyError):  # noqa: ANN001
        return JSONResponse(status_code=404, content={"error": str(exc)})

    @api.exception_handler(Exception)
    async def _unhandled(_request, exc: Exception):  # noqa: ANN001
        return JSONResponse(
            status_code=500,
            content={"error": f"{type(exc).__name__}: {exc}",
                     "trace": traceback.format_exc(limit=8)},
        )

    # -- games & settings -------------------------------------------------

    @api.get("/api/games")
    def games() -> Any:
        return {"games": app_state.games(), "config": app_state.config.as_json()}

    @api.get("/api/games/{game_id}/schema")
    def schema(game_id: str) -> Any:
        return app_state.schema(game_id).as_json()

    @api.post("/api/settings/paths")
    def set_paths(body: dict = Body(...)) -> Any:
        app_state.config.set_path(
            body["game"], install=body.get("install"), storage=body.get("storage")
        )
        return {"config": app_state.config.as_json(), "games": app_state.games()}

    @api.post("/api/settings")
    def set_settings(body: dict = Body(...)) -> Any:
        if "protectInstall" in body:
            app_state.config.protect_install = bool(body["protectInstall"])
        if "preferCorePatch" in body:
            app_state.config.prefer_core_patch = bool(body["preferCorePatch"])
        if "theme" in body:
            # Stored as given; the browser opens Field Unit for a name it has
            # no stylesheet for, so a typo cannot leave the UI unstyled.
            app_state.config.theme = str(body["theme"] or "fieldunit")
        if "crt" in body:
            app_state.config.crt = crt_mode(body["crt"])
        if "allFields" in body:
            app_state.config.all_fields = bool(body["allFields"])
        if "matchStances" in body:
            app_state.config.match_stances = bool(body["matchStances"])
        app_state.config.save()
        return app_state.config.as_json()

    @api.post("/api/reveal")
    def reveal(body: dict = Body(...)) -> Any:
        return app_state.reveal(body["path"])

    # -- auto-updater ------------------------------------------------------

    @api.get("/api/update")
    def update_status() -> Any:
        return api.state.updater.status()

    @api.post("/api/update/check")
    def update_check() -> Any:
        return api.state.updater.check_for_updates(manual=True)

    @api.post("/api/update/download-and-apply")
    def update_download_and_apply() -> Any:
        return api.state.updater.download_and_apply(
            on_launch_success=api.state.request_shutdown
        )

    @api.post("/api/update/settings")
    def update_settings(body: dict = Body(...)) -> Any:
        auto_check = body.get("auto_check")
        if auto_check is None and "autoCheck" in body:
            auto_check = body.get("autoCheck")
        skip_version = body.get("skip_version")
        if skip_version is None and "skipVersion" in body:
            skip_version = body.get("skipVersion")
        return api.state.updater.update_settings(
            auto_check=None if auto_check is None else bool(auto_check),
            skip_version=None if skip_version is None else str(skip_version),
        )

    # -- mods --------------------------------------------------------------

    @api.get("/api/mods")
    def list_mods(game: str | None = Query(None)) -> Any:
        return {"mods": app_state.list_mods(game)}

    @api.post("/api/mods")
    def create_mod(body: dict = Body(...)) -> Any:
        mod = app_state.create_mod(
            body["name"], body["game"], body.get("description", ""),
            from_stock=body.get("fromStock", True),
        )
        return mod.as_json()

    #: A generous ceiling on a picked file. A Weapon Lab mod zip is a few
    #: hundred KB and the largest real input is a mod fastfile at ~20 MB, so
    #: this only stops a mis-click on something enormous filling the workspace.
    MAX_IMPORT_BYTES = 512 * 1024 * 1024

    @api.post("/api/mods/import/upload")
    async def upload_import(file: UploadFile = File(...)) -> Any:
        """Take a file chosen in the browser and stage it for inspection.

        The picker hands over bytes and refuses to say where they came from, so
        this is what turns the choice back into a path. Read in one go: the
        inputs are tens of megabytes at worst and streaming would buy nothing
        but a partially written file to reason about.
        """
        data = await file.read()
        if len(data) > MAX_IMPORT_BYTES:
            raise HTTPException(
                413, f"That file is {len(data) / 1024 / 1024:.0f} MB, which is far "
                     "larger than any weapon mod. Check it is the right file.")
        if not data:
            raise HTTPException(400, "That file is empty.")
        return app_state.stage_import(file.filename or "upload", data)

    @api.post("/api/mods/import/inspect")
    def inspect_import(body: dict = Body(...)) -> Any:
        return app_state.inspect_import(body["source"])

    @api.post("/api/mods/import")
    def import_mod(body: dict = Body(...)) -> Any:
        return app_state.import_mod(body["source"], name=body.get("name") or None,
                                    game_id=body.get("game") or None)

    @api.delete("/api/mods/{mod_id}")
    def delete_mod(mod_id: str) -> Any:
        return app_state.delete_mod(mod_id)

    @api.patch("/api/mods/{mod_id}")
    def rename_mod(mod_id: str, body: dict = Body(...)) -> Any:
        return app_state.rename_mod(
            mod_id, name=body.get("name"), description=body.get("description"))

    @api.post("/api/mods/{mod_id}/duplicate")
    def duplicate_mod(mod_id: str, body: dict = Body(...)) -> Any:
        return app_state.store.duplicate_mod(mod_id, body["name"]).as_json()

    @api.get("/api/mods/{mod_id}/versions")
    def versions(mod_id: str) -> Any:
        return {"versions": [v.as_json() for v in app_state.store.get_mod(mod_id).versions]}

    @api.delete("/api/mods/{mod_id}/versions/{number}")
    def delete_version(mod_id: str, number: int) -> Any:
        app_state.delete_version(mod_id, number)
        return {"ok": True}

    # -- session -----------------------------------------------------------

    @api.post("/api/session/open")
    def open_mod(body: dict = Body(...)) -> Any:
        app_state.open_mod(body["modId"], body.get("version"))
        return _noted(app_state, _session_summary(app_state))

    @api.get("/api/session")
    def session() -> Any:
        return _session_summary(app_state)

    @api.post("/api/session/save")
    def save(body: dict = Body(...)) -> Any:
        v = app_state.save_version(body["label"], body.get("note", ""))
        return {"version": v.info.as_json(), "session": _session_summary(app_state)}

    @api.post("/api/session/revert")
    def revert(body: dict = Body(...)) -> Any:
        app_state.revert_to_version(int(body["version"]))
        return _noted(app_state, _session_summary(app_state))

    @api.get("/api/session/weapons")
    def weapons() -> Any:
        with app_state._lock:  # noqa: SLF001
            p = _project(app_state)
            mirrored = {v.mirror_of for v in p.weapons.values() if v.mirror_of}
            return {
                "weapons": [
                    {
                        "name": w.name,
                        "display": w.display,
                        "category": w.category,
                        "attachments": w.attachments,
                        "deltaCount": sum(len(d.changes) for d in w.deltas.values()),
                        "overrideCount": len(w.overrides),
                        "mirrorOf": w.mirror_of,
                        "dualWield": bool(w.mirror_of) or (w.name in mirrored),
                    }
                    for w in sorted(p.weapons.values(), key=lambda x: (x.category, x.name))
                ]
            }

    @api.get("/api/session/weapon/{name}")
    def weapon(name: str) -> Any:
        with app_state._lock:  # noqa: SLF001
            p = _project(app_state)
            w = p.weapon(name)
            return {
                "weapon": w.as_json(),
                "variants": app_state.variants(name),
                "presets": app_state.weapon_presets(name),
            }

    @api.get("/api/session/stock/{name}")
    def stock_values(name: str, fields: str | None = Query(None)) -> Any:
        # The stock game's value for a weapon's own fields: the mark a knob
        # measures its change from. None for a weapon this mod added, which
        # has no stock self, so the front end draws no mark rather than
        # passing the mod's own value off as the game's.
        _project(app_state)
        stock, _ = app_state.baseline("stock")
        orig = stock.get(name)
        if orig is None:
            return {"weapon": name, "stock": None}
        want = [f for f in (fields or "").split(",") if f]
        return {"weapon": name,
                "stock": {f: orig.master.get(f) for f in want} if want else dict(orig.master)}

    @api.get("/api/session/field-ranges/{category}")
    def field_ranges(category: str) -> Any:
        # How the stock game's own weapons of one category spread on every
        # numeric field: the band a slider or knob is sized to. Operands only
        # (count, min, max); how much headroom to give is the front end's call.
        _project(app_state)
        stock, _ = app_state.baseline("stock")
        weapons = [w for w in stock.values() if w.category == category]
        out: dict[str, dict[str, float]] = {}
        for w in weapons:
            for f, v in w.master.items():
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                    continue
                r = out.get(f)
                if r is None:
                    out[f] = {"n": 1, "min": v, "max": v}
                else:
                    r["n"] += 1
                    r["min"] = min(r["min"], v)
                    r["max"] = max(r["max"], v)
        return {"category": category, "weapons": len(weapons), "fields": out}

    @api.get("/api/session/field-habits/{category}")
    def field_habits(category: str) -> Any:
        # What nearly every stock weapon like this one holds, per field: the
        # rows the stat editor leaves out until All fields is on.
        return app_state.field_habits(category)

    @api.get("/api/session/fire-anims")
    def fire_anims() -> Any:
        # Stock ADS/hip/idle fire animations across the open game's weapons, for
        # reinstating a gun's own fire anim or swapping with another gun's.
        return app_state.fire_anims()

    @api.get("/api/session/variant/{name}")
    def variant(name: str, prof: str | None = Query(None)) -> Any:
        tokens = [t for t in (prof or "").split(",") if t]
        with app_state._lock:  # noqa: SLF001
            return app_state.variant_json(name, tokens)

    @api.get("/api/session/proficiencies")
    def proficiencies() -> Any:
        with app_state._lock:  # noqa: SLF001
            p = _project(app_state)
            return {"proficiencies": {k: v.as_json() for k, v in p.proficiencies.items()}}

    @api.post("/api/session/proficiency")
    def set_proficiency(body: dict = Body(...)) -> Any:
        with app_state._lock:  # noqa: SLF001
            d = app_state.set_proficiency(body["token"], body["field"],
                                          body.get("op", "mul"), body["value"])
            return {"proficiency": d.as_json()}

    @api.post("/api/session/proficiency/clear")
    def clear_proficiency(body: dict = Body(...)) -> Any:
        with app_state._lock:  # noqa: SLF001
            d = app_state.clear_proficiency(body["token"], body.get("field"))
            return {"proficiency": d.as_json() if d else None}

    @api.post("/api/session/master")
    def set_master(body: dict = Body(...)) -> Any:
        with app_state._lock:  # noqa: SLF001
            w = app_state.set_master(body["weapon"], body["field"], body["value"])
            return _noted(app_state, {"weapon": w.as_json()})

    @api.post("/api/session/weapon/preset")
    def set_weapon_preset(body: dict = Body(...)) -> Any:
        with app_state._lock:  # noqa: SLF001
            w = app_state.set_weapon_preset(
                body["weapon"], body["preset"], bool(body.get("enabled", True)))
            return _noted(app_state, {
                "weapon": w.as_json(),
                "presets": app_state.weapon_presets(w.name),
            })

    @api.post("/api/session/delta")
    def set_delta(body: dict = Body(...)) -> Any:
        with app_state._lock:  # noqa: SLF001
            w = app_state.set_delta(
                body["weapon"], body["attachment"], body["field"],
                body.get("op", "add"), body["value"],
            )
            return _noted(app_state, {"weapon": w.as_json()})

    @api.post("/api/session/delta/clear")
    def clear_delta(body: dict = Body(...)) -> Any:
        with app_state._lock:  # noqa: SLF001
            w = app_state.clear_delta(body["weapon"], body["attachment"], body["field"])
            return _noted(app_state, {"weapon": w.as_json()})

    # One attachment is one asset: how it decides hip spread is a setting for
    # every gun that takes it, switched here for all of them at once.
    @api.post("/api/session/shared/spread")
    def set_shared_spread(body: dict = Body(...)) -> Any:
        with app_state._lock:  # noqa: SLF001
            info = app_state.set_shared_spread(
                body["attachment"], body["mode"], body.get("scale"))
            return _noted(app_state, {"shared": info})

    @api.post("/api/session/override")
    def set_override(body: dict = Body(...)) -> Any:
        with app_state._lock:  # noqa: SLF001
            w = app_state.set_override(body["variant"], body["field"], body.get("value"))
            return {"weapon": w.as_json()}

    @api.post("/api/session/bulk")
    def bulk(body: dict = Body(...)) -> Any:
        with app_state._lock:  # noqa: SLF001
            n = app_state.bulk_scale(body["field"], float(body["factor"]), weapons=body.get("weapons"))
            return {"changed": n}

    # `scope=stock` is everything the mod changes; `scope=session` is only what
    # has happened since the open version, which is what the next Save writes.
    @api.get("/api/session/diff")
    def diff(weapon: str | None = Query(None),
             scope: str = Query("stock")) -> Any:
        with app_state._lock:  # noqa: SLF001
            return app_state.diff_against_stock(weapon, scope)

    # Both counts in one round trip: they are shown side by side, and this is
    # refreshed after every committed edit.
    @api.get("/api/session/diff/counts")
    def diff_counts() -> Any:
        with app_state._lock:  # noqa: SLF001
            p = app_state.project
            stock = app_state.diff_against_stock(scope="stock")
            return {
                "stock": stock["count"],
                # How many weapons that is: the Acid Changes sleeve's "whole mod".
                "stockWeapons": len(stock["weapons"]),
                "session": app_state.diff_against_stock(scope="session")["count"],
                "baseVersion": p.base_version if p else None,
            }

    # What one saved version changed against another, by weapon and field
    # name only: the Acid Changes sleeve's "since v35" summary.
    @api.get("/api/session/version-changes")
    def version_changes(older: int = Query(...), newer: int = Query(...)) -> Any:
        return app_state.version_changes(older, newer)

    # Distinct from /session/revert, which rolls back to a saved version. This
    # throws away individual edits without touching the version history.
    @api.post("/api/session/discard")
    def discard_changes(body: dict = Body(...)) -> Any:
        n = app_state.revert(body.get("targets", []), body.get("scope", "stock"))
        return _noted(app_state, {"reverted": n, "session": _session_summary(app_state)})

    # -- crash recovery --------------------------------------------------------

    @api.get("/api/recovery")
    def recovery() -> Any:
        return {"pending": app_state.pending_recovery()}

    @api.post("/api/recovery/restore")
    def recovery_restore(body: dict = Body(...)) -> Any:
        result = app_state.recover(body["modId"])
        return {**result, "session": _session_summary(app_state)}

    @api.post("/api/recovery/discard")
    def recovery_discard(body: dict = Body(...)) -> Any:
        return {"discarded": app_state.discard_recovery(body["modId"])}

    # -- analysis ------------------------------------------------------------

    @api.post("/api/analysis/recoil")
    def recoil(body: dict = Body(...)) -> Any:
        return analysis.recoil(app_state, body)

    @api.post("/api/analysis/burst")
    def burst(body: dict = Body(...)) -> Any:
        return analysis.burst(app_state, body)

    @api.post("/api/analysis/spread")
    def spread(body: dict = Body(...)) -> Any:
        return analysis.spread(app_state, body)

    @api.post("/api/analysis/damage")
    def damage(body: dict = Body(...)) -> Any:
        return analysis.damage(app_state, body)

    @api.post("/api/bots/profile")
    def bots_profile(body: dict = Body(...)) -> Any:
        """What the Bot Warfare fork will do with the open mod's weapons."""
        botcal = app_state.botcal_for(body.get("game"))
        return botcal.panel(app_state, body)

    @api.post("/api/bots/weight")
    def bots_weight(body: dict = Body(...)) -> Any:
        """Hand-set how often bots carry a gun, or a whole weapon class.

        ``value: null`` clears the override rather than setting it to 1.0 --
        different things, because a cleared weapon falls back to its class
        default and a weapon pinned at 1.0 does not.
        """
        value = body.get("value")
        value = None if value is None else float(value)
        if body.get("class"):
            app_state.set_bot_class_weight(body["class"], value)
        else:
            app_state.set_bot_weight(body["weapon"], value)
        return {"overrides": app_state.bot_overrides(),
                "classWeights": app_state.project.bot.get("classWeights") or {}}

    @api.post("/api/bots/settings")
    def bots_settings(body: dict = Body(...)) -> Any:
        """Persist mod-wide calibration mode / pick-lean settings on the open mod."""
        return app_state.set_bot_settings(
            mode=body.get("mode"),
            convergence=body.get("convergence"),
        )

    @api.post("/api/bots/exclude")
    def bots_exclude(body: dict = Body(...)) -> Any:
        """Block or unblock one item for the bots -- §6.1.

        ``weapon`` absent or null means mod-wide. Weapons themselves are not
        excludable; the pick weight is that control, and deliberately cannot
        remove a gun from the game.
        """
        botcal = app_state.botcal_for()

        try:
            app_state.set_bot_exclusion(body.get("weapon"), body["item"],
                                        bool(body.get("on", True)))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"exclusions": app_state.bot_exclusions(),
                "never": sorted(botcal.EXCL_NEVER - {""})}

    @api.get("/api/bots/mod")
    def bots_mod(
        checkGame: bool = Query(True),  # noqa: N803 - camelCase API
        game: str | None = Query(None),
    ) -> Any:
        """What bot mod is on this machine. See codlab/botmod.py and per-game adapters.

        The Bots tab's precondition: without it the tab offered to configure
        bots that need not exist, and said so in the present tense.
        """
        return app_state.bot_mod(check_game=checkGame, game_id=game)

    @api.post("/api/bots/updater")
    def bots_launch_updater() -> Any:
        """Launch Bot Warfare Reborn's standalone updater GUI if installed."""
        from . import botmod
        return botmod.launch_bwr_updater(app_state)

    @api.post("/api/bots/install")
    def bots_install(body: dict = Body(...)) -> Any:
        """Calibrate the bots to the open mod -- §18.

        Generates the table and puts it into the bot pack that is installed,
        replacing that one member and nothing else (``botcal.deploy``; never
        rebuilds the mod). Slow -- the mod's own checks
        compile every script of the pack -- so it is its own route rather
        than part of any refresh.

        Everything that can stop it is a **result, not an error**: a game or a
        queue run that has the pack, a table that does not fit or does not
        compile, a table of a form the game has not been loaded with. Each
        comes back 200 with a ``stage`` and its own sentences, because those
        are the actionable part and a 500 would bury them in a stack trace.
        Only "no mod open" and "no pack to work on" are a 4xx, via SessionError.
        """
        botcal = app_state.botcal_for(body.get("game"))
        return botcal.deploy(app_state, body)

    @api.post("/api/bots/export-gsc")
    def bots_export_gsc(body: dict = Body(...)) -> Any:
        """Export a game's generated bot weapon GSC table (e.g. T4 _bot_weapondata_t4.gsc)."""
        return app_state.export_botcal_gsc(
            game_id=body.get("game"),
            out_path=body.get("path"),
            body=body,
        )

    @api.post("/api/bots/simulate")
    def bots_simulate(body: dict = Body(...)) -> Any:
        """The predicted lobby loadout spread.

        Slow by the standards of the other endpoints (a few seconds for 300
        matches), because it is 18,000 class builds through the mod's own
        pickers. Its own endpoint rather than part of /profile for that reason:
        opening the Bots tab must not pay for it.
        """
        from .games.iw5 import lobbysim
        return lobbysim.panel(app_state, body)

    @api.post("/api/analysis/table")
    def table(body: dict = Body(...)) -> Any:
        return analysis.summary_table(app_state, body)

    # -- install ---------------------------------------------------------------

    @api.get("/api/installed")
    def installed() -> Any:
        return {"installed": [i.as_json() for i in app_state.store.list_installed()]}

    @api.post("/api/install/plan")
    def install_plan(body: dict = Body(...)) -> Any:
        return app_state.plan_install(body["modId"], body.get("version")).as_json()

    @api.post("/api/install")
    def install(body: dict = Body(...)) -> Any:
        return app_state.install(
            body["modId"], body.get("version"),
            acknowledged=bool(body.get("acknowledged", False)),
        ).as_json()

    # Not an install: writes a folder for a server into the workspace and
    # touches nothing in the game.
    @api.post("/api/install/export")
    def export_server_package(body: dict = Body(...)) -> Any:
        return app_state.export_server_package(body["modId"], body.get("version"))

    @api.get("/api/install/status")
    def install_status(since: int | None = Query(None)) -> Any:
        # `since`: the last event the page has, to be handed every report
        # after it (InstallProgress); without it, only the latest state.
        return app_state.install_progress.as_json(since)

    @api.post("/api/uninstall")
    def uninstall(body: dict = Body(...)) -> Any:
        return {"notes": app_state.uninstall(body["game"])}

    @api.post("/api/install/reapply-plutonium")
    def reapply_plutonium(body: dict = Body(default={})) -> Any:
        game_id = str((body or {}).get("game") or "iw5")
        return {"plutoniumPatch": app_state.reapply_plutonium_patch(game_id)}

    # -- driving a running game ------------------------------------------------

    @api.get("/api/game/instances")
    def game_instances() -> Any:
        return {"instances": app_state.game_instances()}

    @api.get("/api/game/settings")
    def game_settings(game: str | None = None) -> Any:
        """Read the user's FOV and mouse sensitivity from config_mp.cfg (IW5 & WaW/T4)."""
        import os as _os
        import re as _re
        g = str(game or (app_state.project.game if app_state.project is not None else "iw5"))
        out: dict[str, Any] = {
            "game": g, "found": False, "path": None,
            "cg_fov": 65.0, "cg_fovScale": 1.0,
            "sensitivity": 5.0, "m_yaw": 0.022, "m_pitch": 0.022,
        }
        paths = app_state.config.paths.get(g)

        def _profile_cfgs(base_dir: Path) -> list[Path]:
            players = base_dir / "players"
            profiles_root = players / "profiles"
            if not profiles_root.is_dir():
                return []
            profile_dirs: list[Path] = []
            active_txt = players / "active.txt"
            if active_txt.is_file():
                try:
                    active_name = active_txt.read_text("utf-8", errors="replace").strip()
                    if active_name and (profiles_root / active_name).is_dir():
                        profile_dirs.append(profiles_root / active_name)
                except OSError:
                    pass
            if not profile_dirs:
                try:
                    profile_dirs = [p for p in sorted(profiles_root.iterdir()) if p.is_dir()]
                except OSError:
                    profile_dirs = []
            mp_hits: list[Path] = []
            sp_hits: list[Path] = []
            for pdir in profile_dirs:
                root_mp = pdir / "config_mp.cfg"
                if root_mp.is_file():
                    mp_hits.append(root_mp)
                mods_dir = pdir / "mods"
                if mods_dir.is_dir():
                    try:
                        for mdir in sorted(mods_dir.iterdir()):
                            if not mdir.is_dir():
                                continue
                            mcfg = mdir / "config_mp.cfg"
                            if mcfg.is_file():
                                mp_hits.append(mcfg)
                    except OSError:
                        pass
                root_sp = pdir / "config.cfg"
                if root_sp.is_file():
                    sp_hits.append(root_sp)
            hits = mp_hits or sp_hits
            if len(hits) > 1:
                # Prefer whichever config_mp.cfg the game wrote most recently
                # (e.g. an active fs_game mod profile such as mods/mp_bwr).
                hits.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return hits

        candidates: list[Path] = []
        bases: list[Path] = []
        if paths:
            for base in (paths.storage, paths.install):
                if base:
                    bases.append(Path(base))
        for bp in bases:
            for rel in ("players/config_mp.cfg", "players2/config_mp.cfg", "players/config.cfg"):
                cand = bp / rel
                if cand.is_file():
                    candidates.append(cand)
            candidates.extend(_profile_cfgs(bp))
        if not candidates and g == "t4":
            local = _os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
            candidates.extend(_profile_cfgs(Path(local) / "Activision" / "CoDWaW"))
        if not candidates:
            return out
        cfg = candidates[0]
        try:
            txt = cfg.read_text("utf-8", errors="replace")
        except OSError:
            return out
        bounds = {
            "cg_fov": (45.0, 120.0),
            "cg_fovScale": (0.5, 2.0),
            "sensitivity": (0.1, 30.0),
            "m_yaw": (0.005, 0.1),
            "m_pitch": (0.005, 0.1),
        }
        for key, (lo, hi) in bounds.items():
            m = _re.search(rf'(?im)^\s*seta?\s+{key}\s+"?([^\s"]+)"?', txt)
            if m:
                try:
                    val = float(m.group(1))
                    if lo <= val <= hi:
                        out[key] = val
                except ValueError:
                    pass
        out["found"] = True
        out["path"] = str(cfg)
        return out

    @api.post("/api/game/console")
    def game_console(body: dict = Body(...)) -> Any:
        return app_state.send_console(body["commands"], pid=body.get("pid"))

    @api.get("/api/game/console/tail")
    def game_console_tail(pid: int | None = None,
                          lines: int = Query(40, ge=1, le=200)) -> Any:
        return app_state.console_tail(pid=pid, lines=lines)

    @api.post("/api/game/console/install-steps")
    def game_console_install_steps(body: dict = Body(...)) -> Any:
        return app_state.send_install_commands(
            body["modId"], body.get("version"), pid=body.get("pid"))

    def _active_game(body: dict) -> str:
        if body.get("game"):
            return str(body["game"])
        if app_state.project is not None:
            return str(app_state.project.game)
        return "iw5"

    @api.post("/api/game/apply")
    def game_apply(body: dict = Body(...)) -> Any:
        return app_state.apply_installed(_active_game(body), pid=body.get("pid"))

    #: The API speaks camelCase; DedicatedOptions is a Python dataclass.
    _SERVER_KEYS = {"mapName": "map_name", "maxClients": "max_clients",
                    "fsGame": "fs_game", "netIp": "net_ip"}

    @api.post("/api/game/client/preview")
    def game_client_preview(body: dict = Body(...)) -> Any:
        return app_state.preview_client(_active_game(body), **_launch_options(body))

    @api.post("/api/game/client")
    def game_client(body: dict = Body(...)) -> Any:
        return app_state.launch_client(_active_game(body), **_launch_options(body))

    def _launch_options(body: dict) -> dict:
        return {k: v for k, v in body.items() if k != "game" and v is not None}

    def _server_options(body: dict) -> dict:
        return {_SERVER_KEYS.get(k, k): v for k, v in body.items()
                if k not in ("game", "preview") and v is not None}

    @api.post("/api/game/dedicated/preview")
    def game_dedicated_preview(body: dict = Body(...)) -> Any:
        return app_state.preview_dedicated(_active_game(body),
                                           **_server_options(body))

    @api.post("/api/game/dedicated")
    def game_dedicated(body: dict = Body(...)) -> Any:
        return app_state.launch_dedicated(_active_game(body),
                                          **_server_options(body))

    # -- weapon models (the Field Unit scope) ------------------------------

    @api.get("/api/weaponart/{game_id}/weapon/{name}")
    def weapon_art(game_id: str, name: str, variant: str | None = Query(None),
                   retry: bool = Query(False)) -> Any:
        return app_state.weapon_art(game_id, name, variant=variant, retry=retry)

    @api.get("/api/weaponart/{game_id}/figure")
    def figure_art(game_id: str, retry: bool = Query(False)) -> Any:
        return app_state.figure_art(game_id, retry=retry)

    @api.get("/api/weaponart/{game_id}/status")
    def weapon_art_status(game_id: str) -> Any:
        return app_state.weapon_art_status(game_id)

    @api.get("/api/weaponart/{game_id}/model/{model}")
    def weapon_model(game_id: str, model: str) -> Any:
        return app_state.weapon_model(game_id, model)

    @api.get("/api/weaponart/{game_id}/fireanim/{anim}")
    def weapon_fire_anim(game_id: str, anim: str) -> Any:
        return app_state.weapon_fire_anim(game_id, anim)

    @api.post("/api/import")
    def import_stock(body: dict = Body(...)) -> Any:
        w = app_state.import_stock(body["game"], force=body.get("force", False))
        return {"count": len(w), "weapons": sorted(w)}

    # -- local field radio (Ordnance Desk theme; reads user's own game IWDs) ---

    @api.get("/api/radio/{game_id}/stations")
    def radio_stations(game_id: str) -> Any:
        if game_id != "t4":
            return {"game": game_id, "available": False, "stations": []}
        try:
            from .games.t4 import radio as t4_radio
        except ImportError:
            return {"game": game_id, "available": False, "stations": []}
        paths = app_state.config.paths.get("t4")
        install = paths.install if paths else None
        stations = t4_radio.list_stations(install)
        return {
            "game": "t4",
            "available": any(s["available"] for s in stations),
            "stations": stations,
        }

    @api.get("/api/radio/{game_id}/stream/{station_id}")
    def radio_stream(game_id: str, station_id: str) -> Any:
        if game_id != "t4":
            raise HTTPException(404, f"No field radio stations for {game_id!r}")
        try:
            from .games.t4 import radio as t4_radio
        except ImportError as exc:
            raise HTTPException(404, f"No field radio stations for {game_id!r}") from exc
        paths = app_state.config.paths.get("t4")
        install = paths.install if paths else None
        if not install or not install.is_dir():
            raise HTTPException(404, "World at War install folder is not configured")
        cache_dir = app_state.adapter("t4").cache_dir
        try:
            wav_path = t4_radio.ensure_station_wav(install, cache_dir, station_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return FileResponse(
            wav_path,
            media_type="audio/wav",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    # -- static ----------------------------------------------------------------

    if (WEB_DIR / "static").exists():
        api.mount("/static", _AskFirst(directory=WEB_DIR / "static"), name="static")

    @api.get("/")
    def index() -> Any:
        if not (WEB_DIR / "index.html").exists():
            raise HTTPException(404, "UI not built")
        return HTMLResponse(_index_html(), headers={"Cache-Control": "no-cache"})

    return api


def _project(state: App):
    if state.project is None:
        raise SessionError("no mod is open")
    return state.project


def _noted(state: App, payload: dict[str, Any]) -> dict[str, Any]:
    """Attach what the app has to tell the user about the request just made --
    an edit that reached more guns than the one it was made on. The page shows
    each sentence once; a response without any carries no key at all."""
    notices = state.take_notices()
    if notices:
        payload["notices"] = notices
    return payload


def _session_summary(state: App) -> dict[str, Any]:
    with state._lock:  # noqa: SLF001 - short read snapshot
        p = state.project
        if p is None:
            return {"open": False}
        mod = state.store.get_mod(p.mod_id)
        return {
            "open": True,
            "modId": p.mod_id,
            "modName": mod.name,
            "game": p.game,
            "baseVersion": p.base_version,
            "dirty": p.dirty,
            "weaponCount": len(p.weapons),
            "proficiencies": {k: v.as_json() for k, v in p.proficiencies.items()},
            "botMode": str(p.bot.get("mode") or "relative"),
            "botConvergence": str(p.bot.get("convergence") or "flat"),
            "versions": [v.as_json() for v in mod.versions],
            "rules": p.rules.as_json(),
        }


def _edge_exe() -> Path | None:
    """Microsoft Edge, where Windows installs it; every Windows 10/11 box has
    one. None anywhere else, or when it has been removed."""
    if sys.platform != "win32":
        return None
    found = shutil.which("msedge")
    if found:
        return Path(found)
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(base)
        if root:
            exe = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if exe.is_file():
                return exe
    return None


def open_app_window(url: str) -> str:
    """Open the UI as its own window rather than a tab.

    ``msedge --app=<url>`` gives a window with no tabs and no address bar,
    which reads as a desktop app. The default browser is the fallback when
    Edge is absent or will not start. Returns which one was used.
    """
    edge = _edge_exe()
    if edge:
        try:
            subprocess.Popen([str(edge), f"--app={url}"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True)
            return "edge-app"
        except OSError:
            pass
    webbrowser.open(url)
    return "browser"


def _open_when_listening(host: str, port: int, timeout: float = 15.0) -> None:
    """Open the window once the port accepts. It used to open before the
    server started, which a tab survives by being slow; an app window into a
    running Edge opens at once and shows a connection error instead."""
    probe = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((probe, port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.2)
    open_app_window(f"http://{probe}:{port}/")


def serve(workspace: str | Path, host: str = "127.0.0.1", port: int | None = None,
          open_browser: bool | None = None, own_window: bool = True,
          on_shutdown_release: Any = None) -> None:
    import uvicorn

    from . import desktop

    api = create_app(workspace)
    state: App = api.state.lab
    port = port or state.config.port
    show = open_browser if open_browser is not None else state.config.open_browser
    # Weapon Lab's own frameless window, which draws the concept's title bar;
    # the Edge app window and then the default browser when it cannot.
    if show and own_window and desktop.available():
        # Acid lets the desktop show above its sticker bar; start in the saved
        # look's transparency mode and toggle live via WindowControls on switch.
        desktop.run(api, host, port, storage=state.config.workspace / "window",
                    fallback=open_app_window, transparent=state.config.theme == "acid",
                    on_shutdown_release=on_shutdown_release)
        return
    if show:
        threading.Thread(target=_open_when_listening, args=(host, port), daemon=True).start()
    run_kwargs: dict[str, Any] = {"host": host, "port": port, "log_level": "warning"}
    if sys.stdout is None or sys.stderr is None:
        run_kwargs["log_config"] = None
    server = uvicorn.Server(uvicorn.Config(api, **run_kwargs))

    def _request_shutdown() -> None:
        if on_shutdown_release is not None:
            try:
                on_shutdown_release()
            except Exception:
                pass
        server.should_exit = True

    api.state.request_shutdown = _request_shutdown
    server.run()
