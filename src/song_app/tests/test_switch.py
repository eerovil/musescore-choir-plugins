"""Moving a song and its concert recordings to another version in one step (#530)."""
import io
import json
import urllib.error

import pytest

from src.song_app import publish, switch
from src.song_app.tests.test_publish import CONFIG, SEEDED, FakeCloudflare, _bundle

CHOIRS = SEEDED + [("testi", "Testi", 0, 1)]
PARTS = [{"name": "T1"}]


class Site(FakeCloudflare):
    """`on_batch` happens in the middle of a batch call: before it, or after (its answer lost)."""

    def __init__(self):
        super().__init__(choirs=CHOIRS)
        self.before = self.after = None

    def __call__(self, request, timeout=None):
        batch = request.data and request.data.startswith(b'{"batch"')
        if batch and self.before:
            self.before()
        reply = super().__call__(request, timeout)
        if batch and self.after:
            self.after()
        return reply

    def song(self, choir, prefix, slug="laulu"):
        self.db.execute("INSERT OR REPLACE INTO songs VALUES (?, ?, 'Laulu', ?, ?, 10, 't', 'C', NULL, NULL)",
                        [choir, slug, prefix, json.dumps(PARTS)])
        self.db.commit()

    def recording(self, choir, id, song_prefix, content="aa", slug="laulu"):
        self.db.execute("INSERT OR REPLACE INTO recordings VALUES (?, ?, ?, ?, NULL, ?, ?, ?, 9, 't')",
                        [choir, slug, id, id, song_prefix, f"recordings/{choir}/{slug}/{id}/{content}/", content])
        self.db.commit()

    def prefixes(self, table="songs", column="prefix"):
        key = "choir" if table == "songs" else "choir || '/' || id"
        return dict(self.db.execute(f"SELECT {key}, {column} FROM {table} WHERE slug = 'laulu'").fetchall())

    def lined_up(self):
        return self.prefixes("recordings", "song_prefix")


@pytest.fixture
def site():
    s = Site()
    s.song("jm", "jm/old/")
    s.song("testi", "testi/old/")
    s.recording("jm", "kevat", "jm/old/")
    s.recording("jm", "vanha", "jm/older/")     # hidden already; stays so
    s.recording("testi", "koe", "testi/old/")
    s.song("jm", "other/old/", slug="toinen")
    s.recording("jm", "kevat", "jm/old/", slug="toinen")
    return s


def client_of(site):
    return publish.Cloudflare(CONFIG, site)


def plan(site, only=()):
    client = client_of(site)
    rows = switch.read_rows(client, "laulu", only)
    found = switch.read_recordings(client, "laulu", {c: r["prefix"] for c, r in rows.items()})
    versions = {c: {"version": "new", "prefix": f"{c}/new/", "files": [], "parts": [{"name": "T1", "sung": True}],
                    "duration": 20.0} for c in rows}
    return switch.operation("verses", "laulu", "fp", rows, versions, found, not only,
                            {c: {"prefix": f"{c}/new/"} for c in rows}, {c: None for c in rows})


def test_every_list_and_its_recordings_move_together(site):
    assert switch.send(client_of(site), plan(site)) == ["jm", "testi"]
    assert site.prefixes() == {"jm": "jm/new/", "testi": "testi/new/"}
    assert site.lined_up() == {"jm/kevat": "jm/new/", "jm/vanha": "jm/older/", "testi/koe": "testi/new/"}
    title, composer, duration, parts = site.db.execute(
        "SELECT title, composer, duration, parts FROM songs WHERE choir = 'jm' AND slug = 'laulu'").fetchone()
    assert (title, composer, duration, json.loads(parts)[0]["sung"]) == ("Laulu", "C", 20, True)
    assert site.db.execute("SELECT song_prefix FROM recordings WHERE slug = 'toinen'").fetchall() == [("jm/old/",)]


def test_a_list_published_again_right_after_the_switch_is_not_told_as_switched(site):
    site.after = lambda: (site.song("testi", "testi/newer/"), site.db.commit())
    assert switch.send(client_of(site), plan(site)) == ["jm"]


def test_only_one_list_moves_and_the_others_are_not_looked_at(site):
    op = plan(site, ["testi"])
    site.song("jm", "jm/meanwhile/")
    switch.send(client_of(site), op)
    assert site.prefixes() == {"jm": "jm/meanwhile/", "testi": "testi/new/"}
    assert site.lined_up()["jm/kevat"] == "jm/old/"


@pytest.mark.parametrize("change, recordings_only", [
    (lambda s: s.song("jm", "jm/meanwhile/"), False),
    (lambda s: s.song("naiskuoro", "naiskuoro/first/"), False),
    (lambda s: s.db.execute("DELETE FROM songs WHERE choir = 'testi'"), False),
    (lambda s: s.recording("jm", "syksy", "jm/old/"), True),
    (lambda s: s.recording("jm", "kevat", "jm/old/", content="bb"), True),
    (lambda s: s.db.execute("DELETE FROM recordings WHERE id = 'koe'"), True),
])
def test_nothing_moves_when_the_site_changed_after_it_was_read(site, change, recordings_only):
    op = plan(site)
    change(site)
    site.db.commit()
    before = site.prefixes(), site.lined_up()
    with pytest.raises(switch.Changed) as caught:
        switch.send(client_of(site), op)
    assert caught.value.recordings_only is recordings_only
    assert (site.prefixes(), site.lined_up()) == before


def broken():
    raise urllib.error.HTTPError("u", 500, "boom", {}, io.BytesIO(b"{}"))


def test_a_lost_answer_is_read_from_the_rows_and_never_sent_again(site):
    sent = []
    site.after = lambda: (sent.append(1), broken())
    switch.send(client_of(site), plan(site))
    assert sent == [1] and site.prefixes()["jm"] == "jm/new/"


def test_a_batch_that_never_arrived_changes_nothing_and_says_so(site):
    site.before = broken
    with pytest.raises(publish.PublishError, match="nothing was changed") as caught:
        switch.send(client_of(site), plan(site))
    assert not isinstance(caught.value, switch.Changed)
    assert site.lined_up()["jm/kevat"] == "jm/old/"


# --- what became of a run that was cut off ---
def settled(site, folder):
    kept = []
    switch.settle(client_of(site), str(folder), "laulu", lambda op, lists: kept.append(lists), lambda line: None)
    return kept


def test_a_batch_the_site_says_went_through_is_believed_only_from_the_rows(site):
    op = plan(site)
    client = client_of(site)
    client.batch = lambda statements: None
    with pytest.raises(publish.PublishError, match="still serves the old version"):
        switch.send(client, op)


def test_a_recording_hidden_before_the_run_is_found_to_be_told_about(site):
    client = client_of(site)
    lists = publish.site_lists(client, "laulu")
    assert [r["id"] for r in switch.read_recordings(client, "laulu", lists, hidden=True)] == ["vanha"]


def test_a_run_cut_off_after_the_switch_keeps_its_records_once(site, tmp_path):
    op = plan(site)
    switch.save(str(tmp_path), op)
    client_of(site).batch(switch.statements(op))
    site.song("testi", "testi/newer/")           # published again since: its record is not ours
    assert settled(site, tmp_path) == [["jm"]]
    assert settled(site, tmp_path) == []


def test_a_run_cut_off_before_the_switch_stays_open_as_it_may_still_arrive(site, tmp_path):
    op = plan(site)
    switch.save(str(tmp_path), op)
    assert settled(site, tmp_path) == []
    client_of(site).batch(switch.statements(op))
    assert settled(site, tmp_path) == [["jm", "testi"]]


def test_a_run_whose_lists_have_moved_on_is_closed(site, tmp_path):
    switch.save(str(tmp_path), plan(site))
    site.song("jm", "jm/x/")
    site.song("testi", "testi/x/")
    assert settled(site, tmp_path) == [] and switch.unsettled(str(tmp_path)) == []


# --- an ordinary publish that was already on its way ---
def publish_later(site, lists, tmp_path, choir):
    return publish.publish(slug="laulu", title="Laulu", choir=choir, bundle=_bundle(tmp_path, ("T1",)),
                           client=client_of(site), lists=lists)


def test_a_publish_to_a_new_list_begun_before_the_switch_adds_no_old_version(site, tmp_path):
    begun = publish.site_lists(client_of(site), "laulu")
    switch.send(client_of(site), plan(site))
    with pytest.raises(publish.PublishedMeanwhile):
        publish_later(site, begun, tmp_path, "naiskuoro")
    assert "naiskuoro" not in site.prefixes() and site.lined_up()["jm/kevat"] == "jm/new/"


def test_a_publish_whose_answer_was_lost_and_then_replaced_deletes_none_of_its_files(site, tmp_path,
                                                                                     monkeypatch):
    monkeypatch.setattr(publish.time, "sleep", lambda s: None)
    real, tries = site.__call__, []

    def lost(request, timeout=None):
        reply = real(request, timeout)
        if request.data and b"INSERT INTO songs" in request.data and not tries:
            tries.append(1)
            site.song("jm", "jm/other/")           # written, then another publish, then the retry
            raise urllib.error.HTTPError("u", 500, "boom", {}, io.BytesIO(b"{}"))
        return reply
    begun = publish.site_lists(client_of(site), "laulu")
    with pytest.raises(publish.PublishedMeanwhile):
        publish.publish(slug="laulu", title="Laulu", choir="jm", bundle=_bundle(tmp_path, ("T1",)),
                        client=publish.Cloudflare(CONFIG, lost), lists=begun)
    assert tries and [k for k in site.objects if k.startswith("songs/jm/laulu/")]


def test_a_publish_begun_before_a_test_list_switch_leaves_the_newer_test_row(site, tmp_path):
    begun = publish.site_lists(client_of(site), "laulu")
    switch.send(client_of(site), plan(site, ["testi"]))
    with pytest.raises(publish.PublishedMeanwhile):
        publish_later(site, begun, tmp_path, "jm")
    assert site.prefixes() == {"jm": "jm/old/", "testi": "testi/new/"}


def test_a_test_row_switched_between_a_publishs_write_and_its_tidying_stays(site):
    begun = publish.site_lists(client_of(site), "laulu")
    switch.send(client_of(site), plan(site, ["testi"]))
    publish._clean_up({"choir": "jm", "slug": "laulu"}, client_of(site), lambda m: None, ["testi"], begun)
    assert site.prefixes()["testi"] == "testi/new/"
    assert "testi" in begun                      # so the caller keeps the song's own record of it too


# --- files ---
def files(site, prefix, parts=("parts/1-T1.mp3",)):
    for name in ("score.musicxml", "timing.json", "score.mid", *parts):
        site.objects[prefix + name] = name.encode()
    site.objects[prefix + "manifest.json"] = json.dumps(
        {"version": "old", "choir": "jm", "parts": [{"name": "T1", "file": p} for p in parts]}).encode()


def test_the_earlier_version_is_copied_whole_into_a_folder_of_its_own(site):
    files(site, "jm/old/")
    site.objects["jm/old/switch.json"] = b"{}"
    row = {"prefix": "jm/old/", "parts": PARTS, "duration": 10.0}
    v = switch.copy_version(client_of(site), "jm", "laulu", row, lambda m: None)
    copied = {k[len(v["prefix"]):] for k in site.objects if k.startswith(v["prefix"])}
    assert copied == {"score.musicxml", "timing.json", "score.mid", "parts/1-T1.mp3", "manifest.json"}
    assert json.loads(site.objects[v["prefix"] + "manifest.json"])["version"] == v["version"]


def test_an_earlier_version_with_a_file_gone_is_refused(site):
    files(site, "jm/old/")
    del site.objects["jm/old/parts/1-T1.mp3"]
    with pytest.raises(publish.PublishError, match="parts/1-T1.mp3 is gone"):
        switch.copy_version(client_of(site), "jm", "laulu", {"prefix": "jm/old/"}, lambda m: None)


def test_an_operation_is_taken_only_by_the_list_and_version_it_names(site):
    op = plan(site)
    client = client_of(site)
    switch.attach(client, op)
    assert switch.made_by(client, "jm", "laulu", "jm/new/")["id"] == op["id"]
    # a copy of it under another list's or song's version (a moved folder) is not that list's way back
    site.objects[switch.journal("naiskuoro/new/")] = site.objects[switch.journal("jm/new/")]
    assert switch.made_by(client, "naiskuoro", "laulu", "naiskuoro/new/") is None
    assert switch.made_by(client, "jm", "toinen", "jm/new/") is None
