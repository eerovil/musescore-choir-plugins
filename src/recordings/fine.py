"""Each bar's time to about a tenth of a second, from the notes the model hears (eerovil/eeron-omat-taskit#435).

place.py finds the bars at 5.4 frames a second, with every bar line on a frame where the whole concert fits best. Here
every bar line of one song may move up to REACH s from there, at 21.5 frames a second, to where the score's notes meet the
heard ones best, and a change of tempo at a bar line costs TEMPO times its size (the logarithm of the two bars' speeds).
It goes again from its own answer until no line moves, so a line further off than REACH gets home too.

On recordings with given bar times (20 of Dagstuhl ChoirSet, 66 of RUBATO) it was nearer than align.py's line-up. The first
bar line after a held note is its weakest: no rule tried for it helped in both sets."""
import json
import numpy as np
import numba as nb
import pretty_midi
from ear import HOP, SR

POOL = 4; FPS = SR / HOP / POOL  # 21.5 frames a second
GAP = 3  # place.py's: a step of up to this many bars is still one run, and its form has the bars between
REACH, TEMPO, PASSES = 0.9, 2.0, 12
LATE = 0.09  # s from its answer to the sound: it answers early, by 0.07 s on Dagstuhl and 0.02 on RUBATO; with this, as late as align.py's line-up
STEPS = 32  # a bar is looked at as this many even steps
LOW, HIGH = 36 - 21, 85 - 21  # the notes looked at, C2 to C6, counted from the piano's lowest
SHORT = 3  # frames a bar takes at least


def bars_of(folder):
    """Each printed bar in playing order: ([step, note] 1 where a note sounds, its seconds in the score)."""
    t = json.load(open(f"{folder}/timing.json")); at = [p[0] for p in t["points"] if p[2] == 0.0] + [t["duration"]]
    N = np.array([(n.start, n.end, n.pitch - 21) for part in pretty_midi.PrettyMIDI(f"{folder}/score.mid").instruments for n in part.notes
                  if LOW <= n.pitch - 21 < HIGH]).reshape(-1, 3); out = []
    for a, z in zip(at, at[1:]):
        when = a + (np.arange(STEPS) + .5) / STEPS * (z - a); R = np.zeros((STEPS, HIGH - LOW), np.float32)
        step, note = np.nonzero((N[:, 0] <= when[:, None]) & (N[:, 1] > when[:, None])); R[step, N[note, 2].astype(int) - LOW] = 1
        out.append((R, max(z - a, .05)))
    return out


@nb.njit(cache=True)
def fits(E, starts, ends, short):
    """How well a bar fits from each start to each end (frames of E, [frame, step]); -1e9 where it cannot be."""
    M = np.full((len(starts), len(ends)), -1e9); n, steps = E.shape
    for i, s in enumerate(starts):
        for j, e in enumerate(ends):
            if s < 0 or e > n or e - s < short: continue
            M[i, j] = 0.0
            for f in range(s, e): M[i, j] += E[f, min(int((f + .5 - s) / (e - s) * steps), steps - 1)]
    return M


def once(L, at, bars, still):
    """The bar lines at (frames; the last one is the end) moved once. still: the lines that stay."""
    w = int(REACH * FPS); go = np.arange(-w, w + 1); V, back, was = None, [], None
    for k, (R, long) in enumerate(bars):
        lo = max(0, at[k] - w); Z = L[lo:at[k + 1] + w + 1]; on = R.sum(1)
        E = (Z @ R.T) / np.maximum(on, 1) - (Z @ (1 - R).T) / np.maximum(R.shape[1] - on, 1)  # the notes that sound, less the others
        E[:, on == 0] = -(Z.max(1) + Z.mean(1))[:, None] / 2  # a rest: nothing should sound
        M = fits(E.astype(np.float64), at[k] + go - lo, at[k + 1] + go - lo, SHORT) / FPS
        for line, side in ((k, M), (k + 1, M.T)):
            if still[line]: side[go != 0] = -1e9
        pace = np.log(np.maximum(at[k + 1] + go[None] - at[k] - go[:, None], 1) / FPS / long)
        if V is None: V = M
        else:
            # the line between two bars at each place: the best start of the bar before it, for each end of this one
            cost = 0 if still[k - 1] or still[k] or still[k + 1] else TEMPO
            S = V[:, :, None] - cost * np.abs(was[:, :, None] - pace[None]); b = S.argmax(0); back.append(b)
            V = np.take_along_axis(S, b[None], 0)[0] + M
        was = pace
    i, j = np.unravel_index(V.argmax(), V.shape); x = [j, i]
    for b in back[::-1]: x.append(b[x[-1], x[-2]])
    return at + go[x[::-1]]


def fine(folder, row, heard):
    """[[second, bar number, its place in playing order], ...] for a place.py row, one for every bar of its form, and the end's
    second; heard: the notes at FPS. The seconds are where the bars sound. A bar place.py stepped over (at most GAP on) is laid
    between its neighbours first. The bars nobody sings before the first note and after the last keep place.py's times."""
    score = bars_of(folder); nums = [p[1] for p in json.load(open(f"{folder}/timing.json"))["points"] if p[2] == 0.0]; B = []
    for (s, _, i), (e, _, j) in zip(row["bars"], row["bars"][1:] + [[row["end"], None, None]]):
        run = range(i, j) if j is not None and 0 < j - i <= GAP else [i]; part = np.cumsum([0] + [score[x][1] for x in run])
        B += [(s + (e - s) * p / part[-1], x) for p, x in zip(part, run)]
    bars = [score[i] for _, i in B]; sung = [k for k, (R, _) in enumerate(bars) if R.any()]
    if not sung: return [[float(s), int(nums[i]), int(i)] for s, i in B], float(row["end"])
    at = np.round(np.array([s for s, _ in B] + [row["end"]]) * FPS).astype(int)
    still = np.array([k < sung[0] or k > sung[-1] + 1 for k in range(len(at))])
    p = np.clip(heard, 1e-3, 1 - 1e-3); L = np.roll(np.log(p / (1 - p)), -row["key"], 1)[:, LOW:HIGH]
    at = np.minimum(at, len(L))
    for k in range(len(at) - 1, 0, -1): at[k - 1] = min(at[k - 1], at[k] - SHORT)  # room for every bar
    for _ in range(PASSES):
        new = once(L, at, bars, still); done = (new == at).all(); at = new
        if done: break
    t = np.where(still, at / FPS, at / FPS + LATE)
    return [[round(float(s), 3), int(nums[i]), int(i)] for s, (_, i) in zip(t, B)], round(float(t[-1]), 3)


def added(songs, row, heard):
    """The row with "given": its fine bar times as align.py's --bars file has them."""
    if row["start"] is None: return row
    bars, end = fine(f"{songs}/{row['slug']}", row, heard)
    return dict(row, given=dict(form=row["form"], verses=1, bars=[[n, s] for s, n, _ in bars], end=end))
