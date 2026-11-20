"""逐条准备说明的完成证据边界；不代替病例完整性或患者体验验收。"""
from copy import deepcopy
import unittest

from pathway_generator.instruction_applicability import (
    annotate_applicability,
    fact_is_current_patient_task,
)
from pathway_generator.temporal_instructions import temporal_fact_lines
from pathway_generator.models import SourceEnvelope
from pathway_generator.projection import source_document_metadata
from pathway_generator.presentation import _copy_patient_item
from pathway_generator.presentation import _is_waiting_activity
from pathway_generator.arrangement_resolution import confirmed_contact_completion


WHEN = "2026-05-20T08:00:00+03:00"
DONE = "2026-05-20T11:00:00+03:00"
AS_OF = "2026-05-20T12:00:00+03:00"
REMOVE = "Remove the Dexcom G6 sensor and transmitter before entering the MRI room."
EXCLUDE = "The manual insulin pump must be disconnected and kept outside the MRI room."
AFTER = "After MRI the nurse will insert a new Dexcom G6 sensor and start its two-hour warmup."
REMOVED = "The Dexcom G6 sensor and transmitter were removed before entry."
OUTSIDE = "The pump, receiver and phone remained outside the MRI room."
RECONNECTED = "The nurse reconnected and checked the pump at 10:40."
WARMED = "The new sensor's two-hour warmup completed at 11:00."
PLAN = "Prescribed equipment plan: " + REMOVE + " " + EXCLUDE + "\nAftercare: " + AFTER


def row(identifier="remove", *, source_key="original-note", text=REMOVE, **changes):
    value = {
        "fact_id": identifier, "source_key": source_key, "source_revision": "r1",
        "source_identity": ["hospital", "local-patient", source_key],
        "authored_at": WHEN, "clinical_time": WHEN, "received_at": WHEN,
        "encounter_id": "stay-1", "episode_id": "episode-1", "source_links": [],
        "fact_type": "instruction", "activity_type": "care", "activity_name": "Dexcom G6 removal for MRI",
        "care_track": "current-care", "phase": "investigation", "status": "ordered",
        "text": text, "evidence_quotes": [text], "details": [], "explicit_id": None,
        "patient_action": True, "responsible_party": "patient", "is_historical": False, "is_negated": False,
        "instruction_scope": {"kind": "event", "reference_id": None,
                              "stage": "before entering", "text": text, "evidence_quotes": [text]},
        "scope_transition": None,
    }
    value.update(changes)
    return value


def planned_order(**changes):
    value = row("plan", source_key="equipment-order", text=PLAN, fact_type="order",
                activity_name="Equipment management for the scan", patient_action=False,
                responsible_party="care_team", explicit_id="equipment-plan-1", instruction_scope=None,
                source_links=[{"relation": "corroborates-same-arrangement", "recordKey": "original-note"}],
                details=[{"name": "arrangementId", "value": "equipment-plan-1"}])
    value.update(changes)
    if "text" in changes and "evidence_quotes" not in changes:
        value["evidence_quotes"] = [changes["text"]]
    return value


def completed(identifier="removed", text=REMOVED, **changes):
    value = row(identifier, source_key="completion-note", text=text, fact_type="procedure",
                activity_type="procedure", activity_name="Dexcom G6 removal for MRI", status="performed",
                authored_at=DONE, clinical_time=DONE, occurred_at=DONE,
                patient_action=False, responsible_party="care_team", instruction_scope=None,
                source_links=[{"relation": "fulfills-device-plan", "recordKey": "equipment-order"}])
    value.update(changes)
    return value


def activity(fact):
    return {
        "id": "activity-" + fact["fact_id"], "title": fact["activity_name"],
        "track_id": fact["care_track"], "activity_type": fact["activity_type"],
        "phase": fact["phase"], "status": fact["status"], "clinical_time": fact["clinical_time"],
        "source_keys": [fact["source_key"]], "facts": [deepcopy(fact)],
    }


def document(key, content, *, authored=WHEN, **changes):
    value = {
        "key": key, "content": content, "source_revision": "r1",
        "source_identity": ["hospital", "local-patient", key],
        "authored_at": authored, "clinical_time": authored, "operation": "create",
        "encounterId": "stay-1", "conditionEpisodeId": "episode-1", "links": [],
    }
    value.update(changes)
    return value


def documents(completion_text=REMOVED):
    return {
        "original-note": document("original-note", PLAN),
        # 原快照把这些准备保存在正文；preparation是另一阶段的照护。
        "equipment-order": document("equipment-order", PLAN, arrangementId="equipment-plan-1",
            kind="device_management_order", status="ordered", preparation=AFTER,
            links=[{"relation": "corroborates-same-arrangement", "recordKey": "original-note"}]),
        "completion-note": document("completion-note", completion_text, authored=DONE,
            links=[{"relation": "fulfills-device-plan", "recordKey": "equipment-order"}]),
    }


def state(rows, docs, identifier="remove", *, as_of=AS_OF, histories=None):
    activities = [activity(fact) for fact in rows]
    for owner in activities:
        identifier_for_history = owner["facts"][0]["fact_id"]
        if identifier_for_history in (histories or {}):
            owner["history"] = deepcopy(histories[identifier_for_history])
    annotate_applicability(activities, as_of, docs)
    owner = next(a for a in activities if any(f["fact_id"] == identifier for f in a["facts"]))
    return owner["instruction_applicability"][identifier], activities


def after_instruction(**changes):
    value = row("after", text=AFTER, activity_name="Sensor warmup after MRI",
                instruction_scope={"kind": "event", "reference_id": None,
                    "stage": "After MRI", "text": AFTER, "evidence_quotes": [AFTER]})
    value.update(changes)
    return value


def revised_plan_fixture(*, aliases=True, status="completed"):
    authored = "2026-05-20T11:20:00+03:00"
    identity = ["hospital", "local-patient", "equipment-order"]
    current = planned_order(source_key="fulfilled-order", source_revision="r2", source_identity=identity,
                            authored_at=authored, status=status)
    docs = documents()
    docs.pop("equipment-order")
    docs["fulfilled-order"] = document("fulfilled-order", PLAN + "\nCompletion record: " + REMOVED,
        authored=authored, source_identity=identity, source_revision="r2", arrangementId="equipment-plan-1",
        status=status, links=deepcopy(current["source_links"]),
        completionSourceId="completion-note", completionQuote=REMOVED)
    if aliases:
        docs["fulfilled-order"]["record_aliases"] = [{"key": "equipment-order", "source_identity": identity,
            "source_revision": "r1", "arrangementId": "equipment-plan-1"}]
    return [row(), current, completed()], docs


def envelope(key, revision="r1", *, predecessor=None, authored=WHEN,
             record_id="equipment-record", local_patient="local-patient", arrangement="equipment-plan-1"):
    return SourceEnvelope(key=key,
        identity={"systemId": "hospital", "sourcePatientId": local_patient, "recordId": record_id},
        revisionId=revision, predecessorRevisionId=predecessor,
        operation="correct" if predecessor else "create", organizationId="hospital", unitId="ward",
        authorRole="nurse", authoredAt=authored, clinicalTime=authored,
        sourcePayload={"content": PLAN, "arrangementId": arrangement})


class InstructionCompletionTests(unittest.TestCase):
    def assert_not_ended(self, rows, docs, identifier="remove"):
        result, _ = state(rows, docs, identifier)
        self.assertNotEqual(result["state"], "ended")

    def test_ended_instruction_copy_is_preserved_only_in_its_explicit_history_item(self):
        result, activities = state([row(), planned_order(), completed()], documents())
        self.assertEqual(result["state"], "ended")
        owners = {item["id"]: item for item in activities}
        owner = owners["activity-remove"]
        facts_before = deepcopy(owner["facts"])
        historical = {"activity_id": owner["id"], "fact_ids": ["remove"],
                      "patient_title": "Earlier sensor preparation", "patient_text": REMOVE,
                      "instruction_lines": [REMOVE], "history_only": True,
                      "display_kind": "instructions", "applicability": deepcopy(result)}
        _copy_patient_item(historical, owners)
        self.assertTrue(historical["patient_text"])
        self.assertEqual(len(historical["instruction_lines"]), 1)
        self.assertIn("sensor", historical["instruction_lines"][0].lower())

        current = {"activity_id": owner["id"], "fact_ids": ["remove"],
                   "patient_text": REMOVE, "instruction_lines": [REMOVE],
                   "applicability": {"state": "current"}}
        _copy_patient_item(current, owners)
        self.assertEqual(current["patient_text"], "")
        self.assertEqual(current["instruction_lines"], [])
        self.assertEqual(owner["facts"], facts_before, "患者历史副本不能改写来源事实")

    def test_source_linked_actual_removal_ends_only_derived_instruction(self):
        rows = [row(), planned_order(), completed()]
        docs = documents()
        before_rows, before_docs = deepcopy(rows), deepcopy(docs)
        result, activities = state(rows, docs)
        self.assertEqual((result["state"], result["reason"]),
                         ("ended", "recorded_instruction_completion"))
        self.assertIn("removed", result["fact_ids"])
        self.assertIn("completion-note", result["source_keys"])
        self.assertIn(REMOVED, result["evidence_quotes"])
        original = next(a for a in activities if a["id"] == "activity-remove")
        self.assertFalse(fact_is_current_patient_task(original["facts"][0], result))
        self.assertEqual([a["facts"][0] for a in activities], before_rows)
        self.assertEqual(rows, before_rows)
        self.assertEqual(docs, before_docs)

    def test_same_evidence_through_generic_order_fulfillment(self):
        done = completed(source_links=[{"relation": "fulfills-order", "recordKey": "equipment-order"}])
        docs = documents()
        docs["completion-note"]["links"] = deepcopy(done["source_links"])
        result, _ = state([row(), planned_order(), done], docs)
        self.assertEqual(result["state"], "ended")

    def glucose_order(self, *, directive="Check capillary glucose again one hour after reconnection.",
                      measured="Capillary glucose was 9.0 mmol/L one hour after reconnection.",
                      fact_type="order", actual_changes=None):
        pending = row("check", text=directive, fact_type=fact_type, activity_type="test",
            activity_name="Glucose check after reconnection", patient_action=False,
            instruction_scope={"kind": "event", "stage": "one hour after reconnection",
                               "text": directive, "evidence_quotes": [directive]})
        plan = planned_order(text=directive)
        actual = completed("reading", measured, fact_type="measurement", activity_type="measurement",
                           **(actual_changes or {}))
        docs = documents(measured)
        docs["original-note"]["content"] = directive
        docs["equipment-order"].update(content=directive, preparation="")
        return [pending, plan, actual], docs

    def test_finite_measurement_is_completed_from_the_same_evidence_for_order_or_instruction(self):
        for kind in ("order", "instruction"):
            with self.subTest(kind=kind):
                rows, docs = self.glucose_order(fact_type=kind)
                before = deepcopy(rows)
                result, owners = state(rows, docs, "check")
                self.assertEqual((result["state"], result["reason"]),
                                 ("ended", "recorded_instruction_completion"))
                self.assertIn("reading", result["fact_ids"])
                owner = next(a for a in owners if a["id"] == "activity-check")
                self.assertFalse(_is_waiting_activity(owner, owners))
                self.assertEqual(owner["status"], "ordered", "派生完成不能改写原医嘱")
                self.assertEqual(rows, before)

    def test_measurement_with_same_timing_but_different_object_cannot_complete_order(self):
        rows, docs = self.glucose_order(measured="Oxygen saturation was 98% one hour after reconnection.")
        result, owners = state(rows, docs, "check")
        self.assertNotEqual(result["state"], "ended")
        self.assertTrue(_is_waiting_activity(next(a for a in owners if a["id"] == "activity-check"), owners))

    def test_broad_quote_cannot_lend_another_measurements_object_and_timing(self):
        rows, docs = self.glucose_order(measured="Oxygen saturation was 98% one hour after reconnection.")
        quote = "Capillary glucose was 9.0 mmol/L before reconnection; oxygen saturation was 98% one hour after reconnection."
        rows[-1]["evidence_quotes"] = [quote]
        docs["completion-note"]["content"] = quote
        result, _ = state(rows, docs, "check")
        self.assertNotEqual(result["state"], "ended")

    def test_wrong_relative_time_future_reading_or_other_plan_cannot_complete_order(self):
        variants = (
            {"measured": "Capillary glucose was 9.0 mmol/L two hours after reconnection."},
            {"measured": "Capillary glucose was 9.0 mmol/L one hour before reconnection."},
            {"actual_changes": {"occurred_at": "2026-05-21T11:00:00+03:00"}},
            {"actual_changes": {"source_links": [{"relation": "fulfills-device-plan", "recordKey": "another-plan"}]}},
        )
        for changes in variants:
            with self.subTest(changes=changes):
                rows, docs = self.glucose_order(**changes)
                if changes.get("actual_changes", {}).get("source_links"):
                    docs["completion-note"]["links"] = deepcopy(rows[-1]["source_links"])
                result, _ = state(rows, docs, "check")
                self.assertNotEqual(result["state"], "ended")

    def test_without_published_actual_evidence_finite_check_still_waits(self):
        rows, docs = self.glucose_order()
        result, owners = state(rows[:-1], docs, "check")
        self.assertNotEqual(result["state"], "ended")
        self.assertTrue(_is_waiting_activity(next(a for a in owners if a["id"] == "activity-check"), owners))

    def test_repeated_measurements_do_not_end_after_one_matching_reading(self):
        rows, docs = self.glucose_order(directive="Check capillary glucose again one hour after reconnection and every hour.")
        result, _ = state(rows, docs, "check")
        self.assertNotEqual(result["state"], "ended")

    def test_unqualified_check_does_not_borrow_an_object_from_an_actual_measurement(self):
        rows, docs = self.glucose_order(directive="Check again one hour after reconnection.")
        result, _ = state(rows, docs, "check")
        self.assertNotEqual(result["state"], "ended")

    def test_same_sentence_measurement_antecedent_and_warmup_are_resolved_independently(self):
        quote = "Use measured capillary glucose for treatment throughout sensor absence and warmup; check again one hour after reconnection."
        rows, docs = self.glucose_order(directive=quote)
        rows[0]["text"] = "Check capillary glucose again one hour after reconnection."
        warmup = completed("warmup", WARMED, fact_type="outcome", activity_type="care", status="completed")
        docs["completion-note"]["content"] += " " + WARMED
        result, _ = state([*rows, warmup], docs, "check")
        self.assertEqual(result["state"], "ended")
        self.assertIn("reading", result["fact_ids"])
        self.assertIn("warmup", result["fact_ids"])
        result, _ = state(rows, docs, "check")
        self.assertNotEqual(result["state"], "ended", "测量完成不能代替同句尚无证据的预热终点")

    def test_narrow_order_scope_does_not_borrow_the_other_clauses_requirements(self):
        quote = "Use measured capillary glucose for treatment throughout sensor absence and warmup; check again one hour after reconnection."
        rows, docs = self.glucose_order(directive=quote)
        rows[0]["text"] = "Check capillary glucose again one hour after reconnection."
        rows[0]["instruction_scope"]["text"] = "check again one hour after reconnection."
        result, owners = state(rows, docs, "check")
        self.assertEqual(result["state"], "ended")
        self.assertEqual(result["fact_ids"], ["plan", "reading"])
        pieces = next(a for a in owners if a["id"] == "activity-check")["temporal_instructions"]["check"]["items"]
        self.assertEqual([p["exact_quote"] for p in pieces], ["check again one hour after reconnection."])

    def test_executed_finite_measurement_does_not_claim_diagnostic_report_arrived(self):
        rows, docs = self.glucose_order()
        diagnostic = row("scan", text="A foot MRI is requested.", fact_type="order", activity_type="test",
                         activity_name="Foot MRI", instruction_scope=None, patient_action=False)
        result, owners = state([*rows, diagnostic], docs, "check")
        self.assertEqual(result["state"], "ended")
        self.assertTrue(_is_waiting_activity(next(a for a in owners if a["id"] == "activity-scan"), owners))

    def test_unfamiliar_device_and_procedure_use_the_same_evidence_rule(self):
        instruction = "Remove the detachable monitoring patch before entering the procedure room."
        actual_text = "The detachable monitoring patch was removed before entry."
        original = row(text=instruction, activity_name="Detachable monitoring patch removal",
                       instruction_scope={"kind": "event", "reference_id": None,
                           "stage": "before entering", "text": instruction, "evidence_quotes": [instruction]})
        plan = planned_order(text=instruction, activity_name="Procedure preparation")
        actual = completed(text=actual_text, activity_name="Detachable monitoring patch removal",
                           source_links=[{"relation": "fulfills-order", "recordKey": "equipment-order"}])
        docs = documents(actual_text)
        docs["original-note"]["content"] = instruction
        docs["equipment-order"]["content"] = instruction
        docs["equipment-order"]["preparation"] = ""
        docs["completion-note"]["links"] = deepcopy(actual["source_links"])
        result, _ = state([original, plan, actual], docs)
        self.assertEqual(result["state"], "ended")

    def test_scan_preparation_stays_before_any_completion_record(self):
        docs = documents()
        docs.pop("completion-note")
        result, activities = state([row(), planned_order()], docs)
        self.assertEqual(result["state"], "current")
        self.assertTrue(fact_is_current_patient_task(activities[0]["facts"][0], result))

    def test_patient_instruction_body_does_not_have_to_be_preparation_field(self):
        docs = documents()
        self.assertNotIn(REMOVE, docs["equipment-order"]["preparation"])
        result, _ = state([row(), planned_order(), completed()], docs)
        self.assertEqual(result["state"], "ended")

    def test_sensor_removal_does_not_complete_a_second_device_action(self):
        outside = row("exclude", text=EXCLUDE, activity_name="Insulin pump exclusion from MRI room",
                      instruction_scope={"kind": "event", "reference_id": None,
                          "stage": "MRI room", "text": EXCLUDE, "evidence_quotes": [EXCLUDE]})
        self.assert_not_ended([row(), outside, planned_order(), completed()], documents(), "exclude")

    def test_explicit_device_exclusion_and_scan_completion_end_scan_limited_requirement(self):
        outside = row("exclude", text=EXCLUDE, activity_name="Insulin pump exclusion from MRI room",
                      instruction_scope={"kind": "event", "reference_id": None,
                          "stage": "MRI room", "text": EXCLUDE, "evidence_quotes": [EXCLUDE]})
        done = completed("outside", OUTSIDE, activity_name="MRI equipment precautions")
        scan_text = "The foot MRI was performed from 09:05 to 09:35."
        scan = completed("scan", scan_text, activity_name="Foot MRI", activity_type="test")
        result, _ = state([outside, planned_order(), done, scan], documents(OUTSIDE + " " + scan_text), "exclude")
        self.assertEqual(result["state"], "ended")

    def test_device_outside_and_temporary_reconnection_do_not_prove_scan_has_ended(self):
        outside = row("exclude", text=EXCLUDE, activity_name="Insulin pump exclusion from MRI room",
                      instruction_scope={"kind": "event", "reference_id": None,
                          "stage": "MRI room", "text": EXCLUDE, "evidence_quotes": [EXCLUDE]})
        done = completed("outside", OUTSIDE, activity_name="MRI equipment precautions")
        reconnect = completed("reconnect", RECONNECTED, activity_name="Insulin pump reconnection and check")
        self.assert_not_ended([outside, planned_order(), done, reconnect], documents(OUTSIDE + " " + RECONNECTED), "exclude")

    def test_scan_completion_alone_does_not_close_aftercare(self):
        scan_text = "The foot MRI was performed from 09:05 to 09:35."
        scan = completed("scan", scan_text, activity_name="Foot MRI", activity_type="test")
        self.assert_not_ended([after_instruction(), planned_order(), scan], documents(scan_text), "after")

    def test_sensor_insertion_does_not_prove_warmup_has_ended(self):
        inserted = "The nurse inserted a new Dexcom G6 sensor at 09:00."
        actual = completed("inserted", inserted, activity_name="New Dexcom G6 sensor insertion")
        self.assert_not_ended([after_instruction(), planned_order(), actual], documents(inserted), "after")

    def test_warmup_can_end_only_after_its_own_completion_evidence(self):
        warmup = "Use measured capillary glucose for treatment throughout sensor absence and warmup."
        original = row("warmup", text=warmup, activity_name="Glucose monitoring during sensor warmup",
                       instruction_scope={"kind": "event", "reference_id": None,
                           "stage": "throughout sensor absence and warmup", "text": warmup,
                           "evidence_quotes": [warmup]})
        plan = planned_order(text=PLAN + " " + warmup)
        done = completed("warmup-done", WARMED, activity_name="Dexcom G6 sensor warmup",
                         fact_type="outcome", activity_type="care", status="completed")
        docs = documents(WARMED)
        docs["original-note"]["content"] += " " + warmup
        docs["equipment-order"]["content"] += " " + warmup
        result, _ = state([original, plan, done], docs, "warmup")
        self.assertEqual(result["state"], "ended")

    def test_long_term_insulin_is_not_ended_by_equipment_plan_fulfillment(self):
        ongoing = row("ongoing", text="Continue your established insulin treatment.",
                      activity_name="Established insulin treatment", activity_type="medication",
                      instruction_scope={"kind": "ongoing", "text": "Continue your established insulin treatment.",
                                         "evidence_quotes": ["Continue your established insulin treatment."]})
        docs = documents()
        docs["original-note"]["content"] += " " + ongoing["text"]
        docs["equipment-order"]["content"] += " " + ongoing["text"]
        result, _ = state([row(), ongoing, planned_order(), completed()], docs, "ongoing")
        self.assertEqual(result["state"], "current")

    def test_actual_removal_with_no_matching_order_link_is_not_enough(self):
        done = completed(source_links=[])
        docs = documents()
        docs["completion-note"]["links"] = []
        self.assert_not_ended([row(), planned_order(), done], docs)

    def test_link_to_another_plan_cannot_end_explicitly_bound_preparation(self):
        original = row()
        original["instruction_scope"]["reference_id"] = "equipment-plan-1"
        other_plan = planned_order(fact_id="other-plan", source_key="another-order", explicit_id="equipment-plan-2",
                                   source_identity=["hospital", "local-patient", "another-order"],
                                   details=[{"name": "arrangementId", "value": "equipment-plan-2"}])
        done = completed(source_links=[{"relation": "fulfills-device-plan", "recordKey": "another-order"}])
        docs = documents()
        docs["another-order"] = document("another-order", PLAN, arrangementId="equipment-plan-2",
                                          links=deepcopy(other_plan["source_links"]))
        docs["completion-note"]["links"] = deepcopy(done["source_links"])
        self.assert_not_ended([original, planned_order(), other_plan, done], docs)

    def test_two_unidentified_matching_plans_do_not_acquire_a_guessed_parent(self):
        another = planned_order(fact_id="other-plan", source_key="another-order", explicit_id="equipment-plan-2",
                                source_identity=["hospital", "local-patient", "another-order"],
                                details=[{"name": "arrangementId", "value": "equipment-plan-2"}])
        docs = documents()
        docs["another-order"] = document("another-order", PLAN, arrangementId="equipment-plan-2",
                                          links=deepcopy(another["source_links"]))
        self.assert_not_ended([row(), planned_order(), another, completed()], docs)

    def test_wrong_patient_stay_or_episode_cannot_supply_completion(self):
        changes = (
            {"source_identity": ["hospital", "different-patient", "completion-note"]},
            {"encounter_id": "other-stay"},
            {"episode_id": "other-episode"},
        )
        for change in changes:
            with self.subTest(change=change):
                done = completed(**change)
                docs = documents()
                if "source_identity" in change:
                    docs["completion-note"]["source_identity"] = deepcopy(change["source_identity"])
                self.assert_not_ended([row(), planned_order(), done], docs)

    def test_completion_fact_must_match_the_current_source_version(self):
        docs = documents()
        docs["completion-note"]["source_revision"] = "r2"
        self.assert_not_ended([row(), planned_order(), completed()], docs)

    def test_original_instruction_and_plan_must_match_their_source_versions(self):
        for key in ("original-note", "equipment-order"):
            with self.subTest(key=key):
                docs = documents()
                docs[key]["source_revision"] = "r2"
                self.assert_not_ended([row(), planned_order(), completed()], docs)

    def test_unsupported_quote_or_missing_completion_source_is_not_a_completion(self):
        for mode in ("absent", "different-content"):
            with self.subTest(mode=mode):
                docs = documents()
                if mode == "absent":
                    docs.pop("completion-note")
                else:
                    docs["completion-note"]["content"] = "No device removal has been documented."
                self.assert_not_ended([row(), planned_order(), completed()], docs)

    def test_negated_historical_cancelled_or_planned_actions_do_not_end_instruction(self):
        for changes in ({"is_negated": True}, {"is_historical": True}, {"status": "cancelled"},
                        {"status": "planned"}, {"status": "unknown"}, {"status": "refuted"}):
            with self.subTest(changes=changes):
                self.assert_not_ended([row(), planned_order(), completed(**changes)], documents())

    def test_future_authorship_or_execution_cannot_close_current_preparation(self):
        future = "2026-05-21T11:00:00+03:00"
        for changes in ({"authored_at": future}, {"occurred_at": future},
                        {"performed_start": future}, {"performed_end": future}):
            with self.subTest(changes=changes):
                self.assert_not_ended([row(), planned_order(), completed(**changes)], documents())

    def test_only_clock_elapsed_cannot_turn_preparation_into_completed_work(self):
        result, _ = state([row(), planned_order()], documents(), as_of="2026-06-20T12:00:00+03:00")
        self.assertNotEqual(result["state"], "ended")

    def test_recomputing_after_completion_withdrawal_does_not_retain_old_end_state(self):
        rows = [row(), planned_order(), completed()]
        _, activities = state(rows, documents())
        self.assertEqual(activities[0]["instruction_applicability"]["remove"]["state"], "ended")
        activities = [a for a in activities if a["id"] != "activity-removed"]
        docs = documents()
        docs.pop("completion-note")
        annotate_applicability(activities, AS_OF, docs)
        self.assertNotEqual(activities[0]["instruction_applicability"]["remove"]["state"], "ended")

    def test_completed_removal_does_not_end_a_combined_pending_follow_up_clause(self):
        text = ("Remove the Dexcom G6 sensor and transmitter before entering the MRI room, "
                "then keep checking glucose until the nurse confirms you may stop.")
        original = row(text=text, instruction_scope={"kind": "event", "reference_id": None,
            "stage": "before entering and until nurse confirmation", "text": text, "evidence_quotes": [text]})
        docs = documents()
        docs["original-note"]["content"] = text
        docs["equipment-order"]["content"] = text
        result, _ = state([original, planned_order(text=text), completed()], docs)
        self.assertNotEqual(result["state"], "ended")

    def test_unidentified_warmup_in_multi_plan_completion_does_not_close_either_sensor(self):
        alpha = "Use measured capillary glucose throughout sensor Alpha warmup."
        beta = "Use measured capillary glucose throughout sensor Beta warmup."
        unknown = "The sensor's warmup completed at 11:00."
        first = row("alpha", text=alpha, activity_name="Alpha sensor warmup care",
                    instruction_scope={"kind": "event", "reference_id": "equipment-plan-1",
                        "stage": "throughout sensor Alpha warmup", "text": alpha, "evidence_quotes": [alpha]})
        second = row("beta", text=beta, activity_name="Beta sensor warmup care",
                     instruction_scope={"kind": "event", "reference_id": "equipment-plan-2",
                        "stage": "throughout sensor Beta warmup", "text": beta, "evidence_quotes": [beta]})
        first_plan = planned_order(text=alpha)
        second_plan = planned_order(fact_id="other-plan", source_key="another-order", text=beta,
            explicit_id="equipment-plan-2", source_identity=["hospital", "local-patient", "another-order"],
            details=[{"name": "arrangementId", "value": "equipment-plan-2"}])
        links = [{"relation": "fulfills-device-plan", "recordKey": key}
                 for key in ("equipment-order", "another-order")]
        done = completed("warmup", unknown, fact_type="outcome", activity_type="care", status="completed",
                         activity_name="Alpha sensor warmup", source_links=links)
        docs = documents(unknown)
        docs["original-note"]["content"] = alpha + " " + beta
        docs["equipment-order"]["content"] = alpha
        docs["equipment-order"]["preparation"] = ""
        docs["another-order"] = document("another-order", beta, arrangementId="equipment-plan-2",
                                           links=deepcopy(second_plan["source_links"]))
        docs["completion-note"]["links"] = deepcopy(links)
        rows = [first, second, first_plan, second_plan, done]
        for identifier in ("alpha", "beta"):
            with self.subTest(identifier=identifier):
                self.assert_not_ended(rows, docs, identifier)

    def test_removal_evidence_does_not_end_wound_care_in_the_same_sentence(self):
        text = ("Remove the Dexcom G6 sensor and transmitter before entering the MRI room, "
                "then keep the wound dry until the clinic review.")
        original = row(text=text)
        docs = documents()
        docs["original-note"]["content"] = text
        docs["equipment-order"].update(content=text, preparation="")
        result, activities = state([original, planned_order(text=text), completed()], docs)
        self.assertNotEqual(result["state"], "ended")
        current = temporal_fact_lines(activities[0], original)
        self.assertIn("keep the wound dry until the clinic review", " ".join(current) if current is not None else text)

    def test_patient_responsibility_with_a_pending_care_action_is_not_ignored(self):
        text = (REMOVE + " You are responsible for checking your wound until the clinic review.")
        original = row(text=text)
        docs = documents()
        docs["original-note"]["content"] = text
        docs["equipment-order"].update(content=text, preparation="")
        result, activities = state([original, planned_order(text=text), completed()], docs)
        self.assertNotEqual(result["state"], "ended")
        current = temporal_fact_lines(activities[0], original)
        self.assertIn("checking your wound until the clinic review", " ".join(current) if current is not None else text)

    def test_negation_in_actual_quote_cannot_be_overruled_by_performed_status(self):
        negative = "The Dexcom G6 sensor and transmitter were not removed before entry."
        self.assert_not_ended([row(), planned_order(), completed(text=negative)], documents(negative))

    def test_future_in_actual_quote_cannot_be_hidden_by_a_completed_summary(self):
        future = "The nurse said the Dexcom G6 sensor and transmitter would be removed before entry."
        actual = completed(text="Removal of the Dexcom G6 sensor and transmitter was documented.",
                           evidence_quotes=[future])
        self.assert_not_ended([row(), planned_order(), actual], documents(future))

    def test_parent_fact_cannot_borrow_the_preparation_from_an_unrelated_document_paragraph(self):
        plan_text = "Only the catheter replacement is ordered."
        plan = planned_order(text=plan_text, evidence_quotes=[plan_text], activity_name="Catheter replacement")
        docs = documents()
        docs["equipment-order"]["content"] = plan_text + "\nSeparate diabetes note: " + PLAN
        self.assert_not_ended([row(), plan, completed()], docs)

    def test_parent_corroboration_link_must_match_original_instruction_revision(self):
        plan = planned_order(source_links=[{"relation": "corroborates-same-arrangement",
            "recordKey": "original-note", "revisionId": "obsolete-r0"}])
        docs = documents()
        docs["equipment-order"]["links"] = deepcopy(plan["source_links"])
        self.assert_not_ended([row(), plan, completed()], docs)

    def test_completion_title_cannot_supply_the_object_missing_from_its_quote(self):
        oxygen = "The oxygen mask was removed before entry."
        actual = completed(text=oxygen, activity_name="Dexcom G6 sensor and transmitter removal",
                           evidence_quotes=[oxygen])
        self.assert_not_ended([row(), planned_order(), actual], documents(oxygen))

    def test_two_actual_quotes_cannot_combine_removal_of_one_object_with_mention_of_another(self):
        oxygen = "The oxygen mask was removed before entry."
        mention = "The Dexcom G6 sensor and transmitter were checked at reception."
        actual = completed(text=oxygen, activity_name="Dexcom G6 sensor and transmitter removal",
                           evidence_quotes=[oxygen, mention])
        self.assert_not_ended([row(), planned_order(), actual], documents(oxygen + " " + mention))

    def test_another_completed_test_in_the_same_plan_does_not_end_mri_room_exclusion(self):
        outside = row("exclude", text=EXCLUDE, activity_name="Insulin pump exclusion from MRI room",
                      instruction_scope={"kind": "event", "reference_id": None,
                          "stage": "MRI room", "text": EXCLUDE, "evidence_quotes": [EXCLUDE]})
        done = completed("outside", OUTSIDE, activity_name="MRI equipment precautions")
        ultrasound_text = "The kidney ultrasound was performed from 09:05 to 09:35."
        ultrasound = completed("ultrasound", ultrasound_text, activity_name="Kidney ultrasound", activity_type="test")
        self.assert_not_ended([outside, planned_order(), done, ultrasound],
                             documents(OUTSIDE + " " + ultrasound_text), "exclude")

    def test_reverse_completion_reference_cannot_override_explicit_link_to_another_plan(self):
        quote = "The catheter dressing was changed."
        actual = completed(source_links=[{"relation": "fulfills-device-plan",
                                          "recordKey": "different-equipment-order"}])
        docs = documents(quote + "\nDifferent plan: " + REMOVED)
        docs["completion-note"]["links"] = deepcopy(actual["source_links"])
        docs["equipment-order"].update(status="completed", completionSourceId="completion-note",
                                       completionQuote=quote)
        self.assert_not_ended([row(), planned_order(status="completed"), actual], docs)

    def test_same_sentence_while_clause_cannot_lend_another_objects_removal(self):
        quote = "The Dexcom G6 sensor and transmitter stayed connected while the oxygen mask was removed."
        actual = completed(text=quote, activity_name="Equipment handling", evidence_quotes=[quote])
        self.assert_not_ended([row(), planned_order(), actual], documents(quote))

    def test_bare_pump_cannot_refer_to_insulin_pump_when_quote_identifies_suction_pump(self):
        original = row("exclude", text=EXCLUDE, activity_name="Insulin pump exclusion from MRI room",
                       instruction_scope={"kind": "event", "reference_id": None,
                           "stage": "MRI room", "text": EXCLUDE, "evidence_quotes": [EXCLUDE]})
        quote = "The suction pump was checked and the pump remained outside the MRI room."
        outside = completed("outside", text=quote, activity_name="Equipment precautions", evidence_quotes=[quote])
        scan_text = "The foot MRI was performed from 09:05 to 09:35."
        scan = completed("scan", text=scan_text, activity_name="Foot MRI", activity_type="test",
                         evidence_quotes=[scan_text])
        self.assert_not_ended([original, planned_order(), outside, scan], documents(quote + " " + scan_text), "exclude")

    def test_explicit_same_record_alias_preserves_completion_across_source_revision(self):
        rows, docs = revised_plan_fixture()
        result, _ = state(rows, docs)
        self.assertEqual((result["state"], result["reason"]), ("ended", "recorded_instruction_completion"))
        self.assertIn("completion-note", result["source_keys"])

    def test_record_alias_for_another_record_or_arrangement_cannot_supply_completion(self):
        for change in ({"source_identity": ["hospital", "local-patient", "foreign-record"]},
                       {"source_identity": ["hospital", "other-patient", "equipment-order"]},
                       {"arrangementId": "another-equipment-plan"}):
            with self.subTest(change=change):
                rows, docs = revised_plan_fixture()
                docs["fulfilled-order"]["record_aliases"][0].update(change)
                self.assert_not_ended(rows, docs)

    def test_record_alias_respects_an_explicit_completion_link_revision(self):
        rows, docs = revised_plan_fixture()
        for actual in rows:
            if actual["source_key"] == "completion-note":
                actual["source_links"][0]["revisionId"] = "r0"
                docs["completion-note"]["links"] = deepcopy(actual["source_links"])
        self.assert_not_ended(rows, docs)

    def test_old_completed_record_does_not_close_a_new_pending_plan_through_alias(self):
        rows, docs = revised_plan_fixture(status="ordered")
        self.assert_not_ended(rows, docs)

    def test_same_record_history_can_resolve_a_legacy_snapshot_without_record_aliases(self):
        rows, docs = revised_plan_fixture(aliases=False)
        old = planned_order()
        history = {"plan": [{"as_of": WHEN, "activity": {"facts": [old]}}]}
        result, _ = state(rows, docs, histories=history)
        self.assertEqual(result["state"], "ended")

    def test_history_does_not_alias_another_record_arrangement_or_future_version(self):
        future = "2026-05-21T08:00:00+03:00"
        variants = (
            ({"source_identity": ["hospital", "local-patient", "foreign-record"]}, WHEN),
            ({"explicit_id": "another-equipment-plan"}, WHEN),
            ({"authored_at": future}, WHEN),
            ({}, future),
        )
        for changes, history_time in variants:
            with self.subTest(changes=changes, history_time=history_time):
                rows, docs = revised_plan_fixture(aliases=False)
                history = {"plan": [{"as_of": history_time,
                    "activity": {"facts": [planned_order(**changes)]}}]}
                result, _ = state(rows, docs, histories=history)
                self.assertNotEqual(result["state"], "ended")

    def test_history_does_not_override_wrong_explicit_link_revision(self):
        rows, docs = revised_plan_fixture(aliases=False)
        actual = rows[-1]
        actual["source_links"][0]["revisionId"] = "obsolete-r0"
        docs["completion-note"]["links"] = deepcopy(actual["source_links"])
        history = {"plan": [{"as_of": WHEN, "activity": {"facts": [planned_order()]}}]}
        result, _ = state(rows, docs, histories=history)
        self.assertNotEqual(result["state"], "ended")

    def test_history_of_completed_predecessor_does_not_close_a_new_pending_plan(self):
        rows, docs = revised_plan_fixture(aliases=False, status="ordered")
        history = {"plan": [{"as_of": DONE,
            "activity": {"facts": [planned_order(status="completed")]}}]}
        result, _ = state(rows, docs, histories=history)
        self.assertNotEqual(result["state"], "ended")

    def test_active_verb_uses_its_object_instead_of_an_earlier_mentioned_device(self):
        quote = ("The Dexcom G6 sensor and transmitter accompanied the patient "
                 "when the nurse removed the oxygen mask.")
        actual = completed(text=quote, activity_name="Equipment handling", evidence_quotes=[quote])
        self.assert_not_ended([row(), planned_order(), actual], documents(quote))

    def test_a_video_session_cannot_complete_an_unqualified_sensor_session_instruction(self):
        text = "Stop the sensor session."
        original = row(text=text, activity_name="Sensor session stop",
                       instruction_scope={"kind": "event", "text": text, "stage": "before entering",
                                          "reference_id": None, "evidence_quotes": [text]})
        quote = "The video session was stopped."
        actual = completed(text=quote, activity_name="Video session stopped", evidence_quotes=[quote])
        docs = documents(quote)
        docs["original-note"]["content"] = text
        docs["equipment-order"].update(content=text, preparation="")
        self.assert_not_ended([original, planned_order(text=text), actual], docs)


class InstructionSourceAliasMetadataTests(unittest.TestCase):
    def test_only_explicit_same_record_predecessor_chain_becomes_identity_metadata(self):
        first = envelope("first")
        second = envelope("second", "r2", predecessor="r1", authored="2026-05-20T09:00:00+03:00")
        current = envelope("current", "r3", predecessor="r2", authored="2026-05-20T11:20:00+03:00")
        docs = source_document_metadata([first, second, current], {"current"})
        self.assertEqual(set(docs), {"current"})
        self.assertEqual(docs["current"]["record_aliases"], [
            {"key": "second", "source_identity": ["hospital", "local-patient", "equipment-record"],
             "source_revision": "r2", "arrangementId": "equipment-plan-1"},
            {"key": "first", "source_identity": ["hospital", "local-patient", "equipment-record"],
             "source_revision": "r1", "arrangementId": "equipment-plan-1"},
        ])
        self.assertTrue(all("content" not in alias and "facts" not in alias
                            for alias in docs["current"]["record_aliases"]))

    def test_predecessor_chain_cannot_cross_record_patient_or_arrangement_identity(self):
        current = envelope("current", "r2", predecessor="r1", authored=DONE)
        for changes in ({"record_id": "another-record"}, {"local_patient": "other-patient"},
                        {"arrangement": "another-plan"}):
            with self.subTest(changes=changes):
                old = envelope("first", **changes)
                docs = source_document_metadata([old, current], {"current"})
                self.assertEqual(docs["current"]["record_aliases"], [])

    def test_missing_ambiguous_or_future_predecessor_is_not_guessed(self):
        current = envelope("current", "r2", predecessor="r1", authored=DONE)
        future = envelope("first", authored="2026-05-21T08:00:00+03:00")
        variants = ([current], [envelope("first"), envelope("duplicate"), current], [future, current])
        for sources in variants:
            with self.subTest(keys=[source.key for source in sources]):
                docs = source_document_metadata(sources, {"current"})
                self.assertEqual(docs["current"]["record_aliases"], [])

    def test_same_identity_without_explicit_predecessor_does_not_create_an_alias(self):
        first = envelope("first")
        current = envelope("current", "r2", authored=DONE)
        docs = source_document_metadata([first, current], {"current"})
        self.assertEqual(docs["current"]["record_aliases"], [])


class MissedCallConditionTests(unittest.TestCase):
    def fixture(self):
        quote = "The message includes the booked 20 May 10:00-11:00 nurse-call window and the callback action if that call is missed."
        return_advice = "Contact the health centre if symptoms return."
        missed = row("missed", source_key="message", text=quote, activity_type="contact", status="conditional",
                     activity_name="Missed nurse call", instruction_scope={"kind": "condition",
                     "context_basis": "standalone_condition", "context_evidence": [quote + " " + return_advice],
                     "condition": "if that call is missed", "text": quote, "evidence_quotes": [quote]})
        recurrence = row("recurrence", source_key="message", text=return_advice, activity_type="contact", status="conditional",
                         instruction_scope={"kind": "condition", "condition": "if symptoms return",
                         "context_basis": "standalone_condition", "context_evidence": [quote + " " + return_advice],
                         "text": return_advice, "evidence_quotes": [return_advice]})
        parent = row("booking", source_key="message", text=quote, fact_type="appointment", activity_type="contact",
                     activity_name="Nurse follow-up call", status="booked", instruction_scope=None,
                     scheduled_start="2026-05-20T10:00:00+03:00", scheduled_end="2026-05-20T11:00:00+03:00")
        done_quote = "Planned nurse follow-up call completed on 20 May 2026."
        receipt = row("fulfilled", source_key="formal", text=done_quote, fact_type="appointment", activity_type="contact",
                      activity_name="Nurse follow-up call", status="completed", explicit_id="arrangement-1",
                      authored_at=DONE, clinical_time=WHEN, patient_action=False, instruction_scope=None,
                      scheduled_start=parent["scheduled_start"], scheduled_end=parent["scheduled_end"])
        condition_activity = activity(missed)
        condition_activity["facts"].append(recurrence)
        arrangement_activity = activity(parent)
        arrangement_activity["status"] = "completed"
        arrangement_activity["facts"].append(receipt)
        docs = {"message": document("message", quote + " " + return_advice),
                "formal": document("formal", quote + " Completion record: " + done_quote,
                    authored=DONE, arrangementId="arrangement-1", status="fulfilled", preparation=quote,
                    scheduledStart=parent["scheduled_start"], scheduledEnd=parent["scheduled_end"],
                    completionQuote=done_quote, completionSourceId="call-note", completionEvidenceClinicalTime=DONE)}
        return [condition_activity, arrangement_activity], docs

    def resolve(self, rows, docs):
        annotate_applicability(rows, AS_OF, docs)
        return {identifier: value for activity in rows for identifier, value in activity.get("instruction_applicability", {}).items()}

    def actual_fixture(self):
        rows, docs = self.fixture()
        booking = rows[1]["facts"][1]
        booking["status"] = "booked"
        booking["text"] = docs["formal"]["preparation"]
        booking["evidence_quotes"] = [docs["formal"]["preparation"]]
        docs["formal"]["status"] = "booked"
        docs["formal"].pop("completionQuote")
        quote = "Planned nurse follow-up call completed on 20 May 2026."
        link = {"relation": "fulfills-arrangement", "recordKey": "formal", "revisionId": "r1",
                "targetSystemId": "hospital", "targetSourcePatientId": "local-patient", "targetRecordId": "formal",
                "targetArrangementId": "arrangement-1", "ownQuote": quote, "targetText": docs["formal"]["preparation"]}
        actual = row("actual", source_key="actual", text=quote, fact_type="communication", activity_type="contact",
                     activity_name="Nurse follow-up call", status="completed", instruction_scope=None,
                     occurred_at="2026-05-20", clinical_time=DONE, authored_at=DONE,
                     patient_action=False, source_links=[link])
        docs["actual"] = document("actual", quote, authored=DONE, links=[link])
        rows.append(activity(actual))
        return rows, docs, link

    def test_actual_completion_retires_condition_before_formal_fulfilled_notice(self):
        rows, docs, _ = self.actual_fixture()
        before = deepcopy([a["facts"] for a in rows])
        states = self.resolve(rows, docs)
        self.assertEqual(states["missed"]["state"], "ended")
        self.assertEqual(states["missed"]["fact_ids"], ["booking", "actual"])
        self.assertEqual(states["missed"]["resolved_at"], "2026-05-20")
        self.assertEqual(states["recurrence"]["state"], "conditional")
        self.assertEqual([a["facts"] for a in rows], before)
        self.assertEqual(rows[1]["facts"][1]["status"], "booked")

    def test_actual_completion_without_accurate_link_is_not_assumed(self):
        rows, docs, _ = self.actual_fixture()
        rows[-1]["facts"][0]["source_links"] = []
        docs["actual"]["links"] = []
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_explicit_source_link_removal_cannot_borrow_the_stale_fact_copy(self):
        rows, docs, _ = self.actual_fixture()
        self.assertTrue(rows[-1]["facts"][0]["source_links"])
        docs["actual"]["links"] = []
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_legacy_snapshot_without_source_link_field_can_use_verified_fact_copy(self):
        rows, docs, _ = self.actual_fixture()
        docs["actual"].pop("links")
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "ended")

    def test_nurse_actual_cannot_fulfill_a_doctor_booking(self):
        rows, docs, _ = self.actual_fixture()
        rows[1]["facts"][1]["activity_name"] = "Doctor follow-up call"
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_every_supplied_actual_completion_scope_field_is_enforced(self):
        for field in ("recordKey", "revisionId", "targetSystemId", "targetSourcePatientId", "targetRecordId",
                      "targetArrangementId", "ownQuote", "targetText"):
            with self.subTest(field=field):
                rows, docs, link = self.actual_fixture()
                link[field] = "wrong-value"
                self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_completion_quote_cannot_disagree_with_the_actual_date(self):
        rows, docs, link = self.actual_fixture()
        quote = "Planned nurse follow-up call completed on 21 May 2026."
        link["ownQuote"] = quote
        docs["actual"]["content"] = quote
        rows[-1]["facts"][0].update(text=quote, evidence_quotes=[quote])
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_another_call_in_a_shared_target_quote_cannot_complete_this_booking(self):
        for other in ("The nurse follow-up call was booked for 21 May between 10:00 and 11:00.",
                      "The nurse follow-up call was booked for 20 May between 12:00 and 13:00."):
            with self.subTest(other=other):
                rows, docs, link = self.actual_fixture()
                docs["formal"]["content"] += " " + other
                rows[1]["facts"][1]["evidence_quotes"] = [docs["formal"]["content"]]
                link["targetText"] = other
                self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_all_contact_completion_paths_require_verified_source_versions(self):
        for link_kind in ("scoped", "legacy"):
            for side in ("actual", "formal"):
                for change in ({"source_revision": "wrong"}, {"operation": "retract"},
                               {"source_identity": ["hospital", "other-patient", side]}):
                    with self.subTest(link_kind=link_kind, side=side, change=change):
                        rows, docs, _ = self.actual_fixture()
                        if link_kind == "legacy":
                            docs["actual"]["links"] = [{"relation": "fulfills-arrangement", "recordKey": "formal"}]
                        docs[side].update(change)
                        self.assertFalse(confirmed_contact_completion(rows[-1]["facts"][0], rows[1]["facts"][1], docs,
                            [f for a in rows for f in a["facts"]]))

    def test_legacy_completion_relation_cannot_override_known_role_or_date_conflicts(self):
        for change in ({"activity_name": "Doctor follow-up call"},
                       {"scheduled_start": "2026-05-21T10:00:00+03:00"}):
            with self.subTest(change=change):
                rows, docs, _ = self.actual_fixture()
                docs["actual"]["links"] = [{"relation": "fulfills-arrangement", "recordKey": "formal"}]
                booking = rows[1]["facts"][1]
                booking.update(change)
                self.assertFalse(confirmed_contact_completion(rows[-1]["facts"][0], booking, docs,
                    [f for a in rows for f in a["facts"]]))

    def test_original_completion_link_can_follow_an_exact_booking_successor(self):
        rows, docs, _ = self.actual_fixture()
        booking = rows[1]["facts"][1]
        successor = deepcopy(docs["formal"])
        successor.update(key="formal-successor", source_revision="r2", record_aliases=[{
            "key": "formal", "source_revision": "r1", "source_identity": booking["source_identity"],
            "arrangementId": "arrangement-1"}])
        docs["formal-successor"] = successor
        booking.update(source_key="formal-successor", source_revision="r2")
        actual = rows[-1]["facts"][0]
        pool = [f for a in rows for f in a["facts"]]
        self.assertTrue(confirmed_contact_completion(actual, booking, docs, pool))
        successor["record_aliases"] = []
        self.assertFalse(confirmed_contact_completion(actual, booking, docs, pool))

    def test_original_completion_link_cannot_follow_a_changed_booking_window(self):
        rows, docs, _ = self.actual_fixture()
        booking = rows[1]["facts"][1]
        successor = deepcopy(docs["formal"])
        successor.update(key="formal-successor", source_revision="r2",
                         scheduledEnd="2026-05-20T11:30:00+03:00", record_aliases=[{
            "key": "formal", "source_revision": "r1", "source_identity": booking["source_identity"],
            "arrangementId": "arrangement-1"}])
        docs["formal-successor"] = successor
        booking.update(source_key="formal-successor", source_revision="r2", scheduled_end=successor["scheduledEnd"])
        self.assertFalse(confirmed_contact_completion(rows[-1]["facts"][0], booking, docs,
            [f for a in rows for f in a["facts"]]))

    def test_multiple_actual_targets_or_future_or_negated_actual_are_not_completion(self):
        rows, docs, _ = self.actual_fixture()
        another = deepcopy(rows[-1]["facts"][0])
        another["fact_id"] = "another-actual"
        rows[-1]["facts"].append(another)
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")
        for change in ({"is_negated": True}, {"is_historical": True},
                       {"received_at": "2026-05-21T11:00:00+03:00"},
                       {"occurred_at": "2026-05-21"}, {"status": "planned"}):
            with self.subTest(change=change):
                rows, docs, _ = self.actual_fixture()
                rows[-1]["facts"][0].update(change)
                self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_unique_fulfilled_appointment_retires_only_its_missed_call_condition(self):
        rows, docs = self.fixture()
        original = deepcopy([a["facts"] for a in rows])
        states = self.resolve(rows, docs)
        self.assertEqual(states["missed"]["state"], "ended")
        self.assertEqual(states["missed"]["reason"], "recorded_contact_arrangement_completed")
        self.assertEqual(states["missed"]["fact_ids"], ["booking", "fulfilled"])
        self.assertEqual(states["missed"]["resolved_at"], "2026-05-20")
        self.assertEqual(states["recurrence"]["state"], "conditional")
        self.assertEqual([a["facts"] for a in rows], original)

    def test_booked_source_or_activity_completion_alone_is_insufficient(self):
        rows, docs = self.fixture()
        docs["formal"]["status"] = "booked"
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")
        rows, docs = self.fixture()
        rows[1]["facts"][1]["status"] = "booked"
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_unverified_or_unquoted_source_cannot_end_condition(self):
        for change in ({"source_revision": "wrong"}, {"operation": "retract"},
                       {"source_identity": ["hospital", "other-patient", "formal"]},
                       {"completionQuote": "Another nurse call was completed on 20 May 2026."},
                       {"completionSourceId": None},
                       {"completionEvidenceClinicalTime": "2026-05-21T11:00:00+03:00"}):
            with self.subTest(change=change):
                rows, docs = self.fixture()
                docs["formal"].update(change)
                self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_different_window_role_or_date_is_not_this_call(self):
        for change in ({"scheduledEnd": "2026-05-20T11:30:00+03:00"},
                       {"preparation": "The booked 20 May 10:00-11:00 doctor-call window."},
                       {"completionQuote": "Planned nurse follow-up call completed on 21 May 2026."}):
            with self.subTest(change=change):
                rows, docs = self.fixture()
                docs["formal"].update(change)
                self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_multiple_matching_formal_targets_are_not_guessed(self):
        rows, docs = self.fixture()
        other = deepcopy(rows[1]["facts"][1])
        other.update(fact_id="other", source_key="other", source_identity=["hospital", "local-patient", "other"], explicit_id="arrangement-2")
        docs["other"] = deepcopy(docs["formal"])
        docs["other"].update(source_identity=other["source_identity"], arrangementId="arrangement-2")
        rows[1]["facts"].append(other)
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_multiple_parent_calls_in_same_source_are_not_guessed(self):
        rows, docs = self.fixture()
        other = deepcopy(rows[1]["facts"][0])
        other["fact_id"] = "another-booking"
        rows[1]["facts"].append(other)
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_completion_does_not_end_a_safety_or_recurrence_condition(self):
        rows, docs = self.fixture()
        rows[0]["facts"] = [rows[0]["facts"][1]]
        self.assertEqual(self.resolve(rows, docs)["recurrence"]["state"], "conditional")

    def test_shared_quote_cannot_lend_missed_call_meaning_to_another_fact(self):
        rows, docs = self.fixture()
        rows[0]["facts"][0]["text"] = "Contact us if symptoms return."
        self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_negative_conditional_or_future_completion_wording_is_not_completion(self):
        for wording in ("The nurse call was not completed on 20 May 2026.",
                        "If the nurse call is completed on 20 May 2026.",
                        "The nurse call may be completed on 20 May 2026."):
            with self.subTest(wording=wording):
                rows, docs = self.fixture()
                docs["formal"]["completionQuote"] = wording
                docs["formal"]["content"] += " " + wording
                self.assertEqual(self.resolve(rows, docs)["missed"]["state"], "conditional")

    def test_not_yet_received_condition_is_not_used(self):
        rows, docs = self.fixture()
        rows[0]["facts"][0]["received_at"] = "2026-05-21T10:00:00+03:00"
        self.assertNotEqual(self.resolve(rows, docs)["missed"]["reason"], "recorded_contact_arrangement_completed")


if __name__ == "__main__":
    unittest.main()
