"""Typed requests and results for text decision models."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DecisionContent = str | dict[str, Any] | list[Any]
Probability = Annotated[float, Field(strict=True, ge=0, le=1)]


def validate_decision_content(content: DecisionContent) -> None:
    if not isinstance(content, (str, dict, list)):
        raise ValueError("Decision content must be a string, object or list")
    if isinstance(content, dict) and not all(isinstance(key, str) for key in content):
        raise ValueError("Decision content keys must be strings")


class DecisionModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, hide_input_in_errors=True
    )


class DecisionUsage(DecisionModel):
    input_tokens: int = Field(strict=True, ge=0)
    output_tokens: int = Field(strict=True, ge=0)


class DecisionResponse(DecisionModel):
    model: str = Field(min_length=1)
    usage: DecisionUsage


class NoulResponse(DecisionResponse):
    type: Literal["noul"]
    noul: Probability


class ChoiceResponse(DecisionResponse):
    type: Literal["choice"]
    choice: str
    confidence: Probability
    probabilities: dict[str, Probability] = Field(min_length=1)


class ScoreResponse(DecisionResponse):
    type: Literal["score"]
    score: float = Field(strict=True, ge=0)
    confidence: Probability
    probabilities: dict[str, Probability] = Field(min_length=2, max_length=10)
    legend: dict[str, DecisionContent | None]


DecisionAnswer = NoulResponse | ChoiceResponse | ScoreResponse


class NoulQuestion(DecisionModel, strict=True):
    type: Literal["noul"] = "noul"
    instructions: DecisionContent | None = None
    criteria: dict[Literal["true", "false"], DecisionContent | None] | None = None

    @model_validator(mode="after")
    def require_description(self):
        if self.instructions is None and not any(
            v is not None for v in (self.criteria or {}).values()
        ):
            raise ValueError(
                "Noul requires instructions or a true/false criterion description"
            )
        return self


class ChoiceQuestion(DecisionModel, strict=True):
    type: Literal["choice"] = "choice"
    instructions: DecisionContent | None = None
    criteria: dict[str, DecisionContent | None] = Field(min_length=1, max_length=255)


class ScoreQuestion(DecisionModel, strict=True):
    type: Literal["score"] = "score"
    instructions: DecisionContent | None = None
    criteria: list[DecisionContent] = Field(min_length=2, max_length=10)


DecisionQuestion = Annotated[
    NoulQuestion | ChoiceQuestion | ScoreQuestion, Field(discriminator="type")
]


class DecisionBatchRequest(DecisionModel, strict=True):
    state: DecisionContent
    questions: dict[Annotated[str, Field(pattern=r"\S")], DecisionQuestion] = Field(
        min_length=1
    )


class DecisionBatchResponse(DecisionResponse):
    """Usage covers all answers in this request."""

    answers: dict[str, DecisionAnswer] = Field(min_length=1)
