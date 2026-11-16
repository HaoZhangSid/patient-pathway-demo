"""Evaluate generated pathways, then read the separate authored answer ledgers.

This script never calls the legacy source-state audit and never supplies an
expectation, coverage ledger or authored clinical projection to the extractor.
Offline is the default: uncached free-text documents produce explicit failures.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pathway_generator.cases import load_cases
from pathway_generator.config import Settings
from pathway_generator.extraction import Extractor, PROMPT_VERSION, SCHEMA_VERSION, PREPARATION_VERSION, STRUCTURED_VERSION, evidence_text, structured_extraction
from pathway_generator.models import Fact, SourceEnvelope
from pathway_generator.presentation import PRESENTATION_VERSION
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def artifact_digest(path):
    path = Path(path)
    return {"path": str(path.resolve()), "sha256": sha256(path.read_bytes()).hexdigest()}


def activities(view):
    return [activity for track in (view or {}).get("tracks", []) for activity in track.get("activities", [])]


def facts(view):
    return [fact for activity in activities(view) for fact in activity.get("facts", [])]


def failure(code, message, **context):
    return {"code": code, "message": message, **context}


def _timestamp(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc).timestamp() if parsed.tzinfo is None else parsed.timestamp()
    except (ValueError, TypeError):
        return None


def _finnish_date(value):
    """Compare the civil date shown to Finnish patients without adding precision."""
    if not value:
        return None
    if "T" in value:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/Helsinki")).date().isoformat()
    return value


def _source_data(value):
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def clinical_fact_identity(fact):
    """Match runtime IDs without dropping enrichment from content comparison."""
    # Keep this identity definition in lockstep with GeneratorService's
    # fact-id calculation. Applicability is derived metadata, not a clinical
    # fact identity; including it here makes every valid projection look like
    # a changed fact to the offline evaluator.
    enriched = {"care_track_title", "concept_keys", "patient_title", "patient_text",
                "episode_id", "responsible_party", "responsibility_text",
                "instruction_scope", "scope_transition", "report_events", "report_events_verified"}
    return {key: value for key, value in fact.items() if key not in enriched}


def check_view(view: dict, history: list[dict], current: list, as_of: str, catalog: dict, *, extractions: dict | None = None) -> list[dict]:
    """Check only actual generated content against actually accepted sources."""
    errors = []
    sources = {source["key"]: source for source in history}
    active = {_source_data(source)["key"]: _source_data(source) for source in current if _source_data(source)["operation"] != "retract"}
    by_fact = {}
    owners = {}
    expected_facts = {}
    seen_sources = set()
    cutoff = _timestamp(as_of)
    for key, source in active.items():
        extraction = (extractions or {}).get(key)
        if extraction is None:
            errors.append(failure("extraction_witness_missing", "The evaluator did not observe the actual extraction used for this active source.", source_key=key))
            continue
        extraction = _source_data(extraction)
        for index, fact in enumerate(extraction["facts"]):
            identifier = "fact-" + sha256(canonical([tuple(source["identity"][field] for field in ("systemId", "sourcePatientId", "recordId")), source["revisionId"], index, clinical_fact_identity(fact)]).encode()).hexdigest()[:20]
            unavailable = any(_timestamp(value) is not None and cutoff is not None and _timestamp(value) > cutoff for value in (source["authoredAt"], sources.get(key, {}).get("received_at"), source.get("revisionEffectiveAt")))
            future_actual = fact["status"] in {"performed", "completed", "final"} and _timestamp(fact.get("performed_start") or fact.get("occurred_at")) is not None and cutoff is not None and _timestamp(fact.get("performed_start") or fact.get("occurred_at")) > cutoff
            if not unavailable and not future_actual:
                expected_facts[identifier] = (key, fact)
    for activity in activities(view):
        members = activity.get("facts", [])
        if activity.get("text") not in {fact.get("text") for fact in members}:
            errors.append(failure("unsupported_card_text", "A card's clinical text is absent from its actual source facts.", activity_id=activity.get("id")))
        allowed_titles = {fact.get("activity_name") for fact in members}
        if activity.get("display_kind") == "context":
            allowed_titles.add("Recorded findings and background")
        if activity.get("display_kind") == "instructions":
            allowed_titles.add("Recorded care instructions")
        if activity.get("title") not in allowed_titles:
            errors.append(failure("unsupported_card_title", "A card adds a clinical activity name absent from its actual source facts.", activity_id=activity.get("id")))
        for card_field, fact_field in (("planned_start", "scheduled_start"), ("planned_end", "scheduled_end"), ("arrival_time", "arrival_time"), ("performed_start", "performed_start"), ("performed_end", "performed_end")):
            if activity.get(card_field) is not None and activity[card_field] not in {fact.get(fact_field) for fact in members}:
                errors.append(failure("unsupported_card_time", "A displayed card time is not present in its actual supporting facts.", activity_id=activity.get("id"), field=card_field))
        derived_keys = sorted({fact.get("source_key") for fact in members})
        if activity.get("source_keys") != derived_keys:
            errors.append(failure("activity_source_mismatch", "The card's source list differs from its facts.", activity_id=activity.get("id")))
        for fact in members:
            key = fact.get("source_key")
            source = active.get(key)
            identifier = fact.get("fact_id")
            if identifier in by_fact:
                errors.append(failure("duplicate_fact", "One generated fact appears more than once.", fact_id=identifier))
            by_fact[identifier] = fact
            owners[identifier] = activity
            if source is None:
                errors.append(failure("inactive_or_undelivered_fact", "A current fact uses an absent, superseded or withdrawn source.", source_key=key, fact_id=identifier))
                continue
            seen_sources.add(key)
            witnessed = expected_facts.get(identifier)
            clinical = {field: fact.get(field) for field in Fact.model_fields}
            if witnessed is None or witnessed[0] != key or canonical(clinical) != canonical(witnessed[1]):
                errors.append(failure("projected_fact_changed", "A displayed fact differs from the actual source extraction observed during generation.", source_key=key, fact_id=identifier))
            if fact.get("source_revision") != source["revisionId"] or tuple(fact.get("source_identity", [])) != tuple(source["identity"].get(k) for k in ("systemId", "sourcePatientId", "recordId")):
                errors.append(failure("wrong_source_revision", "The fact is not bound to the accepted immutable source revision.", source_key=key, fact_id=identifier))
            material = evidence_text(SourceEnvelope.model_validate({key: source[key] for key in SourceEnvelope.model_fields if key in source}))
            quotes = fact.get("evidence_quotes", []) + [detail.get("evidence_quote", "") for detail in fact.get("details", [])]
            if not fact.get("evidence_quotes"):
                errors.append(failure("missing_fact_evidence", "A generated fact has no evidence quote.", fact_id=identifier))
            for quote in quotes:
                if not quote or (quote not in material and quote.replace("\n", "\\n") not in material):
                    errors.append(failure("unsupported_evidence", "A fact or detail quotes text absent from its own source.", source_key=key, fact_id=identifier, quote=quote))
            for field_name in ("authored_at", "received_at"):
                value = _timestamp(fact.get(field_name))
                if cutoff is not None and value is not None and value > cutoff:
                    errors.append(failure("future_source_leakage", "A fact appears before its source was authored or received.", source_key=key, field=field_name))
            if fact.get("status") in {"performed", "completed", "final"}:
                value = _timestamp(fact.get("performed_start") or fact.get("occurred_at"))
                if cutoff is not None and value is not None and value > cutoff:
                    errors.append(failure("future_completion_leakage", "A future event appears as already performed.", source_key=key, fact_id=identifier))
        for entry in activity.get("knowledge", []):
            identifier = entry.get("knowledgeId")
            expected = catalog.get(identifier)
            if expected is None or canonical(entry) != canonical(expected):
                errors.append(failure("unmaintained_knowledge", "A knowledge entry differs from the maintained catalog.", activity_id=activity.get("id"), knowledge_id=identifier))
            if not members or not activity.get("source_keys"):
                errors.append(failure("unlinked_knowledge", "A knowledge entry has no source-bound pathway matter.", knowledge_id=identifier))
    for key in sorted(set(active) - seen_sources):
        source = sources.get(key, active[key])
        available = all(_timestamp(source.get(field_name)) is None or cutoff is None or _timestamp(source.get(field_name)) <= cutoff for field_name in ("authoredAt", "received_at", "revisionEffectiveAt"))
        if available:
            errors.append(failure("active_source_omitted", "An available current source contributes no fact to the generated pathway.", source_key=key))
    for identifier in sorted(set(expected_facts) - set(by_fact)):
        errors.append(failure("extracted_fact_omitted", "An available extracted source fact did not reach the actual generated pathway.", source_key=expected_facts[identifier][0], fact_id=identifier))
    for action in view.get("next_actions", []):
        fact = by_fact.get(action.get("fact_id"))
        if not fact or not fact.get("patient_action") or fact.get("is_negated") or fact.get("is_historical"):
            errors.append(failure("unsupported_next_action", "A next action is not backed by a current patient instruction.", fact_id=action.get("fact_id")))
        if set(action.get("source_keys", [])) - set(active):
            errors.append(failure("inactive_next_action", "A next action uses an absent or inactive source.", fact_id=action.get("fact_id")))
        if fact and fact.get("status") in {"completed", "performed", "final", "cancelled", "stopped", "refuted"}:
            errors.append(failure("terminal_next_action", "A completed, cancelled or stopped fact is presented as pending.", fact_id=action.get("fact_id")))
        owner = owners.get(action.get("fact_id"))
        if fact and owner:
            reference_ids = action.get("fact_ids", [action["fact_id"]])
            references = [by_fact[identifier] for identifier in reference_ids if identifier in by_fact]
            if action["fact_id"] not in reference_ids or len(references) != len(reference_ids) or any(reference["text"] != fact["text"] or owners[reference["fact_id"]]["id"] != owner["id"] for reference in references):
                errors.append(failure("invalid_action_support", "A combined pending action cites missing or different supporting instructions.", fact_id=action["fact_id"]))
            expected_fields = {"activity_id": owner["id"], "track_id": owner["track_id"], "text": fact["text"], "source_keys": sorted({reference["source_key"] for reference in references}),
                "scheduled_start": owner.get("planned_start"), "scheduled_end": owner.get("planned_end"), "arrival_time": owner.get("arrival_time"),
                "status": fact["status"] if owner.get("display_kind") == "instructions" else owner["status"], "conditional": fact["status"] == "conditional"}
            changed = [field for field, value in expected_fields.items() if action.get(field) != value]
            if changed:
                errors.append(failure("next_action_changed", "A pending action's text, source or logistics differs from its actual supporting fact/card.", fact_id=action.get("fact_id"), fields=changed))
    for issue in view.get("issues", []):
        if issue.get("code") == "extraction_failed":
            errors.append(failure("extraction_failed", issue.get("message", "Source extraction failed."), source_key=issue.get("source_key")))
    all_activities = {activity["id"]: activity for activity in activities(view)}
    for diagnosis in view.get("summary", {}).get("current_diagnoses", []):
        activity = all_activities.get(diagnosis.get("activity_id"))
        if not activity or diagnosis.get("text") != activity.get("text") or diagnosis.get("status") != activity.get("status") or diagnosis.get("source_keys") != activity.get("status_source_keys"):
            errors.append(failure("unsupported_diagnosis_summary", "A current diagnosis summary differs from its actual supporting card.", activity_id=diagnosis.get("activity_id")))
    for track in view.get("tracks", []):
        by_activity = {activity["id"]: activity for activity in track.get("activities", [])}
        assigned = [identifier for step in track.get("steps", []) for identifier in step.get("activity_ids", [])]
        if Counter(assigned) != Counter(by_activity.keys()):
            errors.append(failure("care_step_activity_membership", "Every independent activity must appear exactly once in the displayed care steps.", track_id=track["id"]))
        for step in track.get("steps", []):
            members = [by_activity[identifier] for identifier in step.get("activity_ids", []) if identifier in by_activity]
            source_keys = sorted({key for activity in members for key in activity["source_keys"]})
            if step.get("source_keys") != source_keys or step.get("activity_count") != len(members):
                errors.append(failure("care_step_sources_differ", "A displayed step's sources/count differ from its independent activities.", step_id=step["id"]))
            dates = {_finnish_date(activity.get("clinical_time")) for activity in members}
            if dates != {step.get("clinical_date")}:
                errors.append(failure("care_step_date_invented", "A display step combines different recorded dates or invents date precision.", step_id=step["id"]))
            encounters = {fact["encounter_id"] for activity in members for fact in activity["facts"] if fact.get("encounter_id")}
            if step.get("grouping") == "same_recorded_visit_and_date":
                if encounters != {step.get("encounter_id")}:
                    errors.append(failure("different_visits_combined", "A display step labels different known visits as one visit.", step_id=step["id"]))
            elif step.get("grouping") != "same_recorded_date" or step.get("encounter_id") is not None:
                errors.append(failure("care_step_grouping_unjustified", "A display step implies an unsupported visit identity.", step_id=step["id"]))
    return errors


def semantic_signature(view):
    """Ignore receipt audit, wording-only summary and presentation ordering."""
    signature = []
    for activity in activities(view):
        clinical_facts = []
        for fact in activity.get("facts", []):
            clinical_facts.append({key: value for key, value in fact.items() if key not in {"received_at", "fact_id"}})
        signature.append({
            "activity_type": activity.get("activity_type"), "track_id": activity.get("track_id"),
            "status": activity.get("status"), "phase": activity.get("phase"),
            "clinical_time": activity.get("clinical_time"),
            "planned_start": activity.get("planned_start"), "planned_end": activity.get("planned_end"),
            "arrival_time": activity.get("arrival_time"), "performed_start": activity.get("performed_start"), "performed_end": activity.get("performed_end"),
            "facts": sorted(clinical_facts, key=canonical),
            "knowledge": sorted(activity.get("knowledge", []), key=canonical),
        })
    actions = [{key: value for key, value in action.items() if key not in {"activity_id", "fact_id"}} for action in (view or {}).get("next_actions", [])]
    tracks = [{"id": track.get("id"), "status": track.get("status"), "current_stage": track.get("current_stage")} for track in (view or {}).get("tracks", [])]
    steps = []
    for track in (view or {}).get("tracks", []):
        by_id = {activity["id"]: activity for activity in track.get("activities", [])}
        for step in track.get("steps", []):
            steps.append({"track_id": track["id"], "grouping": step.get("grouping"), "encounter_id": step.get("encounter_id"), "clinical_date": step.get("clinical_date"),
                "source_keys": step.get("source_keys"), "fact_groups": sorted([sorted(fact["fact_id"] for fact in by_id[identifier]["facts"]) for identifier in step.get("activity_ids", []) if identifier in by_id], key=canonical)})
    diagnoses = [{key: value for key, value in diagnosis.items() if key != "activity_id"} for diagnosis in (view or {}).get("summary", {}).get("current_diagnoses", [])]
    return {"activities": sorted(signature, key=canonical), "next_actions": sorted(actions, key=canonical), "tracks": sorted(tracks, key=canonical), "care_steps": sorted(steps, key=canonical), "current_diagnoses": sorted(diagnoses, key=canonical)}


def check_preservation(previous, current, preserve_keys):
    errors = []
    preserve = set(preserve_keys)
    current_facts = {fact["fact_id"]: fact for fact in facts(current)}
    current_activities = {fact["fact_id"]: activity["id"] for activity in activities(current) for fact in activity.get("facts", [])}
    for activity in activities(previous):
        members = [fact for fact in activity.get("facts", []) if fact.get("source_key") in preserve]
        for old in members:
            new = current_facts.get(old["fact_id"])
            if new is None or canonical(new) != canonical(old):
                errors.append(failure("independent_fact_not_preserved", "A fact from an unchanged independent source was lost or rewritten.", source_key=old.get("source_key"), fact_id=old.get("fact_id"), performed=old.get("status") in {"performed", "completed", "final"}))
            elif set(activity.get("source_keys", [])) <= preserve and current_activities[old["fact_id"]] != activity["id"]:
                errors.append(failure("unaffected_activity_identity_changed", "An unaffected card changed identity.", fact_id=old["fact_id"], old_activity_id=activity["id"], new_activity_id=current_activities[old["fact_id"]]))
    return errors


_STOP = set("a an and are as at be been being by can did do does for from had has have her his in into is it its may not of on or patient reported reports recorded she he that the their then there these they this to was were which with without according also known source record supplied documented states statement fact than when current previous".split())


def _tokens(value):
    return {token for token in re.findall(r"[a-z]+|\d+(?:\.\d+)?", str(value).casefold()) if token not in _STOP}


def _numbers(value):
    # ISO clocks follow the letter T; excluding digits after letters would
    # incorrectly drop e.g. 18:00 while accepting the same clock in prose.
    return {str(float(token)) for token in re.findall(r"\d+(?:\.\d+)?", str(value))}


def _normal(value):
    return " ".join(str(value).replace("\\n", " ").split()).casefold()


def _represented(fact):
    # Evidence is checked independently: quoting a whole source does not by
    # itself establish that its individual facts reached the displayed details.
    keys = ("text", "activity_name", "fact_type", "activity_type", "status", "occurred_at", "scheduled_start", "scheduled_end", "arrival_time", "performed_start", "performed_end", "explicit_id")
    return " ".join(str(fact.get(key, "")) for key in keys) + " " + " ".join(str(detail.get("value", "")) for detail in fact.get("details", []))


def _negative(value):
    return bool(re.search(r"\b(?:no|not|never|without|denies|denied|deny|negative|absent|unavailable|withdrawn|refuted)\b", str(value), re.I))


def match_ledger_fact(expected, extracted):
    """Conservative mechanical correspondence, with explicit unmatched output."""
    evidence = expected.get("evidence", {})
    quote = expected.get("exactQuote", evidence.get("quote"))
    if quote is not None:
        target = _normal(quote)
        candidates = [fact for fact in extracted if any(target in _normal(actual) or (_normal(actual) in target and len(_tokens(actual)) >= min(3, len(_tokens(quote)))) for actual in fact.get("evidence_quotes", []) + [d.get("evidence_quote", "") for d in fact.get("details", [])])]
        cited = " ".join(actual for fact in candidates for actual in fact.get("evidence_quotes", []) + [d.get("evidence_quote", "") for d in fact.get("details", [])])
        evidence_tokens = _tokens(quote)
        evidence_recall = len(evidence_tokens & _tokens(cited)) / max(1, len(evidence_tokens))
        rendered = " ".join(_represented(fact) for fact in candidates)
        expected_text = expected.get("fact", quote)
        expected_tokens = _tokens(expected_text)
        recall = len(expected_tokens & _tokens(rendered)) / max(1, len(expected_tokens))
        numbers_present = _numbers(expected_text) <= _numbers(rendered)
        negation_consistent = not _negative(expected_text) or _negative(rendered)
        covered = bool(candidates) and evidence_recall >= .85 and recall >= .35 and numbers_present and negation_consistent
        return {"covered": covered, "evidence_recall": round(evidence_recall, 3), "representation_recall": round(recall, 3), "numbers_present": numbers_present, "negation_consistent": negation_consistent, "matched_fact_ids": [fact.get("fact_id") for fact in candidates]}
    value = evidence.get("value")
    if value is None:
        return {"covered": None, "reason": "Unknown source field retained; checked separately for invented time values."}
    target = _normal(value if isinstance(value, str) else canonical(value))
    candidates = [fact for fact in extracted if target in _normal(_represented(fact)) and any(target in _normal(actual) for actual in fact.get("evidence_quotes", []) + [d.get("evidence_quote", "") for d in fact.get("details", [])])]
    return {"covered": bool(candidates), "matched_fact_ids": [fact.get("fact_id") for fact in candidates]}


def check_unknowns(source_key, ledger_facts, extracted):
    fields = {"scheduledStart": "scheduled_start", "scheduledEnd": "scheduled_end", "arrivalTime": "arrival_time", "performedStart": "performed_start", "performedEnd": "performed_end"}
    errors = []
    for entry in ledger_facts:
        evidence = entry.get("evidence", {})
        field_name = fields.get(evidence.get("pointer", "").removeprefix("/"))
        if entry.get("disposition") == "documented_unknown" and evidence.get("value") is None and field_name:
            if any(fact.get(field_name) is not None for fact in extracted):
                errors.append(failure("unknown_time_invented", "An explicitly unavailable source time became a definite generated time.", source_key=source_key, fact_id=entry.get("factId"), field=field_name))
    return errors


def fact_fingerprint(fact):
    return sha256(canonical({key: value for key, value in fact.items() if key != "fact_id"}).encode()).hexdigest()


def reviewed_correspondence(source, expected, extracted, extraction_metadata, review):
    """An evaluation-only review applies only to the exact inspected content."""
    if not review or review.get("disposition") not in {"equivalent", "source_metadata_equivalent"}:
        return None
    if review.get("source_payload_sha256") != sha256(canonical(source.sourcePayload).encode()).hexdigest():
        return {"accepted": False, "reason": "Source payload differs from the reviewed source."}
    if review.get("source_envelope_sha256") != sha256(canonical(source.model_dump(mode="json")).encode()).hexdigest():
        return {"accepted": False, "reason": "Source identity, revision or provenance differs from the reviewed source."}
    if review.get("ledger_fact_sha256") != sha256(canonical(expected).encode()).hexdigest():
        return {"accepted": False, "reason": "The separate ledger fact has changed since review."}
    by_id = {fact["fact_id"]: fact for fact in extracted}
    for reference in review.get("facts", []):
        actual = by_id.get(reference["fact_id"])
        if actual is None or fact_fingerprint(actual) != reference["sha256"]:
            return {"accepted": False, "reason": "The inspected generated fact is absent or changed."}
    metadata = review.get("extraction_metadata")
    if metadata is not None and metadata != extraction_metadata:
        return {"accepted": False, "reason": "The inspected extraction document classification has changed."}
    if not review.get("facts") and metadata is None:
        return {"accepted": False, "reason": "A review must identify its actual generated evidence."}
    if not review.get("reason", "").strip():
        return {"accepted": False, "reason": "A correspondence review requires an explanation."}
    return {"accepted": True, "disposition": review["disposition"], "reason": review["reason"], "review_type": "AI source/output correspondence review; not qualified clinical validation"}


class OfflineExtractor:
    """Enforce offline at the exact call boundary, even with configured keys."""
    def __init__(self, delegate):
        self.delegate = delegate
        self.missing = set()

    async def extract(self, source, patient_id=None):
        key = self.delegate.cache_key(source)
        cached = (self.delegate.cached_extraction(source)
                  if hasattr(self.delegate, "cached_extraction")
                  else self.delegate.cache.get_cached(key))
        if cached is None and structured_extraction(source) is None:
            self.missing.add(source.key)
            raise RuntimeError("Offline evaluation needs a populated extraction cache for source: " + source.key)
        return await self.delegate.extract(source, patient_id)

    async def close(self):
        # The caller owns the one shared provider client.
        return None


class RecordingExtractor:
    """Record the exact prepared answers the real service actually consumed."""
    def __init__(self, delegate, initial=None):
        self.delegate = delegate
        self.extractions = deepcopy(initial or {})

    async def extract(self, source, patient_id=None):
        extraction, metrics = await self.delegate.extract(source, patient_id)
        self.extractions[source.key] = extraction.model_dump(mode="json")
        return extraction, metrics


@dataclass
class Run:
    case_id: str
    run_id: str
    scenario: dict
    view: dict | None = None
    before_update: dict | None = None
    history: list[dict] = field(default_factory=list)
    current: list[dict] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    stale_probe: dict | None = None
    fork_states: dict = field(default_factory=dict, repr=False)
    extractions: dict = field(default_factory=dict, repr=False)


async def generate_run(case, run_id, deliveries, scenario, settings, extractor, output, catalog, *, initial_store=None, initial_steps=None, initial_extractions=None, capture_prefixes=None):
    store = initial_store if initial_store is not None else Store(":memory:")
    recorder = RecordingExtractor(extractor, initial_extractions)
    service = GeneratorService(settings, store=store, extractor=recorder)
    run = Run(case.id, run_id, scenario)
    run.steps = deepcopy(initial_steps or [])
    run.view = store.last_view(case.patient_id)
    run.errors = [dict(error, delivery_id=step["delivery_id"]) for step in run.steps for error in step.get("check_failures", [])]
    prefix = scenario.get("baselinePrefix", 0)
    previous_revision = store.revision(case.patient_id)
    run.before_update = deepcopy(run.view)
    offset = len(run.steps)
    for index, delivery in enumerate(deliveries[offset:], start=offset):
        if index == prefix:
            run.before_update = deepcopy(run.view)
            previous_revision = store.revision(case.patient_id)
        try:
            result = await service.ingest(case.request(delivery))
            run.view = result["pathway"]
            history = store.source_history(case.patient_id)
            current = store.current_sources(case.patient_id, include_inactive=True)
            errors = check_view(run.view, history, current, run.view["as_of"], catalog, extractions=recorder.extractions)
            run.errors.extend(dict(error, delivery_id=delivery["deliveryId"]) for error in errors)
            run.steps.append({"delivery_id": delivery["deliveryId"], "received_at": delivery["receivedAt"], "receipt": result["receipt"], "metrics": result["metrics"], "fact_count": len(facts(run.view)), "check_failures": errors})
            if run_id == "baseline":
                write_json(output / case.id / "baseline" / f"{index + 1:03d}.json", result)
            if index + 1 in (capture_prefixes or set()):
                run.fork_states[index + 1] = store.fork()
        except Exception as exc:
            run.errors.append(failure("generation_exception", settings.redact(str(exc))[:900], delivery_id=delivery["deliveryId"]))
            run.steps.append({"delivery_id": delivery["deliveryId"], "status": "failed"})
    run.history = store.source_history(case.patient_id)
    run.extractions = recorder.extractions
    run.current = [source.model_dump(mode="json") for source in store.current_sources(case.patient_id, include_inactive=True)]
    if scenario.get("processingSchedule") and run.view is not None and previous_revision is not None:
        newest = deepcopy(store.latest_view(case.patient_id))
        stale = deepcopy(run.before_update or {"tracks": [], "next_actions": []})
        accepted = store.save_view(case.patient_id, previous_revision, stale)
        unchanged = store.latest_view(case.patient_id) == newest
        run.stale_probe = {"old_revision": previous_revision, "new_revision": store.revision(case.patient_id), "stale_publication_accepted": accepted, "new_view_preserved": unchanged}
        if accepted or not unchanged:
            run.errors.append(failure("stale_view_published", "An older generation result overwrote the newer accepted pathway."))
    write_json(output / case.id / ("baseline-final.json" if run_id == "baseline" else run_id + ".json"), {"case_id": case.id, "run_id": run_id, "steps": run.steps, "pathway": run.view, "source_history": run.history, "stale_probe": run.stale_probe})
    store.close()
    return run


def evaluate_expectation(run, expected):
    errors = []
    head_keys = {source["key"] for source in run.current}
    expected_heads = set(expected["expectedCurrentKeys"])
    if head_keys != expected_heads:
        errors.append(failure("source_heads_differ", "Generated source heads differ from the separate scenario expectation.", missing=sorted(expected_heads - head_keys), unexpected=sorted(head_keys - expected_heads)))
    retained = {source["key"] for source in run.history}
    expected_retained = set(expected["expectedRetainedKeys"])
    if retained != expected_retained:
        errors.append(failure("retained_revisions_differ", "Immutable source history differs from the scenario expectation.", missing=sorted(expected_retained - retained), unexpected=sorted(retained - expected_retained)))
    actual_codes = {issue["code"] for issue in (run.view or {}).get("issues", [])}
    expected_codes = set(expected["expectedIssueCodes"])
    # The runtime adds explicit data-readiness information absent from the old
    # source-audit expectations. It is recorded, never silently discarded.
    informational = {"history_incomplete"}
    missing = expected_codes - actual_codes
    if missing:
        errors.append(failure("expected_issue_missing", "An expected unresolved source problem is not visible.", missing=sorted(missing)))
    unexpected = actual_codes - expected_codes - informational
    if unexpected:
        errors.append(failure("unexpected_generated_issue", "Generation has additional unresolved problems.", unexpected=sorted(unexpected)))
    active_keys = {source["key"] for source in run.current if source["operation"] != "retract"}
    preserve = {key for check in expected.get("patientViewChecks", []) for key in check.get("preserveKeys", [])} & active_keys
    if run.before_update:
        errors.extend(check_preservation(run.before_update, run.view, preserve))
    if run.scenario.get("kind") == "wrong_patient_record_withdrawn":
        withdrawn = {source["key"] for source in run.current if source["operation"] == "retract"}
        identities = {tuple(source["identity"][key] for key in ("systemId", "sourcePatientId", "recordId")) for source in run.current if source["key"] in withdrawn}
        old_keys = {source["key"] for source in run.history if tuple(source["identity"][key] for key in ("systemId", "sourcePatientId", "recordId")) in identities}
        for activity in activities(run.view):
            content = canonical(activity.get("history", []))
            if any('"' + key + '"' in content for key in old_keys):
                errors.append(failure("wrong_patient_history_exposed", "A surviving patient card retains historical content from the misattributed record.", activity_id=activity["id"]))
    # Source clocks and the accepted lineage control booking values. Each
    # explicit structured appointment must retain its own exact unknowns/times.
    by_source = defaultdict(list)
    for fact in facts(run.view):
        by_source[fact.get("source_key")].append(fact)
    for source in run.current:
        payload = source["sourcePayload"]
        if source["operation"] == "retract" or payload.get("recordType") != "HospitalArrangement":
            continue
        source_facts = by_source[source["key"]]
        for field_name, fact_field in (("scheduledStart", "scheduled_start"), ("scheduledEnd", "scheduled_end"), ("arrivalTime", "arrival_time"), ("performedStart", "performed_start"), ("performedEnd", "performed_end")):
            if payload.get(field_name) is not None and not any(fact.get(fact_field) == payload[field_name] for fact in source_facts):
                errors.append(failure("arrangement_value_lost", "A current arrangement's explicit time is missing or changed.", source_key=source["key"], field=field_name, expected=payload[field_name]))
        if payload.get("status") == "cancelled":
            for activity in activities(run.view):
                if source["key"] in activity.get("source_keys", []) and source["key"] in activity.get("status_source_keys", []) and activity.get("status") != "cancelled":
                    errors.append(failure("cancelled_booking_changed_to_completion", "A cancellation controls a card whose status is not cancelled.", source_key=source["key"], activity_id=activity["id"]))
        related = {link.get("recordKey") for link in source.get("links", []) if link.get("relation") == "corroborates-same-arrangement"}
        old_starts = {old["sourcePayload"].get("scheduledStart") for old in run.history if old["identity"] == source["identity"] and old["revisionId"] != source["revisionId"]}
        if payload.get("status") in {"completed", "cancelled", "stopped"}:
            old_starts.add(payload.get("scheduledStart"))
        else:
            old_starts.discard(payload.get("scheduledStart"))
        old_starts.discard(None)
        for action in (run.view or {}).get("next_actions", []):
            if set(action.get("source_keys", [])) & related and action.get("scheduled_start") in old_starts:
                errors.append(failure("superseded_arrangement_action", "The generated next actions retain an explicitly superseded arrangement time.", source_key=source["key"], obsolete_time=action["scheduled_start"], action_fact_id=action.get("fact_id")))
    return errors, {"expected_issue_codes": sorted(expected_codes), "actual_issue_codes": sorted(actual_codes), "additional_readiness_codes": sorted(actual_codes & informational)}


def ledger_inventory(case):
    """Called only after generation; never available to the extractor."""
    package = read_json(case.path)
    supplemental = read_json(case.path.with_name(case.id + ".coverage.json"))
    base_path = (case.path.parent / package["baseFixturePath"]).resolve()
    base = read_json(base_path.parent / "coverage" / (base_path.stem + ".coverage.json"))
    base_records = {row["sourceRecordId"]: row for row in base["sourceRecords"]}
    result = {}
    for row in supplemental["records"]:
        key = row["recordKey"]
        if row["basis"] == "base_coverage_ledger":
            payload = case.records[key].sourcePayload
            origin = base_records.get(payload.get("sourceRecordId"), base_records.get(payload.get("id")))
            if origin is None:
                raise ValueError("No base fact ledger resolves source " + key)
            result[key] = origin["facts"]
        else:
            result[key] = row["facts"]
    return result


async def evaluate_coverage(case, runs, cache_store, extractor, reviews=None):
    ledger = ledger_inventory(case)
    accepted = {row["key"] for run in runs for row in run.history}
    rows, errors = [], []
    total, covered, automatic, reviewed = 0, 0, 0, 0
    for key in sorted(accepted):
        source = case.records[key]
        if source.operation == "retract":
            rows.append({"source_key": key, "operation": "retract", "coverage": "withdrawal_is_not_current_clinical_content"})
            continue
        try:
            prepared, _ = await extractor.extract(source, case.patient_id)
            extracted = prepared.model_dump(mode="json")["facts"]
            extraction_metadata = {"document_kind": prepared.document_kind, "title": prepared.title}
        except Exception:
            extracted = []
            extraction_metadata = {}
        for index, fact in enumerate(extracted):
            fact["fact_id"] = "fact-" + sha256(canonical([source.identity.token(), source.revisionId, index, clinical_fact_identity(fact)]).encode()).hexdigest()[:20]
        if not extracted:
            errors.append(failure("source_extraction_unavailable_for_coverage", "No persisted extraction is available for an accepted source.", source_key=key))
        checks = []
        for entry in ledger.get(key, []):
            disposition = entry.get("disposition")
            if disposition not in {"projected", "pathway_fact"}:
                continue
            total += 1
            match = match_ledger_fact(entry, extracted)
            match["mechanical_covered"] = match["covered"]
            if match["covered"]:
                automatic += 1
            else:
                review = (reviews or {}).get((case.id, key, entry["factId"]))
                outcome = reviewed_correspondence(source, entry, extracted, extraction_metadata, review)
                if outcome:
                    match["correspondence_review"] = outcome
                    if outcome["accepted"]:
                        match["covered"] = True
                        match["matched_fact_ids"] = [reference["fact_id"] for reference in review.get("facts", [])]
                        reviewed += 1
            if match["covered"]:
                covered += 1
            else:
                errors.append(failure("source_fact_coverage_gap", "A pathway-relevant ledger fact has no adequate generated fact/evidence correspondence.", source_key=key, ledger_fact_id=entry["factId"], evidence=entry.get("exactQuote", entry.get("evidence")), match=match))
            checks.append({"ledger_fact_id": entry["factId"], **match})
        errors.extend(check_unknowns(key, ledger.get(key, []), extracted))
        rows.append({"source_key": key, "generated_fact_count": len(extracted), "extraction_metadata": extraction_metadata, "ledger_fact_checks": checks})
    return {"method": "Exact source evidence correspondence, structured values, numeric anchors and displayed fact/detail wording. Individually recorded AI correspondence reviews may resolve split or synonymous wording only for the exact inspected source, ledger fact and generated fact fingerprints. These checks do not establish clinical completeness or qualified review.", "pathway_relevant_ledger_facts": total, "covered": covered, "automatic_covered": automatic, "ai_reviewed_correspondences": reviewed, "uncovered": total - covered, "records": rows}, errors


def usage_report(calls, settings):
    model_calls = [call for call in calls if call.get("mode") == "model"]
    provider = urlsplit(settings.api_base_url).hostname or "not_configured"
    return {"configured_model": settings.model, "provider_host": provider,
        "prompt_version": PROMPT_VERSION, "schema_version": SCHEMA_VERSION,
        "preparation_version": PREPARATION_VERSION, "structured_version": STRUCTURED_VERSION,
        "presentation_version": PRESENTATION_VERSION,
        "model_api_attempts": len(model_calls), "successful_attempts": sum(call.get("status") == "completed" for call in model_calls),
        "failed_attempts": sum(call.get("status") == "failed" for call in model_calls),
        "prompt_tokens": sum(call.get("prompt_tokens", 0) for call in model_calls),
        "completion_tokens": sum(call.get("completion_tokens", 0) for call in model_calls),
        "total_tokens": sum(call.get("total_tokens", call.get("prompt_tokens", 0) + call.get("completion_tokens", 0)) for call in model_calls),
        "provider_seconds": round(sum(call.get("seconds", 0) for call in model_calls), 3),
        "unreported_usage_attempts": sum(call.get("usage_reported") is False or ("prompt_tokens" not in call and "completion_tokens" not in call) for call in model_calls),
        "response_models": sorted({call.get("response_model", call.get("model", settings.model)) for call in model_calls}),
        "cost": None, "currency": None, "cost_reason": "Provider pricing is not configured or verified; token counts are not a monetary estimate."}


async def evaluate(settings, output, *, live=False, selected_cases=None):
    started = time.perf_counter()
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    cases = load_cases()
    if selected_cases:
        cases = {key: cases[key] for key in selected_cases}
    cache = Store(settings.database)
    delegate = Extractor(settings, cache)
    extractor = delegate if live else OfflineExtractor(delegate)
    catalog_package = read_json(ROOT / "data" / "knowledge" / "catalog-v0.2.json")
    catalog_sources = {entry["sourceId"]: entry for entry in catalog_package["sources"]}
    catalog = {entry["knowledgeId"]: {**entry, "source": catalog_sources[entry["sourceId"]], "catalogId": catalog_package["catalogId"], "catalogVersion": catalog_package["version"]} for entry in catalog_package["entries"]}
    previous_call_ids = {call["id"] for call in cache.get_calls()}
    generated = {}
    try:
        # First generate solely from source input. Evaluation answers are loaded
        # only after this entire phase has ended.
        for case in cases.values():
            prefixes = {scenario.get("baselinePrefix", 0) for scenario in case.scenarios.values()} - {0}
            baseline = await generate_run(case, "baseline", case.baseline, {}, settings, extractor, output, catalog, capture_prefixes=prefixes)
            runs = [baseline]
            for identifier, scenario in case.scenarios.items():
                prefix = scenario.get("baselinePrefix", 0)
                fork = baseline.fork_states[prefix].fork() if prefix in baseline.fork_states else None
                runs.append(await generate_run(case, identifier, case.scenario_deliveries(identifier), scenario, settings, extractor, output, catalog,
                    initial_store=fork, initial_steps=baseline.steps[:prefix] if fork is not None else None,
                    initial_extractions=baseline.extractions if fork is not None else None))
            for state in baseline.fork_states.values():
                state.close()
            baseline.fork_states.clear()
            generated[case.id] = runs
        errors, summaries, coverages, equivalences = [], [], {}, []
        review_path = output / "coverage-correspondence-review.json"
        review_package = read_json(review_path) if review_path.exists() else {}
        reviews = {(row["case_id"], row["source_key"], row["ledger_fact_id"]): row for row in review_package.get("reviews", [])}
        for case in cases.values():
            expected_package = read_json(case.path.with_name(case.id + ".expectations.json"))
            expected = {row["scenarioId"]: row for row in expected_package["scenarios"]}
            runs = generated[case.id]
            for run in runs:
                run_errors = list(run.errors)
                comparison = {}
                if run.run_id != "baseline":
                    extra, comparison = evaluate_expectation(run, expected[run.run_id])
                    run_errors.extend(extra)
                errors.extend(dict(error, case_id=case.id, run_id=run.run_id) for error in run_errors)
                summaries.append({"case_id": case.id, "run_id": run.run_id, "kind": run.scenario.get("kind", "baseline"), "status": "passed" if not run_errors else "failed", "delivery_count": len(run.steps), "final_fact_count": len(facts(run.view)), "failures": run_errors, "issue_comparison": comparison, "stale_probe": run.stale_probe})
            groups = defaultdict(list)
            for run in runs:
                if run.scenario.get("equivalenceGroup"):
                    groups[run.scenario["equivalenceGroup"]].append(run)
            for group, members in groups.items():
                signatures = [semantic_signature(run.view) for run in members]
                equal = all(signature == signatures[0] for signature in signatures[1:])
                equivalences.append({"case_id": case.id, "group": group, "runs": [run.run_id for run in members], "equivalent": equal})
                if not equal:
                    errors.append(failure("batch_incremental_semantics_differ", "The same current source revisions produced different supported facts, statuses, times or knowledge entries.", case_id=case.id, group=group))
            coverage, coverage_errors = await evaluate_coverage(case, runs, cache, extractor, reviews)
            coverages[case.id] = {key: value for key, value in coverage.items() if key != "records"}
            write_json(output / case.id / "fact-coverage.json", coverage)
            errors.extend(dict(error, case_id=case.id) for error in coverage_errors)
        all_calls = cache.get_calls()
        new_calls = [call for call in all_calls if call["id"] not in previous_call_ids]
        artifact_hashes = {}
        for case in cases.values():
            package = read_json(case.path)
            base = (case.path.parent / package["baseFixturePath"]).resolve()
            artifact_hashes[case.id] = {
                "source_package": artifact_digest(case.path), "base_source_fixture": artifact_digest(base),
                "scenario_expectations": artifact_digest(case.path.with_name(case.id + ".expectations.json")),
                "supplemental_coverage": artifact_digest(case.path.with_name(case.id + ".coverage.json")),
                "base_coverage": artifact_digest(base.parent / "coverage" / (base.stem + ".coverage.json")),
            }
        report = {"format_version": "1.0", "generated_at": datetime.now(timezone.utc).isoformat(), "mode": "live" if live else "offline_cache_only",
            "status": "passed" if not errors else "failed", "clinical_acceptance": "not_established",
            "limitations": ["Automated source/quote matching does not establish clinical completeness, clinical validation or equivalence to a named hospital record.", "Natural-language authored patient-view expectations still require a qualified source-to-pathway review; this report checks their machine-checkable source, preservation, identity and time requirements.", "No general medical explanations are generated; knowledge entries must match the maintained catalog."],
            "case_count": len(cases), "baseline_delivery_count": sum(len(case.baseline) for case in cases.values()), "scenario_count": sum(len(case.scenarios) for case in cases.values()),
            "seconds": round(time.perf_counter() - started, 3), "runs": summaries, "semantic_equivalence": equivalences,
            "coverage": coverages, "failure_count": len(errors), "failure_codes": dict(Counter(error["code"] for error in errors)), "failures": errors,
            "missing_cached_sources": sorted(extractor.missing) if isinstance(extractor, OfflineExtractor) else [],
            "artifact_hashes": artifact_hashes, "knowledge_catalog": artifact_digest(ROOT / "data" / "knowledge" / "catalog-v0.2.json"),
            "correspondence_review": artifact_digest(review_path) if review_path.exists() else None,
            "evaluation_usage": usage_report(new_calls, settings), "cached_source_generation_usage": usage_report(all_calls, settings)}
        write_json(output / "report.json", report)
        return report
    finally:
        await delegate.close()
        cache.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate actual patient-pathway generation against separate source/evidence expectations.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Use existing model extractions only (default); never call the provider.")
    mode.add_argument("--live", action="store_true", help="Allow uncached source extraction through the configured model API.")
    parser.add_argument("--case", choices=("influenza", "type1-diabetes"), action="append", dest="cases")
    parser.add_argument("--output", type=Path, default=ROOT / "output" / "generator-evaluation")
    parser.add_argument("--database", type=Path, help="Extraction-cache database; defaults to configured PATHWAY_DATABASE.")
    args = parser.parse_args(argv)
    settings = Settings.load()
    if args.database:
        from dataclasses import replace
        settings = replace(settings, database=args.database.resolve())
    try:
        report = asyncio.run(evaluate(settings, args.output, live=args.live, selected_cases=args.cases))
    except Exception as exc:
        message = settings.redact(str(exc))[:900]
        write_json(args.output / "report.json", {"status": "failed", "evaluation_completed": False, "clinical_acceptance": "not_established", "failure_count": 1, "failures": [failure("evaluation_exception", message)]})
        print("Generator evaluation failed: " + message, file=sys.stderr)
        return 2
    print(json.dumps({"status": report["status"], "scenarios": report["scenario_count"], "failures": report["failure_count"], "missing_cached_sources": len(report["missing_cached_sources"]), "report": str((args.output / "report.json").resolve())}, ensure_ascii=False))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
