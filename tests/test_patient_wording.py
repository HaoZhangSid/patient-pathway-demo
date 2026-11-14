"""Isolated wording contracts; fake provider only, no external model requests."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from pathway_generator.config import Settings
from pathway_generator.models import Extraction, Fact, SourceEnvelope
from pathway_generator.store import Store
from pathway_generator.wording import FIELDS, PatientWording, WordingBatch, WordingItem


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
