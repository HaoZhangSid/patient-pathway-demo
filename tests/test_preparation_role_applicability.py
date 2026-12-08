"""已核对的逐句责任不能被旧的整份护士文档推断覆盖。"""
from copy import deepcopy
import unittest

from pathway_generator.cases import load_cases
from pathway_generator.extraction import structured_extraction
from pathway_generator.fact_identity import bind_source_facts
from pathway_generator.models import InstructionScope
from pathway_generator.instruction_applicability import (
    annotate_applicability, fact_is_conditional_patient_task, fact_is_current_patient_task,
    patient_information_item,
)
from pathway_generator.appointment_preparation import _reviewed_arrangement_parents
from pathway_generator.patient_organization import source_role


class PreparationRoleApplicabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = next(case.records["arr-t1d-daily-initial-original"]
                          for case in load_cases().values()
                          if "arr-t1d-daily-initial-original" in case.records)

    def clause(self, *, text="Do not soak the wound.", party="patient", use="action", source=None, **changes):
        source = source or self.source
        extraction = structured_extraction(source)
        original = next(fact for fact in extraction.facts if fact.fact_type == "instruction")
        clause = original.model_copy(deep=True, update={
            "text": text, "evidence_quotes": [text], "responsible_party": party,
            "responsibility_text": text if party != "unknown" else None,
            "patient_use": use, "patient_action": use == "action" and party == "patient",
            **changes,
        })
        extraction.facts = [clause]
        return bind_source_facts(extraction, source, source.authoredAt)[0].model_dump(mode="json")

    def documents(self, source=None):
        source = source or self.source
        return {source.key: {**deepcopy(source.sourcePayload),
            "source_identity": list(source.identity.token()), "source_revision": source.revisionId,
            "authored_at": source.authoredAt, "operation": source.operation}}

    def annotate(self, fact, source=None):
        source = source or self.source
        activity = {"id": "care-record", "facts": [fact]}
        annotate_applicability([activity], source.authoredAt, self.documents(source))
        return activity, activity["instruction_applicability"][fact["fact_id"]]

    def reviewed_activity(self, source=None, text="Do not soak the wound.", **scope_changes):
        source = source or self.source
        extraction = structured_extraction(source)
        parent = bind_source_facts(extraction, source, source.authoredAt)[0].model_dump(mode="json")
        instruction = self.clause(text=text, source=source)
        instruction["instruction_scope"] = InstructionScope(
            kind="event", reference_id=source.sourcePayload["arrangementId"], text=text,
            evidence_quotes=[text, source.sourcePayload["arrangementId"],
                             source.sourcePayload["preparation"]],
            context_basis="bounded", context_evidence=[source.sourcePayload["content"],
                source.sourcePayload["preparation"], source.sourcePayload["arrangementId"]],
            **scope_changes,
        ).model_dump(mode="json")
        return {"id": "reviewed-care", "facts": [parent, instruction]}, instruction

    def apply_reviewed(self, activity, instruction, *, source=None, as_of=None, documents=None):
        source = source or self.source
        annotate_applicability([activity], as_of or source.authoredAt,
                               self.documents(source) if documents is None else documents)
        return activity["instruction_applicability"][instruction["fact_id"]]

    def test_actual_nursing_order_keeps_patient_restriction_as_patient_action(self):
        fact = self.clause()
        activity, applicability = self.annotate(fact)
        role = activity["record_roles"][fact["fact_id"]]
        self.assertEqual(role["responsible_party"], "patient")
        self.assertEqual(role["basis"], "reviewed_preparation_clause")
        self.assertTrue(fact_is_current_patient_task(fact, applicability))
        item = {"activity_id": activity["id"], "fact_ids": [fact["fact_id"]]}
        self.assertIsNotNone(patient_information_item(item, {activity["id"]: activity}))

    def test_actual_nurse_work_does_not_become_patient_action(self):
        quote = "the wound-care service is to change the dressing daily"
        self.assertIn(quote, self.source.sourcePayload["preparation"])
        fact = self.clause(text=quote, party="care_team", use="detail")
        activity, applicability = self.annotate(fact)
        self.assertEqual(applicability["responsible_party"], "care_team")
        self.assertFalse(fact_is_current_patient_task(fact, applicability))
        item = {"activity_id": activity["id"], "fact_ids": [fact["fact_id"]]}
        self.assertIsNone(patient_information_item(item, {activity["id"]: activity}))

    def test_conditional_patient_action_keeps_condition_and_is_not_current_task(self):
        source = next(case.records["arr-flu-follow-up-original"]
                      for case in load_cases().values() if "arr-flu-follow-up-original" in case.records)
        text = "If no call arrives by 11:00, request a health-centre nurse callback through this care record."
        self.assertIn(text, source.sourcePayload["preparation"])
        fact = self.clause(text=text, source=source)
        # 本测试检查明确保存的条件不会因责任分类被升级成当前必做；
        # 提取阶段如何保存此条件由分段及语义核对专项另外验证。
        fact["instruction_scope"]["condition"] = "If no call arrives by 11:00"
        activity, applicability = self.annotate(fact, source)
        self.assertEqual(applicability["state"], "conditional")
        self.assertEqual(applicability["responsible_party"], "patient")
        self.assertFalse(fact_is_current_patient_task(fact, applicability))
        self.assertTrue(fact_is_conditional_patient_task(fact, applicability))

    def test_explicit_detail_and_source_only_do_not_gain_nursing_responsibility(self):
        for use in ("detail", "source_only"):
            for party in ("patient", "caregiver", "unknown"):
                with self.subTest(use=use, party=party):
                    fact = self.clause(party=party, use=use)
                    _, applicability = self.annotate(fact)
                    self.assertEqual(applicability["responsible_party"], party)
                    self.assertFalse(fact_is_current_patient_task(fact, applicability))
                    self.assertFalse(fact_is_conditional_patient_task(fact, applicability))

    def test_waiting_preserves_team_responsibility_and_is_not_patient_action(self):
        fact = self.clause(text="Wait for the nurse to call.", party="care_team", use="waiting")
        _, applicability = self.annotate(fact)
        self.assertEqual(applicability["responsible_party"], "care_team")
        self.assertFalse(fact_is_current_patient_task(fact, applicability))

    def test_implementation_receipt_keeps_staff_role_after_review(self):
        fact = self.clause(party="care_team", use="detail")
        docs = self.documents()
        docs[self.source.key]["status"] = "implemented"
        self.assertEqual(source_role(fact, docs)["record_role"], "implementation_receipt")

    def test_ended_explicit_instruction_does_not_reactivate(self):
        fact = self.clause(is_historical=True, use="source_only")
        _, applicability = self.annotate(fact)
        self.assertEqual(applicability["state"], "ended")
        self.assertFalse(fact_is_current_patient_task(fact, applicability))

    def test_missing_or_null_patient_use_keeps_legacy_role_inference(self):
        for omit in (False, True):
            with self.subTest(omit=omit):
                fact = self.clause(use=None)
                if omit:
                    fact.pop("patient_use")
                    fact.pop("judgment_review", None)
                role = source_role(fact, self.documents())
                self.assertEqual(role["responsible_party"], "care_team")
                self.assertEqual(role["basis"], "structured_nursing_order")

    def test_invalid_explicit_pair_is_not_accepted_as_reviewed(self):
        for party, use in (("care_team", "action"), ("patient", "waiting"), ("patient", "invalid")):
            with self.subTest(party=party, use=use):
                fact = self.clause()
                fact.update(responsible_party=party, patient_use=use)
                self.assertNotEqual(source_role(fact, self.documents())["basis"],
                                    "reviewed_preparation_clause")

    def test_reviewed_order_parent_establishes_current_patient_restriction(self):
        activity, instruction = self.reviewed_activity()
        applicability = self.apply_reviewed(activity, instruction)
        self.assertEqual(applicability["state"], "current")
        self.assertEqual(applicability["arrangement_id"], self.source.sourcePayload["arrangementId"])
        self.assertTrue(fact_is_current_patient_task(instruction, applicability))

    def test_reviewed_call_parent_establishes_condition_without_early_callback(self):
        source = next(case.records["arr-flu-follow-up-original"]
                      for case in load_cases().values() if "arr-flu-follow-up-original" in case.records)
        text = "If no call arrives by 11:00, request a health-centre nurse callback through this care record."
        activity, instruction = self.reviewed_activity(source, text, condition="If no call arrives by 11:00")
        applicability = self.apply_reviewed(activity, instruction, source=source)
        self.assertEqual(applicability["state"], "conditional")
        self.assertFalse(fact_is_current_patient_task(instruction, applicability))
        self.assertTrue(fact_is_conditional_patient_task(instruction, applicability))
        self.assertIn("The nurse follow-up call was booked for 10 February between 10:00 and 11:00", "\n".join(
            instruction["instruction_scope"]["context_evidence"]))

    def test_reviewed_scope_needs_exact_parent_version_identity_and_evidence(self):
        for mutation in ("revision", "identity", "parent", "context", "status", "primary_type", "ambiguous"):
            with self.subTest(mutation=mutation):
                activity, instruction = self.reviewed_activity()
                documents = self.documents()
                if mutation == "revision":
                    documents[self.source.key]["source_revision"] = "different-version"
                elif mutation == "identity":
                    documents[self.source.key]["source_identity"][1] = "another-patient"
                elif mutation == "parent":
                    instruction["instruction_scope"]["reference_id"] = "another-arrangement"
                elif mutation == "context":
                    instruction["instruction_scope"]["context_evidence"] = [instruction["text"]]
                elif mutation == "status":
                    documents[self.source.key]["status"] = "cancelled"
                elif mutation == "primary_type":
                    activity["facts"][0]["fact_type"] = "appointment"
                else:
                    duplicate = deepcopy(activity["facts"][0])
                    duplicate["fact_id"] += "-ambiguous"
                    activity["facts"].append(duplicate)
                applicability = self.apply_reviewed(activity, instruction, documents=documents)
                self.assertEqual(applicability["state"], "unknown")
                self.assertFalse(fact_is_current_patient_task(instruction, applicability))

    def test_recorded_end_condition_does_not_prevent_current_order_in_its_period(self):
        end_condition = "Until the 10 October wound-clinic review"
        self.assertIn(end_condition, self.source.sourcePayload["preparation"])
        activity, instruction = self.reviewed_activity(end_condition=end_condition)
        applicability = self.apply_reviewed(activity, instruction)
        self.assertEqual(applicability["state"], "current")
        self.assertEqual(instruction["instruction_scope"]["end_condition"], end_condition)
        self.assertTrue(fact_is_current_patient_task(instruction, applicability))

    def test_unverified_reviewed_appointment_does_not_fall_back_to_legacy_binding(self):
        source = next(case.records["arr-flu-physician-original"]
                      for case in load_cases().values() if "arr-flu-physician-original" in case.records)
        text = "The nurse asked the patient to bring identification and a list of medicines"
        activity, instruction = self.reviewed_activity(source, text)
        instruction["instruction_scope"]["context_evidence"] = [text, source.sourcePayload["arrangementId"]]
        applicability = self.apply_reviewed(activity, instruction, source=source)
        self.assertEqual(applicability["state"], "unknown")
        self.assertFalse(fact_is_current_patient_task(instruction, applicability))

    def test_future_start_and_recorded_end_keep_their_states(self):
        for changes, expected in (({"starts_at": "2025-10-09T08:00:00+03:00"}, "upcoming"),
                                  ({"ends_at": "2025-10-07T08:00:00+03:00"}, "ended")):
            with self.subTest(expected=expected):
                activity, instruction = self.reviewed_activity(**changes)
                applicability = self.apply_reviewed(activity, instruction)
                self.assertEqual(applicability["state"], expected)
                self.assertFalse(fact_is_current_patient_task(instruction, applicability))

    def test_parent_booking_does_not_prove_required_prior_stage(self):
        source = next(case.records["arr-flu-sample-original"]
                      for case in load_cases().values() if "arr-flu-sample-original" in case.records)
        text = "The physician directed the patient to the same building ground-floor sampling reception after the assessment"
        activity, instruction = self.reviewed_activity(source, text, stage="after the assessment")
        applicability = self.apply_reviewed(activity, instruction, source=source)
        self.assertEqual(applicability["state"], "unknown")
        self.assertFalse(fact_is_current_patient_task(instruction, applicability))

    def test_elapsed_parent_slot_without_completion_keeps_unknown_not_done(self):
        activity, instruction = self.reviewed_activity()
        applicability = self.apply_reviewed(activity, instruction, as_of="2025-10-11T08:00:00+03:00")
        self.assertEqual(applicability["state"], "unknown")
        self.assertEqual(applicability["reason"], "arrangement_completion_unconfirmed")
        self.assertFalse(fact_is_current_patient_task(instruction, applicability))

    def test_missed_call_condition_remains_available_after_the_expected_window(self):
        source = next(case.records["arr-flu-follow-up-original"]
                      for case in load_cases().values() if "arr-flu-follow-up-original" in case.records)
        text = "If no call arrives by 11:00, request a health-centre nurse callback through this care record."
        activity, instruction = self.reviewed_activity(source, text, condition="If no call arrives by 11:00")
        applicability = self.apply_reviewed(activity, instruction, source=source,
                                            as_of="2026-02-10T11:01:00+02:00")
        self.assertEqual(applicability["state"], "conditional")
        self.assertTrue(fact_is_conditional_patient_task(instruction, applicability))
        self.assertFalse(fact_is_current_patient_task(instruction, applicability))

    def test_completed_parent_ends_reviewed_preparation(self):
        source = next(case.records["arr-flu-follow-up-fulfilled"]
                      for case in load_cases().values() if "arr-flu-follow-up-fulfilled" in case.records)
        text = "If no call arrives by 11:00, request a health-centre nurse callback through this care record."
        activity, instruction = self.reviewed_activity(source, text, condition="If no call arrives by 11:00")
        # 即使坏旧数据没有保留历史标记，明确完成的准确父安排也不能再开待办。
        instruction["is_historical"] = False
        applicability = self.apply_reviewed(activity, instruction, source=source)
        self.assertEqual(applicability["state"], "ended")
        self.assertFalse(fact_is_current_patient_task(instruction, applicability))
        self.assertFalse(fact_is_conditional_patient_task(instruction, applicability))

    def test_completed_diabetes_booking_parent_matches_normalized_source_evidence(self):
        source = next(case.records["arr-t1d-wound-oct10-fulfilled"]
                      for case in load_cases().values() if "arr-t1d-wound-oct10-fulfilled" in case.records)
        extraction = structured_extraction(source)
        bound = [fact.model_dump(mode="json")
                 for fact in bind_source_facts(extraction, source, source.authoredAt)]
        activity = {"facts": bound}
        parents = _reviewed_arrangement_parents(activity, source.authoredAt, self.documents(source))
        self.assertEqual(len(parents), 1)
        self.assertEqual(parents[0][0]["explicit_id"], source.sourcePayload["arrangementId"])

        changed = deepcopy(activity)
        changed["facts"][0]["text"] += " Unrelated text."
        self.assertEqual(_reviewed_arrangement_parents(
            changed, source.authoredAt, self.documents(source)), [])


if __name__ == "__main__":
    unittest.main()
