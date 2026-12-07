"""读取失败、精确版本与发布覆盖的专项反例；不代替患者网页验收。"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from pathway_generator.config import Settings
from pathway_generator.extraction import Extractor, prepare_extraction, validate_extraction
from pathway_generator.models import BoundFact, Extraction, Fact, SourceEnvelope
from pathway_generator.projection import build_pathway
from pathway_generator.source_coverage import (
    assert_reviewable_coverage, fact_digest, manifest_digest, publication_ref, recover_published_coverage,
    resolve_published_sources, select_source_coverage, source_ref,
)


def row(key="a", *, record="a", revision="r1", predecessor=None, operation="create", day=1, content=None):
    stamp = f"2026-02-{day:02d}T10:00:00+02:00"
    return dict(SourceEnvelope(key=key, identity={"systemId": "hospital", "sourcePatientId": "p", "recordId": record},
        revisionId=revision, predecessorRevisionId=predecessor, operation=operation,
        organizationId="hospital", unitId="ward", authorRole="nurse", authoredAt=stamp,
        clinicalTime=stamp, sourcePayload={"content": content or f"Evidence for {key}."}, links=[]).model_dump(mode="json"),
        received_at=stamp)


def fact(source, *, fact_id=None, text=None):
    return BoundFact(fact_id=fact_id or "fact-" + source["key"], source_key=source["key"],
        source_revision=source["revisionId"], source_identity=tuple(source["identity"].values()),
        organization_id=source["organizationId"], author_role=source["authorRole"],
        authored_at=source["authoredAt"], clinical_time=source["clinicalTime"], received_at=source["received_at"],
        fact_type="communication", activity_type="contact", activity_name="Recorded contact", care_track="general",
        phase="other", status="completed", text=text or source["sourcePayload"]["content"],
        evidence_quotes=[source["sourcePayload"]["content"]])


def view(sources, facts, version=1):
    return {"patient_id": "patient", "version": version,
        "as_of": max((source["received_at"] for source in sources), default="2026-02-01T10:00:00+02:00"),
        "tracks": [{"id": "general", "activities": [{"id": "activity", "facts": [value.model_dump(mode="json") for value in facts]}]}],
        "source_documents": {source["key"]: {"key": source["key"], "source_identity": list(source["identity"].values()),
            "source_revision": source["revisionId"], "content": source["sourcePayload"]["content"], "links": source["links"]} for source in sources},
        "source_state": {"current_keys": [source["key"] for source in sources]}}


def reading(source, outcome="facts", facts=None, **kwargs):
    value = {"source_ref": source_ref(source), "outcome": outcome,
             "facts": [fact(source)] if facts is None and outcome == "facts" else facts or []}
    value.update(kwargs)
    return value


def choose(sources, readings, baseline=None, targets=None, attempt="attempt", revision=2):
    baseline = baseline or recover_published_coverage(None, sources)
    return select_source_coverage(source_rows=sources, read_results=readings, baseline=baseline,
        processing={"patient_id": "patient", "attempt_id": attempt, "baseline_publication": baseline.publication_ref,
                    "target_refs": [source_ref(source) for source in (targets if targets is not None else sources)]},
        source_revision=revision)


def empty_declaration(source):
    return {"reason_code": "administrative_only", "explanation": "This is a filing receipt only.",
            "evidence_quotes": [source["sourcePayload"]["content"]]}


class FactDigestSchemaCompatibilityTests(unittest.TestCase):
    @staticmethod
    def legacy_snapshot():
        source = row()
        value = fact(source)
        selected = choose([source], [reading(source, facts=[value])])
        saved = view([source], [value], version=2)
        raw = saved["tracks"][0]["activities"][0]["facts"][0]
        raw.pop("patient_use")
        raw.pop("judgment_review")  # 升级前的已存JSON同样没有第二模型复核记录
        # 按升级前的已存JSON独立计算，避免用待测函数制造自证夹具。
        clinical = {key: item for key, item in raw.items() if key not in {
            "patient_title", "patient_text", "responsible_party", "responsibility_text"}}
        digest = sha256(json.dumps(clinical, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
        saved["source_state"]["manifest"] = selected.manifest
        saved["source_state"]["manifest"]["entries"][0]["fact_digests"] = {value.fact_id: digest}
        return source, saved, raw, digest

    def test_unspecified_use_keeps_legacy_digest_through_model_round_trips(self):
        _, _, raw, digest = self.legacy_snapshot()
        self.assertEqual(fact_digest(raw), digest)
        parsed = BoundFact.model_validate(raw)
        for value in (parsed, parsed.model_dump(mode="json"),
                      BoundFact.model_validate(parsed.model_dump(mode="json"))):
            self.assertEqual(fact_digest(value), digest)
        explicit = dict(raw, patient_use=None)
        self.assertEqual(fact_digest(explicit), digest)

    def test_nonempty_use_and_existing_clinical_fields_still_change_the_digest(self):
        source, saved, raw, digest = self.legacy_snapshot()
        uses = ("action", "waiting", "detail", "source_only")
        digests = {fact_digest(dict(raw, patient_use=use)) for use in uses}
        self.assertEqual(len(digests | {digest}), len(uses) + 1)
        for field, value in [*(('patient_use', use) for use in uses),
            ("text", "Another clinical statement."), ("is_negated", True),
            ("patient_action", True), ("status", "planned"),
            ("evidence_quotes", ["Unsupported wording."]), ("source_revision", "another")]:
            with self.subTest(field=field, value=value):
                changed = deepcopy(saved)
                changed["tracks"][0]["activities"][0]["facts"][0][field] = value
                self.assertNotEqual(fact_digest(changed["tracks"][0]["activities"][0]["facts"][0]), digest)
                coverage = recover_published_coverage(changed, [source],
                    publication_ref=publication_ref(changed))
                self.assertFalse(coverage.complete)

    def test_old_manifest_recovers_and_retains_exact_baseline_for_new_publication(self):
        source, saved, raw, _ = self.legacy_snapshot()
        reference = publication_ref(saved, "original-approved", 2)
        baseline = recover_published_coverage(saved, [source], publication_ref=reference)
        self.assertTrue(baseline.complete, baseline.issues)
        self.assertEqual(baseline.facts[0].text, raw["text"])
        self.assertIsNone(baseline.facts[0].patient_use)
        later = row("later", record="later", day=2)
        selected = choose([source, later], [reading(later)], baseline, [later], revision=3)
        proposed = view([source, later], selected.facts, version=3)
        proposed["source_state"]["manifest"] = selected.manifest
        processing = {"attempt_id": "attempt", "source_revision": 3,
            "baseline_publication": reference, "status": "reviewable",
            "manifest_digest": manifest_digest(selected.manifest), "target_refs": [source_ref(later)],
            "read_results": [{"source_ref": source_ref(later), "outcome": "facts",
                "fact_ids": [fact(later).fact_id],
                "fact_digests": {fact(later).fact_id: fact_digest(fact(later))}}]}
        assert_reviewable_coverage(proposed, current_publication_ref=reference,
            current_source_revision=3, saved_processing=processing,
            source_rows=[source, later], baseline_view=saved)
        changed = deepcopy(proposed)
        original = next(value for value in changed["tracks"][0]["activities"][0]["facts"]
                        if value["source_key"] == source["key"])
        original["patient_use"] = "action"
        with self.assertRaises(ValueError):
            assert_reviewable_coverage(changed, current_publication_ref=reference,
                current_source_revision=3, saved_processing=processing,
                source_rows=[source, later], baseline_view=saved)


class SourceCoverageTests(unittest.TestCase):
    def project(self, selected, sources, previous=None):
        envelopes = [SourceEnvelope.model_validate({key: value for key, value in source.items()
                                                   if key in SourceEnvelope.model_fields}) for source in sources]
        return build_pathway("patient", selected.facts, envelopes, coverage=selected,
            as_of=selected.clinical_as_of, version=2, previous=previous,
            knowledge_snapshot={"snapshot_id": "offline", "links": {"catalogId": "offline", "sources": [], "entries": []}})

    def test_first_failure_has_no_reviewable_empty_update_or_clinical_clock(self):
        source = row()
        selected = choose([source], [reading(source, "failed")])
        self.assertEqual(selected.disposition, "failed")
        self.assertIsNone(selected.clinical_as_of)
        self.assertEqual(selected.current_sources, [])
        self.assertEqual(selected.failed_target_refs, [source_ref(source)])

    def test_failed_new_version_retains_exact_published_old_without_new_body_or_links(self):
        old = row()
        new = row("a-new", revision="r2", predecessor="r1", operation="correct", day=2,
                  content="New unread content with a different callback.")
        new["links"] = [{"relation": "completes", "recordKey": "unrelated"}]
        baseline = recover_published_coverage(view([old], [fact(old)]), [old, new])
        selected = choose([old, new], [reading(new, "failed")], baseline, [new])
        self.assertEqual(selected.disposition, "failed")
        self.assertEqual(selected.facts, baseline.facts)
        self.assertEqual(selected.current_sources, [old])
        self.assertEqual(selected.clinical_as_of, old["received_at"])
        self.assertNotIn("sourcePayload", selected.lineage[1])
        self.assertNotIn("links", selected.lineage[1])
        old_entry = next(entry for entry in selected.manifest["entries"] if entry["source_ref"] == source_ref(old))
        self.assertEqual(old_entry["selection"], "retained_previous")

    def test_partial_update_then_successful_retry_compares_against_publication_not_receipt(self):
        a, b = row(), row("b", record="b", day=2)
        partial = choose([a, b], [reading(a), reading(b, "failed")])
        self.assertEqual(partial.disposition, "reviewable")
        published = view([a], partial.facts, version=2)
        published["source_state"]["manifest"] = partial.manifest
        baseline = recover_published_coverage(published, [a, b])
        self.assertTrue(baseline.complete, baseline.issues)
        retried = choose([a, b], [reading(a), reading(b)], baseline, [b], revision=2)
        self.assertEqual(retried.disposition, "reviewable")
        self.assertIn(source_ref(b), retried.changed_source_refs)
        self.assertEqual({value.source_key for value in retried.facts}, {"a", "b"})

    def test_same_version_failure_keeps_facts_and_approved_wording(self):
        a = row()
        saved_fact = fact(a).model_copy(update={"patient_text": "An approved explanation."})
        baseline = recover_published_coverage(view([a], [saved_fact]), [a])
        selected = choose([a], [reading(a, "failed")], baseline)
        self.assertEqual(selected.facts, [saved_fact])
        self.assertEqual(selected.manifest["entries"][0]["attempt_outcome"], "failed")

    def test_independent_empty_success_does_not_advance_clinical_time_or_support_contacts(self):
        a, admin = row(), row("filing", record="filing", day=8, content="The record was filed.")
        baseline = recover_published_coverage(view([a], [fact(a)]), [a, admin])
        selected = choose([a, admin], [reading(admin, "no_relevant_facts", no_relevant_facts=empty_declaration(admin))],
                          baseline, [admin])
        self.assertEqual(selected.disposition, "no_patient_change")
        self.assertEqual(selected.clinical_as_of, a["received_at"])
        self.assertEqual(selected.current_sources, [a])
        self.assertTrue(selected.targets_complete)

    def test_accurate_empty_correction_is_reviewable_and_explicitly_removes_old_facts(self):
        old = row()
        admin = row("a-corrected", revision="r2", predecessor="r1", operation="correct", day=2,
                    content="This document is an administrative filing receipt only.")
        baseline = recover_published_coverage(view([old], [fact(old)]), [old, admin])
        selected = choose([old, admin], [reading(admin, "no_relevant_facts", no_relevant_facts=empty_declaration(admin))], baseline, [admin])
        self.assertEqual(selected.disposition, "reviewable")
        self.assertEqual(selected.facts, [])
        self.assertEqual(selected.clinical_as_of, admin["received_at"])
        self.assertIn(source_ref(old), selected.changed_source_refs)

    def test_explicit_retraction_survives_retry_and_cancel_is_not_whole_source_control(self):
        old = row()
        retract = row("withdrawn", revision="r2", predecessor="r1", operation="retract", day=2)
        baseline = recover_published_coverage(view([old], [fact(old)]), [old, retract])
        selected = choose([old, retract], [reading(retract, "control")], baseline, [retract])
        self.assertEqual(selected.facts, [])
        self.assertEqual(selected.withdrawn_refs, [source_ref(retract)])
        published = view([], [], version=2)
        published["as_of"] = selected.clinical_as_of
        published["source_state"]["manifest"] = selected.manifest
        restored = recover_published_coverage(published, [old, retract])
        retried = choose([old, retract], [reading(old)], restored, [old])
        self.assertEqual(retried.facts, [])
        cancel = row("cancel", revision="r2", predecessor="r1", operation="cancel", day=2)
        rejected = choose([old, cancel], [reading(cancel, "control")], baseline, [cancel])
        self.assertFalse(rejected.complete)
        self.assertEqual(rejected.facts, baseline.facts)

    def test_failed_retraction_reread_keeps_control_during_another_successful_update(self):
        old = row()
        retract = row("withdrawn", revision="r2", predecessor="r1", operation="retract", day=2)
        baseline = recover_published_coverage(view([old], [fact(old)]), [old, retract])
        selected = choose([old, retract], [reading(retract, "control")], baseline, [retract])
        published = view([], [], version=2)
        published["as_of"] = selected.clinical_as_of
        published["source_state"]["manifest"] = selected.manifest
        other = row("other", record="other", day=3)
        restored = recover_published_coverage(published, [old, retract, other])
        partial = choose([old, retract, other], [reading(retract, "failed"), reading(other)], restored,
                         [retract, other], revision=3)
        self.assertEqual(partial.disposition, "reviewable")
        self.assertEqual(partial.withdrawn_refs, [source_ref(retract)])
        self.assertNotIn("a", {value.source_key for value in partial.facts})

    def test_wrong_revision_or_metadata_blocks_rebuild_and_keeps_failure_visible(self):
        a = row()
        saved = view([a], [fact(a)])
        saved["source_documents"]["a"]["source_revision"] = "wrong"
        baseline = recover_published_coverage(saved, [a])
        self.assertFalse(baseline.complete)
        selected = choose([a], [reading(a)], baseline)
        self.assertEqual(selected.disposition, "failed")

    def test_received_keys_and_unrelated_metadata_never_authorize_original_or_callback(self):
        a, failed = row(), row("failed", record="failed", day=2)
        saved = view([a, failed], [fact(a)])
        saved["issues"] = [{"code": "extraction_failed", "source_key": "failed"}]
        self.assertEqual(resolve_published_sources(saved, [a, failed], purpose="current_support"), [a])
        self.assertEqual(resolve_published_sources(saved, [a, failed], purpose="historical_disclosure"), [a])

    def test_old_published_chain_only_adds_historical_disclosure_without_current_resurrection(self):
        old, current, future = row(), row("current", record="current", day=2), row("future", record="future", day=3)
        saved = view([current], [fact(current)], version=2)
        history = [{"view": view([old], [fact(old)], version=1), "revision": 1},
                   {"view": view([future], [fact(future)], version=3), "revision": 3}]
        self.assertEqual(resolve_published_sources(saved, [old, current, future], purpose="current_support", published_history=history), [current])
        disclosed = resolve_published_sources(saved, [old, current, future], purpose="historical_disclosure", published_history=history)
        self.assertEqual({value["key"] for value in disclosed}, {"a", "current"})

    def test_current_support_never_reads_historical_publications(self):
        class UnavailableHistory:
            def __iter__(self):
                raise AssertionError("Current care must not load historical publications")

        current = row()
        saved = view([current], [fact(current)])
        self.assertEqual(resolve_published_sources(saved, [current], purpose="current_support",
            publication_ref=publication_ref(saved), published_history=UnavailableHistory()), [current])

    def test_conflicting_source_copies_are_never_first_copy_wins(self):
        a = row()
        conflict = deepcopy(a)
        conflict["sourcePayload"]["content"] = "Use another callback."
        for originals in ([a, conflict], [conflict, a]):
            self.assertEqual(resolve_published_sources(view([a], [fact(a)]), originals, purpose="current_support"), [])

    def test_incorrect_overall_publication_reference_authorizes_nothing(self):
        a = row()
        saved = view([a], [fact(a)])
        invalid = publication_ref(saved)
        invalid["view_digest"] = "another published body"
        self.assertEqual(resolve_published_sources(saved, [a], purpose="current_support", publication_ref=invalid), [])
        self.assertEqual(resolve_published_sources(saved, [a], purpose="historical_disclosure", publication_ref=invalid), [])

    def test_rejected_delivery_targets_cannot_report_success(self):
        a = row()
        selected = select_source_coverage(source_rows=[], read_results=[], baseline=recover_published_coverage(None, []),
            processing={"attempt_id": "attempt", "baseline_publication": None, "target_refs": [],
                        "rejected_target_refs": [source_ref(a)]}, source_revision=1)
        self.assertEqual(selected.disposition, "failed")
        self.assertFalse(selected.targets_complete)
        self.assertEqual(selected.failed_target_refs, [source_ref(a)])

    def test_projection_uses_selected_sources_not_supplied_failed_full_text(self):
        a, failed = row(), row("failed", record="failed", day=2, content="Unprocessed contact and completion claim.")
        failed["links"] = [{"relation": "completes", "recordKey": "a"}]
        selected = choose([a, failed], [reading(a), reading(failed, "failed")])
        projected = self.project(selected, [a, failed])
        self.assertEqual(set(projected["source_documents"]), {"a"})
        self.assertNotIn("Unprocessed contact", str(projected))
        self.assertEqual(projected["summary"]["fact_count"], 1)

    def test_projection_episode_grouping_preserves_exact_durable_fact_content(self):
        source = row()
        source["sourcePayload"]["conditionEpisodeId"] = "episode-recorded-in-source"
        original = fact(source)
        self.assertIsNone(original.episode_id)
        selected = choose([source], [reading(source, facts=[original])])
        projected = self.project(selected, [source])
        activity = projected["tracks"][0]["activities"][0]
        self.assertEqual(activity["episode_ids"], ["episode-recorded-in-source"])
        self.assertEqual(activity["facts"][0], original.model_dump(mode="json"))
        self.assertEqual(fact_digest(activity["facts"][0]), fact_digest(original))

    def test_projection_version_chain_can_cross_failed_middle_without_borrowing_its_booking_id(self):
        old = row()
        failed = row("middle", revision="r2", predecessor="r1", day=2)
        current = row("current", revision="r3", predecessor="r2", day=3)
        for source in (old, current):
            source["sourcePayload"]["arrangementId"] = "appointment-A"
        failed["sourcePayload"]["arrangementId"] = "unverified-B"
        baseline = recover_published_coverage(view([old], [fact(old)]), [old, failed, current])
        selected = choose([old, failed, current], [reading(current)], baseline, [current])
        projected = self.project(selected, [old, failed, current])
        aliases = projected["source_documents"]["current"]["record_aliases"]
        self.assertEqual([value["key"] for value in aliases], ["a"])
        self.assertNotIn("unverified-B", str(projected))

    def test_projection_failed_successor_key_does_not_reverse_alias_to_retained_plan(self):
        old = row()
        failed = row("failed-new-version", revision="r2", predecessor="r1", day=2)
        closing = row("other", record="other", day=3)
        closing["links"] = [{"relation": "closes-plan", "recordKey": failed["key"]}]
        prior = fact(old).model_copy(update={"fact_type": "work_plan", "activity_type": "care",
                                           "activity_name": "Old wound plan", "status": "active"})
        later = fact(closing).model_copy(update={"fact_type": "outcome", "activity_type": "care",
                                               "activity_name": "Separate completed action", "source_links": closing["links"]})
        baseline = recover_published_coverage(view([old], [prior]), [old, failed, closing])
        selected = choose([old, failed, closing], [reading(failed, "failed"), reading(closing, facts=[later])],
                          baseline, [failed, closing])
        projected = self.project(selected, [old, failed, closing])
        activity = next(activity for track in projected["tracks"] for activity in track["activities"]
                        if any(value["fact_id"] == prior.fact_id for value in activity["facts"]))
        self.assertEqual(activity["status"], "active")

    def test_publication_reference_detects_same_revision_republication(self):
        a = row()
        before = view([a], [fact(a)])
        after = deepcopy(before)
        after["patient_name"] = "A different approved name"
        self.assertNotEqual(publication_ref(before), publication_ref(after))

    def test_review_gate_checks_processing_identity_baseline_digest_and_success(self):
        a = row()
        selected = choose([a], [reading(a)])
        proposed = view([a], selected.facts, version=2)
        proposed["source_state"]["manifest"] = selected.manifest
        processing = {"attempt_id": "attempt", "source_revision": 2, "baseline_publication": None,
                      "status": "reviewable", "manifest_digest": manifest_digest(selected.manifest),
                      "target_refs": [source_ref(a)], "read_results": [{"source_ref": source_ref(a), "outcome": "facts",
                          "fact_ids": [value.fact_id for value in selected.facts],
                          "fact_digests": {value.fact_id: fact_digest(value) for value in selected.facts}}]}
        assert_reviewable_coverage(proposed, current_publication_ref=None, current_source_revision=2,
                                   saved_processing=processing, source_rows=[a])
        for field, value in (("attempt_id", "old"), ("manifest_digest", "wrong"), ("status", "failed")):
            invalid = dict(processing, **{field: value})
            with self.assertRaises(ValueError):
                assert_reviewable_coverage(proposed, current_publication_ref=None, current_source_revision=2,
                                           saved_processing=invalid, source_rows=[a])
        failed_durable = deepcopy(processing)
        failed_durable["read_results"][0].update(outcome="failed", fact_ids=[], fact_digests={})
        with self.assertRaises(ValueError):
            assert_reviewable_coverage(proposed, current_publication_ref=None, current_source_revision=2,
                                       saved_processing=failed_durable, source_rows=[a])
        changed = deepcopy(proposed)
        changed["tracks"][0]["activities"][0]["facts"][0]["text"] = "A different clinical claim."
        with self.assertRaises(ValueError):
            assert_reviewable_coverage(changed, current_publication_ref=None, current_source_revision=2,
                                       saved_processing=processing, source_rows=[a])

    def test_review_gate_rejects_omitted_baseline_and_unearned_future_clinical_time(self):
        a, b = row(), row("b", record="b", day=2)
        published = view([a], [fact(a)])
        baseline = recover_published_coverage(published, [a, b])
        selected = choose([a, b], [reading(b)], baseline, [b])
        proposed = view([a, b], selected.facts, version=2)
        proposed["source_state"]["manifest"] = selected.manifest
        processing = {"attempt_id": "attempt", "source_revision": 2, "baseline_publication": baseline.publication_ref,
                      "status": "reviewable", "target_refs": [source_ref(b)],
                      "read_results": [{"source_ref": source_ref(b), "outcome": "facts", "fact_ids": ["fact-b"],
                                        "fact_digests": {"fact-b": fact_digest(fact(b))}}]}
        processing["manifest_digest"] = manifest_digest(selected.manifest)
        assert_reviewable_coverage(proposed, current_publication_ref=baseline.publication_ref,
            current_source_revision=2, saved_processing=processing, source_rows=[a, b], baseline_view=published)
        for tamper in ("omit", "clock"):
            wrong = deepcopy(proposed)
            if tamper == "omit":
                wrong["source_state"]["manifest"]["entries"] = [entry for entry in wrong["source_state"]["manifest"]["entries"]
                                                            if entry["source_ref"] != source_ref(a)]
                wrong["tracks"][0]["activities"][0]["facts"] = [value for value in wrong["tracks"][0]["activities"][0]["facts"]
                                                             if value["source_key"] != "a"]
            else:
                wrong["as_of"] = wrong["source_state"]["manifest"]["clinical_as_of"] = "2027-01-01T10:00:00+02:00"
            forged_processing = dict(processing, manifest_digest=manifest_digest(wrong["source_state"]["manifest"]))
            with self.assertRaises(ValueError):
                assert_reviewable_coverage(wrong, current_publication_ref=baseline.publication_ref,
                    current_source_revision=2, saved_processing=forged_processing, source_rows=[a, b], baseline_view=published)


class RecoveryMemoTests(unittest.TestCase):
    def test_one_call_shares_only_source_index_and_exact_content_fingerprint(self):
        from pathway_generator import source_coverage as rules
        source = row()
        current = view([source], [fact(source)], version=4)
        history = [{"revision": n, "view": view([source], [fact(source)], version=n)} for n in (1, 2, 3)]
        with patch.object(rules, "_rows", wraps=rules._rows) as source_index, \
                patch.object(rules, "fact_digest", wraps=rules.fact_digest) as fingerprints:
            result = recover_published_coverage(current, [source], published_history=history)
        self.assertTrue(result.complete)
        self.assertEqual(source_index.call_count, 1)
        self.assertEqual(fingerprints.call_count, 1)
        self.assertEqual(result.facts, [fact(source)])

    def test_same_id_changed_content_and_old_snapshot_cutoff_still_checked_independently(self):
        source = row()
        current = view([source], [fact(source)], version=4)
        changed = view([source], [fact(source).model_copy(update={"is_negated": True})], version=1)
        too_early = view([source], [fact(source)], version=2)
        too_early["as_of"] = "2026-01-31T10:00:00+02:00"
        observed = []
        result = recover_published_coverage(current, [source], published_history=[
            {"revision": 1, "view": changed}, {"revision": 2, "view": too_early}],
            history_observer=lambda _snapshot, old, _disclosed: observed.extend(old.facts))
        self.assertTrue(result.complete)
        self.assertFalse(result.facts[0].is_negated)
        self.assertEqual(len(observed), 1)
        self.assertTrue(observed[0].is_negated)

    def test_history_callback_cannot_mutate_current_fact_or_another_snapshot(self):
        source = row()
        current = view([source], [fact(source)], version=3)
        history = [{"revision": n, "view": view([source], [fact(source)], version=n)} for n in (1, 2)]
        original, seen = deepcopy(current), []
        def observe(_snapshot, old, _disclosed):
            seen.append(old.facts[0].text)
            old.facts[0].text = "Callback changed this one history model"
            old.facts[0].evidence_quotes.clear()
        result = recover_published_coverage(current, [source], published_history=history, history_observer=observe)
        self.assertEqual(seen, [source["sourcePayload"]["content"]] * 2)
        self.assertEqual(result.facts, [fact(source)])
        self.assertEqual(current, original)


class ExplicitEmptyExtractionTests(unittest.TestCase):
    def test_empty_without_declaration_stays_failed(self):
        source = SourceEnvelope.model_validate({key: value for key, value in row().items() if key in SourceEnvelope.model_fields})
        with self.assertRaisesRegex(ValueError, "no patient-relevant facts"):
            validate_extraction(Extraction(document_kind="note", title="note", facts=[]), source)

    def test_explicit_empty_validates_and_prepares_without_indexing_missing_fact(self):
        original = row(content="This file is a duplicate filing receipt.")
        source = SourceEnvelope.model_validate({key: value for key, value in original.items() if key in SourceEnvelope.model_fields})
        extraction = Extraction(document_kind="filing", title="Filing receipt", facts=[], outcome="no_relevant_facts",
                                no_relevant_facts=empty_declaration(original))
        self.assertEqual(prepare_extraction(extraction, source), extraction)
        extraction.no_relevant_facts.evidence_quotes = ["A sentence absent from this record."]
        with self.assertRaises(ValueError):
            validate_extraction(extraction, source)

    def test_mixed_declaration_and_facts_is_rejected(self):
        original = row()
        source = SourceEnvelope.model_validate({key: value for key, value in original.items() if key in SourceEnvelope.model_fields})
        basic = Fact.model_validate({key: value for key, value in fact(original).model_dump().items() if key in Fact.model_fields})
        with self.assertRaises(ValueError):
            validate_extraction(Extraction(document_kind="note", title="note", facts=[basic],
                outcome="no_relevant_facts", no_relevant_facts=empty_declaration(original)), source)


class CompatibleCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_25_nonempty_cache_reuses_without_model_or_scope_call(self):
        class Cache:
            def __init__(self): self.values = {}
            def get_cached(self, key): return self.values.get(key)
            def put_cached(self, key, value, metrics): self.values[key] = {"extraction": value, "metrics": metrics}
        cache = Cache()
        extractor = Extractor(Settings("https://example.invalid/v1", "", "gpt-6.1-sol", Path(":memory:")), cache)
        self.addAsyncCleanup(extractor.close)
        original = row()
        source = SourceEnvelope.model_validate({key: value for key, value in original.items() if key in SourceEnvelope.model_fields})
        basic = Fact.model_validate({key: value for key, value in fact(original).model_dump().items() if key in Fact.model_fields})
        old_key = extractor.cache_key(source, prompt_version="source-facts-2.5", schema_version="facts-2.1")
        cache.values[old_key] = {"extraction": {"document_kind": "note", "title": "note", "facts": [basic.model_dump()]}, "metrics": {}}
        extraction, usage = await extractor._extract_facts(source)
        self.assertEqual(extraction.facts[0].text, basic.text)
        self.assertTrue(usage["legacy_cache_hit"])
        self.assertEqual(usage["cache_key"], extractor.cache_key(source))
        self.assertIn(extractor.cache_key(source), cache.values)
        source.sourcePayload["content"] = "Different immutable content."
        self.assertIsNone(extractor._cached_entry(source)[1])


if __name__ == "__main__":
    unittest.main()
