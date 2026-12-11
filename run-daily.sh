#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
DATE="$(date +%F)"
OUT="$REPO/episodes/$DATE"
LOG="$HOME/Library/Logs/ainews-daily.log"
UV="$HOME/.local/bin/uv"
# Set to 1 once the YouTube OAuth token exists; missing credentials fail closed.
export DAILY_NEWS_UPLOAD="${DAILY_NEWS_UPLOAD:-1}"

export PATH="/Applications/GitHub Desktop.app/Contents/Resources/app/git/bin:$HOME/.local/bin:$HOME/homebrew/bin:/Applications/Google Chrome.app/Contents/MacOS:$PATH"
export GIT_EXEC_PATH="/Applications/GitHub Desktop.app/Contents/Resources/app/git/libexec/git-core"
export GIT_TEMPLATE_DIR="/Applications/GitHub Desktop.app/Contents/Resources/app/git/share/git-core/templates"
mkdir -p "$OUT" "$(dirname "$LOG")"
cd "$REPO"

echo "=== $(date '+%F %T') daily AI brief $DATE ===" >> "$LOG"
DOW="$(date +%u)"
if [ "$DOW" -ge 6 ]; then
  echo "=== weekend skip (arXiv has no Friday/Saturday announcement) ===" >> "$LOG"
  exit 0
fi
"$UV" run \
  --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
  python "$REPO/pipeline.py" \
  --date "$DATE" \
  --out "$OUT" \
  --stories 3 \
  --target-seconds 180 >> "$LOG" 2>&1
python3 "$REPO/episode_ir.py" --episode "$OUT" >> "$LOG" 2>&1
python3 "$REPO/build_site.py" --publish >> "$LOG" 2>&1
echo "=== $(date '+%F %T') done ===" >> "$LOG"
