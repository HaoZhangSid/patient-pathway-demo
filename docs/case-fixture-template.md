# 病例 Fixture 模板 0.3

创建或审核 `data/synthetic/` 下的当前病例时使用本说明。当前格式是 0.3，是项目自有的 JSON 格式，只借用了 FHIR 的资源名称和形状；它不是 FHIR Bundle，也不声称符合 FHIR。0.2 增加了外部事实覆盖台账，0.3 增加了每次接收更新的患者页面预期，以及跨文档临床投影的字段级来源。旧格式仍可用于归档回归病例。

所有病例都必须通过 [病例完整性与拟真标准](case-fidelity-standard.md)。当前校验器没有覆盖该标准的全部内容，所以校验通过不等于病例接受。接受病例必须有版本化事实覆盖台账；如果把台账直接放进 Fixture，必须通过明确的格式版本变更加入。

## 顶层必需字段

| 字段 | 类型 | 用途 |
| --- | --- | --- |
| `fixtureFormatVersion` | string | 当前病例必须是 `0.3`。 |
| `internalMetadata` | object | 内部格式和审核记录，包括 `coverageLedgerPath`；不能渲染到患者路径。 |
| `dataset` | object | 场景编号、版本、来源、场景、地区和审核状态。 |
| `patient` | object | 一个有稳定编号和相关背景的虚构患者。 |
| `scenario` | object | 病程选择及其假设的简短说明。 |
| `conditionEpisode` | object | 一次病程或持续病程，包含起止状态和链接。 |
| `condition` | object | 疾病身份及其核实/状态历史。 |
| `encounters` | array | 按时间排列的医疗接触。 |
| `sourceRecords` | array | 作为输入的虚构原始笔记、报告和医嘱。 |
| `inputEvents` | array | 按顺序接收的事件及单独编写的提取预期；候选断言只是比较数据，不是原始提取输入。 |
| `demoReviewedClinicalProjections` | array | 模拟审核步骤完成后的结构化记录。 |
| `pathwayTemplate` | object | 可复用步骤、规则和一般健康信息链接。 |
| `expectedPathway` | object | 仅供评估使用的最终路径和逐事件患者页面预期；不能提供给路径生成器。 |
| `expectedDemoReviewOutcomes` | array | 仅供评估使用的审核决定和路径变化；不能作为生成器输入。 |
| `demoReviewOutcomesAreNotClinicalValidation` | boolean | 必须为 `true`，表示模拟审核不是临床验证。 |
| `workflowReviewTrail` | array | 模拟审核决定及每个决定产生的路径版本。 |
| `knownDataQualityIssues` | array | 仍未解决或需要记录的临床、编码、术语问题。 |
| `replayTests` | array | 回放检查使用的事件和预期行为。 |
| `clinicalSources` | array | 一般指南或术语来源，包含版本和上下文。 |
| `reviewChecklist` | object | 说明这个 Fixture 检查过什么、还没检查什么。 |

任何病例都不能标成 `compact`，也不能作为共享覆盖标准的例外。记录和节点数量可以自然不同，但每个与路径有关的来源事实都必须在覆盖台账中有明确处理结果。主要临床评估、治疗决定、出院或结果不能缩成一行占位文字。

## 事实覆盖台账

每个当前 Fixture 通过 `internalMetadata.coverageLedgerPath` 指向 `data/synthetic/coverage/` 下的版本化 JSON 台账。台账对每个来源记录有一项，对每个与路径有关的原子事实有一行。每行记录准确的来源摘录、断言编号、接受的投影编号和路径节点编号；如果没有投影，要说明具体原因。还要记录未解决问题和审核类型。即使某个来源没有与路径有关的事实，也必须出现在台账中。

格式 0.3 会检查台账中的断言和投影是否真的指向该来源、每个投影是否写出了事实断言、是否遗漏临床投影。这是证据链接检查，不是事实清单穷尽性的证明。

## 每次更新的患者页面

每个 `expectedPathway.savedVersions[]` 都要有 `patientView`。其中 `asOf` 等于对应输入事件的 `receivedAt`，并包含普通英文的 `currentStage`、`nextActions` 和 `nodes`。每个节点包含编号、标题、状态、文字、准确的 `sourceReferences`、可选的 `referenceRefs` 以及已知的计划/实际时间段。每个下一步也要有文字和支持来源。显示状态必须和该版本的 `nodeStates` 一致。

已安排的事项在记录到达前只能显示为计划；完成文字要等完成记录到达后才出现。来源时间本身不能证明系统当时已经收到记录，必须看当前或更早的输入事件是否已经送达。没有结构化预约资源时，已记录的安排可以使用空的 `referenceRefs`。不能借用未来接触来填空。只有日期的临床时间要保持日期精度，不能补出分钟。

`validate_patient_views.py` 会用累计导出的资源检查这些边界，但不会检查自然语言是否好懂、生成页面或证明临床有效。仍需要人工阅读来源和快照文字。

跨多个文档的临床投影，要用 `fieldSources` 把静态字段绑定到来源文档，例如把 `/description` 映射到来源编号。随时间变化的字段使用包含 `value`、`effectiveAt` 和 `sourceDocumentIds` 的 `fieldHistory`。现有状态/代码历史也要保留各自来源。所有临床叶子字段都要覆盖；不能把后来才出现的数组内容整体映射到早期文档。未知的必需字段应让导出失败，不能从未来来源填充。事件级来源编号要保留跨更新的证据链。

## 输入和预期答案必须分开

默认回放输入明确标记为 `source_extraction`，只包含已经送达的原始 `sourceRecords`、患者编号和事件接收元数据。它不包含编写的 `candidateAssertions`、审核后的临床投影、审核决定、患者页面预期或病例专属 `pathwayTemplate`。否则，用最终诊断选择的模板可能会把首次接触时尚未支持的信息泄露进去。来源编写笔记也不能放入输入。来源内容和来源证据仍要完整保留。

预期审核结果放在按 `eventId` 索引的 `expectedDemoReviewOutcomes` 中。回放报告把编写的断言编号放在 `expectedComparison` 下，与构造出的输入分开。输入构造器会递归拒绝已识别的评估答案字段，即使它们藏在来源记录内部，也不会返回被污染的来源提取输入。

后续可以另做“路径组装”测试，故意从固定的提取事实或审核事实和选定模板开始。此类测试必须明确标为组装测试，预期路径结果要单独保存，不能说成从原始文档提取出的端到端生成结果。当前回放命令只实现来源输入审计，没有实现该组装阶段。

`inputEvents` 应按 `receivedAt` 排序。每个事件指出其来源记录；候选断言作为提取比较数据并列保存。候选断言只是提案，不是批准的临床事实。要区分：

- `sourceStatementStatus`：来源文字表达了什么，以及来源是否明确；
- `clinicalVerification`：记录中的临床事实是否已经确认；
- `reviewOutcome`：流程如何处理候选断言；
- 路径节点上的 `workflowStatus`：事项是计划、进行中、已完成、已取消或其他状态。

手工编写的断言把 `extractionConfidence` 设为 `null`，并在 `extractionConfidenceReason` 解释原因；没有运行提取模型时不能编造模型置信度。

## 语言

当前文档使用中文说明，但病例中的所有可读内容、原始来源正文、标题、摘要、标签、审核说明和测试预期仍按项目病例标准使用英文，并将相应展示语言设为 `en`。患者实际偏好语言和来源原文语言要在标准语言字段中准确保存，例如 `fi-FI` 可以同时配英文显示文字 `Finnish`。`clinicalSources.language` 表示链接页面的原文语言，`displayLanguage` 表示 Fixture 中的英文标题、发布方和说明。知识引用中，`displayLanguage` 表示 Fixture 显示的英文，`sourceLanguage` 表示链接来源本身的语言。官方名称、产品名、标准代码和网址不能为翻译而破坏身份或追溯关系。

## 证据和引用

每个原始来源的完整文字放在 `sourceRecords[].content`。`contentHash` 是这段 UTF-8 原文的小写 SHA-256 十六进制摘要。每个 `sourceSpan` 必须指向存在的来源文档，并且摘录要和原文完全一致。Fixture 中所有结构化来源证据都必须能解析到来源记录，伴随摘录也必须匹配该记录。

各集合中的编号不能为空且不能重复。输入事件、来源记录、投影、模板步骤、路径节点、证据关系、知识条目、审核和保存的路径版本之间的引用必须能解析。涉及资源类型时使用 `Observation/id` 这样的类型化引用。

## 时间和状态

只有日期的值使用 ISO 日期。日期时间必须有明确 UTC 偏移；芬兰护理时间线按 `Europe/Helsinki` 解释。区分事情实际发生时间、笔记编写时间和系统接收时间。计划时间和实际时间分别记录。时间未知时保留未知，并在状态字段说明，不能用邻近事件时间填补。

没有结果证据不能把病程关闭为已解决。记录到的死亡是独立结果，不能因为没有后续记录就推断死亡。模拟审核者要明确写成 `simulated_demo_workflow`，不能暗示真实医生审核过病例。

## 检查命令和提醒

在项目根目录运行：

```powershell
python scripts/validate_fixtures.py
python scripts/validate_patient_views.py
python scripts/replay_fixtures.py
python scripts/export_fhir_fixtures.py
python scripts/validate_knowledge_catalog.py
python -m unittest discover -s tests -v
```

检查器会在必需结构错误、编号重复、来源摘要或摘录不匹配、内部引用无法解析、时间顺序错误或缺少时区偏移时失败。已知临床、代码集、单位或术语问题放入 `knownDataQualityIssues`。未解决问题会标成 `BLOCKER`；有来源支持但不改变声明路径的未知项可以标成 `documented_not_error` 并显示为 `NOTE`。`STRUCTURE PASS` 只表示结构检查通过，不表示病例接受。命令退出码只涉及结构检查，病例接受要单独判断。检查通过不能证明临床正确或符合 FHIR。

按照病例完整性标准，任何可能改变患者页面或路径行为的未解决问题都会阻塞接受。

回放命令按 `receivedAt` 顺序处理 `inputEvents`，审计未来提取器会收到的纯来源输入。它将预期审核结果和编写的断言编号单独报告，统计重复来源摘要，并在生成器尚未存在时标记跳过路径生成。内容摘要只能说明内容相同，不能代替跨系统记录身份。重复导入可以在 `replayTests` 声明，不必加入 `inputEvents`。

如果回放声明 `completeTimeline: true`，就必须按接收时间顺序给出每个实际输入事件且各出现一次，包括编号不按数字递增的插入事件。检查器会拒绝缺少、重复或乱序的事件。部分场景可以不写该标记，但不能声称覆盖完整时间线。声明检查通过不等于执行了生成器。

归档的 2 型糖尿病 Fixture 仍可用于重复导入回归测试；其中 `noOp` 表示没有新的临床观察或路径节点，只有审计版本不算临床变化。它不是当前患者病例。

## 导出和知识边界

FHIR 导出按收到的来源证据选择事实，而不是直接读取 Fixture 的最终状态。诊断要在确认来源到达前保留早期的疑似名称和状态。检查申请、采样、最终报告、医生查看结果和患者消息是不同事件。系统接收时间不能证明样本已经到达或患者已经收到消息。建议也不能证明患者已经执行。

维护中的知识目录固定每个知识编号、来源网址、原文语言和条目版本。病例引用必须匹配目录 0.2。选定的内容模式发布原始来源链接；英文标签用于说明链接，来源语言仍要准确。普通路径生成可以选择这些固定条目，但不能改写医学内容。

选定的临床适配器通过 `CodeableConcept.text` 保留来源名称和单位，不发出未经核实的诊断、操作或本地实验室代码，也不擅自解释本地参考范围。FHIR R4 支持只有文字的概念；这不等于芬兰 Profile 合规或医院接入。未来的代码适配器需要单独核实映射和 Profile 验证。

编写虚构病例时，要区分作者新增的版本和找回真实缺失记录。数据集 0.2 要在内部元数据中记录虚构新增内容。新设计的处方或测量必须有自己的来源文字、证据链接、台账覆盖和时间正确的患者页面；即使检查器通过，也不能把它说成观察到的真实事实或临床验证结果。

`visibilityPolicy` 等字段只说明哪些内容出现在概念原型的演示路径中，不是账户、角色或权限系统。本原型不实现权限系统。
