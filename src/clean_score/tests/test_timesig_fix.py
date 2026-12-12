"""The `timesig` fix (#353): take off, or rewrite, a time signature the scan invented.

Kesäaamu is printed in 6/8 throughout, and homr read a 3/4 at bar 22 on every staff.
The notes fit both meters, so `spurious_timesigs` cannot see it; only the page can,
and until this kind there was no way to record what the page says. The score below
is that shape in four bars on two staves: 6/8 on bar 1, an invented 3/4 on bar 3.
"""
import json

import pytest
from lxml import etree

from src.clean_score.utils.score_fixes import FixError, apply_fixes, bar_tokens


def _sig(n, d, extra=""):
    return f"<TimeSig>{extra}<sigN>{n}</sigN><sigD>{d}</sigD></TimeSig>"


def _bar(sig=""):
    chords = "".join(f"<Chord><durationType>eighth</durationType><Note><pitch>{p}</pitch>"
                     f"<tpc>14</tpc></Note></Chord>" for p in (60, 62, 64, 65, 67, 69))
    return f"<Measure><voice>{sig}{chords}</voice></Measure>"


def _score(third=None):
    third = third if third is not None else {1: _sig(3, 4), 2: _sig(3, 4)}
    parts = "".join(f'<Part><trackName>{n}</trackName><Staff id="{i}"/></Part>'
                    for i, n in ((1, "T1"), (2, "B1")))
    staves = "".join(
        f'<Staff id="{sid}">{_bar(_sig(6, 8))}{_bar()}{_bar(third[sid])}{_bar()}</Staff>'
        for sid in (1, 2))
    return etree.fromstring(f"<museScore version='3.02'><Score>{parts}{staves}</Score></museScore>")


REMOVE = {"kind": "timesig", "measure": 3, "from": "3/4", "to": None,
          "why": "the page prints 6/8 throughout"}


def _signs(root, measure):
    return [[f"{t.findtext('sigN')}/{t.findtext('sigD')}" for t in
             staff.findall("Measure")[measure - 1].iter("TimeSig")]
            for staff in root.findall("Score/Staff")]


def test_it_takes_the_signature_off_every_staff_and_leaves_the_notes():
    root = _score()
    before = [bar_tokens(root, s, 3) for s in (1, 2)]
    done = apply_fixes(root, [REMOVE])
    assert _signs(root, 3) == [[], []]
    assert _signs(root, 1) == [["6/8"], ["6/8"]]
    assert [bar_tokens(root, s, 3) for s in (1, 2)] == before
    assert "3/4" in done[0] and "2 staves" in done[0]


def test_it_can_write_another_signature_of_the_same_length():
    root = _score({1: _sig(3, 4, "<groups/>"), 2: _sig(3, 4, "<groups/>")})
    apply_fixes(root, [{**REMOVE, "to": "6/8"}])
    assert _signs(root, 3) == [["6/8"], ["6/8"]]
    assert root.find(".//TimeSig/groups") is None   # 3/4's beaming does not survive


def test_one_staff_reading_otherwise_refuses_and_changes_nothing():
    root = _score({1: _sig(3, 4), 2: _sig(6, 8)})
    with pytest.raises(FixError, match=r"m3 \(timesig\).*staff 2 reads 6/8"):
        apply_fixes(root, [REMOVE])
    assert _signs(root, 3) == [["3/4"], ["6/8"]]


def test_a_bar_with_no_signature_refuses():
    root = _score({1: "", 2: ""})
    with pytest.raises(FixError, match="0 time signatures"):
        apply_fixes(root, [REMOVE])


def test_from_is_required():
    with pytest.raises(FixError, match="from"):
        apply_fixes(_score(), [{**REMOVE, "from": None}])


def test_the_opening_signature_is_never_taken_off():
    root = _score()
    with pytest.raises(FixError, match="opening"):
        apply_fixes(root, [{**REMOVE, "measure": 1, "from": "6/8"}])
    assert _signs(root, 1) == [["6/8"], ["6/8"]]


def test_the_opening_signature_can_be_replaced():
    root = _score()
    apply_fixes(root, [{**REMOVE, "measure": 1, "from": "6/8", "to": "3/4"}])
    assert _signs(root, 1) == [["3/4"], ["3/4"]]


def _overridden(root, bars, length="3/4"):
    for staff in root.findall("Score/Staff"):
        for i in bars:
            staff.findall("Measure")[i - 1].set("len", length)


def test_a_change_of_length_is_written_where_the_bars_already_have_it():
    """#480: homr put a 1/1 over a bar three quarters long; the bars carry len 3/4."""
    root = _score({1: _sig(1, 1), 2: _sig(1, 1)})
    _overridden(root, (3, 4))
    done = apply_fixes(root, [{**REMOVE, "from": "1/1", "to": "3/4"}])
    assert _signs(root, 3) == [["3/4"], ["3/4"]]
    assert all(m.get("len") is None for m in root.iter("Measure"))
    assert "4 bar length override" in done[0]


def test_taking_off_a_signature_of_another_length_needs_the_bars_to_fit():
    root = _score({1: _sig(1, 1), 2: _sig(1, 1)})
    _overridden(root, (3, 4))                     # 6/8 is in force: 6 eighths fit
    apply_fixes(root, [{**REMOVE, "from": "1/1"}])
    assert _signs(root, 3) == [[], []]
    assert all(m.get("len") is None for m in root.iter("Measure"))


def test_a_change_of_length_refuses_when_one_governed_bar_is_another_length():
    root = _score({1: _sig(1, 1), 2: _sig(1, 1)})
    _overridden(root, (3,))                       # bar 4 has no override: it is 1/1
    with pytest.raises(FixError, match="bar 4 on staff 1 is 1/1 long, not 3/4"):
        apply_fixes(root, [{**REMOVE, "from": "1/1", "to": "3/4"}])
    assert _signs(root, 3) == [["1/1"], ["1/1"]]
    assert root.findall("Score/Staff")[0].findall("Measure")[2].get("len") == "3/4"


def test_a_change_of_bar_length_refuses():
    root = _score({1: _sig(2, 4), 2: _sig(2, 4)})
    with pytest.raises(FixError, match="different lengths"):
        apply_fixes(root, [{**REMOVE, "from": "2/4"}])          # 6/8 is in force
    with pytest.raises(FixError, match="different lengths"):
        apply_fixes(root, [{**REMOVE, "from": "2/4", "to": "4/4"}])
    assert _signs(root, 3) == [["2/4"], ["2/4"]]


def test_a_delbar_before_it_moves_its_bar():
    """Fixes count bars in file order, as for every whole-score kind."""
    root = _score()
    for staff in root.findall("Score/Staff"):              # an empty bar 2 to delete
        staff.findall("Measure")[1].find("voice").clear()
        etree.SubElement(staff.findall("Measure")[1].find("voice"), "Rest").extend(
            [etree.fromstring("<durationType>measure</durationType>"),
             etree.fromstring("<duration>6/8</duration>")])
    apply_fixes(root, [{"kind": "delbar", "measure": 2, "from": ["measure:R"], "why": "x"},
                       {**REMOVE, "measure": 2}])
    assert _signs(root, 2) == [[], []]


def test_a_recorded_entry_replays_on_a_rebuild(tmp_path):
    from src.song_app.pipeline import apply_recorded_fixes
    cleaned = tmp_path / "s_cleaned.mscx"
    etree.ElementTree(_score()).write(str(cleaned))
    (tmp_path / "fixes.json").write_text(json.dumps([REMOVE]))
    assert apply_recorded_fixes(str(cleaned), str(tmp_path)) == 1
    assert _signs(etree.parse(str(cleaned)).getroot(), 3) == [[], []]


def test_len_keeps_a_short_last_bar_under_the_printed_signature():
    """#539: Kymmenen virran maa prints 3/2 over a last bar five quarters long (it completes
    the pickup); homr wrote 20/16. The fix writes 3/2 and keeps the bar 5/4 long."""
    root = _score({1: _sig(5, 8), 2: _sig(5, 8)})          # bars 3-4 are 5/8 long now
    before = [bar_tokens(root, s, 3) for s in (1, 2)]
    done = apply_fixes(root, [{**REMOVE, "from": "5/8", "to": "3/4", "len": "5/8"}])
    assert _signs(root, 3) == [["3/4"], ["3/4"]]
    assert [m.get("len") for s in root.findall("Score/Staff")
            for m in s.findall("Measure")] == [None, None, "5/8", "5/8"] * 2
    assert [bar_tokens(root, s, 3) for s in (1, 2)] == before
    assert "keep their length, 5/8" in done[0]


def test_len_fits_a_whole_bar_rest_to_the_kept_length():
    root = _score({1: _sig(5, 8), 2: _sig(5, 8)})
    voice = root.findall("Score/Staff")[1].findall("Measure")[3].find("voice")
    voice.clear()
    voice.append(etree.fromstring(                       # no duration of its own yet
        "<Rest><durationType>measure</durationType></Rest>"))
    apply_fixes(root, [{**REMOVE, "from": "5/8", "to": "3/4", "len": "5/8"}])
    assert voice.findtext("Rest/duration") == "5/8"


def test_len_refuses_when_a_governed_bar_is_another_length():
    root = _score({1: _sig(5, 8), 2: _sig(5, 8)})
    with pytest.raises(FixError, match="bar 3 on staff 1 is 5/8 long, not 3/4"):
        apply_fixes(root, [{**REMOVE, "from": "5/8", "to": "6/8", "len": "3/4"}])
    assert _signs(root, 3) == [["5/8"], ["5/8"]]
    assert all(m.get("len") is None for m in root.iter("Measure"))


def test_len_equal_to_the_new_meter_takes_the_overrides_off():
    root = _score({1: _sig(1, 1), 2: _sig(1, 1)})
    _overridden(root, (3, 4))
    apply_fixes(root, [{**REMOVE, "from": "1/1", "to": "3/4", "len": "3/4"}])
    assert all(m.get("len") is None for m in root.iter("Measure"))


def test_len_needs_a_new_signature():
    with pytest.raises(FixError, match="give 'to'"):
        apply_fixes(_score(), [{**REMOVE, "len": "3/4"}])


def _quarters(count, sig=""):
    chords = "".join(f"<Chord><durationType>quarter</durationType><Note><pitch>{60 + i}</pitch>"
                     f"<tpc>14</tpc></Note></Chord>" for i in range(count))
    return f"<Measure><voice>{sig}{chords}</voice></Measure>"


def test_kymmenen_virran_maas_recorded_entry_replays_on_a_rebuild(tmp_path):
    """#539 as recorded: a 1/4 pickup, a 4/4 bar, and a five-quarter last bar homr wrote 20/16
    under the printed 3/2. The entry replays from fixes.json; no note moves."""
    from src.song_app.pipeline import apply_recorded_fixes
    parts = "".join(f'<Part><trackName>{n}</trackName><Staff id="{i}"/></Part>'
                    for i, n in ((1, "S1"), (2, "B2")))
    staves = "".join(
        f'<Staff id="{sid}">'
        + _quarters(1, _sig(4, 4)).replace("<Measure>", '<Measure len="1/4">')
        + _quarters(4) + _quarters(5, _sig(20, 16)) + "</Staff>" for sid in (1, 2))
    cleaned = tmp_path / "s_cleaned.mscx"
    etree.ElementTree(etree.fromstring(
        f"<museScore version='3.02'><Score>{parts}{staves}</Score></museScore>")).write(str(cleaned))
    before = [bar_tokens(etree.parse(str(cleaned)).getroot(), s, 3) for s in (1, 2)]
    (tmp_path / "fixes.json").write_text(json.dumps([
        {"kind": "timesig", "measure": 3, "from": "20/16", "to": "3/2", "len": "5/4",
         "why": "the page prints 3/2; the last bar is five quarters, completing the pickup"}]))
    assert apply_recorded_fixes(str(cleaned), str(tmp_path)) == 1
    root = etree.parse(str(cleaned)).getroot()
    assert _signs(root, 3) == [["3/2"], ["3/2"]]
    assert _signs(root, 1) == [["4/4"], ["4/4"]]
    assert [[m.get("len") for m in s.findall("Measure")] for s in root.findall("Score/Staff")] \
        == [["1/4", None, "5/4"]] * 2
    assert [bar_tokens(root, s, 3) for s in (1, 2)] == before
