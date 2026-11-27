#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
Live test: do reference clips keep speaker labels consistent across the parts of a long recording?

It sends ONE recording through the real OpenAI API twice, split into the same parts both times:
  1. BASELINE         - what `transcriber.py --speakers` does today (labels restart in every part)
  2. WITH REFERENCES  - the prototype: short clips of each speaker are sent along with later parts

Then it compares the two and writes everything to ./consistency_test_output/<timestamp>/.

Usage:
  python3 live_consistency_test.py meeting.mp3
  python3 live_consistency_test.py meeting.mp3 --expected-speakers 4 --truth truth.csv
"""
import argparse
import collections
import csv
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent

from dotenv import load_dotenv                       # noqa: E402
load_dotenv(HERE / ".env")                           # settings for this test (see env_consistency_test.example)
load_dotenv(HERE.parent / ".env")                    # the project's .env (API key, pause detection, prices, ...)

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("audio", help="a real meeting recording, ideally 20+ minutes with 3+ identifiable people")
ap.add_argument("--part-seconds", type=int, default=int(os.getenv("TEST_PART_SECONDS") or 300),
                help="target length of each part (default from TEST_PART_SECONDS in .env, else 300 = 5 min; "
                     "smaller = more parts = harder test)")
ap.add_argument("--expected-speakers", type=int, help="how many different people really speak in the recording")
ap.add_argument("--truth", help="optional CSV of who spoke when: start,end,name (seconds or mm:ss)")
ap.add_argument("--out", default="consistency_test_output", help="output folder (default ./consistency_test_output)")
ap.add_argument("--yes", action="store_true", help="skip the cost confirmation")
args = ap.parse_args()

src = Path(args.audio).expanduser().resolve()
out = Path(args.out).expanduser().resolve() / datetime.now().strftime("%Y%m%d_%H%M%S")
refs_dir = out / "reference_clips"
for d in (out, refs_dir):
    d.mkdir(parents=True, exist_ok=True)

os.environ["DATA_DIR"] = str(out / "_scratch")       # keep the prototype's own folders out of your real data/

if not src.is_file():
    sys.exit(f"File not found: {src}")
if not os.getenv("OPENAI_API_KEY"):
    sys.exit("OPENAI_API_KEY not found. Put it in .env (this folder or the project folder).")

sys.path.insert(0, str(HERE))
import transcriber_proto as T                        # noqa: E402
from openai import OpenAI                            # noqa: E402

if not shutil.which("ffmpeg"):
    sys.exit("ffmpeg is required (it also provides ffprobe).")


# ---------- helpers ----------
def parse_time(s: str) -> float:
    s = s.strip()
    if ":" in s:
        secs = 0.0
        for p in s.split(":"):
            secs = secs * 60 + float(p)
        return secs
    return float(s)


def load_truth(path):
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if len(row) < 3 or row[0].strip().startswith("#"):
                continue
            try:
                rows.append((parse_time(row[0]), parse_time(row[1]), row[2].strip()))
            except ValueError:
                continue   # header line
    if not rows:
        sys.exit(f"No usable rows in {path} (expected: start,end,name)")
    return rows


def per_part(run):
    rows = collections.defaultdict(lambda: collections.defaultdict(float))
    for s in run["segments"]:
        rows[s["part"]][s["speaker"]] += s["end"] - s["start"]
    return rows


def score(run, truth):
    """Return (same_person_one_label %, one_label_one_person %, person->label seconds, label->person seconds)."""
    p2l = collections.defaultdict(lambda: collections.defaultdict(float))
    l2p = collections.defaultdict(lambda: collections.defaultdict(float))
    for s in run["segments"]:
        for a, b, name in truth:
            ov = min(s["end"], b) - max(s["start"], a)
            if ov > 0:
                p2l[name][s["speaker"]] += ov
                l2p[s["speaker"]][name] += ov
    tot = sum(v for d in p2l.values() for v in d.values())
    if tot == 0:
        return None
    same = sum(max(d.values()) for d in p2l.values()) / tot * 100
    pure = sum(max(d.values()) for d in l2p.values()) / tot * 100
    return same, pure, p2l, l2p


def run_pass(client, chunks, consistency):
    T.SPEAKER_CONSISTENCY = consistency
    return T.run_speakers(client, chunks)


# ---------- plan + cost confirmation ----------
minutes = T.audio_minutes(src)
est = 2 * minutes * T.SPEAKER_EST_PER_MINUTE
print(f"\nRecording: {src.name}  ({minutes:.1f} min)")
print(f"This calls the API twice (baseline + with references): estimated cost about ${est:.2f}")
print(f"(estimate at ~${T.SPEAKER_EST_PER_MINUTE} per minute per run, SPEAKER_EST_PRICE_PER_MINUTE_USD; "
      "the real token-based cost is reported afterwards)")
if not args.yes and input("Proceed? [y/N] ").strip().lower() != "y":
    sys.exit("Cancelled.")

client = OpenAI()
_orig_extract = T.extract_reference


def _save_extract(chunk, seg, tmp, tag):               # keep a copy of every clip we send, so you can listen
    url, dur = _orig_extract(chunk, seg, tmp, tag)
    shutil.copy(tmp / f"ref_{tag}.wav", refs_dir / f"reference_part{tag}.wav")
    return url, dur


T.extract_reference = _save_extract
T.MAX_BYTES = 1                                        # force: compress, then split at pauses

results, errors = {}, {}
with tempfile.TemporaryDirectory() as t:
    chunks = T.prepare_chunks(src, Path(t), args.part_seconds)
    print(f"\nSplit into {len(chunks)} parts: " + ", ".join(f"{T.audio_minutes(c) * 60:.0f}s" for c in chunks))
    if len(chunks) < 3:
        print("WARNING: fewer than 3 parts. The test is weak. Use a longer recording or a smaller --part-seconds.")

    for key, consistency, title in (("baseline", False, "BASELINE (today's behaviour)"),
                                    ("refs", True, "WITH REFERENCE CLIPS (prototype)")):
        print(f"\n=== Running: {title} ===")
        try:
            results[key] = run_pass(client, chunks, consistency)
            name = "baseline" if key == "baseline" else "with_references"
            (out / f"{name}.txt").write_text(results[key]["text"], encoding="utf-8")
            (out / f"{name}_segments.json").write_text(
                json.dumps(results[key]["segments"], indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as e:                          # keep going: the error text is itself a test result
            errors[key] = f"{type(e).__name__}: {e}"
            print(f"!! {title} FAILED: {errors[key]}")


# ---------- analysis ----------
L = []
def say(line=""):
    L.append(line)

say("# Speaker-label consistency test")
say(f"- Recording: {src.name} ({minutes:.1f} min), {len(chunks)} parts of about {args.part_seconds}s")
say(f"- Run at: {datetime.now():%Y-%m-%d %H:%M}")
say()

for key, label in (("baseline", "Baseline"), ("refs", "With reference clips")):
    if key in errors:
        say(f"## {label}: FAILED")
        say(f"`{errors[key]}`")
        say()
        continue
    r = results[key]
    labels = sorted({s["speaker"] for s in r["segments"]})
    say(f"## {label}")
    say(f"- Distinct speaker labels used: **{len(labels)}** ({', '.join(labels)})")
    if args.expected_speakers:
        diff = len(labels) - args.expected_speakers
        say(f"- Expected people: {args.expected_speakers}. "
            + ("Matches." if diff == 0 else f"{abs(diff)} {'too many labels (someone was split)' if diff > 0 else 'too few labels (people were merged)'}."))
    if args.expected_speakers:
        say("  - Note: the label count cannot reveal people swapping labels between parts. Use a truth file or read the transcripts.")
    say(f"- Cost: ${r['cost']:.4f} ({r['cost_note']})")
    say("- Talk time per label in each part:")
    for p, d in sorted(per_part(r).items()):
        say(f"  - part {p}: " + ", ".join(f"{lab} {T.fmt_time(sec)}" for lab, sec in sorted(d.items(), key=lambda kv: -kv[1])))
    say()

if "baseline" in results and "refs" in results:
    r0, r1 = results["baseline"], results["refs"]
    say("## Comparison")
    if r0["cost"] > 0:
        say(f"- Cost with references vs baseline: ${r1['cost']:.4f} vs ${r0['cost']:.4f} "
            f"({(r1['cost'] / r0['cost'] - 1) * 100:+.1f}%)"
            + ("" if r0["cost_note"] == r1["cost_note"] == "from token usage" else "  [at least one figure is an estimate]"))
    say("- Reference audio sent per part: " + ", ".join(
        f"part {s['part']}: {s['refs_sent']} clip(s), {s['ref_seconds']:.0f}s" for s in r1["stats"]))

    # Did the API echo back the names we sent?  (names we send look like "Speaker A")
    echo = []
    for st in r1["stats"]:
        if st["refs_sent"]:
            names = {s["raw"] for s in r1["segments"] if s["part"] == st["part"] and s["raw"].startswith("Speaker ")}
            echo.append((st["part"], len(names)))
    if echo:
        bad = [p for p, n in echo if n == 0]
        say("- API returned our supplied names in: " + ", ".join(f"part {p} ({n} name(s))" for p, n in echo))
        if bad:
            say(f"  - **WARNING:** in part(s) {bad} none of the supplied names came back, so matching is NOT working "
                "there (or the API returns names in another form). Check with_references_segments.json (field `raw`).")

    if args.truth:
        truth = load_truth(args.truth)
        say()
        say(f"## Scored against your truth file ({len(truth)} turns)")
        say("| Run | Same person kept under ONE label | ONE label = ONE person |")
        say("|---|---|---|")
        details = {}
        for key, label in (("baseline", "Baseline"), ("refs", "With references")):
            sc = score(results[key], truth)
            if sc:
                say(f"| {label} | {sc[0]:.0f}% | {sc[1]:.0f}% |")
                details[label] = sc
            else:
                say(f"| {label} | no overlap with truth | |")
        say()
        say("The first column drops when one person is split across labels. The second drops when different people share a label "
            "(for example, a new person wrongly forced onto an existing name).")
        for label, (_, _, p2l, _) in details.items():
            say(f"- {label}: " + "; ".join(
                f"{name} -> " + ", ".join(f"{lab} {T.fmt_time(sec)}" for lab, sec in sorted(d.items(), key=lambda kv: -kv[1]))
                for name, d in sorted(p2l.items())))
    else:
        say()
        say("No truth file given. Judge by reading `baseline.txt` and `with_references.txt` side by side, "
            "and listen to `reference_clips/` (each clip must contain exactly one voice).")

say()
say("## Files")
say(f"- `{out}`: baseline.txt, with_references.txt, *_segments.json, reference_clips/*.wav, this summary")
summary = "\n".join(L)
(out / "summary.md").write_text(summary, encoding="utf-8")
print("\n" + "=" * 70 + "\n" + summary + "\n" + "=" * 70)
print(f"\nSaved to: {out}")
