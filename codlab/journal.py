"""Crash journal: an append-only record of edits, so a killed process is free.

A session lives entirely in memory until you save a version, and a version is a
4 MB snapshot -- far too heavy to write after every keystroke. So instead of
snapshotting the *state*, this records the *operations*: one short JSON line per
edit, flushed immediately. Killing the process therefore costs nothing, because
every edit is already on disk in a form that can be replayed.

Replay is not a second implementation of anything. Each line names an
:class:`~codlab.app.App` method and its arguments, so recovering a session is
literally opening the same base version and calling the same methods again in
the same order. Anything the app can do, the journal can redo -- including bulk
scales and discards, which depend on the order they happened in.

The journal is deliberately per-mod and deliberately survives a clean exit: if
you close the app with unsaved work, it is still there tomorrow.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

#: Bumped if the line format ever changes shape; older journals are ignored
#: rather than replayed wrongly.
FORMAT = 1

_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(slots=True)
class Pending:
    """A journal with unsaved edits in it, as offered back to the user."""

    mod_id: str
    game: str
    base_version: int
    #: Distinct recorded targets; replay may leave fewer net changes.
    edits: int
    #: Raw journal lines, which can exceed `edits` when a value is set twice.
    lines: int
    #: The log lost its file part way through, so earlier edits may be missing.
    resumed: bool
    started: str
    touched: str
    path: Path

    def as_json(self) -> dict[str, Any]:
        return {
            "modId": self.mod_id,
            "game": self.game,
            "baseVersion": self.base_version,
            "edits": self.edits,
            "lines": self.lines,
            "resumed": self.resumed,
            "started": self.started,
            "touched": self.touched,
        }


class Journal:
    """The on-disk edit log for whichever mod is open."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path: Path | None = None
        #: (mod_id, game, base_version) of the live log, so a file that goes
        #: missing underneath us can be re-headed rather than silently ruined.
        self._header: tuple[str, str, int | None] | None = None

    # -- writing ----------------------------------------------------------

    def _file(self, mod_id: str) -> Path:
        return self.root / (_SAFE.sub("_", mod_id) + ".jsonl")

    def begin(self, mod_id: str, game: str, base_version: int | None,
              resumed: bool = False) -> None:
        """Start a fresh log. Called on open, and again after every save.

        Truncating on save is the point at which the journal stops being needed:
        the state is durable in a version, so anything older is noise that would
        only be replayed on top of itself.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self._file(mod_id)
        self._header = (mod_id, game, base_version)
        header = {"format": FORMAT, "kind": "open", "modId": mod_id, "game": game,
                  "baseVersion": base_version, "at": _now()}
        if resumed:
            header["resumed"] = True
        with self.path.open("w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(header) + "\n")
            f.flush()

    def attach(self, mod_id: str, game: str, base_version: int | None) -> None:
        """Resume appending after replay without rewriting the recovery evidence.

        Unknown, failed and torn entries remain available for diagnosis or a
        later compatible app. Only an explicit save/open/discard resets a log.
        """
        self.path = self._file(mod_id)
        self._header = (mod_id, game, base_version)

    def record(self, kind: str, /, **fields: Any) -> None:
        """Append one edit. Flushed, because the process may not get another
        chance -- a hard kill loses anything still sitting in a buffer.

        The operation name is keyed as ``kind`` and the parameter is
        positional-only, because ``op`` is itself a field an edit carries: a
        delta records ``op="mul"``, and letting the two share a name would
        quietly overwrite the operation with the operator.
        """
        if self.path is None:
            return
        # Append mode would happily recreate a file deleted from under us --
        # workspace housekeeping, a sync client -- but the header would be gone
        # and every line after it unreadable. Re-head it instead, and mark it
        # resumed so a recovery is offered as possibly partial rather than
        # presented as the whole session.
        if self._header is not None and not self.path.exists():
            self.begin(*self._header, resumed=True)
        line = {"kind": kind, **fields}
        try:
            # A crash may leave a torn final line. Preserve it, but start the
            # next operation on its own line so that it remains replayable.
            with self.path.open("ab+") as f:
                f.seek(0, 2)
                if f.tell():
                    f.seek(-1, 2)
                    if f.read(1) != b"\n":
                        f.write(b"\n")
                f.write((json.dumps(line, default=str) + "\n").encode("utf-8"))
                f.flush()
        except OSError:
            # Journalling must never be the reason an edit fails.
            pass

    def clear(self) -> None:
        """Drop the log entirely -- the work is saved, or deliberately thrown away."""
        if self.path is not None and self.path.exists():
            try:
                self.path.unlink()
            except OSError:
                pass
        self.path = None
        self._header = None

    def discard(self, mod_id: str) -> bool:
        p = self._file(mod_id)
        if not p.exists():
            return False
        p.unlink()
        if self.path == p:
            self.path = None
            self._header = None
        return True

    # -- reading ----------------------------------------------------------

    def _entries(self, path: Path) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        header: dict[str, Any] | None = None
        ops: list[dict[str, Any]] = []
        try:
            with path.open(encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        # A kill mid-write can leave a torn last line; every
                        # line before it is still perfectly good.
                        continue
                    # Only the header carries a format stamp, so it cannot be
                    # confused with an edit that happens to be named "open".
                    if "format" in entry:
                        header = entry
                    else:
                        ops.append(entry)
        except OSError:
            return None, []
        if header is None or header.get("format") != FORMAT:
            return None, []
        return header, ops

    @staticmethod
    def _touches(entry: dict[str, Any], index: int) -> tuple:
        """What an entry edits, for counting.

        Committing the same box twice -- and the UI can, a change event on the
        way out of a field and another on the way in -- writes two lines that
        land on one value. Counting lines would tell the user they have five
        recorded targets when only three boxes were touched, so distinct
        targets are counted instead. This is not a count of net differences.
        Whole-session operations have no single target and are never merged.
        """
        kind = entry.get("kind")
        if kind in ("bulk", "revert"):
            return (kind, index)
        return (kind,
                entry.get("weapon") or entry.get("token") or entry.get("variant")
                or entry.get("cls") or "",
                entry.get("attachment") or entry.get("preset") or "",
                entry.get("field") or entry.get("item") or "")

    def pending(self, skip_mod: str | None = None) -> list[Pending]:
        """Every journal that still holds unreplayed edits, newest first."""
        out: list[Pending] = []
        if not self.root.exists():
            return out
        for p in sorted(self.root.glob("*.jsonl")):
            header, ops = self._entries(p)
            if not header or not ops:
                continue
            mod_id = header.get("modId")
            if not mod_id:
                continue
            if skip_mod is not None and mod_id == skip_mod:
                continue
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            out.append(Pending(
                mod_id=mod_id, game=header.get("game", ""),
                base_version=header.get("baseVersion") or 1,
                edits=len({self._touches(e, i) for i, e in enumerate(ops)}),
                lines=len(ops), resumed=bool(header.get("resumed")),
                started=header.get("at", ""),
                touched=datetime.fromtimestamp(mtime, timezone.utc)
                        .isoformat(timespec="seconds"),
                path=p,
            ))
        out.sort(key=lambda x: x.touched, reverse=True)
        return out

    def read(self, mod_id: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        return self._entries(self._file(mod_id))

    def replay(self, mod_id: str) -> Iterator[dict[str, Any]]:
        yield from self.read(mod_id)[1]
