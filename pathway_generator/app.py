from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .cases import load_cases, _check_boundary
from .config import Settings
from .models import IngestRequest, SourceEnvelope
from .service import GeneratorService
from .projection import build_pathway, source_document_metadata
from .report_association import retained_report_versions
from .presentation import add_care_steps, PRESENTATION_VERSION
from .contacts import published_contact_routes, published_urgent_contacts, validate_contact_request
from .patient_explanations import load_patient_explanations, patient_explanations_version
from .importing import RecordImport, IMPORT_ID, load_record_trials, prepare_import
from .knowledge_admin import DraftStore, create_knowledge_admin_router
from .knowledge_media import create_knowledge_media_router
from .knowledge_publication import load_published_knowledge_snapshot
from .knowledge_matching import legacy_knowledge_context, rematch_legacy_knowledge


class DemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    patient_id: str | None = None
    reset: bool = False
    scenario_id: str | None = None


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_id: str
    note: str | None = None
    reviewer: str = "demo_clinician"


class ReviewEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_id: str
    activity_id: str
    field: str
    value: str
    note: str | None = None
    reviewer: str = "demo_clinician"


class ContactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    route_id: str = Field(min_length=1, max_length=80)
    activity_id: str | None = Field(default=None, max_length=120)
    message: str = Field(default="", max_length=1000)


def create_app(settings: Settings | None = None, service: GeneratorService | None = None, *, case_catalog: dict | None = None, record_trial_catalog: dict | None = None, knowledge_store: DraftStore | None = None):
    settings = settings or Settings.load()
    service = service or GeneratorService(settings)
    cases = case_catalog if case_catalog is not None else load_cases()
    record_trials = record_trial_catalog if record_trial_catalog is not None else load_record_trials()
    jobs, busy, tasks = {}, set(), set()

    @asynccontextmanager
    async def lifespan(app):
        yield
        for task in list(tasks): task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await service.close()

    app = FastAPI(title="Patient pathway generator", version="0.1.0", lifespan=lifespan)
    app.state.service = service
    knowledge_drafts = knowledge_store or DraftStore()
    app.state.knowledge_drafts = knowledge_drafts
    app.include_router(create_knowledge_admin_router(knowledge_drafts, service.store), prefix="/api/knowledge/admin")
    app.include_router(create_knowledge_media_router(), prefix="/api/knowledge/admin")

    def case_or_404(case_id):
        if case_id not in cases: raise HTTPException(404, "Unknown case")
        return cases[case_id]

    def record_trial_or_404(trial_id):
        if trial_id not in record_trials:
            raise HTTPException(404, "Unknown record example")
        return record_trials[trial_id]

    def require_review_finished(patient_id):
        if service.store.pending_proposal(patient_id):
            raise HTTPException(409, "Publish or reject the current update before receiving another record.")

    def record_patient_name(patient_id):
        case = next((item for item in cases.values() if item.patient_id == patient_id), None)
        if case:
            return case.name
        trial = next((item for item in record_trials.values() if item.patient_id == patient_id), None)
        if trial:
            return trial.name
        current = ((service.store.pending_proposal(patient_id) or {}).get("view")
                   or service.store.published_view(patient_id) or service.store.last_view(patient_id) or {})
        return (current.get("patient_name") or "Imported care record") if IMPORT_ID.fullmatch(patient_id) else patient_id

    def keep_record_context(result, name, context):
        pathway = (result or {}).get("pathway")
        if pathway:
            pathway["patient_name"] = name
            pathway["record_context"] = context
            proposal_id = result.get("proposal", {}).get("proposal_id")
            if proposal_id:
                service.store.update_proposal_view(pathway["patient_id"], proposal_id, pathway)
        return result

    def published_source_keys(view):
        keys = set()

        def visit(value):
            if isinstance(value, dict):
                for name, item in value.items():
                    if name in {"source_key", "sourceKey"} and isinstance(item, str):
                        keys.add(item)
                    elif name in {"source_keys", "sourceKeys", "current_keys"}:
                        if isinstance(item, str): keys.add(item)
                        elif isinstance(item, list): keys.update(key for key in item if isinstance(key, str))
                    elif name == "source_operations" and isinstance(item, dict):
                        keys.update(item)
                    visit(item)
            elif isinstance(value, list):
                for item in value: visit(item)

        visit(view or {})
        return keys

    def require_baseline_context(patient_id):
        saved = service.store.last_view(patient_id) or {}
        if saved.get("demo_context", {}).get("kind") == "scenario":
            raise ValueError("This change scenario is a separate care story. Reset this patient before continuing or importing the baseline story.")

    def start_job(patient_id, operation):
        if patient_id in busy: raise HTTPException(409, "This patient already has a generation task running.")
        job_id = str(uuid4())
        job = {"job_id": job_id, "patient_id": patient_id, "status": "queued", "progress": {"completed": 0, "total": 1, "message": "Waiting to start"},
            "created_at": datetime.now(timezone.utc).isoformat()}
        jobs[job_id] = job
        busy.add(patient_id)

        def progress(completed, total, message):
            job["progress"] = {"completed": completed, "total": total, "message": message}

        async def run():
            job["status"] = "running"
            try:
                result = await operation(progress)
                job.update(status="completed", result=result)
                partial = any(i.get("code") == "extraction_failed" for i in (result or {}).get("pathway", {}).get("issues", []))
                progress(1, 1, "Some records could not be read; retry to complete the proposed update" if partial else "The proposed pathway is ready for review")
            except asyncio.CancelledError:
                job.update(status="failed", error="Server stopped before generation finished. Submit the delivery again to reuse completed extractions.")
                raise
            except Exception as exc:
                job.update(status="failed", error=settings.redact(str(exc))[:900])
            finally:
                busy.discard(patient_id)
                job["finished_at"] = datetime.now(timezone.utc).isoformat()

        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        # Keep recent job results bounded; patient views and source histories are persistent.
        finished = [key for key, value in jobs.items() if value["status"] in {"completed", "failed"}]
        for old in finished[:-100]: jobs.pop(old, None)
        return {"job_id": job_id, "patient_id": patient_id, "status": "queued"}

    @app.get("/api/health")
    def health():
        return {"configured": bool(settings.api_key and settings.api_base_url), "model": settings.model, "status": "ok"}

    @app.get("/api/cases")
    def case_list(): return {"cases": [case.metadata() for case in cases.values()]}

    @app.get("/api/record-trials")
    def record_trial_list():
        return {"trials": [dict(trial.metadata(source["key"] for source in service.store.source_history(trial.patient_id)),
            review_pending=service.store.publication_state(trial.patient_id)["review_pending"])
            for trial in record_trials.values()]}

    @app.post("/api/record-trials/{trial_id}/advance", status_code=202)
    async def advance_record_trial(trial_id: str):
        trial = record_trial_or_404(trial_id)
        require_review_finished(trial.patient_id)
        async def run(progress):
            received = {source["key"] for source in service.store.source_history(trial.patient_id)}
            current = service.store.published_view(trial.patient_id) or service.store.last_view(trial.patient_id) or {}
            failed = {issue.get("source_key") for issue in current.get("issues", []) if issue.get("code") == "extraction_failed"}
            index = next((index for index, source in enumerate(trial.records) if source.key in failed), None)
            if index is None:
                index = next((index for index, source in enumerate(trial.records) if source.key not in received), None)
            if index is None:
                return {"message": "All records in this example have arrived.", "pathway": current}
            result = await service.ingest(trial.request([index]), progress, review=True)
            return keep_record_context(result, trial.name, {"kind": "record_trial", "trial_id": trial.id,
                "completed": len(received | {trial.records[index].key}), "total": len(trial.records)})
        return start_job(trial.patient_id, run)

    @app.post("/api/record-trials/{trial_id}/import", status_code=202)
    async def import_record_trial(trial_id: str):
        trial = record_trial_or_404(trial_id)
        require_review_finished(trial.patient_id)
        async def run(progress):
            result = await service.ingest(trial.request(list(range(len(trial.records))), historical=True), progress, review=True)
            return keep_record_context(result, trial.name, {"kind": "record_trial", "trial_id": trial.id,
                "completed": len(trial.records), "total": len(trial.records)})
        return start_job(trial.patient_id, run)

    @app.post("/api/record-trials/{trial_id}/reset")
    async def reset_record_trial(trial_id: str):
        trial = record_trial_or_404(trial_id)
        if trial.patient_id in busy:
            raise HTTPException(409, "Wait for this record's current task to finish.")
        await service.reset(trial.patient_id)
        return {"patient_id": trial.patient_id, "status": "empty"}

    @app.get("/api/record-trials/{trial_id}/source-file")
    def record_trial_source_file(trial_id: str):
        trial = record_trial_or_404(trial_id)
        return JSONResponse({"records": [source.model_dump(mode="json") for source in trial.records]},
            headers={"Content-Disposition": f'attachment; filename="{trial.id}-source-records.json"'})

    @app.get("/api/record-imports")
    def record_import_list():
        return {"imports": [dict(patient, name=record_patient_name(patient["patient_id"]),
            review_pending=service.store.publication_state(patient["patient_id"])["review_pending"],
            patient_url="/patient/" + patient["patient_id"])
            for patient in service.store.list_patients() if IMPORT_ID.fullmatch(patient["patient_id"])]}

    @app.post("/api/record-import", status_code=202)
    async def import_source_records(body: RecordImport):
        patient_id = body.patient_id or "import-" + uuid4().hex
        if not IMPORT_ID.fullmatch(patient_id):
            raise HTTPException(422, "Create a separate imported record; existing demo patients cannot receive these files.")
        if body.patient_id and not any(patient["patient_id"] == patient_id for patient in service.store.list_patients()):
            raise HTTPException(404, "This imported record was not found. Create a new record instead.")
        require_review_finished(patient_id)
        name = (body.patient_name or (record_patient_name(patient_id) if body.patient_id else "Imported care record")).strip()
        if not name:
            name = "Imported care record"
        try:
            request = prepare_import(body, patient_id, previous_sources=service.store.source_history(patient_id))
        except (ValueError, TypeError, RecursionError) as exc:
            raise HTTPException(422, str(exc)) from None
        async def run(progress):
            result = await service.ingest(request, progress, review=True)
            return keep_record_context(result, name, {"kind": "record_import", "filename": (body.filename or "").replace("\\", "/").rsplit("/", 1)[-1] or None})
        return start_job(patient_id, run)

    @app.post("/api/record-imports/{patient_id}/reset")
    async def reset_imported_record(patient_id: str):
        if not IMPORT_ID.fullmatch(patient_id):
            raise HTTPException(422, "Only an imported record can be reset here.")
        if patient_id in busy:
            raise HTTPException(409, "Wait for this record's current task to finish.")
        await service.reset(patient_id)
        return {"patient_id": patient_id, "status": "empty"}

    @app.get("/api/patient-explanations")
    def patient_explanations(snapshot_id: str | None = None):
        try:
            return load_patient_explanations(snapshot_store=knowledge_drafts.snapshots, snapshot_id=snapshot_id)
        except KeyError:
            raise HTTPException(404, "The requested knowledge version is no longer available.") from None
        except (OSError, ValueError, TypeError):
            raise HTTPException(503, "Patient explanations are temporarily unavailable.") from None

    @app.get("/api/patients")
    def patients():
        return {"patients": [dict(p, name=record_patient_name(p["patient_id"]), review_pending=service.store.publication_state(p["patient_id"])["review_pending"]) for p in service.store.list_patients()]}

    @app.get("/api/patients/{patient_id}/pathway-status")
    def pathway_status(patient_id: str):
        state = service.store.publication_state(patient_id)
        pending = state["review_pending"]
        knowledge_snapshot = load_published_knowledge_snapshot(knowledge_drafts.snapshots)
        return {"patient_id": patient_id, "version": state["version"],
                "status": "ready" if state["has_published_view"] else "updating" if patient_id in busy else "awaiting_review" if pending else "empty",
                "review_pending": pending, "update_status": "under_review" if pending else "current",
                "presentation_version": PRESENTATION_VERSION,
                "patient_explanations_version": patient_explanations_version(knowledge_drafts.snapshots),
                "knowledge_version": knowledge_snapshot["snapshot_id"]}

    @app.get("/api/patients/{patient_id}/pathway")
    def pathway(patient_id: str, audience: Literal["patient", "clinician"] | None = None):
        view = service.store.published_view(patient_id)
        if view is None:
            pending = service.store.publication_state(patient_id)["review_pending"]
            status = "updating" if patient_id in busy else "awaiting_review" if pending else "empty"
            return {"status": status, "patient_id": patient_id,
                "version": None, "tracks": [], "next_actions": [], "issues": [],
                "patient_summary": None, "review_pending": bool(pending), "update_status": "under_review" if pending else None}
        # Knowledge changes update derived explanations on read. The saved
        # clinical projection and its review/version history remain untouched.
        knowledge_snapshot = load_published_knowledge_snapshot(knowledge_drafts.snapshots)
        knowledge_changed = (view.get("summary", {}).get("knowledge_snapshot_id")
                             != knowledge_snapshot["snapshot_id"])
        if knowledge_changed:
            context = legacy_knowledge_context(view)
            for track in view.get("tracks", []):
                for activity in track.get("activities", []):
                    activity["knowledge"] = rematch_legacy_knowledge(activity, context, knowledge_snapshot)
        # Existing saved views can outlive a presentation-rule update. Refresh
        # derived patient groupings when either their contract or knowledge
        # snapshot changes, without changing the stored medical history.
        published_facts = [fact for track in view.get("tracks", [])
                           for activity in track.get("activities", [])
                           for fact in activity.get("facts", [])
                           if not fact.get("is_historical") and fact.get("source_key")]
        published_keys = {fact["source_key"] for fact in published_facts}
        prior_report_facts = [fact for entry in view.get("report_history", []) for fact in entry.get("facts", [])]
        for track in view.get("tracks", []):
            for activity in track.get("activities", []):
                prior_report_facts.extend(fact for item in activity.get("history", [])
                    for fact in item.get("activity", {}).get("facts", [])
                    if fact.get("fact_type") == "result" and fact.get("source_identity"))
        update = view.get("last_update") or {}
        for change in update.get("patient_delta", update).get("change_details", []):
            prior_report_facts.extend(fact for fact in (change.get("previous") or {}).get("facts", [])
                if fact.get("fact_type") == "result" and fact.get("source_identity"))
        metadata_facts = [*published_facts, *prior_report_facts]
        metadata_keys = {fact["source_key"] for fact in metadata_facts if fact.get("source_key")}
        saved_documents = view.get("source_documents") or {}
        missing_documents = metadata_keys.difference(saved_documents)
        if (view.get("summary", {}).get("presentation_version") != PRESENTATION_VERSION
                or knowledge_changed or missing_documents):
            # Recover only the exact sources represented by published facts.
            # Current heads may contain a correction still awaiting review.
            history = service.store.source_history(patient_id)
            metadata_sources = []
            for source in history:
                if source["key"] not in missing_documents:
                    continue
                envelope = SourceEnvelope.model_validate({key: value for key, value in source.items()
                    if key in SourceEnvelope.model_fields})
                matching_facts = [fact for fact in metadata_facts if fact.get("source_key") == envelope.key]
                if any((fact.get("source_revision") and fact["source_revision"] != envelope.revisionId)
                       or (fact.get("source_identity") and tuple(fact["source_identity"]) != envelope.identity.token())
                       for fact in matching_facts):
                    continue
                metadata_sources.append(envelope)
            view["source_documents"] = {**saved_documents,
                **source_document_metadata(metadata_sources, missing_documents)}
            view["report_history"] = retained_report_versions(view)
            for entry in view["report_history"]:
                for key in entry.get("source_keys", []):
                    metadata = view["source_documents"].get(key)
                    if (metadata and metadata.get("source_identity") == entry.get("identity")
                            and (not entry.get("revision") or metadata.get("source_revision") == entry["revision"])):
                        entry.setdefault("source_documents", {})[key] = {
                            **metadata, **entry.get("source_documents", {}).get(key, {})}
                        if not entry.get("revision"):
                            entry["revision"] = metadata.get("source_revision")
            view["report_history"] = retained_report_versions(view)
            operations = {source["key"]: source["operation"] for source in history if source["key"] in published_keys}
            for track in view.get("tracks", []):
                for activity in track.get("activities", []):
                    activity["source_operations"] = {
                        key: operations[key]
                        for key in activity.get("source_keys", [])
                        if key in operations
                    }
            view = add_care_steps(view, knowledge_snapshot)
            view.setdefault("summary", {})["knowledge_snapshot_id"] = knowledge_snapshot["snapshot_id"]
        view["status"] = "partial" if any(i["code"] == "extraction_failed" for i in view["issues"]) else "ready"
        if patient_id in {trial.patient_id for trial in record_trials.values()} or IMPORT_ID.fullmatch(patient_id):
            view["patient_name"] = record_patient_name(patient_id)
        view["review_pending"] = service.store.publication_state(patient_id)["review_pending"]
        view["update_status"] = "under_review" if view["review_pending"] else "current"
        case = next((c for c in cases.values() if c.patient_id == patient_id), None)
        if case:
            keys = {s["key"] for s in service.store.source_history(patient_id)}
            view["delivery_progress"] = {"completed": sum(set(d["recordKeys"]).issubset(keys) for d in case.baseline), "total": len(case.baseline)}
        if audience == "patient":
            # Audit snapshots remain in storage and in the clinician response.
            # Patient details keep current facts, sources, reports and steps.
            for track in view.get("tracks", []):
                for activity in track.get("activities", []):
                    activity.pop("history", None)
                    activity.pop("identity_aliases", None)
            view.get("last_update", {}).pop("change_details", None)
            view.pop("generation", None)
            return JSONResponse(view)
        return view

    @app.get("/api/patients/{patient_id}/sources")
    def sources(patient_id: str): return {"sources": service.store.source_history(patient_id)}

    @app.get("/api/patients/{patient_id}/published-sources")
    def published_sources(patient_id: str):
        view = service.store.published_view(patient_id)
        keys = published_source_keys(view)
        return {"sources": [source for source in service.store.source_history(patient_id) if source["key"] in keys]}

    @app.get("/api/patients/{patient_id}/contacts")
    def patient_contacts(patient_id: str):
        view = service.store.published_view(patient_id)
        sources = service.store.source_history(patient_id)
        return {
            "routes": published_contact_routes(view, sources),
            "urgent_contacts": published_urgent_contacts(view, sources),
            "requests": service.store.contact_requests(patient_id),
        }

    @app.post("/api/patients/{patient_id}/contacts")
    def request_patient_contact(patient_id: str, body: ContactRequest):
        try:
            route = validate_contact_request(service.store.published_view(patient_id), service.store.source_history(patient_id), body.route_id, body.activity_id)
            return service.store.create_contact_request(patient_id, route, body.activity_id, body.message.strip())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/patients/{patient_id}/contacts/{request_id}/complete")
    def complete_patient_contact(patient_id: str, request_id: str):
        try:
            return {"request": service.store.complete_contact_request(patient_id, request_id)}
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None

    @app.get("/api/patients/{patient_id}/history")
    def history(patient_id: str): return {"versions": service.store.view_history(patient_id)}

    @app.get("/api/patients/{patient_id}/changes")
    def changes(patient_id: str):
        view = service.store.published_view(patient_id)
        if view is None:
            view = (service.store.pending_proposal(patient_id) or {}).get("view")
        return {"version": view["version"] if view else None, "changes": view["changes"] if view else {"added": [], "updated": [], "removed": []}}

    @app.get("/api/patients/{patient_id}/review")
    def review(patient_id: str):
        proposal = service.store.pending_proposal(patient_id)
        current = service.store.published_view(patient_id)
        if not proposal:
            return {"status": "none", "patient_id": patient_id, "current": current, "proposal": None,
                    "changes": {"added": [], "updated": [], "removed": []}, "source_keys": []}
        proposed = proposal["view"]
        update = proposed.get("last_update", {})
        source_keys = list(dict.fromkeys(update.get("source_keys", [])))
        return {"status": proposal["status"], "patient_id": patient_id,
                "current": current, "proposed": proposed,
                "proposal": {key: proposal[key] for key in ("proposal_id", "source_revision", "base_published_revision", "status", "created_at")},
                "changes": update.get("changes", proposed.get("changes", {"added": [], "updated": [], "removed": []})),
                "change_details": update.get("change_details", []), "source_keys": source_keys,
                "source_records": [source for source in service.store.source_history(patient_id) if source["key"] in source_keys],
                "edits": service.store.proposal_edits(patient_id, proposal["proposal_id"])}

    @app.get("/api/patients/{patient_id}/review/history")
    def review_history(patient_id: str):
        return {"proposals": service.store.proposal_history(patient_id), "published_versions": service.store.published_history(patient_id), "edits": service.store.proposal_edits(patient_id)}

    @app.post("/api/patients/{patient_id}/review/confirm")
    def confirm_review(patient_id: str, body: ReviewDecision):
        try:
            result = service.store.decide_proposal(patient_id, body.proposal_id, "approved", body.note, body.reviewer)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"status": "approved", "patient_id": patient_id, "proposal_id": body.proposal_id,
                "pathway": service.store.published_view(patient_id), "decision": result}

    @app.post("/api/patients/{patient_id}/review/reject")
    def reject_review(patient_id: str, body: ReviewDecision):
        try:
            result = service.store.decide_proposal(patient_id, body.proposal_id, "rejected", body.note, body.reviewer)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"status": "rejected", "patient_id": patient_id, "proposal_id": body.proposal_id,
                "pathway": service.store.published_view(patient_id), "decision": result}

    @app.post("/api/patients/{patient_id}/review/edit")
    @app.patch("/api/patients/{patient_id}/review/edit")
    def edit_review(patient_id: str, body: ReviewEdit):
        if body.field not in {"title", "patient_explanation"}:
            raise HTTPException(422, "Only the patient-facing title or explanation can be edited in this prototype.")
        try:
            result = service.store.edit_activity_field(patient_id, body.proposal_id, body.activity_id, body.field, body.value, body.note or "", body.reviewer)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        service.store.update_proposal_view(patient_id, body.proposal_id, result["view"])
        return {"status": "pending", "patient_id": patient_id, "proposal_id": body.proposal_id,
                "edit": {key: value for key, value in result.items() if key != "view"},
                "review": review(patient_id)}

    @app.post("/api/ingest", status_code=202)
    async def ingest(request: IngestRequest):
        try:
            for source in request.records: _check_boundary(source.sourcePayload)
        except ValueError as exc: raise HTTPException(422, str(exc)) from None
        try:
            require_baseline_context(request.patient_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return start_job(request.patient_id, lambda progress: service.ingest(request, progress, review=True))

    @app.post("/api/cases/{case_id}/advance", status_code=202)
    async def advance(case_id: str, body: DemoRequest = DemoRequest()):
        case = case_or_404(case_id)
        patient_id = body.patient_id or case.patient_id
        # Do not receive another delivery while the current one is awaiting
        # clinician review. The browser disables the button as well, but this
        # guard keeps two tabs or direct API callers from creating duplicate
        # proposals for the same source revision.
        require_review_finished(patient_id)
        async def run(progress):
            if body.reset:
                await service.reset(patient_id)
            saved = service.store.last_view(patient_id) or {}
            context = saved.get("demo_context", {})
            if context.get("kind") == "scenario":
                if context.get("case_id") != case_id:
                    raise ValueError("This is a different care story. Start the selected story before continuing.")
                deliveries = case.scenario_deliveries(context.get("scenario_id", ""))
                index = int(context.get("next_delivery_index", 0))
                pending_current = service.store.pending_proposal(patient_id)
                current = (pending_current or {}).get("view") or service.store.published_view(patient_id)
                retry_index = min(max(index - 1, 0), len(deliveries) - 1)
                retrying = bool(current and any(issue.get("code") == "extraction_failed" for issue in current.get("issues", [])))
                if index >= len(deliveries):
                    if not retrying:
                        return {"message": "This scenario is complete.", "pathway": current}
                delivery_index = retry_index if retrying else index
                delivery = deliveries[delivery_index]
                result = await service.ingest(case.request(delivery, patient_id), progress, review=True)
                pathway = result.get("pathway") if result else None
                if pathway:
                    pathway["demo_context"] = {
                        "kind": "scenario", "case_id": case_id,
                        "scenario_id": context["scenario_id"],
                        "next_delivery_index": index if retrying else index + 1,
                    }
                    pathway["scenario_progress"] = {
                        "completed": index if retrying else index + 1,
                        "total": len(deliveries),
                        "complete": index >= len(deliveries) if retrying else index + 1 >= len(deliveries),
                    }
                    proposal = result.get("proposal", {})
                    if proposal.get("proposal_id"):
                        service.store.update_proposal_view(patient_id, proposal["proposal_id"], pathway)
                    result["pathway"] = pathway
                result["message"] = (
                    f"Scenario step {delivery_index + 1} of {len(deliveries)} was received again. The proposed pathway is ready for review."
                    if retrying else
                    "All scenario records have arrived. The proposed pathway is ready for review."
                    if index + 1 >= len(deliveries)
                    else f"Scenario step {index + 1} of {len(deliveries)} was received. The proposed pathway is ready for review."
                )
                return result
            require_baseline_context(patient_id)
            delivered = {r["key"] for r in service.store.source_history(patient_id)}
            pending_current = service.store.pending_proposal(patient_id)
            current = (pending_current or {}).get("view") or service.store.published_view(patient_id)
            retry_delivery_id = None
            if current and any(issue.get("code") == "extraction_failed" for issue in current.get("issues", [])):
                retry_delivery_id = current.get("last_update", {}).get("delivery_id")
            delivery = next((d for d in case.baseline if d.get("deliveryId") == retry_delivery_id), None)
            if delivery is None:
                delivery = next((d for d in case.baseline if not set(d["recordKeys"]).issubset(delivered)), None)
            if not delivery:
                # Re-submit a received source delivery so extraction failures or
                # changed generation rules can recover. Healthy views no-op.
                delivery = case.baseline[-1]
            return await service.ingest(case.request(delivery, patient_id), progress, review=True)
        return start_job(patient_id, run)

    @app.post("/api/cases/{case_id}/import", status_code=202)
    async def import_case(case_id: str, body: DemoRequest = DemoRequest()):
        case = case_or_404(case_id)
        patient_id = body.patient_id or case.patient_id
        async def run(progress):
            if body.reset: await service.reset(patient_id)
            require_baseline_context(patient_id)
            delivery = case.scenario_deliveries(case.id + "-historical-full")[0]
            return await service.ingest(case.request(delivery, patient_id), progress, review=True)
        return start_job(patient_id, run)

    @app.post("/api/cases/{case_id}/scenario", status_code=202)
    async def scenario(case_id: str, body: DemoRequest):
        case = case_or_404(case_id)
        if body.scenario_id not in case.scenarios: raise HTTPException(404, "Unknown scenario")
        patient_id = body.patient_id or case.patient_id
        # A scenario must never replace a proposal that is still awaiting review.
        # The browser disables this action too, but the API needs the same guard
        # for direct calls and for two clinician tabs sharing one patient.
        require_review_finished(patient_id)
        scenario_definition = case.scenarios[body.scenario_id]
        deliveries = case.scenario_deliveries(body.scenario_id)
        baseline_prefix = int(scenario_definition.get("baselinePrefix", 0))
        baseline_keys = {key for delivery in case.baseline[:baseline_prefix] for key in delivery["recordKeys"]}
        current_keys = {source["key"] for source in service.store.source_history(patient_id)}
        saved_context = (service.store.last_view(patient_id) or {}).get("demo_context", {})
        # A new branch is allowed to continue from the checkpoint it declares.
        # Any other existing record set must be reset explicitly by the caller;
        # silently deleting a patient's visible pathway makes the demo look
        # broken and would be unsafe for a future real integration.
        can_continue_from_checkpoint = bool(current_keys) and current_keys == baseline_keys and not saved_context
        same_scenario_replay = saved_context.get("kind") == "scenario" and saved_context.get("scenario_id") == body.scenario_id
        if current_keys and not body.reset and not same_scenario_replay and (saved_context.get("kind") == "scenario" or not can_continue_from_checkpoint):
            raise HTTPException(409, "This demo option starts from a different checkpoint. Confirm Start over, then try again.")
        async def run(progress):
            if not deliveries:
                return {"message": "This scenario has no deliveries."}

            # A scenario is a separate, repeatable branch. Starting a new
            # branch resets the patient once; every later click consumes exactly
            # one delivery from that branch. This keeps corrections and booking
            # changes visible instead of jumping straight to the final state.
            if body.reset or same_scenario_replay:
                await service.reset(patient_id)
                index = 0
            elif can_continue_from_checkpoint:
                index = baseline_prefix
            else:
                index = 0

            delivery = deliveries[index]
            progress(0, 1, "Applying scenario delivery " + str(index + 1))
            result = await service.ingest(case.request(delivery, patient_id), progress, review=True)
            pathway = result.get("pathway") if result else None
            if pathway:
                pathway["demo_context"] = {
                    "kind": "scenario", "case_id": case_id,
                    "scenario_id": body.scenario_id,
                    "next_delivery_index": index + 1,
                }
                pathway["scenario_progress"] = {
                    "completed": index + 1,
                    "total": len(deliveries),
                    "complete": index + 1 >= len(deliveries),
                }
                proposal = result.get("proposal", {})
                if proposal.get("proposal_id"):
                    service.store.update_proposal_view(patient_id, proposal["proposal_id"], pathway)
                result["pathway"] = pathway
            result["message"] = (
                "All scenario records have arrived. The proposed pathway is ready for review."
                if index + 1 >= len(deliveries)
                else f"Scenario step {index + 1} of {len(deliveries)} was received. The proposed pathway is ready for review."
            )
            return result
        return start_job(patient_id, run)

    @app.post("/api/patients/{patient_id}/reset")
    async def reset(patient_id: str):
        if patient_id in busy: raise HTTPException(409, "Wait for the patient's current task to finish.")
        await service.reset(patient_id)
        return {"patient_id": patient_id, "status": "empty"}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        if job_id not in jobs: raise HTTPException(404, "Task not found. Refresh the patient pathway to see the saved result.")
        return jobs[job_id]

    web = Path(__file__).parent / "web"
    @app.get("/")
    def index(): return FileResponse(web / "index.html")
    # The demo deliberately exposes two separate entry points.  They still
    # use the same frontend bundle and the same server-side SQLite state, but
    # the URL makes the role obvious when two browser tabs are open.
    @app.get("/clinician")
    def clinician_page(): return FileResponse(web / "index.html")
    @app.get("/knowledge")
    def knowledge_page(): return FileResponse(web / "knowledge.html")
    @app.get("/patient")
    def patient_page_without_id(): return FileResponse(web / "index.html")
    @app.get("/patient/{patient_id}")
    def patient_page(patient_id: str): return FileResponse(web / "index.html")
    # The demo is edited and reloaded while two browser tabs are open. Do not
    # let a tab keep an older presentation bundle after a patient-facing fix.
    no_store = {"Cache-Control": "no-store, max-age=0"}
    @app.get("/app.js")
    def javascript(): return FileResponse(web / "app.js", media_type="text/javascript", headers=no_store)
    @app.get("/styles.css")
    def css(): return FileResponse(web / "styles.css", media_type="text/css", headers=no_store)
    @app.get("/patient-ui.js")
    def patient_javascript(): return FileResponse(web / "patient-ui.js", media_type="text/javascript", headers=no_store)
    @app.get("/patient.css")
    def patient_css(): return FileResponse(web / "patient.css", media_type="text/css", headers=no_store)
    @app.get("/knowledge-admin.js")
    def knowledge_javascript(): return FileResponse(web / "knowledge-admin.js", media_type="text/javascript", headers=no_store)
    @app.get("/knowledge-admin.css")
    def knowledge_css(): return FileResponse(web / "knowledge-admin.css", media_type="text/css", headers=no_store)
    @app.get("/knowledge-media/{asset_path:path}")
    def knowledge_media(asset_path: str):
        media_root = (Path(__file__).resolve().parents[1] / "data" / "knowledge" / "media").resolve()
        candidate = (media_root / asset_path).resolve()
        try:
            candidate.relative_to(media_root)
        except ValueError:
            raise HTTPException(404, "Knowledge media not found")
        if not candidate.is_file():
            raise HTTPException(404, "Knowledge media not found")
        return FileResponse(candidate, headers=no_store)
    return app


app = create_app()
