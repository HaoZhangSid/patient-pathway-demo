"""Service integration of optional wording; no provider or network involved."""
from copy import deepcopy
from pathlib import Path
import unittest

from pathway_generator.config import Settings
from pathway_generator.extraction import canonical
from pathway_generator.models import Extraction, Fact, IngestRequest, SourceEnvelope
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


WHEN = "2026-03-12T10:00:00+02:00"
DISPLAY_FIELDS = {"patient_title", "patient_text", "responsible_party", "responsibility_text"}


def source(key="clinical-note", text="The nurse will call the patient."):
    return SourceEnvelope(key=key, identity={"systemId": "technical-fixture",
        "sourcePatientId": "local-patient", "recordId": key}, revisionId="r1",
        operation="create", organizationId="technical-fixture", unitId="clinic",
        authorRole="physician", authoredAt=WHEN, clinicalTime=WHEN,
        sourcePayload={"content": text})


def request(records, delivery="first"):
    return IngestRequest(patient_id="technical-patient", delivery_id=delivery,
        received_at=WHEN, records=records, patient_bindings=[{
            "systemId": "technical-fixture", "sourcePatientId": "local-patient",
            "patientId": "technical-patient"}])


def facts(view):
    return sorted([fact for track in view["tracks"] for activity in track["activities"]
                   for fact in activity["facts"]], key=lambda fact: fact["fact_id"])


def clinical_facts(view):
    return [{key: value for key, value in fact.items() if key not in DISPLAY_FIELDS}
            for fact in facts(view)]


class CachedExtractor:
    """An existing clinical extraction cache, without any enrichment fields."""
    def __init__(self):
        self.calls = []
        self.closed = False

    async def extract(self, src, patient_id=None):
        self.calls.append(src.key)
        value = Extraction(document_kind="Note", title="Care record", facts=[Fact(
            fact_type="work_plan", activity_type="communication", activity_name="Nursing review",
            care_track="general", phase="other", status="planned", text=src.sourcePayload["content"],
            evidence_quotes=[src.sourcePayload["content"]], patient_action=False)])
        return value, {"mode": "model", "cache_hit": True, "prompt_tokens": 0, "completion_tokens": 0}

    async def close(self):
        self.closed = True


class CachedWording:
    def __init__(self):
        self.cached = {}
        self.calls = []
        self.provider_calls = 0
        self.fail = None
        self.closed = False

    async def enrich(self, value, src, patient_id=None):
        self.calls.append(src.key)
        if self.fail == "raise":
            raise RuntimeError("Optional wording unavailable")
        if self.fail == "return":
            return value, {"mode": "patient_wording", "status": "failed", "cache_hit": False,
                "model_calls": 1, "prompt_tokens": 0, "completion_tokens": 0, "supplemented_fields": 0}
        key = canonical([src.revisionId, src.sourcePayload, [fact.text for fact in value.facts]])
        cache_hit = key in self.cached
        if not cache_hit:
            self.provider_calls += 1
            self.cached[key] = [{"patient_title": "The nurse will contact you",
                "patient_text": fact.text.replace("the patient", "you"),
                "responsible_party": "care_team", "responsibility_text": fact.evidence_quotes[0]}
                for fact in value.facts]
        enriched = value.model_copy(deep=True)
        for fact, wording in zip(enriched.facts, self.cached[key]):
            for field, text in wording.items():
                setattr(fact, field, text)
        return enriched, {"mode": "patient_wording", "status": "completed", "cache_hit": cache_hit,
            "model_calls": 0 if cache_hit else 1, "prompt_tokens": 0 if cache_hit else 15,
            "completion_tokens": 0 if cache_hit else 8, "supplemented_fields": 4 * len(value.facts)}

    async def close(self):
        self.closed = True


class WordingServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.settings = Settings("https://example.invalid/v1", "test-fake-key", "gpt-6.1-sol", Path(":memory:"))
        self.store = Store(":memory:")
        self.extractor = CachedExtractor()
        self.wording = CachedWording()
        self.service = GeneratorService(self.settings, self.store, self.extractor, wording=self.wording)

    async def asyncTearDown(self):
        await self.service.close()

    async def test_display_enrichment_retains_fact_ids_and_all_medical_fields(self):
        baseline = GeneratorService(self.settings, Store(":memory:"), CachedExtractor())
        try:
            original = await baseline.ingest(request([source()]))
        finally:
            await baseline.close()
        enriched = await self.service.ingest(request([source()]))
        self.assertEqual(clinical_facts(enriched["pathway"]), clinical_facts(original["pathway"]))
        self.assertEqual([fact["fact_id"] for fact in facts(enriched["pathway"])],
                         [fact["fact_id"] for fact in facts(original["pathway"])])
        self.assertEqual(facts(enriched["pathway"])[0]["patient_title"], "The nurse will contact you")
        self.assertEqual(facts(enriched["pathway"])[0]["responsible_party"], "care_team")
        self.assertFalse(facts(enriched["pathway"])[0]["patient_action"])

    async def test_rebuild_counts_only_new_wording_call_and_reuses_cached_document(self):
        first = await self.service.ingest(request([source()]))
        first_fact = facts(first["pathway"])[0]
        second = await self.service.ingest(request([source("second-note",
            "The nurse will review the report.")], "second"))
        metrics = second["metrics"]
        self.assertEqual(self.wording.provider_calls, 2)
        self.assertEqual(metrics["model_calls"], 1)
        self.assertEqual(metrics["prompt_tokens"], 15)
        self.assertEqual(metrics["completion_tokens"], 8)
        self.assertEqual(metrics["cache_hits"], 2)
        # 2026-11-16 起已发布的旧来源直接复用已发布事实，不再经过文案处理：只有新来源用一次文案调用。
        self.assertEqual(metrics["wording"]["sources"], 1)
        self.assertEqual(metrics["wording"]["cache_hits"], 0)
        self.assertEqual(metrics["wording"]["model_calls"], 1)
        self.assertEqual(metrics["wording"]["failed_sources"], 0)
        old_fact = next(fact for fact in facts(second["pathway"]) if fact["source_key"] == "clinical-note")
        self.assertEqual(old_fact["fact_id"], first_fact["fact_id"])
        self.assertEqual(old_fact["text"], first_fact["text"])

    async def test_optional_wording_failure_does_not_erase_facts_or_become_extraction_failure(self):
        for failure in ("raise", "return"):
            with self.subTest(failure=failure):
                await self.service.reset("technical-patient")
                self.wording.fail = failure
                generated = await self.service.ingest(request([source()]))
                self.assertEqual(len(facts(generated["pathway"])), 1)
                fact = facts(generated["pathway"])[0]
                self.assertEqual(fact["text"], source().sourcePayload["content"])
                self.assertEqual(fact["evidence_quotes"], [fact["text"]])
                self.assertIsNone(fact["patient_title"])
                self.assertNotIn("extraction_failed", {issue["code"] for issue in generated["pathway"]["issues"]})
                self.assertEqual(generated["metrics"]["failed_sources"], 0)
                self.assertEqual(generated["metrics"]["wording"]["failed_sources"], 1)
                self.assertEqual(generated["metrics"]["wording"]["model_calls"], 1 if failure == "return" else 0)

    async def test_generated_update_stays_in_review_until_confirmation(self):
        first = await self.service.ingest(request([source()]), review=True)
        self.assertIsNone(self.store.published_view("technical-patient"))
        self.store.decide_proposal("technical-patient", first["proposal"]["proposal_id"], "approved")
        published = deepcopy(self.store.published_view("technical-patient"))
        second = await self.service.ingest(request([source("second-note",
            "The nurse will review the report.")], "second"), review=True)
        self.assertEqual(self.store.published_view("technical-patient"), published)
        self.assertEqual(len(facts(published)), 1)
        self.assertEqual(len(facts(second["pathway"])), 2)
        pending = self.store.pending_proposal("technical-patient")
        self.assertEqual(pending["proposal_id"], second["proposal"]["proposal_id"])
        self.store.decide_proposal("technical-patient", pending["proposal_id"], "approved")
        self.assertEqual(len(facts(self.store.published_view("technical-patient"))), 2)

    async def test_duplicate_delivery_shortcuts_both_extraction_and_wording(self):
        req = request([source()])
        first = await self.service.ingest(req)
        before = (len(self.extractor.calls), len(self.wording.calls), self.wording.provider_calls)
        second = await self.service.ingest(req)
        self.assertEqual((len(self.extractor.calls), len(self.wording.calls), self.wording.provider_calls), before)
        # 2026-11-16 起重复投递只记一次“无变化”处理：不返回新路径，已发布内容保持第一次的结果。
        self.assertTrue(second["receipt"]["no_op"])
        self.assertEqual(second["processing"]["status"], "no_patient_change")
        self.assertEqual(second["metrics"]["model_calls"], 0)
        self.assertIsNone(second["pathway"])
        self.assertEqual(first["pathway"], self.store.published_view("technical-patient"))

    async def test_fake_extractor_defaults_to_offline_and_service_closes_injected_dependencies(self):
        offline_extractor = CachedExtractor()
        offline = GeneratorService(self.settings, Store(":memory:"), offline_extractor)
        self.assertIsNone(offline.wording)
        await offline.close()
        self.assertTrue(offline_extractor.closed)
        await self.service.close()
        self.assertTrue(self.wording.closed)
        self.assertTrue(self.extractor.closed)


if __name__ == "__main__":
    unittest.main()
