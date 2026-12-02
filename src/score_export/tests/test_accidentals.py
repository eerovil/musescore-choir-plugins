"""Reminder accidentals in the published MusicXML (#519)."""
from lxml import etree

from src.score_export.accidentals import add_reminders


def _note(step, octave, alter=None, *, sign=None, staff=None, chord=False, tie=None,
          duration=4):
    alter_xml = f"<alter>{alter}</alter>" if alter is not None else ""
    return (f"<note>{'<chord/>' if chord else ''}"
            f"<pitch><step>{step}</step>{alter_xml}<octave>{octave}</octave></pitch>"
            f"<duration>{duration}</duration>"
            f"{f'<tie type={chr(34)}{tie}{chr(34)}/>' if tie else ''}"
            f"<voice>1</voice><type>quarter</type>"
            f"{f'<accidental>{sign}</accidental>' if sign else ''}"
            f"<stem>up</stem>{f'<staff>{staff}</staff>' if staff else ''}</note>")


def _score(*measures, key=4, change=None):
    """A one-part score in E major (four sharps: F, C, G, D) unless told otherwise."""
    bars = []
    for i, notes in enumerate(measures, 1):
        attrs = (f"<attributes><divisions>4</divisions><key><fifths>{key}</fifths></key>"
                 "<time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
                 if i == 1 else
                 f"<attributes><key><fifths>{change[1]}</fifths></key></attributes>"
                 if change and change[0] == i else "")
        bars.append(f'<measure number="{i}">{attrs}{"".join(notes)}</measure>')
    return ('<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1">'
            '<part-list><score-part id="P1"><part-name>S</part-name></score-part></part-list>'
            f'<part id="P1">{"".join(bars)}</part></score-partwise>').encode()


def _signs(xml: bytes):
    root = etree.fromstring(xml)
    out = []
    for m in root.iter("measure"):
        for n in m.iter("note"):
            acc = n.find("accidental")
            out.append((m.get("number"), n.findtext("pitch/step"),
                        acc.text if acc is not None else None,
                        acc.get("cautionary") if acc is not None else None))
    return out


def _pitches(xml: bytes):
    root = etree.fromstring(xml)
    return [(n.findtext("pitch/step"), n.findtext("pitch/alter"), n.findtext("pitch/octave"),
             n.findtext("duration")) for n in root.iter("note")]


def test_g_natural_then_the_keys_g_sharp_next_bar_shows_a_reminder_sharp():
    xml = _score([_note("G", 4, sign="natural")], [_note("G", 4, 1)])
    out, count = add_reminders(xml)
    assert count == 1
    assert _signs(out) == [("1", "G", "natural", None), ("2", "G", "sharp", "yes")]
    acc = etree.fromstring(out).findall(".//note")[1].find("accidental")
    assert acc.get("parentheses") == "no"          # a plain sign, not bracketed
    # placed where the schema wants it: after <type>, before <stem>
    tags = [c.tag for c in acc.getparent()]
    assert tags.index("type") < tags.index("accidental") < tags.index("stem")


def test_a_bar_without_that_note_in_between_still_gets_the_reminder():
    """God Only Knows: G natural, a bar with no G, then the printed reminder sharp."""
    xml = _score([_note("G", 4, sign="natural")], [_note("A", 4)], [_note("G", 4, 1)])
    out, count = add_reminders(xml)
    assert count == 1 and _signs(out)[2] == ("3", "G", "sharp", "yes")


def test_no_reminder_when_the_bar_before_had_the_same_sign_or_none_of_that_note():
    xml = _score([_note("G", 4, 1), _note("A", 4)], [_note("G", 4, 1), _note("B", 4)])
    assert add_reminders(xml) == (xml, 0)          # byte for byte unchanged


def test_any_octave_counts_but_only_the_first_note_of_the_name_in_the_bar_gets_it():
    xml = _score([_note("G", 3, sign="natural")],
                 [_note("G", 5, 1), _note("G", 4, 1)])
    out, count = add_reminders(xml)
    assert count == 1
    assert _signs(out)[1:] == [("2", "G", "sharp", "yes"), ("2", "G", None, None)]


def test_a_note_already_showing_a_sign_and_a_tied_over_note_are_left_alone():
    xml = _score([_note("C", 5, 1), _note("G", 4, tie="start", sign="natural")],
                 [_note("G", 4, tie="stop"), _note("C", 5, sign="natural")])
    out, count = add_reminders(xml)
    assert count == 0


def test_a_reminder_follows_a_note_tied_over_with_another_sign():
    xml = _score([_note("G", 4, sign="natural", tie="start")],
                 [_note("G", 4, tie="stop"), _note("G", 4, 1)])
    out, count = add_reminders(xml)
    assert count == 1
    assert _signs(out)[2] == ("2", "G", "sharp", "yes")


def test_the_rule_works_per_staff_and_only_against_the_last_bar_with_that_note():
    xml = _score([_note("G", 4, sign="natural", staff=2), _note("G", 4, 1, staff=1)],
                 [_note("G", 4, 1, staff=1), _note("G", 4, 1, staff=2)],
                 [_note("G", 4, 1, staff=2)])
    out, count = add_reminders(xml)
    assert count == 1
    assert [s for s in _signs(out) if s[2] == "sharp"] == [("2", "G", "sharp", "yes")]
    assert etree.fromstring(out).findall(".//measure")[1].findall("note")[1].findtext(
        "staff") == "2"


def test_a_flat_after_a_natural_in_a_flat_key():
    xml = _score([_note("B", 4, sign="natural")], [_note("B", 4, -1)], key=-1)
    out, count = add_reminders(xml)
    assert count == 1 and _signs(out)[1] == ("2", "B", "flat", "yes")


def test_a_second_voice_after_a_backup_is_timed_by_its_onset():
    """Voice 2's G sharp on beat 1 comes before voice 1's G sharp on beat 2."""
    v1 = _note("A", 4) + _note("G", 4, 1)
    v2 = _note("G", 3, 1, duration=8)
    xml = _score([_note("G", 4, sign="natural")],
                 [v1, "<backup><duration>8</duration></backup>", v2])
    out, count = add_reminders(xml)
    assert count == 1
    notes = etree.fromstring(out).findall(".//measure")[1].findall("note")
    assert [n.find("accidental") is not None for n in notes] == [False, False, True]


def test_only_signs_are_added_pitches_and_durations_stay():
    xml = _score([_note("G", 4, sign="natural"), _note("D", 4, sign="natural")],
                 [_note("G", 4, 1), _note("D", 4, 1, chord=True)])
    out, count = add_reminders(xml)
    assert count == 2
    assert _pitches(out) == _pitches(xml)


def test_every_note_of_the_name_at_the_first_instant_shows_the_sign():
    """Two voices in unison, or the name an octave apart, each notehead gets one."""
    v1 = _note("G", 4, 1, duration=16)
    v2 = _note("G", 4, 1, duration=16).replace("<voice>1</voice>", "<voice>2</voice>")
    xml = _score([_note("G", 4, sign="natural")],
                 [v1, "<backup><duration>16</duration></backup>", v2],
                 [_note("G", 4, sign="natural")],
                 [_note("G", 4, 1), _note("G", 5, 1, chord=True)])
    out, count = add_reminders(xml)
    assert count == 4


def test_a_key_change_bar_needs_no_reminder():
    """C major with G natural, then a change to E major: its signature shows the sharp."""
    xml = _score([_note("G", 4)], [_note("G", 4, 1)], key=0, change=(2, 4))
    assert add_reminders(xml) == (xml, 0)
