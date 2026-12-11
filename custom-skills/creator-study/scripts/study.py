#!/usr/bin/env python3
"""creator-study: pick an account's most-viewed short videos, download them for
private analysis, and measure how they are made.

Stages (each one reads the previous stage's files, so a run can resume):

  rank       list the account's videos and keep the top N by views -> ranked.json
  fetch      download each ranked video, its metadata and its subtitles
  analyse    per video: probe, shot cuts, hook frames, shot frames, contact
             sheet, transcript, speech pace, loudness, audio hits -> metrics.json
  summarise  medians and ranges across all videos -> summary.json, summary.md
  run        all four in order

Usage:
  python study.py run https://www.tiktok.com/@someone --top 20
  python study.py run https://www.youtube.com/@someone --top 20
  python study.py run https://www.instagram.com/someone/ --cookies-from-browser firefox
  python study.py run --urls links.txt --name someone      (your own list of links)

Needs ffmpeg and ffprobe on PATH, and `pip install yt-dlp` (plus `gallery-dl`
for Instagram and X, and optionally `faster-whisper` for videos without
subtitles). Analysis only: never re-upload what this downloads.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

HOOK_SECONDS = 3.0
HOOK_FRAME_TIMES = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
MAX_SHOT_FRAMES = 24
FRAME_WIDTH = 360
SCENE_THRESHOLD = 0.3


# --------------------------------------------------------------------------- utils

def log(msg: str) -> None:
    print(f"[creator-study] {msg}", file=sys.stderr, flush=True)


def run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-8:])
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd[:4])} ...\n{tail}")
    return proc


def need_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            sys.exit(f"{tool} not found on PATH. Install it (Windows: `winget install Gyan.FFmpeg`) and open a new terminal.")


def module_cmd(module: str) -> list[str]:
    """Run yt-dlp / gallery-dl as `python -m`, so they work on Windows without PATH edits."""
    try:
        __import__(module)
    except ImportError:
        pkg = {"yt_dlp": "yt-dlp", "gallery_dl": "gallery-dl"}[module]
        spec = '"yt-dlp[default]"' if pkg == "yt-dlp" else pkg
        sys.exit(f"{pkg} is not installed. Run: {Path(sys.executable).name} -m pip install -U {spec}")
    return [sys.executable, "-m", module]


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def median(values):
    values = [v for v in values if v is not None]
    return round(statistics.median(values), 3) if values else None


def fmt_count(n) -> str:
    if n is None:
        return "?"
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= size:
            return f"{n / size:.1f}{suffix}"
    return str(int(n))


# ------------------------------------------------------------------------ platform

def detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if host.endswith("youtube.com") or host == "youtu.be":
        return "youtube"
    if host.endswith("tiktok.com"):
        return "tiktok"
    if host.endswith("instagram.com"):
        return "instagram"
    if host.endswith("x.com") or host.endswith("twitter.com"):
        return "x"
    return "other"


def account_handle(url: str) -> str:
    parts = [p for p in urlparse(url).path.split("/") if p]
    for p in parts:
        if p.startswith("@"):
            return p[1:]
    return parts[0] if parts else "account"


def listing_url(url: str, platform: str, tab: str) -> str:
    url = url.split("?")[0].rstrip("/")
    if platform == "youtube" and not re.search(r"/(shorts|videos|streams)$", url):
        return f"{url}/{tab}"
    if platform == "instagram" and not url.endswith("/reels"):
        return f"{url}/reels/"
    if platform == "x" and not url.endswith("/media"):
        return f"{url}/media"
    return url


# -------------------------------------------------------------------------- rank

def cookie_args(args, tool: str) -> list[str]:
    out = []
    if args.cookies:
        out += ["--cookies", args.cookies]
    if args.cookies_from_browser:
        out += ["--cookies-from-browser", args.cookies_from_browser]
    return out


def js_runtime_args() -> list[str]:
    """YouTube needs a JavaScript runtime for yt-dlp. Deno is its default; Node (which the
    video pipeline already has) works when named."""
    if not shutil.which("deno") and shutil.which("node"):
        return ["--js-runtimes", "node"]
    return []


def list_with_ytdlp(url: str, args) -> list[dict]:
    cmd = module_cmd("yt_dlp") + ["-J", "--flat-playlist", "--playlist-end", str(args.scan),
                                  "--ignore-errors", "--no-warnings"] + js_runtime_args() + cookie_args(args, "yt-dlp") + [url]
    data = json.loads(run(cmd).stdout or "{}")
    entries = []
    for e in data.get("entries") or []:
        if not e:
            continue
        entries.append({
            "id": e.get("id"),
            "url": e.get("webpage_url") or e.get("url"),
            "title": e.get("title") or e.get("description") or "",
            "views": e.get("view_count"),
            "likes": e.get("like_count"),
            "comments": e.get("comment_count"),
            "duration": e.get("duration"),
            "timestamp": e.get("timestamp"),
        })
    return entries


def list_with_gallerydl(url: str, args, platform: str) -> list[dict]:
    cmd = module_cmd("gallery_dl") + ["-j", "--range", f"1-{args.scan * 3}"] + cookie_args(args, "gallery-dl") + [url]
    proc = run(cmd, check=False)
    try:
        messages = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        raise RuntimeError(f"gallery-dl returned no listing. Its message was:\n{proc.stderr[-800:]}")
    seen, entries = set(), []
    for msg in messages:
        if not isinstance(msg, list) or len(msg) < 3 or not isinstance(msg[2], dict):
            continue
        kw = msg[2]
        if kw.get("extension") not in ("mp4", "mov", "webm") and not kw.get("video_url"):
            continue
        if platform == "instagram":
            vid = kw.get("post_shortcode") or kw.get("shortcode")
            page = kw.get("post_url") or f"https://www.instagram.com/reel/{vid}/"
            views = kw.get("video_view_count") or kw.get("play_count") or kw.get("view_count")
            title = kw.get("description") or ""
            likes = kw.get("likes")
        else:
            vid = str(kw.get("tweet_id"))
            author = (kw.get("author") or {}).get("name") or account_handle(url)
            page = f"https://x.com/{author}/status/{vid}"
            views = kw.get("view_count")
            title = kw.get("content") or ""
            likes = kw.get("favorite_count")
        if not vid or vid in seen:
            continue
        seen.add(vid)
        entries.append({"id": vid, "url": page, "title": title[:200], "views": views or None,
                        "likes": likes, "comments": None, "duration": None, "timestamp": None})
        if len(entries) >= args.scan:
            break
    return entries


def enrich_one(url: str, args) -> dict:
    cmd = module_cmd("yt_dlp") + ["-J", "--skip-download", "--no-warnings"] + js_runtime_args() + cookie_args(args, "yt-dlp") + [url]
    proc = run(cmd, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    info = json.loads(proc.stdout)
    return {"views": info.get("view_count"), "likes": info.get("like_count"),
            "comments": info.get("comment_count"), "duration": info.get("duration"),
            "title": info.get("title") or info.get("description") or "", "timestamp": info.get("timestamp")}


def rank_entries(entries: list[dict], top: int) -> tuple[list[dict], str]:
    with_views = [e for e in entries if e.get("views") is not None]
    metric = "views"
    if len(with_views) < max(3, len(entries) // 2):
        metric = "likes"  # Instagram often hides play counts from listings
    key = (lambda e: e.get(metric) if e.get(metric) is not None else -1)
    ranked = sorted(entries, key=key, reverse=True)[:top]
    for i, e in enumerate(ranked, 1):
        e["rank"] = i
    return ranked, metric


def cmd_rank(args) -> Path:
    if args.urls:
        links = [ln.strip() for ln in Path(args.urls).read_text(encoding="utf-8").splitlines()
                 if ln.strip() and not ln.strip().startswith("#")]
        platform = detect_platform(links[0]) if links else "other"
        name = args.name or Path(args.urls).stem
        out = Path(args.out or Path("studies") / f"{platform}-{name}")
        log(f"reading metadata for {len(links)} links")
        entries = []
        for i, link in enumerate(links):
            meta = enrich_one(link, args)
            entries.append({"id": f"link{i + 1:03d}", "url": link, "title": "", "views": None, "likes": None,
                            "comments": None, "duration": None, "timestamp": None, **{k: v for k, v in meta.items() if v is not None}})
            time.sleep(args.sleep)
        source = args.urls
    else:
        platform = detect_platform(args.account)
        name = args.name or account_handle(args.account)
        out = Path(args.out or Path("studies") / f"{platform}-{name}")
        source = listing_url(args.account, platform, args.tab)
        log(f"listing up to {args.scan} videos from {source}")
        if platform in ("instagram", "x"):
            entries = list_with_gallerydl(source, args, platform)
        else:
            entries = list_with_ytdlp(source, args)
        if not entries:
            sys.exit("No videos found. The account may be private, need cookies (--cookies-from-browser firefox), "
                     "or the platform changed its pages: update yt-dlp/gallery-dl, or pass your own links with --urls.")
        missing = [e for e in entries if e.get("views") is None]
        if platform in ("youtube", "tiktok") and len(missing) > len(entries) // 2:
            log(f"{len(missing)} listed videos have no view count; reading each one (slower)")
            for e in missing[: args.scan]:
                e.update({k: v for k, v in enrich_one(e["url"], args).items() if v is not None})
                time.sleep(args.sleep)
    write_json(out / "listing.json", {"source": source, "platform": platform, "scanned": len(entries), "entries": entries})
    ranked, metric = rank_entries(entries, args.top)
    write_json(out / "ranked.json", {"source": source, "platform": platform, "account": name, "rank_metric": metric,
                                     "scanned": len(entries), "videos": ranked})
    log(f"kept top {len(ranked)} of {len(entries)} by {metric} -> {out / 'ranked.json'}")
    return out


# ------------------------------------------------------------------------- fetch

def video_dir(study: Path, v: dict) -> Path:
    safe = re.sub(r"[^\w.-]", "_", str(v["id"]))[:40]
    return study / "videos" / f"{v['rank']:02d}-{safe}"


def find_video(d: Path) -> Path | None:
    for ext in ("mp4", "mkv", "webm", "mov"):
        hits = sorted(p for p in d.glob(f"*.{ext}") if not p.name.startswith("audio"))
        if hits:
            return hits[0]
    return None


def cmd_fetch(args) -> None:
    study = Path(args.study)
    ranked = read_json(study / "ranked.json")
    platform = ranked["platform"]
    for i, v in enumerate(ranked["videos"]):
        d = video_dir(study, v)
        d.mkdir(parents=True, exist_ok=True)
        if find_video(d):
            continue
        log(f"downloading #{v['rank']} ({fmt_count(v.get(ranked['rank_metric']))} {ranked['rank_metric']}) {v['url']}")
        ytdlp = module_cmd("yt_dlp") + [
            "-f", f"bv*[height<={args.max_height}]+ba/b[height<={args.max_height}]/b",
            "--merge-output-format", "mp4", "-o", str(d / "video.%(ext)s"),
            "--write-info-json", "--write-subs", "--write-auto-subs",
            "--sub-langs", "en.*,en", "--sub-format", "vtt", "--no-playlist",
            "--retries", "3", "--no-warnings",
        ] + js_runtime_args() + cookie_args(args, "yt-dlp") + [v["url"]]
        attempts = [ytdlp]
        if platform in ("instagram", "x"):
            # yt-dlp often gets a single public reel or post without a login;
            # gallery-dl is the fallback (it usually needs cookies).
            attempts.append(module_cmd("gallery_dl") + [
                "-D", str(d), "-f", "video.{extension}", "--filter", "extension in ('mp4','mov','webm')",
                "--write-metadata"] + cookie_args(args, "gallery-dl") + [v["url"]])
        errors = []
        for cmd in attempts:
            proc = run(cmd, check=False)
            if find_video(d):
                break
            errors.append(proc.stderr[-1500:])
        if not find_video(d):
            last = (errors[-1].strip().splitlines() or ["no message"])[-1] if errors else "no message"
            log(f"  could not download #{v['rank']}: {last}")
            (d / "FAILED.txt").write_text("\n---\n".join(errors), encoding="utf-8")
        if i < len(ranked["videos"]) - 1:
            time.sleep(args.sleep)  # be gentle: platforms rate-limit and block bursts


# ----------------------------------------------------------------------- analyse

def probe(path: Path) -> dict:
    data = json.loads(run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]).stdout)
    v = next((s for s in data["streams"] if s.get("codec_type") == "video"), {})
    a = next((s for s in data["streams"] if s.get("codec_type") == "audio"), None)
    num, _, den = (v.get("avg_frame_rate") or "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else None
    return {"duration": round(float(data["format"].get("duration", 0)), 3), "width": v.get("width"),
            "height": v.get("height"), "fps": round(fps, 2) if fps else None, "has_audio": a is not None}


def detect_cuts(path: Path, threshold: float) -> list[float]:
    proc = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf",
                f"scale=160:-2,select='gt(scene,{threshold})',showinfo", "-f", "null", "-"], check=False)
    cuts = [float(t) for t in re.findall(r"pts_time:([0-9.]+)", proc.stderr)]
    out = []
    for t in cuts:  # merge flashes / transitions that fire on consecutive frames
        if not out or t - out[-1] > 0.25:
            out.append(round(t, 3))
    return out


def shots_from_cuts(cuts: list[float], duration: float) -> list[dict]:
    bounds = [0.0] + [c for c in cuts if 0 < c < duration] + [duration]
    return [{"start": round(a, 3), "end": round(b, 3), "length": round(b - a, 3)}
            for a, b in zip(bounds, bounds[1:]) if b - a > 0.04]


def grab_frame(path: Path, t: float, out: Path) -> bool:
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
         "-vf", f"scale={FRAME_WIDTH}:-2", "-q:v", "4", str(out)], check=False)
    return out.exists()


def contact_sheet(frames_dir: Path, pattern: str, count: int, out: Path, cols: int = 6) -> None:
    if count == 0:
        return
    cols = min(cols, count)
    rows = math.ceil(count / cols)
    run(["ffmpeg", "-v", "error", "-y", "-framerate", "1", "-start_number", "1", "-i", str(frames_dir / pattern),
         "-vf", f"tile={cols}x{rows}:padding=6:color=white", "-frames:v", "1", "-q:v", "4", str(out)], check=False)


def picture_stats(path: Path) -> dict:
    proc = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf",
                "fps=2,scale=160:-2,signalstats,metadata=print:file=-", "-f", "null", "-"], check=False)
    y = [float(x) for x in re.findall(r"lavfi\.signalstats\.YAVG=([0-9.]+)", proc.stdout)]
    s = [float(x) for x in re.findall(r"lavfi\.signalstats\.SATAVG=([0-9.]+)", proc.stdout)]
    if not y:
        return {}
    bright = statistics.mean(y)
    return {"brightness_avg": round(bright, 1), "saturation_avg": round(statistics.mean(s), 1) if s else None,
            "ground": "dark" if bright < 85 else "light" if bright > 150 else "mid"}


def audio_stats(path: Path) -> dict:
    proc = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                "ebur128=metadata=1,ametadata=print:key=lavfi.r128.M:file=-", "-f", "null", "-"], check=False)
    times = [float(t) for t in re.findall(r"pts_time:([0-9.]+)", proc.stdout)]
    loud = [float(x) for x in re.findall(r"lavfi\.r128\.M=(-?[0-9.]+|-inf)", proc.stdout.replace("-inf", "-120"))]
    integrated = re.findall(r"I:\s+(-?[0-9.]+) LUFS", proc.stderr)
    timeline = list(zip(times, loud))
    hits = []  # sudden jumps in momentary loudness: likely SFX hits, whooshes, beat drops
    for i in range(5, len(timeline)):
        t, m = timeline[i]
        before = max(x for _, x in timeline[i - 5:i])
        if m > -50 and m - before >= 6 and (not hits or t - hits[-1] > 0.4):
            hits.append(round(t, 2))
    return {"integrated_lufs": float(integrated[-1]) if integrated else None, "audio_hits": hits,
            "loudness_timeline": [(round(t, 1), round(m, 1)) for t, m in timeline[::5]]}


# --- transcripts

TS = r"(\d+):(\d\d):(\d\d)[.,](\d{3})"


def ts_to_s(h, m, s, ms) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def parse_vtt(text: str) -> list[dict]:
    """Return word dicts {w, start, end}. Uses YouTube's inline word timings when present,
    otherwise spreads each cue's words evenly over the cue. Rolling duplicate lines are dropped."""
    text = text.replace("\r", "")
    inline = re.search(r"<\d\d:\d\d:\d\d\.\d{3}>", text) is not None
    words: list[dict] = []
    last_line = ""
    # Split into cues on timing lines, not on blank lines: YouTube puts a blank
    # (or single-space) line inside a cue, before its text.
    cues: list[tuple[float, float, list[str]]] = []
    for ln in text.split("\n"):
        m = re.search(TS + r"\s+-->\s+" + TS, ln)
        if m:
            cues.append((ts_to_s(*m.groups()[:4]), ts_to_s(*m.groups()[4:]), []))
        elif cues and ln.strip() and not ln.strip().isdigit():
            cues[-1][2].append(ln)
    for start, end, lines in cues:
        if inline:
            # YouTube auto-subs: only lines carrying <hh:mm:ss.mmm> tags hold new words;
            # every other cue repeats text already seen.
            for ln in lines:
                if not re.search(r"<\d\d:\d\d:\d\d\.\d{3}>", ln):
                    continue
                cur = start
                for j, piece in enumerate(re.split(r"<(\d\d:\d\d:\d\d\.\d{3})>", ln)):
                    if j % 2 == 1:
                        cur = ts_to_s(*re.match(TS, piece).groups())
                        continue
                    for w in re.sub(r"<[^>]+>", "", piece).split():
                        words.append({"w": w, "start": round(cur, 3), "end": None})
            continue
        full = " ".join(re.sub(r"<[^>]+>", "", ln).strip() for ln in lines).strip()
        if not full or full == last_line:
            continue
        new = full[len(last_line):].strip() if last_line and full.startswith(last_line) else full
        last_line = full
        toks = new.split()
        step = (end - start) / max(len(toks), 1)
        for k, w in enumerate(toks):
            words.append({"w": w, "start": round(start + k * step, 3), "end": round(start + (k + 1) * step, 3)})
    for a, b in zip(words, words[1:]):
        if a["end"] is None:
            a["end"] = b["start"]
    if words and words[-1]["end"] is None:
        words[-1]["end"] = round(words[-1]["start"] + 0.3, 3)
    return words


def transcribe_whisper(video: Path, d: Path, model_name: str) -> list[dict] | None:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError:
        return None
    wav = d / "audio-16k.wav"
    run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
    log(f"  transcribing with faster-whisper ({model_name}); this takes a while on a laptop CPU")
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(wav), word_timestamps=True, vad_filter=True)
    words = [{"w": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)}
             for seg in segments for w in (seg.words or []) if w.word.strip()]
    wav.unlink(missing_ok=True)
    return words


def get_transcript(video: Path, d: Path, mode: str, model_name: str) -> dict:
    if mode in ("auto", "subs"):
        subs = sorted(d.glob("*.vtt"), key=lambda p: (".orig" in p.name, "-" in p.stem.split(".")[-1], p.name))
        for sub in subs:
            words = parse_vtt(sub.read_text(encoding="utf-8", errors="replace"))
            if words:
                return {"source": f"subtitles ({sub.name})", "words": words}
    if mode in ("auto", "whisper"):
        words = transcribe_whisper(video, d, model_name)
        if words is not None:
            return {"source": f"faster-whisper {model_name}", "words": words}
    return {"source": "none (no subtitles; install faster-whisper to transcribe)", "words": []}


def speech_stats(words: list[dict], duration: float, timeline) -> dict:
    if not words:
        return {}
    text = " ".join(w["w"] for w in words)
    hook = [w["w"] for w in words if w["start"] < HOOK_SECONDS]
    first_word = words[0]["start"]
    span = max(words[-1]["end"] - first_word, 0.1)
    gaps = [(a["end"], b["start"]) for a, b in zip(words, words[1:]) if b["start"] - a["end"] >= 0.35]
    first_sentence = re.split(r"(?<=[.?!])\s", text, maxsplit=1)[0]
    # is something (music bed) still playing while nobody speaks?
    bed = None
    if gaps and timeline:
        in_gap = [m for t, m in timeline if any(a <= t <= b for a, b in gaps)]
        bed = round(sum(1 for m in in_gap if m > -40) / len(in_gap), 2) if in_gap else None
    return {
        "word_count": len(words),
        "wpm": round(len(words) / span * 60, 1),
        "first_word_at": round(first_word, 2),
        "hook_words_first_3s": len(hook),
        "hook_text_first_3s": " ".join(hook),
        "first_sentence": first_sentence[:300],
        "pauses_over_350ms": len(gaps),
        "sound_during_pauses_ratio": bed,
        "full_text": text,
    }


def analyse_one(d: Path, args) -> dict | None:
    video = find_video(d)
    if not video:
        return None
    frames = d / "frames"
    if frames.exists():
        shutil.rmtree(frames)
    frames.mkdir()
    info = probe(video)
    dur = info["duration"]
    cuts = detect_cuts(video, args.scene_threshold)
    shots = shots_from_cuts(cuts, dur)
    lengths = [s["length"] for s in shots]

    hook_frames = []
    for i, t in enumerate(t for t in HOOK_FRAME_TIMES if t < dur):
        if grab_frame(video, min(t, max(dur - 0.05, 0)), frames / f"hook-{i + 1:03d}.jpg"):
            hook_frames.append({"file": f"frames/hook-{i + 1:03d}.jpg", "t": t})
    pick = shots if len(shots) <= MAX_SHOT_FRAMES else [shots[round(i * (len(shots) - 1) / (MAX_SHOT_FRAMES - 1))] for i in range(MAX_SHOT_FRAMES)]
    shot_frames = []
    for i, s in enumerate(pick):
        t = s["start"] + s["length"] / 2
        if grab_frame(video, t, frames / f"shot-{i + 1:03d}.jpg"):
            shot_frames.append({"file": f"frames/shot-{i + 1:03d}.jpg", "t": round(t, 2), "shot_length": s["length"]})
    contact_sheet(frames, "hook-%03d.jpg", len(hook_frames), d / "hook-sheet.jpg", cols=len(hook_frames) or 1)
    contact_sheet(frames, "shot-%03d.jpg", len(shot_frames), d / "shots-sheet.jpg")

    audio = audio_stats(video) if info["has_audio"] else {}
    transcript = get_transcript(video, d, args.transcriber, args.whisper_model)
    write_json(d / "transcript.json", transcript)
    speech = speech_stats(transcript["words"], dur, audio.get("loudness_timeline"))
    hits = audio.get("audio_hits", [])
    cuts_with_hit = sum(1 for c in cuts if any(abs(c - h) <= 0.2 for h in hits))

    meta = {}
    ours = {"metrics.json", "transcript.json"}
    info_json = next(iter(d.glob("*.info.json")), None) or next((p for p in d.glob("*.json") if p.name not in ours), None)
    if info_json:
        try:
            raw = read_json(info_json)
            meta = {k: raw.get(k) for k in ("title", "description", "view_count", "like_count", "comment_count",
                                             "upload_date", "track", "artist") if raw.get(k) is not None}
            music = raw.get("music") if isinstance(raw.get("music"), dict) else {}
            meta["music"] = raw.get("track") or music.get("title")
        except Exception:
            pass

    metrics = {
        **info,
        "source_meta": meta,
        "shots": len(shots),
        "cuts": cuts,
        "shot_lengths": lengths,
        "median_shot": median(lengths),
        "mean_shot": round(statistics.mean(lengths), 3) if lengths else None,
        "longest_shot": max(lengths) if lengths else None,
        "cuts_per_10s": round(len(cuts) / dur * 10, 2) if dur else None,
        "cuts_in_first_3s": sum(1 for c in cuts if c < HOOK_SECONDS),
        "picture": picture_stats(video),
        "audio": {k: v for k, v in audio.items() if k != "loudness_timeline"},
        "cuts_with_audio_hit": cuts_with_hit,
        "speech": {k: v for k, v in speech.items() if k != "full_text"},
        "transcript_source": transcript["source"],
        "hook_frames": hook_frames,
        "shot_frames": shot_frames,
        "sheets": {"hook": "hook-sheet.jpg", "shots": "shots-sheet.jpg"},
    }
    write_json(d / "metrics.json", metrics)
    (d / "transcript.txt").write_text(speech.get("full_text", ""), encoding="utf-8")
    if args.delete_video:
        video.unlink(missing_ok=True)
    return metrics


def cmd_analyse(args) -> None:
    need_ffmpeg()
    study = Path(args.study)
    ranked = read_json(study / "ranked.json")
    for v in ranked["videos"]:
        d = video_dir(study, v)
        if (d / "metrics.json").exists() and not args.force:
            continue
        log(f"analysing #{v['rank']}")
        try:
            if analyse_one(d, args) is None:
                log(f"  no video file for #{v['rank']}, skipped")
        except Exception as exc:  # one bad file should not stop the study
            log(f"  analysis failed for #{v['rank']}: {exc}")


# --------------------------------------------------------------------- summarise

def spread(values):
    values = [v for v in values if v is not None]
    if not values:
        return None
    return {"median": round(statistics.median(values), 2), "min": round(min(values), 2), "max": round(max(values), 2), "n": len(values)}


def cmd_summarise(args) -> Path:
    study = Path(args.study)
    ranked = read_json(study / "ranked.json")
    rows = []
    for v in ranked["videos"]:
        d = video_dir(study, v)
        if (d / "metrics.json").exists():
            rows.append((v, read_json(d / "metrics.json"), d))
    if not rows:
        sys.exit("No analysed videos yet. Run fetch and analyse first.")

    def col(fn):
        out = []
        for _, m, _ in rows:
            try:
                out.append(fn(m))
            except (KeyError, TypeError):
                out.append(None)
        return out

    def hit_rate(m):
        return round(m["cuts_with_audio_hit"] / len(m["cuts"]), 2) if m["cuts"] else None

    summary = {
        "account": ranked["account"], "platform": ranked["platform"], "rank_metric": ranked["rank_metric"],
        "videos_analysed": len(rows), "videos_ranked": len(ranked["videos"]), "scanned": ranked["scanned"],
        "duration_s": spread(col(lambda m: m["duration"])),
        "median_shot_s": spread(col(lambda m: m["median_shot"])),
        "cuts_per_10s": spread(col(lambda m: m["cuts_per_10s"])),
        "cuts_in_first_3s": spread(col(lambda m: m["cuts_in_first_3s"])),
        "wpm": spread(col(lambda m: m["speech"]["wpm"])),
        "first_word_at_s": spread(col(lambda m: m["speech"]["first_word_at"])),
        "hook_words_first_3s": spread(col(lambda m: m["speech"]["hook_words_first_3s"])),
        "loudness_lufs": spread(col(lambda m: m["audio"]["integrated_lufs"])),
        "cuts_landing_on_audio_hit": spread(col(hit_rate)),
        "sound_during_pauses": spread(col(lambda m: m["speech"]["sound_during_pauses_ratio"])),
        "brightness": spread(col(lambda m: m["picture"]["brightness_avg"])),
        "ground": {g: sum(1 for x in col(lambda m: m["picture"]["ground"]) if x == g) for g in ("dark", "mid", "light")},
        "aspect": {a: sum(1 for x in col(lambda m: "vertical" if m["height"] > m["width"] else "horizontal") if x == a) for a in ("vertical", "horizontal")},
    }
    # top quarter vs the rest: what do the biggest hits do differently?
    q = max(1, len(rows) // 4)
    top, rest = rows[:q], rows[q:]
    if rest:
        def cmp(fn):
            a = median([fn(m) for _, m, _ in top]); b = median([fn(m) for _, m, _ in rest])
            return {"top": a, "rest": b}
        summary["top_quarter_vs_rest"] = {
            "median_shot_s": cmp(lambda m: m["median_shot"]),
            "duration_s": cmp(lambda m: m["duration"]),
            "wpm": cmp(lambda m: m["speech"].get("wpm")),
            "first_word_at_s": cmp(lambda m: m["speech"].get("first_word_at")),
            "hook_words_first_3s": cmp(lambda m: m["speech"].get("hook_words_first_3s")),
            "cuts_in_first_3s": cmp(lambda m: m["cuts_in_first_3s"]),
        }
    write_json(study / "summary.json", summary)

    lines = [f"# {ranked['account']} on {ranked['platform']}: measured summary", "",
             f"{len(rows)} of the top {len(ranked['videos'])} videos analysed (ranked by {ranked['rank_metric']}, "
             f"{ranked['scanned']} scanned). Numbers are measured by ffmpeg; the creative read belongs in study.md.", "",
             "| Measure | Median | Range |", "|---|---|---|"]
    labels = [("duration_s", "Length (s)"), ("median_shot_s", "Median shot (s)"), ("cuts_per_10s", "Cuts per 10 s"),
              ("cuts_in_first_3s", "Cuts in first 3 s"), ("wpm", "Speech pace (words/min)"),
              ("first_word_at_s", "First word at (s)"), ("hook_words_first_3s", "Words in first 3 s"),
              ("loudness_lufs", "Loudness (LUFS)"), ("cuts_landing_on_audio_hit", "Share of cuts on an audio hit"),
              ("sound_during_pauses", "Sound under speech pauses"), ("brightness", "Brightness (0-255)")]
    for key, label in labels:
        s = summary.get(key)
        if s:
            lines.append(f"| {label} | {s['median']} | {s['min']} to {s['max']} |")
    ground = ", ".join(f"{n} {g}" for g, n in summary["ground"].items() if n)
    aspect = ", ".join(f"{n} {a}" for a, n in summary["aspect"].items() if n)
    lines += ["", f"Ground: {ground or 'not measured'}. Aspect: {aspect}.", ""]
    if "top_quarter_vs_rest" in summary:
        lines += ["## Top quarter vs the rest", "", "| Measure | Top quarter | Rest |", "|---|---|---|"]
        names = dict(labels)
        for k, v in summary["top_quarter_vs_rest"].items():
            lines.append(f"| {names.get(k, k)} | {v['top']} | {v['rest']} |")
        lines.append("")
    lines += ["## Videos", "", f"| # | {ranked['rank_metric'].title()} | Length | Shots | Median shot | WPM | Hook (first 3 s) | Folder |",
              "|---|---|---|---|---|---|---|---|"]
    for v, m, d in rows:
        hook = (m["speech"].get("hook_text_first_3s") or "").replace("|", "/")[:80]
        lines.append(f"| {v['rank']} | {fmt_count(v.get(ranked['rank_metric']))} | {m['duration']:.1f}s | {m['shots']} | "
                     f"{m['median_shot']} | {m['speech'].get('wpm', '?')} | {hook} | {d.relative_to(study).as_posix()} |")
    (study / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"wrote {study / 'summary.md'}")
    return study


# --------------------------------------------------------------------------- cli

def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common_net(sp):
        sp.add_argument("--cookies-from-browser", metavar="BROWSER",
                        help="firefox, chrome, edge... (Instagram and X need a logged-in browser; Chrome on Windows does not work (app-bound encryption): use firefox or --cookies)")
        sp.add_argument("--cookies", metavar="FILE", help="Netscape cookies.txt instead of a browser")
        sp.add_argument("--sleep", type=float, default=4.0, help="seconds between requests (default 4)")

    def common_analyse(sp):
        sp.add_argument("--transcriber", choices=["auto", "subs", "whisper", "none"], default="auto")
        sp.add_argument("--whisper-model", default="base", help="faster-whisper model (base suits an i3 laptop; small is better and slower)")
        sp.add_argument("--scene-threshold", type=float, default=SCENE_THRESHOLD)
        sp.add_argument("--delete-video", action="store_true", help="delete each MP4 once its frames and metrics are saved")
        sp.add_argument("--force", action="store_true", help="re-analyse videos that already have metrics.json")

    def rank_args(sp):
        sp.add_argument("account", nargs="?", help="profile/channel link")
        sp.add_argument("--urls", help="text file of video links to study instead of an account")
        sp.add_argument("--name", help="name for the study folder")
        sp.add_argument("--out", help="study folder (default studies/<platform>-<handle>)")
        sp.add_argument("--top", type=int, default=20)
        sp.add_argument("--scan", type=int, default=150, help="how many recent videos to look through (default 150)")
        sp.add_argument("--tab", default="shorts", help="YouTube tab when the link has none: shorts or videos")

    sp = sub.add_parser("rank"); rank_args(sp); common_net(sp)
    sp = sub.add_parser("fetch"); sp.add_argument("study"); common_net(sp)
    sp.add_argument("--max-height", type=int, default=720)
    sp = sub.add_parser("analyse"); sp.add_argument("study"); common_analyse(sp)
    sp = sub.add_parser("summarise"); sp.add_argument("study")
    sp = sub.add_parser("run"); rank_args(sp); common_net(sp); common_analyse(sp)
    sp.add_argument("--max-height", type=int, default=720)

    args = p.parse_args(argv)
    if args.cmd in ("rank", "run") and not (args.account or args.urls):
        p.error("give an account link or --urls FILE")
    if args.cmd == "rank":
        cmd_rank(args)
    elif args.cmd == "fetch":
        cmd_fetch(args)
    elif args.cmd == "analyse":
        cmd_analyse(args)
    elif args.cmd == "summarise":
        cmd_summarise(args)
    else:
        need_ffmpeg()
        args.study = str(cmd_rank(args))
        cmd_fetch(args)
        cmd_analyse(args)
        cmd_summarise(args)
        print(Path(args.study).resolve())


if __name__ == "__main__":
    main()
