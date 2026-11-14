"""Integration checks for an unfamiliar care problem, without a disease page.

The extractor here is deliberately a test double. These tests establish that
generic facts survive the real grouping/review/presentation workflow; they do
not establish the quality of a live model's clinical understanding.
"""
from copy import deepcopy
from pathlib import Path
import unittest

from pathway_generator.config import Settings
from pathway_generator.models import Extraction, Fact, IngestRequest, SourceEnvelope
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


def all_activities(view):
    return [a for t in view.get("tracks", []) for a in t.get("activities", [])]


def all_facts(view):
    return [f for a in all_activities(view) for f in a.get("facts", [])]


def clinical_signature(view):
    return {
        "facts": sorted((f["source_key"], f["source_revision"], f["fact_type"],
                         f["activity_name"], f["status"], f["text"],
                         f.get("scheduled_start"), f.get("scheduled_end"))
                        for f in all_facts(view)),
        "tracks": sorted((t["id"], t["status"], t["current_stage"]) for t in view["tracks"]),
        "actions": sorted((a["text"], a.get("scheduled_start"), a.get("scheduled_end"), a["status"])
                          for a in view["next_actions"]),
    }


def envelope(key, record_id, text, day, *, revision="r1", predecessor=None,
             operation="create", episode="hearing-episode-1", links=None):
    return SourceEnvelope(
        key=key, identity={"systemId": "test-clinic", "sourcePatientId": "local-01", "recordId": record_id},
        revisionId=revision, predecessorRevisionId=predecessor, operation=operation,
        organizationId="test-clinic", unitId="audiology", authorRole="audiologist",
        authoredAt=f"2026-03-{day:02d}T10:00:00+02:00", clinicalTime=f"2026-03-{day:02d}T09:30:00+02:00",
        sourcePayload={"documentType": "Audiology note", "conditionEpisodeId": episode, "content": text},
        links=links or [],
    )


def fact(text, *, name, kind, activity="test", status="planned", title=None,
         patient_text=None, **kwargs):
    return Fact(
        fact_type=kind, activity_type=activity, activity_name=name,
        care_track="hearing-assessment", care_track_title="Hearing assessment",
        concept_keys=["pure_tone_audiometry"], phase="investigation", status=status,
        text=text, evidence_quotes=[text], patient_title=title,
        patient_text=patient_text, **kwargs,
    )


class HearingExtractor:
    def __init__(self, outputs):
        self.outputs = outputs
        self.used = {}

    async def extract(self, source, patient_id=None):
        result = Extraction(document_kind="Audiology note", title="Recorded hearing care",
                            facts=deepcopy(self.outputs[source.key]))
        # Keep the observed answer used by the actual generator, rather than
        # counting a separately reconstructed answer as output coverage.
        self.used[source.key] = result.model_dump(mode="json")
        return result, {"mode": "test_double", "cache_hit": False}

    async def close(self):
        return None


def hearing_fixture():
    initial_text = "The clinician suspects a middle-ear problem. A pure-tone audiometry test was requested."
    result_text = "Pure-tone audiometry was completed. The report records reduced hearing; the cause remains uncertain."
    booking_text = "A hearing review is booked for 20 March 2026 at 11:00 at Example Clinic, reception B."
    correction_text = "Pure-tone audiometry was completed. The corrected report records normal hearing; the cause of the reported symptoms remains uncertain."
    reschedule_text = "The hearing review was moved to 23 March 2026 at 13:00 at Example Clinic, reception B."
    records = [
        envelope("hearing-initial", "CONTACT-01", initial_text, 11),
        envelope("hearing-report", "REPORT-01", result_text, 12),
        envelope("hearing-booking", "BOOKING-01", booking_text, 13),
        envelope("hearing-report-corrected", "REPORT-01", correction_text, 14,
                 revision="r2", predecessor="r1", operation="correct"),
        envelope("hearing-booking-moved", "BOOKING-01", reschedule_text, 15,
                 revision="r2", predecessor="r1", operation="reschedule"),
    ]
    outputs = {
        "hearing-initial": [
            fact("The clinician suspects a middle-ear problem.", name="Possible middle-ear problem",
                 kind="diagnosis", activity="diagnosis", status="suspected",
                 title="Possible cause of your hearing problem"),
            fact("A pure-tone audiometry test was requested.", name="Pure-tone audiometry",
                 kind="order", status="ordered", title="Your hearing test", explicit_id="TEST-01"),
        ],
        "hearing-report": [
            fact(result_text, name="Pure-tone audiometry", kind="result", status="final",
                 title="Your hearing test report", patient_text="Your hearing test is complete. The report records reduced hearing; the cause is still uncertain.",
                 explicit_id="TEST-01"),
        ],
        "hearing-booking": [
            fact(booking_text, name="Hearing review", kind="appointment", activity="contact", status="booked",
                 title="Your hearing review", scheduled_start="2026-03-20T11:00:00+02:00",
                 explicit_id="BOOKING-01", patient_action=True),
        ],
        "hearing-report-corrected": [
            fact(correction_text, name="Pure-tone audiometry", kind="result", status="final",
                 title="Your corrected hearing report", patient_text="Your hearing test is complete. The corrected report records normal hearing; the cause of your symptoms is still uncertain.",
                 explicit_id="TEST-01"),
        ],
        "hearing-booking-moved": [
            fact(reschedule_text, name="Hearing review", kind="appointment", activity="contact", status="booked",
                 title="Your hearing review", scheduled_start="2026-03-23T13:00:00+02:00",
                 explicit_id="BOOKING-01", patient_action=True),
        ],
    }
    return records, outputs


def request(records, day, delivery, *, mode="incremental"):
    return IngestRequest(
        patient_id="generic-acceptance-patient", delivery_id=delivery,
        received_at=f"2026-03-{day:02d}T10:15:00+02:00", records=records,
        patient_bindings=[{"systemId": "test-clinic", "sourcePatientId": "local-01", "patientId": "generic-acceptance-patient"}],
        mode=mode,
    )


class GenericGenerationAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.records, self.outputs = hearing_fixture()
        self.extractor = HearingExtractor(self.outputs)
        self.store = Store(":memory:")
        settings = Settings("https://example.invalid/v1", "", "gpt-6.1-sol", Path(":memory:"))
        self.service = GeneratorService(settings, self.store, self.extractor)

    async def asyncTearDown(self):
        await self.service.close()

    async def deliver(self, index, *, review=False):
        return await self.service.ingest(request([self.records[index]], 11 + index, f"hearing-{index}"), review=review)

    def assert_output_contains_observed_facts(self, view):
        current_sources = self.store.current_sources("generic-acceptance-patient")
        actual = all_facts(view)
        for source in current_sources:
            expected = self.extractor.used[source.key]["facts"]
            projected = [f for f in actual if f["source_key"] == source.key]
            self.assertEqual(len(projected), len(expected), source.key)
            for expected_fact in expected:
                self.assertTrue(any(f["text"] == expected_fact["text"]
                                    and f["fact_type"] == expected_fact["fact_type"]
                                    and f["status"] == expected_fact["status"]
                                    and f["evidence_quotes"] == expected_fact["evidence_quotes"]
                                    for f in projected), (source.key, expected_fact["text"]))

    async def test_unfamiliar_track_and_patient_wording_reach_existing_patient_cards(self):
        await self.deliver(0)
        result = await self.deliver(1)
        view = result["pathway"]
        self.assertEqual([t["id"] for t in view["tracks"]], ["hearing-assessment"])
        self.assertEqual(view["tracks"][0]["title"], "Hearing assessment")
        self.assert_output_contains_observed_facts(view)
        report = next(a for a in all_activities(view) if any(f["source_key"] == "hearing-report" for f in a["facts"]))
        self.assertIn("hearing", report["patient_display"]["patient_title"].lower())
        self.assertIn("uncertain", report["patient_display"]["patient_text"])
        self.assertEqual(report["patient_display"]["patient_text"], self.outputs["hearing-report"][0].patient_text)
        self.assertFalse(any(a.get("explanation_ids") or a.get("patient_display", {}).get("explanation_ids") for a in all_activities(view)),
                         "Unknown hearing concepts must not acquire unrelated flu/MRI/diabetes knowledge")

    async def test_correction_and_reschedule_wait_for_batch_confirmation(self):
        for index in range(3):
            result = await self.deliver(index, review=True)
            self.store.decide_proposal("generic-acceptance-patient", result["proposal"]["proposal_id"], "approved")
        before = self.store.published_view("generic-acceptance-patient")
        untouched = next(a for a in all_activities(before) if "hearing-booking" in a["source_keys"])
        corrected = await self.deliver(3, review=True)
        self.assertEqual(self.store.published_view("generic-acceptance-patient"), before)
        proposed = corrected["pathway"]
        self.assert_output_contains_observed_facts(proposed)
        self.assertNotIn("hearing-report", {f["source_key"] for f in all_facts(proposed)})
        self.assertEqual(next(a for a in all_activities(proposed) if a["id"] == untouched["id"]), untouched)
        self.store.decide_proposal("generic-acceptance-patient", corrected["proposal"]["proposal_id"], "approved")
        after_correction = self.store.published_view("generic-acceptance-patient")
        moved = await self.deliver(4, review=True)
        self.assertEqual(self.store.published_view("generic-acceptance-patient"), after_correction)
        self.store.decide_proposal("generic-acceptance-patient", moved["proposal"]["proposal_id"], "approved")
        final = self.store.published_view("generic-acceptance-patient")
        self.assert_output_contains_observed_facts(final)
        starts = {a["scheduled_start"] for a in final["next_actions"]}
        self.assertIn("2026-03-23T13:00:00+02:00", starts)
        self.assertNotIn("2026-03-20T11:00:00+02:00", starts)
        self.assertEqual(len(self.store.published_history("generic-acceptance-patient")), 5)
        self.assertIn("hearing-report", {s["key"] for s in self.store.source_history("generic-acceptance-patient")})

    async def test_sequential_and_full_history_have_same_clinical_end_state(self):
        for index in range(len(self.records)):
            sequential = (await self.deliver(index))["pathway"]
        separate = GeneratorService(self.service.settings, Store(":memory:"), HearingExtractor(self.outputs))
        try:
            imported = (await separate.ingest(request(self.records, 15, "all-history", mode="historical_import")))["pathway"]
            self.assertEqual(clinical_signature(imported), clinical_signature(sequential))
        finally:
            await separate.close()

    async def test_source_record_updates_reach_patient_notices_in_the_same_delivery(self):
        for index in range(3):
            await self.deliver(index)
        corrected = (await self.deliver(3))["pathway"]
        notices = corrected["patient_summary"]["updates"]
        self.assertTrue(notices, "The delivered correction must be visible before saving the view")
        self.assertTrue(any(notice["kind"] == "corrected"
                            and "hearing-report-corrected" in notice["source_keys"] for notice in notices))
        moved = (await self.deliver(4))["pathway"]
        notices = moved["patient_summary"]["updates"]
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["kind"], "rescheduled")
        self.assertEqual(notices[0]["previous_start"], "2026-03-20T11:00:00+02:00")
        self.assertEqual(notices[0]["scheduled_start"], "2026-03-23T13:00:00+02:00")
        self.assertEqual(notices[0]["source_keys"], ["hearing-booking-moved"])

    async def test_recurrent_episodes_do_not_merge_identically_named_tests(self):
        text = "A pure-tone audiometry test was requested."
        originals = []
        for index, episode in enumerate(("hearing-episode-1", "hearing-episode-2")):
            source = envelope(f"hearing-repeat-{index}", f"REPEAT-{index}", text, 11, episode=episode)
            originals.append(source)
            self.extractor.outputs[source.key] = [fact(text, name="Pure-tone audiometry", kind="order", status="ordered")]
        view = (await self.service.ingest(request(originals, 11, "episodes")))["pathway"]
        medical = [a for a in all_activities(view) if a["activity_type"] == "test"]
        self.assertEqual(len(medical), 2)
        self.assertTrue(all(len(a["source_keys"]) == 1 for a in medical))
        self.assertEqual(len(all_facts(view)), 2)


if __name__ == "__main__":
    unittest.main()
