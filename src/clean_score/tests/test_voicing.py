"""Naming the parts from the voicing instead of guessing from pitch.

The reference case: a Sibelius male-choir score whose treble staff is an octave
clef the engraver did not mark. Its tenor line reads as 66-82 -- squarely soprano
-- so clef and range cannot possibly get it right. Told the score is for men, the
answer is forced, and the notes are moved down to where they actually sound.
"""
from lxml import etree

import pytest

from src.clean_score.utils.part_types import detect_part_types


def _score(staves):
    """`staves` is a list of (clef, [pitches])."""
    root = etree.Element("museScore")
    score = etree.SubElement(root, "Score")
    for i, (clef_type, pitches) in enumerate(staves, start=1):
        staff = etree.SubElement(score, "Staff", id=str(i))
        measure = etree.SubElement(staff, "Measure")
        if clef_type:
            etree.SubElement(etree.SubElement(measure, "Clef"),
                             "concertClefType").text = clef_type
        for p in pitches:
            chord = etree.SubElement(measure, "Chord")
            etree.SubElement(etree.SubElement(chord, "Note"), "pitch").text = str(p)
    return root


def _named(info):
    return [f"{v['part_name'][0]}{v['part_index']}" for v in info.values()]


# A treble staff in the range an unmarked octave clef produces, and a bass staff.
TREBLE = ("G", [66, 74, 82])
BASS = ("F", [40, 50, 60])


def test_men_makes_every_treble_staff_a_tenor_in_an_octave_clef():
    info = detect_part_types(_score([TREBLE, TREBLE, BASS, BASS]), "men")
    assert _named(info) == ["T1", "T2", "B1", "B2"]
    assert [v["clef_type"] for v in info.values()] == ["G8vb", "G8vb", "F", "F"]
    assert [v["octave_down"] for v in info.values()] == [True, True, False, False]


def test_a_staff_already_marked_as_an_octave_clef_is_not_moved_again():
    """Its pitches are already where they sound."""
    info = detect_part_types(_score([("G8vb", [54, 62, 70]), BASS]), "men")
    assert _named(info) == ["T1", "B1"]
    assert [v["octave_down"] for v in info.values()] == [False, False]


def test_mixed_splits_each_clef_into_the_two_voices_it_carries():
    info = detect_part_types(_score([TREBLE, TREBLE, BASS, BASS]), "mixed")
    assert _named(info) == ["S1", "A1", "T1", "B1"]
    assert not any(v["octave_down"] for v in info.values())


def test_women_splits_the_treble_staves():
    info = detect_part_types(_score([TREBLE, TREBLE, TREBLE, TREBLE]), "women")
    assert _named(info) == ["S1", "S2", "A1", "A2"]


def test_a_staff_with_no_notes_is_not_given_a_part():
    """The recording spacer is one; counting it would shift the split."""
    info = detect_part_types(_score([TREBLE, TREBLE, BASS, BASS, ("", [])]), "mixed")
    assert _named(info) == ["S1", "A1", "T1", "B1"]


def test_without_a_voicing_the_old_guess_still_runs():
    """Existing songs have no voicing recorded, and must clean as they did."""
    info = detect_part_types(_score([TREBLE, TREBLE, BASS, BASS]))
    assert all(v.get("part_name") for v in info.values())
    assert "octave_down" not in info[1]        # the guess never moves anything


def _score_with_part_clefs(staves):
    """Like `_score`, but each clef lives only in the part's definition (#521).

    `staves` is a list of (where, clef, [pitches]); `where` is "default" for
    `Part/Staff/defaultClef` or "instrument" for `Part/Instrument/clef`.
    """
    root = etree.Element("museScore")
    score = etree.SubElement(root, "Score")
    for i, (where, clef_type, _) in enumerate(staves, start=1):
        part = etree.SubElement(score, "Part")
        part_staff = etree.SubElement(part, "Staff", id=str(i))
        instrument = etree.SubElement(part, "Instrument")
        if where == "default":
            etree.SubElement(part_staff, "defaultClef").text = clef_type
        else:
            etree.SubElement(instrument, "clef").text = clef_type
    for i, (_, _, pitches) in enumerate(staves, start=1):
        staff = etree.SubElement(score, "Staff", id=str(i))
        measure = etree.SubElement(staff, "Measure")
        for p in pitches:
            chord = etree.SubElement(measure, "Chord")
            etree.SubElement(etree.SubElement(chord, "Note"), "pitch").text = str(p)
    return root


def test_an_octave_clef_only_in_default_clef_is_not_moved_again():
    """The #521 score: G8vb only in defaultClef, tenor pitches already sound right."""
    root = _score_with_part_clefs([("default", "G8vb", [52, 64, 67]),
                                   ("default", "G8vb", [50, 60, 64]),
                                   ("default", "F", [40, 50, 55])])
    info = detect_part_types(root, "men")
    assert _named(info) == ["T1", "T2", "B1"]
    assert [v["clef_type"] for v in info.values()] == ["G8vb", "G8vb", "F"]
    assert not any(v["octave_down"] for v in info.values())


def test_a_bass_clef_only_in_the_instrument_is_a_bass():
    root = _score_with_part_clefs([("instrument", "G8vb", [52, 64, 67]),
                                   ("instrument", "F", [40, 50, 55])])
    assert _named(detect_part_types(root, "men")) == ["T1", "B1"]


def test_without_a_voicing_the_default_clef_is_read_too():
    root = _score_with_part_clefs([("default", "G", [64, 72, 76]),
                                   ("default", "F", [40, 50, 55])])
    info = detect_part_types(root)
    assert [v["clef_type"] for v in info.values()] == ["G", "F"]
    assert info[2]["part_name"] == "Bass"


def test_a_musescore_4_part_staff_with_no_id_still_gives_its_clef():
    """MuseScore 4 writes no id on a part's own Staff; the part owns staves by place."""
    root = _score_with_part_clefs([("default", "G8vb", [52, 64, 67]),
                                   ("default", "F", [40, 50, 55])])
    for stub in root.iter("Staff"):
        if stub.getparent().tag == "Part":
            del stub.attrib["id"]
    info = detect_part_types(root, "men")
    assert [v["clef_type"] for v in info.values()] == ["G8vb", "F"]
    assert not any(v["octave_down"] for v in info.values())


def test_a_later_clef_change_does_not_overrule_the_default_clef():
    root = _score_with_part_clefs([("default", "F", [45])])
    later = etree.SubElement(root.find("Score/Staff"), "Measure")
    etree.SubElement(etree.SubElement(later, "Clef"), "concertClefType").text = "G8vb"
    etree.SubElement(etree.SubElement(etree.SubElement(later, "Chord"), "Note"),
                     "pitch").text = "60"
    assert _named(detect_part_types(root, "men")) == ["B1"]


# --- Through the whole Clean (#521 review): the clef must survive the renumbering
# and the part split, which is where a clef kept on the part used to get lost.

def _bar(*voices, head=""):
    body = "".join(
        f"<voice>{head if i == 0 else ''}{''.join(f'<Chord><durationType>whole</durationType><Note><pitch>{p}</pitch><tpc>14</tpc></Note></Chord>' for p in v)}</voice>"
        for i, v in enumerate(voices))
    return f"<Measure>{body}</Measure>"


TIME = "<TimeSig><sigN>4</sigN><sigD>4</sigD></TimeSig>"


def _clean(tmp_path, xml, voicing="men"):
    from src.clean_score.main import main
    src, out = tmp_path / "in.mscx", tmp_path / "out.mscx"
    src.write_text(xml)
    main(str(src), str(out), interactive=False, voicing=voicing)
    root = etree.parse(str(out)).getroot()
    staves = []
    for staff in root.findall("Score/Staff"):
        clefs = [c.findtext("concertClefType") for c in staff.iter("Clef")]
        pitches = [int(p.text) for p in staff.iter("pitch")]
        staves.append((clefs, pitches))
    return root, staves


def test_clean_keeps_two_staves_of_one_part_in_their_instrument_clefs(tmp_path):
    """One part, two staves, each clef only in the instrument: T split, B kept."""
    xml = ('<museScore version="3.02"><Score><Part><Staff id="1"/><Staff id="2"/>'
           '<trackName>Men</trackName><Instrument><clef staff="1">G8vb</clef>'
           '<clef staff="2">F</clef></Instrument></Part>'
           f'<Staff id="1">{_bar([64], [60], head=TIME)}</Staff>'
           f'<Staff id="2">{_bar([48], head=TIME)}</Staff></Score></museScore>')
    _, staves = _clean(tmp_path, xml)
    assert staves == [(["G8vb"], [64]), (["G8vb"], [60]), (["F"], [48])]


def test_clean_reads_a_musescore_4_default_clef_by_position(tmp_path):
    """No ids on the part staves; the split tenor staff must not take the bass's clef."""
    xml = ('<museScore version="4.70"><Score>'
           '<Part><Staff><defaultClef>G8vb</defaultClef></Staff><trackName>T</trackName>'
           '<Instrument/></Part>'
           '<Part><Staff><defaultClef>F</defaultClef></Staff><trackName>B</trackName>'
           '<Instrument/></Part>'
           f'<Staff id="1">{_bar([64], [60], head=TIME)}</Staff>'
           f'<Staff id="2">{_bar([48], head=TIME)}</Staff></Score></museScore>')
    _, staves = _clean(tmp_path, xml)
    assert staves == [(["G8vb"], [64]), (["G8vb"], [60]), (["F"], [48])]


def test_clean_leaves_a_later_clef_change_as_printed(tmp_path):
    xml = ('<museScore version="3.02"><Score>'
           '<Part><Staff id="1"><defaultClef>F</defaultClef></Staff><trackName>B</trackName>'
           '<Instrument/></Part>'
           f'<Staff id="1">{_bar([45], head=TIME)}'
           f'{_bar([60], head="<Clef><concertClefType>G8vb</concertClefType></Clef>")}'
           '</Staff></Score></museScore>')
    _, staves = _clean(tmp_path, xml)
    assert staves == [(["F", "G8vb"], [45, 60])]


def test_clean_marks_an_instrument_only_treble_tenor_and_moves_it_down(tmp_path):
    """A plain G tenor is moved down an octave, and the clef it shows says so."""
    xml = ('<museScore version="3.02"><Score>'
           '<Part><Staff id="1"/><trackName>T</trackName><Instrument><clef>G</clef>'
           '</Instrument></Part>'
           '<Part><Staff id="2"/><trackName>B</trackName><Instrument><clef>F</clef>'
           '</Instrument></Part>'
           f'<Staff id="1">{_bar([76], head=TIME)}</Staff>'
           f'<Staff id="2">{_bar([48], head=TIME)}</Staff></Score></museScore>')
    _, staves = _clean(tmp_path, xml)
    assert staves == [(["G8vb"], [64]), (["F"], [48])]
