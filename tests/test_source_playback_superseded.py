"""逐来源回看：后来被同一记录新版本取代的记录，在新版本到达前要显示它当时批准的事实。"""
from pathway_generator.playback import _approved_facts_for_step


def _fact(fact_id, key):
    return {"fact_id": fact_id, "source_key": key}


def _view(*facts):
    return {"tracks": [{"activities": [{"facts": list(facts)}]}]}


def _row(key, record, revision):
    return {"key": key, "revisionId": revision,
            "identity": {"systemId": "hc", "sourcePatientId": "p1", "recordId": record}}


ROWS = [_row("note", "N1", "original"), _row("booking-original", "B1", "original"),
        _row("booking-fulfilled", "B1", "fulfilled")]
# 最终版本只保留每份记录的最新版本：预约原始版的事实已被完成版取代。
FINAL = _view(_fact("f-note", "note"), _fact("f-done", "booking-fulfilled"))
EARLIER = [_view(_fact("f-note", "note")),
           _view(_fact("f-note", "note"), _fact("f-booked", "booking-original"))]


def _ids(visible):
    steps = [{"source_key": key} for key in visible]
    return sorted(fact["fact_id"] for fact in _approved_facts_for_step(FINAL, EARLIER, ROWS, steps))


def test_superseded_revision_shows_the_facts_it_was_published_with():
    assert _ids(["note", "booking-original"]) == ["f-booked", "f-note"]


def test_newer_revision_replaces_the_earlier_one():
    assert _ids(["note", "booking-original", "booking-fulfilled"]) == ["f-done", "f-note"]


def test_no_earlier_publication_means_nothing_is_invented():
    steps = [{"source_key": "note"}, {"source_key": "booking-original"}]
    facts = _approved_facts_for_step(FINAL, [], ROWS, steps)
    assert [fact["fact_id"] for fact in facts] == ["f-note"]


def test_records_arriving_at_the_same_moment_are_one_step():
    """病人同时看到的几份记录在回看里算一步；不同时刻到达的仍各算一步。"""
    from pathway_generator.playback import _same_moment_groups
    records = [{"source_key": "triage", "record_title": "Telephone triage note", "received_at": "08:22", "authored_at": "08:19"},
               {"source_key": "booking", "record_title": "Appointment record", "received_at": "08:22", "authored_at": "08:20"},
               {"source_key": "note", "record_title": "Physician note", "received_at": "09:30", "authored_at": "09:28"}]
    steps = _same_moment_groups(records)
    assert [step["source_keys"] for step in steps] == [["triage", "booking"], ["note"]]
    assert steps[0]["record_title"] == "Telephone triage note + Appointment record"
    assert steps[0]["authored_at"] == "08:20"
