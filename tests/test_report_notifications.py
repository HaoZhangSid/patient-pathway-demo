"""正式报告通知的医疗事实、准确版本和持久去重专项；不代替网页验收。"""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.projection import source_document_metadata
from pathway_generator.report_notifications import (certified_reports, report_notification_changes,
    resolve_notification_report, result_fingerprint)
from pathway_generator.source_coverage import source_ref, recover_published_coverage, select_source_coverage
from pathway_generator.store import Store, _notification_candidates


def source(key="lab-r1", revision="r1", *, record="panel", predecessor=None, operation="create",
           kind="Laboratory report", texts=None, day=1):
    stamp = f"2026-02-{day:02d}T12:00:00+02:00"
    return dict(SourceEnvelope(key=key, identity={"systemId": "lab", "sourcePatientId": "local", "recordId": record},
        revisionId=revision, predecessorRevisionId=predecessor, operation=operation, organizationId="hospital",
        unitId="laboratory", authorRole="laboratory scientist", authoredAt=stamp, clinicalTime=stamp,
        sourcePayload={**({"documentType": kind} if kind else {}),
                       "content": "\n".join(texts or ["Marker A is 10.", "Marker B is 20.", "Marker C is not detected."])}
        ).model_dump(mode="json"), received_at=stamp)


def facts(row, *, fact_type="result", activity_type="test", status="final"):
    return [BoundFact(fact_id=f"{row['key']}-{index}", source_key=row["key"], source_revision=row["revisionId"],
        source_identity=tuple(row["identity"][key] for key in ("systemId", "sourcePatientId", "recordId")),
        organization_id=row["organizationId"], author_role=row["authorRole"], authored_at=row["authoredAt"],
        clinical_time=row["clinicalTime"], received_at=row["received_at"], fact_type=fact_type,
        activity_type=activity_type, activity_name="Marker " + chr(65 + index), care_track="general",
        phase="investigation", status=status, text=text, evidence_quotes=[text]).model_dump(mode="json")
        for index, text in enumerate(row["sourcePayload"]["content"].splitlines())]


def view(rows, values=None, *, version=1, split=False, controls=()):
    values = deepcopy(values if values is not None else [fact for row in rows if row["operation"] != "retract" for fact in facts(row)])
    activities = [{"id": "activity" + str(index), "activity_type": "test", "title": "Test results",
                   "source_keys": sorted({fact["source_key"] for fact in batch}), "facts": batch}
                  for index, batch in enumerate([[value] for value in values] if split else [values])]
    envelopes = [SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row}) for row in rows]
    result = {"patient_id": "p", "version": version, "as_of": max([row["received_at"] for row in rows] or ["2026-02-01T12:00:00+02:00"]),
              "tracks": [{"id": "general", "activities": activities}],
              "source_documents": source_document_metadata(envelopes, {row["key"] for row in rows}),
              "source_state": {"current_keys": [row["key"] for row in rows]}}
    if controls:
        result["source_state"]["manifest"] = {"version": "source-coverage-1", "entries": [
            {"source_ref": source_ref(row), "selection": "withdrawn", "primary_outcome": "control",
             "operation": "retract", "control": {"operation": "retract", "source_ref": source_ref(row)}} for row in controls]}
    return result


class ReportNotificationTests(unittest.TestCase):
    def changes(self, before, after, rows):
        return report_notification_changes(before, after, rows)[0]

    def test_notification_priority_uses_current_patient_task_not_kind_alone(self):
        cases = [
            ("booked", "appointment", "contact", "booked", True, {}, "action_needed"),
            ("completed", "appointment", "contact", "completed", False, {}, "routine"),
            ("cancelled", "appointment", "contact", "cancelled", False, {}, "routine"),
            ("completed-correction", "procedure", "care", "completed", False,
             {"completed-correction": "correct"}, "routine"),
            ("active-action", "instruction", "care", "active", True, {}, "action_needed"),
            ("team-waiting", "instruction", "care", "active", False, {}, "routine"),
        ]
        for key, fact_type, activity_type, status, patient_action, operations, expected in cases:
            with self.subTest(key=key):
                row = source(key=key, kind="Physician note", texts=["Recorded care information."])
                values = facts(row, fact_type=fact_type, activity_type=activity_type, status=status)
                values[0]["patient_action"] = patient_action
                if not patient_action:
                    values[0]["responsible_party"] = "care_team" if fact_type == "instruction" else "unknown"
                notices = _notification_candidates(None, view([row], values), operations, [row])
                self.assertEqual(len(notices), 1)
                self.assertEqual(notices[0]["priority"], expected)

    def test_context_marked_detail_does_not_create_or_enter_a_notice(self):
        row = source(kind="Physician note", texts=[
            "The patient lives with her spouse.",
            "An urgent foot assessment is booked for 10:05.",
        ])
        background = facts(row, fact_type="context", activity_type="background", status="reported")[0]
        background["patient_use"] = "detail"
        booking = facts(row, fact_type="appointment", activity_type="contact", status="booked")[1]
        booking.update(patient_action=True, responsible_party="patient", scheduled_start="2026-02-01T10:05:00+02:00")
        current = view([row], [background, booking])

        notices = _notification_candidates(None, current, {}, [row])

        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["kind"], "appointment")
        self.assertNotIn("spouse", str(notices[0]).casefold())

    def test_context_marked_detail_alone_does_not_create_a_notice(self):
        row = source(kind="Physician note", texts=["The patient lives with her spouse."])
        background = facts(row, fact_type="context", activity_type="background", status="reported")[0]
        background["patient_use"] = "detail"

        notices = _notification_candidates(None, view([row], [background]), {}, [row])

        self.assertEqual(notices, [])

    def test_one_formal_report_multiple_results_and_activities_is_one_notice(self):
        row = source()
        items = self.changes(None, view([row], split=True), [row])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["kind"], "result")
        target = json.loads(items[0]["target_identity"])
        self.assertEqual(target["report_revision"], "r1")
        self.assertEqual(target["source_keys"], [row["key"]])
        self.assertIn("Marker A", items[0]["body"])
        self.assertIn("Marker B", items[0]["body"])
        self.assertIn("Marker C", items[0]["body"])

    def test_pcr_notice_has_all_plain_results_without_method_or_abbreviations(self):
        row = source(texts=["Influenza A RNA detected.", "Influenza B RNA not detected.", "SARS-CoV-2 RNA not detected."])
        notice = self.changes(None, view([row]), [row])[0]
        self.assertEqual(notice["body"], "Influenza A virus was detected. Influenza B virus was not detected. "
                                         "COVID-19 virus was not detected.")
        self.assertNotIn("RNA", notice["body"])

    def test_raw_type_authority_and_no_final_fallback(self):
        for heading in (None, "Physician note", "Telephone review", "Secure patient message", "ClinicalDiagnosisReview"):
            with self.subTest(heading=heading):
                row = source(kind=heading)
                current = view([row])
                current["source_documents"][row["key"]]["documentType"] = "Laboratory report"
                self.assertEqual(self.changes(None, current, [row]), [])

    def test_order_sampling_exam_viewing_and_explanation_are_not_new_result(self):
        for fact_type, activity_type, status in (("order", "test", "planned"), ("procedure", "test", "completed"),
                ("result", "measurement", "final"), ("communication", "contact", "planned"),
                ("communication", "contact", "completed")):
            with self.subTest(fact_type=fact_type, status=status):
                row = source(kind="Physician note")
                values = facts(row, fact_type=fact_type, activity_type=activity_type, status=status)
                values[0]["report_events"] = [{"action": "review", "status": "planned", "recipient": "patient",
                    "object_text": "test results", "evidence_quote": values[0]["text"]}]
                notices = _notification_candidates(None, view([row], values), {}, [row])
                self.assertTrue(notices)
                self.assertFalse(any(notice["kind"] == "result" for notice in notices))

    def test_nonempty_unknown_baseline_is_not_zero_reports(self):
        row = source()
        current = view([row])
        bad = deepcopy(current)
        bad["tracks"][0]["activities"][0]["facts"][0]["source_revision"] = "missing"
        self.assertFalse(certified_reports(bad, [row]).complete)
        self.assertEqual(self.changes(bad, current, [row]), [])
        self.assertEqual(len(self.changes(None, current, [row])), 1)

    def test_current_bad_quote_detail_wrong_identity_and_missing_source_do_not_certify(self):
        row = source()
        base = view([row])
        for mutate in (lambda f: f.update(evidence_quotes=["not in raw source"]),
                       lambda f: f.update(details=[{"name": "value", "value": "30", "evidence_quote": "not in raw source"}]),
                       lambda f: f.update(source_identity=["lab", "other", "panel"]),
                       lambda f: f.update(source_revision="unread")):
            current = deepcopy(base)
            mutate(current["tracks"][0]["activities"][0]["facts"][0])
            self.assertFalse(certified_reports(current, [row]).complete)
            self.assertEqual(self.changes(None, current, [row]), [])
        self.assertEqual(self.changes(None, base, []), [])

    def test_failed_formal_evidence_cannot_leak_as_residual_care(self):
        row = source(texts=["Marker A is 10.", "Report status: Final."])
        values = facts(row)
        values[1].update(fact_type="context", activity_type="test")
        current = view([row], values)
        first = current["tracks"][0]["activities"][0]["facts"][0]
        first.update(text="UNSUPPORTED CANCER RESULT", evidence_quotes=["NOT IN SOURCE"])
        self.assertFalse(certified_reports(current, [row]).complete)
        self.assertEqual(_notification_candidates(None, current, {}, [row]), [])
        first["source_revision"] = "wrong"
        self.assertEqual(_notification_candidates(None, current, {}, [row]), [])

    def test_ordinary_unverified_facts_do_not_bypass_report_gate_and_safe_other_source_survives(self):
        formal = source(texts=["Marker A is 10."])
        note = source("note", record="note", kind="Nurse note", texts=["Drink water."])
        values = [*facts(formal), *facts(note, fact_type="instruction", activity_type="care", status="planned")]
        current = view([formal, note], values)
        current["tracks"][0]["activities"][0]["facts"][0].update(evidence_quotes=["invalid"])
        notices = _notification_candidates(None, current, {}, [formal, note])
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["source_refs"], ["note"])
        self.assertEqual(notices[0]["body"], "Drink water.")
        invalid_note = view([note], facts(note, fact_type="instruction", activity_type="care", status="planned"))
        invalid_note["tracks"][0]["activities"][0]["facts"][0].update(text="Unsupported care", evidence_quotes=["invalid"])
        self.assertEqual(_notification_candidates(None, invalid_note, {}, [note]), [])

    def test_same_named_different_report_identity_remains_independent(self):
        first, second = source(), source("other", record="next-year")
        items = self.changes(None, view([first, second]), [first, second])
        self.assertEqual(len(items), 2)
        self.assertEqual(len({notice["event_id"] for notice in items}), 2)

    def test_only_last_result_change_and_partial_removal_have_full_fingerprint(self):
        first = source()
        corrected = source("lab-r2", "r2", predecessor="r1", operation="correct", day=2,
            texts=["Marker A is 10.", "Marker B is 20.", "Marker C is detected."])
        old = view([first])
        current = view([corrected], version=2)
        items = self.changes(old, current, [first, corrected])
        self.assertEqual(len(items), 1)
        self.assertEqual(json.loads(items[0]["target_identity"])["change_kind"], "corrected")
        self.assertEqual(items[0]["priority"], "routine")
        self.assertIn("Marker C", items[0]["body"])
        removed = view([corrected], facts(corrected)[:2], version=3)
        updates = self.changes(current, removed, [first, corrected])
        self.assertEqual(len(updates), 1)
        self.assertEqual(json.loads(updates[0]["target_identity"])["change_kind"], "updated")
        self.assertNotEqual(items[0]["content_digest"], updates[0]["content_digest"])

    def test_patient_rewrite_ids_reordering_grouping_and_duplicate_results_do_not_notify(self):
        row = source()
        original = view([row])
        updated = view([row], version=2, split=True)
        for index, activity in enumerate(updated["tracks"][0]["activities"]):
            activity.update(id="regrouped" + str(index), title="Different title", patient_display={"patient_title": "Rewrite"})
            for fact in activity["facts"]:
                fact.update(fact_id="new-id" + str(index), patient_text="Approved rewrite", care_track="another")
        updated["tracks"][0]["activities"].reverse()
        self.assertEqual(self.changes(original, updated, [row]), [])
        self.assertEqual(_notification_candidates(original, updated, {}, [row]), [])
        all_facts = facts(row)
        duplicate = {**all_facts[0], "fact_id": "duplicate"}
        self.assertEqual(result_fingerprint(all_facts), result_fingerprint([*reversed(all_facts), all_facts[0]]))
        self.assertNotEqual(result_fingerprint(all_facts), result_fingerprint([*all_facts, duplicate]))

    def test_mixed_activity_keeps_independent_care_and_communication(self):
        row = source(texts=["Marker A is 10.", "Drink water.", "A nurse called the patient."])
        values = facts(row)
        values[1].update(fact_type="instruction", activity_type="care", activity_name="Drink water")
        values[2].update(fact_type="communication", activity_type="contact", activity_name="Nurse call")
        current = view([row], values)
        current["tracks"][0]["activities"][0]["patient_display"] = {"patient_title": "Test result", "patient_text": "Marker A is 10."}
        notices = _notification_candidates(None, current, {}, [row])
        self.assertEqual(sorted(notice["kind"] for notice in notices), ["care", "message", "result"])
        care = next(notice for notice in notices if notice["kind"] == "care")
        self.assertIn("Drink water", care["body"])
        self.assertNotIn("Marker A", care["body"])
        self.assertEqual(care["target_identity"], "activity0")
        self.assertEqual(_notification_candidates(current, deepcopy(current), {}, [row]), [])

    def test_approved_withdrawal_only_not_pending_retract_or_plain_absence(self):
        row = source()
        withdrawal = source("withdrawal", "r2", predecessor="r1", operation="retract", day=2, texts=["This report is withdrawn."])
        original = view([row])
        self.assertEqual(self.changes(original, original, [row, withdrawal]), [])
        self.assertEqual(self.changes(original, view([], [], version=2), [row, withdrawal]), [])
        current = view([withdrawal], [], version=2, controls=[withdrawal])
        changes = self.changes(original, current, [row, withdrawal])
        self.assertEqual(len(changes), 1)
        target = json.loads(changes[0]["target_identity"])
        self.assertEqual(target["report_revision"], "r1")
        self.assertEqual(target["control_revision"], "r2")
        self.assertEqual(target["change_kind"], "withdrawn")

    def test_evidence_expansion_is_not_a_result_change_and_distinct_samples_are_retained(self):
        row = source(texts=["Marker A is 10.", "This is a final report."])
        old = view([row], facts(row)[:1])
        updated = deepcopy(old)
        updated["tracks"][0]["activities"][0]["facts"][0]["evidence_quotes"] = [row["sourcePayload"]["content"]]
        self.assertEqual(self.changes(old, updated, [row]), [])
        first = facts(row)[0]
        first["explicit_id"] = "sample-A-marker"
        second = {**deepcopy(first), "fact_id": "another-fact", "explicit_id": "sample-B-marker"}
        self.assertNotEqual(result_fingerprint([first, second]), result_fingerprint([first]))

    def test_formal_report_documentary_context_does_not_create_second_care_notice(self):
        row = source(texts=["Marker A is 10.", "Report status: Final."])
        values = facts(row)
        values[1].update(fact_type="context", activity_type="test", activity_name="Report status")
        notices = _notification_candidates(None, view([row], values), {}, [row])
        self.assertEqual([notice["kind"] for notice in notices], ["result"])

    def test_report_method_descriptor_is_attached_but_real_procedure_is_preserved(self):
        row = source(texts=["Marker A is 10.", "Analysis: PCR panel on a nasal sample.", "Report status: Final.",
                           "A needle biopsy was performed at 10:00."])
        values = facts(row)[:2]
        values[1].update(fact_type="procedure", activity_type="test", activity_name="PCR panel",
            evidence_quotes=["Analysis: PCR panel on a nasal sample.", "Report status: Final."])
        self.assertEqual([notice["kind"] for notice in _notification_candidates(None, view([row], values), {}, [row])], ["result"])
        procedure = facts(row)[3]
        procedure.update(fact_type="procedure", activity_type="test", activity_name="Needle biopsy")
        notices = _notification_candidates(None, view([row], [*values, procedure]), {}, [row])
        self.assertEqual(sorted(notice["kind"] for notice in notices), ["care", "result"])
        self.assertIn("biopsy", next(notice["body"] for notice in notices if notice["kind"] == "care"))

    def test_mixed_care_title_is_not_report_title(self):
        row = source(texts=["Marker A is 10.", "Drink water."])
        values = facts(row)
        values[1].update(fact_type="instruction", activity_type="care", activity_name="Drink water")
        current = view([row], values)
        current["tracks"][0]["activities"][0].update(title="Take your medicine today",
            patient_wording_overrides={"title": "Take your medicine today"})
        report = next(notice for notice in _notification_candidates(None, current, {}, [row]) if notice["kind"] == "result")
        self.assertNotIn("medicine", report["title"])
        self.assertIn("Marker A", report["title"])

    def test_ambiguous_published_withdrawal_controls_are_not_order_dependent(self):
        first = source()
        left = source("left", "r2", predecessor="r1", operation="retract", day=2)
        right = source("right", "r9", predecessor="r8", operation="retract", day=2)
        for controls in ([left, right], [right, left]):
            current = view(controls, [], version=2, controls=controls)
            self.assertFalse(certified_reports(current, [first, left, right]).complete)
            self.assertEqual(self.changes(view([first]), current, [first, left, right]), [])

    def test_residual_multi_activity_target_covers_all_facts_or_goes_to_history(self):
        row = source(kind="Nurse note", texts=["Attend the clinic.", "Attend the laboratory."])
        values = facts(row, fact_type="appointment", activity_type="contact", status="planned")
        current = view([row], values, split=True)
        notices = _notification_candidates(None, current, {}, [row])
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["target_route"], "history")
        self.assertEqual(notices[0]["action_label"], "View care history")
        current["patient_content"] = {"events": [{"event_id": "record-event", "event_revision": "r1",
            "fact_ids": [value["fact_id"] for value in values], "source_keys": [row["key"]]}]}
        notice = _notification_candidates(None, current, {}, [row])[0]
        self.assertEqual(json.loads(notice["target_identity"])["event_id"], "record-event")
        self.assertIn("clinic", notice["body"])
        self.assertIn("laboratory", notice["body"])



class NotificationWordingTests(unittest.TestCase):
    """一条通知只说一件主要的事；结构化预约记录的改动能被看见。"""

    def arrangement(self, status="booked"):
        content = "Nurse call is booked for 10 February at 10:00.\nNo travel or fasting is needed."
        row = source(key="arr-1", kind=None, texts=content.splitlines())
        row["sourcePayload"] = {"recordType": "HospitalArrangement", "kind": "appointment", "status": status,
                                "content": content, "unknowns": [], "arrangementId": "arr-1"}
        values = facts(row, fact_type="instruction", activity_type="care", status=status)
        values[0].update(fact_type="appointment", activity_type="contact", patient_title="Nurse call")
        values[0]["details"] = [{"name": "unknowns", "value": "[]", "evidence_quote": "[]"},
                                {"name": "arrangementId", "value": "arr-1", "evidence_quote": "arr-1"}]
        values[1]["patient_title"] = "Before the call"
        return row, values

    def test_appointment_mentioned_only_in_a_document_uses_the_generic_name(self):
        # 预约记录还没到，只有分诊记录提到预约：名称用名称表里的通用名，不用 AI 起的名字，也不数 AI 拆出的条数。
        row, values = self.arrangement()
        for value in values:
            value.update(fact_type="appointment", activity_type="contact", details=[])
        values[0]["patient_title"], values[1]["patient_title"] = "Booked physician", "Face-to-face assessment"
        notices = _notification_candidates(None, view([row], values, split=True), {}, [row])
        self.assertEqual([notice["title"] for notice in notices if notice["kind"] == "appointment"],
                         ["New appointment: Appointment details"])

    def test_structured_empty_field_quote_is_certified(self):
        from pathway_generator.report_notifications import certified_notification_facts
        row, values = self.arrangement()
        approved = certified_notification_facts(view([row], values), [row])
        self.assertIn(values[0]["fact_id"], approved)
        # 只接受字段完整取值，不能借整份记录的序列化文本拼出片段。
        values[0]["details"][0]["evidence_quote"] = '"kind":"appointment"'
        self.assertNotIn(values[0]["fact_id"], certified_notification_facts(view([row], values), [row]))

    def test_medication_request_notice_uses_name_table_and_phrases(self):
        # 随附结构化用药医嘱的更新：通知名称取名称表，正文是发布时的状态句和剂量句，不用 AI 标题。
        request = {"requestId": "rx-1", "status": "active", "medication": "Paracetamol (Panadol)",
                   "ingredient": "paracetamol", "form": "tablet", "strength": "500 mg", "route": "oral",
                   "dose": {"value": 1, "unit": "tablet"}, "asNeededFor": ["fever", "pain"], "minIntervalHours": 4,
                   "maxDosesPer24Hours": 3, "maxAmountPer24Hours": "1500 mg",
                   "validityPeriod": {"start": "2026-02-01T13:00:00+02:00", "end": "2026-02-03T23:59:00+02:00"}}
        row = source(key="med-1", kind="Physician medication clarification",
                     texts=["Take one tablet only if needed.", "Other care is unchanged."])
        row["sourcePayload"]["medicationRequest"] = request
        values = facts(row, fact_type="instruction", activity_type="medication", status="active")
        values[0]["patient_title"], values[1]["patient_title"] = "Medication instruction clarified", "Other care"
        from pathway_generator.extraction import canonical
        values[0]["details"] = [{"name": "medication Request", "value": canonical(request),
                                 "evidence_quote": canonical(request)}]
        notices = _notification_candidates(None, view([row], values), {}, [row])
        self.assertEqual([notice["title"] for notice in notices], ["Care information updated: Medicine instructions"])
        self.assertEqual(notices[0]["body"],
                         "Paracetamol (Panadol): medicine instructions valid from Sunday 1 February 2026 at 13:00. "
                         "Take one 500 mg Paracetamol (Panadol) tablet by mouth only if needed for fever or pain. "
                         "Leave at least 4 hours between doses and take no more than 3 doses (1500 mg) in any 24 hours.")

    def test_patient_message_notice_uses_fixed_sentence_not_rewrite(self):
        # 来源是写给患者的消息：通知和页面同一句“谁在什么时候发来”，不用 AI 对消息内容的改写。
        row = source(key="msg-1", kind="Secure patient portal message",
                     texts=["From: Laura Korhonen, registered nurse", "Subject: Your result",
                            "Rest and drink fluids.", "Call 116117 if you get worse."])
        row["authorRole"] = "registered nurse"
        values = facts(row, fact_type="instruction", activity_type="care", status="active")
        current = view([row], values)
        current["tracks"][0]["activities"][0]["patient_display"] = {
            "patient_title": "Home care", "patient_text": "The nose and throat sample said to rest."}
        notices = _notification_candidates(None, current, {}, [row])
        self.assertEqual([(notice["kind"], notice["title"], notice["body"]) for notice in notices],
                         [("message", "Message from your nurse",
                           "On Sunday 1 February 2026 at 12:00, your nurse sent you the message below.")])

    def test_arrangement_preparation_joins_its_appointment_notice(self):
        row, values = self.arrangement()
        notices = _notification_candidates(None, view([row], values), {}, [row])
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["kind"], "appointment")
        self.assertEqual(notices[0]["title"], "New appointment: Nurse call")
        self.assertNotIn(";", notices[0]["title"])

    def test_rescheduled_arrangement_says_old_and_new_time(self):
        row, values = self.arrangement()
        values[0]["scheduled_start"] = "2026-02-04T09:20:00+02:00"
        moved_row, moved = self.arrangement()
        moved[0]["scheduled_start"] = "2026-02-04T10:00:00+02:00"
        notices = _notification_candidates(view([row], values), view([moved_row], moved), {}, [moved_row])
        self.assertEqual([(notice["title"], notice["body"]) for notice in notices],
                         [("Appointment time changed", "Your nurse call on Wednesday 4 February 2026 has moved from 09:20 to 10:00.")])

    def test_cancelled_arrangement_says_cancelled(self):
        row, values = self.arrangement()
        cancelled_row, cancelled = self.arrangement("cancelled")
        notices = _notification_candidates(view([row], values), view([cancelled_row], cancelled), {}, [cancelled_row])
        self.assertEqual([notice["title"] for notice in notices], ["Appointment cancelled: Nurse call"])

    def test_care_notice_names_one_main_item_and_counts_the_rest(self):
        row = source(kind="Physician note", texts=[
            "Call 112 for a life-threatening emergency.", "Influenza A is confirmed.", "Rest and drink fluids."])
        values = facts(row, fact_type="instruction", activity_type="care", status="active")
        values[0].update(status="conditional", patient_title="Emergency help")
        values[1].update(fact_type="diagnosis", status="confirmed", patient_title="Influenza A")
        values[2]["patient_title"] = "Rest at home"
        notice = next(item for item in _notification_candidates(None, view([row], values), {}, [row])
                      if item["kind"] == "care")
        self.assertEqual(notice["title"], "Care information updated: Influenza A and 2 other updates")
        self.assertEqual(notice["body"], "Influenza A is confirmed.")

class PersistentReportNotificationTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.store.bind_patients("p", [{"systemId": "lab", "sourcePatientId": "local", "patientId": "p"}])

    def ingest(self, row):
        envelope = SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
        self.store.ingest("p", row["key"], row["received_at"], [envelope], preserve_view=True)

    def publish(self, current, publication):
        with self.store._transaction() as db:
            self.store._publish_db(db, "p", publication, current["version"], current, "2026-02-10T12:00:00+02:00")

    def test_continuous_corrections_fixed_first_result_and_return_value_survive_same_clock(self):
        rows = [source(), source("second", "r2", predecessor="r1", operation="correct", day=2,
                     texts=["Marker A is 10.", "Marker B is 21.", "Marker C is not detected."]),
                source("third", "r3", predecessor="r2", operation="amend", day=3)]
        for index, row in enumerate(rows):
            self.ingest(row)
            self.publish(view([row], version=index + 1), "publication" + str(index))
        notices = self.store.list_notifications("p")
        self.assertEqual(len(notices), 3)
        self.assertEqual({notice["priority"] for notice in notices}, {"routine"})
        by_publication = {notice["publication_id"]: notice for notice in notices}
        self.assertEqual(by_publication["publication1"]["supersedes_id"], by_publication["publication0"]["notification_id"])
        self.assertEqual(by_publication["publication2"]["supersedes_id"], by_publication["publication1"]["notification_id"])
        self.store.mark_notification_read("p", by_publication["publication2"]["notification_id"])
        self.publish(view([rows[-1]], version=4), "duplicate")
        self.assertEqual(len(self.store.list_notifications("p")), 3)
        # 打开同一份报告的最新通知时，折叠在里面的较早通知一并算作已读。
        self.assertEqual(self.store.unread_notification_count("p"), 0)

    def test_verified_manifest_intermediate_revision_proves_original_notice_has_newer_current_report(self):
        rows = [source(), source("second", "r2", predecessor="r1", operation="correct", day=2,
                    texts=["Marker A is 10.", "Marker B is 21.", "Marker C is not detected."]),
                source("third", "r3", predecessor="r2", operation="amend", day=3)]
        previous, all_sources, notice = None, [], None
        for index, row in enumerate(rows):
            self.ingest(row)
            all_sources.append(row)
            baseline = recover_published_coverage(previous, all_sources)
            selected = select_source_coverage(source_rows=all_sources,
                read_results=[{"source_ref": source_ref(row), "outcome": "facts",
                               "facts": [BoundFact.model_validate(fact) for fact in facts(row)]}],
                baseline=baseline, processing={"patient_id": "p", "attempt_id": "read" + str(index),
                    "baseline_publication": baseline.publication_ref, "target_refs": [source_ref(row)]},
                source_revision=index + 1)
            self.assertTrue(selected.complete, selected.issues)
            current = view([row], version=index + 1)
            current["source_state"]["manifest"] = selected.manifest
            self.assertTrue(certified_reports(current, all_sources).complete)
            self.publish(current, "publication" + str(index))
            if index == 0:
                notice = self.store.list_notifications("p")[0]
            previous = current
        payload = resolve_notification_report(self.store.notification_report_snapshot("p", notice["notification_id"]))
        self.assertEqual(payload["status"], "available")
        self.assertEqual(payload["report"]["report_revision"], "r1")
        self.assertEqual(payload["current"]["relationship"], "newer")
        self.assertEqual(payload["current"]["report_revision"], "r3")

    def publish_chain(self, count=6, *, silent_index=None):
        previous, rows, notice = None, [], None
        for index in range(count):
            row = source("chain" + str(index), "r" + str(index + 1),
                predecessor="r" + str(index) if index else None,
                operation="correct" if index else "create", day=index + 1,
                texts=["Marker A is 10.", f"Marker B is {20 + (index if index != silent_index else max(0, index - 1))}."])
            self.ingest(row)
            rows.append(row)
            baseline = recover_published_coverage(previous, rows)
            selected = select_source_coverage(source_rows=rows,
                read_results=[{"source_ref": source_ref(row), "outcome": "facts",
                               "facts": [BoundFact.model_validate(fact) for fact in facts(row)]}],
                baseline=baseline, processing={"patient_id": "p", "attempt_id": "read" + str(index),
                    "baseline_publication": baseline.publication_ref, "target_refs": [source_ref(row)]},
                source_revision=index + 1)
            self.assertTrue(selected.complete, selected.issues)
            current = view([row], version=index + 1)
            current["source_state"]["manifest"] = selected.manifest
            if index == silent_index:
                with patch.object(Store, "_publish_notifications_db", return_value=0):
                    self.publish(current, "publication" + str(index))
            else:
                self.publish(current, "publication" + str(index))
            if index == 0:
                notice = self.store.list_notifications("p")[0]
            previous = current
        return rows, notice, previous

    def test_six_approved_versions_keep_old_notice_newer_without_middle_notice(self):
        rows, notice, latest = self.publish_chain(silent_index=2)
        payload = resolve_notification_report(self.store.notification_report_snapshot("p", notice["notification_id"]))
        self.assertEqual(payload["current"]["relationship"], "newer")
        self.assertEqual(payload["current"]["report_revision"], "r6")
        with self.store._read() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM published_report_lineage").fetchone()[0], 6)
        self.assertNotIn("publication2", [item["publication_id"] for item in self.store.list_notifications("p")])
        self.publish(latest, "duplicate")
        with self.store._read() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM published_report_lineage").fetchone()[0], 6)

    def test_pending_intermediate_source_does_not_create_approved_version_edge(self):
        first = source()
        pending = source("pending", "r2", predecessor="r1", operation="correct", day=2)
        last = source("last", "r3", predecessor="r2", operation="correct", day=3)
        self.ingest(first)
        self.publish(view([first]), "original")
        notice = self.store.list_notifications("p")[0]
        self.ingest(pending)
        self.ingest(last)
        self.publish(view([last], version=3), "current")
        payload = resolve_notification_report(self.store.notification_report_snapshot("p", notice["notification_id"]))
        self.assertEqual(payload["current"]["relationship"], "different")

    def test_deleting_middle_approval_or_changing_its_original_invalidates_version_chain(self):
        rows, notice, latest = self.publish_chain()
        with self.store._transaction() as db:
            db.execute("DELETE FROM published_view_snapshots WHERE proposal_id='publication2'")
        payload = resolve_notification_report(self.store.notification_report_snapshot("p", notice["notification_id"]))
        self.assertEqual(payload["status"], "available")
        self.assertEqual(payload["current"]["relationship"], "different")
        # 另一条独立完整链核对原文篡改；不使用真实维护数据库。
        self.setUp()
        rows, notice, latest = self.publish_chain()
        with self.store._transaction() as db:
            raw = db.execute("SELECT envelope_json FROM sources WHERE source_key=?", (rows[2]["key"],)).fetchone()[0]
            modified = json.loads(raw)
            modified["sourcePayload"]["content"] = "A different unapproved source body."
            db.execute("UPDATE sources SET envelope_json=? WHERE source_key=?", (json.dumps(modified), rows[2]["key"]))
        payload = resolve_notification_report(self.store.notification_report_snapshot("p", notice["notification_id"]))
        self.assertEqual(payload["current"]["relationship"], "different")

    def test_report_lineage_and_publication_roll_back_together(self):
        first = source()
        self.ingest(first)
        with patch.object(Store, "_publish_notifications_db", side_effect=RuntimeError("publication rejected")):
            with self.assertRaises(RuntimeError):
                self.publish(view([first]), "failed")
        self.assertIsNone(self.store.published_view("p"))
        with self.store._read() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM published_report_lineage").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM published_view_snapshots").fetchone()[0], 0)

    def test_same_revision_approved_result_A_B_A_B_is_not_globally_deduplicated(self):
        row = source(texts=["Marker A is 10. The repeat value is 11."])
        self.ingest(row)
        initial = view([row])
        alternate = deepcopy(initial)
        alternate["tracks"][0]["activities"][0]["facts"][0]["text"] = "The repeat value is 11."
        for index, current in enumerate((initial, alternate, initial, alternate)):
            current = {**deepcopy(current), "version": index + 1}
            self.publish(current, "publication" + str(index))
        self.assertEqual(len(self.store.list_notifications("p")), 4)

    def test_snapshot_and_resolver_keep_exact_old_report_after_new_and_pending(self):
        first, second = source(), source("second", "r2", predecessor="r1", operation="correct", day=2,
            texts=["Marker A is 10.", "Marker B is 22.", "Marker C is detected."])
        self.ingest(first)
        self.publish(view([first]), "original")
        original_notice = self.store.list_notifications("p")[0]
        self.ingest(second)
        self.publish(view([second], version=2), "corrected")
        pending = source("pending", "future", predecessor="r2", operation="correct", day=9, texts=["Future secret."])
        self.ingest(pending)
        snapshot = self.store.notification_report_snapshot("p", original_notice["notification_id"])
        resolved = resolve_notification_report(snapshot)
        self.assertEqual(resolved["status"], "available")
        self.assertEqual(resolved["report"]["report_revision"], "r1")
        self.assertEqual(resolved["current"]["relationship"], "newer")
        self.assertEqual([row["key"] for row in resolved["original_records"]], [first["key"]])
        self.assertNotIn("pending", json.dumps(resolved))
        self.assertIsNone(self.store.notification_report_snapshot("other", original_notice["notification_id"]))
        for key in ("care_items", "patient_discussion", "result_contact", "facts", "tasks"):
            self.assertNotIn(key, resolved["report"])
        with self.store._transaction() as db:
            db.execute("DELETE FROM published_view_snapshots WHERE proposal_id='original'")
        missing = resolve_notification_report(self.store.notification_report_snapshot("p", original_notice["notification_id"]))
        self.assertEqual(missing["status"], "unavailable")
        self.assertIsNone(missing["report"])
        self.assertEqual(missing["current"]["relationship"], "newer")

    def test_withdrawal_reads_old_report_and_exact_control_without_resurrecting_tasks(self):
        first = source()
        self.ingest(first)
        self.publish(view([first]), "original")
        withdrawal = source("withdrawal", "r2", predecessor="r1", operation="retract", day=2, texts=["This report was withdrawn."])
        self.ingest(withdrawal)
        self.publish(view([withdrawal], [], version=2, controls=[withdrawal]), "withdrawn")
        notice = next(notice for notice in self.store.list_notifications("p") if notice["publication_id"] == "withdrawn")
        resolved = resolve_notification_report(self.store.notification_report_snapshot("p", notice["notification_id"]))
        self.assertEqual(resolved["status"], "available")
        self.assertEqual(resolved["change_kind"], "withdrawn")
        self.assertEqual(resolved["report"]["report_revision"], "r1")
        self.assertEqual(resolved["current"]["relationship"], "withdrawn")
        self.assertEqual([row["key"] for row in resolved["original_records"]], [first["key"]])
        self.assertEqual([row["key"] for row in resolved["control_records"]], [withdrawal["key"]])
        self.assertEqual(self.store.unread_notification_count("p"), 2)

    def test_withdrawal_can_read_previous_publication_without_previous_new_style_notice(self):
        first = source()
        self.ingest(first)
        self.publish(view([first]), "original")
        with self.store._transaction() as db:
            db.execute("DELETE FROM patient_notifications WHERE patient_id='p'")
        withdrawal = source("withdrawal", "r2", predecessor="r1", operation="retract", day=2)
        self.ingest(withdrawal)
        self.publish(view([withdrawal], [], version=2, controls=[withdrawal]), "withdrawn")
        notice = self.store.list_notifications("p")[0]
        self.assertIsNone(notice["supersedes_id"])
        self.assertEqual(json.loads(notice["target_identity"])["previous_publication_id"], "original")
        resolved = resolve_notification_report(self.store.notification_report_snapshot("p", notice["notification_id"]))
        self.assertEqual(resolved["status"], "available")
        self.assertEqual(resolved["report"]["report_revision"], "r1")

    def test_unrelated_same_identity_branch_is_different_and_unrelated_retract_is_unavailable(self):
        first = source()
        self.ingest(first)
        self.publish(view([first]), "original")
        notice = self.store.list_notifications("p")[0]
        branch = source("branch", "r9", day=2)
        self.ingest(branch)
        self.publish(view([branch], version=2), "branch")
        current = resolve_notification_report(self.store.notification_report_snapshot("p", notice["notification_id"]))
        self.assertEqual(current["current"]["relationship"], "different")
        self.assertEqual(current["current"]["report_revision"], "r9")
        withdrawal = source("branch-withdrawal", "r10", predecessor="r9", operation="retract", day=3)
        self.ingest(withdrawal)
        self.publish(view([withdrawal], [], version=3, controls=[withdrawal]), "branch-withdrawn")
        current = resolve_notification_report(self.store.notification_report_snapshot("p", notice["notification_id"]))
        self.assertEqual(current["current"]["relationship"], "unavailable")
        self.assertIsNone(current["current"]["report_id"])


if __name__ == "__main__":
    unittest.main()
