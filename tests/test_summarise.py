"""Tests for Claude Haiku 4.5 summarisation."""

import json
from typing import Any
from unittest.mock import MagicMock, patch

import anthropic
import pytest

from src.capture import CLAUDE_MODEL, summarise

GOOD_TRANSCRIPT: dict[str, Any] = {
    "text": "Today we're going to talk about the three most important habits for productivity. First, wake up early and plan your day. Second, do deep work in the morning. Third, review your progress each evening.",
    "confidence": 0.92,
    "duration_s": 45.0,
    "words": 40,
    "transcription_quality": "good",
}

MUSIC_ONLY_TRANSCRIPT: dict[str, Any] = {
    "text": "",
    "confidence": 0.0,
    "duration_s": 30.0,
    "words": 0,
    "transcription_quality": "music-only",
}

CAPTION_META: dict[str, Any] = {
    "title": "Productivity habits",
    "description": "Three habits that changed my life #productivity",
    "uploader_id": "productivityguru",
}

VALID_JSON_RESPONSE = json.dumps(
    {
        "title": "Three key productivity habits",
        "summary": "The creator shares three daily habits that boost productivity. These are waking early, morning deep work, and evening review.",
        "key_ideas": [
            "Wake up early to plan your day",
            "Do deep work in the morning",
            "Review progress each evening",
        ],
        "tags": ["productivity", "habits", "morning-routine"],
    }
)


def _make_message_response(content: str) -> MagicMock:
    mock_content = MagicMock()
    mock_content.text = content
    message = MagicMock()
    message.content = [mock_content]
    return message


class TestSummarise:
    def test_returns_expected_keys(self) -> None:
        with (
            patch("src.capture.anthropic.Anthropic") as mock_anthropic_cls,
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}),
        ):
            mock_anthropic_cls.return_value.messages.create.return_value = _make_message_response(
                VALID_JSON_RESPONSE
            )
            result = summarise(GOOD_TRANSCRIPT, CAPTION_META)

        assert "title" in result
        assert "summary" in result
        assert "key_ideas" in result
        assert "tags" in result
        assert "music_only" in result

    def test_uses_correct_model_id(self) -> None:
        with (
            patch("src.capture.anthropic.Anthropic") as mock_anthropic_cls,
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}),
        ):
            mock_anthropic_cls.return_value.messages.create.return_value = _make_message_response(
                VALID_JSON_RESPONSE
            )
            summarise(GOOD_TRANSCRIPT, CAPTION_META)

        call_kwargs = mock_anthropic_cls.return_value.messages.create.call_args.kwargs
        assert call_kwargs["model"] == CLAUDE_MODEL

    def test_uses_prompt_caching(self) -> None:
        with (
            patch("src.capture.anthropic.Anthropic") as mock_anthropic_cls,
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}),
        ):
            mock_anthropic_cls.return_value.messages.create.return_value = _make_message_response(
                VALID_JSON_RESPONSE
            )
            summarise(GOOD_TRANSCRIPT, CAPTION_META)

        call_kwargs = mock_anthropic_cls.return_value.messages.create.call_args.kwargs
        system = call_kwargs["system"]
        assert isinstance(system, list)
        assert any(block.get("cache_control", {}).get("type") == "ephemeral" for block in system)

    def test_music_only_skips_claude(self) -> None:
        with (
            patch("src.capture.anthropic.Anthropic") as mock_anthropic_cls,
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}),
        ):
            result = summarise(MUSIC_ONLY_TRANSCRIPT, CAPTION_META)

        mock_anthropic_cls.return_value.messages.create.assert_not_called()
        assert result["music_only"] is True

    def test_empty_transcript_skips_claude(self) -> None:
        empty_transcript: dict[str, Any] = {
            **GOOD_TRANSCRIPT,
            "text": "",
            "transcription_quality": "music-only",
        }
        with (
            patch("src.capture.anthropic.Anthropic") as mock_anthropic_cls,
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}),
        ):
            result = summarise(empty_transcript, CAPTION_META)

        mock_anthropic_cls.return_value.messages.create.assert_not_called()
        assert result["music_only"] is True

    def test_parses_json_response(self) -> None:
        with (
            patch("src.capture.anthropic.Anthropic") as mock_anthropic_cls,
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}),
        ):
            mock_anthropic_cls.return_value.messages.create.return_value = _make_message_response(
                VALID_JSON_RESPONSE
            )
            result = summarise(GOOD_TRANSCRIPT, CAPTION_META)

        assert result["title"] == "Three key productivity habits"
        assert len(result["key_ideas"]) == 3
        assert "productivity" in result["tags"]
        assert result["music_only"] is False

    def test_rate_limit_retries_and_fallback(self) -> None:
        with (
            patch("src.capture.anthropic.Anthropic") as mock_anthropic_cls,
            patch("src.capture.time.sleep"),
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}),
        ):
            mock_anthropic_cls.return_value.messages.create.side_effect = anthropic.RateLimitError(
                message="rate limit",
                response=MagicMock(),
                body={},
            )
            result = summarise(GOOD_TRANSCRIPT, CAPTION_META)

        # After 4 failed attempts, returns fallback
        assert "Rate limit" in result["summary"]
        assert mock_anthropic_cls.return_value.messages.create.call_count == 4

    def test_raises_on_missing_api_key(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
                summarise(GOOD_TRANSCRIPT, CAPTION_META)

    def test_handles_json_with_surrounding_text(self) -> None:
        wrapped = f"Sure, here is the JSON:\n{VALID_JSON_RESPONSE}\nHope that helps!"
        with (
            patch("src.capture.anthropic.Anthropic") as mock_anthropic_cls,
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}),
        ):
            mock_anthropic_cls.return_value.messages.create.return_value = _make_message_response(
                wrapped
            )
            result = summarise(GOOD_TRANSCRIPT, CAPTION_META)

        assert result["title"] == "Three key productivity habits"

    def test_raises_on_non_json_response(self) -> None:
        with (
            patch("src.capture.anthropic.Anthropic") as mock_anthropic_cls,
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}),
        ):
            mock_anthropic_cls.return_value.messages.create.return_value = _make_message_response(
                "not json at all"
            )
            with pytest.raises(ValueError, match="non-JSON"):
                summarise(GOOD_TRANSCRIPT, CAPTION_META)
