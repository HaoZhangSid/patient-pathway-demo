"""核对病程阶段，不把分类、补记或条件说明误当正在治疗。"""
from copy import deepcopy
import unittest

from pathway_generator.episode_state import refresh_episode_state
from pathway_generator.instruction_applicability import annotate_applicability
from pathway_generator.overview import build_overview


EARLY = "2026-05-20T09:00:00+03:00"
END = "2026-05-20T10:00:00+03:00"
LATER = "2026-05-20T12:00:00+03:00"
AS_OF = "2026-05-20T14:00:00+03:00"


def fact(identifier, *, episode="episode-a", track="acute", **changes):
    return {"fact_id": identifier, "source_key": identifier, "source_revision": "r1",
            "source_identity": ["clinic", "local-p", identifier],
            "authored_at": EARLY, "received_at": EARLY, "clinical_time": EARLY,
            "fact_type": "context", "activity_type": "background", "activity_name": identifier,
            "episode_id": episode, "care_track": track, "phase": "treatment", "status": "confirmed",
            "text": "Earlier recorded information.", "patient_action": False,
            "responsible_party": "unknown", "is_historical": False, "is_negated": False, **changes}


def closure(identifier="closed", **changes):
    values = dict(fact_type="outcome", activity_type="care", status="confirmed",
                  text="The acute episode is resolved.", authored_at=END, received_at=END,
                  clinical_time=END, phase="recovery")
    values.update(changes)
    return fact(identifier, **values)


def make_view(*facts):
    tracks, documents = {}, {}
    for row in facts:
        item = {"id": "act-" + row["fact_id"], "track_id": row["care_track"],
                "title": row["activity_name"], "text": row["text"], "facts": [row],
                "status": row["status"], "phase": row["phase"], "clinical_time": row["clinical_time"],
                "activity_type": row["activity_type"], "source_keys": [row["source_key"]],
                "display_kind": "context" if row["fact_type"] == "context" else "instructions",
                "planned_start": row.get("scheduled_start"), "planned_end": None}
        tracks.setdefault(row["care_track"], {"id": row["care_track"], "status": "active",
                          "current_stage": row["phase"], "activities": []})["activities"].append(item)
        documents[row["source_key"]] = {"source_identity": row["source_identity"],
            "source_revision": row["source_revision"], "operation": "create", "content": row["text"],
            "conditionEpisodeId": row["episode_id"], "authored_at": row["authored_at"]}
    return {"patient_id": "synthetic-patient", "as_of": AS_OF, "tracks": list(tracks.values()),
            "source_documents": documents, "summary": {"active_tracks": list(tracks)}}


def refresh(view):
    rows = [a for t in view["tracks"] for a in t["activities"]]
    annotate_applicability(rows, view["as_of"], view["source_documents"])
    refresh_episode_state(view)
    return {f["fact_id"]: a["episode_care"]["facts"][f["fact_id"]]
            for a in rows for f in a["facts"]}


class EpisodeStateTests(unittest.TestCase):
    def arrangement_view(self):
        quote = "The nurse follow-up call was booked for 20 May between 10:00 and 11:00."
        period = {"scheduled_start": "2026-05-20T10:00:00+03:00", "scheduled_end": "2026-05-20T11:00:00+03:00"}
        parent = fact("parent", fact_type="appointment", activity_type="contact", activity_name="Nurse follow-up",
                      status="booked", text=quote, evidence_quotes=[quote], **period)
        anchor = fact("formal", episode=None, fact_type="appointment", activity_type="contact", activity_name="Nurse follow-up",
                      status="booked", text=quote, evidence_quotes=[quote], explicit_id="arrangement-1", **period)
        view = make_view(parent, anchor, closure())
        track = view["tracks"][0]
        track["activities"][0]["facts"].extend(track["activities"].pop(1)["facts"])
        view["source_documents"]["formal"].update(arrangementId="arrangement-1", kind="appointment", recordType="HospitalArrangement",
            scheduledStart=period["scheduled_start"], scheduledEnd=period["scheduled_end"], preparation=quote,
            links=[{"relation": "corroborates-same-arrangement", "recordKey": "parent"}])
        return view

    def test_same_episode_closes_across_display_categories(self):
        view = make_view(fact("background", track="general"), closure())
        before = deepcopy([a["facts"] for t in view["tracks"] for a in t["activities"]])
        states = refresh(view)
        self.assertEqual(states["background"]["state"], "completed")
        self.assertTrue(all(t["status"] == "completed" for t in view["tracks"]))
        result = build_overview(view, {})
        self.assertEqual(result["kind"], "complete")
        # 首页用记录写明结束的时间判断“刚结束”（30 天内）还是“没有进行中的路径”。
        self.assertEqual(result["ended_at"], END)
        self.assertEqual(view["summary"]["active_tracks"], [])
        self.assertEqual([a["facts"] for t in view["tracks"] for a in t["activities"]], before)

    def test_mixed_episode_same_category_keeps_only_open_episode_current(self):
        old = fact("old", track="general")
        current = fact("long-term", episode="episode-b", track="general", fact_type="diagnosis",
                       activity_type="diagnosis", status="active", phase="ongoing", text="Ongoing recorded care.")
        view = make_view(old, current, closure())
        states = refresh(view)
        self.assertEqual(states["old"]["state"], "completed")
        self.assertEqual(states["long-term"]["state"], "current")
        result = build_overview(view, {})
        self.assertEqual(result["activity_id"], "act-long-term")
        self.assertNotEqual(result["kind"], "complete")

    def test_missing_or_conflicting_episode_is_not_cross_closed(self):
        for episode in (None, "episode-b"):
            with self.subTest(episode=episode):
                view = make_view(fact("unknown", episode=episode, track="general"), closure())
                if episode:
                    view["source_documents"]["unknown"]["conditionEpisodeId"] = "episode-a"
                state = refresh(view)["unknown"]
                self.assertEqual(state["state"], "unknown")
                self.assertNotEqual(view["tracks"][0]["status"], "completed")

    def test_future_negated_diagnosis_or_withdrawn_fact_cannot_close_episode(self):
        variants = [dict(clinical_time="2026-05-21T10:00:00+03:00"),
                    dict(authored_at="2026-05-21T10:00:00+03:00"),
                    dict(is_negated=True), dict(is_historical=True), dict(fact_type="diagnosis"),
                    dict(text="The acute episode may be resolved."), dict(text="The acute episode is not resolved.")]
        for values in variants:
            with self.subTest(values=values):
                ended = closure()
                ended.update(values)
                view = make_view(fact("background", track="general"), ended)
                self.assertNotEqual(refresh(view)["background"]["state"], "completed")
        for operation in ("retract", "cancel", "stop"):
            view = make_view(fact("background", track="general"), closure())
            view["source_documents"]["closed"]["operation"] = operation
            self.assertNotEqual(refresh(view)["background"]["state"], "completed")

    def test_binding_and_quote_are_required(self):
        for change in ({"source_revision": "wrong"}, {"source_identity": ["other", "person", "closed"]},
                       {"content": "A report arrived; no episode outcome is stated."}):
            with self.subTest(change=change):
                view = make_view(fact("background", track="general"), closure())
                view["source_documents"]["closed"].update(change)
                self.assertNotEqual(refresh(view)["background"]["state"], "completed")

    def test_shared_quote_does_not_lend_another_disease_closure(self):
        text = "The influenza episode is resolved; diabetes management continues."
        wrong = closure(text="The diabetes episode is resolved.", evidence_quotes=[text])
        view = make_view(fact("background", track="general"), wrong)
        view["source_documents"]["closed"]["content"] = text
        self.assertNotEqual(refresh(view)["background"]["state"], "completed")

    def test_mixed_activity_does_not_lend_closure_to_other_fact(self):
        view = make_view(closure(), fact("other", episode="episode-b", fact_type="instruction",
                         activity_type="care", status="active", patient_action=True))
        track = view["tracks"][0]
        track["activities"][0]["facts"].extend(track["activities"].pop()["facts"])
        states = refresh(view)
        self.assertEqual(states["closed"]["state"], "completed")
        self.assertEqual(states["other"]["state"], "current")
        self.assertEqual(track["status"], "active")

    def test_late_background_or_old_event_does_not_reopen(self):
        supplement = fact("supplement", track="general", authored_at=LATER, received_at=LATER,
                          clinical_time=EARLY, text="The earlier decision remains recorded.")
        self.assertEqual(refresh(make_view(supplement, closure()))["supplement"]["state"], "completed")
        old_decision = fact("old-decision", track="general", fact_type="appointment", activity_type="contact",
                            status="booked", authored_at=LATER, received_at=LATER, clinical_time=EARLY,
                            scheduled_start="2026-05-22T12:00:00+03:00")
        self.assertEqual(refresh(make_view(old_decision, closure()))["old-decision"]["state"], "completed")

    def test_true_later_decision_and_uncertain_same_day_order_are_not_swallowed(self):
        for kind in ("appointment", "order", "work_plan", "instruction"):
            with self.subTest(kind=kind):
                new = fact("new", track="general", fact_type=kind, activity_type="care", status="active",
                           authored_at=LATER, received_at=LATER, clinical_time=LATER, patient_action=True)
                self.assertEqual(refresh(make_view(new, closure()))["new"]["state"], "current")
        new = fact("new", track="general", fact_type="order", activity_type="care", status="ordered",
                   authored_at=LATER, received_at=LATER, clinical_time=LATER)
        ended = closure(occurred_at="2026-05-20")
        self.assertEqual(refresh(make_view(new, ended))["new"]["state"], "unknown")

    def test_new_symptom_is_kept_uncertain_without_inventing_reopened_treatment(self):
        new = fact("new", track="general", fact_type="symptom", activity_type="background", status="reported",
                   authored_at=LATER, received_at=LATER, clinical_time=LATER)
        self.assertEqual(refresh(make_view(new, closure()))["new"]["state"], "unknown")

    def test_same_ending_note_observation_does_not_reverse_its_outcome(self):
        ended = closure(occurred_at="2026-05-20")
        observed = fact("observed", fact_type="symptom", status="reported", clinical_time=END,
                        authored_at=END, received_at=END, text="A mild symptom remains but is improving.")
        view = make_view(ended, observed)
        observed["source_key"] = ended["source_key"]
        observed["source_identity"] = ended["source_identity"]
        self.assertEqual(refresh(view)["observed"]["state"], "completed")

    def test_completed_unassigned_arrangement_does_not_keep_care_running(self):
        old = fact("appointment", episode=None, fact_type="appointment", activity_type="contact", status="completed")
        view = make_view(old, closure())
        refresh(view)
        self.assertEqual(view["tracks"][0]["status"], "completed")

    def test_ongoing_patient_plan_survives_but_condition_does_not_reopen_care(self):
        monitor = fact("monitor", track="general", fact_type="instruction", activity_type="care", status="active",
                       phase="ongoing", patient_action=True, text="Continue routine home monitoring.",
                       instruction_scope={"kind": "ongoing", "text": "Continue routine home monitoring.",
                                          "evidence_quotes": ["Continue routine home monitoring."]})
        view = make_view(monitor, closure())
        self.assertEqual(refresh(view)["monitor"]["state"], "current")
        condition = fact("condition", track="general", fact_type="instruction", activity_type="care", status="conditional",
                         patient_action=True, text="Contact us if symptoms return.",
                         # 2026-11-19 起，条件本身不能证明说明现在适用；需经复核确认是独立条件。
                         instruction_scope={"kind": "condition", "condition": "if symptoms return",
                                            "text": "Contact us if symptoms return.",
                                            "evidence_quotes": ["Contact us if symptoms return."],
                                            "context_basis": "standalone_condition",
                                            "context_evidence": ["Contact us if symptoms return."]})
        view = make_view(condition, closure())
        refresh(view)
        self.assertEqual(view["tracks"][0]["status"], "completed")
        app = view["tracks"][0]["activities"][0]["instruction_applicability"]["condition"]
        self.assertEqual(app["state"], "conditional")

    def test_old_team_plan_or_start_only_order_is_not_independent_long_term_care(self):
        rows = [fact("team-plan", track="general", fact_type="work_plan", status="planned", phase="ongoing",
                     instruction_scope={"kind": "ongoing", "text": "Continued care was planned.", "evidence_quotes": []}),
                fact("order", track="general", fact_type="order", status="ordered",
                     instruction_scope={"kind": "time_window", "starts_at": EARLY,
                                        "text": "Authorised treatment starting today.", "evidence_quotes": []})]
        view = make_view(*rows, closure())
        states = refresh(view)
        self.assertEqual({states[row["fact_id"]]["state"] for row in rows}, {"completed"})

    def test_retraction_rebuild_removes_derived_closure_without_touching_facts(self):
        view = make_view(fact("background", track="general"), closure())
        self.assertEqual(refresh(view)["background"]["state"], "completed")
        view["source_documents"]["closed"]["operation"] = "retract"
        self.assertNotEqual(refresh(view)["background"]["state"], "completed")

    def test_legacy_without_episode_still_checks_cutoff_and_bound_source(self):
        for change in ({"clinical_time": "2026-05-21T10:00:00+03:00"},
                       {"received_at": "2026-05-21T10:00:00+03:00"}):
            ended = closure(episode=None, **change)
            view = make_view(ended)
            refresh(view)
            self.assertNotEqual(view["tracks"][0]["status"], "completed")
        view = make_view(closure(episode=None))
        view["source_documents"] = {}
        refresh(view)
        self.assertNotEqual(view["tracks"][0]["status"], "completed")

    def test_exact_same_appointment_supplies_stage_episode_without_marking_booking_fulfilled(self):
        view = self.arrangement_view()
        state = refresh(view)["formal"]
        self.assertEqual(state["state"], "completed")
        self.assertEqual(state["episode_id"], "episode-a")
        self.assertEqual(state["episode_basis"]["reason"], "same_recorded_arrangement_episode")
        formal = view["tracks"][0]["activities"][0]["facts"][1]
        self.assertIsNone(formal["episode_id"])
        self.assertEqual(formal["status"], "booked")
        self.assertEqual(view["tracks"][0]["status"], "completed")

    def test_same_category_or_same_clock_without_exact_relation_is_not_a_binding(self):
        for change in ({"links": []}, {"source_revision": "wrong"},
                       {"links": [{"relation": "corroborates-same-arrangement", "recordKey": "parent", "targetRecordId": "wrong"}]},
                       {"links": [{"relation": "corroborates-same-arrangement", "recordKey": "parent", "targetText": "Another instruction."}]},
                       {"preparation": "Different appointment preparation.", "content": "Different appointment preparation."}):
            with self.subTest(change=change):
                view = self.arrangement_view()
                view["source_documents"]["formal"].update(change)
                self.assertEqual(refresh(view)["formal"]["state"], "unknown")

    def test_mixed_episode_or_multiple_targets_do_not_lend_stage_membership(self):
        for another_episode in ("episode-a", "episode-b"):
            view = self.arrangement_view()
            owner = view["tracks"][0]["activities"][0]
            other = deepcopy(owner["facts"][0])
            other.update(fact_id="another", episode_id=another_episode)
            owner["facts"].append(other)
            self.assertEqual(refresh(view)["formal"]["state"], "unknown")

    def test_true_new_linked_appointment_is_not_swallowed_by_old_episode_end(self):
        view = self.arrangement_view()
        owner = view["tracks"][0]["activities"][0]
        for row in owner["facts"]:
            row.update(clinical_time=LATER, authored_at=LATER, received_at=LATER)
        self.assertEqual(refresh(view)["formal"]["state"], "current")


class NoPathwayTests(unittest.TestCase):
    def test_no_recorded_care_is_no_active_pathway(self):
        view = {"patient_id": "synthetic-patient", "as_of": AS_OF, "tracks": [], "summary": {}}
        result = build_overview(view, {})
        self.assertEqual(result["kind"], "none")
        self.assertEqual(result["headline"], "You have no active care pathways")


if __name__ == "__main__":
    unittest.main()
