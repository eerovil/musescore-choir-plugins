"""Give a song on the site its missing verses: words, repeats and singing, on every list it is on,
its concert recordings following it to the new version (#530).

    .venv/bin/python add_verses.py <slug> --dry-run     # what would change; changes nothing
    .venv/bin/python add_verses.py <slug>               # sing it and switch every list at once
    .venv/bin/python add_verses.py <slug> --back        # the earlier version and its recordings

The song's cleaned score first gets the words of each verse on its own line and the repeats that
play them all (docs/pdf-to-practice-track.md). One run then:

1. Finds out what became of an earlier run that was cut off (switch.settle).
2. Copies the score and the song's settings into a temporary folder of its own, so an edit made in the app while
   it sings changes nothing here, and builds the new version from them, with the part names,
   shared staves, title, credits and voices of the version on the site.
3. Compares the two (score_export/compare.py). Other bars or tempo stop the run: the recordings
   would no longer be lined up. Other notes in the same bars (a later verse's rhythm) are asked
   about, with every recording of that list, as in step 4.
4. Checks that every bar has a line of words for each time it is played, and that each recording
   sings the verse bars as often and in the order the score plays them. Where one does not, the
   run stops on ASK: lines before singing; --asked goes on with the recordings it showed.
5. Sings (a song without sung parts on the site stays piano only), uploads, and points every
   list and its recordings at the new version in one step (song_app/switch.py).

With --new-bars a song whose verse is written out as bars of its own is let through step 3: each
recording is lined up again against the new version (reline.py) and asked about where that is
unsure; the switch moves each recording to its new cut with the lists (#532).

A run that stops before the last step has changed nothing; run it again with --resume to keep
what it sang. Its files go in one folder of the song's own, its owner's only (out_folder), with no
link of any kind in it, so nothing is written through a link to another file (#532).
"""
import argparse
import hashlib
import json
import os
import shutil
import signal
import sys
import tempfile
import time
import unicodedata

from lxml import etree

from src.score_export import compare, verses
from src.recordings import private
from src.sing_song import language_check, main as sing_song, progress
from src.sing_song import places as song_places
from src.sing_song import reline
from src.sing_song.main import log
from src.song_app import publish, state, switch

EXIT_ASK = 5   # recordings a person has to say yes to first
TRIES = 3      # uploads made anew because a recording was added or changed meanwhile


def site_rows(client, slug, only):
    """The song's row on each list this run is for."""
    rows = switch.read_rows(client, slug, only)
    missing = [c for c in only if c not in rows]
    if missing or not rows:
        sys.exit(f"{slug} is not on the site" + (f"'s {', '.join(missing)} list" if missing else ""))
    return rows


def prefixes(rows):
    return {choir: row["prefix"] for choir, row in rows.items()}


def one_song(rows):
    """The lists' parts, which have to be the same: the song is built and sung once."""
    kept = {choir: [{k: p.get(k) for k in ("name", "staff", "voices", "voice", "sung")} for p in row["parts"]]
            for choir, row in rows.items()}
    first = next(iter(kept.values()))
    if any(parts != first for parts in kept.values()):
        sys.exit(f"the song has other parts, voices or shared staves on some of its lists ({', '.join(rows)}): "
                 "do them apart with --only")
    return next(iter(rows.values()))["parts"]


def on_site(client, row, layout=()):
    """A live version as compare.differences() takes it. A row that does not say which staff each
    part is on (one published before the site's parts kept it) takes the staves from `layout`, the
    new version's parts, when its score draws the very same staves: each staff named by its parts
    joined with "/", as a shared staff is exported (#543). Otherwise the row is taken as it is."""
    musicxml = client.get(row["prefix"] + "score.musicxml")
    parts = row["parts"]
    if not any("staff" in p for p in parts) and _same_staves(musicxml, layout):
        where = {p["name"]: {k: p[k] for k in ("staff", "voices") if k in p} for p in layout}
        parts = [{**p, **where.get(p["name"], {})} for p in parts]
    return {"musicxml": musicxml, "timing": json.loads(client.get(row["prefix"] + "timing.json")), "parts": parts}


def _same_staves(musicxml, layout):
    """Whether this score's staves are the ones `layout` puts its parts on, staff by staff."""
    if not layout or not all("staff" in p for p in layout):
        return False
    names = {}
    for p in layout:
        names.setdefault(p["staff"], []).append(p["name"])
    drawn = [n or "" for n in etree.fromstring(musicxml).xpath("part-list/score-part/part-name/text()")]
    return sorted(names) == list(range(len(names))) and drawn == ["/".join(names[i]) for i in sorted(names)]


# ---------------------------------------------------------------------------
# What the run is made from
# ---------------------------------------------------------------------------
def freeze(slug, folder):
    """Copy what the new version is made from into `folder`, an empty folder of this run's own:
    (cleaned score, settings)."""
    with state.song_lock(slug):
        song = state.load(slug)
        if song is None:
            sys.exit(f"no song {slug!r} under songs/")
        source = song.cleaned_path()
        if source and not os.path.exists(source):
            source = unicodedata.normalize("NFC", source)   # .song.json may spell it NFD
        if not source or not os.path.exists(source):
            sys.exit(f"{slug} has no cleaned score")
        cleaned = os.path.join(folder, "cleaned.mscx")
        shutil.copyfile(source, cleaned)
        for name in (language_check.FILE, song_places.FILE):
            if os.path.isfile(os.path.join(state.song_dir(slug), name)):
                shutil.copyfile(os.path.join(state.song_dir(slug), name), os.path.join(folder, name))
        return cleaned, song.data


def freeze_words(pronounce, folder):
    """`pronounce` reading the choirs' files of readings from copies in `folder`, taken once and
    checked alike there: the singer reads the copies, and the fingerprint names them."""
    copies = []
    for i, path in enumerate(p for p in pronounce["CHOIR_WORDS"].split(os.pathsep) if p):
        copies.append(os.path.join(folder, f"choir-words-{i}.json"))
        shutil.copyfile(path, copies[-1])
    if len({json.dumps(sing_song.choir_words(c), sort_keys=True) for c in copies}) > 1:
        sys.exit("the choirs spell different words in choirs/<choir>.json: do each list with --only")
    return dict(pronounce, CHOIR_WORDS=os.pathsep.join(copies),
                SONG_PRONOUNCE=os.path.join(folder, song_places.FILE)), copies


def shared_groups(a, data, parts):
    """The staves the new version shares, as one canonical value: the site's when its parts name
    them, else the song's own staff_groups (None when unsaved: the page decides), and none for a
    folded score, whose staves bundle_from works out itself."""
    if any("staff" in p for p in parts):
        staves = {}
        for p in parts:
            if "staff" in p:
                staves.setdefault(p["staff"], []).append(p["name"])
        groups = list(staves.values())
    elif a.fold_divisi:
        return []
    else:
        groups = (data.get("publish") or {}).get("staff_groups")
        if groups is None:
            return None
    return sorted(sorted(g) for g in groups if len(g) > 1)


def fingerprint(a, folder, data, version, words, parts):
    """Names everything a version is made from, so that a second run knows its own work.
    `words` are the choirs' files of readings; `parts` the site's. The shared staves are named
    alike whether they came from the song's settings (a row naming no staff) or from the row the
    switch then wrote, so a second run of the same score still finds its own work (#543)."""
    digest = hashlib.sha256()
    for path in [os.path.join(folder, n) for n in ("cleaned.mscx", language_check.FILE, song_places.FILE)] + words:
        digest.update((state.file_fingerprint(path) or "none").encode())
    settings, record = data.get("publish") or {}, data.get("record") or {}
    digest.update(json.dumps([version, a.fold_divisi, a.lang_from, a.allow_silent, settings.get("gradual"),
                              [s.get(k) for s in (settings, record) for k in ("bpm", "tempo_changes")]],
                             sort_keys=True).encode())
    groups = shared_groups(a, data, parts)
    if groups != []:
        # none shared adds nothing, so that the key of such a version stays as it was
        digest.update(json.dumps(["staff_groups", groups]).encode())
    return digest.hexdigest()


def takes_song_staves(a, parts):
    """Whether build() shares the staves as the song's settings do: the site's parts name no staff,
    and the divisi lines are not folded (bundle_from reads no staff_groups for a folded score)."""
    return not a.fold_divisi and not any("staff" in p for p in parts)


def build(a, cleaned, data, title, out, parts):
    """The new version's bundle in `out`, with the parts as the site has them. A site row that says
    no part's staff leaves the shared staves to the song's settings (`staff_groups`), as its first
    publish had them (#543)."""
    staves = {}
    for part in parts:
        if "staff" in part:
            staves.setdefault(part["staff"], []).append(part["name"])
    folded = sing_song.folded_path(out, a.slug) if a.fold_divisi else None
    count = len(publish.score_parts(cleaned))
    if not folded and count != len(parts):
        sys.exit(f"the score has {count} parts and the version on the site {len(parts)}"
                 + (": if it was sung with its divisi lines folded, add --fold-divisi" if count > len(parts) else ""))
    manifest, groups = sing_song.bundle_from(
        cleaned, data, a.slug, title, out, folded, names=[p["name"] for p in parts],
        staff_groups=None if takes_song_staves(a, parts) else [names for names in staves.values() if len(names) > 1])
    with open(os.path.join(out, "score.musicxml"), "rb") as f:
        musicxml = f.read()
    with open(os.path.join(out, "timing.json"), encoding="utf-8") as f:
        timing = json.load(f)
    return manifest, groups, folded, {"musicxml": musicxml, "timing": timing, "parts": manifest["parts"]}


def sung_by(parts, data, score):
    """The (voice, credit) of each part, as the site's version has them. A version from before
    the site credited voices names none: its parts take the voice sing_song.py gives them."""
    unknown = [p["name"] for p in parts if p.get("voice") and p["voice"] not in sing_song.VOICES]
    if unknown:
        sys.exit(f"the site says a voice this singer does not have for {', '.join(unknown)}")
    if all(p.get("voice") for p in parts):
        return [sing_song.VOICES[p["voice"]] for p in parts]
    known = {f"#{i}": p["voice"] for i, p in enumerate(parts, 1) if p.get("voice")}
    voices = sing_song.voices_for(parts, (None, known), data.get("voicing"), sing_song.part_clefs(score, len(parts)))
    log("the site names no voice for " + ", ".join(f"{p['name']} (singing with {v[1]})"
                                                    for p, v in zip(parts, voices) if not p.get("voice")))
    return voices


def song_language(rows, data, folder, cleaned):
    """The language to sing in: the song's, which has to be the one its version was sung in."""
    lang = sing_song.song_language(folder, words=language_check.score_words(cleaned))
    for choir, record in publish.records(data.get("publish")).items():
        was = record.get("language")
        if choir in rows and record.get("prefix") == rows[choir]["prefix"] and was and was != lang:
            sys.exit(f"the version on {choir} is sung in {language_check.describe(was)}, and the song is now saved as "
                     f"{language_check.describe(lang)}")
    return lang


# ---------------------------------------------------------------------------
# What is said and asked before anything is sung
# ---------------------------------------------------------------------------
def spread(counts, what):
    """{bar: n} as "1-8 twice"-like words, in the bars' order."""
    bars = {}
    for bar, n in sorted(counts.items()):
        bars.setdefault(n, []).append(bar)
    return "; ".join(f"{what} {n}: bars {verses.bar_ranges(b)}" for n, b in sorted(bars.items())) or "none"


def describe(rows, old, new, recordings):
    log(f"lists: {', '.join(rows)}")
    for label, version in (("on the site", old), ("new", new)):
        log(f"{label}: {version['timing']['duration']:.0f} s; "
            f"{spread(verses.rounds(version['timing']), 'times played')}; "
            f"{spread(compare.word_numbers(version['musicxml']), 'lines of words')}")
    log(f"recordings that follow: {len(recordings)}"
        + "".join(f"\n  {r['choir']}: {r['name']}" for r in recordings))


def questions(client, recordings, score, verse_bars):
    """The recordings that may show the wrong verse over `score` (a timing), with why."""
    out = []
    for r in recordings:
        timing = json.loads(client.get(r["prefix"] + "timing.json"))
        doubts = verses.recording_doubts(timing, score, verse_bars)
        if doubts:
            out.append({**switch.cut(r), "name": r["name"], "doubts": doubts})
    return out


def ask(a, out, key, asked):
    """Stop on the recordings in `asked` unless --asked was given and an earlier run showed each
    of them, with the same doubts and for the same version (`key`)."""
    if not asked:
        return
    for q in asked:
        log(f"ASK: {q['choir']}, {q['name']}: " + "; ".join(q["doubts"]) + ". "
            + q.get("question", "Are its verses right? It moves to the new version as it is."))
    path = os.path.join(out, "asked.json")
    shown = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        shown = saved["asked"] if saved["key"] == key else []
    if a.asked and all(q in shown for q in asked):
        log("going on: --asked, and an earlier run showed these")
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"key": key, "asked": asked}, f, ensure_ascii=False)
    if not a.dry_run:
        print("nothing was changed: listen to the recordings above, then run again with --asked --resume",
              file=sys.stderr, flush=True)
        raise SystemExit(EXIT_ASK)


# ---------------------------------------------------------------------------
# The switch
# ---------------------------------------------------------------------------
def keep_records(op, choirs):
    """The song's own note of what each list serves, as a publish keeps it."""
    with state.song_lock(op["slug"]):
        song = state.load(op["slug"])
        if song is None:
            return
        pub = song.data.setdefault("publish", {})
        sites = publish.records(pub)
        for choir in choirs:
            record = op["records"].get(choir)
            if record:
                sites[choir] = record
            else:
                sites.pop(choir, None)
        pub.pop("site", None)
        pub["sites"] = sites
        song.save()


def switch_over(a, run_record, client, kind, key, rows, recordings, upload, record, check, cuts=None):
    """Upload a version for each list and point everything at them. `upload(choir)` gives a
    version, `record(choir, version)` the local record of it, and `check(recordings)` stops on
    the ones a person has to look at: asked again when a recording changed meanwhile.
    `cuts(versions, recordings)`, when given, puts up each recording's new cut and gives them as
    switch.operation takes them."""
    folder = os.path.join(progress.state_dir(a.slug), "switches")
    previous = publish.records((state.load(a.slug).data.get("publish")))
    for attempt in range(1, TRIES + 1):
        versions = {}
        for k, choir in enumerate(rows, 1):
            run_record.step("publishing", choir=choir, choir_index=k, choir_count=len(rows))
            versions[choir] = upload(choir)
        op = switch.operation(kind, a.slug, key, rows, versions, recordings, not a.only,
                              {c: record(c, v) for c, v in versions.items()},
                              {c: previous.get(c) for c in rows},
                              cuts(versions, recordings) if cuts else None)
        switch.attach(client, op)
        for choir, version in versions.items():
            switch.version_files(client, version["prefix"])
        switch.save(folder, op)
        try:
            went = switch.send(client, op)
            break
        except switch.Changed as e:
            if not e.recordings_only or attempt == TRIES:
                raise
            log(f"{e}. Reading them again.")
            recordings = switch.read_recordings(client, a.slug, prefixes(rows))
            check(recordings)
    keep_records(op, went)
    switch.save(folder, {**op, "settled": "done"})
    for choir in went:
        run_record.choir_outcome(choir, "published")
    moved_on = [c for c in rows if c not in went]
    if moved_on:
        log(f"{', '.join(moved_on)}: another version was published right after the switch; "
            "its record is left alone.")
    log(f"{', '.join(went) or 'no list'}: switched, with {len(recordings)} recordings")


def add(a, run_record, client, out):
    """The new verses: steps 2 to 5 above. What they are made from is copied into a folder this
    run makes for itself, outside out_folder, and takes away when it ends however it ends: nothing in
    out_folder is taken for the run's own by its name (#530)."""
    with tempfile.TemporaryDirectory(prefix=f"verses-{a.slug}-", ignore_cleanup_errors=True) as folder:
        made_from(a, run_record, client, out, folder)


def made_from(a, run_record, client, out, folder):
    rows = site_rows(client, a.slug, a.only)
    parts = one_song(rows)
    is_sung = any(p.get("sung") for p in parts)
    pronounce = sing_song.pronounce_env(a.slug, list(rows))
    cleaned, data = freeze(a.slug, folder)
    pronounce, words = freeze_words(pronounce, folder)
    key = fingerprint(a, folder, data, run_record.record["version"] if is_sung else None, words, parts)
    made = [switch.made_by(client, choir, a.slug, row["prefix"]) for choir, row in rows.items()]
    if all(op and op["input"] == key for op in made):
        log(f"nothing to do: {', '.join(rows)} already {'has' if len(rows) == 1 else 'have'} "
            "the version made from this score")
        return
    if is_sung:
        lang = song_language(rows, data, folder, cleaned)
        sing_song.find_singer()

    sing_song.clear_bundle(out)
    manifest, groups, folded, new = build(a, cleaned, data, next(iter(rows.values()))["title"], out, parts)
    voices = sung_by(parts, data, folded or cleaned) if is_sung else []
    wrong, live, changed = [], {}, {}
    for choir, row in rows.items():
        live[choir] = on_site(client, row, new["parts"])
        stops, other, notes = compare.differences(live[choir], new)
        if a.new_bars and stops and stops[0].startswith(compare.OTHER_BARS):
            # another bar count is what --new-bars is for: every recording is lined up with it again.
            # compare says nothing else then; any other stop, and other notes in as many bars, still count
            notes = stops + notes
            stops = []
        wrong += [f"{choir}: {line}" for line in stops]
        if other:
            changed[choir] = other
        for line in notes:
            log(f"{choir}: {line}")
    if wrong:
        sys.exit("the new score is not the same music as the version on the site, so its recordings could "
                 "not follow it. Nothing was changed.\n  " + "\n  ".join(wrong))
    words = verses.word_lines(folded or cleaned)
    bad = verses.wrong_lines(words, verses.rounds(new["timing"]))
    if bad:
        sys.exit("a bar needs a line of words for each time it is played (or one line, sung every time). "
                 "Nothing was changed.\n  " + "\n  ".join(bad))
    for line in verses.sung_every_time(words, verses.rounds(new["timing"])):
        log(f"look: {line}")

    relined = {}   # each recording's line-up with the new bars, by its cut

    def check(found):
        asked = [{"choir": choir, "name": "the notes", "doubts": lines,
                  "question": "Are these a later verse's notes, with verse 1's as they were? "
                              "The bars and the tempo are the same."} for choir, lines in changed.items()]
        if a.new_bars:
            return line_up(a, client, out, key, approval, found, relined, asked)
        doubted = questions(client, found, new["timing"], verses.verse_bars(words))
        for r in found:
            if r["choir"] in changed and not any(switch.cut(q) == switch.cut(r) for q in doubted):
                # its bars still line up; whether it sings the new notes only a listen tells
                doubted.append({**switch.cut(r), "name": r["name"], "doubts": ["the notes changed"],
                                "question": "Does it still sing with the score? It moves to the new version as it is."})
        ask(a, out, approval, asked + doubted)
    # a yes is to this score against these live versions: a list published again asks again
    approval = key + " against " + publish.lists_param(prefixes(rows))
    recordings = switch.read_recordings(client, a.slug, prefixes(rows))
    describe(rows, next(iter(live.values())), new, recordings)
    for r in switch.read_recordings(client, a.slug, prefixes(rows), hidden=True):
        log(f"{r['choir']}: {r['name']} is hidden already, lined up with an earlier version, and stays so: "
            "line it up again to show it")
    check(recordings)
    if a.dry_run:
        log("dry run: nothing was changed")
        return

    if is_sung:
        for c in song_places.stale(song_places.load(folder), cleaned):
            log(f"pronunciation: the reading chosen for {c.get('word')!r} at bar {c.get('bar')} has no such "
                "word there any more; choose it again on the song page")
        run_record.step("bundle", language=lang)
        work = os.path.join(out, "work")
        os.makedirs(work, exist_ok=True)
        sing_song.sing_bundle(a, run_record, manifest, cleaned, out, work, voices, lang, groups, pronounce)
    bundle = sing_song.made_bundle(out, manifest, voices)
    against = state.file_fingerprint(cleaned)

    def upload(choir):
        row = rows[choir]
        return publish.upload_version(client, choir=choir, slug=a.slug, title=row["title"], bundle=bundle,
                                      credits={c: row[c] or "" for c in publish.CREDITS}, log=log)

    def record(choir, v):
        out = {"choir": choir, "slug": a.slug, "version": v["version"], "prefix": v["prefix"], "at": time.time(),
               "files": v["files"], "parts": [p["name"] for p in v["parts"]], "duration": v["duration"],
               "credits": v["credits"], "sung": is_sung, "published_against": against}
        return {**out, "singer_version": run_record.record["version"], "language": lang} if is_sung else out
    def cuts(versions, found):
        moved = []
        for r in found:
            new_cut = reline.upload(client, r, relined[json.dumps(switch.cut(r))], versions[r["choir"]]["prefix"], a.slug)
            moved.append({"choir": r["choir"], "id": r["id"], "new": new_cut,
                          "old": {k: r[k] for k in ("prefix", "content", "duration")}})
        return moved
    switch_over(a, run_record, client, "verses", key, rows, recordings, upload, record, check,
                cuts if a.new_bars else None)


def line_up(a, client, out, key, approval, found, relined, asked=()):
    """--new-bars: line each recording up with the new bundle in `out`, keeping each line-up in
    `relined` by its cut. One that failed stops the run, and no --asked goes past it; one whose
    line-up asks is asked about, bound to that very line-up (its key and its timing's hash)."""
    asked, failed = list(asked), []
    unknown = set(a.form) - {f"{r['choir']}/{r['id']}" for r in found}
    if unknown:
        sys.exit("--form names no recording of this song: " + ", ".join(sorted(unknown))
                 + ". Nothing was changed.")
    for r in found:
        done = relined.get(json.dumps(switch.cut(r)))
        if done is None:
            try:
                done = reline.line_up(client, r, out, key, out, a.form.get(f"{r['choir']}/{r['id']}"))
            except reline.Failed as e:
                failed.append(f"{r['choir']}, {r['name']}: {e}")
                continue
            relined[json.dumps(switch.cut(r))] = done
        log(f"{r['choir']}, {r['name']}: lined up with the new score, sung as {done['form']}; "
            f"listen: {os.path.join(done['folder'], 'cut', 'check.wav')}")
        if done["asks"]:
            asked.append({**switch.cut(r), "name": r["name"],
                          "doubts": [line[len("ASK:"):].strip() for line in done["asks"]],
                          "question": f"Listen to {os.path.join(done['folder'], 'cut', 'check.wav')}: "
                                      "the clicks on the right should fall on the bar lines.",
                          "line-up": done["key"], "timing": done["timing"]})
    if failed:
        for q in asked:
            log(f"ASK: {q['choir']}, {q['name']}: " + "; ".join(q["doubts"]))
        sys.exit("a recording could not be lined up with the new score, so nothing was changed:\n  "
                 + "\n  ".join(failed))
    ask(a, out, approval, asked)


def back(a, run_record, client, out):
    """The version this command replaced, copied into a fresh folder, and its recordings with it."""
    rows = site_rows(client, a.slug, a.only)
    made = {choir: switch.made_by(client, choir, a.slug, row["prefix"]) for choir, row in rows.items()}
    for choir, op in made.items():
        if op is None:
            sys.exit(f"the version on {choir} was not made by this command, so there is no way back from it here")
        if op["kind"] == "back":
            sys.exit(f"{choir} is already back at its earlier version")
    earlier = {choir: op["lists"][choir]["old"] for choir, op in made.items()}
    for row in earlier.values():
        switch.version_files(client, row["prefix"])
    key = ("back to " + ", ".join(row["prefix"] for row in earlier.values())
           + " from " + ", ".join(row["prefix"] for row in rows.values()))

    # a list switched with --new-bars: each recording goes back to the cut it had
    cut_back = {(c["choir"], c["id"]): c for choir, op in made.items() for c in op.get("cuts") or []
                if c["choir"] == choir}
    relined = {choir for choir, op in made.items() if "cuts" in op}   # switched with --new-bars, recordings or not

    def check(found):
        for c in cut_back.values():
            # the old cut must still be there to go back to
            have = {o["key"][len(c["old"]["prefix"]):] for o in client.list(c["old"]["prefix"])}
            gone = [name for name in reline.FILES if name not in have]
            if gone:
                sys.exit(f"{c['choir']}/{c['id']}: {c['old']['prefix']} has no {', '.join(gone)} any more, "
                         "so it cannot go back; nothing was changed")
        later = [r for r in found if r["choir"] in relined
                 and (cut_back.get((r["choir"], r["id"])) or {}).get("new", {}).get("content") != r["content"]]
        if later:
            sys.exit("lined up with the new bars since the switch, so it cannot go back with them; nothing was "
                     "changed: " + ", ".join(f"{r['choir']}, {r['name']}" for r in later))
        asked = []
        for choir, row in earlier.items():
            if choir in relined:
                continue
            # what came along from the earlier version goes back to it as it is
            later = [r for r in found if r["choir"] == choir and switch.cut(r) not in made[choir]["recordings"]]
            if later:
                now = on_site(client, rows[choir])
                was = on_site(client, row, now["parts"])
                lines = {bar for bar, n in compare.word_numbers(was["musicxml"]).items() if n > 1}
                doubted = questions(client, later, was["timing"], lines)
                stops, other, _ = compare.differences(now, was)
                if stops or other:
                    # made against other notes: whether it sings with the earlier ones only a listen tells
                    doubted += [{**switch.cut(r), "name": r["name"], "doubts": ["the notes changed"],
                                 "question": "Does it still sing with the earlier score? It moves back as it is."}
                                for r in later if not any(switch.cut(q) == switch.cut(r) for q in doubted)]
                asked += doubted
        ask(a, out, key, asked)
    recordings = switch.read_recordings(client, a.slug, prefixes(rows))
    for choir, row in earlier.items():
        log(f"{choir}: back to {row['prefix']} ({row['duration']:.0f} s), with "
            f"{sum(r['choir'] == choir for r in recordings)} recordings")
    check(recordings)
    if a.dry_run:
        log("dry run: nothing was changed")
        return

    def record(choir, v):
        was = made[choir]["previous"].get(choir)
        return was and {**was, "version": v["version"], "prefix": v["prefix"], "files": v["files"], "at": time.time()}
    switch_over(a, run_record, client, "back", key, rows, recordings,
                lambda choir: switch.copy_version(client, choir, a.slug, earlier[choir], log), record, check,
                (lambda versions, found: [{"choir": r["choir"], "id": r["id"],
                                           "old": cut_back[(r["choir"], r["id"])]["new"],
                                           "new": cut_back[(r["choir"], r["id"])]["old"]}
                                          for r in found if r["choir"] in relined]) if relined else None)


def out_folder(slug):
    """Where a run's files go: the bundle, its asked.json and the line-ups kept for listening."""
    return os.path.abspath(os.path.join(progress.state_dir(slug), "verses"))


def run(a, run_record):
    if a.remote_only and not (os.environ.get("REMOTE_RUNNER") or "").strip():
        sys.exit("--remote-only needs REMOTE_RUNNER in .env")
    out = private.private_folder(out_folder(a.slug))    # outside every copy of this public repository
    client = sing_song.site_client()
    if not a.dry_run:
        switch.settle(client, os.path.join(progress.state_dir(a.slug), "switches"), a.slug, keep_records, log)
    (back if a.back else add)(a, run_record, client, out)


def main(argv=None):
    signal.signal(signal.SIGTERM, sing_song.stop_on_term)
    from dotenv import load_dotenv
    load_dotenv(os.path.join(sing_song.ROOT, ".env"))
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("slug")
    ap.add_argument("--dry-run", action="store_true",
                    help="say what would change and ask what would be asked; change nothing on the site or the song")
    ap.add_argument("--back", action="store_true",
                    help="put back the version this command replaced, with its recordings")
    ap.add_argument("--only", metavar="CHOIR", action="append", default=[],
                    help="only this list (repeatable); without it every list the song is on")
    ap.add_argument("--new-bars", action="store_true",
                    help="the new score may have other bars (a verse written out as bars of its own): every "
                         "recording is lined up with it again, and the song switches only when each one passes")
    ap.add_argument("--form", metavar="CHOIR/ID=FORM", action="append", default=[],
                    help="with --new-bars: the bars this recording sings, in order (align.py's --form), instead "
                         "of the order find.py hears (repeatable)")
    ap.add_argument("--asked", action="store_true",
                    help="go on with the recordings an earlier run showed on its ASK: lines")
    ap.add_argument("--resume", action="store_true", help="keep the lines an earlier run already sang")
    for flag in ("--cpu", "--remote-only", "--fold-divisi", "--allow-silent"):
        ap.add_argument(flag, action="store_true", help="as in sing_song.py")
    ap.add_argument("--lang-from", action="append", metavar="LANG:WORD[,WORD...]", help="as in sing_song.py")
    a = ap.parse_args(argv)
    forms = [f.partition("=") for f in a.form]
    if any(not sep or "/" not in name or not form for name, sep, form in forms):
        ap.error("--form is CHOIR/ID=FORM, as jm/kevatkonsertti-2026=1-33,20-35")
    if forms and not a.new_bars:
        ap.error("--form is for --new-bars")
    a.form = {name: form for name, _, form in forms}
    sing_song.check_slug(a.slug)
    song_dir = state.song_dir(a.slug)
    if not os.path.isdir(song_dir):
        sys.exit(f"no song {a.slug!r} under songs/")
    lock = progress.run_lock(a.slug)
    if lock is None:
        print(sing_song.another_run(a.slug), file=sys.stderr)
        raise SystemExit(sing_song.EXIT_ANOTHER_RUN)
    run_record = progress.Run(song_dir, a.only, progress.singer_version(), remote=a.remote_only,
                              sing=not a.back, kept=not a.dry_run)
    try:
        run_record.step("bundle")
        try:
            run(a, run_record)
        except publish.PublishError as e:
            sys.exit(str(e))
    except SystemExit as e:
        run_record.finish("recordings to check: see the run's ASK lines" if e.code == EXIT_ASK
                          else sing_song.failure(e.code) if e.code not in (None, 0) else None)
        raise
    except BaseException as e:
        run_record.finish(f"{type(e).__name__}: {e}")
        raise
    finally:
        os.close(lock)
    run_record.finish()
