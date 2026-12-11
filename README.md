# AINews

A weekday three-paper arXiv briefing. At 09:30 HKT the pipeline picks the most
important new AI papers, writes a research-style script,
narrates it, renders a whiteboard with the paper's own method/experiment
figure, authors, institutions and abstract, and writes a captioned MP4 plus a
references slide.

## What it produces

Each episode sits under `episodes/YYYY-MM-DD/` (gitignored) and contains:

- `AI-Breakfast-YYYY-MM-DD.mp4` — 1920×1080, about three minutes
- `captions.srt`, `description.txt`, `sources.json`
- `selection.json` — the three chosen papers, their 1–5 score and the reason
- `script.json`, `candidates.json`, `work/` — intermediate assets

A committed sample is in [`samples/2026-11-29/`](samples/2026-11-29/).

The daily page is published at
[0x0addc001.github.io/AINews](https://0x0addc001.github.io/AINews/): latest
YouTube episode, paper summaries and the archive. The runner rebuilds and
pushes the page after every episode.

Each paper card has **Ask AI**, which opens a right-side drawer with one tab
per paper. The page sends the retrieved paper context and per-tab history to
the existing Cloudflare Worker from the personal site; the reply is streamed
over SSE and rendered as Markdown. If that worker is unavailable it falls back
to local passage extraction.

The **Subscribe** panel lets a reader choose arXiv topics (`cs.AI`, `cs.LG`,
`cs.CL`, etc.). The selection is stored in that browser, and the RSS feed
(`feed.xml`) carries every episode. A real email subscription needs a backend;
the static page does not pretend otherwise.

## Pipeline

1. **Fetch** up to 100 latest arXiv `cs.AI` / `cs.LG` / `cs.CL` submissions,
   exclude papers already used in a published episode, keep the newest 40
   unseen papers, then rank them. If there is no new batch, no episode is
   published; the old batch is never reused.
2. **Select** three papers with the configured LLM; require a score and a
   one-sentence selection reason for each.
3. **Enrich** each paper from its arXiv HTML: authors, affiliations, abstract,
   and the figure whose caption best matches method/architecture/results.
4. **Write** five spoken fields per paper — problem, insight, inputs, outputs
   and why recommend — plus a title agenda and a References closing.
5. **Narrate** with the `en-US-AndrewNeural` voice; captions are generated per
   beat and burned into a bottom band.
6. **Render** a 1920×1080 whiteboard per field with the figure, `Authors:`,
   `Institutions:`, `Problem:`, `Insight:`, `Inputs:`, `Outputs:`,
   `Why recommend:`, `Keywords:` and `Link:` labels.
7. **Compose** the MP4 and write the episode metadata.

## How importance is measured

There is no single bibliometric formula. The current editor is the configured
LLM, which reads each candidate's title and abstract and picks three papers using
this rubric:

- **Novelty** — new capability, method, benchmark or formal result, not an
  incremental tuning paper.
- **Evidence** — experiments, ablations, baselines or proofs that actually
  support the claim.
- **Breadth** — relevance beyond one narrow dataset or product.
- **Practical impact** — changes what researchers or engineers can build.

Each selected paper must return `importance_score` 1–5 and
`selection_reason`; both are stored in `selection.json`. The LLM sees up to 40
candidate papers and selects 5. URLs are validated
against the fetched candidate set, so the model cannot silently invent a link.

Limitations: this is editorial judgment, not citation counts or peer review.
Citations, code releases, author h-index and social attention are not currently
inputs. The score is a sorting aid, not a scientific ranking.

## Schedule

The macOS launchd job `com.ainews.daily` runs `run-daily.sh` at **09:30 HKT,
Monday–Friday**. It skips Saturday and Sunday because arXiv has no Friday or
Saturday announcement. The extra 30 minutes after arXiv's 20:00 ET announcement
gives the batch time to become available.

```bash
cp com.ainews.daily.plist ~/Library/LaunchAgents/
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.ainews.daily.plist 2>/dev/null || true
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ainews.daily.plist
launchctl print gui/$(id -u)/com.ainews.daily | grep -E 'state|runs'
```

- Log: `~/Library/Logs/ainews-daily.log`
- If the Mac is asleep at 09:30, launchd runs the job on the next wake.
- If the Mac is powered off, the missed day is not backfilled.
- The job is independent of whether the VideoAgent app or this editor is open.

## Manual run

```bash
cd ~/AINews
uv run --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
  python pipeline.py --date "$(date +%F)"
```

Useful flags: `--stories 3`, `--target-seconds 180`, `--skip-video`,
`--no-upload`, `--out /tmp/ainews-test`.

## YouTube

The daily runner sets `DAILY_NEWS_UPLOAD=1`, so it uploads and adds the episode
to the **AI Breakfast** playlist after rendering. If OAuth credentials are
missing, it logs a warning and keeps the local episode; rendering never fails
because of YouTube.

One-time setup:

1. Google Cloud Console → enable **YouTube Data API v3**.
2. OAuth consent screen → External → add your Google account as a test user.
3. Create an OAuth client ID of type **Desktop app**.
4. Save the JSON and authorize:

```bash
mkdir -p ~/.config/videoagent
mv ~/Downloads/client_secret_*.json ~/.config/videoagent/youtube-client.json
uv run --with google-api-python-client --with google-auth-oauthlib   python upload_youtube.py --auth-only
```

Open the printed URL. The token is stored at
`~/.config/videoagent/youtube-token.json` (mode 600), outside the repository.
The token needs both `youtube.upload` and `youtube` scopes; re-run the command
after changing scopes.

The opening agenda slide is converted to a 1280×720 JPEG and set as the
YouTube thumbnail, so every episode shows the paper list instead of an
arbitrary mid-video frame. The playlist title is `AI Breakfast`; it is
created on first upload and reused afterwards. Uploads and the playlist default to **public**. Override
with `--playlist`, `--playlist-privacy` or the episode `--privacy` flag.

Current playlist: <https://www.youtube.com/playlist?list=PLPBBF7ce0J28>

First published episode: <https://youtu.be/WG-kqwd2B3o>

## Requirements

- macOS with Chrome, FFmpeg/ffprobe, `uv`
- LLM credentials in the local `AINews/.env` (copied from VideoAgent, gitignored)
- Network access to arXiv and Edge TTS

## Layout

```text
AINews/
├── pipeline.py
├── upload_youtube.py
├── run-daily.sh
├── com.ainews.daily.plist
├── docs/playbook.md / playbook.en.md
├── episodes/            # daily output, gitignored
└── samples/2026-11-29/  # committed sample
```

## 3-paper edition workflow

The daily brief now uses three papers:

```bash
python pipeline.py --stories 3 --target-seconds 180
python episode_ir.py --episode episodes/YYYY-MM-DD
python build_site.py --publish
```

For the Chloe-host edition:

1. Generate the greeting, overview, three full-title intros, and the paper
   narration with the cloned Chloe voice.
2. Use a stable host motion plate for the paper fields to avoid background
   drift.
3. Keep the host out of the text column; cover/back use the larger host.
4. Cover the provider watermark with `delogo`; do not crop the host master.
5. Burn captions only on the full video, never on the host clip.
6. Upload with `upload_youtube.py`, write `youtube-url.txt`, set
   `edition: "3-paper"` in `script.json`, then rebuild the site.

### Vertical Short / TikTok

- Format: `1080x1920`, 30 fps, H.264 + 48 kHz stereo AAC.
- Keep the full narration; do not cut fields just to fit a teaser.
- YouTube Shorts currently caps at 3:00. If the episode is slightly longer, tighten pauses or pace by a few percent without removing content.
- Chloe fills the vertical frame; no paper slides.
- Put only the paper number, title, and one key sentence on screen, in a
  handwriting font, in the lower-left safe area.
- Keep the face and microphone unobstructed.
- Reuse the same new cloned audio as the full episode; change only the
  composition and on-screen text.
- End with the AINews URL and a spoken closing line.
