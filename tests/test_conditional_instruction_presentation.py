"""条件说明的可读性与任务资格分开，使用内存完整投影检查时间边界。"""
from copy import deepcopy
import unittest

from pathway_generator.instruction_applicability import context_item, current_patient_item
from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.presentation import add_care_steps, _current_fact_lines
from pathway_generator.projection import build_pathway


SNAPSHOT = {
    "snapshot_id": "offline-conditional-instruction",
    "links": {"version": "offline", "catalogId": "offline", "sources": [], "entries": []},
    "explanations": {"catalogId": "patient-explanations", "version": "offline", "entries": [], "sources": []},
}
START = "2026-05-20T13:00:00+03:00"
END = "2026-05-22T23:59:00+03:00"
RECORDED = "2026-05-20T12:57:00+03:00"
MEDICINE = ("From 20 May 2026 at 13:00 until 22 May 2026 at 23:59, take Recorded medicine "
            "250 mg by mouth only if needed for pain, at least 6 hours apart, no more than "
            "3 doses in 24 hours. No dose is required without pain.")
CARE = ("From 20 May 2026 at 13:00 until 22 May 2026 at 23:59, use the recorded comfort "
        "measure only if discomfort occurs. It is not needed without discomfort.")


def projected_instruction(as_of, *, activity_type="medication", text=MEDICINE):
    source = SourceEnvelope(
        key="instructions", identity={"systemId": "offline", "sourcePatientId": "patient", "recordId": "note"},
        revisionId="r1", operation="create", organizationId="offline", unitId="clinic", authorRole="physician",
        authoredAt=RECORDED, clinicalTime=RECORDED,
        sourcePayload={"content": text, "conditionEpisodeId": "episode", "recordType": "ClinicalNote"})
    fact = BoundFact(
        fact_id="conditional-instruction", source_key=source.key, source_revision="r1",
        source_identity=("offline", "patient", "note"), organization_id="offline", author_role="physician",
        authored_at=RECORDED, clinical_time=RECORDED, received_at=RECORDED,
        fact_type="instruction", activity_type=activity_type, activity_name="Instructions only when needed",
        care_track="unfamiliar-care", phase="treatment", status="conditional", text=text,
        evidence_quotes=[text], patient_action=True, responsible_party="patient", episode_id="episode",
        instruction_scope={"kind": "time_window", "text": text, "condition": "Only if needed",
                           "starts_at": START, "ends_at": END, "evidence_quotes": [text]})
    view = build_pathway("patient", [fact], [source], as_of=as_of, version=1, knowledge_snapshot=SNAPSHOT)
    return add_care_steps(view, SNAPSHOT), fact.model_dump(mode="json")


class ConditionalInstructionPresentationTests(unittest.TestCase):
    def test_valid_conditional_instruction_remains_complete_without_becoming_a_required_task(self):
        for activity_type, text in (("medication", MEDICINE), ("care", CARE)):
            with self.subTest(activity_type=activity_type):
                view, original = projected_instruction("2026-05-20T13:01:00+03:00", activity_type=activity_type, text=text)
                summary = view["patient_summary"]
                item = next(item for item in summary["sections"]["conditional"]
                            if "conditional-instruction" in item["fact_ids"])
                self.assertEqual(item["instruction_lines"], [text])
                self.assertEqual(item["patient_text"], text)
                self.assertEqual(item["applicability"]["state"], "conditional")
                self.assertTrue(item["conditional"])
                self.assertEqual(summary["today"], [])
                self.assertIsNone(summary["primary_next_action"])
                self.assertEqual(summary["upcoming_instructions"], [])
                activity = next(activity for track in view["tracks"] for activity in track["activities"])
                self.assertEqual(activity["patient_display"]["fact_copy"]["conditional-instruction"], text)
                self.assertIsNone(current_patient_item(item, {activity["id"]: activity}))
                self.assertEqual(activity["facts"][0], original)

    def test_future_and_ended_windows_keep_their_separate_entrances(self):
        for when, collection, state in (
                ("2026-05-20T12:57:00+03:00", "upcoming_instructions", "upcoming"),
                ("2026-05-23T00:00:00+03:00", "ended_instructions", "ended")):
            with self.subTest(state=state):
                view, _ = projected_instruction(when)
                summary = view["patient_summary"]
                item = next(item for item in summary[collection] if "conditional-instruction" in item["fact_ids"])
                self.assertEqual(item["instruction_lines"], [MEDICINE])
                self.assertEqual(item["applicability"]["state"], state)
                self.assertEqual(summary["today"], [])
                self.assertEqual(summary["sections"]["conditional"], [])
                activity = next(activity for track in view["tracks"] for activity in track["activities"])
                self.assertEqual(_current_fact_lines(activity, activity["facts"][0]), [])

    def test_exact_start_and_end_still_preserve_the_recorded_condition(self):
        for when in (START, END):
            with self.subTest(as_of=when):
                view, _ = projected_instruction(when)
                summary = view["patient_summary"]
                item = next(item for item in summary["sections"]["conditional"]
                            if "conditional-instruction" in item["fact_ids"])
                self.assertEqual(item["instruction_lines"], [MEDICINE])
                self.assertEqual(item["applicability"]["state"], "conditional")
                self.assertEqual(summary["today"], [])

    def test_membership_rebuild_keeps_conditional_part_without_reviving_ended_part(self):
        view, _ = projected_instruction("2026-05-20T13:01:00+03:00")
        activity = next(activity for track in view["tracks"] for activity in track["activities"])
        fact = activity["facts"][0]
        original = deepcopy(fact)
        bundle = activity["temporal_instructions"][fact["fact_id"]]
        ended = {**bundle["items"][0], "state": "ended", "display_text": "An earlier instruction has ended."}
        bundle["items"].append(ended)
        item = {"activity_id": activity["id"], "fact_ids": [fact["fact_id"]]}

        rebuilt = context_item(item, {activity["id"]: activity})

        self.assertEqual(rebuilt["instruction_lines"], [MEDICINE])
        self.assertEqual(_current_fact_lines(activity, fact), [MEDICINE])
        self.assertNotIn(ended["display_text"], rebuilt["patient_text"])
        self.assertEqual(fact, original)

    def test_conditional_card_does_not_borrow_another_fact_from_the_same_activity(self):
        view, original = projected_instruction("2026-05-20T13:01:00+03:00", activity_type="care", text=CARE)
        activity = next(activity for track in view["tracks"] for activity in track["activities"])
        preparation = "Bring identification and your medicine list to reception."
        other = {**deepcopy(original), "fact_id": "separate-preparation", "activity_type": "care",
                 "activity_name": "Earlier visit preparation", "status": "active", "text": preparation,
                 "evidence_quotes": [preparation], "instruction_scope": {
                     "kind": "unknown", "text": preparation, "evidence_quotes": [preparation]}}
        activity["facts"].append(other)
        view["source_documents"]["instructions"]["content"] += "\n" + preparation
        before = deepcopy(activity["facts"])

        add_care_steps(view, SNAPSHOT)

        item = next(row for row in view["patient_summary"]["sections"]["conditional"]
                    if "conditional-instruction" in row["fact_ids"])
        self.assertEqual(item["fact_ids"], ["conditional-instruction"])
        self.assertEqual(item["instruction_lines"], [CARE])
        self.assertEqual(item["patient_text"], CARE)
        self.assertNotIn(preparation, str(item))
        self.assertEqual(activity["facts"], before)


if __name__ == "__main__":
    unittest.main()
