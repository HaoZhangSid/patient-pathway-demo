"""检查结果：状态加句式。

检验系统里的结果本来就是结构化的（FHIR DiagnosticReport / Observation）。来源报告随附的 diagnosticReport
条目由代码原样附在事实明细里，这里只读这些字段，不读 AI 写的句子：检测项目、检出与否、采样部位和报告
状态原样填进一次性写好的中英文句式，名称取自名称表（与患者用词库的标准说法一致）。名称表里没有的项目、
取值、采样部位，或报告已撤回（entered-in-error）时返回 None，调用方保持原来的显示。
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .appointment_phrases import register_fixed
from .config import ROOT

PHRASES_PATH = ROOT / "data" / "knowledge" / "result-phrases-v1.json"
LANGS = ("en", "zh")
_DETAIL_NAME = "diagnostic Report"


@lru_cache(maxsize=1)
def phrase_table() -> dict[str, Any]:
    return json.loads(Path(PHRASES_PATH).read_text(encoding="utf-8"))


def reports_in(fact: dict) -> list[dict]:
    """事实明细里原样附带的结构化检验报告。"""
    found = []
    for row in fact.get("details") or []:
        if not isinstance(row, dict) or row.get("name") != _DETAIL_NAME:
            continue
        try:
            value = json.loads(row.get("value") or "")
        except (TypeError, ValueError):
            continue
        for report in value if isinstance(value, list) else [value]:
            if isinstance(report, dict) and report.get("reportId"):
                found.append(report)
    return found


def report_state(report: dict, source_key: str | None = None) -> dict | None:
    """可以套句式的报告；字段不全、不在名称表里或报告已撤回时返回 None。"""
    table = phrase_table()
    results = report.get("results") or []
    if (report.get("status") not in table["statuses"] or report.get("panel") not in table["panels"]
            or report.get("specimen") not in table["specimens"] or not results
            or any(row.get("code") not in table["tests"] or row.get("value") not in table["values"] for row in results)
            or len({row.get("code") for row in results}) != len(results)):
        return None
    return {"report": report, "source_key": source_key}


def _render(state: dict, lang: str) -> dict[str, list[str]]:
    """{"summary": [...], "results": [...], "report": [...]}：一句总结、逐项结果、检测与报告状态。"""
    table, report = phrase_table(), state["report"]
    sentences = table["sentences"]
    panel = table["panels"][report["panel"]][lang]
    results = [sentences["result"][lang].format(test=table["tests"][row["code"]][lang],
                                                value=table["values"][row["value"]][lang])
               for row in report["results"]]
    found = [table["tests"][row["code"]][lang] for row in report["results"] if row["value"] == "detected"]
    joiner = table["joiners"]["and"][lang]
    summary = (sentences["summary_found" if len(found) == 1 else "summary_found_many"][lang].format(panel=panel, found=joiner.join(found)) if found
               else sentences["summary_none"][lang].format(panel=panel))
    # 最终报告是常态，“Report status: final” 对患者没有信息；只有更正等状态才写出来。
    status = sentences["report_final" if report["status"] == "final" else "report"][lang].format(panel=panel, specimen=table["specimens"][report["specimen"]][lang],
                                             status=table["statuses"][report["status"]][lang])
    return {"summary": [summary], "results": results, "report": [status], "name": [panel]}


def phrase_lines(state: dict) -> dict[str, list[str]]:
    """英文句子（页面数据里的原文），同时登记每句的固定译文。"""
    rendered = {lang: _render(state, lang) for lang in LANGS}
    for part, lines in rendered["en"].items():
        for index, text in enumerate(lines):
            register_fixed(text, {lang: rendered[lang][part][index] for lang in LANGS if lang != "en"})
    for names in (phrase_table()["panels"], phrase_table()["tests"]):
        for entry in names.values():
            register_fixed(entry["en"], {lang: entry[lang] for lang in LANGS if lang != "en"})
    return rendered["en"]


def restates_result(text: str, state: dict) -> bool:
    """句子在复述这份报告里某一项的检出与否（提到检测项目，并说了检出或未检出）。"""
    lowered = str(text or "").casefold()
    names = {
        "influenza_a_rna": r"\binfluenza a\b", "influenza_b_rna": r"\binfluenza b\b",
        "sars_cov_2_rna": r"\bsars-cov-2\b|\bcovid-19\b",
    }
    mentioned = any(re.search(names.get(row["code"], r"(?!)"), lowered) for row in state["report"]["results"])
    polarity = re.search(r"\b(?:detected|found|finds?|negative|positive|show(?:s|ed)?|present|absent)\b", lowered)
    return bool(mentioned and polarity)
