#!/usr/bin/env python3
"""Build the AINews GitHub Pages site from local episode metadata."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
GIT = os.environ.get("GIT_BINARY", "")
if not GIT:
    bundled = Path("/Applications/GitHub Desktop.app/Contents/Resources/app/git/bin/git")
    GIT = str(bundled) if bundled.is_file() else (shutil.which("git") or "git")
EPISODES = ROOT / "episodes"
DOCS = ROOT / "docs"
SITE_URL = "https://0x0addc001.github.io/AINews"
REPO_URL = "https://github.com/0x0addc001/AINews"


def load_json(path: Path) -> dict | list:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def episode_dirs() -> list[Path]:
    if not EPISODES.exists():
        return []
    return sorted(
        [path for path in EPISODES.iterdir() if path.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.name)],
        reverse=True,
    )


def youtube_id(path: Path) -> str | None:
    if not path.exists():
        return None
    value = path.read_text(encoding="utf-8").strip()
    if "youtu.be/" in value:
        return value.split("youtu.be/", 1)[1].split("?", 1)[0].strip("/")
    parsed = urlparse(value)
    return parse_qs(parsed.query).get("v", [None])[0]


def clean_description(path: Path) -> str:
    if not path.exists():
        return ""
    lines = path.read_text(encoding="utf-8").splitlines()
    paragraphs: list[str] = []
    current: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.lower().startswith("papers:") or stripped.startswith("1. "):
            break
        if not stripped:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        if stripped.startswith(("AI Breakfast", "AI Morning Brief")) or stripped.lower().startswith("daily page:"):
            continue
        current.append(stripped)
    if current:
        paragraphs.append(" ".join(current))
    return " ".join(paragraphs).strip()


def highlight_html(text: str, keywords: list[str]) -> str:
    """Leave text unhighlighted; kept as the single formatting entry point."""
    return html.escape(re.sub(r"[*`]", "", text or "").strip())

def short_authors(authors: list[str]) -> str:
    authors = [name for name in authors if name]
    if len(authors) > 4:
        return ", ".join(authors[:4]) + ", et al."
    return ", ".join(authors)


def paper_id(url: str) -> str:
    match = re.search(r"/abs/([^/?#]+)", url)
    return match.group(1) if match else re.sub(r"\W+", "-", url)[-80:]


def cache_paper_text(episode: dict) -> None:
    target_dir = DOCS / "data" / "papers"
    target_dir.mkdir(parents=True, exist_ok=True)
    for story in episode["stories"]:
        identifier = paper_id(story.get("url", ""))
        story["paper_id"] = identifier
        target = target_dir / f"{identifier}.json"
        if target.exists():
            continue
        sections: list[dict] = []
        try:
            request = urllib.request.Request(
                f"https://arxiv.org/html/{identifier}",
                headers={"User-Agent": "AINews/1.0"},
            )
            with urllib.request.urlopen(request, timeout=25) as response:
                page_html = response.read().decode("utf-8", "ignore")
            blocks = re.findall(r"<(h[1-4]|p)[^>]*>(.*?)</\1>", page_html, flags=re.IGNORECASE | re.DOTALL)
            current_heading = "Paper"
            for tag, block in blocks:
                text = re.sub(r"<[^>]+>", " ", block)
                text = re.sub(r"\s+", " ", html.unescape(text)).strip()
                if tag.lower().startswith("h"):
                    current_heading = text[:160]
                    continue
                if len(text) < 60 or text.lower().startswith(("figure", "table")):
                    continue
                sections.append({"heading": current_heading, "text": text[:1600]})
                if len(sections) >= 160:
                    break
        except Exception as exc:
            print(f"[paper-text] {identifier}: {exc}")
        if not sections:
            sections = [{"heading": "Abstract", "text": story.get("abstract", "")}]
        payload = {
            "id": identifier,
            "title": story.get("heading", ""),
            "authors": story.get("authors", []),
            "institutions": story.get("institutions", []),
            "url": story.get("url", ""),
            "abstract": story.get("abstract", ""),
            "sections": sections,
        }
        target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


FIELD_LABELS = [
    ("problem", "Problem"),
    ("insight", "Insight"),
    ("inputs", "Inputs"),
    ("outputs", "Outputs"),
    ("why_selected", "Why recommend"),
]


def story_fields(story: dict) -> list[dict]:
    existing = story.get("fields") or []
    if isinstance(existing, list) and existing and all(isinstance(item, dict) for item in existing):
        by_key = {item.get("key"): item.get("text", "") for item in existing}
        values = {key: str(story.get(key, "")).strip() or str(by_key.get(key, "")).strip() for key, _label in FIELD_LABELS}
    else:
        values = {key: str(story.get(key, "")).strip() for key, _label in FIELD_LABELS}
    beats = story.get("beats") or []
    abstract = str(story.get("abstract", "")).strip()
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", abstract) if part.strip()]
    values["problem"] = values["problem"] or (beats[0].get("narration", "") if beats else " ".join(sentences[:1]))
    values["insight"] = values["insight"] or (beats[0].get("narration", "") if beats else " ".join(sentences[:1]))
    values["inputs"] = values["inputs"] or "The approach takes the paper's task and data as input."
    values["outputs"] = values["outputs"] or "It produces a method and evaluated results for that task."
    values["why_selected"] = values["why_selected"] or (beats[-1].get("narration", "") if beats else " ".join(sentences[1:3]))
    return [{"key": key, "label": label, "text": values[key]} for key, label in FIELD_LABELS]


def parse_episode(path: Path) -> dict:
    script = load_json(path / "script.json")
    sources = load_json(path / "sources.json")
    stories = []
    for index, story in enumerate(script.get("stories", [])):
        stories.append(
            {
                "heading": story.get("heading", ""),
                "authors": story.get("authors", []),
                "institutions": story.get("institutions", []),
                "abstract": story.get("abstract", ""),
                "fields": story_fields(story),
                "keywords": story.get("keywords", []),
                "url": story.get("url", ""),
                "image": f"assets/episodes/{path.name}/story-{index + 1}.jpg",
                "has_image": (path / "work" / f"story-{index + 1}-news.jpg").exists(),
            }
        )
    return {
        "date": path.name,
        "date_label": datetime.strptime(path.name, "%Y-%m-%d").strftime("%B %d, %Y"),
        "title": (script.get("episode_title") or f"AI Breakfast - {path.name}")
        .replace("AI Morning Brief", "AI Breakfast")
        .replace("AI MORNING BRIEF", "AI BREAKFAST"),
        "description": clean_description(path / "description.txt"),
        "edition": str(script.get("edition", "")).strip(),
        "youtube_id": youtube_id(path / "youtube-url.txt"),
        "playlist": (path / "youtube-playlist.txt").read_text(encoding="utf-8").strip()
        if (path / "youtube-playlist.txt").exists()
        else "",
        "stories": stories,
        "sources": sources,
    }


def copy_images(episodes: list[dict]) -> None:
    assets = DOCS / "assets" / "episodes"
    for episode in episodes:
        target_dir = assets / episode["date"]
        target_dir.mkdir(parents=True, exist_ok=True)
        for index, story in enumerate(episode["stories"], 1):
            source = EPISODES / episode["date"] / "work" / f"story-{index}-news.jpg"
            if source.exists():
                shutil.copyfile(source, target_dir / f"story-{index}.jpg")
            else:
                story["has_image"] = False


def cards_html(episode: dict) -> str:
    cards = []
    for index, story in enumerate(episode["stories"], 1):
        image = (
            f'<img class="paper-image" src="{html.escape(story["image"])}" alt="">'
            if story.get("has_image")
            else ""
        )
        keywords = '<strong class="keyword-label">Keywords:</strong>' + "".join(
            f'<span class="keyword-tag k{index % 6}"># {html.escape(word)}</span>'
            for index, word in enumerate(story.get("keywords", []))
        )
        fields_html = "".join(
            f'<div class="paper-field"><strong>{html.escape(field.get("label", ""))}:</strong> {highlight_html(field.get("text", ""), story.get("keywords", []))}</div>'
            for field in story.get("fields", [])
        )
        cards.append(
            f'''<article class="paper" id="paper-{episode["date"]}-{index}">
  {image}
  <div class="paper-copy">
    <h3>{html.escape(story["heading"])}</h3>
    <p class="meta"><strong>Authors:</strong> {html.escape(short_authors(story.get("authors", [])) or "Not listed in the paper")}</p>
    <p class="meta"><strong>Institutions:</strong> {html.escape(" · ".join(story.get("institutions", [])) or "Not listed in the paper")}</p>
    <div class="paper-fields">{fields_html}</div>
    <div class="keywords">{keywords}</div>
    <div class="paper-actions">
      <button class="ask-ai" type="button" data-paper="{html.escape(story.get("paper_id", ""))}" data-title="{html.escape(story["heading"])}"><span class="ai-spark" aria-hidden="true"><svg viewBox="0 0 24 24" width="15" height="15"><defs><linearGradient id="aiGrad" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse"><stop stop-color="#4facff"/><stop offset="1" stop-color="#8f6bff"/></linearGradient></defs><path fill="url(#aiGrad)" d="M12 1.8l2.35 7.85L22.2 12l-7.85 2.35L12 22.2l-2.35-7.85L1.8 12l7.85-2.35z"/></svg></span><span>Ask AI</span></button>
      <a class="paper-link" href="{html.escape(story.get("url", ""))}" target="_blank" rel="noopener noreferrer">Read on arXiv →</a>
    </div>
  </div>
</article>'''
        )
    return "\n".join(cards)


def search_index(episodes: list[dict]) -> dict:
    items = []
    for episode in episodes:
        for index, story in enumerate(episode.get("stories", []), 1):
            items.append(
                {
                    "date": episode["date"],
                    "date_label": episode["date_label"],
                    "episode_title": episode["title"],
                    "episode_url": f"episodes/{episode['date']}.html",
                    "anchor": f"paper-{episode['date']}-{index}",
                    "title": story.get("heading", ""),
                    "url": story.get("url", ""),
                    "abstract": story.get("abstract", ""),
                    "fields": [
                        {"label": field.get("label", ""), "text": field.get("text", "")}
                        for field in story.get("fields", [])
                    ],
                    "keywords": story.get("keywords", []),
                    "authors": story.get("authors", []),
                    "institutions": story.get("institutions", []),
                }
            )
    return {"version": 1, "generated_at": datetime.now().isoformat(), "items": items}


def archive_html(episodes: list[dict], prefix: str) -> str:
    rows = []
    for episode in episodes:
        video = (
            f'<span class="live-dot"></span> YouTube'
            if episode["youtube_id"]
            else "Video pending"
        )
        papers = "".join(
            f'<li><a class="archive-paper" href="{prefix}episodes/{episode["date"]}.html#paper-{episode["date"]}-{index}" '
            f'title="Open this paper in the brief">{html.escape(story.get("heading", ""))}</a>'
            f'<span class="archive-paper-meta">{html.escape(" · ".join(story.get("keywords", [])[:3]))}</span></li>'
            for index, story in enumerate(episode.get("stories", []), 1)
        )
        rows.append(
            f'<details class="archive-item">'
            f'<summary class="archive-row">'
            f'<span>{html.escape(episode["date_label"])}</span>'
            f'<span>{html.escape(episode["title"])}</span>'
            f'<span class="status">{video}</span>'
            f'</summary>'
            f'<div class="archive-papers"><ol>{papers}</ol>'
            f'<a class="archive-open" href="{prefix}episodes/{episode["date"]}.html">Open full brief →</a>'
            f'</div></details>'
        )
    return "\n".join(rows)


def video_html(episode: dict) -> str:
    if episode.get("youtube_id"):
        return (
            f'<div class="video-frame"><iframe src="https://www.youtube.com/embed/{episode["youtube_id"]}" '
            'title="AI Breakfast" allow="accelerometer; autoplay; clipboard-write; encrypted-media; '
            'gyroscope; picture-in-picture" allowfullscreen></iframe></div>'
        )
    return '<div class="video-missing">Today’s YouTube upload is still pending.</div>'


def page(episode: dict, episodes: list[dict], *, prefix: str) -> str:
    playlist = f'<a href="{html.escape(episode["playlist"])}">YouTube playlist</a>' if episode.get("playlist") else ""
    edition = (
        f'<span class="edition-badge">NEW · {html.escape(episode["edition"])} EDITION</span>'
        if episode.get("edition")
        else ""
    )
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AINews</title>
<meta name="description" content="{html.escape(episode["description"][:160])}">
<link rel="icon" href="{prefix}assets/favicon.svg" type="image/svg+xml">
<link rel="alternate" type="application/rss+xml" href="{prefix}feed.xml">
<link rel="stylesheet" href="{prefix}assets/site.css">
</head>
<body data-prefix="{prefix}">
<header class="nav">
  <div class="brand-group">
    <a class="brand" href="{prefix}index.html"><span class="brand-mark">✦</span> AINews</a>
  </div>
  <div class="search-shell" role="search">
    <label class="sr-only" for="site-search">Search papers</label>
    <span class="search-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg></span>
    <input id="site-search" type="search" placeholder="Search the morning archive — papers, authors, keywords…" autocomplete="off" aria-controls="search-results" aria-expanded="false">
    <div id="search-results" class="search-results" aria-live="polite"></div>
  </div>
  <nav class="nav-links">
    <button class="subscribe-open following-count" type="button" aria-haspopup="dialog">Subscriptions</button>
    <a href="{prefix}index.html#archive">Archive</a>
    <a href="{REPO_URL}">GitHub</a>
  </nav>
</header>
<main>
  <section class="hero">
    <p class="eyebrow">DAILY ARXIV BRIEF · {html.escape(episode["date_label"])}</p>
    {edition}
    <h1>{html.escape(episode["title"])}</h1>
    <p class="lede">{html.escape(episode["description"])}</p>
    {video_html(episode)}
    <p class="video-links">{playlist} <span>·</span> <a href="{prefix}index.html">Latest episode</a></p>
  </section>
  <section class="papers">
    <p class="eyebrow">IN THIS BRIEF</p>
    <h2>The papers</h2>
    {cards_html(episode)}
  </section>
  <section class="archive" id="archive">
    <p class="eyebrow">ARCHIVE</p>
    <h2>Previous mornings</h2>
    {archive_html(episodes, prefix)}
  </section>
</main>
<div class="chat-overlay" id="chat-overlay" aria-hidden="true"></div>
<aside class="chat-drawer" id="chat-drawer" aria-hidden="true">
  <div class="chat-head">
    <strong>Ask the paper</strong>
    <button class="chat-close" type="button" aria-label="Close chat">×</button>
  </div>
  <div class="chat-tabs" id="chat-tabs"></div>
  <div class="chat-body" id="chat-body">
    <p class="chat-empty">Open a paper and ask a question. Answers are extracted from the paper text.</p>
  </div>
  <form class="chat-form" id="chat-form">
    <input id="chat-input" placeholder="Ask about the method, results, limitations…" autocomplete="off">
    <button type="submit">Send</button>
  </form>
</aside>
<div class="subscribe-modal" id="subscribe-modal" aria-hidden="true">
  <div class="subscribe-card" role="dialog" aria-modal="true" aria-labelledby="subscribe-title">
    <div class="subscribe-head">
      <div class="subscribe-symbol">✦</div>
      <div class="subscribe-heading">
        <p class="eyebrow">YOUR AI BREAKFAST</p>
        <h2 id="subscribe-title">Follow arXiv topics</h2>
      </div>
      <button class="modal-close" id="subscribe-close" type="button" aria-label="Close">×</button>
    </div>
    <p class="subscribe-copy">Pick the arXiv categories you care about. <strong>cs</strong> means Computer Science, <strong>stat</strong> means Statistics; the rest of each code is the subfield. Your choice is saved in this browser. <span class="topic-count" id="topic-count">None selected</span></p>
    <div class="topic-grid" id="topic-grid"></div>
    <div class="rss-card">
      <div class="rss-mark">RSS</div>
      <div class="rss-copy">
        <strong>Prefer a reader?</strong>
        <p>RSS is a simple feed of new episodes. Paste this URL into Feedly, Inoreader, NetNewsWire or any RSS reader and new briefs arrive automatically — no email needed.</p>
        <div class="rss-url-row"><code id="rss-url"></code><button class="copy-rss" id="copy-rss" type="button">Copy</button></div>
      </div>
    </div>
    <div class="subscribe-foot">
      <span class="saved-note">Saved locally in this browser</span>
      <div class="subscribe-actions">
        <button class="subscribe-cancel" id="subscribe-cancel" type="button">Cancel</button>
        <button class="subscribe-save" id="subscribe-save" type="button">Save preferences</button>
      </div>
    </div>
  </div>
</div>
<footer>
  <span>AINews · a daily three-paper arXiv brief</span>
  <a href="{REPO_URL}">github.com/0x0addc001/AINews</a>
</footer>
<script src="{prefix}assets/chat-config.js"></script>
<script src="{prefix}assets/site.js" defer></script>
</body>
</html>'''


def build() -> None:
    episodes = [parse_episode(path) for path in episode_dirs()]
    DOCS.mkdir(parents=True, exist_ok=True)
    (DOCS / "episodes").mkdir(exist_ok=True)
    (DOCS / "assets").mkdir(exist_ok=True)
    (DOCS / ".nojekyll").write_text("", encoding="utf-8")
    if episodes:
        copy_images(episodes)
        for episode in episodes:
            cache_paper_text(episode)
        latest = episodes[0]
        (DOCS / "index.html").write_text(page(latest, episodes, prefix=""), encoding="utf-8")
        for episode in episodes:
            (DOCS / "episodes" / f"{episode['date']}.html").write_text(
                page(episode, episodes, prefix="../"), encoding="utf-8"
            )
        (DOCS / "feed.xml").write_text(rss(episodes), encoding="utf-8")
        (DOCS / "assets" / "search-index.json").write_text(
            json.dumps(search_index(episodes), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"[site] {len(episodes)} episode(s), latest {latest['date']}")
    else:
        (DOCS / "index.html").write_text("<h1>AINews</h1><p>No episodes yet.</p>", encoding="utf-8")
        print("[site] no episodes")


def rss(episodes: list[dict]) -> str:
    items = []
    for episode in episodes[:30]:
        link = f"{SITE_URL}/episodes/{episode['date']}.html"
        items.append(
            f"<item><title>{html.escape(episode['title'])}</title>"
            f"<link>{link}</link><guid>{link}</guid>"
            f"<pubDate>{datetime.strptime(episode['date'], '%Y-%m-%d').strftime('%a, %d %b %Y 00:00:00 +0000')}</pubDate>"
            f"<description>{html.escape(episode['description'][:500])}</description></item>"
        )
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>AINews</title><link>{SITE_URL}/</link><description>Daily arXiv AI paper briefs</description>{"".join(items)}</channel></rss>'


def publish() -> None:
    # Pack loose objects before pushing. GitHub rejects large loose-object
    # pushes when a repository has never been repacked.
    subprocess.run([GIT, "gc", "--quiet"], cwd=ROOT, check=False)
    subprocess.run([GIT, "add", "docs"], cwd=ROOT, check=True)
    diff = subprocess.run([GIT, "diff", "--cached", "--quiet"], cwd=ROOT)
    if diff.returncode == 0:
        print("[site] no site changes to publish")
        return
    subprocess.run(
        [GIT, "commit", "-m", "chore(site): update episode page", "docs"],
        cwd=ROOT,
        check=True,
    )
    subprocess.run([GIT, "push", "origin", "main"], cwd=ROOT, check=True)
    print("[site] pushed")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    build()
    if args.publish:
        publish()


if __name__ == "__main__":
    main()
