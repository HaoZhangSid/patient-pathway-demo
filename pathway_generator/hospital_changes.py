"""演示用的“医院系统发来变化”。

本产品假定病例数据由医院系统接入。演示时由医护端选择一项当前有效的预约，
生成一条医院来源的新版本记录（带上一版本编号和操作类型），再走现有的
接收、整理和审核管线。这里只负责：列出可以改的项目、核对前版本、生成
新版本记录。不直接改患者页、不改已发布内容、不调用模型。

规则（2026-11-30 用户决定）：
- 时间、地点、取消和新增预约由演示者现场填写；医疗内容更正只用病例中
  预先准备并核对过的更正版本。
- 只能改当前已发布、仍然有效、尚未被替代的安排；已结束、已取消的不能改。
- 医院变化发生后，原剧本剩下的记录不再发送（见 ``external_source_keys``）。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from .models import IngestRequest, SourceEnvelope

HELSINKI = ZoneInfo("Europe/Helsinki")
CHANGE_KEY_PREFIX = "hospital-change-"
# 只有这些状态的安排仍是“当前有效、可以改”的。
OPEN_STATUSES = {"booked", "planned", "accepted", "requested", "proposed", "ordered"}
CORRECTION_KINDS = {
    "record_correction": "Correct an appointment detail",
    "material_result_correction": "Correct a test report",
    "prescription_record_correction": "Correct a prescription record",
    "explicit_clinician_diagnosis_change": "Update the clinician's assessment",
}


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=HELSINKI)


def local_iso(value: str | None) -> str | None:
    """把演示者填写的本地时间（无时区）解释为芬兰时间，并带上当天的时区偏移。"""
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=HELSINKI)
    return parsed.astimezone(HELSINKI).isoformat(timespec="seconds")


def _readable(value: str | None) -> str:
    parsed = _parse(value)
    if not parsed:
        return "an unrecorded time"
    local = parsed.astimezone(HELSINKI)
    if "T" not in (value or ""):
        return f"{local.day} {local:%B %Y}"
    return f"{local.day} {local:%B %Y} at {local:%H:%M}"


def _identity(row: dict) -> tuple[str, str, str]:
    identity = row["identity"]
    return identity["systemId"], identity["sourcePatientId"], identity["recordId"]


def external_source_keys(case, run: dict | None, history: list[dict]) -> list[str]:
    """已收到但不属于当前演示剧本的来源。

    有这类来源说明演示已因医院变化偏离原剧本；原剧本剩下的记录不再发送，
    重置病例后自然消失。不另存状态，重启服务后结果相同。
    """
    if not run:
        return [row["key"] for row in history if row["key"].startswith(CHANGE_KEY_PREFIX)]
    from .demo_state import deliveries_for_run
    planned = {key for delivery in deliveries_for_run(case, run) for key in delivery.get("recordKeys", [])}
    return [row["key"] for row in history if row["key"] not in planned]


def _published_tokens(view: dict) -> set[tuple]:
    manifest = ((view.get("source_state") or {}).get("manifest") or {})
    tokens = set()
    for entry in manifest.get("entries", []):
        ref = entry.get("source_ref") or {}
        if ref.get("source_key") and ref.get("source_identity") and ref.get("source_revision"):
            tokens.add((ref["source_key"], tuple(ref["source_identity"]), ref["source_revision"]))
    return tokens


def _ended_source_keys(view: dict) -> set[str]:
    """患者页中已完成、已结束或已取消的预约所依据的来源。"""
    ended = set()
    events = ((view.get("patient_content") or {}).get("events_by_id") or {}).values()
    for event in events:
        if event.get("kind") == "appointment" and event.get("clinical_status") in {"completed", "ended", "cancelled"}:
            ended.update(ref.get("source_key") for ref in event.get("source_refs", []) if ref.get("source_key"))
    return ended


def _activity_title(view: dict, source_keys: set[str]) -> str | None:
    for track in view.get("tracks", []):
        for activity in track.get("activities", []):
            if any(fact.get("source_key") in source_keys for fact in activity.get("facts", [])):
                display = activity.get("patient_display") or {}
                return display.get("patient_title") or activity.get("title")
    return None


def changeable_items(history: list[dict], view: dict) -> list[dict]:
    """当前已发布、仍有效、尚未被替代的预约，可改时间、地点或取消。"""
    tokens = _published_tokens(view)
    ended = _ended_source_keys(view)
    by_record: dict[tuple, list[dict]] = {}
    for row in history:
        by_record.setdefault(_identity(row), []).append(row)
    items = []
    for identity, rows in by_record.items():
        heads = [row for row in rows if row.get("is_head")]
        if len(heads) != 1:
            continue
        head = heads[0]
        payload = head.get("sourcePayload") or {}
        if payload.get("recordType") != "HospitalArrangement" or payload.get("kind") != "appointment":
            continue
        if head.get("operation") in {"cancel", "retract"} or payload.get("status") not in OPEN_STATUSES:
            continue
        if (head["key"], identity, head["revisionId"]) not in tokens:
            continue  # 待审或未发布的版本不能再改
        keys = {row["key"] for row in rows}
        if keys & ended:
            continue
        items.append({
            "record_key": head["key"],
            "revision": head["revisionId"],
            "title": _activity_title(view, keys) or "Appointment",
            "scheduled_start": payload.get("scheduledStart"),
            "scheduled_end": payload.get("scheduledEnd"),
            "arrival_time": payload.get("arrivalTime"),
            "location": payload.get("location"),
            "when_text": _readable(payload.get("scheduledStart")),
        })
    return sorted(items, key=lambda item: item.get("scheduled_start") or "")


def available_corrections(case, history: list[dict], view: dict) -> list[dict]:
    """病例中预先准备的单条更正，其前版本必须是当前已发布且仍是最新的版本。"""
    tokens = _published_tokens(view)
    received = {row["key"] for row in history}
    heads = {(_identity(row), row["revisionId"]): row for row in history if row.get("is_head")}
    options, seen = [], set()
    for scenario in case.scenarios.values():
        title = CORRECTION_KINDS.get(scenario.get("kind"))
        if not title:
            continue
        for delivery in scenario.get("deliveries", []):
            for key in delivery.get("recordKeys", []):
                source = case.records.get(key)
                if (not source or key in received or key in seen
                        or source.operation not in {"correct", "amend"} or not source.predecessorRevisionId):
                    continue
                identity = (source.identity.systemId, source.identity.sourcePatientId, source.identity.recordId)
                head = heads.get((identity, source.predecessorRevisionId))
                if not head or (head["key"], identity, head["revisionId"]) not in tokens:
                    continue
                seen.add(key)
                payload = source.sourcePayload or {}
                options.append({"correction_key": key, "title": title,
                                "record_title": _activity_title(view, {head["key"]}) or payload.get("documentType") or "Care record",
                                "summary": (payload.get("changeReason") or payload.get("content") or "")[:240]})
    return options


def story_now(history: list[dict]) -> datetime:
    """演示故事中的“现在”：最近一份来源的记录时间之后几分钟。"""
    times = [value for row in history for value in (_parse(row.get("authoredAt")),) if value]
    base = max(times) if times else datetime.now(HELSINKI)
    return base.astimezone(HELSINKI) + timedelta(minutes=5)


_TIME_WORDS = re.compile(
    r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}\s+(January|February|March|April|May|June|July|August|September|October|November|December)\b"
    r"|\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}\b"
    r"|\b\d{4}-\d{2}-\d{2}", re.I)


def _timeless_preparation(text: str | None) -> str:
    """只保留和时间无关的准备句子，旧日期、旧时间的句子不带进新版本。"""
    sentences = re.split(r"(?<=[.!?;])\s+", text or "")
    kept = [sentence.strip() for sentence in sentences if sentence.strip() and not _TIME_WORDS.search(sentence)]
    return " ".join(kept)


def _place_phrase(location: str | None) -> str:
    """电话、视频这类联系方式写成 “by telephone”，实际地点写成 “at …”（不写 “at Telephone”）。"""
    place = (location or "").strip()
    if not place:
        return "at an unrecorded place"
    if re.fullmatch(r"(?:tele)?phone(?: call| contact)?|video(?: call)?|remote(?: contact)?|online", place, re.I):
        return "by " + place.lower()
    return "at " + place


def build_change(change: dict, history: list[dict], view: dict, bindings: list[dict]) -> SourceEnvelope:
    """按演示者的选择生成一条医院来源的新版本记录。出错时抛出 ValueError（英文，给医护端显示）。"""
    kind = change.get("type")
    now = story_now(history)
    authored = now.isoformat(timespec="seconds")
    revision = CHANGE_KEY_PREFIX + uuid4().hex[:12]
    if kind in {"reschedule", "cancel"}:
        items = {item["record_key"]: item for item in changeable_items(history, view)}
        item = items.get(change.get("record_key") or "")
        if not item:
            raise ValueError("This appointment can no longer be changed. Refresh to see the current appointments.")
        head = next(row for row in history if row["key"] == item["record_key"])
        payload = deepcopy(head.get("sourcePayload") or {})
        old_when, old_place = _readable(payload.get("scheduledStart")), _place_phrase(payload.get("location"))
        label = item["title"]
        payload.pop("originQuote", None)
        if kind == "cancel":
            payload.update(status="cancelled", preparation=None,
                           changeReason=change.get("reason") or "The service cancelled the booking.",
                           content=(f"Cancellation: {label}, booked for {old_when} {old_place}, is cancelled. "
                                    "No replacement time has been recorded."))
            operation = "cancel"
        else:
            start = local_iso(change.get("scheduled_start")) or payload.get("scheduledStart")
            end = local_iso(change.get("scheduled_end")) if change.get("scheduled_end") else None
            arrival = local_iso(change.get("arrival_time")) if change.get("arrival_time") else None
            location = (change.get("location") or "").strip() or payload.get("location")
            if start == payload.get("scheduledStart") and location == payload.get("location") and not end and not arrival:
                raise ValueError("Enter a new time or a new place for this appointment.")
            if not _parse(start) or _parse(start) <= now:
                raise ValueError("The new appointment time must be later than the latest record in this story.")
            if end and _parse(end) <= _parse(start):
                raise ValueError("The end time must be later than the start time.")
            if arrival and _parse(arrival) > _parse(start):
                raise ValueError("The arrival time must be before the appointment starts.")
            preparation = _timeless_preparation(payload.get("preparation"))
            new_when = _readable(start) + (f" to {_parse(end).astimezone(HELSINKI):%H:%M}" if end else "")
            text = (f"Booking change: {label}, previously booked for {old_when} {old_place}, "
                    f"is now booked for {new_when} {_place_phrase(location)}. The previous booking is replaced.")
            if arrival:
                text += f" Please arrive at {_parse(arrival).astimezone(HELSINKI):%H:%M}."
            if preparation:
                text += f" Preparation: {preparation}"
            payload.update(status="booked", scheduledStart=start, scheduledEnd=end, arrivalTime=arrival,
                           location=location, preparation=preparation or None,
                           periodMeaning=("arrival_or_contact_window_not_actual_activity_duration" if end
                                          else "planned_start_only_end_unknown"),
                           changeReason=change.get("reason") or "The service changed the booking and informed the patient.",
                           content=text)
            operation = "reschedule"
        return SourceEnvelope(key=revision, identity=deepcopy(head["identity"]), revisionId=revision,
                              predecessorRevisionId=head["revisionId"], operation=operation,
                              organizationId=head["organizationId"], unitId=head["unitId"],
                              authorRole=head.get("authorRole") or "Booking staff",
                              authoredAt=authored, clinicalTime=authored, revisionEffectiveAt=authored,
                              sourcePayload=payload, links=deepcopy(head.get("links") or []))
    if kind == "create":
        title = (change.get("title") or "").strip()
        location = (change.get("location") or "").strip()
        start = local_iso(change.get("scheduled_start"))
        end = local_iso(change.get("scheduled_end")) if change.get("scheduled_end") else None
        arrival = local_iso(change.get("arrival_time")) if change.get("arrival_time") else None
        if not title or not location or not start:
            raise ValueError("Enter what the appointment is for, its time and its place.")
        if _parse(start) <= now:
            raise ValueError("The new appointment time must be later than the latest record in this story.")
        if end and _parse(end) <= _parse(start):
            raise ValueError("The end time must be later than the start time.")
        template = next((row for row in reversed(history)
                         if (row.get("sourcePayload") or {}).get("recordType") == "HospitalArrangement"), None)
        if not template:
            raise ValueError("This patient has no hospital booking system to add an appointment from yet.")
        identity = deepcopy(template["identity"])
        identity["recordId"] = "ARR-" + revision
        preparation = (change.get("preparation") or "").strip()
        when = _readable(start) + (f" to {_parse(end).astimezone(HELSINKI):%H:%M}" if end else "")
        text = f"Appointment booked: {title} on {when} {_place_phrase(location)}."
        if arrival:
            text += f" Please arrive at {_parse(arrival).astimezone(HELSINKI):%H:%M}."
        if preparation:
            text += f" Preparation: {preparation}"
        payload = {"recordType": "HospitalArrangement", "arrangementId": revision,
                   "patientIdAtSource": identity["sourcePatientId"], "kind": "appointment", "status": "booked",
                   "scheduledStart": start, "scheduledEnd": end, "arrivalTime": arrival,
                   "periodMeaning": ("arrival_or_contact_window_not_actual_activity_duration" if end
                                     else "planned_start_only_end_unknown"),
                   "location": location, "preparation": preparation or None, "content": text, "unknowns": []}
        return SourceEnvelope(key=revision, identity=identity, revisionId="original", operation="create",
                              organizationId=template["organizationId"], unitId=template["unitId"],
                              authorRole="Booking staff", authoredAt=authored, clinicalTime=authored,
                              revisionEffectiveAt=authored, sourcePayload=payload)
    raise ValueError("Choose a change to send.")


def change_request(case, patient_id: str, source: SourceEnvelope) -> IngestRequest:
    """把一条医院变化包装成与病例投递相同格式的接收请求。"""
    return IngestRequest(patient_id=patient_id, delivery_id=CHANGE_KEY_PREFIX + "delivery-" + uuid4().hex[:12],
                         received_at=source.authoredAt, records=[source],
                         patient_bindings=[dict(binding, patientId=patient_id) for binding in case.bindings],
                         mode="incremental", history_completeness="full")
