from __future__ import annotations

import asyncio
from copy import deepcopy
from hashlib import sha256
import time
from datetime import datetime, timezone
from uuid import uuid4

from .config import Settings
from . import instruction_applicability
from .extraction import (Extractor, ExtractionError, canonical, PROMPT_VERSION, SCHEMA_VERSION,
                         PREPARATION_VERSION, STRUCTURED_VERSION,
                         PREPARATION_SEGMENTATION_VERSION)
from .preparation_review import PREPARATION_REVIEW_VERSION
from . import projection
from .models import BoundFact, Extraction, Fact, IngestRequest, SourceEnvelope
from .projection import build_pathway
from .store import Store
from .presentation import add_care_steps, PRESENTATION_VERSION
from .knowledge_publication import load_published_knowledge_snapshot
from .knowledge_matching import knowledge_signature
from .wording import PatientWording, PROMPT_VERSION as WORDING_VERSION
from .event_wording import EventWording, EVENT_PROMPT_VERSION, EVENT_WORDING_VERSION
from .patient_content_integration import build_patient_content_candidate
from .temporal_instructions import VERSION as TEMPORAL_VERSION
from .report_event_extraction import REPORT_EVENT_VERSION
from .report_association import REPORT_ASSOCIATION_VERSION
from .plain_language import LANGUAGE_VERSION
from .wording_review import (DISPLAY_FIELDS, activities, wording_facts, approved_overrides,
                             retain_overrides, apply_fact_wording)
from .source_coverage import (recover_published_coverage, select_source_coverage,
                              manifest_digest, fact_digest)
from .publication_reads import VerifiedPublicationReads, published_identity_evidence


def _update_details(previous: dict | None, view: dict, source_keys: list[str]) -> tuple[dict, list[dict]]:
    """Describe a comparison without changing its clinical projection baseline."""
    before = {a["id"]: a for t in (previous or {}).get("tracks", []) for a in t.get("activities", [])}
    after = {a["id"]: a for t in view.get("tracks", []) for a in t.get("activities", [])}
    changes = {
        "added": sorted(set(after) - set(before)),
        "updated": sorted(key for key in set(before) & set(after)
                          if projection._snapshot(before[key]) != projection._snapshot(after[key])),
        "removed": sorted(set(before) - set(after)),
    }

    def snapshot(activity):
        result = {key: activity.get(key) for key in (
            "title", "text", "status", "activity_type", "phase", "planned_start", "planned_end",
            "scheduled_start", "scheduled_end", "arrival_time", "source_keys",
        ) if activity.get(key) not in (None, "", [])}
        result["has_appointment_fact"] = any(f.get("fact_type") == "appointment" for f in activity.get("facts", []))
        # Source facts preserve explicit schedules, responsibility and detail
        # values; source IDs and enrichment are not patient-field changes.
        result["facts"] = [{key: fact.get(key) for key in (
            "fact_id", "source_key", "source_identity", "fact_type", "activity_name", "explicit_id",
            "text", "status", "scheduled_start", "scheduled_end", "arrival_time",
            "responsible_party", "responsibility_text", "patient_action", "details",
        ) if fact.get(key) not in (None, "", [])} for fact in activity.get("facts", [])]
        return result

    details = []
    for kind in ("added", "updated", "removed"):
        for key in changes[kind]:
            activity = (before if kind == "removed" else after)[key]
            facts = activity.get("facts", [])
            delivered = [f for f in facts if f.get("source_key") in source_keys]
            if kind != "removed":
                facts = delivered
            evidence = [{"text": f.get("text"), "source_keys": list(dict.fromkeys([
                *([f["source_key"]] if f.get("source_key") else []), *f.get("source_keys", [])])),
                "quotes": f.get("evidence_quotes", [])} for f in facts]
            row = {"type": kind, "id": key, "title": activity.get("title", key),
                   "status": activity.get("status"), "evidence": evidence,
                   "source_keys": list(dict.fromkeys(k for e in evidence for k in e["source_keys"]))}
            if key in before:
                row["previous"] = snapshot(before[key])
            if key in after:
                row["current"] = snapshot(after[key])
            details.append(row)
    return changes, details


def _update_document(source: dict, mode: str = "incremental") -> dict:
    payload = source.get("sourcePayload", {})
    return {"key": source["key"], "mode": mode, "title": payload.get("title") or payload.get("documentType") or source["key"],
            "operation": source.get("operation"), "received_at": source.get("received_at"),
            "correction_reason": payload.get("correctionReason"),
            "change_reason": payload.get("correctionReason") or payload.get("changeReason") or payload.get("amendmentReason"),
            "event_source_key": payload.get("implementationEvidenceSourceId") or payload.get("completionSourceId") or source["key"],
            "completion_quote": payload.get("completionQuote"),
            "implementation_evidence": payload.get("implementationEvidence"),
            # These are verbatim source statements, not generated medical advice.
            "content": payload.get("content", "")}


def _needs_preparation_resegmentation(source: SourceEnvelope, facts: list[BoundFact],
                                      previous_cache_key: str | None,
                                      current_cache_key: str | None) -> bool:
    """Do not reuse a published whole-paragraph preparation under a new contract."""
    payload = source.sourcePayload
    preparation = payload.get("preparation")
    if source.sourcePayload.get("recordType") != "HospitalArrangement" or not isinstance(preparation, str) or not preparation:
        return False
    preparation_facts = [fact for fact in facts if fact.fact_type == "instruction"
                         and fact.text and fact.text in preparation]
    if not preparation_facts:
        return True
    if not previous_cache_key or not current_cache_key or previous_cache_key != current_cache_key:
        return True
    return any(fact.patient_use is None for fact in preparation_facts)


def _source_model_calls(metrics: list[dict]) -> int:
    """按实际来源请求次数汇总；复用缓存不再计费，兼容旧单请求记录。"""
    return sum(row.get("model_calls", int(row.get("mode") == "model"))
               for row in metrics if not row.get("cache_hit"))


def _source_model_usage(metrics: list[dict], field: str) -> int:
    return sum(row.get(field, 0) for row in metrics if _source_model_calls([row]) > 0)


def _stage_model_usage(metrics: list[dict], field: str) -> int:
    return sum(row.get(field, 0) for row in metrics
               if not row.get("cache_hit") and row.get("model_calls", 0) > 0)


def _processing_demo_context(processing: dict, result: dict) -> tuple[dict | None, dict | None, dict | None]:
    """由同一次读取的结果生成演示说明，与待审内容一起原子保存。"""
    if not processing.get("run_id"):
        return None, None, None
    index = processing["step_index"]
    complete = result.get("targets_complete") is True and result["status"] not in {"failed", "discarded"}
    position = index + 1 if complete else index
    context = {"kind": processing["mode"], "case_id": processing["case_id"],
               "run_id": processing["run_id"], "attempt_id": processing["attempt_id"],
               "next_delivery_index": position, "queue_version": processing["queue_version"],
               "queue_fingerprint": processing["queue_fingerprint"]}
    if processing.get("scenario_id"):
        context["scenario_id"] = processing["scenario_id"]
    progress = {"completed": position, "total": processing["total"],
                "complete": complete and position >= processing["total"]}
    error = None if complete else (result.get("error") or
        "Some source records could not be read. The confirmed patient information has been kept. Retry this update.")
    receipt = {"step": index + 1, "record_keys": processing["record_keys"],
               "source_count": len(processing["record_keys"]),
               "outcome": "review_required" if result["status"] == "reviewable" else
                          "no_visible_change" if result["status"] == "no_patient_change" else "read_failed",
               "error": error}
    return context, progress, receipt


class GeneratorService:
    def __init__(self, settings: Settings, store=None, extractor=None, wording=None):
        self.settings = settings
        self.store = store if store is not None else Store(settings.database, patient_updates_only=True)
        if store is None:
            # 主服务启动时修正旧规则写坏的已存结果通知（幂等，正确的不改）。
            self.store.repair_result_notification_bodies()
        self.extractor = extractor if extractor is not None else Extractor(settings, self.store)
        # Scripted/fake extractors stay offline. Real extraction (including an
        # old extraction cache) can add patient wording independently of facts.
        self.wording = wording if wording is not None else (
            PatientWording(settings, self.store) if isinstance(self.extractor, Extractor) else None)
        # The event-level adapter writes only into a pending proposal. It is
        # deliberately absent for scripted/offline extractors used by tests.
        self.event_wording = EventWording(settings, self.store) if (
            isinstance(self.extractor, Extractor) and self.wording is not None
        ) else None
        self._locks: dict[str, asyncio.Lock] = {}
        self.publication_reads = VerifiedPublicationReads()

    def lock(self, patient_id):
        return self._locks.setdefault(patient_id, asyncio.Lock())

    def pipeline_signature(self):
        catalog_hash = knowledge_signature()
        return sha256(canonical([self.settings.model, self.settings.api_base_url, PROMPT_VERSION, SCHEMA_VERSION,
            PREPARATION_VERSION, STRUCTURED_VERSION, PREPARATION_SEGMENTATION_VERSION, PREPARATION_REVIEW_VERSION,
            WORDING_VERSION, EVENT_WORDING_VERSION,
            EVENT_PROMPT_VERSION, LANGUAGE_VERSION, bool(self.wording), PRESENTATION_VERSION,
            instruction_applicability.VERSION, TEMPORAL_VERSION,
            REPORT_EVENT_VERSION, REPORT_ASSOCIATION_VERSION,
            getattr(projection, "PROJECTION_VERSION", "projection-1.0"),
            catalog_hash]).encode()).hexdigest()[:20]

    async def reset(self, patient_id):
        async with self.lock(patient_id):
            self.store.reset_patient(patient_id)

    async def ingest(self, request: IngestRequest, progress=None, review: bool = False,
                     *, processing_context: dict | None = None):
        async with self.lock(request.patient_id):
            started = time.perf_counter()
            patient_id = request.patient_id
            self.store.bind_patients(patient_id, request.patient_bindings)
            receipt = self.store.ingest(patient_id, request.delivery_id, request.received_at, request.records,
                mode=request.mode, history_completeness=request.history_completeness, preserve_view=True,
                processing_context=processing_context)
            processing = receipt["processing"]
            published_snapshot = self.store.published_snapshot(patient_id)
            published = published_snapshot["view"]
            published_wording = {fact.get("fact_id"): fact for fact in wording_facts(published or {})}
            # 待审内容不是患者已经确认的基线；失败与重试也不能把它当历史。
            previous = published
            revision = self.store.revision(patient_id)
            sources = self.store.current_sources(patient_id, include_inactive=True)
            history = self.store.source_history(patient_id)
            target_refs = {(ref["source_key"], tuple(ref["source_identity"]), ref["source_revision"])
                           for ref in processing.get("target_refs", [])}
            known_keys = {source.key for source in sources}
            # 一次历史导入中被后续修订替代的原版也必须实际读取；只有
            # 当前准入版本参与患者路径，不能把未读取的旧目标假称成功。
            for row in history:
                identity = row.get("identity") or {}
                token = (row["key"], tuple(identity.get(key) for key in
                         ("systemId", "sourcePatientId", "recordId")), row["revisionId"])
                if token in target_refs and row["key"] not in known_keys:
                    sources.append(SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row}))
                    known_keys.add(row["key"])
            baseline, historical_evidence = self.publication_reads.read(published, history,
                publication_ref=processing.get("baseline_publication"),
                history_loader=lambda: self.store.iter_published_evidence(patient_id, lazy=True),
                relation_facts=self.store.approved_relation_facts(patient_id, published))
            if published is not None and baseline.complete:
                # 第一次更正时，原预约仍在刚核验的基线里，还不是历史发布。
                # 保存其身份证据，不把原预约事实混回本次current选择。
                compact = published_identity_evidence({"view": published}, baseline)
                if compact is not None:
                    historical_evidence.append(compact)
            reusable = {}
            reusable_cache_keys = {}
            if baseline.complete:
                # 准确原版及其已批准事实是审核基线，不能因为知识、文案或
                # 页面版本变化，接收无关记录时悄悄用旧医疗缓存覆盖它。
                # 背景和表达需要重整时，分别走独立待审流程；新来源修订
                # 因完整来源身份不同，仍须正常读取。
                reusable_cache_keys = {(entry["source_ref"]["source_key"], entry["source_ref"]["source_revision"],
                    tuple(entry["source_ref"]["source_identity"])): entry.get("cache_key")
                    for entry in baseline.manifest.get("entries", []) if entry.get("source_ref")}
                for fact in baseline.facts:
                    reusable.setdefault((fact.source_key, fact.source_revision, tuple(fact.source_identity)), []).append(fact)
            receipt_modes = {}
            for attempt in self.store.deliveries(patient_id):
                for key in attempt["result"].get("accepted_keys", []):
                    receipt_modes.setdefault(key, attempt["request"].get("mode", "incremental"))
            received = {s["key"]: s["received_at"] for s in history}
            issues = self.store.current_issues(patient_id)
            metrics = []
            wording_metrics = []
            read_results = []
            required_preparation_refreshes = set()
            done = 0

            async def extract_one(source):
                nonlocal done
                source_ref = {"source_key": source.key, "source_identity": list(source.identity.token()),
                              "source_revision": source.revisionId}
                result = {"source_ref": source_ref, "attempt_id": processing["attempt_id"]}
                try:
                    # 正式撤回是结构化控制，不需要让模型猜，也不等于整份文书的取消。
                    if source.operation == "retract":
                        result.update(outcome="control", primary_outcome="control", facts=[])
                        return
                    known = reusable.get((source.key, source.revisionId, source.identity.token()))
                    known_key = (source.key, source.revisionId, source.identity.token())
                    if known:
                        cache_key_method = getattr(self.extractor, "cache_key", None)
                        current_cache_key = cache_key_method(source) if callable(cache_key_method) else None
                        if _needs_preparation_resegmentation(
                                source, known, reusable_cache_keys.get(known_key), current_cache_key):
                            required_preparation_refreshes.add(
                                (source.key, source.identity.token(), source.revisionId))
                            known = None
                    if known:
                        # 已经成功发布且符合当前提取合同的准确原版无需重读。
                        # 旧准备说明在新合同下只进入待审候选，不覆盖已发布内容。
                        result.update(outcome="facts", primary_outcome="facts", facts=deepcopy(known),
                            cache_key=reusable_cache_keys.get((source.key, source.revisionId, source.identity.token())),
                            fact_ids=[fact.fact_id for fact in known],
                            appointment_fact_ids=[fact.fact_id for fact in known if fact.fact_type == "appointment"],
                            relation_order_fact_ids=[fact.fact_id for fact in known if fact.fact_type == "order"],
                            fact_digests={fact.fact_id: fact_digest(fact) for fact in known}, reused_published=True)
                        metrics.append({"mode": "published_reuse", "cache_hit": True})
                        return
                    extraction, usage = await self.extractor.extract(source, patient_id)
                    metrics.append(usage)
                    cache_key = usage.get("cache_key")
                    if cache_key: self.store.save_extraction(patient_id, source.key, cache_key)
                    for warning in usage.get("scope_metadata_warnings", []):
                        fact_index = warning.get("fact_index")
                        fact = extraction.facts[fact_index] if isinstance(fact_index, int) and 0 <= fact_index < len(extraction.facts) else None
                        activity = fact.activity_name if fact else "this care step"
                        field = warning.get("field")
                        message = (f"The timing or stage for {activity} could not be verified. It will not be treated as a current patient task."
                                   if field == "instruction_scope" else
                                   f"The recorded handover or end point for {activity} could not be verified. It cannot close a related instruction.")
                        issues.append({"code": "scope_metadata_unverified", "source_key": source.key,
                                       "fact_index": fact_index, "message": message})
                    if self.wording is not None and extraction.facts:
                        try:
                            # 来源事实未变时，复用医护已经发布的表达，避免
                            # 接收下一条记录又退回旧临床措辞或无谓重复调用。
                            extraction = extraction.model_copy(deep=True)
                            for index, fact in enumerate(extraction.facts):
                                identity = fact.model_dump(exclude={
                                    "care_track_title", "concept_keys", "patient_title", "patient_text",
                                    "episode_id", "responsible_party", "responsibility_text", "patient_use",
                                    "instruction_scope", "scope_transition", "report_events", "report_events_verified",
                                })
                                token = canonical([source.identity.token(), source.revisionId, index, identity])
                                prior = published_wording.get("fact-" + sha256(token.encode()).hexdigest()[:20])
                                if prior:
                                    for field in DISPLAY_FIELDS:
                                        setattr(fact, field, prior.get(field, getattr(fact, field)))
                            extraction, wording_usage = await self.wording.enrich(extraction, source, patient_id)
                            wording_metrics.append(wording_usage)
                        except Exception as exc:
                            # Wording is optional: a failed rewrite must never
                            # erase the successfully extracted source facts.
                            wording_metrics.append({"status": "failed", "error_type": type(exc).__name__, "model_calls": 0})
                    from .fact_identity import bind_source_facts
                    from .judgment_check import apply_text_fallback
                    reviews = (usage.get("judgment") or {}).get("reviews")
                    # 两个模型对类别或否定意见不一时，文字退回来源原句；放在患者语言改写之后，免得被覆盖。
                    extraction = apply_text_fallback(extraction, reviews)
                    source_facts = bind_source_facts(extraction, source, received[source.key], reviews)
                    outcome = getattr(extraction, "outcome", "facts")
                    result.update(outcome=outcome, primary_outcome=outcome, facts=source_facts,
                                  fact_ids=[fact.fact_id for fact in source_facts], cache_key=cache_key,
                                  appointment_fact_ids=[fact.fact_id for fact in source_facts if fact.fact_type == "appointment"],
                                  relation_order_fact_ids=[fact.fact_id for fact in source_facts if fact.fact_type == "order"],
                                  fact_digests={fact.fact_id: fact_digest(fact) for fact in source_facts})
                    declaration = getattr(extraction, "no_relevant_facts", None)
                    if declaration is not None:
                        result["no_relevant_facts"] = declaration.model_dump(mode="json")
                except Exception as exc:
                    failed_usage = getattr(exc, "metrics", None)
                    if isinstance(exc, ExtractionError) and isinstance(failed_usage, dict):
                        # 分类或独立核对失败仍可能已经消耗多次请求，不能
                        # 因为没有可用来源事实就把它们当成零次调用。
                        metrics.append(deepcopy(failed_usage))
                    message = self.settings.redact(str(exc))[:700]
                    result.update(outcome="failed", primary_outcome="failed", facts=[],
                                  error_code=type(exc).__name__, error_message=message)
                    issues.append({"code": "extraction_failed", "source_key": source.key, "message": message})
                finally:
                    # 中断尚无读取结论，不能由finally伪造失败并吞掉取消；
                    # 保留耐久processing，让同一来源能够从中断恢复。
                    if result.get("outcome"):
                        read_results.append(result)
                        saved_result = {key: value for key, value in result.items() if key != "facts"}
                        if not self.store.record_processing_source_result(patient_id, receipt["delivery_attempt_id"],
                                processing["attempt_id"], source_result=saved_result):
                            raise RuntimeError("This processing attempt was replaced; its result was discarded.")
                        done += 1
                        if progress: progress(done, len(sources), "Reading current source records")

            await asyncio.gather(*(extract_one(source) for source in sources))
            selection = select_source_coverage(source_rows=history, read_results=read_results,
                baseline=baseline, processing=processing, source_revision=revision)
            required_preparation_refresh_failures = []
            if required_preparation_refreshes:
                failed_refreshes = [row for row in read_results
                    if (row["source_ref"]["source_key"], tuple(row["source_ref"]["source_identity"]),
                        row["source_ref"]["source_revision"]) in required_preparation_refreshes
                    and row.get("outcome", row.get("primary_outcome")) not in {"facts", "no_relevant_facts", "control"}]
                for row in failed_refreshes:
                    ref = row["source_ref"]
                    required_preparation_refresh_failures.append(ref)
                    selection.issues.append({"code": "preparation_resegmentation_required",
                        "source_key": ref["source_key"],
                        "message": "An older appointment preparation must be safely reclassified before a new review candidate can be created."})
                if failed_refreshes:
                    # Coverage normally retains a previously approved source
                    # when a non-target reread fails. A contract-migration read
                    # is different: retaining its old whole-paragraph patient
                    # action would create a misleading new candidate.
                    selection.disposition = "failed"
                    selection.manifest.update(disposition="failed",
                        required_preparation_refresh_failures=deepcopy(required_preparation_refresh_failures))
            report_metrics = [m["report_events"] for m in metrics if m.get("report_events")]
            if not baseline.complete or selection.disposition != "reviewable":
                processing_result = {"status": "failed" if not baseline.complete else selection.disposition,
                    "read_results": [{key: value for key, value in row.items() if key != "facts"} for row in read_results],
                    "manifest_digest": manifest_digest(selection.manifest),
                    "targets_complete": selection.targets_complete,
                    "failed_target_refs": selection.failed_target_refs,
                    "required_preparation_refresh_failures": required_preparation_refresh_failures,
                    "error": "The previously confirmed information could not be safely reconstructed." if not baseline.complete else None}
                if required_preparation_refresh_failures:
                    processing_result["error"] = (
                        "An older appointment preparation could not be safely reclassified. "
                        "The confirmed pathway is unchanged; retry this update before review.")
                _, _, demo_receipt = _processing_demo_context(processing, processing_result)
                if demo_receipt is not None:
                    demo_receipt["delivery_id"] = request.delivery_id
                    if receipt.get("no_op") and processing_result["status"] == "no_patient_change":
                        demo_receipt["outcome"] = "duplicate"
                committed = self.store.commit_processing_attempt(patient_id, receipt["delivery_attempt_id"],
                    processing["attempt_id"], expected_source_revision=revision,
                    expected_publication_token=processing.get("baseline_publication"),
                    proposed_view=None, processing_result=processing_result, demo_receipt=demo_receipt, review=review)
                return {**committed,
                    "metrics": {"seconds": round(time.perf_counter()-started, 4),
                                "model_calls": _source_model_calls(metrics) + sum(m.get("model_calls", 0) for m in wording_metrics + report_metrics),
                                "prompt_tokens": _source_model_usage(metrics, "prompt_tokens")
                                    + _stage_model_usage(wording_metrics + report_metrics, "prompt_tokens"),
                                "completion_tokens": _source_model_usage(metrics, "completion_tokens")
                                    + _stage_model_usage(wording_metrics + report_metrics, "completion_tokens")}}
            all_envelopes = [SourceEnvelope.model_validate({k: s[k] for k in SourceEnvelope.model_fields if k in s})
                             for s in selection.current_sources]
            as_of = selection.clinical_as_of
            knowledge_snapshot = load_published_knowledge_snapshot()
            view = build_pathway(patient_id, selection.facts, all_envelopes, as_of=as_of, version=revision,
                                 previous=previous, issues=issues, knowledge_snapshot=knowledge_snapshot,
                                 coverage=selection, historical_evidence=historical_evidence)
            event_candidate, event_wording_metrics = await build_patient_content_candidate(
                patient_id, selection.facts, all_envelopes, cutoff=as_of,
                publication_base=processing.get("baseline_publication"),
                source_manifest_digest=manifest_digest(selection.manifest),
                event_wording=self.event_wording,
                reference_sources=[SourceEnvelope.model_validate({k: row[k] for k in SourceEnvelope.model_fields if k in row})
                                   for row in history])
            # This is review material only. The patient response and published
            # snapshot remove it at their boundaries.
            view["patient_content_candidate"] = event_candidate
            retain_overrides(view, approved_overrides(published, self.store, patient_id))
            if previous and previous.get("demo_context"):
                view["demo_context"] = dict(previous["demo_context"])
            patient_state = next(p for p in self.store.list_patients() if p["patient_id"] == patient_id)
            view["source_state"] = {"current_keys": sorted(s["key"] for s in selection.current_sources),
                "received_keys": [s["key"] for s in history], "received_count": len(history),
                "history_completeness": patient_state["history_completeness"], "manifest": selection.manifest,
                "historical_appointment_facts": [fact.model_dump(mode="json") for fact in selection.historical_appointment_facts],
                "historical_relation_facts": [fact.model_dump(mode="json") for fact in selection.historical_relation_facts]}
            usage_summary = {"seconds": round(time.perf_counter()-started, 4), "sources": len(sources),
                "pipeline_signature": self.pipeline_signature(), "prompt_version": PROMPT_VERSION,
                "schema_version": SCHEMA_VERSION, "preparation_version": PREPARATION_VERSION,
                "presentation_version": PRESENTATION_VERSION,
                "report_event_version": REPORT_EVENT_VERSION,
                "report_association_version": REPORT_ASSOCIATION_VERSION,
                "projection_version": getattr(projection, "PROJECTION_VERSION", "projection-1.0"),
                "cache_hits": sum(bool(m.get("cache_hit")) for m in metrics),
                "model_calls": _source_model_calls(metrics) + sum(
                    m.get("model_calls", 0) for m in wording_metrics + report_metrics + event_wording_metrics),
                "prompt_tokens": _source_model_usage(metrics, "prompt_tokens")
                    + _stage_model_usage(wording_metrics + report_metrics + event_wording_metrics, "prompt_tokens"),
                "completion_tokens": _source_model_usage(metrics, "completion_tokens")
                    + _stage_model_usage(wording_metrics + report_metrics + event_wording_metrics, "completion_tokens"),
                "report_events": {"sources": len(report_metrics),
                    "cache_hits": sum(bool(m.get("cache_hit")) for m in report_metrics),
                    "model_calls": sum(m.get("model_calls", 0) for m in report_metrics),
                    "failed_sources": sum(m.get("status") in {"failed", "invalid_cache", "not_configured"} for m in report_metrics),
                    "rejected_events": sum(m.get("rejected_events", 0) for m in report_metrics)},
                "wording_version": WORDING_VERSION,
                "language_version": LANGUAGE_VERSION,
                "wording": {"sources": len(wording_metrics),
                    "cache_hits": sum(bool(m.get("cache_hit")) for m in wording_metrics),
                    "model_calls": sum(m.get("model_calls", 0) for m in wording_metrics),
                    "supplemented_fields": sum(m.get("supplemented_fields", 0) for m in wording_metrics),
                    "failed_sources": sum(m.get("status") in {"failed", "invalid_cache"} for m in wording_metrics)},
                "event_wording": {"events": len(event_wording_metrics),
                    "cache_hits": sum(bool(m.get("cache_hit")) for m in event_wording_metrics),
                    "model_calls": sum(m.get("model_calls", 0) for m in event_wording_metrics),
                    "prompt_tokens": _stage_model_usage(event_wording_metrics, "prompt_tokens"),
                    "completion_tokens": _stage_model_usage(event_wording_metrics, "completion_tokens"),
                    "failed_events": sum(m.get("status") in {"failed", "invalid_cache"} for m in event_wording_metrics),
                    "rejected_events": sum(m.get("status") == "rejected" for m in event_wording_metrics)},
                "failed_sources": sum(i["code"] == "extraction_failed" for i in issues)}
            view["generation"] = usage_summary
            accepted_keys = [ref["source_key"] for ref in selection.changed_source_refs]
            source_by_key = {source["key"]: source for source in history}
            changes, change_details = _update_details(previous, view, accepted_keys)
            documents = [_update_document(source_by_key[key], receipt_modes.get(key, request.mode)) for key in accepted_keys if key in source_by_key]
            patient_keys = accepted_keys
            patient_changes, patient_details = _update_details(published, view, patient_keys)
            view["last_update"] = {
                "delivery_id": request.delivery_id,
                "received_at": request.received_at,
                "mode": request.mode,
                "source_keys": accepted_keys,
                "documents": documents,
                "changes": changes,
                "change_details": change_details,
                "patient_delta": {
                    "baseline_version": (published or {}).get("version"),
                    "source_keys": patient_keys,
                    "documents": [_update_document(source_by_key[key], receipt_modes.get(key, request.mode)) for key in patient_keys],
                    "changes": patient_changes,
                    "change_details": patient_details,
                },
            }
            # Patient change messages need this delivery's metadata. Building
            # them before last_update silently omitted generic reschedules.
            add_care_steps(view, knowledge_snapshot)
            processing_result = {"status": "reviewable", "targets_complete": selection.targets_complete,
                "failed_target_refs": selection.failed_target_refs,
                "read_results": [{key: value for key, value in row.items() if key != "facts"} for row in read_results],
                "manifest_digest": manifest_digest(selection.manifest)}
            context, demo_progress, demo_receipt = _processing_demo_context(processing, processing_result)
            if context is not None:
                view["demo_context"] = context
                view["scenario_progress"] = demo_progress
                demo_receipt["delivery_id"] = request.delivery_id
            committed = self.store.commit_processing_attempt(patient_id, receipt["delivery_attempt_id"],
                processing["attempt_id"], expected_source_revision=revision,
                expected_publication_token=processing.get("baseline_publication"), proposed_view=view,
                processing_result=processing_result, demo_receipt=demo_receipt, review=review)
            return {**committed, "metrics": usage_summary}

    async def refresh_instruction_context(self, patient_id: str, progress=None):
        """只提出已批准说明的适用背景补充，保留当前患者页和演示进度。"""
        from .scope_review import refresh_instruction_context
        async with self.lock(patient_id):
            return await refresh_instruction_context(self, patient_id, progress)

    async def refresh_patient_wording(self, patient_id: str, progress=None):
        """只重整已经发布的事实；新的患者表达仍须走正常审核。"""
        async with self.lock(patient_id):
            if self.store.pending_proposal(patient_id):
                raise ValueError("Review the waiting update before simplifying existing patient wording.")
            published_snapshot = self.store.published_snapshot(patient_id)
            published = published_snapshot["view"]
            if not published:
                raise ValueError("Publish a pathway before simplifying its patient wording.")
            revision = self.store.revision(patient_id)
            if revision != published.get("version"):
                raise ValueError("Review the newly received records first. The published care plan has been kept unchanged.")
            if self.wording is None:
                raise ValueError("Patient wording is not configured. The published pathway is unchanged.")
            view = deepcopy(published)
            view.setdefault("source_state", {})["publication_base"] = published_snapshot["publication_ref"]
            overrides = approved_overrides(published, self.store, patient_id)
            retain_overrides(view, overrides)
            unique = {}
            for raw in wording_facts(view):
                fact_id = raw.get("fact_id")
                if not fact_id:
                    continue
                previous = unique.get(fact_id)
                if previous and {k: v for k, v in previous.items() if k not in DISPLAY_FIELDS} != {
                        k: v for k, v in raw.items() if k not in DISPLAY_FIELDS}:
                    raise ValueError("Two saved facts share an identity but differ. Patient wording was not changed.")
                unique[fact_id] = raw
            sources = {row["key"]: row for row in self.store.source_history(patient_id)}
            groups = {}
            for fact_id, raw in unique.items():
                source = sources.get(raw.get("source_key"))
                if (source is None or source.get("revisionId") != raw.get("source_revision")
                        or tuple((source.get("identity") or {}).get(key) for key in
                                 ("systemId", "sourcePatientId", "recordId")) != tuple(raw.get("source_identity") or ())):
                    raise ValueError("The exact original record for this wording could not be found. The published pathway is unchanged.")
                groups.setdefault(raw["source_key"], []).append((fact_id, raw))
            replacements, metrics = {}, []
            done = 0

            async def rewrite(source_key, rows):
                nonlocal done
                envelope = SourceEnvelope.model_validate({k: v for k, v in sources[source_key].items()
                                                         if k in SourceEnvelope.model_fields})
                extraction = Extraction(document_kind="published_facts", title="Published care facts",
                    facts=[Fact.model_validate({k: v for k, v in raw.items() if k in Fact.model_fields})
                           for _, raw in rows])
                try:
                    enriched, usage = await self.wording.enrich(extraction, envelope, patient_id)
                    metrics.append(usage)
                    # 只接受同一批、同一顺序事实的表达字段；不接纳模型层以外的结构变化。
                    if len(enriched.facts) != len(rows):
                        raise ValueError("The wording result changed the fact count.")
                    local_replacements = {}
                    for (fact_id, raw), old, fact in zip(rows, extraction.facts, enriched.facts):
                        if old.model_dump(exclude=set(DISPLAY_FIELDS)) != fact.model_dump(exclude=set(DISPLAY_FIELDS)):
                            raise ValueError("The wording result changed a clinical fact.")
                        values = {field: getattr(fact, field) for field in DISPLAY_FIELDS}
                        if any(raw.get(field) != value for field, value in values.items()):
                            local_replacements[fact_id] = values
                    replacements.update(local_replacements)
                except Exception as exc:
                    metrics.append({"status": "failed", "error_type": type(exc).__name__, "model_calls": 0})
                finally:
                    done += 1
                    if progress:
                        progress(done, len(groups), "Making existing patient wording easier to read")

            await asyncio.gather(*(rewrite(key, rows) for key, rows in groups.items()))
            if not replacements:
                return {"patient_id": patient_id, "status": "unchanged", "metrics": metrics,
                        "message": "No clearer wording was ready to publish. The existing pathway is unchanged."}
            apply_fact_wording(view, replacements)
            retain_overrides(view, overrides)
            review_id = str(uuid4())
            view["wording_review"] = {"id": review_id, "version": WORDING_VERSION,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "changed_fact_ids": sorted(replacements),
                "remaining_fact_count": sum(row.get("remaining_fact_count", 0) for row in metrics),
                "failed_sources": sum(row.get("status") in {"failed", "invalid_cache", "not_configured"} for row in metrics)}
            add_care_steps(view, load_published_knowledge_snapshot())
            proposal_id = self.store.save_proposal(patient_id, revision, view)
            return {"patient_id": patient_id, "status": "pending", "metrics": metrics,
                    "proposal": {"proposal_id": proposal_id, "source_revision": revision, "status": "pending"},
                    "message": "Clearer patient wording is ready to review. No new clinical records were received."}

    async def close(self):
        if self.event_wording is not None:
            await self.event_wording.close()
        if self.wording is not None:
            await self.wording.close()
        await self.extractor.close()
        self.store.close()
