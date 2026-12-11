"""Whether two published versions of a song are the same music (#530).

A concert recording is lined up with a version's bars, so it may follow the song to a new
version only when every bar is where it was. Words, repeats, endings and jumps may differ; bars,
their lengths and the tempo may not. Other notes in a bar (a later verse's rhythm, eeron-omat-taskit
#440) keep the bars where they were, so they are only asked about: a person says yes first.

Reads what a publish makes: score.musicxml, timing.json and the parts as the song's row (or
the manifest) names them.
"""
from collections import Counter
from fractions import Fraction
from typing import Dict, List, Sequence, Set, Tuple

from lxml import etree

from .verses import bar_ranges, passes

STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
# Two exports round each point to a millisecond, and the clock to a MIDI tick.
BAR_SECONDS = 0.01


def _owner(parts: Sequence[Dict]):
    """(staff index, voice) -> the part that sings it, parts drawn on one staff told apart."""
    shared = {(p["staff"], str(v)): p["name"] for p in parts if "staff" in p
              for v in p.get("voices") or []}
    alone = {i: p["name"] for i, p in enumerate(parts) if "staff" not in p}
    staves = {p["staff"]: p["name"] for p in parts if "staff" in p}

    def owner(staff: int, voice: str) -> str:
        return shared.get((staff, voice)) or staves.get(staff) or alone.get(staff) or f"staff {staff + 1}"
    return owner


def _sounding(note, shift: int) -> int:
    pitch = note.find("pitch")
    return (int(pitch.findtext("octave")) * 12 + STEPS[pitch.findtext("step")]
            + float(pitch.findtext("alter") or 0) + shift)


def _measures(musicxml: bytes, parts: Sequence[Dict]):
    """Per bar: ({part: Counter of notes}, length, time signature, {part: Counter of slurs},
    {part: [the first line's words]})."""
    owner = _owner(parts)
    bars: List[Tuple[Dict, List, List, Dict, Dict]] = []
    for staff, part in enumerate(etree.fromstring(musicxml).findall("part")):
        division, shift = Fraction(1), 0
        for index, measure in enumerate(part.findall("measure")):
            if index == len(bars):
                bars.append(({}, [Fraction(0)], [], {}, {}))
            notes, length, signature, slurs, words = bars[index]
            at = start = Fraction(0)
            for el in measure:
                if el.tag == "attributes":
                    division = Fraction(el.findtext("divisions") or division)
                    if el.find("transpose") is not None:
                        shift = (int(el.findtext("transpose/chromatic") or 0)
                                 + 12 * int(el.findtext("transpose/octave-change") or 0))
                    if staff == 0:
                        signature += [(t.findtext("beats"), t.findtext("beat-type"))
                                      for t in el.findall("time")]
                elif el.tag in ("backup", "forward"):
                    step = Fraction(el.findtext("duration")) / division
                    at += step if el.tag == "forward" else -step
                elif el.tag == "note":
                    last = Fraction(el.findtext("duration") or 0) / division
                    if el.find("chord") is None:
                        start = at
                        at += last
                    if el.find("pitch") is not None:
                        who = owner(staff, el.findtext("voice") or "1")
                        ties = tuple(sorted(t.get("type") for t in el.findall("tie")))
                        notes.setdefault(who, Counter())[
                            (start, last, _sounding(el, shift), el.find("grace") is not None, ties)] += 1
                        for slur in el.findall("notations/slur"):
                            slurs.setdefault(who, Counter())[(start, slur.get("type"))] += 1
                        words.setdefault(who, []).extend(
                            (start, lyric.findtext("text")) for lyric in el.findall("lyric")
                            if (lyric.get("number") or "1") == "1" and lyric.findtext("text"))
                length[0] = max(length[0], at)
    return bars


def _bar_seconds(timing: Dict) -> Dict[int, float]:
    """How long each bar lasts the first time it is played."""
    played = passes(timing)
    ends = [start for _b, _n, start in played[1:]] + [timing["duration"]]
    return {bar: end - start for (bar, n, start), end in zip(played, ends) if n == 1}


OTHER_BARS = "the score has "   # the stop for another bar count, which add_verses --new-bars lets by


def differences(old: Dict, new: Dict) -> Tuple[List[str], List[str], List[str]]:
    """(what stops a swap, what a person has to say yes to, what is only worth saying) between
    two versions, in words.

    Each is {"musicxml": bytes, "timing": dict, "parts": [{"name", "staff"?, "voices"?}]}."""
    names = [p["name"] for p in old["parts"]], [p["name"] for p in new["parts"]]
    if names[0] != names[1]:
        return [f"the parts are {', '.join(names[1])}; the site has {', '.join(names[0])}"], [], []
    before, after = _measures(old["musicxml"], old["parts"]), _measures(new["musicxml"], new["parts"])
    if len(before) != len(after):
        return [f"{OTHER_BARS}{len(after)} bars; the site's has {len(before)}"], [], []
    wrong: List[str] = []
    changed: List[str] = []
    said: List[str] = []
    lengths = [i for i, (a, b) in enumerate(zip(before, after)) if a[1] != b[1] or a[2] != b[2]]
    if lengths:
        wrong.append(f"bars {bar_ranges(lengths)}: another length or time signature")
    for name in names[0]:
        bars = [i for i, (a, b) in enumerate(zip(before, after)) if a[0].get(name) != b[0].get(name)]
        if bars:
            changed.append(f"{name}, bars {bar_ranges(bars)}: other notes")
        slurs = [i for i, (a, b) in enumerate(zip(before, after)) if a[3].get(name) != b[3].get(name)]
        if slurs:
            said.append(f"{name}, bars {bar_ranges(slurs)}: other slurs")
        words = [i for i, (a, b) in enumerate(zip(before, after)) if a[4].get(name) != b[4].get(name)]
        if words:
            said.append(f"{name}, bars {bar_ranges(words)}: other words on the first line")
    others: Set[int] = {i for i, (a, b) in enumerate(zip(before, after))
                        if {k: v for k, v in a[0].items() if k not in names[0]}
                        != {k: v for k, v in b[0].items() if k not in names[0]}}
    if others:
        changed.append(f"bars {bar_ranges(sorted(others))}: other notes")
    was, now = _bar_seconds(old["timing"]), _bar_seconds(new["timing"])
    tempo = [bar for bar in was if bar in now and abs(was[bar] - now[bar]) > BAR_SECONDS]
    if tempo:
        bar = tempo[0]
        wrong.append(f"bars {bar_ranges(tempo)}: another tempo (bar {bar + 1} lasts {now[bar]:.2f} s; "
                     f"on the site {was[bar]:.2f} s). Match it with the tempo settings on the Publish panel")
    never = [bar for bar in was if bar not in now]
    if never:
        wrong.append(f"bars {bar_ranges(never)}: the site plays them, the new score never does")
    return wrong, changed, said


def word_numbers(musicxml: bytes) -> Dict[int, int]:
    """How many lines of words each bar of a published score has at most (0-based bars)."""
    out: Dict[int, int] = {}
    for part in etree.fromstring(musicxml).findall("part"):
        for bar, measure in enumerate(part.findall("measure")):
            by_voice: Dict[str, Set[str]] = {}
            for note in measure.findall("note"):
                for lyric in note.findall("lyric"):
                    by_voice.setdefault(note.findtext("voice") or "1", set()).add(lyric.get("number") or "1")
            for numbers in by_voice.values():
                out[bar] = max(out.get(bar, 0), len(numbers))
    return out
