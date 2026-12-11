"""fine.py on made-up notes: no recording and no network. It needs src/recordings/requirements.txt and is skipped without it."""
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


def heard(lines, key=0):
    """The notes a perfect ear hears when bar i sounds from lines[i] to lines[i + 1]."""
    X = np.full((int((lines[-1] + 5) * fine.FPS), 88), .01)
    for p, a, z in zip(TUNE, lines, lines[1:]):
        if p: X[round((a - fine.LATE) * fine.FPS):round((z - fine.LATE) * fine.FPS), p - 21 + key] = .95
    return X


def row(starts, end, key=0, left=()):
    return dict(slug="", key=key, start=starts[0], end=end, form="1-8", bars=[[s, i, i] for i, s in enumerate(starts) if i not in left])


TRUE = [10.0, 12.2, 14.6, 16.8, 19.0, 22.5, 25.0, 27.5, 29.5]  # bar 5 is held


def test_every_bar_line_gets_to_where_the_notes_change(song):
    off = [.5, -.6, .7, -.4, .6, -.7, .5, 0, 0]
    bars, end = fine.fine(song, row([t + o for t, o in zip(TRUE, off)][:8], 29.5, key=2), heard(TRUE, 2))
    assert [b[1:] for b in bars] == [[i, i] for i in range(8)] and [b[0] for b in bars[:7]] == pytest.approx(TRUE[:7], abs=.2)
    assert bars[7][0] == pytest.approx(TRUE[7], abs=.1) and end == pytest.approx(29.5, abs=.06)  # the end after a rest stays


def test_a_line_further_off_than_one_pass_reaches_gets_home(song):
    bars, _ = fine.fine(song, row([t + 1.6 for t in TRUE[:8]], 31.1), heard(TRUE))
    assert [b[0] for b in bars[:7]] == pytest.approx(TRUE[:7], abs=.2)


def test_a_bar_place_stepped_over_is_laid_between_its_neighbours(song):
    bars, _ = fine.fine(song, row(TRUE[:8], 29.5, left=(3,)), heard(TRUE))
    assert [b[2] for b in bars] == list(range(8)) and bars[3][0] == pytest.approx(TRUE[3], abs=.06)


def test_a_repeat_goes_back_and_a_row_without_a_place_is_left_alone(song):
    r = dict(slug="", key=0, start=10.0, end=18.0, form="1-2,1-2", bars=[[10.0, 0, 0], [12.0, 1, 1], [14.0, 0, 0], [16.0, 1, 1]])
    X = np.full((600, 88), .01)
    for k, p in enumerate(TUNE[:2] * 2): X[round((10 + 2 * k - fine.LATE) * fine.FPS):round((12 + 2 * k - fine.LATE) * fine.FPS), p - 21] = .95
    got = fine.added(song, r, X)["given"]
    assert [n for n, _ in got["bars"]] == [0, 1, 0, 1] and [t for _, t in got["bars"]] == pytest.approx([10, 12, 14, 16], abs=.2)
    assert (got["form"], got["verses"]) == ("1-2,1-2", 1) and fine.added(song, dict(slug="", start=None), X) == dict(slug="", start=None)


def test_notes_pooled_twice_are_the_coarse_ones():
    X = np.random.default_rng(0).random((64, 88)).astype(np.float32)
    assert np.allclose(ear.pool(ear.pool(X, fine.POOL), ear.POOL // fine.POOL), ear.pool(X, ear.POOL))
