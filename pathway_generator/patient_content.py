"""把已批准的事件级患者内容投影成 History 页面可读的数据。

发布快照保存完整的 ``PatientContent`` 以保留证据和审核边界。患者端只
读取这里生成的投影：它保留患者文案、事实编号、来源和时间精度，但不猜
测旧 activity/report 路由。该模块是纯函数，不访问数据库、不调用模型。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from .patient_content_models import PatientContent, PatientCopy, PatientEvent


PATIENT_HISTORY_SCHEMA_VERSION = "patient-history-0.1"

_STATUS_LABELS = {
    "recorded": "Recorded by your care team",
    "planned": "Planned",
    "in_progress": "In progress",
    "completed": "Completed",
    "waiting": "Waiting for an update",
    "active": "Ongoing",
    "conditional": "Only if needed",
    "cancelled": "Cancelled",
    "unknown": "Status not recorded",
}


def _activity_route(view: dict[str, Any], event: PatientEvent) -> dict[str, str] | None:
    """Return an old detail route only for one exact activity match."""
    expected = set(event.fact_ids)
    if not expected:
        return None
    matches: list[str] = []
    for track in view.get("tracks", []):
        for activity in track.get("activities", []):
            fact_ids = {fact.get("fact_id") for fact in activity.get("facts", []) if fact.get("fact_id")}
            if expected.issubset(fact_ids):
                activity_id = activity.get("id")
                if activity_id:
                    matches.append(activity_id)
    if len(set(matches)) != 1:
        return None
    return {"type": "activity", "activityId": matches[0]}


def _source_keys(event: PatientEvent) -> list[str]:
    return list(dict.fromkeys(source.source_key for source in event.source_refs))


def _copy_items(items: list[Any]) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in items]


def _event_sort_key(event: PatientEvent) -> tuple[int, str, str]:
    time = event.occurred_time.value or event.planned_time.value
    # ISO dates and instants sort lexically. Unknown times remain at the end;
    # no date is invented for records that only contain a source timestamp.
    return (0 if time else 1, time or "", event.event_id)


def build_patient_history_projection(view: dict[str, Any]) -> dict[str, Any] | None:
    """Build a safe History projection from an approved published snapshot.

    Malformed or non-approved content returns ``None`` so callers can use the
    legacy History renderer. A partial event-level projection would be more
    confusing than an explicit compatibility fallback.
    """
    raw = view.get("patient_content") if isinstance(view, dict) else None
    if not isinstance(raw, dict):
        return None
    try:
        content = PatientContent.model_validate(raw)
    except (TypeError, ValueError):
        return None
    if not content.events_by_id or set(content.events_by_id) != set(content.copy_by_event_id):
        return None
    statuses = {copy.copy_status for copy in content.copy_by_event_id.values()}
    if statuses != {"approved"}:
        playback_reconstruction = (
            (view.get("playback_context") or {}).get("kind") == "source_record"
            and (view.get("playback_context") or {}).get("status") == "reconstructed_from_approved_facts"
            and content.generation_versions.get("source_playback") == "source-playback-1"
            and statuses == {"draft"}
        )
        if not playback_reconstruction:
            return None

    events: list[dict[str, Any]] = []
    for event in sorted(content.events_by_id.values(), key=_event_sort_key):
        copy: PatientCopy = content.copy_by_event_id[event.event_id]
        events.append({
            "event_id": event.event_id,
            "event_revision": event.event_revision,
            "kind": event.kind,
            "status": event.clinical_status,
            "status_label": _STATUS_LABELS.get(event.clinical_status, "Status not recorded"),
            "title": copy.title or "Care record",
            "occurred_time": event.occurred_time.model_dump(mode="json"),
            "planned_time": event.planned_time.model_dump(mode="json"),
            "recorded_at": event.recorded_at,
            "claims": _copy_items(copy.claims),
            "actions": _copy_items(copy.actions),
            "waiting": _copy_items(copy.waiting),
            "changes": _copy_items(copy.changes),
            "detail_sections": _copy_items(copy.detail_sections),
            "missing_fields": [item.model_dump(mode="json") for item in copy.missing_fields],
            "source_keys": _source_keys(event),
            "relations": [relation.model_dump(mode="json") for relation in event.relations],
            "fact_ids": list(event.fact_ids),
            "legacy_detail_route": _activity_route(view, event),
        })
    return {
        "schema_version": PATIENT_HISTORY_SCHEMA_VERSION,
        "patient_id": content.patient_id,
        "cutoff": content.cutoff,
        "events": events,
    }


def detached_patient_history_projection(view: dict[str, Any]) -> dict[str, Any] | None:
    """Return a detached projection so rendering cannot mutate a snapshot."""
    projection = build_patient_history_projection(deepcopy(view))
    return deepcopy(projection) if projection is not None else None
