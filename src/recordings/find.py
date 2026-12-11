"""find.py <recording> <score> [<score> ...] --out <folder>: when does the choir sing what?

  python src/recordings/find.py ~/recordings/concert/concert.m4a ~/recordings/concert/first.mid ... --out ~/recordings/concert/found

The recording, the scores and <folder> are the choir's data: keep them outside this repository (it is public).

Finds each song in the recording, and when each of its bars is sung. A score is a folder with
score.mid and timing.json, as song-app publishes it, or just a MIDI file, whose bars then come from its
time signatures. Give the songs in the order sung: every song the choir sings, so that none is
stretched over another. One song in a recording of its own works too.

Writes <folder>/places.json, a row for each song: start, end and sung_to in seconds (where its last bar
ends and where the singing does), key (semitones from the printed one), form (the bars in the order sung),
cost (0.48 or more: doubtful, perhaps another song or nobody sang it) and bars, each [second, the bar's number
in timing.json, its place in playing order], both counted from 0. start is null when the song got no place.
given has each bar's time to about a tenth of a second, and its chords' (fine.py; not with --ear rules), also in <folder>/songs/<song>/bars.json.
<folder>/songs/ keeps the scores. Under each song stands the align.py command that cuts it out, checks the line-up and writes
the timing.json the player reads, with those times.

Needs requirements.txt and ffmpeg. docs/recording-to-score.md says how well it works and what it can't do."""
import argparse, json, math, os, shlex, shutil, sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import pretty_midi
import ear, fine, place

DOUBTFUL = 0.48  # every place heard to be the wrong song cost at least this; so did about 1 right one in 8
LEAD_IN, TAIL = 1.0, 1.5  # s kept before the start and after the singing's end when the song is cut out


def bars_of(midi):
    """A timing.json for a MIDI file: where its time signatures (4/4 without one) put the bar lines. Each bar has its quarters and
    its end, as Publish writes them: align.py lays the times inside a bar out on them."""
    pm = pretty_midi.PrettyMIDI(midi); end = pm.get_end_time(); at = [float(t) for t in pm.get_downbeats() if t < end - .05]
    if not at: sys.exit(f"{midi}: no notes")
    quarters = lambda t: pm.time_to_tick(t) / pm.resolution; points = []
    for i, (t, z) in enumerate(zip(at, at[1:] + [end])):
        q, long = quarters(t), quarters(z) - quarters(t)
        points += [[t, i, 0.0], *([float(pm.tick_to_time(round((q + b) * pm.resolution))), i, float(b)] for b in range(1, math.ceil(long - .01))), [z, i, round(long, 4)]]
    return dict(version=1, measures=len(at), duration=end, points=points)


def collect(scores, to):
    """The scores as <to>/<name>/score.mid and timing.json; the names, in order. Nothing is copied unless every file is there:
    a folder without its timing.json is half fetched, and bars counted from its MIDI could be others than the site's."""
    names = []
    for path in scores:
        for f in [os.path.join(path, x) for x in ("score.mid", "timing.json")] if os.path.isdir(path) else [path]:
            if not os.path.isfile(f): sys.exit(f"{f}: no such file")
    for path in scores:
        inside = os.path.isdir(path); midi = os.path.join(path, "score.mid") if inside else path
        name = os.path.basename(os.path.abspath(path)); name = f"{len(names) + 1:02d}-{name if inside else os.path.splitext(name)[0]}"
        d = os.path.join(to, name); os.makedirs(d, exist_ok=True); shutil.copy(midi, os.path.join(d, "score.mid")); names.append(name)
        if inside: shutil.copy(os.path.join(path, "timing.json"), d)
        else:
            with open(os.path.join(d, "timing.json"), "w") as f: json.dump(bars_of(midi), f)
    return names


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recording"); ap.add_argument("score", nargs="+"); ap.add_argument("--out", required=True)
    ap.add_argument("--ear", default=os.path.join(HERE, "choir.pth"),
                    help="the weight file to listen with (default: choir.pth, trained on a male choir; the bars are then placed with choir-bars.pth); "
                         "'rules' listens without a network")
    a = ap.parse_args(argv)
    if (os.path.realpath(a.out) + os.sep).startswith(os.path.dirname(os.path.dirname(HERE)) + os.sep):
        sys.exit("--out is inside this repository, which is public: give a folder outside it")
    places = os.path.join(a.out, "places.json")
    if os.path.exists(places): os.remove(places)  # an earlier run's: if this one fails, its places would stand beside new scores
    for f in [a.recording] + [a.ear] * (a.ear != "rules"):
        if not os.path.isfile(f): sys.exit(f"{f}: no such file")
    songs = os.path.join(a.out, "songs"); names = collect(a.score, songs)
    y = ear.audio(a.recording); chroma, db, flat = ear.sound(y)
    X = chroma if a.ear == "rules" else ear.notes(a.ear, y); n = min(len(X), len(db))
    rows = place.place(songs, names, (X[:n], db[:n], flat[:n]), {})
    if a.ear != "rules": rows = [fine.added(songs, r, y) for r in rows]
    with open(places + ".part", "w") as f: json.dump(rows, f, indent=1)
    os.replace(places + ".part", places)
    for r in rows:
        if r["start"] is None: print(f"{r['slug']}: not found"); continue
        given = os.path.join(songs, r["slug"], "bars.json"); start, end = round(max(0, r["start"] - LEAD_IN), 1), round(r["sung_to"] + TAIL, 1)
        if r.get("given"):
            with open(given, "w") as f: json.dump(r["given"], f)
        print(f"{r['slug']}: {r['start']:.1f}-{r['end']:.1f} s, key {r['key']:+d}, bars {r['form']}, cost {r['cost']}"
              + (" -- doubtful: listen to it" if r["cost"] >= DOUBTFUL else "")
              + (" -- its bars could not be timed: align.py's own" if r.get("given") == {} else "")
              + "\n  " + shlex.join([sys.executable, os.path.join(HERE, "align.py"), "--concert", a.recording,
                                     "--start", str(start), "--end", str(end), "--form", r["form"],
                                     *(["--bars", given] if r.get("given") else []),
                                     "--song", os.path.join(songs, r["slug"]), "--song-prefix", "SONGS-PREFIX", "--out", os.path.join(a.out, "cuts", r["slug"])]))


if __name__ == "__main__":
    main()
