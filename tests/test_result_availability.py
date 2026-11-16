"""检查与报告按准确证据相连，不按页面分组或较晚时间猜测。"""
from copy import deepcopy
import unittest

from pathway_generator.result_availability import ResultAvailability, has_available_result
from pathway_generator.overview import build_overview
from pathway_generator.presentation import build_patient_summary


WHEN = "2026-03-05T07:30:00+02:00"
AS_OF = "2026-03-05T09:10:00+02:00"
QUOTE = "Results: HbA1c: 60 mmol/mol."
BOOKING = "Blood and spot-urine collection was booked for 5 March at 07:30."


def fact(key, source, kind, status, name, quote, **extra):
    return {"fact_id": key, "source_key": source, "source_identity": ["hospital", "patient-a", source],
            "source_revision": "original", "fact_type": kind, "activity_type": "test", "status": status,
            "activity_name": name, "text": quote, "evidence_quotes": [quote], "clinical_time": WHEN,
            "authored_at": WHEN, "received_at": WHEN, **extra}


def source(key, content, **extra):
    return {"key": key, "source_identity": ["hospital", "patient-a", key], "source_revision": "original",
            "content": content, "authored_at": WHEN, "clinical_time": WHEN, "operation": "upsert", **extra}


def activity(key, *facts, track="foot"):
    return {"id": key, "track_id": track, "title": facts[-1]["activity_name"], "activity_type": "test",
            "phase": "investigation", "status": facts[-1]["status"], "clinical_time": WHEN,
            "facts": list(facts), "source_keys": list(dict.fromkeys(f["source_key"] for f in facts))}


def example():
    booking = fact("booked", "booking", "appointment", "booked", "Blood and spot-urine collection", BOOKING,
                   scheduled_start=WHEN, scheduled_end=None)
    notice = fact("notice", "notice", "appointment", "completed", "Laboratory collection", BOOKING + "\n" + QUOTE,
                  explicit_id="annual-labs", scheduled_start=WHEN, scheduled_end=None)
    result = fact("result", "report", "result", "reported", "HbA1c", QUOTE)
    test = activity("test", booking, notice)
    reported = activity("reported", result, track="diabetes")
    report = {"report_id": "report-a", "track_id": "diabetes", "report_fact_ids": ["result"],
              "report_source_keys": ["report"], "activity_id": "reported", "activity_ids": ["reported"],
              "report_time": WHEN, "review_status": "not_recorded"}
    documents = {"booking": source("booking", BOOKING), "report": source("report", QUOTE),
                 "notice": source("notice", BOOKING + "\n" + QUOTE, status="fulfilled", arrangementId="annual-labs",
                    completionSourceId="report", completionQuote=QUOTE, completionEvidenceClinicalTime=WHEN,
                    links=[{"recordKey": "booking", "relation": "corroborates-same-arrangement"}])}
    return test, reported, report, documents


def available(test, reported, report, documents, **extra):
    return has_available_result(test, [report], [test, reported], documents, as_of=AS_OF, **extra)


def corrected_example():
    test, reported, report, documents = example()
    old, old_meta = deepcopy(reported["facts"][0]), deepcopy(documents["report"])
    reported["facts"][0].update(fact_id="current-result", source_key="corrected-report", source_revision="corrected",
                                 text="Results: HbA1c: 61 mmol/mol.", evidence_quotes=["Results: HbA1c: 61 mmol/mol."])
    documents["corrected-report"] = {**documents.pop("report"), "key": "corrected-report",
        "source_revision": "corrected", "predecessor_revision": "original", "operation": "correct",
        "content": "Results: HbA1c: 61 mmol/mol."}
    report.update(report_fact_ids=["current-result"], report_source_keys=["corrected-report"], source_kind="formal_report")
    history = [{"identity": old["source_identity"], "revision": "original", "source_keys": ["report"],
                "source_documents": {"report": old_meta}, "facts": [old]}]
    return test, reported, report, documents, history


def collection_requests():
    test, reported, report, documents = example()
    request = "Plan: HbA1c and urine albumin-to-creatinine ratio were requested for routine monitoring."
    booking = "The requested blood and spot-urine collection was booked for 5 March at 07:30."
    documents["booking"]["content"] = request + "\n" + booking
    documents["notice"]["content"] = booking + "\n" + QUOTE
    test["facts"][0].update(evidence_quotes=[booking], encounter_id="request-visit")
    test["facts"][1].update(evidence_quotes=[booking + "\n" + QUOTE])
    orders = [activity("hba1c-request", fact("hba1c-order", "booking", "order", "ordered", "HbA1c monitoring", request,
                                           encounter_id="request-visit")),
              activity("urine-request", fact("urine-order", "booking", "order", "ordered", "Urine albumin-to-creatinine ratio", request,
                                            encounter_id="request-visit"))]
    urine_quote = "Results: Urine albumin-to-creatinine ratio: 1.4 mg/mmol."
    urine = fact("urine-result", "report", "result", "final", "Urine albumin-to-creatinine ratio", urine_quote)
    reported["facts"].append(urine)
    documents["report"]["content"] += "\n" + urine_quote
    report["report_fact_ids"].append(urine["fact_id"])
    report["source_kind"] = "formal_report"
    return test, orders, reported, report, documents


def multi_step_report_chain():
    requested = fact("ordered", "request-note", "order", "ordered", "Foot magnetic resonance imaging", "Foot MRI was requested.")
    request_notice = fact("fulfilled-order", "request-current", "order", "completed", "Foot MRI", "The requested foot MRI was performed.",
                          explicit_id="mri-order", performed_start="2026-03-05T07:35:00+02:00")
    booked = fact("booked", "booking-note", "appointment", "booked", "Left-foot MRI", "Left-foot MRI was booked for 07:30.", scheduled_start=WHEN)
    completion = fact("fulfilled-booking", "booking-current", "appointment", "completed", "Left-foot MRI", "Left-foot MRI was booked for 07:30.",
                      explicit_id="mri-booking", scheduled_start=WHEN, performed_start="2026-03-05T07:35:00+02:00")
    performed = fact("performed", "scan-chart", "procedure", "performed", "Foot MRI", "The foot MRI ran from 07:35 to 08:00.",
                     performed_start="2026-03-05T07:35:00+02:00")
    result = fact("result", "report", "result", "final", "Left-foot MRI", "The MRI showed no drainable collection.",
                  authored_at="2026-03-05T08:20:00+02:00", clinical_time="2026-03-05T08:20:00+02:00")
    facts = [requested, request_notice, booked, completion, performed, result]
    activities = [activity(f["fact_id"] + "-card", f) for f in facts]
    documents = {f["source_key"]: source(f["source_key"], f["evidence_quotes"][0]) for f in facts}
    documents["report"].update(authored_at="2026-03-05T08:20:00+02:00")
    for current, previous, identifier in ((request_notice, "request-original", "mri-order"),
                                           (completion, "booking-original", "mri-booking")):
        documents[current["source_key"]].update(status="fulfilled", arrangementId=identifier,
            record_aliases=[{"key": previous, "source_revision": "original", "arrangementId": identifier,
                             "source_identity": current["source_identity"]}])
    documents["request-current"].update(kind="diagnostic_order", links=[{"recordKey": "request-note", "relation": "corroborates-same-arrangement"}])
    documents["booking-current"]["links"] = [{"recordKey": "booking-note", "relation": "corroborates-same-arrangement"},
                                              {"recordKey": "request-original", "relation": "fulfills-order"}]
    documents["scan-chart"]["links"] = [{"recordKey": "booking-original", "relation": "performance-of"}]
    documents["report"]["links"] = [{"recordKey": "booking-original", "relation": "report-of", "revisionId": "original"}]
    report = {"report_id": "mri-report", "report_fact_ids": [result["fact_id"]], "report_source_keys": ["report"],
              "activity_ids": [activities[-1]["id"]], "source_kind": "formal_report", "review_status": "not_recorded"}
    return activities, report, documents


class TestResultAvailabilityTests(unittest.TestCase):
    def test_report_not_arrived_or_future_statement_is_not_an_available_negative_result(self):
        for quote in ("The report is not yet available.", "The MRI report was still pending.",
                      "The test result will be issued tomorrow.", "Awaiting the final report."):
            with self.subTest(quote=quote):
                test, reported, report, documents = example()
                reported["facts"][0].update(evidence_quotes=[quote], text=quote, is_negated=True)
                documents["report"]["content"] = quote
                documents["notice"].update(content=BOOKING + "\n" + quote, completionQuote=quote)
                test["facts"][1]["evidence_quotes"] = [BOOKING + "\n" + quote]
                self.assertFalse(available(test, reported, report, documents))
                self.assertFalse(has_available_result(reported, [report], [test, reported], documents, as_of=AS_OF))
        for quote in ("Influenza A was not detected.", "The MRI report showed no residual drainable collection."):
            test, reported, report, documents = example()
            reported["facts"][0].update(evidence_quotes=[quote], text=quote, is_negated=True)
            documents["report"]["content"] = quote
            documents["notice"].update(content=BOOKING + "\n" + quote, completionQuote=quote)
            test["facts"][1]["evidence_quotes"] = [BOOKING + "\n" + quote]
            self.assertTrue(available(test, reported, report, documents))

    def test_ended_finite_care_monitoring_is_history_without_claiming_result_arrival(self):
        order = fact("monitor", "care-plan", "order", "ordered", "Blood pressure check after recovery",
                     "The nurse is to check blood pressure after recovery.", phase="treatment",
                     instruction_scope={"kind": "event", "stage": "after recovery"})
        care = activity("care-monitoring", order)
        care["phase"] = "treatment"
        care["instruction_applicability"] = {"monitor": {"state": "ended", "reason": "recorded_context_ended",
                                                        "source_keys": ["discharge"], "fact_ids": ["discharged"]}}
        view = {"as_of": AS_OF, "summary": {}, "next_actions": [], "tracks": [
            {"id": "foot", "status": "active", "current_stage": "recovery", "activities": [care]}]}
        summary = build_patient_summary(view)
        self.assertEqual(summary["sections"]["waiting"], [])
        self.assertEqual(order["status"], "ordered")
        self.assertFalse(has_available_result(care, [], [care]))
        self.assertEqual(care["facts"], [order])
        care["instruction_applicability"]["monitor"]["state"] = "unknown"
        summary = build_patient_summary(view)
        waiting = [*summary["sections"]["waiting"], summary.get("primary_next_action") or {}]
        self.assertTrue(any(row.get("activity_id") == care["id"] and row.get("bucket") == "waiting" for row in waiting))

    def test_exact_report_chain_crosses_fulfilled_versions_and_multiple_source_hops(self):
        activities, report, documents = multi_step_report_chain()
        before = deepcopy((activities, report, documents))
        resolver = ResultAvailability([report], activities, documents, as_of=AS_OF)
        for item in activities:
            self.assertTrue(resolver.has_result(item), item["id"])
        self.assertEqual((activities, report, documents), before)

    def test_prior_version_reference_does_not_cover_unperformed_reschedule_or_wrong_identity(self):
        changes = [lambda a, r, d: d["report"]["links"][0].update(revisionId="unknown"),
                   lambda a, r, d: d["booking-current"].update(status="booked"),
                   lambda a, r, d: a[3]["facts"][0].update(status="booked"),
                   lambda a, r, d: d["booking-current"]["record_aliases"][0].update(source_identity=["hospital", "patient-b", "booking-current"]),
                   lambda a, r, d: d["booking-current"]["record_aliases"][0].update(arrangementId="other-booking")]
        for index, change in enumerate(changes):
            with self.subTest(index=index):
                activities, report, documents = multi_step_report_chain()
                change(activities, report, documents)
                resolver = ResultAvailability([report], activities, documents, as_of=AS_OF)
                self.assertFalse(resolver.has_result(activities[3]))
                self.assertFalse(resolver.has_result(activities[0]))

    def test_exact_chain_does_not_swallow_another_independent_test_or_broken_hop(self):
        activities, report, documents = multi_step_report_chain()
        duplicate = fact("other-order", "other-request", "order", "ordered", "Foot MRI", "A separate foot MRI was requested.", explicit_id="independent")
        documents["other-request"] = source("other-request", duplicate["text"])
        independent = activity("other-request-card", duplicate)
        resolver = ResultAvailability([report], [*activities, independent], documents, as_of=AS_OF)
        self.assertFalse(resolver.has_result(independent))
        documents["request-current"]["links"][0]["recordKey"] = "other-source"
        resolver = ResultAvailability([report], activities, documents, as_of=AS_OF)
        self.assertFalse(resolver.has_result(activities[0]))
        self.assertTrue(resolver.has_result(activities[3]))
        self.assertEqual(report["review_status"], "not_recorded")

    def test_exact_collection_chain_covers_each_named_request_across_cards(self):
        test, orders, reported, report, documents = collection_requests()
        index = ResultAvailability([report], [test, *orders, reported], documents, as_of=AS_OF)
        self.assertTrue(index.has_result(test))
        for order in orders:
            self.assertTrue(index.has_result(order))
        self.assertEqual(report["review_status"], "not_recorded")

    def test_collection_chain_does_not_close_an_unreported_member(self):
        test, orders, reported, report, documents = collection_requests()
        reported["facts"].pop()
        index = ResultAvailability([report], [test, *orders, reported], documents, as_of=AS_OF)
        self.assertTrue(index.has_result(orders[0]))
        self.assertFalse(index.has_result(orders[1]))

    def test_collection_chain_requires_exact_origin_completion_and_single_request_group(self):
        def other_order(test, orders, reported, report, documents):
            quote = "Urine albumin-to-creatinine ratio was requested for a separate visit."
            orders[1]["facts"][0].update(evidence_quotes=[quote])
            documents["booking"]["content"] += "\n" + quote
        def second_collection(test, orders, reported, report, documents):
            duplicate = deepcopy(test["facts"][0])
            duplicate.update(fact_id="second-collection", scheduled_start="2026-03-05T08:00:00+02:00")
            test["facts"].append(duplicate)
        def duplicate_request(test, orders, reported, report, documents):
            duplicate = deepcopy(orders[0]["facts"][0])
            duplicate.update(fact_id="second-order", explicit_id="separate-order")
            orders.append(activity("separate", duplicate))
        changes = [other_order, second_collection, duplicate_request,
                   lambda t, o, a, r, d: d["notice"]["links"][0].update(revisionId="wrong"),
                   lambda t, o, a, r, d: d["notice"].update(completionSourceRevision="wrong"),
                   lambda t, o, a, r, d: o[0]["facts"][0].update(encounter_id="separate-visit"),
                   lambda t, o, a, r, d: o[0]["facts"][0].update(source_identity=["hospital", "patient-b", "booking"]),
                   lambda t, o, a, r, d: d["report"].update(operation="retract"),
                   lambda t, o, a, r, d: r.update(source_kind="clinical_recap")]
        for index, change in enumerate(changes):
            with self.subTest(index=index):
                args = collection_requests()
                change(*args)
                test, orders, reported, report, documents = args
                resolver = ResultAvailability([report], [test, *orders, reported], documents, as_of=AS_OF)
                self.assertFalse(resolver.has_result(orders[0]))

    def test_unspecified_kidney_function_uses_filtration_measure_only_on_exact_collection_chain(self):
        for request, result_name in (("Kidney function", "Estimated glomerular filtration rate"),
                                     ("Renal function", "Serum creatinine"),
                                     ("Kidney function", "eGFR")):
            with self.subTest(request=request, result=result_name):
                test, orders, reported, report, documents = collection_requests()
                quote = request + " was requested for routine monitoring."
                requested = fact("kidney-order", "booking", "order", "ordered", request, quote,
                                 encounter_id="request-visit")
                orders = [activity("kidney", requested)]
                documents["booking"]["content"] += "\n" + quote
                reported["facts"][0]["activity_name"] = result_name
                resolver = ResultAvailability([report], [test, *orders, reported], documents, as_of=AS_OF)
                self.assertTrue(resolver.has_result(orders[0]))
                documents["notice"]["links"] = []
                resolver = ResultAvailability([report], [test, *orders, reported], documents, as_of=AS_OF)
                self.assertFalse(resolver.has_result(orders[0]))

    def test_kidney_category_cannot_close_other_requested_members_or_independent_alias_orders(self):
        for request, result_name, duplicate in (("Kidney function", "Urine albumin-to-creatinine ratio", False),
                                                ("Kidney function and electrolytes", "Serum creatinine", False),
                                                ("Kidney function", "eGFR", True)):
            with self.subTest(request=request, result=result_name, duplicate=duplicate):
                test, orders, reported, report, documents = collection_requests()
                quote = request + " was requested for routine monitoring."
                requested = fact("kidney-order", "booking", "order", "ordered", request, quote,
                                 encounter_id="request-visit")
                orders = [activity("kidney", requested)]
                documents["booking"]["content"] += "\n" + quote
                reported["facts"][0]["activity_name"] = result_name
                if duplicate:
                    duplicate_fact = deepcopy(requested)
                    duplicate_fact.update(fact_id="renal-order", activity_name="Renal function", explicit_id="separate-order")
                    orders.append(activity("renal", duplicate_fact))
                resolver = ResultAvailability([report], [test, *orders, reported], documents, as_of=AS_OF)
                self.assertFalse(resolver.has_result(orders[0]))

    def test_accurate_completion_relation_crosses_display_group_without_claiming_explanation(self):
        test, reported, report, documents = example()
        before = deepcopy((test, reported, report, documents))
        self.assertTrue(available(test, reported, report, documents))
        self.assertEqual(report["review_status"], "not_recorded")
        self.assertEqual((test, reported, report, documents), before)

    def test_same_track_later_unrelated_report_cannot_end_waiting(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("xray", "xray", "procedure", "performed", "Left-foot X-ray", "The X-ray was performed.")]
        test["source_keys"] = ["xray"]
        documents["xray"] = source("xray", "The X-ray was performed.")
        report["track_id"] = reported["track_id"] = "foot"
        report["report_time"] = "2026-03-05T08:00:00+02:00"
        self.assertFalse(available(test, reported, report, documents))

    def test_wrong_version_identity_quote_future_or_withdrawn_result_cannot_close_waiting(self):
        changes = [lambda t, a, r, d: d["report"].update(source_revision="corrected"),
                   lambda t, a, r, d: a["facts"][0].update(source_identity=["hospital", "patient-b", "report"]),
                   lambda t, a, r, d: d["report"].update(content="Another report has arrived."),
                   lambda t, a, r, d: d["notice"].update(completionQuote="An invented completion quote."),
                   lambda t, a, r, d: d["report"].update(authored_at="2026-03-06T07:30:00+02:00"),
                   lambda t, a, r, d: a["facts"][0].update(clinical_time="2026-03-06T07:30:00+02:00"),
                   lambda t, a, r, d: d["report"].update(operation="retract"),
                   lambda t, a, r, d: d["notice"].update(completionSourceRevision="another-version"),
                   lambda t, a, r, d: d["notice"].update(completionEvidenceClinicalTime="2026-03-05T08:30:00+02:00")]
        for index, change in enumerate(changes):
            with self.subTest(index=index):
                args = example()
                change(*args)
                self.assertFalse(available(*args))

    def test_unpublished_report_without_current_summary_or_fact_is_not_available(self):
        test, reported, report, documents = example()
        self.assertFalse(has_available_result(test, [], [test, reported], documents, as_of=AS_OF))
        reported["facts"].clear()
        self.assertFalse(available(test, reported, report, documents))

    def test_explicit_target_patient_or_revision_conflict_is_rejected(self):
        for link in ({"revisionId": "wrong"}, {"targetSourcePatientId": "patient-b"}):
            args = example()
            args[3]["notice"]["links"].append({"recordKey": "report", **link})
            self.assertFalse(available(*args))

    def test_negative_finding_is_still_an_arrived_result(self):
        args = example()
        args[1]["facts"][0]["is_negated"] = True
        self.assertTrue(available(*args))

    def test_one_card_with_another_unreported_test_keeps_waiting(self):
        test, reported, report, documents = example()
        test["facts"].append(fact("xray", "xray", "procedure", "performed", "Chest X-ray", "A chest X-ray was performed."))
        documents["xray"] = source("xray", "A chest X-ray was performed.")
        self.assertFalse(available(test, reported, report, documents))

    def test_completion_of_one_test_in_multi_test_source_does_not_cover_another(self):
        test, reported, report, documents = example()
        other = fact("other", "notice", "procedure", "performed", "Chest X-ray", BOOKING + "\n" + QUOTE)
        test["facts"].append(other)
        self.assertFalse(available(test, reported, report, documents))

    def test_another_same_time_booking_cannot_borrow_same_arrangement_reference(self):
        test, reported, report, documents = example()
        test["facts"].append(fact("other", "booking", "appointment", "booked", "Chest X-ray", BOOKING,
                                  scheduled_start=WHEN, scheduled_end=None))
        self.assertFalse(available(test, reported, report, documents))

    def test_same_name_different_episode_is_not_a_result_relation(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("order", "order", "order", "ordered", "HbA1c", "HbA1c was ordered.",
                              episode_id="episode-two", explicit_id="order-a")]
        documents["order"] = source("order", "HbA1c was ordered.")
        reported["facts"][0].update(episode_id="episode-one", explicit_id="order-a")
        self.assertFalse(available(test, reported, report, documents))

    def test_exact_single_order_relation_is_available_without_same_track(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("order", "order", "order", "ordered", "HbA1c", "HbA1c was ordered.")]
        documents["order"] = source("order", "HbA1c was ordered.")
        documents["report"]["links"] = [{"recordKey": "order", "relation": "results-of"}]
        self.assertTrue(available(test, reported, report, documents))

    def test_report_in_mixed_card_does_not_cover_another_named_test(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("order", "order", "order", "ordered", "Chest X-ray", "Chest X-ray was ordered."),
                          reported["facts"][0]]
        documents["order"] = source("order", "Chest X-ray was ordered.")
        report["activity_ids"] = ["test"]
        self.assertFalse(available(test, reported, report, documents))

    def test_request_and_unrelated_recap_in_one_note_does_not_mean_requested_result_arrived(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("order", "report", "order", "ordered", "Foot MRI", QUOTE)]
        report["source_kind"] = "clinical_recap"
        self.assertFalse(available(test, reported, report, documents))

    def test_performed_panel_inside_its_formal_report_does_not_wait_for_its_own_results(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("panel", "report", "procedure", "final", "Respiratory-virus PCR panel", QUOTE)]
        report["source_kind"] = "formal_report"
        documents["report"]["documentType"] = "Final respiratory-virus PCR report"
        self.assertTrue(available(test, reported, report, documents))

    def test_same_recorded_scan_can_use_plain_name_and_modality_name_but_not_other_side(self):
        for name, expected in (("Foot magnetic resonance imaging", True), ("Foot MRI", True),
                               ("Right-foot MRI", False)):
            with self.subTest(name=name):
                test, reported, report, documents = example()
                test["facts"] = [fact("order", "order", "order", "ordered", name, "The scan was requested.")]
                documents["order"] = source("order", "The scan was requested.")
                reported["facts"][0]["activity_name"] = "Left-foot MRI"
                report["activity_ids"] = ["test"]
                self.assertEqual(available(test, reported, report, documents), expected)

    def test_same_specimen_encounter_and_complete_panel_match_without_display_group_or_local_patient_id(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("request", "request", "order", "ordered", "Alpha and Beta panel", "Alpha and Beta were requested.",
                              encounter_id="sample-1", episode_id="episode-1")]
        documents["request"] = source("request", "Alpha and Beta were requested.", encounterId="sample-1")
        reported["facts"] = [fact("alpha", "report", "result", "final", "Alpha", QUOTE,
                                   encounter_id="sample-1", episode_id="episode-1"),
                              fact("beta", "report", "result", "final", "Beta", QUOTE,
                                   encounter_id="sample-1", episode_id="episode-1")]
        report.update(source_kind="formal_report", report_fact_ids=["alpha", "beta"])
        for result in reported["facts"]:
            result["source_identity"] = ["laboratory", "lab-patient-a", "report"]
        documents["report"]["source_identity"] = ["laboratory", "lab-patient-a", "report"]
        self.assertTrue(available(test, reported, report, documents))
        reported["facts"].pop()
        self.assertFalse(available(test, reported, report, documents), "面板仍缺Beta结果时保留等待")

    def test_same_encounter_and_name_are_ambiguous_for_two_independent_orders(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("request", "request", "order", "ordered", "HbA1c", "HbA1c was requested.", encounter_id="enc-1")]
        documents["request"] = source("request", "HbA1c was requested.")
        reported["facts"][0]["encounter_id"] = "enc-1"
        report["source_kind"] = "formal_report"
        other = activity("other", fact("second", "second", "order", "ordered", "HbA1c", "HbA1c was requested again.", encounter_id="enc-1"))
        documents["second"] = source("second", "HbA1c was requested again.")
        self.assertFalse(has_available_result(test, [report], [test, other, reported], documents, as_of=AS_OF))

    def test_same_named_bookings_on_different_days_inside_one_card_are_not_one_test(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("first", "first", "appointment", "completed", "HbA1c", QUOTE, scheduled_start=WHEN),
                          fact("second", "second", "appointment", "completed", "HbA1c", QUOTE,
                               scheduled_start="2026-03-04T07:30:00+02:00")]
        for key in ("first", "second"):
            documents[key] = source(key, QUOTE)
        report["activity_ids"] = ["test"]
        self.assertFalse(available(test, reported, report, documents))

    def test_two_explicit_orders_with_same_name_and_no_time_are_not_closed_by_one_report(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("one", "one", "order", "ordered", "HbA1c", QUOTE, explicit_id="order-one"),
                          fact("two", "two", "order", "ordered", "HbA1c", QUOTE, explicit_id="order-two")]
        documents.update(one=source("one", QUOTE), two=source("two", QUOTE))
        report["activity_ids"] = ["test"]
        self.assertFalse(available(test, reported, report, documents))

    def test_precise_fulfilment_crosses_cards_and_does_not_require_equal_display_titles(self):
        test, reported, report, documents = example()
        original = fact("request", "request", "order", "ordered", "Annual laboratory collection", QUOTE)
        documents["request"] = source("request", QUOTE)
        old = activity("old-card", original)
        test["facts"] = [test["facts"][1]]
        documents["notice"]["links"].append({"recordKey": "request", "relation": "fulfills-order"})
        index = ResultAvailability([report], [old, test, reported], documents, as_of=AS_OF)
        self.assertTrue(index.has_result(old))
        self.assertTrue(index.has_result(test))

    def test_source_level_fulfilment_does_not_close_two_same_named_distinct_orders(self):
        test, reported, report, documents = example()
        old = activity("old-card",
            fact("one", "request", "order", "ordered", "HbA1c", QUOTE, explicit_id="order-one"),
            fact("two", "request", "order", "ordered", "HbA1c", QUOTE, explicit_id="order-two"))
        documents["request"] = source("request", QUOTE)
        test["facts"] = [test["facts"][1]]
        documents["notice"]["links"].append({"recordKey": "request", "relation": "fulfills-order"})
        index = ResultAvailability([report], [old, test, reported], documents, as_of=AS_OF)
        self.assertTrue(index.has_result(test))
        self.assertFalse(index.has_result(old))

    def test_wrong_target_revision_cannot_fall_back_to_matching_card_name(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("order", "order", "order", "ordered", "HbA1c", QUOTE)]
        documents["order"] = source("order", QUOTE)
        report["activity_ids"] = ["test"]
        documents["report"]["links"] = [{"recordKey": "order", "relation": "results-of", "revisionId": "wrong"}]
        self.assertFalse(available(test, reported, report, documents))

    def test_exact_link_to_one_named_panel_result_does_not_claim_whole_panel_arrived(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("request", "request", "order", "ordered", "Alpha and Beta panel", "Alpha and Beta were ordered.")]
        documents["request"] = source("request", "Alpha and Beta were ordered.")
        reported["facts"][0]["activity_name"] = "Alpha"
        report["source_kind"] = "formal_report"
        documents["report"]["links"] = [{"recordKey": "request", "relation": "results-of"}]
        self.assertFalse(available(test, reported, report, documents))
        pending = ResultAvailability([report], [test, reported], documents, as_of=AS_OF).pending_activity(test)
        self.assertTrue(pending["partial_results_available"])
        view = {"as_of": AS_OF, "summary": {}, "source_documents": documents, "next_actions": [], "tracks": [
            {"id": "foot", "status": "active", "current_stage": "investigation", "activities": [test, reported]}]}
        summary = build_patient_summary(view)
        self.assertIn("Some results", summary["overview"]["waiting"]["text"])
        self.assertIn("remaining results", summary["overview"]["waiting"]["text"])

    def test_mixed_card_waits_for_the_unreported_test_without_borrowing_result_title(self):
        test, reported, report, documents = example()
        request = fact("request", "request", "order", "ordered", "Chest X-ray", "Chest X-ray was ordered.")
        result = reported["facts"][0]
        result["status"] = "final"
        mixed = activity("mixed", request, result)
        mixed["status"] = "ordered"
        documents["request"] = source("request", request["text"])
        documents["report"]["documentType"] = "Final laboratory report"
        view = {"as_of": AS_OF, "summary": {}, "source_documents": documents, "next_actions": [], "tracks": [
            {"id": "foot", "status": "active", "current_stage": "investigation", "activities": [mixed]}]}
        summary = build_patient_summary(view)
        waiting = summary["overview"]["waiting"]
        self.assertIn("Chest X-ray has been requested", waiting["text"])
        self.assertNotIn("HbA1c", waiting["text"])
        self.assertEqual(waiting["fact_ids"], ["request"])
        pending = [*summary["sections"]["waiting"], summary.get("primary_next_action") or {}]
        self.assertTrue(any(row.get("activity_id") == "mixed" and row.get("bucket") == "waiting" for row in pending))

    def test_current_corrected_report_keeps_arrival_separate_from_explanation(self):
        test, reported, report, documents, history = corrected_example()
        self.assertTrue(available(test, reported, report, documents, report_history=history))
        self.assertEqual(report["review_status"], "not_recorded")
        # 旧报告不能替没有结果事实的当前版本撑起“已收到”。
        reported["facts"] = []
        self.assertFalse(available(test, reported, report, documents, report_history=history))

    def test_corrected_report_retains_encounter_identity_without_copying_old_finding(self):
        test, reported, report, documents, history = corrected_example()
        requested = fact("request", "request", "order", "ordered", "HbA1c", "HbA1c was ordered.", encounter_id="visit")
        test["facts"] = [requested]
        documents["request"] = source("request", requested["text"], encounterId="visit")
        history[0]["facts"][0]["encounter_id"] = "visit"
        history[0]["source_documents"]["report"]["encounterId"] = "visit"
        self.assertTrue(available(test, reported, report, documents, report_history=history))
        self.assertEqual(reported["facts"][0]["text"], "Results: HbA1c: 61 mmol/mol.")
        self.assertNotIn("encounter_id", reported["facts"][0])
        self.assertEqual(report["review_status"], "not_recorded")

    def test_corrected_report_does_not_inherit_identity_without_exact_current_and_previous_evidence(self):
        mutations = {
            "missing predecessor": lambda t, a, r, d, h: d["corrected-report"].pop("predecessor_revision"),
            "wrong predecessor": lambda t, a, r, d, h: d["corrected-report"].update(predecessor_revision="different"),
            "wrong old revision": lambda t, a, r, d, h: h[0].update(revision="different"),
            "wrong old patient": lambda t, a, r, d, h: h[0].update(identity=["hospital", "other-patient", "report"]),
            "missing original quote": lambda t, a, r, d, h: h[0]["source_documents"]["report"].update(content="unrelated"),
            "different current project": lambda t, a, r, d, h: a["facts"][0].update(activity_name="Chest X-ray"),
            "new encounter conflict": lambda t, a, r, d, h: d["corrected-report"].update(encounterId="other-visit"),
            "current non-report": lambda t, a, r, d, h: r.update(source_kind="clinical_recap"),
        }
        for name, change in mutations.items():
            with self.subTest(name=name):
                values = corrected_example()
                if name == "new encounter conflict":
                    values[-1][0]["source_documents"]["report"]["encounterId"] = "original-visit"
                change(*values)
                self.assertFalse(available(*values[:4], report_history=values[-1]))

    def test_corrected_report_rejects_a_fork_or_out_of_order_ancestor(self):
        for conflict in ("fork", "future", "cycle"):
            with self.subTest(conflict=conflict):
                test, reported, report, documents, history = corrected_example()
                if conflict == "fork":
                    fork = deepcopy(history[0])
                    fork.update(revision="fork")
                    fork["source_documents"]["report"].update(source_revision="fork", predecessor_revision="original")
                    history.append(fork)
                elif conflict == "future":
                    history[0]["source_documents"]["report"]["authored_at"] = "2026-03-06T07:30:00+02:00"
                else:
                    history[0]["source_documents"]["report"]["predecessor_revision"] = "corrected"
                self.assertFalse(available(test, reported, report, documents, report_history=history))

    def test_corrected_report_cannot_reuse_a_removed_panel_member(self):
        test, reported, report, documents, history = corrected_example()
        old = history[0]["facts"][0]
        old.update(activity_name="Alpha")
        reported["facts"][0].update(activity_name="Alpha")
        beta = {**deepcopy(old), "fact_id": "old-beta", "activity_name": "Beta"}
        history[0]["facts"].append(beta)
        request = fact("request", "request", "order", "ordered", "Alpha and Beta panel", "Alpha and Beta were ordered.", encounter_id="visit")
        test["facts"] = [request]
        documents["request"] = source("request", request["text"], encounterId="visit")
        history[0]["source_documents"]["report"]["encounterId"] = "visit"
        self.assertFalse(available(test, reported, report, documents, report_history=history))

    def test_same_card_cannot_make_two_same_named_requests_one_test(self):
        first = fact("order-one", "order-one", "order", "ordered", "HbA1c", "HbA1c was ordered.", encounter_id="visit")
        second = fact("order-two", "order-two", "order", "ordered", "HbA1c", "HbA1c was ordered again.",
                      encounter_id="visit", clinical_time="2026-03-05T08:00:00+02:00")
        result = fact("result", "report", "result", "final", "HbA1c", "HbA1c: 60 mmol/mol.",
                      encounter_id="visit", authored_at="2026-03-05T08:30:00+02:00")
        test, reported = activity("merged", first, second), activity("reported", result)
        documents = {f["source_key"]: source(f["source_key"], f["text"], encounterId="visit")
                     for f in (first, second, result)}
        documents["report"]["authored_at"] = result["authored_at"]
        report = {"report_id": "lab", "report_fact_ids": ["result"], "report_source_keys": ["report"],
                  "activity_ids": ["reported"], "source_kind": "formal_report"}
        index = ResultAvailability([report], [test, reported], documents, as_of=AS_OF)
        self.assertFalse(index.has_result(test))
        self.assertEqual({f["fact_id"] for f in index.pending_tests(test)}, {"order-one", "order-two"})
        # 准确报告→申请链接只证明第一份，不能因第二份同名且同卡而一起关闭。
        documents["report"]["links"] = [{"relation": "results-of", "recordKey": "order-one", "revisionId": "original"}]
        index = ResultAvailability([report], [test, reported], documents, as_of=AS_OF)
        self.assertEqual([f["fact_id"] for f in index.pending_tests(test)], ["order-two"])
        # 两份有准确同一订单身份的记录可以属于同一个请求，不靠时间相近猜测。
        documents["report"].pop("links")
        first["explicit_id"] = second["explicit_id"] = "same-verified-order"
        index = ResultAvailability([report], [test, reported], documents, as_of=AS_OF)
        self.assertTrue(index.has_result(test))

    def test_overview_removes_cross_group_false_wait_but_keeps_next_arrangement(self):
        test, reported, report, documents = example()
        next_visit = {"activity_id": "next", "track_id": "diabetes", "activity_type": "contact",
                      "status": "booked", "bucket": "scheduled", "scheduled_start": "2026-09",
                      "patient_title": "Diabetes nurse review", "patient_text": "The exact date has not been recorded."}
        view = {"as_of": AS_OF, "source_documents": documents, "tracks": [
            {"id": "foot", "status": "active", "current_stage": "investigation", "activities": [test]},
            {"id": "diabetes", "status": "active", "current_stage": "ongoing", "activities": [reported]}]}
        summary = {"results": [report], "next_arrangement": next_visit}
        before = deepcopy((view, summary))
        result = build_overview(view, summary)
        self.assertIsNone(result["waiting"])
        self.assertEqual(result["next_arrangement"]["scheduled_start"], "2026-09")
        self.assertEqual((view, summary), before)

    def test_shared_index_keeps_mixed_card_wait_when_its_report_is_unrelated(self):
        test, reported, report, documents = example()
        test["facts"] = [fact("xray", "xray", "procedure", "performed", "Chest X-ray", "A chest X-ray was performed."),
                          reported["facts"][0]]
        documents["xray"] = source("xray", "A chest X-ray was performed.")
        report["activity_ids"] = ["test"]
        index = ResultAvailability([report], [test], documents, as_of=AS_OF)
        self.assertFalse(index.has_result(test))


if __name__ == "__main__":
    unittest.main()
