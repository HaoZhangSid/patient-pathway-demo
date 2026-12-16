"""把已批准的事件级患者内容投影成 History 页面可读的数据。

发布快照保存完整的 ``PatientContent`` 以保留证据和审核边界。患者端只
读取这里生成的投影：它保留患者文案、事实编号、来源和时间精度，但不猜
测旧 activity/report 路由。该模块是纯函数，不访问数据库、不调用模型。
"""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from collections import defaultdict
from copy import deepcopy
import json
import re
from typing import Any, Iterable

from .appointment_phrases import arrangement_state, phrase_lines, restates_arrangement
from .models import BoundFact, SourceEnvelope
from .patient_content_models import PatientContent, PatientCopy, PatientEvent
from .patient_events import EVENT_BUILDER_VERSION, build_patient_content_draft
from .patient_visibility import source_only_fact_ids
from .step_names import apply_step_names
from .typical_pathways import possible_next_steps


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
    "past_plan": "Earlier plan",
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


def _appointment_identities(event: dict[str, Any], fact_index: dict[str, dict[str, Any]]) -> set[str]:
    return {json.dumps(list(fact_index[fact_id].get("source_identity") or []))
            for fact_id in event.get("fact_ids", [])
            if fact_id in fact_index and fact_index[fact_id].get("fact_type") == "appointment"
            and fact_index[fact_id].get("source_identity")}


def schedule_changes(previous_view: dict[str, Any] | None, view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """同一预约（按预约事实的来源记录身份匹配）在两次发布之间的计划时间变化。

    只比较结构化的计划时间，不解析文字；两边身份不唯一对应或缺时间时不写，避免把两个预约当成一个。
    """
    current = ((view or {}).get("patient_content") or {}).get("events_by_id") or {}
    previous = ((previous_view or {}).get("patient_content") or {}).get("events_by_id") or {}
    if not current or not previous:
        return {}
    current_facts, previous_facts = _fact_index(view), _fact_index(previous_view)
    previous_by_identity: dict[str, list[dict[str, Any]]] = {}
    for event in previous.values():
        for identity in _appointment_identities(event, previous_facts):
            previous_by_identity.setdefault(identity, []).append(event)
    changes = {}
    for event_id, event in current.items():
        if event.get("kind") != "appointment" or event.get("clinical_status") in {"cancelled", "completed", "ended"}:
            continue
        now = ((event.get("planned_time") or {}).get("value"))
        candidates = {id(item): item for identity in _appointment_identities(event, current_facts)
                      for item in previous_by_identity.get(identity, [])}
        if not now or len(candidates) != 1:
            continue
        before = ((next(iter(candidates.values())).get("planned_time") or {}).get("value"))
        if not before or before == now:
            continue
        changes[event_id] = {"previous_start": before, "current_start": now,
                             "date_changed": before[:10] != now[:10],
                             "time_changed": before[11:16] != now[11:16]}
    return changes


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
            # 医院以 closes-plan 关闭安排时，证据本身是“已取消”就按取消显示，不能写成“已结束”。
            cancelled_evidence = all(fact_index[fact_id].get("status") == "cancelled" for fact_id in valid_evidence_ids)
            target_status = "cancelled" if relation.kind in {"cancels", "replaces"} or cancelled_evidence else "ended"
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


def message_title(event: dict) -> str:
    """消息类步骤的标题要让人看出是一条消息；“Influenza A test result”会被当成又做了一次检测。"""
    title = str(event.get("title") or "")
    if event.get("kind") != "message" or not title:
        return title
    if re.search(r"\b(?:message|letter|e-?mail|note|call|reply|contact)\b", title, re.I):
        return title
    first = title.split()[0]
    # 只把普通单词的首字母变小写；HbA1c、CRP 这类缩写保持原样。
    if first[1:].islower():
        title = title[0].lower() + title[1:]
    return "Message: " + title


def retire_arrangement_conditions(events: list[dict], step_time, fact_index: dict) -> None:
    """依附于某次安排的条件提醒（“电话 11:00 前没打来就申请回电”），之后已有就诊或联系发生时，移到以前的计划。"""
    happened = {"completed", "recorded", "ended"}
    for index, event in enumerate(events):
        actions = event.get("actions") or []
        if not actions:
            continue
        mine = step_time(event)
        later_contact = any(other.get("kind") in {"appointment", "contact"} and other.get("status") in happened
                            and step_time(other)[:2] > mine[:2] for other in events[index + 1:])
        if not later_contact:
            continue
        keep, retire = [], []
        for item in actions:
            facts = [fact_index.get(fact_id) or {} for fact_id in item.get("fact_ids", [])]
            text = str(item.get("text") or "")
            conditional = (facts and all(fact.get("status") == "conditional" for fact in facts)) or re.match(r"\s*If\b", text)
            # 依附于安排（提到电话、预约或具体时刻）的条件；“病情加重就联系”这类安全提醒不动。
            tied = re.search(r"\b\d{1,2}[:.]\d{2}\b|\b(?:call|calls|appointment|visit|booking|slot|arrive|arrival)\b", text, re.I)
            if conditional and tied and not re.search(r"\b(?:worse|worsen|emergency|112|116117|breathing difficulty|urgent)\b", text, re.I):
                retire.append(item)
            else:
                keep.append(item)
        if retire:
            event["actions"] = keep
            event["historical_plan_details"] = [*event.get("historical_plan_details", []), *retire]


_INSTRUCTION_END = re.compile(
    r"\b(?:until|through|up to and including)\s+(\d{1,2}) (January|February|March|April|May|June|July|August|September|"
    r"October|November|December) (\d{4})(?: at (\d{1,2}):(\d{2}))?", re.I)
_MONTH_NUMBERS = {name: index for index, name in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
     "december"), start=1)}


_TIME_TOKEN = re.compile(
    r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December)\b", re.I)


def dedupe_same_time_waiting(events: list[dict]) -> None:
    """同一步里两条“正在等……”写的是同一个日期和时段时（不同记录各复述一次），只留第一条。
    没有具体日期时间的等待各自保留，不按措辞猜是否相同。"""
    for event in events:
        seen: set[tuple[str, ...]] = set()
        kept = []
        for item in event.get("waiting") or []:
            tokens = tuple(sorted({value.casefold().replace(".", ":") for value in _TIME_TOKEN.findall(str(item.get("text") or ""))}))
            if tokens and any(":" in value for value in tokens) and tokens in seen:
                continue
            if tokens:
                seen.add(tokens)
            kept.append(item)
        if event.get("waiting"):
            event["waiting"] = kept


def retire_replaced_instructions(events: list[dict], view: dict[str, Any]) -> None:
    """后来的书面说明按来源关系（replaces-instruction）明确替换了某句旧说明时（判断见 instruction_replacement）：
    旧句子不再是“您需要做的事”，移到这一步的“以前的计划”；给出新说明的那一步记下它替换了哪句，
    首页据此提示“用药说明已更新”。医护消息是原文，不改动。"""
    replaced: dict[str, dict] = {}
    for track in view.get("tracks") or []:
        for activity in track.get("activities") or []:
            for fact_id, value in (activity.get("instruction_applicability") or {}).items():
                if value.get("reason") == "recorded_instruction_replaced" and value.get("replacement_fact_ids"):
                    replaced[fact_id] = value
    if not replaced:
        return
    by_fact = {fact_id: event for event in events for fact_id in event.get("fact_ids") or []}
    for event in events:
        if event.get("kind") == "message":
            continue
        keep, retire = [], []
        for item in event.get("actions") or []:
            ids = item.get("fact_ids") or []
            (retire if ids and all(fact_id in replaced for fact_id in ids) else keep).append(item)
        if not retire:
            continue
        event["actions"] = keep
        event["historical_plan_details"] = [*event.get("historical_plan_details", []), *retire]
        for item in retire:
            for fact_id in item.get("fact_ids") or []:
                for replacement_id in replaced[fact_id]["replacement_fact_ids"]:
                    target = by_fact.get(replacement_id)
                    if target is not None and target is not event:
                        rows = target.setdefault("replaces_instructions", [])
                        entry = {"event_id": event.get("event_id"), "text": item.get("text"), "fact_ids": item.get("fact_ids")}
                        if entry not in rows:
                            rows.append(entry)


def mark_ended_instructions(events: list[dict], cutoff) -> None:
    """说明自己写了有效期（“until 6 February 2026 at 23:59”）而这一版内容已过了这个时间：
    标出已结束，页面不再把它当成“您需要做的事”。没有写结束时间的说明不动。"""
    try:
        reference = datetime.fromisoformat(str(cutoff or "").replace("Z", "+00:00"))
    except ValueError:
        return
    helsinki = ZoneInfo("Europe/Helsinki")
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=helsinki)
    for event in events:
        ends = []
        for item in event.get("actions") or []:
            for day, month, year, hour, minute in _INSTRUCTION_END.findall(str(item.get("text") or "")):
                hour_value, minute_value = (int(hour), int(minute)) if hour else (23, 59)
                ends.append(datetime(int(year), _MONTH_NUMBERS[month.lower()], int(day), hour_value, minute_value,
                                     tzinfo=helsinki))
        if ends and max(ends) < reference:
            event["instruction_ended_at"] = max(ends).isoformat()


def retire_past_plans(events: list[dict], step_time, cutoff) -> None:
    """计划时间早于这一版内容、之后又有已发生步骤的“计划中”步骤，是以前的计划，不是当前一步。

    记录没有写它是否发生，所以不说“已完成”，只标“以前的计划”。
    """
    reference = str(cutoff or "")[:10]
    if not reference:
        return
    happened = {"completed", "recorded", "ended", "cancelled"}
    for index, event in enumerate(events):
        if event.get("status") not in {"planned", "waiting"}:
            continue
        mine = step_time(event)
        when = str(mine[1])[:10]
        if not when or when >= reference:
            continue
        if any(other.get("status") in happened and step_time(other)[:2] > mine[:2] for other in events[index + 1:]):
            event["status"] = "past_plan"
            event["status_label"] = _STATUS_LABELS["past_plan"]
            if event.get("waiting"):
                event["historical_plan_details"] = [*event.get("historical_plan_details", []), *event["waiting"]]
                event["waiting"] = []


def apply_arrangement_phrases(events: list[dict], view: dict[str, Any], cutoff) -> None:
    """预约和电话改用“状态加句式”：AI 复述预约时间、状态的句子换成按此刻状态生成的固定句式。

    只处理名称表里有、且带服务类型和联系方式的预约；其余句子不动。步骤名由 apply_step_names 统一起。
    """
    activities = {activity["id"]: activity for track in view.get("tracks") or []
                  for activity in track.get("activities") or [] if activity.get("id")}
    states = {}
    for activity_id, activity in activities.items():
        state = arrangement_state(activity, cutoff)
        if state:
            states[activity_id] = state
    if not states:
        return
    # 同一活动里的预约事实（包括 AI 从消息里提取、说的是同一次预约的那条）都归这次预约。
    owner = {fact.get("fact_id"): activity_id for activity_id in states
             for fact in activities[activity_id].get("facts") or []
             if fact.get("fact_type") == "appointment" and not fact.get("is_negated")}
    for event in events:
        own = [activity_id for activity_id, state in states.items() if state["fact_id"] in event.get("fact_ids", [])]
        placement: dict[str, tuple[str, list[str]]] = {}
        for field in ("claims", "actions", "waiting", "detail_sections"):
            kept = []
            for item in event.get(field) or []:
                ids = item.get("fact_ids") or []
                about = {owner.get(fact_id) for fact_id in ids}
                if ids and None not in about and any(restates_arrangement(str(item.get("text") or ""), states[activity_id])
                                                     for activity_id in about):
                    for activity_id in about:
                        where, evidence = placement.get(activity_id, (field, []))
                        placement[activity_id] = (where, [*evidence, *ids])
                    continue
                kept.append(item)
            event[field] = kept
        for activity_id in own:
            placement.setdefault(activity_id, ("detail_sections", []))
        for activity_id, (field, evidence) in placement.items():
            state = states[activity_id]
            lines = phrase_lines(state)
            fact_ids = list(dict.fromkeys([*evidence, state["fact_id"]]))
            make = lambda text, visibility: {"text": text, "fact_ids": fact_ids, "source_revision_refs": [],
                                             "visibility": visibility, "phrase": "appointment"}
            # 状态句放在被替换句子原来所在的位置；地点等说明紧跟其后；还要做的事放进“您需要做的事”。
            status_field = "detail_sections" if field == "waiting" else field
            block = [make(text, "summary") for text in lines["status"]]
            if status_field == "detail_sections":
                block += [make(text, "detail") for text in lines["details"]]
            elif lines["details"]:
                event["detail_sections"] = [make(text, "detail") for text in lines["details"]] + list(
                    event.get("detail_sections") or [])
            event[status_field] = block + list(event.get(status_field) or [])
            if lines["actions"]:
                event["actions"] = [make(text, "summary") for text in lines["actions"]] + list(event.get("actions") or [])


def apply_medication_phrases(events: list[dict], view: dict[str, Any], cutoff) -> None:
    """用药说明改用“状态加句式”：来源文档随附结构化用药医嘱时，AI 复述药名、剂量、间隔、上限和有效期的句子
    换成按医嘱字段和此刻状态生成的固定句式；摘要换成状态句（步骤名由 apply_step_names 统一起）。

    带条件的规则（“如果……就联系护士”）不在句式范围内，保持原样。一份文档附带多条医嘱、或医嘱字段
    不在用词表里时整步不动。
    """
    from .medication_phrases import (RECORD_MANAGEMENT, medication_state, phrase_lines, requests_in,
                                     restates_medication)

    facts = {fact["fact_id"]: fact for track in view.get("tracks") or []
             for activity in track.get("activities") or [] for fact in activity.get("facts") or []
             if fact.get("fact_id")}
    requests: dict[str, dict[str, dict]] = {}
    for fact in facts.values():
        for request in requests_in(fact):
            requests.setdefault(fact.get("source_key"), {})[request["requestId"]] = request
    states = {}
    for source_key, by_id in requests.items():
        if len(by_id) == 1:
            state = medication_state(next(iter(by_id.values())), source_key, cutoff)
            if state:
                states[source_key] = state
    for event in events:
        keys = [key for key in states if key in (event.get("source_keys") or [])]
        if event.get("kind") != "medication" or len(keys) != 1:
            continue
        source_key, state = keys[0], states[keys[0]]

        def from_source(ids):
            return bool(ids) and all((facts.get(fact_id) or {}).get("source_key") == source_key for fact_id in ids)

        placement, evidence = None, []
        for field in ("actions", "claims", "waiting", "historical_plan_details", "detail_sections"):
            kept = []
            for item in event.get(field) or []:
                ids = item.get("fact_ids") or []
                if from_source(ids) and restates_medication(str(item.get("text") or ""), state):
                    placement = placement or field
                    evidence += ids
                    continue
                if from_source(ids) and RECORD_MANAGEMENT.search(str(item.get("text") or "")):
                    # 写给病历系统的替换说明；现在适用的用法已由结构化医嘱给出。
                    continue
                kept.append(item)
            event[field] = kept
        lines = phrase_lines(state)
        fact_ids = list(dict.fromkeys(evidence)) or [fact_id for fact_id in event.get("fact_ids") or []
                                                     if (facts.get(fact_id) or {}).get("source_key") == source_key]
        make = lambda text: {"text": text, "fact_ids": fact_ids, "source_revision_refs": [],
                             "visibility": "summary", "phrase": "medication"}
        # 有效期句在前（患者先知道这份说明现在还管不管用），再是剂量和注意事项；放在被替换句子原来的位置。
        field = placement or "actions"
        event[field] = [make(text) for text in [*lines["validity"], *lines["dose"]]] + list(event.get(field) or [])
        # 这一步的状态完全由结构化医嘱决定：摘要始终用状态句，不取决于 AI 这次有没有写摘要。
        summary = event.get("summary") if isinstance(event.get("summary"), dict) else {}
        event["summary"] = {**summary, "text": lines["summary"][0], "phrase": "medication",
                            "fact_ids": summary.get("fact_ids") if from_source(summary.get("fact_ids") or []) else fact_ids,
                            "source_revision_refs": summary.get("source_revision_refs") or [],
                            "visibility": summary.get("visibility") or "summary"}
        # 是否已结束以医嘱的有效期字段为准，不再从句子里找日期。
        if state["status"] == "ended":
            event["instruction_ended_at"] = state["end"]
        else:
            event.pop("instruction_ended_at", None)


def apply_result_phrases(events: list[dict], view: dict[str, Any]) -> None:
    """检查结果改用“状态加句式”：来源报告随附结构化结果时，结果步骤里 AI 复述各项检出与否的句子
    换成按报告字段生成的固定句式，摘要换成固定的总结句。

    一份报告附带多份结构化结果、或项目和取值不在名称表里时整步不动；解释、下一步和安全提醒保持原样。
    """
    from .result_phrases import phrase_lines, report_state, reports_in, restates_result

    facts = {fact["fact_id"]: fact for track in view.get("tracks") or []
             for activity in track.get("activities") or [] for fact in activity.get("facts") or []
             if fact.get("fact_id")}
    reports: dict[str, dict[str, dict]] = {}
    for fact in facts.values():
        for report in reports_in(fact):
            reports.setdefault(fact.get("source_key"), {})[report["reportId"]] = report
    states = {}
    for source_key, by_id in reports.items():
        if len(by_id) == 1:
            state = report_state(next(iter(by_id.values())), source_key)
            if state:
                states[source_key] = state
    for event in events:
        keys = [key for key in states if key in (event.get("source_keys") or [])]
        if event.get("kind") != "result" or len(keys) != 1:
            continue
        source_key, state = keys[0], states[keys[0]]

        def from_source(ids):
            return bool(ids) and all((facts.get(fact_id) or {}).get("source_key") == source_key for fact_id in ids)

        placement, evidence = None, []
        for field in ("claims", "actions", "detail_sections"):
            kept = []
            for item in event.get(field) or []:
                ids = item.get("fact_ids") or []
                if from_source(ids) and restates_result(str(item.get("text") or ""), state):
                    placement = placement or field
                    evidence += ids
                    continue
                kept.append(item)
            event[field] = kept
        lines = phrase_lines(state)
        fact_ids = list(dict.fromkeys(evidence)) or [fact_id for fact_id in event.get("fact_ids") or []
                                                     if (facts.get(fact_id) or {}).get("source_key") == source_key]
        make = lambda text: {"text": text, "fact_ids": fact_ids, "source_revision_refs": [],
                             "visibility": "summary", "phrase": "result"}
        field = placement or "claims"
        event[field] = [make(text) for text in [*lines["results"], *lines["report"]]] + list(event.get(field) or [])
        summary = event.get("summary") if isinstance(event.get("summary"), dict) else {}
        event["summary"] = {**summary, "text": lines["summary"][0], "phrase": "result",
                            "fact_ids": summary.get("fact_ids") if from_source(summary.get("fact_ids") or []) else fact_ids,
                            "source_revision_refs": summary.get("source_revision_refs") or [],
                            "visibility": summary.get("visibility") or "summary"}


def apply_record_updates(events: list[dict], view: dict[str, Any]) -> None:
    """一步的来源里有修订或更正版记录时，记下“谁在什么时候更新了这份记录”（固定句式），
    步骤详情里如实显示；是否另发通知由通知规则决定，这里不判断改动大小。"""
    from .message_phrases import record_update_line

    documents = view.get("source_documents") or {}
    for event in events:
        rows = []
        for key in dict.fromkeys(event.get("source_keys") or []):
            line = record_update_line(documents.get(key))
            if line and line not in [row["text"] for row in rows]:
                rows.append({"text": line, "source_key": key, "authored_at": documents[key].get("authored_at")})
        if rows:
            event["record_updates"] = rows


def apply_message_verbatim(events: list[dict], view: dict[str, Any]) -> None:
    """医护写给患者的消息原样显示：消息步骤带上来源消息的原文（发信人、主题、正文各行），
    概述换成“谁在什么时候发来”的固定句，不再显示 AI 对这条消息的改写、摘要或拆句。

    原文只来自来源记录本身；来源不是消息、或一步里混有别的来源时整步不动。消息里的安排、
    提醒和危险信号仍由各自的事实带到首页、护理页等其它地方，这里不删事实，只换这一步的显示。
    """
    from .message_phrases import message_document, phrase_lines

    documents = view.get("source_documents") or {}
    for event in events:
        keys = list(dict.fromkeys(event.get("source_keys") or []))
        if event.get("kind") != "message" or len(keys) != 1:
            continue
        message = message_document(documents.get(keys[0]))
        lines = phrase_lines(message) if message else None
        if not lines:
            continue
        event["verbatim_message"] = {"source_key": keys[0], "from_line": message["from_line"],
                                     "subject_line": message["subject_line"], "lines": message["lines"],
                                     "sent_at": message["sent_at"]}
        summary = event.get("summary") if isinstance(event.get("summary"), dict) else {}
        event["summary"] = {**summary, "text": lines["summary"], "phrase": "message", "brief": lines["summary"],
                            "fact_ids": summary.get("fact_ids") or list(event.get("fact_ids") or []),
                            "source_revision_refs": summary.get("source_revision_refs") or [],
                            "visibility": summary.get("visibility") or "summary"}
        # 原文已完整显示；AI 从同一条消息拆出来的句子不再并列显示，免得同一页说两遍或说法不一。
        for field in ("claims", "actions", "waiting", "historical_plan_details", "detail_sections"):
            event[field] = []


def retire_superseded_waiting(events: list[dict], step_time) -> None:
    """“正在等……”只描述那一刻；之后已经有更晚、已发生的步骤时，它成了以前的计划。"""
    happened = {"completed", "recorded", "ended", "cancelled"}
    for index, event in enumerate(events):
        if not event.get("waiting"):
            continue
        mine = step_time(event)
        later = any(other.get("status") in happened and step_time(other)[:2] > mine[:2]
                    for other in events[index + 1:])
        if later:
            event["historical_plan_details"] = [*event.get("historical_plan_details", []), *event["waiting"]]
            event["waiting"] = []


def standing_safety_item(text: str, facts: list[dict]) -> bool:
    """步骤结束后仍然有效的按条件安全提醒（“病情加重就联系……”）。

    依附于这次安排本身的条件（“电话 11:00 前没打来就……”）随安排结束而失效。
    """
    tied = re.search(r"\b\d{1,2}[:.]\d{2}\b|\b(?:call|calls|appointment|visit|booking|slot|arrive|arrival)\b", text, re.I)
    return bool(facts) and not tied and all(fact.get("status") == "conditional" for fact in facts)


def same_day_time(date_value: str, facts: list[dict]) -> str:
    """只有日期时，用这一步自己的事实里同一天带时刻的时间排序（如预约 09:20）；没有就保持日期，不虚构时刻。"""
    timed = sorted(str(fact.get(key)) for fact in facts
                   for key in ("performed_start", "scheduled_start", "occurred_at", "clinical_time")
                   if str(fact.get(key) or "").startswith(date_value) and "T" in str(fact.get(key)))
    return timed[0] if timed else date_value


def brief_text(text: str, limit: int = 200) -> str:
    """首页卡只放开头一两句完整的话；全文仍在步骤详情里，不在句子中间截断。"""
    sentences = [part for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part]
    if not sentences:
        return text
    kept = [sentences[0]]
    for sentence in sentences[1:]:
        if len(" ".join(kept + [sentence])) > limit:
            break
        kept.append(sentence)
    return " ".join(kept)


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


_GENERIC_STEP_TITLES = {
    "doctor's appointment", "nurse assessment", "first contact about your symptoms",
    "doctor reviewed your test result", "contact with your care team", "care visit",
    "appointment information", "clinical assessment", "test result",
}


# 只说“谁＋哪类就诊／联系”的词；全部由这些词组成的标题不含诊断或检查内容。
_GENERIC_TITLE_WORDS = {
    "a", "an", "the", "your", "you", "with", "about", "for", "from", "to", "of", "and",
    "doctor", "doctor's", "doctors", "physician", "physician's", "gp", "nurse", "nurse's", "care", "team",
    "health", "centre", "center", "clinic", "laboratory", "lab",
    "appointment", "assessment", "visit", "call", "phone", "follow-up", "follow", "up", "review", "reviewed",
    "message", "consultation", "contact", "first", "symptoms", "information", "clinical",
    "test", "tests", "result", "results", "sample", "collection", "collected", "testing",
    "booked", "completed", "planned", "updated", "medicine", "instructions",
}


def _is_generic_step_title(title: str) -> bool:
    text = (title or "").strip().casefold()
    if text in _GENERIC_STEP_TITLES:
        return True
    words = re.findall(r"[a-z][a-z'’-]*", text.replace("’", "'"))
    return bool(words) and all(word in _GENERIC_TITLE_WORDS for word in words)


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
    # 只说“哪类就诊”的通用名称不含任何事实内容，不会泄露被隐藏的事实，可以保留。
    if fallback and _is_generic_step_title(fallback):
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


_NEGATED_WORD = re.compile(r"\b(?:no|not|never|without|cannot|can't|don't|do not)\s+(?:be\s+|is\s+|was\s+|need\s+)?([a-z]+)", re.I)
_CLOCK_TIMES = re.compile(r"(?<!\d)(\d{1,2})[:.](\d{2})(?!\d)")


# 只是“去、参加”的动词，不带新信息。
_RESTATEMENT_VERBS = {"attend", "come", "go", "visit", "please", "booked", "book", "scheduled", "appointment"}


def _restatement_parts(text: str) -> tuple[set[str], set[str]]:
    from .event_wording import _content_tokens
    clocks = {f"{int(hour):02d}:{minute}" for hour, minute in _CLOCK_TIMES.findall(text or "")}
    # 被否定的词单独成词：“no fasting”与“fasting is needed”不能互相顶替。
    marked = _NEGATED_WORD.sub(lambda match: f"negated{match.group(1).casefold()}", text or "")
    return _content_tokens(marked) - _RESTATEMENT_VERBS, clocks


def _drop_restated_copy(merged: dict[str, Any], fact_index: dict[str, dict[str, Any]]) -> None:
    """同一预约被两份记录（就诊记录＋医院预约记录）各写一遍时，患者只读到一遍。

    只在“同一预约”合并后的这一步里做：某条待办或详情的内容词和钟点都已经被这一步其它句子
    完整说过（被否定的词按否定算），它就不再单独显示；它引用的事实并入说得最完整的那句，来源仍可追溯。
    概述（claims）不删。优先去掉没有预约编号的转述句（就诊记录里的“已预约…”），保留预约记录本身。
    """
    fields = ("actions", "detail_sections")
    pool: list[tuple[str, dict[str, Any]]] = [("claims", item) for item in merged.get("claims", [])]
    pool += [(field, item) for field in fields for item in merged.get(field, [])]
    if len(pool) < 2:
        return

    def explicit(item: dict[str, Any]) -> bool:
        return any((fact_index.get(fact_id) or {}).get("explicit_id") for fact_id in item.get("fact_ids") or [])

    parts = {id(item): _restatement_parts(str(item.get("text") or "")) for _, item in pool}
    title_tokens = _restatement_parts(str(merged.get("title") or ""))[0]
    dropped: set[int] = set()
    # 没有预约编号的转述句先考虑；同类里短句先考虑（长句通常更完整）。
    candidates = sorted((entry for entry in pool if entry[0] in fields),
                        key=lambda entry: (explicit(entry[1]), len(str(entry[1].get("text") or ""))))
    for field, item in candidates:
        tokens, clocks = parts[id(item)]
        if not tokens:
            continue
        others = [other for _, other in pool if other is not item and id(other) not in dropped]
        # 这一步的标题也算已经告诉患者的内容（“Blood and urine collection”）。
        covered_tokens = set().union(title_tokens, *(parts[id(other)][0] for other in others))
        covered_clocks = set().union(*(parts[id(other)][1] for other in others)) if others else set()
        if not tokens <= covered_tokens or not clocks <= covered_clocks:
            continue
        dropped.add(id(item))
        keeper = max(others, key=lambda other: len(parts[id(other)][0] & tokens))
        keeper["fact_ids"] = list(dict.fromkeys([*(keeper.get("fact_ids") or []), *(item.get("fact_ids") or [])]))
        refs = [*(keeper.get("source_revision_refs") or [])]
        for ref in item.get("source_revision_refs") or []:
            if ref not in refs:
                refs.append(ref)
        keeper["source_revision_refs"] = refs
    for field in fields:
        merged[field] = [item for item in merged.get(field, []) if id(item) not in dropped]


def _instant(value: Any) -> datetime | None:
    text = str(value or "")
    if "T" not in text:
        return None  # 只有日期的记录不能证明发生在哪个时段
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=ZoneInfo("Europe/Helsinki"))


def _performed_bookings(events: list[dict[str, Any]], fact_index: dict[str, dict[str, Any]],
                        same=lambda event_id: event_id) -> list[tuple[str, str]]:
    """还没收到预约系统“已完成”记录时，已发生的就诊／采样／电话和它的预约是同一步。

    只在三点都成立时配对：同一类预约（按记录明确的概念或作者角色，见 step_names.event_service）、
    发生时间落在预约时段内（开始前 30 分钟到结束后 90 分钟），并且双方都只有这一个候选。
    same 把已确认是同一预约（或同一步）的几个事件归到一起，按归并后的一步计数。
    返回 (已发生的一步, 预约) 的事件编号。
    """
    from datetime import timedelta
    from .step_names import event_service

    def rows(event):
        return [fact_index[fact_id] for fact_id in event.get("fact_ids", []) if fact_id in fact_index]

    planned, happened = [], []
    for event in events:
        facts = rows(event)
        service = event_service(event, facts)
        if not service:
            continue
        if event.get("kind") == "appointment" and event.get("status") in {"planned", "waiting"}:
            booked = [fact for fact in facts if fact.get("fact_type") == "appointment" and fact.get("status") != "cancelled"]
            start = _instant((event.get("planned_time") or {}).get("value"))
            starts = {_instant(fact.get("scheduled_start")) for fact in booked} - {None}
            if not start and len(starts) == 1:
                start = starts.pop()
            if not start:
                continue
            ends = [_instant(fact.get("scheduled_end")) for fact in booked
                    if _instant(fact.get("scheduled_start")) == start]
            end = max([moment for moment in ends if moment] or [start])
            planned.append((event["event_id"], service, start - timedelta(minutes=30), end + timedelta(minutes=90)))
        elif event.get("kind") != "appointment" and event.get("status") in {"completed", "recorded"}:
            moments = {_instant(fact.get(key)) for fact in facts if fact.get("fact_type") != "appointment"
                       and not fact.get("is_historical") for key in ("performed_start", "occurred_at", "clinical_time")} - {None}
            if moments:
                happened.append((event["event_id"], service, moments))
    candidates = [(done, booking) for booking, service, early, late in planned
                  for done, other, moments in happened
                  if other == service and any(early <= moment <= late for moment in moments)]
    pairs = {(same(done), same(booking)) for done, booking in candidates}
    return [(done, booking) for done, booking in pairs
            if sum(1 for item in pairs if item[0] == done) == 1
            and sum(1 for item in pairs if item[1] == booking) == 1]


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

    fulfilled_roots: set[str] = set()
    for event in events:
        for relation in event.get("relations", []):
            target_id = relation.get("target_event_id")
            target = by_id.get(target_id)
            if relation.get("kind") == "corroborates-same-arrangement" and target:
                union(event["event_id"], relation["target_event_id"])
            elif relation.get("kind") == "fulfills" and target:
                # fulfills 只在医院预约记录用 completionSourceId＋completionQuote 指明这份临床
                # 记录时建立（patient_events）。就诊记录本身是“已记录”，被引用的可以是就诊原因
                # 等任何本次事实；这里只排除否定和既往史，不再要求事实自身是“已执行”。
                evidence_ids = set(relation.get("evidence_fact_ids", []))
                evidence = [fact_index.get(fact_id) for fact_id in evidence_ids]
                if (event.get("kind") != "appointment" and target.get("kind") == "appointment"
                        and event.get("status") in {"completed", "recorded"}
                        and target.get("status") in {"ended", "completed"}
                        and evidence_ids and all(
                            fact and not fact.get("is_negated") and not fact.get("is_historical")
                            for fact in evidence
                        )):
                    union(event["event_id"], target_id)
                    fulfilled_roots.add(event["event_id"])

    # 预约系统的“已完成”记录还没到，但已发生的就诊／采样／电话明确是这次预约：合成一步，显示已完成。
    performed = _performed_bookings(events, fact_index, find)
    booked_roots = {booking for _, booking in performed}
    # 这些预约已经做完：它们的“已约”句子和依附于预约的提醒（“11:00 前没打来就……”）属于以前的安排。
    carried_out = {event["event_id"] for event in events if find(event["event_id"]) in booked_roots}
    for done, booking in performed:
        union(done, booking)
        fulfilled_roots.add(done)

    # 同一份记录被分成两个同名步骤（如随访电话本身，和同一份电话记录里的结果复述、痊愈判断）：
    # 对患者是同一件事。只在标题相同、都已发生，且一方的来源记录全部包含在另一方之中时合并；
    # 两次各有完成记录的电话来源互不包含，不会被合并。
    happened = {"completed", "recorded", "ended"}
    titled: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        if event.get("kind") in {"appointment", "contact", "assessment"} and event.get("status") in happened:
            # 标题末尾的状态词（“…call completed”“…booked”）不改变它是哪件事。
            name = re.sub(r"\W+", " ", str(event.get("title") or "")).strip().casefold()
            name = re.sub(r"(?:\s+(?:completed|done|booked|booking|scheduled|arranged|recorded|confirmed))+$", "", name)
            name = re.sub(r"^(?:(?:completed|booked|scheduled|arranged|planned|confirmed)\s+)+", "", name)
            titled[name].append(event)
    for title, rows in titled.items():
        if not title or len(rows) < 2:
            continue
        for index, left in enumerate(rows):
            for right in rows[index + 1:]:
                left_sources, right_sources = set(left.get("source_keys") or []), set(right.get("source_keys") or [])
                if left_sources and right_sources and (left_sources <= right_sources or right_sources <= left_sources):
                    union(left["event_id"], right["event_id"])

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
        clinical = [row for row in rows if row["event_id"] in fulfilled_roots]
        # 同一预约的多个版本以最新收到的记录为准：后来的取消、改期不能被较早的“已约／已结束”盖过。
        latest_recorded = max((row.get("recorded_at") or "" for row in rows), default="")
        latest_cancelled = [row for row in rows if row.get("status") == "cancelled"
                            and (row.get("recorded_at") or "") == latest_recorded and latest_recorded]
        primary = clinical[0] if len(clinical) == 1 else latest_cancelled[0] if latest_cancelled else max(rows, key=lambda row: (
            status_rank.get(row.get("status"), 0),
            1 if re.search(r"completed|collected|performed", row.get("title", ""), re.I) else 0,
            len(row.get("claims", [])) + len(row.get("actions", [])) + len(row.get("detail_sections", [])),
            row.get("event_id", ""),
        ))
        merged = deepcopy(primary)
        # 底层事件身份不变；这里只是患者看到的一步，记录由哪些事件组成。
        merged["member_event_ids"] = [row["event_id"] for row in rows]
        # 同一预约的计划时间以最新收到的那一版为准（医院改期后不能仍显示原分诊记录里的旧时间），
        # 改期前后的对比也随之带上。已有执行记录的一步保持主体时间不变。
        if not clinical:
            # 同一预约改期、确认后仍是患者最早认识的那个名字：名称不随后来记录的措辞变化。
            titled = [row for row in rows if row.get("title")]
            if titled:
                merged["title"] = min(titled, key=lambda row: (row.get("recorded_at") or "", row.get("event_id", "")))["title"]
            planned = [row for row in rows if (row.get("planned_time") or {}).get("value")]
            if planned:
                newest = max(planned, key=lambda row: (row.get("recorded_at") or "", row.get("event_id", "")))
                merged["planned_time"] = deepcopy(newest["planned_time"])
            changed = [row for row in rows if row.get("schedule_change")]
            if changed:
                latest_change = max(changed, key=lambda row: row.get("recorded_at") or "")
                merged["schedule_change"] = deepcopy(latest_change["schedule_change"])
                # 改期后，较早版本里的待办（如旧到达时间）只作当时的安排保留，不再当成现在要做的事；
                # 最新版本自己的准备事项仍是当前待办。
                older = [row for row in rows if (row.get("recorded_at") or "") < (latest_change.get("recorded_at") or "")]
                if older:
                    stale = _merge_copy_items([item for row in older for item in row.get("actions", [])])
                    keep = _merge_copy_items([item for row in rows if row not in older for item in row.get("actions", [])])
                    merged["_stale_actions"] = stale
                    merged["_current_actions"] = keep
        if len(clinical) == 1:
            merged["status"] = "completed"
            merged["status_label"] = _STATUS_LABELS["completed"]
        merged["fact_ids"] = list(dict.fromkeys(fact_id for row in rows for fact_id in row.get("fact_ids", [])))
        merged["source_keys"] = list(dict.fromkeys(source for row in rows for source in row.get("source_keys", [])))
        for field in ("claims", "actions", "historical_plan_details", "waiting", "changes", "detail_sections", "missing_fields"):
            merged[field] = _merge_copy_items([item for row in rows for item in row.get(field, [])])
        bookings_done = [row for row in rows if row["event_id"] in carried_out]
        if bookings_done and len(clinical) == 1:
            def outdated(item):
                return not standing_safety_item(str(item.get("text") or ""),
                                                [fact_index.get(fact_id) or {} for fact_id in item.get("fact_ids", [])])
            texts = {str(item.get("text") or "").strip() for row in bookings_done
                     for field in ("claims", "actions", "waiting") for item in row.get(field, []) if outdated(item)}
            retired = []
            for field in ("claims", "actions", "waiting"):
                retired += [item for item in merged[field] if str(item.get("text") or "").strip() in texts]
                merged[field] = [item for item in merged[field] if str(item.get("text") or "").strip() not in texts]
            merged["historical_plan_details"] = _merge_copy_items([*merged["historical_plan_details"], *retired])
        stale_actions, current_actions = merged.pop("_stale_actions", None), merged.pop("_current_actions", None)
        if stale_actions is not None:
            current_texts = {str(item.get("text") or "").strip() for item in current_actions}
            merged["actions"] = current_actions
            merged["historical_plan_details"] = _merge_copy_items([
                *merged["historical_plan_details"],
                *(item for item in stale_actions if str(item.get("text") or "").strip() not in current_texts)])
        if merged.get("summary"):
            # 主体概述是这一步的总述；其它成员（如预约记录）的概述并入详情，而不是消失。
            merged["claims"] = []
            merged["detail_sections"] = _merge_copy_items([
                *(row["summary"] for row in rows if row is not primary and row.get("summary")),
                *(item for row in rows if row is not primary and not row.get("summary") for item in row.get("claims", [])),
                *merged["detail_sections"]])
        for field in ("claims", "actions", "detail_sections"):
            merged[field] = [dict(item) for item in merged.get(field, [])]
        _drop_restated_copy(merged, fact_index)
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
        # 步骤结束后，按条件执行的安全提醒（“病情加重就联系……”）仍然有效，不归入以前的计划。
        still_valid = ([item for item in copy.actions
                        if standing_safety_item(item.text, [fact_index.get(fact_id) or {} for fact_id in item.fact_ids])]
                       if closed else [])
        actions = (_visible_copy_items(still_valid, hidden_ids) if closed
                   else _visible_copy_items(copy.actions, hidden_ids))
        waiting = [] if closed else _visible_copy_items(copy.waiting, hidden_ids)
        summary = (copy.summary.model_dump(mode="json") if copy.summary
                   and copy.summary.visibility != "source_only"
                   and not (set(copy.summary.fact_ids) & hidden_ids) else None)
        claims = ([] if summary or copy.wording_edited
                  else _visible_copy_items(copy.claims, hidden_ids))
        historical_plan_details = (_visible_copy_items([item for item in [*copy.actions, *copy.waiting]
                                                        if item not in still_valid], hidden_ids)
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
            "schedule_change": content.schedule_changes.get(event.event_id),
            "detail_sections": details,
            "missing_fields": missing_fields,
            "source_keys": source_keys,
            "relations": safe_relations,
            "fact_ids": visible_ids,
            "legacy_detail_route": _activity_route(view, safe_event),
        })
    events = _collapse_same_arrangement_events(events, fact_index)
    # 合并后的步骤以主体记录的时间重新排序；只到日期的时间按当天排在有时刻的记录之后。
    def step_time(event):
        occurred = (event.get("occurred_time") or {}).get("value")
        planned = (event.get("planned_time") or {}).get("value")
        # 还没发生的步骤按计划发生的时间排，而不是按预约被记下的时间。
        value = (planned or occurred) if event.get("status") in {"planned", "waiting"} else (occurred or planned)
        if value and "T" not in value:
            value = same_day_time(value, [fact_index.get(fact_id) or {} for fact_id in event.get("fact_ids", [])])
        pending = 1 if event.get("status") in {"planned", "waiting"} else 0
        if not value:
            return (1, "", pending, event["event_id"])
        if "T" not in value:
            return (0, value + "T23:59:59", pending, event["event_id"])
        try:
            instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
            key = instant.astimezone(timezone.utc).isoformat() if instant.tzinfo else instant.isoformat()
        except ValueError:
            key = value + "T23:59:59"
        return (0, key, pending, event["event_id"])
    events.sort(key=step_time)
    for event in events:
        event["title"] = message_title(event)
    retire_superseded_waiting(events, step_time)
    retire_past_plans(events, step_time, content.cutoff)
    retire_arrangement_conditions(events, step_time, fact_index)
    retire_replaced_instructions(events, view)
    mark_ended_instructions(events, content.cutoff)
    apply_arrangement_phrases(events, view, content.cutoff)
    apply_medication_phrases(events, view, content.cutoff)
    apply_result_phrases(events, view)
    apply_message_verbatim(events, view)
    apply_record_updates(events, view)
    # Clinical Notes 的结构化分节（测量表、样本信息、结果标签、治疗决定），只读结构化事实。
    from .clinical_notes import apply_note_sections
    apply_note_sections(events, view)
    # 标题最后按固定清单统一起名（步骤类型、经手人、所属预约），不用 AI 或记录里某项的名字。
    apply_step_names(events, view)
    dedupe_same_time_waiting(events)
    for event in events:
        summary = event.get("summary")
        if isinstance(summary, dict) and isinstance(summary.get("text"), str):
            summary["brief"] = brief_text(summary["text"])
    return {
        "schema_version": PATIENT_HISTORY_SCHEMA_VERSION,
        "patient_id": content.patient_id,
        "cutoff": content.cutoff,
        "events": events,
        # 一般就医流程里病人当前位置之后的步骤（一般知识，不是个人计划）；只用已收到的记录推出。
        "possible_next": possible_next_steps(events, view),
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
