"""add_verses.py from the site's old version to the new one and back (#530). MuseScore and the
singer are stood in for; the site is publish's own fake, with D1 as a real SQLite."""
import json
import shutil
import os
import unicodedata

import pytest

from src.score_export.tests.test_verses import TWICE, clock, music
from src.score_export import compare
from src.sing_song import add_verses, main as sing_song, reline
from src.song_app import publish, state, switch
from src.song_app.tests.test_publish import CONFIG
from src.song_app.tests.test_switch import Site

PARTS = [{"name": "T1", "file": "parts/1-T1.mp3", "sung": True, "voice": "REMY"}]
ONCE, THRICE = clock(0, 1, 2), clock(0, 1, 0, 1, 0, 1, 2)
OLD = "songs/jm/laulu/20260101T000000Z/"


def score(lines):
    bar = "<Measure><voice><Chord>" + "".join(
        f"<Lyrics><no>{n}</no><text>la</text></Lyrics>" for n in range(lines)) + "</Chord></voice></Measure>"
    one = "<Measure><voice><Chord><Lyrics><text>la</text></Lyrics></Chord></voice></Measure>"
    return (f"<museScore><Score><Part><Staff id='1'/><trackName>T1</trackName></Part><Staff id='1'>"
            f"{bar}{bar}{one}</Staff></Score></museScore>")


class World:
    """One song, sung, on the jm list with one concert recording that sings two verses."""

    def __init__(self, tmp_path, monkeypatch):
        self.site, self.sung = Site(), 0
        self.new = {"xml": music(words=2), "timing": TWICE}
        self.live("jm", OLD)
        self.recording("kevat", TWICE)
        songs = tmp_path / "songs"
        (songs / "laulu").mkdir(parents=True)
        self.cleaned = songs / "laulu" / "c.mscx"
        self.cleaned.write_text(score(2))
        (songs / "laulu" / "language.json").write_text('{"language": "fi"}')
        (songs / "laulu" / ".song.json").write_text(json.dumps(
            {"slug": "laulu", "name": "Laulu", "cleaned": "c.mscx",
             "publish": {"sites": {"jm": {"choir": "jm", "prefix": OLD, "version": "old", "note": "first"}}}}))
        monkeypatch.setattr(state, "SONGS_DIR", str(songs))
        monkeypatch.setattr(sing_song, "site_client", lambda: publish.Cloudflare(CONFIG, self.site))
        monkeypatch.setattr(sing_song, "find_singer", lambda: ("python", "ufr"))
        monkeypatch.setattr(sing_song, "bundle_from", self.build)
        monkeypatch.setattr(sing_song, "sing_bundle", self.sing)

    def live(self, choir, prefix, xml=None, timing=ONCE):
        self.site.song(choir, prefix)
        self.site.db.execute("UPDATE songs SET parts = ? WHERE choir = ?", [json.dumps(PARTS), choir])
        self.site.db.commit()
        for name, data in (("score.musicxml", xml or music()), ("timing.json", json.dumps(timing).encode()),
                           ("score.mid", b"midi"), ("parts/1-T1.mp3", b"old voice"),
                           ("manifest.json", json.dumps({"version": "old", "parts": PARTS}).encode())):
            self.site.objects[prefix + name] = data

    def recording(self, id, timing, content="aa", song_prefix=OLD):
        self.site.recording("jm", id, song_prefix, content)
        self.site.objects[f"recordings/jm/laulu/{id}/{content}/timing.json"] = json.dumps(timing).encode()

    def build(self, cleaned, data, slug, title, out, folded, names, staff_groups):
        with open(os.path.join(out, "score.musicxml"), "wb") as f:
            f.write(self.new["xml"])
        with open(os.path.join(out, "timing.json"), "w") as f:
            json.dump(self.new["timing"], f)
        with open(os.path.join(out, "score.mid"), "wb") as f:
            f.write(b"midi")
        return {"slug": slug, "title": title, "parts": [{"name": n} for n in names],
                "duration": self.new["timing"]["duration"]}, None

    def sing(self, a, run_record, manifest, cleaned, out, work, voices, lang, groups, pronounce):
        self.sung += 1
        self.pronounce = pronounce
        self.read = {p: open(p).read() for p in pronounce.get("CHOIR_WORDS", "").split(os.pathsep) if p}
        assert voices == [sing_song.LOW] and lang == "fi"
        os.makedirs(os.path.join(out, "parts"), exist_ok=True)
        with open(os.path.join(out, "parts", "1-T1.mp3"), "wb") as f:
            f.write(b"new voice")
        manifest["sung"] = True
        for part, (_, credit) in zip(manifest["parts"], voices):
            part["voice"] = credit

    @property
    def out(self):
        return add_verses.out_folder("laulu")

    def run(self, *args):
        add_verses.main(["laulu", *args])

    def stops(self, *args):
        before = self.site.prefixes(), self.site.lined_up()
        with pytest.raises(SystemExit) as caught:
            self.run(*args)
        assert (self.site.prefixes(), self.site.lined_up()) == before
        return caught.value.code

    def record(self, choir="jm"):
        return publish.records(state.load("laulu").data["publish"]).get(choir)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def test_the_song_is_sung_again_and_its_recording_follows_it(world):
    world.run()
    live = world.site.prefixes()["jm"]
    assert live != OLD and world.site.lined_up() == {"jm/kevat": live}
    assert world.site.objects[live + "parts/1-T1.mp3"] == b"new voice"
    parts, title, composer = world.site.db.execute("SELECT parts, title, composer FROM songs").fetchone()
    assert (json.loads(parts), title, composer) == (PARTS, "Laulu", "C")
    assert world.record()["prefix"] == live and world.record()["language"] == "fi"


def test_a_dry_run_says_what_would_change_and_changes_nothing(world, capsys):
    objects = dict(world.site.objects)
    world.run("--dry-run")
    assert world.site.prefixes() == {"jm": OLD} and world.site.objects == objects and world.sung == 0
    assert world.record()["note"] == "first"
    said = capsys.readouterr().out
    assert "times played 1: bars 3; times played 2: bars 1-2" in said and "jm: kevat" in said


def test_a_second_run_of_the_same_score_has_nothing_to_do(world, capsys):
    world.run()
    live = world.site.prefixes()
    world.run()
    assert world.site.prefixes() == live and world.sung == 1 and "nothing to do" in capsys.readouterr().out


@pytest.mark.parametrize("new, lines, said", [
    ({"timing": clock(0, 1, 0, 1, 2, seconds=2.2)}, 2, "another tempo"),
    ({}, 3, "words on lines 1, 2, 3, but played 2 times"),
])
@pytest.mark.parametrize("flags", [(), ("--new-bars",)])
def test_a_score_that_does_not_fit_is_refused_before_singing(world, new, lines, said, flags):
    world.new.update(new)
    world.cleaned.write_text(score(lines))
    assert said in world.stops(*flags) and world.sung == 0


def test_other_notes_in_the_same_bars_are_asked_about_with_each_recording(world, capsys):
    world.new["xml"] = music("CDF", words=2)
    assert world.stops() == add_verses.EXIT_ASK and world.sung == 0
    said = capsys.readouterr().out
    assert "ASK: jm, the notes: T1, bars 3: other notes" in said
    assert "ASK: jm, kevat: the notes changed. Does it still sing with the score?" in said
    world.run("--asked")
    assert world.site.lined_up() == {"jm/kevat": world.site.prefixes()["jm"]}


def test_a_recording_that_sings_fewer_verses_is_asked_about_first(world, capsys):
    world.recording("kevat", ONCE)
    assert world.stops("--asked") == add_verses.EXIT_ASK      # --asked alone is no yes to what nobody saw
    assert world.sung == 0 and "ASK: jm, kevat: sings bars 1-2 fewer times" in capsys.readouterr().out
    world.recording("syksy", ONCE)
    assert world.stops("--asked") == add_verses.EXIT_ASK      # one more than was shown
    world.run("--asked")
    live = world.site.prefixes()["jm"]
    assert world.site.lined_up() == {"jm/kevat": live, "jm/syksy": live}


def test_a_recording_added_while_singing_comes_along_without_singing_again(world):
    added = []

    def add():
        if not added:
            added.append(1)
            world.recording("syksy", TWICE)
    world.site.before = add
    world.run()
    live = world.site.prefixes()["jm"]
    assert world.site.lined_up() == {"jm/kevat": live, "jm/syksy": live} and world.sung == 1


def test_a_publish_while_singing_stops_the_switch(world):
    world.site.before = lambda: world.site.song("jm", "songs/jm/laulu/elsewhere/")
    with pytest.raises(SystemExit, match="meanwhile"):
        world.run()
    assert world.site.prefixes() == {"jm": "songs/jm/laulu/elsewhere/"}
    assert world.site.lined_up() == {"jm/kevat": OLD} and world.record()["note"] == "first"


def test_a_run_killed_right_after_the_switch_is_finished_by_the_next_one(world, monkeypatch):
    def killed(op, choirs):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(add_verses, "keep_records", killed)
        with pytest.raises(KeyboardInterrupt):
            world.run()
    live = world.site.prefixes()["jm"]
    assert world.record()["prefix"] == OLD
    world.run()
    assert world.record()["prefix"] == live == world.site.prefixes()["jm"] and world.sung == 1


def test_back_brings_the_earlier_version_and_its_recordings(world):
    world.recording("kevat", THRICE)
    world.stops()
    world.run("--asked")
    world.run("--back")                                       # what came along needs no second yes
    live = world.site.prefixes()["jm"]
    assert live != OLD and world.site.objects[live + "parts/1-T1.mp3"] == b"old voice"
    assert world.site.lined_up() == {"jm/kevat": live}
    duration, = world.site.db.execute("SELECT duration FROM songs").fetchone()
    assert duration == 10 and (world.record()["note"], world.record()["prefix"]) == ("first", live)
    assert "already back" in world.stops("--back")
    assert world.stops("--asked", "--resume") == add_verses.EXIT_ASK   # the yes was to another live version
    world.run("--asked", "--resume")                          # and the new verses can come again
    assert world.site.objects[world.site.prefixes()["jm"] + "parts/1-T1.mp3"] == b"new voice"


def test_back_asks_about_a_recording_made_for_the_new_version(world):
    world.live("jm", OLD, music(words=2), TWICE)              # the earlier version has verses too
    world.new = {"xml": music(words=3), "timing": THRICE}
    world.cleaned.write_text(score(3))
    world.stops()
    world.run("--asked")
    world.recording("syksy", THRICE, song_prefix=world.site.prefixes()["jm"])
    assert world.stops("--back") == add_verses.EXIT_ASK
    world.run("--back", "--asked")
    assert set(world.site.lined_up().values()) == {world.site.prefixes()["jm"]}


def test_back_refuses_a_version_it_did_not_make_or_whose_files_are_gone(world):
    assert "not made by this command" in world.stops("--back")
    world.run()
    del world.site.objects[OLD + "parts/1-T1.mp3"]
    assert "is gone" in world.stops("--back")


def test_every_list_moves_unless_one_is_named(world):
    world.live("testi", "songs/testi/laulu/old/")
    world.run("--only", "testi")
    assert world.site.prefixes()["jm"] == OLD and world.site.prefixes()["testi"] != "songs/testi/laulu/old/"
    world.run("--resume")
    now = world.site.prefixes()
    assert now["jm"] != OLD and world.site.lined_up()["jm/kevat"] == now["jm"]


def test_lists_with_other_voices_are_not_done_together(world):
    world.live("testi", "songs/testi/laulu/old/")
    world.site.db.execute("UPDATE songs SET parts = ? WHERE choir = 'testi'",
                          [json.dumps([{**PARTS[0], "voice": "LYSE"}])])
    world.site.db.commit()
    assert "--only" in world.stops()


def test_a_song_whose_language_was_changed_is_refused(world):
    with state.song_lock("laulu"):
        song = state.load("laulu")
        song.data["publish"]["sites"]["jm"]["language"] = "sv"
        song.save()
    assert "is sung in" in world.stops()


def test_another_run_of_the_song_is_waited_for(world):
    from src.sing_song import progress
    held = progress.run_lock("laulu")
    assert world.stops() == sing_song.EXIT_ANOTHER_RUN
    os.close(held)


def test_the_operation_is_kept_where_the_site_serves_none_of_it(world):
    world.run()
    new = world.site.prefixes()["jm"]
    op = switch.made_by(publish.Cloudflare(CONFIG, world.site), "jm", "laulu", new)
    assert op["lists"]["jm"]["old"]["prefix"] == OLD and op["recordings"][0]["id"] == "kevat"
    assert not [k for k in world.site.objects if k.startswith("songs/") and k.endswith(switch.FILE)]


def test_a_yes_to_changed_notes_is_asked_again_when_the_list_was_published_again(world, capsys):
    world.new["xml"] = music("CDF", words=2)
    assert world.stops() == add_verses.EXIT_ASK
    world.live("jm", "songs/jm/laulu/20260202T000000Z/", music("CDG"))   # other notes, the same question
    assert world.stops("--asked") == add_verses.EXIT_ASK and world.sung == 0


def test_back_asks_about_a_later_recording_made_against_other_notes(world, capsys):
    world.new["xml"] = music("CDF", words=2)
    world.stops()
    world.run("--asked")
    world.recording("syksy", ONCE, content="bb", song_prefix=world.site.prefixes()["jm"])   # its rounds fit
    capsys.readouterr()
    assert world.stops("--back") == add_verses.EXIT_ASK
    assert "ASK: jm, syksy: the notes changed. Does it still sing with the earlier score?" in capsys.readouterr().out
    world.run("--back", "--asked")
    assert set(world.site.lined_up().values()) == {world.site.prefixes()["jm"]}


def test_the_singer_reads_a_copy_of_the_choirs_readings_taken_once(world, monkeypatch, tmp_path):
    words = tmp_path / "jm.json"
    words.write_text('{"hodie": "hoe dee ay"}')
    monkeypatch.setattr(sing_song, "pronounce_env", lambda slug, choirs: {"SONG_PRONOUNCE": "x",
                                                                          "CHOIR_WORDS": str(words)})
    world.run()
    copy, = world.pronounce["CHOIR_WORDS"].split(os.pathsep)
    assert copy != str(words) and json.loads(world.read[copy]) == {"hodie": "hoe dee ay"}
    assert os.path.dirname(world.pronounce["SONG_PRONOUNCE"]) == os.path.dirname(copy)
    assert not copy.startswith(world.out) and not os.path.exists(copy)   # the run's own, gone after


def test_each_voice_the_site_names_is_kept_and_only_a_missing_one_is_chosen(monkeypatch):
    monkeypatch.setattr(sing_song, "part_clefs", lambda score, n: [None] * n)
    parts = [{"name": "Tenori", "voice": "LYSE"}, {"name": "Basso"}, {"name": "Solo", "voice": "REMY"}]
    # a Solo with no clef to go by would stop the run, but the site names its voice
    assert add_verses.sung_by(parts, {}, "score") == [sing_song.HIGH, sing_song.LOW, sing_song.LOW]


@pytest.mark.parametrize("site, saved, groups", [
    # the site's row names no staff: the song's own staff_groups are taken, as its first publish did (#543)
    ([{"name": "A"}, {"name": "B"}, {"name": "C"}], [["B", "A"]], [["B", "A"]]),
    # ... and with none saved none are shared, as before: the page pairs nothing by itself
    ([{"name": "A"}, {"name": "B"}, {"name": "C"}], None, []),
    ([{"name": "A", "staff": 0}, {"name": "B", "staff": 0}, {"name": "C", "staff": 1}], None, [["A", "B"]]),
    # a pair is passed upper voice first, as it is drawn
    ([{"name": "A", "staff": 0, "voices": [2]}, {"name": "B", "staff": 0, "voices": [1]}, {"name": "C", "staff": 1}],
     [["A", "B"]], [["B", "A"]]),
    ([{"name": "A", "staff": 0}, {"name": "B", "staff": 1}, {"name": "C", "staff": 2}], [["A", "B"]], []),
])
def test_the_staves_are_shared_as_the_site_has_them_else_as_the_song_saved_them(monkeypatch, tmp_path, site,
                                                                               saved, groups):
    _build(monkeypatch, tmp_path, site, groups, fold=False, saved=saved)


def test_a_folded_score_shares_no_staves_the_site_names_none_of(monkeypatch, tmp_path):
    # bundle_from reads no staff_groups for a folded score: share none, as before #543
    monkeypatch.setattr(sing_song, "folded_path", lambda out, slug: "folded.mscx")
    _build(monkeypatch, tmp_path, [{"name": "A"}, {"name": "B"}], [], fold=True)


def _key(tmp_path, parts, groups=None, fold=False):
    a = type("A", (), {"fold_divisi": fold, "lang_from": None, "allow_silent": False})()
    data = {"publish": {"staff_groups": groups}} if groups is not None else {}
    return add_verses.fingerprint(a, str(tmp_path), data, None, [], parts)


LEGACY = [{"name": "A"}, {"name": "B"}, {"name": "C"}]
WRITTEN = [{"name": "A", "staff": 0, "voices": [1]}, {"name": "B", "staff": 0, "voices": [2]}, {"name": "C", "staff": 1}]


def test_a_second_run_after_the_switch_wrote_the_staves_finds_its_own_work(tmp_path):
    # the first run reads a row naming no staff and takes the song's pairing; its switch writes the
    # manifest's parts, staves named (switch.py), so the second run reads those: the key is the same
    assert _key(tmp_path, LEGACY, [["A", "B"]]) == _key(tmp_path, WRITTEN, [["A", "B"]])
    assert _key(tmp_path, WRITTEN, [["A", "B"]]) == _key(tmp_path, WRITTEN)   # the site's rule then


def test_another_pairing_before_the_switch_is_another_version(tmp_path):
    assert _key(tmp_path, LEGACY, [["A", "B"]]) != _key(tmp_path, LEGACY, [["B", "C"]])
    assert _key(tmp_path, LEGACY, [["A", "B"]]) != _key(tmp_path, LEGACY, [["B", "A"]])   # the other part on top
    assert _key(tmp_path, LEGACY, [["A", "B"]]) != _key(tmp_path, LEGACY)


def test_a_reversed_pair_keeps_its_key_after_the_switch(tmp_path):
    written = [{"name": "A", "staff": 0, "voices": [2]}, {"name": "B", "staff": 0, "voices": [1]}, {"name": "C", "staff": 1}]
    assert _key(tmp_path, LEGACY, [["B", "A"]]) == _key(tmp_path, written)


def test_a_song_with_no_saved_pairing_keeps_the_key_of_sharing_none(tmp_path):
    assert _key(tmp_path, LEGACY) == _key(tmp_path, [{"name": n, "staff": i} for i, n in enumerate("ABC")])


def test_a_version_sharing_no_staff_keeps_the_key_it_had(tmp_path):
    alone = [{"name": "A", "staff": 0}, {"name": "B", "staff": 1}]
    assert _key(tmp_path, alone) == _key(tmp_path, alone, [["A", "B"]])
    assert _key(tmp_path, LEGACY, fold=True) == _key(tmp_path, LEGACY, [["A", "B"]], fold=True)   # folded: unread


def _build(monkeypatch, tmp_path, site, groups, fold, saved=None):
    given = {}

    def bundle_from(cleaned, data, slug, title, out, folded, names, staff_groups):
        given.update(names=names, staff_groups=staff_groups)
        (tmp_path / "score.musicxml").write_bytes(b"<score/>")
        (tmp_path / "timing.json").write_text("{}")
        return {"parts": []}, None
    monkeypatch.setattr(sing_song, "bundle_from", bundle_from)
    monkeypatch.setattr(publish, "score_parts", lambda cleaned: [p["name"] for p in site])
    a = type("A", (), {"slug": "laulu", "fold_divisi": fold})()
    data = {"publish": {"staff_groups": saved}} if saved else {}
    add_verses.build(a, "c.mscx", data, "Laulu", str(tmp_path), site)
    assert given == {"names": [p["name"] for p in site], "staff_groups": groups}


def _drawn(*names):
    return ("<score-partwise><part-list>" + "".join(
        f'<score-part id="P{i}"><part-name>{n}</part-name></score-part>' for i, n in enumerate(names))
        + "</part-list>" + "".join(f'<part id="P{i}"/>' for i in range(len(names))) + "</score-partwise>").encode()


class _Client:
    def __init__(self, xml):
        self.files = {"p/score.musicxml": xml, "p/timing.json": b"{}"}

    def get(self, key):
        return self.files[key]


@pytest.mark.parametrize("drawn, taken", [
    (("A/B", "C"), True),
    (("A/C", "B"), False),     # as many staves, other parts on them: B and C's notes are not relabelled
    (("A", "B", "C"), False),
    (("B/A", "C"), False),     # the upper voice is another part
])
def test_a_live_row_naming_no_staff_takes_the_new_staves_only_where_the_score_draws_them(drawn, taken):
    row = {"prefix": "p/", "parts": [{"name": "A", "sung": True}, {"name": "B", "sung": True}, {"name": "C"}]}
    live = add_verses.on_site(_Client(_drawn(*drawn)), row, WRITTEN)
    if taken:
        assert live["parts"] == [{"name": "A", "sung": True, "staff": 0, "voices": [1]},
                                 {"name": "B", "sung": True, "staff": 0, "voices": [2]}, {"name": "C", "staff": 1}]
    else:
        assert live["parts"] == row["parts"]


def test_a_reversed_pair_is_borrowed_upper_voice_first():
    layout = [{"name": "A", "staff": 0, "voices": [2]}, {"name": "B", "staff": 0, "voices": [1]}, {"name": "C", "staff": 1}]
    row = {"prefix": "p/", "parts": [{"name": "A"}, {"name": "B"}, {"name": "C"}]}
    assert add_verses.on_site(_Client(_drawn("B/A", "C")), row, layout)["parts"] == layout
    assert add_verses.on_site(_Client(_drawn("A/B", "C")), row, layout)["parts"] == row["parts"]


def test_back_compares_an_earlier_score_with_other_shared_staves_by_its_own_row():
    # --back: the current version shares A+C, the earlier one A/B; the earlier row is left as it is
    now = [{"name": "A", "staff": 0, "voices": [1]}, {"name": "C", "staff": 0, "voices": [2]}, {"name": "B", "staff": 1}]
    row = {"prefix": "p/", "parts": [{"name": "A"}, {"name": "B"}, {"name": "C"}]}
    assert add_verses.on_site(_Client(_drawn("A/B", "C")), row, now)["parts"] == row["parts"]


@pytest.mark.parametrize("args", [(), ("--dry-run",)])
def test_no_file_under_out_is_taken_for_the_runs_own_by_its_name(world, args):
    mine = {}
    for name in ("cleaned.mscx", "language.json", add_verses.song_places.FILE, "choir-words-0.json", "keep"):
        mine[os.path.join(world.out, "input", name)] = f"mine: {name}"
    os.makedirs(os.path.join(world.out, "input"))
    for path, text in mine.items():
        with open(path, "w") as f:
            f.write(text)
    world.run(*args)
    for path, text in mine.items():
        with open(path) as f:
            assert f.read() == text


@pytest.mark.parametrize("args", [(), ("--dry-run",)])
def test_the_runs_copy_is_gone_when_it_ends_and_after_a_stop(world, monkeypatch, tmp_path, args):
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(add_verses.tempfile, "tempdir", str(temp))
    world.run(*args)
    assert list(temp.iterdir()) == []
    world.new["timing"] = ONCE    # fewer rounds than lines: it stops
    world.cleaned.write_text(score(3))
    with pytest.raises(SystemExit):
        world.run(*args)
    assert list(temp.iterdir()) == []


def test_a_cleaned_score_saved_with_a_decomposed_name_is_found(world):
    name = unicodedata.normalize("NFC", "kevät.mscx")
    world.cleaned.rename(world.cleaned.with_name(name))
    path = world.cleaned.parent / ".song.json"
    data = json.loads(path.read_text())
    data["cleaned"] = unicodedata.normalize("NFD", name)
    path.write_text(json.dumps(data))
    world.run()
    assert world.site.prefixes()["jm"] != OLD


# ---------------------------------------------------------------------------
# --new-bars: a verse written out as bars of its own, every recording lined up again (#532)
# ---------------------------------------------------------------------------
OUT5 = clock(0, 1, 2, 3, 4)    # verse 2 written out: five bars played once each


class Tools:
    """find.py and align.py stood in for: they write what the real ones write, as told."""

    def __init__(self, monkeypatch):
        self.form, self.cost, self.asks, self.fail, self.calls = None, 0.2, [], None, []
        monkeypatch.setattr(reline, "run_tool", self)

    def __call__(self, args, log_path):
        tool = os.path.basename(args[0])
        self.calls.append(args)
        if self.fail == tool:
            raise reline.Failed(f"{tool} failed: boom")
        value = lambda flag: args[args.index(flag) + 1]
        if tool == "find.py":
            out = value("--out")
            os.makedirs(os.path.join(out, "songs", "01-song"))
            with open(os.path.join(out, "places.json"), "w") as f:
                json.dump([{"start": 0.5, "form": self.form or "1-5", "cost": self.cost}], f)
            with open(os.path.join(out, "songs", "01-song", "bars.json"), "w") as f:
                json.dump({"bars": []}, f)
        else:
            out = value("--out")
            os.makedirs(out)
            shutil.copyfile(value("--concert"), os.path.join(out, "audio.mp3"))
            with open(os.path.join(out, "check.wav"), "wb") as f:
                f.write(b"clicks")
            with open(os.path.join(out, "timing.json"), "w") as f:
                json.dump({**OUT5, "version": 1, "duration": 10.5, "song_prefix": value("--song-prefix"),
                           "check": {"form": value("--form"), "said": list(self.asks)}}, f)


def written_out(lines=1, bars=5):
    one = "<Measure><voice><Chord><Lyrics><text>la</text></Lyrics></Chord></voice></Measure>"
    return (f"<museScore><Score><Part><Staff id='1'/><trackName>T1</trackName></Part><Staff id='1'>"
            f"{one * bars}</Staff></Score></museScore>")


@pytest.fixture
def bars(world, monkeypatch):
    world.new = {"xml": music("CDCDE"), "timing": OUT5}
    world.cleaned.write_text(written_out())
    world.site.objects["recordings/jm/laulu/kevat/aa/audio.mp3"] = b"the concert"
    world.tools = Tools(monkeypatch)
    return world


def test_other_bars_stop_the_run_unless_new_bars_lines_every_recording_up_again(bars):
    assert "the score has 5 bars; the site's has 3" in str(bars.stops())
    bars.run("--new-bars")
    live = bars.site.prefixes()["jm"]
    prefix, content, duration, song_prefix = bars.site.db.execute(
        "SELECT prefix, content, duration, song_prefix FROM recordings WHERE id = 'kevat'").fetchone()
    assert song_prefix == live and content != "aa" and duration == 10.5
    assert prefix == f"recordings/jm/laulu/kevat/{content}/"
    audio, timing = bars.site.objects[prefix + "audio.mp3"], bars.site.objects[prefix + "timing.json"]
    assert audio == b"the concert" and json.loads(timing)["song_prefix"] == live
    assert content == reline.content_of([audio, timing])
    assert bars.site.objects["recordings/jm/laulu/kevat/aa/audio.mp3"] == b"the concert"   # nothing is deleted
    align = next(a for a in bars.tools.calls if a[0].endswith("align.py"))
    assert "--published-cut" in align and "--start" not in align and align[align.index("--form") + 1] == "1-5"


def test_a_line_up_that_asks_is_listened_to_and_only_that_line_up_is_taken(bars, capsys):
    bars.tools.asks = ["ASK: bar 4 got over three times its share"]
    assert bars.stops("--new-bars") == add_verses.EXIT_ASK and bars.sung == 0
    said = capsys.readouterr().out
    assert "ASK: jm, kevat: bar 4 got over three times its share" in said
    folder = said.split("Listen to ")[1].split(":")[0]
    assert os.path.isfile(folder) and folder.startswith(bars.out)       # kept for the listen, outside the run's copy
    calls = len(bars.tools.calls)
    bars.run("--new-bars", "--asked")
    assert len(bars.tools.calls) == calls                                # the line-up listened to, not a new one
    assert bars.site.lined_up() == {"jm/kevat": bars.site.prefixes()["jm"]}


def test_a_yes_is_to_one_line_up_and_not_to_another_form(bars):
    bars.tools.asks = ["ASK: bar 4 got over three times its share"]
    assert bars.stops("--new-bars") == add_verses.EXIT_ASK
    assert bars.stops("--new-bars", "--asked", "--form", "jm/kevat=1-3,2-5") == add_verses.EXIT_ASK
    assert bars.tools.calls[-1][bars.tools.calls[-1].index("--form") + 1] == "1-3,2-5"
    assert not any(a[0].endswith("find.py") for a in bars.tools.calls[2:])   # a form given by hand is not heard


@pytest.mark.parametrize("found, said", [
    ({"cost": 0.5}, "find.py placed the song with cost 0.5"),
    ({"form": "1-3,2-5"}, "the recording sings bars 1-3,2-5; the new score plays 1-5"),
])
def test_a_doubtful_or_other_sung_order_from_find_is_asked_about(bars, capsys, found, said):
    vars(bars.tools).update(found)
    assert bars.stops("--new-bars", "--asked") == add_verses.EXIT_ASK
    assert said in capsys.readouterr().out


def test_a_line_up_that_fails_stops_the_run_and_no_yes_passes_it(bars):
    bars.tools.fail = "align.py"
    assert "align.py failed: boom" in str(bars.stops("--new-bars"))
    assert "align.py failed" in str(bars.stops("--new-bars", "--asked"))
    bars.tools.fail = None
    bars.run("--new-bars")                                               # tried again, not taken from the failed try
    assert bars.site.lined_up() == {"jm/kevat": bars.site.prefixes()["jm"]}


def test_a_dry_run_lines_up_and_changes_nothing(bars):
    objects = dict(bars.site.objects)
    bars.run("--new-bars", "--dry-run")
    assert bars.site.objects == objects and bars.site.prefixes() == {"jm": OLD} and bars.sung == 0
    assert any(a[0].endswith("align.py") for a in bars.tools.calls)


def test_a_recording_added_while_singing_is_lined_up_too(bars):
    def add():
        if "syksy" not in str(bars.site.lined_up()):
            bars.recording("syksy", TWICE, content="bb")
            bars.site.objects["recordings/jm/laulu/syksy/bb/audio.mp3"] = b"another concert"
    bars.site.before = add
    bars.run("--new-bars")
    live = bars.site.prefixes()["jm"]
    assert bars.site.lined_up() == {"jm/kevat": live, "jm/syksy": live} and bars.sung == 1
    contents = dict(bars.site.db.execute("SELECT id, content FROM recordings").fetchall())
    assert "aa" not in contents.values() and contents["syksy"] != "bb"


def test_back_from_new_bars_brings_each_recording_its_old_cut(bars):
    bars.run("--new-bars")
    bars.run("--back")
    live = bars.site.prefixes()["jm"]
    row = bars.site.db.execute("SELECT song_prefix, prefix, content, duration FROM recordings").fetchone()
    assert row == (live, "recordings/jm/laulu/kevat/aa/", "aa", 9)


def test_back_stops_on_a_recording_lined_up_with_the_new_bars_since(bars):
    bars.run("--new-bars")
    bars.recording("syksy", OUT5, content="bb", song_prefix=bars.site.prefixes()["jm"])
    assert "cannot go back" in str(bars.stops("--back"))


def test_new_bars_still_asks_about_other_notes_in_as_many_bars(world, monkeypatch, capsys):
    world.new["xml"] = music("CDF", words=2)
    world.site.objects["recordings/jm/laulu/kevat/aa/audio.mp3"] = b"the concert"
    world.tools = Tools(monkeypatch)
    assert world.stops("--new-bars") == add_verses.EXIT_ASK and world.sung == 0
    assert "ASK: jm, the notes: T1, bars 3: other notes" in capsys.readouterr().out


def test_a_form_for_no_recording_of_the_song_stops(bars):
    assert "--form names no recording of this song: jm/kevät" in str(bars.stops("--new-bars", "--form", "jm/kevät=1-5"))
    assert bars.tools.calls == []


def test_another_version_of_the_tools_lines_up_anew(bars, monkeypatch):
    bars.run("--new-bars", "--dry-run")
    calls = len(bars.tools.calls)
    bars.run("--new-bars", "--dry-run")
    assert len(bars.tools.calls) == calls
    monkeypatch.setattr(reline, "tools", lambda: "another align.py")
    bars.run("--new-bars", "--dry-run")
    assert len(bars.tools.calls) > calls


def test_back_stops_when_the_old_cut_is_gone(bars):
    bars.run("--new-bars")
    del bars.site.objects["recordings/jm/laulu/kevat/aa/audio.mp3"]
    assert "has no audio.mp3 any more" in str(bars.stops("--back"))


@pytest.mark.parametrize("form", [(), ("--form", "jm/kevat=1-5")])
def test_line_ups_never_go_inside_this_public_repository(bars, form, monkeypatch):
    state = os.path.join(reline.ROOT, "verses-state-test")
    monkeypatch.setenv("SING_STATE_DIR", state)
    try:
        assert "inside this repository" in str(bars.stops("--new-bars", *form))
        assert not os.path.exists(bars.out) and bars.tools.calls == []     # only the song's run lock was taken
    finally:
        shutil.rmtree(state, ignore_errors=True)
    linked = os.path.join(os.path.dirname(bars.cleaned), "link")
    os.symlink(reline.ROOT, linked)                  # a link into it counts as inside
    with pytest.raises(reline.Failed):
        reline.line_up(None, {}, "", "", os.path.join(linked, "x"))


def test_a_link_under_out_into_a_copy_is_refused_before_anything_is_written(bars):
    os.makedirs(bars.out)
    os.symlink(reline.ROOT, os.path.join(bars.out, "lineups"))
    assert "is a link" in str(bars.stops("--new-bars"))
    assert bars.tools.calls == [] and not os.path.exists(os.path.join(reline.ROOT, "jm"))


def test_a_folder_link_whose_own_child_leads_into_a_copy_is_refused(bars, tmp_path):
    """Round 4 of #532: work/ links to an outside folder whose pronunciation file links into a copy."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "01-one").symlink_to(reline.ROOT)
    os.makedirs(bars.out)
    os.symlink(outside, os.path.join(bars.out, "work"))
    before = sorted(os.listdir(reline.ROOT))
    for args in (("--new-bars",), ()):
        assert "is a link" in str(bars.stops(*args))
    assert bars.tools.calls == [] and sorted(os.listdir(reline.ROOT)) == before


@pytest.mark.parametrize("child", ["asked.json", "parts"])
def test_a_link_already_in_out_into_a_copy_stops_the_run_before_anything(bars, child):
    os.makedirs(bars.out)
    target = os.path.join(reline.ROOT, "verses-" + child)
    os.symlink(target, os.path.join(bars.out, child))
    assert "is a link" in str(bars.stops("--new-bars"))
    assert "is a link" in str(bars.stops())                            # without --new-bars too
    assert bars.tools.calls == [] and not os.path.exists(target)


@pytest.mark.parametrize("where", ["asked.json", "work", "root"])
def test_a_link_to_an_outside_file_in_the_runs_folder_stops_it_untouched(bars, tmp_path, where):
    """Review round 5: asked.json or the pronunciation file through a link, or verses/ itself a link."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("mine")
    os.chmod(outside, 0o755)
    if where == "root":
        os.makedirs(os.path.dirname(bars.out), exist_ok=True)
        os.symlink(outside, bars.out)
    elif where == "work":
        os.makedirs(os.path.join(bars.out, "work"))
        os.symlink(outside / "keep.txt", os.path.join(bars.out, "work", "places.txt"))
    else:
        os.makedirs(bars.out)
        os.symlink(outside / "asked.json", os.path.join(bars.out, "asked.json"))   # not there yet
    for args in (("--new-bars",), ()):
        assert "is a link" in str(bars.stops(*args))
    assert sorted(os.listdir(outside)) == ["keep.txt"] and (outside / "keep.txt").read_text() == "mine"
    assert oct(os.stat(outside).st_mode & 0o777) == oct(0o755) and bars.tools.calls == []


def test_the_runs_folder_is_its_owners_only(bars):
    import stat
    bars.run("--new-bars", "--dry-run")
    for folder in (bars.out, os.path.join(bars.out, "lineups")):
        assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700


def test_back_after_new_bars_with_no_recordings_stops_on_one_published_since(bars):
    bars.site.db.execute("DELETE FROM recordings")
    bars.site.db.commit()
    bars.run("--new-bars")
    bars.recording("syksy", OUT5, content="bb", song_prefix=bars.site.prefixes()["jm"])
    assert "cannot go back" in str(bars.stops("--back"))
    assert "cannot go back" in str(bars.stops("--back", "--asked"))


def test_a_kept_line_up_whose_audio_changed_is_made_again_and_never_uploaded(bars):
    bars.tools.asks = ["ASK: bar 4 got over three times its share"]
    assert bars.stops("--new-bars") == add_verses.EXIT_ASK
    done, = [os.path.join(d, "done.json") for d, _, files in os.walk(bars.out) if "done.json" in files]
    kept = json.load(open(done))
    cut = os.path.join(kept["folder"], "cut", "audio.mp3")
    with open(cut, "wb") as f:
        f.write(b"cut short")
    with pytest.raises(reline.Failed, match="audio.mp3 is not the one lined up"):
        reline.upload(None, {"choir": "jm", "id": "kevat"}, kept, "songs/x/", "laulu")
    calls = len(bars.tools.calls)
    bars.tools.asks = []
    bars.run("--new-bars", "--asked")
    assert len(bars.tools.calls) > calls                              # lined up again, not reused
    prefix, = bars.site.db.execute("SELECT prefix FROM recordings WHERE id = 'kevat'").fetchone()
    assert bars.site.objects[prefix + "audio.mp3"] == b"the concert"


def test_form_needs_new_bars_and_its_shape(world):
    for args in (["--form", "jm/kevat=1-5"], ["--new-bars", "--form", "kevat=1-5"]):
        with pytest.raises(SystemExit):
            world.run(*args)


def test_the_scores_own_order_is_named_as_find_names_a_sung_one():
    assert reline.straight(clock(0, 1, 2)["points"]) == "1-3"
    assert reline.straight(TWICE["points"]) == "1-5"    # with its own repeats: bars in play order


# ---------------------------------------------------------------------------
# A song on one shared staff whose site row names no staff (#543)
# ---------------------------------------------------------------------------
DUO = [{"name": n, "file": f"parts/{i}-{n}.mp3", "sung": True, "voice": "REMY"} for i, n in ((1, "A"), (2, "B"))]
# B sings the upper voice: the pair is saved lower part last, as ["B", "A"]
LAYOUT = {"A": {"staff": 0, "voices": [2]}, "B": {"staff": 0, "voices": [1]}}


def shared(upper="CDE", lower="ABA", words=1):
    """One staff labelled "B/A": B's notes in voice 1, A's in voice 2, an octave apart."""
    def note(step, octave, voice):
        return (f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>4</duration>"
                f"<voice>{voice}</voice>" + "".join(f'<lyric number="{n + 1}"><text>la</text></lyric>'
                                                     for n in range(words)) + "</note>")
    bars = "".join(f'<measure number="{i + 1}"><attributes><divisions>1</divisions></attributes>'
                   + note(u, 4, 1) + "<backup><duration>4</duration></backup>" + note(d, 3, 2) + "</measure>"
                   for i, (u, d) in enumerate(zip(upper, lower)))
    return (f"<score-partwise><part-list><score-part id='P1'><part-name>B/A</part-name></score-part></part-list>"
            f"<part id='P1'>{bars}</part></score-partwise>").encode()


def duo_score(lines):
    bar = "<Measure><voice><Chord>" + "".join(
        f"<Lyrics><no>{n}</no><text>la</text></Lyrics>" for n in range(lines)) + "</Chord></voice></Measure>"
    one = "<Measure><voice><Chord><Lyrics><text>la</text></Lyrics></Chord></voice></Measure>"
    staves = "".join(f"<Staff id='{i}'>{bar}{bar}{one}</Staff>" for i in (1, 2))
    return (f"<museScore><Score><Part><Staff id='1'/><trackName>A</trackName></Part>"
            f"<Part><Staff id='2'/><trackName>B</trackName></Part>{staves}</Score></museScore>")


class Duo(World):
    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.new = {"xml": shared(words=2), "timing": TWICE}
        self.cleaned.write_text(duo_score(2))
        path = tmp_path / "songs" / "laulu" / ".song.json"
        data = json.loads(path.read_text())
        data["publish"]["staff_groups"] = [["B", "A"]]
        path.write_text(json.dumps(data))
        self.groups = []

    def live(self, choir, prefix, xml=None, timing=ONCE):
        super().live(choir, prefix, xml or shared(), timing)
        self.site.db.execute("UPDATE songs SET parts = ? WHERE choir = ?", [json.dumps(DUO), choir])
        self.site.db.commit()
        del self.site.objects[prefix + "parts/1-T1.mp3"]     # the earlier version's own two parts
        for part in DUO:
            self.site.objects[prefix + part["file"]] = b"old voice"
        self.site.objects[prefix + "manifest.json"] = json.dumps({"version": "old", "parts": DUO}).encode()

    def build(self, cleaned, data, slug, title, out, folded, names, staff_groups):
        self.groups.append(staff_groups)
        manifest, groups = super().build(cleaned, data, slug, title, out, folded, names, staff_groups)
        for part in manifest["parts"]:     # as publish draws the pair it was given
            part.update(LAYOUT[part["name"]])
        return manifest, groups

    def sing(self, a, run_record, manifest, cleaned, out, work, voices, lang, groups, pronounce):
        self.sung += 1
        os.makedirs(os.path.join(out, "parts"), exist_ok=True)
        for i, part in enumerate(manifest["parts"], 1):
            with open(os.path.join(out, "parts", f"{i}-{part['name']}.mp3"), "wb") as f:
                f.write(b"new voice")
        manifest["sung"] = True


@pytest.fixture
def duo(tmp_path, monkeypatch):
    return Duo(tmp_path, monkeypatch)


def test_a_shared_staff_from_the_songs_settings_is_sung_once_and_a_second_run_finds_its_work(duo, capsys):
    duo.run()
    live = duo.site.prefixes()["jm"]
    parts = json.loads(duo.site.db.execute("SELECT parts FROM songs").fetchone()[0])
    assert duo.groups == [[["B", "A"]]] and [{k: p.get(k) for k in ("staff", "voices")} for p in parts] == [
        LAYOUT["A"], LAYOUT["B"]]      # the row now names the pair
    duo.run()
    assert duo.site.prefixes()["jm"] == live and duo.sung == 1 and "nothing to do" in capsys.readouterr().out
    # --back still goes to the version the first run replaced
    assert switch.made_by(world_client(duo), "jm", "laulu", live)["lists"]["jm"]["old"]["prefix"] == OLD


def world_client(world):
    return publish.Cloudflare(CONFIG, world.site)


@pytest.mark.parametrize("upper, lower, asked", [
    ("CDE", "ABA", None),                 # the same notes: nothing asked
    ("CDE", "GBA", "A, bars 1: other notes"),     # only the lower voice changed: only A is asked about
    ("CFE", "ABA", "B, bars 2: other notes"),
])
def test_notes_on_a_shared_staff_are_told_apart_by_voice(duo, capsys, upper, lower, asked):
    duo.new["xml"] = shared(upper, lower, words=2)
    duo.run("--dry-run")
    said = capsys.readouterr().out
    if asked is None:
        assert "the notes:" not in said
    else:
        notes = said.split("the notes:")[1].split("\n")[0]
        assert asked in notes and notes.count("other notes") == 1


def test_back_compares_the_shared_staff_by_voice_too():
    old_row = {"prefix": "p/", "parts": [{"name": "A"}, {"name": "B"}]}
    now = {"musicxml": shared("CDE", "GBA"), "timing": ONCE,
           "parts": [{"name": n, **LAYOUT[n]} for n in ("A", "B")]}
    client = _Client(shared())
    client.files["p/timing.json"] = json.dumps(ONCE).encode()
    was = add_verses.on_site(client, old_row, now["parts"])
    _, other, _ = compare.differences(now, was)
    assert len(other) == 1 and other[0].startswith("A, bars 1")


@pytest.mark.parametrize("lower, asked", [("ABA", False), ("GBA", True)])
def test_back_with_a_later_recording_compares_the_shared_staff_by_voice(duo, capsys, lower, asked):
    """--back itself, not only on_site: the earlier row names no staff, so it takes the shared staff
    from the version it replaces; the same notes ask nothing, one changed voice asks about the
    recording made since (#543)."""
    duo.new["xml"] = shared("CDE", lower, words=2)
    if asked:
        duo.stops()                                           # the changed voice is asked about first
    duo.run("--asked")
    duo.recording("syksy", ONCE, content="bb", song_prefix=duo.site.prefixes()["jm"])   # its rounds fit
    capsys.readouterr()
    if asked:
        assert duo.stops("--back") == add_verses.EXIT_ASK
        said = capsys.readouterr().out
        assert "ASK: jm, syksy: the notes changed. Does it still sing with the earlier score?" in said
        duo.run("--back", "--asked")
    else:
        duo.run("--back")
        assert "the notes changed" not in capsys.readouterr().out
    live = duo.site.prefixes()["jm"]
    assert duo.site.objects[live + "parts/1-A.mp3"] == b"old voice"
    assert set(duo.site.lined_up().values()) == {live}
