"""R5 History：已批准事件内容的安全投影和旧快照兼容。"""
import asyncio
import copy
import unittest

from pathway_generator.patient_content import build_patient_history_projection
from pathway_generator.patient_content_integration import (
    approve_patient_content_candidate,
    build_patient_content_candidate,
)
from pathway_generator.store import Store

from test_patient_events import fact, source


def approved_content(patient_id="patient-1", rows=None, sources=None, **kwargs):
    rows = rows or []
    sources = sources or []
    candidate, _ = asyncio.run(build_patient_content_candidate(patient_id, rows, sources, **kwargs))
    content = candidate["patient_content"]
    for item in content["copy_by_event_id"].values():
        item["copy_status"] = "approved"
    return content


class PatientHistoryProjectionTests(unittest.TestCase):
    def test_projection_keeps_event_order_precision_sources_and_unique_route(self):
        src = source("phone")
        rows = [
            fact(src, "reason", fact_type="symptom", activity_type="contact",
                 text="A new foot wound was reported.", occurred_at="2025-10-05"),
            fact(src, "plan", fact_type="appointment", activity_type="contact",
                 explicit_id="appointment-1", status="booked",
                 scheduled_start="2025-10-06T10:05:00+03:00",
                 text="An urgent assessment was booked.", patient_action=True,
                 responsible_party="patient"),
        ]
        content = approved_content(rows=rows, sources=[src])
        view = {"tracks": [{"id": "foot", "activities": [{
            "id": "activity-phone", "facts": [row.model_dump(mode="json") for row in rows]
        }]}], "patient_content": content}
        before = copy.deepcopy(view)

        projection = build_patient_history_projection(view)

        self.assertEqual(projection["schema_version"], "patient-history-0.1")
        self.assertEqual(len(projection["events"]), 1)
        event = projection["events"][0]
        self.assertEqual(event["source_keys"], ["phone"])
        self.assertEqual(event["legacy_detail_route"], {"type": "activity", "activityId": "activity-phone"})
        self.assertEqual(event["planned_time"]["precision"], "instant")
        self.assertEqual(view, before)

    def test_projection_preserves_explicit_plan_closure_relation(self):
        plan = source("weekly-plan")
        closure = source("plan-closure", links=[{"relation": "closes-plan", "recordKey": "weekly-plan"}])
        rows = [
            fact(plan, "weekly-plan-fact", fact_type="work_plan", activity_type="care",
                 status="active", text="Community nurses will check the dressing weekly."),
            fact(closure, "closure-fact", fact_type="context", activity_type="care",
                 status="completed", text="The temporary dressing service ended.",
                 occurred_at="2025-11-14T09:20:00+02:00"),
        ]
        content = approved_content(rows=rows, sources=[plan, closure])

        projection = build_patient_history_projection({"patient_content": content, "tracks": []})

        plan_event = next(event for event in projection["events"] if "weekly-plan-fact" in event["fact_ids"])
        closure_event = next(event for event in projection["events"] if "closure-fact" in event["fact_ids"])
        self.assertEqual(closure_event["relations"][0]["kind"], "closes-plan")
        self.assertEqual(closure_event["relations"][0]["target_event_id"], plan_event["event_id"])

    def test_multi_activity_event_does_not_get_a_guessed_detail_route(self):
        src = source("mixed")
        rows = [
            fact(src, "one", fact_type="symptom", activity_type="contact", text="A symptom was recorded."),
            fact(src, "two", fact_type="instruction", activity_type="contact", patient_action=True,
                 responsible_party="patient", text="Bring your medicine list."),
        ]
        content = approved_content(rows=rows, sources=[src])
        view = {"tracks": [{"id": "one", "activities": [{"id": "a1", "facts": [rows[0].model_dump(mode="json")]},
                                                               {"id": "a2", "facts": [rows[1].model_dump(mode="json")]}
                                                              ]}],
                "patient_content": content}

        event = build_patient_history_projection(view)["events"][0]

        self.assertIsNone(event["legacy_detail_route"])
        self.assertEqual(event["fact_ids"], ["one", "two"])

    def test_old_snapshot_and_unapproved_content_fall_back(self):
        self.assertIsNone(build_patient_history_projection({"tracks": []}))
        src = source("draft")
        content = approved_content(rows=[fact(src, "fact", text="A recorded fact.")], sources=[src])
        for item in content["copy_by_event_id"].values():
            item["copy_status"] = "draft"
        self.assertIsNone(build_patient_history_projection({"patient_content": content}))

    def test_publish_conversion_requires_binding_and_marks_copies_approved(self):
        src = source("bound")
        candidate, _ = asyncio.run(build_patient_content_candidate(
            "patient-1", [fact(src, "fact", text="A recorded fact.")], [src],
            publication_base={"publication_id": "pub-1", "source_revision": 2},
            source_manifest_digest="manifest-1"))

        published = approve_patient_content_candidate(
            candidate, publication_base={"publication_id": "pub-1", "source_revision": 2},
            source_manifest_digest="manifest-1")

        self.assertTrue(all(item["copy_status"] == "approved"
                            for item in published["copy_by_event_id"].values()))
        with self.assertRaises(ValueError):
            approve_patient_content_candidate(
                candidate, publication_base={"publication_id": "other", "source_revision": 2},
                source_manifest_digest="manifest-1")

    def test_store_publication_keeps_approved_content_and_removes_candidate(self):
        store = Store(":memory:")
        store.bind_patients("patient-1", [{"systemId": "demo", "sourcePatientId": "local", "patientId": "patient-1"}])
        src = source("published")
        candidate, _ = asyncio.run(build_patient_content_candidate(
            "patient-1", [fact(src, "fact", text="A recorded fact.")], [src]))
        view = {"patient_id": "patient-1", "version": 0, "tracks": [],
                "source_state": {}, "patient_content_candidate": candidate}
        with store._transaction() as db:
            Store._publish_db(db, "patient-1", "proposal-1", 0, view, "2025-10-01T10:00:00+03:00")

        published = store.published_view("patient-1")
        self.assertNotIn("patient_content_candidate", published)
        self.assertEqual(published["patient_content"]["schema_version"], "patient-content-0.1")
        self.assertTrue(all(item["copy_status"] == "approved"
                            for item in published["patient_content"]["copy_by_event_id"].values()))


if __name__ == "__main__":
    unittest.main()
