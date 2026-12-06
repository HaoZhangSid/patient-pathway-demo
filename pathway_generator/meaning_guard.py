"""结果陈述的“有/无”核对：派生给患者的文字不能把某一项检出写成未检出，反之亦然。

现有检查只看输出里“有没有否定词”。原文“A 检出；B 和 C 未检出”被改写成“A 未检出”时，
否定词数量甚至相同，旧检查发现不了。这里按分句对齐：派生文字里每个陈述结果的分句，
找到原文中说的是同一项（共享最多主题词）的分句，两边的有/无必须一致。

只核对结果陈述（检出、发现、显示、确认、阳性、阴性、正常等），不核对“如果……就……”
这类条件句：条件里的否定与陈述的方向无关，交给原有的条件词检查。
找不到同一项的原文分句时不判定冲突（无法核对不等于写错），由调用方的其它检查负责。
"""
from __future__ import annotations

import re

_NEGATION = re.compile(
    r"\b(?:not|no|never|without|negative|absent|none|neither|nor|ruled out|excluded|free of)\b|n't\b", re.I)
_RESULT_VERB = re.compile(
    r"\b(?:detected|detect|found|find|findings?|showed|shows?|shown|seen|identified|confirmed|confirms?|present|"
    r"absent|positive|negative|normal|abnormal|signs?|evidence|grew|growth|isolated)\b", re.I)
_CONDITION = re.compile(r"\b(?:if|unless|until|whether|in case)\b", re.I)
# 句号、分号、问号、感叹号，以及“, but / whereas / however”这类转折，都是分句边界。
_SPLIT = re.compile(r"[.;!?](?:\s+|$)|,\s*(?:but|whereas|while|however)\s+|\s+(?:but|whereas)\s+", re.I)
_STOP = {
    "the", "and", "was", "were", "is", "are", "be", "been", "has", "have", "had", "for", "with", "this", "that",
    "your", "you", "our", "their", "her", "his", "its", "from", "into", "in", "on", "of", "to", "at", "by", "or",
    "a", "an", "as", "it", "also", "only", "any", "all", "both", "either", "yet", "still", "now",
    "sample", "samples", "specimen", "test", "tests", "testing", "result", "results", "report", "laboratory",
    "virus", "viruses", "rna", "dna", "panel", "signs", "sign", "evidence", "findings", "finding",
    "detected", "detect", "found", "find", "showed", "shows", "show", "shown", "seen", "identified", "confirmed",
    "confirms", "confirm", "present", "absent", "positive", "negative", "normal", "abnormal", "grew", "growth",
    "isolated", "not", "no", "never", "without", "none", "neither", "nor", "ruled", "out", "excluded", "free",
    "causes", "cause", "caused", "after", "before", "within", "days", "day", "hours", "hour", "weeks", "week", "that", "which", "who", "there", "here", "doctor", "physician", "message", "says",
}


def _normalise(text: str) -> str:
    # 同一检查项的常见别名先统一成一种写法，避免“SARS-CoV-2”和“COVID-19”被当成两项。
    from .patient_copy import _plain_test_words
    return _plain_test_words(text or "")


def clauses(text: str) -> list[str]:
    return [part.strip() for part in _SPLIT.split(_normalise(text)) if part and part.strip()]


def subject_tokens(clause: str) -> set[str]:
    """一个分句说的是哪一项：实词，加上“单字母型别”（influenza a / b、type 1）作为二元词。"""
    tokens: set[str] = set()
    words = re.findall(r"[A-Za-z][A-Za-z0-9'-]*|\d+", clause)
    for index, word in enumerate(words):
        lower = word.casefold()
        if word.isdigit() and (not index or words[index - 1].casefold() in _STOP):
            continue
        if index and (len(word) == 1 or word.isdigit()) and len(words[index - 1]) > 2:
            tokens.add(words[index - 1].casefold() + "_" + lower)
            tokens.discard(words[index - 1].casefold())
            continue
        if len(lower) >= 3 and lower not in _STOP:
            tokens.add(lower)
    # 带型别的词（influenza_a）出现时，单独的 influenza 不再参与匹配。
    for token in [token for token in tokens if "_" in token]:
        tokens.discard(token.split("_", 1)[0])
    return tokens


def result_subject(clause: str) -> set[str]:
    """结果说的是哪一项：“发现了 X”取动词后的对象；“X 被检出”取动词前的主语。

    “对 A、B、C 的检测发现了 A”前半句只是列出检查范围，不能把 B、C 也算成被发现的项。
    """
    match = _RESULT_VERB.search(clause)
    if not match:
        return subject_tokens(clause)
    tail = subject_tokens(clause[match.end():])
    return tail or subject_tokens(clause[:match.start()])


def _is_result_statement(clause: str) -> bool:
    return bool(_RESULT_VERB.search(clause)) and not _CONDITION.search(clause)


def _negated(clause: str) -> bool:
    return bool(_NEGATION.search(clause))


def polarity_conflicts(source: str, derived: str) -> list[str]:
    """返回派生文字中“有/无”与原文相反的分句；空列表表示未发现冲突。"""
    source_parts = [(result_subject(part), _negated(part)) for part in clauses(source) if _RESULT_VERB.search(part)]
    if not source_parts:
        return []
    conflicts = []
    for part in clauses(derived):
        if not _is_result_statement(part):
            continue
        subject = result_subject(part)
        if not subject:
            continue
        scored = [(len(subject & tokens), negated) for tokens, negated in source_parts]
        best = max(score for score, _ in scored)
        if best == 0:
            continue
        polarities = {negated for score, negated in scored if score == best}
        if _negated(part) not in polarities:
            conflicts.append(part)
    return conflicts


def keeps_result_polarity(source: str, derived: str) -> bool:
    return not polarity_conflicts(source, derived)
