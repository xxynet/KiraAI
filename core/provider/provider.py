import asyncio
import base64
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from io import BytesIO
from typing import Literal, cast
from urllib.parse import unquote_to_bytes

from core.auth import OAuthLoginHandler
from core.chat.message_elements import Image, Record, Video

from .decision_model import (
    ChoiceQuestion,
    ChoiceResponse,
    DecisionBatchRequest,
    DecisionBatchResponse,
    DecisionContent,
    NoulQuestion,
    NoulResponse,
    ScoreQuestion,
    ScoreResponse,
)
from .llm_model import LLMRequest, LLMResponse, LLMStreamChunk, RerankResult
from .model_info import ModelInfo, ModelType, RemoteModelInfo


class ProviderAPIError(Exception):
    """Provider-level API error eligible for model failover."""


@dataclass
class ProviderInfo:
    """Dataclass describing info of a provider"""

    """Provider instance name"""
    provider_name: str

    """Unique provider ID"""
    provider_id: str

    """Provider type, e.g. OpenAI"""
    provider_type: str

    """Provider instance config"""
    provider_config: dict


class BaseModelClient:
    type: ModelType

    def __init__(self, model: ModelInfo):
        self.model = model
        self._initialized = False
        self._closing: asyncio.Task | None = None
        self._lifecycle_lock = asyncio.Lock()

    async def initialize(self) -> None:
        """Allocate optional resources on the first managed call."""

    async def terminate(self) -> None:
        """Release resources before reinitialization or removal."""

    def reload(self, model: ModelInfo) -> bool:
        """Publish the new settings and tell the manager whether to reset resources."""
        previous = self.model
        self.model = model
        return (
            previous.model_config != model.model_config
            or previous.provider_config != model.provider_config
            or previous.model_name != model.model_name
        )

    async def health_check(self) -> None:
        """Probe model availability; raise when unsupported or unavailable."""
        raise NotImplementedError(
            f"Health check not supported for {self.type.value} models"
        )


class LLMModelClient(BaseModelClient):
    type = ModelType.LLM

    def __init__(self, model: ModelInfo):
        super().__init__(model)

    async def health_check(self) -> None:
        from core.agent.message import OpenAIMessage

        await self.chat(
            LLMRequest(
                messages=[OpenAIMessage(role="user", content="Say 'pong'")],
                tools=None,
                tool_choice="none",
            )
        )

    async def chat(self, request: LLMRequest, **kwargs) -> LLMResponse:
        pass

    async def chat_stream(
        self, request: LLMRequest, **kwargs
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        """Default fallback: wraps the non-streaming chat() as a single-chunk stream."""
        resp = await self.chat(request, **kwargs)
        yield LLMStreamChunk(
            response=resp,
            delta_text=resp.text_response,
            delta_reasoning=resp.reasoning_content,
            tool_calls_delta=resp.tool_calls,
            is_final=True,
            finish_reason="tool_calls" if resp.tool_calls else "stop",
            usage=resp.usage,
        )


class TTSModelClient(BaseModelClient):
    type = ModelType.TTS

    async def health_check(self) -> None:
        """Require a complete clip even when the provider signals failure with None."""
        if await self.text_to_speech("ping") is None:
            raise ProviderAPIError("Speech synthesis returned no audio")

    async def text_to_speech(self, text: str, **kwargs) -> Record | None:
        """Return a complete clip. Providers may raise or return None on failure."""

    async def text_to_speech_stream(
        self, text: str, **kwargs
    ) -> AsyncGenerator[bytes, None]:
        """Yield raw audio bytes in order, with no MIME type attached.

        Chunks need not be independently decodable, and a stream may yield no
        chunks. Callers that stop consuming early should close the generator to
        release resources. This method's presence does not imply native streaming:
        when unsupported, yield a single complete clip if non-empty.
        """
        record = await self.text_to_speech(text, **kwargs)
        if record is None:
            return
        if record.file_type == "data_url":
            header, separator, payload = record.file.partition(",")
            if not separator:
                raise ValueError("Invalid data URL")
            audio = unquote_to_bytes(payload)
            if header.lower().endswith(";base64"):
                audio = base64.b64decode(audio)
        else:
            encoded = await record.to_base64()
            if not encoded:
                return
            audio = base64.b64decode(encoded)
        if audio:
            yield audio


class StreamingTTSModelClient(TTSModelClient, ABC):
    """Share audio collection and stream cleanup across streaming providers."""

    async def text_to_speech(self, text: str, **kwargs) -> Record | None:
        """Collect a complete clip for providers that only implement streaming."""
        return await self._audio_record(self._stream_audio(text, **kwargs))

    async def text_to_speech_stream(
        self, text: str, **kwargs
    ) -> AsyncGenerator[bytes, None]:
        async with aclosing(self._stream_audio(text, **kwargs)) as chunks:
            async for chunk in chunks:
                yield chunk

    @staticmethod
    async def _collect_audio(chunks: AsyncGenerator[bytes, None]) -> bytes:
        audio = BytesIO()
        async with aclosing(chunks):
            async for chunk in chunks:
                audio.write(chunk)
        return audio.getvalue()

    @classmethod
    async def _audio_record(
        cls, chunks: AsyncGenerator[bytes, None], mime: str | None = None
    ) -> Record:
        audio = await cls._collect_audio(chunks)
        if not audio:
            raise ValueError("Speech synthesis returned no audio")
        return Record(record=base64.b64encode(audio).decode("ascii"), mime=mime)

    @abstractmethod
    def _stream_audio(self, text: str, **kwargs) -> AsyncGenerator[bytes, None]:
        """Yield audio fragments in playback order."""


class STTModelClient(BaseModelClient):
    type = ModelType.STT

    def __init__(self, model: ModelInfo):
        super().__init__(model)

    async def speech_to_text(self, record: Record, **kwargs) -> str:
        pass


class ImageModelClient(BaseModelClient):
    type = ModelType.IMAGE

    def __init__(self, model: ModelInfo):
        super().__init__(model)

    async def text_to_image(self, prompt: str) -> Image:
        pass

    async def image_to_image(self, prompt: str, image: Image | list[Image]) -> Image:
        pass


class VideoModelClient(BaseModelClient):
    type = ModelType.VIDEO

    def __init__(self, model: ModelInfo):
        super().__init__(model)

    async def generate_video(
        self, prompt: str, ref: list[Image] | None = None, duration: int = 5, **kwargs
    ) -> Video:
        pass


# class EmbeddingModelClient(BaseModelClient):
#     type = ModelType.EMBEDDING

#     def __init__(self, model: ModelInfo):
#         super().__init__(model)

#     async def generate(self, text: str) -> list[float]:
#         """Generate embedding vector of the given text"""
#         pass

#     async def generate_batch(self, texts: List[str]) -> List[List[float]]:
#         """Generate embedding vector batch of the given texts"""
#         pass


class EmbeddingModelClient(BaseModelClient):
    type = ModelType.EMBEDDING

    def __init__(self, model: ModelInfo):
        super().__init__(model)

    async def health_check(self) -> None:
        await self.embed(["ping"])

    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        pass


class RerankModelClient(BaseModelClient):
    type = ModelType.RERANK

    def __init__(self, model: ModelInfo):
        super().__init__(model)

    async def health_check(self) -> None:
        await self.rerank("ping", ["ping"])

    @abstractmethod
    async def rerank(
        self, query: str, documents: list[str], top_n: int | None = None, **kwargs
    ) -> list[RerankResult]:
        """
        Return the results sorted by relevance (High -> Low)

        query: user query
        documents: Candidate documents
        top_n: Optional, truncate result
        """


class DecisionModelClient(BaseModelClient):
    type = ModelType.DECISION

    async def health_check(self) -> None:
        await self.noul("ping", "Is the state ping?")

    @abstractmethod
    async def batch(self, request: DecisionBatchRequest) -> DecisionBatchResponse:
        """Answer named questions in one request, preserving input order."""
        raise NotImplementedError

    async def noul(
        self,
        state: DecisionContent,
        instructions: DecisionContent | None = None,
        *,
        criteria: dict[Literal["true", "false"], DecisionContent | None] | None = None,
    ) -> NoulResponse:
        """Return the probability that a yes/no question is true."""
        question = NoulQuestion(instructions=instructions, criteria=criteria)
        response = await self.batch(
            DecisionBatchRequest(state=state, questions={"decision": question})
        )
        return cast(NoulResponse, response.answers["decision"])

    async def choice(
        self,
        state: DecisionContent,
        instructions: DecisionContent | None = None,
        *,
        criteria: dict[str, DecisionContent | None],
    ) -> ChoiceResponse:
        """Select one option from named criteria."""
        question = ChoiceQuestion(instructions=instructions, criteria=criteria)
        response = await self.batch(
            DecisionBatchRequest(state=state, questions={"decision": question})
        )
        return cast(ChoiceResponse, response.answers["decision"])

    async def score(
        self,
        state: DecisionContent,
        instructions: DecisionContent | None = None,
        *,
        criteria: list[DecisionContent],
    ) -> ScoreResponse:
        """Rate the state against ordered descriptive levels."""
        question = ScoreQuestion(instructions=instructions, criteria=criteria)
        response = await self.batch(
            DecisionBatchRequest(state=state, questions={"decision": question})
        )
        return cast(ScoreResponse, response.answers["decision"])


class BaseProvider(ABC):
    models: dict[ModelType, type[BaseModelClient]]

    def __init__(self, provider_id, provider_name, provider_config):
        self.provider_id: str = provider_id
        self.provider_name: str = provider_name
        self.provider_config: dict = provider_config
        self._config_updater: Callable[[BaseProvider, dict], Awaitable[None]] | None = (
            None
        )

    @classmethod
    async def get_login_ui(cls) -> dict | None:
        """Return optional login fields and localized text for the WebUI schema."""
        return None

    @classmethod
    def create_oauth_login_handler(cls, config: dict) -> OAuthLoginHandler | None:
        """Create an OAuth attempt for a provider declaring login_method=oauth."""
        return None

    @classmethod
    async def on_delete(cls, config: dict) -> None:
        """Release persistent resources after deletion, including for inactive providers."""

    async def update_config(self, patch: dict) -> None:
        """Persist a partial provider configuration and refresh managed clients."""
        if self._config_updater is None:
            raise ProviderAPIError("Provider is not managed by a ProviderManager")
        await self._config_updater(self, patch)

    def get_model_client(self, model_type: ModelType) -> BaseModelClient:
        if model_type not in self.models:
            raise ValueError(f"Model type {model_type.value} not implemented")
        return self.models[model_type]

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        """List candidates using the data sources chosen by this provider."""
        return []
