"""Durable source revisions and atomic publication for the pathway generator.

Revision labels are opaque identifiers. Only explicit predecessor edges establish
which revision supersedes another; arrival order never does.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import uuid

from .models import SourceEnvelope
from .patient_visibility import patient_safe_activity_copy, source_only_ids_in_view
from .patient_copy import patient_voice, voice_display_tree


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _timestamp(value: str) -> None:
    if datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() is None:
        raise ValueError("received_at must include a UTC offset")


def _patient_own_words(message: str) -> str:
    """回电请求里患者自己写的话：经助手发送的消息是“芬兰语 + 原话”，只取原话给患者看。"""
    text = message.strip()
    if not text.startswith("Potilaan viesti hoitoavustajan kautta"):
        return text
    if "\nAlkuperäinen viesti" in text:
        return text.split("\nAlkuperäinen viesti", 1)[1].split(":\n", 1)[-1].strip()
    return text.split("\n", 1)[1].strip() if "\n" in text else ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _notification_activities(view: dict | None) -> dict[str, dict]:
    """Index activities without using the patient summary update cache."""
    return {
        activity.get("id"): activity
        for track in (view or {}).get("tracks", [])
        for activity in track.get("activities", [])
        if activity.get("id")
    }


def _notification_activity_for_view(view: dict | None, notification: dict) -> dict | None:
    """Resolve only an ordinary notification's exact activity target."""
    if notification.get("kind") == "result" or "report" in str(notification.get("target_route") or "").lower():
        return None
    identity = notification.get("target_identity")
    if isinstance(identity, str):
        try:
            parsed = json.loads(identity)
            if isinstance(parsed, dict):
                identity = parsed
        except (TypeError, ValueError):
            pass
    if isinstance(identity, dict):
        if identity.get("schema") == "notification-target-1" or identity.get("type") in {"report", "patient-event"}:
            return None
        explicit_activity = identity.get("activity_id") or identity.get("activityId")
        plain_identity = None
    else:
        explicit_activity = None
        plain_identity = identity if isinstance(identity, str) else None

    activities = list(_notification_activities(view).values())

    def exact(identifier):
        if not identifier:
            return None
        matches = [activity for activity in activities if activity.get("id") == identifier]
        return matches[0] if len(matches) == 1 else None

    def associated(identifier):
        if not identifier:
            return None
        matches = [activity for activity in activities
            if activity.get("id") == identifier
            or identifier in activity.get("identity_aliases", [])
            or any(fact.get("explicit_id") == identifier for fact in _notification_facts(activity))]
        unique = {activity.get("id"): activity for activity in matches}
        return next(iter(unique.values())) if len(unique) == 1 else None

    activity = (exact(explicit_activity)
                or exact(notification.get("event_id"))
                or associated(plain_identity))
    return patient_safe_activity_copy(view or {}, activity) if activity else None


def _case_shared_at(view: dict | None) -> str | None:
    """演示病例按病例时钟显示“分享于”；真实发布（没有演示上下文）用实际发布时间。"""
    if not isinstance(view, dict) or not view.get("demo_context"):
        return None
    value = view.get("as_of")
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _appointment_ahead(facts: list[dict], as_of) -> bool:
    """预约可能还在将来：有不早于这一版内容的计划日期；或没有日期、但记录时间离现在不到一周。"""
    day = str(as_of or "")[:10]
    if not day:
        return True
    starts = [str(fact.get("scheduled_start") or "")[:10] for fact in facts if fact.get("scheduled_start")]
    if starts:
        return any(start >= day for start in starts if len(start) >= 7)
    try:
        reference = datetime.fromisoformat(str(as_of).replace("Z", "+00:00"))
    except ValueError:
        return True
    recorded = []
    for fact in facts:
        value = fact.get("clinical_time") or fact.get("authored_at")
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
        except ValueError:
            stamp = None
        if stamp and stamp.tzinfo and reference.tzinfo:
            recorded.append(stamp)
    return not recorded or max(recorded) >= reference - timedelta(days=7)


def _appointment_before(facts: list[dict], as_of) -> bool:
    """预约的计划日期都早于这一版内容的日期（例如导入的去年预约）。"""
    day = str(as_of or "")[:10]
    starts = [str(fact.get("scheduled_start") or "")[:10] for fact in facts if fact.get("scheduled_start")]
    return bool(day and starts) and all(start < day for start in starts)


def _no_appointment(fact: dict) -> bool:
    """“没有安排后续预约”是关于预约的说明，不是一个新预约，不能发“New appointment”。"""
    return bool(fact.get("is_negated")) or bool(re.match(r"\s*no\b", str(fact.get("text") or ""), re.I))


def _appointment_slot(facts: list[dict]) -> str | None:
    """预约的计划时间：有具体时刻的优先，否则只有日期。"""
    starts = [str(fact.get("scheduled_start")) for fact in facts
              if fact.get("fact_type") == "appointment" and fact.get("scheduled_start")]
    timed = [value for value in starts if "T" in value]
    return (timed or starts or [None])[-1]


def _merge_same_day_appointment_groups(groups: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """另一份记录只写了日期的同一预约：当天恰好只有一个有具体时刻的预约时，并入那一组。"""
    def slot(members):
        return next((member.get("appointment_slot") for member in members if member.get("appointment_slot")), None)
    timed = {}
    for key, members in groups.items():
        value = slot(members)
        if key.startswith("appointments:") and value and "T" in value:
            timed.setdefault(value[:10], []).append(key)
    for key in list(groups):
        value = slot(groups[key])
        if not key.startswith("appointments:") or not value or "T" in value:
            continue
        targets = timed.get(value[:10], [])
        if len(targets) == 1 and targets[0] != key:
            merged = groups[targets[0]] + groups.pop(key)
            merged.sort(key=lambda member: (member.get("available_at") or "", member.get("_order", 0)), reverse=True)
            groups[targets[0]] = merged
    return groups


def _notification_group_key(row) -> str:
    """同一个预约、同一份报告的通知归为一件事；其它通知按各自的事件编号。"""
    route = row["target_route"]
    identity = row["target_identity"] or ""
    if route == "reports":
        try:
            parsed = json.loads(identity)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict) and parsed.get("report_id"):
            return "reports:" + str(parsed["report_id"])
    if route == "appointments" and identity:
        return "appointments:" + identity
    return "event:" + str(row["event_id"])


def _notification_activity_summary(activity: dict) -> dict:
    display = activity.get("patient_display") or {}
    facts = display.get("facts_text")
    if not isinstance(facts, list):
        facts = [fact.get("patient_text") or fact.get("text") for fact in _notification_facts(activity)]
    lines = list(dict.fromkeys(str(text).strip() for text in facts if text and str(text).strip()))
    contact = display.get("contact") if isinstance(display.get("contact"), dict) else {}
    lines = [patient_voice(line) for line in lines]
    summary = {
        "activity_id": activity.get("id"),
        "title": display.get("patient_title") or activity.get("title"),
        "explanation": display.get("patient_text") or activity.get("patient_explanation") or activity.get("text"),
        "status_label": display.get("status_label"),
        "facts": lines,
        "scheduled_start": display.get("scheduled_start") or activity.get("scheduled_start") or activity.get("planned_start"),
        "scheduled_end": display.get("scheduled_end") or activity.get("scheduled_end") or activity.get("planned_end"),
        "performed_start": activity.get("performed_start"),
        "performed_end": activity.get("performed_end"),
        "clinical_time": activity.get("clinical_time"),
        "arrival_time": display.get("arrival_time") or activity.get("arrival_time"),
        "local_start_time": display.get("local_start_time"),
        "local_end_time": display.get("local_end_time"),
        "location": display.get("location") or activity.get("location"),
        "preparation": display.get("preparation") or [],
        "contact": {key: contact[key] for key in ("period_label", "who_contacts_whom", "modality_note", "mode") if contact.get(key)},
        "responsibility_text": display.get("responsibility_text"),
    }
    for key in ("title", "explanation", "responsibility_text"):
        if isinstance(summary.get(key), str):
            summary[key] = patient_voice(summary[key])
    summary["preparation"] = [patient_voice(row) if isinstance(row, str) else row for row in summary["preparation"]]
    return summary


def _notification_facts(activity: dict | None) -> list[dict]:
    return list((activity or {}).get("facts", []))


def _notification_source_refs(detail: dict, activity: dict | None) -> list[str]:
    refs: list[str] = []
    for value in detail.get("source_keys", []):
        if value and value not in refs:
            refs.append(value)
    for evidence in detail.get("evidence", []):
        for value in evidence.get("source_keys", []):
            if value and value not in refs:
                refs.append(value)
    for value in (activity or {}).get("source_keys", []):
        if value and value not in refs:
            refs.append(value)
    for fact in _notification_facts(activity):
        value = fact.get("source_key")
        if value and value not in refs:
            refs.append(value)
    return refs


def _notification_activity_diff(previous: dict | None, current: dict) -> list[dict]:
    """Fallback diff for legacy snapshots whose patient_delta has no details."""
    before = _notification_activities(previous)
    after = _notification_activities(current)
    details = []
    for kind, ids in (("added", sorted(set(after) - set(before))),
                      ("updated", sorted(set(after) & set(before))),
                      ("removed", sorted(set(before) - set(after)))):
        for activity_id in ids:
            old = before.get(activity_id)
            new = after.get(activity_id)
            if kind == "updated":
                old_fingerprint = _digest({key: value for key, value in (old or {}).items()
                                            if key not in {"history", "patient_display"}})
                new_fingerprint = _digest({key: value for key, value in (new or {}).items()
                                            if key not in {"history", "patient_display"}})
                if old_fingerprint == new_fingerprint:
                    continue
            activity = new or old or {}
            facts = _notification_facts(activity)
            evidence = [{"text": fact.get("text"),
                         "source_keys": [fact.get("source_key")] if fact.get("source_key") else [],
                         "quotes": fact.get("evidence_quotes", [])}
                        for fact in facts]
            details.append({"type": kind, "id": activity_id,
                            "title": activity.get("title", activity_id),
                            "status": activity.get("status"), "evidence": evidence,
                            "source_keys": _notification_source_refs({}, activity),
                            "previous": old, "current": new})
    return details


def _notification_kind(detail: dict, activity: dict, source_operations: dict[str, str]) -> tuple[str, str]:
    facts = _notification_facts(activity)
    fact_types = {fact.get("fact_type") for fact in facts}
    activity_type = activity.get("activity_type")
    # “没有安排后续预约”这类否定说明不是预约，不能让整条通知变成“预约已完成”。
    if activity_type == "appointment" or any(fact.get("fact_type") == "appointment" and not _no_appointment(fact)
                                             for fact in facts):
        kind = "appointment"
    elif "communication" in fact_types or activity_type in {"communication", "contact"}:
        kind = "message"
    elif fact_types & {"instruction", "procedure", "medication", "care_transition", "administration", "work_plan"} \
            or activity_type in {"care", "procedure", "medication"}:
        kind = "care"
    else:
        kind = "message" if activity_type == "contact" else "care"
    operations = {source_operations.get(key) for key in detail.get("source_keys", [])}
    if kind not in {"appointment", "message"} and operations & {"correct", "amend", "retract", "stop", "cancel"}:
        kind = "correction"
    if detail.get("type") == "removed":
        kind = "correction"
    return kind, activity_type or ""


def _notification_target(kind: str, activity: dict, activity_type: str) -> tuple[str, str] | None:
    facts = _notification_facts(activity)
    if not activity.get("id"):
        return None
    if kind == "result":
        route = "reports"
    elif kind == "appointment":
        route = "appointments"
    elif kind == "care":
        route = "care"
    elif kind == "message":
        route = "contact"
    else:
        route = "history"
    identity = None
    for key in ("report_id", "reportId"):
        if activity.get(key):
            identity = activity[key]
            break
    for fact in facts:
        if identity:
            break
        if fact.get("explicit_id"):
            identity = fact["explicit_id"]
            break
        for report_event in fact.get("report_events", []):
            # report_reference often names the source document, not the
            # patient-facing report identity. Only use an explicit report id;
            # otherwise the activity id below is the safe association key.
            identity = report_event.get("report_id") or report_event.get("reportId")
            if identity:
                break
        if identity:
            break
    return route, str(identity or activity["id"])


from .medication_phrases import RECORD_MANAGEMENT as _RECORD_MANAGEMENT  # 通知和用药页面共用同一条规则


def _notification_text(detail: dict, activity: dict, kind: str) -> tuple[str, str]:
    title_base = (activity.get("patient_display") or {}).get("patient_title") or activity.get("title") \
        or detail.get("title") or activity.get("id") or "Updated care information"
    body = (activity.get("patient_display") or {}).get("patient_text") or activity.get("patient_explanation") \
        or activity.get("text")
    if not body:
        for fact in _notification_facts(activity):
            body = fact.get("patient_text") or fact.get("text")
            if body:
                break
    body = body or next((item.get("text") for item in detail.get("evidence", []) if item.get("text")), None)
    if body and _RECORD_MANAGEMENT.search(body):
        # 更正说明（“本条只替换……原记录仍保留”）是写给病历系统的；患者要看的是现在该怎么做。
        body = next((fact.get("patient_text") or fact.get("text") for fact in _notification_facts(activity)
                     if fact.get("fact_type") in {"instruction", "medication", "order", "work_plan"}
                     and (fact.get("patient_text") or fact.get("text"))
                     and not _RECORD_MANAGEMENT.search(fact.get("patient_text") or fact.get("text"))),
                    "Your care team clarified this information. Open it to see what applies now.")
    body = body or "The published care information has changed."
    prefixes = {"result": "New test result", "appointment": "Appointment updated",
                "care": "Care information updated", "message": "Message from your care team",
                "correction": "Care information corrected"}
    prefix = prefixes.get(kind, "New information")
    if kind == "appointment" and activity.get("status") == "cancelled":
        prefix = "Appointment cancelled"
        title_base = re.sub(r"\s+(?:was\s+)?cancell?ed$", "", str(title_base), flags=re.I) or title_base
    elif kind == "appointment" and activity.get("status") in {"completed", "performed"}:
        prefix = "Appointment completed"
        # 前缀已经说“已完成”，名称里不再重复（“Nurse follow-up call completed”）。
        title_base = re.sub(r"(?:\s+(?:was\s+)?(?:completed|performed|done|booking|booked))+$", "", str(title_base), flags=re.I) or title_base
    elif kind == "appointment" and detail.get("type") == "added":
        prefix = "New appointment"
        title_base = re.sub(r"(?:\s+(?:was\s+)?(?:booked|booking))+$", "", str(title_base), flags=re.I) or title_base
    # 生成的名称偶尔把同一个词写两遍（“Doctor's appointment appointment”）。
    title_base = re.sub(r"\b(\w+)(?:\s+\1\b)+", r"\1", str(title_base), flags=re.I)
    from .appointment_phrases import generic_name
    # 还没有正式预约记录时名称只是通用的 “Booked appointment”，标题只说 “New appointment”。
    title = prefix if kind == "appointment" and str(title_base).strip() == generic_name() else f"{prefix}: {title_base}"
    return title, str(body)


def _appointment_settled_text(fact: dict | None) -> str | None:
    """预约已完成或取消时的结构化说明；来源记录常只复述当初的预约内容。"""
    if not fact or fact.get("fact_type") != "appointment" or fact.get("status") not in {"completed", "performed", "cancelled"}:
        return None
    name = (fact.get("patient_title") or fact.get("activity_name") or "appointment").strip()
    name = re.sub(r"(?:\s+(?:booking|booked|appointment|completed|performed|cancell?ed))+\s*$", "", name, flags=re.I).strip() or "appointment"
    if not name[:2].isupper():
        name = name[0].lower() + name[1:]
    when = str(fact.get("performed_start") or fact.get("scheduled_start") or "")
    day = ""
    try:
        from zoneinfo import ZoneInfo
        if "T" in when:
            moment = datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/Helsinki"))
            day = f" on {moment:%A} {moment.day} {moment:%B %Y}"
        elif len(when) == 10:
            moment = datetime.fromisoformat(when)
            day = f" on {moment:%A} {moment.day} {moment:%B %Y}"
    except ValueError:
        day = ""
    if fact.get("status") == "cancelled":
        return f"Your {name}{day} was cancelled."
    return f"Your {name}{day} was completed."


def _appointment_moved(old: dict | None, new: dict | None) -> tuple[str, str] | None:
    """同一预约两次发布之间只改了时间时，按设计稿写成“原来几点，现在几点”（结构化时间，不经模型）。"""
    def appointment(group):
        rows = [fact for fact in (group or {}).get("facts", []) if fact.get("fact_type") == "appointment"
                and fact.get("status") not in {"cancelled", "completed", "performed"}]
        return rows[0] if len(rows) == 1 else None
    before, after = appointment(old), appointment(new)
    if not before or not after:
        return None
    start_before, start_after = str(before.get("scheduled_start") or ""), str(after.get("scheduled_start") or "")
    if len(start_before) < 16 or len(start_after) < 16 or start_before == start_after:
        return None
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("Europe/Helsinki")
        old_at = datetime.fromisoformat(start_before).astimezone(zone)
        new_at = datetime.fromisoformat(start_after).astimezone(zone)
    except ValueError:
        return None
    name = (after.get("patient_title") or after.get("activity_name") or "appointment").strip()
    # 记录标题常带“已约／已改期”字样（如 “Physician assessment booking changed”），只保留预约本身的名称。
    name = re.sub(r"(?:\s+(?:booking|booked|changed|rescheduled|moved|updated|time))+\s*$", "", name, flags=re.I).strip() or "appointment"
    day = lambda value: f"{value:%A} {value.day} {value:%B %Y}"
    if old_at.date() == new_at.date():
        return ("Appointment time changed",
                f"Your {name[0].lower() + name[1:]} on {day(new_at)} has moved from {old_at:%H:%M} to {new_at:%H:%M}.")
    return ("Appointment date changed",
            f"Your {name[0].lower() + name[1:]} has moved from {day(old_at)} at {old_at:%H:%M} to {day(new_at)} at {new_at:%H:%M}.")


_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


def _sentences(text: object) -> list[str]:
    return [" ".join(part.split()) for part in _SENTENCE_SPLIT.split(str(text or "")) if part.strip()]


def _revision_rows(source_refs, source_rows) -> list[tuple[dict, dict | None]]:
    """修订或更正类来源记录，和它所修订的前一版（同一记录身份、前一版编号）。"""
    rows = list(source_rows or [])
    result = []
    for key in source_refs:
        row = next((item for item in rows if item.get("key") == key), None)
        if not row or row.get("operation") not in {"amend", "correct"}:
            continue
        predecessor = next((item for item in rows if item.get("identity") == row.get("identity")
                            and item.get("revisionId") == row.get("predecessorRevisionId")
                            and item.get("key") != key), None)
        result.append((row, predecessor))
    return result


def _revision_is_wording_only(source_refs, old_facts, new_facts, source_rows, previous_view) -> bool:
    """修订只是把原记录写得更清楚，患者能依靠的内容没有变：不必通知患者。

    比较修订前后来源原文的句子（不比较模型每次重新提取的事实，同一句话每次的分类和措辞都可能不同）。
    改动句子里提取出的事实只要都属于“过程说明”（谁和谁讨论过）或复述已发布报告的结果，就算措辞补充；
    其余任何类型（说明、用药、预约、诊断、病情、症状等），或者找不到前一版原文，都按真正的更正通知患者。
    """
    revisions = _revision_rows(source_refs, source_rows)
    if not revisions or len(revisions) != len(source_refs):
        return False
    known_reports = set(((previous_view or {}).get("source_documents") or {}).keys())
    changed_old, changed_new = set(), set()
    for row, predecessor in revisions:
        new_content = (row.get("sourcePayload") or {}).get("content")
        old_content = ((predecessor or {}).get("sourcePayload") or {}).get("content")
        if not new_content or not old_content:
            return False
        before, after = set(_sentences(old_content)), set(_sentences(new_content))
        changed_old |= before - after
        changed_new |= after - before

    def in_changed(fact, changed, kept):
        quotes = [" ".join(str(quote).split()) for quote in fact.get("evidence_quotes") or [] if str(quote).strip()]
        return any(any(quote in sentence for sentence in changed) and not any(quote in sentence for sentence in kept)
                   for quote in quotes)

    def restatement(fact):
        if fact.get("fact_type") == "communication":
            return True
        events = fact.get("report_events") or []
        return (fact.get("fact_type") == "result" and bool(events)
                and all(event.get("report_reference") in known_reports for event in events))

    old_kept = set().union(*[set(_sentences(((p or {}).get("sourcePayload") or {}).get("content"))) for _, p in revisions]) - changed_old
    new_kept = set().union(*[set(_sentences((r.get("sourcePayload") or {}).get("content"))) for r, _ in revisions]) - changed_new
    touched = [fact for fact in new_facts or [] if in_changed(fact, changed_new, new_kept)]
    touched += [fact for fact in old_facts or [] if in_changed(fact, changed_old, old_kept)]
    return all(restatement(fact) for fact in touched)


def _revision_time(source_refs, source_rows) -> str | None:
    """修订实际发生的时间（修订生效或写成的时间），不是原记录里提到的日期。"""
    times = [row.get("revisionEffectiveAt") or row.get("authoredAt") for row, _ in _revision_rows(source_refs, source_rows)]
    return max((time for time in times if time), default=None)


def _notification_requires_patient_action(group: dict) -> bool:
    """Return true only for a still-current, source-backed patient task.

    Notification kind describes what changed; it does not establish who must
    do something. Reuse the same applicability predicates as My care so a
    completed appointment, historical correction, staff task, or waiting item
    cannot become an action reminder merely because of its notification kind.
    """
    from .instruction_applicability import (fact_is_conditional_patient_task,
                                            fact_is_current_patient_task)

    activities = list((group or {}).get("activities", {}).values())
    for fact in (group or {}).get("facts", []):
        contexts = []
        for activity in activities:
            if any(candidate.get("fact_id") == fact.get("fact_id")
                   for candidate in activity.get("facts", [])):
                contexts.append((activity.get("instruction_applicability", {}) or {}).get(
                    fact.get("fact_id"), {}))
        if not contexts:
            contexts = [{}]
        if any(fact_is_current_patient_task(fact, context)
               or fact_is_conditional_patient_task(fact, context)
               for context in contexts):
            return True
    return False


def _notification_candidates(previous: dict | None, current: dict, source_operations: dict[str, str],
                             source_rows: list[dict] | None = None) -> list[dict]:
    from .report_notifications import report_notification_changes, certified_notification_facts
    reports, consumed = report_notification_changes(previous, current, source_rows or [])
    arrangement_keys = {row.get("key") for row in source_rows or []
                        if ((row.get("sourcePayload") or {}).get("recordType") == "HospitalArrangement")}

    def residual_groups(view):
        groups = {}
        approved = certified_notification_facts(view, source_rows or [])
        source_only_ids = source_only_ids_in_view(view or {})
        eligible = [(activity, fact) for activity in _notification_activities(view).values()
                    for fact in _notification_facts(activity)
                    if not (fact.get("fact_id") in consumed or fact.get("fact_id") not in approved
                            or fact.get("fact_id") in source_only_ids)]

        def identity_of(fact):
            return fact.get("source_identity") or ["source-key", fact.get("source_key")]

        # 专门的预约记录（HospitalArrangement）里附带的准备事项和未接来电说明属于这次预约，
        # 与预约合成一条通知；否则一次改期会同时出现“预约更新”和“护理信息更新”两条。
        # 医生记录等普通文档里的其它内容不并入其中的预约。
        booking_identities = {_json(identity_of(fact)) for _, fact in eligible
                              if fact.get("fact_type") == "appointment"
                              and fact.get("source_key") in arrangement_keys}
        for activity, fact in eligible:
            identity = identity_of(fact)
            if fact.get("fact_type") == "communication":
                category = "message"
            elif ((fact.get("fact_type") == "appointment" and not _no_appointment(fact))
                  or _json(identity) in booking_identities):
                category = "appointment"
            else:
                category = "care"
            token = _json([identity, category])
            group = groups.setdefault(token, {"activity": activity, "activities": {}, "facts": [], "category": category})
            group["activities"][activity["id"]] = activity
            # 同一事实即使显示在两个活动中也只通知一次。
            if fact not in group["facts"]:
                group["facts"].append(fact)
        return groups

    def residual_fingerprint(group):
        if not group:
            return None
        ignored = {"fact_id", "source_key", "source_identity", "source_revision", "received_at",
                   "care_track", "care_track_title", "concept_keys", "patient_title", "patient_text",
                   "report_events", "report_events_verified"}
        return _digest(sorted({_json({key: value for key, value in fact.items() if key not in ignored})
                               for fact in group["facts"]}))

    from .presentation import _fact_patient_text

    before, after = residual_groups(previous), residual_groups(current)
    previous_activities = _notification_activities(previous)
    revising_keys = {row.get("key") for row in source_rows or []
                     if any(re.match(r"(?:updates|revises|supersedes|replaces|corrects)-", str(link.get("relation") or ""))
                            for link in row.get("links") or [])}
    # 新到的检验报告在 Pathway 和报告页里；Updates 只通知已发布报告的更正、补充或撤回。
    candidates = [{**item, "patient_update": item.get("kind") == "correction"} for item in reports]
    # 同一预约常由预约记录和医护文档各写一次；同一次发布中只为它发一条预约通知。
    appointment_by_activity: dict[tuple, tuple[str, dict]] = {}
    for token in sorted(set(before) | set(after)):
        old, new = before.get(token), after.get(token)
        if residual_fingerprint(old) == residual_fingerprint(new):
            continue
        group = new or old
        facts = group["facts"]
        original = group["activity"]
        activity_id = original.get("id")
        # 活动标题／摘要可能来自刚被消费的报告，只以剩余事实重新组织。
        # 一条通知只说一件主要的事：预约组以预约本身为主，其它组以记录中的第一项为主；
        # 其余内容只计数，完整内容留在详情页，不把所有小标题和原句拼进通知。
        # 预约组附带的准备事项属于同一预约，不计为“其它更新”。
        # 其它组的主项依次取诊断、医疗决定或结果、普通说明；背景和“如果……就……”
        # 的安全提示不作标题，以免把“紧急情况拨打112”当成这次更新的重点。
        def headline_rank(fact):
            fact_type = fact.get("fact_type")
            tier = (0 if fact_type == "diagnosis" else
                    1 if fact_type in {"order", "outcome", "result", "procedure", "medication", "care_transition"} else
                    2 if fact_type == "instruction" and fact.get("status") != "conditional" else 3)
            return (tier, 0 if fact.get("patient_title") else 1)
        # 预约已完成或取消时，通知以说明这个结果的那条记录为主，而不是当初的预约内容。
        appointment_facts = [fact for fact in facts if group["category"] == "appointment"
                             and fact.get("fact_type") == "appointment"]
        settled = [fact for fact in appointment_facts if fact.get("status") in {"completed", "performed", "cancelled"}]
        primary = (settled or appointment_facts or [None])[-1 if settled else 0] or min(facts, key=headline_rank)
        primary_title = primary.get("patient_title") or primary.get("activity_name") or "Care information"
        # 同一份记录里的几个不同预约都要让患者看到，不能只提第一个。
        appointments = [fact for fact in facts if group["category"] == "appointment"
                        and fact.get("fact_type") == "appointment"]
        body_text = " ".join(dict.fromkeys(text for text in (_fact_patient_text(fact) for fact in appointments) if text))             if len(appointments) > 1 else _fact_patient_text(primary)
        if len(appointments) > 1:
            primary_title += f" and {len(appointments) - 1} other appointment{'s' if len(appointments) > 2 else ''}"
        if group["category"] == "appointment":
            # 名称表里有的预约：名称和正文都由状态加句式生成；同一次预约的几条记录不算“其它预约”。
            from .appointment_phrases import arrangement_fact, arrangement_state, generic_name, notification_text
            # 预约记录还没到、只有医护文档里提到预约时，名称用名称表里的通用名，不用 AI 起的名字，
            # 也不按 AI 拆出的活动条数说“另外几个预约”（同一次就诊常被拆成两条）。
            # 有预约记录但名称表里还没有这种服务时，保持原来的显示。
            if not any(arrangement_fact(row) for row in group["activities"].values()):
                primary_title = generic_name()
            states = {}
            for candidate_activity in group["activities"].values():
                state = arrangement_state(candidate_activity, (current or {}).get("as_of"))
                if state:
                    states[state["arrangement_id"]] = state
            covered = all(fact.get("fact_type") != "appointment" or any(
                fact in (activity_row.get("facts") or []) and arrangement_state(activity_row, (current or {}).get("as_of"))
                for activity_row in group["activities"].values()) for fact in facts)
            if len(states) == 1 and covered:
                state = next(iter(states.values()))
                primary_title, body_text = notification_text(state)
                if state["status"] in {"completed", "cancelled"}:
                    primary = {**primary, "status": state["status"]}
        medication = None
        if group["category"] != "appointment":
            # 随附结构化用药医嘱的更新：名称取名称表，正文是这次发布时的状态句和剂量句，与页面同一套句式。
            from .medication_phrases import medication_state, phrase_lines as medication_lines, requests_in, step_name
            requests = {request["requestId"]: (request, fact.get("source_key"))
                        for fact in facts for request in requests_in(fact)}
            if len(requests) == 1:
                request, source_key = next(iter(requests.values()))
                medication = medication_state(request, source_key, (current or {}).get("as_of"))
            if medication:
                lines = medication_lines(medication)
                primary_title, body_text = step_name(), " ".join([*lines["summary"], lines["dose"][0]])
        message = None
        if group["category"] != "appointment" and not medication and new is not None:
            # 来源只有一条写给患者的消息：通知和页面用同一句固定说明，不再用 AI 对消息的改写。
            from .message_phrases import message_document, phrase_lines as message_lines
            keys = {fact.get("source_key") for fact in facts if fact.get("source_key")}
            if len(keys) == 1:
                document = message_document(((current or {}).get("source_documents") or {}).get(next(iter(keys))))
                message = message_lines(document) if document else None
            if message:
                group = {**group, "category": "message"}
                primary_title, body_text = message["title"], message["summary"]
        # 用户 2026-12-08：“and N other updates” 说不清改了什么，标题只写主要的一项，其余在详情里。
        activity = {"id": activity_id, "activity_type": {"appointment": "appointment", "message": "contact", "care": "care"}[group["category"]],
                    "title": primary_title,
                    # 与患者页面同一套文字：已核对的患者版优先，否则只做确定性的患者语言整理。
                    "text": body_text or "",
                    "status": primary.get("status"),
                    "facts": facts,
                    "source_keys": sorted({fact["source_key"] for fact in facts if fact.get("source_key")})}
        detail = {"type": "added" if old is None else "removed" if new is None else "updated",
                  "source_keys": activity["source_keys"]}
        if (detail["type"] == "added" and group["category"] == "appointment"
                and any(fact.get("fact_type") == "appointment"
                        for previous_id in group["activities"]
                        for fact in _notification_facts(previous_activities.get(previous_id)))):
            # 另一份记录第一次写到已经通知过的同一预约：对患者是预约更新，不是新预约。
            detail["type"] = "updated"
        source_refs = activity["source_keys"]
        # A notification without a source-backed target cannot be explained to a patient.
        if not source_refs:
            continue
        if (detail["type"] == "added" and group["category"] == "appointment" and previous is None
                and not _appointment_ahead(appointments or [primary], (current or {}).get("as_of"))
                and not any(fact.get("status") in {"completed", "performed", "cancelled"} for fact in appointments)):
            # 病人的第一次发布（如整份导入）只宣布确定在将来的预约；没有时间或已过去的是历史。
            continue
        if (detail["type"] == "added" and group["category"] == "appointment"
                and _appointment_before(appointments or [primary], (current or {}).get("as_of"))
                and not any(fact.get("status") in {"completed", "performed", "cancelled"} for fact in appointments)):
            # 一次导入里时间早于这一版内容的“已约”预约是历史，不是新预约；不发“New appointment”。
            continue
        kind, activity_type = _notification_kind(detail, activity, source_operations)
        target = _notification_target(kind, {**activity, "facts": []}, activity_type)
        if target is None:
            continue
        action_label = None
        expected_ids = {fact["fact_id"] for fact in facts if fact.get("fact_id")}
        published_events = ((current if new else previous) or {}).get("patient_content", {}).get("events", [])
        matches = [event for event in published_events if expected_ids and expected_ids.issubset(set(event.get("fact_ids") or []))
                   and set(source_refs).issubset(set(event.get("source_keys") or []))]
        if len(matches) == 1:
            event = matches[0]
            target = ("history", _json({"type": "patient-event", "event_id": event["event_id"],
                                       "event_revision": event.get("event_revision")}))
            action_label = "View care record"
        elif len(group["activities"]) > 1:
            # 多对象聚合必须指完整记录；不能假装第一张活动包含所有安排。
            target = ("history", "source-history:" + _digest(source_refs)[:24])
            action_label = "View care history"
        title, body = _notification_text(detail, activity, kind)
        if message:
            title = message["title"]  # “Message from your nurse” 本身已说明是消息，不再加前缀
        moved =_appointment_moved(old, new) if group["category"] == "appointment" else None
        if moved:
            title, body = moved
        elif kind == "appointment" and new is not None:
            settled_fact = primary if primary.get("status") in {"completed", "performed", "cancelled"} else (
                {**primary, "status": activity.get("status")} if activity.get("status") in {"completed", "performed", "cancelled"} else primary)
            settled = _appointment_settled_text(settled_fact)
            if settled and not re.search(r"\b(?:complet\w*|performed|collected|took place|was done|cancell?ed)\b", body or "", re.I):
                body = settled
        priority = "action_needed" if _notification_requires_patient_action(group) else "routine"
        # 用户 2026-12-08：患者的 Updates 只放两类——医护发来的消息，和已发布信息的变更
        # （预约改期、更正、取消，医院系统发来的新预约，病历或结果更正）。
        # 新增的普通护理信息、首次出现的预约、预约已完成，都已在 Pathway 里，不另发通知。
        hospital_key = ((current or {}).get("hospital_change") or {}).get("source_key")
        operations = {source_operations.get(key) for key in source_refs}
        if message:
            patient_update = True
        elif group["category"] == "appointment":
            # 预约记录常以修订方式标记“已完成”；已完成不是变更。
            patient_update = activity.get("status") not in {"completed", "performed"} and (
                bool(moved) or bool(hospital_key and hospital_key in source_refs) or (
                    old is not None and (activity.get("status") == "cancelled"
                                         or bool(operations & {"correct", "amend", "cancel"}))))
        else:
            # 更正类，或者来源记录自己写明是在更新／取代先前记录（如医生更新诊断）。
            patient_update = kind == "correction" or (kind != "message" and bool(set(source_refs) & revising_keys))
            if patient_update and kind == "correction" and detail["type"] == "updated" and _revision_is_wording_only(
                    source_refs, (old or {}).get("facts"), (new or {}).get("facts"), source_rows, previous):
                # 修订只补清楚了措辞或引用（如写明讨论的是哪份报告），患者能看到和依靠的内容没变：只留记录，不进 Updates。
                patient_update = False
        occurred_at = next((fact.get(key) for fact in facts for key in
                            ("occurred_at", "clinical_time", "scheduled_start", "performed_start")
                            if fact.get(key)), None)
        if kind == "correction":
            occurred_at = _revision_time(source_refs, source_rows) or occurred_at
        event_id = "source-update:" + _digest(token)[:24]
        content = {"event_id": event_id, "kind": kind, "title": title, "body": body,
                   "facts": residual_fingerprint(group), "removed": new is None}
        candidate = {"event_id": event_id, "kind": kind, "priority": priority,
                           "title": title, "body": body,
                           "action_label": action_label or {"reports": "View test result", "appointments": "View appointment",
                                             "care": "View care information", "contact": "View message",
                                             "history": "View details"}[target[0]],
                           "target_route": target[0], "target_identity": target[1],
                           "occurred_at": occurred_at, "source_refs": source_refs,
                           "content_digest": _digest(content),
                           "supersedes_event_id": event_id,
                           "appointment_slot": _appointment_slot(facts) if group["category"] == "appointment" else None,
                           "patient_update": patient_update}
        if group["category"] == "appointment" and new is not None and len(group["activities"]) == 1:
            key = tuple(group["activities"])
            moment = max((fact.get("received_at") or fact.get("authored_at") or "" for fact in facts), default="")
            earlier = appointment_by_activity.get(key)
            if earlier is not None:
                # 保留较新的说法，来源一并保留以便追溯。
                kept, dropped = (earlier[1], candidate) if earlier[0] > moment else (candidate, earlier[1])
                kept["source_refs"] = sorted(set(kept["source_refs"]) | set(dropped["source_refs"]))
                if kept is earlier[1]:
                    continue
                candidates.remove(dropped)
            appointment_by_activity[key] = (moment, candidate)
        candidates.append(candidate)
    # A single publication may contain many ordinary care activities. Showing
    # one unread item for every activity would make the notification centre
    # unusable, especially when a first diabetes pathway is shared. Keep
    # independent results, appointment changes and actions visible, and fold
    # routine care changes from this publication into one traceable summary.
    # 报告已有一条“结果更正”时，同一份报告附带的护理信息更正不再单独给患者看。
    # 报告的旧版本来源也算在内：更正后旧版本里的事实变化属于同一次结果更正。
    report_refs = {key for item in candidates if item["event_id"].startswith("report-change:") and item.get("patient_update")
                   for key in [*item["source_refs"],
                               *(json.loads(item["target_identity"]).get("previous_source_keys") or [])]}
    for item in candidates:
        if (not item["event_id"].startswith("report-change:") and item.get("patient_update")
                and item.get("kind") != "message" and report_refs and set(item["source_refs"]) <= report_refs):
            item["patient_update"] = False
    # 要给患者看的变更（如医生更新诊断）单独保留，不并进汇总。
    routine = [item for item in candidates if item["kind"] == "care" and item["priority"] == "routine"
               and not item.get("patient_update")]
    if len(routine) > 2:
        source_refs = sorted({key for item in routine for key in item["source_refs"]})
        occurred_at = max((item.get("occurred_at") or "" for item in routine), default=None) or None
        grouped = {
            "event_id": "publication-care-" + _digest(sorted(item["event_id"] for item in routine))[:24],
            "kind": "care",
            "priority": "routine",
            "title": "Your care information was updated",
            "body": f"{len(routine)} care steps were added or updated. Open your care history to see what was recorded.",
            "action_label": "View care history",
            "target_route": "history",
            "target_identity": "publication-care-" + _digest(sorted(item["event_id"] for item in routine))[:24],
            "occurred_at": occurred_at,
            "source_refs": source_refs,
            "patient_update": False,
        }
        grouped["content_digest"] = _digest({"summary": {key: grouped[key] for key in
            ("event_id", "kind", "title", "body", "target_route", "target_identity")},
            "changes": sorted(item["content_digest"] for item in routine)})
        candidates = [item for item in candidates if item not in routine]
        candidates.append(grouped)
    return candidates


class Store:
    def __init__(self, path: str | Path, *, patient_updates_only: bool = False):
        self.path = str(path)
        # 用户 2026-12-08：主服务的患者 Updates 只放医护消息和信息变更；底层通知照常生成并保存。
        self.patient_updates_only = patient_updates_only
        self._keeper = None
        self._uri = self.path == ":memory:"
        if self._uri:
            # Separate operation connections must still see the same in-memory DB.
            self.path = f"file:pathway-{uuid.uuid4().hex}?mode=memory&cache=shared"
            self._keeper = self._connect(check_same_thread=False)
        else:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS patients (
                    patient_id TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0,
                    history_completeness TEXT NOT NULL DEFAULT 'full',
                    view_json TEXT, view_revision INTEGER,
                    published_view_json TEXT, published_revision INTEGER,
                    published_proposal_id TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bindings (
                    system_id TEXT NOT NULL, source_patient_id TEXT NOT NULL,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    PRIMARY KEY (system_id, source_patient_id)
                );
                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    system_id TEXT NOT NULL, source_patient_id TEXT NOT NULL,
                    record_id TEXT NOT NULL, revision_id TEXT NOT NULL,
                    predecessor_id TEXT, source_key TEXT NOT NULL,
                    operation TEXT NOT NULL, envelope_json TEXT NOT NULL,
                    payload_digest TEXT NOT NULL, metadata_digest TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    UNIQUE (patient_id, system_id, source_patient_id, record_id, revision_id),
                    UNIQUE (patient_id, source_key)
                );
                CREATE TABLE IF NOT EXISTS aliases (
                    patient_id TEXT NOT NULL, source_key TEXT NOT NULL,
                    source_id INTEGER NOT NULL REFERENCES sources(id),
                    PRIMARY KEY (patient_id, source_key)
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    patient_id TEXT NOT NULL, delivery_id TEXT NOT NULL,
                    body_digest TEXT NOT NULL, request_json TEXT NOT NULL,
                    result_json TEXT NOT NULL, received_at TEXT NOT NULL,
                    PRIMARY KEY (patient_id, delivery_id)
                );
                CREATE TABLE IF NOT EXISTS delivery_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, patient_id TEXT NOT NULL,
                    delivery_id TEXT NOT NULL, received_at TEXT NOT NULL,
                    request_json TEXT NOT NULL, result_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_runs (
                    patient_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    scenario_id TEXT,
                    next_delivery_index INTEGER NOT NULL DEFAULT 0,
                    inflight_delivery_index INTEGER,
                    phase TEXT NOT NULL DEFAULT 'idle',
                    error TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_branches (
                    branch_patient_id TEXT PRIMARY KEY,
                    source_patient_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    scenario_id TEXT NOT NULL,
                    base_publication_id TEXT NOT NULL,
                    base_revision INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_step_receipts (
                    patient_id TEXT NOT NULL, run_id TEXT NOT NULL, step_index INTEGER NOT NULL,
                    receipt_json TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY (patient_id,run_id,step_index)
                );
                CREATE TABLE IF NOT EXISTS persistent_issues (
                    patient_id TEXT NOT NULL, issue_digest TEXT NOT NULL,
                    issue_json TEXT NOT NULL, PRIMARY KEY (patient_id, issue_digest)
                );
                CREATE TABLE IF NOT EXISTS extraction_cache (
                    cache_key TEXT PRIMARY KEY, extraction_json TEXT NOT NULL,
                    metrics_json TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_extractions (
                    patient_id TEXT NOT NULL, source_key TEXT NOT NULL,
                    cache_key TEXT NOT NULL, PRIMARY KEY (patient_id, source_key)
                );
                CREATE TABLE IF NOT EXISTS calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, patient_id TEXT,
                    metrics_json TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS patient_contact_requests (
                    request_id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    route_id TEXT NOT NULL,
                    service_name TEXT NOT NULL,
                    activity_id TEXT,
                    message TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'requested',
                    source_keys_json TEXT NOT NULL,
                    report_context_json TEXT,
                    medication_context_json TEXT,
                    created_at TEXT NOT NULL,
                    handled_at TEXT
                );
                CREATE TABLE IF NOT EXISTS view_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    revision INTEGER NOT NULL, view_json TEXT NOT NULL,
                    saved_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pathway_proposals (
                    proposal_id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    source_revision INTEGER NOT NULL,
                    base_published_revision INTEGER,
                    view_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    decided_at TEXT,
                    decision_note TEXT,
                    reviewer TEXT
                );
                CREATE TABLE IF NOT EXISTS published_view_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    source_revision INTEGER NOT NULL,
                    proposal_id TEXT NOT NULL,
                    view_json TEXT NOT NULL,
                    published_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS published_report_lineage (
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    snapshot_id INTEGER NOT NULL REFERENCES published_view_snapshots(id) ON DELETE CASCADE,
                    report_id TEXT NOT NULL,
                    source_identity_json TEXT NOT NULL,
                    report_revision TEXT NOT NULL,
                    predecessor_revision TEXT,
                    source_evidence_json TEXT NOT NULL,
                    certification_version TEXT NOT NULL,
                    PRIMARY KEY(patient_id,snapshot_id,report_id)
                );
                CREATE TABLE IF NOT EXISTS proposal_edits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    proposal_id TEXT NOT NULL REFERENCES pathway_proposals(proposal_id),
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    activity_id TEXT NOT NULL,
                    field TEXT NOT NULL DEFAULT 'title',
                    old_title TEXT NOT NULL,
                    new_title TEXT NOT NULL,
                    source_quote TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    editor TEXT NOT NULL,
                    edited_at TEXT NOT NULL,
                    target_type TEXT NOT NULL DEFAULT 'activity',
                    target_id TEXT NOT NULL DEFAULT '',
                    field_path TEXT NOT NULL DEFAULT '',
                    base_copy_revision INTEGER,
                    evidence_refs_json TEXT NOT NULL DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS patient_notifications (
                    notification_id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    kind TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    action_label TEXT NOT NULL,
                    publication_id TEXT NOT NULL,
                    publication_version,
                    event_id TEXT NOT NULL,
                    target_route TEXT NOT NULL,
                    target_identity TEXT NOT NULL,
                    occurred_at TEXT,
                    available_at TEXT NOT NULL,
                    source_refs_json TEXT NOT NULL,
                    supersedes_id TEXT,
                    audience TEXT NOT NULL DEFAULT 'patient',
                    content_digest TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(patient_id, event_id, content_digest)
                );
                CREATE TABLE IF NOT EXISTS patient_notification_reads (
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    notification_id TEXT NOT NULL REFERENCES patient_notifications(notification_id),
                    read_at TEXT NOT NULL,
                    PRIMARY KEY(patient_id, notification_id)
                );
                CREATE TABLE IF NOT EXISTS patient_preferences (
                    patient_id TEXT PRIMARY KEY,
                    language TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS source_patient ON sources(patient_id);
                CREATE INDEX IF NOT EXISTS call_patient ON calls(patient_id);
                CREATE INDEX IF NOT EXISTS contact_patient ON patient_contact_requests(patient_id, created_at);
                CREATE INDEX IF NOT EXISTS snapshot_patient ON view_snapshots(patient_id);
                CREATE INDEX IF NOT EXISTS proposal_patient ON pathway_proposals(patient_id, status, created_at);
                CREATE INDEX IF NOT EXISTS published_snapshot_patient ON published_view_snapshots(patient_id, id);
                CREATE INDEX IF NOT EXISTS report_lineage_patient ON published_report_lineage(patient_id,report_id,snapshot_id);
                CREATE UNIQUE INDEX IF NOT EXISTS report_lineage_evidence ON published_report_lineage(
                    patient_id,report_id,report_revision,source_evidence_json,certification_version);
                CREATE INDEX IF NOT EXISTS notification_patient ON patient_notifications(patient_id, available_at DESC);
                CREATE INDEX IF NOT EXISTS notification_reads_patient ON patient_notification_reads(patient_id, read_at);
            """)
            patient_columns = {row[1] for row in db.execute("PRAGMA table_info(patients)")}
            for name, declaration in (
                ("published_view_json", "TEXT"),
                ("published_revision", "INTEGER"),
                ("published_proposal_id", "TEXT"),
            ):
                if name not in patient_columns:
                    db.execute(f"ALTER TABLE patients ADD COLUMN {name} {declaration}")
            proposal_columns = {row[1] for row in db.execute("PRAGMA table_info(pathway_proposals)")}
            if "reviewer" not in proposal_columns:
                db.execute("ALTER TABLE pathway_proposals ADD COLUMN reviewer TEXT")
            contact_columns = {row[1] for row in db.execute("PRAGMA table_info(patient_contact_requests)")}
            if "report_context_json" not in contact_columns:
                db.execute("ALTER TABLE patient_contact_requests ADD COLUMN report_context_json TEXT")
            if "medication_context_json" not in contact_columns:
                db.execute("ALTER TABLE patient_contact_requests ADD COLUMN medication_context_json TEXT")
            edit_columns = {row[1] for row in db.execute("PRAGMA table_info(proposal_edits)")}
            if "field" not in edit_columns:
                db.execute("ALTER TABLE proposal_edits ADD COLUMN field TEXT NOT NULL DEFAULT 'title'")
            if "note" not in edit_columns:
                db.execute("ALTER TABLE proposal_edits ADD COLUMN note TEXT NOT NULL DEFAULT ''")
            for name, declaration in (
                ("target_type", "TEXT NOT NULL DEFAULT 'activity'"),
                ("target_id", "TEXT NOT NULL DEFAULT ''"),
                ("field_path", "TEXT NOT NULL DEFAULT ''"),
                ("base_copy_revision", "INTEGER"),
                ("evidence_refs_json", "TEXT NOT NULL DEFAULT '[]'"),
            ):
                if name not in edit_columns:
                    db.execute(f"ALTER TABLE proposal_edits ADD COLUMN {name} {declaration}")
            db.execute("UPDATE proposal_edits SET target_id=activity_id WHERE target_id=''")
            db.execute("UPDATE proposal_edits SET field_path=field WHERE field_path=''")
            notification_columns = {row[1] for row in db.execute("PRAGMA table_info(patient_notifications)")}
            if "case_shared_at" not in notification_columns:
                db.execute("ALTER TABLE patient_notifications ADD COLUMN case_shared_at TEXT")
                # 演示病例的通知按病例里的时间显示“分享于”；旧行从各自发布版本的病例时钟补上。
                for row in db.execute("""SELECT DISTINCT notification.publication_id, snapshot.view_json
                        FROM patient_notifications notification
                        JOIN published_view_snapshots snapshot
                          ON snapshot.patient_id=notification.patient_id AND snapshot.proposal_id=notification.publication_id""").fetchall():
                    try:
                        shared = _case_shared_at(json.loads(row[1]))
                    except (TypeError, ValueError):
                        shared = None
                    if shared:
                        db.execute("UPDATE patient_notifications SET case_shared_at=? WHERE publication_id=?", (shared, row[0]))
            if "appointment_slot" not in notification_columns:
                db.execute("ALTER TABLE patient_notifications ADD COLUMN appointment_slot TEXT")
                # 旧预约通知从各自发布版本里的目标活动补上预约时间，用于把同一预约的通知归在一起。
                views = {}
                for row in db.execute("""SELECT notification.notification_id, notification.publication_id,
                        notification.target_identity, snapshot.view_json
                        FROM patient_notifications notification
                        JOIN published_view_snapshots snapshot
                          ON snapshot.patient_id=notification.patient_id AND snapshot.proposal_id=notification.publication_id
                        WHERE notification.target_route='appointments'""").fetchall():
                    try:
                        view = views.setdefault(row[1], json.loads(row[3]))
                    except (TypeError, ValueError):
                        continue
                    activity = next((item for track in view.get("tracks", []) for item in track.get("activities", [])
                                     if item.get("id") == row[2]), None)
                    slot = _appointment_slot((activity or {}).get("facts", []))
                    if slot:
                        db.execute("UPDATE patient_notifications SET appointment_slot=? WHERE notification_id=?", (slot, row[0]))
            demo_columns = {row[1] for row in db.execute("PRAGMA table_info(demo_runs)")}
            for name in ("queue_version", "queue_fingerprint", "inflight_attempt_id"):
                if name not in demo_columns:
                    db.execute(f"ALTER TABLE demo_runs ADD COLUMN {name} TEXT")

    def _connect(self, *, check_same_thread=True):
        db = sqlite3.connect(self.path, timeout=30, uri=self._uri, check_same_thread=check_same_thread)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=30000")
        if not self._uri:
            db.execute("PRAGMA journal_mode=WAL")
        return db

    @contextmanager
    def _transaction(self):
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @contextmanager
    def _read(self):
        db = self._connect()
        try:
            # Multiple reads used to compute heads/issues share one snapshot.
            db.execute("BEGIN")
            yield db
        finally:
            db.close()

    @staticmethod
    def _ensure_patient(db, patient_id):
        if not patient_id:
            raise ValueError("patient_id must not be empty")
        now = _now()
        db.execute("INSERT OR IGNORE INTO patients(patient_id,created_at,updated_at) VALUES(?,?,?)", (patient_id, now, now))

    def bind_patients(self, patient_id: str, bindings: list[dict]) -> None:
        """Add explicit mappings atomically; an established mapping is immutable."""
        with self._transaction() as db:
            self._ensure_patient(db, patient_id)
            for binding in bindings:
                if hasattr(binding, "model_dump"):
                    binding = binding.model_dump()
                target = binding.get("patientId", patient_id)
                if target != patient_id:
                    raise ValueError("A patient binding must name the requested patient")
                system = binding["systemId"]
                source_patient = binding["sourcePatientId"]
                if not system or not source_patient:
                    raise ValueError("Source patient identity must not be empty")
                old = db.execute("SELECT patient_id FROM bindings WHERE system_id=? AND source_patient_id=?", (system, source_patient)).fetchone()
                if old and old["patient_id"] != patient_id:
                    branch = db.execute("SELECT source_patient_id FROM demo_branches WHERE branch_patient_id=?",
                                        (patient_id,)).fetchone()
                    if not branch or branch["source_patient_id"] != old["patient_id"]:
                        raise ValueError("Source patient identity is already bound to another patient")
                    continue
                db.execute("INSERT OR IGNORE INTO bindings VALUES(?,?,?)", (system, source_patient, patient_id))

    @staticmethod
    def _rewrite_branch_patient_ids(value, source_patient_id: str, branch_patient_id: str):
        if isinstance(value, dict):
            return {key: (branch_patient_id if key in {"patient_id", "patientId"} and item == source_patient_id
                          else Store._rewrite_branch_patient_ids(item, source_patient_id, branch_patient_id))
                    for key, item in value.items()}
        if isinstance(value, list):
            return [Store._rewrite_branch_patient_ids(item, source_patient_id, branch_patient_id) for item in value]
        return value

    def create_change_branch(self, source_patient_id: str, branch_patient_id: str,
                             case_id: str, scenario_id: str, expected_publication: dict,
                             required_source_refs: list[dict] | None = None,
                             initial_demo_run: dict | None = None) -> dict:
        """Fork only the exact evidence represented by a confirmed publication."""
        from .source_coverage import manifest_digest

        with self._transaction() as db:
            source = db.execute("SELECT * FROM patients WHERE patient_id=?", (source_patient_id,)).fetchone()
            if not source or not source["published_view_json"]:
                raise ValueError("Publish the patient pathway before starting a change simulation.")
            source_view = json.loads(source["published_view_json"])
            current_publication = self._published_ref_db(db, source_patient_id)
            if current_publication != expected_publication:
                raise ValueError("The published pathway changed. Refresh it before starting a change simulation.")
            if source["published_revision"] is None:
                raise ValueError("The published source revision is unavailable.")
            manifest = ((source_view.get("source_state") or {}).get("manifest") or {})
            manifest_entries = manifest.get("entries")
            if not isinstance(manifest_entries, list) or not manifest_entries:
                raise ValueError("This published pathway has no verifiable source history to copy.")
            source_tokens = set()
            for entry in manifest_entries:
                ref = entry.get("source_ref") if isinstance(entry, dict) else None
                identity = (ref or {}).get("source_identity") if isinstance(ref, dict) else None
                if (not isinstance(ref, dict) or not isinstance(identity, list) or len(identity) != 3
                        or not ref.get("source_key") or not ref.get("source_revision")):
                    raise ValueError("The published source history is incomplete. Refresh it before branching.")
                source_tokens.add((ref["source_key"], tuple(identity), ref["source_revision"]))
            for ref in required_source_refs or []:
                identity = ref.get("source_identity")
                if (not isinstance(identity, list) or len(identity) != 3
                        or not ref.get("source_key") or not ref.get("source_revision")):
                    raise ValueError("The appointment revision needed by this change is incomplete.")
                source_tokens.add((ref["source_key"], tuple(identity), ref["source_revision"]))
            rows = list(db.execute("SELECT * FROM sources WHERE patient_id=? ORDER BY id", (source_patient_id,)))
            row_tokens = {(row["source_key"], (row["system_id"], row["source_patient_id"], row["record_id"]),
                           row["revision_id"]): row for row in rows}
            if any(token not in row_tokens for token in source_tokens):
                raise ValueError("A source record needed by the published pathway is missing. The branch was not created.")
            if db.execute("SELECT 1 FROM patients WHERE patient_id=?", (branch_patient_id,)).fetchone():
                raise ValueError("This change branch already exists. Refresh and start a new branch.")

            branch_view = self._rewrite_branch_patient_ids(source_view, source_patient_id, branch_patient_id)
            branch_view["patient_id"] = branch_patient_id
            branch_manifest = (branch_view.setdefault("source_state", {}).get("manifest") or {})
            branch_manifest["patient_id"] = branch_patient_id
            content = branch_view.get("patient_content")
            if isinstance(content, dict):
                content["patient_id"] = branch_patient_id
                content["source_manifest_digest"] = manifest_digest(branch_manifest)

            branch_publication_id = str(uuid.uuid4())
            published_at_row = db.execute("SELECT published_at FROM published_view_snapshots WHERE patient_id=? AND proposal_id=? ORDER BY id DESC LIMIT 1",
                                          (source_patient_id, source["published_proposal_id"])).fetchone()
            published_at = published_at_row["published_at"] if published_at_row else _now()
            db.execute("INSERT INTO patients(patient_id,revision,history_completeness,view_json,view_revision,published_view_json,published_revision,published_proposal_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (branch_patient_id, source["published_revision"], source["history_completeness"], _json(branch_view),
                 source["published_revision"], _json(branch_view), source["published_revision"], branch_publication_id,
                 published_at, published_at))
            db.execute("INSERT INTO demo_branches VALUES(?,?,?,?,?,?,?)",
                (branch_patient_id, source_patient_id, case_id, scenario_id,
                 current_publication["publication_id"], source["published_revision"], _now()))

            for token in source_tokens:
                row = row_tokens[token]
                cursor = db.execute("INSERT INTO sources(patient_id,system_id,source_patient_id,record_id,revision_id,predecessor_id,source_key,operation,envelope_json,payload_digest,metadata_digest,received_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (branch_patient_id, row["system_id"], row["source_patient_id"], row["record_id"], row["revision_id"],
                     row["predecessor_id"], row["source_key"], row["operation"], row["envelope_json"],
                     row["payload_digest"], row["metadata_digest"], row["received_at"]))
                db.execute("INSERT INTO aliases VALUES(?,?,?)", (branch_patient_id, row["source_key"], cursor.lastrowid))
                extraction = db.execute("SELECT cache_key FROM source_extractions WHERE patient_id=? AND source_key=?",
                                        (source_patient_id, row["source_key"])).fetchone()
                if extraction:
                    db.execute("INSERT INTO source_extractions VALUES(?,?,?)",
                        (branch_patient_id, row["source_key"], extraction["cache_key"]))

            db.execute("INSERT INTO pathway_proposals(proposal_id,patient_id,source_revision,base_published_revision,view_json,status,created_at,decided_at,decision_note,reviewer) VALUES(?,?,?,?,?,'approved',?,?,?,?)",
                (branch_publication_id, branch_patient_id, source["published_revision"], None,
                 _json(branch_view), published_at, published_at, "Baseline copied for a change simulation.", "demo_branch"))
            db.execute("INSERT INTO view_snapshots(patient_id,revision,view_json,saved_at) VALUES(?,?,?,?)",
                (branch_patient_id, source["published_revision"], _json(branch_view), published_at))
            snapshot = db.execute("INSERT INTO published_view_snapshots(patient_id,source_revision,proposal_id,view_json,published_at) VALUES(?,?,?,?,?)",
                (branch_patient_id, source["published_revision"], branch_publication_id, _json(branch_view), published_at))
            self._record_report_lineage_db(db, branch_patient_id, snapshot.lastrowid, branch_view)

            if (initial_demo_run is None or initial_demo_run.get("patient_id") != branch_patient_id
                    or initial_demo_run.get("case_id") != case_id or initial_demo_run.get("mode") != "change_branch"
                    or initial_demo_run.get("scenario_id") != scenario_id
                    or not self._save_demo_run_db(db, initial_demo_run)):
                raise ValueError("The separate change preview could not be initialized. No branch was created.")

            if source["published_proposal_id"]:
                edits = list(db.execute("SELECT * FROM proposal_edits WHERE patient_id=? AND proposal_id=?",
                    (source_patient_id, source["published_proposal_id"])))
                columns = ("proposal_id", "patient_id", "activity_id", "field", "old_title", "new_title", "source_quote",
                    "note", "editor", "edited_at", "target_type", "target_id", "field_path", "base_copy_revision", "evidence_refs_json")
                for edit in edits:
                    values = {key: edit[key] for key in columns if key in edit.keys()}
                    values.update(proposal_id=branch_publication_id, patient_id=branch_patient_id)
                    ordered = [key for key in columns if key in values]
                    db.execute(f"INSERT INTO proposal_edits({','.join(ordered)}) VALUES({','.join('?' for _ in ordered)})",
                        tuple(values[key] for key in ordered))

            for issue in db.execute("SELECT issue_digest,issue_json FROM persistent_issues WHERE patient_id=?", (source_patient_id,)):
                db.execute("INSERT INTO persistent_issues VALUES(?,?,?)", (branch_patient_id, issue["issue_digest"], issue["issue_json"]))

            return {"patient_id": branch_patient_id, "source_patient_id": source_patient_id,
                "case_id": case_id, "scenario_id": scenario_id, "base_publication_id": current_publication["publication_id"],
                "base_revision": source["published_revision"], "created_at": _now()}

    def demo_branch(self, branch_patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT * FROM demo_branches WHERE branch_patient_id=?", (branch_patient_id,)).fetchone()
            return dict(row) if row else None

    def list_demo_branches(self, source_patient_id: str) -> list[dict]:
        with self._read() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM demo_branches WHERE source_patient_id=? ORDER BY created_at DESC", (source_patient_id,))]

    @staticmethod
    def _rows(db, patient_id):
        return list(db.execute("SELECT * FROM sources WHERE patient_id=? ORDER BY id", (patient_id,)))

    @staticmethod
    def _heads(rows):
        groups = defaultdict(list)
        for row in rows:
            groups[(row["system_id"], row["source_patient_id"], row["record_id"])].append(row)
        heads = []
        for group in groups.values():
            replaced = {row["predecessor_id"] for row in group if row["predecessor_id"]}
            heads.extend(row for row in group if row["revision_id"] not in replaced)
        return heads, groups

    @classmethod
    def _issues(cls, db, patient_id):
        rows = cls._rows(db, patient_id)
        heads, groups = cls._heads(rows)
        issues = [json.loads(row[0]) for row in db.execute("SELECT issue_json FROM persistent_issues WHERE patient_id=?", (patient_id,))]
        for identity, group in groups.items():
            versions = {row["revision_id"] for row in group}
            current = [row for row in heads if (row["system_id"], row["source_patient_id"], row["record_id"]) == identity]
            for row in group:
                if row["predecessor_id"] and row["predecessor_id"] not in versions:
                    issues.append({"code": "missing_predecessor", "source_key": row["source_key"], "revision_id": row["predecessor_id"], "message": "The identified predecessor revision has not been received."})
            if len(current) > 1:
                issues.append({"code": "revision_branch_conflict", "source_keys": sorted(row["source_key"] for row in current), "identity": list(identity), "message": "Several revision heads exist; source authority has not resolved them."})
        aliases = {row["source_key"]: row["source_id"] for row in db.execute("SELECT source_key,source_id FROM aliases WHERE patient_id=?", (patient_id,))}
        by_id = {row["id"]: row for row in rows}
        head_ids = {row["id"] for row in heads if row["operation"] != "retract"}
        for row in heads:
            if row["operation"] == "retract":
                continue
            envelope = json.loads(row["envelope_json"])
            for link in envelope["links"]:
                relation = link.get("relation", "")
                key = link.get("recordKey", link.get("sourceKey", link.get("targetKey")))
                if not key or relation not in {"requires", "disagrees-with", "forwarded-from"}:
                    continue
                target_id = aliases.get(key)
                if target_id is None:
                    issues.append({"code": "missing_reference", "source_key": row["source_key"], "target_key": key, "relation": relation, "message": "The explicitly linked source has not been received."})
                elif relation == "requires" and target_id not in head_ids:
                    target = by_id[target_id]
                    group = groups[(target["system_id"], target["source_patient_id"], target["record_id"])]
                    if not any(item["id"] in head_ids for item in group):
                        issues.append({"code": "inactive_reference", "source_key": row["source_key"], "target_key": key, "relation": relation, "message": "The required source is withdrawn and supplies no current support."})
                elif relation == "disagrees-with":
                    issues.append({"code": "source_disagreement", "source_key": row["source_key"], "target_key": key, "message": "The source explicitly records unresolved disagreement."})
        patient = db.execute("SELECT history_completeness FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        if patient and patient[0] == "latest_only":
            issues.append({"code": "history_incomplete", "message": "Only the latest available source history was imported; earlier knowledge states are unavailable."})
        unique = {_json(issue): issue for issue in issues}
        return [unique[key] for key in sorted(unique)]

    @staticmethod
    def _remember_issue(db, patient_id, issue):
        db.execute("INSERT OR IGNORE INTO persistent_issues VALUES(?,?,?)", (patient_id, _digest(issue), _json(issue)))

    @staticmethod
    def _lineage_cycle(rows, revision, predecessor):
        parents = {row["revision_id"]: row["predecessor_id"] for row in rows}
        parents[revision] = predecessor
        cursor, seen = revision, set()
        while cursor is not None and cursor in parents:
            if cursor in seen:
                return True
            seen.add(cursor)
            cursor = parents[cursor]
        return False

    def ingest(self, patient_id: str, delivery_id: str, received_at: str,
               sources: list[SourceEnvelope], mode: str = "incremental",
               history_completeness: str = "full", preserve_view: bool = False,
               processing_context: dict | None = None) -> dict:
        _timestamp(received_at)
        if not delivery_id:
            raise ValueError("delivery_id must not be empty")
        if mode not in {"incremental", "historical_import"} or history_completeness not in {"full", "latest_only"}:
            raise ValueError("Unknown import mode or history completeness")
        envelopes = [source if isinstance(source, SourceEnvelope) else SourceEnvelope.model_validate(source) for source in sources]
        body = {"received_at": received_at, "sources": [source.model_dump(mode="json") for source in envelopes], "mode": mode, "history_completeness": history_completeness}
        body_json, body_digest = _json(body), _digest(body)
        with self._transaction() as db:
            self._ensure_patient(db, patient_id)
            context = dict(processing_context or {})
            attempt_id = context.get("attempt_id") or str(uuid.uuid4())
            if context.get("run_id"):
                run = db.execute("SELECT * FROM demo_runs WHERE patient_id=?", (patient_id,)).fetchone()
                if (not run or run["run_id"] != context["run_id"]
                        or run["inflight_delivery_index"] != context.get("step_index")
                        or run["inflight_attempt_id"] != attempt_id):
                    raise ValueError("This processing attempt no longer owns the demo step.")
            if self._processing_attempt_db(db, patient_id, attempt_id):
                raise ValueError("A processing attempt cannot be reused; retry with a new attempt identity.")
            baseline = self._published_ref_db(db, patient_id)
            started_at = _now()
            before_issues = self._issues(db, patient_id)
            previous = db.execute("SELECT * FROM deliveries WHERE patient_id=? AND delivery_id=?", (patient_id, delivery_id)).fetchone()
            accepted, duplicate, rejected = [], [], []
            if previous:
                if previous["body_digest"] == body_digest:
                    old_result = json.loads(previous["result_json"])
                    duplicate = old_result["accepted_keys"] + old_result["duplicate_keys"]
                    rejected = old_result["rejected_keys"]
                else:
                    rejected = [source.key for source in envelopes]
                    self._remember_issue(db, patient_id, {"code": "delivery_payload_conflict", "delivery_id": delivery_id, "message": "One delivery identity was reused with a different body; the body was rejected."})
            else:
                for source in envelopes:
                    identity = source.identity
                    bound = db.execute("SELECT patient_id FROM bindings WHERE system_id=? AND source_patient_id=?", (identity.systemId, identity.sourcePatientId)).fetchone()
                    issue = None
                    branch = db.execute("SELECT source_patient_id FROM demo_branches WHERE branch_patient_id=?", (patient_id,)).fetchone()
                    inherited_binding = bool(bound and branch and branch["source_patient_id"] == bound[0])
                    if not bound or (bound[0] != patient_id and not inherited_binding):
                        issue = {"code": "unmapped_patient", "source_key": source.key, "message": "The source patient is not explicitly bound to this patient."}
                    data = source.model_dump(mode="json")
                    payload_digest = _digest(source.sourcePayload)
                    metadata = {key: value for key, value in data.items() if key not in {"key", "sourcePayload"}}
                    metadata_digest = _digest(metadata)
                    existing = db.execute("SELECT * FROM sources WHERE patient_id=? AND system_id=? AND source_patient_id=? AND record_id=? AND revision_id=?", (patient_id, *identity.token(), source.revisionId)).fetchone()
                    alias = db.execute("SELECT source_id FROM aliases WHERE patient_id=? AND source_key=?", (patient_id, source.key)).fetchone()
                    if issue is None and existing:
                        if existing["payload_digest"] != payload_digest:
                            issue = {"code": "revision_payload_conflict", "source_key": source.key, "revision_id": source.revisionId, "message": "An immutable source revision was received with different clinical payload."}
                        elif existing["metadata_digest"] != metadata_digest:
                            issue = {"code": "revision_metadata_conflict", "source_key": source.key, "revision_id": source.revisionId, "message": "An immutable source revision was received with different provenance or revision metadata."}
                        elif alias and alias[0] != existing["id"]:
                            issue = {"code": "source_key_conflict", "source_key": source.key, "message": "The source key already identifies a different revision."}
                        else:
                            db.execute("INSERT OR IGNORE INTO aliases VALUES(?,?,?)", (patient_id, source.key, existing["id"]))
                            duplicate.append(source.key)
                            continue
                    elif issue is None and alias:
                        issue = {"code": "source_key_conflict", "source_key": source.key, "message": "The source key already identifies a different revision."}
                    if issue is None:
                        lineage = list(db.execute("SELECT revision_id,predecessor_id FROM sources WHERE patient_id=? AND system_id=? AND source_patient_id=? AND record_id=?", (patient_id, *identity.token())))
                        if self._lineage_cycle(lineage, source.revisionId, source.predecessorRevisionId):
                            issue = {"code": "invalid_revision_lineage", "source_key": source.key, "message": "The predecessor relationship would create a revision cycle."}
                    if issue:
                        rejected.append(source.key)
                        self._remember_issue(db, patient_id, issue)
                        continue
                    cursor = db.execute("INSERT INTO sources(patient_id,system_id,source_patient_id,record_id,revision_id,predecessor_id,source_key,operation,envelope_json,payload_digest,metadata_digest,received_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (patient_id, *identity.token(), source.revisionId, source.predecessorRevisionId, source.key, source.operation, _json(data), payload_digest, metadata_digest, received_at))
                    db.execute("INSERT INTO aliases VALUES(?,?,?)", (patient_id, source.key, cursor.lastrowid))
                    accepted.append(source.key)
                if history_completeness == "latest_only" or mode == "historical_import":
                    db.execute("UPDATE patients SET history_completeness=? WHERE patient_id=?", (history_completeness, patient_id))
            issues = self._issues(db, patient_id)
            changed = bool(accepted) or issues != before_issues
            if changed and not preserve_view:
                # Withdraw the old view inside the very same source transaction.
                db.execute("UPDATE patients SET revision=revision+1,view_json=NULL,view_revision=NULL,updated_at=? WHERE patient_id=?", (_now(), patient_id))
            elif changed:
                # A review-mode delivery keeps the last confirmed patient view
                # visible while the new source revision is being reviewed.
                db.execute("UPDATE patients SET revision=revision+1,updated_at=? WHERE patient_id=?", (_now(), patient_id))
                db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE patient_id=? AND status='pending'", (_now(), patient_id))
            revision = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()[0]
            result = {"accepted_keys": accepted, "duplicate_keys": duplicate, "rejected_keys": rejected, "issues": issues, "revision": revision, "no_op": not changed}
            if not previous:
                db.execute("INSERT INTO deliveries VALUES(?,?,?,?,?,?)", (patient_id, delivery_id, body_digest, body_json, _json(result), received_at))
            accepted_keys = set(accepted + duplicate)
            targets, rejected_targets = [], []
            for source in envelopes:
                canonical = db.execute("SELECT s.envelope_json FROM aliases a JOIN sources s ON s.id=a.source_id WHERE a.patient_id=? AND a.source_key=?", (patient_id, source.key)).fetchone() if source.key in accepted_keys else None
                target = self._source_ref(json.loads(canonical[0])) if canonical else self._source_ref(source.model_dump(mode="json"))
                collection = targets if canonical else rejected_targets
                if target not in collection:
                    collection.append(target)
            processing = {**{key: value for key, value in context.items() if key not in {
                "status", "source_revision", "baseline_publication", "started_at", "completed_at", "read_results",
                "target_refs", "rejected_target_refs", "delivery_attempt_id", "proposal_id", "patient_id", "delivery_id"}},
                "patient_id": patient_id, "delivery_id": delivery_id,
                "attempt_id": attempt_id, "source_revision": revision,
                "baseline_publication": baseline, "started_at": started_at, "completed_at": None,
                "status": "processing", "target_refs": targets, "rejected_target_refs": rejected_targets,
                "read_results": [], "proposal_id": None}
            result["processing"] = processing
            cursor = db.execute("INSERT INTO delivery_attempts(patient_id,delivery_id,received_at,request_json,result_json) VALUES(?,?,?,?,?)", (patient_id, delivery_id, received_at, body_json, _json(result)))
            result["delivery_attempt_id"] = cursor.lastrowid
            processing["delivery_attempt_id"] = cursor.lastrowid
            db.execute("UPDATE delivery_attempts SET result_json=? WHERE id=?", (_json(result), cursor.lastrowid))
            return result

    def begin_scope_review(self, patient_id: str, source_revision: int,
                           baseline_publication: dict, review: dict) -> dict:
        """为已批准来源建立独立读取尝试；不插入新病历、不改变来源版本或演示游标。"""
        from .scope_review import VERSION
        from .source_coverage import source_ref
        with self._transaction() as db:
            patient = db.execute("SELECT revision,published_revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            if (not patient or patient["revision"] != source_revision or patient["published_revision"] != source_revision
                    or self._published_ref_db(db, patient_id) != baseline_publication):
                raise ValueError("The sources or confirmed pathway changed before instruction-context checking began.")
            if db.execute("SELECT 1 FROM pathway_proposals WHERE patient_id=? AND status='pending'", (patient_id,)).fetchone():
                raise ValueError("Review the waiting update before checking instruction context.")
            known = {_json(source_ref(row)) for row in self._source_history_db(db, patient_id)}
            targets = review.get("target_source_refs") or []
            if (review.get("version") != VERSION or not review.get("id") or not targets
                    or len({_json(ref) for ref in targets}) != len(targets)
                    or any(_json(source_ref(ref)) not in known for ref in targets)
                    or review.get("baseline_publication") != baseline_publication
                    or review.get("base_source_revision") != source_revision):
                raise ValueError("Instruction-context checking requires exact confirmed source targets.")
            started, attempt_id = _now(), str(uuid.uuid4())
            delivery_id = "scope-review:" + review["id"]
            processing = {"purpose": "scope_review", "scope_review_id": review["id"],
                "patient_id": patient_id, "delivery_id": delivery_id, "attempt_id": attempt_id,
                "source_revision": source_revision, "baseline_publication": baseline_publication,
                "started_at": started, "completed_at": None, "status": "processing",
                "target_refs": targets, "rejected_target_refs": [], "read_results": [], "proposal_id": None}
            result = {"revision": source_revision, "accepted_keys": [], "duplicate_keys": [],
                "rejected_keys": [], "no_op": True, "purpose": "scope_review", "processing": processing}
            request = {"purpose": "scope_review", "target_refs": targets, "scope_review_id": review["id"]}
            cursor = db.execute("INSERT INTO delivery_attempts(patient_id,delivery_id,received_at,request_json,result_json) VALUES(?,?,?,?,?)",
                (patient_id, delivery_id, started, _json(request), _json(result)))
            result["delivery_attempt_id"] = cursor.lastrowid
            processing["delivery_attempt_id"] = cursor.lastrowid
            db.execute("UPDATE delivery_attempts SET result_json=? WHERE id=?", (_json(result), cursor.lastrowid))
            return result

    def discard_scope_review(self, patient_id: str, delivery_attempt_id: int, attempt_id: str,
                             message: str) -> bool:
        """取消或基线冲突只结束本次后台尝试，不提交事实、待审页或演示进度。"""
        with self._transaction() as db:
            row = db.execute("SELECT result_json FROM delivery_attempts WHERE id=? AND patient_id=?",
                (delivery_attempt_id, patient_id)).fetchone()
            result = json.loads(row[0]) if row else {}
            processing = result.get("processing") or {}
            if (processing.get("purpose") != "scope_review" or processing.get("attempt_id") != attempt_id
                    or processing.get("status") != "processing"):
                return False
            successful = {_json(read["source_ref"]) for read in processing.get("read_results", [])
                          if read.get("outcome") == "facts"}
            failed = [ref for ref in processing.get("target_refs", []) if _json(ref) not in successful]
            processing.update(status="discarded", completed_at=_now(), error=message,
                targets_complete=not failed, failed_target_refs=failed)
            db.execute("UPDATE delivery_attempts SET result_json=? WHERE id=?", (_json(result), delivery_attempt_id))
            return True

    def current_sources(self, patient_id: str, include_inactive: bool = False) -> list[SourceEnvelope]:
        with self._read() as db:
            heads, _ = self._heads(self._rows(db, patient_id))
            return [SourceEnvelope.model_validate_json(row["envelope_json"]) for row in heads if include_inactive or row["operation"] != "retract"]

    def source_history(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            rows = self._rows(db, patient_id)
            heads, _ = self._heads(rows)
            head_ids = {row["id"] for row in heads}
            return [dict(json.loads(row["envelope_json"]), received_at=row["received_at"], is_head=row["id"] in head_ids, active=row["id"] in head_ids and row["operation"] != "retract") for row in rows]

    def current_issues(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return self._issues(db, patient_id)

    def origin_groups(self, patient_id: str) -> list[dict]:
        """Return shared origin identities without treating forwarded copies as votes."""
        with self._read() as db:
            rows = self._rows(db, patient_id)
            heads, _ = self._heads(rows)
            by_id = {row["id"]: row for row in rows}
            aliases = {row["source_key"]: row["source_id"] for row in db.execute("SELECT source_key,source_id FROM aliases WHERE patient_id=?", (patient_id,))}
            parent = {row["id"]: row["id"] for row in rows}

            def find(value):
                while parent[value] != value:
                    parent[value] = parent[parent[value]]
                    value = parent[value]
                return value

            for row in rows:
                previous = next((candidate for candidate in rows if candidate["system_id"] == row["system_id"] and candidate["source_patient_id"] == row["source_patient_id"] and candidate["record_id"] == row["record_id"] and candidate["revision_id"] == row["predecessor_id"]), None)
                if previous:
                    parent[find(row["id"])] = find(previous["id"])
                for link in json.loads(row["envelope_json"])["links"]:
                    target = aliases.get(link.get("recordKey"))
                    if link.get("relation") == "forwarded-from" and target:
                        parent[find(row["id"])] = find(target)
            groups = defaultdict(list)
            for row in heads:
                if row["operation"] != "retract":
                    groups[find(row["id"])].append(row["source_key"])
            return [{"origin_key": by_id[origin]["source_key"], "source_keys": sorted(keys)} for origin, keys in sorted(groups.items())]

    def revision(self, patient_id: str) -> int:
        with self._read() as db:
            row = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            return row[0] if row else 0

    @staticmethod
    def _source_ref(source: dict) -> dict:
        identity = source["identity"]
        return {"source_key": source["key"],
                "source_identity": [identity["systemId"], identity["sourcePatientId"], identity["recordId"]],
                "source_revision": source["revisionId"]}

    @staticmethod
    def _published_ref_db(db, patient_id: str) -> dict | None:
        from .source_coverage import publication_ref
        row = db.execute("SELECT published_view_json,published_revision,published_proposal_id FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        if not row or not row["published_view_json"]:
            return None
        return publication_ref(json.loads(row["published_view_json"]),
            publication_id=row["published_proposal_id"], source_revision=row["published_revision"])

    def published_reference(self, patient_id: str) -> dict | None:
        with self._read() as db:
            return self._published_ref_db(db, patient_id)

    @staticmethod
    def _processing_attempt_db(db, patient_id: str, attempt_id: str) -> dict | None:
        row = db.execute("SELECT id,result_json FROM delivery_attempts WHERE patient_id=? AND json_extract(result_json,'$.processing.attempt_id')=? ORDER BY id DESC LIMIT 1", (patient_id, attempt_id)).fetchone()
        if not row:
            return None
        return json.loads(row["result_json"]).get("processing")

    def processing_attempt(self, patient_id: str, attempt_id: str) -> dict | None:
        with self._read() as db:
            return self._processing_attempt_db(db, patient_id, attempt_id)

    @classmethod
    def _approved_relation_facts_db(cls, db, patient_id: str, view: dict | None) -> list:
        """只读恢复旧快照漏存的关系身份证据；缺证不授权，不改快照、不调用模型。"""
        from .source_coverage import (_facts, _token, fact_digest, manifest_digest,
            relation_identity_candidates, select_relation_identity_facts, source_ref)
        from .fact_identity import bind_source_facts
        from .extraction import validate_extraction, prepare_extraction
        from .models import Extraction
        if not isinstance(view, dict) or view.get("patient_id") != patient_id:
            return []
        manifest = (view.get("source_state") or {}).get("manifest") or {}
        attempt_id = manifest.get("attempt_id")
        if not attempt_id:
            return []
        # 调用者给出的view不是批准凭据；必须与库中获批proposal的原快照全文相同。
        saved = db.execute("""SELECT snapshot.view_json FROM published_view_snapshots AS snapshot
            JOIN pathway_proposals AS proposal ON proposal.proposal_id=snapshot.proposal_id
              AND proposal.patient_id=snapshot.patient_id AND proposal.status='approved'
            WHERE snapshot.patient_id=? AND snapshot.source_revision=? ORDER BY snapshot.id DESC""",
            (patient_id, view.get("version"))).fetchall()
        if not any(json.loads(row[0]) == view for row in saved):
            return []
        processing = cls._processing_attempt_db(db, patient_id, attempt_id)
        if (not processing or processing.get("attempt_id") != attempt_id
                or processing.get("source_revision") != view.get("version")
                or processing.get("baseline_publication") != manifest.get("baseline_publication")
                or processing.get("status") not in {"reviewable", "completed"}
                or processing.get("manifest_digest") != manifest_digest(manifest)):
            return []
        sources = cls._source_history_db(db, patient_id)
        facts, issues = _facts(view)
        if issues:
            return []
        wanted = relation_identity_candidates(sources, facts, as_of=view.get("as_of"))
        if not wanted:
            return []
        durable = processing.get("read_results", processing.get("source_results", []))
        durable = list(durable.values()) if isinstance(durable, dict) else durable
        results, duplicates = {}, set()
        entries, duplicate_entries = {}, set()
        for values, target, blocked in ((durable, results, duplicates), (manifest.get("entries") or [], entries, duplicate_entries)):
            for value in values:
                try:
                    token = _token(value["source_ref"])
                    if token in target:
                        blocked.add(token)
                    target[token] = value
                except (KeyError, TypeError, ValueError):
                    continue
        recovered = []
        for token, row in wanted.items():
            try:
                entry, result = entries[token], results[token]
                cache_key = entry.get("cache_key")
                if (token in duplicates or token in duplicate_entries
                        or entry.get("primary_outcome") != "facts"
                        or entry.get("selection") not in {"not_selected", "historical"}
                        or result.get("outcome", result.get("primary_outcome")) != "facts"
                        or result.get("primary_outcome", "facts") != "facts"
                        or result.get("attempt_id") not in {None, attempt_id}
                        or not cache_key or cache_key != result.get("cache_key")
                        or sorted(entry.get("fact_ids") or []) != sorted(result.get("fact_ids") or [])
                        or len(set(entry.get("fact_ids") or [])) != len(entry.get("fact_ids") or [])
                        or entry.get("fact_digests") != result.get("fact_digests")):
                    continue
                cached = db.execute("SELECT extraction_json FROM extraction_cache WHERE cache_key=?", (cache_key,)).fetchone()
                if cached is None:
                    continue
                source = SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
                extracted = prepare_extraction(validate_extraction(Extraction.model_validate_json(cached[0]), source), source)
                bound = bind_source_facts(extracted, source, row["received_at"])
                # 整份来源必须完全复现批准事实指纹，不能只挑恰好可用的一条。
                if (sorted(fact.fact_id for fact in bound) != sorted(entry.get("fact_ids") or [])
                        or {fact.fact_id: fact_digest(fact) for fact in bound} != entry.get("fact_digests")):
                    continue
                recovered.extend(bound)
            except (KeyError, TypeError, ValueError):
                continue
        return select_relation_identity_facts(recovered, sources, facts, as_of=view.get("as_of"))

    def approved_relation_facts(self, patient_id: str, view: dict | None) -> list:
        with self._read() as db:
            try:
                return self._approved_relation_facts_db(db, patient_id, view)
            except (KeyError, TypeError, ValueError, sqlite3.DatabaseError):
                # 历史额外证据不完整不影响原批准医疗事实的页面读取。
                return []

    def latest_processing_attempt(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT result_json FROM delivery_attempts WHERE patient_id=? AND json_type(result_json,'$.processing')='object' ORDER BY id DESC LIMIT 1", (patient_id,)).fetchone()
            return json.loads(row[0])["processing"] if row else None

    @classmethod
    def _source_history_db(cls, db, patient_id: str) -> list[dict]:
        rows = cls._rows(db, patient_id)
        heads, _ = cls._heads(rows)
        head_ids = {row["id"] for row in heads}
        return [dict(json.loads(row["envelope_json"]), received_at=row["received_at"],
            is_head=row["id"] in head_ids, active=row["id"] in head_ids and row["operation"] != "retract") for row in rows]

    @staticmethod
    def _published_history_db(db, patient_id: str) -> list[dict]:
        return [{"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
            "view": json.loads(row["view_json"]), "published_at": row["published_at"]}
            for row in db.execute("SELECT * FROM published_view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,))]

    def record_processing_source_result(self, patient_id: str, delivery_attempt_id: int,
                                        attempt_id: str, source_result: dict) -> bool:
        """记录本次读取的准确来源版本；迟到结果不能覆盖重试结果。"""
        with self._transaction() as db:
            row = db.execute("SELECT result_json FROM delivery_attempts WHERE id=? AND patient_id=?", (delivery_attempt_id, patient_id)).fetchone()
            result = json.loads(row[0]) if row else {}
            processing = result.get("processing") or {}
            if processing.get("attempt_id") != attempt_id or processing.get("status") != "processing":
                return False
            ref = source_result.get("source_ref")
            known = { _json(self._source_ref(source)) for source in self._source_history_db(db, patient_id) }
            if not ref or _json(ref) not in known:
                raise ValueError("A read result must identify an accepted source revision exactly.")
            normalized = dict(source_result)
            if normalized.get("attempt_id", attempt_id) != attempt_id:
                raise ValueError("The source result belongs to a different processing attempt.")
            outcome = normalized.get("primary_outcome") or normalized.get("outcome")
            if outcome not in {"facts", "no_relevant_facts", "failed", "control", "not_attempted"}:
                raise ValueError("Unknown source read outcome.")
            if outcome == "facts" and not normalized.get("fact_ids"):
                raise ValueError("A successful fact reading requires its exact fact identities.")
            if outcome == "no_relevant_facts" and (normalized.get("fact_ids") or not normalized.get("no_relevant_facts")):
                raise ValueError("A successful reading with no patient facts requires its explicit declaration.")
            if outcome == "control":
                source = next(value for value in self._source_history_db(db, patient_id) if self._source_ref(value) == ref)
                if source.get("operation") != "retract" or normalized.get("fact_ids"):
                    raise ValueError("A source control must identify an accepted retraction.")
            normalized["primary_outcome"] = outcome
            normalized["outcome"] = outcome
            previous = next((value for value in processing["read_results"] if value.get("source_ref") == ref), None)
            if previous:
                if previous != normalized:
                    raise ValueError("A source result is immutable within one processing attempt.")
                return True
            processing["read_results"].append(normalized)
            db.execute("UPDATE delivery_attempts SET result_json=? WHERE id=?", (_json(result), delivery_attempt_id))
            return True

    def _assert_candidate_db(self, db, patient_id: str, view: dict, processing: dict) -> None:
        from .source_coverage import assert_reviewable_coverage
        patient = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        published = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        assert_reviewable_coverage(view,
            current_publication_ref=self._published_ref_db(db, patient_id),
            current_source_revision=patient["revision"], saved_processing=processing,
            source_rows=self._source_history_db(db, patient_id),
            baseline_view=json.loads(published[0]) if published and published[0] else None,
            baseline_relation_facts=self._approved_relation_facts_db(db, patient_id,
                json.loads(published[0]) if published and published[0] else None))
        baseline = json.loads(published[0]) if published and published[0] else None
        if processing.get("purpose") == "scope_review":
            from .scope_review import assert_reviewable_context
            def cached(key):
                row = db.execute("SELECT extraction_json FROM extraction_cache WHERE cache_key=?", (key,)).fetchone()
                return {"extraction": json.loads(row[0])} if row else None
            assert_reviewable_context(view, baseline or {}, processing,
                self._source_history_db(db, patient_id), cached)
        elif view.get("scope_review") and view.get("scope_review") != (baseline or {}).get("scope_review"):
            raise ValueError("A source update cannot introduce an unverified instruction-context review.")

    def commit_processing_attempt(self, patient_id: str, delivery_attempt_id: int, attempt_id: str,
                                  *, expected_source_revision: int, expected_publication_token: dict | None,
                                  proposed_view: dict | None = None, processing_result: dict,
                                  demo_receipt: dict | None = None, review: bool = True) -> dict:
        """读取结果、待审内容和演示游标一起提交，不留下半成功状态。"""
        with self._transaction() as db:
            row = db.execute("SELECT * FROM delivery_attempts WHERE id=? AND patient_id=?", (delivery_attempt_id, patient_id)).fetchone()
            result = json.loads(row["result_json"]) if row else {}
            processing = result.get("processing") or {}
            if processing.get("attempt_id") != attempt_id or processing.get("status") != "processing":
                raise ValueError("This processing attempt is no longer active.")
            patient = db.execute("SELECT * FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            if (not patient or patient["revision"] != expected_source_revision
                    or processing.get("source_revision") != expected_source_revision
                    or self._published_ref_db(db, patient_id) != expected_publication_token
                    or processing.get("baseline_publication") != expected_publication_token):
                raise ValueError("The sources or confirmed pathway changed while this update was being prepared.")
            run = None
            if processing.get("run_id"):
                run = db.execute("SELECT * FROM demo_runs WHERE patient_id=?", (patient_id,)).fetchone()
                if (not run or run["run_id"] != processing["run_id"]
                        or run["inflight_delivery_index"] != processing.get("step_index")
                        or run["inflight_attempt_id"] != attempt_id):
                    raise ValueError("This result belongs to an earlier demo attempt.")
            immutable = {"patient_id", "delivery_id", "attempt_id", "run_id", "step_index", "delivery_attempt_id", "source_revision", "purpose", "scope_review_id",
                         "baseline_publication", "started_at", "target_refs", "rejected_target_refs", "proposal_id"}
            for key in immutable & processing_result.keys():
                if processing_result[key] != processing.get(key):
                    raise ValueError("Processing identity and source baseline cannot be changed at commit.")
            recorded = processing.get("read_results", [])
            if processing_result.get("read_results", recorded) != recorded:
                raise ValueError("Only durable source read results can be committed.")
            status = processing_result.get("status")
            if status not in {"reviewable", "no_patient_change", "failed", "discarded"}:
                raise ValueError("Unknown processing completion status.")
            outcomes = {_json(value["source_ref"]): value.get("primary_outcome") or value.get("outcome")
                        for value in recorded}
            target_refs = processing.get("target_refs", [])
            failed_targets = [ref for ref in target_refs
                if outcomes.get(_json(ref)) not in {"facts", "no_relevant_facts", "control"}]
            for ref in processing.get("rejected_target_refs", []):
                if ref not in failed_targets:
                    failed_targets.append(ref)
            if ("targets_complete" in processing_result
                    and processing_result["targets_complete"] != (not failed_targets)):
                raise ValueError("The completed target status differs from the durable source readings.")
            if ("failed_target_refs" in processing_result
                    and {_json(ref) for ref in processing_result["failed_target_refs"]} != {_json(ref) for ref in failed_targets}):
                raise ValueError("The failed target list differs from the durable source readings.")
            if status in {"reviewable", "no_patient_change"} and not any(
                    outcomes.get(_json(ref)) in {"facts", "no_relevant_facts", "control"} for ref in target_refs):
                raise ValueError("A failed or rejected update cannot be presented as a successful reading.")
            completed = {**processing, **{key: value for key, value in processing_result.items() if key not in immutable},
                         "read_results": recorded, "completed_at": _now(),
                         "targets_complete": not failed_targets, "failed_target_refs": failed_targets}
            if proposed_view is not None:
                if status != "reviewable":
                    raise ValueError("Only a reviewable reading can create a pathway proposal.")
                self._assert_candidate_db(db, patient_id, proposed_view, completed)
                proposal_id = self._save_proposal_db(db, patient_id, expected_source_revision, proposed_view)
                completed["proposal_id"] = proposal_id
                if not review:
                    saved_view = json.loads(db.execute("SELECT view_json FROM pathway_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()[0])
                    self._publish_db(db, patient_id, proposal_id, expected_source_revision, saved_view, completed["completed_at"],
                                     patient_updates_only=self.patient_updates_only)
                    db.execute("UPDATE pathway_proposals SET status='approved',decided_at=? WHERE proposal_id=?", (completed["completed_at"], proposal_id))
            elif status == "reviewable":
                raise ValueError("A reviewable result requires its candidate pathway.")
            result["processing"] = completed
            result["proposal_id"] = completed.get("proposal_id")
            if demo_receipt is not None:
                if demo_receipt.get("delivery_id") != row["delivery_id"]:
                    raise ValueError("The demo receipt belongs to a different delivery.")
                receipt = {**demo_receipt, "attempt_id": attempt_id, "proposal_id": completed.get("proposal_id"),
                           "processing": completed}
                if (status in {"failed", "discarded"} or failed_targets) and not receipt.get("error"):
                    receipt["error"] = "Some records could not be read. Retry this update before continuing."
                result["demo_receipt"] = receipt
            else:
                receipt = None
            db.execute("UPDATE delivery_attempts SET result_json=? WHERE id=?", (_json(result), delivery_attempt_id))
            if run:
                if receipt is None:
                    raise ValueError("A demo processing commit requires its step receipt.")
                index = processing["step_index"]
                db.execute("INSERT INTO demo_step_receipts(patient_id,run_id,step_index,receipt_json,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(patient_id,run_id,step_index) DO UPDATE SET receipt_json=excluded.receipt_json,updated_at=excluded.updated_at", (patient_id, run["run_id"], index, _json(receipt), completed["completed_at"]))
                error = receipt.get("error")
                db.execute("UPDATE demo_runs SET next_delivery_index=MAX(next_delivery_index,?),inflight_delivery_index=?,inflight_attempt_id=?,phase=?,error=?,updated_at=? WHERE patient_id=? AND run_id=? AND inflight_attempt_id=?", (index if error else index + 1, index if error else None, attempt_id if error else None, "failed" if error else "idle", error, completed["completed_at"], patient_id, run["run_id"], attempt_id))
            proposal = None
            if completed.get("proposal_id"):
                saved = db.execute("SELECT * FROM pathway_proposals WHERE proposal_id=?", (completed["proposal_id"],)).fetchone()
                proposal = dict(saved, view=json.loads(saved["view_json"]))
            pathway = proposal["view"] if proposal and proposal["status"] == "pending" else None
            if proposal and proposal["status"] == "approved":
                published_row = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
                pathway = json.loads(published_row[0]) if published_row and published_row[0] else None
            return {"proposal": proposal, "proposal_id": completed.get("proposal_id"), "processing": completed,
                    "receipt": result, "demo_receipt": receipt, "pathway": pathway}

    def save_view(self, patient_id: str, base_revision: int, view: dict) -> bool:
        publishable = dict(view)
        publishable.pop("patient_content_candidate", None)
        encoded = _json(publishable)
        with self._transaction() as db:
            cursor = db.execute("UPDATE patients SET view_json=?,view_revision=?,published_view_json=?,published_revision=?,published_proposal_id=NULL WHERE patient_id=? AND revision=?", (encoded, base_revision, encoded, base_revision, patient_id, base_revision))
            accepted = cursor.rowcount == 1
            if accepted:
                db.execute("INSERT INTO view_snapshots(patient_id,revision,view_json,saved_at) VALUES(?,?,?,?)", (patient_id, base_revision, encoded, _now()))
                db.execute("UPDATE pathway_proposals SET view_json=? WHERE patient_id=? AND source_revision=? AND status='pending'",
                           (_json(view), patient_id, base_revision))
            return accepted

    def latest_view(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT view_json FROM patients WHERE patient_id=? AND view_revision=revision", (patient_id,)).fetchone()
            return json.loads(row[0]) if row and row[0] else None

    def save_proposal(self, patient_id: str, source_revision: int, view: dict) -> str:
        """Save one candidate pathway while retaining the last published view."""
        with self._transaction() as db:
            if view.get("wording_review"):
                self._assert_proposal_publication_db(db, patient_id, view)
            elif (view.get("source_state") or {}).get("manifest"):
                manifest = view["source_state"]["manifest"]
                processing = self._processing_attempt_db(db, patient_id, manifest.get("attempt_id"))
                if not processing:
                    raise ValueError("This update has no completed reading attempt.")
                self._assert_candidate_db(db, patient_id, view, processing)
            return self._save_proposal_db(db, patient_id, source_revision, view)

    @staticmethod
    def _clinical_facts(view: dict) -> list[dict]:
        from .wording_review import DISPLAY_FIELDS
        values = {}
        for track in view.get("tracks", []):
            for activity in track.get("activities", []):
                for fact in activity.get("facts", []):
                    clinical = {key: value for key, value in fact.items() if key not in DISPLAY_FIELDS}
                    token = fact.get("fact_id") or _digest(clinical)
                    if token in values and values[token] != clinical:
                        raise ValueError("Two clinical facts share an identity but differ.")
                    values[token] = clinical
        return [values[key] for key in sorted(values)]

    def _save_proposal_db(self, db, patient_id: str, source_revision: int, view: dict) -> str:
        patient = db.execute("SELECT revision,view_revision,published_revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        if not patient or patient["revision"] != source_revision:
            raise ValueError("The source revision changed before the proposal was saved.")
        value = json.loads(_json(view))
        state = value.setdefault("source_state", {})
        base = self._published_ref_db(db, patient_id)
        if "publication_base" in state and state["publication_base"] != base:
            raise ValueError("The confirmed pathway changed before the proposal was saved.")
        state["publication_base"] = base
        proposal_id = str(uuid.uuid4())
        db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE patient_id=? AND status='pending'", (_now(), patient_id))
        db.execute("INSERT INTO pathway_proposals(proposal_id,patient_id,source_revision,base_published_revision,view_json,status,created_at) VALUES(?,?,?,?,?,'pending',?)",
            (proposal_id, patient_id, source_revision, patient["published_revision"] if patient["published_revision"] is not None else patient["view_revision"], _json(value), _now()))
        return proposal_id

    @staticmethod
    def _publish_db(db, patient_id: str, proposal_id: str, source_revision: int, view: dict, published_at: str,
                    patient_updates_only: bool = False) -> None:
        # Move the reviewed event-level wording into the same immutable
        # publication snapshot as the legacy view. The candidate remains in
        # the proposal audit row, while the patient receives only approved
        # content bound to this proposal's baseline and source manifest.
        from .patient_content_integration import approve_patient_content_candidate
        from .source_coverage import manifest_digest

        previous_row = db.execute("SELECT published_view_json,published_proposal_id FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        previous_view = json.loads(previous_row[0]) if previous_row and previous_row[0] else None
        publishable = json.loads(_json(view))
        candidate = publishable.pop("patient_content_candidate", None)
        state = publishable.get("source_state") or {}
        manifest = state.get("manifest")
        content = approve_patient_content_candidate(
            candidate,
            publication_base=state.get("publication_base"),
            source_manifest_digest=manifest_digest(manifest) if isinstance(manifest, dict) else None,
        )
        if content is not None:
            publishable["patient_content"] = content
            # 与上一版已发布内容比较同一预约的计划时间，供页面显示“新时间／原来时间”（设计稿改期框）。
            from .patient_content import schedule_changes
            changes = schedule_changes(previous_view, publishable)
            if changes and isinstance(publishable["patient_content"], dict):
                publishable["patient_content"] = {**publishable["patient_content"], "schedule_changes": changes}
        encoded = _json(publishable)
        db.execute("UPDATE patients SET view_json=?,view_revision=?,published_view_json=?,published_revision=?,published_proposal_id=?,updated_at=? WHERE patient_id=?",
            (encoded, source_revision, encoded, source_revision, proposal_id, published_at, patient_id))
        db.execute("INSERT INTO view_snapshots(patient_id,revision,view_json,saved_at) VALUES(?,?,?,?)", (patient_id, source_revision, encoded, published_at))
        snapshot = db.execute("INSERT INTO published_view_snapshots(patient_id,source_revision,proposal_id,view_json,published_at) VALUES(?,?,?,?,?)", (patient_id, source_revision, proposal_id, encoded, published_at))
        Store._record_report_lineage_db(db, patient_id, snapshot.lastrowid, publishable)
        Store._publish_notifications_db(db, patient_id, proposal_id, source_revision, previous_view, publishable, published_at,
            previous_publication_id=previous_row["published_proposal_id"] if previous_row else None,
            patient_updates_only=patient_updates_only)

    @staticmethod
    def _record_report_lineage_db(db, patient_id: str, snapshot_id: int, view: dict) -> None:
        """批准时认证的身份链独立于是否产生通知，不保存医疗正文或任务。"""
        from .report_notifications import certified_reports, report_lineage_entry
        if view.get("patient_id") != patient_id:
            return
        index = certified_reports(view, Store._source_history_db(db, patient_id))
        if not index.complete:
            return
        for report in index.reports.values():
            entry = report_lineage_entry(report)
            db.execute("""INSERT OR IGNORE INTO published_report_lineage(
                patient_id,snapshot_id,report_id,source_identity_json,report_revision,
                predecessor_revision,source_evidence_json,certification_version) VALUES(?,?,?,?,?,?,?,?)""",
                (patient_id, snapshot_id, entry["report_id"], _json(entry["source_identity"]), entry["report_revision"],
                 entry["predecessor_revision"], _json(entry["source_evidence"]), entry["certification_version"]))

    @staticmethod
    def _notification_dict(row, read_at=None) -> dict:
        item = dict(row)
        item.pop("source_refs_json", None)
        item.pop("rowid", None)
        item.pop("content_digest", None)
        item.pop("created_at", None)
        item["source_refs"] = json.loads(row["source_refs_json"])
        item["read_at"] = read_at
        # 通知正文在发布时存下；读取时再走同一套患者口吻规则，旧通知也不会留着第三人称或内部编号。
        for key in ("title", "body"):
            if isinstance(item.get(key), str):
                item[key] = patient_voice(item[key])
        return item

    @staticmethod
    def _publish_notifications_db(db, patient_id: str, publication_id: str, publication_version,
                                  previous_view: dict | None, current_view: dict, available_at: str,
                                  previous_publication_id: str | None = None, patient_updates_only: bool = False) -> int:
        """Persist source-backed notifications after the publication snapshot is ready.

        The read state is deliberately kept in patient_notification_reads, so a
        publication can remain immutable while the patient marks an item read.
        """
        source_rows = Store._source_history_db(db, patient_id)
        source_operations = {row.get("key"): row.get("operation") for row in source_rows}
        attempt_id = ((current_view.get("source_state") or {}).get("manifest") or {}).get("attempt_id")
        processing = Store._processing_attempt_db(db, patient_id, attempt_id) if attempt_id else None
        if processing and processing.get("purpose") == "scope_review":
            # 原医嘱的背景补充不能再冒充新病历、报告、处方或治疗变化。
            scope = current_view.get("scope_review") or {}
            if not scope.get("id") or scope["id"] != processing.get("scope_review_id"):
                raise ValueError("The instruction-context notification lost its reviewed processing identity.")
            candidates = []
            if scope["id"] != ((previous_view or {}).get("scope_review") or {}).get("id"):
                refs = sorted({row["source_key"] for row in scope.get("review_changes", []) if row.get("source_key")})
                if refs:
                    event_id = "instruction-context:" + scope["id"]
                    candidate = {"event_id": event_id, "kind": "care", "priority": "routine",
                        "title": "Earlier care instructions clarified",
                        "body": "The background and timing for instructions already in your care record have been reviewed. Open My care to see which instructions apply now.",
                        "action_label": "View current care instructions", "target_route": "care",
                        "target_identity": event_id, "occurred_at": None, "source_refs": refs}
                    candidate["content_digest"] = _digest({**candidate, "review_changes": scope["review_changes"]})
                    candidates.append(candidate)
        else:
            candidates = _notification_candidates(previous_view, current_view, source_operations, source_rows)
        inserted = 0
        for candidate in candidates:
            if candidate["event_id"].startswith("report-change:"):
                target = json.loads(candidate["target_identity"])
                if target.get("previous_revision") and previous_publication_id:
                    target["previous_publication_id"] = previous_publication_id
                    candidate["target_identity"] = _json(target)
            previous = db.execute(
                "SELECT notification_id,target_identity FROM patient_notifications WHERE patient_id=? AND event_id=? "
                "ORDER BY rowid DESC LIMIT 1",
                (patient_id, candidate["event_id"]),
            ).fetchone()
            supersedes_id = previous[0] if previous else None
            if candidate["event_id"].startswith("report-change:"):
                # 同版A→B→A仍是两次新变化；不能让全局旧hash吞掉恢复值。
                # 精确重发保持旧通知及已读状态，新的语义变化沿实际插入顺序接链。
                if previous and previous["target_identity"] == candidate["target_identity"]:
                    continue
                candidate["content_digest"] = _digest({"change": candidate["content_digest"], "previous_notification": supersedes_id})
            notification_id = "notification-" + hashlib.sha256(
                _json([patient_id, candidate["event_id"], candidate["content_digest"]]).encode("utf-8")
            ).hexdigest()[:32]
            if not candidate["event_id"].startswith("report-change:"):
                # 旧普通通知的幂等键保留；自己不能成为自己的前驱。
                if supersedes_id == notification_id:
                    continue
            cursor = db.execute(
                """INSERT OR IGNORE INTO patient_notifications(
                    notification_id,patient_id,kind,priority,title,body,action_label,
                    publication_id,publication_version,event_id,target_route,target_identity,
                    occurred_at,available_at,source_refs_json,supersedes_id,audience,content_digest,created_at,case_shared_at,
                    appointment_slot
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (notification_id, patient_id, candidate["kind"], candidate["priority"],
                 candidate["title"], candidate["body"], candidate["action_label"],
                 publication_id, publication_version, candidate["event_id"], candidate["target_route"],
                 candidate["target_identity"], candidate["occurred_at"], available_at,
                 _json(candidate["source_refs"]), supersedes_id,
                 # 只给患者看消息和变更时，其余通知仍存下（报告更正要接在原通知后），但不进患者的 Updates。
                 "patient" if not patient_updates_only or candidate.get("patient_update", True) else "record",
                 candidate["content_digest"], available_at,
                 _case_shared_at(current_view), candidate.get("appointment_slot")),
            )
            inserted += cursor.rowcount
        return inserted

    def update_proposal_view(self, patient_id: str, proposal_id: str, view: dict) -> bool:
        with self._transaction() as db:
            proposal = db.execute("SELECT source_revision,view_json FROM pathway_proposals WHERE patient_id=? AND proposal_id=? AND status='pending'",
                                  (patient_id, proposal_id)).fetchone()
            if not proposal:
                return False
            previous_view = json.loads(proposal["view_json"])
            previous_state = json.loads(proposal["view_json"]).get("source_state", {})
            state = view.get("source_state", {})
            for key in ("publication_base", "manifest"):
                if state.get(key) != previous_state.get(key):
                    raise ValueError("A proposal edit cannot change its publication or source coverage evidence.")
            if self._clinical_facts(view) != self._clinical_facts(previous_view):
                raise ValueError("A proposal edit cannot change its source clinical facts.")
            if view.get("patient_content_candidate") != previous_view.get("patient_content_candidate"):
                raise ValueError("A proposal context update cannot change the event-level patient draft.")
            encoded = _json(view)
            cursor = db.execute("UPDATE pathway_proposals SET view_json=? WHERE patient_id=? AND proposal_id=? AND status='pending'",
                               (encoded, patient_id, proposal_id))
            return cursor.rowcount == 1

    def _edit_activity_field(self, patient_id: str, proposal_id: str, activity_id: str, field: str,
                             new_value: str, note: str = "", editor: str = "demo_clinician") -> dict:
        if field not in {"title", "patient_explanation"}:
            raise ValueError("Only the patient-facing title or explanation can be edited.")
        new_value = (new_value or "").strip()
        if not new_value or len(new_value) > 500:
            raise ValueError("An edited patient-facing value is required.")
        proposal = self.pending_proposal(patient_id)
        if proposal and proposal["proposal_id"] == proposal_id and proposal["view"].get("patient_content_candidate"):
            from .patient_content_integration import activity_event_copy_match
            view = proposal["view"]
            activity = next((activity for track in view.get("tracks", []) for activity in track.get("activities", [])
                             if activity.get("id") == activity_id), None)
            match = activity_event_copy_match(view, activity) if activity else None
            if not match:
                raise ValueError("This activity does not map to exactly one patient-history event. Refresh the review and edit only a clearly matched step.")
            event_data, copy_data = match
            title = new_value if field == "title" else activity.get("title", "")
            explanation = new_value if field == "patient_explanation" else activity.get("patient_explanation", "")
            return self.edit_activity_wording(patient_id, proposal_id, activity_id, title, explanation,
                activity.get("title", ""), activity.get("patient_explanation", ""), note or "Patient wording updated",
                editor, event_id=event_data["event_id"], expected_copy_revision=copy_data["copy_revision"])
        with self._transaction() as db:
            patient = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            proposal = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND proposal_id=?", (patient_id, proposal_id)).fetchone()
            if not proposal or proposal["status"] != "pending":
                raise ValueError("This pathway proposal is no longer pending.")
            if not patient or proposal["source_revision"] != patient["revision"]:
                raise ValueError("This pathway proposal is out of date.")
            view = json.loads(proposal["view_json"])
            target = next((activity for track in view.get("tracks", []) for activity in track.get("activities", []) if activity.get("id") == activity_id), None)
            if not target:
                raise ValueError("The activity was not found in this pathway proposal.")
            old_value = target.get(field, "")
            source_quote = next((quote for fact in target.get("facts", []) for quote in fact.get("evidence_quotes", [])), None)
            if not target.get("source_keys") or not source_quote:
                raise ValueError("An activity without a source record cannot be edited.")
            target[field] = new_value
            target.setdefault("patient_wording_overrides", {})[field] = new_value
            # 人工改写马上进入同一待审提案的患者预览，原始事实保持。
            from .presentation import add_care_steps
            add_care_steps(view)
            db.execute("UPDATE pathway_proposals SET view_json=? WHERE proposal_id=?", (_json(view), proposal_id))
            edited_at = _now()
            db.execute("INSERT INTO proposal_edits(proposal_id,patient_id,activity_id,field,old_title,new_title,source_quote,note,editor,edited_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (proposal_id, patient_id, activity_id, field, old_value, new_value, source_quote, note, editor, edited_at))
            return {"proposal_id": proposal_id, "activity_id": activity_id, "field": field,
                    "old_value": old_value, "new_value": new_value, "note": note,
                    "source_quote": source_quote, "editor": editor, "edited_at": edited_at, "view": view}

    def edit_activity_field(self, patient_id: str, proposal_id: str, activity_id: str, field: str,
                            value: str, note: str = "", editor: str = "demo_clinician") -> dict:
        return self._edit_activity_field(patient_id, proposal_id, activity_id, field, value, note, editor)

    def edit_activity_wording(self, patient_id: str, proposal_id: str, activity_id: str,
                              title: str, patient_explanation: str, expected_title: str,
                              expected_patient_explanation: str, note: str,
                              editor: str = "demo_clinician", *, event_id: str | None = None,
                              expected_copy_revision: int | None = None) -> dict:
        """标题与说明同次保存；校验、冲突检查和审计记录处于同一事务。"""
        values = {"title": title.strip(), "patient_explanation": patient_explanation.strip()}
        if not values["title"] or any(len(value) > 500 for value in values.values()):
            raise ValueError("A title is required and each wording field must be 500 characters or fewer.")
        if not note.strip() or len(note) > 500:
            raise ValueError("Add a reason for the wording change using 500 characters or fewer.")
        with self._transaction() as db:
            patient = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            proposal = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND proposal_id=?", (patient_id, proposal_id)).fetchone()
            if not proposal or proposal["status"] != "pending":
                raise ValueError("This pathway proposal is no longer pending.")
            if not patient or proposal["source_revision"] != patient["revision"]:
                raise ValueError("This pathway proposal is out of date.")
            view = json.loads(proposal["view_json"])
            original_facts = self._clinical_facts(view)
            target = next((activity for track in view.get("tracks", []) for activity in track.get("activities", []) if activity.get("id") == activity_id), None)
            if not target:
                raise ValueError("The activity was not found in this pathway proposal.")
            if (target.get("title", "") != expected_title
                    or target.get("patient_explanation", target.get("patientExplanation", "")) != expected_patient_explanation):
                raise ValueError("The saved wording has changed since you opened this draft. Refresh the review before saving.")
            source_quote = next((quote for fact in target.get("facts", []) for quote in fact.get("evidence_quotes", [])), None)
            if not target.get("source_keys") or not source_quote:
                raise ValueError("An activity without a source record cannot be edited.")
            changes = [(field, target.get(field, ""), value) for field, value in values.items() if target.get(field, "") != value]
            event_copy_edit = None
            if view.get("patient_content_candidate") and changes:
                from .patient_content_integration import activity_event_copy_match, apply_activity_wording_to_event_copy
                if not activity_event_copy_match(view, target):
                    raise ValueError("This activity does not map to exactly one patient-history event. Refresh the review and edit only a clearly matched step.")
                if event_id is None or expected_copy_revision is None:
                    raise ValueError("The patient-history wording version is missing. Refresh the review before saving.")
                event_copy_edit = apply_activity_wording_to_event_copy(view, target,
                    title=values["title"], patient_explanation=values["patient_explanation"],
                    event_id=event_id, expected_copy_revision=expected_copy_revision)
            for field, _, value in changes:
                target[field] = value
                target.setdefault("patient_wording_overrides", {})[field] = value
            from .presentation import add_care_steps
            add_care_steps(view)
            if self._clinical_facts(view) != original_facts:
                raise ValueError("A wording edit cannot change the source clinical facts.")
            edited_at = _now()
            db.execute("UPDATE pathway_proposals SET view_json=? WHERE patient_id=? AND proposal_id=? AND status='pending'", (_json(view), patient_id, proposal_id))
            for field, old_value, new_value in changes:
                target_type = "patient_copy" if event_copy_edit else "activity"
                target_id = event_copy_edit["event_id"] if event_copy_edit else activity_id
                field_path = "summary" if event_copy_edit and field == "patient_explanation" else field
                evidence_refs = event_copy_edit["evidence_refs"] if event_copy_edit else []
                db.execute("""INSERT INTO proposal_edits(
                    proposal_id,patient_id,activity_id,field,old_title,new_title,source_quote,note,editor,edited_at,
                    target_type,target_id,field_path,base_copy_revision,evidence_refs_json
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (proposal_id, patient_id, activity_id, field, old_value, new_value, source_quote, note.strip(), editor, edited_at,
                     target_type, target_id, field_path,
                     event_copy_edit["base_copy_revision"] if event_copy_edit else None,
                     _json(evidence_refs)))
            return {"proposal_id": proposal_id, "activity_id": activity_id, "fields": list(values),
                    "patient_content_event_id": event_copy_edit["event_id"] if event_copy_edit else None,
                    "note": note.strip(), "editor": editor, "edited_at": edited_at, "view": view}

    def published_view(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            return json.loads(row[0]) if row and row[0] else None

    def published_snapshot(self, patient_id: str) -> dict:
        """同一数据库快照内取得患者内容和准确发布标识。"""
        from .source_coverage import publication_ref
        with self._read() as db:
            row = db.execute("""SELECT published_view_json,published_revision,published_proposal_id
                FROM patients WHERE patient_id=?""", (patient_id,)).fetchone()
            view = json.loads(row["published_view_json"]) if row and row["published_view_json"] else None
            return {"view": view,
                    "publication_ref": publication_ref(view, publication_id=row["published_proposal_id"],
                        source_revision=row["published_revision"]) if view is not None else None}

    def publication_state(self, patient_id: str) -> dict:
        """Poll publication metadata without decoding any medical view or proposal."""
        with self._read() as db:
            row = db.execute("""SELECT published_revision,published_proposal_id,
                    CASE WHEN published_view_json IS NOT NULL THEN 1 ELSE 0 END AS has_published_view,
                    (SELECT CASE WHEN json_extract(proposal.view_json,'$.wording_review.id') IS NOT NULL
                        THEN 'wording' WHEN json_extract(proposal.view_json,'$.scope_review.id') IS NOT NULL
                        THEN 'scope' ELSE 'clinical' END FROM pathway_proposals proposal
                        WHERE proposal.patient_id=patients.patient_id AND proposal.status='pending'
                        ORDER BY proposal.created_at DESC LIMIT 1) AS review_kind,
                    EXISTS(SELECT 1 FROM pathway_proposals proposal
                        WHERE proposal.patient_id=patients.patient_id AND proposal.status='pending') AS review_pending
                FROM patients WHERE patient_id=?""", (patient_id,)).fetchone()
            return {"version": row["published_revision"] if row else None,
                    "publication_id": row["published_proposal_id"] if row else None,
                    "review_kind": row["review_kind"] if row else None,
                    "has_published_view": bool(row and row["has_published_view"]),
                    "review_pending": bool(row and row["review_pending"])}

    def contact_request_version(self, patient_id: str) -> str:
        """Return a small version marker for callback requests.

        Patient polling uses this marker to decide whether the full contact
        payload needs to be read. It changes when a request is added or when
        the care team marks one as handled, without exposing request details
        in the lightweight status response.
        """
        with self._read() as db:
            row = db.execute(
                """SELECT COUNT(*) AS count,
                          MAX(created_at) AS latest_created_at,
                          MAX(COALESCE(handled_at, created_at)) AS latest_changed_at
                     FROM patient_contact_requests
                    WHERE patient_id=?""",
                (patient_id,),
            ).fetchone()
            if not row:
                return "0"
            return ":".join(str(row[key] or "") for key in ("count", "latest_changed_at", "latest_created_at"))

    @staticmethod
    def _list_notifications_db(db, patient_id: str, *, unread_only: bool = False,
                               limit: int | None = None, grouped: bool = False) -> list[dict]:
        query = """SELECT notification.*, notification.rowid AS rowid, read_state.read_at
                   FROM patient_notifications notification
                   LEFT JOIN patient_notification_reads read_state
                     ON read_state.patient_id=notification.patient_id
                    AND read_state.notification_id=notification.notification_id
                   WHERE notification.patient_id=? AND notification.audience='patient'"""
        values: list[object] = [patient_id]
        if limit is not None and limit < 0:
            raise ValueError("Notification limit must not be negative.")
        query += " ORDER BY notification.available_at DESC, notification.rowid DESC"
        groups: dict[str, list[dict]] = {}
        for row in db.execute(query, values):
            key = _notification_group_key(row) if grouped else row["notification_id"]
            item = Store._notification_dict(row, row["read_at"])
            item["_order"] = row["rowid"] if "rowid" in row.keys() else 0
            groups.setdefault(key, []).append(item)
        if grouped:
            groups = _merge_same_day_appointment_groups(groups)
        for members in groups.values():
            for member in members:
                member.pop("_order", None)
        items = []
        for members in groups.values():
            # 同一预约或同一份报告的多次变化合成一条：显示最新一条，较早的折叠在里面；
            # 其中任何一条未读，整组就算未读。
            head = dict(members[0])
            head["read_at"] = None if any(member["read_at"] is None for member in members) else head["read_at"]
            if not grouped:
                items.append(head)
                continue
            head["earlier"] = [{key: member.get(key) for key in
                                ("notification_id", "kind", "title", "body", "available_at", "case_shared_at", "occurred_at")}
                               for member in members[1:]]
            head["group_ids"] = [member["notification_id"] for member in members]
            items.append(head)
        if unread_only:
            items = [item for item in items if item["read_at"] is None]
        # Unread items are first so the endpoint can be used for the home badge.
        items.sort(key=lambda item: (item["read_at"] is not None, ), reverse=False)
        return items[:limit] if limit is not None else items

    def list_notifications(self, patient_id: str, *, unread_only: bool = False,
                           limit: int | None = None) -> list[dict]:
        """Read the durable notification projection and its separate read state."""
        with self._read() as db:
            return self._list_notifications_db(db, patient_id, unread_only=unread_only, limit=limit)

    @staticmethod
    def _unread_notification_count_db(db, patient_id: str, grouped: bool = False) -> int:
        # grouped=True 与患者看到的列表一致：同一件事的几条通知只算一条。
        return len(Store._list_notifications_db(db, patient_id, unread_only=True, grouped=grouped))

    def notification_snapshot(self, patient_id: str, *, unread_only: bool = False,
                              limit: int | None = None) -> dict:
        """列表、独立未读数及发布身份取自同一个只读数据库快照。"""
        with self._read() as db:
            reference = self._published_ref_db(db, patient_id)
            return {"patient_id": patient_id,
                    "publication_ref": reference,
                    "notifications": self._list_notifications_db(db, patient_id,
                        unread_only=unread_only, limit=limit, grouped=True),
                    "unread_count": self._unread_notification_count_db(db, patient_id, grouped=True)}

    def notification_activity_snapshot(self, patient_id: str, notification_id: str) -> dict | None:
        """Compare an activity notice's exact published target with the current target."""
        with self._read() as db:
            rows = db.execute("""SELECT notification.*,snapshot.view_json AS notification_view_json
                FROM patient_notifications notification
                LEFT JOIN published_view_snapshots snapshot
                  ON snapshot.patient_id=notification.patient_id
                 AND snapshot.proposal_id=notification.publication_id
                WHERE notification.patient_id=? AND notification.notification_id=?""",
                (patient_id, notification_id)).fetchall()
            if not rows:
                return None
            notification = self._notification_dict(rows[0], None)
            historical_bodies = {row["notification_view_json"] for row in rows}
            history = None
            if len(historical_bodies) == 1 and None not in historical_bodies:
                history = json.loads(next(iter(historical_bodies)))

            current = db.execute("""SELECT published_view_json,published_proposal_id
                FROM patients WHERE patient_id=?""", (patient_id,)).fetchone()
            current_view = json.loads(current["published_view_json"]) if current and current["published_view_json"] else None
            status = "unavailable"
            historical_activity = None
            current_activity = None
            if (history and history.get("patient_id") == patient_id
                    and str(history.get("version")) == str(notification.get("publication_version"))):
                historical_activity = _notification_activity_for_view(history, notification)
                if historical_activity is None:
                    status = "unresolved"
                elif current_view and current_view.get("patient_id") == patient_id:
                    current_activity = _notification_activity_for_view(current_view, notification)
                    if current_activity is None:
                        status = "removed"
                    else:
                        # 只比较患者能看到的内容：内部字段（来源键、修订号等）变了但页面一字未变时，
                        # 不能让患者看到两段一模一样的“当时/当前”详情。
                        visible = lambda activity: {key: value for key, value in
                            _notification_activity_summary(activity).items() if key != "activity_id"}
                        status = "unchanged" if _digest(visible(historical_activity)) == _digest(visible(current_activity)) else "changed"

            return {
                "patient_id": patient_id,
                "notification_id": notification_id,
                "status": status,
                "notification_publication_id": notification.get("publication_id"),
                "current_publication_id": current["published_proposal_id"] if current else None,
                "historical_activity": _notification_activity_summary(historical_activity) if historical_activity else None,
                "current_activity_id": current_activity.get("id") if current_activity else None,
                "current_activity": _notification_activity_summary(current_activity) if current_activity else None,
            }

    def notification_report_snapshot(self, patient_id: str, notification_id: str) -> dict | None:
        """通知、当时批准页、当前页与来源处于同一只读事务，不读整段发布历史。"""
        from .source_coverage import publication_ref
        with self._read() as db:
            rows = db.execute("""SELECT notification.*,read_state.read_at,snapshot.id AS notification_snapshot_id,
                       snapshot.view_json AS notification_view_json
                FROM patient_notifications notification
                LEFT JOIN patient_notification_reads read_state
                  ON read_state.patient_id=notification.patient_id
                 AND read_state.notification_id=notification.notification_id
                LEFT JOIN published_view_snapshots snapshot
                  ON snapshot.patient_id=notification.patient_id
                 AND snapshot.proposal_id=notification.publication_id
                WHERE notification.patient_id=? AND notification.notification_id=?""",
                (patient_id, notification_id)).fetchall()
            if not rows:
                return None
            row = rows[0]
            notification = self._notification_dict(row, row["read_at"])
            notification.pop("notification_view_json", None)
            notification.pop("notification_snapshot_id", None)
            # 重复publication id且快照内容冲突时不任选版本。
            bodies = {value["notification_view_json"] for value in rows}
            historical = json.loads(row["notification_view_json"]) if len(bodies) == 1 and row["notification_view_json"] else None
            target = None
            try:
                target = json.loads(notification.get("target_identity") or "null")
                previous_publication_id = target.get("previous_publication_id") if isinstance(target, dict) else None
            except (TypeError, ValueError):
                previous_publication_id = None
            previous_rows = db.execute("""SELECT view_json FROM published_view_snapshots
                WHERE patient_id=? AND proposal_id=?""", (patient_id, previous_publication_id)).fetchall()
            previous_bodies = {value["view_json"] for value in previous_rows}
            previous_view = json.loads(next(iter(previous_bodies))) if len(previous_bodies) == 1 else None
            current = db.execute("""SELECT published_view_json,published_revision,published_proposal_id
                FROM patients WHERE patient_id=?""", (patient_id,)).fetchone()
            current_view = json.loads(current["published_view_json"]) if current and current["published_view_json"] else None
            reference = publication_ref(current_view, publication_id=current["published_proposal_id"],
                source_revision=current["published_revision"]) if current_view is not None else None
            current_snapshot_id = db.execute("""SELECT MAX(id) FROM published_view_snapshots
                WHERE patient_id=? AND proposal_id=? AND view_json=?""", (patient_id,
                current["published_proposal_id"] if current else None,
                current["published_view_json"] if current else None)).fetchone()[0]
            report_id = target.get("report_id") if isinstance(target, dict) else None
            lineage = [dict(value) for value in db.execute("""SELECT lineage.*,
                    approved.patient_id AS approved_patient_id,approved.id AS approved_snapshot_id
                FROM published_report_lineage lineage
                JOIN published_view_snapshots approved
                  ON approved.patient_id=lineage.patient_id AND approved.id=lineage.snapshot_id
                WHERE lineage.patient_id=? AND lineage.report_id=?
                ORDER BY lineage.snapshot_id""", (patient_id, report_id))]
            return {"patient_id": patient_id, "notification": notification, "publication_view": historical,
                    "previous_publication_view": previous_view,
                    "notification_snapshot_id": min(value["notification_snapshot_id"] for value in rows if value["notification_snapshot_id"] is not None)
                        if any(value["notification_snapshot_id"] is not None for value in rows) else None,
                    "current_snapshot_id": current_snapshot_id, "approved_report_lineage": lineage,
                    "current_view": current_view, "current_publication_ref": reference,
                    "sources": self._source_history_db(db, patient_id)}

    def repair_result_notification_bodies(self) -> int:
        """已存的检测结果通知按当前规则重新核对正文；每项结果的“有/无”必须与报告一致。

        旧规则会把“A 检出；B、C 未检出”整行写成“A 未检出”。正文从通知当时批准页面里
        同一份报告的原结果行重新生成，并再过一遍有/无核对，不一致就用原结果行。
        只改正文，不改通知身份、已读状态和发布记录。
        """
        from .meaning_guard import keeps_result_polarity
        from .presentation import _patient_result_detail_lines
        changed = 0
        with self._transaction() as db:
            rows = db.execute("""SELECT notification.notification_id, notification.patient_id, notification.body,
                       notification.target_identity, snapshot.view_json
                FROM patient_notifications notification
                JOIN published_view_snapshots snapshot
                  ON snapshot.patient_id=notification.patient_id AND snapshot.proposal_id=notification.publication_id
                WHERE notification.event_id LIKE 'report-change:%'
                GROUP BY notification.notification_id""").fetchall()
            for row in rows:
                try:
                    target = json.loads(row["target_identity"] or "null")
                    view = json.loads(row["view_json"] or "null")
                except ValueError:
                    continue
                if not isinstance(target, dict) or target.get("type") != "report" or not isinstance(view, dict):
                    continue
                cards = [card for card in (view.get("patient_summary") or {}).get("results") or []
                         if card.get("report_id") == target.get("report_id")]
                if len(cards) != 1:
                    continue
                lines = cards[0].get("result_lines") or [cards[0].get("patient_text") or ""]
                source = " ".join(lines)
                body = " ".join(_patient_result_detail_lines(lines))
                if not keeps_result_polarity(source, body):
                    body = source
                if body and body != row["body"]:
                    db.execute("UPDATE patient_notifications SET body=? WHERE patient_id=? AND notification_id=?",
                               (body, row["patient_id"], row["notification_id"]))
                    changed += 1
        return changed

    def unread_notification_count(self, patient_id: str, grouped: bool = False) -> int:
        with self._read() as db:
            return self._unread_notification_count_db(db, patient_id, grouped=grouped)

    # Short aliases keep the store API discoverable for callers that use the
    # product wording rather than the database terminology.
    notification_count = unread_notification_count

    def mark_notification_read(self, patient_id: str, notification_id: str,
                               read_at: str | None = None) -> dict:
        read_at = read_at or _now()
        _timestamp(read_at)
        with self._transaction() as db:
            notification = db.execute(
                "SELECT * FROM patient_notifications WHERE patient_id=? AND notification_id=?",
                (patient_id, notification_id),
            ).fetchone()
            if not notification:
                raise ValueError("Notification not found for this patient.")
            members = next((item["group_ids"] for item in Store._list_notifications_db(db, patient_id, grouped=True)
                            if notification_id in item["group_ids"]), [notification_id])
            for member in members or [notification_id]:
                db.execute(
                    "INSERT INTO patient_notification_reads(patient_id,notification_id,read_at) VALUES(?,?,?) "
                    "ON CONFLICT(patient_id,notification_id) DO UPDATE SET read_at=excluded.read_at",
                    (patient_id, member, read_at),
                )
            row = db.execute("SELECT * FROM patient_notifications WHERE patient_id=? AND notification_id=?",
                             (patient_id, notification_id)).fetchone()
            return self._notification_dict(row, read_at)

    def mark_all_notifications_read(self, patient_id: str, read_at: str | None = None) -> int:
        read_at = read_at or _now()
        _timestamp(read_at)
        with self._transaction() as db:
            cursor = db.execute(
                """INSERT INTO patient_notification_reads(patient_id,notification_id,read_at)
                   SELECT notification.patient_id,notification.notification_id,?
                   FROM patient_notifications notification
                   LEFT JOIN patient_notification_reads read_state
                     ON read_state.patient_id=notification.patient_id
                    AND read_state.notification_id=notification.notification_id
                   WHERE notification.patient_id=? AND notification.audience='patient' AND read_state.read_at IS NULL
                   ON CONFLICT(patient_id,notification_id) DO UPDATE SET read_at=excluded.read_at""",
                (read_at, patient_id),
            )
            return cursor.rowcount

    def notifications(self, patient_id: str, *, unread_only: bool = False,
                      limit: int | None = None) -> list[dict]:
        return self.list_notifications(patient_id, unread_only=unread_only, limit=limit)

    def pending_proposal(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1", (patient_id,)).fetchone()
            return dict(row, view=json.loads(row["view_json"])) if row else None

    def review_preview_snapshot(self, patient_id: str, proposal_id: str) -> dict:
        """同一读取快照绑定患者、待审提案、来源版本与已保存编辑次数。"""
        with self._read() as db:
            row = db.execute("""SELECT proposal.*,patient.revision AS current_source_revision,
                (SELECT COUNT(*) FROM proposal_edits edit WHERE edit.patient_id=proposal.patient_id
                  AND edit.proposal_id=proposal.proposal_id) AS edit_count
                FROM pathway_proposals proposal JOIN patients patient ON patient.patient_id=proposal.patient_id
                WHERE proposal.patient_id=? AND proposal.proposal_id=?""", (patient_id, proposal_id)).fetchone()
            if not row or row["status"] != "pending":
                raise ValueError("This preview proposal is no longer pending. Refresh the review.")
            if row["source_revision"] != row["current_source_revision"]:
                raise ValueError("This preview proposal is out of date. Refresh the review.")
            return {"proposal_id": proposal_id, "patient_id": patient_id, "source_revision": row["source_revision"],
                    "edit_count": row["edit_count"], "view": json.loads(row["view_json"])}

    def proposal(self, proposal_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT * FROM pathway_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
            return dict(row, view=json.loads(row["view_json"])) if row else None

    def latest_proposal(self, patient_id: str) -> dict | None:
        """The newest proposal, including rejected updates, for demo recovery."""
        with self._read() as db:
            row = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1",
                             (patient_id,)).fetchone()
            return dict(row, view=json.loads(row["view_json"])) if row else None

    def demo_run(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT * FROM demo_runs WHERE patient_id=?", (patient_id,)).fetchone()
            return dict(row) if row else None

    def save_demo_run(self, run: dict, *, expected_run_id: str | None = None) -> bool:
        """Create/replace a run only if the caller still owns the previous run."""
        with self._transaction() as db:
            return self._save_demo_run_db(db, run, expected_run_id=expected_run_id)

    @staticmethod
    def _save_demo_run_db(db, run: dict, *, expected_run_id: str | None = None) -> bool:
        row = db.execute("SELECT run_id FROM demo_runs WHERE patient_id=?", (run["patient_id"],)).fetchone()
        if (row["run_id"] if row else None) != expected_run_id:
            return False
        db.execute("""INSERT INTO demo_runs(patient_id,run_id,case_id,mode,scenario_id,next_delivery_index,
                      inflight_delivery_index,phase,error,updated_at,queue_version,queue_fingerprint,inflight_attempt_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(patient_id) DO UPDATE SET run_id=excluded.run_id,case_id=excluded.case_id,
                      mode=excluded.mode,scenario_id=excluded.scenario_id,next_delivery_index=excluded.next_delivery_index,
                      inflight_delivery_index=excluded.inflight_delivery_index,phase=excluded.phase,
                      error=excluded.error,updated_at=excluded.updated_at,
                      queue_version=excluded.queue_version,queue_fingerprint=excluded.queue_fingerprint,
                      inflight_attempt_id=excluded.inflight_attempt_id""",
                   (run["patient_id"], run["run_id"], run["case_id"], run["mode"], run.get("scenario_id"),
                    run.get("next_delivery_index", 0), run.get("inflight_delivery_index"),
                    run.get("phase", "idle"), run.get("error"), _now(),
                    run.get("queue_version"), run.get("queue_fingerprint"), run.get("inflight_attempt_id")))
        return True

    def save_demo_step_receipt(self, patient_id: str, run_id: str, index: int, receipt: dict) -> bool:
        """独立保存接收结果；旧运行的迟到结果不能附到新运行上。"""
        with self._transaction() as db:
            current = db.execute("SELECT run_id,inflight_delivery_index,inflight_attempt_id FROM demo_runs WHERE patient_id=?",
                                 (patient_id,)).fetchone()
            if (not current or current["run_id"] != run_id or current["inflight_delivery_index"] != index
                    or current["inflight_attempt_id"] != receipt.get("attempt_id")):
                return False
            db.execute("""INSERT INTO demo_step_receipts(patient_id,run_id,step_index,receipt_json,updated_at)
                          VALUES(?,?,?,?,?) ON CONFLICT(patient_id,run_id,step_index)
                          DO UPDATE SET receipt_json=excluded.receipt_json,updated_at=excluded.updated_at""",
                       (patient_id, run_id, index, _json(receipt), _now()))
            return True

    def demo_step_receipt(self, patient_id: str, run_id: str, index: int | None = None) -> dict | None:
        with self._read() as db:
            query = "SELECT receipt_json FROM demo_step_receipts WHERE patient_id=? AND run_id=?"
            values = [patient_id, run_id]
            if index is not None:
                query += " AND step_index=?"
                values.append(index)
            row = db.execute(query + " ORDER BY step_index DESC LIMIT 1", values).fetchone()
            return json.loads(row[0]) if row else None

    def start_demo_step(self, patient_id: str, run_id: str, index: int, *, attempt_id: str | None = None,
                        expected_inflight_attempt_id: str | None = None) -> bool:
        with self._transaction() as db:
            cursor = db.execute("""UPDATE demo_runs SET inflight_delivery_index=?,inflight_attempt_id=?,
                                   phase=CASE WHEN phase='clearing' THEN 'clearing' ELSE 'processing' END,
                                   error=NULL,updated_at=?
                                   WHERE patient_id=? AND run_id=? AND inflight_attempt_id IS ?""",
                                (index, attempt_id or str(uuid.uuid4()), _now(), patient_id, run_id,
                                 expected_inflight_attempt_id))
            return cursor.rowcount == 1

    def mark_demo_cleared(self, patient_id: str, run_id: str, index: int,
                          *, attempt_id: str | None = None) -> bool:
        with self._transaction() as db:
            cursor = db.execute("""UPDATE demo_runs SET phase='processing',error=NULL,updated_at=?
                                   WHERE patient_id=? AND run_id=? AND inflight_delivery_index=?
                                   AND inflight_attempt_id IS ? AND phase='clearing'""",
                                (_now(), patient_id, run_id, index, attempt_id))
            return cursor.rowcount == 1

    def finish_demo_step(self, patient_id: str, run_id: str, index: int, *, error: str | None = None,
                         attempt_id: str | None = None) -> bool:
        with self._transaction() as db:
            cursor = db.execute("""UPDATE demo_runs SET next_delivery_index=MAX(next_delivery_index,?),
                                   inflight_delivery_index=?,inflight_attempt_id=?,phase=?,error=?,updated_at=?
                                   WHERE patient_id=? AND run_id=? AND inflight_delivery_index=? AND inflight_attempt_id IS ?""",
                                (index if error else index + 1, index if error else None, attempt_id if error else None,
                                 "failed" if error else "idle", error, _now(), patient_id, run_id, index, attempt_id))
            return cursor.rowcount == 1

    def fail_demo_step(self, patient_id: str, run_id: str, index: int, error: str,
                       *, attempt_id: str | None = None) -> bool:
        with self._transaction() as db:
            cursor = db.execute("""UPDATE demo_runs SET
                                   phase=CASE WHEN phase='clearing' THEN 'clearing' ELSE 'failed' END,
                                   error=?,updated_at=?
                                   WHERE patient_id=? AND run_id=? AND inflight_delivery_index=? AND inflight_attempt_id IS ?""",
                                (error, _now(), patient_id, run_id, index, attempt_id))
            return cursor.rowcount == 1

    def decide_proposal(self, patient_id: str, proposal_id: str, decision: str, note: str | None = None, reviewer: str | None = None, *, expected_edit_count: int | None = None) -> dict:
        if decision not in {"approved", "rejected"}:
            raise ValueError("Unknown proposal decision")
        error = None
        result = None
        with self._transaction() as db:
            patient = db.execute("SELECT * FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            proposal = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND proposal_id=?", (patient_id, proposal_id)).fetchone()
            if not proposal:
                error = "The pathway proposal was not found for this patient."
            elif proposal["status"] != "pending":
                error = "This pathway proposal has already been decided or replaced."
            elif expected_edit_count is not None and expected_edit_count != db.execute(
                    "SELECT COUNT(*) FROM proposal_edits WHERE patient_id=? AND proposal_id=?", (patient_id, proposal_id)).fetchone()[0]:
                error = "The saved wording has changed since this review and preview. Refresh before deciding; nothing was published."
            elif not patient or proposal["source_revision"] != patient["revision"]:
                db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE proposal_id=?", (_now(), proposal_id))
                error = "This proposal is out of date because newer source information has arrived."
            else:
                decided_at = _now()
                view = json.loads(proposal["view_json"]) if decision == "approved" else None
                if decision == "approved":
                    try:
                        self._assert_proposal_publication_db(db, patient_id, view)
                    except ValueError as failure:
                        db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE proposal_id=?", (decided_at, proposal_id))
                        error = str(failure)
                    else:
                        self._publish_db(db, patient_id, proposal_id, proposal["source_revision"], view, decided_at,
                                        patient_updates_only=self.patient_updates_only)
                if not error:
                    db.execute("UPDATE pathway_proposals SET status=?,decided_at=?,decision_note=?,reviewer=? WHERE proposal_id=?",
                               (decision, decided_at, note, reviewer, proposal_id))
                    result = {"proposal_id": proposal_id, "status": decision, "decided_at": decided_at, "reviewer": reviewer, "view": view}
        if error:
            raise ValueError(error)
        return result

    def _assert_proposal_publication_db(self, db, patient_id: str, view: dict) -> None:
        state = view.get("source_state") or {}
        if "publication_base" not in state or state["publication_base"] != self._published_ref_db(db, patient_id):
            raise ValueError("The confirmed care pathway changed or this older update cannot be verified. Regenerate it before publication.")
        manifest = state.get("manifest")
        if view.get("wording_review"):
            row = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            published = json.loads(row[0]) if row and row[0] else None
            if (not published or manifest != (published.get("source_state") or {}).get("manifest")
                    or self._clinical_facts(view) != self._clinical_facts(published) or view.get("as_of") != published.get("as_of")
                    or view.get("source_documents") != published.get("source_documents")
                    or view.get("scope_review") != published.get("scope_review")):
                raise ValueError("A wording-only update cannot change clinical facts, sources or clinical time.")
            from .source_coverage import recover_published_coverage
            coverage = recover_published_coverage(published, self._source_history_db(db, patient_id))
            if not coverage.complete:
                raise ValueError("The published facts cannot be verified for this wording update.")
        elif manifest:
            processing = self._processing_attempt_db(db, patient_id, manifest.get("attempt_id"))
            if not processing:
                raise ValueError("This update has no completed reading attempt; regenerate it before publication.")
            self._assert_candidate_db(db, patient_id, view, processing)
        else:
            from .source_coverage import recover_published_coverage
            coverage = recover_published_coverage(view, self._source_history_db(db, patient_id))
            if not coverage.complete or not coverage.facts:
                raise ValueError("This older update has no verifiable clinical facts; regenerate it before publication.")

    def published_history(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return self._published_history_db(db, patient_id)

    def iter_published_history(self, patient_id: str):
        """按同一读取快照逐份核验旧发布，避免同时解析全部大型旧页面。"""
        with self._read() as db:
            for row in db.execute("SELECT * FROM published_view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,)):
                yield {"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
                       "view": json.loads(row["view_json"]), "published_at": row["published_at"]}

    def iter_published_evidence(self, patient_id: str, *, lazy: bool = False):
        """只为历史来源核验读取事实和元数据；完整审计页面仍由原接口提供。

        页面中重复的展示摘要及活动历史不参与来源核验，故不搬入Python。
        结构异常时保留完整原页交给同一核验器，绝不静默过滤坏事实。
        """
        query = """
            SELECT CASE WHEN json_type(view_json) = 'object'
                AND coalesce(json_type(view_json, '$.tracks'), 'array') = 'array'
                AND coalesce(json_type(view_json, '$.source_documents'), 'object') IN ('object', 'null')
                AND coalesce(json_type(view_json, '$.source_state'), 'object') IN ('object', 'null')
                AND NOT EXISTS (
                  SELECT 1 FROM json_each(view_json, '$.tracks') AS track
                  WHERE CASE WHEN track.type != 'object' THEN 1 ELSE
                      coalesce(json_type(view_json, '$.tracks[' || track.key || '].activities'), 'array') != 'array'
                    OR EXISTS (
                        SELECT 1 FROM json_each(view_json, '$.tracks[' || track.key || '].activities') AS activity
                      WHERE CASE WHEN activity.type != 'object' THEN 1 ELSE
                          coalesce(json_type(view_json, '$.tracks[' || track.key || '].activities[' || activity.key || '].facts'), 'array') != 'array'
                          OR EXISTS (SELECT 1 FROM json_each(view_json, '$.tracks[' || track.key || '].activities[' || activity.key || '].facts') AS fact
                                   WHERE fact.type != 'object') END
                    ) END
                )
              THEN json_object(
                'patient_id', json_extract(view_json, '$.patient_id'),
                'version', json_extract(view_json, '$.version'),
                'as_of', json_extract(view_json, '$.as_of'),
                'source_documents', json_extract(view_json, '$.source_documents'),
                'source_state', json_object('manifest', json_extract(view_json, '$.source_state.manifest'),
                  'historical_appointment_facts', json_extract(view_json, '$.source_state.historical_appointment_facts'),
                  'historical_relation_facts', json_extract(view_json, '$.source_state.historical_relation_facts')),
                'tracks', json_array(json_object('activities', json_array(json_object('facts',
                  (SELECT json_group_array(json(fact.value))
                   FROM json_each(view_json, '$.tracks') AS track,
                          json_each(view_json, '$.tracks[' || track.key || '].activities') AS activity,
                          json_each(view_json, '$.tracks[' || track.key || '].activities[' || activity.key || '].facts') AS fact)
                ))))
              ) ELSE json(view_json) END AS evidence_json
        """.replace("view_json", ":body")
        with self._read() as db:
            try:
                db.execute("SELECT jsonb('{}')").fetchone()
            except sqlite3.OperationalError:
                # 旧SQLite没有二进制JSON树；完整流式路径保留原核验语义。
                for row in db.execute("SELECT * FROM published_view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,)):
                    yield {"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
                           "view": json.loads(row["view_json"]), "published_at": row["published_at"]}
                return
            if lazy:
                for row in db.execute("""SELECT id,source_revision,proposal_id,published_at,
                        CAST(view_json AS BLOB) AS original_body FROM published_view_snapshots
                        WHERE patient_id=? ORDER BY id""", (patient_id,)):
                    original = row["original_body"]
                    def load_view(body=original):
                        # 只有逐旧发布缓存未命中时才解析JSON树；摘要始终由
                        # 这份原始正文生成，不能用外部传入的指纹代替正文。
                        tree = db.execute("SELECT jsonb(?)", (body.decode("utf-8"),)).fetchone()[0]
                        return json.loads(db.execute(query, {"body": tree}).fetchone()["evidence_json"])
                    yield {"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
                           "original_body": original, "evidence_version": "published-evidence-1",
                           "load_view": load_view, "published_at": row["published_at"]}
                return
            for row in db.execute("SELECT id,source_revision,proposal_id,published_at,jsonb(view_json) AS evidence_body FROM published_view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,)):
                # 每份原页只解析一次，随后各路径共享同一二进制树；不同时持有全部历史。
                evidence = db.execute(query, {"body": row["evidence_body"]}).fetchone()
                yield {"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
                       "view": json.loads(evidence["evidence_json"]), "published_at": row["published_at"]}

    def proposal_history(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [{"proposal_id": row["proposal_id"], "source_revision": row["source_revision"],
                     "base_published_revision": row["base_published_revision"], "status": row["status"],
                     "created_at": row["created_at"], "decided_at": row["decided_at"],
                     "decision_note": row["decision_note"], "reviewer": row["reviewer"]}
                    for row in db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? ORDER BY created_at", (patient_id,))]

    def proposal_edits(self, patient_id: str, proposal_id: str | None = None) -> list[dict]:
        with self._read() as db:
            if proposal_id:
                rows = db.execute("SELECT * FROM proposal_edits WHERE patient_id=? AND proposal_id=? ORDER BY id", (patient_id, proposal_id))
            else:
                rows = db.execute("SELECT * FROM proposal_edits WHERE patient_id=? ORDER BY id", (patient_id,))
            return [dict(row) for row in rows]

    def approved_proposal_edits(self, patient_id: str) -> list[dict]:
        """只读已批准的人工改写，不为少量改写扫描全部大型提案内容。

        从编辑记录出发，再逐个核对其提案归属和批准状态；未审核、拒绝及
        其它患者的编辑均不能进入已发布展示。
        """
        with self._read() as db:
            return [dict(row) for row in db.execute("""
                SELECT edit.* FROM proposal_edits AS edit
                JOIN pathway_proposals AS proposal ON proposal.proposal_id=edit.proposal_id
                WHERE edit.patient_id=? AND proposal.patient_id=edit.patient_id
                    AND proposal.status='approved'
                ORDER BY edit.id
            """, (patient_id,))]

    def last_view(self, patient_id: str) -> dict | None:
        """Internal comparison snapshot; it may predate the current input state."""
        with self._read() as db:
            pending = db.execute("SELECT view_json FROM pathway_proposals WHERE patient_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1", (patient_id,)).fetchone()
            if pending:
                return json.loads(pending["view_json"])
            row = db.execute("SELECT view_json FROM view_snapshots WHERE patient_id=? ORDER BY id DESC LIMIT 1", (patient_id,)).fetchone()
            return json.loads(row[0]) if row else None

    def view_history(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [{"id": row["id"], "revision": row["revision"], "view": json.loads(row["view_json"]), "saved_at": row["saved_at"]} for row in db.execute("SELECT * FROM view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,))]

    def reset_patient(self, patient_id: str, *, preserve_demo_run: bool = False) -> None:
        """Reset one evaluation patient; retain shared cache and usage accounting."""
        with self._transaction() as db:
            db.execute("DELETE FROM demo_branches WHERE branch_patient_id=?", (patient_id,))
            for table in ("demo_step_receipts", "patient_contact_requests", "patient_notification_reads", "patient_notifications", "aliases", "source_extractions", "sources", "bindings", "deliveries", "delivery_attempts", "persistent_issues", "proposal_edits", "pathway_proposals", "published_view_snapshots", "view_snapshots", "patients"):
                db.execute(f"DELETE FROM {table} WHERE patient_id=?", (patient_id,))
            if not preserve_demo_run:
                db.execute("DELETE FROM demo_runs WHERE patient_id=?", (patient_id,))

    @staticmethod
    def _contact_dict(row) -> dict:
        item = dict(row)
        item["source_keys"] = json.loads(item.pop("source_keys_json"))
        context = item.pop("report_context_json", None)
        item["report_context"] = json.loads(context) if context else None
        medication = item.pop("medication_context_json", None)
        item["medication_context"] = json.loads(medication) if medication else None
        item["patient_text"] = _patient_own_words(item.get("message") or "")
        return item

    def contact_requests(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [self._contact_dict(row) for row in db.execute(
                "SELECT * FROM patient_contact_requests WHERE patient_id=? ORDER BY created_at DESC,request_id", (patient_id,))]

    def create_contact_request(self, patient_id: str, route: dict, activity_id: str | None, message: str) -> dict:
        with self._transaction() as db:
            patient = db.execute("SELECT published_view_json FROM patients WHERE patient_id=? AND published_view_json IS NOT NULL", (patient_id,)).fetchone()
            if not patient:
                raise ValueError("Your care pathway is not available yet.")
            report_context = route.get("report_context")
            medication_context = route.get("medication_context")
            # 所有联系入口都在保存事务内重验，普通回拨也不能沿用已失效的来源。
            from .contacts import validate_contact_request
            sources = self._source_history_db(db, patient_id)
            route = validate_contact_request(json.loads(patient["published_view_json"]), sources,
                route["route_id"], activity_id,
                report_id=report_context["report_id"] if report_context else None,
                report_revision=report_context.get("report_revision") if report_context else None,
                medication_gap_id=medication_context["gap_id"] if medication_context else None,
                medication_gap_revision=medication_context["gap_revision"] if medication_context else None,
                publication_ref=self._published_ref_db(db, patient_id))
            report_context = route.get("report_context")
            medication_context = route.get("medication_context")
            # Double-clicks and repeat submissions must not silently create a
            # queue of identical requests. A different message remains a new
            # product event rather than modifying an existing request.
            candidates = db.execute(
                "SELECT * FROM patient_contact_requests WHERE patient_id=? AND route_id=? AND COALESCE(activity_id,'')=COALESCE(?,'') AND message=? AND status='requested' ORDER BY created_at DESC",
                (patient_id, route["route_id"], activity_id, message))
            identity = lambda context: (context.get("report_id"), context.get("report_revision")) if context else None
            medication_identity = lambda context: (context.get("gap_id"), context.get("gap_revision")) if context else None
            duplicate = next((row for row in candidates
                              if identity(self._contact_dict(row)["report_context"]) == identity(report_context)
                              and medication_identity(self._contact_dict(row)["medication_context"]) == medication_identity(medication_context)), None)
            if duplicate:
                return {"request": self._contact_dict(duplicate), "created": False}
            request_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO patient_contact_requests(request_id,patient_id,route_id,service_name,activity_id,message,status,source_keys_json,report_context_json,medication_context_json,created_at) VALUES(?,?,?,?,?,?,'requested',?,?,?,?)",
                (request_id, patient_id, route["route_id"], route["service_name"], activity_id, message, _json(route["source_keys"]),
                 _json(report_context) if report_context else None, _json(medication_context) if medication_context else None, _now()))
            row = db.execute("SELECT * FROM patient_contact_requests WHERE request_id=?", (request_id,)).fetchone()
            return {"request": self._contact_dict(row), "created": True}

    def withdraw_contact_request(self, patient_id: str, request_id: str) -> dict:
        """患者撤回还没处理的回电请求：状态改为“已撤回”，医护端看得到，不会再去回电。"""
        with self._transaction() as db:
            row = db.execute("SELECT * FROM patient_contact_requests WHERE patient_id=? AND request_id=?", (patient_id, request_id)).fetchone()
            if not row:
                raise ValueError("Contact request not found.")
            if row["status"] == "requested":
                db.execute("UPDATE patient_contact_requests SET status='withdrawn',handled_at=? WHERE patient_id=? AND request_id=?", (_now(), patient_id, request_id))
            return self._contact_dict(db.execute("SELECT * FROM patient_contact_requests WHERE patient_id=? AND request_id=?", (patient_id, request_id)).fetchone())

    def complete_contact_request(self, patient_id: str, request_id: str) -> dict:
        with self._transaction() as db:
            row = db.execute("SELECT * FROM patient_contact_requests WHERE patient_id=? AND request_id=?", (patient_id, request_id)).fetchone()
            if not row:
                raise ValueError("Contact request not found.")
            if row["status"] == "requested":
                db.execute("UPDATE patient_contact_requests SET status='handled',handled_at=? WHERE patient_id=? AND request_id=?", (_now(), patient_id, request_id))
            return self._contact_dict(db.execute("SELECT * FROM patient_contact_requests WHERE patient_id=? AND request_id=?", (patient_id, request_id)).fetchone())

    def fork(self) -> Store:
        """Create an independent in-memory snapshot for an evaluation branch."""
        destination = Store(":memory:")
        try:
            with self._read() as db:
                db.backup(destination._keeper)
            return destination
        except BaseException:
            destination.close()
            raise

    def patient_language(self, patient_id: str) -> str | None:
        """患者在账号上保存的界面语言；没有保存过时返回 None。"""
        with self._read() as db:
            row = db.execute("SELECT language FROM patient_preferences WHERE patient_id=?", (patient_id,)).fetchone()
            return row[0] if row else None

    def set_patient_language(self, patient_id: str, language: str) -> None:
        with self._transaction() as db:
            db.execute("""INSERT INTO patient_preferences(patient_id,language,updated_at) VALUES(?,?,?)
                ON CONFLICT(patient_id) DO UPDATE SET language=excluded.language, updated_at=excluded.updated_at""",
                       (patient_id, language, _now()))

    def patient_languages(self) -> dict[str, str]:
        with self._read() as db:
            return {row[0]: row[1] for row in db.execute("SELECT patient_id,language FROM patient_preferences")}

    def list_patients(self) -> list[dict]:
        with self._read() as db:
            return [dict(row) for row in db.execute("SELECT patient_id,revision,history_completeness,created_at,updated_at,CASE WHEN view_json IS NOT NULL AND view_revision=revision THEN 1 ELSE 0 END AS has_current_view,CASE WHEN published_view_json IS NOT NULL THEN 1 ELSE 0 END AS has_published_view FROM patients ORDER BY patient_id")]

    def get_cached(self, cache_key: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT extraction_json,metrics_json FROM extraction_cache WHERE cache_key=?", (cache_key,)).fetchone()
            return {"extraction": json.loads(row[0]), "metrics": json.loads(row[1])} if row else None

    def get_cached_many(self, cache_keys) -> dict[str, dict]:
        """一次连接批量读取缓存；页面的译文有几千句，逐句开连接会让首屏等好几秒。"""
        keys = list(dict.fromkeys(cache_keys))
        found: dict[str, dict] = {}
        with self._read() as db:
            for start in range(0, len(keys), 500):
                chunk = keys[start:start + 500]
                rows = db.execute(f"SELECT cache_key,extraction_json,metrics_json FROM extraction_cache WHERE cache_key IN ({','.join('?' * len(chunk))})",
                                  chunk).fetchall()
                for row in rows:
                    found[row[0]] = {"extraction": json.loads(row[1]), "metrics": json.loads(row[2])}
        return found

    def put_cached(self, cache_key: str, extraction: dict, metrics: dict | None = None) -> None:
        if hasattr(extraction, "model_dump"):
            extraction = extraction.model_dump(mode="json")
        with self._transaction() as db:
            # One immutable answer is reused for one extraction-version key.
            db.execute("INSERT OR IGNORE INTO extraction_cache VALUES(?,?,?,?)", (cache_key, _json(extraction), _json(self._safe_metrics(metrics or {})), _now()))

    def replace_report_event_cache(self, cache_key: str, extraction: dict, metrics: dict | None = None) -> None:
        """只修复独立报告关系缓存；原始医疗提取仍保持不可覆盖。"""
        if not cache_key.startswith("report-events:"):
            raise ValueError("Only optional report-event metadata may replace a cached answer")
        if hasattr(extraction, "model_dump"):
            extraction = extraction.model_dump(mode="json")
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO extraction_cache VALUES(?,?,?,?)",
                       (cache_key, _json(extraction), _json(self._safe_metrics(metrics or {})), _now()))

    def replace_failed_translation(self, cache_key: str, extraction: dict, metrics: dict | None = None) -> None:
        """只允许覆盖没通过检查的患者内容译文（重试结果）；已通过的译文和医疗提取仍不可覆盖。"""
        if not cache_key.startswith("content-translation:"):
            raise ValueError("Only content translations may be retried")
        with self._transaction() as db:
            row = db.execute("SELECT extraction_json FROM extraction_cache WHERE cache_key=?", (cache_key,)).fetchone()
            if row is not None and not json.loads(row[0]).get("issues"):
                return
            db.execute("INSERT OR REPLACE INTO extraction_cache VALUES(?,?,?,?)",
                       (cache_key, _json(extraction), _json(self._safe_metrics(metrics or {})), _now()))

    def save_extraction(self, patient_id: str, source_key: str, cache_key: str,
                        extraction: dict | None = None, metrics: dict | None = None) -> None:
        if extraction is not None:
            self.put_cached(cache_key, extraction, metrics)
        with self._transaction() as db:
            db.execute("INSERT INTO source_extractions VALUES(?,?,?) ON CONFLICT(patient_id,source_key) DO UPDATE SET cache_key=excluded.cache_key", (patient_id, source_key, cache_key))

    @classmethod
    def _safe_metrics(cls, value):
        sensitive = {"api_key", "apikey", "authorization", "password", "secret", "access_token", "refresh_token", "prompt", "request", "response", "sourcepayload", "content", "messages"}
        if isinstance(value, dict):
            return {key: cls._safe_metrics(item) for key, item in value.items() if key.lower().replace("-", "_") not in sensitive}
        if isinstance(value, list):
            return [cls._safe_metrics(item) for item in value]
        return value

    def add_call(self, patient_id: str | None = None, metrics: dict | None = None, **fields) -> int:
        if isinstance(patient_id, dict):
            if metrics is not None:
                raise ValueError("Supply metrics only once")
            metrics, patient_id = patient_id, None
        value = self._safe_metrics(dict(metrics or {}, **fields))
        with self._transaction() as db:
            cursor = db.execute("INSERT INTO calls(patient_id,metrics_json,created_at) VALUES(?,?,?)", (patient_id, _json(value), _now()))
            return cursor.lastrowid

    def get_calls(self, patient_id: str | None = None) -> list[dict]:
        with self._read() as db:
            rows = db.execute("SELECT * FROM calls ORDER BY id") if patient_id is None else db.execute("SELECT * FROM calls WHERE patient_id=? ORDER BY id", (patient_id,))
            return [dict(json.loads(row["metrics_json"]), id=row["id"], patient_id=row["patient_id"], created_at=row["created_at"]) for row in rows]

    def deliveries(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [{"delivery_id": row["delivery_id"], "received_at": row["received_at"], "request": json.loads(row["request_json"]), "result": json.loads(row["result_json"])} for row in db.execute("SELECT * FROM delivery_attempts WHERE patient_id=? ORDER BY id", (patient_id,))]

    def close(self):
        if self._keeper is not None:
            self._keeper.close()
            self._keeper = None
