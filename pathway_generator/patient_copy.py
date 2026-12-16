"""Small, deterministic patient wording rules; clinical records stay unchanged.

These rules rephrase recorded statements. They do not add medical education,
interpret test values, decide treatment, or summarize an insulin prescription.
Unknown wording is preserved, with its full source fact still available.
"""
from datetime import date, datetime
from contextvars import ContextVar
from functools import lru_cache, wraps
import re
from zoneinfo import ZoneInfo
from .plain_language import plain_terms


_TEXT_SCOPE = ContextVar("patient_text_scope", default=None)


def reuse_patient_text(function):
    """一次展示重建中复用相同短句，结束即释放，不跨患者或规则更新。"""
    @wraps(function)
    def wrapped(*args, **kwargs):
        if _TEXT_SCOPE.get() is not None:
            return function(*args, **kwargs)
        token = _TEXT_SCOPE.set({"values": {}, "bytes": 0})
        try:
            return function(*args, **kwargs)
        finally:
            _TEXT_SCOPE.reset(token)
    return wrapped


_HELSINKI = ZoneInfo("Europe/Helsinki")
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
_ISO_DATE_TOKEN = re.compile(
    r"(?<![\w/#=+-])(?P<value>\d{4}-\d{2}(?:-\d{2}"
    r"(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?)?)(?![\w/+:-])"
)


def _patient_datetime(value: str) -> str:
    """Format a source timestamp for a patient in Finnish local time."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return "date and time need checking"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_HELSINKI)
    else:
        parsed = parsed.astimezone(_HELSINKI)
    return (f"{_WEEKDAYS[parsed.weekday()]} {parsed.day} "
            f"{_MONTHS[parsed.month - 1]} {parsed.year} at {parsed:%H:%M}")


def _patient_date(value: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return "date needs checking"
    return f"{parsed.day} {_MONTHS[parsed.month - 1]} {parsed.year}"


def _patient_month(value: str) -> str:
    try:
        year, month = (int(part) for part in value.split("-", 1))
        date(year, month, 1)
    except (ValueError, OverflowError):
        return "month needs checking"
    return f"{_MONTHS[month - 1]} {year}"


def _format_patient_times(value: str) -> str:
    """Replace embedded ISO dates and timestamps without changing source records."""
    def readable(match: re.Match) -> str:
        raw = match.group("value")
        # A numeric range followed by a medicine/measurement unit is not a
        # date. URLs and record identifiers are excluded by the boundaries.
        if re.match(r"\s*(?:mg|mcg|µg|g|kg|ml|mmol/l|mmhg|units?)\b", value[match.end():], re.I):
            return raw
        if "T" in raw:
            return _patient_datetime(raw)
        return _patient_date(raw) if len(raw) == 10 else _patient_month(raw)
    formatted = _ISO_DATE_TOKEN.sub(readable, value)
    # An embedded timestamp commonly follows "at". Its expanded date needs
    # "on Wednesday ... at 10:00", rather than "at Wednesday ... at 10:00".
    return re.sub(r"\bat (?=(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday) \d{1,2} [A-Za-z]+ \d{4} at )",
                  "on ", formatted)


def patient_title(value: str) -> str:
    """标题只换词库里有来源的等义说法和时间格式；不按病例逐条对照改写。"""
    return _format_patient_times(plain_terms(value)) if value else value


def _plain_test_words(value: str) -> str:
    """检测名称的通俗说法统一来自患者词库（SARS-CoV-2、RNA、PCR 等）。"""
    return plain_terms(value or "")


def _complex_insulin(value: str) -> bool:
    return bool(re.search(r"insulin|pump|Lantus|NovoRapid", value, re.I)
                and re.search(r"\bunits?\b|bolus|basal|correction|dose|carbohydrate|ratio|factor", value, re.I))


def _preparation_text(value: str) -> str:
    """Shorten standalone food/water instructions without deriving a schedule.

    These two forms already state a procedure date and an explicit limit.
    Keep them intact if they contain a condition, another sentence, or any
    wording this small grammar does not recognise. Attribution remains in the
    underlying fact and original care record.
    """
    date = r"\d{1,2}\s+[A-Za-z]+\s+\d{4}"
    fasting = re.fullmatch(
        r"For (?:the|your) procedure on (?P<date>" + date + r")"
        r"(?: (?P<part>morning|afternoon|evening))?, no solid food is allowed from "
        r"(?P<start>midnight|\d{1,2}:\d{2})"
        r"(?: under the anaesthetist's instructions)?\.", value, re.I)
    if fasting:
        when = fasting.group("date")
        if fasting.group("part"):
            when += " (" + fasting.group("part") + ")"
        return f"Your procedure: {when}. No solid food from {fasting.group('start')}."
    water = re.fullmatch(
        r"Clear water is allowed until (?P<end>\d{1,2}:\d{2}) on (?P<date>" + date + r")"
        r" under the anaesthetist's instructions\.", value, re.I)
    if water:
        return f"You may drink clear water until {water.group('end')} on {water.group('date')}."
    return value


def _rescheduling_text(value: str) -> str:
    """Turn an authored booking notice into a patient-readable sentence."""
    match = re.match(
        r"^Rescheduling notice:\s*The service and patient agreed to move the appointment to "
        r"(?P<when>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2}))(?:\.\s*)?"
        r"(?P<rest>.*)$",
        value,
        re.I,
    )
    if not match:
        return value
    rest = match.group("rest").strip()
    # Keep the source timestamp unchanged until the final display pass. This
    # lets the existing numeric checks validate all factual wording first.
    text = f"The appointment was moved to {match.group('when')}."
    replaced = re.match(r"The old slot is replaced\.?\s*", rest, re.I)
    if replaced:
        text += " The earlier time is no longer active."
        rest = rest[replaced.end():]
    return f"{text} {rest}".strip()


def patient_text(value: str) -> str:
    scope = _TEXT_SCOPE.get()
    if scope is not None and value in scope["values"]:
        return scope["values"][value]
    result = _tidy_clause_end(_patient_text(value))
    # 通俗化规则只能换说法：某项结果的“有/无”变了就不用改写，退回原句。
    if isinstance(value, str) and isinstance(result, str) and result != value:
        from .meaning_guard import keeps_result_polarity
        if not keeps_result_polarity(value, result):
            result = _tidy_clause_end(value)
    if scope is not None and isinstance(value, str) and isinstance(result, str):
        size = len(value.encode("utf-8")) + len(result.encode("utf-8"))
        if size <= 16 * 1024 and len(scope["values"]) < 4096 and scope["bytes"] + size <= 2 * 1024 * 1024:
            scope["values"][value] = result
            scope["bytes"] += size
    return result


def _tidy_clause_end(value):
    """来源句拆成条款后常留下末尾逗号或分号；患者文字不显示这种断句残留。"""
    if not isinstance(value, str):
        return value
    # 以冒号结尾的最后一句只是引出下文的标签（如“Preparation recorded with the booking:”），
    # 下文已拆成别的事实；单独留下这半句对患者没有信息，去掉整句。前面必须还有完整的句子。
    value = re.sub(r"(?<=[.!?])\s+[^.!?:]{1,80}:\s*$", "", value)
    return re.sub(r"[\s,;:]+$", "", value)


def _patient_text(value: str) -> str:
    """把记录句的语法主语改成“你/您的医生”，术语只用词库替换。

    这里只有跨病例的语法规则；具体病例句子的通俗化由 AI 患者措辞完成并经核对，
    不在代码里按原句逐条写死。
    """
    if not value:
        return value
    original = value
    if _complex_insulin(value):
        return _format_patient_times(value)
    value = _rescheduling_text(value)
    value = _preparation_text(value)
    value = re.sub(r"^(?:Review|Plan|Decision|Assessment|Transfer instructions|Continuing follow-up|Recall responsibility|Communication):\s*", "", value, flags=re.I)
    return _voice(value, original)


# ---- 共用的患者口吻：列表、通知、首页卡、步骤详情都经过同一套规则 ----

# 内部来源编号（如 “(source doc-flu-004-pcr-report, revision original)”）只给医护核对用。
# 至少三段、全小写、用连字符连起来，且单独成句的词是系统编号。
_MACHINE_ID = re.compile(r"(?:(?<=[.!?])|^)\s*[a-z0-9]+(?:-[a-z0-9]+){2,}\.?(?=\s|$)")
_SOURCE_REF = re.compile(r"\s*\((?:source|sources|revision)\b[^()]*\)", re.I)
# “来源说……”只是转述的引子，去掉后剩下的才是对患者有用的内容。
_META_PREFIX = re.compile(r"^(?:The|This) (?:source|note|record|document)s? (?:says|states|shows|records|notes|documents|indicates) (?:that )?", re.I)
# 只讲“记录本身写没写”的分句：对患者没有可做的事，也不是医学结论。
_META_CLAUSE = re.compile(
    r"^(?:(?:and|but|although|however),?\s+)?(?:"
    # 不含 “This record does not name a medicine”：那句提醒患者先问清用药，是安全说明，不是空话。
    r"(?:the |this |that )?(?:source|note|document)s? (?:does|do|did) not (?:name|state|say|record|specify|give|provide|mention|include|list)\b"
    r"|it does not (?:name|state|record|specify|provide|mention|list)\b"
    r"|no [\w\s-]{1,40}? (?:is|are|was|were) (?:stated|named|specified|given|provided|documented) in the (?:note|source|record|document)\b"
    r"|(?:its|the|this) [\w\s-]{1,40}? (?:is|are|was|were) not (?:stated|provided|named|specified|documented)\b"
    # 讲记录本身的句子：来源怎样标记、这条记录何时由谁写成、记录“没有记载”什么。
    r"|(?:the |this )?(?:source|note|record|document|message|entry)s? (?:identifies|identified|lists|names|labels|refers to)\b"
    r"|this (?:message|note|record|document|report|entry|letter) was (?:authored|written|created|signed|recorded|sent|dated)\b"
    r"|this(?: [a-z]+)? (?:does|did) not (?:record|document|state|confirm in the record)\b"
    r"|no [\w\s-]{1,30}? (?:is|are|was|were) (?:given|stated|provided|specified)(?: for\b|\.|$)"
    # 说明文书本身的句子（“Document: Community nursing handover summary.”）
    r"|(?:document|source document|record type|document type)\s*:"
    # 记录里“有没有你的回复／和你通过电话”：讲的是记录本身，对患者没有可做的事。
    r"|there (?:is|was) no (?:record of )?(?:a |any )?(?:(?:tele)?phone )?(?:reply|response|contact|call|message)s? (?:from|with|to) you"
    # 只认整句就是这句话（可带 “for this review”）；后面接着说要做什么的句子不删。
    r"(?: (?:for|in|during) this [a-z ]{1,20})?\.?$"
    r")", re.I)
# 内部编号（episode-syn-flu-001、doc-flu-004-pcr-report 等）只给系统用。
_INTERNAL_ID = re.compile(r"\b(?:doc|arr|episode|source|fact|act|report|event|syn)-[a-z0-9]+(?:-[a-z0-9]+)+\b", re.I)
# 句中出现这些人时，“her/his”可能指别人，不改成“your”。
_OTHER_PERSON = re.compile(
    r"\b(?:she|he|him|spouse|wife|husband|partner|daughter|son|mother|father|parent|carer|caregiver|child|friend|"
    r"relative|nurse|doctor|physician|surgeon|clinician|midwife|therapist|staff|team|Mr|Mrs|Ms|Dr)\b", re.I)
_IMPERATIVE = re.compile(r"^(?:Please |Also )?(?:bring|take|wear|use|go|call|arrive|contact|keep|check|avoid|ask|tell|"
                         r"remember|return|show|put|leave|pack)\b", re.I)
_OBJECT_VERB = re.compile(r"\b(?:told|asked|called|gave|give|sent|send|helped|showed|reminded|contacted|advised|instructed|"
                          r"for|to|with|about|from|met|saw|examined)\s+$", re.I)


def _own_possessives(text: str) -> str:
    """说给患者本人听的分句里，“her/his + 名词”就是患者自己的东西。"""
    parts = re.split(r"((?<=[.!?])\s+|;\s+)", text)
    for index, part in enumerate(parts):
        if (not re.search(r"\b(?:her|his)\b", part, re.I) or _OTHER_PERSON.search(part)
                or not (re.search(r"\byour?\b", part, re.I) or _IMPERATIVE.match(part))):
            continue

        def own(match, part=part):
            if _OBJECT_VERB.search(part[:match.start()]):
                return match.group(0)
            return "Your" if match.group(0)[0].isupper() else "your"
        parts[index] = re.sub(r"\b(?:her|his)\b(?= (?:own |current |usual |preferred )?[a-z])", own, part, flags=re.I)
    return "".join(parts)


_UNSTATED = r"(?:is|are|was|were) not (?:stated|recorded|documented|given|named)"


def _unstated_subject(text: str) -> str:
    text = text.strip()
    if re.fullmatch(r"responsible (?:party|person|team|service)", text, re.I):
        return "who is responsible"
    return "the " + text


def _unknowns_in_plain_words(value: str) -> str:
    """整句只说“某项没有写明”时，改成“您的记录没有写……”，保留“不知道”这一信息。"""
    def sentence(match):
        first, second = match.group(1), match.group(2)
        parts = [_unstated_subject(first)] + ([_unstated_subject(second)] if second else [])
        return "Your records do not show " + " or ".join(parts) + "."
    return re.sub(r"(?:(?<=^)|(?<=[.!?]\s))The ([a-z][\w\s-]{1,40}?) " + _UNSTATED
                  + r"(?:,? and the ([a-z][\w\s-]{1,40}?) " + _UNSTATED + r")?\.(?=\s|$)", sentence, value)


# 指代患者的代词：句中已经在对“你”说话，又没有别的人时，“told her to …”里的 her 就是患者。
_OTHER_RELATIVE = re.compile(r"\b(?:daughter|son|wife|husband|partner|spouse|mother|father|parent|carer|caregiver|child|friend|relative|colleague)\b", re.I)


def _patient_pronouns(value: str) -> str:
    parts = re.split(r"((?<=[.!?])\s+)", value)
    for index, part in enumerate(parts):
        if _OTHER_RELATIVE.search(part):
            continue
        if re.search(r"\byou\b", part, re.I):
            part = re.sub(r"\b(told|asked|advised|instructed|reminded|directed|helped|showed) (?:her|him) to\b", r"\1 you to", part)
        # 患者自己的条件（“seek help if she cannot manage”），只换主语和情态动词，不改条件本身。
        if not re.search(r"\b(?:nurse|doctor|physician|surgeon|clinician|staff|team)\b", part, re.I):
            part = re.sub(r"\b(if|when|unless|until|or) (?:she|he) (cannot|can|could|should|must|will|would|may|might|does not|did not)\b",
                          r"\1 you \2", part)
            part = re.sub(r"\b(if|when|unless|until|or) (?:she|he) (is|was|has)\b",
                          lambda m: f"{m.group(1)} you " + {"is": "are", "was": "were", "has": "have"}[m.group(2)], part)
        parts[index] = part
    return "".join(parts)


_STAFF_OR_RELATIVE = re.compile(r"(?<![\w-])(?:nurse|doctor|physician|surgeon|clinician|midwife|therapist|physiotherapist|pharmacist|"
                                r"anaesthetist|anesthetist|radiologist|staff|daughter|son|wife|husband|partner|spouse|mother|father|"
                                r"parent|carer|caregiver|child|friend|relative|colleague|Mrs?|Ms|Dr)(?![\w-])", re.I)
_AUX = {"is": "are", "was": "were", "has": "have", "does": "do"}


def _whole_text_pronouns(value: str) -> str:
    # 没有出现任何其他人（医护、亲属）时，没有先行词的 she/her 就是患者本人。
    if _STAFF_OR_RELATIVE.search(value):
        return value
    if not re.search(r"\b(?:she|her|hers|herself|he|him|his|himself)\b", value, re.I):
        return value
    value = re.sub(r"\b(?:She|He) (is|was|has|does)\b", lambda m: "You " + _AUX[m.group(1)], value)
    value = re.sub(r"\b(?:she|he) (is|was|has|does)\b", lambda m: "you " + _AUX[m.group(1)], value)
    value = re.sub(r"\b(?:She|He)\b(?= (?:can|could|cannot|should|must|will|would|may|might|did|had|[a-z]+ed)\b)", "You", value)
    value = re.sub(r"\b(?:she|he)\b(?= (?:can|could|cannot|should|must|will|would|may|might|did|had|[a-z]+ed)\b)", "you", value)
    value = re.sub(r"\b(?:herself|himself)\b", "yourself", value)
    value = re.sub(r"\b(contact|call|tell|ask|remind|send|give|phone|book|see|help|show|invite) (?:her|him)\b", r"\1 you", value)
    value = re.sub(r"\b(?:Her|His)\b(?= [a-z])", "Your", value)
    value = re.sub(r"\b(?:her|his)\b(?= [a-z])", "your", value)
    return value


def _drop_record_meta(value: str) -> str:
    # 含 “Document: …” 的句子是在说明文书本身（交接摘要的标题），不是给患者的内容。
    stripped = re.sub(r"[^.!?]*\bDocument\s*:[^.!?]*[.!?]\s*", "", value)
    if stripped.strip():
        value = stripped
    sentences = re.split(r"(?<=[.!?])\s+", value)
    kept = []
    for sentence in sentences:
        pieces = re.split(r"(;\s+|,\s+(?=but\b))", sentence)
        clauses = [(pieces[i - 1] if i else "", pieces[i]) for i in range(0, len(pieces), 2)]
        result = []
        for separator, clause in clauses:
            stripped = clause.strip()
            if _META_CLAUSE.match(stripped) or _INTERNAL_ID.search(stripped):
                continue
            prefix = _META_PREFIX.match(stripped)
            if prefix and stripped[prefix.end():]:
                rest = stripped[prefix.end():]
                stripped = rest[0].upper() + rest[1:] if not result else rest
            result.append((separator if result else "", stripped))
        if not result:
            continue
        if len(result) == len(clauses) and all(clause == raw.strip() for (_, clause), (_, raw) in zip(result, clauses)):
            kept.append(sentence)  # 没有删改：标题、准备事项不补句号
            continue
        joined = "".join(separator + clause for separator, clause in result).strip()
        joined = re.sub(r"[\s,;]+$", "", joined)
        if joined and joined[-1] not in ".!?:":
            joined += "."
        kept.append(joined[0].upper() + joined[1:] if joined else joined)
    return " ".join(kept)


def _strip_markers(value: str) -> str:
    """模型偶尔把内部事实编号（“[fact-35ff…]”）和“芬兰本地时间”这类说明带进患者文字。"""
    value = re.sub(r"\s*\[(?:fact|event|act|source)-[0-9a-f]{6,}\]", "", value, flags=re.I)
    value = re.sub(r"\s*\((?:Finnish|Finland|Helsinki) (?:local )?time\)|,?\s*(?:Finnish|Finland|Helsinki) local time\b", "", value, flags=re.I)
    value = re.sub(r"\b(\d{2}(?:[.,]\d)?) C\b", "\\1 °C", value)
    # 前面已经说过的时间再来一句 “Scheduled local time: …” 时删掉这句重复。
    def repeat(match):
        times = re.findall(r"\d{1,2}:\d{2}", match.group(0))
        before = value[:match.start()]
        return "" if times and all(time in before for time in times) else match.group(0)
    value = re.sub(r"\s*Scheduled (?:local )?time:[^.]*\.", repeat, value)
    return value


def _strip_offsets(value: str) -> str:
    """时间后的时区写法（“12:42 (UTC+02:00)”“12:42+02:00”）对患者没有意义；芬兰时间已按本地显示。"""
    value = re.sub(r"\s*\(UTC[+-]\d{2}:?\d{2}\)", "", value)
    # ISO 时间（“…T10:00+03:00”）由后面的时间格式化按时区换算，这里不动。
    return re.sub(r"(?<![T\d:])(\d{1,2}:\d{2})\+\d{2}:\d{2}\b", r"\1", value)


def _voice(value: str, original: str) -> str:
    # 记录说明（来源编号、记录何时写成）里的数字不是医学内容；比较数字前原句也去掉同样的部分。
    baseline = _strip_markers(_strip_offsets(_SOURCE_REF.sub("", original)))
    baseline = _drop_record_meta(_unknowns_in_plain_words(baseline)) or baseline
    value = _strip_markers(_strip_offsets(_SOURCE_REF.sub("", value)))
    # 没有说明是哪些时间的“those hours”改成“营业时间以外”。
    if not re.search(r"\b\d{1,2}[:.]\d{2}\b|\bweekdays?\b", value, re.I):
        value = re.sub(r"\boutside (?:those|these|its|their) (?:opening )?hours\b", "outside opening hours", value)
    value = _unknowns_in_plain_words(value)
    value = _drop_record_meta(value) or value
    # 记录里的栏目标签（“Referral destination: …”）不是给患者的话；后面是完整句子时去掉标签。
    # 交接原文常把标签放在每句开头（“… handover: Document: …. Dressing care: The …”）。
    value = re.sub(r"(?:(?<=^)|(?<=[.!?]\s))(?:[A-Z][a-z]+(?:[ -](?:and|or|of|in|[a-z]+)){0,5}):\s+(?=(?:The|Your|You|A|An|This|These|No|On|At|In)\b)",
                   "", value)
    for _ in range(3):  # 连续的栏目标签（“Completion record: Reason for visit: …”）
        label = re.match(r"^(?:[A-Z][a-z]+(?:[ -](?:and|or|of|[a-z]+)){0,4}):\s+(?=(?:the|your|you|a|an|this|these|no|on|at|in)\b|[A-Z][a-z]+(?:[ -][a-z]+){0,4}:\s)", value, re.I)
        if not label:
            break
        rest = value[label.end():]
        value = rest[0].upper() + rest[1:]
    # These are grammatical changes to the recorded subject, not summaries.
    changes = [
        (r"^The patient and spouse\b", "You and your spouse"),
        (r"^The patient reports that her\b", "You report that your"),
        (r"^The patient reported that her\b", "You reported that your"),
        (r"^The patient reports that she\b", "You report that you"),
        (r"^The patient reported that she\b", "You reported that you"),
        (r"^The patient was told to\b", "You were told to"),
        (r"^The patient has\b", "You have"),
        (r"^The patient was\b", "You were"),
        (r"^The patient is\b", "You are"),
        (r"^The patient (had|can|must|should)\b", r"You \1"),
        (r"^The patient ([a-z]+ed)\b", r"You \1"),
        (r"^The physician\b", "Your doctor"),
        (r"^The (emergency|ward) physician\b", r"The \1 doctor"),
        (r"^The surgeon\b", "Your surgeon"),
    ]
    for pattern, replacement in changes:
        value = re.sub(pattern, replacement, value)
    # 句中第二句或分句里的“the patient is/was/has”同样只改语法主语，不改内容；
    # 例如“…; the patient is stable for home care.”→“…; you are stable for home care.”
    verbs = {"is": "are", "was": "were", "has": "have"}
    value = re.sub(r"(?<=[.!?]\s)The patient (is|was|has)\b", lambda match: "You " + verbs[match.group(1)], value)
    value = re.sub(r"(?<=[;,]\s)the patient (is|was|has)\b", lambda match: "you " + verbs[match.group(1)], value)
    value = re.sub(r"\band the patient (is|was|has)\b", lambda match: "and you " + verbs[match.group(1)], value)
    value = re.sub(r"(?<=[.!?]\s)The patient ([a-z]+ed)\b", r"You \1", value)
    value = re.sub(r"(?<=[;,]\s)the patient ([a-z]+ed)\b", r"you \1", value)
    value = re.sub(r"\band the patient ([a-z]+ed)\b", r"and you \1", value)
    value = re.sub(r"\bthe patient was asked to\b", "you were asked to", value)
    value = re.sub(r"\bthe patient (is|was|has)\b", lambda match: "you " + verbs[match.group(1)], value)
    value = re.sub(r"\bthe patient (can|cannot|could|should|must|will|would|may|might|needs to|had)\b", r"you \1", value)
    value = re.sub(r"\b(directed|asked|told|advised|instructed|reminded|called|contacted|booked|referred|sent|"
                   r"transferred|admitted|discharged|examined|saw|seen|gave|given|offered|invited|phoned|met|helped|showed|taught|"
                   r"expecting|expects|expected|allowing|allows|allowed|requiring|requires|required|placed|put|added|kept|moved|"
                   r"registered|enrolled|listed) the patient\b",
                   r"\1 you", value)
    value = re.sub(r"\b(will|would) contact the patient\b", r"\1 contact you", value)
    value = re.sub(r"\b(with|to|for|from) the patient\b(?!'s)", r"\1 you", value)
    value = re.sub(r"\b(?:The|the) patient's\b", lambda m: "Your" if m.group(0)[0] == "T" else "your", value)
    value = re.sub(r"\b(?:If|if) the patient has not heard\b", lambda m: ("If" if m.group(0)[0] == "I" else "if") + " you have not heard", value)
    # Keep the possessive aligned only when this exact patient's own packing
    # instruction was changed to "You" above. Do not reinterpret "their" in an
    # already second-person sentence or a relative/carer's belongings.
    if re.match(r"^The patient (?:should|must|can) (?:bring|take) their (?:current )?(?:medicine|medication) list\b", original):
        value = re.sub(r"^(You (?:should|must|can) (?:bring|take)) their\b", r"\1 your", value)
    value = re.sub(r"^The patient (reports|reported|says|said|denies|denied)\b",
                   lambda match: "You " + {"reports": "report", "says": "say", "denies": "deny"}.get(match.group(1), match.group(1)), value)
    value = re.sub(r"\bphysician documented\b", "doctor recorded", value)
    value = re.sub(r"\bYour doctor documented\b", "Your doctor recorded", value)
    value = re.sub(r"\bNursing staff\b", "The nursing staff", value)
    value = _own_possessives(value)
    value = _patient_pronouns(value)
    value = _whole_text_pronouns(value)
    # 并列结果里第二项不应带句首大写的冠词（“A and The COVID-19 virus”）。
    value = re.sub(r"\b(and|or) The\b", r"\1 the", value)
    # 同一次看医生只用一个日常说法：记录里的 “physician assessment/visit” 就是看医生。
    value = re.sub(r"\b([Pp])hysician(?:'s)? (?:assessment|appointment|visit)(?: (?:appointment|visit))?\b",
                   lambda match: ("D" if match.group(1) == "P" else "d") + "octor's appointment", value)
    value = re.sub(r"\b([Pp])hysician\b", lambda match: ("D" if match.group(1) == "P" else "d") + "octor", value)
    # 两项并列的检测结果用复数动词（“B virus and the COVID-19 virus were not detected”）。
    value = re.sub(r"\b([A-Za-z][\w-]*(?: [A-Z0-9][\w-]*)?(?: virus)?) and (the )?([\w-]+(?: virus)?) was (not )?(detected|found)\b",
                   lambda m: f"{m.group(1)} and {m.group(2) or ''}{m.group(3)} were {m.group(4) or ''}{m.group(5)}", value)
    # No display rule may lose, add, or reorder a recorded numeric value.
    def clinical_numbers(text):
        text = re.sub(r"\bSARS-CoV-2\b|\bCOVID-19\b", "virus", text, flags=re.I)
        return re.findall(r"\d+(?:[.,]\d+)*", text)
    plain = plain_terms(value)
    if clinical_numbers(baseline) != clinical_numbers(plain):
        return _format_patient_times(baseline)
    # Conditions and absolute restrictions remain present even when a rule
    # above changes the subject from "the patient" to "you".
    for token in ("if", "unless", "only", "never", "without"):
        if len(re.findall(r"\b" + token + r"\b", baseline, re.I)) > len(re.findall(r"\b" + token + r"\b", plain, re.I)):
            return _format_patient_times(baseline)
    return _format_patient_times(plain)


@lru_cache(maxsize=8192)
@lru_cache(maxsize=1)
def fixed_display_names() -> frozenset[str]:
    """名称表里写好的英文名：步骤名、一般流程里的步骤名、Clinical Notes 的标签和取值。"""
    import json
    from .config import ROOT
    names: set[str] = set()

    def collect(value):
        if isinstance(value, dict):
            if isinstance(value.get("en"), str):
                names.add(value["en"])
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)
    for name in ("step-names-v1.json", "clinical-notes-v1.json"):
        collect(json.loads((ROOT / "data" / "knowledge" / name).read_text(encoding="utf-8")))
    pathways = json.loads((ROOT / "data" / "knowledge" / "typical-pathways-v1.json").read_text(encoding="utf-8"))

    def titles(value):
        if isinstance(value, dict):
            if isinstance(value.get("title"), str) and "title_zh" in value:
                names.add(value["title"])
            for child in value.values():
                titles(child)
        elif isinstance(value, list):
            for child in value:
                titles(child)
    titles(pathways)
    return frozenset(names)


def patient_voice(value: str) -> str:
    """任何患者能看到的句子最后都经过这里：同一句话在哪里显示都一样。

    只去掉内部编号和“记录写没写”的说明、把第三人称改成“你”、套用有来源的词库；
    数字、条件词或检测结果的有/无一旦变化就退回原句（仅去掉内部编号）。
    """
    if not isinstance(value, str) or not value.strip() or not re.search(r"[A-Za-z]", value):
        return value
    # 固定名称表里已经定好的步骤名和 Clinical Notes 名称（如设计稿的 “PCR test results”）原样显示，
    # 不再按词库把 PCR 换成通俗说法；专业词由页面上的术语解释说明。
    if value in fixed_display_names():
        return value
    # 句子之间单独出现的系统编号（如报告编号 “flu-respiratory-virus-pcr”）不是给患者看的。
    value = _MACHINE_ID.sub("", value).strip() or value
    result = _tidy_clause_end(_voice(value, value))
    if result != value:
        from .meaning_guard import keeps_result_polarity
        if not keeps_result_polarity(value, result):
            result = _tidy_clause_end(_SOURCE_REF.sub("", value))
    # 原句以句号结尾时保留句号；_tidy_clause_end 只去逗号分号。
    return result or value


# 患者界面显示的文字字段；证据原文、医院原话和内部状态不在其中，保持原样。
_VOICE_KEYS = frozenset({
    "patient_text", "patient_title", "text", "detail", "headline", "description", "title", "body",
    "responsibility_text", "preparation", "result_lines", "lines", "texts", "notice", "facts_text",
    "summary", "reason", "message", "scope_text", "lead", "brief",
})
_VOICE_SKIP = frozenset({
    "record_roles", "evidence", "evidence_quotes", "evidence_text", "source_documents", "facts", "sources",
    "source_text", "quote", "quotes", "hospital_note", "language_status", "language_explanations",
    "field_changes", "previous_text", "current_text", "source_evidence", "explanations",
    "original_records", "control_records", "source_records", "content",
    # 医护写给患者的消息原样显示，问候语、落款都不改。
    "verbatim_message",
})


# 只含一句文字和来源引用的展示条目；带标题、状态等其它内容的条目不在此列。
_META_ITEM_KEYS = frozenset({"text", "fact_ids", "source_revision_refs", "visibility", "phrase", "source_keys"})


def is_record_meta(text: str) -> bool:
    """整段文字都只在讲记录本身写没写（或只是内部编号）。"""
    return bool(text.strip()) and not _drop_record_meta(text).strip()


def voice_display_tree(node):
    """就地整理一棵患者展示数据里的显示文字；返回同一对象。"""
    def walk(item, key):
        if isinstance(item, dict):
            for child_key, child in item.items():
                if child_key in _VOICE_SKIP:
                    continue
                if isinstance(child, str):
                    if child_key in _VOICE_KEYS:
                        item[child_key] = patient_voice(child)
                else:
                    walk(child, child_key)
        elif isinstance(item, list):
            # 整句只讲记录本身（如 “There is no record of a reply from you”）的条目对患者没有内容，整条去掉。
            item[:] = [child for child in item if not (isinstance(child, dict) and isinstance(child.get("text"), str)
                       and set(child) <= _META_ITEM_KEYS and is_record_meta(child["text"]))]
            for index, child in enumerate(item):
                if isinstance(child, str):
                    if key in _VOICE_KEYS:
                        item[index] = patient_voice(child)
                else:
                    walk(child, key)
    walk(node, "")
    return node


def source_responsibility(facts: list[dict]) -> tuple[str | None, str | None]:
    """Return a responsibility only when the source names the actor/action."""
    # New extractions carry a source-quoted responsibility. This works for
    # unfamiliar clinical roles without adding disease or profession branches.
    # The responsibility label does not make an item a pending patient task.
    explicit = sorted(facts, key=lambda fact: fact.get("authored_at") or "", reverse=True)
    for fact in explicit:
        party, text = fact.get("responsible_party"), fact.get("responsibility_text")
        if party not in {"patient", "care_team", "caregiver"} or not text:
            continue
        if not any(text in quote for quote in fact.get("evidence_quotes", [])):
            continue
        if fact.get("is_historical") or fact.get("is_negated") or fact.get("status") in {"cancelled", "stopped", "refuted"}:
            continue
        if party == "patient" and not fact.get("patient_action"):
            continue
        return {"patient": "You", "care_team": "Your care team", "caregiver": "Your caregiver"}[party], patient_text(text)
    patient_rows = []
    team_rows = []
    for fact in facts:
        text = re.sub(r"^[A-Za-z -]+:\s*", "", fact.get("text", ""))
        if re.search(r"^(?:The )?(?:ward |district |community |diabetes |anaesthesia )?(?:nurse|nursing staff|surgeon|physician|doctor|radiographer|pharmacist|physiotherapist|anaesthesia team|diabetes team|staff).{0,85}(?:will|must|is to|is responsible|are responsible|planned|requested|is assigned|are assigned|performed|recorded|reviewed|checked|changed|fitted|sent)", text, re.I):
            team_rows.append(text)
        elif fact.get("fact_type") == "instruction" and fact.get("patient_action") and (
            re.search(r"^(?:The patient (?:must|should|was instructed|was told|was asked)|Take|Do not|Leave|Wear|Bring|Use|Keep|Arrive|Omit|No solid food|Clear water|Rest|Have loading|For (?:the|your) procedure)", text, re.I)):
            patient_rows.append(text)
    if patient_rows:
        return "You", patient_text(patient_rows[0])
    if team_rows:
        return "Your care team", patient_text(team_rows[0])
    return None, None
