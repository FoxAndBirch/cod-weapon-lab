"""The bot pack that is in the game, as a file: read it, replace its weapon table, put it back.

The Bots tab's calibrate button replaces ONLY the weapon table member of the
pack that is already installed and nothing else, so the bot code in the game
after a calibration is byte-for-byte identical to the code before it. This module is
that operation and everything that guards it. ``codlab/games/iw5/botcal.py`` generates
the table and decides; nothing here knows what a row means.

Why one member can be replaced at all: the mod ships with its function names shortened,
and the shortener keeps every name the table file uses -- ``names.txt`` inside a pack
says of each, "named in maps/mp/bots/_bot_weapondata.gsc, a member another project may
replace after packing". Legacy tables remain the source table. A declared operand
codec keeps a constructive raw-source reference and an unchanged installed decoder;
delivery validates both, then replaces only the staged table member.

Four things are true of every install made from here, and each is a refusal when it
cannot be shown:

* **Only the table differs.** The new pack is the old one with one member replaced; the
  member lists are compared and every other member must be the same bytes.
* **The table meets the pack.** Every call the pack makes into the table finds its
  function, every call the table makes finds one in the pack with room for its
  arguments, and the pack with the new table in it passes the mod's own four script
  passes. A table that calls something the last LOADED table did not call, or asks the
  script pool for more than that table did plus a small allowance, is not installed: it
  becomes a candidate for a load.
* **Nothing else is using the pack.** The write happens under the queue lock,
  with no game or server process and no recovery marker: without the lock a write
  between a verified backup and candidate copy could be silently undone.
* **The pack replaced is kept**, beside it, under its own hash, with a name that does not
  end in ``.iwd`` (the game loads every ``.iwd`` it finds there).

This file must not import ``tools/agentlab/queue.py``: that name shadows the standard
library's ``queue``. The lock below is a copy of ``queue_lock()``'s way of holding the
file, and the check that the two exclude each other lives in ``queue.py --selftest``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

from .botmod import IWD_NAME, TABLE_MEMBER, VERSION_MEMBER, read_identity

#: The shortener's map, carried inside a shortened pack. Its presence is how a pack says
#: which name table it was checked against.
NAMES_MEMBER = "names.txt"

#: Where the headless queue keeps its lock and its recovery marker, under the repo root.
QUEUE_STATE = Path("runs") / "headless-queue"
LOCK_NAME = "queue.lock"
MARKER_NAME = "recovery.json"
#: What this holder writes into the lock, so that a leftover can be told from a queue's.
LOCK_HOLDER = "weapon-lab calibrate"

#: A process whose image name matches is a game or a server: ``queue.py game_processes``,
#: mirrored. Wider than ``gameconsole.PROCESS_NAME`` on purpose -- the launcher counts.
GAME_IMAGE = re.compile(r"plutonium|iw5mp|bootstrapper", re.I)

#: The script pool hands a string n + 5 bytes in 12-byte units, rounded up to a power of
#: two (the engine script pool allocates aligned power-of-two blocks; the census
#: tool's own rule). Every distinct literal of a loaded script is held there once.
POOL_UNIT_BYTES = 12
POOL_STRING_OVERHEAD = 5
#: How far a table's ask may pass that of the table the game was last LOADED with, as a
#: sum of units (one half word). Measuring against the last load, not the last
#: calibration, stops incremental edits from walking pool usage upward.
POOL_ALLOWANCE_UNITS = 16
#: A literal this long takes a half word or more by itself. A new one is a new form
#: whatever the sum says.
POOL_LONG_LITERAL = 92


class PackError(Exception):
    """The pack, or something beside it, is not what this module can work on."""


class Held(Exception):
    """Something else is using the pack. Nothing was written.

    ``what`` is one of ``game``, ``queue``, ``marker``, ``dead-queue``, ``moved``.
    """

    def __init__(self, what: str, detail: str) -> None:
        super().__init__(detail)
        self.what = what
        self.detail = detail


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ GSC as text
#
# Enough of a reader to answer three questions about a script without the compiler: what
# it defines, what it calls with how many arguments, and which strings it holds. It is
# not a parser, and the compile pass below is what a wrong answer here cannot get past.

def gsc_tokens(src: bytes | str) -> Iterator[tuple[str, str]]:
    """``(kind, text)`` over a script: ``code``, ``string`` or ``comment``."""
    s = src.decode("utf-8", errors="replace") if isinstance(src, bytes) else src
    i, n = 0, len(s)
    while i < n:
        if s.startswith("//", i):
            j = s.find("\n", i)
            j = n if j < 0 else j
            yield "comment", s[i:j]
        elif s.startswith("/*", i):
            j = s.find("*/", i + 2)
            j = n if j < 0 else j + 2
            yield "comment", s[i:j]
        elif s[i] == '"':
            j = i + 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            j = min(j + 1, n)
            yield "string", s[i:j]
        else:
            j = i
            while j < n and s[j] != '"' and not s.startswith("//", j) and not s.startswith("/*", j):
                j += 1
            yield "code", s[i:j]
        i = j


def gsc_code(src: bytes | str) -> str:
    """The script with its comments gone and its white space collapsed; strings as written.

    Two tables that differ only in a comment or an indent give the same text, which is
    what lets ``botcal.form_mark`` hash a renderer's output without every reworded header
    comment costing a load.
    """
    out: list[str] = []
    for kind, text in gsc_tokens(src):
        if kind == "comment":
            out.append(" ")
        elif kind == "code":
            out.append(re.sub(r"\s+", " ", text))
        else:
            out.append(text)
    return re.sub(r" +", " ", "".join(out)).strip()


def string_literals(src: bytes | str) -> list[str]:
    """Every string literal of the script, without its quotes, in order, repeats included."""
    return [text[1:-1] for kind, text in gsc_tokens(src) if kind == "string"]


def _blanked(src: bytes | str) -> str:
    """Code only, each string an empty pair of quotes: no brace or comma hides in a string."""
    return "".join('""' if kind == "string" else " " if kind == "comment" else text
                   for kind, text in gsc_tokens(src))


_DEFINITION = re.compile(r"([A-Za-z_]\w*)\s*\(([^()]*)\)\s*\{")
_CALL = re.compile(r"((?:[A-Za-z_][\w\\]*::)?)([A-Za-z_]\w*)\s*\(")
_INCLUDE = re.compile(r"#include\s+([\w\\]+)\s*;")
#: A function of the table named with its file, called or only pointed at.
_TABLE_NAME = re.compile(r"_bot_weapondata::([A-Za-z_]\w*)")
#: Words a parenthesis may follow that are not calls.
_KEYWORDS = frozenset({"if", "for", "foreach", "while", "switch", "return", "wait", "else",
                       "case", "do", "waittillframeend", "break", "continue", "in"})


def _depths(text: str) -> list[int]:
    depth, out = 0, []
    for ch in text:
        out.append(depth)
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
    return out


def functions(src: bytes | str) -> dict[str, int]:
    """``{name: number of parameters}`` for every function the script defines."""
    text = _blanked(src)
    depth = _depths(text)
    out: dict[str, int] = {}
    for m in _DEFINITION.finditer(text):
        if depth[m.start()] == 0 and m.group(1) not in _KEYWORDS:
            out[m.group(1)] = len([p for p in m.group(2).split(",") if p.strip()])
    return out


def includes(src: bytes | str) -> list[str]:
    """The pack members a script includes, as member names."""
    return [m.group(1).replace("\\", "/") + ".gsc" for m in _INCLUDE.finditer(_blanked(src))]


def _argc(text: str, open_paren: int) -> int | None:
    """Arguments of the call whose ``(`` is at ``open_paren``; None if it never closes."""
    depth, commas, seen = 0, 0, False
    for j in range(open_paren, len(text)):
        ch = text[j]
        if ch in "([{":
            seen = seen or depth >= 1
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return commas + 1 if seen else 0
        elif ch == "," and depth == 1:
            commas += 1
        elif not ch.isspace():
            seen = True
    return None


def calls(src: bytes | str) -> list[tuple[str, str, int]]:
    """``(file, name, arguments)`` for every call in the script.

    ``file`` is the member a qualified call names (``maps/mp/x.gsc``), or "" for a bare
    one. Definitions are not calls; a call through a function pointer has no name and is
    not listed.
    """
    text = _blanked(src)
    depth = _depths(text)
    out: list[tuple[str, str, int]] = []
    for m in _CALL.finditer(text):
        name = m.group(2)
        if name in _KEYWORDS:
            continue
        if depth[m.start(2)] == 0:
            continue                    # a definition's own header
        argc = _argc(text, m.end() - 1)
        if argc is None:
            continue
        qual = m.group(1)[:-2].replace("\\", "/") + ".gsc" if m.group(1) else ""
        out.append((qual, name, argc))
    return out


# ------------------------------------------------------------------ the script pool

def pool_units(chars: int) -> int:
    """Units of the script pool one string of ``chars`` characters takes."""
    units = -(-(chars + POOL_STRING_OVERHEAD) // POOL_UNIT_BYTES)
    block = 1
    while block < units:
        block *= 2
    return block


def pool_cost(src: bytes | str) -> dict[str, Any]:
    """What a script's own string literals ask of the script pool.

    Counts every distinct literal, which overstates a little -- a text another loaded
    script already holds costs nothing more -- and is the safe side. What it cannot
    show is in the record every install writes: strings a script makes at run time
    (the lookup's ``strtok`` on a weapon name), array elements, and names.
    """
    texts = sorted(set(string_literals(src)))
    classes: dict[int, int] = {}
    for t in texts:
        u = pool_units(len(t))
        classes[u] = classes.get(u, 0) + 1
    return {
        "literals": len(texts),
        "units": sum(u * n for u, n in classes.items()),
        "classes": {str(u): classes[u] for u in sorted(classes)},
        "long": [t for t in texts if len(t) >= POOL_LONG_LITERAL],
    }


# ------------------------------------------------------------------ a pack

@dataclass(slots=True)
class Pack:
    """An installed or staged pack, read once."""

    path: Path
    sha256: str
    #: The file as it was read, whole. Everything made from a pack is made from these
    #: bytes and never from the path a second time: the queue swaps that file, and a
    #: pack hashed at one moment and unpacked at the next may be two packs.
    raw: bytes = field(repr=False)
    #: Member names in the archive's own order.
    names: list[str]
    #: ``version.txt`` as key and value; empty for a build that carries none.
    identity: dict[str, str] = field(default_factory=dict)
    #: Every ``.gsc`` member's bytes, by member name.
    scripts: dict[str, bytes] = field(default_factory=dict)

    @property
    def shortened(self) -> bool:
        return NAMES_MEMBER in self.names

    @property
    def table(self) -> bytes | None:
        return self.scripts.get(TABLE_MEMBER)

    def others(self) -> dict[str, bytes]:
        return {n: b for n, b in self.scripts.items() if n != TABLE_MEMBER}


def read_pack(path: Path) -> Pack:
    """Open a pack for reading and take what the checks need. Writes nothing."""
    path = Path(path)
    if not path.is_file():
        raise PackError(f"{path} is not there.")
    try:
        raw = path.read_bytes()
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = z.namelist()
            scripts = {n: z.read(n) for n in names if n.lower().endswith(".gsc")}
            ident = read_identity(z.read(VERSION_MEMBER)) if VERSION_MEMBER in names else {}
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        raise PackError(f"{path} cannot be read as a pack ({exc}).") from exc
    for n in names:
        parts = Path(n).parts
        if Path(n).is_absolute() or ".." in parts or ":" in n:
            raise PackError(f"{path} holds a member named {n!r}; refusing to unpack it.")
    return Pack(path=path, sha256=sha256_bytes(raw), raw=raw, names=names, identity=ident,
                scripts=scripts)


# One reviewed source codec; no duplicate numeric parser in Weapon Lab.
OPERAND_DECLARATION = "weapon-operands.json"
OPERAND_HELPER = "maps/mp/bots/_bot_weaponpack.gsc"
OPERAND_CODEC = "weapon-operand-v3-widths"
OPERAND_CODEC_SHA256 = "cf6152b1dcfae7e9a474edb4df3dde35a5436b24a3724fe257b3f1e2a07b7b54"
OPERAND_HELPER_SHA256 = "a8b05e4414827cfea1e4a091a2b7ad69a059fcd1fead757d4a28b6c7159ccc9e"
OPERAND_SHAPE = "logical-api-physical-pool-v1"
OPERAND_REFERENCE = re.compile(rb"(?m)^/\* WEAPON_OPERANDS_[A-Za-z0-9_]+\r?\n")
# Native weapon table format: the member holds the logical table in one comment,
# a data block botnav.dll reads, and a stub. Its codec is botwarfare/tools/weaponblock.py at this sha.
BLOCK_DECLARATION = "weapon-block.json"
BLOCK_CODEC = "weapondata-block-v1"
BLOCK_CODEC_SHA256 = "c00617798dc67d24aba4b45b9cf48ad48b002a2534e63bf45383600ac1d65583"
BLOCK_REFERENCE = re.compile(rb"^/\* BOTCAL-LOGICAL 1\r?\n")


def _source_module(path: Path, expected_sha: str | None = None) -> Any:
    """Load a named checkout source from the SAME bytes whose hash was checked."""
    import types
    raw = path.read_bytes()
    if expected_sha is not None and sha256_bytes(raw) != expected_sha:
        raise PackError(f"The reviewed operand codec is not at {path}.")
    module = types.ModuleType("_weaponlab_" + path.stem)
    module.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), module.__dict__)
    return module


def _operand_codec(pack: Pack, fork: Path) -> tuple[Any, dict[str, Any]] | None:
    """Validate the archive declaration/helper without rereading its mutable path.

    A raw legacy packet may carry an uncalled helper. A packed table without its
    declaration, or a declared codec without its exact helper, always refuses.
    """
    table = pack.table or b""
    try:
        with zipfile.ZipFile(io.BytesIO(pack.raw)) as archive:
            names = archive.namelist()
            if BLOCK_DECLARATION in names:
                return _block_codec(archive, names, table, fork)
            if BLOCK_REFERENCE.search(table):
                raise PackError("The native weapon table has no codec declaration.")
            if OPERAND_DECLARATION not in names:
                if (OPERAND_REFERENCE.search(table) or
                        re.search(rb"maps[\\/]mp[\\/]bots[\\/]_bot_weaponpack\s*::", _blanked(table).encode())):
                    raise PackError("The packed weapon table has no operand codec declaration.")
                return None
            for name in (OPERAND_DECLARATION, OPERAND_HELPER, TABLE_MEMBER):
                if names.count(name) != 1:
                    raise PackError(f"The operand packet needs exactly one {name}.")
            def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
                result: dict[str, Any] = {}
                for key, value in pairs:
                    if key in result:
                        raise PackError("Duplicate operand declaration field.")
                    result[key] = value
                return result
            declaration = archive.read(OPERAND_DECLARATION)
            if len(declaration) > 8192:
                raise PackError("The operand declaration exceeds its bound.")
            contract = json.loads(declaration, object_pairs_hook=unique)
            codec = _source_module(Path(fork).resolve() / "tools" / "weaponpack.py", OPERAND_CODEC_SHA256)
            expected = codec.decoder_contract()
            if (codec.CODEC != OPERAND_CODEC or expected["helper_sha256"] != OPERAND_HELPER_SHA256 or
                    contract != expected):
                raise PackError("The operand codec/helper contract is unknown to this Lab.")
            helper = archive.read(OPERAND_HELPER)
            if pack.shortened:
                if names.count(NAMES_MEMBER) != 1:
                    raise PackError("The shortened operand helper has no unique names map.")
                restore = _source_module(Path(fork).resolve().parent / "tools" / "unshorten.py")
                mapping = restore.parse_map(archive.read(NAMES_MEMBER).decode("ascii"))
                helper = restore.unshorten(helper.decode("utf-8"), mapping, OPERAND_HELPER).encode("utf-8")
            codec.decoder_contract(helper)  # exact restored bytes, including bodies/EOL
            codec.restore_source(table, contract)  # full executable re-encoding equality
            return codec, contract
    except PackError:
        raise
    except (OSError, ValueError, KeyError, UnicodeError, ImportError, SyntaxError, zipfile.BadZipFile) as exc:
        raise PackError(f"The operand packet cannot be verified ({exc}).") from exc


def _block_codec(archive: zipfile.ZipFile, names: list[str], table: bytes, fork: Path) -> tuple[Any, dict[str, Any]]:
    """The native table's codec, validated against the pack it is in: one declaration, no operand codec beside
    it, the reviewed codec source at its sha, its contract, and the installed member restoring exactly."""
    for name in (BLOCK_DECLARATION, TABLE_MEMBER):
        if names.count(name) != 1:
            raise PackError(f"The native weapon table needs exactly one {name}.")
    if OPERAND_DECLARATION in names:
        raise PackError("A pack declares two weapon-table codecs.")
    declaration = archive.read(BLOCK_DECLARATION)
    if len(declaration) > 8192:
        raise PackError("The native table's declaration exceeds its bound.")
    contract = json.loads(declaration)
    codec = _source_module(Path(fork).resolve() / "tools" / "weaponblock.py", BLOCK_CODEC_SHA256)
    if codec.CODEC != BLOCK_CODEC or contract != codec.decoder_contract():
        raise PackError("The native weapon-table codec contract is unknown to this Lab.")
    codec.restore_source(table, contract)  # the stub and block are this logical table's, exactly
    return codec, contract


def _codec_source_sha(contract: Mapping[str, Any] | None) -> str:
    return BLOCK_CODEC_SHA256 if contract is not None and contract.get("codec") == BLOCK_CODEC else OPERAND_CODEC_SHA256


def _delivery_shape(logical: bytes, physical: bytes, contract: Mapping[str, Any] | None) -> dict[str, Any]:
    shape = table_shape(logical)
    if contract is not None:
        shape.update(pool=pool_cost(physical), bytes=len(physical),
                     logical_sha256=sha256_bytes(logical), physical_sha256=sha256_bytes(physical),
                     representation={"schema": OPERAND_SHAPE, "codec": contract["codec"],
                                     "helper_sha256": contract.get("helper_sha256"),
                                     "codec_source_sha256": _codec_source_sha(contract)})
    return shape


@dataclass(frozen=True, slots=True)
class CalibrationTable:
    physical: bytes
    logical: bytes
    old_logical: bytes | None
    shape: dict[str, Any]
    old_shape: dict[str, Any] | None
    codec: dict[str, Any] | None


def prepare_calibration(pack: Pack, raw_source: bytes, fork: Path) -> CalibrationTable:
    """Logical API/rows stay raw; actual strings, checks and swap use staged bytes."""
    installed = _operand_codec(pack, fork)
    if installed is None:
        return CalibrationTable(raw_source, raw_source, pack.table, table_shape(raw_source),
                                table_shape(pack.table) if pack.table is not None else None, None)
    codec, contract = installed
    try:
        old = codec.restore_source(pack.table, contract)
        physical, _ = codec.compact_source(raw_source, contract)
        if codec.restore_source(physical, contract) != raw_source:
            raise PackError("The prepared operand table does not restore exactly.")
    except (ValueError, TypeError, UnicodeError) as exc:
        raise PackError(f"The new table cannot use this installed operand codec ({exc}).") from exc
    receipt = {"schema": OPERAND_SHAPE, "contract": contract,
               "codec_source_sha256": _codec_source_sha(contract),
               "logical_sha256": sha256_bytes(raw_source), "physical_sha256": sha256_bytes(physical),
               "base_logical_sha256": sha256_bytes(old), "base_physical_sha256": sha256_bytes(pack.table)}
    return CalibrationTable(physical, raw_source, old, _delivery_shape(raw_source, physical, contract),
                            _delivery_shape(old, pack.table, contract), receipt)


def _check_physical_table(pack: Pack, table: bytes, fork: Path | None) -> bool:
    """A declared packet can never lose its codec during a direct compile/swap."""
    declared = OPERAND_DECLARATION in pack.names or BLOCK_DECLARATION in pack.names
    candidates = (table, pack.table or b"")
    if not declared and not any(OPERAND_REFERENCE.search(source) or BLOCK_REFERENCE.search(source) or re.search(
            rb"maps[\\/]mp[\\/]bots[\\/]_bot_weaponpack\s*::", _blanked(source).encode()) for source in candidates):
        return False
    if fork is None:
        raise PackError("A packed calibration requires the reviewed mod source codec.")
    installed = _operand_codec(pack, fork)
    if installed is None:
        raise PackError("A legacy packet cannot acquire a codec through one table replacement.")
    codec, contract = installed
    try:
        codec.restore_source(table, contract)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise PackError(f"The replacement is not an exact operand table ({exc}).") from exc
    return True


def table_shape(table: bytes | str) -> dict[str, Any]:
    """What a table defines, what it calls outside itself, and what it asks of the pool.

    ``outside`` is the set a new table may not grow past the last loaded one's: a call
    the game has never been loaded with is code that has never run there, however small.
    """
    own = functions(table)
    outside = sorted({f"{name}/{argc}" for _, name, argc in calls(table) if name not in own})
    return {"functions": dict(sorted(own.items())), "outside": outside,
            "pool": pool_cost(table), "bytes": len(table)}


def link_problems(pack: Pack, new_table: bytes) -> list[str]:
    """Why the pack's other members and ``new_table`` do not meet, one sentence each.

    Read from the bytes on both sides. It catches a renamed or missing function and a
    changed signature in either direction. It cannot catch a call that kept its shape
    and changed its meaning; ``botcal.TABLE_CONTRACT`` is the hand-set number for that.
    """
    problems: list[str] = []
    own = functions(new_table)
    table_file = TABLE_MEMBER
    old = functions(pack.table) if pack.table is not None else {}

    # The pack calling into the table, or naming one of its functions without calling it.
    for member, body in sorted(pack.others().items()):
        reaches_bare = table_file in includes(body)
        for qual, name, argc in calls(body):
            into = qual == table_file or (not qual and reaches_bare and (name in own or name in old))
            if not into:
                continue
            if name not in own:
                problems.append(f"{member} uses {name}() of the table, and the new table "
                                "defines no function of that name.")
            elif argc > own[name]:
                problems.append(f"{member} calls {name}() with {argc} argument(s); the new "
                                f"table's takes {own[name]}.")
        for name in _TABLE_NAME.findall(_blanked(body)):
            if name not in own:
                problems.append(f"{member} uses {name}() of the table, and the new table "
                                "defines no function of that name.")

    # The table calling into the pack.
    reach: dict[str, int] = {}
    for inc in includes(new_table):
        if inc in pack.scripts:
            reach.update(functions(pack.scripts[inc]))
        else:
            problems.append(f"the new table includes {inc}, which this pack does not hold.")
    for qual, name, argc in calls(new_table):
        if qual:
            if qual not in pack.scripts:
                continue                # a stock file: the compile pass is its check
            target = functions(pack.scripts[qual])
            where = qual
        elif name in own:
            target, where = own, "the table itself"
        elif name in reach:
            target, where = reach, "the pack"
        else:
            continue                    # a builtin, or nothing: the compile pass says which
        if name not in target:
            problems.append(f"the new table calls {name}() in {where}, which defines no "
                            "function of that name.")
        elif argc > target[name]:
            problems.append(f"the new table calls {name}() with {argc} argument(s); the one "
                            f"in {where} takes {target[name]}.")
    return sorted(set(problems))


def swap_table(base: Pack, new_table: bytes, out: Path, *, fork: Path | None = None) -> dict[str, Any]:
    """Write ``out``: the pack ``base`` with its table member replaced. Then prove it.

    Every other member is copied as its bytes, under the same name and in the same order,
    with the fixed timestamp ``botwarfare/build.py`` gives every member, so the same
    base and the same table give the same pack. Written to a temporary name beside
    ``out`` and renamed.
    """
    _check_physical_table(base, new_table, fork)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmpname = tempfile.mkstemp(prefix=out.name + ".", suffix=".part", dir=out.parent)
    os.close(fd)
    tmp = Path(tmpname)
    try:
        with (zipfile.ZipFile(io.BytesIO(base.raw)) as zin,
              zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout):
            names = zin.namelist()
            order = names if TABLE_MEMBER in names else names + [TABLE_MEMBER]
            for name in order:
                zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.create_system = 3
                zi.external_attr = 0o644 << 16
                zout.writestr(zi, new_table if name == TABLE_MEMBER else zin.read(name))
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    diff = compare(base.raw, out.read_bytes())
    if diff["only_base"] or diff["only_new"] - {TABLE_MEMBER} or diff["changed"] - {TABLE_MEMBER}:
        out.unlink(missing_ok=True)
        raise PackError("The pack made is not the pack that was there with its table "
                        f"replaced: {_diff_words(diff)}. Nothing was kept.")
    return {"members": len(diff["names"]), "same": len(diff["same"]),
            "changed": sorted(diff["changed"]), "added": sorted(diff["only_new"]),
            "sha256": sha256_file(out)}


def compare(base: bytes, new: bytes) -> dict[str, Any]:
    """Member by member, by bytes: what two packs share and where they part."""
    with zipfile.ZipFile(io.BytesIO(base)) as za, zipfile.ZipFile(io.BytesIO(new)) as zb:
        a, b = za.namelist(), zb.namelist()
        in_new = set(b)
        both = [n for n in a if n in in_new]
        same = {n for n in both if za.read(n) == zb.read(n)}
    return {"names": b, "same": same, "changed": set(both) - same,
            "only_base": set(a) - set(b), "only_new": set(b) - set(a)}


def _diff_words(diff: Mapping[str, Any]) -> str:
    parts = []
    for key, label in (("changed", "changed"), ("only_base", "missing"), ("only_new", "added")):
        if diff[key]:
            parts.append(f"{label} {', '.join(sorted(diff[key]))}")
    return "; ".join(parts) or "nothing differs"


#: The mod's own script passes, as ``botwarfare/build.py check()`` runs them on a staged
#: tree, in its order. Mirrored: if that list grows, a table can pass here and fail a
#: build, which fails safe -- the pack in the game is not built from the tree any more.
SCRIPT_PASSES = (("gsccheck.py", ("{tree}", "bots")), ("gsctool.py", ("{tree}",)),
                 ("localbalance.py", ("{tree}",)), ("canoncheck.py", ("{tree}", "--ships", "{ships}")))


def compile_check(pack: Pack, new_table: bytes, fork: Path, *,
                  timeout: float = 600.0) -> tuple[bool, str]:
    """Does the pack, with ``new_table`` in it, pass the mod's own script passes?

    The pack is unpacked to a temporary folder as it is -- shortened names and all --
    the table is written over its member, and each pass is run on that folder. This is
    what catches a table that will not compile, a jump too long for GSC to make, a call
    to a function this pack renamed, and names that no longer fit the engine's table.
    ``(True, output)`` only if every pass exits 0; a pass that cannot be run is a no.
    """
    try:
        packed = _check_physical_table(pack, new_table, fork)
        logical = None
        if packed:
            codec, contract = _operand_codec(pack, fork)
            logical = codec.restore_source(new_table, contract)
    except (PackError, ValueError, TypeError) as exc:
        return False, str(exc)
    tools = Path(fork) / "tools"
    passes = SCRIPT_PASSES + (("packweigh.py", ("tree", "{tree}")),) if packed else SCRIPT_PASSES
    missing = [name for name, _ in passes if not (tools / name).is_file()]
    if missing:
        return False, ("The mod's checking tools are not here (" + ", ".join(missing)
                       + f" under {tools}), so the table cannot be checked against the pack.")
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    ships = "shortened" if pack.shortened else "ordinary"
    said: list[str] = []
    work = Path(tempfile.mkdtemp(prefix="weaponlab-pack-"))
    tree = work / "pack"
    try:
        with zipfile.ZipFile(io.BytesIO(pack.raw)) as z:
            z.extractall(tree)
        target = tree / TABLE_MEMBER
        target.parent.mkdir(parents=True, exist_ok=True)
        # The exact original literals must compile, even when their string
        # representation would load. No approximation of the compiler's stof boundary.
        steps = passes
        if packed:
            steps = (("packweigh.py", ("file", TABLE_MEMBER, "--src", "{tree}")),) + passes
        target.write_bytes(logical if packed else new_table)
        for index, (name, args) in enumerate(steps):
            if packed and index == 1:
                target.write_bytes(new_table)
            label = "original logical table compile" if packed and index == 0 else name
            argv = [sys.executable, str(tools / name)] + [a.format(tree=tree, ships=ships) for a in args]
            try:
                proc = subprocess.run(argv, cwd=str(fork), env=env, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=timeout,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError) as exc:
                said.append(f"{label}: could not be run ({exc})")
                return False, "\n".join(said)
            out = ((proc.stdout or "") + (proc.stderr or "")).strip()
            said.append(f"{label}: exit {proc.returncode}" + ("\n" + out if out else ""))
            if proc.returncode != 0:
                return False, "\n".join(said)
        return True, "\n".join(said)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ------------------------------------------------------------------ who else is using it

def game_processes() -> list[str]:
    """Every running process the queue would call a game or a server, as ``image pid N``."""
    if os.name != "nt":
        raise PackError("Looking for a running game is supported only on Windows.")
    try:
        result = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], text=True,
                                capture_output=True, check=False, timeout=60,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        raise PackError(f"Could not list running processes ({exc}).") from exc
    if result.returncode != 0:
        raise PackError("Could not list running processes.")
    found: list[str] = []
    for row in csv.reader(result.stdout.splitlines()):
        if len(row) >= 2 and GAME_IMAGE.search(row[0]):
            found.append(f"{row[0]} pid {row[1]}")
    return found


def _lock_content(raw: bytes) -> dict[str, Any] | None:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def pack_lock(state_dir: Path) -> Iterator[dict[str, Any]]:
    """Hold the headless queue's lock for one write to the installed pack.

    The same file, the same byte and the same call as ``queue.py queue_lock()``: the OS
    lock on byte 0 is the ownership, not the file's existence, so a file left by a dead
    process locks nobody out and whoever holds the byte excludes the other.

    Raises :class:`Held` ``queue`` when the byte is taken (a queue run is on, for as long
    as its list runs), and ``dead-queue`` when the byte is free and the file holds a
    queue's words or nothing readable: that file is the sign a person is meant to look
    at before ``queue.py recover``, and it is left exactly as found. A leftover that
    names this holder is this module's own, from a Lab that died mid-write; it is taken
    over, and the yielded dict says so (``leftover``).
    """
    if os.name != "nt":
        raise PackError("Writing the installed pack is supported only on Windows.")
    import msvcrt

    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    lock = state_dir / LOCK_NAME
    padded = False
    fh, existed = _open_lock(lock)
    try:
        if lock.stat().st_size == 0:
            fh.write(b" ")
            fh.flush()
            padded = True
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        fh.close()
        raise Held("queue", f"A run of the test-server queue is on (its lock at {lock} is "
                            "held). It holds the pack for its whole list of jobs.") from exc
    # The byte is ours. What the file held BEFORE that decides whose leftover it was.
    info: dict[str, Any] = {"leftover": False, "path": str(lock)}
    try:
        fh.seek(0)
        before = b"" if padded else fh.read()
        content = _lock_content(before) if before.strip() else None
        if existed and content is not None and content.get("holder") == LOCK_HOLDER:
            info["leftover"] = True
        elif existed:
            # A queue's words, or none that can be read: not this module's to remove. The
            # byte this open added to an empty file is taken back, so it is as found.
            if padded:
                fh.seek(0)
                fh.truncate()
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            fh.close()
            raise Held("dead-queue",
                       f"A lock file of the test-server queue is at {lock} with nothing "
                       "holding it: a queue run died. Somebody has to look before "
                       "`python tools/agentlab/queue.py recover`. It was left as found.")
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps({"pid": os.getpid(), "started_at": utc_now(),
                             "holder": LOCK_HOLDER}).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    except Held:
        raise
    except BaseException:
        _release(fh, lock, msvcrt)
        raise
    try:
        yield info
    finally:
        _release(fh, lock, msvcrt)


def _open_lock(lock: Path) -> tuple[Any, bool]:
    """The lock file, open as ``queue_lock()`` opens it, and whether it was THERE.

    Whether it was there is decided by the open itself, never by a look before it: a
    queue run that ends between a look and an open unlinks the file, the open then makes
    a new one, and a file this call made would be taken for one it found and left behind
    empty, falsely indicating an interrupted run. So: open without creating; if there is
    none, create exclusively, and the file is this call's from birth; if that says
    somebody made one in the meantime, go round again.
    """
    flags = os.O_RDWR | os.O_APPEND | getattr(os, "O_BINARY", 0)
    for _ in range(100):
        try:
            return os.fdopen(os.open(lock, flags), "a+b"), True
        except FileNotFoundError:
            pass
        try:
            return os.fdopen(os.open(lock, flags | os.O_CREAT | os.O_EXCL), "a+b"), False
        except FileExistsError:
            continue
    raise Held("queue", f"The test-server queue's lock at {lock} kept appearing and "
                        "disappearing; a run is starting or ending. Try again.")


def _release(fh: Any, lock: Path, msvcrt: Any) -> None:
    """Unlock, close, unlink, in that order. Only ever called while the byte is ours.

    A queue run that is starting may have the file open by the time it is unlinked, and
    Windows does not delete an open file: the file is then the queue's to write and
    remove, and is left to it.
    """
    try:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        fh.close()
        try:
            lock.unlink()
        except (FileNotFoundError, PermissionError):
            pass


def looks(state_dir: Path, processes: Callable[[], list[str]] | None = None) -> list[Held]:
    """Everything that would stop a write, found without taking the lock or creating a file.

    For saying no early, before anything is generated or compiled: a queue run measures
    servers on this machine, and a compile beside it is not free. The write itself does
    not trust this answer -- :func:`install` takes the lock first and looks again.
    """
    state_dir = Path(state_dir)
    found: list[Held] = []
    running = (processes or game_processes)()
    if running:
        found.append(Held("game", "Running now: " + ", ".join(running) + "."))
    lock = state_dir / LOCK_NAME
    if lock.exists():
        verdict = _probe(lock)
        if verdict is not None:
            found.append(verdict)
    if (state_dir / MARKER_NAME).exists():
        found.append(Held("marker", f"The test-server queue's recovery marker is at "
                                    f"{state_dir / MARKER_NAME}: a job has the pack swapped, "
                                    "or one stopped half way."))
    return found


def _probe(lock: Path) -> Held | None:
    """Whose is an existing lock file? None when it is this module's own leftover.

    Asked by READING it, never by locking it: a byte another process holds cannot be read
    through (Windows refuses the read), and a look that took the lock, however briefly,
    could turn a queue away.
    """
    try:
        raw = lock.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return Held("queue", f"A run of the test-server queue is on (its lock at {lock} is "
                             "held). It holds the pack for its whole list of jobs.")
    content = _lock_content(raw) if raw.strip() else None
    if content is not None and content.get("holder") == LOCK_HOLDER:
        return None
    return Held("dead-queue",
                f"A lock file of the test-server queue is at {lock} with nothing holding "
                "it: a queue run died. Somebody has to look before "
                "`python tools/agentlab/queue.py recover`.")


def backup_name(sha: str) -> str:
    """Where a replaced pack is kept, beside the pack. Never a name ending in ``.iwd``."""
    return f"{IWD_NAME}.bak-{sha[:12]}"


def install(staged: Path, target: Path, base_sha: str, state_dir: Path, *,
            processes: Callable[[], list[str]] | None = None) -> dict[str, Any]:
    """Put ``staged`` where ``target`` is, keeping what was there. Raises and writes nothing
    unless every look passes.

    Order of operations: acquire the lock FIRST, then run all checks inside it
    (checking before the lock leaves a race window), then back up what is
    there, then the write, then the installed file hashed back, then the lock let go.
    ``base_sha`` is the pack ``staged`` was made from; a target that is no longer that
    pack has been changed by somebody since, and is left alone.
    """
    staged, target = Path(staged), Path(target)
    new_sha = sha256_file(staged)
    with pack_lock(state_dir) as lock:
        running = (processes or game_processes)()
        if running:
            raise Held("game", "Running now: " + ", ".join(running) + ".")
        if (Path(state_dir) / MARKER_NAME).exists():
            raise Held("marker", "The test-server queue's recovery marker is there.")
        if sha256_file(target) != base_sha:
            raise Held("moved", "The pack in the game changed while this was being made; it "
                                "is no longer the one the new pack was made from.")
        backup = target.with_name(backup_name(base_sha))
        if backup.exists():
            if sha256_file(backup) != base_sha:
                raise PackError(f"{backup.name} is there and is not the pack its name says. "
                                "Nothing was written.")
            kept = "was already there"
        else:
            shutil.copyfile(target, backup)
            if sha256_file(backup) != base_sha:
                backup.unlink(missing_ok=True)
                raise PackError(f"The copy kept as {backup.name} did not come out as the pack "
                                "that was there. Nothing was written.")
            kept = "written"
        part = target.with_name(target.name + ".weaponlab-part")
        try:
            shutil.copyfile(staged, part)
            if sha256_file(part) != new_sha:
                raise PackError("The new pack did not copy whole. Nothing was written.")
            os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
        if sha256_file(target) != new_sha:
            shutil.copyfile(backup, target)
            raise PackError("The installed file did not read back as the new pack; the pack "
                            f"that was there has been put back from {backup.name}.")
        beside = sorted(p.name for p in target.parent.glob(IWD_NAME + ".bak-*"))
        return {"sha256": new_sha, "backup": backup.name, "backupWas": kept,
                "backupsBeside": len(beside), "leftoverLock": bool(lock["leftover"])}


# ------------------------------------------------------------------ who vouches for it

#: The coordinator's list of packs that passed a plain load, under the repo root.
LOADED_PACKS = Path("headless-queue") / "loaded-packs.json"
#: The queue's job files, each frozen against the installed pack's hash.
JOB_FILES = Path("headless-queue")


def loaded_row(sha: str, repo: Path) -> dict[str, Any] | None:
    """The row of the coordinator's list for this pack, or None."""
    try:
        data = json.loads((Path(repo) / LOADED_PACKS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for row in data.get("packs", []) if isinstance(data, dict) else []:
        if isinstance(row, dict) and row.get("sha256") == sha:
            return row
    return None


def read_records(folder: Path) -> list[dict[str, Any]]:
    """Every record this Lab wrote, oldest first. A record that cannot be read is skipped."""
    out = []
    for f in sorted(Path(folder).glob("*/record.json")) if Path(folder).is_dir() else []:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            out.append(data)
    return sorted(out, key=lambda r: str(r.get("when", "")))


def vouch(pack: Pack, repo: Path, records: Sequence[Mapping[str, Any]], *,
          shape: dict[str, Any] | None = None) -> dict[str, Any]:
    """Who vouches for an installed pack, and which table the game was last LOADED with.

    A pack on the coordinator's list passed a load itself: it is its own root. A pack
    this Lab made from such a pack with only the table replaced is vouched for by that
    lineage, and its root's table is still the measure for the pool -- carried in the
    record, since the root's file may be gone. Lineage holds only while the root is on
    the list TODAY: a row taken off it takes every pack made from that one with it.
    Anything else is not vouched for; the button still adds no code to it, and measures
    against the table it finds.
    """
    row = loaded_row(pack.sha256, repo)
    if shape is None and (OPERAND_DECLARATION in pack.names or BLOCK_DECLARATION in pack.names):
        raise PackError("Packed lineage requires the verified logical/physical table shape.")
    here = shape if shape is not None else (table_shape(pack.table) if pack.table is not None else None)
    if row is not None:
        return {"vouched": True, "how": "loaded", "root": pack.sha256,
                "job": row.get("job", ""), "rootShape": here}
    for rec in reversed(list(records)):
        new = rec.get("new") or {}
        if rec.get("action") == "installed" and new.get("sha256") == pack.sha256:
            root = rec.get("root") or {}
            still = loaded_row(str(root.get("root", "")), repo) if root.get("vouched") else None
            root_shape = root.get("rootShape")
            same_representation = (isinstance(root_shape, dict) and here is not None and
                                   root_shape.get("representation") == here.get("representation"))
            if still is not None and root_shape and same_representation:
                return {"vouched": True, "how": "lineage", "root": root["root"],
                        "job": still.get("job", ""), "rootShape": root["rootShape"]}
            break
    return {"vouched": False, "how": "", "root": "", "job": "", "rootShape": here}


def frozen_jobs(sha: str, repo: Path) -> list[str]:
    """Job files with an approved job that were prepared against this pack.

    The queue refuses a job whose ``expected_original_sha256`` is not the installed
    pack's, so every one of these refuses after the pack is replaced, until the
    coordinator prepares it again. Said on screen; never a reason to refuse a calibration.
    """
    out = []
    folder = Path(repo) / JOB_FILES
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("expected_original_sha256") != sha:
            continue
        jobs = data.get("jobs")
        if isinstance(jobs, list) and any(isinstance(j, dict) and j.get("approved") is True for j in jobs):
            out.append(f.name)
    return out


# ------------------------------------------------------------------ does all of that hold

#: A process that holds the queue's lock the way ``queue.py queue_lock()`` does, until
#: its stdin closes. A stand-in: the check that the REAL queue and this module exclude
#: each other is ``queue.py --selftest``'s, and that file is not this module's to read.
_QUEUE_STAND_IN = """
import json, msvcrt, os, sys
lock = sys.argv[1]
fh = open(lock, "a+b")
if os.path.getsize(lock) == 0:
    fh.write(b" "); fh.flush()
fh.seek(0); msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
fh.seek(0); fh.truncate()
fh.write(json.dumps({"pid": os.getpid(), "started_at": "stand-in"}).encode()); fh.flush()
print("held", flush=True)
sys.stdin.read()
"""


def check_problems() -> list[str]:
    """Every guard above, shown to stop what it is for AND to let a clean write through.

    Made-up packs in a temporary folder; no game, no real queue, nothing under Plutonium.
    Empty when all of it holds. ``tools/check.py`` runs it.
    """
    problems: list[str] = []

    def expect(ok: bool, what: str) -> None:
        if not ok:
            problems.append(what)

    def make(path: Path, members: Mapping[str, bytes]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, body in members.items():
                z.writestr(name, body)
        return path

    reader = (b"bot_cal_row( a, b )\n{\n\treturn a;\n}\n\ninit()\n{\n"
              b"\tt = maps\\mp\\bots\\_bot_weapondata::bot_weapondata_table();\n"
              b"\ts = maps\\mp\\bots\\_bot_weapondata::bot_weapondata_stamp();\n}\n")
    table_a = (b"#include maps\\mp\\bots\\_bot_weaponcal;\n\nbot_weapondata_table( raw )\n{\n"
               b'\tt = [];\n\tt[ "iw5_a" ] = bot_cal_row( 1.0, 2.0 );\n\treturn t;\n}\n\n'
               b'bot_weapondata_stamp()\n{\n\treturn "a v1";\n}\n')
    table_b = table_a.replace(b"1.0, 2.0", b"1.5, 2.5").replace(b"a v1", b"a v2")
    members = {"maps/mp/bots/_bot_weaponcal.gsc": reader, TABLE_MEMBER: table_a,
               "maps/mp/bots/_bot_other.gsc": b"other()\n{\n}\n", VERSION_MEMBER: b"src=made-up\r\n"}

    with tempfile.TemporaryDirectory(prefix="weaponlab-check-") as td:
        root = Path(td)
        storage, state = root / "storage", root / "queue"
        target = make(storage / IWD_NAME, members)
        pack = read_pack(target)
        nobody: Callable[[], list[str]] = lambda: []

        # The text readers, on a table that fits and on three that do not.
        expect(not link_problems(pack, table_b), "a table that fits its pack was refused: "
               + "; ".join(link_problems(pack, table_b)))
        for what, bad in (
                ("a row with a third argument", table_b.replace(b"1.5, 2.5", b"1.5, 2.5, 3.5")),
                ("a renamed stamp function", table_b.replace(b"bot_weapondata_stamp()", b"stampx()"))):
            expect(bool(link_problems(pack, bad)), f"{what} was not caught")
        # A call the loaded table never made is not a misfit; it shows as the set growing.
        more = table_shape(table_b.replace(b"return t;", b"other_thing( t );\n\treturn t;"))["outside"]
        expect(set(table_shape(table_b)["outside"]) == set(table_shape(table_a)["outside"])
               and "other_thing/1" in set(more) - set(table_shape(table_a)["outside"]),
               "a call the loaded table did not make does not show in what a table calls")
        expect(pool_units(91) == 8 and pool_units(92) == 16 and pool_units(188) == 32,
               "the pool's block sizes are not 8, 16 and 32 units at 91, 92 and 188 characters")
        expect(pool_cost(table_a)["literals"] == 2, "a table's literals were miscounted")

        # The swap: one member differs, and a second difference is seen.
        staged = root / "made" / IWD_NAME
        made = swap_table(pack, table_b, staged)
        expect(made["changed"] == [TABLE_MEMBER] and made["same"] == len(members) - 1,
               f"the swap changed {made['changed']} and left {made['same']} of {len(members)} alike")
        two = make(root / "two" / IWD_NAME, {**members, TABLE_MEMBER: table_b,
                                             "maps/mp/bots/_bot_other.gsc": b"other()\n{\n\twait 1;\n}\n"})
        diff = compare(pack.raw, two.read_bytes())
        expect(len(diff["changed"]) == 2, "a second changed member was not seen by compare()")
        new_sha, base_sha = made["sha256"], pack.sha256

        def untouched() -> bool:
            return sha256_file(target) == base_sha and not list(storage.glob(IWD_NAME + ".bak-*"))

        # Each look stops the write and leaves the folder as it was.
        for what, kwargs, setup in (
                ("game", {"processes": lambda: ["iw5mp.exe pid 4242"]}, None),
                ("marker", {"processes": nobody}, lambda: (state.mkdir(parents=True, exist_ok=True),
                                                           (state / MARKER_NAME).write_text("{}"))),
                ("moved", {"processes": nobody}, None)):
            if setup:
                setup()
            try:
                install(staged, target, base_sha if what != "moved" else "0" * 64, state, **kwargs)
                expect(False, f"a write went through with {what} in the way")
            except Held as held:
                expect(held.what == what, f"{what} in the way was reported as {held.what}")
            expect(untouched(), f"with {what} in the way the game folder was changed")
            expect(not (state / LOCK_NAME).exists(), f"with {what} in the way the lock was left behind")
            (state / MARKER_NAME).unlink(missing_ok=True)
        expect([h.what for h in looks(state, lambda: ["iw5mp.exe pid 4242"])] == ["game"],
               "looks() did not report a running game")
        expect(not looks(state, nobody), "looks() reported something on a clean machine")

        if os.name != "nt":
            return problems             # the lock and the write are Windows only

        # Whether a lock file was THERE is decided by the open, not by a look before it.
        # One that somebody makes between this module finding none and making its own is
        # opened as found; one this module made is known as its own.
        state.mkdir(parents=True, exist_ok=True)
        lock = state / LOCK_NAME
        real_open, asked = os.open, []

        def racing_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            asked.append(flags)
            if len(asked) == 2:         # the exclusive create: somebody got there first
                lock.write_text("{}")
            return real_open(path, flags, *args, **kwargs)

        os.open = racing_open
        try:
            fh, existed = _open_lock(lock)
            fh.close()
        finally:
            os.open = real_open
        expect(existed is True and len(asked) == 3,
               f"a lock file made by somebody else in between was not opened as found ({existed}, {len(asked)} opens)")
        lock.unlink()
        fh, existed = _open_lock(lock)
        fh.close()
        expect(existed is False and lock.exists(), "a lock file this module made was not known as its own")
        lock.unlink()
        # A queue run that is starting may have the file open when this module unlinks it:
        # no error, and the file is left to the one that has it open.
        other = None
        try:
            with pack_lock(state):
                other = lock.open("rb")
        except OSError as exc:
            expect(False, f"letting go of the lock raised with another opener on the file: {exc}")
        else:
            expect(lock.exists(), "a lock file another opener holds was removed under it")
        finally:
            if other is not None:
                other.close()
        lock.unlink(missing_ok=True)

        # The queue's lock, held by another process as the queue holds it.
        child = subprocess.Popen([sys.executable, "-c", _QUEUE_STAND_IN, str(lock)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            expect(child.stdout.readline().strip() == "held", "the stand-in queue did not take its lock")
            expect([h.what for h in looks(state, nobody)] == ["queue"],
                   "looks() did not see a lock another process holds")
            try:
                install(staged, target, base_sha, state, processes=nobody)
                expect(False, "a write went through while another process held the queue's lock")
            except Held as held:
                expect(held.what == "queue", f"a held lock was reported as {held.what}")
            expect(untouched(), "with the queue's lock held the game folder was changed")
        finally:
            child.stdin.close()
            child.wait(timeout=30)
        # The stand-in ended holding it, as a killed queue would: its words, nobody's byte.
        left = lock.read_bytes()
        expect(b"stand-in" in left, "the stand-in queue left no lock file behind")
        expect([h.what for h in looks(state, nobody)] == ["dead-queue"],
               "looks() did not tell a dead queue's lock from a live one")
        try:
            install(staged, target, base_sha, state, processes=nobody)
            expect(False, "a write went through over a dead queue's lock")
        except Held as held:
            expect(held.what == "dead-queue", f"a dead queue's lock was reported as {held.what}")
        expect(lock.read_bytes() == left, "a dead queue's lock file was changed or removed")
        expect(untouched(), "over a dead queue's lock the game folder was changed")
        # An empty file nobody holds is nobody's words either: left as found.
        lock.write_bytes(b"")
        try:
            install(staged, target, base_sha, state, processes=nobody)
            expect(False, "a write went through over an empty lock file")
        except Held as held:
            expect(held.what == "dead-queue", f"an empty lock file was reported as {held.what}")
        expect(lock.exists() and lock.read_bytes() == b"", "an empty lock file was changed or removed")
        # This module's own leftover is taken over, the write goes through, and it is gone.
        lock.write_text(json.dumps({"pid": 1, "started_at": "x", "holder": LOCK_HOLDER}))
        expect(not looks(state, nobody), "looks() held this module's own leftover against it")
        done = install(staged, target, base_sha, state, processes=nobody)
        expect(done["leftoverLock"] is True, "its own leftover lock was not reported")

        # The write itself: what was there is kept under its hash, what is there is the new pack.
        backup = storage / backup_name(base_sha)
        expect(sha256_file(target) == new_sha, "after a write the installed file is not the new pack")
        expect(backup.is_file() and sha256_file(backup) == base_sha,
               "the pack that was there was not kept under its own hash")
        expect(not backup.name.endswith(".iwd"), "the kept pack's name ends in .iwd: the game would load it")
        expect(done["backup"] == backup.name and done["backupWas"] == "written", f"install said {done}")
        expect(not lock.exists(), "the lock was left behind after a write")
        expect(not list(storage.glob("*.weaponlab-part")), "a part file was left in the game folder")

        # A clean machine, twice more: each replaced pack is kept, and none is written twice.
        third = root / "third" / IWD_NAME
        third_sha = swap_table(read_pack(target), table_a, third)["sha256"]
        again = install(third, target, new_sha, state, processes=nobody)
        expect(again["leftoverLock"] is False and again["backupsBeside"] == 2,
               f"a clean second write said {again}")
        install(staged, target, third_sha, state, processes=nobody)
        once_more = install(third, target, new_sha, state, processes=nobody)
        expect(once_more["backupWas"] == "was already there" and once_more["backupsBeside"] == 3,
               f"a pack already kept was written again: {once_more}")
    return problems
