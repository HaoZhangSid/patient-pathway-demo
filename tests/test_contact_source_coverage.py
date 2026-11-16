"""联系只消费准确已发布来源；无服务、模型或数据库副作用。"""
from copy import deepcopy
import unittest
from unittest.mock import patch

from pathway_generator.contacts import published_contact_routes, published_contacts, published_urgent_contacts, validate_contact_request
from pathway_generator.models import SourceEnvelope
from pathway_generator.projection import source_document_metadata
from pathway_generator.report_association import associate_reports
from pathway_generator.source_coverage import publication_ref, recover_published_coverage, resolve_published_sources, source_ref


WHEN = "2026-02-04T09:00:00+02:00"
CALLBACK = "Use the health centre nurse-callback action on weekdays 08:00-15:00."
URGENT = "For urgent medical advice, call 116117. For a life-threatening emergency, call 112."


def record(key="callback", *, revision="v1", record_id=None, text=CALLBACK, **fields):
    values = dict(key=key, identity={"systemId": "clinic", "sourcePatientId": "local", "recordId": record_id or key},
        revisionId=revision, operation="create", organizationId="clinic", unitId="nursing",
        authorRole="nurse", authoredAt=WHEN, clinicalTime=WHEN,
        sourcePayload={"content": text, "documentType": "Nurse communication"})
    values.update(fields)
    return SourceEnvelope(**values)


def fact(source, *, fact_id=None, fact_type="communication", activity_type="contact", status="completed"):
    return dict(fact_id=fact_id or "fact-" + source.key, fact_type=fact_type, activity_type=activity_type,
        activity_name="Current care", status=status, text=source.sourcePayload["content"],
        evidence_quotes=[source.sourcePayload["content"]], phase="assessment", care_track="respiratory",
        source_key=source.key, source_identity=list(source.identity.token()), source_revision=source.revisionId,
        clinical_time=source.clinicalTime, episode_id="respiratory-episode",
        organization_id=source.organizationId, author_role=source.authorRole,
        authored_at=source.authoredAt, received_at=source.authoredAt)


def snapshot(sources):
    return dict(patient_id="patient", version=1, as_of=WHEN, tracks=[dict(id="respiratory", activities=[
        dict(id="sample", track_id="respiratory", phase="assessment", activity_type="contact",
             source_keys=[source.key for source in sources], facts=[fact(source) for source in sources])])],
        source_documents=source_document_metadata(sources, {source.key for source in sources}),
        source_state={"current_keys": [source.key for source in sources]})


def rows(*sources):
    return [source.model_dump() for source in sources]


class ContactSourceCoverageTests(unittest.TestCase):
    def test_contact_bundle_verifies_one_current_source_set_for_both_kinds_of_contact(self):
        old = record(text=CALLBACK + " " + URGENT)
        failed = record("callback-v2", record_id="callback", revision="v2", operation="correct",
            predecessorRevisionId="v1", text="Use the wound nurse-callback action on weekdays 06:00-22:00.")
        view = snapshot([old])
        reference = publication_ref(view, "approved-proposal", 1)
        with patch("pathway_generator.contacts.resolve_published_sources", wraps=resolve_published_sources) as resolve:
            contacts = published_contacts(view, rows(old, failed), publication_ref=reference)
        self.assertEqual(resolve.call_count, 1)
        self.assertEqual(resolve.call_args.kwargs, {"purpose": "current_support", "publication_ref": reference})
        self.assertEqual([item["route_id"] for item in contacts["routes"]], ["health-centre-nurse"])
        self.assertEqual(contacts["routes"][0]["hours"], "Weekdays 08:00–15:00")
        self.assertEqual({item["number"] for item in contacts["urgent_contacts"]}, {"112", "116117"})
        self.assertTrue(all(item["source_keys"] == [old.key]
            for item in contacts["routes"] + contacts["urgent_contacts"]))

    def test_current_contact_apis_do_not_consume_history_even_when_supplied_for_compatibility(self):
        class UnavailableHistory:
            def __iter__(self):
                raise AssertionError("Current contact support must not load published history")

        current = record(text=CALLBACK + " " + URGENT)
        view = snapshot([current])
        history = UnavailableHistory()
        self.assertTrue(published_contact_routes(view, rows(current), published_history=history))
        self.assertEqual(len(published_urgent_contacts(view, rows(current), published_history=history)), 2)
        self.assertEqual(validate_contact_request(view, rows(current), "health-centre-nurse", "sample",
            published_history=history)["source_keys"], [current.key])

    def test_contact_bundle_keeps_the_exact_publication_reference_check(self):
        current = record(text=CALLBACK + " " + URGENT)
        view = snapshot([current])
        reference = publication_ref(view, "approved-proposal", 1)
        changed = deepcopy(view)
        changed["patient_id"] = "different-patient"
        self.assertEqual(published_contacts(changed, rows(current), publication_ref=reference),
            {"routes": [], "urgent_contacts": []})

    def test_received_key_and_recursive_history_are_not_publication_authority(self):
        source = record(text=CALLBACK + " " + URGENT)
        view = snapshot([source])
        view["tracks"][0]["activities"][0]["facts"] = []
        view["history"] = [snapshot([source])]
        self.assertEqual(published_contact_routes(view, rows(source)), [])
        self.assertEqual(published_urgent_contacts(view, rows(source)), [])

    def test_failed_new_revision_cannot_replace_old_published_channel_or_add_urgent_numbers(self):
        old = record()
        failed = record("callback-v2", record_id="callback", revision="v2", operation="correct", predecessorRevisionId="v1",
            text="Use the wound nurse-callback action on weekdays 06:00-22:00. " + URGENT)
        view = snapshot([old])
        route = published_contact_routes(view, rows(old, failed))
        self.assertEqual([item["route_id"] for item in route], ["health-centre-nurse"])
        self.assertEqual(route[0]["hours"], "Weekdays 08:00–15:00")
        self.assertEqual(published_urgent_contacts(view, rows(old, failed)), [])
        self.assertEqual(validate_contact_request(view, rows(old, failed), "health-centre-nurse", "sample")["source_keys"], [old.key])

    def test_failed_withdrawal_does_not_remove_old_published_urgent_instruction(self):
        old = record(text=CALLBACK + " " + URGENT)
        failed = record("callback-v2", record_id="callback", revision="v2", operation="correct", predecessorRevisionId="v1",
            text="Do not use the health centre nurse-callback action. Do not call 116117 or 112.")
        view = snapshot([old])
        self.assertEqual({item["number"] for item in published_urgent_contacts(view, rows(old, failed))}, {"112", "116117"})
        self.assertEqual(len(published_contact_routes(view, rows(old, failed))), 1)

    def test_partial_publication_ignores_failed_new_key_despite_current_keys_and_history(self):
        old = record()
        success = record("wound", text="Use the wound nurse-callback action.")
        failed = record("failed", text="Use the diabetes nurse-callback action. " + URGENT)
        view = snapshot([old, success])
        view["source_state"]["current_keys"].append(failed.key)
        view["source_documents"].update(source_document_metadata([failed], {failed.key}))
        view["changes"] = [{"source_keys": [failed.key]}]
        route_ids = {item["route_id"] for item in published_contact_routes(view, rows(old, success, failed))}
        self.assertEqual(route_ids, {"health-centre-nurse", "wound-nurse"})
        self.assertEqual(published_urgent_contacts(view, rows(old, success, failed)), [])

    def test_same_key_wrong_identity_or_revision_cannot_support_channel(self):
        published = record()
        view = snapshot([published])
        for other in [record(record_id="another-record"), record(revision="v2")]:
            with self.subTest(identity=other.identity, revision=other.revisionId):
                self.assertEqual(published_contact_routes(view, rows(other)), [])

    def test_conflicting_copies_of_one_revision_authorize_neither_body(self):
        published = record()
        conflict = record(text="Use the wound nurse-callback action. " + URGENT)
        view = snapshot([published])
        for inputs in (rows(published, conflict), rows(conflict, published)):
            with self.subTest(inputs=inputs):
                self.assertEqual(published_contact_routes(view, inputs), [])
                self.assertEqual(published_urgent_contacts(view, inputs), [])

    def test_successful_zero_fact_source_does_not_authorize_contact_text(self):
        current = record()
        empty = record("administrative", text="Administrative filing note. Use the diabetes nurse-callback action. " + URGENT)
        view = snapshot([current])
        manifest = recover_published_coverage(view, rows(current)).manifest
        manifest["entries"].append(dict(source_ref=source_ref(empty), primary_outcome="no_relevant_facts",
            selection="current", fact_ids=[], no_relevant_facts={"reason_code": "administrative_only",
            "explanation": "This extraction declared no patient facts.", "evidence_quotes": ["Administrative filing note."]}))
        view["source_state"]["manifest"] = manifest
        view["source_state"]["current_keys"].append(empty.key)
        view["source_documents"].update(source_document_metadata([empty], {empty.key}))
        self.assertEqual([item["route_id"] for item in published_contact_routes(view, rows(current, empty))], ["health-centre-nurse"])
        self.assertEqual(published_urgent_contacts(view, rows(current, empty)), [])

    def test_supplied_publication_reference_must_match_the_view(self):
        current = record(text=CALLBACK + " " + URGENT)
        view = snapshot([current])
        reference = publication_ref(view, "approved-proposal", 1)
        self.assertTrue(published_contact_routes(view, rows(current), publication_ref=reference))
        changed = deepcopy(view)
        changed["patient_id"] = "different-patient"
        self.assertEqual(published_contact_routes(changed, rows(current), publication_ref=reference), [])
        self.assertEqual(published_urgent_contacts(changed, rows(current), publication_ref=reference), [])

    def test_published_withdrawal_and_old_history_cannot_revive_channel(self):
        old = record(text=CALLBACK + " " + URGENT)
        withdrawn = record("withdrawn", record_id="callback", revision="v2", predecessorRevisionId="v1",
            operation="correct", text="The health centre nurse-callback action is no longer available.")
        view = snapshot([withdrawn])
        view["history"] = [snapshot([old])]
        self.assertEqual(published_contact_routes(view, rows(old, withdrawn)), [])
        self.assertEqual(published_urgent_contacts(view, rows(old, withdrawn)), [])

    def test_plain_question_cannot_target_failed_source_activity(self):
        current = record()
        failed = record("failed", text="New plan not successfully read.")
        view = snapshot([current])
        view["source_state"]["manifest"] = recover_published_coverage(view, rows(current)).manifest
        view["tracks"][0]["activities"].append(dict(id="failed-step", track_id="respiratory",
            source_keys=[failed.key], facts=[fact(failed)]))
        # 原文与其准确元数据未获发布，不能用孤立事实编号授权询问。
        with self.assertRaisesRegex(ValueError, "step that is visible"):
            validate_contact_request(view, rows(current, failed), "health-centre-nurse", "failed-step")

    def test_report_question_uses_published_version_and_never_failed_metadata(self):
        route = record()
        report = record("report-v1", record_id="report", text="Sodium: 139 mmol/L.",
            authorRole="laboratory", sourcePayload={"content": "Sodium: 139 mmol/L.", "documentType": "Laboratory report", "title": "Sodium report"})
        view = snapshot([route, report])
        report_fact = view["tracks"][0]["activities"][0]["facts"][1]
        report_fact.update(fact_type="result", activity_type="test", status="final", activity_name="Sodium")
        current = associate_reports(view["tracks"][0]["activities"], view["source_documents"])[0]
        failed = record("report-v2", record_id="report", revision="v2", operation="correct", predecessorRevisionId="v1",
            text="Sodium: 129 mmol/L.", authorRole="laboratory", sourcePayload={"content": "Sodium: 129 mmol/L.", "documentType": "Laboratory report"})
        view["source_documents"][failed.key] = source_document_metadata([failed], {failed.key})[failed.key]
        view["source_state"]["current_keys"].append(failed.key)
        accepted = validate_contact_request(view, rows(route, report, failed), "health-centre-nurse", "sample",
            report_id=current["report_id"], report_revision="v1")
        self.assertEqual(accepted["report_context"]["report_revision"], "v1")
        self.assertEqual(accepted["report_context"]["source_keys"], [report.key])
        with self.assertRaisesRegex(ValueError, "result has changed"):
            validate_contact_request(view, rows(route, report, failed), "health-centre-nurse", "sample",
                report_id=current["report_id"], report_revision="v2")


if __name__ == "__main__":
    unittest.main()
