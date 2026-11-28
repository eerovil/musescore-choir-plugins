#!/usr/bin/env python3
"""List `bar` fixes that keep the scan's rhythm and change only pitches (#517).

A `bar` entry is listed when its `from` holds only single notes (no rest, no
chord), its `to` has one single-pitch note for each of them with the same
length, and at least one pitch differs. That is the shape of the wrong fix on
Karjalan laulu bar 5: the scan was right and the fix overrode it.

    .venv/bin/python scripts/pitch_only_bar_fixes.py [songs_dir] [--json]
"""
import glob
import json
import os
import sys

LENGTHS = {"long": "0", "whole": "1", "half": "2", "quarter": "4", "eighth": "8",
           "16th": "16", "32nd": "32", "64th": "64", "128th": "128", "256th": "256"}
# inside a triplet bracket `to` writes homr's denominator: a triplet eighth is note_12
TRIPLET = {"half": "3", "quarter": "6", "eighth": "12", "16th": "24", "32nd": "48",
           "64th": "96"}


def _note_token(tok, triplet=False):
    """(value, pitch) for a single-note `from` token, else None."""
    if tok in ("[tuplet", "tuplet]") or ":" not in tok:
        return "bracket"
    length, pitch = tok.split(":", 1)
    if pitch == "R" or "+" in pitch:
        return None
    base = length.rstrip(".")
    table = TRIPLET if triplet else LENGTHS
    if base not in table:
        return None
    return "note_" + table[base] + length[len(base):], int(pitch)


def pitch_only(entry):
    """List of (index, from pitch, to pitch) changed, or None if not that shape."""
    if entry.get("kind") != "bar":
        return None
    notes, triplet = [], False
    for tok in entry.get("from") or []:
        if tok in ("[tuplet", "tuplet]"):
            triplet = tok == "[tuplet"
        n = _note_token(tok, triplet)
        if n is None:
            return None
        if n != "bracket":
            notes.append(n)
    to = entry.get("to") or []
    if not notes or len(to) != len(notes):
        return None
    changed = []
    for i, ((value, pitch), t) in enumerate(zip(notes, to)):
        ps = t.get("pitches") or []
        if t.get("value") != value or len(ps) != 1:
            return None
        if ps[0] != pitch:
            changed.append((i, pitch, ps[0]))
    return changed or None


def collect(songs_dir):
    rows = []
    for path in sorted(glob.glob(os.path.join(songs_dir, "*", "fixes.json"))):
        song = os.path.basename(os.path.dirname(path))
        with open(path, encoding="utf-8") as fh:
            entries = json.load(fh)
        for pos, e in enumerate(entries):
            ch = pitch_only(e)
            if ch:
                rows.append({"song": song, "entry": pos, "staff": e.get("staff"),
                             "measure": e.get("measure"), "changed": ch,
                             "from": e.get("from"), "why": e.get("why", "")})
    return rows


def main(argv):
    as_json = "--json" in argv
    args = [a for a in argv if not a.startswith("--")]
    rows = collect(args[0] if args else "songs")
    if as_json:
        json.dump(rows, sys.stdout, ensure_ascii=False, indent=1)
        print()
    else:
        for r in rows:
            ch = ", ".join(f"#{i} {a}->{b}" for i, a, b in r["changed"])
            print(f"{r['song']}\tentry {r['entry']}\tstaff {r['staff']} bar {r['measure']}\t{ch}\t{r['why']}")
    print(f"{len(rows)} entries in {len({r['song'] for r in rows})} songs", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
