import pytest
from openai import NOT_GIVEN

from core.provider import LLMRequest, ModelInfo, ModelType
from core.provider.openai_compatible import (
    DEFAULT_USER_AGENT,
    OpenAICompatibleLLMClient,
    build_llm_default_headers,
)
from core.provider.src.deepseek.model_clients import DeepSeekLLMClient


def test_llm_headers_default_and_preserve_custom_user_agent():
    assert build_llm_default_headers({}) == {"User-Agent": DEFAULT_USER_AGENT}
    assert build_llm_default_headers(
        {"section_advanced": {"headers": {"X-Tenant": 42}}}
    ) == {"X-Tenant": "42", "User-Agent": DEFAULT_USER_AGENT}
    assert build_llm_default_headers(
        {"section_advanced": {"headers": {"user-agent": "custom-agent/1.0"}}}
    ) == {"user-agent": "custom-agent/1.0"}
    assert build_llm_default_headers(
        {"section_advanced": {"headers": {"user-agent": ""}}}
    ) == {"User-Agent": DEFAULT_USER_AGENT}


@pytest.mark.parametrize(
    "client_type",
    [OpenAICompatibleLLMClient, DeepSeekLLMClient],
)
def test_openai_compatible_requests_omit_disabled_tool_parameters(client_type):
    client = client_type(
        ModelInfo(
            model_type=ModelType.LLM,
            model_id="internal-llm-id", model_name="test-model",
            provider_id="test-provider",
            provider_name="Test Provider",
        )
    )
    request = LLMRequest(messages=[{"role": "user", "content": "ping"}])

    kwargs = client._build_request_kwargs(request)
    assert kwargs["model"] == "test-model"

    assert kwargs["tools"] is NOT_GIVEN
    assert kwargs["tool_choice"] is NOT_GIVEN


@pytest.mark.parametrize("client_type", [OpenAICompatibleLLMClient, DeepSeekLLMClient])
def test_private_memory_metadata_never_enters_provider_kwargs(client_type):
    client = client_type(ModelInfo(model_type=ModelType.LLM, model_id="test", model_name="test",
                                   provider_id="test", provider_name="test"))
    request = LLMRequest()
    message = {"role": "user", "content": "hi", "_extra": {"llm_message_id": "private", "custom": "private metadata"}}
    request.messages.append(message)
    assert client._build_request_kwargs(request)["messages"] == [{"role": "user", "content": "hi"}]
    assert "_extra" in message


def test_reasoning_effort_defaults_and_overrides():
    from core.provider.src.anthropic.model_clients import AnthropicCompatibleLLMClient

    model = ModelInfo(model_type=ModelType.LLM, model_id="test", model_name="test",
                      provider_id="test", provider_name="test")
    openai = OpenAICompatibleLLMClient(model)
    anthropic = AnthropicCompatibleLLMClient(model)
    deepseek = DeepSeekLLMClient(model)
    request = LLMRequest()
    for config in ({}, {"reasoning_effort": "default"}):
        model.model_config = config
        assert "reasoning_effort" not in openai._build_request_kwargs(request)
        assert "output_config" not in anthropic._build_request_body(request)
        assert deepseek._build_request_kwargs(request)["reasoning_effort"] == "high"
    model.model_config = {"reasoning_effort": "high"}
    assert openai._build_request_kwargs(request)["reasoning_effort"] == "high"
    assert openai._build_request_kwargs(request, reasoning_effort="low")["reasoning_effort"] == "low"
    assert anthropic._build_request_body(request)["output_config"] == {"effort": "high"}
