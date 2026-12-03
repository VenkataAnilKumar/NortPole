"""Context budgeting works without tiktoken's downloaded encoding file."""

from collections.abc import Iterator
from unittest.mock import patch

import pytest

from nortpole.agents import compaction
from nortpole.agents.compaction import (
    ApproximateEncoding,
    count_tokens,
    head_and_tail_tokens,
)


@pytest.fixture(autouse=True)
def _fresh_encoder() -> Iterator[None]:
    compaction._encoder.cache_clear()
    yield
    compaction._encoder.cache_clear()


@pytest.mark.parametrize(
    "text",
    ["", "a", "abcd", "abcde", "naïve café ☕ 東京 🙂🙂🙂", "line\nbreak\t" * 50],
)
def test_approximate_encoding_round_trips(text: str) -> None:
    encoding = ApproximateEncoding()
    tokens = encoding.encode(text, disallowed_special=())

    assert encoding.decode_bytes(tokens).decode("utf-8") == text
    assert len(tokens) == -(-len(text) // 4)


def test_approximate_encoding_is_stateless() -> None:
    assert ApproximateEncoding().encode("same text") == ApproximateEncoding().encode(
        "same text"
    )


def test_offline_setting_skips_tiktoken(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NORTPOLE_OFFLINE_TOKENIZER", "true")
    with patch("tiktoken.get_encoding", side_effect=AssertionError("downloaded")):
        assert count_tokens("x" * 40) == 10


def test_failed_download_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NORTPOLE_OFFLINE_TOKENIZER", raising=False)
    with patch("tiktoken.get_encoding", side_effect=OSError("blocked")):
        assert isinstance(compaction._encoder(), ApproximateEncoding)


def test_head_and_tail_keep_whole_characters_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NORTPOLE_OFFLINE_TOKENIZER", "true")
    text = "🙂" * 30 + "middle" + "東" * 30

    head, tail, total = head_and_tail_tokens(text, 6)

    assert total == -(-len(text) // 4)
    assert text.startswith(head) and text.endswith(tail)
    assert head and tail
