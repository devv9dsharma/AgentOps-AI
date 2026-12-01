from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Metric = Literal["revenue", "orders", "aov"]
Dimension = Literal["region", "channel", "month"]
Status = Literal["answered", "clarification", "refused", "undefined", "timeout", "stopped"]


class Message(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Scope(Message):
    month: str | None = Field(default=None, pattern=r"^2025-(0[1-9]|1[0-2])$")
    region: Literal["north", "south", "west"] | None = None
    channel: Literal["web", "store", "partner"] | None = None


class Plan(Message):
    metric: Metric
    group_by: Dimension | None = None
    scope: Scope = Field(default_factory=Scope)


class Decision(Message):
    plan: Plan | None = None
    status: Literal["clarification", "refused"] | None = None
    reason: str
    message: str


class Aggregate(Message):
    bucket: str | None
    cents: int = Field(ge=0)
    orders: int = Field(ge=0)


class Value(Message):
    bucket: str | None
    value: str | None
    orders: int


class Answer(Message):
    correlation_id: str
    status: Status
    reason: str
    message: str
    plan: Plan | None = None
    values: list[Value] = Field(default_factory=list)
    unit: str | None = None
    attempts: int = 0
