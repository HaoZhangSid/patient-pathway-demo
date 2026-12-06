"""旧文案重整的发布边界，不借重放病例来更新表达。"""
import asyncio
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from pathway_generator.wording_review import DISPLAY_FIELDS, activities, wording_facts, approved_overrides
from test_generator_runtime import FakeExtractor, request, source


class Reworder:
    def __init__(self):
        self.fail = False
        self.change_clinical = False

    async def enrich(self, extraction, envelope, patient_id=None):
        if self.fail:
            raise RuntimeError("provider unavailable")
        result = extraction.model_copy(deep=True)
        for fact in result.facts:
            fact.patient_title = "Foot scan result"
            fact.patient_text = "The foot scan did not show a bone infection."
        if self.change_clinical:
            result.facts[-1].status = "planned"
        return result, {"status": "completed", "remaining_fact_count": 0}

    async def close(self):
        pass


class WordingReviewTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings("https://example.invalid/v1", "test-key", "gpt-6.1-sol", Path(":memory:"))
        self.extractor, self.wording = FakeExtractor(), Reworder()
        self.service = GeneratorService(self.settings, Store(":memory:"), self.extractor)
        result = asyncio.run(self.service.ingest(request([source()]), review=True))
        self.service.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        self.service.wording = self.wording

    def tearDown(self):
        asyncio.run(self.service.close())

    def test_wording_requires_approval_and_keeps_clinical_facts_and_cursor(self):
        before = self.service.store.published_view("p")
        sources = self.service.store.source_history("p")
        calls = len(self.extractor.calls)
        proposal = asyncio.run(self.service.refresh_patient_wording("p"))
        self.assertEqual(self.service.store.published_view("p"), before)
        pending = self.service.store.pending_proposal("p")["view"]
        for original, changed in zip(wording_facts(before), wording_facts(pending)):
            self.assertEqual({k:v for k,v in original.items() if k not in DISPLAY_FIELDS},
                             {k:v for k,v in changed.items() if k not in DISPLAY_FIELDS})
        self.assertEqual(pending["version"], before["version"])
        self.assertEqual(pending["as_of"], before["as_of"])
        self.assertEqual(pending["last_update"], before["last_update"])
        self.assertEqual(self.service.store.source_history("p"), sources)
        self.assertEqual(len(self.extractor.calls), calls)
        old_publication = self.service.store.publication_state("p")["publication_id"]
        self.service.store.decide_proposal("p", proposal["proposal"]["proposal_id"], "approved")
        self.assertNotEqual(self.service.store.publication_state("p")["publication_id"], old_publication)
        self.assertEqual(self.service.store.revision("p"), before["version"])
        self.assertIn("foot scan", wording_facts(self.service.store.published_view("p"))[0]["patient_text"])

    def test_failed_rewrite_and_rejected_proposal_keep_published_view(self):
        before = self.service.store.published_view("p")
        self.wording.fail = True
        result = asyncio.run(self.service.refresh_patient_wording("p"))
        self.assertEqual(result["status"], "unchanged")
        self.assertIsNone(self.service.store.pending_proposal("p"))
        self.wording.fail = False
        result = asyncio.run(self.service.refresh_patient_wording("p"))
        self.service.store.decide_proposal("p", result["proposal"]["proposal_id"], "rejected")
        self.assertEqual(self.service.store.published_view("p"), before)

    def test_rewrite_cannot_replace_pending_medical_review(self):
        pending = asyncio.run(self.service.ingest(request([source("new", "r2", "r1", "correct")], "d2"), review=True))
        with self.assertRaisesRegex(ValueError, "waiting update"):
            asyncio.run(self.service.refresh_patient_wording("p"))
        self.assertEqual(self.service.store.pending_proposal("p")["proposal_id"], pending["proposal"]["proposal_id"])

    def test_approved_manual_wording_survives_refresh(self):
        result = asyncio.run(self.service.refresh_patient_wording("p"))
        proposal_id = result["proposal"]["proposal_id"]
        activity_id = activities(self.service.store.pending_proposal("p")["view"])[0]["id"]
        self.service.store.edit_activity_field("p", proposal_id, activity_id, "title", "Your foot scan")
        self.service.store.edit_activity_field("p", proposal_id, activity_id, "patient_explanation", "Your team has checked this scan.")
        self.service.store.decide_proposal("p", proposal_id, "approved")
        # 模拟后续文案版本提出另一种表达。
        current = self.service.store.published_view("p")
        for fact in wording_facts(current):
            fact["patient_text"] = "The previous patient wording."
        self.service.store.save_view("p", current["version"], current)
        asyncio.run(self.service.refresh_patient_wording("p"))
        activity = activities(self.service.store.pending_proposal("p")["view"])[0]
        self.assertEqual(activity["title"], "Your foot scan")
        self.assertEqual(activity["patient_explanation"], "Your team has checked this scan.")
        self.assertEqual(activity["patient_display"]["patient_title"], "Your foot scan")
        self.assertEqual(activity["patient_display"]["patient_text"], "Your team has checked this scan.")

    def test_only_approved_edits_are_read_without_scanning_large_proposal_history(self):
        result = asyncio.run(self.service.refresh_patient_wording("p"))
        proposal_id = result["proposal"]["proposal_id"]
        target = activities(self.service.store.pending_proposal("p")["view"])[0]
        self.service.store.edit_activity_field("p", proposal_id, target["id"], "title", "Approved patient wording")
        self.assertEqual(self.service.store.approved_proposal_edits("p"), [])
        self.service.store.decide_proposal("p", proposal_id, "approved")
        current = self.service.store.published_view("p")
        with patch.object(self.service.store, "proposal_history", side_effect=AssertionError("Do not scan full proposals")):
            overrides = approved_overrides(current, self.service.store, "p")
        self.assertIn({"title": "Approved patient wording"}, overrides.values())
        self.assertEqual(len(self.service.store.approved_proposal_edits("p")), 1)

    def test_rejected_and_wrong_patient_edits_cannot_become_approved(self):
        result = asyncio.run(self.service.refresh_patient_wording("p"))
        proposal_id = result["proposal"]["proposal_id"]
        target = activities(self.service.store.pending_proposal("p")["view"])[0]
        self.service.store.edit_activity_field("p", proposal_id, target["id"], "title", "Rejected patient wording")
        self.service.store.decide_proposal("p", proposal_id, "rejected")
        self.assertEqual(self.service.store.approved_proposal_edits("p"), [])
        # 即使编辑记录的患者归属受损，也不能借另一个患者的批准状态。
        with self.service.store._transaction() as db:
            self.service.store._ensure_patient(db, "other")
            db.execute("UPDATE pathway_proposals SET status='approved' WHERE proposal_id=?", (proposal_id,))
            db.execute("UPDATE proposal_edits SET patient_id='other' WHERE proposal_id=?", (proposal_id,))
        self.assertEqual(self.service.store.approved_proposal_edits("other"), [])
        self.assertEqual(self.service.store.approved_proposal_edits("p"), [])

    def test_invalid_clinical_change_does_not_partially_apply_source(self):
        self.wording.change_clinical = True
        result = asyncio.run(self.service.refresh_patient_wording("p"))
        self.assertEqual(result["status"], "unchanged")
        self.assertIsNone(self.service.store.pending_proposal("p"))


    def test_next_source_reuses_published_wording_for_same_fact(self):
        result = asyncio.run(self.service.refresh_patient_wording("p"))
        self.service.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        approved = wording_facts(self.service.store.published_view("p"))[0]
        seen = []
        async def observe(extraction, envelope, patient_id=None):
            seen.extend((envelope.key, f.patient_text) for f in extraction.facts)
            return extraction, {"status":"already_present"}
        self.wording.enrich = observe
        extra = source("second")
        extra.identity.recordId = "MRI-2"
        asyncio.run(self.service.ingest(request([extra], "d2"), review=True))
        # 2026-11-16 起已发布的旧来源直接复用已批准的事实（含患者文字），不再交给文案模块重写；
        # 文案模块只看到新来源，待审内容里同一事实仍是已批准的文字。
        self.assertEqual({key for key, _ in seen}, {"second"})
        pending = wording_facts(self.service.store.pending_proposal("p")["view"])
        same = next(f for f in pending if f["fact_id"] == approved["fact_id"])
        self.assertEqual(same["patient_text"], approved["patient_text"])

    def test_api_publication_identity_changes_at_same_source_revision(self):
        with TestClient(create_app(self.settings, self.service)) as client:
            old = client.get("/api/patients/p/pathway-status").json()
            response = client.post("/api/patients/p/wording-review")
            self.assertEqual(response.status_code, 202)
            job_id = response.json()["job_id"]
            for _ in range(100):
                job = client.get("/api/jobs/" + job_id).json()
                if job["status"] in {"completed", "failed"}:
                    break
            self.assertEqual(job["status"], "completed", job)
            pending = client.get("/api/patients/p/review").json()
            unchanged = client.get("/api/patients/p/pathway?audience=patient").json()
            self.assertEqual(unchanged["publication_id"], old["publication_id"])
            response = client.post("/api/patients/p/review/confirm", json={"proposal_id":pending["proposal"]["proposal_id"]})
            self.assertEqual(response.status_code, 200)
            new = client.get("/api/patients/p/pathway-status").json()
            self.assertEqual(new["version"], old["version"])
            self.assertNotEqual(new["publication_id"], old["publication_id"])
            view = client.get("/api/patients/p/pathway?audience=patient").json()
            self.assertEqual(view["publication_id"], new["publication_id"])


if __name__ == "__main__":
    unittest.main()
