"""当前等待说明不能绕过逐条未核背景；普通有据的排期责任继续可见。"""
from copy import deepcopy
import unittest

from pathway_generator.cases import load_cases
from pathway_generator.models import BoundFact
from pathway_generator.overview import _waiting_responsibility
from pathway_generator.projection import build_pathway
from pathway_generator.presentation import add_care_steps
from test_scheduling_responsibility import scenario, AS_OF, NOTE, ORDER, CONSULT, note_fact, resolve


SNAPSHOT = {"snapshot_id": "offline", "links": {"version": "offline", "catalogId": "offline",
    "sources": [], "entries": []}, "explanations": {"version": "offline", "catalogId": "offline",
    "sources": [], "entries": []}}


def unresolved(row, paragraph):
    row["instruction_scope"] = {"kind": "unknown", "text": row["text"],
        "evidence_quotes": list(row["evidence_quotes"]), "context_basis": "unresolved",
        "context_evidence": [paragraph]}


def complete_view(unresolved_ids=(), *, wrong_version=None):
    parts = scenario()
    case = load_cases()["type1-diabetes"]
    sources = [case.records[key] for key in (NOTE, ORDER, CONSULT)]
    by_key = {source.key: source for source in sources}
    bound = []
    for activity in parts[2].values():
        for row in activity["facts"]:
            source = by_key[row["source_key"]]
            row = {**deepcopy(row), "care_track": activity["track_id"], "phase": activity["phase"],
                "organization_id": source.organizationId, "author_role": source.authorRole}
            if row["fact_id"] in unresolved_ids:
                unresolved(row, parts[3][NOTE]["links"][0]["ownQuote"])
            if row["fact_id"] == wrong_version:
                row["source_revision"] = "unapproved-other-revision"
            bound.append(BoundFact.model_validate(row))
    view = build_pathway("p", bound, sources, as_of=AS_OF, version=1, knowledge_snapshot=SNAPSHOT)
    add_care_steps(view, SNAPSHOT)
    return view


class SchedulingContextBoundaryTests(unittest.TestCase):
    def test_all_unresolved_directions_do_not_reappear_in_current_waiting_explanation(self):
        view = complete_view({"ask", "no-self", "schedule", "notify"})
        waiting = view["patient_summary"]["home"]["waiting"]
        self.assertEqual(waiting["kind"], "booking")
        self.assertEqual(waiting["responsibility_text"], "The record does not say who will arrange the appointment.")
        self.assertNotIn("responsibility_fact_ids", waiting)
        self.assertFalse({"ask", "no-self", "schedule", "notify"} & set(waiting["fact_ids"]))
        self.assertEqual(view["next_actions"], [])
        self.assertEqual(view["patient_summary"]["today"], [])
        stored = {row["fact_id"]: row for track in view["tracks"] for activity in track["activities"] for row in activity["facts"]}
        for identifier in ("ask", "no-self", "schedule", "notify"):
            self.assertEqual(stored[identifier]["instruction_scope"]["context_basis"], "unresolved")

    def test_mixed_context_retains_confirmed_staff_assignment_without_uncertain_patient_directions(self):
        view = complete_view({"ask", "no-self"})
        waiting = view["patient_summary"]["home"]["waiting"]
        self.assertEqual(waiting["responsible_party"], "care_team")
        self.assertIn("radiology scheduling team will arrange", waiting["responsibility_text"])
        self.assertIn("ward nurse will tell you", waiting["responsibility_text"])
        self.assertNotIn("do not need to book", waiting["responsibility_text"])
        self.assertNotIn("can ask", waiting["responsibility_text"])
        self.assertEqual(set(waiting["responsibility_fact_ids"]), {"schedule", "notify"})
        self.assertFalse({"ask", "no-self"} & set(waiting["fact_ids"]))

    def test_ordinary_accurate_legacy_responsibility_is_retained(self):
        waiting = complete_view()["patient_summary"]["home"]["waiting"]
        self.assertEqual(waiting["responsible_party"], "care_team")
        self.assertEqual(set(waiting["responsibility_fact_ids"]), {"schedule", "notify", "no-self", "ask"})
        self.assertIn("can ask", waiting["responsibility_text"])

    def test_wrong_source_version_cannot_supply_current_responsibility(self):
        waiting = complete_view({"ask", "no-self"}, wrong_version="schedule")["patient_summary"]["home"]["waiting"]
        self.assertEqual(waiting["responsibility_text"], "The record does not say who will arrange the appointment.")
        self.assertNotIn("responsibility_fact_ids", waiting)

    def test_legacy_consumer_cannot_recover_the_unresolved_assignment(self):
        parts = scenario()
        item, scan, activities, documents = parts
        assignment = deepcopy(note_fact(parts, "schedule"))
        assignment["source_links"] = []
        documents[NOTE]["links"] = []
        scan["facts"].append(assignment)
        del activities["a-schedule"]
        previous = _waiting_responsibility(item, scan, activities, "booking", documents)
        self.assertIsNotNone(previous)
        unresolved(assignment, documents[NOTE]["content"])
        self.assertIsNone(_waiting_responsibility(item, scan, activities, "booking", documents))


if __name__ == "__main__":
    unittest.main()
