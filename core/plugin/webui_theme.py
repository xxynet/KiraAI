"""Validation for plugin-owned WebUI custom properties."""

import re
from collections.abc import Mapping


def _is_valid_theme_value(value: str) -> bool:
    if not value.strip() or re.search(
        r"[;{}<>\\\x00-\x1f\x7f]|/\*|\*/|!\s*important|url\s*\(", value, re.IGNORECASE
    ):
        return False
    closing = []
    quote = None
    for char in value:
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char in "([":
            closing.append(")" if char == "(" else "]")
        elif char in ")]" and (not closing or closing.pop() != char):
            return False
    return not closing and quote is None


def validate_theme_tokens(tokens: Mapping[str, str] | None) -> dict[str, str]:
    if tokens is None:
        return {}
    if not isinstance(tokens, Mapping):
        raise TypeError("WebUI theme tokens must be a mapping")
    result = {}
    for name, value in tokens.items():
        if not isinstance(name, str) or not re.fullmatch(r"--[a-z][a-z0-9-]*", name):
            raise ValueError(f"Invalid WebUI theme token name: {name!r}")
        if not isinstance(value, str) or not _is_valid_theme_value(value):
            raise ValueError(f"Invalid WebUI theme token value for {name}: {value!r}")
        result[name] = value
    return result
