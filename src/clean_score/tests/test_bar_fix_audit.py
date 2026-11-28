"""The audit of pitch-only `bar` fixes lists the right fixes (#517).

A `bar` fix that keeps the scan's rhythm and changes only pitches is how the
wrong Karjalan laulu bar 5 fix looked. `scripts/pitch_only_bar_fixes.py` lists
those; `scripts/bar_fix_signals.py` then asks of each one whether the new pitch
was read by the scan at all. Pinned here: which shapes are listed, and that a
pitch the scan read on the other voice is told apart from one it never read.
"""

import json
from fractions import Fraction as F

from lxml import etree

from scripts import bar_fix_signals, pitch_only_bar_fixes


def note(value, pitch):
    return {"value": value, "pitches": [pitch], "tpcs": [14]}


def bar(frm, to, **kw):
    return {"kind": "bar", "staff": 2, "measure": 5, "from": frm, "to": to, **kw}


def test_pitch_only_change_is_listed():
    entry = bar(["quarter:55", "eighth:58", "eighth:55"],
                [note("note_4", 55), note("note_8", 58), note("note_8", 58)])
    assert pitch_only_bar_fixes.pitch_only(entry) == [(2, 55, 58)]


def test_dots_keep_their_place():
    entry = bar(["eighth.:60", "16th:62"], [note("note_8.", 60), note("note_16", 64)])
    assert pitch_only_bar_fixes.pitch_only(entry) == [(1, 62, 64)]


def test_triplet_lengths_use_homrs_denominator():
    entry = bar(["[tuplet", "eighth:55", "eighth:58", "eighth:55", "tuplet]", "quarter:60"],
                [note("note_12", 55), note("note_12", 58), note("note_12", 62),
                 note("note_4", 60)])
    assert pitch_only_bar_fixes.pitch_only(entry) == [(2, 55, 62)]
    assert pitch_only_bar_fixes.pitch_only(bar(["128th:60"], [note("note_128", 62)])) == [(0, 60, 62)]


def test_rest_chord_rhythm_or_no_change_is_not_listed():
    assert pitch_only_bar_fixes.pitch_only(
        bar(["quarter:R", "quarter:60"], [{"value": "rest_4"}, note("note_4", 62)])) is None
    assert pitch_only_bar_fixes.pitch_only(
        bar(["half:60+64"], [note("note_2", 62)])) is None
    assert pitch_only_bar_fixes.pitch_only(
        bar(["half:60"], [note("note_4", 62), note("note_4", 62)])) is None
    assert pitch_only_bar_fixes.pitch_only(
        bar(["half:60"], [note("note_2", 60)])) is None
    assert pitch_only_bar_fixes.pitch_only({"kind": "slur", "from": ["half:60"]}) is None


def test_collect_reads_every_song(tmp_path):
    for song, entries in {
        "a": [bar(["half:60"], [note("note_2", 62)]), {"kind": "unmark"}],
        "b": [bar(["half:60"], [note("note_2", 60)])],
    }.items():
        (tmp_path / song).mkdir()
        (tmp_path / song / "fixes.json").write_text(json.dumps(entries))
    rows = pitch_only_bar_fixes.collect(str(tmp_path))
    assert [(r["song"], r["entry"], r["changed"]) for r in rows] == [("a", 0, [(0, 60, 62)])]


def score(*staves):
    """A score with one bar per staff: each staff a list of voices of (type, pitch).

    A type of "grace" writes a 16th acciaccatura."""
    xml = ["<museScore><Score>"]
    for sid, voices in staves:
        xml.append(f'<Staff id="{sid}"><Measure>')
        for voice in voices:
            xml.append("<voice>")
            for kind, pitch in voice:
                grace = "<acciaccatura/>" if kind == "grace" else ""
                kind = "16th" if kind == "grace" else kind
                xml.append(f"<Chord>{grace}<durationType>{kind}</durationType>"
                           f"<Note><pitch>{pitch}</pitch></Note></Chord>")
            xml.append("</voice>")
        xml.append("</Measure></Staff>")
    xml.append("</Score></museScore>")
    return etree.fromstring("".join(xml))


def test_bar_events_reads_every_voice_on_its_clock():
    root = score((1, [[("half", 62), ("half", 64)], [("quarter", 55), ("quarter", 57)]]))
    assert bar_fix_signals.bar_events(root, 1, 1) == [
        (F(0), F(1, 2), [62]), (F(1, 2), F(1), [64]),
        (F(0), F(1, 4), [55]), (F(1, 4), F(1, 2), [57]),
    ]
    assert bar_fix_signals.bar_events(root, 1, 1, first_voice=True) == [
        (F(0), F(1, 2), [62]), (F(1, 2), F(1), [64])]
    assert bar_fix_signals.bar_events(root, 1, 2) == []
    assert bar_fix_signals.bar_events(root, 9, 1) == []


def test_read_at_is_what_sounds_meanwhile():
    events = [(F(0), F(1, 2), [62]), (F(1, 2), F(1), [64]), (F(0), F(1), [55])]
    assert bar_fix_signals._read_at(events, (F(1, 2), F(1), [60])) == {64, 55}


def test_grace_chord_takes_no_time():
    root = score((1, [[("grace", 60), ("quarter", 62), ("quarter", 64), ("half", 65)]]))
    assert bar_fix_signals.bar_events(root, 1, 1) == [
        (F(0), F(0), [60]), (F(0), F(1, 4), [62]), (F(1, 4), F(1, 2), [64]),
        (F(1, 2), F(1), [65])]


def test_shortest_lengths_take_time():
    root = score((1, [[("128th", 60), ("256th", 62)]]))
    assert bar_fix_signals.bar_events(root, 1, 1) == [
        (F(0), F(1, 128), [60]), (F(1, 128), F(3, 256), [62])]


def test_grace_chord_is_read_at_its_instant():
    events = [(F(0), F(0), [60]), (F(0), F(1, 4), [62]), (F(1, 4), F(1, 2), [64])]
    assert bar_fix_signals._read_at(events, (F(0), F(0), [60])) == {60, 62}
    assert bar_fix_signals._read_at(events, (F(0), F(1, 4), [62])) == {60, 62}
    assert bar_fix_signals._read_at(events, (F(1, 4), F(1, 2), [64])) == {64}


def test_grace_then_changed_note_is_judged(tmp_path):
    """A grace note in the bar keeps the octave search going, so the changed note
    after it gets a yes or no, not unknown."""
    song = tmp_path / "s"
    song.mkdir()
    meta = ('<metaTag name="lyricsStaffMap">1:1</metaTag>')
    def mscx(voice):
        root = score((1, [voice]))
        root.find("Score").insert(0, etree.fromstring(meta))
        return etree.tostring(root)
    (song / "scanned.mscx").write_bytes(mscx([("grace", 60), ("half", 62), ("half", 64)]))
    (song / "scanned_cleaned.mscx").write_bytes(mscx([("grace", 60), ("half", 62), ("half", 64)]))
    fix = bar(["16th:60", "half:62", "half:64"],
              [note("note_16", 60), note("note_2", 62), note("note_2", 69)], staff=1, measure=1)
    (song / "fixes.json").write_text(json.dumps([fix]))
    [row] = bar_fix_signals.signals(str(tmp_path))
    assert row["shift"] == 0
    assert row["invented"] is True and row["leap"] is True
