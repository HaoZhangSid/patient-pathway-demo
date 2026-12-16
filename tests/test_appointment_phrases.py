"""预约和电话的“状态加句式”：只读结构化字段，时态按此刻状态选择，中文用固定句式。"""
import unittest

from pathway_generator.appointment_phrases import (arrangement_name, arrangement_state, fixed_translation,
                                                   phrase_lines, restates_arrangement)
from pathway_generator.patient_content import apply_arrangement_phrases


def call_activity(status="planned", fact_status="booked"):
    details = [{"name": name, "value": value} for name, value in (
        ("arrangementId", "follow-up"), ("serviceType", "nurse_follow_up"), ("contactMode", "phone"),
        ("location", "Telephone"))]
    return {"id": "act-call", "status": status, "facts": [
        {"fact_id": "fact-booking", "fact_type": "appointment", "status": fact_status, "details": details,
         "scheduled_start": "2026-02-10T10:00:00+02:00", "scheduled_end": "2026-02-10T11:00:00+02:00"},
        {"fact_id": "fact-message", "fact_type": "appointment", "status": "planned",
         "text": "A nurse will call you on 10 February 2026 between 10:00 and 11:00."},
    ]}


def visit_activity():
    details = [{"name": name, "value": value} for name, value in (
        ("arrangementId", "doctor"), ("serviceType", "physician_assessment"), ("contactMode", "in_person"),
        ("location", "North Health Centre, main entrance A, ground-floor reception, respiratory desk R"))]
    return {"id": "act-visit", "status": "booked", "facts": [
        {"fact_id": "fact-visit", "fact_type": "appointment", "status": "booked", "details": details,
         "scheduled_start": "2026-02-04T09:20:00+02:00", "arrival_time": "2026-02-04T09:10:00+02:00"}]}


class AppointmentPhraseTests(unittest.TestCase):
    def test_tense_comes_from_state_at_view_time(self):
        before = arrangement_state(call_activity(), "2026-02-04T12:45:00+02:00")
        after_window = arrangement_state(call_activity(), "2026-02-10T11:30:00+02:00")
        done = arrangement_state(call_activity(status="completed"), "2026-02-10T10:27:00+02:00")
        self.assertEqual([before["status"], after_window["status"], done["status"]],
                         ["planned", "unconfirmed", "completed"])
        lines = phrase_lines(before)
        self.assertEqual(lines["status"], ["Nurse follow-up call, Tuesday 10 February 2026, 10:00–11:00: booked."])
        self.assertEqual(lines["actions"], ["A nurse will call you. You do not need to travel."])
        self.assertEqual(phrase_lines(done)["status"],
                         ["Nurse follow-up call, Tuesday 10 February 2026, 10:00–11:00: completed."])
        self.assertEqual(phrase_lines(done)["actions"], [])
        # 一个预约生成句式后，各种状态的中文都有固定译文（通知里保存的是发布当时的说法）。
        self.assertEqual(fixed_translation(lines["status"][0], "zh"),
                         "护士随访电话，2026年2月10日星期二 10:00–11:00：已预约。")
        self.assertEqual(fixed_translation("Nurse follow-up call", "zh"), "护士随访电话")

    def test_in_person_visit_shows_arrival_and_place_only_while_planned(self):
        planned = phrase_lines(arrangement_state(visit_activity(), "2026-02-04T08:30:00+02:00"))
        self.assertEqual(planned["actions"][0], "Please arrive at 09:10.")
        self.assertIn("Place: North Health Centre, main entrance A", planned["actions"][1])
        self.assertEqual(fixed_translation(planned["actions"][1], "zh"),
                         "地点：北部健康中心（North Health Centre），主入口 A，一楼接待处，呼吸科服务台 R。")
        visit = visit_activity()
        visit["status"] = "completed"
        done = phrase_lines(arrangement_state(visit, "2026-02-04T12:00:00+02:00"))
        self.assertEqual(done["actions"], [])
        self.assertTrue(done["details"][0].startswith("Place: North Health Centre"))
        self.assertEqual(arrangement_name(visit), "Doctor's appointment")

    def test_notification_body_uses_fixed_translation_sentence_by_sentence(self):
        # 通知正文是几句句式拼起来的，整段也用固定译文，名称和地点与页面一致，不送机器翻译。
        from pathway_generator.appointment_phrases import notification_text
        visit = visit_activity()
        visit["status"] = "completed"
        name, body = notification_text(arrangement_state(visit, "2026-02-04T12:00:00+02:00"))
        self.assertEqual(name, "Doctor's appointment")
        self.assertEqual(fixed_translation(body, "zh"),
                         "看医生，2026年2月4日星期三 09:20：已完成。"
                         "地点：北部健康中心（North Health Centre），主入口 A，一楼接待处，呼吸科服务台 R。")
        self.assertIsNone(fixed_translation("Doctor's appointment was completed. Bring your card.", "zh"))

    def test_place_glossary_unifies_floor_wording(self):
        from pathway_generator.content_translation import apply_place_glossary
        self.assertEqual(apply_place_glossary("前往同一栋楼的底层采样接待处。", "zh"), "前往同一栋楼的一楼采样接待处。")
        self.assertEqual(apply_place_glossary("主入口 A，底层接待处，呼吸道服务台R。", "zh"),
                         "主入口 A，一楼接待处，呼吸科服务台 R。")

    def test_fasting_requirement_follows_structured_field_and_tense(self):
        visit = visit_activity()
        visit["facts"][0]["details"].append({"name": "fasting", "value": "not_required"})
        planned = phrase_lines(arrangement_state(visit, "2026-02-04T08:30:00+02:00"))
        self.assertIn("You do not need to fast before this appointment.", planned["actions"])
        self.assertEqual(fixed_translation("You do not need to fast before this appointment.", "zh"), "这次预约前不需要空腹。")
        visit["status"] = "completed"
        done = phrase_lines(arrangement_state(visit, "2026-02-04T12:00:00+02:00"))
        self.assertIn("No fasting was needed for this appointment.", done["details"])
        visit["facts"][0]["details"][-1]["value"] = "maybe"
        self.assertFalse(any("fast" in line for line in phrase_lines(arrangement_state(visit, "2026-02-04T12:00:00+02:00"))["details"]))
        call = phrase_lines(arrangement_state(call_activity(), "2026-02-04T12:45:00+02:00"))
        self.assertFalse(any("fast" in line for part in call.values() for line in part))

    def test_unknown_service_keeps_existing_display(self):
        activity = call_activity()
        activity["facts"][0]["details"] = [row for row in activity["facts"][0]["details"] if row["name"] != "serviceType"]
        self.assertIsNone(arrangement_state(activity, "2026-02-04T12:45:00+02:00"))
        self.assertIsNone(arrangement_name(activity))

    def test_stale_sentence_is_replaced_by_current_state(self):
        view = {"tracks": [{"activities": [call_activity(status="completed")]}]}
        events = [
            {"kind": "message", "title": "Message", "fact_ids": ["fact-message"],
             "claims": [{"text": "A nurse will call you on 10 February 2026 between 10:00 and 11:00.",
                         "fact_ids": ["fact-message"]},
                        {"text": "You do not need antibiotics.", "fact_ids": ["fact-other"]}],
             "actions": [], "detail_sections": []},
            {"kind": "contact", "title": "Influenza recovery follow-up", "fact_ids": ["fact-booking"],
             "claims": [], "actions": [], "detail_sections": [
                 {"text": "The responsible party for this appointment is not specified.", "fact_ids": ["fact-booking"]}]},
        ]
        apply_arrangement_phrases(events, view, "2026-02-10T10:27:00+02:00")
        message, call = events
        self.assertEqual([item["text"] for item in message["claims"]], [
            "Nurse follow-up call, Tuesday 10 February 2026, 10:00–11:00: completed.", "You do not need antibiotics."])
        self.assertEqual(message["title"], "Message")
        # 步骤名由 apply_step_names 按名称表统一起（见 test_step_names），句式这里不改标题。
        self.assertEqual(call["title"], "Influenza recovery follow-up")
        self.assertEqual([item["text"] for item in call["detail_sections"]],
                         ["Nurse follow-up call, Tuesday 10 February 2026, 10:00–11:00: completed."])

    def test_restatement_detection(self):
        state = arrangement_state(visit_activity(), "2026-02-04T08:30:00+02:00")
        self.assertTrue(restates_arrangement("You have a booked slot to give a sample after your assessment."))
        self.assertTrue(restates_arrangement("The appointment was at North Health Centre, main entrance A, "
                                             "ground-floor reception, respiratory desk R.", state))
        self.assertFalse(restates_arrangement("The booked clinician is general practitioner Dr Matti Korhonen.", state))
        self.assertFalse(restates_arrangement("No further appointment is arranged.", state))


if __name__ == "__main__":
    unittest.main()
