"""Compatible client for System One decision endpoints."""

import asyncio
import json
import math

import httpx

from .decision_model import (
    ChoiceResponse,
    DecisionBatchRequest,
    DecisionBatchResponse,
    DecisionUsage,
    NoulResponse,
    ScoreResponse,
)
from .model_info import ModelInfo
from .openai_compatible import build_llm_default_headers, proxy_url
from .provider import DecisionModelClient, ProviderAPIError


class SystemOneCompatibleDecisionClient(DecisionModelClient):
    """Decision client for endpoints implementing the System One protocol."""

    api_name = "System One API"
    default_base_url = ""

    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: httpx.AsyncClient | None = None

    @property
    def timeout(self) -> float:
        return float((self.model.model_config or {}).get("timeout", 30))

    async def initialize(self) -> None:
        self.client = httpx.AsyncClient(
            proxy=proxy_url(self.model.provider_config), timeout=self.timeout
        )

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.aclose()

    @classmethod
    def endpoint(cls, config: dict, path: str) -> str:
        base_url = (config.get("base_url") or "").strip() or cls.default_base_url
        if not base_url:
            raise ProviderAPIError(f"{cls.api_name} requires a base URL")
        return f"{base_url.rstrip('/')}/{path}"

    @classmethod
    def headers(cls, config: dict) -> httpx.Headers:
        key = (config.get("api_key") or "").strip()
        if not key:
            raise ProviderAPIError(f"{cls.api_name} key is not configured")
        headers = httpx.Headers(build_llm_default_headers(config))
        headers["Authorization"] = f"Bearer {key}"
        return headers

    @classmethod
    async def request_json(
        cls,
        config: dict,
        method: str,
        path: str,
        *,
        timeout: float,
        http_client: httpx.AsyncClient,
        body: dict | None = None,
    ):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError(f"{cls.api_name} timeout must be a positive finite number")
        headers = cls.headers(config)
        url = cls.endpoint(config, path)
        content = None
        if body is not None:
            try:
                content = json.dumps(body, ensure_ascii=False, allow_nan=False).encode(
                    "utf-8"
                )
            except (TypeError, ValueError, RecursionError):
                raise ValueError(
                    f"{cls.api_name} request must contain finite JSON values"
                ) from None
            headers["Content-Type"] = "application/json"
        try:
            response = await asyncio.wait_for(
                http_client.request(method, url, headers=headers, content=content),
                timeout=timeout,
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            raise ProviderAPIError(
                f"{cls.api_name} returned HTTP {exc.response.status_code}"
            ) from None
        except (asyncio.TimeoutError, httpx.TimeoutException):
            raise ProviderAPIError(f"{cls.api_name} request timed out") from None
        except httpx.InvalidURL:
            raise ProviderAPIError(f"{cls.api_name} URL is invalid") from None
        except httpx.RequestError:
            raise ProviderAPIError(f"{cls.api_name} connection failed") from None
        except ValueError:
            raise ProviderAPIError(f"{cls.api_name} returned invalid JSON") from None

    def build_body(self, request: DecisionBatchRequest) -> dict:
        return {"model": self.model.model_name, **request.model_dump(exclude_none=True)}

    async def batch(self, request: DecisionBatchRequest) -> DecisionBatchResponse:
        if self.client is None:
            raise ProviderAPIError(f"{self.api_name} client is not initialized")
        data = await self.request_json(
            self.model.provider_config or {},
            "POST",
            "systemone",
            timeout=self.timeout,
            body=self.build_body(request),
            http_client=self.client,
        )
        if not isinstance(data, dict):
            raise ProviderAPIError(f"{self.api_name} returned an unexpected response")
        return self.parse_answers(data, request)

    @staticmethod
    def parse_usage(usage: dict) -> DecisionUsage:
        return DecisionUsage.model_validate(usage)

    @staticmethod
    def probability_tolerance(count: int) -> float:
        return 0.01

    def parse_answers(
        self, data: dict, request: DecisionBatchRequest
    ) -> DecisionBatchResponse:
        api = self.api_name
        questions = request.questions
        types = {"noul": NoulResponse, "choice": ChoiceResponse, "score": ScoreResponse}
        try:
            usage = self.parse_usage(data["usage"])
            answers = data["answers"]
            if not isinstance(answers, dict) or answers.keys() != questions.keys():
                raise ValueError("Mismatched questions")
            results = {}
            for name, question in questions.items():
                answer = answers[name]
                result = types[question.type].model_validate(
                    {**answer, "model": data["model"], "usage": usage}
                )
                if isinstance(result, (ChoiceResponse, ScoreResponse)):
                    tolerance = self.probability_tolerance(len(result.probabilities))
                    if not math.isclose(
                        sum(result.probabilities.values()), 1, abs_tol=tolerance
                    ):
                        raise ValueError("Invalid probability distribution")
                    criteria = question.criteria
                    if isinstance(result, ChoiceResponse):
                        if (
                            result.choice not in criteria
                            or result.probabilities.keys() != criteria.keys()
                        ):
                            raise ProviderAPIError(
                                f"{api} returned mismatched choices for {name}"
                            )
                    else:
                        levels = {str(index) for index in range(len(criteria))}
                        if (
                            result.score > len(criteria) - 1
                            or result.probabilities.keys() != levels
                            or result.legend.keys() != levels
                        ):
                            raise ProviderAPIError(
                                f"{api} returned mismatched score levels for {name}"
                            )
                results[name] = result
            return DecisionBatchResponse(
                model=data["model"], usage=usage, answers=results
            )
        except (KeyError, TypeError, ValueError):
            raise ProviderAPIError(
                f"{api} returned an invalid decision response"
            ) from None
