import json

import httpx2
import pytest
import pytest_asyncio
from openai import DefaultAsyncHttpxClient

from core.provider import (
    ChoiceQuestion,
    DecisionBatchRequest,
    DecisionBatchResponse,
    DecisionModelClient,
    ModelInfo,
    ModelType,
    NoulQuestion,
    ProviderAPIError,
    ScoreQuestion,
)
from core.provider.src.openai import model_clients
from core.provider.src.openai.provider import OpenAIProvider


@pytest_asyncio.fixture
async def decision(monkeypatch):
    requests = []
    answers = []

    def respond(request):
        assert str(request.url) == "https://example.com/v1/decisions"
        assert request.method == "POST"
        assert request.headers["authorization"] == "Bearer test"
        assert request.headers["x-test"] == "decision"
        body = json.loads(request.content)
        assert body["model"] == "gpt-6-luna"
        requests.append(body)
        if body["input"] == "malformed JSON":
            return httpx2.Response(
                200, headers={"Content-Type": "application/json"}, content=b"{"
            )
        if body["input"] == "bad request":
            return httpx2.Response(
                400, json={"error": {"message": "Unsupported model"}}
            )
        return httpx2.Response(
            200,
            json={
                "model": "returned-model",
                "answers": answers,
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 3,
                    "total_tokens": 13,
                    "input_tokens_details": {
                        "cached_tokens": 0,
                        "cache_write_tokens": 0,
                    },
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
            },
        )

    def transport(*, proxy):
        assert proxy == "http://localhost:8888"
        return DefaultAsyncHttpxClient(
            transport=httpx2.MockTransport(respond), trust_env=False
        )

    monkeypatch.setattr(model_clients, "DefaultAsyncHttpxClient", transport)
    client = OpenAIProvider.models[ModelType.DECISION](
        ModelInfo(
            model_type=ModelType.DECISION,
            model_id="internal",
            model_name="gpt-6-luna",
            provider_id="test",
            provider_name="Test",
            provider_config={
                "api_key": "test",
                "base_url": "https://example.com/v1",
                "endpoint": "v1/responses",
                "section_advanced": {
                    "proxy": "http://localhost:8888",
                    "headers": {"x-test": "decision"},
                },
            },
            model_config={"timeout": 17},
        )
    )
    assert isinstance(client, DecisionModelClient)
    await client.initialize()
    sdk = client.client
    try:
        assert sdk.timeout == 17
        yield client, requests, answers
    finally:
        await client.terminate()
        assert sdk.is_closed()


@pytest.mark.asyncio
async def test_predicate_and_health_check(decision):
    client, requests, answers = decision
    answers.append({"type": "predicate", "probability": 0.9})
    await client.health_check()
    assert requests[0]["input"] == "ping"
    state = {"message": "你好"}
    result = await client.noul(state, criteria={"true": "greeting", "false": None})
    assert requests[-1]["input"] == [
        {"role": "user", "content": [{"type": "input_json", "data": state}]}
    ]
    assert requests[-1]["questions"] == [
        {"type": "predicate", "instructions": "true: greeting"}
    ]
    assert result.model_dump() == {
        "model": "returned-model",
        "usage": {"input_tokens": 10, "output_tokens": 3},
        "type": "noul",
        "noul": 0.9,
    }


@pytest.mark.asyncio
async def test_choice(decision):
    client, requests, answers = decision
    answers.append(
        {
            "type": "choice",
            "choice": "a",
            "confidence": 0.8,
            "probabilities": [
                {"value": "b", "probability": 0.1},
                {"value": "a", "probability": 0.9},
            ],
        }
    )
    result = await client.choice(
        ["hello"], "Pick", criteria={"a": "greeting", "b": None}
    )
    assert requests[0]["questions"] == [
        {
            "type": "choice",
            "instructions": "Pick",
            "choices": [{"value": "a", "description": "greeting"}, {"value": "b"}],
        }
    ]
    assert result.choice == "a"
    assert result.confidence == 0.8
    assert result.probabilities == {"a": 0.9, "b": 0.1}


@pytest.mark.asyncio
async def test_score(decision):
    client, requests, answers = decision
    answers.append(
        {
            "type": "score",
            "score": 0.75,
            "confidence": 0.6,
            "probabilities": [
                {"value": 0, "label": "0", "probability": 0.25},
                {"value": 1, "label": "1", "probability": 0.75},
            ],
        }
    )
    result = await client.score("text", criteria=["low", {"severity": "high"}])
    levels = requests[0]["questions"][0]["levels"]
    assert levels[0] == {"label": "0", "description": "low"}
    assert json.loads(levels[1]["description"]) == {"severity": "high"}
    assert result.score == 0.75
    assert result.legend == {"0": "low", "1": {"severity": "high"}}
    assert result.probabilities == {"0": 0.25, "1": 0.75}


@pytest.mark.asyncio
async def test_invalid_criteria_do_not_send(decision):
    client, requests, _ = decision
    with pytest.raises(ValueError):
        await client.noul("state")
    with pytest.raises(ValueError):
        await client.choice("state", criteria={"one": None})
    with pytest.raises(ValueError):
        await client.score("state", criteria=["one"])
    assert not requests


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        {"type": "refusal"},
        {"type": "predicate", "probability": 0.1},
        {
            "type": "choice",
            "choice": "a",
            "confidence": 1,
            "probabilities": [{"value": "a", "probability": 1}],
        },
        {
            "type": "choice",
            "choice": "a",
            "confidence": 1,
            "probabilities": [
                {"value": "a", "probability": 1},
                {"value": "b", "probability": 0.5},
            ],
        },
    ],
)
async def test_invalid_choice_response(decision, answer):
    client, _, answers = decision
    answers.append(answer)
    with pytest.raises(ProviderAPIError):
        await client.choice("state", criteria={"a": None, "b": None})


@pytest.mark.asyncio
async def test_decision_api_error(decision):
    client, requests, _ = decision
    with pytest.raises(ProviderAPIError, match="Unsupported model"):
        await client.noul("bad request", "Is this valid?")
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_malformed_decision_json_preserves_decode_error(decision):
    client, requests, _ = decision
    with pytest.raises(ProviderAPIError) as error:
        await client.noul("malformed JSON", "Is this valid?")
    assert isinstance(error.value.__cause__, json.JSONDecodeError)
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_mismatched_score_levels(decision):
    client, _, answers = decision
    answers.append(
        {
            "type": "score",
            "score": 0.5,
            "confidence": 0.7,
            "probabilities": [
                {"value": 0, "label": "1", "probability": 0.5},
                {"value": 1, "label": "0", "probability": 0.5},
            ],
        }
    )
    with pytest.raises(ProviderAPIError, match="Mismatched score label"):
        await client.score("text", criteria=["low", "high"])


@pytest.mark.asyncio
async def test_batch_maps_answers_by_position(decision):
    client, requests, answers = decision
    answers.extend(
        [
            {"type": "predicate", "probability": 0.9},
            {"type": "predicate", "probability": 0.2},
        ]
    )
    questions = {key: NoulQuestion(instructions=key) for key in ("first", "second")}
    response = await client.batch(
        DecisionBatchRequest(state="state", questions=questions)
    )
    assert len(requests) == 1
    assert [q["instructions"] for q in requests[0]["questions"]] == list(questions)
    assert response.answers["first"].noul == 0.9
    assert response.answers["second"].noul == 0.2
    answers.pop()
    with pytest.raises(ProviderAPIError):
        await client.batch(DecisionBatchRequest(state="state", questions=questions))
