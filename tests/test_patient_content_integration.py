"""R4 事件候选只能进入待审提案，不能泄漏到患者正式内容。"""
import asyncio
import unittest

from pathway_generator.patient_content_integration import build_patient_content_candidate
from pathway_generator.models import BoundFact

from test_patient_events import fact, source


class PatientContentIntegrationTests(unittest.TestCase):
    def test_candidate_keeps_one_contact_with_reason_action_and_source_only_background(self):
        src = source("triage")
        rows = [
            fact(src, "background", fact_type="context", activity_type="background",
                 phase="ongoing", text="The patient has type 1 diabetes."),
            fact(src, "reason", fact_type="symptom", activity_type="contact",
                 text="A new foot wound was reported."),
            fact(src, "arrangement", fact_type="appointment", activity_type="contact",
                 explicit_id="appointment-1", status="booked",
                 scheduled_start="2025-10-05T10:05:00+03:00",
                 text="An urgent assessment was booked."),
            fact(src, "preparation", fact_type="instruction", activity_type="contact",
                 patient_action=True, responsible_party="patient",
                 text="Bring the insulin pump."),
        ]
        candidate, metrics = asyncio.run(build_patient_content_candidate("patient-1", rows, [src]))

        self.assertEqual(candidate["status"], "draft")
        content = candidate["patient_content"]
        # 分诊记录本身是一次接触；其中约好的评估是另一项安排（两项各自成事件）。
        self.assertEqual(candidate["summary"]["event_count"], 2)
        self.assertEqual(len(metrics), 2)
        contact_id = next(event_id for event_id, event in content["events_by_id"].items()
                          if "reason" in event["fact_ids"])
        self.assertNotIn("arrangement", content["events_by_id"][contact_id]["fact_ids"])
        copy = content["copy_by_event_id"][contact_id]
        covered = {fact_id for item in [*copy["claims"], *copy["actions"], *copy["detail_sections"]]
                   for fact_id in item["fact_ids"]}
        self.assertIn("reason", covered)
        self.assertIn("preparation", covered)
        self.assertNotIn("background", covered)
        self.assertIn("background", content["events_by_id"][contact_id]["fact_ids"])
        self.assertIn("source_only", {
            use for row in content["fact_uses"] if row["fact_id"] == "background" for use in row["uses"]
        })
        self.assertNotEqual(copy["title"], "The patient has type 1 diabetes.")

    def test_candidate_builder_does_not_mutate_facts(self):
        src = source("result")
        row = fact(src, "result", fact_type="result", activity_type="test",
                   text="The result was not detected at 09:45.")
        before = row.model_dump(mode="json")
        asyncio.run(build_patient_content_candidate("patient-1", [row], [src]))
        self.assertEqual(row.model_dump(mode="json"), before)

    def test_candidate_records_publication_and_source_manifest_binding(self):
        src = source("bound")
        candidate, _ = asyncio.run(build_patient_content_candidate(
            "patient-1", [fact(src, "record", text="A recorded contact.")], [src],
            publication_base={"publication_id": "published-1", "source_revision": 4},
            source_manifest_digest="manifest-1"))
        content = candidate["patient_content"]
        self.assertEqual(content["publication_base"], {"publication_id": "published-1", "source_revision": 4})
        self.assertEqual(content["source_manifest_digest"], "manifest-1")


if __name__ == "__main__":
    unittest.main()
