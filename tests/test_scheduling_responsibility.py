"""排期责任按真实来源形状逐句关联，不依赖AI把四句合成一条事实。"""
from copy import deepcopy
import unittest

from pathway_generator.cases import load_cases
from pathway_generator.overview import build_overview
from pathway_generator.projection import source_document_metadata, refresh_next_actions
from pathway_generator.presentation import build_patient_summary
from pathway_generator.scheduling_responsibility import resolve_scheduling_responsibility
from pathway_generator.scheduling_responsibility import (published_scheduling_references,
    retain_scheduling_references, scheduling_scope_documents)
from pathway_generator.instruction_applicability import annotate_applicability


AS_OF = "2025-10-05T16:17:00+03:00"
NOTE = "t1d-mri-scheduling-responsibility"
ORDER = "arr-t1d-mri-request-original"
CONSULT = "doc-t1d-011-surgical-consult"


def scenario(*, split=True):
    case = load_cases()["type1-diabetes"]
    sources = [case.records[key] for key in (NOTE, ORDER, CONSULT)]
    documents = source_document_metadata(sources, {source.key for source in sources})
    note, order, consult = (documents[key] for key in (NOTE, ORDER, CONSULT))
    paragraph = note["links"][0]["ownQuote"]
    first, compound, no_self, ask = paragraph.split(". ")
    first += "."; compound += "."; no_self += "."
    scheduling, notification = compound.split(", and ")
    scheduling += "."

    def fact(identifier, text, key=NOTE, **changes):
        document = documents[key]
        row = {"fact_id": identifier, "source_key": key, "source_revision": document["source_revision"],
               "source_identity": list(document["source_identity"]), "authored_at": document["authored_at"],
               "clinical_time": document["clinical_time"], "received_at": AS_OF,
               "fact_type": "work_plan", "activity_type": "care", "activity_name": "Foot MRI arrangement",
               "status": "planned", "text": text, "evidence_quotes": [text], "responsible_party": "care_team",
               "episode_id": note["conditionEpisodeId"], "source_links": deepcopy(document["links"]),
               "patient_action": False}
        row.update(changes)
        return row

    target = fact("order", order["content"], ORDER, fact_type="order", activity_type="test",
                  activity_name="MRI", explicit_id=order["arrangementId"], status="ordered", episode_id=None)
    counterpart_text = order["content"].removeprefix("Plan: ")
    counterpart = fact("consult-order", counterpart_text, CONSULT, fact_type="order", activity_type="test",
                       activity_name="Foot magnetic resonance imaging", status="ordered")
    scan = {"id": "mri", "track_id": "foot", "activity_type": "test", "title": "Foot magnetic resonance imaging",
            "phase": "investigation", "clinical_time": order["clinical_time"], "status": "ordered",
            "facts": [target, counterpart], "source_keys": [ORDER, CONSULT]}
    if split:
        facts = [fact("unset", first, fact_type="context", status="reported"),
                 fact("schedule", scheduling, evidence_quotes=[compound]),
                 fact("notify", notification, evidence_quotes=[compound]),
                 fact("no-self", no_self, fact_type="instruction", status="active", responsible_party="patient"),
                 fact("ask", ask, fact_type="instruction", status="conditional", responsible_party="patient")]
    else:
        facts = [fact("all", paragraph)]
    activities = {"mri": scan, **{"a-" + row["fact_id"]: {
        "id": "a-" + row["fact_id"], "track_id": "general", "activity_type": "care", "phase": "investigation",
        "title": row["activity_name"], "status": row["status"], "clinical_time": row["clinical_time"],
        "facts": [row], "source_keys": [NOTE]} for row in facts}}
    item = {"activity_id": "mri", "track_id": "foot", "status": "ordered", "source_keys": [ORDER, CONSULT],
            "fact_ids": ["order", "consult-order"]}
    return item, scan, activities, documents


def resolve(parts):
    return resolve_scheduling_responsibility(*parts, AS_OF)


def note_fact(parts, identifier):
    return parts[2]["a-" + identifier]["facts"][0]


def overview(parts):
    item, _scan, activities, documents = parts
    view = {"as_of": AS_OF, "source_documents": documents, "tracks": [
        {"id": key, "current_stage": "investigation", "status": "active", "activities": [a for a in activities.values() if a["track_id"] == key]}
        for key in ("foot", "general")]}
    return build_overview(view, {"sections": {"waiting": [item]}})


def stage_scenario(*, booked=True, performed=False, replaced=False):
    parts = scenario()
    case = load_cases()["type1-diabetes"]
    _item, _scan, activities, documents = parts
    note_fact(parts, "schedule")["instruction_scope"] = {"kind": "event", "text": "this foot MRI appointment"}
    note_fact(parts, "notify")["instruction_scope"] = {"kind": "condition", "condition": "when the appointment is available"}
    note_fact(parts, "ask").update(patient_action=True, activity_type="communication",
        instruction_scope={"kind": "condition", "condition": "While waiting in hospital for this foot MRI",
                           "stage": "While waiting in hospital for this foot MRI"})
    note_fact(parts, "no-self").update(fact_type="context", status="reported", patient_action=False)

    def add(key, identifier, **values):
        source = case.records[key]
        documents.update(source_document_metadata([source], {key}))
        document = documents[key]
        fact = deepcopy(note_fact(parts, "schedule"))
        fact.update(fact_id=identifier, source_key=key, source_identity=document["source_identity"],
                    source_revision=document["source_revision"], authored_at=document["authored_at"],
                    clinical_time=document["clinical_time"], received_at=document["authored_at"],
                    instruction_scope=None, source_links=deepcopy(document["links"]), **values)
        activities["a-" + identifier] = {"id": "a-" + identifier, "track_id": "foot", "facts": [fact],
            "activity_type": fact["activity_type"], "status": fact["status"], "title": fact["activity_name"],
            "clinical_time": fact["clinical_time"], "phase": "investigation", "source_keys": [key]}
        return fact

    if booked:
        source = case.records["arr-t1d-mri-original"]
        add(source.key, "booking", fact_type="appointment", activity_type="test", activity_name="Left-foot MRI",
            status="booked", explicit_id=source.sourcePayload["arrangementId"],
            scheduled_start=source.sourcePayload["scheduledStart"], text=source.sourcePayload["content"],
            evidence_quotes=[source.sourcePayload["content"]], episode_id=None, encounter_id=None)
    if performed:
        add("doc-t1d-034-mri-device-completion", "performed", fact_type="procedure", activity_type="test",
            activity_name="Foot MRI", status="performed", text="Foot MRI was performed from 11:05 to 11:35.",
            evidence_quotes=["the foot MRI ran from 11:05 to 11:35"],
            performed_start="2025-10-07T11:05:00+03:00", performed_end="2025-10-07T11:35:00+03:00",
            occurred_at="2025-10-07", encounter_id="inpatient-stay")
    if replaced:
        source = case.records["arr-t1d-mri-request-fulfilled"]
        old = case.records[ORDER]
        documents.update(source_document_metadata([old, source], {old.key, source.key}))
        target = activities["mri"]["facts"][0]
        target.update(source_key=source.key, source_revision=source.revisionId,
            source_identity=list(source.identity.token()), status="completed",
            authored_at=source.authoredAt, clinical_time=source.clinicalTime,
            text=source.sourcePayload["content"], evidence_quotes=[source.sourcePayload["content"]])
    return parts


def annotate_stage(parts, as_of="2025-10-07T14:00:00+03:00"):
    annotate_applicability(list(parts[2].values()), as_of, parts[3])
    return {key: parts[2]["a-" + key].get("instruction_applicability", {}).get(key, {})
            for key in ("schedule", "notify", "ask", "unset", "no-self")}


class SchedulingResponsibilityTests(unittest.TestCase):
    def test_booking_ends_only_scheduling_phase_and_never_certifies_notification_or_execution(self):
        parts = stage_scenario()
        before = deepcopy([fact for a in parts[2].values() for fact in a["facts"]])
        states = annotate_stage(parts)
        self.assertEqual(states["schedule"]["state"], "ended")
        self.assertEqual(states["notify"]["state"], "ended")
        self.assertEqual(states["notify"]["reason"], "recorded_scheduling_stage_ended")
        self.assertFalse(states["notify"]["completion_claim"])
        self.assertEqual(states["ask"]["state"], "conditional")
        self.assertEqual(note_fact(parts, "notify")["status"], "planned")
        self.assertEqual(before, [fact for a in parts[2].values() for fact in a["facts"]])
        self.assertEqual(states["unset"], {})
        self.assertEqual(states["no-self"], {})

    def test_accurate_performance_ends_finite_wait_across_encounters_and_keeps_evidence(self):
        parts = stage_scenario(performed=True)
        state = annotate_stage(parts)["ask"]
        self.assertEqual(state["state"], "ended")
        self.assertEqual(state["reason"], "recorded_waiting_event_ended")
        self.assertIn("performed", state["fact_ids"])
        self.assertIn("the foot MRI ran from 11:05 to 11:35", state["evidence_quotes"])
        self.assertFalse(state["completion_claim"])
        self.assertEqual(note_fact(parts, "ask")["status"], "conditional")

    def test_old_request_after_fulfilled_uses_exact_original_metadata_and_alias(self):
        parts = stage_scenario(performed=True, replaced=True)
        self.assertEqual(annotate_stage(parts)["ask"]["state"], "ended")
        for problem in ("original-quote", "original-revision", "alias", "current-identity"):
            with self.subTest(problem=problem):
                parts = stage_scenario(performed=True, replaced=True)
                current = parts[3]["arr-t1d-mri-request-fulfilled"]
                if problem == "original-quote": parts[3][ORDER]["content"] = "Different order."
                if problem == "original-revision": parts[3][ORDER]["source_revision"] = "another"
                if problem == "alias": current["record_aliases"] = []
                if problem == "current-identity": current["source_identity"][-1] = "other-order"
                self.assertNotEqual(annotate_stage(parts)["ask"]["state"], "ended")

    def test_same_named_unlinked_undated_cancelled_or_future_booking_does_not_end_schedule(self):
        for problem in ("unlinked", "undated", "cancelled", "future", "wrong-patient", "wrong-episode", "wrong-revision"):
            with self.subTest(problem=problem):
                parts = stage_scenario()
                document = parts[3]["arr-t1d-mri-original"]
                fact = parts[2]["a-booking"]["facts"][0]
                if problem == "unlinked": document["links"] = []
                if problem == "undated": document["scheduledStart"] = None
                if problem == "cancelled": document["status"] = "cancelled"
                if problem == "future": fact["received_at"] = "2025-10-08T12:00:00+03:00"
                if problem == "wrong-patient": fact["source_identity"][1] = "other-patient"
                if problem == "wrong-episode": fact["episode_id"] = "another-episode"
                if problem == "wrong-revision": document["links"][1]["revisionId"] = "wrong"
                self.assertNotEqual(annotate_stage(parts)["schedule"]["state"], "ended")

    def test_unknown_or_invalid_date_and_earlier_booking_cannot_end_later_instruction(self):
        for value in ("TBD", "unknown", "2025-13-99", "2025-10"):
            with self.subTest(value=value):
                parts = stage_scenario()
                parts[3]["arr-t1d-mri-original"]["scheduledStart"] = value
                parts[2]["a-booking"]["facts"][0]["scheduled_start"] = value
                self.assertNotEqual(annotate_stage(parts)["schedule"]["state"], "ended")
        parts = stage_scenario()
        note_fact(parts, "schedule")["authored_at"] = "2025-10-07T08:00:00+03:00"
        self.assertNotEqual(annotate_stage(parts)["schedule"]["state"], "ended")

    def test_explicit_other_method_does_not_borrow_source_mri_condition(self):
        for method in ("CT", "computed tomography", "ultrasonography", "X-ray"):
            with self.subTest(method=method):
                parts = stage_scenario(performed=True)
                note_fact(parts, "ask")["text"] = note_fact(parts, "ask")["text"].replace("MRI", method)
                self.assertNotEqual(annotate_stage(parts)["ask"]["state"], "ended")

    def test_full_paragraph_keeps_same_clause_ids_from_waiting_to_booking_and_execution(self):
        parts = stage_scenario()
        whole = deepcopy(note_fact(parts, "schedule"))
        whole.update(text=parts[3][NOTE]["links"][0]["ownQuote"],
            evidence_quotes=[parts[3][NOTE]["links"][0]["ownQuote"]])
        parts[2]["a-schedule"]["facts"] = [whole]
        for key in ("notify", "ask", "unset", "no-self"):
            parts[2].pop("a-" + key)
        annotate_applicability(list(parts[2].values()), "2025-10-07T14:00:00+03:00", parts[3])
        owner = parts[2]["a-schedule"]
        first = owner["temporal_instructions"]["schedule"]["items"]
        self.assertEqual({p["state"] for p in first}, {"ended", "conditional", "unknown"})
        self.assertNotEqual(owner["instruction_applicability"]["schedule"]["state"], "ended")
        actual_parts = stage_scenario(performed=True)
        parts[2]["a-performed"] = actual_parts[2]["a-performed"]
        parts[3].update({k:v for k,v in actual_parts[3].items() if k not in parts[3]})
        annotate_applicability(list(parts[2].values()), "2025-10-07T14:00:00+03:00", parts[3])
        last = owner["temporal_instructions"]["schedule"]["items"]
        self.assertEqual([p["item_id"] for p in first], [p["item_id"] for p in last])
        self.assertTrue(all(p["state"] == "ended" for p in last))

    def test_precise_responsibility_tail_keeps_its_original_finite_wait_scope(self):
        parts = stage_scenario(performed=True)
        note_fact(parts, "ask")["responsibility_text"] = "the patient can ask the ward nurse directly about the arrangement."
        self.assertEqual(annotate_stage(parts)["ask"]["state"], "ended")
        clauses = parts[2]["a-ask"]["temporal_instructions"]["ask"]["items"]
        self.assertTrue(clauses[0]["exact_quote"].startswith("While waiting in hospital for this foot MRI"))
        self.assertIn("you can ask", clauses[0]["display_text"])
        self.assertNotIn("the patient", clauses[0]["display_text"])
        initial = stage_scenario(booked=False)
        note_fact(initial, "ask")["responsibility_text"] = note_fact(parts, "ask")["responsibility_text"]
        annotate_stage(initial)
        earlier = initial[2]["a-ask"]["temporal_instructions"]["ask"]["items"]
        self.assertEqual(clauses[0]["item_id"], earlier[0]["item_id"])
        self.assertEqual(clauses[0]["display_text"], earlier[0]["display_text"])

    def test_actual_summary_conditional_and_ended_items_consume_the_same_clause_identity(self):
        outputs = []
        for performed in (False, True):
            parts = stage_scenario(performed=performed)
            note_fact(parts, "ask")["responsibility_text"] = "the patient can ask the ward nurse directly about the arrangement."
            annotate_stage(parts)
            activities = list(parts[2].values())
            for activity in activities:
                activity.update(planned_start=None, planned_end=None, arrival_time=None,
                                display_kind="instructions" if activity["id"] == "a-ask" else "care")
            view = {"as_of": "2025-10-07T14:00:00+03:00", "next_actions": [],
                    "source_documents": parts[3], "tracks": [
                        {"id": key, "title": key, "status": "active", "current_stage": "investigation",
                         "activities": [a for a in activities if a["track_id"] == key]} for key in ("foot", "general")]}
            refresh_next_actions(view)
            summary = build_patient_summary(view)
            section = summary["ended_instructions"] if performed else summary["sections"]["conditional"]
            item = next(item for item in section if "ask" in item.get("fact_ids", []))
            self.assertTrue(item["applicability"]["temporal_item_ids"])
            outputs.append(item["applicability"]["temporal_item_ids"])
        self.assertEqual(outputs[0], outputs[1])

    def test_reference_archive_uses_only_matching_successfully_published_facts(self):
        before = stage_scenario()
        prior = {"version": 34, "as_of": "2025-10-07T14:00:00+03:00",
                 "source_documents": before[3], "tracks": [{"activities": list(before[2].values())}]}
        parts = stage_scenario(performed=True, replaced=True)
        parts[3].pop(ORDER)
        view = {"version": 40, "as_of": "2025-10-07T14:00:00+03:00", "source_documents": parts[3]}
        publications = [{"revision": 34, "view": prior}]
        references = published_scheduling_references(view, publications)
        self.assertIn(ORDER, references)
        retain_scheduling_references(parts[3], references, view["as_of"])
        self.assertNotIn(ORDER, parts[3])
        self.assertIn(ORDER, scheduling_scope_documents(parts[3]))
        self.assertEqual(annotate_stage(parts)["ask"]["state"], "ended")
        for problem in ("no-fact", "wrong-version", "future-publication", "future-source"):
            with self.subTest(problem=problem):
                changed = deepcopy(prior)
                if problem == "no-fact": changed["tracks"] = []
                if problem == "wrong-version": changed["source_documents"][ORDER]["source_revision"] = "wrong"
                if problem == "future-source": changed["source_documents"][ORDER]["authored_at"] = "2025-10-08T12:00:00+03:00"
                refs = published_scheduling_references(view, [{"revision": 41 if problem == "future-publication" else 34, "view": changed}])
                self.assertNotIn(ORDER, refs)

    def test_only_actual_matching_investigation_ends_wait_not_report_or_safety_preparation(self):
        for problem in ("no-execution-link", "wrong-version", "future", "result", "safety", "different-episode", "no-authoritative-link", "earlier-execution"):
            with self.subTest(problem=problem):
                parts = stage_scenario(performed=True)
                actual = parts[2]["a-performed"]["facts"][0]
                document = parts[3][actual["source_key"]]
                if problem == "no-execution-link": document["links"] = []
                if problem == "wrong-version": document["links"][0]["revisionId"] = "wrong"
                if problem == "future": actual["performed_end"] = "2025-10-08T11:35:00+03:00"
                if problem == "result": actual.update(fact_type="result", status="final")
                if problem == "safety": actual.update(activity_type="procedure", text="MRI safety questionnaire was completed.")
                if problem == "different-episode": actual["episode_id"] = "another-episode"
                if problem == "no-authoritative-link": parts[3][NOTE]["links"] = []
                if problem == "earlier-execution": note_fact(parts, "ask")["clinical_time"] = "2025-10-07T12:00:00+03:00"
                self.assertNotEqual(annotate_stage(parts)["ask"]["state"], "ended")

    def test_mixed_unverified_action_and_long_term_condition_do_not_end_with_investigation(self):
        parts = stage_scenario(performed=True)
        note_fact(parts, "schedule")["text"] = "Take insulin: " + note_fact(parts, "schedule")["text"]
        self.assertNotEqual(annotate_stage(parts)["schedule"]["state"], "ended")
        parts = stage_scenario(performed=True)
        own = note_fact(parts, "ask")
        own["text"] += " Continue daily wound care."
        self.assertNotEqual(annotate_stage(parts)["ask"]["state"], "ended")
        parts = stage_scenario(performed=True)
        own = note_fact(parts, "ask")
        own["text"] = "If symptoms return, ask the ward nurse about the arrangement."
        self.assertNotEqual(annotate_stage(parts)["ask"]["state"], "ended")

    def test_extra_same_action_in_source_sentence_is_not_borrowed_or_closed(self):
        for extension in (", and the patient can ask the ward nurse about a different appointment",
                          " and ask the ward nurse about a different appointment"):
            with self.subTest(extension=extension):
                parts = stage_scenario(performed=True)
                fact = note_fact(parts, "ask")
                original = fact["text"]
                compound = original.removesuffix(".") + extension + "."
                parts[3][NOTE]["content"] = parts[3][NOTE]["content"].replace(original, compound)
                parts[3][NOTE]["links"][0]["ownQuote"] = parts[3][NOTE]["links"][0]["ownQuote"].replace(original, compound)
                fact.update(evidence_quotes=[compound], responsibility_text=original.split(", ", 1)[1])
                self.assertNotEqual(annotate_stage(parts)["ask"]["state"], "ended")
                self.assertNotIn("ask", parts[2]["a-ask"].get("temporal_instructions", {}))

    def test_real_authored_source_and_multi_fact_general_track_remain_complete_without_mutation(self):
        parts = scenario()
        before = deepcopy(parts)
        result = resolve(parts)
        self.assertIsNotNone(result)
        self.assertEqual(set(result["responsibility_fact_ids"]), {"schedule", "notify", "no-self", "ask"})
        text = result["responsibility_text"]
        self.assertIn("radiology scheduling team will arrange", text)
        self.assertIn("ward nurse will tell you", text)
        self.assertIn("You do not need to book", text)
        self.assertIn("you can ask the ward nurse directly", text)
        self.assertNotIn("date and time", text)
        self.assertEqual(result["source_keys"], [NOTE])
        for evidence in result["responsibility_evidence"]:
            self.assertIn(evidence["evidence_quote"], parts[3][evidence["source_key"]]["content"])
        self.assertEqual(parts, before)
        waiting = overview(parts)["waiting"]
        self.assertEqual(waiting["kind"], "booking")
        self.assertEqual(waiting["responsibility_text"], text)
        self.assertEqual(set(waiting["fact_ids"]), {"order", "consult-order", "schedule", "notify", "no-self", "ask"})

    def test_one_complete_fact_and_atomic_facts_explain_the_same_recorded_arrangement(self):
        one, split = resolve(scenario(split=False)), resolve(scenario())
        self.assertIsNotNone(one)
        self.assertIsNotNone(split)
        for fragment in ("radiology scheduling team will arrange", "ward nurse will tell you", "You do not need to book", "you can ask the ward nurse directly"):
            self.assertIn(fragment, one["responsibility_text"])
            self.assertIn(fragment, split["responsibility_text"])

    def test_source_sentences_support_passive_and_equivalent_ai_restatements_without_showing_unverified_prefixes(self):
        parts = scenario()
        note_fact(parts, "schedule")["text"] = "This foot magnetic resonance imaging appointment will be arranged by the hospital radiology scheduling team."
        note_fact(parts, "notify")["text"] = "You will be informed by the ward nurse when the appointment is available."
        note_fact(parts, "no-self")["text"] = "No self-booking is required for this foot MRI."
        note_fact(parts, "ask")["text"] = "Questions about the arrangement can be directed to the ward nurse while waiting in hospital."
        result = resolve(parts)
        self.assertIsNotNone(result)
        self.assertEqual(set(result["responsibility_fact_ids"]), {"schedule", "notify", "no-self", "ask"})
        self.assertIn("ward nurse will tell you", result["responsibility_text"])
        note_fact(parts, "schedule")["text"] = "Take insulin: " + note_fact(parts, "schedule")["text"]
        result = resolve(parts)
        self.assertNotIn("insulin", result["responsibility_text"])

    def test_precise_responsibility_clause_does_not_borrow_other_roles_from_shared_sentence(self):
        parts = scenario()
        schedule = note_fact(parts, "schedule")
        schedule["responsibility_text"] = schedule["text"].removesuffix(".")
        del parts[2]["a-notify"]
        result = resolve(parts)
        self.assertIn("radiology scheduling team", result["responsibility_text"])
        self.assertNotIn("will tell you", result["responsibility_text"])
        self.assertNotIn("notify", result["responsibility_fact_ids"])

    def test_shared_single_sentence_without_comma_supports_only_the_facts_own_action(self):
        parts = scenario()
        document = parts[3][NOTE]
        document["content"] = document["content"].replace(", and the ward nurse", " and the ward nurse")
        document["links"][0]["ownQuote"] = document["links"][0]["ownQuote"].replace(", and the ward nurse", " and the ward nurse")
        schedule = note_fact(parts, "schedule")
        schedule["evidence_quotes"] = [schedule["evidence_quotes"][0].replace(", and the ward nurse", " and the ward nurse")]
        schedule["text"] = "The foot MRI appointment will be arranged by the radiology team."
        del parts[2]["a-notify"]
        result = resolve(parts)
        self.assertIsNotNone(result)
        self.assertIn("scheduling team will arrange", result["responsibility_text"])
        self.assertNotIn("will tell you", result["responsibility_text"])

    def test_target_identity_revision_and_arrangement_are_all_required(self):
        for field, value in (("revisionId", "wrong"), ("targetSystemId", "other-system"),
                             ("targetSourcePatientId", "other-patient"), ("targetRecordId", "other-record"),
                             ("targetArrangementId", "other-order"), ("recordKey", "missing"),
                             ("targetText", "A sentence not in the source.")):
            with self.subTest(field=field):
                parts = scenario()
                parts[3][NOTE]["links"][0][field] = value
                self.assertIsNone(resolve(parts))
                self.assertEqual(overview(parts)["waiting"]["responsible_party"], "unknown")

    def test_empty_authoritative_links_and_changed_relation_cannot_use_old_fact_link_copy(self):
        for links in ([], [{"relation": "unrelated", "recordKey": ORDER}]):
            with self.subTest(links=links):
                parts = scenario()
                parts[3][NOTE]["links"] = links
                self.assertIsNone(resolve(parts))
                self.assertEqual(overview(parts)["waiting"]["responsible_party"], "unknown")

    def test_unknown_future_withdrawn_historical_and_mismatched_source_facts_are_not_current_assignments(self):
        for change in ("unknown", "future-authored", "future-clinical", "future-received", "retract", "wrong-own-version", "negated", "historical", "ended"):
            with self.subTest(change=change):
                parts = scenario()
                schedule = note_fact(parts, "schedule")
                if change == "unknown": schedule["status"] = "unknown"
                if change == "future-authored": schedule["authored_at"] = "2025-10-05T17:00:00+03:00"
                if change == "future-clinical": schedule["clinical_time"] = "2025-10-05T17:00:00+03:00"
                if change == "future-received": schedule["received_at"] = "2025-10-05T17:00:00+03:00"
                if change == "retract": parts[3][NOTE]["operation"] = "retract"
                if change == "wrong-own-version": schedule["source_revision"] = "another-version"
                if change == "negated": schedule["is_negated"] = True
                if change == "historical": schedule["is_historical"] = True
                if change == "ended": parts[2]["a-schedule"]["instruction_applicability"] = {"schedule": {"state": "ended"}}
                self.assertIsNone(resolve(parts))

    def test_explicit_episode_conflict_or_unrelated_same_card_context_cannot_bind_the_order(self):
        for change in ("note-episode", "fact-episode", "context-only", "unlinked-order", "wrong-order-quote", "multiple-episodes"):
            with self.subTest(change=change):
                parts = scenario()
                if change == "note-episode": parts[3][NOTE]["conditionEpisodeId"] = "another-episode"
                if change == "fact-episode": note_fact(parts, "schedule")["episode_id"] = "another-episode"
                if change == "context-only": parts[1]["facts"][1]["fact_type"] = "context"
                if change == "unlinked-order": parts[3][ORDER]["links"] = []
                if change == "wrong-order-quote": parts[1]["facts"][1]["evidence_quotes"] = ["No MRI application is documented."]
                if change == "multiple-episodes":
                    other = deepcopy(parts[1]["facts"][1]); other.update(fact_id="conflict-episode-order", episode_id="another-episode")
                    parts[1]["facts"].append(other)
                self.assertIsNone(resolve(parts))

    def test_broad_paragraph_quote_does_not_expand_a_short_fact_and_unextracted_sentences_are_not_added(self):
        parts = scenario()
        note_fact(parts, "schedule")["evidence_quotes"] = [parts[3][NOTE]["links"][0]["ownQuote"]]
        self.assertIsNone(resolve(parts))
        parts = scenario()
        del parts[2]["a-no-self"]
        del parts[2]["a-ask"]
        result = resolve(parts)
        self.assertNotIn("do not need", result["responsibility_text"])
        self.assertNotIn("can ask", result["responsibility_text"])

    def test_other_paragraphs_and_other_stages_do_not_join_scheduling(self):
        parts = scenario()
        extras = ("Ward staff will arrange wheelchair transfer for this foot MRI.",
                  "The nurse will remove the sensor before MRI.",
                  "The doctor will explain the MRI result.")
        for ordinal, text in enumerate(extras):
            parts[3][NOTE]["content"] += "\nOther care: " + text
            extra = deepcopy(note_fact(parts, "schedule"))
            extra.update(fact_id="extra-" + str(ordinal), text=text, evidence_quotes=[text])
            parts[2]["extra-" + str(ordinal)] = {"id": "extra-" + str(ordinal), "track_id": "general", "facts": [extra]}
        result = resolve(parts)
        self.assertEqual(set(result["responsibility_fact_ids"]), {"schedule", "notify", "no-self", "ask"})
        self.assertNotRegex(result["responsibility_text"], "wheelchair|sensor|result")

    def test_patient_booking_with_staff_notification_is_not_a_staff_booking_responsibility(self):
        parts = scenario(split=False)
        bad = "The patient will arrange this foot MRI appointment, and the ward nurse will tell the patient when the appointment is available."
        parts[3][NOTE]["content"] = bad
        parts[3][NOTE]["links"][0]["ownQuote"] = bad
        note_fact(parts, "all").update(text=bad, evidence_quotes=[bad])
        self.assertIsNone(resolve(parts))

    def test_conflicting_responsibility_sources_are_not_chosen_by_time_or_list_order(self):
        parts = scenario()
        other_key = "conflicting-note"
        old = parts[3][NOTE]
        changed = deepcopy(old)
        changed["key"] = other_key
        changed["source_identity"][-1] += "-other"
        changed["content"] = changed["content"].replace("hospital radiology scheduling team", "hospital appointment team")
        changed["links"][0]["ownQuote"] = changed["links"][0]["ownQuote"].replace("hospital radiology scheduling team", "hospital appointment team")
        parts[3][other_key] = changed
        other = deepcopy(note_fact(parts, "schedule"))
        other.update(fact_id="other-schedule", source_key=other_key, source_identity=changed["source_identity"],
                     text=other["text"].replace("hospital radiology scheduling team", "hospital appointment team"),
                     evidence_quotes=[other["evidence_quotes"][0].replace("hospital radiology scheduling team", "hospital appointment team")])
        parts[2]["other-schedule"] = {"id": "other-schedule", "track_id": "general", "facts": [other]}
        self.assertIsNone(resolve(parts))
        self.assertEqual(overview(parts)["waiting"]["responsible_party"], "unknown")

    def test_booking_completion_cancellation_and_result_waiting_do_not_reuse_old_scheduling(self):
        for status in ("booked", "completed", "performed", "cancelled"):
            with self.subTest(status=status):
                parts = scenario()
                parts[1]["status"] = status
                if status == "booked": parts[1]["planned_start"] = "2025-10-07T11:00:00+03:00"
                self.assertIsNone(resolve(parts))
        parts = scenario()
        parts[1]["status"] = "performed"
        for row in parts[1]["facts"]:
            row.update(fact_type="procedure", status="performed")
        waiting = overview(parts)["waiting"]
        self.assertEqual(waiting["kind"], "result")
        self.assertEqual(waiting["responsible_party"], "unknown")
        self.assertNotIn("radiology scheduling team", waiting["responsibility_text"])


if __name__ == "__main__":
    unittest.main()
