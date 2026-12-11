"""Turning a pile of dumped weapon files into masters + attachment deltas.

Both games name their attachment variants the same way -- base name, then
attachment tokens, then the ``_mp`` suffix -- so the grouping logic is shared.
The token list is supplied per game, because the tokens are the only part that
differs and guessing them from the names alone would fold genuinely separate
weapons (``cz75_auto``, ``briefcase_bomb_defuse``) into families they don't
belong to.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from ..model import Delta, Op, Weapon
from .base import FieldSpec
from .weaponfile import WeaponFile


@dataclass(slots=True)
class ImportReport:
    families: int = 0
    variants: int = 0
    standalone: int = 0
    unreadable: list[str] = field(default_factory=list)
    #: weapons whose multi-attachment variants needed a pinned override
    with_overrides: dict[str, int] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {
            "families": self.families,
            "variants": self.variants,
            "standalone": self.standalone,
            "unreadable": self.unreadable,
            "withOverrides": self.with_overrides,
        }


def derive_token_order(names: Iterable[str], tokens: Iterable[str]) -> list[str]:
    """Work out the order the game splices attachment tokens into a name.

    Every variant name is a witness: ``famas_acog_ft_extclip_silencer_mp`` says
    acog precedes ft precedes extclip precedes silencer. Collecting those pairs
    across the whole corpus and topologically sorting them recovers the exact
    ordering the developers' generator used -- which matters, because a name we
    spell differently is a name that does not exist and a weapon we silently
    fail to write.

    Deriving it beats hardcoding it: a DLC zone that introduces a new token
    slots itself in automatically. Falls back to the declared order for tokens
    the corpus never shows alongside another.
    """
    import itertools
    from collections import Counter, defaultdict

    declared = list(tokens)
    tokenset = set(declared)
    edges: set[tuple[str, str]] = set()
    seen: set[str] = set()
    for name in names:
        present = [p for p in name.split("_") if p in tokenset]
        seen.update(present)
        edges.update(itertools.combinations(present, 2))

    # A contradiction would mean the game is inconsistent; trust the declared
    # order for those rather than inventing one.
    edges = {(a, b) for (a, b) in edges if (b, a) not in edges}

    succ: dict[str, set[str]] = defaultdict(set)
    indeg: Counter[str] = Counter({t: 0 for t in seen})
    for a, b in edges:
        if b not in succ[a]:
            succ[a].add(b)
            indeg[b] += 1

    rank = {t: i for i, t in enumerate(declared)}
    ready = sorted((t for t in seen if indeg[t] == 0), key=lambda t: rank.get(t, 99))
    order: list[str] = []
    while ready:
        n = ready.pop(0)
        order.append(n)
        for m in sorted(succ[n], key=lambda t: rank.get(t, 99)):
            indeg[m] -= 1
            if indeg[m] == 0:
                ready.append(m)
        ready.sort(key=lambda t: rank.get(t, 99))

    # Any token caught in a cycle, plus declared tokens the corpus never used.
    order += [t for t in declared if t not in order]
    return order


def split_variant(stem: str, tokens: set[str], known: set[str]) -> tuple[str, list[str]]:
    """Peel attachment tokens off the end of ``stem`` until a real weapon remains.

    ``famas_acog_ft_silencer`` -> ``("famas", ["acog", "ft", "silencer"])``.
    A stem whose remainder is not itself a known asset is left alone, so a gun
    that merely happens to end in an attachment word is not mangled.
    """
    parts = stem.split("_")
    peeled: list[str] = []
    while len(parts) > 1 and parts[-1] in tokens:
        peeled.insert(0, parts.pop())
        base = "_".join(parts)
        if base in known and not (len(parts) > 1 and parts[-1] in tokens):
            break
    base = "_".join(parts)
    return (base, peeled) if base in known else (stem, [])


def strip_suffix(name: str, suffixes: Sequence[str]) -> tuple[str, str]:
    for s in suffixes:
        if name.endswith("_" + s):
            return name[: -(len(s) + 1)], s
    return name, ""


def build_weapons(
    files: Mapping[str, Path],
    *,
    tokens: Sequence[str],
    fields: Sequence[FieldSpec],
    suffixes: Sequence[str] = ("mp", "sp", "zm"),
    categorise: Callable[[str, WeaponFile], str] | None = None,
    display_for: Callable[[str, WeaponFile], str] | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> tuple[dict[str, Weapon], ImportReport]:
    """Parse every dumped weapon file and fold it into master + delta form."""
    tokenset = set(tokens)
    report = ImportReport()
    # Recover the game's own token ordering from the asset names themselves.
    order = derive_token_order(files, tokens)

    # -- read ------------------------------------------------------------
    parsed: dict[str, WeaponFile] = {}
    total = len(files)
    for i, (name, path) in enumerate(sorted(files.items())):
        if progress and i % 100 == 0:
            progress("Parsing weapon files", i, total)
        try:
            parsed[name] = WeaponFile.load(path)
        except Exception:
            report.unreadable.append(name)
    if progress:
        progress("Parsing weapon files", total, total)

    # -- group -------------------------------------------------------------
    stems: dict[str, tuple[str, str]] = {}  # stem -> (full name, suffix)
    for name in parsed:
        stem, suffix = strip_suffix(name, suffixes)
        stems[stem] = (name, suffix)
    known = set(stems)

    families: dict[str, list[tuple[str, list[str]]]] = {}
    for stem in sorted(stems):
        base, toks = split_variant(stem, tokenset, known)
        families.setdefault(base, []).append((stem, toks))

    # -- convert -----------------------------------------------------------
    types = {f.name: f.type for f in fields}
    prefer = {f.name: Op(f.prefer_op) for f in fields}
    per_variant = {f.name for f in fields if not f.gameplay}

    weapons: dict[str, Weapon] = {}
    for n, (base, members) in enumerate(sorted(families.items())):
        if progress and n % 20 == 0:
            progress("Composing weapons", n, len(families))
        base_full, suffix = stems[base]
        base_wf = parsed.get(base_full)
        if base_wf is None:
            continue

        master = base_wf.typed(types)
        used = [t for t in order if any(t in toks for _, toks in members)]
        w = Weapon(
            name=base_full,
            display=(display_for(base_full, base_wf) if display_for else _pretty(base)),
            category=(categorise(base_full, base_wf) if categorise else "other"),
            master=master,
            attachments=used,
        )

        if len(members) == 1:
            report.standalone += 1
            weapons[base_full] = w
            continue

        # Stock table for this family, keyed by the real asset name.
        stock: dict[str, dict[str, Any]] = {}
        for stem, toks in members:
            full, _ = stems[stem]
            if full == base_full:
                continue
            stock[full] = parsed[full].typed(types)

        w.derive_deltas(stock, prefer=prefer)

        # derive_deltas records every mismatch as an override, cosmetic ones
        # included. Rebuild that set deliberately below so the two kinds stay
        # distinguishable: pinned assets versus genuine stat hand-tunes.
        w.overrides.clear()

        # Asset references legitimately differ per variant; they are not stats,
        # so keep them pinned rather than pretending an attachment "adds" them.
        for delta in w.deltas.values():
            for f in list(delta.changes):
                if f in per_variant:
                    delta.clear(f)
        for vname, vals in stock.items():
            pinned = {f: v for f, v in vals.items() if f in per_variant and master.get(f) != v}
            if pinned:
                w.overrides.setdefault(vname, {}).update(pinned)

        # Re-check residuals now that cosmetic noise is out of the way: whatever
        # composition still mispredicts is a genuine developer hand-tune.
        stat_overrides = 0
        for stem, toks in members:
            full, _ = stems[stem]
            if full == base_full or len(toks) < 2:
                continue
            predicted = w.compose(toks, name=full).stats
            actual = stock[full]
            diff = {
                f: v for f, v in actual.items()
                if f in predicted and f not in per_variant and not _same(predicted[f], v)
            }
            if diff:
                w.overrides.setdefault(full, {}).update(diff)
                stat_overrides += 1
        if stat_overrides:
            report.with_overrides[base_full] = stat_overrides

        report.families += 1
        report.variants += len(members) - 1
        weapons[base_full] = w

    return weapons, report


def _same(a: Any, b: Any, eps: float = 1e-6) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) \
            and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= eps + eps * abs(float(b))
    return a == b


_WORD = re.compile(r"[_\-]+")


def _pretty(stem: str) -> str:
    """``ak74u`` -> ``AK74U``; ``china_lake`` -> ``China Lake``."""
    words = _WORD.split(stem)
    out = []
    for word in words:
        if not word:
            continue
        if len(word) <= 5 and any(c.isdigit() for c in word):
            out.append(word.upper())
        elif len(word) <= 3:
            out.append(word.upper())
        else:
            out.append(word[:1].upper() + word[1:])
    return " ".join(out)


#: Fields an akimbo pair's two halves must keep for themselves.
#:
#: The reserve ammo for both guns is carried on one of them, so copying it
#: across would double the player's ammo. More importantly ``DualWieldWeapon``
#: and ``altWeapon`` are the cross-references that make the pair a pair -- the
#: right hand names the left and vice versa -- so mirroring those would point
#: both halves at the same gun and break the weapon outright.
MIRROR_EXCEPT = [
    "startAmmo", "maxAmmo", "ammoCountClipRelative",
    "DualWieldWeapon", "altWeapon", "displayName", "hideTags",
]


def link_mirrors(
    weapons: dict[str, Weapon],
    *,
    source_suffix: str = "dw",
    mirror_suffix: str = "lh",
    gameplay: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Pair up a game's split akimbo weapons and link them.

    Black Ops ships a dual-wielded pistol as ``<gun>dw`` and ``<gun>lh``. In the
    game they are one weapon in two hands, but the two assets were tuned
    separately and they do not agree -- the akimbo Skorpion's left hand does half
    the damage of its right, and its range stops at 200 units instead of 500.

    Linking makes the left hand follow the right so you only tune one, which is
    almost always what you want. It is not a silent fix, though: the divergence
    that existed in the stock files is returned so the user can see exactly what
    linking is about to overwrite.
    """
    report: list[dict[str, Any]] = []
    for name, w in list(weapons.items()):
        stem, _, suffix = name.rpartition("_")
        if not stem.endswith(source_suffix):
            continue
        base = stem[: -len(source_suffix)]
        mirror_name = f"{base}{mirror_suffix}_{suffix}" if suffix else f"{base}{mirror_suffix}"
        mirror = weapons.get(mirror_name)
        if mirror is None:
            continue

        fields = gameplay if gameplay is not None else set(w.master)
        differs = {
            f: (w.master.get(f), mirror.master.get(f))
            for f in fields
            if f in w.master and f in mirror.master
            and f not in MIRROR_EXCEPT and w.master[f] != mirror.master[f]
        }
        mirror.mirror_of = name
        mirror.mirror_except = list(MIRROR_EXCEPT)
        if "akimbo" not in w.display.lower():
            # Name it after the gun, not the asset: "CZ75 (akimbo)", not "Cz75dw".
            w.display = f"{_pretty(base.rstrip('_'))} (akimbo)"
        report.append({
            "source": name,
            "mirror": mirror_name,
            "diverged": {k: list(v) for k, v in sorted(differs.items())},
        })
    return report


def apply_mirrors(weapons: Mapping[str, Weapon]) -> None:
    """Copy each linked weapon's stats onto its mirror, in place."""
    for w in weapons.values():
        if not w.mirror_of:
            continue
        src = weapons.get(w.mirror_of)
        if src is None:
            continue
        keep = set(w.mirror_except)
        for f, v in src.master.items():
            if f in keep or f not in w.master:
                continue
            w.master[f] = v
        for token, delta in src.deltas.items():
            w.deltas[token] = Delta.from_json(delta.as_json())
