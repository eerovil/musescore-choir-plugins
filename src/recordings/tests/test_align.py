"""Tests for align.py on made-up audio: no choir data. They need src/recordings/requirements.txt
(docs/recording-to-score.md) and are skipped without it."""

import json
import atexit
import shutil
import os
import subprocess
import sys
import contextlib
import io
import tempfile
import unittest
from unittest import mock

import pytest

for needed in ("librosa", "numba", "pretty_midi", "scipy", "soundfile"):
    pytest.importorskip(needed)
import numpy as np  # noqa: E402
import pretty_midi  # noqa: E402
import soundfile  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
# numba's compiled _dtw goes to a folder of the tests' own: one cached here, by the module name
# "align", made every later `python -I align.py` run fail on "No module named 'align'" when it
# loaded it from __pycache__ (eeron-omat-taskit#409: a whole concert run failed that way).
if "NUMBA_CACHE_DIR" not in os.environ:
    os.environ["NUMBA_CACHE_DIR"] = tempfile.mkdtemp(prefix="align-test-numba.")
    atexit.register(shutil.rmtree, os.environ["NUMBA_CACHE_DIR"], ignore_errors=True)
import align  # noqa: E402
import place  # noqa: E402

SR = 22050
CHORDS = [[60, 64, 67], [65, 69, 72], [67, 71, 74], [57, 60, 64]]  # C, F, G, Am: each bar its own sound
BAR = 2.0  # seconds per bar in the score


def score(folder: str, rest: float = 0.0, rest_bars: tuple = (0,), bar: float = BAR, tail: float = 0.05) -> dict:
    """A 4-bar score, one chord a bar; with rest, the first rest seconds of rest_bars are silent,
    and with tail the last tail seconds. Its timing ends with a point at the last bar's end, as
    song-app's does."""
    pm = pretty_midi.PrettyMIDI()
    inst = pretty_midi.Instrument(0)
    for i, chord in enumerate(CHORDS):
        for p in chord:
            inst.notes.append(pretty_midi.Note(80, p, i * bar + (rest if i in rest_bars else 0),
                                               (i + 1) * bar - (tail if i == 3 else 0.05)))
    pm.instruments.append(inst)
    pm.write(os.path.join(folder, "score.mid"))
    timing = {"version": 1, "measures": 4, "duration": 4 * bar,
              "points": [[i * bar + b * bar / 2, i, float(b)] for i in range(4) for b in range(2)] + [[4 * bar, 3, 2.0]]}
    json.dump(timing, open(os.path.join(folder, "timing.json"), "w"))
    return timing


def tone(chord: list[int], seconds: float, loud: float = 0.2) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    y = sum(np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * t) for p in chord) / len(chord)
    env = np.minimum(1, np.minimum(t, seconds - t) / 0.03)  # no clicks at the edges
    return loud * y * env


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SR))


def applause(seconds: float) -> np.ndarray:
    return np.random.default_rng(1).normal(0, 0.15, int(seconds * SR))


def sung(bar: float, loud: float = 0.2, rest: float = 0.0, rest_bars: tuple = ()) -> np.ndarray:
    """One verse with every bar bar seconds long; rest_bars start with rest seconds of silence."""
    return np.concatenate([np.concatenate([silence(rest), tone(c, bar - rest, loud)]) if i in rest_bars
                           else tone(c, bar, loud) for i, c in enumerate(CHORDS)])


def run(parts: list[np.ndarray], verses: int, rest: float = 0.0, rest_bars: tuple = (0,),
        every: bool = False, bar: float = BAR, start: float = 0.0, end: float | None = None,
        tail: float = 0.05, extra: tuple = (), lengths: list[float] | None = None,
        span: tuple | None = None, keep: dict | None = None) -> tuple[str, list]:
    """align.py's printout and the bar starts it wrote (every point with every), for audio made of parts.
    With lengths, align.py runs in this process with those sung bar lengths given to its two-bar check,
    and the second value is the check record's said lines instead. span replaces the detected singing
    span; keep, when given, gets the whole timing.json."""
    with tempfile.TemporaryDirectory() as d:
        song = os.path.join(d, "song")
        os.mkdir(song)
        score(song, rest, rest_bars, bar, tail)
        wav = os.path.join(d, "concert.wav")
        y = np.concatenate(parts)
        soundfile.write(wav, y, SR)
        args = ["--concert", wav, "--start", str(start), "--end", str(len(y) / SR if end is None else end),
                "--verses", str(verses), "--song", song, "--song-prefix", "songs/test/song/1/",
                "--out", os.path.join(d, "out"), *extra]
        if lengths is None and span is None:
            out = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), *args],
                                 capture_output=True, text=True, check=True).stdout
        else:
            out = in_process(args, lengths, span)
        timing = json.load(open(os.path.join(d, "out", "timing.json")))
        if keep is not None:
            keep.update(timing)
        # Every line printed before the closing "wrote" line is kept in the check record, as printed:
        # the publish gate and Eero read that record.
        said = timing["check"]["said"]
        assert out.splitlines()[:-1] == said, (out, said)
        if lengths is not None:
            return out, said
        points = timing["points"]
        return out, [p[0] + 0.2 for p in points if every or p[2] == 0.0]  # without the 0.2 s lead


def in_process(args: list[str], lengths: list[float] | None, span: tuple | None = None) -> str:
    """align.py's main run here on args, its two-bar check fed the given sung bar lengths and its
    detected singing span replaced by span, when given: the rest of the run is real, so the test
    reaches the check through main and into the saved record."""
    real_off, real_lines = align.off_pieces, align.speed_lines
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(sys, "argv", ["align.py", *args]))
        if lengths is not None:
            stack.enter_context(mock.patch.object(align, "off_pieces", lambda _, printed, per=0:
                                                  real_off(lengths, printed, per)))
            stack.enter_context(mock.patch.object(align, "speed_lines", lambda f, s, n, _, printed, bar, song:
                                                  real_lines(f, s, n, lengths, printed, bar, song)))
        if span is not None:
            stack.enter_context(mock.patch.object(align, "sung_span", lambda quiet, dt: span))
        out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        align.main()
    return out.getvalue()


class EndToEnd(unittest.TestCase):
    def assertNear(self, got: list, want: list, within: float = 0.5) -> None:
        self.assertEqual(len(got), len(want))
        for g, w in zip(got, want):
            self.assertLess(abs(g - w), within, f"bars at {got}, wanted {want}")

    def test_quiet_lead_in(self):
        """The first bar starts where the singing does, not at the cut's start."""
        out, bars = run([silence(3), sung(2.0), silence(1)], 1)
        self.assertNear(bars, [3, 5, 7, 9])
        self.assertNotIn("while the choir sings", out)  # a cut already in the pauses gets no warning
        self.assertNotIn("ASK:", out)

    def test_applause_lead_in(self):
        """Applause as loud as the singing is not taken for it (Eero, #344)."""
        out, bars = run([applause(4), silence(1), sung(2.0), applause(3)], 1)
        self.assertNear(bars, [5, 7, 9, 11])
        self.assertNotIn("while the choir sings", out)  # a cut already in the pauses gets no warning
        self.assertNotIn("ASK:", out)

    def test_pause_between_verses(self):
        """The score waits through the breath between verses."""
        out, bars = run([silence(1), sung(2.0), silence(2), sung(2.0), silence(1)], 2)
        self.assertNear(bars, [1, 3, 5, 7, 11, 13, 15, 17])

    def test_pause_the_score_lacks(self):
        """The choir stops for 2 s inside the song where the score runs on: the score holds, and the
        next bar starts where the singing resumes (eeron-omat-taskit#357)."""
        v = sung(2.0)
        out, bars = run([silence(1), v[:int(4 * SR)], silence(2), v[int(4 * SR):], silence(1)], 1)
        self.assertNear(bars, [1, 3, 7, 9], within=0.3)
        self.assertIn("pauses in", out)

    def test_interlude_the_score_lacks(self):
        """A softer interlude in other notes (a piano between verses' lines, 20 dB under the singing)
        is waited through too (#357)."""
        v = sung(2.0)
        out, bars = run([silence(1), v[:int(4 * SR)], tone([62, 66, 69], 3.0, loud=0.02), v[int(4 * SR):],
                         silence(1)], 1)
        self.assertNear(bars, [1, 3, 8, 10], within=0.3)

    def test_rests_sung_as_silence_are_not_pauses(self):
        """The score's own rests heard as silence keep their length: the score is not squeezed as if
        they were pauses it lacks (helper check on #181)."""
        out, points = run([silence(1), sung(3.0, rest=1.5, rest_bars=(0, 1, 2, 3)), silence(1)], 1,
                          rest=1.5, rest_bars=(0, 1, 2, 3), bar=3.0)
        self.assertNear(points, [1, 4, 7, 10], within=0.4)

    def test_sung_much_slower_than_the_score(self):
        """2.5 times the score's length, past the path's double-speed limit."""
        out, bars = run([silence(1), sung(5.0), silence(1)], 1)
        self.assertNear(bars, [1, 6, 11, 16], within=1.0)

    def test_score_opening_on_a_rest(self):
        """The written rest is put in the quiet before the first note, not squeezed onto it."""
        out, points = run([silence(1), sung(2.0, rest=1.0, rest_bars=(0,)), silence(1)], 1, rest=1.0, every=True)
        # bar 1 (a rest) at 1, its sung half at 2, then bars 2-4, and the end of the last bar
        self.assertNear(points, [1, 2, 3, 4, 5, 6, 7, 8, 9])

    def test_rest_in_a_split_second_verse(self):
        """Each verse lined up on its own keeps its opening rest too."""
        v = sung(2.0, rest=1.0, rest_bars=(0,))[int(1.0 * SR):]
        out, points = run([silence(2), v, silence(3), v, silence(1)], 2, rest=1.0, every=True)
        self.assertNotIn("no pause", out)
        # each verse: its rest, its first sounding beat, bars 2-4 and their halves, the last bar's end
        self.assertNear(points, [1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17, 18, 19])

    def test_rests_at_both_sides_of_a_short_pause(self):
        """A verse's closing rest and the next verse's opening rest share a pause too short for both:
        the score never runs back in time (eeron-omat-taskit#344)."""
        v = sung(2.0)[int(1.5 * SR):int(6.5 * SR)]  # bar 1's first 1.5 s and bar 4's last 1.5 s are rests
        out, points = run([silence(1), v, silence(1), v, silence(1)], 2, rest=1.5, tail=1.5, every=True)
        self.assertNotIn("no pause", out)
        self.assertEqual(points, sorted(points))
        # verse 2's sung bar 2 still starts where it is sung
        self.assertNear([points[2], points[11]], [1.5, 7.5])
        # verse 1's end (point 8) and verse 2's start (point 9) meet in the middle of the 6-7 s pause:
        # both rests want 1.5 s
        self.assertNear(points[8:10], [6.5, 6.5], within=0.15)
        # a 0.5 s closing rest and a 1.5 s opening one split the 7-8 s pause 1:3, not at its middle
        v = sung(2.0)[int(1.5 * SR):int(7.5 * SR)]
        out, points = run([silence(1), v, silence(1), v, silence(1)], 2, rest=1.5, tail=0.5, every=True)
        self.assertEqual(points, sorted(points))
        self.assertNear(points[8:10], [7.25, 7.25], within=0.1)

    def test_verse_end_and_next_start_apart(self):
        """The last bar's end waits in its own verse; the next verse starts after the breath."""
        out, points = run([silence(1), sung(1.7), silence(2), sung(1.7), silence(1)], 2, every=True, bar=1.7)
        # a score 6.8 s long, so verse 2 starts at no whole multiple of a second
        want = [1 + 0.85 * i for i in range(9)]
        self.assertNear(points, want + [w + 8.8 for w in want])

    def test_loud_applause_and_a_rest_inside(self):
        """Applause far louder than quiet singing does not make the singing look like a rest."""
        loud_clap = np.random.default_rng(2).normal(0, 0.8, int(4 * SR))
        out, points = run([loud_clap, silence(1), sung(2.0, loud=0.02, rest=1.0, rest_bars=(2,)), silence(1)],
                          1, rest=1.0, rest_bars=(2,), every=True)
        self.assertNear(points, [5, 6, 7, 8, 9, 10, 11, 12, 13])

    def test_no_pause_between_verses(self):
        """Verses sung straight on are lined up together, and it says so."""
        out, bars = run([silence(1), sung(2.0), sung(2.0), silence(1)], 2)
        self.assertIn("no pause near verse 2", out)
        self.assertNear(bars, [1, 3, 5, 7, 9, 11, 13, 15])

    def test_two_bar_check_saved(self):
        """main runs the two-bar check and keeps what it says in the check record: an ASK over either
        limit, listen lines under them, nothing for a steady song. Six verses of four bars: 12 pieces."""
        audio = [silence(1), *[sung(2.0)] * 6, silence(1)]
        def said(changes: dict) -> list[str]:
            lengths = [2.0] * 24
            for i, x in changes.items():
                lengths[i] = x
            return [x for x in run(audio, 6, lengths=lengths)[1] if x.startswith(("ASK:", "listen:"))]
        self.assertEqual(said({}), [])
        listen = said({4: 4.0, 5: 4.0})  # one slow piece of 12: under 15%
        self.assertTrue(listen)
        self.assertTrue(all(x.startswith("listen: ") for x in listen))
        self.assertRegex(said({0: 1.0, 1: 1.0})[0], r"^ASK: 1 of 12 two-bar pieces \(8%\) ran over 1.5x faster")
        self.assertRegex(said({4: 4.0, 5: 4.0, 8: 4.0, 9: 4.0})[0],
                         r"^ASK: 2 of 12 two-bar pieces \(17%\) ran over 1.5x slower")
    def test_cut_inside_the_singing(self):
        """A cut that starts or ends on singing says so: its first or last notes are lost."""
        out, _ = run([sung(2.0)], 1)
        self.assertIn("the cut starts while the choir sings", out)
        self.assertIn("the cut ends while the choir sings", out)
        out, _ = run([silence(1), sung(2.0), silence(1)], 1)
        self.assertNotIn("while the choir sings", out)
        # a short pickup note before a breath is still singing
        out, _ = run([tone(CHORDS[3], 0.3), silence(0.7), sung(2.0), silence(1)], 1)
        self.assertIn("the cut starts while the choir sings", out)

    def test_singing_just_outside_the_cut(self):
        """A cut in a short breath, with singing on past it, asks for a person (#344)."""
        # 1 s quiet, a verse (1-9 s), a 0.6 s breath, more singing (9.6-17.6 s), 3 s quiet
        parts = [silence(1), sung(2.0), silence(0.6), sung(2.0), silence(3)]
        out, _ = run(parts, 1, end=9.3)
        self.assertIn("ASK: only a 0.6 s pause between the cut's last singing and singing after the cut", out)
        self.assertNotIn("singing before the cut", out)
        out, _ = run(parts, 1, start=9.3)
        self.assertIn("ASK: only a 0.6 s pause between singing before the cut and its first singing", out)
        self.assertNotIn("singing after the cut", out)
        # a real pause between songs asks nothing
        out, _ = run([silence(1), sung(2.0), silence(2.5), sung(2.0), silence(1)], 1, end=10.2)
        self.assertNotIn("ASK:", out)
        # a much louder song next door does not hide the cut's own quiet singing
        out, _ = run([silence(1), sung(2.0, loud=0.01), silence(0.6), sung(2.0, loud=0.8), silence(1)], 1, end=9.3)
        self.assertIn("ASK: only a 0.6 s pause", out)
        # a cough just past a real pause is not singing
        out, _ = run([silence(1), sung(2.0), silence(1.0), tone(CHORDS[0], 0.2, 0.5), silence(3)], 1, end=9.5)
        self.assertNotIn("ASK:", out)

    def test_intro_the_score_lacks(self):
        """An intro before the singing (#344): it asks, and --sung-from puts the
        score's opening rest there."""
        v = sung(2.0, rest=1.8, rest_bars=(0,))[int(1.8 * SR):]  # bar 1 is a rest but for its last 0.2 s
        parts = [silence(1), tone([62, 66, 69], 6), v, silence(1)]
        out, _ = run(parts, 1, rest=1.8)
        self.assertRegex(out, r"ASK: bar 2 \(\d+ s\) took over three times their share")
        out, bars = run(parts, 1, rest=1.8, extra=("--sung-from", "7.0"))
        self.assertNotIn("ASK:", out)
        self.assertNear(bars, [5.2, 7.2, 9.2, 11.2])
        for wrong in ("-1", "99"):  # before the cut, or past the singing
            with self.assertRaises(subprocess.CalledProcessError):
                run(parts, 1, rest=1.8, extra=("--sung-from", wrong))

    def test_outro_the_score_lacks(self):
        """An outro after the singing (#344): --sung-to keeps the last bars on the
        singing instead of stretching them over the outro."""
        # A made-up outro no longer pulls the last bar since pauses may hold the score (#181), but
        # a real piano outro still did, so this checks the option only.
        parts = [silence(1), sung(2.0), tone([62, 66, 69], 6), silence(1)]
        t = {}
        out, bars = run(parts, 1, extra=("--sung-to", "9.0"), keep=t)
        self.assertNotIn("ASK:", out)
        self.assertNear(bars, [1, 3, 5, 7])
        end, bar_, beat = t["points"][-1]
        self.assertEqual((bar_, beat), (3, 2.0))  # the score's end point, after the last bar's two beats
        self.assertNear([end + 0.2], [9.0], within=0.25)  # at the given end, the 0.2 s lead put back
        self.assertEqual(t["duration"], 16.0)  # the audio keeps the outro
        self.assertEqual(t["check"]["sung"][1], 9.0)

    def test_sung_from_and_sung_to_together(self):
        """Both ends given, past a detected end a loud intro made too early (review of #180): the start
        is checked against the given end, and the end against the start."""
        parts = [silence(1), tone([62, 66, 69], 4), silence(1), sung(2.0), silence(1)]
        out, bars = run(parts, 1, extra=("--sung-from", "6.0", "--sung-to", "14.0"), span=(1.0, 5.0))
        self.assertNotIn("ASK:", out)
        self.assertNear(bars, [6, 8, 10, 12])
        for wrong in (("--sung-from", "10.0", "--sung-to", "8.0"), ("--sung-from", "6.0", "--sung-to", "99")):
            with self.assertRaises(SystemExit):
                run(parts, 1, extra=wrong, span=(1.0, 5.0))
        for wrong in ("0.5", "99"):  # before the singing, or past the cut
            with self.assertRaises(subprocess.CalledProcessError):
                run(parts, 1, extra=("--sung-to", wrong))

    def test_sung_to_a_frame_past_the_cut(self):
        """A line-up's own singing end, a frame's end, can lie one frame past its cut (#540: 151.6 s
        in a 151.5 s cut): given back it is the cut's end; further past is still refused."""
        parts = [silence(1), sung(2.0), silence(1)]
        duration = sum(len(p) for p in parts) / SR
        t = {}
        run(parts, 1, extra=("--sung-to", f"{duration + 0.1:.1f}"), keep=t)
        self.assertEqual(t["check"]["sung"][1], round(duration, 2))
        with self.assertRaises(subprocess.CalledProcessError):
            run(parts, 1, extra=("--sung-to", f"{duration + 0.2:.1f}"))
        # nor does an end it finds itself go past the cut, with singing up to the last sample
        t = {}
        run([silence(1), sung(2.0)], 1, keep=t)
        self.assertLessEqual(t["check"]["sung"][1], t["duration"])
        # nor rounded back past a cut of fractional length (8.936 s: two decimals would give 8.94),
        # found or given, and the record given back is taken again
        parts = [silence(1), sung(2.0)[:-int(0.064 * SR)]]
        for extra in ((), ("--sung-to", "9.0")):
            t = {}
            run(parts, 1, extra=extra, keep=t)
            self.assertEqual(t["duration"], 8.936)
            self.assertLessEqual(t["check"]["sung"][1], t["duration"])
            run(parts, 1, extra=("--sung-to", str(t["check"]["sung"][1])))

    def test_part_of_the_song_repeated(self):
        """Bars 3-4 sung again (#344): --form lines the score up in that order, each bar
        keeping its own number; a wrong order or one with --verses is refused."""
        again = np.concatenate([tone(c, 2.0) for c in CHORDS[2:]])
        parts = [silence(1), sung(2.0), again, silence(1)]
        t = {}
        out, bars = run(parts, 1, extra=("--form", "1-4,3-4"), keep=t)
        self.assertNotIn("ASK:", out)
        self.assertNear(bars, [1, 3, 5, 7, 9, 11])
        self.assertEqual([m for s, m, b in t["points"] if b == 0.0], [0, 1, 2, 3, 2, 3])  # the bars the player marks
        self.assertEqual([s for s, m, b in t["points"]], sorted(s for s, m, b in t["points"]))
        for wrong in ("1-5", "3-2", "1-4,x", "0-4", ""):
            with self.assertRaises(subprocess.CalledProcessError):
                run(parts, 1, extra=("--form", wrong))
        with self.assertRaises(subprocess.CalledProcessError):
            run(parts, 2, extra=("--form", "1-4,3-4"))

    def test_in_form(self):
        timing = {"duration": 8.0, "points": [[0.0, 0, 0.0], [2.0, 1, 0.0], [4.0, 2, 0.0], [6.0, 3, 0.0]]}
        frames = round(8 * align.FPS)
        M1, rests = np.tile(np.arange(frames, dtype=float), (13, 1)), np.zeros(frames)
        t, M, r = align.in_form("1-4,3-4", timing, M1, rests, self.fail)
        self.assertEqual(t["duration"], 12.0)
        self.assertEqual([m for s, m, b in t["points"]], [0, 1, 2, 3, 2, 3])
        self.assertEqual([s for s, m, b in t["points"]], [0.0, 2.0, 4.0, 6.0, 8.0, 10.0])
        self.assertLessEqual(abs(M.shape[1] - 12 * align.FPS), 2)  # each of the 2 parts rounds to whole frames
        self.assertEqual(M[0, round(8 * align.FPS)], round(4 * align.FPS))  # bar 3 again after bar 4
        self.assertEqual(len(r), M.shape[1])
        # a score with its own repeat (bars 1, 2, 1, 2, 3, 4): bars count in play order, so
        # "1-6,3-6" sings the repeat and the end again (eeron-omat-taskit#358)
        played = {"duration": 12.0, "points": [[2.0 * i, m, 0.0] for i, m in enumerate([0, 1, 0, 1, 2, 3])]}
        M2 = np.tile(np.arange(round(12 * align.FPS), dtype=float), (13, 1))
        t, M, r = align.in_form("1-6,3-6", played, M2, np.zeros(M2.shape[1]), self.fail)
        self.assertEqual([m for s, m, b in t["points"]], [0, 1, 0, 1, 2, 3, 0, 1, 2, 3])
        self.assertEqual(t["duration"], 20.0)
        with self.assertRaises(SystemExit):
            align.in_form("1-7", played, M2, rests, lambda m: sys.exit(m))
        # a score without repeats keeps the site's numbers even with one missing (bars 1, 2, 4)
        gap = {"duration": 6.0, "points": [[0.0, 0, 0.0], [2.0, 1, 0.0], [4.0, 3, 0.0]]}
        t, M, r = align.in_form("1-2,4-4", gap, M1, rests, self.fail)
        self.assertEqual([m for s, m, b in t["points"]], [0, 1, 3])
        # a part that ends before the missing number ends where the next bar starts
        ramp = np.tile(np.arange(round(6 * align.FPS), dtype=float), (13, 1))
        bars = [[0.0, 0, 0], [2.0, 1, 1], [4.0, 1, 1], [6.0, 3, 2]]  # bar 2 sung twice, as place.py's row has it
        for form, seconds in (("1-2,4-4", [0.0, 2.0, 4.0]), (place.sung_order(bars, gap["points"]), [0.0, 2.0, 2.0, 4.0])):
            t, M, r = align.in_form(form, gap, ramp, ramp[0], self.fail)
            self.assertEqual([p[0] for p in t["points"]], [2.0 * i for i in range(len(seconds))])
            self.assertEqual(t["duration"], 2.0 * len(seconds))
            f = round(2 * align.FPS)
            self.assertLessEqual(abs(M.shape[1] - len(seconds) * f), len(seconds))
            for i, s in enumerate(seconds):  # each bar's own sound, read at its middle
                self.assertLessEqual(abs(M[0, int((2 * i + 1) * align.FPS)] - (s + 1) * align.FPS), 2)
        with self.assertRaises(SystemExit):
            align.in_form("1-3", gap, M1, rests, lambda m: sys.exit(m))

    def test_play_bars_count_as_the_practice_loop_steps(self):
        """The player's passes (timing.ts passesOf): a bar repeated straight after itself shows as
        its beat going back, and of two starts at the same moment the later one counts."""
        self.assertEqual(align.play_bars([[0, 0, 0.0], [1, 0, 2.0], [2, 0, 0.0], [3, 1, 0.0]]), [0, 0, 1, 2])
        self.assertEqual(align.play_bars([[0, 0, 2.0], [1, 0, 4.0], [2, 1, 0.0], [4, 2, 0.0]]), [0, 0, 1, 2])
        self.assertEqual(align.play_bars([[0, 0, 0.0], [2, 1, 0.0], [2, 2, 0.0], [4, 3, 0.0], [6, 2, 0.0]]), [0, 1, 1, 2, 3])

    def test_cut_with_no_singing(self):
        """Silence and applause only: it says so, not that the cut is inside the singing."""
        with tempfile.TemporaryDirectory() as d:
            song = os.path.join(d, "song"); os.mkdir(song); score(song)
            wav = os.path.join(d, "c.wav"); soundfile.write(wav, np.concatenate([silence(4), applause(3), silence(3)]), SR)
            out = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", wav, "--start", "0",
                                  "--end", "10", "--verses", "1", "--song", song, "--song-prefix", "x",
                                  "--out", os.path.join(d, "out")], capture_output=True, text=True).stdout
            said = json.load(open(os.path.join(d, "out", "timing.json")))["check"]["said"]
        self.assertIn("ASK: no singing found", out)
        self.assertTrue(any(line.startswith("ASK: no singing found") for line in said))
        self.assertNotIn("while the choir sings", out)

    def test_failed_rerun_leaves_no_old_timing(self):
        """A rerun that fails after writing the new audio leaves no earlier timing.json beside it."""
        with tempfile.TemporaryDirectory() as d:
            song = os.path.join(d, "song"); os.mkdir(song); score(song)
            wav = os.path.join(d, "c.wav"); soundfile.write(wav, np.concatenate([silence(1), sung(2.0), silence(1)]), SR)
            out = os.path.join(d, "out"); os.mkdir(out)
            with open(os.path.join(out, "timing.json"), "w") as f:
                json.dump({"version": 1, "check": {"said": []}}, f)  # an earlier, clean run
            open(os.path.join(out, "check.wav"), "w").close()
            r = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", wav, "--start", "0",
                                "--end", "10", "--song", song, "--song-prefix", "x", "--out", out,
                                "--sung-from", "99"], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(os.path.exists(os.path.join(out, "audio.mp3")))
            self.assertFalse(os.path.exists(os.path.join(out, "timing.json")))
            self.assertFalse(os.path.exists(os.path.join(out, "check.wav")))

    def test_a_published_cut_is_lined_up_again_as_it_is(self):
        """--published-cut (#532): the site's audio.mp3 is read whole, not cut or encoded again, so the timing's
        seconds and duration are that file's, and audio.mp3 is the same bytes."""
        with tempfile.TemporaryDirectory() as d:
            song = os.path.join(d, "song"); os.mkdir(song); score(song)
            wav = os.path.join(d, "c.wav"); soundfile.write(wav, np.concatenate([silence(1), sung(2.0), silence(1)]), SR)
            first, again = os.path.join(d, "first"), os.path.join(d, "again")
            subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", wav, "--start", "0", "--end", "10",
                            "--song", song, "--song-prefix", "x", "--out", first], capture_output=True, text=True, check=True)
            published = os.path.join(d, "published.mp3"); shutil.copyfile(os.path.join(first, "audio.mp3"), published)
            r = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", published, "--published-cut",
                                "--song", song, "--song-prefix", "y", "--out", again], capture_output=True, text=True, check=True)
            with open(published, "rb") as f, open(os.path.join(again, "audio.mp3"), "rb") as g:
                self.assertEqual(f.read(), g.read())
            was, now = (json.load(open(os.path.join(x, "timing.json"))) for x in (first, again))
            import librosa
            self.assertAlmostEqual(now["duration"], len(librosa.load(published, sr=SR)[0]) / SR, places=3)
            starts = lambda t: [p[0] for p in t["points"] if p[2] == 0.0]
            self.assertTrue(starts(was) and len(starts(was)) == len(starts(now)), (starts(was), starts(now)))
            self.assertTrue(all(abs(a - b) < 0.05 for a, b in zip(starts(was), starts(now))), (starts(was), starts(now)))
            self.assertEqual(now["song_prefix"], "y")
            self.assertTrue(os.path.exists(os.path.join(again, "check.wav")))
            self.assertNotIn("ASK:", r.stdout)
            for wrong in (["--start", "0"], []):
                bad = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", published,
                                      *(["--published-cut", *wrong] if wrong else []),
                                      "--song", song, "--song-prefix", "y", "--out", again], capture_output=True, text=True)
                self.assertNotEqual(bad.returncode, 0)
            # the cut's own folder as --out would delete or overwrite the input: refused, the file kept
            with open(published, "rb") as f:
                kept = f.read()
            link = os.path.join(d, "link.mp3"); os.symlink(os.path.join(again, "audio.mp3"), link)
            for concert, mode in ((os.path.join(again, "audio.mp3"), ["--published-cut"]),
                                  (link, ["--published-cut", "--no-audio"]),
                                  (os.path.join(again, "audio.mp3"), ["--start", "0", "--end", "3", "--no-audio"])):
                bad = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", concert, *mode,
                                      "--song", song, "--song-prefix", "y", "--out", again], capture_output=True, text=True)
                self.assertNotEqual(bad.returncode, 0)
                self.assertIn("--concert is a file align.py writes", bad.stderr)
                with open(os.path.join(again, "audio.mp3"), "rb") as f:
                    self.assertEqual(f.read(), kept)

    def test_out_inside_this_repository_is_refused(self):
        inside = os.path.join(os.path.dirname(os.path.dirname(HERE)), "align-out-test")
        r = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", "x", "--published-cut",
                            "--song", "x", "--song-prefix", "x", "--out", inside], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("inside this repository", r.stderr)
        self.assertFalse(os.path.exists(inside))
        with tempfile.TemporaryDirectory() as d:     # a file under a safe-looking --out that leads into it
            os.symlink(os.path.join(HERE, "align.py"), os.path.join(d, "audio.mp3"))
            os.makedirs(os.path.join(d, "deep"))
            os.symlink(os.path.join(HERE, "tests"), os.path.join(d, "deep", "child"))   # any link under --out
            r = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", "x", "--published-cut",
                                "--song", "x", "--song-prefix", "x", "--out", d], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("inside this repository", r.stderr)

    def test_verses_must_be_one_or_more(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", "x", "--start", "0",
                            "--end", "1", "--verses", "0", "--song", "x", "--song-prefix", "x", "--out",
                            tempfile.mkdtemp()], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--verses must be 1 or more", r.stderr)


class Parts(unittest.TestCase):
    def test_runs_of(self):
        m = np.array([1, 1, 0, 1, 1, 1, 0], bool)
        self.assertEqual(align.runs_of(m, 3).tolist(), [0, 0, 0, 1, 1, 1, 0])

    def test_out_of_pauses(self):
        """A sung beat in a silent pause goes to its end; points stay in time order, also a resting
        point after it in the same pause and a bar's end and the next bar's start at one time."""
        pauses = [(9.0, 12.0)]
        self.assertEqual(align.out_of_pauses([8, 10, 10.5, 13], [True, True, False, True], pauses), [8, 12, 12, 13])
        self.assertEqual(align.out_of_pauses([10, 10, 11], [True, False, False], pauses), [12, 12, 12])
        self.assertEqual(align.out_of_pauses([8, 10, 11], [True, False, True], pauses), [8, 10, 12])  # a rest stays
        self.assertEqual(align.out_of_pauses([12, 13], [True, True], pauses), [12, 13])  # the pause's end is outside
        # a bar's end goes to where the singing stops when the next bar's start moves out of the stop
        self.assertEqual(align.out_of_pauses([8, 10, 10], [True, True, True], [(9.0, 12.0, 9.5)], [False, True, False]),
                         [8, 9.5, 12])
        self.assertEqual(align.out_of_pauses([8, 9.2, 9.2], [True, True, True], [(9.0, 12.0, 9.5)], [False, True, False]),
                         [8, 9.2, 12])  # it never goes later
        self.assertEqual(align.out_of_pauses([8, 12, 12], [True, True, True], [(9.0, 12.0, 9.5)], [False, True, False]),
                         [8, 9.5, 12])  # the next bar already starts at the stop's end
        self.assertEqual(align.out_of_pauses([8, 12.3, 12.3, 14], [True] * 4, [(9.0, 12.0, 9.5)], [False, True, False, False]),
                         [8, 9.5, 12.3, 14])  # a start just after the stop stays where the notes put it
        self.assertEqual(align.out_of_pauses([8, 10, 10, 14], [True, False, True, True], [(9.0, 12.0, 9.5)],
                                             [False, True, False, False]), [8, 9.5, 12, 14])  # a resting bar end too
        # after the stop, the rest of the bar comes no sooner than spread evenly up to the bar's end
        self.assertEqual(align.out_of_pauses([8, 10, 12.5, 16, 16], [True] * 5, [(9.0, 12.0, 9.5)],
                                             [False, False, False, True, False], [0, 4, 6, 8, 8]), [8, 12, 14, 16, 16])
        self.assertEqual(align.out_of_pauses([8, 10, 15, 16, 16], [True] * 5, [(9.0, 12.0, 9.5)],
                                             [False, False, False, True, False], [0, 4, 6, 8, 8]), [8, 12, 15, 16, 16])
        # the cut's last bar spreads up to its last point too
        self.assertEqual(align.out_of_pauses([8, 10, 12.5, 16], [True] * 4, [(9.0, 12.0, 9.5)],
                                             [False] * 4, [0, 4, 6, 8]), [8, 12, 14, 16])
        # two stops close together: the next start in the later one ends the bar at that one
        self.assertEqual(align.out_of_pauses([1, 3.4, 3.4], [True] * 3, [(2, 3, 2), (3.3, 4.5, 3.5)],
                                             [False, True, False]), [1, 3.4, 4.5])
        self.assertEqual(align.out_of_pauses([1, 3.8, 3.8], [True] * 3, [(2, 3, 2), (3.3, 4.5, 3.5)],
                                             [False, True, False]), [1, 3.5, 4.5])

    def test_stops(self):
        """A short dip that is mostly under QUIET_DB is a stop and ends where the sound comes back;
        a soft passage that only touches QUIET_DB is not (#357)."""
        f = int(align.FPS)
        db = np.full(10 * f, -10.0)
        P = np.zeros(10 * f)
        P[2 * f:int(3.2 * f)] = 1  # a 1.2 s dip, 0.6 s of it silent
        db[int(2.4 * f):3 * f] = align.QUIET_DB - 10
        P[5 * f:9 * f] = 1  # a 4 s soft passage, 0.4 s of it silent
        db[6 * f:int(6.4 * f)] = align.QUIET_DB - 10
        got = align.stops(db, P, np.zeros(10 * f))
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[0][2], 2.0, delta=0.05)  # where the singing stops
        self.assertAlmostEqual(got[0][0], 2.0 - align.STOP_EARLY, delta=0.05)  # a smoothed edge
        self.assertAlmostEqual(got[0][1], 3.0, delta=0.05)
        db[int(2.6 * f):int(2.8 * f)] = -10  # it ends where the singing comes back, not at a later quiet run
        db[2 * f:int(2.6 * f)] = align.QUIET_DB - 10
        self.assertAlmostEqual(align.stops(db, P, np.zeros(10 * f))[0][1], 2.6, delta=0.05)
        H = np.zeros(10 * f)
        H[int(2.4 * f):3 * f] = 1  # a silent run inside a soft dip: the dip's smoothed start
        self.assertAlmostEqual(align.stops(db, P, H)[0][0], 2.0 - align.STOP_EARLY, delta=0.05)
        # two silent runs in one dip with singing between: each is a stop
        db2 = np.full(10 * f, -10.0)
        P2, H2 = np.zeros(10 * f), np.zeros(10 * f)
        P2[1 * f:5 * f] = 1
        db2[1 * f:2 * f] = db2[int(2.3 * f):int(3.3 * f)] = align.QUIET_DB - 10
        H2[1 * f:2 * f] = H2[int(2.3 * f):int(3.3 * f)] = 1
        got = align.stops(db2, P2, H2)
        self.assertEqual([round(x, 1) for g in got for x in g], [1.0, 2.0, 1.0, 2.3, 3.3, 2.3])
        # and a beat in the second goes to its end
        self.assertAlmostEqual(align.out_of_pauses([0.5, 2.8], [True, True], got)[1], 3.3, delta=0.05)
        P[:] = 0
        self.assertAlmostEqual(align.stops(db, P, H)[0][0], 2.4, delta=0.05)  # a silent run's own start

    def test_a_softly_held_chord_is_not_a_stop(self):
        """A bar's last chord held softly for 2 s before 1 s of silence: the stop starts just before the
        silence, not where the chord went soft (#358)."""
        f = int(align.FPS)
        db, P = np.full(10 * f, -10.0), np.zeros(10 * f)
        P[2 * f:5 * f] = 1
        db[2 * f:4 * f] = align.QUIET_DB + 5
        db[4 * f:5 * f] = align.QUIET_DB - 10
        (a, b, since), = align.stops(db, P, np.zeros(10 * f))
        self.assertAlmostEqual(since, 4.0 - align.STOP_DECAY, delta=0.05)
        self.assertAlmostEqual(b, 5.0, delta=0.05)
        # the chord, sung at 3 s, stays where the notes put it
        self.assertEqual(align.out_of_pauses([1, 3, 5], [True] * 3, [(a, b, since)]), [1, 3, 5])

    def test_free_to_pass(self):
        """Free where the choir rests, and where every note has been held for HELD_AFTER s."""
        with tempfile.TemporaryDirectory() as d:
            score(d, rest=0.5)  # 2 s bars of one chord; bar 1 starts with a rest
            midi = os.path.join(d, "score.mid")
            _, rests = align.score_chroma(midi, 8.0)
            free = align.free_to_pass(midi, rests)
        at = lambda s: free[int(s * align.FPS)]
        self.assertEqual([at(0.2), at(0.6), at(1.5), at(2.2), at(2.6), at(3.5)], [1, 0, 1, 0, 1, 1])
        self.assertEqual([at(2.0), at(4.0), at(6.0)], [0, 0, 0])  # the frame main() reads for a note's own start

    def test_pool_keeps_the_silence_row(self):
        self.assertEqual(align.pool(np.ones((13, 10)), 3).shape, (13, 3))

    def test_odd_bars(self):
        """Bars far off the song's own speed; short bars may be sung through quickly."""
        self.assertEqual(align.odd_bars([4, 0.2, 4, 4, 13, 0.1], [2, 2, 2, 2, 2, 0.4]), ([1], [4]))
        self.assertEqual(align.odd_bars([4, 4, 4, 4, 0.2], [2, 2, 2, 2, 2]), ([], []))  # the cut clips the last
        # two verses of three bars: the first verse's last bar holds the pause between them
        self.assertEqual(align.odd_bars([4, 4, 30, 4, 4, 4], [2] * 6, 3), ([], []))
        self.assertEqual(align.odd_bars([4, 30, 4, 4, 4, 4], [2] * 6, 3), ([], [1]))
        # short verses whose ends hold long pauses: the pauses do not set the song's speed
        self.assertEqual(align.odd_bars([2, 20, 2, 20], [2] * 4, 2), ([], []))

    def test_off_pieces(self):
        """Two bars at a time far off the song's own speed, fast and slow apart; a verse's last bar is left out."""
        printed = [2.0] * 12
        self.assertEqual(align.off_pieces([2.0] * 12, printed), ([], [], 10))
        self.assertEqual(align.off_pieces([2, 2, 2, 4, 4, 2, 2, 2, 2, 2, 2, 2.0], printed), ([], [(3, 2.0)], 10))
        self.assertEqual(align.off_pieces([2, 2, 2, 1, 1, 2, 2, 2, 2, 2, 2, 2.0], printed), ([(3, 0.5)], [], 10))
        self.assertEqual(align.off_pieces([2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 0.1], printed), ([], [], 10))  # clipped end
        # two verses of six bars: the first verse's last bar holds the pause between them
        self.assertEqual(align.off_pieces([2, 2, 2, 2, 2, 30, 2, 2, 2, 2, 2, 2.0], printed, 6), ([], [], 8))

    def test_spans_of(self):
        self.assertEqual(align.spans_of([(3, 2.0), (4, 2.0), (8, 0.5)]), [(3, 5), (8, 9)])

    def test_questions(self):
        """A long steady span asks about a speed, a short slow one about a pause, a short fast one about a slip."""
        lengths = [2, 5, 2, 2, 1, 1, 2, 2, 2, 2, 4, 4, 4, 4, 4, 2, 2, 2, 2, 2.0]
        printed = [2.0] * 20
        fast, slow, _ = align.off_pieces(lengths, printed)
        q = align.questions(fast, slow, lengths, printed, lambda i: f"bar {i + 1}", "the song")
        self.assertEqual(q, ["Is there a pause the score lacks in bar 2? If not, the line-up slips there.",
                             "Is the song sung slower from bar 11 to bar 15? If not, the score there sits on "
                             "the wrong music.",
                             "Does the line-up slip at bar 5 to bar 6? They went by faster than the song's "
                             "own speed."])

    def test_speed_lines(self):
        """Each share asks on its own limit; under both, the spots are listen lines; a bar in a fast and a
        slow piece counts once."""
        bar, printed = (lambda i: f"bar {i + 1}"), [2.0] * 40
        def lines(lengths):
            fast, slow, n = align.off_pieces(lengths, printed)
            return align.speed_lines(fast, slow, n, lengths, printed, bar, "s")
        self.assertEqual(lines([2.0] * 40), [])
        two_fast = [2.0] * 40; two_fast[5:7] = [1, 1]  # one fast piece of 38: under 6%
        self.assertTrue(lines(two_fast))
        self.assertTrue(all(x.startswith("listen: ") for x in lines(two_fast)))
        fast = [2.0] * 40; fast[5:9] = [1, 1, 1, 1]  # three fast pieces of 38: 8%
        self.assertRegex(lines(fast)[0], r"^ASK: 3 of 38 two-bar pieces \(8%\) ran over 1.5x faster.*, 4 bars in all")
        slow = [2.0] * 40; slow[5:9] = [4, 4, 4, 4]  # three slow pieces: under 15%
        self.assertTrue(lines(slow))
        self.assertTrue(all(x.startswith("listen: ") for x in lines(slow)))
        slow[5:13] = [4] * 8  # seven slow pieces of 38: 18%
        self.assertRegex(lines(slow)[0], r"^ASK: 7 of 38 two-bar pieces \(18%\) ran over 1.5x slower")
        mixed = [1, 1, 6, 6, 2, 2, 2, 2, 2, 2, 2, 2.0]
        fast, slow_, n = align.off_pieces(mixed, [2.0] * 12)
        self.assertEqual(align.spans_of(fast), [(0, 1)])
        self.assertEqual(align.spans_of(slow_), [(1, 4)])
        self.assertIn("5 bars in all", align.speed_lines(fast, slow_, n, mixed, [2.0] * 12, bar, "s")[0])

    def test_stretch(self):
        m = np.vstack([np.arange(5.0)] * 13)
        s = align.stretch(m, 9)
        self.assertEqual(s.shape, (13, 9))
        self.assertEqual(s[0, -1], 4.0)

    def steady_song(self):
        """Six 1 s bars, each beat its own pitch class, sung exactly as printed."""
        n = int(6 * align.FPS)
        beat = (np.arange(n) * 4 // int(align.FPS)).clip(0, 23)
        m = np.zeros((13, n))
        m[beat % 12, np.arange(n)] = 1
        return m, [float(k) for k in range(7)], list(range(7))

    def test_clarity(self):
        m, score, starts = self.steady_song()
        quiet = np.zeros(m.shape[1])
        right = align.clarity(score, score, starts, m, m, quiet, 6.0)
        self.assertTrue((right[:6] > 0.5).all())
        # bars 3 and 4 put most of a bar late: their notes are heard where the score says other bars are
        late = [0.0, 1.0, 2.8, 3.8, 4.0, 5.0, 6.0]
        c = align.clarity(late, score, starts, m, m, quiet, 6.0)
        self.assertTrue((c[1:4] < align.UNCLEAR).all())
        self.assertTrue((c[[0, 4, 5]] > 0.5).all())
        # a bar heard only as quiet tells nothing, and counts as clear
        self.assertEqual(align.clarity(late, score, starts, m, m, np.ones(m.shape[1]), 6.0)[2], 1.0)

    def test_steady(self):
        m, score, starts = self.steady_song()
        late = [0.0, 1.0, 2.8, 3.8, 4.0, 5.0, 6.0]
        clear = align.clarity(late, score, starts, m, m, np.zeros(m.shape[1]), 6.0)
        times, runs = align.steady(late, score, starts, clear, [])
        self.assertEqual(runs, [(1, 3)])
        np.testing.assert_allclose(times, score)
        # a bar with a stop in it stays, and the run after it is spread from its end
        times, runs = align.steady(late, score, starts, clear, [(2.0, 2.5, 2.0)])
        self.assertEqual(runs, [(2, 3)])
        np.testing.assert_allclose(times, [0.0, 1.0, 2.8, 3.4, 4.0, 5.0, 6.0])
        # a run at the cut's start or end has no clear bar on one side and stays
        for c in ([-1, -1, 1, 1, 1, 1, 1], [1, 1, 1, 1, 1, -1, -1]):
            self.assertEqual(align.steady(late, score, starts, np.array(c, float), []), (late, []))
        # beats inside the run go with their score time
        times, _ = align.steady([0.0, 1.0, 1.2, 2.0, 3.0], [0.0, 1.0, 1.5, 2.0, 3.0], [0, 1, 3, 4],
                                np.array([1, -1, 1, 1.0]), [])
        np.testing.assert_allclose(times, [0.0, 1.0, 1.5, 2.0, 3.0])

    def test_one_tempo(self):
        m, score, starts = self.steady_song()
        # small wobbles at the bar lines pay nothing: one tempo from end to end
        wobbly = [0.0, 1.08, 1.94, 3.07, 3.95, 5.04, 6.0]
        np.testing.assert_allclose(align.one_tempo(wobbly, score, starts, [], m, m, 6.0), score, atol=1e-9)
        # the same song sung at half speed from bar 4 on: the change there pays, and stays
        slow = np.concatenate([m[:, :int(3 * align.FPS)], np.repeat(m[:, int(3 * align.FPS):], 2, axis=1)], axis=1)
        heard = [0.0, 1.0, 2.0, 3.0, 5.0, 7.0, 9.0]
        late = [0.0, 1.06, 1.95, 3.0, 5.08, 6.93, 9.0]
        np.testing.assert_allclose(align.one_tempo(late, score, starts, [], slow, m, 6.0), heard, atol=1e-9)
        # a bar with a stop in it stays, and so do its two bar lines
        times = align.one_tempo(wobbly, score, starts, [(2.2, 2.6, 2.2)], m, m, 6.0)
        self.assertEqual(times[2:4], wobbly[2:4])
        np.testing.assert_allclose(times[1], wobbly[2] / 2)

    def test_a_held_chord_may_stop_early(self):
        """Every bar's chord is let go 0.8 s before the bar ends: the next bar starts where the choir
        does, and the silence belongs to the held chord (#358)."""
        y = np.concatenate([np.concatenate([tone(c, 2.2), silence(0.9)]) for c in CHORDS])
        _, bars = run([silence(1), y, silence(1)], 1)
        np.testing.assert_allclose(bars, [1, 4.1, 7.2, 10.3], atol=0.25)

    def test_waits_reach_both_tempo_steps(self):
        """A wait the line-up paid for keeps its bar in steady() as well as in one_tempo(): steady()
        spreading it first would lose it."""
        v, given = sung(2.0), []
        real = align.steady

        def spy(times, score, starts, clear, pauses):
            given.extend(pauses)
            return real(times, score, starts, clear, pauses)
        with mock.patch.object(align, "steady", spy), mock.patch.object(align, "stops", lambda *_: []):
            run([silence(1), v[:int(4 * SR)], tone([62, 66, 69], 3.0, loud=0.02), v[int(4 * SR):], silence(1)], 1,
                span=(1.0, 12.0))
        self.assertTrue(any(y - x >= align.WAIT_MIN and x < 8 and y > 5 for x, y in given), given)

    def test_short_breath_between_verses_stays(self):
        """A breath too short for stops() (0.6 s) is still a pause for the tempo steps: verse 2 starts
        where the choir does, not halfway into the breath (the review of #199)."""
        _, bars = run([silence(1.5), sung(2.0), silence(0.6), sung(2.0), silence(1)], 2)
        self.assertLess(abs(bars[4] - 10.1), 0.1, bars)

    def test_short_pauses(self):
        """A short stop mid-song counts where the score sings on and the line-up has a point where the
        singing resumes; not where the score rests there, and not with every point elsewhere."""
        db = np.zeros(int(10 * align.FPS))
        db[int(3.0 * align.FPS):int(3.4 * align.FPS)] = -40
        score = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
        sings, rest = np.zeros(int(6 * align.FPS)), np.ones(int(6 * align.FPS))
        held = [0.0, 1.0, 2.0, 3.4, 4.4, 5.4, 6.4]
        (a, b), = align.short_pauses(db, held, score, sings, 6.0)
        self.assertAlmostEqual(a, 3.0, delta=0.1)
        self.assertAlmostEqual(b, 3.4, delta=0.1)
        self.assertEqual(align.short_pauses(db, held, score, rest, 6.0), [])
        self.assertEqual(align.short_pauses(db, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0], score, sings, 6.0), [])

    def test_one_tempo_inside_a_bar(self):
        """Beats rushed and then dragged inside a bar of the right length go even (#358);
        beats the recording really holds stay."""
        m, _, _ = self.steady_song()
        score = [0.0, 1.0, 1.25, 1.5, 1.75, 2.0, 3.0, 4.0, 5.0, 6.0]
        starts = [0, 1, 5, 6, 7, 8]
        rushed = [0.0, 1.0, 1.2, 1.44, 1.72, 2.0, 3.0, 4.0, 5.0, 6.0]
        np.testing.assert_allclose(align.one_tempo(rushed, score, starts, [], m, m, 6.0), score, atol=1e-9)
        # bar 2's last beat is held 2 s more
        at = lambda x: int(x * align.FPS)
        held = np.concatenate([m[:, :at(1.75)], np.repeat(m[:, at(1.8):at(1.8) + 1], at(2.25), axis=1), m[:, at(2):]], axis=1)
        times = [0.0, 1.0, 1.25, 1.5, 1.75, 4.0, 5.0, 6.0, 7.0, 8.0]
        np.testing.assert_allclose(align.one_tempo(times, score, starts, [], held, m, 6.0), times, atol=1e-9)

    def test_checks_read_the_line_up_not_the_spread(self):
        """Through main: bar 2 is held 7 s where the score gives it 2 s, and the checks ask about it.
        Marked unclear, bars 2-3 are spread evenly: the saved bar lengths change, but what the checks
        say stays as it is with every bar clear, as they read the line-up, not the spread."""
        def check(clear: list[float]) -> tuple[str, dict]:
            with tempfile.TemporaryDirectory() as d:
                song = os.path.join(d, "song")
                os.mkdir(song)
                score(song)
                wav = os.path.join(d, "concert.wav")
                y = np.concatenate([silence(1), tone(CHORDS[0], 2.0), tone(CHORDS[1], 7.0),
                                    tone(CHORDS[2], 2.0), tone(CHORDS[3], 2.0), silence(1)])
                soundfile.write(wav, y, SR)
                args = ["--concert", wav, "--start", "0", "--end", str(len(y) / SR), "--verses", "1", "--song",
                        song, "--song-prefix", "songs/test/song/1/", "--out", os.path.join(d, "out")]
                with mock.patch.object(align, "clarity", lambda *_: np.array(clear)):
                    out = in_process(args, None)
                return out, json.load(open(os.path.join(d, "out", "timing.json")))["check"]
        out, spread = check([1.0, -1.0, -1.0, 1.0])
        _, kept = check([1.0, 1.0, 1.0, 1.0])
        self.assertIn("kept the tempo through unclear bars: bar 2 to bar 3", out)
        self.assertGreater(kept["bar_lengths"][1], 5.0)
        self.assertAlmostEqual(spread["bar_lengths"][1], spread["bar_lengths"][2], delta=0.1)
        asks = lambda c: [x for x in c["said"] if x.startswith(("ASK:", "listen:"))]
        self.assertTrue(any("bar 2 " in x for x in asks(kept)), kept["said"])
        self.assertEqual(asks(spread), asks(kept))


class SungKeys(unittest.TestCase):
    """A choir that sinks or rises on the way (eeron-omat-taskit#358)."""

    # Twelve bars, each its own chord, so that a wrong key fits nowhere
    BARS = [[60, 64, 67], [65, 69, 72], [67, 71, 74], [57, 60, 64], [62, 65, 69], [64, 67, 71]] * 2

    def heard(self, steps: list[int]) -> tuple[np.ndarray, tuple]:
        """sung_keys() on a recording that sings bar i steps[i] half steps over the printed key."""
        n = 120  # frames a bar: a key must be sung long enough to pay for the move
        M = np.zeros((13, n * len(self.BARS)))
        A = M.copy()
        for i, chord in enumerate(self.BARS):
            for p in chord:
                M[p % 12, i * n:(i + 1) * n] = 1
                A[(p + steps[i]) % 12, i * n:(i + 1) * n] = 1
        args = (np.full(A.shape[1], align.HOLD_COST), np.zeros(A.shape[1]), np.ones(M.shape[1]))
        return align.sung_keys(A, M, 0, *args, align.FPS)[n // 2::n], (A, M)

    def test_steady_key(self):
        self.assertEqual(self.heard([0] * 12)[0].tolist(), [0] * 12)

    def test_key_sinks(self):
        steps = [1] * 5 + [0] * 7
        self.assertEqual(self.heard(steps)[0].tolist(), steps)

    def test_key_sinks_twice(self):
        """Two half steps off is tried once one half step off was sung."""
        steps = [0] * 4 + [-1] * 4 + [-2] * 4
        self.assertEqual(self.heard(steps)[0].tolist(), steps)

    def test_in_one_key(self):
        _, (A, M) = self.heard([1] * 5 + [0] * 7)
        keys = np.repeat([1, 0], [5 * 60, 7 * 60])  # one per two frames
        np.testing.assert_array_equal(align.in_one_key(A, 0, A.shape[1], keys, 2), M)

    def test_through_main(self):
        """Verse 2 starts a half step lower: the bars land where they are sung, and the key is told. The
        cost stays the one of a single key."""
        low = [[p - 1 for p in c] for c in CHORDS]
        v2 = np.concatenate([tone(c, 3.0) for c in low])
        out, bars = run([silence(1), sung(3.0), silence(1.5), v2, silence(1)], 2)
        self.assertIn("the key moves", out)
        np.testing.assert_allclose(bars, [1, 4, 7, 10, 14.5, 17.5, 20.5, 23.5], atol=0.25)


class Keys(unittest.TestCase):
    """--keys: line_up tries only the keys asked, in the usual order (eeron-omat-taskit#409)."""

    def setUp(self):
        rng = np.random.default_rng(1)
        self.M = rng.random((13, 40))
        self.A = self.M.copy()
        self.A[:12] = np.roll(self.M[:12], 5, axis=0)  # sung 5 semitones up from the printed key
        n = self.A.shape[1]
        self.args = (np.full(n, 0.1), np.zeros(n), np.ones(self.M.shape[1]))

    def test_parse(self):
        self.assertEqual(align.keys_of("-3,-2,-1,0,1,2,3"), {9, 10, 11, 0, 1, 2, 3})
        self.assertEqual(align.keys_of("-6"), align.keys_of("6"))
        for bad in ("", "1,,2", "x", "12", "-12"):
            with self.assertRaises(Exception, msg=bad):
                align.keys_of(bad)

    def test_best_key_on_the_list_gives_the_same_line_up(self):
        full = align.line_up(self.A, self.M, None, *self.args)
        self.assertEqual(full[1], 5)
        some = align.line_up(self.A, self.M, None, *self.args, keys=align.keys_of("3,4,5,6"))
        self.assertEqual((full[0], full[1]), (some[0], some[1]))
        self.assertTrue(np.array_equal(full[2], some[2]))

    def test_best_key_off_the_list_is_not_tried(self):
        full = align.line_up(self.A, self.M, None, *self.args)
        some = align.line_up(self.A, self.M, None, *self.args, keys=align.keys_of("-3,-2,-1,0,1,2,3"))
        self.assertIn(some[1], {9, 10, 11, 0, 1, 2, 3})
        self.assertGreater(some[0], full[0])

    def test_a_given_shift_ignores_the_list(self):
        """Later spans reuse the first span's key: keys only narrows the first span's search."""
        got = align.line_up(self.A, self.M, 5, *self.args, keys=align.keys_of("0"))
        self.assertEqual(got[1], 5)

    def test_command_line(self):
        with mock.patch.object(sys, "argv", ["align.py", "--concert", "c", "--start", "0", "--end", "1",
                                             "--song", "s", "--song-prefix", "p", "--out", os.path.join(tempfile.gettempdir(), "o"),
                                             "--keys=-3,-2,-1,0,1,2,3"]), \
                mock.patch.object(os, "makedirs", side_effect=SystemExit("parsed")):
            with self.assertRaises(SystemExit) as stop:
                align.main()
        self.assertEqual(str(stop.exception), "parsed")


class NoAudio(unittest.TestCase):
    def test_same_timing_and_no_audio_left(self):
        """--no-audio writes the same timing.json byte for byte, removes an earlier run's audio, and
        leaves no temporary folder behind (eeron-omat-taskit#409)."""
        with tempfile.TemporaryDirectory() as d:
            song = os.path.join(d, "song")
            os.mkdir(song)
            score(song, 0.0, (0,), BAR, 0.05)
            wav = os.path.join(d, "concert.wav")
            y = np.concatenate([silence(1), sung(2.0), silence(1)])
            soundfile.write(wav, y, SR)
            tmp = os.path.join(d, "tmp")
            os.mkdir(tmp)
            files = {}
            for name, extra in (("with", []), ("without", ["--no-audio"])):
                out = os.path.join(d, name)
                os.mkdir(out)
                for stale in ("audio.mp3", "check.wav"):  # an earlier run's audio in the same folder
                    open(os.path.join(out, stale), "w").close()
                printed = subprocess.run(
                    [sys.executable, os.path.join(HERE, "align.py"), "--concert", wav, "--start", "0",
                     "--end", str(len(y) / SR), "--song", song, "--song-prefix", "songs/test/song/1/",
                     "--out", out, *extra], capture_output=True, text=True, check=True,
                    env={**os.environ, "TMPDIR": tmp}).stdout
                files[name] = sorted(os.listdir(out))
                said = json.load(open(os.path.join(out, "timing.json")))["check"]["said"]
                self.assertEqual(printed.splitlines()[:-1], said)
            self.assertEqual(files, {"with": ["audio.mp3", "check.wav", "timing.json"], "without": ["timing.json"]})
            self.assertEqual(open(os.path.join(d, "with", "timing.json"), "rb").read(),
                             open(os.path.join(d, "without", "timing.json"), "rb").read())
            self.assertEqual(os.listdir(tmp), [])

    def test_command_line(self):
        with mock.patch.object(sys, "argv", ["align.py", "--concert", "c", "--start", "0", "--end", "1",
                                             "--song", "s", "--song-prefix", "p", "--out", os.path.join(tempfile.gettempdir(), "o"), "--no-audio"]), \
                mock.patch.object(os, "makedirs", side_effect=SystemExit("parsed")):
            with self.assertRaises(SystemExit) as stop:
                align.main()
        self.assertEqual(str(stop.exception), "parsed")


class Table(unittest.TestCase):
    """align.py table, the cheap pass (eeron-omat-taskit#414)."""

    def concert(self, d: str) -> tuple[str, str]:
        song = os.path.join(d, "song"); os.mkdir(song); score(song)
        wav = os.path.join(d, "c.wav")
        soundfile.write(wav, np.concatenate([silence(1), sung(2.0), sung(2.0), silence(1), applause(2), silence(1),
                                             sung(2.5), silence(1)]), SR)
        return song, wav

    def test_a_cell_costs_what_the_full_run_costs_at_the_same_pooling(self):
        """The table's cost is main()'s check cost: the same cut, verse count by length and keys."""
        with tempfile.TemporaryDirectory() as d:
            song, wav = self.concert(d)
            out = os.path.join(d, "t.json")
            subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "table", "--concert", wav,
                            "--stretch", "0-18", "--stretch", "21-32", "--song", song, "--out", out,
                            "--max-frames", str(align.MAX_FRAMES), "--workers", "2"],
                           capture_output=True, text=True, check=True)
            cells = json.load(open(out))["cells"]
            self.assertEqual([(c["start"], c["end"], c["verses"]) for c in cells], [(0, 18, 2), (21, 32, 1)])
            for c in cells:
                o = os.path.join(d, f"run{c['start']:g}")
                subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", wav,
                                "--start", f"{c['start']:g}", "--end", f"{c['end']:g}", "--verses", str(c["verses"]),
                                "--song", song, "--song-prefix", "x", "--out", o, "--no-audio"],
                               capture_output=True, text=True, check=True)
                check = json.load(open(os.path.join(o, "timing.json")))["check"]
                self.assertEqual((c["cost"], c["transpose"]), (check["cost"], check["transpose"]))

    def test_a_failed_cell_writes_no_table(self):
        """One line-up that fails stops the whole table: no file, so no song is ranked out by it."""
        with tempfile.TemporaryDirectory() as d:
            song, wav = self.concert(d)
            out = os.path.join(d, "t.json")
            with open(out, "w") as f:
                f.write("an earlier table")  # not left behind to be read as this run's
            real = align.table_cost

            def fails_on_the_second(cut, s, verses, max_frames):
                if verses == 1:
                    raise RuntimeError("a line-up failed")
                return real(cut, s, verses, max_frames)
            with mock.patch.object(align, "table_cost", fails_on_the_second), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(RuntimeError):
                align.table_main(["--concert", wav, "--stretch", "0-18", "--stretch", "21-32", "--song", song,
                                  "--out", out, "--workers", "2"])
            self.assertEqual(sorted(os.listdir(d)), ["c.wav", "song"])

    def test_an_unreadable_score_or_a_bad_argument_leaves_no_old_table(self):
        """Every way the run can fail before the line-ups also removes an earlier table at --out."""
        with tempfile.TemporaryDirectory() as d:
            song, wav = self.concert(d)
            broken = os.path.join(d, "broken"); os.mkdir(broken)
            with open(os.path.join(broken, "timing.json"), "w") as f:
                f.write("not json")
            out = os.path.join(d, "t.json")
            for args, error in ((["--stretch", "0-18", "--song", broken], ValueError),
                                (["--stretch", "18-0", "--song", song], SystemExit),
                                (["--stretch", "0-18", "--song", song, "--song", song + "/"], SystemExit)):
                with open(out, "w") as f:
                    f.write("an earlier table")
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(error):
                    align.table_main(["--concert", wav, "--out", out, *args])
                self.assertFalse(os.path.exists(out), args)

    def test_a_stretch_that_ends_before_it_starts_is_refused(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "table", "--concert", "x",
                            "--stretch", "5-2", "--song", "x", "--out", "x"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("the end must come after the start", r.stderr)

    def test_max_frames_under_one_is_refused(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "table", "--concert", "x",
                            "--stretch", "0-2", "--song", "x", "--out", "x", "--max-frames", "0"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--max-frames must be 1 or more", r.stderr)


if __name__ == "__main__":
    unittest.main()


class GivenBars(unittest.TestCase):
    """--bars: the bar lines of another ear (eeron-omat-taskit#435)."""
    IDS = [0, 1, 2, 3]

    def given(self, bars, form=None, verses=1, end=10.0, start=0.0):
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            json.dump({"form": form, "verses": verses, "bars": bars, "end": end}, f)
            f.flush()
            return align.given_bars(f.name, None, 1, self.IDS, start, 12.0)

    def test_times_are_counted_from_the_cut(self):
        self.assertEqual(self.given([[0, 101.0, [[0.5, 102.5]]], [1, None], [2, 105.0, []], [3, 107.0]], end=109.0, start=100.0),
                         ([1.0, None, 5.0, 7.0], [[[0.5, 2.5]], [], [], []], 9.0))
        self.assertEqual(self.given([[0, 1.0], [1, 3.0], [2, 5.0], [3, 7.0]], end=99.0)[2], 12.0)  # never past the cut
        self.assertEqual(self.given([[0, 1.0], [1, 3.0], [2, 5.0], [3, 7.0, [[0.5, 11.0], [0.7, 12.5]]]], end=14.0)[1:], ([[], [], [], [[0.5, 11.0]]], 12.0))

    def test_a_bar_line_outside_the_cut_is_not_given(self):
        """Nor the chords of its bar: the same list serves a cut that starts or ends elsewhere."""
        bars = [[0, 99.0, [[0.5, 100.5]]], [1, 102.0], [2, 104.0, [[0.5, 105.0]]], [3, 112.0, [[0.5, 113.0]]]]
        self.assertEqual(self.given(bars, end=115.0, start=100.0), ([None, 2.0, 4.0, None], [[], [], [[0.5, 5.0]], []], 12.0))
        self.assertEqual(self.given(bars, end=115.0, start=98.0)[0], [1.0, 4.0, 6.0, None])

    def test_times_for_another_run_or_out_of_order_are_refused(self):
        good = [[0, 1.0], [1, 3.0], [2, 5.0], [3, 7.0]]
        for why, bars, more in (
                ("they are for", good, {"form": "1-4"}), ("they are for", good, {"verses": 2}),
                ("they are for", good[:3], {}), ("they are for", [good[0], [2, 3.0], [1, 5.0], good[3]], {}),  # as long, another order
                ("bar 2 .* does not come after", [good[0], [1, 1.0], *good[2:]], {}),
                ("bar 3 .* does not come after", [good[0], [1, None], [2, 0.5], good[3]], {}),
                ("bar 2 .* does not come after", [[0, 1.0, [[0.5, 3.2]]], *good[1:]], {}),  # a chord past the next bar line
                ("bar 1: its inner times", [[0, 1.0, [[0.5, 2.0], [0.4, 2.5]]], *good[1:]], {}),
                ("bar 1: its inner times", [[0, 1.0, [[1.0, 2.0]]], *good[1:]], {}),
                ("no bar line of theirs is inside the cut", [[0, -3.0], [1, None], [2, 12.0], [3, 14.0]], {"end": 16.0}),
                ("the end .* after the last given time", good, {"end": 7.0}),
                ("the end .* after the last given time", [*good[:3], [3, 7.0, [[0.5, 9.0]]]], {"end": 9.0})):
            with self.subTest(why=why, bars=bars, more=more), self.assertRaisesRegex(align.Unfit, why):
                self.given(bars, **more)

    def onto(self, lines, inner=None, end=8.0, times=range(8)):
        """Four bars of two beats, 2 s each, with the line-up's own times."""
        return align.onto_bars(list(times), [float(x) for x in range(9)], [(k, b) for k in self.IDS for b in (0.0, 1.0)], [0, 2, 4, 6],
                               lines, inner or [[]] * 4, end)

    def test_beats_follow_their_bar_lines(self):
        self.assertEqual([t for t, _, _ in self.onto([0.0, 3.0, 4.0, 6.0], end=9.0)], [0, 1.5, 3, 3.5, 4, 5, 6, 7.5])
        self.assertEqual(self.onto([None] * 4)[:3], [(0, 0, 0.0), (1, 0, 1.0), (2, 1, 0.0)])  # its own lines

    def test_chords_and_stops_inside_a_bar_are_written(self):
        # bar 1: its second beat comes late, at 1.4 s; bar 2: the singing stops at 2.9 s, on beat 0.8, and goes on at 3.5 s with the second beat
        out = self.onto([0.0, 2.0, 4.0, 6.0], [[[0.5, 1.4]], [[0.4, 2.9], [0.5, 3.5]], [], []])
        self.assertEqual(out[:6], [(0, 0, 0.0), (1.4, 0, 1.0), (2, 1, 0.0), (2.9, 1, 0.8), (3.5, 1, 1.0), (4, 2, 0.0)])
        # a score whose points are bar lines only (song-app and find.py write each bar's end too): no beat to write them on
        self.assertEqual(align.onto_bars([0.0, 2.0], [0.0, 2.0, 4.0], [(0, 0.0), (1, 0.0)], [0, 1], [0.0, 2.5], [[[0.5, 1.4]], []], 4.0),
                         [(0, 0, 0.0), (2.5, 1, 0.0)])

    def test_a_pickups_beats_keep_their_distance_to_the_first_bar_line(self):
        out = align.onto_bars([1.0, 2.0, 3.0], [0.0, 1.0, 2.0, 3.0], [(0, 3.0), (1, 0.0), (1, 1.0)], [1], [2.5], [[]], 4.5)
        self.assertEqual(out, [(1.5, 0, 3.0), (2.5, 1, 0.0), (3.5, 1, 1.0)])

    def test_its_own_lines_that_do_not_fit_are_laid_between_the_given_ones(self):
        bars = lambda *a, **k: [t for t, _, beat in self.onto(*a, **k) if beat == 0]
        own = (1, 1.5, 2, 3, 4, 5, 6, 7)
        self.assertEqual(bars([None, 0.5, 4.0, 6.0], times=own), [0, 0.5, 4, 6])  # a start cut off: bar 1's own line is after bar 2
        self.assertEqual(bars([None, None, 1.5, 6.0], times=own), [0, 0.75, 1.5, 6])
        self.assertEqual(bars([0.0, None, 1.5, 6.0]), [0, 0.75, 1.5, 6])
        self.assertEqual(bars([0.0, None, 4.0, 6.0], [[[0.5, 3.0]], [], [], []]), [0, 3 + 1 / 3, 4, 6])  # after the chord before it
        self.assertEqual(bars([0.0, 2.0, 6.5, None]), [0, 2, 6.5, 7.25])
        self.assertEqual(bars([0.0, 2.0, 4.5, None]), [0, 2, 4.5, 6])  # it fits: kept
        with self.assertRaisesRegex(align.Unfit, "bar 1 "):  # a chord past the next bar line
            self.onto([0.0, 2.0, 4.0, 6.0], [[[0.5, 2.5]], [], [], []])

    def line_up(self, bars, parts=None, end=9.0, **more):
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            json.dump({"form": None, "verses": 1, "bars": bars, "end": end}, f)
            f.flush()
            return run(parts or [silence(1), sung(2.0), silence(2)], 1, extra=("--bars", f.name), **more)

    def test_the_given_lines_are_written_and_the_rest_is_the_line_ups(self):
        with_, without = {}, {}
        out, bars = self.line_up([[0, 1.1, [[0.25, 2.0]]], [1, 3.3], [2, None], [3, 7.1]], keep=with_)
        _, own = run([silence(1), sung(2.0), silence(2)], 1, keep=without)
        np.testing.assert_allclose(bars, [1.1, 3.3, own[2], 7.1], atol=0.002)
        self.assertIn([1.8, 0, 0.5], with_["points"])  # the chord inside the bar, 0.2 s early as the bar lines
        self.assertTrue(with_["check"]["given_bars"])
        self.assertNotIn("given_bars", without["check"])
        self.assertNotIn("listen: the given", out)
        for key in ("cost", "transpose", "sung"):
            self.assertEqual(with_["check"][key], without["check"][key])
        self.assertEqual(with_["check"]["bar_lengths"][0], 2.2)

    def test_lines_far_from_its_own_are_named_but_never_asked_about(self):
        out, _ = self.line_up([[0, 1.0], [1, 4.2], [2, 6.2], [3, 7.0]])
        self.assertIn("listen: the given times are over 1 s from the line-up's own at bar 2 (4 s) to 3", out)
        self.assertNotIn("ASK", out)

    def test_a_refused_list_leaves_no_timing(self):
        for quiet, bars in ((1, [[0, 1.0], [2, 3.0], [1, 5.0], [3, 7.0]]),
                            (0, [[0, 0.05], [1, 0.1], [2, 5.0], [3, 7.0]])):  # the lead makes 0 of both
            with self.subTest(bars=bars), tempfile.TemporaryDirectory() as d:
                os.mkdir(song := os.path.join(d, "song"))
                score(song)
                soundfile.write(wav := os.path.join(d, "c.wav"), np.concatenate([silence(quiet), sung(2.0), silence(2)]), SR)
                json.dump({"form": None, "verses": 1, "bars": bars, "end": 9.0}, open(os.path.join(d, "bars.json"), "w"))
                r = subprocess.run([sys.executable, os.path.join(HERE, "align.py"), "--concert", wav, "--start", "0", "--end", str(quiet + 10),
                                    "--song", song, "--song-prefix", "songs/t/s/1/", "--out", os.path.join(d, "out"),
                                    "--bars", os.path.join(d, "bars.json")], capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("--bars: ", r.stderr)
                self.assertIn("bar", r.stderr)
                self.assertFalse(os.path.exists(os.path.join(d, "out", "timing.json")))


class Loudness(unittest.TestCase):
    """audio.mp3 is written at one loudness, whatever the concert's (eeron-omat-taskit#358)."""

    def cut(self, y):
        with tempfile.TemporaryDirectory() as d:
            soundfile.write(wav := os.path.join(d, "c.wav"), y, SR)
            mp3 = os.path.join(d, "a.mp3")
            before = align.read_cut(wav, 0, len(y) / SR, mp3)
            align.even_loudness(wav, 0, len(y) / SR, mp3)
            said = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", mp3, "-af", "ebur128=peak=true", "-f", "null", "-"],
                                  capture_output=True, text=True).stderr.rpartition("Summary:")[2]
            after = align.librosa.load(mp3, sr=SR)[0]
        return before, after, *(float(said.split(x)[1].split()[0]) for x in ("I:", "Peak:"))

    def test_a_loud_and_a_quiet_concert_come_out_alike_and_quiet_singing_stays_quiet(self):
        for loud in (0.02, 0.5):
            with self.subTest(loud=loud):
                before, after, level, _ = self.cut(np.concatenate([sung(2.0, loud), sung(2.0, loud / 4)]))
                self.assertAlmostEqual(level, align.LOUDNESS, delta=0.3)
                self.assertEqual(len(before), len(after))
                half = lambda y: np.std(y[:len(y) // 2]) / np.std(y[len(y) // 2:])
                self.assertAlmostEqual(half(after) / half(before), 1, delta=0.02)

    def test_a_clap_is_held_under_the_peak(self):
        y = sung(2.0, 0.1)
        y[SR:SR + 200] = 0.9 * np.hanning(200) * np.sin(np.arange(200))
        *_, level, peak = self.cut(y)
        self.assertLess(peak, 0)
        self.assertAlmostEqual(level, align.LOUDNESS, delta=1)

    def test_a_silent_cut_is_left_alone(self):
        before, after, *_ = self.cut(np.zeros(3 * SR))
        np.testing.assert_array_equal(before, after)
