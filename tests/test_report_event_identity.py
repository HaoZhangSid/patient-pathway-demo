"""同一次报告沟通的多来源证据；不代表病例完整性或患者体验验收。"""
from copy import deepcopy
import unittest

from pathway_generator.cases import load_cases
from pathway_generator.projection import source_document_metadata
from pathway_generator.report_association import associate_reports, unresolved_report_events


# 真实配对：流感随访电话记录，以及记录了“已完成”的那条电话预约。
CASE = "influenza"
EPISODE = "episode-syn-flu-001"
ORIGINAL = "doc-flu-007-follow-up"
NOTICE = "arr-flu-follow-up-fulfilled"
BOOKING = "2026-02-04T12:28:00+02:00"
ACTUAL = "2026-02-10T10:15:00+02:00"
# 流感记录的完成原文不是报告讨论句；这里在测试内把同一句报告讨论写进两份记录，只检验合并规则，不改病例数据。
QUOTE = "The nurse reviewed the influenza PCR report with the patient."
OBJECT = "influenza PCR report"
DEVICE_QUOTE = "The nurse reviewed the available pump and glucose-monitor reports with the patient."
# 下面合成测试自带化验面板（2025-06-17），讨论时间与之配套
SYNTH_TIME = "2025-06-18T14:00:00+03:00"


def owner(key, fact):
    return {"id": "activity-" + key, "title": key, "activity_type": "care",
            "clinical_time": fact["clinical_time"], "source_keys": [key],
            "episode_ids": [fact["episode_id"]], "facts": [fact]}


def clinical_fact(key, document, quote, *, notice=False):
    return {"fact_id": "fact-" + key, "source_key": key,
            "source_identity": deepcopy(document["source_identity"]),
            "source_revision": document["source_revision"],
            "clinical_time": document["clinical_time"],
            "authored_at": document["authored_at"],
            "received_at": document["authored_at"],
            "episode_id": EPISODE, "encounter_id": None,
            "fact_type": "appointment" if notice else "procedure",
            "activity_type": "contact" if notice else "care",
            "activity_name": "Nurse follow-up call", "status": "completed" if notice else "performed",
            "text": quote, "evidence_quotes": [quote],
            "is_negated": False, "is_historical": False,
            "report_events_verified": not notice,
            "report_events": [] if notice else [
                {"action": action, "status": "completed", "performer_role": "nurse",
                 "recipient": "patient", "object_text": OBJECT,
                 "report_reference": None, "report_revision": None, "result_names": ["influenza A"],
                 "test_date": None, "occurred_at": None, "evidence_quote": QUOTE}
                for action in ("review", "discussion")],
            "source_links": [], "details": []}


class ReportEventIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = load_cases()[CASE]

    def pair(self):
        sources = [self.case.records[key] for key in (ORIGINAL, NOTICE)]
        docs = source_document_metadata(sources, {ORIGINAL, NOTICE})
        quote = "Completion record: " + QUOTE
        docs[ORIGINAL]["content"] += "\n" + QUOTE
        docs[NOTICE]["content"] = docs[NOTICE]["content"].rsplit("\nCompletion record: ", 1)[0] + "\n" + quote
        docs[NOTICE]["completionQuote"] = QUOTE
        facts = [clinical_fact(ORIGINAL, docs[ORIGINAL], QUOTE),
                 clinical_fact(NOTICE, docs[NOTICE], quote, notice=True)]
        self.assertIn(QUOTE, docs[ORIGINAL]["content"])
        self.assertIn(quote, docs[NOTICE]["content"])
        return [owner(key, fact) for key, fact in zip((ORIGINAL, NOTICE), facts)], docs

    def discussions(self, rows, docs):
        return [event for event in unresolved_report_events(rows, docs)
                if event["action"] == "discussion"]

    def assert_not_combined(self, rows, docs, *, original_available=True):
        events = unresolved_report_events(rows, docs)
        if original_available:
            self.assertTrue(any(event["source_keys"] == [ORIGINAL] for event in events))
        self.assertFalse(any({ORIGINAL, NOTICE} <= set(event["source_keys"]) for event in events))

    def test_real_notice_and_call_note_are_one_discussion_with_both_sources(self):
        rows, docs = self.pair()
        initial = self.discussions(rows[:1], {ORIGINAL: docs[ORIGINAL]})[0]
        events = self.discussions(rows, docs)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["occurred_at"], ACTUAL)
        self.assertEqual(event["event_id"], initial["event_id"])
        self.assertEqual(set(event["source_keys"]), {ORIGINAL, NOTICE})
        self.assertEqual(set(event["fact_ids"]), {"fact-" + ORIGINAL, "fact-" + NOTICE})

    def test_notice_does_not_change_original_scope_or_claim_another_report(self):
        rows, docs = self.pair()
        events = self.discussions(rows, docs)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["object_text"], OBJECT)
        self.assertEqual(events[0]["resolution"], "unresolved")
        self.assertEqual(associate_reports(rows, docs), [])

    def test_source_order_does_not_change_canonical_event(self):
        rows, docs = self.pair()
        first = self.discussions(rows, docs)
        second = self.discussions(list(reversed(rows)), dict(reversed(list(docs.items()))))
        self.assertEqual(first, second)

    def test_repeated_projection_keeps_input_facts_and_source_metadata(self):
        rows, docs = self.pair()
        original_rows, original_docs = deepcopy(rows), deepcopy(docs)
        first = self.discussions(rows, docs)
        self.assertEqual(self.discussions(rows, docs), first)
        self.assertEqual(rows, original_rows)
        self.assertEqual(docs, original_docs)

    def test_other_patient_cannot_be_completion_support(self):
        rows, docs = self.pair()
        docs[NOTICE]["source_identity"][1] = "another-patient"
        rows[1]["facts"][0]["source_identity"][1] = "another-patient"
        self.assert_not_combined(rows, docs)

    def test_other_episode_cannot_be_completion_support(self):
        rows, docs = self.pair()
        rows[1]["facts"][0]["episode_id"] = "another-episode"
        rows[1]["episode_ids"] = ["another-episode"]
        docs[NOTICE]["conditionEpisodeId"] = "another-episode"
        self.assert_not_combined(rows, docs)

    def test_fact_episode_conflict_is_not_hidden_by_missing_source_episode_metadata(self):
        rows, docs = self.pair()
        for meta in docs.values():
            meta.pop("conditionEpisodeId", None)
            meta.pop("episodeId", None)
        rows[1]["facts"][0]["episode_id"] = "different-care-episode"
        self.assert_not_combined(rows, docs)

    def test_fact_and_current_source_versions_must_agree(self):
        for source_index, key in ((0, ORIGINAL), (1, NOTICE)):
            with self.subTest(source=key):
                rows, docs = self.pair()
                rows[source_index]["facts"][0]["source_revision"] = "obsolete-version"
                self.assert_not_combined(rows, docs)

    def test_completion_quote_must_exist_in_both_referenced_sources(self):
        for place in ("completionQuote", "original-content", "notice-content"):
            with self.subTest(place=place):
                rows, docs = self.pair()
                if place == "completionQuote":
                    docs[NOTICE]["completionQuote"] = "The nurse discussed a different blood test with the patient."
                elif place == "original-content":
                    docs[ORIGINAL]["content"] = "No matching discussion is recorded in this source."
                else:
                    docs[NOTICE]["content"] = "An appointment was completed without an excerpt."
                self.assert_not_combined(rows, docs, original_available=place != "original-content")

    def test_wrong_completion_source_key_cannot_merge_identical_words(self):
        rows, docs = self.pair()
        docs[NOTICE]["completionSourceId"] = "other-note"
        self.assert_not_combined(rows, docs)

    def test_explicit_completion_revision_must_match_original_current_source(self):
        rows, docs = self.pair()
        docs[NOTICE]["links"].append({"relation": "fulfills-arrangement", "recordKey": ORIGINAL,
                                     "revisionId": "a-different-original-version"})
        self.assert_not_combined(rows, docs)

    def test_wrong_recipient_cannot_merge(self):
        rows, docs = self.pair()
        rows[1]["facts"][0]["report_events"] = [{
            **deepcopy(rows[0]["facts"][0]["report_events"][1]), "recipient": "caregiver",
            "evidence_quote": rows[1]["facts"][0]["text"]}]
        self.assert_not_combined(rows, docs)

    def test_wrong_performer_cannot_merge(self):
        rows, docs = self.pair()
        rows[1]["facts"][0]["report_events"] = [{
            **deepcopy(rows[0]["facts"][0]["report_events"][1]), "performer_role": "doctor",
            "evidence_quote": rows[1]["facts"][0]["text"]}]
        self.assert_not_combined(rows, docs)

    def test_different_action_cannot_be_used_as_evidence_of_discussion(self):
        rows, docs = self.pair()
        rows[1]["facts"][0]["report_events"] = [{
            **deepcopy(rows[0]["facts"][0]["report_events"][1]), "action": "reference",
            "evidence_quote": rows[1]["facts"][0]["text"]}]
        self.assert_not_combined(rows, docs)

    def test_conflicting_completion_time_cannot_merge(self):
        rows, docs = self.pair()
        docs[NOTICE]["completionEvidenceClinicalTime"] = "2026-02-11T10:15:00+02:00"
        self.assert_not_combined(rows, docs)

    def test_cancelled_retracted_negated_or_future_notification_does_not_support_actual(self):
        for change in ("cancelled", "retract", "negated", "future"):
            with self.subTest(change=change):
                rows, docs = self.pair()
                if change == "cancelled":
                    docs[NOTICE]["status"] = "cancelled"
                    rows[1]["facts"][0]["status"] = "cancelled"
                elif change == "retract":
                    docs[NOTICE]["operation"] = "retract"
                elif change == "negated":
                    rows[1]["facts"][0]["is_negated"] = True
                else:
                    docs[NOTICE]["completionEvidenceClinicalTime"] = "2026-06-18T14:00:00+03:00"
                self.assert_not_combined(rows, docs)

    def test_same_day_same_words_without_completion_relationship_stay_two_discussions(self):
        rows, docs = self.pair()
        docs[NOTICE].pop("completionSourceId")
        docs[NOTICE].pop("completionQuote")
        docs[NOTICE].pop("completionEvidenceClinicalTime")
        docs[NOTICE]["clinical_time"] = ACTUAL
        rows[1]["facts"][0]["clinical_time"] = ACTUAL
        self.assertEqual(len(self.discussions(rows, docs)), 2)

    def test_notification_alone_does_not_inherit_the_booking_date(self):
        rows, docs = self.pair()
        events = self.discussions(rows[1:], {NOTICE: docs[NOTICE]})
        self.assertEqual(len(events), 1)
        self.assertNotEqual(events[0].get("occurred_at"), BOOKING)
        self.assertEqual(events[0]["source_keys"], [NOTICE])

    def test_notification_without_completion_time_keeps_actual_time_unknown(self):
        rows, docs = self.pair()
        docs[NOTICE].pop("completionEvidenceClinicalTime")
        events = self.discussions(rows[1:], {NOTICE: docs[NOTICE]})
        self.assertEqual(len(events), 1)
        self.assertIsNone(events[0].get("occurred_at"))

    def test_date_only_original_discussion_does_not_gain_a_precise_clock_from_appointment_notice(self):
        rows, docs = self.pair()
        docs[ORIGINAL]["clinical_time"] = "2026-02-10"
        rows[0]["facts"][0]["clinical_time"] = "2026-02-10"
        events = self.discussions(rows, docs)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["occurred_at"], "2026-02-10")

    def test_ambiguous_two_actual_discussions_cannot_be_chosen_without_completion_time(self):
        rows, docs = self.pair()
        later = deepcopy(rows[0]["facts"][0])
        later["fact_id"] = "second-discussion"
        for event in later["report_events"]:
            event["occurred_at"] = "2026-02-10T11:15:00+02:00"
        rows[0]["facts"].append(later)
        docs[NOTICE].pop("completionEvidenceClinicalTime")
        self.assert_not_combined(rows, docs)

    def test_report_association_retains_the_original_event_scope_and_both_source_evidences(self):
        rows, docs = self.pair()
        quote = "The nurse discussed the MRI report with the patient."
        for index, key in enumerate((ORIGINAL, NOTICE)):
            docs[key]["content"] = ("Completion record: " if index else "") + quote
            f = rows[index]["facts"][0]
            f["text"] = docs[key]["content"]
            f["evidence_quotes"] = [f["text"]]
        docs[NOTICE]["completionQuote"] = quote
        rows[0]["facts"][0]["report_events"] = [{
            "action": "discussion", "status": "completed", "performer_role": "nurse", "recipient": "patient",
            "object_text": "the MRI report", "evidence_quote": quote, "report_reference": "mri-report",
            "report_revision": "r1", "result_names": ["MRI"], "test_date": None, "occurred_at": None}]
        report_fact = clinical_fact("mri-report", docs[ORIGINAL], "No bone infection was found.")
        report_fact.update(fact_id="mri-result", source_key="mri-report", source_identity=["radiology", "type1-diabetes-local-001", "mri"],
                           source_revision="r1", fact_type="result", activity_type="test", status="final", activity_name="MRI",
                           report_events=[], report_events_verified=True,
                           clinical_time="2025-06-17T14:00:00+03:00")
        report = owner("mri-report", report_fact)
        report.update(activity_type="test", title="MRI report")
        docs["mri-report"] = {"key": "mri-report", "source_identity": report_fact["source_identity"],
            "source_revision": "r1", "operation": "create", "documentType": "Radiology report",
            "conditionEpisodeId": "episode-syn-t1d-001", "clinical_time": report_fact["clinical_time"],
            "authored_at": report_fact["clinical_time"], "content": report_fact["text"]}
        reports = associate_reports([report, *rows], docs)
        self.assertEqual(len(reports), 1)
        discussions = [event for event in reports[0]["report_events"] if event["action"] == "discussion"]
        self.assertEqual(len(discussions), 1)
        self.assertEqual(discussions[0]["subject_fact_ids"], ["mri-result"])
        self.assertEqual(set(discussions[0]["source_keys"]), {ORIGINAL, NOTICE})
        self.assertEqual(discussions[0]["occurred_at"], ACTUAL)
        self.assertEqual(reports[0]["patient_discussion"]["state"], "recorded")


class ReportEventPatientObjectTests(unittest.TestCase):
    def one_discussion(self, quote, obj, *, recipient="patient", action="discussion", names=()):
        meta = {"key": "care-note", "source_identity": ["clinic", "person", "care-note"],
                "source_revision": "r1", "operation": "create", "author_role": "nurse",
                "documentType": "Nurse progress note", "conditionEpisodeId": "episode-syn-t1d-001",
                "clinical_time": SYNTH_TIME, "authored_at": SYNTH_TIME, "content": quote}
        f = clinical_fact("care-note", meta, quote)
        f["episode_id"] = meta["conditionEpisodeId"]
        f["report_events"] = [{"action": action, "status": "completed", "performer_role": "nurse",
            "recipient": recipient, "object_text": obj, "report_reference": None, "report_revision": None,
            "result_names": list(names), "test_date": None, "occurred_at": None, "evidence_quote": quote}]
        return [owner("care-note", f)], {"care-note": meta}

    def event(self, rows, docs):
        events = unresolved_report_events(rows, docs)
        self.assertEqual(len(events), 1)
        return events[0]

    def add_panel(self, rows, docs):
        values = [("creatinine", "Creatinine", "Creatinine was 72 micromol/L."),
                  ("hba1c", "HbA1c", "HbA1c was 58 mmol/mol.")]
        facts = []
        for identifier, name, text in values:
            facts.append({"fact_id": identifier, "source_key": "blood-panel", "fact_type": "result",
                "activity_type": "test", "activity_name": name, "text": text, "evidence_quotes": [text],
                "status": "final", "episode_id": "episode-syn-t1d-001",
                "clinical_time": "2025-06-17T09:00:00+03:00", "authored_at": "2025-06-17T10:00:00+03:00"})
        rows.append({"id": "blood-panel-activity", "title": "Blood test panel", "activity_type": "test",
                     "source_keys": ["blood-panel"], "episode_ids": ["episode-syn-t1d-001"],
                     "clinical_time": "2025-06-17T09:00:00+03:00", "facts": facts})
        docs["blood-panel"] = {"key": "blood-panel", "source_identity": ["lab", "person", "blood-panel"],
            "source_revision": "r1", "operation": "create", "documentType": "Laboratory report",
            "conditionEpisodeId": "episode-syn-t1d-001", "clinical_time": "2025-06-17T09:00:00+03:00",
            "authored_at": "2025-06-17T10:00:00+03:00", "content": "\n".join(f["text"] for f in facts)}

    def test_patient_copy_keeps_recorded_pump_and_glucose_monitor_object(self):
        rows, docs = self.one_discussion(DEVICE_QUOTE, "pump and glucose-monitor reports", names=("pump", "glucose-monitor"))
        text = self.event(rows, docs)["patient_text"].lower()
        self.assertIn("pump", text)
        self.assertTrue("glucose" in text or "blood sugar" in text)
        self.assertIn("with you", text)

    def test_other_recorded_report_objects_are_kept_without_a_disease_specific_template(self):
        for action in ("discussion", "review"):
            with self.subTest(action=action):
                verb = "discussed" if action == "discussion" else "reviewed"
                quote = "The nurse " + verb + " the renal function report with the patient."
                rows, docs = self.one_discussion(quote, "the renal function report", action=action, names=("renal function",))
                text = self.event(rows, docs)["patient_text"].lower()
                self.assertTrue("renal" in text or "kidney" in text)
                self.assertIn("function", text)
                self.assertIn("report", text)

    def test_object_not_supported_by_event_quote_is_not_repeated_to_patient(self):
        quote = "The nurse discussed the renal function report with the patient."
        rows, docs = self.one_discussion(quote, "the brain MRI report")
        text = self.event(rows, docs)["patient_text"].lower()
        self.assertNotIn("brain", text)
        self.assertNotIn("mri", text)

    def test_generic_result_object_does_not_guess_the_only_available_report(self):
        quote = "The nurse discussed the result with the patient."
        rows, docs = self.one_discussion(quote, "the result")
        self.add_panel(rows, docs)
        event = self.event(rows, docs)
        self.assertEqual(event["reason"], "report_object_not_identified")
        self.assertNotIn("creatinine", event["patient_text"].lower())
        self.assertNotIn("hba1c", event["patient_text"].lower())
        report = associate_reports(rows, docs)[0]
        self.assertEqual(report["patient_discussion"]["state"], "not_recorded")

    def test_pronouns_and_generic_possessives_do_not_become_named_report_objects(self):
        for obj in ("it", "them", "that report", "her results", "his results", "their results",
                    "my results", "all of them", "those ones"):
            with self.subTest(object=obj):
                quote = "The nurse discussed " + obj + " with the patient."
                rows, docs = self.one_discussion(quote, obj)
                event = self.event(rows, docs)
                self.assertFalse(event["object_identified"])
                self.assertEqual(event["patient_text"], "Your nurse discussed test results with you.")

    def test_recorded_caregiver_discussion_is_not_addressed_as_patient_discussion(self):
        quote = "The nurse discussed the renal function report with the caregiver."
        rows, docs = self.one_discussion(quote, "the renal function report", recipient="caregiver")
        event = self.event(rows, docs)
        self.assertEqual(event["recipient"], "caregiver")
        self.assertIn("with your caregiver", event["patient_text"])
        self.assertNotIn("with you.", event["patient_text"])

    def test_named_component_does_not_become_discussion_of_the_whole_panel(self):
        quote = "The nurse discussed the creatinine result with the patient."
        rows, docs = self.one_discussion(quote, "the creatinine result", names=("creatinine",))
        self.add_panel(rows, docs)
        report = associate_reports(rows, docs)[0]
        self.assertEqual(report["patient_discussion"]["state"], "not_recorded")
        partial = report["partial_discussions"]
        self.assertEqual(len(partial), 1)
        self.assertEqual(partial[0]["subject_fact_ids"], ["creatinine"])
        self.assertIn("creatinine", partial[0]["patient_text"].lower())
        self.assertNotIn("hba1c", partial[0]["patient_text"].lower())

    def test_two_separate_component_sentences_do_not_claim_one_full_report_discussion(self):
        quote = "The nurse discussed the creatinine result with the patient."
        rows, docs = self.one_discussion(quote, "the creatinine result", names=("creatinine",))
        another = deepcopy(rows[0]["facts"][0])
        another["fact_id"] = "another-component-discussion"
        another_quote = "The nurse discussed the HbA1c result with the patient."
        another.update(text=another_quote, evidence_quotes=[another_quote])
        another["report_events"] = [{**deepcopy(another["report_events"][0]), "evidence_quote": another_quote,
            "object_text": "the HbA1c result", "result_names": ["HbA1c"]}]
        rows[0]["facts"].append(another)
        docs["care-note"]["content"] += "\n" + another_quote
        self.add_panel(rows, docs)
        report = associate_reports(rows, docs)[0]
        self.assertEqual(report["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(len(report["partial_discussions"]), 2)
        for event in report["partial_discussions"]:
            self.assertEqual(len(event["subject_fact_ids"]), 1)

    def test_patient_object_copy_does_not_rewrite_source_or_event_evidence(self):
        rows, docs = self.one_discussion(DEVICE_QUOTE, "pump and glucose-monitor reports")
        before_rows, before_docs = deepcopy(rows), deepcopy(docs)
        event = self.event(rows, docs)
        self.assertEqual(event["evidence_quotes"], [DEVICE_QUOTE])
        self.assertEqual(event["object_text"], "pump and glucose-monitor reports")
        self.assertEqual(rows, before_rows)
        self.assertEqual(docs, before_docs)


if __name__ == "__main__":
    unittest.main()
