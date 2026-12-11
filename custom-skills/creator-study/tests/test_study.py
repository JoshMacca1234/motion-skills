"""Offline tests: no network. Run with `python -m pytest custom-skills/creator-study/tests`."""
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import study  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


def test_detect_platform_and_listing_url():
    assert study.detect_platform("https://www.tiktok.com/@a.b") == "tiktok"
    assert study.detect_platform("https://youtube.com/@x") == "youtube"
    assert study.detect_platform("https://www.instagram.com/x/") == "instagram"
    assert study.detect_platform("https://x.com/x") == "x"
    assert study.listing_url("https://www.youtube.com/@x", "youtube", "shorts") == "https://www.youtube.com/@x/shorts"
    assert study.listing_url("https://www.youtube.com/@x/videos", "youtube", "shorts").endswith("/videos")
    assert study.listing_url("https://www.instagram.com/x/", "instagram", "shorts") == "https://www.instagram.com/x/reels/"
    assert study.account_handle("https://www.tiktok.com/@speedy.devv?lang=en") == "speedy.devv"


def test_rank_by_views_and_fallback_to_likes():
    entries = [{"id": str(i), "views": v, "likes": 10 - i} for i, v in enumerate([5, 50, None, 20, 1])]
    ranked, metric = study.rank_entries([dict(e) for e in entries], 3)
    assert metric == "views"
    assert [e["id"] for e in ranked] == ["1", "3", "0"]
    assert [e["rank"] for e in ranked] == [1, 2, 3]
    no_views = [{"id": str(i), "views": None, "likes": l} for i, l in enumerate([3, 9, 1, 7])]
    ranked, metric = study.rank_entries(no_views, 2)
    assert metric == "likes" and [e["id"] for e in ranked] == ["1", "3"]


YT_AUTO_VTT = """WEBVTT
Kind: captions
Language: en

00:00:00.160 --> 00:00:02.270 align:start position:0%

this<00:00:00.480><c> is</c><00:00:00.640><c> how</c><00:00:00.960><c> your</c>

00:00:02.270 --> 00:00:02.280 align:start position:0%
this is how your


00:00:02.280 --> 00:00:04.000 align:start position:0%
this is how your
phone<00:00:02.600><c> charges</c>
"""

PLAIN_VTT = """WEBVTT

00:00:00.000 --> 00:00:01.000
Your phone lies

00:00:01.000 --> 00:00:02.000
Your phone lies
about its battery.
"""


def test_parse_youtube_auto_vtt_uses_inline_times_and_drops_repeats():
    words = study.parse_vtt(YT_AUTO_VTT)
    assert [w["w"] for w in words] == ["this", "is", "how", "your", "phone", "charges"]
    assert words[1]["start"] == 0.48 and words[4]["start"] == 2.28 and words[5]["start"] == 2.6
    assert all(w["end"] is not None for w in words)


def test_parse_plain_vtt_rolling_lines():
    words = study.parse_vtt(PLAIN_VTT)
    assert " ".join(w["w"] for w in words) == "Your phone lies about its battery."


def test_speech_stats_hook():
    words = [{"w": w, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, w in enumerate("Your phone is lying to you right now. Here is why.".split())]
    s = study.speech_stats(words, 10, [])
    assert s["hook_words_first_3s"] == 8
    assert s["first_sentence"] == "Your phone is lying to you right now."
    assert 140 < s["wpm"] < 160


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")
def test_analyse_and_summarise_on_synthetic_videos(tmp_path):
    study_dir = tmp_path / "studies" / "tiktok-demo"
    videos = []
    for rank in (1, 2):
        v = {"id": f"v{rank}", "url": f"https://www.tiktok.com/@demo/video/{rank}", "views": 1000 // rank, "rank": rank}
        videos.append(v)
        d = study.video_dir(study_dir, v)
        d.mkdir(parents=True)
        # three shots (cuts at 1.5 s and 3.0 s), a tone, and a 6 dB click at 3.0 s
        subprocess.run([
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=red:s=180x320:d=1.5:r=30",
            "-f", "lavfi", "-i", "color=blue:s=180x320:d=1.5:r=30",
            "-f", "lavfi", "-i", "testsrc2=s=180x320:d=2:r=30",
            "-f", "lavfi", "-i", "sine=f=300:d=5",
            "-filter_complex",
            "[0][1][2]concat=n=3:v=1:a=0,format=yuv420p[v];"
            "[3]volume='if(between(t,3,3.4),1.0,0.15)':eval=frame[a]",
            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(d / "video.mp4"),
        ], check=True)
        (d / "video.en.vtt").write_text(PLAIN_VTT, encoding="utf-8")
    (study_dir / "ranked.json").write_text(json.dumps({
        "source": "test", "platform": "tiktok", "account": "demo", "rank_metric": "views", "scanned": 2, "videos": videos}))

    args = SimpleNamespace(study=str(study_dir), transcriber="subs", whisper_model="base",
                           scene_threshold=0.3, delete_video=False, force=False)
    study.cmd_analyse(args)
    m = json.loads((study.video_dir(study_dir, videos[0]) / "metrics.json").read_text())
    assert m["shots"] == 3
    assert [round(c, 1) for c in m["cuts"]] == [1.5, 3.0]
    assert m["cuts_in_first_3s"] == 1
    assert m["height"] == 320 and m["duration"] == pytest.approx(5.0, abs=0.1)
    assert len(m["hook_frames"]) == 7 and len(m["shot_frames"]) == 3
    assert m["cuts_with_audio_hit"] >= 1
    assert m["speech"]["word_count"] == 6
    d = study.video_dir(study_dir, videos[0])
    assert (d / "hook-sheet.jpg").exists() and (d / "shots-sheet.jpg").exists()

    study.cmd_summarise(SimpleNamespace(study=str(study_dir)))
    summary = json.loads((study_dir / "summary.json").read_text())
    assert summary["videos_analysed"] == 2
    assert summary["median_shot_s"]["median"] == pytest.approx(1.5, abs=0.1)
    md = (study_dir / "summary.md").read_text()
    assert "Median shot" in md and "| 1 | 1.0K |" in md
