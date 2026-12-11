"""Rounds against word lines, and two versions of a song against each other (#530)."""
import pytest

from src.score_export import compare, verses


def clock(*bars, seconds=2.0):
    """A timing.json that plays these bars (0-based) in turn."""
    points = []
    for i, bar in enumerate(bars):
        points += [[i * seconds, bar, 0.0], [(i + 1) * seconds, bar, 4.0]]
    return {"measures": max(bars) + 1, "duration": len(bars) * seconds, "points": points}


TWICE = clock(0, 1, 0, 1, 2)


def test_a_bar_played_over_and_over_is_counted_each_time():
    assert verses.rounds(TWICE) == {0: 2, 1: 2, 2: 1}
    assert verses.rounds(clock(0, 0, 0)) == {0: 3}


def test_word_lines_are_read_by_staff_with_the_parts_name(tmp_path):
    score = tmp_path / "s.mscx"
    score.write_text("""<museScore><Score>
      <Part><Staff id="1"/><trackName>Tenor</trackName></Part><Part><Staff id="2"/></Part>
      <Staff id="1"><Measure><voice><Chord><Lyrics><text>a</text></Lyrics>
        <Lyrics><no>1</no><text>b</text></Lyrics></Chord></voice></Measure><Measure/></Staff>
      <Staff id="2"><Measure/><Measure><voice><Chord><Lyrics><no>1</no><text>c</text></Lyrics>
        </Chord></voice></Measure></Staff></Score></museScore>""")
    assert [(li.part, li.bar, li.numbers) for li in verses.word_lines(str(score))] == [
        ("Tenor", 0, (1, 2)), ("Part 2", 1, (2,))]


@pytest.mark.parametrize("numbers, bar, wrong", [
    ((1, 2), 0, ""), ((1,), 0, ""), ((1,), 2, ""),
    ((1, 2, 3), 0, "words on lines 1, 2, 3, but played 2 times"),
    ((2,), 0, ""), ((2,), 2, ""),            # a second voice's words, or a refrain's
    ((1, 2), 2, "words on lines 1, 2, but played once"),
])
def test_every_round_needs_its_own_line_or_one_line_for_all(numbers, bar, wrong):
    said = verses.wrong_lines([verses.Line("T1", bar, numbers)], verses.rounds(TWICE))
    assert said == ([f"T1, bar {bar + 1}: {wrong}"] if wrong else [])


def test_an_unheard_verse_is_said_once_with_its_bars():
    lines = [verses.Line("T1", b, (1, 2, 3)) for b in (0, 1)]
    assert verses.unheard(lines, verses.rounds(TWICE)) == [
        "T1, bars 1-2: words for verse 3, but played 2 times"]


def test_a_line_sung_every_time_is_named_where_it_may_be_a_mistake():
    lines = [verses.Line("T1", 0, (1, 2)), verses.Line("B1", 0, (1,)),
             verses.Line("B2", 1, (2,)), verses.Line("B2", 2, (2,))]
    assert verses.sung_every_time(lines, verses.rounds(TWICE)) == [
        "B1, bar 1: one line of words where another voice has 2; it is sung every time",
        "B2, bar 2: words on line 2 only; they are sung every time",
        "B2, bar 3: words on line 2 only; they are sung the once it is played"]


def test_two_voices_on_one_staff_with_a_line_each_are_no_second_verse(tmp_path):
    score = tmp_path / "s.mscx"
    score.write_text("""<museScore><Score><Part><Staff id="1"/><trackName>A</trackName></Part>
      <Staff id="1"><Measure><voice><Chord><Lyrics><text>a</text></Lyrics></Chord></voice>
      <voice><Chord><Lyrics><no>1</no><text>b</text></Lyrics></Chord></voice></Measure></Staff>
      </Score></museScore>""")
    lines = verses.word_lines(str(score))
    assert [line.numbers for line in lines] == [(1,), (2,)]
    once = {0: 1}
    assert (verses.unheard(lines, once), verses.wrong_lines(lines, once), verses.verse_bars(lines)) == ([], [], set())


@pytest.mark.parametrize("heard, doubt", [
    ((0, 1, 0, 1, 2), None),
    ((0, 1, 2), "fewer times"),
    ((0, 1, 0, 1, 0, 1, 2), "more times"),
    ((0, 1, 0, 1, 2, 2), None),             # outside the verse bars every round has the same words
])
def test_a_recording_is_doubted_only_where_a_round_would_show_another_verse(heard, doubt):
    said = verses.recording_doubts(clock(*heard, seconds=2.3), TWICE, {0, 1})
    assert (doubt is None and not said) or any(doubt in s for s in said)


# ---------------------------------------------------------------------------
def music(steps="CDE", words=1, voice="1", duration=4, slur=False, first="la"):
    bars = "".join(
        f"""<measure number="{i + 1}"><attributes><divisions>1</divisions></attributes><note><pitch>
        <step>{s}</step><octave>4</octave></pitch><duration>{duration}</duration><voice>{voice}</voice>"""
        + ('<notations><slur type="start"/></notations>' if slur else "")
        + "".join(f'<lyric number="{n + 1}"><text>{first if n == 0 else "lu"}</text></lyric>' for n in range(words))
        + "</note></measure>" for i, s in enumerate(steps))
    return f"<score-partwise><part id='P1'>{bars}</part></score-partwise>".encode()


def version(xml=None, timing=TWICE, parts=({"name": "T1"},)):
    return {"musicxml": xml or music(), "timing": timing, "parts": list(parts)}


def test_words_and_repeats_may_differ():
    new = version(music(words=2), clock(0, 1, 0, 1, 0, 1, 2))
    assert compare.differences(version(), new) == ([], [], [])
    assert compare.word_numbers(new["musicxml"]) == {0: 2, 1: 2, 2: 2}


@pytest.mark.parametrize("new, said", [
    (version(music("CDEF")), "4 bars"),
    (version(music(duration=3)), "another length"),
    (version(timing=clock(0, 1, 0, 1, 2, seconds=2.2)), "another tempo"),
    (version(timing=clock(0, 1)), "never does"),
    (version(parts=[{"name": "T2"}]), "the parts are T2"),
])
def test_what_would_put_a_recording_out_of_line_stops_the_swap(new, said):
    wrong, _, _ = compare.differences(version(), new)
    assert said in "; ".join(wrong)


def test_other_notes_in_the_same_bars_are_asked_about_not_refused():
    """A later verse's rhythm (eeron-omat-taskit#440) keeps the bars a recording lines up on."""
    assert compare.differences(version(), version(music("CDF"))) == ([], ["T1, bars 3: other notes"], [])


def test_other_slurs_and_first_line_words_are_only_said():
    wrong, changed, said = compare.differences(version(), version(music(slur=True, first="li")))
    assert wrong == changed == [] and [s.split(": ")[1] for s in said] == ["other slurs", "other words on the first line"]


def test_notes_moved_between_parts_on_one_staff_are_seen():
    parts = [{"name": "T1", "staff": 0, "voices": [1]}, {"name": "T2", "staff": 0, "voices": [2]}]
    _, changed, _ = compare.differences(version(parts=parts), version(music(voice="2"), parts=parts))
    assert [w.split(",")[0] for w in changed] == ["T1", "T2"]


def test_a_quarter_tone_is_another_note():
    sharp = music().replace(b"</step>", b"</step><alter>0.5</alter>", 1)
    assert compare.differences(version(sharp), version())[1] == ["T1, bars 1: other notes"]
