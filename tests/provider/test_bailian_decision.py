import json
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

from core.provider import (
    ChoiceQuestion,
    DecisionBatchRequest,
    DecisionBatchResponse,
    ModelInfo,
    ModelType,
    NoulQuestion,
    ProviderAPIError,
    RemoteModelInfo,
    ScoreQuestion,
)
from core.provider.src.aliyun_bailian import model_clients
from core.provider.src.aliyun_bailian.model_clients import (
    BailianDecisionClient,
    resolve_decision_url,
)
from core.provider.src.aliyun_bailian.provider import BailianProvider

WORKSPACE = "llm-workspace"
SYSTEMONE_URL = (
    f"https://{WORKSPACE}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone"
)


def _model_info(provider_config=None, model_config=None):
    return ModelInfo(
        model_type=ModelType.DECISION,
        model_id="decision-id",
        model_name="decision-model",
        provider_id="bailian",
        provider_name="Bailian",
        provider_config=provider_config
        if provider_config is not None
        else {
            "api_key": "test-key",
            "region": "beijing",
            "workspace_id": WORKSPACE,
        },
        model_config=model_config if model_config is not None else {"timeout": 17},
    )


def _reply(payload, status=200):
    return status, payload


@pytest_asyncio.fixture
async def decision(monkeypatch):
    requests = []
    replies = []
    real_client = httpx.AsyncClient

    def handler(request):
        requests.append(request)
        status, payload = replies.pop(0)
        if isinstance(payload, bytes):
            return httpx.Response(status, content=payload, request=request)
        return httpx.Response(status, json=payload, request=request)

    def client_factory(*args, **kwargs):
        return real_client(
            transport=httpx.MockTransport(handler),
            timeout=kwargs.get("timeout"),
        )

    monkeypatch.setattr(model_clients.httpx, "AsyncClient", client_factory)
    client = BailianDecisionClient(_model_info())
    await client.initialize()
    try:
        yield client, requests, replies
    finally:
        await client.terminate()


def _usage_response(answer):
    return {
        "model": "decision-model",
        "request_id": "req-1",
        "answers": {"decision": answer},
        "usage": {"input_tokens": 12, "total_tokens": 12},
        "latency_ms": 88.5,
    }


def test_resolve_decision_url_variants():
    assert (
        resolve_decision_url({"region": "beijing", "workspace_id": WORKSPACE})
        == SYSTEMONE_URL
    )
    assert resolve_decision_url({"region": "singapore", "workspace_id": WORKSPACE}) == (
        f"https://{WORKSPACE}.ap-southeast-1.maas.aliyuncs.com"
        "/compatible-mode/v1/systemone"
    )
    assert (
        resolve_decision_url({"base_url": "  https://proxy.example/v1/  "})
        == "https://proxy.example/v1/systemone"
    )
    with pytest.raises(ProviderAPIError, match="workspace_id"):
        resolve_decision_url({"region": "beijing"})


@pytest.mark.asyncio
async def test_noul_sends_workspace_request_and_parses_response(decision):
    client, requests, replies = decision
    replies.append(_reply(_usage_response({"type": "noul", "noul": 0.9})))
    result = await client.noul(
        {"message": "你好"}, criteria={"true": "greeting", "false": None}
    )

    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == SYSTEMONE_URL
    assert request.method == "POST"
    assert request.headers["authorization"] == "Bearer test-key"
    assert request.headers["content-type"] == "application/json"
    body = json.loads(request.content)
    assert body == {
        "model": "decision-model",
        "state": {"message": "你好"},
        "questions": {
            "decision": {
                "type": "noul",
                # Null criterion descriptions are rejected by the API.
                "criteria": {"true": "greeting"},
            }
        },
    }
    assert result.model_dump() == {
        "model": "decision-model",
        "usage": {"input_tokens": 12, "output_tokens": 0},
        "type": "noul",
        "noul": 0.9,
    }


@pytest.mark.asyncio
async def test_health_check_sends_noul_ping(decision):
    client, requests, replies = decision
    replies.append(_reply(_usage_response({"type": "noul", "noul": 0.99})))

    await client.health_check()

    body = json.loads(requests[0].content)
    assert body["state"] == "ping"
    assert body["questions"] == {
        "decision": {"type": "noul", "instructions": "Is the state ping?"}
    }


@pytest.mark.asyncio
async def test_choice_parses_and_rejects_mismatched_options(decision):
    client, requests, replies = decision
    replies.append(
        _reply(
            _usage_response(
                {
                    "type": "choice",
                    "choice": "a",
                    "confidence": 0.8,
                    "probabilities": {"a": 0.8, "b": 0.2},
                }
            )
        )
    )
    result = await client.choice("state", criteria={"a": "first", "b": None})
    assert result.choice == "a"
    assert result.probabilities == {"a": 0.8, "b": 0.2}

    replies.append(
        _reply(
            _usage_response(
                {
                    "type": "choice",
                    "choice": "c",
                    "confidence": 0.8,
                    "probabilities": {"a": 0.8, "b": 0.2},
                }
            )
        )
    )
    with pytest.raises(ProviderAPIError, match="mismatched choices"):
        await client.choice("state", criteria={"a": "first", "b": None})


@pytest.mark.asyncio
async def test_score_parses_and_rejects_mismatched_levels(decision):
    client, requests, replies = decision
    replies.append(
        _reply(
            _usage_response(
                {
                    "type": "score",
                    "score": 1.35,
                    "confidence": 0.6,
                    "legend": {"0": "low", "1": "mid", "2": "high"},
                    "probabilities": {"0": 0.2, "1": 0.5, "2": 0.3},
                }
            )
        )
    )
    result = await client.score("state", criteria=["low", "mid", "high"])
    assert result.score == 1.35
    assert result.legend == {"0": "low", "1": "mid", "2": "high"}

    replies.append(
        _reply(
            _usage_response(
                {
                    "type": "score",
                    "score": 5,
                    "confidence": 0.6,
                    "legend": {"0": "low", "1": "mid", "2": "high"},
                    "probabilities": {"0": 0.2, "1": 0.5, "2": 0.3},
                }
            )
        )
    )
    with pytest.raises(ProviderAPIError, match="mismatched score levels"):
        await client.score("state", criteria=["low", "mid", "high"])

    replies.append(
        _reply(
            _usage_response(
                {
                    "type": "score",
                    "score": 1,
                    "confidence": 0.6,
                    "legend": {"0": "low", "1": "mid", "2": "high"},
                    "probabilities": {"0": 0.2, "1": 0.2, "2": 0.2},
                }
            )
        )
    )
    with pytest.raises(ProviderAPIError, match="invalid decision response"):
        await client.score("state", criteria=["low", "mid", "high"])


@pytest.mark.asyncio
async def test_base_url_override_is_used_without_workspace(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=_usage_response({"type": "noul", "noul": 0.5}),
            request=request,
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        model_clients.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_client(
            transport=httpx.MockTransport(handler), timeout=kwargs.get("timeout")
        ),
    )
    client = BailianDecisionClient(
        _model_info(
            provider_config={
                "api_key": "test-key",
                "base_url": "https://proxy.example/compatible-mode/v1",
            }
        )
    )
    await client.initialize()
    try:
        await client.noul("state", "Is the state valid?")
    finally:
        await client.terminate()
    assert str(requests[0].url) == (
        "https://proxy.example/compatible-mode/v1/systemone"
    )


@pytest.mark.asyncio
async def test_missing_workspace_and_base_url_fails_before_request(
    decision, monkeypatch
):
    client, requests, replies = decision
    client.model = _model_info(provider_config={"api_key": "test-key"})
    with pytest.raises(ProviderAPIError, match="workspace_id"):
        await client.noul("state", "Is the state valid?")
    assert requests == []


@pytest.mark.asyncio
async def test_http_and_payload_errors(decision):
    client, requests, replies = decision

    replies.append(_reply({}, status=404))
    with pytest.raises(ProviderAPIError, match="HTTP 404"):
        await client.noul("state", "Is the state valid?")

    replies.append(_reply(b"{", status=200))
    with pytest.raises(ProviderAPIError, match="invalid JSON"):
        await client.noul("state", "Is the state valid?")

    replies.append(_reply({"model": "decision-model", "answers": {"other": {}}}))
    with pytest.raises(ProviderAPIError, match="invalid decision response"):
        await client.noul("state", "Is the state valid?")

    replies.append(
        _reply(
            {
                "model": "decision-model",
                "answers": {"decision": {"type": "noul", "noul": 0.5}},
            }
        )
    )
    with pytest.raises(ProviderAPIError, match="invalid decision response"):
        await client.noul("state", "Is the state valid?")


def test_provider_registers_decision_client():
    assert BailianProvider.models[ModelType.DECISION] is BailianDecisionClient


@pytest.mark.asyncio
async def test_provider_lists_decision_model(monkeypatch, model_catalog):
    provider = BailianProvider(
        "p", "Test", {"api_key": "key", "workspace_id": WORKSPACE}
    )
    get = AsyncMock(
        return_value=httpx.Response(
            200,
            request=httpx.Request("GET", f"https://{WORKSPACE}.example/models"),
            json={"data": [{"id": "qwen3.7-max"}]},
        )
    )
    monkeypatch.setattr(httpx.AsyncClient, "get", get)

    models = await provider.get_model_list(ModelType.DECISION)

    get.assert_awaited_once_with(
        f"https://{WORKSPACE}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/models",
        headers={"Authorization": "Bearer key"},
    )
    decision = next(model for model in models if model.id == "decision-model")
    assert decision == RemoteModelInfo(
        id="decision-model",
        name="Decision Model",
        description=(
            "[DECISION] Structured yes/no, choice and score decisions "
            "(workspace-scoped endpoint)"
        ),
        model_type=ModelType.DECISION,
    )


@pytest.mark.asyncio
async def test_batch_mixed_questions(decision):
    client, requests, replies = decision
    questions = {
        "ok": NoulQuestion(criteria={"true": "valid", "false": None}),
        "category": ChoiceQuestion(criteria={"a": None, "b": None}),
        "rating": ScoreQuestion(criteria=["low", "high"]),
    }
    payload = _usage_response(None)
    payload["answers"] = {
        "rating": {
            "type": "score",
            "score": 1,
            "confidence": 1,
            "probabilities": {"0": 0, "1": 1},
            "legend": {"0": "low", "1": "high"},
        },
        "category": {
            "type": "choice",
            "choice": "a",
            "confidence": 1,
            "probabilities": {"a": 1, "b": 0},
        },
        "ok": {"type": "noul", "noul": 0.9},
    }
    replies.append(_reply(payload))
    response = await client.batch(
        DecisionBatchRequest(state="state", questions=questions)
    )
    assert len(requests) == 1
    sent = json.loads(requests[0].content)["questions"]
    assert response.usage.input_tokens == 12
    assert sent == {
        **{k: q.model_dump(exclude_none=True) for k, q in questions.items()},
        "ok": {"type": "noul", "criteria": {"true": "valid"}},
    }
    assert "false" in questions["ok"].criteria
    assert list(response.answers) == list(questions)
    assert response.answers["ok"].noul == 0.9
    assert response.answers["category"].choice == "a"
    assert response.answers["rating"].score == 1
    del payload["answers"]["ok"]
    replies.append(_reply(payload))
    with pytest.raises(ProviderAPIError, match="invalid decision response"):
        await client.batch(DecisionBatchRequest(state="state", questions=questions))
