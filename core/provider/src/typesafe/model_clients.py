"""TypeSafe System One decision client."""

import httpx

from core.config.default import VERSION
from core.provider import ProviderAPIError
from core.provider.systemone import SystemOneCompatibleDecisionClient

DEFAULT_BASE_URL = "https://api.typesafe.ai/v1"


class TypeSafeDecisionClient(SystemOneCompatibleDecisionClient):
    api_name = "TypeSafe API"
    default_base_url = DEFAULT_BASE_URL

    @classmethod
    def headers(cls, config: dict) -> httpx.Headers:
        api_key = config.get("api_key")
        if not api_key:
            raise ProviderAPIError("TypeSafe API key is not configured")
        headers = httpx.Headers(
            {
                "Authorization": f"Bearer {api_key}",
                "User-Agent": f"kira-ai/{VERSION.removeprefix('v')}",
            }
        )
        advanced = config.get("section_advanced") or {}
        headers.update(advanced.get("headers") or {})
        return headers


# Model discovery uses the same authenticated transport.
request_json = TypeSafeDecisionClient.request_json
