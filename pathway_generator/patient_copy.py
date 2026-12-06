"""Small, deterministic patient wording rules; clinical records stay unchanged.

These rules rephrase recorded statements. They do not add medical education,
interpret test values, decide treatment, or summarize an insulin prescription.
Unknown wording is preserved, with its full source fact still available.
"""
from datetime import date, datetime
from contextvars import ContextVar
from functools import wraps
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
    value = re.sub(r"\bthe patient was asked to\b", "you were asked to", value)
    value = re.sub(r"\b(directed|asked|told|advised|instructed|reminded|called|contacted) the patient\b", r"\1 you", value)
    value = re.sub(r"\b(will|would) contact the patient\b", r"\1 contact you", value)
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
    # No display rule may lose, add, or reorder a recorded numeric value.
    def clinical_numbers(text):
        text = re.sub(r"\bSARS-CoV-2\b|\bCOVID-19\b", "virus", text, flags=re.I)
        return re.findall(r"\d+(?:[.,]\d+)*", text)
    plain = plain_terms(value)
    if clinical_numbers(original) != clinical_numbers(plain):
        return _format_patient_times(original)
    # Conditions and absolute restrictions remain present even when a rule
    # above changes the subject from "the patient" to "you".
    for token in ("if", "unless", "only", "never", "without"):
        if len(re.findall(r"\b" + token + r"\b", original, re.I)) > len(re.findall(r"\b" + token + r"\b", plain, re.I)):
            return _format_patient_times(original)
    return _format_patient_times(plain)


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
