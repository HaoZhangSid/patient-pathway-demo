"""同药说明按对象、版本与原句关联，不把整篇记录变成用药指引。"""
from copy import deepcopy
import unittest

from pathway_generator.instruction_context import build_instruction_contexts
from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.presentation import add_care_steps
from pathway_generator.projection import build_pathway


WHEN = "2026-05-20T12:00:00+03:00"
AS_OF = "2026-05-20T13:00:00+03:00"
DOSE = "Recordedol 250 mg tablets: take one tablet only if needed for pain, no more than 3 doses in 24 hours."
SAFETY = "Do not take another product containing Recordedol at the same time."
ASK = "If you are unsure about these instructions, request a nurse callback before taking further medicine under this instruction."
OLD = "Use symptom-relief medicine as discussed."


def scenario(*, structured=False):
    content = f"Medication instruction: {DOSE}\nMedicine safety: {SAFETY} {ASK}\nOther care: Rest. Drink fluids."
    doc = {"key": "clarification", "source_identity": ["clinic", "local-p", "note"],
           "source_revision": "r1", "operation": "create", "author_role": "physician",
           "authored_at": WHEN, "conditionEpisodeId": "episode", "content": content}
    old_doc = {**doc, "key": "old", "source_identity": ["clinic", "local-p", "old"], "content": OLD}

    def fact(identifier, text, **changes):
        row = {"fact_id": identifier, "fact_type": "instruction", "activity_type": "medication",
               "activity_name": identifier, "text": text, "evidence_quotes": [text], "details": [],
               "source_key": "clarification", "source_revision": "r1", "source_identity": doc["source_identity"],
               "status": "conditional", "authored_at": WHEN, "received_at": WHEN,
               "episode_id": "episode", "responsible_party": "patient", "patient_action": True}
        row.update(changes)
        return row

    dose = fact("dose", DOSE)
    if structured:
        dose["details"] = [{"name": "medication", "value": "Recordedol", "evidence_quote": DOSE}]
    old = fact("old-dose", OLD, source_key="old", source_identity=old_doc["source_identity"])
    rows = [old, dose, fact("safety", SAFETY), fact("ask", ASK, activity_type="contact"),
            fact("rest", "Rest.", activity_type="care"), fact("fluids", "Drink fluids.", activity_type="care"),
            fact("background", "No medicine dispensing is recorded.", fact_type="context", is_negated=True),
            fact("appointment", "Nurse review is planned.", fact_type="appointment", activity_type="contact")]
    activities = [{"id": "activity-" + row["fact_id"], "title": row["activity_name"], "facts": [row]}
                  for row in rows]
    if not structured:
        activities[0]["instruction_applicability"] = {"old-dose": {
            "state": "ended", "reason": "recorded_instruction_replaced", "replacement_fact_ids": ["dose"],
            "replacement_sources": [{"source_key": "clarification", "source_revision": "r1",
                                     "source_identity": doc["source_identity"], "replacement_quote": DOSE,
                                     "replacement_object": "Recordedol"}]}}
    return activities, {"clarification": doc, "old": old_doc}


def row(activities, identifier):
    return next(fact for activity in activities for fact in activity["facts"] if fact["fact_id"] == identifier)


def contexts(activities, docs):
    return build_instruction_contexts(activities, docs, AS_OF).get("dose", {}).get("context_items", [])


class InstructionContextTests(unittest.TestCase):
    def test_verified_replacement_links_only_own_safety_and_same_paragraph_pointer(self):
        activities, docs = scenario()
        before = deepcopy((activities, docs))

        result = build_instruction_contexts(activities, docs, AS_OF)

        self.assertEqual(set(result), {"dose"})
        self.assertEqual(result["dose"]["object_text"], "Recordedol")
        self.assertEqual([item["fact_id"] for item in result["dose"]["context_items"]], ["safety", "ask"])
        for item in result["dose"]["context_items"]:
            self.assertEqual(item["patient_text"], row(activities, item["fact_id"])["text"])
            self.assertIn(item["evidence_quote"], docs[item["source_key"]]["content"])
            self.assertEqual(item["source_revision"], "r1")
            self.assertEqual(item["source_identity"], ["clinic", "local-p", "note"])
        self.assertEqual((activities, docs), before)

    def test_independent_structured_medicine_needs_no_replacement_or_disease_template(self):
        activities, docs = scenario(structured=True)
        self.assertEqual([item["fact_id"] for item in contexts(activities, docs)], ["safety", "ask"])
        for key, value in (("value", "Other medicine"), ("evidence_quote", "not recorded")):
            with self.subTest(field=key):
                changed = deepcopy(activities)
                row(changed, "dose")["details"][0][key] = value
                self.assertEqual(build_instruction_contexts(changed, docs, AS_OF), {})

    def test_claimed_replacement_must_keep_unique_object_identity_and_episode(self):
        for change in ("revision", "identity", "object", "quote", "episode", "missing-old"):
            with self.subTest(change=change):
                activities, docs = scenario()
                evidence = activities[0]["instruction_applicability"]["old-dose"]["replacement_sources"][0]
                if change == "revision": evidence["source_revision"] = "r2"
                if change == "identity": evidence["source_identity"] = ["clinic", "another-patient", "note"]
                if change == "object": evidence["replacement_object"] = "Otherol"
                if change == "quote": evidence["replacement_quote"] = "Not in the original record."
                if change == "episode": row(activities, "old-dose")["episode_id"] = "other-episode"
                if change == "missing-old": activities = activities[1:]
                self.assertEqual(build_instruction_contexts(activities, docs, AS_OF), {})

    def test_context_identity_version_and_episode_are_checked_per_fact(self):
        for field, value in (("source_revision", "r2"), ("source_identity", ["clinic", "other-p", "note"]),
                             ("episode_id", "other-episode"), ("source_key", "missing"),
                             ("received_at", "2026-05-20T14:00:00+03:00"), ("is_negated", True),
                             ("is_historical", True), ("status", "cancelled")):
            with self.subTest(field=field):
                activities, docs = scenario()
                row(activities, "ask")[field] = value
                self.assertEqual([item["fact_id"] for item in contexts(activities, docs)], ["safety"])

    def test_same_source_and_shared_quote_do_not_lend_the_medicine_object(self):
        activities, docs = scenario()
        rest = row(activities, "rest")
        rest.update(activity_name="Recordedol medicine safety", evidence_quotes=[docs["clarification"]["content"]])
        self.assertEqual([item["fact_id"] for item in contexts(activities, docs)], ["safety", "ask"])
        row(activities, "safety")["evidence_quotes"] = [docs["clarification"]["content"]]
        self.assertEqual(contexts(activities, docs), [])

    def test_another_medicine_and_unrelated_appointments_never_join(self):
        activities, docs = scenario()
        other = "Do not take Otherol with another medicine."
        docs["clarification"]["content"] += "\nOther medicine safety: " + other
        extra = deepcopy(row(activities, "safety"))
        extra.update(fact_id="other-safety", text=other, evidence_quotes=[other])
        activities.append({"id": "other-safety", "facts": [extra]})
        self.assertEqual([item["fact_id"] for item in contexts(activities, docs)], ["safety", "ask"])

    def test_ambiguous_two_positive_medicines_reject_unbound_pointer(self):
        for mixed in (False, True):
            with self.subTest(mixed_fact=mixed):
                activities, docs = scenario()
                second = "Otherol 100 mg: take one tablet in the morning."
                docs["clarification"]["content"] += "\nOther medicine: " + second
                if mixed:
                    row(activities, "dose")["text"] += " " + second
                    self.assertEqual(contexts(activities, docs), [])
                else:
                    extra = deepcopy(row(activities, "dose"))
                    extra.update(fact_id="second-dose", text=second, evidence_quotes=[second])
                    activities.append({"id": "second-dose", "facts": [extra]})
                    self.assertEqual([item["fact_id"] for item in contexts(activities, docs)], ["safety"])

    def test_second_source_regimen_cannot_be_ignored_just_because_extraction_omitted_it(self):
        activities, docs = scenario()
        docs["clarification"]["content"] += "\nOther medicine: Otherol 100 mg: take one tablet each morning."
        self.assertEqual([item["fact_id"] for item in contexts(activities, docs)], ["safety"])

    def test_use_window_heading_and_same_regimen_limit_are_not_extra_medicines(self):
        activities, docs = scenario()
        docs["clarification"]["content"] += ("\nUse window: This instruction applies only during the recorded window. "
                                               "Take it only when needed. Take no more than the recorded daily maximum.")
        self.assertEqual([item["fact_id"] for item in contexts(activities, docs)], ["safety", "ask"])

    def test_pointer_needs_one_unique_paragraph_and_its_own_exact_quote(self):
        for change in ("separate-paragraph", "duplicate-paragraph", "changed-fact", "no-pointer"):
            with self.subTest(change=change):
                activities, docs = scenario()
                if change == "separate-paragraph":
                    docs["clarification"]["content"] = docs["clarification"]["content"].replace(SAFETY + " " + ASK, SAFETY + "\n" + ASK)
                if change == "duplicate-paragraph":
                    docs["clarification"]["content"] += "\n" + ASK
                if change == "changed-fact": row(activities, "ask")["text"] += " Use another medicine now."
                if change == "no-pointer":
                    changed = "If you are unsure, request a nurse callback before taking further medicine."
                    docs["clarification"]["content"] = docs["clarification"]["content"].replace(ASK, changed)
                    row(activities, "ask").update(text=changed, evidence_quotes=[changed])
                self.assertEqual([item["fact_id"] for item in contexts(activities, docs)], ["safety"])

    def test_future_and_ended_anchors_keep_context_without_changing_child_states(self):
        for state in ("upcoming", "ended"):
            with self.subTest(state=state):
                activities, docs = scenario()
                dose_activity = next(activity for activity in activities if activity["id"] == "activity-dose")
                dose_activity["instruction_applicability"] = {"dose": {"state": state}}
                before = deepcopy(activities)
                self.assertEqual([item["fact_id"] for item in contexts(activities, docs)], ["safety", "ask"])
                self.assertEqual(activities, before)

    def test_complete_projection_attaches_context_to_future_conditional_and_ended_entrances(self):
        activities, docs = scenario(structured=True)
        dose = row(activities, "dose")
        dose["instruction_scope"] = {"kind": "time_window", "text": DOSE, "condition": "Only if needed for pain",
                                     "starts_at": "2026-05-20T14:00:00+03:00",
                                     "ends_at": "2026-05-20T16:00:00+03:00", "evidence_quotes": [DOSE]}
        facts = [BoundFact.model_validate({"care_track": "unfamiliar-care", "phase": "treatment",
                                          "organization_id": "clinic", "author_role": "physician", "clinical_time": WHEN,
                                          **fact}) for activity in activities for fact in activity["facts"]]
        sources = [SourceEnvelope(key=doc["key"], identity=dict(zip(("systemId", "sourcePatientId", "recordId"), doc["source_identity"])),
                                  revisionId=doc["source_revision"], operation="create", organizationId="clinic", unitId="clinic",
                                  authorRole="physician", authoredAt=WHEN, clinicalTime=WHEN,
                                  sourcePayload={"content": doc["content"], "conditionEpisodeId": "episode"}) for doc in docs.values()]
        snapshot = {"snapshot_id": "offline-instruction-context", "links": {
            "version": "offline", "catalogId": "offline", "sources": [], "entries": []},
            "explanations": {"catalogId": "patient-explanations", "version": "offline", "entries": [], "sources": []}}
        original = [fact.model_dump(mode="json") for fact in facts]
        for when, entrance, state in (("2026-05-20T13:00:00+03:00", "upcoming_instructions", "upcoming"),
                                      ("2026-05-20T14:01:00+03:00", "conditional", "conditional"),
                                      ("2026-05-20T17:00:00+03:00", "ended_instructions", "ended")):
            with self.subTest(state=state):
                view = build_pathway("patient", facts, sources, as_of=when, version=1, knowledge_snapshot=snapshot)
                view = add_care_steps(view, snapshot)
                summary = view["patient_summary"]
                items = summary["sections"]["conditional"] if entrance == "conditional" else summary[entrance]
                item = next(item for item in items if "dose" in item["fact_ids"])
                self.assertEqual(item["fact_ids"], ["dose"])
                self.assertEqual(item["applicability"]["state"], state)
                self.assertEqual([context["fact_id"] for context in item["instruction_context"]["context_items"]], ["safety", "ask"])
                self.assertFalse(any("dose" in today.get("fact_ids", []) for today in summary["today"]))
                self.assertEqual([fact.model_dump(mode="json") for fact in facts], original)


if __name__ == "__main__":
    unittest.main()
