"""只读发布回放接口；不调用模型，也不修改当前患者状态。"""
from copy import deepcopy
from pathlib import Path
import unittest

from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from pathway_generator.models import BoundFact
from test_generator_runtime import FakeExtractor, source, result


class PlaybackApiTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        settings = Settings("https://example.invalid/v1", "", "gpt-6.1-sol", Path(":memory:"))
        self.service = GeneratorService(settings, self.store, FakeExtractor())
        self.client = TestClient(create_app(settings, self.service))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def publish(self, revision, title, *, published_at):
        view = {
            "patient_id": "p", "version": revision, "patient_name": "Playback patient",
            "tracks": [{"id": "general", "activities": [{
                "id": f"activity-{revision}", "title": title,
                "history": [{"internal": "audit-only"}], "identity_aliases": ["private-alias"],
                "facts": [{"fact_id": f"fact-{revision}", "text": title, "source_key": "report"}],
            }]}],
            "last_update": {"change_details": [{"internal": "audit-only"}]},
            "generation": {"model": "must not reach patient"},
            "patient_summary": {"home": {"headline": title}},
        }
        with self.store._transaction() as db:
            Store._publish_db(db, "p", f"proposal-{revision}", revision, view, published_at)

    def seed(self):
        self.store.bind_patients("p", [{"systemId": "hospital", "sourcePatientId": "local", "patientId": "p"}])
        self.store.ingest("p", "delivery-1", "2026-05-01T10:30:00+03:00", [source()], preserve_view=True)
        self.publish(1, "First published update", published_at="2026-05-01T10:31:00+03:00")
        second = source(key="report-2", revision="r2", content="Second published update.")
        self.store.ingest("p", "delivery-2", "2026-05-01T11:30:00+03:00", [second], preserve_view=True)
        self.publish(2, "Second published update", published_at="2026-05-01T11:31:00+03:00")

    def test_manifest_and_steps_are_ordered_and_patient_safe(self):
        self.seed()
        before = deepcopy(self.store.published_history("p"))
        manifest = self.client.get("/api/patients/p/playback")
        self.assertEqual(manifest.status_code, 200, manifest.text)
        payload = manifest.json()
        self.assertEqual(payload["total"], 2)
        self.assertEqual([row["step"] for row in payload["steps"]], [0, 1])
        step = self.client.get("/api/patients/p/playback/0", params={"playback_id": payload["playback_id"]})
        self.assertEqual(step.status_code, 200, step.text)
        pathway = step.json()["pathway"]
        activity = pathway["tracks"][0]["activities"][0]
        self.assertEqual(activity["title"], "First published update")
        self.assertNotIn("history", activity)
        self.assertNotIn("identity_aliases", activity)
        self.assertNotIn("generation", pathway)
        self.assertNotIn("change_details", pathway["last_update"])
        self.assertEqual(pathway["patient_summary"]["profile_items"], [])
        self.assertEqual(self.store.published_history("p"), before)

    def test_invalid_step_or_playback_identity_does_not_write(self):
        self.seed()
        self.assertEqual(self.client.get("/api/patients/p/playback/2").status_code, 404)
        self.assertEqual(self.client.get("/api/patients/p/playback/0", params={"playback_id": "other"}).status_code, 409)
        self.assertEqual(self.client.get("/api/patients/missing/playback").status_code, 404)

    def test_source_playback_reconstructs_cumulative_steps_without_writing(self):
        first = source(key="report-1", revision="r1", content="First report.")
        second = source(key="report-2", revision="r2", content="Second report.")
        self.store.bind_patients("p", [{"systemId": "hospital", "sourcePatientId": "local", "patientId": "p"}])
        self.store.ingest("p", "delivery-1", "2026-05-01T10:30:00+03:00", [first], preserve_view=True)
        self.store.ingest("p", "delivery-2", "2026-05-01T11:30:00+03:00", [second], preserve_view=True)
        facts = []
        for index, item in enumerate((first, second), start=1):
            facts.append(BoundFact(**result(item).facts[0].model_dump(), fact_id=f"fact-{index}",
                source_key=item.key, source_revision=item.revisionId, source_identity=item.identity.token(),
                organization_id=item.organizationId, author_role=item.authorRole, authored_at=item.authoredAt,
                clinical_time=item.clinicalTime, received_at=f"2026-05-01T{9 + index}:30:00+03:00").model_dump(mode="json"))
        view = {"patient_id": "p", "version": 2, "patient_name": "Playback patient", "as_of": "2026-05-01T12:30:00+03:00",
                "tracks": [{"id": "foot", "title": "Foot care", "activities": [{"id": "foot-mri", "title": "Foot MRI",
                    "activity_type": "test", "facts": facts}]}], "summary": {}}
        self.publish(2, "Final published update", published_at="2026-05-01T12:31:00+03:00")
        # Replace the simple fixture's view with one that contains source-bound facts.
        with self.store._transaction() as db:
            import json
            body = json.dumps(view, ensure_ascii=False)
            db.execute("UPDATE published_view_snapshots SET view_json=? WHERE patient_id=?", (body, "p"))
            db.execute("UPDATE patients SET published_view_json=? WHERE patient_id=?", (body, "p"))
        before = deepcopy(self.store.published_history("p"))
        manifest = self.client.get("/api/patients/p/playback?mode=source")
        self.assertEqual(manifest.status_code, 200, manifest.text)
        payload = manifest.json()
        self.assertEqual(payload["kind"], "source")
        # 第一步是“任何记录都还没到”：没有事实，首页是“没有进行中的路径”。
        self.assertEqual(payload["total"], 3)
        self.assertTrue(payload["steps"][0]["before_records"])
        self.assertEqual(payload["steps"][0]["source_keys"], [])
        steps = [self.client.get(f"/api/patients/p/playback/{index}", params={"mode": "source", "playback_id": payload["playback_id"]})
                 for index in range(3)]
        for step in steps:
            self.assertEqual(step.status_code, 200, step.text)
        facts = tuple(step.json()["pathway"]["summary"]["fact_count"] for step in steps)
        self.assertEqual(facts, (0, 1, 2))
        empty = steps[0].json()["pathway"]
        self.assertEqual(empty["patient_summary"]["home"]["kind"], "none")
        self.assertNotIn("patient_content", empty)
        self.assertEqual(self.store.published_history("p"), before)

    def test_playback_pages_are_explicit_same_service_routes(self):
        self.seed()
        self.assertEqual(self.client.get("/clinician/playback/p").status_code, 200)
        self.assertEqual(self.client.get("/patient/p/playback").status_code, 200)


if __name__ == "__main__":
    unittest.main()
