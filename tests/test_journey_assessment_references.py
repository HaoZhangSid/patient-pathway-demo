"""医生更改当前判断时，旧联系保留历史身份，不能重新成为当前确诊。"""
from copy import deepcopy
import unittest

from pathway_generator.presentation import (
    _journey_assessment_references, _journey_cards, _patient_status_label,
    _result_cards, _recent_completed,
)
from pathway_generator.report_association import _kind


EARLIER = "2026-02-04T12:25:00+02:00"
LATER = "2026-02-04T13:00:00+02:00"


def fixture():
    original = {
        "fact_id": "original-diagnosis", "fact_type": "diagnosis", "status": "confirmed",
        "activity_type": "diagnosis", "activity_name": "Influenza A confirmed",
        "text": "Influenza A is confirmed for this episode.",
        "source_key": "doctor-call", "source_identity": ["clinic", "patient", "doctor-call"],
        "source_revision": "r1", "episode_id": "respiratory-episode",
        "author_role": "General practitioner", "clinical_time": EARLIER, "authored_at": EARLIER,
        "details": [{"name": "documentType", "value": "Result review and telephone note"}],
    }
    withdrawn = {
        "fact_id": "withdrawal", "fact_type": "diagnosis", "status": "refuted", "is_negated": True,
        "activity_type": "diagnosis", "activity_name": "Influenza A diagnostic review",
        "text": "The physician withdraws the earlier confirmed influenza A judgment for the current assessment.",
        "source_key": "diagnosis-review", "source_identity": ["clinic", "patient", "diagnosis-review"],
        "source_revision": "r1", "episode_id": None,
        "author_role": "General practitioner", "clinical_time": LATER, "authored_at": LATER,
        "source_links": [{"recordKey": "doctor-call", "relation": "updates-current-diagnosis"}],
    }
    current = {**deepcopy(withdrawn), "fact_id": "current-assessment", "status": "confirmed", "is_negated": False,
        "activity_name": "Acute respiratory illness assessment",
        "text": "The current assessment is acute respiratory illness; its cause is not yet confirmed."}
    historical = {**deepcopy(current), "fact_id": "historical-assessment", "is_historical": True,
        "activity_name": "Historical influenza A judgment",
        "text": "The original dated judgment of confirmed influenza A remains part of the history."}
    result = {**deepcopy(current), "fact_id": "result-recap", "fact_type": "result", "activity_type": "test",
        "activity_name": "Influenza A RNA PCR", "status": "final", "is_negated": True,
        "text": "Influenza A was not detected."}
    for fact in [original, withdrawn, current, historical, result]:
        fact["evidence_quotes"] = [fact["text"]]

    def activity(key, facts, state="confirmed", kind="diagnosis"):
        return {"id": key, "track_id": "respiratory", "title": facts[-1]["activity_name"],
                "activity_type": kind, "phase": "treatment", "status": state,
                "clinical_time": facts[-1]["clinical_time"], "facts": facts,
                "source_keys": sorted({f["source_key"] for f in facts})}

    diagnosis = activity("diagnosis", [original, withdrawn], "refuted")
    activities = [diagnosis, activity("current", [current]), activity("history", [historical]),
                  activity("recap", [result], "final", "test")]
    documents = {
        "doctor-call": {"source_identity": original["source_identity"], "source_revision": "r1",
                        "documentType": "Result review and telephone note", "content": original["text"]},
        "diagnosis-review": {"source_identity": withdrawn["source_identity"], "source_revision": "r1",
            "recordType": "ClinicalDiagnosisReview", "clinical_time": LATER,
            "author_role": "General practitioner", "links": deepcopy(withdrawn["source_links"]),
            "content": "\n".join(f["text"] for f in [withdrawn, current, historical, result])},
    }
    track = {"id": "respiratory", "title": "Respiratory care", "status": "active",
             "current_stage": "treatment", "activities": activities}
    view = {"tracks": [track], "source_documents": documents, "as_of": LATER, "next_actions": []}
    return view, diagnosis, original, withdrawn


class JourneyAssessmentReferencesTests(unittest.TestCase):
    def test_original_call_keeps_facts_but_clearly_says_doctor_later_withdrew_judgment(self):
        view, diagnosis, original, withdrawn = fixture()
        before = deepcopy(view)
        cards = _journey_cards(view["tracks"][0], view)
        old = next(c for c in cards if c["title"] == "Doctor's results call")
        self.assertEqual(old["status_label"], "Earlier assessment")
        highlight = next(row for row in old["highlights"] if original["fact_id"] in row["fact_ids"])
        self.assertEqual(highlight["status_label"], "Earlier assessment — later withdrawn")
        self.assertIn("later withdrew", highlight["text"])
        self.assertNotIn(withdrawn["fact_id"], old["fact_ids"])
        self.assertEqual(old["related_records"][0]["fact_ids"], [withdrawn["fact_id"]])
        self.assertEqual(view, before)
        self.assertEqual(_journey_cards(view["tracks"][0], view), cards)

    def test_current_unknown_cause_and_historical_confirmation_have_different_labels(self):
        view, _, _, _ = fixture()
        current, history = view["tracks"][0]["activities"][1:3]
        self.assertEqual(_patient_status_label(current), "Clinician's assessment")
        self.assertEqual(current["facts"][0]["status"], "confirmed")
        self.assertEqual(_patient_status_label(history), "Earlier clinician assessment")
        self.assertEqual(history["facts"][0]["status"], "confirmed")
        # 普通的明确疾病诊断仍可显示为确诊，不统一降级所有诊断。
        confirmed = {**deepcopy(current), "facts": [{**current["facts"][0], "activity_name": "Asthma"}]}
        self.assertEqual(_patient_status_label(confirmed), "Confirmed diagnosis")

    def test_source_identity_keeps_doctor_update_above_repeated_result_or_history(self):
        view, _, _, _ = fixture()
        cards = _journey_cards(view["tracks"][0], view)
        update = next(c for c in cards if c["title"] == "Doctor's updated assessment")
        highlights = update["highlights"]
        self.assertEqual(highlights[0]["fact_ids"], ["withdrawal"])
        self.assertEqual(highlights[1]["fact_ids"], ["current-assessment"])
        self.assertFalse(any(row["status_label"] == "Confirmed diagnosis" for row in highlights))
        self.assertFalse(any(c["title"] == "Test results received" for c in cards))

    def test_negative_report_alone_cannot_withdraw_an_assessment(self):
        view, diagnosis, original, withdrawn = fixture()
        diagnosis["facts"].remove(withdrawn)
        # 即使旧缓存聚合状态为refuted，也必须有真正的医生更新事实。
        self.assertEqual(_journey_assessment_references(diagnosis, [original], view), {})

    def test_relationship_requires_current_verified_doctor_source_and_unique_assessment(self):
        variants = ("patient", "episode", "old-version", "new-version", "nurse", "metadata-nurse",
                    "no-link", "wrong-link", "link-version", "wrong-quote", "old-quote", "future",
                    "old-update", "multiple", "retracted", "historical", "not-refuted", "no-identity")
        for variant in variants:
            with self.subTest(variant=variant):
                view, activity, prior, current = fixture()
                source = view["source_documents"]["diagnosis-review"]
                if variant == "patient":
                    current["source_identity"][1] = "someone-else"
                elif variant == "episode":
                    current["episode_id"] = "another-episode"
                elif variant == "old-version":
                    view["source_documents"]["doctor-call"]["source_revision"] = "r2"
                elif variant == "new-version":
                    source["source_revision"] = "r2"
                elif variant == "nurse":
                    current["author_role"] = "Nurse"
                elif variant == "metadata-nurse":
                    source["author_role"] = "Nurse"
                elif variant == "no-link":
                    source["links"] = []  # 旧fact.source_links不能覆盖当前来源。
                elif variant == "wrong-link":
                    source["links"][0]["recordKey"] = "other-diagnosis"
                elif variant == "link-version":
                    source["links"][0]["revisionId"] = "r2"
                elif variant == "wrong-quote":
                    source["content"] = "No withdrawal recorded here."
                elif variant == "old-quote":
                    view["source_documents"]["doctor-call"]["content"] = "Other content."
                elif variant == "future":
                    view["as_of"] = EARLIER
                elif variant == "old-update":
                    current["authored_at"] = EARLIER
                elif variant == "multiple":
                    activity["facts"].append({**deepcopy(current), "fact_id": "second-withdrawal"})
                elif variant == "retracted":
                    source["operation"] = "retract"
                elif variant == "historical":
                    current["is_historical"] = True
                elif variant == "not-refuted":
                    current["status"] = "suspected"
                else:
                    current["source_identity"] = []
                    source["source_identity"] = []
                self.assertEqual(_journey_assessment_references(activity, [prior], view), {})

    def test_another_diagnosis_is_not_overwritten_by_this_withdrawal(self):
        view, activity, original, _ = fixture()
        other = {**deepcopy(original), "fact_id": "separate-asthma", "source_key": "asthma-note"}
        view["source_documents"]["asthma-note"] = {**view["source_documents"]["doctor-call"],
            "source_identity": other["source_identity"]}
        references = _journey_assessment_references(activity, [original, other], view)
        self.assertEqual(set(references), {original["fact_id"]})

    def test_source_type_names_are_classified_before_final_result_fallback(self):
        view, _, _, _ = fixture()
        result = view["tracks"][0]["activities"][-1]
        pairs = [(result, result["facts"][0])]
        for source_type in ["ClinicalDiagnosisReview", "MedicationReview", "DischargeSummary", "PhysicianTelephoneNote"]:
            with self.subTest(source_type=source_type):
                self.assertEqual(_kind({"recordType": source_type}, pairs)[0], "clinical_recap")
        self.assertEqual(_kind({"recordType": "RadiologyReport"}, pairs)[0], "formal_report")
        results = _result_cards([result], source_documents=view["source_documents"])
        self.assertEqual(results[0]["source_kind"], "clinical_recap")
        self.assertFalse(any(row.get("patient_title") == "Test report received"
                             for row in _recent_completed([result], results)))


if __name__ == "__main__":
    unittest.main()
