"""Line a song's concert recordings up again with a new version whose bars differ (#532).

Each recording's published cut (its audio.mp3 on the site) is lined up as it is: find.py gives the
sung bar order and the finer bar times, then align.py --published-cut writes the new timing.json.
The audio is never cut or encoded again, so the timing is for the very bytes the site serves.

Every line-up is kept under the run's folder, in a folder named by everything it was made from
(``key``): a person listens to its check.wav there, and a later run reuses that folder as it is,
so what was listened to is what goes up. A line-up that failed is never reused.

A recording passes when its line-up has no ``ASK:`` line. find.py's doubt (a cost of DOUBTFUL or
more) and a sung order other than the new score's own play order are ``ASK:`` lines too: the
order find.py guesses is only taken without a listen when it is the score's.
"""
import hashlib
import json
import os
import shutil
import subprocess
from typing import Dict, List, Optional, Sequence

from src.recordings import private
from src.song_app import publish, switch

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "src", "recordings")
PLACEHOLDER = "songs/new-version/"   # the real prefix goes in when the version is uploaded
DOUBTFUL = 0.48                      # find.py's: every wrong place cost at least this
TIMEOUT = 1800                       # seconds for one find.py or align.py
FILES = ("audio.mp3", "timing.json")
TYPES = {"audio.mp3": "audio/mpeg", "timing.json": "application/json"}


in_repository = private.in_repository     # the choir's files never go in a copy of this public repository


def sha_file(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as f:
            return sha(f.read())
    except FileNotFoundError:
        return None


def tools() -> str:
    """What the line-up tools are: their code, models and this module's limits. Another version
    of any of them makes a line-up anew, so a yes is never to an older tool's result."""
    h = hashlib.sha256(json.dumps([DOUBTFUL, TIMEOUT]).encode())
    for name in sorted(os.listdir(TOOLS)):
        if name.endswith((".py", ".pth")):
            with open(os.path.join(TOOLS, name), "rb") as f:
                h.update(name.encode() + b"\0" + hashlib.sha256(f.read()).digest())
    return h.hexdigest()


class Failed(publish.PublishError):
    """The line-up did not finish: no timing to listen to, and no --asked takes it."""


def python() -> str:
    """The recording tools' own environment (docs/recording-to-score.md)."""
    return os.environ.get("RECORDINGS_PYTHON") or os.path.expanduser("~/.venvs/recordings/bin/python")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_of(buffers: Sequence[bytes]) -> str:
    """The hash that names a cut's folder on the site, as stemmanauhat-cf's publish-recording.mjs
    contentOf: each file's sha256, in order, hashed again."""
    h = hashlib.sha256()
    for b in buffers:
        h.update(hashlib.sha256(b).digest())
    return h.hexdigest()[:12]


def straight(points: List) -> str:
    """The new score's own play order, as find.py names a sung order (place.sung_order): by the
    number the site shows, or on a score with its own repeats by the bar's place in play order."""
    starts, play, names = [], [], []
    for i, (s, m, b) in enumerate(points):
        if i == 0 or points[i - 1][1] != m or b < points[i - 1][2]:
            if starts and starts[-1] >= s:
                starts.pop()
            starts.append(s)
        if b == 0.0:
            names.append(m)
            play.append(len(starts) - 1)
    if len(set(names)) < len(names):
        names = play
    return f"{names[0] + 1}-{names[-1] + 1}"


def run_tool(args: List[str], log_path: str) -> None:
    """One tool of src/recordings, its output kept in log_path. Raises Failed when it does not end well."""
    try:
        with open(log_path, "w", encoding="utf-8") as log:
            done = subprocess.run([python(), "-I", *args], stdout=log, stderr=subprocess.STDOUT,
                                  timeout=TIMEOUT, cwd=os.path.dirname(log_path))
    except subprocess.TimeoutExpired:
        raise Failed(f"{os.path.basename(args[0])} took over {TIMEOUT} s")
    except OSError as e:
        raise Failed(f"{os.path.basename(args[0])} did not start: {e}")
    if done.returncode:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            tail = f.read().strip().splitlines()[-1:] or ["no output"]
        raise Failed(f"{os.path.basename(args[0])} failed: {tail[0]}")


def line_up(client, recording: Dict, bundle: str, made_from: str, out: str, form: Optional[str] = None) -> Dict:
    """Line one recording (a row of switch.read_recordings) up with the new bundle (a folder with its
    score.mid and timing.json). `made_from` names the frozen score and settings, `form` is a sung
    order given by hand. Gives {key, folder, asks, timing}: asks are the ASK: lines; raises Failed."""
    if in_repository(os.path.join(out, "lineups")):
        raise Failed(f"{out} is inside this repository, which is public: line-ups go outside it")
    audio = client.get(recording["prefix"] + "audio.mp3")
    old = json.loads(client.get(recording["prefix"] + "timing.json"))
    check = old.get("check") or {}
    t = check.get("transpose")
    keys = sorted({(t + d + 6) % 12 - 6 for d in (-1, 0, 1)}) if isinstance(t, int) else None
    sung = check.get("sung") if isinstance(check.get("sung"), list) and len(check["sung"]) == 2 else None
    with open(os.path.join(bundle, "score.mid"), "rb") as f:
        midi = f.read()
    with open(os.path.join(bundle, "timing.json"), "rb") as f:
        score_timing = f.read()
    key = sha(json.dumps([switch.cut(recording), sha(audio), made_from, sha(midi), sha(score_timing),
                          form, keys, sung, tools()], sort_keys=True).encode())[:16]
    folder = os.path.join(out, "lineups", recording["choir"], recording["id"], key)
    if in_repository(folder):    # checked where it is written: a link under the run's folder may lead into a copy
        raise Failed(f"{folder} is inside this repository, which is public: line-ups go outside it")
    private.private_folder(os.path.join(out, "lineups"))       # the choir's audio: its owner's eyes only
    done = os.path.join(folder, "done.json")
    if os.path.isfile(done):
        with open(done, encoding="utf-8") as f:
            kept = json.load(f)
        cut = os.path.join(folder, "cut")
        # reused only as it was listened to: the published audio, its timing and the check to hear
        if (kept.get("audio") == sha(audio) == sha_file(os.path.join(cut, "audio.mp3"))
                and kept.get("timing") == sha_file(os.path.join(cut, "timing.json"))
                and os.path.isfile(os.path.join(cut, "check.wav"))):
            return kept
    if os.path.isdir(folder):
        shutil.rmtree(folder)          # an earlier try that did not finish, or one changed since
    os.makedirs(os.path.join(folder, "song"))
    source = os.path.join(folder, "published.mp3")
    with open(source, "wb") as f:
        f.write(audio)
    with open(os.path.join(folder, "song", "score.mid"), "wb") as f:
        f.write(midi)
    with open(os.path.join(folder, "song", "timing.json"), "wb") as f:
        f.write(score_timing)

    asks: List[str] = []
    bars = None
    if form is None:
        run_tool([os.path.join(TOOLS, "find.py"), source, os.path.join(folder, "song"), "--out",
                  os.path.join(folder, "found")], os.path.join(folder, "find.log"))
        with open(os.path.join(folder, "found", "places.json"), encoding="utf-8") as f:
            place, = json.load(f)
        if place["start"] is None:
            raise Failed("find.py did not find the song in the recording")
        form = place["form"]
        if place["cost"] >= DOUBTFUL:
            asks.append(f"ASK: find.py placed the song with cost {place['cost']} ({DOUBTFUL} or more is doubtful): "
                        "is the sung order right?")
        own = straight(json.loads(score_timing)["points"])
        if form != own:
            asks.append(f"ASK: the recording sings bars {form}; the new score plays {own}. Is that how it is sung?")
        given = os.path.join(folder, "found", "songs", os.listdir(os.path.join(folder, "found", "songs"))[0],
                             "bars.json")
        bars = given if os.path.isfile(given) else None
    cut = os.path.join(folder, "cut")
    run_tool([os.path.join(TOOLS, "align.py"), "--concert", source, "--published-cut", "--form", form,
              *(["--bars", bars] if bars else []), *([f"--keys={','.join(map(str, keys))}"] if keys else []),
              *(["--sung-from", str(sung[0]), "--sung-to", str(sung[1])] if sung else []),
              "--song", os.path.join(folder, "song"), "--song-prefix", PLACEHOLDER, "--out", cut],
             os.path.join(folder, "align.log"))
    timing_path = os.path.join(cut, "timing.json")
    if not (os.path.isfile(timing_path) and os.path.isfile(os.path.join(cut, "audio.mp3"))):
        raise Failed("align.py wrote no timing.json")
    with open(timing_path, "rb") as f:
        timing = f.read()
    with open(os.path.join(cut, "audio.mp3"), "rb") as f:
        if f.read() != audio:
            raise Failed("align.py's audio.mp3 is not the published file")
    asks += [line for line in json.loads(timing)["check"]["said"] if str(line).startswith("ASK:")]
    result = {"key": key, "folder": folder, "form": form, "asks": asks, "timing": sha(timing), "audio": sha(audio)}
    with open(done + ".part", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    os.replace(done + ".part", done)
    return result


def upload(client, recording: Dict, result: Dict, song_prefix: str, slug: str) -> Dict:
    """Put a passed line-up on the site for the version at song_prefix, in a folder of its own named by
    its content as publish-recording.mjs names it, and read each file back whole. Gives the cut's {prefix,
    content, duration}. Nothing is deleted, and no row changes here."""
    cut = os.path.join(result["folder"], "cut")
    with open(os.path.join(cut, "timing.json"), "rb") as f:
        raw = f.read()
    if sha(raw) != result["timing"]:
        raise Failed(f"{cut}/timing.json is not the one lined up")
    with open(os.path.join(cut, "audio.mp3"), "rb") as f:
        audio = f.read()
    if sha(audio) != result.get("audio"):
        raise Failed(f"{cut}/audio.mp3 is not the one lined up")
    timing = json.loads(raw)
    timing["song_prefix"] = song_prefix
    buffers = [audio, json.dumps(timing).encode()]
    content = content_of(buffers)
    prefix = f"recordings/{recording['choir']}/{slug}/{recording['id']}/{content}/"
    for name, data in zip(FILES, buffers):
        client.put(prefix + name, data, TYPES[name])
    bad = [n for n, b in zip(FILES, buffers) if client.get(prefix + n) != b]
    if bad:
        raise Failed(f"not on the site as written: {prefix}{', '.join(bad)}")
    return {"prefix": prefix, "content": content, "duration": round(float(timing["duration"]), 3)}
