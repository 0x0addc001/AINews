# 每日 AI 晨会视频

每天 08:00 自动抓取 AI 新闻，生成一条约 5 分钟的英文白板讲解视频；开头先列今日目录，字幕烧进画面，选题附带真实链接。

## 流水线

1. **抓取**：只抓 arXiv `cs.AI` / `cs.LG` / `cs.CL` 过去 24 小时提交的论文；arXiv 周末安静时回退到最新一批 24 小时投稿，并在日志中说明。
2. **编辑**：调用 `services/api/.env` 中配置的 DashScope 兼容 LLM，选出 5 条，写 650–720 词口播稿；所有 URL 必须来自抓取候选集。
3. **配音**：Edge TTS `en-US-AndrewNeural` 男声；每个讲解节拍单独生成音频和 SRT，画面与声音逐拍对齐。
4. **白板**：Chrome headless 渲染 1920×1080 白板页，包含标题、开头的 5 条目录、`Authors:`、`Institutions:`、`Problem:`、`Insight:`、`Inputs:`、`Outputs:`、`Why recommend:`、`Keywords:`、`Link:`、论文方法/实验配图；标签与正文统一手写字体、蓝色、带冒号；结尾统一列 References。
5. **合成**：FFmpeg 拼接分段，烧入底部字幕，输出 1080p MP4，并保留 `captions.srt`、`description.txt`、`sources.json`。
6. **发布**：`run-daily.sh` 默认尝试上传 YouTube，并加入 `AI Morning Brief` playlist；没有 OAuth 凭据时只保留本地成片。

## 运行

```bash
cd ~/AINews
uv run --with httpx --with feedparser --with beautifulsoup4 --with edge-tts \
  python pipeline.py --date "$(date +%F)"
```

输出目录：`episodes/YYYY-MM-DD/`。

## 定时

launchd 任务 `com.ainews.daily` 每天 08:00 运行 `run-daily.sh`。Mac 睡眠时会在下次唤醒执行；关机不会补跑。

```bash
cp com.ainews.daily.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ainews.daily.plist
```

日志：`~/Library/Logs/ainews-daily.log`。

## YouTube

上传和 playlist 默认 public；playlist 标题 `AI Morning Brief`，首次上传自动创建。

需要一次性 OAuth：

```bash
uv run --with google-api-python-client --with google-auth-oauthlib \
  python scripts/upload-youtube.py --auth-only
```

在 Google Cloud 创建 Desktop-app OAuth client，启用 YouTube Data API v3，把 JSON 放到 `~/.config/videoagent/youtube-client.json`，再完成授权。Token 保存在 `~/.config/videoagent/youtube-token.json`，不会进入仓库。

## 限制

- 画面不出现人物立绘，纯白板讲解。
- 开启自动上传后默认 public，确认后再改 public。
- 字幕烧在底部条带；同时保留 `captions.srt`。
- 每页不再显示固定 footer；结尾统一列 5 篇论文标题和链接。
- 每期成本为一次 LLM 调用和 Edge TTS，不调用付费视频模型。
