"""Tests for the empty-URL guard and the image (photo post) capture path."""

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from src import capture
from src.capture import describe_image, download_image


def _run_main(args: list[str], notes_dir: str) -> tuple[int, str]:
    with patch.object(sys, "argv", ["capture"] + args + ["--notes-dir", notes_dir]):
        with patch("builtins.print") as mock_print:
            try:
                capture.main()
                exit_code = 0
            except SystemExit as exc:
                exit_code = exc.code or 0
    printed = mock_print.call_args_list
    return exit_code, (printed[-1][0][0] if printed else "{}")


# ---------------------------------------------------------------------------
# Empty-URL guard
# ---------------------------------------------------------------------------


class TestEmptyUrlGuard:
    def test_empty_url_skips_cleanly(self, tmp_path: Path) -> None:
        exit_code, out = _run_main(["--url", ""], str(tmp_path))
        assert exit_code == 0
        data = json.loads(out)
        assert data["skipped"] is True
        # No note written
        assert list(tmp_path.glob("*.md")) == []

    def test_whitespace_url_skips_cleanly(self, tmp_path: Path) -> None:
        exit_code, out = _run_main(["--url", "   "], str(tmp_path))
        assert exit_code == 0
        assert json.loads(out)["skipped"] is True


# ---------------------------------------------------------------------------
# download_image
# ---------------------------------------------------------------------------


class TestDownloadImage:
    def test_fetches_og_image(self, tmp_path: Path) -> None:
        cm = MagicMock()
        cm.__enter__.return_value.read.return_value = b"\xff\xd8imgbytes"
        with (
            patch("src.capture._fetch_og_image_url", return_value="https://cdn/img.jpg"),
            patch("urllib.request.urlopen", return_value=cm),
            patch.dict("os.environ", {}, clear=True),
        ):
            result = download_image("https://www.instagram.com/p/ABC/", "instagram", tmp_path)
        assert result.exists()
        assert result.read_bytes() == b"\xff\xd8imgbytes"

    def test_raises_when_no_og_image(self, tmp_path: Path) -> None:
        with patch("src.capture._fetch_og_image_url", return_value=None):
            try:
                download_image("https://www.instagram.com/p/ABC/", "instagram", tmp_path)
                raise AssertionError("expected RuntimeError")
            except RuntimeError as exc:
                assert "og:image" in str(exc)


# ---------------------------------------------------------------------------
# describe_image (Claude vision)
# ---------------------------------------------------------------------------


_VISION_JSON = json.dumps(
    {
        "title": "Hedge fund data tier list",
        "summary": "A ranked tier list of alternative data sources.",
        "key_ideas": ["Satellite imagery", "Credit card data"],
        "tags": ["finance", "data"],
    }
)


class TestDescribeImage:
    def test_parses_vision_json(self, tmp_path: Path) -> None:
        img = tmp_path / "img_ABC.jpg"
        img.write_bytes(b"\xff\xd8\xff fake jpeg")

        message = MagicMock()
        block = MagicMock()
        block.text = _VISION_JSON
        message.content = [block]
        client = MagicMock()
        client.messages.create.return_value = message

        with (
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test"}),
            patch("anthropic.Anthropic", return_value=client),
        ):
            result = describe_image(img, {"description": "cap", "uploader_id": "x"})

        assert result["title"] == "Hedge fund data tier list"
        assert result["key_ideas"] == ["Satellite imagery", "Credit card data"]
        # The request carried an image content block.
        sent = client.messages.create.call_args.kwargs["messages"][0]["content"]
        assert any(b.get("type") == "image" for b in sent)


# ---------------------------------------------------------------------------
# media_type frontmatter
# ---------------------------------------------------------------------------


class TestMediaTypeFrontmatter:
    def _payload(self, **over: Any) -> dict[str, Any]:
        base = {
            "source": "instagram",
            "url": "https://www.instagram.com/p/ABC/",
            "creator": "x",
            "date": "2026-06-10",
            "title": "T",
            "summary": "S",
            "key_ideas": [],
            "tags": [],
        }
        base.update(over)
        return base

    def test_image_media_type_rendered(self) -> None:
        note = capture._render_note(self._payload(media_type="image"))
        assert "media_type: image" in note

    def test_defaults_to_video(self) -> None:
        note = capture._render_note(self._payload())
        assert "media_type: video" in note


# ---------------------------------------------------------------------------
# main() image branch
# ---------------------------------------------------------------------------

_IMAGE_META: dict[str, Any] = {
    "id": "DYFimg",
    "uploader_id": "natgeo",
    "duration": 0,  # photo post -> no duration
    "title": "",
    "description": "a photo #x",
    "upload_date": "20260508",
}

_IMAGE_DESC: dict[str, Any] = {
    "title": "A photo",
    "summary": "Describes the photo.",
    "key_ideas": ["one", "two"],
    "tags": ["photo"],
}


class TestMainImageBranch:
    def test_image_post_writes_image_note(self, tmp_path: Path) -> None:
        fake_img = tmp_path / "img_DYFimg.jpg"
        fake_img.write_bytes(b"img")
        with (
            patch("src.capture.extract_metadata", return_value=_IMAGE_META),
            patch("src.capture.is_duplicate", return_value=False),
            patch("src.capture.download_image", return_value=fake_img),
            patch("src.capture.describe_image", return_value=_IMAGE_DESC),
        ):
            exit_code, out = _run_main(
                ["--url", "https://www.instagram.com/p/DYFimg/"], str(tmp_path)
            )

        assert exit_code == 0
        data = json.loads(out)
        assert data["success"] is True
        assert data.get("media_type") == "image"
        notes = list(tmp_path.glob("*.md"))
        assert len(notes) == 1
        body = notes[0].read_text()
        assert "media_type: image" in body
        assert "transcription_quality: n/a" in body
        assert "# A photo" in body

    def test_no_video_error_falls_back_to_image(self, tmp_path: Path) -> None:
        """A real IG photo post fails audio with 'No video formats' -> image path."""
        fake_img = tmp_path / "img_X.jpg"
        fake_img.write_bytes(b"img")
        err_meta = {
            "error": "No video formats found",
            "id": None,
            "uploader_id": "unknown",
            "duration": 0,
        }
        with (
            patch("src.capture.extract_metadata", return_value=err_meta),
            patch("src.capture.is_duplicate", return_value=False),
            patch(
                "src.capture.download_audio",
                side_effect=RuntimeError("yt-dlp download failed: ERROR: No video formats found!"),
            ),
            patch("src.capture.download_image", return_value=fake_img),
            patch("src.capture.describe_image", return_value=_IMAGE_DESC),
        ):
            exit_code, out = _run_main(
                ["--url", "https://www.instagram.com/p/DZFkEp0DsfH/"], str(tmp_path)
            )

        assert exit_code == 0
        data = json.loads(out)
        assert data["success"] is True
        assert data.get("media_type") == "image"
        assert len(list(tmp_path.glob("*.md"))) == 1
