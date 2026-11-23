"""从准确正式预约的准备字段重建适用性；不重写旧缓存中的事实。"""
from __future__ import annotations

import re
from copy import deepcopy

from .arrangement_text import normalized_arrangement_text
from .temporal_instructions import local_day, unique_instant


_PENDING = {"ordered", "planned", "booked", "active"}
_ENDED = {"completed", "performed", "cancelled", "stopped", "refuted"}
_SOURCE_STATUS = {"requested": "ordered", "accepted": "planned", "fulfilled": "completed",
                  "implemented": "active", "proposed": "planned"}
_CONDITIONAL = re.compile(r"\b(?:if|unless|whenever|when|once|until|as needed|provided that|in case)\b", re.I)
_APPOINTMENT_KINDS = {"appointment", "home_visit_booking", "expected_contact_window", "recall_plan"}


def _not_future(value, cutoff):
    first, last = unique_instant(value), unique_instant(cutoff)
    return bool(first and last and first <= last)


def _same_time(left, right):
    first, last = unique_instant(left), unique_instant(right)
    return first == last if first and last else left == right


def _verified(fact, source, as_of):
    identity = list(fact.get("source_identity") or [])
    return bool(len(identity) == 3 and source.get("source_identity") == identity
                and fact.get("source_revision") and source.get("source_revision") == fact["source_revision"]
                and source.get("operation") != "retract"
                and not fact.get("is_historical") and not fact.get("is_negated")
                and _same_time(source.get("authored_at"), fact.get("authored_at"))
                and _not_future(fact.get("authored_at"), as_of)
                and _not_future(fact.get("received_at"), as_of))


def _formal_parents(activity, as_of, documents):
    result = []
    for fact in activity.get("facts", []):
        source = documents.get(fact.get("source_key"), {})
        if (fact.get("fact_type") == "appointment" and _verified(fact, source, as_of)
                and source.get("recordType") == "HospitalArrangement"
                and source.get("kind") in {"appointment", "home_visit_booking", "expected_contact_window", "recall_plan"}
                and source.get("arrangementId") and source["arrangementId"] == fact.get("explicit_id")
                and _SOURCE_STATUS.get(source.get("status"), source.get("status")) == fact.get("status")
                and all(_same_time(source.get(field), fact.get(key)) for field, key in
                        (("scheduledStart", "scheduled_start"), ("scheduledEnd", "scheduled_end")))
                and any(quote and quote in source.get("content", "") for quote in fact.get("evidence_quotes", []))):
            result.append((fact, source))
    return result


def _bound_preparation(fact, parent, source, as_of):
    scope = fact.get("instruction_scope") or {}
    preparation = source.get("preparation") or ""
    return bool(fact.get("fact_type") == "instruction" and fact.get("activity_type") != "medication"
                and _verified(fact, source, as_of)
                and fact.get("source_key") == parent.get("source_key")
                and fact.get("explicit_id") == parent.get("explicit_id")
                and scope.get("kind", "unknown") in {"unknown", "event"}
                and scope.get("context_basis") != "unresolved"
                and scope.get("reference_id") in {None, parent["explicit_id"]}
                and not any(scope.get(key) for key in ("condition", "starts_at", "ends_at", "end_condition", "stage"))
                and fact.get("status") != "conditional"
                and (fact.get("patient_use") is None or
                     (fact.get("patient_use") == "action" and fact.get("responsible_party") == "patient"))
                and fact.get("responsible_party") not in {"care_team", "caregiver"}
                and fact.get("text") and fact["text"] in preparation
                and any(quote and quote in preparation and fact["text"] in quote
                        for quote in fact.get("evidence_quotes", [])))


def _reviewed_arrangement_parents(activity, as_of, documents):
    """预约与正式医嘱共用的原生安排身份；不从相似标题推断父事件。"""
    parents = []
    for fact in activity.get("facts", []):
        source = documents.get(fact.get("source_key"), {})
        kind = source.get("kind")
        expected_type = "appointment" if kind in _APPOINTMENT_KINDS else "order"
        expected_text, scope_quote = normalized_arrangement_text(
            source.get("content") or "", source.get("preparation"))
        scope = fact.get("instruction_scope") or {}
        scope_evidence = scope.get("evidence_quotes") or []
        if (kind and fact.get("fact_type") == expected_type and _verified(fact, source, as_of)
                and source.get("recordType") == "HospitalArrangement"
                and source.get("arrangementId") and source["arrangementId"] == fact.get("explicit_id")
                and _SOURCE_STATUS.get(source.get("status"), source.get("status")) == fact.get("status")
                and all(_same_time(source.get(field), fact.get(key)) for field, key in
                        (("scheduledStart", "scheduled_start"), ("scheduledEnd", "scheduled_end")))
                and fact.get("text") == expected_text
                and source.get("content") in (fact.get("evidence_quotes") or [])
                and scope.get("kind") == "event"
                and scope.get("reference_id") == source["arrangementId"]
                and scope.get("text") == scope_quote
                and scope_quote in scope_evidence
                and source["arrangementId"] in scope_evidence):
            parents.append((fact, source))
    return parents


def _reviewed_preparation_is_bound(fact, parent, source, as_of):
    scope = fact.get("instruction_scope") or {}
    preparation = source.get("preparation") or ""
    if not (fact.get("fact_type") == "instruction" and fact.get("patient_use") == "action"
            and fact.get("responsible_party") == "patient" and fact.get("patient_action")
            and _verified(fact, source, as_of)
            and fact.get("source_key") == parent.get("source_key")
            and fact.get("explicit_id") == parent.get("explicit_id")
            and scope.get("kind") == "event" and scope.get("context_basis") == "bounded"
            and scope.get("reference_id") == parent.get("explicit_id")
            and fact.get("text") and fact["text"] in preparation
            and any(quote and quote in preparation and fact["text"] in quote
                    for quote in fact.get("evidence_quotes", []))):
        return False
    # 范围已经经过生成时核对；读取旧发布时仍要求同源原句和完整背景。
    # 条件原文可以保留“by then”，但其前文不能在背景证据中消失。
    source_fields = [source.get("content") or "", preparation, parent["explicit_id"],
                     source.get("scheduledStart") or "", source.get("scheduledEnd") or ""]
    context_quotes, scope_quotes = scope.get("context_evidence") or [], scope.get("evidence_quotes") or []
    if (not context_quotes or not scope_quotes
            or any(not quote or not any(quote in field for field in source_fields) for quote in context_quotes)):
        return False
    context, evidence = "\n".join(context_quotes), "\n".join(scope_quotes)
    return bool(preparation in context and parent["explicit_id"] in evidence
                and all(quote and quote in context for quote in scope_quotes)
                and all(not scope.get(key) or scope[key] in evidence
                        for key in ("text", "condition", "stage", "end_condition")))


def _arrangement_slot_elapsed(parent, as_of):
    value = parent.get("scheduled_end") or parent.get("scheduled_start")
    end, cutoff = unique_instant(value), unique_instant(as_of)
    if end and cutoff:
        return end < cutoff
    # 日/月只有整段结束后才可判已过期；不补出午夜或月份中的日期。
    cutoff_day = local_day(as_of)
    return bool(cutoff_day and isinstance(value, str)
                and re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", value)
                and value < cutoff_day[:len(value)])


def _annotate_reviewed_arrangement_preparation(activity, as_of, documents):
    parents = _reviewed_arrangement_parents(activity, as_of, documents)
    for fact in activity.get("facts", []):
        prior = activity.get("instruction_applicability", {}).get(fact.get("fact_id"))
        if prior is None or prior.get("state") in {"ended", "upcoming"}:
            continue
        matches = [(parent, source) for parent, source in parents
                   if _reviewed_preparation_is_bound(fact, parent, source, as_of)]
        if len(matches) != 1:
            continue
        parent, source = matches[0]
        scope = fact["instruction_scope"]
        if parent.get("status") in _ENDED:
            state, reason = "ended", "recorded_arrangement_preparation_ended"
        elif scope.get("stage"):
            # 父安排存在不等于“术后”“传感器预热”等阶段已经到达。
            # 这些限制沿用有证据的原范围判断，不用预约状态强行启动。
            continue
        elif parent.get("status") in _PENDING | {"conditional"}:
            if scope.get("condition") or fact.get("status") == "conditional":
                # 超过预计来电窗口也不证明电话已完成；“未接到时回拨”
                # 仍是条件说明，不能恰在患者需要它时按时钟隐藏。
                state, reason = "conditional", "recorded_condition"
            elif _arrangement_slot_elapsed(parent, as_of):
                state, reason = "unknown", "arrangement_completion_unconfirmed"
            else:
                state, reason = "current", "verified_arrangement_preparation"
        else:
            continue
        prior.update(state=state, reason=reason, condition_text=scope.get("condition"),
                     fact_ids=[parent["fact_id"]], source_keys=[parent["source_key"]],
                     arrangement_fact_id=parent["fact_id"], arrangement_id=parent["explicit_id"],
                     arrangement_source_revision=parent["source_revision"])
        if parent.get("fact_type") == "appointment":
            prior.update(appointment_fact_id=parent["fact_id"], appointment_id=parent["explicit_id"],
                         appointment_source_revision=parent["source_revision"])
        if state == "ended":
            prior["history_note"] = ("These instructions belonged to an arrangement that is no longer active. "
                                     "They are kept as history.")


def annotate_appointment_preparation(activities, as_of, documents):
    """只绑定同源、同版、同预约编号及原句均吻合的准备说明。

    一张卡可以另有药物或长期护理；只有准确准备字段中的那条说明跟随预约。
    有更细的时间、条件或阶段限制时仍由原适用性规则判断。
    """
    for activity in activities:
        _annotate_reviewed_arrangement_preparation(activity, as_of, documents)
        # 旧缓存可能连unknown范围字段也没有。明确跟随同一预约的说明
        # 先保持“需核对”，只有下方完整证据核验成功才成为可执行准备。
        appointment_keys = {(fact.get("source_key"), fact.get("explicit_id"))
                            for fact in activity.get("facts", []) if fact.get("fact_type") == "appointment"
                            and fact.get("explicit_id")}
        for fact in activity.get("facts", []):
            prior = activity.get("instruction_applicability", {}).get(fact.get("fact_id"))
            if (fact.get("fact_type") == "instruction" and prior and prior.get("state") == "unknown"
                    and (fact.get("source_key"), fact.get("explicit_id")) in appointment_keys):
                prior["reason"] = "appointment_preparation_unverified"
        formal = _formal_parents(activity, as_of, documents)
        if len(formal) != 1:
            continue
        parent, source = formal[0]
        preparation = source.get("preparation") or ""
        if not preparation:
            continue
        for fact in activity.get("facts", []):
            if (fact.get("patient_use") is not None
                    and (fact.get("instruction_scope") or {}).get("context_basis") is not None):
                # 新逐句范围只走上方严格绑定；失败不能退回旧的整段旁路。
                continue
            if (not _bound_preparation(fact, parent, source, as_of)
                    or _CONDITIONAL.search(fact.get("text") or "")):
                continue
            prior = activity.get("instruction_applicability", {}).get(fact.get("fact_id"))
            if prior is None or prior.get("state") in {"ended", "upcoming"}:
                continue
            if parent.get("status") in _ENDED:
                state, reason = "ended", "recorded_appointment_preparation_ended"
            elif parent.get("status") in _PENDING:
                end = unique_instant(parent.get("scheduled_end") or parent.get("scheduled_start"))
                cutoff = unique_instant(as_of)
                state, reason = (("unknown", "appointment_completion_unconfirmed")
                                 if end and cutoff and end < cutoff else
                                 ("current", "verified_appointment_preparation"))
            else:
                continue
            prior.update(state=state, reason=reason,
                         fact_ids=[parent["fact_id"]], source_keys=[parent["source_key"]],
                         appointment_fact_id=parent["fact_id"], appointment_id=parent["explicit_id"],
                         appointment_source_revision=parent["source_revision"])
            if state == "ended":
                prior["history_note"] = ("These were preparation instructions for this appointment. "
                                         "The appointment is no longer active; these instructions are kept as history.")


def _summary_parts(activity, fact, parent, source, as_of, documents):
    """只以具体条款覆盖整段，不借另一条全文引文消除未知。

    同活动不是来源关系。关联来源必须明确指向同一预约，且每条事实的
    身份、版本、时间及原句都仍可核对。条件只能由自己的条件范围证明。
    """
    text = fact["text"]
    tokens = list(re.finditer(r"\w+", text))
    covered = set()
    parts = []
    linked = {link.get("recordKey") for link in source.get("links", [])
              if link.get("relation") == "corroborates-same-arrangement"}

    def add(candidate, quotes, state, *, kind="scoped_fact", applicability=None):
        content = documents.get(candidate.get("source_key"), {}).get("content", "")
        spans, accepted = [], []
        for quote in dict.fromkeys(q for q in quotes if isinstance(q, str) and q):
            # 引文必须是真实原句的局部；完整段落不能替自己证明可执行。
            if quote not in content or quote == text or not re.search(r"\w", quote):
                continue
            if _CONDITIONAL.search(quote) and state != "conditional":
                continue
            for match in re.finditer(re.escape(quote), text):
                indexes = {i for i, token in enumerate(tokens)
                           if match.start() <= token.start() and token.end() <= match.end()}
                if not indexes:
                    continue
                covered.update(indexes)
                spans.append([match.start(), match.end()])
                accepted.append(quote)
        if not spans:
            return
        parts.append({"fact_id": candidate["fact_id"], "source_key": candidate["source_key"],
                      "source_revision": candidate["source_revision"], "state": state,
                      "kind": kind, "exact_quotes": list(dict.fromkeys(accepted)), "quote_spans": spans,
                      "display_text": (re.sub(r"^[A-Za-z][A-Za-z -]{0,60}:\s+", "", accepted[0])
                                       if kind == "recorded_context" else candidate.get("patient_text") or candidate["text"]),
                      "responsible_party": (applicability or {}).get("responsible_party", candidate.get("responsible_party")),
                      "applicability": deepcopy(applicability or {})})

    transition = parent.get("scope_transition") or {}
    if (transition.get("kind") == "stage_reached"
            and transition.get("reference_id") == parent.get("explicit_id")):
        add(parent, [transition.get("text"), *transition.get("evidence_quotes", [])],
            "recorded", kind="recorded_context")
    for candidate in activity.get("facts", []):
        if candidate.get("fact_type") not in {"instruction", "work_plan"} or candidate is fact:
            continue
        if candidate.get("source_key") not in linked | {parent["source_key"]}:
            continue
        other_source = documents.get(candidate.get("source_key"), {})
        if (not _verified(candidate, other_source, as_of)
                or (candidate.get("source_identity") or [])[:2] != (parent.get("source_identity") or [])[:2]
                or candidate.get("explicit_id") not in {None, parent["explicit_id"]}
                or any(parent.get(key) and candidate.get(key) and parent[key] != candidate[key]
                       for key in ("encounter_id", "episode_id"))):
            continue
        scope = candidate.get("instruction_scope") or {}
        applicability = activity.get("instruction_applicability", {}).get(candidate.get("fact_id"), {})
        state = applicability.get("state")
        if (scope.get("kind", "unknown") == "unknown" or state not in {"current", "conditional", "upcoming", "ended"}
                or scope.get("reference_id") not in {None, parent["explicit_id"]}):
            continue
        quotes = [scope.get("text"), *scope.get("evidence_quotes", [])]
        if state == "conditional":
            # 更宽的事实引文可能同时包含门诊责任和患者条件，不能用来
            # 批量给整句贴conditional；只用已明确保存的条件范围原句。
            if not scope.get("condition") or not any(scope["condition"] in (quote or "") for quote in quotes):
                continue
            quotes = [quote for quote in quotes if (quote or "").lstrip().startswith(scope["condition"])]
        else:
            quotes.extend(candidate.get("evidence_quotes", []))
        add(candidate, quotes, state, applicability=applicability)
    if (not tokens or len(covered) != len(tokens)
            or not any(part["state"] == "conditional" for part in parts)
            or not any(part["state"] != "conditional" for part in parts)):
        return None
    return sorted(parts, key=lambda part: (min(span[0] for span in part["quote_spans"]), part["fact_id"]))


def annotate_appointment_summaries(activities, as_of, documents):
    """把已有分项证据支持的混合说明识别为摘要，不改变其事实和适用状态。"""
    for activity in activities:
        activity.pop("recorded_arrangement_summaries", None)
        formal = _formal_parents(activity, as_of, documents)
        if len(formal) != 1:
            continue
        parent, source = formal[0]
        if parent.get("status") not in _PENDING:
            continue
        for fact in activity.get("facts", []):
            prior = activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {})
            if (prior.get("state") != "unknown"
                    or not _bound_preparation(fact, parent, source, as_of)
                    or not _CONDITIONAL.search(fact["text"])):
                continue
            parts = _summary_parts(activity, fact, parent, source, as_of, documents)
            if parts is None:
                continue
            summary = {"verified": True, "display_role": "recorded_arrangement_summary",
                       "parent_fact_id": parent["fact_id"], "appointment_id": parent["explicit_id"],
                       "source_key": fact["source_key"], "source_revision": fact["source_revision"],
                       "exact_quote": fact["text"], "parts": parts,
                       "supporting_fact_ids": list(dict.fromkeys(part["fact_id"] for part in parts))}
            if parent.get("text") == fact["text"]:
                summary["duplicate_appointment_fact_id"] = parent["fact_id"]
            activity.setdefault("recorded_arrangement_summaries", {})[fact["fact_id"]] = summary
            # unknown表示这整段没有单一执行范围；不再把它误当成一条
            # 内容不可靠的患者任务。原子事实继续使用各自的原适用状态。
            prior["display_role"] = "recorded_arrangement_summary"
            prior["summary_fact_ids"] = summary["supporting_fact_ids"]
