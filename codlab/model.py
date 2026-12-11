"""Core data model: master weapons, attachment deltas, and how they compose.

The whole tool rests on one idea. A gun is stored once, in full, as a *master*
(the bare weapon, no attachments). Every attachment is stored once, per gun, as
a *delta*: only the fields it changes, and *how* it changes them. A concrete
in-game variant -- say ``famas_ir_extclip_silencer_mp`` -- is not stored at all.
It is computed: master + delta(ir) + delta(extclip) + delta(silencer).

That is what makes "red dot stats + silencer stats = red dot & silencer stats"
literally true rather than a thing you have to maintain by hand across the many
hundreds of weapon assets Black Ops ships per gun family.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence


class Op(str, Enum):
    """How a delta changes a field.

    ``ADD`` and ``MUL`` are *commutative*: stacking two attachments gives the
    same answer whichever order you stack them in, so a variant's stats never
    depend on how the game happens to spell its name. ``SET`` is not, and is
    only there as an escape hatch -- when two attachments SET the same field the
    composer flags it rather than silently picking a winner.
    """

    ADD = "add"
    MUL = "mul"
    SET = "set"


# Ops are applied in this order, so a delta expressed as "x1.15" means 15% of
# the *base* value regardless of what additive tweaks are also in play.
_OP_ORDER = (Op.SET, Op.MUL, Op.ADD)


@dataclass(frozen=True, slots=True)
class StatChange:
    """One field's worth of change."""

    op: Op
    value: Any

    def apply(self, base: Any) -> Any:
        if self.op is Op.SET:
            return self.value
        if (isinstance(base, (bool, str)) or isinstance(self.value, (bool, str))
                or not isinstance(base, (int, float)) or not isinstance(self.value, (int, float))):
            # Non-numeric fields only support SET; treat anything else as SET so
            # a mis-typed delta degrades to something predictable.
            return self.value
        if self.op is Op.ADD:
            return base + self.value
        if self.op is Op.MUL:
            return base * self.value
        raise AssertionError(self.op)

    def as_json(self) -> dict[str, Any]:
        return {"op": self.op.value, "value": self.value}

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "StatChange":
        return cls(Op(d["op"]), d["value"])


@dataclass(slots=True)
class Delta:
    """The stat changes one attachment makes to one gun.

    ``changes`` is sparse on purpose: a field absent here is inherited from the
    master untouched, so editing the master propagates to every variant.
    """

    attachment: str
    changes: dict[str, StatChange] = field(default_factory=dict)
    note: str = ""

    def set_change(self, field_name: str, op: Op, value: Any) -> None:
        self.changes[field_name] = StatChange(op, value)

    def clear(self, field_name: str) -> None:
        self.changes.pop(field_name, None)

    def as_json(self) -> dict[str, Any]:
        return {
            "attachment": self.attachment,
            "note": self.note,
            "changes": {k: v.as_json() for k, v in self.changes.items()},
        }

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "Delta":
        return cls(
            attachment=d["attachment"],
            note=d.get("note", ""),
            changes={k: StatChange.from_json(v) for k, v in d.get("changes", {}).items()},
        )


@dataclass(slots=True)
class Conflict:
    """Two attachments fought over one field. Surfaced in the UI, not hidden."""

    field: str
    attachments: list[str]
    op: Op
    chosen: Any

    def as_json(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "attachments": self.attachments,
            "op": self.op.value,
            "chosen": self.chosen,
        }


@dataclass(slots=True)
class Composed:
    """A fully-resolved variant: every field, plus how each one got its value."""

    name: str
    attachments: list[str]
    stats: dict[str, Any]
    # field -> list of (attachment, StatChange) that touched it, in apply order
    provenance: dict[str, list[tuple[str, StatChange]]]
    conflicts: list[Conflict]
    # fields forced by a per-variant override rather than by composition
    overridden: list[str] = field(default_factory=list)

    def is_inherited(self, field_name: str) -> bool:
        return field_name not in self.provenance and field_name not in self.overridden

    def as_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "attachments": self.attachments,
            "stats": self.stats,
            "provenance": {
                f: [{"attachment": a, **c.as_json()} for a, c in v]
                for f, v in self.provenance.items()
            },
            "conflicts": [c.as_json() for c in self.conflicts],
            "overridden": self.overridden,
        }


@dataclass(slots=True)
class Weapon:
    """A master weapon plus the per-attachment deltas that ride on top of it."""

    # Base asset name with no attachment tokens, e.g. ``famas_mp``.
    name: str
    # Human label, e.g. "FAMAS".
    display: str = ""
    # Class used only for grouping in the UI, e.g. "assault".
    category: str = ""
    # Full stat table for the bare weapon. Dense: every field the game defines.
    master: dict[str, Any] = field(default_factory=dict)
    # attachment token -> Delta
    deltas: dict[str, Delta] = field(default_factory=dict)
    # Attachment tokens this gun can actually take, in the game's canonical
    # name-ordering. Variant asset names are built by filtering this list.
    attachments: list[str] = field(default_factory=list)
    # Variant names present in the stock game that we could not reproduce by
    # composition; kept verbatim so applying a mod never *loses* a hand-tune.
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    # This weapon's stats are kept in step with another weapon's. Black Ops
    # ships an akimbo gun as two assets -- a right hand and a left hand -- and
    # nobody wants to tune both. The mirror is hidden from the editor and gets
    # the source weapon's stats written into it on export.
    mirror_of: str | None = None
    # Fields the mirror keeps for itself, because they genuinely differ between
    # the two hands (the pair's ammo reserve lives on one of them).
    mirror_except: list[str] = field(default_factory=list)
    # Editor-side hints for the Bot Warfare fork -- currently ``weight``, a
    # manual multiplier on how often bots carry this gun. Deliberately *not*
    # in ``master``: it is not a WeaponDef field and
    # writing it there would put a value the game has no idea about into an
    # exported asset. Living here instead gets it version snapshots, the
    # Changes tab and diff-against-stock for free.
    #
    # A free-form dict rather than a typed field because §6.1's exclusion lists
    # land in the same block, and one key that is sometimes absent beats a
    # second schema migration.
    bot: dict[str, Any] = field(default_factory=dict)

    # -- composition -----------------------------------------------------

    def delta_for(self, attachment: str) -> Delta:
        d = self.deltas.get(attachment)
        if d is None:
            d = self.deltas[attachment] = Delta(attachment)
        return d

    def compose(
        self,
        attachments: Sequence[str],
        *,
        name: str | None = None,
        extra: Mapping[str, Delta] | None = None,
    ) -> Composed:
        """master + delta(a) + delta(b) + ... for the given attachment tokens.

        ``extra`` layers on modifiers that are not attachments and do not live on
        the weapon -- Modern Warfare 3's weapon proficiencies, which are global
        perks rather than per-gun assets. They compose by exactly the same rules,
        so a silenced rifle with the Kick proficiency stacks both without either
        knowing about the other.
        """
        stats: dict[str, Any] = dict(self.master)
        provenance: dict[str, list[tuple[str, StatChange]]] = {}
        conflicts: list[Conflict] = []

        # Only consider attachments this gun actually has a delta for; unknown
        # tokens are ignored rather than being an error, so a schema update that
        # renames a token degrades gracefully.
        layers: dict[str, Delta] = {a: self.deltas[a] for a in attachments if a in self.deltas}
        for token, delta in (extra or {}).items():
            layers[token] = delta
        active = list(layers)

        setters: dict[str, list[str]] = {}
        for op in _OP_ORDER:
            for att in active:
                for fname, change in layers[att].changes.items():
                    if change.op is not op:
                        continue
                    if fname not in stats:
                        # Delta references a field the master does not define.
                        # SET can still create it; ADD/MUL have nothing to work from.
                        if op is not Op.SET:
                            continue
                        stats[fname] = change.value
                    else:
                        stats[fname] = change.apply(stats[fname])
                    provenance.setdefault(fname, []).append((att, change))
                    if op is Op.SET:
                        setters.setdefault(fname, []).append(att)

        for fname, atts in setters.items():
            if len(atts) > 1:
                conflicts.append(Conflict(fname, atts, Op.SET, stats[fname]))

        resolved = name or variant_name(self.name, attachments, self.attachments)
        override = self.overrides.get(resolved)
        overridden: list[str] = []
        if override:
            stats.update(override)
            overridden = sorted(override)

        return Composed(resolved, list(attachments), stats, provenance, conflicts, overridden)

    def compose_all(self, rules: "AttachmentRules | None" = None) -> dict[str, Composed]:
        """Every legal variant of this gun, keyed by in-game asset name."""
        out: dict[str, Composed] = {}
        for combo in (rules or AttachmentRules()).combinations(self.attachments):
            c = self.compose(combo)
            out[c.name] = c
        return out

    # -- derivation ------------------------------------------------------

    def derive_deltas(
        self,
        stock: Mapping[str, Mapping[str, Any]],
        *,
        prefer: Mapping[str, Op] | None = None,
        epsilon: float = 1e-6,
    ) -> "DerivationReport":
        """Infer per-attachment deltas from the stock game's own variant table.

        The games ship every attachment combination fully expanded. Rather than
        make you re-enter that by hand, we read the single-attachment variants
        and subtract the master to recover each attachment's delta. Then we
        check the multi-attachment variants against the composed prediction; any
        field that does not match is recorded as a per-variant override, so that
        importing a game is lossless even where the developers hand-tuned one
        specific combination.
        """
        prefer = prefer or {}
        report = DerivationReport()

        for att in self.attachments:
            vname = variant_name(self.name, [att], self.attachments)
            svals = stock.get(vname)
            if svals is None:
                report.missing_variants.append(vname)
                continue
            delta = Delta(att)
            for fname, sval in svals.items():
                mval = self.master.get(fname)
                if mval is None or _same(mval, sval, epsilon):
                    continue
                if _non_numeric(mval) or _non_numeric(sval):
                    delta.set_change(fname, Op.SET, sval)
                    continue
                op = prefer.get(fname, Op.ADD)
                if op is Op.MUL and mval:
                    delta.set_change(fname, Op.MUL, sval / mval)
                else:
                    delta.set_change(fname, Op.ADD, sval - mval)
            self.deltas[att] = delta
            report.derived[att] = len(delta.changes)

        for vname, svals in stock.items():
            atts = parse_variant(vname, self.name, self.attachments)
            if atts is None or len(atts) < 2:
                continue
            predicted = self.compose(atts, name=vname).stats
            diff = {
                f: v
                for f, v in svals.items()
                if f in predicted and not _same(predicted[f], v, epsilon)
            }
            if diff:
                self.overrides[vname] = diff
                report.residuals[vname] = sorted(diff)

        return report

    # -- serialisation ---------------------------------------------------

    def as_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "display": self.display,
            "category": self.category,
            "attachments": self.attachments,
            "master": self.master,
            "deltas": {k: v.as_json() for k, v in self.deltas.items()},
            "overrides": self.overrides,
            "mirrorOf": self.mirror_of,
            "mirrorExcept": self.mirror_except,
            "bot": self.bot,
        }

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "Weapon":
        return cls(
            name=d["name"],
            display=d.get("display", ""),
            category=d.get("category", ""),
            attachments=list(d.get("attachments", [])),
            master=dict(d.get("master", {})),
            deltas={k: Delta.from_json(v) for k, v in d.get("deltas", {}).items()},
            overrides={k: dict(v) for k, v in d.get("overrides", {}).items()},
            mirror_of=d.get("mirrorOf"),
            mirror_except=list(d.get("mirrorExcept", [])),
            bot=dict(d.get("bot", {})),
        )


@dataclass(slots=True)
class DerivationReport:
    """What ``derive_deltas`` managed to work out, and what it could not."""

    derived: dict[str, int] = field(default_factory=dict)
    missing_variants: list[str] = field(default_factory=list)
    # variant -> fields that composition mispredicted (kept as overrides)
    residuals: dict[str, list[str]] = field(default_factory=dict)

    @property
    def clean(self) -> bool:
        return not self.residuals and not self.missing_variants

    def as_json(self) -> dict[str, Any]:
        return {
            "derived": self.derived,
            "missingVariants": self.missing_variants,
            "residuals": self.residuals,
            "clean": self.clean,
        }


@dataclass(slots=True)
class AttachmentRules:
    """Which attachment combinations the game will actually accept."""

    # Max attachments at once. 0 means unlimited.
    max_count: int = 0
    # Groups where at most one member may be chosen, e.g. all the optics.
    exclusive_groups: list[list[str]] = field(default_factory=list)
    # Explicit pairs that may never appear together.
    incompatible: list[tuple[str, str]] = field(default_factory=list)

    def is_legal(self, combo: Sequence[str]) -> bool:
        if self.max_count and len(combo) > self.max_count:
            return False
        s = set(combo)
        for group in self.exclusive_groups:
            if len(s & set(group)) > 1:
                return False
        for a, b in self.incompatible:
            if a in s and b in s:
                return False
        return True

    def combinations(self, available: Sequence[str]) -> Iterable[tuple[str, ...]]:
        """Every legal subset of ``available``, shortest first, bare gun included."""
        from itertools import combinations as _combinations

        top = self.max_count or len(available)
        for k in range(0, min(top, len(available)) + 1):
            for combo in _combinations(available, k):
                if self.is_legal(combo):
                    yield combo

    def as_json(self) -> dict[str, Any]:
        return {
            "maxCount": self.max_count,
            "exclusiveGroups": self.exclusive_groups,
            "incompatible": [list(p) for p in self.incompatible],
        }

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "AttachmentRules":
        return cls(
            max_count=d.get("maxCount", 0),
            exclusive_groups=[list(g) for g in d.get("exclusiveGroups", [])],
            incompatible=[tuple(p) for p in d.get("incompatible", [])],
        )


# -- variant naming -------------------------------------------------------
#
# Black Ops names variants by splicing attachment tokens into the base name in a
# fixed order: ``famas`` + ir + extclip + silencer -> famas_ir_extclip_silencer_mp.
# Keeping the canonical token order per weapon makes name round-tripping exact.


def variant_name(base: str, attachments: Sequence[str], order: Sequence[str]) -> str:
    """Build the in-game asset name for a combination of attachments."""
    stem, _, suffix = base.rpartition("_")
    if not stem:  # no _mp / _sp suffix
        stem, suffix = base, ""
    wanted = set(attachments)
    chosen = [a for a in order if a in wanted]
    name = "_".join([stem, *chosen])
    return f"{name}_{suffix}" if suffix else name


def parse_variant(name: str, base: str, order: Sequence[str]) -> list[str] | None:
    """Inverse of :func:`variant_name`. ``None`` if ``name`` is not a variant of ``base``."""
    stem, _, suffix = base.rpartition("_")
    if not stem:
        stem, suffix = base, ""
    if name != base and not name.startswith(stem + "_"):
        return None
    middle = name[len(stem) + 1 :] if name != stem else ""
    if suffix:
        if middle == suffix:
            middle = ""
        elif middle.endswith("_" + suffix):
            middle = middle[: -(len(suffix) + 1)]
        else:
            return None
    tokens = [t for t in middle.split("_") if t]
    known = set(order)
    if any(t not in known for t in tokens):
        return None
    return tokens


def _non_numeric(v: Any) -> bool:
    return isinstance(v, (str, bool)) or not isinstance(v, (int, float))


def _same(a: Any, b: Any, eps: float) -> bool:
    if _non_numeric(a) or _non_numeric(b):
        return a == b
    return math.isclose(float(a), float(b), rel_tol=eps, abs_tol=eps)
