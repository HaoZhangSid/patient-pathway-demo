"""A7：人工编辑必须绑定唯一History事件并保留发布边界。"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from pathway_generator.patient_content_integration import (
    activity_event_copy_match,
    apply_activity_wording_to_event_copy,
    build_patient_content_candidate,
)
from pathway_generator.store import Store
from test_patient_events import fact, source


class PatientContentEditTests(unittest.TestCase):
    def setUp(self):
        self.source = source("a7-edit")
        self.fact = fact(self.source, "a7-fact", fact_type="result", activity_type="test",
                         status="final", text="MRI performed. No bone infection seen.")
        self.candidate, _ = asyncio.run(build_patient_content_candidate(
            "patient-1", [self.fact], [self.source]))
        self.view = {"patient_content_candidate": self.candidate}
        self.activity = {"id":"activity-1", "facts":[self.fact.model_dump(mode="json")]}

    def test_match_requires_same_unique_fact_set(self):
        match = activity_event_copy_match(self.view, self.activity)
        self.assertIsNotNone(match)

        incomplete = deepcopy(self.activity)
        incomplete["facts"] = []
        self.assertIsNone(activity_event_copy_match(self.view, incomplete))

        duplicate_view = deepcopy(self.view)
        raw = duplicate_view["patient_content_candidate"]["patient_content"]
        event_id = next(iter(raw["events_by_id"]))
        copy_id = event_id + "-duplicate"
        duplicate_event = deepcopy(raw["events_by_id"][event_id])
        duplicate_event["event_id"] = copy_id
        duplicate_copy = deepcopy(raw["copy_by_event_id"][event_id])
        duplicate_copy["event_id"] = copy_id
        raw["events_by_id"][copy_id] = duplicate_event
        raw["copy_by_event_id"][copy_id] = duplicate_copy
        self.assertIsNone(activity_event_copy_match(duplicate_view, self.activity))

    def test_edit_updates_summary_with_original_evidence_and_checks_revision(self):
        event_data, copy_data = activity_event_copy_match(self.view, self.activity)
        result = apply_activity_wording_to_event_copy(
            self.view, self.activity, title="Your foot scan result",
            patient_explanation="The scan did not show a bone infection.",
            event_id=event_data["event_id"], expected_copy_revision=copy_data["copy_revision"])
        content = self.candidate["patient_content"]
        patient_copy = content["copy_by_event_id"][event_data["event_id"]]
        event = content["events_by_id"][event_data["event_id"]]
        self.assertEqual(patient_copy["title"], "Your foot scan result")
        self.assertEqual(patient_copy["summary"]["text"], "The scan did not show a bone infection.")
        self.assertEqual(patient_copy["summary"]["fact_ids"], event["fact_ids"])
        self.assertEqual(patient_copy["summary"]["source_revision_refs"], event["source_refs"])
        self.assertEqual(result["base_copy_revision"], 1)
        with self.assertRaisesRegex(ValueError, "changed since you opened"):
            apply_activity_wording_to_event_copy(
                self.view, self.activity, title="Stale wording", patient_explanation="Stale wording.",
                event_id=event_data["event_id"], expected_copy_revision=1)

    def test_old_edit_audit_table_migrates_with_activity_history(self):
        temp_root = Path(os.environ.get("PATHWAY_TEST_TEMP", "E:/Temp/patient-pathway-tests"))
        temp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="a7-schema-", dir=temp_root) as directory:
            database = Path(directory) / "legacy.sqlite3"
            connection = sqlite3.connect(database)
            try:
                connection.execute("""CREATE TABLE proposal_edits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    proposal_id TEXT NOT NULL,
                    patient_id TEXT NOT NULL,
                    activity_id TEXT NOT NULL,
                    field TEXT NOT NULL DEFAULT 'title',
                    old_title TEXT NOT NULL,
                    new_title TEXT NOT NULL,
                    source_quote TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    editor TEXT NOT NULL,
                    edited_at TEXT NOT NULL
                )""")
                connection.execute("""INSERT INTO proposal_edits(
                    proposal_id,patient_id,activity_id,field,old_title,new_title,source_quote,note,editor,edited_at
                ) VALUES('p1','patient-1','activity-1','title','Old','New','Source','Reason','nurse','2026-01-01')""")
                connection.commit()
            finally:
                connection.close()

            Store(database)

            connection = sqlite3.connect(database)
            try:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(proposal_edits)")}
                row = connection.execute("SELECT target_type,target_id,field_path,base_copy_revision,evidence_refs_json FROM proposal_edits").fetchone()
            finally:
                connection.close()
            self.assertTrue({"target_type", "target_id", "field_path", "base_copy_revision", "evidence_refs_json"}.issubset(columns))
            self.assertEqual(row, ("activity", "activity-1", "title", None, "[]"))


if __name__ == "__main__":
    unittest.main()
