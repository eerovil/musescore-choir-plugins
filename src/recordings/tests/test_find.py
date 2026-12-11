"""find.py on a made-up recording. It needs src/recordings/requirements.txt (docs/recording-to-score.md) and is skipped without it."""
import json, os, shlex, shutil, subprocess, sys
import pytest
np = pytest.importorskip("numpy")
for m in ("numba", "pretty_midi", "torch", "nnAudio", "librosa", "soundfile"): pytest.importorskip(m)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ear, find
import pretty_midi, soundfile

TUNES = {"one": [48, 52, 55, 60, 57, 53], "two": [50, 57, 62, 54, 59, 45]}  # a note a bar, 3/4


def midi(path, notes, beat=.7):
    pm = pretty_midi.PrettyMIDI(initial_tempo=60 / beat); part = pretty_midi.Instrument(52); pm.instruments.append(part)
    pm.time_signature_changes.append(pretty_midi.TimeSignature(3, 4, 0))
    for i, p in enumerate(notes): part.notes += [pretty_midi.Note(90, q, 3 * beat * i, 3 * beat * (i + 1)) for q in (p, p + 7)]
    pm.write(str(path))


def sing(notes, bar):
    """Each note and the fifth above it with a voice's overtones, bar seconds each."""
    t = np.arange(int(bar * ear.SR)) / ear.SR; env = np.minimum(1, np.minimum(t, bar - t) / .04)
    tone = lambda p: sum(np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * h * t) / h for h in range(1, 7))
    return np.concatenate([.08 * env * (tone(p) + tone(p + 7)) for p in notes])


@pytest.fixture
def concert(tmp_path):
    if not shutil.which("ffmpeg"): pytest.skip("no ffmpeg")
    quiet = lambda s: np.random.default_rng(0).normal(0, 1e-5, int(s * ear.SR))
    for name, notes in TUNES.items(): midi(tmp_path / f"{name}.mid", notes)
    y = np.concatenate([quiet(6), sing(TUNES["one"], 2.5), quiet(5), sing(TUNES["two"], 3.0), quiet(6)])  # both slower than written
    soundfile.write(str(tmp_path / "c.wav"), y, ear.SR)
    return tmp_path


@pytest.mark.parametrize("ears", [[], ["--ear", "rules"]])
def test_two_songs_are_found_with_their_bars_from_midi_files_alone(concert, capsys, ears):
    find.main([str(concert / "c.wav"), str(concert / "one.mid"), str(concert / "two.mid"), "--out", str(concert / "out"), *ears])
    one, two = json.load(open(concert / "out/places.json"))
    for r, name, start, bar in ((one, "01-one", 6, 2.5), (two, "02-two", 26, 3.0)):
        assert r["slug"] == name and r["key"] == 0 and r["form"] == "1-6" and [b[2] for b in r["bars"]] == list(range(6))
        assert all(abs(b[0] - start - bar * i) < .5 for i, b in enumerate(r["bars"])) and abs(r["sung_to"] - start - 6 * bar) < 1
    said = capsys.readouterr().out.splitlines(); assert said[0].startswith("01-one: ") and len(said) == 4
    subprocess.run(shlex.split(said[3]), check=True)  # the printed command runs as it is
    cut = json.load(open(concert / "out/cuts/02-two/timing.json")); assert cut["check"]["form"] == "1-6" and cut["song_prefix"] == "SONGS-PREFIX"
    assert sorted(os.listdir(concert / "out/songs/01-one")) == ["bars.json"] * (not ears) + ["score.mid", "timing.json"]  # what align.py reads
    assert ("given" in two) == ("--bars" in said[3]) == cut["check"].get("given_bars", False) == (not ears)
    if not ears:  # the written bar lines are the given ones, 0.2 s early
        given = [t for _, t in two["given"]["bars"]]; assert all(abs(t - 26 - 3 * i) < .15 for i, t in enumerate(given)) and abs(two["given"]["end"] - 44) < .3
        start = float(shlex.split(said[3])[shlex.split(said[3]).index("--start") + 1])
        assert [p[0] + start + .2 for p in cut["points"] if p[2] == 0.0] == pytest.approx(given, abs=.1)  # the first one waits for the silence before it to end


def test_a_folder_keeps_its_own_bars_and_a_missing_score_stops_the_run(tmp_path):
    d = tmp_path / "song"; d.mkdir(); midi(d / "score.mid", TUNES["one"]); (d / "timing.json").write_text('{"own": 1}')
    assert find.collect([str(d)], str(tmp_path / "to")) == ["01-song"] and (tmp_path / "to/01-song/timing.json").read_text() == '{"own": 1}'
    assert find.bars_of(str(d / "score.mid"))["points"] == [[pytest.approx(2.1 * i, abs=.01), i, 0.0] for i in range(6)]
    with pytest.raises(SystemExit, match="no such file"): find.collect([str(tmp_path / "gone.mid")], str(tmp_path / "to"))


def test_a_folder_without_its_timing_stops_the_run_before_anything_is_copied(tmp_path):
    """Half fetched from the site: bars counted from the MIDI would pass for the site's own."""
    midi(tmp_path / "one.mid", TUNES["one"]); d = tmp_path / "two"; d.mkdir(); midi(d / "score.mid", TUNES["two"])
    with pytest.raises(SystemExit, match="two/timing.json: no such file"): find.collect([str(tmp_path / "one.mid"), str(d)], str(tmp_path / "to"))
    assert not (tmp_path / "to").exists()


@pytest.mark.parametrize("second, sound", [("gone.mid", None), ("two.mid", RuntimeError("no sound"))])
def test_a_failed_rerun_leaves_no_earlier_places_beside_other_scores(tmp_path, monkeypatch, second, sound):
    out = tmp_path / "out"; out.mkdir(); (out / "places.json").write_text("[]"); (tmp_path / "c.wav").write_text("")
    for name, notes in TUNES.items(): midi(tmp_path / f"{name}.mid", notes)
    def broken(path): raise sound
    monkeypatch.setattr(find.ear, "audio", broken)
    with pytest.raises((SystemExit, RuntimeError)): find.main([str(tmp_path / "c.wav"), str(tmp_path / "one.mid"), str(tmp_path / second), "--out", str(out)])
    assert not (out / "places.json").exists() and (out / "songs").exists() == bool(sound)


def test_the_answer_is_never_written_inside_the_public_repository(tmp_path):
    inside = os.path.join(find.HERE, "found"); top = os.path.dirname(os.path.dirname(find.HERE)); (tmp_path / "link").symlink_to(find.HERE)
    for out in (inside, top, str(tmp_path / "link" / "found")):
        with pytest.raises(SystemExit, match="outside"): find.main([str(tmp_path / "c.wav"), str(tmp_path / "one.mid"), "--out", out])
    assert not os.path.exists(inside)


def test_bars_of_a_midi_file_follow_a_time_signature_in_eighths(tmp_path):
    pm = pretty_midi.PrettyMIDI(initial_tempo=120); part = pretty_midi.Instrument(52); pm.instruments.append(part)
    pm.time_signature_changes.append(pretty_midi.TimeSignature(6, 8, 0)); part.notes.append(pretty_midi.Note(90, 60, 0, 6)); pm.write(str(tmp_path / "a.mid"))
    assert [p[0] for p in find.bars_of(str(tmp_path / "a.mid"))["points"]] == pytest.approx([0, 1.5, 3, 4.5], abs=.01)
