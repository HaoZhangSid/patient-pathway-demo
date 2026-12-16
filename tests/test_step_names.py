"""步骤标题按固定清单起名：不用 AI 的名字，也不用某个检测项或发现的名字。"""
from pathway_generator.appointment_phrases import fixed_translation
from pathway_generator.step_names import apply_step_names


def _view(*activities):
    return {"tracks": [{"id": "respiratory", "activities": list(activities)}]}


def _activity(activity_id, *facts):
    return {"id": activity_id, "facts": list(facts)}


def _fact(fact_id, fact_type, role, **extra):
    return {"fact_id": fact_id, "fact_type": fact_type, "author_role": role, **extra}


def _event(event_id, kind, fact_ids, title, **extra):
    return {"event_id": event_id, "kind": kind, "status": "completed", "fact_ids": fact_ids, "title": title, **extra}


def _arrangement(fact_id, service, mode):
    return _fact(fact_id, "appointment", "Booking office", details=[
        {"name": "arrangementId", "value": fact_id}, {"name": "serviceType", "value": service},
        {"name": "contactMode", "value": mode}])


def test_titles_follow_the_fixed_list_not_ai_or_finding_names():
    view = _view(
        _activity("triage", _fact("symptom", "symptom", "Registered nurse")),
        _activity("visit", _fact("diagnosis", "diagnosis", "General practitioner")),
        _activity("pcr", _fact("flu-b", "result", "Clinical microbiology laboratory", is_negated=True)),
        _activity("review", _fact("review-result", "result", "General practitioner"),
                  _fact("care", "instruction", "General practitioner")),
        _activity("call", _arrangement("call-booking", "nurse_follow_up", "phone")),
        _activity("note-booking", _fact("unstructured-booking", "appointment", "General practitioner")),
        _activity("message", _fact("message-fact", "instruction", "Registered nurse")),
        _activity("medicine", _fact("medicine-fact", "instruction", "Physician")),
        _activity("later", _fact("later-symptom", "symptom", "Registered nurse")),
    )
    events = [
        _event("triage", "contact", ["symptom"], "Urgent advice contact"),
        _event("visit", "assessment", ["diagnosis"], "Flu suspected"),
        _event("pcr", "result", ["flu-b"], "Influenza B virus not detected"),
        _event("review", "contact", ["review-result", "care"], "Influenza A test"),
        _event("call", "contact", ["call-booking", "symptom"], "Nurse call completed"),
        _event("note-booking", "appointment", ["unstructured-booking"], "Nurse call booked", status="planned"),
        _event("message", "message", ["message-fact"], "Message: flu result"),
        _event("medicine", "medication", ["medicine-fact"], "Paracetamol instructions"),
        _event("later", "contact", ["later-symptom"], "Nurse contact about your symptoms"),
    ]
    apply_step_names(events, view)
    assert [event["title"] for event in events] == [
        "First contact about your symptoms",
        "Doctor's appointment",
        "Test result",
        "Doctor reviewed your test result",
        "Nurse follow-up call",
        "Booked appointment",
        "Message from your nurse",
        "Medicine instructions",
        "Contact about your symptoms",
    ]
    assert fixed_translation("Doctor reviewed your test result", "zh") == "医生查看了你的检查结果"
    assert fixed_translation("First contact about your symptoms", "zh") == "第一次因症状联系"


def test_same_step_keeps_its_name_whatever_the_ai_called_it():
    view = _view(_activity("triage", _fact("symptom", "symptom", "Registered nurse")))
    names = set()
    for ai_title in ("First contact about your symptoms", "Contact about your symptoms", "Urgent advice contact"):
        events = [_event("triage", "contact", ["symptom"], ai_title)]
        apply_step_names(events, view)
        names.add(events[0]["title"])
    assert names == {"First contact about your symptoms"}


def test_clinician_edited_title_is_kept_and_unknown_steps_get_a_generic_name():
    view = _view(_activity("visit", _fact("plan", "work_plan", None)))
    events = [_event("edited", "contact", ["plan"], "Phone call about your sick note", wording_edited=True),
              _event("visit", "procedure", ["plan"], "Swab of the nose collected")]
    apply_step_names(events, view)
    assert events[0]["title"] == "Phone call about your sick note"
    assert events[1]["title"] == "Procedure"


def test_booking_without_a_structured_record_is_named_from_the_concepts_it_states():
    """医生预约和采样预约在正式预约记录到达前也要分得清；只按记录明确提到的概念，对不上才用通用名。"""
    def booking(fact_id, keys):
        return _fact(fact_id, "appointment", "General practitioner", status="booked", concept_keys=keys)
    view = _view(_activity("visit", booking("doctor", ["face_to_face_assessment", "health_centre"])),
                 _activity("sample", booking("sample", ["sample_collection", "pcr"])),
                 _activity("call", booking("call", ["nurse_follow_up", "telephone_call"])),
                 _activity("unclear", booking("unclear", ["nurse_follow_up"])),
                 _activity("mixed", booking("mixed", ["sample_collection", "face_to_face_assessment"])))
    events = [_event(name, "appointment", [name], "AI title", status="planned")
              for name in ("doctor", "sample", "call", "unclear", "mixed")]
    apply_step_names(events, view)
    assert [(event["step_key"], event["title"]) for event in events] == [
        ("physician_assessment", "Doctor's appointment"),
        ("specimen_collection", "Sample collection appointment"),
        ("nurse_follow_up", "Nurse follow-up call"),
        # 护士随访有当面、电话、视频几种，记录没写是哪种：不猜。
        ("booked_appointment", "Booked appointment"),
        # 同时像两类预约：不猜。
        ("booked_appointment", "Booked appointment"),
    ]


def test_performed_sample_collection_and_call_take_the_booking_name():
    """已发生的采样不叫 “Procedure”；随访电话只有看得出是电话时才用电话的名字。"""
    view = _view(_activity("swab", _fact("swab", "procedure", "Laboratory nurse", concept_keys=["nasopharyngeal_specimen", "pcr"])),
                 _activity("call", _fact("call", "communication", "Registered nurse", concept_keys=["follow_up_call", "telephone_call"])),
                 _activity("talk", _fact("talk", "communication", "Registered nurse", concept_keys=["follow_up_call"])))
    events = [_event("swab", "procedure", ["swab"], "Procedure"),
              _event("call", "contact", ["call"], "AI title"),
              _event("talk", "contact", ["talk"], "AI title")]
    apply_step_names(events, view)
    assert [(event["step_key"], event["title"]) for event in events] == [
        ("specimen_collection", "Sample collection appointment"),
        ("nurse_follow_up", "Nurse follow-up call"),
        # 护士随访可以当面、电话或视频，记录没写：不猜，按普通联系起名。
        ("contact", "Contact with your care team"),
    ]
