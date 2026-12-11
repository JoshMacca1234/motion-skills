# Platforms: what works, what it needs, what the terms say

Checked December 2026 against yt-dlp 2026.12.06 and gallery-dl 1.32.22. Platforms change often; update both tools before blaming the script.

| Platform | Listing (ranking) | Download | Login needed? | View counts |
|---|---|---|---|---|
| TikTok | yt-dlp `tiktok:user` | yt-dlp | Usually no; sometimes blocked without cookies | Yes, in the listing |
| YouTube Shorts | yt-dlp channel `/shorts` tab | yt-dlp (needs Deno or Node) | No | Yes, rounded ("1.2M") |
| YouTube long-form | `--tab videos` | yt-dlp | No | Yes |
| Instagram Reels | gallery-dl `/<user>/reels/` (yt-dlp's Instagram profile extractor is marked broken) | yt-dlp first (single public reels often work without login), then gallery-dl | Yes: `--cookies-from-browser` | Often hidden; ranks by likes then |
| X | gallery-dl `/<user>/media` | gallery-dl | Yes: `--cookies-from-browser` | Yes when X returns them |

If an account can't be listed, the fallback always works: collect the video links by hand (from the profile, sorted by Popular where the platform offers it) into `links.txt` and run `--urls links.txt`.

## Terms of service, in short

None of these platforms allow downloading through tools other than their own buttons, and all forbid automated scraping, so this sits in a grey zone even for private study. Keep it defensible:

- Personal, private analysis only. No re-uploading, re-editing, or putting any of the footage, frames or audio into our videos. Copying another creator's exact script or visual identity is also a copyright and reputation risk, so studies record patterns, not lines.
- Small and slow: one account, top 20 from about 150 listed, a pause of several seconds between requests. No parallel downloads, no scheduled scraping of many accounts.
- Using cookies from the user's own browser acts as the user's account. A platform can rate-limit or flag an account that scrapes; Instagram and X are the strictest. Prefer a public-content-only approach, and stop at the first 429 or challenge page.
- Delete the MP4s once the study is written; keep frames, numbers and notes.

## Rate-limit signs and what to do

- HTTP 429, "Too Many Requests", or a captcha page: stop. Wait several hours, then retry with `--sleep 10`.
- TikTok "Unable to extract": update yt-dlp; if it persists, use `--cookies-from-browser`.
- YouTube "Sign in to confirm you're not a bot": wait, or pass cookies; do not loop retries.
- Chrome cookies on Windows fail with "Could not copy Chrome cookie database": close Chrome, or use Firefox/Edge.

## Chrome cookies on Windows

Since Chrome 127, Chrome on Windows protects its cookies with app-bound encryption, so `--cookies-from-browser chrome` fails in yt-dlp and gallery-dl. Do not try to get around it. Use one of these instead: log in to the platform in Firefox (`--cookies-from-browser firefox`); export a `cookies.txt` for that one site with a browser extension and pass `--cookies cookies.txt` (keep the file private, it is a login); or skip the login and study pasted links with `--urls`.
