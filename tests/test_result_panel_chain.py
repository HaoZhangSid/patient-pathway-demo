"""检测组合和采样预约：只按写明的引用和标签确认结果已到，少一项都不算。"""
from pathway_generator.result_availability import _collection_for_order, _panel_partial, _report_matches_subject

ID = ["hc", "p1", "rec"]
ORDER = {"fact_id": "order", "fact_type": "order", "status": "ordered", "source_key": "doctor-note",
         "activity_name": "Nasopharyngeal laboratory PCR panel", "source_identity": ID,
         "concept_keys": ["pcr", "influenza_a", "influenza_b", "sars_cov_2"]}


def _result(key):
    return ({}, {"fact_type": "result", "activity_name": key, "concept_keys": [f"{key}_rna"]}, {})


def test_panel_named_without_members_matches_a_report_listing_every_member():
    rows = [_result("influenza_a"), _result("influenza_b"), _result("sars_cov_2")]
    assert _report_matches_subject(ORDER, rows)
    assert not _panel_partial(ORDER, rows)


def test_panel_with_a_missing_member_is_partial_not_complete():
    rows = [_result("influenza_a"), _result("influenza_b")]
    assert not _report_matches_subject(ORDER, rows)
    assert _panel_partial(ORDER, rows)


def test_completed_collection_booking_follows_the_written_chain_to_the_order():
    appointment = {"fact_id": "slot", "fact_type": "appointment", "status": "completed",
                   "source_key": "booking-done", "source_identity": ID}
    documents = {"booking-done": {"status": "fulfilled", "completionSourceId": "swab-record"},
                 "swab-record": {"links": [{"relation": "fulfills-order", "recordKey": "doctor-note"}]}}
    assert _collection_for_order(appointment, ORDER, documents, [ORDER])
    # 采样记录没写它履行哪项申请：不连。
    unlinked = {**documents, "swab-record": {"links": []}}
    assert not _collection_for_order(appointment, ORDER, unlinked, [ORDER])
    # 同一份记录里有两项申请：不知道采样履行哪一项，不连。
    other = dict(ORDER, fact_id="order-2")
    assert not _collection_for_order(appointment, ORDER, documents, [ORDER, other])
