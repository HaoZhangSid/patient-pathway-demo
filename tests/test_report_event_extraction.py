"""报告动作补充的来源边界；仅使用假模型和内存数据库。"""
import asyncio
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest

from pathway_generator.config import Settings
from pathway_generator.cases import load_cases
from pathway_generator.extraction import Extractor, ScopeFactSupplement, ScopeSupplement, SourceScopeSupplement
from pathway_generator.models import Extraction, Fact, ReportEvent, SourceEnvelope
from pathway_generator.report_event_extraction import ReportEventBatch, ReportEventEnricher, ReportEventItem
from pathway_generator.store import Store


WHEN = "2026-02-04T12:30:00+02:00"


def fixture(text="The physician reviewed the tissue culture result.", *, historical=False, heading="Physician note"):
    source = SourceEnvelope(key="note", identity={"systemId": "fixture", "sourcePatientId": "patient", "recordId": "NOTE-1"},
        revisionId="r1", operation="create", organizationId="fixture", unitId="clinic", authorRole="physician",
        authoredAt=WHEN, clinicalTime=WHEN, sourcePayload={"documentType": heading, "content": text})
    facts = Extraction(document_kind=heading, title="Recorded assessment", facts=[Fact(
        fact_type="procedure", activity_type="test", activity_name="Recorded result assessment", care_track="general",
        phase="investigation", status="completed", text=text, evidence_quotes=[text],
        occurred_at=WHEN, is_historical=historical)])
    return source, facts


def event(text, *, object_text="the tissue culture result", action="review", **fields):
    return ReportEvent(action=action, status="completed", object_text=object_text, evidence_quote=text, **fields)


def batch(*events):
    return ReportEventBatch(items=[ReportEventItem(fact_index=0, report_events=list(events))])


def clinical(extraction):
    return [fact.model_dump(exclude={"report_events", "report_events_verified"}) for fact in extraction.facts]


class ReportEventExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = Store(":memory:")
        self.settings = Settings("https://example.invalid/v1", "fixture-key", "gpt-6.1-sol", Path(":memory:"))
        self.calls = []
        self.answer = ReportEventBatch(items=[])
        self.failure = None
        async def parse(**kwargs):
            self.calls.append(kwargs)
            await asyncio.sleep(0)
            if self.failure:
                raise self.failure
            return SimpleNamespace(model="gpt-6.1-sol", usage=SimpleNamespace(model_dump=lambda: {
                "prompt_tokens": 90, "completion_tokens": 40}), choices=[SimpleNamespace(message=SimpleNamespace(parsed=self.answer))])
        self.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)))
        self.enricher = ReportEventEnricher(self.settings, self.store, self.client, asyncio.Semaphore(2))

    async def asyncTearDown(self):
        await self.enricher.close()
        self.store.close()

    async def test_optional_metadata_preserves_every_clinical_value_and_input(self):
        source, facts = fixture()
        before = deepcopy(facts.model_dump())
        self.answer = batch(event(source.sourcePayload["content"], performer_role="physician"))
        result, metrics = await self.enricher.enrich(facts, source)
        self.assertEqual(facts.model_dump(), before)
        self.assertEqual(clinical(result), clinical(facts))
        self.assertEqual(result.facts[0].report_events[0].performer_role, "physician")
        self.assertEqual(metrics["event_count"], 1)
        self.assertTrue(result.facts[0].report_events_verified)
        self.assertEqual(metrics["prompt_tokens"], 90)
        self.assertTrue(metrics["cache_key"].startswith("report-events:"))

    async def test_cached_metadata_is_revalidated_without_model_call(self):
        source, facts = fixture()
        self.answer = batch(event(source.sourcePayload["content"]))
        await self.enricher.enrich(facts, source)
        result, metrics = await self.enricher.enrich(facts, source)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(metrics["cache_hit"])
        self.assertEqual(metrics["model_calls"], 0)
        self.assertEqual(len(result.facts[0].report_events), 1)

    async def test_invented_quote_or_object_is_rejected(self):
        source, facts = fixture()
        self.answer = batch(event("The physician explained the tissue culture result to the patient."),
                            event(source.sourcePayload["content"], object_text="MRI result"))
        result, metrics = await self.enricher.enrich(facts, source)
        self.assertEqual(result.facts[0].report_events, [])
        self.assertFalse(result.facts[0].report_events_verified)
        self.assertGreaterEqual(metrics["rejected_events"], 2)

    async def test_patient_recipient_and_author_cannot_be_invented(self):
        source, facts = fixture()
        self.answer = batch(event(source.sourcePayload["content"], action="discussion", recipient="patient",
                                  performer_role="nurse", report_reference="made-up-report", report_revision="r2"))
        result, _ = await self.enricher.enrich(facts, source)
        actual = result.facts[0].report_events[0]
        self.assertEqual(actual.recipient, "unspecified")
        self.assertIsNone(actual.performer_role)
        self.assertIsNone(actual.report_reference)
        self.assertIsNone(actual.report_revision)

    async def test_clinician_discussion_is_not_patient_discussion(self):
        source, facts = fixture("The physician discussed the MRI result with the radiologist while the patient was present.")
        self.answer = batch(event(source.sourcePayload["content"], object_text="the MRI result", action="discussion", recipient="patient"))
        result, _ = await self.enricher.enrich(facts, source)
        self.assertEqual(result.facts[0].report_events[0].recipient, "unspecified")

    async def test_negative_planned_and_historical_actions_cannot_become_completed(self):
        cases = [
            ("The physician has not yet reviewed the tissue culture result.", False, "negated"),
            ("The physician will review the tissue culture result.", False, "planned"),
            ("The physician reviewed the tissue culture result last year.", True, "historical"),
        ]
        for text, historical, expected in cases:
            with self.subTest(text=text):
                source, facts = fixture(text, historical=historical)
                self.answer = batch(event(text))
                result, _ = await self.enricher.enrich(facts, source)
                self.assertEqual(result.facts[0].report_events[0].status, expected)

    async def test_negative_result_does_not_negate_actual_review(self):
        source, facts = fixture("The physician reviewed the negative tissue culture result.")
        facts.facts[0].is_negated = True
        self.answer = batch(event(source.sourcePayload["content"], object_text="the negative tissue culture result"))
        result, _ = await self.enricher.enrich(facts, source)
        self.assertEqual(result.facts[0].report_events[0].status, "completed")

    async def test_planned_or_cancelled_fact_cannot_be_upgraded_by_metadata(self):
        for status, expected in [("planned", "planned"), ("cancelled", "negated")]:
            source, facts = fixture("A result review appointment is documented.")
            facts.facts[0].status = status
            self.answer = batch(event(source.sourcePayload["content"], object_text="result", action="review"))
            result, _ = await self.enricher.enrich(facts, source)
            self.assertEqual(result.facts[0].report_events[0].status, expected)

    async def test_real_culture_review_is_completed_inside_a_planned_drug_switch(self):
        source = load_cases()["type1-diabetes"].records["doc-t1d-016-postoperative-review"]
        quote = "After review of the tissue culture and clinical progress, the physician documented a switch to oral flucloxacillin for a 14-day total antimicrobial course counted from 5 October."
        self.assertIn(quote, source.sourcePayload["content"])
        facts = Extraction(document_kind="Postoperative ward progress note", title="Recorded antimicrobial plan", facts=[
            Fact(fact_type="work_plan", activity_type="medication", activity_name="Switch to oral flucloxacillin",
                 care_track="foot", phase="treatment", status="planned", text=quote, evidence_quotes=[quote])])
        self.answer = batch(event(quote, object_text="tissue culture"))
        result, _ = await self.enricher.enrich(facts, source)
        self.assertEqual(result.facts[0].status, "planned")
        self.assertEqual(result.facts[0].report_events[0].status, "completed")
        self.assertEqual(clinical(result), clinical(facts))

    async def test_cached_planned_review_is_renormalized_from_completed_source_action(self):
        quote = "After review of the tissue culture, the physician documented a planned drug switch."
        source, facts = fixture(quote)
        facts.facts[0].fact_type = "work_plan"
        facts.facts[0].activity_type = "medication"
        facts.facts[0].status = "planned"
        cached = event(quote, object_text="the tissue culture").model_copy(update={"status": "planned"})
        self.store.put_cached(self.enricher.cache_key(facts, source), batch(cached).model_dump(), {})
        result, metrics = await self.enricher.enrich(facts, source)
        self.assertEqual(result.facts[0].report_events[0].status, "completed")
        self.assertEqual(result.facts[0].status, "planned")
        self.assertTrue(metrics["cache_hit"])
        self.assertEqual(metrics["model_calls"], 0)
        self.assertEqual(self.calls, [])

    async def test_action_tense_is_independent_from_other_plan_or_cancellation(self):
        cases = [
            ("The physician reviewed the tissue culture result and planned a drug switch.", "planned", "completed"),
            ("The physician reviewed the tissue culture result before the drug switch was cancelled.", "cancelled", "completed"),
            ("The physician will review the tissue culture result before the drug switch.", "planned", "planned"),
            ("The tissue culture result review was cancelled.", "cancelled", "negated"),
            ("After review of the tissue culture result, the physician will document the next plan.", "planned", "planned"),
        ]
        for quote, fact_status, expected in cases:
            with self.subTest(quote=quote):
                source, facts = fixture(quote)
                facts.facts[0].status = fact_status
                self.answer = batch(event(quote))
                result, _ = await self.enricher.enrich(facts, source)
                self.assertEqual(result.facts[0].report_events[0].status, expected)

    async def test_patient_telephone_participation_is_not_result_discussion(self):
        text = "Telephone review: The patient reports improving symptoms. The results call took place."
        source, facts = fixture(text)
        self.answer = batch(event(text, object_text="results", action="contact", recipient="patient"),
                            event(text, object_text="results", action="discussion", recipient="patient"))
        result, _ = await self.enricher.enrich(facts, source)
        contact, discussion = result.facts[0].report_events
        self.assertEqual(contact.recipient, "patient")
        self.assertEqual(discussion.recipient, "unspecified")

    async def test_generic_result_stays_generic_with_actual_patient_recipient(self):
        text = "The nurse rechecked the result and original plan with the patient."
        source, facts = fixture(text)
        self.answer = batch(event(text, object_text="the result", action="discussion", recipient="patient", performer_role="nurse"))
        result, _ = await self.enricher.enrich(facts, source)
        actual = result.facts[0].report_events[0]
        self.assertEqual(actual.object_text, "the result")
        self.assertEqual(actual.recipient, "patient")
        self.assertEqual(actual.result_names, [])
        self.assertIsNone(actual.report_reference)

    async def test_other_medical_objects_and_phrase_forms_reach_model(self):
        for text, object_text in [("The nurse went through the MRI with the patient.", "the MRI"),
                                  ("The doctor told the patient about the CT.", "the CT"),
                                  ("The clinician discussed the X-ray with the patient.", "the X-ray"),
                                  ("The clinician talked about histology with the patient.", "histology")]:
            with self.subTest(text=text):
                source, facts = fixture(text)
                facts.facts[0].activity_type = "communication"
                facts.facts[0].fact_type = "communication"
                self.answer = batch(event(text, object_text=object_text, action="discussion", recipient="patient"))
                result, _ = await self.enricher.enrich(facts, source)
                self.assertEqual(len(result.facts[0].report_events), 1)
        self.assertEqual(len(self.calls), 4)

    async def test_formal_report_without_interaction_needs_no_model(self):
        source, facts = fixture("MRI shows no bone infection.", heading="DiagnosticReport")
        facts.facts[0].fact_type = "result"
        result, metrics = await self.enricher.enrich(facts, source)
        self.assertEqual(self.calls, [])
        self.assertEqual(metrics["status"], "not_applicable")
        self.assertEqual(clinical(result), clinical(facts))

    async def test_patient_reports_symptoms_or_future_measurement_is_not_report_interaction(self):
        for text in ["The patient reports foot pain. The nurse checked the dressing.",
                     "The nurse requested a glucose recheck after lunch; that result is not yet available."]:
            with self.subTest(text=text):
                source, facts = fixture(text)
                facts.facts[0].fact_type = "communication"
                facts.facts[0].activity_type = "communication"
                result, metrics = await self.enricher.enrich(facts, source)
                self.assertEqual(metrics["status"], "not_applicable")
                self.assertFalse(result.facts[0].report_events_verified)
        self.assertEqual(self.calls, [])

    async def test_structured_arrangement_is_not_sent_for_duplicate_ai_supplement(self):
        source, facts = fixture("The physician will call the patient about the report.")
        source.sourcePayload["recordType"] = "HospitalArrangement"
        _, metrics = await self.enricher.enrich(facts, source)
        self.assertEqual(metrics["status"], "not_applicable")
        self.assertEqual(self.calls, [])

    async def test_successful_empty_metadata_is_distinguished_from_missing_metadata(self):
        source, facts = fixture()
        self.answer = ReportEventBatch(items=[ReportEventItem(fact_index=0)])
        result, metrics = await self.enricher.enrich(facts, source)
        self.assertEqual(metrics["status"], "completed")
        self.assertTrue(result.facts[0].report_events_verified)
        self.assertEqual(result.facts[0].report_events, [])
        self.assertFalse(facts.facts[0].report_events_verified)

    async def test_model_failure_preserves_facts_and_next_call_can_retry(self):
        source, facts = fixture()
        self.failure = RuntimeError("provider unavailable")
        result, metrics = await self.enricher.enrich(facts, source)
        self.assertEqual(clinical(result), clinical(facts))
        self.assertEqual(metrics["status"], "failed")
        self.assertIsNone(self.store.get_cached(self.enricher.cache_key(facts, source)))
        self.failure = None
        self.answer = batch(event(source.sourcePayload["content"]))
        result, metrics = await self.enricher.enrich(facts, source)
        self.assertEqual(metrics["status"], "completed")
        self.assertEqual(len(result.facts[0].report_events), 1)

    async def test_corrupt_optional_cache_is_repaired_once(self):
        source, facts = fixture()
        self.store.put_cached(self.enricher.cache_key(facts, source), {"unknown": "broken"}, {})
        self.answer = batch(event(source.sourcePayload["content"]))
        result, metrics = await self.enricher.enrich(facts, source)
        self.assertTrue(metrics["invalid_cache"])
        self.assertEqual(metrics["status"], "completed")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(result.facts[0].report_events), 1)
        _, cached_metrics = await self.enricher.enrich(facts, source)
        self.assertTrue(cached_metrics["cache_hit"])
        self.assertEqual(len(self.calls), 1)

    async def test_optional_cache_repair_cannot_replace_clinical_fact_cache(self):
        self.store.put_cached("clinical-fact-key", {"original": "unchanged"}, {})
        with self.assertRaises(ValueError):
            self.store.replace_report_event_cache("clinical-fact-key", {"overwritten": True}, {})
        self.assertEqual(self.store.get_cached("clinical-fact-key")["extraction"], {"original": "unchanged"})

    async def test_occurrence_time_does_not_borrow_recording_time(self):
        text = "The nurse discussed the result with the patient."
        source, facts = fixture(text)
        facts.facts[0].occurred_at = None
        self.answer = batch(event(text, object_text="the result", action="discussion", recipient="patient", occurred_at=WHEN,
                                  test_date="2026-02-04"))
        result, _ = await self.enricher.enrich(facts, source)
        self.assertIsNone(result.facts[0].report_events[0].occurred_at)
        self.assertIsNone(result.facts[0].report_events[0].test_date)

    async def test_concurrent_same_source_shares_only_the_optional_call(self):
        source, facts = fixture()
        self.answer = batch(event(source.sourcePayload["content"]))
        results = await asyncio.gather(*(self.enricher.enrich(facts, source) for _ in range(4)))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(sum(metrics["model_calls"] for _, metrics in results), 1)
        self.assertTrue(all(len(value.facts[0].report_events) == 1 for value, _ in results))

    async def test_current_fact_cache_also_receives_independent_metadata(self):
        source, facts = fixture()
        extractor = Extractor(self.settings, self.store)
        await extractor.client.close()
        async def close():
            pass
        extractor.client = SimpleNamespace(chat=self.client.chat, close=close)
        self.store.put_cached(extractor.cache_key(source), facts.model_dump(), {})
        self.answer = batch(event(source.sourcePayload["content"]))
        try:
            baseline, _ = await extractor._extract_facts(source)
            result, metrics = await extractor.extract(source)
            self.assertTrue(metrics["cache_hit"])
            self.assertEqual(metrics["report_events"]["model_calls"], 1)
            self.assertEqual(clinical(result), clinical(baseline))
            self.assertEqual(len(result.facts[0].report_events), 1)
        finally:
            await extractor.close()

    async def test_clinical_cache_events_cannot_bypass_optional_validation(self):
        source, facts = fixture()
        facts.facts[0].report_events = [event(source.sourcePayload["content"], action="discussion", recipient="patient")]
        facts.facts[0].report_events_verified = True
        settings = Settings("", "", "gpt-6.1-sol", Path(":memory:"))
        extractor = Extractor(settings, self.store)
        self.store.put_cached(extractor.cache_key(source), facts.model_dump(), {})
        try:
            baseline, _ = await extractor._extract_facts(source)
            result, metrics = await extractor.extract(source)
            self.assertEqual(result.facts[0].report_events, [])
            self.assertFalse(result.facts[0].report_events_verified)
            self.assertEqual(metrics["report_events"]["status"], "not_configured")
            self.assertEqual(clinical(result), clinical(baseline))
        finally:
            await extractor.close()

    async def test_new_extraction_and_legacy_scope_upgrade_both_supplement_once(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                local_store = Store(":memory:")
                extractor = Extractor(self.settings, local_store)
                await extractor.client.close()
                source, facts = fixture()
                provider_formats = []
                async def parse(**kwargs):
                    provider_formats.append(kwargs["response_format"])
                    answer = (batch(event(source.sourcePayload["content"])) if kwargs["response_format"] is ReportEventBatch
                              else SourceScopeSupplement.model_validate({"facts": [{"fact_index": 0,
                                  "instruction_scope": None, "scope_transition": None}]})
                              if kwargs["response_format"] is SourceScopeSupplement
                              else ScopeSupplement(facts=[ScopeFactSupplement(fact_index=0)])
                              if kwargs["response_format"] is ScopeSupplement else facts.model_copy(deep=True))
                    return SimpleNamespace(model="gpt-6.1-sol", usage=None,
                        choices=[SimpleNamespace(message=SimpleNamespace(parsed=answer))])
                async def close():
                    pass
                extractor.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)), close=close)
                if legacy:
                    key = extractor.cache_key(source, prompt_version="source-facts-2.2", schema_version="facts-2.0")
                    local_store.put_cached(key, facts.model_dump(), {})
                try:
                    result, metrics = await extractor.extract(source)
                    self.assertEqual(len(result.facts[0].report_events), 1)
                    self.assertEqual(provider_formats, [SourceScopeSupplement if legacy else Extraction, ReportEventBatch])
                    self.assertEqual(metrics["report_events"]["model_calls"], 1)
                    again, again_metrics = await extractor.extract(source)
                    self.assertEqual(provider_formats, [SourceScopeSupplement if legacy else Extraction, ReportEventBatch])
                    self.assertEqual(again.facts[0].report_events, result.facts[0].report_events)
                    self.assertTrue(again_metrics["report_events"]["cache_hit"])
                finally:
                    await extractor.close()
                    local_store.close()


if __name__ == "__main__":
    unittest.main()
