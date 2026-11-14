from __future__ import annotations

import asyncio
from hashlib import sha256
import time
from datetime import datetime

from .config import Settings
from . import instruction_applicability
from .extraction import Extractor, canonical, PROMPT_VERSION, SCHEMA_VERSION, PREPARATION_VERSION, STRUCTURED_VERSION
from . import projection
from .models import BoundFact, IngestRequest, SourceEnvelope
from .projection import build_pathway
from .store import Store
from .presentation import add_care_steps, PRESENTATION_VERSION
from .knowledge_publication import load_published_knowledge_snapshot
from .knowledge_matching import knowledge_signature
from .wording import PatientWording, PROMPT_VERSION as WORDING_VERSION
from .temporal_instructions import VERSION as TEMPORAL_VERSION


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
            "change_reason": payload.get("correctionReason") or payload.get("changeReason"),
            "event_source_key": payload.get("implementationEvidenceSourceId") or payload.get("completionSourceId") or source["key"],
            "completion_quote": payload.get("completionQuote"),
            "implementation_evidence": payload.get("implementationEvidence"),
            # These are verbatim source statements, not generated medical advice.
            "content": payload.get("content", "")}


class GeneratorService:
    def __init__(self, settings: Settings, store=None, extractor=None, wording=None):
        self.settings = settings
        self.store = store if store is not None else Store(settings.database)
        self.extractor = extractor if extractor is not None else Extractor(settings, self.store)
        # Scripted/fake extractors stay offline. Real extraction (including an
        # old extraction cache) can add patient wording independently of facts.
        self.wording = wording if wording is not None else (
            PatientWording(settings, self.store) if isinstance(self.extractor, Extractor) else None)
        self._locks: dict[str, asyncio.Lock] = {}

    def lock(self, patient_id):
        return self._locks.setdefault(patient_id, asyncio.Lock())

    def pipeline_signature(self):
        catalog_hash = knowledge_signature()
        return sha256(canonical([self.settings.model, self.settings.api_base_url, PROMPT_VERSION, SCHEMA_VERSION,
            PREPARATION_VERSION, STRUCTURED_VERSION, WORDING_VERSION, bool(self.wording), PRESENTATION_VERSION,
            instruction_applicability.VERSION, TEMPORAL_VERSION,
            getattr(projection, "PROJECTION_VERSION", "projection-1.0"),
            catalog_hash]).encode()).hexdigest()[:20]

    async def reset(self, patient_id):
        async with self.lock(patient_id):
            self.store.reset_patient(patient_id)

    async def ingest(self, request: IngestRequest, progress=None, review: bool = False):
        async with self.lock(request.patient_id):
            started = time.perf_counter()
            patient_id = request.patient_id
            self.store.bind_patients(patient_id, request.patient_bindings)
            pending = self.store.pending_proposal(patient_id) if review else None
            published = self.store.published_view(patient_id)
            previous = (pending or {}).get("view") if pending else (published or self.store.last_view(patient_id))
            receipt = self.store.ingest(patient_id, request.delivery_id, request.received_at, request.records,
                mode=request.mode, history_completeness=request.history_completeness, preserve_view=review)
            existing = self.store.latest_view(patient_id) or ((self.store.pending_proposal(patient_id) or {}).get("view") if review else None)
            if receipt["no_op"] and existing and existing.get("generation", {}).get("pipeline_signature") == self.pipeline_signature() and not any(i["code"] == "extraction_failed" for i in existing["issues"]):
                response = {"receipt": receipt, "pathway": existing, "metrics": {"seconds": round(time.perf_counter()-started, 4), "model_calls": 0, "no_op": True}}
                if review and pending:
                    response["proposal"] = {"proposal_id": pending["proposal_id"], "source_revision": pending["source_revision"], "status": "pending"}
                return response
            revision = self.store.revision(patient_id)
            sources = self.store.current_sources(patient_id)
            history = self.store.source_history(patient_id)
            receipt_modes = {}
            for attempt in self.store.deliveries(patient_id):
                for key in attempt["result"].get("accepted_keys", []):
                    receipt_modes.setdefault(key, attempt["request"].get("mode", "incremental"))
            received = {s["key"]: s["received_at"] for s in history}
            issues = self.store.current_issues(patient_id)
            metrics = []
            wording_metrics = []
            facts = []
            done = 0

            async def extract_one(source):
                nonlocal done
                try:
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
                    if self.wording is not None:
                        try:
                            extraction, wording_usage = await self.wording.enrich(extraction, source, patient_id)
                            wording_metrics.append(wording_usage)
                        except Exception as exc:
                            # Wording is optional: a failed rewrite must never
                            # erase the successfully extracted source facts.
                            wording_metrics.append({"status": "failed", "error_type": type(exc).__name__, "model_calls": 0})
                    for index, fact in enumerate(extraction.facts):
                        # Display/terminology enrichment must not rename the
                        # underlying source fact or invalidate its old links.
                        clinical_identity = fact.model_dump(exclude={
                            "care_track_title", "concept_keys", "patient_title", "patient_text",
                            "episode_id", "responsible_party", "responsibility_text",
                            "instruction_scope", "scope_transition",
                        })
                        token = canonical([source.identity.token(), source.revisionId, index, clinical_identity])
                        facts.append(BoundFact(**fact.model_dump(), fact_id="fact-"+sha256(token.encode()).hexdigest()[:20],
                            source_key=source.key, source_revision=source.revisionId, source_identity=source.identity.token(),
                            organization_id=source.organizationId, author_role=source.authorRole,
                            authored_at=source.authoredAt, clinical_time=source.clinicalTime,
                            received_at=received[source.key], encounter_id=source.sourcePayload.get("encounterId"), source_links=source.links))
                except Exception as exc:
                    # Other current sources survive. Superseded/withdrawn facts never
                    # return merely because extraction of the replacement failed.
                    issues.append({"code": "extraction_failed", "source_key": source.key, "message": self.settings.redact(str(exc))[:700]})
                finally:
                    done += 1
                    if progress: progress(done, len(sources), "Reading current source records")

            await asyncio.gather(*(extract_one(source) for source in sources))
            all_envelopes = [SourceEnvelope.model_validate({k: s[k] for k in SourceEnvelope.model_fields if k in s}) for s in history]
            times = [request.received_at, *received.values()]
            if previous and previous.get("as_of"): times.append(previous["as_of"])
            as_of = max(times, key=lambda value: datetime.fromisoformat(value.replace("Z", "+00:00")))
            knowledge_snapshot = load_published_knowledge_snapshot()
            view = build_pathway(patient_id, facts, all_envelopes, as_of=as_of, version=revision,
                                 previous=previous, issues=issues, knowledge_snapshot=knowledge_snapshot)
            if previous and previous.get("demo_context"):
                view["demo_context"] = dict(previous["demo_context"])
            patient_state = next(p for p in self.store.list_patients() if p["patient_id"] == patient_id)
            view["source_state"] = {"current_keys": sorted(s.key for s in sources), "received_keys": [s["key"] for s in history], "received_count": len(history),
                "history_completeness": patient_state["history_completeness"]}
            usage_summary = {"seconds": round(time.perf_counter()-started, 4), "sources": len(sources),
                "pipeline_signature": self.pipeline_signature(), "prompt_version": PROMPT_VERSION,
                "schema_version": SCHEMA_VERSION, "preparation_version": PREPARATION_VERSION,
                "presentation_version": PRESENTATION_VERSION,
                "projection_version": getattr(projection, "PROJECTION_VERSION", "projection-1.0"),
                "cache_hits": sum(bool(m.get("cache_hit")) for m in metrics),
                "model_calls": sum(m.get("mode") == "model" and not m.get("cache_hit") for m in metrics) + sum(m.get("model_calls", 0) for m in wording_metrics),
                "prompt_tokens": sum(m.get("prompt_tokens", 0) for m in metrics + wording_metrics),
                "completion_tokens": sum(m.get("completion_tokens", 0) for m in metrics + wording_metrics),
                "wording_version": WORDING_VERSION,
                "wording": {"sources": len(wording_metrics),
                    "cache_hits": sum(bool(m.get("cache_hit")) for m in wording_metrics),
                    "model_calls": sum(m.get("model_calls", 0) for m in wording_metrics),
                    "supplemented_fields": sum(m.get("supplemented_fields", 0) for m in wording_metrics),
                    "failed_sources": sum(m.get("status") in {"failed", "invalid_cache"} for m in wording_metrics)},
                "failed_sources": sum(i["code"] == "extraction_failed" for i in issues)}
            view["generation"] = usage_summary
            accepted_keys = list(receipt.get("accepted_keys", []))
            source_by_key = {source["key"]: source for source in history}
            changes, change_details = _update_details(previous, view, accepted_keys)
            documents = [_update_document(source_by_key[key], receipt_modes.get(key, request.mode)) for key in accepted_keys if key in source_by_key]
            published_state = (published or {}).get("source_state", {})
            if "received_keys" in published_state:
                published_keys = set(published_state["received_keys"])
            else:
                # Older published snapshots record the count but not the keys.
                # Store history is in stable receipt/insertion order.
                published_keys = {s["key"] for s in history[:published_state.get("received_count", 0)]}
            patient_keys = [s["key"] for s in history if s["key"] not in published_keys]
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
            if review:
                proposal_id = self.store.save_proposal(patient_id, revision, view)
                return {"receipt": receipt, "pathway": view, "proposal": {"proposal_id": proposal_id, "source_revision": revision, "status": "pending"}, "metrics": usage_summary}
            if not self.store.save_view(patient_id, revision, view):
                raise RuntimeError("Source records changed before publication; this generated version was discarded.")
            return {"receipt": receipt, "pathway": view, "metrics": usage_summary}

    async def close(self):
        if self.wording is not None:
            await self.wording.close()
        await self.extractor.close()
        self.store.close()
