"""fine.py on made-up notes: no recording and no network, but for the choir's pitch, which is measured from a made-up choir. It needs src/recordings/requirements.txt and is skipped without it."""
import json, os, sys
import pytest
np = pytest.importorskip("numpy")
for m in ("numba", "pretty_midi", "torch", "nnAudio", "librosa"): pytest.importorskip(m)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ear, fine
import pretty_midi

TUNE = [48, 52, 55, 60, 57, 53, 50, None]  # a note a bar of 2 s; nobody sings the last


@pytest.fixture
def song(tmp_path):
    pm = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(52); pm.instruments.append(part)
    part.notes += [pretty_midi.Note(90, p, 2 * i, 2 * i + 2) for i, p in enumerate(TUNE) if p]; pm.write(str(tmp_path / "score.mid"))
    (tmp_path / "timing.json").write_text(json.dumps(dict(duration=16.0, points=[[2.0 * i + b, i, b] for i in range(8) for b in (0.0, 1.0)])))
    return str(tmp_path)


NONE = .01


@pytest.fixture
def choir(monkeypatch):
    """choir(sung): the recording of notes sung as [(semitone, start, end), ...], for an ear that hears them without a fault. The recording
    holds its own clock, so that the ear knows which part of it it was given."""
    def choir(sung, key=0):
        def notes(weights, y, k, pitch, starts):
            assert (weights, k, starts) == ("W", fine.POOL, True) and pitch == ("pitch", key)
            n = len(y) // ear.HOP // k; X, O = np.full((n, 88), NONE), np.full((n, 88), NONE)
            for p, u, v in sung:
                u, v = (int(round((t - float(y[0]) + 1) * fine.FPS)) for t in (u, v)); X[max(u, 0):max(v, 0), p - 21] = .95
                if 0 <= u < n: O[u, p - 21] = .9
            return X, O
        monkeypatch.setattr(ear, "notes", notes); monkeypatch.setattr(fine, "pitch", lambda y, folder, bars, lines, key: ("pitch", key))
        return 1 + np.arange(int((max(v for *_, v in sung) + 8) * ear.SR)) / ear.SR  # never silent
    return choir


def tune(lines): return [(p, u, v) for p, u, v in zip(TUNE, lines, lines[1:]) if p]


def row(starts, end, key=0, left=(), form="1-8"):
    return dict(slug="", key=key, start=starts[0], end=end, form=form, bars=[[s, i, i] for i, s in enumerate(starts) if i not in left])


TRUE = [10.0, 12.2, 14.6, 16.8, 19.0, 22.5, 25.0, 27.5, 29.5]  # bar 5 is held


def test_every_bar_line_gets_to_where_the_notes_change(song, choir):
    off = [.5, -.6, .7, -.4, .6, -.7, .5, 0, 0]
    bars, end = fine.fine(song, row([t + o for t, o in zip(TRUE, off)][:8], 29.5, key=2), choir(tune(TRUE), 2), "W")
    assert [b[1:3] for b in bars] == [[i, i] for i in range(8)] and [b[0] for b in bars[:7]] == pytest.approx(TRUE[:7], abs=.1)
    assert bars[7][0] == pytest.approx(TRUE[7], abs=.1) and end == pytest.approx(29.5, abs=.06)  # the end after a rest stays
    assert [len(b[3]) for b in bars] == [0, 0, 0, 0, 1, 0, 0, 0] and bars[4][3][0] == [.985, pytest.approx(21.3, abs=.3)]  # the score waits at the held one's end


def test_a_line_further_off_than_one_round_reaches_gets_home(song, choir):
    bars, _ = fine.fine(song, row([t + fine.REACH + 1 for t in TRUE[:8]], 33.5), choir(tune(TRUE)), "W")
    assert [b[0] for b in bars[:7]] == pytest.approx(TRUE[:7], abs=.1)


def test_a_bar_place_stepped_over_is_laid_between_its_neighbours(song, choir):
    r = row(TRUE[:8], 29.5, left=(3,)); y = choir(tune(TRUE)); bars, _ = fine.fine(song, r, y, "W")
    assert [b[2] for b in bars] == list(range(8)) and bars[3][0] == pytest.approx(TRUE[3], abs=.06)
    assert fine.added(song, r, y, "W")["given"]["form"] == "1-8"


def test_a_bar_place_stepped_over_that_nobody_sang_is_left_out(song, choir):
    lines = [10.0, 12.0, 14.0, 16.0, 18.0, 20.0, 22.0, 24.0]; places = [0, 1, 2, 4, 5, 6, 7]  # the choir goes from bar 3 to bar 5
    y = choir([(TUNE[k], u, v) for k, u, v in zip(places, lines, lines[1:]) if TUNE[k]])
    r = dict(row(lines, 24.0), bars=[[s, k, k] for s, k in zip(lines, places)])
    bars, _ = fine.fine(song, r, y, "W")
    assert [b[2] for b in bars] == places and [b[0] for b in bars[:6]] == pytest.approx(lines[:6], abs=.1)
    assert fine.added(song, r, y, "W")["given"]["form"] == "1-3,5-8"


def test_when_only_one_of_laid_and_left_out_can_be_timed_that_one_is_used(song, choir, monkeypatch):
    r = row(TRUE[:8], 29.5, left=(3,)); y = choir(tune(TRUE)); real = fine.settle
    def settle(folder, row, y, weights, fill):
        if fill: raise fine.NoRoom
        return real(folder, row, y, weights, fill)
    monkeypatch.setattr(fine, "settle", settle)
    assert [b[2] for b in fine.fine(song, r, y, "W")[0]] == [0, 1, 2, 4, 5, 6, 7]
    monkeypatch.setattr(fine, "settle", lambda *a: (_ for _ in ()).throw(fine.NoRoom()))
    assert fine.added(song, r, y, "W")["given"] == {}


L = [10.0 + 2 * i for i in range(9)]  # bars of 2 s


def sang(song, choir, bars, places, lines=L, end=26.0):
    """The places fine() lays for a row that steps over a bar, the choir singing bars (place: start, end)."""
    y = choir([(TUNE[k], u, v) for k, (u, v) in bars.items() if TUNE[k]])
    r = dict(row(lines, end), bars=[[lines[k], k, k] for k in places])
    return [b[2] for b in fine.fine(song, r, y, "W")[0]]


def test_a_bar_stepped_over_where_the_choir_is_silent_is_left_out(song, choir):
    bars = {0: (10, 12), 1: (12, 14), 2: (14, 16), 4: (18, 20), 5: (20, 22), 6: (22, 24)}  # silence 16-18 where bar 3 would be
    assert sang(song, choir, bars, [0, 1, 2, 4, 5, 6, 7]) == [0, 1, 2, 4, 5, 6, 7]


def test_a_bar_stepped_over_next_to_the_last_chord_is_laid_when_it_is_sung(song, choir):
    bars = {k: (L[k], L[k + 1]) for k in range(7)}
    assert sang(song, choir, bars, [0, 1, 2, 3, 4, 6, 7]) == list(range(8))  # bar 5 stepped over, bar 6 the last chord
    assert sang(song, choir, bars, [0, 1, 2, 3, 4, 5, 7]) == list(range(8))  # the last chord itself stepped over


def test_a_bar_stepped_over_after_the_last_sung_chord_is_left_out(song, choir):
    bars = {k: (L[k], L[k + 1]) for k in range(6)}  # the choir stops after bar 5: bar 6 is never sung
    assert sang(song, choir, bars, [0, 1, 2, 3, 4, 5, 7]) == [0, 1, 2, 3, 4, 5, 7]


def test_of_two_bars_stepped_over_only_the_one_sung_is_laid(song, choir):
    lines = [10.0, 12.0, 14.0, 16.0, 16.0, 18.0, 20.0, 22.0, 24.0]  # by place: place.py goes from bar 2 to bar 5
    for sung in (3, 4):  # the choir sings bar 3 and skips bar 4, then the other way round
        bars = {0: (10, 12), 1: (12, 14), 2: (14, 16), sung: (16, 18), 5: (18, 20), 6: (20, 22)}
        assert sang(song, choir, bars, [0, 1, 2, 5, 6, 7], lines) == [0, 1, 2, sung, 5, 6, 7]


def test_a_bar_stepped_over_in_a_repeat_is_laid_only_on_the_pass_it_is_sung(song, choir):
    for first in (True, False):  # the choir sings bar 2 on the first pass and skips it on the second, then the other way round
        passes = [[0, 1, 2, 3, 4], [0, 1, 3, 4]] if first else [[0, 1, 3, 4], [0, 1, 2, 3, 4]]; t = 10.0; sung = []; bars = []
        for places in passes:
            for k in places: sung.append((TUNE[k], t, t + 2)); bars.append([t, k, k]); t += 2
        r = dict(slug="", key=0, start=10.0, end=t, form="1-5,1-5", bars=[b for b in bars if b[2] != 2])  # place.py steps over bar 2 on both
        assert [b[2] for b in fine.fine(song, r, choir(sung), "W")[0]] == passes[0] + passes[1]


def test_a_stop_before_a_bar_line_is_written_where_the_singing_ends(song, choir):
    lines = [10.0, 12.0, 14.0, 17.0, 19.0, 21.0, 23.0, 25.0, 27.0]; notes = tune(lines); notes[2] = (TUNE[2], 14.0, 16.0)  # a second of silence after bar 3
    silent = choir(notes); silent[int(16.05 * ear.SR):int(16.95 * ear.SR)] = 1e-4
    (line, *_, inner), after = fine.fine(song, row(lines[:8], 27.0), silent, "W")[0][2:4]
    assert (line, after[0]) == pytest.approx((14, 17), abs=.1) and len(inner) == 1 and inner[0] == [pytest.approx(.985), pytest.approx(16, abs=.15)]


def test_chords_inside_a_bar_have_their_own_times(tmp_path, choir):
    pm = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(52); pm.instruments.append(part)
    part.notes += [pretty_midi.Note(90, p, i, i + 1) for i, p in enumerate([48, 52, 55, 60, 57, 53])]; pm.write(str(tmp_path / "score.mid"))
    (tmp_path / "timing.json").write_text(json.dumps(dict(duration=6.0, points=[[2.0 * i, i, 0.0] for i in range(3)])))
    at = [5.0, 6.0, 7.0, 8.6, 9.6, 10.6, 11.6]  # the third chord is held
    bars, end = fine.fine(str(tmp_path), row([5.2, 6.9, 9.4], 11.8, form="1-3"), choir(list(zip([48, 52, 55, 60, 57, 53], at, at[1:]))), "W")
    assert [b[0] for b in bars] + [end] == pytest.approx([5, 7, 9.6, 11.6], abs=.1)
    assert [[f for f, _ in b[3]] for b in bars] == [[.5], [.485, .5], [.5]] and [b[3][-1][1] for b in bars] == pytest.approx([6, 8.6, 10.6], abs=.1)


def test_a_first_bar_with_only_a_grace_note_keeps_its_time(tmp_path, choir):
    pm = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(52); pm.instruments.append(part)
    part.notes += [pretty_midi.Note(90, 48, 0, .08), pretty_midi.Note(90, 52, 2, 4), pretty_midi.Note(90, 55, 4, 6)]; pm.write(str(tmp_path / "score.mid"))
    (tmp_path / "timing.json").write_text(json.dumps(dict(duration=6.0, points=[[2.0 * i, i, 0.0] for i in range(3)])))
    bars, end = fine.fine(str(tmp_path), row([5.0, 7.3, 8.8], 11.2, form="1-3"), choir([(52, 7, 9), (55, 9, 11)]), "W")
    assert [b[0] for b in bars] + [end] == pytest.approx([5, 7, 9, 11], abs=.1)


def test_a_repeat_goes_back_and_a_row_without_a_place_is_left_alone(song, choir):
    r = dict(slug="", key=0, start=10.0, end=18.0, form="1-2,1-2", bars=[[10.0, 0, 0], [12.0, 1, 1], [14.0, 0, 0], [16.0, 1, 1]])
    y = choir([(p, 10 + 2 * k, 12 + 2 * k) for k, p in enumerate(TUNE[:2] * 2)]); got = fine.added(song, r, y, "W")["given"]
    assert [b[0] for b in got["bars"]] == [0, 1, 0, 1] and [b[1] for b in got["bars"]] == pytest.approx([10, 12, 14, 16], abs=.1)
    assert (got["form"], got["verses"]) == ("1-2,1-2", 1) and fine.added(song, dict(slug="", start=None), y, "W") == dict(slug="", start=None)


def test_a_place_too_short_for_the_chords_gets_no_times(tmp_path, choir):
    pm = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(52); pm.instruments.append(part)
    part.notes += [pretty_midi.Note(90, 48 + i % 5, .1 * i, .1 * i + .1) for i in range(400)]; pm.write(str(tmp_path / "score.mid"))
    (tmp_path / "timing.json").write_text(json.dumps(dict(duration=40.0, points=[[2.0 * i, i, 0.0] for i in range(20)])))
    r = dict(slug="", key=0, start=5.0, end=6.0, form="1-20", bars=[[5 + .05 * i, i, i] for i in range(20)])  # 400 chords in about 60 frames
    assert fine.added(str(tmp_path), r, choir([(48, 5, 6)]), "W") == dict(r, given={})


def test_a_sinking_choir_is_followed(song):
    """Six notes sung from the print down to a semitone under it, with a voice's overtones."""
    lines = [4.0 * i for i in range(9)]; y = []
    for i, p in enumerate(TUNE):
        t = np.arange(4 * ear.SR) / ear.SR; y.append(sum(.1 * np.sin(2 * np.pi * h * 440 * 2 ** (((p or 0) - i / 6 - 69) / 12) * t) / h for h in range(1, 6)) * (p is not None))
    at, how = fine.pitch(np.concatenate(y).astype(np.float32), song, range(8), lines, 0)
    assert np.interp([2, 10, 18, 26], at, how) == pytest.approx([0, -.33, -.67, -1], abs=.2)


@pytest.mark.parametrize("loud", [.6, .8])
def test_a_shout_after_the_last_chord_does_not_hold_it(song, choir, monkeypatch, loud):
    """A shout is heard a little on every note, so it fits the last chord better than silence does; it still is not the chord."""
    y = choir(tune(TRUE)); real = ear.notes

    def shouted(weights, y, *a, **k):  # on top of the singing, as the ear's clock has it
        X, O = real(weights, y, *a, **k); X = X.copy(); u, v = (max(0, int(round((t - float(y[0]) + 1) * fine.FPS))) for t in (TRUE[7], TRUE[7] + 3))
        X[u:v] = np.maximum(X[u:v], loud); return X, O
    monkeypatch.setattr(ear, "notes", shouted)
    bars, end = fine.fine(song, row(TRUE[:8], 29.5), y, "W")
    # the last sung bar ends where the singing does, not at the shout's end (3 s later); in the shout the last chord and "stopped" weigh the
    # same, so it may go a few frames on
    assert bars[7][0] == pytest.approx(TRUE[7], abs=.2)


def test_an_ending_on_the_same_notes_is_held_to_its_end(tmp_path, choir):
    """When the last chords repeat one chord, that chord's fit is no baseline against itself: its end stays where the singing stops."""
    pm = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(52); pm.instruments.append(part)
    part.notes += [pretty_midi.Note(90, 48, i, i + 1) for i in range(4)]; pm.write(str(tmp_path / "score.mid"))
    (tmp_path / "timing.json").write_text(json.dumps(dict(duration=5.0, points=[[float(i), i, 0.0] for i in range(5)])))
    bars, end = fine.fine(str(tmp_path), row([10.0, 11.0, 12.0, 13.0, 14.0], 18.0, form="1-5"), choir([(48, 10, 14)]), "W")
    assert bars[4][0] == pytest.approx(14, abs=.1)


def test_short_chords_repeating_a_sounding_note_go_by_their_starts(tmp_path, choir):
    """Six short hits under a held note, sung late and faster than printed and ringing on between them: only where each starts shows them."""
    pm = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(52); pm.instruments.append(part)
    part.notes += [pretty_midi.Note(90, 60, 0, 2), pretty_midi.Note(90, 64, 2, 5)] + [pretty_midi.Note(90, 48, 2 + .5 * i, 2.2 + .5 * i) for i in range(6)]
    pm.write(str(tmp_path / "score.mid")); (tmp_path / "timing.json").write_text(json.dumps(dict(duration=6.0, points=[[0.0, 0, 0.0], [2.0, 1, 0.0], [3.5, 2, 0.0], [5.0, 3, 0.0]])))
    hits = [12.3 + .3 * i for i in range(6)]
    sung = [(60, 10, 12), (64, 12, 15), (48, hits[0], 14.5)] + [(48, t, t + .01) for t in hits[1:]]  # struck again at each hit, heard all along
    bars, _ = fine.fine(str(tmp_path), row([10.0, 12.0, 13.5, 15.0], 16.0, form="1-4"), choir(sung), "W")
    assert bars[2][0] == pytest.approx(hits[3], abs=.1)


def test_note_starts_weigh_more_where_the_choir_comes_back_after_a_breath():
    loud = np.zeros(200); loud[100:105] = -20; loud[150:155] = -8  # a breath, then a dip too small to be one
    back = fine.comeback(loud)
    assert back[105:110].all() and not back[:100].any()  # just after the breath
    assert not back[111:].any()  # not once it is long past, nor after the small dip


def test_where_the_choir_comes_back_a_note_start_pulls_and_a_missing_one_pushes_comeback_times_as_hard(song, choir, monkeypatch):
    """The comeback frames reach the search: there each chord's note start weight, heard (+) or not (-), is 1 + COMEBACK times as large."""
    seen, path = [], fine.path
    def spy(fit, rest, strike, *rest_):
        seen.append(strike.copy()); return path(fit, rest, strike, *rest_)
    monkeypatch.setattr(fine, "path", spy)
    def run(back):
        monkeypatch.setattr(fine, "comeback", lambda loud: back(len(loud))); seen.clear()
        fine.fine(song, row(TRUE[:8], 29.5, key=2), choir(tune(TRUE), 2), "W"); return seen[0]
    plain = run(np.zeros)
    def some(n): b = np.zeros(n); b[::3] = 1; return b
    weighed = run(some); on = some(plain.shape[1]) > 0
    assert (plain[:, on] > 0).any() and (plain[:, on] < 0).any()  # both signs are there to be weighed
    assert weighed[:, on] == pytest.approx(plain[:, on] * (1 + fine.COMEBACK)) and weighed[:, ~on] == pytest.approx(plain[:, ~on])


def carried_song(tmp_path):
    """Four bars of 2 s: one note, then a note tied over the next bar line, then a new note."""
    pm = pretty_midi.PrettyMIDI(); part = pretty_midi.Instrument(52); pm.instruments.append(part)
    part.notes += [pretty_midi.Note(90, 48, 0, 2), pretty_midi.Note(90, 52, 2, 6), pretty_midi.Note(90, 55, 6, 8)]; pm.write(str(tmp_path / "score.mid"))
    (tmp_path / "timing.json").write_text(json.dumps(dict(duration=8.0, points=[[2.0 * i, i, 0.0] for i in range(4)])))
    return str(tmp_path)


def test_a_chord_carried_over_a_bar_line_keeps_its_length_and_tempo_before_the_line(tmp_path, choir, monkeypatch):
    seen, path = [], fine.path
    def spy(fit, rest, strike, hold, held, stop, at, w, long, paces, tempo):
        seen.append((hold.copy(), tempo.copy())); return path(fit, rest, strike, hold, held, stop, at, w, long, paces, tempo)
    monkeypatch.setattr(fine, "path", spy)
    fine.fine(carried_song(tmp_path), row([10.0, 12.0, 14.0, 16.0], 18.0, form="1-4"), choir([(48, 10, 12), (52, 12, 16), (55, 16, 18)]), "W")
    hold, tempo = seen[0]
    assert hold[1] == tempo[1] == fine.CARRIED  # the tied note's chord before the line
    assert tempo[[0, 2, 3]] == pytest.approx(fine.TEMPO) and (hold[[0, 2]] < fine.CARRIED).all()


def test_a_wait_on_a_chord_carried_over_a_bar_line_goes_after_the_line(tmp_path, choir):
    """The tied note is held 2 s longer than printed: the line inside it stays at the tempo the song came in with, and the wait is the later bar's."""
    bars, end = fine.fine(carried_song(tmp_path), row([10.0, 12.0, 14.0, 17.0], 20.0, form="1-4"), choir([(48, 10, 12), (52, 12, 18), (55, 18, 20)]), "W")
    assert [b[0] for b in bars] + [end] == pytest.approx([10, 12, 14, 18, 20], abs=.15)
