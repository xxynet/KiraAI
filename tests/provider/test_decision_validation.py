from unittest.mock import AsyncMock

import pytest

from core.provider import ChoiceResponse, ModelInfo, ModelType
from core.provider.src.aliyun_bailian.model_clients import BailianDecisionClient
from core.provider.src.openai.model_clients import OpenAIDecisionClient
from core.provider.src.typesafe.model_clients import TypeSafeDecisionClient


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
    instance._request = AsyncMock()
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
    client._request.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_content_rejected_before_request(client):
    with pytest.raises(ValueError):
        await client.noul(42, "question")
    with pytest.raises(ValueError):
        await client.choice("state", False, criteria={"a": None, "b": None})
    with pytest.raises(ValueError):
        await client.score({1: "value"}, criteria=["low", "high"])
    client._request.assert_not_awaited()


@pytest.mark.asyncio
async def test_single_choice_depends_on_provider(client):
    criteria = {"only": None}
    if isinstance(client, OpenAIDecisionClient):
        with pytest.raises(ValueError):
            await client.choice("state", criteria=criteria)
        client._request.assert_not_awaited()
        return
    client._request.return_value = ChoiceResponse(
        type="choice",
        model="test",
        choice="only",
        confidence=1.0,
        probabilities={"only": 1.0},
        usage={"input_tokens": 1, "output_tokens": 1},
    )
    result = await client.choice("state", criteria=criteria)
    assert result.choice == "only"
    client._request.assert_awaited_once()
