"""健康档案只投影有照护用途的当前事实。"""
from copy import deepcopy
import unittest
import json

from pathway_generator.app import _patient_view_copy
from pathway_generator.presentation import add_care_steps, build_profile_items
from pathway_generator.patient_visibility import source_only_fact_ids
from pathway_generator.projection import build_pathway

from test_patient_events import fact as bound_fact, source as source_envelope


def fact(fact_id, *, fact_type, activity_type, status, text, phase="ongoing",
         source_key="record-1", source_revision="rev-1", is_negated=False, activity_name=None):
    return {"activity_name": activity_name,
        "fact_id": fact_id, "fact_type": fact_type, "activity_type": activity_type,
        "status": status, "phase": phase, "text": text, "source_key": source_key,
        "source_revision": source_revision, "is_negated": is_negated,
        "clinical_time": "2026-02-04", "authored_at": "2026-02-04T08:00:00+02:00",
    }


class PatientProfileTests(unittest.TestCase):
    def test_context_fact_cannot_be_promoted_to_event_detail(self):
        facts = [{"fact_id": "spouse", "fact_type": "context", "activity_type": "background",
                  "patient_use": "detail", "responsible_party": "unknown"}]
        uses = [{"fact_id": "spouse", "event_id": "event-1", "uses": ["detail"]}]

        hidden = source_only_fact_ids(facts, uses, event_id="event-1")

        self.assertEqual(hidden, {"spouse"})

    def test_fact_level_source_only_cannot_be_overridden_by_a_stale_event_use(self):
        facts = [{"fact_id": "spouse", "fact_type": "context", "activity_type": "background",
                  "patient_use": "source_only", "responsible_party": "unknown"}]
        uses = [{"fact_id": "spouse", "event_id": "event-1", "uses": ["detail"]}]

        hidden = source_only_fact_ids(facts, uses, event_id="event-1")

        self.assertEqual(hidden, {"spouse"})

    def test_profile_excludes_private_background_and_acute_diagnoses(self):
        view = {"tracks": [{"id": "diabetes", "activities": [{
            "id": "background", "facts": [
                fact("condition", fact_type="diagnosis", activity_type="diagnosis", status="active",
                     text="Type 1 diabetes remains active under specialist follow-up.", activity_name="Type 1 diabetes"),
                fact("spouse", fact_type="context", activity_type="background", status="reported",
                     phase="ongoing", text="The patient lives with her spouse."),
                fact("acute", fact_type="diagnosis", activity_type="diagnosis", status="confirmed",
                     phase="assessment", text="A moderate foot infection was documented."),
            ]}, {"id": "device", "facts": [
                fact("pump", fact_type="context", activity_type="background", status="active",
                     text="She uses a continuous subcutaneous insulin infusion pump.", activity_name="Insulin pump"),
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
        self.assertTrue(next(item for item in items if item["category"] == "device")["patient_text"].startswith("You use "))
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
                         text="Type 1 diabetes remains active under specialist follow-up.", activity_name="Type 1 diabetes"),
                    fact("pump", fact_type="context", activity_type="background", status="active",
                         text="The patient uses an insulin pump.", activity_name="Insulin pump"),
                ]}]}]}

        patient_copy = _patient_view_copy(view)

        self.assertEqual([item["title"] for item in patient_copy["patient_summary"]["profile_items"]],
                         ["Type 1 diabetes", "Insulin pump"])
        self.assertNotIn("profile_items", view["patient_summary"])

    def test_patient_copy_removes_source_only_background_and_rebuilds_display(self):
        src = source_envelope("mixed-triage", patient="private-background-patient")
        facts = [
            bound_fact(src, "diabetes", fact_type="diagnosis", activity_type="diagnosis",
                       activity_name="Type 1 diabetes", status="active", phase="ongoing",
                       patient_use="source_only", text="The patient has type 1 diabetes."),
            bound_fact(src, "spouse", fact_type="context", activity_type="background",
                       activity_name="Social background", status="reported",
                       phase="ongoing", patient_use="detail",
                       text="The patient lives with her spouse."),
            bound_fact(src, "pump", activity_name="Insulin pump", status="active",
                       phase="ongoing", patient_use="source_only",
                       text="The patient uses a continuous subcutaneous insulin infusion pump."),
            bound_fact(src, "allergy", activity_name="Medication allergy history", status="reported",
                       phase="ongoing", patient_use="source_only",
                       text="The patient reported no known medication allergies."),
            bound_fact(src, "reason", fact_type="symptom", activity_type="background",
                       activity_name="New foot problem", phase="assessment", patient_use="detail",
                       text="The patient reports a new foot wound."),
            bound_fact(src, "booking", fact_type="appointment", activity_type="contact",
                       activity_name="Urgent foot assessment", status="booked",
                       patient_action=True, responsible_party="patient", patient_use="action",
                       scheduled_start="2025-10-05T10:05:00+03:00",
                       text="An urgent foot assessment is booked for 10:05."),
            bound_fact(src, "preparation", fact_type="instruction", activity_type="contact",
                       activity_name="Appointment preparation", status="planned",
                       patient_action=True, responsible_party="patient", patient_use="action",
                       text="Bring your medicine list, insulin pump and glucose meter."),
            bound_fact(src, "transfer", fact_type="instruction", activity_type="contact",
                       activity_name="Hospital transfer", status="planned",
                       responsible_party="caregiver", patient_use="detail",
                       text="Your spouse agreed to drive you directly to the emergency department."),
            bound_fact(src, "work-limit", fact_type="work_plan", activity_type="care",
                       activity_name="Work restriction", status="planned", phase="treatment",
                       responsible_party="patient", patient_use="action",
                       text="Do not return to prolonged-standing duties before your review."),
        ]
        view = add_care_steps(build_pathway("private-background-patient", facts, [src],
                                            as_of="2025-10-05T09:30:00+03:00", version=1))
        # Simulate an older saved overview that still contains the fact the
        # patient-facing response must remove from every derived display.
        view["patient_summary"].setdefault("information_groups", []).append({
            "title": "Background", "items": [{"text": "The patient lives with her spouse.",
                                                   "fact_ids": ["spouse"]}],
        })
        view["patient_summary"].setdefault("updates", []).append({
            "text": "The patient lives with her spouse.", "fact_ids": ["spouse"],
        })
        background_activity = next(
            activity for track in view["tracks"] for activity in track["activities"]
            if any(item["fact_id"] == "spouse" for item in activity.get("facts", []))
        )
        booking_activity = next(
            activity for track in view["tracks"] for activity in track["activities"]
            if any(item["fact_id"] == "booking" for item in activity.get("facts", []))
        )
        view["last_update"] = {"patient_delta": {"change_details": [
            {"id": background_activity["id"], "title": "Recorded findings and background",
             "current": {"text": "The patient lives with her spouse.", "facts": [
                 {"fact_id": "spouse", "text": "The patient lives with her spouse."},
             ]},
             "evidence": [{"fact_id": "spouse", "text": "Social history: The patient lives with her spouse."}]},
            {"id": booking_activity["id"], "title": "Urgent foot assessment",
             "current": {"text": "An urgent foot assessment is booked for 10:05.", "facts": [
                 {"fact_id": "booking", "text": "An urgent foot assessment is booked for 10:05."},
             ]},
             "evidence": [{"fact_id": "booking", "text": "The urgent foot assessment is booked for 10:05."}]},
        ]}}
        before = deepcopy(view)

        patient_view = _patient_view_copy(view)
        visible_json = json.dumps(patient_view)
        visible_fact_ids = {fact["fact_id"] for track in patient_view["tracks"]
                            for activity in track["activities"] for fact in activity["facts"]}
        profile = patient_view["patient_summary"]["profile_items"]

        self.assertNotIn("The patient lives with her spouse.", visible_json)
        self.assertNotIn("spouse", visible_fact_ids)
        safe_update = json.dumps(patient_view.get("last_update", {}))
        self.assertNotIn("The patient lives with her spouse.", safe_update)
        self.assertIn("An urgent foot assessment is booked for 10:05.", safe_update)
        self.assertTrue({"reason", "booking", "preparation", "transfer", "work-limit"}.issubset(visible_fact_ids))
        self.assertIn("Your spouse agreed to drive you directly to the emergency department.", visible_json)
        self.assertIn("Do not return to prolonged-standing duties before your review.", visible_json)
        self.assertEqual({item["category"] for item in profile}, {"condition", "device", "allergy"})
        self.assertEqual([item["title"] for item in profile if item["category"] == "condition"],
                         ["Type 1 diabetes"])
        self.assertEqual([item["title"] for item in profile if item["category"] == "device"],
                         ["Insulin pump"])
        self.assertEqual(view, before)


if __name__ == "__main__":
    unittest.main()
