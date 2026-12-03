"""Isolated wording contracts; fake provider only, no external model requests."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pathway_generator.config import Settings
from pathway_generator.models import Extraction, Fact, SourceEnvelope
from pathway_generator.store import Store
from pathway_generator.wording import FIELDS, PatientWording, WordingBatch, WordingItem, needs_wording, wording_issues, _field_issues


WHEN = "2026-03-12T10:00:00+02:00"


def source():
    return SourceEnvelope(key="clinical-note", identity={"systemId": "technical-fixture",
        "sourcePatientId": "local-patient", "recordId": "NOTE-1"}, revisionId="r1",
        operation="create", organizationId="technical-fixture", unitId="clinic",
        authorRole="physician", authoredAt=WHEN, clinicalTime=WHEN,
        sourcePayload={"content": "MRI performed. No bone infection seen.\nThe nurse will call the patient.\nTake flucloxacillin 500 mg four times daily for 7 days."})


def extraction():
    common = dict(care_track="foot", phase="investigation")
    return Extraction(document_kind="Note", title="Recorded care", facts=[
        Fact(**common, fact_type="result", activity_type="test", activity_name="Foot MRI",
            status="final", text="MRI performed. No bone infection seen.",
            evidence_quotes=["MRI performed. No bone infection seen."], occurred_at=WHEN,
            details=[{"name": "body site", "value": "foot", "evidence_quote": "MRI performed."}]),
        Fact(**common, fact_type="work_plan", activity_type="communication", activity_name="Nurse call",
            status="planned", text="The nurse will call the patient.",
            evidence_quotes=["The nurse will call the patient."], patient_action=False),
        Fact(**common, fact_type="instruction", activity_type="medication", activity_name="Flucloxacillin prescription",
            status="active", text="Take flucloxacillin 500 mg four times daily for 7 days.",
            evidence_quotes=["Take flucloxacillin 500 mg four times daily for 7 days."], patient_action=True),
    ])


def proposed():
    return WordingBatch(items=[
        WordingItem(fact_index=0, patient_title="Your foot MRI result",
            patient_text="The MRI is complete. No bone infection was seen."),
        WordingItem(fact_index=1, patient_title="The nurse will call you",
            patient_text="The nurse will call you.", responsible_party="care_team",
            responsibility_text="The nurse will call the patient."),
        WordingItem(fact_index=2, patient_title="Your flucloxacillin prescription",
            patient_text="Take flucloxacillin 500 mg four times daily for 7 days."),
    ])


def clinical(value):
    return [fact.model_dump(exclude=FIELDS) for fact in value.facts]


class PatientWordingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = Store(":memory:")
        self.settings = Settings("https://example.invalid/v1", "test-secret", "gpt-6.1-sol", Path(":memory:"), max_concurrency=2)
        self.wording = PatientWording(self.settings, self.store)
        await self.wording.client.close()
        self.calls = []
        self.answer = proposed()
        async def parse(**kwargs):
            self.calls.append(kwargs)
            return self.response(self.answer)
        self.install(parse)

    async def asyncTearDown(self):
        await self.wording.close()
        self.store.close()

    def response(self, answer):
        return SimpleNamespace(model="gpt-6.1-sol", usage=SimpleNamespace(model_dump=lambda: {
            "prompt_tokens": 120, "completion_tokens": 90}),
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=answer))])

    def install(self, parse):
        async def close():
            pass
        self.wording.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)), close=close)

    async def test_batches_one_document_and_preserves_all_clinical_values(self):
        original = extraction()
        before = deepcopy(original.model_dump())
        enriched, metrics = await self.wording.enrich(original, source(), "demo-patient")
        self.assertEqual(len(self.calls), 1)
        material = json.loads(self.calls[0]["messages"][1]["content"])
        self.assertEqual([fact["fact_index"] for fact in material["facts"]], [0, 1, 2])
        self.assertEqual(self.calls[0]["model"], "gpt-6.1-sol")
        self.assertEqual(clinical(enriched), clinical(original))
        self.assertEqual(original.model_dump(), before)
        self.assertEqual(enriched.facts[0].patient_title, "Your foot MRI result")
        self.assertEqual(enriched.facts[1].responsible_party, "care_team")
        self.assertEqual(metrics["model_calls"], 1)
        self.assertEqual(metrics["prompt_tokens"], 120)
        cached = self.store.get_cached(metrics["cache_key"])["extraction"]
        self.assertNotIn("facts", cached)
        self.assertEqual(set(cached), {"items"})

    async def test_cache_is_independent_of_patient_binding_but_invalidates_on_correction(self):
        value, first = await self.wording.enrich(extraction(), source(), "demo-one")
        other_session = source().model_copy(deep=True)
        other_session.identity.sourcePatientId = "another-local-patient"
        other_session.key = "another-session-key"
        cached, metrics = await self.wording.enrich(extraction(), other_session, "demo-two")
        self.assertTrue(metrics["cache_hit"])
        self.assertEqual(metrics["model_calls"], 0)
        self.assertEqual(value, cached)
        corrected = other_session.model_copy(deep=True)
        corrected.revisionId = "r2"
        corrected.operation = "correct"
        corrected.sourcePayload["content"] += "\nReport amended."
        await self.wording.enrich(extraction(), corrected, "demo-two")
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(first["cache_key"].startswith("patient-wording:"))

    async def test_preserves_existing_valid_wording_and_named_responsibility(self):
        original = extraction()
        original.facts[0].patient_title = "MRI report"
        original.facts[0].patient_text = "MRI performed. No bone infection seen."
        original.facts[1].responsible_party = "caregiver"
        enriched, _ = await self.wording.enrich(original, source())
        self.assertEqual(enriched.facts[0].patient_title, "MRI report")
        self.assertEqual(enriched.facts[0].patient_text, original.facts[0].patient_text)
        self.assertEqual(enriched.facts[1].responsible_party, "caregiver")

    async def test_known_actor_can_receive_exact_missing_quote_without_reassignment(self):
        original = extraction()
        original.facts[1].responsible_party = "care_team"
        enriched, _ = await self.wording.enrich(original, source())
        self.assertEqual(enriched.facts[1].responsible_party, "care_team")
        self.assertEqual(enriched.facts[1].responsibility_text, "The nurse will call the patient.")

    async def test_fully_worded_fact_with_no_recorded_actor_does_not_call_model(self):
        original = extraction()
        original.facts = original.facts[:1]
        original.facts[0].patient_title = "MRI report"
        original.facts[0].patient_text = original.facts[0].text
        enriched, metrics = await self.wording.enrich(original, source())
        self.assertEqual(enriched, original)
        self.assertEqual(self.calls, [])
        self.assertEqual(metrics["status"], "already_present")

    def single(self, text, title="Your recorded result", patient_text=None):
        original = extraction()
        original.facts = original.facts[:1]
        fact = original.facts[0]
        fact.text = text
        fact.evidence_quotes = [text]
        fact.patient_title = title
        fact.patient_text = text if patient_text is None else patient_text
        src = source()
        src.sourcePayload["content"] = text
        return original, src

    async def test_existing_fixed_terms_are_simplified_without_a_model_call(self):
        original, src = self.single("The wound was fully epithelialized with no drainage.")
        before = original.model_dump()
        self.assertTrue(needs_wording(original.facts[0], src))
        enriched, metrics = await self.wording.enrich(original, src)
        self.assertNotEqual(enriched.facts[0].patient_text, original.facts[0].patient_text)
        self.assertNotIn("epithelialized", enriched.facts[0].patient_text.casefold())
        self.assertIn("no", enriched.facts[0].patient_text.casefold())
        self.assertEqual(clinical(enriched), clinical(original))
        self.assertEqual(original.model_dump(), before)
        self.assertFalse(needs_wording(enriched.facts[0], src))
        self.assertEqual(self.calls, [])
        self.assertGreater(metrics["local_fields"], 0)
        self.assertEqual(metrics["remaining_fact_count"], 0)

    async def test_existing_hard_prose_is_rewritten_but_simple_title_is_retained(self):
        text = ("The examination was performed after the clinic visit, and the wound was assessed "
                "during the consultation, while the recorded observations were "
                "reviewed and documented in the clinical record after the assessment.")
        original, src = self.single(text, "Your wound check")
        self.answer = WordingBatch(items=[WordingItem(fact_index=0, patient_title="A completed assessment",
            patient_text="The wound was checked after the clinic visit. The findings were recorded after the check.")])
        self.assertIn("patient_text", wording_issues(original.facts[0], src))
        enriched, metrics = await self.wording.enrich(original, src)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(enriched.facts[0].patient_title, "Your wound check")
        self.assertEqual(enriched.facts[0].patient_text, self.answer.items[0].patient_text)
        self.assertEqual(clinical(enriched), clinical(original))
        self.assertEqual(metrics["remaining_fact_count"], 0)
        sent = json.loads(self.calls[0]["messages"][1]["content"])["facts"][0]
        self.assertEqual(sent["text"], text, "编辑提示不能替代原始事实")
        self.assertEqual(sent["existing_patient_wording"], {"patient_title":"Your wound check", "patient_text":text})
        self.assertIn("long_sentence", sent["wording_issues"]["patient_text"])
        self.assertNotIn("patient_title", sent["wording_issues"], "简单标题没有要求重写")

    async def test_cache_tracks_the_wording_and_issue_context_sent_to_the_model(self):
        original, src = self.single("ABPI performed.", "Your circulation check")
        self.answer = WordingBatch(items=[WordingItem(fact_index=0,
            patient_title="Your circulation check",
            patient_text="The blood pressure in your ankle was compared with the blood pressure in your arm.")])
        first, first_metrics = await self.wording.enrich(original, src)
        changed_wording = original.model_copy(deep=True)
        changed_wording.facts[0].patient_text = "ABPI was performed."
        second, second_metrics = await self.wording.enrich(changed_wording, src)
        self.assertNotEqual(first_metrics["cache_key"], second_metrics["cache_key"])
        self.assertFalse(second_metrics["cache_hit"])
        self.assertEqual(len(self.calls), 2)
        sent = json.loads(self.calls[1]["messages"][1]["content"])["facts"][0]
        self.assertEqual(sent["text"], "ABPI performed.")
        self.assertEqual(sent["existing_patient_wording"]["patient_text"], "ABPI was performed.")
        self.assertIn("unexplained_abbreviation:ABPI", sent["wording_issues"]["patient_text"])
        self.assertEqual(clinical(first), clinical(second))

    async def test_an_unconfigured_abbreviation_uses_the_generic_quality_route(self):
        original, src = self.single("ABPI performed.", "Your circulation check")
        self.answer = WordingBatch(items=[WordingItem(fact_index=0,
            patient_title="Your circulation check",
            patient_text="The blood pressure in your ankle was compared with the blood pressure in your arm.")])
        self.assertTrue(needs_wording(original.facts[0], src))
        enriched, metrics = await self.wording.enrich(original, src)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(enriched.facts[0].patient_text, self.answer.items[0].patient_text)
        self.assertEqual(metrics["status"], "completed")
        self.assertEqual(clinical(enriched), clinical(original))

    async def test_unreadable_candidate_is_cached_as_partial_without_repeated_model_calls(self):
        original, src = self.single("ABPI performed.", "Your circulation check")
        self.answer = WordingBatch(items=[WordingItem(fact_index=0,
            patient_title="Your circulation check", patient_text="ABPI performed.")])
        enriched, metrics = await self.wording.enrich(original, src)
        self.assertEqual(enriched, original)
        self.assertEqual(metrics["status"], "partial")
        self.assertEqual(metrics["remaining_fact_count"], 1)
        self.assertEqual(self.store.get_cached(metrics["cache_key"])["metrics"]["status"], "partial")
        again, reused = await self.wording.enrich(original, src)
        self.assertEqual(again, original)
        self.assertTrue(reused["cache_hit"])
        self.assertEqual(reused["status"], "partial")
        self.assertEqual(reused["remaining_fact_count"], 1)
        self.assertEqual(reused["model_calls"], 0)
        # 第一次处理时对仍无可用文字的事实重试一次（共两次调用）；之后的记录复用缓存，不再调用。
        self.assertEqual(metrics["model_calls"], 2)
        self.assertEqual(len(self.calls), 2)
        self.assertIn("previous_attempt_problems", self.calls[1]["messages"][1]["content"])

    async def test_model_failure_keeps_nonempty_hard_wording_and_existing_state(self):
        original, src = self.single("ABPI performed.", "Your circulation check")
        async def parse(**kwargs):
            raise RuntimeError("provider unavailable")
        self.install(parse)
        enriched, metrics = await self.wording.enrich(original, src)
        self.assertEqual(enriched, original)
        self.assertEqual(metrics["status"], "failed")
        self.assertEqual(metrics["remaining_fact_count"], 1)

    async def test_uncertain_bone_finding_cannot_become_a_negative_or_confirmed_result(self):
        original, src = self.single("The radiograph could not exclude early osteomyelitis.",
            "Your foot X-ray", patient_text="")
        self.answer = WordingBatch(items=[WordingItem(fact_index=0,
            patient_title="Your foot X-ray", patient_text="The X-ray did not show early bone infection.")])
        enriched, metrics = await self.wording.enrich(original, src)
        self.assertEqual(enriched.facts[0].patient_text, "")
        self.assertEqual(metrics["status"], "partial")
        self.answer.items[0].patient_text = "The X-ray could not rule out early bone infection."
        src.revisionId = "r2"
        enriched, metrics = await self.wording.enrich(original, src)
        self.assertEqual(enriched.facts[0].patient_text, self.answer.items[0].patient_text)
        self.assertEqual(metrics["remaining_fact_count"], 0)
        self.assertEqual(clinical(enriched), clinical(original))

    async def test_rewriting_cannot_change_left_to_right_or_omit_a_recorded_side(self):
        original, src = self.single("The left foot was assessed.", "Your foot check", patient_text="")
        for index, candidate in enumerate(("The right foot was checked.", "The foot was checked.")):
            src.revisionId = f"r{index}"
            self.answer = WordingBatch(items=[WordingItem(fact_index=0,
                patient_title="Your foot check", patient_text=candidate)])
            enriched, metrics = await self.wording.enrich(original, src)
            self.assertEqual(enriched.facts[0].patient_text, "")
            self.assertEqual(metrics["status"], "partial")
        self.answer.items[0].patient_text = "The left foot was checked."
        src.revisionId = "r3"
        enriched, _ = await self.wording.enrich(original, src)
        self.assertEqual(enriched.facts[0].patient_text, "The left foot was checked.")

    async def test_existing_complex_medicine_is_never_simplified_as_prose(self):
        text = ("Take insulin 4 units before breakfast only if glucose is above 10 mmol/l; "
                "do not repeat before checking glucose after 2 hours.")
        original, src = self.single(text, "Your insulin instructions")
        original.facts[0].activity_type = "medication"
        original.facts[0].patient_action = True
        original.facts[0].status = "active"
        enriched, metrics = await self.wording.enrich(original, src)
        self.assertEqual(enriched, original)
        self.assertEqual(self.calls, [])
        self.assertEqual(metrics["remaining_fact_count"], 0)

    async def test_hyphenated_body_side_and_spaced_body_side_are_equivalent(self):
        for index, text in enumerate((
                "Left-foot MRI showed no marrow signal findings diagnostic of osteomyelitis.",
                "Left foot MRI showed no marrow signal findings diagnostic of osteomyelitis.")):
            original, src = self.single(text, "Your foot scan")
            src.revisionId = f"side-r{index}"
            self.answer = WordingBatch(items=[WordingItem(fact_index=0,
                patient_title="Your foot scan",
                patient_text="The MRI of your left foot showed no changes in the bone marrow that would confirm a bone infection.")])
            enriched, metrics = await self.wording.enrich(original, src)
            self.assertEqual(enriched.facts[0].patient_text, self.answer.items[0].patient_text)
            self.assertEqual(metrics["status"], "completed")
            self.assertEqual(clinical(enriched), clinical(original))
            sent = json.loads(self.calls[-1]["messages"][1]["content"])["facts"][0]
            self.assertIn("clinical_phrase:diagnostic_of", sent["wording_issues"]["patient_text"])
            self.assertIn("bone infection", sent["existing_patient_wording"]["patient_text"])
            self.assertNotIn("osteomyelitis", sent["existing_patient_wording"]["patient_text"])
            self.assertEqual(sent["text"], original.facts[0].text)
        # A true change of side is still unsafe, including when one uses a hyphen.
        original.facts[0].patient_text = ""
        src.revisionId = "wrong-side"
        self.answer.items[0].patient_text = "The MRI of your right-foot showed no signs of a bone infection."
        enriched, metrics = await self.wording.enrich(original, src)
        self.assertEqual(enriched.facts[0].patient_text, "")
        self.assertEqual(metrics["status"], "partial")

    async def test_dated_recorded_history_accepts_present_perfect_without_losing_the_past(self):
        original, src = self.single("Established type 1 diabetes has been recorded since 1999.",
            "Type 1 diabetes history", patient_text="")
        original.facts[0].is_historical = True
        for index, candidate in enumerate((
                "Type 1 diabetes has been recorded since 1999.",
                "Type 1 diabetes recorded since 1999.",
                "Your record says you have had type 1 diabetes since 1999.")):
            src.revisionId = f"history-r{index}"
            self.answer = WordingBatch(items=[WordingItem(fact_index=0,
                patient_title="Type 1 diabetes history", patient_text=candidate)])
            enriched, metrics = await self.wording.enrich(original, src)
            self.assertEqual(enriched.facts[0].patient_text, candidate)
            self.assertEqual(metrics["status"], "completed")
            self.assertEqual(clinical(enriched), clinical(original))
        for index, candidate in enumerate((
                "You have type 1 diabetes. The year is 1999.",
                "Type 1 diabetes is recorded today. The year is 1999.")):
            src.revisionId = f"not-history-r{index}"
            self.answer.items[0].patient_text = candidate
            enriched, metrics = await self.wording.enrich(original, src)
            self.assertEqual(enriched.facts[0].patient_text, "")
            self.assertEqual(metrics["status"], "partial")

    def test_sourced_glossary_note_explains_a_term_without_accepting_hard_phrases(self):
        fact = extraction().facts[0]
        self.assertEqual(_field_issues(fact, "patient_text", "The scan showed no changes in the bone marrow."), [])
        issues = _field_issues(fact, "patient_text", "No bone marrow signs diagnostic of infection.")
        self.assertIn("clinical_phrase:diagnostic_of", issues)
        self.assertIn("clinical_phrase:marrow_findings", issues)
        self.assertNotIn("unexplained_term:bone-marrow", issues)
        self.assertIn("unexplained_abbreviation:ABPI", _field_issues(fact, "patient_text", "ABPI performed."))
        self.assertIn("medical_word:nephrectomy", _field_issues(fact, "patient_text", "Nephrectomy completed."))
        long_sentence = "The bone marrow " + "was checked and recorded " * 8 + "."
        self.assertIn("long_sentence", _field_issues(fact, "patient_text", long_sentence))

    def test_glossary_term_requires_explanation_and_source_and_explain_mode(self):
        fact = extraction().facts[0]
        for incomplete in (
                {"term_id":"bone-marrow", "mode":"replace", "source_url":"https://example.org", "explanation":"Tissue inside bone."},
                {"term_id":"bone-marrow", "mode":"explain", "source_url":"", "explanation":"Tissue inside bone."},
                {"term_id":"bone-marrow", "mode":"explain", "source_url":"https://example.org", "explanation":""}):
            with patch("pathway_generator.wording.term_explanations", return_value=[incomplete]):
                self.assertIn("unexplained_term:bone-marrow", _field_issues(fact, "patient_text", "Bone marrow was checked."))

    async def test_rejects_changed_negation_and_dose_but_retains_original_facts(self):
        self.answer.items[0].patient_text = "The MRI is complete. Bone infection was seen."
        self.answer.items[2].patient_text = "Take flucloxacillin 1000 mg four times daily for 7 days."
        self.answer.items[2].patient_title = "Take 1000 mg"
        original = extraction()
        original.facts[0].patient_text = "The MRI is complete. Bone infection was seen."
        # An invalid legacy field may be replaced, but is never accepted as an
        # existing valid field. This first attempt also has no safe replacement.
        enriched, _ = await self.wording.enrich(original, source())
        self.assertEqual(enriched.facts[0].patient_text, original.facts[0].patient_text)
        self.assertIsNone(enriched.facts[2].patient_text)
        self.assertIsNone(enriched.facts[2].patient_title)
        self.assertEqual(clinical(enriched), clinical(original))

    async def test_replaces_invalid_legacy_wording_with_a_valid_candidate(self):
        original = extraction()
        original.facts[0].patient_text = "Bone infection was seen."
        enriched, _ = await self.wording.enrich(original, source())
        self.assertEqual(enriched.facts[0].patient_text, self.answer.items[0].patient_text)

    async def test_care_team_duty_cannot_become_patient_command_or_responsibility(self):
        self.answer.items[1] = WordingItem(fact_index=1, patient_title="Call the clinic",
            patient_text="You must call the clinic.", responsible_party="patient",
            responsibility_text="The nurse will call the patient.")
        original = extraction()
        enriched, _ = await self.wording.enrich(original, source())
        fact = enriched.facts[1]
        self.assertIsNone(fact.patient_title)
        self.assertIsNone(fact.patient_text)
        self.assertEqual(fact.responsible_party, "unknown")
        self.assertFalse(fact.patient_action)

    async def test_responsibility_from_a_different_fact_or_fabricated_quote_is_rejected(self):
        self.answer.items[0].responsible_party = "care_team"
        self.answer.items[0].responsibility_text = "The nurse will call the patient."
        self.answer.items[1].responsibility_text = "The nurse will call the patient tomorrow."
        enriched, _ = await self.wording.enrich(extraction(), source())
        self.assertEqual(enriched.facts[0].responsible_party, "unknown")
        self.assertEqual(enriched.facts[1].responsible_party, "unknown")

    async def test_provider_failure_and_missing_configuration_preserve_source_without_caching(self):
        async def parse(**kwargs):
            raise RuntimeError("test-secret private source sentence")
        self.install(parse)
        original = extraction()
        enriched, metrics = await self.wording.enrich(original, source())
        self.assertEqual(enriched, original)
        self.assertEqual(metrics["status"], "failed")
        self.assertIsNone(self.store.get_cached(metrics["cache_key"]))
        self.assertNotIn("test-secret", str(self.store.get_calls()))
        self.assertNotIn("private source sentence", str(self.store.get_calls()))
        self.wording.settings = Settings("", "", "gpt-6.1-sol", Path(":memory:"))
        enriched, metrics = await self.wording.enrich(original, source())
        self.assertEqual(enriched, original)
        self.assertEqual(metrics["status"], "not_configured")
        self.assertEqual(metrics["model_calls"], 0)

    async def test_duplicate_inflight_requests_share_one_model_call(self):
        async def parse(**kwargs):
            self.calls.append(kwargs)
            await asyncio.sleep(0)
            return self.response(proposed())
        self.install(parse)
        results = await asyncio.gather(*(self.wording.enrich(extraction(), source()) for _ in range(5)))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(sum(metrics["model_calls"] for _, metrics in results), 1)
        self.assertEqual(len(self.store.get_calls()), 1)

    async def test_concurrent_documents_obey_configured_limit(self):
        running = peak = 0
        async def parse(**kwargs):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1
            return self.response(proposed())
        self.install(parse)
        sources = [source().model_copy(deep=True) for _ in range(5)]
        for i, src in enumerate(sources):
            src.revisionId = f"r{i}"
        await asyncio.gather(*(self.wording.enrich(extraction(), src) for src in sources))
        self.assertEqual(peak, 2)

    async def test_duplicate_or_unrequested_indices_are_not_applied(self):
        self.answer.items.extend([self.answer.items[0].model_copy(), WordingItem(fact_index=99,
            patient_title="Unexpected fact", patient_text="Unexpected fact")])
        enriched, _ = await self.wording.enrich(extraction(), source())
        self.assertIsNone(enriched.facts[0].patient_title)
        self.assertEqual(len(enriched.facts), 3)
        self.assertEqual(enriched.facts[1].patient_title, "The nurse will call you")

    async def test_shutdown_cancels_inflight_request_without_caching(self):
        entered = asyncio.Event()
        never = asyncio.Event()
        async def parse(**kwargs):
            entered.set()
            await never.wait()
        self.install(parse)
        task = asyncio.create_task(self.wording.enrich(extraction(), source()))
        await entered.wait()
        await self.wording.close()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.store.get_calls()[0]["status"], "cancelled")
        self.assertIsNone(self.store.get_cached(self.wording.cache_key(extraction(), source())))


if __name__ == "__main__":
    unittest.main()
