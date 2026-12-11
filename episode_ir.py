#!/usr/bin/env python3
"""Export one AINews episode as a stable Episode IR.

The newsroom owns this object.  A future VideoAgent adapter consumes it to
build the Chloe host + slide timeline without importing arXiv code.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_episode_ir(episode: Path) -> dict:
    script_path = episode / "script.json"
    if not script_path.is_file():
        raise SystemExit(f"Missing script: {script_path}")
    script = json.loads(script_path.read_text(encoding="utf-8"))
    sources = []
    sources_path = episode / "sources.json"
    if sources_path.is_file():
        sources = json.loads(sources_path.read_text(encoding="utf-8"))
    source_by_url = {
        str(item.get("url", "")): item
        for item in sources
        if isinstance(item, dict)
    }
    papers = []
    for index, story in enumerate(script.get("stories", []), 1):
        source = source_by_url.get(str(story.get("url", "")), {})
        papers.append(
            {
                "index": index,
                "paper_id": source.get("paper_id") or story.get("paper_id"),
                "title": story.get("heading", ""),
                "url": story.get("url", ""),
                "abstract": story.get("abstract", ""),
                "fields": story.get("fields", []),
                "keywords": story.get("keywords", []),
                "authors": story.get("authors", []),
                "institutions": story.get("institutions", []),
                "image": f"work/story-{index}-news.jpg"
                if (episode / "work" / f"story-{index}-news.jpg").is_file()
                else None,
                "slide_stems": [
                    f"story-{index}-{field_index}"
                    for field_index in range(1, len(story.get("fields", [])) + 1)
                ],
            }
        )
    youtube = None
    youtube_path = episode / "youtube-url.txt"
    if youtube_path.is_file():
        youtube = youtube_path.read_text(encoding="utf-8").strip()
    video = next(iter(sorted(episode.glob("AI-Breakfast-*.mp4"))), None)
    return {
        "version": 1,
        "kind": "ainews.episode",
        "date": episode.name,
        "title": script.get("episode_title", f"AI Breakfast - {episode.name}"),
        "intro": script.get("intro", {}),
        "papers": papers,
        "outro": script.get("outro", {}),
        "media": {
            "video": video.name if video else None,
            "youtube": youtube,
            "thumbnail": "youtube-thumbnail.jpg"
            if (episode / "youtube-thumbnail.jpg").is_file()
            else None,
            "captions": "captions.srt" if (episode / "captions.srt").is_file() else None,
        },
        "host": {
            "character": "chloe-lin",
            "intro_reference": "chloe-50",
            "intro_duration": 45,
            "pip_position": "top-right",
        },
    }


def write_episode_ir(episode: Path) -> Path:
    target = episode / "episode-ir.json"
    target.write_text(
        json.dumps(build_episode_ir(episode), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return target


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--episode", type=Path, required=True)
    args = parser.parse_args()
    target = write_episode_ir(args.episode)
    print(target)


if __name__ == "__main__":
    main()
