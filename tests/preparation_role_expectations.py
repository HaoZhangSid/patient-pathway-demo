"""人工逐条阅读的准备说明期望；不复用生产分类规则，也不充当模型回复。

维护中的 50 条来源共用下方 23 组原文。clauses 标注具有独立含义的准确
引文；它们不是要求模型照抄的唯一分段，标题、空白和连接词不规定归属。
实际输出仍须完整覆盖 preparation，并保留每条行动、限制和条件。
无须禁食、无需出行及预约资料可以明确面向患者，也可以不推定执行者；
这些项的用途都只能是 detail。终态来源不再重分类任务，整段仅留历史。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


Party = Literal["patient", "care_team", "caregiver", "unknown"]
Use = Literal["action", "waiting", "detail", "source_only"]


@dataclass(frozen=True)
class ExpectedPreparationClause:
    quote: str
    parties: tuple[Party, ...]
    use: Use
    condition_quote: str | None = None
    note: str = ""


@dataclass(frozen=True)
class ExpectedPreparation:
    case: str
    source_status: str
    preparation: str
    clauses: tuple[ExpectedPreparationClause, ...]
    terminal: bool = False


def _clause(quote: str, party: Party | tuple[Party, ...], use: Use,
            *, condition: str | None = None, note: str = "") -> ExpectedPreparationClause:
    return ExpectedPreparationClause(quote, (party,) if isinstance(party, str) else party,
                                     use, condition, note)


# 同一组中的角色及用途均为人工阅读结论；不依关键词自动决定。
_GROUPS: dict[str, tuple[str, tuple[ExpectedPreparationClause, ...]]] = {
    "flu_physician": (
        "Preparation: The nurse asked the patient to bring identification and a list of medicines, "
        "use the respiratory entrance signs and tell reception about fever and cough on arrival; "
        "no fasting was requested.",
        (
            _clause("The nurse asked the patient to bring identification and a list of medicines, use the respiratory entrance signs and tell reception about fever and cough on arrival",
                    "patient", "action"),
            _clause("no fasting was requested.", ("patient", "unknown"), "detail"),
        ),
    ),
    "flu_sample": (
        "Collection instructions: The physician directed the patient to the same building ground-floor sampling reception after the assessment; "
        "the sample-collection slot was booked for 09:45 on 4 February and no fasting was requested.",
        (
            _clause("The physician directed the patient to the same building ground-floor sampling reception after the assessment",
                    "patient", "action", condition="after the assessment"),
            _clause("the sample-collection slot was booked for 09:45 on 4 February", ("patient", "unknown"), "detail",
                    note="已安排的采样时段是行程资料，不是护理团队将主动来电。"),
            _clause("no fasting was requested.", ("patient", "unknown"), "detail"),
        ),
    ),
    "flu_follow_up": (
        "Follow-up instructions: The nurse follow-up call was booked for 10 February between 10:00 and 11:00; "
        "the patient confirmed her preferred telephone contact. No travel or fasting is needed. "
        "If no call arrives by 11:00, request a health-centre nurse callback through this care record.",
        (
            _clause("The nurse follow-up call was booked for 10 February between 10:00 and 11:00", "care_team", "waiting"),
            _clause("the patient confirmed her preferred telephone contact.", "patient", "detail"),
            _clause("No travel or fasting is needed.", ("patient", "unknown"), "detail"),
            _clause("If no call arrives by 11:00, request a health-centre nurse callback through this care record.",
                    "patient", "action", condition="If no call arrives by 11:00"),
        ),
    ),
    "flu_booking_corrected": (
        "No travel or fasting is needed; use the existing callback route if the agreed call is missed.",
        (
            _clause("No travel or fasting is needed", ("patient", "unknown"), "detail"),
            _clause("use the existing callback route if the agreed call is missed.", "patient", "action",
                    condition="if the agreed call is missed"),
        ),
    ),
    "flu_booking_moved": (
        "No travel or fasting is needed; the existing nurse callback remains available.",
        (
            _clause("No travel or fasting is needed", ("patient", "unknown"), "detail"),
            _clause("the existing nurse callback remains available.", ("patient", "unknown"), "detail",
                    note="可用渠道不是已经申请回拨，也不是新的主动来电承诺。"),
        ),
    ),
    "t1d_labs_2025": (
        "The patient was told to check in at 09:40, bring identification and her glucose meter, and that no fasting was requested for these ordered tests.",
        (
            _clause("The patient was told to check in at 09:40, bring identification and her glucose meter", "patient", "action"),
            _clause("and that no fasting was requested for these ordered tests.", ("patient", "unknown"), "detail"),
        ),
    ),
    "t1d_nurse_june": (
        "Nurse-review booking: The diabetes nurse review was booked for 18 June 2025 at 14:00 at Specialist Outpatient Centre, entrance B, level 2, Diabetes Clinic reception 3. "
        "The patient was asked to arrive ten minutes early and bring the pump, sensor reader or phone, glucose meter and current medication list.",
        (
            _clause("The diabetes nurse review was booked for 18 June 2025 at 14:00 at Specialist Outpatient Centre, entrance B, level 2, Diabetes Clinic reception 3.",
                    ("patient", "unknown"), "detail"),
            _clause("The patient was asked to arrive ten minutes early and bring the pump, sensor reader or phone, glucose meter and current medication list.", "patient", "action"),
        ),
    ),
    "t1d_urgent_assessment": (
        "Arrival preparation: The nurse asked the patient to bring her medication list, pump and glucose-meter supplies and the shoes she had been wearing; "
        "no fasting was requested for the urgent foot assessment.",
        (
            _clause("The nurse asked the patient to bring her medication list, pump and glucose-meter supplies and the shoes she had been wearing", "patient", "action"),
            _clause("no fasting was requested for the urgent foot assessment.", ("patient", "unknown"), "detail"),
        ),
    ),
    "t1d_ed_referral": (
        "Transfer arrangement: After the physician confirmed that assisted private transport was suitable, the spouse agreed to drive the patient directly to the receiving emergency department. "
        "The referral and current medication information were sent ahead.",
        (
            _clause("After the physician confirmed that assisted private transport was suitable, the spouse agreed to drive the patient directly to the receiving emergency department.",
                    "caregiver", "detail", condition="After the physician confirmed that assisted private transport was suitable",
                    note="保留经医生判断适宜的协助出行，不把驾驶任务转给患者。"),
            _clause("The referral and current medication information were sent ahead.", ("care_team", "unknown"), "detail",
                    note="资料已发送；被动句没有单独证明具体发送人。"),
        ),
    ),
    "t1d_surgery": (
        "Preparation: For the planned procedure tomorrow morning, no solid food is allowed from midnight and clear water is allowed until 07:30 under the anaesthetist's instructions.",
        (
            _clause("For the planned procedure tomorrow morning, no solid food is allowed from midnight",
                    "patient", "action", condition="For the planned procedure tomorrow morning",
                    note="禁食是患者限制，须保留术前阶段；麻醉医嘱的制定人不是禁食的执行人。"),
            _clause("and clear water is allowed until 07:30 under the anaesthetist's instructions.",
                    "unknown", "detail",
                    note="清水允许及截止时间是准备说明，不是患者要执行的新任务。"),
        ),
    ),
    "t1d_theatre_transfer": (
        "Communication: The ward nurse reviewed the fasting times and the plan for staff to manage insulin and glucose monitoring with the patient that evening. "
        "The patient was told to ask the ward nurse about unclear instructions; the exact theatre transfer time was not yet recorded.",
        (
            _clause("The ward nurse reviewed the fasting times and the plan for staff to manage insulin and glucose monitoring with the patient that evening.",
                    "care_team", "detail", note="记录的是已经沟通的计划，不另造患者自己管理住院胰岛素的任务。"),
            _clause("The patient was told to ask the ward nurse about unclear instructions", "patient", "action",
                    note="about unclear instructions 是提问内容，不是延迟行动的条件。"),
            _clause("the exact theatre transfer time was not yet recorded.", "unknown", "detail"),
        ),
    ),
    "t1d_mri": (
        "Appointment and preparation: Left-foot MRI is booked for 7 October at 11:00 in the hospital radiology MRI unit, ground-floor reception R. "
        "Ward staff will arrange wheelchair transfer at 10:40 and arrival at 10:50; the patient is not to walk on the wound to reach imaging. "
        "This is a non-contrast foot study with no sedation and no additional fasting order. "
        "The radiographer will complete the standard metal and implant safety questionnaire before entry; report any implant or metal exposure to the radiographer.",
        (
            _clause("Left-foot MRI is booked for 7 October at 11:00 in the hospital radiology MRI unit, ground-floor reception R.", ("patient", "unknown"), "detail"),
            _clause("Ward staff will arrange wheelchair transfer at 10:40 and arrival at 10:50", "care_team", "waiting",
                    note="明确禁止患者自行步行，并安排了转运时间；患者依赖病房转运，等待有依据。例行检查问卷则不另造等待项。"),
            _clause("the patient is not to walk on the wound to reach imaging.", "patient", "action", condition="to reach imaging"),
            _clause("This is a non-contrast foot study with no sedation and no additional fasting order.", ("patient", "unknown"), "detail"),
            _clause("The radiographer will complete the standard metal and implant safety questionnaire before entry", "care_team", "detail"),
            _clause("report any implant or metal exposure to the radiographer.", "patient", "action"),
        ),
    ),
    "t1d_mri_device": (
        "Sensor replacement and handover plan: After MRI the nurse will insert a new Dexcom G6 sensor and start its two-hour warmup. "
        "Use measured capillary glucose for treatment throughout sensor absence and warmup; check again one hour after reconnection. "
        "The diabetes physician remains responsible for changes to insulin, the radiographer for MRI screening and device exclusion, and the ward nurse for disconnection, reconnection and the written handover.",
        (
            _clause("After MRI the nurse will insert a new Dexcom G6 sensor and start its two-hour warmup.", "care_team", "detail", condition="After MRI"),
            _clause("Use measured capillary glucose for treatment throughout sensor absence and warmup; check again one hour after reconnection.",
                    "patient", "action", condition="throughout sensor absence and warmup",
                    note="保留传感器缺席及预热期间的替代监测，另保留重连一小时后的检查时点。"),
            _clause("The diabetes physician remains responsible for changes to insulin, the radiographer for MRI screening and device exclusion, and the ward nurse for disconnection, reconnection and the written handover.",
                    "care_team", "detail"),
        ),
    ),
    "t1d_wound_oct10": (
        "Follow-up booking: The regional public hospital wound clinic booked 10 October 2025 at 10:00. "
        "Arrive ten minutes early and bring the off-loading shoe, medication list and glucose meter. "
        "No fasting is requested for this wound review. The wound-care service will receive the discharge wound plan.",
        (
            _clause("The regional public hospital wound clinic booked 10 October 2025 at 10:00.", "care_team", "detail"),
            _clause("Arrive ten minutes early and bring the off-loading shoe, medication list and glucose meter.", "patient", "action"),
            _clause("No fasting is requested for this wound review.", ("patient", "unknown"), "detail"),
            _clause("The wound-care service will receive the discharge wound plan.", "care_team", "detail"),
        ),
    ),
    "t1d_daily_initial": (
        "Dressing plan: Until the 10 October wound-clinic review, the wound-care service is to change the dressing daily: "
        "remove the old dressing, cleanse gently with sterile saline, apply the prescribed non-adherent contact layer and absorbent cover, and replace it earlier if wet or soiled. "
        "Do not soak the wound.",
        (
            _clause("Until the 10 October wound-clinic review, the wound-care service is to change the dressing daily: remove the old dressing, cleanse gently with sterile saline, apply the prescribed non-adherent contact layer and absorbent cover, and replace it earlier if wet or soiled.",
                    "care_team", "detail", condition="Until the 10 October wound-clinic review",
                    note="换药顺序、每日频次和湿污提前更换均属于护理服务任务，不能交给患者。"),
            _clause("Do not soak the wound.", "patient", "action"),
        ),
    ),
    "t1d_wound_oct17": (
        "Next booking: The next wound review was booked for 17 October at 10:00 at Regional Public Hospital, outpatient entrance B, level 1, Wound Clinic reception 2. "
        "Arrive at 09:50 with the off-loading shoe, medication list and glucose meter; no fasting is requested.",
        (
            _clause("The next wound review was booked for 17 October at 10:00 at Regional Public Hospital, outpatient entrance B, level 1, Wound Clinic reception 2.", ("patient", "unknown"), "detail"),
            _clause("Arrive at 09:50 with the off-loading shoe, medication list and glucose meter", "patient", "action"),
            _clause("no fasting is requested.", ("patient", "unknown"), "detail"),
        ),
    ),
    "t1d_wound_nov14": (
        "Next booking: The next wound-clinic review was booked for 14 November at 09:00 at Regional Public Hospital, outpatient entrance B, level 1, Wound Clinic reception 2. "
        "Arrive at 08:50 with the shoe, medication list and glucose meter; no fasting is requested.",
        (
            _clause("The next wound-clinic review was booked for 14 November at 09:00 at Regional Public Hospital, outpatient entrance B, level 1, Wound Clinic reception 2.", ("patient", "unknown"), "detail"),
            _clause("Arrive at 08:50 with the shoe, medication list and glucose meter", "patient", "action"),
            _clause("no fasting is requested.", ("patient", "unknown"), "detail"),
        ),
    ),
    "t1d_work_call": (
        "Work-review arrangement: A telephone work-capacity reassessment was booked for 20 October at 11:00. "
        "The current certificate runs through Sunday 19 October; the physician will decide the next period at that review, and the patient was told not to resume prolonged-standing catering duties before reassessment.",
        (
            _clause("A telephone work-capacity reassessment was booked for 20 October at 11:00.", "unknown", "detail",
                    note="电话预约未明确谁拨号，不能擅自承诺医护来电。"),
            _clause("The current certificate runs through Sunday 19 October", "unknown", "detail"),
            _clause("the physician will decide the next period at that review", "care_team", "detail"),
            _clause("the patient was told not to resume prolonged-standing catering duties before reassessment.",
                    "patient", "action", condition="before reassessment"),
        ),
    ),
    "t1d_weekly_conditional": (
        "Conditional dressing order: The physician authorised community nurses to reassess dressing frequency on 7 November: "
        "if the wound was superficial with minimal drainage and no increasing redness, pus or pain, they could reduce care to a weekly review; "
        "otherwise continue three visits weekly and contact the wound clinic. The 14 November hospital review remained booked.",
        (
            _clause("The physician authorised community nurses to reassess dressing frequency on 7 November: if the wound was superficial with minimal drainage and no increasing redness, pus or pain, they could reduce care to a weekly review; otherwise continue three visits weekly and contact the wound clinic.",
                    "care_team", "detail",
                    condition="if the wound was superficial with minimal drainage and no increasing redness, pus or pain",
                    note="otherwise后的continue/contact仍是同一护士职责，不能只按祈使动词误判患者。"),
            _clause("The 14 November hospital review remained booked.", ("patient", "unknown"), "detail"),
        ),
    ),
    "t1d_annual": (
        "Continuing-care booking: The diabetes clinic accepted continuing preventive foot-risk follow-up. "
        "The annual diabetes physician review was booked for 5 March 2026 at 09:00 at Specialist Outpatient Centre, entrance B, level 2, Diabetes Clinic reception 3, "
        "with blood and spot-urine collection at 07:30 at Specialist Outpatient Centre, entrance B, ground-floor sampling reception. "
        "Arrive ten minutes before each appointment with identification, the medication list and meter; no fasting was requested for these ordered tests.",
        (
            _clause("The diabetes clinic accepted continuing preventive foot-risk follow-up.", "care_team", "detail"),
            _clause("The annual diabetes physician review was booked for 5 March 2026 at 09:00 at Specialist Outpatient Centre, entrance B, level 2, Diabetes Clinic reception 3, with blood and spot-urine collection at 07:30 at Specialist Outpatient Centre, entrance B, ground-floor sampling reception.",
                    ("patient", "unknown"), "detail", note="同段两项预约均保留，但预约资料不等于医护待来电。"),
            _clause("Arrive ten minutes before each appointment with identification, the medication list and meter", "patient", "action"),
            _clause("no fasting was requested for these ordered tests.", ("patient", "unknown"), "detail"),
        ),
    ),
    "t1d_september_recall": (
        "Recall responsibility: The diabetes clinic placed the patient on the September 2026 nurse-review recall list. "
        "The clinic will contact her by 15 August to agree the booking; if she has not heard by then, she is to request a diabetes-nurse callback through this care record. "
        "A day and time have not yet been agreed.",
        (
            _clause("The diabetes clinic placed the patient on the September 2026 nurse-review recall list.", "care_team", "detail"),
            _clause("The clinic will contact her by 15 August to agree the booking", "care_team", "waiting"),
            _clause("if she has not heard by then, she is to request a diabetes-nurse callback through this care record.",
                    "patient", "action", condition="if she has not heard by then",
                    note="she/her承接同段patient；by then承接15 August，不得丢掉条件或改为当前无条件回拨。"),
            _clause("A day and time have not yet been agreed.", "unknown", "detail"),
        ),
    ),
    "t1d_booking_corrected": (
        "Arrive at 10:20 with the off-loading shoe, medicine list and glucose meter. No fasting is requested.",
        (
            _clause("Arrive at 10:20 with the off-loading shoe, medicine list and glucose meter.", "patient", "action"),
            _clause("No fasting is requested.", ("patient", "unknown"), "detail"),
        ),
    ),
    "t1d_booking_moved": (
        "Arrive at 13:50 with the shoe, medicine list and meter. No fasting. "
        "Existing dressing and urgent-contact instructions continue; call the wound team for worsening symptoms rather than waiting.",
        (
            _clause("Arrive at 13:50 with the shoe, medicine list and meter.", "patient", "action"),
            _clause("No fasting.", ("patient", "unknown"), "detail"),
            _clause("Existing dressing and urgent-contact instructions continue", "unknown", "detail",
                    note="对既有说明继续有效的指引，不在此片段发明患者自行换药或新频次。"),
            _clause("call the wound team for worsening symptoms rather than waiting.", "patient", "action",
                    condition="for worsening symptoms"),
        ),
    ),
}


def _source(group: str, case: str, status: str, *, terminal: bool = False) -> ExpectedPreparation:
    preparation, clauses = _GROUPS[group]
    if terminal:
        # 明确列出的终态不重新要求模型解释任务；完整原文仍可查。
        clauses = (_clause(preparation, "unknown", "source_only",
                           note="已完成或已结束安排的准备说明仅保留历史，不成为当前行动或等待。"),)
    return ExpectedPreparation(case, status, preparation, clauses, terminal)


# 来源索引逐条维护，包括重复编号、相同版本冲突、未绑定患者等边界变体。
# 这里仅判原文语义，不授权这些边界来源进入某个患者或覆盖已发布内容。
PREPARATION_ROLE_EXPECTATIONS: dict[str, ExpectedPreparation] = {
    "arr-flu-physician-original": _source("flu_physician", "influenza", "booked"),
    "arr-flu-physician-fulfilled": _source("flu_physician", "influenza", "fulfilled", terminal=True),
    "arr-flu-sample-original": _source("flu_sample", "influenza", "booked"),
    "arr-flu-sample-fulfilled": _source("flu_sample", "influenza", "fulfilled", terminal=True),
    "arr-flu-follow-up-original": _source("flu_follow_up", "influenza", "booked"),
    "arr-flu-follow-up-fulfilled": _source("flu_follow_up", "influenza", "fulfilled", terminal=True),
    "influenza-booking-corrected": _source("flu_booking_corrected", "influenza", "booked"),
    "influenza-booking-moved": _source("flu_booking_moved", "influenza", "booked"),
    "influenza-duplicate-booking-alias": _source("flu_follow_up", "influenza", "booked"),
    "influenza-same-revision-different-payload": _source("flu_follow_up", "influenza", "booked"),
    "influenza-unlinked-patient": _source("flu_follow_up", "influenza", "booked"),
    "influenza-different-system-same-local-ids": _source("flu_follow_up", "influenza", "booked"),
    "arr-t1d-labs-2025-original": _source("t1d_labs_2025", "type1-diabetes", "booked"),
    "arr-t1d-labs-2025-fulfilled": _source("t1d_labs_2025", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-nurse-june-original": _source("t1d_nurse_june", "type1-diabetes", "booked"),
    "arr-t1d-nurse-june-fulfilled": _source("t1d_nurse_june", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-urgent-assessment-original": _source("t1d_urgent_assessment", "type1-diabetes", "booked"),
    "arr-t1d-urgent-assessment-fulfilled": _source("t1d_urgent_assessment", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-ed-referral-original": _source("t1d_ed_referral", "type1-diabetes", "accepted"),
    "arr-t1d-ed-referral-fulfilled": _source("t1d_ed_referral", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-surgery-original": _source("t1d_surgery", "type1-diabetes", "planned"),
    "arr-t1d-surgery-fulfilled": _source("t1d_surgery", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-theatre-transfer-original": _source("t1d_theatre_transfer", "type1-diabetes", "planned"),
    "arr-t1d-mri-original": _source("t1d_mri", "type1-diabetes", "booked"),
    "arr-t1d-mri-fulfilled": _source("t1d_mri", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-mri-device-original": _source("t1d_mri_device", "type1-diabetes", "ordered"),
    "arr-t1d-mri-device-fulfilled": _source("t1d_mri_device", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-wound-oct10-original": _source("t1d_wound_oct10", "type1-diabetes", "booked"),
    "arr-t1d-wound-oct10-fulfilled": _source("t1d_wound_oct10", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-daily-initial-original": _source("t1d_daily_initial", "type1-diabetes", "ordered"),
    "arr-t1d-daily-initial-implementation": _source("t1d_daily_initial", "type1-diabetes", "completed", terminal=True),
    "arr-t1d-wound-oct17-original": _source("t1d_wound_oct17", "type1-diabetes", "booked"),
    "arr-t1d-wound-oct17-fulfilled": _source("t1d_wound_oct17", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-wound-nov14-original": _source("t1d_wound_nov14", "type1-diabetes", "booked"),
    "arr-t1d-wound-nov14-fulfilled": _source("t1d_wound_nov14", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-work-call-original": _source("t1d_work_call", "type1-diabetes", "booked"),
    "arr-t1d-work-call-fulfilled": _source("t1d_work_call", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-weekly-conditional-original": _source("t1d_weekly_conditional", "type1-diabetes", "conditional"),
    "arr-t1d-weekly-conditional-implementation": _source("t1d_weekly_conditional", "type1-diabetes", "implemented"),
    "arr-t1d-annual-labs-original": _source("t1d_annual", "type1-diabetes", "booked"),
    "arr-t1d-annual-labs-fulfilled": _source("t1d_annual", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-annual-review-original": _source("t1d_annual", "type1-diabetes", "booked"),
    "arr-t1d-annual-review-fulfilled": _source("t1d_annual", "type1-diabetes", "fulfilled", terminal=True),
    "arr-t1d-september-recall-original": _source("t1d_september_recall", "type1-diabetes", "proposed"),
    "type1-diabetes-booking-corrected": _source("t1d_booking_corrected", "type1-diabetes", "booked"),
    "type1-diabetes-booking-moved": _source("t1d_booking_moved", "type1-diabetes", "booked"),
    "type1-diabetes-duplicate-booking-alias": _source("t1d_wound_oct10", "type1-diabetes", "booked"),
    "type1-diabetes-same-revision-different-payload": _source("t1d_wound_oct10", "type1-diabetes", "booked"),
    "type1-diabetes-unlinked-patient": _source("t1d_wound_oct10", "type1-diabetes", "booked"),
    "type1-diabetes-different-system-same-local-ids": _source("t1d_wound_oct10", "type1-diabetes", "booked"),
}
