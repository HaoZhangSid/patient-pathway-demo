"""A new recorded problem uses the same extraction and projection contract."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from pathway_generator.config import Settings
from pathway_generator.extraction import Extractor, SourceScopeSupplement as ScopeSupplement, validate_extraction, validated_patient_wording
from pathway_generator.instruction_applicability import fact_is_current_patient_task
from pathway_generator.models import BoundFact, Detail, Extraction, Fact, SourceEnvelope
from pathway_generator.projection import build_pathway
from pathway_generator.store import Store


AS_OF = "2026-05-20T12:00:00+03:00"


def source(key="hearing", episode="hearing-episode-1", content="The audiologist will call the patient.", **changes):
    value = dict(key=key, identity={"systemId": "clinic", "sourcePatientId": "local-p", "recordId": key},
                 revisionId="r1", operation="create", organizationId="clinic", unitId="hearing",
                 authorRole="audiologist", authoredAt="2026-05-10T10:00:00+03:00",
                 clinicalTime="2026-05-10T09:00:00+03:00",
                 sourcePayload={"content": content})
    if episode is not None:
        value["sourcePayload"]["conditionEpisodeId"] = episode
    value.update(changes)
    return SourceEnvelope(**value)


def fact(src, *, bound=True, **changes):
    value = dict(fact_type="appointment", activity_type="contact", activity_name="Audiologist call",
                 care_track="hearing", care_track_title="Hearing care", phase="assessment", status="booked",
                 text=src.sourcePayload["content"], evidence_quotes=[src.sourcePayload["content"]],
                 patient_action=True, scheduled_start="2026-05-21T10:00:00+03:00")
    value.update(changes)
    if not bound:
        return Fact(**value)
    return BoundFact(**value, fact_id="fact-" + src.key, source_key=src.key,
                     source_revision=src.revisionId, source_identity=src.identity.token(),
                     organization_id=src.organizationId, author_role=src.authorRole,
                     authored_at=src.authoredAt, clinical_time=src.clinicalTime, received_at=src.authoredAt)


def activities(view):
    return [activity for track in view["tracks"] for activity in track["activities"]]


def project(facts, sources, **options):
    return build_pathway("p", facts, sources, as_of=AS_OF, version=options.pop("version", 1), **options)


class GenericFactsTests(unittest.TestCase):
    def test_old_extraction_fields_remain_compatible_and_new_track_keys_are_normalized(self):
        src = source()
        row = fact(src, bound=False, care_track="  Hearing / Review  ")
        self.assertEqual(row.care_track, "hearing-review")
        old = row.model_dump(exclude={"care_track_title", "concept_keys", "patient_title", "patient_text",
                                      "episode_id", "responsible_party", "responsibility_text"})
        restored = Fact.model_validate(old)
        self.assertEqual(restored.concept_keys, [])
        self.assertIsNone(restored.patient_text)
        with self.assertRaises(ValueError):
            Fact.model_validate(dict(old, care_track=" / "))

    def test_unfamiliar_track_keeps_its_fact_time_source_and_concepts(self):
        src = source()
        row = fact(src, concept_keys=["hearing_test"], patient_title="Your hearing appointment",
                   patient_text="The audiologist will call you.")
        view = project([row], [src])
        self.assertEqual([(t["id"], t["title"]) for t in view["tracks"]], [("hearing", "Hearing care")])
        item = activities(view)[0]
        self.assertEqual(item["concept_keys"], ["hearing_test"])
        self.assertEqual(item["episode_ids"], ["hearing-episode-1"])
        self.assertEqual(item["facts"][0]["source_key"], src.key)
        self.assertEqual(item["planned_start"], row.scheduled_start)
        self.assertEqual(view["summary"]["fact_count"], 1)
        self.assertEqual(item["patient_text"], row.patient_text)

    def test_reused_order_identifier_in_another_explicit_episode_is_not_merged(self):
        first, second = source("first", "episode-1"), source("second", "episode-2")
        rows = [fact(first, explicit_id="locally-reused-id"), fact(second, explicit_id="locally-reused-id")]
        before = project(rows[:1], [first])
        after = project(rows, [first, second], previous=before, version=2)
        self.assertEqual(len(activities(after)), 2)
        self.assertEqual(len({a["id"] for a in activities(after)}), 2)
        self.assertEqual({tuple(a["episode_ids"]) for a in activities(after)}, {("episode-1",), ("episode-2",)})
        self.assertIn(activities(before)[0]["id"], {a["id"] for a in activities(after)})

    def test_patient_wording_change_does_not_replace_activity_identity(self):
        src = source()
        row = fact(src, explicit_id="appointment-1")
        before = project([row], [src])
        rewritten = row.model_copy(update={"patient_title": "Your hearing call", "patient_text": "The audiologist will call you."})
        after = project([rewritten], [src], previous=before, version=2)
        self.assertEqual(activities(before)[0]["id"], activities(after)[0]["id"])
        self.assertEqual(after["changes"]["added"], [])
        self.assertEqual(after["changes"]["updated"], [activities(before)[0]["id"]])

    def test_latest_assessment_of_an_unconfigured_condition_is_current(self):
        early = source("early", "ear-episode", content="The doctor suspects otitis media.", authorRole="doctor")
        later = source("later", "ear-episode", content="The doctor confirms otitis media.", authorRole="doctor",
                       authoredAt="2026-05-11T10:00:00+03:00", clinicalTime="2026-05-11T09:00:00+03:00")
        rows = [fact(early, fact_type="diagnosis", activity_type="diagnosis", activity_name="Suspected otitis media",
                     status="suspected", scheduled_start=None, patient_action=False),
                fact(later, fact_type="diagnosis", activity_type="diagnosis", activity_name="Confirmed otitis media",
                     status="confirmed", scheduled_start=None, patient_action=False)]
        view = project(rows, [early, later])
        self.assertEqual([row["text"] for row in view["summary"]["current_diagnoses"]], [later.sourcePayload["content"]])
        self.assertEqual(next(a for a in activities(view) if a["status"] == "suspected")["assessment_currency"], "earlier")

    def test_unrelated_derived_display_is_not_a_new_clinical_change(self):
        first, second = source("call"), source("report", content="The hearing test report is available.")
        original = fact(first, explicit_id="appointment-1")
        report = fact(second, fact_type="result", activity_type="test", activity_name="Hearing test",
                      status="final", scheduled_start=None, patient_action=False)
        before = project([original], [first])
        unchanged = activities(before)[0]
        unchanged["patient_display"] = {"patient_title": "Your hearing call", "patient_text": "The audiologist will call you."}
        after = project([original, report], [first, second], previous=before, version=2)
        self.assertNotIn(unchanged["id"], after["changes"]["updated"])
        retained = next(a for a in activities(after) if a["id"] == unchanged["id"])
        self.assertEqual(retained["history"], [])

    def test_source_correction_preserves_unrelated_booking_and_old_result(self):
        booking, report = source("booking"), source("report", content="The report records a left-ear finding.")
        changed = source("report-corrected", content="The report corrects the finding to the right ear.",
                         identity=report.identity.model_dump(), revisionId="r2", predecessorRevisionId="r1", operation="correct")
        booking_fact = fact(booking, explicit_id="appointment-1")
        initial_result = fact(report, fact_type="result", activity_type="test", activity_name="Hearing test report",
                              status="final", scheduled_start=None, patient_action=False)
        amended_result = fact(changed, fact_type="result", activity_type="test", activity_name="Hearing test report",
                              status="final", scheduled_start=None, patient_action=False)
        before = project([booking_fact, initial_result], [booking, report])
        after = project([booking_fact, amended_result], [booking, report, changed], previous=before, version=2)
        preserved = next(a for a in activities(after) if booking.key in a["source_keys"])
        self.assertEqual(preserved["planned_start"], booking_fact.scheduled_start)
        self.assertNotIn(preserved["id"], after["changes"]["updated"])
        amended = next(a for a in activities(after) if changed.key in a["source_keys"])
        self.assertEqual(amended["history"][0]["activity"]["text"], report.sourcePayload["content"])

    def test_closed_episode_does_not_close_a_different_active_episode_on_same_track(self):
        ongoing = source("ongoing", "long-term-hearing", content="The existing hearing-aid plan remains active.")
        finished = source("finished", "acute-ear", content="The acute illness episode is resolved.")
        rows = [fact(ongoing, fact_type="instruction", activity_type="care", activity_name="Hearing-aid care",
                     status="active", phase="ongoing", scheduled_start=None),
                fact(finished, fact_type="outcome", activity_type="care", activity_name="Acute episode closure",
                     status="completed", phase="recovery", scheduled_start=None, patient_action=False)]
        view = project(rows, [ongoing, finished])
        self.assertEqual(view["tracks"][0]["status"], "active")
        self.assertEqual([a["text"] for a in view["next_actions"]], [ongoing.sourcePayload["content"]])

    def test_display_candidates_preserve_numbers_negation_conditions_and_history(self):
        base = dict(text="The audiologist will call the patient.", patient_title="Your hearing call",
                    patient_text="The audiologist will call you.", activity_type="contact", status="booked")
        self.assertEqual(validated_patient_wording(base)["patient_text"], base["patient_text"])
        bad = [
            dict(text="No fever was reported.", patient_text="You reported fever."),
            dict(text="Attend at 10:30.", patient_text="Attend at 11:30."),
            dict(text="The value is 5 mg.", patient_text="The value is 5 g."),
            dict(text="Call only if pain returns.", patient_text="Call now."),
            dict(text="A fracture is suspected.", patient_text="You have a fracture.", status="suspected", fact_type="diagnosis"),
            dict(text="Earlier symptoms were reported.", patient_text="You have symptoms.", is_historical=True),
            dict(text="Take 5 mg daily.", patient_text="Use 5 mg daily.", activity_type="medication"),
        ]
        for changes in bad:
            with self.subTest(changes=changes):
                self.assertIsNone(validated_patient_wording(dict(base, **changes))["patient_text"])

    def test_episode_and_responsibility_identifiers_cannot_be_invented(self):
        src = source(episode=None)
        row = fact(src, bound=False, episode_id="invented", responsible_party="care_team",
                   responsibility_text="The surgeon will visit you.")
        result = validate_extraction(Extraction(document_kind="Note", title="Call", facts=[row]), src)
        self.assertIsNone(result.facts[0].episode_id)
        self.assertEqual(result.facts[0].responsible_party, "unknown")
        row.responsibility_text = src.sourcePayload["content"]
        row.responsible_party = "care_team"
        self.assertEqual(validate_extraction(Extraction(document_kind="Note", title="Call", facts=[row]), src).facts[0].responsible_party, "care_team")


class LegacyCacheTests(unittest.IsolatedAsyncioTestCase):
    def scope_response(self, src):
        quote = src.sourcePayload["content"]
        supplement = ScopeSupplement.model_validate({"facts": [{"fact_index": 0,
            "instruction_scope": {"kind": "unknown", "text": quote, "evidence_quotes": [quote]}}]})
        return SimpleNamespace(model="gpt-6.1-sol", usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=supplement))])

    async def test_previous_v2_cache_gets_a_metadata_only_versioned_supplement(self):
        store = Store(":memory:")
        settings = Settings("https://example.invalid/v1", "unused", "gpt-6.1-sol", Path(":memory:"))
        extractor = Extractor(settings, store)
        try:
            src = source()
            # 旧缓存里的事实也要满足现在的角色规则（预约本身是医护安排，不是患者待办），否则会被丢弃重读，不走补充范围信息。
            payload = Extraction(document_kind="Note", title="Call", facts=[fact(src, bound=False, patient_action=False)]).model_dump()
            old_key = extractor.cache_key(src, prompt_version="source-facts-2.0", schema_version="facts-2.0")
            store.put_cached(old_key, deepcopy(payload), {})
            parse = AsyncMock(return_value=self.scope_response(src))
            extractor.client.chat.completions.parse = parse
            self.assertEqual(extractor.cached_extraction(src)["extraction"], payload)
            parse.assert_not_awaited()
            extracted, metrics = await extractor.extract(src)
            self.assertEqual(store.get_cached(old_key)["extraction"], payload)
            self.assertEqual(extracted.facts[0].text, src.sourcePayload["content"])
            self.assertTrue(metrics["legacy_cache_hit"])
            self.assertTrue(metrics["scope_only"])
            self.assertTrue(metrics["clinical_facts_cache_hit"])
            self.assertEqual(metrics["source_cache_key"], old_key)
            self.assertNotEqual(metrics["cache_key"], old_key)
            saved = store.get_cached(metrics["cache_key"])["extraction"]["facts"][0]
            self.assertEqual({key: value for key, value in saved.items() if key not in {"instruction_scope", "scope_transition"}},
                             fact(src, bound=False, patient_action=False).model_dump(exclude={"instruction_scope", "scope_transition"}))
            parse.assert_awaited_once()
            self.assertEqual([item["task"] for item in store.get_calls()], ["scope_enrichment"])
        finally:
            await extractor.close()
            store.close()

    async def test_v1_cache_keeps_clinical_facts_while_supplementing_scope_metadata(self):
        store = Store(":memory:")
        settings = Settings("https://example.invalid/v1", "unused", "gpt-6.1-sol", Path(":memory:"))
        extractor = Extractor(settings, store)
        try:
            src = source()
            # 旧缓存里的事实也要满足现在的角色规则（预约本身是医护安排，不是患者待办），否则会被丢弃重读，不走补充范围信息。
            cached_fact = fact(src, bound=False, patient_action=False).model_dump(exclude={"care_track_title", "concept_keys", "patient_title", "patient_text",
                "episode_id", "responsible_party", "responsibility_text"})
            payload = {"document_kind": "Note", "title": "Call", "facts": [cached_fact]}
            old_key = extractor.cache_key(src, prompt_version="source-facts-1.0", schema_version="facts-1.0")
            store.put_cached(old_key, deepcopy(payload), {})
            parse = AsyncMock(return_value=self.scope_response(src))
            extractor.client.chat.completions.parse = parse
            extracted, metrics = await extractor.extract(src)
            self.assertFalse(metrics["cache_hit"])
            self.assertTrue(metrics["legacy_cache_hit"])
            self.assertTrue(metrics["scope_only"])
            self.assertEqual(metrics["source_cache_key"], old_key)
            self.assertNotEqual(metrics["cache_key"], old_key)
            self.assertEqual(extracted.facts[0].text, cached_fact["text"])
            self.assertEqual(extracted.facts[0].episode_id, "hearing-episode-1")
            self.assertIsNone(extracted.facts[0].patient_text)
            self.assertEqual(store.get_cached(old_key)["extraction"], payload)
            parse.assert_awaited_once()
            self.assertEqual([item["task"] for item in store.get_calls()], ["scope_enrichment"])
        finally:
            await extractor.close()
            store.close()

    async def test_unverified_scope_metadata_falls_back_to_unknown_without_losing_clinical_facts(self):
        store = Store(":memory:")
        settings = Settings("https://example.invalid/v1", "unused", "gpt-6.1-sol", Path(":memory:"))
        extractor = Extractor(settings, store)
        try:
            text = "The patient must keep the wound dry."
            src = source(content=text)
            clinical_fact = fact(src, bound=False, fact_type="instruction", activity_type="care",
                activity_name="Wound care", status="active", patient_action=True, scheduled_start=None,
                responsible_party="patient", responsibility_text=text)
            payload = Extraction(document_kind="Note", title="Wound care", facts=[clinical_fact]).model_dump()
            old_key = extractor.cache_key(src, prompt_version="source-facts-2.0", schema_version="facts-2.0")
            store.put_cached(old_key, deepcopy(payload), {})
            bad_scope = ScopeSupplement.model_validate({"facts": [{"fact_index": 0,
                "instruction_scope": {"kind": "event", "text": text, "reference_id": "made-up-event",
                    "evidence_quotes": [text]}}]})
            parse = AsyncMock(return_value=SimpleNamespace(model="gpt-6.1-sol", usage=None,
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=bad_scope))]))
            extractor.client.chat.completions.parse = parse

            extracted, metrics = await extractor.extract(src)

            self.assertEqual(extracted.facts[0].text, clinical_fact.text)
            self.assertEqual(extracted.facts[0].evidence_quotes, clinical_fact.evidence_quotes)
            self.assertEqual(extracted.facts[0].instruction_scope.kind, "unknown")
            self.assertFalse(fact_is_current_patient_task(extracted.facts[0].model_dump()))
            self.assertEqual(metrics["scope_enrichment_status"], "unknown")
            self.assertEqual(metrics["scope_metadata_warnings"][0]["field"], "instruction_scope")
            self.assertEqual(store.get_cached(old_key)["extraction"], payload)
            self.assertEqual(store.get_cached(metrics["cache_key"])["metrics"]["status"], "completed_with_warnings")

            _, cached_metrics = await extractor.extract(src)
            parse.assert_awaited_once()
            self.assertTrue(cached_metrics["cache_hit"])
            self.assertEqual(cached_metrics["scope_metadata_warnings"], metrics["scope_metadata_warnings"])
        finally:
            await extractor.close()
            store.close()

    async def test_invalid_scope_supplement_indexes_still_fail_without_caching_an_upgrade(self):
        store = Store(":memory:")
        settings = Settings("https://example.invalid/v1", "unused", "gpt-6.1-sol", Path(":memory:"))
        extractor = Extractor(settings, store)
        try:
            src = source()
            # 旧缓存里的事实也要满足现在的角色规则（预约本身是医护安排，不是患者待办），否则会被丢弃重读，不走补充范围信息。
            payload = Extraction(document_kind="Note", title="Call", facts=[fact(src, bound=False, patient_action=False)]).model_dump()
            old_key = extractor.cache_key(src, prompt_version="source-facts-2.0", schema_version="facts-2.0")
            store.put_cached(old_key, deepcopy(payload), {})
            malformed = ScopeSupplement.model_validate({"facts": [{"fact_index": 1,
                "instruction_scope": None, "scope_transition": None}]})
            parse = AsyncMock(return_value=SimpleNamespace(model="gpt-6.1-sol", usage=None,
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=malformed))]))
            extractor.client.chat.completions.parse = parse

            with self.assertRaisesRegex(RuntimeError, "supplementation failed after three attempts"):
                await extractor.extract(src)

            self.assertEqual(parse.await_count, 3)
            self.assertIsNone(store.get_cached(extractor.cache_key(src)))
            self.assertEqual(store.get_cached(old_key)["extraction"], payload)
        finally:
            await extractor.close()
            store.close()


class TimePrecisionTests(unittest.TestCase):
    def extraction(self, src, **changes):
        return Extraction(document_kind="Booking", title="Hearing review", facts=[fact(src, bound=False, **changes)])

    def test_supported_time_precisions_and_explicit_offsets_are_accepted(self):
        for value in ("2026", "2026-11", "2026-11-12", "2026-11-12T10:00+02:00", "2026-11-12T10:00:30.5+02:00", "2026-11-12T08:00:00Z"):
            with self.subTest(value=value):
                src = source(sourcePayload={"content": "The review time is recorded in its booking field.", "scheduledStart": value})
                result = validate_extraction(self.extraction(src, scheduled_start=value), src)
                self.assertEqual(result.facts[0].scheduled_start, value)

    def test_invalid_times_identify_exact_fact_field_and_value(self):
        src = source()
        for value in ("09:50", "2026-11-12T09:50", "2026T09:50+02:00", "2026-11T09:50+02:00", "2026-02-30", "2026-11-12T25:00+02:00", "2026-11-12T10:00+24:00", "2026-11-12T10:00+02:99"):
            with self.subTest(value=value):
                extracted = self.extraction(src, scheduled_start=None)
                extracted.facts.append(fact(src, bound=False, scheduled_start=None, arrival_time=value))
                with self.assertRaises(ValueError) as error:
                    validate_extraction(extracted, src)
                self.assertIn("facts[1].arrival_time=" + repr(value), str(error.exception))

    def test_missing_timezone_uses_finnish_time_and_keeps_source_quoted_clocks(self):
        content = "Review on 12 November 2026 from 10:00 to 10:30. Arrive at 09:50."
        src = source(content=content)
        clocks = [("Scheduled local start time", "10:00"), ("Scheduled local end time", "10:30"), ("Arrival local time", "09:50")]
        extracted = self.extraction(src, scheduled_start="2026-11-12", scheduled_end="2026-11-12", arrival_time="2026-11-12",
            details=[Detail(name=name, value=clock, evidence_quote=content) for name, clock in clocks])
        row = validate_extraction(extracted, src, enforce_time_provenance=True).facts[0]
        self.assertEqual([row.scheduled_start, row.scheduled_end, row.arrival_time],
                         ["2026-11-12T10:00:00+02:00", "2026-11-12T10:30:00+02:00", "2026-11-12T09:50:00+02:00"])
        self.assertEqual([(item.name, item.value) for item in row.details], clocks)
        self.assertEqual(row.text, content)

    def test_missing_timezone_cannot_borrow_the_document_seasonal_offset(self):
        src = source(content="Review on 12 November 2026 at 10:00.")
        with self.assertRaisesRegex(ValueError, "offset disagrees.*event date"):
            validate_extraction(self.extraction(src, scheduled_start="2026-11-12T10:00:00+03:00"), src, enforce_time_provenance=True)

    def test_original_explicit_event_offset_is_valid_without_iana_metadata(self):
        src = source(content="Review on 12 November 2026 at 10:00 UTC+02:00.")
        extracted = self.extraction(src, scheduled_start="2026-11-12T10:00:00+02:00")
        self.assertEqual(validate_extraction(extracted, src, enforce_time_provenance=True).facts[0].scheduled_start, "2026-11-12T10:00:00+02:00")

    def test_no_calendar_date_keeps_the_quoted_clock_without_creating_a_date(self):
        content = "The appointment date is undecided. Arrive at 09:50."
        src = source(content=content)
        extracted = self.extraction(src, scheduled_start=None, arrival_time=None,
            details=[Detail(name="Arrival local time", value="09:50", evidence_quote="Arrive at 09:50.")])
        row = validate_extraction(extracted, src, enforce_time_provenance=True).facts[0]
        self.assertIsNone(row.arrival_time)
        self.assertIsNone(row.scheduled_start)
        self.assertEqual(row.details[0].value, "09:50")

    def test_iana_conversion_uses_the_event_date_not_the_document_offset(self):
        for day, offset in (("2026-11-12", "+02:00"), ("2026-07-12", "+03:00")):
            with self.subTest(day=day):
                content = f"Review on {day} at 10:00."
                src = source(sourcePayload={"content": content, "timeZone": "Europe/Helsinki"})
                extracted = self.extraction(src, scheduled_start=day,
                    details=[Detail(name="Scheduled local start time", value="10:00", evidence_quote=content)])
                result = validate_extraction(extracted, src, enforce_time_provenance=True)
                self.assertEqual(result.facts[0].scheduled_start, day + "T10:00:00" + offset)

    def test_iana_validation_rejects_the_wrong_seasonal_offset(self):
        src = source(sourcePayload={"content": "Review on 12 November 2026 at 10:00.", "timeZone": "Europe/Helsinki"})
        with self.assertRaisesRegex(ValueError, "offset disagrees.*event date"):
            validate_extraction(self.extraction(src, scheduled_start="2026-11-12T10:00:00+03:00"), src)

    def test_clock_change_gap_or_overlap_never_selects_a_time_without_evidence(self):
        for day in ("2026-03-29", "2026-10-25"):
            with self.subTest(day=day):
                content = f"Review on {day} at 03:30."
                src = source(sourcePayload={"content": content, "timeZone": "Europe/Helsinki"})
                extracted = self.extraction(src, scheduled_start=day,
                    details=[Detail(name="Scheduled local start time", value="03:30", evidence_quote=content)])
                row = validate_extraction(extracted, src).facts[0]
                self.assertEqual(row.scheduled_start, day)
                self.assertEqual(row.details[0].value, "03:30")
        with self.assertRaisesRegex(ValueError, "local clock is ambiguous"):
            validate_extraction(self.extraction(src, scheduled_start="2026-10-25T03:30:00+03:00"), src)

    def test_explicit_offset_selects_a_documented_clock_change_occurrence(self):
        content = "Review on 25 October 2026 at 03:30 UTC+02:00."
        src = source(sourcePayload={"content": content, "timeZone": "Europe/Helsinki"})
        extracted = self.extraction(src, scheduled_start="2026-10-25T03:30:00+02:00")
        row = validate_extraction(extracted, src, enforce_time_provenance=True).facts[0]
        self.assertEqual(row.scheduled_start, "2026-10-25T03:30:00+02:00")


class TimeRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_retry_receives_the_specific_bad_field_value_and_preserves_local_time(self):
        src = source(content="Review on 12 November 2026 from 10:00 to 10:30. Arrive at 09:50.")
        booking = fact(src, bound=False, scheduled_start="2026-11-12", patient_action=False,
                       responsible_party="care_team",
                       responsibility_text="Review on 12 November 2026 from 10:00 to 10:30.")
        arrival = Fact(fact_type="instruction", activity_type="contact", activity_name="Audiologist call",
            care_track="hearing", phase="assessment", status="booked", text="Arrive at 09:50.",
            evidence_quotes=["Arrive at 09:50."], patient_action=True, responsible_party="patient",
            responsibility_text="Arrive at 09:50.", arrival_time="09:50")
        bad = Extraction(document_kind="Booking", title="Review", facts=[booking, arrival])
        good = bad.model_copy(deep=True)
        good.facts[1].arrival_time = "2026-11-12"
        good.facts[1].details = [Detail(name="Arrival local time", value="09:50", evidence_quote="Arrive at 09:50.")]
        responses = [SimpleNamespace(model="gpt-6.1-sol", usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=value))]) for value in (bad, good)]
        store = Store(":memory:")
        extractor = Extractor(Settings("https://example.invalid/v1", "unused", "gpt-6.1-sol", Path(":memory:")), store)
        parse = AsyncMock(side_effect=responses)
        extractor.client.chat.completions.parse = parse
        try:
            row, metrics = await extractor.extract(src)
            self.assertEqual(parse.await_count, 2)
            feedback = parse.await_args_list[1].kwargs["messages"][-1]["content"]
            self.assertIn("facts[1].arrival_time='09:50'", feedback)
            self.assertIn("clock alone", feedback)
            self.assertEqual(row.facts[1].arrival_time, "2026-11-12T09:50:00+02:00")
            self.assertEqual(row.facts[1].details[0].value, "09:50")
            self.assertEqual(metrics["attempt"], 2)
            self.assertEqual([item["status"] for item in store.get_calls()], ["failed", "completed"])
        finally:
            await extractor.close()
            store.close()


if __name__ == "__main__":
    unittest.main()
