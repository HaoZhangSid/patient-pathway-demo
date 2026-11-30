"""Clinician demo controls, independent of patient publication and clinical facts."""
from __future__ import annotations

from hashlib import sha256
import json
from uuid import uuid4

from .cases import LEGACY_QUEUE_VERSION, SOURCE_QUEUE_VERSION


def new_run(case, patient_id, mode, scenario_id=None, *, index=0, run_id=None):
    run = {"patient_id": patient_id, "run_id": run_id or str(uuid4()), "case_id": case.id,
            "mode": mode, "scenario_id": scenario_id, "next_delivery_index": index,
            "inflight_delivery_index": None, "inflight_attempt_id": None, "phase": "idle", "error": None,
            "queue_version": SOURCE_QUEUE_VERSION}
    run["queue_fingerprint"] = case.queue_fingerprint(deliveries_for_run(case, run), mode, scenario_id)
    return run


def deliveries_for_run(case, run):
    if run.get("mode") == "baseline":
        deliveries = case.baseline
    elif run.get("mode") == "historical_import":
        deliveries = case.scenario_deliveries(case.id + "-historical-full")
    elif run.get("mode") == "scenario" and run.get("scenario_id") in case.scenarios:
        deliveries = case.scenario_deliveries(run["scenario_id"])
    elif run.get("mode") == "change_branch" and run.get("scenario_id") in case.scenarios:
        deliveries = case.scenarios[run["scenario_id"]].get("deliveries", [])
    else:
        return []
    return case.source_deliveries(deliveries) if run.get("queue_version") == SOURCE_QUEUE_VERSION else deliveries


def _keys(deliveries):
    return {key for delivery in deliveries for key in delivery["recordKeys"]}


def _legacy_identity(case, patient_id, mode, scenario_id, keys):
    raw = json.dumps([patient_id, case.id, mode, scenario_id, sorted(keys)], separators=(",", ":"))
    return "legacy-" + sha256(raw.encode()).hexdigest()[:24]


def resolve_run(store, case, patient_id):
    """Read-only recovery. Never guess a branch from its shared baseline prefix."""
    saved = store.demo_run(patient_id)
    if saved:
        saved["queue_version"] = saved.get("queue_version") or LEGACY_QUEUE_VERSION
        saved["_requires_restart"] = saved["queue_version"] != SOURCE_QUEUE_VERSION
        deliveries = deliveries_for_run(case, saved)
        if saved["case_id"] != case.id or not deliveries:
            return {**saved, "_unknown": True}
        if not 0 <= saved["next_delivery_index"] <= len(deliveries):
            return {**saved, "_unknown": True}
        if (not saved["_requires_restart"] and saved.get("queue_fingerprint") !=
                case.queue_fingerprint(deliveries, saved["mode"], saved.get("scenario_id"))):
            return {**saved, "_unknown": True, "_requires_restart": True, "_queue_mismatch": True}
        # 只认可当前这一次处理的落盘证据，不按相同投递编号或创建时间猜测成功。
        index = saved.get("inflight_delivery_index")
        if (index is not None and not 0 <= index < len(deliveries)) or saved.get("phase") not in {"idle", "clearing", "processing", "failed"}:
            return {**saved, "_unknown": True}
        if saved.get("phase") == "processing" and index is not None and 0 <= index < len(deliveries):
            attempt_id = saved.get("inflight_attempt_id")
            processing = store.processing_attempt(patient_id, attempt_id) if attempt_id else None
            receipt = store.demo_step_receipt(patient_id, saved["run_id"], index) if processing else None
            if (receipt and receipt.get("attempt_id") == attempt_id
                    and processing.get("run_id") == saved["run_id"]
                    and processing.get("step_index") == index
                    and processing.get("status") in {"reviewable", "no_patient_change", "failed", "discarded"}
                    and receipt.get("delivery_id") == deliveries[index]["deliveryId"]
                    and receipt.get("proposal_id") == processing.get("proposal_id")):
                error = receipt.get("error")
                return {**saved, "next_delivery_index": max(saved["next_delivery_index"], index if error else index + 1),
                        "inflight_delivery_index": index if error else None,
                        "inflight_attempt_id": attempt_id if error else None,
                        "phase": "failed" if error else "idle", "error": error,
                        "_reconciled_step": index, "_received_proposal_id": receipt.get("proposal_id")}
        return saved

    history = store.source_history(patient_id)
    keys = {source["key"] for source in history}
    proposal = store.latest_proposal(patient_id)
    published = store.published_view(patient_id)
    view = (proposal or {}).get("view") or published or {}
    if not keys and not view:
        return None
    context = view.get("demo_context") or {}
    queue_version = context.get("queue_version") or LEGACY_QUEUE_VERSION
    scenario_id = context.get("scenario_id")
    mode = None
    index = 0
    if context.get("kind") == "scenario" and context.get("case_id") == case.id and scenario_id in case.scenarios:
        mode = "baseline" if case.scenarios[scenario_id]["kind"] == "first_contact_and_incremental" else "scenario"
        if mode == "baseline":
            scenario_id = None
        try:
            index = int(context.get("next_delivery_index", 0))
        except (TypeError, ValueError):
            index = -1
        deliveries = deliveries_for_run(case, {"mode": mode, "scenario_id": scenario_id, "queue_version": queue_version})
        if not 0 <= index <= len(deliveries) or _keys(deliveries[:index]) != keys:
            mode = None
    elif context.get("kind") in {"baseline", "historical_import"} and context.get("case_id") == case.id:
        mode = context["kind"]
        try:
            index = int(context.get("next_delivery_index", 0))
        except (TypeError, ValueError):
            index = -1
        deliveries = deliveries_for_run(case, {"mode": mode, "queue_version": queue_version})
        if not 0 <= index <= len(deliveries) or _keys(deliveries[:index]) != keys:
            mode = None
    elif view and not context:
        last_mode = view.get("last_update", {}).get("mode")
        historical = case.scenario_deliveries(case.id + "-historical-full")
        if last_mode == "historical_import" and _keys(historical) == keys:
            mode, index = "historical_import", len(historical)

    identity = context.get("run_id") if queue_version == SOURCE_QUEUE_VERSION else None
    identity = identity or _legacy_identity(case, patient_id, mode, scenario_id, keys)
    if mode is None:
        return {"patient_id": patient_id, "case_id": case.id, "run_id": identity,
                "mode": None, "scenario_id": None, "next_delivery_index": 0,
                "inflight_delivery_index": None, "phase": "idle", "error": None,
                "_unknown": True, "_legacy": True, "_requires_restart": True,
                "queue_version": LEGACY_QUEUE_VERSION, "queue_fingerprint": None}
    run = new_run(case, patient_id, mode, scenario_id, index=index, run_id=identity)
    if queue_version == SOURCE_QUEUE_VERSION:
        if not context.get("run_id") or context.get("queue_fingerprint") != run["queue_fingerprint"]:
            run.update(_unknown=True, _requires_restart=True, _queue_mismatch=True)
    else:
        run.update(_legacy=True, _requires_restart=True, queue_version=LEGACY_QUEUE_VERSION, queue_fingerprint=None)
    if view.get("issues") and any(issue.get("code") == "extraction_failed" for issue in view["issues"]):
        run.update(phase="failed", inflight_delivery_index=max(index - 1, 0),
                   error="Some records could not be read. Retry this update before continuing.")
    return run


def switch_options(store, case, patient_id, run, *, catalog=None):
    received = {source["key"] for source in store.source_history(patient_id)}
    has_state = bool(received or run)
    options = []
    for option in (catalog or case.scenario_catalog())["options"]:
        definition = case.scenarios[option["id"]]
        full = definition["kind"] == "first_contact_and_incremental"
        prefix = case.baseline[:definition.get("baselinePrefix", 0)]
        same = bool(run and ((full and run.get("mode") == "baseline") or
                    (run.get("mode") == "scenario" and run.get("scenario_id") == option["id"])))
        checkpoint = (bool(received) and not full and not same and received == _keys(prefix)
                      and not (run or {}).get("_requires_restart"))
        options.append({**option, "scenario_id": option["id"], "can_continue": checkpoint,
                        "requires_reset": has_state and not checkpoint})
    return options


def _proposal_step(proposal, deliveries, run):
    if not proposal or run.get("phase") == "clearing":
        return None
    view = proposal["view"]
    if view.get("wording_review") or view.get("scope_review"):
        return None
    context = view.get("demo_context") or {}
    if context.get("run_id") != run.get("run_id") and proposal["proposal_id"] != run.get("_received_proposal_id"):
        return None
    attempt_id = run.get("inflight_attempt_id")
    if attempt_id and (view.get("source_state", {}).get("manifest") or {}).get("attempt_id") != attempt_id:
        return None
    delivery_id = view.get("last_update", {}).get("delivery_id")
    inflight = run.get("inflight_delivery_index")
    if (attempt_id and inflight is not None and 0 <= inflight < len(deliveries)
            and deliveries[inflight]["deliveryId"] == delivery_id):
        return inflight + 1
    return next((i + 1 for i, delivery in enumerate(deliveries)
                 if delivery["deliveryId"] == delivery_id and i < run.get("next_delivery_index", 0)), None)


def build_demo_state(store, case, patient_id, jobs):
    run = resolve_run(store, case, patient_id)
    catalog = case.scenario_catalog()
    options = switch_options(store, case, patient_id, run, catalog=catalog)
    deliveries = deliveries_for_run(case, run or {"mode": "baseline", "queue_version": SOURCE_QUEUE_VERSION})
    total = len(deliveries)
    received = (run or {}).get("next_delivery_index", 0)
    inflight = (run or {}).get("inflight_delivery_index")
    pending = store.pending_proposal(patient_id)
    if (run or {}).get("phase") == "clearing":
        pending = None
    raw_receipt = store.demo_step_receipt(patient_id, run["run_id"]) if run else None
    if raw_receipt and (run or {}).get("queue_version") == SOURCE_QUEUE_VERSION:
        saved_attempt = store.processing_attempt(patient_id, raw_receipt.get("attempt_id")) if raw_receipt.get("attempt_id") else None
        if (not saved_attempt or saved_attempt.get("run_id") != run["run_id"]
                or saved_attempt.get("status") == "processing"
                or saved_attempt.get("proposal_id") != raw_receipt.get("proposal_id")):
            raw_receipt = None
    if (raw_receipt and (run or {}).get("inflight_attempt_id")
            and raw_receipt.get("attempt_id") != run["inflight_attempt_id"]):
        raw_receipt = None
    latest = pending or (store.proposal(raw_receipt["proposal_id"]) if raw_receipt and raw_receipt.get("proposal_id") else
                         None if raw_receipt else store.latest_proposal(patient_id))
    review_step = _proposal_step(latest, deliveries, run or {})
    review_status = latest["status"] if latest and review_step is not None and latest["status"] in {"pending", "approved", "rejected"} else "none"
    review = {"status": review_status, "step": review_step if review_status != "none" else None,
              "proposal_id": latest["proposal_id"] if review_status != "none" else None}
    if pending:
        review.update(status="pending", proposal_id=pending["proposal_id"])
        if pending["view"].get("wording_review"):
            review["kind"] = "wording"
        elif pending["view"].get("scope_review"):
            review["kind"] = "scope"
    active = next((job for job in reversed(list(jobs.values())) if job["patient_id"] == patient_id
                   and job["status"] in {"queued", "running"}), None)
    phase = (run or {}).get("phase")
    if active:
        status = "generating"
    elif pending:
        status = "awaiting_review"
    elif (run or {}).get("_unknown"):
        status = "unknown"
    elif not run:
        status = "empty"
    elif phase in {"clearing", "processing"}:
        status = "failed" if (run or {}).get("error") else "interrupted"
    elif phase == "failed":
        status = "failed"
    elif received >= total:
        status = "complete"
    else:
        status = "ready"
    blocked = bool(active or pending or status == "unknown")
    # 收到不属于当前剧本的医院变化后，原剧本剩下的记录不再发送。
    from .hospital_changes import external_source_keys
    diverged = bool(external_source_keys(case, run, store.source_history(patient_id)))
    change_step = None
    change_steps = []
    if run and run.get("mode") in {"scenario", "change_branch"}:
        definition = case.scenarios.get(run.get("scenario_id"), {})
        if definition.get("deliveries"):
            prefix = (case.source_baseline_prefix(run["scenario_id"])
                      if run.get("mode") == "scenario" and run.get("queue_version") == SOURCE_QUEUE_VERSION
                      else int(definition.get("baselinePrefix", 0)) if run.get("mode") == "scenario" else 0)
            change_step = prefix + 1
            change_steps = [{"step": step, "label": "First change record" if step == change_step else "Next change record"}
                            for step in range(change_step, total + 1)]
    requires_restart = bool((run or {}).get("_requires_restart"))
    error = (run or {}).get("error")
    if status == "interrupted":
        error = "The previous update was interrupted. Retry this update to continue the same demo."
    elif status == "unknown":
        error = "The current demo cannot be identified safely. Start over explicitly to choose a demo."
    if requires_restart:
        error = ("The source queue has changed. Finish any current review, then choose Start over explicitly. Your published information is preserved."
                 if (run or {}).get("_queue_mismatch") else
                 "This demo used the earlier batch queue. Finish any current review, then choose Start over to use one source record per step. Your published information is preserved.")
    last_receipt = raw_receipt
    if last_receipt:
        proposal = store.proposal(last_receipt.get("proposal_id")) if last_receipt.get("proposal_id") else None
        last_receipt = {**last_receipt, "published": bool(proposal and proposal["status"] == "approved"),
                        "review_status": proposal["status"] if proposal else "none"}
        if proposal and proposal["status"] == "rejected":
            last_receipt["outcome"] = "rejected"
    return {
        "patient_id": patient_id, "case_id": case.id, "run_id": (run or {}).get("run_id"),
        "mode": (run or {}).get("mode"), "scenario_id": (run or {}).get("scenario_id"), "status": status,
        "queue_version": (run or {}).get("queue_version", SOURCE_QUEUE_VERSION),
        "queue_fingerprint": (run or {}).get("queue_fingerprint"),
        "queue_unit": ("history_import" if (run or {}).get("mode") == "historical_import" else
                       "delivery_batch" if requires_restart and (run or {}).get("queue_version") == LEGACY_QUEUE_VERSION else "source_record"),
        "requires_restart": requires_restart, "last_receipt": last_receipt,
        "progress": {"received": received, "total": total, "change_step": change_step,
                     "change_steps": change_steps, "source_count": sum(len(delivery["recordKeys"]) for delivery in deliveries),
                     "next_index": received, "inflight_step": inflight + 1 if inflight is not None else None},
        "review": review,
        "active_job": {key: active[key] for key in ("job_id", "patient_id", "status", "progress", "run_id") if key in active} if active else None,
        "story_diverged": diverged,
        "actions": {"advance": not blocked and not requires_restart and status != "complete" and not diverged and
                    ((run or {}).get("mode") != "historical_import" or status in {"failed", "interrupted"}),
                    "start": not blocked, "reset": not bool(active), "import": not blocked},
        "scenario_catalog": {**catalog, "options": options},
        "switch_options": options,
        "import_requires_reset": requires_restart or bool(run and run.get("mode") in {"scenario", "historical_import"}) or status == "unknown",
        "error": error, "legacy_recovered": bool((run or {}).get("_legacy")),
    }
