"use strict";

/* 知识编辑器：草稿、正式内容、预览与请求分别归属明确的编辑会话。 */
(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const state = {
    rows: [], entry: null, original: null, id: null, revision: null, kind: "explanation",
    isNew: false, dirty: false, preview: false, blocks: [], sources: [], status: "draft",
    publishedRevision: null, publishedVersion: null, lastPreview: null, availableSources: [], concepts: [],
    autoSaveTimer: null, autoSaveInFlight: false, autoSaveFailed: false,
    session: 0, loadSequence: 0, listSequence: 0, previewSequence: 0, savePromise: null, mutation: false,
    section: "overview", publishedEntry: null, publishedSources: [], historyRows: [], loading:false, hasDraft:false,
    baseline:null, pendingOperation:null, conflict:null, recoveryOffer:null, recoveryProblem:false, storageWarning:"",
  };
  const refs = {
    list: $("#entry-list"), count: $("#entry-count"), listError: $("#list-error"),
    status: $("#status-filter"), search: $("#entry-search"), audience: $("#audience-filter"), kind: $("#kind-filter"),
    form: $("#knowledge-form"), empty: $("#editor-empty"), title: $("#editor-title"),
    kicker: $("#editor-kicker"), meta: $("#editor-meta"), save: $("#save-entry"),
    saveState: $("#save-state"), previewToggle: $("#preview-toggle"), preview: $("#preview-panel"),
    blocks: $("#content-blocks"), blockType: $("#block-type"), sourceEvidence: $("#source-evidence"),
    advanced: $("#advanced-json"), advancedError: $("#advanced-error"), formError: $("#form-error"),
    previewAudience: $("#preview-audience"), previewKnowledge: $("#preview-knowledge"),
    previewMatch: $("#preview-match"), previewHeading: $("#preview-heading"), toast: $("#toast"),
    sourceLibrary: $("#source-library-select"), sourceEditor: $("#source-record-editor"),
    matchResults: $("#matching-results"), publish: $("#publish-entry"), history: $("#history-entry"),
    retire: $("#retire-entry"), publicationBadge: $("#publication-badge"),
    publicationNote: $("#publication-note"), historyList: $("#history-list"),
    concepts: $("#concept-picker"), discard:$("#discard-entry"),
    conceptSearch: $("#concept-search"), contentVersion: $("#preview-content-version"), previewVersion: $("#preview-version"),
    recovery:$("#editor-recovery"), recoveryCopy:$("#editor-recovery-copy"), restore:$("#restore-edits"),
    discardRecovery:$("#discard-saved-edits"), storageWarning:$("#storage-warning"), saveRecovery:$("#save-recovery"),
    saveRecoveryCopy:$("#save-recovery-copy"), compare:$("#compare-latest"),
  };
  let evidenceRows = [];
  let decisionResolve = null;
  let decisionReturnFocus = null;
  let previewReturn = null;
  // 仅记录本次编辑会话内的关联操作；不能把整稿快照当作撤销。
  const sourceUnlinks = new Map();
  function decision({title, message, choices, differences = []}) {
    if (decisionResolve) return Promise.resolve("cancel");
    const dialog = $("#knowledge-decision");
    decisionReturnFocus = document.activeElement;
    $("#decision-title").textContent = title;
    $("#decision-copy").textContent = message;
    const diff = $("#decision-diff"); diff.replaceChildren();
    if (differences.length) {
      const list = document.createElement("dl");
      differences.forEach(({label, before, after}) => {
        const term = document.createElement("dt"); term.textContent = label;
        const previous = document.createElement("dd"); previous.textContent = `Current: ${before || "(none)"}`;
        const next = document.createElement("dd"); next.textContent = `After this change: ${after || "(none)"}`;
        list.append(term, previous, next);
      }); diff.append(list);
    }
    $("#decision-actions").replaceChildren(...choices.map(({value, label, primary}) => {
      const button = document.createElement("button"); button.type = "button";
      button.className = `button ${primary ? "button-primary" : "button-secondary"}`;
      button.textContent = label; button.addEventListener("click", () => { dialog.returnValue = value; dialog.close(); }); return button;
    }));
    dialog.returnValue = "cancel"; dialog.showModal();dialog.scrollTop=0;$("#decision-title").focus({preventScroll:true});
    return new Promise((resolve) => { decisionResolve = resolve; });
  }
  $("#decision-close").addEventListener("click", () => $("#knowledge-decision").close("cancel"));
  $("#knowledge-decision").addEventListener("close", () => {
    const resolve = decisionResolve; decisionResolve = null;
    resolve?.($("#knowledge-decision").returnValue || "cancel");
    if (decisionReturnFocus?.isConnected) decisionReturnFocus.focus({preventScroll:true});
  });
  function sectionView(section = state.section, focus = false) {
    if (focus && state.preview) togglePreview(false, {restoreFocus:false});
    if (state.kind === "link" && section === "content") section = "overview";
    state.section = section;
    $$("[data-editor-section]").forEach((element) => { element.hidden = state.preview || element.dataset.editorSection !== section || (state.kind === "link" && (element.dataset.editorSection === "content" || element.getAttribute("aria-labelledby") === "audience-heading")); });
    $$("[data-section]").forEach((button) => { button.hidden = state.kind === "link" && button.dataset.section === "content"; button.setAttribute("aria-pressed", String(button.dataset.section === section)); });
    $(".form-layout").hidden = section === "publication" && !state.preview;
    $(".form-column").hidden = state.preview;
    $(".editor-sections").hidden = state.preview;
    $(".editor-context").hidden = state.preview;
    if (focus) {
      const heading = $(`[data-editor-section="${section}"]:not([hidden]) h3`);
      heading?.setAttribute("tabindex", "-1"); heading?.focus({preventScroll:true});
      heading?.scrollIntoView({block:"nearest", behavior:"instant"});
    }
  }
  function draftContext() {
    $("#draft-context").textContent = state.isNew ? "New article · Not saved" : state.dirty ? "Editing draft · Unsaved changes" : state.hasDraft ? `Saved draft · Revision ${state.revision ?? 0}` : "Published content · No draft changes";
    $("#published-context").textContent = state.publishedEntry ? state.status === "retired" ? "Retired · Not shown to patients" : `Patients see version ${state.publishedVersion || state.publishedEntry.version || "—"}` : "Not published · Not shown to patients";
    refs.contentVersion.querySelector('[value="published"]').disabled = !state.publishedEntry;
    if (!state.publishedEntry && refs.contentVersion.value === "published") refs.contentVersion.value = "draft";
    $("#summary-count").textContent = `${refs.form.elements.body.value.length} / 1600`;
  }
  function mutationLock(value) {
    state.mutation = value;
    clearAutoSaveTimer();
    $$("#knowledge-form input, #knowledge-form textarea, #knowledge-form select, #knowledge-form button, .editor-actions button, .intro-actions button, .entry-row").forEach((control) => {
      if (value) { if (control.dataset.wasDisabled === undefined) control.dataset.wasDisabled = String(control.disabled); control.disabled = true; }
      else if (control.dataset.wasDisabled !== undefined) { control.disabled = control.dataset.wasDisabled === "true"; delete control.dataset.wasDisabled; }
    });
    refs.save.disabled=value || !state.entry || !state.dirty || state.autoSaveInFlight;
    renderPublication();renderSaveRecovery();if(!value) renderList();
  }
  function editorError(message, field = null) {
    setError(refs.formError, message);
    if (!message) return;
    if (field && state.preview) togglePreview(false, {restoreFocus:false});
    if (field) { sectionView(field.closest("[data-editor-section]")?.dataset.editorSection || "overview");let ancestor=field.parentElement;while(ancestor){if(ancestor.tagName === "DETAILS") ancestor.open=true;ancestor=ancestor.parentElement;}field.setAttribute("aria-invalid", "true");field.focus(); }
    else {refs.formError.focus({preventScroll:true});if(state.preview)refs.formError.scrollIntoView({block:"nearest",behavior:"instant"});}
  }


  function clone(value) { return value == null ? value : JSON.parse(JSON.stringify(value)); }
  function arr(value) { return Array.isArray(value) ? value : []; }
  function text(value) { return value == null ? "" : String(value); }
  function escape(value) { return text(value).replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c])); }
  function first(value, fallback = "") { return arr(value).find(Boolean) || fallback; }
  function linkedSourceIds(entry = state.entry, kind = state.kind) {
    if (!entry) return [];
    if (kind === "link") return entry.sourceId ? [entry.sourceId] : [];
    // 显式空数组表示作者已解除全部关联，不能从旧单数字段复活。
    return Array.isArray(entry.sourceIds) ? entry.sourceIds : entry.sourceId ? [entry.sourceId] : [];
  }
  function sourceRecord(id) { return [...state.sources, ...state.availableSources].find((source) => (source.sourceId || source.id) === id); }
  function sourceTitle(id) { return sourceRecord(id)?.title || id; }
  function blockSourceIds(block, entry = state.entry) { return Array.isArray(block.sourceIds) ? block.sourceIds : linkedSourceIds(entry); }
  function blockSourceOptions(block) {
    const linked = linkedSourceIds(), selected = blockSourceIds(block);
    return [...new Set([...linked, ...selected])].map((id) => `<option value="${escape(id)}" ${selected.includes(id) ? "selected" : ""}>${escape(sourceTitle(id))}${linked.includes(id) ? "" : " · Not linked to this article"}</option>`).join("");
  }
  function refreshBlockSources() {
    $$('[data-block-id]', refs.blocks).forEach((item) => {
      const block = blockById(item.dataset.blockId); if (!block) return;
      item.querySelector('[data-block-sources]').innerHTML = blockSourceOptions(block);
      const missing = blockSourceIds(block).filter((id) => !linkedSourceIds().includes(id));
      item.querySelector('[data-block-source-note]').textContent = missing.length
        ? `Not linked to this article: ${missing.map(sourceTitle).join("; ")}. Relink the source or update this block’s references.`
        : "Link article sources in Sources first.";
    });
  }
  function refreshSourceControls(focusId = null, undo = false) {
    renderSourceEditor(); renderSources(state.entry); refreshBlockSources(); renderPreview();
    if (focusId) [...refs.sourceEditor.querySelectorAll(undo ? '[data-undo-unlink]' : '[data-unlink]')]
      .find((button) => (undo ? button.dataset.undoUnlink : button.dataset.unlink) === focusId)?.focus({preventScroll:true});
  }
  function clearSourceUnlinks() { sourceUnlinks.clear(); renderSourceEditor(); }
  function matchingStepCount(matches) {return new Set(arr(matches).map((item) => JSON.stringify([item.patient_id || item.patientId,item.track_id || item.track,item.activity_id || item.step || item.activity_title]))).size;}
  function placementCount(matches) {return arr(matches).reduce((total,item) => total+(arr(item.audiences).length || 1),0);}
  function labelAudience(audience) { return ({patient:"Patients", caregiver:"Family and caregivers", professional:"Care professionals"}[audience] || audience); }
  function labelKind(kind) { return kind === "link" ? "Source link" : "Knowledge article"; }
  function formatListDate(value) {
    return window.PathwayFormat.formatSystemTime(value);
  }
  async function api(path, options = {}) {
    let response;
    try { response = await fetch(path, {...options,headers:{"Content-Type":"application/json",...(options.headers || {})}}); }
    catch (cause) { const error = new Error(cause.message || "The service could not be reached.");error.status=0;error.code="network_error";throw error; }
    let data;
    try { data=await response.json(); }
    catch { const error=new Error("The service returned an unreadable response.");error.status=response.status;error.code="invalid_response";throw error; }
    if (!response.ok) {
      const detail=data?.detail;
      const error=new Error(typeof detail === "string" ? detail : detail?.message || data?.message || `Request failed (${response.status})`);
      error.status=response.status;error.code=detail?.code || "request_failed";error.detail=detail;throw error;
    }
    return data;
  }
  const recoveryKey="pathway-knowledge-edit-session-v1";
  function canonical(value) {
    if(Array.isArray(value))return value.map(canonical);
    if(value && typeof value === "object")return Object.fromEntries(Object.keys(value).sort().map((key)=>[key,canonical(value[key])]));
    return value;
  }
  function same(left,right) {return JSON.stringify(canonical(left)) === JSON.stringify(canonical(right));}
  function captureEditorInputs() {
    const counters=new Map();
    return {entry:clone(state.entry),blocks:clone(state.blocks),evidence:clone(evidenceRows),sources:clone(state.sources),
      fields:$$('[name]',refs.form).map((field)=>{const index=counters.get(field.name)||0;counters.set(field.name,index+1);return{name:field.name,index,value:field.value,checked:field.checked,selected:field.multiple ? [...field.selectedOptions].map((option)=>option.value) : null};}),
      advanced:refs.advanced.value,blockFields:$$('[data-block-id]',refs.blocks).map((block)=>({id:block.dataset.blockId,open:block.open,unknown:block.querySelector('[data-unknown-json]')?.value ?? null}))};
  }
  function restoreEditorInputs(inputs) {
    arr(inputs.fields).forEach((saved)=>{
      const field=$$('[name]',refs.form).filter((candidate)=>candidate.name === saved.name)[saved.index];if(!field)return;
      if(field.multiple) [...field.options].forEach((option)=>{option.selected=arr(saved.selected).includes(option.value);});
      else if(["checkbox","radio"].includes(field.type))field.checked=Boolean(saved.checked);else field.value=text(saved.value);
    });
    refs.advanced.value=text(inputs.advanced);
    arr(inputs.blockFields).forEach((saved)=>{const block=$$('[data-block-id]',refs.blocks).find((candidate)=>candidate.dataset.blockId === saved.id);if(!block)return;block.open=Boolean(saved.open);const raw=block.querySelector('[data-unknown-json]');if(raw && saved.unknown !== null)raw.value=saved.unknown;});
  }
  function storageFailure() {
    state.storageWarning="Your edits stay in this page, but this browser cannot keep a recovery copy. Keep this tab open until saving is confirmed.";
    refs.storageWarning.textContent=state.storageWarning;refs.storageWarning.hidden=false;
  }
  function clearSessionCache() {try{window.sessionStorage.removeItem(recoveryKey);}catch{storageFailure();}}
  function persistEditingSession() {
    if(state.recoveryOffer || state.recoveryProblem)return;
    if(!state.entry || (!state.dirty && !state.pendingOperation && !state.conflict)){clearSessionCache();return;}
    const saved={format:1,id:state.id,kind:state.kind,isNew:state.isNew,revision:state.revision,publishedRevision:state.publishedRevision,
      publishedVersion:state.publishedVersion,publishedEntry:clone(state.publishedEntry),publishedSources:clone(state.publishedSources),
      status:state.status,hasDraft:state.hasDraft,original:clone(state.original),baseline:clone(state.baseline),
      inputs:captureEditorInputs(),pendingOperation:clone(state.pendingOperation),conflict:clone(state.conflict),section:state.section,dirty:state.dirty};
    try{window.sessionStorage.setItem(recoveryKey,JSON.stringify(saved));}catch{storageFailure();}
  }
  function validStoredOperation(operation) {
    if(!operation)return true;
    if(typeof operation.operationId !== "string" || typeof operation.body !== "string")return false;
    const endpoint=operation.isNew ? "/api/knowledge/admin/entries" : `/api/knowledge/admin/entries/${encodeURIComponent(operation.id || "")}${operation.resolve ? "/resolve-conflict" : ""}`;
    if(operation.url !== endpoint || operation.method !== (operation.isNew || operation.resolve ? "POST" : "PUT"))return false;
    try{const payload=JSON.parse(operation.body);return payload.operation_id === operation.operationId && isRecord(operation.submitted?.entry) && validCachedInputs(operation.inputs)
      && same(payload.entry,operation.submitted.entry) && same(payload.sources,operation.submitted.sources);}catch{return false;}
  }
  function isRecord(value){return Boolean(value) && typeof value === "object" && !Array.isArray(value);}
  function editableEntry(value) {
    if(!isRecord(value))return false;
    for(const key of ["title","displayTitle","body","summary","language","displayLanguage","sourceId"])
      if(value[key] !== undefined && typeof value[key] !== "string")return false;
    for(const key of ["topicTags","conceptKeys","sourceIds","supportedEventTypes"])
      if(value[key] !== undefined && (!Array.isArray(value[key]) || !value[key].every((item)=>typeof item === "string")))return false;
    for(const key of ["audiences","audience"])
      if(value[key] !== undefined && !(typeof value[key] === "string" || (Array.isArray(value[key]) && value[key].every((item)=>typeof item === "string"))))return false;
    if(value.contentBlocks !== undefined && (!Array.isArray(value.contentBlocks) || !value.contentBlocks.every((block)=>isRecord(block)
      && typeof block.type === "string" && (block.blockId === undefined || typeof block.blockId === "string"))))return false;
    if(value.evidence !== undefined && (!Array.isArray(value.evidence) || !value.evidence.every(isRecord)))return false;
    if(value.matching !== undefined && !isRecord(value.matching))return false;
    return true;
  }
  function editableSources(value) {return Array.isArray(value) && value.every((source)=>isRecord(source) && typeof (source.sourceId || source.id) === "string");}
  function validCachedInputs(inputs) {
    return isRecord(inputs) && editableEntry(inputs.entry) && Array.isArray(inputs.fields) && inputs.fields.every((field)=>isRecord(field) && typeof field.name === "string" && Number.isInteger(field.index) && field.index >= 0 && typeof field.value === "string" && (field.selected === null || (Array.isArray(field.selected) && field.selected.every((value)=>typeof value === "string"))))
      && Array.isArray(inputs.blocks) && inputs.blocks.every((block)=>isRecord(block) && typeof block.type === "string" && (block.blockId === undefined || typeof block.blockId === "string"))
      && Array.isArray(inputs.evidence) && inputs.evidence.every(isRecord)
      && Array.isArray(inputs.sources) && inputs.sources.every((source)=>isRecord(source) && typeof (source.sourceId || source.id) === "string")
      && typeof inputs.advanced === "string" && Array.isArray(inputs.blockFields) && inputs.blockFields.every((block)=>isRecord(block) && typeof block.id === "string" && typeof block.open === "boolean" && (block.unknown === null || typeof block.unknown === "string"));
  }
  function inspectRecovery() {
    let raw;try{raw=window.sessionStorage.getItem(recoveryKey);}catch{storageFailure();return;}
    if(!raw)return;
    try{
      const saved=JSON.parse(raw);
      if(saved.format !== 1 || !["explanation","link"].includes(saved.kind) || !validCachedInputs(saved.inputs) || !validStoredOperation(saved.pendingOperation)
        || !(saved.id === null || typeof saved.id === "string") || typeof saved.isNew !== "boolean")throw new Error();
      if(saved.id){checkDetail(saved.baseline);if(entryId(saved.baseline.entry) !== saved.id)throw new Error();}
      state.recoveryOffer=saved;refs.recoveryCopy.textContent=`This tab kept edits for “${entryTitle(saved.inputs.entry)}”. Restore them before opening another article, or discard this tab’s saved edits. Neither option publishes content.`;
    }catch{state.recoveryProblem=true;refs.recoveryCopy.textContent="This tab’s recovery copy cannot be read. It has not changed the library. Discard the damaged recovery copy to continue.";refs.restore.disabled=true;}
    refs.recovery.hidden=false;
    if(window.matchMedia("(max-width: 760px)").matches)document.body.classList.add("editor-focused");
  }
  function renderSaveRecovery() {
    refs.save.textContent=state.pendingOperation ? "Retry save" : "Save draft";
    refs.save.disabled=!state.entry || state.autoSaveInFlight || state.mutation || Boolean(state.conflict) || (!state.dirty && !state.pendingOperation);
    refs.compare.hidden=!state.conflict;refs.compare.disabled=state.mutation || state.autoSaveInFlight;
    refs.saveRecovery.hidden=!(state.conflict || state.pendingOperation);
    refs.saveRecoveryCopy.textContent=state.conflict
      ? "This article changed elsewhere. Your edits are kept. Compare the versions before saving."
      : state.pendingOperation ? state.autoSaveInFlight ? "Saving this version. Any newer edits stay separate." : "The save result is not confirmed. Retry the same save; any newer edits will stay separate." : "";
    refs.previewToggle.disabled=!state.entry || state.loading || state.mutation;
    renderPreviewIdentity();
  }
  function setConflict(latest=null) {
    state.conflict={...(state.conflict || {}),latest:clone(latest),choices:state.conflict?.choices || {}};
    state.pendingOperation=null;state.autoSaveFailed=true;clearAutoSaveTimer();state.lastPreview=null;
    setDirty(true,{schedule:false});refs.saveState.textContent="Compare before saving";renderSaveRecovery();
  }
  function checkDetail(result, operation=null) {
    if(!result || typeof result !== "object" || !editableEntry(result.entry)
      || !entryId(result.entry) || !Number.isInteger(result.revision) || result.revision < 0 || !Array.isArray(result.sources)
      || !editableSources(result.sources) || (result.published_entry != null && !editableEntry(result.published_entry))
      || (result.published_sources !== undefined && !editableSources(result.published_sources))
      || typeof result.published_revision !== "string" || !result.published_revision) {
      const error=new Error("The service did not confirm the saved content and version.");error.code="invalid_response";error.status=200;throw error;
    }
    if(operation && (result.save_receipt?.operation_id !== operation.operationId || typeof result.save_receipt?.replayed !== "boolean")) {
      const error=new Error("The service did not confirm this save request.");error.code="invalid_response";error.status=200;throw error;
    }
    if(operation?.id && entryId(result.entry) !== operation.id) {const error=new Error("The save response belongs to another article.");error.code="invalid_response";error.status=200;throw error;}
    if(operation) {
      const payload=JSON.parse(operation.body),kind=operation.kind || payload.kind || (Object.hasOwn(operation.submitted.entry,"explanationId") ? "explanation" : "link");
      const expected=clone(operation.submitted.entry),idField=kind === "explanation" ? "explanationId" : "knowledgeId";
      if(operation.isNew && !expected[idField])expected[idField]=entryId(result.entry);
      const defaults=kind === "explanation" ? {version:"0.1.0",status:"active",patientSpecificAdvice:false} : {version:"0.1.0",contentMode:"original_publisher_link"};
      const bodyMatches=Object.keys(expected).every((key)=>same(expected[key],result.entry[key]))
        && Object.keys(result.entry).every((key)=>Object.hasOwn(expected,key) || (Object.hasOwn(defaults,key) && same(result.entry[key],defaults[key])));
      const sourceOrder=(sources)=>clone(sources).sort((left,right)=>text(left.sourceId || left.id).localeCompare(text(right.sourceId || right.id)));
      const revision=operation.isNew ? 1 : (operation.resolve ? payload.expected_draft_revision : payload.base_revision)+1;
      if(result.kind !== kind || !bodyMatches || !same(sourceOrder(result.sources),sourceOrder(operation.submitted.sources)) || result.revision !== revision) {
        const error=new Error("The saved content does not match this request. Your edits are kept.");error.code="invalid_response";error.status=200;throw error;
      }
    }
    return result;
  }
  async function latestDetail(id) {
    try{return checkDetail(await api(`/api/knowledge/admin/entries/${encodeURIComponent(id)}`));}
    catch(error){
      if(error.status === 404 && error.detail?.draft_missing && Number.isInteger(error.detail.current_revision))return{
        entry:null,sources:[],kind:state.kind,revision:error.detail.current_revision,published_revision:error.detail.current_published_revision ?? null,
        published_entry:null,published_sources:[],dirty:false,draft_missing:true};
      throw error;
    }
  }
  async function restoreCachedEdits() {
    const saved=state.recoveryOffer;if(!saved || state.loading)return;
    const previous={...state};
    try {
    ++state.session;++state.loadSequence;clearAutoSaveTimer();
    const inputs=clone(saved.inputs),entry=clone(inputs.entry);
    if(saved.kind === "explanation"){entry.contentBlocks=clone(inputs.blocks);entry.evidence=clone(inputs.evidence);}
    Object.assign(state,{entry,original:clone(saved.original),id:saved.id,kind:saved.kind,isNew:Boolean(saved.isNew),revision:saved.revision,
      publishedRevision:saved.publishedRevision,publishedVersion:saved.publishedVersion,publishedEntry:clone(saved.publishedEntry),publishedSources:clone(arr(saved.publishedSources)),
      status:saved.status || "draft",hasDraft:Boolean(saved.hasDraft),sources:clone(inputs.sources),baseline:clone(saved.baseline),pendingOperation:clone(saved.pendingOperation),
      conflict:clone(saved.conflict),recoveryProblem:false,lastPreview:null,historyRows:[],section:saved.section || "overview",autoSaveFailed:true});
    refs.empty.hidden=true;refs.form.hidden=false;refs.form.inert=false;refs.form.setAttribute("aria-busy","false");
    hydrateForm(entry);restoreEditorInputs(inputs);renderPreview();state.recoveryOffer=null;refs.recovery.hidden=true;setDirty(true,{schedule:false});sectionView();renderList();
    refs.saveState.textContent=state.pendingOperation ? "Save not confirmed · Edits restored" : "Unsaved edits restored";
    notice(state.pendingOperation ? "Edits restored. Retry save to check the earlier request." : "Edits restored. Review them before saving.");
    persistEditingSession();
    const session=state.session;
    if(state.id && !state.pendingOperation) {
      try{
        const latest=await latestDetail(state.id);if(session !== state.session)return;
        if(latest.draft_missing || latest.revision !== state.revision || latest.published_revision !== state.baseline?.published_revision
          || latest.base_published_revision !== state.publishedRevision)setConflict(latest);
      }catch(error){if(session === state.session){setConflict();setError(refs.formError,`Your edits are restored, but the latest version could not be checked. ${error.message} Select Compare latest.`);}}
    }
    if(session === state.session){await loadGlobalSources();renderSaveRecovery();refs.title.focus({preventScroll:true});}
    }catch{
      Object.assign(state,previous,{recoveryProblem:true});refs.recovery.hidden=false;refs.restore.disabled=true;refs.form.hidden=true;refs.empty.hidden=false;
      refs.title.textContent="Select an article to begin";refs.save.disabled=true;refs.saveState.textContent="Edits could not be restored";
      refs.recoveryCopy.textContent="This tab’s recovery copy could not be restored. It has not changed the library. The copy is kept; discard it to continue.";
      clearAutoSaveTimer();
    }
  }
  async function discardCachedEdits() {
    if(!state.recoveryOffer && !state.recoveryProblem)return;
    const answer=await decision({title:"Discard this tab’s saved edits?",message:"This removes the recovery copy from this tab. It does not remove any draft already saved in the library or change published content.",choices:[{value:"cancel",label:"Keep saved edits"},{value:"discard",label:"Discard saved edits",primary:true}]});
    if(answer !== "discard")return;
    state.recoveryOffer=null;state.recoveryProblem=false;refs.recovery.hidden=true;refs.restore.disabled=false;clearSessionCache();
    if(window.matchMedia("(max-width: 760px)").matches){document.body.classList.remove("editor-focused");refs.search.focus({preventScroll:true});}
    await loadRows({initial:true});
  }
  const comparisonLabels={entry:"Article fields",title:"Title",displayTitle:"Title",body:"Short explanation",summary:"Short explanation",language:"Language",displayLanguage:"Display language",topicTags:"Topic tags",contentBlocks:"Text and media",audiences:"Audience",audience:"Audience",sourceIds:"Linked sources",sourceId:"Source ID",evidence:"Supporting excerpts",sources:"Sources",_sources:"Sources",matching:"Display rules",conceptKeys:"Linked concepts",supportedEventTypes:"Supported care topics",evidenceExcerpts:"Supporting source excerpts",retrievedAt:"Date accessed",jurisdiction:"Region",sourceLanguage:"Source language",publisherDisplay:"Publisher",url:"Original source URL",blockId:"Content block ID",displayOrder:"Display order",altText:"Image description",claimSupport:"What this excerpt supports",quote:"Source excerpt",patientSpecificAdvice:"Personal care advice",publicationState:"Publication status"};
  function comparisonText(value,key="") {
    if(value === null || value === undefined)return "Not provided";
    if(typeof value !== "object")return String(value);
    if(Array.isArray(value))return value.length ? value.map((item,index)=>isRecord(item) ? `${index+1}. ${comparisonText(item)}` : ["audiences","audience"].includes(key) ? labelAudience(item) : comparisonText(item)).join("\n") : "None";
    const rows=Object.entries(value).map(([field,item])=>`${comparisonLabels[field] || field.replace(/([a-z])([A-Z])/g,"$1 $2").replaceAll("_"," ")}: ${comparisonText(item,field)}`);
    return rows.join("\n") || "Not provided";
  }
  function comparisonGroups(variants) {
    const groups=[{id:"title",label:"Title",keys:["title","displayTitle"]},{id:"summary",label:"Short explanation",keys:["body","summary"]},
      {id:"language",label:"Language",keys:["language","displayLanguage"]},{id:"tags",label:"Topic tags",keys:["topicTags"]},
      {id:"content",label:"Content, audiences and sources",keys:["contentBlocks","audiences","audience","sourceIds","sourceId","evidence","sources","_sources"],sources:true},
      {id:"rules",label:"Display rules and care topics",keys:["matching","conceptKeys","supportedEventTypes"]}];
    const known=new Set([...groups.flatMap((group)=>group.keys),"explanationId","knowledgeId","id"]);
    new Set(Object.values(variants).flatMap((variant)=>Object.keys(variant.entry || {}))).forEach((key)=>{
      if(!known.has(key))groups.push({id:`other:${key}`,label:comparisonLabels[key] || `Preserved setting: ${key.replace(/([a-z])([A-Z])/g,"$1 $2").replaceAll("_"," ")}`,keys:[key]});
    });
    return groups.map((group)=>({...group,values:Object.fromEntries(Object.entries(variants).map(([name,variant])=>[name,{entry:Object.fromEntries(group.keys.filter((key)=>Object.hasOwn(variant.entry || {},key)).map((key)=>[key,clone(variant.entry[key])])),...(group.sources ? {sources:clone(arr(variant.sources))} : {})}]))}));
  }
  async function compareLatest() {
    if(!state.entry || !state.id || state.autoSaveInFlight || state.mutation)return false;
    const mineEntry=formEntry();if(!mineEntry){editorError("Correct unfinished fields before comparing. Your edits are kept.");persistEditingSession();return false;}
    const session=state.session,mine={entry:clone(mineEntry),sources:clone(state.sources)},baseline=clone(state.baseline);
    clearAutoSaveTimer();mutationLock(true);state.autoSaveFailed=true;
    try{
      const latest=await latestDetail(state.id);if(session !== state.session)return false;
      const publishedChanged=(baseline?.base_published_revision ?? state.publishedRevision) !== latest.published_revision;
      const variants={opened:{entry:baseline?.entry || state.original || {},sources:arr(baseline?.sources)},mine,
        latest:{entry:latest.entry || {},sources:arr(latest.sources)},published:{entry:latest.published_entry || {},sources:arr(latest.published_sources)}};
      const groups=comparisonGroups(variants).filter((group)=>!same(group.values.mine,group.values.latest) || !same(group.values.opened,group.values.latest)
        || (publishedChanged && latest.published_entry && !same(group.values.mine,group.values.published)));
      const oldChoices=state.conflict?.choices || {},choices={};
      const host=document.createElement("div");host.className="conflict-comparison";
      const introductions=document.createElement("p");introductions.textContent=publishedChanged && latest.published_entry
        ? "The published article also changed. Choose the content for each different group; no version is assumed to be correct."
        : latest.draft_missing ? "The server draft was removed. Saving your choices will recreate an unpublished draft with the same article ID."
        : "Independent changes are suggested below. Check each choice. Content, audiences, sources and excerpts stay together.";host.append(introductions);
      const valid=()=>groups.every((group)=>choices[group.id]?.pick);
      let confirmButton;
      groups.forEach((group,index)=>{
        const prior=oldChoices[group.id];let pick="";
        if(prior && variants[prior.pick] && same(prior.value,group.values[prior.pick]))pick=prior.pick;
        else if(!publishedChanged)pick=same(group.values.mine,group.values.latest) || same(group.values.mine,group.values.opened) ? "latest" : same(group.values.latest,group.values.opened) ? "mine" : "";
        else if(latest.published_entry && same(group.values.mine,group.values.latest) && same(group.values.mine,group.values.published))pick="latest";
        if(latest.draft_missing && pick === "latest")pick="";
        if(pick)choices[group.id]={pick,value:clone(group.values[pick])};
        const fieldset=document.createElement("fieldset");fieldset.className="conflict-group";fieldset.dataset.conflictGroup=group.id;
        const legend=document.createElement("legend");legend.textContent=group.label;fieldset.append(legend);
        const columns=document.createElement("div");columns.className="conflict-versions";
        const labels={opened:"When opened",mine:"My edits",latest:latest.dirty ? "Latest saved draft" : "Latest library content · no saved draft",published:"Current published version"};
        ["opened","mine","latest",...(publishedChanged && latest.published_entry ? ["published"] : [])].forEach((name)=>{
          const item=document.createElement("details");item.className="conflict-version";item.open=name === "mine";
          const heading=document.createElement("summary");heading.textContent=labels[name];
          const body=document.createElement("p");body.className="conflict-version-copy";body.textContent=name === "latest" && latest.draft_missing ? "This draft was removed." : comparisonText(group.values[name]);
          item.append(heading,body);columns.append(item);
        });fieldset.append(columns);
        const selection=document.createElement("div");selection.className="conflict-choices";
        ["mine",...(!latest.draft_missing ? ["latest"] : []),...(publishedChanged && latest.published_entry ? ["published"] : [])].forEach((name)=>{
          const label=document.createElement("label"),input=document.createElement("input");input.type="radio";input.name=`conflict-choice-${index}`;input.value=name;input.checked=pick === name;
          const wording=document.createElement("span");wording.textContent={mine:"Use my edits",latest:latest.dirty ? "Use latest draft" : "Use latest library content",published:"Use published version"}[name];
          input.addEventListener("change",()=>{choices[group.id]={pick:name,value:clone(group.values[name])};state.conflict.choices=clone(choices);persistEditingSession();if(confirmButton)confirmButton.disabled=!valid();});
          label.append(input,wording);selection.append(label);
        });fieldset.append(selection);host.append(fieldset);
      });
      state.conflict={latest:clone(latest),choices:clone(choices)};persistEditingSession();
      if(!groups.length){const note=document.createElement("p");note.textContent="The content is the same. Confirm to save it against the current library version.";host.append(note);}
      const pending=decision({title:"Compare before saving",message:"Your editing work is kept. Resolving this comparison saves a draft only; it does not publish it.",choices:[{value:"cancel",label:"Keep editing"},{value:"resolve",label:"Resolve and save draft",primary:true}]});
      $("#decision-diff").append(host);confirmButton=$$("#decision-actions button").find((button)=>button.textContent === "Resolve and save draft");confirmButton.disabled=!valid();
      const answer=await pending;if(answer !== "resolve" || session !== state.session)return false;
      const merged=clone(latest.entry || mine.entry);let sources=clone(latest.sources);
      groups.forEach((group)=>{const chosen=group.values[choices[group.id].pick];group.keys.forEach((key)=>delete merged[key]);Object.assign(merged,clone(chosen.entry));if(group.sources)sources=clone(chosen.sources);});
      merged[state.kind === "link" ? "knowledgeId" : "explanationId"]=state.id;
      if(!editableEntry(merged) || !editableSources(sources))throw new Error("The selected version cannot be safely opened for editing.");
      const beforeApply=captureEditorInputs(),beforeSection=state.section;
      try{state.entry=merged;state.sources=sources;hydrateForm(merged);}
      catch(error){state.entry=clone(beforeApply.entry);state.sources=clone(beforeApply.sources);state.section=beforeSection;hydrateForm(state.entry);state.blocks=clone(beforeApply.blocks);evidenceRows=clone(beforeApply.evidence);renderBlocks();renderSources(state.entry);restoreEditorInputs(beforeApply);renderPreview();throw error;}
      setDirty(true,{schedule:false});mutationLock(true);
      const operationId=crypto.randomUUID();
      const payload={expected_draft_revision:latest.revision,expected_published_revision:latest.published_revision,entry:merged,sources,operation_id:operationId};
      const operation={operationId,id:state.id,kind:state.kind,isNew:false,resolve:true,url:`/api/knowledge/admin/entries/${encodeURIComponent(state.id)}/resolve-conflict`,method:"POST",body:JSON.stringify(payload),submitted:{entry:clone(merged),sources:clone(sources)},inputs:captureEditorInputs(),comparisonChoices:clone(choices)};
      state.conflict=null;state.pendingOperation=operation;persistEditingSession();
      const success=await submitSaveOperation(operation);
      if(success){refs.matchResults.textContent="Draft saved. Check display rules again before publishing.";notice("Comparison saved as a draft. Check matching steps before publishing.");}
      return success;
    }catch(error){if(session === state.session){setConflict();editorError(`The comparison did not complete. Your edits are kept. ${error.message}`);}return false;}
    finally{if(session === state.session){mutationLock(false);renderSaveRecovery();persistEditingSession();}}
  }
  function setError(element, message) { if (!element) return; element.textContent = message || ""; element.hidden = !message; }
  function notice(message, error = false) { refs.toast.textContent = message || ""; refs.toast.className = `toast${error ? " toast-error" : ""}`; refs.toast.hidden = !message; if (message) window.setTimeout(() => { refs.toast.hidden = true; }, 4200); }
  function clearAutoSaveTimer() {
    if (state.autoSaveTimer) window.clearTimeout(state.autoSaveTimer);
    state.autoSaveTimer = null;
  }
  function scheduleAutoSave() {
    clearAutoSaveTimer();
    if (!state.dirty || !state.entry || state.autoSaveInFlight || state.mutation || state.conflict || state.pendingOperation || state.recoveryOffer || state.autoSaveFailed || decisionResolve) return;
    const title = text(refs.form.elements?.title?.value).trim();
    if (state.isNew && !title) return;
    refs.saveState.textContent = /newer changes/i.test(refs.saveState.textContent) ? "Draft saved; newer changes are waiting to save automatically…" : "Waiting to save automatically…";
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
    renderPublication(); draftContext();
    renderSaveRecovery(); persistEditingSession();
    if (state.dirty && options.schedule !== false) scheduleAutoSave();
    if (!state.dirty) clearAutoSaveTimer();
  }
  function statusLabel(status) { return ({active:"Published", "draft changes":"Unpublished changes", draft:"Draft", retired:"Retired", verified_source_link_only:"Original source link only"}[status] || "Status not available"); }
  function detailStatus(result, entry) {
    const raw = result.status || entry.status || entry.publicationState || "draft";
    if (raw === "retired") return "retired";
    const hasPublishedBase = Boolean(result.published_entry);
    if (!hasPublishedBase) return "draft";
    if (result.dirty === true) return "draft changes";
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
    refs.publish.disabled = !state.entry || state.isNew || state.mutation || state.autoSaveInFlight || state.conflict || state.pendingOperation || !(state.dirty || state.hasDraft);
    refs.history.disabled = !state.id || state.isNew || state.mutation;
    refs.retire.disabled = !state.id || state.isNew || !published || state.status !== "active" || state.mutation || state.dirty;
    refs.discard.disabled = !state.entry || state.mutation || state.autoSaveInFlight || state.conflict || state.pendingOperation || !(state.isNew || state.dirty || state.hasDraft);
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
      return (!query || haystack.includes(query)) && (!refs.audience.value || arr(row.audiences).includes(refs.audience.value)) && (!refs.kind.value || row.kind === refs.kind.value) && (!refs.status.value || (refs.status.value === "active" ? ["active", "verified_source_link_only"].includes(row.status) : row.status === refs.status.value));
    });
  }
  function renderList() {
    const rows = filteredRows(); refs.list.replaceChildren(); refs.list.setAttribute("aria-busy", "false");
    refs.count.textContent = `${rows.length} of ${state.rows.length} items`;
    if (!rows.length) { refs.list.innerHTML = state.rows.length ? '<div class="empty-list"><strong>No matching content</strong><span>Try another search or clear the filters.</span></div>' : '<div class="empty-list"><strong>Your library is empty</strong><span>Create an article or add a source link to begin.</span></div>'; return; }
    rows.forEach((row) => {
      const button = document.createElement("button"); button.type = "button"; button.className = `entry-row${entryId(state.entry) === row.id ? " selected" : ""}`; button.dataset.entryId = row.id; button.disabled = state.mutation; button.setAttribute("aria-pressed", String(state.id === row.id));
      button.innerHTML = `<span class="entry-row-kind">${escape(labelKind(row.kind))}</span><strong>${escape(row.title || "Untitled article")}</strong><span class="entry-row-meta">${escape(arr(row.audiences).map(labelAudience).join(" · ") || "No audience selected")} · Updated ${escape(formatListDate(row.updated_at))}</span><span class="entry-row-status${row.dirty ? " dirty" : ""}">${escape(statusLabel(row.status))}${row.dirty && row.status !== "draft changes" ? " · Unpublished changes" : ""}</span>`;
      button.addEventListener("click", () => loadEntry(row.id)); refs.list.append(button);
    });
  }
  async function loadRows({initial = false} = {}) {
    const request = ++state.listSequence;
    setError(refs.listError, ""); $("#retry-library").hidden = true;
    if (!state.rows.length) refs.list.innerHTML = '<div class="list-loading"><span class="loading-line" aria-hidden="true"></span><span>Loading the library…</span></div>';
    refs.list.setAttribute("aria-busy", "true");
    try {
      const result = await api("/api/knowledge/admin/entries");
      if (request !== state.listSequence) return;
      state.rows = arr(result.entries || result); renderList();
      if (initial && !state.id && !state.isNew && !state.recoveryOffer && !state.recoveryProblem && state.rows.length && !window.matchMedia("(max-width: 760px)").matches) {
        await loadEntry((state.rows.find((row) => row.kind === "explanation") || state.rows[0]).id);
      }
    } catch (error) {
      if (request !== state.listSequence) return;
      refs.list.setAttribute("aria-busy", "false"); refs.count.textContent = "Could not refresh";
      setError(refs.listError, `Could not load the library. ${error.message}`); $("#retry-library").hidden = false;
      if (!state.rows.length) refs.list.innerHTML = '<div class="empty-list"><strong>The library is unavailable</strong><span>Your draft is preserved. Try loading again.</span></div>';
    }
  }
  function focusEditorOnMobile() {
    if (!window.matchMedia("(max-width: 760px)").matches) return;
    document.body.classList.add("editor-focused");
    window.scrollTo({top: 0, behavior: "instant"});
  }
  async function loadGlobalSources() {
    const session = state.session;
    try { const result = await api("/api/knowledge/admin/sources"); if (session !== state.session) return; state.availableSources = arr(result.sources); renderSourceEditor(); renderSources(state.entry || {}); }
    catch { if (session !== state.session) return; notice("The source library could not be refreshed. Existing linked sources are preserved.", true); }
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
      return parsed.map((block,index) => `${index+1}. ${types[block.type] || block.type || "Content"}\n${Object.entries(block).filter(([key]) => !["blockId","type","displayOrder"].includes(key)).map(([key,value]) => `${({text:"Text",title:"Title",url:"URL",altText:"Image description",summary:"Short explanation",transcript:"Transcript",audiences:"Audience",sourceIds:"Sources",language:"Language",embedUrl:"Video embed",caption:"Caption"}[key] || key)}: ${Array.isArray(value) ? value.join(", ") : typeof value === "object" ? JSON.stringify(value) : value}`).join("\n")}`).join("\n\n") || "(none)";
    }
    if (field === "audiences" && Array.isArray(parsed)) return parsed.map(labelAudience).join(", ") || "(none)";
    if (field === "sources" && Array.isArray(parsed)) return parsed.map((source) => [source.title || source.sourceId,source.publisherDisplay || source.publisher,source.url,source.sourceLanguage || source.language].filter(Boolean).join(" · ")).join("\n") || "(none)";
    if (field === "conceptKeys" && Array.isArray(parsed)) return parsed.join(", ") || "(none)";
    if (field === "topicTags" && Array.isArray(parsed)) return parsed.join(", ") || "(none)";
    if (field === "matching" && parsed && typeof parsed === "object") {
      const types = {diagnosis:"Condition or diagnosis", test:"Test", procedure:"Procedure", medication:"Medication", care:"Care or recovery", communication:"Care team communication"};
      const activities = arr(parsed.activityTypes).map((item) => types[item] || item);
      const parts = [];
      if (activities.length) parts.push(`Steps: ${activities.join(", ")}`);
      if (arr(parsed.statuses).length) parts.push(`Statuses: ${parsed.statuses.join(", ")}`);
      return [parts.join("; "),JSON.stringify(parsed,null,2)].filter(Boolean).join("\n");
    }
    return typeof parsed === "object" ? "Related content changed" : text(parsed);
  }
  async function canLeaveEditor() {
    if(state.recoveryOffer || state.recoveryProblem){refs.recovery.scrollIntoView({block:"nearest"});notice("Restore or discard this tab’s saved edits first.");return false;}
    if (state.loading) { notice("Wait for the selected article to open."); return false; }
    if (state.mutation) { notice("Wait for the current publication action to finish."); return false; }
    clearAutoSaveTimer();
    if (state.savePromise) await state.savePromise;
    if (!state.dirty && !state.pendingOperation && !state.conflict) return true;
    const answer = await decision({title:"Keep your draft changes?", message:state.pendingOperation ? "A save is not confirmed and may already be stored. Discarding here only removes this tab’s edits; it does not undo a server save." : "You have changes that have not been saved. Saving a draft does not publish it to patients.", choices:[{value:"cancel",label:"Keep editing"},{value:"discard",label:"Discard unsaved changes"},state.conflict ? {value:"compare",label:"Compare latest",primary:true} : {value:"save",label:state.pendingOperation ? "Retry save and continue" : "Save draft and continue",primary:true}]});
    if (answer === "discard") {sourceUnlinks.clear();state.pendingOperation=null;state.conflict=null;state.dirty=false;state.autoSaveFailed=false;if(state.original){state.entry=clone(state.original);state.sources=clone(arr(state.baseline?.sources));hydrateForm(state.entry);setDirty(false);}clearSessionCache();renderSaveRecovery();return true;}
    if (answer === "compare") return await compareLatest() && !state.dirty && !state.conflict;
    if (answer === "save") return await saveEntry() && !state.dirty;
    if (state.dirty && !state.autoSaveFailed) scheduleAutoSave();
    return false;
  }
  async function loadEntry(id, force = false) {
    if (!force && id === state.id) { focusEditorOnMobile(); return; }
    if (!force && !(await canLeaveEditor())) return;
    const request = ++state.loadSequence; const session = ++state.session;
    clearAutoSaveTimer(); setError(refs.formError, "");state.loading=true;refs.form.inert=true;
    refs.title.textContent = "Opening article…"; refs.form.setAttribute("aria-busy", "true"); refs.save.disabled = true;
    try {
      const result = await api(`/api/knowledge/admin/entries/${encodeURIComponent(id)}`);
      if (request !== state.loadSequence || session !== state.session) return;
      checkDetail(result);
      const entry = clone(result.entry || result);
      sourceUnlinks.clear();
      Object.assign(state, {entry, original:clone(entry), id, revision:result.revision ?? result.base_revision ?? 0, kind:result.kind || inferKind(entry), status:detailStatus(result,entry),
        publishedRevision:result.base_published_revision ?? result.published_revision ?? null, publishedVersion:result.published_version || null, publishedEntry:clone(result.published_entry),
        publishedSources:clone(arr(result.published_sources)), hasDraft:result.dirty === true, isNew:false, sources:clone(arr(result.sources || entry.sources || entry._sources)), lastPreview:null, historyRows:[], section:"overview",
        baseline:clone(result),pendingOperation:null,conflict:null,autoSaveFailed:false});
      togglePreview(false, {restoreFocus:false});
      refs.historyList.hidden = true; refs.empty.hidden = true; refs.form.hidden = false;refs.matchResults.textContent="Checks published pathways only. It does not change care records.";
      refs.contentVersion.value = "draft"; hydrateForm(entry); setDirty(false); sectionView(); renderList();
      if(result.dirty && result.base_published_revision !== result.published_revision)setConflict(result);
      await loadGlobalSources();
      if (session !== state.session) return;
      focusEditorOnMobile(); refs.title.focus({preventScroll:true});
    } catch (error) {
      if (session !== state.session) return;
      if (state.preview && previewReturn) previewReturn.session=session;
      refs.title.textContent = state.entry ? entryTitle(state.entry) : "Could not open article";
      editorError(`The article did not open. Your current draft is preserved. ${error.message}`);
    } finally { if (session === state.session) {state.loading=false;refs.form.inert=false;refs.form.setAttribute("aria-busy", "false");renderPublication();renderSaveRecovery();if(state.mutation) mutationLock(true);} }
  }
  async function newEntry(kind = "explanation") {
    if (!(await canLeaveEditor())) return;
    if (typeof kind !== "string") kind = "explanation";
    ++state.session; ++state.loadSequence; clearAutoSaveTimer();
    sourceUnlinks.clear();
    const isLink = kind === "link";
    const common = {version:"0.1.0",body:"",topicTags:[],patientSpecificAdvice:false,status:"draft",audiences:["patient"],conceptKeys:[],supportedEventTypes:[],matching:{priority:50,placement:"activity",activityTypes:[],statuses:[]}};
    const entry = isLink ? {...common,knowledgeId:"",displayTitle:"",sourceId:"",contentMode:"original_publisher_link"} : {...common,explanationId:"",title:"",sourceIds:[],evidence:[],contentMode:"fixed_editorial_explanation",contentBlocks:[]};
    if(isLink) delete entry.status;
    Object.assign(state,{entry,original:null,id:null,revision:null,kind,status:"draft",publishedRevision:null,publishedVersion:null,publishedEntry:null,publishedSources:[],lastPreview:null,isNew:true,hasDraft:false,sources:[],section:"overview",historyRows:[],baseline:null,pendingOperation:null,conflict:null,autoSaveFailed:false});
    togglePreview(false, {restoreFocus:false});
    refs.contentVersion.value = "draft"; refs.historyList.hidden = true;refs.matchResults.textContent="Checks published pathways only. It does not change care records.";hydrateForm(entry);
    refs.empty.hidden = true; refs.form.hidden = false; refs.title.textContent = isLink ? "New source link" : "New article";
    refs.meta.textContent = "Not published. Add a title to begin saving your draft.";
    setDirty(true); sectionView(); renderList(); state.loading=true;refs.form.inert=true;await loadGlobalSources();state.loading=false;refs.form.inert=false;focusEditorOnMobile();refs.form.elements.title.focus();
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
    ["body","language"].forEach((name) => {refs.form.elements[name].closest("label").hidden=state.kind === "link";});
    $("#basic-heading").textContent=state.kind === "link" ? "Source link basics" : "Article basics";
    $("#basic-heading").nextElementSibling.textContent=state.kind === "link" ? "Give the original-source link a clear title. Its language and address come from the linked source." : "Use a title and short explanation that are easy to understand.";
    refs.previewAudience.disabled=state.kind === "link";if(state.kind === "link")refs.previewAudience.value="patient";
    refs.form.elements.placement.closest("label").hidden=state.kind === "link";
    setField("title", entry.title || entry.displayTitle || ""); setField("language", text(entry.language || entry.displayLanguage || "en").split("-")[0]); setField("body", entryBody(entry)); setField("topicTags", arr(entry.topicTags).join(", ")); setField("conceptKeys", arr(entry.conceptKeys).join(", ")); setField("audience", entryAudiences(entry)); renderConceptPicker();
    const matching = entry.matching || {}; setField("activityTypes", matching.activityTypes || []); setField("supportedEventTypes", entry.supportedEventTypes || []); setField("statuses", matching.statuses || []); setField("placement", matching.placement || "activity"); setField("priority", matching.priority ?? 50);
    refs.advanced.value = JSON.stringify(matching, null, 2); state.blocks = clone(arr(entry.contentBlocks)); evidenceRows = clone(arr(entry.evidence)); renderBlocks(); renderSources(entry); renderSourceEditor(); renderPreview(); sectionView(); draftContext();
  }
  const blockFields = new Set(["blockId","type","displayOrder","audiences","text","url","path","title","altText","summary","transcript","caption","embedUrl","sourceIds","language"]);
  function blockById(id) { return state.blocks.find((block) => block.blockId === id); }
  function renderBlocks(focusId = null, focusAction = null) {
    const openness = new Map([...refs.blocks.querySelectorAll("details[data-block-id]")].map((item) => [item.dataset.blockId,item.open]));
    refs.blocks.replaceChildren();
    if (!state.blocks.length) { refs.blocks.innerHTML = '<p class="empty-blocks">No content blocks yet. Start with text explaining the topic.</p>'; return; }
    state.blocks.forEach((block,index) => {
      block.blockId ||= `block-${crypto.randomUUID()}`;
      const id = block.blockId, type = text(block.type || "text"), isText = type === "text";
      const label = {text:"Text",image:"Image",video:"Video",audio:"Audio",document:"Document or source link"}[type] || type;
      const unknown = Object.fromEntries(Object.entries(block).filter(([key]) => !blockFields.has(key)));
      const item = document.createElement("details"); item.className = "content-block"; item.dataset.blockId = id;
      item.open = openness.get(id) ?? true;
      const field = (key,label,value,area=false,help="") => `<label class="field"><span>${label}</span>${area ? `<textarea data-field="${key}" rows="3">${escape(value || "")}</textarea>` : `<input data-field="${key}" value="${escape(value || "")}" type="${["url","embedUrl"].includes(key) ? "url" : "text"}">`}${help ? `<small>${help}</small>` : ""}</label>`;
      item.innerHTML = `<summary class="block-summary"><span class="block-type">${index+1}. ${escape(label)}</span><span>${escape(block.title || (isText ? "Plain-language explanation" : "Media and text alternative"))}</span></summary><div class="block-body"><div class="block-actions"><button type="button" data-action="up" ${index === 0 ? "disabled" : ""}>Move up</button><button type="button" data-action="down" ${index === state.blocks.length-1 ? "disabled" : ""}>Move down</button><button type="button" data-action="remove">Remove block</button></div>${isText ? field("text","Text",block.text,true) : field("url","File or original source URL",block.url || block.path,false,"Use the original page URL or a file in the local media library.")+field("title","Title",block.title)+field("summary","Short text explanation",block.summary,true,"Explain the main point in words. Media must not be the only way to understand it.")+(type === "image" ? field("altText","Image alternative text",block.altText,true,"Describe what the image shows for people who cannot see it.")+field("caption","Visible image caption",block.caption) : ["video","audio"].includes(type) ? field("transcript","Transcript",block.transcript,true,"Keep the full spoken content available as text.") : "")+(type === "video" ? field("embedUrl","Embedded video URL (optional)",block.embedUrl,false,"A fixed https://www.youtube-nocookie.com/embed/VIDEO_ID URL. Leave empty to use an original-page link.") : "")}${field("language","Content language",block.language || state.entry?.language || "en",false,"For example: en, fi or sv.")}<fieldset class="field-checks"><legend>Audience for this block</legend><div class="inline-checks">${["patient","caregiver","professional"].map((audience) => `<label><input data-audience="${audience}" type="checkbox" ${arr(block.audiences || entryAudiences(state.entry)).includes(audience) ? "checked" : ""}><span>${labelAudience(audience)}</span></label>`).join("")}</div></fieldset><label class="field"><span>Sources supporting this block</span><select data-block-sources multiple size="3">${blockSourceOptions(block)}</select><small data-block-source-note>Link article sources in Sources first.</small></label>${Object.keys(unknown).length ? `<details class="block-advanced"><summary>Other preserved fields</summary><p>Additional metadata is preserved separately from these form fields.</p><textarea data-unknown-json rows="5" spellcheck="false">${escape(JSON.stringify(unknown,null,2))}</textarea></details>` : ""}<p class="block-feedback" role="status"></p></div>`;
      const body = item.querySelector(".block-body");
      if (type === "image") {
        const upload = document.createElement("label"); upload.className = "field media-upload";
        upload.innerHTML = '<span>Upload an image</span><input type="file" accept="image/jpeg,image/png,image/gif,image/webp"><small>Uploading replaces this block’s file URL. Alternative text and caption stay separate.</small>';
        body.append(upload); const input = upload.querySelector("input"); input.addEventListener("change", () => { if (input.files?.[0]) uploadMedia(input.files[0],type,id,input); });
      }
      item.querySelectorAll("[data-field]").forEach((field) => field.addEventListener("input", () => {
        const target=blockById(id);if(!target)return;target[field.dataset.field]=field.value;
        if(field.dataset.field === "url") {
          delete target.path;
          if(type === "video" && target.embedUrl) {delete target.embedUrl;item.querySelector('[data-field="embedUrl"]').value="";item.querySelector(".block-feedback").textContent="The previous embedded video was cleared because the source URL changed. Add the new video’s embed URL if needed.";}
        }
        setDirty(true);renderPreview();
      }));
      item.querySelectorAll("[data-audience]").forEach((field) => field.addEventListener("change", () => { blockById(id).audiences = [...item.querySelectorAll("[data-audience]:checked")].map((input) => input.dataset.audience); setDirty(true); renderPreview(); }));
      item.querySelector("[data-block-sources]").addEventListener("change", (event) => { blockById(id).sourceIds = [...event.target.selectedOptions].map((option) => option.value); setDirty(true); refreshBlockSources(); renderPreview(); });
      item.querySelectorAll("[data-action]").forEach((button) => button.addEventListener("click", async () => {
        const position = state.blocks.findIndex((value) => value.blockId === id), action = button.dataset.action, session = state.session;
        if (position < 0) return;
        if (action === "remove") {
          clearAutoSaveTimer();
          const answer = await decision({title:`Remove this ${label.toLowerCase()} block?`,message:"This removes it from the editing draft. The published article stays unchanged until you publish.",choices:[{value:"cancel",label:"Keep block"},{value:"remove",label:"Remove from draft",primary:true}]});
          if (session !== state.session || answer !== "remove") { if (state.dirty) scheduleAutoSave(); return; }
          state.blocks.splice(position,1);
        } else { const other = position + (action === "up" ? -1 : 1); if (other < 0 || other >= state.blocks.length) return; [state.blocks[position],state.blocks[other]] = [state.blocks[other],state.blocks[position]]; }
        state.blocks.forEach((block,index)=>{block.displayOrder=index+1;});setDirty(true); renderBlocks(action === "remove" ? state.blocks[Math.min(position,state.blocks.length-1)]?.blockId : id,action === "remove" ? null : action); renderPreview(); notice(action === "remove" ? "Block removed from the draft." : "Block order updated.");
      }));
      item.querySelectorAll("[data-unknown-json]").forEach((field) => field.addEventListener("input", () => {
        try {
          const parsed = JSON.parse(field.value || "{}");
          if (!parsed || Array.isArray(parsed) || typeof parsed !== "object" || Object.keys(parsed).some((key) => blockFields.has(key))) throw new Error();
          const target = blockById(id); Object.keys(unknown).forEach((key) => delete target[key]); Object.assign(target,parsed); field.removeAttribute("aria-invalid"); setError(refs.formError,""); setDirty(true); renderPreview();
        } catch { field.setAttribute("aria-invalid","true"); setError(refs.formError,"Additional metadata must be a JSON object and cannot replace the block’s form fields."); setDirty(true,{schedule:false}); }
      }));
      refs.blocks.append(item);
    });
    refreshBlockSources();
    if (focusId) { const item = [...refs.blocks.querySelectorAll("[data-block-id]")].find((element) => element.dataset.blockId === focusId); item?.querySelector(focusAction ? `[data-action="${focusAction}"]:not([disabled])` : "summary")?.focus({preventScroll:true}); }
  }
  async function uploadMedia(file,type,id,input) {
    const session = state.session, block = blockById(id), originalUrl = block?.url || block?.path || "";
    const data = new FormData(); data.append("file",file);
    input.disabled = true; const feedback = input.closest(".block-body").querySelector(".block-feedback"); feedback.textContent = "Uploading image…"; setError(refs.formError,"");
    try {
      const response = await fetch("/api/knowledge/admin/media",{method:"POST",body:data}); const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : result.detail?.message || `Upload failed (${response.status})`);
      if (session !== state.session || !blockById(id)) return;
      if (!result.url || !(result.url.startsWith("/knowledge-media/") || /^https:\/\//i.test(result.url))) throw new Error("The service did not return a usable media URL.");
      if (type === "image" && result.media_type && !result.media_type.startsWith("image/")) throw new Error("The uploaded file is not an image.");
      const current = blockById(id);
      if ((current.url || current.path || "") !== originalUrl) { notice("The file was uploaded, but this block’s URL changed meanwhile. Its newer URL has been kept."); return; }
      current.url = result.url; delete current.path; if (!current.title && result.title) current.title = result.title;
      setDirty(true); renderBlocks(id); renderPreview(); notice("Image added to the draft. Patients still see the published article.");
    } catch (error) { if (session === state.session) { feedback.textContent = "Upload failed. Your content is preserved."; setError(refs.formError,`The file was not uploaded: ${error.message}`); } }
    finally { if (input.isConnected) input.disabled = false; }
  }
  function renderSources(entry) {
    refs.sourceEvidence.replaceChildren();
    const sources = state.sources.length ? state.sources : arr(entry.sources || entry._sources); const ids = linkedSourceIds(entry);
    const sourceLine = ids.length ? ids.map((id) => { const source = sources.find((item) => (item.sourceId || item.id) === id); return `<span class="source-chip">${escape(source?.title || id)}</span>`; }).join("") : '<span class="muted">No sources linked</span>';
    refs.sourceEvidence.innerHTML = `<div class="source-selected"><span class="field-caption">Linked sources</span><div class="chips">${sourceLine}</div></div>${state.kind === "link" ? "" : '<p class="helper-note">Link each excerpt to its source and explain what it supports. Keep excerpts from different sources separate.</p>'}`;
    if (state.kind === "link") return;
    if (!evidenceRows.length) refs.sourceEvidence.insertAdjacentHTML("beforeend", '<p class="empty-blocks">No source excerpts added yet.</p>');
    evidenceRows.forEach((row, index) => {
      const item = document.createElement("article"); item.className = "evidence-row";
      const options = [...new Set([...ids, ...(row.sourceId ? [row.sourceId] : [])])].map((id) => `<option value="${escape(id)}" ${row.sourceId === id ? "selected" : ""}>${escape(sourceTitle(id))}${ids.includes(id) ? "" : " · Not linked to this article"}</option>`).join("");
      item.innerHTML = `<div class="evidence-row-heading"><strong>Evidence ${index + 1}</strong><button type="button" data-remove-evidence="${index}">Remove</button></div><label class="field"><span>Source excerpt</span><textarea data-evidence="quote" rows="2">${escape(row.quote || "")}</textarea></label><label class="field"><span>What does this excerpt support?</span><textarea data-evidence="claimSupport" rows="2">${escape(row.claimSupport || "")}</textarea></label><label class="field"><span>Source</span><select data-evidence="sourceId"><option value="">Choose a source…</option>${options}</select></label>`;
      item.querySelectorAll("[data-evidence]").forEach((field) => field.addEventListener(field.tagName === "SELECT" ? "change" : "input", () => {
        evidenceRows[index][field.dataset.evidence] = field.value;
        if (field.dataset.evidence === "sourceId") item.querySelector('[data-evidence-source-note]')?.remove();
        setDirty(true);renderPreview();
      }));
      if (row.sourceId && !ids.includes(row.sourceId)) {
        const warning = document.createElement("p"); warning.className = "source-reference-warning"; warning.dataset.evidenceSourceNote = "";
        warning.textContent = `${sourceTitle(row.sourceId)} · Not linked to this article. The excerpt is kept. Relink its source or choose another linked source.`; item.append(warning);
      }
      item.querySelector("[data-remove-evidence]").addEventListener("click", () => { evidenceRows.splice(index, 1); renderSources(state.entry); setDirty(true); }); refs.sourceEvidence.append(item);
    });
  }
  function renderSourceEditor() {
    refs.sourceEditor.replaceChildren(); refs.sourceLibrary.replaceChildren(new Option("Choose a library source…", ""));
    const referenced = new Set(linkedSourceIds());
    const library = [...state.sources, ...state.availableSources.filter((candidate) => !state.sources.some((source) => (source.sourceId || source.id) === (candidate.sourceId || candidate.id)))];
    [...new Set([...referenced, ...sourceUnlinks.keys()])].forEach((id) => { if (!library.some((source) => (source.sourceId || source.id) === id)) library.push({sourceId:id,title:id}); });
    library.forEach((source) => {
      const id = source.sourceId || source.id; if (!id) return;
      refs.sourceLibrary.append(new Option(`${source.title || id}${referenced.has(id) ? " · Linked" : ""}`, id));
      if (!referenced.has(id)) {
        if (!sourceUnlinks.has(id)) return;
        const item = document.createElement("article"); item.className = "source-edit-card source-unlinked"; item.dataset.sourceId = id;
        const heading = document.createElement("strong"); heading.textContent = source.title || id;
        const copy = document.createElement("p"); copy.textContent = "Not linked to this article. Your text, media and excerpts are kept.";
        const undo = document.createElement("button"); undo.type = "button"; undo.className = "button button-secondary"; undo.dataset.undoUnlink = id;
        undo.textContent = "Undo unlink"; undo.setAttribute("aria-label", `Undo unlink: ${source.title || id}`); undo.addEventListener("click", () => restoreSourceLink(id));
        item.append(heading,copy,undo); refs.sourceEditor.append(item); return;
      }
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
      card.querySelectorAll("[data-source]:not([readonly])").forEach((field) => field.addEventListener("input", () => { const key = field.dataset.source; source[key] = key === "evidenceExcerpts" ? field.value.split(/\n+/).map((line) => line.trim()).filter(Boolean) : field.value; setDirty(true); renderSources(state.entry);renderPreview(); }));
      card.querySelector("[data-unlink]").setAttribute("aria-label", `Unlink source: ${source.title || id}`);
      card.querySelector("[data-unlink]").addEventListener("click", () => unlinkSource(id));
      refs.sourceEditor.append(card);
    });
    if (!refs.sourceEditor.childElementCount) refs.sourceEditor.innerHTML = '<p class="muted">No sources linked. Choose one above or add a new source.</p>';
  }
  function sourceActionAllowed() { return state.entry && !state.loading && !state.mutation && !state.recoveryOffer && !state.recoveryProblem && !decisionResolve; }
  async function unlinkSource(id) {
    if (!sourceActionAllowed()) return;
    const linked = [...linkedSourceIds()], position = linked.indexOf(id), session = state.session;
    if (position < 0) return;
    const excerptCount = evidenceRows.filter((row) => row.sourceId === id).length;
    const blocks = state.blocks.flatMap((block,index) => blockSourceIds(block).includes(id)
      ? [`${index+1}. ${block.title || ({text:"Text",image:"Image",video:"Video",audio:"Audio",document:"Document"}[block.type] || "Content")}`] : []);
    clearAutoSaveTimer();
    const answer = await decision({title:"Unlink this source?", message:`${sourceTitle(id)}\n${excerptCount} source ${excerptCount === 1 ? "excerpt" : "excerpts"}. Supporting blocks: ${blocks.length ? blocks.join("; ") : "None"}.\nOnly this draft’s source link will be removed. Your text, media, excerpts and their references are kept.${state.publishedEntry ? " The published version stays unchanged." : ""}`,choices:[{value:"cancel",label:"Keep linked"},{value:"unlink",label:"Unlink from draft",primary:true}]});
    if (session !== state.session || answer !== "unlink" || !same(linkedSourceIds(), linked)) { scheduleAutoSave(); return; }
    if (state.kind === "link") state.entry.sourceId = "";
    else {
      // 旧块省略来源字段时继承文章关联；显式保存原引用，避免解除时悄悄改变它。
      state.blocks.forEach((block) => { if (!Object.hasOwn(block,"sourceIds")) block.sourceIds = [...linked]; });
      state.entry.sourceIds = linked.filter((sourceId) => sourceId !== id);
    }
    sourceUnlinks.set(id, {position,before:linked.slice(0,position),after:linked.slice(position+1)}); setDirty(true); refreshSourceControls(id,true);
  }
  function applySourceLink(id, source, {isNew=false}={}) {
    if (!state.sources.some((candidate) => (candidate.sourceId || candidate.id) === id) && source) state.sources.push(clone(source));
    if (state.kind === "link") state.entry.sourceId = id;
    else {
      const ids = [...linkedSourceIds()], removal = sourceUnlinks.get(id);
      const next = removal?.after.find((candidate) => ids.includes(candidate)), previous = removal?.before.findLast((candidate) => ids.includes(candidate));
      const position = next ? ids.indexOf(next) : previous ? ids.indexOf(previous)+1 : removal?.position ?? ids.length;
      if (!ids.includes(id)) ids.splice(Math.min(position,ids.length),0,id);
      state.entry.sourceIds = ids;
    }
    sourceUnlinks.delete(id); setDirty(true); refreshSourceControls(id);
    if (isNew) [...refs.sourceEditor.querySelectorAll('[data-source-id]')].find((card) => card.dataset.sourceId === id)?.querySelector('[data-source="title"]')?.focus();
  }
  async function replaceSourceLink(id, source, options) {
    const previous = state.entry.sourceId, session = state.session;
    clearAutoSaveTimer();
    const answer = await decision({title:"Replace the linked source?",message:`This source link can use one source. Replace “${sourceTitle(previous)}” with “${source?.title || (options.isNew ? "New source" : id)}”? Source descriptions and article content are kept.${state.publishedEntry ? " The published version stays unchanged." : ""}`,choices:[{value:"cancel",label:"Keep current source"},{value:"replace",label:"Replace source",primary:true}]});
    if (answer !== "replace" || session !== state.session || state.entry.sourceId !== previous) { scheduleAutoSave(); return; }
    applySourceLink(id,source,options);
  }
  function requestSourceLink(id, source, options = {}) {
    if (!sourceActionAllowed() || !id || !source) return;
    if (linkedSourceIds().includes(id) && state.sources.some((candidate) => (candidate.sourceId || candidate.id) === id)) { sourceUnlinks.delete(id); refreshSourceControls(id); return; }
    if (state.kind === "link" && state.entry.sourceId && state.entry.sourceId !== id) return replaceSourceLink(id,source,options);
    applySourceLink(id,source,options);
  }
  function restoreSourceLink(id) { if (sourceUnlinks.has(id)) requestSourceLink(id,sourceRecord(id) || {sourceId:id,title:id}); }
  function addSource() {
    const id = `source-${crypto.randomUUID().replaceAll("-", "").slice(0, 12)}`;
    requestSourceLink(id,{sourceId:id,title:"",publisherDisplay:"",url:"",sourceLanguage:"",jurisdiction:"",retrievedAt:"",evidenceExcerpts:[]},{isNew:true});
  }
  function linkSource() { const id = refs.sourceLibrary.value; requestSourceLink(id,sourceRecord(id)); }
  function addEvidence() { evidenceRows.push({sourceId:first(linkedSourceIds()),quote:"",claimSupport:""}); renderSources(state.entry); setDirty(true); }
  function formEntry({quiet=false}={}) {
    for (const field of $$("[data-unknown-json]")) {
      try { const parsed = JSON.parse(field.value || "{}"); if (!parsed || Array.isArray(parsed) || typeof parsed !== "object" || Object.keys(parsed).some((key) => blockFields.has(key))) throw new Error(); }
      catch { if(!quiet)editorError("A content block has invalid additional fields. Correct its JSON before saving.",field); return null; }
    }
    let matching; try { matching = JSON.parse(refs.advanced.value || "{}"); if (!matching || typeof matching !== "object" || Array.isArray(matching)) throw new Error(); } catch { if(!quiet)setError(refs.advancedError, "This is not valid JSON. Check it before saving."); return null; }
    if(!quiet)setError(refs.advancedError, "");
    const entry=clone(state.entry || {}),title=text(refs.form.elements.title.value).trim();
    const sameMembers=(left,right)=>JSON.stringify([...new Set(arr(left))].sort())===JSON.stringify([...new Set(arr(right))].sort());
    const arrayField=(existing,name,next=selected(name))=>{
      const baseline=existing === undefined && name === "audience" ? ["patient"] : arr(existing);
      const available=new Set([...refs.form.querySelectorAll(`[name="${name}"]`)].flatMap((field)=>field.tagName === "SELECT" ? [...field.options].map((option)=>option.value) : field.type === "checkbox" ? [field.value] : arr(existing)));
      const displayed=baseline.filter((value)=>available.has(value));
      return sameMembers(displayed,next) ? {changed:false,value:existing} : {changed:true,value:[...arr(existing).filter((value)=>!available.has(value)),...next]};
    };
    const setArray=(target,key,name,next)=>{const value=arrayField(target[key],name,next);if(value.changed)target[key]=value.value;};
    if(state.kind === "link") {if(title !== text(entry.displayTitle))entry.displayTitle=title;}
    else {
      if(title !== text(entry.title))entry.title=title;
      if(refs.form.elements.body.value !== entryBody(entry))entry.body=refs.form.elements.body.value;
      const language=refs.form.elements.language.value,previousLanguage=text(entry.language || entry.displayLanguage || "en").split("-")[0];
      if(language !== previousLanguage) {entry.language=language;entry.displayLanguage=language;}
      setArray(entry,"audiences","audience",[...refs.form.querySelectorAll("input[name=audience]:checked")].map((input)=>input.value));
      if(Object.hasOwn(entry,"contentBlocks") || state.blocks.length)entry.contentBlocks=clone(state.blocks);
      entry.evidence=clone(evidenceRows).filter((item)=>item.quote || item.claimSupport || item.sourceId);
    }
    const tags=selected("topicTags");if(!sameMembers(arr(entry.topicTags),tags))entry.topicTags=tags;
    const concepts=[...new Set([...selected("conceptKeys"),...[...(refs.concepts?.querySelectorAll("input:checked") || [])].map((input)=>input.value)])];
    if(!sameMembers(arr(entry.conceptKeys),concepts))entry.conceptKeys=concepts;
    setArray(entry,"supportedEventTypes","supportedEventTypes");
    const previousMatching=entry.matching || {};
    for(const key of ["activityTypes","statuses"]) {const value=arrayField(previousMatching[key],key);if(value.changed)matching[key]=value.value;}
    const placement=refs.form.elements.placement.value;
    if(placement !== (previousMatching.placement || "activity"))matching.placement=placement;
    const priority=refs.form.elements.priority.value === "" ? previousMatching.priority ?? 50 : Number(refs.form.elements.priority.value);
    if(priority !== (previousMatching.priority ?? 50))matching.priority=priority;
    if(JSON.stringify(matching) !== JSON.stringify(previousMatching) || Object.hasOwn(entry,"matching"))entry.matching=matching;
    return entry;
  }
  function renderPreviewIdentity() {
    const published = refs.contentVersion.value === "published";
    refs.previewVersion.textContent = published ? `Published version ${state.publishedEntry?.version || "—"}`
      : state.conflict ? "Editing draft · Compare before saving"
      : state.pendingOperation ? state.autoSaveInFlight ? "Editing draft · Saving…" : "Editing draft · Save not confirmed"
      : state.isNew ? "New article · Not saved"
      : state.dirty && !formEntryPreview() ? "Editing draft · Correct before saving"
      : state.dirty ? state.autoSaveFailed ? "Editing draft · Not saved" : "Editing draft · Unsaved changes"
      : state.hasDraft ? "Saved draft · Not published" : "Editing copy · No draft changes";
  }
  function renderPreview() {
    const published = refs.contentVersion.value === "published";
    const entry = published ? state.publishedEntry : formEntryPreview();
    const sources = published ? state.publishedSources : state.sources;
    refs.previewKnowledge.replaceChildren();
    renderPreviewIdentity();
    if (!entry) {
      if (published) {
        refs.previewKnowledge.innerHTML = '<p class="preview-muted">This article has no published version yet.</p>';
        refs.previewMatch.textContent = "No published content is available to preview. Your editing draft is preserved.";
      } else {
        const message=document.createElement("p");message.className="preview-muted";
        message.textContent="The current draft cannot be previewed because some JSON is unfinished or invalid. Your edits are kept.";
        const fix=document.createElement("button");fix.type="button";fix.className="button button-secondary";fix.textContent="Back to fix draft";
        fix.addEventListener("click",()=>{
          togglePreview(false,{restoreFocus:false});
          if (!formEntry() && !refs.advancedError.hidden) editorError("Correct the invalid display rules before previewing this draft.",refs.advanced);
        });
        refs.previewKnowledge.append(message,fix);
        refs.previewMatch.textContent="No older content is shown in place of your current editing draft.";
      }
      draftContext();return;
    }
    const audience = refs.previewAudience.value;
    const linked = linkedSourceIds(entry);
    const sourceReferencesIncomplete = !linked.length || linked.some((id) => !sources.some((source) => (source.sourceId || source.id) === id))
      || (state.kind !== "link" && (arr(entry.evidence).some((row) => !linked.includes(row.sourceId))
        || arr(entry.contentBlocks).some((block) => blockSourceIds(block,entry).some((id) => !linked.includes(id)))));
    if (!published && sourceReferencesIncomplete) {
      const warning = document.createElement("p"); warning.className = "source-reference-warning"; warning.setAttribute("role","status");
      warning.textContent = "Source references need updating. This draft cannot be published. Link a source in Sources or update the retained references. Your content is kept.";
      refs.previewKnowledge.append(warning);
    }
    if(state.kind === "link") {
      const source=sources.find((item)=>(item.sourceId || item.id) === entry.sourceId);
      // 已解除的外链不能借旧entry.url／entry.source画出仍有关联的假象。
      const link=source?.url && entry.sourceId ? window.PatientUI?.renderKnowledgeLinkPreview({...entry,url:source.url,source:null,sourceLanguage:source.sourceLanguage,source_language:null},source) : null;
      if(link)refs.previewKnowledge.append(link);else { const note=document.createElement("p");note.className="preview-muted";note.textContent="Link a source with a valid address to preview this original-source link.";refs.previewKnowledge.append(note); }
      refs.previewMatch.textContent="This opens the original source. Check Display rules for matching care steps.";draftContext();return;
    }
    const audiences = entryAudiences(entry);
    const visibleBlocks = arr(entry.contentBlocks).filter((block) => arr(block.audiences || audiences).includes(audience));
    if (!audiences.includes(audience)) {
      refs.previewKnowledge.insertAdjacentHTML("beforeend", `<p class="preview-muted">This version is not shown to ${escape(labelAudience(audience).toLowerCase())}.</p>`);
    } else if (!visibleBlocks.length && (arr(entry.contentBlocks).length || !entryBody(entry))) {
      refs.previewKnowledge.insertAdjacentHTML("beforeend", '<p class="preview-muted">No content is available for this audience. Add a text block for this group before publication.</p>');
    } else if (window.PatientUI?.renderKnowledgePreview) {
      const previewEntry = {...entry, audiences:[audience], contentBlocks:visibleBlocks};
      refs.previewKnowledge.append(window.PatientUI.renderKnowledgePreview(previewEntry, audience, {sources:sources.filter((source) => linked.includes(source.sourceId || source.id))}));
    } else refs.previewKnowledge.textContent = "The patient knowledge component is unavailable. Reload the page to try again.";
    refs.previewMatch.textContent = "Check Display rules for matching care steps.";
    draftContext();
  }
  function formEntryPreview() { try { return formEntry({quiet:true}); } catch { return null; } }
  function applySaveReceipt(result, operation, {stale=false}={}) {
    const unchanged=same(captureEditorInputs(),operation.acknowledgedInputs || operation.inputs);
    const currentEntry=formEntry({quiet:true});
    const savedEntry=clone(result.entry),savedId=entryId(savedEntry);
    const localEntry=unchanged ? savedEntry : currentEntry || clone(state.entry);
    localEntry[state.kind === "link" ? "knowledgeId" : "explanationId"]=savedId;
    Object.assign(state,{entry:localEntry,original:clone(savedEntry),id:savedId,revision:result.revision,baseline:clone(result),
      status:detailStatus(result,savedEntry),publishedRevision:result.base_published_revision ?? result.published_revision,
      publishedVersion:result.published_version || null,publishedEntry:clone(result.published_entry),publishedSources:clone(arr(result.published_sources)),
      hasDraft:result.dirty === true,isNew:false,lastPreview:null,pendingOperation:null,conflict:null,autoSaveFailed:false});
    if(unchanged)state.sources=clone(result.sources);
    setDirty(stale || !unchanged,{schedule:false});
    refs.title.textContent=entryTitle(localEntry);refs.meta.textContent=`${state.id} · Draft revision ${state.revision}`;
    refs.saveState.textContent=stale ? "Saved version is no longer current" : unchanged ? `Draft saved · Revision ${state.revision}` : "Draft saved; newer changes still need saving";
    draftContext();persistEditingSession();
    return unchanged;
  }
  async function saveEntry({automatic = false} = {}) {
    if (state.mutation || state.conflict || state.recoveryOffer || state.recoveryProblem) return false;
    if (state.savePromise) { await state.savePromise; if (!state.dirty) return true; }
    if(state.conflict)return false;
    clearAutoSaveTimer(); state.autoSaveFailed = false;
    let operation=state.pendingOperation;
    // 重试先核对当时已经发送的版本。正在输入的半段JSON不应阻断取回旧收据。
    if(!operation) {
      const entry=formEntry({quiet:automatic});
      if(!entry){
        refs.saveState.textContent="Correct the content before saving";
        if(automatic) setError(refs.formError,"Draft not saved. Finish or correct the JSON before saving.");
        else if(!refs.advancedError.hidden) editorError("Correct the invalid display rules before saving.",refs.advanced);
        renderPreviewIdentity();persistEditingSession();return false;
      }
      if(!text(entry.title || entry.displayTitle).trim()) {
        refs.saveState.textContent="Add a title to save automatically";
        if(!automatic)editorError("Add a title before saving the draft.",refs.form.elements.title);return false;
      }
      const operationId=crypto.randomUUID(),sources=clone(state.sources),id=state.id,isNew=state.isNew;
      const payload=isNew ? {entry,sources,kind:state.kind,operation_id:operationId} : {base_revision:state.revision,base_published_revision:state.publishedRevision,entry,sources,operation_id:operationId};
      operation={operationId,id,kind:state.kind,isNew,resolve:false,url:isNew ? "/api/knowledge/admin/entries" : `/api/knowledge/admin/entries/${encodeURIComponent(id)}`,
        method:isNew ? "POST" : "PUT",body:JSON.stringify(payload),submitted:{entry:clone(entry),sources},inputs:captureEditorInputs()};
      state.pendingOperation=operation;persistEditingSession();
    }
    return submitSaveOperation(operation,{automatic});
  }
  async function submitSaveOperation(operation,{automatic=false}={}) {
    const session=state.session;
    refs.save.disabled = true; refs.saveState.textContent = automatic ? "Saving draft automatically…" : "Saving draft…";
    state.autoSaveInFlight = true; renderPublication();renderSaveRecovery();persistEditingSession();
    const request = (async () => {
      try {
        const result=checkDetail(await api(operation.url,{method:operation.method,body:operation.body}),operation);
        if (session !== state.session) return false;
        if(result.save_receipt.replayed) {
          const unchanged=applySaveReceipt(result,operation,{stale:true});
          operation.confirmedReceipt=clone(result);
          if(unchanged)operation.acknowledgedInputs=captureEditorInputs();
          state.pendingOperation=operation;persistEditingSession();
          const latest=await latestDetail(entryId(result.entry));
          if(session !== state.session)return false;
          if(latest.draft_missing || latest.revision !== result.revision || latest.published_revision !== result.published_revision || !same(latest.entry,result.entry) || !same(latest.sources,result.sources)) {
            applySaveReceipt(result,operation,{stale:true});setConflict(latest);
            setError(refs.formError,"This save succeeded earlier, but the library now has a newer version. Your edits are kept. Select Compare latest.");
            await loadRows();return false;
          }
        }
        applySaveReceipt(result,operation);
        if (operation.resolve) clearSourceUnlinks();
        setError(refs.formError,"");
        if (!automatic) notice("Draft saved. Patient pages still use the published version.");
        await loadRows(); return true;
      } catch (error) {
        if (session !== state.session) return false;
        if(error.status === 409) {
          if(operation.comparisonChoices)state.conflict={choices:clone(operation.comparisonChoices)};
          setConflict();
          setError(refs.formError,`Your edits are kept. ${error.message} Select Compare latest before saving.`);return false;
        }
        const uncertain=!error.status || error.status >= 500 || error.code === "invalid_response";
        if(!uncertain)state.pendingOperation=null;
        state.autoSaveFailed = true; setDirty(true,{schedule:false}); clearAutoSaveTimer();
        refs.saveState.textContent = uncertain ? "Save not confirmed" : "Draft not saved";
        setError(refs.formError, `Your changes are preserved. ${error.message} ${uncertain ? "Select Retry save to check the same request." : "Correct the content, then select Save draft."}`);
        return false;
      } finally {
        if (session === state.session) {
          state.autoSaveInFlight = false; state.savePromise = null; renderPublication();renderSaveRecovery();persistEditingSession();
          if (state.dirty && !state.autoSaveFailed) scheduleAutoSave();
        }
      }
    })();
    state.savePromise = request; return request;
  }
  async function previewMatches() {
    const entry = formEntry(); if (!entry) return null;
    const session = state.session, request = ++state.previewSequence, signature = JSON.stringify({entry,sources:state.sources});
    const isCurrent = () => {
      if(session !== state.session || request !== state.previewSequence) return false;
      const current=formEntryPreview();
      return current !== null && signature === JSON.stringify({entry:current,sources:state.sources});
    };
    refs.matchResults.textContent = "Checking published care steps…";
    try {
      const result = await api("/api/knowledge/admin/preview", {method: "POST", body: JSON.stringify({entry, sources: state.sources, kind: state.kind})});
      if (!isCurrent()) return null;
      const matches = arr(result.matches || result.steps);
      const messages = (values) => arr(values).map((item) => typeof item === "string" ? item : item.message || item.code || "Check this item");
      const issues = messages(result.issues); const warnings = messages(result.warnings);
      const stepCount=matchingStepCount(matches);
      state.lastPreview = {revision: state.revision, signature: JSON.stringify({entry, sources: state.sources}), issueCount: issues.length, matchCount: stepCount};
      const issueHtml = issues.length ? `<div class="preview-issues"><strong>Fix before publishing</strong>${issues.map((item) => `<span>${escape(item)}</span>`).join("")}</div>` : '<div class="preview-clear"><strong>Format checks passed</strong><span>No format issues blocking publication were found. This is not a clinical review.</span></div>';
      const lineHtml = (items, limit = items.length) => items.slice(0, limit).map((match) => `<span class="match-line">${escape(match.patient_name || match.patientId || match.patient_id || "Patient pathway")} · ${escape(match.track || "")} · ${escape(match.step || match.activity_title || match.title || "Related care step")}<small>${escape((arr(match.audiences).length ? arr(match.audiences) : [match.audience || "patient"]).map(labelAudience).join(", "))} · ${escape(match.clinical_time ? window.PathwayFormat.formatDate(match.clinical_time) : "")} ${escape(match.reason || "")}</small></span>`).join("");
      const matchHtml = matches.length
        ? `<strong>This article matches ${stepCount} published care steps · ${placementCount(matches)} audience placements</strong>${lineHtml(matches)}`
        : '<span class="no-match">No published care steps currently match. Publication will not immediately display this article for existing patients.</span>';
      const changes = arr(result.changes);
      const changeLabels = {title:"Title", displayTitle:"Title", body:"Short explanation", contentBlocks:"Text or media", audiences:"Audience", conceptKeys:"Linked concepts", matching:"Placement rules", supportedEventTypes:"Supported care topics", topicTags:"Topic tags", sources:"Sources"};
      const affectedSteps = (items, label) => items.length ? `<details><summary>View ${label} placements (${placementCount(items)})</summary>${lineHtml(items, items.length)}</details>` : `<span>No ${label} placements.</span>`;
      const addedMatches = arr(result.added_matches); const removedMatches = arr(result.removed_matches);
      const diffHtml = `<div class="preview-diff"><strong>Compared with the published version</strong><span>Added: ${placementCount(addedMatches)} audience placements</span>${affectedSteps(addedMatches, "newly matched") }<span>Removed: ${placementCount(removedMatches)} audience placements</span>${affectedSteps(removedMatches, "no longer matched") }${changes.length ? `<details><summary>View ${changes.length} content changes</summary>${changes.map((change) => `<span class="match-line"><b>${escape(changeLabels[change.field] || change.field || "Content")}</b><small>Before: ${escape(changeValueLabel(change.field, change.before))}<br>After: ${escape(changeValueLabel(change.field, change.after))}</small></span>`).join("")}</details>` : "<span>No content or placement rule changes detected.</span>"}</div>`;
      const nonMatches = arr(result.non_matches);
      const nonMatchHtml = nonMatches.length ? `<details class="preview-nonmatches"><summary>View non-matching steps (${nonMatches.length})</summary>${lineHtml(nonMatches)}</details>` : "";
      refs.matchResults.innerHTML = `${issueHtml}${diffHtml}${matchHtml}${nonMatchHtml}${warnings.length ? `<div class="preview-warnings"><strong>Notes</strong>${warnings.map((item) => `<span>${escape(item)}</span>`).join("")}</div>` : ""}`;
      return result;
    } catch (error) {
      if (!isCurrent()) return null;
      state.lastPreview = null;
      refs.matchResults.textContent = `Placement preview is unavailable: ${error.message}`;
      return null;
    }
  }
  function versionDifferences(before,after) {
    const labels = {title:"Title",displayTitle:"Title",body:"Short explanation",contentBlocks:"Text and media",audiences:"Audience",conceptKeys:"Linked concepts",matching:"Display rules",sourceIds:"Sources",sourceId:"Source",status:"Publication status",publicationState:"Publication status"};
    return [...new Set([...Object.keys(before || {}),...Object.keys(after || {})])].filter((key) => !["version","status","publicationState"].includes(key) && JSON.stringify(before?.[key]) !== JSON.stringify(after?.[key])).map((key) => ({label:labels[key] || key,before:changeValueLabel(key,typeof before?.[key] === "object" ? JSON.stringify(before[key]) : text(before?.[key])),after:changeValueLabel(key,typeof after?.[key] === "object" ? JSON.stringify(after[key]) : text(after?.[key]))}));
  }
  async function publishEntry() {
    if (!state.entry || state.isNew || state.mutation || state.conflict || state.pendingOperation) return;
    if (state.savePromise) await state.savePromise;
    if (state.dirty && !(await saveEntry())) return;
    if (state.dirty || !state.id) return;
    const id = state.id, revision = state.revision, publishedRevision = state.publishedRevision;
    mutationLock(true); refs.publish.textContent = "Checking publication…";
    try {
      const result = await previewMatches();
      if (!result) { notice("Placement preview did not complete. Your draft is preserved.",true); return; }
      if (arr(result.issues).length) { sectionView("rules",true); editorError("Resolve the issues in the placement preview before publishing."); return; }
      const signature = JSON.stringify({entry:formEntry(),sources:state.sources});
      if (!state.lastPreview || state.lastPreview.revision !== revision || state.lastPreview.signature !== signature) { notice("The draft changed after preview. Check matching steps again.",true); return; }
      const differences = arr(result.changes).map((change) => ({label:({title:"Title",displayTitle:"Title",body:"Short explanation",contentBlocks:"Text and media",audiences:"Audience",conceptKeys:"Linked concepts",matching:"Display rules",sources:"Sources"}[change.field] || change.field),before:changeValueLabel(change.field,change.before),after:changeValueLabel(change.field,change.after)}));
      const answer = await decision({title:"Publish this draft?",message:`This information will be available alongside ${matchingStepCount(result.matches)} currently published care steps.\nAdded audience placements: ${placementCount(result.added_matches)}; removed audience placements: ${placementCount(result.removed_matches)}.\nThis changes general information only. It does not change a patient’s treatment or care plan.`,differences,choices:[{value:"cancel",label:"Keep as draft"},{value:"publish",label:"Publish for patients",primary:true}]});
      if (answer !== "publish") return;
      refs.publish.textContent = "Publishing…";
      await api(`/api/knowledge/admin/entries/${encodeURIComponent(id)}/publish`,{method:"POST",body:JSON.stringify({base_revision:revision,base_published_revision:publishedRevision})});
      clearSourceUnlinks();
      await loadEntry(id,true); await loadRows(); sectionView("publication");
      notice("Published. Patients now see the new health information.");
    } catch (error) { if(error.status === 409)setConflict();editorError(`Publication did not complete. Your draft is preserved. ${error.message}${error.status === 409 ? " Select Compare latest before continuing." : ""}`); }
    finally { refs.publish.textContent = "Publish"; mutationLock(false); }
  }
  async function loadHistory() {
    if (!state.id) return;
    const id=state.id, session=state.session;
    sectionView("publication"); refs.historyList.hidden=false; refs.historyList.innerHTML='<p class="muted">Loading publication history…</p>';
    try {
      const result=await api(`/api/knowledge/admin/entries/${encodeURIComponent(id)}/history`);
      if (session !== state.session) return;
      const rows=arr(result.history); state.historyRows=rows; refs.historyList.replaceChildren();
      if (!rows.length) { refs.historyList.innerHTML='<p class="muted">No published versions yet.</p>'; return; }
      const heading=document.createElement("h4");heading.textContent="Published versions";refs.historyList.append(heading);
      rows.forEach((row) => {
        const item=document.createElement("article");item.className="history-row";
        const copy=document.createElement("div");copy.className="history-copy";
        const title=document.createElement("strong");title.textContent=entryTitle(row.entry);
        const meta=document.createElement("span");
        const date=window.PathwayFormat.formatSystemTime(row.published_at,{includeYear:true,prefix:"",suffix:" (Finland time)"});
        meta.textContent=[date,row.version ? `Version ${row.version}` : "",row.note].filter(Boolean).join(" · ");copy.append(title,meta);item.append(copy);
        const status=document.createElement("span");status.className="history-current";status.textContent=row.is_current ? row.status === "retired" ? "Current version · Retired" : "Current published version" : row.status === "retired" ? "Earlier retired version" : "Previously published";item.append(status);
        if (!row.is_current) { const review=document.createElement("button");review.type="button";review.className="button button-secondary";review.textContent="Compare and restore";review.addEventListener("click",() => restoreVersion(row));item.append(review); }
        refs.historyList.append(item);
      });
    } catch(error) { if(session === state.session) refs.historyList.innerHTML=`<p class="inline-error">Could not load publication history: ${escape(error.message)}</p>`; }
  }
  async function restoreVersion(row) {
    if (state.mutation) return;
    if (state.savePromise) await state.savePromise;
    if(state.dirty || state.status === "draft changes") { notice("This article has unpublished changes. Resolve them before restoring an older version.",true);return; }
    const id=state.id,publishedRevision=state.publishedRevision;
    mutationLock(true);
    try {
      const differences=versionDifferences(state.publishedEntry,row.entry);
      if (JSON.stringify(state.publishedSources) !== JSON.stringify(row.sources)) differences.push({label:"Sources",before:changeValueLabel("sources",JSON.stringify(state.publishedSources)),after:changeValueLabel("sources",JSON.stringify(row.sources || []))});
      const restoringRetired=row.status === "retired";
      const answer=await decision({title:restoringRetired ? "Restore a retired version?" : "Restore this published version?",message:`This creates a new publication using the selected earlier content and its original sources. Existing history is preserved.\n${restoringRetired ? "This earlier version was retired. Restoring it keeps the article hidden from patients." : "Patients will see the restored content."}`,differences,choices:[{value:"cancel",label:"Keep current version"},{value:"restore",label:restoringRetired ? "Restore retired version" : "Restore and publish",primary:true}]});
      if(answer !== "restore") return;
      await api(`/api/knowledge/admin/entries/${encodeURIComponent(id)}/restore`,{method:"POST",body:JSON.stringify({snapshot_id:row.snapshot_id,base_published_revision:publishedRevision})});
      await loadEntry(id,true);await loadHistory();await loadRows();notice(restoringRetired ? "Retired version restored. This article remains hidden from patients." : "Restored as a new publication. Patients see the restored content.");
    }catch(error){editorError(`The version was not restored. Current content is preserved. ${error.message}`);}
    finally{mutationLock(false);}
  }
  async function retireEntry() {
    if(state.mutation) return;
    if(state.savePromise) await state.savePromise;
    if(!state.id || state.dirty || state.status !== "active") {notice("Publish or resolve unpublished changes before retiring this article.",true);return;}
    const id=state.id,revision=state.revision,publishedRevision=state.publishedRevision;
    mutationLock(true);
    try{
      const result=await previewMatches();
      if(!result || arr(result.issues).length) {editorError("Could not check the current article’s placement. No retirement was made.");return;}
      const answer=await decision({title:"Retire this article?",message:`This removes the article from ${matchingStepCount(result.matches)} currently matching patient care steps.\nExisting published versions and medical care records are preserved.`,choices:[{value:"cancel",label:"Keep published"},{value:"retire",label:"Retire article",primary:true}]});
      if(answer !== "retire") return;
      await api(`/api/knowledge/admin/entries/${encodeURIComponent(id)}/retire`,{method:"POST",body:JSON.stringify({base_revision:revision,base_published_revision:publishedRevision})});
      await loadEntry(id,true);await loadHistory();await loadRows();notice("Retired. Patients no longer see this article. Its history is preserved.");
    }catch(error){editorError(`The article was not retired. Current content is preserved. ${error.message}`);}
    finally{mutationLock(false);}
  }
  function updatePreviewSize() {
    const mobile=$('[data-viewport="mobile"]').getAttribute("aria-pressed") === "true";
    $("#patient-preview").classList.toggle("preview-mobile",mobile);document.body.classList.toggle("preview-phone",state.preview && mobile);
    $("#preview-size-note").textContent=mobile ? "Patient content at an actual 390 px width. On narrower screens, scroll this preview sideways." : "Content fits the available space.";
  }
  async function discardDraft() {
    if (state.mutation) return;
    clearAutoSaveTimer();if(state.savePromise) await state.savePromise;
    const id=state.id,isNew=state.isNew,revision=state.revision;
    mutationLock(true);
    try {
      const answer=await decision({title:state.publishedEntry ? "Discard these draft changes?" : "Discard this unpublished draft?",message:state.publishedEntry ? "The editing draft and unsaved changes will be removed. The current published version and publication history stay unchanged." : "This article has not been published. Its draft and unsaved changes will be removed.",choices:[{value:"cancel",label:"Keep draft"},{value:"discard",label:"Discard draft",primary:true}]});
      if(answer !== "discard") return;
      let result=null;
      if(!isNew) result=await api(`/api/knowledge/admin/entries/${encodeURIComponent(id)}/draft`,{method:"DELETE",body:JSON.stringify({base_revision:revision})});
      clearSourceUnlinks();
      state.dirty=false;
      if(result?.entry) await loadEntry(id,true);
      else {
        ++state.session;Object.assign(state,{entry:null,original:null,id:null,revision:null,isNew:false,dirty:false,hasDraft:false,publishedEntry:null,publishedSources:[],status:"draft",lastPreview:null,blocks:[],sources:[],baseline:null,pendingOperation:null,conflict:null,autoSaveFailed:false});
        refs.form.hidden=true;refs.empty.hidden=false;refs.title.textContent="Select an article to begin";refs.meta.textContent="Each article keeps its sources and version history.";refs.saveState.textContent="No changes";refs.save.disabled=true;refs.historyList.hidden=true;togglePreview(false);document.body.classList.remove("editor-focused");
      }
      clearSessionCache();renderSaveRecovery();
      await loadRows();notice("Draft discarded. Published patient information is unchanged.");
    } catch(error) {editorError(`The draft was not discarded. Your content is preserved. ${error.message}`);}
    finally {mutationLock(false);if(state.dirty && !state.autoSaveFailed) scheduleAutoSave();}
  }
  function togglePreview(show=!state.preview,{restoreFocus=true}={}) {
    show=Boolean(show);
    if(show && (!state.entry || state.loading || state.mutation)) return;
    const changed=show !== state.preview;
    if(show && changed) previewReturn={session:state.session,section:state.section,focus:document.activeElement,x:window.scrollX,y:window.scrollY};
    const returning=!show ? previewReturn : null;
    state.preview=show;refs.preview.hidden=!show;refs.previewToggle.hidden=show;
    refs.previewToggle.setAttribute("aria-pressed",String(show));
    document.body.classList.toggle("preview-open",show);
    if(!show && returning?.session === state.session && restoreFocus) state.section=returning.section;
    updatePreviewSize();sectionView();
    if(show) {
      renderPreview();
      if(changed) {refs.previewHeading.focus({preventScroll:true});refs.preview.scrollIntoView({block:"start",behavior:"instant"});}
    } else {
      previewReturn=null;
      if(changed && restoreFocus && returning?.session === state.session) {
        const target=returning.focus?.isConnected && !returning.focus.closest("[hidden]") && !returning.focus.disabled ? returning.focus : refs.previewToggle;
        target.focus({preventScroll:true});window.scrollTo({left:returning.x,top:returning.y,behavior:"instant"});
      }
    }
  }
  function addBlock() {
    const type=refs.blockType.value;const block={blockId:`block-${crypto.randomUUID()}`,type,displayOrder:Math.max(0,...state.blocks.map((block,index)=>Number(block.displayOrder) || index+1))+1,audiences:[...refs.form.querySelectorAll("input[name=audience]:checked")].map((input) => input.value)};
    if(type === "text") block.text="";else block.url="";state.blocks.push(block);setDirty(true);renderBlocks(block.blockId);renderPreview();
  }
  refs.advanced.addEventListener("input", () => { try { const value = JSON.parse(refs.advanced.value || "{}"); if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error(); setError(refs.advancedError, ""); setDirty(true); renderPreview(); } catch { setError(refs.advancedError, "This is not valid JSON. Check it before saving."); setDirty(true); } });
  refs.concepts?.addEventListener("change", () => { const known = new Set(state.concepts.map((concept) => concept.key)); const custom = selected("conceptKeys").filter((key) => !known.has(key)); const checked = [...refs.concepts.querySelectorAll("input:checked")].map((input) => input.value); refs.form.elements.conceptKeys.value = [...new Set([...custom, ...checked])].join(", "); setDirty(true); renderPreview(); });
  refs.conceptSearch?.addEventListener("input", renderConceptPicker);
  refs.search.addEventListener("input",renderList);[refs.audience,refs.kind,refs.status].forEach((field) => field.addEventListener("change",renderList));
  $("#clear-filters").addEventListener("click",() => {refs.search.value="";refs.audience.value="";refs.kind.value="";refs.status.value="";renderList();refs.search.focus();});
  $("#retry-library").addEventListener("click",() => loadRows());
  $$('[data-section]').forEach((button) => button.addEventListener("click",() => sectionView(button.dataset.section,true)));
  $("#new-entry").addEventListener("click",() => newEntry());$("#empty-new-entry").addEventListener("click",() => newEntry());
  refs.save.addEventListener("click",() => saveEntry());refs.previewToggle.addEventListener("click",() => togglePreview());
  refs.compare.addEventListener("click",compareLatest);refs.restore.addEventListener("click",restoreCachedEdits);refs.discardRecovery.addEventListener("click",discardCachedEdits);
  $("#mobile-hide-preview").addEventListener("click",() => togglePreview(false));$("#add-block").addEventListener("click",addBlock);
  $("#add-source").addEventListener("click",addSource);$("#link-source").addEventListener("click",linkSource);$("#add-evidence").addEventListener("click",addEvidence);
  $("#run-match-preview").addEventListener("click",previewMatches);refs.previewAudience.addEventListener("change",renderPreview);refs.contentVersion.addEventListener("change",renderPreview);
  refs.form.addEventListener("submit",(event) => {event.preventDefault();saveEntry();});
  const formChanged=(event) => {
    if(event.target.closest("#content-blocks, #source-record-editor, #source-evidence") || event.target.matches("#advanced-json, #concept-search, #preview-audience, #preview-content-version")) return;
    event.target.removeAttribute("aria-invalid");setDirty(true);renderPreview();
    if(event.target.name === "conceptKeys") renderConceptPicker();
  };
  refs.form.addEventListener("input",formChanged);
  refs.form.addEventListener("change",(event) => {if(event.target.tagName === "SELECT" || ["checkbox","radio"].includes(event.target.type)) formChanged(event);});
  $$("[data-viewport]").forEach((button) => button.addEventListener("click",() => { $$("[data-viewport]").forEach((item) => item.setAttribute("aria-pressed",String(item === button)));updatePreviewSize();}));
  $("#mobile-back-to-list").addEventListener("click",async () => {if(!(await canLeaveEditor())) return;document.body.classList.remove("editor-focused");window.scrollTo({top:0,behavior:"instant"});refs.search.focus({preventScroll:true});});
  window.matchMedia("(max-width: 760px)").addEventListener("change", (event) => {
    if (event.matches && (state.id || state.isNew || state.recoveryOffer || state.recoveryProblem)) focusEditorOnMobile();
    else document.body.classList.remove("editor-focused");
  });
  $("#new-link-entry")?.addEventListener("click", () => newEntry("link"));
  refs.publish.addEventListener("click", publishEntry); refs.history.addEventListener("click", loadHistory); refs.retire.addEventListener("click", retireEntry);
  refs.discard.addEventListener("click",discardDraft);
  window.addEventListener("beforeunload", (event) => { persistEditingSession();if (state.dirty || state.pendingOperation || state.conflict || state.autoSaveInFlight || state.mutation) { event.preventDefault(); event.returnValue = ""; } });
  inspectRecovery();loadConcepts(); loadRows({initial:true});
})();
