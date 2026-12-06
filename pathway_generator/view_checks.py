"""回归题库：拿已发布的患者页面数据去对作者写好的标准答案。

它不参与生成，也不告诉 AI 怎么写；只在开发时检查“患者最终看到的内容对不对”。
用法（对着正在运行的服务）：
    python -B -m pathway_generator.view_checks data/synthetic/lifecycle/influenza.patient-view-checks.json
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

_MONTHS = {name: index for index, name in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"), start=1)}
_ENGLISH_DATE = re.compile(r"(?<!\d)(\d{1,2}) (January|February|March|April|May|June|July|August|September|October|"
                           r"November|December)(?![A-Za-z])")
_ZH_DATE = re.compile(r"(\d{1,2})月(\d{1,2})日")
_EVENT_TEXT_KEYS = ("claims", "actions", "waiting", "detail_sections", "historical_plan_details")
_CURRENT_TEXT_KEYS = ("claims", "actions", "waiting")


def _items_text(items) -> list[str]:
    return [str(item.get("text") or "") for item in items or [] if isinstance(item, dict)]


def _events(view: dict) -> list[dict]:
    return list((view.get("patient_content") or {}).get("events") or [])


def _facts(view: dict) -> list[tuple[dict, dict]]:
    return [(activity, fact) for track in view.get("tracks") or [] for activity in track.get("activities") or []
            for fact in activity.get("facts") or []]


def _walk(value, key: str):
    if isinstance(value, dict):
        for name, item in value.items():
            if name == key:
                yield item
            yield from _walk(item, key)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item, key)


def event_texts(view: dict, current_only: bool = False) -> list[str]:
    """患者在路径步骤里能读到的文字；current_only 只取“现在的”部分（不含以前的安排和更多详情）。"""
    texts = []
    for event in _events(view):
        texts.append(str(event.get("title") or ""))
        summary = event.get("summary") or {}
        texts.append(str(summary.get("text") or ""))
        for key in (_CURRENT_TEXT_KEYS if current_only else _EVENT_TEXT_KEYS):
            texts.extend(_items_text(event.get(key)))
    return [text for text in texts if text]


def notification_texts(notifications: dict | list) -> list[str]:
    items = notifications.get("notifications") if isinstance(notifications, dict) else notifications
    return [str(item.get(key) or "") for item in items or [] for key in ("title", "body") if item.get(key)]


def _polarity(sentence: str) -> str | None:
    if re.search(r"\b(?:not detected|not found|negative|was not|were not)\b", sentence, re.I):
        return "not_detected"
    if re.search(r"\b(?:detected|found|positive|showed|confirms?)\b", sentence, re.I):
        return "detected"
    return None


def _check(check: dict, view: dict, notifications: dict | list, translations: dict[str, str]) -> tuple[bool, str]:
    kind = check["kind"]
    events = _events(view)
    if kind == "event_count":
        return len(events) == check["expected"], f"实际 {len(events)} 步：" + "；".join(str(e.get("title")) for e in events)
    if kind == "unique_event_titles":
        names = [re.sub(r"\W+", " ", str(e.get("title") or "")).strip().casefold() for e in events]
        repeated = sorted({name for name in names if names.count(name) > 1})
        return not repeated, "重复的步骤：" + "、".join(repeated) if repeated else "没有重复"
    if kind == "no_next_action":
        found = [value for value in _walk(view, "primary_next_action") if value]
        return not found, f"仍有下一步：{json.dumps(found[0], ensure_ascii=False)[:120]}" if found else "没有下一步"
    if kind == "appointment_slot":
        rows = [fact for _, fact in _facts(view) if fact.get("fact_type") == "appointment"
                and str(fact.get("scheduled_start") or "").startswith(check["start"])]
        if not rows:
            return False, f"找不到开始于 {check['start']} 的预约"
        if check.get("end") and not any(str(fact.get("scheduled_end") or "").startswith(check["end"]) for fact in rows):
            return False, f"开始时间对，但结束时间不是 {check['end']}"
        return True, f"找到 {len(rows)} 条"
    if kind == "contact_mode":
        modes = {((activity.get("patient_display") or {}).get("contact") or activity.get("contact") or {}).get("mode")
                 for activity, fact in _facts(view) if fact.get("fact_type") == "appointment"
                 and str(fact.get("scheduled_start") or "").startswith(check["start"])}
        return check["expected"] in modes, f"方式：{sorted(str(mode) for mode in modes)}"
    if kind == "result_polarity":
        name = re.compile(rf"\b(?:{check['name']})\b", re.I)
        others = re.compile(r"\binfluenza [AB]\b|\bSARS-CoV-2\b|\bCOVID-19\b", re.I)
        seen = []
        for _, fact in _facts(view):
            if fact.get("fact_type") != "result":
                continue
            for sentence in re.split(r"(?<=[.;])\s+", str(fact.get("text") or "")):
                mentioned = {match.group(0).casefold() for match in others.finditer(sentence)}
                if name.search(sentence) and len(mentioned) == 1:
                    polarity = _polarity(sentence)
                    if polarity:
                        seen.append(polarity)
        if not seen:
            return False, "页面数据里找不到这项结果"
        wrong = [value for value in seen if value != check["expected"]]
        return not wrong, f"{len(seen)} 处提到，{len(wrong)} 处与标准答案相反"
    if kind == "review_summary_not":
        texts = [str(value) for value in _walk(view, "review_summary_text") if value]
        bad = [text for text in texts if check["phrase"].casefold() in text.casefold()]
        return not bad, bad[0][:160] if bad else f"{len(texts)} 份报告说明都没有这句"
    if kind == "instruction_ended":
        rows = [e for e in events if e.get("kind") == check["event_kind"]]
        ended = [str(e.get("instruction_ended_at") or "") for e in rows]
        return any(value.startswith(check["until"]) for value in ended), f"有效期结束标记：{ended}"
    if kind == "forbidden_current_text":
        pattern = re.compile(check["pattern"], re.I)
        bad = [text for text in event_texts(view, current_only=True) if pattern.search(text)]
        return not bad, bad[0][:160] if bad else "没有出现"
    if kind == "required_text":
        pattern = re.compile(check["pattern"], re.I)
        found = any(pattern.search(text) for text in event_texts(view))
        return found, "页面步骤文字里找到" if found else "页面步骤文字里找不到"
    if kind == "forbidden_text":
        patterns = [re.compile(value, re.I) for value in check["patterns"]]
        bad = [(pattern.pattern, text) for text in event_texts(view) + notification_texts(notifications)
               for pattern in patterns if pattern.search(text)]
        return not bad, f"{len(bad)} 处，例如「{bad[0][1][:120]}」（{bad[0][0]}）" if bad else "没有出现"
    if kind == "translation_dates":
        bad = []
        for english, translated in translations.items():
            source = {(_MONTHS[month.lower()], int(day)) for day, month in _ENGLISH_DATE.findall(english)}
            shown = {(int(month), int(day)) for month, day in _ZH_DATE.findall(translated)}
            if source and shown - source:
                bad.append(translated)
        return not bad, f"{len(bad)} 句日期不一致" + (f"，例如「{bad[0][:80]}」" if bad else "")
    if kind == "translation_fallback_metric":
        from .content_translation import collect_texts
        texts = [text for text in collect_texts(view) if text.strip()]
        missing = [text for text in texts if text not in translations]
        return True, f"首屏 {len(texts)} 句中 {len(missing)} 句没有可用译文（显示英文）"
    return False, f"未知的题型 {kind}"


def run_checks(spec: dict, view: dict, notifications: dict | list, translations: dict[str, str]) -> list[dict]:
    results = []
    for check in spec["checks"]:
        try:
            passed, detail = _check(check, view, notifications, translations)
        except Exception as exc:  # 一道题出错不影响其他题
            passed, detail = False, f"检查出错：{type(exc).__name__}: {exc}"
        results.append({"id": check["id"], "passed": passed, "detail": detail, "why": check.get("why", "")})
    return results


def _fetch(url: str):
    with urllib.request.urlopen(url, timeout=300) as response:
        return json.load(response)


def main(argv: list[str]) -> int:
    spec_path = Path(argv[0]) if argv else Path("data/synthetic/lifecycle/influenza.patient-view-checks.json")
    base = argv[1] if len(argv) > 1 else "http://127.0.0.1:8782"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    patient = f"{base}/api/patients/{spec['patientId']}"
    view = _fetch(f"{patient}/pathway?audience=patient")
    notifications = _fetch(f"{patient}/notifications")
    translations = _fetch(f"{patient}/translations?lang=zh").get("translations", {})
    results = run_checks(spec, view, notifications, translations)
    sys.stdout.reconfigure(encoding="utf-8")
    for row in results:
        print(("通过  " if row["passed"] else "不通过") + f" {row['id']}: {row['detail']}")
    failed = [row for row in results if not row["passed"]]
    print(f"共 {len(results)} 题，{len(results) - len(failed)} 题通过，{len(failed)} 题不通过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
