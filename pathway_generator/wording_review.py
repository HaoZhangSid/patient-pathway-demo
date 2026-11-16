"""已发布患者文案的重整；只改表达，不重新判断医疗事实。"""
from copy import deepcopy


DISPLAY_FIELDS = ("patient_title", "patient_text", "responsible_party", "responsibility_text")


def activities(view):
    return [activity for track in (view or {}).get("tracks", [])
            for activity in track.get("activities", [])]


def wording_facts(view):
    """当前和可查旧报告共享同一事实的表达，原始审核快照不动。"""
    rows = [fact for activity in activities(view) for fact in activity.get("facts", [])]
    rows.extend(fact for report in view.get("report_history", []) for fact in report.get("facts", []))
    return rows


def approved_overrides(view, store, patient_id, *, edits=None):
    edits = store.approved_proposal_edits(patient_id) if edits is None else edits
    result = {}
    for activity in activities(view):
        values = deepcopy(activity.get("patient_wording_overrides", {}))
        for edit in edits:
            field = edit.get("field") or "title"
            if (edit.get("activity_id") == activity.get("id")
                    and field in {"title", "patient_explanation"}
                    and activity.get(field) == edit.get("new_title")):
                values[field] = edit["new_title"]
        if values:
            signature = frozenset(fact.get("fact_id") for fact in activity.get("facts", []))
            if signature and None not in signature:
                result[signature] = values
    return result


def retain_overrides(view, overrides):
    """只有完整事实身份相同才带回人工改写；更正后的新事实不能冒领。"""
    current = activities(view)
    applied = set()
    for activity in current:
        signature = frozenset(fact.get("fact_id") for fact in activity.get("facts", []))
        values = overrides.get(signature)
        if values:
            activity.update(deepcopy(values))
            activity["patient_wording_overrides"] = deepcopy(values)
            applied.add(signature)
    conflicts = []
    for signature, values in overrides.items():
        if signature in applied:
            continue
        related = [activity["id"] for activity in current
                   if signature.intersection(fact.get("fact_id") for fact in activity.get("facts", []))]
        if related:
            conflicts.append({"activity_ids": related, "saved_wording": deepcopy(values),
                "message": "This step's source facts changed. Earlier clinician wording is preserved here for review and was not applied automatically."})
    if conflicts:
        view["wording_edit_conflicts"] = conflicts


def apply_fact_wording(view, replacements):
    for fact in wording_facts(view):
        replacement = replacements.get(fact.get("fact_id"))
        if replacement:
            for field in DISPLAY_FIELDS:
                fact[field] = replacement.get(field)
    # 投影顶层只同步已有的对应表达，不重新选择控制事实。
    for activity in activities(view):
        candidates = [fact for fact in activity.get("facts", [])
                      if fact.get("text") == activity.get("text")]
        if len(candidates) == 1:
            for field in DISPLAY_FIELDS:
                if field not in activity.get("patient_wording_overrides", {}):
                    activity[field] = candidates[0].get(field)
