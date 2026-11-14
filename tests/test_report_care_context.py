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
        self.assertIsInstance(saved_context, dict)
        self.assertEqual(summary, original_summary)


if __name__ == "__main__":
    unittest.main()
