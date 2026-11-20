"""对准确已批准事实补充适用背景；不重新接收病历或改变治疗事实。"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

from .extraction import prepare_extraction, validate_extraction, _validate_scope_metadata
from .fact_identity import bind_source_facts
from .models import BoundFact, Extraction, Fact, SourceEnvelope
from .source_coverage import (_facts, _token, fact_digest, manifest_digest,
                              recover_published_coverage, select_source_coverage, source_ref)


VERSION = "instruction-context-review-2"
INSTRUCTION_FACT_TYPES = {"instruction", "order", "work_plan"}
SCOPE_FIELDS = {"instruction_scope"}
_RAW_ENRICHMENTS = SCOPE_FIELDS | {"scope_transition", "patient_title", "patient_text", "responsible_party",
    "responsibility_text", "report_events", "report_events_verified"}
_PRESERVED_VIEW_FIELDS = ("patient_id", "version", "as_of", "source_documents", "last_update",
    "demo_context", "scenario_progress", "record_context", "patient_name")


def _map(view):
    facts, issues = _facts(view)
    if issues:
        raise ValueError("The confirmed facts cannot be verified for this instruction-context review.")
    return {fact.fact_id: fact for fact in facts}


def _without(fact, fields):
    raw = fact.model_dump(mode="json") if hasattr(fact, "model_dump") else dict(fact)
    return {key: value for key, value in raw.items() if key not in fields}


def assert_scope_only(before, after):
    """只允许指令类事实的适用范围变化；事件阶段和其它事实必须原样保留。"""
    if set(before) != set(after):
        raise ValueError("An instruction-context review cannot add, remove or replace facts.")
    for key, old in before.items():
        new = after[key]
        if old.fact_type not in INSTRUCTION_FACT_TYPES:
            if old != new:
                raise ValueError("An instruction-context review cannot change non-instruction facts.")
        elif _without(old, SCOPE_FIELDS) != _without(new, SCOPE_FIELDS):
            raise ValueError("An instruction-context review can change only instruction applicability, not clinical facts or recorded events.")


def changes(before, after):
    assert_scope_only(before, after)
    result = []
    for key in sorted(before):
        old, new = before[key].model_dump(mode="json"), after[key].model_dump(mode="json")
        if old.get("instruction_scope") == new.get("instruction_scope"):
            continue
        result.append({"fact_id": key, "source_key": new["source_key"],
            "source_revision": new["source_revision"], "source_identity": new["source_identity"],
            "activity_name": new["activity_name"], "fact_type": new["fact_type"], "text": new["text"],
            "previous_scope": old.get("instruction_scope"), "current_scope": new.get("instruction_scope"),
            "previous_transition": old.get("scope_transition"), "current_transition": new.get("scope_transition"),
            "context_evidence": list((new.get("instruction_scope") or {}).get("context_evidence") or [])})
    return result


def approved_source_extraction(row, approved, cached):
    """原缓存提供原事实顺序；已批准事实提供已审核的表达及可选报告动作。"""
    if not cached:
        raise ValueError("The exact original extraction cache is unavailable.")
    source = SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
    raw = Extraction.model_validate(cached.get("extraction", cached))
    candidates = [raw]
    try:
        candidates.append(prepare_extraction(validate_extraction(raw.model_copy(deep=True), source), source))
    except (TypeError, ValueError):
        pass
    wanted = {fact.fact_id: fact for fact in approved}
    for candidate in candidates:
        bound = bind_source_facts(candidate, source, row["received_at"])
        if (len(bound) != len(wanted) or {fact.fact_id for fact in bound} != set(wanted)
                or any(_without(fact, _RAW_ENRICHMENTS) != _without(wanted[fact.fact_id], _RAW_ENRICHMENTS)
                       for fact in bound)):
            continue
        value = candidate.model_copy(deep=True)
        value.facts = [Fact.model_validate({key: item for key, item in wanted[fact.fact_id].model_dump(mode="json").items()
                                          if key in Fact.model_fields}) for fact in bound]
        # 不根据分组后的卡片排序重新编号，也不从缓存覆盖已批准的责任与表达。
        rebound = bind_source_facts(value, source, row["received_at"])
        if {fact.fact_id: fact.model_dump(mode="json") for fact in rebound} != {
                key: fact.model_dump(mode="json") for key, fact in wanted.items()}:
            continue
        return source, value
    raise ValueError("The original extraction does not reproduce the confirmed source facts.")


def assert_reviewable_context(view, baseline, processing, source_rows, cache_lookup):
    """普通覆盖审核之外的第二道门槛；保存及批准发布都调用。"""
    review = view.get("scope_review")
    if (not isinstance(review, dict) or review.get("version") != VERSION
            or processing.get("purpose") != "scope_review"
            or review.get("id") != processing.get("scope_review_id")
            or review.get("baseline_publication") != processing.get("baseline_publication")
            or review.get("base_source_revision") != processing.get("source_revision")
            or view.get("wording_review")):
        raise ValueError("This instruction-context review has no verified processing identity.")
    if any(view.get(name) != baseline.get(name) for name in _PRESERVED_VIEW_FIELDS):
        raise ValueError("An instruction-context review cannot change sources, clinical time or the demonstration position.")
    before, after = _map(baseline), _map(view)
    actual_changes = changes(before, after)
    if (not actual_changes or review.get("review_changes") != actual_changes
            or review.get("changed_scope_fact_ids") != [row["fact_id"] for row in actual_changes]):
        raise ValueError("The instruction-context differences do not match the confirmed facts.")
    targets = processing.get("target_refs") or []
    if (review.get("target_source_refs") != targets or review.get("source_count") != len(targets)
            or len({_token(ref) for ref in targets}) != len(targets)):
        raise ValueError("The instruction-context targets changed during review.")
    target_tokens = {_token(ref) for ref in targets}
    if any(_token(row) not in target_tokens for row in actual_changes):
        raise ValueError("An instruction-context review changed a source outside its targets.")
    originals = {_token(row): row for row in source_rows}
    entries = {_token(entry["source_ref"]): entry for entry in view["source_state"]["manifest"]["entries"]}
    base_entries = {_token(entry["source_ref"]): entry for entry in baseline["source_state"]["manifest"]["entries"]}
    reads = processing.get("read_results") or []
    reads = list(reads.values()) if isinstance(reads, dict) else reads
    failed = []
    for read in reads:
        token = _token(read["source_ref"])
        if token not in target_tokens:
            raise ValueError("An instruction-context review read an unrequested source.")
        if read.get("outcome") == "failed":
            failed.append({**source_ref(read["source_ref"]), "error_code": read.get("error_code") or "ScopeSupplementFailed"})
            continue
        if read.get("outcome") != "facts" or token not in originals:
            raise ValueError("An instruction-context review requires the original confirmed facts.")
        row = originals[token]
        approved = [fact for fact in before.values() if _token(fact) == token]
        base_key = base_entries.get(token, {}).get("cache_key")
        if read.get("base_cache_key") != base_key or not base_key:
            raise ValueError("The instruction-context review lost its original extraction baseline.")
        source, existing = approved_source_extraction(row, approved, cache_lookup(base_key))
        key = read.get("cache_key")
        if not key or entries.get(token, {}).get("cache_key") != key:
            raise ValueError("The instruction-context cache does not match its reviewed coverage.")
        cached = cache_lookup(key)
        if not cached:
            raise ValueError("The supplemented instruction-context cache is unavailable.")
        extracted = Extraction.model_validate(cached.get("extraction", cached))
        if _without(extracted, {"facts"}) != _without(existing, {"facts"}):
            raise ValueError("An instruction-context supplement changed the extraction record.")
        for index, fact in enumerate(extracted.facts):
            if fact.fact_type in INSTRUCTION_FACT_TYPES and fact.instruction_scope is None:
                raise ValueError("A reviewed instruction needs its context or an explicit unresolved context.")
            if fact.fact_type in INSTRUCTION_FACT_TYPES:
                _validate_scope_metadata(index, fact, source, field_name="instruction_scope", require_context=True)
        bound = bind_source_facts(extracted, source, row["received_at"])
        if (len(bound) != len(approved) or {fact.fact_id for fact in bound} != {fact.fact_id for fact in approved}
                or {fact.fact_id: fact.model_dump(mode="json") for fact in bound} != {
                    fact.fact_id: after[fact.fact_id].model_dump(mode="json") for fact in approved}
                or {fact.fact_id: fact_digest(fact) for fact in bound} != read.get("fact_digests")):
            raise ValueError("The supplemented cache cannot reproduce the exact reviewed source facts.")
    if review.get("failed_sources") != sorted(failed, key=lambda row: row["source_key"]):
        raise ValueError("The instruction-context review omitted a failed source.")


async def refresh_instruction_context(service, patient_id, progress=None):
    started_attempt = {}
    try:
        return await _prepare_instruction_context(service, patient_id, progress, started_attempt)
    except BaseException as exc:
        receipt = started_attempt.get("receipt")
        if receipt:
            service.store.discard_scope_review(patient_id, receipt["delivery_attempt_id"],
                receipt["processing"]["attempt_id"],
                "Instruction-context checking was cancelled. The confirmed pathway is unchanged."
                if isinstance(exc, asyncio.CancelledError) else
                "Instruction-context checking could not be saved. The confirmed pathway was not changed by this review.")
        raise


async def _prepare_instruction_context(service, patient_id, progress, started_attempt):
    """复用耐久来源审核链；不调用普通整病例重新提取，也不移动演示游标。"""
    store = service.store
    if store.pending_proposal(patient_id):
        raise ValueError("Review the waiting update before checking instruction context.")
    snapshot = store.published_snapshot(patient_id)
    published, publication = snapshot["view"], snapshot["publication_ref"]
    if not published:
        raise ValueError("Publish a pathway before checking instruction context.")
    revision = store.revision(patient_id)
    if revision != published.get("version"):
        raise ValueError("Review the newly received records first. The confirmed pathway is unchanged.")
    if not callable(getattr(service.extractor, "supplement_instruction_context", None)):
        raise ValueError("Instruction-context checking is not configured. The confirmed pathway is unchanged.")
    history = store.source_history(patient_id)
    coverage = recover_published_coverage(published, history, publication_ref=publication,
        relation_facts=store.approved_relation_facts(patient_id, published))
    if not coverage.complete:
        raise ValueError("The exact confirmed source facts cannot be verified for instruction-context review.")
    entries = {_token(entry["source_ref"]): entry for entry in coverage.manifest.get("entries", [])}
    if any(row.get("is_head") and entries.get(_token(row), {}).get("selection") not in {
            "current", "retained_previous", "withdrawn"} for row in history):
        raise ValueError("Review the newly received records first. The confirmed pathway is unchanged.")
    groups = {}
    for fact in coverage.facts:
        groups.setdefault(_token(fact), []).append(fact)
    targets = [row for row in coverage.current_sources if any(
        fact.fact_type in INSTRUCTION_FACT_TYPES for fact in groups.get(_token(row), []))]
    review_id, created = str(uuid4()), datetime.now(timezone.utc).isoformat()
    metadata = {"id": review_id, "version": VERSION, "created_at": created,
        "baseline_publication": publication, "base_source_revision": revision,
        "target_source_refs": [source_ref(row) for row in targets], "source_count": len(targets),
        "changed_scope_fact_ids": [], "failed_sources": [], "review_changes": []}
    if not targets:
        return {"patient_id": patient_id, "status": "unchanged", "source_count": 0,
            "changed_scope_fact_ids": [], "failed_sources": [], "scope_review": metadata, "proposal": None}
    receipt = store.begin_scope_review(patient_id, revision, publication, metadata)
    started_attempt["receipt"] = receipt
    processing = receipt["processing"]
    reads, failed, done = [], [], 0

    async def supplement(row):
        nonlocal done
        token, ref = _token(row), source_ref(row)
        key = entries[token].get("cache_key")
        result = {"source_ref": ref, "attempt_id": processing["attempt_id"], "base_cache_key": key}
        try:
            source, existing = approved_source_extraction(row, groups[token], store.get_cached(key) if key else None)
            supplemented, usage = await service.extractor.supplement_instruction_context(existing, source, patient_id)
            old_bound = bind_source_facts(existing, source, row["received_at"])
            bound = bind_source_facts(supplemented, source, row["received_at"])
            assert_scope_only({fact.fact_id: fact for fact in old_bound}, {fact.fact_id: fact for fact in bound})
            if len(bound) != len(old_bound) or not usage.get("cache_key"):
                raise ValueError("The instruction-context supplement changed facts or has no versioned cache.")
            cached = store.get_cached(usage["cache_key"])
            if not cached or Extraction.model_validate(cached.get("extraction", cached)) != supplemented:
                raise ValueError("The instruction-context cache does not match the supplied supplement.")
            for index, fact in enumerate(supplemented.facts):
                if fact.fact_type in INSTRUCTION_FACT_TYPES:
                    if fact.instruction_scope is None:
                        raise ValueError("A reviewed instruction needs its context or an explicit unresolved context.")
                    _validate_scope_metadata(index, fact, source, require_context=True)
            result.update(outcome="facts", primary_outcome="facts", facts=bound, cache_key=usage["cache_key"],
                fact_ids=[fact.fact_id for fact in bound], fact_digests={fact.fact_id: fact_digest(fact) for fact in bound},
                appointment_fact_ids=[fact.fact_id for fact in bound if fact.fact_type == "appointment"],
                relation_order_fact_ids=[fact.fact_id for fact in bound if fact.fact_type == "order"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            result.update(outcome="failed", primary_outcome="failed", facts=[], error_code=type(exc).__name__)
            failed.append({**ref, "error_code": type(exc).__name__})
        reads.append(result)
        if not store.record_processing_source_result(patient_id, receipt["delivery_attempt_id"], processing["attempt_id"],
                {key: value for key, value in result.items() if key != "facts"}):
            raise ValueError("This instruction-context review was replaced; its result was discarded.")
        done += 1
        if progress:
            progress(done, len(targets), "Checking when the existing instructions apply")

    tasks = [asyncio.create_task(supplement(row)) for row in targets]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    selection = select_source_coverage(source_rows=history, read_results=reads, baseline=coverage,
        processing=processing, source_revision=revision)
    before = {fact.fact_id: fact for fact in coverage.facts}
    after = {fact.fact_id: fact for fact in selection.facts}
    differences = changes(before, after)
    metadata.update(changed_scope_fact_ids=[row["fact_id"] for row in differences],
        failed_sources=sorted(failed, key=lambda row: row["source_key"]), review_changes=differences)
    result_status = "reviewable" if differences else "failed" if failed else "no_patient_change"
    completed = {"status": result_status, "targets_complete": selection.targets_complete,
        "failed_target_refs": selection.failed_target_refs, "manifest_digest": manifest_digest(selection.manifest)}
    if result_status == "failed":
        completed["error"] = "Instruction context could not be checked. The confirmed pathway is unchanged."
    view = None
    if differences:
        from .presentation import add_care_steps
        from .knowledge_publication import load_published_knowledge_snapshot
        view = deepcopy(published)
        view.pop("wording_review", None)
        for track in view.get("tracks", []):
            for activity in track.get("activities", []):
                activity["facts"] = [after[fact["fact_id"]].model_dump(mode="json") for fact in activity.get("facts", [])]
        view["scope_review"] = metadata
        state = view.setdefault("source_state", {})
        state.update(manifest=selection.manifest, publication_base=publication,
            historical_relation_facts=[fact.model_dump(mode="json") for fact in selection.historical_relation_facts],
            historical_appointment_facts=[fact.model_dump(mode="json") for fact in selection.historical_appointment_facts])
        # 仅重算显示与行动，不改原医疗更新说明或复用旧审核身份。
        add_care_steps(view, load_published_knowledge_snapshot())
        view.setdefault("generation", {})["pipeline_signature"] = service.pipeline_signature()
    committed = store.commit_processing_attempt(patient_id, receipt["delivery_attempt_id"], processing["attempt_id"],
        expected_source_revision=revision, expected_publication_token=publication, proposed_view=view,
        processing_result=completed, review=True)
    proposal = committed.get("proposal")
    return {"patient_id": patient_id, "status": "pending" if proposal else "failed" if failed else "unchanged",
        "source_count": len(targets), "changed_scope_fact_ids": metadata["changed_scope_fact_ids"],
        "failed_sources": metadata["failed_sources"], "scope_review": metadata,
        "processing": committed["processing"],
        "proposal": {"proposal_id": proposal["proposal_id"], "source_revision": revision, "status": "pending"} if proposal else None}
