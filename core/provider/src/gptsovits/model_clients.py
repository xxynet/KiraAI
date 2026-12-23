import asyncio
from collections.abc import AsyncGenerator

import aiohttp

from core.chat.message_elements import Record
from core.logging_manager import get_logger
from core.provider import ModelInfo, StreamingTTSModelClient

logger = get_logger("provider", "purple")


class _UnexpectedTTSStatus(RuntimeError):
    pass


class GptSovitsTTSClient(StreamingTTSModelClient):
    """Synthesize WAV audio through the GPT-SoVITS API."""

    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: aiohttp.ClientSession | None = None

    async def initialize(self) -> None:
        self.client = self._build_client()

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.close()

    @property
    def timeout(self) -> float:
        advanced = self.model.model_config.get("section_advanced")
        return advanced.get("timeout", 60) if isinstance(advanced, dict) else 60

    def _build_client(self) -> aiohttp.ClientSession:
        advanced = self.model.provider_config.get("section_advanced") or {}
        proxy = advanced.get("proxy") if isinstance(advanced, dict) else None
        return aiohttp.ClientSession(
            proxy=(proxy.strip() or None) if isinstance(proxy, str) else None,
            connector=aiohttp.TCPConnector(limit_per_host=4),
            timeout=aiohttp.ClientTimeout(total=self.timeout),
        )

    async def text_to_speech(self, text: str, **kwargs) -> Record | None:
        """Return a complete WAV record, or None on a request failure.

        Raise ValueError if a successful response contains no audio.
        """
        try:
            return await self._audio_record(self._request_audio(text, streaming=False))
        except (_UnexpectedTTSStatus, asyncio.TimeoutError, aiohttp.ClientError):
            return None

    def _stream_audio(self, text: str, **kwargs) -> AsyncGenerator[bytes, None]:
        return self._request_audio(text, streaming=True)

    async def _request_audio(
        self, text: str, *, streaming: bool
    ) -> AsyncGenerator[bytes, None]:
        """Yield raw WAV fragments as they arrive, propagating request failures."""
        mp = self.model.provider_config

        tts_url = (mp.get("base_url") or "").strip() or "http://127.0.0.1:9880/tts"

        mc = self.model.model_config

        payload = {
            "text": text,
            "text_lang": mc.get("text_language", "auto"),
            "media_type": "wav",
            "streaming_mode": streaming,
        }

        # Model settings take precedence over shared reference audio and text.
        ref_audio = (
            mp.get("ref_audio_path", "")
            if not mc.get("ref_audio_path", "")
            else mc.get("ref_audio_path", "")
        )
        if ref_audio:
            payload["ref_audio_path"] = ref_audio

        ref_text = (
            mp.get("ref_text", "")
            if not mc.get("ref_text", "")
            else mc.get("ref_text", "")
        )
        if ref_text:
            payload["prompt_text"] = ref_text

        ref_language = mc.get("ref_language", "")
        if ref_language and ref_language != "auto":
            payload["prompt_lang"] = ref_language

        speed = mc.get("speed")
        if speed is not None:
            payload["speed_factor"] = float(speed)

        top_k = mc.get("top_k")
        if top_k is not None:
            payload["top_k"] = int(top_k)

        top_p = mc.get("top_p")
        if top_p is not None:
            payload["top_p"] = float(top_p)

        temperature = mc.get("temperature")
        if temperature is not None:
            payload["temperature"] = float(temperature)

        try:
            async with self.client.post(
                tts_url, headers={"Content-Type": "application/json"}, json=payload
            ) as response:
                if response.status != 200:
                    message = f"GPT-Sovits TTS Request failed: {response.status}"
                    logger.error(message)
                    try:
                        error_info = await response.json()
                        logger.error(f"GPT-Sovits Error: {error_info}")
                    except (aiohttp.ContentTypeError, ValueError):
                        logger.error("GPT-Sovits error response was not valid JSON")
                    raise _UnexpectedTTSStatus(message)

                async for chunk in response.content.iter_any():
                    if chunk:
                        yield chunk
        except asyncio.TimeoutError:
            logger.error(f"GPT-Sovits TTS request timed out after {self.timeout}s")
            raise
        except aiohttp.ClientError as e:
            logger.error(f"GPT-Sovits TTS network error: {e}")
            raise
