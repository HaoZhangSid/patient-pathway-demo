"""Fixed knowledge reaches optional care-partner displays without changing facts."""
from copy import deepcopy
import unittest

from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.presentation import add_care_steps
from pathway_generator.projection import build_pathway

from knowledge_samples import sample_snapshot

SNAPSHOT = sample_snapshot()


WHEN = "2026-03-12T10:00:00+02:00"


def wound_care_view():
    text = "Keep the wound dressing dry. The nurse will change it at the recorded visit."
    source = SourceEnvelope(key="wound-record", identity={"systemId": "test-source",
        "sourcePatientId": "local-1", "recordId": "CARE-1"}, revisionId="r1", operation="create",
        organizationId="test-source", unitId="clinic", authorRole="nurse", authoredAt=WHEN,
        clinicalTime=WHEN, sourcePayload={"content": text})
    fact = BoundFact(fact_id="wound-fact", source_key=source.key,
        source_revision=source.revisionId, source_identity=source.identity.token(),
        organization_id=source.organizationId, author_role=source.authorRole,
        authored_at=WHEN, clinical_time=WHEN, received_at=WHEN,
        care_track="recorded-care", care_track_title="Recorded care",
        activity_name="Wound dressing care", activity_type="care",
        concept_keys=["wound_dressing"], fact_type="instruction", phase="recovery",
        status="active", patient_action=True, responsible_party="patient", text=text,
        evidence_quotes=[text])
    return build_pathway("knowledge-test-patient", [fact], [source], as_of=WHEN, version=1,
                         knowledge_snapshot=SNAPSHOT)


class AudienceKnowledgePresentationTests(unittest.TestCase):
    def test_audience_content_reaches_activity_steps_journey_and_current_tasks(self):
        original = wound_care_view()
        before = deepcopy(original)
        view = add_care_steps(original, SNAPSHOT)
        track = next(t for t in view["tracks"] if t["id"] == "recorded-care")
        activity = track["activities"][0]
        summary = view["patient_summary"]
        items = [activity, activity["patient_display"], track["steps"][0], track["journey"][0],
                 *track["journey"][0]["highlights"], *summary["today"], summary["home"],
                 summary["home"]["action"]]
        self.assertTrue(summary["today"], "The existing source-backed patient instruction must remain visible")
        for item in items:
            with self.subTest(item=item.get("id") or item.get("activity_id")):
                selected = item["explanation_ids_by_audience"]
                self.assertEqual(set(selected), {"patient", "caregiver", "professional"})
                self.assertEqual(item["explanation_ids"], selected["patient"])
                self.assertNotIn("sample-caregiver-wound-dressing", item["explanation_ids"])
                self.assertIn("sample-caregiver-wound-dressing", selected["caregiver"])
                self.assertIn("sample-caregiver-wound-dressing", selected["professional"])
        self.assertEqual(activity["facts"], before["tracks"][0]["activities"][0]["facts"])
        self.assertEqual(view["next_actions"], before["next_actions"])
        self.assertEqual(summary["today"][0]["responsibility_label"], "You")

    def test_rebuilding_replaces_old_audience_routing_without_touching_facts(self):
        view = add_care_steps(wound_care_view(), SNAPSHOT)
        activity = view["tracks"][0]["activities"][0]
        facts = deepcopy(activity["facts"])
        activity["explanation_ids_by_audience"] = {"patient": ["retired"], "caregiver": ["invented"]}
        activity["patient_display"]["explanation_ids_by_audience"] = {"caregiver": ["invented"]}
        add_care_steps(view, SNAPSHOT)
        self.assertNotIn("invented", str(activity["explanation_ids_by_audience"]))
        self.assertIn("professional", activity["patient_display"]["explanation_ids_by_audience"])
        self.assertEqual(activity["facts"], facts)


if __name__ == "__main__":
    unittest.main()
