import json
from unittest.mock import AsyncMock

import httpx
import pytest

from core.provider import (
    ChoiceQuestion,
    ChoiceResponse,
    DecisionBatchRequest,
    DecisionBatchResponse,
    ModelInfo,
    ModelType,
    NoulQuestion,
    ScoreQuestion,
)
from core.provider.src.aliyun_bailian.model_clients import BailianDecisionClient
from core.provider.src.openai.model_clients import OpenAIDecisionClient
from core.provider.src.typesafe.model_clients import TypeSafeDecisionClient
from core.provider.systemone import SystemOneCompatibleDecisionClient


@pytest.fixture(
    params=[OpenAIDecisionClient, TypeSafeDecisionClient, BailianDecisionClient]
)
def client(request):
    model = ModelInfo(
        model_type=ModelType.DECISION,
        model_id="test",
        provider_id="p",
        provider_name="Test",
    )
    instance = request.param(model)
    instance.batch = AsyncMock()
    return instance


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "criteria"),
    [
        ("noul", {"yes": "allowed"}),
        ("noul", {"true": None}),
        ("noul", {"false": 1}),
        ("noul", []),
        ("choice", {}),
        ("choice", {str(i): None for i in range(256)}),
        ("choice", {1: "one", "two": None}),
        ("choice", {"a": 1, "b": None}),
        ("score", ["one"]),
        ("score", ["level"] * 11),
        ("score", ["one", None]),
        ("score", "ab"),
    ],
)
async def test_invalid_criteria_rejected_before_request(client, method, criteria):
    with pytest.raises(ValueError):
        await getattr(client, method)("state", criteria=criteria)
    client.batch.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_content_rejected_before_request(client):
    with pytest.raises(ValueError):
        await client.noul(42, "question")
    with pytest.raises(ValueError):
        await client.choice("state", False, criteria={"a": None, "b": None})
    with pytest.raises(ValueError):
        await client.score({1: "value"}, criteria=["low", "high"])
    client.batch.assert_not_awaited()


@pytest.mark.asyncio
async def test_single_choice_depends_on_provider(client):
    criteria = {"only": None}
    if isinstance(client, OpenAIDecisionClient):
        del client.batch
        with pytest.raises(ValueError):
            await client.choice("state", criteria=criteria)
        return
    client.batch.return_value = DecisionBatchResponse(
        model="test",
        usage={"input_tokens": 1, "output_tokens": 1},
        answers={
            "decision": ChoiceResponse(
                type="choice",
                model="test",
                choice="only",
                confidence=1.0,
                probabilities={"only": 1.0},
                usage={"input_tokens": 1, "output_tokens": 1},
            )
        },
    )
    result = await client.choice("state", criteria=criteria)
    assert result.choice == "only"
    client.batch.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "questions",
    [
        {},
        {"": {"type": "noul", "instructions": "?"}},
        {"x": {"type": "unknown"}},
        {
            "ok": {"type": "noul", "instructions": "ok?"},
            "bad": {"type": "score", "criteria": ["low"]},
        },
    ],
)
async def test_invalid_batch_rejected_before_request(client, questions):
    with pytest.raises(ValueError):
        await client.batch(DecisionBatchRequest(state="state", questions=questions))
    client.batch.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("client_type", "config", "url"),
    [
        (TypeSafeDecisionClient, {}, "https://api.typesafe.ai/v1/systemone"),
        (
            SystemOneCompatibleDecisionClient,
            {"base_url": " https://example.test/v1/ "},
            "https://example.test/v1/systemone",
        ),
    ],
)
async def test_systemone_batch(client_type, config, url):

    model = ModelInfo(
        model_type=ModelType.DECISION,
        model_id="test",
        model_name="test",
        provider_id="p",
        provider_name="Test",
        model_config={},
        provider_config={"api_key": "test", **config},
    )
    client = client_type(model)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "model": "test",
                "usage": {"input_tokens": 2, "output_tokens": 1},
                "answers": {
                    "a": {"type": "noul", "noul": 0.8},
                    "b": {"type": "noul", "noul": 0.2},
                },
            },
        )

    client.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    questions = {key: NoulQuestion(instructions=key) for key in ("a", "b")}
    response = await client.batch(
        DecisionBatchRequest(state="state", questions=questions)
    )
    await client.terminate()
    assert len(requests) == 1
    assert str(requests[0].url) == url
    assert requests[0].headers["authorization"] == "Bearer test"
    assert json.loads(requests[0].content)["questions"] == {
        k: q.model_dump(exclude_none=True) for k, q in questions.items()
    }
    assert [answer.noul for answer in response.answers.values()] == [0.8, 0.2]
