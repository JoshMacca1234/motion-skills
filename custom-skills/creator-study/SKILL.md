---
name: creator-study
description: Use when the user sends a TikTok, YouTube, Instagram or X account link (or a list of video links) and wants to study it, e.g. "study this creator", "analyse @someone's top videos", "what makes their shorts work", "use their top 20 as reference for our video skill". Ranks the account's most-viewed videos, downloads them for private analysis, measures pacing, cuts, speech, loudness and audio hits, reviews hook and shot frames, and turns the findings into concrete, evidence-backed changes for the user's video-making skill.
version: 0.1.0
---

# Creator study

Turn "here's an account" into a reference study: what the account's biggest videos do, measured, and what our own video pipeline should change because of it. The study is style reference for our own original videos. It is not a copy plan and nothing downloaded is ever re-posted.

## When to use

- The user pastes an account or channel link and asks to study, analyse, learn from or benchmark it.
- The user pastes a list of video links and asks what they have in common.
- The user asks to compare several creators, or to compare our videos against one.

## Ground rules

- **Analysis only.** Downloads stay on this machine in `studies/`. Never upload, re-post, re-cut, or put the creator's footage, frames or audio into our videos. Quoting a short hook line as an example inside a private study note is fine; lifting scripts is not.
- **Be gentle with the platforms.** One account at a time, the default 4 s pause between requests, 720p max. If a platform starts refusing (HTTP 403/429, "login required"), stop and tell the user rather than retrying in a loop. See `references/platforms.md` for terms of service and what each platform needs.
- **Public accounts only.** Do not use the user's login to reach private or follower-only content.
- **Numbers before opinions.** Every claim in the study cites a measured number from `summary.json`/`metrics.json` or a frame you looked at (by file name).

## Setup (once per machine)

```bash
python -m pip install -U "yt-dlp[default]" gallery-dl
python -m pip install -U faster-whisper     # optional: transcripts for videos with no subtitles
ffmpeg -version                             # Windows: winget install Gyan.FFmpeg, then a new terminal
```

YouTube needs a JavaScript runtime for yt-dlp: the script uses Node automatically when Deno is absent. Keep yt-dlp and gallery-dl updated (`pip install -U ...`): platforms change their pages often and an old version is the most common cause of "no videos found".

## Workflow

### 1. Run the measured pass

```bash
python <skill-dir>/scripts/study.py run <account-link> --top 20
```

- TikTok and YouTube usually work without logging in. Instagram and X need cookies from a browser where the user is logged in: add `--cookies-from-browser firefox` (Chrome on Windows does not work: its cookies are locked to Chrome by app-bound encryption. Use Firefox, a `cookies.txt` export with `--cookies`, or pasted links). Without a login, `--urls` still works for Instagram: yt-dlp usually downloads single public reels.
- If ranking fails, ask the user for the links (or copy them from the profile page in the browser), put one per line in `links.txt`, and run `study.py run --urls links.txt --name <handle>`.
- For long-form YouTube instead of Shorts add `--tab videos`.
- The run resumes: rerun the same command after a failure and finished videos are skipped. Stages can also run alone: `rank`, `fetch <study-dir>`, `analyse <study-dir>`, `summarise <study-dir>`.
- On an i3 laptop, whisper transcription is the slow step (about real time with `base`). Subtitles are used first when the platform has them.

Output, per study (`studies/<platform>-<handle>/`):

| File | What it holds |
|---|---|
| `ranked.json` | The top N, their view/like counts and which metric ranked them |
| `summary.md`, `summary.json` | Medians and ranges across the videos, and top quarter vs the rest |
| `videos/NN-id/metrics.json` | Duration, shots and cut times, shot lengths, cuts in first 3 s, speech pace, first word time, hook words, loudness, audio hits and how many cuts land on one, brightness |
| `videos/NN-id/hook-sheet.jpg` | 7 frames from 0 to 3 s, in one strip |
| `videos/NN-id/shots-sheet.jpg` | One frame from the middle of each shot (up to 24) |
| `videos/NN-id/frames/` | The single frames, for a closer look |
| `videos/NN-id/transcript.txt`, `transcript.json` | Words with times |

### 2. Look at the frames

The numbers say how fast; only the frames say what. Read `summary.md`, then for each video open `hook-sheet.jpg` and `shots-sheet.jpg` (open single frames from `frames/` when a detail is too small). Do at least the top 10; all 20 when time allows. Fill the rubric in `references/rubric.md` per video as short notes: hook device, on-screen text and caption style, visual technique per shot, avatar/face use, colour and type, transitions, ending. Measured audio (hits on cuts, sound under pauses, loudness) stands in for listening, so say "measured" rather than describing music you cannot hear.

### 3. Write the study

Write `studies/<platform>-<handle>/study.md` with the template in `references/rubric.md`: the account in one line, the patterns that hold across most of the top videos (with counts like "14 of 20"), what the top quarter does that the rest does not, the measured house numbers, and 3 to 5 hooks rewritten as patterns (not copied lines).

### 4. Turn it into changes for our video skill

Find the user's video-making skill (look in `.claude/skills/`, `~/.claude/skills/`, and the project for the script/voice/animation/captions/check pipeline). Write `studies/<platform>-<handle>/skill-changes.md`: each proposed change names the pipeline stage, the current rule (quoted from the skill, or "none"), the new rule as a concrete number or instruction, and the evidence. Examples of the right grain:

- Script: "First spoken word by 0.3 s; the hook is 7 to 10 words and states the payoff (measured: first word median 0.2 s, hook words median 9)."
- Animation: "Cut or change the visual every 1.2 to 1.8 s; never hold one composition past 3 s (median shot 1.4 s, longest 2.9 s)."
- Sound: "Put a hit on at least 60% of cuts (measured 0.68 of cuts land on an audio hit)."
- Check: add each new number as a test in the check stage, so drafts are measured against it.

Then append the house numbers to `studies/style-library.md` (one row per creator), so studies add up across accounts. Show the user the change list and ask before editing the skill itself.

### 5. Clean up

Offer to delete the MP4s (`analyse --delete-video`, or delete `videos/*/video.*`) once the study is written; frames, transcripts and metrics are enough to revisit it.

## Gotchas

- View counts in listings are rounded ("1.2M"); ties near the cut-off are fine to break either way.
- Instagram listings often hide play counts; the script then ranks by likes and says so in `ranked.json` (`rank_metric`). Say so in the study too.
- The cut detector (ffmpeg scene score 0.3) misses soft dissolves and fires on flashes or fast zooms. Spot-check a couple of videos against their shot sheets; rerun `analyse --force --scene-threshold 0.2` (more cuts) or `0.4` (fewer) if it is clearly off, and say which threshold the numbers use.
- "Audio hits" are sudden loudness jumps of 6 LU or more. Speech onsets can count; treat it as a ratio to compare creators, not an SFX count.
- A video that fails to download leaves `FAILED.txt` with the reason; the summary uses the rest and says how many it analysed.
