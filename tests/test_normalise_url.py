"""Tests for URL normalisation."""

from src.capture import normalise_url


class TestInstagramURLs:
    def test_reel_url_detected(self) -> None:
        result = normalise_url("https://www.instagram.com/reel/CXf8kLmn9Ab/")
        assert result["source"] == "instagram"

    def test_reel_url_strips_tracking(self) -> None:
        result = normalise_url(
            "https://www.instagram.com/reel/CXf8kLmn9Ab/?igshid=abc123&utm_source=ig_web_copy_link"
        )
        assert result["source"] == "instagram"
        assert "igshid" not in result["url"]
        assert "utm_source" not in result["url"]

    def test_post_url_detected(self) -> None:
        result = normalise_url("https://www.instagram.com/p/CXf8kLmn9Ab/")
        assert result["source"] == "instagram"

    def test_without_www(self) -> None:
        result = normalise_url("https://instagram.com/reel/CXf8kLmn9Ab/")
        assert result["source"] == "instagram"

    def test_tracking_param_igsh(self) -> None:
        result = normalise_url("https://www.instagram.com/reel/ABC/?igsh=abc123")
        assert "igsh" not in result["url"]


class TestTikTokURLs:
    def test_full_url_detected(self) -> None:
        result = normalise_url("https://www.tiktok.com/@someuser/video/1234567890")
        assert result["source"] == "tiktok"

    def test_vm_short_link(self) -> None:
        result = normalise_url("https://vm.tiktok.com/ZMeXXXXX/")
        assert result["source"] == "tiktok"
        # Short links are preserved -- yt-dlp resolves them
        assert "vm.tiktok.com" in result["url"]

    def test_canonical_preserved(self) -> None:
        url = "https://www.tiktok.com/@creator/video/9876543210"
        result = normalise_url(url)
        assert result["url"] == url


class TestYouTubeURLs:
    def test_shorts_url(self) -> None:
        result = normalise_url("https://www.youtube.com/shorts/dQw4w9WgXcQ")
        assert result["source"] == "youtube"
        assert result["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    def test_youtu_be_short_link(self) -> None:
        result = normalise_url("https://youtu.be/dQw4w9WgXcQ")
        assert result["source"] == "youtube"
        assert result["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    def test_regular_watch_url(self) -> None:
        result = normalise_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        assert result["source"] == "youtube"
        assert "v=dQw4w9WgXcQ" in result["url"]

    def test_strips_tracking_from_watch(self) -> None:
        result = normalise_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&feature=share&si=abc")
        assert "feature" not in result["url"]
        assert "si" not in result["url"]
        assert "v=dQw4w9WgXcQ" in result["url"]

    def test_shorts_without_www(self) -> None:
        result = normalise_url("https://youtube.com/shorts/dQw4w9WgXcQ")
        assert result["source"] == "youtube"


class TestUnknownURLs:
    def test_unknown_source(self) -> None:
        result = normalise_url("https://example.com/video/123")
        assert result["source"] == "unknown"
        assert result["url"] == "https://example.com/video/123"

    def test_whitespace_stripped(self) -> None:
        result = normalise_url("  https://www.instagram.com/reel/ABC/  ")
        assert result["source"] == "instagram"
