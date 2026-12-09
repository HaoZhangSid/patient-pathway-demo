"""通知分组、面板结果比对和回电服务识别：规则不针对具体病例。"""
import json
import unittest

from pathway_generator.report_association import _named_scope, _panel_comparison, _panel_results
from pathway_generator.store import (
    _appointment_settled_text, _case_shared_at, _merge_same_day_appointment_groups, _notification_group_key,
)


def row(**values):
    base = {"target_route": "care", "target_identity": "", "event_id": "e"}
    base.update(values)
    return base


class NotificationGroupingTests(unittest.TestCase):
    def test_same_appointment_and_same_report_share_a_group(self):
        self.assertEqual(_notification_group_key(row(target_route="appointments", target_identity="act-1", event_id="a")),
                         _notification_group_key(row(target_route="appointments", target_identity="act-1", event_id="b")))
        report = json.dumps({"type": "report", "report_id": "report-9"})
        self.assertEqual(_notification_group_key(row(target_route="reports", target_identity=report, event_id="r1")),
                         "reports:report-9")
        self.assertNotEqual(_notification_group_key(row(event_id="x")), _notification_group_key(row(event_id="y")))

    def test_date_only_restatement_joins_the_only_timed_appointment_that_day(self):
        groups = {
            "appointments:call": [{"appointment_slot": "2026-03-02T10:00:00+02:00", "available_at": "2", "_order": 2}],
            "appointments:restated": [{"appointment_slot": "2026-03-02", "available_at": "1", "_order": 1}],
            "appointments:other-day": [{"appointment_slot": "2026-03-05", "available_at": "1", "_order": 3}],
        }
        merged = _merge_same_day_appointment_groups(groups)
        self.assertEqual(set(merged), {"appointments:call", "appointments:other-day"})
        self.assertEqual(len(merged["appointments:call"]), 2)

    def test_date_only_restatement_stays_apart_when_two_timed_appointments_share_the_day(self):
        groups = {
            "appointments:a": [{"appointment_slot": "2026-03-02T09:00:00+02:00", "available_at": "1"}],
            "appointments:b": [{"appointment_slot": "2026-03-02T11:00:00+02:00", "available_at": "1"}],
            "appointments:restated": [{"appointment_slot": "2026-03-02", "available_at": "1"}],
        }
        self.assertEqual(len(_merge_same_day_appointment_groups(groups)), 3)

    def test_shared_time_uses_the_case_clock_only_for_demo_publications(self):
        self.assertEqual(_case_shared_at({"demo_context": {"case_id": "x"}, "as_of": "2026-03-02T10:27:00+02:00"}),
                         "2026-03-02T10:27:00+02:00")
        self.assertIsNone(_case_shared_at({"as_of": "2026-03-02T10:27:00+02:00"}))
        self.assertIsNone(_case_shared_at({"demo_context": {}, "as_of": "2026-03-02T10:27:00+02:00"}))

    def test_completed_appointment_says_it_was_completed(self):
        fact = {"fact_type": "appointment", "status": "completed", "patient_title": "Eye clinic review booking",
                "scheduled_start": "2026-03-02T09:20:00+02:00"}
        self.assertEqual(_appointment_settled_text(fact), "Your eye clinic review on Monday 2 March 2026 was completed.")
        self.assertIsNone(_appointment_settled_text({**fact, "status": "booked"}))
        self.assertEqual(_appointment_settled_text({**fact, "status": "cancelled", "scheduled_start": "2026-03-02"}),
                         "Your eye clinic review on Monday 2 March 2026 was cancelled.")


class PanelResultMatchingTests(unittest.TestCase):
    """同一组检测在报告、医生记录和消息里的不同写法应认作同一结果；阴阳性相反时是冲突。"""

    def test_panel_wording_variants_match(self):
        report = {"text": "Respiratory PCR panel: RSV RNA detected; human metapneumovirus and SARS-CoV-2 RNA not detected."}
        message = {"text": "Your swab showed RSV. Human metapneumovirus and the virus that causes COVID-19 were not found."}
        self.assertEqual(_panel_results(report), {"rsv": "positive", "human metapneumovirus": "negative", "covid-19": "negative"})
        # 患者用语表把 “the virus that causes COVID-19” 统一成 “COVID-19 virus”，与 SARS-CoV-2 是同一个病毒。
        self.assertEqual(_panel_comparison(report, message), "same")
        changed = {"text": "Your swab showed RSV. Human metapneumovirus was not found; the virus that causes COVID-19 was found."}
        self.assertEqual(_panel_comparison(report, changed), "conflict")
        note = {"text": "Laboratory test detected RSV; human metapneumovirus and COVID-19 virus were not detected."}
        self.assertEqual(_panel_comparison(report, note), "same")

    def test_opposite_polarity_is_a_conflict(self):
        left = {"text": "Influenza B virus detected."}
        right = {"text": "Influenza B virus not detected."}
        self.assertEqual(_panel_comparison(left, right), "conflict")

    def test_naming_panel_members_scopes_the_panel_but_only_all_members_cover_it(self):
        report = {"meta": {"documentType": "Laboratory report"}, "result_facts": [{
            "fact_id": "f1", "activity_name": "Respiratory PCR panel",
            "text": "Respiratory PCR panel: RSV RNA detected; human metapneumovirus RNA not detected."}]}
        one = _named_scope("RSV RNA", report)
        self.assertEqual(one["fact_ids"], {"f1"})
        self.assertFalse(one["whole"])
        self.assertIsNone(_named_scope("Influenza A RNA", report))

    def test_uncertain_wording_is_not_compared(self):
        self.assertEqual(_panel_results({"text": "Possible influenza A detected."}), {})


if __name__ == "__main__":
    unittest.main()


class CallbackRouteTests(unittest.TestCase):
    """回电服务名取自护理记录原文，适用的病程线由提到它的记录决定。"""

    def source(self, key, content, role="Registered nurse"):
        return {"key": key, "authorRole": role, "sourcePayload": {"content": content}}

    def test_service_name_and_tracks_come_from_the_record(self):
        from pathway_generator.contacts import _contact_routes
        view = {"tracks": [{"id": "asthma", "activities": [{"facts": [{"source_key": "a1"}, {"source_key": "a1b"}]}]},
                           {"id": "eyes", "activities": [{"facts": [{"source_key": "e1"}]}]}]}
        routes = _contact_routes([
            self.source("a1", "If symptoms worsen, request an asthma-nurse callback. Weekdays 08:00-16:00."),
            self.source("a1b", "You can also request a same-day nurse callback in this record."),
            self.source("e1", "Use the eye clinic callback if your vision changes."),
        ], view)
        by_id = {route["route_id"]: route for route in routes}
        self.assertEqual(set(by_id), {"asthma-nurse", "eye-clinic"})
        self.assertEqual(by_id["asthma-nurse"]["service_name"], "Asthma nurse")
        self.assertEqual(by_id["asthma-nurse"]["track_ids"], ["asthma"])
        self.assertEqual(by_id["asthma-nurse"]["hours"], "Weekdays 08:00–16:00")
        self.assertEqual(by_id["eye-clinic"]["track_ids"], ["eyes"])

    def test_withdrawn_or_patient_written_callbacks_are_not_offered(self):
        from pathway_generator.contacts import _contact_routes
        routes = _contact_routes([
            self.source("x", "The wound-nurse callback is no longer available."),
            self.source("y", "Please request a wound-nurse callback.", role="Patient"),
        ], {"tracks": []})
        self.assertEqual(routes, [])


class ConditionContextTests(unittest.TestCase):
    """知识条目的适用条件按目录数据判断，换一种疾病只需改数据。"""

    def test_concepts_from_data_decide_the_context(self):
        from pathway_generator.knowledge_matching import condition_context
        concepts = {"current_asthma": {"pattern": r"\basthma\b", "statuses": ["confirmed", "suspected"],
                                        "currentAssessmentOnly": True},
                    "known_ckd": {"pattern": r"\bchronic kidney disease\b", "statuses": ["confirmed"],
                                  "contextFactsWhenNoDiagnosis": True}}
        activities = [
            {"activity_type": "diagnosis", "status": "suspected", "assessment_currency": "current",
             "facts": [{"fact_type": "diagnosis", "activity_name": "Suspected asthma exacerbation"}]},
            {"activity_type": "context", "facts": [{"fact_type": "context", "status": "reported",
             "activity_name": "History", "text": "Chronic kidney disease since 2019."}]},
        ]
        self.assertEqual(condition_context(activities, concepts), {"current_asthma": True, "known_ckd": True})
        activities[0]["assessment_currency"] = "superseded"
        self.assertFalse(condition_context(activities, concepts)["current_asthma"])

    def test_maintained_catalog_defines_the_existing_conditions(self):
        from pathway_generator.knowledge_matching import load_condition_concepts
        concepts = load_condition_concepts({})
        self.assertIn("current_flu", concepts)
        # 糖尿病知识链接删除后，只为它服务的“已知糖尿病”条件也一起移除。
        self.assertNotIn("known_diabetes", concepts)


class HospitalChangeWordingTests(unittest.TestCase):
    def test_contact_modes_read_naturally_in_booking_changes(self):
        from pathway_generator.hospital_changes import _place_phrase
        self.assertEqual(_place_phrase("Telephone"), "by telephone")
        self.assertEqual(_place_phrase("Video call"), "by video call")
        self.assertEqual(_place_phrase("Eye clinic, room 4"), "at Eye clinic, room 4")
        self.assertEqual(_place_phrase(None), "at an unrecorded place")


class OrderCollectionTests(unittest.TestCase):
    def acts(self, booking_text, booking_source="note-1"):
        return {
            "order": {"id": "order", "track_id": "kidney", "activity_type": "test", "facts": [
                {"fact_type": "order", "status": "ordered", "source_key": "note-1", "text": "Creatinine and potassium were requested."}]},
            "booking": {"id": "booking", "track_id": "kidney", "activity_type": "test", "facts": [
                {"fact_type": "appointment", "status": "booked", "source_key": booking_source, "text": booking_text}]},
        }

    def test_booking_that_refers_back_to_the_requested_tests_covers_the_order(self):
        from pathway_generator.overview import _order_collection_referenced
        acts = self.acts("The requested blood sample collection was booked for 3 May at 08:30.")
        self.assertTrue(_order_collection_referenced(acts["order"], acts))

    def test_unrelated_or_differently_sourced_booking_does_not(self):
        from pathway_generator.overview import _order_collection_referenced
        acts = self.acts("A blood sample collection was booked for 3 May at 08:30.")
        self.assertFalse(_order_collection_referenced(acts["order"], acts))
        acts = self.acts("The requested blood sample collection was booked.", booking_source="other-note")
        self.assertFalse(_order_collection_referenced(acts["order"], acts))


class PathwayStepRuleTests(unittest.TestCase):
    def test_standing_safety_advice_survives_a_closed_step_but_arrangement_conditions_do_not(self):
        from pathway_generator.patient_content import standing_safety_item
        conditional = [{"status": "conditional"}]
        self.assertTrue(standing_safety_item("Contact the clinic if the swelling gets worse.", conditional))
        self.assertFalse(standing_safety_item("If the call does not come by 14:00, phone the ward.", conditional))
        self.assertFalse(standing_safety_item("Bring your glasses to the appointment.", conditional))
        self.assertFalse(standing_safety_item("Contact the clinic if the swelling gets worse.", [{"status": "active"}]))

    def test_date_only_step_uses_a_same_day_time_from_its_own_facts(self):
        from pathway_generator.patient_content import same_day_time
        facts = [{"scheduled_start": "2026-05-03T09:20:00+03:00"}, {"clinical_time": "2026-05-04T08:00:00+03:00"}]
        self.assertEqual(same_day_time("2026-05-03", facts), "2026-05-03T09:20:00+03:00")
        self.assertEqual(same_day_time("2026-05-05", facts), "2026-05-05")


class SameRecordStepMergeTests(unittest.TestCase):
    def event(self, event_id, sources, occurred, title="Physiotherapy call"):
        return {"event_id": event_id, "kind": "contact", "status": "completed", "title": title,
                "source_keys": sources, "fact_ids": [event_id + "-fact"], "recorded_at": occurred,
                "occurred_time": {"value": occurred}, "planned_time": {"value": None},
                "claims": [{"text": event_id, "fact_ids": [event_id + "-fact"], "source_revision_refs": [{"source_key": sources[0]}]}],
                "actions": [], "waiting": [], "changes": [], "detail_sections": [], "missing_fields": [],
                "historical_plan_details": [], "relations": [], "summary": None}

    def test_same_title_from_one_record_is_one_step(self):
        from pathway_generator.patient_content import _collapse_same_arrangement_events
        events = [self.event("a", ["call-note"], "2026-05-01"), self.event("b", ["call-note", "booking"], "2026-05-08")]
        merged = _collapse_same_arrangement_events(events, {})
        self.assertEqual(len(merged), 1)
        self.assertEqual(sorted(merged[0]["member_event_ids"]), ["a", "b"])

    def test_two_calls_with_their_own_records_stay_apart(self):
        from pathway_generator.patient_content import _collapse_same_arrangement_events
        events = [self.event("a", ["plan", "call-1"], "2026-05-01"), self.event("b", ["plan", "call-2"], "2026-05-08")]
        self.assertEqual(len(_collapse_same_arrangement_events(events, {})), 2)


class PanelWordingVariantTests(unittest.TestCase):
    def test_single_analyte_report_lines_and_quoted_recaps_parse(self):
        from pathway_generator.report_association import _panel_results
        self.assertEqual(_panel_results({"text": "RSV RNA was detected by the respiratory PCR panel."}), {"rsv": "positive"})
        recap = _panel_results({"text": "The 2 May report states that RSV RNA was detected and metapneumovirus RNA was not detected."})
        self.assertEqual(recap, {"rsv": "positive", "metapneumovirus": "negative"})


class SameSlotBookingMergeTests(unittest.TestCase):
    def fact(self, kind, status, source, start=None, track="eyes"):
        from types import SimpleNamespace
        return SimpleNamespace(fact_type=kind, status=status, source_key=source, scheduled_start=start,
                               care_track=track, is_negated=False)

    def test_booking_split_from_the_completed_visit_is_merged_back(self):
        from pathway_generator.projection import _merge_same_slot_bookings
        groups = [
            [self.fact("appointment", "booked", "triage")],                                   # “已约医生”，无时间
            [self.fact("appointment", "booked", "triage", "2026-05-03T09:20:00+03:00")],      # 当面评估 09:20
            [self.fact("instruction", "planned", "triage"),
             self.fact("appointment", "completed", "visit-record", "2026-05-03T09:20:00+03:00")],
        ]
        merged = _merge_same_slot_bookings(groups)
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(merged[0]), 4)

    def test_different_time_or_unrelated_record_stays_separate(self):
        from pathway_generator.projection import _merge_same_slot_bookings
        groups = [
            [self.fact("appointment", "booked", "triage", "2026-05-10T09:20:00+03:00")],
            [self.fact("appointment", "booked", "other-note")],
            [self.fact("instruction", "planned", "triage"),
             self.fact("appointment", "completed", "visit-record", "2026-05-03T09:20:00+03:00")],
        ]
        self.assertEqual(len(_merge_same_slot_bookings(groups)), 3)


class SameDayBookingMergeTests(unittest.TestCase):
    def fact(self, kind, status, source, start=None, track="eyes"):
        from types import SimpleNamespace
        return SimpleNamespace(fact_type=kind, status=status, source_key=source, scheduled_start=start,
                               care_track=track, is_negated=False)

    def test_date_only_restatement_joins_the_only_completed_visit_that_day(self):
        from pathway_generator.projection import _merge_same_slot_bookings
        groups = [[self.fact("appointment", "planned", "message", "2026-05-03")],
                  [self.fact("appointment", "completed", "visit", "2026-05-03T10:00:00+03:00")]]
        self.assertEqual(len(_merge_same_slot_bookings(groups)), 1)

    def test_two_completed_visits_that_day_leave_it_alone(self):
        from pathway_generator.projection import _merge_same_slot_bookings
        groups = [[self.fact("appointment", "planned", "message", "2026-05-03")],
                  [self.fact("appointment", "completed", "visit-1", "2026-05-03T10:00:00+03:00")],
                  [self.fact("appointment", "completed", "visit-2", "2026-05-03T14:00:00+03:00")]]
        self.assertEqual(len(_merge_same_slot_bookings(groups)), 3)


class PastPlanTests(unittest.TestCase):
    def test_old_plans_followed_by_later_care_are_earlier_plans(self):
        from pathway_generator.patient_content import retire_past_plans
        events = [
            {"event_id": "a", "status": "planned", "planned_time": {"value": "2025-10-05"}, "occurred_time": {}, "waiting": []},
            {"event_id": "b", "status": "completed", "occurred_time": {"value": "2025-11-01T10:00:00+02:00"}, "planned_time": {}},
            {"event_id": "c", "status": "planned", "planned_time": {"value": "2026-09-01"}, "occurred_time": {}, "waiting": []},
        ]
        step_time = lambda event: (0, (event.get("occurred_time") or {}).get("value") or (event.get("planned_time") or {}).get("value"), 0, event["event_id"])
        retire_past_plans(events, step_time, "2026-03-05T09:15:00+02:00")
        self.assertEqual([event["status"] for event in events], ["past_plan", "completed", "planned"])


class NamedRecapFoldTests(unittest.TestCase):
    def report(self, kind, key, time, texts, title="Chest X-ray report"):
        facts = [{"fact_id": f"{key}-{i}", "text": text, "activity_name": "Chest imaging"} for i, text in enumerate(texts)]
        return {"kind": kind, "report_id": key, "source_keys": [key], "identity": [key], "time": time,
                "meta": {"documentType": title}, "result_facts": facts,
                "rows": [({"id": key + "-act", "track_id": "lungs"}, fact) for fact in facts], "related_messages": []}

    def test_recap_of_an_existing_report_is_attached_not_listed(self):
        from pathway_generator.report_association import _fold_named_recaps
        formal = self.report("formal_report", "xray", "2026-05-03T10:00:00+03:00", ["The chest radiograph showed no pneumothorax."])
        recap = self.report("clinical_recap", "consult", "2026-05-03T15:00:00+03:00", ["The X-ray showed no pneumothorax."], title="Consult note")
        kept = _fold_named_recaps([formal, recap])
        self.assertEqual([item["report_id"] for item in kept], ["xray"])
        self.assertEqual(kept[0]["related_messages"][0]["source_keys"], ["consult"])

    def test_conflicting_or_unmatched_recap_stays_visible(self):
        from pathway_generator.report_association import _fold_named_recaps
        formal = self.report("formal_report", "xray", "2026-05-03T10:00:00+03:00", ["The chest radiograph showed no pneumothorax."])
        conflict = self.report("clinical_recap", "c1", "2026-05-03T15:00:00+03:00", ["The X-ray showed pneumothorax."], title="Note")
        other = self.report("clinical_recap", "c2", "2026-05-03T15:00:00+03:00", ["Spirometry was normal."], title="Note")
        self.assertEqual(len(_fold_named_recaps([formal, conflict, other])), 3)


class ArrangementConditionTests(unittest.TestCase):
    def test_call_condition_retires_after_the_call_but_safety_advice_stays(self):
        from pathway_generator.patient_content import retire_arrangement_conditions
        facts = {"f1": {"status": "conditional"}, "f2": {"status": "conditional"}}
        events = [
            {"event_id": "msg", "kind": "message", "status": "recorded", "occurred_time": {"value": "2026-05-01T12:00:00+03:00"},
             "planned_time": {}, "historical_plan_details": [],
             "actions": [{"text": "If no call has come by 11:00, request a callback.", "fact_ids": ["f1"]},
                         {"text": "Contact the clinic if your symptoms get worse.", "fact_ids": ["f2"]}]},
            {"event_id": "call", "kind": "contact", "status": "completed", "occurred_time": {"value": "2026-05-05T10:30:00+03:00"},
             "planned_time": {}, "actions": []},
        ]
        step_time = lambda event: (0, event["occurred_time"]["value"], 0, event["event_id"])
        retire_arrangement_conditions(events, step_time, facts)
        self.assertEqual([item["text"] for item in events[0]["actions"]], ["Contact the clinic if your symptoms get worse."])
        self.assertEqual(len(events[0]["historical_plan_details"]), 1)


class MessageTitleTests(unittest.TestCase):
    def test_message_step_title_says_it_is_a_message(self):
        from pathway_generator.patient_content import message_title
        self.assertEqual(message_title({"kind": "message", "title": "Influenza A test result"}), "Message: influenza A test result")
        self.assertEqual(message_title({"kind": "message", "title": "HbA1c result"}), "Message: HbA1c result")
        self.assertEqual(message_title({"kind": "message", "title": "Message from the nurse"}), "Message from the nurse")
        self.assertEqual(message_title({"kind": "result", "title": "Influenza A test result"}), "Influenza A test result")


class EndedInstructionTests(unittest.TestCase):
    def test_instruction_with_a_past_end_date_is_marked_ended(self):
        from pathway_generator.patient_content import mark_ended_instructions
        text = "Take one tablet if needed. This instruction applies only from 4 February 2026 at 13:00 until 6 February 2026 at 23:59."
        ended = {"event_id": "a", "actions": [{"text": text}]}
        current = {"event_id": "b", "actions": [{"text": text}]}
        open_ended = {"event_id": "c", "actions": [{"text": "Rest and drink plenty of fluids."}]}
        mark_ended_instructions([ended, open_ended], "2026-02-10T10:27:00+02:00")
        mark_ended_instructions([current], "2026-02-05T09:00:00+02:00")
        self.assertEqual(ended["instruction_ended_at"], "2026-02-06T23:59:00+02:00")
        self.assertNotIn("instruction_ended_at", current)
        self.assertNotIn("instruction_ended_at", open_ended)


class WaitingDedupeTests(unittest.TestCase):
    def test_two_restatements_of_the_same_call_window_show_once(self):
        from pathway_generator.patient_content import dedupe_same_time_waiting
        event = {"waiting": [
            {"text": "You are waiting for the nurse to call on 10 February between 10:00 and 11:00."},
            {"text": "Please wait for the nurse's follow-up call on 10 February at 10:00-11:00."},
            {"text": "You are waiting for the test result."},
            {"text": "You are waiting for the doctor on 12 February at 09:00."},
        ]}
        dedupe_same_time_waiting([event])
        self.assertEqual([item["text"][:30] for item in event["waiting"]],
                         ["You are waiting for the nurse ", "You are waiting for the test r", "You are waiting for the doctor"])
