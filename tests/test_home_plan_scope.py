"""Source-section scope recovery, without a disease or advice-word template."""
from copy import deepcopy
from hashlib import sha256
import unittest

from pathway_generator.extraction import canonical, prepare_extraction, validate_extraction
from pathway_generator.instruction_applicability import annotate_applicability, fact_is_current_patient_task
from pathway_generator.models import Extraction, Fact, SourceEnvelope


QUOTE = "Keep the illustrated comfort diary."
EPISODE = "episode-unfamiliar-23"


def source(content=None, episode=EPISODE):
    payload = {"content": content or "Assessment: An unfamiliar condition was discussed.\nHome plan: " + QUOTE + "\nFollow-up: A nurse review is planned."}
    if episode is not None:
        payload["conditionEpisodeId"] = episode
    return SourceEnvelope(key="unfamiliar-note", identity={"systemId": "offline", "sourcePatientId": "one", "recordId": "note-23"},
        revisionId="r1", operation="create", organizationId="offline", unitId="clinic", authorRole="Clinician",
        authoredAt="2026-06-03T12:00:00+03:00", clinicalTime="2026-06-03T11:50:00+03:00", sourcePayload=payload)


def fact(text=QUOTE, **changes):
    row = dict(fact_type="instruction", activity_type="care", activity_name="Recorded home care",
        care_track="unfamiliar-condition", phase="treatment", status="active", text=text,
        patient_action=True, evidence_quotes=[text])
    row.update(changes)
    return Fact(**row)


def prepared(src, row):
    value = validate_extraction(Extraction(document_kind="Clinician note", title="Unfamiliar care", facts=[row]), src)
    return value, prepare_extraction(value, src)


def identity(src, row):
    clinical = row.model_dump(exclude={"care_track_title", "concept_keys", "patient_title", "patient_text",
        "episode_id", "responsible_party", "responsibility_text", "instruction_scope", "scope_transition"})
    return sha256(canonical([src.identity.token(), src.revisionId, 0, clinical]).encode()).hexdigest()


class HomePlanScopeTests(unittest.TestCase):
    def test_unfamiliar_home_care_uses_exact_paragraph_and_real_episode_without_changing_facts(self):
        for kind in ("instruction", "work_plan"):
            for metadata in (None, {"kind": "unknown", "text": QUOTE, "evidence_quotes": [QUOTE]}):
                with self.subTest(kind=kind, metadata=metadata):
                    src = source()
                    original = validate_extraction(Extraction(document_kind="Clinician note", title="Unfamiliar care",
                        facts=[fact(fact_type=kind, instruction_scope=metadata)]), src)
                    before = deepcopy(original.model_dump())
                    result = prepare_extraction(original, src)
                    row = result.facts[0]
                    self.assertEqual(row.instruction_scope.model_dump(exclude_none=True), {
                        "kind": "episode", "text": "Home plan: " + QUOTE, "reference_id": EPISODE,
                        "evidence_quotes": ["Home plan: " + QUOTE, EPISODE]})
                    self.assertEqual(row.model_dump(exclude={"instruction_scope"}),
                                     original.facts[0].model_dump(exclude={"instruction_scope"}))
                    self.assertEqual(identity(src, row), identity(src, original.facts[0]))
                    self.assertEqual(original.model_dump(), before)

    def test_no_episode_or_no_home_plan_heading_does_not_upgrade_unknown(self):
        for src in (source(episode=None), source("Assessment: " + QUOTE),
                    source("Previous plan: " + QUOTE)):
            with self.subTest(content=src.sourcePayload):
                _, result = prepared(src, fact())
                self.assertEqual(result.facts[0].instruction_scope.kind, "unknown")

    def test_medicine_orders_and_nonpatient_or_inactive_facts_are_not_upgraded(self):
        for changes in ({"activity_type": "medication"}, {"fact_type": "order"},
                        {"patient_action": False}, {"responsible_party": "care_team", "responsibility_text": QUOTE},
                        {"responsible_party": "caregiver", "responsibility_text": QUOTE},
                        {"is_historical": True}, {"is_negated": True},
                        {"status": "completed"}, {"status": "unknown"}, {"status": "conditional"}):
            with self.subTest(changes=changes):
                _, result = prepared(source(), fact(**changes))
                self.assertEqual(result.facts[0].instruction_scope.kind, "unknown")

    def test_finer_unknown_limits_and_known_scopes_are_preserved(self):
        content = "Home plan: " + QUOTE + " If a stated event occurs. Until the review. On 2026-06-04 at 08:00."
        for changes in ({"reference_id": EPISODE}, {"stage": "Until the review."},
                        {"condition": "If a stated event occurs."}, {"end_condition": "Until the review."},
                        {"starts_at": "2026-06-04T08:00:00+03:00"}, {"ends_at": "2026-06-04"},
                        {"kind": "ongoing"}):
            metadata = dict(kind="unknown", text=content, evidence_quotes=[content, EPISODE], **changes) if "kind" not in changes else dict(text=content, evidence_quotes=[content], **changes)
            with self.subTest(changes=changes):
                _, result = prepared(source(content), fact(instruction_scope=metadata))
                self.assertEqual(result.facts[0].instruction_scope.model_dump(exclude_none=True), metadata)

    def test_finer_limit_in_fact_text_cannot_be_lost_by_an_empty_unknown_scope(self):
        for text in ("Keep the diary if symptoms return.", "Keep the diary until review.",
                     "Keep the diary for 2 days.", "Keep the diary for two days.",
                     "Keep the diary for at least three days.", "Record the diary at 08:00."):
            with self.subTest(text=text):
                _, result = prepared(source("Home plan: " + text), fact(text))
                self.assertEqual(result.facts[0].instruction_scope.kind, "unknown")

    def test_evidence_from_another_section_or_crossing_a_blank_paragraph_is_not_rebound(self):
        for content in ("Home plan: Another instruction.\nFollow-up: " + QUOTE,
                        "Home plan: Another instruction.\n\n" + QUOTE):
            with self.subTest(content=content):
                _, result = prepared(source(content), fact())
                self.assertEqual(result.facts[0].instruction_scope.kind, "unknown")

    def test_multiline_home_paragraph_and_neighbouring_medicine_condition_do_not_hide_independent_care(self):
        text = "Use the illustrated diary."
        content = "Home plan: " + text + "\nAsk about medicine only as discussed.\nFollow-up: Review arranged."
        _, result = prepared(source(content), fact(text))
        self.assertEqual(result.facts[0].instruction_scope.text,
                         "Home plan: " + text + "\nAsk about medicine only as discussed.")

    def test_episode_scope_stops_on_documented_episode_end_without_turning_care_into_an_event(self):
        _, result = prepared(source(), fact())
        row = result.facts[0].model_dump()
        row.update(fact_id="home-care", source_key="home-note", clinical_time="2026-06-03T11:50:00+03:00",
                   encounter_id="result-call")
        ending = dict(fact_id="episode-end", source_key="followup", fact_type="outcome", status="confirmed",
            clinical_time="2026-06-05T11:00:00+03:00", episode_id=EPISODE, encounter_id="followup-call",
            scope_transition={"kind": "scope_ended", "scope_kind": "episode", "reference_id": EPISODE,
                "text": "This episode has resolved.", "evidence_quotes": ["This episode has resolved.", EPISODE]})
        activities = [{"facts": [row]}]
        annotate_applicability(activities, "2026-06-03T12:00:00+03:00")
        state = activities[0]["instruction_applicability"]["home-care"]
        self.assertEqual((state["state"], state["reason"]), ("current", "recorded_context_plan"))
        self.assertTrue(fact_is_current_patient_task(row, state))
        activities.append({"facts": [ending]})
        annotate_applicability(activities, "2026-06-05T12:00:00+03:00")
        state = activities[0]["instruction_applicability"]["home-care"]
        self.assertEqual((state["state"], state["reason"]), ("ended", "recorded_context_ended"))
        self.assertFalse(fact_is_current_patient_task(row, state))
        self.assertIsNone(result.facts[0].scope_transition)

    def test_another_episode_end_cannot_close_home_care_even_when_an_encounter_is_shared(self):
        _, result = prepared(source(), fact())
        row = result.facts[0].model_dump()
        row.update(fact_id="home-care", source_key="home-note", clinical_time="2026-06-03T11:50:00+03:00",
                   encounter_id="shared-review")
        for episode, reference in (("another-episode", "another-episode"),
                                   ("another-episode", EPISODE), (EPISODE, "another-episode")):
            with self.subTest(episode=episode, reference=reference):
                ending = dict(fact_id="other-end", source_key="other-followup", fact_type="outcome", status="confirmed",
                    clinical_time="2026-06-05T11:00:00+03:00", episode_id=episode, encounter_id="shared-review",
                    scope_transition={"kind": "scope_ended", "scope_kind": "episode", "reference_id": reference,
                        "text": "This episode has resolved.", "evidence_quotes": ["This episode has resolved.", reference]})
                activities = [{"facts": [row]}, {"facts": [ending]}]
                annotate_applicability(activities, "2026-06-05T12:00:00+03:00")
                state = activities[0]["instruction_applicability"]["home-care"]
                self.assertEqual((state["state"], state["reason"]), ("current", "recorded_context_plan"))


if __name__ == "__main__":
    unittest.main()
