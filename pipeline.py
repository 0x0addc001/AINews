#!/usr/bin/env python3
"""Daily AI breakfast: fetch -> edit -> TTS -> whiteboard -> 5 min video.

Run:
  uv run --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
    python pipeline.py --date $(date +%F)
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import feedparser
import httpx
from bs4 import BeautifulSoup

PROJECT_ROOT = Path(__file__).resolve().parent
VIDEOAGENT_ROOT = Path("/Users/jerryli/Documents/GitHub/0x0addc001/VideoAgent")
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
VOICE = "en-US-AndrewNeural"
OUTPUT_ROOT = PROJECT_ROOT / "episodes"
ARXIV_URL = (
    "https://export.arxiv.org/api/query?"
    "search_query=cat:cs.AI+OR+cat:cs.LG+OR+cat:cs.CL"
    "&sortBy=submittedDate&sortOrder=descending&max_results=100"
)
def env_value(name: str) -> str | None:
    for env_file in (
        PROJECT_ROOT / ".env",
        VIDEOAGENT_ROOT / "services" / "api" / ".env",
    ):
        if env_file.exists():
            for line in env_file.read_text().splitlines():
                if line.startswith(f"{name}="):
                    return line.split("=", 1)[1].strip()
    return os.environ.get(name)


def strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def highlight_html(text: str, keywords: list[str]) -> str:
    """Leave text unhighlighted; kept as the single formatting entry point."""
    return html.escape(re.sub(r"[*`]", "", text or "").strip())

def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.strptime(value[:16], "%a, %d %b %Y")
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def add_item(
    items: list[dict],
    *,
    source: str,
    title: str,
    url: str,
    summary: str,
    published: datetime | None,
    authors: list[str] | None = None,
    keywords: list[str] | None = None,
) -> None:
    title = strip_html(title)
    if not title or not url:
        return
    items.append(
        {
            "source": source,
            "title": title[:200],
            "url": url,
            "summary": strip_html(summary)[:600],
            "abstract": strip_html(summary)[:6000],
            "authors": [name for name in (authors or []) if name][:8],
            "keywords": [word for word in (keywords or []) if word][:8],
            "published": (published or datetime.now(UTC)).isoformat(),
        }
    )


def fetch_arxiv() -> list[dict]:
    items: list[dict] = []
    try:
        feed = None
        for attempt in range(4):
            feed = feedparser.parse(ARXIV_URL)
            if feed.entries:
                break
            status = getattr(feed, "status", "unknown")
            delay = 5 * (2 ** attempt)
            print(f"[fetch] arXiv returned no entries (HTTP {status}); retry {attempt + 1}/4 in {delay}s")
            if attempt < 3:
                time.sleep(delay)
        if feed is not None and feed.entries:
            for entry in feed.entries[:80]:
                add_item(
                    items,
                    source="arXiv",
                    title=entry.get("title", ""),
                    url=entry.get("link", ""),
                    summary=entry.get("summary", ""),
                    published=parse_date(entry.get("published")),
                    authors=[author.get("name", "") for author in entry.get("authors", [])],
                    keywords=[tag.get("term", "") for tag in entry.get("tags", [])],
                )
    except Exception as exc:
        print(f"[fetch] arXiv API failed: {exc}")
    if items:
        return items

    # The export API is sometimes blocked from residential IPs; the RSS feeds
    # carry the same new-submission records and remain reachable.
    for category in ("cs.AI", "cs.LG", "cs.CL"):
        feed = feedparser.parse(f"https://rss.arxiv.org/rss/{category}")
        for entry in feed.entries[:80]:
            announce = str(entry.get("arxiv_announce_type", "")).lower()
            if announce and announce not in {"new", "replace"}:
                continue
            summary = entry.get("summary", "")
            summary = re.sub(r"^\s*arXiv:\S+\s+Announce Type:\s*\w+\s*", "", summary, flags=re.IGNORECASE)
            summary = re.sub(r"^\s*Abstract:\s*", "", summary, flags=re.IGNORECASE)
            add_item(
                items,
                source="arXiv",
                title=entry.get("title", ""),
                url=entry.get("link", ""),
                summary=summary,
                published=parse_date(entry.get("published")),
                authors=[author.get("name", "") for author in entry.get("authors", [])],
                keywords=[tag.get("term", "") for tag in entry.get("tags", [])],
            )
    print(f"[fetch] arXiv RSS fallback: {len(items)} entries")
    return items


def arxiv_id(url: str) -> str | None:
    match = re.search(r"arxiv\.org/(?:abs|pdf)/([^/?#]+)", url)
    if match is None:
        return None
    return re.sub(r"v\d+$", "", match.group(1))


def completed_arxiv_ids(current_out: Path | None = None) -> set[str]:
    """Return papers that already appeared in a published episode."""
    ids: set[str] = set()
    if not OUTPUT_ROOT.exists():
        return ids
    for episode in OUTPUT_ROOT.iterdir():
        if not episode.is_dir() or episode == current_out:
            continue
        # Only exclude episodes that actually completed and were uploaded.
        if not (episode / "youtube-url.txt").is_file():
            continue
        sources_path = episode / "sources.json"
        if not sources_path.is_file():
            continue
        try:
            sources = json.loads(sources_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for source in sources:
            if isinstance(source, dict) and (identifier := arxiv_id(str(source.get("url", "")))):
                ids.add(identifier)
    return ids


def collect_items(current_out: Path | None = None) -> list[dict]:
    items = fetch_arxiv()
    used = completed_arxiv_ids(current_out)
    if used:
        print(f"[fetch] excluding {len(used)} papers already used in published episodes")
    seen_titles: set[str] = set()
    deduped: list[dict] = []
    for item in sorted(items, key=lambda value: value["published"], reverse=True):
        identifier = arxiv_id(str(item.get("url", "")))
        if identifier and identifier in used:
            continue
        key = re.sub(r"\W+", "", item["title"].lower())[:80]
        if key in seen_titles:
            continue
        seen_titles.add(key)
        deduped.append(item)
    print(f"[fetch] {len(deduped)} candidates after history dedupe")
    return deduped[:40]

def call_llm(items: list[dict], date_label: str, count: int) -> dict:
    base = env_value("VIDEOAGENT_LLM_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1"
    key = env_value("VIDEOAGENT_LLM_API_KEY")
    model = env_value("VIDEOAGENT_LLM_MODEL") or "qwen-plus"
    if not key:
        raise RuntimeError("VIDEOAGENT_LLM_API_KEY is not configured")
    catalogue = "\n".join(
        f"{index + 1}. [{item['source']}] {item['title']}\n{item['url']}\n{item['summary'][:240]}"
        for index, item in enumerate(items)
    )
    prompt = f"""You are the research editor of a daily AI paper brief.

Date: {date_label}
All candidates are arXiv papers submitted in the last 24 hours. Pick exactly {count} papers that matter most for AI researchers and engineers: a novel capability, a strong empirical result, a new benchmark, or a result that changes how we build systems. Skip incremental tweaks.

Write a 3-minute English whiteboard briefing. Total spoken narration must be 420-480 words (about 3 minutes at 150 wpm).
Each paper has exactly five spoken fields: problem, insight, inputs, outputs and why_selected. Problem is 20-28 words; insight is 18-28 words; inputs and outputs are each 8-14 words; why_selected is 28-38 words. Insight explains the paper's core idea or key mechanism in your own words, not a restatement of the problem. Keep the three papers together within the 390-450 word narration budget.
For every selected paper also return "keywords" (4-6 technical terms copied or closely paraphrased from the abstract), "importance_score" (1-5) and "selection_reason" (one sentence). Score novelty, strength of evidence, breadth of relevance and practical impact. Sound like a sharp researcher walking through a paper, not a press release. Use short sentences, one rhetorical question per episode, and concrete numbers where the abstract provides them. Avoid clichés.
The intro must only greet the viewer and preview the themes; never list the papers.
Never mention weekdays, time zones, or a publishing time. Use only the date label above.
Every paper must use one of the exact candidate URLs below. Never invent a URL.

Return ONLY JSON with this shape:
{{
  "episode_title": "AI Breakfast - {date_label}",
  "intro": {{"heading": "AI BREAKFAST", "narration": "...", "bullets": ["...", "..."]}},
  "stories": [
    {{"heading": "short whiteboard title", "source": "arXiv", "url": "exact candidate url", "importance_score": 4, "selection_reason": "...",
      "keywords": ["4-6 technical keywords from the abstract"],
      "problem": "2-3 sentences in your own words: what problem does the approach target?",
      "insight": "1-2 sentences in your own words: the core idea or key mechanism that solves the problem. Start directly with the idea; do not say 'The authors introduce' or 'This paper presents'.",
      "inputs": "one sentence: what does the approach take as input?",
      "outputs": "one sentence: what does it produce?",
      "why_selected": "2-3 sentences in your own words: the killer contribution, judged against usefulness, novelty/impact and elegance. Do not copy the paper's contribution list."}}
  ],
  "outro": {{"heading": "That's the brief.", "narration": "...", "bullets": ["Links in the description", "..."]}}
}}

Candidates:
{catalogue}
"""
    response = None
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = httpx.post(
                f"{base.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "You are a precise research editor. Output valid JSON only."},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.4,
                    "max_tokens": 4000,
                },
                timeout=90,
            )
            response.raise_for_status()
            break
        except Exception as exc:
            last_error = exc
            print(f"[editor] attempt {attempt + 1} failed: {exc}")
            if attempt < 2:
                time.sleep(6 * (attempt + 1))
    if response is None or response.status_code >= 400:
        raise RuntimeError(f"LLM request failed: {last_error}")
    content = response.json()["choices"][0]["message"]["content"]
    content = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.MULTILINE).strip()
    data = json.loads(content)
    allowed = {item["url"] for item in items}
    stories = []
    for story in data.get("stories", [])[:count]:
        if story.get("url") not in allowed:
            match = next((item for item in items if item["title"] == story.get("heading")), None)
            if match is None:
                continue
            story["url"] = match["url"]
            story["source"] = match["source"]
        stories.append(story)
    if len(stories) < count:
        for item in items:
            if len(stories) >= count:
                break
            if any(story["url"] == item["url"] for story in stories):
                continue
            stories.append(
                {
                    "heading": item["title"][:60],
                    "narration": item["summary"][:600],
                    "bullets": [item["title"][:80], item["source"]],
                    "source": item["source"],
                    "url": item["url"],
                }
            )
    for story in stories:
        story["beats"] = normalize_beats(story)
    data["stories"] = stories
    return data


def normalize_beats(story: dict) -> list[dict]:
    existing = story.get("beats") or []
    beats = []
    for beat in existing:
        narration = (beat.get("narration") or "").strip()
        bullet = (beat.get("bullet") or "").strip()
        if narration and bullet:
            beats.append({"narration": narration, "bullet": bullet})
    if len(beats) >= 3:
        return beats[:3]
    text = story.get("narration") or " ".join(
        f"{beat['narration']} {beat['bullet']}" for beat in beats
    )
    sentences = [item.strip() for item in re.split(r"(?<=[.!?])\s+", text) if item.strip()]
    while len(sentences) < 3:
        sentences.append(sentences[-1] if sentences else story.get("heading", "More details in the source link."))
    chunk_size = max(1, len(sentences) // 3)
    chunks = [" ".join(sentences[i * chunk_size : (i + 1) * chunk_size]) for i in range(3)]
    chunks[-1] = " ".join(sentences[2 * chunk_size :])
    bullets = story.get("bullets") or [story.get("heading", ""), story.get("source", ""), "Why it matters"]
    while len(bullets) < 3:
        bullets.append("Why it matters")
    return [{"narration": chunk or story.get("heading", ""), "bullet": str(bullets[i])[:100]} for i, chunk in enumerate(chunks[:3])]


async def render_audio(text: str, directory: Path, stem: str, rate: str = "+0%") -> tuple[Path, Path]:
    import edge_tts

    audio = directory / f"{stem}.mp3"
    subtitle = directory / f"{stem}.srt"
    text = text.replace("*", "").replace("_", "").replace(" — ", ", ").replace("—", ", ")
    text = re.sub(r"\s+,", ",", text)
    for attempt in range(5):
        try:
            communicate = edge_tts.Communicate(text, VOICE, rate=rate)
            submaker = edge_tts.SubMaker()
            with audio.open("wb") as handle:
                async with asyncio.timeout(45):
                    async for chunk in communicate.stream():
                        if chunk["type"] == "audio":
                            handle.write(chunk["data"])
                        elif chunk["type"] in {"WordBoundary", "SentenceBoundary"}:
                            submaker.feed(chunk)
            subtitle.write_text(submaker.get_srt(), encoding="utf-8")
            actual = duration(audio)
            expected = max(2.0, len(text.split()) / 3.2)
            if actual < expected * 0.55:
                raise RuntimeError(f"truncated audio ({actual:.1f}s for {len(text.split())} words)")
            return audio, subtitle
        except Exception as exc:
            print(f"[tts] {stem} attempt {attempt + 1} failed: {exc}")
            audio.unlink(missing_ok=True)
            await asyncio.sleep(2)
    raise RuntimeError(f"TTS failed for {stem}")


def duration(path: Path) -> float:
    output = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        text=True,
    )
    return float(output.strip())


def _shift_stamp(stamp: str, seconds: float) -> str:
    hours, minutes, rest = stamp.split(":")
    secs, millis = rest.split(",")
    total = int(hours) * 3600 + int(minutes) * 60 + int(secs) + int(millis) / 1000 + seconds
    whole = int(total)
    ms = int(round((total - whole) * 1000))
    return f"{whole // 3600:02d}:{(whole % 3600) // 60:02d}:{whole % 60:02d},{ms:03d}"


def srt_entries(source: Path, offset: float) -> list[tuple[str, str]]:
    blocks = re.split(r"\n\s*\n", source.read_text(encoding="utf-8").strip())
    entries: list[tuple[str, str]] = []
    for block in blocks:
        lines = [line for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        time_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if time_index is None:
            continue
        start, _, end = lines[time_index].partition("-->")
        text = " ".join(lines[time_index + 1 :]).strip()
        if not text:
            continue
        entries.append(
            (
                f"{_shift_stamp(start.strip(), offset)} --> {_shift_stamp(end.strip(), offset)}",
                text,
            )
        )
    return entries


def merge_srt(parts: list[tuple[Path, float]], target: Path) -> None:
    entries: list[tuple[str, str]] = []
    for source, offset in parts:
        entries.extend(srt_entries(source, offset))
    lines = []
    for index, (timing, text) in enumerate(entries, 1):
        lines.append(f"{index}\n{timing}\n{text}\n")
    target.write_text("\n".join(lines), encoding="utf-8")


def screenshot_page(url: str, directory: Path, stem: str) -> Path | None:
    png = directory / f"{stem}-page.png"
    profile = directory / f".chrome-shot-{stem}"
    command = [
        str(CHROME), "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
        f"--user-data-dir={profile}", "--window-size=1280,800", "--virtual-time-budget=2500",
        f"--screenshot={png}", url,
    ]
    try:
        subprocess.run(command, check=True, timeout=25, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(profile, ignore_errors=True)
        return png if png.exists() else None
    except Exception:
        subprocess.run(["pkill", "-f", str(profile)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(profile, ignore_errors=True)
        return None


def fallback_story_card(story: dict, directory: Path, stem: str) -> Path | None:
    colors = {
        "arXiv": ("#b31b1b", "#f3e8e8"),
        "TechCrunch AI": ("#0a7b3e", "#e8f4ec"),
        "OpenAI": ("#111111", "#ececec"),
        "Anthropic": ("#b06a3b", "#f4ece5"),
        "Google DeepMind": ("#1a73e8", "#e8f0fe"),
        "Hugging Face": ("#d4a017", "#fff8e0"),
    }
    fg, bg = colors.get(story.get("source", ""), ("#1f5eff", "#eef3ff"))
    html_path = directory / f"{stem}-card.html"
    png_path = directory / f"{stem}-card.png"
    png_path.unlink(missing_ok=True)
    html_path.write_text(f"""<!doctype html><meta charset="utf-8">
<style>
html,body{{margin:0;width:640px;height:360px;overflow:hidden;background:linear-gradient(135deg,{bg},#ffffff);font-family:"Avenir Next","Helvetica Neue",sans-serif;color:#1c1a16}}
.box{{padding:34px 36px;height:100%;box-sizing:border-box;display:flex;flex-direction:column;justify-content:space-between;border-left:14px solid {fg}}}
.source{{font-size:22px;letter-spacing:.12em;text-transform:uppercase;color:{fg};font-weight:700}}
.headline{{font-size:30px;line-height:1.15;font-weight:700;max-width:520px}}
.tag{{font-size:15px;letter-spacing:.16em;color:#6c665b}}
</style>
<div class="box"><div class="source">{html.escape(story.get('source',''))}</div><div class="headline">{html.escape(story.get('heading',''))}</div><div class="tag">SOURCE CARD · AINEWS</div></div>""", encoding="utf-8")
    try:
        profile = directory / f".chrome-card-{stem}"
        subprocess.run(
            [str(CHROME), "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
             f"--user-data-dir={profile.resolve()}", "--window-size=640,360", "--virtual-time-budget=1500",
             f"--screenshot={png_path.resolve()}", f"file://{html_path.resolve()}"],
            check=True, timeout=35, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        shutil.rmtree(profile, ignore_errors=True)
        return png_path if png_path.exists() else None
    except Exception:
        shutil.rmtree(profile, ignore_errors=True)
        return None


def fallback_visual(story: dict, directory: Path, stem: str) -> Path | None:
    card = fallback_story_card(story, directory, stem)
    if card is None:
        return None
    target = directory / f"{stem}-news.jpg"
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(card),
             "-vf", "scale=640:360:force_original_aspect_ratio=increase,crop=640:360",
             "-q:v", "3", str(target)],
            check=True,
        )
        return target
    except Exception:
        return None


def arxiv_html_url(url: str) -> str | None:
    if "/abs/" not in url:
        return None
    identifier = url.split("/abs/", 1)[1].strip("/")
    return f"https://arxiv.org/html/{identifier}"


def render_paper_figure(inner_html: str, caption: str, directory: Path, stem: str) -> Path | None:
    html_path = directory / f"{stem}-figure.html"
    png_path = directory / f"{stem}-figure.png"
    target = directory / f"{stem}-news.jpg"
    html_path.write_text(f"""<!doctype html><meta charset="utf-8">
<style>
html,body{{margin:0;width:1200px;height:760px;background:#fff;font-family:"Helvetica Neue",sans-serif}}
.wrap{{width:1200px;height:760px;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:28px 36px;box-sizing:border-box}}
.pic{{max-width:1120px;max-height:620px;display:flex;align-items:center;justify-content:center}}
.pic svg{{max-width:1120px;max-height:620px;width:auto;height:auto}}
.pic img{{max-width:1120px;max-height:620px;object-fit:contain}}
.cap{{margin-top:16px;font-size:20px;line-height:1.3;color:#3b3425;text-align:center;max-width:1100px}}
</style>
<div class="wrap"><div class="pic">{inner_html}</div><div class="cap">{html.escape(caption[:360])}</div></div>""", encoding="utf-8")
    profile = directory / f".chrome-figure-{stem}"
    try:
        subprocess.run(
            [str(CHROME), "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
             "--allow-file-access-from-files", f"--user-data-dir={profile}", "--window-size=1200,760",
             "--virtual-time-budget=1800", f"--screenshot={png_path}", f"file://{html_path}"],
            check=True, timeout=25, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception:
        subprocess.run(["pkill", "-f", str(profile)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(profile, ignore_errors=True)
        return None
    shutil.rmtree(profile, ignore_errors=True)
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(png_path),
             "-vf", "scale=640:360:force_original_aspect_ratio=increase,crop=640:360",
             "-q:v", "3", str(target)],
            check=True,
        )
        return target
    except Exception:
        return None


def fetch_paper_visuals(story: dict, directory: Path, stem: str) -> tuple[Path | None, list[str], list[str]]:
    target = directory / f"{stem}-news.jpg"
    target.unlink(missing_ok=True)
    html_url = arxiv_html_url(story["url"])
    authors = list(story.get("authors") or [])
    institutions: list[str] = []
    if not html_url:
        return fallback_visual(story, directory, stem), authors, institutions
    try:
        response = httpx.get(html_url, timeout=30, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        names = [node.get_text(" ", strip=True) for node in soup.select(".ltx_personname")]
        names = [re.sub(r"\s+\d+(\s+\d+\s+footnotemark:.*)?$", "", name).strip() for name in names]
        if names:
            authors = list(dict.fromkeys(name for name in names if name))
        for node in soup.select(".ltx_role_affiliation"):
            text = re.sub(r"^Affiliation:\s*", "", node.get_text(" ", strip=True))
            text = text.split("{")[0].split("@")[0].replace("∗", "*").strip(" ,;")
            text = re.sub(r"\*?\s*(Equal contribution|Work done while|Corresponding author).*$", "", text, flags=re.IGNORECASE)
            text = text.replace("*", "").strip()
            text = re.sub(r"\s+", " ", text)[:120]
            if text.islower() and " " not in text:
                continue
            institution_signal = re.search(
                r"(University|Universit|Institute|Instituto|Department|Dept|School|College|"
                r"Laboratory|Lab\b|Center|Centre|Research|Academy|Hospital|ETH|MIT|Stanford|"
                r"Berkeley|Google|Meta|Microsoft|OpenAI|Anthropic|DeepMind|Amazon|NVIDIA|IBM|"
                r"Apple|ByteDance|Alibaba|Tencent)",
                text,
                flags=re.IGNORECASE,
            )
            if not institution_signal:
                continue
            if text and text not in institutions:
                institutions.append(text)
        figures = []
        for figure in soup.find_all("figure"):
            if figure.find("table"):
                continue
            caption_node = figure.find("figcaption")
            caption = caption_node.get_text(" ", strip=True) if caption_node else ""
            svg = figure.find("svg")
            image = figure.find("img")
            if not svg and not image:
                continue
            score = sum(
                1
                for keyword in ("architecture", "overview", "method", "pipeline", "framework", "experiment", "result", "performance", "comparison")
                if keyword in caption.lower()
            )
            figures.append((score, figure, caption, svg, image))
        if not figures:
            return fallback_visual(story, directory, stem), authors, institutions
        figures.sort(key=lambda item: item[0], reverse=True)
        _score, figure, caption, svg, image = figures[0]
        if svg is not None:
            inner = str(svg)
        else:
            src = urljoin(html_url, image.get("src", ""))
            image_response = httpx.get(src, timeout=25, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
            image_response.raise_for_status()
            suffix = ".png" if "png" in src.lower() else ".jpg"
            local_image = directory / f"{stem}-figure-source{suffix}"
            local_image.write_bytes(image_response.content)
            inner = f'<img src="file://{local_image}">'
        rendered = render_paper_figure(inner, caption, directory, stem)
        return (rendered or fallback_visual(story, directory, stem)), authors, institutions
    except Exception as exc:
        print(f"[figure] {stem} failed: {exc}")
        return fallback_visual(story, directory, stem), authors, institutions


def fetch_story_image(story: dict, directory: Path, stem: str) -> Path | None:
    url = story["url"]
    target = directory / f"{stem}-news.jpg"
    source = directory / f"{stem}-news-source"
    if story.get("source") == "arXiv":
        shot = screenshot_page(url, directory, stem)
        if shot is not None:
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", str(shot),
                     "-vf", "scale=640:360:force_original_aspect_ratio=increase,crop=640:360",
                     "-q:v", "3", str(target)],
                    check=True,
                )
                return target
            except Exception:
                pass
    try:
        response = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        candidate = None
        for selector in (
            'meta[property="og:image"]',
            'meta[name="twitter:image"]',
            'meta[property="twitter:image"]',
        ):
            tag = soup.select_one(selector)
            if tag and tag.get("content"):
                candidate = urljoin(url, tag["content"])
                break
        if candidate:
            image = httpx.get(candidate, timeout=25, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
            image.raise_for_status()
            source.write_bytes(image.content)
        else:
            shot = screenshot_page(url, directory, stem)
            if shot is None:
                return fallback_story_card(story, directory, stem)
            source = shot
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(source),
             "-vf", "scale=640:360:force_original_aspect_ratio=increase,crop=640:360",
             "-q:v", "3", str(target)],
            check=True,
        )
        return target if target.exists() else None
    except Exception as exc:
        print(f"[image] {stem} failed: {exc}")
        shot = screenshot_page(url, directory, stem)
        if shot is None:
            return fallback_story_card(story, directory, stem)
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(shot),
                 "-vf", "scale=640:360:force_original_aspect_ratio=increase,crop=640:360",
                 "-q:v", "3", str(target)],
                check=True,
            )
            return target
        except Exception:
            return None


def slide_html(section: dict, *, date_label: str, kind: str, index: int, total: int) -> str:
    heading = html.escape(section.get("heading", ""))
    bullets = [html.escape(str(item)) for item in section.get("bullets", []) if item]
    if kind == "intro":
        heading = "Good morning."
        bullets = []
        section = {**section, "subtitle": f"Today's agenda · {total} papers · 5 minutes"}
    bullets_html = "".join(f"<li>{item}</li>" for item in bullets)
    agenda = section.get("agenda", []) if kind == "intro" else []
    agenda_html = "".join(
        f'<li><span class="idx">{number + 1}</span>{html.escape(str(item))}</li>'
        for number, item in enumerate(agenda)
    )
    agenda_block = f'<ol class="agenda">{agenda_html}</ol>' if agenda else bullets_html
    source = html.escape(section.get("source", ""))
    url = section.get("url", "")
    host = html.escape(urlparse(url).netloc.replace("www.", "")) if url else ""
    short_url = html.escape((urlparse(url).path[:60] + "…") if url and len(url) > 60 else urlparse(url).path)
    number = f"{index + 1}" if kind == "story" else ""
    current = html.escape(section.get("current", ""))
    bullets_html = bullets_html.replace(
        f"<li>{current}</li>",
        f'<li class="current">{current}</li>',
        1,
    )
    image = section.get("image")
    image_html = f'<img class="news" src="file://{image}">' if image else ""
    tag = "AI BREAKFAST"

    authors = [name for name in section.get("authors", []) if name]
    if len(authors) > 4:
        authors = authors[:4] + ["et al."]
    institutions = [name for name in section.get("institutions", []) if name][:3]
    fields = section.get("fields", [])
    current_field = section.get("current_field", "")
    fields_html = "".join(
        f'<div class="field{" current" if field.get("key") == current_field else ""}">'
        f'<span class="label">{html.escape(field.get("label", ""))}:</span> '
        f'<span class="field-text">{highlight_html(field.get("text", ""), section.get("keywords", []))}</span></div>'
        for field in fields
    )
    meta_html = (
        f'<div class="meta"><span class="label">Authors:</span> {html.escape(", ".join(authors) or "Not listed")}</div>'
        f'<div class="meta"><span class="label">Institutions:</span> {html.escape(" · ".join(institutions) or "Not listed in the arXiv HTML")}</div>'
        f'<div class="fields">{fields_html}</div>'
        f'<div class="keywords"><span class="label">Keywords:</span> '
        + "".join(
            f'<span class="tag k{index % 6}"># {html.escape(word)}</span>'
            for index, word in enumerate(section.get("keywords", []))
        )
        + '</div>'
        f'<div class="link"><span class="label">Link:</span> <span class="url">{html.escape(url)}</span></div>'
    )
    refs = section.get("references", [])
    refs_html = "".join(
        f'<li><div class="ref-title">{html.escape(str(ref.get("title", "")))}</div>'
        f'<div class="ref-url">{html.escape(str(ref.get("url", "")))}</div></li>'
        for ref in refs
    )
    if kind == "story":
        content_html = (
            f'<div class="number">{number}</div><h1>{heading}</h1>{meta_html}'
        )
    elif kind == "outro":
        content_html = (
            f'<h1>References</h1><div class="sub">All papers from today&rsquo;s brief.</div>'
            f'<ol class="refs">{refs_html}</ol>'
        )
    else:
        sub_html = (
            f'<div class="sub">{html.escape(section.get("subtitle", ""))}</div>'
            if section.get("subtitle")
            else ""
        )
        content_html = f'<h1>{heading}</h1>{sub_html}<ol class="agenda">{agenda_html}</ol>'
    return f"""<!doctype html><meta charset="utf-8">
<style>
:root {{ --board:#f7f4e9; --ink:#1c1a16; --blue:#1f5eff; --red:#c8402b; }}
* {{ box-sizing:border-box; }}
html,body {{ margin:0; width:1920px; height:1080px; overflow:hidden; background:var(--board); }}
body {{
  font-family:"Bradley Hand","Chalkboard","Noteworthy","Comic Sans MS",cursive;
  color:var(--ink);
  background-image:
    linear-gradient(rgba(31,94,255,.055) 1px, transparent 1px),
    linear-gradient(90deg, rgba(31,94,255,.055) 1px, transparent 1px),
    radial-gradient(circle at 18% 20%, rgba(255,255,255,.9), transparent 42%);
  background-size:56px 56px, 56px 56px, 100% 100%;
}}
.top {{ position:absolute; left:72px; top:48px; display:flex; gap:18px; align-items:center; font-size:24px; letter-spacing:.16em; color:var(--blue); text-transform:uppercase; }}
.top .dot {{ width:14px; height:14px; border-radius:50%; background:var(--red); }}
.date {{ position:absolute; right:72px; top:48px; font-size:24px; color:#6c665b; }}
.rule {{ position:absolute; left:72px; right:72px; top:96px; height:3px; background:var(--ink); opacity:.22; }}
.content {{ position:absolute; left:72px; top:140px; bottom:300px; width:1776px; display:flex; flex-direction:column; justify-content:center; }}
.number {{ font-family:"Chalkboard","Bradley Hand",cursive; font-size:150px; line-height:.85; color:var(--blue); opacity:.9; margin-bottom:4px; }}
h1 {{ margin:6px 0 28px; font-size:88px; line-height:1.0; max-width:1320px; }}
ul {{ margin:0; padding-left:44px; }}
li {{ font-size:48px; line-height:1.28; margin:0 0 26px; max-width:1400px; }}
li.current {{ background:linear-gradient(transparent 68%, #ffe66d 68%); }}
.agenda {{ list-style:none; padding:0; margin:16px 0 0; display:grid; gap:16px; max-width:1460px; }}
.agenda li {{ font-size:44px; line-height:1.18; padding-left:22px; border-left:7px solid var(--blue); }}
.agenda .idx {{ display:inline-block; min-width:42px; color:var(--red); font-family:"Chalkboard",cursive; font-size:34px; }}
li::marker {{ color:var(--red); }}
.source {{ position:absolute; left:72px; bottom:210px; font-size:26px; color:#6c665b; max-width:1150px; }}
.source b {{ color:var(--blue); }}
.news {{ position:absolute; right:40px; top:130px; width:420px; height:260px; object-fit:cover; border:10px solid #fff; box-shadow:0 14px 30px rgba(0,0,0,.22); transform:rotate(2.2deg); background:#fff; }}
.sticky {{ position:absolute; right:88px; top:190px; width:290px; padding:24px 22px; background:#fff3a8; transform:rotate(2.4deg); box-shadow:0 10px 24px rgba(0,0,0,.12); font-size:27px; line-height:1.35; color:#3b3425; }}
.sticky b {{ color:var(--red); }}
.badge {{ position:absolute; right:88px; top:170px; font-size:22px; letter-spacing:.12em; color:var(--blue); text-transform:uppercase; }}
.intro h1 {{ font-size:120px; max-width:1280px; }}
.intro .sub {{ font-size:38px; color:#5b554a; margin-top:22px; }}
.meta {{ font-size:34px; line-height:1.25; color:#3b3425; max-width:1760px; margin:0 0 12px; }}
.label {{ display:inline; font-family:inherit; font-size:34px; letter-spacing:0; text-transform:none; color:var(--blue); margin-right:6px; }}
.fields {{ display:grid; grid-template-columns:1fr; gap:6px; max-width:1760px; margin-top:10px; }}
.field {{ padding:1px 10px; border-left:5px solid rgba(31,94,255,.32); background:rgba(255,255,255,.36); }}
.field.current {{ border-left-color:var(--blue); background:rgba(31,94,255,.055); }}
.field .label {{ font-size:34px; margin-right:4px; }}
.field-text {{ font-size:26px; line-height:1.24; color:var(--ink); }}
.keywords {{ font-size:26px; line-height:1.3; color:var(--ink); max-width:1760px; margin-top:8px; }}
.keywords .tag {{ margin-right:10px; }}
.keywords .k0 {{ color:#e63946; }} .keywords .k1 {{ color:#e07a1f; }} .keywords .k2 {{ color:#00a651; }}
.keywords .k3 {{ color:#7c4dff; }} .keywords .k4 {{ color:#008fc7; }} .keywords .k5 {{ color:#d81b8c; }}
.link {{ font-size:25px; line-height:1.3; color:var(--blue); max-width:1760px; margin-top:8px; }}
.link .url {{ font-family:inherit; word-break:break-all; color:var(--blue); }}
.refs {{ list-style:none; padding:0; margin:14px 0 0; display:grid; gap:14px; max-width:1540px; }}
.refs li {{ border-left:7px solid var(--blue); padding-left:20px; }}
.ref-title {{ font-size:34px; line-height:1.2; }}
.ref-url {{ font-size:25px; line-height:1.3; color:var(--blue); font-family:inherit; word-break:break-all; }}
.content .sub {{ font-size:30px; color:#5b554a; margin-top:16px; }}
.story {{ justify-content:flex-start; }}
.outro {{ justify-content:flex-start; }}
.outro h1 {{ font-size:100px; margin:0 0 6px; }}
</style>
<div class="top"><span class="dot"></span> {tag}</div>
<div class="date">{html.escape(date_label)}</div>
<div class="rule"></div>
<div class="content {kind}">
  {content_html}
</div>
{image_html}
{f'<div class="sticky"><b>Why it matters</b><br>{html.escape(section.get("sticky", ""))}</div>' if section.get("sticky") else ''}
"""


def render_slide(section: dict, *, date_label: str, kind: str, index: int, total: int, directory: Path, stem: str) -> Path:
    html_path = directory / f"{stem}.html"
    png_path = directory / f"{stem}.png"
    html_path.write_text(slide_html(section, date_label=date_label, kind=kind, index=index, total=total), encoding="utf-8")
    profile = directory / f".chrome-{stem}"
    command = [
        str(CHROME),
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--hide-scrollbars",
        "--allow-file-access-from-files",
        f"--user-data-dir={profile}",
        "--window-size=1920,1080",
        "--virtual-time-budget=1800",
        f"--screenshot={png_path}",
        f"file://{html_path}",
    ]
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    shutil.rmtree(profile, ignore_errors=True)
    return png_path


def build_segment(slide: Path, audio: Path, target: Path) -> None:
    seconds = duration(audio) + 0.5
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-loop", "1", "-i", str(slide),
            "-i", str(audio),
            "-t", f"{seconds:.3f}",
            "-vf", "scale=1920:1080,format=yuv420p,fade=t=in:st=0:d=0.25",
            "-r", "30",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "128k",
            "-af", "apad=pad_dur=0.5",
            "-shortest",
            str(target),
        ],
        check=True,
    )


def concatenate(segments: list[Path], target: Path) -> None:
    listing = target.parent / "segments.txt"
    listing.write_text("".join(f"file '{segment}'\n" for segment in segments), encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(target)],
        check=True,
    )


def write_ass(source: Path, target: Path) -> None:
    entries: list[tuple[str, str, str]] = []
    blocks = re.split(r"\n\s*\n", source.read_text(encoding="utf-8").strip())
    for block in blocks:
        lines = [line for line in block.splitlines() if line.strip()]
        time_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if time_index is None:
            continue
        start, _, end = lines[time_index].partition("-->")
        text = " ".join(lines[time_index + 1 :]).strip()
        if text:
            entries.append((start.strip(), end.strip(), text.replace("\n", " ")))

    def stamp(value: str) -> str:
        hours, minutes, rest = value.split(":")
        secs, ms = rest.split(",")
        return f"{int(hours)}:{minutes}:{secs}.{ms[:2]}"

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Helvetica,30,&H00FFFFFF,&H000000FF,&H90000000,&H90000000,0,0,0,0,100,100,0,0,3,1.2,0,2,160,160,26,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for start, end, text in entries:
        lines.append(f"Dialogue: 0,{stamp(start)},{stamp(end)},Default,,0,0,0,,{text}\n")
    target.write_text("".join(lines), encoding="utf-8")


def burn_subtitles(video: Path, ass: Path, target: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
            "-vf", f"ass={ass}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "copy", str(target),
        ],
        check=True,
    )


FIELD_SPECS = [
    ("problem", "Problem"),
    ("insight", "Insight"),
    ("inputs", "Inputs"),
    ("outputs", "Outputs"),
    ("why_selected", "Why recommend"),
]


def normalize_fields(story: dict) -> list[dict]:
    values = {key: str(story.get(key, "")).strip() for key, _label in FIELD_SPECS}
    if not all(values.values()):
        beats = story.get("beats") or []
        sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", story.get("abstract", "")) if part.strip()]
        while len(sentences) < 3:
            sentences.append(story.get("heading", "The paper"))
        values["problem"] = values["problem"] or " ".join(sentences[:1])
        values["insight"] = values["insight"] or (
            beats[0].get("narration", "") if beats else " ".join(sentences[:1])
        )
        values["inputs"] = values["inputs"] or "The approach takes the paper's task and data as input."
        values["outputs"] = values["outputs"] or "It produces a method and evaluated results for that task."
        values["why_selected"] = values["why_selected"] or (beats[-1].get("narration", "") if beats else " ".join(sentences[1:3]))
    return [{"key": key, "label": label, "text": values[key]} for key, label in FIELD_SPECS]


def fallback_script(items: list[dict], count: int, date_label: str) -> dict:
    """Keep the daily episode alive when the editor LLM is unavailable."""
    stories = []
    for item in items[:count]:
        sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", item["summary"]) if len(part.strip()) > 40]
        while len(sentences) < 3:
            sentences.append(item["summary"] or item["title"])
        chunk = max(1, len(sentences) // 3)
        beats = []
        for index in range(3):
            text = " ".join(sentences[index * chunk : (index + 1) * chunk]) if index < 2 else " ".join(sentences[2 * chunk :])
            beats.append({"narration": text or item["title"], "bullet": item["title"][:80]})
        stories.append(
            {
                "heading": item["title"][:90],
                "source": "arXiv",
                "url": item["url"],
                "authors": item.get("authors", []),
                "keywords": item.get("keywords", []),
                "importance_score": 0,
                "selection_reason": "Editor LLM unavailable; selected by recency.",
                "beats": beats,
            }
        )
    return {
        "episode_title": f"AI Breakfast - {date_label}",
        "intro": {
            "heading": "AI BREAKFAST",
            "narration": f"Good morning. Here are {len(stories)} recent arXiv papers worth your attention.",
            "bullets": [],
        },
        "stories": stories,
        "outro": {
            "heading": "That's the brief.",
            "narration": "Links are on screen and in the description. See you tomorrow.",
            "bullets": ["Links in the description"],
        },
    }


def upload_youtube(video: Path, title: str, description: str, privacy: str, thumbnail: Path | None = None) -> str | None:
    if not os.environ.get("DAILY_NEWS_UPLOAD", "0") == "1":
        return None
    client = Path(os.environ.get("YOUTUBE_CLIENT_SECRETS", "~/.config/videoagent/youtube-client.json")).expanduser()
    token = Path(os.environ.get("YOUTUBE_TOKEN", "~/.config/videoagent/youtube-token.json")).expanduser()
    if not client.exists() or not token.exists():
        print("[youtube] client/token missing; leaving the episode local")
        return None
    command = [
        "uv", "run", "--with", "google-api-python-client", "--with", "google-auth-oauthlib",
        "python", str(PROJECT_ROOT / "upload_youtube.py"),
        "--file", str(video), "--title", title[:100], "--description", description[:5000],
        "--privacy", privacy, "--playlist", "AI Breakfast", "--playlist-privacy", privacy,
    ]
    if thumbnail and thumbnail.exists():
        command.extend(["--thumbnail", str(thumbnail)])
    result = subprocess.run(command, cwd=PROJECT_ROOT, text=True, capture_output=True)
    print(result.stdout[-1000:])
    if result.returncode != 0:
        print(result.stderr[-1000:])
        return None
    match = re.search(r"https://youtu\.be/\S+", result.stdout)
    return match.group(0) if match else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=datetime.now().strftime("%Y-%m-%d"))
    parser.add_argument("--stories", type=int, default=3)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--skip-video", action="store_true")
    parser.add_argument("--no-upload", action="store_true")
    parser.add_argument("--privacy", default="public", choices=["private", "unlisted", "public"])
    parser.add_argument("--target-seconds", type=int, default=180)
    args = parser.parse_args()
    os.environ.setdefault("DAILY_NEWS_UPLOAD", "0")

    out = (args.out or (OUTPUT_ROOT / args.date)).expanduser()
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    date_label = datetime.strptime(args.date, "%Y-%m-%d").strftime("%B %d, %Y")

    print(f"[1/6] fetching sources -> {out}")
    items = collect_items(out)
    (out / "candidates.json").write_text(json.dumps(items, indent=2), encoding="utf-8")
    print(f"[fetch] {len(items)} candidates")
    print("[2/6] editor pass")
    count = min(args.stories, len(items))
    if count < 1:
        raise SystemExit("No new arXiv papers since the last published episode.")
    try:
        data = call_llm(items, date_label, count)
    except Exception as exc:
        print(f"[editor] LLM unavailable, using extracted fallback: {exc}")
        data = fallback_script(items, count, date_label)
    (out / "script.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    selection = [
        {
            "title": story.get("heading", ""),
            "url": story.get("url", ""),
            "score": story.get("importance_score"),
            "reason": story.get("selection_reason", ""),
        }
        for story in data["stories"]
    ]
    (out / "selection.json").write_text(json.dumps(selection, indent=2, ensure_ascii=False), encoding="utf-8")
    sources = [
        {"title": story["heading"], "source": story["source"], "url": story["url"]}
        for story in data["stories"]
    ]
    (out / "sources.json").write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")

    print("[3/6] artwork")
    by_url = {item["url"]: item for item in items}
    for index, story in enumerate(data["stories"]):
        image, authors, institutions = fetch_paper_visuals(story, work, f"story-{index + 1}")
        candidate = by_url.get(story["url"], {})
        story["image"] = str(image) if image else None
        story["authors"] = authors or candidate.get("authors", [])
        story["institutions"] = institutions
        story["abstract"] = candidate.get("abstract") or story.get("narration", "")
        raw_keywords = story.get("keywords") or candidate.get("keywords") or []
        story["keywords"] = [str(word).strip() for word in raw_keywords if str(word).strip()][:6]
        print(
            f"  story-{index + 1}: figure={'yes' if image else 'no'} "
            f"authors={len(story['authors'])} institutions={len(institutions)}"
        )
    (out / "script.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    print("[4/6] narration")
    intro = {**data["intro"], "agenda": [story["heading"] for story in data["stories"]]}
    sections: list[tuple[str, dict]] = [("intro", intro)]
    for story_index, story in enumerate(data["stories"]):
        story["fields"] = normalize_fields(story)
        for field_index, field in enumerate(story["fields"]):
            sections.append(
                (
                    f"story-{story_index + 1}-{field_index + 1}",
                    {
                        **story,
                        "narration": f"{field['label']}. {field['text']}",
                        "fields": story["fields"],
                        "current_field": field["key"],
                        "story_index": story_index,
                    },
                )
            )
    outro = {**data["outro"], "references": sources}
    sections.append(("outro", outro))
    (out / "script.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.skip_video:
        print("skip-video set; stopping after script")
        return
    audio_paths: list[tuple[str, dict, Path, Path]] = []
    for stem, section in sections:
        text = section.get("narration", "").strip()
        if not text:
            continue
        audio, subtitle = asyncio.run(render_audio(text, work, stem))
        audio_paths.append((stem, section, audio, subtitle))
        print(f"  {stem}: {duration(audio):.1f}s")
    total_seconds = sum(duration(audio) for _, _, audio, _ in audio_paths)
    print(f"[tts] total {total_seconds:.1f}s")

    audio_target = max(60.0, args.target_seconds - 0.6 * len(audio_paths)) if args.target_seconds > 0 else 0
    if audio_target and total_seconds > audio_target * 1.02:
        rate_percent = max(0, min(30, round((total_seconds / audio_target - 1) * 100)))
        rate = f"{rate_percent:+d}%"
        print(f"[tts] speeding up to {rate} for a {args.target_seconds}s video target")
        audio_paths = []
        for stem, section in sections:
            text = section.get("narration", "").strip()
            if not text:
                continue
            audio, subtitle = asyncio.run(render_audio(text, work, stem, rate))
            audio_paths.append((stem, section, audio, subtitle))
        total_seconds = sum(duration(audio) for _, _, audio, _ in audio_paths)
        print(f"[tts] retimed total {total_seconds:.1f}s")

    print("[4/6] whiteboard slides")
    slides: list[tuple[str, dict, Path, Path, Path]] = []
    for _index, (stem, section, audio, subtitle) in enumerate(audio_paths):
        kind = "intro" if stem == "intro" else "outro" if stem == "outro" else "story"
        story_index = section.get("story_index", 0)
        slide = render_slide(section, date_label=date_label, kind=kind, index=story_index, total=count, directory=work, stem=stem)
        slides.append((stem, section, audio, subtitle, slide))

    print("[5/6] segments")
    segments: list[Path] = []
    srt_parts: list[tuple[Path, float]] = []
    offset = 0.0
    for stem, _section, audio, subtitle, slide in slides:
        segment = work / f"{stem}.mp4"
        build_segment(slide, audio, segment)
        segments.append(segment)
        if subtitle.exists():
            srt_parts.append((subtitle, offset))
        offset += duration(segment)
    merged = out / "episode-raw.mp4"
    concatenate(segments, merged)
    full_srt = out / "captions.srt"
    merge_srt(srt_parts, full_srt)
    captions = work / "captions.ass"
    write_ass(full_srt, captions)
    final = out / f"AI-Breakfast-{args.date}.mp4"
    try:
        burn_subtitles(merged, captions, final)
    except Exception as exc:
        print(f"[subs] burn failed, keeping raw video: {exc}")
        shutil.copyfile(merged, final)
    print(f"[video] {final} ({duration(final):.1f}s)")

    description_lines = [
        f"{data['episode_title']}",
        "",
        "Three arXiv papers from the last 24 hours, explained like a morning whiteboard stand-up.",
        "",
        "Daily page: https://0x0addc001.github.io/AINews/",
        "",
        "Papers:",
    ]
    for index, source in enumerate(sources, 1):
        description_lines.append(f"{index}. {source['title']} ({source['source']}) - {source['url']}")
    description_lines += [
        "",
        "Code and daily archive: https://github.com/0x0addc001/AINews",
        "Daily page: https://0x0addc001.github.io/AINews/",
        "",
        "Generated by AINews.",
        "",
        "#AI #MachineLearning #TechNews",
    ]
    description = "\n".join(description_lines)
    (out / "description.txt").write_text(description, encoding="utf-8")
    (out / "manifest.json").write_text(
        json.dumps({"date": args.date, "video": str(final), "duration": duration(final), "sources": sources}, indent=2),
        encoding="utf-8",
    )

    print("[6/6] youtube")
    thumbnail = out / "youtube-thumbnail.jpg"
    intro_slide = work / "intro.png"
    if intro_slide.exists():
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(intro_slide),
             "-vf", "scale=1280:720", "-q:v", "2", str(thumbnail)],
            check=False,
        )
    url = upload_youtube(final, data["episode_title"], description, args.privacy, thumbnail)
    if url:
        (out / "youtube-url.txt").write_text(url + "\n", encoding="utf-8")
        print(f"[youtube] {url}")
    else:
        print("[youtube] skipped or failed; local episode is ready")


if __name__ == "__main__":
    main()
