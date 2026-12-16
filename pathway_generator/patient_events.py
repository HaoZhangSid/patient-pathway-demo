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
from datetime import datetime, timezone
from typing import Iterable, Mapping

from .models import BoundFact, SourceEnvelope
from .patient_content_models import (
    EventRelation, FactUse, PatientContent, PatientEvent, SourceRef, TimeValue,
)


PATIENT_CONTENT_SCHEMA_VERSION = "patient-content-0.5"
EVENT_BUILDER_VERSION = "patient-events-0.10"

_PENDING = {"ordered", "planned", "booked", "conditional", "active"}
_ACTUAL = {"performed", "final", "completed"}
_CLOSURE_EVIDENCE_STATUSES = {"stopped", "cancelled", "completed", "final", "performed"}
_RELATION_KINDS = {"arranges", "fulfills", "produces_report", "reviews_report",
                   "explains_report", "replaces", "cancels", "closes-plan",
                   "part_of", "corroborates-same-arrangement"}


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


def _source_paragraph(source: SourceEnvelope | None, quote: str) -> tuple[int, int] | None:
    """Return one exact source paragraph only when the quote occurs once."""
    content = source.sourcePayload.get("content") if source else None
    if not isinstance(content, str) or not content or not quote or "\n" in quote:
        return None
    start = content.find(quote)
    if start < 0 or content.find(quote, start + len(quote)) >= 0:
        return None
    end = start + len(quote)
    paragraph_start = content.rfind("\n", 0, start) + 1
    paragraph_end = content.find("\n", end)
    if paragraph_end < 0:
        paragraph_end = len(content)
    return paragraph_start, paragraph_end


def _fact_source_paragraphs(fact: BoundFact, sources: Mapping[str, SourceEnvelope]) -> frozenset[tuple[int, int]] | None:
    source = sources.get(fact.source_key)
    if (not source or source.revisionId != fact.source_revision
            or source.identity.token() != fact.source_identity):
        return None
    spans = {_source_paragraph(source, quote) for quote in dict.fromkeys(fact.evidence_quotes)}
    if not spans or None in spans:
        return None
    return frozenset(spans)


def _requires_appointment_identity(fact: BoundFact) -> bool:
    if fact.fact_type == "appointment" or fact.patient_use is not None:
        return True
    # 带到达时间或预约时间的说明（如“09:50 到达”）属于该次预约本身。
    if fact.arrival_time or (fact.fact_type == "instruction" and fact.scheduled_start):
        return True
    scope = fact.instruction_scope
    if scope and (scope.kind in {"event", "time_window"} or scope.reference_id):
        return True
    activity_name = " ".join(fact.activity_name.casefold().replace("_", " ").split())
    return any(term in activity_name for term in ("appointment", "booking", "arrival", "preparation"))


def _is_arrangement_source(source: SourceEnvelope | None) -> bool:
    """A structured booking record, as opposed to a clinical note that mentions a booking."""
    return bool(source) and (source.sourcePayload or {}).get("recordType") == "HospitalArrangement"


def _is_message_source(source: SourceEnvelope | None) -> bool:
    """A message or letter to the patient that restates care already arranged elsewhere."""
    if not source or _is_arrangement_source(source):
        return False
    heading = (source.sourcePayload or {}).get("documentType") or ""
    return bool(re.search(r"\b(?:message|letter)\b", str(heading), re.I))


def _is_assessment_source(source: SourceEnvelope | None) -> bool:
    """医生或护士当面诊察的记录（文档类型写明 assessment / examination / consultation）。"""
    if not source or _is_arrangement_source(source):
        return False
    heading = (source.sourcePayload or {}).get("documentType") or ""
    return bool(re.search(r"\b(?:assessment|examination|consultation)\b", str(heading), re.I))


def _preparation_appointment_matches(fact: BoundFact, group: list[BoundFact]) -> bool:
    """Match an encounter-scoped preparation clause to one named appointment."""
    appointments = [item for item in group if item.fact_type == "appointment"]
    if len(appointments) != 1 or fact.fact_type != "instruction":
        return False
    appointment = appointments[0]
    scope = fact.instruction_scope
    stage = scope.stage if scope else None
    instruction_text = " ".join((fact.activity_name, fact.text, stage or "")).casefold()
    appointment_name = appointment.activity_name.casefold()
    words = [word for word in re.findall(r"[a-z]+", appointment_name)
             if len(word) >= 4 and word not in {"your", "with", "care", "visit", "booked"}]
    return bool(words) and all(word in instruction_text for word in words)


def _event_id(patient_id: str, facts: list[BoundFact],
              sources: Mapping[str, SourceEnvelope]) -> str:
    anchors = [_identity_anchor(fact) for fact in facts]
    # A source paragraph can distinguish two unnumbered appointments in one
    # encounter. Keep that internal identity separate from a hospital ID.
    source_anchors = {
        _canonical([fact.source_key, fact.source_revision, fact.fact_id,
                    sorted(_fact_source_paragraphs(fact, sources))])
        for fact in facts if fact.fact_type == "appointment" and not fact.explicit_id
        and _fact_source_paragraphs(fact, sources) is not None
    }
    source_anchors.update(
        _canonical([fact.source_key, fact.source_revision, "unanchored-appointment", fact.fact_id])
        for fact in facts if fact.fact_type == "appointment" and not fact.explicit_id
        and _fact_source_paragraphs(fact, sources) is None
    )
    anchors.extend(("source-quote", value) for value in sorted(source_anchors))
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
    # 按字符串排序时只写日期的 “2026-02-04” 总排在同一天的 “2026-02-04T09:20” 之前；
    # 同一天另有事实记下了具体时刻时用那个时刻，不因为另一条只写日期就丢掉记录里的时间。
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        same_day = [candidate for candidate, _ in values if candidate.startswith(value + "T")]
        if same_day:
            value = same_day[0]
    return value, [fact_id for candidate, fact_id in values if candidate == value]


def _same_day_instant(group: list[BoundFact], occurred: str | None,
                      occurred_ids: list[str]) -> tuple[str | None, list[str]]:
    """发生时间只写到日期时，用给出这个日期的事实在同一天记录的具体时刻（如就诊开始时间）。

    时刻只取同一批事实自己的临床时间，不借用别的记录；不在同一天就保持只有日期。
    """
    if not occurred or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", occurred):
        return occurred, occurred_ids
    ids = set(occurred_ids)
    same_day, same_day_ids = _first_time(
        [fact for fact in group if fact.fact_id in ids
         and (fact.clinical_time or "").startswith(occurred + "T")], "clinical_time")
    return (same_day, same_day_ids) if same_day else (occurred, occurred_ids)


def _instant_key(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if parsed.tzinfo is None:
        return parsed.isoformat()
    return parsed.astimezone(timezone.utc).isoformat()


def _scheduled_times_conflict(values: Iterable[str]) -> bool:
    values = sorted(set(values))
    if len({_instant_key(value) for value in values if "T" in value}) > 1:
        return True

    exact_values = [value for value in values if "T" in value]
    coarse_values = [value for value in values if "T" not in value]
    if exact_values:
        exact_date = exact_values[0][:10]
        if any(not exact_date.startswith(value) for value in coarse_values):
            return True

    for left in coarse_values:
        if any(not right.startswith(left) and not left.startswith(right)
               for right in coarse_values):
            return True
    return False


def _planned_time(facts: list[BoundFact]) -> tuple[str | None, list[str]]:
    appointment_facts = [fact for fact in facts
                         if fact.fact_type == "appointment" and fact.scheduled_start]
    candidates = appointment_facts or [fact for fact in facts if fact.scheduled_start]
    values = [fact.scheduled_start for fact in candidates if fact.scheduled_start]
    if not values or _scheduled_times_conflict(values):
        return None, [fact.fact_id for fact in candidates]

    def precision(value: str) -> tuple[int, int]:
        if "T" in value:
            return 3, len(value)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return 2, len(value)
        if re.fullmatch(r"\d{4}-\d{2}", value):
            return 1, len(value)
        return 0, len(value)

    selected_precision = max(precision(value) for value in values)
    selected = [fact for fact in candidates if fact.scheduled_start
                and precision(fact.scheduled_start) == selected_precision]
    selected.sort(key=lambda fact: (fact.scheduled_start or "", fact.fact_id))
    value = selected[0].scheduled_start
    if value and "T" in value:
        evidence_ids = [fact.fact_id for fact in selected
                        if fact.scheduled_start and _instant_key(fact.scheduled_start) == _instant_key(value)]
    else:
        evidence_ids = [fact.fact_id for fact in selected if fact.scheduled_start == value]
    return value, evidence_ids


def _kind(facts: list[BoundFact]) -> str:
    # “不再安排预约”说的是没有预约，不让这一组成为预约步骤。
    types = {fact.fact_type for fact in facts if not (fact.fact_type == "appointment" and fact.is_negated)}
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
    # A source may record that one service ended while a separate background
    # condition continues. Context facts describe the patient, not the state of
    # the event being recorded, so do not let them keep a closed care plan active.
    event_facts = [fact for fact in facts if not fact.is_negated and fact.fact_type != "context"]
    if not event_facts:
        event_facts = [fact for fact in facts if not fact.is_negated]
    # 预约这一步的状态看预约记录本身（已订、已完成、已取消）。同一步里附带的“患者确认了联系方式”
    # 这类已发生的小事实，不能把还没到时间的预约说成已完成。
    if kind == "appointment":
        bookings = [fact for fact in event_facts if fact.fact_type == "appointment"]
        if bookings:
            event_facts = bookings
    statuses = {fact.status for fact in event_facts}
    # Terminal status wins. In particular, a cancelled contact must not be
    # rendered as a generic recorded contact just because its kind is contact.
    if statuses & {"cancelled"}:
        return "cancelled"
    if "stopped" in statuses:
        if statuses <= (_ACTUAL | {"stopped"}):
            return "ended"
        # Conflicting statuses on one source do not prove that the event itself
        # is ongoing or ended. Describe the source event as recorded instead.
        return "recorded"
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
    if event_kind == "message" and fact.fact_type == "appointment":
        # 消息里转述的预约只是告知内容；当前安排、等待和行动由预约记录本身决定。
        return FactUse(fact_id=fact.fact_id, event_id=event_id, uses=["detail"],
                       reason="A message restating an arrangement is information, not the arrangement itself.",
                       evidence_fact_ids=[fact.fact_id])
    if fact.patient_use is not None:
        # Structured preparation clauses carry an explicit, source-validated
        # audience role. Do not re-derive an action or waiting item from their
        # shared appointment status.
        valid_use = {
            ("action", "patient"): "action",
            ("waiting", "care_team"): "waiting",
            ("detail", "patient"): "detail",
            ("detail", "care_team"): "detail",
            ("detail", "caregiver"): "detail",
            ("detail", "unknown"): "detail",
            ("source_only", "patient"): "source_only",
            ("source_only", "care_team"): "source_only",
            ("source_only", "caregiver"): "source_only",
            ("source_only", "unknown"): "source_only",
        }.get((fact.patient_use, fact.responsible_party), "source_only")
        uses.append(valid_use)
        return FactUse(fact_id=fact.fact_id, event_id=event_id, uses=uses,
                       reason="Derived from the source-validated preparation clause role; booking status does not change who performs it.",
                       evidence_fact_ids=[fact.fact_id])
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
    if fact.patient_action and fact.responsible_party not in {"care_team", "caregiver"}:
        uses.append("action")
    is_expected_team_contact = _is_explicit_team_contact(fact)
    if (fact.status in _PENDING
            and (fact.responsible_party == "care_team" or is_expected_team_contact)
            and (fact.fact_type != "appointment" or is_expected_team_contact)):
        uses.append("waiting")
    if fact.fact_type in {"instruction", "order", "work_plan"} and fact.patient_action:
        uses.append("action")
    return FactUse(fact_id=fact.fact_id, event_id=event_id,
                   uses=list(dict.fromkeys(uses)),
                   reason="Derived from the recorded fact type, status and responsibility; no clinical conclusion was added.",
                   evidence_fact_ids=[fact.fact_id])


def _is_explicit_team_contact(fact: BoundFact) -> bool:
    if fact.fact_type != "appointment":
        return False
    details = {item.name.casefold().replace("_", " "): item.value.casefold()
               for item in fact.details}
    if details.get("kind") in {"expected_contact_window", "recall_plan"}:
        return True
    source_text = " ".join(fact.evidence_quotes).casefold()
    provider_before_contact = re.search(
        r"\b(?:nurse|doctor|clinician|clinic|health[- ]centre|health centre)\b"
        r"[^\n.]{0,80}\b(?:call(?:s|ed|ing)?|phone|telephone|contact(?:s|ed|ing)?)\b",
        source_text,
    )
    contact_from_provider = re.search(
        r"\b(?:call|phone|telephone|contact)\b[^\n.]{0,50}\b(?:from|by)\s+"
        r"(?:the\s+)?(?:nurse|doctor|clinician|clinic|health[- ]centre|health centre)\b",
        source_text,
    )
    return provider_before_contact is not None or contact_from_provider is not None


_BOOKING_STATUS_GROUP = {"booked": "booked", "planned": "planned", "ordered": "planned",
                         "completed": "done", "performed": "done"}


def _fold_undated_booking_details(appointments: list[BoundFact]
                                  ) -> tuple[list[BoundFact], list[tuple[BoundFact, BoundFact]]]:
    """同一份记录里，一次有时间的预约常被拆出几句没有时间的补充（“Clinician booked: Dr …”）。

    只有一条预约带时间、其余都没有时间，并且同一次接触、同一阶段、同一状态（都已约好或都只是计划）时，
    没有时间的那几句是这次预约的细节，不算第二个预约；否则照旧各自成组，由审核决定。
    返回 (仍按预约分组的事实, [(细节事实, 它所属的有时间预约)])。
    """
    dated = [fact for fact in appointments if fact.scheduled_start]
    undated = [fact for fact in appointments if not fact.scheduled_start]
    if len(dated) != 1 or not undated:
        return appointments, []
    owner = dated[0]
    status = _BOOKING_STATUS_GROUP.get(owner.status)

    def same_booking(fact: BoundFact) -> bool:
        return (bool(status) and _BOOKING_STATUS_GROUP.get(fact.status) == status
                and fact.encounter_id == owner.encounter_id and bool(fact.phase) and fact.phase == owner.phase
                and not fact.arrival_time and not fact.is_historical)

    details = [fact for fact in undated if same_booking(fact)]
    if not details:
        return appointments, []
    detail_ids = {fact.fact_id for fact in details}
    return [fact for fact in appointments if fact.fact_id not in detail_ids], [(fact, owner) for fact in details]


def _event_groups(facts: Iterable[BoundFact], sources: Mapping[str, SourceEnvelope]
                  ) -> tuple[list[list[BoundFact]], set[str]]:
    # First keep each source revision isolated. Within one source, an
    # unanchored fact can join a single explicit event, but cannot be guessed
    # across multiple explicit events. This handles a common record shape in
    # which the appointment has an ID while its reason and preparation lines do
    # not repeat that ID.
    source_groups: dict[tuple, list[BoundFact]] = defaultdict(list)
    for fact in facts:
        source_groups[(fact.source_key, fact.source_revision, fact.source_identity)].append(fact)

    groups: list[list[BoundFact]] = []
    unresolved_fact_ids: set[str] = set()
    for source_key, rows in sorted(source_groups.items(), key=lambda item: item[0]):
        explicit: dict[str, list[BoundFact]] = defaultdict(list)
        encounter_only: dict[str, list[BoundFact]] = defaultdict(list)
        source_only: list[BoundFact] = []
        for fact in rows:
            # 编号就是本记录自己的就诊编号时，它说明的是“这次接触”，不是另一件独立事项。
            if fact.explicit_id and fact.explicit_id != fact.encounter_id:
                explicit[fact.explicit_id].append(fact)
            elif fact.encounter_id:
                encounter_only[fact.encounter_id].append(fact)
            else:
                source_only.append(fact)

        candidate_groups: list[list[BoundFact]] = [values for _, values in sorted(explicit.items())]
        # 被否定的预约（“No further appointment is arranged”）不是一次预约，不能自成一组；
        # 它和同一记录的其它内容一起留在这次接触里。
        appointments = [fact for fact in rows if fact.fact_type == "appointment" and not fact.explicit_id
                        and not fact.is_negated]
        appointments, booking_details = _fold_undated_booking_details(appointments)
        appointment_segments: dict[str, frozenset[tuple[int, int]] | None] = {
            fact.fact_id: _fact_source_paragraphs(fact, sources) for fact in appointments
        }
        anchored_appointments: list[tuple[BoundFact, frozenset[tuple[int, int]]]] = []
        unanchored_by_encounter: dict[str | None, list[BoundFact]] = defaultdict(list)
        for fact in appointments:
            segments = appointment_segments[fact.fact_id]
            if segments is None:
                unanchored_by_encounter[fact.encounter_id].append(fact)
            else:
                anchored_appointments.append((fact, segments))

        anchored_fact_ids = set()
        appointment_group_segments: dict[int, frozenset[tuple[int, int]]] = {}
        paragraph_owners: dict[tuple[int, int], list[list[BoundFact]]] = defaultdict(list)
        for appointment_fact, segments in sorted(
                anchored_appointments, key=lambda item: (sorted(item[1]), item[0].fact_id)):
            group = [appointment_fact]
            candidate_groups.append(group)
            appointment_group_segments[id(group)] = segments
            anchored_fact_ids.add(appointment_fact.fact_id)
            for segment in segments:
                paragraph_owners[segment].append(group)
        for encounter_id, appointment_facts in sorted(unanchored_by_encounter.items(), key=lambda item: item[0] or ""):
            if len(appointments) > 1:
                for fact in appointment_facts:
                    unresolved_fact_ids.add(fact.fact_id)
                    candidate_groups.append([fact])
            else:
                candidate_groups.append(list(appointment_facts))
        for detail, owner in booking_details:
            for group in candidate_groups:
                if any(fact.fact_id == owner.fact_id for fact in group):
                    group.append(detail)
                    break

        # Explicitly identified appointments also provide a source-text anchor
        # for preparation/reason facts that cite the same exact paragraph.
        for group in candidate_groups:
            if id(group) in appointment_group_segments:
                continue
            appointment_facts = [fact for fact in group if fact.fact_type == "appointment"]
            segments = set().union(*(
                _fact_source_paragraphs(fact, sources) or frozenset()
                for fact in appointment_facts
            )) if appointment_facts else set()
            if segments:
                appointment_group_segments[id(group)] = frozenset(segments)
                for segment in segments:
                    paragraph_owners[segment].append(group)

        # If different appointment facts claim overlapping source paragraphs,
        # keep them separate and require review instead of using shared text as
        # a merge bridge.
        for owners in paragraph_owners.values():
            if len(owners) > 1:
                for owner in owners:
                    unresolved_fact_ids.update(fact.fact_id for fact in owner
                                               if fact.fact_type == "appointment")

        remaining_encounter: dict[str, list[BoundFact]] = defaultdict(list)
        remaining_source_only: list[BoundFact] = []
        # 只有专门的预约记录才把同一来源的原因、准备等无编号内容并入其中唯一的预约。
        # 分诊、就诊、结果审阅等临床文档以文档本身这次接触为事件；文档里提到的另一个
        # 预约只带走与预约有关的事实（到达、准备、地点等），不把整份记录归到那个预约下。
        booking_source = _is_arrangement_source(sources.get(source_key[0]))

        # 患者消息、信件只是转述已有安排，其中提到的预约是消息内容，不另成一项预约。
        message_source = _is_message_source(sources.get(source_key[0]))

        def split_for_appointment(group: list[BoundFact], values: list[BoundFact]) -> list[BoundFact]:
            """Return the facts that stay outside the single appointment group."""
            if booking_source or message_source or not any(fact.fact_type == "appointment" for fact in group):
                group.extend(values)
                return []
            group.extend(fact for fact in values if _requires_appointment_identity(fact))
            return [fact for fact in values if not _requires_appointment_identity(fact)]
        for fact in [*source_only, *(item for values in encounter_only.values() for item in values)]:
            if fact.fact_id in anchored_fact_ids or fact.fact_type == "appointment" and not fact.explicit_id:
                continue
            segments = _fact_source_paragraphs(fact, sources)
            if segments:
                matching = [group for group in candidate_groups
                            if segments.issubset(appointment_group_segments.get(id(group), frozenset()))]
                if len(matching) == 1:
                    matching[0].append(fact)
                    continue
                if len(matching) > 1:
                    unresolved_fact_ids.add(fact.fact_id)
            if fact.encounter_id:
                remaining_encounter[fact.encounter_id].append(fact)
            else:
                remaining_source_only.append(fact)

        # Remaining encounter facts may join one event only when their encounter
        # identifies exactly one candidate. Multiple candidates stay separate.
        for encounter_id, values in sorted(remaining_encounter.items()):
            candidates = [group for group in candidate_groups
                          if any(fact.encounter_id == encounter_id for fact in group)]
            attached_ids: set[str] = set()
            if len(candidates) > 1:
                for fact in values:
                    matching = [group for group in candidates
                                if _preparation_appointment_matches(fact, group)]
                    if len(matching) == 1:
                        matching[0].append(fact)
                        attached_ids.add(fact.fact_id)
                values = [fact for fact in values if fact.fact_id not in attached_ids]
            review_facts = [fact for fact in values if fact.fact_id in unresolved_fact_ids]
            if len(candidates) > 1:
                for fact in values:
                    if fact.fact_id not in unresolved_fact_ids and _requires_appointment_identity(fact):
                        unresolved_fact_ids.add(fact.fact_id)
                        review_facts.append(fact)
            review_ids = {fact.fact_id for fact in review_facts}
            ordinary_facts = [fact for fact in values if fact.fact_id not in review_ids]
            if ordinary_facts:
                if len(candidates) == 1:
                    document_facts = split_for_appointment(candidates[0], ordinary_facts)
                    if document_facts:
                        candidate_groups.append(document_facts)
                else:
                    candidate_groups.append(ordinary_facts)
            candidate_groups.extend([[fact] for fact in review_facts])
        if remaining_source_only:
            review_facts = [fact for fact in remaining_source_only if fact.fact_id in unresolved_fact_ids]
            if len(appointments) > 1:
                for fact in remaining_source_only:
                    if fact.fact_id not in unresolved_fact_ids and _requires_appointment_identity(fact):
                        unresolved_fact_ids.add(fact.fact_id)
                        review_facts.append(fact)
            review_ids = {fact.fact_id for fact in review_facts}
            ordinary_facts = [fact for fact in remaining_source_only if fact.fact_id not in review_ids]
            if ordinary_facts:
                if len(candidate_groups) == 1:
                    document_facts = split_for_appointment(candidate_groups[0], ordinary_facts)
                    if document_facts:
                        candidate_groups.append(document_facts)
                else:
                    candidate_groups.append(ordinary_facts)
            candidate_groups.extend([[fact] for fact in review_facts])
        groups.extend(sorted((sorted(values, key=lambda fact: fact.fact_id)
                              for values in candidate_groups),
                             key=lambda values: (tuple(_identity_anchor(values[0])),
                                                 tuple(fact.fact_id for fact in values))))
    return groups, unresolved_fact_ids


def _source_event_index(events: list[PatientEvent], facts_by_event: Mapping[str, list[BoundFact]]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = defaultdict(list)
    for event in events:
        for source in event.source_refs:
            index[source.source_key].append(event.event_id)
    return index


def _attach_link_candidates(events: list[PatientEvent], facts_by_event: Mapping[str, list[BoundFact]],
                            sources: Mapping[str, SourceEnvelope],
                            reference_sources: Mapping[str, SourceEnvelope] | None = None) -> None:
    """Attach only uniquely resolvable, explicitly typed source-link relations."""
    source_events = _source_event_index(events, facts_by_event)
    by_event = {event.event_id: event for event in events}
    relation_evidence: dict[tuple[str, str, str, int], set[str]] = defaultdict(set)
    for event in events:
        for fact in facts_by_event[event.event_id]:
            source = sources.get(fact.source_key)
            links = list(fact.source_links) + list((source.links if source else []))
            for link in links:
                relation = link.get("relation")
                target_key = link.get("recordKey") or link.get("sourceKey") or link.get("targetKey")
                if relation not in _RELATION_KINDS or not target_key:
                    continue
                if relation == "closes-plan" and (
                    fact.is_negated or fact.is_historical
                    or fact.status not in _CLOSURE_EVIDENCE_STATUSES
                ):
                    continue
                targets = [event_id for event_id in source_events.get(target_key, []) if event_id != event.event_id]
                if relation == "corroborates-same-arrangement" and len(targets) > 1:
                    source_payload = source.sourcePayload if source else {}
                    origin_document = source_payload.get("originDocumentId")
                    origin_quote = link.get("originQuote") or link.get("targetText") or source_payload.get("originQuote")
                    target_source = sources.get(target_key)
                    quote_span = _source_paragraph(target_source, origin_quote) if isinstance(origin_quote, str) else None
                    appointment_targets = [event_id for event_id in targets
                                           if any(fact.fact_type == "appointment"
                                                  for fact in facts_by_event[event_id])]
                    scheduled_start = source_payload.get("scheduledStart")
                    scheduled_targets = [event_id for event_id in appointment_targets
                                         if scheduled_start and any(
                                             fact.fact_type == "appointment"
                                             and fact.scheduled_start == scheduled_start
                                             for fact in facts_by_event[event_id])]
                    if len(scheduled_targets) == 1:
                        targets = scheduled_targets
                    elif len(appointment_targets) == 1:
                        targets = appointment_targets
                    elif (origin_document and origin_document != target_key) or quote_span is None:
                        targets = []
                    else:
                        targets = [event_id for event_id in targets
                                   if any(fact.fact_type == "appointment"
                                          and quote_span in (_fact_source_paragraphs(fact, sources) or frozenset())
                                          for fact in facts_by_event[event_id])]
                if len(targets) != 1:
                    event.validation_issues.append("An explicit source link could not identify one target event; the relation was not applied.")
                    continue
                if relation == "closes-plan":
                    target_activity_types = {item.activity_type for item in facts_by_event[targets[0]]}
                    if fact.activity_type not in target_activity_types:
                        continue
                relation_evidence[(event.event_id, relation, targets[0], by_event[targets[0]].event_revision)].add(fact.fact_id)

    # Hospital arrangement records carry a stable arrangementId even when the
    # completion document does not repeat the original booking's source key.
    # Treat that pair as an auditable transition. A same-day or same-title
    # match is deliberately insufficient because it can close the wrong visit.
    arrangement_events: dict[tuple[str, tuple[str, str, str]], list[tuple[PatientEvent, SourceEnvelope]]] = defaultdict(list)
    for event in events:
        for source_ref in event.source_refs:
            source = sources.get(source_ref.source_key)
            payload = source.sourcePayload if source else {}
            arrangement_id = payload.get("arrangementId")
            if payload.get("recordType") != "HospitalArrangement" or not arrangement_id:
                continue
            # Revisions of one source record share the stable source identity.
            # The arrangementId is the explicit appointment identity across
            # the original booking and its later completion/cancellation.
            arrangement_events[(str(arrangement_id), source.identity.token())].append((event, source))
    for event in events:
        for source_ref in event.source_refs:
            source = sources.get(source_ref.source_key)
            payload = source.sourcePayload if source else {}
            arrangement_id = payload.get("arrangementId")
            status = str(payload.get("status") or "").casefold()
            operation = source.operation if source else "create"
            if payload.get("recordType") != "HospitalArrangement" or not arrangement_id:
                continue
            if operation == "reschedule" or status in {"rescheduled", "replaced", "superseded"}:
                relation = "replaces"
            elif operation in {"cancel", "stop", "retract"}:
                relation = "cancels"
            elif status in {"fulfilled", "completed", "performed", "final"}:
                relation = "closes-plan"
            elif status in {"cancelled", "canceled", "stopped"}:
                relation = "cancels"
            elif status in {"rescheduled", "replaced", "superseded"}:
                relation = "replaces"
            else:
                continue
            candidates: set[tuple[str, int]] = set()
            for (candidate_id, identity), rows in arrangement_events.items():
                if candidate_id != str(arrangement_id) or identity != source.identity.token():
                    continue
                for target, target_source in rows:
                    if target.event_id == event.event_id:
                        continue
                    target_status = str(target_source.sourcePayload.get("status") or "").casefold()
                    if target_status not in {"ordered", "planned", "booked", "active"}:
                        continue
                    candidates.add((target.event_id, target.event_revision))
            if len(candidates) != 1:
                continue
            target_id, target_revision = next(iter(candidates))
            evidence = {
                fact.fact_id for fact in facts_by_event[event.event_id]
                if fact.source_key == source.key
            }
            if not evidence:
                continue
            relation_evidence[(event.event_id, relation, target_id, target_revision)].update(evidence)

    # A fulfilled appointment may name a separate clinical record as the
    # evidence that the booked visit or procedure actually happened.
    for arrangement_event in events:
        for source_ref in arrangement_event.source_refs:
            arrangement_source = sources.get(source_ref.source_key)
            payload = arrangement_source.sourcePayload if arrangement_source else {}
            if (payload.get("recordType") != "HospitalArrangement"
                    or str(payload.get("status") or "").casefold()
                    not in {"fulfilled", "completed", "performed", "final"}):
                continue
            completion_source_key = payload.get("completionSourceId")
            completion_quote = payload.get("completionQuote")
            if not isinstance(completion_source_key, str) or not completion_source_key:
                continue

            # 完成来源可能已被同一记录的新版本取代而不在当前来源里；历史版本只用来确认记录身份。
            completion_source = sources.get(completion_source_key) or (reference_sources or {}).get(completion_source_key)
            completion_revision = payload.get("completionRevisionId")
            # 完成记录后来可能被同一记录的新版本（补充、更正）取代，事实挂在新版本下。
            # 按记录身份找当前版本；指定了 completionRevisionId 时仍只认那一版。
            completion_keys = {completion_source_key}
            if completion_source and not completion_revision:
                completion_keys |= {key for key, other in sources.items()
                                    if other.identity.token() == completion_source.identity.token()}

            def supports_completion(quote: str) -> bool:
                # 抽取的引文可以省去“Reason for visit:”之类的小标题，只要它是完成引文里连续的一段。
                return isinstance(completion_quote, str) and (
                    quote == completion_quote or (len(quote.strip()) >= 15 and quote.strip() in completion_quote))

            completion_events = []
            candidate_ids = list(dict.fromkeys(candidate_id for key in sorted(completion_keys)
                                               for candidate_id in source_events.get(key, [])))
            for candidate_id in candidate_ids:
                candidate = by_event[candidate_id]
                refs = [ref for ref in candidate.source_refs
                        if ref.source_key in completion_keys
                        and (not completion_revision or ref.source_revision == completion_revision)]
                # 完成证据由医院预约记录的 completionSourceId＋completionQuote 指定；被引用的
                # 可以是就诊原因、测量等任何本次记录的事实，不要求该事实自身状态为“已执行”。
                evidence_ids = [fact.fact_id for fact in facts_by_event[candidate_id]
                                if fact.source_key in completion_keys
                                and not fact.is_negated and not fact.is_historical
                                and any(supports_completion(quote) for quote in fact.evidence_quotes)]
                if refs and evidence_ids:
                    completion_events.append((candidate, evidence_ids))

            if (not completion_source or not isinstance(completion_quote, str)
                    or _source_paragraph(completion_source, completion_quote) is None
                    or len(completion_events) != 1):
                issue = "The appointment completion source did not identify one supported event; the relation was not applied."
                if issue not in arrangement_event.validation_issues:
                    arrangement_event.validation_issues.append(issue)
                continue

            completion_event, evidence_ids = completion_events[0]
            if (completion_source.identity.systemId != arrangement_source.identity.systemId
                    or completion_source.identity.sourcePatientId != arrangement_source.identity.sourcePatientId
                    or completion_event.event_id == arrangement_event.event_id):
                issue = "The appointment completion evidence did not belong to this patient's separate event; the relation was not applied."
                if issue not in arrangement_event.validation_issues:
                    arrangement_event.validation_issues.append(issue)
                continue

            relation_evidence[(completion_event.event_id, "fulfills", arrangement_event.event_id,
                               arrangement_event.event_revision)].update(evidence_ids)
    for (event_id, relation, target_id, target_revision), evidence_fact_ids in relation_evidence.items():
        by_event[event_id].relations.append(EventRelation(
            kind=relation, target_event_id=target_id, target_event_revision=target_revision,
            evidence_fact_ids=sorted(evidence_fact_ids),
        ))
    # A completed arrangement may link directly to the earlier telephone note
    # rather than to a separately received original booking. In that case the
    # explicit same-arrangement link plus terminal evidence is itself the
    # auditable closure of the earlier appointment representation.
    for event in events:
        evidence_ids = [fact.fact_id for fact in facts_by_event[event.event_id]
                        if fact.status in _CLOSURE_EVIDENCE_STATUSES
                        and not fact.is_negated and not fact.is_historical]
        if not evidence_ids:
            continue
        for relation in list(event.relations):
            if relation.kind != "corroborates-same-arrangement":
                continue
            target = by_event.get(relation.target_event_id)
            if not target or target.event_revision != relation.target_event_revision:
                continue
            if target.clinical_status not in _PENDING:
                continue
            target_types = {fact.activity_type for fact in facts_by_event[target.event_id]}
            if not any(fact.activity_type in target_types for fact in facts_by_event[event.event_id]
                       if fact.status in _CLOSURE_EVIDENCE_STATUSES):
                continue
            if not any(item.kind == "closes-plan"
                       and item.target_event_id == target.event_id
                       and item.target_event_revision == target.event_revision
                       for item in event.relations):
                event.relations.append(EventRelation(
                    kind="closes-plan", target_event_id=target.event_id,
                    target_event_revision=target.event_revision,
                    evidence_fact_ids=sorted(set(evidence_ids) | set(relation.evidence_fact_ids)),
                ))
    for event in events:
        for relation in event.relations:
            if relation.kind not in {"closes-plan", "cancels", "replaces"}:
                continue
            target = by_event.get(relation.target_event_id)
            if (target and target.event_revision == relation.target_event_revision
                    and target.clinical_status not in {"completed", "cancelled"}):
                target.clinical_status = "cancelled" if relation.kind in {"cancels", "replaces"} else "ended"

    # A telephone note may carry the same appointment as a structured
    # arrangement. Propagate an explicit terminal status only across that
    # relation and only to events containing appointment facts.
    appointment_events = {
        (event.event_id, event.event_revision)
        for event in events
        if any(fact.fact_type == "appointment" for fact in facts_by_event[event.event_id])
    }
    same_arrangement: dict[tuple[str, int], set[tuple[str, int]]] = defaultdict(set)
    for event in events:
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
    closed_statuses = {
        (event.event_id, event.event_revision): event.clinical_status
        for event in events
        if event.clinical_status in {"ended", "cancelled"}
    }
    frontier = list(closed_statuses)
    while frontier:
        current = frontier.pop()
        for related in same_arrangement.get(current, set()):
            if related not in closed_statuses:
                closed_statuses[related] = closed_statuses[current]
                frontier.append(related)
    for (event_id, revision), status in closed_statuses.items():
        by_event[event_id].clinical_status = status


def build_patient_content_draft(patient_id: str, facts: Iterable[BoundFact],
                                sources: Iterable[SourceEnvelope] = (), *, cutoff: str | None = None,
                                reference_sources: Iterable[SourceEnvelope] = ()) -> PatientContent:
    """Build an unapproved, source-bound PatientContent candidate."""
    rows = list(facts)
    source_map = {source.key: source for source in sources}
    events: list[PatientEvent] = []
    facts_by_event: dict[str, list[BoundFact]] = {}
    groups, unresolved_fact_ids = _event_groups(rows, source_map)
    for group in groups:
        event_id = _event_id(patient_id, group, source_map)
        facts_by_event[event_id] = group
        kind = _kind(group)
        # 来源随附结构化用药医嘱的一组事实就是用药步骤，不看 AI 把其中哪句话归成了“沟通”。
        if any(detail.name == "medication Request" for fact in group for detail in fact.details):
            kind = "medication"
        if all(_is_message_source(source_map.get(fact.source_key)) for fact in group):
            kind = "message"
        # 诊察记录里有诊断或症状时就是“诊察”一步：不因 AI 把“看完报告会发消息给你”这类句子
        # 归成“沟通”就整步变成“联系”（2026-12-10 重跑时出现过）。按来源文档类型判断，不依赖 AI 的分类。
        elif kind == "contact" and any(fact.fact_type in {"diagnosis", "symptom"} for fact in group) \
                and any(_is_assessment_source(source_map.get(fact.source_key)) for fact in group):
            kind = "assessment"
        # 症状开始、既往情况的时间不是这次接触发生的时间；这类事实不决定事件时间，
        # 没有其它实际发生时间时用记录本身的临床时间（如分诊电话的时刻）。
        # 同理，随访记录里复述的旧检查结果（“2 月 4 日的报告显示……”）是那次检查的时间，不是这次接触的时间。
        # 患者口述的经过（“发烧 2 月 6 日退了”）也是之前发生的事，不是这次接触的时间。
        occurred, occurred_ids = _first_time(
            [fact for fact in group if fact.fact_type not in {"symptom", "context"}
             and not (fact.fact_type == "outcome" and fact.status == "reported")
             and (kind == "result" or fact.fact_type != "result")], "occurred_at")
        planned, planned_ids = _planned_time(group)
        clinical, clinical_ids = _first_time(group, "clinical_time")
        occurred, occurred_ids = _same_day_instant(group, occurred, occurred_ids)
        if occurred is None:
            occurred, occurred_ids = clinical, clinical_ids
        planned_ids = planned_ids or []
        source_ref_json = {_canonical(_source_ref(fact).model_dump(mode="json")) for fact in group}
        source_refs = [SourceRef.model_validate(json.loads(value)) for value in sorted(source_ref_json)]
        responsibilities = sorted({fact.responsible_party for fact in group
                                    if fact.responsible_party != "unknown"})
        care_context_refs = sorted({fact.episode_id for fact in group if fact.episode_id})
        issues: list[str] = []
        if any(fact.fact_id in unresolved_fact_ids for fact in group):
            issues.append("Source evidence did not identify one appointment for every related fact; the items remain separate for review.")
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
        scheduled_values = [
            fact.scheduled_start for fact in group
            if fact.scheduled_start
            and not (fact.fact_type == "instruction" and fact.arrival_time)
        ]
        if (_scheduled_times_conflict(scheduled_values)
                and not any(fact.explicit_id for fact in group)):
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
    _attach_link_candidates(events, facts_by_event, source_map,
                            {source.key: source for source in reference_sources})
    fact_uses = [_uses(fact, event.event_id, event.kind)
                 for event in events for fact in facts_by_event[event.event_id]]
    return PatientContent(
        schema_version=PATIENT_CONTENT_SCHEMA_VERSION, patient_id=patient_id,
        cutoff=cutoff, events_by_id={event.event_id: event for event in events},
        fact_uses=fact_uses,
        generation_versions={"event_builder": EVENT_BUILDER_VERSION},
    )
