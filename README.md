# Stenowl

*A watchful little owl that listens to your meeting recordings and writes them down.*

Stenowl automatically transcribes meeting recordings with OpenAI's `gpt-transcribe` model and files
the audio and transcripts into an organised folder structure.

Drop an audio file into `data/inbox/`, and a few moments later you have a `.txt` and a `.md`
transcript sorted by year and month, with the original audio archived next to it.

**Full installation and operation guide for macOS, Windows and Linux (PDF):**
[`docs/Stenowl_Install_and_Operation_Guide.pdf`](docs/Stenowl_Install_and_Operation_Guide.pdf)

---

## Contents

1. [Features](#features)
2. [Requirements](#requirements)
3. [Installation](#installation)
4. [Configuration](#configuration)
5. [Folder structure](#folder-structure)
6. [Usage](#usage)
7. [Speaker labels (`--speakers`)](#speaker-labels---speakers)
8. [Running automatically on every new upload](#running-automatically-on-every-new-upload)
9. [Model, languages and costs](#model-languages-and-costs)
10. [How it works](#how-it-works)
11. [Output format](#output-format)
12. [Troubleshooting](#troubleshooting)
13. [FAQ](#faq)
14. [Platform support and project status](#platform-support-and-project-status)
15. [Contributing](#contributing)
16. [Disclaimer and privacy](#disclaimer-and-privacy)
17. [License](#license)

---

## Features

- **Two trigger modes:** a real-time watcher, or a scheduled task that checks the inbox.
- **Organised output:** transcripts and audio are filed by the recording's year and month.
- **Multilingual:** tuned for English, Spanish, Italian and Danish, including meetings that mix them.
- **Optional speaker labels:** add `--speakers` to see who said what (see the [caveats](#speaker-labels---speakers)).
- **Large files handled:** recordings over 25 MB are compressed and, if needed, split at natural pauses in the speech.
- **Safe by design:** audio is moved, never deleted; failed files are quarantined with an error note;
  files still being uploaded are never picked up half-finished.
- **Cost visibility:** every file's duration and estimated cost is logged and saved in its transcript.

## Requirements

| Requirement | Notes |
|---|---|
| Python 3.9+ | Run everything with `python3` |
| OpenAI API key | With access to `gpt-transcribe` |
| `ffmpeg` (includes `ffprobe`) | Needed for files over 25 MB and for duration/cost estimates |

Install ffmpeg:

```bash
# macOS (Homebrew)
brew install ffmpeg

# Debian / Ubuntu
sudo apt install ffmpeg

# Fedora (enable RPM Fusion first; the stock ffmpeg-free lacks the MP3 encoder used for large files)
sudo dnf install ffmpeg

# Windows (PowerShell)
winget install Gyan.FFmpeg
```

Step-by-step instructions for each operating system, including installing Python, are in the
[PDF guide](docs/Stenowl_Install_and_Operation_Guide.pdf).

## Installation

```bash
cd stenowl

# 1. (Recommended) create an isolated environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
python3 -m pip install -r requirements.txt

# 3. Add your API key
cp .env.example .env
nano .env          # set OPENAI_API_KEY=sk-...
```

**Windows (PowerShell).** The Python installer provides `python` and the `py` launcher; `python3` may not exist.
Use `py -3` (or `python`) wherever this README says `python3`:

```powershell
cd stenowl
py -3 -m venv .venv
.venv\Scripts\Activate.ps1     # if blocked: Set-ExecutionPolicy -Scope Process RemoteSigned
python -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env                    # set OPENAI_API_KEY=sk-...
```

> `.env` holds your secret key. The included `.gitignore` keeps it (and your `data/` folder) out of Git.

## Configuration

Every tunable value lives in `.env`, not in the code. `.env.example` lists **all** settings with their default
value and an explanation. Copy it to `.env` and keep only the lines you want to change. Only
`OPENAI_API_KEY` is required.

- A blank value, or a missing line, uses the built-in default (which matches `.env.example`).
- Settings are checked when the program starts. A bad value (for example `SILENCE_DB=loud`) stops it
  immediately with a message naming the setting and the allowed range.
- After editing `.env`, restart the watcher (`--watch` or the systemd service). Scheduled `--once` runs pick up
  changes automatically on their next run.

| Setting | Default | What it controls |
|---|---|---|
| **Required** | | |
| `OPENAI_API_KEY` | none | Your OpenAI API key |
| **Folders and logging** | | |
| `DATA_DIR` | `./data` | Where `inbox/`, `audio/`, `transcripts/`, `failed/` and `logs/` are created |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| **Transcription (default mode)** | | |
| `TRANSCRIBE_MODEL` | `gpt-transcribe` | Model for normal runs. It must accept the `languages` and `keywords` fields |
| `TRANSCRIBE_LANGUAGES` | `en,es,it,da` | Language hints (ISO 639-1 codes, comma-separated). `auto` sends no hint |
| `TRANSCRIBE_PROMPT` | blank | Free-text context about your meetings |
| `TRANSCRIBE_KEYWORDS` | blank | Literal terms you expect to hear: names, products, acronyms |
| **Which files are picked up** | | |
| `AUDIO_EXTENSIONS` | `.mp3,.mp4,.mpeg,.mpga,.m4a,.wav,.webm,.ogg,.flac,.aac,.opus` | File types processed from the inbox |
| `UPLOAD_STABLE_CHECKS` | `3` | How many times in a row the file size must be unchanged before processing |
| `UPLOAD_STABLE_INTERVAL_SECONDS` | `2` | Seconds between those checks |
| `LOCK_STALE_HOURS` | `6` | A leftover lock file older than this is ignored |
| **Large files: compression and splitting** | | |
| `MAX_UPLOAD_MB` | `24` | Files above this are compressed, then split if still too big (OpenAI's limit is 25) |
| `COMPRESS_BITRATE` | `32k` | Bitrate of the compressed mono MP3 |
| `COMPRESS_SAMPLE_RATE` | `16000` | Sample rate (Hz) of the compressed MP3 |
| `SPLIT_TARGET_SECONDS` | `600` | Target length of each part in default mode |
| `SPEAKER_SPLIT_TARGET_SECONDS` | `2700` | Target length of each part with `--speakers` |
| `SPLIT_LAST_PART_OVERRUN` | `0.1` | The last part may be this fraction longer, to avoid a tiny leftover part |
| **Pause detection (where to cut)** | | |
| `SILENCE_DB` | `-30` | Loudness below which audio counts as a pause. See [Tuning `SILENCE_DB`](#tuning-silence_db-for-your-environment) |
| `SILENCE_MIN_SECONDS` | `0.5` | A pause must last at least this long to be a cut point |
| `SPLIT_SEARCH_WINDOWS` | `0.8,0.5` | Where to look for a pause before each target time, as fractions of the part length, tried in order |
| **Cost reporting (USD)** | | |
| `PRICE_PER_MINUTE_USD` | `0.0045` | Default-mode price per minute of audio |
| `SPEAKER_TOKEN_PRICE_IN_PER_MILLION_USD` | `2.50` | `--speakers` price per 1M audio input tokens |
| `SPEAKER_TOKEN_PRICE_OUT_PER_MILLION_USD` | `10.00` | `--speakers` price per 1M output tokens |
| `SPEAKER_EST_PRICE_PER_MINUTE_USD` | `0.006` | Rough per-minute figure used only if the API returns no token usage |
| **Speaker labels (`--speakers`)** | | |
| `SPEAKER_MODEL` | `gpt-4o-transcribe-diarize` | Deprecated model used for speaker labels |
| `SPEAKER_MODEL_SHUTDOWN_DATE` | `2027-02-26` | After this date `--speakers` refuses to run |

Example `.env` that changes a few things:

```ini
OPENAI_API_KEY=sk-...
TRANSCRIBE_PROMPT=Internal product meetings at Acme ApS, mixed English, Spanish, Italian and Danish.
TRANSCRIBE_KEYWORDS=Acme, Q4 roadmap, OKR, Lars Nielsen
SILENCE_DB=-35
SPLIT_TARGET_SECONDS=900
```

Tips:

- Keywords are *hints*, not required output. Only list terms that really occur, and check that they
  improve accuracy without causing unspoken terms to appear.
- Keywords containing `<`, `>` or line breaks are automatically dropped, because the API rejects them.
- Language codes must be ones the API supports; it rejects unsupported codes.
- Prices are settings so that you can update them if OpenAI changes its pricing. The script only uses them
  for its cost estimates, never to limit spending.

Not configurable through `.env`: the folder names inside `DATA_DIR`, the file naming pattern, and the speaker
labels' wording. Those are part of the program's structure.

## Folder structure

All folders are created automatically on first run, including `data/` itself.

```
stenowl/
├── transcriber.py
├── requirements.txt
├── .env                          <- your settings (not committed)
└── data/
    ├── inbox/                    <- drop or upload new audio here
    ├── audio/
    │   └── 2026/2026-11/         <- original audio, after successful transcription
    ├── transcripts/
    │   └── 2026/2026-11/         <- .txt and .md transcript for each meeting
    ├── failed/                   <- files that errored, plus an .error.txt for each
    └── logs/
        └── transcriber.log
```

Naming and filing rules:

- Year and month come from the audio file's **modified time**, which is normally when it was recorded.
- Files are renamed to `YYYY-MM-DD_HHMM_original-name`, with spaces turned into underscores.
  For example, `Weekly Sync.mp3` becomes `2026-11-16_0954_Weekly_Sync.mp3`.
- The audio and its transcript share the same base name, so they are easy to pair up.
- If a name already exists, a numeric suffix (`_1`, `_2`, ...) is added; nothing is overwritten.

Supported audio formats by default: `mp3`, `mp4`, `mpeg`, `mpga`, `m4a`, `wav`, `webm`, `ogg`, `flac`, `aac`, `opus`
(change with `AUDIO_EXTENSIONS`). Other file types in the inbox are ignored.

## Usage

Run these from the project folder (with the virtual environment active if you created one).

**Process whatever is in the inbox, then exit.** Use this for scheduled tasks:

```bash
python3 transcriber.py --once
```

**Stay running and react the moment a file arrives.** Use this for real-time processing:

```bash
python3 transcriber.py --watch
```

Watch mode first processes anything already waiting in the inbox, then listens for new files.
Stop it with `Ctrl+C`.

**Add speaker labels** to either mode with `--speakers` (see the next section):

```bash
python3 transcriber.py --once --speakers
python3 transcriber.py --watch --speakers
```

| Option | Description |
|---|---|
| `--once` | Process the inbox and exit |
| `--watch` | Keep running and process files as they arrive |
| `--speakers` | Label who is speaking. Uses a deprecated model (see below). `--speaker` also works |

Exactly one of `--once` or `--watch` is required; `--speakers` is optional and combines with either.

## Speaker labels (`--speakers`)

By default the transcript is plain text with no indication of who is speaking, because the current
model, `gpt-transcribe`, does not provide speaker labels. Adding `--speakers` switches that run to
OpenAI's `gpt-4o-transcribe-diarize` model, which labels each segment with a speaker.

```bash
python3 transcriber.py --once --speakers
```

Example output:

```
[00:00] Speaker A: Welcome everyone, let's start with the budget.

[00:07] Speaker B: Thanks. I have the Q4 numbers ready.

[00:15] Speaker A: Great, go ahead.
```

Consecutive segments from the same speaker are merged. Labels are generic (`Speaker A`, `Speaker B`, ...);
the model tells speakers apart but does not know their names. A `.json` file with every segment
(speaker, text, start and end time in seconds) is also saved next to the transcript.

**Important caveats. Read these before relying on it.**

- **It is deprecated and shuts down on February 26, 2027.** OpenAI lists `gpt-4o-transcribe-diarize` on its
  deprecation list and names no replacement with speaker labels. After that date `--speakers` stops working
  (the script will tell you and exit). Normal runs without the flag are not affected.
- **Context hints are not supported.** The model ignores prompts, so `TRANSCRIBE_PROMPT` and
  `TRANSCRIBE_KEYWORDS` are not sent in this mode. No language hint is sent either: the language
  is detected automatically. Accuracy for names and jargon may be lower than in the default mode.
- **Long recordings.** Files over `MAX_UPLOAD_MB` are compressed and split into parts of about 45 minutes
  (`SPEAKER_SPLIT_TARGET_SECONDS`; the default mode uses 10 minutes, `SPLIT_TARGET_SECONDS`), cut at a pause in the speech. Speaker labels are assigned per part, so `Speaker A` in part 2 may not be the same
  person as `Speaker A` in part 1. The transcript marks each part boundary with a note. At the default 32 kbps
  compression, a recording of about 100 minutes or less fits in a single part.
- **Timestamps** are included only in this mode, as `[mm:ss]` (or `[h:mm:ss]` for long meetings).
- **Cost differs** from the default mode. See [Costs](#costs-from-openais-official-model-pages).

The mode applies to everything processed in that run. If you use cron or systemd, add the flag to the
command there. To use both modes, run two separate schedules with different `DATA_DIR` values, or
run `--speakers` manually only for the meetings that need it.

## Running automatically on every new upload

Pick one option.

### Option A: real-time watcher (recommended)

Runs continuously and triggers the instant a file lands in `data/inbox/`.

On Linux, keep it alive with systemd. Create `/etc/systemd/system/stenowl.service`
(adjust the paths and user):

```ini
[Unit]
Description=Stenowl meeting transcriber
After=network-online.target

[Service]
User=youruser
WorkingDirectory=/opt/stenowl
ExecStart=/opt/stenowl/.venv/bin/python3 transcriber.py --watch
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now stenowl
sudo systemctl status stenowl      # check it is running
journalctl -u stenowl -f           # follow live output
```

If you did not create a virtual environment, use `/usr/bin/python3` in `ExecStart` instead.
To label speakers, append `--speakers` to the `ExecStart` line.

### Option B: scheduled task (polling)

Checks the inbox on a schedule and exits. Overlapping runs are prevented by a lock file, so a long
transcription will not be started twice.

Use this option if the inbox is a network drive or a synced folder (Dropbox, OneDrive, Google Drive),
where file-change events can be unreliable.

**cron (Linux/macOS)**, every 2 minutes. Open the editor with `crontab -e`:

```cron
*/2 * * * * cd /opt/stenowl && /opt/stenowl/.venv/bin/python3 transcriber.py --once
```

Without a virtual environment, use `/usr/bin/python3` (check with `which python3`).
Cron does not load your shell profile, so the script reads the API key from `.env`, which is why
that file matters here.

**Windows Task Scheduler:** create a task with a trigger that repeats every 2 minutes, and set the
action to run `python3` (or `py -3` if `python3` is not available) with the arguments
`transcriber.py --once`, starting in the project folder.

## Model, languages and costs

**Model.** `gpt-transcribe` is used by default (`TRANSCRIBE_MODEL`). OpenAI lists `whisper-1`, `gpt-4o-transcribe`,
`gpt-4o-mini-transcribe` and `gpt-4o-transcribe-diarize` as deprecated, shutting down on
**February 26, 2027**.

The only exception is the optional `--speakers` mode, which uses the deprecated
`gpt-4o-transcribe-diarize` (`SPEAKER_MODEL`; see [Speaker labels](#speaker-labels---speakers)).

**Languages.** English, Spanish, Italian and Danish (`en`, `es`, `it`, `da`) are passed by default as language
hints in the `languages` parameter. Change them with `TRANSCRIBE_LANGUAGES`, or set it to `auto` to send no hint. The model also reports the languages it detected, which are saved
in each `.md` transcript.

### Costs (from OpenAI's official model pages)

| Mode | Model | Billing | Price |
|---|---|---|---|
| Default | `gpt-transcribe` | Per minute of audio | **$0.0045 per minute** |
| `--speakers` | `gpt-4o-transcribe-diarize` | Per token | **$2.50 per 1M audio input tokens** and **$10.00 per 1M output tokens** |

`gpt-transcribe` is a flat per-minute rate, so costs are predictable:

| Audio | Cost with `gpt-transcribe` |
|---|---|
| 1 hour meeting | $0.27 |
| 10 hours per month | $2.70 |
| 100 hours per month | $27.00 |

`gpt-4o-transcribe-diarize` is billed by tokens, so the cost depends on how much is spoken, not only the
audio length. OpenAI's own model page shows only the token prices. Third-party price trackers estimate it
at roughly **$0.006 per minute (about $0.36 per hour)**, which would make it around 33% more expensive than
`gpt-transcribe`. Treat that figure as a ballpark, not an official rate.

The rates used for the estimates are settings in `.env` (see [Configuration](#configuration)), so you can
update them if OpenAI changes its pricing.

How the script reports cost:

- Default mode: duration times $0.0045, logged as `est.`.
- `--speakers`: when the API returns token usage, the script computes the cost from the official token prices
  and labels it `from token usage`. If usage is missing, it falls back to $0.006 per minute and labels it `est.`.

The figures appear in the log and in each `.md` transcript. They are estimates; your OpenAI billing
dashboard is the authoritative record. Prices can change, so check the official sources:

- `gpt-transcribe`: https://developers.openai.com/api/docs/models/gpt-transcribe
- `gpt-4o-transcribe-diarize`: https://developers.openai.com/api/docs/models/gpt-4o-transcribe-diarize
- Pricing page: https://developers.openai.com/api/docs/pricing
- File transcription guide: https://developers.openai.com/api/docs/guides/speech-to-text

**Limitations.** `gpt-transcribe` returns plain text. It does not provide timestamps or speaker labels. Use `--speakers` if you need them.

## How it works

1. A new audio file appears in `data/inbox/` (detected by the watcher, or found by the scheduled run).
2. The script waits until the file size stops changing (`UPLOAD_STABLE_CHECKS` checks, `UPLOAD_STABLE_INTERVAL_SECONDS` apart), so partially uploaded files are skipped.
3. If the file is over `MAX_UPLOAD_MB` (default 24), it is converted with `ffmpeg` to a small mono MP3. If it is still
   too large, it is split into chunks of roughly `SPLIT_TARGET_SECONDS` (default 10 minutes; 45 with `--speakers`). Each cut is placed at the
   longest pause found near the target time, so sentences are not chopped in half. If no pause exists nearby,
   it cuts at the target time instead, and the log says so.
4. Each piece is sent to `gpt-transcribe` with the language hints and your optional prompt and keywords.
   With `--speakers`, it is sent to `gpt-4o-transcribe-diarize` instead, which returns speaker-labeled segments.
5. The pieces are joined into one transcript and written as `.txt` and `.md`.
6. The audio is moved to `data/audio/YYYY/YYYY-MM/`. On any error, it is moved to `data/failed/` instead.

## Output format

Each meeting produces two transcript files with the same base name.

`2026-11-16_0954_Weekly_Sync.txt` contains the plain transcript only.

`2026-11-16_0954_Weekly_Sync.md` contains the transcript plus metadata:

```markdown
# Meeting transcript: Weekly Sync

- **Recorded:** 2026-11-16 09:54
- **Source file:** Weekly Sync.mp3
- **Model:** gpt-transcribe
- **Detected languages:** es, en
- **Duration:** 1.5 min (est. cost $0.0068)
- **Transcribed:** 2026-11-16 09:54

---

(transcript text)
```

With `--speakers`, the `.txt` and `.md` contain one line per speaker turn (`[mm:ss] Speaker A: ...`), the
metadata shows `Speaker labels: yes`, and an extra `.json` file holds the raw segments.

## How large files are split

OpenAI accepts files up to 25 MB, so bigger recordings are processed in parts:

1. The audio is first compressed to mono MP3 (`COMPRESS_SAMPLE_RATE` 16 kHz, `COMPRESS_BITRATE` 32 kbps by default).
   This is plenty for speech and fits about 100 minutes into 25 MB, so most meetings never need splitting at all.
2. If it is still too large, `ffmpeg` scans it for pauses (quieter than `SILENCE_DB`, default -30 dB, for at least
   `SILENCE_MIN_SECONDS`, default 0.5 seconds).
3. Near each target time (every `SPLIT_TARGET_SECONDS`, default 10 minutes, or `SPEAKER_SPLIT_TARGET_SECONDS`, default 45,
   with `--speakers`), the script looks in the last 20% before the target and picks the **longest pause** there.
   If none exists, it widens the search to the last 50%. (These windows are `SPLIT_SEARCH_WINDOWS=0.8,0.5`.)
   Only if there is still no pause does it cut at the exact target time. The last part may run up to
   `SPLIT_LAST_PART_OVERRUN` (default 10%) longer, so a tiny leftover part is never created.
4. Each part is transcribed separately and the text is joined in order.

The log shows where it cut, for example `splitting at 09:48, 19:52 (all at pauses)`, or how many hard cuts it
had to make. All of these thresholds are settings in `.env`. If silence detection fails for any reason, the script logs a warning and
falls back to fixed-length cuts.

### Tuning `SILENCE_DB` for your environment

`SILENCE_DB` is a loudness threshold in decibels relative to full scale, so values are negative and
**closer to 0 means louder**. Audio quieter than the threshold counts as a pause. The rule that matters:

> The threshold must be **above the peak level of the background noise during a pause**, and well below the
> level of normal speech. Too low and no pauses are found, so cuts become hard cuts. Too high and quiet speech is
> mistaken for a pause.

Rough rules of thumb (estimates only; real values depend on microphone distance, gain, and any noise
suppression in your conferencing software):

| Environment | Typical noise peak during a pause | Suggested `SILENCE_DB` |
|---|---|---|
| Quiet meeting room, close microphone | about -50 to -40 dB | `-40` |
| **Typical office**: air conditioning hum, keyboards, distant chatter (**default**) | about -40 to -32 dB | `-30` |
| Noisy open office, or call recordings with automatic gain boosting the noise | about -32 to -24 dB | `-25` |

Normal speech usually peaks around -10 to -3 dB, so values above about -20 are rarely useful. Short sounds such
as a keyboard click inside a pause can interrupt it, because a pause must stay quiet for the whole
`SILENCE_MIN_SECONDS`. Constant typing during pauses therefore reduces how many pauses are found.

**To measure your own recordings** (needs `ffmpeg`, replace `meeting.mp3`):

```bash
# 1. Peak noise level in a moment when nobody is speaking (here 1.5 s starting at 20 s)
ffmpeg -hide_banner -nostats -ss 20 -t 1.5 -i meeting.mp3 -af astats -f null - 2>&1 | grep "Peak level dB" | tail -1

# 2. How many pauses each threshold finds across the whole recording
for db in -45 -40 -35 -30 -25 -20; do
  echo -n "$db dB: "
  ffmpeg -hide_banner -nostats -i meeting.mp3 -af silencedetect=noise=${db}dB:d=0.5 -f null - 2>&1 | grep -c silence_end
done
```

Set `SILENCE_DB` about 3 to 5 dB above the peak level from step 1, then use step 2 to confirm it finds a healthy
number of pauses (a normal meeting has many). If the count is 0, raise the value; if nearly every moment counts as
silence, lower it. Then set it in `.env`, for example `SILENCE_DB=-35`.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `OPENAI_API_KEY is not set` | Create `.env` from `.env.example` and add your key. Make sure it is in the project folder. |
| `ModuleNotFoundError` | Activate the virtual environment, then run `python3 -m pip install -r requirements.txt`. |
| Nothing happens after dropping a file | Check the extension is supported, the file is directly in `data/inbox/` (not a subfolder), and the script is running. Check `data/logs/transcriber.log`. |
| Large files fail | Confirm `ffmpeg` is installed (`ffmpeg -version`). The script logs a warning at startup if it is missing. |
| File ended up in `failed/` | Open the `.error.txt` beside it for the reason. After fixing the cause, move the audio back into `inbox/` to retry. Failed files are not retried automatically. |
| Duration shows `0.0 min` and cost `$0.0000` | `ffprobe` is missing. It is installed together with ffmpeg. |
| "Another run is active; exiting." | A previous scheduled run is still working. If a crash left a stale lock, delete `data/.transcriber.lock` (locks older than `LOCK_STALE_HOURS`, default 6, are ignored automatically). |
| Watch mode misses files on a network or synced drive | File events are unreliable there. Use the scheduled option (`--once`) instead. |
| `--speakers` fails with a model or parameter error | The model is deprecated and shuts down on Feb 26, 2027. Check the error in `failed/`. Without the flag the default model is used. |
| A transcript has an odd break or repeated words mid-sentence | The log line `splitting at ...` shows whether a hard cut was used. Recordings with constant background noise have few pauses; raise `SILENCE_DB` in `.env` (for example `SILENCE_DB=-25`) so the noise floor falls below the threshold. See [Tuning `SILENCE_DB`](#tuning-silence_db-for-your-environment). |
| Speaker labels change between parts | Expected for recordings split into parts. Labels restart in each part. See the notes in the transcript. |
| Names and jargon are worse with `--speakers` | That model does not support prompts or keywords. Use the default mode when accuracy on terms matters more than speaker labels. |
| Wrong date folder | The date comes from the file's modified time. Copying or downloading can change it. |
| API error about languages or keywords | Language codes are fixed and valid. Check that `TRANSCRIBE_KEYWORDS` has no unusual characters and that `TRANSCRIBE_PROMPT` is not very long. |

Logs are written to `data/logs/transcriber.log` and also printed to the terminal.

## FAQ

**Can I get speaker labels?** Yes, with `--speakers`, until OpenAI shuts the underlying model down on
February 26, 2027. See [Speaker labels](#speaker-labels---speakers).

**Can it identify speakers by name?** Not in this project. Labels are generic (`Speaker A`, `Speaker B`).
OpenAI's model can match speakers to short reference clips of known voices, but this project does not
implement that. Rename speakers manually in the transcript.

**Do I need to create the folders?** No. The script creates `data/` and every subfolder automatically.

**Can I change the languages?** Yes, with `TRANSCRIBE_LANGUAGES` in `.env` (for example `en,fr`), using ISO 639-1
codes. The API rejects unsupported codes. Set it to `auto` to send no hint at all.

**Can I keep the audio in the inbox after transcription?** The script always moves it into
`data/audio/`. Nothing is ever deleted.

**Can I transcribe the same file again?** Move the audio from `data/audio/...` back into `data/inbox/`.
A new transcript is created next to the old one, with a numeric suffix.

**Is my audio stored by OpenAI?** Audio is sent to OpenAI's API for processing. Review OpenAI's
data usage and retention policies if your meetings contain sensitive information.

## Platform support and project status

- **Linux:** the automated checks for this project were run on Linux.
- **macOS and Windows:** the code uses only cross-platform Python libraries and `ffmpeg`, and the installation
  and scheduling steps in the PDF guide use each system's standard tools, but they have not been verified on real
  macOS or Windows machines. If something does not work, please open an issue.
- **OpenAI API:** the core transcription flow has been run against the live API. The later additions (speaker labels
  with `--speakers`, pause-aware splitting of large files, and the `speaker-consistency-test/` kit) have so far
  been tested only with stand-in API clients and synthetic audio. Treat them as experimental until you have run
  them on your own recordings.
- `gpt-4o-transcribe-diarize`, used by `--speakers`, is deprecated by OpenAI and shuts down on 2027-02-26.

## Contributing

Issues and pull requests are welcome. Please keep contributions under the Apache License 2.0 (see below), do not
include real recordings, transcripts or API keys in issues or pull requests, and check that your changes compile
with `python3 -m py_compile transcriber.py` before submitting. By submitting a contribution you agree that it is
licensed under the same terms as the project (Apache-2.0, section 5 of the license).

## Disclaimer and privacy

- Stenowl is an independent project. It is not affiliated with, endorsed by, or sponsored by OpenAI. Names of
  OpenAI's services and models are trademarks of their respective owners.
- Recordings are sent to OpenAI's API for transcription. **You are responsible** for having the right to record and
  process your meetings (consent and recording laws vary by country and workplace), for protecting the transcripts,
  and for complying with OpenAI's terms and your organization's policies.
- Transcripts can contain errors. Do not rely on them where mistakes would matter (legal, medical, safety) without review.
- The software is provided "as is", without warranty, as set out in the license. Cost figures shown by the program
  are estimates; your OpenAI billing dashboard is the authoritative record.

## License

Licensed under the [Apache License, Version 2.0](LICENSE). See [NOTICE](NOTICE) for attribution and third-party notes.
Each source file carries the identifier `SPDX-License-Identifier: Apache-2.0`.
