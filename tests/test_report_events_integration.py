"""按来源证据验收报告关系，不连接模型、活动数据库或演示服务。

只选择真实合成来源中的相关事实作为技术输入；不是完整病例验收。
事件由固定原文证据构造，模型能否正确补充事件需要另外检查。
"""
from copy import deepcopy
import asyncio
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from pathway_generator.cases import load_cases
from pathway_generator.config import Settings
from pathway_generator.extraction import Extractor, canonical
from pathway_generator.knowledge_publication import KnowledgeSnapshotStore
from pathway_generator.models import Extraction, Fact, IngestRequest, ReportEvent
from pathway_generator.projection import source_document_metadata
from pathway_generator.report_association import associate_reports, unresolved_report_events
from pathway_generator.report_event_extraction import ReportEventEnricher
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


NL = "\n"


def source_line(source, contains):
    """直接取维护中的来源原句，避免测试另写一个更方便的病例。"""
    matches = [line for line in source.sourcePayload["content"].splitlines() if contains in line]
    if len(matches) != 1:
        raise AssertionError(f"来源原句不唯一或不存在：{source.key}: {contains}")
    return matches[0]


def event(action, object_text, quote, *, role=None, recipient="unspecified", names=(), status="completed", **extra):
    return dict(action=action, status=status, performer_role=role,
                recipient=recipient, object_text=object_text, result_names=list(names),
                evidence_quote=quote, **extra)


def fact(source, name, contains, *, kind="result", activity="test", status="reported", events=()):
    quote = source_line(source, contains)
    return Fact(fact_type=kind, activity_type=activity, activity_name=name,
                care_track="respiratory" if "flu-" in source.key else "foot",
                phase="investigation", status=status, text=quote,
                evidence_quotes=[quote], report_events=list(events))


class SourceFacts:
    """只引用 sourceRecords；不读取病例的预写路径或预期结果。"""

    def __init__(self):
        self.cases = load_cases()
        self.sources = {}
        self.extractions = {}

    def add(self, case, key, rows):
        source = self.cases[case].records[key].model_copy(deep=True)
        self.sources[key] = source
        self.extractions[key] = Extraction(document_kind=source.sourcePayload.get("documentType", "Care note"),
                                            title=key, facts=list(rows(source)))
        return source

    def result_review(self):
        # 医生查看检测结果、但没有记录告知患者：流感检测报告和医生看结果的记录。
        report = self.add("influenza", "doc-flu-004-pcr-report", lambda s: [
            fact(s, "Influenza A RNA PCR", "Influenza A RNA:", status="final"),
            fact(s, "Influenza B RNA PCR", "Influenza B RNA:", status="final"),
        ])
        note = self.add("influenza", "doc-flu-005-physician-result-note", lambda s: [
            fact(s, "Results reviewed", "Result review:", kind="procedure", activity="care", status="performed", events=[
                event("review", "The laboratory PCR", source_line(s, "Result review:"),
                      role="the physician", names=["influenza A", "influenza B"])]),
        ])
        return report, note

    def imaging(self):
        radiograph = self.add("type1-diabetes", "doc-t1d-008-foot-radiograph", lambda s: [
            fact(s, "Left-foot radiograph", "early osteomyelitis cannot be excluded", status="final"),
        ])
        # 精简后的病例不再收录超声报告；外科会诊仍引用了它。这里用 X 光报告的测试副本装入原超声报告的两句，
        # 只检验“同一份记录分别引用两份报告”，维护中的病例不改。
        base = self.cases["type1-diabetes"].records["doc-t1d-008-foot-radiograph"]
        self.cases["type1-diabetes"].records["test-ultrasound-report"] = base.model_copy(deep=True, update={
            "key": "test-ultrasound-report",
            "identity": base.identity.model_copy(update={"recordId": "TEST-ULTRASOUND-001"}),
            "sourcePayload": {**base.sourcePayload, "documentType": "Soft-tissue ultrasound report", "content": NL.join([
                "Document: Soft-tissue ultrasound report.",
                "Findings: Ultrasound showed a 2.1-centimetre fluid collection in the plantar subcutaneous tissue contiguous with the ulcer and superficial to the plantar fascia.",
                "Impression: No foreign body was identified on ultrasound."])}})
        ultrasound = self.add("type1-diabetes", "test-ultrasound-report", lambda s: [
            fact(s, "Foot soft-tissue ultrasound", "2.1-centimetre fluid collection", status="final"),
            fact(s, "Foot soft-tissue ultrasound", "No foreign body", status="final"),
        ])
        note = self.add("type1-diabetes", "doc-t1d-011-surgical-consult", lambda s: [
            fact(s, "Admission following ultrasound", "because the ultrasound showed", kind="care_transition",
                 activity="care", status="completed", events=[
                     event("reference", "the ultrasound", source_line(s, "because the ultrasound showed"),
                           names=["ultrasound"])]),
            fact(s, "MRI request following radiograph", "radiograph could not exclude", kind="order",
                 status="ordered", events=[
                     event("reference", "the radiograph", source_line(s, "radiograph could not exclude"),
                           names=["radiograph"])]),
        ])
        return radiograph, ultrasound, note

    def mri(self):
        report = self.add("type1-diabetes", "doc-t1d-014-mri-report", lambda s: [
            fact(s, "Left-foot MRI", "without marrow signal", status="final"),
            fact(s, "Left-foot MRI", "No residual drainable collection", status="final"),
        ])
        note = self.add("type1-diabetes", "doc-t1d-017-discharge-summary", lambda s: [
            fact(s, "MRI assessment for osteomyelitis", "The MRI report did not show", events=[
                event("reference", "The MRI report", source_line(s, "The MRI report did not show"),
                      names=["MRI"])]),
        ])
        return report, note

    def later_visit(self):
        # 之后的伤口复诊没有提到培养报告：复诊本身不能证明报告已向患者解释。
        report = self.add("type1-diabetes", "doc-t1d-015-tissue-culture", lambda s: [
            fact(s, "Deep tissue culture", "culture grew"),
            fact(s, "Flucloxacillin susceptibility testing", "susceptible to flucloxacillin"),
        ])
        note = self.add("type1-diabetes", "doc-t1d-021-wound-healed", lambda s: [
            fact(s, "Wound assessment", "fully epithelialized", kind="outcome", activity="care", status="completed"),
            fact(s, "Wound episode outcome", "documented the acute foot-wound episode as resolved", kind="outcome",
                 activity="care", status="completed"),
        ])
        return report, note

    def flu(self, *, follow_up=False, include_patient_message=False):
        report = self.add("influenza", "doc-flu-004-pcr-report", lambda s: [
            fact(s, "Influenza A RNA PCR", "Influenza A RNA:", status="final"),
            fact(s, "Influenza B RNA PCR", "Influenza B RNA:", status="final"),
            fact(s, "SARS-CoV-2 RNA PCR", "SARS-CoV-2 RNA:", status="final"),
        ])
        note = self.add("influenza", "doc-flu-005-physician-result-note", lambda s: [
            fact(s, "Results reviewed", "Result review:", kind="procedure", activity="care", status="performed", events=[
                event("review", "The laboratory PCR", source_line(s, "Result review:"),
                      names=["influenza A", "influenza B", "SARS-CoV-2"])]),
            fact(s, "Secure message authorization", "Communication record:", kind="care_transition",
                 activity="care", status="unknown"),
        ])
        if include_patient_message:
            self.add("influenza", "doc-flu-006-patient-message", lambda s: [
                # 维护中的病例已换成真实的安全消息原文：医生审核结果后批准发给患者的这条消息。
                fact(s, "Secure result message", "approved this message to you", kind="communication",
                     activity="communication", status="completed", events=[
                         event("contact", "secure message", source_line(s, "approved this message to you"),
                               role="the nurse", recipient="patient",
                               names=["influenza A", "influenza B", "SARS-CoV-2"],
                               report_reference="doc-flu-004-pcr-report", report_revision="original")]),
            ])
        if follow_up:
            self.add("influenza", "doc-flu-007-follow-up", lambda s: [
                fact(s, "Nurse result and care discussion", "The nurse reviewed the result", kind="communication",
                     activity="communication", status="completed", events=[
                         event("discussion", "the result", source_line(s, "The nurse reviewed the result"),
                               role="The nurse", recipient="patient")]),
            ])
        return report, note

    def planned_flu_result_message(self):
        return self.add("influenza", "doc-flu-002-physician-assessment", lambda s: [
            fact(s, "Planned result review and message", "Plan:", kind="work_plan", activity="care",
                 status="planned", events=[
                     event("review", "the report", source_line(s, "Plan:"), role="the physician",
                           status="planned"),
                     event("contact", "secure message about the result", source_line(s, "Plan:"),
                           role="the physician", status="planned"),
                 ]),
        ])

    def clarified_flu_follow_up(self):
        """只取后续正式补充版本，不把原版本的泛称讨论叠加成第二次通话。"""
        self.sources.pop("doc-flu-007-follow-up", None)
        self.extractions.pop("doc-flu-007-follow-up", None)
        return self.add("influenza", "flu-follow-up-report-clarification", lambda s: [
            fact(s, "Nurse respiratory-virus report discussion", "The nurse discussed the 4 February",
                 kind="communication", activity="communication", status="completed", events=[
                     event("discussion", "final respiratory-virus PCR report",
                           source_line(s, "The nurse discussed the 4 February"), role="The nurse",
                           recipient="patient", names=["influenza A RNA", "influenza B RNA", "SARS-CoV-2 RNA"],
                           report_reference="doc-flu-004-pcr-report", report_revision="original",
                           test_date="2026-02-04")]),
        ])

    def split_flu_follow_up(self, *, communication=True):
        """复现实际模型的3条结果＋1条沟通形态，所有事实都取同一真实来源。"""
        source = self.clarified_flu_follow_up()
        quote = source_line(source, "The nurse discussed the 4 February").split(" The nurse reviewed the prior plan", 1)[0]
        rows = []
        for name, finding in (("SARS-CoV-2 RNA", "not detected"),
                              ("influenza A RNA", "detected"), ("influenza B RNA", "not detected")):
            rows.append(Fact(fact_type="result", activity_type="test", activity_name=name + " PCR result",
                care_track="respiratory", care_track_title="Influenza recovery", episode_id="episode-syn-flu-001",
                phase="investigation", status="final", occurred_at="2026-02-04", is_negated=finding == "not detected",
                text=f"The final respiratory-virus PCR report dated 4 February 2026 records {name} {finding}.",
                evidence_quotes=[quote], report_events_verified=True, report_events=[
                    event("discussion", name, quote, role="nurse", recipient="patient", names=[name],
                          report_reference="doc-flu-004-pcr-report", report_revision="original")]))
        if communication:
            rows.append(Fact(fact_type="communication", activity_type="communication",
                activity_name="Respiratory-virus results discussed", care_track="respiratory", phase="recovery",
                status="completed", occurred_at="2026-02-10", text=quote, evidence_quotes=[quote], report_events_verified=True,
                report_events=[event("discussion", "final respiratory-virus PCR report", quote, role="nurse",
                    recipient="patient", names=["influenza A RNA", "influenza B RNA", "SARS-CoV-2 RNA"],
                    report_reference="doc-flu-004-pcr-report", report_revision="original", occurred_at="2026-02-10")]))
        self.extractions[source.key].facts = rows
        return source

    def associated(self):
        """按原始事实身份构造关系输入，不经过任何患者页面文案。"""
        activities = []
        for key, extraction in self.extractions.items():
            source = self.sources[key]
            for index, model in enumerate(extraction.facts):
                row = model.model_dump(mode="json")
                row.update(fact_id=f"evidence-{key}-{index}", source_key=key,
                           source_identity=source.identity.token(), source_revision=source.revisionId,
                           authored_at=source.authoredAt, clinical_time=source.clinicalTime,
                           episode_id=source.sourcePayload.get("conditionEpisodeId"), author_role=source.authorRole)
                activities.append(dict(id=f"activity-{key}-{index}", title=model.activity_name,
                                       activity_type=model.activity_type, clinical_time=source.clinicalTime,
                                       source_keys=[key], facts=[row]))
        meta = source_document_metadata(list(self.sources.values()), set(self.sources))
        return associate_reports(activities, meta), unresolved_report_events(activities, meta)


def report_for(reports, key):
    matches = [report for report in reports if key in report["source_keys"]]
    if len(matches) != 1:
        raise AssertionError(f"应能唯一找到报告：{key}")
    return matches[0]


class RealSourceReportEventTests(unittest.TestCase):
    def setUp(self):
        self.inputs = SourceFacts()

    def test_result_review_is_retained_without_relabelling_the_clinical_fact(self):
        report, note = self.inputs.result_review()
        reports, _ = self.inputs.associated()
        row = report_for(reports, report.key)
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertIn(note.key, row["clinical_review"]["source_keys"])
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(row["result_contact"]["state"], "not_recorded")
        clinical = self.inputs.extractions[note.key].facts[0]
        self.assertEqual((clinical.fact_type, clinical.activity_type), ("procedure", "care"))

    def test_one_surgical_note_can_reference_xray_and_ultrasound_independently(self):
        xray, ultrasound, note = self.inputs.imaging()
        reports, _ = self.inputs.associated()
        evidence_sets = []
        for source in (xray, ultrasound):
            with self.subTest(report=source.key):
                row = report_for(reports, source.key)
                references = row["references"]
                self.assertTrue(references)
                self.assertTrue(any(note.key in entry["source_keys"] for entry in references))
                evidence_sets.append({fid for entry in references for fid in entry["fact_ids"]})
                self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
                self.assertEqual(row["clinical_review"]["state"], "not_recorded")
        self.assertTrue(evidence_sets[0].isdisjoint(evidence_sets[1]))

    def test_mri_in_discharge_summary_is_a_reference_not_a_patient_explanation(self):
        report, note = self.inputs.mri()
        reports, _ = self.inputs.associated()
        row = report_for(reports, report.key)
        self.assertTrue(any(note.key in entry["source_keys"] for entry in row["references"]))
        for field in ("clinical_review", "patient_discussion", "result_contact"):
            self.assertEqual(row[field]["state"], "not_recorded")

    def test_later_visit_does_not_prove_that_an_earlier_report_was_explained(self):
        report, _ = self.inputs.later_visit()
        reports, _ = self.inputs.associated()
        row = report_for(reports, report.key)
        for field in ("clinical_review", "patient_discussion", "result_contact"):
            self.assertEqual(row[field]["state"], "not_recorded")
        self.assertFalse(row["references"])

    def test_flu_result_review_and_secure_message_do_not_invent_patient_discussion(self):
        report, _ = self.inputs.flu()
        reports, _ = self.inputs.associated()
        row = report_for(reports, report.key)
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["result_contact"]["state"], "not_recorded")
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertIn("doc-flu-005-physician-result-note", row["clinical_review"]["source_keys"])
        self.assertEqual(row["result_contacts"], [])
        self.assertIn("reviewed this test result.", row["review_summary_text"])
        self.assertNotIn("results call", row["review_summary_text"])
        self.assertIn("Your records do not show that this result was discussed with you. If you have questions, ask your care team.", row["review_summary_text"])

    def test_generic_final_report_review_uses_matching_results_in_the_same_source(self):
        report, note = self.inputs.flu()
        quote = source_line(note, "Communication record:")
        review = ReportEvent.model_validate(event("review", "the final report", quote, role="physician"))
        note_facts = self.inputs.extractions[note.key].facts
        note_facts[0].report_events = [review]
        note_facts.append(fact(note, "Influenza A PCR results recap", "Result review:", status="reported"))

        reports, _ = self.inputs.associated()

        row = report_for(reports, report.key)
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["clinical_review"]["association_basis"], "same_source_report_results")
        self.assertEqual(row["clinical_review"]["subject_fact_ids"], [
            f["fact_id"] for _, f in row["rows"] if f.get("fact_id")])

    def test_generic_report_review_without_same_source_result_stays_unresolved(self):
        report, note = self.inputs.flu()
        quote = "The physician reviewed the final report."
        review = ReportEvent.model_validate(event("review", "the final report", quote, role="physician"))
        self.inputs.extractions[note.key].facts[0].report_events = [review]

        reports, unresolved = self.inputs.associated()

        row = report_for(reports, report.key)
        self.assertEqual(row["clinical_review"]["state"], "not_recorded")
        self.assertTrue(any(item["action"] == "review" for item in unresolved))

    def test_flu_secure_message_is_a_completed_contact_but_not_proof_of_reading_or_reply(self):
        report, _ = self.inputs.flu(include_patient_message=True)
        self.inputs.planned_flu_result_message()
        reports, _ = self.inputs.associated()
        row = report_for(reports, report.key)
        self.assertEqual(row["clinical_review"]["state"], "recorded")
        self.assertEqual(row["result_contact"]["state"], "recorded")
        self.assertEqual(row["result_contact"]["contact_mode"], "message")
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertIn("A message about these results was sent to you.", row["review_summary_text"])
        self.assertNotIn("plans to send", row["review_summary_text"])
        self.assertNotIn("Your records do not show", row["review_summary_text"])

    def test_planned_secure_result_message_is_linked_to_the_only_report_in_its_episode(self):
        report, note = self.inputs.flu()
        self.inputs.sources.pop(note.key)
        self.inputs.extractions.pop(note.key)
        self.inputs.planned_flu_result_message()

        reports, unresolved = self.inputs.associated()

        row = report_for(reports, report.key)
        self.assertEqual(row["clinical_review"]["state"], "not_recorded")
        self.assertEqual(row["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(row["result_contact"]["state"], "scheduled")
        self.assertEqual(row["result_contact"]["association_basis"], "unique_report_in_same_episode")
        self.assertEqual(row["review_status"], "awaiting_contact")
        self.assertIn("plans to send a secure message", row["result_contact"]["patient_text"])
        self.assertNotIn("plans to send a secure message", row["review_summary_text"])
        self.assertNotIn("Whether this result was discussed", row["review_summary_text"])
        planned_review = next(event for event in row["report_events"] if event["action"] == "review")
        self.assertEqual(planned_review["status"], "planned")
        self.assertIn("plans to review", planned_review["patient_text"])
        self.assertNotIn("reviewed this test result", planned_review["patient_text"])
        self.assertEqual(unresolved, [])

    def test_generic_nurse_discussion_is_visible_without_certifying_a_report(self):
        report, _ = self.inputs.flu(follow_up=True)
        reports, unresolved = self.inputs.associated()
        self.assertEqual(report_for(reports, report.key)["patient_discussion"]["state"], "not_recorded")
        retained = [entry for entry in unresolved if "doc-flu-007-follow-up" in entry["source_keys"]]
        self.assertTrue(retained, "对象未确定的真实讨论不能被整个丢弃")
        self.assertTrue(any(entry["action"] == "discussion" and entry["recipient"] == "patient" for entry in retained))
        self.assertTrue(any("The nurse reviewed the result" in " ".join(entry["evidence_quotes"]) for entry in retained))

    def test_follow_up_amendment_preserves_the_call_and_replaces_only_the_ambiguous_sentence(self):
        case = self.inputs.cases["influenza"]
        old = case.records["doc-flu-007-follow-up"]
        amended = case.records["flu-follow-up-report-clarification"]
        self.assertEqual(amended.identity, old.identity)
        self.assertEqual(amended.predecessorRevisionId, old.revisionId)
        self.assertEqual(amended.operation, "amend")
        self.assertEqual(amended.clinicalTime, old.clinicalTime)
        self.assertEqual(amended.clinicalTime, "2026-02-10T10:15:00+02:00")
        self.assertEqual(amended.authoredAt, "2026-02-10T10:25:00+02:00")
        self.assertEqual(amended.sourcePayload["encounterId"], old.sourcePayload["encounterId"])
        self.assertEqual(amended.sourcePayload["conditionEpisodeId"], old.sourcePayload["conditionEpisodeId"])
        old_text, new_text = old.sourcePayload["content"], amended.sourcePayload["content"]
        old_sentence = "The nurse reviewed the result and prior plan with the patient and discussed the recovery with the physician."
        self.assertIn(old_sentence, old_text)
        self.assertNotIn(old_sentence, new_text)
        for line in old_text.splitlines():
            if old_sentence not in line:
                self.assertIn(line, new_text)
        self.assertIn("The physician records the acute influenza episode as resolved; no further appointment is arranged.", new_text)
        self.assertEqual(new_text.count("The nurse discussed the 4 February"), 1)
        # 澄清讨论对象没有撤销已经完成的护士电话；补充报告关联时，
        # 原预约的准确完成证据也必须原样保留。
        completion_links = [link for link in old.links if link.get("relation") == "fulfills-arrangement"]
        self.assertEqual(len(completion_links), 1)
        self.assertEqual([link for link in amended.links if link.get("relation") == "fulfills-arrangement"], completion_links)
        self.assertCountEqual(amended.links, [*old.links,
            {"relation": "discusses-report", "recordKey": "doc-flu-004-pcr-report", "revisionId": "original"}])
        deliveries = [delivery for delivery in case.baseline if amended.key in delivery["recordKeys"]]
        self.assertEqual(len(deliveries), 1)
        self.assertEqual(deliveries[0]["recordKeys"], [amended.key])
        self.assertEqual(deliveries[0]["receivedAt"], "2026-02-10T10:27:00+02:00")

    def test_follow_up_clarification_identifies_the_original_three_results(self):
        report, physician = self.inputs.flu(follow_up=True)
        before, _ = self.inputs.associated()
        self.assertEqual(report_for(before, report.key)["patient_discussion"]["state"], "not_recorded")
        amended = self.inputs.clarified_flu_follow_up()
        after, unresolved = self.inputs.associated()
        row = report_for(after, report.key)
        self.assertEqual(row["patient_discussion"]["state"], "recorded")
        self.assertEqual(row["patient_discussion"]["source_keys"], [amended.key])
        self.assertEqual(len(row["patient_discussion"]["subject_fact_ids"]), 3)
        self.assertEqual(row["clinical_review"]["source_keys"], [physician.key])
        self.assertFalse(any(amended.key in entry["source_keys"] for entry in unresolved))
        self.assertNotIn("doc-flu-007-follow-up", row["patient_discussion"]["source_keys"])

    def test_original_report_clarification_does_not_explain_a_later_report_revision(self):
        report, _ = self.inputs.flu()
        amended = self.inputs.clarified_flu_follow_up()
        later = report.model_copy(deep=True, update={"key": "flu-later-corrected-report", "revisionId": "later-correction",
            "predecessorRevisionId": "original", "operation": "correct", "authoredAt": "2026-02-10T11:00:00+02:00"})
        extraction = self.inputs.extractions.pop(report.key)
        self.inputs.sources.pop(report.key)
        self.inputs.sources[later.key] = later
        self.inputs.extractions[later.key] = extraction
        rows, _ = self.inputs.associated()
        current = report_for(rows, later.key)
        self.assertEqual(current["patient_discussion"]["state"], "not_recorded")
        self.assertNotIn(amended.key, current["patient_discussion"].get("source_keys", []))

    def test_actual_split_follow_up_is_one_original_report_and_one_complete_discussion(self):
        report, _ = self.inputs.flu()
        amended = self.inputs.split_flu_follow_up()
        rows, unresolved = self.inputs.associated()
        self.assertEqual(len(rows), 1, "随访复述不能变成第二份检查报告")
        result = report_for(rows, report.key)
        self.assertFalse(result["corrected"], "修订随访记录不等于修订检验报告")
        discussion = result["patient_discussion"]
        self.assertEqual(discussion["state"], "recorded")
        self.assertEqual(discussion["occurred_at"], "2026-02-10")
        self.assertEqual(discussion["recorded_at"], "2026-02-10T10:25:00+02:00")
        self.assertEqual(len(discussion["evidence_fact_ids"]), 4)
        self.assertEqual(discussion["fact_ids"], discussion["evidence_fact_ids"])
        self.assertEqual(len(discussion["subject_fact_ids"]), 3)
        self.assertEqual(len([event for event in result["report_events"] if event["action"] == "discussion"]), 1)
        self.assertFalse(any(amended.key in event["source_keys"] for event in unresolved))
        recap = [item for item in result["related_messages"] if amended.key in item["source_keys"]]
        self.assertEqual(len(recap), 1)
        self.assertEqual(len(recap[0]["fact_ids"]), 3)

    def test_result_carriers_do_not_lend_the_report_date_to_an_unknown_discussion_time(self):
        report, _ = self.inputs.flu()
        self.inputs.split_flu_follow_up(communication=False)
        rows, _ = self.inputs.associated()
        discussion = report_for(rows, report.key)["patient_discussion"]
        self.assertEqual(discussion["state"], "recorded")
        self.assertIsNone(discussion["occurred_at"])
        self.assertEqual(discussion["recorded_at"], "2026-02-10T10:25:00+02:00")
        self.assertEqual(len(discussion["evidence_fact_ids"]), 3)

    def test_exact_event_reference_can_locate_discussion_without_copying_unknown_result_values(self):
        report, _ = self.inputs.flu()
        amended = self.inputs.split_flu_follow_up()
        amended.links = []
        for row in self.inputs.extractions[amended.key].facts[:3]:
            row.text = "The note mentions a recorded finding; this extracted sentence does not specify its value."
        rows, _ = self.inputs.associated()
        self.assertEqual(len(rows), 1)
        current = report_for(rows, report.key)
        self.assertEqual(current["patient_discussion"]["state"], "recorded")
        self.assertFalse(any(message.get("text_kind") == "result_excerpt" and amended.key in message["source_keys"]
                             for message in current["related_messages"]), "未知值不能被复制成相同结果摘录")

    def test_report_recap_does_not_hide_a_new_result_in_the_same_clinical_note(self):
        report, _ = self.inputs.flu()
        amended = self.inputs.split_flu_follow_up()
        # 仅在测试副本增加新检测，维护中的病例及既有PCR事实均不改。
        quote = "Blood glucose: 6.0 mmol/L."
        amended.sourcePayload["content"] += "\n" + quote
        self.inputs.extractions[amended.key].facts.append(Fact(
            fact_type="result", activity_type="test", activity_name="Blood glucose", care_track="respiratory",
            phase="investigation", status="reported", occurred_at="2026-02-10",
            text=quote, evidence_quotes=[quote], report_events_verified=True))
        rows, _ = self.inputs.associated()
        self.assertEqual(len(rows), 2)
        current = report_for(rows, report.key)
        self.assertEqual(current["patient_discussion"]["state"], "recorded")
        self.assertEqual(len(current["result_facts"]), 3)
        clinical = report_for(rows, amended.key)
        self.assertEqual(clinical["kind"], "clinical_recap")
        self.assertFalse(clinical["corrected"])
        self.assertEqual([fact["activity_name"] for fact in clinical["result_facts"]], ["Blood glucose"])
        self.assertEqual([fact["text"] for _, fact in clinical["rows"]], [quote])
        recap = [message for message in current["related_messages"] if amended.key in message["source_keys"]]
        self.assertEqual(len(recap), 1)
        self.assertEqual(len(recap[0]["fact_ids"]), 3)

    def test_source_reference_alone_does_not_hide_an_unknown_result_value(self):
        report, _ = self.inputs.flu()
        amended = self.inputs.split_flu_follow_up()
        unknown = self.inputs.extractions[amended.key].facts[0]
        unknown.text = "A recorded finding has no value in this extracted sentence."
        unknown.report_events = []
        rows, _ = self.inputs.associated()
        self.assertEqual(len(rows), 2, "来源级链接不能代替逐事实的复述证据")
        clinical = report_for(rows, amended.key)
        self.assertEqual([fact["activity_name"] for fact in clinical["result_facts"]], [unknown.activity_name])
        self.assertEqual(report_for(rows, report.key)["patient_discussion"]["state"], "recorded")

    def test_split_follow_up_with_conflicting_action_times_is_not_merged(self):
        report, _ = self.inputs.flu()
        amended = self.inputs.split_flu_follow_up()
        for row in self.inputs.extractions[amended.key].facts[:3]:
            row.report_events[0].occurred_at = "2026-02-10T09:00:00+02:00"
        self.inputs.extractions[amended.key].facts[-1].report_events[0].occurred_at = "2026-02-10T10:00:00+02:00"
        rows, _ = self.inputs.associated()
        discussions = [event for event in report_for(rows, report.key)["report_events"] if event["action"] == "discussion"]
        self.assertEqual(len(discussions), 4, "相同引文不能掩盖互相冲突的实际动作时间")
        self.assertEqual({event["occurred_at"] for event in discussions},
                         {"2026-02-10T09:00:00+02:00", "2026-02-10T10:00:00+02:00"})


class FixtureExtractor:
    def __init__(self, extractions):
        self.extractions = extractions

    async def extract(self, source, patient_id=None):
        return self.extractions[source.key].model_copy(deep=True), {"cache_hit": True, "mode": "fixture"}

    async def close(self):
        pass


class ReportEventBoundaryTests(unittest.TestCase):
    """不同报告、接收者和动作不能因同在一段记录中而互相借用。"""

    def setUp(self):
        self.report_time = "2026-01-01T10:00:00+02:00"
        self.note_time = "2026-01-01T12:00:00+02:00"
        self.report = self.activity("mri", [self.row("mri-result", "mri", "result", "No osteomyelitis.", "MRI")])
        self.documents = {
            "mri": dict(documentType="MRI report", source_identity=["system", "patient", "mri"],
                        source_revision="r1", clinical_time=self.report_time, conditionEpisodeId="episode"),
            "note": dict(documentType="Physician note", source_identity=["system", "patient", "note"],
                         source_revision="r1", clinical_time=self.note_time, conditionEpisodeId="episode"),
        }

    @staticmethod
    def row(identifier, source, kind, text, name, *, events=(), episode="episode"):
        return dict(fact_id=identifier, source_key=source, fact_type=kind,
                    activity_type="test" if kind == "result" else "contact",
                    status="final" if kind == "result" else "completed", text=text,
                    evidence_quotes=[text], activity_name=name, episode_id=episode, report_events=list(events))

    def activity(self, key, rows):
        return dict(id=key, title=key, activity_type="test" if key == "mri" else "contact",
                    clinical_time=self.report_time if key == "mri" else self.note_time,
                    source_keys=[key], facts=rows)

    def associated_all(self, rows, extra_reports=()):
        activities = [deepcopy(self.report), *extra_reports, self.activity("note", rows)]
        documents = deepcopy(self.documents)
        reports = associate_reports(activities, documents)
        unresolved = unresolved_report_events(activities, documents)
        return reports, unresolved

    def associated(self, rows):
        reports, unresolved = self.associated_all(rows)
        return report_for(reports, "mri"), unresolved

    def planned_message_row(self, *, episode="episode"):
        quote = "The physician will review the report and send the result and care plan in a secure message."
        planned = event("contact", "secure message about the result", quote,
                        role="physician", status="planned")
        row = self.row("planned-message", "note", "work_plan", quote,
                       "Planned secure result message", events=[planned], episode=episode)
        row["status"] = "planned"
        self.documents["note"]["content"] = quote
        return row

    def test_clinician_to_clinician_call_does_not_make_the_patient_wait(self):
        quote = "The physician will call the radiologist about the MRI report."
        planned = event("contact", "the MRI report", quote, role="physician", recipient="clinician", names=["MRI"])
        planned["status"] = "planned"
        row = self.row("internal-contact", "note", "communication", quote, "MRI discussion", events=[planned])
        row.update(status="planned", scheduled_start="2026-01-01T13:00:00+02:00")
        report, _ = self.associated([row])
        self.assertEqual(report["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(report["result_contact"]["state"], "not_recorded")
        self.assertTrue(any(entry["recipient"] == "clinician" for entry in report["report_events"]),
                        "应保留医护内部联络，只是不把它当成患者电话")

    def test_planned_message_is_not_attached_when_two_reports_share_the_episode(self):
        row = self.planned_message_row()
        second_result = self.row("other-result", "other-report", "result",
                                  "Influenza A RNA was detected.", "Influenza A PCR")
        other_report = dict(id="other-report", title="Other PCR report", activity_type="test",
                            clinical_time=self.report_time, source_keys=["other-report"],
                            facts=[second_result])
        self.documents["other-report"] = dict(
            documentType="Final laboratory report", source_identity=["system", "patient", "other-report"],
            source_revision="r1", clinical_time=self.report_time, conditionEpisodeId="episode")

        reports, unresolved = self.associated_all([row], [other_report])

        self.assertEqual({report["result_contact"]["state"] for report in reports}, {"not_recorded"})
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0]["resolution"], "unresolved")

    def test_planned_message_is_not_attached_across_different_episodes(self):
        row = self.planned_message_row(episode="other-episode")
        self.documents["note"]["conditionEpisodeId"] = "other-episode"

        report, unresolved = self.associated([row])

        self.assertEqual(report["result_contact"]["state"], "not_recorded")
        self.assertTrue(unresolved)

    def test_known_object_in_same_sentence_does_not_swallow_an_unknown_other_report(self):
        quote = "The nurse discussed the MRI and blood glucose results with the patient."
        rows = [self.row("discussion-" + str(index), "note", "communication", quote, name, events=[
            event("discussion", name, quote, role="nurse", recipient="patient", names=[name])])
            for index, name in enumerate(("MRI", "blood glucose"))]
        self.documents["note"]["content"] = quote
        report, unresolved = self.associated(rows)
        self.assertEqual(report["patient_discussion"]["state"], "recorded")
        self.assertEqual(report["patient_discussion"]["evidence_fact_ids"], ["discussion-0"])
        self.assertEqual(len(unresolved), 1)
        self.assertIn("blood glucose", unresolved[0]["object_text"])
        self.assertEqual(unresolved[0]["evidence_fact_ids"], ["discussion-1"])

    def test_unmatched_same_sentence_keeps_all_objects_and_evidence(self):
        quote = "The nurse discussed blood glucose and kidney function results with the patient."
        rows = [self.row("discussion-" + str(index), "note", "communication", quote, name, events=[
            event("discussion", name, quote, role="nurse", recipient="patient", names=[name])])
            for index, name in enumerate(("blood glucose", "kidney function"))]
        self.documents["note"]["content"] = quote
        report, unresolved = self.associated(rows)
        self.assertEqual(report["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(len(unresolved), 1)
        self.assertIn("blood glucose", unresolved[0]["object_text"])
        self.assertIn("kidney function", unresolved[0]["object_text"])
        self.assertEqual(unresolved[0]["evidence_fact_ids"], ["discussion-0", "discussion-1"])

    def test_two_recipients_in_one_quote_are_retained_regardless_of_event_order(self):
        quote = "The physician discussed the MRI report with the radiologist and then with the patient."
        clinician = event("discussion", "the MRI report", quote, role="physician", recipient="clinician", names=["MRI"])
        patient = event("discussion", "the MRI report", quote, role="physician", recipient="patient", names=["MRI"])
        for events in ([clinician, patient], [patient, clinician]):
            with self.subTest(recipients=[entry["recipient"] for entry in events]):
                row = self.row("discussion", "note", "communication", quote, "MRI discussion", events=events)
                report, _ = self.associated([row])
                self.assertEqual(report["patient_discussion"]["state"], "recorded")
                self.assertEqual({entry["recipient"] for entry in report["report_events"]}, {"patient", "clinician"})

    def test_explicit_report_reference_accepts_a_date_qualified_report_title(self):
        quote = "The nurse discussed the 1 January 2026 MRI report with the patient."
        discussion = event("discussion", "1 January 2026 MRI report", quote,
                           role="nurse", recipient="patient", report_reference="mri", report_revision="r1")
        row = self.row("dated-report-discussion", "note", "communication", quote, "Report discussion",
                       events=[discussion])
        self.documents["note"]["content"] = quote

        report, unresolved = self.associated([row])

        self.assertEqual(report["patient_discussion"]["state"], "recorded")
        self.assertEqual(report["patient_discussion"]["association_basis"], "explicit_report_reference")
        self.assertEqual(unresolved, [])

    def test_explicit_report_reference_rejects_a_conflicting_report_date(self):
        quote = "The nurse discussed the 2 January 2026 MRI report with the patient."
        discussion = event("discussion", "2 January 2026 MRI report", quote,
                           role="nurse", recipient="patient", report_reference="mri", report_revision="r1")
        row = self.row("wrong-dated-report-discussion", "note", "communication", quote, "Report discussion",
                       events=[discussion])
        self.documents["note"]["content"] = quote

        report, unresolved = self.associated([row])

        self.assertEqual(report["patient_discussion"]["state"], "not_recorded")
        self.assertEqual(len(unresolved), 1)
        self.assertIn("2 January 2026 MRI report", unresolved[0]["object_text"])

    def test_explicitly_different_discussion_cannot_borrow_a_same_paragraph_recap(self):
        quote = "No osteomyelitis. The blood glucose report was discussed with the patient."
        discussion = event("discussion", "The blood glucose report", quote,
                           recipient="patient", names=["blood glucose"], report_reference="mri", report_revision="r1")
        row = self.row("discussion", "note", "communication", quote, "Blood glucose discussion", events=[discussion])
        recap = self.row("mri-recap", "note", "result", "No osteomyelitis.", "MRI")
        recap["status"] = "reported"
        self.documents["note"].update(content=quote, links=[dict(relation="about-report", recordKey="mri")])
        report, unresolved = self.associated([recap, row])
        self.assertEqual(report["patient_discussion"]["state"], "not_recorded")
        self.assertTrue(any(entry["object_text"] == "The blood glucose report" for entry in unresolved),
                        "无法对应现有报告的真实沟通仍应保留")

    def test_legacy_related_message_cannot_copy_a_different_report_result(self):
        quote = "The blood glucose report was discussed with the patient."
        discussion = event("discussion", "The blood glucose report", quote,
                           recipient="patient", names=["blood glucose"])
        row = self.row("discussion", "note", "communication", quote, "Blood glucose discussion", events=[discussion])
        glucose = self.row("glucose", "note", "result", "Blood glucose: 6.0 mmol/L.", "Blood glucose")
        glucose["status"] = "reported"
        self.documents["note"].update(content="MRI report attached. Blood glucose: 6.0 mmol/L. " + quote,
            links=[dict(relation="about-report", recordKey="mri")])
        report, _ = self.associated([glucose, row])
        self.assertEqual(report["patient_discussion"]["state"], "not_recorded")
        self.assertFalse(any("Blood glucose" in message.get("text", "") for message in report["related_messages"]),
                         "MRI 的相关结果摘要不能拷入另一份血糖报告的结果")

    def test_verified_empty_events_are_not_reinterpreted_by_legacy_patterns(self):
        quote = "The physician reviewed the MRI report with the patient."
        row = self.row("review", "note", "communication", quote, "MRI review")
        row["report_events_verified"] = True
        self.documents["note"]["content"] = quote
        report, unresolved = self.associated([row])
        for field in ("clinical_review", "patient_discussion", "result_contact"):
            self.assertEqual(report[field]["state"], "not_recorded")
        self.assertFalse(report["report_events"])
        self.assertFalse(unresolved)

    def earlier_report(self, key, revision):
        identity = self.documents["mri"]["source_identity"]
        row = self.row(key + "-result", key, "result", "No osteomyelitis.", "MRI")
        row.update(source_identity=identity, source_revision=revision)
        return dict(identity=identity, revision=revision, source_keys=[key], facts=[row], source_documents={
            key: dict(documentType="MRI report", source_identity=identity, source_revision=revision,
                      clinical_time=self.report_time, conditionEpisodeId="episode")})

    def earlier_discussion(self, *, recap=False):
        self.documents["mri"].update(source_revision="r3", operation="correct", authored_at="2026-01-01T13:00:00+02:00")
        quote = "The MRI report was discussed with the patient."
        discussion = event("discussion", "The MRI report", quote, recipient="patient", names=["MRI"],
                           report_reference="old1", report_revision="r1")
        rows = [self.row("old-discussion", "note", "communication", quote, "MRI discussion", events=[discussion])]
        self.documents["note"].update(content=quote,
            links=[dict(relation="about-report", recordKey="old1", revisionId="r1")])
        if recap:
            row = self.row("old-recap", "note", "result", "No osteomyelitis.", "MRI")
            row["status"] = "reported"
            rows.insert(0, row)
            self.documents["note"]["content"] = "No osteomyelitis. " + quote
        return [deepcopy(self.report), self.activity("note", rows)]

    def assert_earlier_discussion_is_retained(self, activities, versions):
        report = report_for(associate_reports(activities, deepcopy(self.documents), versions), "mri")
        for field in ("clinical_review", "patient_discussion", "result_contact"):
            self.assertEqual(report[field]["state"], "not_recorded", "旧版本沟通不能认证更正后的版本")
        self.assertTrue(any(entry.get("report_revision") == "r1" and "note" in entry["source_keys"]
                            for entry in report.get("earlier_report_events", [])), "旧版本的真实沟通事件不能消失")
        self.assertTrue(any(message.get("related_report_revision") == "r1"
                            and message.get("related_to_earlier_revision")
                            and "discussed" in message.get("patient_text", "")
                            for message in report["related_messages"]), "患者应能读到旧版本的实际沟通说明")

    def test_explicit_old_revision_discussion_is_retained_without_repeating_result_values(self):
        activities = self.earlier_discussion()
        self.assert_earlier_discussion_is_retained(activities, [self.earlier_report("old1", "r1")])

    def test_identical_old_revision_content_does_not_make_message_retention_order_dependent(self):
        activities = self.earlier_discussion(recap=True)
        first, second = self.earlier_report("old1", "r1"), self.earlier_report("old2", "r2")
        for versions in ([first, second], [second, first]):
            with self.subTest(versions=[entry["revision"] for entry in versions]):
                self.assert_earlier_discussion_is_retained(deepcopy(activities), deepcopy(versions))


class ReportEventFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_supplement_timeout_and_log_failure_preserve_all_existing_facts(self):
        inputs = SourceFacts()
        _, source = inputs.flu()
        original = inputs.extractions[source.key]
        before = original.model_dump(mode="json")
        cache = Store(":memory:")
        parse = AsyncMock(side_effect=TimeoutError("模拟补充接口超时"))
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)))
        settings = Settings("https://example.invalid/v1", "test-key", "gpt-6.1-sol", Path(":memory:"))
        enricher = ReportEventEnricher(settings, cache, client, asyncio.Semaphore(1))
        try:
            with patch.object(cache, "add_call", side_effect=RuntimeError("模拟日志故障")):
                result, metrics = await enricher.enrich(original, source, "report-patient")
            expected = deepcopy(before)
            for row in expected["facts"]:
                row["report_events"] = []
            self.assertEqual(result.model_dump(mode="json"), expected)
            self.assertEqual(original.model_dump(mode="json"), before, "不能原地改变已提取的医疗事实")
            self.assertEqual(metrics["status"], "failed")
            self.assertEqual(metrics["error_type"], "TimeoutError")
            self.assertIsNone(cache.get_cached(enricher.cache_key(original, source)), "失败空结果不能成为长期缓存")
            parse.assert_awaited_once()
        finally:
            await enricher.close()
            cache.close()

    async def test_unexpected_supplement_failure_does_not_fail_successful_source_extraction(self):
        inputs = SourceFacts()
        _, source = inputs.result_review()
        original = inputs.extractions[source.key]
        expected = original.model_dump(mode="json")
        for row in expected["facts"]:
            row["report_events"] = []
        cache = Store(":memory:")
        extractor = Extractor(Settings("https://example.invalid/v1", "", "gpt-6.1-sol", Path(":memory:")), cache)
        try:
            with patch.object(extractor, "_extract_facts", new=AsyncMock(return_value=(original, {"cache_hit": True}))), \
                 patch.object(extractor.report_events, "enrich", new=AsyncMock(side_effect=RuntimeError("模拟补充故障"))):
                result, metrics = await extractor.extract(source, "report-patient")
            self.assertEqual(result.model_dump(mode="json"), expected)
            self.assertTrue(metrics["cache_hit"])
            self.assertEqual(metrics["report_events"]["status"], "failed")
            self.assertEqual(metrics["report_events"]["error_type"], "RuntimeError")
        finally:
            await extractor.close()
            cache.close()


class ReportPublicationIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.services = []
        self.knowledge = KnowledgeSnapshotStore(":memory:")
        snapshot = self.knowledge.current()
        self.patches = [patch("pathway_generator.service.load_published_knowledge_snapshot", return_value=snapshot),
                        patch("pathway_generator.service.knowledge_signature", return_value=snapshot["snapshot_id"])]
        for handle in self.patches:
            handle.start()

    async def asyncTearDown(self):
        for service in self.services:
            await service.close()
        if self.knowledge._keeper is not None:
            self.knowledge._keeper.close()
        for handle in reversed(self.patches):
            handle.stop()

    def service(self, inputs):
        service = GeneratorService(Settings("https://example.invalid/v1", "", "gpt-6.1-sol", Path(":memory:")),
                                   Store(":memory:"), FixtureExtractor(inputs.extractions))
        self.services.append(service)
        return service

    def request(self, inputs, keys, delivery, received_at):
        sources = [inputs.sources[key] for key in keys]
        identities = {(source.identity.systemId, source.identity.sourcePatientId) for source in sources}
        return IngestRequest(patient_id="report-patient", delivery_id=delivery, received_at=received_at,
                             records=sources, patient_bindings=[dict(systemId=system, sourcePatientId=local,
                                                                      patientId="report-patient") for system, local in identities])

    @staticmethod
    def states(view):
        return {tuple(row["report_source_keys"]): {
            field: {key: value for key, value in row[field].items() if key not in {"activity_id"}}
            for field in ("clinical_review", "patient_discussion", "result_contact")}
                for row in view["patient_summary"]["results"] if row["source_kind"] == "formal_report"}

    async def test_incremental_and_bulk_agree_at_the_same_received_cutoff(self):
        for case in ("result_review", "imaging", "flu"):
            with self.subTest(case=case):
                inputs = SourceFacts()
                getattr(inputs, case)()
                keys = list(inputs.sources)
                incremental, bulk = self.service(inputs), self.service(inputs)
                for index, key in enumerate(keys):
                    time = inputs.sources[key].authoredAt
                    result = await incremental.ingest(self.request(inputs, [key], f"step-{index}", time))
                    self.assertEqual(result["metrics"]["failed_sources"], 0)
                cutoff = inputs.sources[keys[-1]].authoredAt
                imported = await bulk.ingest(self.request(inputs, keys, "bulk", cutoff))
                self.assertEqual(self.states(result["pathway"]), self.states(imported["pathway"]))

    async def test_pending_review_does_not_publish_the_new_result_review(self):
        inputs = SourceFacts()
        report, note = inputs.result_review()
        service = self.service(inputs)
        await service.ingest(self.request(inputs, [report.key], "report", report.authoredAt))
        before = service.store.published_view("report-patient")
        self.assertEqual(report_for(before["patient_summary"]["results"], report.key)["clinical_review"]["state"], "not_recorded")
        proposal = await service.ingest(self.request(inputs, [note.key], "review", note.authoredAt), review=True)
        self.assertEqual(service.store.published_view("report-patient"), before)
        proposed = report_for(proposal["pathway"]["patient_summary"]["results"], report.key)
        self.assertEqual(proposed["clinical_review"]["state"], "recorded")
        service.store.decide_proposal("report-patient", proposal["proposal"]["proposal_id"], "approved")
        current = report_for(service.store.published_view("report-patient")["patient_summary"]["results"], report.key)
        self.assertEqual(current["clinical_review"]["state"], "recorded")
        self.assertEqual(current["patient_discussion"]["state"], "not_recorded")

    async def test_follow_up_amendment_waits_for_publication_and_bulk_has_the_same_report_state(self):
        inputs = SourceFacts()
        report, _ = inputs.flu(follow_up=True)
        original = inputs.sources["doc-flu-007-follow-up"]
        original_extraction = inputs.extractions[original.key]
        service = self.service(inputs)
        await service.ingest(self.request(inputs, list(inputs.sources), "original-follow-up",
                                           "2026-02-10T10:22:00+02:00"))
        before = service.store.published_view("report-patient")
        self.assertEqual(report_for(before["patient_summary"]["results"], report.key)["patient_discussion"]["state"], "not_recorded")
        amended = inputs.clarified_flu_follow_up()
        proposal = await service.ingest(self.request(inputs, [amended.key], "clarified-follow-up",
                                                     "2026-02-10T10:27:00+02:00"), review=True)
        self.assertEqual(service.store.published_view("report-patient"), before)
        self.assertEqual(report_for(proposal["pathway"]["patient_summary"]["results"], report.key)["patient_discussion"]["state"], "recorded")
        service.store.decide_proposal("report-patient", proposal["proposal"]["proposal_id"], "approved")
        published = service.store.published_view("report-patient")
        discussion = report_for(published["patient_summary"]["results"], report.key)["patient_discussion"]
        self.assertEqual(discussion["source_keys"], [amended.key])
        self.assertEqual(discussion["recorded_at"], "2026-02-10T10:25:00+02:00")
        # 完整导入包含原版与补充版，仍只由当前补充版支持这次讨论。
        inputs.sources[original.key] = original
        inputs.extractions[original.key] = original_extraction
        bulk = self.service(inputs)
        imported = await bulk.ingest(self.request(inputs, list(inputs.sources), "historical-follow-up",
                                                   "2026-02-10T10:27:00+02:00"))
        self.assertEqual(self.states(published), self.states(imported["pathway"]))

    async def test_report_event_enrichment_preserves_the_existing_clinical_fact_id(self):
        enriched = SourceFacts()
        _, note = enriched.result_review()
        plain = deepcopy(enriched)
        for extraction in plain.extractions.values():
            for row in extraction.facts:
                row.report_events = []
        original_service, enriched_service = self.service(plain), self.service(enriched)
        keys = list(enriched.sources)
        cutoff = note.authoredAt
        old = await original_service.ingest(self.request(plain, keys, "plain", cutoff))
        new = await enriched_service.ingest(self.request(enriched, keys, "enriched", cutoff))

        def identities(view):
            return {(row["source_key"], row["text"]): row["fact_id"] for track in view["tracks"]
                    for activity in track["activities"] for row in activity["facts"]}

        self.assertEqual(identities(old["pathway"]), identities(new["pathway"]))
        source_fact = plain.extractions[note.key].facts[0]
        clinical = source_fact.model_dump(exclude={"report_events", "report_events_verified", "care_track_title", "concept_keys", "patient_title",
                                                 "patient_text", "episode_id", "responsible_party", "responsibility_text",
                                                 "patient_use", "instruction_scope", "scope_transition"})
        expected = "fact-" + sha256(canonical([note.identity.token(), note.revisionId, 0, clinical]).encode()).hexdigest()[:20]
        self.assertEqual(identities(new["pathway"])[note.key, source_fact.text], expected)


if __name__ == "__main__":
    unittest.main()
