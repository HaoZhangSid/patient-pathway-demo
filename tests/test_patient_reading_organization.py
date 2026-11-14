"""Source and responsibility boundaries for shared patient reading entrances."""
from copy import deepcopy
import unittest

from pathway_generator.patient_organization import (
    arrangement_key, care_note_schedule, current_gaps, explicit_plan_parent, information_groups, source_role, unresolved_medication_gaps,
)
from pathway_generator.instruction_applicability import patient_information_item


def fact(identifier, text, **fields):
    row = {"fact_id": identifier, "fact_type": "instruction", "text": text,
           "source_key": "note", "source_identity": ["hospital", "patient", "note"],
           "source_revision": "r1", "authored_at": "2026-02-04T12:00:00+02:00",
           "encounter_id": "visit", "author_role": "General practitioner",
           "responsible_party": "unknown", "evidence_quotes": [text], "details": []}
    row.update(fields)
    return row


class PatientReadingOrganizationTests(unittest.TestCase):
    def test_nursing_receipt_and_authorised_plan_are_staff_but_patient_clause_is_patient(self):
        docs = {"note": {"kind": "conditional_recurring_nursing_order", "status": "implemented"}}
        receipt = fact("receipt", "Conditional dressing order: The physician authorised community nurses to reassess care.")
        self.assertEqual(source_role(receipt, docs)["record_role"], "implementation_receipt")
        patient = fact("protection", "Keep the dressing in place unless the nurse authorises removal.")
        self.assertEqual(source_role(patient, docs)["responsible_party"], "patient")
        permission = fact("permission", "The physician authorised community nurses to reassess dressing frequency.")
        self.assertEqual(source_role(permission)["responsible_party"], "care_team")
        known_staff = fact("staff", "Keep a sterile field.", responsible_party="care_team")
        self.assertEqual(source_role(known_staff, docs)["responsible_party"], "care_team")

    def test_arrangements_sort_in_finnish_civil_day_without_inventing_midnight(self):
        values = [{"scheduled_start": "2025-11-13T23:30:00Z"},
                  {"scheduled_start": "2025-11-14"},
                  {"scheduled_start": "2025-11-14T01:00:00+02:00"}]
        original = deepcopy(values)
        result = sorted(values, key=arrangement_key)
        self.assertEqual(result, [values[2], values[0], values[1]])
        self.assertEqual(values, original)

    def test_staff_record_is_not_an_unknown_patient_instruction(self):
        f = fact("staff", "Community nurses may reduce care when the criteria are met.")
        a = {"id": "staff-activity", "facts": [f]}
        item = {"activity_id": a["id"], "track_id": "care", "fact_ids": ["staff"], "source_keys": ["note"]}
        self.assertEqual(information_groups([item], {a["id"]: a}), [])

    def test_staff_facts_leave_legacy_information_but_mixed_patient_fact_remains(self):
        patient = fact("protection", "Keep your dressing dry.")
        staff = fact("receipt", "The nurse implemented the care plan.")
        a = {"id": "mixed", "facts": [patient, staff], "record_roles": {
            "protection": {"responsible_party": "patient"}, "receipt": {"responsible_party": "care_team"}}}
        item = {"activity_id": "mixed", "fact_ids": ["protection", "receipt"]}
        result = patient_information_item(item, {"mixed": a})
        self.assertEqual(result["fact_ids"], ["protection"])
        self.assertNotIn(staff["text"], str(result))
        self.assertIsNone(patient_information_item({"activity_id": "mixed", "fact_ids": ["receipt"]}, {"mixed": a}))

    def test_date_in_a_care_note_is_context_without_merging_a_booking(self):
        f = fact("note-date", "The 14 November review remained booked.", fact_type="appointment")
        a = {"id": "note-date", "planned_start": "2025-11-14", "facts": [f]}
        docs = {"note": {"documentType": "Community nursing handover summary"}}
        basis = care_note_schedule(a, docs)
        self.assertEqual(basis["fact_ids"], ["note-date"])
        self.assertIsNone(care_note_schedule(dict(a, planned_start="2025-11-14T09:00:00+02:00"), docs))
        self.assertIsNone(care_note_schedule(dict(a, facts=[dict(f, explicit_id="real-booking")]), docs))
        self.assertIsNone(care_note_schedule(a, {"note": {"documentType": "Appointment confirmation"}}))
        self.assertIsNone(care_note_schedule(a, {"note": {"kind": "appointment", "documentType": "Clinical appointment record"}}))

    def test_gap_cannot_borrow_current_eligibility_from_a_different_fact(self):
        f = fact("medicine", "Use symptom relief as discussed.")
        a = {"id": "medicine-activity", "facts": [f]}
        item = {"activity_id": a["id"], "track_id": "care", "fact_ids": ["medicine"],
                "source_keys": ["note"], "needs_medication_confirmation": True}
        self.assertEqual(current_gaps([item], [], {a["id"]: a}, {"rest-and-fluids"}), [])
        gap = current_gaps([item], [], {a["id"]: a}, {"medicine"})[0]
        self.assertEqual(gap["missing_fields"], ["medicine_name", "dose"])
        self.assertIn("medicine name or dose", gap["patient_text"])

    def test_uncertain_medicine_gap_is_visible_without_becoming_current(self):
        f = fact("medicine", "Use symptom-relief medicine as discussed. No specific product or dose is recorded.",
                 activity_type="medication", patient_action=True, status="active",
                 instruction_scope={"kind": "unknown", "text": "Use symptom-relief medicine as discussed."})
        rest = fact("rest", "Rest and drink fluids.")
        a = {"id": "care", "facts": [f, rest], "instruction_applicability": {
            "medicine": {"state": "unknown", "reason": "recorded_scope_uncertain"},
            "rest": {"state": "current"}}}
        item = {"activity_id": "care", "fact_ids": ["medicine"], "source_keys": ["note"],
                "needs_medication_confirmation": True}
        self.assertEqual(current_gaps([item], [], {"care": a}, {"rest"}), [])
        gap = unresolved_medication_gaps([item], {"care": a})[0]
        self.assertEqual(gap["fact_ids"], ["medicine"])
        self.assertEqual(gap["missing_fields"], ["medicine_name", "dose"])
        self.assertEqual(gap["scope"], "unknown")
        self.assertFalse(gap["patient_action"])
        self.assertIn("unclear when these instructions apply", gap["patient_text"])
        self.assertEqual(f["instruction_scope"]["kind"], "unknown")

    def test_uncertain_gap_needs_its_own_explicit_missing_detail_and_unknown_scope(self):
        f = fact("medicine", "Use medicine as discussed.", status="active", instruction_scope={"kind": "unknown"})
        item = {"activity_id": "care", "fact_ids": ["medicine"]}
        a = {"id": "care", "facts": [f], "instruction_applicability": {"medicine": {"state": "unknown"}}}
        self.assertEqual(unresolved_medication_gaps([item], {"care": a}), [])
        f["text"] = "The dose is not recorded."
        f["evidence_quotes"] = [f["text"]]
        f["details"] = [{"name": "medication", "value": "Recorded medicine"}]
        gap = unresolved_medication_gaps([item], {"care": a})[0]
        self.assertEqual(gap["missing_fields"], ["dose"])
        self.assertNotIn("medicine name", gap["patient_text"])
        a["instruction_applicability"]["medicine"]["state"] = "current"
        self.assertEqual(unresolved_medication_gaps([item], {"care": a}), [])

    def test_recap_needs_explicit_source_statement_and_one_same_encounter_physician(self):
        recap = fact("recap", "Rest as discussed with the clinician.", source_key="message",
                     author_role="Registered nurse", authored_at="2026-02-04T12:30:00+02:00",
                     evidence_quotes=["rest, fluids, and symptom relief as discussed with the clinician."])
        prior = fact("original", "Rest and drink fluids.")
        docs = {"message": {"content": "The message summarizes the physician's plan: rest, fluids, and symptom relief as discussed with the clinician."}}
        self.assertEqual(explicit_plan_parent([recap], [prior], docs), (("hospital", "patient", "note"), "r1"))
        self.assertIsNone(explicit_plan_parent([recap], [prior], {"message": {"content": "Rest, fluids, and symptom relief as discussed."}}))
        other = fact("other-plan", "Keep warm.", source_identity=["hospital", "patient", "other-note"])
        self.assertIsNone(explicit_plan_parent([recap], [prior, other], docs))
        self.assertIsNone(explicit_plan_parent([recap], [dict(prior, encounter_id="another-visit")], docs))


if __name__ == "__main__":
    unittest.main()
