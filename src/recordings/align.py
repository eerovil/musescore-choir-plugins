"""Cut one song out of a concert recording and line the song's score up with it
(eerovil/eeron-omat-taskit#344). Writes what stemmanauhat-cf's publish-recording.sh uploads:

  audio.mp3    the cut, 160 kbit/s stereo, at the loudness of every other recording on the site
  timing.json  the song's timing.json (version 1) with every point moved to recording seconds,
               one pass of the printed music per verse
  check.wav    the cut with a click at every bar line on the right channel: listen to it before
               publishing; the clicks should fall on the bar lines

  python align.py --concert concert.m4a --start 2036 --end 2121 --verses 2 \
      --song <dir with the live score.mid and timing.json> --song-prefix songs/<choir>/<slug>/<version>/ --out <dir>

Run it in a venv with requirements.txt and ffmpeg on PATH. The concert and every file written are
the choir's data: keep them outside this repository (it is public).

How: the cut's and the score's chroma (how much of each of the 12 pitch classes sounds, frame by
frame) are compared by dynamic time warping, trying all 12 transpositions; the cheapest path maps
score time to recording time. It prints the bar lengths so a wild bar (a pause, applause) shows.

The score starts where the singing starts, not at the cut's start: a quiet lead-in would
otherwise be matched to the first notes and set them moving early. With more than one verse,
each verse is lined up on its own between the breaths the choir takes between them, so the
score waits through the pause instead of running on into the next verse (eeron-omat-taskit#344).
When no such pause shows near where a verse should end, the verses are lined up together.
Inside a verse the score may also stand still through a pause or a soft interlude it lacks,
and a sung beat in a silent pause moves to where the singing resumes (eeron-omat-taskit#357).
Bars whose notes tell little about where they are sung keep the tempo of the clear bars
around them (eeron-omat-taskit#358), and the tempo changes at a bar line only where that makes
the match clearly better (TEMPO_GAIN). A choir that sinks or rises a half step on the way is
followed, so the rest of the song still matches (KEY_GAIN).

  python align.py table --concert concert.m4a --stretch 2036-2121 [--stretch ...] --song <dir> [--song ...] \
      --out table.json

is the cheap pass (eeron-omat-taskit#414): each song on each stretch at its verse count by length,
pooled to TABLE_FRAMES frames a side, for the cost per frame and key alone. One command for a whole
concert (its workers are forked processes); it writes the table only when every cell has a cost.
"""
import argparse
import contextlib
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import warnings

import librosa
import numba
import numpy as np
import pretty_midi
import soundfile
from scipy.spatial.distance import cdist

warnings.filterwarnings("ignore")
SR, HOP = 22050, 512
FPS = SR / HOP
# How loud (dB under the cut's loudest moment) counts as singing; the breaths between verses
# measured -32 to -47 dB on one concert, the singing above -25.
QUIET_DB = -30
APPLAUSE_FLATNESS = 0.06
APPLAUSE_MIN = 1.5  # seconds
QUIET_MIN = 0.4   # seconds of quiet that make a pause between verses
# Seconds of pause expected between two songs. On three concerts' 45 cuts the pause after a
# song's end measured 2.0 s or more, except where the next song started at once; a cut that
# stopped between two rounds of one song had well under a second (Eero, eeron-omat-taskit#344).
PAUSE_MIN = 1.5
LOUDNESS, PEAK = -20.0, -0.5  # LUFS and dB of every written cut; limited peaks go 1 dB lower, as the MP3 puts some back
LOOK = 8.0  # seconds read past each end of the cut to find that pause
SILENCE_WEIGHT = 0.7  # 0.7 and 1.5 gave the same path on a song sung almost as speech
# Two bars at a time sung over PIECE_FACTOR times faster or slower than the song's own speed. On
# eeron-omat-taskit#344's cuts Eero listened to, the right ones had 0-2% of such pieces too fast and
# 0-6% too slow (single pauses); the cuts with a problem had 10-34% too fast or 26-40% too slow
# (a missing repeat, a wrong --verses, an interlude, a badly lined-up start). A song sung faster
# in one section than printed goes over the limit too: Eero wants those asked as well. Eero chose separate
# limits for fast and slow; the values sit between the two groups.
PIECE_FACTOR = 1.5
FAST_SHARE, SLOW_SHARE = 0.06, 0.15
SQUEEZE_MIN = 1.0  # seconds: a shorter bar may well be sung through quickly
SHORT, LONG = 0.25, 3.0  # of a bar's length at the song's own speed
MAX_FRAMES = 6000  # one DTW of more than this many frames a side is pooled down: its matrices
                   # grow with the square, and an 8-minute song needed about 4 GB at full rate

# Pauses and interludes the score lacks (eeron-omat-taskit#357): a stop inside a line, a
# piano between the lines. Besides the steps at half to double speed the
# score may hold still while the recording goes on: at HOLD_COST per recording frame in singing,
# free in a pause. Moving the score on through a pause where it has notes costs ADV_PAUSE per frame,
# so the notes wait for the singing. A pause is a dip DIP_DB under the singing around it (+-6 s)
# or a run under QUIET_DB, each for DIP_MIN s. Tried on 21 of #344's cuts Eero had judged: these
# values kept the 12 right ones within the two-bar check and moved the bars at the four spots to
# where the singing resumes; dropping the pauses from the score instead broke one of them.
HOLD_COST, HOLD_PAUSE = 0.3, 0.0
ADV_PAUSE = 0.5
DIP_DB, DIP_MIN = 12, 0.8
# A soft dip's edges come from loudness smoothed over 0.3 s, so a beat this close before one is in it.
STOP_EARLY = 0.2
STOP_QUIET, STOP_SHARE, STOP_BACK = 0.3, 0.3, 0.2
# A soft dip may start on a softly held chord, long before the choir is silent: the stop starts at most
# STOP_DECAY s before the dip's first frame under QUIET_DB (and STOP_EARLY more, as for every soft dip).
# Without this, a bar that closes on
# such a chord had it counted as silence, and its notes were moved to the stop's end, seconds late
# (Eero's field test, eeron-omat-taskit#358).
STOP_DECAY = 0.4
# The score moves on through a pause of up to HELD_PAUSE s at no cost also where every note has been held
# for HELD_AFTER s: the choir may stop on a long note early. Paying ADV_PAUSE there put the rest of that
# chord after the pause, and the next bar came late too. In a longer pause or
# interlude the held chord waits as before.
HELD_AFTER, HELD_PAUSE = 0.4, 2.5
# A bar that starts this soon after a stop still waits through it: the bar before ends where the
# singing stops. A bar may start up to half a second after the sound has come back over
# QUIET_DB; its own start stays where the notes put it.
STOP_AFTER = 0.5
# Bars whose notes tell little about where they are sung (eeron-omat-taskit#358). When
# neighbouring bars share their chords, the line-up can put the one chord that differs a bar late:
# one bar then goes by in half its time and another takes double, though the choir held its tempo. A bar's clarity is,
# over its sung frames, how much better the score matches where the line-up put it (within a quarter
# bar) than anywhere half a bar to one and a half bars away. A run of bars under UNCLEAR is spread
# evenly, by score time, between the clear bars around it: the tempo around them holds (Eero chose
# this, 2026-12-07). Never a bar with a stop in it, nor a run at the cut's start or end. On 22
# cuts at -0.04 the two-bar check answered the same on all, the song this was made for went even,
# and the most any other cut's point moved was 0.98 s; at -0.03 more bars moved, and further,
# with nothing that needed it.
UNCLEAR = -0.04
# A change of tempo must pay for itself (Eero, 2026-12-09). The path's steps make any speed from half to
# double free, so the line-up followed every small gain: it could rush some beats of a bar and
# drag the rest, in a bar of the right length. A bar line is now a place where the tempo may change only when the music before and after
# it, sung at one tempo instead, would match worse by over TEMPO_GAIN (cosine distance times seconds
# of recording). On 286 published cuts, with it and without: the mean of each cut's median step of
# tempo from bar to bar went from 12.5% to 3.1%, the score notes that moved over 0.15 s landed
# nearer to where the recording's notes start (onset strength, which the line-up does not use) in 214
# of 265 cuts, and no cut's ASK lines changed. At 0.03 (with short pauses kept in both steps) more
# cuts improved (231 of 265), but the tempo changed half as much again (4.8%); at 0.5 the gain was gone.
TEMPO_GAIN = 0.1
# A choir may sink on the way: lined up in the one key that fits most of the song, a bar sung
# before it sank could go by in half its time (Eero's field test, eeron-omat-taskit#358). The key moves a half step where the match gets over
# KEY_GAIN better, in TEMPO_GAIN's units, and at most KEY_FAR half steps from the song's main key.
KEY_GAIN, KEY_FAR = 2.0, 2
# A wait the line-up paid HOLD_COST for, this long in seconds, keeps its bar as a stop does: through
# an interlude no tempo matches, so the rule above would see nothing to lose and run through it.
WAIT_MIN = 1.0
# A stop too short for stops() that the score lacks, mid-song, earns under 0.1 points (median 0.05), so
# the rule alone would even it out; Eero wants them kept (2026-12-09). See short_pauses(): dB under the
# singing around it, the least length in seconds, and how near the line-up's point must be. On the
# same 286 cuts (about 1,330 such stops of 0.25-0.8 s) the singing resumed over 0.15 s further from the
# score's note than without the rule at 67 stops, and at 14 with this; a limit of 0.4 s left 43.
SHORT_DIP, SHORT_PAUSE, SHORT_NEAR = 12, 0.25, 0.15


def smooth(chroma: np.ndarray, width: int = 9) -> np.ndarray:
    """A little smoothing over time, so the cosine cost is not jumpy."""
    out = np.apply_along_axis(lambda r: np.convolve(r, np.ones(width) / width, "same"), 1, chroma)
    return librosa.util.normalize(out, norm=2, axis=0)


def pool(chroma: np.ndarray, k: int) -> np.ndarray:
    """Every k frames averaged into one."""
    if k == 1:
        return chroma
    n = chroma.shape[1] // k * k
    return chroma[:, :n].reshape(chroma.shape[0], -1, k).mean(axis=2)


def quiet_runs(y: np.ndarray, ref_from: tuple[int, int] | None = None) -> tuple[np.ndarray, np.ndarray, float]:
    """Where the cut is quiet and where it is applause, in 0.1 s frames, and the frame length.

    Applause is noise: its spectrum is flat. Over a second, its flatness measured 0.075-0.13 on
    three concerts, where singing stayed under 0.04 nineteen times in twenty. Applause as loud as
    the singing otherwise passed for singing, and the score started with it (Eero, #344)."""
    step = SR // 10
    rms = librosa.feature.rms(y=y, frame_length=2 * step, hop_length=step)[0]
    flat = librosa.feature.spectral_flatness(y=y, n_fft=4096, hop_length=step)[0][:len(rms)]
    smooth_flat = np.convolve(flat, np.ones(10) / 10, "same")
    # The second's average spills half a second into the singing next to it (silence is flat too),
    # so a frame that is itself clearly tonal is never applause.
    applause = runs_of(smooth_flat > APPLAUSE_FLATNESS, APPLAUSE_MIN * 10) & (flat > APPLAUSE_FLATNESS / 2)
    # Measured against the loudest singing (in the frames ref_from, when given).
    lo, hi = ref_from or (0, len(rms))
    r, clap = rms[lo:hi], applause[lo:hi]
    ref = r[~clap].max() if (~clap).any() else (r.max() if len(r) else rms.max())
    db = 20 * np.log10(rms / (ref + 1e-12) + 1e-12)
    return db < QUIET_DB, applause, step / SR


def pauses_around(concert: str, start: float, end: float) -> tuple[float | None, float | None]:
    """The pause around the cut's start and around its end, in seconds: from the last singing
    before the cut's first singing to it, and from the cut's last singing to the next. None where no
    singing comes within LOOK seconds outside the cut. Singing is half a second of sound, measured
    against the cut's own loudest singing, so a cough or a much louder song next to it changes
    nothing."""
    s0 = max(0.0, start - LOOK)
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(s0), "-t", str(end + LOOK - s0), "-i", concert,
                          "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    dt = 0.1  # quiet_runs' frame
    a, b = int(round((start - s0) / dt)), int(round((end - s0) / dt))
    quiet, applause, dt = quiet_runs(np.frombuffer(raw, np.float32), ref_from=(a, b))
    sing = np.flatnonzero(runs_of(~(quiet | applause), 5))
    inside, before, after = sing[(sing >= a) & (sing < b)], sing[sing < a], sing[sing >= b]
    if not len(inside):
        return None, None
    return ((inside[0] - before[-1]) * dt if len(before) else None,
            (after[0] - inside[-1]) * dt if len(after) else None)


def runs_of(mask: np.ndarray, n: float) -> np.ndarray:
    """mask kept only where it holds for n frames or more in a row."""
    out, i = np.zeros_like(mask), 0
    while i < len(mask):
        j = i
        while j < len(mask) and mask[j] == mask[i]:
            j += 1
        if mask[i] and j - i >= n:
            out[i:j] = True
        i = j
    return out


def sung_span(quiet: np.ndarray, dt: float) -> tuple[float, float]:
    """The first and last moment of singing."""
    loud = np.flatnonzero(runs_of(~quiet, 5))  # half a second of sound, not one blip
    if len(loud) == 0:
        return 0.0, len(quiet) * dt
    return loud[0] * dt, (loud[-1] + 1) * dt


def verse_spans(quiet: np.ndarray, dt: float, start: float, end: float, verses: int, say=print) -> list[tuple[float, float]]:
    """Each verse's start and end: split at the quiet run nearest where each verse should end, if
    every one has one within a fifth of a verse; else one span for all of them."""
    if verses == 1:
        return [(start, end)]
    runs, i = [], 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]:
                j += 1
            if (j - i) * dt >= QUIET_MIN and i * dt > start and j * dt < end:
                runs.append((i * dt, j * dt))
            i = j
        else:
            i += 1
    length = (end - start) / verses
    cuts = []
    for k in range(1, verses):
        want = start + k * length
        near = [r for r in runs if abs((r[0] + r[1]) / 2 - want) < length / 5]
        if not near:
            say(f"no pause near verse {k + 1}'s start ({want:.1f} s): the verses are lined up together")
            return [(start, end)] * 1
        cuts.append(min(near, key=lambda r: abs((r[0] + r[1]) / 2 - want)))
    edges = [start] + [c for r in cuts for c in r] + [end]
    return [(edges[2 * k], edges[2 * k + 1]) for k in range(verses)]


def stretch(m: np.ndarray, n: int) -> np.ndarray:
    """m resampled to n frames along time."""
    src = np.linspace(0, m.shape[1] - 1, n)
    return np.stack([np.interp(src, np.arange(m.shape[1]), row) for row in m])


def with_silence(chroma: np.ndarray, silent: np.ndarray) -> np.ndarray:
    """The chroma with a 13th row for silence: where the whole choir rests in the score, the
    recording must be quiet too. In a song sung almost as speech the chroma alone drifted
    far off, and much less with the rests (eeron-omat-taskit#344)."""
    n = min(chroma.shape[1], len(silent))
    c = librosa.util.normalize(chroma[:, :n] + 1e-6, norm=2, axis=0)
    return np.vstack([c * (1 - silent[:n]), SILENCE_WEIGHT * silent[:n]])


def score_chroma(midi: str, dur: float) -> tuple[np.ndarray, np.ndarray]:
    """The score's chroma with the silence row, dur seconds long, and where the whole choir rests."""
    pm = pretty_midi.PrettyMIDI(midi)
    frames = int(round(dur * FPS))
    M1 = pm.get_chroma(fs=FPS)[:, :frames]
    M1 = np.pad(M1, ((0, 0), (0, max(0, frames - M1.shape[1]))))
    roll = pm.get_piano_roll(fs=FPS)[:, :frames]
    rests = np.pad((roll.sum(axis=0) == 0).astype(float), (0, max(0, frames - roll.shape[1])), constant_values=1)
    return with_silence(M1, rests), rests


def free_to_pass(midi: str, rests: np.ndarray) -> np.ndarray:
    """1 where the score has nothing new to sing: the choir rests, or every note has been held for
    over HELD_AFTER s since the last one started."""
    starts = np.unique([n.start for i in pretty_midi.PrettyMIDI(midi).instruments for n in i.notes])
    if not len(starts):
        return rests
    # The frame main() reads for a beat at that moment; a MIDI tick can put the note up to 2.5 ms after its beat.
    starts = np.unique((np.maximum(0, starts - 0.003) * FPS).astype(int))
    t = np.arange(len(rests))
    last = np.searchsorted(starts, t, side="right") - 1
    return np.maximum(rests, (last >= 0) & (t - starts[np.maximum(last, 0)] > HELD_AFTER * FPS))


def play_bars(points: list) -> list[int]:
    """Each timing point's bar in play order (0, 1, …), counted the way the player counts its
    practice-loop steps (src/client/player/timing.ts passesOf): a new bar when the bar number
    changes or its beat goes back, and of two starts at the same moment (an empty bar) the later."""
    out: list[int] = []
    starts: list[float] = []
    for i, (s, m, b) in enumerate(points):
        if i == 0 or points[i - 1][1] != m or b < points[i - 1][2]:
            if starts and starts[-1] >= s:
                starts.pop()
            starts.append(s)
        out.append(len(starts) - 1)
    return out


def in_form(form: str, timing: dict, M1: np.ndarray, rests: np.ndarray, error) -> tuple[dict, np.ndarray, np.ndarray]:
    """The score in the order form gives ("1-24,9-24"): its timing points, chroma and rests laid
    end to end, each bar keeping its own number; rests may have more rows than one. Bars count as the site numbers them. On a score
    with its own repeats (song-app writes them out in play order, so a bar number names two
    places) they count in play order instead, as the practice loop steps: where bars 1-2 are printed
    once and played twice before bars 3-4, "1-6,3-6" sings played bars 3-6 once more
    (eeron-omat-taskit#358)."""
    pts = timing["points"]
    bars = [m for s, m, b in pts if b == 0.0]
    if len(set(bars)) < len(bars):
        key = play_bars(pts)
    else:
        key = [m for s, m, b in pts]
    starts: dict[int, float] = {}
    for (s, m, b), q in zip(pts, key):
        if b == 0.0 or len(set(bars)) < len(bars):
            starts.setdefault(q, s)
    points, cols, off = [], [], 0.0
    for part in form.split(","):
        try:
            lo, hi = (int(x) - 1 for x in part.split("-"))
        except ValueError:
            error(f"--form: {part!r} is not <first bar>-<last bar>")
        if not (lo in starts and hi in starts and lo <= hi):
            error(f"--form: {part!r} must run forward inside bars 1-{len(starts)}")
        s0 = starts[lo]
        # up to the next bar there is: the print may skip a number
        s1 = min((s for (s, m, b), q in zip(pts, key) if q > hi), default=timing["duration"])
        points += [[off + s - s0, m, b] for (s, m, b), q in zip(pts, key) if lo <= q <= hi]
        cols.append(np.arange(int(round(s0 * FPS)), int(round(s1 * FPS))))
        off += s1 - s0
    idx = np.minimum(np.concatenate(cols), M1.shape[1] - 1)
    return dict(timing, points=points, duration=off), M1[:, idx], rests[..., idx]


def odd_bars(lengths: list[float], score_lengths: list[float], per_pass: int = 0) -> tuple[list[int], list[int]]:
    """The bars (counted from 0) lined up to under SHORT or over LONG times their length at the
    song's own speed (the median): the score there met nothing that fits it, as an intro the
    score lacks (eeron-omat-taskit#344), a wrong --verses or a wrong cut.
    A verse's last bar (every per_pass bars, and the song's last) is left out: the cut's end clips
    its held note, or it holds the pause before the next verse."""
    sung, printed = np.array(lengths), np.array(score_lengths)
    inside = [i for i in range(len(sung) - 1) if not per_pass or (i + 1) % per_pass]
    ref = [i for i in inside if printed[i] > 0]  # verse ends' pauses would pull the median up
    if not ref:
        return [], []
    speed = np.median(sung[ref] / printed[ref])
    want = printed * speed
    short = [i for i in inside if want[i] >= SQUEEZE_MIN and sung[i] < SHORT * want[i]]
    long = [i for i in inside if sung[i] > LONG * max(want[i], SQUEEZE_MIN)]
    return short, long


def off_pieces(lengths: list[float], score_lengths: list[float], per_pass: int = 0) -> tuple[list[tuple[int, float]], list[tuple[int, float]], int]:
    """Every two bars in a row (the first counted from 0) sung over PIECE_FACTOR times faster or
    slower than the song's own speed (the median), with that factor: the too fast ones, the too slow
    ones, and how many pieces there were. Two bars together, as one held note or breath in a bar
    is not a wrong line-up. A verse's last bar is left out, as in odd_bars."""
    sung, printed = np.array(lengths, dtype=float), np.array(score_lengths, dtype=float)
    inside = np.zeros(len(sung), dtype=bool)
    inside[:-1] = True
    if per_pass:
        inside[per_pass - 1::per_pass] = False
    ok = inside & (printed > 0)
    if not ok.any():
        return [], [], 0
    speed = np.median(sung[ok] / printed[ok])
    pieces = {i: (sung[i] + sung[i + 1]) / ((printed[i] + printed[i + 1]) * speed)
              for i in range(len(sung) - 1) if inside[i] and inside[i + 1] and printed[i] + printed[i + 1] > 0}
    fast = [(i, f) for i, f in pieces.items() if f < 1 / PIECE_FACTOR]
    slow = [(i, f) for i, f in pieces.items() if f > PIECE_FACTOR]
    return fast, slow, len(pieces)


def spans_of(pieces: list[tuple[int, float]]) -> list[tuple[int, int]]:
    """Pieces in a row joined: (first bar, last bar), counted from 0."""
    out: list[tuple[int, int]] = []
    for i, _ in pieces:
        if out and i <= out[-1][1]:
            out[-1] = (out[-1][0], i + 1)
        else:
            out.append((i, i + 1))
    return out


STEADY_BARS = 4  # bars off in a row that read as a section sung at another speed, not one pause


def questions(fast: list[tuple[int, float]], slow: list[tuple[int, float]], lengths: list[float],
              score_lengths: list[float], bar, song: str) -> list[str]:
    """One question for Eero per off span, worded by its shape (Eero, #344): a long steady span
    asks whether that section is sung slower or faster, a short slow one whether a bar has a pause
    the score lacks (the bar that took longest), a short fast one whether the line-up slips."""
    out = []
    for off, how in ((slow, "slower"), (fast, "faster")):
        for x, y in spans_of(off):
            if y - x + 1 >= STEADY_BARS:
                out.append(f"Is {song} sung {how} from {bar(x)} to {bar(y)}? If not, the score there sits on "
                           "the wrong music.")
            elif how == "slower":
                worst = max(range(x, y + 1), key=lambda i: lengths[i] / score_lengths[i] if score_lengths[i] else 0)
                out.append(f"Is there a pause the score lacks in {bar(worst)}? If not, the line-up slips there.")
            else:
                out.append(f"Does the line-up slip at {bar(x)} to {bar(y)}? They went by faster than the song's "
                           "own speed.")
    return out


def speed_lines(fast: list[tuple[int, float]], slow: list[tuple[int, float]], pieces: int, lengths: list[float],
                score_lengths: list[float], bar, song: str) -> list[str]:
    """What the two-bar check says: an ASK line when too fast or too slow pieces reach their own
    share, then one question per off span, as ASK lines then and listen lines otherwise."""
    over = [f"{len(off)} of {pieces} two-bar pieces ({len(off) / pieces:.0%}) ran over {PIECE_FACTOR}x {how} "
            f"than the song's own speed (asks at {limit:.0%})"
            for off, how, limit in ((fast, "faster", FAST_SHARE), (slow, "slower", SLOW_SHARE))
            if off and len(off) / pieces >= limit]
    # A bar in both a fast and a slow piece is one bad bar (review of #179).
    bad = len({i for off in (fast, slow) for x, y in spans_of(off) for i in range(x, y + 1)})
    out = []
    if over:
        out.append(f"ASK: {'; '.join(over)}, {bad} bars in all: the score may sit on the wrong music (a missing "
                   "repeat, an interlude, a wrong --verses, a start lined up badly), or a section is sung at "
                   "another speed. Ask Eero these before publishing:")
    return out + [("ASK: " if over else "listen: ") + q for q in questions(fast, slow, lengths, score_lengths, bar, song)]


@numba.njit(cache=True)
def _dtw(C, hold, adv, sung, D, S):
    """Dynamic time warping over the cost matrix C (score frames x recording frames) with the steps
    (1,1), (1,2), (2,1) and a hold (0,1): the recording goes on while the score stands, at hold[j].
    Every cell also pays its own cost: making a held frame free in a silent pause let the score
    hold anywhere, and moved a bar back before its pause (#181's helper checks).
    A step that moves the score on costs adv[j] * sung[i] more, summed over the rows of adv and sung
    (newly sung notes, held ones). Returns the cost and the path.
    D (float64) and S (int8), C's shape, are work space the caller reuses from key to key: a new
    pair per key was most of a run's system time (eeron-omat-taskit#409)."""
    n, m = C.shape
    D[:] = np.inf
    S[:] = 0
    D[0, 0] = C[0, 0]
    for i in range(n):
        for j in range(m):
            if i == 0 and j == 0:
                continue
            best, how = np.inf, -1
            on = adv[0, j] * sung[0, i] + adv[1, j] * sung[1, i]
            if i >= 1 and j >= 1 and D[i - 1, j - 1] + on < best:
                best, how = D[i - 1, j - 1] + on, 0
            if i >= 1 and j >= 2 and D[i - 1, j - 2] + on < best:
                best, how = D[i - 1, j - 2] + on, 1
            if i >= 2 and j >= 1 and D[i - 2, j - 1] + on < best:
                best, how = D[i - 2, j - 1] + on, 2
            if j >= 1 and D[i, j - 1] + hold[j] < best:
                best, how = D[i, j - 1] + hold[j], 3
            D[i, j] = best + C[i, j]
            S[i, j] = how
    path = []
    i, j = n - 1, m - 1
    path.append((i, j))
    while i > 0 or j > 0:
        h = S[i, j]
        if h == 0:
            i, j = i - 1, j - 1
        elif h == 1:
            i, j = i - 1, j - 2
        elif h == 2:
            i, j = i - 2, j - 1
        else:
            j = j - 1
        path.append((i, j))
    return D[n - 1, m - 1], path


def pause_frames(db: np.ndarray, applause: np.ndarray) -> np.ndarray:
    """1 where the recording dips DIP_DB under the singing around it (+-6 s) for DIP_MIN s: a pause,
    or a soft interlude. Applause is left out of what is around: loud clapping before quiet singing
    made all of the singing look like a pause."""
    w = max(1, int(0.3 * FPS))
    d = np.convolve(db, np.ones(w) / w, "same")
    around = np.where(applause, np.nan, d)
    half = int(6 * FPS)
    ref = []
    for i in range(0, len(d), 10):
        near = around[max(0, i - half):i + half + 1]
        ref.append(np.nanpercentile(near, 90) if np.isfinite(near).any() else np.inf)
    ref = np.repeat(np.array(ref), 10)[:len(d)]
    return runs_of(d < ref - DIP_DB, DIP_MIN * FPS).astype(float)


def out_of_pauses(times: list[float], sings: list[bool], pauses: list[tuple[float, ...]],
                  closes: list[bool] | None = None, score: list[float] | None = None) -> list[float]:
    """Points' recording times with a sung one that falls inside a silent pause moved to the pause's
    end, where the singing resumes, and every point kept in time order: a resting point after it in
    the same pause would otherwise come before it (#181's review), and the player looks the points
    up in order. A pause is (from, end) or (from, end, where the singing stops). A point that closes
    a bar (closes[i]: the next point is the next bar's start, at the same score time) goes to where
    the singing stops when that start moves: the bar ends there and the player waits through the
    stop, instead of creeping through it (Eero 2026-12-07);
    so does a resting one, whose rest is in the stop. A next start up to STOP_AFTER after the stop's
    end counts as in it, but stays where it is.
    With the points' score times (score), the points after a moved one up to its bar's end come no
    sooner than spread evenly by score time from where the singing resumes: after a long stop the
    line-up rushed the first beats of a bar of repeated notes, half a bar too fast (Eero
    2026-12-07). A point it put later stays: there the notes told it where."""
    def stop_of(t: float, at_end: bool = False) -> tuple[float, float] | None:
        # a stop that holds t, else (at_end) the latest one that ended at most STOP_AFTER before it
        p = next((p for p in pauses if p[0] <= t < p[1]), None) or \
            next((p for p in reversed(pauses) if at_end and p[1] <= t <= p[1] + STOP_AFTER), None)
        return (p[1], p[2] if len(p) > 2 else p[0]) if p else None

    moved = [stop_of(t) if sung else None for t, sung in zip(times, sings)]
    out: list[float] = []
    for i, t in enumerate(times):
        # the next bar's start in the stop, or at most STOP_AFTER after its end
        nxt = stop_of(times[i + 1], True) if closes and closes[i] and sings[i + 1] else None
        if nxt:
            t = min(t, nxt[1])
        elif moved[i]:
            t = moved[i][0]
        out.append(max(t, out[-1]) if out else t)
    if closes and score and len(out) > 1:
        for i, m in enumerate(moved):
            # the bar's end; the cut's last bar ends at its last point
            k = next((j for j in range(i + 1, len(out)) if closes[j]), len(out) - 1)
            if m is None or out[i] != m[0] or score[k] <= score[i]:
                continue
            for j in range(i + 1, k):
                out[j] = max(out[j], out[i] + (score[j] - score[i]) / (score[k] - score[i]) * (out[k] - out[i]))
    return out


def clarity(times: list[float], score: list[float], starts: list[int], A: np.ndarray, M: np.ndarray,
            quiet: np.ndarray, dur: float) -> np.ndarray:
    """Each bar's clarity (UNCLEAR): A is the cut's chroma, M one pass of the score's in the key sung,
    both smoothed, at FPS; times are the points' recording seconds and score their score seconds
    through every pass; starts the bar starts' indices. A frame at least half quiet tells nothing
    and is left out; a bar with no sung frame counts as clear. One recording frame at a time, so a
    long song needs no matrix of all frames against all."""
    n = M.shape[1]
    Mn = M / (np.linalg.norm(M, axis=0, keepdims=True) + 1e-12)
    An = A / (np.linalg.norm(A, axis=0, keepdims=True) + 1e-12)
    total = score[-1] if score else 0.0
    out = []
    for k, i0 in enumerate(starts):
        last = k + 1 == len(starts)
        end_t = times[-1] if last else times[starts[k + 1]]
        bar = (total if last else score[starts[k + 1]]) - score[i0]
        w = max(4, int(bar * FPS))
        vals = []
        for j in range(int(times[i0] * FPS), max(int(times[i0] * FPS) + 1, int(end_t * FPS))):
            j = min(j, An.shape[1] - 1)
            if quiet[min(j, len(quiet) - 1)] >= 0.5:
                continue
            i = int((float(np.interp(j / FPS, times, score)) % dur) * FPS)
            col = 1.0 - Mn.T @ An[:, j]  # cosine distance of this recording frame to every score frame
            near = col[max(0, i - w // 4):min(n, i + w // 4 + 1)]
            far = np.concatenate([col[max(0, i - 3 * w // 2):max(0, i - w // 2)], col[min(n, i + w // 2):min(n, i + 3 * w // 2)]])
            if len(near) and len(far):
                vals.append(far.min() - near.min())
        out.append(float(np.mean(vals)) if vals else 1.0)
    return np.array(out)


def steady(times: list[float], score: list[float], starts: list[int], clear: np.ndarray,
           pauses: list[tuple[float, ...]]) -> tuple[list[float], list[tuple[int, int]]]:
    """The points' recording times with each run of unclear bars (clear[k] under UNCLEAR) spread
    evenly by score time between the start of its first bar and the next clear bar's start, and the
    runs moved (first and last bar, counted from 0). A bar with a stop in it stays: the stop
    already tells where it is. A run at the cut's start or end has no clear bar on one side and
    stays."""
    ends = [times[s] for s in starts[1:]] + [times[-1]]
    unclear = [c < UNCLEAR and not any(p[0] < ends[k] and p[1] > times[starts[k]] for p in pauses)
               for k, c in enumerate(clear)]
    out, runs, k, nb = list(times), [], 0, len(starts)
    while k < nb:
        if not unclear[k]:
            k += 1
            continue
        j = k
        while j + 1 < nb and unclear[j + 1]:
            j += 1
        if k > 0 and j + 1 < nb:
            a, b = starts[k], starts[j + 1]
            if score[b] > score[a]:
                for p in range(a, b):
                    out[p] = times[a] + (score[p] - score[a]) / (score[b] - score[a]) * (times[b] - times[a])
                runs.append((k, j))
        k = j + 1
    return out, runs


def one_tempo(times: list[float], score: list[float], starts: list[int], pauses: list[tuple[float, ...]],
              A: np.ndarray, M: np.ndarray, dur: float) -> list[float]:
    """The points' recording times with the tempo changing only where that pays (TEMPO_GAIN): the bar
    lines are dropped as places of change one by one, the cheapest first, and the points between two
    that stay go evenly by score time. A bar left on its own keeps its beats only when they pay too.
    A bar with a stop or a wait in it (pauses) stays as it is. times, score, starts, A, M and dur are as in clarity()."""
    An = A / (np.linalg.norm(A, axis=0, keepdims=True) + 1e-12)
    Mn = M / (np.linalg.norm(M, axis=0, keepdims=True) + 1e-12)
    t, s = np.array(times), np.array(score)
    # bar lines in score order; the cut's last point closes the last bar
    lines = [i for n, i in enumerate([*starts, len(t) - 1]) if n == 0 or s[i] > s[starts[n - 1]]]

    def misfit(a: int, b: int, own: bool = False) -> float:
        """How badly the recording from point a to point b matches the score there, at one tempo or
        (own) at the points' own times."""
        j = np.arange(int(t[a] * FPS), int(t[b] * FPS))  # none twice, so spans add up
        at = np.interp(j / FPS, t[a:b + 1], s[a:b + 1]) if own else np.interp(j / FPS, [t[a], t[b]], [s[a], s[b]])
        i = np.minimum((at % dur * FPS).astype(int), Mn.shape[1] - 1)
        return float((1 - (An[:, np.minimum(j, An.shape[1] - 1)] * Mn[:, i]).sum(axis=0)).sum() / FPS)

    stopped = {(a, b) for a, b in zip(lines, lines[1:]) if any(p[0] < t[b] and p[1] > t[a] for p in pauses)}
    fixed = {lines[0], lines[-1]} | {i for bar in stopped for i in bar}
    bars = set(zip(lines, lines[1:]))
    fit = functools.lru_cache(maxsize=None)(misfit)
    keep = list(lines)
    while True:
        gains = [(fit(a, b) - fit(a, i) - fit(i, b), i) for a, i, b in zip(keep, keep[1:], keep[2:]) if i not in fixed]
        if not gains or min(gains)[0] > TEMPO_GAIN:
            break
        keep.remove(min(gains)[1])
    out = t.copy()
    for a, b in zip(keep, keep[1:]):
        if (a, b) in stopped or ((a, b) in bars and fit(a, b) - misfit(a, b, own=True) > TEMPO_GAIN):
            continue
        out[a:b] = np.interp(s[a:b], [s[a], s[b]], [t[a], t[b]])
    return [float(x) for x in out]


def stops(db: np.ndarray, P: np.ndarray, H: np.ndarray) -> list[tuple[float, float, float]]:
    """The pauses where the choir stops, in seconds (from, end, where the singing stops): the silent runs, and the soft dips that are
    under QUIET_DB for STOP_QUIET s and STOP_SHARE of their length. A choir may stop for about a
    second between bars (Eero 2026-12-07): too short to stay under QUIET_DB for DIP_MIN, so the next
    bar started in the stop; the stops measured were under it for over a third of their length.
    A soft sung passage dips under it only briefly, a fifth of its length at most in the cuts Eero
    had judged right (eeron-omat-taskit#357).
    The stop ends where the sound first comes back over QUIET_DB for STOP_BACK s: a soft dip's own
    end can come well after the singing has resumed (eeron-omat-taskit#357), and a dip may hold
    singing between two quiet runs (#182's helper checks); a silent run after that comeback is its
    own stop (#182's review). A soft dip's edges come from loudness
    smoothed over 0.3 s, so a span that starts with one starts STOP_EARLY sooner; a silent run's
    edges are not smoothed."""
    out = []
    back = max(1, int(STOP_BACK * FPS))
    spans = spans_of([(i, 0) for i in np.flatnonzero((P > 0) | (H > 0))])
    while spans:
        x, y = spans.pop(0)
        q = db[x:y] < QUIET_DB
        quiet = np.flatnonzero(q)
        silent = bool(H[x:y].any())
        if not silent and (len(quiet) < STOP_QUIET * FPS or len(quiet) < STOP_SHARE * (y - x)):
            continue
        q_on = np.concatenate([q, db[y:y + back] < QUIET_DB])
        end = next((i + 1 for i in quiet if not q_on[i + 1:i + 1 + back].any()), quiet[-1] + 1)
        since = max(x, x + int(quiet[0]) - int(STOP_DECAY * FPS))  # what comes before is held softly
        out.append((since / FPS - (0.0 if H[x] else STOP_EARLY), (x + end) / FPS, since / FPS))
        # a later silent run in the same dip, after the singing came back, is a stop of its own
        later = np.flatnonzero(H[x + end:y])
        if len(later):
            spans.insert(0, (x + end + int(later[0]), y))
    return out


def short_pauses(db: np.ndarray, times: list[float], score: list[float], rests: np.ndarray,
                 dur: float) -> list[tuple[float, float]]:
    """The pauses too short for stops() that the score lacks, in seconds (from, end): a dip SHORT_DIP
    dB under the singing just around it for SHORT_PAUSE s, where the score sings on, and after which
    the line-up has a point where the singing resumes. The tempo steps keep their bars as they are."""
    d = np.convolve(db, np.ones(3) / 3, "same")
    near, half = int(1.5 * FPS), int(0.6 * FPS)
    t, s = np.array(times), np.array(score)
    out, i = [], int(t[0] * FPS) + 1
    last = min(len(d), int(t[-1] * FPS))
    while i < last:
        loud = np.percentile(d[max(0, i - near):i + near], 80)
        if d[i] >= loud - SHORT_DIP:
            i += 1
            continue
        j = i
        while j < last and d[j] < loud - SHORT_DIP + 2:
            j += 1
        at = int(float(np.interp((i + j) / 2 / FPS, t, s)) % dur * FPS)
        if (j - i >= SHORT_PAUSE * FPS and np.abs(t - j / FPS).min() <= SHORT_NEAR
                and rests[max(0, at - half):at + half].mean() < 0.1):
            out.append((i / FPS, j / FPS))
        i = j + 1
    return out


def line_up(A: np.ndarray, M: np.ndarray, shift: int | None, hold: np.ndarray, adv: np.ndarray,
            sings: np.ndarray, keys: set[int] | None = None):
    """The cheapest path between the score's chroma M and the recording's A, as a map from score
    frames to recording frames; with shift None every transposition is tried, or only those in keys
    (shifts 0-11, in the same order, so the first lowest cost still wins). The score may also
    hold still while the recording goes on, at hold[j] per recording frame, and moving it on costs
    adv[j] more where the score sings (sings[i] 1). adv and sings may have two rows, for newly sung
    notes and for held ones (span_inputs())."""
    best = None
    # One set of tables for every key, filled again in place: the same numbers in the same order.
    X = M.copy()
    At = A.T
    C = np.empty((M.shape[1], A.shape[1]))
    D, S = np.empty_like(C), np.empty(C.shape, np.int8)
    hold = np.ascontiguousarray(hold, dtype=np.float64)
    adv, sings = (np.ascontiguousarray(v if np.ndim(v) == 2 else [v, np.zeros(len(v))], dtype=np.float64) for v in (adv, sings))
    for sh in range(12) if shift is None else [shift]:
        if shift is None and keys is not None and sh not in keys:
            continue
        X[:12] = np.roll(M[:12], sh, axis=0)  # the pitch classes only, not the silence row
        cdist(X.T, At, metric="cosine", out=C)
        np.nan_to_num(C, copy=False, nan=1.0)
        cost, path = _dtw(C, hold, adv, sings, D, S)
        if best is None or cost < best[0]:
            best = (cost, sh, np.array(path[::-1]))
    return best


def sung_keys(A: np.ndarray, M: np.ndarray, shift: int, hold: np.ndarray, adv: np.ndarray, sings: np.ndarray,
              fps: float) -> np.ndarray:
    """How many half steps over the song's main key (shift) the choir sings, per recording frame of A.
    Each key near it is lined up on its own; the key then moves from one to the next only where the
    match gets over KEY_GAIN better. A key two steps off is tried only when the one between was sung.
    --keys does not limit these: a choir that starts at its lowest key may still sink under it."""
    cost: dict[int, np.ndarray] = {}

    def unit(X: np.ndarray) -> np.ndarray:
        return X / (np.linalg.norm(X, axis=0, keepdims=True) + 1e-12)

    def own(d: int) -> np.ndarray:
        """What each recording frame costs when all of it is lined up d half steps from the main key."""
        path = line_up(A, M, (shift + d) % 12, hold, adv, sings)[2]
        i, j = path[:, 0], path[:, 1]
        X = M.copy()
        X[:12] = np.roll(M[:12], shift + d, axis=0)
        c = 1 - (unit(X)[:, i] * unit(A)[:, j]).sum(axis=0)
        # Standing still and moving on through a pause cost what they cost in line_up: a key that fits
        # only by stretching the score must not look cheap.
        price, sung = (np.atleast_2d(v) for v in (adv, sings))
        c[1:] += np.where(np.diff(i) == 0, hold[j[1:]], (price[:, j[1:]] * sung[:, i[1:]]).sum(axis=0))
        at, n = np.unique(j, return_counts=True)
        # a frame the path stepped over costs what the ones around it do, not nothing
        return np.interp(np.arange(A.shape[1]), at, np.bincount(j, c, A.shape[1])[at] / n)

    for far in range(1, KEY_FAR + 1):
        for d in range(-far, far + 1):
            if d not in cost:
                cost[d] = own(d)
        tried = np.array(sorted(cost))
        C = np.array([cost[d] for d in tried])
        move = KEY_GAIN * fps * np.abs(tried[:, None] - tried[None, :])
        total, back = C[:, 0], np.zeros(C.shape, int)
        for j in range(1, C.shape[1]):
            via = total[None, :] + move
            back[:, j] = via.argmin(axis=1)
            total = via.min(axis=1) + C[:, j]
        at = np.empty(C.shape[1], int)
        at[-1] = total.argmin()
        for j in range(C.shape[1] - 1, 0, -1):
            at[j - 1] = back[at[j], j]
        keys = tried[at]
        if np.abs(keys).max() < far:
            break
    return keys


def in_one_key(A_all: np.ndarray, lo: int, hi: int, keys: np.ndarray, k: int) -> np.ndarray:
    """A_all with frames lo to hi moved back by the half steps in keys (one per k frames), so that
    the whole song is in one key; the silence row stays."""
    out = A_all.copy()
    at = np.arange(lo, min(hi, A_all.shape[1]))
    moved = keys[np.minimum((at - lo) // k, len(keys) - 1)]
    for d in np.unique(moved[moved != 0]):
        out[:12, at[moved == d]] = np.roll(A_all[:12, at[moved == d]], -d, axis=0)
    return out


def write_cut(concert: str, start: float, length: float, mp3: str, *filters: str) -> None:
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", str(start), "-t", str(length), "-i", concert,
                    "-ac", "2", *filters, "-b:a", "160k", mp3], check=True)


def even_loudness(concert: str, start: float, length: float, mp3: str) -> None:
    """Write mp3 again at LOUDNESS, as every recording on the site (Eero, eeron-omat-taskit#358): one gain for the
    whole cut, so quiet singing stays quiet, and a limiter only when the peaks would pass PEAK. The line-up is
    done on the cut as it was: its limits and the costs kept from earlier runs hold."""
    said = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", mp3, "-af", "ebur128=peak=true", "-f", "null", "-"],
                          capture_output=True, text=True, check=True).stderr.rpartition("Summary:")[2]
    loud, peak = (re.search(what, said) for what in (r"I:\s+(-?[\d.]+) LUFS", r"Peak:\s+(-?[\d.]+) dBFS"))
    if not loud or not peak or float(loud[1]) <= -70:  # a silent cut: ebur128's lowest
        return
    gain = LOUDNESS - float(loud[1])
    limit = f",alimiter=limit={10 ** ((PEAK - 1) / 20):.3f}:attack=5:release=80:level=false:latency=true"
    write_cut(concert, start, length, mp3, "-af", f"volume={gain:.2f}dB" + (limit if float(peak[1]) + gain > PEAK else ""))


def read_cut(concert: str, start: float, length: float, mp3: str) -> np.ndarray:
    """The cut as mono samples at SR, read back from the 160 kbit/s MP3 written to mp3: a straight
    decode of the concert gives other samples, so another line-up (eeron-omat-taskit#409)."""
    write_cut(concert, start, length, mp3)
    return librosa.load(mp3, sr=SR)[0]


def cut_features(y: np.ndarray) -> dict:
    """What the line-up needs from the cut, before the score comes in: its quiet and applause
    runs (dt s each), where the singing is, its loudness and chroma, and its pauses."""
    quiet, applause, dt = quiet_runs(y)
    # + 1e-6 (in with_silence): a silent frame would otherwise give a NaN cost and hide the best key
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
    # Measured against the loudest singing, as in quiet_runs: loud applause would make quiet singing look like a rest.
    clapping = applause[np.minimum((np.arange(len(rms)) * HOP / SR / dt).astype(int), len(applause) - 1)]
    ref = rms[~clapping].max() if (~clapping).any() else rms.max()
    db = 20 * np.log10(rms / (ref + 1e-12) + 1e-12)
    quiet_a = np.clip((-20 - db) / 15, 0, 1)  # 0 at -20 dB under the loudest moment, 1 at -35
    # The pauses (#357): soft dips under the singing around them, and silent runs. A soft held chord
    # dips too, so stops() keeps only the dips that go quiet enough to be the choir stopping.
    return {"quiet": quiet, "applause": applause, "dt": dt, "sung": sung_span(quiet | applause, dt),
            "db": db, "quiet_a": quiet_a,
            "A": with_silence(librosa.feature.chroma_cqt(y=y, sr=SR, hop_length=HOP), quiet_a),
            "P": pause_frames(db, clapping), "H": runs_of(db < QUIET_DB, DIP_MIN * FPS).astype(float)}


def score_edges(rests: np.ndarray) -> tuple[int, int]:
    """The score's own rest frames before its first and after its last note: the singing starts and
    ends on notes, so those rests are left out of the line-up and put before and after it."""
    sounding = np.flatnonzero(rests == 0)
    return (int(sounding[0]), len(rests) - 1 - int(sounding[-1])) if len(sounding) else (0, 0)


def span_inputs(A_all, P_all, H_all, s0: float, e0: float, M1: np.ndarray, rests: np.ndarray, per: int,
                head: int, tail: int, free: np.ndarray, max_frames: int | None = None):
    """One verse span's line_up inputs: (A, M, hold, adv, score_sings, k, f, lead, end, paused), with
    A and M pooled by k when the span has over max_frames (MAX_FRAMES) frames. free is free_to_pass()."""
    A = A_all[:, int(s0 * FPS):int(e0 * FPS)]
    P = P_all[int(s0 * FPS):int(e0 * FPS)][:A.shape[1]]
    H = H_all[int(s0 * FPS):int(e0 * FPS)][:A.shape[1]]
    # Every span starts and ends on sung notes, so each leaves out the score's rests at its ends.
    lead, end = head, per * M1.shape[1] - tail
    M = np.tile(M1, per)[:, lead:end]
    R = np.tile(rests, per)[lead:end]
    # The score stretched to the sung length first: the path's steps allow only half or double
    # speed around that, and a choir may sing a song much slower or faster than its marking
    # (over twice the score's time, Eero 2026-12-06). The pauses the score
    # lacks are left out of that length: the score holds through them instead (#357).
    # The score's own rests are heard as quiet too: only the quiet past them is pause it lacks.
    paused = (P > 0) | (H > 0)
    rest_frames = R.sum() * A.shape[1] / max(1, len(R))
    sung_frames = max(A.shape[1] // 2, A.shape[1] - int(max(0.0, paused.sum() - rest_frames)))
    f = sung_frames / M.shape[1]
    M = stretch(M, sung_frames)
    k = max(1, -(-A.shape[1] // (max_frames or MAX_FRAMES)))
    A, M = smooth(pool(A, k), max(3, 9 // k)), smooth(pool(M, k), max(3, 9 // k))
    in_pause = (pool(P[None, :], k)[0][:A.shape[1]] > 0.5) | (pool(H[None, :], k)[0][:A.shape[1]] > 0.5)
    hold = np.where(in_pause, HOLD_PAUSE, HOLD_COST)
    long_pause = np.zeros(len(in_pause), bool)
    for x, y in spans_of([(i, 0) for i in np.flatnonzero(in_pause)]):
        long_pause[x:y] = (y - x) * k > HELD_PAUSE * FPS
    adv = np.where([in_pause, long_pause], ADV_PAUSE, 0.0)
    sung, new = (1.0 - pool(stretch(np.tile(x, per)[None, lead:end], sung_frames), k)[0][:M.shape[1]] for x in (rests, free))
    score_sings = np.stack([new, sung - new])
    return A, M, hold, adv, score_sings, k, f, lead, end, paused


def keys_of(text: str) -> set[int]:
    """--keys: signed semitones (-11..11) to line_up's shifts 0-11; -6 and +6 are the same shift."""
    try:
        ks = [int(k) for k in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a comma list of whole semitones: {text}")
    if not ks or any(abs(k) > 11 for k in ks):
        raise argparse.ArgumentTypeError(f"keys are -11 to 11 semitones: {text}")
    return {k % 12 for k in ks}


class Unfit(ValueError):
    """The given bar times (--bars) are not for this run, or make no playable timing."""


def given_bars(path: str, form: str | None, verses: int, ids: list[int], start: float,
               duration: float) -> tuple[list[float | None], list[list[list[float]]], float]:
    """--bars' file as seconds into the cut: each bar line (None: keep the line-up's), each bar's inner times
    as [share of the bar's score time, second], and the end. Unfit unless it is for this sung order, bar by
    bar, with times that rise and at least one bar line inside the cut. A bar line outside the cut counts as not given,
    with its inner times: --start and --end may be moved. The end stops at the cut's, and inner times past it are dropped."""
    with open(path) as f:
        g = json.load(f)
    if (g["form"], g["verses"]) != (form, verses) or [b[0] for b in g["bars"]] != ids:
        raise Unfit(f"they are for bars {g['form']}, {g['verses']} times, {len(g['bars'])} bars, "
                    f"and the cut has {form}, {verses} times, {len(ids)} bars")
    lines, inner = [], []
    last = None
    for m, t, *more in g["bars"]:
        if t is not None and not 0 <= t - start < duration:
            t = None
        lines.append(None if t is None else t - start)
        inner.append([[x, s - start] for x, s in more[0] if s - start < duration] if more and t is not None else [])
        if t is None:
            continue
        for x, s in [[0.0, lines[-1]], *inner[-1]]:
            if last is not None and s <= last:
                raise Unfit(f"bar {m + 1} ({s:.1f} s) does not come after the one before it")
            last = s
        shares = [0.0, *(x for x, _ in inner[-1]), 1.0]
        if any(y <= x for x, y in zip(shares, shares[1:])):
            raise Unfit(f"bar {m + 1}: its inner times are not in the order of the score")
    end = min(g["end"] - start, duration)
    if last is None:
        raise Unfit("no bar line of theirs is inside the cut")
    if end <= last:
        raise Unfit(f"the end ({end:.1f} s) does not come after the last given time ({last:.1f} s)")
    return lines, inner, end


def own_lines(own: list[float], score: list[float], lines: list[float | None], inner: list[list[list[float]]],
              end: float) -> list[float]:
    """Every bar line: the given ones, and the line-up's own for the rest. A run of own ones that does not fit between
    the given times round it is laid there by the score instead. score: the lines' score times and the song's end."""
    new, k = [*lines, end], 0
    while k < len(lines):
        if lines[k] is not None:
            k += 1
            continue
        z = next(i for i in range(k, len(new)) if new[i] is not None)
        share, low = ([0.0, new[k - 1]], *inner[k - 1])[-1] if k else (0.0, 0.0)
        at = score[k - 1] + share * (score[k] - score[k - 1]) if k else score[0]
        run = own[k:z]
        if any(y <= x for x, y in zip([low, *run] if k else run, [*run, new[z]] if k else [*run[1:], new[z]])):
            run = [float(np.interp(s, [at, score[z]], [low, new[z]])) for s in score[k:z]]
        new[k:z] = run
        k = z
    return new


def onto_bars(times: list[float], score: list[float], marks: list[tuple[int, float]], starts: list[int],
              lines: list[float | None], inner: list[list[list[float]]], end: float) -> list[tuple[float, int, float]]:
    """The points (second, bar, beat) with each bar line (starts: its point) on the given one (None: see own_lines),
    the inner times between, and the last bar ending at end. times, marks: the line-up's points. score: their
    score times, and the song's end. Unfit when a bar would end before it starts."""
    new = own_lines([times[i] for i in starts], [score[i] for i in (*starts, -1)], lines, inner, end)
    out = [(max(0.0, new[0] - (times[starts[0]] - t)), *mark)  # a pickup's beats before the first bar line
           for t, mark in zip(times[:starts[0]], marks)]
    for k, (i, j) in enumerate(zip(starts, [*starts[1:], len(times)])):
        bar, long = marks[i][0], score[j] - score[i]
        at = [[0.0, new[k]], *inner[k], [1.0, new[k + 1]]]
        bad = next((y for (_, x), (_, y) in zip(at, at[1:]) if y <= x), None)
        if bad is not None:
            raise Unfit(f"bar {bar + 1} ({new[k]:.1f} s) does not end after it starts ({bad:.1f} s)")
        if long <= 0:  # a bar without length in the score: nothing to lay out
            out += [(new[k], bar, marks[p][1]) for p in range(i, j)]
            continue
        shares, beats = [(s - score[i]) / long for s in score[i:j]], [marks[p][1] for p in range(i, j)]
        secs = np.interp(shares, *zip(*at))
        # Past the bar's last point its beats are not known: a score whose points are bar lines only gets no more.
        more = [(t, bar, round(float(np.interp(x, shares, beats)), 4)) for x, t in inner[k]
                if x < shares[-1] and min(abs(x - y) for y in shares) > 1e-3]
        out += sorted([(float(t), bar, b) for t, b in zip(secs, beats)] + more)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--concert", required=True, help="the whole concert's audio (any file ffmpeg reads)")
    ap.add_argument("--start", type=float, help="where the song starts, seconds into the concert")
    ap.add_argument("--end", type=float, help="where it ends")
    ap.add_argument("--published-cut", action="store_true",
                    help="--concert is a cut already on the site (its audio.mp3), lined up again as it is: no --start or "
                         "--end, no new cut, encode or loudness pass, and audio.mp3 is a byte copy of it, so the timing is "
                         "for the very file the site serves (#532)")
    ap.add_argument("--verses", type=int, default=1, help="how many times the printed music is sung")
    ap.add_argument("--song", required=True, help="folder with the live version's score.mid and timing.json")
    ap.add_argument("--song-prefix", required=True,
                    help="the R2 folder --song came from (songs/<choir>/<slug>/<version>/): publishing checks it is still live")
    ap.add_argument("--out", required=True)
    ap.add_argument("--lead", type=float, default=0.2,
                    help="seconds to move every bar earlier: the match lands a little after the sound "
                         "(the smoothing and the sung onsets), and the score came 0.2 s late (Eero, 2026-12-06)")
    ap.add_argument("--sung-from", type=float,
                    help="seconds into the cut where the singing starts, when something before it sounds "
                         "(an intro the score does not have, a speech): the score's opening rests go there")
    ap.add_argument("--sung-to", type=float,
                    help="seconds into the cut where the singing ends, when something after it sounds "
                         "(an outro the score does not have): the score's closing rests go there")
    ap.add_argument("--form", help="the bars in the order sung, as the site numbers them, when only part of "
                                   "the song is repeated: 1-24,9-24 (with --verses 1); on a score with its own repeats, "
                                   "bars count in play order")
    ap.add_argument("--bars", metavar="FILE",
                    help="set the bar lines to these times (fine.py's, as find.py writes them): {\"form\", \"verses\", "
                         "\"bars\": [[bar number, second of --concert or null, inner], ...], \"end\"}, every bar in the order sung; "
                         "inner (may be left out): [[share of the bar's score time, second], ...] where its chords and stops are. "
                         "The line-up runs as without it and gives the cost, the key and the ASK lines; null keeps its own bar line")
    ap.add_argument("--keys", type=keys_of, metavar="K,K,...",
                    help="only try these keys, in semitones from the printed one, as the check's transpose: "
                         "--keys=-3,-2,-1,0,1,2,3 (with =, since the list starts with a minus); default all 12. It limits "
                         "the song's main key only: a choir that drifts is still followed off the list")
    ap.add_argument("--no-audio", action="store_true",
                    help="write timing.json only: audio.mp3 goes to a temporary folder that is removed, and "
                         "check.wav is not made (a try whose cut nobody listens to)")
    a = ap.parse_args()
    said: list[str] = []

    def say(*words) -> None:
        """Print it, and keep it for the check record in timing.json."""
        print(*words)
        said.append(" ".join(map(str, words)))
    if a.published_cut:
        if a.start is not None or a.end is not None:
            ap.error("--published-cut is the whole file: no --start or --end")
    elif a.start is None or a.end is None:
        ap.error("--start and --end are needed, unless --published-cut")
    if a.verses < 1:
        ap.error("--verses must be 1 or more")
    if a.form is not None and a.verses != 1:
        ap.error("--form gives the whole order: use it with --verses 1")
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    import private
    # the choir's files never go in a copy of this public repository: the folder and each file, through links
    private.refuse_links_out(a.out)
    os.makedirs(a.out, exist_ok=True)
    # The input must not be one of the files cleared or written below (#532 review): --out the folder
    # of the cut being lined up would delete or overwrite it.
    if os.path.realpath(a.concert) in {os.path.realpath(os.path.join(a.out, name))
                                       for name in ("audio.mp3", "timing.json", "check.wav")}:
        ap.error("--concert is a file align.py writes in --out: give another --out")
    # An earlier run's timing.json goes first: a run that fails after the new audio.mp3 is written
    # must not leave the old timing (and its clean check) beside it for publishing (review of #179).
    # check.wav too, whose clicks are the old timing's. With --no-audio an earlier run's audio goes as well:
    # it would not be the cut this timing.json is for.
    for name in ["timing.json", "check.wav"] + (["audio.mp3"] if a.no_audio else []):
        try:
            os.remove(os.path.join(a.out, name))
        except FileNotFoundError:
            pass
    if a.published_cut:
        # The site's file decoded as it is, as read_cut reads back its own MP3: its seconds are the served file's.
        y = librosa.load(a.concert, sr=SR)[0]
        a.start, a.end = 0.0, len(y) / SR
        length = a.end
        if not a.no_audio:
            shutil.copyfile(a.concert, os.path.join(a.out, "audio.mp3"))
    else:
        length = a.end - a.start
        # The samples are read back from the MP3, also with --no-audio: a straight decode of the concert
        # gives other samples, so another line-up (eeron-omat-taskit#409).
        with tempfile.TemporaryDirectory(prefix="align-audio.") if a.no_audio else contextlib.nullcontext(a.out) as folder:
            y = read_cut(a.concert, a.start, length, os.path.join(folder, "audio.mp3"))
    duration = len(y) / SR

    cut = cut_features(y)
    quiet, applause, dt, db, quiet_a = cut["quiet"], cut["applause"], cut["dt"], cut["db"], cut["quiet_a"]
    A_all, P_all, H_all = cut["A"], cut["P"], cut["H"]
    sung_from, sung_to = cut["sung"]
    sung_to = min(sung_to, duration)    # a frame's end, which can lie past the cut (#540)
    if a.sung_from is not None:
        # Against the end the run will use: a given --sung-to may lie past a detected end that a loud
        # intro made too early; the end itself is checked against this start below.
        end = a.sung_to if a.sung_to is not None else sung_to
        if not 0 <= a.sung_from < end:
            ap.error(f"--sung-from must be at least 0 and before the singing ends ({end:.1f} s)")
        sung_from = a.sung_from
    # An outro the score lacks (eeron-omat-taskit#344) would stretch the last bars over it.
    if a.sung_to is not None:
        # The detected end is a frame's end (sung_span), and the frames are centred, so a line-up's
        # own record can lie one frame past its cut (151.6 s in a 151.5 s cut); given back
        # (reline.py, #540) it is the cut's end. The record keeps two decimals.
        if not (sung_from < a.sung_to and round(a.sung_to, 2) <= round(max(duration, len(quiet) * dt), 2)):
            ap.error(f"--sung-to must be after the singing starts ({sung_from:.1f} s) and inside the cut ({duration:.1f} s)")
        sung_to = min(a.sung_to, duration)
    spans = verse_spans(quiet, dt, sung_from, sung_to, a.verses, say)
    say(f"singing {sung_from:.1f}-{sung_to:.1f} s; " + ", ".join(f"{s:.1f}-{e:.1f}" for s, e in spans))
    # A cut that starts or ends while the choir sings has lost its first or last notes
    # (Eero #344): the quiet and applause around a song are left out anyway, so cut wider.
    # Any sound in its first or last 0.3 s counts, even a short pickup; a cut with no singing at all
    # says that instead.
    calm, edge = quiet | applause, int(round(0.3 / dt))
    if calm.all():
        say("ASK: no singing found in the cut: " + ("is it the right recording?" if a.published_cut
            else "check --start and --end.") + " Ask Eero before publishing.")
    else:
        if not calm[:edge].all():
            say("the cut starts while the choir sings: start it earlier, in the pause before the song")
        ends_calm = calm[-edge:].all()
        if not ends_calm:
            say("the cut ends while the choir sings: end it later, in the pause after the song")
        # Singing right outside a cut that starts and ends in a pause: the pause may be a breath
        # inside the song, with a verse or refrain more past it, and the score then goes wrong at
        # the end (Eero #344). Or the next song starts at once. Only a person who
        # knows the song can tell which.
        # A published cut has nothing outside it to listen to: its edges were asked about when it was cut.
        before, after = (None, None) if a.published_cut else pauses_around(a.concert, a.start, a.end)
        if calm[:edge].all() and before is not None and before < PAUSE_MIN:
            say(f"ASK: only a {before:.1f} s pause between singing before the cut and its first singing: the "
                  "song may start earlier, or the one before ends right there. Ask Eero before publishing.")
        if ends_calm and after is not None and after < PAUSE_MIN:
            say(f"ASK: only a {after:.1f} s pause between the cut's last singing and singing after the cut: the "
                  "song may go on (a verse or refrain more), or the next one starts at once. Ask Eero before publishing.")

    timing = json.load(open(os.path.join(a.song, "timing.json")))
    dur = timing["duration"]
    frames = int(round(dur * FPS))
    M1, rests = score_chroma(os.path.join(a.song, "score.mid"), dur)
    free = free_to_pass(os.path.join(a.song, "score.mid"), rests)
    if a.form is not None:
        # A repeat of part of the song (Eero #344): the score
        # is laid out in the sung order, and the rest runs as for one pass of it.
        timing, M1, (rests, free) = in_form(a.form, timing, M1, np.stack([rests, free]), lambda m: ap.error(m))
        dur, frames = timing["duration"], M1.shape[1]
    if a.bars:
        try:
            given = given_bars(a.bars, a.form, a.verses, [m for _, m, b in timing["points"] if b == 0.0] * a.verses, a.start, duration)
        except Unfit as e:
            sys.exit(f"--bars: {e}")
    # The score's own rests before its first and after its last note: the singing starts and ends
    # on notes, so those rests are left out of the line-up and put before and after it.
    head, tail = score_edges(rests)

    # Each span holds one verse, or all of them; the first span picks the key for the rest.
    per = a.verses // len(spans)
    maps, waits, shift, cost_sum, cost_frames = [], [], None, 0.0, 0
    for n, (s0, e0) in enumerate(spans):
        A, M, hold, adv, score_sings, k, f, lead, end, paused = span_inputs(
            A_all, P_all, H_all, s0, e0, M1, rests, per, head, tail, free)
        if paused.any():
            say(f"pauses in {s0:.1f}-{e0:.1f} s:", " ".join(
                f"{s0 + x / FPS:.1f}-{s0 + y / FPS:.1f}" for x, y in spans_of([(i, 0) for i in np.flatnonzero(paused)])))
        cost, shift, wp = line_up(A, M, shift, hold, adv, score_sings, a.keys)
        # The cost stays the one of a single key: the finder's and the publisher's limits were set on it.
        cost_sum, cost_frames = cost_sum + cost, cost_frames + M.shape[1]
        keys = sung_keys(A, M, shift, hold, adv, score_sings, FPS / k)
        if keys.any():
            runs = [0, *(np.flatnonzero(np.diff(keys)) + 1), len(keys)]
            say("the key moves: " + ", ".join(
                f"{s0 + x * k / FPS:.0f}-{s0 + y * k / FPS:.0f} s {keys[x]:+d}" for x, y in zip(runs, runs[1:])))
            # From here on the recording is moved into the song's main key, so every later step sees one key.
            A_all = in_one_key(A_all, int(s0 * FPS), int(e0 * FPS), keys, k)
            A = span_inputs(A_all, P_all, H_all, s0, e0, M1, rests, per, head, tail, free)[0]
            _, _, wp = line_up(A, M, shift, hold, adv, score_sings)
        # The score's time to the recording's, one value per score time, never back.
        score_t, rec_t = (lead + wp[:, 0] * k / f) / FPS, s0 + wp[:, 1] * k / FPS
        u, idx = np.unique(score_t, return_inverse=True)
        first = np.full(len(u), np.inf)
        np.minimum.at(first, idx, rec_t)  # where the score holds, it moves on when the recording does
        r = np.maximum.accumulate(first)
        r[0] = s0  # the first note where the singing starts
        left = np.zeros(len(u))
        np.maximum.at(left, idx, rec_t)
        waits += [(x, y) for x, y in zip(first, left) if y - x >= WAIT_MIN]
        # The rests left out go into the quiet before and after, at the span's own speed, but never
        # past the span before or after it (or the cut's ends): a short pause squeezes them.
        floor = spans[n - 1][1] if n else 0.0
        ceil = spans[n + 1][0] if n + 1 < len(spans) else duration
        maps.append([u, r, lead / FPS, end / FPS, f, floor, ceil])
    # Between two spans, one verse's closing rests and the next one's opening rests share the
    # pause: split it in proportion to what each wants, so the score never runs back in time
    # (a long opening rest after a short pause, eeron-omat-taskit#344).
    for n in range(len(maps) - 1):
        e0, s1 = spans[n][1], spans[n + 1][0]
        want_tail, want_head = tail / FPS * maps[n][4], head / FPS * maps[n + 1][4]
        if want_tail + want_head > 0:
            maps[n][6] = maps[n + 1][5] = e0 + (s1 - e0) * want_tail / (want_tail + want_head)

    def at(verse: int, s: float) -> float:
        """Score time s in verse (counted from 0) in recording seconds. The verse is given, not
        worked out from the time: the end of one verse and the start of the next share a time."""
        i = min(verse // per, len(maps) - 1)
        u, r, lo, hi, f, floor, ceil = maps[i]
        t = s + (verse - i * per) * dur
        if t < lo:
            return max(floor, r[0] - (lo - t) * f)
        if t > hi:
            return min(ceil, max(r[-1], r[0]) + (t - hi) * f)
        return float(np.interp(t, u, r))

    transpose = shift if shift <= 6 else shift - 12
    say(f"cost per frame {cost_sum / cost_frames:.3f}; sung {transpose:+d} semitones from the printed key")

    pause_spans = stops(db, P_all, H_all)
    times = [at(k, s) for k in range(a.verses) for s, m, b in timing["points"]]
    # A held note's beats need not wait for the singing in a stop up to HELD_PAUSE s.
    short = [p for p in pause_spans if p[1] - p[0] <= HELD_PAUSE]
    quiet_at = [(free if any(p[0] <= t < p[1] for p in short) else rests) for t in times]
    sings = [q[min(int(s * FPS), len(q) - 1)] < 0.5
             for q, s in zip(quiet_at, [s for k in range(a.verses) for s, m, b in timing["points"]])]
    marks = [(m, b) for k in range(a.verses) for s, m, b in timing["points"]]
    # score time through all verses: a verse's end and the next verse's start are the same moment
    at_score = [k * dur + s for k in range(a.verses) for s, m, b in timing["points"]]
    closes = [x == y for x, y in zip(at_score, at_score[1:])] + [False]
    times = out_of_pauses(times, sings, pause_spans, closes, at_score)
    # Bars whose notes do not tell where they are keep the tempo around them (#358).
    score_m = M1.copy()
    score_m[:12] = np.roll(M1[:12], shift, axis=0)
    bar_at = [i for i, (m, b) in enumerate(marks) if b == 0.0]
    clear = clarity(times, at_score, bar_at, smooth(A_all), smooth(score_m), quiet_a, dur)
    # The checks below read the line-up's own bar lengths: an even spread must not hide a bar that
    # met nothing that fits (#183's helper checks).
    matched = [round(max(0.0, times[i] - a.lead), 3) for i in bar_at]
    # A breath between verses may be too short for stops(); verse_spans() found it all the same.
    breaths = [(e, s) for (_, e), (s, _) in zip(spans, spans[1:])]
    kept = [*pause_spans, *waits, *breaths]
    times, runs = steady(times, at_score, bar_at, clear, kept)
    if runs:
        per_verse = max(1, len(bar_at) // a.verses)

        def where(k: int) -> str:
            return (f"verse {k // per_verse + 1} " if a.verses > 1 else "") + f"bar {marks[bar_at[k]][0] + 1}"
        say("kept the tempo through unclear bars:", ", ".join(
            where(k) if k == j else f"{where(k)} to {where(j)}" for k, j in runs))
    # Only after steady(): in an unclear bar the line-up is no witness to where a short pause belongs.
    kept += short_pauses(db, times, at_score, rests, dur)
    times = one_tempo(times, at_score, bar_at, kept, smooth(A_all), smooth(score_m), dur)
    song_end = at(a.verses - 1, dur)
    written, own = [(t, m, b) for t, (m, b) in zip(times, marks)], [times[i] for i in bar_at]
    if a.bars:
        lines, inner, song_end = given
        try:
            written = onto_bars(times, [*at_score, a.verses * dur], marks, bar_at, lines, inner, song_end)
        except Unfit as e:
            sys.exit(f"--bars: {e}")
    points = [[round(max(0.0, t - a.lead), 3), m, b] for t, m, b in written]
    bars = [p[0] for p in points if p[2] == 0.0]
    lengths = list(np.diff(bars)) + [song_end - a.lead - bars[-1]]  # the last bar runs to the song's end
    if a.bars:
        # What is written, after the lead, which makes 0 of everything before it: the given times rose, but this may not.
        bad = next((k for k, x in enumerate(lengths) if x <= 0), None)
        if bad is not None:
            sys.exit(f"--bars: the times do not rise after bar {marks[bar_at[bad]][0] + 1} ({bars[bad]:.1f} s)")
    say("bar lengths (s):", " ".join(f"{x:.2f}" for x in lengths))
    far = [(k, 0) for k, t in enumerate(own) if a.bars and abs((t if lines[k] is None else lines[k]) - t) > 1]
    if far:
        say("listen: the given times are over 1 s from the line-up's own at", ", ".join(
            f"bar {marks[bar_at[x]][0] + 1} ({bars[x]:.0f} s)" + (f" to {marks[bar_at[y - 1]][0] + 1}" if y - x > 1 else "")
            for x, y in spans_of(far)))
    checked = list(np.diff(matched)) + [at(a.verses - 1, dur) - a.lead - matched[-1]]
    starts = [s for s, m, b in timing["points"] if b == 0.0]
    score_lengths = (list(np.diff(starts)) + [dur - starts[-1]]) * a.verses
    short, long = odd_bars(checked, score_lengths, len(starts))
    ids = [m for s, m, b in points if b == 0.0]
    per_pass = len(starts)

    def bar(i: int) -> str:
        """Bar i (counted from 0 over every verse) as the site numbers it, with its verse and time."""
        verse = f"verse {i // per_pass + 1} " if a.verses > 1 else ""
        return f"{verse}bar {ids[i] + 1} ({bars[i]:.0f} s)"
    for bad, what in ((short, "got almost no time"), (long, "took over three times their share (at least 3 s)")):
        if bad:
            say(f"ASK: {', '.join(bar(i) for i in bad)} {what}: the score there met nothing "
                  "that fits (an intro the score lacks: --sung-from; a wrong --verses; a wrong cut). "
                  "Ask Eero before publishing.")
    fast, slow, pieces = off_pieces(checked, score_lengths, len(starts))

    song_parts = a.song_prefix.strip("/").split("/")  # songs/<choir>/<slug>/<version>/
    for line in speed_lines(fast, slow, pieces, checked, score_lengths, bar,
                            song_parts[2] if len(song_parts) >= 3 else "the song"):
        say(line)

    # What this run found, kept with the cut so a later look needs no new run (Eero, #344).
    out = {"version": 1, "measures": timing["measures"], "duration": round(duration, 3), "points": points,
           "song_prefix": a.song_prefix,
           "check": {"cost": round(cost_sum / cost_frames, 4), "transpose": transpose,
                     "sung": [round(sung_from, 2), min(round(sung_to, 2), round(duration, 3))], "verses": a.verses, "form": a.form,
                     "bar_lengths": [round(float(x), 2) for x in lengths], "said": said,
                     **({"given_bars": True} if a.bars else {})}}
    if not a.no_audio and not a.published_cut:
        even_loudness(a.concert, a.start, length, os.path.join(a.out, "audio.mp3"))
    with open(os.path.join(a.out, "timing.json"), "w") as f:
        json.dump(out, f)
    if a.no_audio:
        say(f"wrote {a.out}: timing.json ({duration:.1f} s)")
        return

    click = np.zeros_like(y)
    n = int(0.03 * SR)
    tick = np.sin(2 * np.pi * 2000 * np.arange(n) / SR) * np.hanning(n) * 0.5
    for t in bars:
        i = int(t * SR)
        click[i:i + n] += tick[: max(0, len(click) - i)]
    soundfile.write(os.path.join(a.out, "check.wav"), np.stack([y, y * 0.6 + click], 1), SR)
    say(f"wrote {a.out}: audio.mp3 ({duration:.1f} s), timing.json, check.wav")


# The cheap pass (eeron-omat-taskit#414): every song on every stretch of a concert, pooled to
# TABLE_FRAMES a side, at the song's verse count by length and in every key, for its cost only.
# 1500 is the coarsest pooling measured to keep the right song among a stretch's 5 cheapest on
# every one-song stretch of four concerts (eeron-omat-taskit#414).
TABLE_FRAMES = 1500
_TABLE: dict = {}  # what the table's workers read, filled before they fork


def table_cost(cut: dict, song: dict, verses: int, max_frames: int) -> tuple[float, int]:
    """main()'s line-up cost per frame and key for this cut, song and verse count, nothing else."""
    spans = verse_spans(cut["quiet"], cut["dt"], *cut["sung"], verses, lambda *w: None)
    per, shift, cost_sum, cost_frames = verses // len(spans), None, 0.0, 0
    for s0, e0 in spans:
        A, M, hold, adv, score_sings, *_ = span_inputs(cut["A"], cut["P"], cut["H"], s0, e0, song["M1"], song["rests"],
                                                       per, *song["edges"], song["free"], max_frames)
        cost, shift, _ = line_up(A, M, shift, hold, adv, score_sings)
        cost_sum, cost_frames = cost_sum + cost, cost_frames + M.shape[1]
    return round(cost_sum / cost_frames, 4), (shift if shift <= 6 else shift - 12)


def _table_cut(i: int) -> dict:
    s, e = _TABLE["stretches"][i]
    with tempfile.TemporaryDirectory(prefix="align-table.") as folder:
        return cut_features(read_cut(_TABLE["concert"], s, e - s, os.path.join(folder, "audio.mp3")))


def _table_cell(job: tuple[int, str]) -> dict:
    i, slug = job
    (s, e), song = _TABLE["stretches"][i], _TABLE["songs"][slug]
    verses = max(1, round((e - s) / song["one"]))
    cost, transpose = table_cost(_TABLE["cuts"][i], song, verses, _TABLE["max_frames"])
    if not np.isfinite(cost):
        raise ValueError(f"{slug} on {s:g}-{e:g}: no cost")
    return {"start": s, "end": e, "song": slug, "verses": verses, "cost": cost, "transpose": transpose}


def _results(pool, fn, jobs: list, timeout: float) -> list:
    """fn over jobs in the pool, in order; a job that raises, or a wait of over timeout s for the next
    result, stops it all (a queued job's clock starts when the wait for it does)."""
    it = pool.imap(fn, jobs)
    return [it.next(timeout) for _ in jobs]


def table_main(argv: list[str]) -> None:
    """align.py table --concert C --stretch S-E ... --song DIR ... --out OUT.json: the cheap pass."""
    import multiprocessing
    ap = argparse.ArgumentParser(prog="align.py table", description=table_main.__doc__)
    ap.add_argument("--concert", required=True)
    ap.add_argument("--stretch", action="append", required=True, metavar="S-E", help="seconds into the concert")
    ap.add_argument("--song", action="append", required=True, help="a folder with score.mid and timing.json; "
                                                                    "its name is the song's name in the table")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-frames", type=int, default=TABLE_FRAMES)
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--timeout", type=float, default=600, help="seconds the run waits for the next result "
                    "(one stretch read, or one song on one stretch at all its verses)")
    a = ap.parse_args(argv)
    # Any failure from here on, a bad argument or an unreadable score too, must not leave an
    # earlier table behind to be read as this run's.
    with contextlib.suppress(FileNotFoundError):
        os.remove(a.out)
    if a.max_frames < 1:
        ap.error("--max-frames must be 1 or more")
    stretches = []
    for x in a.stretch:
        s, _, e = x.partition("-")
        try:
            stretches.append((float(s), float(e)))
        except ValueError:
            ap.error(f"--stretch {x}: not S-E")
        if not 0 <= stretches[-1][0] < stretches[-1][1]:
            ap.error(f"--stretch {x}: the end must come after the start")
    if len({os.path.basename(os.path.normpath(d)) for d in a.song}) != len(a.song):
        ap.error("two --song folders have the same name")
    songs = {}
    for d in a.song:
        timing = json.load(open(os.path.join(d, "timing.json")))
        M1, rests = score_chroma(os.path.join(d, "score.mid"), timing["duration"])
        p = timing["points"]
        songs[os.path.basename(os.path.normpath(d))] = {"M1": M1, "rests": rests, "edges": score_edges(rests),
                                                         "free": free_to_pass(os.path.join(d, "score.mid"), rests),
                                                         "one": max(1.0, p[-1][0] - p[0][0])}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    _TABLE.update(concert=a.concert, stretches=stretches, songs=songs, max_frames=a.max_frames)
    # Nothing is written unless every cell has a cost: a missing one must not rank a song out.
    ctx = multiprocessing.get_context("fork")
    with ctx.Pool(a.workers) as pool:
        _TABLE["cuts"] = _results(pool, _table_cut, list(range(len(stretches))), a.timeout)
    with ctx.Pool(a.workers) as pool:  # forked again, so every worker has every cut
        cells = _results(pool, _table_cell, [(i, s) for i in range(len(stretches)) for s in songs], a.timeout)
    part = f"{a.out}.{os.getpid()}.part"
    with open(part, "w") as f:
        json.dump({"version": 1, "max_frames": a.max_frames, "cells": cells}, f)
    os.replace(part, a.out)
    print(f"wrote {a.out}: {len(stretches)} stretches x {len(songs)} songs")


if __name__ == "__main__":
    if sys.argv[1:2] == ["table"]:
        table_main(sys.argv[2:])
    else:
        main()
