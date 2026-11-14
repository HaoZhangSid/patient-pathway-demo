# Product Demo Goal And Acceptance Plan

This document preserves the product target and implementation gates for future work. Read it together with `AGENTS.md` before changing the pathway generator or its UI. If a later chat has less context, this document remains the working reference.

## Product Goal

Build a buyer-demo-ready prototype that turns the existing fictional patient records into a clear, useful patient pathway. New records arrive one at a time, and the pathway visibly changes as care progresses. The same case data supports a clinician work view and a patient-friendly view; these are two views in one product, not necessarily two applications or an account-permission system.

The demo must answer these patient questions immediately:

- Where am I in my care right now?
- What has already happened?
- What is waiting, and what is the next step?
- What do I need to do, and when and where?
- Why is this step part of my care?

## Product Rules

The active generation upgrade is specified in [Generic generation stage 2](generic-generation-stage-2.md), building on [stage 1](generic-generation-stage-1.md). Use shared medical activity modules and source-recorded plans across conditions. Disease-specific treatment templates are not required to generate a pathway; curated knowledge explains recorded activities. Existing patient-experience gates remain open until their own walkthrough requirements are met.

Patient experience and visual direction are detailed in [the 2026-11-10 research and design direction](patient-experience-direction-2026-11-10.md). The influenza usability walkthrough found material patient-understanding failures. Gates 2 and 5 therefore remain open for patient experience, regardless of earlier technical verification. The primary agent should lead patient experience; technical verification can be delegated.

- Support both gradual record arrival and importing an already existing record history.
- Show care stages and activity states clearly: completed, in progress, waiting for a result, awaiting a booking, scheduled, needs patient action, cancelled, corrected, or conditional.
- Keep patient actions separate from clinician-confirmed actions. Do not present a planned activity as completed.
- Keep each pathway step traceable to its source record. Preserve earlier versions and the reason for each change.
- When a source is corrected or a booking changes, show what changed and which pathway items are affected. Preserve unrelated completed history.
- Use the maintained knowledge catalog for condition and care explanations. The model may organize sourced records but must not invent medical facts, diagnoses, treatment decisions, or education content.
- Keep the patient view calm and practical. Separate what to do now, what is waiting, what is already done, what is scheduled later, and what only applies under a stated condition. Do not put every long-term instruction into one undifferentiated "next steps" list.
- Keep the PC web and mobile web views usable from the same underlying pathway data.
- The deployment is Finland only. Interpret source local clocks without an explicit timezone as Europe/Helsinki, using the event date for daylight-saving rules. Display explicit instants in Finnish local time. Preserve date-only precision when no clock is recorded.
- Do not put developer inspection controls in the patient's primary view. Internal source inspection may remain available in the clinician work view.
- Do not add login, role-permission infrastructure, or unrelated platform modules to this prototype.

## Buyer Demo Story

Use the existing two cases for different purposes:

- **Influenza:** a short outpatient story from first contact through assessment, test order, sample, result, clinician review, patient message, and follow-up.
- **Type 1 diabetes with diabetic-foot debridement:** the complex story, including ongoing diabetes care, an acute foot problem, investigations, admission, surgery, medicines, discharge, wound care, and later follow-up.

The buyer must be able to start from the beginning and control the sequence. At minimum, the demo must show:

1. The first pathway state after the first record arrives.
2. A new test order, then sample completion, then report arrival as separate events.
3. A diagnosis or care-plan refinement and the resulting pathway change.
4. A correction to an earlier source and a before/after view of the affected pathway items.
5. An appointment reschedule or cancellation and the corresponding change to the current patient-facing plan.
6. The complex case progressing through surgery and recovery, while the separate long-term diabetes track remains visible.
7. The clinician review step and the patient view after the update is confirmed.
8. A full-history import that produces the same clinical end state as sequential delivery, while retaining a different receipt history where appropriate.

Every step in the demo must use an authored source event from the case or a clearly identified product interaction event. Do not invent a clinical fact just to make the animation or story more dramatic. If an existing fixture cannot support a chosen checkpoint, record that as a data gap and select a supported checkpoint until the fixture is deliberately revised with source evidence.

## Implementation Gates

### Gate 1: Step-by-step event playback

- Reset starts from a known empty or explicitly selected initial state.
- One user action delivers exactly one next source event in received-time order.
- The interface shows the received document, the facts it contributed, pathway items added/changed/removed, and why each changed item is supported.
- Pause, continue, single-step, and reset behave predictably. A scenario must not silently consume all its events in one action.
- Historical full import remains available as a separate route.
- Replaying the same event sequence is deterministic at the pathway-state level.

### Gate 2: Patient pathway view

- The current stage and the next patient action are visible without opening raw source records.
- Completed, waiting, scheduled, future, and conditional activities are visually distinct.
- Appointment time, location, preparation, report status, prescription status, and responsible service appear only when the source supports them.
- Long-term or conditional instructions do not crowd out the immediate next action.
- Every patient-facing claim can be opened back to its source and the relevant fixed knowledge entry.
- The full buyer story can be followed on desktop and mobile without clipped text, hidden statuses, or developer language.

### Gate 3: Clinician review view

- New source material and its origin are visible.
- The clinician can inspect proposed pathway changes and compare the current and proposed versions.
- The view explains affected and unaffected items, supports editing or rejecting a proposal, and records confirmation before the patient view changes.
- The clinician can move between the patient and separate condition episodes without losing the current context.

### Gate 4: Repeatable buyer walkthrough

- A written demo script can reset and replay both cases from the beginning.
- The script includes one diagnosis/result update, one correction, one booking change, one clinician confirmation, and the resulting patient view.
- The experience starts in the product workflow, not on a developer diagnostics panel.
- Manual desktop and mobile walkthroughs pass. Automated tests and screenshots support this check but do not replace it.
- Each gate records what passed, what failed, and the next concrete task before work moves to the next gate.

### Gate 5: Patient feeling check

This is the most important gate. A technically correct pathway still fails if a patient cannot use it calmly and confidently. The right feeling is: "Someone has joined the pieces of my care together. I know where I am, what is waiting, who moves it forward, and what I need to do. When something changes, I can tell what changed and what still applies." The patient should not feel that they have been handed a pile of records and must work out the story alone.

At each key demo checkpoint (first contact, test ordered, result received, post-procedure discharge, reschedule, and correction), show the patient view for ten seconds before opening any raw record. The person guiding the walkthrough must not explain where to look. The tester must answer these questions without guessing from colors or icons:

- What care stage am I in right now? The answer should be one clear current stage.
- What is the single most important next thing, and what do I need to do myself? The action should include its date or deadline and its place or responsible service when those are known.
- Which things are finished, which are waiting, and which are only planned for later? These must not be mixed together.
- Why am I seeing this step? The patient-facing explanation should be understandable without reading the original clinical note, with a source link available when wanted.
- After a reschedule, can I immediately find the new date, and is the old date clearly marked as changed rather than still active?
- After a correction to step 3, can I see what changed, why later steps were affected, and which earlier items stayed unchanged?
- Can I find preparation instructions, time, place, expected duration or waiting, and any important "you do not need to do this" instruction when the source records provide it?
- If I have a question, can I ask about the specific step and see the response status and expected reply route? Is urgent contact clearly separate from ordinary questions?
- Can I tell whether information is confirmed, waiting, or conditional? The page must explain this in words rather than making the patient infer it from colour or icons.
- Can I find the next action within ten seconds? Long-term insulin rules, urgent-condition instructions, and the immediate task must not be presented as one overwhelming list.
- Does the page reduce uncertainty rather than create it? It must not use confident wording without a source, turn undecided matters into decisions, or place conditional risks beside the current task as if they were happening now.
- Can I repeat back: "where I am, what I do next, when I do it, and where to ask questions" without opening the raw record?

After each walkthrough, ask the tester to rate these from 1 (not at all) to 5 (very much): "I know what happens next", "I know what I am responsible for", "I can tell what is confirmed and what is still uncertain", and "This made me feel more informed rather than more worried". The average should be at least 4, and no individual rating should be below 3. Any unsafe or materially wrong interpretation is an automatic fail regardless of the score.

The key buyer walkthrough must pass the stage, next action, status separation, reschedule, correction, information-load, and patient-recall checks. Record each result as `pass` or `fail`, including the exact point where the tester became uncertain. A polished colour scheme, a developer's explanation, or a passing automated test cannot override a failed patient answer.

## Historical Progress Notes

This section records earlier implementation snapshots. Some dates, ports, versions, and next steps are obsolete. Use [the fixed patient-consistency progress table](patient-consistency-progress.md) as the only current status and next-task source. This plan defines the stable product goal and acceptance gates; dated walkthroughs preserve evidence for their own scope and do not grant ongoing authorization.

最新接续（2026-11-13）：第 5 项[阅读负担实际复查](patient-reading-burden-walkthrough-2026-11-13.md)已完成开发、独立技术与聚焦页面复查，最终展示 2.7.3／患者脚本 5.28。完整药卡、护士职责及回执、日期复述中性分层、旧说明与报告可达性已收尾；真实新流感第 5→6 批的未知范围缺药信息单独直显，不升当前用药任务。当前仅接续第 6 项[从空完整走查与独立患者体验](consistency-final-walkthrough-plan-2026-11-13.md)，完整 Gate 5 仍开放。固定进度以[六项表](patient-consistency-progress.md)为准，下面较早的接续记录保留历史。

最新六项接续（2026-11-13）：第 3 项[报告关联与沟通走查](report-association-walkthrough-2026-11-13.md)完成开发、独立技术核对及实际发布聚焦页面复查，展示 2.6.7／投影 2.1.4／患者脚本 5.22。报告、消息与旧修订分别保存，旧更正消息不认证当前报告，后续更新保留历史。当前仅实施第 4 项[时间表达与有限剂次](patient-time-expression-plan-2026-11-13.md)，第 5 项页面组织已有只读契约，尚未实施。完整两病例与独立患者理解仍由第 6 项验收，不能用本项通过关闭 Gate 5。

当前单项完成（2026-11-13）：[报告详情指引修复](report-guidance-fix-plan-2026-11-13.md)已实施并完成专项技术核对与开发者页面复查，展示规则 `2.5.11`、患者脚本 `5.15`。8800 独立副本逐批发布流感七批，实际打开报告刚出、医生解释后及护理结束三种状态并点击护理／来电／条件联系入口；电脑与 390×667 均留证。糖尿病使用既有第 21 批及完整记录导入后状态，确认足部报告不借用长期糖尿病任务，不把急性足部病程结束说成所有护理结束。8782、8796、8798 未操作。完整独立 Gate 5 仍开放，先前历史事件身份修复保持完成；普通消息变化摘要等继续待办。

当前单项核心修复及开发者页面复查完成（2026-11-13）：[旧指令适用范围](instruction-applicability-plan-2026-11-13.md)已实施来源范围、共同任务准入、历史说明及缓存元数据处理。独立8802内置浏览器复查糖尿病逐批、术前前15批及最终状态，流感七批亦由主负责人逐条接收／审核／发布；修正有效休息补水误删与跨就诊病程结束未关闭指令等回归。患者原始事实和状态未改，未偷用预期答案。具体证据见[走查](instruction-applicability-walkthrough-2026-11-13.md)。**混合预约准备仍有过期饮水截止、相对日期与重复卡，须第4、5项继续解决，不能称彻底验收。** 用户已授权持续逐项推进并在完成后联系测试AI；每次只实施一项，完成后更新[固定六项表](patient-consistency-progress.md)。完整独立Gate 5仍开放；8782、8796、8798、8800现场未操作。

上一单项整顿（2026-11-13）：[历史事件身份修复](event-identity-fix-2026-11-13.md)已完成调查、实施、专项技术核对及开发者页面复查，展示规则 `2.5.10`、患者脚本 `5.13`。8800 独立副本逐批发布流感七批，确认电话、实际就诊、采样、报告及后来确认各有自己的时间、内容和状态；两病例已有逐步／整史快照重算归属一致。8782、8796、8798 未重置、推进或重启。报告失效指引随后已按上方单项完成，普通消息变化摘要及其它阅读问题继续待办。Gate 5 的独立患者理解验收保持开放。

此前阶段（2026-11-13，2.5.8）：[交付前开发收尾](pre-handoff-completion-2026-11-12.md)和[患者体验修复记录](patient-ux-fix-2026-11-13.md)记录了照护者知识、易读表达、陌生记录导入、芬兰时区、不完整用药确认入口、改期和报告展示的实现及验证范围。本轮追加区分当前护理与已完成记录、说明空页状态、避免把历史修订和护理实施回执误称为新更正；展示规则为 `2.5.8`。主服务 8782 和旧测试现场 8796 不被推进。下一步使用已准备好的 8798 独立副本，由测试者从空起点亲自走完流感 7 批、糖尿病 36 批及改期、更正场景，每次都接收、审核、发布并检查患者页；详见[独立体验交接](independent-patient-review-2026-11-13.md)。Gate 5 的独立理解验收仍开放，不以环境预检、内部代码核对或开发者自查替代。此前[当前版买家演示走查](gate4-buyer-walkthrough-2026-11-11.md)的原失败及修复证据继续保留。首页选择与易读表达的实施结果保留在[通用路径生成第二阶段](generic-generation-stage-2.md)；第一阶段结果保留在[通用生成第一阶段](generic-generation-stage-1.md)。

Before each implementation session:

2026-11-13 第 2 项整顿已开发并完成聚焦发布页面复查：普通补发消息、药房供应、护理实施、咨询记录更正及预约更正／改期有统一来源摘要，具体新旧时间可见；独立技术反例复验记录另存。见[更新摘要走查](patient-update-summary-walkthrough-2026-11-13.md)。这不关闭 Gate 5，实际第 32 批仍有首日旧服药时点和护理责任误列患者任务，已记入第 4／5 项；继续第 3 项报告身份与解释关系，每次只实施一项。

最新独立反馈（2026-11-13）：已收到[流感完整体验报告](../output/usability-independent-2026-11-13/flu-report-zh.md)，流感七批已由测试者自行逐条操作，自动更新正常；结论为“基本可以，但有明显困难”。下一修复重点是历史电话与就诊身份混淆、护理结束后的失效详情指引、每次消息更新缺少具体说明。最终报告范围仅流感；糖尿病部分日志不算完整验收，改期、更正、全部中间手机节点和本轮回电提交仍未验证。详细范围及修复顺序见[交接记录](independent-patient-review-2026-11-13.md)。Gate 5 仍开放。

上述反馈中的第一、二项现已分别完成单项开发复查；第三项继续待办，尚未宣称完整独立验收通过。新发现的旧指令当前任务问题单独登记在上方，优先调查。

1. Read `AGENTS.md`, this plan, and the relevant current implementation notes.
2. State which gate and acceptance items are in scope for that session.
3. Check existing code and data before proposing new data or changing architecture.

At the end of each session:

1. Verify the change against the in-scope acceptance items using the actual product flow.
2. Record completed items, unfinished items, known gaps, and the next task in the relevant project document.
3. Do not start the next gate while the current gate has a failing acceptance item unless the unresolved item is explicitly recorded and the user has chosen to defer it.

New ideas that are not needed for the current buyer story go into an open-decisions list. They do not silently expand the active milestone.
