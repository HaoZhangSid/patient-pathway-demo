"""Report guidance must use its own recorded care, not the homepage focus.

These small technical fixtures test display relationships, not clinical cases.
"""
from copy import deepcopy
import unittest

from pathway_generator.report_context import add_report_care_context


REPORT_TIME = "2026-02-04T11:58:00+02:00"
EPISODE = "episode-flu"


def fact(key, *, episode=EPISODE, kind="instruction", status="active",
         text="Rest and drink fluids.", when=REPORT_TIME, **extra):
    return {"fact_id": "fact-" + key, "source_key": "source-" + key,
            "fact_type": kind, "status": status, "episode_id": episode,
            "text": text, "clinical_time": when, "authored_at": when,
            "is_historical": False, "is_negated": False, **extra}


def activity(key, *, track="respiratory", facts=None, episode=EPISODE,
             kind="care", status="active", text="Rest and drink fluids.",
             title=None, **extra):
    facts = facts or [fact(key, episode=episode, status=status, text=text)]
    return {"id": key, "track_id": track, "title": title or key,
            "text": text, "status": status, "activity_type": kind,
            "clinical_time": facts[0]["clinical_time"], "facts": facts,
            "episode_ids": sorted({f["episode_id"] for f in facts if f.get("episode_id")}),
            "source_keys": sorted({f["source_key"] for f in facts}), **extra}


def report(key="report", *, track="respiratory", episode=EPISODE, **extra):
    return {"activity_id": key, "activity_ids": [key], "track_id": track,
            "episode_ids": [episode] if episode else [],
            "fact_ids": ["fact-" + key], "source_keys": ["source-" + key],
            "patient_title": "Test result", "patient_text": "The test result is recorded.",
            "clinical_time": REPORT_TIME, "review_status": "discussed", **extra}


def report_activity(key="report", *, track="respiratory", episode=EPISODE):
    return activity(key, track=track, episode=episode, kind="test", status="final",
                    facts=[fact(key, episode=episode, kind="result", status="final",
                                text="The test result is recorded.")])


def item(owner, *, bucket="now", fact_ids=None, **extra):
    return {"activity_id": owner["id"], "track_id": owner["track_id"],
            "status": owner["status"], "activity_type": owner["activity_type"],
            "episode_ids": owner["episode_ids"], "bucket": bucket,
            "patient_title": owner["title"], "patient_text": owner["text"],
            "fact_ids": fact_ids or [f["fact_id"] for f in owner["facts"]],
            "source_keys": owner["source_keys"], **extra}


def closed(key="closure", *, track="respiratory", episode=EPISODE):
    text = "The acute care episode is completed."
    return activity(key, track=track, episode=episode, status="completed", text=text,
                    facts=[fact(key, episode=episode, kind="outcome", status="completed",
                                text=text, when="2026-02-10T10:15:00+02:00",
                                concept_keys=["care_episode_closed"])])


def view_for(*owners, as_of="2026-02-04T12:04:00+02:00", states=None):
    grouped = {}
    for owner in owners:
        grouped.setdefault(owner["track_id"], []).append(owner)
    return {"patient_id": "technical-patient", "as_of": as_of,
            "tracks": [{"id": key, "title": {"respiratory": "Respiratory care",
                         "foot": "Foot care", "diabetes": "Diabetes care"}.get(key, key),
                        "status": (states or {}).get(key, "active"),
                        "current_stage": "treatment", "activities": values}
                       for key, values in grouped.items()]}


def context(view, summary, index=0):
    add_report_care_context(view, summary)
    return summary["results"][index]["care_context"]


class ReportCareContextTests(unittest.TestCase):
    def test_report_detail_shows_a_pending_secure_message_plan(self):
        plan_fact = fact("message-plan", kind="work_plan", status="planned",
                         text="The physician will send the result and care plan in a secure message.")
        plan = activity("message-plan", kind="care", status="planned", text=plan_fact["text"],
                        facts=[plan_fact])
        contact = {"event_id": "message-plan-event", "action": "contact", "status": "planned",
                   "recipient": "unspecified", "contact_mode": "message", "scope": "report",
                   "association_basis": "unique_report_in_same_episode", "report_id": "report-1",
                   "report_revision": "r1", "activity_id": "message-plan",
                   "fact_ids": [plan_fact["fact_id"]], "evidence_fact_ids": [plan_fact["fact_id"]],
                   "source_keys": [plan_fact["source_key"]], "episode_ids": [EPISODE],
                   "patient_text": "Your doctor plans to send a secure message about this result."}
        current_report = report(review_status="awaiting_contact", report_id="report-1", revision="r1",
                                result_contact={"state": "scheduled", **contact}, report_events=[contact])
        care = activity("home-care")
        summary = {"results": [current_report], "today": [item(care)]}

        found = context(view_for(report_activity(), plan, care), summary)

        follow_up = summary["results"][0]["report_follow_up"]
        self.assertEqual(follow_up["state"], "arranged")
        self.assertIn("secure message", follow_up["text"])
        self.assertIn("has not been sent yet", follow_up["text"])
        self.assertEqual(follow_up["source_keys"], [plan_fact["source_key"]])
        self.assertEqual(found["kind"], "continuing")
        self.assertNotIn("do not confirm a separate plan", found["text"])

    def test_sent_secure_message_replaces_the_pending_contact_status(self):
        message_fact = fact("sent-message", kind="communication", status="completed",
                            text="A secure message was sent to the patient.", when="2026-02-04T12:42:00+02:00")
        message = activity("sent-message", kind="communication", status="completed",
                           text=message_fact["text"], facts=[message_fact])
        contact = {"event_id": "sent-message-event", "action": "contact", "status": "completed",
                   "recipient": "patient", "contact_mode": "message", "scope": "report",
                   "association_basis": "explicit_report_reference", "report_id": "report-1",
                   "report_revision": "r1", "activity_id": "sent-message",
                   "fact_ids": [message_fact["fact_id"]], "evidence_fact_ids": [message_fact["fact_id"]],
                   "source_keys": [message_fact["source_key"]], "episode_ids": [EPISODE],
                   "patient_text": "A message about these results was sent to you."}
        current_report = report(review_status="reviewed", report_id="report-1", revision="r1",
                                result_contact={"state": "recorded", **contact}, report_events=[contact])
        summary = {"results": [current_report]}

        context(view_for(report_activity(), message, as_of="2026-02-04T12:45:00+02:00"), summary)

        follow_up = summary["results"][0]["report_follow_up"]
        self.assertEqual(follow_up["state"], "completed")
        self.assertIn("message about these results was sent", follow_up["text"])
        self.assertEqual("A message about these results was sent to you.", follow_up["text"])

    def test_unconfirmed_call_is_context_not_a_second_waiting_task(self):
        notice = "A telephone assessment is recorded. Completion of the earlier results call is not confirmed."
        call = activity("results-call", kind="contact", status="planned",
                        text="The doctor will call you between 12:00 and 14:00.",
                        facts=[fact("results-call", kind="appointment", status="planned")],
                        arrangement_context={"state": "completion_unconfirmed", "is_current_arrangement": False,
                            "historical": False, "notice": notice, "evidence_fact_ids": ["fact-telephone-review"],
                            "source_keys": ["source-results-call", "source-telephone-review"],
                            "related_activity_ids": ["telephone-review"]})
        actual = activity("telephone-review", kind="contact", status="performed",
                          facts=[fact("telephone-review", kind="communication", status="performed",
                                      text="A telephone assessment took place.")])
        future = activity("nurse-call", kind="contact", status="booked",
                          facts=[fact("nurse-call", kind="appointment", status="booked")])
        care = activity("rest")
        current_report = report(review_status="reviewed", patient_discussion={"state": "not_recorded"})
        summary = {"results": [current_report], "today": [item(care)],
                   "primary_next_action": item(call, bucket="scheduled"),
                   "sections": {"scheduled": [item(call, bucket="scheduled"), item(future, bucket="scheduled")]}}
        view = view_for(report_activity(), call, actual, future, care)
        original = deepcopy(view)
        found = context(view, summary)
        self.assertEqual({a["activity_id"] for a in found["actions"]}, {care["id"], future["id"]})
        self.assertEqual(found["arrangement_notes"], [{"notice": notice, "activity_id": call["id"],
            "related_activity_ids": [actual["id"]],
            "fact_ids": ["fact-results-call", "fact-telephone-review"],
            "source_keys": ["source-results-call", "source-telephone-review"]}])
        self.assertNotIn("The doctor will call", str(found))
        self.assertEqual(current_report["patient_discussion"], {"state": "not_recorded"})
        self.assertEqual(current_report["review_status"], "reviewed")
        self.assertEqual(view, original)
        # Later explicit completion removes the uncertainty; a stale summary
        # card cannot preserve the old waiting task or uncertainty note.
        call.update(status="completed", arrangement_context={"state": "completed", "is_current_arrangement": False})
        call["facts"][0]["status"] = "completed"
        later = context(view_for(report_activity(), call, actual, future, care), summary)
        self.assertEqual(later["arrangement_notes"], [])
        self.assertEqual({a["activity_id"] for a in later["actions"]}, {care["id"], future["id"]})

    def test_unconfirmed_notes_stay_with_their_care_episode(self):
        call = activity("old-call", kind="contact", status="planned", episode="old-episode",
                        facts=[fact("old-call", kind="appointment", status="planned", episode="old-episode")],
                        arrangement_context={"state": "completion_unconfirmed", "is_current_arrangement": False,
                            "notice": "The earlier call's completion is unconfirmed.",
                            "evidence_fact_ids": ["fact-old-contact"], "related_activity_ids": ["old-contact"]})
        actual = activity("old-contact", kind="contact", status="performed", episode="old-episode",
                          facts=[fact("old-contact", kind="communication", status="performed", episode="old-episode")])
        summary = {"results": [report("old-report", episode="old-episode"),
                               report("new-report", episode="new-episode"),
                               report("other-report", track="foot", episode="foot-episode"),
                               report("unassigned", episode=None)]}
        view = view_for(report_activity("old-report", episode="old-episode"),
                        report_activity("new-report", episode="new-episode"),
                        report_activity("other-report", track="foot", episode="foot-episode"), call, actual)
        add_report_care_context(view, summary)
        self.assertEqual(len(summary["results"][0]["care_context"]["arrangement_notes"]), 1)
        for current in summary["results"][1:]:
            self.assertEqual(current["care_context"]["arrangement_notes"], [])
            self.assertNotIn("fact-old-contact", current["care_context"]["fact_ids"])

    def test_unconfirmed_arrangement_does_not_imply_no_outstanding_arrangements_after_closure(self):
        call = activity("results-call", kind="contact", status="planned",
                        facts=[fact("results-call", kind="appointment", status="planned")])
        actual = activity("telephone-review", kind="contact", status="performed",
                          facts=[fact("telephone-review", kind="communication", status="performed")])
        raw = item(call, bucket="scheduled", arrangement_context={
            "state": "completion_unconfirmed", "is_current_arrangement": False,
            "notice": "The earlier call's completion is unconfirmed.",
            "evidence_fact_ids": ["fact-telephone-review"], "related_activity_ids": ["telephone-review"]})
        summary = {"results": [report()], "next_arrangement": raw}
        found = context(view_for(report_activity(), call, actual, closed()), summary)
        self.assertEqual(found["kind"], "unconfirmed")
        self.assertEqual(found["actions"], [])
        self.assertEqual(len(found["arrangement_notes"]), 1)
        self.assertNotIn("No further arrangement", found["text"])
        self.assertIn("fact-closure", found["fact_ids"])

    def test_report_waiting_for_discussion_keeps_its_own_call_window(self):
        call = activity("results-call", kind="contact", status="booked",
                        title="Doctor's results call", text="The doctor will call you.",
                        facts=[fact("results-call", kind="appointment", status="booked",
                                    text="The doctor will call between 12:00 and 14:00.")])
        booking = item(call, bucket="scheduled", scheduled_start="2026-02-04T12:00:00+02:00",
                       scheduled_end="2026-02-04T14:00:00+02:00",
                       contact={"mode": "phone", "who_contacts_whom": "The doctor will call you."})
        summary = {"results": [report(review_status="awaiting_discussion")],
                   "sections": {"scheduled": [booking]}}
        found = context(view_for(report_activity(), call), summary)
        arranged = next(a for a in found["actions"] if a["activity_id"] == call["id"])
        self.assertEqual(arranged["kind"], "arrangement")
        self.assertEqual(arranged["scheduled_start"], booking["scheduled_start"])
        self.assertEqual(arranged["scheduled_end"], booking["scheduled_end"])
        self.assertEqual(arranged["contact"], booking["contact"])
        self.assertEqual(summary["results"][0]["review_status"], "awaiting_discussion")

    def test_discussed_report_can_open_existing_care_and_appointment(self):
        care = activity("rest", title="Rest and fluids")
        call = activity("follow-up", kind="contact", status="booked",
                        facts=[fact("follow-up", kind="appointment", status="booked")])
        summary = {"results": [report()], "today": [item(care)],
                   "sections": {"scheduled": [item(call, bucket="scheduled",
                                 scheduled_start="2026-02-10T10:00:00+02:00")]}}
        found = context(view_for(report_activity(), care, call), summary)
        self.assertEqual(found["kind"], "continuing")
        self.assertEqual({a["activity_id"] for a in found["actions"]}, {"rest", "follow-up"})
        self.assertEqual({a["kind"] for a in found["actions"]}, {"care", "arrangement"})

    def test_explicit_completion_has_its_own_evidence_and_conditional_help(self):
        ending = closed()
        help_owner = activity("if-worse", status="conditional", text="Contact the health centre if symptoms return.",
                              facts=[fact("if-worse", status="conditional",
                                          text="Contact the health centre if symptoms return.")])
        summary = {"results": [report()], "sections": {"conditional": [item(help_owner, bucket="conditional")]}}
        found = context(view_for(report_activity(), ending, help_owner,
                                 as_of="2026-02-10T10:22:00+02:00", states={"respiratory": "completed"}), summary)
        self.assertEqual(found["kind"], "complete")
        self.assertIn("fact-closure", found["fact_ids"])
        self.assertIn("source-closure", found["source_keys"])
        self.assertEqual(found["track_id"], "respiratory")
        self.assertEqual([a["kind"] for a in found["actions"]], ["conditional"])
        self.assertEqual(found["actions"][0]["activity_id"], "if-worse")

    def test_no_arrangement_does_not_mean_completed_or_no_action_needed(self):
        summary = {"results": [report()]}
        found = context(view_for(report_activity(), states={"respiratory": "completed"}), summary)
        self.assertEqual(found["kind"], "unknown")
        self.assertEqual(found["actions"], [])
        self.assertNotRegex(found["text"].lower(),
                            r"no action (?:is )?(?:needed|required)|you (?:do not|don't) need|"
                            r"nothing (?:for you )?to do|care (?:has |is )?(?:ended|complete)")

    def test_homepage_diabetes_focus_is_not_borrowed_for_foot_report(self):
        scan = report_activity(track="foot", episode="foot-episode")
        wound = activity("wound-care", track="foot", episode="foot-episode",
                         title="Foot wound care", text="Follow your recorded wound-care instructions.")
        insulin = activity("insulin", track="diabetes", episode="diabetes-episode",
                           title="Insulin plan", text="Use your recorded insulin plan.")
        summary = {"results": [report(track="foot", episode="foot-episode")],
                   "home": {"track_id": "diabetes", "kind": "care", "next_arrangement": item(insulin)},
                   "today": [item(insulin)], "sections": {"ongoing": [item(wound, bucket="ongoing")]}}
        found = context(view_for(scan, wound, insulin), summary)
        self.assertEqual(found["track_id"], "foot")
        self.assertEqual(found["track_title"], "Foot care")
        self.assertEqual([a["activity_id"] for a in found["actions"]], ["wound-care"])
        self.assertNotIn("insulin", str(found))

    def test_closing_foot_care_does_not_close_long_term_diabetes(self):
        ending = closed(track="foot", episode="foot-episode")
        insulin = activity("insulin", track="diabetes", episode="diabetes-episode")
        summary = {"results": [report("foot-report", track="foot", episode="foot-episode"),
                               report("diabetes-report", track="diabetes", episode="diabetes-episode")],
                   "today": [item(insulin)]}
        view = view_for(report_activity("foot-report", track="foot", episode="foot-episode"),
                        report_activity("diabetes-report", track="diabetes", episode="diabetes-episode"),
                        ending, insulin, as_of="2026-02-10T10:22:00+02:00")
        add_report_care_context(view, summary)
        self.assertEqual(summary["results"][0]["care_context"]["kind"], "complete")
        self.assertEqual(summary["results"][1]["care_context"]["kind"], "continuing")
        self.assertNotIn("source-closure", summary["results"][1]["care_context"]["source_keys"])

    def test_old_episode_completion_does_not_close_a_new_episode_on_same_track(self):
        ending = closed(episode="old-episode")
        new = activity("new-care", episode="new-episode")
        summary = {"results": [report("old-report", episode="old-episode"),
                               report("new-report", episode="new-episode")],
                   "sections": {"ongoing": [item(new, bucket="ongoing")]}}
        view = view_for(report_activity("old-report", episode="old-episode"),
                        report_activity("new-report", episode="new-episode"), ending, new,
                        as_of="2026-02-10T10:22:00+02:00")
        add_report_care_context(view, summary)
        old, current = [r["care_context"] for r in summary["results"]]
        self.assertEqual(old["kind"], "complete")
        self.assertEqual(old["actions"], [])
        self.assertEqual(current["kind"], "continuing")
        self.assertNotIn("fact-closure", current["fact_ids"])
        self.assertEqual([a["activity_id"] for a in current["actions"]], ["new-care"])

    def test_unknown_report_episode_in_multi_episode_track_has_no_specific_next_step(self):
        care_a = activity("care-a", episode="episode-a")
        care_b = activity("care-b", episode="episode-b")
        summary = {"results": [report(episode=None)], "today": [item(care_a), item(care_b)]}
        found = context(view_for(report_activity(episode=None), care_a, care_b), summary)
        self.assertEqual(found["kind"], "unknown")
        self.assertEqual(found["actions"], [])

    def test_mixed_activity_old_closure_fact_does_not_close_new_episode(self):
        old = closed(episode="old-episode")["facts"][0]
        current = fact("current-care", episode="new-episode")
        mixed = activity("mixed", facts=[old, current])
        summary = {"results": [report(episode="new-episode")],
                   "sections": {"ongoing": [item(mixed, bucket="ongoing", fact_ids=[current["fact_id"]],
                                                    patient_text=current["text"])]}}
        found = context(view_for(report_activity(episode="new-episode"), mixed), summary)
        self.assertNotEqual(found["kind"], "complete")
        self.assertNotIn(old["fact_id"], found["fact_ids"])
        for action in found["actions"]:
            self.assertNotIn(old["fact_id"], action["fact_ids"])

    def test_cancelled_completed_and_missing_targets_do_not_become_next_arrangements(self):
        cancelled = activity("cancelled", status="cancelled", kind="contact",
                             facts=[fact("cancelled", kind="appointment", status="cancelled")])
        done = activity("done", status="completed", kind="contact",
                        facts=[fact("done", kind="appointment", status="completed")])
        missing = activity("missing", status="booked", kind="contact",
                           facts=[fact("missing", kind="appointment", status="booked")])
        summary = {"results": [report()], "sections": {"scheduled": [
            item(cancelled, bucket="scheduled"), item(done, bucket="scheduled"), item(missing, bucket="scheduled")]}}
        found = context(view_for(report_activity(), cancelled, done), summary)
        self.assertEqual(found["actions"], [])

    def test_recorded_active_arrangement_prevents_unqualified_completion(self):
        ending = closed()
        booking = activity("new-booking", status="booked", kind="contact",
                           facts=[fact("new-booking", kind="appointment", status="booked",
                                       when="2026-02-10T10:16:00+02:00")])
        summary = {"results": [report()], "sections": {"scheduled": [item(booking, bucket="scheduled",
                   scheduled_start="2026-02-12T09:00:00+02:00")]}}
        found = context(view_for(report_activity(), ending, booking, as_of="2026-02-10T10:22:00+02:00"), summary)
        self.assertNotEqual(found["kind"], "complete")
        self.assertEqual([a["activity_id"] for a in found["actions"]], ["new-booking"])

    def test_report_corrected_after_closure_does_not_reuse_the_old_ending(self):
        summary = {"results": [report(corrected=True, correction_kind="correction",
                                     corrected_at="2026-02-11T09:00:00+02:00",
                                     review_status="not_recorded")]}
        found = context(view_for(report_activity(), closed(), as_of="2026-02-11T09:05:00+02:00"), summary)
        self.assertNotEqual(found["kind"], "complete")
        self.assertNotIn("fact-closure", found["fact_ids"])
        self.assertEqual(summary["results"][0]["review_status"], "not_recorded")

    def test_context_does_not_rewrite_report_review_or_clinical_data(self):
        care = activity("rest")
        view = view_for(report_activity(), care)
        summary = {"results": [report(corrected=True, review_status="not_recorded",
                                     correction_kind="correction")], "today": [item(care)]}
        original_view, original_summary = deepcopy(view), deepcopy(summary)
        add_report_care_context(view, summary)
        self.assertEqual(view, original_view)
        saved_context = summary["results"][0].pop("care_context")
        saved_follow_up = summary["results"][0].pop("report_follow_up")
        self.assertIsInstance(saved_context, dict)
        self.assertIsInstance(saved_follow_up, dict)
        self.assertEqual(summary, original_summary)


class ReportFollowUpTests(unittest.TestCase):
    """报告的沟通安排必须有明确对象，不能借用普通护理的预约。"""

    def current_report(self, **extra):
        return report(report_id="report-current", revision="v2", report_revision="v2",
                      report_fact_ids=["fact-report"], **extra)

    def event(self, owner, *, action="contact", status="planned", scope="report", **extra):
        return {"event_id": "event-" + owner["id"], "report_id": "report-current", "report_revision": "v2",
                "action": action, "status": status, "scope": scope, "recipient": "patient",
                "activity_id": owner["id"], "fact_ids": [f["fact_id"] for f in owner["facts"]],
                "evidence_fact_ids": [f["fact_id"] for f in owner["facts"]],
                "source_keys": owner["source_keys"], "subject_fact_ids": ["fact-report"],
                "occurred_at": REPORT_TIME, **extra}

    def call(self, key="results-call", *, status="booked", **extra):
        return activity(key, kind="contact", status=status,
                        facts=[fact(key, kind="appointment", status=status)], **extra)

    def project(self, owners, current, bookings=(), *, as_of="2026-02-04T12:04:00+02:00"):
        summary = {"results": [current], "sections": {"scheduled": list(bookings)}}
        add_report_care_context(view_for(report_activity(), *owners, as_of=as_of), summary)
        return current["report_follow_up"], current["care_context"]

    def test_general_review_does_not_become_report_explanation(self):
        call = self.call("september-review")
        follow_up, care = self.project([call], self.current_report(), [item(call, scheduled_start="2026-09")])
        self.assertEqual(follow_up["state"], "not_recorded")
        self.assertEqual(follow_up["arrangements"], [])
        self.assertEqual(follow_up["fact_ids"], [])
        self.assertEqual(care["actions"][0]["scope"], "other_care")
        self.assertEqual(care["actions"][0]["scheduled_start"], "2026-09")

    def test_recorded_follow_up_notes_remain_notes_beside_the_real_booking(self):
        first = self.call("recorded-note-one", text="The hospital review on 14 November remained booked.")
        second = self.call("recorded-note-two", text="The hospital appointment on 14 November covers this week's review.")
        booking = self.call("formal-booking", text="Your wound-clinic appointment is on 14 November at 09:00.")
        basis = {"reason": "date_only_clinical_note_without_booking_identity", "fact_ids": ["fact-recorded-note-one"]}
        note_one = item(first, scheduled_start="2026-11-14", schedule_role="care_note_date",
                        schedule_role_basis=basis, status_label="Recorded follow-up date", patient_action=False)
        note_two = item(second, scheduled_start="2026-11-14", schedule_role="care_note_date",
                        status_label="Recorded follow-up date", patient_action=False)
        formal = item(booking, scheduled_start="2026-11-14T09:00:00+02:00",
                      arrival_time="2026-11-14T08:50:00+02:00", contact={"mode": "in_person"})
        original = deepcopy([note_one, note_two, formal])
        follow_up, care = self.project([first, second, booking], self.current_report(), [note_one, note_two, formal])
        notes = [a for a in care["actions"] if a.get("schedule_role") == "care_note_date"]
        arranged = [a for a in care["actions"] if a["kind"] == "arrangement"]
        self.assertEqual({a["activity_id"] for a in notes}, {first["id"], second["id"]})
        self.assertTrue(all(a["kind"] == "care" and not a["patient_action"] for a in notes))
        self.assertTrue(all(a["status_label"] == "Recorded follow-up date" for a in notes))
        self.assertEqual(next(a for a in notes if a["activity_id"] == first["id"])["schedule_role_basis"], basis)
        self.assertEqual({tuple(a["source_keys"]) for a in notes}, {tuple(first["source_keys"]), tuple(second["source_keys"])})
        self.assertEqual(len(arranged), 1)
        self.assertEqual(arranged[0]["activity_id"], booking["id"])
        self.assertEqual(arranged[0]["scheduled_start"], formal["scheduled_start"])
        self.assertEqual(arranged[0]["arrival_time"], formal["arrival_time"])
        self.assertEqual(follow_up["state"], "not_recorded")
        self.assertEqual([note_one, note_two, formal], original)

    def test_date_only_formal_booking_stays_an_arrangement(self):
        booking = self.call("date-only-booking")
        _, care = self.project([booking], self.current_report(), [item(booking, scheduled_start="2026-11-14")])
        self.assertEqual(care["actions"][0]["kind"], "arrangement")
        self.assertEqual(care["actions"][0]["scheduled_start"], "2026-11-14")

    def test_activity_note_classification_survives_legacy_summary_and_episode_ending(self):
        note = self.call("recorded-note")
        note["patient_display"] = {"schedule_role": "care_note_date", "status_label": "Recorded follow-up date",
                                   "patient_action": False, "schedule_role_basis": {"reason": "recorded_note"}}
        _, care = self.project([note], self.current_report(), [item(note)])
        self.assertEqual(care["actions"][0]["kind"], "care")
        self.assertEqual(care["actions"][0]["schedule_role_basis"], {"reason": "recorded_note"})
        _, care = self.project([note, closed()], self.current_report(), [item(note)], as_of="2026-02-10T11:00:00+02:00")
        self.assertEqual(care["actions"], [])
        self.assertEqual(care["kind"], "complete")

    def test_current_report_contact_keeps_complete_logistics_and_help(self):
        call = self.call()
        event = self.event(call)
        current = self.current_report(report_events=[event], patient_discussion={"state": "scheduled", **event})
        booking = item(call, scheduled_start="2026-02-04T12:00:00+02:00",
                       scheduled_end="2026-02-04T14:00:00+02:00",
                       contact={"mode": "phone", "who_contacts_whom": "The doctor will call you."},
                       responsibility_text="Your doctor will call you.", patient_action=False,
                       patient_missed_call_text="If no call arrives by 14:00, request a nurse callback.",
                       current_contact_text="Health centre nurse")
        follow_up, care = self.project([call], current, [booking])
        self.assertEqual(follow_up["state"], "arranged")
        self.assertEqual(len(follow_up["arrangements"]), 1)
        arranged = follow_up["arrangements"][0]
        for field in ("scheduled_start", "scheduled_end", "contact", "responsibility_text", "patient_action",
                      "patient_missed_call_text", "current_contact_text"):
            self.assertEqual(arranged[field], booking[field])
        self.assertEqual(arranged["scope"], "report_follow_up")
        self.assertEqual(care["actions"][0]["scope"], "report_follow_up")
        self.assertEqual(arranged["report_event_ids"], [event["event_id"]])
        self.assertEqual(follow_up["fact_ids"], ["fact-results-call"])

    def test_explicit_untimed_communication_remains_a_pending_report_contact(self):
        call = activity("untimed-call", kind="contact", status="planned", title="Doctor will call",
                        text="Your doctor will call about this result. The time has not been agreed.",
                        facts=[fact("untimed-call", kind="communication", status="planned",
                                    text="Your doctor will call about this result. The time has not been agreed.")])
        event = self.event(call)
        current = self.current_report(report_events=[event], review_status="awaiting_discussion",
                                      patient_discussion={"state": "scheduled", **event})
        booking = item(call, contact={"mode": "phone", "who_contacts_whom": "The doctor will call you."},
                       responsibility_text="The doctor will call you.",
                       current_contact_text="Ask the health centre nurse if you need help.")
        follow_up, care = self.project([call], current, [booking])
        self.assertEqual(follow_up["state"], "arranged")
        self.assertEqual(len(follow_up["arrangements"]), 1)
        arranged = follow_up["arrangements"][0]
        self.assertNotIn("scheduled_start", arranged)
        self.assertNotIn("scheduled_end", arranged)
        self.assertEqual(arranged["contact"], booking["contact"])
        self.assertEqual(arranged["responsibility_text"], booking["responsibility_text"])
        self.assertEqual(arranged["current_contact_text"], booking["current_contact_text"])
        self.assertEqual(current["review_status"], "awaiting_discussion")
        self.assertEqual(current["patient_discussion"]["state"], "scheduled")
        self.assertEqual(care["kind"], "unknown")
        self.assertEqual(care["fact_ids"], [])

    def test_same_activity_care_fact_cannot_borrow_untimed_report_contact(self):
        contact_fact = fact("pending-contact", kind="communication", status="planned")
        care_fact = fact("rest", kind="instruction", status="active", text="Rest and drink fluids.")
        owner = activity("mixed-contact-note", kind="care", status="active", facts=[contact_fact, care_fact])
        event = self.event(owner, fact_ids=[contact_fact["fact_id"]], evidence_fact_ids=[contact_fact["fact_id"]])
        call_card = item(owner, fact_ids=[contact_fact["fact_id"]], patient_title="Doctor will call")
        rest_card = item(owner, fact_ids=[care_fact["fact_id"]], patient_title="Rest and fluids")
        follow_up, care = self.project([owner], self.current_report(report_events=[event]), [call_card, rest_card])
        self.assertEqual(len(follow_up["arrangements"]), 1)
        self.assertEqual(follow_up["arrangements"][0]["fact_ids"], [contact_fact["fact_id"]])
        other = [action for action in care["actions"] if action["scope"] == "other_care"]
        self.assertEqual(len(other), 1)
        self.assertEqual(other[0]["fact_ids"], [care_fact["fact_id"]])
        self.assertEqual(care["kind"], "continuing")
        self.assertEqual(care["fact_ids"], [care_fact["fact_id"]])

    def test_only_report_contact_does_not_claim_general_care_plan(self):
        call = self.call()
        follow_up, care = self.project([call], self.current_report(report_events=[self.event(call)]), [item(call)])
        self.assertEqual(follow_up["state"], "arranged")
        self.assertEqual(care["kind"], "unknown")
        self.assertEqual(care["text"], "Your records show no other appointments for this part of your care.")
        self.assertEqual(care["fact_ids"], [])
        self.assertEqual(care["source_keys"], [])
        self.assertEqual(care["actions"][0]["scope"], "report_follow_up")

    def test_care_ending_does_not_deny_separate_report_contact(self):
        ending = closed()
        call = self.call()
        current = self.current_report(report_events=[self.event(call)])
        follow_up, care = self.project([call, ending], current, [item(call)], as_of="2026-02-10T11:00:00+02:00")
        self.assertEqual(follow_up["state"], "arranged")
        self.assertEqual(care["kind"], "complete")
        self.assertIn("No other care arrangement", care["text"])
        self.assertNotIn("No further arrangement", care["text"])
        self.assertEqual(care["fact_ids"], ["fact-closure"])

    def test_care_ending_does_not_cancel_current_untimed_report_contact(self):
        call = activity("untimed-call", kind="contact", status="planned",
                        facts=[fact("untimed-call", kind="communication", status="planned")])
        for revision, expected in (("v2", "arranged"), ("v1", "not_recorded")):
            with self.subTest(revision=revision):
                current = self.current_report(report_events=[self.event(call, report_revision=revision)])
                follow_up, care = self.project([call, closed()], current, [item(call)], as_of="2026-02-10T11:00:00+02:00")
                self.assertEqual(follow_up["state"], expected)
                self.assertEqual(len(follow_up["arrangements"]), int(revision == "v2"))
                self.assertEqual(care["kind"], "complete")

    def test_other_report_old_revision_and_same_source_do_not_create_promises(self):
        wanted = self.call("wanted")
        unrelated = self.call("unrelated")
        unrelated["facts"][0]["source_key"] = wanted["facts"][0]["source_key"]
        unrelated["source_keys"] = wanted["source_keys"][:]
        for event in (self.event(wanted, report_revision="v1"),
                      self.event(wanted, report_id="different-report"),
                      self.event(wanted)):
            with self.subTest(event=event):
                owners = [wanted, unrelated]
                # 明确事件属于wanted，不能因为来源相同就借给unrelated。
                bookings = [item(unrelated)] if event.get("report_revision") == "v2" and event.get("report_id") == "report-current" else [item(wanted)]
                follow_up, care = self.project(owners, self.current_report(report_events=[event]), bookings)
                self.assertEqual(follow_up["arrangements"], [])
                self.assertEqual(follow_up["state"], "not_recorded")
                self.assertEqual(care["actions"][0]["scope"], "other_care")

    def test_cancelled_completed_or_unconfirmed_arrangements_are_not_waiting(self):
        for status in ("cancelled", "completed", "booked"):
            with self.subTest(status=status):
                call = self.call(status=status)
                if status == "booked":
                    call["arrangement_context"] = {"is_current_arrangement": False, "state": "completion_unconfirmed"}
                follow_up, _ = self.project([call], self.current_report(report_events=[self.event(call)]), [item(call)])
                self.assertEqual(follow_up["arrangements"], [])
                self.assertEqual(follow_up["state"], "not_recorded")

    def test_completed_call_is_not_completed_explanation(self):
        call = self.call(status="completed")
        event = self.event(call, status="completed", patient_text="The results call took place.")
        current = self.current_report(report_events=[event], patient_discussion={"state": "not_recorded"})
        follow_up, _ = self.project([call], current, [item(call)])
        self.assertEqual(follow_up["state"], "completed")
        self.assertEqual(follow_up["arrangements"], [])
        self.assertIn("further contact plan", follow_up["text"])
        self.assertNotIn("discussed", follow_up["text"])
        self.assertEqual(current["report_events"][0]["patient_text"], "The results call took place.")
        self.assertEqual(current["patient_discussion"], {"state": "not_recorded"})

    def test_explicit_discussion_and_caregiver_recipient_are_preserved(self):
        call = self.call(status="completed")
        event = self.event(call, action="discussion", status="completed", recipient="caregiver",
                           patient_text="Your doctor discussed this result with your caregiver.")
        current = self.current_report(report_events=[event])
        follow_up, _ = self.project([call], current)
        self.assertEqual(follow_up["state"], "completed")
        self.assertEqual(current["report_events"][0]["recipient"], "caregiver")
        self.assertEqual(current["report_events"][0]["patient_text"], "Your doctor discussed this result with your caregiver.")
        self.assertNotIn("with you.", follow_up["text"])

    def test_partial_result_arrangement_is_not_a_promise_for_whole_report(self):
        call = self.call()
        current = self.current_report(report_events=[self.event(call, scope="findings")])
        follow_up, _ = self.project([call], current, [item(call)])
        self.assertEqual(follow_up["state"], "partial")
        self.assertIn("remaining results", follow_up["text"])
        self.assertIn("part of this report", follow_up["arrangements"][0]["scope_text"])

    def test_partial_discussion_and_future_completed_event_do_not_explain_whole_report(self):
        call = self.call(status="completed")
        partial = self.event(call, action="discussion", status="completed", scope="findings")
        follow_up, _ = self.project([call], self.current_report(report_events=[partial]))
        self.assertEqual(follow_up["state"], "partial")
        future = self.event(call, action="discussion", status="completed", occurred_at="2026-02-05T12:00:00+02:00")
        follow_up, _ = self.project([call], self.current_report(report_events=[future]))
        self.assertEqual(follow_up["state"], "not_recorded")

    def test_wrong_result_or_episode_cannot_supply_a_contact_plan(self):
        call = self.call()
        for event in (self.event(call, subject_fact_ids=["another-result"]),
                      self.event(call, episode_ids=["another-episode"])):
            with self.subTest(event=event):
                follow_up, _ = self.project([call], self.current_report(report_events=[event]), [item(call)])
                self.assertEqual(follow_up["state"], "not_recorded")
                self.assertEqual(follow_up["arrangements"], [])

    def test_same_day_discharge_covers_date_only_admission(self):
        admission = activity("admission", status="completed", facts=[fact("admission", kind="care_transition", status="completed",
                             text="The patient was admitted for hospital care.", when="2026-02-03")])
        discharge = activity("discharge", status="completed", facts=[fact("discharge", kind="care_transition", status="completed",
                             text="The patient was discharged home.", when="2026-02-03")])
        _, care = self.project([discharge, admission], self.current_report())
        self.assertEqual(care["care_setting"]["kind"], "home")
        self.assertEqual(care["care_setting"]["source_keys"], ["source-discharge"])

    def test_setting_tracks_published_admission_discharge_and_end(self):
        admission = activity("admission", status="completed", facts=[fact("admission", kind="care_transition", status="completed",
                             text="The patient was admitted for hospital care.", when="2026-02-03T10:00:00+02:00")])
        discharge = activity("discharge", status="completed", facts=[fact("discharge", kind="care_transition", status="completed",
                             text="The patient was discharged home.", when="2026-02-04T13:00:00+02:00")])
        current = self.current_report()
        _, care = self.project([admission, discharge, closed()], current)
        self.assertEqual(care["care_setting"]["kind"], "hospital")
        self.assertEqual(care["care_setting"]["source_keys"], ["source-admission"])
        _, care = self.project([admission, discharge, closed()], current, as_of="2026-02-04T14:00:00+02:00")
        self.assertEqual(care["care_setting"]["kind"], "home")
        _, care = self.project([admission, discharge, closed()], current, as_of="2026-02-10T11:00:00+02:00")
        self.assertEqual(care["care_setting"]["kind"], "complete")
        self.assertEqual(current["report_follow_up"]["state"], "not_recorded")

    def test_readmission_overrides_earlier_discharge_but_other_episode_does_not(self):
        discharge = activity("discharge", status="completed", facts=[fact("discharge", kind="care_transition", status="completed",
                             text="The patient was discharged home.", when="2026-02-02T10:00:00+02:00")])
        admission = activity("admission", status="completed", facts=[fact("admission", kind="care_transition", status="completed",
                             text="The patient was admitted for hospital care.", when="2026-02-03T10:00:00+02:00")])
        other = closed(episode="different-episode")
        _, care = self.project([discharge, admission, other], self.current_report(), as_of="2026-02-10T11:00:00+02:00")
        self.assertEqual(care["care_setting"]["kind"], "hospital")
        self.assertEqual(care["care_setting"]["fact_ids"], ["fact-admission"])

    def test_planned_and_negated_transitions_do_not_claim_a_setting(self):
        for status, text, negated in (("planned", "The patient will be admitted for hospital care.", False),
                                      ("completed", "The patient was not admitted for hospital care.", False),
                                      ("completed", "The patient was admitted for hospital care.", True)):
            with self.subTest(status=status, text=text):
                setting = activity("setting", status=status, facts=[fact("setting", kind="care_transition", status=status,
                                   text=text, is_negated=negated)])
                _, care = self.project([setting], self.current_report())
                self.assertEqual(care["care_setting"]["kind"], "unknown")


class ProspectiveReportContactTests(unittest.TestCase):
    """先约结果联系、后收到报告；依据申请对象，而不是报告数量或接近时间。"""

    current_report = ReportFollowUpTests.current_report
    call = ReportFollowUpTests.call

    def prospective_fixture(self):
        ordered = "A nasal laboratory PCR panel for Alpha virus and Beta virus is ordered."
        plan = "The physician will review the report and contact her."
        paragraph = f"Plan: {ordered} The patient is stable at home while results are pending. {plan}"
        booking_quote = ("Result contact plan: The physician told the patient that the report was expected later that day "
                         "and that the physician would call between 12:00 and 14:00. "
                         "This was an expected window, not a guaranteed report time; if no call arrived by 14:00, "
                         "the patient was to request a nurse callback through this care record.")
        request = activity("request", kind="test", status="ordered", facts=[fact("request", kind="order", status="ordered",
                           text=ordered, activity_type="test", evidence_quotes=[ordered],
                           details=[{"name": "Targets", "value": "Alpha virus and Beta virus", "evidence_quote": "Alpha virus and Beta virus"},
                                    {"name": "Specimen and method", "value": "Nasal laboratory PCR", "evidence_quote": "nasal laboratory PCR"}])])
        pending = activity("pending-plan", status="planned", facts=[fact("pending-plan", kind="work_plan", status="planned",
                           text=plan, evidence_quotes=[plan], report_events=[{"action": "contact", "status": "planned",
                           "recipient": "unspecified", "object_text": "the report", "evidence_quote": plan}])])
        call = self.call()
        call["facts"][0].update(text=booking_quote, evidence_quotes=[booking_quote], source_key="source-call", source_links=[])
        call["source_keys"] = ["source-call"]
        for owner in (request, pending):
            for f in owner["facts"]:
                f.update(source_key="source-plan", source_revision="original")
            owner["source_keys"] = ["source-plan"]
        results = [fact("alpha-result", kind="result", status="final", text="Alpha virus detected.",
                        activity_name="Alpha virus RNA PCR", activity_type="test", source_key="source-report"),
                   fact("beta-result", kind="result", status="final", text="Beta virus not detected.",
                        activity_name="Beta virus RNA PCR", activity_type="test", source_key="source-report", is_negated=True)]
        result_owner = activity("results", kind="test", status="final", facts=results)
        view = view_for(request, pending, call, result_owner)
        view["source_documents"] = {
            "source-plan": {"content": paragraph + "\n" + booking_quote, "source_revision": "original", "documentType": "Physician assessment note"},
            "source-call": {"content": booking_quote, "source_revision": "original", "recordType": "HospitalArrangement",
                            "links": [{"recordKey": "source-plan", "relation": "corroborates-same-arrangement"}]},
            "source-report": {"content": "Analysis: PCR panel on nasal specimen.", "source_revision": "original",
                              "documentType": "Final laboratory PCR report"}}
        current = self.current_report(source_kind="formal_report", report_source_keys=["source-report"])
        current.update(revision="original", report_revision="original")
        current["report_fact_ids"] = [f["fact_id"] for f in results]
        current.update(clinical_review={"state": "not_recorded"}, patient_discussion={"state": "not_recorded"})
        summary = {"results": [current], "sections": {"scheduled": [item(call,
            scheduled_start="2026-02-04T12:00:00+02:00", scheduled_end="2026-02-04T14:00:00+02:00",
            contact={"mode": "phone", "who_contacts_whom": "The doctor will call you."},
            patient_missed_call_text="After 14:00, request a nurse callback.")]}}
        return view, summary, request, pending, call, result_owner

    def test_explicit_requested_panel_contact_gets_its_booked_window(self):
        view, summary, _, _, _, _ = self.prospective_fixture()
        before = deepcopy(view)
        add_report_care_context(view, summary)
        current = summary["results"][0]
        follow_up = current["report_follow_up"]
        self.assertEqual(follow_up["state"], "arranged")
        self.assertEqual(len(follow_up["arrangements"]), 1)
        arranged = follow_up["arrangements"][0]
        self.assertEqual(arranged["scheduled_end"], "2026-02-04T14:00:00+02:00")
        self.assertEqual(arranged["patient_missed_call_text"], "After 14:00, request a nurse callback.")
        proof = arranged["contact_evidence"][0]
        self.assertEqual(proof["association_basis"], "explicit_test_request_contact_plan")
        self.assertEqual(proof["source_keys"], ["source-call", "source-plan"])
        self.assertEqual(len(proof["evidence_quotes"]), 2)
        self.assertIn("fact-request", proof["evidence_fact_ids"])
        self.assertEqual(current["clinical_review"], {"state": "not_recorded"})
        self.assertEqual(current["patient_discussion"], {"state": "not_recorded"})
        self.assertNotIn("report_events", current)
        self.assertEqual(view, before)

    def test_different_test_method_or_specimen_does_not_borrow_contact(self):
        for change in ("target", "method", "specimen"):
            with self.subTest(change=change):
                view, summary, _, _, _, results = self.prospective_fixture()
                if change == "target":
                    results["facts"][0]["activity_name"] = "Gamma virus RNA PCR"
                else:
                    view["source_documents"]["source-report"]["content"] = (
                        "Analysis: Antigen panel on nasal specimen." if change == "method"
                        else "Analysis: PCR panel on blood specimen.")
                add_report_care_context(view, summary)
                self.assertEqual(summary["results"][0]["report_follow_up"]["state"], "not_recorded")

    def test_a_negated_contact_plan_cannot_become_a_promise(self):
        for denial in ("The physician will not review the report or contact her.",
                       "No result call is planned. The physician would call only after a new decision."):
            with self.subTest(denial=denial):
                view, summary, _, pending, _, _ = self.prospective_fixture()
                old = pending["facts"][0]["evidence_quotes"][0]
                view["source_documents"]["source-plan"]["content"] = view["source_documents"]["source-plan"]["content"].replace(old, denial)
                pending["facts"][0].update(text=denial, evidence_quotes=[denial], report_events=[{
                    "action": "contact", "status": "planned", "recipient": "unspecified",
                    "object_text": "the report", "evidence_quote": denial}])
                add_report_care_context(view, summary)
                self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])

    def test_contact_with_another_recipient_is_not_a_patient_call(self):
        for plan in ("The physician will review the report and contact her GP.",
                     "The physician will review the report and contact her family.",
                     "The physician will review the report and contact the patient's doctor.",
                     "The physician told the patient the report was expected and would call the laboratory."):
            with self.subTest(plan=plan):
                view, summary, _, pending, _, _ = self.prospective_fixture()
                old = pending["facts"][0]["evidence_quotes"][0]
                view["source_documents"]["source-plan"]["content"] = view["source_documents"]["source-plan"]["content"].replace(old, plan)
                pending["facts"][0].update(text=plan, evidence_quotes=[plan], report_events=[{
                    "action": "contact", "status": "planned", "recipient": "unspecified",
                    "object_text": "the report", "evidence_quote": plan}])
                summary["sections"]["scheduled"] = [item(pending, bucket="scheduled")]
                add_report_care_context(view, summary)
                self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])

    def test_a_later_request_does_not_claim_an_earlier_report(self):
        view, summary, request, _, _, _ = self.prospective_fixture()
        request["facts"][0]["clinical_time"] = "2026-02-10T09:00:00+02:00"
        add_report_care_context(view, summary)
        self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])

    def test_late_documentation_preserves_the_actual_request_time(self):
        view, summary, request, _, _, _ = self.prospective_fixture()
        request["facts"][0]["authored_at"] = "2026-02-10T09:00:00+02:00"
        add_report_care_context(view, summary)
        self.assertEqual(summary["results"][0]["report_follow_up"]["state"], "arranged")

    def test_unsupported_target_or_method_value_cannot_borrow_real_quote(self):
        for field, value in ((0, "Gamma virus and Beta virus"), (1, "Nasal antigen")):
            with self.subTest(value=value):
                view, summary, request, _, _, _ = self.prospective_fixture()
                request["facts"][0]["details"][field]["value"] = value
                add_report_care_context(view, summary)
                self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])

    def test_booking_and_work_plan_are_not_two_contacts(self):
        view, summary, _, pending, call, _ = self.prospective_fixture()
        summary["sections"]["scheduled"].append(item(pending, bucket="scheduled"))
        add_report_care_context(view, summary)
        follow_up = summary["results"][0]["report_follow_up"]
        self.assertEqual([a["activity_id"] for a in follow_up["arrangements"]], [call["id"]])

    def test_inapplicable_booking_does_not_revive_the_earlier_work_plan(self):
        for state in ("completed", "cancelled", "unconfirmed"):
            with self.subTest(state=state):
                view, summary, _, pending, call, _ = self.prospective_fixture()
                summary["sections"]["scheduled"].append(item(pending, bucket="scheduled"))
                if state == "unconfirmed":
                    call["arrangement_context"] = {"state": "completion_unconfirmed", "is_current_arrangement": False}
                else:
                    call["status"] = call["facts"][0]["status"] = state
                add_report_care_context(view, summary)
                self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])

    def test_cancel_notice_does_not_need_to_repeat_the_original_contact_promise(self):
        view, summary, _, pending, call, _ = self.prospective_fixture()
        notice = "The result-call appointment is cancelled."
        call["status"] = "cancelled"
        call["facts"][0].update(status="cancelled", text=notice, evidence_quotes=[notice])
        view["source_documents"]["source-call"]["content"] = notice
        summary["sections"]["scheduled"] = [item(pending, bucket="scheduled")]
        add_report_care_context(view, summary)
        self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])

    def test_prospective_request_chain_does_not_upgrade_an_unbooked_work_plan(self):
        view, summary, _, pending, call, _ = self.prospective_fixture()
        view["tracks"][0]["activities"].remove(call)
        summary["sections"]["scheduled"] = [item(pending, bucket="scheduled")]
        add_report_care_context(view, summary)
        self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])

    def test_repeated_report_or_request_is_ambiguous(self):
        for duplicate in ("report", "request"):
            with self.subTest(duplicate=duplicate):
                view, summary, request, _, _, results = self.prospective_fixture()
                owner = deepcopy(results if duplicate == "report" else request)
                owner["id"] += "-repeat"
                for f in owner["facts"]:
                    f["fact_id"] += "-repeat"
                    f["source_key"] += "-repeat"
                key = "source-report" if duplicate == "report" else "source-plan"
                view["source_documents"][key + "-repeat"] = deepcopy(view["source_documents"][key])
                view["tracks"][0]["activities"].append(owner)
                add_report_care_context(view, summary)
                self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])

    def test_two_order_objects_in_same_paragraph_do_not_resolve_generic_report(self):
        view, summary, request, _, _, _ = self.prospective_fixture()
        another = deepcopy(request)
        another["id"] = "another-request"
        another["facts"][0].update(fact_id="fact-another-request", evidence_quotes=["A chest X-ray is also ordered."], details=[])
        view["source_documents"]["source-plan"]["content"] = view["source_documents"]["source-plan"]["content"].replace(
            "The patient", "A chest X-ray is also ordered. The patient", 1)
        view["tracks"][0]["activities"].append(another)
        add_report_care_context(view, summary)
        self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])

    def test_unclear_patient_old_revision_and_inactive_calls_do_not_create_promises(self):
        for condition in ("recipient", "corrected", "version", "cancelled", "completed", "withdrawn-link"):
            with self.subTest(condition=condition):
                view, summary, _, _, call, _ = self.prospective_fixture()
                if condition == "recipient":
                    view["source_documents"]["source-plan"]["content"] = view["source_documents"]["source-plan"]["content"].replace(
                        "The patient is stable at home while results are pending.", "Further assessment is pending.")
                elif condition == "corrected":
                    summary["results"][0]["corrected"] = True
                elif condition == "version":
                    summary["results"][0]["report_revision"] = "v2"
                elif condition in {"cancelled", "completed"}:
                    call["status"] = call["facts"][0]["status"] = condition
                else:
                    view["source_documents"]["source-call"]["links"] = []
                add_report_care_context(view, summary)
                self.assertEqual(summary["results"][0]["report_follow_up"]["arrangements"], [])


if __name__ == "__main__":
    unittest.main()
