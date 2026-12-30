from functools import lru_cache
from ipaddress import ip_address, ip_network

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.config.default import DEFAULT_CONFIG

_SECURITY = DEFAULT_CONFIG["security"]
_LIMIT = _SECURITY["login_rate_limit"]


class LoginRateLimit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    enabled: bool = _LIMIT["enabled"]
    window_seconds: int = Field(default=_LIMIT["window_seconds"], ge=1, le=86400)
    max_failures: int = Field(default=_LIMIT["max_failures"], ge=1, le=10000)
    global_enabled: bool = _LIMIT["global_enabled"]
    global_max_failures: int = Field(
        default=_LIMIT["global_max_failures"], ge=1, le=10000
    )


@lru_cache(maxsize=128)
def _proxy_network(value: str):
    network = ip_network(value)
    if not network.prefixlen or "%" in value:
        raise ValueError("Expected a specific proxy IP or subnet")
    return network


class LoginSecurity(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    login_rate_limit: LoginRateLimit = Field(default_factory=LoginRateLimit)
    trust_proxy_headers: bool = _SECURITY["trust_proxy_headers"]
    trusted_proxies: list[str] = Field(
        default=_SECURITY["trusted_proxies"], max_length=128
    )

    @classmethod
    def apply_patch(cls, current: dict, patch: dict) -> dict:
        """Validate the effective policy without persisting implicit defaults."""
        merged = current | patch
        limits = patch.get("login_rate_limit")
        if isinstance(limits, dict) and isinstance(
            current.get("login_rate_limit"), dict
        ):
            merged["login_rate_limit"] = current["login_rate_limit"] | limits
        return cls.model_validate(merged).model_dump(exclude_unset=True)

    @field_validator("trusted_proxies")
    @classmethod
    def validate_proxies(cls, values: list[str]) -> list[str]:
        for value in values:
            _proxy_network(value)
        return values

    def client_key(self, request: Request) -> str:
        peer = request.client.host if request.client else "unknown"
        if not self.trust_proxy_headers or not self.trusted_proxies:
            return peer
        networks = [_proxy_network(value) for value in self.trusted_proxies]
        try:
            source = ip_address(peer)
            if not any(source in network for network in networks):
                return peer
            forwarded = request.headers.getlist("x-forwarded-for")
            if not forwarded:
                forwarded = request.headers.getlist("x-real-ip")
                if len(forwarded) != 1 or "," in forwarded[0]:
                    return peer
            # Walk from the nearest proxy. Never trust a client-supplied prefix.
            for part in reversed(",".join(forwarded).split(",")):
                if "%" in part:
                    return peer
                address = ip_address(part.strip())
                if not any(address in network for network in networks):
                    return str(address)
        except ValueError:
            return peer
        return peer
