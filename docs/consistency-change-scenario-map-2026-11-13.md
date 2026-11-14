# 第 6 轮完整走查：变更场景位置与接续方式

日期：2026-11-13。性质：只读前期准备。本文核对了病例文件和当前网页/服务代码，没有操作服务、数据库或浏览器，没有运行模型，没有更改产品或病例。

本文中的检查内容供走查后对照使用，不是交给路径生成器的输入，也不表示这些场景已经通过患者体验验收。

## 先记住这几件事

- “第几步”指收到的资料批次，不是病历文件名中的序号，也不是页面版本号。一批可能有多份记录。
- 流感三个变更都从**普通基础故事第 6 批发布完成后**分叉；糖尿病三个变更都从**普通基础故事第 27 批出院发布完成后**分叉。
- 基础故事必须用普通 `Enter next record →` 逐批推进。不要用 `Full care journey, one update at a time` 场景推进到检查点后再切换；后者已经属于另一条场景分支。
- 在匹配的基础检查点，只点一次 `Start selected option`，就会收到第一条变更。后续点 `Enter next record →`。**重复点 `Start selected option` 是重新播放，会重置同一场景。**
- 这些是互相独立的分支。不能先在同一患者里发布预约改期，再直接追加另一条报告更正分支。每个分支需要单独的、相同基础检查点；先保存好基础检查点副本，再分别走查，避免覆盖正在展示的状态。
- 时间均按芬兰时间解释：流感是 `Europe/Helsinki` 冬令时 `+02:00`；糖尿病是夏令时 `+03:00`。新记录没有结束时间时，不沿用旧结束时间，也不编一个出来。

## 六个准确场景

| 要演示的变化 | 准确 scenario ID | baselinePrefix | 真正变化位于 | 当前医护端下拉选项 |
| --- | --- | ---: | --- | --- |
| 流感：预约记录写错，纠正时间 | `influenza-booking-correction` | 6 | 第 7 批，`correct-booking` | `Correct an appointment detail · change after 6 earlier updates` |
| 流感：医院真的移动预约 | `influenza-booking-reschedule` | 6 | 第 7 批，`move-booking` | `Reschedule an appointment · change after 6 earlier updates` |
| 流感：实验室更正报告 | `influenza-report-result-correction` | 6 | 第 7 批，`correct-report-result` | `Correct a test report · change after 6 earlier updates` |
| 糖尿病：伤口门诊真的移动预约 | `type1-diabetes-booking-reschedule` | 27 | 第 28 批，`move-booking` | `Reschedule an appointment · change after 27 earlier updates` |
| 糖尿病：放射科更正 MRI 报告 | `type1-diabetes-report-result-correction` | 27 | 第 28 批，`correct-report-result` | `Correct a test report · change after 27 earlier updates` |
| 糖尿病：更正处方记录中的指导者 | `type1-diabetes-prescription-correction` | 27 | 第 28 批先收到错误转录 `erroneous-transcription`；第 29 批才是 `correct-prescription` | **尚未在下拉框中开放**，见下方入口缺口 |

六个场景都设置了 `excludeRemainingBaseline: true`。变更之后不会自动接着播放原基础故事的其余资料。例如，流感第 7 批随访完成不属于这些变更分支；不能因为它也是“第 7 批”而混为同一条事件。

## 基础检查点怎样认

### 流感：6 / 7 批

患者为 `syn-patient-flu-001`。普通基础故事依次是：

| 实际批次 | delivery ID | 本批关键记录 |
| --- | --- | --- |
| 1 | `flu-run-001` | 护士首次联系、医生就诊预约 |
| 2 | `flu-run-002` | 医生评估、采样安排、结果电话安排 |
| 3 | `flu-run-003` | 已采样、采样安排完成 |
| 4 | `flu-run-004` | 原始 PCR 报告 `doc-flu-004-pcr-report` |
| 5 | `flu-run-005` | 医生解释结果；结果电话完成；护士随访预约 `arr-flu-follow-up-original` |
| 6 | `flu-run-006` | 护理消息 `doc-flu-006-patient-message`，收到时间 `2026-02-04T12:45:00+02:00` |

第 6 批必须已经点击 `Publish to patient`，当前没有待审核提案。患者应仍有已确认的医生判断、居家护理和原护士电话安排。不要再接收普通基础故事的第 7 批随访完成记录。

### 糖尿病：27 / 36 批

患者为 `syn-patient-t1d-foot-001`。第 27 批是 `t1d-run-025`，收到时间 `2025-10-08T13:15:00+03:00`，本批记录为 `doc-t1d-017-discharge-summary`。

**不要按 `t1d-run-025` 的尾号误算成第 25 批。**基础故事中额外包含 MRI 安排和实际检查完成两批，因此它实际是第 27 批。

与变更直接相关的资料已经在这个检查点之前到达：

| 实际批次 | delivery ID | 关键记录 |
| --- | --- | --- |
| 16 | `t1d-run-016` | 清创术完成 |
| 18 | `t1d-run-mri-plan` | MRI 预约与设备安排 |
| 19 | `t1d-run-mri-completed` | MRI 和设备处理完成 |
| 20 | `t1d-run-018` | 原始 MRI 报告 `doc-t1d-014-mri-report` |
| 25 | `t1d-run-023` | 出院口服抗生素处方 `doc-t1d-018-antibiotic-order` |
| 26 | `t1d-run-024` | 出院护理说明、10 月 10 日伤口门诊预约 `arr-t1d-wound-oct10-original`、居家护士安排 |
| 27 | `t1d-run-025` | 出院总结 `doc-t1d-017-discharge-summary` |

第 27 批已经发布且无待审核提案后，才能从这个位置接续分支。手术、既有用药、长期糖尿病护理、出院护理和原预约都应已存在。普通基础故事走到第 36 批的最终状态，不能直接当成第 27 批检查点。

## 原记录链和变化内容

### 1. 流感预约记录更正

- 来源身份：`system-north-health-centre / influenza-local-001 / ARR-flu-follow-up`。
- 原记录：`arr-flu-follow-up-original`，revision `original`，基础第 5 批收到。
- 新记录：`influenza-booking-corrected`，revision `correction-B`，predecessor `original`，操作 `correct`。
- 第 7 批 `correct-booking` 于 `2026-02-04T12:56:00+02:00` 到达；更正签署/生效于 `12:55`，原临床背景时间仍为 `12:28`。
- 原显示：2 月 10 日 `10:00–11:00` 护士电话。更正后：2 月 10 日 `09:30`，结束时间没有记录。
- 这是“先前记录传错，实际约定时间没有被重新协商”的例子，不能把它说成医院重新改期。当前安排身份仍是 `flu-follow-up`，不能复制成两个有效预约。
- 来源链接仍指向 `doc-flu-005-physician-result-note`；它与护理消息中的旧时段保留为历史背景，不能压过最新的明确更正。新准备说明只写既有回电方式仍可用，不应继续把原 `11:00` 当成新预约结束时间。

### 2. 流感真正改期

- 同一来源身份和原记录：`ARR-flu-follow-up`，`arr-flu-follow-up-original` / `original`。
- 新记录：`influenza-booking-moved`，revision 同名，predecessor `original`，操作 `reschedule`。
- 第 7 批 `move-booking` 于 `2026-02-04T12:56:00+02:00` 到达。
- 原预约：2 月 10 日 `10:00–11:00`。新预约：2 月 11 日 `10:00`；新结束时间未知，不能沿用 `11:00`。
- 当前卡片仍应说明是 `Nurse follow-up call`。`Appointment moved` 应说明发生了什么变化；旧日期需要标为不再有效。
- 新记录明确不需要出行或空腹，既有护士回电方式保留；没有新药物或新的空腹要求。

### 3. 流感报告更正

- 来源身份：`system-clinical-microbiology / influenza-local-001 / SYN-FLU-SRC-004`。
- 原记录：`doc-flu-004-pcr-report` / revision `original`，基础第 4 批收到；原来记录甲型流感病毒检出。
- 新记录：`influenza-report-result-corrected` / 同名 revision，predecessor `original`，操作 `correct`。
- 第 7 批 `correct-report-result` 于 `2026-02-04T12:56:00+02:00` 到达；更正签署/生效于 `12:55`。原检测临床时间 `11:58` 保留，不能把更正当成重新做了一次检查。
- 当前结果改为甲型流感病毒未检出；乙型流感和新冠病毒仍未检出。
- 更正记录明确：已经通知负责团队，本身不修改诊断、不新开药、不取消照护安排。`doc-flu-005-physician-result-note` 的既往判断应保留为有日期的历史，不能自动当成医生已经复核过更正结果。
- 这个分支到第 7 批结束，**没有后续医生复核记录**。需要演示医生明确改判断时另选 `influenza-physician-diagnosis-revision`；该分支第 7 批是报告更正，第 8 批 `flu-physician-diagnosis-revised` 才是医生重新判断，不能混进本场景。

### 4. 糖尿病伤口门诊改期

- 来源身份：`system-regional-public-hospital / type1-diabetes-local-001 / ARR-t1d-wound-oct10`。
- 原记录：`arr-t1d-wound-oct10-original` / revision `original`，基础第 26 批收到。
- 新记录：`type1-diabetes-booking-moved` / 同名 revision，predecessor `original`，操作 `reschedule`。
- 第 28 批 `move-booking` 于 `2025-10-08T13:26:00+03:00` 到达；签署/生效于 `13:25`，原临床背景 `12:50` 保留。
- 原预约：10 月 10 日 `10:00`，`09:50` 到达。新预约：同日 `14:00`，`13:50` 到达。新旧预约结束时间都未知。
- 地点保持 Regional Public Hospital，outpatient entrance B，level 1，Wound Clinic reception 2。带保护鞋、药物清单和血糖仪，无需空腹。
- 链接到 `doc-t1d-029-discharge-care-instructions`；来源明确既有伤口护理和紧急联系说明继续。既有居家护士安排与长期糖尿病护理不能因为这个改期消失。

### 5. 糖尿病 MRI 报告更正

- 来源身份：`system-regional-public-hospital / type1-diabetes-local-001 / SYN-T1D-FOOT-SRC-014`。
- 原记录：`doc-t1d-014-mri-report` / revision `original`，基础第 20 批收到。
- 新记录：`type1-diabetes-report-result-corrected` / 同名 revision，predecessor `original`，操作 `correct`，仍通过 `report-of` 链接 `arr-t1d-mri-original`。
- 第 28 批 `correct-report-result` 于 `2025-10-08T13:26:00+03:00` 到达；更正签署/生效于 `13:25`；原报告临床时间 `2025-10-07T14:10:00+03:00` 保留。
- 原结论：MRI 未发现残余可引流积液。新结论：这次复核无法排除少量术后残余积液，需要结合临床判断。骨髓相关描述没有改动。
- 新报告明确本身不改变诊断、不新开药、不取消照护。已完成清创、实际给药、出院等历史应保留；系统不能自行宣布需要再手术、继续住院或换药。
- 这个分支没有后续医生复核资料。必须如实显示仍需团队判断，而不是自己把它变成新的治疗决定。

### 6. 糖尿病处方记录更正

- 来源身份：`system-regional-public-hospital / type1-diabetes-local-001 / SYN-T1D-FOOT-SRC-018`。
- 原记录：`doc-t1d-018-antibiotic-order` / revision `original`，基础第 25 批收到，原文已经正确记为病房护士做用药指导。
- 第 28 批：`t1d-prescription-erroneous-copy` / 同名 revision，predecessor `original`，操作 `amend`。收到于 `2025-10-08T13:31:00+03:00`，签署/生效于 `13:30`；它错误地把指导者写成开药医生。
- 第 29 批：`t1d-prescription-corrected` / 同名 revision，predecessor `t1d-prescription-erroneous-copy`，操作 `correct`。收到于 `2025-10-08T13:36:00+03:00`，签署/生效于 `13:35`；明确更正为病房护士。
- 完整链是 `doc-t1d-018-antibiotic-order [original] → t1d-prescription-erroneous-copy → t1d-prescription-corrected`。不是原记录直接跳到最终更正；第 28、29 批都需要独立审核和发布。
- 这个例子**不是剂量更改**。药物仍为 Flucloxacillin Orion 750 mg，药名、剂量、32 片数量、给药时间和疗程日期均没有改变。新的患者页不能误报停药、换药或新处方。
- 原记录与两次修订都通过 `replaces-order` 链接 `doc-t1d-027-iv-antibiotic-order`，表示此前已有静脉到口服的处方转换背景；本次更正没有重新执行该转换。

## 从现有基础检查点接续的 UI 操作

适用于前五个当前已有入口的场景；处方场景先补下方入口后采用同样方式。

1. 在医护端选择对应病例，另一标签打开相应患者页。先核对是普通基础故事的流感第 6 批或糖尿病第 27 批，且当前更新已经 `Publish to patient`，没有待审核提案。
2. 打开 `Other demo options`，只在下拉框中选择目标选项。选择本身不会接收记录。
3. 点一次 `Start selected option`。在精确匹配的基础检查点，不应出现“重新开始”的确认框；服务会从第 7 批或第 28 批接收真正变更，而不是重新收到第 1 批。
4. 若出现说明会清空并重新播放的确认框，先取消，核对是否已超出检查点、基础故事是否通过 scenario 启动，或是否已处于另一个场景。不要为了继续而盲目确认。
5. 等候选提案出现。患者标签必须仍是发布前的旧结果/旧预约；医护端才显示新提案。先记录这一状态，再点 `Publish to patient`。
6. 发布后再检查患者页的新结果/新预约、明确的变化说明、旧信息的历史身份，以及未受影响的护理和安排。
7. 一条变更的场景在此结束。处方更正有两条变更：完成第 28 批发布后，点 **`Enter next record →`** 收到第 29 批，更正指导者；不要再次点 `Start selected option`。

如果从空状态点 `Start selected option`，它只会收到该场景的第 1 批基础资料；需要逐批审核发布到第 7/28/29 批。这是另一种完整回放方式，不是从现有检查点接续。不要把“还在第 1 批”误判成改期资料不存在。

### 后端实际要求比 UI 的数字更严格

`app.py` 的 `can_continue_from_checkpoint` 要求同时满足：

- 已收来源 key 的完整集合，精确等于该场景 `baselinePrefix` 对应的基础来源集合；
- 已有视图没有 `demo_context`。

只看页面版本号或已完成数量并不足够。用 `Full care journey` 场景推进的基础过程会留下 `demo_context.kind = scenario`，无法作为无重置的分支起点。已经进入某个变更分支，再启动另一分支也需要独立重来。

当前 `Enter next record` 在待审核时禁用，但 `Start selected option` 没有采用同样的待审核禁用条件（`app.js:163`、`:171`）。第 6 轮操作时必须先把当前提案处理完，不在待审核中再启动场景；这只是读代码得到的操作注意点，本轮未改产品。

## 第 6 轮之前需补的最小入口

处方更正的数据和运行接口已经存在，当前缺的是医护端可选项。

- 文件：`pathway_generator/cases.py`。
- `Case.metadata()` 的 `featured_kinds` 在第 75 行开始，第 95 行只输出其中的种类；缺少 `prescription_record_correction`。
- 第 83 行开始的 `titles` 也没有该种类的患者友好名称。
- 最小修改：在 `featured_kinds` 加入 `prescription_record_correction`，在 `titles` 增加 `prescription_record_correction: "Correct a prescription record"`。该种类仅糖尿病病例存在，因此不会给流感增加没有数据的选项。
- 预期下拉框文字：`Correct a prescription record · change after 27 earlier updates`；实际更正仍在第 29 批，前一批是错误转录。不要把它改成只投递最后的更正来省一步。
- 本文只登记缺口；未实施此修改。

## 走查时应留存的证据

每条变更都留三份患者状态：变化前、提案待发布、正式发布后。前两份当前医疗内容应一致；第三份应只把有新来源支持的信息改掉。对处方分支，第 28 批和第 29 批分别留这三份，不能只保存最后一张图。

患者不应需要看来源编号才能理解变化。来源链供医护核对，患者首屏应能说清“什么变了、现在按哪个时间/结果看、原来的什么仍然有效”。这些是后续走查判据，本次仅完成场景定位，不能记作通过。

## 核对来源

- `data/synthetic/lifecycle/influenza.inputs.json:3485`：预约记录更正；`:3503`：真正改期；`:3730`：报告更正。
- `data/synthetic/lifecycle/type1-diabetes.inputs.json:11339`：真正改期；`:11603`：报告更正；`:11852`：处方记录更正。
- 对应原始文书：`data/synthetic/case-a-influenza-v0.1.json`、`data/synthetic/case-b-type1-diabetes-foot-debridement-v0.1.json`。
- `pathway_generator/cases.py:18`、`:57`、`:62`、`:69`：原始来源边界和场景事件组合；期望答案不进入运行输入。
- `pathway_generator/cases.py:75`、`:83`、`:95`：医护端开放的种类、名称和筛选。
- `pathway_generator/app.py:594`、`:595`、`:606`、`:609`：检查点接续、重复启动与重置规则。
- `pathway_generator/web/app.js:50`、`:1611`、`:1621`：选项文字和 UI 启动判断。
- `tests/test_generator_api.py:106`、`:129`、`:141`：既有检查点接续、不匹配时拒绝静默覆盖、同场景重复启动会重放的已有测试。本文未重新运行这些测试。
