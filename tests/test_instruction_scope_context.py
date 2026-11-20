"""所属背景与触发条件分开核对，未知条件不可借原状态复活。"""
from copy import deepcopy
import unittest

from pathway_generator.instruction_applicability import (
    annotate_applicability, conditional_patient_item, current_patient_item,
    fact_is_conditional_patient_task, fact_is_current_patient_task,
    uncertain_patient_item,
)
from test_instruction_applicability import (
    AS_OF, LATER, WHEN, activity, applicability, ending, fact_row,
    project, scope, source, transition,
)


def conditional(identifier="conditional", *, kind="condition", reference=None,
                basis=None, condition="while fasting", **changes):
    text = "Use the recorded plan only while fasting."
    context = scope(kind, text, condition=condition, reference_id=reference)
    if kind == "event":
        context["stage"] = "infusion observation"
    if basis is not None:
        context.update(context_basis=basis, context_evidence=[text])
    return fact_row(identifier, text=text, status="conditional", instruction_scope=context, **changes)


class InstructionScopeContextTests(unittest.TestCase):
    def test_old_condition_without_parent_review_is_readable_but_not_an_action(self):
        fact = conditional()
        rows = [activity(facts=[fact])]
        original = deepcopy(fact)
        annotate_applicability(rows, AS_OF)
        state = applicability(rows, "conditional")
        self.assertEqual(state["state"], "unknown")
        self.assertFalse(fact_is_current_patient_task(fact, state))
        self.assertFalse(fact_is_conditional_patient_task(fact, state))
        item = {"activity_id": rows[0]["id"], "fact_ids": [fact["fact_id"]]}
        self.assertIsNone(conditional_patient_item(item, rows))
        self.assertIsNone(current_patient_item(item, rows))
        kept = uncertain_patient_item(item, rows)
        self.assertEqual(kept["instruction_lines"], [fact["text"]])
        self.assertEqual(kept["applicability"]["state"], "unknown")
        self.assertEqual(fact, original)

    def test_unknown_scope_cannot_be_authorized_by_conditional_status(self):
        fact = conditional(kind="unknown")
        rows = [activity(facts=[fact])]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows, fact["fact_id"])["state"], "unknown")

    def test_condition_does_not_authorize_an_unmatched_event(self):
        fact = conditional(kind="event", reference="unrelated-event", basis="bounded")
        rows = [activity(facts=[fact])]
        annotate_applicability(rows, AS_OF)
        state = applicability(rows, fact["fact_id"])
        self.assertEqual(state["state"], "unknown")
        self.assertFalse(fact_is_conditional_patient_task(fact, state))

    def test_bounded_condition_is_current_only_inside_its_own_context(self):
        fact = conditional(kind="encounter", reference="encounter-1", basis="bounded")
        closing = ending(scope_transition=transition(scope_kind="encounter", reference_id="encounter-1", stage=None))
        rows = [activity(facts=[fact]), activity("closing", [closing])]
        annotate_applicability(rows, WHEN)
        before = applicability(rows, fact["fact_id"])
        self.assertEqual((before["context_state"], before["state"]), ("current", "conditional"))
        self.assertFalse(fact_is_current_patient_task(fact, before))
        annotate_applicability(rows, AS_OF)
        after = applicability(rows, fact["fact_id"])
        self.assertEqual((after["context_state"], after["state"]), ("ended", "ended"))
        self.assertEqual(fact["status"], "conditional")

    def test_another_event_in_the_same_stay_does_not_end_this_event(self):
        fact = conditional(kind="event", reference="observation-1", basis="bounded", explicit_id="observation-1")
        second = conditional("other", kind="event", reference="observation-2", basis="bounded", explicit_id="observation-2")
        started = ending("started", scope_transition=transition("stage_reached", reference_id="observation-2"))
        rows = [activity(facts=[fact, second]), activity("started", [started]), activity("closing", [ending()])]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows, "conditional")["state"], "ended")
        self.assertEqual(applicability(rows, "other")["state"], "conditional")

    def test_shared_stay_and_stage_cannot_end_two_unidentified_operations(self):
        first = conditional("first", kind="event", reference="encounter-1", basis="bounded")
        second = conditional("second", kind="event", reference="encounter-1", basis="bounded")
        closing = ending(scope_transition=transition(reference_id="encounter-1"))
        rows = [activity(facts=[first, second]), activity("closing", [closing])]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows, "first")["state"], "unknown")
        self.assertEqual(applicability(rows, "second")["state"], "unknown")
        self.assertNotEqual(applicability(rows, "first")["reason"], "recorded_context_ended")

    def test_reviewed_event_id_and_patient_action_do_not_prove_its_current_stage(self):
        fact = conditional(kind="event", reference="observation-1", basis="bounded", explicit_id="observation-1")
        rows = [activity(facts=[fact])]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows, "conditional")["state"], "unknown")
        self.assertFalse(fact_is_conditional_patient_task(fact, applicability(rows, "conditional")))
        rows.append(activity("started", [ending("started", scope_transition=transition("stage_reached"))]))
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows, "conditional")["state"], "conditional")

    def test_reviewed_start_only_window_cannot_become_a_permanent_current_instruction(self):
        fact = conditional(kind="time_window", basis="bounded")
        fact["instruction_scope"].update(starts_at=WHEN)
        rows = [activity(facts=[fact])]
        annotate_applicability(rows, AS_OF)
        state = applicability(rows, "conditional")
        self.assertEqual(state["state"], "unknown")
        self.assertEqual(state["reason"], "bounded_window_end_not_established")
        self.assertFalse(fact_is_conditional_patient_task(fact, state))

    def test_reviewed_independent_condition_survives_an_unrelated_discharge(self):
        fact = conditional(basis="standalone_condition", condition="if severe breathing difficulty occurs")
        fact["text"] = "Call 112 if severe breathing difficulty occurs."
        fact["instruction_scope"].update(text=fact["text"], context_evidence=[fact["text"]], evidence_quotes=[fact["text"]])
        closing = ending(scope_transition=transition(scope_kind="encounter", reference_id="encounter-1", stage=None))
        rows = [activity(facts=[fact]), activity("closing", [closing])]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows, fact["fact_id"])["state"], "conditional")
        self.assertTrue(fact_is_conditional_patient_task(fact, applicability(rows, fact["fact_id"])))

    def test_explicitly_unresolved_background_does_not_become_a_pending_task(self):
        fact = conditional(kind="event", reference="encounter-1", basis="unresolved")
        rows = [activity(facts=[fact])]
        annotate_applicability(rows, AS_OF)
        self.assertEqual(applicability(rows, fact["fact_id"])["state"], "unknown")

    def test_future_window_keeps_condition_without_authorizing_use_now(self):
        fact = conditional(kind="time_window", basis="bounded")
        fact["instruction_scope"].update(starts_at=LATER, ends_at=AS_OF)
        rows = [activity(facts=[fact])]
        annotate_applicability(rows, WHEN)
        self.assertEqual(applicability(rows, fact["fact_id"])["state"], "upcoming")
        self.assertFalse(fact_is_conditional_patient_task(fact, applicability(rows, fact["fact_id"])))

    def test_mixed_activity_cannot_lend_reviewed_context_to_unknown_instruction(self):
        uncertain = conditional("unknown")
        reviewed = conditional("reviewed", basis="standalone_condition")
        rows = [activity(facts=[uncertain, reviewed])]
        annotate_applicability(rows, AS_OF)
        item = {"activity_id": rows[0]["id"], "fact_ids": ["unknown", "reviewed"]}
        kept = conditional_patient_item(item, rows)
        self.assertEqual(kept["fact_ids"], ["reviewed"])
        check = uncertain_patient_item(item, rows)
        self.assertEqual(check["fact_ids"], ["unknown"])

    def test_complete_projection_keeps_unreviewed_condition_in_information(self):
        fact = conditional()
        record = source(text=fact["text"])
        view = project([fact], [record])
        summary = view["patient_summary"]
        self.assertEqual(summary["sections"]["conditional"], [])
        self.assertEqual(summary["today"], [])
        self.assertIsNone(summary["primary_next_action"])
        self.assertEqual(view["next_actions"], [])
        kept = next(item for item in summary["sections"]["information"] if "conditional" in item["fact_ids"])
        self.assertEqual(kept["instruction_lines"], [fact["text"]])


if __name__ == "__main__":
    unittest.main()
