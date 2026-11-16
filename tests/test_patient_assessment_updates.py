"""明确医生撤回判断时，变化说明不能只剩一条泛化告知。"""
from copy import deepcopy
import unittest

from pathway_generator.presentation import _patient_updates
from test_journey_assessment_references import fixture, LATER


def review_fixture():
    view, diagnosis, original, withdrawn = fixture()
    informed = {**deepcopy(withdrawn), "fact_id": "informed", "fact_type": "communication",
        "activity_type": "communication", "activity_name": "Information shared with you",
        "status": "completed", "is_negated": False, "text": "The patient has been informed."}
    informed["evidence_quotes"] = [informed["text"]]
    view["tracks"][0]["activities"].append({
        "id": "informed", "title": "Information shared with you", "activity_type": "communication",
        "track_id": "respiratory", "phase": "assessment", "status": "completed",
        "clinical_time": LATER, "source_keys": ["diagnosis-review"], "facts": [informed],
    })
    view["source_documents"]["diagnosis-review"]["content"] += "\n" + informed["text"]
    view["summary"] = {"current_diagnoses": [{"activity_id": "current", "status": "confirmed",
        "text": "Acute respiratory illness; cause not yet confirmed", "source_keys": ["diagnosis-review"]}]}
    view["last_update"] = {"source_keys": ["diagnosis-review"],
        "documents": [{"key": "diagnosis-review", "operation": "create"}],
        "change_details": [{"id": "diagnosis", "type": "updated",
            "previous": {"status": "confirmed", "facts": [original]}, "current": deepcopy(diagnosis)}]}
    return view, diagnosis, withdrawn


def updates(view):
    activities = {activity["id"]: activity for track in view["tracks"] for activity in track["activities"]}
    return _patient_updates(view, activities)


class PatientAssessmentUpdateTests(unittest.TestCase):
    def test_exact_doctor_withdrawal_and_current_unknown_cause_precede_informed_event(self):
        view, _, _ = review_fixture()
        before = deepcopy(view)
        result = updates(view)
        self.assertEqual(len(result), 1)
        change = result[0]
        self.assertEqual(change["kind"], "updated")
        self.assertEqual(change["patient_title"], "Your doctor's assessment changed")
        text = change["patient_text"]
        self.assertLess(text.index("withdraws"), text.index("cause is not yet confirmed"))
        self.assertLess(text.index("cause is not yet confirmed"), text.index("You have been informed"))
        self.assertNotIn("ruled out", text.lower())
        self.assertNotIn("original dated judgment", text)
        self.assertEqual(change["activity_id"], "current")
        self.assertIn("withdrawal", change["fact_ids"])
        self.assertIn("current-assessment", change["fact_ids"])
        self.assertEqual(change["source_keys"], ["diagnosis-review"])
        self.assertEqual(view, before)

    def test_relationship_selection_is_not_specific_to_influenza_words(self):
        view, _, _ = review_fixture()
        for activity in view["tracks"][0]["activities"]:
            for fact in activity["facts"]:
                fact["text"] = fact["text"].replace("influenza A", "asthma").replace("Influenza A", "Asthma")
                fact["evidence_quotes"] = [fact["text"]]
        for document in view["source_documents"].values():
            document["content"] = document["content"].replace("influenza A", "asthma").replace("Influenza A", "Asthma")
        self.assertEqual(updates(view)[0]["patient_title"], "Your doctor's assessment changed")
        self.assertIn("asthma judgment", updates(view)[0]["patient_text"])

    def test_inexact_or_missing_doctor_relationship_cannot_become_a_withdrawal_update(self):
        for variant in ("no-link", "wrong-link", "link-version", "version", "patient", "nurse",
                        "metadata-nurse", "quote", "future", "historical", "episode", "multiple"):
            with self.subTest(variant=variant):
                view, diagnosis, withdrawn = review_fixture()
                document = view["source_documents"]["diagnosis-review"]
                if variant == "no-link":
                    document["links"] = []
                elif variant == "wrong-link":
                    document["links"][0]["recordKey"] = "another-diagnosis"
                elif variant == "link-version":
                    document["links"][0]["revisionId"] = "another-version"
                elif variant == "version":
                    withdrawn["source_revision"] = "another-version"
                elif variant == "patient":
                    withdrawn["source_identity"][1] = "another-patient"
                elif variant == "nurse":
                    withdrawn["author_role"] = "Registered nurse"
                elif variant == "metadata-nurse":
                    document["author_role"] = "Registered nurse"
                elif variant == "quote":
                    withdrawn["evidence_quotes"] = ["A statement absent from this source."]
                elif variant == "future":
                    withdrawn["authored_at"] = "2026-02-05T13:00:00+02:00"
                elif variant == "historical":
                    withdrawn["is_historical"] = True
                elif variant == "episode":
                    withdrawn["episode_id"] = "another-episode"
                elif variant == "multiple":
                    diagnosis["facts"].append({**deepcopy(withdrawn), "fact_id": "other-withdrawal"})
                change = updates(view)[0]
                self.assertEqual(change["patient_title"], "Information shared with you")
                self.assertEqual(change["patient_text"], "You have been informed.")

    def test_negative_result_without_doctor_withdrawal_keeps_ordinary_update_selection(self):
        view, diagnosis, withdrawn = review_fixture()
        diagnosis["facts"].remove(withdrawn)
        self.assertEqual(updates(view)[0]["patient_text"], "You have been informed.")

    def test_current_assessment_requires_the_same_verified_review_and_current_identity(self):
        for variant in ("not-current", "version", "quote", "future", "episode", "historical", "negated"):
            with self.subTest(variant=variant):
                view, _, _ = review_fixture()
                current = view["tracks"][0]["activities"][1]["facts"][0]
                if variant == "not-current":
                    view["summary"]["current_diagnoses"] = []
                elif variant == "version":
                    current["source_revision"] = "another-version"
                elif variant == "quote":
                    current["evidence_quotes"] = ["Not in the source."]
                elif variant == "future":
                    current["authored_at"] = "2026-02-05T13:00:00+02:00"
                elif variant == "episode":
                    current["episode_id"] = "another-episode"
                elif variant == "historical":
                    current["is_historical"] = True
                elif variant == "negated":
                    current["is_negated"] = True
                change = updates(view)[0]
                self.assertEqual(change["patient_title"], "Your doctor's assessment changed")
                self.assertNotIn("cause is not yet confirmed", change["patient_text"])
                self.assertEqual(change["activity_id"], "diagnosis")

    def test_an_old_withdrawal_does_not_reappear_when_a_different_source_arrives(self):
        view, _, _ = review_fixture()
        view["last_update"] = {"source_keys": ["another-source"], "documents": [{"key": "another-source", "operation": "create"}]}
        self.assertEqual(updates(view), [])


if __name__ == "__main__":
    unittest.main()
