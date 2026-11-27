#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# PROTOTYPE: copy of transcriber.py with experimental speaker-consistency support (reference clips).
# Used only by live_consistency_test.py. Your real transcriber.py is NOT modified by this file.
"""
PROTOTYPE of Stenowl: a watchful transcriber for meeting recordings
-----------------------------------------------------------------
Transcribes meeting audio files with the OpenAI API and files everything
into a structured folder tree.

Modes:
  python3 transcriber.py --once    Process everything currently in inbox/ and exit
                                   (use this for cron / Task Scheduler / systemd timer)
  python3 transcriber.py --watch   Stay running and react the moment a new file lands
                                   in inbox/ (real-time, event-driven)

Add --speakers to label who is speaking (optional; uses the deprecated
gpt-4o-transcribe-diarize model, which OpenAI shuts down on 2027-02-26):
  python3 transcriber.py --once --speakers

All tunable values (model, languages, prices, pause detection, split lengths, ...) live in .env;
see ../.env.example for the complete list.

Folder layout (created automatically):
  data/
    inbox/                       <- drop / upload new audio here
    audio/YYYY/YYYY-MM/          <- original audio, after successful transcription
    transcripts/YYYY/YYYY-MM/    <- .txt and .md transcript per meeting
    failed/                      <- files that errored (with .error.txt next to them)
    logs/transcriber.log
"""
import argparse
import base64
import string
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv(Path(__file__).parent / ".env")

# ---------- Settings ----------
# Every tunable value is read from the environment, normally your .env file. See ../.env.example for the
# full list with explanations. The defaults in this block are only a fallback so the program still runs
# if a line is missing from .env; they match ../.env.example exactly.
def _raw(name):
    value = os.getenv(name)
    return value.strip() if value and value.strip() else None   # blank = not set = use the default


def env_str(name, default=None):
    return _raw(name) or default


def _bounds(lo, hi):
    return " and ".join(x for x in (f">= {lo}" if lo is not None else "", f"<= {hi}" if hi is not None else "") if x)


def env_int(name, default, lo=None, hi=None):
    raw = _raw(name)
    try:
        value = int(raw) if raw is not None else default
    except ValueError:
        sys.exit(f"{name} must be a whole number, got {raw!r}")
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        sys.exit(f"{name} must be {_bounds(lo, hi)}, got {value}")
    return value


def env_float(name, default, lo=None, hi=None):
    raw = _raw(name)
    try:
        value = float(raw) if raw is not None else default
    except ValueError:
        sys.exit(f"{name} must be a number, got {raw!r}")
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        sys.exit(f"{name} must be {_bounds(lo, hi)}, got {value}")
    return value


def env_list(name, default):
    raw = _raw(name)
    return [x.strip() for x in raw.split(",") if x.strip()] if raw else list(default)


# Folders
BASE_DIR = Path(env_str("DATA_DIR", str(Path(__file__).parent / "data"))).resolve()
INBOX = BASE_DIR / "inbox"
AUDIO_DIR = BASE_DIR / "audio"
TRANSCRIPT_DIR = BASE_DIR / "transcripts"
FAILED_DIR = BASE_DIR / "failed"
LOG_DIR = BASE_DIR / "logs"
LOCK_FILE = BASE_DIR / ".transcriber.lock"
LOG_LEVEL = env_str("LOG_LEVEL", "INFO").upper()
if LOG_LEVEL not in ("DEBUG", "INFO", "WARNING", "ERROR"):
    sys.exit(f"LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR, got {LOG_LEVEL!r}")

# Default transcription model (whisper-1 and gpt-4o-* transcription models are deprecated, shut down Feb 26, 2027)
MODEL = env_str("TRANSCRIBE_MODEL", "gpt-transcribe")
_languages = [l.lower() for l in env_list("TRANSCRIBE_LANGUAGES", ["en", "es", "it", "da"])]
LANGUAGES = [] if _languages in (["auto"], ["none"]) else _languages   # "auto"/"none" = send no language hint
PRICE_PER_MINUTE = env_float("PRICE_PER_MINUTE_USD", 0.0045, lo=0)
PROMPT = env_str("TRANSCRIBE_PROMPT")
KEYWORDS = [k for k in env_list("TRANSCRIBE_KEYWORDS", []) if not any(c in k for c in "<>\r\n")]  # API rejects these

# Optional speaker-label model (--speakers). Deprecated by OpenAI.
SPEAKER_MODEL = env_str("SPEAKER_MODEL", "gpt-4o-transcribe-diarize")
try:
    SPEAKER_SHUTDOWN = date.fromisoformat(env_str("SPEAKER_MODEL_SHUTDOWN_DATE", "2027-02-26"))
except ValueError:
    sys.exit(f"SPEAKER_MODEL_SHUTDOWN_DATE must look like 2027-02-26, got {os.getenv('SPEAKER_MODEL_SHUTDOWN_DATE')!r}")
TOKEN_PRICE_IN = env_float("SPEAKER_TOKEN_PRICE_IN_PER_MILLION_USD", 2.50, lo=0) / 1_000_000
TOKEN_PRICE_OUT = env_float("SPEAKER_TOKEN_PRICE_OUT_PER_MILLION_USD", 10.00, lo=0) / 1_000_000
SPEAKER_EST_PER_MINUTE = env_float("SPEAKER_EST_PRICE_PER_MINUTE_USD", 0.006, lo=0)   # fallback if no token usage

# PROTOTYPE settings: speaker-label consistency via reference clips (see env_consistency_test.example)
SPEAKER_CONSISTENCY = (env_str("SPEAKER_CONSISTENCY", "1").lower() not in ("0", "false", "no", "off"))
MAX_REFS = env_int("SPEAKER_MAX_REFERENCES", 4, lo=1, hi=4)               # the API accepts at most four
REF_MARGIN = env_float("SPEAKER_REF_MARGIN_SECONDS", 0.2, lo=0, hi=2)     # trimmed off both ends of a clip
REF_MIN_SECONDS = env_float("SPEAKER_REF_MIN_SECONDS", 2.0, lo=2)         # the API requires clips of 2-10 s
REF_MAX_SECONDS = env_float("SPEAKER_REF_MAX_SECONDS", 8.0, lo=2, hi=10)

# Which files to pick up, and how large files are prepared
AUDIO_EXT = {e if e.startswith(".") else "." + e for e in (x.lower() for x in env_list(
    "AUDIO_EXTENSIONS", [".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".wav", ".webm", ".ogg", ".flac", ".aac", ".opus"]))}
MAX_BYTES = int(env_float("MAX_UPLOAD_MB", 24, lo=1, hi=25) * 1024 * 1024)   # API limit is 25 MB; keep a margin
SEGMENT_SECONDS = env_int("SPLIT_TARGET_SECONDS", 600, lo=30)                  # part length for long recordings
SPEAKER_SEGMENT_SECONDS = env_int("SPEAKER_SPLIT_TARGET_SECONDS", 2700, lo=30)  # longer in --speakers = fewer label resets
COMPRESS_BITRATE = env_str("COMPRESS_BITRATE", "32k")
if not re.fullmatch(r"\d{1,3}k", COMPRESS_BITRATE):
    sys.exit(f"COMPRESS_BITRATE must look like 32k or 64k, got {COMPRESS_BITRATE!r}")
COMPRESS_SAMPLE_RATE = env_int("COMPRESS_SAMPLE_RATE", 16000, lo=8000, hi=48000)

# Pause detection for splitting (see README, "How large files are split")
def _silence_db() -> str:
    raw = (_raw("SILENCE_DB") or "-30").lower().removesuffix("db").strip()
    try:
        value = float(raw)
    except ValueError:
        sys.exit(f"SILENCE_DB must be a number such as -30 or -30dB, got {os.getenv('SILENCE_DB')!r}")
    if not -90 <= value <= -10:
        sys.exit(f"SILENCE_DB must be between -90 and -10, got {value}")
    return f"{value:g}dB"


SILENCE_DB = _silence_db()
SILENCE_MIN_SECONDS = env_float("SILENCE_MIN_SECONDS", 0.5, lo=0.1, hi=10)
SPLIT_FRACTIONS = []
for _f in env_list("SPLIT_SEARCH_WINDOWS", ["0.8", "0.5"]):
    try:
        SPLIT_FRACTIONS.append(float(_f))
    except ValueError:
        sys.exit(f"SPLIT_SEARCH_WINDOWS must be numbers such as 0.8,0.5, got {_f!r}")
if not SPLIT_FRACTIONS or any(not 0 < f < 1 for f in SPLIT_FRACTIONS):
    sys.exit("SPLIT_SEARCH_WINDOWS values must be between 0 and 1 (for example 0.8,0.5)")

SPLIT_LAST_PART_OVERRUN = env_float("SPLIT_LAST_PART_OVERRUN", 0.1, lo=0, hi=0.5)

# Waiting for uploads to finish, and overlapping runs
STABLE_CHECKS = env_int("UPLOAD_STABLE_CHECKS", 3, lo=1)
STABLE_INTERVAL = env_float("UPLOAD_STABLE_INTERVAL_SECONDS", 2.0, lo=0.1)
LOCK_STALE_HOURS = env_float("LOCK_STALE_HOURS", 6.0, lo=0.1)

for d in (INBOX, AUDIO_DIR, TRANSCRIPT_DIR, FAILED_DIR, LOG_DIR):
    d.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL),
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_DIR / "transcriber.log", encoding="utf-8"), logging.StreamHandler()],
)
log = logging.getLogger("transcriber")


# ---------- Helpers ----------
def run(cmd):
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise RuntimeError(f"'{cmd[0]}' was not found. Install ffmpeg and make sure it is on your PATH.") from None
    except subprocess.CalledProcessError as e:   # surface ffmpeg's own message in failed/*.error.txt
        tail = (e.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-3:]
        raise RuntimeError(f"{Path(cmd[0]).name} failed (exit {e.returncode}): " + " | ".join(tail)) from e


def check_ffmpeg():
    """Warn early about an ffmpeg that is missing or cannot encode MP3 (needed to compress large files)."""
    exe = shutil.which("ffmpeg")
    if not exe:
        log.warning("ffmpeg not found: files over %.0f MB cannot be compressed/split, and cost estimates will be 0.",
                    MAX_BYTES / 1024 / 1024)
        return
    try:
        out = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    except OSError:
        return
    if "libmp3lame" not in out:
        log.warning("This ffmpeg has no MP3 encoder (libmp3lame), so large files cannot be compressed. "
                    "Install a full ffmpeg build (see the guide).")


def get(obj, key, default=None):
    """Read a field from either a dict or an SDK object."""
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def wait_until_stable(path: Path, checks=STABLE_CHECKS, interval=STABLE_INTERVAL):
    """Wait until the file size stops changing (i.e. upload finished)."""
    last = -1
    stable = 0
    while stable < checks:
        if not path.exists():
            return False
        size = path.stat().st_size
        stable = stable + 1 if size == last and size > 0 else 0
        last = size
        time.sleep(interval)
    return True


def find_silences(path: Path):
    """Return [(start, end), ...] in seconds for every pause found by ffmpeg's silencedetect."""
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
         "-af", f"silencedetect=noise={SILENCE_DB}:d={SILENCE_MIN_SECONDS}", "-f", "null", "-"],
        capture_output=True, text=True)
    silences = []
    for end, dur in re.findall(r"silence_end: ([\d.]+) \| silence_duration: ([\d.]+)", out.stderr):
        end, dur = float(end), float(dur)
        silences.append((end - dur, end))
    return silences


def choose_split_points(silences, total, target):
    """Pick cut times near every `target` seconds, preferring the longest pause in the window.

    Searches the windows in SPLIT_FRACTIONS in order (default: the last 20% before the target, then the
    last 50%). Only if no pause exists there does it fall back to a hard cut at the target. The last part may
    run up to SPLIT_LAST_PART_OVERRUN longer than the target, so no tiny leftover part is created.
    """
    points, hard_cuts, start = [], 0, 0.0
    while total - start > target * (1 + SPLIT_LAST_PART_OVERRUN):
        cut = None
        for lo in SPLIT_FRACTIONS:
            cands = [(e - s, (s + e) / 2) for s, e in silences
                     if start + target * lo <= (s + e) / 2 <= start + target]
            if cands:
                cut = max(cands)[1]   # longest pause; its midpoint
                break
        if cut is None:
            cut, hard_cuts = start + target, hard_cuts + 1
        points.append(cut)
        start = cut
    return points, hard_cuts


def split_at_silences(src: Path, tmp: Path, target: float):
    total = audio_minutes(src) * 60
    if total <= 0:
        raise RuntimeError("could not read duration")
    points, hard_cuts = choose_split_points(find_silences(src), total, target)
    log.info("  splitting at %s%s", ", ".join(fmt_time(p) for p in points),
             f" ({hard_cuts} hard cut(s): no pause found)" if hard_cuts else " (all at pauses)")
    bounds = [0.0] + points + [total]
    for i, (a, b) in enumerate(zip(bounds, bounds[1:])):
        run(["ffmpeg", "-y", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(src),
             "-c", "copy", str(tmp / f"chunk_{i:04d}.mp3")])
    return sorted(tmp.glob("chunk_*.mp3"))


def prepare_chunks(src: Path, tmp: Path, segment_seconds=SEGMENT_SECONDS):
    """Return a list of files small enough for the API (compress, then split if needed)."""
    if src.stat().st_size <= MAX_BYTES:
        return [src]

    # 1) Compress to mono MP3 (default 16 kHz, 32 kbps: plenty for speech)
    small = tmp / "compressed.mp3"
    run(["ffmpeg", "-y", "-i", str(src), "-vn", "-ac", "1",
         "-ar", str(COMPRESS_SAMPLE_RATE), "-b:a", COMPRESS_BITRATE, str(small)])
    if small.stat().st_size <= MAX_BYTES:
        return [small]

    # 2) Still too big -> split near every `segment_seconds`, at a pause in the speech
    try:
        return split_at_silences(small, tmp, segment_seconds)
    except Exception as e:
        log.warning("Silence-based split failed (%s); falling back to fixed-length cuts.", e)
        for old in tmp.glob("chunk_*.mp3"):
            old.unlink()
        pattern = str(tmp / "chunk_%04d.mp3")
        run(["ffmpeg", "-y", "-i", str(small), "-f", "segment",
             "-segment_time", str(segment_seconds), "-c", "copy", pattern])
        return sorted(tmp.glob("chunk_*.mp3"))


def audio_minutes(path: Path) -> float:
    """Audio duration in minutes (needs ffprobe, which ships with ffmpeg)."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, check=True)
        return float(out.stdout.strip()) / 60
    except Exception:
        return 0.0


def fmt_time(seconds: float) -> str:
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"


def unique(path: Path) -> Path:
    if not path.exists():
        return path
    i = 1
    while True:
        cand = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not cand.exists():
            return cand
        i += 1


# ---------- Default mode: gpt-transcribe ----------
def transcribe_file(client: OpenAI, path: Path):
    """Returns (text, [detected language codes])."""
    extra = {}
    if LANGUAGES:                      # gpt-transcribe uses `languages` (not `language`); omitted = auto-detect
        extra["languages"] = LANGUAGES
    if KEYWORDS:
        extra["keywords"] = KEYWORDS
    kwargs = {"model": MODEL}
    if extra:
        kwargs["extra_body"] = extra
    if PROMPT:
        kwargs["prompt"] = PROMPT
    with open(path, "rb") as f:
        result = client.audio.transcriptions.create(file=f, **kwargs)
    langs = [l["code"] if isinstance(l, dict) else getattr(l, "code", "")
             for l in (getattr(result, "languages", None) or [])]
    return result.text, langs


def run_standard(client: OpenAI, chunks):
    minutes = sum(audio_minutes(c) for c in chunks)
    parts, detected = [], []
    for i, chunk in enumerate(chunks, 1):
        log.info("  transcribing part %d/%d", i, len(chunks))
        text_part, langs = transcribe_file(client, chunk)
        parts.append(text_part.strip())
        detected += [l for l in langs if l and l not in detected]
    return {
        "model": MODEL,
        "text": "\n\n".join(parts),
        "languages": detected,
        "minutes": minutes,
        "cost": minutes * PRICE_PER_MINUTE,
        "cost_note": "est.",
        "segments": None,
    }


# ---------- Optional mode: speaker labels (deprecated model) ----------
def speaker_label(raw) -> str:
    raw = str(raw or "?").strip()
    return raw if len(raw) > 1 else f"Speaker {raw}"


def canon_name(n: int) -> str:
    return f"Speaker {string.ascii_uppercase[n]}" if n < 26 else f"Speaker {n + 1}"


def extract_reference(chunk: Path, seg, tmp: Path, tag: str):
    """Cut a clean 2-8 s clip of one speaker out of a chunk; return (data_url, seconds)."""
    start = seg["start"] + REF_MARGIN
    dur = min(seg["end"] - seg["start"] - 2 * REF_MARGIN, REF_MAX_SECONDS)
    out = tmp / f"ref_{tag}.wav"
    run(["ffmpeg", "-y", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(chunk),
         "-ac", "1", "-ar", "16000", str(out)])
    return "data:audio/wav;base64," + base64.b64encode(out.read_bytes()).decode(), dur


def transcribe_file_speakers(client: OpenAI, path: Path, known=None):
    extra = {"response_format": "diarized_json", "chunking_strategy": "auto"}
    if known:   # known = [(name, data_url), ...]
        extra["known_speaker_names"] = [n for n, _ in known]
        extra["known_speaker_references"] = [u for _, u in known]
    with open(path, "rb") as f:
        result = client.audio.transcriptions.create(model=SPEAKER_MODEL, file=f, extra_body=extra)
    segments = []
    for s in (get(result, "segments") or []):
        segments.append({
            "raw": str(get(s, "speaker") or "?"),
            "speaker": speaker_label(get(s, "speaker")),
            "text": (get(s, "text") or "").strip(),
            "start": float(get(s, "start") or 0.0),
            "end": float(get(s, "end") or 0.0),
        })
    if not segments:
        segments = [{"raw": "?", "speaker": "Unknown speaker", "text": (get(result, "text") or "").strip(),
                     "start": 0.0, "end": 0.0}]
    usage = get(result, "usage")
    tin, tout = get(usage, "input_tokens"), get(usage, "output_tokens")
    cost = tin * TOKEN_PRICE_IN + tout * TOKEN_PRICE_OUT if tin is not None and tout is not None else None
    return segments, cost


def run_speakers(client: OpenAI, chunks):
    lines, all_segments, stats = [], [], []
    minutes_total, cost_total, exact = 0.0, 0.0, True
    offset, n_canon = 0.0, 0
    registry, ref_secs = {}, {}      # canonical label -> reference data URL / its length
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        for i, chunk in enumerate(chunks, 1):
            log.info("  transcribing part %d/%d with speaker labels", i, len(chunks))
            mins = audio_minutes(chunk)
            known = list(registry.items()) if SPEAKER_CONSISTENCY else None
            segments, cost = transcribe_file_speakers(client, chunk, known)
            stats.append({"part": i, "refs_sent": len(known or []),
                          "ref_seconds": sum(ref_secs[n] for n, _ in (known or []))})

            if SPEAKER_CONSISTENCY:
                local = {}
                for s in segments:              # 1) map the API's labels onto stable ones
                    if s["raw"] in registry:
                        s["speaker"] = s["raw"]
                    else:
                        if s["raw"] not in local:
                            local[s["raw"]] = canon_name(n_canon)
                            n_canon += 1
                        s["speaker"] = local[s["raw"]]
                talk = {}
                for s in segments:
                    talk[s["speaker"]] = talk.get(s["speaker"], 0) + s["end"] - s["start"]
                for spk in sorted(talk, key=talk.get, reverse=True):   # 2) remember new speakers
                    if len(registry) >= MAX_REFS:
                        break
                    if spk in registry:
                        continue
                    best = max((s for s in segments if s["speaker"] == spk), key=lambda s: s["end"] - s["start"])
                    if best["end"] - best["start"] >= REF_MIN_SECONDS + 2 * REF_MARGIN:
                        registry[spk], ref_secs[spk] = extract_reference(chunk, best, tmp, f"{i}_{len(registry)}")

            if i > 1:
                note = ("speakers matched to earlier parts using reference clips" if SPEAKER_CONSISTENCY
                        else "speaker labels may not match the previous part")
                lines.append(f"--- Part {i} (starts at {fmt_time(offset)}): {note} ---")
            prev = None
            for s in segments:
                start = s["start"] + offset
                all_segments.append({**s, "start": start, "end": s["end"] + offset, "part": i})
                if prev and prev["speaker"] == s["speaker"]:
                    prev["text"] += " " + s["text"]
                else:
                    prev = {"speaker": s["speaker"], "text": s["text"], "start": start}
                    lines.append(prev)
            minutes_total += mins
            offset += mins * 60
            if cost is None:
                exact = False
                cost_total += mins * SPEAKER_EST_PER_MINUTE
            else:
                cost_total += cost

    rendered = [l if isinstance(l, str) else f"[{fmt_time(l['start'])}] {l['speaker']}: {l['text']}" for l in lines]
    return {"model": SPEAKER_MODEL, "text": "\n\n".join(rendered), "languages": [], "minutes": minutes_total,
            "cost": cost_total, "cost_note": "from token usage" if exact else "est.",
            "segments": all_segments, "stats": stats}


# ---------- Core ----------
def process(path: Path, client: OpenAI, speakers: bool = False):
    log.info("Processing %s%s", path.name, " [speaker labels]" if speakers else "")
    if not wait_until_stable(path):
        log.warning("File vanished: %s", path)
        return

    recorded = datetime.fromtimestamp(path.stat().st_mtime)
    slug = f"{recorded:%Y-%m-%d_%H%M}_{path.stem.replace(' ', '_')}"
    sub = Path(f"{recorded:%Y}") / f"{recorded:%Y-%m}"

    try:
        with tempfile.TemporaryDirectory() as t:
            seg_len = SPEAKER_SEGMENT_SECONDS if speakers else SEGMENT_SECONDS
            chunks = prepare_chunks(path, Path(t), seg_len)
            r = run_speakers(client, chunks) if speakers else run_standard(client, chunks)

        t_dir = TRANSCRIPT_DIR / sub
        a_dir = AUDIO_DIR / sub
        t_dir.mkdir(parents=True, exist_ok=True)
        a_dir.mkdir(parents=True, exist_ok=True)

        txt = unique(t_dir / f"{slug}.txt")
        txt.write_text(r["text"], encoding="utf-8")

        model_line = f"{r['model']}" + (" (deprecated, shuts down 2027-02-26)" if speakers else "")
        langs_line = ", ".join(r["languages"]) or "n/a"
        md = txt.with_suffix(".md")
        md.write_text(
            f"# Meeting transcript: {path.stem}\n\n"
            f"- **Recorded:** {recorded:%Y-%m-%d %H:%M}\n"
            f"- **Source file:** {path.name}\n"
            f"- **Model:** {model_line}\n"
            f"- **Speaker labels:** {'yes' if speakers else 'no'}\n"
            f"- **Detected languages:** {langs_line}\n"
            f"- **Duration:** {r['minutes']:.1f} min (cost ${r['cost']:.4f}, {r['cost_note']})\n"
            f"- **Transcribed:** {datetime.now():%Y-%m-%d %H:%M}\n\n---\n\n{r['text']}\n",
            encoding="utf-8",
        )
        if r["segments"]:
            txt.with_suffix(".json").write_text(
                json.dumps(r["segments"], indent=2, ensure_ascii=False), encoding="utf-8")

        dest = unique(a_dir / f"{slug}{path.suffix.lower()}")
        shutil.move(str(path), dest)
        log.info("Done -> %s | %.1f min | cost $%.4f (%s)",
                 txt.relative_to(BASE_DIR), r["minutes"], r["cost"], r["cost_note"])

    except Exception as e:
        log.exception("Failed: %s", path.name)
        dest = unique(FAILED_DIR / path.name)
        shutil.move(str(path), dest)
        dest.with_suffix(dest.suffix + ".error.txt").write_text(str(e), encoding="utf-8")


def pending():
    return sorted(p for p in INBOX.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXT)


def acquire_lock():
    """Prevent overlapping runs (e.g. cron firing while a long job is running)."""
    if LOCK_FILE.exists() and time.time() - LOCK_FILE.stat().st_mtime < LOCK_STALE_HOURS * 3600:
        return False
    LOCK_FILE.write_text(str(os.getpid()))
    return True


def run_once(client, speakers=False):
    if not acquire_lock():
        log.info("Another run is active; exiting.")
        return
    try:
        for p in pending():
            process(p, client, speakers)
    finally:
        LOCK_FILE.unlink(missing_ok=True)


def run_watch(client, speakers=False):
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    class Handler(FileSystemEventHandler):
        def _go(self, p):
            p = Path(p)
            if p.suffix.lower() in AUDIO_EXT and p.parent == INBOX:
                process(p, client, speakers)

        def on_created(self, e):
            if not e.is_directory:
                self._go(e.src_path)

        def on_moved(self, e):
            if not e.is_directory:
                self._go(e.dest_path)

    run_once(client, speakers)  # catch anything that arrived while we were offline
    obs = Observer()
    obs.schedule(Handler(), str(INBOX), recursive=False)
    obs.start()
    log.info("Watching %s ... (Ctrl+C to stop)", INBOX)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        obs.stop()
    obs.join()


def main():
    ap = argparse.ArgumentParser(description="Transcribe meeting recordings with the OpenAI API.")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--once", action="store_true", help="process inbox and exit")
    g.add_argument("--watch", action="store_true", help="watch inbox continuously")
    ap.add_argument("--speakers", "--speaker", dest="speakers", action="store_true",
                    help=f"label who is speaking (uses deprecated {SPEAKER_MODEL}; "
                         f"shuts down {SPEAKER_SHUTDOWN:%Y-%m-%d})")
    args = ap.parse_args()

    if not os.getenv("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY is not set (see ../.env.example)")
    check_ffmpeg()

    if args.speakers:
        if date.today() >= SPEAKER_SHUTDOWN:
            sys.exit(f"--speakers relies on {SPEAKER_MODEL}, which OpenAI shut down on "
                     f"{SPEAKER_SHUTDOWN:%Y-%m-%d}. Run without --speakers.")
        log.warning("--speakers uses the deprecated %s (shuts down %s). "
                    "Prompt, keywords and language hints are not supported in this mode.",
                    SPEAKER_MODEL, SPEAKER_SHUTDOWN)

    client = OpenAI()
    if args.once:
        run_once(client, args.speakers)
    else:
        run_watch(client, args.speakers)


if __name__ == "__main__":
    main()
