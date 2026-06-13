"""Tests for markdown note writing."""

from pathlib import Path
from typing import Any

import yaml

from src.capture import write_note

BASE_PAYLOAD: dict[str, Any] = {
    "source": "instagram",
    "url": "https://www.instagram.com/reel/CXf8kLmn9Ab/",
    "creator": "natgeo",
    "reel_id": "CXf8kLmn9Ab",
    "date": "2026-05-19",
    "captured_at": "2026-05-19T00:00:00+00:00",
    "posted": "2026-05-18",
    "duration_s": 45,
    "confidence": 0.92,
    "transcription_quality": "good",
    "transcript_text": "A lion cub takes its first steps in the Serengeti.",
    "title": "Lion cub first steps",
    "summary": "A touching wildlife moment in the Serengeti.",
    "key_ideas": ["Cub takes first steps", "Serengeti habitat"],
    "tags": ["wildlife", "nature"],
    "music_only": False,
    "caption": "Incredible moment caught on camera #wildlife #nature",
    "user_note": "Saw this on my feed",
    "status": "complete",
}


def _parse_frontmatter(text: str) -> dict[str, Any]:
    """Extract and parse YAML frontmatter from a markdown file."""
    lines = text.split("\n")
    if lines[0].strip() != "---":
        raise ValueError("No frontmatter found")
    end = lines.index("---", 1)
    frontmatter_text = "\n".join(lines[1:end])
    return yaml.safe_load(frontmatter_text)  # type: ignore[return-value]


class TestWriteNote:
    def test_creates_file_with_correct_name(self, tmp_path: Path) -> None:
        path = write_note(tmp_path, BASE_PAYLOAD)
        assert path.name == "2026-05-19-instagram-natgeo-cxf8klmn9ab.md"

    def test_frontmatter_contains_required_fields(self, tmp_path: Path) -> None:
        path = write_note(tmp_path, BASE_PAYLOAD)
        fm = _parse_frontmatter(path.read_text())

        assert fm["source"] == "instagram"
        assert "reels" in fm["tags"]
        assert "instagram" in fm["tags"]
        assert fm["transcription_quality"] == "good"
        assert fm["status"] == "complete"
        assert fm["duration_s"] == 45

    def test_transcript_in_note_body(self, tmp_path: Path) -> None:
        path = write_note(tmp_path, BASE_PAYLOAD)
        content = path.read_text()
        assert "lion cub" in content.lower()

    def test_title_rendered_as_h1(self, tmp_path: Path) -> None:
        path = write_note(tmp_path, BASE_PAYLOAD)
        content = path.read_text()
        assert "# Lion cub first steps" in content

    def test_key_ideas_rendered_as_bullets(self, tmp_path: Path) -> None:
        path = write_note(tmp_path, BASE_PAYLOAD)
        content = path.read_text()
        assert "- Cub takes first steps" in content
        assert "- Serengeti habitat" in content

    def test_idempotent_same_content_skips(self, tmp_path: Path) -> None:
        path1 = write_note(tmp_path, BASE_PAYLOAD)
        mtime1 = path1.stat().st_mtime
        path2 = write_note(tmp_path, BASE_PAYLOAD)
        assert path1 == path2
        assert path2.stat().st_mtime == mtime1  # unchanged

    def test_different_content_creates_timestamped_file(self, tmp_path: Path) -> None:
        write_note(tmp_path, BASE_PAYLOAD)
        modified_payload = {**BASE_PAYLOAD, "title": "Different title for second write"}
        path2 = write_note(tmp_path, modified_payload)
        # Should be a different file with a timestamp suffix
        assert path2.name != "2026-05-19-instagram-natgeo-cxf8klmn9ab.md"
        assert "2026-05-19-instagram-natgeo-cxf8klmn9ab" in path2.name

    def test_music_only_flag_in_frontmatter(self, tmp_path: Path) -> None:
        payload = {
            **BASE_PAYLOAD,
            "music_only": True,
            "transcription_quality": "music-only",
            "transcript_text": "",
        }
        path = write_note(tmp_path, payload)
        fm = _parse_frontmatter(path.read_text())
        assert fm.get("music_only") is True

    def test_music_only_no_transcript_section(self, tmp_path: Path) -> None:
        payload = {
            **BASE_PAYLOAD,
            "music_only": True,
            "transcription_quality": "music-only",
            "transcript_text": "",
        }
        path = write_note(tmp_path, payload)
        content = path.read_text()
        assert "**Transcript:**" not in content

    def test_failed_status_writes_error(self, tmp_path: Path) -> None:
        payload = {**BASE_PAYLOAD, "status": "failed", "error": "yt-dlp HTTP 404"}
        path = write_note(tmp_path, payload)
        fm = _parse_frontmatter(path.read_text())
        assert fm["status"] == "failed"
        assert "404" in fm.get("error", "")

    def test_null_user_note(self, tmp_path: Path) -> None:
        payload = {**BASE_PAYLOAD, "user_note": ""}
        path = write_note(tmp_path, payload)
        fm = _parse_frontmatter(path.read_text())
        assert fm.get("note") is None

    def test_creator_slug_truncated(self, tmp_path: Path) -> None:
        payload = {**BASE_PAYLOAD, "creator": "a" * 50, "reel_id": "test123"}
        path = write_note(tmp_path, payload)
        # Creator part of filename should be max 20 chars
        parts = path.name.split("-")
        # Format: YYYY-MM-DD-source-creator-id
        creator_part = parts[4]  # index 4 after date parts
        assert len(creator_part) <= 20

    def test_tags_include_reels_and_source(self, tmp_path: Path) -> None:
        path = write_note(tmp_path, BASE_PAYLOAD)
        fm = _parse_frontmatter(path.read_text())
        tags = fm["tags"]
        assert "reels" in tags
        assert "instagram" in tags

    def test_url_quoted_in_frontmatter(self, tmp_path: Path) -> None:
        # Instagram URLs with query params must be quoted in YAML
        path = write_note(tmp_path, BASE_PAYLOAD)
        raw_text = path.read_text()
        # The url line should have quotes
        assert 'url: "' in raw_text

    def test_note_directory_created_if_missing(self, tmp_path: Path) -> None:
        nested = tmp_path / "deep" / "nested" / "notes"
        path = write_note(nested, BASE_PAYLOAD)
        assert nested.exists()
        assert path.exists()
