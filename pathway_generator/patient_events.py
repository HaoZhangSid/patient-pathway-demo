"""从已确认事实构建候选患者事件。

R2 的构建器是纯函数：不调用模型、不访问数据库、不写发布状态。它只
组织已有事实和证据，供后续事件表达任务和医护审核使用。跨来源归并在
证据不足时保持分开，不能用标题、同日、care_track 或数组位置创造身份。
"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import json
import re
from datetime import datetime
from typing import Iterable, Mapping

from .models import BoundFact, SourceEnvelope
from .patient_content_models import (
    EventRelation, FactUse, PatientContent, PatientEvent, SourceRef, TimeValue,
)


PATIENT_CONTENT_SCHEMA_VERSION = "patient-content-0.1"
EVENT_BUILDER_VERSION = "patient-events-0.1"

_PENDING = {"ordered", "planned", "booked", "conditional", "active"}
_ACTUAL = {"performed", "final", "completed"}
_RELATION_KINDS = {"arranges", "fulfills", "produces_report", "reviews_report",
                   "explains_report", "replaces", "cancels", "closes-plan", "part_of"}


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _source_ref(fact: BoundFact) -> SourceRef:
    system_id, source_patient_id, record_id = fact.source_identity
    return SourceRef(source_key=fact.source_key, system_id=system_id,
                     source_patient_id=source_patient_id, record_id=record_id,
                     source_revision=fact.source_revision)


def _identity_anchor(fact: BoundFact) -> tuple[str, str]:
    """Return an identity anchor without using disease names or display labels."""
    if fact.explicit_id:
        return "explicit", fact.explicit_id
    if fact.encounter_id:
        return "encounter", fact.encounter_id
    return "source", f"{fact.source_key}@{fact.source_revision}"


def _event_id(patient_id: str, facts: list[BoundFact]) -> str:
    anchors = [_identity_anchor(fact) for fact in facts]
    # Pydantic returns dictionaries here; deduplicate by their canonical JSON
    # representation so the event identity is deterministic and hashable.
    source_ref_json = {_canonical(_source_ref(fact).model_dump(mode="json")) for fact in facts}
    source_refs = [json.loads(value) for value in sorted(source_ref_json)]
    token = _canonical([patient_id, source_refs, sorted(anchors)])
    return "event-" + sha256(token.encode("utf-8")).hexdigest()[:24]


def _time(value: str | None, fact_ids: Iterable[str]) -> TimeValue:
    if not value:
        return TimeValue(evidence_fact_ids=list(dict.fromkeys(fact_ids)))
    if "T" in value:
        precision = "instant"
        try:
            timezone = datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo
            zone_text = str(timezone) if timezone else None
        except ValueError:
            zone_text = None
    elif re.fullmatch(r"\d{4}-\d{2}", value):
        precision, zone_text = "month", None
    elif re.fullmatch(r"\d{4}", value):
        precision, zone_text = "year", None
    else:
        precision, zone_text = "date", None
    return TimeValue(value=value, precision=precision, timezone=zone_text,
                     evidence_fact_ids=list(dict.fromkeys(fact_ids)))


def _first_time(facts: list[BoundFact], field: str) -> tuple[str | None, list[str]]:
    values = [(getattr(fact, field), fact.fact_id) for fact in facts if getattr(fact, field)]
    if not values:
        return None, []
    values.sort(key=lambda pair: (pair[0], pair[1]))
    value = values[0][0]
    return value, [fact_id for candidate, fact_id in values if candidate == value]


def _kind(facts: list[BoundFact]) -> str:
    types = {fact.fact_type for fact in facts}
    activity_types = {fact.activity_type for fact in facts}
    # A formal appointment remains an appointment even though the internal
    # activity family is `contact`. A communication without an appointment is
    # a contact event. This keeps a phone call from becoming the appointment
    # it arranged.
    if "appointment" in types:
        return "appointment"
    if "communication" in types or "contact" in activity_types:
        return "contact"
    if "result" in types:
        return "result"
    if "procedure" in types:
        return "procedure"
    if "appointment" in types:
        return "appointment"
    if "diagnosis" in types or "symptom" in types:
        return "assessment"
    if "medication" in activity_types or types & {"administration", "dispensing"}:
        return "medication"
    if "care_transition" in types:
        return "care"
    if "instruction" in types or "order" in types or "work_plan" in types:
        return "care"
    return "other"


def _status(facts: list[BoundFact], kind: str) -> str:
    statuses = {fact.status for fact in facts if not fact.is_negated}
    # Terminal status wins. In particular, a cancelled contact must not be
    # rendered as a generic recorded contact just because its kind is contact.
    if statuses & {"cancelled"}:
        return "cancelled"
    if kind in {"contact", "encounter", "assessment", "message"} and statuses:
        return "recorded"
    if statuses & _ACTUAL:
        return "completed"
    if statuses & {"ordered", "planned", "booked"}:
        return "planned"
    if statuses & {"conditional"}:
        return "conditional"
    if statuses & {"active"}:
        return "active"
    return "unknown"


def _uses(fact: BoundFact, event_id: str, event_kind: str) -> FactUse:
    uses: list[str] = []
    if fact.fact_type in {"symptom", "diagnosis"} and event_kind in {"contact", "encounter", "assessment", "appointment"}:
        uses.append("event_reason")
    elif fact.fact_type == "context" or (
        fact.activity_type == "background"
        and fact.phase == "ongoing"
        and fact.fact_type not in {"symptom", "diagnosis"}
    ):
        uses.append("source_only")
    elif fact.fact_type in {"result", "outcome", "procedure", "administration", "dispensing", "care_transition"}:
        uses.append("outcome")
    else:
        uses.append("detail")
    if fact.patient_action:
        uses.append("action")
    if fact.status in _PENDING and fact.responsible_party != "patient":
        uses.append("waiting")
    if fact.fact_type in {"instruction", "order", "work_plan"} and fact.patient_action:
        uses.append("action")
    return FactUse(fact_id=fact.fact_id, event_id=event_id,
                   uses=list(dict.fromkeys(uses)),
                   reason="Derived from the recorded fact type, status and responsibility; no clinical conclusion was added.",
                   evidence_fact_ids=[fact.fact_id])


def _event_groups(facts: Iterable[BoundFact]) -> list[list[BoundFact]]:
    # First keep each source revision isolated. Within one source, an
    # unanchored fact can join a single explicit event, but cannot be guessed
    # across multiple explicit events. This handles a common record shape in
    # which the appointment has an ID while its reason and preparation lines do
    # not repeat that ID.
    source_groups: dict[tuple, list[BoundFact]] = defaultdict(list)
    for fact in facts:
        source_groups[(fact.source_key, fact.source_revision, fact.source_identity)].append(fact)

    groups: list[list[BoundFact]] = []
    for source_key, rows in sorted(source_groups.items(), key=lambda item: item[0]):
        explicit: dict[str, list[BoundFact]] = defaultdict(list)
        encounter_only: dict[str, list[BoundFact]] = defaultdict(list)
        source_only: list[BoundFact] = []
        for fact in rows:
            if fact.explicit_id:
                explicit[fact.explicit_id].append(fact)
            elif fact.encounter_id:
                encounter_only[fact.encounter_id].append(fact)
            else:
                source_only.append(fact)

        candidate_groups: list[list[BoundFact]] = [values for _, values in sorted(explicit.items())]
        # Encounter-only facts may belong to one explicit event when the same
        # encounter is evidence for exactly one such event. If the encounter
        # spans multiple explicit objects, keep it separate rather than guess.
        for encounter_id, values in sorted(encounter_only.items()):
            candidates = [group for group in candidate_groups
                          if any(fact.encounter_id == encounter_id for fact in group)]
            if len(candidates) == 1:
                candidates[0].extend(values)
            else:
                candidate_groups.append(values)
        if source_only:
            if len(candidate_groups) == 1:
                candidate_groups[0].extend(source_only)
            else:
                candidate_groups.append(source_only)
        groups.extend(sorted((sorted(values, key=lambda fact: fact.fact_id)
                              for values in candidate_groups),
                             key=lambda values: tuple(_identity_anchor(values[0]))))
    return groups


def _source_event_index(events: list[PatientEvent], facts_by_event: Mapping[str, list[BoundFact]]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = defaultdict(list)
    for event in events:
        for source in event.source_refs:
            index[source.source_key].append(event.event_id)
    return index


def _attach_link_candidates(events: list[PatientEvent], facts_by_event: Mapping[str, list[BoundFact]],
                            sources: Mapping[str, SourceEnvelope]) -> None:
    """Attach only uniquely resolvable, explicitly typed source-link relations."""
    source_events = _source_event_index(events, facts_by_event)
    by_event = {event.event_id: event for event in events}
    for event in events:
        for fact in facts_by_event[event.event_id]:
            links = list(fact.source_links) + list((sources.get(fact.source_key).links if sources.get(fact.source_key) else []))
            for link in links:
                relation = link.get("relation")
                target_key = link.get("recordKey") or link.get("sourceKey") or link.get("targetKey")
                if relation not in _RELATION_KINDS or not target_key:
                    continue
                targets = [event_id for event_id in source_events.get(target_key, []) if event_id != event.event_id]
                if len(targets) != 1:
                    event.validation_issues.append("An explicit source link could not identify one target event; the relation was not applied.")
                    continue
                relation_value = EventRelation(kind=relation, target_event_id=targets[0], target_event_revision=by_event[targets[0]].event_revision,
                                               evidence_fact_ids=[fact.fact_id])
                if relation_value not in event.relations:
                    event.relations.append(relation_value)


def build_patient_content_draft(patient_id: str, facts: Iterable[BoundFact],
                                sources: Iterable[SourceEnvelope] = (), *, cutoff: str | None = None) -> PatientContent:
    """Build an unapproved, source-bound PatientContent candidate."""
    rows = list(facts)
    source_map = {source.key: source for source in sources}
    events: list[PatientEvent] = []
    facts_by_event: dict[str, list[BoundFact]] = {}
    groups = _event_groups(rows)
    for group in groups:
        event_id = _event_id(patient_id, group)
        facts_by_event[event_id] = group
        kind = _kind(group)
        occurred, occurred_ids = _first_time(group, "occurred_at")
        planned, planned_ids = _first_time(group, "scheduled_start")
        clinical, clinical_ids = _first_time(group, "clinical_time")
        if occurred is None:
            occurred, occurred_ids = clinical, clinical_ids
        planned_ids = planned_ids or []
        source_ref_json = {_canonical(_source_ref(fact).model_dump(mode="json")) for fact in group}
        source_refs = [SourceRef.model_validate(json.loads(value)) for value in sorted(source_ref_json)]
        responsibilities = sorted({fact.responsible_party for fact in group
                                    if fact.responsible_party != "unknown"})
        care_context_refs = sorted({fact.episode_id for fact in group if fact.episode_id})
        issues: list[str] = []
        encounter_ids = {fact.encounter_id for fact in group if fact.encounter_id}
        explicit_ids = {fact.explicit_id for fact in group if fact.explicit_id}
        if encounter_ids and not explicit_ids:
            ambiguous = any(
                other is not group
                and any(fact.explicit_id and fact.encounter_id in encounter_ids for fact in other)
                for other in groups
            )
            if ambiguous:
                issues.append("Encounter-only facts could not be assigned to one explicit event.")
        scheduled_values = sorted({fact.scheduled_start for fact in group if fact.scheduled_start})
        if len(scheduled_values) > 1 and not any(fact.explicit_id for fact in group):
            issues.append("More than one planned time is present without an explicit appointment identity.")
        events.append(PatientEvent(
            event_id=event_id, kind=kind, source_refs=source_refs,
            fact_ids=[fact.fact_id for fact in group],
            occurred_time=_time(occurred, occurred_ids),
            planned_time=_time(planned, planned_ids),
            recorded_at=min((fact.authored_at for fact in group), default=None),
            received_at=min((fact.received_at for fact in group), default=None),
            clinical_status=_status(group, kind), responsibilities=responsibilities,
            care_context_refs=care_context_refs, validation_issues=issues,
        ))
    _attach_link_candidates(events, facts_by_event, source_map)
    fact_uses = [_uses(fact, event.event_id, event.kind)
                 for event in events for fact in facts_by_event[event.event_id]]
    return PatientContent(
        schema_version=PATIENT_CONTENT_SCHEMA_VERSION, patient_id=patient_id,
        cutoff=cutoff, events_by_id={event.event_id: event for event in events},
        fact_uses=fact_uses,
        generation_versions={"event_builder": EVENT_BUILDER_VERSION},
    )
