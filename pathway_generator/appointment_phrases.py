"""预约和电话：状态加句式。

预约记录（HospitalArrangement）里的服务类型、联系方式、时间、地点和状态是结构化字段，
这里只读这些字段，不读 AI 写的句子。名称取自名称表，句子取自一次性写好的中英文句式，
空格里的值原样复制；时态在打开页面时按“这一版内容的时间”和预约状态选择，不写死在存储的文字里。
字段不全或名称表里没有这类预约时返回 None，调用方保持原来的显示。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .config import ROOT

PHRASES_PATH = ROOT / "data" / "knowledge" / "appointment-phrases-v1.json"
PLACE_NAMES_PATH = ROOT / "data" / "synthetic" / "lifecycle" / "provider-name-translations.json"
LANGS = ("en", "zh")
_HELSINKI = ZoneInfo("Europe/Helsinki")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_ZH_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
_DONE = {"completed", "performed", "fulfilled"}
_CANCELLED = {"cancelled", "stopped"}

# 按句式生成过的英文句子 → 各语言的固定译文。翻译接口先查这里，不送机器翻译。
_FIXED: dict[str, dict[str, str]] = {}


@lru_cache(maxsize=1)
def phrase_table() -> dict[str, Any]:
    return json.loads(Path(PHRASES_PATH).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _place_names() -> dict[str, dict[str, Any]]:
    try:
        names = json.loads(Path(PLACE_NAMES_PATH).read_text(encoding="utf-8")).get("names", {})
    except (OSError, ValueError):
        return {}
    return {key.casefold(): {"name": key, **value} for key, value in names.items()}


def _details(fact: dict) -> dict[str, Any]:
    return {str(row.get("name")): row.get("value") for row in fact.get("details") or [] if isinstance(row, dict)}


def arrangement_fact(activity: dict) -> dict | None:
    """活动里来自预约记录本身的结构化事实（带 arrangementId 的预约事实），取最新的一版。"""
    rows = [fact for fact in activity.get("facts") or []
            if fact.get("fact_type") == "appointment" and not fact.get("is_negated")
            and _details(fact).get("arrangementId")]
    rows.sort(key=lambda fact: str(fact.get("authored_at") or fact.get("received_at") or ""))
    return rows[-1] if rows else None


def service_name(service: str | None, mode: str | None, lang: str = "en") -> str | None:
    entry = (phrase_table()["services"].get(service or "") or {}).get("names", {}).get(mode or "")
    return entry.get(lang) if entry else None


def generic_name(lang: str = "en") -> str:
    """还没有结构化预约记录时的通用名称（名称表里固定的一项）。"""
    return phrase_table()["generic_name"][lang]


def arrangement_name(activity: dict, lang: str = "en") -> str | None:
    """活动对应预约在名称表里的名字；没有结构化服务类型和联系方式时返回 None。"""
    fact = arrangement_fact(activity)
    details = _details(fact) if fact else {}
    return service_name(details.get("serviceType"), details.get("contactMode"), lang) if fact else None


def _parse(value: Any) -> datetime | None:
    text = str(value or "")
    if "T" not in text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=_HELSINKI)).astimezone(_HELSINKI)


def _day(value: Any) -> tuple[int, int, int] | None:
    moment = _parse(value)
    if moment:
        return moment.year, moment.month, moment.day
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(value or ""))
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None


def _date_text(day: tuple[int, int, int], lang: str) -> str:
    weekday = datetime(*day).weekday()
    if lang == "zh":
        return f"{day[0]}年{day[1]}月{day[2]}日{_ZH_WEEKDAYS[weekday]}"
    return f"{_WEEKDAYS[weekday]} {day[2]} {_MONTHS[day[1] - 1]} {day[0]}"


def _clock(value: Any) -> str | None:
    moment = _parse(value)
    return f"{moment:%H:%M}" if moment else None


def _place_text(place: str, lang: str) -> str | None:
    """地点原样复制；中文按机构名称对照表逐段换成统一译名，有一段对不上就整段显示英文原文。"""
    if lang == "en":
        return place
    names = _place_names()
    parts = []
    for segment in [part.strip() for part in place.split(",") if part.strip()]:
        entry = names.get(segment.casefold())
        localized = entry.get(lang) if entry else None
        if not localized:
            return place
        parts.append(localized if entry.get("pair") is False or lang != "zh" else f"{localized}（{entry['name']}）")
    return "，".join(parts) if lang == "zh" else ", ".join(parts)


def arrangement_state(activity: dict, cutoff: Any) -> dict | None:
    """一次预约此刻的状态。只用结构化字段；缺服务类型或联系方式时返回 None。"""
    fact = arrangement_fact(activity)
    if not fact:
        return None
    details = _details(fact)
    service, mode = details.get("serviceType"), details.get("contactMode")
    if not service_name(service, mode):
        return None
    start = fact.get("scheduled_start") or details.get("scheduledStart")
    end = fact.get("scheduled_end") or details.get("scheduledEnd")
    if not _day(start):
        return None
    statuses = {str(activity.get("status") or ""), str(fact.get("status") or "")}
    reference = _parse(cutoff)
    if statuses & _DONE:
        status = "completed"
    elif statuses & _CANCELLED:
        status = "cancelled"
    else:
        last = _parse(end) or _parse(start)
        status = "unconfirmed" if reference and last and last <= reference else "planned"
    return {
        "arrangement_id": details.get("arrangementId"),
        "activity_id": activity.get("id"),
        "fact_id": fact.get("fact_id"),
        "service": service, "mode": mode, "status": status,
        "start": start, "end": end,
        "arrival": fact.get("arrival_time") or details.get("arrivalTime"),
        "place": details.get("location") if mode == "in_person" else None,
        # 是否需要空腹只认用词表里的取值；其它写法当作未知，不显示。
        "fasting": details.get("fasting") if details.get("fasting") in {"required", "not_required"} else None,
    }


def _when(state: dict, lang: str) -> str:
    when = phrase_table()["when"]
    date = _date_text(_day(state["start"]), lang)
    start, end = _clock(state["start"]), _clock(state["end"])
    if start and end and _day(state["end"]) == _day(state["start"]):
        return when["window"][lang].format(date=date, start=start, end=end)
    if start:
        return when["at"][lang].format(date=date, time=start)
    return when["date_only"][lang].format(date=date)


def _render(state: dict, lang: str) -> dict[str, list[str]]:
    """返回 {"status": [...], "actions": [...], "details": [...]}：状态句、患者现在要做的事、其余说明。"""
    sentences = phrase_table()["sentences"]
    service = phrase_table()["services"][state["service"]]
    name = service_name(state["service"], state["mode"], lang)
    result = {"status": [sentences["status_" + state["status"]][lang].format(name=name, when=_when(state, lang))],
              "actions": [], "details": []}
    planned = state["status"] == "planned"
    if state["mode"] == "in_person":
        if planned and _clock(state["arrival"]):
            result["actions"].append(sentences["arrive"][lang].format(arrival=_clock(state["arrival"])))
        place = _place_text(str(state["place"] or ""), lang) if state.get("place") else None
        if place:
            (result["actions"] if planned else result["details"]).append(sentences["place"][lang].format(place=place))
        if state.get("fasting") and state["status"] != "cancelled":
            key = "fasting_" + state["fasting"] + ("_planned" if planned else "_past")
            (result["actions"] if planned else result["details"]).append(sentences[key][lang])
    elif planned and state["mode"] == "phone" and service.get("caller"):
        result["actions"].append(sentences["phone_planned"][lang].format(caller=service["caller"][lang]))
    elif planned and state["mode"] == "video":
        result["actions"].append(sentences["video_planned"][lang])
    return result


def phrase_lines(state: dict) -> dict[str, list[str]]:
    """英文句子（页面数据里的原文），同时登记每句的固定译文。"""
    rendered = {lang: _render(state, lang) for lang in LANGS}
    # 同一次预约的各种状态都登记译文：通知里保存的是发布当时的说法（例如“已预约”），以后页面显示“已完成”时它仍要能翻译。
    for status in ("planned", "completed", "cancelled", "unconfirmed"):
        variant = rendered if status == state["status"] else {lang: _render({**state, "status": status}, lang)
                                                              for lang in LANGS}
        for part, lines in variant["en"].items():
            for index, text in enumerate(lines):
                _FIXED[text] = {lang: variant[lang][part][index] for lang in LANGS if lang != "en"}
    name = service_name(state["service"], state["mode"])
    _FIXED[name] = {lang: service_name(state["service"], state["mode"], lang) for lang in LANGS if lang != "en"}
    return rendered["en"]


def notification_text(state: dict) -> tuple[str, str]:
    """预约通知的名称和正文：名称取名称表，正文是这次发布时的状态句和当时要做的事。"""
    lines = phrase_lines(state)
    return service_name(state["service"], state["mode"]), " ".join([*lines["status"], *lines["actions"], *lines["details"]])


def register_fixed(text: str, translations: dict[str, str]) -> None:
    """登记一条按句式生成的英文和它的固定译文（用药、检查结果等句式库共用这一张表）。
    一条里有几句时也逐句登记：通知正文按句拼接，拆开后每句都要能找到固定译文。"""
    _FIXED[text] = translations
    english = re.split(r"(?<=[.!?])\s+", text)
    pieces = {lang: [piece for piece in re.split(r"(?<=[。！？])", value) if piece]
              for lang, value in translations.items()}
    if len(english) > 1 and all(len(value) == len(english) for value in pieces.values()):
        for position, sentence in enumerate(english):
            _FIXED[sentence] = {lang: value[position] for lang, value in pieces.items()}


def fixed_translation(text: str, lang: str) -> str | None:
    """句式生成的句子和名称表里的名称有固定译文；其他句子返回 None，照旧走翻译流程。"""
    hit = _FIXED.get(text, {}).get(lang)
    if hit:
        return hit
    if text == generic_name() and lang in phrase_table()["generic_name"]:
        return generic_name(lang)
    # 通知正文是几句句式拼起来的：每一句都有固定译文时，整段按句拼接译文，不送机器翻译。
    parts = re.split(r"(?<=[.!?])\s+", str(text or "").strip())
    if len(parts) > 1:
        localized = [_FIXED.get(part, {}).get(lang) for part in parts]
        if all(localized):
            return ("" if lang == "zh" else " ").join(localized)
    for service in phrase_table()["services"].values():
        for names in service["names"].values():
            if names.get("en") == text and names.get(lang):
                return names[lang]
    return None


# AI 写的句子里复述预约时间、状态或“将要打电话”的说法。句式已经给出这些，原句不再显示。
_RESTATES = re.compile(
    r"\b\d{1,2}[:.]\d{2}\b"
    r"|\b\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December)\b"
    r"|\b(?:will|would|is going to) (?:call|phone|contact|ring|see)\b"
    r"|\b(?:have|has|had) a booked\b|\b(?:is|are|was|were|been) (?:booked|scheduled|arranged|planned)\b"
    r"|\bbooked (?:for|at|on)\b|\bscheduled (?:for|at|on)\b|\bresponsible party\b|\bwaiting for\b",
    re.I)


_NO_ARRANGEMENT = re.compile(r"^\s*No\b|\bno (?:further|other|new|follow-up)\b|\bnot (?:yet )?(?:booked|arranged|scheduled|planned)\b", re.I)


def restates_arrangement(text: str, state: dict | None = None) -> bool:
    """句子在复述预约的时间、状态，或原样提到这次预约的地点（句式会给出地点）。
    “没有安排后续预约”这类否定说明不是复述，保留。"""
    if _NO_ARRANGEMENT.search(text or ""):
        return False
    if _RESTATES.search(text or ""):
        return True
    place = str((state or {}).get("place") or "").strip()
    return bool(place) and place.casefold() in (text or "").casefold()
