# Speaker-label consistency: live test kit

A one-off experiment. It answers one question with your real API key and a real recording:

> When a long meeting is split into parts, do short reference clips of each speaker keep the
> `Speaker A / B / C` labels consistent from part to part?

**Nothing in your main project is changed.** `transcriber.py` and `README.md` one folder up stay exactly as
they are. This folder only adds two scripts:

| File | Purpose |
|---|---|
| `live_consistency_test.py` | Runs the test and writes a report |
| `transcriber_proto.py` | Copy of `transcriber.py` with the experimental reference-clip logic (used only by the test) |
| `env_consistency_test.example` | Optional settings for this kit (reference-clip limits, default part length). Copy to `.env` here to use |
| `README_CONSISTENCY_TEST.md` | These instructions |

## How the test works

The script splits **one recording** into parts (at pauses, like the real transcriber) and sends the
**same parts** to the API twice:

1. **Baseline:** what `--speakers` does today. Speaker labels restart in every part.
2. **With references:** after each part, a clean 2 to 8 second clip of each new speaker is cut out and sent along with
   the later parts (the API accepts up to four, using `known_speaker_names` and `known_speaker_references`).

It then compares the two runs.

## Before you start

Same setup as the main project: `python3`, `ffmpeg`, the packages from `requirements.txt`, and your
`OPENAI_API_KEY` in `.env`. The script reads the project's `.env` one folder up (API key, pause detection, prices and the
other settings), and an optional `.env` in this folder for the test's own settings. Copy `env_consistency_test.example` here as `.env` to change
them; it lists the prototype's extra settings (reference-clip limits, default part length) with their defaults.

**Choose the recording carefully. This decides how useful the test is.**

- 20 to 40 minutes is ideal, with **3 or more people** whose voices you can tell apart.
- Best case: people take turns **opening each part** (so a naive labeller would swap them) and **one person only
  joins later**. That tests whether a newcomer wrongly gets an existing person's name.
- You must be able to say who spoke when, either from memory while reading the transcripts or with a truth file.
- Avoid heavy crosstalk for this first test.

## Optional but recommended: a truth file

A small CSV saying who spoke when turns the result into numbers. It does not need to be complete. 4 to 6 clear
turns per part is plenty. Times can be seconds or `mm:ss`.

```
# start,end,name
0:12,0:41,Anna
0:44,1:10,Lars
5:20,5:48,Lars
5:52,6:15,Anna
11:03,11:30,Mia
```

## Run it

```bash
# simplest
python3 live_consistency_test.py meeting.mp3

# recommended: with the real headcount and a truth file
python3 live_consistency_test.py meeting.mp3 --expected-speakers 4 --truth truth.csv
```

| Option | Meaning |
|---|---|
| `--part-seconds N` | Target part length. Default `300` (5 min, setting `TEST_PART_SECONDS`), which gives a 30 min recording about 6 parts. Smaller means more parts and a harder test. The real transcriber uses `SPEAKER_SPLIT_TARGET_SECONDS` (default 2700 = 45 min) |
| `--expected-speakers N` | How many different people truly speak |
| `--truth FILE` | The CSV above |
| `--out DIR` | Output folder (default `./consistency_test_output`) |
| `--yes` | Skip the cost confirmation |

The script asks for confirmation first. **Cost:** it calls the API twice, so a 30 minute recording costs roughly
**$0.36 in total** at the ~$0.006 per minute third-party estimate (`SPEAKER_EST_PRICE_PER_MINUTE_USD`) (about $0.18 per run). The report then shows
the real token-based cost of both runs, which also tells you what the reference clips add.

It prints progress, takes a few minutes, and saves everything to `consistency_test_output/<timestamp>/`.

## What you get

| File | What it is |
|---|---|
| `summary.md` | The report (also printed to the terminal) |
| `baseline.txt` / `with_references.txt` | The two transcripts to compare side by side |
| `*_segments.json` | Raw segments; the `raw` field is exactly what the API returned for each speaker |
| `reference_clips/*.wav` | Every clip sent to the API. **Listen to a few: each must contain exactly one voice** |

## Reading the report

With a truth file you get two scores per run:

- **Same person kept under ONE label** drops when one person is split across several labels.
- **ONE label = ONE person** drops when different people share a label, for example when a newcomer is wrongly
  forced onto an existing name.

Without a truth file, compare the two transcripts and the "talk time per label in each part" lines. The label count
alone is not enough, because people can swap labels while the count stays correct.

## What the result means

These thresholds are my suggestion, not an OpenAI guideline.

| What you see | Meaning | Suggested decision |
|---|---|---|
| With references clearly better than baseline (both scores around 95% or more), no warnings, cost about +5% or less | It works | Adopt it in `--speakers` |
| Both runs similar and high | The test was too easy | Retest with more parts, or don't bother adopting |
| **API returned our supplied names**: WARNING for a part | Matching isn't working there, or names come back in another form | Don't adopt; send me `with_references_segments.json` |
| "ONE label = ONE person" low for references | Newcomers get forced onto known names | Don't adopt as is |
| `FAILED` with an error message for the references run | The API rejected the request (clip format, parameter form) | Send me the message; likely a small fix |
| Cost clearly higher than +5% | Clips are billed more heavily than expected | Decide whether the benefit is worth it |

## Limits of this test

- One recording shows one case. Voices, microphones and accents change results. If it is borderline, try a second meeting.
- Only four reference clips can be sent, so recordings with more than four speakers can't be fully tracked.
- A speaker who never has a turn of about 2.4 seconds or more in a part gets no clip.
- `gpt-4o-transcribe-diarize` shuts down on **February 26, 2027**. Whatever you decide only helps until then.

## Privacy and cleanup

The recording is sent to OpenAI twice, plus the short reference clips (slices of the same audio). Delete
`consistency_test_output/` when you're done; it contains your audio excerpts and transcripts.
