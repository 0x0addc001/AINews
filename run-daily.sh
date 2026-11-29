#!/usr/bin/env bash
set -euo pipefail

REPO="/Users/jerryli/Documents/GitHub/0x0addc001/AINews"
DATE="$(date +%F)"
OUT="$REPO/episodes/$DATE"
LOG="$HOME/Library/Logs/ainews-daily.log"
UV="$HOME/.local/bin/uv"
# Set to 1 once the YouTube OAuth token exists; missing credentials fail closed.
export DAILY_NEWS_UPLOAD="${DAILY_NEWS_UPLOAD:-1}"

export PATH="$HOME/.local/bin:$HOME/homebrew/bin:/Applications/Google Chrome.app/Contents/MacOS:$PATH"
mkdir -p "$OUT" "$(dirname "$LOG")"
cd "$REPO"

echo "=== $(date '+%F %T') daily AI brief $DATE ===" >> "$LOG"
"$UV" run \
  --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
  python "$REPO/pipeline.py" \
  --date "$DATE" \
  --out "$OUT" \
  --stories 5 \
  --target-seconds 300 >> "$LOG" 2>&1
python3 "$REPO/build_site.py" --publish >> "$LOG" 2>&1
echo "=== $(date '+%F %T') done ===" >> "$LOG"
