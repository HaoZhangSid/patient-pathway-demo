"""只复用逐份旧发布的准确核验，新增来源不会重验不受影响的旧正文。"""
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import json
from threading import Lock
import zlib

from . import source_coverage as rules
from .models import BoundFact


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=lambda item: item.model_dump(mode="json"))


@dataclass
class CompiledHistoricalEvidence:
    """旧页已核通过后的来源准入及身份摘录；不是当前医疗事实Coverage。"""
    historical_sources: list
    identity_evidence: dict | None
    complete: bool = True


class HistoricalPublicationReads:
    """32MiB有界压缩证据；不完整和异常不保存，不按来源编号或版本号命中。"""

    def __init__(self, max_entries=128, max_bytes=32 * 1024 * 1024, *, identity_compiler=None):
        self.max_entries, self.max_bytes = max_entries, max_bytes
        self._entries, self._bytes, self._lock = OrderedDict(), 0, Lock()
        self.identity_compiler = identity_compiler

    def read(self, snapshot, context, recover):
        raw = snapshot.get("original_body")
        if raw is not None and isinstance(raw, (bytes, str)):
            raw = raw.encode("utf-8") if isinstance(raw, str) else raw
        elif isinstance(snapshot.get("view"), dict):
            raw = _json(snapshot["view"]).encode("utf-8")
        else:
            return recover(snapshot)
        key = (rules.VERSION, rules.RELATION_EVIDENCE_VERSION, snapshot.get("evidence_version"), sha256(raw).hexdigest(),
               snapshot.get("revision"), snapshot.get("proposal_id"))
        rows = context["rows"]
        # 全部来源冲突仍由本次完整索引检查。不能因为旧输入曾经正确，
        # 就绕过本次新增的冲突副本或损坏来源。
        with self._lock:
            saved = self._entries.get(key) if not context["issues"] else None
        if saved is not None:
            dependencies, source_digest, compressed = saved
            current_digest = self._dependencies_digest(dependencies, rows)
            if current_digest == source_digest:
                value, data = json.loads(zlib.decompress(compressed))
                if self.identity_compiler is not None:
                    sources = [rows[tuple(token)] for token in data["source_tokens"]]
                    return value, CompiledHistoricalEvidence(sources, data["identity_evidence"])
                for field in ("facts", "historical_appointment_facts", "historical_relation_facts"):
                    data[field] = [BoundFact.model_validate(fact) for fact in data.get(field, [])]
                coverage = rules.PublishedCoverage(**data)
                # 旧核验的局部内容不变；全来源修订关系属于本次索引，不能
                # 留下前一发布时的关系图。
                coverage.lineage = rules._lineage(rows.values())
                with self._lock:
                    if self._entries.get(key) is saved:
                        self._entries.move_to_end(key)
                return value, coverage
        value, coverage = recover(snapshot)
        if coverage is None or not coverage.complete or context["issues"]:
            return value, coverage
        prior = value["view"]
        dependencies = set()
        # manifest也含当时未选中/失败的来源；全部作为依赖，不能只保存
        # 当前facts的几个编号。完整来源行内容进入指纹。
        for entry in ((prior.get("source_state") or {}).get("manifest") or {}).get("entries", []):
            dependencies.add(rules._token(entry["source_ref"]))
        for field in ("facts", "historical_appointment_facts", "historical_relation_facts"):
            dependencies.update(rules._token(fact) for fact in getattr(coverage, field))
        metadata_keys = set(prior.get("source_documents") or {})
        dependencies.update(token for token, row in rows.items() if row["key"] in metadata_keys)
        dependencies = tuple(sorted(dependencies))
        digest = self._dependencies_digest(dependencies, rows)
        if digest is None:
            return value, coverage
        # 内部消费者只需要已准入旧原文及预约/排期身份，不需要重新创建
        # 几万条旧医疗模型。完整门槛已在recover中执行，不能把此摘录当作
        # 当前facts使用。默认调用者仍保留完整独立Coverage。
        if self.identity_compiler is not None:
            evidence = self.identity_compiler(value, coverage, coverage.historical_sources)
            value = {"revision": value.get("revision"), "view": {
                key: prior.get(key) for key in ("patient_id", "version", "as_of")}}
            data = {"source_tokens": [rules._token(source) for source in coverage.historical_sources],
                    "identity_evidence": evidence}
            returned = CompiledHistoricalEvidence(coverage.historical_sources, evidence)
        else:
            data, returned = coverage.__dict__, coverage
        # 保存独立JSON；后面的观察者即使修改模型，也不能污染已核缓存。
        compressed = zlib.compress(_json((value, data)).encode("utf-8"), level=1)
        size = len(compressed)
        if size <= self.max_bytes:
            with self._lock:
                previous = self._entries.pop(key, None)
                if previous is not None:
                    self._bytes -= len(previous[2])
                while self._entries and (len(self._entries) >= self.max_entries or self._bytes + size > self.max_bytes):
                    _, removed = self._entries.popitem(last=False)
                    self._bytes -= len(removed[2])
                self._entries[key] = (dependencies, digest, compressed)
                self._bytes += size
        return value, returned

    @staticmethod
    def _dependencies_digest(dependencies, rows):
        if any(token not in rows for token in dependencies):
            return None
        return sha256(_json([rows[token] for token in dependencies]).encode("utf-8")).hexdigest()
