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
  function labelAudience(audience) { return ({patient:"Patients", caregiver:"Family and caregivers", professional:"Care professionals"}[audience] || audience); }
  function labelKind(kind) { return kind === "link" ? "Source link" : "Knowledge article"; }
  function formatListDate(value) {
    return window.PathwayFormat.formatSystemTime(value);
  }
  function api(path, options = {}) {
    return fetch(path, {headers: {"Content-Type": "application/json", ...(options.headers || {})}, ...options})
      .then(async (response) => { const data = await response.json().catch(() => ({})); if (!response.ok) { const detail = data.detail; const message = typeof detail === "string" ? detail : detail?.message || data.message; throw new Error(message || `Request failed (${response.status})`); } return data; });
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
    refs.saveState.textContent = "Waiting to save automatically…";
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
    refs.saveState.textContent = state.dirty ? "Unsaved changes" : (state.isNew ? "Not saved" : `Draft revision ${state.revision ?? "—"}`);
    refs.saveState.classList.toggle("save-state-dirty", state.dirty);
    renderPublication();
    if (state.dirty && options.schedule !== false) scheduleAutoSave();
    if (!state.dirty) clearAutoSaveTimer();
  }
  function statusLabel(status) { return ({active:"Published", "draft changes":"Unpublished changes", draft:"Draft", retired:"Retired", verified_source_link_only:"Original source link only"}[status] || "Status not available"); }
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
    refs.publicationBadge.textContent = state.isNew ? "New draft" : statusLabel(state.status);
    refs.publicationBadge.className = `publication-badge publication-${state.status === "active" ? "active" : state.status === "retired" ? "retired" : state.status === "draft changes" ? "changes" : "draft"}`;
    if (state.isNew) refs.publicationNote.textContent = "Save the draft and preview matching care steps. Patients can see this article only after publication.";
    else if (state.dirty) refs.publicationNote.textContent = published ? "These changes are not saved. Patients still see the last published version." : "These changes are not saved. Patients cannot see this content yet.";
    else if (state.status === "retired") refs.publicationNote.textContent = "This article is retired and is no longer shown to patients. You can view or restore earlier published versions.";
    else if (state.status === "draft changes") refs.publicationNote.textContent = "There are unpublished changes. Patients still see the last published version.";
    else if (state.status === "active") refs.publicationNote.textContent = `Patients currently see the published version${state.publishedVersion ? ` ${state.publishedVersion}` : ""}. Preview placement before publishing changes.`;
    else refs.publicationNote.textContent = "This article is not published. Save the draft and preview matching steps before publishing.";
    refs.publish.disabled = !state.entry || state.isNew;
    refs.history.disabled = !state.id || state.isNew;
    refs.retire.disabled = !state.id || state.isNew || !published || state.status !== "active";
  }
  function entryId(entry) { return entry?.explanationId || entry?.knowledgeId || entry?.id || ""; }
  function entryTitle(entry) { return entry?.title || entry?.displayTitle || "Untitled article"; }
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
    refs.count.textContent = `Articles: ${rows.length}`;
    if (!rows.length) { refs.list.innerHTML = '<div class="empty-list"><strong>No matching content</strong><span>Try another search or clear the filters.</span></div>'; return; }
    rows.forEach((row) => {
      const button = document.createElement("button"); button.type = "button"; button.className = `entry-row${entryId(state.entry) === row.id ? " selected" : ""}`; button.dataset.entryId = row.id;
      button.innerHTML = `<span class="entry-row-kind">${escape(labelKind(row.kind))}</span><strong>${escape(row.title || "Untitled article")}</strong><span class="entry-row-meta">${escape(arr(row.audiences).map(labelAudience).join(" · ") || "No audience selected")} · Updated ${escape(formatListDate(row.updated_at))}</span><span class="entry-row-status${row.dirty ? " dirty" : ""}">${escape(statusLabel(row.status))}${row.dirty && row.status !== "draft changes" ? " · Unpublished changes" : ""}</span>`;
      button.addEventListener("click", () => loadEntry(row.id)); refs.list.append(button);
    });
  }
  async function loadRows() {
    refs.list.innerHTML = '<div class="list-loading"><span class="loading-line" aria-hidden="true"></span><span>Loading the library…</span></div>';
    try {
      const result = await api(`/api/knowledge/admin/entries?query=${encodeURIComponent(refs.search.value || "")}&audience=${encodeURIComponent(refs.audience.value || "")}&kind=${encodeURIComponent(refs.kind.value || "")}`);
      state.rows = arr(result.entries || result);
      renderList();
      if (!state.id && !state.isNew && state.rows.length) {
        const firstEntry = state.rows.find((row) => row.kind === "explanation") || state.rows[0];
        await loadEntry(firstEntry.id);
      }
    }
    catch (error) { state.rows = []; refs.count.textContent = "Could not load"; setError(refs.listError, `Could not load the library: ${error.message}`); refs.list.innerHTML = '<div class="empty-list"><strong>The library is unavailable</strong><span>Check the service and try again.</span></div>'; }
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
    const labels = {influenza:"Influenza", type1_diabetes:"Type 1 diabetes", diabetes:"Diabetes", diabetic_foot:"Diabetic foot", foot_wound:"Foot wound", debridement:"Wound debridement", mri:"MRI scan", imaging:"Imaging", laboratory_report:"Laboratory report", test_result:"Test result", nose_sample:"Nose sample collection", nasopharyngeal_sample:"Nasopharyngeal sample", insulin:"Insulin", medication_general:"General medication information", wound_care:"Wound care", wound_dressing:"Wound dressing", wound_procedure:"Wound procedure", offloading:"Reducing pressure on a wound", protective_shoe:"Protective shoe", caregiver:"Caregiver support", result_communication:"Results discussion", viral_infection:"Viral infection"};
    const query = text(refs.conceptSearch?.value).trim().toLowerCase();
    const concepts = state.concepts.filter((concept) => !query || `${concept.label} ${labels[concept.key] || ""} ${concept.key}`.toLowerCase().includes(query));
    refs.concepts.replaceChildren(...concepts.map((concept) => {
      const label = document.createElement("label"); label.className = "concept-choice";
      const input = document.createElement("input"); input.type = "checkbox"; input.value = concept.key; input.checked = current.has(concept.key);
      const copy = document.createElement("span"); copy.textContent = labels[concept.key] || concept.label;
      label.append(input, copy);
      return label;
    }));
    if (!concepts.length) refs.concepts.innerHTML = '<span class="concept-empty">No matching concept found.</span>';
  }
  function changeValueLabel(field, value) {
    if (!value || value === "（无）") return "(none)";
    let parsed;
    try { parsed = JSON.parse(value); } catch { return text(value); }
    if (field === "contentBlocks" && Array.isArray(parsed)) {
      const types = {text:"Text", image:"Image", video:"Video", audio:"Audio", document:"Source link"};
      return parsed.map((block) => types[block.type] || block.type || "Content").join(", ") || "(none)";
    }
    if (field === "audiences" && Array.isArray(parsed)) return parsed.map(labelAudience).join(", ") || "(none)";
    if (field === "sources" && Array.isArray(parsed)) return parsed.map((source) => source.title || source.sourceId).filter(Boolean).join(", ") || "(none)";
    if (field === "conceptKeys" && Array.isArray(parsed)) return parsed.join(", ") || "(none)";
    if (field === "topicTags" && Array.isArray(parsed)) return parsed.join(", ") || "(none)";
    if (field === "matching" && parsed && typeof parsed === "object") {
      const types = {diagnosis:"Condition or diagnosis", test:"Test", procedure:"Procedure", medication:"Medication", care:"Care or recovery", communication:"Care team communication"};
      const activities = arr(parsed.activityTypes).map((item) => types[item] || item);
      const parts = [];
      if (activities.length) parts.push(`Steps: ${activities.join(", ")}`);
      if (arr(parsed.statuses).length) parts.push(`Statuses: ${parsed.statuses.join(", ")}`);
      return parts.join("; ") || "Placement rules changed";
    }
    return typeof parsed === "object" ? "Related content changed" : text(parsed);
  }
  function clearEditor() { state.entry = null; state.original = null; state.id = null; state.revision = null; state.kind = "explanation"; state.status = "draft"; state.publishedRevision = null; state.publishedVersion = null; state.lastPreview = null; state.isNew = false; state.blocks = []; state.sources = []; refs.form.hidden = true; refs.empty.hidden = false; refs.title.textContent = "Select an article to begin"; refs.kicker.textContent = "Knowledge article"; refs.meta.textContent = "Each article keeps its sources and version history."; setDirty(false); refs.preview.hidden = true; refs.previewToggle.setAttribute("aria-pressed", "false"); refs.historyList.hidden = true; renderList(); }
  function canLeaveEditor() {
    if (!state.dirty) return true;
    return window.confirm("This article has unsaved changes. Leave and discard those changes?");
  }
  async function loadEntry(id, force = false) {
    if (!force && id === state.id) { focusEditorOnMobile(); return; }
    if (!force && !canLeaveEditor()) return;
    setError(refs.formError, ""); refs.empty.hidden = true; refs.form.hidden = false; refs.title.textContent = "Loading…"; refs.save.disabled = true;
    try {
      const result = await api(`/api/knowledge/admin/entries/${encodeURIComponent(id)}`); const entry = clone(result.entry || result); state.entry = entry; state.original = clone(entry); state.id = id; state.revision = result.revision ?? result.base_revision ?? 0; state.kind = result.kind || inferKind(entry); state.status = detailStatus(result, entry); state.publishedRevision = result.published_revision ?? null; state.publishedVersion = result.published_version || null; state.isNew = false; state.sources = clone(arr(result.sources || result.base?.sources || entry.sources || entry._sources)); state.lastPreview = null; refs.historyList.hidden = true; hydrateForm(entry); setDirty(false); renderList(); await loadGlobalSources(); focusEditorOnMobile();
    } catch (error) { setError(refs.formError, `Could not load this article: ${error.message}`); refs.form.hidden = true; refs.empty.hidden = false; }
  }
  function newEntry(kind = "explanation") {
    if (!canLeaveEditor()) return;
    if (typeof kind !== "string") kind = "explanation";
    const isLink = kind === "link";
    const entry = isLink
      ? {knowledgeId: "", version: "0.1.0", displayTitle: "", body: "", sourceId: "", topicTags: [], patientSpecificAdvice: false, contentMode: "original_publisher_link", status: "draft", audiences: ["patient"], conceptKeys: [], supportedEventTypes: [], matching: {priority: 50, placement: "activity", activityTypes: [], statuses: []}}
      : {explanationId: "", version: "0.1.0", title: "", body: "", sourceIds: [], topicTags: [], evidence: [], contentMode: "fixed_editorial_explanation", patientSpecificAdvice: false, status: "draft", audiences: ["patient"], conceptKeys: [], supportedEventTypes: [], contentBlocks: [], matching: {priority: 50, placement: "activity", activityTypes: [], statuses: []}};
    state.entry = entry; state.original = null; state.id = null; state.revision = null; state.kind = kind; state.status = "draft"; state.publishedRevision = null; state.publishedVersion = null; state.lastPreview = null; state.isNew = true; state.sources = []; hydrateForm(entry); refs.empty.hidden = true; refs.form.hidden = false; refs.title.textContent = isLink ? "New source link" : "New article"; refs.kicker.textContent = isLink ? "External source" : "New article"; refs.meta.textContent = "Add the content and sources, then save a draft. It is not shown to patients before publication."; setDirty(true); renderList(); loadGlobalSources(); focusEditorOnMobile();
  }
  function setField(name, value) {
    const field = refs.form.elements[name]; if (!field) return;
    if (field instanceof RadioNodeList) { const values = arr(value); [...field].forEach((input) => { input.checked = values.includes(input.value); }); return; }
    if (field instanceof HTMLSelectElement && field.multiple) { [...field.options].forEach((option) => { option.selected = arr(value).includes(option.value); }); return; }
    if (field.type === "checkbox") field.checked = Boolean(value); else field.value = value ?? "";
  }
  function selected(name) { const field = refs.form.elements[name]; if (field instanceof RadioNodeList) return [...field].filter((input) => input.checked).map((input) => input.value); return field?.multiple ? [...field.selectedOptions].map((option) => option.value) : text(field?.value).split(",").map((item) => item.trim()).filter(Boolean); }
  function hydrateForm(entry) {
    refs.title.textContent = entryTitle(entry); refs.kicker.textContent = labelKind(state.kind); refs.meta.textContent = `${state.id || "New article"} · ${state.isNew ? "Not saved" : `Draft revision ${state.revision ?? "—"}${state.publishedVersion ? ` · Published ${state.publishedVersion}` : ""}`}`; renderPublication();
    $("#blocks-heading").closest(".form-section").hidden = state.kind === "link";
    $("#add-evidence").hidden = state.kind === "link";
    setField("title", entryTitle(entry)); setField("language", text(entry.language || entry.displayLanguage || "en").split("-")[0]); setField("body", entryBody(entry)); setField("topicTags", arr(entry.topicTags).join(", ")); setField("conceptKeys", arr(entry.conceptKeys).join(", ")); setField("audience", entryAudiences(entry)); renderConceptPicker();
    const matching = entry.matching || {}; setField("activityTypes", matching.activityTypes || []); setField("supportedEventTypes", entry.supportedEventTypes || []); setField("statuses", matching.statuses || []); setField("placement", matching.placement || "activity"); setField("priority", matching.priority ?? 50);
    refs.advanced.value = JSON.stringify(matching, null, 2); state.blocks = clone(arr(entry.contentBlocks)); evidenceRows = clone(arr(entry.evidence)); renderBlocks(); renderSources(entry); renderSourceEditor(); renderPreview();
  }
  function blockValue(block) { return block.type === "text" ? block.text || "" : block.url || block.path || ""; }
  function renderBlocks() {
    refs.blocks.replaceChildren();
    if (!state.blocks.length) { refs.blocks.innerHTML = '<p class="empty-blocks">No content blocks yet. Start with text explaining the topic.</p>'; return; }
    state.blocks.forEach((block, index) => {
      const item = document.createElement("article"); item.className = "content-block"; item.dataset.index = index;
      const type = text(block.type || "text"); const isText = type === "text";
      const known = new Set(["blockId", "type", "displayOrder", "audiences", "text", "url", "path", "title", "altText", "summary", "transcript", "caption", "embedUrl", "sourceIds"]);
      const unknown = Object.fromEntries(Object.entries(block).filter(([key]) => !known.has(key)));
      item.innerHTML = `<div class="block-top"><span class="block-type">${escape({text:"Text",image:"Image",video:"Video",audio:"Audio",document:"Source link"}[type] || type)}</span><div class="block-actions"><button type="button" data-action="up" ${index === 0 ? "disabled" : ""} aria-label="Move content block up">Move up</button><button type="button" data-action="down" ${index === state.blocks.length - 1 ? "disabled" : ""} aria-label="Move content block down">Move down</button><button type="button" data-action="remove" aria-label="Remove content block">Remove</button></div></div><label class="field"><span>${isText ? "Text" : "Source URL"}</span>${isText ? `<textarea data-field="text" rows="3" placeholder="Explain this in plain language">${escape(block.text || "")}</textarea>` : `<input data-field="url" type="url" value="${escape(block.url || block.path || "")}" placeholder="https://… or upload a file">`}</label>${!isText ? `<label class="field"><span>Title</span><input data-field="title" type="text" value="${escape(block.title || "")}" placeholder="The name people see before opening"></label><label class="field"><span>Alternative text or text summary</span><textarea data-field="altText" rows="2" placeholder="What should people know if the image or video is unavailable?">${escape(block.altText || block.summary || block.transcript || "")}</textarea></label>` : ""}<label class="field"><span>Audience</span><div class="inline-checks">${["patient","caregiver","professional"].map((audience) => `<label><input data-audience="${audience}" type="checkbox" ${arr(block.audiences || entryAudiences(state.entry)).includes(audience) ? "checked" : ""}><span>${labelAudience(audience)}</span></label>`).join("")}</div></label>${Object.keys(unknown).length ? `<details class="block-advanced"><summary>Other preserved fields</summary><p>These fields have no separate form controls. They are preserved when saved.</p><textarea data-unknown-json rows="5" spellcheck="false">${escape(JSON.stringify(unknown, null, 2))}</textarea></details>` : ""}`;
      if (type === "image") {
        const upload = document.createElement("label"); upload.className = "field media-upload";
        const caption = document.createElement("span"); caption.textContent = "Or upload an image from your device";
        const input = document.createElement("input"); input.type = "file"; input.accept = "image/jpeg,image/png,image/gif,image/webp"; input.setAttribute("aria-label", caption.textContent);
        const help = document.createElement("small"); help.textContent = "Uploading replaces the URL above. Add alternative text for the image as well.";
        upload.append(caption, input, help); item.append(upload);
        input.addEventListener("change", () => { const file = input.files?.[0]; if (file) uploadMedia(file, type, index, input); });
      }
      item.querySelectorAll("[data-field]").forEach((field) => field.addEventListener("input", () => { const key = field.dataset.field; state.blocks[index][key] = field.value; setDirty(true); renderPreview(); }));
      item.querySelectorAll("[data-audience]").forEach((field) => field.addEventListener("change", () => { state.blocks[index].audiences = item.querySelectorAll("[data-audience]:checked").length ? [...item.querySelectorAll("[data-audience]:checked")].map((input) => input.dataset.audience) : ["patient"]; setDirty(true); renderPreview(); }));
      item.querySelectorAll("[data-action]").forEach((button) => button.addEventListener("click", () => { const action = button.dataset.action; if (action === "remove") state.blocks.splice(index, 1); if (action === "up" && index > 0) [state.blocks[index - 1], state.blocks[index]] = [state.blocks[index], state.blocks[index - 1]]; if (action === "down" && index < state.blocks.length - 1) [state.blocks[index + 1], state.blocks[index]] = [state.blocks[index], state.blocks[index + 1]]; setDirty(true); renderBlocks(); renderPreview(); }));
      item.querySelectorAll("[data-unknown-json]").forEach((field) => field.addEventListener("input", () => { try { const parsed = JSON.parse(field.value); Object.keys(unknown).forEach((key) => delete state.blocks[index][key]); Object.assign(state.blocks[index], parsed); setError(refs.formError, ""); setDirty(true); } catch { setError(refs.formError, "The additional block fields are not valid JSON. Correct them before saving."); } }));
      refs.blocks.append(item);
    });
  }
  async function uploadMedia(file, type, index, input) {
    const data = new FormData(); data.append("file", file);
    input.disabled = true; setError(refs.formError, "");
    try {
      const response = await fetch("/api/knowledge/admin/media", {method:"POST", body:data});
      const result = await response.json().catch(() => ({}));
      if (!response.ok) { const detail = result.detail; throw new Error(typeof detail === "string" ? detail : detail?.message || `Upload failed (${response.status})`); }
      if (!result.url || !(result.url.startsWith("/knowledge-media/") || /^https:\/\//i.test(result.url))) throw new Error("The service did not return a usable media URL.");
      if (type === "image" && result.media_type && !result.media_type.startsWith("image/")) throw new Error("The uploaded file is not an image.");
      state.blocks[index].url = result.url;
      if (!state.blocks[index].title && result.title) state.blocks[index].title = result.title;
      setDirty(true); renderBlocks(); renderPreview(); notice("The file was uploaded to the local library. Save the draft to include it in this article.");
    } catch (error) { input.disabled = false; setError(refs.formError, `The file was not uploaded: ${error.message}`); }
  }
  function renderSources(entry) {
    refs.sourceEvidence.replaceChildren();
    const sources = state.sources.length ? state.sources : arr(entry.sources || entry._sources); const ids = state.kind === "link" ? (entry.sourceId ? [entry.sourceId] : []) : (arr(entry.sourceIds).length ? arr(entry.sourceIds) : (entry.sourceId ? [entry.sourceId] : []));
    const sourceLine = ids.length ? ids.map((id) => { const source = sources.find((item) => (item.sourceId || item.id) === id); return `<span class="source-chip">${escape(source?.title || id)}</span>`; }).join("") : '<span class="muted">No sources linked</span>';
    refs.sourceEvidence.innerHTML = `<div class="source-selected"><span class="field-caption">Linked sources</span><div class="chips">${sourceLine}</div></div>${state.kind === "link" ? "" : '<p class="helper-note">Link each excerpt to its source and explain what it supports. Keep excerpts from different sources separate.</p>'}`;
    if (state.kind === "link") return;
    if (!evidenceRows.length) refs.sourceEvidence.insertAdjacentHTML("beforeend", '<p class="empty-blocks">No source excerpts added yet.</p>');
    evidenceRows.forEach((row, index) => {
      const item = document.createElement("article"); item.className = "evidence-row";
      const options = ids.map((id) => { const source = sources.find((value) => (value.sourceId || value.id) === id); return `<option value="${escape(id)}" ${row.sourceId === id ? "selected" : ""}>${escape(source?.title || id)}</option>`; }).join("");
      item.innerHTML = `<div class="evidence-row-heading"><strong>Evidence ${index + 1}</strong><button type="button" data-remove-evidence="${index}">Remove</button></div><label class="field"><span>Source excerpt</span><textarea data-evidence="quote" rows="2">${escape(row.quote || "")}</textarea></label><label class="field"><span>What does this excerpt support?</span><textarea data-evidence="claimSupport" rows="2">${escape(row.claimSupport || "")}</textarea></label><label class="field"><span>Source</span><select data-evidence="sourceId"><option value="">Choose a source…</option>${options}</select></label>`;
      item.querySelectorAll("[data-evidence]").forEach((field) => field.addEventListener(field.tagName === "SELECT" ? "change" : "input", () => { evidenceRows[index][field.dataset.evidence] = field.value; setDirty(true); }));
      item.querySelector("[data-remove-evidence]").addEventListener("click", () => { evidenceRows.splice(index, 1); renderSources(state.entry); setDirty(true); }); refs.sourceEvidence.append(item);
    });
  }
  function renderSourceEditor() {
    refs.sourceEditor.replaceChildren(); refs.sourceLibrary.replaceChildren(new Option("Choose a library source…", ""));
    const referenced = new Set(state.kind === "link" ? (state.entry?.sourceId ? [state.entry.sourceId] : []) : (arr(state.entry?.sourceIds).length ? arr(state.entry.sourceIds) : (state.entry?.sourceId ? [state.entry.sourceId] : [])));
    const library = [...state.sources, ...state.availableSources.filter((candidate) => !state.sources.some((source) => (source.sourceId || source.id) === (candidate.sourceId || candidate.id)))];
    library.forEach((source) => {
      const id = source.sourceId || source.id; if (!id) return;
      refs.sourceLibrary.append(new Option(`${source.title || id}${referenced.has(id) ? " · Linked" : ""}`, id));
      if (!referenced.has(id)) return;
      const card = document.createElement("article"); card.className = "source-edit-card"; card.dataset.sourceId = id;
      card.innerHTML = `<div class="source-card-heading"><strong>${escape(source.title || id)}</strong><button type="button" data-unlink="${escape(id)}">Unlink source</button></div>
        <label class="field"><span>Source ID</span><input data-source="sourceId" value="${escape(id)}" readonly></label>
        <label class="field"><span>Source title</span><input data-source="title" value="${escape(source.title || "")}" maxlength="240"></label>
        <label class="field"><span>Publisher</span><input data-source="publisherDisplay" value="${escape(source.publisherDisplay || "")}" maxlength="180"></label>
        <label class="field"><span>Original source URL</span><input data-source="url" type="url" value="${escape(source.url || "")}" placeholder="https://…"></label>
        <label class="field"><span>Source language</span><input data-source="sourceLanguage" value="${escape(source.sourceLanguage || "")}" placeholder="For example: fi-FI"></label>
        <label class="field"><span>Region</span><input data-source="jurisdiction" value="${escape(source.jurisdiction || "")}" placeholder="For example: FI"></label>
        <label class="field"><span>Date accessed</span><input data-source="retrievedAt" type="date" value="${escape(source.retrievedAt || "")}"></label>
        <label class="field field-wide"><span>Supporting source excerpts</span><textarea data-source="evidenceExcerpts" rows="3">${escape(arr(source.evidenceExcerpts).join("\n"))}</textarea></label>
        <p class="source-technical">Source IDs are preserved. Link status, content fingerprints and check dates are recorded by the system and cannot be edited here.</p>`;
      const publishedSource = state.availableSources.some((candidate) => (candidate.sourceId || candidate.id) === id);
      if (publishedSource) {
        card.classList.add("source-readonly");
        card.querySelectorAll("[data-source]:not([readonly])").forEach((field) => { field.readOnly = true; });
        card.querySelector(".source-technical").textContent = "This is a published library source. This article only references it. To change source details, add a new source so other articles keep their existing reference.";
      }
      card.querySelectorAll("[data-source]:not([readonly])").forEach((field) => field.addEventListener("input", () => { const key = field.dataset.source; source[key] = key === "evidenceExcerpts" ? field.value.split(/\n+/).map((line) => line.trim()).filter(Boolean) : field.value; setDirty(true); renderSources(state.entry); }));
      card.querySelector("[data-unlink]").addEventListener("click", () => { if (state.kind === "link") { if (state.entry.sourceId === id) state.entry.sourceId = ""; } else state.entry.sourceIds = arr(state.entry.sourceIds).filter((sourceId) => sourceId !== id); evidenceRows = evidenceRows.filter((item) => item.sourceId !== id); renderSourceEditor(); renderSources(state.entry); setDirty(true); });
      refs.sourceEditor.append(card);
    });
    if (!refs.sourceEditor.childElementCount) refs.sourceEditor.innerHTML = '<p class="muted">No sources linked. Choose one above or add a new source.</p>';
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
    let matching; try { matching = JSON.parse(refs.advanced.value || "{}"); if (!matching || typeof matching !== "object" || Array.isArray(matching)) throw new Error(); } catch { setError(refs.advancedError, "This is not valid JSON. Check it before saving."); return null; }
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
    refs.previewEvent.textContent = entryTitle(entry) || "Related care step";
    refs.previewKnowledge.replaceChildren();
    const visibleBlocks = arr(entry.contentBlocks).filter((block) =>
      arr(block.audiences || entry.audiences || ["patient"]).includes(audience));
    const visibleEntry = {...entry, audiences: [audience], contentBlocks: visibleBlocks};
    if (!visibleBlocks.length && !entryBody(entry)) {
      refs.previewKnowledge.innerHTML = '<p class="preview-muted">Select or enter content to preview the knowledge card for this audience.</p>';
    } else if (window.PatientUI?.renderKnowledgePreview) {
      refs.previewKnowledge.append(window.PatientUI.renderKnowledgePreview(visibleEntry, audience, {sources: state.sources}));
    } else {
      refs.previewKnowledge.textContent = "The patient knowledge card preview is unavailable.";
    }
    refs.previewMatch.textContent = entry.conceptKeys?.length
      ? `Linked concepts: ${entry.conceptKeys.join(", ")}`
      : "No specific concepts selected. Run the placement preview to see matching care steps.";
  }
  function formEntryPreview() { try { return formEntry() || state.entry || {}; } catch { return state.entry || {}; } }
  async function saveEntry({automatic = false} = {}) {
    clearAutoSaveTimer();
    state.autoSaveFailed = false;
    const entry = formEntry();
    if (!entry) { if (automatic) refs.saveState.textContent = "Correct the content to resume automatic saving"; return false; }
    if (!entryTitle(entry).trim() || entryTitle(entry) === "Untitled article") {
      if (automatic) { refs.saveState.textContent = "Add a title to save automatically"; return false; }
      setError(refs.formError, "Add a title first."); refs.form.elements.title.focus(); return false;
    }
    const requestSignature = JSON.stringify({entry, sources: state.sources});
    setError(refs.formError, ""); refs.save.disabled = true; refs.saveState.textContent = automatic ? "Saving automatically…" : "Saving…"; state.autoSaveInFlight = true;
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
        state.sources = savedSources; evidenceRows = clone(arr(savedEntry.evidence)); hydrateForm(savedEntry); setDirty(false); refs.meta.textContent = `${state.id} · Draft revision ${state.revision ?? "—"}${state.publishedVersion ? ` · Published ${state.publishedVersion}` : ""}`;
        refs.saveState.textContent = automatic ? `Saved automatically · Draft revision ${state.revision ?? "—"}` : `Draft revision ${state.revision ?? "—"}`;
      } else {
        // Keep edits made while the request was in flight in the form; only the saved revision advances.
        setDirty(true, {schedule: false});
        refs.saveState.textContent = "Saved; newer changes are still unsaved";
      }
      if (!automatic) notice("Draft saved. Patient pages still use the last published version.");
      await loadRows(); return true;
    }
    catch (error) { setDirty(true, {schedule: false}); state.autoSaveFailed = automatic; clearAutoSaveTimer(); refs.saveState.textContent = automatic ? "Automatic save failed" : "Save failed"; setError(refs.formError, `${automatic ? "Automatic save failed. Select Save draft to try again" : "Draft was not saved"}: ${error.message}`); return false; }
    finally { state.autoSaveInFlight = false; if (state.dirty && !state.autoSaveFailed) scheduleAutoSave(); }
  }
  async function previewMatches() {
    const entry = formEntry(); if (!entry) return null;
    refs.previewMatch.textContent = "Finding matching care steps…";
    refs.matchResults.textContent = "Checking published care steps…";
    try {
      const result = await api("/api/knowledge/admin/preview", {method: "POST", body: JSON.stringify({entry, sources: state.sources, kind: state.kind})});
      const matches = arr(result.matches || result.steps);
      const messages = (values) => arr(values).map((item) => typeof item === "string" ? item : item.message || item.code || "Check this item");
      const issues = messages(result.issues); const warnings = messages(result.warnings);
      state.lastPreview = {revision: state.revision, signature: JSON.stringify({entry, sources: state.sources}), issueCount: issues.length, matchCount: matches.length};
      const issueHtml = issues.length ? `<div class="preview-issues"><strong>Fix before publishing</strong>${issues.map((item) => `<span>${escape(item)}</span>`).join("")}</div>` : '<div class="preview-clear"><strong>Format checks passed</strong><span>No format issues blocking publication were found. This is not a clinical review.</span></div>';
      const lineHtml = (items, limit = 8) => items.slice(0, limit).map((match) => `<span class="match-line">${escape(match.patient_name || match.patientId || match.patient_id || "Patient pathway")} · ${escape(match.track || "")} · ${escape(match.step || match.activity_title || match.title || "Related care step")}<small>${escape(match.clinical_time || "")} ${escape(match.reason || "")}</small></span>`).join("");
      const matchHtml = matches.length
        ? `<strong>This article matches ${matches.length} published care steps</strong>${lineHtml(matches)}`
        : '<span class="no-match">No published care steps currently match. Publication will not immediately display this article for existing patients.</span>';
      const changes = arr(result.changes);
      const changeLabels = {title:"Title", displayTitle:"Title", body:"Short explanation", contentBlocks:"Text or media", audiences:"Audience", conceptKeys:"Linked concepts", matching:"Placement rules", supportedEventTypes:"Supported care topics", topicTags:"Topic tags", sources:"Sources"};
      const affectedSteps = (items, label) => items.length ? `<details><summary>View ${label} steps (${items.length})</summary>${lineHtml(items, items.length)}</details>` : `<span>No ${label} steps.</span>`;
      const addedMatches = arr(result.added_matches); const removedMatches = arr(result.removed_matches);
      const diffHtml = `<div class="preview-diff"><strong>Compared with the published version</strong><span>Added to: ${addedMatches.length} steps</span>${affectedSteps(addedMatches, "newly matched") }<span>Removed from: ${removedMatches.length} steps</span>${affectedSteps(removedMatches, "no longer matched") }${changes.length ? `<details><summary>View ${changes.length} content changes</summary>${changes.slice(0, 12).map((change) => `<span class="match-line"><b>${escape(changeLabels[change.field] || change.field || "Content")}</b><small>Before: ${escape(changeValueLabel(change.field, change.before))}<br>After: ${escape(changeValueLabel(change.field, change.after))}</small></span>`).join("")}</details>` : "<span>No content or placement rule changes detected.</span>"}</div>`;
      const nonMatches = arr(result.non_matches);
      const nonMatchHtml = nonMatches.length ? `<details class="preview-nonmatches"><summary>View non-matching steps (${nonMatches.length})</summary>${lineHtml(nonMatches)}</details>` : "";
      refs.matchResults.innerHTML = `${issueHtml}${diffHtml}${matchHtml}${nonMatchHtml}${warnings.length ? `<div class="preview-warnings"><strong>Notes</strong>${warnings.map((item) => `<span>${escape(item)}</span>`).join("")}</div>` : ""}`;
      refs.previewMatch.textContent = issues.length ? `${issues.length} issues need fixing before publication.` : matches.length ? `Checked: matches ${matches.length} published care steps.` : "Check complete. No published care steps currently match.";
      return result;
    } catch (error) {
      state.lastPreview = null;
      refs.matchResults.textContent = `Placement preview is unavailable: ${error.message}`;
      refs.previewMatch.textContent = "Placement preview is unavailable. The card above previews content appearance only, not a confirmed match to a patient care step.";
      return null;
    }
  }
  async function publishEntry() {
    if (!state.entry || state.isNew) return;
    if (state.dirty && !(await saveEntry())) return;
    if (state.dirty || !state.id) return;
    const result = await previewMatches();
    if (!result) { notice("Placement preview did not complete. Publishing is unavailable.", true); return; }
    if (arr(result.issues).length) { notice("Resolve the issues found before publishing.", true); document.querySelector(".matching-preview-box")?.scrollIntoView({behavior:"smooth", block:"center"}); return; }
    const entry = formEntry();
    const signature = JSON.stringify({entry, sources: state.sources});
    if (!state.lastPreview || state.lastPreview.revision !== state.revision || state.lastPreview.signature !== signature) { notice("The draft changed after preview. Preview matching steps again.", true); return; }
    const impact = `After publication, this article will appear alongside ${arr(result.matches).length} steps and be removed from ${arr(result.removed_matches).length} previously matching steps.`;
    const fields = arr(result.changes).map((change) => ({title:"Title",displayTitle:"Title",body:"Short explanation",contentBlocks:"Text or media",audiences:"Audience",conceptKeys:"Linked concepts",matching:"Placement rules",supportedEventTypes:"Supported care topics",topicTags:"Topic tags",sources:"Sources"}[change.field] || change.field));
    const summary = fields.length ? `\nChanges: ${[...new Set(fields)].join(", ")}.` : "\nThe content is the same as the published version.";
    if (!window.confirm(`${impact}${summary}\nPublish this draft for patients?`)) return;
    refs.publish.disabled = true; refs.publish.textContent = "Publishing…";
    try {
      const published = await api(`/api/knowledge/admin/entries/${encodeURIComponent(state.id)}/publish`, {method:"POST", body:JSON.stringify({base_revision:state.revision, base_published_revision:state.publishedRevision})});
      state.publishedRevision = published.published_revision ?? published.snapshot_id ?? state.publishedRevision;
      state.publishedVersion = published.published_version || published.entry?.version || state.publishedVersion;
      state.status = "active"; state.lastPreview = null;
      await loadEntry(state.id, true); await loadRows();
      notice("Published. The health information available to patients has been updated.");
    } catch (error) {
      setError(refs.formError, `Publication did not complete: ${error.message}`); notice("Publication did not complete. The draft is preserved.", true);
    } finally { refs.publish.textContent = "Publish"; renderPublication(); }
  }
  async function loadHistory() {
    if (!state.id) return;
    refs.historyList.hidden = false; refs.historyList.innerHTML = '<p class="muted">Loading publication history…</p>';
    try {
      const result = await api(`/api/knowledge/admin/entries/${encodeURIComponent(state.id)}/history`);
      const rows = arr(result.history); refs.historyList.replaceChildren();
      if (!rows.length) { refs.historyList.innerHTML = '<p class="muted">No published versions yet.</p>'; return; }
      const heading = document.createElement("h4"); heading.textContent = "Published versions"; refs.historyList.append(heading);
      rows.forEach((row) => {
        const item = document.createElement("article"); item.className = "history-row";
        const copy = document.createElement("div"); copy.className = "history-copy";
        const title = document.createElement("strong"); title.textContent = row.version ? `Version ${row.version}` : `Publication ${row.published_revision ?? row.snapshot_id}`;
        const meta = document.createElement("span");
        const date = window.PathwayFormat.formatSystemTime(row.published_at, {includeYear:true, prefix:"", suffix:" (Finland time)"});
        meta.textContent = [date, row.status === "retired" ? "Retired" : "Previously published", row.note].filter(Boolean).join(" · ");
        copy.append(title, meta); item.append(copy);
        if (row.is_current) {
          const current = document.createElement("span"); current.className = "history-current"; current.textContent = "Current version"; item.append(current);
        } else {
          const restore = document.createElement("button"); restore.type = "button"; restore.className = "button button-secondary"; restore.textContent = "Restore this version"; restore.addEventListener("click", () => restoreVersion(row)); item.append(restore);
        }
        refs.historyList.append(item);
      });
    } catch (error) { refs.historyList.innerHTML = `<p class="inline-error">Could not load publication history: ${escape(error.message)}</p>`; }
  }
  async function restoreVersion(row) {
    if (state.dirty || state.status === "draft changes") { notice("This article has unpublished changes. Resolve them before restoring an older version.", true); return; }
    if (!window.confirm(`Restore published version ${row.version || row.published_revision}?\nThis will publish a new version and preserve the existing history.`)) return;
    try {
      await api(`/api/knowledge/admin/entries/${encodeURIComponent(state.id)}/restore`, {method:"POST", body:JSON.stringify({snapshot_id:row.snapshot_id, base_published_revision:state.publishedRevision})});
      await loadEntry(state.id, true); await loadHistory(); await loadRows();
      notice("Restored as a new published version. Patients now see the restored content.");
    } catch (error) { notice(`Could not restore this version: ${error.message}`, true); }
  }
  async function retireEntry() {
    if (!state.id || state.dirty || state.status !== "active") { notice("Publish or resolve unpublished changes before retiring this article.", true); return; }
    if (!window.confirm("Retire this article?\nIt will no longer appear in patient pathways. Existing versions will be preserved.")) return;
    refs.retire.disabled = true;
    try {
      await api(`/api/knowledge/admin/entries/${encodeURIComponent(state.id)}/retire`, {method:"POST", body:JSON.stringify({base_revision:state.revision, base_published_revision:state.publishedRevision})});
      await loadEntry(state.id, true); await loadHistory(); await loadRows();
      notice("Retired. The article no longer appears in patient pathways. Its version history is preserved.");
    } catch (error) { notice(`Could not retire this article: ${error.message}`, true); }
    finally { renderPublication(); }
  }
  function togglePreview(show = !state.preview) { state.preview = Boolean(show); refs.preview.hidden = !state.preview; refs.previewToggle.setAttribute("aria-pressed", String(state.preview)); refs.previewToggle.textContent = state.preview ? "Hide preview" : "Preview content"; document.body.classList.toggle("preview-open", state.preview); if (state.preview) renderPreview(); }
  function addBlock() { const type = refs.blockType.value; const block = {blockId: `${state.id || "draft"}-${Date.now()}`, type, displayOrder: state.blocks.length + 1, audiences: arr(state.entry?.audiences).length ? clone(state.entry.audiences) : ["patient"]}; if (type === "text") block.text = ""; else block.url = ""; state.blocks.push(block); setDirty(true); renderBlocks(); renderPreview(); }
  refs.advanced.addEventListener("input", () => { try { const value = JSON.parse(refs.advanced.value || "{}"); if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error(); setError(refs.advancedError, ""); setDirty(true); renderPreview(); } catch { setError(refs.advancedError, "This is not valid JSON. Check it before saving."); setDirty(true); } });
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
