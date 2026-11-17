"""健康档案只投影有照护用途的当前事实。"""
import unittest

from pathway_generator.app import _patient_view_copy
from pathway_generator.presentation import build_profile_items


def fact(fact_id, *, fact_type, activity_type, status, text, phase="ongoing",
         source_key="record-1", source_revision="rev-1", is_negated=False):
    return {
        "fact_id": fact_id, "fact_type": fact_type, "activity_type": activity_type,
        "status": status, "phase": phase, "text": text, "source_key": source_key,
        "source_revision": source_revision, "is_negated": is_negated,
        "clinical_time": "2026-02-04", "authored_at": "2026-02-04T08:00:00+02:00",
    }


class PatientProfileTests(unittest.TestCase):
    def test_profile_excludes_private_background_and_acute_diagnoses(self):
        view = {"tracks": [{"id": "diabetes", "activities": [{
            "id": "background", "facts": [
                fact("condition", fact_type="diagnosis", activity_type="diagnosis", status="active",
                     text="Type 1 diabetes remains active under specialist follow-up."),
                fact("spouse", fact_type="context", activity_type="background", status="reported",
                     phase="ongoing", text="The patient lives with her spouse."),
                fact("acute", fact_type="diagnosis", activity_type="diagnosis", status="confirmed",
                     phase="assessment", text="A moderate foot infection was documented."),
            ]}, {"id": "device", "facts": [
                fact("pump", fact_type="context", activity_type="background", status="active",
                     text="She uses a continuous subcutaneous insulin infusion pump."),
                fact("mri", fact_type="order", activity_type="medication", status="confirmed",
                     phase="treatment", text="The insulin pump must be disconnected before the MRI scan."),
            ]}, {"id": "allergy", "facts": [
                fact("allergy", fact_type="context", activity_type="background", status="reported",
                     text="The patient reported no known medication allergies."),
            ]}]}]}
        items = build_profile_items(view)
        self.assertEqual({item["category"] for item in items}, {"condition", "device", "allergy"})
        self.assertNotIn("The patient lives with her spouse.", [item["patient_text"] for item in items])
        self.assertNotIn("A moderate foot infection was documented.", [item["patient_text"] for item in items])
        self.assertEqual([item["title"] for item in items if item["category"] == "device"], ["Insulin pump"])
        allergy = next(item for item in items if item["category"] == "allergy")
        self.assertTrue(allergy["is_negated"])
        self.assertTrue(allergy["source_refs"][0]["source_revision"])

    def test_empty_profile_does_not_invent_missing_allergy_or_condition(self):
        view = {"tracks": [{"id": "general", "activities": [{"id": "one", "facts": [
            fact("social", fact_type="context", activity_type="background", status="reported",
                 phase="ongoing", text="The patient works in school catering."),
        ]}]}]}
        self.assertEqual(build_profile_items(view), [])

    def test_patient_copy_backfills_profile_for_an_older_published_snapshot(self):
        view = {"patient_summary": {"home": {"headline": "Your care"}},
                "tracks": [{"id": "diabetes", "activities": [{"id": "profile", "facts": [
                    fact("condition", fact_type="diagnosis", activity_type="diagnosis", status="active",
                         text="Type 1 diabetes remains active under specialist follow-up."),
                    fact("pump", fact_type="context", activity_type="background", status="active",
                         text="The patient uses an insulin pump."),
                ]}]}]}

        patient_copy = _patient_view_copy(view)

        self.assertEqual([item["title"] for item in patient_copy["patient_summary"]["profile_items"]],
                         ["Type 1 diabetes", "Insulin pump"])
        self.assertNotIn("profile_items", view["patient_summary"])


if __name__ == "__main__":
    unittest.main()
