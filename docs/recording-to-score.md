# From a recording to a score that follows it

You have a recording of a choir (one song or a whole concert) and the songs' scores. This finds when each
song and each of its bars is sung, so the stemmanauhat player can show the score along with the choir's own
singing. The score must already be in song-app, or at least be a MIDI file: a PDF comes first through
[From a PDF to a practice track](pdf-to-practice-track.md).

Keep recordings, cuts, scores and bar times outside this repository: it is public, and they are the choir's.
Below, everything is in one folder of your own, `$CONCERT`:

```bash
CONCERT=~/recordings/spring-concert && mkdir -p $CONCERT
```

## 0. The machine

ffmpeg, and an environment of its own (about 7 GB with PyTorch; a graphics card helps but is not needed):

```bash
uv venv -p 3.12 ~/.venvs/recordings
uv pip install -p ~/.venvs/recordings -r src/recordings/requirements.txt
PY=~/.venvs/recordings/bin/python
```

## 1. Find the songs and their bars

```bash
$PY src/recordings/find.py $CONCERT/concert.m4a $CONCERT/scores/one $CONCERT/scores/two ... --out $CONCERT/found
```

- A song is a folder with both `score.mid` and `timing.json`, which song-app's Publish makes, or a MIDI file.
  From a MIDI file the bars are counted by its time signatures, so a pickup must be its own short bar there, and inside a bar
  by its quarter notes.
- Give every song the choir sings, in the order sung. A song left out gets covered by its neighbour.
- Put the repeats into the MIDI as they are played if you can. A verse sung again, or a jump back to another
  bar, is usually found also when the score has it only once.

It prints each song's place, key and sung bars, and the command for the next step. `$CONCERT/found/places.json`
has every bar's time, under `given` to about a tenth of a second. A cost of 0.48 or more means listen first: perhaps another song or arrangement, or nobody sang it.
If it says that the bars could not be timed, the place is too short for the song's chords: `given` is then empty, and step 2 writes its own bar times.

## 2. Cut the song out and check it

`align.py` cuts the song out, lines it up in its own way as a check, and writes step 1's times (`--bars`): the bar
lines, and inside each bar where the choir changes chord or waits. The sound is brought to -20 LUFS, so every recording plays equally loud. Run the command step 1 printed for the song:

```bash
$PY src/recordings/align.py --concert $CONCERT/concert.m4a --start 25.0 --end 45.3 --form 1-6 \
  --bars $CONCERT/found/songs/02-two/bars.json --song $CONCERT/found/songs/02-two --song-prefix SONGS-PREFIX --out $CONCERT/found/cuts/02-two
```

For the site, put the score's folder there in place of `SONGS-PREFIX` (step 3 tells how to get it); without the
site, leave it as it is. Listen to `check.wav` in the `--out` folder: the clicks in the right channel
should fall on the bar lines. If it says the cut starts or ends while the choir sings, move `--start` earlier or
`--end` later and run it again: the bars that come into the cut get step 1's times too. A line that starts with `ASK:` means it doubts something: listen there before you use the cut. A line that
starts with `listen: the given times` names bars where the two ways are over a second apart. Without `--bars` it writes its own bar times. What each
warning and option means is in [Lining a cut up with its score](guide/recording-line-up.md).

## 3. Put it on the site

The site shows it as one more sound (Säädöt › Ääni) on the song's page, for that choir only. You need your
own copy of the site with its Cloudflare keys ([SETUP.md](../SETUP.md), section 5), a checkout of
[stemmanauhat-cf](https://github.com/eerovil/stemmanauhat-cf), and podman. Ask the choir before you publish.

1. **The song must be on the site first.** Publish it in song-app to the choir's list. A recording can't go on the open list.
2. **Line up with the score that is on the site now.** In the stemmanauhat-cf checkout, ask for its folder:

   ```bash
   ./scripts/run.sh --cloudflare corepack pnpm exec wrangler d1 execute stemmanauhat --remote \
     --command "SELECT prefix FROM songs WHERE choir = '<choir>' AND slug = '<slug>'"
   ```

   Fetch both `score.mid` and `timing.json` from it, one command each, and both again whenever the song has been published anew:

   ```bash
   ./scripts/run.sh --cloudflare corepack pnpm exec wrangler r2 object get \
     "stemmanauhat/<prefix>score.mid" --remote --file .wrangler/score/<slug>/score.mid
   ```

   Use that folder as the song in step 1, and the prefix as `--song-prefix` in step 2.
3. **Publish the cut**, still in the stemmanauhat-cf checkout:

   ```bash
   ./scripts/recordings/publish-recording.sh <choir> <slug> spring-concert-2026 "Spring concert 2026" 2026-04-25 $CONCERT/found/cuts/02-two
   ```

   After the song come the concert's id (small letters, numbers and hyphens), the name people see, the date (`-` if unknown) and
   the folder `align.py` wrote. It uploads the files, reads them back and prints `published …`. If `align.py`
   printed `ASK:`, it refuses until you have listened and add `--asked` at the end.
4. **Open the song on the site**, choose the recording under Säädöt › Ääni, and check that the score follows it.

Publishing with the same id again replaces the recording. Publishing the song's score again hides its recordings
until each is lined up with the new score and published again. To give a song missing verses, use `add_verses.py`
(`docs/pdf-to-practice-track.md`, step 8): it keeps the recordings.

## How well it works

`choir.pth` is Spotify's [basic-pitch](https://github.com/spotify/basic-pitch) trained further on one
Finnish male choir's concerts. Three ways to listen were compared, with the same search after them
(December 2026): `choir.pth`; basic-pitch as published; and plain rules with no network (`--ear rules`).
`choir-bars.pth` is trained on the same choir in another way. It places the bars of a found song better, and finds the songs
of a whole concert worse (87 % of 366 songs right instead of 95 %), so each has its own job.

Bars placed within 1.5 seconds, one song in each recording, other choirs:

| recordings | `choir.pth` | basic-pitch | rules |
|---|---|---|---|
| Dagstuhl ChoirSet: small unaccompanied mixed choir, 20 takes of 2 pieces, 804 bars | 99.4 % | 99.9 % | 98.1 % |
| RUBATO: 66 recordings of 3 works, mostly with orchestra or organ, the whole score given, 4,078 bars | 97.8 % | 93.9 % | 95.3 % |
| the same 66, only the choir's parts given | 89.7 % | 86.3 % | 86.7 % |

The same recordings after step 2: bars written within 0.3 and 0.5 seconds, each way's steady offset taken off (a recording's marks
and a choir's slow attack differ by some hundredths):

| recordings | with `--bars` | `align.py`'s own times |
|---|---|---|
| Dagstuhl, 804 bars | 98.1 % / 99.8 % | 82.2 % / 86.4 % |
| RUBATO, 4,078 bars | 90.1 % / 94.9 % | 77.7 % / 82.9 % |

The settings were chosen with these recordings in view, so expect somewhat less elsewhere.

Two later changes to step 2 fixed the last bars of choir recordings where a shout followed the last chord at once and
short hits repeated notes that were still sounding. After the last chord, a sound that fits every chord a little (a shout,
applause) no longer holds the last bar line; and a short chord whose notes were already sounding is placed more by where
they start again. The table above is from before them. Measured again with `--bars`, without taking off each way's
offset (so the figures differ a little from the table's), within 0.3 and 0.5 seconds: Dagstuhl 98.1 % / 99.8 % before and
after; RUBATO 90.3 % / 95.2 % before, 89.1 % / 94.6 % after, the loss mostly in takes with orchestra.

A later change trusts a heard note start three times as much right after a breath or a pause (the sound fell 15 dB and
has risen 6 dB since, within 0.3 s), where a choir comes back in. Of 33 bar lines in this choir's concerts that were
checked by ear, 30 now land within 0.3 seconds, from 26. Measured as the paragraph above but with each bar taken out and
laid back in turn, all bars within 0.3 and 0.5 seconds: Dagstuhl 97.4 % / 99.0 % before, 98.0 % / 99.0 % after; RUBATO
88.9 % / 94.4 % before, 87.9 % / 93.5 % after.

Where the same chord sounds on both sides of a bar line, the sound has no mark of the line when it is tied, and only a
note start when it is struck again. There the chord before the line now keeps its printed length at the tempo it came in
with, and any wait is the later bar's. The 33 bar lines checked by ear stay at 30 within 0.3 seconds, none of them
worse. Of 4 stretches of bars checked against the live site, 4 now agree within 0.3 seconds, from 3: in the one fixed, a
line inside a long held chord had moved 1.7 seconds. Two of the three lines still off are of this kind and did not move.
Charging no extra cost for a written rest inside a bar was also tried; it brought one more checked line in, but cost
Dagstuhl 0.7 points, so it was left out. Dagstuhl 98.0 % / 99.0 % before and after; RUBATO 87.9 % / 93.5 % before,
87.9 % / 93.6 % after.

Whole concerts of the choir it was trained on (28 concerts; each tested with a version that had heard neither that
concert nor its songs): 91 % of 361 songs had their start, end and bars right. When the search was also told how
the choir had sung the songs in other concerts, it was 96 % with `choir.pth`, 82 % with the rules and 64 %
with basic-pitch, of 366 songs. `find.py` does not take such hints; `place.py` does.

What this does not tell:

- Whole concerts of other choirs were not tested, nor other male choirs.
- The search's settings were chosen on the same male choir, so expect somewhat less elsewhere.
- `choir.pth` tells single notes apart less well than basic-pitch does. Use basic-pitch itself to write down notes.

What it can't do: a song sung more than 3 semitones from the printed key, songs out of the given order, and
music the score lacks (a long solo introduction by somebody else can pull the first bars early).

## Another model, or none

`--ear <file>` listens with other weights. For basic-pitch as published, download
`assets/basic_pitch_pytorch_icassp_2022.pth` from [basic-pitch-torch](https://github.com/gudgud96/basic-pitch-torch).
`--ear rules` needs no weights and gives no times for `--bars`. With any weights the exact times are still made with `choir-bars.pth`. If the three put a song in different places, listen to it.

Credits and licences: [src/recordings/NOTICE.md](../src/recordings/NOTICE.md).
