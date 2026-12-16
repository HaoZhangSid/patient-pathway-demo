import asyncio
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from pathway_generator.cases import load_cases, _check_boundary
from pathway_generator.config import Settings
from pathway_generator.extraction import (Extractor, ExtractionError, validate_extraction, source_material,
    structured_extraction, prepare_extraction, apply_preparation_segmentation,
    validate_unstructured_patient_roles)
from pathway_generator.models import (Extraction, Fact, IngestRequest, InstructionScope,
    SourceEnvelope, PreparationSegment, PreparationSegmentation)
from pathway_generator.report_event_extraction import ReportEventBatch, ReportEventItem
from pathway_generator.service import GeneratorService, _needs_preparation_resegmentation
from pathway_generator.store import Store


def settings(): return Settings("https://example.invalid/v1", "test-secret-value", "gpt-6.1-sol", Path(":memory:"))
def source(key="report", revision="r1", predecessor=None, operation="create", content="MRI performed. No bone infection seen."):
    return SourceEnvelope(key=key, identity={"systemId":"hospital","sourcePatientId":"local","recordId":"MRI-1"},
        revisionId=revision, predecessorRevisionId=predecessor, operation=operation,
        organizationId="hospital", unitId="radiology", authorRole="radiologist",
        authoredAt="2026-05-01T10:00:00+03:00",clinicalTime="2026-05-01T09:00:00+03:00",sourcePayload={"content":content})
def result(src):
    return Extraction(document_kind="Report",title="Foot MRI",facts=[Fact(fact_type="result",activity_type="test",activity_name="Foot MRI",care_track="foot",
        phase="investigation",status="final",text=src.sourcePayload["content"],evidence_quotes=[src.sourcePayload["content"]])])
def request(srcs,delivery="d1"):
    return IngestRequest(patient_id="p",delivery_id=delivery,received_at="2026-05-01T10:30:00+03:00",records=srcs,
        patient_bindings=[{"systemId":"hospital","sourcePatientId":"local","patientId":"p"}])
def facts(view): return [f for t in view["tracks"] for a in t["activities"] for f in a["facts"]]


class FakeExtractor:
    def __init__(self): self.calls=[];self.fail=set();self.entered=asyncio.Event();self.release=None
    async def extract(self, src, patient_id=None):
        self.calls.append(src.key); self.entered.set()
        if self.release: await self.release.wait()
        if src.key in self.fail: raise RuntimeError("failed " + src.key)
        return result(src), {"mode":"model","cache_hit":False}
    async def close(self): pass


class ArrangementRefreshExtractor(FakeExtractor):
    def __init__(self):
        super().__init__()
        self.contract_key = "preparation-contract-old"
        self.fail_refresh = False

    def cache_key(self, src):
        return self.contract_key

    async def extract(self, src, patient_id=None):
        self.calls.append(src.key)
        self.entered.set()
        if src.key == "booking":
            extraction = structured_extraction(src)
            if self.calls.count("booking") == 1:
                # Mimic the legacy approved whole-paragraph task.
                preparation = next(f for f in extraction.facts if f.fact_type == "instruction")
                preparation.patient_use = None
                preparation.patient_action = True
            else:
                if self.fail_refresh:
                    raise RuntimeError("preparation classification unavailable")
                original = src.sourcePayload["preparation"]
                nurse = "The wound-care service changes the dressing daily."
                patient = "Do not soak the wound."
                split = original.index(patient)
                segmentation = PreparationSegmentation(segments=[
                    PreparationSegment(evidence_quote=original[:split],
                                       responsible_party="care_team",
                                       use="detail"),
                    PreparationSegment(evidence_quote=original[split:],
                                       responsible_party="patient",
                                       use="action"),
                ])
                extraction = apply_preparation_segmentation(extraction, src, segmentation)
            return extraction, {"mode": "structured_source", "cache_key": self.contract_key}
        if src.key in self.fail:
            raise RuntimeError("failed " + src.key)
        return result(src), {"mode": "model", "cache_key": self.contract_key}


def arrangement_source():
    preparation = "Dressing plan: The wound-care service changes the dressing daily. Do not soak the wound."
    return SourceEnvelope(
        key="booking",
        identity={"systemId": "hospital", "sourcePatientId": "local", "recordId": "wound-review"},
        revisionId="r1", operation="create", organizationId="hospital", unitId="wound-clinic",
        authorRole="nurse", authoredAt="2026-05-01T10:00:00+03:00",
        clinicalTime="2026-05-01T10:00:00+03:00",
        sourcePayload={"recordType": "HospitalArrangement", "kind": "appointment", "status": "accepted",
            "arrangementId": "wound-review-1", "scheduledStart": "2026-05-10T10:00:00+03:00",
            "content": preparation, "preparation": preparation},
    )


class ScopeWarningExtractor(FakeExtractor):
    async def extract(self, src, patient_id=None):
        self.calls.append(src.key)
        return result(src), {"scope_metadata_warnings": [
            {"fact_index": 0, "field": "instruction_scope", "message": "unverified"}]}


class ExtractionTests(unittest.TestCase):
    def test_invented_evidence_rejected(self):
        src=source();value=result(src);value.facts[0].evidence_quotes=["MRI showed severe bone infection."]
        with self.assertRaisesRegex(ValueError,"Evidence quote absent"): validate_extraction(value,src)

    def test_case_only_quote_mismatch_is_normalized_to_exact_source(self):
        src=source(content="The district nurse reconciled the unchanged plan.")
        value=result(src)
        value.facts[0].evidence_quotes=["the district nurse reconciled the unchanged plan."]
        validated=validate_extraction(value,src)
        self.assertEqual(validated.facts[0].evidence_quotes,[src.sourcePayload["content"]])

    def test_supported_date_precision_not_expanded(self):
        src=source(content="Review in September 2026.");value=result(src);value.facts[0].scheduled_start="2026-09"
        self.assertEqual(validate_extraction(value,src).facts[0].scheduled_start,"2026-09")
        value.facts[0].scheduled_start="next month"
        with self.assertRaises(ValueError): validate_extraction(value,src)

    def test_model_material_has_no_authored_answers(self):
        cases=load_cases();self.assertEqual(set(cases), {'influenza', 'type1-diabetes'})
        for case in cases.values():
            self.assertTrue(case.records)
            for src in case.records.values(): _check_boundary(source_material(src))
        with self.assertRaises(ValueError): _check_boundary({"expectedPathway":{"ready":True}})

    def test_booking_keeps_preparation_and_planned_actual_distinction(self):
        case=load_cases()["influenza"]
        planned=structured_extraction(case.records["arr-flu-physician-original"])
        preparation = next(f for f in planned.facts if f.fact_type == "instruction")
        self.assertFalse(preparation.patient_action)
        self.assertEqual(preparation.patient_use, "source_only")
        self.assertTrue(all(f.performed_start is None for f in planned.facts))
        completed=structured_extraction(case.records["arr-flu-physician-fulfilled"])
        self.assertTrue(all(f.status=="completed" and not f.patient_action for f in completed.facts))

    def test_explicit_clinical_fields_survive_model_omission(self):
        src=source(content="The physician reviewed the report.")
        src.sourcePayload.update(currentAssessment="Cause not yet confirmed",newMedicationOrdered=False)
        value=result(src);prepared=prepare_extraction(value,src)
        fields={d.name:d.value for d in prepared.facts[0].details}
        self.assertEqual(fields['current Assessment'],'Cause not yet confirmed')
        self.assertEqual(fields['new Medication Ordered'],'false')
        self.assertFalse(value.facts[0].details,'Raw model answer must remain auditable')

    def test_editorial_absence_claim_uses_exact_source_wording(self):
        src=source(content="For questions, request the nurse callback through this care record.")
        value=result(src);value.facts[0].text="Request a nurse callback; the specific action is not stated."
        self.assertEqual(prepare_extraction(value,src).facts[0].text,src.sourcePayload['content'])

    def test_care_team_responsibility_is_not_a_patient_task(self):
        src=source(content="The anaesthetist is responsible during anaesthesia; the patient does not operate the pump.")
        value=result(src);value.facts[0].patient_action=True
        self.assertFalse(prepare_extraction(value,src).facts[0].patient_action)

    def test_unstructured_action_role_must_match_the_person_doing_it(self):
        team_action = Fact(fact_type="appointment", activity_type="contact", activity_name="Assessment",
            care_track="general", phase="assessment", status="booked", text="The nurse booked an assessment.",
            evidence_quotes=["The nurse booked an assessment."], patient_action=True,
            responsible_party="care_team", responsibility_text="The nurse booked an assessment.")
        self.assertRaisesRegex(ValueError, "patient_action requires responsible_party='patient'",
            validate_unstructured_patient_roles,
            Extraction(document_kind="Note", title="Assessment", facts=[team_action]))

        unreviewed_patient_use = team_action.model_copy(update={
            "patient_action": False, "patient_use": "action"})
        self.assertRaisesRegex(ValueError, "patient_use is reserved for reviewed structured preparation",
            validate_unstructured_patient_roles,
            Extraction(document_kind="Note", title="Assessment", facts=[unreviewed_patient_use]))

        misplaced_arrival_time = team_action.model_copy(update={
            "patient_action": False, "arrival_time": "2026-05-21T09:50:00+03:00"})
        self.assertRaisesRegex(ValueError, "arrival_time belongs to the patient's arrival instruction",
            validate_unstructured_patient_roles,
            Extraction(document_kind="Note", title="Assessment", facts=[misplaced_arrival_time]))

    def test_prohibitive_instruction_is_not_a_negated_fact_or_episode_wide_plan(self):
        text="Do not soak the wound."
        src=source(content="Home plan:\n" + text)
        src.sourcePayload["conditionEpisodeId"]="episode-foot-1"
        row=Fact(fact_type="instruction",activity_type="care",activity_name="Wound care",care_track="foot",
            phase="treatment",status="active",text=text,evidence_quotes=[text],patient_action=True,
            responsible_party="patient",responsibility_text=text,is_negated=True,
            instruction_scope=InstructionScope(kind="unknown",text=text,evidence_quotes=[text]))
        value=Extraction(document_kind="Discharge instructions",title="Wound care",facts=[row])

        prepared=prepare_extraction(validate_extraction(value,src),src).facts[0]

        self.assertFalse(prepared.is_negated)
        self.assertEqual(prepared.instruction_scope.kind,"unknown")

    def test_negated_result_remains_negated(self):
        text="No bone infection was seen."
        src=source(content=text)
        row=Fact(fact_type="result",activity_type="test",activity_name="MRI finding",care_track="foot",
            phase="investigation",status="final",text=text,evidence_quotes=[text],is_negated=True)
        value=Extraction(document_kind="Report",title="MRI",facts=[row])
        self.assertTrue(validate_extraction(value,src).facts[0].is_negated)

    def test_shared_booking_message_keeps_clinic_separate_from_sampling(self):
        case=load_cases()['type1-diabetes']
        lab=structured_extraction(case.records['arr-t1d-annual-labs-original']).facts[0]
        clinic=structured_extraction(case.records['arr-t1d-annual-review-original']).facts[0]
        self.assertEqual(lab.activity_type,'test');self.assertEqual(clinic.activity_type,'contact')
        self.assertNotEqual(lab.activity_name,clinic.activity_name)

    def test_source_clinical_date_precision_is_preserved_and_invalid_dates_rejected(self):
        data=source().model_dump()
        for value in ['2026','2026-09','2026-09-12','2026-09-12T08:00:00Z']:
            data['clinicalTime']=value
            self.assertEqual(SourceEnvelope.model_validate(data).clinicalTime,value)
        for value in ['2026-02-30','2026-09-12T08:00:00','yesterday']:
            data['clinicalTime']=value
            with self.assertRaises(ValueError):SourceEnvelope.model_validate(data)


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store=Store(":memory:");self.extractor=FakeExtractor();self.service=GeneratorService(settings(),self.store,self.extractor)
    async def asyncTearDown(self): await self.service.close()

    async def _legacy_preparation_service(self):
        store = Store(":memory:")
        extractor = ArrangementRefreshExtractor()
        service = GeneratorService(settings(), store, extractor)
        self.addAsyncCleanup(service.close)
        return service, store, extractor

    async def test_multiple_preparation_calls_are_counted_once_without_recounting_nested_phases(self):
        async def extract(src, patient_id=None):
            return result(src), {"mode": "model", "cache_hit": False, "model_calls": 4,
                "prompt_tokens": 40, "completion_tokens": 8,
                "preparation_segmentation": {"model_calls": 4, "calls": [
                    {"mode": "preparation_segmentation", "model_calls": 1},
                    {"mode": "preparation_semantic_review", "model_calls": 1},
                    {"mode": "preparation_segmentation", "model_calls": 1},
                    {"mode": "preparation_semantic_review", "model_calls": 1}]},
                "report_events": {"model_calls": 1, "prompt_tokens": 10, "completion_tokens": 2}}

        async def enrich(value, src, patient_id=None):
            return value, {"model_calls": 2, "prompt_tokens": 20, "completion_tokens": 4}

        async def close():
            pass

        self.extractor.extract = extract
        self.service.wording = SimpleNamespace(enrich=enrich, close=close)
        event_usage = [
            {"event_id": "event-1", "status": "completed", "model_calls": 1,
             "prompt_tokens": 7, "completion_tokens": 2},
            {"event_id": "event-2", "status": "completed", "shared_inflight": True,
             "model_calls": 0, "prompt_tokens": 7, "completion_tokens": 2},
        ]
        with patch("pathway_generator.service.build_patient_content_candidate",
                   new=AsyncMock(return_value=({"draft": True}, event_usage))):
            outcome = await self.service.ingest(request([source()]))
        self.assertEqual(outcome["metrics"]["model_calls"], 8)
        self.assertEqual(outcome["metrics"]["prompt_tokens"], 77)
        self.assertEqual(outcome["metrics"]["completion_tokens"], 16)
        self.assertEqual(outcome["metrics"]["wording"]["model_calls"], 2)
        self.assertEqual(outcome["metrics"]["report_events"]["model_calls"], 1)
        self.assertEqual(outcome["pathway"]["generation"]["event_wording"]["model_calls"], 1)
        self.assertEqual(outcome["pathway"]["generation"]["event_wording"]["prompt_tokens"], 7)
        self.assertEqual(outcome["pathway"]["generation"]["event_wording"]["completion_tokens"], 2)
        self.assertEqual(outcome["pathway"]["generation"]["model_calls"], 8)

    async def test_source_usage_keeps_legacy_single_call_and_excludes_cache_and_structured_reads(self):
        usage = {
            "legacy": {"mode": "model", "cache_hit": False, "prompt_tokens": 6, "completion_tokens": 2},
            "cached": {"mode": "model", "cache_hit": True, "model_calls": 4, "prompt_tokens": 900, "completion_tokens": 300},
            "structured": {"mode": "structured_source", "cache_hit": False, "prompt_tokens": 9, "completion_tokens": 3},
            "explicit-zero": {"mode": "model", "cache_hit": False, "model_calls": 0, "prompt_tokens": 12, "completion_tokens": 4},
        }

        async def extract(src, patient_id=None):
            return result(src), deepcopy(usage[src.key])

        self.extractor.extract = extract
        sources = [source(key) for key in usage]
        for src in sources:
            src.identity.recordId = src.key
        outcome = await self.service.ingest(request(sources))
        self.assertEqual(outcome["metrics"]["model_calls"], 1)
        self.assertEqual(outcome["metrics"]["cache_hits"], 1)
        self.assertEqual(outcome["metrics"]["prompt_tokens"], 6)
        self.assertEqual(outcome["metrics"]["completion_tokens"], 2)

    async def test_failed_preparation_usage_is_returned_without_changing_confirmed_pathway(self):
        await self.service.ingest(request([source()]))
        before = deepcopy(self.store.published_view("p"))

        async def extract(src, patient_id=None):
            error = ExtractionError("Preparation classification failed after two attempts")
            error.metrics = {"mode": "model", "cache_hit": False, "model_calls": 4,
                             "prompt_tokens": 80, "completion_tokens": 16}
            raise error

        self.extractor.extract = extract
        update = source("failed-preparation")
        update.identity.recordId = "new-preparation"
        outcome = await self.service.ingest(request([update], "d2"), review=True)
        self.assertEqual(outcome["processing"]["status"], "failed")
        self.assertEqual(outcome["metrics"]["model_calls"], 4)
        self.assertEqual(outcome["metrics"]["prompt_tokens"], 80)
        self.assertEqual(outcome["metrics"]["completion_tokens"], 16)
        self.assertEqual(self.store.published_view("p"), before)
        self.assertIsNone(self.store.pending_proposal("p"))

    async def test_partial_source_failure_is_counted_once_in_reviewable_candidate_usage(self):
        await self.service.ingest(request([source()]))
        before = deepcopy(self.store.published_view("p"))

        async def extract(src, patient_id=None):
            if src.key == "failed-preparation":
                error = ExtractionError("Preparation semantic review failed")
                error.metrics = {"mode": "model", "cache_hit": False, "model_calls": 4,
                                 "prompt_tokens": 80, "completion_tokens": 16}
                raise error
            return result(src), {"mode": "model", "cache_hit": False, "model_calls": 2,
                "prompt_tokens": 20, "completion_tokens": 4,
                "report_events": {"model_calls": 1, "prompt_tokens": 10, "completion_tokens": 2}}

        async def enrich(value, src, patient_id=None):
            return value, {"model_calls": 1, "prompt_tokens": 5, "completion_tokens": 1}

        async def close():
            pass

        self.extractor.extract = extract
        self.service.wording = SimpleNamespace(enrich=enrich, close=close)
        sources = [source("failed-preparation"), source("new-report")]
        for src in sources:
            src.identity.recordId = src.key
        outcome = await self.service.ingest(request(sources, "d2"), review=True)
        self.assertEqual(outcome["processing"]["status"], "reviewable")
        self.assertEqual(outcome["metrics"]["model_calls"], 8)
        self.assertEqual(outcome["metrics"]["prompt_tokens"], 115)
        self.assertEqual(outcome["metrics"]["completion_tokens"], 23)
        self.assertEqual(self.store.published_view("p"), before)
        proposal = self.store.pending_proposal("p")
        self.assertIsNotNone(proposal)
        self.assertNotIn("failed-preparation", {row["source_key"] for row in facts(proposal["view"])})

    async def test_legacy_published_preparation_is_resegmented_into_review_only_candidate(self):
        service, store, extractor = await self._legacy_preparation_service()
        booking = arrangement_source()
        first = await service.ingest(request([booking]), review=False)
        self.assertIsNotNone(first["pathway"])
        published_before = deepcopy(store.published_view("p"))
        old_preparation = next(row for row in facts(published_before)
                               if row["source_key"] == "booking" and row["fact_type"] == "instruction")
        self.assertTrue(old_preparation["patient_action"])
        self.assertIsNone(old_preparation.get("patient_use"))

        extractor.contract_key = "preparation-contract-new"
        new_record = source("new-report", content="The clinic recorded a wound review.")
        new_record.identity.recordId = "new-report"
        second = await service.ingest(request([new_record], "d2"), review=True)

        self.assertEqual(extractor.calls.count("booking"), 2,
                         "the old approved paragraph must not bypass the new preparation contract")
        self.assertEqual(store.published_view("p"), published_before,
                         "resegmentation belongs in the clinician review proposal")
        proposal = store.pending_proposal("p")
        self.assertIsNotNone(proposal)
        refreshed = [row for row in facts(proposal["view"])
                     if row["source_key"] == "booking" and row["fact_type"] == "instruction"]
        self.assertEqual({row.get("patient_use") for row in refreshed}, {"detail", "action"})
        staff = next(row for row in refreshed if row.get("responsible_party") == "care_team")
        patient = next(row for row in refreshed if row.get("responsible_party") == "patient")
        self.assertFalse(staff["patient_action"])
        self.assertTrue(patient["patient_action"])
        self.assertEqual(second["processing"]["status"], "reviewable")

    async def test_failed_legacy_preparation_refresh_blocks_candidate_and_keeps_publication(self):
        service, store, extractor = await self._legacy_preparation_service()
        booking = arrangement_source()
        first = await service.ingest(request([booking]), review=False)
        self.assertIsNotNone(first["pathway"])
        published_before = deepcopy(store.published_view("p"))

        extractor.contract_key = "preparation-contract-new"
        extractor.fail_refresh = True
        new_record = source("new-report", content="The clinic recorded a wound review.")
        new_record.identity.recordId = "new-report"
        outcome = await service.ingest(request([new_record], "d2"), review=True)

        self.assertEqual(extractor.calls.count("booking"), 2)
        self.assertEqual(store.published_view("p"), published_before)
        self.assertIsNone(store.pending_proposal("p"))
        self.assertIsNone(outcome.get("pathway"))
        self.assertEqual(outcome["processing"]["status"], "failed")
        self.assertIn("reclassified", outcome["processing"].get("error", ""))

    async def test_correction_replaces_only_its_source_and_old_view_is_auditable(self):
        first=await self.service.ingest(request([source()]))
        new=source("amended","opaque-next","r1","correct","MRI performed. Amended: finding uncertain.")
        second=await self.service.ingest(request([new],"d2"))
        self.assertEqual({f['source_key'] for f in facts(second['pathway'])},{"amended"})
        self.assertEqual(first['pathway']['version'],1)
        self.assertEqual(len(self.store.view_history('p')),2)

    async def test_retraction_and_read_failure_preserve_unrelated_confirmed_source(self):
        other=source("nursing",content="Dressing changed.").model_copy(deep=True)
        other.identity.recordId="NURSING-2"
        await self.service.ingest(request([source(),other]))
        before=deepcopy(self.store.published_view('p'))
        # 页面或知识版本变化不能重读已批准原版；真正的新修订读取失败时，
        # 撤回无关报告仍只撤回报告，护理保留此前已批准内容。
        signature=self.service.pipeline_signature()
        self.service.pipeline_signature=lambda: signature + '-reread'
        updated_nursing=source("nursing-amended","nursing-r2","r1","correct","New dressing instructions.")
        updated_nursing.identity.recordId="NURSING-2"
        self.extractor.fail.add("nursing-amended")
        self.extractor.release=asyncio.Event();self.extractor.entered.clear()
        withdrawn=source("withdrawn","removed","r1","retract","Wrong-patient report withdrawn.")
        task=asyncio.create_task(self.service.ingest(request([withdrawn,updated_nursing],"d2")))
        await self.extractor.entered.wait()
        self.assertIsNone(self.store.latest_view('p'))
        self.assertEqual(self.store.published_view('p'),before)
        self.assertNotIn("report",{s.key for s in self.store.current_sources('p')})
        self.extractor.release.set();updated=await task
        self.assertEqual({f['source_key'] for f in facts(updated['pathway'])},{'nursing'})
        self.assertEqual(facts(updated['pathway']),[f for f in facts(before) if f['source_key']=='nursing'])
        self.assertIn("extraction_failed",{i['code'] for i in updated['pathway']['issues']})

    async def test_failed_new_source_does_not_remove_valid_current_source(self):
        await self.service.ingest(request([source()]))
        second=source('bad').model_copy(deep=True);second.identity.recordId='new-record'
        self.extractor.fail.add('bad')
        before=deepcopy(self.store.published_view('p'))
        outcome=await self.service.ingest(request([second],'d2'))
        self.assertIsNone(outcome['pathway'])
        self.assertEqual(outcome['processing']['status'],'failed')
        self.assertEqual(self.store.published_view('p'),before)
        self.assertIsNone(self.store.pending_proposal('p'))

    async def test_unverified_scope_is_shown_to_clinician_as_a_record_item(self):
        self.service.extractor=ScopeWarningExtractor()
        view=(await self.service.ingest(request([source()])))['pathway']
        issue=next(item for item in view['issues'] if item['code']=='scope_metadata_unverified')
        self.assertIn('timing or stage',issue['message'])
        self.assertEqual({f['source_key'] for f in facts(view)},{'report'})

    async def test_duplicate_delivery_has_no_model_call_or_new_version(self):
        req=request([source()]);first=await self.service.ingest(req);count=len(self.extractor.calls)
        second=await self.service.ingest(req)
        self.assertTrue(second['receipt']['no_op']);self.assertEqual(len(self.extractor.calls),count)
        self.assertIsNone(second['pathway'])
        self.assertEqual(second['processing']['status'],'no_patient_change')
        self.assertEqual(first['pathway'],self.store.published_view('p'))
        self.assertEqual(len(self.store.view_history('p')),1)

    async def test_reset_waits_for_running_generation(self):
        self.extractor.release=asyncio.Event()
        pending=asyncio.create_task(self.service.ingest(request([source()])))
        await self.extractor.entered.wait()
        reset=asyncio.create_task(self.service.reset('p'))
        await asyncio.sleep(0)
        self.assertFalse(reset.done())
        self.extractor.release.set();await pending;await reset
        self.assertEqual(self.store.revision('p'),0);self.assertIsNone(self.store.latest_view('p'))

    async def test_unmapped_patient_is_not_extracted(self):
        req=request([source()]);req.patient_bindings=[]
        outcome=await self.service.ingest(req)
        self.assertEqual(self.extractor.calls,[])
        self.assertIsNone(outcome['pathway'])
        self.assertIsNone(self.store.published_view('p'))
        self.assertIsNone(self.store.pending_proposal('p'))
        self.assertIn('unmapped_patient',{i['code'] for i in self.store.current_issues('p')})


class ExtractorConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store=Store(':memory:');self.extractor=Extractor(settings(),self.store)
        await self.extractor.client.close()
    async def asyncTearDown(self):
        await self.extractor.close();self.store.close()

    def fake_client(self,parse):
        async def close():pass
        self.extractor.client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)),close=close)

    def response(self,extraction):
        return SimpleNamespace(model='gpt-6.1-sol',usage=SimpleNamespace(model_dump=lambda:{'prompt_tokens':100,'completion_tokens':20}),
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=extraction))])

    async def test_concurrent_duplicate_extractions_share_one_provider_call(self):
        calls=[];event_calls=[]
        async def parse(**kwargs):
            if kwargs["response_format"] is ReportEventBatch:
                event_calls.append(kwargs);await asyncio.sleep(0)
                return self.response(ReportEventBatch(items=[ReportEventItem(fact_index=0)]))
            calls.append(kwargs);await asyncio.sleep(0);return self.response(result(source()))
        self.fake_client(parse)
        values=await asyncio.gather(*(self.extractor.extract(source()) for _ in range(5)))
        self.assertEqual(len(calls),1);self.assertEqual(len(event_calls),1)
        self.assertEqual(len([row for row in self.store.get_calls() if row['mode']=='model']),1)
        self.assertEqual(sum(value[1]['report_events']['model_calls'] for value in values),1)
        self.assertTrue((await self.extractor.extract(source()))[1]['cache_hit'])
        self.assertEqual(len(event_calls),1)

    async def test_failed_evidence_retries_without_caching_unverified_claim(self):
        calls=[];event_calls=[]
        async def parse(**kwargs):
            if kwargs["response_format"] is ReportEventBatch:
                event_calls.append(kwargs)
                return self.response(ReportEventBatch(items=[ReportEventItem(fact_index=0)]))
            calls.append(kwargs);value=result(source())
            if len(calls)==1:value.facts[0].evidence_quotes=['Unsupported source statement']
            return self.response(value)
        self.fake_client(parse)
        value,_=await self.extractor.extract(source())
        self.assertEqual(len(calls),2);self.assertEqual(len(event_calls),1)
        self.assertEqual([r['status'] for r in self.store.get_calls() if r['mode']=='model'],['failed','completed'])
        self.assertNotIn('Unsupported',str(self.store.get_cached(self.extractor.cache_key(source()))))

    async def test_role_contract_retries_mixed_booking_and_arrival_and_refreshes_old_cache(self):
        text = ("The nurse booked the assessment for 21 May 2026 at 10:00 and told the patient to arrive at 09:50 at the health centre.\n"
                "For urgent advice outside those hours use 116117.")
        src = source(content=text)
        src.sourcePayload["encounterId"] = "enc-assessment-1"
        mixed = Fact(fact_type="appointment", activity_type="contact", activity_name="Health centre assessment",
            care_track="general", phase="assessment", status="booked", text=text, evidence_quotes=[text],
            patient_action=True, responsible_party="care_team",
            responsibility_text="The nurse booked the assessment", arrival_time="2026-05-21T09:50:00+03:00")
        booking = Fact(fact_type="appointment", activity_type="contact", activity_name="Health centre assessment",
            care_track="general", phase="assessment", status="booked",
            text="The nurse booked the assessment for 21 May 2026 at 10:00.", evidence_quotes=[text],
            patient_action=False, responsible_party="care_team",
            responsibility_text="The nurse booked the assessment", scheduled_start="2026-05-21T10:00:00+03:00")
        arrival = Fact(fact_type="instruction", activity_type="contact", activity_name="Health centre assessment",
            care_track="general", phase="assessment", status="booked",
            text="Arrive at 09:50 at the health centre.",
            evidence_quotes=["told the patient to arrive at 09:50 at the health centre"],
            patient_action=True, responsible_party="patient",
            responsibility_text="told the patient to arrive at 09:50 at the health centre",
            arrival_time="2026-05-21T09:50:00+03:00")
        urgent_route = Fact(fact_type="instruction", activity_type="contact", activity_name="Urgent advice route",
            care_track="general", phase="assessment", status="conditional",
            text="For urgent advice outside those hours use 116117.",
            evidence_quotes=["For urgent advice outside those hours use 116117."],
            patient_action=True, responsible_party="patient",
            responsibility_text="For urgent advice outside those hours use 116117.")
        corrected = Extraction(document_kind="Phone triage", title="Health centre assessment",
                               facts=[booking, arrival, urgent_route])
        old_key = self.extractor.cache_key(src, prompt_version="source-facts-2.7", schema_version="facts-2.3")
        old_payload = Extraction(document_kind="Phone triage", title="Old role output", facts=[mixed]).model_dump()
        self.store.put_cached(old_key, old_payload, {"status": "completed"})
        calls = []

        async def parse(**kwargs):
            calls.append(kwargs)
            return self.response(mixed if len(calls) == 1 else corrected)

        self.fake_client(parse)
        extraction, metrics = await self.extractor.extract(src, "patient-1")

        self.assertEqual(len(calls), 2)
        self.assertIn("Split any sentence where the care team and patient have separate actions",
                      calls[1]["messages"][-1]["content"])
        self.assertFalse(metrics.get("cache_hit", False))
        self.assertNotIn("legacy_cache_hit", metrics)
        self.assertEqual(self.store.get_cached(old_key)["extraction"], old_payload)
        self.assertTrue(all(fact.patient_use is None for fact in extraction.facts))
        self.assertEqual([fact.responsible_party for fact in extraction.facts],
                         ["care_team", "patient", "patient"])

        from pathway_generator.fact_identity import bind_source_facts
        from pathway_generator.patient_events import build_patient_content_draft
        bound = bind_source_facts(extraction, src, src.authoredAt)
        content = build_patient_content_draft("patient-1", bound, [src], cutoff=src.authoredAt)
        # 预约及到达说明是一项安排；分诊电话里的 116117 求助建议属于这次电话本身。
        self.assertEqual(len(content.events_by_id), 2)
        event = next(event for event in content.events_by_id.values()
                     if any(fact.fact_type == "appointment" for fact in bound if fact.fact_id in event.fact_ids))
        urgent_fact = next(fact for fact in bound if "116117" in fact.text)
        self.assertNotIn(urgent_fact.fact_id, event.fact_ids)
        use_by_fact = {row.fact_id: set(row.uses) for row in content.fact_uses}
        booking_fact = next(fact for fact in bound if fact.fact_type == "appointment")
        patient_actions = [fact for fact in bound if fact.fact_type == "instruction"]
        self.assertEqual(len(patient_actions), 2)
        self.assertIn("detail", use_by_fact[booking_fact.fact_id])
        self.assertNotIn("waiting", use_by_fact[booking_fact.fact_id])
        self.assertTrue(all("action" in use_by_fact[fact.fact_id] for fact in patient_actions))
        self.assertEqual(event.planned_time.value, "2026-05-21T10:00:00+03:00")
        arrival_fact = next(fact for fact in patient_actions if fact.arrival_time)
        self.assertEqual(arrival_fact.arrival_time, "2026-05-21T09:50:00+03:00")
        from pathway_generator.event_wording import build_patient_copy_draft
        copy = build_patient_copy_draft(event, bound, content.fact_uses)
        self.assertTrue(any(arrival_fact.fact_id in action.fact_ids for action in copy.actions))
        self.assertIn(arrival_fact.fact_id, copy.required_slots["arrival_time"].fact_ids)
        self.assertEqual(set(event.fact_ids), {fact.fact_id for fact in bound} - {urgent_fact.fact_id})

    async def test_previous_prompt_cache_is_reused_after_the_care_setting_rule(self):
        # 3.5 只新增护理场所分类规则：3.4 的结果直接复用，不再调用模型。
        from pathway_generator.extraction import SYSTEM_PROMPT
        self.assertIn("fact_type=care_transition when a clinician explicitly states the care", SYSTEM_PROMPT)
        text = "Rest and drink enough fluids."
        src = source(content=text)
        fact = Fact(fact_type="instruction", activity_type="care", activity_name="Home care instructions",
            care_track="respiratory", phase="recovery", status="active", text=text,
            evidence_quotes=[text], patient_action=True, responsible_party="patient", responsibility_text=text)
        old_key = self.extractor.cache_key(src, prompt_version="source-facts-3.4", schema_version="facts-2.3")
        self.store.put_cached(old_key, Extraction(document_kind="Care plan", title="Home care", facts=[fact]).model_dump(),
                              {"status": "completed"})
        calls = []

        async def parse(**kwargs):
            calls.append(kwargs)
            raise AssertionError("the compatible cache should be reused")

        self.fake_client(parse)
        extraction, metrics = await self.extractor.extract(src, "patient-1")
        self.assertEqual(calls, [])
        self.assertTrue(metrics["cache_hit"])
        self.assertTrue(metrics["legacy_cache_hit"])
        self.assertEqual([item.text for item in extraction.facts], [text])

    async def test_role_conflict_in_older_generic_cache_is_reextracted(self):
        text = "The nurse booked the assessment and told the patient to arrive at 09:50."
        src = source(content=text)
        mixed = Fact(fact_type="appointment", activity_type="contact", activity_name="Assessment",
            care_track="general", phase="assessment", status="booked", text=text,
            evidence_quotes=[text], patient_action=True, responsible_party="care_team",
            responsibility_text="The nurse booked the assessment", arrival_time="2026-05-21T09:50:00+03:00")
        corrected = Extraction(document_kind="Phone triage", title="Assessment", facts=[
            Fact(fact_type="appointment", activity_type="contact", activity_name="Assessment",
                 care_track="general", phase="assessment", status="booked",
                 text="The nurse booked the assessment.", evidence_quotes=[text],
                 patient_action=False, responsible_party="care_team",
                 responsibility_text="The nurse booked the assessment"),
            Fact(fact_type="instruction", activity_type="contact", activity_name="Assessment",
                 care_track="general", phase="assessment", status="booked",
                 text="Arrive at 09:50.", evidence_quotes=["told the patient to arrive at 09:50"],
                 patient_action=True, responsible_party="patient",
                 responsibility_text="told the patient to arrive at 09:50",
                 arrival_time="2026-05-21T09:50:00+03:00"),
        ])
        old_key = self.extractor.cache_key(src, prompt_version="source-facts-2.6", schema_version="facts-2.2")
        old_payload = Extraction(document_kind="Phone triage", title="Old role output", facts=[mixed]).model_dump()
        self.store.put_cached(old_key, old_payload, {"status": "completed"})
        calls = []

        async def parse(**kwargs):
            calls.append(kwargs)
            return self.response(mixed if len(calls) == 1 else corrected)

        self.fake_client(parse)
        extraction, metrics = await self.extractor.extract(src, "patient-1")

        self.assertEqual(len(calls), 2)
        self.assertFalse(metrics.get("scope_only", False))
        self.assertFalse(metrics.get("cache_hit", False))
        self.assertEqual(self.store.get_cached(old_key)["extraction"], old_payload)
        self.assertEqual([fact.responsible_party for fact in extraction.facts], ["care_team", "patient"])

    async def test_old_result_classification_cache_is_reextracted_under_the_new_fact_contract(self):
        quote = "The patient denies shortness of breath, chest pain, confusion, and difficulty drinking."
        src = source(content="Telephone triage: " + quote)
        old_result = Fact(fact_type="result", activity_type="test", activity_name="Red-flag symptom screen",
            care_track="respiratory", phase="assessment", status="reported", text=quote,
            evidence_quotes=[quote], is_negated=True)
        old_extraction = Extraction(document_kind="Telephone triage note", title="Triage", facts=[old_result])
        old_key = self.extractor.cache_key(
            src, prompt_version="source-facts-2.9", schema_version="facts-2.3")
        self.store.put_cached(old_key, old_extraction.model_dump(), {"status": "completed"})
        corrected_fact = Fact(fact_type="symptom", activity_type="contact", activity_name="Symptoms denied",
            care_track="respiratory", phase="assessment", status="reported", text=quote,
            evidence_quotes=[quote], is_negated=True)
        fact_calls = []
        event_calls = []

        async def parse(**kwargs):
            if kwargs["response_format"] is ReportEventBatch:
                event_calls.append(kwargs)
                return self.response(ReportEventBatch(items=[]))
            fact_calls.append(kwargs)
            return self.response(Extraction(document_kind="Telephone triage note", title="Triage",
                                            facts=[corrected_fact]))

        self.fake_client(parse)
        extracted, metrics = await self.extractor.extract(src, "patient-1")

        self.assertEqual(len(fact_calls), 1)
        self.assertEqual(len(event_calls), 0)
        self.assertIn("Use fact_type=symptom for symptoms the patient reports or denies",
                      fact_calls[0]["messages"][0]["content"])
        self.assertFalse(metrics.get("cache_hit", False))
        self.assertEqual(extracted.facts[0].fact_type, "symptom")
        self.assertEqual(extracted.facts[0].activity_type, "contact")
        self.assertEqual(self.store.get_cached(old_key)["extraction"], old_extraction.model_dump())

    async def test_old_appointment_split_cache_is_reextracted_as_one_booked_assessment(self):
        disposition = (
            "Disposition: Because of fever and systemic symptoms, the nurse arranges a same-day "
            "face-to-face assessment at a health centre."
        )
        booking = (
            "Booking and arrival: The nurse booked the physician assessment for 4 February at 09:20 "
            "and told the patient to arrive at 09:10 at North Health Centre."
        )
        src = source(content=disposition + "\n" + booking)
        src.sourcePayload["encounterId"] = "enc-flu-triage-001"
        old_facts = [
            Fact(fact_type="appointment", activity_type="contact",
                 activity_name="Same-day health centre assessment", care_track="respiratory",
                 phase="assessment", status="booked", text="A same-day assessment was arranged.",
                 evidence_quotes=[disposition], scheduled_start="2026-02-04"),
            Fact(fact_type="appointment", activity_type="contact",
                 activity_name="Physician assessment booking", care_track="respiratory",
                 phase="assessment", status="booked", text="The physician assessment was booked for 09:20.",
                 evidence_quotes=[booking], scheduled_start="2026-02-04T09:20:00+02:00"),
        ]
        old_extraction = Extraction(document_kind="Telephone triage note", title="Triage", facts=old_facts)
        old_key = self.extractor.cache_key(
            src, prompt_version="source-facts-3.0", schema_version="facts-2.3")
        self.store.put_cached(old_key, old_extraction.model_dump(), {"status": "completed"})

        appointment = Fact(
            fact_type="appointment", activity_type="contact", activity_name="Physician assessment",
            care_track="respiratory", phase="assessment", status="booked",
            text=("The nurse arranged a same-day face-to-face assessment because an examination was needed, "
                  "then booked the physician assessment for 4 February at 09:20."),
            evidence_quotes=[disposition, booking], scheduled_start="2026-02-04T09:20:00+02:00",
            responsible_party="care_team",
        )
        arrival = Fact(
            fact_type="instruction", activity_type="contact", activity_name="Arrival for physician assessment",
            care_track="respiratory", phase="assessment", status="booked",
            text="Arrive at 09:10 at North Health Centre.", evidence_quotes=[booking],
            scheduled_start="2026-02-04", arrival_time="2026-02-04T09:10:00+02:00",
            patient_action=True, responsible_party="patient",
            responsibility_text="told the patient to arrive at 09:10 at North Health Centre",
        )
        corrected = Extraction(document_kind="Telephone triage note", title="Triage",
                               facts=[appointment, arrival])
        calls = []

        async def parse(**kwargs):
            calls.append(kwargs)
            return self.response(corrected)

        self.fake_client(parse)
        extracted, metrics = await self.extractor.extract(src, "patient-1")

        self.assertEqual(len(calls), 1)
        self.assertIn("create one appointment fact",
                      calls[0]["messages"][0]["content"])
        self.assertFalse(metrics.get("cache_hit", False))
        self.assertEqual(self.store.get_cached(old_key)["extraction"], old_extraction.model_dump())
        from pathway_generator.fact_identity import bind_source_facts
        from pathway_generator.patient_events import build_patient_content_draft
        bound = bind_source_facts(extracted, src, src.authoredAt)
        content = build_patient_content_draft("patient-1", bound, [src], cutoff=src.authoredAt)

        self.assertEqual(len(content.events_by_id), 1)
        event = next(iter(content.events_by_id.values()))
        self.assertEqual(event.kind, "appointment")
        self.assertEqual(event.planned_time.value, "2026-02-04T09:20:00+02:00")
        self.assertEqual(len([fact for fact in bound if fact.fact_type == "appointment"]), 1)
        self.assertFalse(any(fact.fact_type == "work_plan" for fact in bound))
        arrival_fact = next(fact for fact in bound if fact.activity_name == "Arrival for physician assessment")
        self.assertEqual(arrival_fact.arrival_time, "2026-02-04T09:10:00+02:00")

    async def test_shutdown_cancels_inflight_work_before_closing_store(self):
        entered=asyncio.Event();never=asyncio.Event()
        async def parse(**kwargs):entered.set();await never.wait()
        self.fake_client(parse)
        task=asyncio.create_task(self.extractor.extract(source()))
        await entered.wait();await self.extractor.close()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertEqual(self.store.get_calls()[0]['status'],'cancelled')
        self.assertIsNone(self.store.get_cached(self.extractor.cache_key(source())))


if __name__=="__main__":unittest.main()
