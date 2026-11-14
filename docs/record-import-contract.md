# 原始记录试用与导入接口

日期：2026-11-12。此入口把原文送进现有的提取、整理、审核、发布流程。没有预写路径，也不要求医护手工填写内部事实字段。

## 两个入口

1. **听力原文示例**：四份来源依次展示首次评估、报告、预约、改期。患者 ID 固定为 `trial-hearing-001`。它是通用能力试用，不是第三个完整病例；`GET /api/cases` 仍只有流感和 1 型糖尿病。
2. **自己的原始记录**：粘贴文本，或选择 `.txt` / `.json`。首次导入自动创建独立的 `import-{32位uuidhex}` 患者；续传必须明确选择该导入患者。不能把文件追加到两个活跃病例或听力示例。

两种入口都先产生待审核提案，确认后患者页才更新。当前提案未确认或拒绝时，下一次接收返回 `409`，防止候选内容被覆盖。患者页 URL 为 `/patient/{patient_id}`。

## 听力示例

`GET /api/record-trials` 返回：

```json
{
  "trials": [{
    "id": "hearing",
    "patient_id": "trial-hearing-001",
    "name": "Hearing record example",
    "description": "...",
    "delivery_count": 4,
    "progress": {"completed": 0, "total": 4},
    "next_record_title": "Hearing assessment",
    "review_pending": false,
    "patient_url": "/patient/trial-hearing-001"
  }]
}
```

`progress` 表示收到的来源数；是否已发布另看 `review_pending` 和患者状态，不能把收到误认为发布。

| 请求 | 作用 |
| --- | --- |
| `POST /api/record-trials/hearing/advance` | 只接收下一份来源；此前提取失败时先重试失败来源 |
| `POST /api/record-trials/hearing/import` | 一次导入全部四份来源，产生一个末态提案 |
| `POST /api/record-trials/hearing/reset` | 只清空此示例的状态 |
| `GET /api/record-trials/hearing/source-file` | 下载只含 `records` 原始来源的 JSON |

来源文件为 `data/synthetic/record-trials/hearing.sources.json`。其来源内容与此前真实模型调用的 `scripts/probe_generic_model.py::records()` 一致，可复用相同配置和提取版本的真实缓存。程序不从 `output/` 读取运行所需的来源。

## 文本和 JSON 导入

`POST /api/record-import` 接受：

```json
{
  "content": "Appointment arranged for 2026-11-16 ...",
  "filename": "care-note.txt",
  "patient_name": "Optional display label",
  "record_date": "2026-11-12"
}
```

- `content` 必填，最多 1 MB UTF-8；每批最多 50 份来源。
- `filename` 可省略；有后缀时只接受 `.txt`、`.json`。
- `patient_name` 是可选显示标签，保存在审核及发布结果，不写入原始临床正文。
- `patient_id` 可省略以新建；续传时填写已存在的导入患者 ID。
- `record_date` 是记录本身的日期或带 UTC 偏移量的日期时间。只有原始 JSON 明确提供 `clinicalTime`、`recordDate`、`documentDate`、`authoredAt`，或正文有独立 `Date:` / `Record date:` / `Document date:` / `Recorded:` / `Authored:` 日期行时，才可自动识别。否则要求填写，不能把正文中的预约日期当作记录日期。

接受单个原始 JSON 对象、对象数组、含 `records` 或 `sourceRecords` 数组的对象，以及完整 `SourceEnvelope`。普通对象保留其原始字段，由模型读取；完整来源封装保留原记录 ID、版本、前驱和更正类型，只给来源系统加当前导入的独立命名空间。日期保持原有精度；原作者时间未知时，导入包装时间仅记录收件时间，不当成就医时间。

同一来源系统明确出现多个患者 ID 时拒绝此批。文件必须是一名患者的资料；系统不会猜测任意原文中的姓名是否属于不同患者。

`GET /api/record-imports` 返回：

```json
{
  "imports": [{
    "patient_id": "import-...",
    "name": "Optional display label",
    "patient_url": "/patient/import-...",
    "review_pending": true,
    "revision": 1,
    "history_completeness": "latest_only",
    "created_at": "...",
    "updated_at": "...",
    "has_current_view": 1,
    "has_published_view": 0
  }]
}
```

`POST /api/record-imports/{patient_id}/reset` 只清空该导入患者，不能用于活跃病例或听力示例。

## 任务与确认

接收接口成功返回 `202`：

```json
{"job_id": "...", "patient_id": "...", "status": "queued"}
```

继续沿用 `GET /api/jobs/{job_id}` 查看 `queued` / `running` / `completed` / `failed`。完成结果使用已有的 `result.pathway` 和 `result.proposal`；不要把任务完成当成已发布。

审核及发布沿用 `GET /api/patients/{patient_id}/review` 和现有确认、拒绝接口。已有待审核提案不会返回旧任务 ID；界面应读取该患者现有的审核内容。

## 本轮边界与核对

这是文本与原始 JSON 的概念原型入口。PDF、OCR、FHIR Bundle 和真实医院适配器未实现。预写事实、患者页面、路径模板和测试答案不能作为来源输入；不支持的格式返回可读错误。普通文本只代表收到的资料，不声称完整病史，默认 `history_completeness=latest_only`。

定向核对：`tests/test_record_import.py`、`tests/test_generator_api.py`、`tests/test_gate3_review_api.py`、`tests/test_patient_delivery_api.py` 共 32 项通过，覆盖日期含义、重试稳定、来源版本保留、命名空间隔离、逐份接收、待审核保护和发布边界。此处使用提取替身验证接口，不据此声称真实模型准确性或患者体验已通过。
## Care-team screen

The clinician sidebar has a `Try other records` disclosure. Selecting the hearing source example adds it to the existing `Care story` selector under `Other records`. The main `Enter next record` button sends one source at a time through the existing processing job and review; the complete-import option is separate. The source-file download contains the original records.

The same disclosure accepts a `.txt`/`.json` file (less than 1 MB) or pasted source text/JSON. The file is shown in an editable text area before submission. Patient label and record date are optional inputs; a missing date is reported by the import boundary rather than inferred from an appointment. `Create pathway` creates a separate imported patient. `Add records to` offers only a new pathway or the currently selected imported patient; it never offers the two active demo patients or the hearing trial as upload targets.

Imported patients are recovered from `GET /api/record-imports` in the `Other records` selector. Browser refresh preserves the selected care story within that tab when session storage is available. Resetting an imported record calls its import-specific endpoint and returns to the source form; it does not switch to or reset an active demo case. The patient link remains a separate `/patient/{id}` URL, and unknown patient routes no longer inherit an unrelated demo patient's name.

UI code passes JavaScript syntax checking. Final desktop/mobile walkthrough is performed by the primary agent in the isolated preview, before restarting the main demo service.

