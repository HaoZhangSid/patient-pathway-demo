"""维护中的患者词汇；只整理表达，不决定诊断、治疗或用药。

术语替换仅限词库内的等义表达，解释保存在独立字段，不混进处方。
难句提示是整理线索，不是患者能否理解的评分或医学事实校验。
"""
from functools import lru_cache
import json
from pathlib import Path
import re


_CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "knowledge" / "patient-language-v1.json"
LANGUAGE_VERSION = "patient-language-1.0.10"
_WORD = re.compile(r"\b[\w]+(?:[-'][\w]+)*\b")
_ABBREVIATION = re.compile(r"\b[A-Z][A-Z0-9]{1,5}(?:-[A-Z0-9]{1,5})?\b")
_COMMON_ABBREVIATIONS = {"MRI", "CT", "NHS", "COVID", "COVID-19", "ID", "SMS", "PDF", "URL", "UK", "FI", "GB", "GP", "AM", "PM"}
_MEDICAL_WORD = re.compile(r"\b[a-z]+(?:ectomy|ostomy|scopy|rrhagia|aesthesia|esthesia|aemia|emia|itis|uria)\b", re.I)
# 这些是跨疾病的记录句式，提示已有 AI 再整理，并不在这里推断检查结论。
# 即使已把 osteomyelitis 换成 bone infection，diagnostic of 仍可能难懂。
_CLINICAL_PHRASES = tuple((identifier, re.compile(pattern, re.I)) for identifier, pattern in (
    ("diagnostic_of", r"\b(?:findings?\s+)?diagnostic\s+of\b"),
    ("marrow_findings", r"\b(?:bone\s+)?marrow\s+(?:signals?|signs?|oedema|edema|abnormalit(?:y|ies)|changes?)\b"),
    ("clinically_indicated", r"\bclinically\s+(?:not\s+)?indicated\b"),
    ("oral_intake", r"\boral\s+intake\b"),
))


@lru_cache(maxsize=1)
def _catalog():
    data = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    if data.get("version") != LANGUAGE_VERSION:
        raise ValueError("患者词汇版本与代码不一致")
    sources = {item["sourceId"]: item for item in data["sources"]}
    entries = []
    identities = set()
    for entry in data["terms"]:
        if entry["termId"] in identities or entry["sourceId"] not in sources:
            raise ValueError("患者词汇包含重复编号或不存在的来源")
        identities.add(entry["termId"])
        if entry["mode"] not in {"replace", "explain"}:
            raise ValueError("患者词汇的整理方式无效")
        if entry["mode"] == "replace" and not entry.get("replacement"):
            raise ValueError("等义词条缺少患者表达")
        pattern = re.compile(r"(?<![\w-])(?:" + entry["pattern"] + r")(?![\w-])", re.I)
        context = re.compile(entry["contextPattern"], re.I) if entry.get("contextPattern") else None
        entries.append((entry, pattern, context))
    return tuple(entries), sources


def _protected_medicine(text: str) -> bool:
    """剂量和泵方案保留字面；旁注仍可以解释其中的术语。"""
    if (re.search(r"\b(?:insulin|pump|Lantus|NovoRapid)\b", text, re.I)
            and re.search(r"\bunits?\b|bolus|basal|correction|dose|carbohydrate|ratio|factor", text, re.I)):
        return True
    return bool(re.search(r"\d(?:[\d.,]*)\s*(?:mg|mcg|µg|μg|g|ml|units?|IU)\b", text, re.I)
                and re.search(r"\b(?:take|give|inject|dose|prescription|tablet|capsule|medicine|medication|antibiotic)\w*\b", text, re.I))


def _already_explained(text: str, match: re.Match, entry: dict) -> bool:
    nearby = text[max(0, match.start() - 100):match.end() + 140].casefold()
    return any(hint.casefold() in nearby for hint in entry.get("plainHints", []))


def plain_terms(text: str) -> str:
    """用等义日常词整理文字；未知内容、剂量、条件及否定保持原样。"""
    if not text or not isinstance(text, str):
        return text
    return _plain_terms_cached(text)


@lru_cache(maxsize=16384)
def _plain_terms_cached(text: str) -> str:
    if _protected_medicine(text):
        return text
    result = text
    for entry, pattern, context in _catalog()[0]:
        if entry["mode"] != "replace" or (context and not context.search(result)):
            continue

        def replace(match: re.Match) -> str:
            # 已经有就地解释时保留医学原词，避免“骨感染（骨感染）”。
            if _already_explained(result, match, entry):
                return match.group(0)
            replacement = entry["replacement"]
            word = match.group(0)
            # 全大写缩写（PCR、RNA）本身总是大写；只有在句首时替换词才大写。
            acronym = word[:2].isupper()
            sentence_start = not result[:match.start()].strip() or result[:match.start()].rstrip()[-1] in ".!?:"
            if word[0].isupper() and (not acronym or sentence_start):
                replacement = replacement[0].upper() + replacement[1:]
            return replacement

        result = pattern.sub(replace, result)
    return result


def term_explanations(text: str) -> list[dict]:
    """返回去重的词义及来源；不把词义变成患者的新事实或护理要求。"""
    if not text:
        return []
    entries, sources = _catalog()
    found = []
    for entry, pattern, context in entries:
        if context and not context.search(text):
            continue
        match = pattern.search(text)
        if not match:
            continue
        source = sources[entry["sourceId"]]
        found.append((match.start(), {
            "term_id": entry["termId"],
            "term": match.group(0),
            "mode": entry["mode"],
            "explanation": entry["explanation"],
            "source_id": source["sourceId"],
            "source_title": source["title"],
            "source_url": source["url"],
            "publisher": source["publisher"],
        }))
    # 同一个词（如 PCR）会被几条词条匹配；患者只需要看到一次解释。
    seen, unique = set(), []
    for _, item in sorted(found, key=lambda item: item[0]):
        key = item["term"].casefold()
        common = {"test", "tests", "testing", "blood", "sample", "samples", "the", "of", "a", "and", "virus", "level"}
        words = set(re.findall(r"[\w-]+", key)) - common
        if not words or not any(words & set(re.findall(r"[\w-]+", other)) for other in seen):
            seen.add(key)
            unique.append(item)
    return unique


def language_issues(text: str) -> list[str]:
    """提示需要整理的术语和句式，不声称能识别所有陌生医学词。

    先作安全词转换，因此 MRI 等普通检查名及简单结果不会反复调用 AI。
    复杂处方依靠独立词义旁注解释，不要求 AI 缩写或重新排列其方案。
    """
    if not text or _protected_medicine(text):
        return []
    value = plain_terms(text)
    issues = []
    known_spans = []
    for entry, pattern, context in _catalog()[0]:
        if context and not context.search(value):
            continue
        for match in pattern.finditer(value):
            known_spans.append((match.start(), match.end()))
            if not _already_explained(value, match, entry):
                issues.append("unexplained_term:" + entry["termId"])
    for match in _MEDICAL_WORD.finditer(value):
        if not any(start <= match.start() < end for start, end in known_spans):
            issues.append("medical_word:" + match.group(0).casefold())
    for identifier, pattern in _CLINICAL_PHRASES:
        if pattern.search(value):
            issues.append("clinical_phrase:" + identifier)
    # 全大写的普通标题不应把每个词误认为医学缩写。
    letters = [letter for letter in value if letter.isalpha()]
    all_caps_heading = bool(letters) and all(letter.isupper() for letter in letters) and len(value.split()) > 2
    if not all_caps_heading:
        for match in _ABBREVIATION.finditer(value):
            if match.group(0) in _COMMON_ABBREVIATIONS:
                continue
            # G6、G7、A12 等型号片段不是要求 AI 展开释义的医学缩写。
            # ABPI 无数字，HbA1c 有独立词条，两者的解释检查均保留。
            if re.fullmatch(r"[A-Z]{1,2}\d{1,3}", match.group(0)):
                continue
            if any(start <= match.start() < end for start, end in known_spans):
                continue
            before = value[max(0, match.start() - 100):match.start()]
            after = value[match.end():match.end() + 100]
            if (re.search(r"[A-Za-z][A-Za-z -]{8,}\s*\($", before)
                    or re.match(r"\s*\((?:[^()]*)[a-z][^()]*\)", after)):
                continue
            issues.append("unexplained_abbreviation:" + match.group(0))
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", value):
        if len(_WORD.findall(sentence)) > 28:
            issues.append("long_sentence")
        if len(re.findall(r"\b(?:if|unless|until|provided|otherwise|except|only when)\b", sentence, re.I)) >= 3:
            issues.append("dense_clause")
    if re.search(r"\b(?:the patient (?:is|was|should|must|will|has|had)|patient (?:was|is|should|must)|he/she)\b", value, re.I):
        issues.append("impersonal_language")
    return list(dict.fromkeys(issues))
