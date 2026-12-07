"""医护写给患者的消息：原样显示。

消息正文由写信的医护人员负责，不经 AI 改写、摘要或简化；需要别的语言时由页面逐句直接翻译（翻译仍经过
日期、数字、否定词核对）。这里只做两件事：从来源记录里原样取出消息（发信人行、主题行和正文各行），
以及用一次性写好的句式说明“谁在什么时候发来这条消息”。看不懂时由页面里的 AI 助手解释。
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .appointment_phrases import _clock, _date_text, _day, phrase_table as appointment_table, register_fixed
from .config import ROOT

PHRASES_PATH = ROOT / "data" / "knowledge" / "message-phrases-v1.json"
LANGS = ("en", "zh")
_MESSAGE_TYPE = re.compile(r"\b(?:message|letter)\b", re.I)


@lru_cache(maxsize=1)
def phrase_table() -> dict[str, Any]:
    return json.loads(Path(PHRASES_PATH).read_text(encoding="utf-8"))


def message_document(document: dict | None) -> dict | None:
    """来源记录是写给患者的消息或信件时，原样拆成发信人行、主题行和正文各行；否则 None。"""
    if not document or not _MESSAGE_TYPE.search(str(document.get("documentType") or "")):
        return None
    lines = [line.rstrip() for line in str(document.get("content") or "").splitlines()]
    header: dict[str, str] = {}
    body: list[str] = []
    for line in lines:
        match = re.match(r"\s*(From|Subject)\s*:\s*(.+)$", line)
        if match and not body:
            header[match.group(1).casefold()] = match.group(0).strip()
            continue
        if line.strip():
            body.append(line.strip())
    if not body:
        return None
    return {"from_line": header.get("from"), "subject_line": header.get("subject"), "lines": body,
            "author_role": document.get("author_role"), "sent_at": document.get("authored_at") or document.get("clinical_time")}


def _sender(role: Any) -> dict:
    table = phrase_table()
    return table["senders"].get(str(role or "").strip().casefold()) or table["unknown_sender"]


def _when(value: Any, lang: str) -> str | None:
    day = _day(value)
    if not day:
        return None
    time = _clock(value)
    when = appointment_table()["when"]
    return when["at"][lang].format(date=_date_text(day, lang), time=time) if time else when["date_only"][lang].format(
        date=_date_text(day, lang))


def phrase_lines(message: dict) -> dict[str, str] | None:
    """英文的标题和说明句（页面数据里的原文），同时登记固定译文；没有发送时间时返回 None。"""
    sender = _sender(message.get("author_role"))
    rendered = {}
    for lang in LANGS:
        when = _when(message.get("sent_at"), lang)
        if not when:
            return None
        text = phrase_table()["sentences"]["summary"][lang].format(when=when, sender=sender[lang])
        rendered[lang] = {"summary": text[0].upper() + text[1:] if lang == "en" else text,
                          "title": sender["title_" + lang]}
    for part in ("summary", "title"):
        register_fixed(rendered["en"][part], {lang: rendered[lang][part] for lang in LANGS if lang != "en"})
    return rendered["en"]
