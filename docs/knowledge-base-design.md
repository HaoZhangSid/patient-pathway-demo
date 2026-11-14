# 知识库结构设计

知识库只解释病例中已经记录的护理事项。它不判断患者发生了什么，不创建诊断，也不增加处方。患者个人的事实、时间、地点、剂量、预约和医护计划仍然来自病例记录。

患者页面的放置位置、阅读顺序和交互要求见 [患者知识体验设计](knowledge-patient-experience.md)。

## 一条知识包含什么

每条知识包含稳定的 `explanationId` 和版本、患者能看懂的标题和摘要、适用受众、稳定的 `topicTags`/`conceptKeys`、支持的路径事项类型、来源编号、证据摘录、适用国家或地区、语言、审核状态以及 `patientSpecificAdvice: false`。

维护中的正文保留给旧客户端。新客户端可以按 `displayOrder` 显示 `contentBlocks`：

- `text`：固定的编辑文字；
- `image`：本地图片或发布方地址，必须有准确的 `altText` 和说明；
- `video`：发布方或托管视频，必须有文字稿或可读摘要；
- `audio`：可选的朗读版本，必须有文字稿；
- `document`：官方来源或可打印资料。

第一块内容必须用文字说明重点。媒体只能补充理解，不能替代文字。图片或视频加载失败时，患者仍要能看到文字和来源链接。

## 如何关联到路径

生成器根据稳定概念或事项类型匹配知识，例如 `test`、`test_result`、`procedure`、`medication_general`、`wound_care`、`rehabilitation`、`caregiver` 和 `when_to_contact_service`。它不从疾病治疗模板选择内容。匹配只表示“这条知识解释这个已经记录的事项”，不表示“患者应该接受这项治疗”。

### 数据驱动的匹配

`pathway_generator/knowledge_matching.py` 使用维护的数据规则，不在 Python 代码里写死疾病名或知识条目编号。`1.3.0` 解释目录保存词汇和匹配规则。优先使用提取结果中的 `concept_keys`；`conceptAliases` 为没有概念键的旧提取结果提供常用名称。匹配器不会搜索任意细节、来源编号或整篇原文，因为一条预约消息可能提到多个其他预约。

每条知识可以有 `matching` 对象。例如，新的肺功能检查可以用数据添加路由规则：

```json
{
  "conceptKeys": ["spirometry"],
  "supportedEventTypes": ["test"],
  "matching": {
    "conceptsAny": ["spirometry"],
    "namePatterns": ["\\bspirometry\\b", "lung function test"],
    "activityTypes": ["test"],
    "placement": "activity",
    "priority": 20
  }
}
```

这只是路由示例，不是新增医疗内容。真正的文字、证据、来源和媒体仍要写在普通知识条目中。

匹配可以按具体概念或维护的名称模式进行，并受事项类型、事实类型、明确状态、受众和语言限制。`contextConceptsAny` 可以要求病例中明确出现某个背景；例如糖尿病足知识不能因为事项名称里有“足部”就挂到普通足部伤口上。`genericEvent: true` 表示这确实是通用说明。不能因为事项类型都是 `test`，就把 MRI 解释挂到所有检查上。

放置方式也是数据：

- `activity`：解释对应的记录事项；
- `first`：在该主题第一次出现时介绍；
- `first_per_status`：在记录状态第一次变化时介绍，例如从疑似诊断变为确认诊断；
- `report_representative`：挂到页面显示的代表性实验室报告，而不是每个组成结果上。

展示层负责跨事项放置和去重；`match_explanations()` 只为一项事项选择编号。停用内容、语言不符的内容和患者专属建议都会被排除。阴性检查结果仍可以显示“什么是报告”的一般解释；被否定或撤销的诊断不能作为当前诊断引入疾病知识。没有匹配时返回空列表，不自动生成医疗科普。

旧的发布方链接目录仍要保留内容和目录版本，以保证病例引用稳定。路由元数据有单独的 `matchingVersion`，并和解释目录一起计入 `knowledge_signature()`；匹配规则或多媒体元数据发生变化时，生成器可以识别变化，而不必重写病例来源。

## 如何维护一条知识

1. 添加或更新来源，记录发布方、网址、语言、适用地区、获取日期和证据摘录。
2. 用证据支持的短句写中性解释。不能增加病例没有提供的个人剂量、诊断、预约或动作。
3. 添加受众和概念标签。如果同一内容对家属或专业照护人员也有用，使用 `caregiver`，不要因此创建第二条疾病路径。
4. 只有媒体确实有帮助时才添加。图片记录替代文字；视频和音频记录文字稿或摘要。
5. 内容意义或来源变化时增加版本。旧版本要停用，不能悄悄覆盖。

当前目录很小，只覆盖流感和 1 型糖尿病足部清创演示。它展示的是结构，不是完整的芬兰医学知识库。

## 演示视频

`1.2.0` 目录包含两个公开 YouTube 视频。2026-11-11 已用 YouTube oEmbed 元数据核对标题、发布方和缩略图；视频来源的摘要只记录已核对的元数据，不代表检查过视频中的每一句话。

- **What to expect during your MRI scan** — Bristol NHS Foundation Trust，英语：<https://www.youtube.com/watch?v=V53X55On_Bg>
- **Mayo Clinic Minute: 5 steps to diabetic foot care** — Mayo Clinic，英语：<https://www.youtube.com/watch?v=SulNOSMMNLY>

每个视频保存固定的标题、发布方、语言、摘要、YouTube 地址、`youtube-nocookie.com` 内嵌地址和已核对的缩略图地址。视频不自动播放；无法内嵌时仍保留普通来源链接，视频前先显示固定文字。紧凑卡片只显示短解释和展开入口，媒体放在展开内容中。

呼吸道采样搜索到的是针对 COVID 的采样演示，因此没有把它加入流感知识。这样可以避免把另一种检查的准备方法误当成当前患者的准备要求。
