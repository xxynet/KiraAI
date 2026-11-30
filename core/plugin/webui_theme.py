"""Validation for plugin-owned WebUI custom properties."""

import re
from collections.abc import Mapping


def validate_theme_tokens(tokens: Mapping[str, str] | None) -> dict[str, str]:
    if tokens is None:
        return {}
    if not isinstance(tokens, Mapping):
        raise TypeError("WebUI theme tokens must be a mapping")
    result = {}
    for name, value in tokens.items():
        if not isinstance(name, str) or not re.fullmatch(r"--[a-z][a-z0-9-]*", name):
            raise ValueError(f"Invalid WebUI theme token name: {name!r}")
        if not isinstance(value, str) or not value.strip() or re.search(
            r"[;{}<>]|/\*|!\s*important|url\s*\(", value, re.IGNORECASE
        ):
            raise ValueError(f"Invalid WebUI theme token value for {name}: {value!r}")
        result[name] = value
    return result
