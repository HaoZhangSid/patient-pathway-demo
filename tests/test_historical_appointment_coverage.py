"""更正预约的身份证据可保存和恢复，但不能扩充当前医疗事实。"""
from copy import deepcopy
from hashlib import sha256
import json
import unittest

from pathway_generator.models import SourceEnvelope
from pathway_generator.projection import build_pathway
from pathway_generator.publication_reads import VerifiedPublicationReads, published_identity_evidence
from pathway_generator.source_coverage import (
    assert_reviewable_coverage, fact_digest, manifest_digest, publication_ref,
    recover_published_coverage, select_source_coverage, source_ref,
)
from test_recorded_appointment_identity import fixture, fact, source, SNAPSHOT


def records(envelopes):
    return [dict(row.model_dump(mode="json"), received_at=row.authoredAt) for row in envelopes]


def reading(owner, facts=(), outcome="facts"):
    return {"source_ref": source_ref(owner), "outcome": outcome, "facts": list(facts),
            "fact_ids": [value.fact_id for value in facts],
            "appointment_fact_ids": [value.fact_id for value in facts if value.fact_type == "appointment"],
            "fact_digests": {value.fact_id: fact_digest(value) for value in facts}}


def publication(envelopes, readings, *, previous=None, revision=2):
    rows = records(envelopes)
    baseline = recover_published_coverage(previous, rows)
    processing = {"patient_id": "patient", "attempt_id": "attempt-" + str(revision),
                  "source_revision": revision, "baseline_publication": baseline.publication_ref,
                  "target_refs": [value["source_ref"] for value in readings]}
    selection = select_source_coverage(source_rows=rows, read_results=readings, baseline=baseline,
                                      processing=processing, source_revision=revision)
    view = build_pathway("patient", selection.facts, [], coverage=selection,
                         as_of=selection.clinical_as_of, version=revision, previous=previous,
                         knowledge_snapshot=SNAPSHOT)
    view["source_state"] = {"manifest": selection.manifest,
        "historical_appointment_facts": [value.model_dump(mode="json")
                                         for value in selection.historical_appointment_facts]}
    durable = dict(processing, status="reviewable", manifest_digest=manifest_digest(selection.manifest),
                   read_results=[{key: value for key, value in result.items() if key != "facts"}
                                 for result in readings])
    return view, selection, durable


def scenario():
    initial, facts = fixture(2)
    original = initial[0]
    changed = original.model_copy(deep=True, update={"key": "corrected", "revisionId": "r2",
        "operation": "correct", "predecessorRevisionId": original.revisionId,
        "authoredAt": "2026-02-04T13:10:00+02:00"})
    changed.sourcePayload.update(scheduledStart="2026-02-10T09:30:00+02:00", scheduledEnd=None)
    corrected = fact(changed, explicit_id="followup-1",
                     scheduled_start=changed.sourcePayload["scheduledStart"], scheduled_end=None)
    return initial, facts, changed, corrected


def cards(view):
    return [activity for track in view["tracks"] for activity in track["activities"]]


class HistoricalAppointmentCoverageTests(unittest.TestCase):
    def gate(self, view, durable, envelopes, previous=None):
        assert_reviewable_coverage(view, current_publication_ref=publication_ref(previous) if previous else None,
            current_source_revision=view["version"], saved_processing=durable,
            source_rows=records(envelopes), baseline_view=previous)

    def test_incremental_and_whole_import_share_one_current_booking(self):
        initial, facts, changed, corrected = scenario()
        initial_reads = [reading(owner, [value]) for owner, value in zip(initial, facts)]
        before, _, before_durable = publication(initial, initial_reads, revision=1)
        self.gate(before, before_durable, initial)
        envelopes = [*initial, changed]
        current_reads = [*initial_reads[1:], reading(changed, [corrected])]
        incremental, _, durable = publication(envelopes, current_reads, previous=before)
        imported, _, imported_durable = publication(envelopes, [*initial_reads, reading(changed, [corrected])])
        self.gate(incremental, durable, envelopes, before)
        self.gate(imported, imported_durable, envelopes)
        expected_facts = {value.fact_id for value in [*facts[1:], corrected]}
        for view in (incremental, imported):
            self.assertEqual(len(cards(view)), 1)
            self.assertEqual(cards(view)[0]["planned_start"], "2026-02-10T09:30:00+02:00")
            self.assertIsNone(cards(view)[0]["planned_end"])
            self.assertEqual({value["fact_id"] for value in cards(view)[0]["facts"]}, expected_facts)
            self.assertNotIn(initial[0].key, view["source_documents"])
            self.assertEqual([value["fact_id"] for value in view["source_state"]["historical_appointment_facts"]],
                             [facts[0].fact_id])

    def test_saved_recovery_and_next_unrelated_update_keep_identity(self):
        initial, facts, changed, corrected = scenario()
        envelopes = [*initial, changed]
        reads = [reading(owner, [value]) for owner, value in zip(initial, facts)]
        imported, _, durable = publication(envelopes, [*reads, reading(changed, [corrected])])
        self.gate(imported, durable, envelopes)
        coverage, history = VerifiedPublicationReads().read(deepcopy(imported), records(envelopes))
        self.assertTrue(coverage.complete, coverage.issues)
        self.assertEqual([value.fact_id for value in coverage.historical_appointment_facts], [facts[0].fact_id])
        rebuilt = build_pathway("patient", coverage.facts, [], coverage=coverage,
            as_of=imported["as_of"], version=imported["version"], knowledge_snapshot=SNAPSHOT,
            historical_evidence=history)
        self.assertEqual(len(cards(rebuilt)), 1)
        compact = published_identity_evidence({"view": imported}, coverage)
        self.assertIn(initial[0].key, {row["key"] for row in compact["appointment_sources"]})
        note = source("later-note", "The patient requested a copy of the care summary.",
                      authoredAt="2026-02-04T14:00:00+02:00")
        note_fact = fact(note, fact_type="communication", activity_name="Care summary requested",
                         status="completed", scheduled_start=None, scheduled_end=None, patient_action=False)
        after, _, after_durable = publication([*envelopes, note],
            [*reads[1:], reading(changed, [corrected]), reading(note, [note_fact])], previous=imported, revision=3)
        self.gate(after, after_durable, [*envelopes, note], imported)
        self.assertEqual(len([row for row in cards(after) if any(value["fact_type"] == "appointment"
                                                                for value in row["facts"])]), 1)
        self.assertEqual(after["source_state"]["historical_appointment_facts"],
                         imported["source_state"]["historical_appointment_facts"])

    def test_legacy_current_and_historical_facts_keep_exact_appointment_evidence(self):
        initial, facts, changed, corrected = scenario()
        envelopes = [*initial, changed]
        reads = [reading(owner, [value]) for owner, value in zip(initial, facts)]
        saved, _, _ = publication(envelopes, [*reads, reading(changed, [corrected])])
        current = [raw for track in saved["tracks"] for activity in track["activities"]
                   for raw in activity["facts"]]
        historical = saved["source_state"]["historical_appointment_facts"]
        legacy_digests = {}
        for raw in [*current, *historical]:
            raw.pop("patient_use")
            raw.pop("judgment_review", None)
            # 独立复原升级前写入的JSON指纹，不用待测函数生成旧证据。
            clinical = {key: value for key, value in raw.items() if key not in {
                "patient_title", "patient_text", "responsible_party", "responsibility_text"}}
            legacy_digests[raw["fact_id"]] = sha256(json.dumps(clinical, ensure_ascii=False,
                sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
        for entry in saved["source_state"]["manifest"]["entries"]:
            for fact_id in entry["fact_digests"]:
                entry["fact_digests"][fact_id] = legacy_digests[fact_id]

        coverage = recover_published_coverage(saved, records(envelopes),
            publication_ref=publication_ref(saved, "legacy-approved", saved["version"]))
        self.assertTrue(coverage.complete, coverage.issues)
        self.assertEqual([value.fact_id for value in coverage.historical_appointment_facts],
                         [facts[0].fact_id])
        self.assertIsNone(coverage.historical_appointment_facts[0].patient_use)
        self.assertNotIn(initial[0].key, {row["key"] for row in coverage.current_sources})
        self.assertIn(initial[0].key, {row["key"] for row in coverage.historical_sources})
        rebuilt = build_pathway("patient", coverage.facts, [], coverage=coverage,
            as_of=saved["as_of"], version=saved["version"], knowledge_snapshot=SNAPSHOT)
        self.assertEqual(len(cards(rebuilt)), 1)
        self.assertEqual(cards(rebuilt)[0]["planned_start"], changed.sourcePayload["scheduledStart"])
        self.assertNotIn(initial[0].key, rebuilt["source_documents"])

        changed_use = deepcopy(saved)
        changed_use["source_state"]["historical_appointment_facts"][0]["patient_use"] = "action"
        rejected = recover_published_coverage(changed_use, records(envelopes))
        self.assertFalse(rejected.complete)
        self.assertIn("coverage_historical_appointment_unverified",
                      {issue["code"] for issue in rejected.issues})

    def test_failed_or_unread_original_does_not_supply_old_window(self):
        initial, facts, changed, corrected = scenario()
        for outcome in ("failed", "unread"):
            with self.subTest(outcome=outcome):
                reads = [reading(owner, [value]) for owner, value in zip(initial[1:], facts[1:])]
                if outcome == "failed":
                    reads.append(reading(initial[0], outcome="failed"))
                view, selection, _ = publication([*initial, changed], [*reads, reading(changed, [corrected])])
                self.assertEqual(selection.historical_appointment_facts, [])
                self.assertEqual(len(cards(view)), 3)

    def test_branches_cannot_add_historical_identity_evidence(self):
        initial, facts, changed, corrected = scenario()
        branch = changed.model_copy(deep=True, update={"key": "conflict", "revisionId": "other-r2"})
        rows = records([*initial, changed, branch])
        reads = [reading(owner, [value]) for owner, value in zip(initial, facts)]
        reads += [reading(changed, [corrected]), reading(branch, [fact(branch, explicit_id="followup-1",
                    scheduled_start=branch.sourcePayload["scheduledStart"], scheduled_end=None)])]
        selection = select_source_coverage(source_rows=rows, read_results=reads,
            baseline=recover_published_coverage(None, rows), processing={"patient_id": "patient",
                "attempt_id": "fork", "baseline_publication": None}, source_revision=2)
        self.assertEqual(selection.historical_appointment_facts, [])

    def test_confirmed_identity_survives_failed_or_different_later_reading(self):
        initial, facts, changed, corrected = scenario()
        reads = [reading(owner, [value]) for owner, value in zip(initial, facts)]
        before, _, _ = publication(initial, reads, revision=1)
        envelopes = [*initial, changed]
        imported, _, _ = publication(envelopes, [*reads, reading(changed, [corrected])])
        for baseline in (before, imported):
            for outcome in ("failed", "different"):
                with self.subTest(baseline=baseline["version"], outcome=outcome):
                    old_read = (reading(initial[0], outcome="failed") if outcome == "failed" else
                        reading(initial[0], [facts[0].model_copy(update={"fact_id": "different-extraction",
                                                                       "patient_title": "Approved description"})]))
                    after, _, durable = publication(envelopes,
                        [old_read, *reads[1:], reading(changed, [corrected])], previous=baseline,
                        revision=baseline["version"] + 1)
                    # 已有更正的基线没有新患者变化，另加一条新消息使其进入发布门槛。
                    if baseline is imported:
                        note = source("new-note", "Patient requested appointment directions.",
                                      authoredAt="2026-02-04T14:00:00+02:00")
                        note_fact = fact(note, fact_type="communication", activity_name="Directions requested",
                                         status="completed", scheduled_start=None, scheduled_end=None,
                                         patient_action=False)
                        after, _, durable = publication([*envelopes, note],
                            [old_read, *reads[1:], reading(changed, [corrected]), reading(note, [note_fact])],
                            previous=baseline, revision=baseline["version"] + 1)
                        self.gate(after, durable, [*envelopes, note], baseline)
                    else:
                        self.gate(after, durable, envelopes, baseline)
                    self.assertEqual([value["fact_id"] for value in after["source_state"]["historical_appointment_facts"]],
                                     [facts[0].fact_id])
                    self.assertEqual(len([row for row in cards(after)
                        if any(value["fact_type"] == "appointment" for value in row["facts"])]), 1)

    def test_proposal_cannot_omit_expand_or_rewrite_identity_evidence(self):
        initial, facts, changed, corrected = scenario()
        envelopes = [*initial, changed]
        reads = [reading(owner, [value]) for owner, value in zip(initial, facts)]
        imported, _, durable = publication(envelopes, [*reads, reading(changed, [corrected])])
        for variant in ("omit", "rewrite", "digest", "unread", "future", "wrong-kind", "not-list"):
            with self.subTest(variant=variant):
                wrong, saved = deepcopy(imported), deepcopy(durable)
                history = wrong["source_state"]["historical_appointment_facts"]
                if variant == "omit":
                    history.clear()
                elif variant == "not-list":
                    wrong["source_state"]["historical_appointment_facts"] = {"facts": history}
                elif variant == "rewrite":
                    history[0]["scheduled_end"] = "2026-02-10T15:00:00+02:00"
                elif variant == "future":
                    history[0]["received_at"] = "2027-01-01T10:00:00+02:00"
                elif variant == "wrong-kind":
                    history[0]["fact_type"] = "communication"
                else:
                    entry = next(row for row in wrong["source_state"]["manifest"]["entries"]
                                 if row["source_ref"]["source_key"] == initial[0].key)
                    if variant == "digest":
                        entry["fact_digests"][facts[0].fact_id] = "forged"
                    else:
                        saved["read_results"][0].update(outcome="failed", fact_ids=[],
                            appointment_fact_ids=[], fact_digests={})
                saved["manifest_digest"] = manifest_digest(wrong["source_state"]["manifest"])
                with self.assertRaises(ValueError):
                    self.gate(wrong, saved, envelopes)


if __name__ == "__main__":
    unittest.main()
