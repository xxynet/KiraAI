from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Reported token counts. Input includes cached tokens."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None

    def __add__(self, other: TokenUsage) -> TokenUsage:
        """Sum reported counts across independent calls, leaving unreported fields unknown."""
        if not isinstance(other, TokenUsage):
            return NotImplemented

        def add(left: int | None, right: int | None) -> int | None:
            if left is None:
                return right
            if right is None:
                return left
            return left + right

        return TokenUsage(
            input_tokens=add(self.input_tokens, other.input_tokens),
            output_tokens=add(self.output_tokens, other.output_tokens),
            cached_tokens=add(self.cached_tokens, other.cached_tokens),
        )

    def merge(self, incoming: TokenUsage) -> TokenUsage:
        """Update cumulative counts from a later snapshot of the same call."""
        return TokenUsage(
            input_tokens=merge_usage_count(self.input_tokens, incoming.input_tokens),
            output_tokens=merge_usage_count(self.output_tokens, incoming.output_tokens),
            cached_tokens=merge_usage_count(self.cached_tokens, incoming.cached_tokens),
        )

    @property
    def has_counts(self) -> bool:
        return any(
            value is not None
            for value in (self.input_tokens, self.output_tokens, self.cached_tokens)
        )

    @property
    def total_tokens(self) -> int | None:
        if self.input_tokens is None or self.output_tokens is None:
            return None
        return self.input_tokens + self.output_tokens

    @classmethod
    def from_dict(cls, usage: Mapping[str, object]) -> TokenUsage:
        return cls(
            input_tokens=_coerce_usage_int(usage.get("input_tokens")),
            output_tokens=_coerce_usage_int(usage.get("output_tokens")),
            cached_tokens=_coerce_usage_int(usage.get("cached_tokens")),
        )

    def to_dict(self) -> dict[str, int | None]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
        }


def _read_usage_field(obj: object, field: str) -> object:
    """Read a field from either a dict or an SDK usage model object."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(field)
    value = getattr(obj, field, None)
    if value is not None:
        return value
    extra = getattr(obj, "model_extra", None)
    if isinstance(extra, dict):
        return extra.get(field)
    return None


def _coerce_usage_int(value: object) -> int | None:
    """Convert a numeric usage value to int while ignoring mocks and booleans."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def extract_openai_usage(usage_obj: object) -> TokenUsage | None:
    """Extract normalized token usage from an OpenAI-compatible usage payload.

    Supports official OpenAI fields and common compatible-gateway variants for
    input, output, and cached prompt tokens.
    """
    if usage_obj is None:
        return None

    input_tokens = _coerce_usage_int(_read_usage_field(usage_obj, "prompt_tokens"))
    if input_tokens is None:
        input_tokens = _coerce_usage_int(_read_usage_field(usage_obj, "input_tokens"))

    output_tokens = _coerce_usage_int(_read_usage_field(usage_obj, "completion_tokens"))
    if output_tokens is None:
        output_tokens = _coerce_usage_int(_read_usage_field(usage_obj, "output_tokens"))

    prompt_details = _read_usage_field(usage_obj, "prompt_tokens_details")
    input_details = _read_usage_field(usage_obj, "input_tokens_details")
    cached_candidates = (
        _coerce_usage_int(_read_usage_field(prompt_details, "cached_tokens")),
        _coerce_usage_int(_read_usage_field(usage_obj, "prompt_cache_hit_tokens")),
        _coerce_usage_int(_read_usage_field(usage_obj, "cache_read_input_tokens")),
        _coerce_usage_int(_read_usage_field(input_details, "cached_tokens")),
    )
    cached_tokens: int | None = None
    for candidate in cached_candidates:
        if candidate is None:
            continue
        if candidate > 0:
            cached_tokens = candidate
            break
        if cached_tokens is None:
            cached_tokens = candidate

    if input_tokens is None and output_tokens is None and cached_tokens is None:
        return None

    return TokenUsage(input_tokens, output_tokens, cached_tokens)


def merge_usage_count(current: int | None, incoming: int | None) -> int | None:
    """Retain a reported count when a later snapshot omits it or sends a placeholder."""
    if incoming is None or (current and incoming <= 0):
        return current
    return incoming
