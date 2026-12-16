"""预约系统的“已完成”记录到达前，已发生的就诊／采样／电话和它的预约合成一步；只在明确时合并。"""
from pathway_generator.patient_content import _performed_bookings


def _facts(*rows):
    return {row["fact_id"]: row for row in rows}


BOOKING = {"fact_id": "booked", "fact_type": "appointment", "status": "booked",
           "concept_keys": ["sample_collection", "pcr"], "scheduled_start": "2026-02-04T09:45:00+02:00"}


def _swab(fact_id, when):
    return {"fact_id": fact_id, "fact_type": "procedure", "status": "performed",
            "concept_keys": ["nasopharyngeal_specimen"], "performed_start": when}


def _booking_event(event_id="b", fact_ids=("booked",)):
    return {"event_id": event_id, "kind": "appointment", "status": "planned", "fact_ids": list(fact_ids),
            "planned_time": {"value": "2026-02-04T09:45:00+02:00"}}


def _done(event_id, fact_id):
    return {"event_id": event_id, "kind": "procedure", "status": "completed", "fact_ids": [fact_id]}


def test_collection_inside_the_booked_slot_is_the_same_step():
    facts = _facts(BOOKING, _swab("swab", "2026-02-04T09:47:00+02:00"))
    assert _performed_bookings([_booking_event(), _done("s", "swab")], facts) == [("s", "b")]


def test_collection_outside_the_slot_or_ambiguous_is_not_merged():
    late = _facts(BOOKING, _swab("swab", "2026-02-04T13:30:00+02:00"))
    assert _performed_bookings([_booking_event(), _done("s", "swab")], late) == []
    two = _facts(BOOKING, _swab("one", "2026-02-04T09:46:00+02:00"), _swab("two", "2026-02-04T09:50:00+02:00"))
    assert _performed_bookings([_booking_event(), _done("s1", "one"), _done("s2", "two")], two) == []


def test_date_only_record_cannot_prove_the_slot():
    facts = _facts(BOOKING, _swab("swab", "2026-02-04"))
    assert _performed_bookings([_booking_event(), _done("s", "swab")], facts) == []


def test_copies_of_one_booking_count_once():
    facts = _facts(BOOKING, dict(BOOKING, fact_id="copy"), _swab("swab", "2026-02-04T09:47:00+02:00"))
    events = [_booking_event("b1"), _booking_event("b2", ["copy"]), _done("s", "swab")]
    same = {"b1": "b1", "b2": "b1", "s": "s"}.get
    assert _performed_bookings(events, facts, same) == [("s", "b1")]


def test_booking_reminders_become_past_plans_once_the_call_happened():
    """电话打完后，“已约”的句子和“没打来就申请回电”是以前的安排；“病情加重就联系”仍有效。"""
    from pathway_generator.patient_content import _collapse_same_arrangement_events
    booked = {"fact_id": "booked", "fact_type": "appointment", "status": "booked",
              "concept_keys": ["nurse_follow_up", "telephone_call"], "scheduled_start": "2026-02-10T10:00:00+02:00",
              "scheduled_end": "2026-02-10T11:00:00+02:00"}
    callback = {"fact_id": "callback", "fact_type": "instruction", "status": "conditional"}
    worse = {"fact_id": "worse", "fact_type": "instruction", "status": "conditional"}
    call = {"fact_id": "call", "fact_type": "communication", "status": "completed",
            "concept_keys": ["follow_up_call"], "clinical_time": "2026-02-10T10:15:00+02:00"}
    facts = _facts(booked, callback, worse, call)
    booking = {**_booking_event("b"), "planned_time": {"value": "2026-02-10T10:00:00+02:00"},
               "fact_ids": ["booked", "callback", "worse"],
               "claims": [{"text": "Your call was booked for 10 February.", "fact_ids": ["booked"]}],
               "actions": [{"text": "If no call arrives by 11:00, request a callback.", "fact_ids": ["callback"]},
                           {"text": "Contact your health centre if you get worse.", "fact_ids": ["worse"]}]}
    done = {"event_id": "c", "kind": "contact", "status": "recorded", "fact_ids": ["call"],
            "claims": [{"text": "The nurse called you.", "fact_ids": ["call"]}], "actions": []}
    [merged] = _collapse_same_arrangement_events([booking, done], facts)
    assert merged["status"] == "completed"
    assert [item["text"] for item in merged["actions"]] == ["Contact your health centre if you get worse."]
    assert [item["text"] for item in merged["claims"]] == ["The nurse called you."]
    assert {item["text"] for item in merged["historical_plan_details"]} == {
        "Your call was booked for 10 February.", "If no call arrives by 11:00, request a callback."}
