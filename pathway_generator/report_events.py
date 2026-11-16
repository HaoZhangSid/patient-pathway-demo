"""来源中的报告动作；动作发生与对象确定分别保留。"""
from __future__ import annotations

from hashlib import sha256
import json
import re
from .temporal_instructions import local_day, unique_instant


_ACTUAL = {"performed", "final", "completed", "confirmed", "reported", "active"}
_ROLE = r"nurse|physician|doctor|clinician|radiologist|surgeon|care team"
_OBJECT = r"(?:reports?|results?|findings|culture|radiograph|radiography|x[ -]?ray|ultrasound|sonography|MRI|magnetic resonance|CT|computed tomography|PCR|laboratory|blood test|imaging)"


def _completed_contact(fact):
    """保留明确完成的电话事实，报告对象仍需另行查证。"""
    text = str(fact.get("text") or "")
    quotes = [str(q) for q in fact.get("evidence_quotes", []) if q]
    explicit_completion = re.fullmatch(r"\s*(?:a |the )?(?:telephone|phone|results? call)(?: review| contact)? (?:took place|was completed|was performed|completed)[.!]?\s*", text, re.I)
    recorded_conversation = (re.match(r"\s*(?:During|At|In)\s+(?:a |the )?(?:telephone|phone)\s+(?:review|contact|consultation)\b", text, re.I)
                             and any(re.match(r"\s*(?:Telephone|Phone)(?: review| contact| consultation)?\s*:", q, re.I) for q in quotes))
    if (fact.get("fact_type") != "communication" or fact.get("status") not in _ACTUAL
            or not (explicit_completion or recorded_conversation)):
        return []
    quote = quotes[0] if quotes else text
    recipient = _recipient(quote)
    if recipient == "unspecified" and re.search(r"\bpatient\b", quote, re.I):
        recipient = "patient"
    return [{"action": "contact", "status": _status(fact, text), "performer_role": _role(text),
             "recipient": recipient, "object_text": "the result", "report_reference": None,
             "report_revision": None, "test_date": None, "result_names": [],
             "evidence_quote": quote, "occurred_at": None,
             "legacy": True, "source_result_context": True}]


def _role(text):
    match = re.search(r"\b(" + _ROLE + r")\b", text, re.I)
    return match.group(1).lower() if match else None


def _recipient(text):
    if re.search(r"\b(?:with|to)\s+(?:the\s+)?(?:patient|you)\b", text, re.I):
        return "patient"
    if re.search(r"\b(?:with|to)\s+(?:the\s+)?(?:caregiver|carer|family|partner|relative)\b", text, re.I):
        return "caregiver"
    if re.search(r"\b(?:with|to)\s+(?:the\s+)?(?:physician|doctor|nurse|clinician)\b", text, re.I):
        return "clinician"
    return "unspecified"


def _status(fact, text):
    if fact.get("is_historical"):
        return "historical"
    if fact.get("is_negated") and fact.get("fact_type") != "result" or re.search(
            r"\b(?:not|never|no|without|did not|not yet)\b.{0,35}\b(?:explain|discuss|review|book|arrang|schedul)"
            r"|\b(?:explanation|discussion|review)\b.{0,25}\b(?:not|no|pending)\b", text, re.I):
        return "negated"
    if fact.get("status") in {"planned", "booked", "ordered", "requested", "cancelled", "stopped", "refuted"}:
        return "planned" if fact.get("status") in {"planned", "booked", "ordered", "requested"} else "negated"
    return "completed" if fact.get("status") in _ACTUAL else "planned"


def _sentences(text):
    # 分号不必割裂“结果：甲……；乙……”的同一段对象上下文。
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+|\r?\n", text) if part.strip()]


def _legacy_events(fact):
    """旧缓存只从有动作证据的句子补关系，不改变原有医疗事实。"""
    text = str(fact.get("text") or "")
    quotes = list(dict.fromkeys(str(q) for q in fact.get("evidence_quotes", []) if q))
    candidates = quotes or ([text] if text else [])
    output = []
    for quote in candidates:
        for sentence in _sentences(quote):
            # “patient reports pain”中的 reports 是“说”，不是检查报告；
            # 电话问诊的标题也不能凭一个 review 就变成查看检查结果。
            subject = re.sub(r"\b(?:the\s+)?(?:patient|he|she|they|you)\s+reports?\b", "the patient says", sentence, flags=re.I)
            subject = re.sub(r"^\s*(?:Telephone|Phone)(?: review| contact)?\s*:\s*", "", subject, flags=re.I)
            if not re.search(r"\b" + _OBJECT + r"\b", subject, re.I):
                continue
            status = _status(fact, sentence)
            recipient = _recipient(sentence)
            actions = []
            if re.search(r"\b(?:review(?:ed|s)?|review of|viewed|checked|read)\b", subject, re.I):
                actions.append("review")
            if re.search(r"\b(?:explained|discussed)\b", subject, re.I) or (
                    "review" in actions and recipient in {"patient", "caregiver"}):
                actions.append("discussion")
            if re.search(r"\b(?:telephone|phone|results? call)\b", sentence, re.I) and (
                    actions or fact.get("fact_type") in {"appointment", "order"}):
                actions.append("contact")
            if not actions:
                actions.append("reference")
            # 动作对象优先使用动作后的名词段，避免同句不同事项互相借对象。
            passive = re.search(r"(?:^|[.;]\s*)(.*?\b(?:reports?|results?))\s+(?:was|were|is|are|has been|have been)\s+(?:reviewed|explained|discussed|viewed|checked|read)\b", sentence, re.I)
            match = re.search(r"\b(?:review(?:ed|s)?|review of|explained|discussed|viewed|checked|read)\s+(.*?)(?=\s+(?:with|to|by)\b|[.;]|$)", sentence, re.I)
            obj = passive.group(1).strip() if passive else match.group(1).strip() if match else sentence
            obj = re.sub(r"\band (?:clinical progress|prior plan|the plan|care plan)\b.*", "", obj, flags=re.I).strip()
            for action in actions:
                output.append({"action": action, "status": status, "performer_role": _role(sentence),
                               "recipient": recipient, "object_text": obj, "report_reference": None,
                               "report_revision": None, "test_date": None, "result_names": [],
                               "evidence_quote": sentence, "occurred_at": None, "legacy": True})
    # 已有事实明确记“电话完成”，但引文仅描述通话内容时仍保留真实联系。
    if not any(e["action"] == "contact" for e in output):
        output.extend(_completed_contact(fact))
    return output


def source_events(group):
    """为一份来源返回独立事件；同句同动作合并，保留所有原事实引用。"""
    merged = {}
    for activity, fact in group["rows"]:
        declared = fact.get("report_events") or []
        values = ([dict(value) for value in declared] if declared else
                  _completed_contact(fact) if fact.get("report_events_verified") else _legacy_events(fact))
        for value in values:
            if value.get("action") not in {"reference", "review", "discussion", "contact"}:
                continue
            quote = str(value.get("evidence_quote") or "").strip()
            if not quote:
                continue
            # 新事件由提取层校验原文；旧缓存引文也必须来自该事实或来源。
            source = str(group["meta"].get("content") or "")
            evidence = [str(q) for q in fact.get("evidence_quotes", [])]
            if quote not in source and not any(quote in q for q in evidence) and quote != fact.get("text"):
                continue
            if fact.get("is_historical"):
                value["status"] = "historical"
            elif fact.get("is_negated") and fact.get("fact_type") != "result":
                value["status"] = "negated"
            value.setdefault("status", _status(fact, quote))
            value.setdefault("recipient", "unspecified")
            value.setdefault("result_names", [])
            value.setdefault("object_text", "the result")
            value.setdefault("performer_role", None)
            value["evidence_quote"] = quote
            # 结果事实的发生日期是检测日期，不能借给附着在它上面的讨论。
            actual_time = value.get("occurred_at")
            if not actual_time and fact.get("fact_type") != "result":
                actual_time = fact.get("occurred_at") or fact.get("performed_start") or fact.get("clinical_time")
            value.update(occurred_at=actual_time, event_time_qualified=True)
            token = json.dumps([group["identity"], group["revision"], value["action"], value["status"],
                                value.get("performer_role"), value["recipient"], quote,
                                value["object_text"], value.get("report_reference"), value.get("report_revision"),
                                sorted(value.get("result_names", [])), value.get("test_date"), actual_time], sort_keys=True)
            event = merged.setdefault(token, {**value,
                "event_id": "report-event-" + sha256(token.encode()).hexdigest()[:20],
                "source_keys": list(group["source_keys"]), "rows": [], "source": group})
            event["rows"].append((activity, fact))
    return list(merged.values())


def _compatible_times(values):
    for i, first in enumerate(values):
        for second in values[i + 1:]:
            a, b = unique_instant(first), unique_instant(second)
            if a and b:
                if a != b:
                    return False
            elif not local_day(first) or local_day(first) != local_day(second):
                return False
    return True


def _same_statement_events(events):
    """同段动作可由多条结果事实承载；合并时保留全部对象和原证据。"""
    groups = {}
    for event in events:
        token = (tuple(event["source"]["identity"]), event["source"]["revision"],
                 event["action"], event["status"], event.get("performer_role"), event["recipient"],
                 event["evidence_quote"], event.get("report_reference"), event.get("report_revision"), event.get("test_date"))
        groups.setdefault(token, []).append(event)
    output = []
    for group in groups.values():
        times = list(dict.fromkeys(event.get("occurred_at") for event in group if event.get("occurred_at")))
        if len(group) == 1 or not _compatible_times(times):
            output.extend(group)
            continue
        ordered = sorted(group, key=lambda event: event["event_id"])
        item = {**ordered[0]}
        item["event_ids"] = sorted({identifier for event in ordered for identifier in event.get("event_ids", [event["event_id"]])})
        item["object_text"] = "; ".join(sorted({event["object_text"] for event in ordered}, key=str.casefold))
        item["result_names"] = sorted({name for event in ordered for name in event.get("result_names", [])}, key=str.casefold)
        item["source_keys"] = sorted({key for event in ordered for key in event["source_keys"]})
        item["occurred_at"] = max(times, key=len) if times else None
        item["event_time_qualified"] = True
        rows = {(activity.get("id"), fact.get("fact_id")): (activity, fact)
                for event in ordered for activity, fact in event["rows"]}
        item["rows"] = [rows[key] for key in sorted(rows, key=lambda value: tuple(str(part) for part in value))]
        supporting = {(activity.get("id"), fact.get("fact_id")): (activity, fact)
                      for event in ordered for activity, fact in event.get("supporting_rows", [])}
        item["supporting_rows"] = [supporting[key] for key in sorted(supporting, key=str)]
        item["supporting_quotes"] = sorted({quote for event in ordered for quote in event.get("supporting_quotes", [])})
        output.append(item)
    return output

