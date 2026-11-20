"""缓存准确发布的已核来源证据，不保留历史完整页面或替代发布门槛。"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import Future
from copy import deepcopy
from hashlib import sha256
import json
from threading import Lock
from typing import Any

from . import source_coverage as coverage_rules
from .models import SourceEnvelope, BoundFact
from .historical_reads import HistoricalPublicationReads, CompiledHistoricalEvidence


_SCHEDULING_FACT_FIELDS = {
    "fact_id", "source_key", "source_identity", "source_revision", "authored_at",
    "received_at", "is_historical", "is_negated", "status",
}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False, default=lambda item: item.model_dump(mode="json"))


def _source_token(value):
    ref = coverage_rules.source_ref(value)
    return (ref["source_key"], tuple(ref["source_identity"]), ref["source_revision"])


def _decode_result(encoded):
    data, evidence = json.loads(encoded)
    for field in ("facts", "historical_appointment_facts", "historical_relation_facts"):
        data[field] = [BoundFact.model_validate(fact) for fact in data.get(field, [])]
    return coverage_rules.PublishedCoverage(**data), evidence


def published_identity_evidence(snapshot, old_coverage, disclosed_sources=None):
    """裁剪已核发布：普通事实只保留排期引用字段，预约保留身份核对证据。

    调用方必须传 recover_published_coverage 已核完整的结果；历史预约只供
    身份核对，绝不能重新加入当前事实、任务或医疗内容。
    """
    if not old_coverage.complete:
        return None
    prior = snapshot["view"]
    disclosed_sources = old_coverage.historical_sources if disclosed_sources is None else disclosed_sources
    allowed = {_source_token(source) for source in disclosed_sources}
    facts = []
    keys = set()
    appointment_keys = set()
    # 不从旧卡片的归组或历史摘要猜测；这里的每条事实已经过 core 的来源、
    # 版本、截止点和（存在时）发布清单指纹核验。
    for bound in [*old_coverage.facts, *old_coverage.historical_appointment_facts, *old_coverage.historical_relation_facts]:
        fact = bound.model_dump(mode="json")
        if _source_token(fact) not in allowed:
            continue
        keys.add(fact["source_key"])
        if fact["fact_type"] == "appointment":
            facts.append(fact)
            appointment_keys.add(fact["source_key"])
        else:
            facts.append({key: deepcopy(value) for key, value in fact.items()
                          if key in _SCHEDULING_FACT_FIELDS})
    if not facts:
        return None
    documents = prior.get("source_documents") or {}
    return {"revision": snapshot.get("revision", prior.get("version")),
        "appointment_sources": [deepcopy(row) for row in old_coverage.historical_sources
                                if row["key"] in appointment_keys and _source_token(row) in allowed],
        "view": {
        "version": prior.get("version"), "as_of": prior.get("as_of"),
        "source_documents": {key: deepcopy(documents[key]) for key in keys if key in documents},
        "tracks": [{"activities": [{"facts": facts}]}],
    }}


def _disclosed_identity_evidence(compiled, disclosed_sources):
    """每次仍按当前截止点的已准入来源过滤；不重建已核的旧医疗模型。"""
    if compiled is None:
        return None
    allowed = {_source_token(source) for source in disclosed_sources}
    prior = compiled["view"]
    facts = [fact for track in prior.get("tracks", []) for activity in track.get("activities", [])
             for fact in activity.get("facts", []) if _source_token(fact) in allowed]
    if not facts:
        return None
    keys = {fact["source_key"] for fact in facts}
    return {"revision": compiled.get("revision"), "appointment_sources": [
        source for source in compiled.get("appointment_sources", []) if _source_token(source) in allowed],
        "view": {"version": prior.get("version"), "as_of": prior.get("as_of"),
            "source_documents": {key: value for key, value in prior.get("source_documents", {}).items() if key in keys},
            "tracks": [{"activities": [{"facts": facts}]}]}}


class VerifiedPublicationReads:
    """有限内存复用同一发布与完整来源输入的验证结果；同键只计算一次。"""

    def __init__(self, max_entries: int = 8, max_bytes: int = 32 * 1024 * 1024):
        if max_entries < 1 or max_bytes < 1:
            raise ValueError("Publication-read cache limits must be positive")
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._entries = OrderedDict()
        self._bytes = 0
        self._inflight: dict[tuple, Future] = {}
        self._lock = Lock()
        self._historical = HistoricalPublicationReads(identity_compiler=published_identity_evidence)

    def read(self, view: Mapping | None, sources: Sequence[Mapping | SourceEnvelope], *,
             publication_ref: Mapping | None = None,
             history_loader: Callable[[], Iterable[Mapping]] = lambda: (), relation_facts=()):
        """返回独立的(coverage, historical_evidence)，命中时不读取历史。

        指纹包含当前原始发布全文、准确发布身份、所有来源正文与元数据及
        核验规则版本。不用患者号或来源版本号代替内容核验。不完整结果不缓存。
        """
        # 原始发布本来就是JSON。一次序列化/解析生成独立树，避免反复
        # deepcopy大型显示历史；后续仍以全部原始内容校验准确发布。
        frozen_view = json.loads(_json(view)) if view is not None else None
        frozen_sources = [source.model_dump(mode="json") if isinstance(source, SourceEnvelope)
                          else deepcopy(dict(source)) for source in sources]
        frozen_ref = deepcopy(publication_ref)
        actual_ref = coverage_rules.publication_ref(frozen_view)
        frozen_relations = json.loads(_json(relation_facts))
        key = (coverage_rules.VERSION, coverage_rules.RELATION_EVIDENCE_VERSION, _json(frozen_ref), _json(actual_ref),
               sha256(_json(frozen_sources).encode("utf-8")).hexdigest(), _json(frozen_relations))
        with self._lock:
            saved = self._entries.get(key)
            if saved is not None:
                self._entries.move_to_end(key)
                return _decode_result(saved[0])
            future = self._inflight.get(key)
            owner = future is None
            if owner:
                future = self._inflight[key] = Future()
        if not owner:
            return _decode_result(future.result())
        try:
            evidence = []

            def collect(snapshot, old_coverage, disclosed_sources):
                compact = (_disclosed_identity_evidence(old_coverage.identity_evidence, disclosed_sources)
                           if isinstance(old_coverage, CompiledHistoricalEvidence)
                           else published_identity_evidence(snapshot, old_coverage, disclosed_sources))
                if compact is not None:
                    evidence.append(compact)

            coverage = coverage_rules.recover_published_coverage(
                frozen_view, frozen_sources, publication_ref=frozen_ref,
                published_history=history_loader() if frozen_view is not None else (),
                history_observer=collect, history_reader=self._historical.read, relation_facts=frozen_relations)
            encoded = _json((coverage.__dict__, evidence)).encode("utf-8")
            if coverage.complete:
                size = len(encoded)
                if size <= self.max_bytes:
                    with self._lock:
                        while self._entries and (len(self._entries) >= self.max_entries
                                                or self._bytes + size > self.max_bytes):
                            _, (_, removed_size) = self._entries.popitem(last=False)
                            self._bytes -= removed_size
                        self._entries[key] = (encoded, size)
                        self._bytes += size
            future.set_result(encoded)
            return _decode_result(encoded)
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self._lock:
                self._inflight.pop(key, None)
