"""正式预约与多份复述的稳定身份；不以技术检查代替患者体验验收。"""
from copy import deepcopy
from itertools import permutations
import unittest

from pathway_generator.arrangement_resolution import is_actual_contact
from pathway_generator.app import _reproject_published_view
from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.projection import build_pathway, _group_facts
from pathway_generator.publication_reads import VerifiedPublicationReads, published_identity_evidence
from pathway_generator.source_coverage import recover_published_coverage


START = "2026-02-10T10:00:00+02:00"
END = "2026-02-10T11:00:00+02:00"
KNOWN = "2026-02-04T12:57:00+02:00"
BOOKED = "A nurse follow-up telephone call is booked for 10 February 2026 between 10:00 and 11:00."
RECAP = "The existing nurse follow-up arrangement for 10 February 2026 between 10:00 and 11:00 remains unchanged."
ACTUAL = "Nurse follow-up telephone call: the patient reports improvement."
SNAPSHOT = {"snapshot_id": "offline-recorded-appointments", "links": {
    "version": "offline", "catalogId": "offline", "sources": [], "entries": []},
    "explanations": {"catalogId": "patient-explanations", "version": "offline", "entries": [], "sources": []}}


def source(key, content, **updates):
    fields = dict(key=key, identity={"systemId": "clinic", "sourcePatientId": "patient", "recordId": key},
        revisionId="original", operation="create", organizationId="clinic", unitId="clinic",
        authorRole="Physician", authoredAt=KNOWN, clinicalTime=KNOWN,
        sourcePayload={"content": content, "conditionEpisodeId": "episode"})
    fields.update(updates)
    return SourceEnvelope(**fields)


def fact(owner, **updates):
    fields = dict(fact_id="fact-" + owner.key, source_key=owner.key, source_identity=owner.identity.token(),
        source_revision=owner.revisionId, source_links=owner.links, organization_id=owner.organizationId,
        author_role=owner.authorRole, authored_at=owner.authoredAt, clinical_time=owner.clinicalTime,
        received_at=owner.authoredAt, fact_type="appointment", activity_type="contact",
        activity_name="Nurse follow-up", text=owner.sourcePayload["content"],
        evidence_quotes=[owner.sourcePayload["content"]], care_track="respiratory", phase="ongoing",
        episode_id=owner.sourcePayload.get("conditionEpisodeId"), status="booked", patient_action=True,
        scheduled_start=START, scheduled_end=END)
    fields.update(updates)
    return BoundFact(**fields)


def fixture(count=2, completed=False):
    anchor = source("formal", BOOKED)
    anchor.sourcePayload.update(recordType="HospitalArrangement", kind="appointment", arrangementId="followup-1",
        scheduledStart=START, scheduledEnd=END, location="Telephone", status="fulfilled" if completed else "booked")
    rows = [fact(anchor, explicit_id="followup-1", status="completed" if completed else "booked")]
    sources = [anchor]
    for i in range(count):
        notice = source("notice-" + str(i), RECAP)
        sources.append(notice)
        rows.append(fact(notice, care_track="general" if i % 2 else "respiratory"))
    return sources, rows


def grouped(sources, rows):
    return _group_facts(rows, {s.key: s for s in sources}, [])


def memberships(groups):
    return {frozenset(f.fact_id for f in group) for group in groups}


class RecordedAppointmentIdentityTests(unittest.TestCase):
    def changed_booking(self, *, status="booked", start="2026-02-10T09:30:00+02:00", end=None):
        sources, rows = fixture(1)
        old = build_pathway("patient", rows, sources, as_of=KNOWN, version=1, knowledge_snapshot=SNAPSHOT)
        original = sources[0]
        changed = original.model_copy(deep=True, update={"key": "formal-corrected", "revisionId": "corrected",
            "operation": "correct", "predecessorRevisionId": "original", "authoredAt": "2026-02-04T13:10:00+02:00"})
        changed.sourcePayload.update(scheduledStart=start, scheduledEnd=end, status=status)
        current = [fact(changed, explicit_id="followup-1", status=status, scheduled_start=start, scheduled_end=end), rows[1]]
        all_sources = [dict(s.model_dump(mode="json"), received_at=s.authoredAt) for s in [*sources, changed]]
        old_coverage = recover_published_coverage(old, all_sources)
        self.assertTrue(old_coverage.complete)
        evidence = published_identity_evidence({"view": old}, old_coverage)
        unmerged = build_pathway("patient", current, [changed, sources[1]],
            as_of=changed.authoredAt, version=2, knowledge_snapshot=SNAPSHOT)
        coverage = recover_published_coverage(unmerged, all_sources, published_history=[{"view": old, "revision": 1}])
        self.assertTrue(coverage.complete)
        return sources, rows, changed, current, coverage, evidence, old, unmerged

    def changed_view(self, current, coverage, evidence):
        return build_pathway("patient", current, [], as_of="2026-02-04T13:10:00+02:00", version=2,
            knowledge_snapshot=SNAPSHOT, coverage=coverage, historical_evidence=evidence)

    def test_published_old_notification_keeps_identity_after_unknown_end_cancel_and_fulfilment(self):
        for status, start, end in (("booked", "2026-02-10T09:30:00+02:00", None),
                                   ("cancelled", START, END), ("completed", START, END),
                                   ("booked", "2026-02-11T10:00:00+02:00", None)):
            with self.subTest(status=status, start=start):
                _, _, _, current, coverage, evidence, _, _ = self.changed_booking(status=status, start=start, end=end)
                view = self.changed_view(current, coverage, [evidence])
                cards = [a for t in view["tracks"] for a in t["activities"]]
                self.assertEqual(len(cards), 1)
                self.assertEqual(cards[0]["status"], status)
                self.assertEqual(cards[0]["planned_start"], start)
                self.assertEqual(cards[0]["planned_end"], end)
                self.assertEqual({f["fact_id"] for f in cards[0]["facts"]}, {f.fact_id for f in current})
                self.assertFalse(any(is_actual_contact(f) for f in cards[0]["facts"]))

    def test_received_original_or_previous_grouping_without_published_facts_cannot_supply_identity(self):
        _, _, _, current, coverage, evidence, old, _ = self.changed_booking()
        for historical in ([], [{**evidence, "view": {**evidence["view"], "tracks": []}}]):
            with self.subTest(historical=historical):
                view = build_pathway("patient", current, [], as_of="2026-02-04T13:10:00+02:00", version=2,
                    previous=old, knowledge_snapshot=SNAPSHOT, coverage=coverage, historical_evidence=historical)
                self.assertEqual(sum(len(t["activities"]) for t in view["tracks"]), 2)

    def test_different_root_episode_patient_and_late_notice_do_not_borrow_old_window(self):
        for variant in ("id", "patient", "episode", "late", "unlinked", "future", "incomplete"):
            with self.subTest(variant=variant):
                _, _, changed, current, coverage, evidence, _, _ = self.changed_booking()
                if variant == "id":
                    changed.sourcePayload["arrangementId"] = "another-followup"
                    current[0] = current[0].model_copy(update={"explicit_id": "another-followup"})
                    coverage.current_sources[0 if coverage.current_sources[0]["key"] == changed.key else 1]["sourcePayload"]["arrangementId"] = "another-followup"
                elif variant == "patient":
                    raw = evidence["view"]["tracks"][0]["activities"][0]["facts"][0]
                    raw["source_identity"][1] = "someone-else"
                elif variant == "episode":
                    for track in evidence["view"]["tracks"]:
                        for activity in track["activities"]:
                            for row in activity["facts"]:
                                row["episode_id"] = "other-episode"
                elif variant == "late":
                    current[1] = current[1].model_copy(update={"authored_at": changed.authoredAt, "received_at": changed.authoredAt})
                elif variant == "unlinked":
                    coverage.lineage = []
                elif variant == "future":
                    evidence["revision"] = 2
                else:
                    evidence["appointment_sources"] = []
                coverage.facts = current
                view = self.changed_view(current, coverage, [evidence])
                self.assertEqual(sum(len(t["activities"]) for t in view["tracks"]), 2)

    def test_new_booking_at_old_time_does_not_steal_the_old_notification(self):
        sources, rows, changed, current, coverage, evidence, _, _ = self.changed_booking()
        extra = sources[0].model_copy(deep=True, update={"key": "other-formal",
            "identity": sources[0].identity.model_copy(update={"recordId": "other-formal"}),
            "authoredAt": changed.authoredAt})
        extra.sourcePayload["arrangementId"] = "new-followup"
        current.append(fact(extra, explicit_id="new-followup"))
        coverage.facts = current
        coverage.current_sources.append(dict(extra.model_dump(mode="json"), received_at=extra.authoredAt))
        view = self.changed_view(current, coverage, [evidence])
        cards = [a for t in view["tracks"] for a in t["activities"]]
        self.assertEqual(len(cards), 2)
        original = next(a for a in cards if any(f["explicit_id"] == "followup-1" for f in a["facts"]))
        self.assertIn(rows[1].fact_id, {f["fact_id"] for f in original["facts"]})

    def test_intermediate_published_unknown_end_blocks_later_old_window_recap(self):
        sources, _, middle, current, coverage, evidence, _, _ = self.changed_booking()
        # 原10–11已被09:30取代，其后才发的通知仍错误复述10–11。
        notice = sources[1].model_copy(deep=True, update={"authoredAt": "2026-02-04T13:20:00+02:00"})
        notice_fact = fact(notice)
        middle_view = build_pathway("patient", [current[0]], [middle], as_of=middle.authoredAt,
            version=2, knowledge_snapshot=SNAPSHOT)
        newest = middle.model_copy(deep=True, update={"key": "formal-latest", "revisionId": "latest",
            "predecessorRevisionId": "corrected", "authoredAt": "2026-02-04T13:30:00+02:00"})
        newest.sourcePayload.update(scheduledStart="2026-02-10T12:00:00+02:00", scheduledEnd=None)
        newest_fact = fact(newest, explicit_id="followup-1", scheduled_start="2026-02-10T12:00:00+02:00", scheduled_end=None)
        all_sources = [dict(s.model_dump(mode="json"), received_at=s.authoredAt) for s in [sources[0], middle, newest, notice]]
        middle_coverage = recover_published_coverage(middle_view, all_sources)
        self.assertTrue(middle_coverage.complete)
        middle_evidence = published_identity_evidence({"view": middle_view}, middle_coverage)
        current_view = build_pathway("patient", [newest_fact, notice_fact], [newest, notice],
            as_of=newest.authoredAt, version=3, knowledge_snapshot=SNAPSHOT)
        current_coverage = recover_published_coverage(current_view, all_sources)
        final = build_pathway("patient", current_coverage.facts, [], as_of=newest.authoredAt, version=3,
            knowledge_snapshot=SNAPSHOT, coverage=current_coverage,
            historical_evidence=[evidence, middle_evidence])
        self.assertEqual(sum(len(t["activities"]) for t in final["tracks"]), 2)

    def test_read_cache_recovers_only_verified_old_appointment_facts(self):
        sources, _, changed, current, coverage, _, old, unmerged = self.changed_booking()
        source_rows = [dict(s.model_dump(mode="json"), received_at=s.authoredAt) for s in [*sources, changed]]
        recovered, evidence = VerifiedPublicationReads().read(unmerged, source_rows,
            history_loader=lambda: [{"view": old, "revision": 1}])
        self.assertTrue(recovered.complete)
        view = self.changed_view(current, recovered, evidence)
        self.assertEqual(sum(len(t["activities"]) for t in view["tracks"]), 1)
        damaged = deepcopy(old)
        damaged["tracks"][0]["activities"][0]["facts"][0]["source_revision"] = "not-published"
        _, unsafe = VerifiedPublicationReads().read(unmerged, source_rows,
            history_loader=lambda: [{"view": damaged, "revision": 1}])
        view = self.changed_view(current, coverage, unsafe)
        self.assertEqual(sum(len(t["activities"]) for t in view["tracks"]), 2)

    def test_read_reprojection_merges_identity_but_keeps_unassignable_approved_edit(self):
        _, _, _, _, coverage, evidence, _, view = self.changed_booking()
        view["summary"]["projection_version"] = "older-identity-rule"
        cards = [a for t in view["tracks"] for a in t["activities"]]
        notice = next(a for a in cards if not any(f.get("explicit_id") for f in a["facts"]))
        formal = next(a for a in cards if any(f.get("explicit_id") for f in a["facts"]))

        class ReadOnlyStore:
            def __init__(self, edited=False):
                self.edited = edited
            def proposal_history(self, _patient):
                return [{"proposal_id": "approved", "status": "approved"}] if self.edited else []
            def proposal_edits(self, _patient):
                return [{"proposal_id": "approved", "activity_id": notice["id"], "field": "title",
                         "new_title": "Confirmed wording for this message"}] if self.edited else []
            def approved_proposal_edits(self, _patient):
                return self.proposal_edits(_patient)

        original = deepcopy(view)
        refreshed = _reproject_published_view("patient", view, ReadOnlyStore(), SNAPSHOT,
            coverage=coverage, historical_evidence=[evidence])
        merged = [a for t in refreshed["tracks"] for a in t["activities"]]
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["id"], formal["id"])
        self.assertEqual({f["fact_id"] for f in merged[0]["facts"]},
                         {f["fact_id"] for a in cards for f in a["facts"]})
        self.assertEqual(view, original)
        notice["title"] = "Confirmed wording for this message"
        original = deepcopy(view)
        blocked = _reproject_published_view("patient", view, ReadOnlyStore(True), SNAPSHOT,
            coverage=coverage, historical_evidence=[evidence])
        self.assertEqual(sum(len(t["activities"]) for t in blocked["tracks"]), 2)
        self.assertEqual(blocked["projection_refresh_issues"][0]["code"], "published_wording_identity_conflict")
        self.assertEqual(view, original)

    def test_more_corroboration_and_order_keep_one_identity(self):
        sources, rows = fixture(3)
        for order in permutations(rows):
            with self.subTest(order=[f.fact_id for f in order]):
                groups = grouped(list(reversed(sources)), list(order))
                self.assertEqual(memberships(groups), {frozenset(f.fact_id for f in rows)})

    def test_completed_booking_and_preparation_are_not_an_actual_call(self):
        sources, rows = fixture(completed=True)
        preparation = fact(sources[0], fact_id="preparation", fact_type="instruction", status="completed",
            explicit_id="followup-1", scheduled_start=None, scheduled_end=None,
            activity_name="Nurse follow-up call preparation", text="No travel or fasting is needed.")
        rows.append(preparation)
        self.assertFalse(is_actual_contact(rows[0].model_dump()))
        self.assertFalse(is_actual_contact(preparation.model_dump()))
        self.assertEqual(len(grouped(sources, rows)), 1)
        view = build_pathway("patient", rows, sources, as_of="2026-02-10T11:20:00+02:00", version=1,
                             knowledge_snapshot=SNAPSHOT)
        cards = [a for t in view["tracks"] for a in t["activities"]]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["status"], "completed")
        self.assertFalse(any(is_actual_contact(f) for f in cards[0]["facts"]))

    def test_verified_actual_completion_can_be_shared_only_after_identity_is_established(self):
        sources, rows = fixture(completed=True)
        actual = source("actual", ACTUAL, authoredAt="2026-02-10T10:20:00+02:00",
                        clinicalTime="2026-02-10T10:15:00+02:00")
        sources[0].sourcePayload.update(completionSourceId=actual.key, completionQuote=ACTUAL)
        actual_fact = fact(actual, fact_type="communication", status="performed", scheduled_start=None,
            scheduled_end=None, occurred_at=actual.clinicalTime, activity_name="Nurse follow-up telephone call")
        sources.append(actual); rows.append(actual_fact)
        self.assertEqual(len(grouped(sources, rows)), 1)
        sources[0].sourcePayload["completionQuote"] = "A different conversation."
        groups = grouped(sources, rows)
        self.assertEqual(len(groups), 2)
        self.assertTrue(any([f.fact_id for f in group] == [actual_fact.fact_id] for group in groups))

    def test_two_different_formal_ids_do_not_supply_a_unique_anchor(self):
        sources, rows = fixture(1)
        other = sources[0].model_copy(deep=True, update={"key": "other-formal",
            "identity": sources[0].identity.model_copy(update={"recordId": "other-formal"})})
        other.sourcePayload["arrangementId"] = "another-followup"
        sources.append(other); rows.append(fact(other, explicit_id="another-followup"))
        self.assertEqual(len(grouped(sources, rows)), 3)

    def test_missing_or_conflicting_context_never_uses_weak_fallback(self):
        variants = [
            {"episode_id": "other"}, {"episode_id": None}, {"source_revision": "wrong"},
            {"scheduled_end": None}, {"scheduled_start": "2026-02-10"},
            {"scheduled_start": "2026-02-17T10:00:00+02:00", "scheduled_end": "2026-02-17T11:00:00+02:00"},
            {"activity_name": "Doctor follow-up", "text": RECAP.replace("nurse", "doctor")},
            {"activity_name": "Nurse medication review", "text": RECAP.replace("follow-up", "medication review")},
            {"text": RECAP.replace("nurse follow-up", "nurse in-person follow-up")},
            {"text": "A nurse follow-up call is planned.", "evidence_quotes": ["A nurse follow-up call is planned."]},
            {"is_negated": True}, {"is_historical": True},
        ]
        for updates in variants:
            with self.subTest(updates=updates):
                sources, rows = fixture(1)
                rows[1] = rows[1].model_copy(update=updates)
                if "text" in updates:
                    sources[1].sourcePayload["content"] = updates["text"]
                    rows[1] = rows[1].model_copy(update={"evidence_quotes": [updates["text"]]})
                self.assertEqual(len(grouped(sources, rows)), 2)

    def test_wrong_patient_and_unverified_formal_id_cannot_supply_identity(self):
        sources, rows = fixture(1)
        different = source("other-patient", RECAP,
            identity={"systemId": "clinic", "sourcePatientId": "other", "recordId": "other-patient"})
        self.assertEqual(len(grouped([sources[0], different], [rows[0], fact(different)])), 2)
        # 同时存在三份相似通知，但原来源没有该编号，不能把模型标签当正式依据。
        sources, rows = fixture(2)
        sources[0].sourcePayload["arrangementId"] = "different-source-id"
        self.assertEqual(len(grouped(sources, rows)), 3)

    def test_another_organization_or_service_unit_cannot_borrow_same_time_recap(self):
        for field in ("organizationId", "unitId"):
            with self.subTest(field=field):
                sources, rows = fixture(1)
                setattr(sources[1], field, "other-service")
                rows[1] = fact(sources[1])
                self.assertEqual(len(grouped(sources, rows)), 2)

    def test_scoped_link_does_not_lend_its_quote_to_another_appointment(self):
        sources, rows = fixture(1)
        other_text = "A separate nurse follow-up is booked for 17 February 2026 between 10:00 and 11:00."
        sources[1].sourcePayload["content"] += "\n" + other_text
        sources[1].links = [{"relation": "corroborates-same-arrangement", "recordKey": sources[0].key,
            "revisionId": "original", "ownQuote": RECAP, "targetText": BOOKED}]
        other = fact(sources[1], fact_id="separate-appointment", text=other_text,
            evidence_quotes=[sources[1].sourcePayload["content"]], scheduled_start="2026-02-17T10:00:00+02:00",
            scheduled_end="2026-02-17T11:00:00+02:00")
        groups = grouped(sources, [*rows, other])
        self.assertEqual(memberships(groups), {frozenset(f.fact_id for f in rows), frozenset({other.fact_id})})

    def test_shared_unchanged_care_paragraph_is_not_appointment_recap_evidence(self):
        for wording in (
            "A separate nurse follow-up is booked for 10 February 2026 between 10:00 and 11:00.",
            "A nurse follow-up call is planned for 10 February 2026 between 10:00 and 11:00.",
        ):
            for recap in ("The rest and fluid instructions remain unchanged.", "The nurse follow-up advice remains unchanged."):
                with self.subTest(wording=wording, recap=recap):
                    sources, rows = fixture(1)
                    content = recap + "\n" + wording
                    sources[1].sourcePayload["content"] = content
                    rows[1] = rows[1].model_copy(update={"text": wording, "evidence_quotes": [content]})
                    self.assertEqual(len(grouped(sources, rows)), 2)

    def test_quote_cannot_supply_a_different_recorded_date_or_clock(self):
        for quote in (RECAP.replace("10 February", "17 February"), RECAP.replace("11:00", "12:00")):
            with self.subTest(quote=quote):
                sources, rows = fixture(1)
                sources[1].sourcePayload["content"] = quote
                rows[1] = rows[1].model_copy(update={"text": quote, "evidence_quotes": [quote]})
                self.assertEqual(len(grouped(sources, rows)), 2)

    def test_short_fact_with_shared_document_cannot_borrow_the_scoped_date(self):
        sources, rows = fixture(1)
        sources[1].links = [{"relation": "corroborates-same-arrangement", "recordKey": sources[0].key,
            "revisionId": "original", "ownQuote": RECAP, "targetText": BOOKED}]
        other_text = "A separate nurse follow-up is booked for 17 February 2026 between 10:00 and 11:00."
        sources[1].sourcePayload["content"] += "\n" + other_text
        other = fact(sources[1], fact_id="short-other-appointment", text="Nurse follow-up.",
            evidence_quotes=[sources[1].sourcePayload["content"]], scheduled_start="2026-02-17T10:00:00+02:00",
            scheduled_end="2026-02-17T11:00:00+02:00")
        self.assertEqual(memberships(grouped(sources, [*rows, other])),
                         {frozenset(f.fact_id for f in rows), frozenset({other.fact_id})})

    def test_same_time_short_fact_is_not_uniquely_bound_by_shared_scope(self):
        sources, rows = fixture(1)
        sources[1].links = [{"relation": "corroborates-same-arrangement", "recordKey": sources[0].key,
            "revisionId": "original", "ownQuote": RECAP, "targetText": BOOKED}]
        other = fact(sources[1], fact_id="short-other-appointment", text="Nurse follow-up.")
        self.assertEqual(len(grouped(sources, [*rows, other])), 3)

    def test_formal_clock_representation_may_differ_without_changing_the_instant(self):
        sources, rows = fixture(1)
        sources[0].sourcePayload.update(scheduledStart="2026-02-10T08:00:00Z", scheduledEnd="2026-02-10T09:00:00Z")
        self.assertEqual(len(grouped(sources, rows)), 1)

    def test_scoped_link_enforces_version_identity_and_both_quotes(self):
        variants = [
            {"revisionId": "wrong"}, {"revisionId": ""}, {"targetSystemId": "wrong"},
            {"targetSourcePatientId": "wrong"}, {"targetRecordId": "wrong"},
            {"ownQuote": "invented"}, {"targetText": "invented"}, {"ownQuote": ""},
        ]
        for changes in variants:
            with self.subTest(changes=changes):
                sources, rows = fixture(1)
                sources[1].links = [{"relation": "corroborates-same-arrangement", "recordKey": sources[0].key,
                    "revisionId": "original", "ownQuote": RECAP, "targetText": BOOKED, **changes}]
                self.assertEqual(len(grouped(sources, rows)), 2)

    def test_unscoped_document_link_cannot_join_two_independent_appointments(self):
        sources, rows = fixture(1)
        sources[1].links = [{"relation": "corroborates-same-arrangement", "recordKey": sources[0].key}]
        other_text = "A separate nurse follow-up is booked for 17 February 2026 between 10:00 and 11:00."
        sources[1].sourcePayload["content"] += "\n" + other_text
        other = fact(sources[1], fact_id="separate-appointment", text=other_text, evidence_quotes=[other_text],
            scheduled_start="2026-02-17T10:00:00+02:00", scheduled_end="2026-02-17T11:00:00+02:00")
        self.assertEqual(memberships(grouped(sources, [*rows, other])),
                         {frozenset(f.fact_id for f in rows), frozenset({other.fact_id})})

    def test_incremental_and_import_keep_the_same_appointment_and_all_original_facts(self):
        sources, rows = fixture(3)
        original = deepcopy(rows)
        before = build_pathway("patient", rows[:2], sources[:2], as_of=KNOWN, version=1, knowledge_snapshot=SNAPSHOT)
        after = build_pathway("patient", rows, sources, as_of=KNOWN, version=2, previous=before,
                              knowledge_snapshot=SNAPSHOT)
        imported = build_pathway("patient", list(reversed(rows)), list(reversed(sources)), as_of=KNOWN, version=2,
                                 knowledge_snapshot=SNAPSHOT)
        cards = lambda view: [a for t in view["tracks"] for a in t["activities"]]
        self.assertEqual(cards(before)[0]["id"], cards(after)[0]["id"])
        self.assertEqual(cards(after)[0]["id"], cards(imported)[0]["id"])
        self.assertEqual(memberships([[BoundFact.model_validate(f) for f in a["facts"]] for a in cards(after)]),
                         {frozenset(f.fact_id for f in rows)})
        self.assertEqual(rows, original)


if __name__ == "__main__":
    unittest.main()
