# 患者短解释：来源与维护记录

日期：2026-11-10。对应患者体验第三阶段的“在相关步骤旁讲明白常见医学词”。资料文件：[patient-explanations-v1.json](../../data/knowledge/patient-explanations-v1.json)，初始版本 `1.0.0`，语言为英语。

## 这份资料解决什么

患者不用先认识 `debridement`、`offloading` 或 `MRI`，才能知道页面在讲什么。每条解释只用一两句讲一个词，放到相关就医步骤旁；不把整本疾病手册堆到首页。

这些文字在维护资料时统一写好。运行产品时按固定编号读取，所有患者看到同一版本；不让 AI 针对每位患者临时编写医疗常识。这份短解释库补充现有的 `catalog-v0.2.json`，不替换原库，也不改变病例、检查结果、处方或原有生成缓存。

患者自己的情况仍以已经收到并发布的医疗记录为准。例如，“MRI 使用磁场和无线电波”来自通用资料；“你需要几点到、能否进食、是否使用对比剂”必须来自这个患者的实际安排。通用资料不能补出这些安排。

## 实际查看的来源

本轮直接读取下列官方网页的英文正文，全部返回 HTTP 200。没有把搜索结果摘要当作正文证据。日期是网页明确显示的内容更新时间，不是本次访问日期。

| 来源编号 | 官方页面与发布方 | 地区 | 页面显示的日期 | 采用的内容 |
| --- | --- | --- | --- | --- |
| `source-nhs-flu-en` | [Flu](https://www.nhs.uk/conditions/flu/)，NHS | 英国 | `Page last reviewed: 03 February 2026` | 流感属于病毒感染，以及发热、身体疼痛、干咳这些一般症状 |
| `source-hv-nose-samples-en` | [Respiratory and saliva samples](https://www.terveyskyla.fi/en/examinationhub/laboratory-examinations/respiratory-and-saliva-samples)，Health Village | 芬兰 | `Updated 5.11.2025` | 鼻部黏液样本可用来查找感染迹象 |
| `source-hv-laboratory-en` | [What is examined in laboratories?](https://www.terveyskyla.fi/en/examinationhub/laboratory-examinations/what-is-examined-in-laboratories)，Health Village | 芬兰 | `Updated 28.10.2025` | 实验室检查各类样本 |
| `source-hv-examination-questions-en` | [Frequently asked questions about examinations](https://www.terveyskyla.fi/en/examinationhub/information-about-examinations/frequently-asked-questions-about-examinations)，Health Village | 芬兰 | `Updated 16.10.2025` | 检查是了解整体病情的一部分；结果由开单机构提供 |
| `source-hv-type1-cause-en` | [What causes type 1 diabetes?](https://www.terveyskyla.fi/en/diabeteshub/diabetes/type-1-diabetes/what-causes-type-1-diabetes)，Health Village | 芬兰 | `Updated 7.4.2026` | 身体免疫反应损伤产生胰岛素的细胞 |
| `source-hv-insulin-en` | [Functions of the pancreas and insulin](https://www.terveyskyla.fi/en/diabeteshub/diabetes/diabetes-as-a-disease/what-is-diabetes/functions-of-the-pancreas-and-insulin)，Health Village | 芬兰 | `Updated 7.5.2025` | 胰岛素与血糖的关系 |
| `source-hv-foot-en` | [Foot problems in diabetes](https://www.terveyskyla.fi/en/diabeteshub/diabetes-complications/diabetes-and-feet/foot-problems-in-diabetes)，Health Village | 芬兰 | `Updated 14.1.2025` | 足部感觉、血管变化与伤口愈合问题 |
| `source-hv-mri-en` | [Magnetic resonance imaging (MRI) examination](https://www.terveyskyla.fi/en/examinationhub/imaging-examinations/magnetic-resonance-imaging-mri-examination)，Health Village | 芬兰 | `Updated 28.10.2026` | 强磁场和无线电波生成身体内部图像 |
| `source-nice-foot-ulcer-en` | [Diabetic foot ulcer](https://www.nice.org.uk/guidance/ng19/ifp/chapter/Diabetic-foot-ulcer)，NICE 的患者资料 | 英国 | `This page was last updated: 18 January 2022` | 清创、敷料与伤口减压的词义 |

Health Village 是芬兰大学医院合作的公众医疗信息服务。NHS 和 NICE 属于英国来源，在来源字段中保留 `GB`，显示时应说明英国来源；不能标成芬兰医院给这个患者的医嘱，也不能标成某个芬兰福利服务县的本地规定。这里尚未建立某个指定福利服务县的完整资料包。

NHS 页面还有视频复核日期，本库记录的是正文的 `Page last reviewed`。NICE 页头有整份指南的更新时间，本库记录的是当前患者资料页明确写出的更新时间，二者不能混用。

## 逐条核对的含义与边界

下表说明本轮为什么这样写。完整英语短句、对应的原文短引文和逐项含义说明均保存在 JSON，不依赖这份文档才能追查。

| 固定解释编号 | 用人话解释什么 | 核对时保留的界限 |
| --- | --- | --- |
| `explanation-influenza` | 流感是什么，可能有什么症状 | 说明疾病的一般含义；不把检验发现自动改写成医生已经确诊，不给治疗选择 |
| `explanation-nose-sample` | 鼻部样本用来查什么 | 病例没有明确实际采用的工具，所以不写成“已经使用拭子”；也不添加采样过程、疼痛程度或准备要求 |
| `explanation-lab-result` | 实验室检查样本，医护结合其他信息理解结果 | FAQ 的“整体病情”句位于检查结果解释的上下文；本地只保留这一通用原则，不外推某项检验的准确性、诊断结论或出报告时间 |
| `explanation-type1-diabetes` | 身体的防御系统损伤产生胰岛素的细胞，胰岛素帮助控制血糖 | 不增加新的个体诊断，不给胰岛素调整、剂量或血糖目标 |
| `explanation-foot-wound` | 糖尿病可能影响足部感觉和血流，伤口可能愈合较慢 | 源文同时说明长期高血糖相关神经、血管变化和愈合问题；采用“可能”，不声称这个患者已有动脉病，不预测他的愈合时间 |
| `explanation-debridement` | 清创是从伤口移除坏死、受损或感染组织 | 只解释名词，不决定是否手术、用什么方法或麻醉 |
| `explanation-mri` | MRI 用强磁场和无线电波形成体内图像 | 不从通用页面复制个人进食、设备安全、用药、对比剂或检查时长安排 |
| `explanation-wound-dressing` | 敷料是伤口愈合期间使用的覆盖物 | 不选择敷料种类，不告诉患者自行换药 |
| `explanation-offloading` | 减少足部伤口承受的压力，帮助愈合 | NICE 原文举了石膏例子，本地解释只采用“减压”含义；不把石膏变成本病例的治疗安排，也不替换病历已有的保护鞋要求 |

本轮对每条解释检查了：是否为一两句、是否有对应来源、是否把“可能”写成“必然”、是否新增个体事实、是否夹带剂量或准备要求。已经逐条完成 AI 辅助的原文与含义比较，未做合格医疗人员审核或临床验证；这些属于内部维护状态，不作为患者流程里的提示横幅。

## 证据如何保留

- 每个来源记录实际网址、发布方、地区、语言、访问日期、页面更新时间及 HTTP 状态。
- `evidenceExcerpts` 保存本次采用的原文短引文；每条解释的 `evidence` 说明该引文支持了哪部分意思。
- `articleTextSha256` 是本次读取正文的数字摘要：优先取第一个 `article`，否则取 `main`，再否则取整页；去掉脚本、样式和导航等元素，合并空白后计算 UTF-8 文字的 SHA-256。它用来识别这次检查的正文，不是网页永久存档，也不能单独证明改写正确。
- 临时作者脚本 `tmp/build_patient_explanations.py` 用于这次资料制作：并行读取官方页面，检查引文和更新时间确实出现在正文中，再输出初稿。它不在用户请求或路径生成时运行，网络连通也不是产品展示解释的前提。

## 更新时怎么做

1. 从患者真正不懂的词出发，只补当前演示需要的解释；不要为了增加条目而扩写疾病风险。
2. 优先找芬兰公共医疗机构的患者资料。使用其他国家资料时保留地区，选择可通用的含义，不挪用当地就医安排。
3. 实际打开正文，核对原文、日期与含义；页面打不开就记录未知，不把搜索摘要补成已核实正文。
4. 更新引文、正文摘要和复核日期。已冻结版本的解释、含义或支持来源发生变化，都应提升条目版本与整库版本，不静默覆盖旧版。
5. 查一遍对应步骤：一般解释只按明确条目编号关联，不能挤走患者自己的时间、地点、准备、结果和处方。找不到可用条目时保留病历中的内容，不让模型补写。
6. 检查读起来是否像是在解释这个词，而不是在对患者下新的医嘱。产品显示短解释及来源入口；维护用引文、哈希和审核字段不占患者主要阅读区域。

本轮查找时 HUS 影像入口曾返回 403，未将其内容作为已核实来源；最终采用可直接读取的 Health Village MRI 页。搜索入口出现过同意页或不相关结果，因此来源证据以最终实际读取的官方正文为准。
