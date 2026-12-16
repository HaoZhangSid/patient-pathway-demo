"""步骤详情页的 Clinical Notes 分节（按团队 Figma 的 influenza-more details 设计稿）。

只读结构化事实，不读 AI 写的句子：
- 测量（fact_type measurement，明细里有数值）→ “Measurements” 标签-数值表；
- 开出的检查（order，概念里有检查目标）→ 检查目标列表、PCR 说明和示意图；
- 采样（procedure，明细里有样本类型、采样时间）→ “Sample information” 表；
- 结构化检验报告（diagnosticReport）→ 每项一行的结果标签；
- 治疗决定（居家护理的去向记录、明确写“不开”的药）→ ✓/✗ 决定列表。

名称都来自 clinical-notes-v1.json，每个英文名登记固定中文译文。名称表里没有的项目不进表格，
原句照旧留在普通列表里；用进表格的事实，其原句从普通列表里拿掉，内容不重复也不丢。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from .appointment_phrases import register_fixed
from .config import ROOT
from .result_phrases import reports_in

NOTES_PATH = ROOT / "data" / "knowledge" / "clinical-notes-v1.json"
LANGS = ("en", "zh")


@lru_cache(maxsize=1)
def notes_table() -> dict[str, Any]:
    return json.loads(Path(NOTES_PATH).read_text(encoding="utf-8"))


def _fixed(entry: dict[str, str]) -> str:
    register_fixed(entry["en"], {lang: entry[lang] for lang in LANGS if lang != "en" and entry.get(lang)})
    return entry["en"]


def _detail(fact: dict, name: str) -> str | None:
    for row in fact.get("details") or []:
        if isinstance(row, dict) and str(row.get("name") or "").lower() == name.lower() and row.get("value"):
            return str(row["value"]).strip()
    return None


def _measurement_value(fact: dict) -> str | None:
    """明细里的数值，单位按名称表写成设计稿的样子（“37.8 C” → “37.8 °C”，“92/min” → “92 /min”）。"""
    rows = [row for row in fact.get("details") or [] if isinstance(row, dict) and row.get("value")]
    if len(rows) != 1 or not re.match(r"^\d", str(rows[0]["value"]).strip()):
        return None
    raw = str(rows[0]["value"]).strip()
    english, chinese = raw, raw
    for unit, entry in notes_table()["units"].items():
        if unit in english:
            english = english.replace(unit, entry["en"])
            chinese = chinese.replace(unit, entry["zh"])
    english = re.sub(r"\s{2,}", " ", english)
    chinese = re.sub(r"\s{2,}", " ", chinese)
    register_fixed(english, {"zh": chinese})
    return english


def _measurement_rows(facts: list[dict]) -> tuple[list[dict], list[str]]:
    table = notes_table()
    found: dict[str, tuple[dict, str]] = {}
    for fact in facts:
        if fact.get("fact_type") != "measurement" or fact.get("is_negated") or fact.get("is_historical"):
            continue
        keys = [key for key in fact.get("concept_keys") or [] if key in table["measurements"]]
        value = _measurement_value(fact)
        # 家里自己量的最高体温（名称里带 home）不是就诊时的测量，不进这张表。
        if len(keys) != 1 or not value or "home" in str(fact.get("activity_name") or "").lower() or keys[0] in found:
            continue
        found[keys[0]] = (fact, value)
    rows, ids = [], []
    for key in table["measurement_order"]:
        if key in found:
            fact, value = found[key]
            rows.append({"label": _fixed(table["measurements"][key]), "value": value, "fact_ids": [fact["fact_id"]]})
            ids.append(fact["fact_id"])
    return rows, ids


def _targets(facts: list[dict]) -> tuple[list[str], dict | None, list[str]]:
    """这一步开出的检查要查哪些病原；只认名称表里的检查（目前是 PCR）。"""
    table = notes_table()
    orders = [fact for fact in facts if fact.get("fact_type") == "order" and not fact.get("is_negated")
              and any(key in table["panels"] for key in fact.get("concept_keys") or [])]
    if not orders:
        return [], None, []
    keys = list(dict.fromkeys(key for fact in orders for key in fact.get("concept_keys") or [] if key in table["targets"]))
    panel_keys = {key for fact in orders for key in fact.get("concept_keys") or [] if key in table["panels"]}
    if len(panel_keys) != 1 or not keys:
        return [], None, []
    panel_key = panel_keys.pop()
    return ([_fixed(table["targets"][key]) for key in keys], {"key": panel_key, **table["panels"][panel_key]},
            [fact["fact_id"] for fact in orders])


def _clock(value: str | None) -> tuple[str, str] | None:
    if not value or "T" not in value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    date_en = f"{moment.day} {moment.strftime('%B')} {moment.year}"
    register_fixed(date_en, {"zh": f"{moment.year}年{moment.month}月{moment.day}日"})
    return date_en, moment.strftime("%H:%M")


def _sample_rows(facts: list[dict], panel: dict | None) -> tuple[list[dict], list[str]]:
    table = notes_table()
    collected = [fact for fact in facts if fact.get("fact_type") == "procedure" and fact.get("status") == "performed"
                 and _detail(fact, "Specimen type")]
    if len(collected) != 1:
        return [], []
    fact = collected[0]
    labels = table["labels"]
    rows = []
    specimen = _detail(fact, "Specimen type")
    entry = table["specimens"].get(specimen.lower())
    rows.append({"label": _fixed(labels["sample_type"]), "value": _fixed(entry) if entry else specimen})
    when = _clock(fact.get("performed_start") or fact.get("occurred_at"))
    if when:
        rows.append({"label": _fixed(labels["collection_date"]), "value": when[0]})
        rows.append({"label": _fixed(labels["collection_time"]), "value": when[1]})
    if panel:
        rows.append({"label": _fixed(labels["test"]), "value": _fixed(panel["test"])})
    for row in rows:
        row["fact_ids"] = [fact["fact_id"]]
    return rows, [fact["fact_id"]]


def _result_rows(facts: list[dict]) -> tuple[list[dict], list[str]]:
    table = notes_table()
    reports = {}
    owners: dict[str, list[str]] = {}
    for fact in facts:
        for report in reports_in(fact):
            reports[report["reportId"]] = report
            owners.setdefault(report["reportId"], []).append(fact["fact_id"])
    if len(reports) != 1:
        return [], []
    report_id, report = next(iter(reports.items()))
    results = report.get("results") or []
    if not results or any(row.get("code") not in table["result_tests"] or row.get("value") not in table["result_values"]
                          for row in results):
        return [], []
    # 报告里逐项结果对应的事实（“Influenza A RNA: Detected.”）也算这张表的依据。
    item_ids = [fact["fact_id"] for fact in facts if fact.get("fact_type") == "result"
                and any(key in table["result_tests"] for key in fact.get("concept_keys") or [])]
    ids = list(dict.fromkeys([*owners[report_id], *item_ids]))
    rows = []
    for row in results:
        value = table["result_values"][row["value"]]
        rows.append({"label": _fixed(table["result_tests"][row["code"]]), "value": _fixed(value),
                     "tone": value.get("tone", "neutral"), "fact_ids": ids})
    return rows, ids


# “等结果期间先回家”是临时安排，不是治疗决定（2026-12-10 重跑时 AI 把它抽成了居家护理）。
INTERIM_CARE = re.compile(r"\b(?:while|until)\b[^.]*\bresults?\b[^.]*\b(?:pending|available|back|ready)\b", re.I)


def _decision_rows(facts: list[dict]) -> tuple[list[dict], list[str]]:
    table = notes_table()["decisions"]
    rows, ids = [], []
    for fact in facts:
        keys = [key for key in fact.get("concept_keys") or [] if key in table]
        if len(keys) != 1:
            continue
        entry = table[keys[0]]
        if entry["tone"] == "no" and not (fact.get("fact_type") == "order" and fact.get("is_negated")):
            continue
        if entry["tone"] == "yes" and (fact.get("fact_type") != "care_transition" or INTERIM_CARE.search(fact.get("text") or "")):
            continue
        if any(row["key"] == keys[0] for row in rows):
            continue
        rows.append({"key": keys[0], "text": _fixed(entry), "tone": entry["tone"], "fact_ids": [fact["fact_id"]]})
        ids.append(fact["fact_id"])
    order = list(table)
    rows.sort(key=lambda row: (0 if row["tone"] == "yes" else 1, order.index(row["key"])))
    for row in rows:
        row.pop("key")
    return rows, ids


def note_sections(event: dict, facts: list[dict]) -> list[dict]:
    """一步的结构化分节；每节 {"key", "type", ...}。标题由界面按 key 显示（界面固定句子有各语言译文）。"""
    sections: list[dict] = []
    kind = event.get("kind")
    if kind == "result":
        rows, ids = _result_rows(facts)
        if rows:
            sections.append({"key": "test_results", "type": "results", "rows": rows, "fact_ids": ids})
        return sections
    measurements, measured = _measurement_rows(facts)
    if measurements:
        sections.append({"key": "measurements", "type": "table", "rows": measurements, "fact_ids": measured})
    targets, panel, ordered = _targets(facts)
    samples, sampled = _sample_rows(facts, panel)
    if samples:
        if targets:
            sections.append({"key": "sample_tested_for", "type": "list", "intro": _fixed(panel["intro"]),
                             "items": targets, "fact_ids": ordered})
            sections.append({"key": "why_test", "type": "text", "text": _fixed(panel["why"]), "fact_ids": ordered})
        sections.append({"key": "sample_information", "type": "table", "rows": samples, "fact_ids": sampled})
    elif targets and kind == "assessment":
        media = notes_table()["media"].get(panel["key"]) or {}
        section = {"key": "tests_ordered", "type": "list", "intro": _fixed(panel["intro"]), "items": targets,
                   "note": _fixed(panel["explain"]), "fact_ids": ordered}
        if media:
            section["image"] = {"url": media["url"], "alt": _fixed(media["alt"])}
        sections.append(section)
    decisions, decided = _decision_rows(facts)
    if decisions:
        sections.append({"key": "treatment_decision", "type": "decisions", "rows": decisions, "fact_ids": decided})
    return sections


def apply_note_sections(events: list[dict], view: dict[str, Any]) -> None:
    facts = {fact["fact_id"]: fact for track in view.get("tracks") or []
             for activity in track.get("activities") or [] for fact in activity.get("facts") or []
             if fact.get("fact_id")}
    for event in events:
        if event.get("kind") == "message":
            continue
        rows = [facts[fact_id] for fact_id in event.get("fact_ids") or [] if fact_id in facts]
        sections = note_sections(event, rows)
        if sections:
            event["note_sections"] = sections


def note_texts(event: dict) -> list[str]:
    """分节里要显示的文字（给翻译收集用）。"""
    texts = []
    for section in event.get("note_sections") or []:
        for key in ("intro", "text", "note"):
            if section.get(key):
                texts.append(section[key])
        texts += list(section.get("items") or [])
        for row in section.get("rows") or []:
            texts += [row.get(key) for key in ("label", "value", "text") if row.get(key)]
        if (section.get("image") or {}).get("alt"):
            texts.append(section["image"]["alt"])
    return texts
