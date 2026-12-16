"""R5 History：已批准事件内容的安全投影和旧快照兼容。"""
import asyncio
import copy
import unittest

from pathway_generator.patient_content import (
    build_patient_history_projection,
    refresh_published_fulfillment_relations,
)
from pathway_generator.patient_content_integration import (
    approve_patient_content_candidate,
    build_patient_content_candidate,
)
from pathway_generator.store import Store

from test_patient_events import fact, source


def approved_content(patient_id="patient-1", rows=None, sources=None, **kwargs):
    rows = rows or []
    sources = sources or []
    candidate, _ = asyncio.run(build_patient_content_candidate(patient_id, rows, sources, **kwargs))
    content = candidate["patient_content"]
    for item in content["copy_by_event_id"].values():
        item["copy_status"] = "approved"
    return content


class PatientHistoryProjectionTests(unittest.TestCase):
    def test_partially_hidden_event_title_matches_the_reviewed_title_or_its_summary(self):
        from types import SimpleNamespace
        from pathway_generator.patient_content import _visible_title
        event = SimpleNamespace(kind="result")
        facts = {
            "order": {"patient_title": "HbA1c test", "activity_name": "HbA1c monitoring"},
            "foot": {"activity_name": "Foot protective sensation screen"},
            "spouse": {"patient_title": "Living arrangements"},
        }
        visible = ["order", "foot"]
        # 审核标题对应可见事实：保留，不被排序在前的检查医嘱替换。
        self.assertEqual(_visible_title(event, visible, facts, "Foot protective sensation screen", ["foot"]),
                         "Foot protective sensation screen")
        # 审核标题不对应可见事实时，跟随卡片摘要所依据的事实，而不是第一条事实。
        self.assertEqual(_visible_title(event, visible, facts, "Diabetes visit", ["foot"]),
                         "Foot protective sensation screen")
        # 审核标题只对应隐藏事实时不能泄露。
        self.assertEqual(_visible_title(event, visible, facts, "Living arrangements", []), "HbA1c test")

    def test_same_booking_from_two_records_is_read_once_with_both_facts_kept(self):
        from pathway_generator.patient_content import _drop_restated_copy
        item = lambda text, fact_id: {"text": text, "fact_ids": [fact_id], "source_revision_refs": [{"source_key": fact_id}]}
        merged = {"title": "Blood and urine collection", "claims": [], "detail_sections": [
            item("No fasting was requested for these ordered tests.", "booking-fasting")],
            "actions": [
                item("Attend blood and spot-urine collection on 4 March 2025 at 09:50. Check in at 09:40 at the "
                     "Specialist Outpatient Centre, entrance B, ground-floor sampling reception. Bring identification "
                     "and your glucose meter; no fasting was requested for these ordered tests.", "note-booking"),
                item("Blood and spot-urine samples are booked for 4 March at 09:50. Go to the ground-floor sampling "
                     "reception at the Specialist Outpatient Centre, entrance B.", "booking"),
                item("Check in at 09:40.", "booking-arrival"),
                item("Bring identification and your glucose meter.", "booking-bring"),
            ]}
        index = {fact_id: {"explicit_id": None if fact_id == "note-booking" else "labs"}
                 for fact_id in ("note-booking", "booking", "booking-arrival", "booking-bring", "booking-fasting")}
        _drop_restated_copy(merged, index)

        self.assertEqual([row["text"] for row in merged["actions"]], [
            "Blood and spot-urine samples are booked for 4 March at 09:50. Go to the ground-floor sampling "
            "reception at the Specialist Outpatient Centre, entrance B.",
            "Check in at 09:40.", "Bring identification and your glucose meter."])
        shown_facts = {fact_id for field in ("actions", "detail_sections") for row in merged[field] for fact_id in row["fact_ids"]}
        self.assertEqual(shown_facts, set(index))
        self.assertEqual(merged["detail_sections"][0]["text"], "No fasting was requested for these ordered tests.")

    def test_restated_copy_keeps_a_sentence_with_a_different_time_or_negation(self):
        from pathway_generator.patient_content import _drop_restated_copy
        merged = {"title": "Nurse call", "claims": [], "detail_sections": [], "actions": [
            {"text": "The nurse will call you at 10:00.", "fact_ids": ["a"]},
            {"text": "The nurse will call you at 11:00.", "fact_ids": ["b"]},
            {"text": "Fasting is needed before the nurse call.", "fact_ids": ["c"]},
            {"text": "No fasting is needed before the nurse call.", "fact_ids": ["d"]},
        ]}
        _drop_restated_copy(merged, {})
        self.assertEqual(len(merged["actions"]), 4)

    def test_projection_hides_source_only_background_but_keeps_the_visit_facts(self):
        src = source("triage")
        transport_src = source("transfer", clinical="2025-10-05T10:30:00+03:00")
        work_src = source("work-review", clinical="2025-10-19T11:00:00+03:00")
        rows = [
            fact(src, "diabetes", fact_type="diagnosis", activity_type="diagnosis",
                 activity_name="Type 1 diabetes", status="active", phase="ongoing",
                 patient_use="source_only", text="The patient has type 1 diabetes."),
            fact(src, "spouse", activity_name="Social background", status="reported",
                 phase="ongoing",
                 text="She lives with her spouse and works in school catering, where she stands for much of her shift."),
            fact(src, "reason", fact_type="symptom", activity_type="contact",
                 activity_name="New foot problem", text="A new foot wound was reported."),
            fact(src, "booking", fact_type="appointment", activity_type="contact",
                 activity_name="Urgent assessment", status="booked",
                 scheduled_start="2025-10-05T10:05:00+03:00",
                 text="An urgent assessment was booked."),
            fact(src, "preparation", fact_type="instruction", activity_type="contact",
                 activity_name="Appointment preparation", status="planned",
                 patient_action=True, responsible_party="patient",
                 text="Bring your medicine list, insulin pump and glucose meter."),
            fact(transport_src, "transport", fact_type="instruction", activity_type="contact",
                 activity_name="Transport to hospital", status="planned", phase="assessment",
                 responsible_party="caregiver", patient_use="detail",
                 text="Your spouse agreed to drive you directly to the emergency department."),
            fact(work_src, "work-restriction", fact_type="instruction", activity_type="care",
                 activity_name="Work restriction", status="active", phase="recovery",
                 patient_action=True, responsible_party="patient", patient_use="action",
                 text="Do not return to prolonged-standing catering duties before wound reassessment."),
        ]
        content = approved_content(rows=rows, sources=[src, transport_src, work_src])
        view = {"tracks": [{"id": "foot", "activities": [{
            "id": "activity-triage", "facts": [row.model_dump(mode="json") for row in rows[:5]]
        }, {
            "id": "activity-transfer", "facts": [rows[5].model_dump(mode="json")]
        }, {
            "id": "activity-work-review", "facts": [rows[6].model_dump(mode="json")]
        }]}], "patient_content": content}

        projection = build_patient_history_projection(view)
        event = next(item for item in projection["events"] if "reason" in item["fact_ids"])
        visible_ids = set(event["fact_ids"])
        visible_text = " ".join(item.get("text") or item.get("reason") or "" for key in (
            "claims", "actions", "waiting", "changes", "detail_sections", "missing_fields"
        ) for item in event[key])

        self.assertNotIn("diabetes", visible_ids)
        self.assertNotIn("spouse", visible_ids)
        self.assertIn("reason", visible_ids)
        # 分诊记录里约好的评估及其准备事项是另一项安排，单独成为一张卡片。
        booking_event = next(item for item in projection["events"] if "booking" in item["fact_ids"])
        self.assertTrue({"booking", "preparation"}.issubset(set(booking_event["fact_ids"])))
        self.assertNotIn("booking", visible_ids)
        self.assertNotIn("lives with her spouse", visible_text)
        self.assertNotIn("school catering", visible_text.casefold())
        self.assertNotIn("type 1 diabetes", visible_text.casefold())
        self.assertEqual(event["legacy_detail_route"], {"type": "activity", "activityId": "activity-triage"})

        transport_event = next(item for item in projection["events"] if "transport" in item["fact_ids"])
        transport_text = " ".join(item.get("text") or "" for key in (
            "claims", "actions", "waiting", "changes", "detail_sections", "missing_fields"
        ) for item in transport_event[key])
        self.assertIn("Your spouse agreed to drive you directly to the emergency department.", transport_text)
        self.assertEqual(transport_event["legacy_detail_route"], {
            "type": "activity", "activityId": "activity-transfer"
        })

        work_event = next(item for item in projection["events"] if "work-restriction" in item["fact_ids"])
        work_text = " ".join(item.get("text") or "" for key in (
            "claims", "actions", "waiting", "changes", "detail_sections", "missing_fields"
        ) for item in work_event[key])
        self.assertIn("Do not return to prolonged-standing catering duties before wound reassessment.", work_text)
        self.assertEqual(work_event["legacy_detail_route"], {
            "type": "activity", "activityId": "activity-work-review"
        })

    def test_source_only_event_is_not_rendered(self):
        src = source("social-background")
        row = fact(src, "spouse", activity_name="Social background", status="reported",
                   phase="ongoing", text="The patient lives with her spouse.")
        content = approved_content(rows=[row], sources=[src])

        projection = build_patient_history_projection({
            "tracks": [{"id": "general", "activities": [{
                "id": "social", "facts": [row.model_dump(mode="json")]
            }]}],
            "patient_content": content,
        })

        self.assertEqual(projection["events"], [])

    def test_patient_history_omits_internal_missing_slot_codes_but_keeps_plain_explanations(self):
        src = source("appointment")
        row = fact(src, "appointment", fact_type="appointment", activity_type="contact",
                   activity_name="Urgent assessment", status="booked",
                   scheduled_start="2025-10-06T10:05:00+03:00",
                   text="An urgent assessment was booked.", patient_action=True,
                   responsible_party="patient")
        content = approved_content(rows=[row], sources=[src])
        event_id = next(iter(content["events_by_id"]))
        content["copy_by_event_id"][event_id]["missing_fields"] = [
            {"field": "preparation", "reason": "not_recorded", "fact_ids": [], "visibility": "detail"},
            {"field": "responsibility", "reason": "scope_not_recorded", "fact_ids": [], "visibility": "detail"},
            {"field": "next_contact", "reason": "The record does not say who will contact you.",
             "fact_ids": ["appointment"], "visibility": "detail"},
            {"field": "private_note", "reason": "This note is for the care team.",
             "fact_ids": ["appointment"], "visibility": "source_only"},
        ]
        original_reasons = [item["reason"] for item in content["copy_by_event_id"][event_id]["missing_fields"]]
        view = {"tracks": [{"id": "foot", "activities": [{
            "id": "activity-appointment", "facts": [row.model_dump(mode="json")]
        }]}], "patient_content": content}

        projection = build_patient_history_projection(view)
        event = projection["events"][0]

        self.assertEqual(event["missing_fields"], [{
            "field": "next_contact", "reason": "The record does not say who will contact you.",
            "fact_ids": ["appointment"], "visibility": "detail",
        }])
        self.assertNotIn("not_recorded", str(projection))
        self.assertNotIn("scope_not_recorded", str(projection))
        self.assertEqual([item["reason"] for item in content["copy_by_event_id"][event_id]["missing_fields"]],
                         original_reasons)

    def test_projection_keeps_event_order_precision_sources_and_unique_route(self):
        src = source("phone")
        rows = [
            fact(src, "reason", fact_type="symptom", activity_type="contact",
                 text="A new foot wound was reported.", occurred_at="2025-10-05"),
            fact(src, "plan", fact_type="appointment", activity_type="contact",
                 explicit_id="appointment-1", status="booked",
                 scheduled_start="2025-10-06T10:05:00+03:00",
                 text="An urgent assessment was booked.", patient_action=True,
                 responsible_party="patient"),
        ]
        content = approved_content(rows=rows, sources=[src])
        view = {"tracks": [{"id": "foot", "activities": [{
            "id": "activity-phone", "facts": [row.model_dump(mode="json") for row in rows]
        }]}], "patient_content": content}
        before = copy.deepcopy(view)

        projection = build_patient_history_projection(view)

        self.assertEqual(projection["schema_version"], "patient-history-0.3")
        # 电话记录本身和电话中约好的评估是两件事（同一通电话里记录，时间相同）。
        self.assertEqual(len(projection["events"]), 2)
        self.assertIn(["reason"], [item["fact_ids"] for item in projection["events"]])
        event = next(item for item in projection["events"] if "plan" in item["fact_ids"])
        self.assertEqual(event["source_keys"], ["phone"])
        self.assertEqual(event["legacy_detail_route"], {"type": "activity", "activityId": "activity-phone"})
        self.assertEqual(event["planned_time"]["precision"], "instant")
        self.assertEqual(view, before)

    def test_projection_preserves_explicit_plan_closure_relation(self):
        plan = source("weekly-plan")
        closure = source("plan-closure", links=[{"relation": "closes-plan", "recordKey": "weekly-plan"}])
        rows = [
            fact(plan, "weekly-plan-fact", fact_type="work_plan", activity_type="care",
                 status="active", patient_action=True, responsible_party="patient",
                 text="Continue the recorded dressing plan for now."),
            fact(closure, "closure-fact", fact_type="care_transition", activity_type="care",
                 status="stopped", text="The temporary dressing service ended. Type 1 diabetes care continues.",
                 occurred_at="2025-11-14T09:20:00+02:00"),
            fact(closure, "continuing-condition", fact_type="context", activity_type="diagnosis",
                 status="active", phase="ongoing", text="Type 1 diabetes care continues."),
        ]
        content = approved_content(rows=rows, sources=[plan, closure])
        tracks = [{"activities": [{"facts": [row.model_dump(mode="json") for row in rows]}]}]

        projection = build_patient_history_projection({"patient_content": content, "tracks": tracks})

        plan_event = next(event for event in projection["events"] if "weekly-plan-fact" in event["fact_ids"])
        closure_event = next(event for event in projection["events"] if "closure-fact" in event["fact_ids"])
        self.assertEqual(plan_event["status"], "ended")
        self.assertEqual(plan_event["status_label"], "Ended")
        self.assertEqual(plan_event["actions"], [])
        self.assertEqual([item["text"] for item in plan_event["historical_plan_details"]],
                         ["Continue the recorded dressing plan for now."])
        self.assertEqual(closure_event["status"], "ended")
        self.assertEqual(len(closure_event["relations"]), 1)
        self.assertEqual(closure_event["relations"][0]["kind"], "closes-plan")
        self.assertEqual(closure_event["relations"][0]["target_event_id"], plan_event["event_id"])
        self.assertEqual(closure_event["relations"][0]["evidence_fact_ids"], ["closure-fact"])
        self.assertTrue(any("Type 1 diabetes care continues" in item["text"]
                            for item in closure_event["claims"]))

    def test_fulfilled_sample_arrangement_closes_its_exact_original_booking(self):
        original = source(
            "sample-original", record_id="ARR-sample", clinical="2026-02-04T09:28:00+02:00",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "flu-sample",
                            "kind": "appointment", "status": "booked"})
        fulfilled = source(
            "sample-fulfilled", record_id="ARR-sample", clinical="2026-02-04T09:28:00+02:00",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "flu-sample",
                            "kind": "appointment", "status": "fulfilled",
                            "completionSourceId": "specimen", "completionRevisionId": "original",
                            "completionQuote": "Nasopharyngeal secretion was collected at 09:47 on 4 February 2026.",
                            "completionEvidenceClinicalTime": "2026-02-04T09:47:00+02:00"},
            revision="fulfilled")
        specimen = source("specimen", record_id="DOC-specimen", clinical="2026-02-04T09:47:00+02:00",
                          content="Nasopharyngeal secretion was collected at 09:47 on 4 February 2026.")
        booked = fact(original, "sample-booking", fact_type="appointment", activity_type="test",
                      activity_name="Nasopharyngeal sample collection", status="booked",
                      explicit_id="flu-sample", scheduled_start="2026-02-04T09:45:00+02:00",
                      patient_action=True, responsible_party="patient", text="Go to sample collection.")
        completed = fact(fulfilled, "sample-booking-fulfilled", fact_type="appointment", activity_type="test",
                         activity_name="Nasopharyngeal sample collection", status="completed",
                         explicit_id="flu-sample", scheduled_start="2026-02-04T09:45:00+02:00",
                         patient_action=False, text="The sample collection appointment was fulfilled.",
                         evidence_quotes=["Nasopharyngeal secretion was collected at 09:47 on 4 February 2026."])
        collected = fact(specimen, "sample-collected", fact_type="procedure", activity_type="test",
                         activity_name="Nasopharyngeal specimen collection", status="completed",
                         text="Nasopharyngeal secretion was collected at 09:47 on 4 February 2026.",
                         occurred_at="2026-02-04T09:47:00+02:00")
        content = approved_content(rows=[booked, completed, collected], sources=[original, fulfilled, specimen])
        tracks = [{"activities": [{"facts": [booked.model_dump(mode="json"),
                                                  completed.model_dump(mode="json"),
                                                  collected.model_dump(mode="json")]}]}]

        projection = build_patient_history_projection({"patient_content": content, "tracks": tracks})

        booking_event = next(event for event in projection["events"] if "sample-booking" in event["fact_ids"])
        self.assertEqual(booking_event["status"], "ended")
        self.assertEqual(booking_event["actions"], [])
        self.assertEqual([item["text"] for item in booking_event["historical_plan_details"]],
                         ["Go to sample collection."])

    def test_visit_note_named_by_completion_source_becomes_one_completed_step(self):
        # 医院预约记录指明某份就诊记录完成了这次预约；被引用的是就诊原因（患者自述），
        # 就诊记录本身是“已记录”。患者应看到一张以就诊为主体的“已完成”卡片。
        booking_source = source(
            "physician-fulfilled", record_id="ARR-physician", clinical="2026-02-04T09:20:00+02:00",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "flu-physician",
                            "kind": "appointment", "status": "fulfilled",
                            "completionSourceId": "visit",
                            "completionQuote": "Reason for visit: Acute fever."},
            revision="fulfilled")
        visit_source = source("visit", record_id="DOC-visit", clinical="2026-02-04T09:20:00+02:00",
                              content="Reason for visit: Acute fever.\nAssessment: Influenza A is suspected.")
        booking = fact(booking_source, "physician-booking", fact_type="appointment", activity_type="contact",
                       activity_name="Physician assessment", status="completed", explicit_id="flu-physician",
                       scheduled_start="2026-02-04T09:20:00+02:00", text="The physician assessment took place.")
        reason = fact(visit_source, "visit-reason", fact_type="symptom", activity_type="contact",
                      activity_name="Reason for visit", status="reported", text="Acute fever.",
                      evidence_quotes=["Reason for visit: Acute fever."])
        assessment = fact(visit_source, "visit-assessment", fact_type="diagnosis", activity_type="contact",
                          activity_name="Assessment", status="suspected", text="Influenza A is suspected.",
                          evidence_quotes=["Assessment: Influenza A is suspected."])
        content = approved_content(rows=[booking, reason, assessment], sources=[booking_source, visit_source])
        tracks = [{"activities": [{"facts": [row.model_dump(mode="json") for row in (booking, reason, assessment)]}]}]

        projection = build_patient_history_projection({"patient_content": content, "tracks": tracks})

        self.assertEqual(len(projection["events"]), 1)
        step = projection["events"][0]
        self.assertEqual(step["status"], "completed")
        self.assertEqual(len(step["member_event_ids"]), 2)
        self.assertEqual(set(step["fact_ids"]), {"physician-booking", "visit-reason", "visit-assessment"})

    def test_later_cancellation_is_shown_as_cancelled_not_ended(self):
        note = source("result-note", record_id="DOC-note", clinical="2026-02-04T12:25:00+02:00",
                      content="The nurse follow-up call was booked for 10 February at 10:00.")
        cancel = source(
            "cancel", record_id="ARR-follow-up", clinical="2026-02-04T13:05:00+02:00",
            links=[{"relation": "corroborates-same-arrangement", "recordKey": "result-note"}],
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "flu-follow-up",
                            "kind": "appointment", "status": "cancelled",
                            "content": "The nurse follow-up call was cancelled."},
            revision="cancelled")
        booked = fact(note, "follow-up-booked", fact_type="appointment", activity_type="contact",
                      activity_name="Nurse follow-up call", status="booked", explicit_id="flu-follow-up",
                      scheduled_start="2026-02-10T10:00:00+02:00", text="The nurse follow-up call was booked.")
        cancelled = fact(cancel, "follow-up-cancelled", fact_type="appointment", activity_type="contact",
                         activity_name="Nurse follow-up call", status="cancelled", explicit_id="flu-follow-up",
                         scheduled_start="2026-02-10T10:00:00+02:00", text="The nurse follow-up call was cancelled.",
                         evidence_quotes=["The nurse follow-up call was cancelled."])
        content = approved_content(rows=[booked, cancelled], sources=[note, cancel])
        tracks = [{"activities": [{"facts": [booked.model_dump(mode="json"), cancelled.model_dump(mode="json")]}]}]

        projection = build_patient_history_projection({"patient_content": content, "tracks": tracks})

        statuses = {event["status"] for event in projection["events"]}
        self.assertNotIn("ended", statuses)
        self.assertIn("cancelled", statuses)

    def test_completion_source_merges_the_booked_and_performed_sample_into_one_history_item(self):
        appointment_source = source(
            "physician-assessment", record_id="DOC-physician",
            content="The sample collection slot was booked for 09:45 on 4 February 2026.",
        )
        fulfilled_source = source(
            "sample-fulfilled", record_id="ARR-sample", clinical="2026-02-04T09:48:00+02:00",
            links=[{"relation": "corroborates-same-arrangement", "recordKey": "physician-assessment"}],
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "flu-sample",
                            "kind": "appointment", "status": "fulfilled",
                            "completionSourceId": "specimen",
                            "completionQuote": "Nasopharyngeal secretion was collected at 09:47 on 4 February 2026."},
            revision="fulfilled",
        )
        specimen_source = source(
            "specimen", record_id="DOC-specimen", clinical="2026-02-04T09:47:00+02:00",
            content="Nasopharyngeal secretion was collected at 09:47 on 4 February 2026.",
        )
        appointment = fact(
            appointment_source, "sample-booking", fact_type="appointment", activity_type="test",
            activity_name="Nasopharyngeal sample collection", status="booked", explicit_id="flu-sample",
            scheduled_start="2026-02-04T09:45:00+02:00", patient_action=True,
            responsible_party="patient", text="Go to sample collection.",
        )
        fulfilled = fact(
            fulfilled_source, "sample-booking-fulfilled", fact_type="appointment", activity_type="test",
            activity_name="Nasopharyngeal sample collection", status="completed", explicit_id="flu-sample",
            scheduled_start="2026-02-04T09:45:00+02:00", patient_action=False,
            text="The sample collection appointment was fulfilled.",
        )
        collected = fact(
            specimen_source, "sample-collected", fact_type="procedure", activity_type="test",
            activity_name="Nasopharyngeal specimen collection", status="performed",
            text="Nasopharyngeal secretion was collected at 09:47 on 4 February 2026.",
            occurred_at="2026-02-04T09:47:00+02:00",
        )
        content = approved_content(
            rows=[appointment, fulfilled, collected],
            sources=[appointment_source, fulfilled_source, specimen_source],
        )
        tracks = [{"activities": [{"facts": [
            appointment.model_dump(mode="json"), fulfilled.model_dump(mode="json"),
            collected.model_dump(mode="json"),
        ]}]}]

        fulfilled_event = next(event for event in content["events_by_id"].values()
                               if "sample-booking-fulfilled" in event["fact_ids"])
        collection_event = next(event for event in content["events_by_id"].values()
                                if "sample-collected" in event["fact_ids"])
        fulfillment = next(relation for relation in collection_event["relations"]
                           if relation["kind"] == "fulfills")
        self.assertEqual(fulfillment["target_event_id"], fulfilled_event["event_id"])
        self.assertEqual(fulfillment["evidence_fact_ids"], ["sample-collected"])

        old_content = copy.deepcopy(content)
        old_content["generation_versions"]["event_builder"] = "patient-events-0.7"
        for event in old_content["events_by_id"].values():
            event["relations"] = [relation for relation in event["relations"]
                                  if relation["kind"] != "fulfills"]
        view = {"patient_id": "patient-1", "as_of": "2026-02-04T10:00:00+02:00",
                "tracks": tracks, "patient_content": old_content}
        refreshed_view = refresh_published_fulfillment_relations(
            view, [appointment_source, fulfilled_source, specimen_source])
        self.assertIsNotNone(refreshed_view)
        self.assertEqual(view["patient_content"]["generation_versions"]["event_builder"], "patient-events-0.7")
        self.assertEqual(refreshed_view["patient_content"]["generation_versions"]["event_builder"],
                         "patient-events-0.10")

        projection = build_patient_history_projection(refreshed_view)
        sample_items = [event for event in projection["events"]
                        if {"sample-booking", "sample-booking-fulfilled", "sample-collected"}
                        .intersection(event["fact_ids"])]

        self.assertEqual(len(sample_items), 1)
        sample_item = sample_items[0]
        self.assertEqual(sample_item["status"], "completed")
        self.assertEqual(sample_item["occurred_time"]["value"], "2026-02-04T09:47:00+02:00")
        self.assertTrue({"sample-booking", "sample-booking-fulfilled", "sample-collected"}
                        .issubset(set(sample_item["fact_ids"])))
        self.assertEqual([item["text"] for item in sample_item["historical_plan_details"]],
                         ["Go to sample collection."])

    def test_completion_pointer_without_matching_source_quote_does_not_merge_events(self):
        booking = source(
            "sample-booking", record_id="ARR-sample",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "sample-1",
                            "kind": "appointment", "status": "fulfilled",
                            "completionSourceId": "specimen",
                            "completionQuote": "A specimen was collected at 10:00."},
        )
        specimen = source("specimen", record_id="DOC-specimen", clinical="2026-02-04T10:00:00+02:00",
                          content="A blood sample was collected at 10:00.")
        appointment = fact(booking, "sample-booking", fact_type="appointment", activity_type="test",
                           activity_name="Sample collection", status="completed", explicit_id="sample-1",
                           scheduled_start="2026-02-04T09:45:00+02:00", text="Sample collection was booked.")
        collected = fact(specimen, "sample-collected", fact_type="procedure", activity_type="test",
                         activity_name="Blood sample collection", status="performed",
                         text="A blood sample was collected at 10:00.", occurred_at="2026-02-04T10:00:00+02:00")
        content = approved_content(rows=[appointment, collected], sources=[booking, specimen])
        tracks = [{"activities": [{"facts": [appointment.model_dump(mode="json"),
                                                  collected.model_dump(mode="json")]}]}]
        content["generation_versions"]["event_builder"] = "patient-events-0.7"
        view = {"patient_id": "patient-1", "as_of": "2026-02-04T10:30:00+02:00",
                "tracks": tracks, "patient_content": content}
        refreshed_view = refresh_published_fulfillment_relations(view, [booking, specimen])
        self.assertIsNotNone(refreshed_view)

        projection = build_patient_history_projection(refreshed_view)
        matching_events = [event for event in projection["events"]
                           if {"sample-booking", "sample-collected"}.intersection(event["fact_ids"])]

        self.assertEqual(len(matching_events), 2)
        self.assertFalse(any(relation["kind"] == "fulfills"
                             for event in content["events_by_id"].values()
                             for relation in event["relations"]))

    def test_projection_marks_explicitly_cancelled_arrangement_as_cancelled(self):
        plan = source(
            "booking", record_id="ARR-cancel", clinical="2025-03-04T09:00:00+02:00",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "arr-cancel",
                            "kind": "appointment", "status": "booked"},
        )
        cancellation = source(
            "cancel", record_id="ARR-cancel", clinical="2025-03-03T09:00:00+02:00",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "arr-cancel",
                            "kind": "appointment", "status": "cancelled"},
        )
        plan_fact = fact(plan, "plan-fact", fact_type="appointment", activity_type="contact",
                         activity_name="Nurse review", status="booked", explicit_id="arr-cancel",
                         scheduled_start="2025-03-04T09:00:00+02:00", patient_action=True,
                         responsible_party="patient", text="Attend the nurse review.")
        cancellation_fact = fact(cancellation, "cancel-fact", fact_type="appointment", activity_type="contact",
                                  activity_name="Nurse review", status="cancelled", explicit_id="arr-cancel",
                                  text="The nurse review was cancelled.")
        content = approved_content(rows=[plan_fact, cancellation_fact], sources=[plan, cancellation])

        projection = build_patient_history_projection({
            "patient_content": content,
            "tracks": [{"activities": [{"facts": [
                plan_fact.model_dump(mode="json"), cancellation_fact.model_dump(mode="json")
            ]}]}],
        })

        plan_event = next(item for item in projection["events"] if "plan-fact" in item["fact_ids"])
        cancellation_event = next(item for item in projection["events"] if "cancel-fact" in item["fact_ids"])
        self.assertEqual(plan_event["status"], "cancelled")
        self.assertEqual(plan_event["actions"], [])
        self.assertEqual(cancellation_event["relations"][0]["kind"], "cancels")

    def test_completed_appointment_does_not_publish_its_previsit_action_as_current(self):
        src = source("sample-booking", record_id="ARR-sample",
                     source_payload={"recordType": "HospitalArrangement", "arrangementId": "sample-1",
                                     "kind": "appointment", "status": "fulfilled"})
        appointment = fact(src, "sample-appointment", fact_type="appointment", activity_type="test",
                           activity_name="Nasopharyngeal sample collection", status="completed",
                           explicit_id="sample-1", scheduled_start="2026-02-04T09:45:00+02:00",
                           patient_action=True, responsible_party="patient",
                           text="Go to the sampling reception for your booked sample collection.")
        content = approved_content(rows=[appointment], sources=[src])
        event_id = next(iter(content["events_by_id"]))
        event = content["events_by_id"][event_id]
        content["copy_by_event_id"][event_id]["actions"] = [{
            "text": "Go to the sampling reception for your booked sample collection.",
            "fact_ids": [appointment.fact_id], "source_revision_refs": event["source_refs"],
            "visibility": "detail",
        }]

        event = build_patient_history_projection({
            "patient_content": content,
            "tracks": [{"activities": [{"facts": [appointment.model_dump(mode="json")]}]}],
        })["events"][0]

        self.assertEqual(event["status"], "completed")
        self.assertEqual(event["actions"], [])
        self.assertEqual([item["text"] for item in event["historical_plan_details"]],
                         ["Go to the sampling reception for your booked sample collection."])

    def test_projection_marks_rescheduled_arrangement_as_cancelled(self):
        original = source(
            "booking", record_id="ARR-moved", clinical="2025-10-08T12:00:00+03:00",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "arr-moved",
                            "kind": "appointment", "status": "booked"},
        )
        moved = source(
            "moved", record_id="ARR-moved", clinical="2025-10-08T12:50:00+03:00",
            operation="reschedule", revision="moved",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "arr-moved",
                            "kind": "appointment", "status": "booked"},
        )
        old_fact = fact(original, "old-fact", fact_type="appointment", activity_type="contact",
                        activity_name="Wound review", status="booked", explicit_id="arr-moved",
                        scheduled_start="2025-10-10T10:00:00+03:00", patient_action=True,
                        responsible_party="patient", text="Attend the original wound review.")
        moved_fact = fact(moved, "moved-fact", fact_type="appointment", activity_type="contact",
                          activity_name="Wound review", status="booked", explicit_id="arr-moved",
                          scheduled_start="2025-10-10T14:00:00+03:00", text="The appointment moved to 14:00.")
        content = approved_content(rows=[old_fact, moved_fact], sources=[original, moved])

        projection = build_patient_history_projection({
            "patient_content": content,
            "tracks": [{"activities": [{"facts": [
                old_fact.model_dump(mode="json"), moved_fact.model_dump(mode="json")
            ]}]}],
        })

        old_event = next(item for item in projection["events"] if "old-fact" in item["fact_ids"])
        moved_event = next(item for item in projection["events"] if "moved-fact" in item["fact_ids"])
        self.assertEqual(old_event["status"], "cancelled")
        self.assertEqual(old_event["actions"], [])
        self.assertEqual(moved_event["relations"][0]["kind"], "replaces")

    def test_multi_activity_event_does_not_get_a_guessed_detail_route(self):
        src = source("mixed")
        rows = [
            fact(src, "one", fact_type="symptom", activity_type="contact", text="A symptom was recorded."),
            fact(src, "two", fact_type="instruction", activity_type="contact", patient_action=True,
                 responsible_party="patient", text="Bring your medicine list."),
        ]
        content = approved_content(rows=rows, sources=[src])
        view = {"tracks": [{"id": "one", "activities": [{"id": "a1", "facts": [rows[0].model_dump(mode="json")]},
                                                               {"id": "a2", "facts": [rows[1].model_dump(mode="json")]}
                                                              ]}],
                "patient_content": content}

        event = build_patient_history_projection(view)["events"][0]

        self.assertIsNone(event["legacy_detail_route"])
        self.assertEqual(event["fact_ids"], ["one", "two"])

    def test_old_snapshot_and_unapproved_content_fall_back(self):
        self.assertIsNone(build_patient_history_projection({"tracks": []}))
        src = source("draft")
        content = approved_content(rows=[fact(src, "fact", fact_type="symptom", activity_type="contact",
                                              text="A recorded fact.")], sources=[src])
        legacy = copy.deepcopy(content)
        for event_id, patient_copy in legacy["copy_by_event_id"].items():
            patient_copy.pop("summary", None)
            event = legacy["events_by_id"][event_id]
            patient_copy["claims"] = [{"text":"An earlier recorded fact.", "fact_ids":event["fact_ids"],
                                        "source_revision_refs":event["source_refs"], "visibility":"detail"}]
        legacy_projection = build_patient_history_projection({"patient_content": legacy})
        self.assertIsNotNone(legacy_projection)
        self.assertIsNone(legacy_projection["events"][0]["summary"])
        self.assertTrue(legacy_projection["events"][0]["claims"])
        for item in content["copy_by_event_id"].values():
            item["copy_status"] = "draft"
        self.assertIsNone(build_patient_history_projection({"patient_content": content}))

    def test_reviewed_summary_is_projected_as_the_single_patient_narrative(self):
        src = source("edited-summary")
        row = fact(src, "summary-fact", fact_type="result", activity_type="test", status="final",
                   text="MRI performed. No bone infection seen.")
        content = approved_content(rows=[row], sources=[src])
        event_id = next(iter(content["events_by_id"]))
        patient_copy = content["copy_by_event_id"][event_id]
        patient_copy["title"] = "Your foot scan result"
        patient_copy["claims"] = [{"text":"Old generated wording.", "fact_ids":[row.fact_id],
                                    "source_revision_refs":[content["events_by_id"][event_id]["source_refs"][0]],
                                    "visibility":"detail"}]
        patient_copy["summary"] = {"text":"The scan did not show a bone infection.",
                                    "fact_ids":[row.fact_id],
                                    "source_revision_refs":[content["events_by_id"][event_id]["source_refs"][0]],
                                    "visibility":"summary"}

        event = build_patient_history_projection({"patient_content":content})["events"][0]

        # 没有经医护亲手改过的标题按固定清单起名（检查结果一律叫 Test result），不沿用生成的名字。
        self.assertEqual(event["title"], "Test result")
        self.assertEqual(event["summary"]["text"], "The scan did not show a bone infection.")
        self.assertEqual(event["claims"], [])
        self.assertEqual(event["summary"]["fact_ids"], [row.fact_id])

    def test_cleared_reviewed_summary_does_not_create_an_empty_history_item(self):
        src = source("edited-empty-summary")
        row = fact(src, "summary-fact", fact_type="result", activity_type="test", status="final",
                   text="MRI performed. No bone infection seen.")
        content = approved_content(rows=[row], sources=[src])
        event_id = next(iter(content["events_by_id"]))
        patient_copy = content["copy_by_event_id"][event_id]
        patient_copy["title"] = "Foot scan"
        patient_copy["wording_edited"] = True

        events = build_patient_history_projection({"patient_content":content})["events"]

        self.assertEqual(events, [])

    def test_publish_conversion_requires_binding_and_marks_copies_approved(self):
        src = source("bound")
        candidate, _ = asyncio.run(build_patient_content_candidate(
            "patient-1", [fact(src, "fact", text="A recorded fact.")], [src],
            publication_base={"publication_id": "pub-1", "source_revision": 2},
            source_manifest_digest="manifest-1"))

        published = approve_patient_content_candidate(
            candidate, publication_base={"publication_id": "pub-1", "source_revision": 2},
            source_manifest_digest="manifest-1")

        self.assertTrue(all(item["copy_status"] == "approved"
                            for item in published["copy_by_event_id"].values()))
        with self.assertRaises(ValueError):
            approve_patient_content_candidate(
                candidate, publication_base={"publication_id": "other", "source_revision": 2},
                source_manifest_digest="manifest-1")

    def test_store_publication_keeps_approved_content_and_removes_candidate(self):
        store = Store(":memory:")
        store.bind_patients("patient-1", [{"systemId": "demo", "sourcePatientId": "local", "patientId": "patient-1"}])
        src = source("published")
        candidate, _ = asyncio.run(build_patient_content_candidate(
            "patient-1", [fact(src, "fact", text="A recorded fact.")], [src]))
        view = {"patient_id": "patient-1", "version": 0, "tracks": [],
                "source_state": {}, "patient_content_candidate": candidate}
        with store._transaction() as db:
            Store._publish_db(db, "patient-1", "proposal-1", 0, view, "2025-10-01T10:00:00+03:00")

        published = store.published_view("patient-1")
        self.assertNotIn("patient_content_candidate", published)
        self.assertEqual(published["patient_content"]["schema_version"], "patient-content-0.5")
        self.assertTrue(all(item["copy_status"] == "approved"
                            for item in published["patient_content"]["copy_by_event_id"].values()))


if __name__ == "__main__":
    unittest.main()
