# Lining a cut up with its score: `align.py`

Part of this repository's agent guide; the index is [CLAUDE.md](../../CLAUDE.md). Moved here from stemmanauhat-cf's
`scripts/recordings/README.md` (eerovil/eeron-omat-taskit#425). The steps from a recording to the site are in
[docs/recording-to-score.md](../recording-to-score.md); this is `src/recordings/align.py` in detail.

Every recording, cut and timing file is the choir's data. Keep them outside this repository. `src/recordings/private.py` holds the tools to that: find.py, align.py and `add_verses.py --new-bars` refuse a file or folder that resolves, through links, into this checkout, the main checkout or any worktree git lists, refuse any link to a folder inside their own output folder, whatever it leads to, and keep their line-ups readable by their owner only (#532). `add_verses.py` takes no `--out`: its files go in `verses/` under the song's state folder, which may hold no link at all, nor be one. The site plays a
recording as one more sound (Säädöt › Ääni), never on its open list (eerovil/eeron-omat-taskit#344). "Eero" below is the site's owner, who decides about its recordings.

## Cut and line up

```sh
$PY src/recordings/align.py \
  --concert <concert audio> --start <s> --end <s> --verses <n> \
  --song <folder with the live version's score.mid and timing.json> \
  --song-prefix songs/<choir>/<slug>/<version>/ --out <folder>
```

A cut already on the site is lined up again as it is with `--published-cut` and no `--start`/`--end`:
`--concert` is its `audio.mp3`, which is copied byte for byte (no new cut, no loudness change), so
its content stays the audio the listeners have. `add_verses.py --new-bars` uses this (#532).

`--start` and `--end` are seconds into the concert: put them in the pauses around the song, not on its first and last notes (it warns when a cut starts or ends on singing). In a concert the pause before a song often holds the pitch being given (a hummed note or a pitch pipe): start the cut about 1 s before the first loudly sung note, not on the pitch-giving, or the first bars line up wrong. Check the first bars' lengths in `check` look normal. Kept in the cut, 10-22 s of pitch-giving also makes the listener wait, and an `ASK:` that an early bar "took over three times their share (at least 3 s)" usually means the score started on it (eerovil/eeron-omat-taskit#380). To find where the choir comes in, read the loudness of the first 30 s: it is a jump to near full level. align.py counts the pitch as singing: if it ends less than 1 s before the first note, start the cut before the pitch and give `--sung-from` at the first note instead, and an `ASK:` about a short pause before the cut can be the pitch, not the song before (ask Eero all the same). An `ASK:` line about the cut's edge means the pause the cut starts or ends in is shorter than 1.5 s (from the last singing on one side to the first on the other): it may be a breath inside the song, with more of it past the cut, or the next song starts at once. Do not publish it: ask Eero which it is; `--verses` is how many times the printed
music is sung. It also needs `ffmpeg`. Its tests use made-up audio only:
`$PY -m pytest src/recordings/tests/test_align.py` (`$PY` is the environment of docs/recording-to-score.md, with pytest). Quiet at either end is fine: the score starts where the
singing starts. Applause at either end is left out too: it is told from singing by its
flat, noise-like sound. With more than one verse, each verse is lined up on its
own between the pauses the choir takes between them; it prints where it found the singing and
each verse, or says it lined them up together when a pause was missing. Rests where the whole
choir is silent are matched to quiet in the recording, which keeps a song sung almost as speech
on track. The score is first stretched to the sung length, so a song sung much slower or
faster than its marking still lines up. A pause or a softer interlude the score lacks (the choir stops, or a piano plays between lines) is usually waited through: the score holds there: the bar before it ends where the singing stops, also after a short stop of about a second, and notes the line-up put inside the stop start where the singing resumes; it prints the pauses it found (`pauses in`). Listen closely at two kinds: a pause in the middle of a bar (the beats in it wait, but the rest of the bar may still come early) and a soft interlude longer than about 11 s (only its ends are found). Where the notes tell little about where the choir is (bars that share their chords), the bars keep the tempo of the clear bars around them instead of following a weak match; it prints them (`kept the tempo through unclear bars`). That step leaves a bar with a stop in it, and unclear bars at the very start or end of the cut, as matched (eerovil/eeron-omat-taskit#358). After it, in the whole cut, the tempo changes at a bar line only where that makes the match clearly better (`TEMPO_GAIN`); otherwise the bars around it, and the beats in them, go at one even tempo. A bar with a stop, a breath between verses, a short pause of 0.25 s or more the score lacks, or a long wait in it is left out of both steps. A chord sung softly before a pause is not cut short: the pause starts where the sound ends. A choir often sinks (or rises) a half step on the way: the key may then move, at most two half steps from the one key that fits the whole song best, where that makes the match clearly better (`KEY_GAIN`), and the bars are lined up in the key sung there; it prints where (`the key moves`). The `cost` it prints stays the one of a single key. It prints the key the choir sang in and every bar's length: a bar much longer or
shorter than its neighbours is a pause or a bad match. Listen to `check.wav`: the clicks on the
right channel should fall on the bar lines.

It also asks (`ASK:`) when the line-up itself looks wrong, and then the cut is not published
before Eero has listened to it:

- no singing was found in the cut at all: `--start` and `--end` are off;
- a bar got almost no time, or over three times its share, at the song's own speed: the score met
  nothing there that fits. An intro the score lacks is the usual cause; give `--sung-from <seconds
  into the cut>` where the singing starts. An outro after the singing stretches the last bars over
  it: give `--sung-to <seconds into the cut>` where the singing ends (try a few, keep the cleanest check).
  Only part of the song repeated (a missing repeat): give the sung order as `--form 1-24,9-24`,
  bars as the site numbers them, with `--verses 1`. On a score with its own repeats the bars count in
  play order, as the practice loop steps: where bars 1-2 are printed once and played twice before bars 3-4, `--form 1-6,3-6` sings played bars 3-6 once more.
  The form is kept in the published cut's `timing.json` (`check.form`), so the next cut of the song can
  try it again. Ask Eero the order when the score does not
  show it; try the ones he names and keep the cleanest check. A verse's last bar is left out of this check: it may hold
  the pause before the next verse, or the cut's end clips its held note.
- `--keys=-3,-2,-1,0,1,2,3` tries only those keys (semitones from the printed key, as the check's
  `transpose`) instead of all 12, which makes a run faster. A song sung in a key off the list gets a
  worse fit, so a cut by hand leaves it out. The list is for the key of the whole song: a choir that
  starts in the lowest listed key and sinks is still followed below it.
- `--bars <file>` writes the bar times in the file, not the line-up's own. `find.py` makes the file (`fine.py`'s times):
  `{"form", "verses", "bars": [[bar number, second of --concert or null, inner times], ...], "end"}`, every bar in the order
  sung, the bar numbers counted from 0. The inner times may be left out: `[[share of the bar's score time, second], ...]`, where
  each later chord starts and where the score waits on a held chord or a silence. The line-up runs as without it and gives
  the cost, the key and the `ASK:` lines. The file holds every bar line of the song, also those outside the cut: these count as
  `null`, with their inner times, so the same file serves a cut with another `--start` or `--end`. `null` keeps the line-up's own bar line,
  or lays it between the given ones round it when it does not fit there. The beats run evenly between a bar's
  times; the stops the line-up hears are not added. `listen: the given times are over 1 s from the line-up's own`
  is no `ASK:`: in free recordings with known bar times the given ones were the nearer ones more often. It stops with
  a line that starts with `--bars:`, and writes no `timing.json`, when the file is for another sung order, none of its
  bar lines is inside the cut, or the times do not rise. Inner times past the cut's end are dropped.
- `audio.mp3` is brought to -20 LUFS (the loudness every recording on the site has) with one gain for the whole cut. A
  limiter is used only when the loudest peak would pass -0.5 dB. The line-up hears the sound as it was recorded.
- `--no-audio` writes `timing.json` only, for a try nobody listens to: `audio.mp3` is made in a
  temporary folder and removed, and `check.wav` is not made. `timing.json` is the same byte for
  byte as without it.
- Too many two-bar pieces ran over 1.5 times faster or slower than the song's own speed: 6% of
  the pieces too fast, or 15% too slow. Two bars together, so one held note or breath does not
  count. A score squeezed or stretched over the wrong music (a missing repeat, an interlude, a
  wrong `--verses`, a start lined up badly) does this. On the cuts Eero listened to
  (eerovil/eeron-omat-taskit#344), the right ones had 0-2% too fast and 0-6% too slow, the ones
  with a problem 10-34% too fast or 26-40% too slow. A section sung faster than printed asks too:
  Eero wants to hear those.

Each off spot becomes a question for Eero, worded by its shape: 4 bars or more in a row steadily
off ask whether that section is sung slower or faster ("Is <song> sung slower from
bar 11 to bar 15?"), a shorter slow spot whether a bar has a pause the score lacks, a shorter fast
one whether the line-up slips there. Over a limit the questions are `ASK:` lines; under it they
are `listen:` lines that do not stop the publish: on the cuts Eero listened to, 7 of the 8 spots
named were a small slip in the line-up or a pause the score does not have. They name the verse, the site's bar number
and the time in the cut.

stemmanauhat-cf's `publish-recording.sh` refuses a cut whose timing.json says `ASK:`. A run of align.py first removes
the folder's earlier timing.json, so a run that fails leaves no old timing beside new audio. Once Eero has listened and says
it is right, publish it with `--asked` at the end.

What the run found (the cost, the key, where the singing is, every bar's length and the lines it
printed) is kept in the cut's timing.json under `check`, so a later look needs no new run.

`--song-prefix` is the R2 folder the score came from (`songs.prefix`); it goes into the cut's
timing.json, and publishing refuses a cut lined up with another version than the one live then.
Line it up with the version live now. Republishing the song hides its recordings until each is
lined up and published again, because its bars may have changed.

### Which song is on which stretch: the cheap pass

`align.py table --concert <file> --stretch S-E ... --song <dir> ... --out table.json` lines every
song up on every stretch in one process, at the song's verse count by length and pooled to 1500
frames a side, and writes only the cost per frame and the key of each pair. A song finder uses it to choose which few songs get a full run on a stretch
(eerovil/eeron-omat-taskit#414). Its costs are on another scale than a full run's, so compare them
only with each other. The file is written only when every pair has a cost (an earlier `--out` is
removed first); a pair that fails, or a wait of over `--timeout` seconds for the next result, stops
the run with no file.
