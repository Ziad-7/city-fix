"""Typed contracts for the agent layer (API bodies, tasks, messages and results)."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Role = Literal["citybrain", "cityops", "citycycle", "fixfirst"]
RunStatus = Literal["running", "needs_input", "ready", "degraded", "failed"]
TaskStatus = Literal["pending", "running", "completed", "needs_input", "blocked", "failed"]
Source = Literal["model", "mixed", "fallback"]
PolicyId = Literal["oldest_first", "smallest_first"]
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Depot(Strict):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class ConstraintsInput(Strict):
    vehicle_count: int | None = Field(default=None, alias="vehicleCount", ge=1, le=20)
    capacity_kg: float | None = Field(default=None, alias="capacityKg", gt=0, le=5000)
    depot: Depot | None = None


class CreateRunInput(Strict):
    goal: str = Field(default="", max_length=500)
    district: str | None = Field(default=None, max_length=100)
    service_date: str | None = Field(default=None, alias="serviceDate")
    constraints: ConstraintsInput = Field(default_factory=ConstraintsInput)
    # The admin confirms fields interpreted from the Arabic goal before any solver call.
    confirm_interpreted: bool = Field(default=False, alias="confirmInterpreted")
    capacity_scope: Literal["per_vehicle", "total"] | None = Field(default=None, alias="capacityScope")

    @field_validator("service_date")
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        if value is not None and not DATE_RE.match(value):
            raise ValueError("serviceDate must be YYYY-MM-DD")
        return value


class ReplanInput(Strict):
    goal: str = Field(default="", max_length=500)
    constraints: ConstraintsInput = Field(default_factory=ConstraintsInput)
    confirm_interpreted: bool = Field(default=False, alias="confirmInterpreted")


class ApproveInput(Strict):
    expected_revision: int = Field(alias="expectedRevision", ge=1)
    selected_policy: PolicyId = Field(alias="selectedPolicy")
    artifact_hash: str = Field(alias="artifactHash", min_length=64, max_length=64)
    snapshot_fingerprint: str = Field(alias="snapshotFingerprint", min_length=64, max_length=64)


class RejectInput(Strict):
    expected_revision: int = Field(alias="expectedRevision", ge=1)
    comment: str | None = Field(default=None, max_length=500)


class ExplainInput(Strict):
    policy: PolicyId
    pickup_id: str | None = Field(default=None, alias="pickupId", max_length=50)


class ScenarioInput(Strict):
    vehicle_count: int | None = Field(default=None, alias="vehicleCount", ge=1, le=20)
    capacity_kg: float | None = Field(default=None, alias="capacityKg", gt=0, le=5000)
    policy: PolicyId | None = None


class AssistantPin(Strict):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class AssistantTurnInput(Strict):
    text: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = Field(default=None, alias="conversationId", max_length=40)
    draft_version: int | None = Field(default=None, alias="draftVersion", ge=0)
    pin: AssistantPin | None = None
    address: str | None = Field(default=None, max_length=300)


class ReportInput(Strict):
    period: Literal["day", "week", "month"] = "week"


class AskInput(Strict):
    question: str = Field(min_length=3, max_length=300)


class UpdateDraftInput(Strict):
    note: str | None = Field(default=None, max_length=300)


class UpdateSendInput(Strict):
    text_ar: str = Field(alias="textAr", min_length=10, max_length=600)
    state_token: str = Field(alias="stateToken", min_length=8, max_length=64)


# --- inter-agent contracts ---------------------------------------------------------------------


class AgentTask(Strict):
    """Server-assigned routing metadata + a bounded objective. Models never set the ids."""

    run_id: str = Field(alias="runId")
    task_id: str = Field(alias="taskId")
    parent_task_id: str | None = Field(default=None, alias="parentTaskId")
    sender: Role
    recipient: Role
    context_version: int = Field(alias="contextVersion")
    snapshot_fingerprint: str | None = Field(default=None, alias="snapshotFingerprint")
    objective: str = Field(max_length=300)
    scope: dict[str, Any]
    evidence_refs: list[str] = Field(default_factory=list, alias="evidenceRefs")


class AgentResult(Strict):
    task_id: str = Field(alias="taskId")
    role: Role
    status: Literal["completed", "needs_input", "blocked", "failed"]
    context_version: int = Field(alias="contextVersion")
    payload: dict[str, Any] = Field(default_factory=dict)
    summary_ar: str = Field(default="", alias="summaryAr", max_length=600)
    missing_fields: list[str] = Field(default_factory=list, alias="missingFields")
    warnings: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list, alias="evidenceRefs")
    provenance: Literal["model", "fallback"] = "fallback"
    failure_code: str | None = Field(default=None, alias="failureCode")


class AgentMessage(Strict):
    run_id: str = Field(alias="runId")
    task_id: str = Field(alias="taskId")
    sender: Role
    recipient: Role
    message_type: Literal["task", "result", "correction"] = Field(alias="messageType")
    context_version: int = Field(alias="contextVersion")
    snapshot_fingerprint: str | None = Field(default=None, alias="snapshotFingerprint")
    evidence_refs: list[str] = Field(default_factory=list, alias="evidenceRefs")


class ModelAction(Strict):
    """The only shape a model may return inside a role loop."""

    action: Literal["call_tool", "finish", "request_input", "delegate_task"]
    tool: str | None = Field(default=None, max_length=60)
    args: dict[str, Any] = Field(default_factory=dict)
    recipient: Role | None = None
    summary_ar: str | None = Field(default=None, alias="summaryAr", max_length=600)
    missing_fields: list[str] = Field(default_factory=list, alias="missingFields")
