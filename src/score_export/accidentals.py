"""Reminder (courtesy) accidentals in the published MusicXML (#519).

A scan gives pitches, not the signs printed beside them, and MuseScore's MusicXML
export writes a sign only where the key and the bar make it necessary. A choir
part that sang G natural in one bar and the key's G sharp in the next then reads
a bare G, where the printed page shows a reminder sharp.

The rule (owner's choice: by rule, not copied from the page): the first note of a
note name in a bar (every such note sounding at that first instant: a unison of two
voices, or the same name an octave apart, shows a sign on each notehead) gets a sign when the same note name, in any octave on the same
staff, had a different accidental the last bar it was sung in: G natural in bar 5,
no G in bar 6, the key's G sharp in bar 7 shows a sharp. The printed pages do the
same (God Only Knows). A note that already shows a
sign is left alone, and so is a note tied over from the bar before. Each staff of
each part is counted on its own, so the rule follows the picture the site draws,
shared staves (#420) included.

Only ``<accidental>`` elements are added: no pitch changes, and the MIDI is made
off another file anyway. The signs are marked ``cautionary="yes" parentheses="no"``: the site's
drawer (OpenSheetMusicDisplay 2.2) draws them as a plain sign.
"""
import io
from fractions import Fraction
from typing import Dict, List, Set, Tuple

from lxml import etree

SIGNS = {-2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp"}

# What follows <accidental> inside a <note>, in the order MusicXML's schema sets.
_AFTER = ("time-modification", "stem", "notehead", "notehead-text", "staff", "beam",
          "notations", "lyric", "play", "listen")


def _alter(pitch: etree._Element):
    text = pitch.findtext("alter")
    if text is None or not text.strip():
        return 0
    value = Fraction(text.strip())
    return int(value) if value.denominator == 1 else None


def _notes(measure: etree._Element) -> List[Tuple[Tuple[Fraction, int, int], etree._Element]]:
    """Every pitched note in the bar with a sort key: its onset, grace notes first."""
    out = []
    cursor = Fraction(0)
    onset = Fraction(0)
    order = 0
    for el in measure:
        tag = el.tag
        if tag == "backup":
            cursor -= Fraction(el.findtext("duration") or 0)
        elif tag == "forward":
            cursor += Fraction(el.findtext("duration") or 0)
        elif tag == "note":
            grace = el.find("grace") is not None
            if el.find("chord") is None:
                onset = cursor
            if not grace and el.find("chord") is None:
                cursor += Fraction(el.findtext("duration") or 0)
            if el.find("pitch") is not None:
                order += 1
                out.append(((onset, 0 if grace else 1, order), el))
    out.sort(key=lambda item: item[0])
    return out


def _place(note: etree._Element, accidental: etree._Element) -> None:
    for child in note:
        if child.tag in _AFTER:
            child.addprevious(accidental)
            return
    note.append(accidental)


def add_reminders_to_part(part: etree._Element) -> int:
    """Add the reminder signs to one MusicXML ``<part>``; how many were added."""
    count = 0
    before: Dict[Tuple[str, str], Set[int]] = {}
    for measure in part.findall("measure"):
        if measure.find("attributes/key") is not None:
            before = {}     # a new key signature shows its own signs
        notes = _notes(measure)
        here: Dict[Tuple[str, str], Set[int]] = {}
        seen_at: Dict[Tuple[str, str], Tuple[Fraction, int]] = {}
        for (onset, grace, _order), note in notes:
            pitch = note.find("pitch")
            step = (pitch.findtext("step") or "").strip()
            alter = _alter(pitch)
            if not step or alter is None:
                continue
            key = ((note.findtext("staff") or "1").strip(), step)
            here.setdefault(key, set()).add(alter)
            tied_over = any(t.get("type") == "stop" for t in note.findall("tie"))
            if tied_over:
                continue
            first = seen_at.setdefault(key, (onset, grace))
            if first != (onset, grace):
                continue
            if note.find("accidental") is not None:
                continue
            if not (before.get(key, set()) - {alter}):
                continue
            sign = etree.Element("accidental", cautionary="yes", parentheses="no")
            sign.text = SIGNS.get(alter)
            if sign.text is None:
                continue
            _place(note, sign)
            count += 1
        before.update(here)
    return count


def add_reminders(musicxml: bytes) -> Tuple[bytes, int]:
    """The MusicXML with reminder accidentals added, and how many.

    A file that needs none comes back as it was, byte for byte.
    """
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
    tree = etree.parse(io.BytesIO(musicxml), parser)
    count = sum(add_reminders_to_part(part) for part in tree.getroot().iter("part"))
    if not count:
        return musicxml, 0
    out = io.BytesIO()
    tree.write(out, xml_declaration=True, encoding=tree.docinfo.encoding or "UTF-8")
    return out.getvalue(), count
