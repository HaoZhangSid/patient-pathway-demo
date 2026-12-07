from __future__ import annotations

from datetime import date, datetime
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Tracks describe recorded problems/episodes, not a closed disease catalogue.
# Existing keys remain valid for stored extractions and current demonstrations.
Track = str
Phase = Literal["assessment", "investigation", "treatment", "recovery", "ongoing", "other"]
ActivityType = Literal["contact", "test", "medication", "procedure", "care", "diagnosis", "communication", "measurement", "background", "administrative"]
Status = Literal["reported", "suspected", "confirmed", "ordered", "planned", "booked", "performed", "final", "completed", "active", "stopped", "cancelled", "refuted", "conditional", "unknown"]
ResponsibleParty = Literal["patient", "care_team", "caregiver", "unknown"]


class InstructionScope(StrictModel):
    """Source-recorded limits, separate from an instruction's clinical status."""

    kind: Literal["ongoing", "encounter", "episode", "event", "condition", "time_window", "unknown"]
    text: str = Field(min_length=1)
    reference_id: str | None = None
    stage: str | None = None
    condition: str | None = None
    starts_at: str | None = None
    ends_at: str | None = None
    end_condition: str | None = None
    evidence_quotes: list[str] = Field(min_length=1)
    context_basis: Literal["bounded", "standalone_condition", "standalone_ongoing", "unresolved"] | None = None
    context_evidence: list[str] | None = Field(default=None, min_length=1)

    @model_serializer(mode="wrap")
    def preserve_legacy_shape(self, handler):
        # 只省略新增且未复核的两个键。旧范围的其他空值必须原样保留，
        # 否则读取旧发布时会改变其医疗事实指纹。
        value = handler(self)
        if self.context_basis is None:
            value.pop("context_basis", None)
        if self.context_evidence is None:
            value.pop("context_evidence", None)
        return value


class ScopeTransition(StrictModel):
    """An observed stage or handover, not an inferred stop/cancellation order."""

    kind: Literal["stage_reached", "responsibility_handover", "scope_ended"]
    scope_kind: Literal["encounter", "episode", "event", "condition", "unknown"] = "unknown"
    text: str = Field(min_length=1)
    reference_id: str | None = None
    stage: str | None = None
    from_party: ResponsibleParty | None = None
    to_party: ResponsibleParty | None = None
    evidence_quotes: list[str] = Field(min_length=1)


class Detail(StrictModel):
    name: str
    value: str
    evidence_quote: str


class ReportEvent(StrictModel):
    """原文中的报告动作；对象提及不等于已经确定跨文档关联。"""

    action: Literal["reference", "review", "discussion", "contact"]
    status: Literal["completed", "planned", "negated", "historical"]
    performer_role: str | None = None
    recipient: Literal["patient", "caregiver", "clinician", "unspecified"] = "unspecified"
    object_text: str = Field(min_length=1)
    report_reference: str | None = None
    report_revision: str | None = None
    test_date: str | None = None
    result_names: list[str] = Field(default_factory=list)
    evidence_quote: str = Field(min_length=1)
    occurred_at: str | None = None


class Fact(StrictModel):
    fact_type: Literal["diagnosis", "symptom", "measurement", "order", "appointment", "procedure", "administration", "dispensing", "instruction", "result", "communication", "context", "outcome", "care_transition", "work_plan"]
    activity_type: ActivityType
    activity_name: str
    care_track: Track
    care_track_title: str | None = None
    concept_keys: list[str] = Field(default_factory=list)
    patient_title: str | None = None
    patient_text: str | None = None
    episode_id: str | None = None
    responsible_party: ResponsibleParty = "unknown"
    responsibility_text: str | None = None
    patient_use: Literal["action", "waiting", "detail", "source_only"] | None = Field(
        default=None,
        description="Reviewed use for structured preparation clauses only; ordinary extraction leaves this null and uses patient_action plus responsible_party.",
    )
    instruction_scope: InstructionScope | None = None
    scope_transition: ScopeTransition | None = None
    phase: Phase
    status: Status
    text: str
    evidence_quotes: list[str] = Field(min_length=1)
    occurred_at: str | None = None
    scheduled_start: str | None = None
    scheduled_end: str | None = None
    arrival_time: str | None = None
    performed_start: str | None = None
    performed_end: str | None = None
    explicit_id: str | None = None
    patient_action: bool = False
    is_negated: bool = False
    is_historical: bool = False
    details: list[Detail] = Field(default_factory=list)
    report_events: list[ReportEvent] = Field(default_factory=list)
    report_events_verified: bool = False

    @field_validator("care_track")
    @classmethod
    def normalize_track(cls, value: str) -> str:
        value = re.sub(r"[^\w]+", "-", value.strip().casefold(), flags=re.UNICODE).strip("-_")
        if not value:
            raise ValueError("Care track must name a recorded problem or general care")
        return value

    @field_validator("concept_keys")
    @classmethod
    def normalize_concepts(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(re.sub(r"[^\w]+", "_", value.strip().casefold(), flags=re.UNICODE).strip("_")
                                 for value in values if value.strip()))


class NoRelevantFacts(StrictModel):
    """显式说明已读来源为何没有患者相关事实；不是撤回或删除指令。"""

    reason_code: Literal["administrative_only", "generic_information_only"]
    explanation: str = Field(min_length=1)
    evidence_quotes: list[str] = Field(min_length=1)


class Extraction(StrictModel):
    document_kind: str
    title: str
    facts: list[Fact]
    outcome: Literal["facts", "no_relevant_facts"] = "facts"
    no_relevant_facts: NoRelevantFacts | None = None


class PreparationScopeBoundary(StrictModel):
    """Only source-stated limits on when one preparation instruction applies."""

    stage: str | None = None
    condition: str | None = None
    starts_at: str | None = None
    ends_at: str | None = None
    end_condition: str | None = None
    evidence_quotes: list[str] = Field(default_factory=list)


class PreparationSegment(StrictModel):
    """One exact source clause with its reviewed use and responsible party."""

    evidence_quote: str = Field(min_length=1)
    responsible_party: ResponsibleParty = "unknown"
    use: Literal["action", "waiting", "detail"] = "detail"
    scope_boundary: PreparationScopeBoundary | None = Field(
        default=None,
        description="Exact applicability limits only. The parent arrangement is bound from its structured ID.",
    )


class PreparationSegmentation(StrictModel):
    """Complete ordered partition of one structured arrangement's preparation."""

    segments: list[PreparationSegment] = Field(min_length=1)


class SourceIdentity(StrictModel):
    systemId: str
    sourcePatientId: str
    recordId: str

    def token(self) -> tuple[str, str, str]:
        return self.systemId, self.sourcePatientId, self.recordId


class SourceEnvelope(StrictModel):
    key: str
    identity: SourceIdentity
    revisionId: str
    predecessorRevisionId: str | None = None
    operation: Literal["create", "correct", "amend", "reschedule", "cancel", "stop", "retract", "forward"]
    organizationId: str
    unitId: str
    authorRole: str
    authoredAt: str
    clinicalTime: str
    revisionEffectiveAt: str | None = None
    clinicalTimeMeaning: str | None = None
    sourcePayload: dict
    links: list[dict[str, str]] = Field(default_factory=list)

    @field_validator("authoredAt", "revisionEffectiveAt")
    @classmethod
    def validate_timestamp(cls, value):
        if value is not None:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.utcoffset() is None:
                raise ValueError("Timestamp must include UTC offset")
        return value

    @field_validator("clinicalTime")
    @classmethod
    def clinical_time_precision(cls, value):
        if "T" in value:
            if datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() is None:
                raise ValueError("Clinical timestamp must include UTC offset")
        elif re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", value):
            date.fromisoformat(value + ("-01-01" if len(value)==4 else "-01" if len(value)==7 else ""))
        else:
            raise ValueError("Clinical time must preserve an ISO date/time precision")
        return value


class BoundFact(Fact):
    fact_id: str
    source_key: str
    source_revision: str
    source_identity: tuple[str, str, str]
    organization_id: str
    author_role: str
    authored_at: str
    clinical_time: str
    received_at: str
    encounter_id: str | None = None
    source_links: list[dict[str, str]] = Field(default_factory=list)
    # 第二个模型的独立复核结果（judgment_check）；None 表示这条事实没有经过复核（结构化来源或旧发布）。
    judgment_review: dict[str, Any] | None = None


class PatientBinding(StrictModel):
    systemId: str
    sourcePatientId: str
    patientId: str


class IngestRequest(StrictModel):
    patient_id: str
    delivery_id: str
    received_at: str
    records: list[SourceEnvelope] = Field(min_length=1)
    patient_bindings: list[PatientBinding] = Field(default_factory=list)
    mode: Literal["incremental", "historical_import"] = "incremental"
    history_completeness: Literal["full", "latest_only"] = "full"

    @field_validator("received_at")
    @classmethod
    def received_timestamp(cls, value):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.utcoffset() is None:
            raise ValueError("Timestamp must include UTC offset")
        return value
