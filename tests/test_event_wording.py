"""R3 事件级患者表达草稿的来源与槽位测试。"""
import unittest
from pathlib import Path
from types import SimpleNamespace

from pathway_generator.config import Settings
from pathway_generator.event_wording import (
    EventModelCopy, EventSentenceModel, EventWording, build_event_prompt_payload,
    build_patient_copy_draft, _model_copy_issues,
)
from pathway_generator.models import BoundFact, Detail
from pathway_generator.patient_events import build_patient_content_draft
from pathway_generator.store import Store

from test_patient_events import fact, source


class EventWordingTests(unittest.TestCase):
    def test_fallback_title_does_not_use_a_negative_finding(self):
        src = source("triage")
        denied = fact(src, "denied", fact_type="symptom", activity_type="contact", activity_name="Denied symptoms",
                      text="The patient denies shortness of breath and chest pain.").model_copy(update={"is_negated": True})
        reported = fact(src, "reported", fact_type="symptom", activity_type="contact", activity_name="Reported symptoms",
                        text="The patient reports fever and a dry cough.")
        rows = [denied, reported]
        content = build_patient_content_draft("patient-1", rows, [src])
        event = next(event for event in content.events_by_id.values() if "reported" in event.fact_ids)
        copy = build_patient_copy_draft(event, rows, content.fact_uses)
        self.assertNotEqual(copy.title, "Denied symptoms")
        # 联系这一步按“谁、为什么联系”命名（护士记录），不拿症状名当标题。
        self.assertEqual(copy.title, "Nurse contact about your symptoms")

    def test_fallback_contact_title_names_who_and_why_not_a_symptom(self):
        src = source("triage")
        rows = [fact(src, name, fact_type="symptom", activity_type="contact", activity_name=label,
                     text=f"The patient reports {label.lower()}.")
                for name, label in (("aches", "Muscle aches"), ("fever", "Fever"))]
        content = build_patient_content_draft("patient-1", rows, [src])
        event = next(iter(content.events_by_id.values()))
        title = build_patient_copy_draft(event, rows, content.fact_uses).title
        self.assertNotIn(title, {"Muscle aches", "Fever"})
        self.assertEqual(title, "Nurse contact about your symptoms")

    def test_fallback_assessment_title_names_the_visit_not_the_illness(self):
        src = source("assessment").model_copy(update={"authorRole": "General practitioner"})
        rows = [fact(src, "dx", fact_type="diagnosis", activity_type="diagnosis",
                     activity_name="Acute influenza-like respiratory illness", status="suspected",
                     text="Acute influenza-like respiratory illness.")]
        content = build_patient_content_draft("patient-1", rows, [src])
        event = next(iter(content.events_by_id.values()))
        if event.kind != "assessment":
            self.skipTest("this draft does not form an assessment event")
        self.assertEqual(build_patient_copy_draft(event, rows, content.fact_uses).title, "Doctor's appointment")

    def test_same_contact_draft_keeps_reason_arrangement_preparation_and_background_separate(self):
        src = source("triage")
        rows = [
            fact(src, "diabetes", text="The patient has type 1 diabetes."),
            fact(src, "reason", fact_type="symptom", activity_type="contact",
                 text="The patient reports a new foot wound."),
            fact(src, "booking", fact_type="appointment", activity_type="contact",
                 status="booked", explicit_id="appointment-1",
                 scheduled_start="2025-10-05T10:05:00+03:00",
                 text="The urgent assessment is booked."),
            fact(src, "bring", fact_type="instruction", activity_type="contact",
                 patient_action=True, responsible_party="patient",
                 text="Bring the insulin pump."),
            fact(src, "fasting", fact_type="instruction", activity_type="contact",
                 patient_action=True, responsible_party="patient",
                 text="No fasting is needed."),
        ]
        content = build_patient_content_draft("patient-1", rows, [src])
        # 临床文档本身的接触事件保存原因、背景和未指向预约的准备事项；预约另成事件。
        event = next(event for event in content.events_by_id.values() if "reason" in event.fact_ids)
        self.assertNotIn("booking", event.fact_ids)
        copy = build_patient_copy_draft(event, rows, content.fact_uses)

        self.assertEqual(copy.copy_status, "draft")
        self.assertIn("reason", {fact_id for item in copy.claims for fact_id in item.fact_ids})
        self.assertIn("bring", {fact_id for item in copy.actions for fact_id in item.fact_ids})
        self.assertIn("fasting", {fact_id for item in copy.actions for fact_id in item.fact_ids})
        self.assertIn("diabetes", event.fact_ids)
        self.assertIn("source_only", {
            use for item in content.fact_uses if item.fact_id == "diabetes" for use in item.uses
        })
        self.assertNotIn("diabetes", {fact_id for item in [
            *copy.claims, *copy.actions, *copy.waiting, *copy.changes, *copy.detail_sections,
            *([copy.summary] if copy.summary else []),
        ] for fact_id in item.fact_ids})
        self.assertNotIn("type 1 diabetes", " ".join(
            item.text for item in [*copy.claims, *copy.actions, *copy.waiting,
                                   *copy.changes, *copy.detail_sections]
        ).casefold())
        self.assertNotEqual(copy.title, "The patient has type 1 diabetes.")

    def test_every_output_claim_has_event_local_fact_and_source_reference(self):
        src = source("triage")
        rows = [fact(src, "reason", fact_type="symptom", activity_type="contact",
                     text="A symptom was reported.")]
        content = build_patient_content_draft("patient-1", rows, [src])
        event = next(iter(content.events_by_id.values()))
        copy = build_patient_copy_draft(event, rows, content.fact_uses)

        all_items = [*copy.claims, *copy.actions, *copy.waiting, *copy.detail_sections]
        self.assertTrue(all(item.fact_ids and item.source_revision_refs for item in all_items))
        self.assertEqual(copy.validation_issues, [])

    def test_each_claim_keeps_its_own_source_revision(self):
        first = source("first")
        second = source("second")
        rows = [fact(first, "first", fact_type="symptom", activity_type="contact",
                     text="The first source recorded a symptom."),
                fact(second, "second", fact_type="symptom", activity_type="contact",
                     text="The second source recorded a symptom.")]
        content = build_patient_content_draft("patient-1", rows, [first, second])
        event = next(event for event in content.events_by_id.values() if "first" in event.fact_ids)
        copy = build_patient_copy_draft(event, rows, content.fact_uses)

        claim = next(item for item in copy.claims if item.fact_ids == ["first"])
        self.assertEqual([ref.source_key for ref in claim.source_revision_refs], ["first"])

    def test_missing_appointment_details_are_explicit_and_not_filled_from_another_event(self):
        src = source("triage")
        booking = fact(src, "booking", fact_type="appointment", activity_type="contact",
                       status="booked", explicit_id="appointment-1",
                       scheduled_start="2025-10-05T10:05:00+03:00",
                       text="The urgent assessment is booked.")
        content = build_patient_content_draft("patient-1", [booking], [src])
        event = next(iter(content.events_by_id.values()))
        copy = build_patient_copy_draft(event, [booking], content.fact_uses)

        self.assertEqual(copy.required_slots["planned_time"].state, "supported")
        self.assertEqual(copy.required_slots["where_or_how"].state, "missing")
        self.assertIn("where_or_how", {item.field for item in copy.missing_fields})

    def test_source_role_conflict_is_not_reported_as_a_model_misroute(self):
        src = source("triage")
        booking = fact(src, "booking", fact_type="appointment", activity_type="contact",
                       status="booked", explicit_id="appointment-1",
                       scheduled_start="2025-10-05T10:05:00+03:00",
                       patient_action=True, responsible_party="care_team",
                       patient_use="action", text="The nurse booked the appointment and told you to arrive.")
        content = build_patient_content_draft("patient-1", [booking], [src])
        event = next(iter(content.events_by_id.values()))
        copy = build_patient_copy_draft(event, [booking], content.fact_uses)

        issues = _model_copy_issues(copy, event, [booking], content.fact_uses)

        self.assertIn("source_patient_action_role_inconsistent:booking", issues)
        self.assertFalse(any(issue.startswith("model_misroutes_source_patient_action:") for issue in issues))

    def test_recorded_arrival_clock_is_not_reported_missing(self):
        src = source("triage", content="The assessment is booked. Arrive at 09:10.")
        booking = fact(src, "booking", fact_type="appointment", activity_type="contact",
                       status="booked", explicit_id="appointment-1",
                       scheduled_start="2025-10-05T10:05:00+03:00",
                       text="The assessment is booked. Arrive at 09:10.")
        booking.arrival_time = "2025-10-05T09:10:00+03:00"
        booking.details = [Detail(name="Arrival local time", value="09:10",
                                  evidence_quote="Arrive at 09:10.")]
        content = build_patient_content_draft("patient-1", [booking], [src])
        event = next(iter(content.events_by_id.values()))
        copy = build_patient_copy_draft(event, [booking], content.fact_uses)

        self.assertEqual(copy.required_slots["arrival_time"].state, "supported")
        self.assertEqual(copy.required_slots["arrival_time"].fact_ids, ["booking"])
        self.assertNotIn("arrival_time", {item.field for item in copy.missing_fields})

    def test_future_model_payload_is_typed_and_contains_only_event_facts(self):
        src = source("triage")
        inside = fact(src, "inside", fact_type="symptom", activity_type="contact",
                      text="Inside the event.")
        outside = fact(source("other"), "outside", text="Outside the event.")
        content = build_patient_content_draft("patient-1", [inside, outside], [src, source("other")])
        event = next(event for event in content.events_by_id.values() if "inside" in event.fact_ids)
        payload = build_event_prompt_payload(event, [inside, outside], content.fact_uses,
                                              cutoff="2025-10-05T12:00:00+03:00")

        self.assertEqual([row["fact_id"] for row in payload["accepted_facts"]], ["inside"])
        self.assertEqual(payload["event_kind"], event.kind)
        self.assertEqual(payload["cutoff"], "2025-10-05T12:00:00+03:00")

    def test_out_of_event_claim_is_rejected_and_approved_copy_is_rejected(self):
        src = source("triage")
        inside = fact(src, "inside", fact_type="symptom", activity_type="contact",
                      text="Inside the event.")
        outside = fact(source("other"), "outside", text="Outside the event.")
        content = build_patient_content_draft("patient-1", [inside], [src])
        event = next(iter(content.events_by_id.values()))
        copy = build_patient_copy_draft(event, [inside], content.fact_uses)
        copy.claims.append(copy.claims[0].model_copy(update={"fact_ids": ["outside"]}))
        copy.copy_status = "approved"
        copy.validation_issues = []

        from pathway_generator.event_wording import validate_patient_copy
        issues = validate_patient_copy(copy, event, [inside])

        self.assertIn("claim_references_fact_outside_event", issues)
        self.assertIn("r3_draft_cannot_be_approved", issues)

    def test_number_and_negation_cannot_be_dropped_by_future_model_output(self):
        src = source("result")
        row = fact(src, "result", fact_type="result", activity_type="test",
                   text="The result was not detected at 09:45.")
        content = build_patient_content_draft("patient-1", [row], [src])
        event = next(iter(content.events_by_id.values()))
        copy = build_patient_copy_draft(event, [row], content.fact_uses)
        item = copy.claims[0]
        copy.claims[0] = item.model_copy(update={"text": "The result was detected."})
        from pathway_generator.event_wording import validate_patient_copy
        issues = validate_patient_copy(copy, event, [row])

        self.assertIn("claim_drops_recorded_number", issues)
        self.assertIn("claim_drops_negation", issues)

    def test_patient_copy_does_not_mutate_bound_facts(self):
        src = source("triage")
        row = fact(src, "fact", text="The nurse recorded a contact.")
        before = row.model_dump(mode="json")
        content = build_patient_content_draft("patient-1", [row], [src])
        event = next(iter(content.events_by_id.values()))
        build_patient_copy_draft(event, [row], content.fact_uses)
        self.assertEqual(row.model_dump(mode="json"), before)


class EventWordingModelAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = Store(":memory:")
        self.settings = Settings("https://example.invalid/v1", "test-secret", "gpt-6.1-sol",
                                 Path(":memory:"), max_concurrency=2)
        self.wording = EventWording(self.settings, self.store)
        await self.wording.client.close()
        self.calls = []
        async def parse(**kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(model="gpt-6.1-sol", usage=None,
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=self.answer))])
        async def close():
            pass
        self.wording.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)), close=close)

    async def asyncTearDown(self):
        await self.wording.close()
        self.store.close()

    def event_fixture(self):
        src = source("triage")
        rows = [
            fact(src, "reason", fact_type="symptom", activity_type="contact",
                 text="The patient reports a new foot wound."),
            fact(src, "action", fact_type="instruction", activity_type="contact",
                 patient_action=True, responsible_party="patient",
                 text="Bring the insulin pump."),
        ]
        content = build_patient_content_draft("patient-1", rows, [src])
        return next(iter(content.events_by_id.values())), rows, content.fact_uses

    async def test_model_copy_is_provenance_bound_and_cached(self):
        event, rows, uses = self.event_fixture()
        self.answer = EventModelCopy(
            title="Your urgent foot assessment",
            claims=[EventSentenceModel(text="A new foot wound was reported.", fact_ids=["reason"])],
            actions=[EventSentenceModel(text="Bring the insulin pump.", fact_ids=["action"])],
            detail_sections=[],
        )

        copy, metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")
        self.assertEqual(metrics["status"], "completed")
        self.assertEqual(copy.copy_status, "proposed")
        self.assertEqual(len(self.calls), 1)
        cached, cached_metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")
        self.assertEqual(cached_metrics["status"], "completed")
        self.assertTrue(cached_metrics["cache_hit"])
        self.assertIsNotNone(self.store.get_cached(self.wording.cache_key(event, rows, uses)))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(cached.claims[0].source_revision_refs[0].source_key, "triage")

    async def test_model_fact_outside_event_is_rejected_to_deterministic_draft(self):
        event, rows, uses = self.event_fixture()
        self.answer = EventModelCopy(
            title="Unsafe copy",
            claims=[EventSentenceModel(text="A different event happened.", fact_ids=["other-event"])],
        )

        copy, metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")

        self.assertEqual(metrics["status"], "rejected")
        self.assertIn("model_output_rejected", copy.validation_issues)
        self.assertNotIn("other-event", [fact_id for item in copy.claims for fact_id in item.fact_ids])
        self.assertIsNone(self.store.get_cached(self.wording.cache_key(event, rows, uses)))

    async def test_rejected_model_output_is_not_cached_and_can_be_retried(self):
        event, rows, uses = self.event_fixture()
        self.answer = EventModelCopy(
            title="Incomplete",
            claims=[EventSentenceModel(text="A new foot wound was reported.", fact_ids=["other-event"])],
        )

        rejected, first_metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")
        self.assertEqual(first_metrics["status"], "rejected")
        self.assertIsNone(self.store.get_cached(first_metrics["cache_key"]))
        # 被拒后自动带着问题清单重写一次；两次都不通过才退回固定版本。
        self.assertEqual(first_metrics["model_calls"], 2)
        self.assertEqual(len(self.calls), 2)
        self.assertIn("previous_attempt_problems", self.calls[1]["messages"][1]["content"])

        self.answer = EventModelCopy(
            title="Your urgent foot assessment",
            claims=[EventSentenceModel(text="A new foot wound was reported.", fact_ids=["reason"])],
            actions=[EventSentenceModel(text="Bring the insulin pump.", fact_ids=["action"])],
        )
        accepted, second_metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")

        self.assertEqual(second_metrics["status"], "completed")
        self.assertEqual(len(self.calls), 3)
        self.assertIsNotNone(self.store.get_cached(second_metrics["cache_key"]))
        self.assertEqual(accepted.copy_status, "proposed")

    async def test_lab_abbreviation_in_summary_gets_one_plain_language_rewrite(self):
        event, rows, uses = self.event_fixture()
        jargon = EventModelCopy(
            title="Your urgent foot assessment",
            summary=EventSentenceModel(text="A PCR test found RNA in the new foot wound you reported.", fact_ids=["reason"]),
            actions=[EventSentenceModel(text="Bring the insulin pump.", fact_ids=["action"])])
        plain = EventModelCopy(
            title="Your urgent foot assessment",
            summary=EventSentenceModel(text="You reported a new foot wound.", fact_ids=["reason"]),
            actions=[EventSentenceModel(text="Bring the insulin pump.", fact_ids=["action"])])
        answers = [jargon, plain]
        async def parse(**kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(model="gpt-6.1-sol", usage=None,
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=answers.pop(0)))])
        self.wording.client.chat.completions.parse = parse

        copy, metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")

        self.assertEqual(metrics["status"], "completed")
        self.assertEqual(len(self.calls), 2)
        self.assertIn("plain_language:summary:lab_jargon:PCR", self.calls[1]["messages"][1]["content"])
        self.assertEqual(copy.summary.text, "You reported a new foot wound.")

    async def test_unsafe_plain_language_rewrite_keeps_the_safe_first_answer(self):
        event, rows, uses = self.event_fixture()
        jargon = EventModelCopy(
            title="Your urgent foot assessment",
            summary=EventSentenceModel(text="A new foot wound was reported (PCR pending).", fact_ids=["reason"]),
            actions=[EventSentenceModel(text="Bring the insulin pump.", fact_ids=["action"])])
        unsafe = EventModelCopy(title="Unsafe", claims=[EventSentenceModel(text="Something else.", fact_ids=["other-event"])])
        answers = [jargon, unsafe]
        async def parse(**kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(model="gpt-6.1-sol", usage=None,
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=answers.pop(0)))])
        self.wording.client.chat.completions.parse = parse

        copy, metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")

        # 用词建议不能把一份已通过安全检查的版本换成逐句拼接的记录原句。
        self.assertEqual(metrics["status"], "completed")
        self.assertEqual(copy.summary.text, "A new foot wound was reported (PCR pending).")
        self.assertEqual(metrics["plain_language_retry"], "rejected")

    async def test_summary_replaces_claims_and_every_fact_must_still_be_visible(self):
        event, rows, uses = self.event_fixture()
        # 概述会取代逐条复述：只写概述、漏掉准备事项时被拒。
        self.answer = EventModelCopy(
            title="Your urgent foot assessment",
            summary=EventSentenceModel(text="You reported a new foot wound.", fact_ids=["reason"]),
        )
        _, rejected = await self.wording.enrich(event, rows, uses, patient_id="patient-1")
        self.assertEqual(rejected["status"], "rejected")
        # 写在概述旁“要点”里的事实不会丢：改放进详情，患者仍看得到。
        self.answer = EventModelCopy(
            title="Your urgent foot assessment",
            summary=EventSentenceModel(text="You reported a new foot wound.", fact_ids=["reason"]),
            claims=[EventSentenceModel(text="Bring the insulin pump.", fact_ids=["action"])],
        )
        kept, _ = await self.wording.enrich(event, rows, uses, patient_id="patient-1")
        self.assertIn("Bring the insulin pump.", [item.text for item in kept.detail_sections + kept.actions])

        self.answer = EventModelCopy(
            title="Your urgent foot assessment",
            summary=EventSentenceModel(text="You reported a new foot wound.", fact_ids=["reason"]),
            actions=[EventSentenceModel(text="Bring the insulin pump.", fact_ids=["action"])],
        )
        accepted, metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")
        self.assertEqual(metrics["status"], "completed")
        self.assertEqual(accepted.summary.text, "You reported a new foot wound.")
        self.assertEqual(accepted.claims, [])

    def appointment_fixture(self):
        src = source("lab-booking")
        booking = fact(src, "booking", fact_type="appointment", activity_type="test",
                       activity_name="Blood and urine collection", status="booked",
                       scheduled_start="2025-03-04T09:50:00+02:00",
                       text="Blood and urine collection is booked for 4 March at 09:50 at the sampling centre.")
        action = fact(src, "preparation", fact_type="instruction", activity_type="test",
                      activity_name="Blood and urine collection", status="booked",
                      text="Check in at 09:40, bring identification and your glucose meter; no fasting is needed.",
                      patient_action=True, responsible_party="patient", patient_use="action")
        action.patient_text = action.text
        rows = [booking, action]
        content = build_patient_content_draft("patient-1", rows, [src])
        event = next(event for event in content.events_by_id.values() if "booking" in event.fact_ids)
        return event, rows, content.fact_uses

    async def test_claims_written_beside_a_summary_move_to_details_instead_of_disappearing(self):
        event, rows, uses = self.appointment_fixture()
        candidate = EventModelCopy(
            title="Blood and urine collection",
            summary=EventSentenceModel(text="You have a blood and urine collection appointment.", fact_ids=["booking"]),
            claims=[EventSentenceModel(text="It is booked for 4 March at 09:50 at the sampling centre.",
                                       fact_ids=["booking"])],
            actions=[EventSentenceModel(text="Check in at 09:40, bring identification and your glucose meter; you do not need to fast.",
                                        fact_ids=["preparation"])],
        )
        from pathway_generator.event_wording import _copy_from_model
        copy = _copy_from_model(candidate, event, rows, build_patient_copy_draft(event, rows, uses))
        self.assertEqual(copy.claims, [])
        self.assertEqual([item.text for item in copy.detail_sections],
                         ["It is booked for 4 March at 09:50 at the sampling centre."])
        self.assertEqual(_model_copy_issues(copy, event, rows, uses), [])

    async def test_split_appointment_summary_and_detail_keep_same_fact_numbers(self):
        event, rows, uses = self.appointment_fixture()
        self.answer = EventModelCopy(
            title="Blood and urine collection",
            claims=[EventSentenceModel(text="Your blood and urine collection is booked for 4 March at 09:50.",
                                       fact_ids=["booking"])],
            actions=[EventSentenceModel(text="Check in at 09:40, bring identification and your glucose meter; you do not need to fast.",
                                        fact_ids=["preparation"])],
            detail_sections=[EventSentenceModel(text="The collection is at the sampling centre.",
                                                fact_ids=["booking"])],
        )

        copy, metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")

        self.assertEqual(metrics["status"], "completed")
        self.assertNotIn("purpose", {item.field for item in copy.missing_fields},
                         "The model cannot override source-supported slot evidence")
        self.assertNotIn("missing_fields", EventModelCopy.model_fields)

    async def test_action_omissions_and_swapped_booking_times_remain_rejected(self):
        event, rows, uses = self.appointment_fixture()
        for action_text in (
            "Check in at 09:50, bring identification and your glucose meter; you do not need to fast.",
            "Check in at 09:40, bring identification; you do not need to fast.",
            "Check in at 09:40, bring identification and your glucose meter. Do not bring extra medicine.",
        ):
            with self.subTest(action_text=action_text):
                candidate = EventModelCopy(
                    title="Blood and urine collection",
                    claims=[EventSentenceModel(text="Your blood and urine collection is booked for 4 March at 09:40.",
                                               fact_ids=["booking"])],
                    actions=[EventSentenceModel(text=action_text, fact_ids=["preparation"])],
                )
                base = build_patient_copy_draft(event, rows, uses)
                from pathway_generator.event_wording import _copy_from_model
                issues = _model_copy_issues(_copy_from_model(candidate, event, rows, base), event, rows, uses)
                self.assertTrue(issues)
                self.assertTrue(any("claim_drops_recorded_number" in issue or
                                    "claim_adds_unrecorded_number" in issue or
                                    "model_drops_patient_action_detail" in issue or
                                    "model_drops_negated_action_subject" in issue for issue in issues))

    async def test_model_cannot_turn_staff_preparation_into_patient_action(self):
        src = source("mixed-preparation")
        staff = fact(src, "staff", fact_type="instruction", activity_type="care",
                     patient_action=False, responsible_party="care_team",
                     patient_use="detail", status="active",
                     text="The wound-care service changes the dressing daily.")
        patient = fact(src, "patient", fact_type="instruction", activity_type="care",
                       patient_action=True, responsible_party="patient",
                       patient_use="action", status="active",
                       text="Do not soak the wound.")
        rows = [staff, patient]
        content = build_patient_content_draft("patient-1", rows, [src])
        event = next(iter(content.events_by_id.values()))
        self.answer = EventModelCopy(
            title="Wound care",
            actions=[
                EventSentenceModel(text="The team changes the dressing daily.", fact_ids=["staff"]),
                EventSentenceModel(text="Do not soak the wound.", fact_ids=["patient"]),
            ],
        )

        copy, metrics = await self.wording.enrich(event, rows, content.fact_uses,
                                                 patient_id="patient-1")

        self.assertEqual(metrics["status"], "rejected")
        self.assertIn("model_output_rejected", copy.validation_issues)
        self.assertEqual([fact_id for item in copy.actions for fact_id in item.fact_ids], ["patient"])
        self.assertIn("staff", [fact_id for item in copy.claims for fact_id in item.fact_ids])

    async def test_model_can_describe_a_care_team_call_as_something_the_patient_waits_for(self):
        src = source("planned-call")
        reason = fact(src, "reason", fact_type="symptom", activity_type="contact",
                      text="The patient asked about a test result.")
        call = fact(src, "call", fact_type="work_plan", activity_type="contact",
                    status="booked", patient_action=False, responsible_party="care_team",
                    patient_use="waiting", text="The clinic will call you today between 12:00 and 14:00.")
        rows = [reason, call]
        content = build_patient_content_draft("patient-1", rows, [src])
        event = next(iter(content.events_by_id.values()))
        self.answer = EventModelCopy(
            title="Waiting for a call about your result",
            claims=[EventSentenceModel(text="You asked about a test result.", fact_ids=["reason"])],
            waiting=[EventSentenceModel(text="The clinic will call you today between 12:00 and 14:00.",
                                        fact_ids=["call"])],
        )

        copy, metrics = await self.wording.enrich(event, rows, content.fact_uses,
                                                 patient_id="patient-1")

        self.assertEqual(metrics["status"], "completed")
        self.assertEqual([item.fact_ids for item in copy.waiting], [["call"]])
        prompt = self.calls[0]["messages"][0]["content"]
        self.assertIn("A care-team task goes in waiting only when the patient is\n   explicitly waiting for it", prompt)
        self.assertNotIn("Never place a care_team", prompt)

    async def test_model_failure_returns_fallback_without_cache(self):
        event, rows, uses = self.event_fixture()
        async def fail(**kwargs):
            raise RuntimeError("provider unavailable")
        self.wording.client.chat.completions.parse = fail

        copy, metrics = await self.wording.enrich(event, rows, uses, patient_id="patient-1")

        self.assertEqual(metrics["status"], "failed")
        self.assertIn("model_generation_failed", copy.validation_issues)
        self.assertIsNone(self.store.get_cached(self.wording.cache_key(event, rows, uses)))

    async def test_cache_key_changes_with_event_revision_and_cutoff(self):
        event, rows, uses = self.event_fixture()
        first = self.wording.cache_key(event, rows, uses, cutoff="2025-10-05T10:00:00+03:00")
        second = self.wording.cache_key(event.model_copy(update={"event_revision": 2}), rows, uses,
                                        cutoff="2025-10-05T10:00:00+03:00")
        third = self.wording.cache_key(event, rows, uses, cutoff="2025-10-05T11:00:00+03:00")
        self.assertNotEqual(first, second)
        self.assertNotEqual(first, third)


if __name__ == "__main__":
    unittest.main()
