"""Each bar's time to about a tenth of a second, from the notes the model hears (eeron-omat-taskit#358, eeron-omat-taskit#435).

place.py finds the bars at 5.4 frames a second, with every bar line on a frame where the whole concert fits best, and no
bar may stand still. Here one song is gone through again at 21.5 frames a second, chord by chord: the choir may hold a
chord or stop after it, and drift in tempo, each at a cost. The choir's own pitch is followed first: the sound is moved
to the printed key before the model reads it, so a choir that sinks is heard as well as one that does not."""
import functools, json, os
import numpy as np
import numba as nb
import pretty_midi
import ear
from ear import HOP, SR

EAR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "choir-bars.pth")  # better than choir.pth here, worse at finding the songs
POOL = 4; FPS = SR / HOP / POOL  # 21.5 frames a second
GAP = 3  # place.py's: a step of up to this many bars is still one run, and its form has the bars between
LOW, HIGH = 36 - 21, 85 - 21  # the notes looked at, C2 to C6, counted from the piano's lowest
ROOM = 4.0  # s of sound kept on both sides of the song
REACH = 3.0  # s a chord may move in one round
ROUNDS, STILL = 7, 0.1  # rounds at most; it is done when no bar line moves more than this (s)
PAUSE = 0.25  # s a chord is held over its time, or followed by silence, for the score to wait at its end

# What the placing costs, in the same measure as a second of a chord that fits: its notes' log odds less the others'.
TEMPO = 6.0  # a change of tempo, times its size (the logarithm of the two tempos)
HOLD, HELD = 1.5, 1.0  # holding a chord over its time: once, and a second
STOP, STOPPED = 0.6, 0.5  # silence after a chord: once, and a second
INSIDE = 1.0  # a stop inside a bar costs this much more than one before a bar line
CARRIED = 50.0  # on a chord whose notes sound on unchanged over the next bar line: holding it, a second (in effect never), and a change of
# tempo into the next chord, times its size (a pace step of .09 costs 4.5, against 0.54 elsewhere)
LAST = 0.25  # the song's last chord may be held for this share of the cost
SILENT = 3.0  # a frame of silence where a note should sound
STRIKE = 0.15  # weight of the note starts the model hears
REPEAT, SHORT, BEFORE = 1.0, 0.3, 0.5  # a chord shorter than SHORT (s) whose notes were sounding in the BEFORE s before it shows only by
# its start: there the note starts weigh up to 1 + REPEAT times as much, by the share of its struck notes that were sounding
COMEBACK = 2.0  # right after a breath or a pause a heard note start weighs 1 + this as much: the line is where the choir comes back in
DIP, RISE, BACK = 15.0, 6.0, 0.3  # a breath or a pause: in the BACK s before, the sound fell DIP dB under the loudest within a second, and has risen RISE dB since
UNHEARD = 0.5  # a printed note never heard this strongly near its place is left out: a voice may be missing
PACES = np.exp(np.arange(-12, 13) * .09)  # how many times the printed length a chord may take: a third to three


class NoRoom(Exception):
    """The place given is too short for the song's chords."""


@functools.lru_cache(8)
def notes_of(folder):
    """(each bar's start in the score and its end last, the bars' numbers, the notes as [start, end, piano key])"""
    t = json.load(open(f"{folder}/timing.json")); P = [p for p in t["points"] if p[2] == 0.0]
    N = [(n.start, n.end, n.pitch - 21) for part in pretty_midi.PrettyMIDI(f"{folder}/score.mid").instruments for n in part.notes if 21 <= n.pitch < 109]
    return np.array([p[0] for p in P] + [t["duration"]]), [p[1] for p in P], np.array(N).reshape(-1, 3)


def chords(folder, bars):
    """The chords of the bars (their places in playing order), in turn: what sounds [chord, note], what is struck [chord, note],
    the printed seconds, and where each is: which of the bars, and how far in it (0 to 1)."""
    at, _, N = notes_of(folder); S, Z, P = N[:, 0], N[:, 1], N[:, 2].astype(int); per = {}
    for b in set(bars):
        a, z = at[b], max(at[b + 1], at[b] + .05); cuts = [a]
        for s in sorted({round(s, 3) for s in S if a + .04 < s < z - .04} | {round(s, 3) for s in Z if a + .12 < s < z - .12}):
            if s - cuts[-1] > .07: cuts.append(s)
        per[b] = []
        for u, v in zip(cuts, cuts[1:] + [z]):
            R = np.zeros((2, 88)); R[0, P[(S <= (u + v) / 2) & (Z > (u + v) / 2)]] = 1; R[1, P[np.abs(S - u) < .07]] = 1
            per[b].append((R[:, LOW:HIGH], v - u, (u - a) / (z - a)))
    out = [(R[0], R[1], long, k, f) for k, b in enumerate(bars) for R, long, f in per[b]]
    return tuple(np.array(x) for x in zip(*out))


def pitch(y, folder, bars, lines, key):
    """How far from the print the choir sings, in semitones, every 4 s of y: (seconds, semitones). From the sound itself at
    the score's notes and their overtones, with the bars at lines; at most 1.5 semitones from key, and it moves slowly."""
    import librosa
    at, _, N = notes_of(folder); tenths = np.arange(-15, 16); hop = 1024; fps = SR / hop; low, n = 30, 720
    C = np.log1p(np.abs(librosa.cqt(y, sr=SR, hop_length=hop, fmin=librosa.midi_to_hz(low), n_bins=n, bins_per_octave=120)))
    C -= C.mean(0); A = np.zeros((int(len(y) / SR / 4) + 1, len(tenths)))
    for b, u, v in zip(bars, lines, lines[1:]):
        for s, e, p in N[(N[:, 0] >= at[b] - .01) & (N[:, 0] < at[b + 1] - .01)]:
            t0, t1 = np.interp([s + .01, min(e, at[b + 1])], at[b:b + 2], (u, v)); f0, f1 = int((t0 + .1) * fps), min(int(t1 * fps), C.shape[1])
            if f1 <= f0: continue
            for over, weight in ((0, 1), (12, .6), (19.02, .4)):
                c = round((p + 21 + key + over - low) * 10)
                if 15 <= c < n - 16: A[min(int((f0 + f1) / 2 / fps / 4), len(A) - 1)] += weight * C[c - 15:c + 16, f0:f1].sum(1) / fps
    Z = np.pad(A, ((1, 1), (0, 0))); Z = Z[:-2] + Z[1:-1] + Z[2:]; Z -= Z.mean(1, keepdims=True); Z /= max(Z.std(), 1e-9)
    cost = .6 * np.abs(tenths[:, None] - tenths); V = Z[0]; back = []
    for z in Z[1:]: S = V[:, None] - cost; back.append(S.argmax(0)); V = S.max(0) + z
    x = [int(V.argmax())]
    for b in back[::-1]: x.append(b[x[-1]])
    return np.arange(len(A)) * 4 + 2, key + tenths[x[::-1]] / 10


@nb.njit(cache=True)
def path(fit, rest, strike, hold, held, stop, at, w, long, paces, tempo):
    """Where each chord starts (frames, the end last), and the pace of each. fit: [chord, frame]; rest: how well silence fits each
    frame; strike: the gain of starting a chord at a frame; at: the places to look round, w frames each way; tempo: for each chord.
    All -1 when no way through gives every chord a frame."""
    K, n = fit.shape; W = 2 * w + 1; S = len(paces); none = -1e18; V = np.full((W, S), none)
    came, pace = np.zeros((K, W, S), np.int32), np.zeros((K, W, S), np.int16)
    for i in range(W):
        if 0 <= at[0] - w + i < n: V[i] = 0
    for k in range(K):
        t0, u0 = at[k] - w, at[k + 1] - w; M = at[k + 1] + w + 2 - t0; upto = np.zeros(n + 1)
        for f in range(n): upto[f + 1] = upto[f] + fit[k, f]
        E = np.full((W, S), none); frm = np.zeros((W, S), np.int32); plain = np.empty(M); start = np.empty(M, np.int32)
        for s in range(S):
            plain[:] = none; x = long[k] * paces[s]
            for i in range(W):
                t = t0 + i
                if V[i, s] <= none / 10 or t < 0: continue
                for d in (int(np.floor(x)), int(np.ceil(x))):
                    u = t + max(d, 1)
                    if u > n or u - t0 >= M: continue
                    v = V[i, s] + upto[u] - upto[t] + strike[k, min(t, n - 1)]
                    if v > plain[u - t0]: plain[u - t0] = v; start[u - t0] = t
            H = G = none; h = g = 0  # the best so far that is held, and that has stopped; their starts
            for m in range(M):
                u = t0 + m
                if u < 0 or u > n: continue
                if u > 0: H += fit[k, u - 1] - held[k]; G += rest[u - 1]
                if plain[m] - hold[k] > H: H = plain[m] - hold[k]; h = start[m]
                best, b = (H, h) if H > plain[m] else (plain[m], start[m])
                if 0 <= u - u0 < W: E[u - u0, s], frm[u - u0, s] = (G, g) if G > best else (best, b)
                if best - stop[k] > G: G = best - stop[k]; g = b
        for j in range(W):
            for s in range(S):
                best = none; b = 0
                for q in range(S):
                    v = E[j, q] - tempo[k] * abs(np.log(paces[s] / paces[q]))
                    if v > best: best = v; b = q
                V[j, s] = best; pace[k, j, s] = b; came[k, j, s] = frm[j, b]
    j = s = 0; best = none
    for a in range(W):
        for b in range(S):
            if V[a, b] > best: best = V[a, b]; j = a; s = b
    T = np.full(K + 1, -1); P = np.zeros(K)
    if best <= none / 10: return T, P
    T[K] = at[K] - w + j
    for k in range(K - 1, -1, -1):
        q = pace[k, j, s]; T[k] = came[k, j, s]; P[k] = paces[q]; j = T[k] - (at[k] - w); s = q
    return T, P


def repeated(R, struck, long):
    """For each chord: the share of its struck notes that were sounding in the BEFORE seconds before it, when it is shorter than SHORT; else 0."""
    end = np.cumsum(long); begin = end - long; out = np.zeros(len(long))
    for k in np.flatnonzero((long < SHORT) & (struck.sum(1) > 0)):
        was = R[(end > begin[k] - BEFORE) & (end <= begin[k] + 1e-6)].any(0)
        out[k] = (struck[k] * was).sum() / struck[k].sum()
    return out


def comeback(loud):
    """For each frame of loudness (dB): 1 where the sound comes back after a breath or a pause, else 0."""
    n = len(loud); w, b = int(FPS), max(int(BACK * FPS), 1)
    low = np.lib.stride_tricks.sliding_window_view(np.pad(loud, (b, 0), "edge"), b + 1).min(1)
    top = np.lib.stride_tricks.sliding_window_view(np.pad(loud, (w, w), "edge"), 2 * w + 1).max(1)
    return ((low <= top - DIP) & (loud >= low + RISE)).astype(float)[:n]


def once(heard, starts, quiet, score, *layouts, back=None):
    """The chords placed once round where layouts[0] has them (seconds, the end last): (starts and the end, paces, how well
    each chord fits each frame).
    Another layout only says where else a chord's notes may be heard; back: comeback() of the recording, if known."""
    R, struck, long, bar, _ = score; n = len(heard); odds = lambda p: np.log(np.clip(p, 1e-3, .999) / (1 - np.clip(p, 1e-3, .999)))
    on = R.sum(1); L = odds(heard).astype(np.float64); others = 1 - R; R = R.copy()
    for k in np.flatnonzero(on > 1):
        near = np.concatenate([heard[int(max(0, t[k] - 2) * FPS):int((t[k + 1] + 2) * FPS)] for t in layouts])
        if len(near) < 4: continue
        out = (R[k] > 0) & (np.sort(near, 0)[-4] < UNHEARD)
        if out.sum() < on[k]: R[k, out] = 0
    sung = on > 0; rest = -(L.max(1) + L.mean(1)) / 2
    fit = R @ L.T / np.maximum(R.sum(1), 1)[:, None] - others @ L.T / np.maximum(others.sum(1), 1)[:, None]; fit[~sung] = rest
    mute = np.ix_(sung, quiet); silent = fit[mute] - SILENT
    fit, rest = np.logaddexp(fit, 0), np.logaddexp(rest, 0); fit[mute] = silent  # no sound costs more than one that says nothing: else bars are squeezed to be rid of it
    sound = fit.copy(), rest.copy()  # how each chord and "nothing sung" fit each frame, before the weighing below that only steers the path
    o = np.pad(starts, ((1, 1), (0, 0))); o = odds(np.max([o[:-2], o[1:-1], o[2:]], 0)); o -= o.mean(0)
    strike = STRIKE * (struck @ o.T) / np.maximum(struck.sum(1), 1)[:, None]
    strike *= (1 + REPEAT * repeated(R, struck, long))[:, None]
    if back is not None: strike *= 1 + COMEBACK * back[None, :strike.shape[1]]  # a choir coming back in after a breath starts a bar or a phrase: a start heard there pulls 3 times as hard, and one missing pushes as hard away, as with REPEAT
    z = np.flatnonzero(sung)[-1]; new = np.append(np.diff(bar) > 0, True); K = len(R)
    hold, held, stop = np.full(K, HOLD), np.full(K, HELD), np.where(new, STOP, STOP + INSIDE)
    # The same notes sounding on both sides of a bar line leave no mark in the sound where the line is when tied, and only a note start when struck again:
    # there the chord before the line keeps its printed length at the pace it came in with, and any wait goes after the later one
    carry = np.zeros(K, bool); carry[:-1] = sung[:-1] & sung[1:] & (R[:-1] == R[1:]).all(1) & (np.diff(bar) > 0)
    hold[carry] = held[carry] = CARRIED; tempo = np.where(carry, CARRIED, TEMPO)
    at = np.clip(np.round(layouts[0] * FPS).astype(np.int64), 0, n); hold[z] *= LAST; held[z] *= LAST; rest = rest - STOPPED
    # After the last chord nothing needs explaining: from there on every frame is weighed against "the singing has stopped" or, if more,
    # against how well the song's other chords fit it as a rule (the median of those not on the last chord's notes), so a shout or applause that fits any chord a little does not hold the
    # last one; the rests run at tempo
    hold[z + 1:] = stop[z + 1:] = 50; at[z + 2:] = np.minimum(n, at[z + 1] + np.round(np.cumsum(long[z + 1:]) * FPS).astype(np.int64))
    other = sung & (R != R[z]).any(1); other[z + 1:] = False  # the last chord's own fit is no baseline for it
    after = np.maximum(rest, np.median(fit[other], 0)) if other.any() else rest.copy(); after[:at[z]] = 0; fit[z + 1:] = after; fit -= after; rest -= after
    t, p = path(fit / FPS, rest / FPS, strike, hold, held / FPS, stop, at, int(REACH * FPS), long * FPS, PACES, tempo)
    if t[0] < 0: raise NoRoom
    return t / FPS, p, sound


def fine(folder, row, y, weights=EAR):
    """[[second, bar number, its place in playing order, inner], ...] for a place.py row, one for every bar it is sung with, and the
    end's second; y: the recording. The seconds are where the bars sound; inner: [share of the bar's score time, second] where
    each later chord starts, and where the score comes to a chord's end and waits (PAUSE). The bars nobody sings before the first
    note and after the last keep place.py's times. A bar place.py stepped over (at most GAP on) is laid between its neighbours
    where the notes heard from the bar before the step to the end of the one after it fit better with it than without it
    (eeron-omat-taskit#445), and its own chords fit the sound better than nothing sung; each bar of a step of two is judged
    on its own, so one sung and one skipped keeps the sung one: place.py may miss a short bar, but a choir may skip one too,
    as an intro or a bar with no notes."""
    steps = [k for k, (b, c) in enumerate(zip(row["bars"], row["bars"][1:])) if 1 < c[2] - b[2] <= GAP]
    if not steps: return settle(folder, row, y, weights, ())[:2]
    def tried(fill):
        try: return settle(folder, row, y, weights, fill)
        except NoRoom: return None
    gaps = {k: [(k, x) for x in range(row["bars"][k][2] + 1, row["bars"][k + 1][2])] for k in steps}  # a bar by its step, as a place repeats
    every = [g for k in steps for g in gaps[k]]
    ends = [b[0] for b in row["bars"][1:]] + [row["end"]]; laid, skipped = tried(every), tried(())
    if not laid or not skipped:  # only one of them could be timed: that one
        if not (laid or skipped): raise NoRoom
        return (laid or skipped)[:2]
    window = lambda got, k: got[2](row["bars"][k][0], ends[k + 1])

    def kept(got, fill):  # the bars of fill whose step fits better with them, each beating silence on its own frames
        return [g for k in steps for g in gaps[k] if g in fill and window(got, k) > window(skipped, k)
                and all(got[3](z) > 0 for z in gaps[k] if z in fill)]
    keep = kept(laid, every)  # better, not as good: where no note is heard the bar is left out
    part = sorted(set(keep) | {g for g in every if laid[3](g) > 0})  # a step that failed with all its bars, tried with its sung ones only
    if part != keep and (some := tried(part)): laid, every, keep = some, part, kept(some, part)
    return (laid if keep == every else keep and tried(keep) or skipped)[:2]


def settle(folder, row, y, weights, fill):
    """fine() with the bars in fill laid between their neighbours, and the rest left out: (k, place), place.py's step after
    row["bars"][k] stepping over that place;
    how well the notes heard fit the layout, a frame on average, between two seconds (a frame no chord is on as "nothing sung", so both layouts are scored on the same frames); and, for a place laid, how much better its own chords
    fit the frames they are on than nothing sung (-inf: none of them is placed on a frame)."""
    at, nums, _ = notes_of(folder); B = []; fits = lambda s0, s1: -np.inf; own = lambda k: -np.inf; laid = {}
    for k, ((s, _, i), (e, _, j)) in enumerate(zip(row["bars"], row["bars"][1:] + [[row["end"], None, None]])):
        run = [i] + [x for x in range(i + 1, j or i) if (k, x) in fill]; part = np.cumsum([0] + [max(at[x + 1] - at[x], .05) for x in run])
        laid.update({(k, x): len(B) + n for n, x in enumerate(run[1:], 1)}); B += [(s + (e - s) * p / part[-1], x) for p, x in zip(part, run)]
    lines = np.array([s for s, _ in B] + [row["end"]], float); order = [i for _, i in B]; inner = [[] for _ in order]
    on, _, _, bar, _ = chords(folder, order); sung = bar[on.any(1)]  # the bars whose notes can be listened for: not one with only a grace note
    if len(sung):
        a, z = sung[0], sung[-1] + 1; cut = max(0, int((lines[a] - ROOM) * SR)); y = y[cut:int((lines[z] + ROOM) * SR)]; cut /= SR
        score = chords(folder, order[a:z]); skip = int(np.argmax(score[0].any(1))); score = tuple(x[skip:] for x in score); secs, bar, into = score[2:]
        new = np.flatnonzero(np.append(True, np.diff(bar) > 0)); T = lines[a:z + 1] - cut
        heard, starts = ear.notes(weights, y, k=POOL, pitch=pitch(y, folder, order[a:z], T, row["key"]), starts=True)
        loud = np.convolve(ear.pool(y * y, HOP * POOL // 2), np.ones(4) / 4, "same")[1::2]; loud = 10 * np.log10(np.append(loud, np.zeros(len(heard)))[:len(heard)] + 1e-10)
        quiet = loud < np.percentile(loud, 90) - 30; back = comeback(loud); layout = lambda T: np.append(T[bar] + into * (T[bar + 1] - T[bar]), T[-1]); was = []
        for i in range(ROUNDS):
            was.append(layout(T))
            t, p, sound = once(heard[:, LOW:HIGH], starts[:, LOW:HIGH], quiet, score, *(was[-1:] if i < 3 else was[:-3:-1]), back=back)  # two layouts that keep swapping are weighed on the same notes
            new_T = np.append(t[new], t[-1]); new_T[0] -= into[0] * (at[order[a] + 1] - at[order[a]]) * p[0]  # the first bar's line, when it begins with a rest
            done = np.abs(new_T - T).max() < STILL; T = new_T
            if done: break
        lines[a:z + 1] = T + cut; fit, rest = sound; frames = np.clip(np.round(t * FPS).astype(np.int64), 0, len(rest))
        each = rest.copy()  # each frame by the chord placed on it, else as nothing sung
        for m, (u, v) in enumerate(zip(frames, frames[1:])): each[u:v] = fit[m, u:v]

        def fits(s0, s1):
            f0, f1 = (int(np.clip(round((s - cut) * FPS), 0, len(each))) for s in (s0, s1))
            return float(each[f0:f1].mean()) if f1 > f0 else -np.inf

        def own(g):  # a laid bar's own chords against nothing sung, on their frames
            on = [(m, u, v) for m, (u, v) in enumerate(zip(frames, frames[1:])) if bar[m] + a == laid.get(g) and v > u]
            return float(np.mean(np.concatenate([fit[m, u:v] - rest[u:v] for m, u, v in on]))) if on else -np.inf
        for m, (k, f, sec) in enumerate(zip(bar + a, into, secs)):
            done_at = t[m] + sec * p[m]
            if f > 0: inner[k].append([round(float(f), 4), round(float(t[m] + cut), 3)])
            if t[m + 1] - done_at > PAUSE: inner[k].append([round(float(f + (sec - .03) / max(at[order[k] + 1] - at[order[k]], .05)), 4), round(float(done_at + cut), 3)])
        for k in range(a, 0, -1): lines[k - 1] = min(lines[k - 1], lines[k] - .1)
        for k in range(z, len(lines) - 1): lines[k + 1] = max(lines[k + 1], lines[k] + .1)
    return [[round(float(s), 3), int(nums[i]), int(i), x] for s, i, x in zip(lines, order, inner)], round(float(lines[-1]), 3), fits, own


def added(songs, row, y, weights=EAR):
    """The row with "given": its fine bar times as align.py's --bars file has them; {}: it got none, so align.py's own are to be used.
    Its form is the bars fine() sang it with: without a bar place.py stepped over that fine() left out."""
    if row["start"] is None: return row
    try: bars, end = fine(f"{songs}/{row['slug']}", row, y, weights)
    except NoRoom: return dict(row, given={})
    import place  # place.py imports this one
    form = place.sung_order([b[:3] for b in bars], json.load(open(f"{songs}/{row['slug']}/timing.json"))["points"], 1)
    return dict(row, form=form, given=dict(form=form, verses=1, bars=[[n, s, inner] for s, n, _, inner in bars], end=end))
