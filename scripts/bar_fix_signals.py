#!/usr/bin/env python3
"""Score each pitch-only `bar` fix by signals of a wrong fix (#517).

Starts from the list `pitch_only_bar_fixes.py` makes and adds, per changed note:

- repeat:   the new pitch repeats the note before or after it, the scan's did not
- why_chord: the reason talks about a chord or a note "over" another
- lower:    the staff is not the first part its printed staff became
- sib_new:  another part of the same printed staff sounds the new pitch then
- sib_old:  another part of the same printed staff sounds the scan's pitch then
- marked:   homr marked the bar as unsure (a red mark) in `scanned.mscx`
- unmark:   fixes.json answers a red mark on the bar
- invented: a new pitch is nowhere in what the scan read on that printed staff then
- leap:     a note moves by two semitones or more (not an accidental)
- pair:     a `bar` fix on another part of the same printed staff and bar (a swap)

    .venv/bin/python scripts/bar_fix_signals.py [songs_dir] [--tsv]
"""
import json
import os
import re
import sys
from fractions import Fraction as F

from lxml import etree

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.pitch_only_bar_fixes import collect  # noqa: E402
from src.clean_score.utils.score_fixes import _siblings  # noqa: E402

LEN = {"long": F(4), "breve": F(2), "whole": F(1), "half": F(1, 2), "quarter": F(1, 4),
       "eighth": F(1, 8), "16th": F(1, 16), "32nd": F(1, 32), "64th": F(1, 64),
       "128th": F(1, 128), "256th": F(1, 256)}
WHY_CHORD = re.compile(r"\b(chord|over|dyad|stem)\b", re.I)


def _dur(el, ratio):
    base = LEN.get(el.findtext("durationType") or "", None)
    if base is None:
        return F(0)
    d, add = base, base
    for _ in range(int(el.findtext("dots") or 0)):
        add /= 2
        d += add
    return d * ratio


GRACE = {"acciaccatura", "appoggiatura", "grace4", "grace16", "grace32", "grace8after",
         "grace16after", "grace32after"}


def bar_events(root, staff, measure, first_voice=False):
    """[(onset, end, [pitches])] for the chords of one staff's bar, every voice.

    `first_voice` reads only the first voice, the one a fix's `from` and `to` index.
    A grace chord takes no time: it is listed, starting and ending where it stands.
    """
    staves = [s for s in root.findall(".//Score/Staff") if s.get("id") == str(staff)]
    if not staves:
        return []
    bars = staves[0].findall("Measure")
    if not 1 <= measure <= len(bars):
        return []
    out = []
    bar = bars[measure - 1]
    voices = bar.findall("voice") or [bar]
    if first_voice:
        voices = voices[:1]
    for voice in voices:
        t, ratio, tuplets = F(0), F(1), {}
        for el in voice:
            if el.tag == "Tuplet":
                r = F(int(el.findtext("normalNotes") or 1), int(el.findtext("actualNotes") or 1))
                tuplets[el.get("id")] = r
                ratio = r
            elif el.tag == "endTuplet":
                ratio = F(1)
            elif el.tag == "location":
                t += F(el.findtext("fractions") or "0")
            elif el.tag in ("Chord", "Rest"):
                r = tuplets.get(el.findtext("Tuplet"), ratio)
                d = F(0) if any(c.tag in GRACE for c in el) else _dur(el, r)
                if el.tag == "Chord":
                    out.append((t, t + d, [int(n.findtext("pitch")) for n in el.findall("Note")]))
                t += d
    return out


def _read_at(events, ev):
    """Every pitch the events sound while `ev` sounds."""
    a, b = ev[0], ev[1]
    return {p for s, t, ps in events if _overlaps(s, t, a, b) for p in ps}


def _overlaps(s, t, a, b):
    """Whether [s, t) and [a, b) sound together; a grace chord (s == t) is an instant."""
    if s == t or a == b:
        return (a <= s < b or s == a) if s == t else s <= a < t
    return s < b and t > a


def _marked(scanned, printed, measure):
    if scanned is None or printed is None:
        return None
    staves = [s for s in scanned.findall(".//Score/Staff") if s.get("id") == str(printed)]
    if not staves:
        return None
    bars = staves[0].findall("Measure")
    if not 1 <= measure <= len(bars):
        return None
    bar = bars[measure - 1]
    if any((e.findtext("text") or "").startswith("⚠") for e in bar.iter("StaffText")):
        return True
    return any(c.get("r") == "255" and c.get("g") == "0" for c in bar.iter("color"))


def _printed(root, staff, measure):
    from src.clean_score.lyric_txt import _read_lyrics_staff_map, _read_lyrics_system_map
    maps = [e["map"] for e in _read_lyrics_system_map(root) or []
            if e["start"] <= measure <= e["end"]] or [_read_lyrics_staff_map(root)]
    for key, outs in maps[0].items():
        if staff in outs:
            return int(key)
    return None


def _load(path):
    try:
        return etree.parse(path, etree.XMLParser(huge_tree=True)).getroot()
    except (OSError, etree.XMLSyntaxError):
        return None


def signals(songs_dir):
    rows = collect(songs_dir)
    cache = {}
    for r in rows:
        sd = os.path.join(songs_dir, r["song"])
        if r["song"] not in cache:
            fixes = json.load(open(os.path.join(sd, "fixes.json"), encoding="utf-8"))
            cache[r["song"]] = (_load(os.path.join(sd, "scanned_cleaned.mscx")),
                                _load(os.path.join(sd, "scanned.mscx")), fixes)
        cleaned, scanned, fixes = cache[r["song"]]
        e = fixes[r["entry"]]
        st, m = e["staff"], e["measure"]
        to = [t["pitches"][0] for t in e["to"]]
        sib = [s for s in (_siblings(cleaned, st, m) if cleaned is not None else []) if s != st]
        own = bar_events(cleaned, st, m, first_voice=True) if cleaned is not None else []
        sib_ev = [ev for s in sib for ev in bar_events(cleaned, s, m)]
        r["lower"] = bool(sib) and st > min(sib)
        r["shared"] = bool(sib)
        r["why_chord"] = bool(WHY_CHORD.search(r["why"]))
        printed = _printed(cleaned, st, m) if cleaned is not None else None
        r["marked"] = _marked(scanned, printed, m)
        r["unmark"] = any(f.get("kind") == "unmark" and f.get("measure") == m
                          and f.get("staff") in [st] + sib for f in fixes)
        # the raw scan may sit an octave off the cleaned score (a treble-8 staff):
        # take the shift under which every note `from` names is in the raw bar
        raw = bar_events(scanned, printed, m) if scanned is not None and printed else []
        shift = None
        if raw and len(own) == len(to):
            frm = [int(t.split(":")[1]) for t in e["from"] if ":" in t]
            for k in (0, 12, -12, 24, -24):
                if all(p + k in _read_at(raw, ev) for p, ev in zip(frm, own)):
                    shift = k
                    break
        r["shift"] = shift
        per = []
        for i, old, new in r["changed"]:
            nb = [to[j] for j in (i - 1, i + 1) if 0 <= j < len(to)]
            repeat = new in nb and old not in nb
            sn = so = False
            if i < len(own) and len(own) == len(to):
                a, b = own[i][0], own[i][1]
                over = [p for s, t2, ps in sib_ev if _overlaps(s, t2, a, b) for p in ps]
                sn, so = new in over, old in over
            in_scan = None
            if shift is not None and i < len(own):
                in_scan = new + shift in _read_at(raw, own[i])
            per.append({"i": i, "old": old, "new": new, "repeat": repeat,
                        "sib_new": sn, "sib_old": so, "in_scan": in_scan})
        r["notes"] = per
        r["repeat"] = any(p["repeat"] for p in per)
        r["sib_new"] = any(p["sib_new"] for p in per)
        r["sib_old"] = any(p["sib_old"] for p in per)
        known = [p["in_scan"] for p in per]
        # invented: some new pitch is nowhere in what the scan read for that staff then
        r["invented"] = None if None in known else not all(known)
        r["leap"] = any(abs(new - old) >= 2 for _, old, new in r["changed"])
        r["pair"] = any(f.get("kind") == "bar" and f.get("measure") == m
                        and f.get("staff") in sib for f in fixes)
    return rows


COLS = ["invented", "leap", "pair", "repeat", "why_chord", "lower", "shared", "sib_new", "sib_old", "marked", "unmark"]


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    rows = signals(args[0] if args else "songs")
    if "--tsv" in argv:
        print("\t".join(["song", "entry", "staff", "bar", "changes"] + COLS + ["why"]))
        for r in rows:
            ch = " ".join(f"{p['i']}:{p['old']}>{p['new']}" for p in r["notes"])
            print("\t".join([r["song"], str(r["entry"]), str(r["staff"]), str(r["measure"]), ch]
                            + ["1" if r[c] else ("?" if r[c] is None else "0") for c in COLS]
                            + [r["why"]]))
    else:
        json.dump(rows, sys.stdout, ensure_ascii=False, indent=1)
        print()


if __name__ == "__main__":
    main(sys.argv[1:])
