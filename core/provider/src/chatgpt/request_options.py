def model_headers(config: dict) -> dict[str, str]:
    advanced = config.get("section_advanced") or {}
    headers = advanced.get("headers") if isinstance(advanced, dict) else None
    if not isinstance(headers, dict):
        return {}
    return {
        key: str(value)
        for key, value in headers.items()
        if value is not None and key.lower() != "authorization"
    }
