# reels-capture

Capture Instagram reels, TikTok videos, and YouTube Shorts into Obsidian-ready markdown notes with full transcript, AI summary, and extracted key ideas.

**Status:** Production-ready pipeline. See setup instructions below.

## How it works

```
iPhone Share Sheet
      |
      |  POSTs URL + optional note via iOS Shortcut
      v
GitHub repository_dispatch event
      |
      v
GitHub Action (ubuntu-latest, free on public repos)
      |
      |  yt-dlp downloads audio (m4a, cookies for Instagram)
      |  Deepgram Nova-3 transcribes
      |  Claude Haiku 4.5 produces title, summary, key ideas, tags
      |  Commits markdown note to notes/reels/
      v
Obsidian Git plugin pulls notes/reels/ into vault (5 min interval)
      |
      v
Note appears in vault, searchable with Dataview
```

No always-on server. No paid hosting. GitHub Actions is free and unlimited on public repos.

## ⚠️ Privacy: this repo is your datastore

The workflow commits every captured note back into **this repo** (`notes/reels/`) and pushes it — that's how the Obsidian Git sync works. So if you fork this and run it on a **public** repo, every reel you capture, its URL, creator, transcript, and AI summary becomes **publicly visible** in your repo and its git history.

Decide before you capture anything:

- **Easiest — make your fork private.** GitHub Actions still gives you 2,000 free minutes/month (this pipeline uses ~5 min/run), capture and sync work unchanged, and nothing is public. Recommended unless you specifically want the notes public.
- **Keep code public, notes private — split it.** Keep a public copy as a framework showcase, and point the workflow at a *separate private notes repo*: in `capture.yml`, check out and push notes to the private repo using a PAT secret with write access to it, and configure Obsidian Git to pull that private repo. More setup, but your framework stays public while your captures stay private.

If you've already captured notes into a public repo and want them gone, untracking them isn't enough — they remain in git history. Purge with `git filter-repo` (or make the repo private) and force-push.

## Repo layout

```
reels-capture/
+-- .github/
|   +-- workflows/
|       +-- capture.yml         # repository_dispatch-triggered pipeline
|       +-- ci.yml              # ruff, mypy, pytest on push/PR
+-- src/
|   +-- capture.py              # the pipeline (normalise, download, transcribe, summarise, write)
+-- notes/
|   +-- reels/                  # output markdown files (synced via Obsidian Git)
|       +-- .archive/           # deduplication archive (downloaded.txt)
+-- tests/                      # pytest test suite, all external APIs mocked
+-- shortcuts/
|   +-- README.md               # iOS Shortcut build instructions + Obsidian setup
+-- scripts/
|   +-- refresh_cookies.md      # step-by-step Instagram cookie rotation guide
+-- requirements.txt
+-- requirements-dev.txt
+-- pyproject.toml
+-- .env.example
```

## Setup

### 1. Create a fine-grained GitHub PAT for the iOS Shortcut

1. GitHub Settings > Developer settings > Personal access tokens > Fine-grained tokens.
2. Repository access: `YOUR_USERNAME/obsidian-reels-capture` only.
3. Permissions: **Contents: Read and Write**, Metadata: Read (auto).
4. Store it in iOS Keychain (key name: `reels-capture-pat`), NOT hardcoded in the Shortcut.
   See `shortcuts/README.md` for the full Keychain storage instructions.

### 2. Build the iOS Shortcut

Follow the step-by-step guide in `shortcuts/README.md`.
The Shortcut appears in your iOS Share Sheet and POSTs to GitHub's `repository_dispatch` API.

### 3. Export Instagram cookies

Instagram blocks anonymous downloads from GitHub Actions IPs.
You must provide a valid session cookie file.

1. Install a cookies.txt browser extension (see `scripts/refresh_cookies.md`).
2. Log in to `instagram.com` and export cookies.
3. Keep the exported file -- you will paste its content into a repo secret next.

**Cookies expire after ~30-60 days.** Set a calendar reminder to rotate every 30 days.

### 4. Add repo secrets

In GitHub: Settings > Secrets and variables > Actions > New repository secret.

| Secret name | Value |
|-------------|-------|
| `DEEPGRAM_API_KEY` | Your Deepgram API key (nova-3, pay-as-you-go) |
| `ANTHROPIC_API_KEY` | Your Anthropic API key (Haiku 4.5) |
| `INSTAGRAM_COOKIES` | Full content of your exported `cookies.txt` file |

### 5. Set up Obsidian Git (desktop, recommended)

1. Install the "Obsidian Git" community plugin.
2. Plugin settings: Pull on startup - enabled; Pull interval - 5 minutes.
3. Configure it to pull from `YOUR_USERNAME/obsidian-reels-capture`.
4. Notes appear under `notes/reels/` within ~5 minutes of capture.

For iOS Obsidian, use Working Copy + the Obsidian iOS app (see `shortcuts/README.md` for details).
Treat iOS as read-only to avoid merge conflicts.

### 6. Capture your first reel

- Open a reel on Instagram iOS.
- Tap Share > Capture Reel.
- Optionally type a note and tap Done.
- You will see a "Reel queued" notification.
- Wait 30-120 seconds.
- A new markdown note appears in your vault under `notes/reels/`.

## Note format

Every captured reel produces a markdown file compatible with Obsidian's native properties and Dataview:

```
---
tags: [reels, instagram]
source: instagram
url: "https://www.instagram.com/reel/CXf8kLmn9Ab/"
creator: "natgeo"
captured_at: 2026-05-19T00:00:00+00:00
date: 2026-05-19
posted: 2026-05-18
duration_s: 45
transcript_confidence: 0.92
transcription_quality: good
status: complete
themes: ["Cub walks", "Serengeti habitat"]
note: null
---

# Lion cub first steps

**Summary:** A touching wildlife moment in the Serengeti...

**Key ideas:**
- Cub takes its first steps
- Serengeti habitat context

**Caption:**
> Incredible moment #wildlife #nature

**Transcript:**
> A lion cub takes its first steps...
```

### Dataview query

```dataview
TABLE creator, duration_s, captured_at
FROM #reels
WHERE transcription_quality = "good"
SORT date DESC
LIMIT 20
```

## Failure handling

- **Download fails:** A stub note with `status: failed` is committed so the event is recorded.
- **Instagram cookies expired:** The workflow automatically opens a GitHub issue titled "Instagram cookies expired".
- **Music-only reel:** Note is committed with `transcription_quality: music-only`. Claude is not called.
- **Duplicate reel:** Detected via yt-dlp `--download-archive` and a per-ID check. Silently skipped.
- **Claude rate limit:** 4 attempts with exponential backoff. Falls back to a note with "Rate limit -- summarise manually" if all fail.

## Local development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt

cp .env.example .env
# Fill in DEEPGRAM_API_KEY and ANTHROPIC_API_KEY

python -m src.capture --url "https://www.tiktok.com/@user/video/1234567890" --note "test"
```

## Running tests

```bash
pytest -q --cov=src --cov-report=term-missing
```

All external APIs are mocked. No live API calls are made during tests.

## Costs

At 120 reels/month with 60s average audio:

| Service | Calculation | Monthly |
|---------|-------------|---------|
| Deepgram Nova-3 pre-recorded | 120 min x $0.0077/min | $0.92 |
| Claude Haiku 4.5 | ~800 tokens in, ~400 out x 120 reels | $0.34 |
| GitHub Actions | Free (unlimited on public repos) | $0 |
| Storage (markdown only) | ~0.6 MB/month | $0 |
| **Total** | | **~$1.26/month** |

## Deferred (Level 3)

- Spaced-repetition review surface in Obsidian
- Theme-based Dataview queries
- Cross-source dedup (same idea from multiple reels)
- Optional: extract specific quotes vs. full transcript
