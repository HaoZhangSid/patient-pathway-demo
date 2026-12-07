"""独立边界反例：新模型未核上下文不得被后续来源整理重新升为当前任务。"""
from copy import deepcopy
import json
from hashlib import sha256
import unittest

from pathway_generator.extraction import prepare_extraction, validate_extraction, _validate_scope_metadata
from pathway_generator.fact_identity import bind_source_facts
from pathway_generator.models import Extraction, InstructionScope
from pathway_generator.projection import build_pathway
from pathway_generator.presentation import add_care_steps
from pathway_generator.source_coverage import fact_digest
from test_home_plan_scope import source, fact, QUOTE


SNAPSHOT = {"snapshot_id": "offline", "links": {"version": "offline", "catalogId": "offline",
    "sources": [], "entries": []}, "explanations": {"version": "offline", "catalogId": "offline",
    "sources": [], "entries": []}}


class InstructionBoundaryChallengeTests(unittest.TestCase):
    def test_new_unresolved_home_plan_survives_prepare_and_complete_projection(self):
        invalid = {"kind": "ongoing", "text": QUOTE, "evidence_quotes": [QUOTE],
            "context_basis": "standalone_ongoing", "context_evidence": ["An unrelated paragraph."]}
        for metadata in (None, invalid):
            with self.subTest(metadata=metadata):
                src = source()
                value = Extraction(document_kind="Clinical note", title="Home plan", facts=[fact(
                    instruction_scope=metadata, responsible_party="patient", responsibility_text=QUOTE)])
                validated = validate_extraction(value, src, require_scope_context=True, scope_warnings=[])
                before = validated.facts[0].instruction_scope.model_dump()
                self.assertEqual(before["context_basis"], "unresolved")
                prepared = prepare_extraction(validated, src)
                self.assertEqual(prepared.facts[0].instruction_scope.model_dump(), before)
                bound = bind_source_facts(prepared, src, src.authoredAt)
                view = build_pathway("p", bound, [src], as_of=src.authoredAt,
                    version=1, knowledge_snapshot=SNAPSHOT)
                add_care_steps(view, SNAPSHOT)
                self.assertEqual(view["next_actions"], [])
                self.assertEqual(view["patient_summary"]["today"], [])
                self.assertIsNone(view["patient_summary"]["primary_next_action"])
                activity = next(a for t in view["tracks"] for a in t["activities"])
                self.assertEqual(activity["instruction_applicability"][bound[0].fact_id]["state"], "unknown")

    def test_legacy_missing_context_keeps_exact_serialized_shape_and_digest(self):
        src = source(content="Assessment: " + QUOTE)
        value = Extraction(document_kind="Clinical note", title="Legacy record", facts=[fact()])
        value = validate_extraction(value, src)
        old = bind_source_facts(value, src, src.authoredAt)[0].model_dump(mode="json")
        self.assertIsNone(old["instruction_scope"])
        bound = bind_source_facts(validate_extraction(value, src), src, src.authoredAt)[0]
        self.assertEqual(bound.model_dump(mode="json"), old)
        # 旧发布里还没有 patient_use 字段；新格式把未指定用途写成 None，旧清单的指纹不含这个键。
        clinical = {key: val for key, val in old.items()
            if key not in {"patient_title", "patient_text", "responsible_party", "responsibility_text",
                           "judgment_review"}
            and not (key == "patient_use" and val is None)}
        old_digest = sha256(json.dumps(clinical, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        self.assertEqual(fact_digest(bound), old_digest)

    def test_legacy_unknown_home_plan_still_recovers_episode_without_new_context_fields(self):
        src = source()
        value = Extraction(document_kind="Clinical note", title="Legacy home plan", facts=[fact()])
        prepared = prepare_extraction(validate_extraction(value, src), src)
        scope = prepared.facts[0].instruction_scope.model_dump()
        self.assertEqual(scope["kind"], "episode")
        self.assertNotIn("context_basis", scope)
        self.assertNotIn("context_evidence", scope)

    def test_exact_midnight_and_noon_are_clock_evidence_without_inventing_date_only_clocks(self):
        for boundary, word in (("2026-06-03T00:00:00+03:00", "midnight"),
                ("2026-06-03T12:00:00+03:00", "noon"), ("2026-12-03T00:00:00+02:00", "midnight"),
                ("2026-12-03T12:00:00+02:00", "noon"), ("2026-06-03", "the procedure date")):
            with self.subTest(boundary=boundary):
                text = "For this procedure, the recorded fasting instruction starts from " + word + "."
                src = source(content=text)
                row = fact(text=text, instruction_scope=InstructionScope(kind="event", text=text, stage="For this procedure",
                    starts_at=boundary, evidence_quotes=[text], context_basis="bounded", context_evidence=[text]))
                _validate_scope_metadata(0, row, src, require_context=True)
                self.assertEqual(row.instruction_scope.starts_at, boundary)

    def test_named_clocks_do_not_authorize_other_hours_seconds_or_wrong_summer_offset(self):
        examples = (("2026-06-03T00:01:00+03:00", "midnight"),
            ("2026-06-03T00:00:01+03:00", "midnight"),
            ("2026-06-03T12:30:00+03:00", "noon"),
            ("2026-06-03T00:00:00+03:00", "midnightish"),
            ("2026-06-03T12:00:00+03:00", "noonish"),
            ("2026-06-03T00:00:00+02:00", "midnight"),
            ("2026-12-03T12:00:00+03:00", "noon"))
        for boundary, word in examples:
            with self.subTest(boundary=boundary, word=word):
                text = "For this procedure, the recorded fasting instruction starts from " + word + "."
                src = source(content=text)
                row = fact(text=text, instruction_scope=InstructionScope(kind="event", text=text, stage="For this procedure",
                    starts_at=boundary, evidence_quotes=[text], context_basis="bounded", context_evidence=[text]))
                with self.assertRaises(ValueError):
                    _validate_scope_metadata(0, row, src, require_context=True)

    def test_calendar_start_cannot_replace_the_parent_event(self):
        text = "For this observation, record the score from noon."
        src = source(content=text)
        scope = InstructionScope(kind="time_window", text=text, starts_at="2026-06-03T12:00:00+03:00",
            evidence_quotes=[text], context_basis="bounded", context_evidence=[text])
        row = fact(text=text, instruction_scope=scope)
        with self.assertRaisesRegex(ValueError, "calendar end"):
            _validate_scope_metadata(0, row, src, require_context=True)
        warnings = []
        value = validate_extraction(Extraction(document_kind="Order", title="Observation", facts=[row]),
            src, require_scope_context=True, scope_warnings=warnings)
        self.assertTrue(warnings)
        self.assertEqual(value.facts[0].instruction_scope.context_basis, "unresolved")
        scope.kind, scope.stage = "event", "For this observation"
        row.instruction_scope = scope
        _validate_scope_metadata(0, row, src, require_context=True)
        scope.stage = None
        with self.assertRaisesRegex(ValueError, "parent context"):
            _validate_scope_metadata(0, row, src, require_context=True)

    def test_calendar_end_or_explicit_continuing_plan_keeps_its_own_evidence(self):
        text = "Record the score from noon until 14:00."
        src = source(content=text)
        row = fact(text=text, instruction_scope=InstructionScope(kind="time_window", text=text,
            starts_at="2026-06-03T12:00:00+03:00", ends_at="2026-06-03T14:00:00+03:00",
            evidence_quotes=[text], context_basis="bounded", context_evidence=[text]))
        _validate_scope_metadata(0, row, src, require_context=True)
        text = "Continue the recorded home plan from noon."
        src = source(content=text)
        row = fact(text=text, instruction_scope=InstructionScope(kind="ongoing", text=text,
            starts_at="2026-06-03T12:00:00+03:00", evidence_quotes=[text],
            context_basis="standalone_ongoing", context_evidence=[text]))
        _validate_scope_metadata(0, row, src, require_context=True)


if __name__ == "__main__":
    unittest.main()
