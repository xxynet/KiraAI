from unittest.mock import AsyncMock

import pytest

from core.chat import message_elements
from core.chat.message_elements import Record
from core.provider import ModelInfo, ModelType, TTSModelClient
from core.provider.provider_manager import ProviderManager


@pytest.fixture
def client():
    return TTSModelClient(
        ModelInfo(
            model_type=ModelType.TTS,
            model_id="speech",
            provider_id="test",
            provider_name="Test",
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("success", [True, False])
async def test_manager_health_check_requires_a_clip(client, monkeypatch, success):
    client.text_to_speech = AsyncMock(
        return_value=Record("UklGRgD/") if success else None
    )
    manager = ProviderManager(db=None, kira_config={})
    monkeypatch.setattr(manager, "get_model_client", lambda *_: client)

    result = await manager.health_check("test", "tts", "speech")

    client.text_to_speech.assert_awaited_once_with("ping")
    assert result["success"] is success
    assert result["error"] == (
        None if success else "Speech synthesis returned no audio"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("data:audio/wav,RIFFxxxx", b"RIFFxxxx"),
        ("data:audio/wav,RIFF%00%FF+%2B%25,%252B", b"RIFF\x00\xff++%,%2B"),
        ("data:audio/wav;encoding=base64,+/8=", b"+/8="),
        ("data:audio/wav;base64,+/8=", b"\xfb\xff"),
        ("data:audio/wav;rate=16000;BASE64,%2B%2F8%3D", b"\xfb\xff"),
    ],
)
async def test_data_url_fallback(client, source, expected):
    client.text_to_speech = AsyncMock(return_value=Record(source))

    assert [chunk async for chunk in client.text_to_speech_stream("hi", speed=2)] == [
        expected
    ]
    client.text_to_speech.assert_awaited_once_with("hi", speed=2)


@pytest.mark.asyncio
async def test_other_record_sources(client, tmp_path, monkeypatch):
    audio = b"RIFF\x00\xff"
    path = tmp_path / "clip.wav"
    path.write_bytes(audio)
    url = "https://example.test/clip.wav"
    fetch = AsyncMock(return_value=audio)
    monkeypatch.setattr(message_elements, "get_file_content", fetch)

    for source in ("UklGRgD/", "base64://UklGRgD/", str(path), url):
        client.text_to_speech = AsyncMock(return_value=Record(source))
        assert [chunk async for chunk in client.text_to_speech_stream("hi")] == [audio]
    fetch.assert_awaited_once_with(url)


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [None, "data:audio/wav,", "data:audio/wav;base64,"])
async def test_empty_clip_yields_no_chunks(client, source):
    client.text_to_speech = AsyncMock(return_value=Record(source) if source else None)

    assert [chunk async for chunk in client.text_to_speech_stream("hi")] == []


@pytest.mark.asyncio
async def test_data_url_missing_separator(client):
    client.text_to_speech = AsyncMock(return_value=Record("data:audio/wav;base64"))

    with pytest.raises(ValueError, match="Invalid data URL"):
        await anext(client.text_to_speech_stream("hi"))
