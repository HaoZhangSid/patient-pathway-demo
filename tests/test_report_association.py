"""Evidence boundaries for the report association contract.

These pure-object fixtures exercise record identity and communication evidence.
They do not establish clinical validity or patient usability.
"""
from copy import deepcopy
import unittest

from pathway_generator.report_association import associate_reports, retained_report_versions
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


if __name__ == "__main__":
    unittest.main()
