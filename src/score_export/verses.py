"""How many times each bar is played, and whether it has that many lines of words (#530).

A bar's first time through sings word line 1, its second line 2, and so on: the singer
(src/sing_song/unroll.py) and the site's player both count rounds bar by bar. So a verse that
is written but never played, or played but never written, shows as a bar whose lines are not
exactly 1 to the number of times it is played.

A line's number alone does not say which verse it is: two voices on one staff may have one line
each, sung at the same time. So lines are counted voice by voice, and a voice with one line in
a bar sings it every time, whatever its number.

``timing`` is a publish's timing.json or a concert recording's: ``points`` of
``[seconds, bar (0-based), beat]`` in the order they are heard.
"""
from collections import Counter
from typing import Dict, List, NamedTuple, Sequence, Set, Tuple

from lxml import etree

from .musescore import part_name


def passes(timing: Dict) -> List[Tuple[int, int, float]]:
    """Each time through a bar, in the order heard: (bar, which time, when it starts).

    A pass the clock gives no time (a recording's last bar before a cut) is no pass."""
    runs: List[List[float]] = []   # [bar, start, end, last beat]
    for seconds, bar, beat in timing["points"]:
        if runs and runs[-1][0] == bar and beat >= runs[-1][3]:
            runs[-1][2:] = [seconds, beat]
        else:
            runs.append([bar, seconds, seconds, beat])
    count: Counter = Counter()
    out = []
    for bar, start, end, _beat in runs:
        if end > start:
            count[bar] += 1
            out.append((int(bar), count[bar], start))
    return out


def rounds(timing: Dict) -> Dict[int, int]:
    """How many times each bar is played."""
    return dict(Counter(bar for bar, _n, _start in passes(timing)))


class Line(NamedTuple):
    """The words of one voice in one bar."""
    part: str
    bar: int            # 0-based
    numbers: Tuple[int, ...]   # the word lines it has there, 1 is the first


def word_lines(mscx_path: str) -> List[Line]:
    """Every voice of every bar that has words, and which lines they stand on."""
    score = etree.parse(mscx_path).getroot().find("Score")
    names = {}
    for index, part in enumerate(score.findall("Part")):
        for staff in part.findall("Staff"):
            names[staff.get("id")] = part_name(part, index)
    out = []
    for staff in score.findall("Staff"):
        for bar, measure in enumerate(staff.findall("Measure")):
            for voice in measure.findall("voice"):
                numbers = {int(words.findtext("no") or 0) + 1 for words in voice.iter("Lyrics")
                           if (words.findtext("text") or "").strip() or words.find("text/*") is not None}
                if numbers:
                    out.append(Line(names.get(staff.get("id"), staff.get("id")), bar,
                                    tuple(sorted(numbers))))
    return out


def bar_ranges(bars: Sequence[int]) -> str:
    """0-based bars as a person reads them: "1-8, 12"."""
    out: List[List[int]] = []
    for bar in sorted(set(bars)):
        if out and bar == out[-1][1] + 1:
            out[-1][1] = bar
        else:
            out.append([bar, bar])
    return ", ".join(f"{a + 1}" if a == b else f"{a + 1}-{b + 1}" for a, b in out)


def _grouped(rows) -> List[str]:
    """One sentence per (part, what is wrong), its bars gathered."""
    groups: Dict[Tuple[str, str], List[int]] = {}
    for part, bar, what in rows:
        groups.setdefault((part, what), []).append(bar)
    return [f"{part}, bar{'s' if len(set(bars)) > 1 else ''} {bar_ranges(bars)}: {what}"
            for (part, what), bars in groups.items()]


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def unheard(lines: Sequence[Line], played: Dict[int, int]) -> List[str]:
    """Where a score has words for more rounds than it plays, in words: a verse nobody hears."""
    return _grouped((line.part, line.bar, f"words for verse {line.numbers[-1]}, but played "
                     f"{_times(played.get(line.bar, 0))}")
                    for line in lines if not played.get(line.bar)
                    or len(line.numbers) > 1 and line.numbers[-1] > played[line.bar])


def wrong_lines(lines: Sequence[Line], played: Dict[int, int]) -> List[str]:
    """Where a round would not be sung to its own verse, in words. Empty when every bar's lines
    are 1 to the times it is played. One line alone is sung every time (a refrain)."""
    rows = []
    for part, bar, numbers in lines:
        times = played.get(bar, 0)
        if numbers != tuple(range(1, times + 1)) and not (times and len(numbers) == 1):
            rows.append((part, bar, f"words on line{'s' if len(numbers) > 1 else ''} "
                                    f"{', '.join(map(str, numbers))}, but played {_times(times)}"))
    return _grouped(rows)


def sung_every_time(lines: Sequence[Line], played: Dict[int, int]) -> List[str]:
    """Words to look at: one line alone, sung each time, where another voice has several or where
    it stands on a later verse's line and the bar is played more than once."""
    most: Dict[int, int] = {}
    for line in lines:
        most[line.bar] = max(most.get(line.bar, 0), len(line.numbers))
    return _grouped([(line.part, line.bar, "one line of words where another voice has "
                      f"{most[line.bar]}; it is sung every time")
                     for line in lines if len(line.numbers) == 1 and most[line.bar] > 1]
                    + [(line.part, line.bar, f"words on line {line.numbers[0]} only; they are sung "
                        f"all {played[line.bar]} times")
                       for line in lines if len(line.numbers) == 1 and most[line.bar] == 1
                       and line.numbers != (1,) and played.get(line.bar, 0) > 1])


def verse_bars(lines: Sequence[Line]) -> Set[int]:
    """The bars whose words differ from round to round."""
    return {line.bar for line in lines if len(line.numbers) > 1}


def recording_doubts(recording: Dict, score: Dict, verses: Set[int]) -> List[str]:
    """Why a concert recording may not show the right verse over this score, in words.

    Both are timings. Looked at only in `verses` (``verse_bars``): elsewhere every round has
    the same words. A round the score does not have, one the recording leaves out, or an
    order the score does not play. A choir that sang verses 1 and 3 looks here the same as
    one that sang 1 and 2, so a person listens wherever a round is left out."""
    order = {(bar, n): i for i, (bar, n, _s) in enumerate(passes(score)) if bar in verses}
    heard = [(bar, n) for bar, n, _s in passes(recording) if bar in verses]
    doubts = []
    extra = [bar for bar, n in heard if (bar, n) not in order]
    if extra:
        doubts.append(f"sings bars {bar_ranges(extra)} more times than the score plays them")
    left_out = [bar for bar, n in order if (bar, n) not in set(heard)]
    if left_out:
        doubts.append(f"sings bars {bar_ranges(left_out)} fewer times than the score plays them")
    places = [order[p] for p in heard if p in order]
    if any(a >= b for a, b in zip(places, places[1:])):
        doubts.append("sings the verse bars in another order than the score plays them")
    return doubts
