"""独立澄清来源只替代准确说明，不能靠共享引用关闭同段的其它行动。"""
from copy import deepcopy
import unittest

from pathway_generator.instruction_applicability import annotate_applicability
from pathway_generator.instruction_replacement import annotate_instruction_replacements
from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.presentation import add_care_steps
from pathway_generator.projection import build_pathway, source_document_metadata


WHEN = "2026-02-04T12:00:00+02:00"
LATER = "2026-02-04T13:00:00+02:00"
AS_OF = "2026-02-04T14:00:00+02:00"
OLD = "Use symptom-relief medicine only as discussed with the clinician. No specific product or dose is recorded."
NEW = "Paracetamol 500 mg tablets: take one tablet by mouth only if needed for fever or pain, at least 4 hours apart."
CONTENT = "Rest, drink fluids, and " + OLD[0].lower() + OLD[1:]
SNAPSHOT = {"snapshot_id": "offline-instruction-replacement", "links": {
    "version": "offline", "catalogId": "offline", "sources": [], "entries": []},
    "explanations": {"catalogId": "patient-explanations", "version": "offline", "entries": [], "sources": []}}


def source(key, text, *, links=None, **fields):
    value = dict(key=key, identity={"systemId": "clinic", "sourcePatientId": "local", "recordId": key},
        revisionId="v1", operation="create", organizationId="clinic", unitId="nursing", authorRole="physician",
        authoredAt=WHEN if key == "old" else LATER, clinicalTime=WHEN if key == "old" else LATER,
        links=links or [], sourcePayload={"content": text, "conditionEpisodeId": "episode-1"})
    value.update(fields)
    return SourceEnvelope(**value)


def link(**fields):
    value = {"relation": "replaces-instruction", "recordKey": "old", "targetSystemId": "clinic",
        "targetSourcePatientId": "local", "targetRecordId": "old", "revisionId": "v1",
        "targetText": OLD[0].lower() + OLD[1:], "targetObject": "symptom-relief medicine",
        "replacementQuote": NEW, "replacementObject": "Paracetamol"}
    value.update(fields)
    return value


def fact(record, identifier, text, *, kind="unknown", **fields):
    value = dict(fact_id=identifier, fact_type="instruction", activity_type="medication",
        activity_name="Symptom relief" if record.key == "old" else "Paracetamol instructions",
        care_track="respiratory", phase="treatment", status="active", text=text,
        evidence_quotes=[record.sourcePayload["content"]], patient_action=True, responsible_party="patient",
        episode_id="episode-1", explicit_id=identifier,
        instruction_scope={"kind": kind, "text": text, "evidence_quotes": [text]},
        source_key=record.key, source_revision=record.revisionId, source_identity=record.identity.token(),
        organization_id=record.organizationId, author_role=record.authorRole, authored_at=record.authoredAt,
        clinical_time=record.clinicalTime, received_at=record.authoredAt, source_links=record.links)
    value.update(fields)
    return BoundFact(**value).model_dump(mode="json")


def activity(identifier, facts):
    first = facts[0]
    return {"id": identifier, "title": first["activity_name"], "track_id": first["care_track"],
        "phase": first["phase"], "activity_type": first["activity_type"], "status": first["status"],
        "clinical_time": first["clinical_time"], "text": first["text"], "facts": facts,
        "source_keys": list(dict.fromkeys(row["source_key"] for row in facts))}


def state(activities, identifier="medicine"):
    return next(item["instruction_applicability"][identifier] for item in activities
                if identifier in item.get("instruction_applicability", {}))


class InstructionReplacementTests(unittest.TestCase):
    def scenario(self):
        old = source("old", CONTENT)
        new = source("clarification", NEW, links=[link()])
        medicine = fact(old, "medicine", OLD)
        rest = fact(old, "rest", "Rest.", kind="ongoing", activity_type="care", activity_name="Rest")
        fluids = fact(old, "fluids", "Drink fluids.", kind="ongoing", activity_type="care", activity_name="Fluids")
        replacement = fact(new, "replacement", NEW, kind="time_window", details=[
            {"name": "medication", "value": "Paracetamol", "evidence_quote": NEW},
            {"name": "dose", "value": "500 mg", "evidence_quote": NEW}])
        replacement["instruction_scope"].update(starts_at=LATER, ends_at="2026-02-06T23:59:00+02:00")
        activities = [activity("old-activity", [medicine, rest, fluids]), activity("new-activity", [replacement])]
        documents = source_document_metadata([old, new], {old.key, new.key})
        return activities, documents, [old, new]

    def test_single_fact_replaced_while_rest_and_fluids_with_shared_quote_remain(self):
        activities, docs, _sources = self.scenario()
        before = deepcopy(activities)
        annotate_applicability(activities, AS_OF, docs)
        replacement = state(activities)
        self.assertEqual(replacement["state"], "ended")
        self.assertEqual(replacement["reason"], "recorded_instruction_replaced")
        self.assertEqual(replacement["replacement_activity_ids"], ["new-activity"])
        self.assertEqual(replacement["replacement_fact_ids"], ["replacement"])
        self.assertEqual(replacement["replacement_source_keys"], ["clarification"])
        self.assertEqual(replacement["replacement_sources"][0]["source_revision"], "v1")
        self.assertEqual(replacement["resolved_at"], LATER)
        self.assertEqual(state(activities, "rest")["state"], "current")
        self.assertEqual(state(activities, "fluids")["state"], "current")
        self.assertEqual([item["facts"] for item in activities], [item["facts"] for item in before])
        self.assertEqual([item["status"] for item in activities], ["active", "active"])

    def test_replacement_fact_with_extra_recorded_sentences_still_replaces(self):
        # 新说明的事实原文里还带着“不要同时吃别的含同一成分的药”等句子：只要逐字包含记录指明的替换句就算替换来源。
        activities, docs, _ = self.scenario()
        extra = NEW + " Do not take another product containing paracetamol at the same time."
        replacement = activities[1]["facts"][0]
        replacement["text"] = extra
        replacement["instruction_scope"]["text"] = extra
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["reason"], "recorded_instruction_replaced")
        self.assertEqual(state(activities)["replacement_fact_ids"], ["replacement"])

    def test_expired_or_not_yet_started_new_dosing_scope_does_not_revive_old_note(self):
        for cutoff, expected in [("2026-02-04T13:00:00+02:00", "current"),
                                 ("2026-02-07T12:00:00+02:00", "ended")]:
            with self.subTest(cutoff=cutoff):
                activities, docs, _sources = self.scenario()
                annotate_applicability(activities, cutoff, docs)
                self.assertEqual(state(activities)["reason"], "recorded_instruction_replaced")
                self.assertEqual(state(activities, "replacement")["state"], expected)
        activities, docs, _sources = self.scenario()
        activities[1]["facts"][0]["instruction_scope"]["starts_at"] = "2026-02-05T09:00:00+02:00"
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["reason"], "recorded_instruction_replaced")
        self.assertEqual(state(activities, "replacement")["state"], "upcoming")

    def test_pending_or_not_yet_received_clarification_has_no_effect(self):
        activities, docs, _sources = self.scenario()
        pending = deepcopy(activities[:1])
        annotate_applicability(pending, AS_OF, docs)
        self.assertEqual(state(pending)["state"], "unknown", "来源文档存在但没有发布事实，不能关闭旧说明")
        annotate_applicability(activities, WHEN, docs)
        self.assertEqual(state(activities)["state"], "unknown")
        activities[1]["facts"][0]["received_at"] = "2026-02-05T09:00:00+02:00"
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown")

    def test_wrong_identity_revision_quote_object_and_cross_episode_do_not_replace(self):
        variants = [
            {"targetSystemId": "another-system"}, {"targetSourcePatientId": "another-patient"},
            {"targetRecordId": "another-record"}, {"revisionId": "v2"}, {"recordKey": "missing"},
            {"targetText": "An invented instruction"}, {"targetObject": "insulin"},
            {"replacementQuote": "Invented dosing"}, {"replacementObject": "Insulin"},
        ]
        for change in variants:
            with self.subTest(change=change):
                activities, docs, _sources = self.scenario()
                docs["clarification"]["links"] = [link(**change)]
                annotate_applicability(activities, AS_OF, docs)
                self.assertEqual(state(activities)["state"], "unknown")
        activities, docs, _sources = self.scenario()
        activities[1]["facts"][0]["episode_id"] = "another-episode"
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown")

    def test_precise_same_episode_replacement_does_not_depend_on_ai_track_labels(self):
        for track in ("general", "diabetes", "respiratory"):
            with self.subTest(track=track):
                activities, docs, _sources = self.scenario()
                replacement = activities[1]["facts"][0]
                replacement["care_track"] = track
                activities[1]["track_id"] = track
                annotate_applicability(activities, AS_OF, docs)
                self.assertEqual(state(activities)["reason"], "recorded_instruction_replaced")
                self.assertEqual(state(activities, "rest")["state"], "current")
                # 同一个显示分类也不能越过真实病程身份的限制。
                replacement["episode_id"] = "another-episode"
                annotate_applicability(activities, AS_OF, docs)
                self.assertEqual(state(activities)["state"], "unknown")

    def test_ambiguous_original_or_new_fact_is_not_guessed(self):
        for side in (0, 1):
            with self.subTest(side=side):
                activities, docs, _sources = self.scenario()
                copy = deepcopy(activities[side]["facts"][0])
                copy["fact_id"] += "-second"
                activities[side]["facts"].append(copy)
                annotate_applicability(activities, AS_OF, docs)
                self.assertEqual(state(activities)["state"], "unknown")

    def test_fact_title_and_shared_evidence_cannot_lend_a_missing_object(self):
        activities, docs, _sources = self.scenario()
        medicine = activities[0]["facts"][0]
        medicine["text"] = "Rest and drink fluids."
        medicine["activity_name"] = "Symptom-relief medicine"
        medicine["evidence_quotes"] = [CONTENT]
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown")

    def test_mixed_instruction_fact_is_not_wholly_closed(self):
        activities, docs, _sources = self.scenario()
        activities[0]["facts"][0]["text"] = "Rest, drink fluids, and use symptom-relief medicine as discussed."
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown")

    def test_other_same_medicine_sentence_cannot_borrow_the_replacement_quote(self):
        activities, docs, _sources = self.scenario()
        other = "Avoid Paracetamol because of the separately recorded concern."
        docs["clarification"]["content"] += " " + other
        candidate = activities[1]["facts"][0]
        candidate.update(text=other, evidence_quotes=[other],
                         instruction_scope={"kind": "ongoing", "text": other, "evidence_quotes": [other]})
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown")
        candidate["evidence_quotes"] = [docs["clarification"]["content"]]
        candidate["instruction_scope"]["evidence_quotes"] = [docs["clarification"]["content"]]
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown", "共享全文也不能掩盖自身事实的相反要求")

    def test_retracted_invalid_or_patient_authored_clarification_has_no_effect(self):
        for operation in ("retract", "cancel", "stop"):
            with self.subTest(operation=operation):
                activities, docs, _sources = self.scenario()
                docs["clarification"]["operation"] = operation
                annotate_applicability(activities, AS_OF, docs)
                self.assertEqual(state(activities)["state"], "unknown")
        for field, value in [("is_negated", True), ("is_historical", True), ("status", "cancelled")]:
            with self.subTest(field=field):
                activities, docs, _sources = self.scenario()
                activities[1]["facts"][0][field] = value
                annotate_applicability(activities, AS_OF, docs)
                self.assertEqual(state(activities)["state"], "unknown")
        activities, docs, _sources = self.scenario()
        docs["clarification"]["author_role"] = "Patient"
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown")

    def test_sources_and_facts_must_agree_on_precise_identity_and_version(self):
        for key in ("old", "clarification"):
            with self.subTest(key=key):
                activities, docs, _sources = self.scenario()
                docs[key]["source_revision"] = "other-version"
                annotate_applicability(activities, AS_OF, docs)
                self.assertEqual(state(activities)["state"], "unknown")
        activities, docs, _sources = self.scenario()
        docs["clarification"]["source_identity"][1] = "another-patient"
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown")

    def test_fact_only_unbacked_link_and_unrelated_complete_prescription_do_not_replace(self):
        activities, docs, _sources = self.scenario()
        docs["clarification"]["links"] = []
        self.assertTrue(activities[1]["facts"][0]["source_links"])
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown")

    def test_cross_system_sources_work_under_the_already_bound_patient_contract(self):
        activities, docs, _sources = self.scenario()
        activities[1]["facts"][0]["source_identity"] = ["other-clinic", "other-local", "clarification"]
        docs["clarification"]["source_identity"] = ["other-clinic", "other-local", "clarification"]
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["reason"], "recorded_instruction_replaced")

    def test_source_retraction_rebuilds_without_preserving_stale_derived_replacement(self):
        activities, docs, _sources = self.scenario()
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "ended")
        docs["clarification"]["operation"] = "retract"
        annotate_applicability(activities, AS_OF, docs)
        self.assertEqual(state(activities)["state"], "unknown")
        self.assertNotIn("replacement_fact_ids", state(activities))

    def test_replacement_rewrites_only_old_temporal_display_state_and_keeps_quote(self):
        for context_only in (False, True):
            with self.subTest(context_only=context_only):
                activities, docs, _sources = self.scenario()
                annotate_applicability(activities, AS_OF, docs)
                activities[0]["instruction_applicability"]["medicine"].update(state="current", reason="time-window")
                part = {"state": "current", "exact_quote": OLD, "display_text": OLD}
                activities[0]["temporal_instructions"] = {"medicine": {
                    "resolved": True, "current_lines": [OLD],
                    "items": [] if context_only else [part], "context_items": [part] if context_only else []}}
                pool = [fact for item in activities for fact in item["facts"]]
                annotate_instruction_replacements(activities, pool, AS_OF, docs)
                temporal = activities[0]["temporal_instructions"]["medicine"]
                self.assertEqual(temporal["current_lines"], [])
                self.assertEqual(temporal["context_items"][0]["exact_quote"], OLD)
                self.assertEqual(temporal["context_items"][0]["reason"], "recorded_instruction_replaced")

    def test_real_projection_removes_gap_only_after_clarification_and_preserves_actions(self):
        activities, _docs, sources = self.scenario()
        old_facts = [BoundFact.model_validate(row) for row in activities[0]["facts"]]
        new_fact = BoundFact.model_validate(activities[1]["facts"][0])
        before = add_care_steps(build_pathway("patient", old_facts, sources[:1],
            as_of=WHEN, version=1, knowledge_snapshot=SNAPSHOT), SNAPSHOT)
        self.assertEqual(len(before["patient_summary"]["unresolved_information_gaps"]), 1)
        after = add_care_steps(build_pathway("patient", [*old_facts, new_fact], sources,
            as_of=AS_OF, version=2, previous=before, knowledge_snapshot=SNAPSHOT), SNAPSHOT)
        self.assertEqual(after["patient_summary"]["unresolved_information_gaps"], [])
        self.assertEqual(after["patient_summary"]["current_information_gaps"], [])
        self.assertTrue(any("rest" in item.get("fact_ids", []) for item in after["patient_summary"]["today"]))
        self.assertTrue(any("fluids" in item.get("fact_ids", []) for item in after["patient_summary"]["today"]))
        first = {f["fact_id"]: f for track in after["tracks"] for a in track["activities"] for f in a["facts"]}
        self.assertEqual(first["medicine"]["status"], "active")
        self.assertEqual(first["medicine"]["text"], OLD)
        imported = add_care_steps(build_pathway("patient", [new_fact, *reversed(old_facts)], list(reversed(sources)),
            as_of=AS_OF, version=2, knowledge_snapshot=SNAPSHOT), SNAPSHOT)
        def replacements(view):
            return {f["fact_id"]: a["instruction_applicability"].get(f["fact_id"])
                    for track in view["tracks"] for a in track["activities"] for f in a["facts"]}
        self.assertEqual(replacements(imported), replacements(after))


if __name__ == "__main__":
    unittest.main()
