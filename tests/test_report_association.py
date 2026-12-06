"""Evidence boundaries for the report association contract.

These pure-object fixtures exercise record identity and communication evidence.
They do not establish clinical validity or patient usability.
"""
from copy import deepcopy
import unittest

from pathway_generator.report_association import associate_reports, retained_report_versions, unresolved_report_events, _result_comparison
from pathway_generator.presentation import add_care_steps


REPORT_TIME = "2026-02-04T11:58:00+02:00"
CORRECTED_AT = "2026-02-04T12:10:00+02:00"
NOTE_TIME = "2026-02-04T12:30:00+02:00"


def fact(key, source, kind, text, *, status="completed", name=None, **extra):
    return {"fact_id": key, "source_key": source, "fact_type": kind,
            "text": text, "evidence_quotes": [text], "status": status,
            "episode_id": "episode", "activity_name": name or key, **extra}


def activity(key, source, kind, facts, *, when=NOTE_TIME, title=None):
    return {"id": key, "title": title or key, "activity_type": kind,
            "clinical_time": when, "source_keys": [source],
            "episode_ids": ["episode"], "facts": facts}


class ReportAssociationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.report = activity("report-activity", "lab", "test", [
            fact("result", "lab", "result", "Influenza A RNA detected.",
                 status="final", name="Influenza A RNA PCR")], when=REPORT_TIME)
        self.documents = {
            "lab": {"documentType": "Laboratory report",
                    "source_identity": ["lab", "patient", "R1"],
                    "source_revision": "r2", "operation": "correct",
                    "clinical_time": REPORT_TIME, "authored_at": CORRECTED_AT},
            "note": {"documentType": "Physician note",
                     "source_identity": ["clinic", "patient", "N1"],
                     "source_revision": "r1", "clinical_time": NOTE_TIME,
                     "author_role": "physician",
                     "links": [{"relation": "about-report", "recordKey": "lab", "revisionId": "r2"}]},
        }

    def associated(self, *others):
        rows = associate_reports([deepcopy(self.report), *deepcopy(others)], deepcopy(self.documents))
        return next(row for row in rows if row["source_keys"] == ["lab"])

    def call(self, key="call", text="The report was explained to the patient by telephone.", **fields):
        fields.setdefault("source_links", deepcopy(self.documents["note"]["links"]))
        return activity(key, "note", "contact", [fact(key + "-fact", "note", "communication", text, **fields)])

    def assert_unrecorded(self, row):
        self.assertEqual(row["review_status"], "not_recorded")
        for field in ("clinical_review", "patient_discussion", "result_contact"):
            self.assertEqual(row[field]["state"], "not_recorded")

    def test_retained_thin_diff_cannot_overwrite_the_same_complete_report_version(self):
        full = {**self.report["facts"][0], "source_revision": "r1",
                "source_identity": ["lab", "patient", "R1"], "encounter_id": "original-encounter"}
        meta = {**self.documents["lab"], "source_revision": "r1", "content": full["text"]}
        entry = {"identity": full["source_identity"], "revision": "r1", "source_keys": ["lab"],
                 "source_documents": {"lab": meta}, "facts": [full]}
        thin = deepcopy(entry)
        thin["facts"] = [{key: full[key] for key in ("fact_id", "fact_type", "source_key", "source_identity", "activity_name", "text", "status")}]
        for entries in ([entry, thin], [thin, entry]):
            with self.subTest(complete_first=entries[0] is entry):
                retained = retained_report_versions({"report_history": deepcopy(entries)})
                self.assertEqual(len(retained), 1)
                self.assertEqual(retained[0]["facts"], [full])

    def test_retained_conflicting_complete_facts_do_not_choose_a_history_answer(self):
        quote = "Influenza A RNA detected."
        changed_quote = "Influenza A RNA not detected."
        full = {**self.report["facts"][0], "source_revision": "r1", "source_identity": ["lab", "patient", "R1"]}
        meta = {**self.documents["lab"], "source_revision": "r1", "content": quote + "\n" + changed_quote}
        entry = {"identity": full["source_identity"], "revision": "r1", "source_keys": ["lab"],
                 "source_documents": {"lab": meta}, "facts": [full]}
        conflict = deepcopy(entry)
        conflict["facts"][0].update(text=changed_quote, evidence_quotes=[changed_quote])
        retained = retained_report_versions({"report_history": [entry, conflict]})
        self.assertEqual(retained[0]["facts"], [])
        replayed = retained_report_versions({"report_history": retained}, {"report_history": [entry]})
        self.assertEqual(replayed[0]["facts"], [])

    def test_same_version_conflicting_source_content_or_metadata_blocks_the_whole_history_source(self):
        full = {**self.report["facts"][0], "source_revision": "r1", "source_identity": ["lab", "patient", "R1"]}
        meta = {**self.documents["lab"], "source_revision": "r1", "content": full["text"]}
        original = {"identity": full["source_identity"], "revision": "r1", "source_keys": ["lab"],
                    "source_documents": {"lab": meta}, "facts": [full]}
        for field, changed in (("content", "Influenza A RNA not detected."),
                               ("encounterId", "other-encounter"), ("author_role", "other-author")):
            with self.subTest(field=field):
                entry = deepcopy(original)
                entry["source_documents"]["lab"].setdefault(field, "original-value")
                conflict = deepcopy(entry)
                conflict["source_documents"]["lab"][field] = changed
                if field == "content":
                    conflict["facts"][0].update(text=changed, evidence_quotes=[changed])
                for entries in ([entry, conflict], [conflict, entry]):
                    retained = retained_report_versions({"report_history": entries})
                    self.assertEqual(retained[0]["facts"], [])
                    self.assertEqual(retained[0]["conflicted_source_keys"], ["lab"])
                    self.assertEqual(retained[0]["source_documents"]["lab"], {})
                    replayed = retained_report_versions({"report_history": retained}, {"report_history": [entry]})
                    self.assertEqual(replayed[0]["facts"], [])

    def test_history_metadata_upgrade_can_add_missing_identity_fields_without_changing_original_content(self):
        full = {**self.report["facts"][0], "source_revision": "r2", "source_identity": ["lab", "patient", "R1"]}
        meta = {**self.documents["lab"], "content": full["text"], "metadata_version": "old"}
        entry = {"identity": full["source_identity"], "revision": "r2", "source_keys": ["lab"],
                 "source_documents": {"lab": meta}, "facts": [full]}
        refreshed = deepcopy(entry)
        refreshed["source_documents"]["lab"].update(metadata_version="new", predecessor_revision="r1")
        retained = retained_report_versions({"report_history": [entry, refreshed]})
        self.assertEqual(retained[0]["facts"], [full])
        self.assertEqual(retained[0]["source_documents"]["lab"]["predecessor_revision"], "r1")

    def test_explicit_old_revision_cannot_fall_back_to_matching_current_content(self):
        self.documents["note"]["links"][0]["revisionId"] = "r1"
        recap = activity("recap", "note", "test", [fact("recap-result", "note", "result",
            "Influenza A RNA detected.", name="Influenza A RNA PCR", status="reported")])
        self.assert_unrecorded(self.associated(recap, self.call()))

    def test_explicit_different_report_cannot_fall_back_to_matching_content(self):
        self.documents["note"]["links"][0]["recordKey"] = "older-report"
        recap = activity("recap", "note", "test", [fact("recap-result", "note", "result",
            "Influenza A RNA detected.", name="Influenza A RNA PCR", status="reported")])
        self.assert_unrecorded(self.associated(recap, self.call()))

    def test_negated_review_is_not_positive_review_evidence(self):
        for flag in (False, True):
            with self.subTest(negation_flag=flag):
                self.documents["note"]["content"] = "The report was not reviewed."
                row = self.associated(self.call(text="The report was not reviewed with the patient.", is_negated=flag))
                self.assert_unrecorded(row)

    def test_explicit_reference_does_not_excuse_an_opposite_result_with_sample_or_method_words(self):
        for text in ("Influenza A RNA was not detected in the sample.",
                     "Influenza A RNA was not detected by PCR.",
                     "No Influenza A RNA was detected in blood."):
            with self.subTest(text=text):
                recap = activity("recap", "note", "test", [fact("opposite-result", "note", "result", text,
                    name="Influenza A RNA PCR", status="reported")])
                self.documents["note"]["content"] = text + " The report was explained to the patient by telephone."
                self.assert_unrecorded(self.associated(recap, self.call()))

    def test_historical_review_in_current_note_does_not_review_current_version(self):
        self.documents["note"]["content"] = "Historical context: the report was reviewed with the patient last year."
        row = self.associated(self.call(text="The report was reviewed with the patient last year.", is_historical=True))
        self.assert_unrecorded(row)

    def test_other_report_discussion_in_same_source_does_not_explain_this_report(self):
        self.documents["note"]["content"] = (
            "The respiratory virus report was reviewed. "
            "A separate blood glucose report was discussed with the patient by telephone.")
        row = self.associated(self.call(text="The blood glucose report was discussed with the patient by telephone.",
                                        name="Blood glucose results call"))
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(row["result_contact"]["state"], "not_recorded")

    def test_late_documentation_does_not_move_call_after_report_correction(self):
        for clock in ("occurred_at", "performed_start", "clinical_time"):
            with self.subTest(actual_clock=clock):
                earlier = {clock: "2026-02-04T12:00:00+02:00", "authored_at": NOTE_TIME}
                self.documents["note"]["content"] = "The report was reviewed."
                self.assert_unrecorded(self.associated(self.call(**earlier)))

    def test_historical_negated_or_cancelled_booking_does_not_make_patient_wait(self):
        cases = [
            {"is_historical": True},
            {"is_negated": True},
            {"text": "A results call is not booked."},
            {"status": "cancelled"},
            {"scheduled_start": "2026-01-01T09:00:00+02:00"},
        ]
        for changed in cases:
            with self.subTest(changed=changed):
                fields = {"status": "booked", "name": "Results call",
                          "scheduled_start": "2026-02-04T13:00:00+02:00", **changed}
                text = fields.pop("text", "A results call is booked.")
                booking = activity("booking", "note", "contact", [fact("booking-fact", "note", "appointment", text, **fields)])
                self.assert_unrecorded(self.associated(booking))

    def test_current_version_booking_has_its_own_evidence(self):
        booking = activity("booking", "note", "contact", [fact("booking-fact", "note", "appointment",
            "A results call is booked.", status="booked", name="Results call",
            scheduled_start="2026-02-04T13:00:00+02:00")])
        row = self.associated(booking)
        self.assertEqual(row["review_status"], "awaiting_discussion")
        self.assertEqual(row["patient_discussion"]["activity_id"], "booking")
        self.assertEqual(row["patient_discussion"]["evidence_fact_ids"], ["booking-fact"])

    def test_review_discussion_and_call_evidence_exclude_unrelated_instructions_and_history(self):
        historical = self.call("old-call", is_historical=True)
        medication = activity("medication", "note", "care", [fact("medication-fact", "note", "instruction",
            "Take a tablet with water.")])
        current = self.call("current-call", text="The report was reviewed with the patient by telephone.")
        row = self.associated(historical, medication, current)
        self.assertEqual(row["review_status"], "discussed")
        for field in ("clinical_review", "patient_discussion", "result_contact"):
            evidence = row[field]
            self.assertEqual(evidence["state"], "recorded")
            self.assertEqual(evidence["activity_id"], "current-call")
            self.assertEqual(evidence["evidence_fact_ids"], ["current-call-fact"])
            self.assertEqual(evidence["fact_ids"], ["current-call-fact"])
            self.assertEqual(evidence["subject_fact_ids"], ["result"])
            self.assertNotIn("Take a tablet with water.", evidence["evidence_quotes"])

    def test_result_contact_points_to_report_call_rather_than_other_phone_education(self):
        education = self.call("insulin-teaching-call", text="The nurse provided insulin pump education by telephone.")
        result_call = self.call("results-call", text="The report was reviewed with the patient by telephone.")
        row = self.associated(education, result_call)
        self.assertEqual(row["result_contact"]["activity_id"], "results-call")
        self.assertEqual(row["result_contact"]["evidence_fact_ids"], ["results-call-fact"])

    def test_other_episode_communication_in_mixed_note_is_not_current_discussion(self):
        unrelated = self.call("other-episode-call", text="The report was reviewed with the patient by telephone.",
                              episode_id="other-episode")
        current = activity("current-care", "note", "care", [fact("current-care-fact", "note", "instruction",
            "Rest and drink fluids.")])
        self.assert_unrecorded(self.associated(unrelated, current))

    def test_negative_result_remains_a_real_report_and_can_have_documented_discussion(self):
        self.report["facts"][0].update(text="Influenza A RNA not detected.",
                                       evidence_quotes=["Influenza A RNA not detected."], is_negated=True)
        row = self.associated(self.call())
        self.assertEqual(row["review_status"], "discussed")
        self.assertEqual([f["fact_id"] for f in row["result_facts"]], ["result"])

    def test_correction_keeps_old_recap_and_message_attached_to_original_after_later_update(self):
        identity = ["lab", "patient", "respiratory-panel"]
        original_key, correction_key = "original-report", "corrected-report"
        names = ("Influenza A RNA PCR", "Influenza B RNA PCR", "SARS-CoV-2 RNA PCR")

        def results(source, revision, *, positive_a, status="final", source_identity=None):
            rows = []
            for index, name in enumerate(names):
                positive = index == 0 and positive_a
                text = name.replace(" PCR", "") + (" detected." if positive else " not detected.")
                rows.append(fact(source + "-" + str(index), source, "result", text,
                    status=status, name=name, activity_type="test", is_negated=not positive,
                    source_identity=source_identity or identity, source_revision=revision))
            return rows

        original = activity("original-result-activity", original_key, "test",
            results(original_key, "original", positive_a=True), when=REPORT_TIME)
        original_meta = {"documentType": "Laboratory respiratory-virus report",
            "source_identity": identity, "source_revision": "original", "operation": "create",
            "clinical_time": REPORT_TIME, "authored_at": "2026-02-04T12:02:00+02:00",
            "conditionEpisodeId": "episode"}
        previous = {"patient_id": "patient", "version": 1, "as_of": "2026-02-04T12:45:00+02:00",
            "summary": {}, "next_actions": [], "source_documents": {original_key: original_meta},
            "tracks": [{"id": "respiratory", "title": "Respiratory care", "status": "active",
                        "current_stage": "treatment", "activities": [original]}]}

        corrected = activity("different-result-activity", correction_key, "test",
            results(correction_key, "corrected", positive_a=False), when=REPORT_TIME)
        corrected["source_operations"] = {correction_key: "correct"}
        corrected_meta = {**original_meta, "source_revision": "corrected", "operation": "correct",
                          "authored_at": "2026-02-04T12:55:00+02:00"}
        recap = activity("physician-recap", "physician-note", "test",
            results("physician-note", "original", positive_a=True, status="reported",
                    source_identity=["clinic", "patient", "review-note"]),
            when="2026-02-04T12:25:00+02:00")
        result_call = activity("original-results-call", "physician-note", "contact", [
            fact("original-call", "physician-note", "communication",
                 "The original report was reviewed with the patient by telephone.")],
            when="2026-02-04T12:25:00+02:00")
        message = activity("secure-result-message", "portal-message", "test",
            results("portal-message", "original", positive_a=True, status="reported",
                    source_identity=["clinic", "patient", "portal-message"]),
            when="2026-02-04T12:42:00+02:00")
        current = {**deepcopy(previous), "version": 2, "as_of": "2026-02-04T13:00:00+02:00",
            "source_documents": {
                correction_key: corrected_meta,
                "physician-note": {"documentType": "Physician note", "author_role": "physician",
                    "clinical_time": "2026-02-04T12:25:00+02:00", "conditionEpisodeId": "episode",
                    "content": "Result review: Influenza A RNA detected; influenza B and SARS-CoV-2 RNA not detected."},
                "portal-message": {"documentType": "Secure patient message",
                    "clinical_time": "2026-02-04T12:42:00+02:00", "conditionEpisodeId": "episode"}},
            "last_update": {"source_keys": [correction_key], "change_details": [
                {"type": "removed", "previous": original}]},
            "tracks": [{**deepcopy(previous["tracks"][0]),
                        "activities": [corrected, recap, result_call, message]}]}
        for snapshot in (previous, current):
            for owner in snapshot["tracks"][0]["activities"]:
                owner.update(phase="investigation", status=owner["facts"][0]["status"],
                             track_id="respiratory", text=" ".join(f["text"] for f in owner["facts"]))
        # The earlier accepted snapshot remains available even when the report
        # receives new activity identifiers and no current activity has history.
        current["report_history"] = retained_report_versions(current, previous)
        saved_old = [entry for entry in current["report_history"] if entry["source_keys"] == [original_key]]
        self.assertEqual(len(saved_old), 1)
        self.assertEqual(saved_old[0]["revision"], "original")
        self.assertEqual({f["fact_id"] for f in saved_old[0]["facts"]},
                         {f["fact_id"] for f in original["facts"]})

        for ordinary_update in (False, True):
            with self.subTest(last_update_cleared=ordinary_update):
                if ordinary_update:
                    current["last_update"] = {}
                    current["as_of"] = "2026-02-04T14:00:00+02:00"
                current = add_care_steps(current)
                cards = current["patient_summary"]["results"]
                self.assertEqual(len(cards), 1)
                card = cards[0]
                self.assertEqual(card["source_kind"], "formal_report")
                self.assertEqual(card["report_revision"], "corrected")
                self.assertEqual(card["report_source_keys"], [correction_key])
                self.assertEqual(set(card["report_fact_ids"]),
                                 {f["fact_id"] for f in corrected["facts"]})
                self.assertEqual(len(card["result_lines"]), 3)
                self.assertTrue(all("not detected" in line for line in card["result_lines"]))
                self.assertEqual(card["review_status"], "not_recorded")
                for state in ("clinical_review", "patient_discussion", "result_contact"):
                    self.assertEqual(card[state]["state"], "not_recorded")
                related = card["related_messages"]
                self.assertEqual({tuple(row["source_keys"]) for row in related},
                                 {("physician-note",), ("portal-message",)})
                self.assertTrue(all(row["related_to_earlier_revision"] for row in related))
                self.assertTrue(all(row["related_report_revision"] == "original" for row in related))
                self.assertTrue(all(row["related_report_source_keys"] == [original_key] for row in related))
                self.assertEqual(next(row["sent_at"] for row in related if row["source_kind"] == "patient_message"),
                                 "2026-02-04T12:42:00+02:00")
                self.assertEqual(len(card["result_changes"]), 1)
                change = card["result_changes"][0]
                self.assertEqual(change["previous_fact_id"], original["facts"][0]["fact_id"])
                self.assertEqual(change["fact_id"], corrected["facts"][0]["fact_id"])
                self.assertIn("Influenza A", change["previous_text"])
                self.assertNotIn("not detected", change["previous_text"])
                self.assertIn("not detected", change["current_text"])


class ReportEventResolutionTests(unittest.TestCase):
    def report(self, key, title, when=REPORT_TIME, *, values=None):
        values = values or [(title, title + " is recorded.")]
        owner = activity(key + "-activity", key, "test", [
            fact(key + "-" + str(i), key, "result", text, status="final", name=name, activity_type="test")
            for i, (name, text) in enumerate(values)], when=when)
        meta = {"documentType": title + " report", "source_identity": ["lab", "patient", key],
                "source_revision": "r1", "operation": "create", "clinical_time": when,
                "conditionEpisodeId": "episode"}
        return owner, meta

    def event_fact(self, key, action, obj, quote, *, kind="communication", names=None, **fields):
        event = {"action": action, "status": "completed", "performer_role": "nurse",
                 "recipient": "patient" if action == "discussion" else "unspecified", "object_text": obj,
                 "report_reference": None, "report_revision": None, "test_date": None,
                 "result_names": names or [], "evidence_quote": quote, "occurred_at": None, **fields}
        return fact(key, "note", kind, quote, report_events=[event])

    def rows(self, reports, facts, *, when=NOTE_TIME, content=None):
        owners = [owner for owner, meta in reports]
        docs = {owner["source_keys"][0]: meta for owner, meta in reports}
        docs["note"] = {"documentType": "Progress note", "clinical_time": when,
                        "conditionEpisodeId": "episode", "content": content or "\n".join(f["text"] for f in facts)}
        owners.append(activity("note-activity", "note", "care", facts, when=when))
        return owners, docs

    def test_named_review_does_not_depend_on_fact_classification_or_one_day_window(self):
        quote = "After review of the tissue culture and clinical progress, the physician recorded the plan."
        f = self.event_fact("review", "review", "the tissue culture", quote, kind="procedure", names=["tissue culture"], performer_role="physician")
        owners, docs = self.rows([self.report("culture", "Tissue culture")], [f], when="2026-03-01T09:00:00+02:00")
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["clinical_review"]["responsible_role"], "physician")
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertIn("Your doctor reviewed this test result.", row["review_summary_text"])
        self.assertIn("Your records do not show that this result was discussed with you. If you have questions, ask your care team.", row["review_summary_text"])

    def test_report_summary_keeps_review_contact_and_partial_caregiver_discussion(self):
        report = self.report("panel", "Respiratory virus", values=[
            ("Influenza A PCR", "Influenza A detected."), ("Influenza B PCR", "Influenza B not detected.")])
        review = self.event_fact("review", "review", "Respiratory virus", "The physician reviewed the respiratory virus report.",
                                 names=["Respiratory virus"], performer_role="physician")
        call = self.event_fact("call", "contact", "Respiratory virus", "The respiratory virus results call with the patient took place.",
                               names=["Respiratory virus"], recipient="patient")
        discussion = self.event_fact("discussion", "discussion", "influenza A", "The nurse discussed influenza A with the caregiver.",
                                     names=["influenza A"], recipient="caregiver")
        owners, docs = self.rows([report], [review, call, discussion])
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(row["partial_discussions"][0]["subject_fact_ids"], ["panel-0"])
        summary = row["review_summary_text"]
        self.assertIn("Your doctor reviewed this test result.", summary)
        self.assertIn("The results call took place.", summary)
        self.assertIn("Your nurse discussed part of this report with your caregiver.", summary)
        self.assertIn("Discussion of the full report is not recorded here.", summary)
        self.assertNotIn("discussed this result with you", summary)

    def test_recorded_discussion_does_not_hide_partial_review_or_contact(self):
        report = self.report("panel", "Respiratory virus", values=[
            ("Influenza A PCR", "Influenza A detected."), ("Influenza B PCR", "Influenza B not detected.")])
        review = self.event_fact("review", "review", "influenza A", "The physician reviewed influenza A.",
                                 names=["influenza A"], performer_role="physician")
        message = self.event_fact("message", "contact", "Respiratory virus", "A message about the respiratory virus report was sent to the caregiver.",
                                  names=["Respiratory virus"], recipient="caregiver")
        discussion = self.event_fact("discussion", "discussion", "Respiratory virus", "The nurse discussed the respiratory virus report with the caregiver.",
                                     names=["Respiratory virus"], recipient="caregiver")
        owners, docs = self.rows([report], [review, message, discussion])
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "not_recorded")
        self.assertEqual(row["patient_discussion"]["state"], "recorded")
        summary = row["review_summary_text"]
        self.assertIn("Your doctor reviewed part of this report.", summary)
        self.assertIn("A message about these results was sent to your caregiver.", summary)
        self.assertIn("Your nurse discussed this result with your caregiver.", summary)
        self.assertNotIn("Whether this result was discussed", summary)
        self.assertNotIn("Discussion of the full report is not recorded", summary)
        self.assertNotIn("discussed this result with you.", summary)

    def test_planned_caregiver_contact_remains_evidence_without_a_summary_promise(self):
        report = self.report("mri", "MRI")
        review = self.event_fact("review", "review", "MRI", "The physician reviewed the MRI report.",
                                 names=["MRI"], performer_role="physician")
        planned = self.event_fact("planned", "contact", "MRI", "A call about the MRI report with the caregiver is arranged.",
                                  names=["MRI"], recipient="caregiver", status="planned")
        planned.update(status="booked", scheduled_start="2026-02-04T13:00:00+02:00")
        owners, docs = self.rows([report], [review, planned])
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["patient_discussion"]["state"], "scheduled")
        self.assertEqual(row["patient_discussion"]["recipient"], "caregiver")
        self.assertEqual(row["result_contact"]["state"], "not_recorded")
        summary = row["review_summary_text"]
        self.assertIn("Your doctor reviewed this test result.", summary)
        self.assertIn("Your records do not show that this result was discussed with you. If you have questions, ask your care team.", summary)
        self.assertNotIn("arranged", summary)
        self.assertNotIn("will call", summary)
        self.assertNotIn("has not discussed", summary)
        self.assertNotIn("took place", summary)

    def test_one_source_can_reference_two_different_reports_without_reviewing_them(self):
        f = self.event_fact("ultrasound", "reference", "the ultrasound", "The ultrasound showed a collection.", names=["ultrasound"])
        f["report_events"].append({**f["report_events"][0], "object_text": "the radiograph", "result_names": ["radiograph"],
                                   "evidence_quote": "The radiograph could not exclude bone involvement."})
        f["evidence_quotes"].append("The radiograph could not exclude bone involvement.")
        owners, docs = self.rows([self.report("us", "Ultrasound"), self.report("xr", "X-ray")], [f])
        rows = associate_reports(owners, docs)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(len(row["references"]), 1)
            self.assertEqual(row["clinical_review"]["state"], "not_recorded")
            self.assertEqual(row["patient_discussion"]["state"], "not_recorded")

    def test_unidentified_discussion_survives_without_certifying_only_visible_report(self):
        quote = "The nurse reviewed the result and prior plan with the patient."
        f = self.event_fact("discussion", "discussion", "the result", quote)
        duplicate = deepcopy(f)
        duplicate["fact_id"] = "another-fact-for-the-same-sentence"
        owners, docs = self.rows([self.report("pcr", "Respiratory virus")], [f, duplicate], when="2026-02-10T10:15:00+02:00")
        self.assertEqual(associate_reports(owners, docs)[0]["patient_discussion"]["state"], "not_recorded")
        unresolved = unresolved_report_events(owners, docs)
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0]["action"], "discussion")
        self.assertEqual(unresolved[0]["episode_ids"], ["episode"])
        self.assertIn("your care plan", unresolved[0]["patient_text"])
        self.assertEqual(len(unresolved[0]["fact_ids"]), 2)

    def test_named_single_panel_member_does_not_explain_other_members(self):
        quote = "The nurse discussed the influenza A result with the patient."
        f = self.event_fact("discussion", "discussion", "influenza A", quote, names=["influenza A"])
        report = self.report("panel", "Respiratory virus", values=[("Influenza A PCR", "Influenza A detected."), ("Influenza B PCR", "Influenza B not detected.")])
        owners, docs = self.rows([report], [f])
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(row["partial_discussions"][0]["subject_fact_ids"], ["panel-0"])

    def test_repeat_named_tests_are_ambiguous_without_date_or_reference(self):
        f = self.event_fact("discussion", "discussion", "tissue culture", "The nurse discussed the tissue culture with the patient.", names=["tissue culture"])
        owners, docs = self.rows([self.report("first", "Tissue culture"), self.report("repeat", "Tissue culture")], [f])
        self.assertTrue(all(r["patient_discussion"]["state"] == "not_recorded" for r in associate_reports(owners, docs)))
        self.assertEqual(len(unresolved_report_events(owners, docs)), 1)

    def test_generic_object_requires_same_paragraph_antecedent_not_other_source_content(self):
        report = self.report("mri", "MRI", values=[("MRI", "No bone infection was found.")])
        quote = "The report was explained to the patient."
        f = self.event_fact("discussion", "discussion", "the report", quote)
        recap = fact("recap", "note", "result", "No bone infection was found.", status="reported", name="MRI", activity_type="test")
        recap["evidence_quotes"] = ["No bone infection was found."]
        for separator, expected in ((" ", "recorded"), ("\n", "not_recorded")):
            with self.subTest(separator=separator):
                owners, docs = self.rows([report], [f, recap], content="No bone infection was found." + separator + quote)
                row = next(r for r in associate_reports(owners, docs) if r["source_keys"] == ["mri"])
                self.assertEqual(row["patient_discussion"]["state"], expected)

    def test_principal_test_name_covers_the_report_but_a_component_does_not(self):
        report = self.report("specimen", "Tissue microbiology", values=[
            ("Deep tissue culture", "The deep tissue culture grew an organism."),
            ("Drug susceptibility", "The isolate was susceptible to the recorded drug.")])
        quote = "The physician reviewed the tissue culture."
        f = self.event_fact("review", "review", "tissue culture", quote, names=["tissue culture"], performer_role="physician")
        owners, docs = self.rows([report], [f])
        # 没有明确主检查名称，不能用“微生物”推断整份培养及药敏都已查看。
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "not_recorded")
        self.assertEqual(row["partial_reviews"][0]["subject_fact_ids"], ["specimen-0"])
        docs["specimen"]["content"] = (
            "Result: The deep tissue culture grew an organism.\n"
            "Susceptibility: The isolate was susceptible to the recorded drug.")
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["clinical_review"]["subject_fact_ids"], ["specimen-0", "specimen-1"])
        f["report_events"][0].update(object_text="drug susceptibility", result_names=["drug susceptibility"])
        f["report_events"][0]["evidence_quote"] = "The physician reviewed the drug susceptibility."
        f["text"] = f["evidence_quotes"][0] = f["report_events"][0]["evidence_quote"]
        owners, changed_docs = self.rows([report], [f])
        changed_docs["specimen"]["content"] = docs["specimen"]["content"]
        row = associate_reports(owners, changed_docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "not_recorded")
        self.assertEqual(row["partial_reviews"][0]["subject_fact_ids"], ["specimen-1"])

    def test_first_result_in_an_explicit_panel_does_not_name_the_whole_panel(self):
        report = self.report("panel", "Influenza panel", values=[
            ("Influenza A", "Influenza A was detected."), ("Influenza B", "Influenza B was not detected.")])
        quote = "The nurse discussed influenza A with the patient."
        f = self.event_fact("discussion", "discussion", "influenza A", quote, names=["influenza A"])
        owners, docs = self.rows([report], [f])
        docs["panel"]["content"] = "Result: The influenza A was detected.\nInfluenza B: Not detected."
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(row["partial_discussions"][0]["subject_fact_ids"], ["panel-0"])

    def test_report_primary_name_is_not_specific_to_culture(self):
        report = self.report("biopsy", "Skin pathology", values=[
            ("Skin biopsy", "The skin biopsy showed inflammation."), ("Margin assessment", "The margin was clear.")])
        quote = "The physician reviewed the skin biopsy."
        f = self.event_fact("review", "review", "skin biopsy", quote, names=["skin biopsy"], performer_role="physician")
        owners, docs = self.rows([report], [f])
        docs["biopsy"]["content"] = "Result: The skin biopsy showed inflammation.\nMargin: Clear."
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["clinical_review"]["subject_fact_ids"], ["biopsy-0", "biopsy-1"])

    def test_named_test_month_disambiguates_without_inventing_a_test_day(self):
        first = self.report("january", "MRI", when="2026-01-04T11:00:00+02:00")
        second = self.report("february", "MRI", when="2026-02-04T11:00:00+02:00")
        quote = "The nurse discussed the January 2026 MRI with the patient."
        f = self.event_fact("discussion", "discussion", "MRI", quote, names=["MRI"], test_date="2026-01")
        owners, docs = self.rows([first, second], [f])
        rows = associate_reports(owners, docs)
        self.assertEqual(next(r for r in rows if r["source_keys"] == ["january"])["patient_discussion"]["state"], "recorded")
        self.assertEqual(next(r for r in rows if r["source_keys"] == ["february"])["patient_discussion"]["state"], "not_recorded")

    def test_same_paragraph_result_objects_combine_without_inventing_performer_or_explanation(self):
        report = self.report("panel", "Respiratory virus", values=[
            ("Influenza A PCR", "Influenza A detected."),
            ("Influenza B PCR", "Influenza B not detected."),
            ("SARS-CoV-2 PCR", "SARS-CoV-2 not detected.")])
        quote = "Result review: Influenza A was detected; influenza B and SARS-CoV-2 were not detected."
        reviews = [self.event_fact("review-" + str(i), "review", name, quote,
                   kind="result", names=[name], performer_role=None)
                   for i, name in enumerate(("influenza A", "influenza B", "SARS-CoV-2"))]
        call_quote = "Telephone review: The patient reports improving symptoms."
        call = fact("completed-call", "note", "communication", "A telephone review took place.",
                    evidence_quotes=[call_quote])
        owners, docs = self.rows([report], [*reviews, call], content=quote + "\n" + call_quote)
        docs["note"].update(documentType="Physician result review and telephone note", author_role="physician")
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["clinical_review"]["subject_fact_ids"], ["panel-0", "panel-1", "panel-2"])
        self.assertEqual(row["clinical_review"]["evidence_fact_ids"], ["review-0", "review-1", "review-2"])
        self.assertIsNone(row["clinical_review"]["responsible_role"], "记录作者不自动成为实际执行者")
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(row["result_contact"]["state"], "recorded")
        self.assertEqual(row["result_contact"]["evidence_fact_ids"], ["completed-call"])
        self.assertEqual(row["result_contact"]["object_evidence_fact_ids"], ["review-0", "review-1", "review-2"])

    def test_combined_panel_fact_keeps_review_of_each_explicit_result(self):
        report = self.report("panel", "Respiratory virus", values=[
            ("Influenza A RNA PCR", "Influenza A RNA detected."),
            ("Influenza B RNA PCR", "Influenza B RNA not detected."),
            ("SARS-CoV-2 RNA PCR", "SARS-CoV-2 RNA not detected.")])
        quote = "Result review: The laboratory PCR detected influenza A RNA; influenza B and SARS-CoV-2 RNA were not detected."
        for names in (["influenza A RNA", "influenza B", "SARS-CoV-2 RNA"], []):
            with self.subTest(named_objects=names):
                combined = self.event_fact("combined", "review", "laboratory PCR", quote,
                                           kind="result", names=names, performer_role=None)
                combined.update(activity_name="Influenza A PCR", activity_type="test", status="final")
                combined["text"] = "Laboratory PCR detected influenza A RNA; influenza B and SARS-CoV-2 RNA were not detected."
                owners, docs = self.rows([report], [combined], content=quote)
                row = next(r for r in associate_reports(owners, docs) if r["source_keys"] == ["panel"])
                self.assertEqual(row["clinical_review"]["state"], "recorded")
                self.assertEqual(row["clinical_review"]["subject_fact_ids"], ["panel-0", "panel-1", "panel-2"])
                self.assertEqual(row["patient_discussion"]["state"], "not_recorded")

    def test_combined_panel_fact_cannot_hide_an_opposite_named_result(self):
        report = self.report("panel", "Respiratory virus", values=[
            ("Influenza A RNA PCR", "Influenza A RNA detected."),
            ("Influenza B RNA PCR", "Influenza B RNA not detected.")])
        quote = "Result review: Influenza A RNA was not detected; influenza B RNA was not detected."
        combined = self.event_fact("combined", "review", "laboratory PCR", quote,
                                   kind="result", names=["influenza A RNA", "influenza B RNA"])
        combined.update(activity_name="Influenza A PCR", activity_type="test", status="final")
        owners, docs = self.rows([report], [combined])
        row = next(r for r in associate_reports(owners, docs) if r["source_keys"] == ["panel"])
        self.assertEqual(row["clinical_review"]["state"], "not_recorded")

    def test_actual_during_telephone_review_fact_is_retained_but_planned_is_not_completed(self):
        report = self.report("panel", "Respiratory virus", values=[
            ("Influenza A RNA PCR", "Influenza A RNA detected."),
            ("Influenza B RNA PCR", "Influenza B RNA not detected.")])
        review_quote = "Result review: The laboratory PCR detected influenza A RNA; influenza B RNA was not detected."
        review = self.event_fact("review", "review", "laboratory PCR", review_quote, kind="result",
                                 names=["influenza A RNA", "influenza B RNA"], performer_role=None)
        review.update(activity_name="Influenza A PCR", activity_type="test", status="final")
        phone_quote = "Telephone review: The patient reports that the fever is easing and that she can drink normally."
        for status, expected in (("reported", "recorded"), ("planned", "not_recorded")):
            with self.subTest(phone_fact_status=status):
                phone = fact("phone", "note", "communication",
                             "During telephone review, the patient reported that her fever was easing.",
                             evidence_quotes=[phone_quote], report_events=[], report_events_verified=True, status=status)
                owners, docs = self.rows([report], [review, phone], content=review_quote + "\n" + phone_quote)
                docs["note"]["documentType"] = "Physician result review and telephone note"
                row = next(r for r in associate_reports(owners, docs) if r["source_keys"] == ["panel"])
                self.assertEqual(row["clinical_review"]["state"], "recorded")
                self.assertEqual(row["result_contact"]["state"], expected)
                self.assertEqual(row["patient_discussion"]["state"], "not_recorded")

    def test_distinct_completed_call_and_message_remain_separate_contacts(self):
        report = self.report("mri", "MRI")
        first = self.event_fact("phone", "contact", "MRI", "The MRI results call with the patient took place.",
                                names=["MRI"], recipient="patient")
        second = self.event_fact("message", "contact", "MRI", "A message about the MRI report was sent to the patient.",
                                 names=["MRI"], recipient="patient")
        second["occurred_at"] = "2026-02-04T12:42:00+02:00"
        owners, docs = self.rows([report], [first, second])
        row = associate_reports(owners, docs)[0]
        self.assertEqual([(c["contact_mode"], c["recipient"]) for c in row["result_contacts"]],
                         [("phone", "patient"), ("message", "patient")])
        self.assertEqual(row["result_contact"]["contact_mode"], "message")
        self.assertIn("results call took place", row["review_summary_text"])
        self.assertIn("message about these results was sent to you", row["review_summary_text"])
        self.assertNotEqual(row["result_contacts"][0]["evidence_fact_ids"], row["result_contacts"][1]["evidence_fact_ids"])
        first["report_events"][0]["recipient"] = "caregiver"
        owners, docs = self.rows([report], [first, second])
        row = associate_reports(owners, docs)[0]
        self.assertIn("Your caregiver was contacted by phone", row["review_summary_text"])
        self.assertIn("sent to you", row["review_summary_text"])
        self.assertEqual({c["recipient"] for c in row["result_contacts"]}, {"patient", "caregiver"})

    def test_separate_review_sentences_do_not_get_one_combined_scope(self):
        report = self.report("panel", "Respiratory virus", values=[
            ("Influenza A PCR", "Influenza A detected."), ("Influenza B PCR", "Influenza B not detected.")])
        facts = [self.event_fact("a", "review", "influenza A", "The nurse reviewed influenza A.", names=["influenza A"]),
                 self.event_fact("b", "review", "influenza B", "The doctor reviewed influenza B.", names=["influenza B"], performer_role="physician")]
        owners, docs = self.rows([report], facts)
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "not_recorded")
        self.assertEqual(len(row["partial_reviews"]), 2)

    def test_independent_education_phone_cannot_borrow_report_review_object(self):
        report = self.report("panel", "Respiratory virus")
        quote = "Result review: The clinician reviewed the respiratory virus report."
        review = self.event_fact("review", "review", "respiratory virus", quote, names=["respiratory virus"])
        for phone_quote, heading in (("Insulin education: The nurse explained the insulin pump.", "Physician result review and telephone note"),
                                     ("Telephone review: The patient asked about insulin education.", "Physician progress note")):
            with self.subTest(quote=phone_quote):
                call = fact("education", "note", "communication", "A telephone review took place.", evidence_quotes=[phone_quote])
                owners, docs = self.rows([report], [review, call], content=quote + "\n" + phone_quote)
                docs["note"]["documentType"] = heading
                row = associate_reports(owners, docs)[0]
                self.assertEqual(row["clinical_review"]["state"], "recorded")
                self.assertEqual(row["result_contact"]["state"], "not_recorded")

    def test_different_episode_phone_cannot_borrow_review_from_mixed_source(self):
        report = self.report("panel", "Respiratory virus")
        quote = "Result review: The clinician reviewed the respiratory virus report."
        review = self.event_fact("review", "review", "respiratory virus", quote, names=["respiratory virus"])
        call_quote = "Telephone review: The patient reports improving symptoms."
        call = fact("other-call", "note", "communication", "A telephone review took place.",
                    evidence_quotes=[call_quote], episode_id="other-episode")
        owners, docs = self.rows([report], [review, call], content=quote + "\n" + call_quote)
        docs["note"]["documentType"] = "Physician result review and telephone note"
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["result_contact"]["state"], "not_recorded")

    def test_internal_clinician_contact_does_not_ask_the_patient_to_wait(self):
        for status in ("planned", "completed"):
            with self.subTest(status=status):
                quote = "The physician will call the radiologist about the MRI report."
                call = self.event_fact("internal", "contact", "MRI", quote, names=["MRI"],
                                       recipient="clinician", status=status)
                owners, docs = self.rows([self.report("mri", "MRI")], [call])
                row = associate_reports(owners, docs)[0]
                self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
                self.assertEqual(row["result_contact"]["state"], "not_recorded")
                self.assertTrue(row["report_events"], "保留医护内部事实，但不能变成患者电话")

    def test_explicit_other_subject_cannot_borrow_local_result_and_source_reference(self):
        quote = "The blood glucose report was discussed with the patient."
        named = self.event_fact("other", "discussion", "blood glucose report", quote, names=["blood glucose"])
        recap = fact("recap", "note", "result", "No bone infection was found.",
                     name="MRI", activity_type="test", status="reported")
        owners, docs = self.rows([self.report("mri", "MRI", values=[("MRI", "No bone infection was found.")])],
                                 [recap, named], content="No bone infection was found. " + quote)
        docs["note"]["links"] = [{"relation": "about-report", "recordKey": "mri", "revisionId": "r1"}]
        row = associate_reports(owners, docs)[0]
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(row["clinical_review"]["state"], "not_recorded")


class ResultMeaningComparisonTests(unittest.TestCase):
    """检测值比较只承担可核验的有限句式，不是假装通用医学推理。"""

    def compare(self, first, second, name="Influenza A RNA PCR"):
        return _result_comparison({"activity_name": name, "text": first}, {"activity_name": name, "text": second})

    def test_report_dates_identifiers_and_sample_method_words_are_not_result_values(self):
        for recap in (
            "The final PCR report dated 4 February 2026 records Influenza A RNA detected.",
            "Record doc-flu-004 revision original: Influenza A RNA was detected in the sample.",
            "Influenza A RNA was detected by PCR.",
            "Influenza A RNA was detected in the nasopharyngeal sample by PCR.",
        ):
            with self.subTest(recap=recap):
                self.assertEqual(self.compare(recap, "Influenza A RNA detected."), "same")

    def test_polarity_belongs_to_the_named_object_not_the_next_panel_item(self):
        self.assertEqual(self.compare("Influenza A RNA detected; Influenza B RNA not detected.",
                                      "Influenza A RNA detected."), "same")
        self.assertEqual(self.compare("Influenza A RNA not detected; Influenza B RNA detected.",
                                      "Influenza A RNA detected."), "conflict")
        self.assertEqual(self.compare("No Influenza A RNA was detected in the sample.",
                                      "Influenza A RNA was detected by PCR."), "conflict")

    def test_quantities_compare_only_the_same_object_and_units(self):
        self.assertEqual(self.compare("Report 2026-004: Blood glucose was 6.0 mmol/L.",
                                      "Blood glucose: 6 mmol/L.", "Blood glucose"), "same")
        self.assertEqual(self.compare("Blood glucose: 8 mmol/L in blood.",
                                      "Blood glucose: 6 mmol/L.", "Blood glucose"), "conflict")
        self.assertEqual(self.compare("Blood glucose: 108 mg/dL.",
                                      "Blood glucose: 6 mmol/L.", "Blood glucose"), "unknown")
        self.assertEqual(self.compare("HbA1c: 52 mmol/mol.", "HbA1c: 53 mmol/mol.", "HbA1c"), "conflict")

    def test_uncertain_or_repeated_old_new_values_remain_unknown(self):
        for text in ("Influenza A RNA may be detected.", "Influenza A RNA cannot be excluded.",
                     "Possible Influenza A RNA detected.",
                     "Influenza A RNA previously detected; Influenza A RNA now not detected.",
                     "Influenza A RNA and another virus were not detected."):
            with self.subTest(text=text):
                self.assertEqual(self.compare(text, "Influenza A RNA detected."), "unknown")


if __name__ == "__main__":
    unittest.main()
