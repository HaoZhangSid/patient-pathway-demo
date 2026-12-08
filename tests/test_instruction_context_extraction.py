"""完整来源上下文的专项反例；不调用模型或活动数据库，不代替患者验收。"""
import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from pathway_generator.config import Settings
from pathway_generator.extraction import (
    ExtractionError, Extractor, SCOPE_CONTEXT_VERSION, ScopeSupplement, SourceScopeSupplement,
    _scope_enrichment_state, _validate_scope_metadata, validate_extraction,
)
from pathway_generator.fact_identity import bind_source_facts
from pathway_generator.models import BoundFact, Extraction, Fact, InstructionScope, ScopeTransition, SourceEnvelope
from pathway_generator.source_coverage import fact_digest, recover_published_coverage, source_ref
from pathway_generator.store import Store


WHEN = "2026-10-06T08:15:00+03:00"
PARENT = ("Insulin order: For this short procedure, continue the established basal pump rates without interruption. "
          "Omit meal boluses while fasting. The anaesthetist is responsible during anaesthesia and recovery.")
INSTRUCTION = "Omit meal boluses while fasting."
SEPARATE = "If your breathing becomes worse, contact the nurse."


def source(content=PARENT, **changes):
    value = dict(key="offline-source", identity={"systemId": "offline-clinic", "sourcePatientId": "local-p",
                 "recordId": "offline-source"}, revisionId="r1", operation="create", organizationId="offline-clinic",
                 unitId="day-unit", authorRole="physician", authoredAt=WHEN, clinicalTime=WHEN,
                 sourcePayload={"content": content, "encounterId": "encounter-1", "conditionEpisodeId": "episode-1"})
    value.update(changes)
    return SourceEnvelope(**value)


def fact(text=INSTRUCTION, **changes):
    value = dict(fact_type="instruction", activity_type="care", activity_name="Meal-bolus plan",
                 care_track="diabetes", phase="treatment", status="conditional", text=text,
                 evidence_quotes=[text], patient_action=True, responsible_party="patient")
    value.update(changes)
    return Fact(**value)


def old_scope():
    return {"kind": "condition", "text": INSTRUCTION, "reference_id": None, "stage": None,
            "condition": "while fasting", "starts_at": None, "ends_at": None, "end_condition": None,
            "evidence_quotes": [INSTRUCTION]}


def bounded_scope(paragraph=PARENT):
    return {"kind": "event", "text": "For this short procedure", "stage": "this short procedure",
            "condition": "while fasting", "evidence_quotes": [paragraph],
            "context_basis": "bounded", "context_evidence": [paragraph]}


def conditional_scope(text=SEPARATE, condition="If your breathing becomes worse"):
    return {"kind": "condition", "text": text, "condition": condition, "evidence_quotes": [text],
            "context_basis": "standalone_condition", "context_evidence": [text]}


def legacy_digest(row):
    # 旧发布里还没有 patient_use 字段；新格式把未指定用途写成 None，旧清单的指纹不含这个键。
    clinical = {key: value for key, value in row.items()
                if key not in {"patient_title", "patient_text", "responsible_party", "responsibility_text"}
                and not (key == "patient_use" and value is None)
                and key != "judgment_review"}  # 第二模型复核记录在更晚加入，也不计入指纹
    return sha256(json.dumps(clinical, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class InstructionContextContractTests(unittest.TestCase):
    def validate(self, metadata, *, src=None, value=None):
        value = value or fact(instruction_scope=metadata)
        _validate_scope_metadata(0, value, src or source(), require_context=True)
        return value

    def test_legacy_serialized_shape_and_old_manifest_remain_exact(self):
        src = source()
        base = Extraction(document_kind="Order", title="Original", facts=[fact(instruction_scope=old_scope())])
        old = bind_source_facts(base, src, WHEN)[0].model_dump(mode="json")
        self.assertEqual(old["instruction_scope"], old_scope())
        scope = InstructionScope.model_validate(old_scope())
        self.assertEqual(scope.model_dump(), old_scope())
        self.assertEqual(json.loads(scope.model_dump_json()), old_scope())
        self.assertEqual(fact_digest(BoundFact.model_validate(old)), legacy_digest(old))
        raw_source = dict(src.model_dump(mode="json"), received_at=WHEN)
        published = {"patient_id": "p", "version": 1, "as_of": WHEN,
            "tracks": [{"activities": [{"facts": [old]}]}], "source_documents": {},
            "source_state": {"manifest": {"version": "source-coverage-1", "entries": [{
                "source_ref": source_ref(src), "selection": "current", "primary_outcome": "facts",
                "fact_ids": [old["fact_id"]], "fact_digests": {old["fact_id"]: legacy_digest(old)}}]}}}
        self.assertTrue(recover_published_coverage(published, [raw_source]).complete)
        changed = deepcopy(published)
        changed["tracks"][0]["activities"][0]["facts"][0]["instruction_scope"].update(
            context_basis="unresolved", context_evidence=[PARENT])
        self.assertFalse(recover_published_coverage(changed, [raw_source]).complete)
        for key, replacement in (("kind", "unknown"), ("condition", "while awake"), ("text", "Different scope"),
                                  ("ends_at", "2026-10-06")):
            changed = deepcopy(old)
            changed["instruction_scope"][key] = replacement
            with self.subTest(key=key):
                self.assertNotEqual(fact_digest(BoundFact.model_validate(changed)), legacy_digest(old))

    def test_new_context_values_are_digest_significant_and_roundtrip_stable(self):
        src = source()
        base = Extraction(document_kind="Order", title="Original", facts=[fact(instruction_scope=bounded_scope())])
        row = bind_source_facts(base, src, WHEN)[0]
        dumped = row.model_dump(mode="json")
        self.assertEqual(fact_digest(row), fact_digest(BoundFact.model_validate_json(row.model_dump_json())))
        for key, replacement in (("context_basis", "unresolved"), ("context_evidence", [INSTRUCTION])):
            changed = deepcopy(dumped)
            changed["instruction_scope"][key] = replacement
            with self.subTest(key=key):
                self.assertNotEqual(fact_digest(BoundFact.model_validate(changed)), fact_digest(row))

    def test_condition_quote_cannot_omit_same_paragraph_parent(self):
        omitted = conditional_scope(INSTRUCTION, "while fasting")
        with self.assertRaisesRegex(ValueError, "complete source paragraph"):
            self.validate(omitted)
        accepted = self.validate(bounded_scope())
        self.assertEqual(accepted.instruction_scope.context_evidence, [PARENT])
        self.assertEqual(accepted.instruction_scope.kind, "event")
        self.assertEqual(accepted.instruction_scope.condition, "while fasting")

    def test_real_device_plan_source_retains_parent_and_handover_context(self):
        path = Path(__file__).resolve().parents[1] / "data/synthetic/case-b-type1-diabetes-foot-debridement-v0.1.json"
        case = json.loads(path.read_text(encoding="utf-8-sig"))
        raw = next(row for row in case["sourceRecords"] if row["id"] == "doc-t1d-033-mri-appointment-device-plan")
        src = source(raw["content"])
        paragraphs = raw["content"].splitlines()
        device = next(line for line in paragraphs if line.startswith("Prescribed MRI device plan:"))
        handover = next(line for line in paragraphs if line.startswith("Sensor replacement and handover plan:"))
        metadata = bounded_scope(device)
        metadata.update(text="for this short scan", stage="this short scan", condition=None)
        metadata["end_condition"] = "immediately after reconnection"
        metadata["evidence_quotes"].append(handover)
        metadata["context_evidence"].append(handover)
        instruction = "The manual insulin pump must be disconnected and kept outside the MRI room;"
        self.assertIn(instruction, device)
        accepted = self.validate(metadata, src=src, value=fact(instruction, instruction_scope=metadata))
        self.assertEqual(accepted.instruction_scope.context_basis, "bounded")
        self.assertIn(device, accepted.instruction_scope.context_evidence)
        self.assertIn(handover, accepted.instruction_scope.context_evidence)
        omitted = conditional_scope(INSTRUCTION, "while fasting")
        with self.assertRaises(ValueError):
            self.validate(omitted, src=src)

    def test_title_neighbour_and_other_source_quotes_cannot_certify_context(self):
        src = source("Document: Discharge instructions.\n" + PARENT + "\n" + SEPARATE)
        for quotes in (["Document: Discharge instructions."], [SEPARATE], ["A paragraph from another hospital note."]):
            metadata = bounded_scope()
            metadata["context_evidence"] = quotes
            with self.subTest(quotes=quotes), self.assertRaises(ValueError):
                self.validate(metadata, src=src)

    def test_independent_help_and_device_conditions_do_not_require_event_scope(self):
        examples = [(SEPARATE, "If your breathing becomes worse"),
                    ("When your pump fails, follow your recorded backup plan.", "When your pump fails"),
                    ("Should new symptoms appear, request a nurse callback.", "Should new symptoms appear")]
        for text, condition in examples:
            with self.subTest(text=text):
                accepted = self.validate(conditional_scope(text, condition), src=source(text), value=fact(
                    text, instruction_scope=conditional_scope(text, condition)))
                self.assertEqual(accepted.instruction_scope.context_basis, "standalone_condition")

    def test_bounded_and_independent_shapes_cannot_impersonate_each_other(self):
        for metadata in (dict(conditional_scope(INSTRUCTION, "while fasting"), context_basis="bounded",
                              context_evidence=[PARENT]),
                         dict(bounded_scope(), context_basis="standalone_condition"),
                         dict(bounded_scope(), stage=None),
                         dict(bounded_scope(), context_basis=None),
                         dict(bounded_scope(), context_evidence=None)):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                self.validate(metadata)

    def test_independent_ongoing_plan_does_not_need_an_invented_condition_or_parent(self):
        text = "Continue your routine home exercises daily."
        metadata = {"kind": "ongoing", "text": text, "evidence_quotes": [text],
                    "context_basis": "standalone_ongoing", "context_evidence": [text]}
        src = source(text)
        value = fact(text, status="active", instruction_scope=metadata)
        accepted = self.validate(metadata, src=src, value=value)
        self.assertIsNone(accepted.instruction_scope.condition)
        self.assertEqual(accepted.instruction_scope.context_basis, "standalone_ongoing")
        self.assertEqual(_scope_enrichment_state(Extraction(document_kind="Home plan", title="Exercises",
                                                         facts=[accepted])), "complete")
        for changes in ({"kind": "condition"}, {"condition": "daily"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.validate(dict(metadata, **changes), src=src,
                              value=fact(text, status="active", instruction_scope=dict(metadata, **changes)))
        with self.assertRaises(ValueError):
            self.validate(metadata, src=src, value=fact(text, status="conditional", instruction_scope=metadata))

    def test_known_old_kind_or_unresolved_is_not_complete_context(self):
        old = Extraction(document_kind="Order", title="Original", facts=[fact(instruction_scope=old_scope())])
        self.assertEqual(_scope_enrichment_state(old), "unknown")
        unresolved = old.model_copy(deep=True)
        unresolved.facts[0].instruction_scope = InstructionScope.model_validate(
            dict(old_scope(), context_basis="unresolved", context_evidence=[PARENT]))
        self.assertEqual(_scope_enrichment_state(unresolved), "unknown")
        current = Extraction(document_kind="Order", title="Current", facts=[fact(instruction_scope=bounded_scope())])
        self.assertEqual(_scope_enrichment_state(current), "complete")

    def test_new_missing_or_invalid_scope_preserves_facts_without_becoming_a_current_task(self):
        from pathway_generator.presentation import add_care_steps
        from pathway_generator.projection import build_pathway
        invalid = conditional_scope(INSTRUCTION, "while fasting")
        snapshot = {"snapshot_id": "offline", "links": {"version": "offline", "catalogId": "offline",
                    "sources": [], "entries": []}, "explanations": {"catalogId": "offline", "version": "offline",
                    "sources": [], "entries": []}}
        for metadata in (None, invalid):
            with self.subTest(metadata=metadata):
                instruction = fact(status="active", instruction_scope=metadata, episode_id="episode-1",
                                   responsibility_text=INSTRUCTION)
                original = instruction.model_dump(exclude={"instruction_scope"})
                result_fact = fact("Recorded result.", fact_type="result", status="final", patient_action=False,
                                   activity_type="test", activity_name="Recorded test", episode_id="episode-1",
                                   responsible_party="unknown")
                src = source(PARENT + "\nRecorded result.")
                value = Extraction(document_kind="Order and result", title="Original", facts=[instruction, result_fact])
                warnings = []
                validated = validate_extraction(value, src, require_scope_context=True, scope_warnings=warnings)
                self.assertEqual(len(validated.facts), 2)
                self.assertEqual(validated.facts[0].model_dump(exclude={"instruction_scope"}), original)
                self.assertEqual(validated.facts[1].model_dump(), result_fact.model_dump())
                self.assertEqual(validated.facts[0].instruction_scope.context_basis, "unresolved")
                self.assertEqual(validated.facts[0].instruction_scope.context_evidence, [PARENT])
                self.assertTrue(warnings)
                view = build_pathway("p", bind_source_facts(validated, src, WHEN), [src],
                                     as_of=WHEN, version=1, knowledge_snapshot=snapshot)
                add_care_steps(view, snapshot)
                self.assertFalse(view["patient_summary"]["today"])
                self.assertIsNone(view["patient_summary"]["primary_next_action"])
                self.assertFalse(view["patient_summary"]["sections"]["conditional"])
                self.assertFalse(view["next_actions"])
                stored = [f for t in view["tracks"] for a in t["activities"] for f in a["facts"]]
                self.assertEqual(len(stored), 2)


class InstructionContextSupplementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = Store(":memory:")
        self.extractor = Extractor(Settings("https://offline.invalid/v1", "offline-key", "offline-model", Path(":memory:")), self.store)
        self.src = source()
        self.value = Extraction(document_kind="Original order", title="Approved title", facts=[fact(
            instruction_scope=old_scope(), patient_title="Approved patient wording", patient_text=INSTRUCTION,
            responsibility_text=INSTRUCTION,
            report_events=[{"action": "reference", "status": "historical", "object_text": "Recorded report",
                            "evidence_quote": INSTRUCTION}], report_events_verified=True)])
        self.before = deepcopy(self.value.model_dump())
        self.old_key = self.extractor.cache_key(self.src, prompt_version="source-facts-2.6", schema_version="facts-2.2")
        self.store.put_cached(self.old_key, deepcopy(self.before), {"old": True})

    async def asyncTearDown(self):
        await self.extractor.close()
        self.store.close()

    def response(self, rows):
        return SimpleNamespace(model="offline-model", usage=None, choices=[SimpleNamespace(message=SimpleNamespace(
            parsed=ScopeSupplement.model_validate({"facts": rows})))])

    async def test_existing_populated_scope_is_rechecked_without_changing_approved_fields(self):
        parse = AsyncMock(return_value=self.response([{"fact_index": 0, "instruction_scope": bounded_scope()}]))
        self.extractor.client.chat.completions.parse = parse
        result, metrics = await self.extractor.supplement_instruction_context(self.value, self.src)
        self.assertEqual(self.value.model_dump(), self.before)
        self.assertEqual(result.facts[0].model_dump(exclude={"instruction_scope", "scope_transition"}),
                         self.value.facts[0].model_dump(exclude={"instruction_scope", "scope_transition"}))
        self.assertTrue(result.facts[0].report_events_verified)
        self.assertEqual(result.facts[0].instruction_scope.context_basis, "bounded")
        self.assertEqual(metrics["scope_context_version"], SCOPE_CONTEXT_VERSION)
        self.assertEqual(metrics["status"], "completed")
        self.assertNotEqual(metrics["cache_key"], self.old_key)
        self.assertEqual(self.store.get_cached(self.old_key)["extraction"], self.before)
        self.assertEqual(self.store.get_cached(metrics["cache_key"])["extraction"], result.model_dump())
        material = json.loads(parse.await_args.kwargs["messages"][1]["content"])
        self.assertEqual(material["source"]["document"]["content"], PARENT)
        again, cached = await self.extractor.supplement_instruction_context(self.value, self.src)
        self.assertEqual(again.model_dump(), result.model_dump())
        self.assertTrue(cached["cache_hit"])
        self.assertEqual(parse.await_count, 1)
        self.assertEqual(bind_source_facts(result, self.src, WHEN)[0].fact_id,
                         bind_source_facts(self.value, self.src, WHEN)[0].fact_id)

    async def test_bad_context_fails_source_without_clearing_previously_approved_scope(self):
        self.extractor.client.chat.completions.parse = AsyncMock(return_value=self.response([
            {"fact_index": 0, "instruction_scope": conditional_scope(INSTRUCTION, "while fasting")}]))
        with self.assertRaises(ExtractionError):
            await self.extractor.supplement_instruction_context(self.value, self.src)
        self.assertEqual(self.extractor.client.chat.completions.parse.await_count, 3)
        self.assertEqual(self.value.model_dump(), self.before)
        self.assertEqual(self.store.get_cached(self.old_key)["extraction"], self.before)
        self.assertIsNone(self.store.get_cached(self.extractor.instruction_context_cache_key(self.value, self.src)))

    async def test_null_instruction_scope_is_not_success_but_explicit_unresolved_is_reviewable(self):
        parse = AsyncMock(return_value=self.response([{"fact_index": 0, "instruction_scope": None}]))
        self.extractor.client.chat.completions.parse = parse
        with self.assertRaises(ExtractionError):
            await self.extractor.supplement_instruction_context(self.value, self.src)
        self.assertEqual(parse.await_count, 3)
        self.assertEqual(self.value.model_dump(), self.before)
        unresolved = {"kind": "unknown", "text": INSTRUCTION, "evidence_quotes": [INSTRUCTION],
                      "context_basis": "unresolved", "context_evidence": [PARENT]}
        parse = AsyncMock(return_value=self.response([{"fact_index": 0, "instruction_scope": unresolved}]))
        self.extractor.client.chat.completions.parse = parse
        result, metrics = await self.extractor.supplement_instruction_context(self.value, self.src)
        self.assertEqual(metrics["status"], "completed")
        self.assertEqual(metrics["scope_enrichment_status"], "unknown")
        self.assertEqual(result.facts[0].instruction_scope.context_basis, "unresolved")
        self.assertEqual(self.value.model_dump(), self.before)

    async def test_reordered_response_keeps_full_original_fact_order_and_fields(self):
        src = source(PARENT + "\n" + SEPARATE)
        value = self.value.model_copy(deep=True)
        value.facts.append(fact(SEPARATE, activity_name="Independent help", instruction_scope=None))
        self.extractor.client.chat.completions.parse = AsyncMock(return_value=self.response([
            {"fact_index": 1, "instruction_scope": conditional_scope()},
            {"fact_index": 0, "instruction_scope": bounded_scope()}]))
        result, _ = await self.extractor.supplement_instruction_context(value, src)
        self.assertEqual([row.text for row in result.facts], [INSTRUCTION, SEPARATE])
        for left, right in zip(value.facts, result.facts):
            self.assertEqual(left.model_dump(exclude={"instruction_scope", "scope_transition"}),
                             right.model_dump(exclude={"instruction_scope", "scope_transition"}))
        self.assertEqual(result.facts[1].instruction_scope.context_basis, "standalone_condition")

    async def test_bad_indices_and_provider_failure_never_save_candidate_or_modify_input(self):
        for rows in ([], [{"fact_index": 1}], [{"fact_index": 0}, {"fact_index": 0}]):
            self.extractor.client.chat.completions.parse = AsyncMock(return_value=self.response(rows))
            with self.subTest(rows=rows), self.assertRaises(ExtractionError):
                await self.extractor.supplement_instruction_context(self.value, self.src)
            self.assertEqual(self.extractor.client.chat.completions.parse.await_count, 3)
            self.assertIsNone(self.store.get_cached(self.extractor.instruction_context_cache_key(self.value, self.src)))
            self.assertEqual(self.value.model_dump(), self.before)
        self.extractor.client.chat.completions.parse = AsyncMock(side_effect=RuntimeError("offline provider failure"))
        with self.assertRaises(ExtractionError):
            await self.extractor.supplement_instruction_context(self.value, self.src)
        self.assertIsNone(self.store.get_cached(self.extractor.instruction_context_cache_key(self.value, self.src)))
        self.assertEqual(self.store.get_cached(self.old_key)["extraction"], self.before)

    async def test_corrupt_cache_cannot_rewrite_report_actions_or_clinical_content(self):
        key = self.extractor.instruction_context_cache_key(self.value, self.src)
        for field, replacement in (("report_events", []), ("report_events_verified", False),
                                   ("patient_text", "Changed patient instruction"), ("text", "Changed medical claim")):
            changed = deepcopy(self.before)
            changed["facts"][0][field] = replacement
            self.store.put_cached(key, changed, {"scope_context_version": SCOPE_CONTEXT_VERSION})
            with self.subTest(field=field), self.assertRaises(ExtractionError):
                await self.extractor.supplement_instruction_context(self.value, self.src)
            self.assertEqual(self.value.model_dump(), self.before)

    async def test_distinct_approved_wording_or_source_cannot_share_context_cache(self):
        key = self.extractor.instruction_context_cache_key(self.value, self.src)
        changed = self.value.model_copy(deep=True)
        changed.facts[0].patient_text = "A different approved wording."
        self.assertNotEqual(key, self.extractor.instruction_context_cache_key(changed, self.src))
        self.assertNotEqual(key, self.extractor.instruction_context_cache_key(self.value, source(PARENT + "\nAdditional context.")))

    async def test_legacy_cache_upgrade_keeps_stage_metadata_when_model_returns_no_transition(self):
        stage_text = "The procedure was completed."
        src = source(PARENT + "\n" + stage_text)
        value = self.value.model_copy(deep=True)
        transition = ScopeTransition(kind="stage_reached", scope_kind="event", text=stage_text,
                                     evidence_quotes=[stage_text])
        value.facts.append(Fact(fact_type="procedure", activity_type="procedure", activity_name="Short procedure",
            care_track="diabetes", phase="treatment", status="completed", text=stage_text,
            evidence_quotes=[stage_text], patient_action=False, scope_transition=transition))
        old_key = self.extractor.cache_key(src, prompt_version="source-facts-2.2", schema_version="facts-2.0")
        self.store.put_cached(old_key, value.model_dump(), {"legacy": True})
        parsed = SourceScopeSupplement.model_validate({"facts": [
            {"fact_index": 0, "instruction_scope": bounded_scope(), "scope_transition": None},
            {"fact_index": 1, "instruction_scope": None, "scope_transition": None},
        ]})
        response = SimpleNamespace(model="offline-model", usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed))])
        parse = AsyncMock(return_value=response)
        self.extractor.client.chat.completions.parse = parse

        upgraded, usage = await self.extractor._extract_facts(src)

        self.assertTrue(usage["legacy_cache_hit"])
        self.assertFalse(usage.get("scope_metadata_warnings"), usage.get("scope_metadata_warnings"))
        self.assertEqual(usage["cache_key"], self.extractor.cache_key(src))
        self.assertEqual(upgraded.facts[1].scope_transition.model_dump(), transition.model_dump())
        self.assertEqual(upgraded.facts[1].text, stage_text)
        self.assertEqual(upgraded.facts[0].instruction_scope.context_basis, "bounded",
                         f"scope={upgraded.facts[0].instruction_scope.model_dump()} usage={usage}")
        self.assertEqual(parse.await_count, 1)
        self.assertIs(parse.await_args.kwargs["response_format"], SourceScopeSupplement)
        self.assertIn("scope_transition", parse.await_args.kwargs["messages"][0]["content"])
        material = json.loads(parse.await_args.kwargs["messages"][1]["content"])
        self.assertEqual(len(material["existing_facts"]), 2)

    async def test_complete_populated_context_is_rechecked_and_concurrent_outputs_are_independent(self):
        value = self.value.model_copy(deep=True)
        value.facts[0].instruction_scope = InstructionScope.model_validate(bounded_scope())
        gate = asyncio.Event()
        async def respond(**kwargs):
            await gate.wait()
            return self.response([{"fact_index": 0, "instruction_scope": bounded_scope()}])
        parse = AsyncMock(side_effect=respond)
        self.extractor.client.chat.completions.parse = parse
        first = asyncio.create_task(self.extractor.supplement_instruction_context(value, self.src))
        second = asyncio.create_task(self.extractor.supplement_instruction_context(value, self.src))
        await asyncio.sleep(0)
        gate.set()
        (left, _), (right, _) = await asyncio.gather(first, second)
        self.assertEqual(parse.await_count, 1)
        left.facts[0].instruction_scope.context_evidence.append("A caller's mutation.")
        self.assertEqual(right.facts[0].instruction_scope.context_evidence, [PARENT])
        self.assertEqual(value.facts[0].instruction_scope.context_evidence, [PARENT])

    async def test_missing_api_configuration_does_not_change_existing_scope(self):
        self.extractor.settings = Settings("https://offline.invalid/v1", "", "offline-model", Path(":memory:"))
        parse = AsyncMock(side_effect=AssertionError("No provider call permitted"))
        self.extractor.client.chat.completions.parse = parse
        with self.assertRaises(ExtractionError):
            await self.extractor.supplement_instruction_context(self.value, self.src)
        parse.assert_not_awaited()
        self.assertEqual(self.value.model_dump(), self.before)


if __name__ == "__main__":
    unittest.main()
