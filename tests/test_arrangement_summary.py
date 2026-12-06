"""同一安排的混合摘要不能冒充一条当前任务，也不能泛称整段未知。"""
from copy import deepcopy
import unittest

from pathway_generator.instruction_applicability import (
    annotate_applicability, fact_is_current_patient_task, fact_is_conditional_patient_task,
    uncertain_patient_item,
)
from pathway_generator.presentation import patient_display, _journey_fact_status_label


NOW = "2026-03-05T09:15:00+02:00"
AUTHORED = "2026-03-05T09:00:00+02:00"
CONTEXT = "Booking note: The clinic added the patient to the October 2026 review list."
CONTACT = "The clinic will contact her by 20 September to agree the booking"
CONDITION = "if she has not heard by then, she is to request a nurse callback."
UNSET = "A day and time have not yet been agreed."
TEXT = f"{CONTEXT} {CONTACT}; {CONDITION} {UNSET}"


def fixture():
    common = {"source_identity": ["clinic", "person", "booking"], "source_revision": "v1",
              "source_key": "booking-source", "explicit_id": "review-1", "activity_type": "contact",
              "clinical_time": AUTHORED, "authored_at": AUTHORED, "received_at": NOW,
              "is_historical": False, "is_negated": False, "status": "planned"}
    booking = {**deepcopy(common), "fact_id": "booking", "fact_type": "appointment", "text": TEXT,
               "evidence_quotes": [TEXT], "scheduled_start": "2026-10", "patient_action": True,
               "scope_transition": {"kind": "stage_reached", "reference_id": "review-1",
                                    "text": CONTEXT, "evidence_quotes": [CONTEXT]}}
    summary = {**deepcopy(common), "fact_id": "summary", "fact_type": "instruction", "text": TEXT,
               "evidence_quotes": [TEXT], "patient_action": True,
               "instruction_scope": {"kind": "unknown", "text": TEXT, "evidence_quotes": [TEXT]}}
    atomic = {**deepcopy(common), "source_key": "note", "source_identity": ["clinic", "person", "note"],
              "explicit_id": None}
    contact = {**deepcopy(atomic), "fact_id": "contact", "fact_type": "work_plan", "text": CONTACT,
               "evidence_quotes": [CONTACT], "patient_action": False, "responsible_party": "care_team",
               "responsibility_text": CONTACT, "instruction_scope": {
                   "kind": "time_window", "ends_at": "2026-09-20", "text": CONTACT, "evidence_quotes": [CONTACT]}}
    conditional = {**deepcopy(atomic), "fact_id": "callback", "fact_type": "instruction", "text": CONDITION,
                   "evidence_quotes": [f"{CONTACT}; {CONDITION}"], "patient_action": True, "status": "conditional",
                   # 2026-11-19 起，条件本身不能证明说明现在适用；这条回拨是经复核确认的独立条件。
                   "instruction_scope": {"kind": "condition", "condition": "if she has not heard by then",
                                         "text": CONDITION, "evidence_quotes": [CONDITION],
                                         "context_basis": "standalone_condition",
                                         "context_evidence": [f"{CONTACT}; {CONDITION}"]}}
    future = {**deepcopy(atomic), "fact_id": "future", "fact_type": "work_plan", "text": UNSET,
              "evidence_quotes": [UNSET], "patient_action": False,
              "instruction_scope": {"kind": "time_window", "starts_at": "2026-10", "text": UNSET,
                                    "evidence_quotes": [UNSET]}}
    activity = {"id": "review", "title": "Nurse review", "status": "planned", "planned_start": "2026-10",
                "activity_type": "contact", "track_id": "care", "phase": "assessment",
                "clinical_time": AUTHORED, "source_keys": ["booking-source", "note"],
                "facts": [booking, summary, contact, conditional, future]}
    source = {"key": "booking-source", "source_identity": common["source_identity"], "source_revision": "v1",
              "authored_at": AUTHORED, "recordType": "HospitalArrangement", "kind": "recall_plan",
              "arrangementId": "review-1", "status": "proposed", "scheduledStart": "2026-10",
              "content": TEXT, "preparation": TEXT, "operation": "create",
              "links": [{"relation": "corroborates-same-arrangement", "recordKey": "note"}]}
    note = {"key": "note", "source_identity": atomic["source_identity"], "source_revision": "v1",
            "authored_at": AUTHORED, "content": TEXT, "operation": "create"}
    return activity, {"booking-source": source, "note": note}


class ArrangementSummaryTests(unittest.TestCase):
    def test_complete_source_bound_parts_keep_their_own_states_and_original_facts(self):
        activity, documents = fixture()
        original = deepcopy(activity["facts"])
        annotate_applicability([activity], NOW, documents)
        summary = activity["recorded_arrangement_summaries"]["summary"]
        self.assertEqual(summary["exact_quote"], TEXT)
        self.assertEqual({part["fact_id"]: part["state"] for part in summary["parts"]},
                         {"booking": "recorded", "contact": "current", "callback": "conditional", "future": "upcoming"})
        value = activity["instruction_applicability"]["summary"]
        self.assertEqual(value["state"], "unknown")
        self.assertFalse(fact_is_current_patient_task(activity["facts"][1], value))
        self.assertFalse(fact_is_conditional_patient_task(activity["facts"][1], value))
        item = {"activity_id": "review", "fact_ids": ["summary"]}
        self.assertIsNone(uncertain_patient_item(item, [activity]))
        self.assertEqual(patient_display(activity, [activity])["preparation"], [])
        self.assertEqual(_journey_fact_status_label(activity, activity["facts"][1]), "Recorded arrangement summary")
        self.assertEqual(activity["facts"], original)
        expected = deepcopy(activity["recorded_arrangement_summaries"])
        annotate_applicability([activity], NOW, documents)
        self.assertEqual(activity["recorded_arrangement_summaries"], expected)

    def test_incomplete_or_unrelated_evidence_keeps_the_unknown_instruction_visible(self):
        variants = ["missing-context", "missing-contact", "missing-condition", "missing-unset", "unlinked",
                    "wrong-link", "wrong-patient", "wrong-version", "future-fact", "withdrawn-source",
                    "negated-fact", "second-appointment", "wrong-reference", "wrong-explicit-id", "conditional-broad-quote"]
        for variant in variants:
            with self.subTest(variant=variant):
                activity, documents = fixture()
                if variant == "missing-context":
                    activity["facts"][0].pop("scope_transition")
                elif variant.startswith("missing-"):
                    identifier = {"missing-contact": "contact", "missing-condition": "callback", "missing-unset": "future"}[variant]
                    activity["facts"] = [f for f in activity["facts"] if f["fact_id"] != identifier]
                elif variant == "unlinked":
                    documents["booking-source"]["links"] = []
                elif variant == "wrong-link":
                    documents["booking-source"]["links"][0]["relation"] = "same-date"
                elif variant == "wrong-patient":
                    activity["facts"][3]["source_identity"][1] = "another-person"
                elif variant == "wrong-version":
                    activity["facts"][3]["source_revision"] = "older"
                elif variant == "future-fact":
                    activity["facts"][3]["received_at"] = "2026-03-06T09:00:00+02:00"
                elif variant == "withdrawn-source":
                    documents["note"]["operation"] = "retract"
                elif variant == "negated-fact":
                    activity["facts"][3]["is_negated"] = True
                elif variant == "second-appointment":
                    activity["facts"].append({**deepcopy(activity["facts"][0]), "fact_id": "other-booking"})
                elif variant == "wrong-reference":
                    activity["facts"][3]["instruction_scope"]["reference_id"] = "another-review"
                elif variant == "wrong-explicit-id":
                    activity["facts"][3]["explicit_id"] = "another-review"
                else:
                    activity["facts"][3]["instruction_scope"].update(text=TEXT, evidence_quotes=[TEXT])
                annotate_applicability([activity], NOW, documents)
                self.assertNotIn("summary", activity.get("recorded_arrangement_summaries", {}))
                self.assertFalse(fact_is_current_patient_task(activity["facts"][1], activity["instruction_applicability"]["summary"]))
                self.assertIsNotNone(uncertain_patient_item({"activity_id": "review", "fact_ids": ["summary"]}, [activity]))

    def test_a_whole_paragraph_quote_cannot_replace_missing_atomic_evidence(self):
        activity, documents = fixture()
        activity["facts"] = activity["facts"][:3]
        activity["facts"][2]["evidence_quotes"] = [TEXT]
        activity["facts"][2]["instruction_scope"].update(text=TEXT, evidence_quotes=[TEXT])
        annotate_applicability([activity], NOW, documents)
        self.assertNotIn("summary", activity.get("recorded_arrangement_summaries", {}))

    def test_a_passed_contact_deadline_does_not_prove_a_completed_call(self):
        activity, documents = fixture()
        annotate_applicability([activity], "2026-09-21T10:00:00+03:00", documents)
        summary = activity["recorded_arrangement_summaries"]["summary"]
        self.assertEqual({part["fact_id"]: part["state"] for part in summary["parts"]}["contact"], "ended")
        self.assertEqual(activity["facts"][2]["status"], "planned")
        self.assertEqual(activity["instruction_applicability"]["callback"]["state"], "conditional")

    def test_cancellation_cannot_keep_the_mixed_summary_as_an_active_plan(self):
        activity, documents = fixture()
        annotate_applicability([activity], NOW, documents)
        activity["facts"][0]["status"] = "cancelled"
        documents["booking-source"]["status"] = "cancelled"
        annotate_applicability([activity], NOW, documents)
        self.assertNotIn("summary", activity.get("recorded_arrangement_summaries", {}))


if __name__ == "__main__":
    unittest.main()
