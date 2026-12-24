"""Asynchronous TypeSafe System One transport and decision client."""

import asyncio
import json
import math
from typing import Literal, TypeVar

import httpx

from core.config.default import VERSION
from core.provider import (
    ChoiceResponse,
    DecisionContent,
    DecisionModelClient,
    DecisionResponse,
    ModelInfo,
    NoulResponse,
    ProviderAPIError,
    ScoreResponse,
)
from core.provider.decision_model import validate_decision_content
from core.provider.openai_compatible import proxy_url

DEFAULT_BASE_URL = "https://api.typesafe.ai/v1"


async def request_json(
    config: dict,
    method: str,
    path: str,
    *,
    timeout: float,
    body=None,
    http_client: httpx.AsyncClient,
):
    """Send one bounded request without exposing credentials or content in errors."""
    api_key = config.get("api_key")
    if not api_key:
        raise ProviderAPIError("TypeSafe API key is not configured")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("TypeSafe timeout must be a positive finite number")
    base_url = ((config.get("base_url") or "").strip() or DEFAULT_BASE_URL).rstrip("/")
    headers = httpx.Headers(
        {
            "Authorization": f"Bearer {api_key}",
            "User-Agent": f"kira-ai/{VERSION.removeprefix('v')}",
        }
    )
    advanced = config.get("section_advanced") or {}
    headers.update(advanced.get("headers") or {})
    content = None
    if body is not None:
        try:
            content = json.dumps(body, ensure_ascii=False, allow_nan=False).encode(
                "utf-8"
            )
        except (TypeError, ValueError, RecursionError):
            raise ValueError(
                "TypeSafe request must contain finite JSON values"
            ) from None
        headers["Content-Type"] = "application/json"
    try:
        response = await asyncio.wait_for(
            http_client.request(
                method, f"{base_url}/{path}", headers=headers, content=content
            ),
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        raise ProviderAPIError(
            f"TypeSafe API returned HTTP {exc.response.status_code}"
        ) from None
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise ProviderAPIError("TypeSafe API request timed out") from None
    except httpx.RequestError:
        raise ProviderAPIError("TypeSafe API connection failed") from None
    except ValueError:
        raise ProviderAPIError("TypeSafe API returned invalid JSON") from None


ResponseT = TypeVar("ResponseT", bound=DecisionResponse)


class TypeSafeDecisionClient(DecisionModelClient):
    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: httpx.AsyncClient | None = None

    async def initialize(self) -> None:
        self.client = httpx.AsyncClient(
            proxy=proxy_url(self.model.provider_config),
            timeout=float(self.model.model_config.get("timeout", 30)),
        )

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.aclose()

    async def noul(
        self,
        state: DecisionContent,
        instructions: DecisionContent | None = None,
        *,
        criteria: dict[Literal["true", "false"], DecisionContent | None] | None = None,
    ) -> NoulResponse:
        """Evaluate a yes/no question described by instructions or criteria."""
        validate_decision_content(state)
        if instructions is not None:
            validate_decision_content(instructions)
        if criteria is not None:
            if not isinstance(criteria, dict):
                raise ValueError("Noul criteria must be a dictionary")
            for key, description in criteria.items():
                if key not in ("true", "false"):
                    raise ValueError(
                        "Noul criteria must use only 'true' and 'false' keys"
                    )
                if description is not None:
                    validate_decision_content(description)
        if instructions is None and not any(
            value is not None for value in (criteria or {}).values()
        ):
            raise ValueError(
                "Noul requires instructions or a true/false criterion description"
            )
        return await self._request(
            state,
            {
                "type": "noul",
                "instructions": instructions,
                "criteria": criteria,
            },
            NoulResponse,
        )

    async def choice(
        self,
        state: DecisionContent,
        instructions: DecisionContent | None = None,
        *,
        criteria: dict[str, DecisionContent | None],
    ) -> ChoiceResponse:
        validate_decision_content(state)
        if instructions is not None:
            validate_decision_content(instructions)
        if not isinstance(criteria, dict) or not 1 <= len(criteria) <= 255:
            raise ValueError("Choice requires between 1 and 255 options")
        for key, description in criteria.items():
            if not isinstance(key, str):
                raise ValueError("Choice keys must be strings")
            if description is not None:
                validate_decision_content(description)
        result = await self._request(
            state,
            {
                "type": "choice",
                "instructions": instructions,
                "criteria": criteria,
            },
            ChoiceResponse,
        )
        if (
            result.choice not in criteria
            or result.probabilities.keys() != criteria.keys()
        ):
            raise ProviderAPIError("TypeSafe API returned mismatched choices")
        return result

    async def score(
        self,
        state: DecisionContent,
        instructions: DecisionContent | None = None,
        *,
        criteria: list[DecisionContent],
    ) -> ScoreResponse:
        validate_decision_content(state)
        if instructions is not None:
            validate_decision_content(instructions)
        if not isinstance(criteria, list) or not 2 <= len(criteria) <= 10:
            raise ValueError("Score requires between 2 and 10 levels")
        for level in criteria:
            validate_decision_content(level)
        result = await self._request(
            state,
            {
                "type": "score",
                "instructions": instructions,
                "criteria": criteria,
            },
            ScoreResponse,
        )
        levels = {str(index) for index in range(len(criteria))}
        if (
            result.score > len(criteria) - 1
            or result.probabilities.keys() != levels
            or result.legend.keys() != levels
        ):
            raise ProviderAPIError("TypeSafe API returned mismatched score levels")
        return result

    async def _request(
        self,
        state: DecisionContent,
        question: dict,
        response_type: type[ResponseT],
    ) -> ResponseT:
        body = {
            "model": self.model.model_name,
            "state": state,
            "questions": {
                "decision": {
                    key: value for key, value in question.items() if value is not None
                }
            },
        }
        data = await request_json(
            self.model.provider_config,
            "POST",
            "systemone",
            timeout=float(self.model.model_config.get("timeout", 30)),
            body=body,
            http_client=self.client,
        )
        try:
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("answers"), dict)
                or set(data["answers"]) != {"decision"}
            ):
                raise ValueError("Mismatched questions")
            answer = data["answers"]["decision"]
            if not isinstance(answer, dict):
                raise ValueError("Invalid answer")
            result = response_type.model_validate(
                {
                    **answer,
                    "model": data["model"],
                    "usage": data["usage"],
                }
            )
            if isinstance(result, (ChoiceResponse, ScoreResponse)) and not math.isclose(
                sum(result.probabilities.values()), 1, abs_tol=0.01
            ):
                raise ValueError("Invalid probability distribution")
        except (KeyError, ValueError):
            raise ProviderAPIError(
                "TypeSafe API returned an invalid decision response"
            ) from None
        return result
