"""把事件级患者表达接入现有审核提案。

这里保存的是待审核候选，不是患者正式内容。候选中的每句话都必须回到
同一事件的事实和来源；审核前后沿用现有 proposal 原子边界。
"""
from __future__ import annotations

from typing import Iterable

from .event_wording import EVENT_PROMPT_VERSION, EVENT_WORDING_VERSION, EventWording, build_patient_copy_draft
from .models import BoundFact, SourceEnvelope
from .patient_events import EVENT_BUILDER_VERSION, build_patient_content_draft
from .patient_content_models import PatientContent


PATIENT_CONTENT_CANDIDATE_VERSION = "patient-content-candidate-0.1"


async def build_patient_content_candidate(
    patient_id: str,
    facts: Iterable[BoundFact],
    sources: Iterable[SourceEnvelope],
    *,
    cutoff: str | None = None,
    publication_base: dict | None = None,
    source_manifest_digest: str | None = None,
    event_wording: EventWording | None = None,
) -> tuple[dict, list[dict]]:
    """Build one unapproved candidate for the current source revision.

    A model failure only leaves a deterministic, source-bound draft. It never
    prevents the existing pathway proposal from being reviewed and never
    changes a clinical fact.
    """
    rows = list(facts)
    content = build_patient_content_draft(patient_id, rows, list(sources), cutoff=cutoff)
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
