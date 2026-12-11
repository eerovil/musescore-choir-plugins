# From a PDF to a practice track (agents)

What to do when someone hands you sheet music and says "build me a practice track from this
PDF". The result is one sung MP3 per part, plus the score and its MIDI, in a folder. Putting it
on a stemmanauhat site is a last, optional step.

Ask the person only two things: a bar you cannot read off the page with confidence (show them
the bar and the crop), and where to publish (and whether to at all). Decide everything else
yourself.

## 0. The machine

- `.venv` with `pip-requirements.txt`, MuseScore 3 (`MUSESCORE_CLI_PATH`), poppler, ffmpeg:
  `scripts/setup.sh`, then `./song.py --check`.
- homr, which reads the notes off the page: `scripts/install-homr.sh`.
- The singer and its voices: download the UFR DiffSinger pack's zip by hand from
  <https://utaufrance.com/telechargement-du-pack-diffsinger-ufr/> (a Google Drive link, no
  sign-up; its terms forbid re-hosting it), then `scripts/install-singer.sh <the .zip>`. It
  installs the singer (on an NVIDIA card when there is one, else the processor), copies what
  the singer reads from the pack (made for OpenUtau) into a folder of `core/`, `dsdur/` and
  `tiger/`, and sets `UFR_DIR` in `.env` to that folder. The folder the zip unzips to works
  as the argument too.
- The app running: `./song.py --no-browser` prints its address. Every step below is a call to
  it; `$APP` is that address (`http://127.0.0.1:8000`, or the next free port).

A step that runs a job (scan, clean) answers `{"started": true}` at once. It is done when
`GET $APP/api/songs/<slug>` shows `jobs.<kind>.status` as `succeeded` (or `failed`, with the
error in its log). Nothing tells you when it ends, so look once after about as long as it
takes: a clean is seconds, a scan about 20 seconds a system on a graphics card.

## 1. Make the song and read the page

```bash
curl -F name="Song name" -F per_system=true -F voicing=mixed -F pdf=@song.pdf $APP/api/songs
```

`voicing` is `men`, `women` or `mixed`; the reply names the song's `slug`. Then:

1. `POST $APP/api/songs/<slug>/find-systems` with `{}`: the printed systems, as bands on the
   pages, each `{"index", "page", "top", "bottom"}` with `top` and `bottom` as fractions of the
   page's height (0 is its top). Look at each page (`GET .../page/<n>`) and correct a band that
   cuts a staff or the words under it.
2. `PUT $APP/api/songs/<slug>/bounds` with `{"systems": [...]}` from that reply.
3. `POST $APP/api/songs/<slug>/scan`: homr reads every system. A system that failed is listed
   in the scan log; scan again to read only the ones missing.
4. Count each system's bars on the page against the scan's, **staff by staff**: the scan can
   add an empty bar to one staff only and push that staff's later bars one bar late inside the
   system. Section 3 puts it back with `bar` and `delbar` fixes.

## 2. Name the parts and clean

`GET $APP/api/songs/<slug>/systems` lists, per printed system, the staves and how many lines
each carries: `{"grid": [{"system", "measure_start", "measure_end", "staves": [{"staff_id",
"lines", ...}]}]}`. Name each staff's lines, top first, keyed by that `system` (the first is
`0`) and `staff_id` (the first is `1`):

```bash
curl -X PUT -H 'content-type: application/json' $APP/api/songs/<slug>/systems \
  -d '{"0": {"1": "S1,S2", "2": "A1,A2", "3": "T1,T2", "4": "B1,B2"}, "1": {...}}'
```

The page pictures (`GET .../system/<n>`) and the clean's log count systems from 1 instead.

A blank staff takes the previous system's answer; `-` names nothing there. Name parts S/A/T/B
plus a number (`S1`, `A2`): the singer's voice is chosen by that first letter. Then `POST
.../clean`.

- A line a page divides further for a few bars is its part's name plus a letter after the
  number (`A1b`, not `Ab`): in bars where the staff prints one line it sings the part's notes,
  and `--fold-divisi` (step 6) folds it into its part's track. A staff that prints two-note
  chords most of the way is named that way (`A1,A1b`) from its first system, or the lettered
  line copies whole chords and every note is sung twice.
- Two parts printed in unison on one staff (an intro on an `S A` and a `T B` staff) cannot be
  named: name the upper part, then copy its bars to the other with `bar` fixes (step 3).

## 3. Check every bar against the page

The scan gets most notes right and some wrong; a practice track with a wrong note teaches it.

- `GET .../bar?staff=<n>&measure=<m>` reads a bar of the cleaned score, where `staff` counts
  the cleaned score's staves, one per part, top first (`GET .../bar` lists them); `GET
  .../system/<n>` is the page's picture of that system. Compare them bar by bar, part by part.
- `GET .../problems` lists the bars homr itself doubted (`⚠`), with its other readings.
- Every correction is an entry in the song's `fixes.json`, then `POST .../clean` again. A hand
  edit to the cleaned score is lost at the next clean. `docs/guide/fixes-json.md`
  describes each kind of entry (`bar`, `slur`, `tie`, `delbar`, ...) and the mistakes agents
  made with them.
- An `unmark` entry, saying what you checked, takes off a `⚠` homr put on a bar that is right.
- A bar MuseScore refused and reset to a rest is matched against its reading *before* the
  reset: its `from` is the `scanned_from` of that bar's `text` entry in `fixes.json`, not what
  `/bar` shows. A `bar` fix cuts ties coming into the bar, so add the previous bar's tie again
  after it. A `tie`, `slur` or `unslur` after a `bar` fix in the same bar takes as `from` what
  that fix wrote, and a `delbar` takes a `from` per staff (`[["whole:R"], ["measure:R"], ...]`)
  when the staves read differently. A bar the scan gave the wrong length (`len` on the
  Measure) takes three steps: `bar` every staff to the same rest, `barlen`, then `bar` each
  staff again with `from: ["measure:R"]`. Check lengths, time signatures and voltas in the
  cleaned `.mscx` too.
- Check the play order, not only the signs: after `sing_song.py <slug> --no-sing`, the bundle's
  `/var/tmp/practice-<slug>/timing.json` `points` are `[seconds, bar index from 0, beat]` in played order. A repeat inside a
  repeat with endings (Karjalan laulu, eeron-omat-taskit #292: `|: 1-6 :|` inside
  `|: 1-16 :|`, whose "1.-5." and "6." endings follow bar 11) cannot be written with repeat signs: on the second time
  through, MuseScore 3 skips the outer "1." ending whatever the repeat counts. Write it as
  D.C. al Coda with `marker` and `jump` entries (`play_repeats: true`) instead.
- Triplets and slurs are what the scan gets wrong most. A slur decides which notes share a
  syllable, so a missing one shows up as a lyric that does not fit (next step).

## 4. Words

Read the words off the page (text a scan or a PDF's text layer gives is often garbled). Write
one block per printed system, and in it one line per part, naming the part (`lyric_json_prompt.txt`
describes every field):

```json
[{"measure_start": 1, "lyrics": [
   {"staff_number": 1, "text": "Kun mi-nä o-len", "parts": ["S1"]},
   {"staff_number": 1, "text": "Kun mi-nä o-len", "parts": ["S2"]}]},
 {"measure_start": 5, "lyrics": [...]}]
```

and send it as a string: `POST $APP/api/songs/<slug>/lyrics` with `{"json": "<that JSON>"}`.

Hyphens join a word's syllables; `_` is a note with no syllable. The reply's `mismatches` say
where a line has too many or too few syllables for the notes: too many means the reading is
wrong, one or two too few usually a slur the scan dropped (fix the score, step 3). A sentence
spoken on one held chord is one syllable: join its words with `‿`. A page that prints a syllable
under each note of a slurred pair ("wa - ah") uses the slur for phrasing only: take it out with
`unslur`, which shows up as one too many syllables.

**Every verse the page prints in the language the song is sung in goes in, and the score plays them
all**, the piano as well as the sung parts. A second verse under a repeated passage is a second
entry with `"verse": 2`; the singer sings it on the second pass, and the site shows it then. So the
repeat has to play as many times as there are verses (a `repeat` entry in `fixes.json`, step 3).
Words count bar by bar: the first time through a bar sings its line 1, the second time line 2.

- A verse that itself holds a repeat plays its bars twice a verse. Two verses then need four lines
  in those bars: if both times have the same words, write them on both lines.
- A bar with one line of words, such as a refrain, needs no more: that line is sung every time.
- Two voices on one staff count apart, so the lower voice's words are not a second verse.

The `bundle:` step warns "a verse is written but not heard" when a bar has more lines than times
it is played.

A clean writes the score afresh **without the words**. After every `POST .../clean` that comes
after this step, send the same lyrics JSON again (`songs/<slug>/lyrics.json` holds it). Otherwise
`sing_song.py` stops with "<part> has no lyrics to sing" (#292).

## 5. Tempo, names, credits

```bash
curl -X POST -H 'content-type: application/json' $APP/api/songs/<slug>/publish-settings \
  -d '{"bpm": 92, "tempo_changes": [{"measure": 17, "bpm": 72}],
       "credits": {"composer": "...", "lyricist": "...", "arranger": "..."}}'
```

A cleaned score has no tempo of its own, so give the printed one. A page that prints only
words ("Reggae", "Tempo 2, slower") leaves the number to you: pick one that suits the style, and
say which you picked when you hand the song over. A printed swing marking is a `swing` entry in
`fixes.json` per marked bar.

## 6. Sing it

```bash
.venv/bin/python sing_song.py <slug>
```

It builds the score, MIDI and timing, checks every part's notes against the MIDI, sings each
part and writes `/var/tmp/practice-<slug>/` (`--out` moves it): `parts/<n>-<Name>.mp3` (a `/`
in a name becomes `_`), `score.musicxml`, `score.mid`, and its working files in `work/`. A few
minutes on a graphics card, much longer on the processor. MuseScore needs a screen even to
export: run it in the desktop's session, or with its `DISPLAY` and `XAUTHORITY` set.

- The language of the words is saved with the song, in `songs/<slug>/language.json` (#484): set
  it on the New song form or the song's Start panel, or give `--lang en|de|sv|la|et|no|fi` once and
  the run saves it. Later runs sing in the saved language; a `--lang` that differs stops the run
  unless `--change-lang` is given too. A song with no saved language is sung as Finnish only if
  its words look Finnish: when 15% or more of its distinct words (at least 3) do not, the run stops and asks
  for `--lang`. Estonian and some Swedish words look Finnish to that check, so save their
  language. English "I", "ow" and "oy" sounds (child, now, boy) are sung as two vowels;
  `DIPH` (default 0.5) is the share of the note the first one takes.
- Two languages: `--lang-from fi:Word,...` names the
  first word of each stretch (it stops and lists the words it thinks you missed).
- An English word the dictionary reads two ways ("wind" the breeze or the clock's, "read",
  "live", "tear", "bow", "lead"): the song page's Publish stage has a **Pronunciation** list
  (open it; it takes a few seconds). It shows every place a part sings such a word, with its
  line, and the readings spelled out ("wind", as in sit / "wynd", as in find). Choose the reading
  at a place, or for the word everywhere in the song, and save. Until one is chosen the
  dictionary's first is sung. The choices are kept in `songs/<slug>/pronounce.json`, by place
  (bar, the beat the word starts on, word), for every part singing the word there together and
  on every pass through the bar; a part entering later on the same word has a place of its own. After a score edit
  the list and the sing run name any choice whose word is no longer at its place.
- A word in any language g2p sings (English, German, Swedish, Latin, German-style Latin,
  Estonian) can be given a reading in the voice's own sounds (`it/k it/w it/a`), in the
  Pronunciation list's "reading in voice sounds" box. Pick the language the word is **sung in**
  (a Latin refrain in a Finnish song is Latin); the pack's sounds for it are listed beside the box.
  English readings may also be ARPAbet (`R EH1 D`), never a mix of the two. A reading is used
  only by the run of its own language; the sing run logs each saved reading no run used
  ("a saved reading was not used: ...").
- Latin sung the German way (soft c as "ts", h sounded, qu as "kv"): set the song's language to
  **Latin (German style)**, `--lang la-de`, or `--lang-from la-de:Word` for a stretch.
- A word a choir says its own way, in every song: `choirs/<choir>.json`, read for each
  `--publish <choir>`, as a sound-alike spelling: `{"pronounce": {"harvest": "har-vist"}}`.
  A place chosen on the song page wins over it. A spelling that gives a sound the voice lacks
  stops the run, naming the word and the file. Choirs whose files differ need a run each: one
  run sings once for all its `--publish` choirs.
- A part name that does not start with S, A, M, T or B: `--voice LYSE` (high) or `--voice REMY`
  (low) for every part.
- A stopped run: the same command with `--resume` sings only the lines not finished.
- Lettered divisi lines (`A1b`, step 2): `--fold-divisi` sings each into its part's track
  instead of a track of its own.
- `--cpu` sings on the processor even when there is a graphics card.
- It stops before singing when a note's syllable would be sung as no sound at all (only stops,
  no vowel or held sound) and lists them by part and bar: change the words, or `--allow-silent`.
  A bare "kk" or "t" is sung as the consonant and a short "uh".

Check the result before publishing. The run stops by itself when a part's notes do not match the
MIDI. It does not check the words: each line's syllables, in the order they are sung, are in
`work/p<n>-*.json` (`syl`), and a second verse should come on the repeat. Every MP3 should last
the length the `bundle:` line gives. Listening to a part is the best check of all.

### Where heavy work runs

Reading a scan and singing run on this machine: on its graphics card when the installers found
an NVIDIA one, else on the processor. Nothing needs setting for that.

Another machine can take some of it. Set `REMOTE_RUNNER` in `.env` to a command; the app runs
`<runner> read-band <image> <out dir> <homr venv> <homr flags...>` for each scanned system, and
`sing_song.py` runs `<runner> sing-line <line.json> <out.wav> <voice>` for lines while this
machine sings others. Exit 0 with the file written means done; anything else and it is done
here. The one runner shipped is `src/kube_runner/runner.py`, for a node with an NVIDIA card in
a Kubernetes cluster: set `REMOTE_KUBE_CONTEXT` to its kubectl context. Its first job builds the
venv there (minutes), and the first line copies the voices from `UFR_DIR`.

**Any machine you can `ssh` into can sing** with `scripts/ssh-runner.sh` (it sings only; scanned
bands are read here). On that machine, clone this repository, run `scripts/install-singer.sh
<the voice pack zip>` there (download the pack onto it yourself: its terms forbid copying it
around), and check `ssh <host> true` works without a password prompt. Then in `.env` here:

```bash
REMOTE_RUNNER=scripts/ssh-runner.sh
SSH_RUNNER_HOST=user@host            # or a ~/.ssh/config name
# SSH_RUNNER_SING_VENV, SSH_RUNNER_UFR_DIR: only if not install-singer.sh's defaults there
# SSH_RUNNER_ENV="GPU=1"             # settings for the singer there only
```

Each line goes over with this checkout's `sing_ufr.py`, so the two machines cannot sing with
different rules; the song's own settings (its language and so on) go with it, while the voices'
folder, the card and the provider are the other machine's. A rented GPU machine works the same
way: install the singer and the voice pack on it, and point `SSH_RUNNER_HOST` at it.

**The singer's provider** is `SING_PROVIDER`: `cpu`, `cuda` (what `GPU=1` meant), or `coreml`,
which tries Apple's CoreML and falls back to the processor, saying so in the log. The log names
each model's provider. CoreML has not been measured: time it on one phrase with `--try PART:A-B`
against `SING_PROVIDER=cpu`, listen to both, and report the numbers on the issue.

## 7. Publish (optional)

Ask the person which list it goes on. With the site's Cloudflare keys in `.env`
(`CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`, `STEMMANAUHAT_D1_DATABASE_ID`):

```bash
.venv/bin/python sing_song.py <slug> --publish <choir>
```

Give it the same options as the run you checked, plus `--resume`, and it publishes those
tracks without singing them again.

A part name the site's voice tree does not know stops it; ask the person where it goes and pass
`--place "Name=<id>"`, `--place "Name=-"` (no place) or `--place "Name=^<parent>"` (a new place
under one). Publishing again makes a new version and takes the old one away. Never publish
piano-only (`--no-sing`) over a sung song.

## 8. Missing verses in a song already on the site

Publishing a song again hides its concert recordings, so a song that only lacks verses goes through
`add_verses.py` instead (#530). Put the words and repeats in as in steps 3 and 4, change no bar or
tempo, and then:

```bash
.venv/bin/python add_verses.py <slug> --dry-run    # what would change; changes nothing
.venv/bin/python add_verses.py <slug>              # sing, upload and switch every list at once
.venv/bin/python add_verses.py <slug> --back       # the earlier version and its recordings
```

- It takes the part names, shared staves, title, credits and voices from the site.
- It stops, changing nothing, when bars, their lengths or tempo differ from the version on the site,
  or when a bar is played another number of times than it has lines of words.
  A song that writes one verse's round out as bars of its own changes its bar count: run it with
  `--new-bars`. It then lines every recording up again against the new version
  (`src/sing_song/reline.py`: find.py for the sung order, then `align.py --published-cut` on the
  recording's own audio, kept byte for byte), under `lineups/` in the run's folder,
  `~/.local/state/musescore-choir-plugins/sing/<slug>/verses/` (its owner's only; any link in it,
  or the folder itself a link, stops the run). A doubtful find, a sung
  order other than the score's, or an `ASK:` from align stops the run with a `check.wav` to
  listen to; `--asked` goes on with exactly those line-ups. `--form CHOIR/ID=1-9,1-9` gives a
  recording's sung bars by hand. A line-up that fails stops the run and `--asked` does not pass
  it. The song switches only when every recording is lined up; `--back` puts the old cuts back,
  and stops if a recording was lined up again since (#532).
- Notes added or changed for a later verse (its own rhythm, in the same bars) stop it on an
  `ASK: <list>, the notes:` line, with each recording of that list: check that verse 1's notes are
  as they were and listen to the recordings with the new score, then run again with `--asked`.
  A yes holds only for the versions the lists served when it was asked: a list published again
  meanwhile asks again. `--back` asks the same about a recording made after the switch.
- `look:` lines name bars whose one line is sung every time though another voice has
  more lines, or whose only line is stored on a later verse. Check that it is a refrain or a second
  voice, not a missing verse.
- `ASK:` lines (exit 5) name recordings that may show the wrong verse, because the choir sang the
  verses another number of times or in another order than the score plays them. Listen, then run it
  again with `--asked --resume`. The recording moves as it is; if its verses are wrong, line it up
  again (`docs/recording-to-score.md`).
- Every list and its recordings change in one step at the end. A run cut off before that has changed
  nothing: run it again with `--resume`.
- `--only <choir>` does one list. A song sung with `--fold-divisi` needs it here too.

## Adding a language variant

A variant is a language sung like another with a few sounds changed, as `la-de` is Latin with
German consonants. Everything about it is one entry in `src/sing_song/languages.py`:

```python
"la-de": {"name": "Latin (German style)", "base": "la",
          "rules": {"h": ["de/h"], "c+front": ["de/ts"], ...}, "words": {}},
```

- `base` is the language it follows. Every field it leaves out (`g2p`, `vowels`, `prefixes`,
  `finnish_look`) is its base's, and its `rules` are laid over the base's table, so the base
  itself sings as before.
- A rule key may end in `+front`: it applies only before e, i, y, ä, ö, é, ae or oe.
- `words` holds whole-syllable readings, used before any rule.
- `prefixes` lists the sound prefixes a reading may use (`it/`, `de/`); give it only when the
  variant's rules use a prefix the base does not have.

Nothing else needs a list: the app's language selects, `--lang`, `--lang-from`, the Finnish-word
check and the re-sing list all read `languages.py`. A later singer change naming the base (in
`SINGER_CHANGES`) re-sings the variant's songs too. Run `src/sing_song/tests/test_main.py` and `test_g2p.py` (the first
checks every rule sound has one of the language's prefixes), then sing a phrase with
`--try` and listen.

## Re-singing after the singer changed (#453)

`SINGER_VERSION` in `src/sing_song/sing_ufr.py` is bumped whenever the singing rules change, and
each sung publish records the version it was sung with. The song app's song list then says, per
song, the choirs it still needs a re-sing in (the site's sung listings not published with the
current version), and `GET /api/resing` gives the same list. Re-sing a song with one run that
publishes to every choir it needs:

```bash
.venv/bin/python sing_song.py <slug> --waiting --publish jm --publish public   # when queueing it
.venv/bin/python sing_song.py <slug> --publish jm --publish public            # the job itself
```

The run writes how it is going to `songs/<slug>/.sing-run.json` (waiting, building, singing part
i of n, publishing, done, failed with the reason), which the song list shows and re-reads every
10 s while a run is waiting or going (every minute otherwise). `--resume` sings again any line an older singer version sang.
`--remote-only` sings every line on the remote runner (eero-pc's GPU here) and none on this
machine; a line the runner cannot sing stops the run instead of being sung here.
