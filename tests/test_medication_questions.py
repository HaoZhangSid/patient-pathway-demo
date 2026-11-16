"""缺失用药询问必须绑定具体说明；测试只使用内存和系统临时目录。"""
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

# app 模块创建默认实例。导入时也隔离配置，不能碰正在演示的数据库。
with TemporaryDirectory(prefix="pathway-medication-import-") as _import_temp:
    with patch.dict(os.environ, {
        "PATHWAY_DATABASE": str(Path(_import_temp) / "app.sqlite3"),
        "PATHWAY_KNOWLEDGE_ADMIN_DATABASE": str(Path(_import_temp) / "knowledge.sqlite3"),
    }):
        from pathway_generator.app import create_app

from pathway_generator.config import Settings
from pathway_generator.contacts import validate_contact_request
from pathway_generator.knowledge_admin import DraftStore
from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.presentation import add_care_steps
from pathway_generator.projection import build_pathway
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


WHEN = "2026-02-04T12:00:00+02:00"
LATER = "2026-02-04T12:30:00+02:00"
MISSING = "Use symptom-relief medicine as discussed. No specific product or dose is recorded."
ROUTE = "For non-urgent questions use the health centre nurse-callback action on weekdays 08:00-15:00."


class NoNetworkExtractor:
    async def extract(self, *_args, **_kwargs):
        raise AssertionError("询问不能调用模型或生成医疗事实")

    async def close(self):
        pass


def source(key="medicine-v1", *, record="medicine", revision="v1", text=MISSING, **fields):
    values = dict(key=key, identity={"systemId": "clinic", "sourcePatientId": "local", "recordId": record},
                  revisionId=revision, operation="create", organizationId="clinic", unitId="respiratory",
                  authorRole="physician", authoredAt=WHEN, clinicalTime=WHEN,
                  sourcePayload={"content": text, "documentType": "Physician medicine advice",
                                 "conditionEpisodeId": "episode-respiratory"})
    values.update(fields)
    return SourceEnvelope(**values)


def medicine_fact(record, *, identifier="medicine-a", text=None, details=None, scope="unknown", **fields):
    text = text or record.sourcePayload["content"]
    values = dict(fact_id=identifier, fact_type="instruction", activity_type="medication",
                  activity_name="Symptom-relief medicine", care_track="respiratory", phase="treatment",
                  status="active", text=text, evidence_quotes=[text], patient_action=True,
                  responsible_party="patient", explicit_id="shared-medicine-plan", episode_id="episode-respiratory",
                  instruction_scope={"kind": scope, "text": text, "evidence_quotes": [text]},
                  source_key=record.key, source_revision=record.revisionId, source_identity=record.identity.token(),
                  organization_id="clinic", author_role=record.authorRole, authored_at=record.authoredAt,
                  clinical_time=record.clinicalTime, received_at=LATER, details=details or [])
    values.update(fields)
    return BoundFact(**values)


def gaps(view):
    summary = view["patient_summary"]
    return [*summary["current_information_gaps"], *summary["unresolved_information_gaps"]]


class MedicationQuestionApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="pathway-medication-questions-")
        self.addCleanup(self.temp.cleanup)
        self.store = Store(":memory:")
        settings = Settings("https://example.invalid/v1", "", "gpt-6.1-sol", Path(":memory:"))
        self.service = GeneratorService(settings, self.store, NoNetworkExtractor())
        self.knowledge = DraftStore(Path(self.temp.name) / "knowledge.sqlite3")
        self.client = TestClient(create_app(settings, self.service, knowledge_store=self.knowledge))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.store.bind_patients("patient", [{"systemId": "clinic", "sourcePatientId": "local", "patientId": "patient"}])
        self.route_source = source("callback-v1", record="callback", text=ROUTE, authorRole="nurse")
        self.ingest(self.route_source)

    def ingest(self, record):
        self.store.ingest("patient", record.key, LATER, [record], preserve_view=True)

    def view(self, records, facts, *, publish=True, version=None, route=None, previous=None):
        route = route or self.route_source
        route_fact = medicine_fact(route, identifier="callback-availability", text=route.sourcePayload['content'],
            fact_type="communication", activity_type="communication", activity_name="Nurse callback service",
            explicit_id="callback-availability", phase="assessment", status="completed",
            patient_action=False, instruction_scope=None)
        view = add_care_steps(build_pathway("patient", [route_fact, *facts], [route, *records],
            as_of="2026-02-04T15:00:00+02:00", version=version or self.store.revision("patient"),
            previous=previous))
        view["source_state"] = {"current_keys": [route.key, *(record.key for record in records)]}
        if publish:
            self.store.save_view("patient", self.store.revision("patient"), view)
        return view

    def initial(self, *, two=False, scope="unknown", activity_type="medication"):
        record = source()
        self.ingest(record)
        facts = [medicine_fact(record, scope=scope, activity_type=activity_type)]
        if two:
            facts.append(medicine_fact(record, identifier="medicine-b", text=MISSING + " This is a separate evening note."))
        view = self.view([record], facts)
        self.assertEqual(len(gaps(view)), 2 if two else 1, "必须由真实事实生成缺失项，不能预置缺失列表")
        return record, facts, view

    def post(self, gap, **extra):
        context = gap["question_context"]
        return self.client.post("/api/patients/patient/contacts", json={
            "route_id": "health-centre-nurse", "activity_id": gap["activity_id"],
            "medication_gap_id": context["gap_id"], "medication_gap_revision": context["gap_revision"],
            "message": gap["question_message"], **extra})

    def corrected(self, *, complete=False, publish=True):
        text = ("For symptom relief, use Recorded medicine 5 mg by mouth once daily until 6 February."
                if complete else MISSING + " This note was corrected to clarify its wording.")
        record = source("medicine-v2", revision="v2", text=text, operation="correct", predecessorRevisionId="v1")
        self.ingest(record)
        details = ([{"name": "medication", "value": "Recorded medicine", "evidence_quote": text},
                    {"name": "dose", "value": "5 mg", "evidence_quote": text}] if complete else [])
        facts = [medicine_fact(record, details=details)]
        return self.view([record], facts, publish=publish)

    def test_saved_context_identifies_note_separately_from_contact_route_and_stays_fixed(self):
        _record, _facts, view = self.initial()
        gap = gaps(view)[0]
        response = self.post(gap)
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()["request"]
        context = saved["medication_context"]
        self.assertEqual(context, gap["question_context"])
        self.assertEqual(context["recorded_at"], WHEN)
        self.assertEqual(context["source_keys"], ["medicine-v1"])
        self.assertEqual(context["source_versions"][0]["source_revision"], "v1")
        self.assertEqual(context["missing_fields"], ["medicine_name", "dose"])
        self.assertEqual(context["scope"], "unknown")
        self.assertEqual(saved["source_keys"], ["callback-v1"], "联系渠道证据不能冒充患者所问说明的来源")
        self.assertIsNone(saved["report_context"])
        self.corrected()
        listed = self.client.get("/api/patients/patient/contacts").json()["requests"]
        self.assertEqual(listed[0]["medication_context"], context, "新说明不能改写旧问题的背景")
        self.assertEqual(self.store.get_calls(), [])

    def test_same_activity_two_notes_are_separate_and_double_submit_is_not_duplicate_work(self):
        _record, _facts, view = self.initial(two=True)
        first, second = gaps(view)
        self.assertEqual(first["activity_id"], second["activity_id"])
        question = "Please explain these medicine instructions."
        one = self.post(first, message=question).json()
        again = self.post(first, message=question).json()
        two = self.post(second, message=question).json()
        self.assertTrue(one["created"])
        self.assertFalse(again["created"])
        self.assertTrue(two["created"])
        self.assertNotEqual(one["request"]["request_id"], two["request"]["request_id"])
        plain = self.client.post("/api/patients/patient/contacts", json={
            "route_id": "health-centre-nurse", "activity_id": first["activity_id"], "message": question})
        self.assertEqual(plain.status_code, 200, plain.text)
        self.assertTrue(plain.json()["created"])
        self.assertIsNone(plain.json()["request"]["medication_context"])
        self.assertEqual(len(self.store.contact_requests("patient")), 3)

    def test_pending_correction_preserves_published_question_and_published_correction_rejects_old_form(self):
        _record, _facts, before = self.initial()
        original = gaps(before)[0]
        corrected = self.corrected(publish=False)
        revised = gaps(corrected)[0]
        self.assertEqual(self.post(original).status_code, 200)
        self.assertEqual(self.post(revised).status_code, 409)
        self.store.save_view("patient", self.store.revision("patient"), corrected)
        self.assertEqual(self.post(original).status_code, 409)
        response = self.post(revised)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["created"], "同一说明的新版本应保留为独立问题")

    def test_completed_correction_rejects_old_gap_even_if_saved_summary_is_stale(self):
        _record, _facts, before = self.initial()
        original = gaps(before)[0]
        complete = self.corrected(complete=True, publish=False)
        self.assertEqual(gaps(complete), [])
        complete["patient_summary"] = deepcopy(before["patient_summary"])
        self.store.save_view("patient", self.store.revision("patient"), complete)
        response = self.post(original)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.store.contact_requests("patient"), [])

    def test_forged_saved_summary_cannot_change_the_question_context(self):
        _record, _facts, view = self.initial()
        original = deepcopy(gaps(view)[0])
        tampered = gaps(view)[0]["question_context"]
        tampered.update(patient_title="Unrelated treatment", recorded_at="1900-01-01",
                        missing_fields=["invented_field"], source_keys=["another-patients-record"])
        self.store.save_view("patient", self.store.revision("patient"), view)
        response = self.post(original)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["request"]["medication_context"], original["question_context"])

    def test_note_outside_current_published_source_set_cannot_receive_a_question(self):
        _record, _facts, view = self.initial()
        original = deepcopy(gaps(view)[0])
        view["source_state"]["current_keys"] = [self.route_source.key]
        view["source_documents"].pop("medicine-v1")
        for track in view["tracks"]:
            for activity in track["activities"]:
                activity["facts"] = [fact for fact in activity["facts"] if fact["source_key"] != "medicine-v1"]
        self.store.save_view("patient", self.store.revision("patient"), view)
        response = self.post(original)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.store.contact_requests("patient"), [])

    def test_care_end_rejects_old_question_but_retains_original_note_as_history(self):
        # 用药相关居家护理说明可有明确的结束关联；不能把护理结束当成所有药物停药。
        record, facts, before = self.initial(activity_type="care")
        original = gaps(before)[0]
        end_text = "This temporary symptom-relief instruction has ended."
        ending = source("end", record="care-end", text=end_text, authoredAt=LATER, clinicalTime=LATER,
            links=[{"relation": "ends-instruction", "recordKey": record.key, "targetText": MISSING}])
        self.ingest(ending)
        transition = medicine_fact(ending, identifier="care-end", text=end_text, fact_type="care_transition",
            activity_type="care", activity_name="Temporary care ended", explicit_id="care-end", status="completed",
            patient_action=False, responsible_party="care_team", instruction_scope=None, source_links=ending.links,
            scope_transition={"kind": "scope_ended", "scope_kind": "episode", "reference_id": "episode-respiratory",
                              "text": end_text, "evidence_quotes": [end_text]})
        after = self.view([record, ending], [*facts, transition])
        self.assertEqual(gaps(after), [])
        retained = [fact for track in after["tracks"] for activity in track["activities"] for fact in activity["facts"]]
        self.assertTrue(any(fact["fact_id"] == "medicine-a" and fact["text"] == MISSING for fact in retained))
        self.assertEqual(self.post(original).status_code, 409)

    def test_unrelated_new_appointment_does_not_expire_the_question(self):
        record, facts, before = self.initial()
        original = gaps(before)[0]
        appointment = source("appointment", record="appointment", text="A separate review is booked for 10 February at 10:00.")
        self.ingest(appointment)
        booking = medicine_fact(appointment, identifier="appointment", fact_type="appointment", activity_type="contact",
            activity_name="Separate review", explicit_id="separate-appointment", status="booked", patient_action=False,
            responsible_party="care_team", instruction_scope=None, scheduled_start="2026-02-10T10:00:00+02:00")
        after = self.view([record, appointment], [*facts, booking], version=before["version"] + 1)
        self.assertEqual(gaps(after)[0]["question_context"]["gap_revision"], original["question_context"]["gap_revision"])
        response = self.post(original)
        self.assertEqual(response.status_code, 200, response.text)

    def test_another_complete_prescription_does_not_resolve_the_original_missing_note(self):
        record, facts, before = self.initial()
        original = gaps(before)[0]
        text = "For symptom relief, use Recorded medicine 5 mg by mouth once daily until 6 February."
        other = source("separate-prescription", record="separate-prescription", text=text)
        self.ingest(other)
        prescription = medicine_fact(other, identifier="separate-prescription", explicit_id="separate-prescription",
            details=[{"name": "medication", "value": "Recorded medicine", "evidence_quote": text},
                     {"name": "dose", "value": "5 mg", "evidence_quote": text}])
        after = self.view([record, other], [*facts, prescription])
        self.assertEqual(len(gaps(after)), 1)
        self.assertEqual(gaps(after)[0]["question_context"], original["question_context"])
        self.assertEqual(self.post(original).status_code, 200)

    def independent_clarification(self):
        """两份旧说明由独立 create 来源逐条替代，休息饮水是另一项事实。"""
        rest_text = "Rest and drink fluids."
        first = source(text=MISSING + " " + rest_text)
        recap = source("medicine-recap-v1", record="medicine-recap", text=MISSING,
            authoredAt="2026-02-04T12:15:00+02:00", clinicalTime="2026-02-04T12:15:00+02:00",
            authorRole="nurse")
        self.ingest(first)
        self.ingest(recap)
        old_facts = [medicine_fact(first, text=MISSING, explicit_id="original-medicine-instruction"),
            medicine_fact(first, identifier="rest-fluids", text=rest_text, activity_type="care",
                activity_name="Rest and fluids", explicit_id="rest-fluids", scope="ongoing"),
            medicine_fact(recap, identifier="medicine-recap", text=MISSING,
                explicit_id="recap-medicine-instruction")]
        before = self.view([first, recap], old_facts)
        self.assertEqual(len(gaps(before)), 2)
        new_text = "Paracetamol 500 mg tablets: take one tablet by mouth only if needed for fever or pain, at least 4 hours apart."
        links = [{"relation":"replaces-instruction", "recordKey":record.key,
            "targetSystemId":record.identity.systemId, "targetSourcePatientId":record.identity.sourcePatientId,
            "targetRecordId":record.identity.recordId, "revisionId":record.revisionId,
            "targetText":MISSING, "targetObject":"symptom-relief medicine",
            "replacementQuote":new_text, "replacementObject":"Paracetamol"}
            for record in (first, recap)]
        clarification = source("medicine-clarification-v1", record="medicine-clarification", text=new_text,
            authoredAt=LATER, clinicalTime=LATER, links=links)
        new_fact = medicine_fact(clarification, identifier="clarified-medicine",
            activity_name="Paracetamol instructions", explicit_id="clarified-medicine",
            instruction_scope={"kind":"time_window", "text":new_text, "evidence_quotes":[new_text],
                "starts_at":LATER, "ends_at":"2026-02-06T23:59:00+02:00"},
            source_links=clarification.links, details=[
                {"name":"medication", "value":"Paracetamol", "evidence_quote":new_text},
                {"name":"dose", "value":"500 mg", "evidence_quote":new_text}])
        return first, recap, old_facts, before, clarification, new_fact

    def test_independent_create_clarification_replaces_two_precise_notes_only_after_publication(self):
        first, recap, old_facts, before, clarification, new_fact = self.independent_clarification()
        original_gaps = deepcopy(gaps(before))
        # 已发送问题是产品记录，后面的医疗澄清不能改写它的背景。
        first_response = self.post(original_gaps[0])
        self.assertEqual(first_response.status_code, 200, first_response.text)
        sent = first_response.json()["request"]
        self.assertEqual(clarification.operation, "create")
        self.assertNotIn(clarification.identity.token(), {first.identity.token(), recap.identity.token()})
        self.assertEqual(len(clarification.links), 2)
        self.ingest(clarification)
        proposed = self.view([first, recap, clarification], [*old_facts, new_fact],
            publish=False, previous=before)
        self.assertEqual(gaps(proposed), [])
        published_before = self.client.get("/api/patients/patient/pathway").json()
        self.assertEqual({gap["question_context"]["gap_id"] for gap in gaps(published_before)},
            {gap["question_context"]["gap_id"] for gap in original_gaps})
        for gap in original_gaps:
            response = self.post(gap)
            self.assertEqual(response.status_code, 200, response.text)
        self.store.save_view("patient", self.store.revision("patient"), proposed)
        published = self.client.get("/api/patients/patient/pathway").json()
        self.assertEqual(gaps(published), [])
        for gap in original_gaps:
            response = self.post(gap)
            self.assertEqual(response.status_code, 409, response.text)
            self.assertIn("medicine note", response.json()["detail"])
        today = published["patient_summary"]["today"]
        self.assertTrue(any("rest-fluids" in item.get("fact_ids", []) for item in today))
        self.assertTrue(any("clarified-medicine" in item.get("fact_ids", []) for item in today))
        self.assertIn("Paracetamol", json.dumps(today, ensure_ascii=False))
        self.assertIn("500 mg", json.dumps(today, ensure_ascii=False))
        states = {fact["fact_id"]:activity["instruction_applicability"].get(fact["fact_id"])
            for track in published["tracks"] for activity in track["activities"] for fact in activity["facts"]}
        for identifier in ("medicine-a", "medicine-recap"):
            self.assertEqual(states[identifier]["reason"], "recorded_instruction_replaced")
            self.assertEqual(states[identifier]["replacement_fact_ids"], ["clarified-medicine"])
            self.assertEqual(states[identifier]["replacement_source_keys"], [clarification.key])
        self.assertEqual(states["rest-fluids"]["state"], "current")
        facts = {fact["fact_id"]:fact for track in published["tracks"]
            for activity in track["activities"] for fact in activity["facts"]}
        for identifier in ("medicine-a", "medicine-recap"):
            self.assertEqual(facts[identifier]["status"], "active", "替代说明不是停药或患者已完成")
            self.assertEqual(facts[identifier]["text"], MISSING)
        self.assertEqual(facts["clarified-medicine"]["source_key"], clarification.key)
        for detail in facts["clarified-medicine"]["details"]:
            self.assertIn(detail["value"], clarification.sourcePayload["content"])
            self.assertEqual(detail["evidence_quote"], clarification.sourcePayload["content"])
        requests = self.client.get("/api/patients/patient/contacts").json()["requests"]
        retained = next(item for item in requests if item["request_id"] == sent["request_id"])
        self.assertEqual(retained["medication_context"], sent["medication_context"])
        self.assertEqual(retained["message"], sent["message"])
        self.assertEqual(self.store.get_calls(), [])

    def test_retracting_the_precise_clarification_revision_restores_old_unknown_notes_after_publication(self):
        first, recap, old_facts, before, clarification, new_fact = self.independent_clarification()
        original_gaps = deepcopy(gaps(before))
        sent = self.post(original_gaps[0]).json()["request"]
        self.ingest(clarification)
        replaced = self.view([first, recap, clarification], [*old_facts, new_fact], previous=before)
        self.assertEqual(gaps(replaced), [])
        withdrawal = source("medicine-clarification-v2", record="medicine-clarification", revision="v2",
            predecessorRevisionId="v1", operation="retract", text="The clarification source version v1 was withdrawn.",
            authoredAt="2026-02-04T13:00:00+02:00", clinicalTime="2026-02-04T13:00:00+02:00")
        self.ingest(withdrawal)
        restored = self.view([first, recap, withdrawal], old_facts, publish=False, previous=replaced)
        self.assertEqual(len(gaps(restored)), 2)
        # 撤回仍待审时，患者不得提前退回旧未知说明。
        self.assertEqual(gaps(self.client.get("/api/patients/patient/pathway").json()), [])
        self.assertEqual(self.post(original_gaps[0]).status_code, 409)
        self.store.save_view("patient", self.store.revision("patient"), restored)
        published = self.client.get("/api/patients/patient/pathway").json()
        self.assertEqual({gap["question_context"]["gap_id"] for gap in gaps(published)},
            {gap["question_context"]["gap_id"] for gap in original_gaps})
        for gap in gaps(published):
            self.assertEqual(gap["question_context"]["missing_fields"], ["medicine_name", "dose"])
            self.assertEqual(gap["question_context"]["scope"], "unknown")
            response = self.post(gap)
            self.assertEqual(response.status_code, 200, response.text)
        states = {fact["fact_id"]:activity["instruction_applicability"].get(fact["fact_id"])
            for track in published["tracks"] for activity in track["activities"] for fact in activity["facts"]}
        for identifier in ("medicine-a", "medicine-recap"):
            self.assertEqual(states[identifier]["state"], "unknown")
            self.assertNotIn("replacement_fact_ids", states[identifier])
        self.assertEqual(states["rest-fluids"]["state"], "current")
        today = published["patient_summary"]["today"]
        self.assertTrue(any("rest-fluids" in item.get("fact_ids", []) for item in today))
        self.assertFalse(any("clarified-medicine" in item.get("fact_ids", []) for item in today))
        requests = self.client.get("/api/patients/patient/contacts").json()["requests"]
        retained = next(item for item in requests if item["request_id"] == sent["request_id"])
        self.assertEqual(retained["medication_context"], sent["medication_context"])
        self.assertEqual(retained["message"], sent["message"])
        self.assertEqual(self.store.get_calls(), [])

    def test_withdrawn_route_rejects_question_without_switching_service(self):
        record, facts, before = self.initial()
        original = gaps(before)[0]
        withdrawn = source("callback-v2", record="callback", revision="v2", predecessorRevisionId="v1",
            operation="correct", authorRole="nurse", text="The health centre nurse-callback action is no longer available.")
        self.ingest(withdrawn)
        self.view([record], facts, route=withdrawn)
        self.assertEqual(self.post(original).status_code, 409)
        self.assertEqual(self.store.contact_requests("patient"), [])

    def test_save_rechecks_the_current_revision_inside_the_transaction(self):
        _record, _facts, before = self.initial()
        gap = gaps(before)[0]
        context = gap["question_context"]
        route = validate_contact_request(before, self.store.source_history("patient"), "health-centre-nurse",
            gap["activity_id"], medication_gap_id=context["gap_id"], medication_gap_revision=context["gap_revision"])
        self.corrected()
        with self.assertRaisesRegex(ValueError, "medicine note.*changed|medicine note.*available"):
            self.store.create_contact_request("patient", route, gap["activity_id"], gap["question_message"])
        self.assertEqual(self.store.contact_requests("patient"), [])

    def test_save_rechecks_withdrawn_route_inside_the_transaction(self):
        record, facts, before = self.initial()
        gap = gaps(before)[0]
        context = gap["question_context"]
        route = validate_contact_request(before, self.store.source_history("patient"), "health-centre-nurse",
            gap["activity_id"], medication_gap_id=context["gap_id"], medication_gap_revision=context["gap_revision"])
        withdrawn = source("callback-v2", record="callback", revision="v2", predecessorRevisionId="v1",
            operation="correct", authorRole="nurse", text="Do not use the health centre nurse-callback action.")
        self.ingest(withdrawn)
        self.view([record], facts, route=withdrawn)
        with self.assertRaisesRegex(ValueError, "contact option.*not available"):
            self.store.create_contact_request("patient", route, gap["activity_id"], gap["question_message"])
        self.assertEqual(self.store.contact_requests("patient"), [])

    def test_invalid_activity_foreign_gap_version_and_client_context_are_rejected(self):
        _record, _facts, view = self.initial()
        gap = gaps(view)[0]
        for extra in [{"activity_id": None}, {"activity_id": "another-step"},
                      {"medication_gap_id": "another-patients-gap"}, {"medication_gap_revision": "old-version"}]:
            with self.subTest(extra=extra):
                self.assertEqual(self.post(gap, **extra).status_code, 409)
        response = self.post(gap, medication_context={"patient_title": "Client replacement", "missing_fields": []})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.store.contact_requests("patient"), [])

    def test_cannot_mix_report_question_and_medicine_question(self):
        _record, _facts, view = self.initial()
        gap = gaps(view)[0]
        response = self.post(gap, report_id="some-report", report_revision="v1")
        self.assertEqual(response.status_code, 409)
        self.assertIn("one report or medicine note", response.json()["detail"])
        response = self.client.post("/api/patients/patient/contacts", json={
            "route_id": "health-centre-nurse", "activity_id": gap["activity_id"],
            "medication_gap_revision": "a-version-with-no-note", "message": "Question"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.store.contact_requests("patient"), [])

    def test_dose_only_gap_does_not_ask_for_a_known_medicine_name(self):
        text = "Use symptom-relief medicine as discussed. The dose is not recorded."
        record = source(text=text)
        self.ingest(record)
        detail = {"name": "medication", "value": "Recorded medicine", "evidence_quote": text}
        view = self.view([record], [medicine_fact(record, details=[detail])])
        gap = gaps(view)[0]
        self.assertEqual(gap["missing_fields"], ["dose"])
        self.assertNotIn("medicine name", gap["question_message"])
        response = self.post(gap)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["request"]["medication_context"]["missing_fields"], ["dose"])

    def test_current_scope_and_unclear_scope_both_get_source_backed_questions(self):
        _record, _facts, view = self.initial(scope="ongoing")
        self.assertTrue(view["patient_summary"]["current_information_gaps"])
        gap = gaps(view)[0]
        self.assertNotIn("unclear", gap["question_message"])
        response = self.post(gap)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["request"]["medication_context"]["scope"], "current")

    def test_handled_request_does_not_solve_the_medical_gap_or_change_published_facts(self):
        _record, _facts, view = self.initial()
        request = self.post(gaps(view)[0]).json()["request"]
        before = self.store.published_view("patient")
        response = self.client.post(f"/api/patients/patient/contacts/{request['request_id']}/complete")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["request"]["status"], "handled")
        self.assertEqual(self.store.published_view("patient"), before)
        self.assertEqual(len(gaps(add_care_steps(deepcopy(before)))), 1)
        self.assertEqual(response.json()["request"]["medication_context"], request["medication_context"])


class MedicationQuestionMigrationTests(unittest.TestCase):
    def test_old_report_and_plain_requests_migrate_without_losing_their_context(self):
        with TemporaryDirectory(prefix="pathway-medication-migration-") as temp:
            path = Path(temp) / "old.sqlite3"
            report = {"report_id": "report-one", "report_revision": "v1", "patient_title": "Old report"}
            with sqlite3.connect(path) as db:
                db.execute("""CREATE TABLE patient_contact_requests (
                    request_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL, route_id TEXT NOT NULL,
                    service_name TEXT NOT NULL, activity_id TEXT, message TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'requested', source_keys_json TEXT NOT NULL,
                    report_context_json TEXT, created_at TEXT NOT NULL, handled_at TEXT)""")
                for identifier, context in [("plain", None), ("report", report)]:
                    db.execute("INSERT INTO patient_contact_requests VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                        identifier, "patient", "health-centre-nurse", "Nurse", "sample", "My original question",
                        "requested", json.dumps(["callback-v1"]), json.dumps(context) if context else None, WHEN, None))
            db.close()
            store = Store(path)
            try:
                saved = {row["request_id"]: row for row in store.contact_requests("patient")}
                self.assertEqual(saved["report"]["report_context"], report)
                self.assertIsNone(saved["plain"]["report_context"])
                for request in saved.values():
                    self.assertIsNone(request["medication_context"])
                    self.assertEqual(request["message"], "My original question")
                    self.assertEqual(request["source_keys"], ["callback-v1"])
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
