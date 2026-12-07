"""准确区分收到、读出和已发布资料；本模块只处理传入快照，不读数据库。"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
import json
from typing import Any, Literal

from .models import BoundFact, NoRelevantFacts, SourceEnvelope


VERSION = "source-coverage-1"
RELATION_EVIDENCE_VERSION = "approved-relation-evidence-1"
SourceRef = dict[str, Any]
PublicationRef = dict[str, Any]
_SELECTED = {"current", "retained_previous"}
_SUCCESS = {"facts", "no_relevant_facts", "control"}
_DISPLAY_FIELDS = {"patient_title", "patient_text", "responsible_party", "responsibility_text"}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def manifest_digest(manifest: Mapping) -> str:
    return sha256(_canonical(manifest).encode("utf-8")).hexdigest()


def fact_digest(fact: BoundFact | Mapping) -> str:
    """绑定全部医疗与用途；未指定的新可选用途兼容升级前的发布。"""
    value = fact.model_dump(mode="json") if isinstance(fact, BoundFact) else dict(fact)
    # 升级前的发布没有 patient_use；模型解析会补 None。两者都表示尚未
    # 指定用途，不能因此使原本准确的来源清单失效。非空用途仍参与指纹，
    # 不能把已确认的 detail/waiting 改成 action 后沿用旧审核依据。
    if value.get("patient_use") is None:
        value.pop("patient_use", None)
    # 第二模型复核记录只是说明；它的结果（状态、是否以前的情况）已经写在事实本身，指纹不重复计入，
    # 这样不带复核记录重新绑定的同一事实（范围补充审核等）仍对得上。
    value.pop("judgment_review", None)
    return sha256(_canonical({key: item for key, item in value.items() if key not in _DISPLAY_FIELDS}).encode("utf-8")).hexdigest()


def publication_ref(view: Mapping | None, publication_id: str | None = None,
                    source_revision: int | None = None) -> PublicationRef | None:
    """对存储原始发布内容取指纹；不能传入页面上重新整理过的副本。"""
    if view is None:
        return None
    revision = source_revision if source_revision is not None else view.get("version")
    if not isinstance(revision, int):
        raise ValueError("The published source revision is missing")
    return {"publication_id": publication_id, "source_revision": revision,
            "view_digest": sha256(_canonical(view).encode("utf-8")).hexdigest()}


def source_ref(source: Mapping | SourceEnvelope | BoundFact) -> SourceRef:
    if isinstance(source, BoundFact):
        return {"source_key": source.source_key, "source_identity": list(source.source_identity),
                "source_revision": source.source_revision}
    row = source.model_dump(mode="json") if isinstance(source, SourceEnvelope) else source
    identity = row.get("identity")
    if isinstance(identity, Mapping):
        identity = [identity.get(name) for name in ("systemId", "sourcePatientId", "recordId")]
    else:
        identity = row.get("source_identity")
    key, revision = row.get("key", row.get("source_key")), row.get("revisionId", row.get("source_revision"))
    if (not isinstance(key, str) or not key or not isinstance(revision, str) or not revision
            or not isinstance(identity, (list, tuple)) or len(identity) != 3
            or not all(isinstance(value, str) and value for value in identity)):
        raise ValueError("An exact source identity and revision are required")
    return {"source_key": key, "source_identity": list(identity), "source_revision": revision}


def _token(ref: Mapping) -> tuple:
    ref = source_ref(ref)
    return (*ref["source_identity"], ref["source_revision"], ref["source_key"])


def _identity(ref: Mapping) -> tuple:
    return tuple(source_ref(ref)["source_identity"])


def _rows(source_rows: Sequence[Mapping]) -> tuple[dict[tuple, dict], list[dict]]:
    rows, issues = {}, []
    keys = {}
    blocked_tokens, blocked_keys = set(), set()
    for raw in source_rows:
        row = raw.model_dump(mode="json") if isinstance(raw, SourceEnvelope) else deepcopy(dict(raw))
        try:
            token = _token(row)
            key = source_ref(row)["source_key"]
            if token in blocked_tokens or key in blocked_keys:
                continue
            if token in rows and _canonical(rows[token]) != _canonical(row):
                rows.pop(token, None)
                blocked_tokens.add(token)
                blocked_keys.add(key)
                raise ValueError("Conflicting copies of one source revision")
            if key in keys and keys[key] != token:
                rows.pop(keys[key], None)
                blocked_tokens.update({keys[key], token})
                blocked_keys.add(key)
                raise ValueError("One source key identifies different revisions")
            rows[token], keys[key] = row, token
        except (TypeError, ValueError) as error:
            issues.append({"code": "coverage_invalid_source", "message": str(error)})
    return rows, issues


def _facts(view: Mapping | None, *, digest_cache=None, snapshot_digests=None) -> tuple[list[BoundFact], list[dict]]:
    result, issues = {}, []
    for track in (view or {}).get("tracks", []):
        for activity in track.get("activities", []):
            for raw in activity.get("facts", []):
                try:
                    fact = BoundFact.model_validate(raw)
                    if fact.fact_id in result and result[fact.fact_id] != fact:
                        raise ValueError("One published fact identity has conflicting content")
                    if digest_cache is not None:
                        # 只复用纯指纹计算。每个快照仍独立解析医疗事实，不能
                        # 共享可变模型；相同编号但任意原始内容改变都会重新计算。
                        exact = _canonical(raw.model_dump(mode="json") if isinstance(raw, BoundFact) else raw)
                        if exact not in digest_cache:
                            digest_cache[exact] = fact_digest(fact)
                        snapshot_digests[fact.fact_id] = digest_cache[exact]
                    result[fact.fact_id] = fact
                except (TypeError, ValueError) as error:
                    issues.append({"code": "coverage_invalid_fact", "message": str(error)})
    return list(result.values()), issues


def _metadata_matches(meta: Mapping | None, row: Mapping) -> bool:
    if meta is None:
        return True
    try:
        if _token(meta) != _token(row):
            return False
    except (TypeError, ValueError):
        return False
    names = {"author_role": "authorRole", "authored_at": "authoredAt", "clinical_time": "clinicalTime",
             "operation": "operation", "links": "links"}
    for saved_name, original_name in names.items():
        if saved_name in meta and meta[saved_name] != row.get(original_name):
            return False
    payload = row.get("sourcePayload") or {}
    for name in ("content", "recordType", "arrangementId", "reportId", "orderId"):
        if name in meta and meta[name] != payload.get(name):
            return False
    return True


def _fact_matches(fact: BoundFact, row: Mapping) -> bool:
    if _token(fact) != _token(row) or row.get("operation") == "retract":
        return False
    if row.get("received_at") and fact.received_at != row["received_at"]:
        return False
    return all(getattr(fact, name) == row.get(key) for name, key in (
        ("organization_id", "organizationId"), ("author_role", "authorRole"),
        ("authored_at", "authoredAt"), ("clinical_time", "clinicalTime")))


def _empty_declaration(value: Any, row: Mapping) -> dict:
    declaration = NoRelevantFacts.model_validate(value)
    def texts(item):
        if isinstance(item, str):
            yield item
        elif isinstance(item, Mapping):
            for child in item.values():
                yield from texts(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                yield from texts(child)
    originals = list(texts(row.get("sourcePayload") or {}))
    if any(not quote.strip() or not any(quote in original for original in originals)
           for quote in declaration.evidence_quotes):
        raise ValueError("The successful empty result is not supported by exact source evidence")
    return declaration.model_dump(mode="json")


def _entry(row: Mapping, *, outcome="not_attempted", facts=(), selection="not_selected",
           reason="not_selected", cache_key=None, retained_because=None, control=None, known_digests=None) -> dict:
    return {"source_ref": source_ref(row), "predecessor_revision": row.get("predecessorRevisionId"),
            "operation": row.get("operation"), "primary_outcome": outcome, "cache_key": cache_key,
            "fact_ids": sorted(f.fact_id for f in facts),
            "fact_digests": {f.fact_id: (known_digests[f.fact_id] if known_digests is not None else fact_digest(f)) for f in facts},
            "selection": selection,
            "selection_reason": reason, "retained_because": deepcopy(retained_because),
            "control": deepcopy(control)}


@dataclass
class PublishedCoverage:
    publication_ref: PublicationRef | None = None
    facts: list[BoundFact] = field(default_factory=list)
    current_sources: list[dict] = field(default_factory=list)
    historical_sources: list[dict] = field(default_factory=list)
    # 非当前预约事实只用于确认同一个预约的身份，不能回到当前医疗事项。
    historical_appointment_facts: list[BoundFact] = field(default_factory=list)
    # 准确关系引用的旧申请，只能核对同一安排和等待终点，不能恢复当前任务。
    historical_relation_facts: list[BoundFact] = field(default_factory=list)
    lineage: list[dict] = field(default_factory=list)
    manifest: dict = field(default_factory=dict)
    clinical_as_of: str | None = None
    complete: bool = True
    issues: list[dict] = field(default_factory=list)
    verified_controls: list[dict] = field(default_factory=list)
    withdrawn_refs: list[SourceRef] = field(default_factory=list)

    @property
    def current_facts(self):
        return self.facts


@dataclass
class CoverageSelection(PublishedCoverage):
    changed_source_refs: list[SourceRef] = field(default_factory=list)
    failed_target_refs: list[SourceRef] = field(default_factory=list)
    targets_complete: bool = False
    disposition: Literal["reviewable", "no_patient_change", "failed"] = "failed"


def _lineage(rows: Iterable[Mapping]) -> list[dict]:
    """只复制结构；任何正文、来源关系或联系方式都不越过此边界。"""
    return [{"source_ref": source_ref(row), "predecessor_revision": row.get("predecessorRevisionId"),
             "operation": row.get("operation")} for row in rows]


def _version_groups(rows: Mapping[tuple, Mapping]):
    groups = defaultdict(list)
    for token, row in rows.items():
        groups[token[:3]].append((token, row))
    for identity, versions in groups.items():
        replaced = {row.get("predecessorRevisionId") for _, row in versions if row.get("predecessorRevisionId")}
        yield identity, versions, [(token, row) for token, row in versions if token[3] not in replaced]


def _required_selection(rows, outcomes, baseline_entries):
    """选择及发布门槛共用的版本覆盖要求；不依赖候选宣称了哪些条目。"""
    required = {}
    for identity, _versions, heads in _version_groups(rows):
        if len(heads) == 1:
            token, _row = heads[0]
            reading = outcomes.get(token, {})
            outcome = reading.get("outcome", reading.get("primary_outcome"))
            if outcome in _SUCCESS:
                required[token] = ("withdrawn" if outcome == "control" else "current", reading)
                continue
        for token, prior in baseline_entries.items():
            if token[:3] == identity and prior.get("selection") in _SELECTED | {"withdrawn"}:
                required[token] = ("withdrawn" if prior["selection"] == "withdrawn" else "retained_previous", prior)
    return required


def _clinical_cutoff(rows, required, baseline, outcomes):
    cutoff = baseline.clinical_as_of
    prior_fact_identities = {tuple(fact.source_identity) for fact in baseline.facts}
    prior_controls = {_token(entry["source_ref"]) for entry in baseline.verified_controls}
    for token, (selection, evidence) in required.items():
        outcome = evidence.get("outcome", evidence.get("primary_outcome"))
        if token not in outcomes or selection == "retained_previous":
            continue
        advances = (outcome == "facts" or outcome == "control" and token not in prior_controls
                    or outcome == "no_relevant_facts" and token[:3] in prior_fact_identities)
        if advances:
            candidate = rows[token].get("received_at") or rows[token].get("authoredAt")
            if _instant(candidate) > _instant(cutoff):
                cutoff = candidate
    return cutoff


def _revision_ancestors(rows, current_tokens):
    """只接受唯一当前版本的准确前序链，不把分叉或无关旧版变成身份证据。"""
    by_revision = defaultdict(list)
    for token in rows:
        by_revision[token[:4]].append(token)
    ancestors = set()
    for head in current_tokens:
        token, seen = head, {head}
        while token in rows and rows[token].get("predecessorRevisionId"):
            candidates = by_revision.get((*token[:3], rows[token]["predecessorRevisionId"]), [])
            if len(candidates) != 1 or candidates[0] in seen:
                break
            token = candidates[0]
            ancestors.add(token)
            seen.add(token)
    return ancestors


def _recover_appointment_identity_facts(view, rows, manifest, *, current_facts=()):
    """核验专用历史身份容器；它没有扩展当前事实或任务的权力。"""
    raw = (view.get("source_state") or {}).get("historical_appointment_facts")
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], [{"code": "coverage_historical_appointment_unverified", "message": "Historical appointment identity facts must be a list"}]
    entries = {_token(entry["source_ref"]): entry for entry in (manifest or {}).get("entries", [])}
    current = {fact.fact_id for fact in current_facts}
    verified, issues = {}, []
    for value in raw:
        try:
            fact = BoundFact.model_validate(value)
            token = _token(fact)
            row, entry = rows[token], entries[token]
            if (fact.fact_type != "appointment" or fact.fact_id in current
                    or not _fact_matches(fact, row) or entry.get("primary_outcome") != "facts"
                    or entry.get("selection") not in {"not_selected", "historical"}
                    or fact.fact_id not in (entry.get("fact_ids") or [])
                    or entry.get("fact_digests", {}).get(fact.fact_id) != fact_digest(fact)
                    or any(_instant(stamp) > _instant(view.get("as_of")) for stamp in
                           (row.get("authoredAt"), row.get("received_at"), row.get("revisionEffectiveAt")) if stamp)):
                raise ValueError("A historical appointment fact lacks its exact successful source evidence")
            if fact.fact_id in verified and verified[fact.fact_id] != fact:
                raise ValueError("Conflicting historical appointment fact identities")
            verified[fact.fact_id] = fact
        except (KeyError, TypeError, ValueError) as error:
            issues.append({"code": "coverage_historical_appointment_unverified", "message": str(error)})
    return list(verified.values()), issues


def relation_identity_candidates(source_rows, current_facts, *, as_of):
    """只列出当前准确关系明确引用、且沿当前版本唯一前序链可达的旧申请。"""
    from .scheduling_responsibility import RELATION, _target_source
    rows, issues = _rows(source_rows)
    if issues:
        return {}
    current_tokens = {_token(fact) for fact in current_facts}
    ancestors = _revision_ancestors(rows, current_tokens)
    documents = {}
    for token, row in rows.items():
        payload = row.get("sourcePayload") or {}
        documents[row["key"]] = {**payload, "key": row["key"],
            "source_identity": list(token[:3]), "source_revision": token[3],
            "operation": row.get("operation"), "authored_at": row.get("authoredAt"),
            "clinical_time": row.get("clinicalTime")}
    wanted = {}
    for own_token in current_tokens:
        for link in rows.get(own_token, {}).get("links") or []:
            if not isinstance(link, Mapping) or link.get("relation") != RELATION:
                continue
            target = _target_source(link, documents, as_of)
            if target is None:
                continue
            token = (*target["source_identity"], target["source_revision"], target["key"])
            row = rows.get(token, {})
            if (token not in ancestors or token in current_tokens
                    or target.get("status") not in {"requested", "ordered", "planned"}
                    or target.get("scheduledStart") or target.get("scheduledEnd")
                    or any(_instant(stamp) > _instant(as_of) for stamp in
                           (row.get("received_at"), row.get("revisionEffectiveAt")) if stamp)):
                continue
            wanted[token] = row
    return wanted


def select_relation_identity_facts(candidates, source_rows, current_facts, *, as_of):
    """专用身份证据不扩大当前facts、来源或联系支持；冲突来源整份拒收。"""
    if not candidates:
        return []
    wanted = relation_identity_candidates(source_rows, current_facts, as_of=as_of)
    result, blocked = {}, set()
    for raw in candidates:
        try:
            fact = raw if isinstance(raw, BoundFact) else BoundFact.model_validate(raw)
            token = _token(fact)
            row = wanted.get(token)
            if (row is None or token in blocked or fact.fact_type != "order"
                    or fact.explicit_id != row["sourcePayload"].get("arrangementId")
                    or not _fact_matches(fact, row)):
                continue
            if token in result and result[token] != fact:
                result.pop(token, None)
                blocked.add(token)
            else:
                result[token] = fact
        except (KeyError, TypeError, ValueError):
            continue
    return [result[token] for token in sorted(result)]


def _recover_relation_identity_facts(view, rows, manifest, current_facts, external=()):
    entries = {_token(entry["source_ref"]): entry for entry in (manifest or {}).get("entries", [])}
    raw = (view.get("source_state") or {}).get("historical_relation_facts") or []
    if not raw and not external:
        return []
    verified = []
    for value in [*(raw if isinstance(raw, list) else []), *external]:
        try:
            fact = value if isinstance(value, BoundFact) else BoundFact.model_validate(value)
            entry = entries[_token(fact)]
            if (entry.get("primary_outcome") == "facts"
                    and entry.get("selection") in {"not_selected", "historical"}
                    and fact.fact_id in (entry.get("fact_ids") or [])
                    and entry.get("fact_digests", {}).get(fact.fact_id) == fact_digest(fact)):
                verified.append(fact)
        except (KeyError, TypeError, ValueError):
            continue
    return select_relation_identity_facts(verified, list(rows.values()), current_facts, as_of=view.get("as_of"))


def recover_published_coverage(view: Mapping | None, source_rows: Sequence[Mapping], *,
                               publication_ref: PublicationRef | None = None,
                               published_history: Iterable[Mapping] = (),
                               history_observer=None, history_reader=None, relation_facts=()) -> PublishedCoverage:
    return _recover_published_body(view, source_rows, publication_ref=publication_ref,
        published_history=published_history, history_observer=history_observer, history_reader=history_reader,
        relation_facts=relation_facts)


def _recover_published_body(view: Mapping | None, source_rows: Sequence[Mapping], *,
                            publication_ref: PublicationRef | None = None,
                            published_history: Iterable[Mapping] = (),
                            history_observer=None, materialize_reference=True, recovery_context=None,
                            history_reader=None, relation_facts=()) -> PublishedCoverage:
    """共用全部事实门槛；旧证据不生成没有外部预期值可比较的整页指纹。"""
    if recovery_context is None:
        rows, source_issues = _rows(source_rows)
        recovery_context = {"rows": rows, "issues": source_issues, "fact_digests": {}}
    rows, issues = recovery_context["rows"], deepcopy(recovery_context["issues"])
    snapshot_digests = {}
    facts, fact_issues = _facts(view, digest_cache=recovery_context["fact_digests"], snapshot_digests=snapshot_digests)
    issues.extend(fact_issues)
    result = PublishedCoverage(publication_ref=deepcopy(publication_ref), clinical_as_of=(view or {}).get("as_of"),
                               issues=issues, complete=not issues)
    if view is None:
        return result
    if result.publication_ref is None:
        if materialize_reference:
            result.publication_ref = globals()["publication_ref"](view)
        elif not isinstance(view.get("version"), int):
            # 原来隐含在publication_ref()里的版本门槛仍然保留。
            raise ValueError("The published source revision is missing")
    elif (result.publication_ref.get("source_revision") != view.get("version")
          or result.publication_ref.get("view_digest") != globals()["publication_ref"](
              view, result.publication_ref.get("publication_id"), result.publication_ref.get("source_revision"))["view_digest"]):
        result.issues.append({"code": "coverage_publication_mismatch", "message": "Published content does not match its stored reference"})
        result.complete = False
        return result
    metadata = view.get("source_documents") or {}
    grouped = defaultdict(list)
    for fact in facts:
        try:
            token = _token(fact)
            row = rows.get(token)
            if row is None or not _fact_matches(fact, row) or not _metadata_matches(metadata.get(fact.source_key), row):
                raise ValueError("An exact original revision for a published fact could not be verified")
            cutoff = _instant(view.get("as_of"))
            if any(_instant(value) > cutoff for value in (row.get("received_at"), row.get("authoredAt"), row.get("revisionEffectiveAt")) if value):
                raise ValueError("A source revision was not available at this published information time")
            grouped[token].append(fact)
        except (TypeError, ValueError) as error:
            result.complete = False
            result.issues.append({"code": "coverage_published_fact_unverified", "fact_id": fact.fact_id, "message": str(error)})
    manifest = (view.get("source_state") or {}).get("manifest")
    entries = []
    historical = {}
    if manifest is not None:
        if not isinstance(manifest, Mapping) or manifest.get("version") != VERSION:
            result.complete = False
            result.issues.append({"code": "coverage_unknown_manifest", "message": "The published coverage format is unsupported"})
        else:
            seen_current = set()
            for saved in manifest.get("entries", []):
                try:
                    token = _token(saved["source_ref"])
                    row = rows.get(token)
                    if row is None:
                        raise ValueError("A covered original source revision is missing")
                    selection, outcome = saved.get("selection"), saved.get("primary_outcome")
                    if selection in _SELECTED:
                        if token in seen_current or outcome not in {"facts", "no_relevant_facts"}:
                            raise ValueError("Invalid or duplicate current coverage entry")
                        seen_current.add(token)
                        expected = sorted(f.fact_id for f in grouped.get(token, []))
                        if sorted(saved.get("fact_ids") or []) != expected or (outcome == "facts" and not expected):
                            raise ValueError("Published coverage and its exact facts disagree")
                        expected_digests = {fact.fact_id: snapshot_digests[fact.fact_id]
                                            for fact in grouped.get(token, [])}
                        if saved.get("fact_digests") != expected_digests:
                            raise ValueError("Published fact content differs from its processing coverage")
                        if outcome == "no_relevant_facts":
                            if expected:
                                raise ValueError("A successful empty result cannot carry facts")
                            _empty_declaration(saved.get("no_relevant_facts"), row)
                    if selection == "withdrawn":
                        if outcome != "control" or row.get("operation") != "retract":
                            raise ValueError("Withdrawal is not backed by an exact retraction")
                        result.verified_controls.append(deepcopy(saved))
                        result.withdrawn_refs.append(source_ref(row))
                    if outcome in _SUCCESS and selection in _SELECTED | {"historical", "withdrawn"}:
                        historical[token] = row
                    entries.append(deepcopy(saved))
                except (KeyError, TypeError, ValueError) as error:
                    result.complete = False
                    result.issues.append({"code": "coverage_manifest_unverified", "message": str(error)})
            if set(grouped) - seen_current:
                result.complete = False
                result.issues.append({"code": "coverage_manifest_missing_facts", "message": "Published facts are absent from current coverage"})
    else:
        # 旧来源计数、current_keys和metadata均不能单独证明发布；只从准确当前事实恢复。
        entries = [_entry(rows[token], outcome="facts", facts=values, selection="current", reason="verified_legacy_published_facts",
                          known_digests=snapshot_digests)
                   for token, values in grouped.items()]
        historical.update({token: rows[token] for token in grouped})
    result.facts = [fact for values in grouped.values() for fact in values]
    identity_facts, identity_issues = _recover_appointment_identity_facts(view, rows, manifest, current_facts=result.facts)
    result.historical_appointment_facts = identity_facts
    result.issues.extend(identity_issues)
    if identity_issues:
        result.complete = False
    for fact in identity_facts:
        historical[_token(fact)] = rows[_token(fact)]
    result.historical_relation_facts = _recover_relation_identity_facts(view, rows, manifest, result.facts, relation_facts)
    for fact in result.historical_relation_facts:
        historical[_token(fact)] = rows[_token(fact)]
    current_tokens = {_token(entry["source_ref"]) for entry in entries
                      if entry.get("selection") in _SELECTED and entry.get("primary_outcome") == "facts"}
    result.current_sources = [deepcopy(rows[token]) for token in sorted(current_tokens) if token in grouped]
    # 历史只增加查原文的证据，永远不合并到当前事实或当前联系支持。
    def read_old(snapshot):
        if "view" not in snapshot and callable(snapshot.get("load_view")):
            snapshot = {key: value for key, value in snapshot.items() if key not in {"load_view", "original_body"}} | {
                "view": snapshot["load_view"]()}
        old_view = snapshot.get("view")
        if not isinstance(old_view, Mapping):
            return snapshot, None
        return snapshot, _recover_published_body(old_view, source_rows, materialize_reference=False,
                                                recovery_context=recovery_context)

    for snapshot in published_history:
        # 明确不是较早发布的内容不需要解析；读取后仍核对原页自己的版本。
        old_revision = snapshot.get("revision")
        if (isinstance(old_revision, int) and isinstance(view.get("version"), int)
                and old_revision >= view["version"]):
            continue
        snapshot, old = (history_reader(snapshot, recovery_context, read_old) if history_reader is not None
                         else read_old(snapshot))
        old_view = snapshot.get("view")
        if not isinstance(old_view, Mapping) or old_view is view or old_view.get("patient_id") != view.get("patient_id"):
            continue
        # 来源清单可能属于比当前页面更晚的发布；不能借查历史提前披露。
        old_revision = snapshot.get("revision", old_view.get("version"))
        if (not isinstance(old_revision, int) or not isinstance(view.get("version"), int)
                or old_revision >= view["version"]):
            continue
        if old is not None and old.complete:
            disclosed_sources = []
            for row in old.historical_sources:
                if all(_instant(value) <= _instant(view.get("as_of")) for value in
                       (row.get("received_at"), row.get("authoredAt"), row.get("revisionEffectiveAt")) if value):
                    historical[_token(row)] = row
                    disclosed_sources.append(row)
            if history_observer is not None:
                # 读侧缓存只接收本入口已经核实且不超截止点的历史证据，
                # 不另维护一套更宽松的旧来源准入规则。
                history_observer(snapshot, old, disclosed_sources)
    result.historical_sources = [deepcopy(historical[token]) for token in sorted(historical)]
    result.lineage = _lineage(rows.values())
    result.manifest = deepcopy(dict(manifest)) if isinstance(manifest, Mapping) else {
        "version": VERSION, "patient_id": view.get("patient_id"), "source_revision": view.get("version"),
        "attempt_id": None, "baseline_publication": None, "clinical_as_of": result.clinical_as_of,
        "entries": entries, "recovered_legacy": True}
    return result


def _instant(value: str | None) -> float:
    if not value:
        return float("-inf")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.timestamp() if stamp.utcoffset() is not None else float("-inf")
    except (TypeError, ValueError):
        return float("-inf")


def select_source_coverage(*, source_rows: Sequence[Mapping], read_results: Sequence[Mapping],
                           baseline: PublishedCoverage, processing: Mapping,
                           source_revision: int) -> CoverageSelection:
    rows, issues = _rows(source_rows)
    result = CoverageSelection(publication_ref=deepcopy(baseline.publication_ref),
        clinical_as_of=baseline.clinical_as_of, complete=baseline.complete and not issues,
        issues=deepcopy(baseline.issues) + issues)
    if processing.get("baseline_publication") != baseline.publication_ref:
        result.complete = False
        result.issues.append({"code": "coverage_baseline_mismatch", "message": "Processing did not start from this exact publication"})
    outcomes = {}
    for raw in read_results:
        try:
            token = _token(raw["source_ref"])
            if token not in rows or token in outcomes:
                raise ValueError("Processing has a missing or duplicate exact source result")
            if raw.get("attempt_id") not in (None, processing.get("attempt_id")):
                raise ValueError("A source result belongs to another processing attempt")
            value = deepcopy(dict(raw))
            value["outcome"] = raw.get("outcome", raw.get("primary_outcome"))
            values = [fact if isinstance(fact, BoundFact) else BoundFact.model_validate(fact) for fact in raw.get("facts", [])]
            if any(not _fact_matches(fact, rows[token]) for fact in values):
                raise ValueError("Read facts do not match their exact original revision")
            if value["outcome"] == "facts" and not values:
                raise ValueError("A facts result cannot be empty")
            if value["outcome"] != "facts" and values:
                raise ValueError("An empty, failed or control result cannot carry clinical facts")
            if value["outcome"] == "no_relevant_facts" and not value.get("no_relevant_facts"):
                raise ValueError("A successful empty result needs its explicit declaration")
            if value["outcome"] == "no_relevant_facts":
                value["no_relevant_facts"] = _empty_declaration(value["no_relevant_facts"], rows[token])
            if value["outcome"] == "control" and rows[token].get("operation") != "retract":
                raise ValueError("Only an exact retraction is a whole-document control")
            if value["outcome"] not in _SUCCESS | {"failed"}:
                raise ValueError("Unknown primary reading outcome")
            value["facts"] = values
            outcomes[token] = value
        except (KeyError, TypeError, ValueError) as error:
            result.complete = False
            result.issues.append({"code": "coverage_invalid_read_result", "message": str(error)})
    targets = [source_ref(ref) for ref in processing.get("target_refs", [value["source_ref"] for value in read_results])]
    rejected = [source_ref(ref) for ref in processing.get("rejected_target_refs", [])]
    result.failed_target_refs = [ref for ref in targets if outcomes.get(_token(ref), {}).get("outcome") not in _SUCCESS]
    result.failed_target_refs.extend(ref for ref in rejected if ref not in result.failed_target_refs)
    result.targets_complete = not result.failed_target_refs
    prior_facts = defaultdict(list)
    for fact in baseline.facts:
        prior_facts[_token(fact)].append(fact)
    baseline_entries = {_token(entry["source_ref"]): entry for entry in baseline.manifest.get("entries", [])
                        if entry.get("selection") in _SELECTED | {"withdrawn"}}
    selected, selected_zero, controls = {}, {}, {}
    entries = {}
    for token, old in baseline_entries.items():
        if token in rows:
            entry = deepcopy(old)
            entry["selection"] = "historical"
            entry["selection_reason"] = "previously_published"
            entries[token] = entry
    historical = {_token(row): deepcopy(row) for row in baseline.historical_sources}
    for identity, versions, heads in _version_groups(rows):
        prior = [token for token in prior_facts if token[:3] == identity]
        eligible = len(heads) == 1
        head_token, head = heads[0] if eligible else (None, None)
        read = outcomes.get(head_token, {})
        outcome = read.get("outcome")
        # 同版以前成功、此次没有重新读到时仍以已发布事实为准。
        prior_entry = baseline_entries.get(head_token, {})
        if eligible and outcome in {None, "failed"} and prior_entry.get("selection") == "withdrawn":
            controls[head_token] = deepcopy(prior_entry)
            entries[head_token] = deepcopy(prior_entry)
            if outcome == "failed":
                entries[head_token]["attempt_outcome"] = "failed"
            continue
        if eligible and outcome == "control":
            entry = _entry(head, outcome="control", selection="withdrawn", reason="explicit_source_retraction",
                           control={"operation": "retract", "source_ref": source_ref(head)})
            controls[head_token] = entries[head_token] = entry
            historical[head_token] = head
            continue
        if eligible and outcome in {"facts", "no_relevant_facts"}:
            values = read.get("facts", [])
            entry = _entry(head, outcome=outcome, facts=values, selection="current", reason="successfully_read_current_revision",
                           cache_key=read.get("cache_key"))
            if outcome == "no_relevant_facts":
                entry["no_relevant_facts"] = deepcopy(read["no_relevant_facts"])
                selected_zero[head_token] = entry
            else:
                selected[head_token] = values
            entries[head_token] = entry
            historical[head_token] = head
            continue
        if eligible and head_token in baseline_entries and prior_entry.get("primary_outcome") == "no_relevant_facts":
            retained = deepcopy(prior_entry)
            retained.update(selection="retained_previous", selection_reason="previous_successful_empty_result_retained")
            selected_zero[head_token] = entries[head_token] = retained
            continue
        if not eligible:
            result.issues.append({"code": "coverage_ambiguous_revision_heads", "identity": list(identity),
                                  "message": "Several or no exact revision heads exist; previous confirmed content is retained"})
        for token, prior_entry in baseline_entries.items():
            if token[:3] != identity or token not in rows:
                continue
            if prior_entry.get("selection") == "withdrawn":
                controls[token] = entries[token] = deepcopy(prior_entry)
            elif prior_entry.get("primary_outcome") == "no_relevant_facts":
                retained = deepcopy(prior_entry)
                retained.update(selection="retained_previous", selection_reason="previous_successful_empty_result_retained")
                selected_zero[token] = entries[token] = retained
        for token in prior:
            if token not in rows:
                result.complete = False
                continue
            selected[token] = prior_facts[token]
            entry = _entry(rows[token], outcome="facts", facts=prior_facts[token], selection="retained_previous",
                           reason="current_revision_not_successfully_read", retained_because=source_ref(head) if head else None,
                           cache_key=baseline_entries.get(token, {}).get("cache_key"))
            if token == head_token and outcome == "failed":
                entry["attempt_outcome"] = "failed"
            entries[token] = entry
    for token, read in outcomes.items():
        if token not in entries:
            entries[token] = _entry(rows[token], outcome=read["outcome"], facts=read.get("facts", []), reason="not_selected_current_revision",
                                    cache_key=read.get("cache_key"))
    result.facts = [fact for token in sorted(selected) for fact in selected[token]]
    if len({fact.fact_id for fact in result.facts}) != len(result.facts):
        result.complete = False
        result.issues.append({"code": "coverage_duplicate_fact_identity", "message": "Different selected facts share one identity"})
    result.current_sources = [deepcopy(rows[token]) for token in sorted(selected)]
    required = _required_selection(rows, outcomes, baseline_entries)
    cutoff = _clinical_cutoff(rows, required, baseline, outcomes)
    relation_candidates = [*baseline.facts, *baseline.historical_relation_facts]
    relation_candidates.extend(fact for read in outcomes.values() if read["outcome"] == "facts" for fact in read["facts"])
    result.historical_relation_facts = select_relation_identity_facts(
        relation_candidates, source_rows, result.facts, as_of=cutoff)
    for fact in result.historical_relation_facts:
        token = _token(fact)
        historical[token] = rows[token]
        prior = next((entry for entry in baseline.manifest.get("entries", [])
                      if _token(entry["source_ref"]) == token), None)
        if prior is not None and any(old.fact_id == fact.fact_id and fact_digest(old) == fact_digest(fact)
                for old in [*baseline.facts, *baseline.historical_relation_facts]):
            entries[token] = deepcopy(prior)
            if entries[token].get("selection") in _SELECTED:
                entries[token].update(selection="historical", selection_reason="previously_published")
    identity_facts = {fact.fact_id: fact for fact in baseline.historical_appointment_facts}
    baseline_identity_tokens = {_token(fact) for fact in [*baseline.facts, *baseline.historical_appointment_facts]
                                if fact.fact_type == "appointment"}
    # 已核的基线原预约被成功修订替换，也需要保留稳定身份；不依赖旧卡归组。
    for fact in baseline.facts:
        if _token(fact) not in selected and fact.fact_type == "appointment":
            identity_facts[fact.fact_id] = fact
    ancestors = _revision_ancestors(rows, selected)
    for token, read in outcomes.items():
        if token in ancestors and token not in baseline_identity_tokens and read["outcome"] == "facts":
            for fact in read.get("facts", []):
                if fact.fact_type == "appointment":
                    identity_facts[fact.fact_id] = fact
    baseline_all_entries = {_token(entry["source_ref"]): entry for entry in baseline.manifest.get("entries", [])}
    result.historical_appointment_facts = [fact for fact in identity_facts.values() if _token(fact) not in selected]
    for fact in result.historical_appointment_facts:
        token = _token(fact)
        if token not in rows:
            result.complete = False
            result.issues.append({"code": "coverage_historical_appointment_missing", "message": "An exact historical appointment source is missing"})
            continue
        historical[token] = rows[token]
        if token in baseline_identity_tokens and token in baseline_all_entries:
            # 后来重读失败或用另一种方式提取，不能抹掉此前已核的准确身份证据。
            entries[token] = deepcopy(baseline_all_entries[token])
            if entries[token].get("selection") in _SELECTED:
                entries[token].update(selection="historical", selection_reason="previously_published")
        elif token not in entries and token in baseline_all_entries:
            entries[token] = deepcopy(baseline_all_entries[token])
    result.historical_sources = [deepcopy(historical[token]) for token in sorted(historical)]
    result.lineage = _lineage(rows.values())
    result.verified_controls = list(controls.values())
    result.withdrawn_refs = [source_ref(rows[token]) for token in sorted(controls)]
    prior_selected = {token for token, entry in baseline_entries.items() if entry.get("selection") in _SELECTED | {"withdrawn"}}
    after_selected = set(selected) | set(selected_zero) | set(controls)
    before_facts = {fact.fact_id: fact.model_dump(mode="json") for fact in baseline.facts}
    after_facts = {fact.fact_id: fact.model_dump(mode="json") for fact in result.facts}
    fact_change = before_facts != after_facts
    new_controls = set(controls) - {token for token, entry in baseline_entries.items() if entry.get("selection") == "withdrawn"}
    changed = (after_selected ^ prior_selected) | new_controls
    if fact_change:
        changed |= {_token(fact) for fact in result.facts if before_facts.get(fact.fact_id) != fact.model_dump(mode="json")}
    result.changed_source_refs = [source_ref(rows[token]) for token in sorted(changed) if token in rows]
    required = _required_selection(rows, outcomes, baseline_entries)
    cutoff = _clinical_cutoff(rows, required, baseline, outcomes)
    result.clinical_as_of = cutoff
    patient_change = fact_change or bool(new_controls)
    successful_target = any(outcomes.get(_token(ref), {}).get("outcome") in _SUCCESS for ref in targets)
    result.disposition = ("failed" if not result.complete or (not successful_target and bool(result.failed_target_refs))
                          else "reviewable" if patient_change else "no_patient_change")
    result.manifest = {"version": VERSION, "patient_id": processing.get("patient_id") or baseline.manifest.get("patient_id"),
        "source_revision": source_revision, "attempt_id": processing.get("attempt_id"),
        "baseline_publication": deepcopy(baseline.publication_ref), "clinical_as_of": cutoff,
        "entries": [entries[token] for token in sorted(entries)], "disposition": result.disposition,
        "targets_complete": result.targets_complete, "failed_target_refs": deepcopy(result.failed_target_refs)}
    return result


def resolve_published_sources(view: Mapping, source_rows: Sequence[Mapping], *,
                              purpose: Literal["current_support", "historical_disclosure"],
                              publication_ref: PublicationRef | None = None,
                              published_history: Iterable[Mapping] = ()) -> list[dict]:
    if purpose not in {"current_support", "historical_disclosure"}:
        raise ValueError("Unknown published-source purpose")
    # 当前支持只核对准确已发布事实。历史仅可增加旧原文披露，不能
    # 授权当前联系方式；因此也不应为每次联系轮询恢复整条发布历史。
    coverage = recover_published_coverage(view, source_rows, publication_ref=publication_ref,
        published_history=published_history if purpose == "historical_disclosure" else ())
    if purpose == "current_support":
        return coverage.current_sources
    if purpose == "historical_disclosure":
        return coverage.historical_sources


def assert_reviewable_coverage(view: Mapping, *, current_publication_ref: PublicationRef | None,
                               current_source_revision: int, saved_processing: Mapping,
                               source_rows: Sequence[Mapping], baseline_view: Mapping | None = None,
                               baseline_relation_facts=()) -> None:
    manifest = (view.get("source_state") or {}).get("manifest")
    if not isinstance(manifest, Mapping) or manifest.get("version") != VERSION:
        raise ValueError("The update has no verifiable source coverage; regenerate it before publication")
    if (manifest.get("source_revision") != current_source_revision or view.get("version") != current_source_revision
            or saved_processing.get("source_revision") != current_source_revision):
        raise ValueError("Source records changed before this update could be published")
    if manifest.get("baseline_publication") != current_publication_ref or saved_processing.get("baseline_publication") != current_publication_ref:
        raise ValueError("The confirmed care pathway changed; regenerate this update")
    if not manifest.get("attempt_id") or manifest.get("attempt_id") != saved_processing.get("attempt_id"):
        raise ValueError("This update belongs to a different processing attempt")
    if saved_processing.get("manifest_digest") != manifest_digest(manifest):
        raise ValueError("The update coverage does not match the completed processing attempt")
    if manifest.get("disposition") != "reviewable" or saved_processing.get("status") not in {"reviewable", "completed"}:
        raise ValueError("This processing attempt did not produce a reviewable patient update")
    if current_publication_ref is not None and baseline_view is None:
        raise ValueError("The exact confirmed baseline is required to validate retained content")
    baseline = recover_published_coverage(baseline_view, source_rows, publication_ref=current_publication_ref,
        relation_facts=baseline_relation_facts)
    if not baseline.complete:
        raise ValueError("The exact confirmed baseline cannot be recovered")
    durable = {}
    saved_results = saved_processing.get("read_results", saved_processing.get("source_results", []))
    if isinstance(saved_results, Mapping):
        saved_results = list(saved_results.values())
    for result in saved_results:
        try:
            token = _token(result["source_ref"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("A durable processing result lacks its exact source revision") from None
        if token in durable:
            raise ValueError("Several durable processing results claim one source revision")
        durable[token] = result
    baseline_entries = {_token(entry["source_ref"]): entry for entry in baseline.manifest.get("entries", [])
                        if entry.get("selection") in _SELECTED | {"withdrawn"}}
    prior_history = {_token(row) for row in baseline.historical_sources}
    rows, row_issues = _rows(source_rows)
    if row_issues:
        raise ValueError("The source revisions contain conflicting or invalid originals")
    required = _required_selection(rows, durable, baseline_entries)
    claimed = {_token(entry["source_ref"]): entry for entry in manifest.get("entries", [])
               if entry.get("selection") in _SELECTED | {"withdrawn"}}
    if set(required) != set(claimed):
        raise ValueError("The update omitted confirmed content without a successful replacement or withdrawal")
    for token, (selection, evidence) in required.items():
        entry = claimed[token]
        outcome = evidence.get("outcome", evidence.get("primary_outcome"))
        if (entry.get("selection") != selection or entry.get("primary_outcome") != outcome
                or sorted(entry.get("fact_ids") or []) != sorted(evidence.get("fact_ids") or [])
                or (entry.get("fact_digests") or {}) != (evidence.get("fact_digests") or {})
                or entry.get("no_relevant_facts") != evidence.get("no_relevant_facts")):
            raise ValueError("The update coverage differs from the durable reading and confirmed baseline")
    expected_cutoff = _clinical_cutoff(rows, required, baseline, durable)
    if manifest.get("clinical_as_of") != expected_cutoff or view.get("as_of") != expected_cutoff:
        raise ValueError("The patient information time is not supported by successful clinical sources")
    for entry in manifest.get("entries", []):
        token = _token(entry["source_ref"])
        selected, outcome = entry.get("selection"), entry.get("primary_outcome")
        actual = durable.get(token, {})
        actual_outcome = actual.get("outcome", actual.get("primary_outcome"))
        if selected == "retained_previous":
            prior = baseline_entries.get(token)
            if (not prior or prior.get("selection") not in _SELECTED
                    or prior.get("primary_outcome") != outcome
                    or prior.get("fact_ids") != entry.get("fact_ids")
                    or prior.get("fact_digests") != entry.get("fact_digests")
                    or prior.get("no_relevant_facts") != entry.get("no_relevant_facts")):
                raise ValueError("Retained content is not the exact confirmed baseline content")
        elif selected == "current":
            if actual_outcome != outcome or outcome not in {"facts", "no_relevant_facts"}:
                raise ValueError("Current content was not successfully read in the durable processing attempt")
            if (sorted(actual.get("fact_ids") or []) != sorted(entry.get("fact_ids") or [])
                    or (actual.get("fact_digests") or {}) != (entry.get("fact_digests") or {})):
                raise ValueError("Current fact content differs from the durable successful reading")
            if outcome == "no_relevant_facts" and actual.get("no_relevant_facts") != entry.get("no_relevant_facts"):
                raise ValueError("The empty-result declaration differs from the durable reading")
        elif selected == "withdrawn":
            prior = baseline_entries.get(token, {})
            if actual_outcome != "control" and prior.get("selection") != "withdrawn":
                raise ValueError("The withdrawal has no durable or confirmed control evidence")
        elif selected == "historical" and token not in prior_history:
            raise ValueError("Historical disclosure has no successful published-source evidence")
    targets = saved_processing.get("target_refs") or []
    if not any(durable.get(_token(ref), {}).get("outcome", durable.get(_token(ref), {}).get("primary_outcome")) in _SUCCESS
               for ref in targets):
        raise ValueError("None of this step's target records was successfully processed")
    coverage = recover_published_coverage(view, source_rows)
    if not coverage.complete or coverage.clinical_as_of != manifest.get("clinical_as_of"):
        raise ValueError("The update cannot be traced to its exact successful source revisions")
    baseline_identity = {fact.fact_id: fact_digest(fact)
                         for fact in [*baseline.facts, *baseline.historical_appointment_facts]
                         if fact.fact_type == "appointment"}
    current_tokens = {_token(fact) for fact in coverage.facts}
    required_identity = {fact.fact_id for fact in [*baseline.facts, *baseline.historical_appointment_facts]
                         if fact.fact_type == "appointment" and _token(fact) not in current_tokens}
    ancestors = _revision_ancestors(rows, current_tokens)
    baseline_identity_tokens = {_token(fact) for fact in [*baseline.facts, *baseline.historical_appointment_facts]
                                if fact.fact_type == "appointment"}
    for token, actual in durable.items():
        if (token in ancestors and token not in baseline_identity_tokens
                and actual.get("outcome", actual.get("primary_outcome")) == "facts"):
            required_identity.update(actual.get("appointment_fact_ids") or [])
    if required_identity != {fact.fact_id for fact in coverage.historical_appointment_facts}:
        raise ValueError("The historical appointment identity evidence was omitted or expanded")
    for fact in coverage.historical_appointment_facts:
        actual = durable.get(_token(fact), {})
        from_current_read = (actual.get("outcome", actual.get("primary_outcome")) == "facts"
                             and fact.fact_id in (actual.get("fact_ids") or [])
                             and (actual.get("fact_digests") or {}).get(fact.fact_id) == fact_digest(fact))
        if not from_current_read and baseline_identity.get(fact.fact_id) != fact_digest(fact):
            raise ValueError("Historical appointment identity lacks an exact durable successful reading or confirmed baseline fact")
    wanted = relation_identity_candidates(source_rows, coverage.facts, as_of=coverage.clinical_as_of)
    baseline_relations = select_relation_identity_facts([*baseline.facts, *baseline.historical_relation_facts],
        source_rows, coverage.facts, as_of=coverage.clinical_as_of)
    required_relations = {fact.fact_id for fact in baseline_relations}
    baseline_digests = {fact.fact_id: fact_digest(fact) for fact in baseline_relations}
    for token, actual in durable.items():
        if token in wanted and actual.get("outcome", actual.get("primary_outcome")) == "facts":
            required_relations.update(actual.get("relation_order_fact_ids") or [])
    raw_relations = (view.get("source_state") or {}).get("historical_relation_facts") or []
    actual_relations = {fact.fact_id for fact in coverage.historical_relation_facts}
    if (not isinstance(raw_relations, list) or len(raw_relations) != len(actual_relations)
            or required_relations != actual_relations):
        raise ValueError("The historical relationship identity evidence was omitted or expanded")
    for fact in coverage.historical_relation_facts:
        actual = durable.get(_token(fact), {})
        supported = (actual.get("outcome", actual.get("primary_outcome")) == "facts"
            and fact.fact_id in (actual.get("fact_ids") or [])
            and actual.get("fact_digests", {}).get(fact.fact_id) == fact_digest(fact))
        if not supported and baseline_digests.get(fact.fact_id) != fact_digest(fact):
            raise ValueError("Historical relationship identity lacks an exact durable successful reading or confirmed baseline fact")
    allowed_documents = {source_ref(row)["source_key"] for row in coverage.current_sources}
    if set(view.get("source_documents") or {}) - allowed_documents:
        raise ValueError("Unselected original content cannot enter the current patient source metadata")
