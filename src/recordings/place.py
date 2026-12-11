"""place.py <job.json> <out.json>: where in a whole concert recording is each programme song (eeron-omat-taskit#425, eeron-omat-taskit#426)?

find.py is the command for people; this one compares the methods over one job file, and other programs use it.
The job: {"audio", "weights", "songs" (a folder with <slug>/score.mid and timing.json), "orders": [[slug, ...], ...], "usual":
{slug: the most bars it has been sung with}, "hints": {slug: how it was sung before: {"jumps": [[from bar, to bar], ...],
"starts", "ends": [bar, ...], "bars": [seconds, ...]}, bars counted from 0 in playing order}}; "usual" and "hints" may be {}. Each order is tried on its own.
One pass goes through the concert and the songs in programme order at the same time and finds the
cheapest way to explain what is heard (ear.py): in which key and when each song starts, when every
bar comes, where the singers jump back for a verse or a repeat, where it ends, and the talk and
applause between the songs. The songs must be in the order sung. A song the programme names but
nobody sang is still put somewhere: check every row afterwards.

Three ears hear the same concert: "trained" (the network trained on our recordings), "untrained" (the
same network as it was published) and "rules" (plain chroma). All get the hints: without them the other
two got the verses wrong themselves and marked right songs ASK (eeron-omat-taskit#425). Out: [{ear: [row, ...]}, one per order], a row being
{slug, key, start, end, sung_to, form (the bars sung, as align.py's --form), cost, bars: [[seconds, bar number, index in the score's playing order]]}, start
None when the song got no place. With "fine": ["trained"] in the job, that ear's rows also have "given", fine.py's bar times as
align.py's --bars reads them ({}: the place is too short for them). About a minute a concert on a graphics card."""
import json, os, sys
import numpy as np
import numba as nb
import pretty_midi

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ear, fine
from ear import FPS, pool

KEYS = range(-3, 4)  # semitones from the printed key
COARSE = 4  # the first pass, which only picks each song's key, at a quarter of the frame rate
# What each choice costs, per frame or per event, in spreads (sd) of the notes' fit, so every ear has
# one scale: score at half or double speed, standing still (and in a quiet moment), a jump between bars, the
# next verse from the top, starting or ending inside the score, skipping a song, a key off the printed
# one; below 0: being between songs in singing, in quiet and in noise, and a score rest in quiet.
# Tuned by trying on half of 24 concerts, with the figures read on the other half (eeron-omat-taskit#425).
NOTES = dict(tempo=0.05506, hold=1.791, qhold=0.03096, jump=58.93, verse=2.135, start=60.0, end=28.86, skip=300.0, bg=-0.8837, bgq=-0.8948, bgflat=-1.911, qrest=-0.2056, keypen=5.0)
CHROMA = dict(tempo=0.4891, hold=2.274, qhold=0.01269, jump=58.96, verse=1.0, start=60.0, end=55.47, skip=206.4, bg=-0.779, bgq=-0.4004, bgflat=-1.114, qrest=-0.02867, keypen=5.0)

# With a hint, a jump, a start or an end inside the score costs this where an earlier recording has it:
# cheaper, never free, and every other one is still possible. 2 in its place gave the same rows (eeron-omat-taskit#428).
KNOWN = 20.0

# A song's pace at its last note is measured over this much of the score before it (s).
PACE = 10.0

GAP = 3  # a step of up to this many bars (two missing on the way) is still one run: a bar may be heard late

# Rests this long (printed s) at a song's start or end are somebody else's introduction or ending.
UNSUNG = 1.5


def score(songs, slug, fps):
    """The score as [frame, 88] (1 where a note sounds), each bar's start in s, and its bar number."""
    t = json.load(open(f"{songs}/{slug}/timing.json")); n = int(np.ceil(t["duration"] * fps))
    R = np.zeros((n, 88), np.float32)
    for part in pretty_midi.PrettyMIDI(f"{songs}/{slug}/score.mid").instruments:
        for x in part.notes:
            if 21 <= x.pitch < 109:
                a = int(round(x.start * fps)); R[a:max(a + 1, int(round(x.end * fps))), x.pitch - 21] = 1
    bars = [p for p in t["points"] if p[2] == 0.0]
    return R, np.array([p[0] for p in bars]), [p[1] for p in bars]


def unit(X):
    return X / (np.linalg.norm(X, axis=1, keepdims=True) + 1e-9)


def template(songs, slug, key, chroma, red=1, hint=None):
    """(what each half frame of the score should sound like, is it a rest, where each bar starts, bar numbers)
    With a hint, each bar is stretched to the length it has been sung in."""
    fps = 2 * FPS / red; R, bars, nums = score(songs, slug, fps); R = np.roll(R, key, axis=1)
    if hint:
        was = np.append(bars, len(R) / fps); now = np.append(0, np.cumsum(np.maximum(hint["bars"], 1 / fps)))
        at = np.interp((np.arange(max(1, round(now[-1] * fps))) + .5) / fps, now, was); bars = now[:-1]
        R = R[np.minimum((at * fps).astype(int), len(R) - 1)]
    T = R
    if chroma:
        T = np.zeros((len(R), 12), np.float32)
        for p in range(88): T[:, (p + 21) % 12] += R[:, p]
        T = np.minimum(T, 2)
    return unit(T), R.sum(1) == 0, np.minimum(np.round(bars * fps).astype(np.int64), len(R) - 1), nums


@nb.njit(cache=True, fastmath=True)
def _row(P, C, D, B, h, tp):
    """One frame of one song: D from the four steps back and from standing still. Plain enough for
    the compiler to run 8 at a time."""
    tp3 = np.float32(tp * np.float32(0.585))
    for s in range(4, len(P)):
        b = P[s] + h; k = np.uint8(0)
        v = P[s - 2]; c = v < b; b = v if c else b; k = np.uint8(2) if c else k
        v = P[s - 1] + tp; c = v < b; b = v if c else b; k = np.uint8(1) if c else k
        v = P[s - 3] + tp3; c = v < b; b = v if c else b; k = np.uint8(3) if c else k
        v = P[s - 4] + tp; c = v < b; b = v if c else b; k = np.uint8(4) if c else k
        D[s] = b + C[s]; B[s] = k
    for s in range(min(4, len(P))):
        b = P[s] + h; k = 0
        if s >= 1 and P[s - 1] + tp < b: b = P[s - 1] + tp; k = 1
        if s >= 2 and P[s - 2] < b: b = P[s - 2]; k = 2
        if s >= 3 and P[s - 3] + tp3 < b: b = P[s - 3] + tp3; k = 3
        D[s] = b + C[s]; B[s] = k


JUMP, ENTER, VERSE, HINT = 5, 6, 7, 8  # how a bar's first frame was reached, beside the steps 0-4; HINT + j: the song's hinted jump j


@nb.njit(cache=True, fastmath=True)
def _step(Cb, q, bgc, D, B, G, t0, J, EJ, SI, EX, GS, s0, s1, BI, bo, EI, eo, tempo, hold, qhold, jump, verse,
          startp, endp, skip, keypen, grp, prm, NG, HF, HT, ho, known, A0, Z0):
    """A block of frames. D: each score frame's cost so far; G: the cost of being between songs, NG + 1
    of them. A variant n (one song in one key) is D[s0[n]:s1[n]], its bars' first and last frames
    BI[bo[n]:bo[n+1]] and EI[eo[n]:eo[n+1]], startp and endp their costs, its
    hinted jumps from HF[ho[n]:ho[n+1]] to HT, at the cost known, its first and last sung frames A0[n] and
    Z0[n]. B, J, EX, EJ, GS: the way back."""
    inf = 1e18; P = np.empty(len(D), np.float32)
    for i in range(Cb.shape[0]):
        t = t0 + i; P[:] = D; h = np.float32(qhold if q[i] else hold); tp = np.float32(tempo); Gp = G.copy()
        for n in range(len(s0)):
            a = s0[n]; z = s1[n]; best = inf; arg = -1; bx = inf; ax = -1; g = grp[n]
            for j in range(eo[n], eo[n + 1]):  # the cheapest bar end to jump from, and to end the song at
                s = EI[j]; v = P[s]
                if v < best: best = v; arg = s
                w = v + (0.0 if s == z - 1 else endp[j])
                if w < bx: bx = w; ax = s
            if P[Z0[n]] < bx: bx = P[Z0[n]]; ax = Z0[n]  # the last note: the rests after it may go unplayed
            J[t, n] = arg; EX[t, n] = ax
            _row(P[a:z], Cb[i, a:z], D[a:z], B[t, a:z], h, tp)
            ent = Gp[g] + prm[n] * keypen
            for j in range(bo[n], bo[n + 1]):
                s = BI[j]; c = Cb[i, s]; b = best + jump; k = JUMP
                if s == a and P[z - 1] + verse < b: b = P[z - 1] + verse; k = VERSE
                v = ent + (0.0 if s == a else startp[j])
                if v < b: b = v; k = ENTER
                if b + c < D[s]: D[s] = b + c; B[t, s] = k
            s = A0[n]; b = ent + Cb[i, s]  # straight to the first note: the rests before it may go unplayed
            if b < D[s]: D[s] = b; B[t, s] = ENTER
            for j in range(ho[n], ho[n + 1]):
                s = HT[j]; b = P[HF[j]] + known + Cb[i, s]
                if b < D[s]: D[s] = b; B[t, s] = HINT + j - ho[n]
            if n == 0 or g != grp[n - 1]: SI[g] = inf
            if bx < SI[g]: SI[g] = bx; EJ[t, g] = n
        for g in range(NG + 1):
            b = Gp[g]; k = 0
            if g > 0 and SI[g - 1] < b: b = SI[g - 1]; k = 1
            G[g] = b + bgc[i]; GS[t, g] = k
        for g in range(1, NG + 1):
            if G[g - 1] + skip < G[g]: G[g] = G[g - 1] + skip; GS[t, g] = 2


def decode(songs, order, heard, keys=None, red=1, hints={}, lean=0.0):
    """The rows for the songs in order. heard: (X [frame, 88 or 12], loudness, flatness). keys: each
    song's key, or None to try them all. red: frames pooled together.
    hints: {slug: how the song was sung before}. lean: how much cheaper than usual it is to say that nothing is sung."""
    X, db, fl = heard; chroma = X.shape[1] == 12; p = CHROMA if chroma else NOTES
    if red > 1: X, db, fl = pool(X, red), pool(db, red), pool(fl, red)
    fps = FPS / red; NG = len(order); NT = len(db)
    V = [(g, s, k) for g, s in enumerate(order) for k in (KEYS if keys is None else [keys[g]])]
    Ts = [template(songs, s, k, chroma, red, hints.get(s)) for _, s, k in V]
    s1 = np.cumsum([len(T[0]) for T in Ts]); s0 = np.append(0, s1[:-1]); n = int(s1[-1])
    TT = np.concatenate([T[0] for T in Ts]); rest = np.concatenate([T[1] for T in Ts])
    BI = [np.unique(np.append(a + T[2], a)) for a, T in zip(s0, Ts)]
    EI = [np.unique(np.append(a + T[2][1:] - 1, b - 1)) for a, b, T in zip(s0, s1, Ts)]
    EI = [e[e >= a] for a, e in zip(s0, EI)]
    bo = np.cumsum([0] + [len(x) for x in BI]); eo = np.cumsum([0] + [len(x) for x in EI])
    SP, EP, HF, HT, ho = [], [], [], [], [0]
    for (_, s, _), a, T, bi, ei in zip(V, s0, Ts, BI, EI):
        H = hints.get(s) or dict(jumps=[], starts=[], ends=[]); first = a + np.append(T[2], len(T[0])); last = np.maximum(first[1:] - 1, a)
        SP.append(np.where(np.isin(bi, first[H["starts"]] if H["starts"] else []), KNOWN, p["start"]))
        EP.append(np.where(np.isin(ei, last[H["ends"]] if H["ends"] else []), KNOWN, p["end"]))
        to = H["jumps"][:256 - HINT]  # B holds a byte a frame
        HF += [last[i] for i, _ in to]; HT += [first[j] for _, j in to]; ho.append(len(HF))
    A0, Z0 = s0.copy().astype(np.int64), np.asarray(s1 - 1, np.int64)
    for i, ((_, s, _), T) in enumerate(zip(V, Ts)):
        R, _, _ = score(songs, s, 100); on = np.flatnonzero(R.any(1)); at = np.flatnonzero(~T[1])
        if not len(on): continue
        if on[0] >= UNSUNG * 100: A0[i] += at[0]
        if len(R) - on[-1] > UNSUNG * 100: Z0[i] = s0[i] + at[-1]
    q = db < np.percentile(db, 70) - 18; Xu = unit(X); inf = 1e18
    bgc = np.where(q, p["bgq"], np.where(fl > 0.02, p["bgflat"], p["bg"])).astype(np.float32) * red - np.float32(lean * red)
    D = np.full(n, inf, np.float32); B = np.zeros((NT, n), np.uint8)
    G = np.arange(NG + 1) * float(p["skip"]); J = np.zeros((NT, len(V)), np.int32); EX = J.copy()
    EJ = np.zeros((NT, NG), np.int32); GS = np.zeros((NT, NG + 1), np.uint8); SI = np.full(NG + 1, inf)
    grp = np.array([v[0] for v in V]); prm = np.array([float(v[2] != 0) for v in V])
    z = Xu[~q][::37] @ TT[~rest].T; sd = float((z - z.mean(1, keepdims=True)).std())
    for t in range(0, NT, 256):
        C = -(Xu[t:t + 256] @ TT.T) / sd; C -= C[:, ~rest].mean(1, keepdims=True); C[:, rest] = 0.0
        quiet = q[t:t + 256]; C[quiet] = np.where(rest, p["qrest"], 0.0)
        _step(np.asarray(C * red, np.float32), quiet, bgc[t:t + 256], D, B, G, t, J, EJ, SI, EX, GS, s0, s1,
              np.concatenate(BI), bo, np.concatenate(EI), eo, p["tempo"] * red, p["hold"] * red, p["qhold"] * red,
              p["jump"], p["verse"], np.concatenate(SP), np.concatenate(EP), p["skip"], p["keypen"], grp, prm, NG,
              np.array(HF, np.int64), np.array(HT, np.int64), np.array(ho), KNOWN, A0, Z0)
    g, t, st, way, out = NG, NT - 1, -1, [], {}  # the way back, from the last frame; st -1: between songs
    while t >= 0:
        if st < 0:
            while GS[t, g] == 2: g -= 1
            if GS[t, g] == 1: g -= 1; v = EJ[t, g]; st = EX[t, v]; way = []
        else:
            way.append((t, st)); k = B[t, st]
            if k == JUMP: st = J[t, v]
            elif k == VERSE: st = s1[v] - 1
            elif k >= HINT: st = HF[ho[v] + k - HINT]
            elif k == ENTER: out[g] = (v, way[::-1]); st = -1
            else: st -= k
        t -= 1
    if st >= 0: out[g] = (v, way[::-1])  # a song sung from the first frame
    rows = []
    for g, s in enumerate(order):
        if g not in out: rows.append(dict(slug=s, start=None)); continue
        v, way = out[g]; way = np.array(way); tt = way[:, 0] / fps; ss = way[:, 1] - s0[v]; _, quiet_, bb, nums = Ts[v]
        bi = np.maximum(0, np.searchsorted(bb, ss, "right") - 1)
        new = [0] + [i for i in range(1, len(ss)) if bi[i] != bi[i - 1] or ss[i] < ss[i - 1]]
        cost = float(np.mean(1 - np.sum(Xu[way[:, 0]] * TT[way[:, 1]], 1)))
        on = np.flatnonzero(~quiet_[ss]); fs = int(ss[on[0]]) if len(on) else 0
        sang = [round(float(tt[on[0]]), 2), int(bi[on[0]]), round((fs - int(bb[bi[on[0]]])) / 2 / fps, 2), round(float(tt[on[-1]] + 1 / fps), 2), int(bi[on[-1]])] if len(on) else None
        at = held(tt, ss, Ts[v][0], bb, bi, new) if red == 1 else tt[new]
        rows.append(dict(slug=s, sang=sang, key=V[v][2], start=float(tt[0]), end=float(tt[-1] + 1 / fps), cost=round(cost, 3),
                         bars=[[round(float(t), 2), int(nums[bi[i]]), int(bi[i])] for t, i in zip(at, new)]))
    return rows


def held(tt, ss, T, bb, bi, new):
    """When each bar in new starts. A bar line where no new note starts cannot be heard, so it goes
    between the notes round it by the bars' usual lengths, or on from the last note at the song's pace."""
    up = np.flatnonzero(((T[1:] > 0) & (T[:-1] == 0)).any(1)) + 1; at = [float(tt[i]) for i in new]
    d = np.diff(ss); cut = np.append(np.flatnonzero((d < 0) | (d >= JUMP)) + 1, len(ss))  # at each jump, back or on
    for x, i in enumerate(new):
        c = np.searchsorted(cut, i, "right"); p = bb[bi[i]]; beg, end = int(cut[c - 1]) if c else 0, int(cut[c])  # this pass
        if i == beg or (len(up) and np.abs(up - p).min() <= 2): continue
        when = lambda q: float(tt[beg + np.searchsorted(ss[beg:end], q)])
        a, b = up[(up < p) & (up > ss[beg])], up[(up > p) & (up <= ss[end - 1])]
        if not len(a): continue
        a0 = when(a[-1])
        if len(b): at[x] = a0 + (when(b[0]) - a0) * (p - a[-1]) / (b[0] - a[-1])
        else:
            c = a[a <= a[-1] - PACE * 2 * FPS]
            if len(c): at[x] = min(a0 + (a0 - when(c[-1])) * (p - a[-1]) / (a[-1] - c[-1]), float(tt[end - 1]))
    return at


def capped(r, songs, heard, usual, hint=None):
    """A song put on clearly more bars than it has ever been sung with (usual; the score once when
    nobody has) keeps only its best passes, next to each other, when those fit clearly better than
    the ones left out: another song of the concert was under the rest."""
    Xu = unit(heard[0]); B = r["bars"]
    T, rest, bb, _ = template(songs, r["slug"], r["key"], heard[0].shape[1] == 12, hint=hint); usual = usual or len(bb)
    if len(B) <= 1.15 * usual: return r
    be = np.append(bb, len(T)); t = [b[0] for b in B] + [r["end"]]; c = np.full(len(B), np.nan)
    for i, (a, _, j) in enumerate(B):  # each bar's own fit
        f0 = int(a * FPS); f1 = max(f0 + 1, int(t[i + 1] * FPS)); f = np.arange(f0, min(f1, len(Xu)))
        if not len(f): continue
        at = np.clip((be[j] + (f + .5 - f0) / (f1 - f0) * (be[j + 1] - be[j])).astype(int), 0, len(T) - 1); ok = ~rest[at]
        if ok.any(): c[i] = np.mean(1 - np.sum(Xu[f[ok]] * T[at[ok]], 1))
    cut = [0] + [i for i in range(1, len(B)) if B[i][2] != B[i - 1][2] + 1] + [len(B)]; best = None
    for x in range(len(cut) - 1):
        for y in range(x + 1, len(cut)):
            a, b = cut[x], cut[y]
            if not .5 * usual <= b - a <= 1.1 * usual: continue
            if np.isnan(c[a:b]).all(): continue  # nothing but rests: no fit to compare
            z = np.nanmean(c[a:b]) + .25 * max(0, 1 - (b - a) / usual)
            if best is None or z < best[0]: best = (z, a, b)
    if best is None: return r
    _, a, b = best; kept = np.nanmean(c[a:b])
    if (np.nanmean(np.append(c[:a], c[b:])) - kept) / kept < .2: return r
    return dict(r, start=t[a], end=t[b], bars=B[a:b], sang=None)  # its first and last note are of the whole


def between(i, rows, end):
    """The time from the end of the song before to the start of the song after (or the recording's own)."""
    return (max([x["end"] for x in rows[:i] if x["start"] is not None], default=0.0),
            min([x["start"] for x in rows[i + 1:] if x["start"] is not None], default=end))


def only_sung(i, rows, songs, heard, usual, hint=None):
    """A song put on clearly more bars than it has ever been sung with (usual; the score once when nobody
    has) covers something else too: an interval, or a song that is not in the list. It is looked for again
    between its neighbours, making "nothing is sung" cheaper until it keeps to that many bars."""
    r = rows[i]; usual = usual or len(score(songs, r["slug"], FPS)[1])
    if r["start"] is None or len(r["bars"]) <= 1.15 * usual: return r
    a, b = (int(x * FPS) for x in between(i, rows, len(heard[1]) / FPS + .01))
    part = [x[a:b] for x in heard]; h = {r["slug"]: hint} if hint else {}
    for lean in (.02, .04, .06, .08, .1, .12, .15):
        n = decode(songs, [r["slug"]], part, red=COARSE, hints=h, lean=lean)[0]
        if n["start"] is None: break
        n = decode(songs, [r["slug"]], part, [n["key"]], hints=h, lean=lean)[0]
        if n["start"] is None: break
        if .75 * usual <= len(n["bars"]) <= 1.15 * usual:
            move = lambda t: round(t + a / FPS, 2)
            sang = n["sang"] and [move(n["sang"][0]), *n["sang"][1:3], move(n["sang"][3]), n["sang"][4]]
            return dict(n, sang=sang, start=a / FPS + n["start"], end=a / FPS + n["end"], bars=[[move(x[0]), *x[1:]] for x in n["bars"]], lean=lean)
    return r


def off_pitch_giving(r, db):
    """A song put on the quiet pitch-giving starts after the silence that follows it instead."""
    B = r["bars"]
    if len(B) < 6: return r
    w = max(1, int(.5 * FPS)); q = np.convolve(db, np.ones(w) / w, "same"); a = B[0][0]; f = int(a * FPS)
    loud = np.percentile(db[f:int(r["end"] * FPS)], 80); last = int(min(a + 13, B[-3][0]) * FPS)
    silent = [x for x in range(f, last) if q[x] < loud - 24]
    if not silent: return r
    e = next((x for x in range(silent[-1], last + 1) if q[x] > loud - 16), None)
    if e is None or e / FPS - a < 1.5: return r
    if silent[0] > f and np.percentile(q[f:silent[0]], 75) > loud - 13: return r  # that was singing
    e /= FPS; start = e - .15
    i = next((i for i in range(len(B)) if B[i][0] > e + .3), None)  # the bars before it go after the silence
    if not i or i > 4: return r
    one = float(np.median([B[j + 1][0] - B[j][0] for j in range(i, min(i + 5, len(B) - 1))]))
    if (B[i][0] - a) / i < 1.5 * one or (B[i][0] - start) / i < .4 * one: return r
    step = (B[i][0] - start) / i
    return dict(r, start=start, bars=[[round(start + j * step, 2), *B[j][1:]] for j in range(i)] + B[i:])


def unsung(r, songs, db, flat, hint=None, after=0.0, before=1e9):
    """The bars before the choir's first note and after its last (somebody else plays there, or nobody) have
    nothing the model can hear. When sound goes on next to the singing for about as long as they take,
    they are laid over it, each with its usual share; otherwise nobody played them, and they get at most 1 s.
    They never reach into the neighbours' songs (after, before)."""
    B = r["bars"]
    if not r.get("sang") or len(B) < 4: return r
    R, bars, nums = score(songs, r["slug"], 100); on = np.flatnonzero(R.any(1)); first, last = on[0] / 100, (on[-1] + 1) / 100
    at = np.append(bars, len(R) / 100); lead, tail = first, at[-1] - last  # printed s; at: when each bar starts
    a, ia, _, z, iz = r["sang"]; inside = lambda x: int(np.searchsorted(bars, x, "right") - 1)
    if ia != inside(first + .02): lead = 0  # it did not start from the first note, or end on the last
    if iz != inside(last - .02): tail = 0
    if max(lead, tail) < UNSUNG: return r
    if hint:  # the bars' usual lengths, unless the other concerts left these bars unplayed
        use = np.append(0, np.cumsum(hint["bars"])); f, l = np.interp([first, last], at, use)
        if f >= .5 * first and use[-1] - l >= .5 * (at[-1] - last): first, last, at = f, l, use
    pace = [(y[0] - x[0]) / (at[x[2] + 1] - at[x[2]]) for x, y in zip(B[1:], B[2:-1])
            if y[2] == x[2] + 1 and at[y[2]] > at[x[2]] and ia < x[2] < iz] or [1.0]
    w = np.ones(5) / 5; loud = np.percentile(db[int(a * FPS):int(z * FPS)], 70)
    heard = np.flatnonzero((np.convolve(db, w, "same") > loud - 26) & (np.convolve(flat, w, "same") < .03)) / FPS

    def length(gaps, e0):
        """How long those bars took: e0 at the song's pace; gaps: how far from the singing each sounding moment is."""
        e = 0.0
        for g in gaps:
            if g - e > 2: break  # a breath between the playing and the singing is not its end
            e = float(g)
        return min(1.0, e0) if e < .5 * e0 else e0 if e > 1.5 * e0 else e
    n = next(i for i, b in enumerate(B) if b[2] == ia)
    if B[n][0] > a + .3: lead = 0  # off_pitch_giving found that first note to be the pitch-giving
    if lead >= UNSUNG and all(b[2] < ia for b in B[:n]):
        e = length(a - heard[heard <= a][::-1], first * np.median(pace[:8])); e = max(0.0, min(e, a - after))
        head = [[round(float(a - e + e * at[i] / first), 2), int(nums[i]), i] for i in range(ia + 1)]
        if n + 1 == len(B) or head[-1][0] < B[n + 1][0]: B = head + B[n + 1:]
    m = max(i for i, b in enumerate(B) if b[2] == iz); end = r["end"]
    if tail >= UNSUNG and all(b[2] > iz for b in B[m + 1:]):
        rest = at[-1] - last; e = length(heard[heard >= z] - z, rest * np.median(pace[-8:])); e = max(0.0, min(e, before - z)); end = round(float(z + e), 2)
        B = B[:m + 1] + [[round(float(z + e * (at[i] - last) / rest), 2), int(nums[i]), i] for i in range(iz + 1, len(bars))]
    return dict(r, start=B[0][0], end=end, bars=B)


def all_unsung(rows, songs, heard, hints):
    """unsung() for every song. What stands between two songs may be of either, so each may first reach to
    the other's own singing; where both then take the same stretch, each gets half of it."""
    room = [list(between(i, rows, len(heard[1]) / FPS)) for i in range(len(rows))]
    lay = lambda i: unsung(rows[i], songs, *heard[1:], hints.get(rows[i]["slug"]), *room[i])
    on = [i for i, r in enumerate(rows) if r["start"] is not None]; out = [lay(i) if i in on else r for i, r in enumerate(rows)]
    both = [(i, j) for i, j in zip(on, on[1:]) if out[i]["end"] > out[j]["start"]]
    for i, j in both: room[i][1] = room[j][0] = (out[i]["end"] + out[j]["start"]) / 2
    for i in {x for p in both for x in p}: out[i] = lay(i)
    return out


def sung_to(r, db, flat):
    """Where the singing ends: the song's last bar may run on into applause that comes at once, so the
    first moment after it starts that is silent or noise. Before this, align.py stretched the last bars
    over the applause, in most songs of one concert (eeron-omat-taskit#426)."""
    B = [b[0] for b in r["bars"]]; bar = float(np.median(np.diff(B))) if len(B) > 1 else 2.0; a = B[-1]
    loud = np.percentile(db[int(B[0] * FPS):int(a * FPS) + 1], 70); w = np.ones(3) / 3
    i = int((a + .5 * min(bar, 2)) * FPS); last = min(len(db) - 1, int(min(max(r["end"], a + 1), a + max(6, 4 * bar)) * FPS))
    over = (np.convolve(db, w, "same") < loud - 30) | (np.convolve(flat, w, "same") > .04)
    return round(next((f for f in range(i, last) if over[f]), last) / FPS, 2)


def sung_order(bars, points, gap=GAP):
    """align.py's --form for a row's bars, named as align.py in_form does: by the number the site shows,
    or on a score with its own repeats by the bar's place in play order (its play_bars). A step of up to gap bars is one run."""
    starts, play, names = [], [], []
    for i, (s, m, b) in enumerate(points):
        if i == 0 or points[i - 1][1] != m or b < points[i - 1][2]:
            if starts and starts[-1] >= s: starts.pop()
            starts.append(s)
        if b == 0.0: names.append(m); play.append(len(starts) - 1)
    if len(set(names)) < len(names): names = play
    runs = []
    for _, _, i in bars:
        if runs and 0 < i - runs[-1][1] <= gap: runs[-1][1] = i
        else: runs.append([i, i])
    return ",".join(f"{names[lo] + 1}-{names[hi] + 1}" for lo, hi in runs)


def place(songs, order, heard, usual, hints={}):
    """decode() twice, the first time coarsely for the keys, the late rules, and each song's sung_to and form."""
    for s in {s for s in order if hints.get(s)}:
        if len(hints[s]["bars"]) != (n := len(score(songs, s, FPS)[1])):  # made from another version of the score
            print(f"{s}: its hint has {len(hints[s]['bars'])} bars and the score {n}; left out", file=sys.stderr); hints = {**hints, s: None}
    keys = [r.get("key", 0) for r in decode(songs, order, heard, red=COARSE, hints=hints)]
    rows = [r if r["start"] is None else capped(r, songs, heard, usual.get(r["slug"]), hints.get(r["slug"]))
            for r in decode(songs, order, heard, keys, hints=hints)]
    for i, r in enumerate(rows): rows[i] = only_sung(i, rows, songs, heard, usual.get(r["slug"]), hints.get(r["slug"]))
    rows = [r if r["start"] is None else off_pitch_giving(r, heard[1]) for r in rows]
    rows = all_unsung(rows, songs, heard, hints)
    form = lambda r: sung_order(r["bars"], json.load(open(f"{songs}/{r['slug']}/timing.json"))["points"])
    return [r if r["start"] is None else dict(r, sung_to=sung_to(r, *heard[1:]), form=form(r)) for r in rows]


def main(job, out):
    j = json.load(open(job)); y = ear.audio(j["audio"]); chroma, db, fl = ear.sound(y); got = [{} for _ in j["orders"]]
    for name in ("trained", "untrained", "rules"):
        X = chroma if name == "rules" else ear.notes(j["weights"][name], y); n = min(len(X), len(db))
        for order, g in zip(j["orders"], got):
            g[name] = place(j["songs"], order, (X[:n], db[:n], fl[:n]), j["usual"], j["hints"])
            if name in j.get("fine", []): g[name] = [fine.added(j["songs"], r, y) for r in g[name]]
        print(name, "done", flush=True)
    with open(out + ".part", "w") as f: json.dump(got, f)
    os.replace(out + ".part", out)


if __name__ == "__main__":
    main(*sys.argv[1:3])
