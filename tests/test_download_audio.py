"""Tests for audio download via yt-dlp."""

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.capture import AuthExpiredError, download_audio


def _make_completed_process(returncode: int = 0, stdout: str = "", stderr: str = "") -> MagicMock:
    mock = MagicMock(spec=subprocess.CompletedProcess)
    mock.returncode = returncode
    mock.stdout = stdout
    mock.stderr = stderr
    return mock


def _create_fake_audio(work_dir: Path, reel_id: str = "CXf8kLmn9Ab") -> Path:
    """Create a fake m4a file in work_dir to simulate yt-dlp output."""
    audio_file = work_dir / f"reel_{reel_id}.m4a"
    audio_file.write_bytes(b"fake audio data")
    return audio_file


class TestDownloadAudio:
    def test_returns_audio_path_on_success(self, tmp_path: Path) -> None:
        _create_fake_audio(tmp_path)
        with patch("subprocess.run", return_value=_make_completed_process()):
            result = download_audio(
                "https://www.instagram.com/reel/CXf8kLmn9Ab/", "instagram", tmp_path
            )
        assert result.suffix == ".m4a"
        assert result.exists()

    def test_includes_required_flags(self, tmp_path: Path) -> None:
        _create_fake_audio(tmp_path)
        with patch("subprocess.run", return_value=_make_completed_process()) as mock_run:
            download_audio("https://www.tiktok.com/@user/video/123", "tiktok", tmp_path)

        cmd = mock_run.call_args[0][0]
        assert "--extract-audio" in cmd
        assert "--audio-format" in cmd
        assert "m4a" in cmd
        assert "--no-playlist" in cmd
        assert "--retries" in cmd

    def test_instagram_passes_cookies_when_env_set(self, tmp_path: Path) -> None:
        _create_fake_audio(tmp_path)
        cookies_file = tmp_path / "cookies.txt"
        cookies_file.write_text("# Netscape HTTP Cookie File")

        with (
            patch("subprocess.run", return_value=_make_completed_process()) as mock_run,
            patch.dict("os.environ", {"INSTAGRAM_COOKIES_PATH": str(cookies_file)}),
        ):
            download_audio("https://www.instagram.com/reel/CXf8kLmn9Ab/", "instagram", tmp_path)

        cmd = mock_run.call_args[0][0]
        assert "--cookies" in cmd

    def test_tiktok_no_cookies(self, tmp_path: Path) -> None:
        _create_fake_audio(tmp_path)
        with (
            patch("subprocess.run", return_value=_make_completed_process()) as mock_run,
            patch.dict("os.environ", {}, clear=True),
        ):
            download_audio("https://www.tiktok.com/@user/video/123", "tiktok", tmp_path)

        cmd = mock_run.call_args[0][0]
        assert "--cookies" not in cmd

    def test_raises_auth_expired_error_on_login_required(self, tmp_path: Path) -> None:
        with patch(
            "subprocess.run",
            return_value=_make_completed_process(
                returncode=1,
                stderr="ERROR: login required. Use --cookies or --username/--password",
            ),
        ):
            with pytest.raises(AuthExpiredError):
                download_audio("https://www.instagram.com/reel/CXf8kLmn9Ab/", "instagram", tmp_path)

    def test_raises_runtime_error_on_generic_failure(self, tmp_path: Path) -> None:
        with patch(
            "subprocess.run",
            return_value=_make_completed_process(
                returncode=1,
                stderr="ERROR: some generic error",
            ),
        ):
            with pytest.raises(RuntimeError, match="yt-dlp download failed"):
                download_audio("https://www.tiktok.com/@u/video/123", "tiktok", tmp_path)

    def test_raises_runtime_error_when_no_audio_file(self, tmp_path: Path) -> None:
        # No audio file created -- subprocess returns 0 but no file
        with patch("subprocess.run", return_value=_make_completed_process()):
            with pytest.raises(RuntimeError, match="No audio file"):
                download_audio("https://www.tiktok.com/@u/video/123", "tiktok", tmp_path)

    def test_download_archive_flag_present(self, tmp_path: Path) -> None:
        _create_fake_audio(tmp_path)
        with patch("subprocess.run", return_value=_make_completed_process()) as mock_run:
            download_audio("https://www.tiktok.com/@u/video/123", "tiktok", tmp_path)

        cmd = mock_run.call_args[0][0]
        assert "--download-archive" in cmd

    def test_max_filesize_flag_present(self, tmp_path: Path) -> None:
        _create_fake_audio(tmp_path)
        with patch("subprocess.run", return_value=_make_completed_process()) as mock_run:
            download_audio("https://www.tiktok.com/@u/video/123", "tiktok", tmp_path)

        cmd = mock_run.call_args[0][0]
        assert "--max-filesize" in cmd
        assert "50m" in cmd

    def test_auth_error_on_403(self, tmp_path: Path) -> None:
        with patch(
            "subprocess.run",
            return_value=_make_completed_process(
                returncode=1,
                stderr="ERROR: HTTP Error 403: Forbidden",
            ),
        ):
            with pytest.raises(AuthExpiredError):
                download_audio("https://www.instagram.com/reel/CXf8kLmn9Ab/", "instagram", tmp_path)
