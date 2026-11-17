"""Durable patient notification projection and read state."""
from __future__ import annotations

import unittest

from pathway_generator.store import Store


def view(version: int, body: str, source_key: str = "report-1") -> dict:
    activity = {
        "id": "report-activity",
        "title": "Influenza test result",
        "activity_type": "test",
        "source_keys": [source_key],
        "facts": [{"fact_type": "result", "activity_type": "test", "text": body,
                   "source_key": source_key, "explicit_id": "influenza-report"}],
    }
    return {
        "version": version,
        "tracks": [{"id": "respiratory", "activities": [activity]}],
        "last_update": {"patient_delta": {"change_details": [{
            "type": "added" if version == 1 else "updated", "id": activity["id"],
            "title": activity["title"], "source_keys": [source_key],
            "evidence": [{"text": body, "source_keys": [source_key]}],
        }]}},
    }


def activity_view_without_report_id() -> dict:
    current = view(1, "Influenza A was detected.")
    activity = current["tracks"][0]["activities"][0]
    activity["facts"][0].pop("explicit_id", None)
    activity["facts"][0]["report_events"] = [{"report_reference": "source-document-1", "status": "completed"}]
    return current


class PatientNotificationTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")

    def publish(self, current: dict, previous: dict | None, publication: str):
        with self.store._transaction() as db:
            self.store._ensure_patient(db, "p")
            self.store._publish_notifications_db(
                db, "p", publication, current["version"], previous, current,
                f"2026-11-{current['version']:02d}T10:00:00+00:00",
            )

    def test_projection_is_empty_before_publish_and_has_stable_fields_after_publish(self):
        first = view(1, "Influenza A was detected.")
        with self.store._transaction() as db:
            self.store._ensure_patient(db, "p")
        self.assertEqual(self.store.list_notifications("p"), [])
        self.publish(first, None, "publication-1")
        notifications = self.store.list_notifications("p")
        self.assertEqual(len(notifications), 1)
        item = notifications[0]
        self.assertEqual(item["kind"], "result")
        self.assertEqual(item["target_route"], "reports")
        self.assertEqual(item["target_identity"], "influenza-report")
        self.assertEqual(item["publication_id"], "publication-1")
        self.assertEqual(item["publication_version"], 1)
        self.assertEqual(item["source_refs"], ["report-1"])
        self.assertIsNone(item["read_at"])

    def test_same_content_deduplicates_and_changed_content_supersedes(self):
        first = view(1, "Influenza A was detected.")
        self.publish(first, None, "publication-1")
        self.publish(first, first, "publication-duplicate")
        self.assertEqual(len(self.store.list_notifications("p")), 1)
        changed = view(2, "The report now says influenza B was detected.", "report-2")
        self.publish(changed, first, "publication-2")
        notifications = self.store.list_notifications("p")
        self.assertEqual(len(notifications), 2)
        current = next(item for item in notifications if item["publication_id"] == "publication-2")
        old = next(item for item in notifications if item["publication_id"] == "publication-1")
        self.assertEqual(current["supersedes_id"], old["notification_id"])

    def test_single_and_all_read_are_independent_from_projection(self):
        self.publish(view(1, "A result."), None, "publication-1")
        notification = self.store.list_notifications("p")[0]
        self.assertEqual(self.store.unread_notification_count("p"), 1)
        read = self.store.mark_notification_read("p", notification["notification_id"],
                                                 "2026-11-17T10:00:00+00:00")
        self.assertEqual(read["read_at"], "2026-11-17T10:00:00+00:00")
        self.assertEqual(self.store.unread_notification_count("p"), 0)
        self.assertEqual(self.store.mark_all_notifications_read("p"), 0)

    def test_report_source_reference_does_not_replace_activity_identity(self):
        self.publish(activity_view_without_report_id(), None, "publication-1")
        item = self.store.list_notifications("p")[0]
        self.assertEqual(item["target_route"], "reports")
        self.assertEqual(item["target_identity"], "report-activity")


if __name__ == "__main__":
    unittest.main()
