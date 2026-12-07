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
        if not current_only:
            # 原样显示的医护消息患者也看得到（发送当时的原话，不算“现在的”安排）。
            texts.extend(str(line) for line in (event.get("verbatim_message") or {}).get("lines") or [])
    return [text for text in texts if text]


def notification_texts(notifications: dict | list) -> list[str]:
    items = notifications.get("notifications") if isinstance(notifications, dict) else notifications
    return [str(item.get(key) or "") for item in items or [] for key in ("title", "body") if item.get(key)]


def _polarity(sentence: str) -> str | None:
    if re.search(r"\b(?:not detected|not found|negative|was not|were not|did not show|no evidence)\b", sentence, re.I):
        return "not_detected"
    if re.search(r"\b(?:detected|found|positive|showed|confirms?|grew)\b", sentence, re.I):
        return "detected"
    return None


def _page_keys(pages: dict[str, str], wanted) -> list[str]:
    """题目里的页面名：home、appointments 这类固定页；step:medication 指这一种步骤的全部步骤页；
    step:* 指全部步骤页；report:* 指全部报告详情页；* 指采集到的全部页面。"""
    keys = []
    for name in ([wanted] if isinstance(wanted, str) else wanted or ["*"]):
        if name == "*":
            keys.extend(pages)
        elif name.endswith(":*"):
            keys.extend(key for key in pages if key.startswith(name[:-1]))
        elif name.startswith("step:"):
            keys.extend(key for key in pages if key.startswith(name + ":"))
        elif name in pages:
            keys.append(name)
    return list(dict.fromkeys(keys))


def _lang_pages(check: dict, pages: dict | None) -> dict[str, str]:
    if pages is None:
        raise LookupError("没有采集页面文字（需要运行中的服务和 Playwright）")
    lang = check.get("lang", "en")
    if lang not in pages:
        raise LookupError(f"没有采集 {lang} 页面")
    return pages[lang]


def _block(text: str, start: str, end: str | None) -> str | None:
    found = re.search(start, text, re.I)
    if not found:
        return None
    rest = text[found.end():]
    stop = re.search(end, rest, re.I) if end else None
    return rest[:stop.start()] if stop else rest


def _sentences(text: str) -> list[str]:
    return [part.strip() for line in text.splitlines()
            for part in re.split(r"(?<=[.!?。！？])\s+", line) if part.strip()]


_APPOINTMENT_TITLE = re.compile(r"^(?:New appointment|Appointment (?:completed|updated|cancelled|changed)):\s*(.+?)"
                                r"(?:\s+and \d+ other (?:updates?|appointments?))?$")


def _page_check(kind: str, check: dict, pages: dict | None, notifications) -> tuple[bool, str] | None:
    if kind == "page_required":
        lang_pages = _lang_pages(check, pages)
        keys = _page_keys(lang_pages, check.get("pages"))
        if not keys:
            return False, f"没有采集到页面 {check.get('pages')}"
        patterns = [re.compile(value, re.I) for value in check.get("patterns") or [check["pattern"]]]
        missing = [f"{key} 缺「{pattern.pattern}」" for key in keys for pattern in patterns
                   if not pattern.search(lang_pages[key])]
        return not missing, "；".join(missing[:3]) if missing else f"{len(keys)} 个页面都有"
    if kind == "page_forbidden":
        lang_pages = _lang_pages(check, pages)
        patterns = [re.compile(value, re.I) for value in check.get("patterns") or [check["pattern"]]]
        bad = []
        for key in _page_keys(lang_pages, check.get("pages")):
            for pattern in patterns:
                for sentence in _sentences(lang_pages[key]):
                    if pattern.search(sentence):
                        bad.append(f"{key}：「{sentence[:100]}」")
                        break
        return not bad, f"{len(bad)} 处，例如 " + "；".join(bad[:2]) if bad else "没有出现"
    if kind == "page_only_on":
        lang_pages = _lang_pages(check, pages)
        allowed = set(_page_keys(lang_pages, check["pages"]))
        pattern = re.compile(check["pattern"], re.I)
        shown = [key for key, text in lang_pages.items() if pattern.search(text)]
        outside = [key for key in shown if key not in allowed]
        missing = [key for key in allowed if key not in shown]
        ok = not outside and not missing
        return ok, f"出现在：{shown or '无'}" + (f"；不该出现：{outside}" if outside else "") + (
            f"；该有却没有：{missing}" if missing else "")
    if kind == "page_block_forbidden":
        lang_pages = _lang_pages(check, pages)
        patterns = [re.compile(value, re.I) for value in check["patterns"]]
        keys = _page_keys(lang_pages, check["pages"])
        bad, seen = [], 0
        for key in keys:
            block = _block(lang_pages[key], check["start"], check.get("end"))
            if block is None:
                continue
            seen += 1
            bad.extend(f"{key}：{pattern.pattern}" for pattern in patterns if pattern.search(block))
        if not seen:
            return False, f"页面里找不到区块开头「{check['start']}」"
        return not bad, "区块里出现了 " + "；".join(bad[:3]) if bad else f"{seen} 个区块都没有"
    if kind == "term_variants":
        lang_pages = _lang_pages(check, pages)
        explained = pages.get(check.get("lang", "en") + "#glossary") or {}
        texts = []
        for key, text in lang_pages.items():
            for block in explained.get(key, []):
                text = text.replace(block, " ")
            texts.append(text)
        if check.get("lang", "en") == "en":
            texts += notification_texts(notifications)
        used = {}
        for variant in check["variants"]:
            pattern = re.compile(variant, re.I)
            count = sum(len(pattern.findall(text)) for text in texts)
            if count:
                used[variant] = count
        limit = check.get("max", 1)
        return len(used) <= limit, f"用了 {len(used)} 种说法：" + "、".join(f"{k}×{v}" for k, v in used.items())
    if kind == "appointment_names":
        items = notifications.get("notifications") if isinstance(notifications, dict) else notifications
        allowed = {name.casefold() for name in check["allowed"]}
        bad = []
        for item in items or []:
            if item.get("kind") != "appointment":
                continue
            match = _APPOINTMENT_TITLE.match(str(item.get("title") or ""))
            subject = match.group(1) if match else str(item.get("title") or "")
            if subject.casefold() not in allowed:
                bad.append(subject)
        return not bad, f"名称表以外的预约名：{bad}" if bad else "预约通知都用名称表里的名字"
    if kind == "repeated_sentences":
        lang_pages = _lang_pages(check, pages)
        min_words = check.get("min_words", 6)
        bad = []
        for key in _page_keys(lang_pages, check.get("pages")):
            seen = {}
            for sentence in _sentences(lang_pages[key]):
                if len(sentence.split()) < min_words:
                    continue
                norm = re.sub(r"\W+", " ", sentence).strip().casefold()
                seen[norm] = seen.get(norm, 0) + 1
            bad.extend(f"{key}：「{text[:80]}」×{count}" for text, count in seen.items() if count > 1)
        return not bad, f"{len(bad)} 句在同一页重复，例如 " + "；".join(bad[:2]) if bad else "同一页没有重复的句子"
    return None


def _check(check: dict, view: dict, notifications: dict | list, translations: dict[str, str],
           pages: dict | None = None) -> tuple[bool, str]:
    kind = check["kind"]
    page_result = _page_check(kind, check, pages, notifications)
    if page_result is not None:
        return page_result
    events = _events(view)
    if kind == "verbatim_message":
        # 写给患者的消息：消息步骤页上逐行显示来源消息的原文（英文页逐字相同）。
        if pages is None:
            raise LookupError("没有采集页面文字（需要运行中的服务和 Playwright）")
        quoted = pages.get(check.get("lang", "en") + "#verbatim") or {}
        documents = view.get("source_documents") or {}
        problems, checked = [], 0
        for index, event in enumerate(events, start=1):
            if event.get("kind") != "message":
                continue
            key = f"step:message:{index}"
            for source_key in event.get("source_keys") or []:
                content = str((documents.get(source_key) or {}).get("content") or "")
                lines = [line.strip() for line in content.splitlines() if line.strip()]
                if not lines:
                    continue
                checked += 1
                shown = [line.strip() for line in str(quoted.get(key) or "").splitlines() if line.strip()]
                missing = [line for line in lines if line not in shown]
                if missing:
                    problems.append(f"{key} 缺 {len(missing)} 行原文，例如「{missing[0][:60]}」")
        if not checked:
            return False, "没有找到消息步骤"
        return not problems, "；".join(problems) if problems else f"{checked} 条消息逐行照原文显示"
    if kind == "no_upcoming":
        summary = view.get("patient_summary") or {}
        upcoming = [item for item in summary.get("arrangements") or []] + (
            [summary["next_arrangement"]] if summary.get("next_arrangement") else [])
        return not upcoming, f"仍有 {len(upcoming)} 个即将到来的预约" if upcoming else "没有即将到来的预约"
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
        # among：同一病例里会并列出现的几项结果；一句话只提到其中一项时才读它的阳性或阴性，
        # 避免把“甲阳性、乙阴性”这类并列句判给错误的那一项。
        others = re.compile(rf"\b(?:{check.get('among') or check['name']})\b", re.I)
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
    if kind == "judgment_review":
        # 第 6 步：AI 对每条事实的类别、时间状态、否定、是否以前的情况、是否已把结果告诉患者和记录编号，
        # 要由第二个模型独立复核。
        # 记下每一次分歧；分歧必须已经取保守做法；没复核或复核失败的算不通过。结构化来源不经 AI 判断，不需要复核。
        documents = view.get("source_documents") or {}
        structured = set(check.get("structured_record_types")
                         or ["HospitalArrangement", "MedicationDispensing", "CommunityNursingClosure"])
        seen, agreed, missing, unchecked, disagreed, not_applied = set(), 0, [], [], [], []
        for _, fact in _facts(view):
            if fact.get("fact_id") in seen:
                continue
            seen.add(fact.get("fact_id"))
            if (documents.get(fact.get("source_key")) or {}).get("recordType") in structured:
                continue
            name = f"{fact.get('source_key')}「{(fact.get('text') or '')[:50]}」"
            review = fact.get("judgment_review")
            if not review:
                missing.append(name)
                continue
            if review.get("status") != "disagreed":
                if review.get("status") == "agreed":
                    agreed += 1
                else:
                    unchecked.append(name)
                continue
            fields = review.get("fields") or []
            second = review.get("second") or {}
            first = review.get("first") or {}
            disagreed.append(f"{name}：" + "、".join(
                f"{field}（{first.get('status' if field == 'timing' else field)}→{second.get(field if field != 'timing' else 'timing')}）"
                for field in fields))
            told = any(event.get("action") in {"discussion", "contact"} and event.get("recipient") in {"patient", "caregiver"}
                       for event in fact.get("report_events") or [])
            applied = {"timing": fact.get("status") == "unknown",
                       "historical": bool(fact.get("is_historical")),
                       "result_told": not told,
                       "identifier": not fact.get("explicit_id"),
                       "kind": fact.get("patient_text") == " ".join(fact.get("evidence_quotes") or [])}
            applied["negated"] = applied["kind"]
            if not all(applied.get(field, False) for field in fields):
                not_applied.append(name)
        total = agreed + len(disagreed) + len(unchecked) + len(missing)
        detail = f"{total} 条 AI 整理的事实：一致 {agreed}，分歧 {len(disagreed)}，未复核 {len(missing) + len(unchecked)}"
        if not_applied:
            detail += "；分歧未取保守做法：" + "；".join(not_applied[:3])
        if missing or unchecked:
            detail += "；例如未复核：" + "；".join((missing + unchecked)[:2])
        if disagreed:
            detail += "\n      分歧：" + "\n      分歧：".join(disagreed)
        return total > 0 and not (missing or unchecked or not_applied), detail
    return False, f"未知的题型 {kind}"


def _strings(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return [str(value)]


def run_checks(spec: dict, view: dict, notifications: dict | list, translations: dict[str, str],
               pages: dict | None = None) -> list[dict]:
    """pages 是患者实际看到的页面文字：{语言: {页面名: 文字}}，由 collect_pages 采集。"""
    results = []
    for check in spec["checks"]:
        try:
            if chr(8) in "".join(_strings(check)):
                # JSON 里单词边界只写一个反斜杠加 b 时会被读成退格字符，模式永远对不上。
                raise ValueError("题目的模式里有退格字符（JSON 里的单词边界要写成两个反斜杠加 b）")
            passed, detail = _check(check, view, notifications, translations, pages)
        except Exception as exc:  # 一道题出错不影响其他题
            passed, detail = False, f"检查出错：{type(exc).__name__}: {exc}"
        results.append({"id": check["id"], "passed": passed, "detail": detail, "why": check.get("why", "")})
    return results


def _fetch(url: str):
    with urllib.request.urlopen(url, timeout=300) as response:
        return json.load(response)


_FIXED_PAGES = ("home", "history", "appointments", "reports", "updates", "care", "contact")
_PAGE_CHECKS = {"page_required", "page_forbidden", "page_only_on", "page_block_forbidden", "term_variants",
                "repeated_sentences", "verbatim_message"}


def collect_pages(base: str, patient_id: str, view: dict, langs) -> dict[str, dict[str, str]]:
    """用无界面浏览器打开患者页面，展开所有折叠区，读出患者能看到的文字。"""
    from playwright.sync_api import sync_playwright  # 只在需要页面题时才用

    root = f"{base}/patient/{patient_id}"
    steps = [(f"step:{event.get('kind')}:{index}", f"step?event_id={event['event_id']}")
             for index, event in enumerate(_events(view), start=1)]
    pages: dict[str, dict[str, str]] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        verbatim: list[str] = []
        glossary: list[list[str]] = []

        def read(path: str, lang: str) -> str:
            page.goto(f"{root}/{path}{'&' if '?' in path else '?'}lang={lang}")
            return settle()

        def settle() -> str:
            try:  # 中文页可能还在等翻译；等不到也读当前显示的文字，由题目判断对错
                page.wait_for_load_state("networkidle", timeout=90_000)
            except Exception:
                pass
            page.wait_for_timeout(500)
            page.evaluate("document.querySelectorAll('details').forEach((d) => { d.open = true; })")
            # 原样显示的医护原话（[data-verbatim]）不是系统写的文字：另存起来核对是否逐行照原文，
            # 其余题目（说法统一、重复句、禁用词）只看系统生成的文字。
            verbatim.append(page.evaluate(
                "Array.from(document.querySelectorAll('main [data-verbatim]')).map((n) => n.innerText).join('\\n')"))
            page.evaluate("document.querySelectorAll('main [data-verbatim]').forEach((n) => { n.style.display = 'none'; })")
            # “解释这些词”区本来就是用一个名称解释另一个名称（如原话里的 SARS-CoV-2），说法统一题不计它；其它题照常看。
            glossary.append(page.evaluate(
                "Array.from(document.querySelectorAll('main .patient-word-help-toggle')).map((n) => n.innerText)"))
            main_node = page.query_selector("main")
            return main_node.inner_text() if main_node else page.inner_text("body")

        for lang in langs:
            texts = {}
            for name in _FIXED_PAGES:
                texts[name] = read("" if name == "home" else name, lang)
            quoted, explained = {}, {}
            for key, path in steps:
                texts[key] = read(path, lang)
                if verbatim[-1]:
                    quoted[key] = verbatim[-1]
                if glossary[-1]:
                    explained[key] = glossary[-1]
            read("reports", lang)
            buttons = page.locator("text=" + ("查看结果和解释" if lang == "zh" else "View result and explanation"))
            for index in range(buttons.count()):
                read("reports", lang)
                page.locator("text=" + ("查看结果和解释" if lang == "zh" else "View result and explanation")).nth(index).click()
                texts[f"report:{index + 1}"] = settle()
            pages[lang] = texts
            pages[lang + "#verbatim"] = quoted
            pages[lang + "#glossary"] = explained
        browser.close()
    return pages


def main(argv: list[str]) -> int:
    spec_path = Path(argv[0]) if argv else Path("data/synthetic/lifecycle/influenza.patient-view-checks.json")
    base = argv[1] if len(argv) > 1 else "http://127.0.0.1:8782"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    patient = f"{base}/api/patients/{spec['patientId']}"
    view = _fetch(f"{patient}/pathway?audience=patient")
    notifications = _fetch(f"{patient}/notifications")
    translations = _fetch(f"{patient}/translations?lang=zh").get("translations", {})
    langs = sorted({check.get("lang", "en") for check in spec["checks"] if check["kind"] in _PAGE_CHECKS})
    pages = collect_pages(base, spec["patientId"], view, langs) if langs else None
    results = run_checks(spec, view, notifications, translations, pages)
    sys.stdout.reconfigure(encoding="utf-8")
    for row in results:
        print(("通过  " if row["passed"] else "不通过") + f" {row['id']}: {row['detail']}")
    failed = [row for row in results if not row["passed"]]
    print(f"共 {len(results)} 题，{len(results) - len(failed)} 题通过，{len(failed)} 题不通过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
