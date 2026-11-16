"""复用准确已发布输入的患者展示；审核状态和进度不进入派生内容缓存。"""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import Future
from hashlib import sha256
import json
from threading import Lock

from . import source_coverage


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def display_input_key(patient_id, view, publication_ref, sources, knowledge, edits, *, projection_version, presentation_version,
                      rule_versions=()):
    """内容相同才复用；同版本改写、来源变更和知识内容变更也会失效。"""
    digest = sha256(_json((publication_ref, source_coverage.publication_ref(view),
                          sources, knowledge, edits)).encode("utf-8")).hexdigest()
    return (patient_id, source_coverage.VERSION, projection_version, presentation_version, tuple(rule_versions), digest)


class PublishedDisplayCache:
    """有限复用已核展示，同键只重建一次，调用方每次获得独立JSON副本。"""

    def __init__(self, max_entries=8, max_bytes=32 * 1024 * 1024):
        if max_entries < 1 or max_bytes < 1:
            raise ValueError("Published-display cache limits must be positive")
        self.max_entries, self.max_bytes = max_entries, max_bytes
        self._entries = OrderedDict()
        self._bytes = 0
        self._inflight = {}
        self._lock = Lock()

    def read(self, key, build):
        """build 返回(展示,是否完整核验)；不完整结果和异常绝不保留。"""
        with self._lock:
            saved = self._entries.get(key)
            if saved is not None:
                self._entries.move_to_end(key)
                encoded = saved[0]
                future, owner = None, False
            else:
                future = self._inflight.get(key)
                owner = future is None
                if owner:
                    future = self._inflight[key] = Future()
                encoded = None
        if encoded is not None:
            return json.loads(encoded)
        if not owner:
            return json.loads(future.result())
        try:
            view, complete = build()
            encoded = _json(view)
            size = len(encoded.encode("utf-8"))
            if complete and size <= self.max_bytes:
                with self._lock:
                    while self._entries and (len(self._entries) >= self.max_entries
                                              or self._bytes + size > self.max_bytes):
                        _, (_, removed) = self._entries.popitem(last=False)
                        self._bytes -= removed
                    self._entries[key] = (encoded, size)
                    self._bytes += size
            future.set_result(encoded)
            return json.loads(encoded)
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self._lock:
                self._inflight.pop(key, None)
