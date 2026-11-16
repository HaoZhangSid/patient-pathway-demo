"""电话安排与实际联系的证据边界；不代替患者网页验收。"""
from copy import deepcopy
from itertools import permutations
import unittest

from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.presentation import add_care_steps
from pathway_generator.projection import build_pathway


SNAPSHOT = {"snapshot_id": "offline-contact-resolution", "links": {"version": "offline", "sources": [], "entries": []},
            "explanations": {"catalogId": "patient-explanations", "version": "offline", "sources": [], "entries": []}}
DAY = "2026-05-20"
QUOTE = "Telephone review: The patient reports that the symptoms are improving."


def source(key, *, payload=None, organisation="health-centre", **updates):
    values = dict(key=key, identity={"systemId": "demo", "sourcePatientId": "p", "recordId": key},
                  revisionId="original", operation="create", organizationId=organisation, unitId="hearing",
                  authorRole="General practitioner", authoredAt=DAY + "T12:28:00+03:00", clinicalTime=DAY + "T12:25:00+03:00",
                  sourcePayload={"content": QUOTE, "conditionEpisodeId": "hearing-episode", **(payload or {})})
    values.update(updates)
    return SourceEnvelope(**values)


def fact(owner, *, appointment=False, **updates):
    values = dict(fact_id="fact-" + owner.key, source_key=owner.key, source_revision=owner.revisionId,
                  source_identity=owner.identity.token(), organization_id=owner.organizationId, author_role=owner.authorRole,
                  authored_at=owner.authoredAt, clinical_time=owner.clinicalTime, received_at=owner.authoredAt,
                  source_links=owner.links, fact_type="appointment" if appointment else "communication", activity_type="contact",
                  activity_name="Hearing test results call" if appointment else "Telephone review", care_track="hearing",
                  phase="investigation", status="planned" if appointment else "performed", text=owner.sourcePayload["content"],
                  evidence_quotes=[owner.sourcePayload["content"]], patient_action=appointment,
                  explicit_id="hearing-booking" if appointment else "actual-contact",
                  scheduled_start=DAY + "T12:00:00+03:00" if appointment else None,
                  scheduled_end=DAY + "T14:00:00+03:00" if appointment else None,
                  occurred_at=None if appointment else DAY + "T12:25:00+03:00")
    values.update(updates)
    return BoundFact(**values)


def fixture():
    booking = source("booking", authoredAt=DAY + "T09:28:00+03:00", clinicalTime=DAY + "T09:20:00+03:00",
                     payload={"content": "The doctor plans to call between 12:00 and 14:00 about the hearing test results.",
                              "recordType": "HospitalArrangement", "arrangementId": "hearing-booking"})
    actual = source("actual", payload={"documentType": "Physician hearing test result review and telephone note"})
    nurse = source("nurse-booking", payload={"content": "A nurse will call you next week."})
    rows = [fact(booking, appointment=True), fact(actual),
            fact(nurse, appointment=True, explicit_id="nurse-booking", activity_name="Nurse follow-up call", status="booked",
                 scheduled_start="2026-05-27T10:00:00+03:00", scheduled_end="2026-05-27T11:00:00+03:00")]
    return [booking, actual, nurse], rows


def project(sources, facts, previous=None, *, as_of=None):
    view = build_pathway("offline", facts, sources, as_of=as_of or DAY + "T12:31:00+03:00", version=1,
                         previous=previous, knowledge_snapshot=SNAPSHOT)
    return add_care_steps(view, SNAPSHOT)


def activities(view):
    return [activity for track in view["tracks"] for activity in track["activities"]]


def containing(view, identifier):
    return next(activity for activity in activities(view) if any(f["fact_id"] == identifier for f in activity["facts"]))


class ContactArrangementResolutionTests(unittest.TestCase):
    def test_future_clinical_time_without_actual_clock_cannot_complete_a_booking(self):
        sources, facts = fixture()
        link = {"relation": "fulfills-order", "recordKey": "booking"}
        sources[1] = sources[1].model_copy(update={"clinicalTime": "2026-05-21T12:25:00+03:00", "links": [link]})
        facts[1] = facts[1].model_copy(update={"clinical_time": sources[1].clinicalTime,
            "occurred_at": None, "source_links": [link]})
        after = project(sources, facts)
        self.assertFalse(any(f["fact_id"] == "fact-actual" for a in activities(after) for f in a["facts"]))
        self.assertEqual(containing(after, "fact-booking")["status"], "planned")
        self.assertTrue(any(issue["code"] == "future_actual_event" for issue in after["issues"]))

    def test_unknown_actual_clock_keeps_finnish_day_precision_and_real_past_calls(self):
        for clinical, visible in (("2026-05-20", True), ("2026-05-19", True), ("2026-05-21", False),
                                  ("2026-05-19T21:10:00Z", True), ("2026-05-19T21:20:00Z", False)):
            with self.subTest(clinical=clinical):
                note = source("actual", clinicalTime=clinical, authoredAt="2026-05-19T20:00:00+03:00")
                actual = fact(note, occurred_at=None)
                after = project([note], [actual], as_of="2026-05-20T00:15:00+03:00")
                self.assertEqual(bool(activities(after)), visible)
                if visible:
                    saved = next(f for a in activities(after) for f in a["facts"])
                    self.assertEqual(saved["clinical_time"], clinical)
                    self.assertIsNone(saved["occurred_at"])

    def test_fallback_does_not_override_explicit_occurrence_or_historical_context(self):
        note = source("actual", clinicalTime="2026-05-21T12:25:00+03:00")
        for change in ({"occurred_at": DAY + "T12:25:00+03:00"},
                       {"occurred_at": None, "performed_start": DAY + "T12:25:00+03:00"},
                       {"occurred_at": None, "is_historical": True}):
            with self.subTest(change=change):
                actual = fact(note, authored_at=DAY + "T12:28:00+03:00", received_at=DAY + "T12:28:00+03:00", **change)
                after = project([note], [actual])
                self.assertTrue(activities(after))
                self.assertEqual(activities(after)[0]["facts"][0]["clinical_time"], note.clinicalTime)

    def test_verified_original_booking_shares_its_fulfilled_copy_completion(self):
        sources, facts = fixture()
        original = sources[0].model_copy(update={"sourcePayload": {"content": sources[0].sourcePayload["content"]}})
        original_fact = facts[0].model_copy(update={"explicit_id": None})
        fulfilled = source("fulfilled", payload={"content": original.sourcePayload["content"],
            "recordType": "HospitalArrangement", "arrangementId": "hearing-booking",
            "originDocumentId": original.key, "originQuote": original.sourcePayload["content"],
            "completionSourceId": sources[1].key, "completionQuote": QUOTE})
        fulfilled_fact = fact(fulfilled, appointment=True, status="completed")
        after = project([original, *sources[1:], fulfilled], [original_fact, *facts[1:], fulfilled_fact])
        self.assertEqual(containing(after, "fact-booking")["id"], containing(after, "fact-fulfilled")["id"])
        self.assertEqual(containing(after, "fact-booking")["id"], containing(after, "fact-actual")["id"])
        self.assertEqual(containing(after, "fact-booking")["arrangement_context"]["state"], "completed")
        self.assertEqual(after["patient_summary"]["next_arrangement"]["scheduled_start"], facts[2].scheduled_start)

    def test_preparation_cannot_bridge_a_booking_and_an_unconfirmed_call(self):
        sources, facts = fixture()
        booking = facts[0].model_copy(update={"explicit_id": None})
        actual = facts[1].model_copy(update={"explicit_id": None, "activity_name": booking.activity_name,
            "source_key": booking.source_key, "source_identity": booking.source_identity,
            "occurred_at": booking.scheduled_start})
        preparation = booking.model_copy(update={"fact_id": "pending-phone-instruction", "fact_type": "instruction"})
        for rows in permutations((booking, actual, preparation)):
            with self.subTest(order=[row.fact_id for row in rows]):
                after = project(sources, [*rows, facts[2]])
                self.assertNotEqual(containing(after, "fact-booking")["id"], containing(after, "fact-actual")["id"])
                self.assertEqual(containing(after, "fact-booking")["status"], "planned")
                self.assertEqual(containing(after, "fact-actual")["status"], "performed")

    def test_equal_time_and_name_are_not_call_completion_evidence(self):
        for label in ("notification", "same_record", "same_encounter"):
            with self.subTest(label=label):
                sources, facts = fixture()
                facts[0] = facts[0].model_copy(update={"explicit_id": None})
                changes = {"activity_name": facts[0].activity_name,
                           "occurred_at": facts[0].scheduled_start}
                if label == "notification":
                    changes["scheduled_start"] = facts[0].scheduled_start
                else:
                    changes["explicit_id"] = None
                    if label == "same_record":
                        changes.update(source_key=facts[0].source_key, source_identity=facts[0].source_identity)
                    else:
                        facts[0] = facts[0].model_copy(update={"encounter_id": "same-visit"})
                        changes["encounter_id"] = "same-visit"
                facts[1] = facts[1].model_copy(update=changes)
                after = project(sources, facts)
                self.assertNotEqual(containing(after, "fact-booking")["id"], containing(after, "fact-actual")["id"])
                self.assertEqual(containing(after, "fact-booking")["status"], "planned")
                self.assertEqual(containing(after, "fact-actual")["status"], "performed")

    def test_notification_does_not_inherit_completion_from_a_similar_booking(self):
        sources, facts = fixture()
        link = {"relation": "fulfills-order", "recordKey": "booking"}
        sources[1] = sources[1].model_copy(update={"links": [link]})
        facts[1] = facts[1].model_copy(update={"source_links": [link]})
        notice = source("notice", payload={"content": "A hearing test results call is planned for noon."})
        notice_fact = fact(notice, appointment=True, explicit_id=None)
        after = project([*sources, notice], [*facts, notice_fact])
        self.assertEqual(containing(after, "fact-booking")["id"], containing(after, "fact-actual")["id"])
        self.assertNotEqual(containing(after, "fact-booking")["id"], containing(after, "fact-notice")["id"])
        self.assertEqual(containing(after, "fact-notice")["status"], "planned")

    def test_notification_can_still_match_an_uncompleted_booking(self):
        sources, facts = fixture()
        notice = source("notice", payload={"content": "A hearing test results call is planned for noon."})
        notice_fact = fact(notice, appointment=True, explicit_id=None)
        after = project([sources[0], notice], [facts[0], notice_fact])
        self.assertEqual(containing(after, "fact-booking")["id"], containing(after, "fact-notice")["id"])
        self.assertEqual(containing(after, "fact-booking")["status"], "planned")

    def test_similar_call_keeps_its_own_identity_and_shared_uncertainty(self):
        sources, facts = fixture()
        before = project(sources[:1] + sources[2:], facts[:1] + facts[2:])
        self.assertEqual(before["patient_summary"]["next_arrangement"]["scheduled_start"], facts[0].scheduled_start)
        after = project(sources, facts, previous=before)
        booking, actual = containing(after, "fact-booking"), containing(after, "fact-actual")
        self.assertNotEqual(booking["id"], actual["id"])
        self.assertEqual(booking["status"], "planned")
        self.assertEqual(actual["status"], "performed")
        context = booking["arrangement_context"]
        self.assertEqual(context["state"], "completion_unconfirmed")
        self.assertFalse(context["is_current_arrangement"])
        self.assertFalse(context["historical"])
        self.assertEqual(context["related_activity_ids"], [actual["id"]])
        self.assertEqual(set(context["evidence_fact_ids"]), {"fact-booking", "fact-actual"})
        self.assertEqual(booking["patient_display"]["patient_text"], context["notice"])
        self.assertIsNone(booking["patient_display"]["contact"]["who_contacts_whom"])
        self.assertEqual(after["patient_summary"]["next_arrangement"]["scheduled_start"], facts[2].scheduled_start)
        self.assertEqual(after["patient_summary"]["home"]["arrangement_notes"][0]["notice"], context["notice"])
        history = next(card for track in after["tracks"] for card in track["journey"] if booking["id"] in card["activity_ids"])
        self.assertEqual(history["status_note"], context["notice"])
        self.assertEqual(history["highlights"], [])
        self.assertEqual(booking["facts"][0]["status"], "planned")

    def test_negation_history_other_purpose_place_track_and_actual_time_do_not_suppress_booking(self):
        for label in ("negated", "historical", "purpose", "other_test", "organisation", "track", "actual_time", "no_actual_time", "episode", "performer", "contact_confirmation"):
            with self.subTest(label=label):
                sources, facts = fixture()
                changes = {
                    "negated": {"is_negated": True}, "historical": {"is_historical": True},
                    "purpose": {"activity_name": "Medication review telephone call"},
                    "other_test": {"activity_name": "Kidney test results call"},
                    "organisation": {"organization_id": "different-hospital"}, "track": {"care_track": "medication"},
                    "actual_time": {"occurred_at": "2026-05-19T12:25:00+03:00"},
                    "no_actual_time": {"occurred_at": None}, "performer": {"activity_name": "Nurse hearing test results call"},
                    "contact_confirmation": {"activity_name": "Follow-up telephone contact confirmation"},
                }.get(label, {})
                facts[1] = facts[1].model_copy(update=changes)
                if label == "episode":
                    sources[1] = sources[1].model_copy(update={"sourcePayload": {**sources[1].sourcePayload, "conditionEpisodeId": "other-episode"}})
                after = project(sources, facts)
                booking, actual = containing(after, "fact-booking"), containing(after, "fact-actual")
                self.assertNotEqual(booking["id"], actual["id"])
                self.assertEqual(booking["arrangement_context"]["state"], "scheduled")
                self.assertEqual(after["patient_summary"]["next_arrangement"]["activity_id"], booking["id"])
                self.assertEqual(after["patient_summary"]["arrangement_notes"], [])

    def test_explicit_completion_source_converges_and_keeps_future_nurse_call(self):
        sources, facts = fixture()
        before = project(sources, facts)
        sources[0] = sources[0].model_copy(update={"sourcePayload": {**sources[0].sourcePayload,
            "completionSourceId": "actual", "completionQuote": QUOTE}, "revisionId": "fulfilled"})
        facts[0] = facts[0].model_copy(update={"status": "completed", "source_revision": "fulfilled"})
        after = project(sources, facts, previous=before)
        booking = containing(after, "fact-booking")
        self.assertEqual(booking["id"], containing(before, "fact-booking")["id"])
        self.assertEqual(booking["id"], containing(after, "fact-actual")["id"])
        self.assertEqual(booking["status"], "completed")
        self.assertEqual(booking["arrangement_context"]["state"], "completed")
        self.assertEqual(after["patient_summary"]["arrangement_notes"], [])
        self.assertEqual(after["patient_summary"]["next_arrangement"]["scheduled_start"], facts[2].scheduled_start)

    def test_explicit_fulfills_relation_can_complete_a_still_planned_booking(self):
        sources, facts = fixture()
        link = {"relation": "fulfills-order", "recordKey": "booking"}
        sources[1] = sources[1].model_copy(update={"links": [link]})
        facts[1] = facts[1].model_copy(update={"source_links": [link]})
        after = project(sources, facts)
        activity = containing(after, "fact-booking")
        self.assertEqual(activity["id"], containing(after, "fact-actual")["id"])
        self.assertEqual(activity["status"], "performed")
        self.assertEqual(activity["arrangement_context"]["state"], "completed")
        self.assertEqual(after["patient_summary"]["arrangement_notes"], [])

    def test_unverified_completion_quote_is_not_identity_evidence(self):
        sources, facts = fixture()
        sources[0] = sources[0].model_copy(update={"sourcePayload": {**sources[0].sourcePayload,
            "completionSourceId": "actual", "completionQuote": "A different call took place."}})
        after = project(sources, facts)
        self.assertNotEqual(containing(after, "fact-booking")["id"], containing(after, "fact-actual")["id"])
        self.assertEqual(containing(after, "fact-booking")["arrangement_context"]["state"], "completion_unconfirmed")

    def test_a_source_completion_link_does_not_complete_every_call_in_the_document(self):
        sources, facts = fixture()
        link = {"relation": "fulfills-order", "recordKey": "booking"}
        sources[1] = sources[1].model_copy(update={"links": [link]})
        facts[1] = facts[1].model_copy(update={"source_links": [link]})
        other = fact(sources[1], fact_id="fact-other-call", activity_name="Medication review telephone call",
                     explicit_id="other-event", source_links=[link])
        after = project(sources, [*facts, other])
        self.assertEqual(containing(after, "fact-booking")["id"], containing(after, "fact-actual")["id"])
        self.assertNotEqual(containing(after, "fact-booking")["id"], containing(after, "fact-other-call")["id"])

    def test_two_matching_actual_calls_need_specific_completion_evidence(self):
        sources, facts = fixture()
        link = {"relation": "fulfills-order", "recordKey": "booking"}
        sources[1] = sources[1].model_copy(update={"links": [link]})
        facts[1] = facts[1].model_copy(update={"source_links": [link]})
        other = fact(sources[1], fact_id="fact-other-call", activity_name="Telephone assessment",
                     explicit_id="other-event", source_links=[link])
        after = project(sources, [*facts, other])
        self.assertNotEqual(containing(after, "fact-booking")["id"], containing(after, "fact-actual")["id"])
        self.assertNotEqual(containing(after, "fact-booking")["id"], containing(after, "fact-other-call")["id"])
        self.assertEqual(containing(after, "fact-booking")["status"], "planned")

    def test_old_mixed_saved_view_cannot_keep_a_certain_waiting_instruction(self):
        sources, facts = fixture()
        view = project(sources, facts)
        booking, actual = containing(view, "fact-booking"), containing(view, "fact-actual")
        booking["facts"].extend(deepcopy(actual["facts"]))
        for track in view["tracks"]:
            track["activities"] = [activity for activity in track["activities"] if activity["id"] != actual["id"]]
        add_care_steps(view, SNAPSHOT)
        self.assertEqual(booking["status"], "planned")
        self.assertEqual(booking["arrangement_context"]["state"], "completion_unconfirmed")
        self.assertIsNone(booking["patient_display"]["contact"]["who_contacts_whom"])
        self.assertEqual(view["patient_summary"]["next_arrangement"]["scheduled_start"], facts[2].scheduled_start)


if __name__ == "__main__":
    unittest.main()
