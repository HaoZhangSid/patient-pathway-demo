"""已发布正式报告的通知契约；不读取数据库，不借待审资料补足证据。"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
from typing import Any

from .models import SourceEnvelope
from .patient_copy import patient_text
from .source_coverage import recover_published_coverage, source_ref


RULE_VERSION = "report-notification-1"
LINEAGE_VERSION = "approved-report-lineage-1"
TARGET_SCHEMA = "notification-target-1"
_RESULT_STATUSES = {"performed", "final", "completed", "reported", "confirmed"}
# 医疗内容与来源认证分开：身份、版本、分组、派生表达不属于检测值。
_RESULT_FIELDS = ("fact_type", "activity_name", "status", "text", "is_negated", "is_historical",
                  "explicit_id", "clinical_time", "occurred_at", "performed_start", "performed_end", "details")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


def _identity(row):
    return tuple(source_ref(row)["source_identity"])


def _token(row):
    ref = source_ref(row)
    return (*ref["source_identity"], ref["source_revision"], ref["source_key"])


def _report_id(identity):
    # 与报告目录已有的稳定身份算法相同，不能换成活动编号。
    return "report-" + sha256(json.dumps(list(identity), sort_keys=True).encode()).hexdigest()[:20]


def _formal_type(row):
    """只接受准确原文信封的明确类型；final、标题和view元数据不能授权。"""
    payload = row.get("sourcePayload") or {}
    heading = payload.get("documentType") or payload.get("recordType")
    if not isinstance(heading, str) or not heading.strip():
        return False
    heading = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", " ", heading)
    if re.search(r"\b(?:message|portal|review|telephone|consultation|discharge|summary|note|chart)\b", heading, re.I):
        return False
    return bool(re.search(r"\breport\b|\b(?:laboratory|lab|microbiology|radiology|imaging)\b.{0,35}\bresults?\b", heading, re.I))


def _source_texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _source_texts(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _source_texts(child)


def _exact_field_values(value):
    """结构化记录中非文字字段（列表、对象、数字、布尔）的完整取值。

    结构化抽取把这类字段按原样序列化为引文（如空的 unknowns 记为“[]”）。
    这里只接受与某个字段完整取值逐字相同的引文，不能用它在拼接后的整份记录里找片段。
    """
    if isinstance(value, dict):
        for child in value.values():
            if isinstance(child, (dict, list)):
                yield _json(child)
                yield from _exact_field_values(child)
            elif isinstance(child, (int, float, bool)):
                yield _json(child)
    elif isinstance(value, list):
        for child in value:
            if isinstance(child, (dict, list)):
                yield _json(child)
                yield from _exact_field_values(child)


def _quotes_match(fact, row):
    payload = row.get("sourcePayload") or {}
    originals = list(_source_texts(payload))
    exact_values = set(_exact_field_values(payload))
    quotes = [*(fact.get("evidence_quotes") or []), *(detail.get("evidence_quote") for detail in fact.get("details") or [])]
    return bool(quotes) and all(quote and (quote in exact_values or any(quote in original for original in originals))
                                for quote in quotes)


def certified_notification_facts(view, source_rows):
    """普通通知也只使用核过批准身份、版本、覆盖和逐条引文的事实。"""
    try:
        coverage = recover_published_coverage(view, source_rows)
    except (KeyError, TypeError, ValueError):
        return {}
    if not coverage.complete:
        return {}
    originals = {_token(row): row for row in coverage.current_sources}
    return {fact.fact_id: fact.model_dump(mode="json") for fact in coverage.facts
            if _token(fact) in originals and _quotes_match(fact.model_dump(mode="json"), originals[_token(fact)])}


def _documentary_procedure(fact, row):
    """明确写作方法、标本与报告状态的描述，不吞实际采样或介入执行。"""
    if (fact.get("fact_type") != "procedure" or fact.get("activity_type") != "test"
            or fact.get("status") not in _RESULT_STATUSES or fact.get("performed_start") or fact.get("performed_end")):
        return False
    heading = (row.get("sourcePayload") or {}).get("documentType")
    quotes = fact.get("evidence_quotes") or []
    return bool(quotes) and all(quote == heading or (
        re.match(r"^(?:Analysis|Method|Technique|Specimen|Report status)\s*:", quote, re.I)
        and not re.search(r"\b(?:performed|administered|collected|injected|drained|incised|inserted|removed|underwent|biopsied)\b", quote, re.I))
        for quote in quotes)


def source_envelope_fingerprint(row):
    envelope = SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
    return _digest({"envelope": envelope.model_dump(mode="json"), "received_at": row.get("received_at")})


def report_lineage_entry(report):
    """仅在同事务certified_reports准入后存储，不能由模型/客户端提供。"""
    return {"report_id": report["report_id"], "source_identity": report["identity"],
            "report_revision": report["revision"], "predecessor_revision": report["predecessor_revision"],
            "source_evidence": [{**source_ref(row), "envelope_fingerprint": source_envelope_fingerprint(row)}
                                for row in report["sources"]], "certification_version": LINEAGE_VERSION}


def certified_report_lineage(snapshot, report_id, *, maximum_snapshot_id):
    """只核对专用批准结构账；缺批准、坏原文、未来来源都不能补版本链。"""
    if not isinstance(maximum_snapshot_id, int):
        return []
    originals, conflicted = {}, set()
    for source in snapshot.get("sources") or []:
        try:
            token = _token(source)
            fingerprint = source_envelope_fingerprint(source)
            if token in originals and originals[token][0] != fingerprint:
                conflicted.add(token)
            originals[token] = (fingerprint, source)
        except (KeyError, TypeError, ValueError):
            continue
    approved = {}
    for row in snapshot.get("approved_report_lineage") or []:
        try:
            identity = json.loads(row["source_identity_json"])
            evidence = json.loads(row["source_evidence_json"])
            if (row.get("certification_version") != LINEAGE_VERSION or row.get("report_id") != report_id
                    or row.get("patient_id") != snapshot.get("patient_id")
                    or row.get("approved_patient_id") != snapshot.get("patient_id")
                    or row.get("snapshot_id") != row.get("approved_snapshot_id")
                    or not isinstance(row.get("snapshot_id"), int) or row["snapshot_id"] > maximum_snapshot_id
                    or _report_id(identity) != report_id or not evidence):
                continue
            verified = []
            for ref in evidence:
                token = _token(ref)
                if token in conflicted or token not in originals:
                    raise ValueError("The certified original report revision is unavailable")
                fingerprint, original = originals[token]
                if (fingerprint != ref.get("envelope_fingerprint") or not _formal_type(original)
                        or list(_identity(original)) != identity or original["revisionId"] != row["report_revision"]
                        or original.get("predecessorRevisionId") != row.get("predecessor_revision")):
                    raise ValueError("The certified report lineage no longer matches its original")
                verified.append(original)
            for original in verified:
                approved[_token(original)] = {key: deepcopy(original[key]) for key in
                    ("key", "identity", "revisionId", "predecessorRevisionId") if key in original}
        except (KeyError, TypeError, ValueError):
            continue
    return list(approved.values())


def result_fingerprint(facts, *, values_only=False):
    """比较全部结果，不依赖第一句摘要、活动归组、事实序号或来源版本。"""
    values, seen = [], set()
    for fact in facts:
        identifier = fact.get("fact_id")
        if identifier and identifier in seen:
            continue
        if identifier:
            seen.add(identifier)
        value = {key: deepcopy(fact.get(key)) for key in _RESULT_FIELDS}
        value["details"] = sorted({_json({"name": item.get("name"), "value": item.get("value")})
                                   for item in value.get("details") or []})
        if values_only:
            value = {key: item for key, item in value.items() if key not in {
                "clinical_time", "occurred_at", "performed_start", "performed_end"}}
        values.append(_json(value))
    return _digest(sorted(values))


@dataclass
class CertifiedReportIndex:
    complete: bool = False
    status: str = "unknown"
    reports: dict[str, dict] = field(default_factory=dict)
    controls: dict[str, dict] = field(default_factory=dict)
    sources: list[dict] = field(default_factory=list)
    consumed_fact_ids: set[str] = field(default_factory=set)
    quarantined_source_keys: set[str] = field(default_factory=set)
    rejected: list[dict] = field(default_factory=list)


def certified_reports(view: dict | None, source_rows: list[dict]) -> CertifiedReportIndex:
    """返回有完整批准覆盖且经准确原文类型核验的报告索引。

    ``None`` 才是已知空白基线。非空页核验失败返回 unknown，绝不当作零报告。
    reports 按稳定 report_id 索引；每份含 revision/identity/source_keys/facts/fingerprint。
    """
    result = CertifiedReportIndex()
    # 该集合只能阻止未核实报告换成普通护理通知，不能授权结果或原文。
    # 即使身份/版本本身损坏，也不得把同一准确来源key的报告正文漏出去。
    formal_keys = {row.get("key") for row in source_rows if _formal_type(row)}
    visible_facts = [fact for track in (view or {}).get("tracks", [])
                     for activity in track.get("activities", []) for fact in activity.get("facts", [])]
    def quarantine():
        keys = {fact.get("source_key") for fact in visible_facts} & formal_keys
        result.quarantined_source_keys.update(keys)
        result.consumed_fact_ids.update(fact["fact_id"] for fact in visible_facts
            if fact.get("fact_id") and fact.get("source_key") in keys)
    try:
        coverage = recover_published_coverage(view, source_rows)
    except (KeyError, TypeError, ValueError) as error:
        result.rejected.append({"reason": "coverage_unavailable", "message": str(error)})
        quarantine()
        return result
    if not coverage.complete:
        result.rejected = deepcopy(coverage.issues)
        quarantine()
        return result
    result.complete, result.status = True, "empty" if view is None else "verified"
    result.sources = deepcopy(coverage.historical_sources)
    originals = {_token(row): row for row in coverage.current_sources}
    grouped = defaultdict(list)
    for bound in coverage.facts:
        fact = bound.model_dump(mode="json")
        row = originals.get(_token(fact))
        if (fact.get("fact_type") != "result" or fact.get("activity_type") != "test"
                or fact.get("status") not in _RESULT_STATUSES or row is None):
            continue
        if not _formal_type(row):
            continue
        # 原文类型以raw为准；view不能自行把医生笔记改名成正式报告。
        if not _quotes_match(fact, row):
            result.rejected.append({"reason": "result_evidence_unverified", "fact_id": fact.get("fact_id")})
            result.complete, result.status = False, "unknown"
            continue
        grouped[(_identity(row), row["revisionId"])].append((row, fact))
    identities = defaultdict(list)
    for (identity, revision), pairs in grouped.items():
        report_id = _report_id(identity)
        facts = {fact["fact_id"]: fact for _, fact in pairs}
        sources = {row["key"]: row for row, _ in pairs}
        # 同版多份冲突原文、相同身份分叉版本不能任选一份。
        payloads = {_json(row.get("sourcePayload")) for row in sources.values()}
        if len(payloads) != 1:
            result.rejected.append({"reason": "conflicting_report_sources", "report_id": report_id})
            result.complete, result.status = False, "unknown"
            continue
        ordered_facts = sorted(facts.values(), key=lambda fact: (_json({key: fact.get(key) for key in _RESULT_FIELDS}), fact["fact_id"]))
        row = next(iter(sources.values()))
        report = {"report_id": report_id, "revision": revision, "identity": list(identity),
                  "source_keys": sorted(sources), "sources": [deepcopy(sources[key]) for key in sorted(sources)],
                  "facts": ordered_facts, "documentary_facts": [],
                  "fingerprint": _digest({"results": result_fingerprint(ordered_facts),
                      "clinical_time": row.get("clinicalTime"), "clinical_time_meaning": row.get("clinicalTimeMeaning")}),
                  "values_fingerprint": result_fingerprint(ordered_facts, values_only=True),
                  "time": row.get("clinicalTime"), "operation": row.get("operation"),
                  "predecessor_revision": row.get("predecessorRevisionId")}
        identities[report_id].append(report)
        result.consumed_fact_ids.update(facts)
    for report_id, versions in identities.items():
        if len(versions) != 1:
            result.rejected.append({"reason": "ambiguous_report_revision", "report_id": report_id})
            result.complete, result.status = False, "unknown"
        else:
            result.reports[report_id] = versions[0]
            report = versions[0]
            selected_ids = {fact["fact_id"] for fact in report["facts"]}
            report["activities"] = []
            for track in (view or {}).get("tracks", []):
                for activity in track.get("activities", []):
                    selected = [deepcopy(fact) for fact in activity.get("facts", []) if fact.get("fact_id") in selected_ids]
                    if not selected:
                        continue
                    if len(selected) == len(activity.get("facts", [])):
                        shell = {**deepcopy(activity), "facts": selected}
                    else:
                        # 混合活动的护理标题不属于报告；共用格式入口仅接
                        # 该报告结果的明确对象，不借旧护理/沟通的患者改写。
                        shell = {"id": activity["id"], "activity_type": "test", "facts": selected,
                            "title": selected[0].get("activity_name") or "Test result",
                            "source_keys": report["source_keys"]}
                    report["activities"].append(shell)
    # 正式报告自身的类型、状态、标识等context属于同一报告；它们不会
    # 再变成一条“护理更新”。护理指示、安排和医患沟通仍独立留下。
    for bound in coverage.facts:
        fact = bound.model_dump(mode="json")
        report = result.reports.get(_report_id(fact["source_identity"]))
        original = originals.get(_token(fact))
        documentary = (fact.get("fact_type") == "context" and fact.get("activity_type") in {"test", "administrative"}
            or original and _documentary_procedure(fact, original))
        if (report and fact["source_key"] in report["source_keys"] and fact["source_revision"] == report["revision"] and documentary
                and not fact.get("patient_action") and not fact.get("instruction_scope") and not fact.get("report_events")):
            if not original or not _quotes_match(fact, original):
                result.complete, result.status = False, "unknown"
                result.rejected.append({"reason": "report_context_evidence_unverified", "fact_id": fact["fact_id"]})
            else:
                report["documentary_facts"].append(fact)
                result.consumed_fact_ids.add(fact["fact_id"])
    approved_rows = {_token(row): row for row in coverage.historical_sources}
    for report in result.reports.values():
        if report["documentary_facts"]:
            report["fingerprint"] = _digest({"report": report["fingerprint"],
                "documentary": result_fingerprint(report["documentary_facts"])})
    control_groups = defaultdict(dict)
    for entry in coverage.verified_controls:
        row = approved_rows.get(_token(entry["source_ref"]))
        if row and row.get("operation") == "retract":
            control_groups[_report_id(_identity(row))][_token(row)] = row
    for report_id, controls in control_groups.items():
        values = list(controls.values())
        heads = [row for row in values if not any(other is not row
                 and _follows(other, row["revisionId"], result.sources) for other in values)]
        if len(heads) == 1 and all(row is heads[0] or _follows(heads[0], row["revisionId"], result.sources) for row in values):
            result.controls[report_id] = deepcopy(heads[0])
        else:
            result.complete, result.status = False, "unknown"
            result.rejected.append({"reason": "ambiguous_report_control", "report_id": report_id})
    if not result.complete:
        quarantine()
    return result


def _follows(row, old_revision, approved_sources):
    """版本标签不排序，只沿本页已批准的准确前驱关系追溯。"""
    identity, revision, seen = _identity(row), row.get("predecessorRevisionId"), set()
    while revision and revision not in seen:
        if revision == old_revision:
            return True
        seen.add(revision)
        matches = list({_token(source): source for source in approved_sources
            if _identity(source) == identity and source.get("revisionId") == revision}.values())
        if len(matches) != 1:
            break
        revision = matches[0].get("predecessorRevisionId")
    return False


def _safe_report(report):
    # 与患者Reports共用唯一格式入口，但只准传入这份已认证报告自身
    # 的事实和准确原文元数据；输出采用白名单，旧任务/来电永不泄露。
    from .presentation import _result_cards, _patient_result_detail_lines
    from .projection import source_document_metadata
    envelopes = [SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
                 for row in report["sources"]]
    documents = source_document_metadata(envelopes, set(report["source_keys"]))
    cards = _result_cards(deepcopy(report["activities"]), source_documents=documents)
    matches = [card for card in cards if card.get("report_id") == report["report_id"]
               and card.get("report_revision") == report["revision"] and card.get("source_kind") == "formal_report"]
    if len(matches) != 1:
        raise ValueError("The certified report has no unique patient report representation")
    card = matches[0]
    safe = {key: deepcopy(card.get(key)) for key in ("report_id", "report_revision", "source_kind", "patient_title",
        "patient_text", "patient_detail_lines", "result_lines", "report_time", "report_time_label", "result_phrase")}
    documentary = _patient_result_detail_lines([fact.get("text", "") for fact in report.get("documentary_facts", [])])
    safe["patient_detail_lines"] = list(dict.fromkeys([*(safe.get("patient_detail_lines") or []), *documentary]))
    return safe


def _candidate(report, change_kind, previous=None, control=None):
    from .presentation import _patient_result_detail_lines
    identity = list(report["identity"])
    source_keys = report["source_keys"]
    revision = report["revision"]
    safe = _safe_report(report)
    target = {"schema": TARGET_SCHEMA, "type": "report-change" if control else "report",
              "report_id": report["report_id"], "report_revision": revision,
              "source_identity": identity, "source_keys": source_keys,
              "change_kind": change_kind, "result_fingerprint": report["fingerprint"]}
    if previous:
        target.update(previous_revision=previous["revision"], previous_source_keys=previous["source_keys"])
    if control:
        target.update(control_revision=control["revisionId"], control_source_keys=[control["key"]])
    prefixes = {"new": "New test result", "corrected": "Test result corrected", "amended": "Test result supplemented",
                "updated": "Test result information updated", "withdrawn": "Test result withdrawn"}
    source_lines = safe.get("result_lines") or [safe["patient_text"]]
    body = ("This report was withdrawn. Use your current care information for what to do next."
            if control else " ".join(_patient_result_detail_lines(source_lines)))
    # 通知正文是患者最先看到的一句话：每项结果的“有/无”和报告原文不一致时，直接用原文。
    from .meaning_guard import keeps_result_polarity
    if not control and safe.get("result_phrase"):
        # 结构化结果已是固定句式：总结一句，再逐项列出，不再改写。
        # 逐项结果已含总结句里的“有/无”，不再先写一遍总结（以免 “Influenza A virus found” 出现两次）。
        items = [line for line in source_lines if line != safe["patient_text"]]
        body = " ".join(items or [safe["patient_text"]])
    elif not control and not keeps_result_polarity(" ".join(source_lines), body):
        body = " ".join(source_lines)
    content = {"rule": RULE_VERSION, "target": target, "previous_fingerprint": (previous or {}).get("fingerprint")}
    # A report correction is a change to the record, not proof that the patient
    # must take a new action. Any patient task remains in the certified facts
    # and is handled by the ordinary care notification path.
    return {"event_id": "report-change:" + report["report_id"], "kind": "result" if change_kind == "new" else "correction",
            "priority": "routine",
            "title": prefixes[change_kind] + ": " + safe["patient_title"], "body": body,
            "action_label": "View report change" if control else "View test result",
            "target_route": "reports", "target_identity": _json(target),
            "occurred_at": control.get("clinicalTime") if control else report.get("time"),
            "source_refs": sorted(set(source_keys + ([control["key"]] if control else []))), "content_digest": _digest(content)}


def report_notification_changes(previous, current, source_rows):
    """正式报告逐报告比较；同时返回已消费事实，混合护理仍交普通通知处理。"""
    before, after = certified_reports(previous, source_rows), certified_reports(current, source_rows)
    candidates = []
    consumed = before.consumed_fact_ids | after.consumed_fact_ids
    if not before.complete or not after.complete:
        return candidates, consumed
    for report_id, report in after.reports.items():
        old = before.reports.get(report_id)
        if old is None:
            # 已撤回报告没有新的明确版本链时不重新冒称到达。
            old_control = before.controls.get(report_id)
            if old_control and not _follows(report["sources"][0], old_control["revisionId"], after.sources):
                continue
            candidates.append(_candidate(report, "new"))
            continue
        if old["revision"] == report["revision"] and old["fingerprint"] == report["fingerprint"]:
            continue
        change_kind = "updated"
        if (report["values_fingerprint"] != old["values_fingerprint"]
                and _follows(report["sources"][0], old["revision"], after.sources)):
            change_kind = {"correct": "corrected", "amend": "amended"}.get(report["operation"], "updated")
        candidates.append(_candidate(report, change_kind, old))
    for report_id, old in before.reports.items():
        if report_id in after.reports:
            continue
        control = after.controls.get(report_id)
        if control and _follows(control, old["revision"], after.sources):
            candidates.append(_candidate(old, "withdrawn", old, control))
        # 没有正式撤回证据的消失，不伪造新结果或撤回通知。
    return candidates, consumed


def resolve_notification_report(snapshot: dict) -> dict:
    """通知固定指向它所属批准快照，永不把当前新版冒充当时版本。"""
    notification = snapshot.get("notification") or {}
    output = {"notification_id": notification.get("notification_id"), "patient_id": notification.get("patient_id"),
              "publication_id": notification.get("publication_id"), "available_at": notification.get("available_at"),
              "case_shared_at": notification.get("case_shared_at"),
              "status": "unavailable", "change_kind": "updated", "report": None, "original_records": [], "control_records": [],
              "current": {"relationship": "unavailable", "report_id": None, "report_revision": None,
                          "publication_ref": snapshot.get("current_publication_ref")}}
    try:
        target = notification.get("target_identity")
        target = json.loads(target) if isinstance(target, str) else target
        if not isinstance(target, dict) or target.get("schema") != TARGET_SCHEMA or target.get("type") not in {"report", "report-change"}:
            return output
        if (not notification.get("patient_id") or snapshot.get("patient_id", notification["patient_id"]) != notification["patient_id"]
                or not isinstance(target.get("source_identity"), list) or len(target["source_identity"]) != 3
                or target.get("report_id") != _report_id(target["source_identity"])):
            return output
        output.update(change_kind=target.get("change_kind", "updated"))
        if target.get("previous_revision"):
            output["previous_revision"] = target["previous_revision"]
        report_id = target["report_id"]
        sources = snapshot.get("sources") or []
        current_view = snapshot.get("current_view")
        current = certified_reports(current_view, sources)
        current_lineage = certified_report_lineage(snapshot, report_id,
            maximum_snapshot_id=snapshot.get("current_snapshot_id"))
        if current.complete and current_view is not None and current_view.get("patient_id") == notification["patient_id"]:
            current_report = current.reports.get(report_id)
            current_control = current.controls.get(report_id)
            if current_report:
                relation = "same" if (current_report["revision"] == target.get("report_revision")
                            and current_report["fingerprint"] == target.get("result_fingerprint")) else (
                    "newer" if current_report["revision"] != target.get("report_revision")
                    and _follows(current_report["sources"][0], target.get("report_revision"), [*current.sources, *current_lineage]) else "different")
                output["current"].update(relationship=relation, report_id=report_id,
                    report_revision=current_report["revision"], title=_safe_report(current_report)["patient_title"])
            elif current_control and _follows(current_control, target.get("report_revision"), [*current.sources, *current_lineage]):
                output["current"].update(relationship="withdrawn", report_id=report_id,
                                         report_revision=current_control["revisionId"])
        view = snapshot.get("publication_view")
        if view is None or view.get("patient_id") != notification["patient_id"] or view.get("version") != notification.get("publication_version"):
            return output
        historical = certified_reports(view, sources)
        historical_lineage = certified_report_lineage(snapshot, report_id,
            maximum_snapshot_id=snapshot.get("notification_snapshot_id"))
        if not historical.complete:
            return output
        report = historical.reports.get(report_id)
        if target["type"] == "report":
            if (report is None or report["identity"] != target.get("source_identity")
                    or report["revision"] != target.get("report_revision")
                    or report["source_keys"] != sorted(target.get("source_keys") or [])
                    or report["fingerprint"] != target.get("result_fingerprint")):
                return output
            output.update(status="available", report=_safe_report(report),
                          original_records=[{key: deepcopy(row[key]) for key in SourceEnvelope.model_fields if key in row}
                                            for row in report["sources"]])
        elif target.get("change_kind") == "withdrawn":
            control = historical.controls.get(report_id)
            if (control and list(_identity(control)) == target.get("source_identity")
                    and control["revisionId"] == target.get("control_revision")
                    and [control["key"]] == target.get("control_source_keys")):
                output["control_records"] = [{key: deepcopy(control[key]) for key in SourceEnvelope.model_fields if key in control}]
                previous_view = snapshot.get("previous_publication_view")
                previous = certified_reports(previous_view, sources)
                old = previous.reports.get(report_id) if previous.complete and previous_view else None
                if (old and previous_view.get("patient_id") == notification["patient_id"]
                        and old["revision"] == target.get("report_revision") and old["source_keys"] == target.get("source_keys")
                        and old["fingerprint"] == target.get("result_fingerprint")
                        and _follows(control, old["revision"], [*historical.sources, *historical_lineage])):
                    output.update(status="available", report=_safe_report(old),
                        original_records=[{key: deepcopy(row[key]) for key in SourceEnvelope.model_fields if key in row}
                                          for row in old["sources"]],
                        control_records=output["control_records"])
        return output
    except (KeyError, TypeError, ValueError):
        return output
