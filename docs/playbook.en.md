# Daily AI Morning Brief

Every day at 08:00, fetch AI news and produce a five-minute English whiteboard briefing. The opening lists the day's stories, captions are burned in, and every story keeps its real source link.

## Pipeline

1. **Fetch**: only arXiv `cs.AI` / `cs.LG` / `cs.CL` papers submitted in the last 24 hours. If arXiv is quiet (weekend), fall back to the newest 24-hour submission batch and say so in the log.
2. **Edit**: call the DashScope-compatible LLM configured in `services/api/.env`; select five stories and write a 650–720 word script. Every URL must come from the fetched candidate set.
3. **Narrate**: Edge TTS `en-US-AndrewNeural` male voice; one audio/SRT per beat so the whiteboard and narration stay in lockstep.
4. **Whiteboard**: render 1920×1080 slides with Chrome headless: a five-paper agenda, `Authors:`, `Institutions:`, `Problem:`, `Insight:`, `Inputs:`, `Outputs:`, `Why recommend:`, `Keywords:` and `Link:` in the same blue handwritten style, a method/experiment figure from the paper; the closing slide lists references.
5. **Compose**: concatenate the sections with FFmpeg, burn the bottom captions, and emit a 1080p MP4 plus `captions.srt`, `description.txt` and `sources.json`.
6. **Publish**: the daily runner attempts YouTube upload and appends to the `AI Morning Brief` playlist; without OAuth it keeps the episode local.

## Run

```bash
cd ~/AINews
uv run --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
  python pipeline.py --date "$(date +%F)"
```

Output: `episodes/YYYY-MM-DD/`.

## Schedule

The launchd job `com.ainews.daily` runs `run-daily.sh` at 08:00 daily. A sleeping Mac runs it on the next wake; a powered-off Mac does not backfill.

```bash
cp com.ainews.daily.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ainews.daily.plist
```

Log: `~/Library/Logs/ainews-daily.log`.

## YouTube

Uploads and the playlist default to public. The `AI Morning Brief` playlist is created on first upload and reused afterwards.

One-time OAuth:

```bash
uv run --with google-api-python-client --with google-auth-oauthlib \
  python scripts/upload-youtube.py --auth-only
```

Create a Desktop-app OAuth client in Google Cloud, enable YouTube Data API v3, place the JSON at `~/.config/videoagent/youtube-client.json`, then approve the URL. The token lives at `~/.config/videoagent/youtube-token.json` and never enters the repository.

## Limits

- There is no host portrait in the video; it is a pure whiteboard briefing.
- When uploads are enabled they default to public; switch to public after review.
- Captions are burned into a bottom band; `captions.srt` is also kept.
- No fixed footer on each slide; the closing slide lists all five paper titles and links.
- Each episode costs one LLM call plus Edge TTS; no paid video model is used.
