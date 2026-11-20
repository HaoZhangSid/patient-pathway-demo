"""Offline safety boundaries for source-recorded instruction applicability.

These unfamiliar fixtures verify scope and publication behavior, not clinical
plausibility or completeness of either synthetic patient case.
"""
from contextlib import ExitStack
from copy import deepcopy
import importlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from pathway_generator.config import Settings
from pathway_generator.extraction import (
    ExtractionError, Extractor, ScopeSupplement, SourceScopeSupplement, prepare_extraction, validate_extraction,
)
from pathway_generator.instruction_applicability import (
    annotate_applicability, current_patient_item, fact_is_current_patient_task,
    item_applicability, recorded_patient_item,
)
from pathway_generator.knowledge_admin import DraftStore
from pathway_generator.models import BoundFact, Extraction, Fact, IngestRequest, SourceEnvelope
from pathway_generator.presentation import add_care_steps
from pathway_generator.projection import build_pathway
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


WHEN = "2026-05-20T08:00:00+03:00"
LATER = "2026-05-20T09:30:00+03:00"
AS_OF = "2026-05-20T12:00:00+03:00"
SNAPSHOT = {
    "snapshot_id": "offline-scope-test",
    "links": {"version": "offline", "catalogId": "offline", "sources": [], "entries": []},
    "explanations": {"catalogId": "patient-explanations", "version": "offline", "entries": [], "sources": []},
}
INSTRUCTION = "Record your comfort score every thirty minutes during infusion observation, event observation-1."
SCOPE_END = "Infusion observation, event observation-1, has ended."


def scope(kind="event", text=INSTRUCTION, **changes):
    result = {"kind": kind, "text": text, "evidence_quotes": [text]}
    if kind == "event":
        result.update(reference_id="observation-1", stage="infusion observation")
    result.update(changes)
    return result


def transition(kind="scope_ended", text=SCOPE_END, **changes):
    result = {"kind": kind, "scope_kind": "event", "reference_id": "observation-1",
              "stage": "infusion observation", "text": text, "evidence_quotes": [text]}
    result.update(changes)
    return result


def source(key="order", text=INSTRUCTION, **changes):
    result = dict(key=key, identity={"systemId": "offline-clinic", "sourcePatientId": "local-p", "recordId": key},
                  revisionId="r1", operation="create", organizationId="offline-clinic", unitId="day-unit",
                  authorRole="nurse", authoredAt=WHEN, clinicalTime=WHEN,
                  sourcePayload={"content": text, "encounterId": "encounter-1", "conditionEpisodeId": "episode-1"})
    result.update(changes)
    return SourceEnvelope(**result)


def clinical_fact(text=INSTRUCTION, **changes):
    result = dict(fact_type="instruction", activity_type="care", activity_name="Comfort score monitoring",
                  care_track="unfamiliar-care", phase="treatment", status="ordered", text=text,
                  evidence_quotes=[text], patient_action=True, responsible_party="patient", episode_id="episode-1")
    result.update(changes)
    return Fact(**result)


def fact_row(identifier="instruction", *, source_key="order", text=INSTRUCTION, **changes):
    bound = {name: changes.pop(name) for name in list(changes) if name in {
        "authored_at", "clinical_time", "received_at", "encounter_id", "source_revision", "source_identity", "source_links"}}
    result = clinical_fact(text, **changes).model_dump()
    result.update(fact_id=identifier, source_key=source_key, source_revision="r1",
                  source_identity=("offline-clinic", "local-p", source_key), organization_id="offline-clinic",
                  author_role="nurse", authored_at=WHEN, clinical_time=WHEN, received_at=WHEN,
                  encounter_id="encounter-1", source_links=[])
    result.update(bound)
    return result


def ending(identifier="ending", **changes):
    values = dict(source_key="end-record", text=SCOPE_END, fact_type="care_transition", status="completed",
                  patient_action=False, responsible_party="care_team", authored_at=LATER, clinical_time=LATER,
                  scope_transition=transition())
    values.update(changes)
    return fact_row(identifier, **values)


def activity(identifier="monitoring", facts=None):
    facts = facts if facts is not None else [fact_row(instruction_scope=scope())]
    first = facts[0]
    return {"id": identifier, "title": first["activity_name"], "track_id": "unfamiliar-care",
            "activity_type": first["activity_type"], "phase": first["phase"], "status": first["status"],
            "clinical_time": first["clinical_time"], "text": first["text"],
            "source_keys": list(dict.fromkeys(row["source_key"] for row in facts)), "facts": facts}


def all_activities(view):
    return [row for track in view["tracks"] for row in track["activities"]]


def by_fact(view, identifier):
    return next(row for row in all_activities(view) if any(f["fact_id"] == identifier for f in row["facts"]))


def applicability(activities, identifier="instruction"):
    return next(row["instruction_applicability"][identifier] for row in activities
                if identifier in row.get("instruction_applicability", {}))


def project(rows, sources, *, as_of=AS_OF, version=1, previous=None):
    view = build_pathway("technical-patient", [BoundFact.model_validate(row) for row in rows], sources,
                         as_of=as_of, version=version, previous=previous, knowledge_snapshot=SNAPSHOT)
    return add_care_steps(view, SNAPSHOT)


class ScriptedExtractor:
    """Deliberately not an Extractor subclass: no model or wording calls."""
    def __init__(self, facts_by_source=None):
        self.facts_by_source = facts_by_source or {}

    async def extract(self, record, patient_id=None):
        return Extraction(document_kind="Offline test note", title=record.key,
                          facts=deepcopy(self.facts_by_source[record.key])), {"mode": "offline", "cache_hit": True}

    async def close(self):
        pass


class InstructionApplicabilityTests(unittest.TestCase):
    def test_scope_end_changes_only_derived_applicability_and_keeps_evidence(self):
        rows = [activity(), activity("transition", [ending()])]
        original = deepcopy(rows)
        annotate_applicability(rows, AS_OF)
        state = applicability(rows)
        self.assertEqual(state["state"], "ended")
        self.assertEqual(state["fact_ids"], ["ending"])
        self.assertEqual(state["source_keys"], ["end-record"])
        self.assertEqual(state["scope_text"], INSTRUCTION)
        derived = {"instruction_applicability", "record_roles", "source_positions", "schedule_role", "schedule_role_basis"}
        self.assertEqual([{k: v for k, v in row.items() if k not in derived} for row in rows], original)
        self.assertEqual(rows[0]["facts"][0]["status"], "ordered")

    def test_same_source_temporary_and_ongoing_instructions_stay_independent(self):
        basal = fact_row("basal", text="Continue your usual basal insulin each day.", activity_type="medication",
                         instruction_scope=scope("ongoing", "Continue your usual basal insulin each day."))
        rows = [activity(facts=[fact_row(instruction_scope=scope()), basal]), activity("transition", [ending()])]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows)["state"], "ended")
        self.assertEqual(applicability(rows, "basal")["state"], "current")
        self.assertTrue(fact_is_current_patient_task(basal, applicability(rows, "basal")))
        self.assertEqual(basal["status"], "ordered")

    def test_wrong_reference_or_context_does_not_close_the_instruction(self):
        variants = [
            ending(scope_transition=transition(reference_id="observation-2")),
            ending(encounter_id="encounter-2"), ending(episode_id="episode-2"),
            ending(scope_transition=transition(scope_kind="episode", reference_id="episode-1")),
        ]
        for other in variants:
            with self.subTest(other=other):
                rows = [activity(), activity("transition", [other])]
                annotate_applicability(rows, AS_OF)
                self.assertNotEqual(applicability(rows)["state"], "ended")
                self.assertEqual(applicability(rows)["source_keys"], [])

    def test_episode_end_does_not_close_unlinked_unknown_instruction(self):
        wound = fact_row("wound-care", text="Do not soak the wound.",
                         activity_name="Wound protection", instruction_scope=scope("unknown", "Do not soak the wound."))
        closure_text = "The wound-care team documented the acute foot-wound episode as resolved."
        closure = ending("episode-ended", text=closure_text, authored_at=LATER, clinical_time=LATER,
            activity_name="Acute foot-wound episode resolution", episode_id="episode-1",
            scope_transition=transition(text=closure_text, scope_kind="episode", reference_id="episode-1", stage=None))
        rows = [activity("wound", [wound]), activity("closure", [closure])]

        annotate_applicability(rows, WHEN)
        self.assertEqual(applicability(rows, "wound-care")["state"], "unknown")
        self.assertEqual(applicability(rows, "wound-care")["source_keys"], [])

        annotate_applicability(rows, AS_OF)
        state = applicability(rows, "wound-care")
        self.assertEqual(state["state"], "unknown")
        self.assertEqual(state["reason"], "recorded_scope_uncertain")
        self.assertEqual(state["fact_ids"], [])
        self.assertEqual(state["source_keys"], [])
        self.assertEqual(wound["instruction_scope"]["kind"], "unknown")
        self.assertEqual(wound["status"], "ordered")

    def test_explicit_plan_link_ends_only_the_matching_instruction(self):
        offloading_text = "Use the shoe whenever standing or walking; limit walking to essential short distances, use heel weight-bearing as demonstrated, and do not walk barefoot."
        dressing_text = "Do not soak the wound."
        closure_text = "The wound-care team ended the temporary off-loading plan."
        source_row = source("wound-plan-source", offloading_text + " " + dressing_text,
            authoredAt="2025-10-08T12:50:00+03:00", clinicalTime="2025-10-08T12:50:00+03:00")
        end_source = source("end-record", closure_text,
            authoredAt="2025-11-14T09:00:00+02:00", clinicalTime="2025-11-14T09:00:00+02:00",
            sourcePayload={"content": closure_text, "encounterId": "encounter-2", "conditionEpisodeId": "episode-1"},
            links=[{"relation": "ends-instruction", "recordKey": source_row.key,
                    "targetText": "Use the shoe whenever standing or walking"}])
        offloading = fact_row("offloading", source_key=source_row.key, text=offloading_text,
            activity_name="Off-loading instruction", instruction_scope=scope("ongoing", offloading_text),
            authored_at="2025-10-08T12:50:00+03:00", clinical_time="2025-10-08T12:50:00+03:00",
            received_at="2025-10-08T13:05:00+03:00")
        dressing = fact_row("dressing", source_key=source_row.key, text=dressing_text,
            activity_name="Wound protection", instruction_scope=scope("unknown", dressing_text),
            authored_at="2025-10-08T12:50:00+03:00", clinical_time="2025-10-08T12:50:00+03:00",
            received_at="2025-10-08T13:05:00+03:00")
        ended = ending("episode-ended", source_key=end_source.key, text=closure_text,
            episode_id="episode-1", encounter_id="encounter-2",
            authored_at="2025-11-14T09:00:00+02:00", clinical_time="2025-11-14T09:00:00+02:00",
            received_at="2025-11-14T09:15:00+02:00",
            activity_name="Acute foot-wound episode outcome",
            scope_transition=transition(text=closure_text, scope_kind="episode", reference_id="episode-1", stage=None),
            source_links=end_source.links)
        rows = [activity("offloading", [offloading]), activity("dressing", [dressing]),
                activity("closure", [ended])]

        annotate_applicability(rows, "2025-11-13T15:15:00+02:00")
        self.assertEqual(applicability(rows, "offloading")["state"], "current")
        annotate_applicability(rows, "2025-11-14T09:15:00+02:00")
        closed = applicability(rows, "offloading")
        self.assertEqual(closed["state"], "ended")
        self.assertEqual(closed["reason"], "recorded_instruction_ended")
        self.assertEqual(closed["source_keys"], ["end-record"])
        self.assertEqual(applicability(rows, "dressing")["state"], "unknown")
        self.assertEqual(offloading["status"], "ordered")
        self.assertEqual(dressing["status"], "ordered")
        view = project([offloading, dressing, ended], [source_row, end_source],
                       as_of="2025-11-14T09:15:00+02:00")
        journey = [event for track in view["tracks"] for event in track.get("journey", [])]
        instruction_event = next(event for event in journey
                                 if {"offloading", "dressing"}.issubset(set(event.get("fact_ids", []))))
        self.assertEqual(instruction_event["status_label"], "Earlier care record")
        labels = {fact_id: highlight["status_label"] for highlight in instruction_event["highlights"]
                  for fact_id in highlight.get("fact_ids", [])}
        self.assertEqual(labels["offloading"], "No longer current")
        self.assertEqual(labels["dressing"], "Timing unclear")

    def test_explicit_link_can_end_a_conditional_instruction_without_closing_other_care(self):
        offloading_text = "Wear the off-loading shoe whenever standing or walking."
        closure_text = "The wound-care team ended the temporary off-loading plan."
        plan_source = source("wound-plan", offloading_text,
            authoredAt="2025-10-08T12:50:00+03:00", clinicalTime="2025-10-08T12:50:00+03:00")
        end_source = source("end-record", closure_text,
            authoredAt="2025-11-14T09:00:00+02:00", clinicalTime="2025-11-14T09:00:00+02:00",
            sourcePayload={"content": closure_text, "encounterId": "encounter-2", "conditionEpisodeId": "episode-1"},
            links=[{"relation": "ends-instruction", "recordKey": plan_source.key,
                    "targetText": "Wear the off-loading shoe whenever standing or walking"}])
        shoe = fact_row("shoe", source_key=plan_source.key, text=offloading_text,
            instruction_scope=scope("condition", offloading_text, condition="whenever standing or walking",
                context_basis="standalone_condition", context_evidence=[offloading_text]),
            authored_at="2025-10-08T12:50:00+03:00", clinical_time="2025-10-08T12:50:00+03:00")
        no_soak = fact_row("no-soak", source_key=plan_source.key, text="Do not soak the wound.",
            instruction_scope=scope("unknown", "Do not soak the wound."),
            authored_at="2025-10-08T12:50:00+03:00", clinical_time="2025-10-08T12:50:00+03:00")
        diabetes = fact_row("diabetes-plan", source_key="diabetes-plan", text="Continue the usual insulin pump plan.",
            activity_type="medication", care_track="long-term-diabetes", episode_id="episode-type1-diabetes-001",
            instruction_scope=scope("ongoing", "Continue the usual insulin pump plan."),
            authored_at="2025-03-04T09:00:00+02:00", clinical_time="2025-03-04T09:00:00+02:00")
        ended = ending("episode-ended", source_key=end_source.key, text=closure_text,
            episode_id="episode-1", encounter_id="encounter-2",
            authored_at="2025-11-14T09:00:00+02:00", clinical_time="2025-11-14T09:00:00+02:00",
            source_links=end_source.links,
            scope_transition=transition(text=closure_text, scope_kind="episode", reference_id="episode-1", stage=None))
        rows = [activity("shoe", [shoe]), activity("no-soak", [no_soak]),
                activity("diabetes", [diabetes]), activity("closure", [ended])]

        annotate_applicability(rows, "2025-11-13T15:15:00+02:00")
        self.assertEqual(applicability(rows, "shoe")["state"], "conditional")
        annotate_applicability(rows, "2025-11-14T09:15:00+02:00")

        shoe_state = applicability(rows, "shoe")
        self.assertEqual(shoe_state["state"], "ended")
        self.assertEqual(shoe_state["reason"], "recorded_instruction_ended")
        self.assertEqual(shoe_state["source_keys"], ["end-record"])
        self.assertEqual(applicability(rows, "no-soak")["state"], "unknown")
        self.assertEqual(applicability(rows, "diabetes-plan")["state"], "current")
        self.assertEqual(shoe["status"], "ordered")
        self.assertEqual(no_soak["status"], "ordered")

    def test_ambiguous_repeated_source_text_does_not_close_two_instructions(self):
        repeated = "Keep the foot dry until the next review."
        closure_text = "The wound-care team ended this temporary plan."
        source_row = source("repeated-plan", repeated, authoredAt="2025-10-08T12:50:00+03:00",
            clinicalTime="2025-10-08T12:50:00+03:00")
        end_source = source("end-record", closure_text, authoredAt="2025-11-14T09:00:00+02:00",
            clinicalTime="2025-11-14T09:00:00+02:00",
            sourcePayload={"content": closure_text, "encounterId": "encounter-2", "conditionEpisodeId": "episode-1"},
            links=[{"relation": "ends-instruction", "recordKey": source_row.key, "targetText": repeated}])
        first = fact_row("instruction-a", source_key=source_row.key, text=repeated,
            instruction_scope=scope("unknown", repeated), authored_at="2025-10-08T12:50:00+03:00",
            clinical_time="2025-10-08T12:50:00+03:00")
        second = fact_row("instruction-b", source_key=source_row.key, text=repeated,
            activity_name="A separate foot-care note", instruction_scope=scope("unknown", repeated),
            authored_at="2025-10-08T12:50:00+03:00", clinical_time="2025-10-08T12:50:00+03:00")
        ended = ending("episode-ended", source_key=end_source.key, text=closure_text, episode_id="episode-1",
            encounter_id="encounter-2", authored_at="2025-11-14T09:00:00+02:00",
            clinical_time="2025-11-14T09:00:00+02:00", source_links=end_source.links,
            scope_transition=transition(text=closure_text, scope_kind="episode", reference_id="episode-1", stage=None))
        rows = [activity("first", [first]), activity("second", [second]), activity("closure", [ended])]
        annotate_applicability(rows, "2025-11-14T09:15:00+02:00")
        self.assertEqual(applicability(rows, "instruction-a")["state"], "unknown")
        self.assertEqual(applicability(rows, "instruction-b")["state"], "unknown")

    def test_episode_end_does_not_close_medicine_or_conditional_instructions(self):
        closure_text = "The wound-care team documented the acute foot-wound episode as resolved."
        closure = ending("episode-ended", text=closure_text, authored_at=LATER, clinical_time=LATER,
            episode_id="episode-1",
            scope_transition=transition(text=closure_text, scope_kind="episode", reference_id="episode-1", stage=None))
        medicine = fact_row("medicine", text="Use the recorded medicine plan.", fact_type="instruction",
            activity_type="medication", episode_id="episode-1",
            instruction_scope=scope("unknown", "Use the recorded medicine plan."))
        conditional_text = "If the wound becomes wet, contact the care team."
        conditional = fact_row("conditional-care", text=conditional_text, status="conditional",
            activity_name="Conditional wound care", instruction_scope=scope("condition", conditional_text,
                condition=conditional_text, context_basis="standalone_condition",
                context_evidence=[conditional_text]))
        unrelated = fact_row("unrelated-care", text="Continue the separately recorded home-care plan.",
            activity_name="Home-care plan", care_track="routine-home-care",
            instruction_scope=scope("unknown", "Continue the separately recorded home-care plan."))
        rows = [activity("medicine", [medicine]), activity("conditional", [conditional]),
                activity("unrelated", [unrelated]),
                activity("closure", [closure])]

        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows, "medicine")["state"], "unknown")
        self.assertEqual(applicability(rows, "conditional-care")["state"], "conditional")
        self.assertEqual(applicability(rows, "unrelated-care")["state"], "unknown")

    def test_unlinked_closed_episode_instruction_stays_uncertain_and_is_not_a_patient_task(self):
        wound_text = "Do not soak the wound."
        closure_text = "The wound-care team documented the acute foot-wound episode as resolved."
        wound_source = source("wound-source", wound_text)
        end_source = source("end-record", closure_text, authoredAt=LATER, clinicalTime=LATER,
            sourcePayload={"content": closure_text, "encounterId": "encounter-2", "conditionEpisodeId": "episode-1"})
        wound = fact_row("wound-care", source_key=wound_source.key, text=wound_text,
            activity_name="Wound protection", instruction_scope=scope("unknown", wound_text))
        closure = ending("episode-ended", source_key=end_source.key, text=closure_text,
            episode_id="episode-1", encounter_id="encounter-2",
            activity_name="Acute foot-wound episode outcome",
            scope_transition=transition(text=closure_text, scope_kind="episode", reference_id="episode-1", stage=None))

        after = project([wound, closure], [wound_source, end_source], as_of=AS_OF)
        recorded = by_fact(after, "wound-care")["facts"][0]
        self.assertEqual(recorded["status"], "ordered")
        state = by_fact(after, "wound-care")["instruction_applicability"]["wound-care"]
        self.assertEqual(state["state"], "unknown")
        self.assertEqual(state["fact_ids"], [])
        self.assertEqual(state["source_keys"], [])
        self.assertFalse(any("wound-care" in item.get("fact_ids", [])
                             for item in after["next_actions"]))
        journey = [event for track in after["tracks"] for event in track.get("journey", [])]
        instruction_event = next(event for event in journey if "wound-care" in event.get("fact_ids", []))
        self.assertEqual(instruction_event["status_label"], "Earlier care record")
        self.assertEqual(instruction_event["highlights"][0]["status_label"], "Timing unclear")

    def test_shared_reference_without_bound_parents_cannot_close_a_different_stage(self):
        first = "Record comfort during the first observation stage, event shared-context."
        second = "The second observation stage, event shared-context, has ended."
        order = fact_row(text=first, encounter_id=None, episode_id=None,
            instruction_scope=scope(text=first, reference_id="shared-context", stage="first observation stage"))
        other = ending(text=second, encounter_id=None, episode_id=None,
            scope_transition=transition(text=second, reference_id="shared-context", stage="second observation stage"))
        rows = [activity(facts=[order]), activity("other-stage", [other])]
        annotate_applicability(rows, AS_OF)
        self.assertNotEqual(applicability(rows)["state"], "ended")

    def test_future_historical_negated_or_invalid_transition_is_not_an_observed_end(self):
        variants = [ending(clinical_time="2026-05-21T09:30:00+03:00", authored_at="2026-05-21T10:00:00+03:00"),
                    ending(is_historical=True), ending(is_negated=True), ending(status="cancelled"),
                    ending(status="refuted"), ending(status="planned"), ending(status="conditional")]
        for other in variants:
            with self.subTest(status=other["status"], historical=other["is_historical"], negated=other["is_negated"]):
                rows = [activity(), activity("transition", [other])]
                annotate_applicability(rows, AS_OF)
                self.assertNotEqual(applicability(rows)["state"], "ended")

    def test_handover_does_not_cancel_a_monitoring_order(self):
        text = "Responsibility for monitoring during infusion observation, event observation-1, is handed from the care team to the patient."
        handover = ending(text=text, scope_transition=transition("responsibility_handover", text,
                          from_party="care_team", to_party="patient"))
        rows = [activity(), activity("handover", [handover])]
        annotate_applicability(rows, AS_OF)
        self.assertNotEqual(applicability(rows)["state"], "ended")
        self.assertEqual(rows[0]["status"], "ordered")

    def test_single_measurement_and_old_date_do_not_complete_a_repeated_plan(self):
        measured = ending(text="The comfort score was measured as 2 at 09:30.", scope_transition=None,
                          fact_type="measurement", activity_type="measurement", status="performed")
        rows = [activity(), activity("one-reading", [measured])]
        rows[0]["facts"][0]["clinical_time"] = "2026-04-01"
        annotate_applicability(rows, AS_OF)
        self.assertNotEqual(applicability(rows)["state"], "ended")
        self.assertEqual(rows[0]["facts"][0]["status"], "ordered")

    def test_event_requires_matching_observed_stage_before_becoming_current(self):
        rows = [activity()]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows)["state"], "unknown")
        rows.append(activity("stage", [ending(scope_transition=transition("stage_reached"))]))
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows)["state"], "current")
        self.assertEqual(applicability(rows)["fact_ids"], ["ending"])

    def test_pending_patient_preparation_applies_before_an_unfamiliar_operation_starts(self):
        text = "Before the planned tendon sheath exploration, stay in the preparation room until staff call you."
        stage = "preparation for tendon sheath exploration"
        for reference in (None, "preparation-42", "encounter-1"):
            with self.subTest(reference=reference):
                row = fact_row("preparation", text=text, activity_name="Tendon sheath exploration preparation",
                    care_track="unfamiliar-procedure", explicit_id="preparation-42", status="ordered",
                    instruction_scope=scope("event", text, reference_id=reference, stage=stage))
                before = deepcopy(row)
                view = project([row], [source(text=text)])
                state = applicability(all_activities(view), "preparation")
                self.assertEqual((state["state"], state["reason"]),
                                 ("current", "recorded_pending_patient_instruction"))
                self.assertEqual(state["fact_ids"], [])
                self.assertEqual(state["source_keys"], [])
                self.assertEqual({item["fact_id"] for item in view["next_actions"]}, {"preparation"})
                self.assertTrue(any("preparation" in item.get("fact_ids", [])
                                    for item in view["patient_summary"]["today"]))
                recorded = next(fact for fact in by_fact(view, "preparation")["facts"]
                                if fact["fact_id"] == "preparation")
                self.assertEqual(dict(recorded, source_identity=tuple(recorded["source_identity"])), before)
                self.assertEqual(recorded["status"], "ordered")
                self.assertIsNone(recorded["performed_start"])
                self.assertIsNone(recorded["scope_transition"])

    def test_pending_preparation_exception_cannot_override_future_foreign_staff_or_unknown_limits(self):
        text = "Before the planned tendon sheath exploration, stay in the preparation room until staff call you."
        metadata = scope("event", text, reference_id=None, stage="preparation for tendon sheath exploration")
        variants = [
            {"instruction_scope": dict(metadata, starts_at="2026-05-21T09:00:00+03:00")},
            {"instruction_scope": dict(metadata, reference_id="another-operation-99")},
            {"patient_action": False}, {"responsible_party": "care_team"},
            {"responsible_party": "caregiver"}, {"status": "unknown"},
            {"status": "conditional"}, {"instruction_scope": scope("unknown", text)},
            {"instruction_scope": dict(metadata, condition="If the exploration is confirmed")},
            {"status": "completed"}, {"status": "cancelled"},
        ]
        for changes in variants:
            with self.subTest(changes=changes):
                values = dict(text=text, status="ordered", instruction_scope=metadata)
                values.update(changes)
                row = fact_row("preparation", **values)
                rows = [activity("preparation", [row])]
                annotate_applicability(rows, AS_OF)
                state = applicability(rows, "preparation")
                self.assertNotEqual(state["state"], "current")
                self.assertFalse(fact_is_current_patient_task(row, state))
                view = project([row], [source(text=text)])
                self.assertFalse(any("preparation" in item.get("fact_ids", [])
                                     for item in view["patient_summary"]["today"]))

    def test_pending_preparation_never_reverses_an_observed_event_or_encounter_end(self):
        text = "Before the planned tendon sheath exploration, stay in the preparation room until staff call you."
        stage = "preparation for tendon sheath exploration"
        closure = "Preparation for tendon sheath exploration has ended."
        event_id = "exploration-preparation-1"
        row = fact_row("preparation", text=text, status="ordered", explicit_id=event_id,
            instruction_scope=scope("event", text, reference_id=event_id, stage=stage))
        ends = [
            ending("scope-ended", text=closure,
                scope_transition=transition(text=closure, reference_id=event_id, stage=stage)),
            ending("scope-ended", text="Encounter encounter-1 has ended.",
                scope_transition=transition(text="Encounter encounter-1 has ended.",
                    scope_kind="encounter", reference_id="encounter-1", stage=None)),
        ]
        for end in ends:
            with self.subTest(scope_kind=end["scope_transition"]["scope_kind"]):
                rows = [activity("preparation", [row]), activity("observed-end", [end])]
                annotate_applicability(rows, AS_OF)
                state = applicability(rows, "preparation")
                self.assertEqual((state["state"], state["reason"]), ("ended", "recorded_context_ended"))
                self.assertEqual(state["fact_ids"], ["scope-ended"])
                self.assertFalse(fact_is_current_patient_task(row, state))
                self.assertEqual(row["status"], "ordered")

    def test_explicit_encounter_end_closes_event_but_not_long_term_care(self):
        long_term = fact_row("long-term", instruction_scope=scope("ongoing"))
        end = ending(scope_transition=transition(scope_kind="encounter", reference_id="encounter-1"))
        rows = [activity(), activity("long-term", [long_term]), activity("discharge", [end])]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows)["state"], "ended")
        self.assertEqual(applicability(rows, "long-term")["state"], "current")

    def test_time_window_preserves_date_precision_and_does_not_invent_midnight(self):
        rows = [activity(facts=[fact_row(instruction_scope=scope("time_window", ends_at="2026-05-20"))])]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows)["state"], "current")
        annotate_applicability(rows, "2026-05-21T00:01:00+03:00")
        self.assertEqual(applicability(rows)["state"], "ended")
        self.assertEqual(rows[0]["facts"][0]["instruction_scope"]["ends_at"], "2026-05-20")
        self.assertEqual(rows[0]["facts"][0]["status"], "ordered")

    def test_explicit_future_scope_start_is_upcoming_without_changing_the_order(self):
        text = "Start comfort monitoring on 2026-05-21 at 09:00."
        row = fact_row(text=text, instruction_scope=scope("time_window", text,
                       starts_at="2026-05-21T09:00:00+03:00"))
        rows = [activity(facts=[row])]
        annotate_applicability(rows, AS_OF)
        state = applicability(rows)
        self.assertEqual(state["state"], "upcoming")
        self.assertFalse(fact_is_current_patient_task(row, state))
        self.assertEqual(row["status"], "ordered")

    def test_future_appointment_without_observed_stage_remains_a_visible_arrangement(self):
        when = "2026-05-22T09:00:00+03:00"
        text = "The nurse will call you on 2026-05-22 at 09:00."
        for party in ("patient", "care_team"):
            with self.subTest(responsible_party=party):
                row = fact_row("booking", text=text, fact_type="appointment", activity_type="contact",
                    activity_name="Nurse review call", status="booked", responsible_party=party,
                    scheduled_start=when, instruction_scope=scope("event", text, reference_id=None,
                        stage=None, starts_at=when))
                view = project([row], [source(text=text)])
                state = applicability(all_activities(view), "booking")
                self.assertEqual(state["state"], "current")
                self.assertEqual(state["reason"], "recorded_pending_arrangement")
                self.assertEqual(view["next_actions"][0]["scheduled_start"], when)
                self.assertEqual(view["patient_summary"]["next_arrangement"]["scheduled_start"], when)
                self.assertIn("booking", view["patient_summary"]["next_arrangement"]["fact_ids"])

    def test_source_discharge_does_not_end_an_independent_appointment_two_days_later(self):
        text = "A day-unit review is booked for 2026-05-22 at 09:00 after discharge."
        when = "2026-05-22T09:00:00+03:00"
        row = fact_row("booking", text=text, fact_type="appointment", activity_type="contact",
            activity_name="Day-unit review", status="booked", scheduled_start=when,
            instruction_scope=scope("event", text, reference_id=None, stage=None, starts_at=when))
        discharged = ending(scope_transition=transition(scope_kind="encounter", reference_id="encounter-1"))
        rows = [activity("booking", [row]), activity("discharge", [discharged])]
        # The originating stay has ended; this is still an arranged event on
        # its own future date, even after that date passes without a result.
        for as_of in (AS_OF, "2026-05-23T12:00:00+03:00"):
            with self.subTest(as_of=as_of):
                annotate_applicability(rows, as_of)
                state = applicability(rows, "booking")
                self.assertNotEqual(state["state"], "ended")
                self.assertTrue(fact_is_current_patient_task(row, state))
                self.assertEqual(row["status"], "booked")

    def test_arrangement_exception_never_promotes_conditional_cancelled_or_future_source(self):
        text = "A review is booked for 2026-05-22 at 09:00."
        changes = [
            {"status": "conditional"}, {"status": "cancelled"}, {"is_historical": True},
            {"is_negated": True}, {"patient_action": False, "responsible_party": "care_team"},
            {"clinical_time": "2026-05-21T08:00:00+03:00", "authored_at": "2026-05-21T08:00:00+03:00"},
        ]
        for extra in changes:
            with self.subTest(extra=extra):
                values = dict(text=text, fact_type="appointment", activity_type="contact", status="booked",
                    scheduled_start="2026-05-22T09:00:00+03:00", instruction_scope=scope("event", text,
                        reference_id=None, stage=None))
                values.update(extra)
                row = fact_row("booking", **values)
                rows = [activity("booking", [row])]
                annotate_applicability(rows, AS_OF)
                state = applicability(rows, "booking")
                self.assertFalse(fact_is_current_patient_task(row, state))
                if extra.get("status") != "conditional" and extra.get("patient_action") is not False:
                    self.assertNotEqual(state["state"], "current")

    def test_acute_episode_closure_does_not_remove_explicit_ongoing_or_conditional_home_plan(self):
        monitor = "Continue your routine home monitoring."
        contact = "If the stated device alert occurs, use the existing callback route."
        closure = "The acute observation episode episode-1 is resolved."
        home_source = source("home-plan", monitor + " " + contact)
        end_source = source("episode-ended", closure, authoredAt=LATER, clinicalTime=LATER,
            sourcePayload={"content": closure, "encounterId": "encounter-2", "conditionEpisodeId": "episode-1"})
        ongoing = fact_row("home-monitoring", source_key=home_source.key, text=monitor,
            activity_name="Home monitoring", care_track="routine-home-care", status="active", phase="ongoing",
            instruction_scope=scope("ongoing", monitor))
        conditional = fact_row("home-contact", source_key=home_source.key, text=contact,
            activity_name="Conditional callback route", care_track="routine-home-care", status="conditional", phase="ongoing",
            instruction_scope=scope("condition", contact, condition="If the stated device alert occurs",
                context_basis="standalone_condition", context_evidence=[monitor + " " + contact]))
        ended = ending("episode-ended", source_key=end_source.key, text=closure, encounter_id="encounter-2",
            fact_type="outcome", activity_name="Acute observation episode outcome", care_track="acute-observation", phase="recovery",
            scope_transition=transition(text=closure, scope_kind="episode", reference_id="episode-1", stage=None))
        view = project([ongoing, conditional, ended], [home_source, end_source])
        states = all_activities(view)
        self.assertEqual(applicability(states, "home-monitoring")["state"], "current")
        self.assertEqual(applicability(states, "home-contact")["state"], "conditional")
        task_ids = {identifier for item in view["next_actions"]
                    for identifier in item.get("fact_ids", [item.get("fact_id")])}
        self.assertTrue({"home-monitoring", "home-contact"}.issubset(task_ids))
        self.assertTrue(any("home-contact" in item.get("fact_ids", [])
                            for item in view["patient_summary"]["sections"]["conditional"]))
        legacy = project([dict(ongoing, instruction_scope=None), dict(conditional, instruction_scope=None), ended],
                         [home_source, end_source])
        self.assertEqual(legacy["next_actions"], [])
        self.assertEqual(ongoing["status"], "active")
        self.assertEqual(conditional["status"], "conditional")

    def test_explicit_current_plans_are_not_retired_by_their_display_track(self):
        plan = "Continue your acute-care exercises each day until 2026-05-25."
        closure = "The acute observation episode episode-1 is resolved."
        plan_source = source("acute-plan", plan)
        end_source = source("episode-ended", closure, authoredAt=LATER, clinicalTime=LATER)
        ended = ending("episode-ended", source_key=end_source.key, text=closure,
            fact_type="outcome", activity_name="Acute observation episode outcome", phase="recovery",
            scope_transition=transition(text=closure, scope_kind="episode", reference_id="episode-1", stage=None))
        for metadata in (scope("ongoing", plan), scope("time_window", plan, ends_at="2026-05-25")):
            with self.subTest(kind=metadata["kind"]):
                old = fact_row("old-plan", source_key=plan_source.key, text=plan,
                    activity_name="Acute-care exercises", status="active", phase="ongoing",
                    instruction_scope=metadata)
                view = project([old, ended], [plan_source, end_source])
                self.assertEqual(next(track for track in view["tracks"]
                                      if track["id"] == "unfamiliar-care")["status"], "active")
                self.assertEqual({item["fact_id"] for item in view["next_actions"]}, {"old-plan"})
                self.assertTrue(any("old-plan" in item.get("fact_ids", [])
                                    for item in view["patient_summary"]["sections"]["ongoing"]))
                recorded = next(fact for fact in by_fact(view, "old-plan")["facts"]
                                if fact["fact_id"] == "old-plan")
                self.assertEqual(recorded["instruction_scope"], old["instruction_scope"])
                self.assertEqual(recorded["status"], "active")

    def test_two_source_scoped_plans_do_not_borrow_a_display_track_closure(self):
        plan = "Continue the previous acute-care exercises each day until 2026-05-25."
        closure = "The acute observation episode episode-1 is resolved."
        newer = "Continue the newly recorded home plan for episode-2."
        plan_source = source("acute-plan", plan)
        end_source = source("episode-ended", closure, authoredAt=LATER, clinicalTime=LATER)
        new_source = source("new-episode", newer, authoredAt="2026-05-20T10:00:00+03:00",
            clinicalTime="2026-05-20T10:00:00+03:00",
            sourcePayload={"content": newer, "encounterId": "encounter-2", "conditionEpisodeId": "episode-2"})
        ended = ending("episode-ended", source_key=end_source.key, text=closure,
            fact_type="outcome", activity_name="Acute observation episode outcome", phase="recovery",
            scope_transition=transition(text=closure, scope_kind="episode", reference_id="episode-1", stage=None))
        new = fact_row("new-plan", source_key=new_source.key, text=newer, episode_id="episode-2",
            encounter_id="encounter-2", authored_at=new_source.authoredAt, clinical_time=new_source.clinicalTime,
            activity_name="New home plan", status="active", phase="ongoing",
            instruction_scope=scope("ongoing", newer))
        for metadata in (scope("ongoing", plan), scope("time_window", plan, ends_at="2026-05-25")):
            with self.subTest(kind=metadata["kind"]):
                old = fact_row("old-plan", source_key=plan_source.key, text=plan,
                    activity_name="Previous acute-care exercises", status="active", phase="ongoing",
                    instruction_scope=metadata)
                view = project([old, ended, new], [plan_source, end_source, new_source])
                self.assertEqual(next(track for track in view["tracks"]
                                      if track["id"] == "unfamiliar-care")["status"], "active")
                self.assertEqual({item["fact_id"] for item in view["next_actions"]}, {"old-plan", "new-plan"})
                self.assertTrue(any("old-plan" in item.get("fact_ids", [])
                                    for item in view["patient_summary"]["sections"]["ongoing"]))
                self.assertEqual(next(fact for fact in by_fact(view, "old-plan")["facts"]
                                      if fact["fact_id"] == "old-plan")["status"], "active")

    def test_item_with_specific_fact_ids_cannot_borrow_another_facts_scope_or_owner(self):
        current = fact_row("current", source_key="home-plan", instruction_scope=scope("ongoing"))
        ended = fact_row(instruction_scope=scope(), responsible_party="care_team", patient_action=False)
        rows = [activity(facts=[ended, current]), activity("transition", [ending()])]
        annotate_applicability(rows, AS_OF)
        item = {"activity_id": "monitoring", "fact_ids": ["instruction"], "source_keys": ["order"]}
        self.assertEqual(item_applicability(item, rows)["state"], "ended")
        self.assertIsNone(current_patient_item(item, rows))
        mixed = dict(item, fact_ids=["instruction", "current"], source_keys=["order", "home-plan"],
                     patient_text="Nursing observation plus home care", medicine_summary={"mixed": True})
        selected = current_patient_item(mixed, rows)
        self.assertEqual(selected["fact_ids"], ["current"])
        self.assertEqual(selected["source_keys"], ["home-plan"])
        self.assertEqual(selected["applicability"]["state"], "current")
        self.assertNotIn("medicine_summary", selected)

    def test_partial_task_selection_rebuilds_labels_and_drops_stale_group_instructions(self):
        expired_text = "Do not eat solid food during infusion observation, event observation-1."
        current_text = "Continue your routine home exercises each day."
        rows = [activity(facts=[
            fact_row(text=expired_text, instruction_scope=scope(text=expired_text)),
            fact_row("current", text=current_text, source_key="home-plan",
                     instruction_scope=scope("ongoing", current_text)),
        ]), activity("end", [ending()])]
        annotate_applicability(rows, AS_OF)
        item = {"activity_id": "monitoring", "fact_id": "instruction",
                "fact_ids": ["instruction", "current"], "source_keys": ["order", "home-plan"],
                "title": "Do not eat solid food", "patient_title": "Do not eat solid food",
                "patient_text": expired_text, "text": expired_text, "detail": expired_text,
                "preparation": [expired_text], "instruction_lines": [expired_text, current_text],
                "medicine_items": [{"text": expired_text}], "dressing_summary": {"text": expired_text}}
        selected = current_patient_item(item, rows)
        self.assertEqual(selected["fact_ids"], ["current"])
        self.assertNotEqual(selected.get("fact_id"), "instruction")
        self.assertEqual(selected["source_keys"], ["home-plan"])
        self.assertEqual(selected["instruction_lines"], [current_text])
        for field in ("title", "patient_title", "text", "patient_text", "detail"):
            self.assertNotIn("Do not eat", str(selected.get(field, "")), field)
        self.assertNotIn(expired_text, selected.get("preparation", []))
        self.assertNotIn("medicine_items", selected)
        self.assertNotIn("dressing_summary", selected)

    def test_explicit_conditions_cannot_borrow_a_stale_current_annotation(self):
        for metadata in [scope("condition", condition="during infusion observation"),
                         scope("ongoing", condition="during infusion observation"), scope("unknown")]:
            with self.subTest(metadata=metadata):
                row = fact_row(instruction_scope=metadata)
                self.assertFalse(fact_is_current_patient_task(row, {"state": "current"}))

    def test_only_a_current_unconditional_patient_instruction_is_a_patient_task(self):
        for changes, state in [({"patient_action": False, "responsible_party": "unknown"}, "current"),
                               ({"responsible_party": "care_team"}, "current"),
                               ({"responsible_party": "caregiver"}, "current"),
                               ({"is_historical": True}, "current"), ({"is_negated": True}, "current"),
                               ({"status": "completed"}, "current"), ({"status": "stopped"}, "current"),
                               ({}, "ended"), ({}, "conditional"), ({}, "upcoming"), ({}, "unknown")]:
            with self.subTest(changes=changes, state=state):
                row = fact_row(instruction_scope=scope("ongoing"), **changes)
                self.assertFalse(fact_is_current_patient_task(row, {"state": state}))
        self.assertTrue(fact_is_current_patient_task(fact_row(instruction_scope=scope("ongoing")), {"state": "current"}))

    def test_legacy_explicit_task_keeps_unknown_scope_without_becoming_a_new_scope(self):
        row = fact_row()
        rows = [activity(facts=[row])]
        annotate_applicability(rows, AS_OF)
        state = applicability(rows)
        self.assertEqual((state["state"], state["reason"]), ("unknown", "scope_not_recorded"))
        self.assertTrue(fact_is_current_patient_task(row, state))
        self.assertIsNone(row["instruction_scope"])

    def test_nonpatient_treatment_monitoring_is_never_resurrected_in_today(self):
        text = "Measure capillary blood glucose immediately before transfer and every hour during anaesthesia and recovery."
        row = fact_row(text=text, fact_type="order", activity_type="test", patient_action=False,
                       activity_name="Perioperative capillary glucose monitoring",
                       responsible_party="unknown", instruction_scope=scope("event", text,
                           stage="anaesthesia and recovery", reference_id=None))
        src = source(text=text)
        view = project([row], [src])
        self.assertEqual(view["next_actions"], [])
        self.assertFalse(any("instruction" in item.get("fact_ids", [])
                             for item in view["patient_summary"]["today"]))
        self.assertFalse(any("instruction" in item.get("fact_ids", [])
                             for item in view["patient_summary"]["home"]["actions"]))
        self.assertEqual(by_fact(view, "instruction")["status"], "ordered")

    def test_staff_only_uncertain_monitoring_stays_in_dated_facts_not_home_information(self):
        text = "Nursing staff must measure the observation score every four hours."
        row = fact_row("staff-monitoring", text=text, fact_type="order", patient_action=False,
            responsible_party="care_team", instruction_scope=scope("unknown", text))
        original = deepcopy(row)
        view = project([row], [source(text=text)])
        summary = view["patient_summary"]
        for bucket in ("ongoing", "information", "now"):
            self.assertFalse(any("staff-monitoring" in item.get("fact_ids", [])
                                 for item in summary["sections"][bucket]), bucket)
        self.assertFalse(any("staff-monitoring" in item.get("fact_ids", []) for item in summary["home"]["actions"]))
        recorded = next(fact for fact in by_fact(view, "staff-monitoring")["facts"]
                        if fact["fact_id"] == "staff-monitoring")
        self.assertEqual(dict(recorded, source_identity=tuple(recorded["source_identity"])), original)
        self.assertEqual(recorded["clinical_time"], WHEN)

    def test_unknown_patient_instruction_remains_information_with_explicit_uncertainty(self):
        text = "Record your comfort score every four hours."
        row = fact_row("patient-monitoring", text=text, instruction_scope=scope("unknown", text))
        view = project([row], [source(text=text)])
        summary = view["patient_summary"]
        recorded = next(item for item in summary["sections"]["information"]
                        if "patient-monitoring" in item.get("fact_ids", []))
        self.assertEqual(recorded["applicability"]["state"], "unknown")
        self.assertEqual(recorded["applicability"]["reason"], "recorded_scope_uncertain")
        self.assertIn(text, recorded["patient_text"])
        self.assertEqual(recorded["source_keys"], ["order"])
        self.assertEqual(view["next_actions"], [])
        self.assertFalse(any("patient-monitoring" in item.get("fact_ids", []) for item in summary["today"]))
        self.assertFalse(any("patient-monitoring" in item.get("fact_ids", []) for item in summary["home"]["actions"]))

    def test_unknown_information_fallback_excludes_nonpatient_inactive_and_future_facts(self):
        text = "Record your comfort score every four hours."
        variants = [
            {"patient_action": False, "responsible_party": "care_team"},
            {"responsible_party": "caregiver"}, {"status": "completed"},
            {"status": "cancelled"}, {"is_historical": True}, {"is_negated": True},
            {"clinical_time": "2026-05-21T08:00:00+03:00", "authored_at": "2026-05-21T08:00:00+03:00"},
            {"instruction_scope": scope("unknown", text, starts_at="2026-05-21T08:00:00+03:00")},
        ]
        for changes in variants:
            with self.subTest(changes=changes):
                values = dict(instruction_scope=scope("unknown", text))
                values.update(changes)
                row = fact_row("patient-monitoring", text=text, **values)
                view = project([row], [source(text=text)])
                self.assertFalse(any("patient-monitoring" in item.get("fact_ids", [])
                                     for item in view["patient_summary"]["sections"]["information"]))
                self.assertEqual(view["next_actions"], [])

    def test_unknown_monitoring_fact_cannot_borrow_a_current_scope_in_a_shared_ongoing_card(self):
        current_text = "Continue measuring your comfort score every four hours as routine home monitoring."
        unknown_text = "Measure your hand temperature every two hours."
        current = fact_row("current-monitoring", text=current_text, activity_type="test", phase="ongoing",
            activity_name="Home monitoring plan", explicit_id="observation-plan",
            instruction_scope=scope("ongoing", current_text))
        unknown = fact_row("unknown-monitoring", text=unknown_text, activity_type="test", phase="ongoing",
            activity_name="Home monitoring plan", explicit_id="observation-plan",
            instruction_scope=scope("unknown", unknown_text))
        view = project([current, unknown], [source(text="Home monitoring plan observation-plan: " + current_text + " " + unknown_text)])
        self.assertEqual(len(all_activities(view)), 1)
        ongoing = next(item for item in view["patient_summary"]["sections"]["ongoing"]
                       if "current-monitoring" in item.get("fact_ids", []))
        self.assertEqual(ongoing["fact_ids"], ["current-monitoring"])
        self.assertNotIn(unknown_text, str(ongoing))
        information = [item for item in view["patient_summary"]["sections"]["information"]
                       if "unknown-monitoring" in item.get("fact_ids", [])]
        self.assertEqual(len(information), 1)
        self.assertEqual(information[0]["fact_ids"], ["unknown-monitoring"])
        self.assertEqual(information[0]["applicability"]["state"], "unknown")

    def test_all_current_patient_instructions_in_one_ongoing_activity_are_shown(self):
        glucose_text = "Continue checking your blood sugar at home."
        urgent_text = "Use your urgent help plan if your blood sugar becomes dangerously high."
        facts = [
            fact_row("home-glucose", source_key="home-monitor", text=glucose_text, activity_type="care", phase="ongoing",
                status="active", activity_name="Ongoing diabetes care", explicit_id="long-term-plan",
                instruction_scope=scope("ongoing", glucose_text)),
            fact_row("urgent-plan", source_key="urgent-plan", text=urgent_text, activity_type="care", phase="ongoing",
                status="active", activity_name="Ongoing diabetes care", explicit_id="long-term-plan",
                instruction_scope=scope("ongoing", urgent_text)),
        ]
        view = project(facts, [source("home-monitor", text=glucose_text), source("urgent-plan", text=urgent_text)])

        cards = [item for item in view["patient_summary"]["sections"]["ongoing"]
                 if set(item.get("fact_ids", [])) & {"home-glucose", "urgent-plan"}]
        self.assertEqual(len(cards), 1)
        self.assertEqual(set(cards[0]["fact_ids"]), {"home-glucose", "urgent-plan"})
        self.assertCountEqual(cards[0]["instruction_lines"], [glucose_text, urgent_text])
        self.assertEqual(set(cards[0]["source_keys"]), {"home-monitor", "urgent-plan"})

    def test_recorded_patient_information_cannot_borrow_a_staff_fact_from_a_mixed_card(self):
        patient_text = "Record your comfort score every four hours."
        staff_text = "Nursing staff must measure the observation score every hour."
        patient = fact_row("patient-monitoring", text=patient_text,
            instruction_scope=scope("unknown", patient_text))
        staff = fact_row("staff-monitoring", source_key="ward-order", text=staff_text,
            fact_type="order", patient_action=True, responsible_party="care_team",
            instruction_scope=scope("unknown", staff_text))
        rows = [activity(facts=[staff, patient])]
        annotate_applicability(rows, AS_OF)
        item = {"activity_id": "monitoring", "fact_id": "staff-monitoring",
                "fact_ids": ["staff-monitoring", "patient-monitoring"], "source_keys": ["ward-order", "order"],
                "title": staff_text, "patient_title": staff_text, "patient_text": staff_text,
                "preparation": [staff_text], "instruction_lines": [staff_text, patient_text]}
        selected = recorded_patient_item(item, rows)
        self.assertEqual(selected["fact_ids"], ["patient-monitoring"])
        self.assertEqual(selected["source_keys"], ["order"])
        self.assertEqual(selected["instruction_lines"], [patient_text])
        self.assertEqual(selected["applicability"]["state"], "unknown")
        self.assertNotIn(staff_text, str(selected))
        staff_only = dict(item, fact_ids=["staff-monitoring"])
        self.assertIsNone(recorded_patient_item(staff_only, rows))

    def test_explicit_unknown_and_conditional_scopes_do_not_enter_unconditional_today(self):
        for metadata in [scope("unknown"), scope("condition", condition="during infusion observation",
                             context_basis="standalone_condition", context_evidence=[INSTRUCTION]),
                         scope("ongoing", condition="during infusion observation")]:
            with self.subTest(kind=metadata["kind"]):
                row = fact_row(instruction_scope=metadata)
                view = project([row], [source()])
                self.assertFalse(any("instruction" in item.get("fact_ids", [])
                                     for item in view["patient_summary"]["today"]))
                if metadata.get("condition"):
                    self.assertTrue(any("instruction" in item.get("fact_ids", [])
                                        for item in view["patient_summary"]["sections"]["conditional"]))


class InstructionScopeEvidenceTests(unittest.TestCase):
    def validated(self, src, **changes):
        return validate_extraction(Extraction(document_kind="Offline test note", title="Scope",
            facts=[clinical_fact(src.sourcePayload["content"], **changes)]), src)

    def test_scope_requires_its_own_exact_source_quote_and_clause(self):
        for metadata in [scope(text="An invented end of care."),
                         scope(stage="invented recovery phase"),
                         scope(reference_id="observation-never-recorded")]:
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                self.validated(source(), instruction_scope=metadata)
        valid = self.validated(source(), instruction_scope=scope())
        self.assertEqual(valid.facts[0].instruction_scope.reference_id, "observation-1")
        self.assertEqual(valid.facts[0].status, "ordered")

    def test_case_only_scope_quotes_are_restored_to_source_spelling(self):
        text = "The patient was reminded to use the prescribed device."
        src = source(text=text)
        lower = text.lower()
        metadata = {"kind": "event", "text": lower, "evidence_quotes": [lower]}
        result = self.validated(src, evidence_quotes=[lower], instruction_scope=metadata)
        self.assertEqual(result.facts[0].evidence_quotes, [text])
        self.assertEqual(result.facts[0].instruction_scope.text, text)
        self.assertEqual(result.facts[0].instruction_scope.evidence_quotes, [text])

    def test_invalid_scope_metadata_degrades_to_unknown_without_dropping_the_fact(self):
        text = "Use the shoe whenever standing or walking."
        src = source(text=text)
        fact = clinical_fact(text, instruction_scope={
            "kind": "time_window", "text": text, "evidence_quotes": [text]})
        extraction = Extraction(document_kind="Offline test note", title="Foot care", facts=[fact])
        warnings = []
        validated = validate_extraction(extraction, src, scope_warnings=warnings)
        self.assertIsNone(validated.facts[0].instruction_scope)
        self.assertEqual(validated.facts[0].text, text)
        self.assertEqual(validated.facts[0].status, "ordered")
        self.assertTrue(validated.facts[0].patient_action)
        self.assertEqual(warnings[0]["field"], "instruction_scope")
        prepared = prepare_extraction(validated, src)
        self.assertEqual(prepared.facts[0].instruction_scope.kind, "unknown")
        self.assertFalse(fact_is_current_patient_task(prepared.facts[0].model_dump(), {"state": "unknown"}))

    def test_source_document_identifier_cannot_impersonate_the_event(self):
        text = "Event order has ended."
        src = source("order", text)
        metadata = transition(text=text, reference_id="order", stage=None)
        with self.assertRaisesRegex(ValueError, "not the source document"):
            self.validated(src, scope_transition=metadata)

    def test_scope_time_requires_source_clock_and_correct_finnish_season(self):
        for text, end in [
            ("Record your score until 2026-11-18.", "2026-11-18T09:00:00+02:00"),
            ("Record your score until 2026-11-18 at 09:00.", "2026-11-18T09:00:00+03:00"),
        ]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.validated(source(text=text), instruction_scope=scope("time_window", text, ends_at=end))
        text = "Record your score until 2026-11-18."
        result = self.validated(source(text=text), instruction_scope=scope("time_window", text, ends_at="2026-11-18"))
        self.assertEqual(result.facts[0].instruction_scope.ends_at, "2026-11-18")

    def test_scope_supplement_alias_does_not_allow_extra_clinical_fields(self):
        item = {"fact_index": 0, "instruction_scope": scope()}
        self.assertEqual(ScopeSupplement.model_validate({"items": [item]}).facts[0].fact_index, 0)
        with self.assertRaises(ValueError):
            ScopeSupplement.model_validate({"facts": [item], "items": [item]})
        with self.assertRaises(ValueError):
            ScopeSupplement.model_validate({"facts": [dict(item, status="completed")]})


class InstructionPreparationTests(unittest.TestCase):
    def test_missing_instruction_scope_adds_only_verified_unknown_metadata(self):
        text = "Continue your routine home monitoring."
        src = source(text=text)
        for kind in ("instruction", "order", "work_plan"):
            with self.subTest(fact_type=kind):
                fact = clinical_fact(text, fact_type=kind, responsibility_text=text)
                value = Extraction(document_kind="Offline test note", title="Home monitoring", facts=[fact])
                before = deepcopy(value.model_dump())
                prepared = prepare_extraction(value, src)
                metadata = prepared.facts[0].instruction_scope
                self.assertEqual(metadata.model_dump(exclude_none=True),
                    {"kind": "unknown", "text": text, "evidence_quotes": [text]})
                self.assertEqual(prepared.facts[0].model_dump(exclude={"instruction_scope"}),
                                 fact.model_dump(exclude={"instruction_scope"}))
                self.assertEqual(value.model_dump(), before)
                self.assertIsNone(value.facts[0].instruction_scope)

    def test_missing_scope_default_does_not_change_or_hide_an_explicit_appointment(self):
        text = "Attend your review on 2026-05-22 at 09:00."
        src = source(text=text)
        row = clinical_fact(text, fact_type="appointment", activity_type="contact", status="booked",
            activity_name="Day-unit review", responsibility_text=text, scheduled_start="2026-05-22T09:00:00+03:00")
        value = Extraction(document_kind="Booking", title="Review", facts=[row])
        before = deepcopy(value.model_dump())
        prepared = prepare_extraction(value, src)
        self.assertIsNone(prepared.facts[0].instruction_scope)
        self.assertEqual(prepared.model_dump(), before)
        bound = dict(fact_row("booking"), **prepared.facts[0].model_dump())
        view = project([bound], [src])
        self.assertEqual(view["patient_summary"]["next_arrangement"]["scheduled_start"], row.scheduled_start)
        self.assertEqual(value.model_dump(), before)

    def test_unknown_default_cannot_validate_an_invented_evidence_quote(self):
        src = source(text="Continue your routine home monitoring.")
        value = Extraction(document_kind="Offline test note", title="Invalid evidence",
            facts=[clinical_fact("An instruction absent from the source.")])
        before = deepcopy(value.model_dump())
        with self.assertRaises(ValueError):
            prepare_extraction(value, src)
        self.assertEqual(value.model_dump(), before)


class InstructionScopeCacheTests(unittest.IsolatedAsyncioTestCase):
    def reviewed_event_scope(self):
        return scope(context_basis="bounded", context_evidence=[INSTRUCTION])

    async def asyncSetUp(self):
        self.store = Store(":memory:")
        self.extractor = Extractor(Settings("https://offline.invalid/v1", "offline-mock-key", "offline-test-model", Path(":memory:")), self.store)
        self.src = source()
        self.value = Extraction(document_kind="Offline test note", title="Scope",
                                facts=[clinical_fact(responsibility_text=INSTRUCTION)])
        self.payload = self.value.model_dump()
        self.old_key = self.extractor.cache_key(self.src, prompt_version="source-facts-2.2", schema_version="facts-2.0")
        self.store.put_cached(self.old_key, deepcopy(self.payload), {})
        self.current_key = self.extractor.cache_key(self.src)

    async def asyncTearDown(self):
        await self.extractor.close()
        self.store.close()

    def response(self, facts):
        return SimpleNamespace(model="offline-test-model", usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=SourceScopeSupplement.model_validate({"facts": facts})))])

    async def test_legacy_upgrade_changes_only_metadata_under_a_new_immutable_key(self):
        parse = AsyncMock(return_value=self.response([{"fact_index": 0, "instruction_scope": self.reviewed_event_scope()}]))
        self.extractor.client.chat.completions.parse = parse
        self.assertEqual(self.extractor.cached_extraction(self.src)["extraction"], self.payload)
        parse.assert_not_awaited()
        result, metrics = await self.extractor.extract(self.src, "technical-patient")
        expected = [row.model_dump(exclude={"instruction_scope", "scope_transition"}) for row in self.value.facts]
        actual = [row.model_dump(exclude={"instruction_scope", "scope_transition"}) for row in result.facts]
        self.assertEqual(actual, expected)
        self.assertEqual(self.store.get_cached(self.old_key)["extraction"], self.payload)
        self.assertIsNotNone(self.store.get_cached(self.current_key))
        self.assertEqual(metrics["cache_key"], self.current_key)
        self.assertEqual(metrics["source_cache_key"], self.old_key)
        self.assertEqual(metrics["task"], "scope_enrichment")
        self.assertTrue(metrics["scope_only"])
        self.assertTrue(metrics["clinical_facts_cache_hit"])
        self.assertTrue(metrics["scope_enriched"])
        self.assertEqual(metrics["scope_enrichment_status"], "complete")
        self.assertEqual(parse.await_count, 1)
        second, cached_metrics = await self.extractor.extract(self.src, "technical-patient")
        self.assertEqual(second.model_dump(), result.model_dump())
        self.assertTrue(cached_metrics["cache_hit"])
        self.assertFalse(cached_metrics["scope_only"])
        self.assertEqual(parse.await_count, 1)

    async def test_no_supported_scope_is_recorded_as_unknown_without_rewriting_facts(self):
        parse = AsyncMock(return_value=self.response([{"fact_index": 0}]))
        self.extractor.client.chat.completions.parse = parse
        result, metrics = await self.extractor.extract(self.src)
        self.assertEqual(result.facts[0].instruction_scope.kind, "unknown")
        self.assertEqual(result.facts[0].model_dump(exclude={"instruction_scope"}),
                         self.value.facts[0].model_dump(exclude={"instruction_scope"}))
        self.assertEqual(metrics["scope_enrichment_status"], "unknown")
        self.assertFalse(metrics["scope_enriched"])
        self.assertEqual(self.store.get_cached(self.old_key)["extraction"], self.payload)
        self.assertEqual(self.store.get_cached(self.current_key)["extraction"], self.payload)
        again, hit = await self.extractor.extract(self.src)
        self.assertEqual(again.model_dump(), result.model_dump())
        self.assertTrue(hit["cache_hit"])
        parse.assert_awaited_once()
        self.assertEqual(self.store.get_cached(self.current_key)["extraction"], self.payload)

    async def test_supplement_indices_cannot_reorder_existing_facts(self):
        first, second = "Continue your home exercises daily.", "Use your support brace daily."
        src = source("two-instructions", first + " " + second)
        value = Extraction(document_kind="Offline test note", title="Home plan", facts=[
            clinical_fact(first, activity_name="Home exercises", responsibility_text=first),
            clinical_fact(second, activity_name="Support brace", responsibility_text=second)])
        old_key = self.extractor.cache_key(src, prompt_version="source-facts-2.2", schema_version="facts-2.0")
        self.store.put_cached(old_key, value.model_dump(), {})
        self.extractor.client.chat.completions.parse = AsyncMock(return_value=self.response([
            {"fact_index": 1, "instruction_scope": scope("ongoing", second,
                context_basis="standalone_ongoing", context_evidence=[src.sourcePayload["content"]])},
            {"fact_index": 0, "instruction_scope": scope("ongoing", first,
                context_basis="standalone_ongoing", context_evidence=[src.sourcePayload["content"]])}]))
        result, _ = await self.extractor.extract(src)
        self.assertEqual([row.text for row in result.facts], [first, second])
        self.assertEqual([row.instruction_scope.text for row in result.facts], [first, second])
        self.assertEqual(self.store.get_cached(old_key)["extraction"], value.model_dump())

    async def test_bad_indices_still_fail_without_publishing_an_upgraded_cache(self):
        parse = AsyncMock(return_value=self.response([{"fact_index": 1, "instruction_scope": scope()}]))
        self.extractor.client.chat.completions.parse = parse
        with self.assertRaises(ExtractionError):
            await self.extractor.extract(self.src)
        self.assertEqual(parse.await_count, 3)
        self.assertIsNone(self.store.get_cached(self.current_key))
        self.assertEqual(self.store.get_cached(self.old_key)["extraction"], self.payload)

    async def test_invented_scope_evidence_is_discarded_while_legacy_facts_are_preserved(self):
        parse = AsyncMock(return_value=self.response([{"fact_index": 0,
            "instruction_scope": scope(text="An invented recovery end.")}]))
        self.extractor.client.chat.completions.parse = parse
        result, metrics = await self.extractor.extract(self.src)
        self.assertEqual(parse.await_count, 1)
        self.assertEqual(result.facts[0].instruction_scope.kind, "unknown")
        self.assertEqual(result.facts[0].model_dump(exclude={"instruction_scope", "scope_transition"}),
                         self.value.facts[0].model_dump(exclude={"instruction_scope", "scope_transition"}))
        self.assertEqual(metrics["scope_metadata_warnings"][0]["field"], "instruction_scope")
        self.assertIsNotNone(self.store.get_cached(self.current_key))
        self.assertEqual(self.store.get_cached(self.old_key)["extraction"], self.payload)

    async def test_third_scope_attempt_can_recover_without_changing_old_facts(self):
        bad = SimpleNamespace(model="offline-test-model", usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=None))])
        good = self.response([{"fact_index": 0, "instruction_scope": self.reviewed_event_scope()}])
        parse = AsyncMock(side_effect=[bad, bad, good])
        self.extractor.client.chat.completions.parse = parse
        result, metrics = await self.extractor.extract(self.src)
        self.assertEqual(parse.await_count, 3)
        self.assertEqual(metrics["attempt"], 3)
        self.assertEqual([row["status"] for row in self.store.get_calls()], ["failed", "failed", "completed"])
        self.assertEqual(result.facts[0].text, self.value.facts[0].text)
        self.assertEqual(result.facts[0].status, self.value.facts[0].status)
        self.assertEqual(self.store.get_cached(self.old_key)["extraction"], self.payload)

    async def test_missing_model_configuration_does_not_pretend_the_legacy_cache_was_upgraded(self):
        self.extractor.settings = Settings("https://offline.invalid/v1", "", "offline-test-model", Path(":memory:"))
        parse = AsyncMock(side_effect=AssertionError("No provider request allowed"))
        self.extractor.client.chat.completions.parse = parse
        with self.assertRaisesRegex(ExtractionError, "versioned source-scope supplement"):
            await self.extractor.extract(self.src)
        parse.assert_not_awaited()
        self.assertIsNone(self.store.get_cached(self.current_key))
        self.assertEqual(self.extractor.cached_extraction(self.src)["extraction"], self.payload)


class InstructionServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.patches = ExitStack()
        self.patches.enter_context(patch("pathway_generator.service.knowledge_signature", return_value="offline-scope-test"))
        self.patches.enter_context(patch("pathway_generator.service.load_published_knowledge_snapshot", return_value=SNAPSHOT))
        self.settings = Settings("https://offline.invalid/v1", "", "offline-test-model", Path(":memory:"))
        self.services = []

    async def asyncTearDown(self):
        for service in self.services:
            await service.close()
        self.patches.close()

    def service(self, records):
        value = GeneratorService(self.settings, Store(":memory:"), ScriptedExtractor(records))
        self.services.append(value)
        return value

    async def ingest(self, service, records, delivery, received=AS_OF):
        request = IngestRequest(patient_id="technical-patient", delivery_id=delivery, received_at=received,
                                records=records, patient_bindings=[{"systemId": "offline-clinic", "sourcePatientId": "local-p", "patientId": "technical-patient"}])
        return (await service.ingest(request))["pathway"]

    async def test_scope_metadata_does_not_change_fact_or_activity_identity(self):
        src = source()
        base = clinical_fact()
        enriched = Fact.model_validate(dict(base.model_dump(), instruction_scope=scope()))
        first = await self.ingest(self.service({src.key: [base]}), [src], "before")
        second = await self.ingest(self.service({src.key: [enriched]}), [src], "after")
        left, right = all_activities(first)[0], all_activities(second)[0]
        self.assertEqual(left["facts"][0]["fact_id"], right["facts"][0]["fact_id"])
        self.assertEqual(left["id"], right["id"])

    async def test_transition_metadata_does_not_change_observed_fact_identity(self):
        src = source("observed-end", SCOPE_END)
        base = clinical_fact(SCOPE_END, fact_type="care_transition", status="completed",
                             responsible_party="care_team", patient_action=False)
        enriched = Fact.model_validate(dict(base.model_dump(), scope_transition=transition()))
        first = await self.ingest(self.service({src.key: [base]}), [src], "before-transition-metadata")
        second = await self.ingest(self.service({src.key: [enriched]}), [src], "after-transition-metadata")
        left, right = all_activities(first)[0], all_activities(second)[0]
        self.assertEqual(left["facts"][0]["fact_id"], right["facts"][0]["fact_id"])
        self.assertEqual(left["id"], right["id"])

    async def test_correction_and_retraction_remove_old_scope_end_evidence(self):
        for operation in ("correct", "retract"):
            with self.subTest(operation=operation):
                order = source()
                end = source("end-record", SCOPE_END, authoredAt=LATER, clinicalTime=LATER)
                corrected = source("end-corrected", "The earlier observation closure was entered in error.",
                    identity=end.identity.model_dump(), revisionId="r2", predecessorRevisionId="r1", operation=operation,
                    authoredAt="2026-05-20T13:00:00+03:00", clinicalTime=LATER)
                svc = self.service({order.key: [clinical_fact(instruction_scope=scope())],
                    end.key: [clinical_fact(SCOPE_END, fact_type="care_transition", patient_action=False,
                        responsible_party="care_team", status="completed", scope_transition=transition())],
                    corrected.key: [clinical_fact(corrected.sourcePayload["content"], fact_type="context",
                        patient_action=False, responsible_party="care_team", status="reported")]})
                await self.ingest(svc, [order], "initial-" + operation)
                closed = await self.ingest(svc, [end], "end-" + operation)
                instruction_id = next(f["fact_id"] for a in all_activities(closed) for f in a["facts"] if f["source_key"] == order.key)
                self.assertEqual(applicability(all_activities(closed), instruction_id)["state"], "ended")
                reopened = await self.ingest(svc, [corrected], "repair-" + operation, "2026-05-20T14:00:00+03:00")
                state = applicability(all_activities(reopened), instruction_id)
                self.assertNotEqual(state["state"], "ended")
                self.assertNotIn(end.key, state["source_keys"])
                self.assertFalse(any(f.get("scope_transition") for a in all_activities(reopened) for f in a["facts"]))


class InstructionPublicationTests(unittest.TestCase):
    def test_unpublished_end_cannot_leak_into_patient_read_refresh(self):
        from fastapi.testclient import TestClient

        with TemporaryDirectory(prefix="instruction-publication-") as temp, ExitStack() as patches:
            root = Path(temp)
            settings = Settings("https://offline.invalid/v1", "", "offline-test-model", root / "patients.sqlite3")
            knowledge_path = root / "knowledge.sqlite3"
            patches.enter_context(patch.object(Settings, "load", return_value=settings))
            patches.enter_context(patch("pathway_generator.knowledge_admin.default_database_path", return_value=knowledge_path))
            patches.enter_context(patch("pathway_generator.knowledge_publication.default_database_path", return_value=knowledge_path))
            app_module = importlib.import_module("pathway_generator.app")
            patches.enter_context(patch.object(app_module, "load_published_knowledge_snapshot", return_value=SNAPSHOT))
            store = Store(settings.database)
            service = GeneratorService(settings, store, ScriptedExtractor())
            drafts = DraftStore(knowledge_path, explanations=SNAPSHOT["explanations"], link_catalog=SNAPSHOT["links"])
            order_text = "During encounter encounter-1, record your comfort score every thirty minutes."
            end_text = "Encounter encounter-1 has ended with discharge home."
            order = source(text=order_text)
            end = source("late-end", end_text, authoredAt=LATER, clinicalTime=LATER)
            order_row = fact_row(text=order_text, received_at=AS_OF,
                instruction_scope=scope("encounter", order_text, reference_id="encounter-1"))
            end_row = ending(source_key=end.key, text=end_text,
                received_at="2026-05-20T14:00:00+03:00",
                scope_transition=transition(text=end_text, stage=None, scope_kind="encounter", reference_id="encounter-1"))
            store.bind_patients("technical-patient", [{"systemId": "offline-clinic", "sourcePatientId": "local-p", "patientId": "technical-patient"}])
            store.ingest("technical-patient", "initial", AS_OF, [order], preserve_view=True)
            published = project([order_row], [order])
            published["summary"]["presentation_version"] = "pre-scope-refresh-test"
            self.assertTrue(store.save_view("technical-patient", 1, published))
            # The end occurred before the published as_of, but arrived later.
            # A clock filter cannot substitute for the review boundary.
            store.ingest("technical-patient", "pending", "2026-05-20T14:00:00+03:00", [end], preserve_view=True)
            proposed = project([order_row, end_row], [order, end], as_of="2026-05-20T14:00:00+03:00", version=2, previous=published)
            proposal_id = store.save_proposal("technical-patient", 2, proposed)
            app = app_module.create_app(settings, service, case_catalog={}, record_trial_catalog={}, knowledge_store=drafts)
            with TestClient(app) as client:
                before = client.get("/api/patients/technical-patient/pathway?audience=patient")
                self.assertEqual(before.status_code, 200, before.text)
                self.assertEqual(before.json()["version"], 1)
                self.assertTrue(before.json()["review_pending"])
                self.assertEqual(applicability(all_activities(before.json()))["state"], "current")
                self.assertNotIn(end.key, {key for a in all_activities(before.json()) for key in a["source_keys"]})
                self.assertEqual(store.published_view("technical-patient"), published)
                self.assertEqual(store.pending_proposal("technical-patient")["proposal_id"], proposal_id)
                confirmed = client.post("/api/patients/technical-patient/review/confirm", json={"proposal_id": proposal_id})
                self.assertEqual(confirmed.status_code, 200, confirmed.text)
                after = client.get("/api/patients/technical-patient/pathway?audience=patient").json()
                self.assertEqual(after["version"], 2)
                self.assertFalse(after["review_pending"])
                self.assertEqual(applicability(all_activities(after))["state"], "ended")
                self.assertEqual(by_fact(after, "instruction")["facts"][0]["status"], "ordered")
                self.assertFalse(any("instruction" in item.get("fact_ids", [])
                                     for item in after["patient_summary"]["home"]["actions"]))


if __name__ == "__main__":
    unittest.main()
