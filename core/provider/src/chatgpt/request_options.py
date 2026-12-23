def proxy_url(config: dict) -> str | None:
    advanced = config.get("section_advanced") or {}
    proxy = advanced.get("proxy") if isinstance(advanced, dict) else None
    return (proxy.strip() or None) if isinstance(proxy, str) else None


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
