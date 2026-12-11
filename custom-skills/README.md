# custom-skills

Skills made for this fork. They live here, not in `skills/`, because `tools/sync-skills.mjs` deletes and re-copies `skills/` from the upstream pack repos.

| Skill | What it does |
|---|---|
| [`creator-study`](creator-study/SKILL.md) | Send an account link; it ranks the top 20 videos by views, downloads them for private analysis, measures pacing, cuts, speech, loudness and audio hits, reviews hook and shot frames, and writes concrete changes for our video skill. |

## Install (Windows, PowerShell)

```powershell
# from a clone of this repo
Copy-Item -Recurse custom-skills\creator-study $HOME\.claude\skills\creator-study
python -m pip install -U "yt-dlp[default]" gallery-dl faster-whisper
winget install Gyan.FFmpeg   # skip if `ffmpeg -version` already works
```

Then in Claude Code: "Study https://www.tiktok.com/@someone and tell me what our video skill should change."

## Test

```bash
python -m pytest custom-skills/creator-study/tests
```

The tests are offline: they build synthetic videos with ffmpeg and never touch a platform.
