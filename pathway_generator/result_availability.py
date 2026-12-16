"""按检查与报告的准确证据判断结果已到达；页面分类和先后时间不是身份。"""
from __future__ import annotations

import re

from .temporal_instructions import local_day, unique_instant


VERSION = "test-result-availability-1.2"
_ACTUAL_RESULTS = {"reported", "final", "confirmed", "performed", "completed"}
_TEST_FACTS = {"order", "appointment", "procedure"}
_ENDED = {"fulfilled", "completed", "performed", "final"}
_INVALID = {"retract", "cancel", "cancelled", "stop", "stopped", "refuted", "entered-in-error"}
_RESULT_LINKS = {"results-of", "result-of", "report-of", "based-on-order", "fulfills-order", "performance-of"}
_GENERIC = {"the", "an", "your", "test", "tests", "testing", "result", "results", "report",
            "reported", "request", "requested", "order", "ordered", "collection", "collect", "collected",
            "sample", "specimen", "blood", "laboratory", "lab", "and", "of", "for", "assessment", "monitoring"}
# 检查对象的类别映射，不是患者措辞词典，也不证明两次检查是同一次。
# 仅在下面已核实的唯一采样→准确完成报告链中使用。
# MedlinePlus列出creatinine test的别名kidney/renal function，并说明eGFR
# 是肾脏过滤能力的估计；只认血肌酐或过滤率，不拿尿白蛋白或任意尿检替代。
# https://medlineplus.gov/lab-tests/creatinine-test/
# https://medlineplus.gov/lab-tests/estimated-glomerular-filtration-rate-egfr-and-gfr-tests/
_KIDNEY_REQUESTS = {frozenset({"kidney", "function"}), frozenset({"renal", "function"})}
_KIDNEY_RESULTS = {frozenset(words.split()) for words in (
    "creatinine", "serum creatinine", "egfr", "gfr", "glomerular filtration rate",
    "estimated glomerular filtration rate")}


def _normal(value):
    return " ".join(str(value or "").split())


def _time_matches(left, right):
    if not left or not right:
        return False
    a, b = unique_instant(left), unique_instant(right)
    return a == b if a and b else bool(local_day(left) and local_day(left) == local_day(right))


def _not_later(value, cutoff):
    if not value or not cutoff:
        return True
    a, b = unique_instant(value), unique_instant(cutoff)
    if a and b:
        return a <= b
    return bool(local_day(value) and local_day(cutoff) and local_day(value) <= local_day(cutoff))


def _bound(fact, documents, as_of):
    meta = documents.get(fact.get("source_key"), {})
    identity = tuple(fact.get("source_identity") or ())
    if (fact.get("is_historical") or fact.get("status") in _INVALID
            or meta.get("operation") in _INVALID or meta.get("status") in _INVALID
            or len(identity) != 3 or not all(identity)
            or identity != tuple(meta.get("source_identity") or ())
            or not fact.get("source_revision")
            or fact.get("source_revision") != meta.get("source_revision")
            or meta.get("key") not in {None, fact.get("source_key")}):
        return None
    if not any(_normal(quote) and _normal(quote) in _normal(meta.get("content"))
               for quote in fact.get("evidence_quotes", [])):
        return None
    if not all(_not_later(value, as_of) for value in
               (fact.get("received_at"), fact.get("authored_at"), meta.get("authored_at"),
                fact.get("occurred_at"), fact.get("performed_start"), fact.get("performed_end"))):
        return None
    if fact.get("fact_type") == "result" and not _not_later(fact.get("clinical_time"), as_of):
        return None
    return meta


def _same_patient(first, second):
    a, b = first.get("source_identity") or [], second.get("source_identity") or []
    # 跨机构的本地编号可以不同；调用者传入的是同一已发布患者快照。
    # 同一来源系统中的明确患者编号冲突则绝不能借到报告。
    return len(a) == len(b) == 3 and (a[0] != b[0] or a[1] == b[1])


def _tests(activity):
    return [fact for fact in activity.get("facts", [])
            if fact.get("fact_type") in _TEST_FACTS
            and (fact.get("activity_type") or activity.get("activity_type")) == "test"
            and not fact.get("is_historical") and not fact.get("is_negated")
            and fact.get("status") not in _INVALID | {"unknown", "conditional"}]


def _arrival_denied(fact):
    """阴性发现仍是结果；原句说报告未到或以后才到则不能作到达证据。"""
    missing = (r"\b(?:results?|reports?)\b[^.!?;\n]{0,55}\b(?:pending|awaited|unavailable|"
               r"not(?:\s+yet)?\s+(?:available|received|ready|recorded|issued|finali[sz]ed)|"
               r"will\s+be\s+(?:available|received|ready|issued|reported|finali[sz]ed))\b"
               r"|\b(?:awaiting|waiting\s+for)\s+(?:the\s+|a\s+|an\s+|final\s+|test\s+|diagnostic\s+)*"
               r"(?:results?|reports?)\b"
               r"|\bno\s+(?:(?:final|test|diagnostic)\s+)?(?:results?|reports?)\s+"
               r"(?:yet|available|received|recorded|issued)\b")
    return any(re.search(missing, str(quote), re.I) for quote in fact.get("evidence_quotes", []))


def _result_rows(reports, activities, documents, as_of):
    """只从当前真实结果事实建立索引；消息和解释不充当报告到达。"""
    facts = {fact.get("fact_id"): fact for activity in activities for fact in activity.get("facts", [])
             if fact.get("fact_type") == "result" and fact.get("status") in _ACTUAL_RESULTS
             and not fact.get("is_historical") and not _arrival_denied(fact)}
    result = []
    for report in reports:
        identifiers = set(report.get("report_fact_ids") or report.get("fact_ids") or [])
        keys = set(report.get("report_source_keys") or report.get("source_keys") or [])
        members = [fact for key, fact in facts.items() if key in identifiers and fact.get("source_key") in keys]
        # 旧显示没有逐报告事实编号时，仅回到明确列出的报告活动和来源。
        if not identifiers:
            activity_ids = set(report.get("activity_ids") or [report.get("activity_id")])
            members = [fact for activity in activities if activity.get("id") in activity_ids
                       for fact in activity.get("facts", [])
                       if fact.get("fact_id") in facts and fact.get("source_key") in keys]
        for fact in members:
            meta = _bound(fact, documents, as_of)
            if meta and any(quote and _normal(quote) in _normal(meta.get("content"))
                            for quote in fact.get("evidence_quotes", [])):
                result.append((report, fact, meta))
    return result


def _identity_rows(rows, report_history, as_of):
    """当前正式结果可沿准确前驱保留检查身份，不继承旧值或解释状态。

    更正报告可能不再重复原来的就诊号、申请链接或样本号。旧结果仅能
    帮助确定“当前这项结果属于哪次检查”；当前版本没有的项目仍算缺失。
    返回的旧事实只在本模块的到达判断中使用，不进入患者结果正文。
    """
    extra, groups = [], {}
    for report, fact, meta in rows:
        if report.get("source_kind") == "formal_report":
            groups.setdefault((report.get("report_id"), fact.get("source_key")), []).append((report, fact, meta))
    for members in groups.values():
        report, current, metadata = members[0]
        identity = tuple(current.get("source_identity") or ())
        revision = metadata.get("source_revision")
        if (metadata.get("operation") not in {"correct", "amend"}
                or not metadata.get("predecessor_revision") or not revision):
            continue
        versions, conflict = {}, False
        for entry in report_history:
            if tuple(entry.get("identity") or ()) != identity:
                continue
            for key in entry.get("source_keys", []):
                old_meta = entry.get("source_documents", {}).get(key) or {}
                old_revision = old_meta.get("source_revision")
                if (not old_revision or entry.get("revision") != old_revision
                        or tuple(old_meta.get("source_identity") or ()) != identity
                        or old_meta.get("key") not in {None, key}):
                    continue
                facts = {fact.get("fact_id"): fact for fact in entry.get("facts", [])
                         if fact.get("source_key") == key and fact.get("source_revision") == old_revision
                         and tuple(fact.get("source_identity") or ()) == identity}
                candidate = (key, old_meta, facts)
                if old_revision in versions and versions[old_revision] != candidate:
                    conflict = True
                    break
                versions[old_revision] = candidate
            if conflict:
                break
        if conflict:
            continue
        # 当前来源是权威头部；历史里同修订的内容有冲突时不能借旧身份。
        current_version = versions.get(revision)
        if current_version and (current_version[0] != current.get("source_key")
                or current_version[1] != metadata):
            continue
        children = {}
        for known_revision, (_, meta, _) in versions.items():
            parent = meta.get("predecessor_revision")
            if parent:
                children.setdefault(parent, set()).add(known_revision)
        children.setdefault(metadata["predecessor_revision"], set()).add(revision)
        chain, seen, previous = [], {revision}, metadata
        while previous.get("predecessor_revision"):
            parent = previous["predecessor_revision"]
            if parent in seen or parent not in versions or len(children.get(parent, ())) != 1:
                chain = []
                break
            seen.add(parent)
            key, old_meta, facts = versions[parent]
            if (old_meta.get("operation") in _INVALID or old_meta.get("status") in _INVALID
                    or not _not_later(old_meta.get("authored_at"), previous.get("authored_at"))
                    or any(old_meta.get(field) and later.get(field)
                           and old_meta[field] != later[field]
                           for later in (metadata, previous)
                           for field in ("orderId", "specimenId", "encounterId"))):
                chain = []
                break
            chain.append((key, old_meta, facts))
            previous = old_meta
        for key, old_meta, facts in chain:
            for old in facts.values():
                if (old.get("fact_type") != "result" or old.get("status") not in _ACTUAL_RESULTS
                        or _arrival_denied(old) or not _bound(old, {key: old_meta}, as_of)):
                    continue
                matching = [fact for _, fact, _ in members
                            if _same_subject(_subject(old), _subject(fact))
                            and _same_patient(old, fact)
                            and not any(old.get(field) and fact.get(field) and old[field] != fact[field]
                                        for field in ("episode_id", "encounter_id", "explicit_id"))]
                newer = [fact for known_report, fact, _ in extra
                         if known_report is report and _same_subject(_subject(old), _subject(fact))]
                if any(old.get(field) and fact.get(field) and old[field] != fact[field]
                       for fact in newer for field in ("episode_id", "encounter_id", "explicit_id")):
                    matching = []
                if matching:
                    extra.append((report, old, old_meta))
    return [*rows, *extra]


def _reference_matches(link, fact, documents=None):
    target_key, target_revision = fact.get("source_key"), fact.get("source_revision")
    if link.get("recordKey") != target_key:
        source = (documents or {}).get(target_key, {})
        # 检查已执行后的状态通知保留同一安排的准确前驱身份。尚未执行的
        # 改期不能借旧预约的报告；也不能将一个任意别名当成同一次检查。
        if (fact.get("status") not in _ENDED or source.get("status") not in _ENDED
                or not source.get("arrangementId")
                or source["arrangementId"] != fact.get("explicit_id")):
            return False
        aliases = [alias for alias in source.get("record_aliases", [])
                   if alias.get("key") == link.get("recordKey")
                   and alias.get("arrangementId") == source["arrangementId"]
                   and tuple(alias.get("source_identity") or ()) == tuple(fact.get("source_identity") or ())]
        if len(aliases) != 1:
            return False
        target_revision = aliases[0].get("source_revision")
    if link.get("revisionId") and link["revisionId"] != target_revision:
        return False
    return all(not link.get(field) or link[field] == value for field, value in zip(
        ("targetSystemId", "targetSourcePatientId", "targetRecordId"), fact.get("source_identity") or []))


def _completion_target(fact, rows, documents, as_of, all_tests, report_history):
    source = _bound(fact, documents, as_of)
    if not source or fact.get("status") not in _ENDED or source.get("status") not in _ENDED:
        return False
    key, quote = source.get("completionSourceId"), _normal(source.get("completionQuote"))
    if (not key or len(quote) < 12 or quote not in _normal(source.get("content"))
            or not any(quote in _normal(value) for value in fact.get("evidence_quotes", []))):
        return False
    # 同份通知含多项检查时，只认该事实自己所属的准确安排，不能整份关闭。
    scoped = [other for other in all_tests if other.get("source_key") == fact.get("source_key")]
    identifier = source.get("arrangementId")
    if identifier and fact.get("explicit_id") and fact["explicit_id"] != identifier:
        return False
    if len(scoped) > 1 and (not identifier or fact.get("explicit_id") != identifier
            or sum(other.get("explicit_id") == identifier for other in scoped) != 1):
        return False
    requested_revision = source.get("completionSourceRevision") or source.get("completionRevisionId")
    target_links = [link for link in source.get("links", []) if link.get("recordKey") == key]
    time = source.get("completionEvidenceClinicalTime")
    if time and not _not_later(time, source.get("authored_at")):
        return False
    targets = [(result, meta) for _, result, meta in rows if result.get("source_key") == key]
    # rows中的旧引用已经逐一证明是当前真实结果的准确前驱项目。
    # 不再仅凭同一个来源身份借任意旧项目，否则删掉的结果也会算已到。
    identities = set()
    for result, meta in targets:
        if not _same_patient(fact, result) or requested_revision and requested_revision != result.get("source_revision"):
            continue
        if fact.get("episode_id") and result.get("episode_id") and fact["episode_id"] != result["episode_id"]:
            continue
        if any(not _reference_matches(link, result) for link in target_links):
            continue
        if quote not in _normal(meta.get("content")) or not any(
                exact and (exact in quote or quote in exact) for exact in map(_normal, result.get("evidence_quotes", []))):
            continue
        actual_time = result.get("occurred_at") or result.get("performed_start") or result.get("clinical_time")
        if time and not _time_matches(time, actual_time):
            continue
        identities.add((tuple(result.get("source_identity") or ()), result.get("source_revision")))
    return len(identities) == 1


def _subject(fact):
    value = str(fact.get("activity_name") or "").casefold()
    for pattern, replacement in ((r"\bmagnetic resonance(?: imaging)?\b", "mri"),
                                 (r"\bradiograph(?:y)?\b|\bx[ -]ray\b", "xray")):
        value = re.sub(pattern, replacement, value)
    return set(re.findall(r"[a-z0-9]+", value)) - _GENERIC


def _same_subject(a, b):
    if not a or not b:
        return False
    sides = {"left", "right", "bilateral"}
    if a & sides and b & sides and a & sides != b & sides:
        return False
    return a - sides == b - sides


def same_test_request_subject(left, right):
    """Match test names; callers must separately verify event identity."""
    a, b = _subject(left), _subject(right)
    return _same_subject(a, b) or frozenset(a) in _KIDNEY_REQUESTS and frozenset(b) in _KIDNEY_REQUESTS


def _collection_report_matches(order, rows):
    if _report_matches_subject(order, rows):
        return True
    # “肾功能”未枚举项目时，可以认对应肾过滤指标的正式结果；如果原申请
    # 还指定电解质或完整面板，不从这条类别规则推断其余项目已经到达。
    return frozenset(_subject(order)) in _KIDNEY_REQUESTS and any(
        frozenset(_subject(result)) in _KIDNEY_RESULTS for _, result, _ in rows)


def _action_conflict(fact, result, source, meta):
    if any(source.get(key) and meta.get(key) and source[key] != meta[key] for key in ("orderId", "specimenId")):
        return True
    if fact.get("explicit_id") and result.get("explicit_id") and fact["explicit_id"] != result["explicit_id"]:
        return True
    return any(link.get("relation") in _RESULT_LINKS and link.get("recordKey") == fact.get("source_key")
               and not _reference_matches(link, fact) for link in meta.get("links", []))


def _ambiguous_activity(fact, tests, documents, owners):
    same = [other for other in tests if owners.get(other.get("fact_id")) == owners.get(fact.get("fact_id"))
            and _same_subject(_subject(other), _subject(fact))]
    anchors = {other.get("scheduled_start") or other.get("performed_start") or other.get("occurred_at")
               for other in same} - {None}
    explicit = {other.get("explicit_id") for other in same} - {None}
    orders = {documents.get(other.get("source_key"), {}).get("orderId") for other in same} - {None}
    specimens = {documents.get(other.get("source_key"), {}).get("specimenId") for other in same} - {None}
    requests = set()
    for other in same:
        if other.get("fact_type") != "order":
            continue
        meta = documents.get(other.get("source_key"), {})
        system = tuple(other.get("source_identity") or ())[:1]
        identifier = other.get("explicit_id") or meta.get("orderId")
        if identifier:
            requests.add((system, "order", identifier))
        else:
            # 同一卡可能包含两次同名申请。没有明确订单身份时，各来源、
            # 记录时间和原句仍是独立候选，不能靠页面合卡消除歧义。
            requests.add((system, "source", other.get("source_key"), other.get("source_revision"),
                          other.get("clinical_time"), tuple(sorted(map(_normal, other.get("evidence_quotes", []))))))
    return any(len(group) > 1 for group in (anchors, explicit, orders, specimens, requests))


# 检测方法和组合本身的概念，不是组合里的检测项目。
_METHOD_CONCEPTS = {"pcr", "panel", "culture", "antigen", "rapid_test", "laboratory_test", "sample_collection",
                    "nasopharyngeal_specimen", "nasopharyngeal_secretion", "respiratory_virus_pcr_panel"}


def _member_concepts(fact):
    """申请明确标出的组合成员（抽取只标原文写到的概念）。名称没逐项列出时靠它对照报告。"""
    return {key for key in fact.get("concept_keys") or [] if key not in _METHOD_CONCEPTS}


def _concept_panel(fact):
    return fact.get("fact_type") == "order" and len(_member_concepts(fact)) >= 2


def _recorded_concepts(rows):
    return {re.sub(r"_(?:rna|dna|antigen|antibody)$", "", key)
            for _, result, _ in rows for key in result.get("concept_keys") or []}


def _report_matches_subject(fact, rows):
    subject = _subject(fact)
    if any(_same_subject(subject, _subject(result)) for _, result, _ in rows):
        return True
    # 名称写成“PCR 组合”而没逐项列出时，用申请标出的成员概念对照报告逐项结果；
    # 必须完全一致，少一项都不算结果已到。
    if _concept_panel(fact) and _member_concepts(fact) == _recorded_concepts(rows):
        return True
    # 多项目检查的名称可以列出每个项目；只有该报告已收到的项目覆盖整组
    # 时才匹配，不能用其中一个阳性结果盖过其它未到达项目。
    required = subject - {"panel", "rna"}
    recorded = set().union(*(_subject(result) - {"rna"} for _, result, _ in rows)) if rows else set()
    if required and required == recorded:
        return True
    return False


def _named_panel(fact):
    return "panel" in _subject(fact) and bool(re.search(r"[,;/+]|\band\b", str(fact.get("activity_name") or ""), re.I))


def _panel_partial(fact, rows):
    if _concept_panel(fact) and not _named_panel(fact):
        recorded = _recorded_concepts(rows)
        return bool(recorded and recorded < _member_concepts(fact))
    required = _subject(fact) - {"panel", "rna"}
    recorded = set().union(*(_subject(result) - {"rna"} for _, result, _ in rows)) if rows else set()
    return bool(_named_panel(fact) and recorded and recorded < required)


def _encounter_result(fact, rows, documents, as_of, tests, owners):
    source = _bound(fact, documents, as_of)
    encounter = fact.get("encounter_id") or (source or {}).get("encounterId")
    if not source or not encounter:
        return False
    grouped = {}
    for report, result, meta in rows:
        if (report.get("source_kind") != "formal_report" or not _same_patient(fact, result)
                or (result.get("encounter_id") or meta.get("encounterId")) != encounter
                or _action_conflict(fact, result, source, meta) or _ambiguous_activity(fact, tests, documents, owners)):
            continue
        a, b = fact.get("episode_id"), result.get("episode_id")
        if a and b and a != b:
            continue
        if not _not_later(fact.get("performed_start") or fact.get("occurred_at") or fact.get("clinical_time"),
                          meta.get("authored_at")):
            continue
        grouped.setdefault(report.get("report_id") or result.get("source_key"), []).append((report, result, meta))
    for members in grouped.values():
        if not _report_matches_subject(fact, members):
            continue
        report_keys = {result.get("source_key") for _, result, _ in members}
        candidates = [other for other in tests if _bound(other, documents, as_of)
                      and _same_patient(fact, other)
                      and other.get("source_key") not in report_keys
                      and (other.get("encounter_id") or documents.get(other.get("source_key"), {}).get("encounterId")) == encounter
                      and _report_matches_subject(other, members)]
        if {owners.get(other.get("fact_id")) for other in candidates} == {owners.get(fact.get("fact_id"))}:
            return True
    return False


def _same_order(old, completed, documents, tests, rows=(), owners=None):
    """准确履行关系能连接同一申请的前后来源，不能扩散到同页其它申请。"""
    if old.get("fact_type") != "order" or not _same_patient(old, completed):
        return False
    a, b = old.get("episode_id"), completed.get("episode_id")
    if a and b and a != b:
        return False
    meta = documents.get(completed.get("source_key"), {})
    links = [link for link in meta.get("links", []) if link.get("relation") in {"fulfills-order", "performance-of"}
             and _reference_matches(link, old, documents)]
    if (completed.get("fact_type") == "order" and meta.get("kind") == "diagnostic_order"
            and completed.get("status") in _ENDED and same_test_request_subject(old, completed)):
        links += [link for link in meta.get("links", [])
                  if link.get("relation") == "corroborates-same-arrangement"
                  and _reference_matches(link, old, documents)]
    candidates = [other for other in tests if other.get("source_key") == old.get("source_key")
                  and other.get("fact_type") == "order"]
    exact = (old.get("explicit_id") and old["explicit_id"] == completed.get("explicit_id")
             and sum(other.get("explicit_id") == old["explicit_id"] for other in candidates) == 1)
    if not links or not (len(candidates) == 1 or exact):
        return False
    if _named_panel(old):
        grouped = {}
        for report, result, report_meta in rows:
            if (result.get("source_key") == meta.get("completionSourceId")
                    or result.get("source_key") == completed.get("source_key")
                    or (owners or {}).get(completed.get("fact_id")) in report.get("activity_ids", [])
                    or completed.get("encounter_id") and completed.get("encounter_id") == result.get("encounter_id")):
                grouped.setdefault(report.get("report_id") or result.get("source_key"), []).append((report, result, report_meta))
        return any(_report_matches_subject(old, members) for members in grouped.values())
    return True


def _explicit_result(fact, rows, documents, as_of, all_tests, activity_id, owners, *, partial=False):
    source = _bound(fact, documents, as_of)
    if not source:
        return False
    for report, result, meta in rows:
        if not _same_patient(fact, result) or _action_conflict(fact, result, source, meta):
            continue
        a, b = fact.get("episode_id"), result.get("episode_id")
        if a and b and a != b:
            continue
        performed = fact.get("performed_start") or fact.get("occurred_at")
        if performed and not _not_later(performed, meta.get("authored_at")):
            continue
        # 明确结果→申请关系不能被泛化为同一来源中所有检查的完成。
        links = [link for link in meta.get("links", [])
                 if link.get("relation") in _RESULT_LINKS
                 and _reference_matches(link, fact, documents)]
        order = source.get("orderId")
        same_order = order and order == meta.get("orderId")
        same_event = (fact.get("explicit_id") and fact["explicit_id"] == result.get("explicit_id")
                      and tuple(fact.get("source_identity") or ())[:2] == tuple(result.get("source_identity") or ())[:2])
        a, b = _subject(fact), _subject(result)
        # 同一已整理动作中的同名检查仍可使用报告，但一张卡出现其它结果
        # 不能自动结束其中另一项独立检查。
        same_activity = activity_id in (report.get("activity_ids") or [report.get("activity_id")])
        same_activity = same_activity and not _ambiguous_activity(fact, all_tests, documents, owners)
        source_actions = [other for other in all_tests if other.get("source_key") == fact.get("source_key")]
        # 组合检测的报告逐项列出成员，名称不会和申请相同；下面另由“报告是否覆盖整个组合”核对。
        panel = _named_panel(fact) or _concept_panel(fact)
        precise_link = links and (len(source_actions) == 1 or len([
            other for other in source_actions if _same_subject(_subject(other), a)]) == 1
            and (_same_subject(a, b) or panel))
        report_subject = _subject({"activity_name": meta.get("documentType")}) - {"final", "panel"}
        same_record = (fact.get("source_key") == result.get("source_key")
                       and report.get("source_kind") == "formal_report"
                       and fact.get("fact_type") == "procedure" and fact.get("status") in _ENDED
                       and bool(a - {"panel"}) and a - {"panel"} <= report_subject
                       and len([other for other in all_tests
                                if other.get("source_key") == fact.get("source_key")]) == 1)
        if precise_link or same_order or same_event or same_activity and _same_subject(a, b) or same_record:
            members = [row for row in rows if row[0].get("report_id") == report.get("report_id")
                       and row[1].get("source_key") == result.get("source_key")]
            if panel and not same_record:
                if partial:
                    return _panel_partial(fact, members)
                if not _report_matches_subject(fact, members):
                    continue
            return not partial
    return False


def _same_arrangement(old, completed, documents, all_tests):
    """同一次预约的来源副本不成为第二个待等检查。"""
    a, b = documents.get(old.get("source_key"), {}), documents.get(completed.get("source_key"), {})
    if (not _same_patient(old, completed) or old.get("fact_type") != "appointment"
            or completed.get("fact_type") != "appointment"
            or not _time_matches(old.get("scheduled_start"), completed.get("scheduled_start"))
            or old.get("scheduled_end") != completed.get("scheduled_end")):
        return False
    if old.get("explicit_id") and old["explicit_id"] == completed.get("explicit_id"):
        return bool(a.get("arrangementId") == b.get("arrangementId") == old["explicit_id"])
    links = [link for link in b.get("links", []) if link.get("relation") == "corroborates-same-arrangement"
             and _reference_matches(link, old)]
    matches = [other for other in all_tests if other.get("source_key") == old.get("source_key")
               and other.get("fact_type") == "appointment"
               and _time_matches(other.get("scheduled_start"), completed.get("scheduled_start"))
               and other.get("scheduled_end") == completed.get("scheduled_end")]
    return bool(links and len(matches) == 1
                and any(_normal(quote) and _normal(quote) in _normal(a.get("content"))
                        and _normal(quote) in _normal(b.get("content"))
                        for quote in old.get("evidence_quotes", [])))


def _performance_of_arrangement(performed, completed, documents, tests):
    """执行记录和报告各自明确引用同一安排，不靠时间或页面分组连接。"""
    if (performed.get("fact_type") != "procedure" or performed.get("status") not in _ENDED
            or not _same_patient(performed, completed) or not same_test_request_subject(performed, completed)):
        return False
    if performed.get("episode_id") and completed.get("episode_id") and performed["episode_id"] != completed["episode_id"]:
        return False
    source = documents.get(performed.get("source_key"), {})
    links = [link for link in source.get("links", []) if link.get("relation") == "performance-of"
             and _reference_matches(link, completed, documents)]
    candidates = [other for other in tests if other.get("source_key") == performed.get("source_key")
                  and same_test_request_subject(other, completed)]
    return bool(links and len(candidates) == 1)


def _collection_for_order(appointment, order, documents, tests):
    """已证明有结果的申请 → 履行它的采样记录 → 以该采样记录为完成依据的采样预约。

    每一环都是来源里写明的关系（预约完成记录的 completionSourceId、采样记录的
    fulfills-order 引用），不靠时间或名称接近。申请所在来源只能有一项申请，
    否则不知道采样履行的是哪一项。
    """
    if appointment.get("fact_type") != "appointment" or order.get("fact_type") != "order":
        return False
    if appointment.get("status") not in _ENDED or not _same_patient(appointment, order):
        return False
    notice = documents.get(appointment.get("source_key"), {})
    completion = notice.get("completionSourceId")
    if not completion or notice.get("status") not in _ENDED:
        return False
    collection = documents.get(completion, {})
    if not any(link.get("relation") == "fulfills-order" and _reference_matches(link, order, documents)
               for link in collection.get("links", [])):
        return False
    orders = [other for other in tests if other.get("source_key") == order.get("source_key")
              and other.get("fact_type") == "order"]
    return len(orders) == 1


def _collection_request_result(order, completed, documents, tests, rows, as_of):
    """准确采样链可回到同份原记录明确列出的申请，逐项核对报告。

    调用者已证明 completed 的准确完成报告。这里还须证明原记录中只有
    一组申请和一次履行这些申请的采样；同名、同页或较晚报告均不足够。
    """
    if order.get("fact_type") != "order" or not _same_patient(order, completed):
        return False
    original = _bound(order, documents, as_of)
    notice = documents.get(completed.get("source_key"), {})
    if not original or not notice.get("completionSourceId"):
        return False
    links = [link for link in notice.get("links", [])
             if link.get("relation") == "corroborates-same-arrangement"
             and link.get("recordKey") == order.get("source_key")]
    if not links or any(not _reference_matches(link, order) for link in links):
        return False
    local = [other for other in tests if other.get("source_key") == order.get("source_key")]
    orders = [other for other in local if other.get("fact_type") == "order"]
    if sum(same_test_request_subject(other, order) for other in orders) != 1:
        return False
    # 一份来源若包含不同的申请组，不能把“这些已申请的检查”猜给任意一组。
    groups = []
    for other in orders:
        quotes = {_normal(quote) for quote in other.get("evidence_quotes", [])
                  if re.search(r"\b(?:requested|ordered)\b", str(quote), re.I)
                  and _subject(other) and _subject(other) <= _subject({"activity_name": quote})}
        if not _bound(other, documents, as_of) or len(quotes) != 1:
            return False
        groups.append(next(iter(quotes)))
    if len(set(groups)) != 1:
        return False
    collections = [other for other in local if other.get("fact_type") == "appointment"
                   and _bound(other, documents, as_of)
                   and any(re.search(r"\b(?:requested|ordered)\b[^.\n]*\b(?:collection|sampling)\b", str(quote), re.I)
                           for quote in other.get("evidence_quotes", []))]
    if len(collections) != 1:
        return False
    collection = collections[0]
    encounter = order.get("encounter_id") or original.get("encounterId")
    if (not encounter or encounter != (collection.get("encounter_id") or original.get("encounterId"))
            or order.get("episode_id") and collection.get("episode_id")
            and order["episode_id"] != collection["episode_id"]
            or not _same_arrangement(collection, completed, documents, tests)
            or not _not_later(order.get("clinical_time"), collection.get("scheduled_start"))):
        return False
    members = [row for row in rows if row[0].get("source_kind") == "formal_report"
               and row[1].get("source_key") == notice["completionSourceId"]
               and _same_patient(order, row[1])
               and not _action_conflict(order, row[1], original, row[2])
               and not (order.get("episode_id") and row[1].get("episode_id")
                        and order["episode_id"] != row[1]["episode_id"])]
    return _collection_report_matches(order, members)


class ResultAvailability:
    """一次为当前快照建立索引，所有等待卡共用，避免重复遍历长病历。"""

    def __init__(self, reports, activities, source_documents=None, *, as_of=None, report_history=()):
        self.documents = source_documents or {}
        self.as_of = as_of
        self.history = report_history
        self.rows = _identity_rows(_result_rows(reports, activities, self.documents, as_of), report_history, as_of)
        self.tests = list({fact.get("fact_id") or id(fact): fact
                           for item in activities for fact in _tests(item)}.values())
        self.owners = {fact.get("fact_id"): item.get("id") for item in activities for fact in _tests(item)}
        self.covered = {}
        self.completion_proven = set()
        self.proven = None

    def _direct_result(self, fact):
        key = fact.get("fact_id") or id(fact)
        if key not in self.covered:
            completed = _completion_target(fact, self.rows, self.documents, self.as_of, self.tests, self.history)
            if completed:
                self.completion_proven.add(key)
            self.covered[key] = completed or _explicit_result(
                fact, self.rows, self.documents, self.as_of, self.tests, self.owners.get(fact.get("fact_id")), self.owners) or _encounter_result(
                fact, self.rows, self.documents, self.as_of, self.tests, self.owners)
        return self.covered[key]

    def has_result(self, activity):
        """所有已记录检查对象均有对应结果时才解除整张等待卡。"""
        tests = _tests(activity)
        if not tests:
            # 旧快照可能缺少来源元数据。报告本身的真实结果不等待自己；
            # 新快照则仍须能在当前报告索引中找到该事实。
            return any(fact.get("fact_type") == "result" and fact.get("status") in _ACTUAL_RESULTS
                       and not fact.get("is_historical") and not _arrival_denied(fact) and (not self.documents or any(
                           row.get("fact_id") == fact.get("fact_id") for _, row, _ in self.rows))
                       for fact in activity.get("facts", []))
        return not self.pending_tests(activity)

    def pending_tests(self, activity):
        """返回仍缺对应结果的具体事实，不能拿整卡的结果标题代替。"""
        tests = _tests(activity)
        if not tests:
            return []
        # 来源中的准确履行关系可跨页面卡片连接同一申请；不能要求它们
        # 恰好被模型分进同一卡片，否则显示分组又会变成事实身份。
        if self.proven is None:
            self.proven = [fact for fact in self.tests if self._direct_result(fact)]
            remaining = [fact for fact in self.tests if not self._direct_result(fact)
                         and _bound(fact, self.documents, self.as_of)]
            # 结果→已执行预约→原申请的准确链可能经过不止一份来源。
            # 每轮只使用已证明的节点；未连通或歧义的节点继续等待。
            while remaining:
                newly_proven = [fact for fact in remaining if any(
                    _same_arrangement(fact, completed, self.documents, self.tests)
                    or _same_order(fact, completed, self.documents, self.tests, self.rows, self.owners)
                    or _performance_of_arrangement(fact, completed, self.documents, self.tests)
                    or _collection_for_order(fact, completed, self.documents, self.tests)
                    or (completed.get("fact_id") or id(completed)) in self.completion_proven and _collection_request_result(
                        fact, completed, self.documents, self.tests, self.rows, self.as_of)
                    for completed in self.proven)]
                if not newly_proven:
                    break
                self.proven.extend(newly_proven)
                remaining = [fact for fact in remaining if fact not in newly_proven]
        known = {fact.get("fact_id") or id(fact) for fact in self.proven}
        return [fact for fact in tests if (fact.get("fact_id") or id(fact)) not in known]

    def pending_activity(self, activity):
        pending = self.pending_tests(activity)
        if not pending:
            return activity
        current = [fact for fact in activity.get("facts", []) if not fact.get("is_historical")]
        # 没有混入其它结果/已到达检查时，原卡的通俗标题和来源已确认排期
        # 仍属于同一件事，不能因旧事实缺少重复字段而把它们丢掉。
        if all(fact in pending for fact in current):
            result = dict(activity)
            result["partial_results_available"] = any(_explicit_result(
                fact, self.rows, self.documents, self.as_of, self.tests, self.owners.get(fact.get("fact_id")), self.owners, partial=True)
                for fact in pending)
            return result
        selected = max(pending, key=lambda fact: str(fact.get("clinical_time") or fact.get("authored_at") or ""))
        result = {**activity, "facts": pending, "source_keys": list(dict.fromkeys(fact.get("source_key") for fact in pending)),
                  "title": selected.get("activity_name"), "patient_title": selected.get("patient_title") or selected.get("activity_name"),
                  "text": selected.get("text"), "patient_text": selected.get("patient_text") or selected.get("text"),
                  "status": selected.get("status"), "patient_display": None, "arrangement_context": None,
                  "planned_start": selected.get("scheduled_start"), "planned_end": selected.get("scheduled_end")}
        result["partial_results_available"] = any(_explicit_result(
            fact, self.rows, self.documents, self.as_of, self.tests, self.owners.get(fact.get("fact_id")), self.owners, partial=True)
            for fact in pending)
        return result


def has_available_result(activity, reports, activities, source_documents=None, *, as_of=None, report_history=()):
    """单卡调用入口；批量选择使用 ResultAvailability 共用索引。"""
    return ResultAvailability(reports, activities, source_documents, as_of=as_of,
                              report_history=report_history).has_result(activity)
