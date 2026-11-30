"""把已批准的事件级患者内容投影成 History 页面可读的数据。

发布快照保存完整的 ``PatientContent`` 以保留证据和审核边界。患者端只
读取这里生成的投影：它保留患者文案、事实编号、来源和时间精度，但不猜
测旧 activity/report 路由。该模块是纯函数，不访问数据库、不调用模型。
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import re
from typing import Any, Iterable

from .models import BoundFact, SourceEnvelope
from .patient_content_models import PatientContent, PatientCopy, PatientEvent
from .patient_events import EVENT_BUILDER_VERSION, build_patient_content_draft
from .patient_visibility import source_only_fact_ids


PATIENT_HISTORY_SCHEMA_VERSION = "patient-history-0.3"

_STATUS_LABELS = {
    "recorded": "Recorded by your care team",
    "planned": "Planned",
    "in_progress": "In progress",
    "completed": "Completed",
    "waiting": "Waiting for an update",
    "active": "Ongoing",
    "conditional": "Only if needed",
    "cancelled": "Cancelled",
    "ended": "Ended",
    "unknown": "Status not recorded",
}

_CLOSURE_EVIDENCE_STATUSES = {"stopped", "cancelled", "completed", "final", "performed"}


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


def _fact_index(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        fact["fact_id"]: fact
        for track in view.get("tracks", [])
        for activity in track.get("activities", [])
        for fact in activity.get("facts", [])
        if fact.get("fact_id")
    }


def _valid_closed_targets(content: PatientContent, view: dict[str, Any]) -> tuple[dict[tuple[str, int], str], dict[str, list[dict[str, Any]]]]:
    """Resolve only current, terminal relations with evidence in the event.

    ``closes-plan`` represents a completed/ended arrangement. ``cancels`` and
    ``replaces`` make the old arrangement invalid, so the patient must not see
    its action as current. All three still require an explicit relation and
    evidence that belongs to the event. Completion closures require a terminal
    fact status; cancellation/replacement relations already encode that source
    transition. Similar dates or titles never close an event.
    """
    fact_index = _fact_index(view)
    closed_targets: dict[tuple[str, int], str] = {}
    valid_by_event: dict[str, list[dict[str, Any]]] = {}
    for event in content.events_by_id.values():
        relation_rows: dict[tuple[str, str, int], dict[str, Any]] = {}
        for relation in event.relations:
            target = content.events_by_id.get(relation.target_event_id)
            relation_key = (relation.kind, relation.target_event_id, relation.target_event_revision)
            if relation.kind not in {"closes-plan", "cancels", "replaces"}:
                row = relation_rows.setdefault(relation_key, relation.model_dump(mode="json"))
                row["evidence_fact_ids"] = sorted(set(row.get("evidence_fact_ids", [])) | set(relation.evidence_fact_ids))
                continue
            evidence_ids = set(relation.evidence_fact_ids)
            if (not target or target.event_revision != relation.target_event_revision
                    or not evidence_ids or not evidence_ids.issubset(set(event.fact_ids))):
                continue
            target_activity_types = {
                fact_index[fact_id].get("activity_type")
                for fact_id in target.fact_ids if fact_id in fact_index
            }
            valid_evidence_ids = {
                fact_id for fact_id in evidence_ids
                if fact_id in fact_index
                and (relation.kind in {"cancels", "replaces"}
                     or fact_index[fact_id].get("status") in _CLOSURE_EVIDENCE_STATUSES)
                and not fact_index[fact_id].get("is_negated", False)
                and not fact_index[fact_id].get("is_historical", False)
                and fact_index[fact_id].get("activity_type") in target_activity_types
            }
            if not valid_evidence_ids:
                continue
            row = relation_rows.setdefault(relation_key, relation.model_dump(mode="json"))
            row["evidence_fact_ids"] = sorted(set(row.get("evidence_fact_ids", [])) | valid_evidence_ids)
            target_status = "cancelled" if relation.kind in {"cancels", "replaces"} else "ended"
            closed_targets[(relation.target_event_id, relation.target_event_revision)] = target_status
        valid_by_event[event.event_id] = list(relation_rows.values())

    # One appointment can be represented by a structured booking and a
    # telephone note. Once an explicit completion/cancellation closes the
    # structured event, propagate that status only through the explicit
    # same-arrangement relation and only to events that contain appointment
    # facts. Symptoms and other facts in the telephone note stay untouched.
    appointment_events = {
        (event.event_id, event.event_revision)
        for event in content.events_by_id.values()
        if any(fact_index.get(fact_id, {}).get("fact_type") == "appointment"
               for fact_id in event.fact_ids)
    }
    same_arrangement: dict[tuple[str, int], set[tuple[str, int]]] = defaultdict(set)
    for event in content.events_by_id.values():
        event_key = (event.event_id, event.event_revision)
        if event_key not in appointment_events:
            continue
        for relation in event.relations:
            if relation.kind != "corroborates-same-arrangement":
                continue
            target_key = (relation.target_event_id, relation.target_event_revision)
            if target_key in appointment_events:
                same_arrangement[event_key].add(target_key)
                same_arrangement[target_key].add(event_key)
    frontier = list(closed_targets)
    while frontier:
        current = frontier.pop()
        for related in same_arrangement.get(current, set()):
            if related not in closed_targets:
                closed_targets[related] = closed_targets[current]
                frontier.append(related)
    return closed_targets, valid_by_event


def _copy_items(items: list[Any]) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in items
            if item.visibility != "source_only"]


def _visible_copy_items(items: list[Any], hidden_ids: set[str]) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in items
            if item.visibility != "source_only" and not (set(item.fact_ids) & hidden_ids)]


def _patient_missing_fields(items: list[Any], hidden_ids: set[str]) -> list[dict[str, Any]]:
    """Keep reviewed explanations, not internal slot-state identifiers."""
    visible = []
    for item in items:
        reason = item.reason.strip()
        if (item.visibility == "source_only"
                or set(item.fact_ids) & hidden_ids
                or re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", reason)):
            continue
        visible.append(item.model_dump(mode="json"))
    return visible


def _visible_title(event: PatientEvent, visible_ids: list[str], fact_index: dict[str, dict[str, Any]],
                   fallback: str, lead_fact_ids: Iterable[str] = ()) -> str:
    """Choose a card title when part of the event is hidden from the patient.

    The reviewed title stays when it names a visible fact, so a hidden fact is
    never exposed. Otherwise the title follows the facts behind the summary
    the card shows first, so title and summary describe the same thing. Only
    then does the first visible fact name the card.
    """
    visible = set(visible_ids)
    names = {
        str(name).strip().casefold()
        for fact_id in visible_ids
        for name in (fact_index.get(fact_id, {}).get("patient_title"),
                     fact_index.get(fact_id, {}).get("activity_name"))
        if name
    }
    if fallback and fallback.strip().casefold() in names:
        return fallback.strip()
    ordered = [fact_id for fact_id in dict.fromkeys(lead_fact_ids) if fact_id in visible]
    ordered += [fact_id for fact_id in visible_ids if fact_id not in ordered]
    for fact_id in ordered:
        fact = fact_index.get(fact_id, {})
        title = fact.get("patient_title") or fact.get("activity_name") or fact.get("patient_text")
        if title:
            return str(title).strip()
    labels = {
        "contact": "Contact with your care team",
        "encounter": "Care visit",
        "appointment": "Appointment information",
        "assessment": "Clinical assessment",
        "diagnosis": "Health information",
        "test": "Test information",
        "result": "Test result",
        "medication": "Medicine information",
        "procedure": "Procedure information",
        "care": "Care information",
        "discharge": "Discharge information",
        "follow_up": "Follow-up information",
        "message": "Message from your care team",
    }
    return labels.get(event.kind, fallback or "Care record")


def _merge_copy_items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()
    for row in rows:
        label = row.get("text") or row.get("reason") or row.get("field") or ""
        key = (str(label), tuple(sorted(row.get("fact_ids") or [])))
        if not key[0] or key in seen:
            continue
        seen.add(key)
        merged.append(row)
    return merged


def _collapse_same_arrangement_events(events: list[dict[str, Any]],
                                      fact_index: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Show one patient card for linked versions of a booking and its fulfillment."""
    by_id = {event["event_id"]: event for event in events}
    parent = {event_id: event_id for event_id in by_id}

    def find(event_id: str) -> str:
        while parent[event_id] != event_id:
            parent[event_id] = parent[parent[event_id]]
            event_id = parent[event_id]
        return event_id

    def union(left: str, right: str) -> None:
        left, right = find(left), find(right)
        if left != right:
            parent[right] = left

    for event in events:
        for relation in event.get("relations", []):
            target_id = relation.get("target_event_id")
            target = by_id.get(target_id)
            if relation.get("kind") == "corroborates-same-arrangement" and target:
                union(event["event_id"], relation["target_event_id"])
            elif relation.get("kind") == "fulfills" and target:
                evidence_ids = set(relation.get("evidence_fact_ids", []))
                evidence = [fact_index.get(fact_id) for fact_id in evidence_ids]
                if (event.get("kind") != "appointment" and target.get("kind") == "appointment"
                        and event.get("status") == "completed"
                        and target.get("status") in {"ended", "completed"}
                        and evidence_ids and all(
                            fact and fact.get("status") in _CLOSURE_EVIDENCE_STATUSES
                            and not fact.get("is_negated") and not fact.get("is_historical")
                            for fact in evidence
                        )):
                    union(event["event_id"], target_id)

    components: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        components[find(event["event_id"])].append(event)
    if all(len(rows) == 1 for rows in components.values()):
        return events

    status_rank = {"completed": 5, "ended": 4, "in_progress": 3, "planned": 2,
                   "waiting": 2, "active": 1, "recorded": 1, "unknown": 0, "cancelled": 0}
    result: list[dict[str, Any]] = []
    for rows in components.values():
        if len(rows) == 1:
            result.append(rows[0])
            continue
        primary = max(rows, key=lambda row: (
            status_rank.get(row.get("status"), 0),
            1 if re.search(r"completed|collected|performed", row.get("title", ""), re.I) else 0,
            len(row.get("claims", [])) + len(row.get("actions", [])) + len(row.get("detail_sections", [])),
            row.get("event_id", ""),
        ))
        merged = deepcopy(primary)
        merged["fact_ids"] = list(dict.fromkeys(fact_id for row in rows for fact_id in row.get("fact_ids", [])))
        merged["source_keys"] = list(dict.fromkeys(source for row in rows for source in row.get("source_keys", [])))
        for field in ("claims", "actions", "historical_plan_details", "waiting", "changes", "detail_sections", "missing_fields"):
            merged[field] = _merge_copy_items([item for row in rows for item in row.get(field, [])])
        relation_rows = [relation for row in rows for relation in row.get("relations", [])]
        merged["relations"] = [relation for relation in relation_rows
                               if relation.get("kind") != "corroborates-same-arrangement"
                               and relation.get("target_event_id") not in {row["event_id"] for row in rows}]
        result.append(merged)
    return result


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
    fact_index = _fact_index(view)
    hidden_ids = source_only_fact_ids(fact_index.values(), content.fact_uses)
    closed_targets, valid_relations_by_event = _valid_closed_targets(content, view)
    for event in sorted(content.events_by_id.values(), key=_event_sort_key):
        copy: PatientCopy = content.copy_by_event_id[event.event_id]
        visible_ids = [fact_id for fact_id in event.fact_ids if fact_id not in hidden_ids]
        if not visible_ids:
            continue
        hidden_in_event = bool(set(event.fact_ids) & hidden_ids)
        closure_status = closed_targets.get((event.event_id, event.event_revision))
        completed_appointment = (event.kind == "appointment"
                                 and event.clinical_status in {"completed", "ended", "cancelled"})
        closed = closure_status is not None or completed_appointment
        status = closure_status or event.clinical_status
        actions = [] if closed else _visible_copy_items(copy.actions, hidden_ids)
        waiting = [] if closed else _visible_copy_items(copy.waiting, hidden_ids)
        summary = (copy.summary.model_dump(mode="json") if copy.summary
                   and copy.summary.visibility != "source_only"
                   and not (set(copy.summary.fact_ids) & hidden_ids) else None)
        claims = ([] if summary or copy.wording_edited
                  else _visible_copy_items(copy.claims, hidden_ids))
        historical_plan_details = (_visible_copy_items([*copy.actions, *copy.waiting], hidden_ids)
                                   if closed else [])
        changes = _visible_copy_items(copy.changes, hidden_ids)
        details = _visible_copy_items(copy.detail_sections, hidden_ids)
        missing_fields = _patient_missing_fields(copy.missing_fields, hidden_ids)
        if not any((claims, summary, actions, waiting, historical_plan_details, changes, details, missing_fields)):
            continue
        safe_relations = []
        for relation in valid_relations_by_event[event.event_id]:
            evidence_ids = [fact_id for fact_id in relation.get("evidence_fact_ids", [])
                            if fact_id not in hidden_ids]
            if relation.get("evidence_fact_ids") and not evidence_ids:
                continue
            safe_relations.append({**relation, "evidence_fact_ids": evidence_ids})
        safe_event = event.model_copy(update={"fact_ids": visible_ids})
        source_keys = list(dict.fromkeys(
            fact_index[fact_id].get("source_key") for fact_id in visible_ids
            if fact_id in fact_index and fact_index[fact_id].get("source_key")))
        events.append({
            "event_id": event.event_id,
            "event_revision": event.event_revision,
            "kind": event.kind,
            "status": status,
            "status_label": _STATUS_LABELS.get(status, "Status not recorded"),
            "title": (_visible_title(event, visible_ids, fact_index, copy.title,
                                     [fact_id for item in ([summary] if summary else claims)
                                      for fact_id in item.get("fact_ids", [])])
                      if hidden_in_event else copy.title or "Care record"),
            "occurred_time": event.occurred_time.model_dump(mode="json"),
            "planned_time": event.planned_time.model_dump(mode="json"),
            "recorded_at": event.recorded_at,
            # A reviewed summary is the single patient-facing account of this
            # event. Keep the generated claims in the approved snapshot, but do
            # not publish a second narrative that may disagree with the edit.
            "claims": claims,
            "summary": summary,
            "wording_edited": copy.wording_edited,
            "actions": actions,
            "historical_plan_details": historical_plan_details,
            "waiting": waiting,
            "changes": changes,
            "detail_sections": details,
            "missing_fields": missing_fields,
            "source_keys": source_keys,
            "relations": safe_relations,
            "fact_ids": visible_ids,
            "legacy_detail_route": _activity_route(view, safe_event),
        })
    events = _collapse_same_arrangement_events(events, fact_index)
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


def refresh_published_fulfillment_relations(view: dict[str, Any], sources) -> dict[str, Any] | None:
    """Rebuild only explicit fulfillment links for an older approved event graph."""
    raw = view.get("patient_content") if isinstance(view, dict) else None
    if not isinstance(raw, dict):
        return None
    try:
        content = PatientContent.model_validate(raw)
        old_version = content.generation_versions.get("event_builder", "")
        prefix = "patient-events-"
        old_numbers = tuple(int(value) for value in old_version.removeprefix(prefix).split("."))
        current_numbers = tuple(int(value) for value in EVENT_BUILDER_VERSION.removeprefix(prefix).split("."))
        if old_version == EVENT_BUILDER_VERSION or not old_version.startswith(prefix) or old_numbers >= current_numbers:
            return None

        facts = [BoundFact.model_validate(fact)
                 for track in view.get("tracks", [])
                 for activity in track.get("activities", [])
                 for fact in activity.get("facts", [])]
        source_envelopes = [source if isinstance(source, SourceEnvelope) else SourceEnvelope.model_validate(
            {key: source[key] for key in SourceEnvelope.model_fields if key in source})
            for source in sources]
        source_by_key = {source.key: source for source in source_envelopes}
        if len(source_by_key) != len(source_envelopes):
            return None
        for fact in facts:
            source = source_by_key.get(fact.source_key)
            if (not source or source.revisionId != fact.source_revision
                    or source.identity.token() != fact.source_identity):
                return None
        rebuilt = build_patient_content_draft(view.get("patient_id", content.patient_id), facts,
                                              source_envelopes, cutoff=content.cutoff)
    except (KeyError, TypeError, ValueError):
        return None

    if set(rebuilt.events_by_id) != set(content.events_by_id):
        return None
    known_relation_keys = {
        (event.event_id, relation.kind, relation.target_event_id, relation.target_event_revision)
        for event in content.events_by_id.values() for relation in event.relations
    }
    for event_id, refreshed_event in rebuilt.events_by_id.items():
        existing_event = content.events_by_id[event_id]
        if (existing_event.kind != refreshed_event.kind
                or existing_event.fact_ids != refreshed_event.fact_ids
                or existing_event.source_refs != refreshed_event.source_refs
                or existing_event.event_revision != refreshed_event.event_revision):
            return None
        for relation in refreshed_event.relations:
            relation_key = (event_id, relation.kind, relation.target_event_id, relation.target_event_revision)
            if relation.kind != "fulfills" or relation_key in known_relation_keys:
                continue
            if (relation.target_event_id not in content.events_by_id
                    or relation.target_event_revision != content.events_by_id[relation.target_event_id].event_revision
                    or not relation.evidence_fact_ids
                    or not set(relation.evidence_fact_ids).issubset(existing_event.fact_ids)):
                continue
            existing_event.relations.append(relation.model_copy(deep=True))
            known_relation_keys.add(relation_key)

    content.generation_versions["event_builder"] = EVENT_BUILDER_VERSION
    refreshed_view = deepcopy(view)
    refreshed_view["patient_content"] = content.model_dump(mode="json")
    return refreshed_view
