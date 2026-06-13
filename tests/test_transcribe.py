"""Tests for Deepgram transcription."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.capture import MIN_WORDS_FOR_SPEECH, transcribe


def _make_word(text: str, confidence: float = 0.95) -> MagicMock:
    word = MagicMock()
    word.word = text
    word.confidence = confidence
    return word


def _make_deepgram_response(
    words: list[MagicMock],
    transcript: str = "",
    duration: float = 60.0,
) -> MagicMock:
    alternative = MagicMock()
    alternative.words = words
    alternative.transcript = transcript or " ".join(w.word for w in words)

    channel = MagicMock()
    channel.alternatives = [alternative]

    metadata = MagicMock()
    metadata.duration = duration

    response = MagicMock()
    response.results.channels = [channel]
    response.metadata = metadata
    return response


def _patch_deepgram(mock_response: MagicMock) -> MagicMock:
    """Return a mock client that returns mock_response from listen.v1.media.transcribe_file."""
    mock_client = MagicMock()
    mock_client.listen.v1.media.transcribe_file.return_value = mock_response
    return mock_client


class TestTranscribe:
    def test_returns_expected_keys(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        words = [
            _make_word(w) for w in "hello world this is a test transcript with enough words".split()
        ]
        mock_response = _make_deepgram_response(words)

        with (
            patch("src.capture.DeepgramClient", return_value=_patch_deepgram(mock_response)),
            patch.dict("os.environ", {"DEEPGRAM_API_KEY": "test-key"}),
        ):
            result = transcribe(audio)

        assert "text" in result
        assert "confidence" in result
        assert "duration_s" in result
        assert "language" in result
        assert "words" in result
        assert "transcription_quality" in result

    def test_good_quality_classification(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        words = [_make_word(f"word{i}", 0.95) for i in range(20)]
        mock_response = _make_deepgram_response(words)

        with (
            patch("src.capture.DeepgramClient", return_value=_patch_deepgram(mock_response)),
            patch.dict("os.environ", {"DEEPGRAM_API_KEY": "test-key"}),
        ):
            result = transcribe(audio)

        assert result["transcription_quality"] == "good"
        assert result["words"] == 20

    def test_music_only_classification_low_word_count(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        # Fewer than MIN_WORDS_FOR_SPEECH words
        words = [_make_word(f"word{i}", 0.9) for i in range(MIN_WORDS_FOR_SPEECH - 1)]
        mock_response = _make_deepgram_response(words)

        with (
            patch("src.capture.DeepgramClient", return_value=_patch_deepgram(mock_response)),
            patch.dict("os.environ", {"DEEPGRAM_API_KEY": "test-key"}),
        ):
            result = transcribe(audio)

        assert result["transcription_quality"] == "music-only"

    def test_partial_quality_low_confidence(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        # Enough words but low confidence
        words = [_make_word(f"word{i}", 0.2) for i in range(20)]
        mock_response = _make_deepgram_response(words)

        with (
            patch("src.capture.DeepgramClient", return_value=_patch_deepgram(mock_response)),
            patch.dict("os.environ", {"DEEPGRAM_API_KEY": "test-key"}),
        ):
            result = transcribe(audio)

        assert result["transcription_quality"] == "partial"

    def test_empty_transcript_is_music_only(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        mock_response = _make_deepgram_response([], transcript="")

        with (
            patch("src.capture.DeepgramClient", return_value=_patch_deepgram(mock_response)),
            patch.dict("os.environ", {"DEEPGRAM_API_KEY": "test-key"}),
        ):
            result = transcribe(audio)

        assert result["transcription_quality"] == "music-only"

    def test_raises_on_missing_api_key(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        with patch.dict("os.environ", {}, clear=True):
            with pytest.raises(ValueError, match="DEEPGRAM_API_KEY"):
                transcribe(audio)

    def test_uses_nova3_model(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        words = [_make_word(f"word{i}", 0.9) for i in range(10)]
        mock_response = _make_deepgram_response(words)
        mock_client = _patch_deepgram(mock_response)

        with (
            patch("src.capture.DeepgramClient", return_value=mock_client),
            patch.dict("os.environ", {"DEEPGRAM_API_KEY": "test-key"}),
        ):
            transcribe(audio)

        call_kwargs = mock_client.listen.v1.media.transcribe_file.call_args.kwargs
        assert call_kwargs.get("model") == "nova-3"
        assert call_kwargs.get("smart_format") is True

    def test_confidence_averaged_correctly(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        # 12 words: first 2 at 0.8 and 0.6, rest at 0.7
        words = [_make_word("hello", 0.8), _make_word("world", 0.6)]
        words += [_make_word(f"w{i}", 0.7) for i in range(10)]
        mock_response = _make_deepgram_response(words)

        with (
            patch("src.capture.DeepgramClient", return_value=_patch_deepgram(mock_response)),
            patch.dict("os.environ", {"DEEPGRAM_API_KEY": "test-key"}),
        ):
            result = transcribe(audio)

        # (0.8 + 0.6 + 10*0.7) / 12 = 8.4/12 = 0.7
        assert abs(result["confidence"] - 0.7) < 0.01

    def test_duration_extracted_from_metadata(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        words = [_make_word(f"word{i}", 0.9) for i in range(10)]
        mock_response = _make_deepgram_response(words, duration=45.5)

        with (
            patch("src.capture.DeepgramClient", return_value=_patch_deepgram(mock_response)),
            patch.dict("os.environ", {"DEEPGRAM_API_KEY": "test-key"}),
        ):
            result = transcribe(audio)

        assert result["duration_s"] == 45.5

    def test_language_is_en(self, tmp_path: Path) -> None:
        audio = tmp_path / "test.m4a"
        audio.write_bytes(b"fake")
        words = [_make_word(f"w{i}", 0.9) for i in range(10)]
        mock_response = _make_deepgram_response(words)

        with (
            patch("src.capture.DeepgramClient", return_value=_patch_deepgram(mock_response)),
            patch.dict("os.environ", {"DEEPGRAM_API_KEY": "test-key"}),
        ):
            result = transcribe(audio)

        assert result["language"] == "en"
