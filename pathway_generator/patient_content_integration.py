"""把事件级患者表达接入现有审核提案。

这里保存的是待审核候选，不是患者正式内容。候选中的每句话都必须回到
同一事件的事实和来源；审核前后沿用现有 proposal 原子边界。
"""
from __future__ import annotations

from typing import Iterable

from .event_wording import EVENT_PROMPT_VERSION, EVENT_WORDING_VERSION, EventWording, build_patient_copy_draft
from .models import BoundFact, SourceEnvelope
from .patient_events import EVENT_BUILDER_VERSION, build_patient_content_draft
from .patient_content_models import PatientClaim, PatientContent


PATIENT_CONTENT_CANDIDATE_VERSION = "patient-content-candidate-0.4"


async def build_patient_content_candidate(
    patient_id: str,
    facts: Iterable[BoundFact],
    sources: Iterable[SourceEnvelope],
    *,
    cutoff: str | None = None,
    publication_base: dict | None = None,
    source_manifest_digest: str | None = None,
    event_wording: EventWording | None = None,
    reference_sources: Iterable[SourceEnvelope] = (),
) -> tuple[dict, list[dict]]:
    """Build one unapproved candidate for the current source revision.

    A model failure only leaves a deterministic, source-bound draft. It never
    prevents the existing pathway proposal from being reviewed and never
    changes a clinical fact.
    """
    rows = list(facts)
    content = build_patient_content_draft(patient_id, rows, list(sources), cutoff=cutoff,
                                          reference_sources=list(reference_sources))
    # Bind the candidate to the same confirmed publication and source manifest
    # used by the legacy proposal. Without these two values an event draft
    # could look valid while belonging to a different review baseline.
    content.publication_base = publication_base
    content.source_manifest_digest = source_manifest_digest
    copies = {}
    metrics: list[dict] = []
    for event_id, event in content.events_by_id.items():
        event_facts = [row for row in rows if row.fact_id in event.fact_ids]
        if event_wording is None:
            copy = build_patient_copy_draft(event, event_facts, content.fact_uses,
                                            cutoff=cutoff, audience="patient")
            metrics.append({"event_id": event_id, "status": "deterministic_draft",
                            "model_calls": 0, "fact_count": len(event_facts)})
        else:
            copy, usage = await event_wording.enrich(event, event_facts, content.fact_uses,
                                                     cutoff=cutoff, audience="patient",
                                                     patient_id=patient_id)
            metrics.append(usage)
        copies[event_id] = copy
    content.copy_by_event_id = copies
    candidate = {
        "candidate_version": PATIENT_CONTENT_CANDIDATE_VERSION,
        "status": "draft",
        "patient_content": content.model_dump(mode="json"),
        "summary": {
            "event_count": len(content.events_by_id),
            "copy_count": len(copies),
            "missing_field_count": sum(len(copy.missing_fields) for copy in copies.values()),
            "validation_issue_count": sum(len(copy.validation_issues) for copy in copies.values()),
        },
        "generation": {
            "event_builder_version": EVENT_BUILDER_VERSION,
            "event_wording_version": EVENT_WORDING_VERSION,
            "event_prompt_version": EVENT_PROMPT_VERSION,
            "cutoff": cutoff,
        },
    }
    return candidate, metrics


def remove_patient_content_candidate(view: dict) -> dict:
    """Return a detached publishable view without internal review material."""
    value = dict(view)
    value.pop("patient_content_candidate", None)
    return value


def approve_patient_content_candidate(candidate: dict | None, *, publication_base: dict | None,
                                      source_manifest_digest: str | None) -> dict | None:
    """Convert one reviewed candidate into the immutable published content.

    The candidate is validated again at the publication boundary. Its event
    context and source manifest must match the proposal being published; a
    stale or hand-edited candidate cannot silently become patient content.
    """
    if not isinstance(candidate, dict) or not isinstance(candidate.get("patient_content"), dict):
        return None
    try:
        content = PatientContent.model_validate(candidate["patient_content"])
    except (TypeError, ValueError):
        # A legacy or hand-edited proposal may contain an incomplete event
        # draft. It must never reach the patient, but it also must not block
        # publication of the separately validated legacy pathway.
        return None
    if content.publication_base != publication_base:
        raise ValueError("The event-level patient content belongs to a different publication baseline.")
    if content.source_manifest_digest != source_manifest_digest:
        raise ValueError("The event-level patient content belongs to a different source manifest.")
    value = content.model_dump(mode="json")
    for item in value["copy_by_event_id"].values():
        item["copy_status"] = "approved"
    return value


def activity_event_copy_match(view: dict, activity: dict) -> tuple[dict, dict] | None:
    """Match a legacy activity to one event only when their fact sets are identical."""
    candidate = view.get("patient_content_candidate") if isinstance(view, dict) else None
    raw = candidate.get("patient_content") if isinstance(candidate, dict) else None
    if not isinstance(raw, dict):
        return None
    try:
        content = PatientContent.model_validate(raw)
    except (TypeError, ValueError):
        return None
    activity_facts = {fact.get("fact_id") for fact in activity.get("facts", []) if fact.get("fact_id")}
    if not activity_facts:
        return None
    matches = [event for event in content.events_by_id.values()
               if set(event.fact_ids) == activity_facts]
    if len(matches) != 1:
        return None
    event = matches[0]
    copy = content.copy_by_event_id.get(event.event_id)
    if copy is None:
        return None
    return event.model_dump(mode="json"), copy.model_dump(mode="json")


def apply_activity_wording_to_event_copy(view: dict, activity: dict, *, title: str,
                                         patient_explanation: str, event_id: str | None = None,
                                         expected_copy_revision: int | None = None) -> dict:
    """Apply one exact legacy wording edit to its source-bound event copy."""
    match = activity_event_copy_match(view, activity)
    if match is None:
        raise ValueError("This activity does not map to exactly one patient-history event. Its wording cannot be safely synchronized.")
    event_data, copy_data = match
    if event_id is not None and event_id != event_data["event_id"]:
        raise ValueError("The patient-history event changed. Refresh the review before saving.")
    if expected_copy_revision is not None and expected_copy_revision != copy_data["copy_revision"]:
        raise ValueError("The patient-history wording changed since you opened this draft. Refresh the review before saving.")
    candidate = view["patient_content_candidate"]
    content = PatientContent.model_validate(candidate["patient_content"])
    event = content.events_by_id[event_data["event_id"]]
    copy = content.copy_by_event_id[event.event_id]
    old_revision = copy.copy_revision
    copy.title = title
    copy.wording_edited = True
    copy.summary = None
    if patient_explanation:
        copy.summary = PatientClaim(
            text=patient_explanation,
            fact_ids=list(event.fact_ids),
            source_revision_refs=list(event.source_refs),
            visibility="summary",
        )
    copy.copy_revision += 1
    candidate["patient_content"] = content.model_dump(mode="json")
    return {"event_id": event.event_id, "base_copy_revision": old_revision,
            "evidence_refs": [source.model_dump(mode="json") for source in event.source_refs]}
