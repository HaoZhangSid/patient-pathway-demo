"""Source dates, mixed permissions and finite doses; no clinical inference."""
from copy import deepcopy
import unittest

from pathway_generator.instruction_applicability import annotate_applicability, fact_is_current_patient_task
from pathway_generator.presentation import add_care_steps, patient_display, _apply_patient_copy
from pathway_generator.temporal_instructions import temporal_fact_lines, unique_instant


MIXED = ("For the planned procedure tomorrow morning, no solid food is allowed from midnight "
         "and clear water is allowed until 07:30 under the anaesthetist's instructions.")


def row(text=MIXED, **changes):
    value = dict(fact_id="instruction", source_key="source", source_revision="r1",
                 source_identity=["hospital", "patient", "source"], authored_at="2025-10-05T16:00:00+03:00",
                 clinical_time="2025-10-05T16:00:00+03:00", received_at="2025-10-08T09:00:00+03:00",
                 fact_type="instruction", activity_type="procedure", activity_name="Preparation", care_track="care",
                 status="planned", text=text, evidence_quotes=[text], details=[], patient_action=True,
                 responsible_party="patient", explicit_id="procedure", is_historical=False, is_negated=False,
                 instruction_scope={"kind": "event", "reference_id": "procedure", "text": text, "evidence_quotes": [text]})
    value.update(changes)
    return value


def activity(facts):
    return dict(id="activity", title="Procedure", text=facts[0]["text"], activity_type="procedure", track_id="care",
                status="planned", phase="treatment", display_kind="activity", facts=facts,
                source_keys=["source"], clinical_time=facts[0]["clinical_time"], planned_start="2025-10-06")


def source(text=MIXED, **changes):
    value = {"source": dict(key="source", source_revision="r1", authored_at="2025-10-05T16:00:00+03:00",
                            clinical_time="2025-10-05T16:00:00+03:00", preparation=text, scheduledStart="2025-10-06")}
    value["source"].update(changes)
    return value


class TemporalInstructionTests(unittest.TestCase):
    def rebuilt_view(self, text, as_of="2026-02-12T09:00:00+02:00", **changes):
        values = dict(clinical_time="2026-02-10T09:00:00+02:00", authored_at="2026-02-10T09:00:00+02:00",
                      instruction_scope={"kind": "time_window", "starts_at": "2026-02-11T10:00:00+02:00",
                                         "ends_at": "2026-02-11T10:30:00+02:00", "text": text, "evidence_quotes": [text]})
        values.update(changes)
        f = row(text, **values)
        a = activity([deepcopy(f)])
        a.update(planned_start=None, planned_end=None, arrival_time=None)
        documents = source(text, content=text, preparation="", scheduledStart=None,
                           clinical_time=f["clinical_time"], authored_at=f["authored_at"])
        view = {"patient_id": "technical-patient", "version": 1, "as_of": as_of,
                "tracks": [{"id": "care", "title": "Care", "activities": [a]}],
                "summary": {}, "source_documents": deepcopy(documents)}
        add_care_steps(view)
        self.assertEqual(a["facts"], [f])
        self.assertEqual(view["source_documents"], documents)
        return view, a

    def test_old_time_specific_instruction_details_use_shared_readable_copy(self):
        text = ("Osteomyelitis has not been confirmed. The wound is not fully epithelialized. "
                "She was haemodynamically stable. Attend at 2026-02-11T10:00:00+02:00.")
        view, a = self.rebuilt_view(text)
        bundle = a["temporal_instructions"]["instruction"]
        item = bundle["context_items"][0]
        self.assertEqual(item["state"], "ended")
        self.assertIn("bone infection has not been confirmed", item["display_text"].lower())
        self.assertIn("not fully covered with new skin", item["display_text"])
        self.assertIn("stable in terms of blood circulation", item["display_text"])
        self.assertIn("Wednesday 11 February 2026 at 10:00", item["display_text"])
        self.assertEqual(item["exact_quote"], text)
        self.assertEqual(bundle["current_lines"], [])
        self.assertEqual(a["patient_display"]["temporal_context_items"][0]["display_text"], item["display_text"])
        # 旧保存页重新整理时也必须得到同一显示，不能只让新生成结果生效。
        saved = deepcopy(view)
        saved["summary"]["presentation_version"] = "old"
        saved["tracks"][0]["activities"][0]["temporal_instructions"]["instruction"]["context_items"][0]["display_text"] = text
        add_care_steps(saved)
        self.assertEqual(saved["tracks"][0]["activities"][0]["temporal_instructions"]["instruction"], bundle)

    def test_current_and_future_instruction_copy_does_not_change_applicability(self):
        text = "If osteomyelitis remains possible, attend at 2026-02-11T10:00:00+02:00."
        for when, state in (("2026-02-10T09:00:00+02:00", "upcoming"),
                            ("2026-02-11T10:10:00+02:00", "current")):
            with self.subTest(state=state):
                _, a = self.rebuilt_view(text, when)
                bundle = a["temporal_instructions"]["instruction"]
                item = bundle["items"][0]
                self.assertEqual(item["state"], state)
                self.assertIn("If bone infection remains possible", item["display_text"])
                self.assertIn("Wednesday 11 February 2026 at 10:00", item["display_text"])
                self.assertEqual(bundle["current_lines"], [item["display_text"]] if state == "current" else [])

    def test_temporal_display_keeps_exact_evidence_and_distinct_clause_identity(self):
        a = activity([row()])
        annotate_applicability([a], "2025-10-06T08:25:00+03:00", source())
        raw_bundle = a["temporal_instructions"]
        original = deepcopy(a["temporal_instructions"])
        a["patient_display"] = patient_display(a, [a])
        display_original = deepcopy(a["patient_display"])
        view = {"tracks": [{"id": "care", "activities": [a]}], "summary": {}, "patient_summary": {}}
        _apply_patient_copy(view)
        self.assertEqual(raw_bundle, original)
        for before, after in zip(original["instruction"]["items"], a["temporal_instructions"]["instruction"]["items"]):
            self.assertEqual({k: v for k, v in before.items() if k != "display_text"},
                             {k: v for k, v in after.items() if k != "display_text"})
        self.assertNotEqual(original["instruction"]["items"][0]["item_id"], original["instruction"]["items"][1]["item_id"])
        self.assertEqual(display_original["preparation_items"][0]["exact_quote"], a["patient_display"]["preparation_items"][0]["exact_quote"])
        # 整理的是副本，之前取得的派生结构也不能被原地改写。
        self.assertEqual(original["instruction"]["context_items"][0]["exact_quote"], MIXED[MIXED.find("clear water"):])

    def test_complex_insulin_temporal_copy_keeps_dose_conditions_and_word_help(self):
        text = ("If glucose is below 4 mmol/L, do not give the planned 6 units of insulin. "
                "Contact the team for osteomyelitis before 2026-02-11T10:00:00+02:00.")
        _, a = self.rebuilt_view(text, activity_type="medication")
        copy = a["temporal_instructions"]["instruction"]["context_items"][0]["display_text"]
        self.assertIn("If glucose is below 4 mmol/L, do not give the planned 6 units of insulin.", copy)
        self.assertIn("osteomyelitis", copy)
        self.assertIn("Wednesday 11 February 2026 at 10:00", copy)
        self.assertTrue(any(entry["term_id"] == "osteomyelitis" for entry in a["patient_display"]["fact_language"]["instruction"]["language_explanations"]))

    def test_temporal_copy_respects_approved_wording_and_preserves_date_precision(self):
        text = "Ask the team whether osteomyelitis has been confirmed."
        a = activity([row(text, instruction_scope={"kind": "time_window", "ends_at": "2025-10-06"})])
        a["patient_wording_overrides"] = {"patient_explanation": text}
        annotate_applicability([a], "2025-10-07", source(text, content=text, preparation=""))
        a["patient_display"] = patient_display(a, [a])
        _apply_patient_copy({"tracks": [{"id": "care", "activities": [a]}], "summary": {}, "patient_summary": {}})
        self.assertEqual(a["temporal_instructions"]["instruction"]["context_items"][0]["display_text"], text)
        for stamp, wanted in (("2026-02-11T08:00:00Z", "11 February 2026 at 10:00"),
                              ("2026-07-11T07:00:00Z", "11 July 2026 at 10:00"),
                              ("2026-02-11", "11 February 2026")):
            with self.subTest(stamp=stamp):
                _, a = self.rebuilt_view(f"For osteomyelitis, attend on {stamp}.")
                copy = a["temporal_instructions"]["instruction"]["context_items"][0]["display_text"]
                self.assertIn(wanted, copy)
                if len(stamp) == 10:
                    self.assertNotIn("00:00", copy)

    def test_mixed_permission_expires_without_removing_fasting_or_changing_source(self):
        original = row()
        a = activity([deepcopy(original)])
        annotate_applicability([a], "2025-10-06T08:25:00+03:00", source())
        self.assertEqual(a["facts"], [original])
        bundle = a["temporal_instructions"]["instruction"]
        food, water = bundle["items"]
        self.assertEqual((food["state"], water["state"]), ("current", "ended"))
        self.assertEqual(water["ends_at"], "2025-10-06T07:30:00+03:00")
        self.assertEqual(water["quote_field"], "preparation")
        start, end = water["quote_span"]
        self.assertEqual(MIXED[start:end], water["exact_quote"])
        display = patient_display(a, [a])
        self.assertTrue(display["preparation_resolved"])
        current = " ".join([display["patient_text"], *display["preparation"], *display["facts_text"]])
        self.assertIn("6 October 2025", current)
        self.assertNotIn("tomorrow", current)
        self.assertNotIn("clear water", current.lower())
        self.assertNotIn("do not drink", current.lower())

    def test_same_source_at_0700_preserves_permission_and_arrival_does_not_move_tomorrow(self):
        a = activity([row()])
        annotate_applicability([a], "2025-10-06T07:00:00+03:00", source())
        self.assertEqual([i["state"] for i in a["temporal_instructions"]["instruction"]["items"]], ["current", "current"])
        self.assertIn("6 October 2025", " ".join(temporal_fact_lines(a, a["facts"][0])))
        self.assertNotIn("9 October", " ".join(temporal_fact_lines(a, a["facts"][0])))

    def test_future_preparation_stays_on_its_own_booking_without_becoming_current(self):
        a = activity([row()])
        annotate_applicability([a], "2025-10-05T18:00:00+03:00", source())
        food = a["temporal_instructions"]["instruction"]["items"][0]
        self.assertEqual(food["state"], "upcoming")
        display = patient_display(a, [a])
        self.assertTrue(any("6 October 2025" in line and "no solid food" in line for line in display["preparation"]))
        self.assertEqual(display["future_preparation_items"][0]["state"], "upcoming")
        self.assertNotIn("no solid food", " ".join(temporal_fact_lines(a, a["facts"][0])))

    def test_separately_extracted_fasting_obeys_the_same_source_midnight_date(self):
        f = row("For the procedure on 6 October 2025 morning, no solid food is allowed from midnight.", evidence_quotes=[MIXED])
        a = activity([f])
        annotate_applicability([a], "2025-10-05T18:40:00+03:00", source())
        item = a["temporal_instructions"]["instruction"]["items"][0]
        self.assertEqual(item["starts_at"], "2025-10-06")
        self.assertEqual(item["state"], "upcoming")
        self.assertEqual(temporal_fact_lines(a, f), [])

    def test_recorded_relative_plan_copy_does_not_change_fact_or_applicability(self):
        text = "The surgeon planned a procedure for the following morning."
        f = row(text, fact_type="work_plan", patient_action=False, responsible_party="care_team")
        a = activity([deepcopy(f)])
        annotate_applicability([a], "2025-10-06T08:25:00+03:00", source(content=text, preparation="", scheduledStart=None))
        self.assertEqual(a["facts"], [f])
        self.assertNotIn("temporal_instructions", a)
        self.assertFalse(a["relative_fact_copy"]["instruction"]["affects_applicability"])
        self.assertEqual(a["instruction_applicability"]["instruction"]["state"], "unknown")
        self.assertIn("6 October 2025 (morning)", patient_display(a, [a])["patient_text"])

    def test_fulfilled_revision_keeps_explicit_original_context_for_relative_date(self):
        text = "The clinician planned a procedure for the following morning."
        f = row(text, fact_type="order", authored_at="2025-10-06T10:30:00+03:00",
                scheduled_start="2025-10-06", status="completed")
        a = activity([f])
        annotate_applicability([a], "2025-10-06T11:00:00+03:00", source(
            content=text, preparation="", authored_at="2025-10-06T10:30:00+03:00",
            clinical_time_meaning="original_record_clinical_context"))
        copy = a["relative_fact_copy"]["instruction"]
        self.assertEqual(copy["time_basis"]["anchor_field"], "clinical_time")
        self.assertIn("6 October 2025 (morning)", copy["display_text"])
        self.assertNotIn("7 October", copy["display_text"])

    def test_completed_exact_preparation_parent_ends_child_without_new_food_advice(self):
        fasting = row("No solid food is allowed from midnight.", evidence_quotes=[MIXED], explicit_id=None,
                      instruction_scope={"kind": "event", "stage": "For the planned procedure tomorrow morning", "evidence_quotes": [MIXED]})
        completion_quote = "The recorded procedure was performed."
        parent = row("Plan. Completion record: " + completion_quote, fact_id="parent", fact_type="order", status="completed",
                     source_key="arrangement", authored_at="2025-10-06T10:30:00+03:00",
                     details=[{"name": "preparation", "value": MIXED}, {"name": "arrangementId", "value": "procedure"},
                              {"name": "completionSourceId", "value": "performed-source"}], patient_action=False)
        performed = row(completion_quote, fact_id="actual", source_key="performed-source", fact_type="procedure", status="performed",
                        authored_at="2025-10-06T10:30:00+03:00", patient_action=False)
        documents = source(content=MIXED, preparation="")
        documents.update({"arrangement": {"content": parent["text"]}, "performed-source": {"content": completion_quote}})
        a = activity([fasting, parent, performed])
        original = deepcopy(a["facts"])
        annotate_applicability([a], "2025-10-06T11:00:00+03:00", documents)
        self.assertEqual(a["instruction_applicability"]["instruction"]["state"], "ended")
        self.assertEqual(a["instruction_applicability"]["instruction"]["reason"], "recorded_preparation_parent_completed")
        self.assertEqual(temporal_fact_lines(a, fasting), [])
        self.assertEqual(a["facts"], original)
        child = a["temporal_instructions"]["instruction"]["items"][0]
        self.assertEqual(child["parent_completion"]["fact_ids"], ["parent", "actual"])
        self.assertNotIn("may eat", child["display_text"])
        fasting["encounter_id"] = "new-stay"
        performed["encounter_id"] = "old-stay"
        a = activity([fasting, parent, performed])
        annotate_applicability([a], "2025-10-06T11:00:00+03:00", documents)
        self.assertNotEqual(a["instruction_applicability"]["instruction"]["state"], "ended")
        fasting.pop("encounter_id")
        performed.pop("encounter_id")
        newer = deepcopy(parent)
        newer.update(fact_id="same-parent-revision", source_key="same-parent-revision", source_revision="r2")
        documents["same-parent-revision"] = {"content": parent["text"]}
        a = activity([fasting, parent, newer, performed])
        annotate_applicability([a], "2025-10-06T11:00:00+03:00", documents)
        self.assertEqual(a["instruction_applicability"]["instruction"]["state"], "ended")
        # A shared procedure/ward is insufficient without the exact preparation.
        parent["details"][0]["value"] = "Bring the recorded mobility aid."
        a = activity([fasting, parent, performed])
        annotate_applicability([a], "2025-10-06T11:00:00+03:00", documents)
        self.assertEqual(a["instruction_applicability"]["instruction"]["state"], "current")
        parent["details"][0]["value"] = MIXED
        documents["performed-source"]["content"] = "No procedure completion is documented."
        a = activity([fasting, parent, performed])
        annotate_applicability([a], "2025-10-06T11:00:00+03:00", documents)
        self.assertEqual(a["instruction_applicability"]["instruction"]["state"], "unknown")

    def test_short_source_clause_ends_only_when_one_completed_arrangement_matches(self):
        text = "No solid food from midnight."
        quote = "No solid food from midnight"
        completion_quote = "Procedure: The surgeon performed the recorded procedure under general anaesthesia."
        fasting = row(text, evidence_quotes=[quote], explicit_id=None,
                      instruction_scope={"kind": "event", "stage": "from midnight",
                          "text": "from midnight", "evidence_quotes": [quote]},
                      encounter_id="stay-1")
        parent = row("Plan. Completion record: " + completion_quote, fact_id="parent",
                     fact_type="order", status="completed", source_key="arrangement",
                     authored_at="2025-10-06T10:30:00+03:00", encounter_id="stay-1",
                     details=[{"name": "preparation", "value": MIXED},
                              {"name": "arrangementId", "value": "procedure"},
                              {"name": "completionSourceId", "value": "performed-source"}],
                     patient_action=False)
        performed = row(completion_quote, fact_id="actual", source_key="performed-source",
                        fact_type="procedure", status="performed",
                        authored_at="2025-10-06T10:30:00+03:00", encounter_id="stay-1",
                        activity_type="procedure", patient_action=False,
                        evidence_quotes=[completion_quote])
        documents = source(content="Fasting and fluids: " + text, preparation="")
        documents.update({"arrangement": {"content": "Plan. Completion record: " + completion_quote,
                            "preparation": MIXED, "arrangementId": "procedure",
                            "completionSourceId": "performed-source", "completionQuote": completion_quote},
                          "performed-source": {"content": completion_quote}})
        a = activity([fasting, parent, performed])
        original = deepcopy(a["facts"])
        annotate_applicability([a], "2025-10-06T11:00:00+03:00", documents)
        state = a["instruction_applicability"]["instruction"]
        self.assertEqual((state["state"], state["reason"]),
                         ("ended", "recorded_preparation_parent_completed"))
        self.assertFalse(fact_is_current_patient_task(fasting, state))
        self.assertIsNone(temporal_fact_lines(a, fasting))
        self.assertEqual(a["facts"], original)

        second_parent = deepcopy(parent)
        second_parent.update(fact_id="second-parent", source_key="second-arrangement",
                             details=[{"name": "preparation", "value": MIXED},
                                      {"name": "arrangementId", "value": "another-procedure"},
                                      {"name": "completionSourceId", "value": "performed-source"}])
        documents["second-arrangement"] = {"content": "Plan. Completion record: " + completion_quote,
            "preparation": MIXED, "arrangementId": "another-procedure",
            "completionSourceId": "performed-source", "completionQuote": completion_quote}
        a = activity([fasting, parent, second_parent, performed])
        annotate_applicability([a], "2025-10-06T11:00:00+03:00", documents)
        self.assertEqual(a["instruction_applicability"]["instruction"]["state"], "unknown")

    def test_conflicting_arrangement_date_and_conditional_residue_are_not_executable(self):
        for text, sources in [(MIXED, source(scheduledStart="2025-10-07")),
                              (MIXED + " If nauseated, ask the nurse before drinking.",
                               source(MIXED + " If nauseated, ask the nurse before drinking."))]:
            a = activity([row(text)])
            annotate_applicability([a], "2025-10-06T08:25:00+03:00", sources)
            self.assertEqual(temporal_fact_lines(a, a["facts"][0]), [])
            self.assertTrue(a["temporal_instructions"]["instruction"]["context_items"])
            self.assertFalse(fact_is_current_patient_task(a["facts"][0], a["instruction_applicability"]["instruction"]))

    def test_ended_parent_ends_both_children(self):
        f = row(instruction_scope={"kind": "event", "reference_id": "procedure", "ends_at": "2025-10-06T06:30:00+03:00"})
        a = activity([f])
        annotate_applicability([a], "2025-10-06T07:00:00+03:00", source())
        self.assertEqual([i["state"] for i in a["temporal_instructions"]["instruction"]["items"]], ["ended", "ended"])

    def test_summer_winter_and_non_unique_helsinki_clocks(self):
        self.assertTrue(unique_instant("2025-10-06T07:30:00").isoformat().endswith("+03:00"))
        self.assertTrue(unique_instant("2025-12-06T07:30:00").isoformat().endswith("+02:00"))
        for value in ("2025-03-30T03:30:00", "2025-10-26T03:30:00"):
            self.assertIsNone(unique_instant(value))
            f = row("Take the recorded dose.", instruction_scope={"kind": "time_window", "starts_at": value})
            a = activity([f])
            annotate_applicability([a], "2025-11-01T10:00:00+02:00")
            self.assertEqual(a["instruction_applicability"]["instruction"]["state"], "unknown")

    def medicine(self, as_of, *, duplicate_order=False, unresolved_precaution=False):
        order_text = "Example medicine: one tablet daily from 8 October, last doses on 18 October 2025."
        first_text = "First oral dose at 15:00 on 8 October, then 23:00;"
        safety = "Take each tablet with water."
        content = "\n".join([order_text, first_text, safety])
        base = dict(activity_type="medication", authored_at="2025-10-08T12:40:00+03:00", clinical_time="2025-10-08T12:40:00+03:00")
        order = row(order_text, fact_id="order", fact_type="order", details=[{"name": "Medication", "value": "Example medicine"}],
                    instruction_scope={"kind": "time_window", "starts_at": "2025-10-08", "ends_at": "2025-10-18"}, **base)
        first = row(first_text, fact_id="first", instruction_scope={"kind": "time_window", "starts_at": "2025-10-08T15:00+03:00"}, **base)
        precaution = row(safety, fact_id="precaution", instruction_scope={"kind": "unknown"}, **base)
        if unresolved_precaution:
            precaution["instruction_scope"].update(context_basis="unresolved", context_evidence=[content])
        facts = [order, first, precaution]
        if duplicate_order:
            facts.append({**deepcopy(order), "fact_id": "other-order"})
        a = activity(facts)
        annotate_applicability([a], as_of, source(content=content, preparation="", authored_at=base["authored_at"], clinical_time=base["clinical_time"], scheduledStart=None))
        return a

    def test_first_day_is_finite_without_claiming_doses_were_taken(self):
        first = self.medicine("2025-10-08T16:00:00+03:00")
        item = first["temporal_instructions"]["first"]["items"][0]
        self.assertEqual(item["valid_dates"], ["2025-10-08"])
        self.assertEqual(item["finite_occurrences"], ["2025-10-08T15:00:00+03:00", "2025-10-08T23:00:00+03:00"])
        self.assertEqual(item["state"], "current")
        for day in ("2025-10-09T10:00:00+03:00", "2025-11-13T15:15:00+02:00"):
            later = self.medicine(day)
            self.assertEqual(later["instruction_applicability"]["first"]["state"], "ended")
            self.assertEqual(later["facts"][1]["status"], "planned")
            self.assertNotIn("taken", later["temporal_instructions"]["first"]["context_items"][0]["display_text"])

    def test_same_source_unique_course_bounds_safety_date_inclusively(self):
        on_last_day = self.medicine("2025-10-18T23:30:00+03:00")
        self.assertEqual(on_last_day["instruction_applicability"]["precaution"]["state"], "current")
        after = self.medicine("2025-10-19T00:01:00+03:00")
        self.assertEqual(after["instruction_applicability"]["precaution"]["state"], "ended")
        ambiguous = self.medicine("2025-10-19T00:01:00+03:00", duplicate_order=True)
        self.assertEqual(ambiguous["instruction_applicability"]["precaution"]["state"], "unknown")

    def test_start_only_long_term_medicine_keeps_its_open_window(self):
        f = row("Use the recorded daily medicine from 8 October 2025 onward.", activity_type="medication",
                instruction_scope={"kind": "time_window", "starts_at": "2025-10-08"})
        a = activity([f])
        annotate_applicability([a], "2026-03-01T10:00:00+02:00")
        self.assertEqual(a["instruction_applicability"]["instruction"]["state"], "current")
        self.assertNotIn("temporal_instructions", a)

    def test_matching_prescription_does_not_overrule_explicitly_unresolved_context(self):
        a = self.medicine("2025-10-10T10:00:00+03:00", unresolved_precaution=True)
        state = a["instruction_applicability"]["precaution"]
        self.assertEqual(state["state"], "unknown")
        self.assertFalse(a["temporal_instructions"]["precaution"]["current_lines"])


if __name__ == "__main__":
    unittest.main()
