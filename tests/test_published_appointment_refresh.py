"""已发布预约的只读重整：身份归组可变，事实和审核记录不可变。"""
from copy import deepcopy
import unittest
from unittest.mock import patch

from pathway_generator.app import _reproject_published_view
from pathway_generator.knowledge_publication import load_published_knowledge_snapshot
from pathway_generator.models import BoundFact, Fact, SourceEnvelope
from pathway_generator.projection import PROJECTION_VERSION, build_pathway


AS_OF = "2026-05-03T12:00:00+03:00"
AUTHORED = "2026-05-01T10:00:00+03:00"
START = "2026-05-02T10:00:00+03:00"


class PublishedStore:
    """仅实现只读查询；意外写库调用会直接失败。"""

    def __init__(self, sources, *, edits=None, proposals=None):
        self.sources = [dict(source.model_dump(mode="json"), received_at=AUTHORED)
                        for source in sources]
        self.edits = edits or []
        self.proposals = proposals or []

    def source_history(self, patient_id):
        return deepcopy(self.sources)

    def published_history(self, patient_id):
        # 本组只读重整用例没有更早的发布；不能把当前来源冒充历史发布。
        return []

    def proposal_history(self, patient_id):
        return deepcopy(self.proposals)

    def proposal_edits(self, patient_id):
        return deepcopy(self.edits)

    def approved_relation_facts(self, patient_id, view):
        # 本组用例的已批准提案不含关系证据；真实存储此时同样返回空列表。
        return []

    def approved_proposal_edits(self, patient_id):
        approved = {row["proposal_id"] for row in self.proposals if row.get("status") == "approved"}
        return deepcopy([row for row in self.edits if row.get("proposal_id") in approved])


class PublishedAppointmentRefreshTests(unittest.TestCase):
    def setUp(self):
        self.knowledge = load_published_knowledge_snapshot()

    def source(self, key, text="A nurse follow-up call is booked.", **changes):
        values = dict(
            key=key, identity={"systemId": "hospital", "sourcePatientId": "local", "recordId": key},
            revisionId="r1", operation="create", organizationId="hospital", unitId="clinic",
            authorRole="Nurse", authoredAt=AUTHORED, clinicalTime=AUTHORED,
            sourcePayload={"content": text}, links=[],
        )
        values.update(changes)
        return SourceEnvelope.model_validate(values)

    def fact(self, source, fact_id, **changes):
        values = dict(
            fact_type="appointment", activity_type="contact", activity_name="Nurse follow-up call",
            care_track="respiratory", phase="recovery", status="booked",
            text=source.sourcePayload["content"], evidence_quotes=[source.sourcePayload["content"]],
            scheduled_start=START, scheduled_end="2026-05-02T11:00:00+03:00",
            explicit_id="same-appointment", patient_action=True,
        )
        values.update(changes)
        fact = Fact.model_validate(values)
        return BoundFact(
            **fact.model_dump(), fact_id=fact_id, source_key=source.key,
            source_revision=source.revisionId, source_identity=source.identity.token(),
            organization_id=source.organizationId, author_role=source.authorRole,
            authored_at=source.authoredAt, clinical_time=source.clinicalTime,
            received_at=AUTHORED, source_links=source.links,
        )

    def current(self, facts, sources):
        return build_pathway("patient", facts, sources, as_of=AS_OF, version=7,
                             knowledge_snapshot=self.knowledge)

    def published(self, facts, sources, *, split=False):
        view = self.current(facts, sources)
        if split:
            singles = []
            for fact in facts:
                for track in self.current([fact], sources)["tracks"]:
                    for activity in track["activities"]:
                        activity["id"] = "old-" + fact.fact_id
                        singles.append(activity)
                        if not any(saved["id"] == track["id"] for saved in view["tracks"]):
                            extra = deepcopy(track)
                            extra["activities"] = []
                            view["tracks"].append(extra)
            for track in view["tracks"]:
                track["activities"] = [activity for activity in singles if activity["track_id"] == track["id"]]
        keys = [source.key for source in sources]
        view.update(
            patient_name="Published patient", demo_context={"run_id": "unchanged-run", "index": 14},
            source_state={"received_keys": keys, "current_keys": keys, "received_count": len(keys)},
            last_update={"delivery_id": "medical-update-7", "changes": {"added": ["recorded-update"]}},
            generation={"model_calls": 0, "saved": "original"},
        )
        view["summary"]["projection_version"] = "2.1.8"
        return view

    def activities(self, view):
        return [activity for track in view["tracks"] for activity in track["activities"]]

    def test_merges_old_cards_using_the_same_published_facts_only(self):
        first, second = self.source("booking"), self.source("message")
        facts = [self.fact(first, "first"), self.fact(second, "second")]
        view = self.published(facts, [first, second], split=True)
        view["next_actions"] = [{"activity_id": activity["id"], "fact_id": activity["facts"][0]["fact_id"]}
                                for activity in self.activities(view)]
        original = deepcopy(view)
        store = PublishedStore([first, second])
        store_before = deepcopy(store.__dict__)

        result = _reproject_published_view("patient", view, store, self.knowledge)

        self.assertIsNotNone(result)
        self.assertEqual(len(self.activities(result)), 1)
        self.assertEqual({fact["fact_id"] for fact in self.activities(result)[0]["facts"]}, {"first", "second"})
        self.assertEqual(view, original)
        self.assertEqual(store.__dict__, store_before)
        for field in ("version", "as_of", "last_update", "source_state", "demo_context", "changes", "generation"):
            self.assertEqual(result[field], original[field], field)
        self.assertEqual(result["summary"]["projection_version"], "2.1.8")
        self.assertEqual(result["summary"]["projection_refresh_version"], PROJECTION_VERSION)
        self.assertEqual(result["summary"]["projection_refresh_applied_components"], 1)
        self.assertTrue(all(action["activity_id"] == self.activities(result)[0]["id"]
                            for action in result["next_actions"]))

    def test_unused_new_audit_copies_do_not_change_read_refresh_output(self):
        first, second = self.source("booking"), self.source("message")
        facts = [self.fact(first, "first"), self.fact(second, "second")]
        view = self.published(facts, [first, second], split=True)
        for activity in self.activities(view):
            activity["history"] = [{"version": 1, "activity": {"title": "Original saved history"}}]
        store = PublishedStore([first, second])
        actual = _reproject_published_view("patient", view, store, self.knowledge)
        def full_audit(*args, **kwargs):
            kwargs["build_audit"] = True
            return build_pathway(*args, **kwargs)
        with patch("pathway_generator.app.build_pathway", side_effect=full_audit):
            expected = _reproject_published_view("patient", view, store, self.knowledge)
        self.assertEqual(actual, expected)

    def test_unrelated_component_keeps_all_saved_fields_and_approved_wording(self):
        first, second, unrelated = self.source("booking"), self.source("message"), self.source("other", "A separate visit.")
        facts = [self.fact(first, "first"), self.fact(second, "second"),
                 self.fact(unrelated, "other", explicit_id="other-visit", scheduled_start="2026-05-08T09:00:00+03:00")]
        view = self.published(facts, [first, second, unrelated], split=True)
        other = next(activity for activity in self.activities(view) if activity["facts"][0]["fact_id"] == "other")
        other.update(title="Approved clear visit", patient_explanation="Keep this exact explanation.",
                     patient_wording_overrides={"title": "Approved clear visit"}, history=[{"original": "audit"}],
                     retained_extra={"nested": [1, 2]})
        store = PublishedStore([first, second, unrelated])

        result = _reproject_published_view("patient", view, store, self.knowledge)

        saved = next(activity for activity in self.activities(result) if activity["id"] == other["id"])
        self.assertEqual(saved, other)

    def test_formal_appointment_absorbs_general_notice_in_the_same_recorded_episode(self):
        formal = self.source("formal", sourcePayload={"content": "A nurse follow-up call is booked.",
            "recordType": "HospitalArrangement", "arrangementId": "same-appointment"})
        notice = self.source("notice", "The existing nurse follow-up call remains booked.")
        facts = [self.fact(formal, "formal", episode_id="recorded-episode"),
                 self.fact(notice, "notice", care_track="general", episode_id="recorded-episode")]
        view = self.published(facts, [formal, notice], split=True)
        self.assertEqual({track["id"] for track in view["tracks"]}, {"general", "respiratory"})

        result = _reproject_published_view("patient", view, PublishedStore([formal, notice]), self.knowledge)

        self.assertEqual(len(self.activities(result)), 1)
        self.assertEqual(self.activities(result)[0]["track_id"], "respiratory")
        self.assertEqual({track["id"] for track in result["tracks"]}, {"respiratory"})
        self.assertEqual(result["summary"]["projection_refresh_applied_components"], 1)
        self.assertEqual(result["summary"]["projection_refresh_blocked_components"], 0)

    def test_ambiguous_external_reference_keeps_the_split_component(self):
        lab, visit = self.source("lab", "Blood collection at 07:30."), self.source("visit", "Doctor review at 09:00.")
        facts = [self.fact(lab, "lab", explicit_id="lab", activity_type="test", activity_name="Blood collection",
                           scheduled_start="2026-05-02T07:30:00+03:00", scheduled_end=None),
                 self.fact(visit, "visit", explicit_id="visit", activity_name="Doctor review", scheduled_start="2026-05-02T09:00:00+03:00", scheduled_end=None)]
        view = self.published(facts, [lab, visit])
        merged = deepcopy(self.activities(view)[0])
        merged["facts"] = [fact.model_dump(mode="json") for fact in facts]
        view["tracks"][0]["activities"] = [merged, {"id": "external", "track_id": merged["track_id"], "facts": [],
            "relationships": [{"activity_id": merged["id"], "relation": "references"}]}]

        result = _reproject_published_view("patient", view, PublishedStore([lab, visit]), self.knowledge)

        self.assertEqual(self.activities(result), self.activities(view))
        self.assertEqual(result["projection_refresh_issues"][0]["code"], "published_activity_reference_conflict")

    def test_splits_two_distinct_pending_appointments_without_dropping_preparation(self):
        lab, visit, prep = self.source("lab", "Blood collection at 07:30."), self.source("visit", "Doctor review at 09:00."), self.source("prep", "Bring identification to both visits.")
        facts = [self.fact(lab, "lab", explicit_id="lab", activity_type="test", activity_name="Blood collection",
                           scheduled_start="2026-05-02T07:30:00+03:00", scheduled_end=None),
                 self.fact(visit, "visit", explicit_id="visit", activity_name="Doctor review", scheduled_start="2026-05-02T09:00:00+03:00", scheduled_end=None),
                 self.fact(prep, "prep", fact_type="instruction", activity_type="care", activity_name="Visit preparation",
                           status="active", explicit_id=None, scheduled_start=None, scheduled_end=None)]
        view = self.published(facts, [lab, visit, prep])
        merged = deepcopy(self.activities(view)[0])
        merged["facts"] = [fact.model_dump(mode="json") for fact in facts]
        merged["source_keys"] = [lab.key, visit.key, prep.key]
        view["tracks"][0]["activities"] = [merged]

        result = _reproject_published_view("patient", view, PublishedStore([lab, visit, prep]), self.knowledge)

        self.assertIsNotNone(result)
        self.assertEqual({fact["fact_id"] for activity in self.activities(result) for fact in activity["facts"]}, {"lab", "visit", "prep"})
        bookings = [activity for activity in self.activities(result) if any(fact["fact_type"] == "appointment" for fact in activity["facts"])]
        self.assertEqual(len(bookings), 2)
        self.assertEqual({activity["planned_start"] for activity in bookings},
                         {"2026-05-02T07:30:00+03:00", "2026-05-02T09:00:00+03:00"})

    def test_approved_ambiguous_component_is_retained_while_other_safe_component_changes(self):
        sources = [self.source(key) for key in ("first", "second", "third", "fourth")]
        facts = [self.fact(source, source.key, explicit_id="pair-one" if index < 2 else "pair-two",
                           scheduled_start=START if index < 2 else "2026-05-02T12:00:00+03:00")
                 for index, source in enumerate(sources)]
        view = self.published(facts, sources, split=True)
        edited = next(activity for activity in self.activities(view) if activity["facts"][0]["fact_id"] == "first")
        edited["title"] = "Approved wording for first fact only"
        store = PublishedStore(sources, proposals=[{"proposal_id": "approved", "status": "approved"}], edits=[{
            "proposal_id": "approved", "activity_id": edited["id"], "field": "title", "new_title": edited["title"],
        }])

        result = _reproject_published_view("patient", view, store, self.knowledge)

        self.assertEqual(len(self.activities(result)), 3)
        self.assertEqual(next(activity for activity in self.activities(result) if activity["id"] == edited["id"]), edited)
        self.assertEqual(result["summary"]["projection_refresh_applied_components"], 1)
        self.assertEqual(result["summary"]["projection_refresh_blocked_components"], 1)
        issue = result["projection_refresh_issues"][0]
        self.assertEqual(issue["code"], "published_wording_identity_conflict")
        self.assertEqual(issue["saved_wording"][0]["saved_wording"], {"title": edited["title"]})
        merged = next(activity for activity in self.activities(result) if {fact["fact_id"] for fact in activity["facts"]} == {"third", "fourth"})
        self.assertNotEqual(merged["title"], edited["title"])

    def test_pending_and_factless_failed_sources_cannot_supply_rebuild_content(self):
        first, second = self.source("booking"), self.source("message")
        failed = self.source("failed", "A completion claim that was not extracted.")
        pending = self.source("pending", "An unreviewed replacement.", revisionId="r2", predecessorRevisionId="r1", operation="correct")
        facts = [self.fact(first, "first"), self.fact(second, "second")]
        view = self.published(facts, [first, second], split=True)
        view["source_state"]["received_keys"].append(failed.key)
        store = PublishedStore([first, second, failed, pending])
        real_build = build_pathway
        seen = []

        def checked_build(patient_id, supplied_facts, supplied_sources, **options):
            seen.extend(source.key for source in supplied_sources)
            return real_build(patient_id, supplied_facts, supplied_sources, **options)

        with patch("pathway_generator.app.build_pathway", side_effect=checked_build):
            result = _reproject_published_view("patient", view, store, self.knowledge)

        self.assertIsNotNone(result)
        self.assertEqual(set(seen), {first.key, second.key})
        self.assertNotIn("pending", str(result))
        self.assertNotIn("A completion claim", str(result))

    def test_source_revision_identity_and_receipt_must_match_the_published_boundary(self):
        first, second = self.source("booking"), self.source("message")
        facts = [self.fact(first, "first"), self.fact(second, "second")]
        view = self.published(facts, [first, second], split=True)
        for field, replacement in (("revisionId", "unreviewed-r2"),
                                   ("identity", {"systemId": "other", "sourcePatientId": "other", "recordId": "other"}),
                                   ("received_at", "2026-05-04T12:00:00+03:00")):
            with self.subTest(field=field):
                store = PublishedStore([first, second])
                store.sources[0][field] = replacement
                self.assertIsNone(_reproject_published_view("patient", view, store, self.knowledge))

    def test_old_planned_and_completed_single_card_is_not_split(self):
        first, second = self.source("booking"), self.source("completion", "The nurse call was completed.")
        facts = [self.fact(first, "first"), self.fact(second, "second", status="completed", patient_action=False)]
        view = self.published(facts, [first, second])
        self.assertEqual(len(self.activities(view)), 1)
        before = deepcopy(view)

        self.assertIsNone(_reproject_published_view("patient", view, PublishedStore([first, second]), self.knowledge))
        self.assertEqual(view, before)

    def test_rebuild_cannot_change_or_drop_a_published_fact(self):
        first, second = self.source("booking"), self.source("message")
        facts = [self.fact(first, "first"), self.fact(second, "second")]
        view = self.published(facts, [first, second], split=True)
        for mutation in ("change", "drop"):
            with self.subTest(mutation=mutation):
                unsafe = self.current(facts, [first, second])
                rows = self.activities(unsafe)[0]["facts"]
                if mutation == "change":
                    rows[0]["status"] = "cancelled"
                else:
                    rows.pop()
                with patch("pathway_generator.app.build_pathway", return_value=unsafe):
                    self.assertIsNone(_reproject_published_view("patient", view, PublishedStore([first, second]), self.knowledge))


if __name__ == "__main__":
    unittest.main()
