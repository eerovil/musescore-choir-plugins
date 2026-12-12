# Changelog

What changed, newest first. The project has no version numbers; changes are
grouped by the day they were merged, and each line names its pull request
(`#123`) on GitHub. Changes that only touch tests, measurements or the notes for
developers are listed under *Behind the scenes*.

## Unreleased

- **Publish**: `add_verses.py` keeps a song's shared staves when the site's record of its parts does not say which
  staff each part is on: it takes them from the song's own settings, as the first publish did, and compares the notes
  part by part rightly. (#543)
- **Fixes**: a `timesig` fix may give `len`, so a last bar printed shorter or longer than its meter keeps its length
  under the printed signature (a 3/2 bar five quarters long that completes the pickup). (#539)
- **Recordings**: `fine.py` no longer slides a bar line inside a chord that carries over it (a tied or repeated chord):
  the chord before the line keeps its printed length and tempo, and any wait goes after the line. (#545)
- **Recordings**: `align.py --sung-to` takes a singing end up to one 0.1 s frame past the cut as the cut's end, so
  `add_verses.py --new-bars` lines up a recording whose old line-up recorded such an end (#540).
- **Fixes**: a `writeout` entry in a song's `fixes.json` copies a span of bars in as a pass of its own, for a later
  verse the page prints with its own rhythm or notes; later fixes give the copy the page's notes, and a re-clean
  rebuilds it. (#536)
- **Recordings**: `fine.py` trusts a heard note start more right after the choir breathes or pauses, so a bar line
  lands where the choir comes back in rather than a little after it. (#538)
- **Recordings**: `find.py` adds a bar it thinks the choir sang between two others only where the choir really sings
  its notes there. A bar the choir skipped, such as an unsung intro bar, is now left out of the song's bars and its sung order. (#535)
- **Publish**: `add_verses.py <slug> --new-bars` publishes a song whose verse is written out as bars of its own:
  it lines every concert recording up again against the new score, asks you to listen where it is unsure, and
  switches the song only when every recording is lined up. `align.py --published-cut` lines up a published cut as it is. (#532)
- **Publish**: `add_verses.py <slug>` gives a song on the site its missing verses: it checks that the bars
  and tempo are as on the site (other notes for a later verse are asked about first), sings the song again and moves it, on every list, with its concert
  recordings. `--dry-run` shows what would change and `--back` undoes it. Publish now warns when a
  verse is written but never played. (#530)
- **Singing**: a voice with one line of words in a bar sings it every time through, also when that line
  is stored as verse 2, as a second voice's words are in some older songs. They used to be left silent. (#530)
- **Recordings**: new command-line tools find the songs and bars in a choir's recording, one song or a whole
  concert, so the site can show the score along with it. `src/recordings/find.py` finds them with a model
  trained on a male choir's concerts (`choir.pth`, based on Spotify's basic-pitch), and `align.py`, moved here from
  stemmanauhat-cf, makes the bar times exact. See [docs/recording-to-score.md](docs/recording-to-score.md). (#528)
- **Recordings**: the bars follow the choir more closely. `find.py` listens to each song again and places every chord, so the
  score waits when the choir holds a chord or stops; on other choirs' recordings 90-98 % of the bars are within 0.3 seconds,
  where `align.py`'s own times had 78-82 %. Every cut is also brought to the same loudness (-20 LUFS). (#529)
- **Recordings**: the last bars stay where the singing stops when a shout or applause follows the last chord at once; they used
  to be held seconds late. Short chords that repeat notes still sounding are placed by where they start. On other choirs'
  recordings this costs about one point within 0.3 seconds in takes with orchestra (RUBATO 90.3 → 89.1 %). (#533)
- **Publish**: a score whose style joins runs of empty bars into one multi-bar rest
  (some scans carry it) publishes again. The published copy shows every bar on its own,
  so the bar count no longer fails with "MuseScore counts 71 bars and the score 77". (#525)
- **Publish**: publishing a song again no longer deletes its previous version from the
  site's storage. The site's own hourly cleanup decides, so the previous version stays
  as a fallback, and a version a concert recording was lined up with is never lost. (#523)
- **Clean**: a MuseScore file whose clef is set only on the part, not in the first
  bar, is read with that clef. Tenors in an octave-down treble clef no longer come out
  an octave too low, and a bass clef set that way is no longer taken for a tenor. (#521)
- **Publish**: the published score shows reminder accidentals. The first note of a
  note name in a bar gets a sign when that name, in any octave on the same staff, had
  another accidental the last bar it was sung in (G natural, then the key's G sharp
  shows a sharp). Only signs are added; pitches and the MIDI stay the same. A song
  already on the site gets them when it is published again. (#519)
- **Fixes**: two wrong note fixes that had overruled a right scan are taken out,
  Laulu reiän tarpeesta T2 bar 35 and De profundis T2 bar 54; both are sung and
  published again. The guide says to read a bar at 600 dpi before a fix writes a note
  the scan never read. Behind the scenes: `scripts/pitch_only_bar_fixes.py` lists the
  pitch-only `bar` fixes and `scripts/bar_fix_signals.py` marks the suspect ones. (#517)
- **Fixes**: `fixes.json` can write the coda, segno and D.C./D.S. signs a scan cannot
  read: `marker` (segno, coda, To Coda, Fine) and `jump` (D.C. or D.S., al Fine or al
  Coda, optionally playing the repeats again). A song whose repeats cannot be written as
  repeat signs, such as a repeat inside a repeat, then plays in its printed order. (#515)
- **Publish**: *Sing and publish* sings the parts and publishes the sung song to the
  chosen choir from the app, with progress and a Stop button; under *Pronunciation*,
  *▶ Try* sings a word's bar, or any part over any bars, and plays it in the page. A
  singer now waits for the graphics card instead of crashing on it, and a homr read reads
  on the processor while somebody sings. (#510)
- **Clean** marks a bar whose tie or slur the page prints **dashed** (`⚠ dashed tie?`,
  `⚠ dashed slur?`): such an arc usually belongs to a later verse only, so check whether
  verse 1 sings it and take it out with an `untie` or `unslur` fix if not. Needs a homr
  that reads dashes (eerovil/homr#100); short dashed ties can still be missed. (#482)
- **Publish**: a big song handed over with one part to a staff now gets its shared staves
  guessed from the part names (and says so) instead of being told the page prints every
  part on its own staff; a b-part that only borrows its main part's notes now shares that
  part's staff, as the page prints it. (#482)
- The Clean grid has a **No voices here (piano or instruments only)** tick under each
  system: every part rests there, the part names carry on past it, and pasted lines with
  no bar number skip it. (#482)
- The **Clean** grid's Part names box no longer slides off the panel when a staff's
  note list is long; the list wraps instead (#500).
- The prompt for **Paste from AI** now lists the song's part names and asks for them on
  every line, so words go to the right part even where a resting part changes the printed
  staff numbers. A line naming a part that has no notes there is not placed and is shown
  as a warning, and so is a name the song has no part for (that line goes by its staff
  number, or is not placed if that number is no staff of the song). Each such warning
  stays until its own line is pasted again, until a resting-part or two-lines warning's staff is typed in Type by system, or until it is dismissed with its Dismiss button (a corrected name is another line, so check it and dismiss the old warning). An import no longer overwrites a score saved in MuseScore meanwhile; it says so instead. A line naming its part stays in its own printed system, and when a pasted line names a part another line already reaches by staff number, the named one is used and the other is warned about. The Clean grid shows a system where every staff rests as one line. (#482)
- Words typed for a part now land on the right bars after bars were added to a cleaned
  score in MuseScore: the systems are counted again from the score's own line breaks. When
  they cannot be, the Fix panel says the words map is out of date and asks for a clean. (#482)
- A song can be sung in Latin the German way (soft c as "ts", h sounded, qu as "kv"): pick
  **Latin (German style)** as its language. The Pronunciation list now takes a reading in the
  voice's own sounds for a word in any language the singer reads (Latin, German, Swedish,
  Estonian, English), with the language it is sung in; the sing run says which saved readings
  it did not use. English and Latin songs sing exactly as before. (#484)
- A clean, scan or other long job no longer erases what was saved to the song while it ran,
  such as the publish record `sing_song.py --publish` writes: a save now writes only what that
  job changed, and the app and the command-line tools take turns with the song's file. Reading
  a system again now drops that system's Clean-grid answers, not the next system's, and
  removing several systems at once drops each one's. The Clean grid refuses answers for a
  system read again until a Scan puts the score together again. (#498)
- *Find systems* splits a page into the systems it prints more often: a page cropped
  tight to the music no longer comes back as one system per staff, and a scan with a
  printed frame or a grey shadow down its side no longer comes back as one system for the
  whole page. (#502)
- *Find systems* (the quick finder, not *Ask homr*) now finds the systems on a scan with grey
  paper; before, it found none on any page of such a scan. The lyric editor's staff pictures
  and the Fix panel's bar box read such a scan too. (#494)
- Publish and Clean panels tidied after the day's new features: the note about a sung
  version on the site is one red line and a *Replace with piano only* button, with the
  sing command folded under *Keep it sung instead*; its error lines are shown in red; each
  rit. or accel. reads as one sentence with its controls on the next line; and the Clean
  panel lists a scan's too-long voices bar by bar ("Bar 81, staff 4, voice 2: notes add up to
  3/4 in a 1/2 bar"), folded into one line once the song is cleaned. (#501)
- A new fix kind, `rehearsal`, puts a rehearsal mark the scan could not read on a bar, and
  it reaches the published score. (#493)
- A song's language is saved with it: choose it on the New song form or the song's Start panel,
  or with the first `sing_song.py --lang`. A song with no language whose words do not look
  Finnish is no longer sung as Finnish; the run stops and asks. English "I", "ow" and "oy"
  sounds (child, now, boy) are sung as two vowels, and only songs sung in English wait for a
  re-sing because of it. (#484)
- A `delbar` fix refused by a repeat sign in the bar now says how to take the sign off first: an
  `unrepeat` entry before it, written out with the bar and which sign. (#492)
- A page with no music to sing, such as a title page, can be left out of a scan with a
  *Leave this page out* switch in the Systems editor. Before, the Scan button stayed off until
  every page had a system drawn on it, so the page had to be cut from the PDF first. (#490)
- Cleaning's "was 9/8, cut to 4/4" red mark now says which voice lost notes, and a `bar` fix
  that rewrites that voice (voice 1) takes the mark off, so the bar stops showing red; before,
  only an `unmark` took it off. A cut in voice 2 still needs an `unmark`. (#488)
- A time signature homr reads on only a few staves of a system, over a bar that is as long as
  the meter before it, is no longer written onto every part (a stray 1/1 in a 3/4 song). And the
  `timesig` fix can now change a bar's length, bar 1 included, where every bar the signature
  covers is already that long; it takes their length overrides off. (#487)
- A printed rit. or accel. now slows down or speeds up the practice track and the sung voices,
  beat by beat, to three quarters (or five quarters) of the speed by the next "a tempo", tempo
  change, fermata or the end. The Publish panel lists each one, with a target BPM or "play as
  written". A part whose name says no voice ("Solo") is sung by its clef instead of stopping
  the run (`--voice NAME=VOICE` to choose), `sing_song.py --try PART:A-B` sings one phrase of
  one part to listen to, and publishing piano only asks before it replaces a sung version on
  the site. (#483)

- Lines can be sung on another machine over plain SSH: `REMOTE_RUNNER=scripts/ssh-runner.sh`
  with `SSH_RUNNER_HOST`, and that machine's singer and voices. (#483)

- `SING_PROVIDER` picks how the singer runs: `cpu`, `cuda` or `coreml` (tried, with the processor
  as the fallback); the log names each model's provider. (#483)

- A scan keeps a page when homr crashes as it exits after writing a whole result, and says so in
  the log. (#483)

- `scripts/install-homr.sh` installs into and reports on the venv `HOMR_BIN` in `.env` points
  at, so `--status` no longer says homr is missing when it is installed elsewhere. (#483)

- MuseScore 4 can now read a scan where a voice runs past its barline. Before, it refused the
  whole file and the staff list failed with an error blaming `MUSESCORE_CLI_PATH`. The raw scan
  is now converted with `-f`, the Clean panel lists each over-long bar, the clean's log names
  them too, and a cleaned score
  is checked by the same rule when the MuseScore is 4, so the bar is reset and listed in Fix. A
  MuseScore error now gives the reason from MuseScore's own log, and the staff list answers with
  it instead of a server error. (#491)

- The Publish panel keeps the choir you chose when it is drawn again: a saved score redrew it with
  the choir box empty, and Publish said "Choose a choir first." (#474)

- Every singing part of a cleaned score is now a voice (soprano, alto, tenor, bass, baritone, or
  plain voice), and so is the score you download for a song cleaned earlier. MuseScore 4 took
  these parts for a piano and put a dynamic added there below the staff, over the words; now it
  goes above. The sound is not changed. Dynamics already in an older score keep their side.
  (#497)

- Behind the scenes: `scripts/` is a regular package, so the tests import its scripts even
  where another project's `scripts` package is on the path. (#475)

- Behind the scenes: the runner tests in `src/kube_runner/tests/` pass on macOS as well as
  Linux. (#476)

- A whole-bar rest the scan stored as four beats in 3/4 is fitted to its bar when the song is
  cleaned, so MuseScore 4 no longer refuses the score ("Incomplete measure") and the song
  publishes. Publishing fits it too, so a song cleaned before this publishes without a
  re-clean. (#477)

- The site no longer shows a doubtful note's stem red: publishing takes the red off stems as well
  as notes, also where the note itself is already black. MuseScore 4 colours the stem with its
  head when it reads a scan; MuseScore 3 does not. (#478)

- A song that prints its verses under one pass of the notes, with no repeat signs, can now sing
  every verse: a new `endrepeat` fix (`measure`, `times`) closes a repeat on every staff and plays
  it that many times (Kesän kukkiva maa, three verses). (#473)

- The song page's Pronunciation list no longer asks about scat: "da", "di" and the like took 106
  of the 115 rows of Butterfly. A reading that only says a word's letters ("us" as U-S, "am" as
  A-M) is gone from it too. What is sung does not change. (#472)

- A MuseScore 4 score with a text or hairpin placed between two notes is sung in time: the
  singer took the marks MuseScore writes around it for a rest, and every later note of the part
  came late (Hodie Christus Natus Est). (#468)

- The song page's Pronunciation list also shows "again" and "against" (a-GEN or a-GAIN), and
  words like "plaza" or "khaki" the dictionary gives with an "a" as in cat or as in father, so a
  choir director can choose. Other accent differences ("your", "rather", "where") stay left off.
  (eeron-omat-taskit#147)

- An English word the dictionary reads two ways ("wind", "read", "live") is sung the way the
  song means: the song page's Publish stage lists each place one is sung, and a reading chosen
  there (or for the whole song) is sung by every part at that place. A choir's own way of saying
  a word goes in `choirs/<choir>.json` as a sound-alike spelling (`"harvest": "har-vist"`). (#466)

- `scripts/install-singer.sh <the UFR pack's zip>` sets up the voices from the pack as it now
  downloads (V1.0, made for OpenUtau): it copies what the singer reads into a folder of its own
  and sets `UFR_DIR`. Putting `core/`, `dsdur/` and `tiger/` together by hand is no longer
  needed. (#467)

- `HOMR_GPU=cuda scripts/install-homr.sh` reads scores on a card onnxruntime's own GPU build
  supports, such as bazzite's new GTX 1660 Super, and the Update button keeps it. eero-pc no
  longer reads pages for this host. (eeron-omat-taskit#138)

- `sing_song.py` sings every part of a men's choir song with the low voice and every part of a
  women's with the high one, by the song's voicing. A part named "Solo" in a men's song was sung
  with the high voice because its name starts with S. In a mixed song a part called just "Solo"
  now stops the run and asks which voice. (#453)
- A short vowel before a closing stop on a long-lasting note ("nyt." held by a fermata) is
  held, with at most 0.3 s of silence after the stop, instead of 0.25 s of vowel and the rest
  silent. Songs sung before this show as waiting for a re-sing (singer version 2). (#450)
- The song list says which songs still need a re-sing with the current singer, and in which
  choirs, and how each `sing_song.py` run is going: waiting, singing part 2 of 4, publishing,
  done (with the time) or failed (with the reason). `sing_song.py --publish` can be given once per
  choir, records the singer version it sang with, and `--waiting` marks a song before its run is
  queued, and `--remote-only` sings every line on the remote runner (eero-pc's GPU) and none
  on this machine. (#453)
- Publishing a song to one choir no longer takes it off the other choirs' lists, so a song
  shared by `joy` and `joy-alumnit` can be published to both. Publishing to a choir still
  takes it off the test list. (#451)
- A sung short Finnish vowel closed by a consonant on a note of a beat or less is sung 0.25 s: "tip"
  and "tap" then fall silent after the p, "var-joon" and "sil-lan" hold the r or l to the next
  syllable (at most 0.25 s; on a slow beat the vowel takes the rest), "huk-kuu" is silent until the k (at most 0.25 s of silence; the vowel takes the rest), and a stop inside a word before another consonant
  ("pit-kin") holds the vowel 85% of the note and sings the t with the k. Before, the vowel was held to the end of the
  note and sounded long ("tiip", "vaar-joon"). Long notes still hold the vowel. (#451)
- A syllable with no vowel and nothing to hum or hiss ("kk") is sung as the consonant and a
  0.25 s "uh" (#451) instead of the consonant and silence, and `sing_song.py` stops before singing
  when a note would still be sung as no sound at all, listing each one by part and bar
  (`--allow-silent` sings anyway). (#449)
- The lyric import and the by-system editor cut the printed systems at the right bars after a
  `delbar` or `insbar` fix. Before, every system after the moved bar was counted against the
  scan's bar numbers, so its words landed on the wrong bars (#446).
- A scan that gives up on a system sent to the remote runner now asks the runner to stop
  and waits up to 30 s before killing it, so homr does not keep running on the other
  machine's card. (#443)
- A sung part holds the last syllable over any number of notes without words, instead of
  singing it again from the third note on; after a rest it is sung once again and then held.
  (#442)
- Heavy work can run on another machine with one setting, `REMOTE_RUNNER` in `.env`, which
  replaces `HOMR_REMOTE_READER`: a scan hands it each system and `sing_song.py` shares the
  lines with it, and whatever it cannot do runs here. The runner for a GPU in a Kubernetes
  cluster ships in `src/kube_runner/`. (#439)
- A song's parts can be sung and made into a practice track from this repository:
  `sing_song.py <slug>` writes one sung MP3 per part with the score and its MIDI, and
  `--publish <choir>` puts it on the site with the sung parts. `scripts/install-singer.sh`
  installs the singer (on an NVIDIA card when there is one), and `docs/pdf-to-practice-track.md`
  walks an agent from a PDF to the finished track. (#439)
- A scan can hand each system to another machine first (`HOMR_REMOTE_READER` in `.env`),
  so several songs scanning at once need not wait in one queue on this host; when that
  machine cannot read it, the system is read here as before. (#438)
- A part's second line can hold a note across a barline: `tie` and `untie` entries in
  `fixes.json` take `"voice": 2`, and the held note is sung once, not again with a
  word of its own. (#434)
- A part that splits on the page for a bar or two keeps both lines: a `voice2` entry in a
  song's `fixes.json` writes the second line into that bar of the part, with its own words
  from the lyric editor's voice-2 box, and the site gets both lines. (#431)
- A song can be deleted: **Delete song** on its Start page, after a confirmation that
  names it and says whether it is on the site. The folder moves to `songs/.trash/`,
  so moving it back undoes it, and the site keeps its copy. Refused while a scan,
  clean, check or publish runs. (#428)
- The Publish panel asks where each part name the stemmanauhat site does not know
  yet goes in its voice tree: another name for a voice it has, a new voice under
  one, or no voice (a solo, a trio). Publish writes that to the site first, so a
  singer's part carries over from song to song; it refuses while a new name has
  no answer. A site without the voice tree is published to as before. Needs the
  site's matching change (eerovil/stemmanauhat-cf#108). (#430)
- homr can read on this host's GTX 970: `scripts/onnxruntime-sm52/build.sh` builds an
  onnxruntime the card can run, and `HOMR_ORT_WHEEL=<wheel> scripts/install-homr.sh`
  installs it. A system then reads in about 9 seconds instead of 14 and leaves most of
  the CPU free. The notes can differ slightly from a CPU read, always in a bar marked
  ⚠. Without the wheel nothing changes. (#418)
- Publishing a song to the site's test list ("Testilista") no longer takes it off
  the choir's list it is already on; publishing it to a choir still takes it off
  the test list. The Publish panel marks the test list "test". Needs the site's
  matching change (eerovil/stemmanauhat-cf#73). (#422)
- A song with more than five parts is drawn on the stemmanauhat site with its
  parts back on the staves the PDF prints them on, two to a staff (S1 and S1b on
  one staff, as voice 1 and voice 2). The sound, the mix and the part list stay one
  per part. The Publish panel shows the pairing, says when it was guessed from the
  part names, and lets you change it or empty it. Needs the site's matching change
  (eerovil/stemmanauhat-cf). (#420)
- The app works with MuseScore 4 as well as MuseScore 3: set `MUSESCORE_CLI_PATH`
  to either. A score opened and saved in MuseScore 4 keeps its parts. One thing is
  MuseScore 3 only: the check that a cleaned score would open without being called
  corrupted says "not checked" with MuseScore 4. (#414, #416)
- The nightly songs backup runs on macOS as well as Linux. Two runs that both find
  a lock left by a killed run no longer both go ahead, a lock older than 30 minutes
  is taken over, and a skipped run says which lock to delete. (#415, #416)
- Setting the app up on another computer is one script: `scripts/setup.sh`
  makes the Python environment, finds MuseScore 3 or downloads it (Linux), writes
  `.env`, and offers homr. `./song.py --check` then says, one line each, what this
  computer has and lacks. SETUP.md is rewritten for someone starting from nothing.
  (#408)
- Publish offers the choirs of the site it publishes to, read from the site's
  database, instead of a fixed list of three. A choir added on the site shows up
  here by itself, and the choir is no longer guessed from the song's voicing:
  pick it once and the song remembers it. (#408)
- The site no longer draws tempo marks ("♩ = 72", "Tempo I"): they landed on the
  words of the line above. Publish now sends them hidden (the speed still changes,
  since the site plays the MIDI), and every song already on the site was given a
  new version with them hidden. (#409)
- The songs folder is backed up again: every night at 03:30 the app's machine
  commits everything in `songs/` and pushes it to the private songs repo. Until
  now it had been saved there once, by hand, on 23 August. (#406)
- Publish: a **Part names** row lets you correct what the site calls each part,
  top staff first. Cleaning names parts by guessing from pitch, so a women's choir
  song could come out with tenors. The names are saved with the song's other
  publish settings, so cleaning again keeps them; if a re-clean changes the number
  of parts, Publish stops and asks you to check them. (#402)
- A tempo change set on the Publish panel no longer wipes out the tempo words the
  score prints at that bar ("Adagio", "Andante", "Tempo I"): the words stay and
  only the speed changes. (#405)
- A song now ends at **Publish**: the app no longer renders practice videos or
  uploads to YouTube, and the Record and Upload stages are gone (a song that was on
  either opens on Publish, keeping its tempo settings). Publishing sends the score's
  MIDI along with the score and timing, and the composer, lyricist and arranger,
  which the Publish panel lets you edit (prefilled from the score). Videos already
  on YouTube and media files on disk are left alone. (#400)
- Publish no longer renders an MP3 per part: the site plays the score's MIDI, so a
  publish is now three quick MuseScore exports instead of 4–7 audio renders. Part
  names still reach the site. (stemmanauhat-cf#36)
- Lyrics: **Type by system** shows one printed system at a time, on a computer and a
  phone. Each staff of the page is followed by the boxes for its parts, and
  ← Previous / Next → import first (a warning keeps you on the system). Verse tabs
  type verse 2 and up, a part's second voice gets its own box where it has notes,
  and emptying a box takes its words out. Only the boxes you changed are imported;
  everything else keeps its words. **Show what landed** draws this system's bars as
  they are now. Held words keep joined: `e-lei- _ _ son`. (#397)
- Lyrics: **Paste from AI** reads every verse (`"verse": n`) and second voices
  (`"voice": 2`), and changes only what the pasted lines name instead of replacing
  all of verse 1. Where a staff has words on two voices, the first voice's words
  move above the staff so they no longer print on top of each other. (#397)
- Review and Fix: **Check again** compares the notes with the scan, asks MuseScore 3
  whether it opens the score, and checks health — on the cleaned score as it is now,
  without cleaning. A score fixed by hand no longer shows those checks as stale. It
  only reports; it changes nothing in the score. (#391)
- Clean: **Undo last clean** puts back the cleaned score a clean replaced, with its
  lyrics and checks. It is offered only until the score is worked on again (lyrics,
  a fix, an upload), so it never throws that work away. The last 10 replaced scores
  are kept in `backups/`. (#391)
- Lyrics: importing the words no longer deletes verses 2 and up. They stay in
  the score exactly as they were; the import still writes verse 1 only. (#392)
- Record stage: **Tempo changes** — list the bars where the page changes speed,
  each with its BPM or "back to start" (*Tempo I*). The videos, their audio, the
  preview and Publish all follow them. They are kept with the Record settings, so
  a re-clean leaves them alone; render again to hear them. (#387)
- Publish: a song can now be in the public list and a choir's list at once.
  Publishing to public no longer takes it off the choir's list, and publishing to
  a choir no longer takes it off the public one; moving it between jm and
  naiskuoro still moves it. The Upload panel lists every choir it is in. (#384)
- Upload stage: **Publish** sends a song to the new Cloudflare stemmanauhat site
  for one choir (jm, naiskuoro or the public demo): the score as MusicXML, one MP3
  per part (each part on its own, from the same MuseScore as the videos) and a
  timing file for the moving cursor. YouTube uploads are unchanged. Needs the
  Cloudflare keys in `.env`; the formats are in `docs/stemmanauhat-site.md`. (#382)
- Practice videos: a fermata now holds about one beat longer than written instead
  of three times its length, which kept a held dotted half going for six seconds
  (Jumalan kunnia luonnossa). Render a song again to get it; no re-clean needed. (#380)
- Fix: a volta bracket or repeat sign the scan invented can now be taken out from
  `fixes.json` (`unvolta`, `unrepeat`), a "2." ending can span more than one bar,
  and a silent bar can be given its printed length (`barlen`). Suomalainen rukous,
  whose scan copied the organ's 1st ending onto an extra bar, renders again. (#378)
- Practice videos no longer race through the opening of a song that starts on a
  short pickup. The pickup bar also holds the clef, key and time signature, so the
  even-spacing step read it as far too wide and stretched the next bars to match:
  Kesäaamu's first ten bars came out up to nine times their width. Bars are now
  measured by the distance the scroll actually covers, and a bar shorter than a
  beat is compared as if it lasted a beat. Other songs' second and third bars stop being
  widened a little for the same reason. (#376)
- Record: a song whose scan left the "2." ending as an open bracket renders
  again. The scrolling video refused it as out of sync (Kristallen den fina,
  Kun poijat ne raitilla); it now follows the repeat and skips the "1." ending
  the way MuseScore plays it. (#375)
- The Upload stage lists which of a song's videos are on YouTube, and a **Free
  space** button deletes the local copies (about 150 MB a voice) once YouTube
  confirms it has every one. The links stay; recording again makes the videos
  back. A song counts as uploaded only when every video is. (#371)
- Song videos and their audio can live on another disk: `MEDIA_ROOT` in `.env`
  puts each song's media in `$MEDIA_ROOT/<song>/` instead of `songs/<song>/media/`,
  and `scripts/move_media.py` moves what is already there, checking every copied
  file before deleting the old one and leaving a song alone while it records or
  uploads. Unset, nothing changes. (#370)
- Fix panel: a bar a recorded fix in `fixes.json` already wrote is no longer offered
  as an a/b/c reading; it shows as "answered by fixes.json" with the reason. The
  remaining choices name the bar and part, box that bar on the page picture, say when
  an option is the line another part has now, and warn when `fixes.json` already
  changes that bar. (#368)
- `fixes.json`'s `delete` can now take an arpeggio sign off a chord, for a
  printed sharp the scan read as one (Trinklied B1 bar 25). (#366)
- The cleaned score is drawn the way the page prints it: rests the scan hid
  because two voices shared them now show on each part's own staff, a double or
  final barline reaches every staff, a bar's last rest no longer looks like a bar of
  its own, and after a `delbar` the system pictures start on the right bar again.
  Already-cleaned songs are drawn right without cleaning again. (#354)
- `fixes.json` can now take one note off a chord or put one on (`dropnote`,
  `addnote`). A note the page prints in brackets as optional was read as a real
  chord note, so the practice track sang both; the track now sings the main note.
  Kauan, Love Me Tender and Minä laulan sun iltasi tähtihin have their bracketed bass
  notes taken off this way. (#358)
- Writing fixes is harder to get wrong: the bar reader now shows ties, where each
  chord sits among the rests, and the bar as a fix meets it when MuseScore reset it;
  added notes are spelt with flats in a flat key; and two songs cleaning at once no
  longer fail with the bare error "3". (#357)
- `fixes.json` can now take a mark the scan invented off a chord (`delete`): a
  fermata, an articulation, a breath mark, a staff text, a tempo or a rehearsal
  mark. Mieslaulu bar 13's fermatas, where the page prints staccato dots, can now
  be recorded away. The Fix panel's bar reading lists each chord's marks. (#352)
- The "This parse looks unusable" warning is gone from Review, Fix and the clean's
  log. On scanned songs it was set off mostly by homr's `⚠` questions, so it called
  scores whose notes were right unusable; the issue count and the Fix rows stay. (#356)
- `fixes.json` can now take off a time signature the scan invented, or write
  another of the same bar length in its place (`timesig`), on every staff. Kesäaamu's
  stray 3/4 at bar 22 is recorded this way. Health also stops flagging a song's last
  bar when it completes the opening pickup. (#353)
- A `bar` fix can now give a voice the scan made too long a bar that fills the
  time signature. False triplets had left Lasinkuultava laulu's T1 bar 9 7/6 long
  in 4/4, a length no writable bar adds up to, so MuseScore reset it to a rest and
  no recorded fix could put it back. (#350)
- `fixes.json` can now take out a bar the scan invented, on every staff (`delbar`):
  a volta or slur across it is shortened to match, and fixes after it in the file
  count bars without it. `insbar` puts in an empty bar where the scan lost a
  barline, for `bar` fixes to fill. (#346)
- A bar a recorded fix has answered stops showing red. An `unmark` or a pick now
  finds the bar's red mark on either part of a shared staff (the mark sits on the
  first part, the red notes on both), a `tie`/`untie`, `slur`/`unslur` or `duration`
  answers the mark's `tie?`, `slur?` or `rhythm?`, and once no mark is left on the
  bar its red notes turn black. Cleaning no longer copies each red mark into
  `fixes.json`, and the next clean removes the copies already there. (#347)
- A `duration` fix that gives a bar its time signature back now also takes out the
  back-step cleaning had squeezed the other voices into the short bar with, so those
  voices are no longer reset to rests by the MuseScore check. Gute Nacht bar 6 and
  Annin laulu bars 9, 10 and 21 now come out right from `fixes.json` alone. A `bar`
  fix also writes over a gap cleaning left in a voice instead of refusing it, so
  Integer vitae T2 bar 9 and Jouluyö's last bar can be recorded too. (#344)
- `fixes.json` can now take out a tie (`untie`), for the dashed ties a strophic song
  prints for a later verse only, which the scan reads as real ties. (#343)
- `fixes.json` can now take out a slur (`unslur`), tie two notes (`tie`) and give
  a note another length, double dots included (`duration`); a length change that
  makes the bar fit its time signature again gives the bar that length on every
  staff. A bar rewrite now also cuts a slur whose other half is in another bar. The
  Fix stage's bar reply now carries the bar's `from` tokens with its rests, and the
  lyric import's reply lists its mismatches. (#340)
- The Upload stage lists the choir's playlists with a tick box each, read from
  YouTube: ticking puts every video of the song into that playlist and unticking
  takes them out, so a song no longer has to be re-uploaded to change its
  playlists. "Add another playlist…" offers the account's other playlists, and the
  playlist menus no longer list every song's own playlist. (#338)
- Importing lyrics no longer throws the Lyrics panel back to the top: the list
  stays where it was, the box being typed in keeps its focus, and the warnings
  change in place. The One system view shows the cleaned system with its words
  under the printed one, and after an import only the systems whose words changed
  are drawn again, the old picture staying until the new one is ready. Compare
  does the same. (#337)
- In per-system cleaning, a chord with more notes than part names no longer loses
  the extra notes: the lowest named part keeps them as its chord, and the Clean grid
  and the Fix stage no longer warn about it. (#330)
- In per-system cleaning, a staff carrying two lines with only one part name
  (usually a name carried over from an earlier system) no longer loses its lower
  line in silence: the Clean grid marks the cell and asks before cleaning, and the
  Fix stage lists every line left without a part of its own until it is named.
  (#332)
- Answering a problem in the Fix stage no longer throws the list to its bottom:
  the next card moves up into the place of the one answered. (#331)
- It also stays put when the panel refreshes again a moment after the tap, which
  it does about half the time, and as the page crops above it finish loading.
  (#329)
- A problem card in the Fix stage also says which staff of the printed system the
  part is on, and which voice of that staff ("Bar 3 of 7 · staff 2 of 4, only
  voice"). A per-system song shows it after its next clean. (#310)
- homr's other readings of an unsure bar are offered only on a part printed on
  the staff homr read, so the same notes an octave away on another singer's staff
  no longer pick up the choices. (#310)
- When a repeat ends, the Fix stage asks whether the page prints "1." and "2."
  brackets there and how many bars the "1." covers, with one tap per length. homr
  does not read the brackets, and without them the practice track played the "1."
  bars on both passes. (#319)
- Each part video uploaded to YouTube says in its description which staff the part
  is sung from (`stemmanauha-staff: 2/5`), so the practice site can zoom a phone to
  the right staff even when two parts share one. `backfill_staff_lines.py` adds the
  line to videos uploaded before this. (#323)
- After a YouTube upload, or deleting the uploaded videos, the app asks the
  stemmanauhat site to refresh its video list straight away, so a new song shows
  there within minutes instead of hours. Needs `STEMMANAUHAT_DISPATCH_TOKEN` in
  `.env`. (#321)
- Scrolling videos follow D.C. and D.S. jumps (al Fine, al Coda) instead of refusing
  the score: the bars play in MuseScore's order and the scroll jumps back to the
  segno or the start and forward to the coda. (#314)
- A slur or tie that runs over a line break is kept when the scan joins the
  systems, instead of being lost. When only one half of a slur was read, or the
  next line prints a different number of staves, the note is marked `⚠ slur?` to
  check against the page. Needs a homr that keeps slur ends at the system edge.
  (#318)
- A scrolling video whose repeat jumps back across a time-signature change
  (a 7/4 bar repeating to a 4/4 one where a part rests) renders in time instead
  of being refused as out of sync. (#313)
- A start-repeat sign homr read on only some staves of a printed system is now kept:
  it used to vanish from the score, so the practice track repeated the wrong bars.
  When a repeat ends and the scan found no start for it, the Fix stage asks where
  the page prints the start, with one tap per printed system. (#316)
- A problem card in the Fix stage says which bar of the printed line it is
  about ("Bar 2 of 4 in this line"), so the bar no longer has to be counted off
  the picture. (#311)
- When a lyric line has more syllables than notes, every note still gets its own
  syllable and only the extra ones go on the last note; extra `_` are dropped. It
  used to pile the whole bar onto its first note. (#308)
- The Fix stage lists every problem once, one card per bar and part, with its
  choices beside the page: homr's other lengths for an unsure bar, homr's other
  pitches for an unsure note, and for a slur the scan ran between two singers, the
  slur in either, both or neither. One tap applies the answer and keeps it for the
  next clean. (#290)
- An unsure bar's choices are now whole bars, lengths and pitches already put
  together, so picking one never undoes another. homr's second reading of the bar
  (the one behind a `notes?` mark) is always one of them, labelled "second
  reading". Six show first and the rest are behind "More". (#295)

## 2026-10-07

- The score viewer says when it is waiting: a score being built shows a running
  count, a rebuilt one keeps the old picture under "Updating…", and a failed build
  says why. In Compare and Scan vs page the engraved systems wait in their place
  and arrive top to bottom instead of popping in at random. (#303)
- The Record panel's Preview button now saves every setting (tempo, quality,
  margins, shared staves, NVIDIA encoding) and starts drawing the preview at once,
  with a progress bar and a seconds counter. A new Save settings button saves them
  without previewing. (#302)
- Re-cleaning no longer fails after the per-system grid is answered again. A
  reading picked in the Fix panel now follows its notes to whichever part they
  land in, and is dropped (with a line in the log) if no part sings them any
  more. (#292)
- In the per-system grid, a part named like `S1b` now sings `S1`'s notes (and
  words) in every bar where it has none of its own, instead of resting. (#293)
- A bar a part rests through shows its rest in the middle of the bar after cleaning,
  as MuseScore draws a bar rest, instead of at the start of the bar. (#298)

## 2026-10-06

- A scanned song moves on to Clean as soon as every system is read; there is no
  longer a "This reading is right" button to press. Reading a system again no
  longer sends a song that is further along back to Scan. (#282)
- Cleaning no longer ties notes the page prints separately. A tie was copied from
  another voice whenever it held the same pitch on the same beats; now that voice
  must also sing the same rhythm, so a repeated figure under a held note keeps its
  notes (and its syllables). (#284)
- The health check no longer counts a grace note's length into its bar, so a bar
  with grace notes is not reported as overfull. (#283)
- A warning on a scanned bar is one short word ("⚠ accidental?"), and the note it is
  about is red, so the spot is easy to find in MuseScore. A red note left behind is
  played black in the practice video. (#280)
- A scanned song marks the first bar of a system for checking when a note the
  previous system ended with a printed accidental starts it again without one: a
  note tied over the line break keeps its accidental, and the scan cannot tell.
  (#279)
- A scanned song no longer shows a meter change at every system break when the
  page prints its meter once and carries it (2/2 read back as 4/4). (#277)
- A meter change printed at the start of a system is kept even when the new bars
  are the same length as the old ones (2/2 to 4/4). (#278)

## 2026-10-05

- Scanning a PDF whose pages are stored sideways and turned upright now reads each
  printed system instead of the bottom of one and the top of the next. (#273)
- When homr is unsure how long a bar's notes are, the Fix stage shows its likeliest
  readings drawn under the page; tap the one the page prints and it goes onto the
  score and survives a re-clean. Needs an updated homr (Install / Update homr).
  (#271)
- Scanning marks in red every bar homr is probably wrong about, so it gets checked
  against the page; a scan takes twice as long for it. (#270)
- Per-system cleaning no longer leaves tenors read off a plain treble staff an
  octave too high, and scanned songs no longer share one set of grid answers. (#266)

## 2026-10-04

- The README is now about the web app, with screenshots; the command-line tools
  and MuseScore plugins moved to TOOLS.md, and this changelog was added. (#264)
- On a phone, the stage list moves into a ☰ drawer, the bottom bar stays on
  screen, and the score zooms itself (pinch, or − / + / Fit). (#263)
- The homr install box moved from the Library page to the Scan panel, where homr
  is used. (#262)
- The header has an always-visible **Reload** button. (#259)
- Page images cut from a PDF follow the PDF they came from, so a replaced PDF is
  not shown with old pictures. (#256)
- A health re-check started by the file watcher no longer overwrites a lyric import
  that saved at the same moment. (#254)
- Lyric slots: a slur that starts on a tied-into note, or on a slur end, still
  takes a syllable. (#253)
- **Install or update homr from the Library page**, with its log shown while it
  runs; scans wait while it installs. (#250)
- Scrolling video: **two parts can share a staff** in the picture (the Record
  panel's *Shared staves*). (#248)
- Scanned songs label their printed systems with their bar numbers. (#244)
- New song: leaving the name blank uses the file's own name. (#242)
- Clean takes out slurs that jump from one singer to another and bars longer than
  their time signature, and marks each changed bar in red until a person deletes
  the mark. (#239)
- Clean gives both voices a rest the page prints once for the two of them, and
  resets bars MuseScore 3 would call corrupted; the Review stage says whether the
  file opens in MuseScore. (#237)
- **Find systems** reads the page itself in under a second, without homr; *Ask
  homr* is still there when homr is installed. (#236)
- Scan panel: read every system again with one press. (#232)
- Scanning follows the newest homr: its own note positions are ignored and the
  title is not read. (#224)
- The app's own copies of slur repair and system finding were removed; homr does
  both now. (#222)
- Behind the scenes: kept the app's own system cropping after measuring homr's
  (#226); added Talviuni to the reviewed reference songs (#229, #233); developer
  notes (#218, #228).

## 2026-09-22

- **Download the cleaned score and upload a fixed one back**, so a score can be
  fixed in MuseScore on another computer or from a phone. (#217)
- Behind the scenes: corrected a measurement claim in the developer notes. (#215)

## 2026-09-12

- Find systems uses homr's supported printed-system command. (#214)

## 2026-09-06

- Every scanned system records which homr read it, and the Scan panel shows it.
  (#159)
- A whole-bar rest that shares a voice with notes is moved to a voice of its own,
  and the move is written into the Fix list for a person to check. (#165)
- Review and Fix say outright when a scan is too damaged to be worth repairing,
  instead of only counting problems. (#171)
- Scanned systems keep each note on the beat homr read it on. (#180)
- The time signature of a scanned score is worked out from the bars, since homr
  can only guess the top number. (#184)
- A singer keeps their part across the join between two scanned systems. (#189)
- Behind the scenes: measurements and corrections to them (#163, #194, #198, #199,
  #201), and where an OMR fix belongs (#176).

## 2026-09-05

- Behind the scenes: wrote down which repository an OMR fix belongs in. (#143)

## 2026-09-04

- A scanned band gets only the staves its own system prints. (#140)
- Notation such as clefs and keys carries across joined systems. (#139)
- Behind the scenes: judge a scan against songs the choir has already sung. (#138)

## 2026-09-03

- A system that was read again can be seen again in the comparison. (#136)
- Behind the scenes: recorded where homr runs fastest on this host. (#137)

## 2026-09-02

- **A song can be started from its PDF alone.** (#128)
- A system that read fine can be read again. (#132)
- Run a homr branch from a local checkout, chosen per scan, and name exactly which
  homr each choice is. (#131, #133, #134)
- The app proposes the printed-system bands instead of only letting you draw
  them. (#135)

## 2026-09-01

- **The Scan stage**: read a score off its PDF one printed system at a time with
  homr, see each system next to the page, and approve the result. (#108, #109,
  #111, #119, #121)
- Slurs homr invented are dropped. (#114)
- A score where most bars set their own length gets one health finding that
  counts the odd bars, instead of none. (#126)
- The by-system lyric editor keeps empty slots. (#89)
- **Record a missing slur from the Fix panel.** (#90)
- System crops follow the score they came from. (#91)
- The video render waits its turn behind other heavy jobs on the host. (#102)
- Behind the scenes: committed public-domain benchmark pages. (#120)

## 2026-08-30

- The video numbers the bar at the start of each printed system, not every bar.
  (#79)

## 2026-08-28

- On a phone, the bottom bar stays clear of the browser's toolbar. (#55)

## 2026-08-26

- The scroll preview can play **synchronized audio**, off until asked for.
  (#67, #70)
- Redesigned Review and Record for phones; the preview moved into the viewer.
  (#68)
- Videos render much faster: each tile is drawn from only the music it shows.
  (#71)
- Bar widths in the video change gradually, so the scroll does not lurch. (#73)
- The video's bottom margin starts at 5%, and the framing chosen in a preview is
  remembered. (#75, #76)
- A lit notehead keeps a clean edge. (#65)
- Behind the scenes: the full test suite is left to CI. (#77)

## 2026-08-25

- **Preview the scrolling video in the browser before rendering**, using the
  render's own pixels. (#61, #62)
- Video margins are adjustable. (#50)
- The note in a tempo mark ("♩ = 80") is drawn instead of showing as a box. (#59)
- A recorded fix can be a plain sentence. (#57)
- A word split by a barline stays one word. (#45)
- **Installable on a phone's home screen** (PWA). (#41, #43)
- Songs link to AgentDeck chats, and the button says why it cannot act when it
  cannot. (#51, #53)
- Rendering refreshes, audio progress and reload state are clearer. (#39)
- Behind the scenes: CI on every pull request (#36); the live app's address
  (#44); glyph alignment check (#49).

## 2026-08-24

- The browser no longer serves stale app code or old videos. (#35)
- Render progress is shown, and 4K renders are faster. (#27)
- Choose a tempo when the score has none. (#30)
- Scrolling video: a beat marker, rests highlighted, and whole-bar rests no longer
  pull the focus. (#12, #25, #32)
- A song's recorded fixes are applied every time it is cleaned. (#10)
- A **New issue** button in the header. (#24)
- The PDF viewer scrolls on a phone. (#16)
- Clearer lyric hyphen guidance. (#33)
- Behind the scenes: reliable test suite (#14), easier pipeline checks (#18),
  agent worktrees no longer block the deploy (#19), a background-render fix (#21).

## 2026-08-23

- **Scrolling practice videos rendered from the score**, now the Record stage's
  default. (#7)
- Per-system scores are repaired like any other, and two singers written as one
  chord are split. (#9)
- Lyric import returns its warnings as data the app can point at. (#5)
- The per-system grid understands `-` (this staff is silent from here). (#4)
- Behind the scenes: per-system answers behind one interface (#3); a browser test
  for clean → lyrics (#6); new-machine setup notes (#8).

## Before August 2026

The project started in 2020 as a set of MuseScore 3 plugins (`export.qml`,
`voice2.qml`, lyric copy and replace, the rest-track spacer), grew Python scripts
for splitting voices, fixing lyrics and screen-recording practice videos, and then
the web app that ties them together. That history is in `git log`.
