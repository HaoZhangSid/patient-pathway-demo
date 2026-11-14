"use strict";

/* Small, dependency-free editor for the maintained knowledge catalogue.
   Drafts are sent to the admin API; this page never writes patient records. */
(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const state = {
    rows: [], entry: null, original: null, id: null, revision: null, kind: "explanation",
    isNew: false, dirty: false, preview: false, blocks: [], sources: [], status: "draft",
    publishedRevision: null, publishedVersion: null, lastPreview: null, availableSources: [], concepts: [],
    autoSaveTimer: null, autoSaveInFlight: false, autoSaveFailed: false,
  };
  const refs = {
    list: $("#entry-list"), count: $("#entry-count"), listError: $("#list-error"),
    search: $("#entry-search"), audience: $("#audience-filter"), kind: $("#kind-filter"),
    form: $("#knowledge-form"), empty: $("#editor-empty"), title: $("#editor-title"),
    kicker: $("#editor-kicker"), meta: $("#editor-meta"), save: $("#save-entry"),
    saveState: $("#save-state"), previewToggle: $("#preview-toggle"), preview: $("#preview-panel"),
    blocks: $("#content-blocks"), blockType: $("#block-type"), sourceEvidence: $("#source-evidence"),
    advanced: $("#advanced-json"), advancedError: $("#advanced-error"), formError: $("#form-error"),
    previewAudience: $("#preview-audience"), previewKnowledge: $("#preview-knowledge"),
    previewMatch: $("#preview-match"), previewEvent: $("#preview-event-title"), toast: $("#toast"),
    sourceLibrary: $("#source-library-select"), sourceEditor: $("#source-record-editor"),
    matchResults: $("#matching-results"), publish: $("#publish-entry"), history: $("#history-entry"),
    retire: $("#retire-entry"), publicationBadge: $("#publication-badge"),
    publicationNote: $("#publication-note"), historyList: $("#history-list"),
    concepts: $("#concept-picker"),
    conceptSearch: $("#concept-search"),
  };
  let evidenceRows = [];

  function clone(value) { return value == null ? value : JSON.parse(JSON.stringify(value)); }
  function arr(value) { return Array.isArray(value) ? value : []; }
  function text(value) { return value == null ? "" : String(value); }
  function escape(value) { return text(value).replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c])); }
  function first(value, fallback = "") { return arr(value).find(Boolean) || fallback; }
  function labelAudience(audience) { return ({patient:"患者", caregiver:"家属和照护者", professional:"专业照护人员"}[audience] || audience); }
  function labelKind(kind) { return kind === "link" ? "外部资料链接" : "固定解释"; }
  function formatListDate(value) {
    if (!value) return "时间未记录";
    const date = new Date(value.includes("Z") || value.includes("+") ? value : `${value.replace(" ", "T")}Z`);
    if (Number.isNaN(date.getTime())) return "时间未记录";
    return `芬兰时间 ${new Intl.DateTimeFormat("zh-CN", {timeZone: "Europe/Helsinki", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23"}).format(date)}`;
  }
  function api(path, options = {}) {
    return fetch(path, {headers: {"Content-Type": "application/json", ...(options.headers || {})}, ...options})
      .then(async (response) => { const data = await response.json().catch(() => ({})); if (!response.ok) { const detail = data.detail; const message = typeof detail === "string" ? detail : detail?.message || data.message; throw new Error(message || `请求失败（${response.status}）`); } return data; });
  }
  function setError(element, message) { if (!element) return; element.textContent = message || ""; element.hidden = !message; }
  function notice(message, error = false) { refs.toast.textContent = message || ""; refs.toast.className = `toast${error ? " toast-error" : ""}`; refs.toast.hidden = !message; if (message) window.setTimeout(() => { refs.toast.hidden = true; }, 4200); }
  function clearAutoSaveTimer() {
    if (state.autoSaveTimer) window.clearTimeout(state.autoSaveTimer);
    state.autoSaveTimer = null;
  }
  function scheduleAutoSave() {
    clearAutoSaveTimer();
    if (!state.dirty || !state.entry || state.autoSaveInFlight) return;
    const title = text(refs.form.elements?.title?.value).trim();
    if (state.isNew && !title) return;
    state.autoSaveFailed = false;
    refs.saveState.textContent = "等待自动保存…";
    state.autoSaveTimer = window.setTimeout(async () => {
      state.autoSaveTimer = null;
      if (!state.dirty || state.autoSaveInFlight || state.autoSaveFailed) return;
      await saveEntry({automatic: true});
    }, 1000);
  }
  function setDirty(value, options = {}) {
    state.dirty = Boolean(value);
    if (state.dirty) state.lastPreview = null;
    refs.save.disabled = !state.entry || !state.dirty;
    refs.saveState.textContent = state.dirty ? "有未保存修改" : (state.isNew ? "尚未保存" : `草稿版本 ${state.revision ?? "—"}`);
    refs.saveState.classList.toggle("save-state-dirty", state.dirty);
    renderPublication();
    if (state.dirty && options.schedule !== false) scheduleAutoSave();
    if (!state.dirty) clearAutoSaveTimer();
  }
  function statusLabel(status) { return ({active:"已发布", "draft changes":"有未发布修改", draft:"未发布草稿", retired:"已停用", verified_source_link_only:"仅提供原始资料链接"}[status] || "状态待核对"); }
  function detailStatus(result, entry) {
    const raw = result.status || entry.status || entry.publicationState || "draft";
    if (raw === "retired") return "retired";
    const hasPublishedBase = result.base !== null && result.base !== undefined;
    if (!hasPublishedBase) return "draft";
    if (result.dirty === true || Number(result.revision || 0) > 0) return "draft changes";
    return ["active", "verified_source_link_only"].includes(raw) ? "active" : "draft";
  }
  function renderPublication() {
    if (!refs.publish) return;
    const published = state.status === "active" || state.status === "draft changes";
    refs.publicationBadge.textContent = state.isNew ? "新建草稿" : statusLabel(state.status);
    refs.publicationBadge.className = `publication-badge publication-${state.status === "active" ? "active" : state.status === "retired" ? "retired" : state.status === "draft changes" ? "changes" : "draft"}`;
    if (state.isNew) refs.publicationNote.textContent = "先保存草稿，再检查关联步骤。发布后患者才会看到这条固定知识。";
    else if (state.dirty) refs.publicationNote.textContent = published ? "当前修改尚未保存；患者仍看到上一次正式版本。" : "当前修改尚未保存，患者还看不到这条内容。";
    else if (state.status === "retired") refs.publicationNote.textContent = "此条目已停用，不会再显示给患者。你可以查看或恢复以前发布的版本。";
    else if (state.status === "draft changes") refs.publicationNote.textContent = "有未发布的修改。患者仍看到上一次正式版本。";
    else if (state.status === "active") refs.publicationNote.textContent = `患者当前看到已发布版本${state.publishedVersion ? ` ${state.publishedVersion}` : ""}。发布新修改前请先查看关联预览。`;
    else refs.publicationNote.textContent = "这条知识尚未发布。保存草稿并检查关联步骤后，才能发布给患者。";
    refs.publish.disabled = !state.entry || state.isNew;
    refs.history.disabled = !state.id || state.isNew;
    refs.retire.disabled = !state.id || state.isNew || !published || state.status !== "active";
  }
  function entryId(entry) { return entry?.explanationId || entry?.knowledgeId || entry?.id || ""; }
  function entryTitle(entry) { return entry?.title || entry?.displayTitle || "未命名知识"; }
  function entryBody(entry) { return entry?.body || entry?.summary || ""; }
  function entryAudiences(entry) { const audiences = entry?.audiences ?? entry?.audience; return Array.isArray(audiences) ? audiences : typeof audiences === "string" ? [audiences] : ["patient"]; }
  function inferKind(entry) { return entry?.explanationId || entry?.contentBlocks ? "explanation" : "link"; }

  function filteredRows() {
    const query = text(refs.search.value).trim().toLowerCase();
    return state.rows.filter((row) => {
      const haystack = [row.title, row.displayTitle, ...(row.topicTags || []), row.kind].join(" ").toLowerCase();
      return (!query || haystack.includes(query)) && (!refs.audience.value || arr(row.audiences).includes(refs.audience.value)) && (!refs.kind.value || row.kind === refs.kind.value);
    });
  }
  function renderList() {
    const rows = filteredRows(); refs.list.replaceChildren(); refs.list.setAttribute("aria-busy", "false");
    refs.count.textContent = `${rows.length} 条内容`;
    if (!rows.length) { refs.list.innerHTML = '<div class="empty-list"><strong>没有找到匹配内容</strong><span>换一个词，或清除筛选条件。</span></div>'; return; }
    rows.forEach((row) => {
      const button = document.createElement("button"); button.type = "button"; button.className = `entry-row${entryId(state.entry) === row.id ? " selected" : ""}`; button.dataset.entryId = row.id;
      button.innerHTML = `<span class="entry-row-kind">${escape(labelKind(row.kind))}</span><strong>${escape(row.title || "未命名知识")}</strong><span class="entry-row-meta">${escape(arr(row.audiences).map(labelAudience).join(" · ") || "未设置受众")} · 更新于 ${escape(formatListDate(row.updated_at))}</span><span class="entry-row-status${row.dirty ? " dirty" : ""}">${escape(statusLabel(row.status))}${row.dirty && row.status !== "draft changes" ? " · 有未发布修改" : ""}</span>`;
      button.addEventListener("click", () => loadEntry(row.id)); refs.list.append(button);
    });
  }
  async function loadRows() {
    refs.list.innerHTML = '<div class="list-loading"><span class="loading-line" aria-hidden="true"></span><span>正在读取知识库…</span></div>';
    try {
      const result = await api(`/api/knowledge/admin/entries?query=${encodeURIComponent(refs.search.value || "")}&audience=${encodeURIComponent(refs.audience.value || "")}&kind=${encodeURIComponent(refs.kind.value || "")}`);
      state.rows = arr(result.entries || result);
      renderList();
      if (!state.id && !state.isNew && state.rows.length) {
        const firstEntry = state.rows.find((row) => row.kind === "explanation") || state.rows[0];
        await loadEntry(firstEntry.id);
      }
    }
    catch (error) { state.rows = []; refs.count.textContent = "读取失败"; setError(refs.listError, `知识库没有读取成功：${error.message}`); refs.list.innerHTML = '<div class="empty-list"><strong>暂时无法读取知识库</strong><span>请检查后台服务，然后重试。</span></div>'; }
  }
  function focusEditorOnMobile() {
    if (!window.matchMedia("(max-width: 760px)").matches) return;
    document.body.classList.add("editor-focused");
    window.scrollTo({top: 0, behavior: "instant"});
  }
  async function loadGlobalSources() {
    try { const result = await api("/api/knowledge/admin/sources"); state.availableSources = arr(result.sources); renderSourceEditor(); renderSources(state.entry || {}); }
    catch { state.availableSources = []; }
  }
  async function loadConcepts() {
    if (!refs.concepts) return;
    try {
      const result = await api("/api/knowledge/admin/concepts");
      state.concepts = arr(result.concepts);
      renderConceptPicker();
    } catch {
      state.concepts = [];
      refs.concepts.hidden = true;
    }
  }
  function renderConceptPicker() {
    if (!refs.concepts) return;
    refs.concepts.hidden = !state.concepts.length;
    if (!state.concepts.length) return;
    const current = new Set(selected("conceptKeys"));
    const labels = {influenza:"流感", type1_diabetes:"1型糖尿病", diabetes:"糖尿病", diabetic_foot:"糖尿病足", foot_wound:"足部伤口", debridement:"清创术", mri:"磁共振检查（MRI）", imaging:"影像检查", laboratory_report:"化验报告", test_result:"检查结果", nose_sample:"鼻腔样本采集", nasopharyngeal_sample:"鼻咽样本", insulin:"胰岛素", medication_general:"一般药物说明", wound_care:"伤口护理", wound_dressing:"伤口敷料", wound_procedure:"伤口操作", offloading:"减轻伤口受压", protective_shoe:"防护鞋", caregiver:"家属照护", result_communication:"结果沟通", viral_infection:"病毒感染"};
    const query = text(refs.conceptSearch?.value).trim().toLowerCase();
    const concepts = state.concepts.filter((concept) => !query || `${concept.label} ${labels[concept.key] || ""} ${concept.key}`.toLowerCase().includes(query));
    refs.concepts.replaceChildren(...concepts.map((concept) => {
      const label = document.createElement("label"); label.className = "concept-choice";
      const input = document.createElement("input"); input.type = "checkbox"; input.value = concept.key; input.checked = current.has(concept.key);
      const copy = document.createElement("span"); copy.textContent = labels[concept.key] || concept.label;
      label.append(input, copy);
      return label;
    }));
    if (!concepts.length) refs.concepts.innerHTML = '<span class="concept-empty">没有找到这个概念。</span>';
  }
  function changeValueLabel(field, value) {
    if (!value || value === "（无）") return value || "（无）";
    let parsed;
    try { parsed = JSON.parse(value); } catch { return text(value); }
    if (field === "contentBlocks" && Array.isArray(parsed)) {
      const types = {text:"文字", image:"图片", video:"视频", audio:"音频", document:"资料链接"};
      return parsed.map((block) => types[block.type] || block.type || "内容").join("、") || "（无）";
    }
    if (field === "audiences" && Array.isArray(parsed)) return parsed.map(labelAudience).join("、") || "（无）";
    if (field === "sources" && Array.isArray(parsed)) return parsed.map((source) => source.title || source.sourceId).filter(Boolean).join("、") || "（无）";
    if (field === "conceptKeys" && Array.isArray(parsed)) return parsed.join("、") || "（无）";
    if (field === "topicTags" && Array.isArray(parsed)) return parsed.join("、") || "（无）";
    if (field === "matching" && parsed && typeof parsed === "object") {
      const types = {diagnosis:"疾病或诊断", test:"检查", procedure:"手术或操作", medication:"药物", care:"日常照护或康复", communication:"医护沟通"};
      const activities = arr(parsed.activityTypes).map((item) => types[item] || item);
      const parts = [];
      if (activities.length) parts.push(`步骤：${activities.join("、")}`);
      if (arr(parsed.statuses).length) parts.push(`状态：${parsed.statuses.join("、")}`);
      return parts.join("；") || "显示条件已调整";
    }
    return typeof parsed === "object" ? "相关内容已调整" : text(parsed);
  }
  function clearEditor() { state.entry = null; state.original = null; state.id = null; state.revision = null; state.kind = "explanation"; state.status = "draft"; state.publishedRevision = null; state.publishedVersion = null; state.lastPreview = null; state.isNew = false; state.blocks = []; state.sources = []; refs.form.hidden = true; refs.empty.hidden = false; refs.title.textContent = "选择一条知识开始"; refs.kicker.textContent = "固定说明"; refs.meta.textContent = "每条内容都保留来源和版本信息。"; setDirty(false); refs.preview.hidden = true; refs.previewToggle.setAttribute("aria-pressed", "false"); refs.historyList.hidden = true; renderList(); }
  function canLeaveEditor() {
    if (!state.dirty) return true;
    return window.confirm("这条知识有尚未保存的修改。离开后这些修改会丢失，仍要继续吗？");
  }
  async function loadEntry(id, force = false) {
    if (!force && id === state.id) { focusEditorOnMobile(); return; }
    if (!force && !canLeaveEditor()) return;
    setError(refs.formError, ""); refs.empty.hidden = true; refs.form.hidden = false; refs.title.textContent = "正在读取…"; refs.save.disabled = true;
    try {
      const result = await api(`/api/knowledge/admin/entries/${encodeURIComponent(id)}`); const entry = clone(result.entry || result); state.entry = entry; state.original = clone(entry); state.id = id; state.revision = result.revision ?? result.base_revision ?? 0; state.kind = result.kind || inferKind(entry); state.status = detailStatus(result, entry); state.publishedRevision = result.published_revision ?? null; state.publishedVersion = result.published_version || null; state.isNew = false; state.sources = clone(arr(result.sources || result.base?.sources || entry.sources || entry._sources)); state.lastPreview = null; refs.historyList.hidden = true; hydrateForm(entry); setDirty(false); renderList(); await loadGlobalSources(); focusEditorOnMobile();
    } catch (error) { setError(refs.formError, `这条知识没有读取成功：${error.message}`); refs.form.hidden = true; refs.empty.hidden = false; }
  }
  function newEntry(kind = "explanation") {
    if (!canLeaveEditor()) return;
    if (typeof kind !== "string") kind = "explanation";
    const isLink = kind === "link";
    const entry = isLink
      ? {knowledgeId: "", version: "0.1.0", displayTitle: "", body: "", sourceId: "", topicTags: [], patientSpecificAdvice: false, contentMode: "original_publisher_link", status: "draft", audiences: ["patient"], conceptKeys: [], supportedEventTypes: [], matching: {priority: 50, placement: "activity", activityTypes: [], statuses: []}}
      : {explanationId: "", version: "0.1.0", title: "", body: "", sourceIds: [], topicTags: [], evidence: [], contentMode: "fixed_editorial_explanation", patientSpecificAdvice: false, status: "draft", audiences: ["patient"], conceptKeys: [], supportedEventTypes: [], contentBlocks: [], matching: {priority: 50, placement: "activity", activityTypes: [], statuses: []}};
    state.entry = entry; state.original = null; state.id = null; state.revision = null; state.kind = kind; state.status = "draft"; state.publishedRevision = null; state.publishedVersion = null; state.lastPreview = null; state.isNew = true; state.sources = []; hydrateForm(entry); refs.empty.hidden = true; refs.form.hidden = false; refs.title.textContent = isLink ? "新建资料链接" : "新建知识"; refs.kicker.textContent = isLink ? "外部资料" : "新建固定说明"; refs.meta.textContent = "先完成内容和来源，再保存为草稿。保存前不会显示给患者。"; setDirty(true); renderList(); loadGlobalSources(); focusEditorOnMobile();
  }
  function setField(name, value) {
    const field = refs.form.elements[name]; if (!field) return;
    if (field instanceof RadioNodeList) { const values = arr(value); [...field].forEach((input) => { input.checked = values.includes(input.value); }); return; }
    if (field instanceof HTMLSelectElement && field.multiple) { [...field.options].forEach((option) => { option.selected = arr(value).includes(option.value); }); return; }
    if (field.type === "checkbox") field.checked = Boolean(value); else field.value = value ?? "";
  }
  function selected(name) { const field = refs.form.elements[name]; if (field instanceof RadioNodeList) return [...field].filter((input) => input.checked).map((input) => input.value); return field?.multiple ? [...field.selectedOptions].map((option) => option.value) : text(field?.value).split(",").map((item) => item.trim()).filter(Boolean); }
  function hydrateForm(entry) {
    refs.title.textContent = entryTitle(entry); refs.kicker.textContent = labelKind(state.kind); refs.meta.textContent = `${state.id || "新条目"} · ${state.isNew ? "尚未保存" : `草稿版本 ${state.revision ?? "—"}${state.publishedVersion ? ` · 已发布 ${state.publishedVersion}` : ""}`}`; renderPublication();
    $("#blocks-heading").closest(".form-section").hidden = state.kind === "link";
    $("#add-evidence").hidden = state.kind === "link";
    setField("title", entryTitle(entry)); setField("language", text(entry.language || entry.displayLanguage || "en").split("-")[0]); setField("body", entryBody(entry)); setField("topicTags", arr(entry.topicTags).join(", ")); setField("conceptKeys", arr(entry.conceptKeys).join(", ")); setField("audience", entryAudiences(entry)); renderConceptPicker();
    const matching = entry.matching || {}; setField("activityTypes", matching.activityTypes || []); setField("supportedEventTypes", entry.supportedEventTypes || []); setField("statuses", matching.statuses || []); setField("placement", matching.placement || "activity"); setField("priority", matching.priority ?? 50);
    refs.advanced.value = JSON.stringify(matching, null, 2); state.blocks = clone(arr(entry.contentBlocks)); evidenceRows = clone(arr(entry.evidence)); renderBlocks(); renderSources(entry); renderSourceEditor(); renderPreview();
  }
  function blockValue(block) { return block.type === "text" ? block.text || "" : block.url || block.path || ""; }
  function renderBlocks() {
    refs.blocks.replaceChildren();
    if (!state.blocks.length) { refs.blocks.innerHTML = '<p class="empty-blocks">还没有内容块。建议先添加一段文字，讲清这条知识是什么。</p>'; return; }
    state.blocks.forEach((block, index) => {
      const item = document.createElement("article"); item.className = "content-block"; item.dataset.index = index;
      const type = text(block.type || "text"); const isText = type === "text";
      const known = new Set(["blockId", "type", "displayOrder", "audiences", "text", "url", "path", "title", "altText", "summary", "transcript", "caption", "embedUrl", "sourceIds"]);
      const unknown = Object.fromEntries(Object.entries(block).filter(([key]) => !known.has(key)));
      item.innerHTML = `<div class="block-top"><span class="block-type">${escape({text:"文字",image:"图片",video:"视频",audio:"音频",document:"资料链接"}[type] || type)}</span><div class="block-actions"><button type="button" data-action="up" ${index === 0 ? "disabled" : ""} aria-label="上移内容块">上移</button><button type="button" data-action="down" ${index === state.blocks.length - 1 ? "disabled" : ""} aria-label="下移内容块">下移</button><button type="button" data-action="remove" aria-label="删除内容块">删除</button></div></div><label class="field"><span>${isText ? "正文" : "资料网址"}</span>${isText ? `<textarea data-field="text" rows="3" placeholder="用普通话说明这是什么">${escape(block.text || "")}</textarea>` : `<input data-field="url" type="url" value="${escape(block.url || block.path || "")}" placeholder="https://… 或上传后自动填写">`}</label>${!isText ? `<label class="field"><span>标题</span><input data-field="title" type="text" value="${escape(block.title || "")}" placeholder="患者打开前看到的名称"></label><label class="field"><span>替代说明或文字摘要</span><textarea data-field="altText" rows="2" placeholder="视频或图片无法打开时，患者仍能理解什么？">${escape(block.altText || block.summary || block.transcript || "")}</textarea></label>` : ""}<label class="field"><span>给谁看</span><div class="inline-checks">${["patient","caregiver","professional"].map((audience) => `<label><input data-audience="${audience}" type="checkbox" ${arr(block.audiences || entryAudiences(state.entry)).includes(audience) ? "checked" : ""}><span>${labelAudience(audience)}</span></label>`).join("")}</div></label>${Object.keys(unknown).length ? `<details class="block-advanced"><summary>保留的其他字段</summary><p>这些字段当前没有单独的表单控件，保存时会原样保留。</p><textarea data-unknown-json rows="5" spellcheck="false">${escape(JSON.stringify(unknown, null, 2))}</textarea></details>` : ""}`;
      if (type === "image") {
        const upload = document.createElement("label"); upload.className = "field media-upload";
        const caption = document.createElement("span"); caption.textContent = "或从电脑/手机上传图片";
        const input = document.createElement("input"); input.type = "file"; input.accept = "image/jpeg,image/png,image/gif,image/webp"; input.setAttribute("aria-label", caption.textContent);
        const help = document.createElement("small"); help.textContent = "上传后会替换上方网址。图片还需要填写替代说明。";
        upload.append(caption, input, help); item.append(upload);
        input.addEventListener("change", () => { const file = input.files?.[0]; if (file) uploadMedia(file, type, index, input); });
      }
      item.querySelectorAll("[data-field]").forEach((field) => field.addEventListener("input", () => { const key = field.dataset.field; state.blocks[index][key] = field.value; setDirty(true); renderPreview(); }));
      item.querySelectorAll("[data-audience]").forEach((field) => field.addEventListener("change", () => { state.blocks[index].audiences = item.querySelectorAll("[data-audience]:checked").length ? [...item.querySelectorAll("[data-audience]:checked")].map((input) => input.dataset.audience) : ["patient"]; setDirty(true); renderPreview(); }));
      item.querySelectorAll("[data-action]").forEach((button) => button.addEventListener("click", () => { const action = button.dataset.action; if (action === "remove") state.blocks.splice(index, 1); if (action === "up" && index > 0) [state.blocks[index - 1], state.blocks[index]] = [state.blocks[index], state.blocks[index - 1]]; if (action === "down" && index < state.blocks.length - 1) [state.blocks[index + 1], state.blocks[index]] = [state.blocks[index], state.blocks[index + 1]]; setDirty(true); renderBlocks(); renderPreview(); }));
      item.querySelectorAll("[data-unknown-json]").forEach((field) => field.addEventListener("input", () => { try { const parsed = JSON.parse(field.value); Object.keys(unknown).forEach((key) => delete state.blocks[index][key]); Object.assign(state.blocks[index], parsed); setError(refs.formError, ""); setDirty(true); } catch { setError(refs.formError, "内容块中的其他字段不是有效JSON，修正后才能保存。"); } }));
      refs.blocks.append(item);
    });
  }
  async function uploadMedia(file, type, index, input) {
    const data = new FormData(); data.append("file", file);
    input.disabled = true; setError(refs.formError, "");
    try {
      const response = await fetch("/api/knowledge/admin/media", {method:"POST", body:data});
      const result = await response.json().catch(() => ({}));
      if (!response.ok) { const detail = result.detail; throw new Error(typeof detail === "string" ? detail : detail?.message || `上传失败（${response.status}）`); }
      if (!result.url || !(result.url.startsWith("/knowledge-media/") || /^https:\/\//i.test(result.url))) throw new Error("服务器没有返回可用的资料地址。");
      if (type === "image" && result.media_type && !result.media_type.startsWith("image/")) throw new Error("上传结果不是图片。");
      state.blocks[index].url = result.url;
      if (!state.blocks[index].title && result.title) state.blocks[index].title = result.title;
      setDirty(true); renderBlocks(); renderPreview(); notice("资料已上传到本地知识库。保存草稿后才会纳入这条知识。");
    } catch (error) { input.disabled = false; setError(refs.formError, `文件没有上传：${error.message}`); }
  }
  function renderSources(entry) {
    refs.sourceEvidence.replaceChildren();
    const sources = state.sources.length ? state.sources : arr(entry.sources || entry._sources); const ids = state.kind === "link" ? (entry.sourceId ? [entry.sourceId] : []) : (arr(entry.sourceIds).length ? arr(entry.sourceIds) : (entry.sourceId ? [entry.sourceId] : []));
    const sourceLine = ids.length ? ids.map((id) => { const source = sources.find((item) => (item.sourceId || item.id) === id); return `<span class="source-chip">${escape(source?.title || id)}</span>`; }).join("") : '<span class="muted">尚未关联来源</span>';
    refs.sourceEvidence.innerHTML = `<div class="source-selected"><span class="field-caption">当前关联的来源</span><div class="chips">${sourceLine}</div></div>${state.kind === "link" ? "" : '<p class="helper-note">每段原文摘录都单独对应来源编号和解释依据；不要把不同来源混成一段。</p>'}`;
    if (state.kind === "link") return;
    if (!evidenceRows.length) refs.sourceEvidence.insertAdjacentHTML("beforeend", '<p class="empty-blocks">尚未添加原文依据。</p>');
    evidenceRows.forEach((row, index) => {
      const item = document.createElement("article"); item.className = "evidence-row";
      const options = ids.map((id) => { const source = sources.find((value) => (value.sourceId || value.id) === id); return `<option value="${escape(id)}" ${row.sourceId === id ? "selected" : ""}>${escape(source?.title || id)}</option>`; }).join("");
      item.innerHTML = `<div class="evidence-row-heading"><strong>依据 ${index + 1}</strong><button type="button" data-remove-evidence="${index}">删除</button></div><label class="field"><span>原文摘录</span><textarea data-evidence="quote" rows="2">${escape(row.quote || "")}</textarea></label><label class="field"><span>这段原文支持说明中的什么</span><textarea data-evidence="claimSupport" rows="2">${escape(row.claimSupport || "")}</textarea></label><label class="field"><span>对应来源</span><select data-evidence="sourceId"><option value="">请选择来源…</option>${options}</select></label>`;
      item.querySelectorAll("[data-evidence]").forEach((field) => field.addEventListener(field.tagName === "SELECT" ? "change" : "input", () => { evidenceRows[index][field.dataset.evidence] = field.value; setDirty(true); }));
      item.querySelector("[data-remove-evidence]").addEventListener("click", () => { evidenceRows.splice(index, 1); renderSources(state.entry); setDirty(true); }); refs.sourceEvidence.append(item);
    });
  }
  function renderSourceEditor() {
    refs.sourceEditor.replaceChildren(); refs.sourceLibrary.replaceChildren(new Option("选择知识库中已有来源…", ""));
    const referenced = new Set(state.kind === "link" ? (state.entry?.sourceId ? [state.entry.sourceId] : []) : (arr(state.entry?.sourceIds).length ? arr(state.entry.sourceIds) : (state.entry?.sourceId ? [state.entry.sourceId] : [])));
    const library = [...state.sources, ...state.availableSources.filter((candidate) => !state.sources.some((source) => (source.sourceId || source.id) === (candidate.sourceId || candidate.id)))];
    library.forEach((source) => {
      const id = source.sourceId || source.id; if (!id) return;
      refs.sourceLibrary.append(new Option(`${source.title || id}${referenced.has(id) ? " · 已关联" : ""}`, id));
      if (!referenced.has(id)) return;
      const card = document.createElement("article"); card.className = "source-edit-card"; card.dataset.sourceId = id;
      card.innerHTML = `<div class="source-card-heading"><strong>${escape(source.title || id)}</strong><button type="button" data-unlink="${escape(id)}">移除关联</button></div>
        <label class="field"><span>来源编号</span><input data-source="sourceId" value="${escape(id)}" readonly></label>
        <label class="field"><span>资料标题</span><input data-source="title" value="${escape(source.title || "")}" maxlength="240"></label>
        <label class="field"><span>发布方</span><input data-source="publisherDisplay" value="${escape(source.publisherDisplay || "")}" maxlength="180"></label>
        <label class="field"><span>原始资料网址</span><input data-source="url" type="url" value="${escape(source.url || "")}" placeholder="https://…"></label>
        <label class="field"><span>原文语言</span><input data-source="sourceLanguage" value="${escape(source.sourceLanguage || "")}" placeholder="例如 fi-FI"></label>
        <label class="field"><span>地区</span><input data-source="jurisdiction" value="${escape(source.jurisdiction || "")}" placeholder="例如 FI"></label>
        <label class="field"><span>资料取得日期</span><input data-source="retrievedAt" type="date" value="${escape(source.retrievedAt || "")}"></label>
        <label class="field field-wide"><span>支持说明的原文摘录</span><textarea data-source="evidenceExcerpts" rows="3">${escape(arr(source.evidenceExcerpts).join("\n"))}</textarea></label>
        <p class="source-technical">来源编号会保留。系统记录的链接状态、内容指纹和核查日期属于技术证据，不在此处伪造。</p>`;
      const publishedSource = state.availableSources.some((candidate) => (candidate.sourceId || candidate.id) === id);
      if (publishedSource) {
        card.classList.add("source-readonly");
        card.querySelectorAll("[data-source]:not([readonly])").forEach((field) => { field.readOnly = true; });
        card.querySelector(".source-technical").textContent = "这是资料库中的已发布来源，当前条目只引用它。若来源资料需要修改，请新增一条来源，避免改变其他知识条目正在使用的内容。";
      }
      card.querySelectorAll("[data-source]:not([readonly])").forEach((field) => field.addEventListener("input", () => { const key = field.dataset.source; source[key] = key === "evidenceExcerpts" ? field.value.split(/\n+/).map((line) => line.trim()).filter(Boolean) : field.value; setDirty(true); renderSources(state.entry); }));
      card.querySelector("[data-unlink]").addEventListener("click", () => { if (state.kind === "link") { if (state.entry.sourceId === id) state.entry.sourceId = ""; } else state.entry.sourceIds = arr(state.entry.sourceIds).filter((sourceId) => sourceId !== id); evidenceRows = evidenceRows.filter((item) => item.sourceId !== id); renderSourceEditor(); renderSources(state.entry); setDirty(true); });
      refs.sourceEditor.append(card);
    });
    if (!refs.sourceEditor.childElementCount) refs.sourceEditor.innerHTML = '<p class="muted">还没有关联来源。你可以从上方选择，或新增来源资料。</p>';
  }
  function addSource() {
    const id = `source-${crypto.randomUUID().replaceAll("-", "").slice(0, 12)}`;
    const source = {sourceId: id, title: "", publisherDisplay: "", url: "", sourceLanguage: "", jurisdiction: "", retrievedAt: "", evidenceExcerpts: []};
    state.sources.push(source); if (state.kind === "link") state.entry.sourceId = id; else state.entry.sourceIds = [...new Set([...arr(state.entry.sourceIds), id])]; renderSourceEditor(); renderSources(state.entry); setDirty(true); const field = refs.sourceEditor.querySelector(`[data-source-id="${id}"] [data-source="title"]`); field?.focus();
  }
  function linkSource() {
    const id = refs.sourceLibrary.value; if (!id) return; const source = state.availableSources.find((candidate) => (candidate.sourceId || candidate.id) === id); if (source && !state.sources.some((candidate) => (candidate.sourceId || candidate.id) === id)) state.sources.push(clone(source)); if (state.kind === "link") state.entry.sourceId = id; else state.entry.sourceIds = [...new Set([...arr(state.entry.sourceIds), id])]; renderSourceEditor(); renderSources(state.entry); setDirty(true);
  }
  function addEvidence() { evidenceRows.push({sourceId: first(arr(state.entry?.sourceIds)), quote: "", claimSupport: ""}); renderSources(state.entry); setDirty(true); }
  function formEntry() {
    let matching; try { matching = JSON.parse(refs.advanced.value || "{}"); if (!matching || typeof matching !== "object" || Array.isArray(matching)) throw new Error(); } catch { setError(refs.advancedError, "这里的内容不是有效 JSON，请检查后再保存。"); return null; }
    setError(refs.advancedError, ""); const entry = clone(state.entry || {}); const title = text(refs.form.elements.title.value).trim();
    if (state.kind === "link") { entry.displayTitle = title; delete entry.title; }
    else entry.title = title;
    entry.body = refs.form.elements.body.value; entry.language = refs.form.elements.language.value; entry.displayLanguage = entry.language; entry.topicTags = selected("topicTags"); entry.audiences = [...refs.form.querySelectorAll("input[name=audience]:checked")].map((input) => input.value); entry.conceptKeys = [...new Set([...selected("conceptKeys"), ...[...(refs.concepts?.querySelectorAll("input:checked") || [])].map((input) => input.value)])]; entry.supportedEventTypes = selected("supportedEventTypes"); if (state.kind === "explanation") entry.contentBlocks = clone(state.blocks); entry.matching = {...matching, activityTypes: selected("activityTypes"), statuses: selected("statuses"), placement: refs.form.elements.placement.value, priority: Number(refs.form.elements.priority.value || matching.priority || 50)};
    if (state.kind === "explanation") entry.evidence = clone(evidenceRows).filter((item) => item.quote || item.claimSupport || item.sourceId);
    if (state.kind === "explanation" && !arr(entry.sourceIds).length && entry.sourceId) entry.sourceIds = [entry.sourceId];
    return entry;
  }
  function renderPreview() {
    const entry = formEntryPreview(); if (!entry) return;
    const audience = refs.previewAudience.value;
    refs.previewEvent.textContent = entryTitle(entry) || "相关步骤";
    refs.previewKnowledge.replaceChildren();
    const visibleBlocks = arr(entry.contentBlocks).filter((block) =>
      arr(block.audiences || entry.audiences || ["patient"]).includes(audience));
    const visibleEntry = {...entry, audiences: [audience], contentBlocks: visibleBlocks};
    if (!visibleBlocks.length && !entryBody(entry)) {
      refs.previewKnowledge.innerHTML = '<p class="preview-muted">选择或填写内容后，这里会显示他们能看到的知识卡。</p>';
    } else if (window.PatientUI?.renderKnowledgePreview) {
      refs.previewKnowledge.append(window.PatientUI.renderKnowledgePreview(visibleEntry, audience, {sources: state.sources}));
    } else {
      refs.previewKnowledge.textContent = "患者端知识卡组件暂时不可用。";
    }
    refs.previewMatch.textContent = entry.conceptKeys?.length
      ? `当前关联概念：${entry.conceptKeys.join("、")}`
      : "尚未设置具体关联概念。可单独运行“查看会匹配哪些步骤”。";
  }
  function formEntryPreview() { try { return formEntry() || state.entry || {}; } catch { return state.entry || {}; } }
  async function saveEntry({automatic = false} = {}) {
    clearAutoSaveTimer();
    state.autoSaveFailed = false;
    const entry = formEntry();
    if (!entry) { if (automatic) refs.saveState.textContent = "有内容需要修正，修正后再自动保存"; return false; }
    if (!entryTitle(entry).trim() || entryTitle(entry) === "未命名知识") {
      if (automatic) { refs.saveState.textContent = "填写标题后自动保存"; return false; }
      setError(refs.formError, "请先填写标题。"); refs.form.elements.title.focus(); return false;
    }
    const requestSignature = JSON.stringify({entry, sources: state.sources});
    setError(refs.formError, ""); refs.save.disabled = true; refs.saveState.textContent = automatic ? "正在自动保存…" : "正在保存…"; state.autoSaveInFlight = true;
    try {
      const payload = state.isNew ? {entry, sources: state.sources, kind: state.kind} : {base_revision: state.revision, entry, sources: state.sources};
      const result = await api(state.isNew ? "/api/knowledge/admin/entries" : `/api/knowledge/admin/entries/${encodeURIComponent(state.id)}`, {method: state.isNew ? "POST" : "PUT", body: JSON.stringify(payload)});
      const savedEntry = clone(result.entry || entry);
      const savedSources = clone(arr(result.sources || state.sources));
      const savedId = entryId(savedEntry) || result.id;
      const savedRevision = result.revision ?? result.base_revision ?? state.revision;
      let currentSignature = "";
      try { currentSignature = JSON.stringify({entry: formEntry(), sources: state.sources}); } catch { currentSignature = ""; }
      state.entry = savedEntry; state.original = clone(savedEntry); state.id = savedId; state.revision = savedRevision; state.status = detailStatus(result, savedEntry); state.publishedRevision = result.published_revision ?? state.publishedRevision; state.publishedVersion = result.published_version || state.publishedVersion; state.isNew = false; state.lastPreview = null;
      if (currentSignature === requestSignature) {
        state.sources = savedSources; evidenceRows = clone(arr(savedEntry.evidence)); hydrateForm(savedEntry); setDirty(false); refs.meta.textContent = `${state.id} · 草稿版本 ${state.revision ?? "—"}${state.publishedVersion ? ` · 已发布 ${state.publishedVersion}` : ""}`;
        refs.saveState.textContent = automatic ? `已自动保存 · 草稿版本 ${state.revision ?? "—"}` : `草稿版本 ${state.revision ?? "—"}`;
      } else {
        // Keep edits made while the request was in flight in the form; only the saved revision advances.
        setDirty(true, {schedule: false});
        refs.saveState.textContent = "已保存一部分，仍有新修改";
      }
      if (!automatic) notice("草稿已保存。患者页面仍使用上一次正式版本。");
      await loadRows(); return true;
    }
    catch (error) { setDirty(true, {schedule: false}); state.autoSaveFailed = automatic; clearAutoSaveTimer(); refs.saveState.textContent = automatic ? "自动保存失败" : "保存失败"; setError(refs.formError, `${automatic ? "自动保存失败，请点击“保存草稿”重试" : "草稿没有保存"}：${error.message}`); return false; }
    finally { state.autoSaveInFlight = false; if (state.dirty && !state.autoSaveFailed) scheduleAutoSave(); }
  }
  async function previewMatches() {
    const entry = formEntry(); if (!entry) return null;
    refs.previewMatch.textContent = "正在查看关联步骤…";
    refs.matchResults.textContent = "正在查看已发布的路径步骤…";
    try {
      const result = await api("/api/knowledge/admin/preview", {method: "POST", body: JSON.stringify({entry, sources: state.sources, kind: state.kind})});
      const matches = arr(result.matches || result.steps);
      const messages = (values) => arr(values).map((item) => typeof item === "string" ? item : item.message || item.code || "请检查这项内容");
      const issues = messages(result.issues); const warnings = messages(result.warnings);
      state.lastPreview = {revision: state.revision, signature: JSON.stringify({entry, sources: state.sources}), issueCount: issues.length, matchCount: matches.length};
      const issueHtml = issues.length ? `<div class="preview-issues"><strong>发布前需要修正</strong>${issues.map((item) => `<span>${escape(item)}</span>`).join("")}</div>` : '<div class="preview-clear"><strong>内容检查通过</strong><span>没有发现阻止发布的问题。</span></div>';
      const lineHtml = (items, limit = 8) => items.slice(0, limit).map((match) => `<span class="match-line">${escape(match.patient_name || match.patientId || match.patient_id || "患者路径")} · ${escape(match.track || "")} · ${escape(match.step || match.activity_title || match.title || "相关步骤")}<small>${escape(match.clinical_time || "")} ${escape(match.reason || "")}</small></span>`).join("");
      const matchHtml = matches.length
        ? `<strong>这条知识会出现在 ${matches.length} 个已发布路径步骤旁</strong>${lineHtml(matches)}`
        : '<span class="no-match">目前没有匹配到已发布患者路径。发布后不会立即显示给现有患者。</span>';
      const changes = arr(result.changes);
      const changeLabels = {title:"标题", displayTitle:"标题", body:"简短说明", contentBlocks:"文字或媒体", audiences:"阅读对象", conceptKeys:"关联概念", matching:"显示条件", supportedEventTypes:"适用事项", topicTags:"主题标签", sources:"资料来源"};
      const affectedSteps = (items, label) => items.length ? `<details><summary>查看${label}的步骤（${items.length} 个）</summary>${lineHtml(items, items.length)}</details>` : `<span>没有${label}的步骤。</span>`;
      const addedMatches = arr(result.added_matches); const removedMatches = arr(result.removed_matches);
      const diffHtml = `<div class="preview-diff"><strong>与当前正式版本相比</strong><span>新增显示：${addedMatches.length} 个步骤</span>${affectedSteps(addedMatches, "新增显示") }<span>移除显示：${removedMatches.length} 个步骤</span>${affectedSteps(removedMatches, "移除显示") }${changes.length ? `<details><summary>查看 ${changes.length} 项内容变化</summary>${changes.slice(0, 12).map((change) => `<span class="match-line"><b>${escape(changeLabels[change.field] || change.field || "内容")}</b><small>原来：${escape(changeValueLabel(change.field, change.before))}<br>现在：${escape(changeValueLabel(change.field, change.after))}</small></span>`).join("")}</details>` : "<span>没有检测到内容或显示条件变化。</span>"}</div>`;
      const nonMatches = arr(result.non_matches);
      const nonMatchHtml = nonMatches.length ? `<details class="preview-nonmatches"><summary>查看不会出现的步骤（${nonMatches.length} 个）</summary>${lineHtml(nonMatches)}</details>` : "";
      refs.matchResults.innerHTML = `${issueHtml}${diffHtml}${matchHtml}${nonMatchHtml}${warnings.length ? `<div class="preview-warnings"><strong>提醒</strong>${warnings.map((item) => `<span>${escape(item)}</span>`).join("")}</div>` : ""}`;
      refs.previewMatch.textContent = issues.length ? `发现 ${issues.length} 个发布前问题，需要先修正。` : matches.length ? `已检查：会关联到 ${matches.length} 个已发布步骤。` : "已完成检查，但目前没有已发布步骤符合条件。";
      return result;
    } catch (error) {
      state.lastPreview = null;
      refs.matchResults.textContent = `关联预览暂不可用：${error.message}`;
      refs.previewMatch.textContent = "关联预览暂不可用；上面的知识卡只是内容样式预览，不代表它已匹配到患者步骤。";
      return null;
    }
  }
  async function publishEntry() {
    if (!state.entry || state.isNew) return;
    if (state.dirty && !(await saveEntry())) return;
    if (state.dirty || !state.id) return;
    const result = await previewMatches();
    if (!result) { notice("关联预览没有完成，暂时不能发布。", true); return; }
    if (arr(result.issues).length) { notice("检查发现需要修正的问题，请先处理后再发布。", true); document.querySelector(".matching-preview-box")?.scrollIntoView({behavior:"smooth", block:"center"}); return; }
    const entry = formEntry();
    const signature = JSON.stringify({entry, sources: state.sources});
    if (!state.lastPreview || state.lastPreview.revision !== state.revision || state.lastPreview.signature !== signature) { notice("草稿在预览后发生了变化，请重新查看关联步骤。", true); return; }
    const impact = `发布后会出现在 ${arr(result.matches).length} 个步骤旁，并从 ${arr(result.removed_matches).length} 个原步骤移除。`;
    const fields = arr(result.changes).map((change) => ({title:"title",displayTitle:"title",body:"简短说明",contentBlocks:"文字或媒体",audiences:"阅读对象",conceptKeys:"关联概念",matching:"显示条件",supportedEventTypes:"适用事项",topicTags:"主题标签",sources:"资料来源"}[change.field] || change.field));
    const summary = fields.length ? `\n本次修改：${[...new Set(fields)].join("、")}。` : "\n内容与当前正式版本相同。";
    if (!window.confirm(`${impact}${summary}\n确认将当前草稿发布给患者吗？`)) return;
    refs.publish.disabled = true; refs.publish.textContent = "正在发布…";
    try {
      const published = await api(`/api/knowledge/admin/entries/${encodeURIComponent(state.id)}/publish`, {method:"POST", body:JSON.stringify({base_revision:state.revision, base_published_revision:state.publishedRevision})});
      state.publishedRevision = published.published_revision ?? published.snapshot_id ?? state.publishedRevision;
      state.publishedVersion = published.published_version || published.entry?.version || state.publishedVersion;
      state.status = "active"; state.lastPreview = null;
      await loadEntry(state.id, true); await loadRows();
      notice("已发布。患者端使用的固定知识已更新。");
    } catch (error) {
      setError(refs.formError, `发布没有完成：${error.message}`); notice("发布没有完成，草稿仍保留。", true);
    } finally { refs.publish.textContent = "发布给患者"; renderPublication(); }
  }
  async function loadHistory() {
    if (!state.id) return;
    refs.historyList.hidden = false; refs.historyList.innerHTML = '<p class="muted">正在读取发布历史…</p>';
    try {
      const result = await api(`/api/knowledge/admin/entries/${encodeURIComponent(state.id)}/history`);
      const rows = arr(result.history); refs.historyList.replaceChildren();
      if (!rows.length) { refs.historyList.innerHTML = '<p class="muted">还没有正式发布版本。</p>'; return; }
      const heading = document.createElement("h4"); heading.textContent = "已发布版本"; refs.historyList.append(heading);
      rows.forEach((row) => {
        const item = document.createElement("article"); item.className = "history-row";
        const copy = document.createElement("div"); copy.className = "history-copy";
        const title = document.createElement("strong"); title.textContent = row.version ? `版本 ${row.version}` : `发布记录 ${row.published_revision ?? row.snapshot_id}`;
        const meta = document.createElement("span");
        const date = row.published_at ? `${new Intl.DateTimeFormat("zh-CN", {timeZone:"Europe/Helsinki", year:"numeric", month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", hourCycle:"h23"}).format(new Date(row.published_at))}（芬兰时间）` : "时间未记录";
        meta.textContent = [date, row.status === "retired" ? "已停用" : "曾发布", row.note].filter(Boolean).join(" · ");
        copy.append(title, meta); item.append(copy);
        if (row.is_current) {
          const current = document.createElement("span"); current.className = "history-current"; current.textContent = "当前版本"; item.append(current);
        } else {
          const restore = document.createElement("button"); restore.type = "button"; restore.className = "button button-secondary"; restore.textContent = "恢复此版本"; restore.addEventListener("click", () => restoreVersion(row)); item.append(restore);
        }
        refs.historyList.append(item);
      });
    } catch (error) { refs.historyList.innerHTML = `<p class="inline-error">发布历史读取失败：${escape(error.message)}</p>`; }
  }
  async function restoreVersion(row) {
    if (state.dirty || state.status === "draft changes") { notice("这条知识还有未发布的修改。请先处理这些修改，再恢复旧版本。", true); return; }
    if (!window.confirm(`恢复发布版本 ${row.version || row.published_revision}？\n系统会以新版本重新发布，不会删除已有历史。`)) return;
    try {
      await api(`/api/knowledge/admin/entries/${encodeURIComponent(state.id)}/restore`, {method:"POST", body:JSON.stringify({snapshot_id:row.snapshot_id, base_published_revision:state.publishedRevision})});
      await loadEntry(state.id, true); await loadHistory(); await loadRows();
      notice("已恢复为新的正式版本。患者端现在使用恢复后的内容。");
    } catch (error) { notice(`没有恢复成功：${error.message}`, true); }
  }
  async function retireEntry() {
    if (!state.id || state.dirty || state.status !== "active") { notice("请先发布或处理未发布的修改，再停用。", true); return; }
    if (!window.confirm("停用这条知识？\n停用后，它不会再显示在患者路径中；已有版本仍会保留。")) return;
    refs.retire.disabled = true;
    try {
      await api(`/api/knowledge/admin/entries/${encodeURIComponent(state.id)}/retire`, {method:"POST", body:JSON.stringify({base_revision:state.revision, base_published_revision:state.publishedRevision})});
      await loadEntry(state.id, true); await loadHistory(); await loadRows();
      notice("已停用。患者路径不再显示这条知识，历史版本仍保留。");
    } catch (error) { notice(`停用没有完成：${error.message}`, true); }
    finally { renderPublication(); }
  }
  function togglePreview(show = !state.preview) { state.preview = Boolean(show); refs.preview.hidden = !state.preview; refs.previewToggle.setAttribute("aria-pressed", String(state.preview)); refs.previewToggle.textContent = state.preview ? "收起患者预览" : "查看患者预览"; document.body.classList.toggle("preview-open", state.preview); if (state.preview) renderPreview(); }
  function addBlock() { const type = refs.blockType.value; const block = {blockId: `${state.id || "draft"}-${Date.now()}`, type, displayOrder: state.blocks.length + 1, audiences: arr(state.entry?.audiences).length ? clone(state.entry.audiences) : ["patient"]}; if (type === "text") block.text = ""; else block.url = ""; state.blocks.push(block); setDirty(true); renderBlocks(); renderPreview(); }
  refs.advanced.addEventListener("input", () => { try { const value = JSON.parse(refs.advanced.value || "{}"); if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error(); setError(refs.advancedError, ""); setDirty(true); renderPreview(); } catch { setError(refs.advancedError, "这里的内容不是有效 JSON，请检查后再保存。"); setDirty(true); } });
  refs.concepts?.addEventListener("change", () => { const known = new Set(state.concepts.map((concept) => concept.key)); const custom = selected("conceptKeys").filter((key) => !known.has(key)); const checked = [...refs.concepts.querySelectorAll("input:checked")].map((input) => input.value); refs.form.elements.conceptKeys.value = [...new Set([...custom, ...checked])].join(", "); setDirty(true); renderPreview(); });
  refs.conceptSearch?.addEventListener("input", renderConceptPicker);
  refs.search.addEventListener("input", renderList); refs.audience.addEventListener("change", renderList); refs.kind.addEventListener("change", renderList); $("#new-entry").addEventListener("click", newEntry); $("#empty-new-entry").addEventListener("click", newEntry); refs.save.addEventListener("click", saveEntry); refs.previewToggle.addEventListener("click", () => togglePreview()); $("#mobile-hide-preview").addEventListener("click", () => togglePreview(false)); $("#add-block").addEventListener("click", addBlock); $("#add-source").addEventListener("click", addSource); $("#link-source").addEventListener("click", linkSource); $("#add-evidence").addEventListener("click", addEvidence); $("#run-match-preview").addEventListener("click", previewMatches); refs.previewAudience.addEventListener("change", renderPreview); refs.form.addEventListener("input", (event) => { if (!event.target.closest("#content-blocks") && !event.target.closest("#source-record-editor") && !event.target.closest("#source-evidence") && !event.target.matches("#advanced-json, #concept-search")) { setDirty(true); renderPreview(); } }); $$("[data-viewport]").forEach((button) => button.addEventListener("click", () => { $$("[data-viewport]").forEach((item) => { item.setAttribute("aria-pressed", String(item === button)); }); $("#patient-preview").classList.toggle("preview-mobile", button.dataset.viewport === "mobile"); }));
  $("#mobile-back-to-list").addEventListener("click", () => { if (!canLeaveEditor()) return; document.body.classList.remove("editor-focused"); window.scrollTo({top: 0, behavior: "instant"}); });
  window.matchMedia("(max-width: 760px)").addEventListener("change", (event) => {
    if (event.matches && (state.id || state.isNew)) focusEditorOnMobile();
    else document.body.classList.remove("editor-focused");
  });
  $("#new-link-entry")?.addEventListener("click", () => newEntry("link"));
  refs.publish.addEventListener("click", publishEntry); refs.history.addEventListener("click", loadHistory); refs.retire.addEventListener("click", retireEntry);
  window.addEventListener("beforeunload", (event) => { if (state.dirty) { event.preventDefault(); event.returnValue = ""; } });
  loadConcepts(); loadRows();
})();
