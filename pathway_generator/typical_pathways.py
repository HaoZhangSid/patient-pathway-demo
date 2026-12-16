"""“可能的下一步”：只用已收到的记录对照维护中的一般就医流程推出来。

一般流程（data/knowledge/typical-pathways-v1.json）是医护审核一次、所有病人共用的一般知识，
不是给某个病人的计划。这里只看两样已经收到的东西：
- 记录里已有的工作诊断或确诊（如分诊护士写的“怀疑流感”），决定参照哪一套流程；
- 已收到的步骤各是什么类型（step_names 给的 step_key），决定病人走到了流程的哪一步。
从不读后来的记录，所以换成真实医院的数据也一样成立：系统并不知道病人之后会发生什么，
只能说“像这样的情况，接下来通常是……”，页面上也写明还没确定。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .appointment_phrases import register_fixed
from .config import ROOT

PATHWAYS_PATH = ROOT / "data" / "knowledge" / "typical-pathways-v1.json"
_DIAGNOSIS_STATUSES = {"suspected", "confirmed", "reported"}


@lru_cache(maxsize=1)
def pathway_catalog() -> dict[str, Any]:
    return json.loads(Path(PATHWAYS_PATH).read_text(encoding="utf-8"))


def _diagnosis_keys(view: dict[str, Any]) -> set[str]:
    return {key for track in view.get("tracks") or [] for activity in track.get("activities") or []
            for fact in activity.get("facts") or []
            if fact.get("fact_type") == "diagnosis" and fact.get("status") in _DIAGNOSIS_STATUSES
            and not fact.get("is_negated") for key in fact.get("concept_keys") or []}


def possible_next_steps(events: list[dict], view: dict[str, Any]) -> dict[str, Any] | None:
    """病人当前位置之后、一般流程里的后续步骤；没有匹配的流程或已走到最后时返回 None。"""
    keys = _diagnosis_keys(view)
    pathway = next((item for item in pathway_catalog().get("pathways") or []
                    if keys.intersection(item.get("diagnosisConceptKeys") or [])), None)
    if not pathway:
        return None
    received = {event.get("step_key") for event in events if event.get("status") != "cancelled"}
    steps = pathway.get("steps") or []
    position = max((index for index, step in enumerate(steps) if received.intersection(step.get("stepKeys") or [])),
                   default=-1)
    remaining = steps[position + 1:]
    if not remaining:
        return None
    for step in remaining:
        if step.get("title_zh"):
            register_fixed(step["title"], {"zh": step["title_zh"]})
    return {
        "pathway_id": pathway.get("pathwayId"),
        "source_label": pathway.get("sourceLabel"),
        "source_url": pathway.get("sourceUrl"),
        "steps": [{"step_id": step.get("stepId"), "title": step.get("title"),
                   "description": step.get("description"), "usual": bool(step.get("usual"))}
                  for step in remaining],
    }
