"""“可能的下一步”只用已收到的记录对照一般就医流程推出，不偷看后来的记录。"""
from pathway_generator.appointment_phrases import fixed_translation
from pathway_generator.episode_state import episode_recorded_complete, track_state
from pathway_generator.typical_pathways import possible_next_steps


def _view(*diagnoses):
    facts = [{"fact_id": f"dx-{index}", "fact_type": "diagnosis", "status": status, "concept_keys": keys,
              "is_negated": negated} for index, (status, keys, negated) in enumerate(diagnoses)]
    return {"tracks": [{"id": "respiratory", "activities": [{"id": "triage", "facts": facts}]}]}


def _events(*steps):
    return [{"event_id": key, "step_key": key, "status": status} for key, status in steps]


SUSPECTED_FLU = ("suspected", ["influenza_like_illness"], False)


def _titles(found):
    return [step["title"] for step in found["steps"]] if found else None


def test_first_triage_with_suspected_flu_offers_the_flu_test_after_the_booked_doctor_visit():
    found = possible_next_steps(_events(("symptom_contact", "recorded"), ("physician_assessment", "planned")),
                                _view(SUSPECTED_FLU))
    assert _titles(found) == ["PCR test", "Test results and treatment plan", "Treatment plan", "Follow-up call if needed"]
    assert found["steps"][0]["usual"] is True and found["steps"][-1]["usual"] is False
    assert fixed_translation("PCR test", "zh") == "PCR 检测"


def test_position_follows_received_steps_only():
    view = _view(SUSPECTED_FLU)
    after_sample = possible_next_steps(_events(("symptom_contact", "recorded"), ("physician_assessment", "completed"),
                                               ("specimen_collection", "completed")), view)
    assert _titles(after_sample)[0] == "Test results and treatment plan"
    after_result = possible_next_steps(_events(("specimen_collection", "completed"), ("test_result", "completed")), view)
    assert _titles(after_result)[0] == "Treatment plan"
    # 已取消的预约不算走到了那一步。
    cancelled = possible_next_steps(_events(("physician_assessment", "completed"), ("specimen_collection", "cancelled")), view)
    assert _titles(cancelled)[0] == "PCR test"
    assert possible_next_steps(_events(("nurse_follow_up", "completed")), view) is None


def test_doctor_who_orders_no_test_never_makes_the_page_claim_one():
    """反例：医生没约检测、直接给了用药说明。系统不能再说接下来要做检测；只剩“需要时随访”，且它不是通常都会有的一步。"""
    found = possible_next_steps(_events(("symptom_contact", "recorded"), ("physician_assessment", "completed"),
                                        ("medication", "conditional")), _view(SUSPECTED_FLU))
    assert _titles(found) == ["Follow-up call if needed"]
    assert found["steps"][0]["usual"] is False


def test_no_recorded_working_diagnosis_means_no_general_pathway():
    events = _events(("symptom_contact", "recorded"), ("physician_assessment", "planned"))
    assert possible_next_steps(events, _view()) is None
    assert possible_next_steps(events, _view(("suspected", ["influenza_like_illness"], True))) is None
    assert possible_next_steps(events, _view(("suspected", ["wrist_injury"], False))) is None


def test_episode_with_only_outliving_instructions_counts_as_ended_for_home_but_care_stays_active():
    closure = {"state": "completed", "episode_id": "ep-1", "reason": "recorded_episode_completion"}
    instruction = {"state": "current", "episode_id": "ep-1", "reason": "independently_applicable_instruction"}
    activities = [
        {"id": "call", "status": "completed", "phase": "follow_up",
         "facts": [{"fact_id": "end", "fact_type": "outcome", "status": "completed"}],
         "episode_care": {"state": "completed", "facts": {"end": closure}}},
        {"id": "care", "status": "planned", "phase": "treatment",
         "facts": [{"fact_id": "rest", "fact_type": "instruction", "status": "planned"}],
         "episode_care": {"state": "current", "facts": {"rest": instruction}}},
    ]
    assert episode_recorded_complete(activities) is True
    # 说明仍然有效，护理分类本身不改成已结束。
    assert track_state(activities, "2026-02-10T12:00:00+02:00")[0] == "active"
    # 同一病程里还有真正没完成的事（不是独立说明）时，不算结束。
    activities[1]["episode_care"]["facts"]["rest"] = {**instruction, "reason": "episode_not_closed"}
    assert episode_recorded_complete(activities) is False
