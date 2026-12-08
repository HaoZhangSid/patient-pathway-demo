import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from pydantic import ValidationError

from pathway_generator.cases import load_cases
from pathway_generator.config import Settings
from pathway_generator.extraction import (
    Extractor, ExtractionError, apply_preparation_segmentation,
    _validate_preparation_segmentation,
    structured_extraction,
)
from pathway_generator.event_wording import build_patient_copy_draft
from pathway_generator.fact_identity import bind_source_facts
from pathway_generator.models import PreparationScopeBoundary, PreparationSegment, PreparationSegmentation
from pathway_generator.preparation_review import PreparationReview, PreparationReviewIssue
from pathway_generator.patient_events import build_patient_content_draft
from pathway_generator.instruction_applicability import (
    annotate_applicability, fact_is_conditional_patient_task, fact_is_current_patient_task, recorded_patient_item,
)
from pathway_generator.store import Store
from preparation_role_expectations import PREPARATION_ROLE_EXPECTATIONS


class StructuredPreparationTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def scope(source, quote, *, condition=None, stage=None, end_condition=None):
        values = {"condition": condition, "stage": stage, "end_condition": end_condition}
        evidence_quotes = list(dict.fromkeys(value for value in values.values() if value))
        if not evidence_quotes:
            return None
        return PreparationScopeBoundary(**values, evidence_quotes=evidence_quotes)

    async def asyncSetUp(self):
        self.store = Store(":memory:")
        self.extractor = Extractor(
            Settings("https://example.invalid/v1", "test-key", "gpt-test", Path(":memory:")), self.store)
        await self.extractor.client.close()

    async def asyncTearDown(self):
        await self.extractor.close()
        self.store.close()

    def fake_client(self, parsed=None, error=None, *, reviews=None, review_error=None):
        calls = []
        answers = list(parsed) if isinstance(parsed, list) else None
        review_answers = list(reviews or [])

        async def parse(**kwargs):
            calls.append(kwargs)
            if error:
                raise error
            if kwargs["response_format"] is PreparationReview:
                if review_error:
                    raise review_error
                answer = review_answers.pop(0) if review_answers else PreparationReview(issues=[])
            else:
                answer = answers.pop(0) if answers else parsed
            response = SimpleNamespace(
                model="gpt-test", usage=None,
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=answer))])
            return response

        async def close():
            pass

        self.extractor.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)), close=close)
        return calls

    def source(self, key):
        for case in load_cases().values():
            if key in case.records:
                return case.records[key]
        raise KeyError(key)

    def test_structured_booking_keeps_preparation_in_its_own_fact(self):
        source = self.source("arr-flu-physician-original")
        content = source.sourcePayload["content"]
        preparation = source.sourcePayload["preparation"]

        extraction = structured_extraction(source)

        appointment = extraction.facts[0]
        self.assertEqual(appointment.text, content.replace(preparation, "").strip())
        self.assertEqual(appointment.evidence_quotes, [content])
        self.assertEqual(extraction.facts[1].text, preparation)
        self.assertNotIn("bring identification", appointment.text)
        self.assertIn("no fasting", extraction.facts[1].text)

    def test_fulfilled_booking_scope_uses_source_evidence_not_composed_fact_text(self):
        source = self.source("arr-flu-physician-fulfilled")
        # 保留的已完成预约里没有“准备说明夹在正文中间”的原文；这里把流感看医生预约的准备说明
        # 接在预约句后面构造这种情况，只检验范围引文的取法，不改病例数据。
        payload = dict(source.sourcePayload)
        booking, marker, completion = payload["content"].partition("\nCompletion record:")
        self.assertTrue(marker)
        payload["content"] = booking + " " + payload["preparation"] + marker + completion
        source = source.model_copy(update={"sourcePayload": payload})
        content = source.sourcePayload["content"]
        preparation = source.sourcePayload["preparation"]

        extraction = structured_extraction(source)

        appointment, preparation_fact = extraction.facts
        start = content.index(preparation)
        expected_text = (content[:start].rstrip() + " " + content[start + len(preparation):].lstrip()).strip()
        expected_scope_quote = content[:start].strip()
        self.assertEqual(appointment.text, expected_text)
        self.assertNotIn(preparation, appointment.text)
        self.assertEqual(appointment.instruction_scope.text, expected_scope_quote)
        self.assertEqual(appointment.instruction_scope.evidence_quotes,
                         [expected_scope_quote, source.sourcePayload["arrangementId"]])
        self.assertEqual(preparation_fact.instruction_scope.text, preparation)
        self.assertEqual(preparation_fact.instruction_scope.evidence_quotes,
                         [preparation, source.sourcePayload["arrangementId"]])

    async def test_full_arrangement_preparation_is_segmented_by_owner(self):
        source = self.source("arr-t1d-daily-initial-original")
        preparation = source.sourcePayload["preparation"]
        patient_clause = "Do not soak the wound."
        split = preparation.index(patient_clause)
        care_team_clause = preparation[:split]
        patient_quote = preparation[split:]
        result = PreparationSegmentation(segments=[
            PreparationSegment(evidence_quote=care_team_clause,
                               responsible_party="care_team",
                               use="detail"),
            PreparationSegment(evidence_quote=patient_quote,
                               responsible_party="patient",
                               use="action", scope_boundary=self.scope(source, patient_quote)),
        ])
        calls = self.fake_client(result)

        extraction, metrics = await self.extractor.extract(source, "patient-1")

        self.assertEqual(len(calls), 2)

        self.assertIs(calls[0]["response_format"], PreparationSegmentation)
        self.assertIs(calls[1]["response_format"], PreparationReview)
        self.assertEqual(metrics["model_calls"], 2)
        prep = [fact for fact in extraction.facts if fact.fact_type == "instruction"]
        self.assertEqual([fact.text for fact in prep], [care_team_clause, patient_quote])
        self.assertEqual([(fact.responsible_party, fact.patient_use, fact.patient_action) for fact in prep], [
            ("care_team", "detail", False), ("patient", "action", True)])
        self.assertTrue(all(fact.explicit_id == "t1d-daily-initial" for fact in prep))
        self.assertEqual(metrics["preparation_segmentation"]["status"], "completed")
        self.assertEqual(metrics["preparation_segmentation"]["segment_count"], 2)
        self.assertNotIn(preparation, [fact.text for fact in prep])

        bound = bind_source_facts(extraction, source, source.authoredAt)
        content = build_patient_content_draft("patient-1", bound, [source], cutoff=source.clinicalTime)
        event = next(iter(content.events_by_id.values()))
        copy = build_patient_copy_draft(event, bound, content.fact_uses, cutoff=source.clinicalTime)
        action_fact_ids = {fact_id for action in copy.actions for fact_id in action.fact_ids}
        claim_fact_ids = {fact_id for claim in copy.claims for fact_id in claim.fact_ids}
        staff_fact = next(fact for fact in bound if fact.patient_use == "detail")
        patient_fact = next(fact for fact in bound if fact.patient_use == "action")
        self.assertIn(staff_fact.fact_id, claim_fact_ids)
        self.assertNotIn(staff_fact.fact_id, action_fact_ids)
        self.assertIn(patient_fact.fact_id, action_fact_ids)
        activity = {"id": "daily-care", "facts": [fact.model_dump(mode="json") for fact in bound]}
        annotate_applicability([activity], source.authoredAt, {source.key: {
            **source.sourcePayload, "source_identity": list(source.identity.token()),
            "source_revision": source.revisionId, "authored_at": source.authoredAt,
            "operation": source.operation}})
        patient_row = next(row for row in activity["facts"] if row["patient_use"] == "action")
        self.assertTrue(fact_is_current_patient_task(
            patient_row, activity["instruction_applicability"][patient_row["fact_id"]]))

        cached, cache_metrics = await self.extractor.extract(source, "patient-1")
        self.assertTrue(cache_metrics["cache_hit"])
        self.assertEqual([fact.text for fact in cached.facts if fact.fact_type == "instruction"],
                         [care_team_clause, patient_quote])
        self.assertEqual(len(calls), 2)


    def test_representative_mixed_preparations_preserve_distinct_responsibilities(self):
        examples = [
            ("arr-t1d-mri-original", [
                ("Ward staff will arrange wheelchair transfer", "care_team", "Ward staff", "waiting"),
                ("the patient is not to walk on the wound to reach imaging.", "patient", "the patient", "action"),
                ("This is a non-contrast foot study", "unknown", None, "detail"),
                ("The radiographer will complete the standard metal and implant safety questionnaire before entry;", "care_team", "The radiographer", "detail"),
                ("report any implant or metal exposure to the radiographer.", "patient", "report any implant or metal exposure", "action"),
            ]),
            ("arr-t1d-ed-referral-original", [
                ("the spouse agreed to drive the patient directly to the receiving emergency department.", "caregiver", "the spouse", "detail"),
                ("The referral and current medication information were sent ahead.", "care_team", "were sent", "detail"),
            ]),
            ("arr-flu-follow-up-original", [
                ("The nurse follow-up call was booked for 10 February between 10:00 and 11:00;", "care_team", "The nurse follow-up call", "waiting"),
                ("the patient confirmed her preferred telephone contact.", "patient", "the patient confirmed", "detail"),
                ("No travel or fasting is needed.", "patient", "No travel or fasting", "detail"),
                ("If no call arrives by 11:00, request a health-centre nurse callback through this care record.", "patient", "request a health-centre nurse callback", "action"),
            ]),
            ("arr-t1d-urgent-assessment-original", [
                ("The nurse asked the patient to bring her medication list, pump and glucose-meter supplies and the shoes she had been wearing;", "patient", "The nurse asked the patient to bring", "action"),
                ("no fasting was requested for the urgent foot assessment.", "unknown", None, "detail"),
            ]),
        ]

        for key, clauses in examples:
            with self.subTest(source=key):
                source = self.source(key)
                original = source.sourcePayload["preparation"]
                starts = [original.index(phrase) for phrase, *_ in clauses]
                segments = []
                for index, (phrase, party, _, use) in enumerate(clauses):
                    end = starts[index + 1] if index + 1 < len(starts) else len(original)
                    segment_text = original[(0 if index == 0 else starts[index]):end]
                    segments.append(PreparationSegment(evidence_quote=segment_text,
                        responsible_party=party, use=use,
                        scope_boundary=(self.scope(source, segment_text,
                            condition="If no call arrives by 11:00" if phrase.startswith("If no call") else None)
                            if use == "action" else None)))
                segmentation = PreparationSegmentation(segments=segments)
                _validate_preparation_segmentation(segmentation, original)
                extraction = structured_extraction(source)
                segmented = __import__("pathway_generator.extraction", fromlist=["apply_preparation_segmentation"]).apply_preparation_segmentation(
                    extraction, source, segmentation)
                instructions = [fact for fact in segmented.facts if fact.fact_type == "instruction"]
                self.assertEqual("".join(fact.text for fact in instructions), original)
                for phrase, party, _, use in clauses:
                    fact = next(item for item in instructions if phrase in item.text)
                    self.assertEqual((fact.responsible_party, fact.patient_use, fact.patient_action),
                                     (party, use, use == "action" and party == "patient"))

    async def test_surgery_preparation_keeps_procedure_stage_and_water_permission_as_detail(self):
        source = self.source("arr-t1d-surgery-original")
        expected = PREPARATION_ROLE_EXPECTATIONS[source.key]
        candidate = self.expected_segments(expected, source)
        calls = self.fake_client(candidate)

        extraction, metrics = await self.extractor.extract(source, "patient-1")

        instructions = [fact for fact in extraction.facts if fact.fact_type == "instruction"]
        self.assertEqual(len(instructions), 2)
        fasting, water = instructions
        self.assertEqual((fasting.patient_use, fasting.responsible_party, fasting.patient_action),
                         ("action", "patient", True))
        self.assertEqual(fasting.instruction_scope.stage, "For the planned procedure tomorrow morning")
        self.assertIn("no solid food is allowed from midnight", fasting.text)
        self.assertEqual((water.patient_use, water.responsible_party, water.patient_action),
                         ("detail", "unknown", False))
        self.assertIn("clear water is allowed until 07:30", water.text)
        self.assertEqual("".join(segment.evidence_quote for segment in candidate.segments),
                         source.sourcePayload["preparation"])
        self.assertEqual("".join(fact.text for fact in instructions),
                         source.sourcePayload["preparation"])
        self.assertEqual([call["response_format"] for call in calls],
                         [PreparationSegmentation, PreparationReview])
        self.assertEqual(metrics["preparation_segmentation"]["status"], "completed")

    async def test_surgery_action_without_explicit_stage_is_rejected_before_semantic_review(self):
        source = self.source("arr-t1d-surgery-original")
        expected = PREPARATION_ROLE_EXPECTATIONS[source.key]
        correct = self.expected_segments(expected, source)
        missing = correct.model_copy(deep=True)
        short = correct.model_copy(deep=True)
        fasting_missing = next(segment for segment in missing.segments if segment.use == "action")
        fasting_short = next(segment for segment in short.segments if segment.use == "action")
        fasting_missing.scope_boundary = None
        fasting_short.scope_boundary.stage = "For the planned procedure"
        fasting_short.scope_boundary.evidence_quotes = ["For the planned procedure"]
        calls = self.fake_client([missing, short, correct])

        extraction, metrics = await self.extractor.extract(source, "patient-1")

        self.assertEqual([call["response_format"] for call in calls], [
            PreparationSegmentation, PreparationSegmentation,
            PreparationSegmentation, PreparationReview,
        ])
        for retry_call in calls[1:3]:
            self.assertIn("scope_boundary.stage must exactly preserve this complete source stage",
                          retry_call["messages"][-1]["content"])
            self.assertIn("For the planned procedure tomorrow morning", retry_call["messages"][-1]["content"])
        instruction = next(fact for fact in extraction.facts
                           if fact.fact_type == "instruction" and fact.patient_use == "action")
        self.assertEqual(instruction.instruction_scope.stage,
                         "For the planned procedure tomorrow morning")
        self.assertEqual(metrics["preparation_segmentation"]["attempts"], 3)

    async def test_clear_water_permission_as_action_is_rejected_by_semantic_review(self):
        source = self.source("arr-t1d-surgery-original")
        expected = PREPARATION_ROLE_EXPECTATIONS[source.key]
        correct = self.expected_segments(expected, source)
        original = source.sourcePayload["preparation"]
        water_as_action = PreparationSegmentation(segments=[PreparationSegment(
            evidence_quote=original,
            responsible_party="patient",
            use="action",
            scope_boundary=self.scope(
                source, original,
                stage="For the planned procedure tomorrow morning"),
        )])
        issue = PreparationReview(issues=[PreparationReviewIssue(
            evidence_quote="clear water is allowed until 07:30",
            reason="This is a permission describing what is allowed, not a patient task or restriction.")])
        calls = self.fake_client([water_as_action, correct], reviews=[issue])

        extraction, metrics = await self.extractor.extract(source, "patient-1")

        self.assertEqual([call["response_format"] for call in calls], [
            PreparationSegmentation, PreparationReview,
            PreparationSegmentation, PreparationReview,
        ])
        review_prompt = calls[1]["messages"][0]["content"]
        self.assertIn("clear water is allowed until 07:30", review_prompt)
        self.assertIn("is detail, not a task or restriction", review_prompt)
        self.assertIn("no solid food is allowed from midnight", review_prompt)
        self.assertIn("is an action", review_prompt)
        self.assertIn("permission describing what is allowed", calls[2]["messages"][-1]["content"])
        water_fact = next(fact for fact in extraction.facts
                          if fact.fact_type == "instruction" and "clear water" in fact.text)
        self.assertEqual((water_fact.patient_use, water_fact.patient_action), ("detail", False))
        self.assertEqual(metrics["preparation_segmentation"]["attempts"], 2)

    async def test_contact_meanings_do_not_conflict_with_a_keyword_whitelist(self):
        examples = [
            ("Wait for the nurse follow-up call between 12:00 and 14:00.", "care_team", "waiting"),
            ("Ask the nurse about the follow-up call.", "patient", "action"),
            ("The nurse follow-up call has been completed.", "care_team", "detail"),
            ("Wait in reception until the nurse calls you.", "patient", "action"),
            ("If the nurse follow-up call has not arrived by 11:00, request a callback.", "patient", "action"),
            ("Follow-up booking: The wound clinic booked an appointment for 10 October.", "care_team", "detail"),
            ("Then follow your diabetes care plan.", "patient", "action"),
        ]
        for text, party, use in examples:
            with self.subTest(text=text):
                source = self.source("arr-flu-follow-up-original").model_copy(deep=True)
                source.sourcePayload.update(preparation=text, content=text)
                result = PreparationSegmentation(segments=[PreparationSegment(
                    evidence_quote=text, responsible_party=party, use=use,
                    scope_boundary=(self.scope(source, text,
                        condition="If the nurse follow-up call has not arrived by 11:00" if text.startswith("If") else None)
                        if use == "action" else None))])
                calls = self.fake_client(result)
                extraction, metrics = await self.extractor._segment_structured_preparation(
                    structured_extraction(source), source, "patient-1")
                instruction = next(fact for fact in extraction.facts if fact.fact_type == "instruction")
                self.assertEqual((instruction.responsible_party, instruction.patient_use), (party, use))
                self.assertEqual(instruction.patient_action, use == "action")
                self.assertEqual(metrics["model_calls"], 2)
                self.assertEqual(len(calls), 2)
                bound = bind_source_facts(extraction, source, source.authoredAt)
                content = build_patient_content_draft("patient-1", bound, [source], cutoff=source.authoredAt)
                assigned = next(row for row in content.fact_uses if row.fact_id == next(
                    fact.fact_id for fact in bound if fact.patient_use == use))
                self.assertEqual(assigned.uses, [use])

    def test_conditional_callback_request_is_a_patient_instruction(self):
        text = "If no call arrives by 11:00, request a health-centre nurse callback through this care record."
        segmentation = PreparationSegmentation(segments=[PreparationSegment(
            evidence_quote=text, responsible_party="patient", use="action")])
        _validate_preparation_segmentation(segmentation, text)

        staff_text = "If the wound is superficial, community nurses may reduce dressing frequency."
        staff_segmentation = PreparationSegmentation(segments=[PreparationSegment(
            evidence_quote=staff_text, responsible_party="care_team", use="detail")])
        _validate_preparation_segmentation(staff_segmentation, staff_text)

        restriction = "The patient was told not to resume prolonged-standing catering duties before reassessment."
        restriction_segmentation = PreparationSegmentation(segments=[PreparationSegment(
            evidence_quote=restriction, responsible_party="patient", use="action")])
        _validate_preparation_segmentation(restriction_segmentation, restriction)
    async def test_model_failure_retries_and_never_caches_unsplit_paragraph(self):
        source = self.source("arr-t1d-urgent-assessment-original")
        calls = self.fake_client(error=RuntimeError("provider unavailable"))

        with self.assertRaisesRegex(ExtractionError, "not added to a new review candidate"):
            await self.extractor.extract(source, "patient-1")

        self.assertEqual(len(calls), 3)
        self.assertIsNone(self.store.get_cached(self.extractor.cache_key(source)))
        self.assertEqual([row["status"] for row in self.store.get_calls()
                          if row.get("mode") == "preparation_segmentation"], ["failed", "failed", "failed"])

    async def test_older_structured_cache_is_not_reused_after_segmentation_version_change(self):
        source = self.source("arr-t1d-urgent-assessment-original")
        current_key = self.extractor.cache_key(source)
        # The current key contains the new segmentation version. Simulate the
        # previous structured cache key without that version field.
        material = {
            "model": self.extractor.settings.model,
            "provider": self.extractor.settings.api_base_url,
            "prompt": "source-facts-2.7", "schema": "facts-2.3",
            "material": __import__("pathway_generator.extraction", fromlist=["source_material"]).source_material(source),
            "structured_version": "structured-1.5",
            "preparation_segmentation_version": "arrangement-preparation-4",
        }
        from hashlib import sha256
        from pathway_generator.extraction import canonical
        legacy_key = sha256(canonical(material).encode()).hexdigest()
        self.store.put_cached(legacy_key, {"facts": []})
        self.assertNotEqual(current_key, legacy_key)
        self.assertEqual(self.extractor._cached_entry(source), (None, None))

    def test_incomplete_or_misassigned_segmentation_is_rejected(self):
        text = "The clinic will call you. Do not soak the wound."
        invalid = [
            PreparationSegmentation(segments=[PreparationSegment(
                evidence_quote="The clinic will call you.", responsible_party="care_team", use="waiting")]),
            PreparationSegmentation(segments=[PreparationSegment(
                evidence_quote="The clinic will call you. ", responsible_party="care_team", use="action"), PreparationSegment(
                evidence_quote="Do not soak the wound.", responsible_party="patient", use="action")]),
            PreparationSegmentation(segments=[PreparationSegment(
                evidence_quote=text, responsible_party="patient", use="waiting")]),
        ]
        for segmentation in invalid:
            with self.subTest(segmentation=segmentation):
                with self.assertRaises(ValueError):
                    _validate_preparation_segmentation(segmentation, text)

    async def test_semantic_review_rejects_hidden_tasks_before_any_cache_is_written(self):
        source = self.source("arr-flu-follow-up-original")
        original = source.sourcePayload["preparation"]
        hidden = PreparationSegmentation(segments=[PreparationSegment(
            evidence_quote=original, responsible_party="unknown", use="detail")])
        issue = PreparationReview(issues=[PreparationReviewIssue(
            evidence_quote="If no call arrives by 11:00, request a health-centre nurse callback through this care record.",
            reason="The patient callback request was hidden as detail instead of a conditional patient action.")])
        calls = self.fake_client(hidden, reviews=[issue, issue])
        with self.assertRaisesRegex(ExtractionError, "not added to a new review candidate"):
            await self.extractor.extract(source, "patient-1")
        self.assertEqual(len(calls), 4)
        self.assertEqual([call["response_format"] for call in calls],
                         [PreparationSegmentation, PreparationReview] * 2)
        self.assertIn("callback request was hidden", calls[2]["messages"][-1]["content"])
        self.assertIsNone(self.store.get_cached(self.extractor.cache_key(source)))
        reviews = [call for call in self.store.get_calls() if call.get("mode") == "preparation_semantic_review"]
        self.assertEqual([call["status"] for call in reviews], ["failed", "failed"])

    async def test_structural_failure_does_not_consume_mixed_action_detail_repair(self):
        source = self.source("arr-flu-physician-original")
        expected = PREPARATION_ROLE_EXPECTATIONS[source.key]
        corrected = self.expected_segments(expected, source)
        partial = corrected.model_copy(deep=True)
        partial.segments[-1].evidence_quote = partial.segments[-1].evidence_quote[:-1]
        mixed = PreparationSegmentation(segments=[PreparationSegment(
            evidence_quote=expected.preparation,
            responsible_party="patient",
            use="action",
        )])
        issue = PreparationReview(issues=[PreparationReviewIssue(
            evidence_quote="no fasting was requested.",
            reason="This informational clause must not share a patient-action segment.")])
        calls = self.fake_client(
            [partial, mixed, corrected],
            reviews=[issue, PreparationReview(issues=[])],
        )

        extraction, metrics = await self.extractor.extract(source, "patient-1")

        self.assertEqual([call["response_format"] for call in calls], [
            PreparationSegmentation, PreparationSegmentation, PreparationReview,
            PreparationSegmentation, PreparationReview,
        ])
        self.assertIn("no fasting is needed", calls[3]["messages"][-1]["content"])
        self.assertEqual(metrics["preparation_segmentation"]["attempts"], 3)
        self.assertEqual(metrics["preparation_segmentation"]["review_attempts"], 2)
        self.assertEqual(metrics["preparation_segmentation"]["model_calls"], 5)
        instructions = [fact for fact in extraction.facts if fact.fact_type == "instruction"]
        self.assertEqual([(fact.text, fact.patient_use) for fact in instructions], [
            (corrected.segments[0].evidence_quote, "action"),
            (corrected.segments[1].evidence_quote, "detail"),
        ])
        self.assertIn(instructions[1].responsible_party, expected.clauses[1].parties)
        self.assertNotIn(expected.preparation, [fact.text for fact in instructions])
        self.assertEqual(len(self.store.get_calls()), 5)

    async def test_review_failure_has_no_unreviewed_or_unsplit_fallback(self):
        source = self.source("arr-flu-follow-up-original")
        original = source.sourcePayload["preparation"]
        candidate = PreparationSegmentation(segments=[PreparationSegment(
            evidence_quote=original, responsible_party="unknown", use="detail")])
        calls = self.fake_client(candidate, review_error=RuntimeError("review provider unavailable"))
        with self.assertRaisesRegex(ExtractionError, "review provider unavailable"):
            await self.extractor.extract(source, "patient-1")
        self.assertEqual(len(calls), 4)
        self.assertIsNone(self.store.get_cached(self.extractor.cache_key(source)))

    async def test_real_callback_clause_uses_whole_same_source_context_and_can_be_patient_action(self):
        source = self.source("arr-flu-follow-up-original")
        expected = PREPARATION_ROLE_EXPECTATIONS[source.key]
        candidate = self.expected_segments(expected, source)
        calls = self.fake_client(candidate)
        extraction, metrics = await self.extractor.extract(source, "patient-1")
        callback = next(fact for fact in extraction.facts if "request a health-centre nurse callback" in fact.text
                        and fact.fact_type == "instruction")
        self.assertEqual((callback.responsible_party, callback.patient_use, callback.patient_action),
                         ("patient", "action", True))
        self.assertIn("If no call arrives by 11:00", callback.text)
        self.assertEqual(callback.instruction_scope.condition, "If no call arrives by 11:00")
        bound = bind_source_facts(extraction, source, source.authoredAt)
        activity = {"id": "callback", "facts": [fact.model_dump(mode="json") for fact in bound]}
        annotate_applicability([activity], source.authoredAt, {source.key: {
            **source.sourcePayload, "source_identity": list(source.identity.token()),
            "source_revision": source.revisionId, "authored_at": source.authoredAt,
            "operation": source.operation}})
        callback_row = next(row for row in activity["facts"] if "request a health-centre nurse callback" in row["text"]
                            and row["fact_type"] == "instruction")
        applicability = activity["instruction_applicability"][callback_row["fact_id"]]
        self.assertFalse(fact_is_current_patient_task(callback_row, applicability))
        self.assertTrue(fact_is_conditional_patient_task(callback_row, applicability))
        classification_context = json.loads(calls[0]["messages"][1]["content"])
        reviewed_context = json.loads(calls[1]["messages"][1]["content"])["source_context"]
        self.assertEqual(classification_context, reviewed_context)
        self.assertEqual(classification_context["content"], source.sourcePayload["content"])
        self.assertEqual(classification_context["preparation"], source.sourcePayload["preparation"])
        self.assertNotIn("authorRole", classification_context)
        self.assertEqual(metrics["model_calls"], 2)

    async def test_arrival_clock_is_not_an_instruction_scope_boundary(self):
        source = self.source("arr-t1d-wound-oct17-original")
        expected = PREPARATION_ROLE_EXPECTATIONS["arr-t1d-wound-oct17-original"]
        candidate = self.expected_segments(expected, source)
        issue = PreparationReview(issues=[PreparationReviewIssue(
            evidence_quote="Arrive at 09:50 with the off-loading shoe, medication list and glucose meter",
            reason="The check-in clock is missing from instruction_scope.starts_at.")])
        calls = self.fake_client([candidate, candidate], reviews=[issue, PreparationReview(issues=[])])

        extraction, metrics = await self.extractor.extract(source, "patient-1")

        appointment = next(fact for fact in extraction.facts if fact.fact_type == "appointment")
        check_in = next(fact for fact in extraction.facts
                        if fact.fact_type == "instruction" and "Arrive at 09:50" in fact.text)
        self.assertEqual(appointment.scheduled_start, "2025-10-17T10:00:00+03:00")
        self.assertEqual(appointment.arrival_time, "2025-10-17T09:50:00+03:00")
        self.assertEqual((check_in.patient_use, check_in.responsible_party, check_in.patient_action),
                         ("action", "patient", True))
        self.assertEqual((check_in.instruction_scope.kind, check_in.instruction_scope.reference_id),
                         ("event", "t1d-wound-oct17"))
        self.assertIsNone(check_in.instruction_scope.starts_at)
        self.assertIsNone(check_in.instruction_scope.ends_at)
        self.assertIn("Do not flag an action for omitting an appointment/check-in clock from",
                      calls[1]["messages"][0]["content"])
        retry_guidance = calls[2]["messages"][-1]["content"]
        self.assertIn("Appointment, arrival and check-in clocks belong to the arrangement schedule", retry_guidance)
        review_context = json.loads(calls[1]["messages"][1]["content"])["source_context"]
        self.assertEqual(review_context["scheduledStart"], "2025-10-17T10:00:00+03:00")
        self.assertEqual(review_context["arrivalTime"], "2025-10-17T09:50:00+03:00")
        self.assertEqual((metrics["preparation_segmentation"]["attempts"],
                          metrics["preparation_segmentation"]["status"]), (2, "completed"))

    async def test_explicit_action_boundaries_must_be_source_supported_before_review_or_cache(self):
        source = self.source("arr-t1d-surgery-original")
        expected = PREPARATION_ROLE_EXPECTATIONS[source.key]
        valid = self.expected_segments(expected, source)
        patient_index = next(index for index, segment in enumerate(valid.segments) if segment.use == "action")
        for mutation in ("missing_stage", "partial_stage", "invented_time", "invented_condition"):
            with self.subTest(mutation=mutation):
                candidate = valid.model_copy(deep=True)
                action = candidate.segments[patient_index]
                if mutation == "missing_stage":
                    action.scope_boundary = None
                elif mutation == "partial_stage":
                    action.scope_boundary.stage = "planned procedure tomorrow morning"
                    action.scope_boundary.evidence_quotes = ["planned procedure tomorrow morning"]
                elif mutation == "invented_time":
                    action.scope_boundary.starts_at = "2025-10-06T10:00:00+03:00"
                    action.scope_boundary.evidence_quotes.append("2025-10-06T10:00:00+03:00")
                else:
                    action.scope_boundary.condition = "if the patient has a fever"
                    action.scope_boundary.evidence_quotes.append("if the patient has a fever")
                calls = self.fake_client(candidate)
                with self.assertRaises(ExtractionError) as error:
                    await self.extractor.extract(source, "patient-1")
                self.assertEqual(len(calls), 3)
                self.assertTrue(all(call["response_format"] is PreparationSegmentation for call in calls))
                self.assertEqual(error.exception.metrics["model_calls"], 3)
                self.assertIsNone(self.store.get_cached(self.extractor.cache_key(source)))

    async def test_program_binds_action_parent_to_structured_arrangement_id(self):
        source = self.source("arr-t1d-mri-original")
        original = source.sourcePayload["preparation"]
        action = "report any implant or metal exposure to the radiographer."
        start = original.index(action)
        end = start + len(action)
        self.assertEqual(original[end:], "")
        candidate = PreparationSegmentation(segments=[
            PreparationSegment(evidence_quote=original[:start], responsible_party="care_team", use="detail"),
            PreparationSegment(
                evidence_quote=original[start:end], responsible_party="patient", use="action",
            ),
        ])

        segmented = apply_preparation_segmentation(structured_extraction(source), source, candidate)
        patient_action = next(fact for fact in segmented.facts
                              if fact.fact_type == "instruction" and fact.patient_action)

        self.assertEqual(patient_action.text, action)
        self.assertEqual(patient_action.instruction_scope.reference_id, "t1d-mri")
        self.assertEqual(patient_action.instruction_scope.kind, "event")
        self.assertEqual(patient_action.instruction_scope.evidence_quotes,
                         [action, "t1d-mri"])
        self.assertEqual(patient_action.instruction_scope.context_basis, "bounded")
        details = [fact.text for fact in segmented.facts if fact.fact_type == "instruction"]
        self.assertTrue(any("Ward staff will arrange wheelchair transfer" in text for text in details))
        # 预约本身（按时到场）是患者行动；这里只看准备说明：医护负责的转运不能变成患者行动。
        self.assertFalse(any(fact.fact_type == "instruction" and "Ward staff will arrange" in fact.text and fact.patient_action
                             for fact in segmented.facts))

    def test_preparation_segment_schema_rejects_model_supplied_parent_claims(self):
        with self.assertRaises(ValidationError):
            PreparationSegment.model_validate({
                "evidence_quote": "Ask the ward nurse.",
                "responsible_party": "patient",
                "use": "action",
                "arrangementId": "invented-arrangement",
                "instruction_scope": {"kind": "event", "reference_id": "invented-arrangement"},
            })

    def test_question_subject_is_not_rewritten_as_action_condition(self):
        # 只检验文字规则，不需要病例来源；原句来自旧版病例的病房转运说明。
        original = ("Communication: The ward nurse reviewed the fasting times and the plan for staff to manage insulin and glucose "
                    "monitoring with the patient that evening. The patient was told to ask the ward nurse about unclear instructions; "
                    "the exact theatre transfer time was not yet recorded.")
        action = "The patient was told to ask the ward nurse about unclear instructions;"
        start = original.index(action)
        end = start + len(action)
        candidate = PreparationSegmentation(segments=[
            PreparationSegment(evidence_quote=original[:start], responsible_party="care_team", use="detail"),
            PreparationSegment(
                evidence_quote=action, responsible_party="patient", use="action",
                scope_boundary=PreparationScopeBoundary(
                    condition="about unclear instructions",
                    evidence_quotes=["about unclear instructions"],
                ),
            ),
            PreparationSegment(evidence_quote=original[end:], use="detail"),
        ])

        _validate_preparation_segmentation(candidate, original)
        self.assertIsNone(candidate.segments[1].scope_boundary)

    @staticmethod
    def expected_segments(expected, source):
        # 人工语义标注只用于构造结构测试回复；真实模型不读取这份夹具。
        starts = [expected.preparation.index(clause.quote) for clause in expected.clauses]
        segments = []
        for index, clause in enumerate(expected.clauses):
            condition_quote = clause.condition_quote
            boundary = {}
            if condition_quote:
                normalized = condition_quote.casefold()
                if normalized.startswith(("if ", "about ", "for worsening", "to reach ")):
                    boundary["condition"] = condition_quote
                elif normalized.startswith(("until ", "before reassessment")):
                    boundary["end_condition"] = condition_quote
                else:
                    boundary["stage"] = condition_quote
            segment_text = expected.preparation[0 if index == 0 else starts[index]:
                                                starts[index + 1] if index + 1 < len(starts) else len(expected.preparation)]
            segments.append(PreparationSegment(
                evidence_quote=segment_text,
                responsible_party=clause.parties[0],
                use=clause.use,
                scope_boundary=(StructuredPreparationTests.scope(source, clause.quote, **boundary)
                                if clause.use == "action" else None),
            ))
        return PreparationSegmentation(segments=segments)

    def test_explicit_detail_or_waiting_use_cannot_be_promoted_to_patient_task(self):
        detail = {
            "fact_id": "staff-detail", "fact_type": "instruction", "status": "active",
            "text": "The nurse changes the dressing daily.", "patient_action": True,
            "responsible_party": "patient", "patient_use": "detail",
        }
        applicability = {"state": "current", "responsible_party": "patient"}
        self.assertFalse(fact_is_current_patient_task(detail, applicability))
        self.assertFalse(fact_is_conditional_patient_task(detail, {**applicability, "state": "conditional"}))
        activity = {
            "id": "wound-care", "facts": [detail],
            "instruction_applicability": {"staff-detail": applicability},
            "record_roles": {"staff-detail": {"responsible_party": "patient"}},
        }
        self.assertIsNone(recorded_patient_item(
            {"activity_id": "wound-care", "fact_ids": ["staff-detail"]}, [activity]))

        waiting = {**detail, "fact_id": "clinic-call", "patient_use": "waiting",
                   "responsible_party": "care_team", "patient_action": False,
                   "text": "The clinic will call the patient."}
        self.assertFalse(fact_is_current_patient_task(
            waiting, {"state": "current", "responsible_party": "care_team"}))

    async def test_all_current_preparation_fields_are_preserved_through_the_pipeline(self):
        # 人工阅读期望用于结构回归，不以生产正则生成“正确答案”。
        # 模拟核对器通过只验证调用链；真实语义质量另用API与患者页验收。
        calls = []
        examples = {item.preparation: item for item in PREPARATION_ROLE_EXPECTATIONS.values()
                    if not item.terminal}

        async def parse(**kwargs):
            calls.append(kwargs)
            if kwargs["response_format"] is PreparationReview:
                answer = PreparationReview(issues=[])
            else:
                context = json.loads(kwargs["messages"][1]["content"])
                source = next(source for case in load_cases().values() for source in case.records.values()
                              if source.sourcePayload.get("preparation") == context["preparation"]
                              and source.sourcePayload.get("arrangementId") == context["arrangementId"])
                answer = self.expected_segments(examples[context["preparation"]], source)
            return SimpleNamespace(model="gpt-test", usage=None,
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=answer))])

        async def close():
            pass

        self.extractor.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)), close=close)
        sources = {source.key: source for case in load_cases().values() for source in case.records.values()
                   if source.sourcePayload.get("recordType") == "HospitalArrangement"
                   and source.sourcePayload.get("preparation")}
        self.assertEqual(set(sources), set(PREPARATION_ROLE_EXPECTATIONS))
        terminal = 0
        for key, source in sources.items():
            expected = PREPARATION_ROLE_EXPECTATIONS[key]
            with self.subTest(source=key):
                self.assertEqual(source.sourcePayload["preparation"], expected.preparation)
                self.assertEqual(source.sourcePayload["status"], expected.source_status)
                extraction, metrics = await self.extractor._segment_structured_preparation(
                    structured_extraction(source), source, "patient-1")
                facts = [fact for fact in extraction.facts if fact.fact_type == "instruction"]
                self.assertEqual("".join(fact.text for fact in facts), expected.preparation)
                if expected.terminal:
                    terminal += 1
                    self.assertEqual(metrics["model_calls"], 0)
                    self.assertTrue(all(fact.is_historical and fact.patient_use == "source_only" for fact in facts))
                    continue
                self.assertEqual(metrics["model_calls"], 2)
                for clause in expected.clauses:
                    matching = [fact for fact in facts if clause.quote in fact.text]
                    self.assertEqual(len(matching), 1)
                    self.assertIn(matching[0].responsible_party, clause.parties)
                    self.assertEqual(matching[0].patient_use, clause.use)
                    if clause.condition_quote:
                        self.assertIn(clause.condition_quote, matching[0].text)
        self.assertEqual(len(sources), 42)
        self.assertEqual(terminal, 13)
        self.assertEqual(len(calls), 2 * (len(sources) - terminal))


if __name__ == "__main__":
    unittest.main()
