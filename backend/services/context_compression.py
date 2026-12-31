"""Dynamic context compression for post-retrieval / post-rerank DCR hits."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Literal, Optional, Sequence

from backend.schemas.retrieval import RetrievalHitSchema

CompressionStrategy = Literal["extractive", "sentence_prune", "budget_trim"]

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass
class HitCompression:
    compressed_text: str
    compression_ratio: float


@dataclass
class CompressionResult:
    compressed_context: str
    original_chars: int
    compressed_chars: int
    compression_ratio: float
    per_hit: List[HitCompression]


def _tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _split_sentences(text: str) -> List[str]:
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(text.strip()) if p.strip()]
    return parts if parts else ([text.strip()] if text.strip() else [])


def _compute_budget(
    hits: Sequence[RetrievalHitSchema],
    *,
    max_context_tokens: Optional[int],
    max_context_chars: Optional[int],
) -> int:
    if max_context_chars is not None:
        return max(1, max_context_chars)
    if max_context_tokens is not None:
        return max(1, max_context_tokens * 4)
    total_raw = sum(len(h.text) for h in hits)
    if total_raw == 0:
        return 0
    dynamic_cap = max(600, len(hits) * 450)
    return min(dynamic_cap, max(600, int(total_raw * 0.65)))


def _extractive_compress(
    query_tokens: set[str],
    hits: Sequence[RetrievalHitSchema],
    budget: int,
) -> List[str]:
    scored_items: List[tuple[float, int, int, str]] = []
    for h_idx, hit in enumerate(hits):
        rank_bonus = 1.0 / float(max(hit.rank, h_idx + 1))
        sentences = _split_sentences(hit.text)
        for s_idx, sent in enumerate(sentences):
            sent_tokens = _tokenize(sent)
            overlap = (
                len(query_tokens & sent_tokens) / float(len(query_tokens))
                if query_tokens
                else 0.0
            )
            score = overlap * 2.0 + rank_bonus
            scored_items.append((score, h_idx, s_idx, sent))

    scored_items.sort(key=lambda x: x[0], reverse=True)

    selected_by_hit: dict[int, List[tuple[int, str]]] = {i: [] for i in range(len(hits))}
    used = 0
    for _, h_idx, s_idx, sent in scored_items:
        sep = 2 if used > 0 else 0
        if used + sep + len(sent) <= budget:
            selected_by_hit[h_idx].append((s_idx, sent))
            used += sep + len(sent)

    # Fallback if even the highest-scoring sentence exceeded budget
    if used == 0 and scored_items and budget > 0:
        _, h_idx, s_idx, sent = scored_items[0]
        selected_by_hit[h_idx].append((s_idx, sent[:budget]))

    out: List[str] = []
    for h_idx in range(len(hits)):
        chosen = sorted(selected_by_hit[h_idx], key=lambda x: x[0])
        out.append(" ".join(s for _, s in chosen))
    return out


def _sentence_prune_compress(
    query_tokens: set[str],
    hits: Sequence[RetrievalHitSchema],
    budget: int,
) -> List[str]:
    hit_sentences: List[List[tuple[float, int, str]]] = []
    for h_idx, hit in enumerate(hits):
        rank_weight = 1.0 / float(max(hit.rank, h_idx + 1))
        sents = _split_sentences(hit.text)
        scored: List[tuple[float, int, str]] = []
        for s_idx, sent in enumerate(sents):
            sent_tokens = _tokenize(sent)
            overlap = (
                len(query_tokens & sent_tokens) / float(len(query_tokens))
                if query_tokens
                else 0.0
            )
            scored.append((overlap + rank_weight, s_idx, sent))
        hit_sentences.append(scored)

    def _current_texts() -> List[str]:
        return [" ".join(s for _, _, s in sorted(sents, key=lambda x: x[1])) for sents in hit_sentences]

    def _total_len(texts: List[str]) -> int:
        non_empty = [t for t in texts if t]
        if not non_empty:
            return 0
        return sum(len(t) for t in non_empty) + 2 * (len(non_empty) - 1)

    # Prune lowest-signal sentences from lower-ranked hits first
    while _total_len(_current_texts()) > budget:
        removed = False
        for h_idx in range(len(hit_sentences) - 1, -1, -1):
            if len(hit_sentences[h_idx]) > 1 or (h_idx > 0 and len(hit_sentences[h_idx]) == 1):
                lowest_pos = min(range(len(hit_sentences[h_idx])), key=lambda i: hit_sentences[h_idx][i][0])
                hit_sentences[h_idx].pop(lowest_pos)
                removed = True
                break
        if not removed:
            break

    texts = _current_texts()
    if _total_len(texts) > budget and texts and texts[0]:
        texts[0] = texts[0][:budget]
        for i in range(1, len(texts)):
            texts[i] = ""
    return texts


def _budget_trim_compress(hits: Sequence[RetrievalHitSchema], budget: int) -> List[str]:
    out: List[str] = []
    used = 0
    for hit in hits:
        text = hit.text.strip()
        if not text or used >= budget:
            out.append("")
            continue
        sep = 2 if used > 0 else 0
        remaining = budget - used - sep
        if remaining <= 0:
            out.append("")
            continue
        if len(text) <= remaining:
            out.append(text)
            used += sep + len(text)
        else:
            out.append(text[:remaining])
            used = budget
    return out


def compress_hits(
    query: str,
    hits: Sequence[RetrievalHitSchema],
    *,
    strategy: CompressionStrategy = "extractive",
    max_context_tokens: Optional[int] = None,
    max_context_chars: Optional[int] = None,
) -> CompressionResult:
    """Compress ranked retrieval hits into a budgeted context string."""
    if not hits:
        return CompressionResult(
            compressed_context="",
            original_chars=0,
            compressed_chars=0,
            compression_ratio=0.0,
            per_hit=[],
        )

    original_chars = sum(len(h.text) for h in hits)
    budget = _compute_budget(
        hits,
        max_context_tokens=max_context_tokens,
        max_context_chars=max_context_chars,
    )
    query_tokens = _tokenize(query)

    if strategy == "sentence_prune":
        compressed_parts = _sentence_prune_compress(query_tokens, hits, budget)
    elif strategy == "budget_trim":
        compressed_parts = _budget_trim_compress(hits, budget)
    else:
        compressed_parts = _extractive_compress(query_tokens, hits, budget)

    non_empty = [p for p in compressed_parts if p]
    compressed_context = "\n\n".join(non_empty)
    if budget > 0 and len(compressed_context) > budget:
        compressed_context = compressed_context[:budget]

    compressed_chars = len(compressed_context)
    overall_ratio = round(compressed_chars / float(max(original_chars, 1)), 4)

    per_hit: List[HitCompression] = []
    for hit, comp_text in zip(hits, compressed_parts):
        orig_len = max(len(hit.text), 1)
        per_hit.append(
            HitCompression(
                compressed_text=comp_text,
                compression_ratio=round(len(comp_text) / float(orig_len), 4),
            )
        )

    return CompressionResult(
        compressed_context=compressed_context,
        original_chars=original_chars,
        compressed_chars=compressed_chars,
        compression_ratio=overall_ratio,
        per_hit=per_hit,
    )
