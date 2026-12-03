"""只读的来源记录回放。

正式发布历史和来源记录回放是两种不同的东西：前者读取真实发布快照，
后者只用当前已批准快照中已有的事实，按来源到达顺序重建累计页面，供
演示和人工检查使用。这里不接收来源、不调用模型、不写数据库。
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256

from .cases import SOURCE_QUEUE_VERSION
from .demo_state import deliveries_for_run
from .models import BoundFact, SourceEnvelope
from .event_wording import build_patient_copy_draft
from .patient_events import build_patient_content_draft
from .presentation import add_care_steps
from .projection import build_pathway


def _all_facts(view: dict) -> list[dict]:
    return [
        fact
        for track in view.get("tracks", [])
        for activity in track.get("activities", [])
        for fact in activity.get("facts", [])
        if isinstance(fact, dict) and fact.get("fact_id") and fact.get("source_key")
    ]


def _received_at(source: dict) -> str | None:
    return source.get("received_at") or source.get("authoredAt") or source.get("clinicalTime")


def _source_title(source: dict) -> str:
    payload = source.get("sourcePayload") or {}
    title = payload.get("title") or payload.get("documentType")
    if title:
        return str(title)
    record_type = payload.get("recordType")
    if record_type == "HospitalArrangement":
        return "Appointment record"
    if record_type:
        return str(record_type).replace("_", " ").replace("-", " ").capitalize()
    return "Care record"


def _source_order(case, published: dict, history: list[dict]) -> list[dict]:
    """Return one safe source-record step for each received source.

    The authored demo queue is preferred when the published view carries its
    queue context. A database history fallback keeps imported or older views
    replayable without guessing a scenario branch.
    """
    state = published.get("source_state") or {}
    received_keys = set(state.get("received_keys") or [])
    fact_keys = {fact["source_key"] for fact in _all_facts(published)}
    allowed = received_keys or fact_keys
    context = published.get("demo_context") or {}
    deliveries = []
    if case and context.get("case_id") == case.id:
        run = {
            "mode": context.get("kind") if context.get("kind") in {"baseline", "historical_import", "scenario"} else "baseline",
            "scenario_id": context.get("scenario_id"),
            "queue_version": context.get("queue_version") or SOURCE_QUEUE_VERSION,
        }
        try:
            deliveries = deliveries_for_run(case, run)
        except (KeyError, TypeError, ValueError):
            deliveries = []

    rows_by_key = {row.get("key"): row for row in history if row.get("key") in allowed}
    steps: list[dict] = []
    seen: set[str] = set()
    for delivery in deliveries:
        # Historical imports are deliberately split for playback. The real
        # import may have arrived as one batch, but the demo needs one source
        # record per visible step.
        for key in delivery.get("recordKeys", []):
            if key not in rows_by_key or key in seen:
                continue
            seen.add(key)
            row = rows_by_key[key]
            steps.append({
                "source_key": key,
                "source_revision": row.get("revisionId"),
                "record_title": _source_title(row),
                "received_at": _received_at(row),
                "clinical_time": row.get("clinicalTime"),
                "authored_at": row.get("authoredAt"),
                "delivery_id": delivery.get("deliveryId"),
            })

    # Older published views may not retain demo context. In that case, use the
    # durable source history order, never the final view's activity order.
    remaining = [row for key, row in rows_by_key.items() if key not in seen]
    remaining.sort(key=lambda row: (_received_at(row) or "~", row.get("key") or ""))
    for row in remaining:
        key = row.get("key")
        if not key:
            continue
        steps.append({
            "source_key": key,
            "source_revision": row.get("revisionId"),
            "record_title": _source_title(row),
            "received_at": _received_at(row),
            "clinical_time": row.get("clinicalTime"),
            "authored_at": row.get("authoredAt"),
            "delivery_id": None,
        })
    return steps


def source_playback_steps(case, published: dict, history: list[dict]) -> list[dict]:
    """Return manifest metadata for source-record playback."""
    steps = _source_order(case, published, history)
    for index, step in enumerate(steps):
        step["step"] = index
        step["playback_status"] = "reconstructed_from_approved_facts"
    return steps


def _reconstructed_patient_content(patient_id: str, facts: list[BoundFact], sources: list[SourceEnvelope], cutoff: str,
                                   reference_sources: list[SourceEnvelope] = ()) -> dict | None:
    if not facts:
        return None
    content = build_patient_content_draft(patient_id, facts, sources, cutoff=cutoff,
                                          reference_sources=reference_sources)
    copies = {}
    for event_id, event in content.events_by_id.items():
        event_facts = [fact for fact in facts if fact.fact_id in event.fact_ids]
        copies[event_id] = build_patient_copy_draft(event, event_facts, content.fact_uses, cutoff=cutoff, audience="patient")
    content.copy_by_event_id = copies
    value = content.model_dump(mode="json")
    value["generation_versions"]["source_playback"] = "source-playback-1"
    return value


def build_source_playback_view(patient_id: str, published: dict, history: list[dict], steps: list[dict], step: int, knowledge_snapshot: dict | None = None, *, relation_facts=()) -> dict:
    """Rebuild one cumulative, patient-safe source playback view."""
    if step < 0 or step >= len(steps):
        raise IndexError(step)
    visible_steps = steps[: step + 1]
    source_keys = {item["source_key"] for item in visible_steps}
    source_rows = [row for row in history if row.get("key") in source_keys]
    source_rows.sort(key=lambda row: (visible_steps.index(next(item for item in visible_steps if item["source_key"] == row.get("key"))), row.get("key") or ""))
    source_map = {row.get("key"): row for row in source_rows}
    all_facts = _all_facts(published)
    fact_rows = [fact for fact in all_facts if fact.get("source_key") in source_keys]
    cutoff = visible_steps[-1].get("authored_at") or visible_steps[-1].get("clinical_time") or published.get("as_of")
    if not cutoff:
        cutoff = published.get("as_of")
    # The formal demo queue may deliver a complete fixture in one historical
    # batch, so its stored received_at is identical for every source. For a
    # read-only source step, the queue position is the evidence boundary; do
    # not let that bulk timestamp hide facts belonging to the selected source.
    bound_facts = [BoundFact.model_validate(deepcopy(fact)).model_copy(update={"received_at": cutoff})
                   for fact in fact_rows]
    envelopes = [SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
                 for row in source_rows]
    coverage = None
    if relation_facts or (published.get("source_state") or {}).get("historical_relation_facts"):
        from .source_coverage import PublishedCoverage, recover_published_coverage
        approved = recover_published_coverage(published, history, relation_facts=relation_facts)
        if not approved.complete:
            raise ValueError("The approved relationship evidence could not be verified")
        # 正式批准事实不变；只读逐来源回看按本步可见来源重设接收边界。
        current_keys = {fact.source_key for fact in bound_facts}
        visible_history = [dict(row, received_at=cutoff) for row in approved.historical_sources if row["key"] in source_keys]
        coverage = PublishedCoverage(facts=bound_facts,
            current_sources=[dict(row, received_at=cutoff) for row in source_rows if row["key"] in current_keys],
            historical_sources=visible_history, clinical_as_of=cutoff,
            historical_appointment_facts=[fact.model_copy(update={"received_at": cutoff})
                for fact in approved.historical_appointment_facts if fact.source_key in source_keys],
            historical_relation_facts=[fact.model_copy(update={"received_at": cutoff})
                for fact in approved.historical_relation_facts if fact.source_key in source_keys],
            lineage=[entry for entry in approved.lineage if entry["source_ref"]["source_key"] in source_keys])
    rebuilt = build_pathway(patient_id, bound_facts, envelopes, as_of=cutoff,
                            version=step + 1, previous=None, issues=[],
                            knowledge_snapshot=knowledge_snapshot, build_audit=False, coverage=coverage)
    add_care_steps(rebuilt, knowledge_snapshot)
    rebuilt["patient_name"] = published.get("patient_name")
    rebuilt["source_state"] = {
        "current_keys": sorted(source_keys),
        "received_keys": [item["source_key"] for item in visible_steps],
        "received_count": len(visible_steps),
        "history_completeness": "full",
    }
    current = visible_steps[-1]
    rebuilt["last_update"] = {
        "delivery_id": current.get("delivery_id"),
        "received_at": current.get("received_at"),
        "mode": "source_playback",
        "source_keys": [current["source_key"]],
        "documents": [{"key": current["source_key"], "title": current.get("record_title"),
                       "received_at": current.get("received_at"), "mode": "source_playback"}],
    }
    rebuilt["playback_context"] = {
        "kind": "source_record",
        "status": "reconstructed_from_approved_facts",
        "source_key": current["source_key"],
        "step": step,
        "total": len(steps),
    }
    # 回看时也提供历史版本，只用来确认完成记录的身份（与正式生成一致）。
    reference = [SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
                 for row in history]
    reconstructed_content = _reconstructed_patient_content(patient_id, bound_facts, envelopes, cutoff, reference)
    if reconstructed_content is not None:
        rebuilt["patient_content"] = reconstructed_content
    return rebuilt


def source_playback_id(patient_id: str, published: dict) -> str:
    reference = (published.get("source_state") or {}).get("manifest") or published.get("version") or "current"
    digest = sha256(str(reference).encode("utf-8")).hexdigest()[:16]
    return f"{patient_id}:source-history:{digest}"
