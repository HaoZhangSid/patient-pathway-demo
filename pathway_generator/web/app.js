"use strict";

const pathname = window.location.pathname;
const previewQuery = new URLSearchParams(window.location.search);
const patientPageNames = new Set(["care", "history", "contact", "reports", "appointments", "profile", "updates"]);
const patientPathParts = pathname.split("/").filter(Boolean);
const playbackRequested = (pathname.startsWith("/patient/") && patientPathParts[2] === "playback")
  || pathname.startsWith("/clinician/playback/");
// Open the complete patient journey by default. Saved publication snapshots
// remain available when the URL explicitly asks for mode=published.
const playbackKindFromQuery = previewQuery.get("mode") === "published" ? "published" : "source";
const previewProposalId = previewQuery.get("preview_proposal");
const previewRequested = Boolean(previewProposalId) && pathname.startsWith("/patient/");
const previewAllowed = (() => { try { return previewRequested && window.parent !== window && window.parent.location.origin === window.location.origin && ["/", "/clinician"].includes(window.parent.location.pathname); } catch { return false; } })();
let clinicianPreviewSnapshot = null;
const role = pathname === "/patient" || pathname.startsWith("/patient/") ? "patient" : "clinician";
const routePatientId = (() => {
  const prefix = role === "patient" ? "/patient/" : "/clinician/playback/";
  if (!playbackRequested || !pathname.startsWith(prefix)) {
    if (role !== "patient" || !pathname.startsWith("/patient/")) return null;
    try { return decodeURIComponent(pathname.slice("/patient/".length).split("/")[0]) || null; }
    catch { return null; }
  }
  try { return decodeURIComponent(pathname.slice(prefix.length).split("/")[0]) || null; }
  catch { return null; }
})();
const patientPageFromPath = (() => {
  if (role !== "patient") return "home";
  const pathPage = playbackRequested ? patientPathParts[3] : patientPathParts[2];
  if (patientPageNames.has(pathPage)) return pathPage;
  const queryPage = previewQuery.get("section");
  return patientPageNames.has(queryPage) ? queryPage : "home";
})();
const state = { cases: [], recordTrials: [], recordImports: [], selectedCase: null, patientId: routePatientId, patientPage: patientPageFromPath, view: null, sources: [], notifications: {patient_id:routePatientId,status:"unavailable",items:[],unread_count:null,error:null,publication_ref:null}, activeTrack: null, role, review: null, reviewError: null, busy: false, loadToken: 0, job: null, returnFocus: null, lastPublishedVersion: null, lastKnowledgeVersion: null, lastContactRequestVersion: null, pollTimer: null, pollInProgress: false, importFilename: "", importFileReading: false, playbackMode: playbackRequested, playbackReadOnly: playbackRequested, playbackKind: playbackKindFromQuery, playbackManifest: null, playbackCounts: null, playbackStep: 0, playbackMeta: null, playbackPeerConnected: false, playbackPeerSyncing: false, playbackSyncRequested: false, playbackTransitioning: false, playbackHistoryBound: false, playbackVisibleChange: null, playbackRenderSnapshot: null, changeBranch: null };
Object.assign(state, { demo: null, demoReady: false, demoError: null, demoChoices: {}, demoChoiceError: null, demoPollInProgress: false, demoSubmitting: false, simulationEntryHint: "" });
let playbackChannel = null;
let playbackSyncTimer = null;
// Only a patient window opened explicitly by this controller may follow it.
// Standalone review links never join the old patient-wide broadcast channel.
const playbackSyncSession = playbackRequested
  ? previewQuery.get("review_session") || (role === "clinician" ? window.crypto?.randomUUID?.() || `review-${Date.now()}-${Math.random().toString(36).slice(2)}` : null)
  : null;

function playbackSyncStatusText() {
  if (typeof BroadcastChannel === "undefined") return "Automatic syncing is unavailable in this browser. Use the patient view shown below.";
  if (state.playbackPeerConnected) return "Patient view connected. Step changes here will appear there.";
  if (state.playbackPeerSyncing) return "Patient view is syncing to this review.";
  return "Patient view not connected yet. Open it from this page to start syncing.";
}

function updatePlaybackSyncStatus() {
  const status = document.querySelector(".playback-sync-status");
  if (!status) return;
  status.classList.toggle("is-connected", state.playbackPeerConnected);
  status.classList.toggle("is-loading", !state.playbackPeerConnected && state.playbackPeerSyncing);
  status.textContent = playbackSyncStatusText();
}
const $ = (id) => document.getElementById(id);
const sharedElementIds = ["page-title", "page-meta", "refresh-button", "job-panel", "job-title", "job-message", "job-progress", "notice", "notice-text", "dismiss-notice", "live-status", "pathway-content", "playback-review-shell", "record-version", "detail-dialog", "drawer-title", "drawer-eyebrow", "drawer-body", "drawer-heading", "drawer-back", "close-drawer"];
const clinicianElementIds = ["workspace-patient-name", "workspace-review-state", "demo-controls", "service-footer", "case-select", "case-description", "delivery-label", "delivery-count", "delivery-fill", "advance-button", "sequence-progress", "import-button", "scenario-select", "scenario-button", "reset-button", "service-dot", "service-status", "other-view-link", "sources-button", "source-count", "confirmation-dialog", "confirmation-title", "confirmation-message", "confirmation-cancel", "confirmation-confirm", "demo-run-summary", "demo-run-name", "demo-run-status", "scenario-help", "history-import-help", "workflow-switcher", "open-simulation-button", "simulation-status", "open-replay-button", "replay-status", "change-branch-controls", "change-branch-select", "change-branch-button", "change-branch-help", "change-branch-status", "change-branch-patient-link"];
const elements = Object.fromEntries([...sharedElementIds, ...(role === "patient" ? [] : clinicianElementIds)].map((id) => [id, $(id)]));
let confirmationReturnFocus = null;

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

function playbackPatientUrl(step = state.playbackStep) {
  if (!state.patientId) return "/patient";
  const query = new URLSearchParams({step: String(step)});
  query.set("mode", state.playbackKind || "source");
  if (state.playbackManifest?.playback_id) query.set("playback_id", state.playbackManifest.playback_id);
  if (state.patientPage !== "home") query.set("section", state.patientPage);
  if (state.role === "clinician" && playbackSyncSession) query.set("review_session", playbackSyncSession);
  return `/patient/${encodeURIComponent(state.patientId)}/playback?${query.toString()}`;
}

function patientPageUrl(page = "home") {
  if (!state.patientId || page === "home") return state.patientId ? `/patient/${encodeURIComponent(state.patientId)}` : "/patient";
  return `/patient/${encodeURIComponent(state.patientId)}/${page}`;
}

function playbackClinicianUrl(step = state.playbackStep, kind = state.playbackKind) {
  if (!state.patientId) return "/clinician";
  const query = new URLSearchParams({step: String(step)});
  query.set("mode", kind || "published");
  if (state.playbackManifest?.playback_id) query.set("playback_id", state.playbackManifest.playback_id);
  return `/clinician/playback/${encodeURIComponent(state.patientId)}?${query.toString()}`;
}

function hasPublishedJourneyForCurrentPatient() {
  const view = state.view;
  return Boolean(state.patientId && view?.patient_id === state.patientId
    && Number.isInteger(view.version) && view.version >= 0
    && state.journeyResetContext?.patientId !== state.patientId);
}

function pauseJourneyEntryForReset() {
  state.journeyResetContext = {patientId: state.patientId, version: state.view?.version,
    publicationId: state.view?.publication_id};
  // 重置前发出的读取已经过时，不能在清空期间重新开放旧过程。
  state.loadToken += 1;
  state.refreshingPatient = null;
  updateWorkflowSwitcher();
}

function updateWorkflowSwitcher() {
  if (state.role !== "clinician" || !elements["workflow-switcher"]) return;
  const replay = elements["open-replay-button"];
  const status = elements["replay-status"];
  const simulation = elements["open-simulation-button"];
  const simulationStatus = elements["simulation-status"];
  if (state.playbackMode) {
    elements["workflow-switcher"].hidden = true;
    return;
  }
  elements["workflow-switcher"].hidden = false;
  if (simulation) simulation.disabled = !state.selectedCase || !state.patientId || state.busy;
  if (simulationStatus) {
    simulationStatus.textContent = !state.selectedCase || !state.patientId ? "Choose a patient to open the controls."
      : state.busy ? "An operation is in progress. Please wait."
        : state.demo?.mode === "historical_import" ? "Complete history imported. Restarting requires confirmation."
          : "Generate → review → publish";
  }
  if (!replay || !status) return;
  if (!hasPublishedJourneyForCurrentPatient()) {
    replay.removeAttribute("href");
    replay.setAttribute("aria-disabled", "true");
    replay.tabIndex = -1;
    status.textContent = !state.patientId ? "Choose a patient to review."
      : state.journeyResetContext?.patientId === state.patientId
        ? state.busy ? "Restarting this pathway. Review is paused."
          : "Refresh to confirm the pathway after restarting."
        : state.refreshingPatient === state.patientId && !state.view ? "Opening this patient’s published pathway…"
          : state.view?.patient_id === state.patientId && state.view.version === null
            ? "Publish an update to make journey review available."
            : "Published pathway unavailable. Refresh to try again.";
    return;
  }
  replay.href = `/patient/${encodeURIComponent(state.patientId)}/playback?step=0`;
  replay.removeAttribute("aria-disabled");
  replay.tabIndex = 0;
  status.textContent = "Read-only · from approved records";
}

function playbackPublishedLabel(value) {
  const formatted = window.PathwayFormat.formatSystemTime(value, {includeYear: true, prefix: ""});
  return formatted === "Time not recorded" ? "Date not recorded" : formatted;
}

function playbackPageFromLocation() {
  const pathPage = window.location.pathname.split("/").filter(Boolean)[3];
  const queryPage = new URLSearchParams(window.location.search).get("section");
  const legacy = {"#patient-contact": "contact", "#patient-journey": "history", "#patient-records": "history"}[window.location.hash];
  return patientPageNames.has(pathPage) ? pathPage : patientPageNames.has(queryPage) ? queryPage : legacy || "home";
}

function invalidPlaybackLink(message) {
  return Object.assign(new Error(message), {invalidReviewLink: true});
}

function updatePlaybackUrl(step, {push = false} = {}) {
  const query = new URLSearchParams(window.location.search);
  query.set("step", String(step));
  query.set("mode", state.playbackKind || "source");
  if (state.playbackManifest?.playback_id) query.set("playback_id", state.playbackManifest.playback_id);
  if (state.patientPage !== "home") query.set("section", state.patientPage); else query.delete("section");
  if (state.role === "clinician" && playbackSyncSession) query.set("review_session", playbackSyncSession);
  const url = `${window.location.pathname}?${query.toString()}`;
  (push ? window.history.pushState : window.history.replaceState).call(window.history, null, "", url);
}

function setupPlaybackChannel() {
  if (!state.playbackMode || !state.patientId || !playbackSyncSession || playbackChannel || typeof BroadcastChannel === "undefined") return;
  playbackChannel = new BroadcastChannel(`pathway-playback:${state.patientId}:${playbackSyncSession}`);
  playbackChannel.addEventListener("message", async (event) => {
    const data = event.data || {};
    if (data.patient_id !== state.patientId) return;
    if (state.role === "clinician" && data.type === "patient_ready") {
      if (state.playbackTransitioning || !state.playbackManifest) {
        state.playbackPeerConnected = false;
        state.playbackPeerSyncing = Boolean(playbackSyncSession);
        updatePlaybackSyncStatus();
        return;
      }
      const readyStep = Number(data.step);
      const aligned = data.mode === state.playbackKind
        && data.playback_id === state.playbackManifest.playback_id
        && Number.isInteger(readyStep) && readyStep === state.playbackStep;
      state.playbackPeerConnected = aligned;
      state.playbackPeerSyncing = !aligned;
      updatePlaybackSyncStatus();
      // A linked patient page may load an older URL after the controller changed mode or step.
      broadcastPlaybackStep();
      return;
    }
    if (state.role !== "patient" || data.type !== "controller_step"
      || !["source", "published"].includes(data.mode) || !data.playback_id) return;
    const step = Number(data.step);
    if (!Number.isInteger(step) || step < 0) return;
    const aligned = state.playbackKind === data.mode && state.playbackManifest?.playback_id === data.playback_id
      && step === state.playbackStep && !state.playbackTransitioning;
    if (aligned) {
      state.playbackPeerConnected = true;
      state.playbackPeerSyncing = false;
      if (playbackSyncTimer) { window.clearInterval(playbackSyncTimer); playbackSyncTimer = null; }
      return;
    }
    state.playbackPeerConnected = false;
    state.playbackPeerSyncing = true;
    if (playbackSyncTimer) { window.clearInterval(playbackSyncTimer); playbackSyncTimer = null; }
    state.playbackSyncRequested = false;
    const synced = await refreshPlayback({step, kind: data.mode, expectedId: data.playback_id, announce: true});
    if (!synced && !state.playbackPeerConnected) {
      state.playbackSyncRequested = false;
      requestPlaybackSync();
    }
  });
}

function broadcastPlaybackStep() {
  if (state.role !== "clinician" || !playbackChannel || !state.playbackManifest) return;
  playbackChannel.postMessage({
    type: "controller_step",
    patient_id: state.patientId,
    playback_id: state.playbackManifest.playback_id,
    mode: state.playbackKind,
    step: state.playbackStep,
  });
}

function requestPlaybackSync() {
  if (state.role !== "patient" || state.playbackSyncRequested || !playbackChannel || !state.playbackManifest) return;
  state.playbackSyncRequested = true;
  const sendReady = () => playbackChannel?.postMessage({
    type: "patient_ready",
    patient_id: state.patientId,
    playback_id: state.playbackManifest?.playback_id,
    mode: state.playbackKind,
    step: state.playbackStep,
  });
  sendReady();
  if (!playbackSyncTimer) playbackSyncTimer = window.setInterval(() => {
    if (state.playbackPeerConnected || !state.playbackManifest) {
      window.clearInterval(playbackSyncTimer);
      playbackSyncTimer = null;
      return;
    }
    sendReady();
  }, 1500);
}

function askConfirmation({ title, message, confirmLabel }) {
  if (state.role === "patient") return Promise.resolve(false);
  const dialog = elements["confirmation-dialog"];
  if (dialog.open || typeof dialog.showModal !== "function") return Promise.resolve(false);
  elements["confirmation-title"].textContent = title;
  elements["confirmation-message"].textContent = message;
  elements["confirmation-confirm"].textContent = confirmLabel;
  dialog.returnValue = "";
  confirmationReturnFocus = document.activeElement;
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      const accepted = dialog.returnValue === "confirm";
      const returnFocus = confirmationReturnFocus;
      confirmationReturnFocus = null;
      dialog.returnValue = "";
      returnFocus?.focus();
      resolve(accepted);
    }, { once: true });
    dialog.showModal();
    elements["confirmation-cancel"].focus();
  });
}

function textValue(value, fallback = "") {
  if (value === null || value === undefined || value === "") return fallback;
  if (typeof value === "object") return textValue(value.text || value.title || value.label || value.name || value.stage, fallback);
  return String(value);
}

function human(value) {
  return textValue(value).replace(/[_-]+/g, " ").replace(/^\w/, (letter) => letter.toUpperCase());
}

function list(value) { return Array.isArray(value) ? value : []; }
function canonicalPatient() { return textValue(state.selectedCase?.patient_id || state.selectedCase?.patientId); }
function careStories() { return [...state.cases, ...state.recordTrials, ...state.recordImports]; }
function isImportedStory() { return state.selectedCase?._record_kind === "import"; }
function isRecordTrial() { return state.selectedCase?._record_kind === "trial"; }
function usesDemoState() { return state.role !== "patient" && state.cases.some((item) => item.id === state.selectedCase?.id); }
function receivesSourceRecords(demo = state.demo) { return demo?.queue_unit === "source_record"; }
function demoRecordWord(demo = state.demo) { return receivesSourceRecords(demo) ? "Record" : "Update"; }
function demoEndpoint() { return `/api/cases/${encodeURIComponent(state.selectedCase.id)}/demo-state?patient_id=${encodeURIComponent(state.patientId)}`; }
function clearDemoState() { state.demo = null; state.demoReady = false; state.demoError = null; state.demoChoiceError = null; state.simulationEntryHint = ""; elements["job-panel"].hidden = true; }
function confirmedScenarioCatalog(demo = state.demo) {
  const catalog = demo?.scenario_catalog;
  if (!catalog || catalog.version !== "demo-scenario-catalog-1" || catalog.case_id !== demo.case_id
      || typeof catalog.signature !== "string" || !catalog.signature || catalog.queue_unit !== "source_record"
      || typeof catalog.queue_version !== "string" || !catalog.queue_version || !Array.isArray(catalog.options)
      || !catalog.options.length) return null;
  const ids = new Set();
  for (const option of catalog.options) {
    if (!option.id || typeof option.title !== "string" || !option.title || ids.has(option.id)
        || !Number.isInteger(option.baseline_prefix) || option.baseline_prefix < 0
        || !Number.isInteger(option.total) || option.total < option.baseline_prefix
        || option.queue_unit !== catalog.queue_unit || option.queue_version !== catalog.queue_version
        || (option.change_step !== null && option.change_step !== option.baseline_prefix + 1)
        || (option.change_step !== null && option.change_step > option.total)
        || typeof option.can_continue !== "boolean" || typeof option.requires_reset !== "boolean") return null;
    ids.add(option.id);
  }
  return catalog;
}
function caseScenarios() {
  return usesDemoState() ? list(confirmedScenarioCatalog()?.options) : list(state.selectedCase?.scenarios);
}
function acceptDemoState(demo, caseId = state.selectedCase?.id, patient = state.patientId) {
  if (demo?.case_id !== caseId || demo?.patient_id !== patient || !confirmedScenarioCatalog(demo)) {
    throw new Error("The current demo options could not be confirmed. Refresh before starting or changing this demo.");
  }
  state.demo = demo;
  state.demoReady = true;
  state.demoError = null;
  renderScenarioOptions();
}
function demoName(demo = state.demo) {
  if (demo?.mode === "historical_import") return "Complete baseline history import";
  if (demo?.mode === "baseline") return "Full care journey";
  if (demo?.scenario_id) return human(list(confirmedScenarioCatalog(demo)?.options).find((item) => item.id === demo.scenario_id)?.title || demo.scenario_id);
  return demo?.status === "unknown" ? "Earlier demo — identity not confirmed" : "Not started";
}
function sameDemoChoice(scenario = selectedScenario()) {
  return Boolean(scenario && state.demo?.run_id && (state.demo.scenario_id === scenario.id || (state.demo.mode === "baseline" && scenario.id.endsWith("-sequential"))));
}
function syncDemoChoice() {
  if (!usesDemoState()) return;
  const scenarios = caseScenarios();
  if (!confirmedScenarioCatalog()) { elements["scenario-select"].value = ""; return; }
  const draft = state.demoChoices[state.selectedCase.id];
  if (Object.prototype.hasOwnProperty.call(state.demoChoices, state.selectedCase.id) && draft === "") {
    state.demoChoiceError = null;
    elements["scenario-select"].value = "";
    return;
  }
  if (Object.prototype.hasOwnProperty.call(state.demoChoices, state.selectedCase.id)
      && !scenarios.some((item) => item.id === draft)) {
    state.demoChoiceError = "The previously selected demo is no longer available. Choose a demo from the current options.";
    elements["scenario-select"].value = "";
    return;
  }
  state.demoChoiceError = null;
  const current = state.demo?.scenario_id || (state.demo?.mode === "baseline" ? scenarios.find((item) => item.id.endsWith("-sequential"))?.id : null);
  const choice = scenarios.find((item) => item.id === draft) || scenarios.find((item) => item.id === current) || scenarios.find((item) => item.id.endsWith("-sequential"));
  elements["scenario-select"].value = choice?.id || "";
}
// Patient pages ask for the same activity many times while they are being drawn.
// Keep one flattened list and an ID index for the current view.  A new pathway
// object (live refresh or playback step) automatically invalidates the cache;
// repainting another page over the same view does not walk every track again.
let activityIndexView = null;
let activityIndexList = [];
let activityIndexById = new Map();
function activityIndex() {
  const view = state.view;
  if (view === activityIndexView) return;
  activityIndexView = view;
  activityIndexList = list(view?.tracks).flatMap((track) => list(track.activities));
  activityIndexById = new Map();
  activityIndexList.forEach((activity) => {
    if (activity?.id && !activityIndexById.has(activity.id)) activityIndexById.set(activity.id, activity);
  });
}
function activeActivities() { activityIndex(); return activityIndexList; }
function findActivity(id) { activityIndex(); return activityIndexById.get(id); }

function selectedScenario() {
  const id = elements["scenario-select"]?.value;
  return caseScenarios().find((scenario) => scenario.id === id) || null;
}

function scenarioPrefix(scenario = selectedScenario()) {
  const value = Number(scenario?.baseline_prefix);
  return Number.isInteger(value) && value > 0 ? value : 0;
}

function scenarioOptionLabel(scenario) {
  const title = human(scenario.title || scenario.id);
  const prefix = scenarioPrefix(scenario);
  if (!prefix || scenario.id?.endsWith("-sequential")) return title;
  return `${title} · change after ${prefix} earlier records`;
}

function renderScenarioOptions() {
  const catalog = usesDemoState() ? confirmedScenarioCatalog() : null;
  const signature = usesDemoState() ? `${state.selectedCase.id}:${catalog?.signature || "unconfirmed"}`
    : JSON.stringify(caseScenarios());
  if (elements["scenario-select"].dataset.catalogSignature === signature) {
    if (usesDemoState()) syncDemoChoice();
    return;
  }
  elements["scenario-select"].dataset.catalogSignature = signature;
  elements["scenario-select"].replaceChildren();
  const placeholder = node("option", "", usesDemoState() && !confirmedScenarioCatalog()
    ? "Checking current demo options…" : "Select a story sequence…");
  placeholder.value = "";
  elements["scenario-select"].append(placeholder);
  caseScenarios().forEach((scenario) => {
    const option = node("option", "", scenarioOptionLabel(scenario));
    option.value = scenario.id;
    elements["scenario-select"].append(option);
  });
  const defaultSequence = caseScenarios().find((scenario) => scenario.id?.endsWith("-sequential"));
  if (usesDemoState()) syncDemoChoice();
  else if (defaultSequence) elements["scenario-select"].value = defaultSequence.id;
  renderChangeBranchOptions();
}

function renderChangeBranchOptions() {
  const select = elements["change-branch-select"];
  if (!select) return;
  const options = list(confirmedScenarioCatalog()?.options).filter((item) => item.kind === "care_arrangement_change");
  const selected = select.value;
  select.replaceChildren(node("option", "", options.length ? "Choose a reschedule example…" : "No reschedule example available"));
  select.firstElementChild.value = "";
  options.forEach((item) => {
    const option = node("option", "", human(item.title || item.id));
    option.value = item.id;
    select.append(option);
  });
  if (options.some((item) => item.id === selected)) select.value = selected;
  else if (options.length === 1) select.value = options[0].id;
  if (!state.changeBranch) elements["change-branch-status"].textContent = "";
}

function hasNextDelivery() {
  if (usesDemoState()) return state.demoReady && Boolean(state.demo?.actions?.advance);
  if (state.view?.status === "partial") return true;
  if (isImportedStory()) return true;
  if (isRecordTrial()) {
    const progress = state.selectedCase.progress || state.view?.record_context || {};
    return Number(progress.completed || 0) < Number(progress.total || state.selectedCase.delivery_count || 0);
  }
  const progress = state.view?.scenario_progress;
  if (progress) return Number(progress.completed || 0) < Number(progress.total || 0);
  const baseline = state.view?.delivery_progress;
  return !baseline || Number(baseline.completed || 0) < Number(baseline.total || 0);
}

function formatDate(value, compact = false) {
  return window.PathwayFormat.formatDate(textValue(value), compact);
}

function formatSystemMetadataTime(value) {
  return window.PathwayFormat.formatSystemTime(value, {style:"readable",prefix:""});
}

async function api(path, options = {}) {
  if (state.playbackReadOnly && options.method && options.method !== "GET") {
    throw new Error("Playback is read-only. No care-team request was sent.");
  }
  if (previewRequested) {
    if (!previewAllowed || (options.method && options.method !== "GET")) throw new Error("Preview only — this action cannot be sent to the care team.");
    const patientPrefix = `/api/patients/${encodeURIComponent(routePatientId)}/`;
    if (path === `${patientPrefix}contacts`) return clinicianPreviewSnapshot?.contacts || {routes:[],urgent_contacts:[],requests:[]};
    if (path === `${patientPrefix}published-sources`) return {sources:clinicianPreviewSnapshot?.sources || []};
    if (path === `${patientPrefix}pathway?audience=patient`) return clinicianPreviewSnapshot?.pathway;
    if (!path.startsWith(`${patientPrefix}review/preview?`) && !path.startsWith("/api/knowledge/") && !path.startsWith("/api/patient-explanations")) throw new Error("This preview is bound to the selected patient and saved proposal.");
  }
  let response;
  try {
    response = await fetch(path, { ...options, headers: { Accept: "application/json", ...(options.body ? { "Content-Type": "application/json" } : {}), ...(options.headers || {}) } });
  } catch {
    throw new Error("The generator server could not be reached. Check that it is running, then refresh the patient record before trying again.");
  }
  let payload;
  try { payload = await response.json(); } catch { payload = {}; }
  if (!response.ok) {
    const detail = payload.detail || payload.error || payload.message;
    const message = typeof detail === "string" ? detail : detail?.message;
    throw new Error(message || `The request could not be completed (${response.status}). Try again or check the generator server.`);
  }
  return payload;
}

function notice(message, error = false) {
  elements.notice.querySelector(".playback-recovery")?.remove();
  elements.notice.hidden = !message;
  elements.notice.classList.toggle("error", error);
  elements["notice-text"].textContent = message || "";
  if (error) elements.notice.setAttribute("role", "alert"); else elements.notice.setAttribute("role", "status");
}

function announce(message) { elements["live-status"].textContent = message; }

function applyRoleChrome() {
  document.body.dataset.role = state.role;
  const clinician = state.role === "clinician";
  const patient = state.role === "patient";
  document.body.dataset.presentation = patient ? "patient" : "clinician";
  document.querySelector(".app-shell")?.classList.toggle("clinician-mode", clinician);
  document.querySelector(".app-shell")?.classList.toggle("patient-mode", patient);
  const brand = document.querySelector(".brand");
  if (brand) brand.href = clinician ? "/clinician"
    : state.patientId ? `/patient/${encodeURIComponent(state.patientId)}` : "/patient";
  if (state.playbackMode && clinician) {
    elements["demo-controls"].hidden = true;
    elements["workflow-switcher"].hidden = true;
    elements["service-footer"].hidden = true;
    elements["other-view-link"].hidden = !state.patientId;
    elements["other-view-link"].textContent = "Open patient playback";
    elements["other-view-link"].href = state.patientId ? playbackPatientUrl() : "/patient";
    elements["page-title"].textContent = "Pathway playback";
    elements["page-meta"].textContent = state.playbackKind === "source"
      ? "Read-only reconstruction for development review"
      : "Read-only review of published patient information";
    if (elements["workspace-patient-name"]) elements["workspace-patient-name"].textContent = state.patientId || "Published pathway";
    if (elements["workspace-review-state"]) elements["workspace-review-state"].textContent = "Playback does not change the care record";
    return;
  }
  if (state.role === "patient") return;
  elements["demo-controls"].hidden = !clinician;
  elements["workflow-switcher"].hidden = false;
  elements["service-footer"].hidden = !clinician;
  elements["other-view-link"].hidden = !state.patientId;
  elements["other-view-link"].textContent = "Open patient view";
  elements["other-view-link"].href = state.patientId ? `/patient/${encodeURIComponent(state.patientId)}` : "/patient";
  elements["reset-button"].textContent = "Reset this case";
}

function updateControls() {
  if (state.role === "patient") {
    elements["refresh-button"].disabled = !state.patientId || state.busy || Boolean(state.refreshingPatient);
    return;
  }
  updateClinicianControls();
}

function updateClinicianControls() {
  const hasCase = Boolean(state.selectedCase);
  const changeBranch = Boolean(state.changeBranch);
  const available = hasCase && !state.busy;
  const pendingReview = Boolean(reviewProposal() || state.view?.review_pending);
  elements["case-select"].disabled = state.busy || !careStories().length;
  elements["advance-button"].disabled = !available || !hasNextDelivery() || pendingReview;
  if (state.role === "clinician") elements["advance-button"].textContent = isImportedStory() ? "Prepare another patient update →" : "Generate next patient update →";
  elements["import-button"].disabled = !available || pendingReview || isImportedStory();
  elements["import-button"].hidden = isImportedStory() || changeBranch;
  document.getElementById("record-import-controls").hidden = changeBranch;
  elements["scenario-select"].disabled = !available || pendingReview || !caseScenarios().length;
  elements["scenario-button"].disabled = !available || pendingReview || !elements["scenario-select"].value;
  const extraRecord = isImportedStory() || isRecordTrial();
  elements["scenario-select"].hidden = extraRecord;
  elements["scenario-button"].hidden = extraRecord;
  elements["scenario-select"].previousElementSibling.hidden = extraRecord;
  elements["scenario-help"].hidden = extraRecord;
  const scenarioControls = elements["scenario-select"].closest("details");
  scenarioControls.hidden = isImportedStory() || changeBranch;
  elements["change-branch-controls"].hidden = changeBranch || isImportedStory() || isRecordTrial();
  const branchReady = available && state.demoReady && !state.demo?.requires_restart
    && !["generating", "unknown"].includes(state.demo?.status) && !state.demo?.active_job;
  elements["change-branch-select"].disabled = !branchReady
    || !list(confirmedScenarioCatalog()?.options).some((item) => item.kind === "care_arrangement_change");
  elements["change-branch-button"].disabled = !branchReady || !elements["change-branch-select"].value;
  elements["change-branch-patient-link"].hidden = !changeBranch;
  if (changeBranch) {
    elements["change-branch-patient-link"].href = `/patient/${encodeURIComponent(state.patientId)}`;
    elements["change-branch-patient-link"].textContent = "Open branch patient page";
    elements["change-branch-status"].textContent = "Separate preview. Publishing here does not change the original patient pathway.";
  }
  scenarioControls.querySelector("summary").textContent = isRecordTrial() ? "Import all source records" : "Replay a prepared scenario or import full history";
  elements["history-import-help"].textContent = isRecordTrial() ? "Import all source records in this example for review."
    : "Or import the complete baseline history in one go. This does not use the selected change demo.";
  elements["import-button"].textContent = isRecordTrial() ? "Import all source records" : "Import baseline history";
  elements["reset-button"].disabled = !available || !state.patientId;
  elements["reset-button"].hidden = changeBranch;
  elements["refresh-button"].disabled = !available;
  elements["sources-button"].disabled = !state.patientId || state.busy;
  elements["source-count"].textContent = String(state.sources.length);
  const emptyStart = document.getElementById("empty-start-button");
  if (emptyStart) emptyStart.disabled = !available;
  if (usesDemoState()) {
    const demo = state.demo;
    const confirmed = available && state.demoReady && !state.refreshingPatient;
    const generating = demo?.status === "generating";
    const reviewLocked = pendingReview || Boolean(state.reviewError);
    elements["advance-button"].disabled = !confirmed || reviewLocked || !demo?.actions?.advance;
    elements["advance-button"].textContent = changeBranch ? demo?.status === "empty" ? "Receive reschedule record →"
      : ["failed", "interrupted"].includes(demo?.status) ? "Retry reschedule record →"
        : demo?.status === "complete" ? "Change record received" : "Receive reschedule record →"
      : demo?.requires_restart ? "Restart step-by-step simulation"
      : ["failed", "interrupted"].includes(demo?.status) ? "Retry generating this update →"
        : demo?.status === "empty" ? "Start the care journey →" : demo?.status === "complete" ? "This simulation is complete"
          : "Generate next patient update →";
    elements["scenario-select"].disabled = !confirmed || reviewLocked || !demo?.actions?.start;
    const same = sameDemoChoice();
    elements["scenario-button"].disabled = !confirmed || reviewLocked || !demo?.actions?.start || !selectedScenario() || (same && demo.status !== "complete" && !demo.requires_restart);
  elements["scenario-button"].textContent = same ? demo.requires_restart ? "Restart step-by-step simulation" : demo.status === "complete" ? "Replay this simulation" : "This simulation is running" : selectedScenario()?.requires_reset ? "Start step-by-step simulation" : "Start selected scenario";
    elements["import-button"].disabled = !confirmed || reviewLocked || !demo?.actions?.import;
    elements["reset-button"].disabled = !confirmed || !demo?.actions?.reset;
    elements["case-select"].disabled = state.busy || !careStories().length;
    elements["refresh-button"].disabled = !available || Boolean(state.refreshingPatient);
    if (emptyStart) emptyStart.disabled = elements["advance-button"].disabled;
    if (generating && demo.active_job && !state.busy) displayJob(demo.active_job);
  }
  updateMeter();
  updateRecordImportControls();
  if (elements["workspace-patient-name"]) elements["workspace-patient-name"].textContent = state.changeBranch
    ? `${state.selectedCase?.name || "Patient"} · Change preview` : state.selectedCase?.name || "No patient selected";
  if (elements["workspace-review-state"]) elements["workspace-review-state"].textContent = state.changeBranch
    ? state.busy ? "Separate preview update in progress" : pendingReview ? "Change waiting for review" : "Original pathway is unchanged"
    : state.busy ? "Update in progress" : state.reviewError ? "Review unavailable" : pendingReview ? "Update waiting for review" : "No update waiting";
  document.querySelectorAll(".review-actions button, .review-edit-save").forEach((control) => { control.disabled = state.busy || Boolean(state.reviewOperationError?.conflict); });
  document.querySelectorAll(".review-scope-option button").forEach((control) => { control.disabled = state.busy || Boolean(state.refreshingPatient); });
  document.querySelectorAll(".review-edit-save").forEach((control) => { control.disabled = control.disabled || control.closest("form")?.querySelector(".review-draft-state")?.dataset.dirty !== "true"; });
  document.querySelectorAll(".review-edit-form").forEach((form) => {
    form.querySelectorAll(".review-edit-discard, .review-edit-rebase").forEach((control) => { control.disabled = state.busy || (control.classList.contains("review-edit-discard") && form.querySelector(".review-draft-state")?.dataset.dirty !== "true"); });
    if (form.dataset.conflict === "true") form.querySelector(".review-edit-save").disabled = true;
  });
  const publish = document.querySelector(".review-actions .button-confirm");
  if (publish) publish.disabled = publish.disabled || !state.previewReady || Boolean(state.scopeReviewBlockReason);
  updateWorkflowSwitcher();
}

function updateMeter() {
  if (state.role === "patient") return;
  elements["demo-run-summary"].hidden = !usesDemoState();
  if (usesDemoState()) { renderDemoMeter(); return; }
  const total = Number(state.selectedCase?.delivery_count || 0);
  const progress = isRecordTrial() ? state.selectedCase.progress || state.view?.record_context || {}
    : state.view?.scenario_progress || state.view?.delivery_progress || state.view?.ingestion_progress || {};
  const recorded = progress.completed ?? progress.received ?? state.view?.delivery_count ?? state.view?.received_deliveries;
  const denominator = progress.total || total;
  const historicalImport = state.view?.last_update?.mode === "historical_import";
  if (isImportedStory()) {
    elements["delivery-label"].textContent = "Source records received";
    elements["delivery-count"].textContent = String(state.sources.length);
    elements["delivery-fill"].style.width = "0%";
    elements["sequence-progress"].textContent = reviewProposal() || state.view?.review_pending
      ? "Review and publish this update before adding another record."
      : "Add another original record to update this patient's pathway.";
    return;
  }
  elements["delivery-label"].textContent = recorded !== undefined
    ? historicalImport ? "Care updates included" : "Care updates received"
    : "Care updates";
  elements["delivery-count"].textContent = recorded !== undefined ? `${recorded} / ${denominator}` : `${total} in this story`;
  elements["delivery-fill"].style.width = recorded !== undefined && denominator > 0 ? `${Math.min(100, Math.max(0, Number(recorded) / denominator * 100))}%` : "0%";
  if (state.view?.scenario_progress) {
    elements["sequence-progress"].textContent = state.view.scenario_progress.complete
      ? "This sequence is complete. Start it again to replay from the beginning."
      : `Update ${state.view.scenario_progress.completed} of ${state.view.scenario_progress.total}. Generate one patient update at a time.`;
  } else if (recorded !== undefined && denominator > 0) {
    if (historicalImport) {
      elements["sequence-progress"].textContent = "The complete record was imported. Start over to replay its updates one at a time.";
    } else if (Number(recorded) >= denominator) {
      elements["sequence-progress"].textContent = "All care updates in this story have arrived. Import the complete record for a fresh comparison.";
    } else {
      elements["sequence-progress"].textContent = "Each care update creates a proposal. The patient pathway changes after care-team review.";
    }
  } else {
    const selected = selectedScenario();
    const prefix = scenarioPrefix(selected);
    elements["sequence-progress"].textContent = selected && prefix
      ? `This option reaches its change after ${prefix} earlier updates. Start from the beginning and receive one update at a time; the change begins at update ${prefix + 1}.`
      : "Choose a story sequence, or generate the next patient update one at a time.";
  }
  if (isRecordTrial()) {
    elements["sequence-progress"].textContent = reviewProposal() || state.view?.review_pending
      ? "Review and publish this update before entering the next record."
      : Number(recorded || 0) >= denominator && denominator > 0
        ? "All source records have arrived. The complete record can also be imported for comparison."
        : state.selectedCase.next_record_title
          ? `Next record: ${state.selectedCase.next_record_title}. Generate the next patient update to read it.`
          : "Generate one patient update at a time, then review and publish it.";
  }
}

function renderDemoMeter() {
  const demo = state.demo;
  const progress = demo?.progress || {};
  const received = Number(progress.received || 0);
  const total = Number(progress.total || 0);
  const recordWord = demoRecordWord(demo);
  const records = receivesSourceRecords(demo);
  const historyImport = demo?.mode === "historical_import";
  const receipt = demo?.last_receipt;
  const unconfirmed = !state.demoReady;
  const processing = state.demoSubmitting || demo?.status === "generating";
  elements["demo-run-name"].textContent = demoName();
  if (state.changeBranch) {
    elements["demo-run-name"].textContent = state.changeBranch.scenario_title || "Reschedule an appointment";
    elements["demo-run-summary"].classList.toggle("demo-state-warning", !state.demoReady || ["failed", "interrupted", "unknown"].includes(demo?.status));
    elements["delivery-label"].textContent = "Change records received";
    elements["delivery-count"].textContent = demo?.status === "unknown" ? "Not confirmed" : `${received} / ${total || 1}`;
    elements["delivery-fill"].style.width = received ? "100%" : "0%";
    elements["demo-run-status"].textContent = !state.demoReady ? "Checking this change branch…"
      : (reviewProposal() || state.view?.review_pending) ? "The changed appointment is ready for review. The branch patient page still shows its starting version."
        : processing ? "Reading the reschedule record. The original patient pathway is unchanged."
          : demo?.status === "complete" ? "The reschedule record has been processed. Review or open the branch patient page."
            : ["failed", "interrupted"].includes(demo?.status) ? "The original patient pathway is unchanged. Retry this reschedule record."
              : "This preview starts from the current published page. The original stays unchanged.";
    elements["sequence-progress"].textContent = "One prepared reschedule record will be received, reviewed and published in this separate patient preview.";
    return;
  }
  elements["demo-run-summary"].classList.toggle("demo-state-warning", unconfirmed || demo?.requires_restart || ["failed", "interrupted", "unknown"].includes(demo?.status));
  elements["delivery-label"].textContent = historyImport ? "Baseline records in this import" : records ? "Source records received" : "Earlier update batches received";
  elements["delivery-count"].textContent = demo?.status === "unknown" ? "Not confirmed"
    : historyImport && Number.isInteger(progress.source_count) ? String(progress.source_count)
      : demo ? `${received} / ${total}` : "—";
  elements["delivery-fill"].style.width = demo && total > 0 ? `${Math.min(100, received / total * 100)}%` : "0%";
  let status;
  if (unconfirmed) status = state.demoError ? "Current progress could not be confirmed. Refresh before continuing. Last known information is kept here." : "Checking the current demo and progress…";
  else if (state.demoSubmitting && demo.status !== "generating") status = "Generating the patient update. Please wait; the position below is the last confirmed progress.";
  else if (demo.status === "empty") status = "No records received. Start the full care journey, or choose another demo below.";
  else if (demo.status === "unknown") status = "Earlier records are kept, but their demo cannot be identified. Reset this case explicitly to start a new demo.";
  else if (demo.status === "generating") status = historyImport ? "Reading the baseline history. You can refresh this page; this import will be kept."
    : `Processing ${recordWord.toLowerCase()} ${progress.inflight_step || received + 1} of ${total}. You can refresh this page; your position will be kept.`;
  else if (demo.status === "awaiting_review") status = demo.review?.kind === "scope" || ((reviewProposal()?.view || state.review?.proposed)?.scope_review?.id
    && (reviewProposal()?.view || state.review?.proposed).scope_review.id !== state.view?.scope_review?.id)
    ? "Instruction context is ready for review. No new record was received and the demo progress has not changed."
    : demo.review?.kind === "wording" || (state.review?.proposed?.wording_review && state.review.proposed.wording_review.id !== state.view?.wording_review?.id)
    ? "Clearer patient wording is ready for review. No new record was received and the demo progress has not changed."
    : historyImport ? "The baseline history is ready for review. It has not been shared with the patient."
    : `${recordWord} ${demo.review?.step || received} of ${total} is ready for review. The patient has not seen these changes. Review them before continuing.`;
  else if (demo.requires_restart) status = "This earlier simulation is kept. Restart it explicitly below to generate one patient update at a time. The patient page stays available until you restart.";
  else if (["failed", "interrupted"].includes(demo.status)) status = `${recordWord} ${progress.inflight_step || received + 1} of ${total} ${demo.status === "interrupted" ? "was interrupted" : "could not be completed"}. These changes have not been published. Retry the same ${recordWord.toLowerCase()}.`;
  else if (receipt?.outcome === "duplicate" && receipt.step === received) status = `${recordWord} ${received} was already received. No new review or publication was needed. ${demo.status === "complete" ? "All records in this demo have arrived." : "Continue with the next record."}`;
  else if (demo.review?.status === "rejected") status = `${recordWord} ${demo.review.step || received} was not published. The patient keeps the earlier pathway. ${demo.status === "complete" ? "All records in this demo have been received." : "Continue with the next record."}`;
  else if (receipt?.outcome === "no_visible_change") status = `${recordWord} ${received} was received without a new review proposal or publication. The patient pathway is unchanged. ${demo.status === "complete" ? "All records in this demo have arrived." : "Continue with the next record."}`;
  else if (demo.status === "complete") status = historyImport ? "The baseline history has been received. No review is waiting. The patient sees only what you published."
    : `All ${total} records have been received. No review is waiting. The patient sees only what you published.`;
  else status = `${recordWord} ${demo.review?.step || received} of ${total} has been published. Generate the next patient update to continue.`;
  elements["demo-run-status"].textContent = status;
  const changeStep = progress.change_step;
  const changeSteps = list(progress.change_steps).filter((item) => Number.isInteger(item.step));
  const changesNote = changeSteps.length > 1 ? `Change records: ${changeSteps.map((item) => `${item.step}${item.label ? ` — ${item.label}` : ""}`).join("; ")}.` : "";
  elements["sequence-progress"].textContent = unconfirmed ? "Progress must be confirmed before any demo can be changed."
    : processing ? "Wait for the current update. The demo and position are saved on the server."
    : demo?.requires_restart ? "Earlier progress is counted in batches. Starting again switches this demo to individual records; it clears this case's current demo after confirmation."
      : changeStep ? changesNote || (received < changeStep ? `The first change record arrives at ${recordWord.toLowerCase()} ${changeStep}. Receive the earlier records first.`
        : `The change sequence starts at ${recordWord.toLowerCase()} ${changeStep}. Check each record before sharing its changes.`)
        : historyImport ? "Full-history import is separate from the step-by-step demo."
          : demo?.status === "complete" ? "Every source record in this journey has arrived."
            : "Generate one patient update, review its changes, then continue. Some records only confirm information already shown.";
  const selected = selectedScenario();
  const option = selected;
  const currentHelp = unconfirmed ? "Refresh to confirm this demo's current position first."
    : processing ? "This update is being received. Wait for it to finish before continuing."
    : demo?.requires_restart ? "This is the earlier simulation. Restart explicitly to clear it and generate individual updates from the beginning."
      : demo?.status === "complete" ? "Replaying clears this case and starts the same demo from its first record."
      : demo?.status === "awaiting_review" ? "This is the current demo. Review the pending update before continuing."
        : demo?.status === "generating" ? "This is the current demo. Wait for this update to finish; refreshing keeps your position."
          : ["failed", "interrupted"].includes(demo?.status) ? `This is the current demo. Retry the same ${recordWord.toLowerCase()} above to continue at the saved position.`
            : "This is the current simulation. Generate the next patient update above to continue.";
  let scenarioHelp = "Choosing an option does not change the current demo.";
  if (unconfirmed) scenarioHelp = "The current simulation must be confirmed before it can be changed. Refresh first.";
  else if (state.demoChoiceError) scenarioHelp = state.demoChoiceError;
  else if (selected && sameDemoChoice()) scenarioHelp = currentHelp;
  else if (selected?.can_continue) scenarioHelp = "This demo can continue from the current point. Existing published care is kept until the new update is reviewed.";
  else if (selected) {
    const firstUpdates = selected.change_step ? ` It uses individual source records. First generate the ${scenarioPrefix(selected)} earlier updates.` : "";
    const resetNote = selected.requires_reset ? " Starting it clears this case and replays from the beginning." : "";
    scenarioHelp = `Choosing this option does not start it.${firstUpdates}${resetNote}`;
  }
  elements["scenario-help"].textContent = state.simulationEntryHint || scenarioHelp;
}

function renderStoryOptions() {
  const select = elements["case-select"];
  select.replaceChildren();
  const placeholder = node("option", "", "Choose a care story…");
  placeholder.value = "";
  placeholder.disabled = true;
  select.append(placeholder);
  const appendGroup = (label, stories) => {
    if (!stories.length) return;
    const group = node("optgroup");
    group.label = label;
    stories.forEach((story) => {
      const option = node("option", "", story.name || human(story.id));
      option.value = story.id;
      group.append(option);
    });
    select.append(group);
  };
  appendGroup("Care stories", state.cases);
  appendGroup("Other records", [...state.recordTrials, ...state.recordImports]);
  select.value = state.selectedCase?.id || "";
}

async function refreshRecordCatalogs() {
  const results = await Promise.allSettled([api("/api/record-trials"), api("/api/record-imports")]);
  if (results[0].status === "fulfilled") state.recordTrials = list(results[0].value.trials).map((trial) => ({ ...trial, _record_kind: "trial" }));
  if (results[1].status === "fulfilled") state.recordImports = list(results[1].value.imports).map((record) => ({ ...record, id: record.patient_id, _record_kind: "import", description: "Original source records, organized into a pathway for review." }));
  const refreshed = careStories().find((story) => story.id === state.selectedCase?.id);
  if (refreshed) state.selectedCase = refreshed;
  renderRecordCatalogControls();
}

function renderRecordCatalogControls() {
  renderStoryOptions();
  const trialSelect = $("record-trial-select");
  const previous = trialSelect.value;
  trialSelect.replaceChildren();
  state.recordTrials.forEach((trial) => {
    const option = node("option", "", trial.name);
    option.value = trial.id;
    trialSelect.append(option);
  });
  if (state.recordTrials.some((trial) => trial.id === previous)) trialSelect.value = previous;
  if (!state.recordTrials.length) trialSelect.append(node("option", "", "Examples are unavailable"));
  renderRecordTrialChoice();
  updateRecordImportControls();
}

function renderRecordTrialChoice() {
  const trial = state.recordTrials.find((item) => item.id === $("record-trial-select").value);
  $("record-trial-description").textContent = trial
    ? `${trial.delivery_count} original records. Select this example, then generate updates one at a time for review.`
    : "Example source records could not be loaded. You can still paste your own record below.";
  $("record-source-download").hidden = !trial;
  if (trial) $("record-source-download").href = `/api/record-trials/${encodeURIComponent(trial.id)}/source-file`;
  $("record-trial-button").disabled = state.busy || !trial;
}

function updateRecordImportControls() {
  const target = $("record-import-target");
  if (!target) return;
  const previousTarget = target.value;
  const previousCurrent = target.options[1]?.value;
  target.replaceChildren();
  const newOption = node("option", "", "A new patient pathway");
  newOption.value = "new";
  target.append(newOption);
  if (isImportedStory() && state.patientId) {
    const currentOption = node("option", "", `Current: ${state.selectedCase.name}`);
    currentOption.value = state.patientId;
    target.append(currentOption);
  }
  target.value = previousTarget !== "new" && previousCurrent === state.patientId && isImportedStory() ? state.patientId : "new";
  const addingToCurrent = target.value !== "new";
  const pendingReview = addingToCurrent && Boolean(reviewProposal() || state.view?.review_pending);
  $("record-import-submit").textContent = addingToCurrent ? "Prepare record for review" : "Prepare for review";
  $("record-import-name").placeholder = addingToCurrent ? state.selectedCase.name : "For example, Hearing record trial";
  $("record-import-form").querySelectorAll("input, textarea, select, button").forEach((control) => {
    control.disabled = state.busy || (control.id === "record-import-submit" && (state.importFileReading || pendingReview));
  });
  $("record-trial-select").disabled = state.busy || !state.recordTrials.length;
  $("record-trial-button").disabled = state.busy || !state.recordTrials.length;
}

function recordImportError(message) {
  $("record-import-error").textContent = message || "";
  $("record-import-error").hidden = !message;
}

function openRecordImport() {
  $("record-import-controls").open = true;
  updateRecordImportControls();
  if (isImportedStory()) {
    $("record-import-target").value = state.patientId;
    updateRecordImportControls();
  }
  $("record-import-content").focus();
}

async function readImportFile() {
  const file = $("record-import-file").files[0];
  const readToken = {};
  state.importReadToken = readToken;
  state.importFilename = "";
  state.importFileReading = false;
  recordImportError("");
  $("record-import-file-status").textContent = "";
  if (!file) { updateRecordImportControls(); return; }
  if (!/\.(txt|json)$/i.test(file.name)) {
    recordImportError("Choose a .txt or .json file. PDF is not supported here.");
    $("record-import-file").value = "";
    updateRecordImportControls();
    return;
  }
  if (file.size > 1000000) {
    recordImportError("Choose a file smaller than 1 MB.");
    $("record-import-file").value = "";
    updateRecordImportControls();
    return;
  }
  state.importFileReading = true;
  $("record-import-file-status").textContent = "Reading file…";
  updateRecordImportControls();
  try {
    const content = await file.text();
    if (state.importReadToken !== readToken) return;
    if (!content.trim()) throw new Error("This file is empty. Choose another file or paste the record.");
    $("record-import-content").value = content;
    state.importFilename = file.name;
    $("record-import-file-status").textContent = `${file.name} is ready. You can check or edit its text below.`;
  } catch (error) {
    if (state.importReadToken !== readToken) return;
    $("record-import-file-status").textContent = "";
    recordImportError(error.message || "The file could not be read. Paste the original text instead.");
  } finally {
    if (state.importReadToken === readToken) {
      state.importFileReading = false;
      updateRecordImportControls();
    }
  }
}

async function submitRecordImport(event) {
  event.preventDefault();
  if (state.busy || state.importFileReading) return;
  recordImportError("");
  const content = $("record-import-content").value.trim();
  if (!content) { recordImportError("Choose a source file or paste the original record first."); $("record-import-content").focus(); return; }
  if (new TextEncoder().encode(content).length > 1000000) { recordImportError("Use less than 1 MB of source text at a time."); return; }
  const target = $("record-import-target").value;
  const body = { content };
  if (state.importFilename) body.filename = state.importFilename;
  if (target !== "new") {
    if (!isImportedStory() || target !== state.patientId) { recordImportError("Select the current imported patient or create a new pathway."); return; }
    body.patient_id = state.patientId;
  }
  const name = $("record-import-name").value.trim();
  if (name) body.patient_name = name;
  if ($("record-import-date").value) body.record_date = $("record-import-date").value;
  const result = await submitPathwayJob("/api/record-import", body, {
    message: "Reading the original records and preparing a pathway for review.",
    importedName: name || (target !== "new" ? state.selectedCase.name : "Imported care record"),
  });
  if (result) {
    $("record-import-content").value = "";
    $("record-import-file").value = "";
    $("record-import-date").value = "";
    $("record-import-name").value = "";
    $("record-import-file-status").textContent = "Records received. Review the proposed changes before publishing.";
    state.importFilename = "";
    updateRecordImportControls();
    $("record-import-target").value = state.patientId;
    updateRecordImportControls();
  }
}

function renderCaseControls() {
  const selected = state.selectedCase;
  elements["case-select"].value = selected?.id || "";
  elements["case-description"].textContent = textValue(selected?.description, "Choose a care story to explore the clinical record.");
  elements["page-title"].textContent = state.role === "clinician" ? "Pathway review" : textValue(selected?.name, "A clearer view of care.");
  renderScenarioOptions();
  updateMeter();
  updateControls();
}

function emptyState(title, message, action = false) {
  const container = node("section", "empty-state");
  container.append(node("span", "empty-emblem", "↗"), node("h2", "", title), node("p", "", message));
  if (action) {
    const button = node("button", "button button-primary", "Receive the first update →");
    button.id = "empty-start-button";
    button.type = "button";
    button.disabled = state.busy;
    button.addEventListener("click", () => startJob("advance"));
    container.append(button, node("p", "empty-caption", "A care pathway appears as records arrive."));
  }
  return container;
}

function statusClass(value) {
  if (["ordered", "planned", "booked", "conditional", "suspected"].includes(value)) return "status-planned";
  if (["cancelled", "stopped", "refuted", "retracted", "entered-in-error"].includes(value)) return "status-stopped";
  if (["unknown", "reported"].includes(value)) return "status-unknown";
  if (["performed", "final", "completed"].includes(value)) return "status-complete";
  if (["active", "confirmed"].includes(value)) return "status-active";
  return "";
}

function statusLabel(value) {
  const labels = {
    reported: "Recorded",
    suspected: "Under assessment",
    confirmed: "Confirmed",
    ordered: "Waiting to happen",
    planned: "Planned",
    booked: "Scheduled",
    performed: "Completed",
    final: "Result available",
    completed: "Completed",
    active: "Ongoing",
    conditional: "Only if needed",
    cancelled: "Cancelled",
    stopped: "Stopped",
    refuted: "Ruled out",
    unknown: "Not recorded",
  };
  return labels[value] || human(value) || "Status not recorded";
}

function stageLabel(track) {
  const value = textValue(track.current_stage, track.phase || track.status);
  const stages = { assessment: "Assessment", investigation: "Tests & results", treatment: "Treatment", recovery: "Recovery", ongoing: "Ongoing care", other: "Other care" };
  return stages[value] || human(value) || "Stage not recorded";
}

function actionLocation(activity) {
  for (const fact of list(activity?.facts)) {
    for (const detail of list(fact.details)) {
      const name = textValue(detail.name).toLowerCase();
      if (name === "location" || name === "place" || name.includes("location")) return textValue(detail.value).replace(/;\s*modality unknown\b/i, "").trim();
    }
  }
  return "";
}

function renderPathway() {
  applyRoleChrome();
  if (state.playbackMode && state.role === "clinician") {
    renderPlaybackClinician();
    return;
  }
  if (state.role === "clinician") {
    renderReview();
    refreshClinicianCallbacks();
    return;
  }
  PatientUI.render();
  renderPatientPlaybackShell();
}

function reviewProposal() {
  return state.review?.proposal || state.review?.pending_proposal || state.review?.pending ||
    (state.review?.status === "pending" ? state.review : null);
}

async function refreshClinicianCallbacks() {
  if (state.role !== "clinician" || !state.patientId || state.callbackLoading) return;
  const patient = state.patientId; state.callbackLoading = true;
  let panel = document.getElementById("clinician-callbacks");
  const ensurePanel = () => {
    if (!panel?.isConnected) { panel = node("section","clinician-callbacks"); panel.id = "clinician-callbacks"; elements["pathway-content"].append(panel); }
    return panel;
  };
  try {
    const data = await api(`/api/patients/${encodeURIComponent(patient)}/contacts`);
    if (!document?.documentElement || patient !== state.patientId) return;
    const requests = list(data.requests).slice().sort((a,b) => Number(a.status === "handled") - Number(b.status === "handled") || String(a.created_at || "").localeCompare(String(b.created_at || "")));
    const signature = JSON.stringify([patient,requests]);
    if (panel?.isConnected && panel.dataset.signature === signature) return;
    ensurePanel().dataset.signature = signature;
    panel.replaceChildren(node("h2","","Patient callback requests"),node("p","review-extra","These requests are separate from pathway publication. Marking a request as handled does not record a completed phone call or confirm treatment."));
    if (!requests.length) { panel.append(node("p","quiet-copy","No callback requests for this patient.")); return; }
    requests.forEach((request) => {
      const article = node("article","clinician-callback-item");
      article.append(node("strong","",request.service_name || "Care team"),node("span","clinician-callback-state",request.status === "handled" ? "Request handled" : "Needs a response"));
      if (request.medication_context) {
        const context = request.medication_context;
        article.append(node("p","",context.instruction_title || context.patient_title || "Medicine instructions"));
        if (context.record_title) article.append(node("p","review-extra",context.record_title));
        if (context.recorded_at) article.append(node("p","review-extra",`Recorded ${formatDate(context.recorded_at)}`));
        const missing = list(context.missing_fields).map((field) => ({medicine_name:"medicine name",dose:"dose"}[field] || human(field)));
        if (missing.length) article.append(node("p","",`Not recorded: ${missing.join(" and ")}.`));
        if (context.scope === "unknown") article.append(node("p","","Whether these instructions apply now is unclear."));
      } else if (request.activity_id) article.append(node("p","",`About: ${findActivity(request.activity_id)?.title || "Care pathway step"}`));
      if (request.report_context) {
        article.append(node("p","",`Result: ${request.report_context.patient_title || "Test result"}`));
        if (request.report_context.report_time) article.append(node("p","review-extra",`Recorded ${formatDate(request.report_context.report_time)}`));
      }
      if (request.message) article.append(node("p","clinician-callback-message",request.message));
      article.append(node("p","clinician-callback-time",`Received ${window.PathwayFormat.formatSystemTime(request.created_at,{includeYear:true})}`));
      if (request.status !== "handled") {
        const handled = node("button","clinician-callback-button","Mark request as handled"); handled.type = "button";
        const feedback = node("p","review-extra"); feedback.setAttribute("role","status");
        handled.addEventListener("click",async () => {
          if (handled.disabled) return; handled.disabled = true; feedback.textContent = "Saving request status…";
          try {
            await api(`/api/patients/${encodeURIComponent(patient)}/contacts/${encodeURIComponent(request.request_id)}/complete`,{method:"POST",body:"{}"});
            if (patient !== state.patientId) return;
            article.querySelector(".clinician-callback-state").textContent = "Request handled"; handled.hidden = true;
            feedback.textContent = "Request marked as handled. No phone call was recorded.";
            panel.dataset.signature = ""; state.callbackLoading = false; await refreshClinicianCallbacks(); announce(feedback.textContent);
          }
          catch { if (patient !== state.patientId) return; handled.disabled = false; feedback.textContent = "The request status could not be confirmed. Refresh the requests or try again."; feedback.setAttribute("role","alert"); }
        }); article.append(handled,feedback);
      } panel.append(article);
    });
  } catch {
    if (!document?.documentElement || patient !== state.patientId) return;
    ensurePanel();
    let failure = panel.querySelector(".callback-load-error");
    if (!failure) { failure = node("p","inline-error callback-load-error"); failure.setAttribute("role","status"); panel.prepend(failure); }
    failure.textContent = "Callback requests could not be refreshed. Existing request information, if shown, is kept. Use Refresh to try again.";
    panel.dataset.signature = "";
  } finally { state.callbackLoading = false; }
}

function pathwayActivities(view) {
  return list(view?.tracks).flatMap((track) => list(track.activities).map((activity) => ({
    ...activity,
    _track_title: track.title || human(track.id),
  })));
}

function wordingReviewFields(activity) {
  // Compare the words a patient can actually read, never display-cache
  // versions, issue codes or the insertion order of a fact-copy object.
  const fields = new Map();
  const display = activity.patient_display || {};
  const put = (key, label, value) => {
    const copy = textValue(value).replace(/\s+/g, " ").trim();
    if (copy) fields.set(key, { label, text: copy });
  };
  put("title", "Patient title", display.patient_title || activity.title);
  put("text", "Patient explanation", display.patient_text || activity.patient_explanation || activity.patientExplanation);
  put("contact", "Who contacts whom", display.contact?.who_contacts_whom);
  const definitions = new Map();
  const addDefinitions = (entry) => list(entry?.language_explanations).forEach((term) => {
    const key = term.term_id || term.term;
    if (key) definitions.set(key, term);
  });
  addDefinitions(display);
  list(activity.facts).forEach((fact) => {
    const key = fact.fact_id;
    if (!key) return;
    put(`fact-title:${key}`, "Patient information title", fact.patient_title);
    put(`fact:${key}`, "Recorded patient information", display.fact_copy?.[key] || fact.patient_text || fact.text);
    put(`responsibility:${key}`, "Recorded responsibility", fact.responsibility_text || (fact.responsible_party && fact.responsible_party !== "unknown" ? human(fact.responsible_party) : ""));
    addDefinitions(display.fact_language?.[key]);
  });
  definitions.forEach((term, key) => {
    put(`term:${key}`, `Word explanation: ${term.term || key}`, term.explanation);
    put(`term-source:${key}`, `Explanation source: ${term.term || key}`, [term.source_title || term.publisher, term.source_url].filter(Boolean).join(" · "));
  });
  return fields;
}

function wordingReviewChanges(previous, activity) {
  const before = wordingReviewFields(previous);
  const proposed = wordingReviewFields(activity);
  return [...new Set([...before.keys(), ...proposed.keys()])].sort().flatMap((key) => {
    const old = before.get(key), next = proposed.get(key);
    return old?.text === next?.text && old?.label === next?.label ? [] : [{
      label: next?.label || old?.label,
      before: old?.text || "Not previously shown",
      proposed: next?.text || "No longer shown",
    }];
  });
}

function reviewDiff(currentView, proposedView, { wordingOnly = false } = {}) {
  const current = new Map(pathwayActivities(currentView).map((activity) => [activity.id, activity]));
  const proposed = new Map(pathwayActivities(proposedView).map((activity) => [activity.id, activity]));
  const changes = { added: [], updated: [], removed: [], unchanged: [] };
  proposed.forEach((activity, id) => {
    const previous = current.get(id);
    if (!previous) changes.added.push(activity);
    else if (wordingOnly ? wordingReviewChanges(previous, activity).length : window.ClinicianReview.comparison(previous,activity).length) changes.updated.push({ ...activity, previous });
    else changes.unchanged.push(activity);
  });
  current.forEach((activity, id) => { if (!proposed.has(id)) changes.removed.push(activity); });
  return changes;
}

function reviewSourceItem(source, trigger) {
  const button = node("button", "review-source");
  button.type = "button";
  const payload = source.sourcePayload || source.source_payload || {};
  const origin = source.organizationId || source.organization_id || source.identity?.systemId || "Care service";
  button.append(node("strong", "", sourceTitle(source)));
  button.append(node("span", "", [origin, human(source.authorRole || source.author_role), formatDate(source.clinicalTime || source.clinical_time)].filter(Boolean).join(" · ")));
  button.append(node("span", "review-source-kind", human(payload.documentType || payload.document_type || source.operation || "Clinical record")));
  button.addEventListener("click", () => openSource(source.key, () => elements["detail-dialog"].close()));
  return button;
}

function reviewEvidence(activity) {
  const wrapper = node("details", "review-evidence");
  const facts = list(activity.facts);
  const summary = node("summary", "review-evidence-summary");
  summary.append(node("span", "review-label", facts.length ? "View system evidence" : "Evidence details"));
  if (facts.length) summary.append(node("span", "review-evidence-count", `${facts.length} recorded ${facts.length === 1 ? "fact" : "facts"}`));
  wrapper.append(summary);
  const content = node("div", "review-evidence-content");
  const normalize = (value) => String(value || "").replace(/\s+/g, " ").trim().toLowerCase();
  facts.forEach((fact) => {
    const item = node("article", "review-fact");
    const quotes = list(fact.evidence_quotes).map((quote) => typeof quote === "string" ? quote : textValue(quote.quote || quote.text)).filter(Boolean);
    const firstQuote = quotes[0] || "";
    if (fact.text) {
      item.append(node("span", "review-label", normalize(fact.text) === normalize(firstQuote) ? "Recorded fact · source wording" : "Recorded fact"));
      item.append(node("p", "", fact.text));
    }
    quotes.slice(0, 2).forEach((quote, index) => {
      if (index === 0 && normalize(quote) === normalize(fact.text)) return;
      item.append(node("span", "review-label", "Source excerpt"), node("blockquote", "evidence-quote", quote));
    });
    const keys = [...new Set([fact.source_key, ...list(fact.source_keys), ...list(activity.source_keys)].filter(Boolean))];
    keys.forEach((key) => item.append(sourceButton(key, () => elements["detail-dialog"].close())));
    content.append(item);
  });
  if (!facts.length) content.append(node("p", "review-extra", "No individual fact details were attached to this change."));
  wrapper.append(content);
  return wrapper;
}

function reviewChangeItem(activity, kind, { wordingOnly = false } = {}) {
  const article = node("article", `review-change review-${kind}`);
  const heading = node("div", "review-change-heading");
  heading.append(node("div", "", ""));
  heading.firstChild.append(node("h3", "", activity.title || "Care activity"), node("span", "review-track", activity._track_title || "Care pathway"));
  if (activity.status) heading.append(node("span", `status ${statusClass(activity.status)}`, statusLabel(activity.status)));
  article.append(heading);
  const comparisons = wordingOnly && activity.previous ? wordingReviewChanges(activity.previous, activity)
    : window.ClinicianReview.comparison(kind === "added" ? null : kind === "removed" ? activity : activity.previous,
      kind === "removed" ? null : activity, {formatDate,statusLabel,kind});
  if (comparisons.length) {
    const beforeAfter = node("div", "review-comparison");
    comparisons.forEach((change) => {
      const row = node("section", "review-comparison-row"); row.append(node("h4", "", change.label));
      const values = node("div", "review-comparison-values");
      [["Currently shared",change.before],["After publication",change.proposed]].forEach(([label,value]) => {
        const cell = node("div", "review-comparison-value"); cell.append(node("span", "review-label",label),node("p","",value)); values.append(cell);
      }); row.append(values); beforeAfter.append(row);
    }); article.append(beforeAfter);
  }
  const explanation = textValue(activity.patient_explanation || activity.patientExplanation);
  if (explanation) {
    const wording = node("div", "review-patient-wording");
    wording.append(node("span", "review-label", "Patient-facing explanation"), node("p", "", explanation));
    article.append(wording);
  }
  if (activity.patient_display?.language_status?.status === "needs_review") article.append(node("p", "review-extra", "Some wording in this step is still taken from the care record. Check whether its plain-language explanation is clear enough."));
  list(state.review?.edits).filter((edit) => edit.activity_id === activity.id).forEach((edit) => {
    const record = node("p", "review-edit-record", `Wording changed by ${human(edit.editor)} · ${formatSystemMetadataTime(edit.edited_at)}${edit.note ? ` · Reason: ${edit.note}` : ""}`);
    article.append(record);
  });
  if (kind === "removed") article.append(node("p", "review-extra", "This activity is no longer included in the proposed patient pathway."));
  if (kind !== "removed") article.append(reviewEvidence(activity));
  if (kind !== "removed") {
    const hasEventCandidate = Boolean((state.review?.patient_content_candidate || reviewProposal()?.view?.patient_content_candidate)?.patient_content);
    if (hasEventCandidate && !reviewEventCopyForActivity(activity)) {
      article.append(node("p", "review-extra", "This step does not map to exactly one history event, so its patient wording cannot be safely edited here."));
    } else article.append(reviewEditForm(activity));
  }
  return article;
}

function reviewEditForm(activity) {
  const proposalId = reviewProposal()?.proposal_id;
  const draft = window.ClinicianReview.draft(state.patientId, proposalId, activity);
  const details = node("details", "review-edit");
  details.dataset.activityId = activity.id;
  details.open = window.ClinicianReview.dirty(draft) || Boolean(draft.error);
  details.append(node("summary", "", "Edit patient wording"));
  const form = node("form", "review-edit-form");
  const titleLabel = node("label", "", "Patient-facing title");
  const title = node("input", "review-edit-input");
  title.type = "text";
  title.maxLength = 500;
  title.value = draft.title;
  titleLabel.append(title);
  form.append(titleLabel);
  const explanationLabel = node("label", "", "Patient-facing explanation");
  const explanation = node("textarea", "review-edit-input");
  explanation.rows = 3;
  explanation.maxLength = 500;
  explanation.value = draft.explanation;
  explanationLabel.append(explanation);
  form.append(explanationLabel);
  const reasonLabel = node("label", "", "Why this wording was changed (required)");
  const reason = node("textarea", "review-edit-input");
  reason.rows = 2;
  reason.maxLength = 500;
  reason.required = true;
  reason.value = draft.note;
  reasonLabel.append(reason);
  form.append(reasonLabel);
  const saveActions = node("div", "review-edit-actions");
  const save = node("button", "button button-primary review-edit-save", "Save wording"); save.type = "submit";
  const discard = node("button", "button button-secondary review-edit-discard", "Discard my changes"); discard.type = "button";
  const feedback = node("p", "review-draft-state"); feedback.setAttribute("role", "status");
  const error = node("p", "inline-error"); error.setAttribute("role", "alert"); error.hidden = !draft.error; error.textContent = draft.error || "";
  const update = () => {
    const dirty = window.ClinicianReview.dirty(draft);
    feedback.textContent = dirty ? "Unsaved changes — the preview still shows saved wording." : "Saved proposal wording. Your patient has not seen this update yet.";
    form.dataset.conflict = String(Boolean(draft.conflict));
    feedback.dataset.dirty = String(dirty); save.disabled = !dirty || state.busy || Boolean(draft.conflict); discard.disabled = !dirty || state.busy;
  };
  [[title,"title"],[explanation,"explanation"],[reason,"note"]].forEach(([input,key]) => input.addEventListener("input", () => {
    draft[key] = input.value; draft.version += 1; draft.error = ""; error.hidden = true; window.ClinicianReview.saveDraft(draft); update();
  }));
  discard.addEventListener("click", () => {
    if (state.busy) return;
    window.ClinicianReview.discard(draft);
    details.replaceWith(reviewEditForm(activity)); announce("Your unsaved changes were discarded. Saved wording is unchanged.");
  });
  saveActions.append(save,discard); form.append(feedback,error,saveActions); update();
  if (draft.conflict) {
    const latest = node("div","review-draft-conflict");
    latest.append(node("strong","","Latest saved wording"),node("p","",draft.conflict.title),node("p","",draft.conflict.explanation || "No saved explanation."));
    const keep = node("button","button button-secondary review-edit-rebase","Keep my draft and review against this version"); keep.type = "button";
    keep.addEventListener("click",() => {
      if (state.busy) return;
      window.ClinicianReview.acceptLatestBaseline(draft);
      details.replaceWith(reviewEditForm(activity));
      state.reviewOperationError = null; updateControls();
      announce("Your draft is kept. Save wording when you are ready; this will replace the saved wording shown above.");
    });
    latest.append(keep); form.prepend(latest);
  }
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (state.busy || draft.conflict || !window.ClinicianReview.dirty(draft)) return;
    if (!draft.title.trim() || !draft.note.trim()) { error.textContent = "Enter a title and a reason for the change."; error.hidden = false; (!draft.title.trim() ? title : reason).focus(); return; }
    await editReview(activity, draft);
  });
  details.append(form);
  return details;
}

async function editReview(activity, draft) {
  const proposal = reviewProposal();
  const patient = state.patientId, proposalId = proposal?.proposal_id;
  const id = encodeURIComponent(patient || "");
  if (!proposal?.proposal_id) { notice("This update has no review identifier. Refresh the record and try again.", true); return; }
  const submittedVersion = draft.version;
  const submitted = {title:draft.title.trim(),patient_explanation:draft.explanation.trim()};
  const eventTarget = reviewEventCopyForActivity(activity);
  state.busy = true;
  state.reviewOperationError = null;
  updateControls();
  try {
    const result = await api(`/api/patients/${id}/review/edit`, { method: "POST", body: JSON.stringify({ proposal_id: proposalId, activity_id: activity.id,
      ...submitted, expected_title:draft.baseTitle, expected_patient_explanation:draft.baseExplanation,
      event_id:eventTarget?.event_id, expected_copy_revision:eventTarget?.copy_revision, note:draft.note.trim() }) });
    if (state.patientId !== patient || reviewProposal()?.proposal_id !== proposalId) return;
    if (draft.version === submittedVersion) window.ClinicianReview.discard(draft);
    else { draft.baseTitle = submitted.title; draft.baseExplanation = submitted.patient_explanation; window.ClinicianReview.saveDraft(draft); }
    if (result.review?.proposal?.proposal_id !== proposalId) {
      state.reviewOperationError = {message:"Your wording was saved, but the current review could not be matched to that saved proposal. Refresh the review before publishing.",conflict:true};
      renderPathway(); notice(state.reviewOperationError.message,true); return;
    }
    state.review = result.review; state.reviewError = null; state.renderSignature = null;
    renderPathway();
    notice(draft.version === submittedVersion ? "Wording saved. Opening the updated proposal preview; nothing has been published." : "Your submitted wording was saved. Newer changes remain in your draft.");
    announce("Patient wording saved to this proposal. Not published.");
  } catch (error) {
    draft.error = `Saving could not be confirmed. ${error.message} Your draft is kept. Refresh the review before trying again.`; window.ClinicianReview.saveDraft(draft);
    if (state.patientId === patient && reviewProposal()?.proposal_id === proposalId) {
      state.reviewOperationError = {message:draft.error,conflict:/out of date|no longer pending|changed since|conflict/i.test(error.message)};
      renderPathway(); notice(draft.error, true);
    }
  } finally {
    state.busy = false;
    updateControls();
  }
}

function reviewEventCopyForActivity(activity) {
  const candidate = state.review?.patient_content_candidate || reviewProposal()?.view?.patient_content_candidate;
  const content = candidate?.patient_content;
  const activityFacts = [...new Set(list(activity?.facts).map((fact) => fact.fact_id).filter(Boolean))].sort();
  if (!content || !activityFacts.length) return null;
  const matches = Object.values(content.events_by_id || {}).filter((event) => {
    const eventFacts = [...new Set(list(event.fact_ids).filter(Boolean))].sort();
    return eventFacts.length === activityFacts.length && eventFacts.every((factId, index) => factId === activityFacts[index]);
  });
  if (matches.length !== 1) return null;
  const event = matches[0];
  const copy = content.copy_by_event_id?.[event.event_id];
  return copy ? {event_id:event.event_id, copy_revision:copy.copy_revision} : null;
}

function reviewGroup(title, kind, activities, options = {}) {
  if (!activities.length) return null;
  const section = node("section", `review-group review-group-${kind}`);
  const heading = node("div", "section-heading");
  heading.append(node("h2", "", title), node("span", "count", `${activities.length} ${activities.length === 1 ? "step" : "steps"}`));
  section.append(heading);
  activities.forEach((activity) => section.append(reviewChangeItem(activity, kind, options)));
  return section;
}

function reviewEventCandidate(candidate) {
  if (!candidate?.patient_content) return null;
  const content = candidate.patient_content;
  const section = node("section", "review-event-candidate");
  const sectionHeading = node("div", "section-heading");
  sectionHeading.append(node("h2", "review-section-title", "Event-based patient draft"),
    node("span", "review-candidate-status", "Draft only"));
  section.append(sectionHeading);
  section.append(node("p", "quiet-copy", "This draft groups one recorded contact or care event before it is turned into patient-facing steps. It has not been published. Review the source evidence and missing details below."));
  const rows = reviewCandidateEventRows(content);
  if (!rows.length) {
    section.append(node("p", "review-extra", "No event candidate was created from the accepted facts."));
    return section;
  }
  rows.forEach(({event, copy}) => {
    const article = node("article", "review-event-item");
    const heading = node("div", "review-change-heading");
    heading.append(node("h3", "", copy.title || `${human(event.kind || "care")} event`),
      node("span", "review-track", `${human(event.kind || "care")} · ${human(event.clinical_status || "unknown")}`));
    article.append(heading);
    const sourceKeys = list(event.source_refs).map((ref) => `${ref.source_key} (${ref.source_revision})`);
    if (sourceKeys.length) article.append(node("p", "review-extra", `Sources: ${sourceKeys.join(", ")}`));
    const addSentences = (label, rows) => {
      const values = list(rows);
      if (!values.length) return;
      const block = node("div", "review-event-section");
      block.append(node("strong", "review-label", label));
      values.forEach((row) => block.append(node("p", "", row.text || "")));
      article.append(block);
    };
    if (copy.summary?.text) addSentences("Patient-facing summary", [copy.summary]);
    else if (copy.wording_edited) article.append(node("p", "review-extra", "No separate patient explanation was added."));
    else addSentences("What was recorded", copy.claims);
    const hasEnded = ["ended", "cancelled"].includes(event.clinical_status);
    addSentences(hasEnded ? "Earlier plan (not a current patient action)" : "What the patient may need to do", copy.actions);
    addSentences("Waiting or next step", copy.waiting);
    addSentences("Details", copy.detail_sections);
    list(copy.missing_fields).forEach((missing) => article.append(
      node("p", "review-event-missing", `Not recorded: ${human(missing.field)}.`)));
    list(copy.validation_issues).forEach((issue) => article.append(
      node("p", "review-event-warning", `Needs review: ${human(issue)}.`)));
    section.append(article);
  });
  return section;
}

function reviewCandidateEventRows(content) {
  const events = Object.values(content.events_by_id || {});
  const copies = content.copy_by_event_id || {};
  const byId = new Map(events.map((event) => [event.event_id, event]));
  const parent = new Map(events.map((event) => [event.event_id, event.event_id]));
  const find = (id) => {
    let current = id;
    while (parent.get(current) !== current) {
      parent.set(current, parent.get(parent.get(current)));
      current = parent.get(current);
    }
    return current;
  };
  const union = (left, right) => {
    const a = find(left), b = find(right);
    if (a !== b) parent.set(b, a);
  };
  events.forEach((event) => list(event.relations).forEach((relation) => {
    if (relation.kind === "corroborates-same-arrangement" && byId.has(relation.target_event_id)) {
      union(event.event_id, relation.target_event_id);
    }
  }));
  const groups = new Map();
  events.forEach((event) => {
    const key = find(event.event_id);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(event);
  });
  const statusRank = {completed: 5, ended: 4, in_progress: 3, planned: 2, waiting: 2, active: 1, recorded: 1, unknown: 0, cancelled: 0};
  const mergeItems = (rows) => {
    const seen = new Set();
    return rows.filter((item) => {
      const label = item?.text || item?.reason || item?.field;
      if (!label) return false;
      const key = `${label}|${list(item.fact_ids).sort().join(",")}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  };
  return [...groups.values()].map((group) => {
    const primary = [...group].sort((left, right) => {
      const leftCopy = copies[left.event_id] || {}, rightCopy = copies[right.event_id] || {};
      const leftScore = (statusRank[left.clinical_status] || 0) * 1000
        + list(leftCopy.claims).length + list(leftCopy.actions).length + list(leftCopy.detail_sections).length;
      const rightScore = (statusRank[right.clinical_status] || 0) * 1000
        + list(rightCopy.claims).length + list(rightCopy.actions).length + list(rightCopy.detail_sections).length;
      return rightScore - leftScore || String(left.event_id).localeCompare(String(right.event_id));
    })[0];
    const copiesInGroup = group.map((event) => copies[event.event_id] || {});
    const primaryCopy = copies[primary.event_id] || {};
    return {
      event: {
        ...primary,
        fact_ids: [...new Set(group.flatMap((event) => list(event.fact_ids)))],
        source_refs: [...new Map(group.flatMap((event) => list(event.source_refs)).map((ref) => [JSON.stringify(ref), ref])).values()],
      },
      copy: {
        ...primaryCopy,
        claims: mergeItems(copiesInGroup.flatMap((copy) => list(copy.claims))),
        actions: mergeItems(copiesInGroup.flatMap((copy) => list(copy.actions))),
        waiting: mergeItems(copiesInGroup.flatMap((copy) => list(copy.waiting))),
        detail_sections: mergeItems(copiesInGroup.flatMap((copy) => list(copy.detail_sections))),
        missing_fields: mergeItems(copiesInGroup.flatMap((copy) => list(copy.missing_fields))),
        validation_issues: [...new Set(copiesInGroup.flatMap((copy) => list(copy.validation_issues)))],
      },
    };
  });
}

function instructionScopeReviewChanges(review) {
  const section = node("section", "review-group review-scope-context");
  section.id = "review-scope-comparison"; section.tabIndex = -1;
  const patientId = state.patientId;
  section.append(node("h3", "review-section-title", "Instruction context to review"),
    node("p", "quiet-copy", "This clarifies limits already written in the original records. It is not a new treatment decision."));
  const labels = {ongoing:"Ongoing care",encounter:"This visit or hospital stay",episode:"This care episode",
    event:"A particular procedure or event",condition:"A stated condition",time_window:"A stated time period",unknown:"Context not confirmed"};
  const scopeLines = (scope) => {
    if (!scope) return ["No instruction context was recorded."];
    const basis = {bounded:"Applies within the linked part of care",standalone_condition:"A separate instruction for the stated condition",
      standalone_ongoing:"Ongoing instructions — the original record explicitly says they continue",unresolved:"When this applies is not confirmed"};
    return [labels[scope.kind] || "Recorded context", scope.text,
      scope.context_basis ? `Context check: ${basis[scope.context_basis] || "Check the original record"}` : null,
      scope.reference_id ? `Related event: ${scope.reference_id}` : null,
      scope.stage ? `Stage: ${scope.stage}` : null, scope.condition ? `Condition: ${scope.condition}` : null,
      scope.starts_at ? `Starts: ${formatDate(scope.starts_at)}` : null,
      scope.ends_at ? `Ends: ${formatDate(scope.ends_at)}` : null,
      scope.end_condition ? `Ends when: ${scope.end_condition}` : null].filter(Boolean);
  };
  const transitionLines = (transition) => {
    if (!transition) return [];
    const kinds = {stage_reached:"A care stage was reached",responsibility_handover:"Responsibility was handed over",scope_ended:"The recorded context ended"};
    return [kinds[transition.kind] || "Recorded stage or handover", transition.text,
      transition.scope_kind ? `Applies to: ${labels[transition.scope_kind] || "Check the original record"}` : null,
      transition.reference_id ? `Related event: ${transition.reference_id}` : null,
      transition.stage ? `Stage: ${transition.stage}` : null,
      transition.from_party ? `Responsibility from: ${human(transition.from_party)}` : null,
      transition.to_party ? `Responsibility to: ${human(transition.to_party)}` : null].filter(Boolean);
  };
  const exactSource = findExactSourceRecord;
  list(review.review_changes).forEach((change) => {
    const article = node("article", "review-change");
    article.append(node("h4", "", `${human(change.fact_type || "unknown fact")} · ${change.activity_name || "Care instruction"}`));
    if (change.text) article.append(node("p", "", change.text));
    const values = node("div", "review-comparison-values");
    [["Currently shared context",change.previous_scope,change.previous_transition],
      ["Context after publication",change.current_scope,change.current_transition]].forEach(([label,scope,transition]) => {
      const cell = node("div", "review-comparison-value"); cell.append(node("span", "review-label", label));
      [...new Set([...scopeLines(scope), ...transitionLines(transition)])].forEach((line) => cell.append(node("p", "", line)));
      values.append(cell);
    }); article.append(values);
    const scopeChanged = JSON.stringify(change.previous_scope || null) !== JSON.stringify(change.current_scope || null);
    const transitionChanged = JSON.stringify(change.previous_transition || null) !== JSON.stringify(change.current_transition || null);
    const excerpts = [...new Set([
      ...list(change.context_evidence),
      ...list(change.previous_scope?.context_evidence),
      ...list(change.current_scope?.context_evidence),
    ].filter((quote) => typeof quote === "string" && quote.trim()))];
    const transitionExcerpts = [...new Set([
      ...list(change.previous_transition?.evidence_quotes),
      ...list(change.current_transition?.evidence_quotes),
    ].filter((quote) => typeof quote === "string" && quote.trim()))];
    if (scopeChanged && excerpts.length) {
      const paragraphs = node("details", "review-scope-paragraphs");
      paragraphs.append(node("summary", "", excerpts.length === 1 ? "Read the complete original paragraph" : `Read ${excerpts.length} complete original paragraphs`));
      excerpts.forEach((quote) => paragraphs.append(node("blockquote", "evidence-quote", quote)));
      article.append(paragraphs);
    }
    if (transitionChanged && transitionExcerpts.length) {
      const quotations = node("details", "review-scope-transition-evidence");
      quotations.append(node("summary", "", "See the exact text supporting the stage or handover"));
      transitionExcerpts.forEach((quote) => quotations.append(node("blockquote", "evidence-quote", quote)));
      article.append(quotations);
    }
    if (scopeChanged && !excerpts.length) {
      article.append(node("p", "review-extra", "No complete paragraph supporting this instruction context is attached. Check the exact original record before publishing."));
    }
    if (transitionChanged && !transitionExcerpts.length) {
      article.append(node("p", "review-extra", "No quoted source text supporting this stage or handover is attached. Check the exact original record before publishing."));
    }
    article.append(node("p", "review-extra", `Original record: ${change.source_key || "not identified"} · Version: ${change.source_revision || "not recorded"}`));
    const source = exactSource(change);
    if (source) {
      const open = node("button", "source-chip", `Source: ${sourceTitle(source)}`); open.type = "button";
      open.addEventListener("click", () => {
        const proposal = reviewProposal();
        const currentReview = (proposal?.view || proposal?.pathway || proposal?.proposed_view || proposal?.proposed_pathway
          || state.review?.proposed || state.review?.proposed_view || state.review?.proposed_pathway)?.scope_review;
        if (state.patientId !== patientId || currentReview?.id !== review.id || !exactSource(change)) {
          notice("The exact original record or this review has changed. Refresh the review before opening its evidence.", true); return;
        }
        openSource(change.source_key, () => elements["detail-dialog"].close(), change);
      }); article.append(open);
    } else article.append(node("p", "review-extra", "The exact original version is not available to open here. Do not substitute a different record."));
    section.append(article);
  });
  const failed = list(review.failed_sources);
  if (failed.length) {
    const unchecked = node("section", "review-scope-unchecked"); unchecked.id = "review-scope-unchecked";
    unchecked.append(node("h4", "", "Records not checked"),
      node("p", "review-extra", "No new context was confirmed for these records. If you publish the checked changes, the information already shared from these records will stay unchanged."));
    const records = node("ul");
    failed.forEach((record) => {
      const source = exactSource(record);
      const entry = node("li");
      if (source) entry.append(node("strong", "", sourceTitle(source)));
      entry.append(node("p", "review-extra", `Original record: ${record.source_key || "not identified"} · Version: ${record.source_revision || "not recorded"}`));
      records.append(entry);
    }); unchecked.append(records); section.append(unchecked);
  }
  return section;
}

function scopeReviewSummary(review) {
  const panel = node("div", "review-scope-summary");
  const changes = list(review.review_changes), failed = list(review.failed_sources).length;
  const instructionTypes = new Set(["instruction", "order", "work_plan"]);
  const instructionCount = changes.filter((change) => instructionTypes.has(change.fact_type)).length;
  const otherChanges = changes.filter((change) => !instructionTypes.has(change.fact_type));
  panel.append(node("p", "", `${changes.length} proposed ${changes.length === 1 ? "change" : "changes"} to compare.`));
  if (instructionCount) panel.append(node("p", "review-extra",
    `${instructionCount} ${instructionCount === 1 ? "change is an instruction-context update" : "changes are instruction-context updates"}.`));
  if (otherChanges.length) {
    const counts = new Map();
    otherChanges.forEach((change) => counts.set(change.fact_type || "unknown", (counts.get(change.fact_type || "unknown") || 0) + 1));
    const breakdown = [...counts].map(([type, count]) => `${count} ${human(type).toLowerCase()}`).join(", ");
    const warning = node("p", "review-operation-error",
      `${otherChanges.length} ${otherChanges.length === 1 ? "change is" : "changes are"} outside instruction context (${breakdown}). This review cannot be published.`);
    warning.setAttribute("role", "alert"); panel.append(warning);
  }
  if (failed) panel.append(node("p", "review-extra", `${failed} source ${failed === 1 ? "record was" : "records were"} not checked. If you publish the checked changes, information already shared from these records will stay unchanged.`));
  const links = node("nav", "review-scope-navigation"); links.setAttribute("aria-label", "Instruction context review sections");
  [["Compare instruction context","review-scope-comparison"],["Preview My care","review-patient-preview"],
    ["Review publication decision","review-publication-decision"]].forEach(([label,id]) => {
    const link = node("a", "text-button", label); link.href = `#${id}`;
    link.addEventListener("click", (event) => {
      const target = document.getElementById(id); if (!target) return;
      event.preventDefault(); target.focus({preventScroll:true}); target.scrollIntoView?.({block:"start"});
    }); links.append(link);
  }); panel.append(links); return panel;
}

function scopeReviewPublicationIssue(review) {
  if (review?.version !== "instruction-context-review-2") {
    return "This review was prepared with older checks and cannot be published. Choose Do not publish, then run the instruction-context review again.";
  }
  const changes = list(review.review_changes);
  if (!changes.length) return "This review contains no verified instruction-context changes. It cannot be published.";
  const allowedTypes = new Set(["instruction", "order", "work_plan"]);
  for (const change of changes) {
    if (!allowedTypes.has(change.fact_type)) {
      return "This review includes a non-instruction record. It cannot be published. Keep the current patient information and run the review again.";
    }
    if (JSON.stringify(change.previous_transition || null) !== JSON.stringify(change.current_transition || null)) {
      return "This review changes a recorded stage or handover. It cannot be published as an instruction-context update.";
    }
    const scope = change.current_scope;
    if (!scope || !list(scope.evidence_quotes).some((quote) => typeof quote === "string" && quote.trim())
        || !list(scope.context_evidence).some((quote) => typeof quote === "string" && quote.trim())) {
      return "At least one proposed instruction context has no complete supporting passage. It cannot be published.";
    }
  }
  return "";
}

function renderReview() {
  state.scopeReviewBlockReason = null;
  const content = elements["pathway-content"];
  content.replaceChildren();
  content.setAttribute("aria-busy", "false");
  elements["page-title"].textContent = "Pathway review";
  elements["page-meta"].textContent = [state.selectedCase?.name || "Care record", state.patientId].filter(Boolean).join(" · ");
  elements["record-version"].textContent = "Patient pathway changes only after confirmation";
  if (state.reviewOperationError) {
    const failure = node("section", "review-operation-error"); failure.setAttribute("role","alert");
    failure.append(node("strong","",state.reviewOperationError.conflict ? "This proposal needs to be refreshed" : "The last action did not complete"),node("p","",state.reviewOperationError.message));
    const retry = node("button","text-button","Refresh review and keep my draft"); retry.type = "button";
    retry.addEventListener("click", async () => { if (state.busy) return; const loaded = await refreshPatient(); if (loaded) { state.reviewOperationError = null; renderPathway(); updateControls(); } });
    failure.append(retry); content.append(failure);
  }
  if (state.reviewError) {
    content.append(emptyState("The review list could not be opened.", "Refresh the record to try again. The patient pathway remains available."));
    return;
  }
  const proposal = reviewProposal();
  if (!proposal) {
    const complete = usesDemoState() ? state.demoReady && state.demo?.status === "complete" : Boolean(state.view?.version) && !hasNextDelivery();
    let title = complete ? "All records in this story have arrived." : "Ready for the next record.";
    let message = complete ? "No review is waiting. The patient page shows only what you published. Reset this case when you want to start again."
      : isImportedStory() ? "Add another original record when new care information arrives. Review its changes here before publishing."
        : "Enter one record at a time. Any pathway change will appear here before it is published to the patient.";
    if (usesDemoState()) {
      title = complete ? "This demo has been reviewed." : "Ready for the next update.";
      message = complete ? "All updates have been reviewed. The patient page shows only what you published. Use Review patient journey to look back, or Open simulation controls."
        : "Generate the next patient update above. Review its changes here before publishing to the patient.";
      if (!state.demoReady) { title = "Confirm the current demo first."; message = "Use Refresh to retrieve the current position before continuing or changing this demo."; }
      else if (state.demoSubmitting || state.demo.status === "generating") { title = "The current patient update is being prepared."; message = "You can refresh this page. The current simulation and position are saved; a proposal will appear here when it is ready."; }
      else if (["failed", "interrupted"].includes(state.demo.status) && !state.demo.requires_restart) { title = "Retry the unfinished record."; message = "Retry the same record above to continue at the saved position. These changes have not been published."; }
      else if (state.demo.status === "unknown") { title = "The earlier demo could not be identified."; message = "Existing patient information is kept. Reset this case explicitly when you are ready to start a new demo."; }
      else if (state.demo.status === "awaiting_review") { title = "The review is being retrieved."; message = "Refresh to open the pending proposal. Generate and switch stay unavailable until this update is reviewed."; }
      else if (state.demo.requires_restart) { title = "Your earlier simulation is kept."; message = "Open Change scenario or import history and restart when you are ready. This starts individual updates from the beginning; it does not clear anything until you confirm."; }
      else if (state.demo.last_receipt?.outcome === "duplicate") { title = "This record was already received."; message = "No new review or publication is needed. The patient pathway is unchanged. Continue with the next record when available."; }
      else if (state.demo.last_receipt?.outcome === "no_visible_change") { title = "Record received without a new proposal."; message = "No new review or publication was created. The patient pathway is unchanged. Continue with the next record when available."; }
      else if (receivesSourceRecords()) { title = complete ? "Every record has arrived." : "Ready for the next record."; message = complete ? "No review is waiting. The patient page shows only what you published. Choose another demo or explicitly replay this one."
        : "Generate one patient update above. Review what it changes before publishing to the patient."; }
    }
    const empty = emptyState(title, message);
    content.append(empty);
    if (state.view?.version) {
      const current = node("p", "clinician-current-note", "The patient page is showing the latest published pathway.");
      if (state.view.as_of) current.append(node("span", "", ` Last published ${formatDate(state.view.as_of)}.`));
      content.append(current);
      const wording = node("section", "review-wording-option");
      wording.append(node("h2", "review-section-title", "Make existing patient wording clearer"),
        node("p", "quiet-copy", "Automatically simplify the wording already in this pathway. Care facts and your saved edits stay in place. Review the proposed wording before the patient sees it."));
      const prepare = node("button", "button button-secondary", "Prepare clearer wording");
      prepare.type = "button"; prepare.disabled = state.busy;
      prepare.addEventListener("click", () => submitPathwayJob(`/api/patients/${encodeURIComponent(state.patientId)}/wording-review`, {}, {wordingOnly:true, message:"Making existing patient wording easier to read."}));
      const scope = node("div", "review-scope-option");
      scope.append(node("p", "quiet-copy", "Check which earlier instructions still apply. Changes need review before publication."));
      const checkScope = node("button", "button button-secondary", "Review instruction context");
      checkScope.type = "button"; checkScope.disabled = state.busy || Boolean(state.refreshingPatient);
      checkScope.addEventListener("click", () => submitPathwayJob(`/api/patients/${encodeURIComponent(state.patientId)}/scope-review`, {},
        {scopeOnly:true,message:"Checking context in the original instructions."}));
      scope.append(checkScope); wording.append(prepare,scope); content.append(wording);
    }
    return;
  }

  const proposedView = proposal.view || proposal.pathway || proposal.proposed_view || proposal.proposed_pathway || state.review?.proposed || state.review?.proposed_view || state.review?.proposed_pathway;
  const currentView = state.review?.current || state.review?.current_view || state.review?.published_view || state.view;
  const wordingOnly = Boolean(proposedView?.wording_review && proposedView.wording_review.id !== currentView?.wording_review?.id);
  const scopeOnly = Boolean(proposedView?.scope_review && proposedView.scope_review.id !== currentView?.scope_review?.id);
  state.scopeReviewBlockReason = scopeOnly ? scopeReviewPublicationIssue(proposedView.scope_review) : null;
  const diff = reviewDiff(currentView, proposedView, { wordingOnly });
  const lastUpdate = proposedView?.last_update || {};
  const publication = lastUpdate.patient_delta;
  const reported = publication?.changes || state.review?.changes || {};
  const editedIds = new Set(list(state.review?.edits).map((edit) => edit.activity_id));
  const idsFor = (key) => new Set(list(reported[key]).map((item) => typeof item === "string" ? item : textValue(item.id || item.activity_id)));
  if (!wordingOnly && !scopeOnly && Array.isArray(reported.added)) diff.added = diff.added.filter((activity) => idsFor("added").has(activity.id));
  if (!wordingOnly && !scopeOnly && Array.isArray(reported.updated)) diff.updated = diff.updated.filter((activity) => idsFor("updated").has(activity.id) || editedIds.has(activity.id));
  if (!wordingOnly && !scopeOnly && Array.isArray(reported.removed)) diff.removed = diff.removed.filter((activity) => idsFor("removed").has(activity.id));
  const documentKeys = new Set((scopeOnly ? list(proposedView.scope_review.review_changes).map((change) => change.source_key) : [...
    list(lastUpdate.source_keys),
    ...list(lastUpdate.documents).map((document) => document.key),
    ...list(proposal.source_keys),
  ]).filter(Boolean));
  const sources = list(state.review?.source_records).length ? list(state.review.source_records) : list(state.review?.sources).length ? list(state.review.sources) : state.sources.filter((source) => documentKeys.has(source.key));
  const publicationKeys = new Set(list(state.review?.publication_source_keys || publication?.source_keys));
  const knownSources = new Map([...state.sources, ...list(state.review?.publication_source_records), ...sources].map((source) => [source.key, source]));
  const earlierSources = [...publicationKeys].filter((key) => !documentKeys.has(key)).map((key) => knownSources.get(key)).filter(Boolean);
  // 变化证据包含被替代的旧记录；刚收到几份以同页的实际收件清单为准。
  const recordCount = sources.length;
  const intro = node("section", "review-intro");
  const introCopy = node("div");
  introCopy.append(node("p", "eyebrow", scopeOnly ? "Original instruction context" : wordingOnly ? "Patient wording" : "Pathway update"), node("h2", "", scopeOnly ? "Instruction context ready to review" : wordingOnly ? "Clearer wording ready to review" : recordCount ? `${recordCount} ${recordCount === 1 ? "record received" : "records received"}` : "Previously received information ready for review"));
  introCopy.append(node("p", "", scopeOnly ? "Check the context and supporting paragraphs below. This clarifies the original records; it does not mean your care team has just changed treatment. The patient page stays unchanged until publication." : wordingOnly ? "Only patient wording is being updated. No new clinical records, appointments or treatment changes were added. Check the before-and-after wording below before publishing." : "Check all proposed changes below. The patient will see them only after you publish."));
  if (scopeOnly) introCopy.append(scopeReviewSummary(proposedView.scope_review));
  if (wordingOnly && (proposedView.wording_review.remaining_fact_count || proposedView.wording_review.failed_sources)) introCopy.append(node("p", "review-extra", "Some wording could not be safely simplified and has been retained. Check the flagged terms in the proposed patient view."));
  if (!wordingOnly && !scopeOnly && [...publicationKeys].some((key) => !documentKeys.has(key))) introCopy.append(node("p", "", "This proposal also includes earlier records that have not been published. Publishing shares the full proposal, including those earlier changes."));
  intro.append(introCopy, node("span", "review-revision", wordingOnly || scopeOnly ? `Prepared ${formatSystemMetadataTime(proposal.created_at)}` : `Received ${formatSystemMetadataTime(lastUpdate.received_at || proposal.created_at)}`));
  content.append(intro);

  const body = node("div", "review-workspace");
  const primary = node("div", "review-primary");
  const changes = node("div", "review-changes");
  changes.append(node("h2", "review-section-title", "What publishing will change for the patient"));
  const eventCandidate = reviewEventCandidate(state.review?.patient_content_candidate || proposedView?.patient_content_candidate);
  if (eventCandidate && !scopeOnly) changes.append(eventCandidate);
  if (scopeOnly) changes.append(instructionScopeReviewChanges(proposedView.scope_review));
  list(proposedView?.wording_edit_conflicts).forEach((conflict) => {
    const saved = node("aside", "review-extra");
    saved.append(node("strong", "", "Earlier clinician wording needs checking"), node("p", "", conflict.message));
    Object.entries(conflict.saved_wording || {}).forEach(([field,value]) => saved.append(node("p", "", `${human(field)}: ${value}`)));
    changes.append(saved);
  });
  (scopeOnly ? [] : [reviewGroup("Added to the pathway", "added", diff.added, { wordingOnly }), reviewGroup("Changed", "updated", diff.updated, { wordingOnly }), reviewGroup("Removed from the plan", "removed", diff.removed, { wordingOnly })])
    .filter(Boolean).forEach((section) => changes.append(section));
  if (!scopeOnly && !diff.added.length && !diff.updated.length && !diff.removed.length) {
    changes.append(node("p", "quiet-copy", "The proposed pathway has no visible differences from the confirmed pathway. Existing steps remain unchanged."));
  }
  if (!scopeOnly && diff.unchanged.length) {
    const unchanged = node("details", "review-unchanged");
    unchanged.append(node("summary", "", `${diff.unchanged.length} existing steps stay the same`));
    const listNode = node("ul");
    diff.unchanged.forEach((activity) => listNode.append(node("li", "", `${activity.title || "Care activity"} · ${activity._track_title}`)));
    unchanged.append(listNode);
    changes.append(unchanged);
  }

  const evidence = node("aside", "review-sources");
  evidence.append(node("h2", "review-section-title", scopeOnly ? "Original records for this context review" : wordingOnly ? "Original evidence is preserved" : sources.length === 1 ? "Record received this time" : "Records received this time"));
  if (scopeOnly) evidence.append(node("p", "quiet-copy", "No new records were received. Each context change below identifies its original record version and supporting paragraph."));
  else if (wordingOnly) evidence.append(node("p", "quiet-copy", "Open a changed step's evidence to compare the patient wording with the original record. No records were received during this wording review."));
  else if (!sources.length) evidence.append(node("p", "quiet-copy", "The record list for this update could not be matched. Open a changed step to see its linked evidence."));
  else sources.forEach((source) => evidence.append(reviewSourceItem(source)));
  if (!wordingOnly && !scopeOnly && earlierSources.length) {
    const earlier = node("details", "review-unchanged");
    earlier.append(node("summary", "", `${earlierSources.length} earlier ${earlierSources.length === 1 ? "record" : "records"} also included`));
    earlierSources.forEach((source) => earlier.append(reviewSourceItem(source)));
    evidence.append(earlier);
  }
  primary.append(evidence,changes); body.append(primary);
  const preview = node("aside", "review-preview");
  if (scopeOnly) { preview.id = "review-patient-preview"; preview.tabIndex = -1; }
  preview.append(node("span","review-preview-label","Preview — not published"),node("h2","","What your patient will see"),node("p","","This uses the saved proposal and the same patient page components. Unsaved edits are not included. Contact requests cannot be sent from this preview."));
  if (scopeOnly) preview.append(node("p", "", "This preview opens My care, where the instruction context is shown."));
  const sizes = node("div","review-preview-sizes"); sizes.setAttribute("role","group"); sizes.setAttribute("aria-label","Patient preview layout");
  const setPreviewLayout = (layout) => {
    state.reviewPreviewLayout = layout; body.dataset.previewLayout = layout;
    sizes.querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed",String(button.dataset.layout === layout)));
  };
  [["phone","Phone"],["desktop","Full workspace width"]].forEach(([layout,label]) => {
    const button = node("button","button button-secondary",label); button.type="button"; button.dataset.layout=layout;
    button.addEventListener("click",() => setPreviewLayout(layout)); sizes.append(button);
  }); preview.append(sizes); setPreviewLayout(state.reviewPreviewLayout || "phone");
  const previewHost = node("div","review-preview-host");
  state.previewReady = false;
  const previewFeedback = node("p","review-preview-status","Opening the saved proposal preview…"); previewFeedback.setAttribute("role","status");
  preview.append(previewFeedback);
  const frame = node("iframe","review-preview-frame");
  frame.title = `Unpublished patient preview for ${state.selectedCase?.name || "this patient"}`;
  frame.setAttribute("sandbox","allow-scripts allow-same-origin");
  frame.src = `/patient/${encodeURIComponent(state.patientId)}${scopeOnly ? "/care" : ""}?preview_proposal=${encodeURIComponent(proposal.proposal_id)}&preview_edits=${list(state.review?.edits).length}`;
  previewHost.append(frame); preview.append(previewHost); body.append(preview);
  content.append(body);

  const actions = node("section", "review-actions");
  if (scopeOnly) { actions.id = "review-publication-decision"; actions.tabIndex = -1; }
  const actionCopy = node("div");
  if (state.scopeReviewBlockReason) {
    const blocked = node("p", "review-operation-error", state.scopeReviewBlockReason); blocked.setAttribute("role", "alert");
    actionCopy.append(node("h2", "", "This review cannot be published"), blocked);
  } else actionCopy.append(node("h2","","Publish this saved update?"),node("p","","The patient page changes only after publication. Review the source, specific changes and patient preview first."));
  actions.append(actionCopy);
  const rejection = node("details","review-rejection"); rejection.append(node("summary","","Add a reason for not publishing (optional)"));
  const noteLabel = node("label", "review-note-label", "Reason for not publishing");
  const note = node("textarea", "review-note");
  note.id = "review-note";
  note.rows = 2;
  note.maxLength = 500;
  note.value = window.ClinicianReview.decisionNote(state.patientId,proposal.proposal_id);
  note.addEventListener("input", () => window.ClinicianReview.decisionNote(state.patientId,proposal.proposal_id,note.value));
  noteLabel.htmlFor = note.id;
  noteLabel.append(note); rejection.append(noteLabel);
  const buttons = node("div", "review-action-buttons");
  const reject = node("button", "button button-reject", "Do not publish");
  reject.type = "button";
  reject.addEventListener("click", () => decideReview("reject", textValue(note.value).trim()));
  const confirm = node("button", "button button-confirm", "Publish update");
  confirm.type = "button";
  confirm.disabled = Boolean(state.scopeReviewBlockReason);
  confirm.addEventListener("click", () => decideReview("confirm"));
  buttons.append(reject, confirm);
  actions.append(buttons,rejection);
  content.append(actions);
}

async function decideReview(decision, note = "") {
  if (state.busy) return;
  const proposal = reviewProposal();
  const drafts = window.ClinicianReview.pending(state.patientId,proposal?.proposal_id);
  if (drafts.length) {
    notice("There are unsaved wording changes. Save or discard them in the open editor before publishing or rejecting this update.",true);
    const editor = [...document.querySelectorAll(".review-edit")].find((item) => item.dataset.activityId === drafts[0].activity);
    if (editor) { editor.open = true; editor.querySelector("input")?.focus(); }
    return;
  }
  const patient = state.patientId;
  const id = encodeURIComponent(patient || "");
  const endpoint = decision === "confirm" ? "confirm" : "reject";
  const body = { proposal_id: proposal?.proposal_id || proposal?.id, note, expected_edit_count:list(state.review?.edits).length };
  if (!body.proposal_id) { notice("This update has no review identifier. Refresh the record and try again.", true); return; }
  if (state.reviewOperationError?.conflict) { notice("Refresh the review before deciding. Nothing has been published.",true); return; }
  if (decision === "confirm" && state.scopeReviewBlockReason) { notice(state.scopeReviewBlockReason, true); return; }
  if (decision === "confirm" && !state.previewReady) { notice("Wait for the saved patient preview to open before publishing. If it cannot open, refresh the review.",true); return; }
  state.busy = true;
  state.reviewOperationError = null;
  updateControls();
  try {
    await api(`/api/patients/${id}/review/${endpoint}`, { method: "POST", body: JSON.stringify(body) });
    if (state.patientId !== patient) return;
    const refreshed = await refreshPatient({ quiet: true });
    window.ClinicianReview.decisionNote(patient,body.proposal_id,"");
    const message = decision === "confirm"
      ? `Update published.${refreshed ? " The patient page now shows this saved update." : " The workspace could not refresh; use Refresh to see its current state."}`
      : `Update not published. The patient's previously published care remains unchanged.${refreshed ? "" : " Use Refresh to update this workspace."}`;
    notice(message);
    announce(message);
  } catch (error) {
    if (state.patientId !== patient) return;
    state.reviewOperationError = {message:`This action did not complete. ${error.message} No publication has been confirmed. Refresh the review to check the current state.`,conflict:/out of date|no longer pending|changed|conflict/i.test(error.message)};
    renderPathway(); notice(state.reviewOperationError.message,true);
  } finally {
    state.busy = false;
    updateControls();
  }
}

function showDrawer(title, eyebrow, trigger) {
  if (typeof PatientUI !== "undefined") PatientUI.releaseDetails();
  elements["drawer-title"].textContent = title;
  elements["drawer-eyebrow"].textContent = eyebrow;
  elements["drawer-body"].replaceChildren();
  if (state.role === "patient" && elements["drawer-heading"]) elements["drawer-body"].append(elements["drawer-heading"]);
  if (!elements["detail-dialog"].open) {
    state.returnFocus = trigger || document.activeElement;
    elements["detail-dialog"].showModal();
    document.body.style.overflow = "hidden";
  }
  elements["detail-dialog"].scrollTop = 0;
  elements["drawer-body"].scrollTop = 0;
}

function drawerSection(title) {
  const section = node("section", "drawer-section");
  section.append(node("h3", "", title));
  return section;
}

function detailGrid(entries) {
  const grid = node("dl", "detail-grid");
  entries.filter(([, value]) => value !== undefined && value !== null && value !== "").forEach(([label, value]) => { grid.append(node("dt", "", label), node("dd", "", textValue(value))); });
  return grid;
}

function sourceTitle(source) {
  const payload = source.sourcePayload || source.source_payload || {};
  return textValue(payload.title || source.title || source.document_title, human(payload.documentType || payload.document_type || payload.resourceType) || source.key || "Clinical record");
}

function sourceButton(key, callback) {
  const source = state.sources.find((item) => item.key === key);
  const button = node("button", "source-chip", source ? `Source: ${sourceTitle(source)}` : `Source: ${key}`);
  button.type = "button";
  button.addEventListener("click", () => openSource(key, callback));
  return button;
}

function findExactSourceRecord(reference) {
  if (!reference?.source_key || !reference.source_revision || !Array.isArray(reference.source_identity)
    || reference.source_identity.length !== 3 || !reference.source_identity.every((part) => typeof part === "string" && part.length)) return null;
  const matches = state.sources.filter((source) => source.key === reference.source_key
    && (source.revisionId || source.source_revision || source.revision_id) === reference.source_revision
    && JSON.stringify(source.identity && [source.identity.systemId,source.identity.sourcePatientId,source.identity.recordId])
      === JSON.stringify(reference.source_identity));
  // 即使key、身份和版本相同，多份来源仍可能正文冲突；不能猜哪份是真正原文。
  return matches.length === 1 ? matches[0] : null;
}

function openSources(trigger) {
  showDrawer("Clinical source records", "The evidence library", trigger);
  const body = elements["drawer-body"];
  if (!state.sources.length) body.append(node("p", "drawer-empty", "No source records have been received for this patient yet."));
  state.sources.forEach((source) => {
    const button = node("button", "source-entry");
    button.type = "button";
    button.append(node("strong", "", sourceTitle(source)), node("span", "", [formatDate(source.clinicalTime || source.clinical_time), human(source.operation), source.revisionId ? `Revision ${source.revisionId}` : ""].filter(Boolean).join(" · ")));
    button.addEventListener("click", () => openSource(source.key, () => openSources()));
    body.append(button);
  });
}

function openSource(key, back, exactReference = null) {
  if (document.body.dataset.presentation === "patient" && typeof PatientUI !== "undefined") { PatientUI.openSource(key, back); return; }
  const source = exactReference ? exactReference.source_key === key ? findExactSourceRecord(exactReference) : null
    : state.sources.find((item) => item.key === key);
  showDrawer(source ? sourceTitle(source) : "Source record", "Clinical source");
  const body = elements["drawer-body"];
  if (back) {
    const button = node("button", "text-button drawer-back", "← Back to previous view");
    button.type = "button";
    button.addEventListener("click", back);
    body.append(button);
  }
  if (!source) { body.append(node("p", "drawer-empty", exactReference
    ? "The exact original record version could not be identified uniquely. No other version has been opened. Refresh the review to check its evidence."
    : `Source ${key} is linked to this step but is not available in the received source library.`)); return; }
  const payload = source.sourcePayload || source.source_payload || {};
  const context = node("div", "source-reading-context");
  context.append(node("p", "", formatDate(source.clinicalTime || source.clinical_time) || "Clinical date not recorded"));
  const author = [human(source.authorRole || source.author_role), source.organizationId || source.organization_id].filter(Boolean).join(" · ");
  if (author) context.append(node("p", "", author));
  body.append(context);
  if (source.is_head === false || source.active === false) {
    const status = node("p", "source-reading-status");
    status.textContent = [source.is_head === false ? "Earlier source version — not the current revision." : "",
      source.active === false ? "This source is marked inactive." : ""].filter(Boolean).join(" ");
    body.append(status);
  }
  const documentSection = drawerSection("Source document");
  documentSection.classList.add("source-reading-document");
  const content = payload.content || payload.text || payload.body || payload.note;
  if (typeof content === "string") documentSection.append(node("div", "source-content", content));
  else if (Array.isArray(content)) content.forEach((part) => documentSection.append(node("p", "source-content", textValue(part.text || part.content || part))));
  else documentSection.append(node("p", "drawer-empty", "This source was received as structured clinical data. Expand its fields below to inspect the original values."));
  body.append(documentSection);
  const background = node("details", "payload-tree source-background");
  background.append(node("summary", "", "Source background and version"),
    detailGrid([["Source key", source.key], ["Source system", source.identity?.systemId], ["Patient at source", source.identity?.sourcePatientId], ["Record ID", source.identity?.recordId], ["Revision", source.revisionId], ["Previous revision", source.predecessorRevisionId], ["Operation", human(source.operation)], ["Author role", human(source.authorRole || source.author_role)], ["Clinical time", formatDate(source.clinicalTime || source.clinical_time)], ["Authored", formatDate(source.authoredAt || source.authored_at)], ["Received", formatSystemMetadataTime(source.received_at || source.receivedAt)], ["Revision effective", formatDate(source.revisionEffectiveAt)], ["Current revision", source.is_head === undefined ? null : source.is_head ? "Yes" : "No"], ["Active record", source.active === undefined ? null : source.active ? "Yes" : "No"], ["Organisation", source.organizationId], ["Unit", source.unitId]]));
  const fields = node("details", "payload-tree");
  fields.append(node("summary", "", "Original source fields"), node("pre", "", JSON.stringify(payload, null, 2)));
  body.append(background, fields);
}

async function refreshPlayback({step = null, kind = null, page = null, expectedId = undefined, announce: shouldAnnounce = false, historyMode = "replace"} = {}) {
  if (!state.playbackMode || !state.patientId) return false;
  const token = ++state.loadToken;
  const reviewShell = elements["playback-review-shell"];
  if (reviewShell?.contains(document.activeElement)) state.playbackFocusAfterLoad = document.activeElement.dataset.playbackControl || null;
  state.playbackTransitioning = true;
  const query = new URLSearchParams(window.location.search);
  const mode = kind || state.playbackKind || "source";
  const requestedPage = page || (step === null ? playbackPageFromLocation() : state.patientPage);
  const requestedId = expectedId !== undefined ? expectedId : step === null
    ? query.get("playback_id") : mode === state.playbackKind ? state.playbackManifest?.playback_id : null;
  const requestedStep = step === null ? Number(query.get("step") || "0") : Number(step);
  const patient = encodeURIComponent(state.patientId);
  elements["pathway-content"].setAttribute("aria-busy", "true");
  renderPatientPlaybackShell();
  const clinicianControls = elements["pathway-content"].querySelector(".playback-controls");
  if (clinicianControls) clinicianControls.inert = true;
  try {
    if (step === null && query.has("mode") && !["source", "published"].includes(query.get("mode"))) {
      throw invalidPlaybackLink("This review mode is not available. Open the latest journey to continue.");
    }
    const otherMode = mode === "source" ? "published" : "source";
    const previousCounts = state.playbackCounts?.patient_id === state.patientId ? state.playbackCounts : {};
    const needsCounts = state.role === "patient" && previousCounts[otherMode] === undefined;
    const [manifest, otherManifest] = await Promise.all([
      api(`/api/patients/${patient}/playback?mode=${encodeURIComponent(mode)}`),
      needsCounts ? api(`/api/patients/${patient}/playback?mode=${encodeURIComponent(otherMode)}`).catch(() => null) : Promise.resolve(null),
    ]);
    if (token !== state.loadToken) return false;
    const playbackCounts = {
      ...previousCounts,
      patient_id: state.patientId,
      [mode]: Number(manifest.total || 0),
      ...(otherManifest ? {[otherMode]: Number(otherManifest.total || 0)} : {}),
    };
    const loadedKind = manifest.kind || mode;
    if (loadedKind !== mode || (manifest.patient_id && manifest.patient_id !== state.patientId)
      || !manifest.playback_id || !Number.isInteger(manifest.total) || manifest.total < 0) {
      throw new Error("This journey could not be confirmed. Please try again.");
    }
    if (requestedId && requestedId !== manifest.playback_id) {
      throw invalidPlaybackLink("This review link is out of date. Open the latest journey to continue.");
    }
    if (!Number.isInteger(requestedStep) || requestedStep < 0 || requestedStep >= Number(manifest.total || 0)) {
      throw invalidPlaybackLink("This step is not available in this journey. Open the latest journey to choose a step.");
    }
    const selected = requestedStep;
    const payload = await api(`/api/patients/${patient}/playback/${selected}?mode=${encodeURIComponent(loadedKind)}&playback_id=${encodeURIComponent(manifest.playback_id)}`);
    if (token !== state.loadToken) return false;
    if (payload.step !== selected || (payload.patient_id && payload.patient_id !== state.patientId)
      || (payload.playback_id && payload.playback_id !== manifest.playback_id)
      || (payload.kind && payload.kind !== loadedKind) || (payload.total !== undefined && payload.total !== manifest.total)
      || !payload.pathway || typeof payload.pathway !== "object" || Array.isArray(payload.pathway)
      || (payload.pathway.patient_id && payload.pathway.patient_id !== state.patientId)) {
      throw new Error("This step could not be confirmed. Please try again.");
    }
    // Playback renders one historical step, so the normal patient source list
    // cannot be reused blindly. Keep only the approved source records that
    // belong to this step; otherwise every "Care record" link has no document
    // to open even though the step contains its source key.
    let publishedSources = [];
    try {
      const sourcePayload = await api(`/api/patients/${patient}/published-sources`);
      publishedSources = list(sourcePayload?.sources);
    } catch {
      // The patient-facing step remains usable when the source library is
      // temporarily unavailable. The metadata fallback below still lets a
      // source with inline content be read.
    }
    if (token !== state.loadToken) return false;
    // Keep the displayed directory, step and patient content together while
    // the next view loads. Help can re-render the toolbar during this wait.
    const contextKey = JSON.stringify([state.patientId, loadedKind, manifest.playback_id, payload.step, requestedPage]);
    if (state.playbackContext?.key !== contextKey && typeof PatientUI !== "undefined") PatientUI.resetDetails();
    state.playbackCounts = playbackCounts;
    state.playbackManifest = manifest;
    state.playbackKind = loadedKind;
    state.playbackStep = payload.step;
    state.playbackMeta = payload.step_meta || null;
    state.patientPage = requestedPage;
    state.view = payload.pathway || null;
    const sourceDocuments = state.view?.source_documents || {};
    const stepKeys = new Set(mode === "source"
      ? [...list(state.view?.source_state?.current_keys), ...Object.keys(sourceDocuments)]
      : Object.keys(sourceDocuments));
    const available = new Map(publishedSources.map((source) => [source.key, source]));
    Object.entries(sourceDocuments).forEach(([key, metadata]) => {
      if (available.has(key) || !metadata || typeof metadata !== "object") return;
      // `source_documents` is intentionally a patient-safe metadata projection,
      // but it still contains enough original text for a read-only fallback.
      available.set(key, {
        ...metadata,
        key,
        revisionId: metadata.revisionId || metadata.source_revision,
        sourcePayload: metadata.sourcePayload || {
          documentType: metadata.documentType,
          content: metadata.content,
        },
      });
    });
    state.sources = [...stepKeys].map((key) => available.get(key)).filter(Boolean);
    state.selectedCase = {id: state.patientId, patient_id: state.patientId, name: state.view?.patient_name || "Published pathway"};
    state.playbackTransitioning = false;
    state.playbackVisibleChange = null;
    notice("");
    updatePlaybackUrl(state.playbackStep, {push: historyMode === "push"});
    state.playbackContext = {key: contextKey, url: window.location.href};
    setupPlaybackChannel();
    renderPathway();
    const nextPatientText = document.querySelector("#pathway-content .patient-page-content")?.innerText?.trim() || "";
    const previousSnapshot = state.playbackRenderSnapshot;
    if (previousSnapshot && previousSnapshot.step !== state.playbackStep && previousSnapshot.kind === state.playbackKind
      && previousSnapshot.page === state.patientPage && previousSnapshot.id === manifest.playback_id) {
      state.playbackVisibleChange = {
        compared: true,
        changed: previousSnapshot.text !== nextPatientText,
        from: previousSnapshot.step,
        to: state.playbackStep,
      };
    } else state.playbackVisibleChange = {compared: false, changed: null, from: null, to: state.playbackStep};
    state.playbackRenderSnapshot = {kind: state.playbackKind, step: state.playbackStep, page: state.patientPage, id: manifest.playback_id, text: nextPatientText};
    renderPatientPlaybackShell();
    if (state.role === "clinician") broadcastPlaybackStep();
    else requestPlaybackSync();
    if (shouldAnnounce) announce(`${state.playbackKind === "source" ? "Journey review, step" : "Published page archive, page"} ${state.playbackStep + 1} of ${manifest.total}.`);
    return true;
  } catch (error) {
    if (token !== state.loadToken) return false;
    state.playbackTransitioning = false;
    state.playbackVisibleChange = {error: true};
    elements["pathway-content"].setAttribute("aria-busy", "false");
    if (clinicianControls) clinicianControls.inert = false;
    if (state.playbackContext) window.history.replaceState(null, "", state.playbackContext.url);
    const message = error.message.startsWith("The generator server could not be reached")
      ? "This step could not be loaded. Check your connection, then try again." : error.message;
    if (!state.playbackContext) {
      elements["page-title"].textContent = "Journey review";
      elements["page-meta"].textContent = "No step is open.";
      elements["pathway-content"].replaceChildren(emptyState("This review could not be opened.", "Use the options above to continue."));
    }
    const recovery = node("div", "playback-recovery");
    const retry = node("button", "button button-secondary", "Try this step again"); retry.type = "button";
    retry.addEventListener("click", () => refreshPlayback({step: requestedStep, kind: mode, page: requestedPage, expectedId: requestedId, historyMode, announce: true}));
    const latest = node("a", "patient-link", "Open latest journey");
    latest.href = `/patient/${patient}/playback?step=0${requestedPage !== "home" ? `&section=${encodeURIComponent(requestedPage)}` : ""}`;
    if (!error.invalidReviewLink) recovery.append(retry);
    recovery.append(latest);
    renderPatientPlaybackShell();
    notice(message, true);
    elements["notice"].append(recovery);
    return false;
  }
}

function renderPlaybackClinician() {
  const content = elements["pathway-content"];
  content.setAttribute("aria-busy", "false");
  const manifest = state.playbackManifest;
  if (!manifest || !state.view) {
    content.replaceChildren(emptyState("No playback is available.", "Publish at least one patient-facing version before opening playback."));
    return;
  }
  const stepMeta = manifest.steps?.[state.playbackStep] || state.playbackMeta || {};
  const sourceMode = manifest.kind === "source";
  const wrapper = node("section", "playback-workspace");
  const intro = node("div", "playback-intro");
  intro.append(node("p", "eyebrow", "Patient journey review"), node("h2", "", `Step ${state.playbackStep + 1} of ${manifest.total}`),
    node("p", "playback-description", sourceMode
      ? "Review the complete journey one step at a time. This read-only view does not change records."
      : "This shows saved patient pages. It is read-only and does not change records."));
  const meta = node("dl", "playback-meta");
  const metaRows = sourceMode
    ? [["Record", stepMeta.record_title || "Care record"], ["Record date", stepMeta.authored_at || stepMeta.clinical_time ? playbackPublishedLabel(stepMeta.authored_at || stepMeta.clinical_time) : "Not recorded"], ["Playback", "Reconstructed from approved facts"]]
    : [["Published", stepMeta.published_at ? playbackPublishedLabel(stepMeta.published_at) : "Not recorded"], ["Source revision", stepMeta.source_revision], ["Publication", stepMeta.proposal_id || "Not recorded"]];
  metaRows
    .forEach(([label, value]) => { meta.append(node("dt", "", label), node("dd", "", value)); });
  intro.append(meta); wrapper.append(intro);
  const controls = node("div", "playback-controls");
  const previous = node("button", "button button-secondary", "Previous step"); previous.type = "button"; previous.disabled = state.playbackStep <= 0;
  previous.addEventListener("click", () => setPlaybackStep(state.playbackStep - 1));
  const next = node("button", "button button-primary", "Next step"); next.type = "button"; next.disabled = state.playbackStep >= Number(manifest.total) - 1;
  next.addEventListener("click", () => setPlaybackStep(state.playbackStep + 1));
  const jumpLabel = node("label", "playback-jump-label", "Jump to a step");
  const jump = document.createElement("select"); jump.className = "playback-jump"; jump.setAttribute("aria-label", "Show published version");
  jump.setAttribute("aria-label", "Jump to a step");
  list(manifest.steps).forEach((item) => {
    const label = sourceMode
      ? `Step ${item.step + 1} · ${item.record_title || item.source_key || "Patient update"}`
      : `Saved page ${item.step + 1} · ${item.published_at ? playbackPublishedLabel(item.published_at) : "Date not recorded"}`;
    const option = node("option", "", label); option.value = String(item.step); option.selected = item.step === state.playbackStep; jump.append(option);
  });
  jump.addEventListener("change", () => setPlaybackStep(Number(jump.value)));
  const modeLabel = node("label", "playback-jump-label", "Review mode");
  const mode = document.createElement("select"); mode.className = "playback-jump"; mode.setAttribute("aria-label", "Playback view");
  [["source", `Complete journey (${state.playbackCounts?.source ?? manifest.total} steps)`], ["published", `Published pages (${state.playbackCounts?.published ?? "saved versions"})`]].forEach(([value, label]) => {
    const option = node("option", "", label); option.value = value; option.selected = value === state.playbackKind; mode.append(option);
  });
  mode.addEventListener("change", () => setPlaybackKind(mode.value));
  controls.append(previous, next, modeLabel, mode, jumpLabel, jump); wrapper.append(controls);
  const linkPanel = node("div", "playback-link-panel");
  linkPanel.append(node("strong", "", "Patient view"), node("p", "", "Open the same step in the patient view."));
  const syncStatus = node("p", `playback-sync-status${state.playbackPeerConnected ? " is-connected" : state.playbackPeerSyncing ? " is-loading" : ""}`);
  syncStatus.setAttribute("role", "status");
  syncStatus.textContent = playbackSyncStatusText();
  linkPanel.append(syncStatus);
  const link = node("a", "button button-outline", "Open patient view"); link.href = playbackPatientUrl(); link.target = "_blank"; link.rel = "noopener"; linkPanel.append(link); wrapper.append(linkPanel);
  const viewHeading = node("div", "playback-patient-heading"); viewHeading.append(node("h2", "", "What the patient sees"), node("p", "", sourceMode
    ? "This is a safe reconstruction for checking how a source step would be presented. It is not a previously published patient version."
    : "This is the same patient-facing rendering used in the published playback link.")); wrapper.append(viewHeading);
  content.replaceChildren(wrapper);
  const preview = document.createElement("div"); preview.className = "playback-patient-preview"; wrapper.append(preview);
  const current = content.querySelector(".playback-patient-preview");
  current.append(node("p", "playback-preview-note", `Patient view: ${sourceMode ? "source record" : "published version"} ${state.playbackStep + 1} of ${manifest.total}`));
  // Render the existing patient renderer in the same DOM so playback and the
  // real patient link cannot drift into two different presentation systems.
  const originalContent = elements["pathway-content"];
  const originalRole = state.role;
  state.role = "patient";
  elements["pathway-content"] = current;
  try { PatientUI.render(); } finally { elements["pathway-content"] = originalContent; state.role = originalRole; }
  elements["page-title"].textContent = "Pathway playback";
  elements["page-meta"].textContent = sourceMode ? "Read-only reconstruction of each received source record" : "Read-only review of published patient information";
}

async function setPlaybackKind(kind) {
  if (!state.playbackMode || !["source", "published"].includes(kind) || kind === state.playbackKind) return;
  if (state.playbackTransitioning) return;
  state.playbackPeerConnected = false;
  state.playbackPeerSyncing = Boolean(playbackSyncSession);
  state.playbackSyncRequested = false;
  updatePlaybackSyncStatus();
  if (playbackSyncTimer) { window.clearInterval(playbackSyncTimer); playbackSyncTimer = null; }
  await refreshPlayback({step: 0, kind, expectedId: null, announce: true, historyMode: "push"});
}

async function setPlaybackStep(step, {historyMode = "push"} = {}) {
  if (!state.playbackManifest || state.playbackTransitioning) return;
  const target = Number(step);
  if (!Number.isInteger(target) || target < 0 || target >= Number(state.playbackManifest.total)) return;
  if (target === state.playbackStep) return;
  await refreshPlayback({step: target, announce: true, historyMode});
}

function playbackStepDescription(meta, mode) {
  if (!meta) return mode === "source" ? "Source record" : "Published patient view";
  if (mode === "source") return meta.record_title || meta.source_key || "Source record";
  return meta.published_at ? `Published ${playbackPublishedLabel(meta.published_at)}` : "Published patient view";
}

function updatePlaybackToolPlacement() {
  const shell = elements["playback-review-shell"];
  if (!shell) return;
  if (shell.hidden) {
    document.body.classList.remove("has-flow-playback-review");
    document.documentElement.style.removeProperty("--playback-review-height");
    return;
  }
  const height = Math.ceil(shell.getBoundingClientRect().height);
  const flow = height > window.innerHeight * .4;
  const wasFlow = document.body.classList.contains("has-flow-playback-review");
  if (flow !== wasFlow) {
    const page = document.querySelector(".app-shell");
    const active = document.activeElement;
    const focusInTools = shell.contains(active);
    const pageTop = page?.getBoundingClientRect().top || 0;
    document.body.classList.toggle("has-flow-playback-review", flow);
    if (page) { if (flow) page.before(shell); else page.after(shell); }
    if (focusInTools && active?.isConnected) {
      active.focus({preventScroll:true});
      shell.scrollIntoView({block:"nearest"});
    } else if (page && window.scrollY > 0) {
      window.scrollBy(0, page.getBoundingClientRect().top - pageTop);
    }
  }
  document.documentElement.style.setProperty("--playback-review-height", flow ? "0px" : `${height + 24}px`);
}

function renderPatientPlaybackShell() {
  const shell = elements["playback-review-shell"];
  if (!shell) return;
  const active = shell.contains(document.activeElement) ? document.activeElement : null;
  // 加载期间仅在焦点仍停在系统放置的等待位置时恢复原控件。
  // 用户主动移动到退出、帮助或其它链接后，不再抢回其操作位置。
  const restorePendingControl = !state.playbackTransitioning && active === state.playbackLoadingFocus;
  const focusedControl = active ? (restorePendingControl && state.playbackFocusAfterLoad) || active.dataset.playbackControl : null;
  const focusedLink = active?.tagName === "A" ? active.getAttribute("href") : null;
  if (!state.playbackTransitioning) state.playbackFocusAfterLoad = null;
  shell.replaceChildren();
  shell.hidden = !(state.playbackMode && state.role === "patient" && state.playbackManifest);
  document.body.classList.toggle("has-playback-review", !shell.hidden);
  if (shell.hidden) { updatePlaybackToolPlacement(); return; }
  const manifest = state.playbackManifest;
  const total = Number(manifest?.total || 0);
  const step = Number(state.playbackStep || 0);
  const reviewKind = manifest.kind || state.playbackKind;
  const sourceMode = reviewKind === "source";
  const sourceCount = state.playbackCounts?.source;
  const publishedCount = state.playbackCounts?.published;
  const summary = node("div", "playback-review-summary");
  summary.append(node("strong", "playback-review-label", sourceMode ? "Journey review" : "Published page archive"));
  const links = node("div", "playback-review-links");
  const toggle = node("button", "text-button playback-help-toggle", "How to use");
  toggle.dataset.playbackControl = "help";
  toggle.type = "button";
  toggle.setAttribute("aria-controls", "playback-review-help");
  toggle.setAttribute("aria-expanded", String(Boolean(state.playbackToolsExpanded)));
  toggle.addEventListener("click", () => {
    state.playbackFocusAfterLoad = null;
    state.playbackLoadingFocus = null;
    state.playbackToolsExpanded = !state.playbackToolsExpanded;
    renderPatientPlaybackShell();
    shell.querySelector(".playback-help-toggle")?.focus({preventScroll: true});
  });
  const exit = node("a", "patient-link", "Exit review");
  exit.href = patientPageUrl(state.patientPage);
  links.append(toggle, exit);
  summary.append(links);
  const change = node("p", "playback-review-change");
  change.setAttribute("role", "status");
  change.setAttribute("aria-live", "polite");
  if (state.playbackTransitioning) change.textContent = "Loading the selected step…";
  else if (state.playbackVisibleChange?.error) change.textContent = "The selected step could not be loaded. You are still viewing the previous step.";
  else if (!state.playbackVisibleChange?.compared) change.textContent = sourceMode
    ? "Next: move forward. Choose a step to jump."
    : "Saved pages only. Use How to use to open the full journey.";
  else if (state.playbackVisibleChange.changed) change.textContent = `This page changed compared with ${sourceMode ? "step" : "saved page"} ${state.playbackVisibleChange.from + 1}.`;
  else change.textContent = `No visible change from ${sourceMode ? "step" : "saved page"} ${state.playbackVisibleChange.from + 1}. Other pages or details may differ.`;
  const controls = node("div", "patient-playback-controls");
  const previous = node("button", "button button-secondary", "Previous");
  previous.dataset.playbackControl = "previous";
  previous.type = "button"; previous.disabled = step <= 0 || !total || state.playbackTransitioning;
  previous.addEventListener("click", () => setPlaybackStep(step - 1));
  const next = node("button", "button button-primary", "Next");
  next.dataset.playbackControl = "next";
  next.type = "button"; next.disabled = step >= total - 1 || !total || state.playbackTransitioning;
  next.addEventListener("click", () => setPlaybackStep(step + 1));
  const jump = document.createElement("select"); jump.className = "patient-playback-select"; jump.setAttribute("aria-label", sourceMode ? "Choose a step" : "Choose a saved page");
  jump.dataset.playbackControl = "step";
  list(manifest?.steps).forEach((item) => {
    const option = node("option", "", `${sourceMode ? "Step" : "Page"} ${Number(item.step) + 1} of ${total} · ${playbackStepDescription(item, reviewKind)}`);
    option.value = String(item.step); option.selected = Number(item.step) === step; jump.append(option);
  });
  jump.disabled = !total || state.playbackTransitioning;
  jump.addEventListener("change", () => {
    state.playbackToolsExpanded = false;
    setPlaybackStep(Number(jump.value));
  });
  controls.append(previous, jump, next);
  const help = node("div", "playback-review-help");
  help.id = "playback-review-help";
  help.hidden = !state.playbackToolsExpanded;
  help.append(node("p", "", "Previous / Next: move between steps. Choose a step: jump directly. Browse the patient pages above to inspect the same step."),
    node("p", "", sourceMode
      ? "The full journey is rebuilt from approved records. It does not generate or publish new content."
      : "This archive contains pages that staff actually published. It may have fewer pages than the full journey."));
  const mode = node("button", "text-button playback-archive-link", sourceMode
    ? `View published page archive${publishedCount !== undefined ? ` (${publishedCount})` : ""}`
    : `Back to full journey${sourceCount !== undefined ? ` (${sourceCount} steps)` : ""}`);
  mode.type = "button";
  mode.dataset.playbackControl = "mode";
  mode.disabled = state.playbackTransitioning || (sourceMode ? publishedCount === 0 : sourceCount === 0);
  mode.addEventListener("click", () => {
    state.playbackToolsExpanded = false;
    setPlaybackKind(sourceMode ? "published" : "source");
  });
  help.append(mode);
  const guide = node("a", "patient-link", "Full user guide · 使用说明");
  guide.href = "/help#review";
  const guideRow = node("p");
  guideRow.append(guide);
  help.append(guideRow);
  const stepTitle = node("p", "patient-playback-step-description", playbackStepDescription(state.playbackMeta, reviewKind));
  shell.append(summary, controls, stepTitle, change, help);
  if (!state.playbackResizeObserver && typeof ResizeObserver !== "undefined") {
    state.playbackResizeObserver = new ResizeObserver(updatePlaybackToolPlacement);
    state.playbackResizeObserver.observe(shell);
  }
  if (!state.playbackLayoutBound) {
    state.playbackLayoutBound = true;
    window.addEventListener("resize", updatePlaybackToolPlacement);
  }
  window.requestAnimationFrame(updatePlaybackToolPlacement);
  if (focusedControl) {
    const target = shell.querySelector(`[data-playback-control="${focusedControl}"]`);
    // 切换结束重新挂载控件后，键盘仍停在原来的操作位置。
    const focusTarget = target && !target.disabled ? target : toggle;
    focusTarget.focus({preventScroll: true});
    if (state.playbackTransitioning) state.playbackLoadingFocus = focusTarget;
  } else if (focusedLink) {
    [...shell.querySelectorAll("a")].find((link) => link.getAttribute("href") === focusedLink)?.focus({preventScroll: true});
  }
  if (!state.playbackTransitioning) state.playbackLoadingFocus = null;
}

function bindPlaybackHistory() {
  if (state.playbackHistoryBound || !state.playbackMode) return;
  state.playbackHistoryBound = true;
  window.addEventListener("popstate", (event) => {
    if (!state.playbackMode) return;
    const query = new URLSearchParams(window.location.search);
    const kind = query.get("mode") === "published" ? "published" : "source";
    const requestedStep = Number(query.get("step") || 0);
    const requestedPlaybackId = query.get("playback_id");
    const currentPlaybackId = state.playbackManifest?.playback_id || null;
    if (kind === state.playbackKind && requestedStep === state.playbackStep
        && (requestedPlaybackId || null) === currentPlaybackId) {
      const page = playbackPageFromLocation();
      if (page !== state.patientPage) {
        state.patientPage = page;
        renderPathway();
        elements["page-title"].setAttribute("tabindex", "-1");
        elements["page-title"].focus({preventScroll:true});
      }
      window.scrollTo({top:Math.max(0, Number(event.state?.patientScrollY) || 0), behavior:"instant"});
      return;
    }
    refreshPlayback({step: null, kind, page: playbackPageFromLocation(), announce: true, historyMode: "replace"});
  });
}

function notificationSnapshotProblem(view, snapshot, patient) {
  const problem = "New information could not be confirmed for the care pathway shown here.";
  if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot)
      || !Array.isArray(snapshot.notifications || snapshot.items)
      || !(snapshot.notifications || snapshot.items).every((item) => item && typeof item === "object" && !Array.isArray(item)
        && typeof item.notification_id === "string" && item.notification_id.length > 0
        && (item.patient_id === undefined || item.patient_id === patient))
      || !Number.isInteger(snapshot.unread_count) || snapshot.unread_count < 0
      || (snapshot.patient_id !== undefined && snapshot.patient_id !== patient)
      || (view?.patient_id !== undefined && view.patient_id !== patient)) return problem;
  const hasViewRef = Object.prototype.hasOwnProperty.call(view || {}, "publication_ref");
  const hasListRef = Object.prototype.hasOwnProperty.call(snapshot, "publication_ref");
  // 旧服务器/旧夹具同时不提供身份时保留兼容；新接口不能省略或猜测发布身份。
  if (!hasViewRef && !hasListRef) return null;
  if (!hasViewRef || !hasListRef || snapshot.patient_id !== patient || view?.patient_id !== patient) return problem;
  const valid = (ref) => ref === null || (ref && typeof ref === "object" && !Array.isArray(ref)
    && Number.isInteger(ref.source_revision) && ref.source_revision >= 0
    && (ref.publication_id === null || (typeof ref.publication_id === "string" && ref.publication_id.length > 0))
    && typeof ref.view_digest === "string" && /^[a-f0-9]{64}$/.test(ref.view_digest));
  const viewRef = view.publication_ref, listRef = snapshot.publication_ref;
  if (!valid(viewRef) || !valid(listRef)) return problem;
  if (viewRef === null || listRef === null) {
    return viewRef === listRef && view.version == null ? null : problem;
  }
  return viewRef.source_revision === view.version && viewRef.publication_id === (view.publication_id ?? null)
    && listRef.source_revision === viewRef.source_revision && listRef.publication_id === viewRef.publication_id
    && listRef.view_digest === viewRef.view_digest ? null : problem;
}

async function refreshPatient({ quiet = false, automatic = false } = {}) {
  if (!state.patientId) return;
  if (automatic && state.refreshingPatient === state.patientId) return;
  const refreshingId = state.patientId;
  const refreshingCaseId = state.selectedCase?.id;
  const withDemo = usesDemoState();
  state.refreshingPatient = refreshingId;
  const token = ++state.loadToken;
  const previousVersion = state.view?.version || state.lastPublishedVersion;
  const id = encodeURIComponent(state.patientId);
  if (state.role === "patient" && state.notifications?.patient_id !== refreshingId) {
    state.notifications = {patient_id:refreshingId,status:"unavailable",items:[],unread_count:null,error:null,publication_ref:null};
  }
  elements["pathway-content"].setAttribute("aria-busy", "true");
  updateControls();
  try {
    const sourceEndpoint = state.role === "patient" ? "published-sources" : "sources";
    const pathwayEndpoint = `/api/patients/${id}/pathway${state.role === "patient" ? "?audience=patient" : ""}`;
    const sourcesEndpoint = `/api/patients/${id}/${sourceEndpoint}`;
    const requests = [api(pathwayEndpoint), api(sourcesEndpoint)];
    if (state.role !== "patient") requests.push(api(`/api/patients/${id}/review`));
    if (withDemo) requests.push(api(demoEndpoint()));
    let results = await Promise.allSettled(requests);
    const readNotifications = () => api(`/api/patients/${id}/notifications`)
      .then((value) => ({status:"fulfilled",value})).catch((reason) => ({status:"rejected",reason}));
    let notificationResult = state.role === "patient"
      ? await readNotifications()
      : null;
    if (token !== state.loadToken || refreshingId !== state.patientId || refreshingCaseId !== state.selectedCase?.id) return;
    if (state.role === "patient" && results[0].status === "fulfilled" && notificationResult?.status === "fulfilled"
        && notificationSnapshotProblem(results[0].value, notificationResult.value, refreshingId)) {
      // 发布可能发生在两次GET之间。只整体重读一次；持续变化时保留正文并明确通知未确认。
      const aligned = await Promise.allSettled([api(pathwayEndpoint), api(sourcesEndpoint)]);
      const alignedNotifications = await readNotifications();
      if (token !== state.loadToken || refreshingId !== state.patientId || refreshingCaseId !== state.selectedCase?.id) return;
      if (aligned[0].status === "fulfilled") results = aligned;
      notificationResult = aligned[0].status === "fulfilled" ? alignedNotifications
        : {status:"rejected",reason:new Error("New information could not be matched to the care pathway. Please try Refresh.")};
    }
    if (withDemo) {
      if (results[3]?.status === "fulfilled") {
        try { acceptDemoState(results[3].value, refreshingCaseId, refreshingId); }
        catch (error) { state.demoReady = false; state.demoError = error; }
      } else {
        state.demoReady = false;
        state.demoError = results[3]?.reason || new Error("Demo progress is unavailable.");
      }
    }
    if (results[0].status === "rejected") throw results[0].reason;
    state.view = results[0].value;
    if (state.journeyResetContext?.patientId === refreshingId) {
      const reset = state.journeyResetContext;
      const samePublication = state.view?.version === reset.version && state.view?.publication_id === reset.publicationId;
      // 重开任务尚未清空旧历史时，旧回复不能重新开放已撤下的入口。
      const resetUnconfirmed = withDemo && (!state.demoReady || state.demo?.status === "generating");
      if (!samePublication || !resetUnconfirmed) state.journeyResetContext = null;
    }
    if (state.role === "patient" && state.view?.patient_name) {
      state.selectedCase.name = state.view.patient_name;
    } else if (state.selectedCase?._record_kind && state.view?.patient_name) {
      state.selectedCase.name = state.view.patient_name;
      renderStoryOptions();
    }
    state.sources = results[1].status === "fulfilled" ? list(results[1].value.sources) : [];
    if (state.role === "patient") {
      const snapshotError = notificationResult?.status === "fulfilled"
        ? notificationSnapshotProblem(state.view, notificationResult.value, refreshingId)
        : "New information could not be loaded. Please try Refresh.";
      if (!snapshotError) {
        state.notifications = {patient_id:refreshingId,status:"ready",error:null,
          publication_ref:notificationResult.value.publication_ref ?? null,
          items:list(notificationResult.value.notifications || notificationResult.value.items),
          unread_count:notificationResult.value.unread_count};
      } else {
        // 保留同患者上次确认的列表；首次失败不是已确认的空列表或零条未读。
        state.notifications = {...state.notifications,patient_id:refreshingId,status:"unavailable",error:snapshotError};
      }
    }
    state.review = state.role !== "patient" && results[2]?.status === "fulfilled" ? results[2].value : null;
    state.reviewError = state.role !== "patient" && results[2]?.status === "rejected" ? results[2].reason : null;
    state.lastPublishedVersion = state.view?.version || state.lastPublishedVersion;
    const renderSignature = JSON.stringify([state.view?.version, state.view?.publication_id, state.view?.summary?.presentation_version, state.lastKnowledgeVersion, state.view?.status, state.view?.review_pending, state.view?.update_status, state.review?.proposal?.proposal_id, list(state.review?.edits).length, state.patientId, state.notifications?.patient_id, state.notifications?.status, state.notifications?.error, state.notifications?.publication_ref, state.notifications?.unread_count, list(state.notifications?.items).map((item) => [item.notification_id, item.read_at, item.publication_version]), state.demoReady, state.demo?.run_id, state.demo?.status, state.demo?.review?.status, state.demo?.scenario_catalog?.signature]);
    if (!automatic || state.renderSignature !== renderSignature) {
      renderPathway();
      state.renderSignature = renderSignature;
    } else {
      elements["pathway-content"].setAttribute("aria-busy", "false");
    }
    if (document.body.dataset.presentation === "patient" && typeof PatientUI !== "undefined") PatientUI.refreshDetails();
    updateControls();
    if (automatic && state.lastPublishedVersion && previousVersion !== state.lastPublishedVersion) {
      if (state.role === "patient") elements["page-meta"].append(node("strong", "patient-new-information", " · New update"));
      else notice("Your care pathway has just been updated.");
      announce("Your care pathway has just been updated.");
    }
    if (state.view?.status === "partial") notice(state.role === "patient" ? "Some care information is not available yet. The information shown here is still available." : "Some records could not be read. Select Generate next patient update to retry; the available evidence is shown below.", true);
    if (results[1].status === "rejected") notice(state.role === "patient" ? "Your care pathway is available, but original records cannot be opened right now. Please try Refresh." : `The pathway is available, but its source library could not be loaded. ${results[1].reason.message}`, true);
    if (!quiet) announce("Care pathway refreshed.");
    return true;
  } catch (error) {
    if (token !== state.loadToken) return;
    if (withDemo) { state.demoReady = false; state.demoError = error; }
    elements["pathway-content"].setAttribute("aria-busy", "false");
    if (!state.view) elements["pathway-content"].replaceChildren(emptyState("The record could not be opened.", "Use Refresh to reconnect to the care record."));
    notice(error.message, true);
    return false;
  } finally {
    if (token === state.loadToken && state.refreshingPatient === refreshingId && state.selectedCase?.id === refreshingCaseId) {
      state.refreshingPatient = null;
      updateControls();
    }
  }
}

function selectCase(id) {
  if (state.role === "patient") return;
  state.changeBranch = null;
  const nextUrl = new URL(window.location.href);
  nextUrl.searchParams.delete("branch");
  nextUrl.searchParams.delete("case");
  window.history.replaceState({}, "", `${nextUrl.pathname}${nextUrl.search}${nextUrl.hash}`);
  state.reviewOperationError = null;
  state.selectedCase = careStories().find((item) => item.id === id) || null;
  if (!state.selectedCase) return;
  state.patientId = state.role === "patient" && routePatientId ? routePatientId : canonicalPatient();
  rememberStorySelection();
  state.activeTrack = null;
  state.view = null;
  state.sources = [];
  state.review = null;
  state.reviewError = null;
  state.lastPublishedVersion = null;
  clearDemoState();
  renderCaseControls();
  applyRoleChrome();
  renderLoading();
  notice("");
  refreshPatient({ quiet: true });
}

async function openChangeBranch(branch) {
  const original = state.cases.find((item) => item.id === branch.case_id);
  if (!original || branch.source_patient_id !== original.patient_id) throw new Error("This change branch does not match the selected patient.");
  state.changeBranch = branch;
  state.selectedCase = {...original, patient_id: branch.patient_id, _change_branch: true};
  state.patientId = branch.patient_id;
  state.activeTrack = null;
  state.view = null;
  state.sources = [];
  state.review = null;
  state.reviewError = null;
  state.lastPublishedVersion = null;
  clearDemoState();
  const url = new URL(window.location.href);
  url.search = "";
  url.searchParams.set("case", branch.case_id);
  url.searchParams.set("branch", branch.patient_id);
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
  renderCaseControls();
  applyRoleChrome();
  renderLoading();
  await refreshPatient({quiet:true});
}

async function startChangeBranch() {
  if (state.busy || state.changeBranch || !state.selectedCase || !state.demoReady) return;
  if (state.demo?.requires_restart || ["generating", "unknown"].includes(state.demo?.status) || state.demo?.active_job) return;
  const scenarioId = elements["change-branch-select"].value;
  if (!scenarioId) return;
  const caseId = state.selectedCase.id;
  const patientId = state.patientId;
  const runId = state.demo.run_id;
  const catalogSignature = confirmedScenarioCatalog()?.signature;
  if (!catalogSignature) { notice("Refresh to confirm the current patient page before starting a change preview.", true); return; }
  elements["change-branch-button"].disabled = true;
  elements["change-branch-status"].textContent = "Creating a separate patient preview…";
  try {
    const branch = await api(`/api/cases/${encodeURIComponent(caseId)}/change-branches`, {
      method:"POST", body:JSON.stringify({patient_id:patientId,scenario_id:scenarioId,run_id:runId,catalog_signature:catalogSignature}),
    });
    if (caseId !== state.selectedCase?.id || patientId !== state.patientId || state.changeBranch) return;
    await openChangeBranch(branch);
    if (state.demoReady && state.demo?.actions?.advance) await startJob("advance");
  } catch (error) {
    if (patientId !== state.patientId) return;
    elements["change-branch-status"].textContent = error.message || "The change preview could not be started. The original patient page is unchanged.";
    elements["change-branch-status"].setAttribute("role", "alert");
    elements["change-branch-button"].disabled = false;
  }
}

function rememberStorySelection() {
  if (state.role === "patient") return;
  try {
    if (state.selectedCase) sessionStorage.setItem(`pathway-${state.role}-story`, state.selectedCase.id);
    else sessionStorage.removeItem(`pathway-${state.role}-story`);
  } catch { /* The record is still usable when browser storage is disabled. */ }
}

function renderLoading() {
  const loading = node("div", "empty-state loading-state");
  const line = node("span", "loading-line");
  line.setAttribute("aria-hidden", "true");
  loading.append(line, node("p", "", "Opening the care record…"));
  elements["pathway-content"].replaceChildren(loading);
  elements["pathway-content"].setAttribute("aria-busy", "true");
}

function displayJob(job) {
  elements["job-panel"].hidden = false;
  const progress = job.progress || {};
  elements["job-title"].textContent = job.status === "queued" ? "Waiting to read the clinical record" : "Preparing a pathway update";
  elements["job-message"].textContent = progress.message || "The clinical document is being read and connected to a proposed pathway update.";
  const total = Number(progress.total);
  if (total > 0) {
    elements["job-progress"].max = total;
    elements["job-progress"].value = Number(progress.completed || 0);
  } else elements["job-progress"].removeAttribute("value");
}

async function startJob(action) {
  if (state.busy || !state.selectedCase) return null;
  if (isImportedStory()) { openRecordImport(); return null; }
  if (usesDemoState()) {
    const demo = state.demo;
    if (!state.demoReady || state.refreshingPatient) { notice("Refresh to confirm the current demo before continuing.", true); return null; }
    const permission = action === "scenario" ? "start" : action;
    if (!demo?.actions?.[permission] || reviewProposal() || state.view?.review_pending || state.reviewError) return null;
    const selected = selectedScenario();
    const caseId = state.selectedCase.id;
    const patient = state.patientId;
    const runId = demo.run_id;
    const catalogSignature = confirmedScenarioCatalog(demo)?.signature;
    if (!catalogSignature) { notice("Refresh to confirm the current demo options before continuing.", true); return null; }
    let reset = false;
    if (action === "scenario") {
      if (!selected || (sameDemoChoice(selected) && demo.status !== "complete" && !demo.requires_restart)) return null;
      const option = selected;
      if (!option) return null;
      reset = Boolean(option.requires_reset);
      if (reset && !await askConfirmation({
        title: demo.requires_restart && sameDemoChoice(selected) ? "Restart with individual records?" : sameDemoChoice(selected) ? "Replay this demo?" : "Switch to another demo?",
        message: `Start “${human(selected.title || selected.id)}”? This clears this case's current demo, its published pathway and saved versions. You will receive one source record at a time from the beginning${selected.change_step ? `; the first change record arrives at record ${selected.change_step}, after ${scenarioPrefix(selected)} earlier source records` : ""}. This demo contains ${selected.total} source records.`,
        confirmLabel: "Clear and start demo",
      })) return null;
    } else if (action === "import" && demo.import_requires_reset) {
      reset = true;
      if (!await askConfirmation({ title: "Import the complete baseline history?", message: "This clears this case's current demo and saved versions, then prepares the complete baseline history for review. It does not import the change selected below.", confirmLabel: "Clear and import history" })) return null;
    }
    if (caseId !== state.selectedCase?.id || patient !== state.patientId || runId !== state.demo?.run_id
        || catalogSignature !== confirmedScenarioCatalog()?.signature
        || (action === "scenario" && selectedScenario()?.id !== selected?.id)
        || !state.demoReady || state.refreshingPatient || !state.demo?.actions?.[permission]
        || reviewProposal() || state.view?.review_pending || state.reviewError) { notice("The current demo changed or its status is not confirmed. Refresh before continuing.", true); return null; }
    const body = { patient_id: patient, run_id: runId, catalog_signature: catalogSignature, reset };
    if (action === "scenario") body.scenario_id = selected.id;
    return submitPathwayJob(`/api/cases/${encodeURIComponent(caseId)}/${action}`, body, { message: action === "import" ? "Reading the complete baseline history." : "Receiving one source record in this demo." });
  }
  let explicitReset = false;
  if (action === "scenario" && state.view && activeActivities().length) {
    const selected = selectedScenario();
    const progress = state.view.scenario_progress || state.view.delivery_progress || {};
    const received = Number(progress.completed || 0);
    const checkpoint = scenarioPrefix(selected);
    const alreadyInScenario = state.view.demo_context?.kind === "scenario";
    const atCheckpoint = checkpoint > 0 && received === checkpoint && !alreadyInScenario;
    // A scenario can continue from its authored checkpoint. Other existing
    // stories require an explicit, visible restart so the patient page never
    // disappears as a side effect of choosing a demo option.
    const needsReset = !atCheckpoint && (alreadyInScenario || received > checkpoint || (received > 0 && received < checkpoint));
    if (needsReset) {
      const restartMessage = checkpoint
        ? `This option needs ${checkpoint} earlier care updates before its change. Starting over will replay those updates, then show the change at update ${checkpoint + 1}.`
        : "This option starts from a different point in the care story. Starting over will clear the current demo story and begin the selected option from its first update.";
      if (!await askConfirmation({ title: "Start this option again?", message: restartMessage, confirmLabel: "Start again" })) return null;
    }
    if (!needsReset && !atCheckpoint && received > 0 && checkpoint === 0 && !await askConfirmation({
      title: "Start a separate care story?",
      message: "This will clear the current demo story and begin the selected option from its first update.",
      confirmLabel: "Start this option",
    })) {
      return null;
    }
    explicitReset = needsReset;
  }
  const caseId = encodeURIComponent(state.selectedCase.id);
  const body = { patient_id: state.patientId, reset: explicitReset };
  if (action === "scenario") body.scenario_id = elements["scenario-select"].value;
  const endpoint = isRecordTrial() ? `/api/record-trials/${caseId}/${action}` : `/api/cases/${caseId}/${action}`;
  return submitPathwayJob(endpoint, isRecordTrial() ? {} : body, {
    message: action === "import" ? "Preparing the complete clinical record for import." : "Preparing the next care update.",
  });
}

async function submitPathwayJob(endpoint, body, { message = "Preparing a pathway update.", importedName = null, wordingOnly = false, scopeOnly = false } = {}) {
  if (state.busy) return null;
  const scopePatientId = scopeOnly ? state.patientId : null;
  const demoOperation = usesDemoState() && endpoint.startsWith("/api/cases/");
  const demoCaseId = demoOperation ? state.selectedCase.id : null;
  const demoPatientId = demoOperation ? state.patientId : null;
  state.demoSubmitting = demoOperation;
  state.busy = true;
  if (body?.reset === true) pauseJourneyEntryForReset();
  notice("");
  updateControls();
  displayJob({ status: "queued", progress: { message } });
  if (demoOperation && !reviewProposal()) renderReview();
  announce(scopeOnly ? "Checking original instruction context. The patient page stays unchanged until publication." : "Preparing a pathway update. The patient view changes after confirmation.");
  try {
    const created = await api(endpoint, { method: "POST", body: JSON.stringify(body) });
    if (!created.job_id) throw new Error("The server did not return a processing job. Refresh the patient record before trying again.");
    if (demoOperation && (demoCaseId !== state.selectedCase?.id || demoPatientId !== state.patientId)) {
      throw new Error("The selected care story changed. Refresh its current demo before continuing.");
    }
    state.job = created.job_id;
    if (demoOperation) {
      try {
        const demo = await api(`/api/cases/${encodeURIComponent(demoCaseId)}/demo-state?patient_id=${encodeURIComponent(demoPatientId)}`);
        if (demoCaseId !== state.selectedCase?.id || demoPatientId !== state.patientId) throw new Error("The selected care story changed. Refresh its current demo before continuing.");
        acceptDemoState(demo, demoCaseId, demoPatientId);
      } catch (error) { state.demoReady = false; state.demoError = error; }
      updateControls();
      if (!reviewProposal()) renderReview();
    }
    let job;
    do {
      await new Promise((resolve) => window.setTimeout(resolve, 850));
      job = await api(`/api/jobs/${encodeURIComponent(state.job)}`);
      displayJob(job);
    } while (["queued", "running"].includes(job.status));
    if (job.status !== "completed") {
      const error = job.error;
      throw new Error(typeof error === "string" ? error : error?.message || "The document could not be processed. Check the generator configuration and try again; the received patient record can still be inspected.");
    }
    const result = job.result || {};
    const resultPatientId = result.patient_id || result.pathway?.patient_id || created.patient_id;
    if (scopeOnly && (state.patientId !== scopePatientId || (resultPatientId && resultPatientId !== scopePatientId))) {
      throw new Error("The selected patient changed. This context review has not been attached to the current patient.");
    }
    if (demoOperation && (demoCaseId !== state.selectedCase?.id || demoPatientId !== state.patientId
        || (resultPatientId && resultPatientId !== demoPatientId))) {
      throw new Error("The selected care story changed. The completed update has not been attached to this story; refresh its current demo.");
    }
    await refreshRecordCatalogs();
    if (scopeOnly && state.patientId !== scopePatientId) throw new Error("The selected patient changed. Refresh to check the review for that patient.");
    if (importedName && resultPatientId) {
      if (state.patientId !== resultPatientId) {
        state.view = null;
        state.sources = [];
        state.review = null;
        state.reviewError = null;
        state.activeTrack = null;
        state.lastPublishedVersion = null;
      }
      state.selectedCase = state.recordImports.find((record) => record.patient_id === resultPatientId) || {
        id: resultPatientId, patient_id: resultPatientId, name: importedName, _record_kind: "import",
        description: "Original source records, organized into a pathway for review.",
      };
      if (!state.recordImports.some((record) => record.patient_id === resultPatientId)) state.recordImports.push(state.selectedCase);
      renderStoryOptions();
    }
    if (resultPatientId) state.patientId = resultPatientId;
    rememberStorySelection();
    const refreshed = await refreshPatient({ quiet: true });
    renderCaseControls();
    const scopeMessage = result.status === "pending"
      ? `Instruction context is ready to review. The patient page has not changed.${list(result.failed_sources || result.scope_review?.failed_sources).length ? " Some records could not be checked; their previously approved context is retained." : ""}`
      : result.status === "failed" ? "Instruction context could not be checked. No changes were published. The patient page is unchanged."
      : "Instruction context was checked. No context changes were proposed; the patient page is unchanged.";
    const message = scopeOnly ? scopeMessage : wordingOnly ? result.message || "Patient wording has been checked."
      : reviewProposal()
      ? "New information has arrived. A pathway update is ready for clinician review; the patient view has not changed."
      : state.demo?.last_receipt?.outcome === "duplicate" ? "This record was already received. No new review or publication was needed. The patient pathway is unchanged."
        : result.message || "The clinical record has been received.";
    if (refreshed) {
      const partial = state.view?.status === "partial";
      const outcome = partial && !scopeOnly ? "Some records could not be read. Select Generate next patient update to retry; the available evidence is shown below." : message;
      notice(outcome, partial || (scopeOnly && result.status === "failed")); announce(outcome);
    }
    return result;
  } catch (error) {
    notice(error.message, true);
    if (importedName) recordImportError(error.message);
    announce("The pathway update could not be completed.");
    await refreshPatient({ quiet: true });
    return null;
  } finally {
    state.busy = false;
    state.demoSubmitting = false;
    state.job = null;
    elements["job-panel"].hidden = true;
    updateControls();
    if (usesDemoState() && !reviewProposal()) renderReview();
  }
}

async function resetPatient() {
  if (state.busy || !state.patientId) return;
  if (usesDemoState() && (!state.demoReady || !state.demo?.actions?.reset || state.refreshingPatient)) return;
  const resetPatientId = state.patientId;
  const resetRunId = state.demo?.run_id;
  const resetCatalogSignature = confirmedScenarioCatalog()?.signature;
  if (!await askConfirmation({
    title: "Reset this case?",
    message: "This clears the current demo story and its saved versions so the care journey can begin again.",
    confirmLabel: "Reset this case",
  })) return;
  if (resetPatientId !== state.patientId || (usesDemoState() && (resetRunId !== state.demo?.run_id || resetCatalogSignature !== confirmedScenarioCatalog()?.signature || !state.demoReady || state.refreshingPatient || !state.demo?.actions?.reset))) { notice("The current demo changed or its status is not confirmed. Refresh before resetting.", true); return; }
  state.busy = true;
  const imported = isImportedStory();
  pauseJourneyEntryForReset();
  updateControls();
  try {
    const endpoint = isRecordTrial() ? `/api/record-trials/${encodeURIComponent(state.selectedCase.id)}/reset`
      : isImportedStory() ? `/api/record-imports/${encodeURIComponent(state.patientId)}/reset`
      : `/api/patients/${encodeURIComponent(state.patientId)}/reset`;
    await api(endpoint, { method: "POST", body: JSON.stringify(usesDemoState() ? { run_id: resetRunId, catalog_signature: resetCatalogSignature } : {}) });
    state.view = null;
    state.sources = [];
    state.review = null;
    state.reviewError = null;
    clearDemoState();
    if (imported) {
      state.selectedCase = null;
      state.patientId = null;
      state.lastPublishedVersion = null;
      rememberStorySelection();
    }
    updateWorkflowSwitcher();
    await refreshRecordCatalogs();
    renderCaseControls();
    if (imported) {
      renderPathway();
      $("record-import-controls").open = true;
      notice("This imported pathway has been cleared. Paste or upload records to create a new pathway.");
      return;
    }
    await refreshPatient({ quiet: true });
    notice("This patient record has been reset. Receive the first care update to start again.");
  } catch (error) { notice(error.message, true); }
  finally { state.busy = false; updateControls(); }
}

async function initialize() {
  applyRoleChrome();
  if (state.playbackMode) await initializePlayback();
  else if (previewRequested) await initializeClinicianPreview();
  else if (state.role === "patient") await initializePatient();
  else await initializeClinician();
}

async function initializePlayback() {
  if (!routePatientId) {
    elements["pathway-content"].setAttribute("aria-busy", "false");
    elements["pathway-content"].replaceChildren(emptyState("Choose a patient playback link", "The playback URL must include a patient identifier."));
    return;
  }
  state.patientId = routePatientId;
  bindPlaybackHistory();
  setupPlaybackChannel();
  renderLoading();
  await refreshPlayback({announce: false});
}

async function initializeClinicianPreview() {
  state.patientId = routePatientId;
  state.selectedCase = {id:routePatientId,patient_id:routePatientId,name:"Patient preview"};
  const content = elements["pathway-content"];
  elements["refresh-button"].hidden = true;
  if (!previewAllowed || !routePatientId) {
    content.setAttribute("aria-busy","false");
    content.replaceChildren(emptyState("Open the preview from pathway review", "This unpublished preview is available only inside its clinician review. It is not a patient care link.")); return;
  }
  try {
    const expected = previewQuery.get("preview_edits");
    const snapshot = await api(`/api/patients/${encodeURIComponent(routePatientId)}/review/preview?proposal_id=${encodeURIComponent(previewProposalId)}${expected !== null ? `&expected_edits=${encodeURIComponent(expected)}` : ""}`);
    if (!snapshot.preview || snapshot.patient_id !== routePatientId || snapshot.proposal_id !== previewProposalId) throw new Error("This preview does not match the selected patient and proposal.");
    clinicianPreviewSnapshot = snapshot; state.view = snapshot.pathway; state.sources = list(snapshot.sources); state.selectedCase.name = state.view.patient_name || "Patient preview";
    renderPathway();
    notice("Preview — not published. Contact requests cannot be submitted here.");
    document.querySelectorAll("a.brand").forEach((link) => { link.removeAttribute("href"); });
    const disableContactSubmissions = () => document.querySelectorAll(".patient-contact-form button[type=submit]").forEach((button) => {
      button.disabled = true; if (button.textContent !== "Preview only — request cannot be sent") button.textContent = "Preview only — request cannot be sent";
    });
    new MutationObserver(disableContactSubmissions).observe(document.body,{childList:true,subtree:true}); disableContactSubmissions();
    document.addEventListener("submit",(event) => { event.preventDefault(); event.stopImmediatePropagation(); notice("Preview only — no request was sent."); },true);
    window.parent.postMessage({type:"pathway-preview-ready",patientId:routePatientId,proposalId:previewProposalId,editCount:snapshot.edit_count},window.location.origin);
  } catch (error) {
    content.setAttribute("aria-busy","false"); content.replaceChildren(emptyState("This preview could not be opened", `${error.message} Refresh the review in the clinician workspace. The patient page is unchanged.`));
    window.parent.postMessage({type:"pathway-preview-failed",patientId:routePatientId,proposalId:previewProposalId},window.location.origin);
  }
}

async function initializePatient() {
  elements["page-title"].textContent = "Your care pathway";
  elements["page-meta"].textContent = "Your care information";
  elements["record-version"].textContent = "All times are local to Finland.";
  if (!routePatientId) {
    state.patientId = null;
    state.selectedCase = null;
    elements["pathway-content"].setAttribute("aria-busy", "false");
    elements["pathway-content"].replaceChildren(emptyState("Open your personal care link",
      "This page needs the patient link provided by your care team. It cannot select a patient for you. If you do not have your link, contact the service caring for you."));
    updateControls();
    return;
  }
  state.patientId = routePatientId;
  state.selectedCase = { id: routePatientId, patient_id: routePatientId, name: "Your care pathway" };
  renderLoading();
  await refreshPatient({ quiet: true });
  startPatientPolling();
}

async function initializeClinician() {
  const results = await Promise.allSettled([api("/api/cases"), api("/api/health"), api("/api/record-trials"), api("/api/record-imports")]);
  if (results[1].status === "fulfilled") {
    const health = results[1].value;
    const configured = health.configured === true;
    elements["service-status"].textContent = configured ? "Care records ready" : "Care records need attention";
    elements["service-dot"].classList.add(configured ? "ready" : "unavailable");
  } else {
    elements["service-status"].textContent = "Care records unavailable";
    elements["service-dot"].classList.add("unavailable");
  }
  if (results[0].status === "rejected") {
    elements["case-select"].replaceChildren(node("option", "", "Care stories unavailable"));
    elements["pathway-content"].setAttribute("aria-busy", "false");
    elements["pathway-content"].replaceChildren(emptyState("Care records are unavailable.", "Refresh this page later to check your care pathway."));
    notice(results[0].reason.message, true);
    return;
  }
  state.cases = list(results[0].value.cases);
  if (results[2].status === "fulfilled") state.recordTrials = list(results[2].value.trials).map((trial) => ({ ...trial, _record_kind: "trial" }));
  if (results[3].status === "fulfilled") state.recordImports = list(results[3].value.imports).map((record) => ({ ...record, id: record.patient_id, _record_kind: "import", description: "Original source records, organized into a pathway for review." }));
  renderRecordCatalogControls();
  if (!careStories().length) {
    elements["pathway-content"].setAttribute("aria-busy", "false");
    elements["pathway-content"].replaceChildren(emptyState("No care stories are available.", "Add a case to the generator server to inspect its pathway here."));
    return;
  }
  let remembered;
  try { remembered = sessionStorage.getItem(`pathway-${state.role}-story`); } catch { /* Optional browser preference. */ }
  const branchId = previewQuery.get("branch");
  const branchCaseId = previewQuery.get("case");
  if (branchId && branchCaseId) {
    const branchCase = state.cases.find((item) => item.id === branchCaseId);
    if (branchCase) {
      try {
        const branch = await api(`/api/cases/${encodeURIComponent(branchCaseId)}/change-branches/${encodeURIComponent(branchId)}`);
        await openChangeBranch(branch);
        startPatientPolling();
        return;
      } catch (error) {
        notice(`The saved change preview could not be opened. ${error.message}`, true);
      }
    }
  }
  const previous = careStories().find((item) => item.id === remembered);
  selectCase((previous || careStories()[0]).id);
  startPatientPolling();
}

function startPatientPolling() {
  if (previewRequested) return;
  if (state.role === "clinician") {
    if (state.pollTimer) window.clearInterval(state.pollTimer);
    state.pollTimer = window.setInterval(() => {
      if (!state.busy && document.visibilityState !== "hidden") refreshClinicianCallbacks();
      if (!state.busy && document.visibilityState !== "hidden") pollDemoState();
    }, 4000);
    return;
  }
  if (state.role !== "patient") return;
  if (state.pollTimer) window.clearInterval(state.pollTimer);
  state.pollTimer = window.setInterval(async () => {
    if (!state.busy && document.visibilityState !== "hidden") {
      if (!state.patientId || state.pollInProgress || state.refreshingPatient) return;
      state.pollInProgress = true;
      const id = state.patientId;
      try {
        const status = await api(`/api/patients/${encodeURIComponent(id)}/pathway-status`);
        if (id !== state.patientId) return;
        const knowledgeVersion = status.knowledge_version || status.patient_explanations_version;
        const knowledgeChanged = state.lastKnowledgeVersion !== knowledgeVersion;
        const contactRequestVersion = status.contact_request_version;
        const contactRequestsChanged = contactRequestVersion !== undefined
          && state.lastContactRequestVersion !== null
          && state.lastContactRequestVersion !== contactRequestVersion;
        state.lastKnowledgeVersion = knowledgeVersion;
        state.lastContactRequestVersion = contactRequestVersion ?? state.lastContactRequestVersion;
        if (typeof PatientUI !== "undefined") PatientUI.refreshExplanations(knowledgeVersion);
        const signature = JSON.stringify([status.version, status.publication_id, status.review_pending, status.update_status, status.presentation_version, knowledgeVersion]);
        const current = JSON.stringify([state.view?.version, state.view?.publication_id, state.view?.review_pending, state.view?.update_status, state.view?.summary?.presentation_version, state.lastKnowledgeVersion]);
        const pathwayChanged = !state.view || signature !== current || knowledgeChanged;
        if (pathwayChanged) await refreshPatient({ quiet: true, automatic: true });
        else if (contactRequestsChanged && typeof PatientUI !== "undefined") PatientUI.loadContacts(true);
      } catch { /* Keep the confirmed care information visible during a temporary connection gap. */ }
      finally { state.pollInProgress = false; }
    }
  }, 3000);
}

async function pollDemoState() {
  if (!usesDemoState() || !state.patientId || state.demoPollInProgress || state.refreshingPatient || state.busy) return;
  state.demoPollInProgress = true;
  const patient = state.patientId;
  const caseId = state.selectedCase.id;
  const loadToken = state.loadToken;
  try {
    const demo = await api(demoEndpoint());
    if (patient !== state.patientId || caseId !== state.selectedCase?.id || loadToken !== state.loadToken || state.busy || state.refreshingPatient) return;
    const changed = JSON.stringify([demo.run_id, demo.status, demo.progress, demo.review, demo.scenario_catalog]) !== JSON.stringify([state.demo?.run_id, state.demo?.status, state.demo?.progress, state.demo?.review, state.demo?.scenario_catalog]);
    const wasUnconfirmed = !state.demoReady;
    acceptDemoState(demo, caseId, patient);
    if (demo.active_job) displayJob(demo.active_job);
    else if (!state.job) elements["job-panel"].hidden = true;
    if (changed || wasUnconfirmed) await refreshPatient({ quiet: true, automatic: true });
    else updateControls();
  } catch (error) {
    if (patient === state.patientId && caseId === state.selectedCase?.id && loadToken === state.loadToken) {
      state.demoReady = false;
      state.demoError = error;
      updateControls();
    }
  } finally { state.demoPollInProgress = false; }
}

function bindClinicianEvents() {
  window.addEventListener("message",(event) => {
    const frame = document.querySelector(".review-preview-frame");
    const data = event.data;
    if (!["pathway-preview-ready","pathway-preview-failed"].includes(data?.type) || event.origin !== window.location.origin || event.source !== frame?.contentWindow || data?.patientId !== state.patientId || data?.proposalId !== reviewProposal()?.proposal_id) return;
    const feedback = document.querySelector(".review-preview-status");
    state.previewReady = data.type === "pathway-preview-ready" && data.editCount === list(state.review?.edits).length;
    if (feedback) feedback.textContent = state.previewReady ? "Saved proposal preview. This is not the currently published patient page." : "Preview unavailable or changed. Refresh the review before publishing.";
    updateControls();
  });
  window.addEventListener("beforeunload",(event) => {
    if (!window.ClinicianReview.pending().length) return;
    event.preventDefault(); event.returnValue = "";
  });
  elements["case-select"].addEventListener("change", async (event) => {
    const target = event.target.value;
    if (window.ClinicianReview.pending(state.patientId,reviewProposal()?.proposal_id).length && !await askConfirmation({title:"Keep your wording draft and switch?",message:"Your unsaved wording is kept in this browser tab for this patient and proposal. Return to the same proposal to continue, or discard changes in the editor before switching.",confirmLabel:"Keep draft and switch"})) { event.target.value = state.selectedCase?.id || ""; return; }
    selectCase(target);
  });
  elements["scenario-select"].addEventListener("change", () => {
    state.simulationEntryHint = "";
    if (usesDemoState()) {
      state.demoChoices[state.selectedCase.id] = elements["scenario-select"].value;
      state.demoChoiceError = null;
    }
    updateControls();
  });
  elements["change-branch-select"].addEventListener("change", updateControls);
  elements["change-branch-button"].addEventListener("click", startChangeBranch);
  $("record-trial-select").addEventListener("change", renderRecordTrialChoice);
  $("record-trial-button").addEventListener("click", () => {
    if (!state.busy) selectCase($("record-trial-select").value);
  });
  $("record-import-target").addEventListener("change", () => { recordImportError(""); updateRecordImportControls(); });
  $("record-import-file").addEventListener("change", readImportFile);
  $("record-import-form").addEventListener("submit", submitRecordImport);
  elements["advance-button"].addEventListener("click", () => startJob("advance"));
  elements["import-button"].addEventListener("click", () => startJob("import"));
  elements["scenario-button"].addEventListener("click", () => { state.simulationEntryHint = ""; startJob("scenario"); });
  elements["reset-button"].addEventListener("click", resetPatient);
  elements["sources-button"].addEventListener("click", (event) => openSources(event.currentTarget));
  const guardJourneyEntry = (event) => {
    if (!hasPublishedJourneyForCurrentPatient()) {
      event.preventDefault();
      updateWorkflowSwitcher();
    }
  };
  elements["open-replay-button"].addEventListener("click", guardJourneyEntry);
  elements["open-replay-button"].addEventListener("auxclick", guardJourneyEntry);
  elements["open-simulation-button"].addEventListener("click", () => {
    state.simulationEntryHint = "";
    elements["demo-controls"].open = true;
    elements["demo-controls"].scrollIntoView({behavior: "smooth", block: "start"});
    const historicalImport = state.demo?.mode === "historical_import";
    const scenarioControls = elements["scenario-select"]?.closest("details");
    if (historicalImport && scenarioControls) {
      scenarioControls.open = true;
      const sequential = caseScenarios().find((scenario) => scenario.id?.endsWith("-sequential"));
      if (sequential && elements["scenario-select"].value !== sequential.id) {
        elements["scenario-select"].value = sequential.id;
        state.demoChoices[state.selectedCase?.id] = sequential.id;
        state.demoChoiceError = null;
        updateControls();
      }
      state.simulationEntryHint = "Step 1 of 2: Full care journey is selected. Click “Start step-by-step simulation”; the reset confirmation appears next.";
      updateControls();
      window.setTimeout(() => elements["scenario-button"].focus(), 250);
    } else {
      window.setTimeout(() => elements["advance-button"].focus(), 250);
    }
  });
  elements["confirmation-cancel"].addEventListener("click", () => elements["confirmation-dialog"].close("cancel"));
  elements["confirmation-confirm"].addEventListener("click", () => elements["confirmation-dialog"].close("confirm"));
}

function bindSharedEvents() {
  elements["refresh-button"].addEventListener("click", () => { notice(""); refreshPatient(); });
  elements["dismiss-notice"].addEventListener("click", () => notice(""));
  elements["close-drawer"].addEventListener("click", () => elements["detail-dialog"].close());
  elements["drawer-back"]?.addEventListener("click", () => PatientUI.backDetails());
  elements["detail-dialog"].addEventListener("click", (event) => {
    const bounds = elements["detail-dialog"].getBoundingClientRect();
    if (event.target === elements["detail-dialog"] && (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom)) elements["detail-dialog"].close();
  });
  elements["detail-dialog"].addEventListener("close", () => {
    const restored = typeof PatientUI !== "undefined" && PatientUI.restoreDetailsOrigin?.();
    if (typeof PatientUI !== "undefined") PatientUI.closeDetails();
    document.body.style.overflow = "";
    if (restored) return;
    if (state.returnFocus?.isConnected) state.returnFocus.focus({preventScroll:true});
    else elements["page-title"].focus({preventScroll:true});
  });
}

bindSharedEvents();
if (state.role !== "patient") bindClinicianEvents();
initialize();
