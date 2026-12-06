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


_TITLES = {
    "reported symptoms and findings": "Symptoms you reported",
    "health background and findings": "Your health background",
    "physician assessment": "Doctor's assessment",
    "physician assessment booking": "Doctor's appointment",
    "physician call window": "Doctor's call",
    "physician result review": "Doctor's review of your results",
    "respiratory results message": "Message about your test results",
    "glucose monitoring after handover": "Blood glucose checks by the nurse",
    "perioperative capillary glucose monitoring": "Blood glucose checks around surgery",
    "foot magnetic resonance imaging": "MRI scan of your foot",
    "left-foot mri": "MRI scan of your foot",
    "foot radiograph": "Foot X-ray",
    "left-foot radiograph": "Foot X-ray",
    "foot soft-tissue ultrasound": "Foot ultrasound scan",
    "foot ultrasound": "Foot ultrasound scan",
    "deep tissue culture": "Wound sample results",
    "flucloxacillin susceptibility testing": "Which antibiotic the sample responds to",
    "preoperative solid-food fasting": "Food before your procedure",
    "preoperative clear-water permission": "Water before your procedure",
    "pre-transfer fasting and diabetes confirmation": "Waiting to go to your procedure",
    "pump basal prescription": "Your background insulin from the pump",
    "meal bolus prescription": "Your mealtime insulin",
    "pump correction prescription": "Your insulin correction instructions",
    "additional insulin dose restriction": "Do not calculate extra insulin yourself",
    "lantus and pump basal overlap prevention": "Lantus and your pump: do not overlap",
    "fasting meal-bolus instruction": "Mealtime insulin while fasting",
    "novorapid pump plan": "Your NovoRapid pump plan",
    "capillary glucose use during sensor absence and warmup": "Glucose checks while your sensor is unavailable",
    "sick leave and return-to-work reassessment": "Time off work and review before returning",
    "flucloxacillin posture instruction": "After taking your tablet",
    "flucloxacillin food timing": "Taking your tablet around food",
    "flucloxacillin administration with water": "Water with your tablet",
    "off-loading device use": "Using your protective shoe",
    "off-loading and wound dressings": "Your protective shoe and wound dressings",
    "off-loading and nursing dressing plan": "Your protective shoe and nurse visits",
    "wound dressing care": "Wound dressing changes",
    "daily wound dressing care": "Daily wound dressing changes",
    "flucloxacillin course completion": "Finishing your antibiotic course",
    "plantar wound healing": "Your foot wound recovery",
    "diabetes review and sampling preparation": "Preparing for your diabetes visit and tests",
    "regular medication reconciliation": "Checking your regular medicines",
    "insulin and device review": "Review of your insulin and devices",
    "take-home analgesia request": "Pain medicine to take home",
    "community nursing referral": "Nursing care after you leave hospital",
    "safe use of mobility aids": "Using your walking aids safely",
    "discharge counselling understanding": "Checking your care plan before you go home",
    "written dressing-care instructions": "Your written wound-care instructions",
    "respiratory symptom improvement": "Your symptoms are improving",
    "acute influenza episode resolution": "This flu episode has ended",
    "antibiotic prescribing decision": "The doctor's decision about antibiotics",
    "antiviral prescribing decision": "The doctor's decision about antiviral medicine",
}


_SENTENCES = {
    "No fasting was requested.": "You do not need to fast.",
    "You were instructed to remain on the ward for theatre transfer.": "Stay on the ward until staff take you to your procedure.",
    "The patient was instructed to ask the ward nurse about any unclear instructions.": "Ask the ward nurse about any unclear instructions.",
    "You were instructed to ask the ward nurse about any unclear instructions.": "Ask the ward nurse about any unclear instructions.",
    "Staff will escort you when theatre is ready.": "Staff will take you to the operating theatre when it is ready.",
    "The physician directed the patient to the same building ground-floor sampling reception after the assessment; the sample-collection slot was booked for 09:45 on 4 February and no fasting was requested.": "After your assessment, go to the ground-floor sampling reception in the same building. Your sample is booked for 09:45 on 4 February. You do not need to fast.",
    "The MRI did not show findings diagnostic of osteomyelitis.": "The MRI did not show signs that confirm a bone infection.",
    "The MRI did not show findings diagnostic of bone infection or a remaining drainable collection.": "The MRI did not show signs that confirm a bone infection or another pocket of fluid needing drainage.",
    "MRI did not show findings diagnostic of bone infection or a remaining drainable collection.": "The MRI did not show signs that confirm a bone infection or another pocket of fluid needing drainage.",
    "Influenza A RNA detected.": "Influenza A was detected in your sample.",
    "Influenza A RNA was not detected.": "Influenza A was not detected in your sample.",
    "Influenza A RNA not detected.": "Influenza A was not detected in your sample.",
    "Influenza B RNA not detected.": "Influenza B was not detected in your sample.",
    "Influenza B RNA was not detected.": "Influenza B was not detected in your sample.",
    "SARS-CoV-2 RNA not detected.": "The COVID-19 virus was not detected in your sample.",
    "SARS-CoV-2 RNA was not detected.": "The COVID-19 virus was not detected in your sample.",
    "SARS-CoV-2 was not detected in your sample.": "The COVID-19 virus was not detected in your sample.",
    "The message reports that influenza A RNA was detected in the sample.": "The message says influenza A was detected in your sample.",
    "The message reports that influenza B RNA was not detected in the sample.": "The message says influenza B was not detected in your sample.",
    "The message reports that SARS-CoV-2 RNA was not detected in the sample.": "The message says the COVID-19 virus was not detected in your sample.",
    "Lungs are clear to auscultation.": "The doctor did not hear unusual sounds in your lungs.",
    "Influenza A is suspected and not yet confirmed.": "Your doctor suspects influenza A. It is not confirmed yet.",
    "Influenza A is confirmed for this episode.": "Your doctor confirmed influenza A for this illness.",
    "The physician records the acute influenza episode as resolved.": "Your doctor recorded that this flu episode has ended.",
    "Physician assessed acute influenza-like respiratory illness.": "Your doctor recorded an influenza-like respiratory illness.",
    "Patient is stable for home while results are pending.": "Your doctor said you can wait at home for the results.",
    "Patient is alert and speaking in full sentences.": "You were alert and able to speak in full sentences.",
    "No respiratory distress observed.": "No signs of struggling to breathe were seen.",
    "The specimen was sent to the clinical microbiology laboratory for analysis.": "Your sample was sent to the laboratory for testing.",
    "A secure message was sent to the patient.": "A secure message was sent to you.",
    "The patient was instructed to remain on the ward for theatre transfer.": "Stay on the ward until staff take you to your procedure.",
    "Staff will escort the patient when theatre is ready.": "Staff will take you to the operating theatre when it is ready.",
    "Independent travel and self-check-in are not required.": "You do not need to travel there or check in yourself.",
    "The exact theatre transfer time was not yet recorded.": "The time for staff to take you to the operating theatre was not yet recorded.",
    "The ward nurse told the patient to remain on the ward for theatre transfer; staff would escort her when the theatre was ready and confirm the fasting and diabetes arrangements before leaving. No independent travel or self-check-in was required.": "The ward nurse told you to stay on the ward for your procedure. Staff would take you when the operating theatre was ready and confirm your fasting and diabetes arrangements before you left. No independent travel or self-check-in was required.",
    "The surgeon performed incision, drainage and surgical debridement of the left plantar forefoot ulcer and abscess under regional anaesthesia with monitored sedation.": "Your surgeon opened, drained and cleaned the wound and abscess under the front of your left foot using regional anaesthesia with monitored sedation.",
    "Non-viable infected soft tissue was removed until viable tissue was seen.": "Dead, infected soft tissue was removed until living tissue was seen.",
    "A deep tissue specimen from the cleaned wound bed was sent for microbiology.": "A sample of tissue from the cleaned wound was sent to the laboratory for testing.",
    "The wound was left open and covered with a dressing for continued wound care.": "Your wound was left open and covered with a dressing for ongoing wound care.",
    "The patient remained afebrile after surgery.": "You had no fever after surgery.",
    "The patient's energy is returning.": "Your energy is returning.",
    "She uses a continuous subcutaneous insulin infusion pump.": "Your insulin pump delivers insulin continuously under the skin.",
    "No purulence was recorded at this review.": "No pus was recorded at this review.",
    "No purulence, spreading erythema or fever was recorded.": "No pus, spreading redness or fever was recorded.",
    "No purulence or spreading erythema was recorded during the nursing visits.": "No pus or spreading redness was recorded during the nursing visits.",
    "No bone was removed.": "No bone was removed.",
    "The physiotherapist fitted a removable forefoot off-loading shoe and crutches.": "The physiotherapist fitted a removable protective shoe for the front of your foot and crutches.",
    "Wear the off-loading shoe whenever standing or walking, limit walking to essential short distances, use heel weight-bearing as demonstrated, and do not walk barefoot.": "Wear the protective shoe whenever standing or walking, limit walking to essential short distances, use heel weight-bearing as demonstrated, and do not walk barefoot.",
    "The wound-care team documented the acute foot-wound episode as resolved.": "Your wound-care team recorded that this episode of foot-wound care has ended.",
    "The team ended the temporary off-loading plan.": "Your team ended the temporary plan to keep weight off the wound.",
    "Continue off-loading and the nursing dressing plan until reassessment by the wound team.": "Continue reducing pressure on your foot and follow the nursing dressing plan until the wound team reviews it.",
    "Continue off-loading and wound dressings.": "Continue reducing pressure on your foot and follow the wound dressing plan.",
    "The ward physician will reassess at 19:30.": "The ward doctor will review you again at 19:30.",
    "The district nurse will receive the discharge wound plan.": "The district nurse will receive your wound-care plan for after you leave hospital.",
    "The community service accepted the updated plan.": "The community nursing service accepted the updated care plan.",
    "The physician issued sick leave through 19 October. Reassessment is required before return to the standing job.": "Your doctor gave you sick leave through 19 October. You need a review before returning to your standing job.",
}


def patient_title(value: str) -> str:
    title = _TITLES.get((value or "").casefold(), value)
    simple_tests = {
        "influenza a rna pcr": "Influenza A test",
        "influenza b rna pcr": "Influenza B test",
        "sars-cov-2 rna pcr": "COVID-19 virus test",
    }
    return _format_patient_times(plain_terms(_plain_shoe_words(_plain_test_words(simple_tests.get((title or "").casefold(), title)))))


def _plain_shoe_words(value: str) -> str:
    return re.sub(r"(?<![\w-])off-loading shoe\b", lambda m: "Protective shoe" if m.group(0)[0].isupper() else "protective shoe", value, flags=re.I)


def _plain_test_words(value: str) -> str:
    value = re.sub(r"\bSARS-CoV-2(?: virus)?(?: RNA)?\b", "COVID-19 virus", value, flags=re.I)
    value = re.sub(r"\b(influenza [AB]) RNA\b", r"\1 virus", value, flags=re.I)
    value = re.sub(r"\bNasopharyngeal(?: laboratory)? PCR panel\b", "Nose swab test", value, flags=re.I)
    # 先识别完整检查名称。“PCR test”中的 test 已经是普通词，
    # 单独替换 PCR 会变成 test test；复数和 testing 也保留原语法。
    value = re.sub(r"\bPCR[ -]+(?P<noun>tests?|testing)\b",
                   lambda match: match.group("noun").capitalize() if match.start() == 0 else match.group("noun"), value, flags=re.I)
    value = re.sub(r"\bLaboratory PCR\b",
                   lambda match: "Laboratory test" if match.group(0)[0].isupper() else "laboratory test", value, flags=re.I)
    value = re.sub(r"\bPCR\b", lambda match: "Test" if match.start() == 0 else "test", value, flags=re.I)
    return value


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
    if not value:
        return value
    original = value
    # Keep complex insulin instructions source-bound, but address the patient
    # directly when the source itself contains this exact safety restriction.
    # No dose, condition, timing, or escalation rule is changed.
    value = value.replace(
        "The patient must not calculate an extra bridge or correction herself.",
        "Do not work out an extra insulin dose or correction yourself.",
    )
    value = value.replace(
        "The patient was told to check in at 09:40, bring identification and her glucose meter, and that no fasting was requested for these ordered tests.",
        "Check in at 09:40. Bring identification and your glucose meter. You do not need to fast for these tests.",
    )
    value = re.sub(r"\bThe patient was told to\b", "You were told to", value)
    value = re.sub(r"\bthe patient was asked to\b", "you were asked to", value)
    value = re.sub(r"\bher glucose meter\b", "your glucose meter", value)
    # Convert this recorded recall arrangement into direct patient language.
    # The source still supplies the month, deadline and fallback route; this
    # only changes the grammatical subject and keeps the conditional intact.
    value = re.sub(r"^(?:Recall responsibility:\s*)?The diabetes clinic placed the patient on\b", "You are on", value)
    value = re.sub(r"\bThe clinic will contact her\b", "The clinic will contact you", value)
    value = re.sub(r"\bif she has not heard\b", "if you have not heard", value)
    value = re.sub(r"\bshe is to request\b", "you can request", value)
    value = re.sub(r"\bIf the patient has not heard from the clinic\b", "If you have not heard from the clinic", value)
    value = re.sub(r"\bThe diabetes clinic will contact the patient\b", "The diabetes clinic will contact you", value)
    if _complex_insulin(value):
        return _format_patient_times(value)
    value = _rescheduling_text(value)
    value = _preparation_text(value)
    value = re.sub(r"^(?:Review|Plan|Decision|Assessment|Transfer instructions|Continuing follow-up|Recall responsibility|Communication):\s*", "", value, flags=re.I)
    value = _SENTENCES.get(value, value)
    for source, replacement in _SENTENCES.items():
        if source != replacement and source in value:
            value = value.replace(source, replacement)
    value = _plain_shoe_words(value)
    # These are grammatical changes to the recorded subject, not summaries.
    changes = [
        (r"^The patient and spouse\b", "You and your spouse"),
        (r"^The patient reports that her\b", "You report that your"),
        (r"^The patient reported that her\b", "You reported that your"),
        (r"^The patient reports that she\b", "You report that you"),
        (r"^The patient reported that she\b", "You reported that you"),
        (r"^The patient has\b", "You have"),
        (r"^The patient was\b", "You were"),
        (r"^The patient is\b", "You are"),
        (r"^The patient (had|can|must|should)\b", r"You \1"),
        (r"^The physician\b", "Your doctor"),
        (r"^The emergency physician\b", "The emergency doctor"),
        (r"^The ward physician\b", "The ward doctor"),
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
    value = re.sub(r"\bcapillary glucose\b", "blood glucose", value, flags=re.I)
    value = re.sub(r"\bcapillary blood glucose\b", "blood glucose", value, flags=re.I)
    value = re.sub(r"\buse heel weight-bearing as demonstrated\b",
                   "put weight on your heel, as you were shown", value, flags=re.I)
    value = re.sub(r"\boperative drainage and debridement\b",
                   lambda match: ("Surgery" if match.group(0)[0].isupper() else "surgery") + " to drain and clean the wound", value, flags=re.I)
    value = re.sub(r"\bincision, drainage and surgical debridement\b",
                   "opening, draining and cleaning", value, flags=re.I)
    value = re.sub(r"\bof the left plantar forefoot ulcer and abscess\b",
                   "of the wound and abscess under the front of your left foot", value, flags=re.I)
    value = re.sub(r"\bperformed opening, draining and cleaning of\b",
                   "opened, drained and cleaned", value, flags=re.I)
    value = re.sub(r"\bher fever\b", "your fever", value) if value.startswith("You ") else value
    value = re.sub(r"\bher preferred telephone contact\b", "your preferred telephone contact", value) if value.startswith("You ") else value
    value = re.sub(r"\bNasopharyngeal secretion was collected\b", "A nose sample was collected", value)
    value = re.sub(r"\bNo purulence\b", "No pus", value)
    value = re.sub(r"\bspreading erythema\b", "spreading redness", value)
    value = _plain_test_words(value)
    # No display rule may lose, add, or reorder a recorded numeric value.
    def clinical_numbers(text):
        text = re.sub(r"\bSARS-CoV-2\b|\bCOVID-19\b", "virus", text, flags=re.I)
        return re.findall(r"\d+(?:[.,]\d+)*", text)
    if clinical_numbers(original) != clinical_numbers(value):
        return _format_patient_times(plain_terms(original))
    # Conditions and absolute restrictions remain present even when a rule
    # above changes the subject from "the patient" to "you".
    for token in ("if", "unless", "only", "never", "without"):
        if len(re.findall(r"\b" + token + r"\b", original, re.I)) > len(re.findall(r"\b" + token + r"\b", value, re.I)):
            return _format_patient_times(plain_terms(original))
    return _format_patient_times(plain_terms(value))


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
