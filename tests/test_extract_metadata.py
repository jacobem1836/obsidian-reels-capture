"""Tests for metadata extraction via yt-dlp --dump-json."""

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.capture import extract_metadata

SAMPLE_YTDLP_OUTPUT = json.dumps(
    {
        "id": "CXf8kLmn9Ab",
        "uploader_id": "natgeo",
        "uploader": "National Geographic",
        "duration": 45,
        "title": "Amazing wildlife moment",
        "description": "A lion cub takes its first steps. #wildlife #nature",
        "upload_date": "20260519",
    }
)


def _make_completed_process(returncode: int = 0, stdout: str = "", stderr: str = "") -> MagicMock:
    mock = MagicMock(spec=subprocess.CompletedProcess)
    mock.returncode = returncode
    mock.stdout = stdout
    mock.stderr = stderr
    return mock


class TestExtractMetadata:
    def test_parses_expected_fields(self, tmp_path: Path) -> None:
        with patch(
            "subprocess.run", return_value=_make_completed_process(stdout=SAMPLE_YTDLP_OUTPUT)
        ):
            result = extract_metadata("https://www.instagram.com/reel/CXf8kLmn9Ab/", tmp_path)

        assert result["id"] == "CXf8kLmn9Ab"
        assert result["uploader_id"] == "natgeo"
        assert result["duration"] == 45
        assert result["title"] == "Amazing wildlife moment"
        assert result["upload_date"] == "20260519"
        assert "lion cub" in result["description"]

    def test_yt_dlp_failure_returns_error_dict(self, tmp_path: Path) -> None:
        with patch(
            "subprocess.run",
            return_value=_make_completed_process(returncode=1, stderr="HTTP 403"),
        ):
            result = extract_metadata("https://www.instagram.com/reel/ABC/", tmp_path)

        assert result["id"] is None
        assert "error" in result
        assert result["uploader_id"] == "unknown"

    def test_missing_optional_fields_handled(self, tmp_path: Path) -> None:
        minimal_output = json.dumps({"id": "abc123"})
        with patch("subprocess.run", return_value=_make_completed_process(stdout=minimal_output)):
            result = extract_metadata("https://www.instagram.com/reel/abc123/", tmp_path)

        assert result["id"] == "abc123"
        assert result["uploader_id"] == "unknown"
        assert result["duration"] == 0
        assert result["title"] == ""

    def test_multiline_output_takes_last_line(self, tmp_path: Path) -> None:
        # yt-dlp can emit progress lines before JSON
        output = "some progress line\n" + SAMPLE_YTDLP_OUTPUT
        with patch("subprocess.run", return_value=_make_completed_process(stdout=output)):
            result = extract_metadata("https://www.instagram.com/reel/CXf8kLmn9Ab/", tmp_path)
        assert result["id"] == "CXf8kLmn9Ab"

    def test_uses_cookies_when_env_set(self, tmp_path: Path) -> None:
        cookies_file = tmp_path / "cookies.txt"
        cookies_file.write_text("# Netscape HTTP Cookie File")
        with (
            patch(
                "subprocess.run", return_value=_make_completed_process(stdout=SAMPLE_YTDLP_OUTPUT)
            ) as mock_run,
            patch.dict("os.environ", {"INSTAGRAM_COOKIES_PATH": str(cookies_file)}),
        ):
            extract_metadata("https://www.instagram.com/reel/CXf8kLmn9Ab/", tmp_path)

        cmd = mock_run.call_args[0][0]
        assert "--cookies" in cmd
        assert str(cookies_file) in cmd

    def test_no_cookies_when_file_missing(self, tmp_path: Path) -> None:
        with (
            patch(
                "subprocess.run", return_value=_make_completed_process(stdout=SAMPLE_YTDLP_OUTPUT)
            ) as mock_run,
            patch.dict("os.environ", {"INSTAGRAM_COOKIES_PATH": "/nonexistent/path.txt"}),
        ):
            extract_metadata("https://www.instagram.com/reel/CXf8kLmn9Ab/", tmp_path)

        cmd = mock_run.call_args[0][0]
        assert "--cookies" not in cmd
