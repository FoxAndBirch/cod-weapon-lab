"""Reader/writer for the classic Call of Duty plaintext weapon file.

Both engines we target use the same shape, inherited from CoD4::

    WEAPONFILE\\displayName\\WEAPON_FAMAS\\weaponType\\bullet\\damage\\35\\ ...

One line, backslash-delimited, alternating key and value, values often empty.
Round-tripping matters: when we write a modified weapon back we want the diff
against the stock file to be exactly the stats the user changed and nothing
else, so key order and the trailing separator are preserved verbatim.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping

MAGIC = "WEAPONFILE"
SEP = "\\"


class WeaponFileError(ValueError):
    pass


@dataclass(slots=True)
class WeaponFile:
    """An ordered key/value table that remembers how it was written."""

    values: dict[str, str] = field(default_factory=dict)
    #: True when the source ended with a separator, as the shipped files do.
    trailing_sep: bool = True
    magic: str = MAGIC

    # -- dict-ish access ---------------------------------------------------

    def __contains__(self, key: str) -> bool:
        return key in self.values

    def __getitem__(self, key: str) -> str:
        return self.values[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.values[key] = format_value(value)

    def __iter__(self) -> Iterator[str]:
        return iter(self.values)

    def __len__(self) -> int:
        return len(self.values)

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def items(self):
        return self.values.items()

    # -- parsing / serialising --------------------------------------------

    @classmethod
    def parse(cls, text: str) -> "WeaponFile":
        raw = text.strip("\r\n \t")
        if not raw:
            raise WeaponFileError("empty weapon file")
        magic = MAGIC
        if raw.startswith(MAGIC):
            raw = raw[len(MAGIC):]
        else:
            # Some tools emit a different leading token; keep whatever it was so
            # the file we write back looks like the one we read.
            head, sep, rest = raw.partition(SEP)
            if sep and head and not head.isdigit():
                magic, raw = head, sep + rest

        parts = raw.split(SEP)
        # A leading empty element is the separator that follows the magic.
        if parts and parts[0] == "":
            parts = parts[1:]

        # A file ending in a separator and a file whose final value is empty
        # both leave an empty last element, and they are not the same thing:
        #   ...\clipSize\30\          -> ('clipSize','30'), plus a trailing sep
        #   ...\notetrackOverrides\   -> ('notetrackOverrides','')
        # Parity tells them apart. An odd count means that last empty element
        # has no key to pair with, so it is the trailing separator; an even
        # count means it is a genuine empty value. Getting this wrong writes a
        # doubled separator, and the game's parser rejects the file with
        # "Got empty key after key ...".
        trailing = len(parts) % 2 == 1
        if trailing and parts and parts[-1] == "":
            parts = parts[:-1]

        values: dict[str, str] = {}
        for i in range(0, len(parts) - 1, 2):
            key = parts[i]
            if key:
                values[key] = parts[i + 1]
        if len(parts) % 2:
            # A dangling key with nothing after it at all.
            values.setdefault(parts[-1], "")
        return cls(values=values, trailing_sep=trailing, magic=magic)

    @classmethod
    def load(cls, path) -> "WeaponFile":
        from pathlib import Path

        p = Path(path)
        return cls.parse(p.read_text("utf-8", errors="replace"))

    def dumps(self) -> str:
        out = [self.magic]
        for k, v in self.values.items():
            out.append(k)
            out.append(v)
        text = SEP.join(out)
        return text + SEP if self.trailing_sep else text

    def dump(self, path) -> None:
        from pathlib import Path

        Path(path).write_text(self.dumps(), encoding="utf-8", newline="")

    # -- typed views -------------------------------------------------------

    def typed(self, types: Mapping[str, str]) -> dict[str, Any]:
        """Convert to native Python values using a ``field -> type`` mapping."""
        out: dict[str, Any] = {}
        for k, v in self.values.items():
            out[k] = parse_value(v, types.get(k, "string"))
        return out

    def apply(self, stats: Mapping[str, Any],
              ms_fields: frozenset[str] = frozenset()) -> "WeaponFile":
        """Return a copy with ``stats`` written in, leaving key order intact.

        A field whose new value is numerically identical to the old one keeps
        its original text. The shipped files contain things like ``-0`` and
        ``1.000000`` that our formatter would spell differently; without this,
        every weapon would look "changed" and a mod that edits one gun would
        rewrite hundreds of files it never touched.

        ``ms_fields`` are the fields the linker stores as whole milliseconds
        (``oat.millisecond_fields``). A changed one is written with
        :func:`millisecond_text`, so it links to the millisecond meant; an
        unchanged one keeps its text like any other.
        """
        clone = WeaponFile(dict(self.values), self.trailing_sep, self.magic)
        for k, v in stats.items():
            new = format_value(v)
            old = clone.values.get(k)
            if old is not None and old != new and _numerically_equal(old, new):
                continue
            if k in ms_fields and old != new:
                new = millisecond_text(v)
            clone.values[k] = new
        return clone


def parse_value(text: str, kind: str) -> Any:
    """Text -> Python. Unparseable numbers fall back to the raw string."""
    if kind == "string" or kind == "enum":
        return text
    s = text.strip()
    if kind == "bool":
        return s not in ("", "0")
    if s == "":
        return 0 if kind == "int" else 0.0
    try:
        if kind == "int":
            # Some int fields are written as "30.000000".
            return int(float(s))
        if kind == "float":
            return float(s)
    except ValueError:
        return text
    return text


def format_value(value: Any) -> str:
    """Python -> text, matching how the shipped files look.

    The games write floats without trailing zeros (``0.6``, ``1500``, ``-25``),
    so we do too; a value that round-trips to the same text produces a zero-byte
    diff against the stock file.
    """
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return "0"
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        # Trim to something the engine parses identically but reads cleanly.
        s = f"{value:.6f}".rstrip("0").rstrip(".")
        return s or "0"
    if value is None:
        return ""
    return str(value)


def linker_milliseconds(text: str) -> int:
    """The whole milliseconds OAT's linker stores for a seconds value.

    ``InfoStringToStructConverterBase::ConvertMilliseconds`` does
    ``static_cast<unsigned int>(strtof(text) * 1000.0f)``: parsed and
    multiplied in float32, then truncated rather than rounded. The product of
    two float32 is exact in a double, so rounding it back to float32 is exactly
    the float multiply.
    """
    f32 = lambda x: struct.unpack("f", struct.pack("f", x))[0]  # noqa: E731
    return int(f32(f32(float(text)) * f32(1000.0)))


def millisecond_text(value: Any) -> str:
    """Seconds as text that links to the nearest whole millisecond.

    The plain spelling is not always enough: float32 puts some of them a hair
    under the whole number and the linker's truncation takes the millisecond
    off -- 21 of the values from 1 to 3000 ms, ``0.251`` linking as 250,
    ``0.502`` as 501, ``2.001`` as 2000. Those get a microsecond more
    (``0.251001``), well inside the millisecond. A value finer than a
    millisecond goes to the nearest one: the game cannot hold the rest, and
    truncating it would take a millisecond off the rate that was asked for.
    """
    ms = round(float(value) * 1000)
    if ms <= 0:
        return format_value(value)
    for k in range(10):
        text = format_value((ms + k / 1000) / 1000)
        if linker_milliseconds(text) == ms:
            return text
    return format_value(ms / 1000)


def _numerically_equal(a: str, b: str) -> bool:
    """True when two spellings denote the same number (``-0`` vs ``0``)."""
    try:
        return float(a) == float(b)
    except ValueError:
        return False
