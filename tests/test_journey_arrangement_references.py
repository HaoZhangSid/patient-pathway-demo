"""消息保留当时记录，但不能把后来已取消或替代的预约继续显示为有效。"""
from copy import deepcopy
import unittest

from pathway_generator.models import Detail
from pathway_generator.presentation import add_care_steps, _journey_arrangement_references
from test_historical_appointment_coverage import publication, reading, scenario, cards
from test_recorded_appointment_identity import SNAPSHOT, START, END


def prepare(status="cancelled", operation="cancel", start=START, end=END):
    initial, facts, changed, corrected = scenario()
    # 两份来源均为复述同一预约的旧消息，不是新的实际电话。
    for owner, value in zip(initial[1:], facts[1:]):
        owner.sourcePayload["documentType"] = "Secure patient portal message"
        value.details = [Detail(name="documentType", value="Secure patient portal message",
                                evidence_quote="Secure patient portal message")]
    before, _, _ = publication(initial, [reading(owner, [value]) for owner, value in zip(initial, facts)], revision=1)
    changed.operation = operation
    changed.sourcePayload.update(status=status, scheduledStart=start, scheduledEnd=end)
    corrected = corrected.model_copy(update={"status": status, "scheduled_start": start, "scheduled_end": end})
    after, _, _ = publication([*initial, changed], [reading(owner, [value]) for owner, value in
        zip(initial[1:], facts[1:])] + [reading(changed, [corrected])], previous=before)
    return add_care_steps(after, SNAPSHOT), facts, corrected


def message_highlights(view):
    return [highlight for track in view["tracks"] for card in track.get("journey", [])
            if card["title"] == "Message from your care team" for highlight in card["highlights"]]


class JourneyArrangementReferenceTests(unittest.TestCase):
    def test_cancelled_booking_does_not_make_old_message_a_current_booked_call(self):
        view, old, current = prepare()
        original_facts = {value["fact_id"]: deepcopy(value) for activity in cards(view) for value in activity["facts"]}
        highlights = message_highlights(view)
        self.assertEqual(len(highlights), 2)
        self.assertTrue(all(row["status_label"] == "Earlier arrangement — now cancelled" for row in highlights))
        self.assertTrue(all("has since been cancelled" in row["text"] for row in highlights))
        self.assertFalse(any("Booked" == row["status_label"] or "remains unchanged" in row["text"] for row in highlights))
        self.assertTrue(all(row["kind"] == "appointment" for row in highlights))
        self.assertEqual({value["fact_id"] for activity in cards(view) for value in activity["facts"]},
                         {value.fact_id for value in [*old[1:], current]})
        add_care_steps(view, SNAPSHOT)
        self.assertEqual(original_facts,
                         {value["fact_id"]: value for activity in cards(view) for value in activity["facts"]})
        self.assertEqual(highlights, message_highlights(view))

    def test_same_identity_correction_move_and_completion_have_current_context(self):
        variants = [
            ("booked", "correct", "2026-02-10T09:30:00+02:00", None, "details corrected", "later corrected"),
            ("booked", "reschedule", "2026-02-11T10:00:00+02:00", None, "replaced", "later moved"),
            ("completed", "amend", START, END, "now completed", "recorded as completed"),
        ]
        for state, operation, start, end, label, notice in variants:
            with self.subTest(state=state, operation=operation):
                view, _, _ = prepare(state, operation, start, end)
                root = next(activity for activity in cards(view) if any(value.get("explicit_id") for value in activity["facts"]))
                old = [value for value in root["facts"] if value.get("source_key", "").startswith("notice-")]
                references = _journey_arrangement_references(root, old, view)
                self.assertEqual(len(references), 2)
                self.assertTrue(all(label in row["status_label"] and notice in row["notice"] for row in references.values()))

    def test_only_the_old_appointment_fragment_gets_historical_context(self):
        view, _, _ = prepare()
        root = next(activity for activity in cards(view) if activity["status"] == "cancelled")
        old = next(value for value in root["facts"] if value["source_key"] == "notice-0")
        instruction = {**deepcopy(old), "fact_id": "ongoing-rest", "fact_type": "instruction",
                       "status": "active", "text": "Continue to rest and drink fluids."}
        references = _journey_arrangement_references(root, [old, instruction], view)
        self.assertEqual(set(references), {old["fact_id"]})

    def test_formal_booking_without_episode_uses_already_confirmed_single_episode(self):
        view, _, _ = prepare()
        root = next(activity for activity in cards(view) if activity["status"] == "cancelled")
        old = next(value for value in root["facts"] if value["source_key"] == "notice-0")
        next(value for value in root["facts"] if value.get("explicit_id"))["episode_id"] = None
        references = _journey_arrangement_references(root, [old], view)
        self.assertEqual(references[old["fact_id"]]["state"], "cancelled")

    def test_other_identity_or_unverified_formal_source_cannot_end_message_booking(self):
        view, _, _ = prepare()
        root = next(activity for activity in cards(view) if activity["status"] == "cancelled")
        old = next(value for value in root["facts"] if value["source_key"] == "notice-0")
        formal = next(value for value in root["facts"] if value.get("explicit_id"))
        for variant in ("patient", "episode", "id", "version", "unverified", "ambiguous", "future-message"):
            with self.subTest(variant=variant):
                context, activity, prior = deepcopy(view), deepcopy(root), deepcopy(old)
                if variant == "patient":
                    prior["source_identity"][1] = "another-patient"
                elif variant == "episode":
                    prior["episode_id"] = "another-episode"
                elif variant == "id":
                    prior["explicit_id"] = "another-booking"
                elif variant == "version":
                    context["source_documents"][formal["source_key"]]["source_revision"] = "unverified-version"
                elif variant == "unverified":
                    context["source_documents"].pop(formal["source_key"])
                elif variant == "ambiguous":
                    activity["facts"].append({**deepcopy(formal), "fact_id": "second-formal"})
                else:
                    prior["authored_at"] = "2026-02-04T14:00:00+02:00"
                self.assertEqual(_journey_arrangement_references(activity, [prior], context), {})


if __name__ == "__main__":
    unittest.main()
