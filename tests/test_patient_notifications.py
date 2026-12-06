"""Durable patient notification projection and read state."""
from __future__ import annotations

import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pathway_generator.store import Store
from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.projection import source_document_metadata


def view(version: int, body: str, source_key: str | None = None) -> dict:
    source_key = source_key or f"report-{version}"
    stamp = f"2026-11-{version:02d}T10:00:00+00:00"
    source = SourceEnvelope(key=source_key, identity={"systemId": "lab", "sourcePatientId": "local", "recordId": "panel"},
        revisionId=f"r{version}", predecessorRevisionId=f"r{version-1}" if version > 1 else None,
        operation="correct" if version > 1 else "create", organizationId="lab", unitId="lab", authorRole="laboratory scientist",
        authoredAt=stamp, clinicalTime=stamp, sourcePayload={"documentType": "Laboratory report", "content": body})
    activity = {
        "id": "report-activity",
        "title": "Influenza test result",
        "activity_type": "test",
        "source_keys": [source_key],
        "facts": [BoundFact(fact_id=f"fact-{version}", fact_type="result", activity_type="test", activity_name="Influenza test",
            care_track="respiratory", phase="investigation", status="final", text=body, evidence_quotes=[body],
            source_key=source_key, source_identity=source.identity.token(), source_revision=source.revisionId,
            organization_id="lab", author_role=source.authorRole, authored_at=stamp, clinical_time=stamp, received_at=stamp,
            explicit_id="influenza-report").model_dump(mode="json")],
    }
    return {
        "patient_id": "p", "version": version, "as_of": stamp,
        "source_documents": source_document_metadata([source], {source.key}),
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
    activity["facts"][0]["report_events"] = [{"action": "reference", "object_text": "Influenza test result",
        "report_reference": "source-document-1", "status": "completed", "evidence_quote": "Influenza A was detected."}]
    return current


def ingest_source(store, current):
    store.bind_patients("p", [{"systemId": "lab", "sourcePatientId": "local", "patientId": "p"}])
    fact = current["tracks"][0]["activities"][0]["facts"][0]
    source = SourceEnvelope(key=fact["source_key"], identity={"systemId": "lab", "sourcePatientId": "local", "recordId": "panel"},
        revisionId=fact["source_revision"], predecessorRevisionId=f"r{current['version']-1}" if current["version"] > 1 else None,
        operation="correct" if current["version"] > 1 else "create", organizationId="lab", unitId="lab",
        authorRole=fact["author_role"], authoredAt=fact["authored_at"], clinicalTime=fact["clinical_time"],
        sourcePayload={"documentType": "Laboratory report", "content": fact["text"]})
    store.ingest("p", source.key, fact["received_at"], [source], preserve_view=True)


class PatientNotificationTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")

    def publish(self, current: dict, previous: dict | None, publication: str):
        ingest_source(self.store, current)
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
        target = json.loads(item["target_identity"])
        self.assertEqual(target["schema"], "notification-target-1")
        self.assertEqual(target["source_identity"], ["lab", "local", "panel"])
        self.assertEqual(target["report_revision"], "r1")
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

    def test_report_source_reference_does_not_replace_certified_report_identity(self):
        self.publish(activity_view_without_report_id(), None, "publication-1")
        item = self.store.list_notifications("p")[0]
        self.assertEqual(item["target_route"], "reports")
        target = json.loads(item["target_identity"])
        self.assertTrue(target["report_id"].startswith("report-"))
        self.assertEqual(target["source_keys"], ["report-1"])
        self.assertNotEqual(target["report_id"], "source-document-1")

    @staticmethod
    def publish_snapshot(store, current, publication):
        ingest_source(store, current)
        with store._transaction() as db:
            store._ensure_patient(db, "p")
            Store._publish_db(db, "p", publication, current["version"], current,
                              "2026-11-19T10:00:00+00:00")

    def test_notification_snapshot_binds_limited_list_total_count_and_exact_publication(self):
        self.publish_snapshot(self.store, view(1, "First result."), "publication-1")
        self.publish_snapshot(self.store, view(2, "Corrected result."), "publication-2")
        snapshot = self.store.notification_snapshot("p", unread_only=True, limit=1)
        self.assertEqual(snapshot["patient_id"], "p")
        self.assertEqual(len(snapshot["notifications"]), 1)
        # 同一份报告的两次变化在患者列表里合成一条：最新的在上，较早的折叠在里面。
        self.assertEqual(snapshot["unread_count"], 1)
        self.assertEqual(snapshot["notifications"][0]["publication_id"], "publication-2")
        self.assertEqual(len(snapshot["notifications"][0]["earlier"]), 1)
        self.assertEqual(self.store.unread_notification_count("p"), 2)
        self.assertEqual(snapshot["publication_ref"], self.store.published_reference("p"))
        self.assertEqual(snapshot["publication_ref"]["publication_id"], "publication-2")
        self.assertEqual(snapshot["publication_ref"]["source_revision"], 2)
        self.assertEqual(self.store.notification_snapshot("missing"), {
            "patient_id": "missing", "publication_ref": None, "notifications": [], "unread_count": 0})
        with self.assertRaises(ValueError):
            self.store.notification_snapshot("p", limit=-1)

    def test_publish_between_notification_reads_cannot_mix_the_three_results(self):
        # 临时WAL数据库允许另一个连接在读取期间提交真实事务，不连接维护库。
        with TemporaryDirectory(prefix="pathway-notification-snapshot-") as directory:
            store = Store(str(Path(directory) / "snapshot.sqlite"))
            self.publish_snapshot(store, view(1, "First result."), "publication-1")
            original = store._list_notifications_db
            def concurrent_publish(db, patient_id, **options):
                self.publish_snapshot(store, view(2, "New result."), "publication-2")
                return original(db, patient_id, **options)
            with patch.object(store, "_list_notifications_db", side_effect=concurrent_publish):
                snapshot = store.notification_snapshot("p")
            self.assertEqual(snapshot["publication_ref"]["publication_id"], "publication-1")
            self.assertEqual([row["publication_id"] for row in snapshot["notifications"]], ["publication-1"])
            self.assertEqual(snapshot["unread_count"], 1)
            latest = store.notification_snapshot("p")
            self.assertEqual(latest["unread_count"], 1)
            self.assertEqual(latest["notifications"][0]["publication_id"], "publication-2")
            self.assertEqual(store.unread_notification_count("p"), 2)

    def test_marking_read_between_list_and_count_keeps_one_consistent_read_snapshot(self):
        with TemporaryDirectory(prefix="pathway-notification-read-") as directory:
            store = Store(str(Path(directory) / "snapshot.sqlite"))
            self.publish_snapshot(store, view(1, "First result."), "publication-1")
            notification_id = store.list_notifications("p")[0]["notification_id"]
            original = store._unread_notification_count_db
            def concurrent_read(db, patient_id, **options):
                store.mark_notification_read(patient_id, notification_id)
                return original(db, patient_id, **options)
            with patch.object(store, "_unread_notification_count_db", side_effect=concurrent_read):
                snapshot = store.notification_snapshot("p")
            self.assertIsNone(snapshot["notifications"][0]["read_at"])
            self.assertEqual(snapshot["unread_count"], 1)
            self.assertEqual(store.unread_notification_count("p"), 0)


if __name__ == "__main__":
    unittest.main()
