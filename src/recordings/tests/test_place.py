"""place.py on made-up sound. It needs src/recordings/requirements.txt (docs/recording-to-score.md) and is skipped without it."""
import json, os, sys
import pytest
np = pytest.importorskip("numpy")
for m in ("numba", "pretty_midi", "torch"): pytest.importorskip(m)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import place as L
import pretty_midi

PITCH = [40, 47, 54, 61, 68, 75]  # a note a bar, 2 s each


@pytest.fixture
def song(tmp_path):
    d = tmp_path / "own"; d.mkdir(); midi = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(0); midi.instruments.append(part)
    for i, p in enumerate(PITCH): part.notes.append(pretty_midi.Note(80, p, 2.0 * i, 2.0 * i + 2))
    midi.write(str(d / "score.mid"))
    (d / "timing.json").write_text(json.dumps(dict(points=[[2.0 * i, i, 0.0] for i in range(len(PITCH))], duration=2.0 * len(PITCH))))
    return str(tmp_path)


def sung(bars):
    """10 s of quiet, these (bar, seconds), 10 s of quiet."""
    ends = np.round(np.cumsum([10] + [s for _, s in bars] + [10]) * L.FPS).astype(int); n = np.diff(ends, prepend=0)
    rng = np.random.default_rng(0)
    X = [np.zeros((n[0], 88))] + [np.eye(88)[[PITCH[b] - 21] * k] for (b, _), k in zip(bars, n[1:])] + [np.zeros((n[-1], 88))]
    X = np.concatenate(X); loud = X.any(1); X = X + rng.random(X.shape) * .02
    return X.astype(np.float32), np.where(loud, -10.0, -70.0), np.zeros(len(X))


def test_a_hinted_jump_is_followed_and_an_unhinted_place_is_still_possible(song):
    way = [0, 1, 2, 3, 1, 2, 3, 4, 5]; heard = sung([(b, 2) for b in way]); hint = dict(jumps=[[3, 1]], starts=[], ends=[], bars=[2.0] * 6)
    got = lambda h, hints: [b[2] for b in L.place(song, ["own"], h, {"own": 9}, hints)[0]["bars"]]
    assert got(heard, {"own": hint}) == way
    assert got(sung([(b, 2) for b in range(6)]), {"own": hint}) == list(range(6))  # a hint is no rule
    assert got(heard, {"own": dict(hint, jumps=[])}) == got(heard, {})


def test_a_song_sung_at_another_tempo_than_the_hint_still_gets_its_bars(song):
    for s in (1.4, 3.0):  # hinted at 2 s a bar
        bars = L.place(song, ["own"], sung([(b, s) for b in range(6)]), {"own": 6}, {"own": dict(jumps=[], starts=[], ends=[], bars=[2.0] * 6)})[0]["bars"]
        assert [b[2] for b in bars] == list(range(6)) and all(abs(b[0] - 10 - s * i) < .3 for i, b in enumerate(bars))


def test_bars_take_the_length_they_were_sung_in(song):
    T, rest, at, nums = L.template(song, "own", 0, False, hint=dict(bars=[2.0, 6.0, 2.0, 2.0, 2.0, 2.0]))
    assert [round(a / 2 / L.FPS) for a in at] == [0, 2, 8, 10, 12, 14] and nums == list(range(6))
    assert T[int(7.5 * 2 * L.FPS)].argmax() == PITCH[1] - 21 and T[int(8.5 * 2 * L.FPS)].argmax() == PITCH[2] - 21


def test_a_hinted_start_and_end_inside_the_score_are_used_and_the_whole_song_is_still_possible(song):
    def got(way, **h):  # 5 s a bar: long enough that hurrying through the unsung bars costs more than a hinted start or end
        hint = dict(dict(jumps=[], starts=[], ends=[], bars=[5.0] * 6), **h)
        r = L.place(song, ["own"], sung([(b, 5) for b in way]), {"own": 6}, {"own": hint})[0]
        return [b[2] for b in r["bars"]], round(r["start"]), round(r["end"])
    assert got([2, 3, 4, 5], starts=[2]) == ([2, 3, 4, 5], 10, 30) and got([2, 3, 4, 5])[0] == list(range(6))
    assert got([0, 1, 2, 3], ends=[3]) == ([0, 1, 2, 3], 10, 30) and got([0, 1, 2, 3])[0] == list(range(6))
    assert got([2, 3], starts=[2], ends=[3]) == ([2, 3], 10, 20)
    assert got(range(6), starts=[2], ends=[3]) == (list(range(6)), 10, 40)  # a hint is no rule


def made(tmp_path, notes, bars, name="own"):
    """A score of these (pitch, start, end) and 2 s bars."""
    d = tmp_path / name; d.mkdir(); midi = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(0); midi.instruments.append(part)
    part.notes += [pretty_midi.Note(80, *x) for x in notes]; midi.write(str(d / "score.mid"))
    (d / "timing.json").write_text(json.dumps(dict(points=[[2.0 * i, i, 0.0] for i in range(bars)], duration=2.0 * bars)))


def heard(*parts):
    """(seconds, pitch or None, loudness) after each other."""
    n = [round(s * L.FPS) for s, _, _ in parts]; X = np.concatenate([np.eye(88)[[p - 21] * k] if p else np.zeros((k, 88)) for k, (_, p, _) in zip(n, parts)])
    return (X + np.random.default_rng(0).random(X.shape) * .02).astype(np.float32), np.concatenate([[float(d)] * k for k, (_, _, d) in zip(n, parts)]), np.zeros(sum(n))


def test_an_introduction_the_choir_does_not_sing_is_laid_over_the_playing_or_passed_over(tmp_path):
    made(tmp_path, [(p, 8.0 + 2 * i, 10.0 + 2 * i) for i, p in enumerate(PITCH)], 10)  # 4 bars before the first note, 6 sung
    tune = [(2, p, -10) for p in PITCH]; got = lambda h: L.place(str(tmp_path), ["own"], h, {"own": 10})[0]["bars"]
    played = got(heard((10, None, -70), (8, 90, -15), *tune, (10, None, -70)))
    assert [b[2] for b in played] == list(range(10)) and all(abs(b[0] - 10 - 2 * i) < .6 for i, b in enumerate(played))
    skipped = got(heard((18, None, -70), *tune, (10, None, -70)))
    assert abs(next(b[0] for b in skipped if b[2] == 4) - 18) < .6 and skipped[0][0] > 16.5

    h = heard((8, 90, -15), *tune, (10, None, -70)); row = dict(slug="own", start=8.0, end=20.0, sang=[8.0, 4, 0.0, 20.0, 9], bars=[[8.0 + 2 * i, i + 4, i + 4] for i in range(6)])
    assert L.unsung(row, str(tmp_path), *h[1:])["start"] < 1 and L.unsung(row, str(tmp_path), *h[1:], after=5.0)["start"] == 5  # the song before ends there
    moved = dict(row, bars=[[9.0, 4, 4]] + row["bars"][1:])  # by off_pitch_giving
    assert L.unsung(moved, str(tmp_path), *h[1:])["start"] == 9


@pytest.mark.parametrize("gap, db", [(8, -15), (1.5, -70)])  # played on, or a short silence that both take a second of
def test_two_songs_do_not_both_take_the_playing_between_them(tmp_path, gap, db):
    other = [43, 50, 57, 64, 71, 78]
    made(tmp_path, [(p, 2.0 * i, 2.0 * i + 2) for i, p in enumerate(PITCH)], 10)  # 4 bars after the last note
    made(tmp_path, [(p, 8.0 + 2 * i, 10.0 + 2 * i) for i, p in enumerate(other)], 10, "next")  # 4 bars before the first
    h = heard((10, None, -70), *[(2, p, -10) for p in PITCH], (gap, 90 if db > -70 else None, db), *[(2, p, -10) for p in other], (10, None, -70))
    a, b = L.place(str(tmp_path), ["own", "next"], h, {"own": 10, "next": 10})
    assert [x[2] for x in a["bars"]] == [x[2] for x in b["bars"]] == list(range(10))
    assert a["bars"][-1][0] <= a["end"] <= b["start"] and abs(a["end"] - 22 - gap / 2) < .6 and abs(b["start"] - 22 - gap / 2) < .6


def test_a_bar_line_inside_a_held_note_goes_by_the_usual_length(tmp_path):
    made(tmp_path, [(40, 0, 2), (47, 2, 4), (54, 4, 10), (61, 10, 12), (68, 12, 14)], 7)  # bars 3 and 4 begin inside the long note
    h = heard((10, None, -70), (2, 40, -10), (2, 47, -10), (9, 54, -10), (2, 61, -10), (2, 68, -10), (10, None, -70))
    at = {b[2]: b[0] for b in L.place(str(tmp_path), ["own"], h, {"own": 7})[0]["bars"]}
    assert abs(at[3] - 17) < .4 and abs(at[4] - 20) < .4


def test_a_song_is_not_stretched_over_one_that_is_not_in_the_list(song):
    other = heard(*[(2, p, -10) for _ in range(6) for p in (41, 47, 55, 61, 69)]); own = sung([(b, 2) for b in range(6)])
    rows = [dict(slug="own", key=0, start=0.0, end=90.0, bars=[[2.0 * i, i % 6, i % 6] for i in range(45)])]
    got = L.only_sung(0, rows, song, [np.concatenate(x) for x in zip(other, own)], 6)
    assert [b[2] for b in got["bars"]] == list(range(6)) and all(abs(x - 10 - len(other[0]) / L.FPS) < .3 for x in (got["start"], got["bars"][0][0]))
    assert L.only_sung(0, rows, song, own, 45) is rows[0]  # as long as it has been sung: left alone


def test_a_note_in_a_passage_left_out_does_not_move_the_bar_line_after_it():
    T = np.zeros((600, 88)); on = {0: 40, 100: 47, 200: 54, 290: 61, 320: 68, 500: 75}; ats = sorted(on) + [600]
    for a, b in zip(ats, ats[1:]): T[a:b, on[a] - 21] = 1
    bb = np.array([0, 100, 200, 300, 400, 500]); ss = np.r_[0:200, 300:600]  # bar 2 left out; bars 3 and 4 begin with no new note
    tt = np.arange(len(ss)) / 10; bi = np.searchsorted(bb, ss, "right") - 1; new = [0, 100, 200, 300, 400]
    assert L.held(tt, ss, T, bb, bi, new) == pytest.approx([0, 10, 20, 30, 40], abs=.2)


def test_the_checking_methods_are_told_how_the_song_was_sung_before_too(tmp_path, monkeypatch):
    hints = {"own": dict(jumps=[[2, 1]], starts=[], ends=[], bars=[2.0] * 6)}; told = []
    monkeypatch.setattr(L.ear, "audio", lambda p: None); monkeypatch.setattr(L.ear, "notes", lambda w, y, k: np.full((5 * L.ear.POOL // k, 88), w))
    monkeypatch.setattr(L.ear, "sound", lambda y: (np.zeros((5, 12)), np.zeros(5), np.zeros(5)))
    monkeypatch.setattr(L, "place", lambda songs, order, heard, usual, hints={}: told.append((heard[0].shape[1], hints)) or [])
    job = tmp_path / "job"; job.write_text(json.dumps(dict(audio="", songs="", orders=[["own"]], usual={}, hints=hints, weights=dict(trained=1, untrained=2))))
    L.main(str(job), str(tmp_path / "out"))
    assert told == [(88, hints), (88, hints), (12, hints)] and list(json.load(open(tmp_path / "out"))[0]) == ["trained", "untrained", "rules"]


def test_only_the_ears_asked_for_get_fine_bar_times(tmp_path, monkeypatch):
    monkeypatch.setattr(L.ear, "audio", lambda p: None); monkeypatch.setattr(L.ear, "notes", lambda w, y, k: np.full((5 * L.ear.POOL // k, 88), w))
    monkeypatch.setattr(L.ear, "sound", lambda y: (np.zeros((5, 12)), np.zeros(5), np.zeros(5)))
    monkeypatch.setattr(L, "place", lambda songs, order, *_: [dict(slug=s) for s in order])
    monkeypatch.setattr(L.fine, "added", lambda songs, row, heard: dict(row, given=[songs, len(heard)]))
    job = tmp_path / "job"; job.write_text(json.dumps(dict(audio="", songs="S", orders=[["own"]], usual={}, hints={}, fine=["trained"], weights=dict(trained=1, untrained=2))))
    L.main(str(job), str(tmp_path / "out"))
    assert json.load(open(tmp_path / "out")) == [dict(trained=[dict(slug="own", given=["S", 5 * L.ear.POOL // L.fine.POOL])], untrained=[dict(slug="own")], rules=[dict(slug="own")])]


def test_the_sung_order_names_bars_as_align_py_does():
    points = lambda numbers: [[2.0 * i + b, m, float(b)] for i, m in enumerate(numbers) for b in (0, 1)]
    bars = lambda ix: [[0.0, 0, i] for i in ix]; plain = points(range(10))
    assert L.sung_order(bars(range(10)), plain) == "1-10"
    assert L.sung_order(bars([0, 1, 2, 5, 6, 2, 3, 4]), plain) == "1-7,3-5"  # two bars not heard are no jump
    assert L.sung_order(bars([*range(10), *range(10)]), plain) == "1-10,1-10"
    twice = points([0, 1, 2, 0, 1, 2, 3])  # written out with its repeat: bars count in play order
    assert L.sung_order(bars([0, 1, 2, 3, 4, 5, 6, 3, 4, 5, 6]), twice) == "1-7,4-7"


def test_a_hint_made_from_another_version_of_the_score_is_left_out(song, capsys):
    heard = sung([(b, 2) for b in range(6)]); hint = dict(jumps=[[6, 0]], starts=[], ends=[], bars=[2.0] * 7)
    assert L.place(song, ["own"], heard, {"own": 6}, {"own": hint}) == L.place(song, ["own"], heard, {"own": 6})
    assert "own: its hint has 7 bars and the score 6" in capsys.readouterr().err


def test_passes_with_nothing_but_rests_do_not_hide_the_best_one(tmp_path):
    d = tmp_path / "own"; d.mkdir(); midi = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(0); midi.instruments.append(part)
    for i in (3, 4, 5): part.notes.append(pretty_midi.Note(80, PITCH[i], 2.0 * i, 2.0 * i + 2))  # three bars' rest first
    midi.write(str(d / "score.mid")); (d / "timing.json").write_text(json.dumps(dict(points=[[2.0 * i, i, 0.0] for i in range(6)], duration=12.0)))
    way = [0, 1, 2, 0, 1, 2, 3, 4, 5]; heard = sung([(b, 2) for b in way]); bars = [[10 + 2.0 * i, b, b] for i, b in enumerate(way)]
    got = L.capped(dict(slug="own", key=0, start=10.0, end=28.0, bars=bars), str(tmp_path), heard, 6)
    assert got["start"] == 16 and [b[2] for b in got["bars"]] == list(range(6))
