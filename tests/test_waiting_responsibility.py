"""等待责任须对应当前事项和阶段，不能把旧准备当作结果联系。"""
from copy import deepcopy
import unittest

from pathway_generator.overview import build_overview


def fact(key, name, text, *, kind="work_plan", status="planned", source=None,
         episode="episode-foot", at="2026-11-01T10:00:00+02:00", owner="care_team",
         responsibility=None, **extra):
    return {
        "fact_id": f"fact-{key}", "source_key": source or f"source-{key}",
        "fact_type": kind, "activity_type": "test" if kind == "procedure" else "care",
        "activity_name": name, "text": text, "status": status,
        "episode_id": episode, "clinical_time": at,
        "responsible_party": owner, "responsibility_text": responsibility,
        **extra,
    }


def activity(key, facts, *, title=None, status=None, activity_type="care", **extra):
    return {
        "id": key, "title": title or facts[0]["activity_name"],
        "status": status or facts[0]["status"], "activity_type": activity_type,
        "phase": "investigation", "clinical_time": facts[0]["clinical_time"],
        "facts": facts, "source_keys": list(dict.fromkeys(f["source_key"] for f in facts)),
        **extra,
    }


def scan(*, completed=True, source="source-scan", episode="episode-foot"):
    status = "performed" if completed else "booked"
    recorded = fact(
        "scan", "Left-foot MRI", "The left-foot MRI was performed." if completed
        else "The left-foot MRI is booked for 11:00.", kind="procedure", status=status,
        source=source, episode=episode, at="2026-11-01T11:35:00+02:00", owner="unknown")
    return activity("scan", [recorded], activity_type="test",
                    planned_start=None if completed else "2026-11-01T11:00:00+02:00")


def view(*activities):
    return {"as_of": "2026-11-01T12:00:00+02:00", "tracks": [{
        "id": "foot", "current_stage": "investigation", "status": "active",
        "activities": list(activities),
    }]}


def assignment(key, name, wording, **extra):
    return activity(key, [fact(key, name, wording, responsibility=wording, **extra)])


def planned_wait():
    return {"sections": {"waiting": [{
        "activity_id": "scan", "track_id": "foot", "status": "booked", "bucket": "waiting",
        "scheduled_start": "2026-11-01T11:00:00+02:00",
        "patient_text": "Your MRI scan is booked for 11:00.",
        "fact_ids": ["fact-scan"], "source_keys": ["source-scan"],
    }]}}


def phone(key="call", name="MRI results call", wording="The doctor will call you about the MRI result."):
    recorded = assignment(
        key, name, wording, kind="appointment", status="booked",
        source_links=[{"recordKey": "source-scan", "relation": "based-on-order"}])
    recorded["activity_type"] = "contact"
    card = {
        "activity_id": key, "track_id": "foot", "activity_type": "contact",
        "status": "booked", "bucket": "scheduled", "scheduled_start": "2026-11-01T14:00:00+02:00",
        "patient_title": name, "patient_text": wording,
        "contact": {"mode": "phone", "who_contacts_whom": "The doctor will call you."},
        "source_keys": [f"source-{key}"], "fact_ids": [f"fact-{key}"],
    }
    return recorded, card


class WaitingResponsibilityTests(unittest.TestCase):
    def assert_unknown(self, waiting):
        self.assertIsNotNone(waiting)
        self.assertEqual(waiting["responsible_party"], "unknown")
        self.assertFalse(waiting.get("responsibility_fact_ids"))

    def test_completed_scan_does_not_repeat_its_wheelchair_transfer_as_result_responsibility(self):
        transfer = assignment(
            "transfer", "Left-foot MRI wheelchair transfer",
            "Ward staff will arrange for you to go to MRI in a wheelchair at 10:40.",
            source="source-scan")

        waiting = build_overview(view(scan(), transfer), {})["waiting"]

        self.assertEqual(waiting["kind"], "result")
        self.assert_unknown(waiting)
        self.assertNotIn("wheelchair", waiting["responsibility_text"])
        self.assertNotIn("fact-transfer", waiting["fact_ids"])

    def test_scan_safety_preparation_is_not_a_promise_to_explain_the_report(self):
        preparation = assignment(
            "safety", "Left-foot MRI safety screening",
            "The radiographer will complete the MRI metal and implant safety questionnaire before entry.",
            source="source-scan")

        waiting = build_overview(view(scan(), preparation), {})["waiting"]

        self.assert_unknown(waiting)
        self.assertNotIn("fact-safety", waiting["fact_ids"])

    def test_before_the_scan_its_explicit_transfer_plan_remains_available(self):
        transfer = assignment(
            "transfer", "Left-foot MRI wheelchair transfer",
            "Ward staff will arrange wheelchair transfer for the MRI at 10:40.",
            source="source-scan")

        waiting = build_overview(view(scan(completed=False), transfer), planned_wait())["waiting"]

        self.assertEqual(waiting["responsible_party"], "care_team")
        self.assertIn("wheelchair transfer", waiting["responsibility_text"])
        self.assertEqual(waiting["responsibility_fact_ids"], ["fact-transfer"])

    def test_result_review_plan_does_not_name_someone_to_book_an_unarranged_scan(self):
        requested = scan(completed=False)
        requested["status"] = "ordered"
        requested["planned_start"] = None
        requested["facts"][0].update(status="ordered", fact_type="order", text="The MRI has been requested.")
        review = assignment(
            "review", "Left-foot MRI result review", "The physician will explain the MRI result.",
            source="source-scan")

        waiting = build_overview(view(requested, review), {})["waiting"]

        self.assertEqual(waiting["kind"], "booking")
        self.assert_unknown(waiting)
        self.assertNotIn("fact-review", waiting["fact_ids"])

    def test_mixed_scan_activity_selects_result_review_instead_of_later_transfer_wording(self):
        mixed = scan()
        transfer = fact(
            "transfer", "Left-foot MRI transfer", "Ward staff will transfer you to MRI.",
            source="source-scan", at="2026-11-01T11:36:00+02:00",
            responsibility="Ward staff will transfer you to MRI.")
        review = fact(
            "review", "Left-foot MRI result review", "The ward doctor will review the MRI result.",
            source="source-scan", at="2026-11-01T10:00:00+02:00",
            responsibility="The ward doctor will review the MRI result.")
        mixed["facts"].extend([review, transfer])

        waiting = build_overview(view(mixed), {})["waiting"]

        self.assertEqual(waiting["responsible_party"], "care_team")
        self.assertEqual(waiting["responsibility_text"], "The ward doctor will review the MRI result.")
        self.assertEqual(waiting["responsibility_fact_ids"], ["fact-review"])

    def test_source_linked_result_contact_plan_can_predate_the_scan_completion(self):
        contact = assignment(
            "review", "Left-foot MRI result contact",
            "The physician will contact you about the MRI result.",
            at="2026-11-01T09:00:00+02:00",
            source_links=[{"recordKey": "source-scan", "relation": "based-on-order"}])

        waiting = build_overview(view(scan(), contact), {})["waiting"]

        self.assertEqual(waiting["responsible_party"], "care_team")
        self.assertEqual(waiting["responsibility_fact_ids"], ["fact-review"])
        self.assertEqual(set(waiting["source_keys"]), {"source-scan", "source-review"})
        self.assertEqual(set(waiting["fact_ids"]), {"fact-scan", "fact-review"})

    def test_unknown_responsibility_is_not_filled_from_a_report_author_or_generic_provider(self):
        context = assignment(
            "provider", "Left-foot MRI service", "The MRI report is from hospital radiology.",
            source="source-scan", kind="context", owner="unknown")

        waiting = build_overview(view(scan(), context), {})["waiting"]

        self.assert_unknown(waiting)
        self.assertEqual(waiting["fact_ids"], ["fact-scan"])

    def test_unrelated_phone_on_same_care_path_is_not_the_result_contact(self):
        appointment = {
            "activity_id": "nutrition", "track_id": "foot", "activity_type": "contact",
            "status": "booked", "bucket": "scheduled", "scheduled_start": "2026-12-01T10:00:00+02:00",
            "patient_title": "Nutrition follow-up call", "patient_text": "The dietitian will call you about food.",
            "contact": {"mode": "phone", "who_contacts_whom": "The dietitian will call you."},
            "source_keys": ["source-nutrition"], "fact_ids": ["fact-nutrition"],
        }

        waiting = build_overview(view(scan()), {"next_arrangement": appointment})["waiting"]

        self.assert_unknown(waiting)
        self.assertNotIn("fact-nutrition", waiting["fact_ids"])
        self.assertNotIn("source-nutrition", waiting["source_keys"])

    def test_same_note_and_body_site_do_not_assign_ultrasound_result_plan_to_mri(self):
        ultrasound = assignment(
            "ultrasound-review", "Left-foot ultrasound result review",
            "The physician will explain the left-foot ultrasound result.", source="source-scan")

        waiting = build_overview(view(scan(), ultrasound), {})["waiting"]

        self.assert_unknown(waiting)
        self.assertNotIn("fact-ultrasound-review", waiting["fact_ids"])

    def test_same_named_test_in_another_episode_does_not_supply_current_result_responsibility(self):
        review = assignment(
            "other-review", "Left-foot MRI result review", "The doctor will explain the MRI result.",
            source="source-scan", episode="episode-other")

        waiting = build_overview(view(scan(), review), {})["waiting"]

        self.assert_unknown(waiting)

    def test_completed_cancelled_historical_and_negated_result_plans_are_not_current_assignments(self):
        for changes in ({"status": "completed"}, {"status": "cancelled"},
                        {"is_historical": True}, {"is_negated": True}):
            with self.subTest(changes=changes):
                review = assignment(
                    "review", "Left-foot MRI result review", "The doctor will explain the MRI result.",
                    source="source-scan", **changes)
                waiting = build_overview(view(scan(), review), {})["waiting"]
                self.assert_unknown(waiting)
                self.assertNotIn("fact-review", waiting["fact_ids"])

    def test_completed_review_in_the_same_activity_is_not_a_future_assignment(self):
        mixed = scan()
        mixed["facts"].append(fact(
            "old-review", "Left-foot MRI result discussion", "The doctor explained the MRI result.",
            status="completed", source="source-scan",
            responsibility="The doctor explained the MRI result."))

        waiting = build_overview(view(mixed), {})["waiting"]

        self.assert_unknown(waiting)

    def test_final_result_contact_references_do_not_retain_an_earlier_inapplicable_transfer(self):
        transfer = assignment(
            "transfer", "Left-foot MRI transfer", "Ward staff will transfer you to MRI.", source="source-scan")
        contact = assignment(
            "call", "Left-foot MRI result call", "The doctor will call you about the MRI result.",
            kind="appointment", status="booked",
            source_links=[{"recordKey": "source-scan", "relation": "based-on-order"}])
        contact["activity_type"] = "contact"
        appointment = {
            "activity_id": "call", "track_id": "foot", "activity_type": "contact",
            "status": "booked", "bucket": "scheduled", "scheduled_start": "2026-11-01T14:00:00+02:00",
            "patient_title": "MRI results call", "patient_text": "The doctor will call you about the MRI result.",
            "contact": {"mode": "phone", "who_contacts_whom": "The doctor will call you."},
            "source_keys": ["source-call"], "fact_ids": ["fact-call"],
        }
        original_view, original_summary = view(scan(), transfer, contact), {"next_arrangement": appointment}
        before = deepcopy((original_view, original_summary))

        waiting = build_overview(original_view, original_summary)["waiting"]

        self.assertEqual(waiting["responsible_party"], "care_team")
        self.assertIn("doctor will call", waiting["responsibility_text"].lower())
        self.assertEqual(waiting["responsibility_fact_ids"], ["fact-call"])
        self.assertEqual(set(waiting["fact_ids"]), {"fact-scan", "fact-call"})
        self.assertEqual(set(waiting["source_keys"]), {"source-scan", "source-call"})
        self.assertEqual((original_view, original_summary), before)

    def test_mixed_plan_title_cannot_override_the_ultrasound_object_in_its_responsibility_sentence(self):
        review = assignment(
            "review", "Left-foot MRI and ultrasound plan",
            "The doctor will review the left-foot ultrasound result.", source="source-scan")

        waiting = build_overview(view(scan(), review), {})["waiting"]

        self.assert_unknown(waiting)
        self.assertNotIn("fact-review", waiting["fact_ids"])

    def test_explicit_mri_result_call_is_retained_with_another_older_test_in_the_same_path(self):
        ultrasound = activity("old-ultrasound", [fact(
            "old-ultrasound", "Left-foot ultrasound", "The left-foot ultrasound was completed.",
            kind="procedure", status="performed", owner="unknown",
            at="2026-10-01T10:00:00+03:00")], activity_type="test")
        call, appointment = phone()

        waiting = build_overview(view(scan(), ultrasound, call), {"next_arrangement": appointment})["waiting"]

        self.assertEqual(waiting["responsible_party"], "care_team")
        self.assertEqual(waiting["responsibility_fact_ids"], ["fact-call"])
        self.assertIn("doctor will call", waiting["responsibility_text"].lower())
        self.assertNotIn("fact-old-ultrasound", waiting["fact_ids"])

    def test_phone_uses_only_its_own_facts_instead_of_another_result_work_plan_in_the_same_activity(self):
        result_review = fact(
            "review", "Left-foot MRI result review", "The ward doctor will review the left-foot MRI result.",
            source="source-review", responsibility="The ward doctor will review the left-foot MRI result.")
        nutrition = fact(
            "nutrition", "Nutrition follow-up call", "The dietitian will call about food.",
            kind="appointment", status="booked", source="source-nutrition")
        mixed = activity("mixed", [result_review, nutrition], status="booked", activity_type="contact")
        appointment = {
            "activity_id": "mixed", "track_id": "foot", "activity_type": "contact",
            "status": "booked", "bucket": "scheduled", "scheduled_start": "2026-11-01T14:00:00+02:00",
            "patient_title": "Nutrition follow-up call", "patient_text": "The dietitian will call about food.",
            "contact": {"mode": "phone", "who_contacts_whom": "The dietitian will call you."},
            "source_keys": ["source-nutrition"], "fact_ids": ["fact-nutrition"],
        }

        waiting = build_overview(view(scan(), mixed), {"next_arrangement": appointment})["waiting"]

        self.assert_unknown(waiting)
        self.assertNotIn("fact-review", waiting["fact_ids"])
        self.assertNotIn("fact-nutrition", waiting["fact_ids"])

    def test_mri_call_identifies_the_correct_body_site_when_two_mri_tests_are_recorded(self):
        other = activity("right-mri", [fact(
            "right-mri", "Right-foot MRI", "The right-foot MRI was completed.",
            kind="procedure", status="performed", owner="unknown",
            at="2026-11-01T11:20:00+02:00")], activity_type="test")
        call, appointment = phone(
            name="Left-foot MRI results call", wording="The doctor will call you about the left-foot MRI result.")

        waiting = build_overview(view(scan(), other, call), {"next_arrangement": appointment})["waiting"]

        self.assertEqual(waiting["responsible_party"], "care_team")
        self.assertEqual(waiting["responsibility_fact_ids"], ["fact-call"])
        self.assertNotIn("fact-right-mri", waiting["fact_ids"])

    def test_mri_call_without_body_site_does_not_choose_between_two_mri_tests(self):
        other = activity("right-mri", [fact(
            "right-mri", "Right-foot MRI", "The right-foot MRI was completed.",
            kind="procedure", status="performed", owner="unknown",
            at="2026-11-01T11:20:00+02:00")], activity_type="test")
        call, appointment = phone()

        waiting = build_overview(view(scan(), other, call), {"next_arrangement": appointment})["waiting"]

        self.assert_unknown(waiting)
        self.assertNotIn("fact-call", waiting["fact_ids"])

    def test_mixed_scan_activity_does_not_borrow_its_ultrasound_plan_for_mri(self):
        mixed = scan()
        mixed["facts"].append(fact(
            "ultrasound-review", "Left-foot MRI and ultrasound plan",
            "The doctor will review the left-foot ultrasound result.", source="source-scan",
            responsibility="The doctor will review the left-foot ultrasound result."))

        waiting = build_overview(view(mixed), {})["waiting"]

        self.assert_unknown(waiting)

    def test_shared_function_word_does_not_assign_liver_follow_up_to_a_thyroid_test(self):
        thyroid = activity("thyroid", [fact(
            "thyroid", "Thyroid function test", "Thyroid function blood sampling is complete.",
            kind="procedure", status="performed", owner="unknown", source="source-scan",
            at="2026-11-01T11:35:00+02:00")], activity_type="test")
        liver_review = assignment(
            "liver-review", "Liver function result review",
            "The physician will review the liver function results.", source="source-scan")

        waiting = build_overview(view(thyroid, liver_review), {})["waiting"]

        self.assert_unknown(waiting)
        self.assertNotIn("fact-liver-review", waiting["fact_ids"])

    def test_explicit_doctor_follow_up_of_the_recorded_mri_result_remains_visible(self):
        follow_up = assignment(
            "follow-up", "Left-foot MRI result follow-up",
            "The ward doctor will follow up the left-foot MRI results.", source="source-scan")

        waiting = build_overview(view(scan(), follow_up), {})["waiting"]

        self.assertEqual(waiting["responsible_party"], "care_team")
        self.assertIn("follow up", waiting["responsibility_text"])
        self.assertEqual(waiting["responsibility_fact_ids"], ["fact-follow-up"])


if __name__ == "__main__":
    unittest.main()
