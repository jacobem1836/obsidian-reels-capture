"""
reels-capture pipeline.

CLI: python -m capture --url <reel_url> [--note "optional note"] [--source-hint instagram|tiktok|youtube]

Stages:
  normalise_url  -> detect source, canonicalise URL
  extract_metadata -> yt-dlp --dump-json for caption, creator, post date
  download_audio -> yt-dlp audio extraction
  transcribe     -> Deepgram Nova-3 pre-recorded
  summarise      -> Claude Haiku 4.5 JSON output
  write_note     -> commit-ready markdown with frontmatter
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import UTC, datetime
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import anthropic
from deepgram import DeepgramClient
from dotenv import load_dotenv
from rich.console import Console

load_dotenv()

console = Console(stderr=True)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

NOTES_DIR = Path("notes/reels")
ARCHIVE_FILE = NOTES_DIR / ".archive" / "downloaded.txt"

DEEPGRAM_MODEL = "nova-3"
CLAUDE_MODEL = "claude-haiku-4-5-20251001"

# Quality thresholds (RESEARCH.md §8)
MIN_WORDS_FOR_SPEECH = 5
MIN_AVG_CONFIDENCE = 0.4

SYSTEM_PROMPT = """\
You are a concise research note assistant. Given a social media video transcript, extract:
1. A short descriptive title (under 10 words, no punctuation at end)
2. A 2-3 sentence summary of the main point
3. 3-5 key ideas as short bullet phrases
4. 3-7 relevant tags (single words or short hyphenated phrases, lowercase)

Respond ONLY with valid JSON matching this schema exactly:
{
  "title": "<string>",
  "summary": "<string>",
  "key_ideas": ["<string>", ...],
  "tags": ["<string>", ...]
}

No markdown fences, no extra keys, no commentary.
"""

IMAGE_SYSTEM_PROMPT = """\
You are a concise research note assistant. Given an image from a social media post
(and any caption text), extract:
1. A short descriptive title (under 10 words, no punctuation at end)
2. A 2-3 sentence summary of what the image shows and its main point
3. 3-5 key ideas or takeaways as short bullet phrases
4. 3-7 relevant tags (single words or short hyphenated phrases, lowercase)

Respond ONLY with valid JSON matching this schema exactly:
{
  "title": "<string>",
  "summary": "<string>",
  "key_ideas": ["<string>", ...],
  "tags": ["<string>", ...]
}

No markdown fences, no extra keys, no commentary.
"""

# Image post handling (RESEARCH.md: pipeline is audio-first; photo posts have no
# audio, so they are fetched as an image and described with Claude vision).
# yt-dlp cannot extract Instagram photo posts ("No video formats found"), so the
# image is pulled from the post page's og:image meta tag instead.
_BROWSER_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
_IMAGE_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

# ---------------------------------------------------------------------------
# URL normalisation
# ---------------------------------------------------------------------------


def normalise_url(url: str) -> dict[str, str]:
    """Detect source platform and canonicalise the URL.

    Returns a dict with keys: url (canonical), source (instagram|tiktok|youtube).
    """
    url = url.strip()
    parsed = urlparse(url)
    host = parsed.netloc.lower().lstrip("www.")

    if "instagram.com" in host:
        source = "instagram"
        # Strip tracking params (?igshid=..., ?igsh=...)
        clean = _strip_tracking_params(url, keep_path=True, allowed_params=set())
        # Normalise /p/ shorthand to /reel/ if possible (leave as-is -- yt-dlp handles both)
        canonical = clean
    elif "tiktok.com" in host or "vm.tiktok.com" in host:
        source = "tiktok"
        # vm.tiktok.com short links -- leave as-is, yt-dlp resolves them
        canonical = url
    elif "youtube.com" in host or "youtu.be" in host:
        source = "youtube"
        canonical = _normalise_youtube(url)
    else:
        # Unknown source -- pass through and let yt-dlp decide
        source = "unknown"
        canonical = url

    return {"url": canonical, "source": source}


def _strip_tracking_params(url: str, keep_path: bool, allowed_params: set[str]) -> str:
    parsed = urlparse(url)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    filtered = {k: v for k, v in qs.items() if k in allowed_params}
    new_query = urlencode(filtered, doseq=True)
    clean = parsed._replace(query=new_query, fragment="")
    return urlunparse(clean)


def _normalise_youtube(url: str) -> str:
    """Normalise youtu.be/<id> and /shorts/<id> to standard watch URL."""
    parsed = urlparse(url)
    host = parsed.netloc.lower().lstrip("www.")

    if host == "youtu.be":
        video_id = parsed.path.lstrip("/").split("/")[0]
        return f"https://www.youtube.com/watch?v={video_id}"

    if "/shorts/" in parsed.path:
        video_id = parsed.path.split("/shorts/")[1].split("/")[0]
        return f"https://www.youtube.com/watch?v={video_id}"

    # Strip tracking params from regular watch URLs
    qs = parse_qs(parsed.query, keep_blank_values=True)
    allowed = {"v", "t"}
    filtered = {k: v for k, v in qs.items() if k in allowed}
    new_query = urlencode(filtered, doseq=True)
    return urlunparse(parsed._replace(query=new_query, fragment=""))


# ---------------------------------------------------------------------------
# Metadata extraction
# ---------------------------------------------------------------------------


def extract_metadata(url: str, work_dir: Path) -> dict[str, Any]:
    """Run yt-dlp --skip-download --dump-json and return parsed metadata.

    Returns a dict with keys: id, uploader_id, duration, title, description, upload_date.
    On failure, returns a dict with error key set.
    """
    cmd = [
        "yt-dlp",
        "--skip-download",
        "--dump-json",
        "--no-playlist",
        "--no-warnings",
        "--socket-timeout",
        "30",
        url,
    ]

    cookies_path = os.environ.get("INSTAGRAM_COOKIES_PATH")
    if cookies_path and Path(cookies_path).exists():
        cmd = cmd[:1] + ["--cookies", cookies_path] + cmd[1:]

    console.log(f"[dim]extract_metadata: {url}[/dim]")

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(work_dir),
    )

    if result.returncode != 0:
        error_msg = result.stderr.strip()
        console.log(f"[yellow]yt-dlp metadata failed: {error_msg}[/yellow]")
        return {"error": error_msg, "id": None, "uploader_id": "unknown", "duration": 0}

    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError) as exc:
        return {"error": str(exc), "id": None, "uploader_id": "unknown", "duration": 0}

    return {
        "id": data.get("id"),
        "uploader_id": data.get("uploader_id") or data.get("uploader") or "unknown",
        "duration": int(data.get("duration") or 0),
        "title": data.get("title") or "",
        "description": data.get("description") or "",
        "upload_date": data.get("upload_date"),  # YYYYMMDD string or None
    }


# ---------------------------------------------------------------------------
# Audio download
# ---------------------------------------------------------------------------


def download_audio(url: str, source: str, work_dir: Path) -> Path:
    """Download audio-only using yt-dlp.

    Uses INSTAGRAM_COOKIES_PATH env var for Instagram sources.
    Maintains a download archive at ARCHIVE_FILE for deduplication.
    Returns the Path to the downloaded .m4a file.
    Raises RuntimeError on failure.
    """
    # Absolute path: yt-dlp runs with cwd=work_dir, so a relative archive path
    # would resolve under the temp dir (which does not exist) and fail with Errno 2.
    archive_path = ARCHIVE_FILE.resolve()
    archive_path.parent.mkdir(parents=True, exist_ok=True)

    output_template = str(work_dir / "reel_%(id)s.%(ext)s")

    cmd = [
        "yt-dlp",
        "--extract-audio",
        "--audio-format",
        "m4a",
        "--audio-quality",
        "0",
        "--no-playlist",
        "--max-filesize",
        "50m",
        "--socket-timeout",
        "30",
        "--retries",
        "3",
        "--sleep-requests",
        "2",
        "--no-warnings",
        "--download-archive",
        str(archive_path),
        "-o",
        output_template,
        url,
    ]

    cookies_path = os.environ.get("INSTAGRAM_COOKIES_PATH")
    if source == "instagram" or (source == "unknown" and cookies_path):
        if cookies_path and Path(cookies_path).exists():
            cmd = cmd[:1] + ["--cookies", cookies_path] + cmd[1:]

    console.log(f"[dim]download_audio: source={source} url={url}[/dim]")

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(work_dir),
    )

    if result.returncode != 0:
        stderr = result.stderr.strip()
        _detect_auth_failure(stderr)
        raise RuntimeError(f"yt-dlp download failed: {stderr}")

    # Find the downloaded file
    audio_files = list(work_dir.glob("reel_*.m4a"))
    if not audio_files:
        # yt-dlp may have skipped due to archive (already downloaded)
        raise RuntimeError("No audio file found after download -- may be a duplicate (archive hit)")

    # Return most recently modified
    return max(audio_files, key=lambda p: p.stat().st_mtime)


def _detect_auth_failure(stderr: str) -> None:
    """Raise a specific AuthExpiredError if the stderr indicates cookie/auth failure."""
    auth_patterns = [
        "login required",
        "not available",
        "rate-limit reached",
        "cookies",
        "403",
        "401",
    ]
    lower = stderr.lower()
    if any(pat in lower for pat in auth_patterns):
        raise AuthExpiredError(f"Instagram auth failure (cookies may be expired): {stderr}")


class AuthExpiredError(RuntimeError):
    """Raised when yt-dlp fails due to expired or missing authentication cookies."""


def _is_no_video_error(message: str) -> bool:
    """True if a yt-dlp error indicates the post is a photo (no video stream)."""
    low = message.lower()
    return "no video formats" in low or "no video could be found" in low


def _fetch_og_image_url(post_url: str, cookies_path: str | None) -> str | None:
    """Fetch the post page and return its og:image URL (the post's image)."""
    jar = MozillaCookieJar()
    if cookies_path and Path(cookies_path).exists():
        try:
            jar.load(cookies_path, ignore_discard=True, ignore_expires=True)
        except OSError:
            pass

    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    req = urllib.request.Request(post_url, headers={"User-Agent": _BROWSER_UA})
    with opener.open(req, timeout=30) as resp:  # noqa: S310 (trusted post URL)
        html = resp.read().decode("utf-8", errors="replace")

    for pattern in (
        r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"',
        r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"',
    ):
        match = re.search(pattern, html)
        if match:
            return match.group(1).replace("&amp;", "&")
    return None


def download_image(url: str, source: str, work_dir: Path) -> Path:
    """Fetch a photo post's image via its og:image meta tag.

    yt-dlp cannot extract Instagram photo posts, so the image is taken from the
    post page's Open Graph image (present even behind the login wall, for previews).
    Returns the Path to the downloaded image. Raises RuntimeError on failure.
    """
    cookies_path = os.environ.get("INSTAGRAM_COOKIES_PATH")
    if source not in ("instagram", "unknown"):
        cookies_path = None

    console.log(f"[dim]download_image: source={source} url={url}[/dim]")

    try:
        img_url = _fetch_og_image_url(url, cookies_path)
    except Exception as exc:
        _detect_auth_failure(str(exc))
        raise RuntimeError(f"image page fetch failed: {exc}") from exc

    if not img_url:
        raise RuntimeError("No og:image found on post page (login wall or unsupported post)")

    dest = work_dir / "img_post.jpg"
    try:
        img_req = urllib.request.Request(img_url, headers={"User-Agent": _BROWSER_UA})
        with urllib.request.urlopen(img_req, timeout=30) as resp:  # noqa: S310
            dest.write_bytes(resp.read())
    except Exception as exc:
        raise RuntimeError(f"image download failed: {exc}") from exc

    if not dest.exists() or dest.stat().st_size == 0:
        raise RuntimeError("Downloaded image is empty")
    return dest


# ---------------------------------------------------------------------------
# Transcription
# ---------------------------------------------------------------------------


def transcribe(audio_path: Path) -> dict[str, Any]:
    """Transcribe audio using Deepgram Nova-3 pre-recorded API.

    Returns: {text, confidence, duration_s, language, words, transcription_quality}
    transcription_quality is one of: good | partial | music-only | failed
    """
    api_key = os.environ.get("DEEPGRAM_API_KEY")
    if not api_key:
        raise ValueError("DEEPGRAM_API_KEY environment variable not set")

    client = DeepgramClient(api_key=api_key)

    console.log(f"[dim]transcribe: {audio_path.name}[/dim]")

    with open(audio_path, "rb") as f:
        audio_data = f.read()

    # Deepgram SDK v7: client.listen.v1.media.transcribe_file(request=bytes, model=..., ...)
    response = client.listen.v1.media.transcribe_file(
        request=audio_data,
        model=DEEPGRAM_MODEL,
        language="en",
        smart_format=True,
        utterances=True,
    )

    channel = response.results.channels[0]
    alternative = channel.alternatives[0]

    words = alternative.words or []
    transcript_text = alternative.transcript or ""
    word_count = len(words)

    # Per-word confidence average
    avg_confidence: float = 0.0
    if words:
        confidences = [getattr(w, "confidence", 0.0) or 0.0 for w in words]
        avg_confidence = sum(confidences) / len(confidences)

    # Duration from metadata
    duration_s: float = 0.0
    if response.metadata:
        duration_s = getattr(response.metadata, "duration", 0.0) or 0.0

    # Quality classification (RESEARCH.md §8)
    if word_count < MIN_WORDS_FOR_SPEECH:
        quality = "music-only"
    elif avg_confidence < MIN_AVG_CONFIDENCE:
        quality = "partial"
    else:
        quality = "good"

    return {
        "text": transcript_text,
        "confidence": round(avg_confidence, 4),
        "duration_s": round(duration_s, 1),
        "language": "en",
        "words": word_count,
        "transcription_quality": quality,
    }


# ---------------------------------------------------------------------------
# Summarisation
# ---------------------------------------------------------------------------


def summarise(transcript: dict[str, Any], caption_meta: dict[str, Any]) -> dict[str, Any]:
    """Generate title, summary, key ideas, and tags using Claude Haiku 4.5.

    Uses prompt caching on the system prompt.
    Returns: {title, summary, key_ideas, tags, music_only}
    music_only=True when transcript quality is too low to summarise.
    """
    quality = transcript.get("transcription_quality", "good")
    text = transcript.get("text", "").strip()

    # Gate: skip Claude if no usable transcript
    if quality == "music-only" or not text:
        return {
            "title": caption_meta.get("title") or "Untitled reel",
            "summary": "Audio contains no speech (music-only or silent video).",
            "key_ideas": [],
            "tags": [],
            "music_only": True,
        }

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise ValueError("ANTHROPIC_API_KEY environment variable not set")

    client = anthropic.Anthropic(api_key=api_key)

    caption = caption_meta.get("description") or ""
    creator = caption_meta.get("uploader_id") or ""

    user_content = f"Creator: {creator}\n\nCaption: {caption[:500] if caption else '(none)'}\n\nTranscript:\n{text}"

    console.log("[dim]summarise: calling Claude Haiku 4.5[/dim]")

    # Exponential backoff for 429s (RESEARCH.md §8)
    for attempt, wait in enumerate([0, 2, 4, 8]):
        if wait:
            time.sleep(wait)
        try:
            message = client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=1024,
                system=[
                    {
                        "type": "text",
                        "text": SYSTEM_PROMPT,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                messages=[{"role": "user", "content": user_content}],
            )
            break
        except anthropic.RateLimitError as exc:
            console.log(f"[yellow]Claude 429 (attempt {attempt + 1}/4): {exc}[/yellow]")
    else:
        console.log("[red]Claude rate limit exhausted after 4 attempts[/red]")
        return {
            "title": caption_meta.get("title") or "Untitled reel",
            "summary": "Rate limit -- summarise manually.",
            "key_ideas": [],
            "tags": [],
            "music_only": False,
        }

    first_block = message.content[0]
    if not hasattr(first_block, "text"):
        raise ValueError(f"Unexpected response block type: {type(first_block)}")
    raw = first_block.text.strip()  # type: ignore[union-attr]

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # Try to extract JSON block if model added surrounding text
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            data = json.loads(match.group())
        else:
            raise ValueError(f"Claude returned non-JSON response: {raw[:200]}")

    return {
        "title": data.get("title") or "Untitled reel",
        "summary": data.get("summary") or "",
        "key_ideas": data.get("key_ideas") or [],
        "tags": data.get("tags") or [],
        "music_only": False,
    }


# ---------------------------------------------------------------------------
# Image description (vision)
# ---------------------------------------------------------------------------


def describe_image(image_path: Path, caption_meta: dict[str, Any]) -> dict[str, Any]:
    """Describe a photo post using Claude vision; same note fields as summarise().

    Returns: {title, summary, key_ideas, tags}
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise ValueError("ANTHROPIC_API_KEY environment variable not set")

    client = anthropic.Anthropic(api_key=api_key)

    media_type = _IMAGE_MEDIA_TYPES.get(image_path.suffix.lower(), "image/jpeg")
    image_b64 = base64.standard_b64encode(image_path.read_bytes()).decode("ascii")

    caption = caption_meta.get("description") or ""
    creator = caption_meta.get("uploader_id") or ""
    user_text = (
        f"Creator: {creator}\n\n"
        f"Caption: {caption[:500] if caption else '(none)'}\n\n"
        "Describe the image and extract the note fields."
    )

    console.log("[dim]describe_image: calling Claude Haiku 4.5 (vision)[/dim]")

    # Typed as Any: the inline image/text block dicts do not match the SDK's
    # strict content-block union, but are valid at runtime.
    content_blocks: list[Any] = [
        {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": image_b64},
        },
        {"type": "text", "text": user_text},
    ]

    for attempt, wait in enumerate([0, 2, 4, 8]):
        if wait:
            time.sleep(wait)
        try:
            message = client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=1024,
                system=[
                    {
                        "type": "text",
                        "text": IMAGE_SYSTEM_PROMPT,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                messages=[{"role": "user", "content": content_blocks}],
            )
            break
        except anthropic.RateLimitError as exc:
            console.log(f"[yellow]Claude 429 (attempt {attempt + 1}/4): {exc}[/yellow]")
    else:
        console.log("[red]Claude rate limit exhausted after 4 attempts[/red]")
        return {
            "title": caption_meta.get("title") or "Untitled image",
            "summary": "Rate limit -- describe manually.",
            "key_ideas": [],
            "tags": [],
        }

    first_block = message.content[0]
    if not hasattr(first_block, "text"):
        raise ValueError(f"Unexpected response block type: {type(first_block)}")
    raw = first_block.text.strip()  # type: ignore[union-attr]

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            data = json.loads(match.group())
        else:
            raise ValueError(f"Claude returned non-JSON response: {raw[:200]}")

    return {
        "title": data.get("title") or "Untitled image",
        "summary": data.get("summary") or "",
        "key_ideas": data.get("key_ideas") or [],
        "tags": data.get("tags") or [],
    }


# ---------------------------------------------------------------------------
# Note writing
# ---------------------------------------------------------------------------


def write_note(
    notes_dir: Path,
    payload: dict[str, Any],
) -> Path:
    """Write a markdown note with YAML frontmatter to notes_dir.

    Filename: YYYY-MM-DD-source-creator-id.md
    Idempotent: same content hash -> skip; different content -> append timestamp suffix.
    Returns the Path of the written (or existing) file.
    """
    notes_dir.mkdir(parents=True, exist_ok=True)

    # Build filename
    date_str = payload["date"]  # YYYY-MM-DD
    source = payload["source"]
    creator = _sanitise_slug(payload.get("creator") or "unknown", max_len=20)
    reel_id = _sanitise_slug(payload.get("reel_id") or "unknown", max_len=30)

    base_name = f"{date_str}-{source}-{creator}-{reel_id}"
    candidate = notes_dir / f"{base_name}.md"

    content = _render_note(payload)
    content_hash = hashlib.sha256(content.encode()).hexdigest()[:12]

    if candidate.exists():
        existing_hash = hashlib.sha256(candidate.read_text().encode()).hexdigest()[:12]
        if existing_hash == content_hash:
            console.log(f"[dim]write_note: identical content, skipping {candidate.name}[/dim]")
            return candidate
        # Different content -- append timestamp suffix
        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        candidate = notes_dir / f"{base_name}-{ts}.md"
        console.log(f"[yellow]write_note: content differs, writing to {candidate.name}[/yellow]")

    candidate.write_text(content, encoding="utf-8")
    console.log(f"[green]write_note: wrote {candidate}[/green]")
    return candidate


def _sanitise_slug(value: str, max_len: int) -> str:
    """Lowercase, strip non-alphanumeric, truncate."""
    slug = re.sub(r"[^a-z0-9]", "", value.lower())
    return slug[:max_len] if slug else "unknown"


def _render_note(payload: dict[str, Any]) -> str:
    """Render the full markdown note from a payload dict."""
    music_only: bool = payload.get("music_only", False)
    transcription_quality: str = payload.get("transcription_quality", "good")
    status: str = payload.get("status", "complete")
    media_type: str = payload.get("media_type", "video")

    # Auto-tags: always include "reels" and source
    base_tags = ["reels", payload["source"]]
    extra_tags: list[str] = payload.get("tags", [])
    all_tags = base_tags + [t for t in extra_tags if t not in base_tags]
    tags_yaml = "[" + ", ".join(all_tags) + "]"

    # Themes (alias for key ideas rendered as tags)
    themes: list[str] = payload.get("key_ideas", [])
    themes_yaml = "[" + ", ".join(f'"{t}"' for t in themes[:5]) + "]" if themes else "[]"

    captured_at = payload.get("captured_at") or datetime.now(UTC).isoformat()
    posted = payload.get("posted") or "null"

    frontmatter_lines = [
        "---",
        f"tags: {tags_yaml}",
        f"source: {payload['source']}",
        f"media_type: {media_type}",
        f'url: "{payload["url"]}"',
        f'creator: "{payload.get("creator") or "unknown"}"',
        f"captured_at: {captured_at}",
        f"date: {payload['date']}",
        f"posted: {posted}",
        f"duration_s: {payload.get('duration_s', 0)}",
        f"transcript_confidence: {payload.get('confidence', 0.0)}",
        f"transcription_quality: {transcription_quality}",
        f"status: {status}",
        f"themes: {themes_yaml}",
    ]

    if music_only:
        frontmatter_lines.append("music_only: true")

    if payload.get("user_note"):
        frontmatter_lines.append(f'note: "{payload["user_note"]}"')
    else:
        frontmatter_lines.append("note: null")

    if payload.get("error"):
        frontmatter_lines.append(f'error: "{payload["error"]}"')

    frontmatter_lines.append("---")
    frontmatter = "\n".join(frontmatter_lines)

    title = payload.get("title") or "Untitled reel"
    summary = payload.get("summary") or ""
    key_ideas: list[str] = payload.get("key_ideas") or []
    transcript_text: str = payload.get("transcript_text") or ""
    caption: str = payload.get("caption") or ""
    user_note: str = payload.get("user_note") or ""

    sections = [frontmatter, "", f"# {title}", ""]

    if summary:
        sections += ["**Summary:** " + summary, ""]

    if key_ideas:
        sections.append("**Key ideas:**")
        for idea in key_ideas:
            sections.append(f"- {idea}")
        sections.append("")

    if caption:
        sections += ["**Caption:**", f"> {caption}", ""]

    if not music_only and transcript_text:
        sections += ["**Transcript:**", f"> {transcript_text}", ""]

    if user_note:
        sections += ["**Note:**", user_note, ""]

    return "\n".join(sections)


# ---------------------------------------------------------------------------
# Deduplication check
# ---------------------------------------------------------------------------


def is_duplicate(reel_id: str) -> bool:
    """Return True if reel_id appears in the download archive."""
    if not ARCHIVE_FILE.exists():
        return False
    content = ARCHIVE_FILE.read_text(encoding="utf-8")
    return reel_id in content


# ---------------------------------------------------------------------------
# Main orchestrator
# ---------------------------------------------------------------------------


def main() -> None:
    """Orchestrate the full pipeline. Logs to stderr, writes JSON status to stdout."""
    parser = argparse.ArgumentParser(description="Capture a reel into an Obsidian note.")
    parser.add_argument("--url", required=True, help="Reel URL")
    parser.add_argument("--note", default="", help="Optional user annotation")
    parser.add_argument(
        "--source-hint",
        default="",
        choices=["instagram", "tiktok", "youtube", ""],
        help="Platform hint (auto-detected if omitted)",
    )
    parser.add_argument(
        "--notes-dir",
        default=str(NOTES_DIR),
        help="Output directory for markdown notes",
    )
    args = parser.parse_args()

    # Guard: an empty URL means the Shortcut was run without share-sheet input.
    # Exit cleanly with no note rather than creating a failed run/stub.
    if not args.url or not args.url.strip():
        console.log("[yellow]No URL provided -- nothing to capture (share from a post).[/yellow]")
        print(json.dumps({"success": True, "skipped": True, "reason": "empty URL"}))
        return

    notes_dir = Path(args.notes_dir)
    status: dict[str, Any] = {"success": False, "url": args.url, "note_path": None, "error": None}

    with tempfile.TemporaryDirectory() as tmp:
        work_dir = Path(tmp)

        try:
            # Stage 1: Normalise URL
            console.log("[bold]Stage 1/6: Normalise URL[/bold]")
            url_info = normalise_url(args.url)
            source = args.source_hint or url_info["source"]
            canonical_url = url_info["url"]
            console.log(f"  source={source} url={canonical_url}")

            # Stage 2: Extract metadata
            console.log("[bold]Stage 2/6: Extract metadata[/bold]")
            meta = extract_metadata(canonical_url, work_dir)
            reel_id: str = meta.get("id") or _url_fallback_id(canonical_url)
            creator: str = meta.get("uploader_id") or "unknown"
            duration_s: int = meta.get("duration") or 0
            caption: str = meta.get("description") or ""
            upload_date: str | None = meta.get("upload_date")

            # Dedup check
            if reel_id and is_duplicate(reel_id):
                console.log(f"[yellow]Duplicate reel {reel_id} -- skipping[/yellow]")
                status["success"] = True
                status["duplicate"] = True
                print(json.dumps(status))
                return

            # Capture timestamp
            captured_at = datetime.now(UTC).isoformat()
            date_str = captured_at[:10]  # YYYY-MM-DD
            posted = _parse_upload_date(upload_date)

            # Branch: photo posts have no audio -> image download + Claude vision.
            is_image = not meta.get("error") and not duration_s
            if is_image:
                console.log("[bold]Photo post detected -- image capture path[/bold]")
                try:
                    note_path = _capture_image_post(
                        notes_dir=notes_dir,
                        canonical_url=canonical_url,
                        source=source,
                        meta=meta,
                        creator=creator,
                        reel_id=reel_id,
                        caption=caption,
                        date_str=date_str,
                        captured_at=captured_at,
                        posted=posted,
                        user_note=args.note,
                        work_dir=work_dir,
                    )
                except AuthExpiredError as exc:
                    _write_failed_note(
                        notes_dir=notes_dir,
                        url=canonical_url,
                        source=source,
                        creator=creator,
                        reel_id=reel_id,
                        date_str=date_str,
                        captured_at=captured_at,
                        posted=posted,
                        user_note=args.note,
                        error=str(exc),
                        auth_failure=True,
                    )
                    status["error"] = str(exc)
                    status["auth_failure"] = True
                    print(json.dumps(status))
                    sys.exit(2)
                except RuntimeError as exc:
                    note_path = _write_failed_note(
                        notes_dir=notes_dir,
                        url=canonical_url,
                        source=source,
                        creator=creator,
                        reel_id=reel_id,
                        date_str=date_str,
                        captured_at=captured_at,
                        posted=posted,
                        user_note=args.note,
                        error=str(exc),
                    )
                    status["error"] = str(exc)
                    status["note_path"] = str(note_path)
                    print(json.dumps(status))
                    sys.exit(1)
                status["success"] = True
                status["note_path"] = str(note_path)
                status["media_type"] = "image"
                console.log(f"[bold green]Done (image): {note_path}[/bold green]")
                print(json.dumps(status))
                return

            # Stage 3: Download audio
            console.log("[bold]Stage 3/6: Download audio[/bold]")
            audio_path: Path | None = None
            download_error: str | None = None

            try:
                audio_path = download_audio(canonical_url, source, work_dir)
            except AuthExpiredError as exc:
                download_error = str(exc)
                console.log(f"[red]Auth failure: {exc}[/red]")
                # Re-raise so the workflow can detect this specific case
                _write_failed_note(
                    notes_dir=notes_dir,
                    url=canonical_url,
                    source=source,
                    creator=creator,
                    reel_id=reel_id,
                    date_str=date_str,
                    captured_at=captured_at,
                    posted=posted,
                    user_note=args.note,
                    error=download_error,
                    auth_failure=True,
                )
                status["error"] = download_error
                status["auth_failure"] = True
                print(json.dumps(status))
                sys.exit(2)
            except RuntimeError as exc:
                download_error = str(exc)
                console.log(f"[red]Download failed: {exc}[/red]")

            if not audio_path:
                # Photo post fallback: yt-dlp reports "No video formats" for image
                # posts (at metadata and/or audio stage). Try the image path.
                if download_error and _is_no_video_error(download_error):
                    console.log("[bold]No video -- trying image (photo post) path[/bold]")
                    try:
                        note_path = _capture_image_post(
                            notes_dir=notes_dir,
                            canonical_url=canonical_url,
                            source=source,
                            meta=meta,
                            creator=creator,
                            reel_id=reel_id,
                            caption=caption,
                            date_str=date_str,
                            captured_at=captured_at,
                            posted=posted,
                            user_note=args.note,
                            work_dir=work_dir,
                        )
                        status["success"] = True
                        status["note_path"] = str(note_path)
                        status["media_type"] = "image"
                        console.log(f"[bold green]Done (image): {note_path}[/bold green]")
                        print(json.dumps(status))
                        return
                    except RuntimeError as img_exc:
                        download_error = f"{download_error} | image path failed: {img_exc}"
                        console.log(f"[red]Image fallback failed: {img_exc}[/red]")

                # Write stub failed note
                note_path = _write_failed_note(
                    notes_dir=notes_dir,
                    url=canonical_url,
                    source=source,
                    creator=creator,
                    reel_id=reel_id,
                    date_str=date_str,
                    captured_at=captured_at,
                    posted=posted,
                    user_note=args.note,
                    error=download_error or "Download failed",
                )
                status["success"] = False
                status["error"] = download_error
                status["note_path"] = str(note_path)
                print(json.dumps(status))
                sys.exit(1)

            # Stage 4: Transcribe
            console.log("[bold]Stage 4/6: Transcribe[/bold]")
            transcript = transcribe(audio_path)
            console.log(
                f"  quality={transcript['transcription_quality']} "
                f"words={transcript['words']} "
                f"confidence={transcript['confidence']}"
            )

            # Stage 5: Summarise
            console.log("[bold]Stage 5/6: Summarise[/bold]")
            caption_meta = {
                "title": meta.get("title") or "",
                "description": caption,
                "uploader_id": creator,
            }
            summary_result = summarise(transcript, caption_meta)

            # Stage 6: Write note
            console.log("[bold]Stage 6/6: Write note[/bold]")
            payload: dict[str, Any] = {
                "source": source,
                "url": canonical_url,
                "creator": creator,
                "reel_id": reel_id,
                "date": date_str,
                "captured_at": captured_at,
                "posted": posted,
                "duration_s": duration_s or transcript.get("duration_s", 0),
                "confidence": transcript["confidence"],
                "transcription_quality": transcript["transcription_quality"],
                "transcript_text": transcript["text"],
                "title": summary_result["title"],
                "summary": summary_result["summary"],
                "key_ideas": summary_result["key_ideas"],
                "tags": summary_result["tags"],
                "music_only": summary_result["music_only"],
                "caption": caption,
                "user_note": args.note,
                "status": "complete",
            }

            note_path = write_note(notes_dir, payload)
            status["success"] = True
            status["note_path"] = str(note_path)
            console.log(f"[bold green]Done: {note_path}[/bold green]")

        except Exception as exc:
            console.log(f"[bold red]Pipeline error: {exc}[/bold red]")
            status["error"] = str(exc)
            print(json.dumps(status))
            sys.exit(1)

    print(json.dumps(status))


def _capture_image_post(
    *,
    notes_dir: Path,
    canonical_url: str,
    source: str,
    meta: dict[str, Any],
    creator: str,
    reel_id: str,
    caption: str,
    date_str: str,
    captured_at: str,
    posted: str | None,
    user_note: str,
    work_dir: Path,
) -> Path:
    """Download a photo post's image, describe it with Claude vision, write the note.

    Raises AuthExpiredError / RuntimeError on download failure (handled by caller).
    """
    console.log("[bold]Image 1/3: Download image[/bold]")
    image_path = download_image(canonical_url, source, work_dir)

    console.log("[bold]Image 2/3: Describe (vision)[/bold]")
    caption_meta = {
        "title": meta.get("title") or "",
        "description": caption,
        "uploader_id": creator,
    }
    desc = describe_image(image_path, caption_meta)

    console.log("[bold]Image 3/3: Write note[/bold]")
    payload: dict[str, Any] = {
        "source": source,
        "url": canonical_url,
        "creator": creator,
        "reel_id": reel_id,
        "date": date_str,
        "captured_at": captured_at,
        "posted": posted,
        "duration_s": 0,
        "confidence": 0.0,
        "transcription_quality": "n/a",
        "transcript_text": "",
        "title": desc["title"],
        "summary": desc["summary"],
        "key_ideas": desc["key_ideas"],
        "tags": desc["tags"],
        "music_only": False,
        "caption": caption,
        "user_note": user_note,
        "status": "complete",
        "media_type": "image",
    }
    return write_note(notes_dir, payload)


def _write_failed_note(
    *,
    notes_dir: Path,
    url: str,
    source: str,
    creator: str,
    reel_id: str,
    date_str: str,
    captured_at: str,
    posted: str | None,
    user_note: str,
    error: str,
    auth_failure: bool = False,
) -> Path:
    """Write a stub note with status: failed."""
    payload: dict[str, Any] = {
        "source": source,
        "url": url,
        "creator": creator,
        "reel_id": reel_id,
        "date": date_str,
        "captured_at": captured_at,
        "posted": posted,
        "duration_s": 0,
        "confidence": 0.0,
        "transcription_quality": "failed",
        "transcript_text": "",
        "title": "Capture failed",
        "summary": "",
        "key_ideas": [],
        "tags": [],
        "music_only": False,
        "caption": "",
        "user_note": user_note,
        "status": "failed",
        "error": error,
    }
    return write_note(notes_dir, payload)


def _url_fallback_id(url: str) -> str:
    """Generate a short ID from the URL when yt-dlp metadata is unavailable."""
    return hashlib.sha256(url.encode()).hexdigest()[:12]


def _parse_upload_date(upload_date: str | None) -> str | None:
    """Convert yt-dlp YYYYMMDD string to YYYY-MM-DD or return None."""
    if not upload_date or len(upload_date) != 8:
        return None
    return f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}"


if __name__ == "__main__":
    main()
