"""旧通知按其已发布的事项版本定位当前内容。"""
from pathlib import Path
import unittest

from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


class NoModel:
    async def extract(self, *args, **kwargs):
        raise AssertionError("Reading a published notification must not call a model")

    async def close(self):
        pass


class NotificationActivityApiTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        settings = Settings("https://example.invalid/v1", "", "demo", Path(":memory:"))
        self.client = TestClient(create_app(settings, GeneratorService(settings, self.store, NoModel())))
        self.client.__enter__()
        self.store.bind_patients("p", [])

    def tearDown(self):
        self.client.__exit__(None, None, None)

    @staticmethod
    def activity(title, text):
        return {"id": "care-activity", "title": title, "patient_explanation": text,
            "activity_type": "care", "status": "active", "source_keys": ["care-source"],
            "scheduled_start": "2026-11-01T10:00:00+02:00", "location": "Nurse clinic",
            "patient_display": {"patient_title": title, "patient_text": text, "facts_text": [text],
                "scheduled_start": "2026-11-01T10:00:00+02:00", "location": "Nurse clinic",
                "preparation": ["Bring your glucose meter"],
                "contact": {"who_contacts_whom": "The nurse will call you"}},
            "facts": [{"fact_id": "care-fact", "fact_type": "instruction", "explicit_id": "care-note",
                "status": "active", "text": text, "source_key": "care-source"}]}

    def publish(self, publication, version, activity):
        view = {"patient_id": "p", "version": version, "as_of": f"2026-11-{version:02d}T10:00:00+02:00",
            "tracks": [{"id": "general", "activities": [activity] if activity else []}]}
        with self.store._transaction() as db:
            Store._publish_db(db, "p", publication, version, view, view["as_of"])

    def notice(self, *, publication="publication-old", activity_id="care-activity", notice_id="old-notice"):
        with self.store._transaction() as db:
            db.execute("""INSERT INTO patient_notifications(
                notification_id,patient_id,kind,priority,title,body,action_label,publication_id,
                publication_version,event_id,target_route,target_identity,occurred_at,available_at,
                source_refs_json,supersedes_id,audience,content_digest,created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (notice_id, "p", "care", "routine", "Earlier care information", "The care team shared this then.",
                 "View details", publication, 1, "source-update:old", "care", activity_id, None,
                 "2026-11-01T10:00:00+02:00", "[]", None, "patient", f"notice-digest:{notice_id}",
                 "2026-11-01T10:00:00+02:00"))

    def get_activity(self, notice_id="old-notice", patient_id="p"):
        return self.client.get(f"/api/patients/{patient_id}/notifications/{notice_id}/activity")

    def test_old_notice_returns_its_activity_and_marks_when_current_activity_changed(self):
        self.publish("publication-old", 1, self.activity("Earlier home care", "Rest before your review."))
        self.notice()
        self.publish("publication-new", 2, self.activity("Current home care", "Rest and drink fluids."))

        response = self.get_activity()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["status"], "changed")
        self.assertEqual(data["notification_publication_id"], "publication-old")
        self.assertEqual(data["current_publication_id"], "publication-new")
        self.assertEqual(data["historical_activity"]["title"], "Earlier home care")
        self.assertEqual(data["historical_activity"]["facts"], ["Rest before your review."])
        self.assertEqual(data["current_activity_id"], "care-activity")
        self.assertEqual(data["historical_activity"]["scheduled_start"], "2026-11-01T10:00:00+02:00")
        self.assertEqual(data["historical_activity"]["preparation"], ["Bring your glucose meter"])
        self.assertEqual(data["historical_activity"]["contact"]["who_contacts_whom"], "The nurse will call you")
        self.assertEqual(data["current_activity"]["explanation"], "Rest and drink fluids.")

    def test_unrelated_publication_does_not_mark_same_activity_as_changed(self):
        activity = self.activity("Same care", "Rest and drink fluids.")
        self.publish("publication-old", 1, activity)
        self.notice()
        self.publish("publication-unrelated", 2, activity)

        self.assertEqual(self.get_activity().json()["status"], "unchanged")

    def test_internal_only_change_is_not_shown_as_a_changed_care_step(self):
        earlier = self.activity("Same care", "Rest and drink fluids.")
        later = self.activity("Same care", "Rest and drink fluids.")
        later["source_keys"] = ["care-source", "later-source"]
        later["facts"][0]["source_key"] = "later-source"
        self.publish("publication-old", 1, earlier)
        self.notice()
        self.publish("publication-new", 2, later)

        # 患者能看到的内容一字未变，不能出现两段一样的“当时/当前”详情。
        self.assertEqual(self.get_activity().json()["status"], "unchanged")

    def test_removed_target_and_missing_snapshot_are_not_replaced_with_current_content(self):
        self.publish("publication-old", 1, self.activity("Earlier home care", "Rest before your review."))
        self.notice()
        self.publish("publication-new", 2, None)
        response = self.get_activity()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "removed")
        self.assertIsNone(response.json()["current_activity_id"])

        self.notice(publication="missing-publication", notice_id="missing-snapshot")
        missing = self.get_activity("missing-snapshot")
        self.assertEqual(missing.status_code, 200, missing.text)
        self.assertEqual(missing.json()["status"], "unavailable")
        self.assertIsNone(missing.json()["historical_activity"])

    def test_patient_identity_is_scoped_to_the_notice(self):
        self.publish("publication-old", 1, self.activity("Earlier home care", "Rest before your review."))
        self.notice()
        self.assertEqual(self.get_activity(patient_id="another-patient").status_code, 404)
        self.assertEqual(self.get_activity("missing-notice").status_code, 404)

    def test_activity_notice_filters_context_marked_detail_before_comparing_versions(self):
        earlier = self.activity("The patient lives with her spouse", "The patient lives with her spouse.")
        earlier["patient_display"]["facts_text"] = ["The patient lives with her spouse.", "Bring your medicine list."]
        earlier["facts"] = [
            {"fact_id": "spouse", "fact_type": "context", "activity_type": "background",
             "patient_use": "detail", "responsible_party": "unknown", "status": "reported",
             "text": "The patient lives with her spouse.", "source_key": "care-source"},
            {"fact_id": "care-fact", "fact_type": "instruction", "activity_type": "care",
             "activity_name": "Appointment preparation", "patient_title": "Appointment preparation",
             "patient_use": "action", "responsible_party": "patient", "patient_action": True,
             "status": "active", "text": "Bring your medicine list.", "source_key": "care-source"},
        ]
        later = self.activity("The patient lives with her spouse", "The patient lives with her spouse in an apartment.")
        later["patient_display"]["facts_text"] = [
            "The patient lives with her spouse in an apartment.", "Bring your medicine list.",
        ]
        later["facts"] = [
            {**earlier["facts"][0], "text": "The patient lives with her spouse in an apartment."},
            earlier["facts"][1],
        ]
        self.publish("publication-old", 1, earlier)
        self.notice()
        self.publish("publication-new", 2, later)

        response = self.get_activity()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["status"], "unchanged")
        self.assertNotIn("spouse", str(data).casefold())
        self.assertIn("Bring your medicine list.", data["historical_activity"]["facts"])
        self.assertEqual(data["historical_activity"]["title"], "Appointment preparation")

    def test_context_marked_detail_alone_has_no_patient_activity_detail(self):
        activity = self.activity("The patient lives with her spouse", "The patient lives with her spouse.")
        activity["patient_display"]["facts_text"] = ["The patient lives with her spouse."]
        activity["facts"] = [{"fact_id": "spouse", "fact_type": "context",
            "activity_type": "background", "patient_use": "detail", "status": "reported",
            "text": "The patient lives with her spouse.", "source_key": "care-source"}]
        self.publish("publication-old", 1, activity)
        self.notice()

        data = self.get_activity().json()

        self.assertNotIn("spouse", str(data).casefold())
        self.assertIsNone(data["historical_activity"])
        self.assertEqual(data["status"], "unresolved")


if __name__ == "__main__":
    unittest.main()
