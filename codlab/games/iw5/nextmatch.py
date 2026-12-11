"""The lists the bot mod's "Next match" page reads, as the short settings a launcher writes.

The host menu of the bot mod has a page on which the host picks the next map and mode and
that mode's time, score, and rounds-to-win limits (visible only on a local dedicated server).

THE PACK CARRIES NO LIST. Which maps there are, what the modes are called, which rules a
mode has and which numbers the game's own menu offers for each are things the Play locally
panel already knows. A table of them inside the pack was drafted and thrown away on the day
the pack outgrew the two megabytes of bytecode a level load may compile. So the launcher
hands them over: ``page_sets`` turns the lists into one family of short settings for the
session's server.cfg, and ``botwarfare/src/maps/mp/bots/_bot_nextmatch.gsc`` reads them one
at a time when the page is drawn. The names are that file's (its header is the other half
of this description) and ``page_sets`` is THE ONE PLACE on this side that knows them.

The same settings are the page's lock. The pack shows the page only where the count
``bots_nm_n`` is there and is not nought (and the server listens on this PC alone), so a
server whose launcher wrote no list has no page. Nothing here is written for a server that
is not the Lab's own.

Two limits are the engine's and are why the settings are few and short:

* a server holds 4,096 settings and the next new name ends it (iw5mp.exe 0x5be740:
  ``cmp eax, 0x1000`` on the count at 0x59ccdd8, then the error routine with code 0 and
  "Can't create dvar '%s': %i dvars already exist"). So ONE setting an entry, an id and its
  name together: 52 maps and 11 modes are 65 settings, not 128.
* a long text is the script string pool's known danger. One short text an entry, never one
  setting with everything in it.

What a row of the page may be is decided here:

* ``RULES``: the rules the page exposes (time, score, and rounds), in the order the pack
  numbers them; round cap and lives remain in the web panel.
* ``SHOWN``: for each mode, the rules a server has been SHOWN to hold and to end a match on
  when a script sets them after a load. A rule row is written for those and for no other,
  so a row never promises what the game then does not do.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Mapping

#: Every setting of the page is this stem and a short name (tools/dvars.py FAMILIES).
STEM = "bots_nm_"
#: How many maps were listed: the one setting of the family the pack names whole.
COUNT = STEM + "n"
#: The page's file inside the pack. A pack without it reads none of these settings.
PACK_FILE = "maps/mp/bots/_bot_nextmatch.gsc"

#: The page's rule rows r = 1, 2, 3 as the pack counts them: the Lab's rule keys, which are
#: also the last part of the server's own setting scr_<mode>_<key>.
RULES = ("timelimit", "scorelimit", "winlimit")

#: mode -> the rules of it the page gets a row for. Only rules verified on a live
#: server to HOLD across map loads AND END a match when set by script are shown:
#: a time limit of 1 set by a script ended a Team Deathmatch match by the game's own end and
#: was still 1 two loads later with Domination between; a score limit of 10 set by a script
#: ended a Domination match at 10 and was still 10 at the next load. Every other rule of every
#: mode is unshown and gets no row (Search and Destroy and rounds to win above all).
SHOWN: dict[str, tuple[str, ...]] = {"war": ("timelimit",), "dom": ("scorelimit",)}

#: Maps excluded from the Next Match menu (mp_test is a developer map that may not
#: exist in every player's install).
LEFT_OUT = ("mp_test",)

#: The longest text of a row. A menu row is one line of the screen, and a short text is the
#: only kind the script's string pool is known to bear.
TEXT_MOST = 40
_ID = re.compile(r"^[A-Za-z0-9_]{1,40}$")
_TEXT_BAD = re.compile(r'[";\\\r\n\x00-\x1f]')


class NextMatchError(ValueError):
    pass


def number_text(value: Any) -> str:
    """A choice as the page shows it and as the server takes it: 10, 2.5, never 10.0."""
    number = float(value)
    return str(int(number)) if number == int(number) else f"{number:g}"


def _text(value: Any, what: str) -> str:
    # One blank between words and none at the ends: the pack takes a setting apart by blanks.
    text = " ".join(str(value).split())
    if not text or len(text) > TEXT_MOST or _TEXT_BAD.search(text) or "," in text:
        raise NextMatchError(f"{what} {str(value)!r} cannot be a row of the page: a text of 1 to "
                             f"{TEXT_MOST} characters with no quote, semicolon, comma or backslash")
    return text


def _id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise NextMatchError(f"{what} {value!r} is not an id")
    return value


def page_lists(maps: Mapping[str, str], modes: Mapping[str, str],
               rules_for: Callable[[str], Iterable[Mapping[str, Any]]],
               shown: Mapping[str, tuple[str, ...]] | None = None) -> dict[str, Any]:
    """What the page lists, from the launcher's and the panel's own lists.

    maps   [(id, name)], by NAME: the page is fifty-odd rows walked with two keys, and a host
           looks for Dome under D, not for mp_dome behind mp_derail
    modes  [(id, name, {r: (label, key, [choices])})] in the panel's order; r is the rule's
           row number 1 to 3, there only for a rule ``shown`` gives the mode, with the
           panel's label for it and the game's own menu choices
    """
    shown = SHOWN if shown is None else shown
    listed = sorted(((_id(key, "the map"), _text(name, "the map name")) for key, name in maps.items()
                     if key not in LEFT_OUT),
                    key=lambda pair: (pair[1].lower(), pair[0]))
    if not listed:
        raise NextMatchError("no map to list")
    stray = sorted(set(shown) - set(modes))
    if stray:
        raise NextMatchError(f"SHOWN names {stray}, which the launcher does not offer as a mode")
    out = []
    for mode, name in modes.items():
        have = {rule["key"]: rule for rule in rules_for(mode)}
        rows = {}
        for wanted in shown.get(mode, ()):
            if wanted not in RULES:
                raise NextMatchError(f"SHOWN gives {mode} the rule {wanted!r}, which is no row of the page")
            if wanted not in have:
                raise NextMatchError(f"SHOWN gives {mode} the rule {wanted!r}, which the panel does not have for it")
            choices = [number_text(c) for c in have[wanted]["choices"]]
            if not choices:
                raise NextMatchError(f"the panel has no menu choices for {mode}'s {wanted}; a row "
                                     "with nothing to step through is not written")
            rows[RULES.index(wanted) + 1] = (_text(have[wanted]["label"], "the rule label"), wanted, choices)
        out.append((_id(mode, "the mode"), _text(name, "the mode name"), rows))
    if not out:
        raise NextMatchError("no mode to list")
    return {"maps": listed, "modes": out}


def page_sets(lists: Mapping[str, Any]) -> dict[str, str]:
    """The settings a session's server.cfg carries for the page: THE scheme, and nowhere else.

    bots_nm_n     how many maps
    m<i>          map i: its id, one blank, its name            "mp_dome Dome"
    g             how many modes
    g<i>          mode i: its id, one blank, its name           "dom Domination"
    r<i>_<r>      rule r of mode i: its key (the setting is scr_<mode>_<key>), one blank, its
                  choices with commas between, one blank, its label
                                                                "timelimit 0,5,10,20,30 Match time"

    ONE setting an entry: an id and its name share one, because a setting is one of the 4,096
    a server has. Nothing is written for a rule a mode has no row for: the pack reads an
    absent setting as empty and draws no row.
    """
    sets = {COUNT: str(len(lists["maps"]))}
    for i, (key, name) in enumerate(lists["maps"]):
        sets[f"{STEM}m{i}"] = f"{key} {name}"
    sets[STEM + "g"] = str(len(lists["modes"]))
    for i, (key, name, rules) in enumerate(lists["modes"]):
        sets[f"{STEM}g{i}"] = f"{key} {name}"
        for r, (label, rule, choices) in sorted(rules.items()):
            sets[f"{STEM}r{i}_{r}"] = f"{rule} {','.join(choices)} {label}"
    return sets


def page_rows(sets: Mapping[str, str], mode: int = 0) -> list[str]:
    """The page's rows, top to bottom, as the pack's nm_rows builds them from these settings
    with nothing picked yet: what the host reads when he first opens the page. For a dry
    run's printout and for the check that the settings say what the lists said; the pack's
    file is the page, this is its reading in Python."""
    def after(name: str, n: int) -> str:
        # nm_after: the text after the first n words, one blank between words
        return " ".join(sets.get(STEM + name, "").split(" ")[n:])

    rows = ["Play it now", "Play it after this match", f"Mode: {after(f'g{mode}', 1)}"]
    for r in (1, 2, 3):
        if sets.get(f"{STEM}r{mode}_{r}", ""):
            rows.append(f"{after(f'r{mode}_{r}', 2)}: Game's own")
    # No row's text is built from two things that change: each different text a row shows
    # takes one of 599 slots a level has, so the pick stands as a fixed row and a bare name.
    rows += ["Picked map:", "this map again"]
    return rows + [after(f"m{i}", 1) for i in range(int(sets.get(COUNT, "0") or 0))]
