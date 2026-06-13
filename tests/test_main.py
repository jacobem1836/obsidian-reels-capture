"""End-to-end pipeline tests with all external dependencies mocked."""

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

from src import capture

MOCK_METADATA: dict[str, Any] = {
    "id": "CXf8kLmn9Ab",
    "uploader_id": "natgeo",
    "duration": 45,
    "title": "Amazing wildlife",
    "description": "A lion cub #wildlife",
    "upload_date": "20260519",
}

MOCK_TRANSCRIPT: dict[str, Any] = {
    "text": "A lion cub takes its first steps in the Serengeti.",
    "confidence": 0.92,
    "duration_s": 45.0,
    "words": 12,
    "transcription_quality": "good",
}

MOCK_SUMMARY: dict[str, Any] = {
    "title": "Lion cub first steps",
    "summary": "A touching wildlife moment.",
    "key_ideas": ["Cub walks for first time"],
    "tags": ["wildlife", "nature"],
    "music_only": False,
}


def _run_main(args: list[str], notes_dir: str) -> tuple[int, str]:
    """Run capture.main() with sys.argv patched, return (exit_code, stdout_json)."""
    with patch.object(sys, "argv", ["capture"] + args + ["--notes-dir", notes_dir]):
        with patch("builtins.print") as mock_print:
            try:
                capture.main()
                exit_code = 0
            except SystemExit as exc:
                exit_code = exc.code or 0

    printed = mock_print.call_args_list
    stdout_output = printed[-1][0][0] if printed else "{}"
    return exit_code, stdout_output


class TestMainPipeline:
    def test_successful_pipeline(self, tmp_path: Path) -> None:
        audio_file = tmp_path / "reel_CXf8kLmn9Ab.m4a"
        audio_file.write_bytes(b"fake audio")

        with (
            patch("src.capture.extract_metadata", return_value=MOCK_METADATA),
            patch("src.capture.download_audio", return_value=audio_file),
            patch("src.capture.transcribe", return_value=MOCK_TRANSCRIPT),
            patch("src.capture.summarise", return_value=MOCK_SUMMARY),
        ):
            exit_code, output = _run_main(
                ["--url", "https://www.instagram.com/reel/CXf8kLmn9Ab/"],
                str(tmp_path / "notes"),
            )

        assert exit_code == 0
        data = json.loads(output)
        assert data["success"] is True
        assert data["note_path"] is not None

    def test_note_file_written(self, tmp_path: Path) -> None:
        audio_file = tmp_path / "reel_CXf8kLmn9Ab.m4a"
        audio_file.write_bytes(b"fake audio")
        notes_dir = tmp_path / "notes"

        with (
            patch("src.capture.extract_metadata", return_value=MOCK_METADATA),
            patch("src.capture.download_audio", return_value=audio_file),
            patch("src.capture.transcribe", return_value=MOCK_TRANSCRIPT),
            patch("src.capture.summarise", return_value=MOCK_SUMMARY),
        ):
            _run_main(
                ["--url", "https://www.instagram.com/reel/CXf8kLmn9Ab/"],
                str(notes_dir),
            )

        note_files = list(notes_dir.glob("*.md"))
        assert len(note_files) == 1

    def test_download_failure_writes_stub_note(self, tmp_path: Path) -> None:
        notes_dir = tmp_path / "notes"

        with (
            patch("src.capture.extract_metadata", return_value=MOCK_METADATA),
            patch("src.capture.download_audio", side_effect=RuntimeError("yt-dlp failed")),
        ):
            exit_code, output = _run_main(
                ["--url", "https://www.instagram.com/reel/CXf8kLmn9Ab/"],
                str(notes_dir),
            )

        assert exit_code == 1
        note_files = list(notes_dir.glob("*.md"))
        assert len(note_files) == 1
        content = note_files[0].read_text()
        assert "failed" in content

    def test_auth_failure_exits_with_code_2(self, tmp_path: Path) -> None:
        notes_dir = tmp_path / "notes"

        with (
            patch("src.capture.extract_metadata", return_value=MOCK_METADATA),
            patch(
                "src.capture.download_audio",
                side_effect=capture.AuthExpiredError("cookies expired"),
            ),
        ):
            exit_code, output = _run_main(
                [
                    "--url",
                    "https://www.instagram.com/reel/CXf8kLmn9Ab/",
                    "--source-hint",
                    "instagram",
                ],
                str(notes_dir),
            )

        assert exit_code == 2
        data = json.loads(output)
        assert data.get("auth_failure") is True

    def test_duplicate_detection_skips_pipeline(self, tmp_path: Path) -> None:
        notes_dir = tmp_path / "notes"

        with (
            patch("src.capture.extract_metadata", return_value=MOCK_METADATA),
            patch("src.capture.is_duplicate", return_value=True),
            patch("src.capture.download_audio") as mock_download,
        ):
            exit_code, output = _run_main(
                ["--url", "https://www.instagram.com/reel/CXf8kLmn9Ab/"],
                str(notes_dir),
            )

        mock_download.assert_not_called()
        data = json.loads(output)
        assert data.get("duplicate") is True

    def test_music_only_reel_no_claude_call(self, tmp_path: Path) -> None:
        audio_file = tmp_path / "reel_CXf8kLmn9Ab.m4a"
        audio_file.write_bytes(b"fake")
        notes_dir = tmp_path / "notes"

        music_only_transcript: dict[str, Any] = {
            **MOCK_TRANSCRIPT,
            "transcription_quality": "music-only",
            "text": "",
            "words": 0,
        }
        music_only_summary: dict[str, Any] = {
            **MOCK_SUMMARY,
            "music_only": True,
            "key_ideas": [],
            "tags": [],
        }

        with (
            patch("src.capture.extract_metadata", return_value=MOCK_METADATA),
            patch("src.capture.download_audio", return_value=audio_file),
            patch("src.capture.transcribe", return_value=music_only_transcript),
            patch("src.capture.summarise", return_value=music_only_summary),
        ):
            exit_code, _ = _run_main(
                ["--url", "https://www.instagram.com/reel/CXf8kLmn9Ab/"],
                str(notes_dir),
            )

        assert exit_code == 0
        # summarise was called but should have returned music_only=True without calling Claude
        note_files = list(notes_dir.glob("*.md"))
        assert len(note_files) == 1
        content = note_files[0].read_text()
        assert "music_only: true" in content

    def test_user_note_included_in_output(self, tmp_path: Path) -> None:
        audio_file = tmp_path / "reel_CXf8kLmn9Ab.m4a"
        audio_file.write_bytes(b"fake")
        notes_dir = tmp_path / "notes"

        with (
            patch("src.capture.extract_metadata", return_value=MOCK_METADATA),
            patch("src.capture.download_audio", return_value=audio_file),
            patch("src.capture.transcribe", return_value=MOCK_TRANSCRIPT),
            patch("src.capture.summarise", return_value=MOCK_SUMMARY),
        ):
            _run_main(
                [
                    "--url",
                    "https://www.instagram.com/reel/CXf8kLmn9Ab/",
                    "--note",
                    "Great reel about lions",
                ],
                str(notes_dir),
            )

        note_files = list(notes_dir.glob("*.md"))
        assert len(note_files) == 1
        content = note_files[0].read_text()
        assert "Great reel about lions" in content

    def test_source_hint_passed_to_download(self, tmp_path: Path) -> None:
        audio_file = tmp_path / "reel_CXf8kLmn9Ab.m4a"
        audio_file.write_bytes(b"fake")
        notes_dir = tmp_path / "notes"

        with (
            patch("src.capture.extract_metadata", return_value=MOCK_METADATA),
            patch("src.capture.download_audio", return_value=audio_file) as mock_download,
            patch("src.capture.transcribe", return_value=MOCK_TRANSCRIPT),
            patch("src.capture.summarise", return_value=MOCK_SUMMARY),
        ):
            _run_main(
                ["--url", "https://www.tiktok.com/@u/video/123", "--source-hint", "tiktok"],
                str(notes_dir),
            )

        call_args = mock_download.call_args
        assert call_args[0][1] == "tiktok"  # source positional arg
