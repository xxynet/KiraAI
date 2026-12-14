import wave
from unittest.mock import Mock

import pytest

from core.chat.message_elements import Record
from core.provider import ModelInfo, ModelType
from core.provider.src.aliyun_bailian.model_clients import BailianSTTClient


@pytest.mark.asyncio
@pytest.mark.parametrize(("model_config", "sample_rate", "model_name"), [
    ({"sample_rate": 8000}, 8000, "paraformer-realtime-8k-v2"),
    ({"sample_rate": "8000"}, 8000, "paraformer-realtime-8k-v2"),
    ({"sample_rate": 16000}, 16000, "paraformer-realtime-v2"),
    ({}, 16000, "paraformer-realtime-v2"),
    (None, 16000, "paraformer-realtime-v2"),
])
async def test_health_check_uses_configured_sample_rate(
    monkeypatch, model_config, sample_rate, model_name,
):
    client = BailianSTTClient(ModelInfo(
        model_type=ModelType.STT, model_id="stt", model_name=model_name,
        provider_id="bailian", provider_name="Bailian",
        provider_config={"api_key": "test-key"}, model_config=model_config,
    ))

    def recognize(**kwargs):
        assert kwargs["sample_rate"] == sample_rate
        assert kwargs["model_id"] == model_name
        assert kwargs["audio_format"] == "wav"
        with wave.open(kwargs["file_path"], "rb") as audio:
            assert audio.getframerate() == sample_rate
            assert audio.getnframes() == sample_rate
            assert audio.getnchannels() == 1
            assert audio.getsampwidth() == 2
            assert not any(audio.readframes(sample_rate))
        return ""

    recognize_mock = Mock(side_effect=recognize)
    monkeypatch.setattr(client, "_recognize_sync", recognize_mock)

    await client.health_check()

    recognize_mock.assert_called_once()


@pytest.mark.asyncio
async def test_health_check_propagates_transcription_error(monkeypatch):
    client = BailianSTTClient(ModelInfo(
        model_type=ModelType.STT, model_id="stt",
        provider_id="bailian", provider_name="Bailian",
        provider_config={"api_key": "test-key"}, model_config={"sample_rate": 8000},
    ))
    recognize = Mock(side_effect=RuntimeError("upstream transcription failed"))
    monkeypatch.setattr(client, "_recognize_sync", recognize)

    with pytest.raises(RuntimeError, match="upstream transcription failed"):
        await client.health_check()

    record = Record(record="base64://AA==", name="speech.wav", mime="audio/wav")
    assert await client.speech_to_text(record) == ""
