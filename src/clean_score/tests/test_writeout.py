"""The `writeout` fix (#536): a later verse's pass written out as bars of its own.

Jouluriemua plays bars 2-21 twice, and its second verse prints other rhythms in two of
them, so the second pass cannot share the bars: it is copied in after bar 21 and the
`bar` fixes after it in the file give the copy the page's notes. The score below is
that shape in five bars on two staves: a pickup bar, three bars to copy with a slur and
a tie inside them and one leading out, an end repeat, and a last bar. What these pin:
the copy goes on every staff, it plays once (no repeat, jump or rehearsal mark), the
spanner halves that reach out of it are left off, it starts and ends in the right key,
the words of one verse move to it, later fixes count its bars, and it is strict about
what it copies.
"""
import json

import pytest
from lxml import etree

from src.clean_score.utils.score_fixes import (FixError, _measure, after_moves, apply_fixes,
                                               bar_moves, bar_tokens, before_moves,
                                               volta_spans)


def _chord(dur, pitch, inside="", words=""):
    return (f"<Chord><durationType>{dur}</durationType>{words}<Note>{inside}<pitch>{pitch}"
            f"</pitch><tpc>14</tpc></Note></Chord>")


def _words(*lines):
    return "".join(f"<Lyrics>{'' if n == 0 else f'<no>{n}</no>'}<text>{t}</text></Lyrics>"
                   for n, t in enumerate(lines) if t)


KEY = "<KeySig><accidental>{}</accidental></KeySig>"


def _out(kind, bars):
    return (f'<Spanner type="{kind}"><{kind}/><next><location><measures>{bars}</measures>'
            '</location></next></Spanner>')


def _in(kind, bars):
    return (f'<Spanner type="{kind}"><prev><location><measures>-{bars}</measures>'
            '</location></prev></Spanner>')


def _bars():
    """Bar 1 a pickup, bars 2-4 the verse (the repeat ends on 4), bar 5 the end.

    A slur from the pickup into bar 2, one over bars 2-4 and a tie from bar 2 into 3.
    """
    return [
        KEY.format(-4) + "<Rest><durationType>half</durationType></Rest>"
        + "<Rest><durationType>quarter</durationType></Rest>"
        + _chord("quarter", 60, _out("Slur", 1), _words("On")),
        "<RehearsalMark><text>A</text></RehearsalMark>"
        + _chord("half", 62, _in("Slur", 1) + _out("Slur", 2), _words("jou", "vuos"))
        + _chord("half", 64, _out("Tie", 1), _words("lu", "tu")),
        _chord("half", 64, _in("Tie", 1)) + _chord("half", 65, words=_words("taas", "han")),
        _chord("half", 67, _in("Slur", 2), _words("soi", "net"))
        + _chord("half", 65, words=_words("ja", "kun")),
        _chord("half", 65) + _chord("half", 60, words=_words("loppu")),
    ]


def _score(bars=None, meta=""):
    bars = bars or {1: _bars(), 2: _bars()}
    parts = "".join(f'<Part><trackName>{n}</trackName><Staff id="{i}"/></Part>'
                    for i, n in ((1, "T1"), (2, "T2")))
    staves = ""
    for sid, content in bars.items():
        measures = "".join(
            f"<Measure>{'<endRepeat>2</endRepeat>' if i == 3 else ''}<voice>{bar}</voice>"
            f"</Measure>" for i, bar in enumerate(content))
        staves += f'<Staff id="{sid}">{measures}</Staff>'
    return etree.fromstring(
        f"<museScore version='3.02'><Score>{meta}{parts}{staves}</Score></museScore>")


def _fix(**over):
    fix = {"kind": "writeout", "first": 2, "last": 4, "measure": 4,
           "from": ["half:67", "half:65"], "first_from": ["half:62", "half:64"],
           "why": "verse 2 prints its own rhythm in these bars"}
    fix.update(over)
    return fix


def _staff(root, sid):
    return next(s for s in root.findall(".//Score/Staff") if s.get("id") == str(sid))


def _lines(measure):
    return [((lyric.findtext("no") or "0"), lyric.findtext("text"))
            for lyric in measure.iter("Lyrics")]


@pytest.fixture
def root():
    return _score()


def test_the_bars_are_copied_after_the_repeat_on_every_staff(root):
    done = apply_fixes(root, [_fix()])
    assert "bars 2-4 written out after bar 4 on all 2 staves (3 bars)" in done[0]
    for sid in (1, 2):
        assert len(_staff(root, sid).findall("Measure")) == 8
        assert [bar_tokens(root, sid, m) for m in (5, 6, 7)] == \
               [bar_tokens(root, sid, m) for m in (2, 3, 4)]
        assert bar_tokens(root, sid, 8) == ["half:65", "half:60"]


def test_the_copy_plays_once(root):
    apply_fixes(root, [_fix()])
    assert _measure(root, 1, 4).find("endRepeat") is not None
    assert _measure(root, 1, 2).find(".//RehearsalMark") is not None
    for m in (5, 6, 7):
        bar = _measure(root, 1, m)
        assert bar.find("endRepeat") is None and bar.find(".//RehearsalMark") is None


def test_spanner_halves_reaching_out_of_the_copy_are_left_off(root):
    done = apply_fixes(root, [_fix()])
    # Inside: the slur over 2-4 and the tie 2->3 copy whole; the slur in from the
    # pickup does not, and the original keeps it.
    copy = [_measure(root, 1, m) for m in (5, 6, 7)]
    assert [len(copy[0].findall(".//Spanner[@type='Slur']/" + h)) for h in ("prev", "next")] == [0, 1]
    assert copy[2].find(".//Spanner[@type='Slur']/prev") is not None
    assert copy[1].find(".//Spanner[@type='Tie']/prev") is not None
    assert "2 slur or tie half reaching out of the copy left off" in done[0]   # one per staff
    assert _measure(root, 1, 2).find(".//Spanner[@type='Slur']/prev") is not None


def test_without_a_verse_the_copy_has_no_words(root):
    apply_fixes(root, [_fix()])
    assert all(not _lines(_measure(root, 1, m)) for m in (5, 6, 7))
    assert _lines(_measure(root, 1, 2)) == [("0", "jou"), ("1", "vuos"), ("0", "lu"), ("1", "tu")]


def test_a_verse_moves_its_words_to_the_copy(root):
    done = apply_fixes(root, [_fix(verse=2)])
    assert "verse 2's words moved to the copy (10 syllables)" in done[0]
    assert _lines(_measure(root, 1, 5)) == [("0", "vuos"), ("0", "tu")]
    assert _lines(_measure(root, 1, 2)) == [("0", "jou"), ("0", "lu")]


def test_verse_one_moves_and_the_next_line_takes_its_place(root):
    apply_fixes(root, [_fix(verse=1)])
    assert _lines(_measure(root, 1, 5)) == [("0", "jou"), ("0", "lu")]
    assert _lines(_measure(root, 1, 2)) == [("0", "vuos"), ("0", "tu")]


def test_the_copy_starts_and_ends_in_the_key_in_force():
    bars = _bars()
    bars[2] = KEY.format(-1) + bars[2]   # the key changes in bar 3 and holds to the end
    root = _score({1: bars, 2: _bars()})
    apply_fixes(root, [_fix()])
    keys = [[k.findtext("accidental") for k in _measure(root, 1, m).iter("KeySig")]
            for m in range(1, 9)]
    # Bar 5 goes back to the opening key, bar 6 changes it as bar 3 does, and bar 8
    # follows bar 7, which is in bar 4's key already, so it needs none.
    assert keys == [["-4"], [], ["-1"], [], ["-4"], ["-1"], [], []]
    # The other staff never changes key: its copy carries no signature.
    assert [list(_measure(root, 2, m).iter("KeySig")) for m in (5, 6, 7)] == [[], [], []]


def test_a_copy_after_a_key_change_starts_in_the_unwritten_opening_key():
    """A staff with no key signature is in C: the copy goes back to C, not on in bar 3's."""
    bars = _bars()
    bars[0] = bars[0].replace(KEY.format(-4), "")
    bars[2] = KEY.format(-1) + bars[2]
    root = _score({1: bars, 2: _bars()})
    apply_fixes(root, [_fix()])
    keys = [[k.findtext("accidental") for k in _measure(root, 1, m).iter("KeySig")]
            for m in range(1, 9)]
    assert keys == [[], [], ["-1"], [], ["0"], ["-1"], [], []]


def test_a_copy_after_a_clef_change_starts_in_the_unwritten_opening_clef():
    bars = _bars()
    bars[2] = ("<Clef><concertClefType>F</concertClefType>"
               "<transposingClefType>F</transposingClefType></Clef>") + bars[2]
    root = _score({1: bars, 2: _bars()})
    apply_fixes(root, [_fix()])
    clefs = [[c.findtext("concertClefType") for c in _measure(root, 1, m).iter("Clef")]
             for m in range(1, 9)]
    assert clefs == [[], [], ["F"], [], ["G"], ["F"], [], []]


def test_a_copy_across_a_tempo_change_from_an_unwritten_tempo_refuses():
    """The song's own tempo is a setting the score cannot write back, so there is none."""
    bars = _bars()
    bars[2] = "<Tempo><tempo>1.5</tempo><text>Allegro</text></Tempo>" + bars[2]
    root = _score({1: bars, 2: _bars()})
    before = etree.tostring(root)
    with pytest.raises(FixError, match="tempo change from the song's own tempo"):
        apply_fixes(root, [_fix()])
    assert etree.tostring(root) == before


def test_a_copy_of_the_first_bar_drops_the_signatures_already_in_force():
    root = _score()
    fix = _fix(first=1, first_from=["half:R", "quarter:R", "quarter:60"])
    apply_fixes(root, [fix])
    assert list(_measure(root, 1, 5).iter("KeySig")) == []
    assert bar_tokens(root, 1, 5) == ["half:R", "quarter:R", "quarter:60"]


def test_the_bar_after_the_copy_gets_back_its_key():
    bars = _bars()
    bars[2] = KEY.format(-1) + bars[2]
    bars[3] = KEY.format(-4) + bars[3]   # back to the opening key in bar 4
    root = _score({1: bars, 2: _bars()})
    fix = _fix(first=2, last=3, measure=4)
    apply_fixes(root, [fix])
    keys = [[k.findtext("accidental") for k in _measure(root, 1, m).iter("KeySig")]
            for m in range(1, 8)]
    # Copy of 2-3 after 4: bar 5 is in -4 already (bar 4), bar 6 changes to -1, and
    # bar 7 (old bar 5) had been in -4, so it gets a -4 back.
    assert keys == [["-4"], [], ["-1"], ["-4"], [], ["-1"], ["-4"]]


@pytest.mark.parametrize("over, says", [
    ({"from": ["whole:67"]}, "bar 4 reads"),
    ({"first_from": ["whole:62"]}, "bar 2 reads"),
    ({"from": None}, "give 'from'"),
    ({"measure": 3}, "before 'last'"),
    ({"last": 1}, "not a span"),
    ({"last": 9, "measure": 9}, "no measure 9"),
    ({"verse": 0}, "not a verse number"),
])
def test_it_is_strict(root, over, says):
    with pytest.raises(FixError, match=says):
        apply_fixes(root, [_fix(**over)])


def test_a_missing_first_refuses_naming_the_entry(root):
    fix = _fix()
    del fix["first"]
    with pytest.raises(FixError, match=r"m4 \(writeout\): give 'first' and 'last'"):
        apply_fixes(root, [fix])


def test_a_volta_in_the_bars_refuses(root):
    volta = ('<Spanner type="Volta"><Volta><beginText>1</beginText><endings>1</endings>'
             '</Volta><next><location><measures>1</measures></location></next></Spanner>')
    bars = _bars()
    bars[3] = volta + bars[3]
    root = _score({1: bars, 2: _bars()})
    with pytest.raises(FixError, match="volta bracket over bars 4-4"):
        apply_fixes(root, [_fix()])


VOLTA = ('<Spanner type="Volta"><Volta><beginText>1</beginText><endings>1</endings>'
         '</Volta><next><location><measures>{}</measures></location></next></Spanner>')


def _bar_two_after_three(volta_bars):
    """A volta from bar 3 over `volta_bars` bars, and bar 2 written out after bar 3."""
    def unslurred():
        # Without the slur over bars 2-4, which crosses the same barline and refuses too.
        bars = _bars()
        bars[1] = bars[1].replace(_out("Slur", 2), "")
        bars[3] = bars[3].replace(_in("Slur", 2), "")
        return bars
    bars = unslurred()
    bars[2] = VOLTA.format(volta_bars) + bars[2]
    bars[2 + volta_bars] = _in("Volta", volta_bars) + bars[2 + volta_bars]
    root = _score({1: bars, 2: unslurred()})
    fix = _fix(first=2, last=2, measure=3, **{"from": ["half:64", "half:65"]})
    return root, fix


def test_a_volta_across_the_barline_it_goes_in_at_refuses():
    # The copy would play inside the ending (helper checks on #537).
    root, fix = _bar_two_after_three(2)
    with pytest.raises(FixError, match="volta bracket from bar 3 on staff 1 runs on past bar 3"):
        apply_fixes(root, [fix])


def test_a_volta_ending_on_the_bar_the_copy_goes_after_still_ends_there():
    root, fix = _bar_two_after_three(1)
    apply_fixes(root, [fix])
    assert volta_spans(_staff(root, 1)) == [(3, 3)]


def test_a_last_ending_running_to_the_end_of_the_score_refuses_a_copy_inside_it():
    """A bracket closing the score points a bar's length into its last bar (as `_add_volta`
    writes it), so one over bars 4-5 crosses the barline after bar 4 (review of #537)."""
    bars = _bars()
    bars[3] = ('<Spanner type="Volta"><Volta><beginText>2.</beginText><endings>2</endings>'
               '</Volta><next><location><measures>1</measures><fractions>1/1</fractions>'
               '</location></next></Spanner>') + bars[3]
    bars[4] += ('<Spanner type="Volta"><prev><location><measures>-1</measures>'
                '<fractions>-1/1</fractions></location></prev></Spanner>')
    root = _score({1: bars, 2: _bars()})
    assert volta_spans(_staff(root, 1)) == [(4, 5)]
    fix = _fix(first=2, last=2, measure=4)
    with pytest.raises(FixError, match="volta bracket from bar 4 on staff 1 runs on past bar 4"):
        apply_fixes(root, [fix])


def test_a_spanner_pointing_past_the_last_bar_refuses_naming_the_entry():
    bars = _bars()
    bars[2] = _chord("half", 64, _out("Slur", 9)) + _chord("half", 65)
    root = _score({1: bars, 2: _bars()})
    with pytest.raises(FixError, match=r"m4 \(writeout\): a slur from bar 3 .* past the last bar"):
        apply_fixes(root, [_fix()])


def test_a_verse_with_no_words_in_the_bars_refuses(root):
    with pytest.raises(FixError, match="verse 3 has no words in bars 2-4"):
        apply_fixes(root, [_fix(verse=3)])


def test_line_breaks_stay_with_the_original_bars():
    bars = _bars()
    bars[2] = "<LayoutBreak><subtype>line</subtype></LayoutBreak>" + bars[2]
    root = _score({1: bars, 2: _bars()})
    apply_fixes(root, [_fix()])
    assert len(list(_measure(root, 1, 3).iter("LayoutBreak"))) == 1
    assert [m for m in range(5, 8) if list(_measure(root, 1, m).iter("LayoutBreak"))] == []


def test_a_break_on_the_bar_the_copy_goes_after_moves_to_the_copys_end():
    """The copy joins that bar's system, as in the lyric map (review of #537)."""
    root = _score()
    brk = etree.SubElement(_measure(root, 1, 4), "LayoutBreak")
    etree.SubElement(brk, "subtype").text = "line"
    apply_fixes(root, [_fix()])
    assert [m for m in range(1, 9) if _measure(root, 1, m).find("LayoutBreak") is not None] \
        == [7]


def test_a_tie_across_the_barline_it_goes_in_at_refuses():
    bars = _bars()
    bars[3] = _chord("half", 67, _in("Slur", 2)) + _chord("half", 65, _out("Tie", 1))
    bars[4] = _chord("half", 65, _in("Tie", 1)) + _chord("half", 60)
    root = _score({1: bars, 2: _bars()})
    with pytest.raises(FixError, match="tie from bar 4 to bar 5"):
        apply_fixes(root, [_fix()])


def test_a_slur_across_the_barline_it_goes_in_at_refuses():
    """The owner chose to refuse rather than lengthen it (mechanism check on #537)."""
    bars = _bars()
    bars[3] = _chord("half", 67, _in("Slur", 2)) + _chord("half", 65, _out("Slur", 1))
    bars[4] = _chord("half", 65, _in("Slur", 1)) + _chord("half", 60)
    root = _score({1: bars, 2: _bars()})
    before = etree.tostring(root)
    with pytest.raises(FixError, match="a slur from bar 4 on staff 1 runs on past bar 4"):
        apply_fixes(root, [_fix()])
    assert etree.tostring(root) == before


def test_later_fixes_count_the_copied_bars(root):
    # The page's own rhythm for verse 2 in the copy of bar 3, now bar 6.
    bar = {"kind": "bar", "staff": 1, "measure": 6, "from": ["half:64", "half:65"],
           "to": [{"value": "note_4", "pitches": [64], "tpcs": [18]},
                  {"value": "note_4", "pitches": [64], "tpcs": [18]},
                  {"value": "note_2", "pitches": [65], "tpcs": [13]}],
           "why": "verse 2: two quarters"}
    done = apply_fixes(_score(), [_fix(), bar])
    assert len(done) == 2
    root = _score()
    apply_fixes(root, [_fix(), bar])
    assert bar_tokens(root, 1, 3) == ["half:64", "half:65"]
    assert bar_tokens(root, 1, 6)[:2] == ["quarter:64", "quarter:64"]


def test_bar_numbers_map_through_the_copy_both_ways():
    moves = bar_moves([_fix()])
    assert moves == [("ins", 4), ("ins", 5), ("ins", 6)]
    assert [after_moves(m, moves) for m in (1, 4, 5)] == [1, 4, 8]
    assert [before_moves(m, moves) for m in (4, 5, 6, 7, 8)] == [4, None, None, None, 5]


def test_the_copy_joins_the_system_before_it_in_the_metatags():
    systems = [{"system": 0, "start": 1, "end": 4}, {"system": 1, "start": 5, "end": 5}]
    meta = f'<metaTag name="lyricsSystemMap">{json.dumps(systems)}</metaTag>'
    root = _score(meta=meta)
    apply_fixes(root, [_fix()])
    got = json.loads(root.find(".//metaTag[@name='lyricsSystemMap']").text)
    assert [(e["start"], e["end"]) for e in got] == [(1, 7), (8, 8)]
