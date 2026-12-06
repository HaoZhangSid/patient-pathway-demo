"""Finnish deployment time defaults preserve source instants and clock precision."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from pathway_generator.config import Settings
from pathway_generator.extraction import Extractor, SourceScopeSupplement as ScopeSupplement, validate_extraction
from pathway_generator.models import Detail, Extraction, Fact, SourceEnvelope
from pathway_generator.store import Store


def source(content, *, authored="2026-07-12T09:00:00+03:00", **payload):
    return SourceEnvelope(key="finnish-booking", identity={"systemId": "test-clinic",
        "sourcePatientId": "test-patient", "recordId": "booking-1"}, revisionId="r1",
        operation="create", organizationId="test-clinic", unitId="outpatients",
        authorRole="nurse", authoredAt=authored, clinicalTime=authored,
        sourcePayload={"content": content, **payload})


def extraction(src, *, start=None, end=None, arrival=None, clocks=()):
    quote = src.sourcePayload["content"]
    row = Fact(fact_type="appointment", activity_type="contact", activity_name="Review",
        care_track="general", phase="assessment", status="booked", text=quote,
        evidence_quotes=[quote], scheduled_start=start, scheduled_end=end,
        arrival_time=arrival, patient_action=True,
        details=[Detail(name=name, value=clock, evidence_quote=quote) for name, clock in clocks])
    return Extraction(document_kind="Booking", title="Review", facts=[row])


class FinnishTimeDefaultTests(unittest.TestCase):
    def test_missing_timezone_resolves_all_quoted_clocks_on_the_event_date(self):
        # Both event dates differ from the author's season; its offset must not
        # become a fixed offset for the future appointment.
        for day, authored, offset in (
            ("2026-11-18", "2026-07-12T09:00:00+03:00", "+02:00"),
            ("2026-07-18", "2026-01-12T09:00:00+02:00", "+03:00"),
        ):
            with self.subTest(day=day):
                src = source(f"Review on {day}, 09:00 to 09:30. Arrive at 08:50.", authored=authored)
                original = deepcopy(src.model_dump())
                value = extraction(src, start=day, end=day, arrival=day, clocks=(
                    ("Scheduled local start time", "09:00"),
                    ("Scheduled local end time", "09:30"),
                    ("Arrival local time", "08:50")))
                row = validate_extraction(value, src, enforce_time_provenance=True).facts[0]
                self.assertEqual(row.scheduled_start, day + "T09:00:00" + offset)
                self.assertEqual(row.scheduled_end, day + "T09:30:00" + offset)
                self.assertEqual(row.arrival_time, day + "T08:50:00" + offset)
                self.assertEqual(src.model_dump(), original)

    def test_explicit_source_zone_overrides_only_the_finnish_default(self):
        src = source("Review on 2026-11-18 at 09:00.", timeZone="Europe/Stockholm")
        value = extraction(src, start="2026-11-18", clocks=(("Scheduled local start time", "09:00"),))
        self.assertEqual(validate_extraction(value, src).facts[0].scheduled_start,
                         "2026-11-18T09:00:00+01:00")

    def test_explicit_utc_or_offset_event_is_preserved_as_an_instant(self):
        for moment in ("2026-11-18T07:00:00Z", "2026-11-18T07:00:00.500Z", "2026-07-18T06:00:00+00:00",
                       "2026-11-18T09:00:00+01:00", "2026-03-29T03:30:00Z"):
            for zone in (None, "Europe/Helsinki"):
                with self.subTest(moment=moment, zone=zone):
                    metadata = {"scheduledStart": moment}
                    if zone:
                        metadata["timeZone"] = zone
                    src = source("Review booked; the exact event time is in the booking fields.", **metadata)
                    row = validate_extraction(extraction(src, start=moment), src,
                                              enforce_time_provenance=True).facts[0]
                    self.assertEqual(row.scheduled_start, moment)

    def test_date_without_a_recorded_clock_never_becomes_midnight(self):
        for day in ("2026", "2026-11", "2026-11-18"):
            with self.subTest(day=day):
                src = source("The review date is recorded; its time is not yet arranged.")
                row = validate_extraction(extraction(src, start=day), src).facts[0]
                self.assertEqual(row.scheduled_start, day)
                self.assertIsNone(row.scheduled_end)
                self.assertIsNone(row.arrival_time)

    def test_clock_without_date_does_not_borrow_the_document_date(self):
        src = source("The review date is undecided. Arrival local time: 08:50.")
        value = extraction(src, clocks=(("Arrival local time", "08:50"),))
        row = validate_extraction(value, src).facts[0]
        self.assertIsNone(row.scheduled_start)
        self.assertIsNone(row.arrival_time)

    def test_missing_timezone_dst_gap_and_overlap_keep_date_and_quoted_clock(self):
        for day in ("2026-03-29", "2026-10-25"):
            with self.subTest(day=day):
                src = source(f"Review on {day} at 03:30.")
                row = validate_extraction(extraction(src, start=day,
                    clocks=(("Scheduled local start time", "03:30"),)), src).facts[0]
                self.assertEqual(row.scheduled_start, day)
                self.assertEqual(row.details[0].value, "03:30")

    def test_model_cannot_borrow_the_authors_wrong_seasonal_offset(self):
        src = source("Review on 2026-11-18 at 09:00.")
        with self.assertRaisesRegex(ValueError, "offset disagrees.*event date"):
            validate_extraction(extraction(src, start="2026-11-18T09:00:00+03:00"), src,
                                enforce_time_provenance=True)


class FinnishTimeCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_v21_scope_supplement_preserves_cached_time_and_keeps_finnish_preparation(self):
        store = Store(":memory:")
        extractor = Extractor(Settings("https://example.invalid/v1", "unused", "gpt-6.1-sol", Path(":memory:")), store)
        try:
            src = source("Review on 2026-11-18 at 09:00.")
            value = extraction(src, start="2026-11-18", clocks=(("Scheduled local start time", "09:00"),))
            payload = value.model_dump()
            # 预约本身是医护安排，不是患者待办；旧缓存也要满足现在的角色规则，才会走补充范围信息。
            payload["facts"][0]["patient_action"] = False
            old_key = extractor.cache_key(src, prompt_version="source-facts-2.1", schema_version="facts-2.0")
            store.put_cached(old_key, deepcopy(payload), {})
            quote = src.sourcePayload["content"]
            supplement = ScopeSupplement.model_validate({"facts": [{"fact_index": 0,
                "instruction_scope": {"kind": "unknown", "text": quote, "evidence_quotes": [quote]}}]})
            parse = AsyncMock(return_value=SimpleNamespace(model="gpt-6.1-sol", usage=None,
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=supplement))]))
            extractor.client.chat.completions.parse = parse
            result, metrics = await extractor.extract(src)
            self.assertEqual(result.facts[0].scheduled_start, "2026-11-18T09:00:00+02:00")
            self.assertFalse(metrics["cache_hit"])
            self.assertTrue(metrics["legacy_cache_hit"])
            self.assertTrue(metrics["scope_only"])
            self.assertEqual(metrics["source_cache_key"], old_key)
            self.assertNotEqual(metrics["cache_key"], old_key)
            self.assertEqual(store.get_cached(old_key)["extraction"], payload)
            self.assertEqual(store.get_cached(metrics["cache_key"])["extraction"]["facts"][0]["scheduled_start"], "2026-11-18")
            self.assertEqual(store.get_cached(metrics["cache_key"])["extraction"]["facts"][0]["details"], payload["facts"][0]["details"])
            self.assertEqual([item["task"] for item in store.get_calls()], ["scope_enrichment"])
            parse.assert_awaited_once()
        finally:
            await extractor.close()
            store.close()


if __name__ == "__main__":
    unittest.main()
