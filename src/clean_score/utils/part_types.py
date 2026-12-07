#!/usr/bin/env python3

import json
from lxml import etree

import logging
from typing import List, Optional

from .utils import part_staff_ids

logger = logging.getLogger(__name__)


# What each voicing may contain, high to low.
VOICINGS = {
    "men": ("Tenor", "Bass"),
    "women": ("Soprano", "Alto"),
    "mixed": ("Soprano", "Alto", "Tenor", "Bass"),
}


def part_clef_elements(root: etree._Element, staff: etree._Element) -> list:
    """The elements in a staff's part definition that set its clef, best first.

    `Part/Staff/defaultClef`, then the instrument's `clef` for that staff (which
    may name it by its 1-based place in the part with `staff="N"`). The part is
    found through `part_staff_ids`, since a MuseScore 4 save writes no id on a
    part's own `<Staff>`.
    """
    score = root if root.tag == "Score" else root.find(".//Score")
    if score is None:
        return []
    sid = staff.get("id")
    for part, owned in zip(score.findall("Part"), part_staff_ids(score)):
        if sid not in owned:
            continue
        place = owned.index(sid)
        found = []
        stubs = part.findall("Staff")
        if place < len(stubs):
            found.extend(stubs[place].findall("defaultClef"))
        found.extend(c for c in part.iterfind("Instrument/clef")
                     if c.get("staff", "1") == str(place + 1))
        return found
    return []


def staff_clef(root: etree._Element, staff: etree._Element) -> Optional[str]:
    """The clef a staff starts in, or None when the score does not say.

    A `Clef` in the staff's first bar wins. A score that writes none there (a
    MuseScore file whose staff keeps its clef only in the part's definition,
    #521) says it in `defaultClef` or the instrument's `clef`. A clef change later
    in the piece is not the part's clef, so it counts only when nothing else says.
    """
    def text(el):
        return el.text.strip() if el is not None and el.text and el.text.strip() else None

    first = staff.find("Measure")
    if first is not None and text(first.find(".//Clef/concertClefType")):
        return text(first.find(".//Clef/concertClefType"))
    for el in part_clef_elements(root, staff):
        if text(el):
            return text(el)
    return text(staff.find(".//Clef/concertClefType"))


def pin_start_clefs(root: etree._Element) -> int:
    """Write each staff's starting clef into its first bar when only its part says it.

    A staff that keeps its clef only in `defaultClef` or the instrument's `clef`
    (#521) loses track of it once Clean renumbers the staves and splits the parts:
    the split copies the part definition, so two output staves would share one
    definition and a MuseScore 4 save (no ids there) could no longer be matched at
    all. Read on the input, before any of that, and put in the first bar, the clef
    travels with the music like any printed one. Returns how many were pinned.
    """
    pinned = 0
    for staff in root.findall(".//Score/Staff"):
        first = staff.find("Measure")
        if first is None or first.find(".//Clef") is not None:
            continue
        voice = first.find("voice")
        kind = next((el.text.strip() for el in part_clef_elements(root, staff)
                     if el.text and el.text.strip()), None)
        if voice is None or not kind:
            continue
        clef = etree.Element("Clef")
        etree.SubElement(clef, "concertClefType").text = kind
        etree.SubElement(clef, "transposingClefType").text = kind
        voice.insert(0, clef)
        pinned += 1
    return pinned


def _forced_part_types(root: etree._Element, voicing: str) -> dict:
    """Name the staves from the voicing instead of guessing from pitch.

    Pitch cannot settle this on its own. A male-choir score is written in treble
    clef sounding an octave down, and editions routinely leave the 8 off the clef
    -- the reference case reads as 66-82, squarely soprano, and is a tenor line.
    Told it is a men's score, the answer is forced: every G staff is a tenor part,
    and it is marked G8vb whether the engraver marked it or not.
    """
    treble, bass = [], []
    for staff in root.findall(".//Score/Staff"):
        # A staff with no notes is not a voice -- the recording spacer is one, and
        # counting it would shift the split and hand a name to a click track.
        if staff.find(".//Note") is None:
            continue
        kind = staff_clef(root, staff) or "G"
        (bass if kind.startswith("F") else treble).append((int(staff.get("id", "0")), kind))

    def split(staves, upper, lower):
        """Upper half takes the higher name; staves are already in musical order."""
        half = (len(staves) + 1) // 2
        return {sid: (upper if i < half else lower, kind)
                for i, (sid, kind) in enumerate(staves)}

    named = {}
    if voicing == "men":
        named.update({sid: ("Tenor", kind) for sid, kind in treble})
        named.update({sid: ("Bass", kind) for sid, kind in bass})
    elif voicing == "women":
        named.update(split(treble, "Soprano", "Alto"))
        named.update({sid: ("Alto", kind) for sid, kind in bass})
    else:  # mixed
        named.update(split(treble, "Soprano", "Alto"))
        named.update(split(bass, "Tenor", "Bass"))

    info = {}
    for staff in root.findall(".//Score/Staff"):
        sid = int(staff.get("id", "0"))
        if sid not in named:
            continue
        part_name, was = named[sid]
        pitches = [int(p.text) for p in staff.iter("pitch") if p.text]
        clef_type = "G8vb" if (part_name == "Tenor" and not was.startswith("F")) else was
        info[sid] = {
            "clef_type": clef_type,
            "highest_note": max(pitches) if pitches else None,
            "lowest_note": min(pitches) if pitches else None,
            "part_name": part_name,
            "part_slug": part_name[0],
            # A plain G staff that is really a tenor part was read an octave high:
            # the notes sit where an 8vb clef puts them, but were taken at face value.
            "octave_down": clef_type == "G8vb" and was == "G",
        }
    return info


def detect_part_types(root: etree._Element, voicing: Optional[str] = None) -> None:
    """
    For each staff, return a clef type and part name.
    E.g. TTBB
    T1, T2, B1, B2
    G8vb, G8vb, F, F

    `voicing` ("men"/"women"/"mixed") forces the answer instead of inferring it
    from clef and pitch range, which cannot tell a tenor line under an unmarked
    octave clef from a soprano one.
    """
    if voicing in VOICINGS:
        part_info = _forced_part_types(root, voicing)
        _number_parts(part_info)
        logger.debug(f"Part info ({voicing}): {json.dumps(part_info, indent=2)}")
        return part_info
    any_f_clef: bool = False
    # First pass: Find F clefs
    for staff in root.findall(".//Score/Staff"):
        if staff_clef(root, staff) == "F":
            any_f_clef = True
            break

    logger.debug(f"Any F clef found: {any_f_clef}")
    # F clefs are male voices, either T, "Men", or "Baritone" or "Bass"

    part_info = {}

    for staff in root.findall(".//Score/Staff"):
        clef_type = staff_clef(root, staff)
        if clef_type is None:
            clef_type = "G"  # Default to G clef if not found

        # Find highest and lowest notes in the staff
        highest_note: Optional[int] = None
        lowest_note: Optional[int] = None
        for note in staff.findall(".//Note"):
            pitch_el: Optional[etree._Element] = note.find(".//pitch")
            if pitch_el is not None and pitch_el.text is not None:
                pitch: int = int(pitch_el.text)
                if highest_note is None or pitch > highest_note:
                    highest_note = pitch
                if lowest_note is None or pitch < lowest_note:
                    lowest_note = pitch

        part_name = ""
        if clef_type == "F":
            # lowest note < 43 == This is Bass
            # highest note > 65 == This is Tenor
            if lowest_note is not None and lowest_note < 50:
                part_name = "Bass"
            elif highest_note is not None and highest_note > 65:
                part_name = "Tenor"
        elif clef_type == "G":
            # lowest note < 55 == This is tenor
            if lowest_note is not None and lowest_note < 55:
                part_name = "Tenor"
                clef_type = "G8vb"  # Tenor clef is G8vb
            if highest_note is not None and highest_note > 72:
                part_name = "Soprano"
                clef_type = "G"
            elif highest_note is not None and highest_note > 68:
                # Only allow alto if soprano already exists
                if any(
                    [
                        part_info[staff_id]["part_name"] == "Soprano"
                        for staff_id in sorted(part_info.keys())
                    ]
                ):
                    part_name = "Alto"
                    clef_type = "G"

        if not part_name and clef_type == "G8vb":
            part_name = "Tenor"

        part_info[int(staff.get("id"))] = {
            "clef_type": clef_type,
            "highest_note": highest_note,
            "lowest_note": lowest_note,
            "part_name": part_name,
            "part_slug": part_name[0] if part_name else "",
        }

    _number_parts(part_info)
    logger.debug(f"Part info: {json.dumps(part_info, indent=2)}")
    return part_info


def _number_parts(part_info: dict) -> None:
    """Number the staves within each run of the same part name: T1, T2, B1, B2."""
    index = 1
    prev_part_name: Optional[str] = None
    for staff_id in sorted(part_info.keys()):
        if prev_part_name and part_info[staff_id]["part_name"] != prev_part_name:
            index = 1
        part_info[staff_id]["part_index"] = index
        index += 1
        prev_part_name = part_info[staff_id]["part_name"]
