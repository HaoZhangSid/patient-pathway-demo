"""已有缓存的预约准备按准确来源重整，不给整张预约借未知说明状态。"""
from copy import deepcopy
import unittest

from pathway_generator.instruction_applicability import annotate_applicability, fact_is_current_patient_task
from pathway_generator.presentation import patient_display


NOW = "2026-02-04T12:45:00+02:00"
WHEN = "2026-02-10T10:00:00+02:00"
TEXT = "Bring your medicine list. No fasting is requested."


def fixture(status="booked"):
    shared = {"source_key": "appointment", "source_identity": ["clinic", "person", "booking-1"],
              "source_revision": "r2", "explicit_id": "booking-1", "activity_type": "contact",
              "activity_name": "Nurse review", "clinical_time": NOW, "authored_at": NOW,
              "received_at": NOW, "patient_action": True}
    booking = {**deepcopy(shared), "fact_id": "booking", "fact_type": "appointment", "status": status,
               "scheduled_start": WHEN, "text": "Your nurse review is booked.",
               "evidence_quotes": ["Your nurse review is booked."]}
    instruction = {**deepcopy(shared), "fact_id": "preparation", "fact_type": "instruction",
                   "status": "booked", "text": TEXT, "evidence_quotes": [TEXT],
                   "instruction_scope": {"kind": "unknown", "text": TEXT, "evidence_quotes": [TEXT]}}
    activity = {"id": "review", "title": "Nurse review", "track_id": "general", "phase": "assessment",
                "activity_type": "contact", "status": status, "clinical_time": NOW,
                "planned_start": WHEN, "source_keys": ["appointment"], "facts": [booking, instruction]}
    document = {"key": "appointment", "recordType": "HospitalArrangement", "kind": "appointment",
                "status": status, "arrangementId": "booking-1", "source_identity": shared["source_identity"],
                "source_revision": "r2", "operation": "correct", "content": booking["text"],
                "preparation": TEXT, "clinical_time": NOW, "authored_at": NOW, "scheduledStart": WHEN}
    return activity, {"appointment": document}


class AppointmentPreparationTests(unittest.TestCase):
    def test_old_unknown_cache_is_displayed_as_verified_preparation_without_changing_fact(self):
        activity, documents = fixture()
        original = deepcopy(activity["facts"])
        annotate_applicability([activity], NOW, documents)
        value = activity["instruction_applicability"]["preparation"]
        self.assertEqual(value["state"], "current")
        self.assertEqual(value["reason"], "verified_appointment_preparation")
        self.assertEqual(value["fact_ids"], ["booking"])
        self.assertTrue(fact_is_current_patient_task(activity["facts"][1], value))
        display = patient_display(activity, [activity])
        self.assertEqual(display["status_label"], "Booked")
        self.assertEqual(display["applicability"]["state"], "current")
        self.assertTrue(any("medicine list" in line for line in display["preparation"]))
        self.assertEqual(activity["facts"], original)
        expected = deepcopy(value)
        annotate_applicability([activity], NOW, documents)
        self.assertEqual(activity["instruction_applicability"]["preparation"], expected)

    def test_current_cancelled_and_completed_preparation_follow_only_exact_booking(self):
        for status, state in [("booked", "current"), ("cancelled", "ended"), ("completed", "ended")]:
            with self.subTest(status=status):
                activity, documents = fixture(status)
                other = {**deepcopy(activity["facts"][1]), "fact_id": "ongoing-care",
                         "activity_type": "care", "explicit_id": None, "text": "Continue your long-term foot care.",
                         "evidence_quotes": ["Continue your long-term foot care."],
                         "instruction_scope": {"kind": "ongoing", "text": "Continue your long-term foot care."}}
                activity["facts"].append(other)
                annotate_applicability([activity], NOW, documents)
                self.assertEqual(activity["instruction_applicability"]["preparation"]["state"], state)
                self.assertEqual(activity["instruction_applicability"]["ongoing-care"]["state"], "current")

    def test_unverified_preparation_does_not_become_current_even_when_operation_is_correct(self):
        for variant in ["patient", "version", "source-key", "appointment-id", "quote", "text", "missing-parent",
                        "ambiguous-parent", "future-authored", "future-received", "retract", "historical", "negated",
                        "source-status", "source-authored", "source-start", "source-end", "missing-scope-unverified",
                        "missing-arrangement-id", "missing-explicit-id"]:
            with self.subTest(variant=variant):
                activity, documents = fixture()
                instruction = activity["facts"][1]
                if variant == "patient":
                    instruction["source_identity"][1] = "other-person"
                elif variant == "version":
                    instruction["source_revision"] = "r1"
                elif variant == "source-key":
                    instruction["source_key"] = "unrelated"
                elif variant == "appointment-id":
                    instruction["explicit_id"] = "other-booking"
                elif variant == "quote":
                    instruction["evidence_quotes"] = ["Other evidence."]
                elif variant == "text":
                    instruction["text"] = "Bring your insulin pump."
                elif variant == "missing-parent":
                    activity["facts"].pop(0)
                elif variant == "ambiguous-parent":
                    activity["facts"].append({**deepcopy(activity["facts"][0]), "fact_id": "second-booking"})
                elif variant == "future-authored":
                    instruction["authored_at"] = "2026-02-05T12:00:00+02:00"
                elif variant == "future-received":
                    instruction["received_at"] = "2026-02-05T12:00:00+02:00"
                elif variant == "retract":
                    documents["appointment"]["operation"] = "retract"
                elif variant == "historical":
                    instruction["is_historical"] = True
                elif variant == "negated":
                    instruction["is_negated"] = True
                elif variant == "source-status":
                    documents["appointment"]["status"] = "cancelled"
                elif variant == "source-authored":
                    documents["appointment"]["authored_at"] = "2026-02-05T12:00:00+02:00"
                elif variant == "source-start":
                    documents["appointment"]["scheduledStart"] = "2026-02-11T10:00:00+02:00"
                elif variant == "source-end":
                    documents["appointment"]["scheduledEnd"] = "2026-02-10T11:00:00+02:00"
                elif variant == "missing-scope-unverified":
                    instruction.pop("instruction_scope")
                    instruction["source_revision"] = "unverified-old-cache"
                elif variant == "missing-arrangement-id":
                    documents["appointment"].pop("arrangementId")
                else:
                    instruction["explicit_id"] = None
                annotate_applicability([activity], NOW, documents)
                value = activity["instruction_applicability"]["preparation"]
                self.assertNotEqual(value["reason"], "verified_appointment_preparation")
                if value["state"] == "unknown":
                    display = patient_display(activity, [activity])
                    if any(fact.get("fact_type") == "appointment" for fact in activity["facts"]):
                        self.assertEqual(display["preparation"], [])
                    self.assertFalse(fact_is_current_patient_task(instruction, value))

    def test_missing_scope_old_cache_is_current_only_with_exact_formal_arrangement_evidence(self):
        activity, documents = fixture()
        instruction = activity["facts"][1]
        instruction.pop("instruction_scope")
        annotate_applicability([activity], NOW, documents)
        value = activity["instruction_applicability"]["preparation"]
        self.assertEqual(value["state"], "current")
        self.assertEqual(value["reason"], "verified_appointment_preparation")
        self.assertTrue(fact_is_current_patient_task(instruction, value))

    def test_finer_conditions_or_times_are_not_replaced_by_booking_status(self):
        for scope in [
            {"kind": "condition", "condition": "Only if the nurse asks you to bring it."},
            {"kind": "time_window", "starts_at": "2026-02-09T10:00:00+02:00"},
            {"kind": "event", "reference_id": "another-event"},
            {"kind": "event", "stage": "after a separate preparation call"},
        ]:
            with self.subTest(scope=scope):
                activity, documents = fixture()
                activity["facts"][1]["instruction_scope"] = {"text": TEXT, **scope}
                annotate_applicability([activity], NOW, documents)
                self.assertNotEqual(activity["instruction_applicability"]["preparation"]["reason"],
                                    "verified_appointment_preparation")

    def test_unknown_cached_condition_is_not_upgraded_to_unconditional_preparation(self):
        for text in ["If the nurse asks, bring your medicine list.", "Do not fast unless the clinic asks you to.",
                     "Bring the meter only when the nurse requests it.", "Use it as needed."]:
            with self.subTest(text=text):
                activity, documents = fixture()
                instruction = activity["facts"][1]
                instruction.update(text=text, evidence_quotes=[text],
                                   instruction_scope={"kind": "unknown", "text": text, "evidence_quotes": [text]})
                documents["appointment"]["preparation"] = text
                annotate_applicability([activity], NOW, documents)
                value = activity["instruction_applicability"]["preparation"]
                self.assertNotEqual(value["reason"], "verified_appointment_preparation")
                self.assertFalse(fact_is_current_patient_task(instruction, value))

    def test_formal_source_status_uses_same_normalization_as_extraction(self):
        for source_status, status in [("requested", "ordered"), ("accepted", "planned"), ("fulfilled", "completed")]:
            with self.subTest(source_status=source_status):
                activity, documents = fixture(status)
                documents["appointment"]["status"] = source_status
                annotate_applicability([activity], NOW, documents)
                expected = "ended" if status == "completed" else "current"
                self.assertEqual(activity["instruction_applicability"]["preparation"]["state"], expected)

    def test_passing_appointment_clock_is_not_proof_it_happened(self):
        activity, documents = fixture()
        annotate_applicability([activity], "2026-02-11T12:00:00+02:00", documents)
        value = activity["instruction_applicability"]["preparation"]
        self.assertEqual(value["state"], "unknown")
        self.assertEqual(value["reason"], "appointment_completion_unconfirmed")
        self.assertEqual(activity["facts"][0]["status"], "booked")


if __name__ == "__main__":
    unittest.main()
