from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Language = Literal["en", "hi", "gu"]


@dataclass(frozen=True)
class IncomingEvent:
    key: str
    kind: str
    sender: str
    timestamp: float
    text: str = ""
    message_type: str = "text"
    provider_id: str = ""
    status: str = ""
    callback_id: str = ""
    error_code: str = ""


class LeadFact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: Literal[
        "name", "business", "industry", "problem", "service_interest", "budget", "timeline", "email"
    ]
    value: str = Field(min_length=1, max_length=500)
    evidence: str = Field(min_length=1, max_length=1000)
    message_id: int


class Requirement(BaseModel):
    """A stated need. value is normalised; evidence must be the customer's exact words."""

    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=120)
    evidence: str = Field(min_length=1, max_length=1000)
    message_id: int


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reply: str = Field(default="", max_length=2000)
    action: Literal["reply", "save_lead", "request_meeting", "handoff", "quote", "show_items"] = (
        "reply"
    )
    language: Language = "en"
    facts: list[LeadFact] = Field(default_factory=list, max_length=8)
    price_id: str | None = None
    item_ids: list[str] = Field(default_factory=list, max_length=10)
    requirements: list[Requirement] = Field(default_factory=list, max_length=20)


@dataclass
class ModelResult:
    decision: Decision
    input_tokens: int = 0
    output_tokens: int = 0
