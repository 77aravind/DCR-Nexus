"""Stage 11 — Token measurement.

Provides a single, shared token counter used by both pipelines to guarantee
that every token count in the comparison table is produced by the same code path.
"""

from __future__ import annotations

import re

from ingestion.tokenizer_utils import _load_real_encoding, count_tokens, using_fallback

_APPROX_TOKEN_RE = re.compile(r"\S+\s*")


class TokenCounter:
    """Wrap tiktoken so every module uses the same encoding, with offline fallback."""

    def __init__(self, encoding_name: str = "o200k_base") -> None:
        self.encoding_name = encoding_name
        self._enc = _load_real_encoding(encoding_name)

    @property
    def is_estimated(self) -> bool:
        """True when tiktoken could not load and approximate counting is used."""
        return self._enc is None or using_fallback(self.encoding_name)

    # ------------------------------------------------------------------ #
    def count(self, text: str) -> int:
        """Return the number of tokens in *text*."""
        if not text:
            return 0
        if self._enc is not None:
            return len(self._enc.encode(text))
        return count_tokens(text, self.encoding_name)

    def count_messages(self, messages: list[dict]) -> int:
        """Count tokens across a list of {role, content} dicts (OpenAI-style)."""
        total = 0
        for msg in messages:
            total += self.count(msg.get("content", ""))
            total += 4  # per-message overhead (role + separators)
        total += 2  # priming tokens
        return total

    def truncate(self, text: str, max_tokens: int) -> str:
        """Hard-truncate *text* to at most *max_tokens* tokens."""
        if not text or max_tokens <= 0:
            return "" if max_tokens <= 0 else text
        if self._enc is not None:
            tokens = self._enc.encode(text)
            if len(tokens) <= max_tokens:
                return text
            return self._enc.decode(tokens[:max_tokens])
        spans = _APPROX_TOKEN_RE.findall(text)
        if len(spans) <= max_tokens:
            return text
        return "".join(spans[:max_tokens]).rstrip()

    def describe(self) -> dict:
        return {
            "encoding": self.encoding_name,
            "estimated": self.is_estimated,
        }
