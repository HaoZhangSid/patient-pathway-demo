"""严格的患者阅读模型契约。

这些结构只描述候选阅读模型，不替换现有的 BoundFact，也不负责发布或
决定临床事实。R2 先让事件身份、事实用途和来源引用有明确的边界，后续
的受约束患者表达再使用这些结构。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ContentModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


EventKind = Literal[
    "contact", "encounter", "appointment", "assessment", "diagnosis",
    "test", "result", "medication", "procedure", "care", "discharge",
    "follow_up", "message", "other",
]
EventStatus = Literal[
    "recorded", "planned", "in_progress", "completed", "waiting",
    "active", "conditional", "cancelled", "ended", "unknown",
]
TimePrecision = Literal["instant", "date", "month", "year", "unknown"]
FactUseKind = Literal[
    "event_reason", "outcome", "action", "waiting", "detail", "profile", "source_only",
]
Visibility = Literal["page", "summary", "detail", "source_only"]
SlotState = Literal["supported", "missing", "not_applicable"]
RelationKind = Literal[
    "arranges", "fulfills", "produces_report", "reviews_report",
    "explains_report", "replaces", "cancels", "closes-plan", "part_of",
    "corroborates-same-arrangement",
]


class SourceRef(ContentModel):
    source_key: str = Field(min_length=1)
    system_id: str = Field(min_length=1)
    source_patient_id: str = Field(min_length=1)
    record_id: str = Field(min_length=1)
    source_revision: str = Field(min_length=1)


class TimeValue(ContentModel):
    """保留来源时间的精度；没有时刻时不补出时刻。"""

    value: str | None = None
    precision: TimePrecision = "unknown"
    timezone: str | None = None
    evidence_fact_ids: list[str] = Field(default_factory=list)


class EventRelation(ContentModel):
    kind: RelationKind
    target_event_id: str = Field(min_length=1)
    target_event_revision: int = Field(ge=1)
    evidence_fact_ids: list[str] = Field(default_factory=list)
    report_id: str | None = None
    report_revision: str | None = None


class FactUse(ContentModel):
    fact_id: str = Field(min_length=1)
    event_id: str | None = None
    uses: list[FactUseKind] = Field(min_length=1)
    reason: str = Field(min_length=1)
    evidence_fact_ids: list[str] = Field(default_factory=list)


class PatientEvent(ContentModel):
    event_id: str = Field(min_length=1)
    event_revision: int = Field(default=1, ge=1)
    kind: EventKind
    source_refs: list[SourceRef] = Field(min_length=1)
    fact_ids: list[str] = Field(min_length=1)
    occurred_time: TimeValue = Field(default_factory=TimeValue)
    planned_time: TimeValue = Field(default_factory=TimeValue)
    recorded_at: str | None = None
    received_at: str | None = None
    clinical_status: EventStatus = "unknown"
    applicability: str | None = None
    relations: list[EventRelation] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    care_context_refs: list[str] = Field(default_factory=list)
    validation_issues: list[str] = Field(default_factory=list)


class PatientClaim(ContentModel):
    text: str = Field(min_length=1)
    fact_ids: list[str] = Field(min_length=1)
    source_revision_refs: list[SourceRef] = Field(min_length=1)
    visibility: Visibility = "detail"


class PatientAction(PatientClaim):
    pass


class PatientWaiting(PatientClaim):
    pass


class PatientChange(ContentModel):
    text: str = Field(min_length=1)
    fact_ids: list[str] = Field(min_length=1)
    source_revision_refs: list[SourceRef] = Field(min_length=1)
    visibility: Visibility = "detail"


class MissingField(ContentModel):
    field: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    fact_ids: list[str] = Field(default_factory=list)
    visibility: Visibility = "detail"


class SlotEvidence(ContentModel):
    state: SlotState
    fact_ids: list[str] = Field(default_factory=list)
    reason: str | None = None


class PatientCopy(ContentModel):
    event_id: str = Field(min_length=1)
    event_revision: int = Field(ge=1)
    copy_revision: int = Field(default=1, ge=1)
    copy_status: Literal["draft", "proposed", "approved", "rejected"] = "draft"
    title: str | None = None
    summary: PatientClaim | None = None
    wording_edited: bool = False
    claims: list[PatientClaim] = Field(default_factory=list)
    actions: list[PatientAction] = Field(default_factory=list)
    waiting: list[PatientWaiting] = Field(default_factory=list)
    schedule: dict | None = None
    changes: list[PatientChange] = Field(default_factory=list)
    detail_sections: list[PatientClaim] = Field(default_factory=list)
    missing_fields: list[MissingField] = Field(default_factory=list)
    required_slots: dict[str, SlotEvidence] = Field(default_factory=dict)
    validation_issues: list[str] = Field(default_factory=list)


class PatientContent(ContentModel):
    schema_version: str = Field(min_length=1)
    patient_id: str = Field(min_length=1)
    publication_base: dict | None = None
    cutoff: str | None = None
    source_manifest_digest: str | None = None
    events_by_id: dict[str, PatientEvent] = Field(default_factory=dict)
    copy_by_event_id: dict[str, PatientCopy] = Field(default_factory=dict)
    fact_uses: list[FactUse] = Field(default_factory=list)
    care_items_by_id: dict = Field(default_factory=dict)
    profile_items: list[dict] = Field(default_factory=list)
    page_refs: dict[str, list[str]] = Field(default_factory=dict)
    generation_versions: dict[str, str] = Field(default_factory=dict)
    # 发布时与上一版已发布内容逐项比较得出的预约时间变化（按事件编号）；只来自结构化计划时间，不由模型生成。
    schedule_changes: dict[str, dict] = Field(default_factory=dict)
