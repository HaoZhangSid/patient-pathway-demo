from copy import deepcopy
import unittest

from pathway_generator.overview import build_overview


def activity(key, fact_type="order", activity_type="test", status="ordered", **extra):
    fact = {"fact_id": "fact-" + key, "source_key": "source-" + key,
            "fact_type": fact_type, "activity_type": activity_type, "status": status,
            "text": key, "clinical_time": "2026-11-01T10:00:00+02:00",
            "responsible_party": "unknown", **extra.pop("fact", {})}
    return {"id": key, "title": key, "text": key, "status": status,
            "activity_type": activity_type, "clinical_time": fact["clinical_time"],
            "facts": [fact], "source_keys": [fact["source_key"]], "phase": "investigation", **extra}


def view_for(*activities, stage="investigation", track_id="case"):
    return {"as_of": "2026-11-01T12:00:00+02:00", "tracks": [
        {"id": track_id, "current_stage": stage, "status": "active", "activities": list(activities)}]}


class PatientOverviewTests(unittest.TestCase):
    def test_assessment_summary_includes_same_visit_reason_and_explicit_test_purpose(self):
        diagnosis = activity("assessment", "diagnosis", "diagnosis", "suspected", phase="assessment", fact={
            "encounter_id": "visit-1", "episode_id": "episode-a",
            "patient_text": "Influenza A is suspected but not confirmed.",
            "text": "Influenza A is suspected but is not yet confirmed.",
        })
        reason = activity("visit-reason", "symptom", "diagnosis", "reported", phase="assessment", fact={
            "encounter_id": "visit-1", "episode_id": "episode-a", "source_key": "source-assessment",
            "patient_text": "You had fever and breathing symptoms on the fourth day of illness.",
            "text": "Acute fever and respiratory symptoms on illness day 4.",
        })
        order = activity("pcr-order", "order", "test", "ordered", phase="investigation", fact={
            "encounter_id": "visit-1", "episode_id": "episode-a", "source_key": "source-order",
            "activity_name": "Respiratory virus PCR", "patient_text": "A PCR test was ordered to confirm the suspected cause.",
            "text": "A PCR panel was ordered to confirm the suspected cause.",
        })

        result = build_overview(view_for(diagnosis, reason, order), {})

        context = result["assessment_context"]
        self.assertIn("fever and breathing symptoms", context["text"])
        self.assertIn("A test was ordered to confirm the suspected cause", context["text"])
        self.assertEqual(set(context["fact_ids"]), {"fact-assessment", "fact-visit-reason", "fact-pcr-order"})
        self.assertEqual(set(context["source_keys"]), {"source-assessment", "source-order"})

    def test_assessment_context_does_not_borrow_other_visit_or_invent_test_purpose(self):
        diagnosis = activity("assessment", "diagnosis", "diagnosis", "suspected", phase="assessment", fact={
            "encounter_id": "visit-1", "episode_id": "episode-a",
            "patient_text": "A respiratory illness is suspected.",
        })
        reason = activity("visit-reason", "symptom", "diagnosis", "reported", phase="assessment", fact={
            "encounter_id": "visit-1", "episode_id": "episode-a",
            "patient_text": "You have a fever.",
        })
        unrelated_order = activity("later-order", "order", "test", "ordered", phase="investigation", fact={
            "encounter_id": "visit-2", "episode_id": "episode-a", "activity_name": "PCR test",
            "patient_text": "A PCR test was ordered to confirm a suspected cause.",
            "text": "A PCR panel was ordered to confirm the suspected cause.",
        })
        no_purpose_order = activity("same-visit-order", "order", "test", "ordered", phase="investigation", fact={
            "encounter_id": "visit-1", "episode_id": "episode-a", "activity_name": "PCR test",
            "patient_text": "A PCR test was ordered.", "text": "A PCR panel was ordered.",
        })

        result = build_overview(view_for(diagnosis, reason, unrelated_order, no_purpose_order), {})

        context = result["assessment_context"]
        self.assertIn("You have a fever", context["text"])
        self.assertNotIn("PCR", context["text"])
        self.assertNotIn("fact-later-order", context["fact_ids"])

    def test_general_clarification_keeps_the_assessment_of_its_unique_recorded_episode(self):
        diagnosis = activity("assessment", "diagnosis", "diagnosis", "confirmed", phase="treatment",
            fact={"episode_id": "episode-a", "text": "The recorded illness is confirmed."})
        clarification = activity("clarification", "instruction", "medication", "active", phase="treatment",
            fact={"clinical_time": "2026-11-01T11:00:00+02:00", "episode_id": "episode-a",
                  "text": "Use the recorded medicine only if needed.", "patient_action": True})
        view = view_for(diagnosis, track_id="acute", stage="treatment")
        view["tracks"].append({"id": "general", "status": "active", "current_stage": "treatment",
                               "activities": [clarification]})
        summary = {"today": [{"activity_id": "clarification", "track_id": "general", "status": "active",
                              "fact_ids": ["fact-clarification"], "patient_text": clarification["facts"][0]["text"]}]}
        before = deepcopy((view, summary))
        found = build_overview(view, summary)
        self.assertEqual(found["track_id"], "acute")
        self.assertEqual(found["description"], diagnosis["facts"][0]["text"])
        self.assertEqual((view, summary), before)
        for episode in ("episode-b", None):
            with self.subTest(episode=episode):
                clarification["facts"][0]["episode_id"] = episode
                found = build_overview(view, summary)
                self.assertEqual(found["track_id"], "general")
                self.assertNotEqual(found["description"], diagnosis["facts"][0]["text"])
        clarification["facts"][0]["episode_id"] = "episode-a"
        view["tracks"].append({"id": "other", "status": "active", "current_stage": "treatment",
                               "activities": [deepcopy(diagnosis)]})
        view["tracks"][-1]["activities"][0]["id"] = "other-assessment"
        self.assertEqual(build_overview(view, summary)["track_id"], "general",
                         "同病程出现在多个护理分组时不能自行选择")

    def test_one_preparation_card_shows_both_food_and_water_deadlines(self):
        fasting = "For your procedure tomorrow, do not eat solid food from midnight."
        water = "Clear water is allowed until 07:30 on 2 November 2026."
        prepare = activity("prepare", "instruction", "communication", "active", phase="treatment", fact={
            "activity_name": "Preoperative food preparation", "patient_action": True, "text": fasting})
        prepare["facts"].append({**prepare["facts"][0], "fact_id": "fact-water",
                                  "activity_name": "Preoperative water allowance", "text": water})
        item = {"activity_id": "prepare", "track_id": "case", "activity_type": "communication",
                "status": "active", "bucket": "now", "patient_title": "Care instructions",
                "patient_text": water, "texts": [water, fasting],
                "fact_ids": ["fact-prepare", "fact-water"], "source_keys": ["source-prepare"],
                "responsibility_label": "You", "responsibility_text": "Ask your nurse if anything is unclear."}
        view, summary = view_for(prepare), {"today": [item]}
        before = deepcopy((view, summary))
        result = build_overview(view, summary)
        visible = result["actions"][0]
        self.assertEqual(visible["instruction_lines"], [fasting, water])
        self.assertEqual(visible["patient_title"], "Eating and drinking instructions")
        self.assertEqual(visible["fact_ids"], item["fact_ids"])
        self.assertEqual(visible["source_keys"], item["source_keys"])
        self.assertEqual(visible["responsibility_text"], item["responsibility_text"])
        self.assertEqual(result["action"]["text"], fasting)
        self.assertEqual((view, summary), before)

    def test_explicit_staff_preparation_does_not_hide_the_booked_patient_appointment(self):
        booking = activity("urgent-visit", "appointment", "contact", "booked", fact={
            "patient_action": True, "text": "Attend the urgent assessment at 10:05."})
        staff = {**booking["facts"][0], "fact_id": "staff-preparation", "fact_type": "instruction",
                 "activity_name": "Dressing care", "text": "The nurse will change the dressing.",
                 "patient_action": True, "responsible_party": "care_team", "patient_use": "detail"}
        booking["facts"].append(staff)
        booking["instruction_applicability"] = {"staff-preparation": {"state": "current",
            "responsible_party": "care_team"}}
        item = {"activity_id": "urgent-visit", "track_id": "case", "activity_type": "contact",
                "status": "booked", "bucket": "scheduled", "patient_action": True,
                "patient_text": "Attend the urgent assessment at 10:05.",
                "texts": ["Attend the urgent assessment at 10:05."],
                "fact_ids": ["fact-urgent-visit", "staff-preparation"],
                "source_keys": ["source-urgent-visit"]}

        result = build_overview(view_for(booking), {"today": [item], "next_arrangement": item})

        self.assertEqual(result["action"]["kind"], "recorded")
        self.assertIn("Attend the urgent assessment", result["action"]["text"])
        self.assertNotIn("nurse will change the dressing", result["action"]["text"].lower())
        self.assertEqual(result["next_arrangement"]["activity_id"], "urgent-visit")

    def test_staff_preparation_text_is_removed_from_patient_action_preview(self):
        patient_instruction = "Do not eat solid food from midnight before the procedure."
        staff_instruction = "The nurse will review the food restriction before transfer."
        prepare = activity("procedure-preparation", "instruction", "procedure", "planned", fact={
            "activity_name": "Procedure preparation", "patient_action": True,
            "responsible_party": "patient", "patient_use": "action", "text": patient_instruction})
        prepare["facts"].append({**prepare["facts"][0], "fact_id": "fact-staff-preparation",
            "text": staff_instruction, "patient_action": True, "responsible_party": "care_team",
            "patient_use": "detail"})
        item = {"activity_id": "procedure-preparation", "track_id": "case",
                "activity_type": "procedure", "status": "planned", "bucket": "now",
                "patient_title": "Preparing for your procedure", "patient_action": True,
                "patient_text": patient_instruction, "texts": [staff_instruction, patient_instruction],
                "instruction_lines": [staff_instruction, patient_instruction],
                "fact_ids": ["fact-procedure-preparation", "fact-staff-preparation"],
                "source_keys": ["source-procedure-preparation"]}

        result = build_overview(view_for(prepare), {"today": [item]})

        self.assertEqual(len(result["actions"]), 1)
        self.assertEqual(result["actions"][0]["instruction_lines"], [patient_instruction])
        self.assertNotIn(staff_instruction, str(result["actions"]))

    def test_preparation_classifier_uses_the_fact_owner_not_an_event_wide_classification(self):
        from pathway_generator.overview import _is_patient_action

        booking = activity("urgent-visit", "appointment", "contact", "booked", fact={
            "patient_action": True, "text": "Attend the urgent assessment."})
        staff = {**booking["facts"][0], "fact_id": "staff-preparation", "fact_type": "instruction",
                 "patient_action": True, "responsible_party": "care_team", "patient_use": "detail"}
        booking["facts"].append(staff)
        activity_map = {"urgent-visit": booking}
        self.assertTrue(_is_patient_action({"activity_id": "urgent-visit", "patient_action": False}, activity_map))
        staff_only = {"id": "staff-only", "facts": [staff]}
        self.assertFalse(_is_patient_action({"activity_id": "staff-only", "patient_action": True},
                                            {"staff-only": staff_only}))

    def test_preparation_does_not_turn_long_term_diet_or_conditional_fasting_into_new_tasks(self):
        for name, instruction, status in (
                ("Healthy eating", "Eat regular meals and drink water.", "active"),
                ("Medicine while fasting", "If fasting, follow the recorded medicine plan.", "conditional")):
            with self.subTest(name=name):
                care = activity("care", "instruction", "care", status, fact={
                    "activity_name": name, "text": instruction, "patient_action": True})
                item = {"activity_id": "care", "track_id": "case", "status": status,
                        "patient_text": instruction, "texts": [instruction], "fact_ids": ["fact-care"]}
                result = build_overview(view_for(care), {"today": [item]})
                self.assertFalse(any(i.get("preparation_kind") for i in result["actions"]))

    def test_unknown_old_instruction_is_not_promoted_as_current_home_care(self):
        note = activity("wound-note", "instruction", "care", "active", phase="recovery", fact={
            "text": "Do not soak the wound.", "patient_action": True,
            "instruction_scope": {"kind": "unknown", "text": "Do not soak the wound."}})
        note["instruction_applicability"] = {
            "fact-wound-note": {"state": "unknown", "reason": "recorded_scope_uncertain"}}

        result = build_overview(view_for(note, stage="recovery"), {})

        self.assertEqual(result["headline"], "Your current plan is not recorded")
        self.assertIn("Ask your care team before following them", result["description"])
        self.assertNotIn("Do not soak the wound", result["description"])
        self.assertEqual(result["selection"]["reason"], "no_current_applicable_care_recorded")
        self.assertEqual(result["actions"], [])

    def test_historical_only_activity_does_not_imply_care_is_continuing(self):
        old_visit = activity("old-visit", "appointment", "contact", "completed")
        old_visit["facts"][0]["is_historical"] = True

        result = build_overview(view_for(old_visit, stage="recovery"), {})

        self.assertEqual(result["headline"], "Your care record has started")
        self.assertEqual(result["selection"]["reason"], "no_current_plan_recorded")

    def test_completed_activity_does_not_imply_care_is_continuing(self):
        old_visit = activity("old-visit", "appointment", "contact", "completed")

        result = build_overview(view_for(old_visit, stage="recovery"), {})

        self.assertEqual(result["headline"], "Your current plan is not recorded")
        self.assertEqual(result["selection"]["reason"], "no_current_applicable_care_recorded")

    def test_actionable_patient_instruction_precedes_pointer_to_attached_plan(self):
        pointer = activity("pointer", "instruction", "care", "active",
                           fact={"text": "Instructions are recorded in the attached discharge plan."})
        concrete = activity("concrete", "instruction", "care", "active",
                            fact={"text": "Wear the protective shoe whenever standing or walking.",
                                  "patient_action": True, "responsible_party": "patient"})
        pointer_item = {"activity_id": "pointer", "track_id": "case", "activity_type": "care",
                        "bucket": "now", "patient_title": "Device instructions",
                        "patient_text": "Instructions are recorded in the attached discharge plan."}
        concrete_item = {"activity_id": "concrete", "track_id": "case", "activity_type": "care",
                         "bucket": "now", "responsibility_label": "You",
                         "patient_title": "Walking with your protective shoe",
                         "patient_text": "Wear the protective shoe whenever standing or walking."}
        summary = {"today": [pointer_item, concrete_item]}

        result = build_overview(view_for(pointer, concrete), summary)

        self.assertEqual(result["actions"][0]["activity_id"], "concrete")

    def test_requested_test_waits_for_booking_not_result(self):
        view = view_for(activity("test"))
        result = build_overview(view, {})
        self.assertEqual(result["waiting"]["kind"], "booking")
        self.assertIn("No date or time has been booked yet", result["description"])
        self.assertEqual(result["waiting"]["responsible_party"], "unknown")
        self.assertNotIn("will call", str(result))

    def test_booked_sample_without_a_patient_task_is_the_next_arrangement(self):
        encounter = "visit-1"
        episode = "respiratory-episode"
        order = activity("pcr-order", "order", "test", "ordered", fact={
            "activity_name": "Nasopharyngeal respiratory virus PCR panel",
            "encounter_id": encounter, "episode_id": episode,
            "text": "A respiratory-virus PCR panel was ordered.",
        })
        booking = activity("pcr-booking", "appointment", "test", "booked", fact={
            "activity_name": "Nasopharyngeal respiratory virus PCR panel collection",
            "encounter_id": encounter, "episode_id": episode,
            "text": "The nasopharyngeal sample-collection slot is booked for 09:45.",
        }, planned_start="2026-11-01T09:45:00+02:00")
        booking["patient_display"] = {
            "scheduled_start": booking["planned_start"],
            "location": "North Health Centre, sampling reception",
            "preparation": ["You do not need to fast."],
            "arrangement_context": {"state": "scheduled", "is_current_arrangement": True},
        }
        view = view_for(order, booking)
        view["as_of"] = "2026-11-01T09:30:00+02:00"

        result = build_overview(view, {})

        self.assertEqual(result["next_arrangement"]["activity_id"], "pcr-booking")
        self.assertEqual(result["next_arrangement"]["scheduled_start"], booking["planned_start"])
        self.assertEqual(result["next_arrangement"]["location"], "North Health Centre, sampling reception")
        self.assertEqual(result["next_arrangement"]["preparation"], ["You do not need to fast."])
        self.assertIsNone(result["waiting"])

    def test_booking_for_another_test_does_not_hide_an_unarranged_order(self):
        encounter = "visit-1"
        episode = "respiratory-episode"
        pcr_order = activity("pcr-order", "order", "test", "ordered", fact={
            "activity_name": "Nasopharyngeal respiratory virus PCR panel",
            "encounter_id": encounter, "episode_id": episode,
            "text": "A respiratory-virus PCR panel was ordered.",
        })
        xray_order = activity("xray-order", "order", "test", "ordered", title="Chest X-ray", fact={
            "activity_name": "Chest X-ray",
            "encounter_id": encounter, "episode_id": episode,
            "clinical_time": "2026-11-01T11:00:00+02:00",
            "text": "A chest X-ray was ordered.",
        })
        booking = activity("pcr-booking", "appointment", "test", "booked", fact={
            "activity_name": "Nasopharyngeal respiratory virus PCR panel collection",
            "encounter_id": encounter, "episode_id": episode,
            "text": "The nasopharyngeal sample-collection slot is booked for 09:45.",
        }, planned_start="2026-11-01T09:45:00+02:00")
        view = view_for(pcr_order, xray_order, booking)
        view["as_of"] = "2026-11-01T09:30:00+02:00"

        result = build_overview(view, {})

        self.assertEqual(result["next_arrangement"]["activity_id"], "pcr-booking")
        self.assertEqual(result["waiting"]["activity_id"], "xray-order")
        self.assertIn("Chest X-ray has been requested", result["waiting"]["text"])

    def test_one_booking_does_not_choose_between_two_similar_test_orders(self):
        encounter = "visit-1"
        episode = "respiratory-episode"
        first_order = activity("pcr-order-1", "order", "test", "ordered", fact={
            "activity_name": "Nasopharyngeal respiratory virus PCR panel",
            "encounter_id": encounter, "episode_id": episode,
            "text": "A respiratory-virus PCR panel was ordered.",
        })
        second_order = activity("pcr-order-2", "order", "test", "ordered", fact={
            "activity_name": "Nasopharyngeal respiratory virus PCR panel",
            "encounter_id": encounter, "episode_id": episode,
            "clinical_time": "2026-11-01T11:00:00+02:00",
            "text": "A second respiratory-virus PCR panel was ordered.",
        })
        booking = activity("pcr-booking", "appointment", "test", "booked", fact={
            "activity_name": "Nasopharyngeal respiratory virus PCR panel collection",
            "encounter_id": encounter, "episode_id": episode,
            "text": "The nasopharyngeal sample-collection slot is booked for 09:45.",
        }, planned_start="2026-11-01T09:45:00+02:00")
        view = view_for(first_order, second_order, booking)
        view["as_of"] = "2026-11-01T09:30:00+02:00"

        result = build_overview(view, {})

        self.assertEqual(result["next_arrangement"]["activity_id"], "pcr-booking")
        self.assertEqual(result["waiting"]["kind"], "booking")

    def test_waiting_sentence_does_not_repeat_an_order_state_from_the_test_title(self):
        for title, subject in (("Hearing test requested", "Hearing test"),
                               ("Chest X-ray ordered", "Chest X-ray"),
                               ("Knee ultrasound has been requested", "Knee ultrasound"),
                               ("Skin scan was ordered", "Skin scan")):
            with self.subTest(title=title):
                view = view_for(activity("test", patient_display={"patient_title": title}))
                original = deepcopy(view)
                result = build_overview(view, {})
                self.assertEqual(result["description"],
                                 f"{subject} has been requested. No date or time has been booked yet.")
                self.assertEqual(result["waiting"]["source_keys"], ["source-test"])
                self.assertEqual(view, original)

    def test_collected_sample_waits_for_result_not_repeat_collection(self):
        result = build_overview(view_for(activity("test", "procedure", status="completed")), {})
        self.assertEqual(result["waiting"]["kind"], "result")
        self.assertEqual(result["action"]["kind"], "not_recorded")

    def test_result_wait_names_a_recorded_phone_contact_when_one_is_arranged(self):
        sample = activity("sample", "procedure", status="performed")
        waiting = {"activity_id": "sample", "track_id": "case", "status": "waiting", "bucket": "waiting",
                   "patient_title": "Waiting for your test result",
                   "patient_text": "The sample was collected and sent to the laboratory. The result has not arrived yet.",
                   "fact_ids": ["fact-sample"], "source_keys": ["source-sample"]}
        call = {"activity_id": "call", "track_id": "case", "activity_type": "contact", "item_type": "appointment",
                "status": "booked", "bucket": "scheduled", "scheduled_start": "2026-11-02T12:00:00+02:00",
                "patient_title": "Doctor results call", "patient_text": "The doctor will call you.",
                "contact": {"mode": "phone", "who_contacts_whom": "The doctor will call you."},
                "fact_ids": ["fact-call"], "source_keys": ["source-call"]}
        result = build_overview(view_for(sample), {"sections": {"waiting": [waiting]}, "next_arrangement": call})
        self.assertEqual(result["waiting"]["responsible_party"], "care_team")
        self.assertIn("doctor will call you", result["waiting"]["responsibility_text"].lower())
        self.assertIn("source-call", result["waiting"]["source_keys"])
        self.assertEqual(result["next_arrangement"]["activity_id"], "call")

    def test_waiting_names_the_completed_sample_instead_of_an_anonymous_test(self):
        sample = activity("biopsy", "procedure", status="performed",
                          patient_display={"patient_title": "Skin biopsy sample"})
        result = build_overview(view_for(sample), {})
        self.assertEqual(result["waiting"]["text"],
                         "Skin biopsy sample has been collected. The result has not been recorded yet.")

    def test_waiting_does_not_repeat_a_completion_word_already_in_the_sample_name(self):
        sample = activity("nose", "procedure", status="performed",
                          patient_display={"patient_title": "A sample from the back of the nose collected"})
        result = build_overview(view_for(sample), {})
        self.assertEqual(result["waiting"]["text"],
                         "A sample from the back of the nose has been collected. The result has not been recorded yet.")

    def test_explicit_sample_wait_keeps_its_explanation_not_a_completed_waiting_status(self):
        sample = activity("sample", "procedure", status="performed",
                          patient_display={"patient_title": "Nose or throat sample"})
        explanation = "The sample was collected and sent to the laboratory. The result has not arrived yet."
        waiting = {"activity_id": "sample", "track_id": "case", "status": "waiting", "bucket": "waiting",
                   "patient_title": "Waiting for your test result", "patient_text": explanation,
                   "clinical_time": "2026-11-01T10:01:00+02:00",
                   "source_keys": ["source-sample"], "fact_ids": ["fact-sample"]}
        result = build_overview(view_for(sample), {"sections": {"waiting": [waiting]}})
        self.assertEqual(result["waiting"]["text"], explanation)
        self.assertNotIn("result is complete", result["waiting"]["text"])

    def test_waiting_status_title_cannot_replace_the_recorded_test_name(self):
        sample = activity("sample", "procedure", status="performed",
                          patient_display={"patient_title": "Waiting for your test result"},
                          fact={"patient_title": "Skin biopsy sample"})
        result = build_overview(view_for(sample), {})
        self.assertEqual(result["waiting"]["text"],
                         "Skin biopsy sample has been collected. The result has not been recorded yet.")
        self.assertNotIn("Waiting", result["waiting"]["text"])

    def test_related_escort_assignment_is_cited_without_borrowing_unrelated_staff_work(self):
        operation = activity("operation", "procedure", "procedure", "planned", phase="treatment",
                             fact={"source_key": "source-preparation", "episode_id": "episode-one"})
        escort = activity("escort", "work_plan", "care", "planned", fact={
            "source_key": "source-preparation", "episode_id": "episode-one",
            "activity_name": "Staff escort to procedure", "text": "Staff will escort you to the procedure room."})
        medication = activity("medicine", "work_plan", "care", "planned", fact={
            "source_key": "source-preparation", "episode_id": "episode-one",
            "activity_name": "Medication recording", "text": "The nurse will record medicine delivery."})
        waiting = {"activity_id": "operation", "track_id": "case", "status": "planned",
                   "bucket": "waiting", "patient_text": "Your procedure is planned for tomorrow.",
                   "source_keys": ["source-preparation"], "fact_ids": ["fact-operation"]}
        result = build_overview(view_for(operation, escort, medication), {"sections": {"waiting": [waiting]}})
        self.assertEqual(result["waiting"]["responsible_party"], "care_team")
        self.assertEqual(result["waiting"]["responsibility_text"], "Staff will escort you to the procedure room.")
        self.assertEqual(result["waiting"]["responsibility_fact_ids"], ["fact-escort"])
        self.assertEqual(set(result["waiting"]["fact_ids"]), {"fact-operation", "fact-escort"})
        self.assertNotIn("fact-medicine", result["waiting"]["fact_ids"])

        # Two procedures in one note do not prove which one this escort is for.
        other = deepcopy(operation)
        other.update(id="other-operation", title="other-operation")
        other["facts"][0].update(fact_id="fact-other-operation", activity_name="Other procedure")
        ambiguous = build_overview(view_for(operation, other, escort), {"sections": {"waiting": [waiting]}})
        self.assertEqual(ambiguous["waiting"]["responsible_party"], "unknown")

        unrelated = deepcopy(escort)
        unrelated["facts"][0]["episode_id"] = "other-episode"
        separate = build_overview(view_for(operation, unrelated), {"sections": {"waiting": [waiting]}})
        self.assertEqual(separate["waiting"]["responsible_party"], "unknown")

    def test_linked_result_review_adds_its_own_fact_and_source_references(self):
        sample = activity("biopsy", "procedure", status="performed", fact={
            "episode_id": "episode-one", "activity_name": "Skin biopsy sample"},
            patient_display={"patient_title": "Skin biopsy sample"})
        review = activity("review", "work_plan", "communication", "planned", fact={
            "episode_id": "episode-one", "activity_name": "Skin biopsy result review",
            "text": "The physician will contact you about the biopsy result.",
            "source_links": [{"recordKey": "source-biopsy", "relation": "based-on-order"}]})
        result = build_overview(view_for(sample, review), {})
        self.assertEqual(result["waiting"]["responsible_party"], "care_team")
        self.assertEqual(set(result["waiting"]["source_keys"]), {"source-biopsy", "source-review"})
        self.assertEqual(set(result["waiting"]["fact_ids"]), {"fact-biopsy", "fact-review"})

    def test_result_without_plan_does_not_invent_phone_call_or_diagnosis(self):
        test = activity("test", "result", status="final", fact={"text": "Normal test threshold."})
        report = {"activity_id": "test", "activity_ids": ["test"], "track_id": "case",
                  "source_keys": ["source-test"], "fact_ids": ["fact-test"],
                  "patient_text": "Normal test threshold.", "clinical_time": test["clinical_time"]}
        result = build_overview(view_for(test), {"results": [report]})
        self.assertEqual(result["kind"], "result")
        self.assertIsNone(result["waiting"])
        self.assertIsNone(result["next_arrangement"])
        self.assertIn("nothing new for you to do", result["action"]["text"])
        self.assertNotIn("will call", str(result))

    def test_result_mentioned_in_a_care_note_is_not_headlined_as_a_test_report(self):
        screen = activity("red-flag-screen", "result", "test", "reported", fact={
            "fact_type": "result", "activity_name": "Red-flag symptom screen",
            "text": "The patient denies shortness of breath, chest pain, confusion, and difficulty drinking.",
            "is_negated": True,
        })
        recap = {"activity_id": "red-flag-screen", "activity_ids": ["red-flag-screen"],
                 "track_id": "case", "source_keys": ["source-triage"],
                 "fact_ids": ["fact-red-flag-screen"],
                 "patient_text": "The patient denies shortness of breath, chest pain, confusion, and difficulty drinking.",
                 "clinical_time": screen["clinical_time"], "source_kind": "clinical_recap",
                 "review_status": "not_recorded"}

        result = build_overview(view_for(screen), {"results": [recap]})

        self.assertNotEqual(result["kind"], "result")
        self.assertNotEqual(result["headline"], "Your test result is available")

    def test_formal_report_remains_eligible_for_the_test_result_headline(self):
        test = activity("test", "result", status="final", fact={
            "activity_name": "Influenza A PCR", "text": "Influenza A was detected."})
        report = {"activity_id": "test", "activity_ids": ["test"], "track_id": "case",
                  "source_keys": ["source-test"], "fact_ids": ["fact-test"],
                  "patient_text": "Influenza A was detected.", "clinical_time": test["clinical_time"],
                  "source_kind": "formal_report", "review_status": "not_recorded"}

        result = build_overview(view_for(test), {"results": [report]})

        self.assertEqual(result["kind"], "result")
        self.assertEqual(result["headline"], "Your test result is available")

    def test_available_report_keeps_a_unique_planned_secure_message_on_the_homepage(self):
        test = activity("pcr-report", "result", "test", "final", fact={
            "fact_id": "fact-pcr-report", "episode_id": "respiratory-episode",
            "activity_name": "Respiratory PCR", "text": "Influenza A was detected.",
            "evidence_quotes": ["Influenza A was detected."],
            "source_identity": ["system", "patient", "pcr-report"], "source_revision": "r1",
        })
        report = {"activity_id": "pcr-report", "activity_ids": ["pcr-report"],
                  "track_id": "case", "fact_ids": ["fact-pcr-report"],
                  "source_keys": ["source-pcr-report"], "source_kind": "formal_report",
                  "report_fact_ids": ["fact-pcr-report"], "report_source_keys": ["source-pcr-report"],
                  "clinical_time": test["clinical_time"], "report_time": test["clinical_time"],
                  "review_status": "awaiting_contact", "patient_text": "Influenza A was detected.",
                  "result_contact": {"state": "scheduled", "contact_mode": "message",
                                      "activity_id": "message-plan", "track_id": "case",
                                      "fact_ids": ["fact-message-plan"], "source_keys": ["source-message-plan"],
                                      "patient_text": "Your doctor plans to send a secure message about this result."}}
        view = view_for(test)
        view["source_documents"] = {"source-pcr-report": {
            "key": "source-pcr-report", "source_identity": ["system", "patient", "pcr-report"],
            "source_revision": "r1", "clinical_time": test["clinical_time"],
            "content": "Influenza A was detected.",
        }}
        summary = {"results": [report]}

        result = build_overview(view, summary)

        self.assertEqual(result["kind"], "result")
        self.assertEqual(result["waiting"]["kind"], "contact")
        self.assertIn("secure message", result["waiting"]["text"])
        self.assertIn("has not been sent yet", result["waiting"]["text"])
        self.assertFalse(result["waiting"].get("responsibility_text"))
        self.assertEqual(result["waiting"]["source_keys"], ["source-message-plan"])

    def test_sent_secure_message_does_not_remain_a_homepage_waiting_task(self):
        test = activity("pcr-report", "result", "test", "final", fact={
            "fact_id": "fact-pcr-report", "activity_name": "Respiratory PCR",
            "text": "Influenza A was detected.",
            "evidence_quotes": ["Influenza A was detected."],
            "source_identity": ["system", "patient", "pcr-report"], "source_revision": "r1"})
        report = {"activity_id": "pcr-report", "activity_ids": ["pcr-report"],
                  "track_id": "case", "fact_ids": ["fact-pcr-report"],
                  "source_keys": ["source-pcr-report"], "source_kind": "formal_report",
                  "report_fact_ids": ["fact-pcr-report"], "report_source_keys": ["source-pcr-report"],
                  "clinical_time": test["clinical_time"], "report_time": test["clinical_time"],
                  "review_status": "reviewed", "patient_text": "Influenza A was detected.",
                  "result_contact": {"state": "recorded", "contact_mode": "message",
                                      "activity_id": "message", "fact_ids": ["fact-message"],
                                      "source_keys": ["source-message"],
                                      "patient_text": "A message about these results was sent to you."}}
        view = view_for(test)
        view["source_documents"] = {"source-pcr-report": {
            "key": "source-pcr-report", "source_identity": ["system", "patient", "pcr-report"],
            "source_revision": "r1", "clinical_time": test["clinical_time"],
            "content": "Influenza A was detected.",
        }}

        result = build_overview(view, {"results": [report]})

        self.assertIsNone(result["waiting"])

    def test_current_assessment_precedes_a_result_repeated_in_the_same_review(self):
        assessment = activity("assessment", "diagnosis", "diagnosis", "confirmed", phase="assessment", fact={
            "source_key": "source-review", "text": "Your current condition has an unconfirmed cause."})
        test = activity("test", "result", status="final", fact={"source_key": "source-review"})
        report = {"activity_id": "test", "activity_ids": ["test"], "track_id": "case",
                  "source_keys": ["source-review"], "patient_text": "The earlier result was corrected.",
                  "clinical_time": test["clinical_time"], "review_status": "awaiting_discussion"}
        view = view_for(assessment, test)
        view["summary"] = {"current_diagnoses": [{"activity_id": "assessment"}]}
        result = build_overview(view, {"results": [report]})
        self.assertEqual(result["kind"], "assessment")
        self.assertEqual(result["headline"], "What your doctor recorded")
        self.assertEqual(result["description"], "Your current condition has an unconfirmed cause.")
        self.assertEqual(result["fact_ids"], ["fact-assessment"])

        # A genuinely later, separate report still needs patient attention.
        test["facts"][0].update(source_key="source-new-test", clinical_time="2026-11-01T11:00:00+02:00")
        test["source_keys"] = ["source-new-test"]
        report.update(source_keys=["source-new-test"], clinical_time="2026-11-01T11:00:00+02:00")
        later = build_overview(view_for(assessment, test), {"results": [report]})
        self.assertEqual(later["kind"], "result")

    def test_date_only_discharge_is_current_context_when_its_note_repeats_a_result(self):
        discharge = activity("discharge", "care_transition", "care", "completed", phase="recovery", fact={
            "source_key": "source-discharge", "occurred_at": "2026-11-01",
            "text": "The patient was discharged home after hospital care."})
        test = activity("test", "result", status="reported", fact={"source_key": "source-discharge"})
        report = {"activity_id": "test", "activity_ids": ["test"], "track_id": "case",
                  "source_keys": ["source-discharge"], "clinical_time": test["clinical_time"],
                  "patient_text": "The earlier scan result is repeated in the discharge note."}
        result = build_overview(view_for(discharge, test), {"results": [report]})
        self.assertEqual(result["kind"], "home_care")
        self.assertEqual(result["fact_ids"], ["fact-discharge"])
        self.assertIsNone(discharge.get("performed_start"))

        test["facts"][0].update(source_key="source-new-report", clinical_time="2026-11-01T11:00:00+02:00")
        test["source_keys"] = ["source-new-report"]
        report.update(source_keys=["source-new-report"], clinical_time="2026-11-01T11:00:00+02:00")
        later = build_overview(view_for(discharge, test), {"results": [report]})
        self.assertEqual(later["kind"], "result")

    def test_booking_preserves_details_and_does_not_cover_current_care(self):
        care = activity("care", "instruction", "care", "active",
                        fact={"patient_action": True, "responsible_party": "patient"})
        item = {"activity_id": "care", "track_id": "case", "status": "active", "patient_text": "Keep the recorded dressing dry.", "responsibility_label": "You"}
        booking = {"activity_id": "visit", "track_id": "case", "status": "booked", "bucket": "scheduled",
                   "scheduled_start": "2026-11-09T10:00+02:00", "scheduled_end": "2026-11-09T10:30+02:00",
                   "arrival_time": "2026-11-09T09:50+02:00", "location": "Clinic B, ground floor",
                   "preparation": ["Bring your medicine list"], "contact": {"mode": "in_person"}}
        source_summary = {"today": [item], "next_arrangement": booking}
        result = build_overview(view_for(care), source_summary)
        self.assertEqual(result["kind"], "care")
        self.assertEqual(result["action"]["text"], item["patient_text"])
        self.assertEqual(result["next_arrangement"], booking)
        result["next_arrangement"]["preparation"].append("changed")
        self.assertEqual(len(booking["preparation"]), 1)

    def test_staff_work_plan_is_not_a_patient_appointment(self):
        staff = activity("staff", "work_plan", "communication", "planned")
        result = build_overview(view_for(staff), {"next_arrangement": {
            "activity_id": "staff", "status": "planned", "track_id": "case", "scheduled_start": "2026-11-02"}})
        self.assertIsNone(result["next_arrangement"])

    def test_newer_long_term_record_does_not_replace_hospital_context(self):
        admission = activity("admission", "care_transition", "contact", "completed",
                             fact={"text": "The patient was admitted for hospital treatment."})
        device = activity("device", "instruction", "care", "active", clinical_time="2026-11-01T11:00+02:00")
        view = view_for(admission, track_id="acute", stage="treatment")
        view["tracks"].append({"id": "long-term", "current_stage": "ongoing", "status": "active", "activities": [device]})
        result = build_overview(view, {"today": [{"activity_id": "device", "track_id": "long-term", "status": "active", "patient_text": "Use your recorded device plan."}]})
        self.assertEqual(result["track_id"], "acute")
        self.assertIn("hospital", result["headline"])
        self.assertEqual(result["continuing_tracks"][0]["track_id"], "long-term")

    def test_closed_acute_episode_does_not_close_long_term_care(self):
        resolved = activity("closure", "outcome", "care", "completed",
                            fact={"text": "The acute care episode is resolved."})
        view = view_for(resolved, track_id="acute", stage="ongoing")
        view["tracks"].append({"id": "long-term", "current_stage": "ongoing", "status": "active", "activities": [
            activity("monitor", "instruction", "care", "active")]})
        result = build_overview(view, {})
        self.assertEqual(result["track_id"], "long-term")
        self.assertNotEqual(result["kind"], "complete")

    def test_cancelled_and_old_booking_do_not_appear_as_current(self):
        old = {"activity_id": "old", "track_id": "case", "status": "cancelled", "scheduled_start": "2026-11-02"}
        new = {"activity_id": "new", "track_id": "case", "status": "booked", "scheduled_start": "2026-11-04"}
        result = build_overview(view_for(activity("new", "appointment", "contact", "booked")), {
            "next_arrangement": old, "sections": {"scheduled": [old, new]}})
        self.assertEqual(result["next_arrangement"]["activity_id"], "new")

    def test_unconfirmed_completion_cannot_return_from_a_stale_primary_booking(self):
        old = activity("results-call", "appointment", "contact", "planned", arrangement_context={
            "state": "completion_unconfirmed", "is_current_arrangement": False,
            "notice": "A telephone assessment is recorded. Completion of the earlier results call is unconfirmed."})
        future = activity("nurse-call", "appointment", "contact", "booked")
        old_card = {"activity_id": old["id"], "track_id": "case", "activity_type": "contact",
                    "status": "planned", "bucket": "scheduled", "scheduled_start": "2026-11-01T12:00+02:00",
                    "contact": {"mode": "phone", "who_contacts_whom": "The doctor will call you."}}
        future_card = {**old_card, "activity_id": future["id"], "status": "booked",
                       "scheduled_start": "2026-11-09T10:00+02:00"}
        view = view_for(old, future)
        summary = {"primary_next_action": old_card, "next_arrangement": old_card,
                   "arrangements": [old_card], "sections": {"scheduled": [old_card, future_card]}}
        before = deepcopy((view, summary))
        found = build_overview(view, summary)
        self.assertEqual(found["next_arrangement"]["activity_id"], future["id"])
        self.assertEqual([a["activity_id"] for a in found["arrangements"]], [future["id"]])
        self.assertEqual((view, summary), before)

    def test_unconfirmed_legacy_card_does_not_become_an_arrangement(self):
        old = activity("results-call", "appointment", "contact", "planned")
        card = {"activity_id": old["id"], "track_id": "case", "activity_type": "contact",
                "status": "planned", "bucket": "scheduled", "scheduled_start": "2026-11-01T12:00+02:00",
                "arrangement_context": {"state": "completion_unconfirmed", "is_current_arrangement": False}}
        found = build_overview(view_for(old), {"next_arrangement": card, "primary_next_action": card})
        self.assertIsNone(found["next_arrangement"])
        self.assertEqual(found["arrangements"], [])

    def test_does_not_mutate_inputs(self):
        view, summary = view_for(activity("test")), {"today": [], "results": []}
        before = deepcopy((view, summary))
        build_overview(view, summary)
        self.assertEqual((view, summary), before)


if __name__ == "__main__":
    unittest.main()
