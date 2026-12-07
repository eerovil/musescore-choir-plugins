#!/usr/bin/env python3

from copy import deepcopy
import os
import sys
from lxml import etree

from collections import defaultdict

import logging
from typing import Dict, List, Set, Optional

from .utils.globals import GLOBALS

from .utils.missing_ties import add_missing_ties
from .utils.part_types import detect_part_types, pin_start_clefs
from .utils.reversed_voices import (
    find_reversed_voices_by_staff_measure,
)

from .utils.corrupted_measures import preprocess_corrupted_measures
from .utils.overfull_measures import fix_overfull_measures
from .utils.shared_rests import share_rests
from .utils.cross_voice_slurs import drop_cross_voice_slurs, store_removed
from .utils.long_bars import trim_long_bars
from .utils.dashed_arcs import mark_dashed_arcs
from .utils.measure_rests import centre_measure_rests, fit_measure_rests
from .utils.staff_display import fix_staff_display
from .utils.voice_instruments import set_voice_instruments
from .utils.missing_tuplets import fix_missing_tuplets
from .utils.spurious_timesigs import fix_spurious_timesigs
from .utils.interactive import resolve_voice_anomalies
from .utils.revoice import (
    apply_revoice_plan,
    capture_revoice_plan,
    establish_baseline,
)
from .utils.per_system import clean_per_system
from .utils.per_system_prompt import prompt_for_answers

from .utils.utils import (
    delete_all_elements_by_selector,
    get_original_staff_id,
    default_timesig,
    default_keysig,
)

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)

logger = logging.getLogger(__name__)


def mark_scan_damage(root: etree._Element) -> None:
    """Take out what the scan got wrong in a way no score-side pass can repair (#238).

    A slur joining two singers and a bar longer than its time signature. A dashed tie
    or slur (a later verse's, #482) is kept and only marked. Both run on
    the finished parts -- the part names go into the red marks they leave on each bar
    they change, and a slur only joins two singers once the voices are apart. The marks
    are for a person; the published copy strips them.
    """
    slurs = drop_cross_voice_slurs(root)
    store_removed(root, slurs)
    for slur in slurs:
        logger.warning("Removed a slur the scan ran from %s bar %s to %s bar %s (marked)",
                       slur["part"], slur["measure"], slur["end_part"], slur["end_measure"])
    for bar in trim_long_bars(root):
        logger.warning("Cut bar %s from %s to %s (marked)", bar["measure"], bar["was"], bar["meter"])
    for arc in mark_dashed_arcs(root):
        logger.warning("%s bar %s: the page prints this %s dashed (marked; kept)",
                       arc["part"], arc["measure"], arc["kind"])


def _centre_measure_rests(root: etree._Element) -> None:
    """Write a rest that fills its bar alone as a bar rest, so MuseScore centres it (#298)."""
    changed = centre_measure_rests(root)
    if changed:
        logger.info("Wrote %s whole-bar rest(s) as bar rests", changed)
    fitted = fit_measure_rests(root)
    if fitted:
        logger.info("Fitted %s bar rest(s) to their bar's length", fitted)


def _fix_staff_display(root: etree._Element) -> None:
    """Draw what a staff of its own needs: its rests and its barlines (#354)."""
    changed = fix_staff_display(root)
    if any(changed.values()):
        logger.info("Staff display: %s hidden rest(s) shown, %s barline(s) moved to the "
                    "bar end, %s plain final barline(s) dropped, %s barline(s) shared",
                    changed["rests"], changed["moved"], changed["dropped"], changed["shared"])


def _set_voice_instruments(root: etree._Element) -> None:
    """Singing parts get a voice instrument, so MuseScore 4 puts dynamics above (#481)."""
    changed = set_voice_instruments(root)
    if changed:
        logger.info("Gave %s singing part(s) a voice instrument", changed)


def handle_staff(staff: etree._Element, direction: Optional[str]) -> None:
    """
    Deletes notes not matching the specified direction and cleans up other elements.

    Args:
        staff (etree._Element): The staff XML element to process.
        direction (Optional[str]): The direction to keep notes ("up" or "down"), or None to keep all.
    """
    staff_id: int = int(staff.get("id", "0"))
    original_staff_id: int = get_original_staff_id(staff_id)

    logger.debug(f"Handling staff {staff_id} for direction {direction}")
    if direction is not None:
        index: int = -1
        for measure in staff.findall(".//Measure"):
            index += 1
            reversed_voices: bool = GLOBALS.REVERSED_VOICES_BY_STAFF_MEASURE.get(
                original_staff_id, {}
            ).get(index, False)
            if reversed_voices:
                voice_to_remove: int = 1 if direction == "down" else 0
            else:
                voice_to_remove: int = 1 if direction == "up" else 0
            voice_index: int = -1
            voices: List[etree._Element] = list(measure.findall(".//voice"))
            keysig: Optional[etree._Element] = deepcopy(measure.find(".//KeySig"))
            timesig: Optional[etree._Element] = deepcopy(measure.find(".//TimeSig"))
            clef: Optional[etree._Element] = deepcopy(measure.find(".//Clef"))
            logger.debug(
                f"Processing measure {index} in staff {staff_id}, original_staff_id {original_staff_id}, time signature: {timesig}, key signature: {keysig}, voice to remove: {voice_to_remove}, reversed_voices: {reversed_voices}"
            )

            for voice in voices:
                voice_index += 1
                # First measure requires TimeSig and KeySig
                if index == 0:
                    timesig = voice.find(".//TimeSig") if timesig is None else timesig
                    if timesig is None:
                        timesig = default_timesig()

                    keysig = voice.find(".//KeySig") if keysig is None else keysig
                    if keysig is None:
                        keysig = default_keysig()

                if timesig is not None:
                    delete_all_elements_by_selector(voice, ".//TimeSig")
                    voice.insert(0, deepcopy(timesig))
                if keysig is not None:
                    delete_all_elements_by_selector(voice, ".//KeySig")
                    voice.insert(0, deepcopy(keysig))
                if clef is not None:
                    delete_all_elements_by_selector(voice, ".//Clef")
                    voice.insert(0, deepcopy(clef))
                if voice_index == voice_to_remove or len(voices) == 1:
                    # Remove the voice that does not match the direction
                    # Unless only one voice is present, then we keep it
                    if len(voices) > 1:
                        measure.remove(voice)
                    else:
                        # We must try to remove the upper/lower notes from each chord, if possible
                        for chord in voice.findall(".//Chord"):
                            notes: List[etree._Element] = sorted(
                                chord.findall(".//Note"),
                                key=lambda n: (
                                    int(n.find(".//pitch").text)
                                    if n.find(".//pitch") is not None
                                    and n.find(".//pitch").text is not None
                                    else 0
                                ),
                            )
                            if voice_to_remove == 0:
                                # Remove the upper note
                                if len(notes) > 1:
                                    chord.remove(notes[-1])
                            else:
                                # Remove the lower note
                                if len(notes) > 1:
                                    chord.remove(notes[0])

    # Finally, set StemDirection up for all Chords in the staff
    for chord in staff.findall(".//Chord"):
        stem_direction: Optional[etree._Element] = chord.find(".//StemDirection")
        if stem_direction is not None:
            stem_direction.text = "up"

    # Delete all <offset> elements in the staff
    delete_all_elements_by_selector(staff, ".//offset")
    delete_all_elements_by_selector(staff, ".//Dynamic")
    delete_all_elements_by_selector(staff, ".//LayoutBreak")
    # Delete all <Spanner type="HairPin">
    delete_all_elements_by_selector(staff, ".//Spanner[@type='HairPin']")
    # Delete all StemDirection elements
    delete_all_elements_by_selector(staff, ".//StemDirection")
    # Delete all Articulation elements
    delete_all_elements_by_selector(staff, ".//Articulation")
    # Delete all Tempo elements
    delete_all_elements_by_selector(staff, ".//Tempo")
    # Delete all Harmony
    delete_all_elements_by_selector(staff, ".//Harmony")

    # Add <timeStretch>3</timeStretch>
    # to each <Fermata>
    for fermata in staff.findall(".//Fermata"):
        time_stretch: etree._Element = etree.Element("timeStretch")
        time_stretch.text = "3"
        fermata.append(time_stretch)


def split_part(part: etree._Element) -> etree._Element:
    """
    Create a new Part element based on the original part.

    Args:
        part (etree._Element): The original Part XML element.

    Returns:
        etree._Element: A deep copy of the original Part element with updated staff IDs.
    """
    new_part: etree._Element = deepcopy(part)
    # Modify the new_part as needed
    for from_staff, to_staff in GLOBALS.STAFF_MAPPING.items():
        # Update the staff ID in the new part
        for staff in new_part.findall(".//Staff"):
            if int(staff.get("id", "0")) == from_staff:
                staff.set("id", str(to_staff))
    return new_part


def main(
    input_path: str,
    output_path: str,
    add_staffs: Optional[str] = None,
    interactive: bool = True,
    per_system: bool = False,
    voicing: Optional[str] = None,
) -> None:
    """
    Converts a MuseScore XML file from a single-staff, two-voice structure
    to a two-staff, single-voice-per-staff structure, and duplicates the Part
    element, handling stem directions, location tags, lyrics, and specific
    time signature changes for medium_1.

    Args:
        input_path (str): Path to the input MuseScore XML file.
        output_path (str): Path where the converted XML file will be saved.
        add_staffs (Optional[str]): Part string (e.g. "SSAA") of empty staves to append.
        interactive (bool): If True (default), prompt the user to resolve voice-count
            anomalies (measures with more than two voices) when stdin is a terminal.
            When False, or when not running in a terminal, such measures are reduced
            automatically with a logged warning.
    """
    GLOBALS.STAFF_MAPPING = {}
    GLOBALS.REVERSED_VOICES_BY_STAFF_MEASURE = {}

    with open(input_path, "r", encoding="utf-8") as f:
        input_content: str = f.readlines()

    # Parse the input XML
    root: etree._Element = etree.fromstringlist(input_content)

    # Perform the conversion
    staffs: List[etree._Element] = root.findall(".//Staff")
    if not staffs:
        raise ValueError("No Staff elements found in the input XML.")

    # A clef set only on the part goes into the first bar before the staves are
    # renumbered and split, so it follows the music (#521).
    pin_start_clefs(root)

    # Repair OCR measures that dropped a tuplet bracket present on a parallel voice,
    # before any split/rebuild copies the (broken) notes. Only malformed voices with a
    # matching donor tuplet are touched.
    fix_missing_tuplets(root)

    # Drop OCR time-signature changes contradicted by the note content (e.g. a stray
    # 2/4 marker over measures that actually contain 4/4), so they don't propagate.
    fix_spurious_timesigs(root)

    # Per-system mode: rebuild the score from per-system part declarations instead of
    # the normal split. For badly-parsed scores where staves change role per system.
    if per_system:
        # The OCR measure repairs below the branch never ran here, so a per-system
        # score kept every bogus `len` override the scanner wrote: on
        # Kaksi-laulua-krapulasta a bar the page prints as 3/4 stayed 4/4 and ran a
        # beat long in the practice track, while an ordinary clean of the same file
        # repaired it. They read the source staves, which is the same shape the
        # rebuild reads, so they belong on both paths. Voice-anomaly resolution
        # deliberately stays out: per-system answers already say what each voice is.
        preprocess_corrupted_measures(root)
        fix_overfull_measures(root)
        # The rebuild pulls one (staff, voice) at a time, so a rest the page prints
        # once for both voices is lost here exactly as it is in the split below.
        share_rests(root)

        can_prompt = interactive and sys.stdin.isatty()
        result = clean_per_system(
            root,
            input_path=input_path,
            answers_from=prompt_for_answers if can_prompt else None,
        )
        if not result:
            logger.warning("Per-system re-voicing produced no parts; nothing written.")
            return
        mark_scan_damage(root)
        _centre_measure_rests(root)
        _fix_staff_display(root)
        _set_voice_instruments(root)
        output_content = etree.tostring(
            root, pretty_print=True, encoding="UTF-8"
        ).decode("UTF-8")
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(output_content)
        logger.info("Per-system re-voicing complete. Parts: %s", result.parts)
        return

    # Resolve OCR voice-count anomalies (measures with >2 voices) before splitting.
    # Interactive (in a terminal): name the baseline voices, then re-voice each
    # anomalous measure; captured extra voices are routed after the split.
    # Otherwise: reduce such measures to the staff's normal voice count.
    revoice_plan: List[Dict] = []
    revoice_baseline: Optional[Dict] = None
    if interactive and sys.stdin.isatty():
        revoice_baseline = establish_baseline(root)
        if revoice_baseline is not None:
            revoice_plan = capture_revoice_plan(root, revoice_baseline)
    else:
        resolve_voice_anomalies(root, interactive=False)

    preprocess_corrupted_measures(root)
    # ...and repair what that one declines: it is all-or-nothing, so a measure
    # where one voice ends on a note rather than a rest keeps its bad len.
    fix_overfull_measures(root)
    # A rest the page prints once for two voices sits in one of them only, and the
    # split below would leave the other voice's bar ending early on its own staff.
    share_rests(root)
    # Convert staff ids to make space after each staff
    # id="1" becomes id="1" and
    # id="2" becomes id="3"
    # so 2n - 1
    # ... unless the staff only has one voice, then we don't even split it.

    staffs_to_split: Set[int] = set()
    for staff in staffs:
        staff_id: int = int(staff.get("id", "0"))
        logger.debug(f"Processing staff with id {staff_id}")
        # Check each measure in the staff
        # If any has two voices, we need to split it
        for measure in staff.findall(".//Measure"):
            if len(measure.findall(".//voice")) > 1:
                staffs_to_split.add(staff_id)
                break

    logger.debug(f"Staffs to split: {staffs_to_split}")
    # e.g.
    # If we have staffs with ids 1, 2, 3, 4, 5
    # and we need to split 1, 2 and 4, we will end up with
    # 1 -> 1,2
    # 2 -> 3,4
    # 3 -> 5
    # 4 -> 6,7
    # 5 -> 8
    new_staff_id: int = 1
    new_staffs_to_split: Set[int] = set()
    # Map each original (printed) staff number to the output staff ids it expands to.
    # A split staff expands to two output ids (upper, lower); a single staff to one.
    # This is persisted so the lyric importer can map a printed staff/position to output staves.
    printed_to_output: Dict[int, List[int]] = {}
    for staff in staffs:
        staff_id_orig: int = int(staff.get("id", "0"))
        if staff_id_orig == 1:
            # Reset the new_staff_id to 1 for the first staff
            # since there are two lists of staffs in the xml
            new_staff_id = 1

        staff.set("id", str(new_staff_id))
        logger.debug(f"Updated staff id from {staff_id_orig} to {new_staff_id}")
        if staff_id_orig not in staffs_to_split:
            # If the staff does not need to be split, we can let the next id be next to it
            printed_to_output[staff_id_orig] = [new_staff_id]
            new_staff_id += 1
        else:
            new_staffs_to_split.add(new_staff_id)
            printed_to_output[staff_id_orig] = [new_staff_id, new_staff_id + 1]
            new_staff_id += 2

    for staff_id_current in new_staffs_to_split:
        GLOBALS.STAFF_MAPPING[staff_id_current] = int(str(staff_id_current + 1))

    logger.debug("Staff mapping: %s", GLOBALS.STAFF_MAPPING)

    # Find the Part elements
    parts: List[etree._Element] = root.findall(".//Part")
    if not parts:
        raise ValueError("No Part elements found in the input XML.")

    # Make sure each part only has one staff. If not, copy part and move staff there
    for part in parts:
        staffs_in_part: Optional[etree._Element] = part.findall(".//Staff")
        if len(staffs_in_part) <= 1:
            continue
        for extra_staff in staffs_in_part[1:]:
            # Split the part into two separate parts
            new_part: etree._Element = deepcopy(part)
            parent_of_part: Optional[etree._Element] = part.getparent()
            if parent_of_part is not None:
                parent_of_part.insert(parent_of_part.index(part) + 1, new_part)
            # Delete all except extra_staff from new_part
            for to_delete_staff in new_part.findall(".//Staff"):
                if to_delete_staff.get("id") == extra_staff.get("id"):
                    continue
                new_part.remove(to_delete_staff)
            part.remove(extra_staff)

    parts: List[etree._Element] = root.findall(".//Part")
    for part in parts:
        staff_in_part: Optional[etree._Element] = part.find(".//Staff")
        if staff_in_part is None:
            raise ValueError("No Staff element found in the Part element.")
        staff_id_in_part: int = int(staff_in_part.get("id", "0"))
        if staff_id_in_part not in GLOBALS.STAFF_MAPPING:
            continue
        # Split the part into two separate parts
        new_part: etree._Element = split_part(part)
        parent_of_part: Optional[etree._Element] = part.getparent()
        if parent_of_part is not None:
            parent_of_part.insert(parent_of_part.index(part) + 1, new_part)

    for staff_id_orig_split, new_staff_id_split in GLOBALS.STAFF_MAPPING.items():
        # Find <Staff> element with staff_id
        # Which is a direct child of <Score>
        staff_element_up: Optional[etree._Element] = root.find(
            f".//Score/Staff[@id='{staff_id_orig_split}']"
        )
        if staff_element_up is not None:
            find_reversed_voices_by_staff_measure(staff_element_up)
            # Read lyrics from the staff
            new_staff_element_down: etree._Element = deepcopy(staff_element_up)
            new_staff_element_down.set("id", str(new_staff_id_split))
            # Insert the new Staff element into the Score next to the original
            score_element: Optional[etree._Element] = root.find(".//Score")
            if score_element is not None:
                score_element.insert(
                    score_element.index(staff_element_up) + 1, new_staff_element_down
                )

    for staff_id_orig_split, new_staff_id_split in GLOBALS.STAFF_MAPPING.items():
        up_staff_element: Optional[etree._Element] = root.find(
            f".//Score/Staff[@id='{staff_id_orig_split}']"
        )
        if up_staff_element is not None:
            handle_staff(up_staff_element, "up")
        down_staff_element: Optional[etree._Element] = root.find(
            f".//Score/Staff[@id='{new_staff_id_split}']"
        )
        if down_staff_element is not None:
            handle_staff(down_staff_element, "down")

    # Handle rest of staffs to remove extra elements
    for staff in root.findall(".//Score/Staff"):
        staff_id_current: int = int(staff.get("id", "0"))
        if staff_id_current in GLOBALS.STAFF_MAPPING:
            # This staff is already handled as 'up' voice
            continue
        if staff_id_current in set(GLOBALS.STAFF_MAPPING.values()):
            # This staff is a new staff created by the split (handled as 'down' voice)
            continue
        # Handle the staff (for staffs that were not split)
        handle_staff(staff, None)

    add_missing_ties(root)

    part_types = detect_part_types(root, voicing)
    # Apply part name
    for part in root.findall(".//Part"):
        staff: Optional[etree._Element] = part.find(".//Staff")
        if staff is not None:
            staff_id: int = int(staff.get("id"))
            if staff_id in part_types:
                part_name = part_types[staff_id].get("part_name", "")
                part_slug = part_types[staff_id].get("part_slug", "")
                part_index = part_types[staff_id].get("part_index", 1)
                track_name = part.find(".//trackName")
                if track_name is not None:
                    track_name.text = f"{part_slug}{part_index}"
                long_name = part.find(".//longName")
                if long_name is not None:
                    long_name.text = f"{part_name} {part_index}"

    # apply clef
    for staff in root.findall(".//Score/Staff"):
        staff_id: int = int(staff.get("id", "0"))
        if staff_id in part_types:
            clef_type: Optional[str] = part_types[staff_id].get("clef_type", None)
            if clef_type is not None:
                # Only the clef the staff starts in: a later change is printed.
                first = staff.find("Measure")
                clef = first.find(".//Clef") if first is not None else None
                if clef is not None:
                    concert_clef_type = clef.find(".//concertClefType")
                    if concert_clef_type is not None:
                        concert_clef_type.text = clef_type
                        logger.debug(
                            f"Set concertClefType to {clef_type} for staff {staff_id}"
                        )
                    transposing_clef_type = clef.find(".//transposingClefType")
                    if transposing_clef_type is not None:
                        transposing_clef_type.text = clef_type
            # A treble staff that turns out to be a tenor part was read an octave
            # high: the notes sit where an 8vb clef puts them but were taken at
            # face value. Marking the clef alone would leave the practice track
            # singing the line an octave above the men, so move the pitches too.
            # tpc is octave-independent and stays as it is.
            if part_types[staff_id].get("octave_down"):
                moved = 0
                for pitch in staff.iter("pitch"):
                    if pitch.text and pitch.text.strip().isdigit():
                        pitch.text = str(int(pitch.text.strip()) - 12)
                        moved += 1
                logger.debug(f"Moved staff {staff_id} down an octave ({moved} notes)")

    # delete all bracket
    delete_all_elements_by_selector(root, ".//bracket")
    # delete all barLineSpan
    delete_all_elements_by_selector(root, ".//barLineSpan")

    # Persist the printed-staff -> output-staff map so the lyric importer can map a
    # printed staff/position (from the PDF-derived JSON) to the right output staves.
    # Format: "printed:out[,out];printed:out;..." e.g. "1:1,2;2:3;3:4,5;4:6"
    score_element = root.find(".//Score")
    if score_element is not None and printed_to_output:
        map_str = ";".join(
            f"{printed}:{','.join(str(o) for o in outs)}"
            for printed, outs in sorted(printed_to_output.items())
        )
        meta = etree.Element("metaTag", name="lyricsStaffMap")
        meta.text = map_str
        # Insert alongside the other metaTag elements if present, else append to Score.
        existing_meta = score_element.findall("metaTag")
        if existing_meta:
            last_meta = existing_meta[-1]
            score_element.insert(score_element.index(last_meta) + 1, meta)
        else:
            score_element.append(meta)

    if add_staffs:
        score_element: Optional[etree._Element] = root.find(".//Score")
        if score_element is None:
            raise ValueError("Score element not found.")
        # Get next staff id from max of existing staffs
        existing_staff_ids = [
            int(s.get("id", "0"))
            for s in score_element.findall(".//Staff")
        ]
        next_staff_id: int = max(existing_staff_ids, default=0) + 1
        # Get template Part and Staff to copy structure from
        template_part: Optional[etree._Element] = root.find(".//Part")
        template_staff: Optional[etree._Element] = root.find(".//Score/Staff")
        if template_part is None or template_staff is None:
            raise ValueError("Cannot add staffs: no Part or Staff template found.")
        part_name_map = {"S": "Soprano", "A": "Alto", "T": "Tenor", "B": "Bass"}
        clef_map = {"S": "G", "A": "G", "T": "G8vb", "B": "F"}
        char_counter = defaultdict(int)
        for char in add_staffs:
            char_counter[char] += 1
            staff_name = f"{char}{char_counter[char]}"
            part_name = part_name_map.get(char.upper(), char)
            # Create Part
            new_part: etree._Element = deepcopy(template_part)
            part_staff = new_part.find(".//Staff")
            if part_staff is not None:
                part_staff.set("id", str(next_staff_id))
            track_name = new_part.find(".//trackName")
            if track_name is not None:
                track_name.text = staff_name
            long_name = new_part.find(".//Instrument/longName")
            if long_name is not None:
                long_name.text = f"{part_name} {char_counter[char]}"
            # Insert Part after last Part (Parts come before Staffs in Score)
            parts_in_score = score_element.findall("Part")
            if parts_in_score:
                last_part = parts_in_score[-1]
                score_element.insert(score_element.index(last_part) + 1, new_part)
            else:
                score_element.insert(0, new_part)
            # Create Staff with empty measures (copy template, replace chords with rests)
            new_staff: etree._Element = deepcopy(template_staff)
            new_staff.set("id", str(next_staff_id))
            # Remove VBox (title) from non-first staffs
            vbox = new_staff.find("VBox")
            if vbox is not None:
                new_staff.remove(vbox)
            for chord in new_staff.findall(".//Chord"):
                voice = chord.getparent()
                if voice is not None:
                    duration_type = chord.find("durationType")
                    dur_type = duration_type.text if duration_type is not None else "quarter"
                    rest = etree.Element("Rest")
                    dt = etree.SubElement(rest, "durationType")
                    dt.text = dur_type
                    voice.insert(voice.index(chord), rest)
                    voice.remove(chord)
            delete_all_elements_by_selector(new_staff, ".//Lyrics")
            # Set clef based on part type
            clef_type = clef_map.get(char.upper())
            if clef_type is not None:
                for clef in new_staff.findall(".//Clef"):
                    for child in clef:
                        if child.tag in ("concertClefType", "transposingClefType"):
                            child.text = clef_type
            score_element.append(new_staff)
            next_staff_id += 1

    # Route the voices captured during interactive re-voicing onto the final staves
    # (move into an existing part's staff, or place on a new staff).
    if revoice_plan and revoice_baseline is not None:
        apply_revoice_plan(root, revoice_plan, revoice_baseline, printed_to_output)

    mark_scan_damage(root)
    _centre_measure_rests(root)
    _fix_staff_display(root)
    _set_voice_instruments(root)

    # Serialize the output XML
    output_content: str = etree.tostring(
        root, pretty_print=True, encoding="UTF-8"
    ).decode("UTF-8")

    # Write the output XML to the specified file
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(output_content)


if __name__ == "__main__":
    """
    How to use
    Create new folder here called "Your song"
    Insert into it a uncompressed MuseScore file (mscx) (NOT a mscz file)
    Run ./main.py "Your song"
    The output will be saved as "Your song/Your song_split.mscx"
    """
    import argparse

    parser = argparse.ArgumentParser(
        description="Convert MuseScore XML from single-staff, two-voice to two-staff, single-voice-per-staff."
    )
    parser.add_argument("input", help="Path to the input MuseScore XML file.")
    parser.add_argument(
        "--output", help="Path to save the converted MuseScore XML file."
    )
    parser.add_argument(
        "--add",
        help="Add new staffs, e.g. SSAA for Soprano1, Soprano2, Alto1, Alto2.",
        default=None,
    )
    parser.add_argument(
        "--no-interactive",
        action="store_true",
        help="Don't prompt for measures with more than two voices; reduce them automatically.",
    )
    parser.add_argument(
        "--per-system",
        action="store_true",
        help="Rebuild from per-system part declarations (for scores whose staves change role per system).",
    )
    args = parser.parse_args()

    # Input can be a dir, in that case we use any input file that is a *.mscx file and does not end with _split.mscx
    if os.path.isdir(args.input):
        input_dir = os.path.abspath(args.input)
        input_files = [
            f
            for f in os.listdir(input_dir)
            if f.endswith(".mscx") and not f.endswith("_split.mscx")
        ]
        if not input_files:
            raise ValueError(
                "No valid MuseScore XML files found in the specified directory."
            )
        args.input = os.path.join(input_dir, input_files[0])
        if not args.output:
            args.output = args.input.replace(".mscx", "_split.mscx")
        logger.info(f"Using input file: {args.input}")

    logger.info(f"Converting {args.input} to {args.output}")
    try:
        add_staffs = (args.add or "").upper().strip() or None
        main(
            args.input, args.output, add_staffs=add_staffs,
            interactive=not args.no_interactive, per_system=args.per_system,
        )
        logger.info("Conversion completed successfully.")
        logger.info(f"Output written to {args.output}")
    except Exception as e:
        logger.error(f"An error occurred during conversion: {e}")
        raise
