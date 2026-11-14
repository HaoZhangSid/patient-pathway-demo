"use strict";

const pathname = window.location.pathname;
const role = pathname === "/clinician" || pathname.startsWith("/clinician/")
  ? "clinician"
  : pathname === "/" || pathname === ""
    ? "legacy"
    : "patient";
const routePatientId = role === "patient" && pathname.startsWith("/patient/") ? decodeURIComponent(pathname.slice("/patient/".length).split("/")[0]) : null;
const state = { cases: [], recordTrials: [], recordImports: [], patients: [], selectedCase: null, patientId: routePatientId, view: null, sources: [], activeTrack: null, mode: role === "clinician" ? "review" : "patient", role, review: null, reviewError: null, busy: false, playing: false, loadToken: 0, job: null, returnFocus: null, lastPublishedVersion: null, lastKnowledgeVersion: null, pollTimer: null, pollInProgress: false, importFilename: "", importFileReading: false };
const $ = (id) => document.getElementById(id);
const elements = Object.fromEntries(["demo-controls", "service-footer", "case-select", "case-description", "delivery-label", "delivery-count", "delivery-fill", "advance-button", "play-button", "sequence-progress", "import-button", "patient-select", "scenario-select", "scenario-button", "reset-button", "service-dot", "service-status", "page-title", "page-meta", "patient-view-button", "review-view-button", "other-view-link", "knowledge-admin-link", "sources-button", "source-count", "refresh-button", "job-panel", "job-title", "job-message", "job-progress", "notice", "notice-text", "dismiss-notice", "live-status", "pathway-content", "record-version", "detail-dialog", "drawer-title", "drawer-eyebrow", "drawer-body", "close-drawer", "confirmation-dialog", "confirmation-title", "confirmation-message", "confirmation-cancel", "confirmation-confirm"].map((id) => [id, $(id)]));
let confirmationReturnFocus = null;

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

function askConfirmation({ title, message, confirmLabel }) {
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
function patientId(patient) { return textValue(patient.patient_id || patient.patientId || patient.id); }
function canonicalPatient() { return textValue(state.selectedCase?.patient_id || state.selectedCase?.patientId); }
function careStories() { return [...state.cases, ...state.recordTrials, ...state.recordImports]; }
function isImportedStory() { return state.selectedCase?._record_kind === "import"; }
function isRecordTrial() { return state.selectedCase?._record_kind === "trial"; }
function activeActivities() { return list(state.view?.tracks).flatMap((track) => list(track.activities)); }
function findActivity(id) { return activeActivities().find((activity) => activity.id === id); }

function selectedScenario() {
  const id = elements["scenario-select"]?.value;
  return list(state.selectedCase?.scenarios).find((scenario) => scenario.id === id) || null;
}

function scenarioPrefix(scenario = selectedScenario()) {
  const value = Number(scenario?.baseline_prefix);
  return Number.isInteger(value) && value > 0 ? value : 0;
}

function scenarioOptionLabel(scenario) {
  const title = human(scenario.title || scenario.id);
  const prefix = scenarioPrefix(scenario);
  if (!prefix || scenario.id?.endsWith("-sequential")) return title;
  return `${title} · change after ${prefix} earlier updates`;
}

function hasNextDelivery() {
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
  if (!value) return "";
  const raw = textValue(value);
  if (/^\d{4}$/.test(raw)) return raw;
  if (/^\d{4}-\d{2}$/.test(raw)) {
    return new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: "UTC" }).format(new Date(`${raw}-01T00:00:00Z`));
  }
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw;
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(raw);
  const options = { day: "numeric", month: "short", ...(compact ? {} : { year: "numeric" }), timeZone: "Europe/Helsinki" };
  if (!dateOnly) { options.hour = "2-digit"; options.minute = "2-digit"; }
  return new Intl.DateTimeFormat("en-GB", options).format(date);
}

function timeParts(value) {
  if (!value) return ["Time not", "recorded"];
  const raw = textValue(value);
  if (/^\d{4}(?:-\d{2})?$/.test(raw)) return [formatDate(raw), ""];
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return [raw, ""];
  const day = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", timeZone: "Europe/Helsinki" }).format(date);
  const time = /^\d{4}-\d{2}-\d{2}$/.test(raw) ? "" : new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Helsinki" }).format(date);
  return [day, time];
}

async function api(path, options = {}) {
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
  elements.notice.hidden = !message;
  elements.notice.classList.toggle("error", error);
  elements["notice-text"].textContent = message || "";
  if (error) elements.notice.setAttribute("role", "alert"); else elements.notice.setAttribute("role", "status");
}

function announce(message) { elements["live-status"].textContent = message; }

function applyRoleChrome() {
  document.body.dataset.role = state.role;
  const legacyPatient = state.role === "legacy" && state.mode === "patient";
  const clinician = state.role === "clinician" || (state.role === "legacy" && state.mode === "review");
  const patient = state.role === "patient" || legacyPatient;
  document.body.dataset.presentation = patient ? "patient" : "clinician";
  document.querySelector(".app-shell")?.classList.toggle("clinician-mode", clinician);
  document.querySelector(".app-shell")?.classList.toggle("patient-mode", patient);
  document.querySelector(".app-shell")?.classList.toggle("legacy-mode", state.role === "legacy");
  elements["demo-controls"].hidden = !clinician;
  elements["demo-controls"].open = clinician;
  elements["service-footer"].hidden = !clinician;
  elements["patient-view-button"].hidden = state.role === "patient";
  elements["review-view-button"].hidden = state.role !== "legacy";
  elements["other-view-link"].hidden = !clinician || state.role === "legacy";
  elements["knowledge-admin-link"].hidden = !clinician || state.role === "legacy";
  elements["other-view-link"].textContent = clinician ? "Open patient view" : "Clinician workspace";
  elements["other-view-link"].href = clinician
    ? (state.patientId ? `/patient/${encodeURIComponent(state.patientId)}` : "/patient")
    : "/clinician";
  const brand = document.querySelector(".brand");
  if (brand) brand.href = state.role === "legacy" ? "/" : clinician ? "/clinician" : `/patient/${encodeURIComponent(state.patientId || "")}`;
  if (clinician) {
    document.querySelector(".inspection-controls")?.setAttribute("hidden", "");
    elements["case-select"].closest(".case-controls")?.classList.add("clinician-controls");
    elements["advance-button"].textContent = "Enter next record →";
    elements["play-button"].hidden = true;
    elements["reset-button"].textContent = "Reset this case";
    elements["sequence-progress"].textContent = "Enter one record at a time. Publish only after checking the change.";
  } else {
    document.querySelector(".inspection-controls")?.removeAttribute("hidden");
    elements["play-button"].hidden = false;
    elements["reset-button"].textContent = "Start over";
  }
}

function updateControls() {
  const hasCase = Boolean(state.selectedCase);
  const available = hasCase && !state.busy;
  const pendingReview = Boolean(reviewProposal() || state.view?.review_pending);
  elements["case-select"].disabled = state.busy || !careStories().length;
  elements["advance-button"].disabled = !available || !hasNextDelivery() || pendingReview;
  if (state.role === "clinician") elements["advance-button"].textContent = isImportedStory() ? "Add another record →" : "Enter next record →";
  elements["play-button"].disabled = !available || (!state.playing && !hasNextDelivery());
  elements["play-button"].textContent = state.playing ? "Pause" : "Play sequence";
  elements["import-button"].disabled = !available || pendingReview || isImportedStory();
  elements["import-button"].hidden = isImportedStory();
  elements["patient-select"].disabled = !available;
  elements["scenario-select"].disabled = !available || pendingReview || !list(state.selectedCase?.scenarios).length;
  elements["scenario-button"].disabled = !available || pendingReview || !elements["scenario-select"].value;
  const extraRecord = isImportedStory() || isRecordTrial();
  elements["scenario-select"].hidden = extraRecord;
  elements["scenario-button"].hidden = extraRecord;
  elements["scenario-select"].previousElementSibling.hidden = extraRecord;
  const scenarioControls = elements["scenario-select"].closest("details");
  scenarioControls.hidden = isImportedStory();
  scenarioControls.querySelector("summary").textContent = isRecordTrial() ? "Import all source records" : "Other demo options";
  elements["reset-button"].disabled = !available || !state.patientId;
  elements["refresh-button"].disabled = !available;
  elements["sources-button"].disabled = !state.patientId || state.busy;
  elements["patient-view-button"].disabled = !state.patientId || state.busy;
  elements["review-view-button"].disabled = !state.patientId || state.busy;
  const emptyStart = document.getElementById("empty-start-button");
  if (emptyStart) emptyStart.disabled = !available;
  updateMeter();
  updateRecordImportControls();
}

function updateMeter() {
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
      : `Update ${state.view.scenario_progress.completed} of ${state.view.scenario_progress.total}. Receive one update at a time.`;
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
      : "Choose a story sequence, or receive the next care update one at a time.";
  }
  if (isRecordTrial()) {
    elements["sequence-progress"].textContent = reviewProposal() || state.view?.review_pending
      ? "Review and publish this update before entering the next record."
      : Number(recorded || 0) >= denominator && denominator > 0
        ? "All source records have arrived. The complete record can also be imported for comparison."
        : state.selectedCase.next_record_title
          ? `Next record: ${state.selectedCase.next_record_title}. Use Enter next record to read it.`
          : "Enter one source record at a time, then review and publish the update.";
  }
}

function renderPatientSelect() {
  const select = elements["patient-select"];
  select.replaceChildren();
  const canonical = canonicalPatient();
  const options = new Map();
  if (canonical) options.set(canonical, "Care story patient");
  state.patients.forEach((patient) => {
    const id = typeof patient === "string" ? patient : patientId(patient);
    if (id) options.set(id, textValue(patient.name || patient.display_name, id));
  });
  if (state.patientId && !options.has(state.patientId)) options.set(state.patientId, state.patientId);
  options.forEach((label, value) => {
    const option = node("option", "", label === value ? value : `${label} · ${value}`);
    option.value = value;
    select.append(option);
  });
  select.value = state.patientId || canonical;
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
    ? `${trial.delivery_count} original records. Select this example, then use Enter next record to review them one at a time.`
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
  $("record-import-submit").textContent = addingToCurrent ? "Add record for review" : "Create pathway";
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
  elements["page-title"].textContent = textValue(selected?.name, "A clearer view of care.");
  elements["scenario-select"].replaceChildren();
  const placeholder = node("option", "", "Select a story sequence…");
  placeholder.value = "";
  elements["scenario-select"].append(placeholder);
  list(selected?.scenarios).forEach((scenario) => {
    const option = node("option", "", scenarioOptionLabel(scenario));
    option.value = scenario.id;
    elements["scenario-select"].append(option);
  });
  // Keep the selector aligned with the scenario that is actually being played.
  // Falling back to the full sequence is useful only before a scenario starts;
  // after a refresh it otherwise makes a correction/reschedule demo look as if
  // it silently changed back to the ordinary story.
  const activeScenarioId = state.view?.demo_context?.kind === "scenario"
    ? state.view.demo_context.scenario_id
    : null;
  const activeScenario = list(selected?.scenarios).find((scenario) => scenario.id === activeScenarioId);
  const defaultSequence = list(selected?.scenarios).find((scenario) => scenario.id?.endsWith("-sequential"));
  if (activeScenario) elements["scenario-select"].value = activeScenario.id;
  else if (defaultSequence) elements["scenario-select"].value = defaultSequence.id;
  renderPatientSelect();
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

function actionBucket(action) {
  if (action.conditional || action.status === "conditional") return "conditional";
  if (action.scheduled_start || action.arrival_time || ["booked", "planned"].includes(action.status)) return "scheduled";
  if (action.status === "active") return "ongoing";
  return "next";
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

function actionHeadline(action, activity) {
  const title = activity?.title || action.title || action.text || "Recorded next step";
  if (action.bucket === "waiting") return `Waiting for ${title.toLowerCase()}`;
  if (action.arrival_time) return `Arrive for ${title.toLowerCase()}`;
  if (action.status === "planned") return `${title} is planned`;
  if (action.scheduled_start || action.status === "booked") return `Attend ${title.toLowerCase()}`;
  if (action.bucket === "waiting") return `Waiting for ${title.toLowerCase()}`;
  if (activity?.display_kind === "instructions" || !activity) return action.text || title;
  return title;
}

function nextActionItem(action, showTiming = true, primary = false) {
  const activity = findActivity(action.activity_id);
  const item = node(activity ? "button" : "div", `next-item${primary ? " next-primary" : ""}`);
  if (activity) { item.type = "button"; item.addEventListener("click", () => openActivity(activity, item)); }
  const copy = node("span");
  copy.append(node("span", "next-title", actionHeadline(action, activity)));
  copy.append(node("span", `next-status ${statusClass(action.status)}`, statusLabel(action.status)));
  const timing = [];
  if (showTiming && action.scheduled_start) {
    const planned = formatDate(action.scheduled_start);
    timing.push(action.status === "planned" && /^\d{4}-\d{2}$/.test(textValue(action.scheduled_start)) ? `Planned for ${planned} · time not confirmed` : planned);
  }
  if (showTiming && action.arrival_time) timing.push(`Arrive ${formatDate(action.arrival_time, true)}`);
  if (timing.length) copy.append(node("span", "next-time", timing.join(" · ")));
  const location = actionLocation(activity);
  if (showTiming && location) copy.append(node("span", "next-location", location));
  if (primary && action.status === "planned" && action.detail) {
    copy.append(node("span", "next-location", textValue(action.detail).replace(/^(?:Recall responsibility|Continuing follow-up):\s*/i, "")));
  }
  if (primary && activity) copy.append(node("span", "next-hint", "Open this step for preparation and source"));
  item.append(node("span", "next-marker", "→"), copy);
  return item;
}

function nextActionGroups(actions) {
  const groups = new Map();
  actions.forEach((action, index) => {
    const key = action.activity_id || action.fact_id || `action-${index}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(action);
  });
  const container = node("div", "next-list");
  groups.forEach((group) => {
    const wrapper = node("div", "next-group");
    wrapper.append(nextActionItem(group[0]));
    if (group.length > 1) {
      const details = node("details", "next-more");
      details.append(node("summary", "", `More recorded instructions (${group.length - 1})`));
      const additional = node("div", "next-list");
      group.slice(1).forEach((action) => additional.append(nextActionItem(action, false)));
      details.append(additional);
      wrapper.append(details);
    }
    container.append(wrapper);
  });
  return container;
}

function focusTrack(tracks, actions) {
  const actionable = new Set(actions.filter((action) => !action.conditional && action.status !== "conditional").map((action) => action.track_id));
  return tracks.find((track) => actionable.has(track.id))
    || tracks.find((track) => track.id !== "general" && track.status === "active")
    || tracks.find((track) => track.id !== "general")
    || tracks[0];
}

function activityState(activity) {
  const status = textValue(activity.status).toLowerCase();
  if (["cancelled", "stopped", "refuted", "retracted", "entered-in-error"].includes(status)) return null;
  if (["completed", "confirmed", "final", "performed", "active", "resolved"].includes(status)) return null;
  if (["booked", "planned"].includes(status) && (activity.planned_start || activity.scheduled_start || activity.arrival_time)) return { label: "Scheduled", className: "status-planned" };
  if (activity.activity_type === "test" && ["ordered", "performed"].includes(status)) return { label: "Waiting for result", className: "status-unknown" };
  if (["ordered", "planned", "unknown"].includes(status)) return { label: "Waiting", className: "status-unknown" };
  return null;
}

function statusActivityItem(activity, stateInfo) {
  const item = node("button", "status-item");
  item.type = "button";
  item.addEventListener("click", () => openActivity(activity, item));
  const copy = node("span", "status-item-copy");
  copy.append(node("span", "status-item-title", activity.title || "Recorded care"));
  const timing = activity.planned_start || activity.scheduled_start || activity.arrival_time;
  if (timing) copy.append(node("span", "status-item-time", formatDate(timing)));
  item.append(copy, node("span", `status-item-state ${stateInfo.className}`, stateInfo.label), node("span", "status-item-arrow", "›"));
  return item;
}

function renderWaitingAndScheduled(actions) {
  const actionIds = new Set(actions.map((action) => action.activity_id));
  const candidates = activeActivities()
    .filter((activity) => !actionIds.has(activity.id))
    .map((activity) => ({ activity, stateInfo: activityState(activity) }))
    .filter((item) => item.stateInfo)
    .sort((a, b) => String(a.activity.planned_start || a.activity.scheduled_start || a.activity.clinical_time || "").localeCompare(String(b.activity.planned_start || b.activity.scheduled_start || b.activity.clinical_time || "")));
  if (!candidates.length) return null;
  const section = node("section", "status-panel");
  const heading = node("div", "section-heading");
  heading.append(node("h2", "", "Waiting or scheduled"), node("span", "count", `${candidates.length} recorded`));
  section.append(heading);
  const listNode = node("div", "status-list");
  candidates.slice(0, 4).forEach(({ activity, stateInfo }) => listNode.append(statusActivityItem(activity, stateInfo)));
  section.append(listNode);
  if (candidates.length > 4) {
    const more = node("details", "status-more");
    more.append(node("summary", "", `Show ${candidates.length - 4} more`));
    const extra = node("div", "status-list");
    candidates.slice(4).forEach(({ activity, stateInfo }) => extra.append(statusActivityItem(activity, stateInfo)));
    more.append(extra);
    section.append(more);
  }
  return section;
}

function renderOverview(tracks) {
  const overview = node("div", "overview");
  const summary = state.view?.patient_summary || {};
  const sections = summary.sections || { now: list(state.view?.next_actions), waiting: [], scheduled: [], ongoing: [], conditional: [] };
  const primary = summary.primary_next_action || sections.now?.[0] || sections.scheduled?.[0] || sections.waiting?.[0] || null;
  const focusId = summary.current_stage?.track_id;
  const focus = tracks.find((track) => track.id === focusId) || focusTrack(tracks, list(state.view?.next_actions));
  const stage = node("section", "stage-panel now-panel");
  const heading = node("div", "section-heading");
  heading.append(node("h2", "", "Where you are now"), node("span", "section-note", "Current care stage"));
  stage.append(heading);
  if (focus) {
    const current = node("div", "current-stage");
    current.append(node("div", "stage-name", stageLabel(focus)), node("div", "stage-track", focus.title || human(focus.id)));
    const status = textValue(focus.status || focus.current_stage?.status);
    if (status) current.append(node("span", `stage-status status-${status.toLowerCase()}`, human(status)));
    stage.append(current);
    const stageActivity = list(focus.activities)
      .filter((activity) => activity.phase === focus.current_stage && list(activity.source_keys).length)
      .sort((a, b) => String(b.clinical_time || b.planned_start || "").localeCompare(String(a.clinical_time || a.planned_start || "")))[0];
    if (stageActivity) {
      const evidence = node("button", "inline-evidence stage-evidence", "See the record behind this stage");
      evidence.type = "button";
      evidence.setAttribute("aria-label", "Open a source record supporting this care stage");
      evidence.addEventListener("click", () => openActivity(stageActivity, evidence));
      stage.append(evidence);
    }
  }
  const diagnoses = list(state.view?.summary?.current_diagnoses).filter((diagnosis) => {
    const activity = findActivity(diagnosis.activity_id);
    return !focus || !activity || activity.track_id === focus.id;
  });
  if (diagnoses.length) {
    const diagnosis = node("p", "summary-copy");
    const currentDiagnosis = diagnoses[0];
    const activity = findActivity(currentDiagnosis.activity_id);
    diagnosis.append(node("strong", "summary-label", "Recorded assessment"), document.createTextNode(currentDiagnosis.text || "The clinician's current assessment is recorded."));
    if (activity) {
      const evidence = node("button", "inline-evidence", "See source and explanation");
      evidence.type = "button";
      evidence.setAttribute("aria-label", "Open the source record and fixed explanation for this assessment");
      evidence.addEventListener("click", () => openActivity(activity, evidence));
      diagnosis.append(evidence);
    }
    stage.append(diagnosis);
  }
  list(summary.assessment_alerts).forEach((item) => {
    const alert = node("aside", "assessment-review-alert");
    alert.setAttribute("role", "note");
    alert.append(node("strong", "assessment-review-title", item.title || "A test report was corrected"));
    alert.append(node("p", "", item.message || "The care team has been notified. No newer clinician assessment is recorded yet."));
    const sources = [...new Set(list(item.source_keys).filter(Boolean))];
    if (sources.length) {
      const links = node("div", "assessment-review-sources");
      sources.forEach((key) => links.append(sourceButton(key, () => renderPathway())));
      alert.append(links);
    }
    stage.append(alert);
  });
  const otherTracks = tracks.filter((track) => focus && track.id !== focus.id && track.id !== "general");
  if (otherTracks.length) {
    const context = node("p", "track-context");
    context.append(node("strong", "summary-label", "Also in this record"));
    otherTracks.forEach((track) => {
      const linkedActivity = list(track.activities)
        .filter((activity) => list(activity.source_keys).length)
        .sort((a, b) => {
          const aRelevant = track.status === "completed" && a.status === "completed" ? 1 : 0;
          const bRelevant = track.status === "completed" && b.status === "completed" ? 1 : 0;
          return bRelevant - aRelevant || String(b.clinical_time || "").localeCompare(String(a.clinical_time || ""));
        })[0];
      const label = `${track.title} · ${track.status === "completed" ? "Completed" : stageLabel(track)}`;
      if (linkedActivity) {
        const link = node("button", "track-context-link", label);
        link.type = "button";
        link.setAttribute("aria-label", `Open a source record supporting ${label}`);
        link.addEventListener("click", () => openActivity(linkedActivity, link));
        context.append(link);
      } else {
        context.append(node("span", "track-context-value", label));
      }
    });
    stage.append(context);
  }
  const next = node("section", "next-panel");
  const nextHeading = node("div", "section-heading");
  nextHeading.append(node("h2", "", "Your next step"), node("span", "section-note", primary ? "Most important" : "No action due now"));
  next.append(nextHeading);
  if (primary) {
    next.append(nextActionItem(primary, true, true));
  } else {
    next.append(node("p", "quiet-copy", "No patient action is due in the information received so far. The care team may still be processing the next step."));
  }
  overview.append(stage, next);
  const section = (title, items, className, summaryLabel) => {
    if (!items?.length) return null;
    const panel = node("section", `status-panel ${className || ""}`);
    const panelHeading = node("div", "section-heading");
    panelHeading.append(node("h2", "", title), node("span", "count", `${items.length} ${items.length === 1 ? "item" : "items"}`));
    panel.append(panelHeading);
    const visible = items.slice(0, 3);
    const listNode = node("div", "status-list");
    visible.forEach((item) => listNode.append(nextActionItem(item, true)));
    panel.append(listNode);
    if (items.length > visible.length) {
      const more = node("details", "status-more");
      more.append(node("summary", "", `${summaryLabel || "Show more"} (${items.length - visible.length})`));
      more.append(nextActionGroups(items.slice(visible.length)));
      panel.append(more);
    }
    return panel;
  };
  const completed = Number(summary.completed_count || 0);
  if (completed) {
    const completedPanel = node("section", "status-panel completed-panel");
    completedPanel.append(node("div", "section-heading", ""));
    completedPanel.firstChild.append(node("h2", "", "Already completed"), node("span", "count", `${completed} recorded`));
    completedPanel.append(node("p", "quiet-copy", "Completed care is shown in the timeline below. Open any step to see what was recorded and where it came from."));
    overview.append(completedPanel);
  }
  const waiting = section("Waiting for an update", sections.waiting, "waiting-panel", "Show more waiting items");
  const scheduled = section("Scheduled or planned later", sections.scheduled, "scheduled-panel", "Show more planned items");
  const ongoing = section("Ongoing care", sections.ongoing, "ongoing-panel", "Show more ongoing items");
  const conditional = section("Only if needed", sections.conditional, "conditional-panel", "Show more conditions");
  [waiting, scheduled, ongoing, conditional].filter(Boolean).forEach((panel) => overview.append(panel));
  return overview;
}

function activityCard(activity) {
  const item = node("li", "timeline-item");
  const time = node("div", "timeline-time");
  const [day, clock] = timeParts(activity.clinical_time || activity.performed_start || activity.planned_start || activity.scheduled_start);
  time.append(node("strong", "", day), node("span", "", clock));
  const added = list(state.view?.changes?.added).includes(activity.id);
  const updated = list(state.view?.changes?.updated).includes(activity.id);
  const button = node("button", `activity-card${added ? " new" : updated ? " updated" : ""}`);
  button.type = "button";
  button.setAttribute("aria-label", `${activity.title || "Care activity"}. View details and source evidence.`);
  const top = node("span", "activity-topline");
  const kind = activity.display_kind === "context" ? "Recorded context" : activity.display_kind === "instructions" ? "Care instructions" : human(activity.activity_type || activity.phase || "Care activity");
  top.append(node("span", "activity-kind", kind));
  if (activity.status) top.append(node("span", `status ${statusClass(activity.status)}`, human(activity.status)));
  button.append(top, node("span", "activity-title", activity.title || "Care activity"));
  const facts = list(activity.facts);
  const preview = [...new Set(facts.slice(0, 2).map((fact) => textValue(fact.text)).filter(Boolean))].join(" ");
  if (preview) button.append(node("span", "activity-preview", preview));
  const footer = node("span", "activity-footer");
  const evidence = node("span", "evidence-count");
  evidence.append(node("span", "evidence-dot"), document.createTextNode(`${facts.length} ${facts.length === 1 ? "recorded fact" : "recorded facts"}`));
  footer.append(evidence);
  const timing = node("span", "timing-note");
  if (added || updated) timing.append(node("span", "change-label", added ? "New" : "Updated"));
  if (activity.arrival_time) timing.append(document.createTextNode(`Arrive ${formatDate(activity.arrival_time, true)}`));
  else if (activity.planned_start || activity.scheduled_start) timing.append(document.createTextNode(`Planned ${formatDate(activity.planned_start || activity.scheduled_start, true)}`));
  if (timing.childNodes.length) footer.append(timing);
  button.append(footer, node("span", "activity-arrow", "›"));
  button.addEventListener("click", () => openActivity(activity, button));
  item.append(time, button);
  return item;
}

function renderTrackTimeline(container, track) {
  container.replaceChildren();
  if (!list(track.activities).length) { container.append(node("p", "quiet-copy", "No activities have been recorded for this care track.")); return; }
  const steps = list(track.steps);
  if (steps.length) {
    const byId = new Map(list(track.activities).map((activity) => [activity.id, activity]));
    steps.forEach((step, index) => {
      const group = node("details", "care-step");
      group.open = index === steps.length - 1;
      const summary = node("summary", "care-step-summary");
      summary.append(node("span", "care-step-date", formatDate(step.clinical_date) || "Date not recorded"), node("span", "care-step-title", step.title), node("span", "care-step-count", `${step.activity_count} recorded ${step.activity_count === 1 ? "item" : "items"}`));
      const timeline = node("ol", "timeline");
      list(step.activity_ids).forEach((id) => { const activity = byId.get(id); if (activity) timeline.append(activityCard(activity)); });
      group.append(summary, timeline);
      container.append(group);
    });
    return;
  }
  const timeline = node("ol", "timeline");
  list(track.activities).forEach((activity) => timeline.append(activityCard(activity)));
  container.append(timeline);
}

function renderUpdateSummary() {
  const update = state.view?.last_update;
  if (!update) return null;
  const section = node("details", "update-summary");
  const heading = node("div", "update-summary-heading");
  heading.append(node("div", "", ""));
  heading.firstChild.append(node("p", "eyebrow", "Latest update"), node("h2", "", "What changed"));
  heading.append(node("span", "update-time", formatDate(update.received_at)));
  const summary = node("summary", "update-summary-toggle");
  summary.append(heading, node("span", "update-summary-chevron", "›"));
  section.append(summary);
  const body = node("div", "update-summary-body");

  const documents = list(update.documents);
  const received = node("div", "update-received");
  received.append(node("h3", "", documents.length === 1 ? "New record" : "New records"));
  if (documents.length) {
    const documentList = node("ul", "update-document-list");
    documents.forEach((item) => {
      const row = node("li");
      row.append(sourceButton(item.key, () => renderPathway()));
      documentList.append(row);
    });
    received.append(documentList);
  } else {
    received.append(node("p", "quiet-copy", "A previously received record was recognized again."));
  }
  body.append(received);

  if (update.pathway_changed === false) {
    body.append(node("p", "update-no-change", "This record repeated information already received. The pathway stayed the same."));
    section.append(body);
    return section;
  }

  const labels = { added: "Added to the pathway", updated: "Changed in the pathway", removed: "Removed from the current plan" };
  const order = ["added", "updated", "removed"];
  const changes = list(update.change_details);
  const anyChanges = order.some((type) => changes.some((item) => item.type === type));
  const appointmentChanged = changes.some((item) =>
    (item.type === "updated" && (item.previous?.has_appointment_fact || item.current?.has_appointment_fact))
    || (item.type === "removed" && item.previous?.has_appointment_fact)
  );
  if (appointmentChanged) section.open = true;
  if (!anyChanges) {
    body.append(node("p", "update-no-change", "This record arrived, but it did not change the current pathway."));
    section.append(body);
    return section;
  }
  order.forEach((type) => {
    const items = changes.filter((item) => item.type === type);
    if (!items.length) return;
    const group = node("div", `update-change-group update-${type}`);
    group.append(node("h3", "", labels[type]));
    items.forEach((item) => {
      const entry = node("article", "update-change");
      entry.append(node("h4", "", item.title || "Care activity"));
      if (item.status) entry.append(node("span", "status", human(item.status)));
      const previous = item.previous || {};
      const current = item.current || {};
      if (type === "updated" && (previous.has_appointment_fact || current.has_appointment_fact)) {
        const previousTime = previous.planned_start || previous.scheduled_start || previous.arrival_time;
        const currentTime = current.planned_start || current.scheduled_start || current.arrival_time;
        if (previousTime && previousTime !== currentTime) {
          const comparison = node("div", "update-before-after");
          const before = node("div", "update-before");
          before.append(node("span", "update-label", "Previous arrangement"), node("strong", "", formatDate(previousTime)), node("span", "update-muted", "No longer current"));
          const after = node("div", "update-after");
          const cancelled = current.status === "cancelled";
          after.append(node("span", "update-label", cancelled ? "Current status" : "Current arrangement"), node("strong", "", cancelled ? "Cancelled" : currentTime ? formatDate(currentTime) : "Time not recorded"), node("span", "update-muted", cancelled ? "The old booking is not active" : "Use this arrangement"));
          comparison.append(before, after);
          entry.append(comparison);
        }
      } else if (type === "removed" && previous.has_appointment_fact) {
        const oldTime = previous.planned_start || previous.scheduled_start || previous.arrival_time;
        entry.append(node("p", "update-change-note", oldTime ? `The appointment on ${formatDate(oldTime)} was removed from the current plan.` : "This appointment was removed from the current plan."));
      }
      if (item.evidence?.length) {
        item.evidence.forEach((fact) => {
          if (fact.text) entry.append(node("p", "update-fact", fact.text));
          list(fact.quotes).forEach((quote) => entry.append(node("blockquote", "evidence-quote", typeof quote === "string" ? quote : textValue(quote.quote || quote.text))));
        });
      } else if (type === "removed") {
        entry.append(node("p", "update-fact", "This item is no longer part of the current plan because the newly received record changed its status."));
      }
      const keys = [...new Set([...(item.source_keys || []), ...documents.map((document) => document.key)])];
      keys.forEach((key) => entry.append(sourceButton(key, () => renderPathway())));
      group.append(entry);
    });
    body.append(group);
  });
  section.append(body);
  return section;
}

function renderPathway() {
  const patientMode = state.role === "patient" || (state.role === "legacy" && state.mode === "patient");
  applyRoleChrome();
  elements["patient-view-button"].classList.toggle("active", patientMode);
  elements["patient-view-button"].setAttribute("aria-pressed", String(patientMode));
  elements["review-view-button"].classList.toggle("active", !patientMode);
  elements["review-view-button"].setAttribute("aria-pressed", String(!patientMode));
  elements["review-view-button"].replaceChildren(document.createTextNode("Clinician review"));
  if (reviewProposal() && (state.role === "clinician" || state.role === "legacy")) elements["review-view-button"].append(node("span", "view-badge", "1"));
  if (state.role === "clinician" || (state.role === "legacy" && state.mode === "review")) {
    renderReview();
    if (typeof PatientUI !== "undefined") PatientUI.clinicianContacts();
    return;
  }
  renderPatientPathway();
}

function renderPatientPathway() {
  if (typeof PatientUI !== "undefined") { PatientUI.render(); return; }
  const content = elements["pathway-content"];
  content.replaceChildren();
  content.setAttribute("aria-busy", "false");
  elements["page-title"].textContent = textValue(state.selectedCase?.name, "Your care pathway");
  const tracks = [...list(state.view?.tracks)].sort((a, b) => Number(a.id === "general") - Number(b.id === "general"));
  const hasActivities = tracks.some((track) => list(track.activities).length);
  const meta = [state.selectedCase?.name || "Care pathway"];
  if (state.view?.as_of) meta.push(`Updated ${formatDate(state.view.as_of)}`);
  elements["page-meta"].textContent = meta.filter(Boolean).join(" · ");
  elements["record-version"].textContent = state.view?.as_of ? "All times shown in Finnish local time" : "Evidence attached to every activity";
  elements["source-count"].textContent = String(state.sources.length);
  updateMeter();
  const updateSummary = renderUpdateSummary();
  if (!hasActivities) {
    if (state.view?.status === "awaiting_review" || state.view?.review_pending || reviewProposal()) {
      content.append(emptyState("Your pathway is being prepared.", "Your care team is checking the new information before it appears here."));
      return;
    }
    if (state.view?.status === "updating") {
      content.append(emptyState("The care pathway is being updated.", "The received records are being read. Use Refresh to check for the saved result."));
      return;
    }
    content.append(emptyState("Your care pathway will appear here.", "When your care team shares an update, you will be able to see what has happened and what comes next."));
    return;
  }
  if (state.view?.review_pending || state.view?.update_status === "under_review" || state.review?.status === "pending") {
    const reviewNote = node("aside", "pathway-pending-note");
    reviewNote.append(node("strong", "", "New information is being checked."), node("span", "", "This page shows the last confirmed care plan. Your care team will update it after review."));
    content.append(reviewNote);
  }
  content.append(renderOverview(tracks));
  const section = node("section", "pathway-section");
  const heading = node("div", "pathway-heading");
  heading.append(node("h2", "", "The care story"), node("p", "", "Open any step to see its source record."));
  section.append(heading);
  const tabs = node("div", "track-tabs");
  tabs.setAttribute("role", "tablist");
  tabs.setAttribute("aria-label", "Care tracks");
  const panel = node("div");
  panel.id = "track-panel";
  panel.setAttribute("role", "tabpanel");
  panel.tabIndex = 0;
  if (!tracks.some((track) => track.id === state.activeTrack)) state.activeTrack = tracks[0].id;
  tracks.forEach((track, index) => {
    const tab = node("button", "track-tab");
    tab.type = "button";
    tab.id = `track-tab-${index}`;
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-controls", "track-panel");
    tab.setAttribute("aria-selected", String(track.id === state.activeTrack));
    tab.tabIndex = track.id === state.activeTrack ? 0 : -1;
    tab.append(document.createTextNode(track.title || human(track.id)), node("span", "track-tab-count", list(track.activities).length));
    tab.addEventListener("click", () => {
      state.activeTrack = track.id;
      [...tabs.children].forEach((other) => { other.setAttribute("aria-selected", String(other === tab)); other.tabIndex = other === tab ? 0 : -1; });
      panel.setAttribute("aria-labelledby", tab.id);
      renderTrackTimeline(panel, track);
    });
    tab.addEventListener("keydown", (event) => {
      let target;
      if (event.key === "ArrowRight") target = (index + 1) % tracks.length;
      if (event.key === "ArrowLeft") target = (index - 1 + tracks.length) % tracks.length;
      if (event.key === "Home") target = 0;
      if (event.key === "End") target = tracks.length - 1;
      if (target !== undefined) { event.preventDefault(); tabs.children[target].click(); tabs.children[target].focus(); }
    });
    tabs.append(tab);
    if (track.id === state.activeTrack) panel.setAttribute("aria-labelledby", tab.id);
  });
  renderTrackTimeline(panel, tracks.find((track) => track.id === state.activeTrack));
  section.append(tabs, panel);
  const issues = list(state.view?.issues);
  if (issues.length) {
    const details = node("details", "issue-details");
    details.append(node("summary", "", `${issues.length} ${issues.length === 1 ? "record item" : "record items"} to inspect`));
    const items = node("ul");
    issues.forEach((issue) => items.append(node("li", "", issue.message || human(issue.code) || "Record information needs review")));
    details.append(items);
    section.append(details);
  }
  content.append(section);
  if (updateSummary) content.append(updateSummary);
}

function reviewProposal() {
  return state.review?.proposal || state.review?.pending_proposal || state.review?.pending ||
    (state.review?.status === "pending" ? state.review : null);
}

function pathwayActivities(view) {
  return list(view?.tracks).flatMap((track) => list(track.activities).map((activity) => ({
    ...activity,
    _track_title: track.title || human(track.id),
  })));
}

function activityReviewSignature(activity) {
  return JSON.stringify({
    title: activity.title || "",
    status: activity.status || "",
    type: activity.activity_type || "",
    phase: activity.phase || "",
    clinical_time: activity.clinical_time || "",
    planned_start: activity.planned_start || activity.scheduled_start || "",
    planned_end: activity.planned_end || activity.scheduled_end || "",
    performed_start: activity.performed_start || "",
    performed_end: activity.performed_end || "",
    facts: list(activity.facts).map((fact) => ({ text: fact.text || "", details: list(fact.details).map((detail) => [detail.name, detail.value]) })),
    patient_explanation: activity.patient_explanation || activity.patientExplanation || "",
  });
}

function reviewDiff(currentView, proposedView) {
  const current = new Map(pathwayActivities(currentView).map((activity) => [activity.id, activity]));
  const proposed = new Map(pathwayActivities(proposedView).map((activity) => [activity.id, activity]));
  const changes = { added: [], updated: [], removed: [], unchanged: [] };
  proposed.forEach((activity, id) => {
    const previous = current.get(id);
    if (!previous) changes.added.push(activity);
    else if (activityReviewSignature(previous) !== activityReviewSignature(activity)) changes.updated.push({ ...activity, previous });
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
  button.addEventListener("click", () => openSource(source.key, () => renderPathway()));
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
    keys.forEach((key) => item.append(sourceButton(key, () => renderPathway())));
    content.append(item);
  });
  if (!facts.length) content.append(node("p", "review-extra", "No individual fact details were attached to this change."));
  wrapper.append(content);
  return wrapper;
}

function reviewChangeItem(activity, kind) {
  const article = node("article", `review-change review-${kind}`);
  const heading = node("div", "review-change-heading");
  heading.append(node("div", "", ""));
  heading.firstChild.append(node("h3", "", activity.title || "Care activity"), node("span", "review-track", activity._track_title || "Care pathway"));
  if (activity.status) heading.append(node("span", `status ${statusClass(activity.status)}`, statusLabel(activity.status)));
  article.append(heading);
  if (kind === "updated" && activity.previous) {
    const beforeAfter = node("div", "review-before-after");
    beforeAfter.append(node("div", "", ""));
    beforeAfter.firstChild.append(node("span", "review-label", "Before"), node("p", "", `${activity.previous.title || "Care activity"} · ${statusLabel(activity.previous.status)}`));
    beforeAfter.append(node("div", "", ""));
    beforeAfter.lastChild.append(node("span", "review-label", "Proposed"), node("p", "", `${activity.title || "Care activity"} · ${statusLabel(activity.status)}`));
    article.append(beforeAfter);
  }
  const explanation = textValue(activity.patient_explanation || activity.patientExplanation);
  if (explanation) {
    const wording = node("div", "review-patient-wording");
    wording.append(node("span", "review-label", "Patient-facing explanation"), node("p", "", explanation));
    article.append(wording);
  }
  list(state.review?.edits).filter((edit) => edit.activity_id === activity.id).forEach((edit) => {
    const record = node("p", "review-edit-record", `Wording changed by ${human(edit.editor)} · ${formatDate(edit.edited_at)}${edit.note ? ` · Reason: ${edit.note}` : ""}`);
    article.append(record);
  });
  if (kind === "removed") article.append(node("p", "review-extra", "This activity is no longer included in the proposed patient pathway."));
  if (kind !== "removed") article.append(reviewEvidence(activity));
  if (kind !== "removed") article.append(reviewEditForm(activity));
  return article;
}

function reviewEditForm(activity) {
  const details = node("details", "review-edit");
  details.append(node("summary", "", "Edit patient wording"));
  const form = node("form", "review-edit-form");
  const titleLabel = node("label", "", "Patient-facing title");
  const title = node("input", "review-edit-input");
  title.type = "text";
  title.maxLength = 500;
  title.value = textValue(activity.title);
  titleLabel.append(title);
  form.append(titleLabel);
  const explanationLabel = node("label", "", "Patient-facing explanation");
  const explanation = node("textarea", "review-edit-input");
  explanation.rows = 3;
  explanation.maxLength = 500;
  explanation.value = textValue(activity.patient_explanation || activity.patientExplanation);
  explanationLabel.append(explanation);
  form.append(explanationLabel);
  const reasonLabel = node("label", "", "Why this wording was changed (required)");
  const reason = node("textarea", "review-edit-input");
  reason.rows = 2;
  reason.maxLength = 500;
  reason.required = true;
  reasonLabel.append(reason);
  form.append(reasonLabel);
  const saveActions = node("div", "review-edit-actions");
  [["title", "Save title"], ["patient_explanation", "Save explanation"]].forEach(([field, label]) => {
    const save = node("button", "button review-edit-save", label);
    save.type = "submit";
    save.dataset.field = field;
    saveActions.append(save);
  });
  form.append(saveActions);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const field = event.submitter?.dataset.field;
    const value = field === "patient_explanation" ? explanation.value.trim() : title.value.trim();
    if (!value || !reason.value.trim()) {
      notice("Add the new wording and a short reason before saving.", true);
      return;
    }
    await editReview(activity, field, value, reason.value.trim());
  });
  details.append(form);
  return details;
}

async function editReview(activity, field, value, note) {
  const proposal = reviewProposal();
  const id = encodeURIComponent(state.patientId || "");
  if (!proposal?.proposal_id) { notice("This update has no review identifier. Refresh the record and try again.", true); return; }
  state.busy = true;
  updateControls();
  try {
    await api(`/api/patients/${id}/review/edit`, { method: "POST", body: JSON.stringify({ proposal_id: proposal.proposal_id, activity_id: activity.id, field, value, note }) });
    await refreshPatient({ quiet: true });
    notice("The wording was saved to the pending proposal. Confirm the full update when it is ready.");
    announce("Patient-facing wording updated in the pending proposal.");
  } catch (error) {
    notice(error.message, true);
  } finally {
    state.busy = false;
    updateControls();
  }
}

function reviewGroup(title, kind, activities) {
  if (!activities.length) return null;
  const section = node("section", `review-group review-group-${kind}`);
  const heading = node("div", "section-heading");
  heading.append(node("h2", "", title), node("span", "count", `${activities.length} ${activities.length === 1 ? "step" : "steps"}`));
  section.append(heading);
  activities.forEach((activity) => section.append(reviewChangeItem(activity, kind)));
  return section;
}

function renderReview() {
  const content = elements["pathway-content"];
  content.replaceChildren();
  content.setAttribute("aria-busy", "false");
  elements["page-title"].textContent = "Care team workspace";
  elements["page-meta"].textContent = [state.selectedCase?.name || "Care record", state.patientId].filter(Boolean).join(" · ");
  elements["record-version"].textContent = "Patient pathway changes only after confirmation";
  if (state.reviewError) {
    content.append(emptyState("The review list could not be opened.", "Refresh the record to try again. The patient pathway remains available."));
    return;
  }
  const proposal = reviewProposal();
  if (!proposal) {
    const complete = Boolean(state.view?.version) && !hasNextDelivery();
    const empty = emptyState(complete ? "All records in this story are published." : "Ready for the next record.",
      complete ? "Open the patient view to follow the complete care story. Reset this case when you want to start again."
        : isImportedStory() ? "Add another original record when new care information arrives. Review its changes here before publishing."
          : "Enter one record at a time. Any pathway change will appear here before it is published to the patient.");
    content.append(empty);
    if (state.view?.version) {
      const current = node("p", "clinician-current-note", "The patient page is showing the latest published pathway.");
      if (state.view.as_of) current.append(node("span", "", ` Last published ${formatDate(state.view.as_of)}.`));
      content.append(current);
    }
    return;
  }

  const proposedView = proposal.view || proposal.pathway || proposal.proposed_view || proposal.proposed_pathway || state.review?.proposed || state.review?.proposed_view || state.review?.proposed_pathway;
  const currentView = state.review?.current || state.review?.current_view || state.review?.published_view || state.view;
  const diff = reviewDiff(currentView, proposedView);
  const reported = state.review?.changes || {};
  const editedIds = new Set(list(state.review?.edits).map((edit) => edit.activity_id));
  const idsFor = (key) => new Set(list(reported[key]).map((item) => typeof item === "string" ? item : textValue(item.id || item.activity_id)));
  if (Array.isArray(reported.added)) diff.added = diff.added.filter((activity) => idsFor("added").has(activity.id));
  if (Array.isArray(reported.updated)) diff.updated = diff.updated.filter((activity) => idsFor("updated").has(activity.id) || editedIds.has(activity.id));
  if (Array.isArray(reported.removed)) diff.removed = diff.removed.filter((activity) => idsFor("removed").has(activity.id));
  const lastUpdate = proposedView?.last_update || {};
  const documentKeys = new Set([...
    list(lastUpdate.source_keys),
    ...list(lastUpdate.documents).map((document) => document.key),
    ...list(proposal.source_keys),
  ].filter(Boolean));
  const sources = list(state.review?.source_records).length ? list(state.review.source_records) : list(state.review?.sources).length ? list(state.review.sources) : state.sources.filter((source) => documentKeys.has(source.key));
  const intro = node("section", "review-intro");
  const introCopy = node("div");
  introCopy.append(node("p", "eyebrow", "Pathway update"), node("h2", "", `${lastUpdate.documents?.length || sources.length || 1} new ${sources.length === 1 ? "record" : "records"} to review`));
  introCopy.append(node("p", "", "Check what changed. The patient will see it after you publish."));
  intro.append(introCopy, node("span", "review-revision", `Received ${formatDate(lastUpdate.received_at || proposal.created_at)}`));
  content.append(intro);

  const body = node("div", "review-layout");
  const changes = node("div", "review-changes");
  changes.append(node("h2", "review-section-title", "Proposed changes"));
  [reviewGroup("Added to the pathway", "added", diff.added), reviewGroup("Changed", "updated", diff.updated), reviewGroup("Removed from the plan", "removed", diff.removed)]
    .filter(Boolean).forEach((section) => changes.append(section));
  if (!diff.added.length && !diff.updated.length && !diff.removed.length) {
    changes.append(node("p", "quiet-copy", "The proposed pathway has no visible differences from the confirmed pathway. Existing steps remain unchanged."));
  }
  if (diff.unchanged.length) {
    const unchanged = node("details", "review-unchanged");
    unchanged.append(node("summary", "", `${diff.unchanged.length} existing steps stay the same`));
    const listNode = node("ul");
    diff.unchanged.forEach((activity) => listNode.append(node("li", "", `${activity.title || "Care activity"} · ${activity._track_title}`)));
    unchanged.append(listNode);
    changes.append(unchanged);
  }
  body.append(changes);

  const evidence = node("aside", "review-sources");
  evidence.append(node("h2", "review-section-title", "New clinical records"));
  if (!sources.length) evidence.append(node("p", "quiet-copy", "The record list for this update could not be matched. Open a changed step to see its linked evidence."));
  else sources.forEach((source) => evidence.append(reviewSourceItem(source)));
  body.append(evidence);
  content.append(body);

  const actions = node("section", "review-actions");
  const noteLabel = node("label", "review-note-label", "Reason for rejecting (optional)");
  const note = node("textarea", "review-note");
  note.id = "review-note";
  note.rows = 2;
  note.maxLength = 500;
  noteLabel.htmlFor = note.id;
  actions.append(noteLabel, note);
  const buttons = node("div", "review-action-buttons");
  const reject = node("button", "button button-reject", state.role === "legacy" ? "Reject proposed update" : "Keep current patient pathway");
  reject.type = "button";
  reject.addEventListener("click", () => decideReview("reject", textValue(note.value).trim()));
  const confirm = node("button", "button button-confirm", state.role === "legacy" ? "Confirm and update patient pathway" : "Publish to patient");
  confirm.type = "button";
  confirm.addEventListener("click", () => decideReview("confirm"));
  buttons.append(reject, confirm);
  actions.append(buttons);
  content.append(actions);
}

async function decideReview(decision, note = "") {
  const proposal = reviewProposal();
  const id = encodeURIComponent(state.patientId || "");
  const endpoint = decision === "confirm" ? "confirm" : "reject";
  const body = { proposal_id: proposal?.proposal_id || proposal?.id, note };
  if (!body.proposal_id) { notice("This update has no review identifier. Refresh the record and try again.", true); return; }
  state.busy = true;
  updateControls();
  try {
    await api(`/api/patients/${id}/review/${endpoint}`, { method: "POST", body: JSON.stringify(body) });
    state.mode = state.role === "legacy" && decision === "confirm" ? "patient" : "review";
    await refreshPatient({ quiet: true });
    const message = decision === "confirm"
      ? state.role === "legacy" ? "The update is confirmed and now appears in the patient pathway." : "Published. The patient page is updating now."
      : state.role === "legacy" ? "The update was rejected. The patient pathway remains unchanged." : "The current patient pathway stays unchanged.";
    notice(message);
    announce(message);
  } catch (error) {
    notice(error.message, true);
  } finally {
    state.busy = false;
    updateControls();
  }
}

function showDrawer(title, eyebrow, trigger) {
  elements["drawer-title"].textContent = title;
  elements["drawer-eyebrow"].textContent = eyebrow;
  elements["drawer-body"].replaceChildren();
  if (!elements["detail-dialog"].open) {
    state.returnFocus = trigger || document.activeElement;
    elements["detail-dialog"].showModal();
    document.body.style.overflow = "hidden";
  }
  elements["detail-dialog"].scrollTop = 0;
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

function safeKnowledgeUrl(value) {
  try { const url = new URL(value); return ["https:", "http:"].includes(url.protocol) ? url.href : null; } catch { return null; }
}

function openActivity(activity, trigger) {
  if (document.body.dataset.presentation === "patient" && typeof PatientUI !== "undefined") { PatientUI.openActivity(activity, trigger); return; }
  const returnToActivity = () => openActivity(activity);
  showDrawer(activity.title || "Care activity", "Activity details", trigger);
  const body = elements["drawer-body"];
  const tags = node("div", "drawer-meta");
  [human(activity.activity_type), human(activity.status), human(activity.phase)].filter(Boolean).forEach((label) => tags.append(node("span", "drawer-tag", label)));
  body.append(tags);
  const patientExplanation = textValue(activity.patient_explanation || activity.patientExplanation);
  if (patientExplanation) {
    const explanation = drawerSection("Why this step is in your pathway");
    explanation.append(node("p", "summary-copy", patientExplanation));
    body.append(explanation);
  }
  const timeSection = drawerSection("Recorded times");
  const times = [["Clinical time", activity.clinical_time], ["Planned start", activity.planned_start || activity.scheduled_start], ["Planned end", activity.planned_end || activity.scheduled_end], ["Arrival", activity.arrival_time], ["Started", activity.performed_start], ["Finished", activity.performed_end]].filter(([, value]) => value).map(([label, value]) => [label, formatDate(value)]);
  if (times.length) { timeSection.append(detailGrid(times)); body.append(timeSection); }
  const factsSection = drawerSection("Facts & source evidence");
  const facts = list(activity.facts);
  if (!facts.length) factsSection.append(node("p", "drawer-empty", "No individual fact details were provided for this activity."));
  const renderedFactTexts = new Set();
  const renderedEvidence = new Set();
  const evidenceKey = (value) => textValue(value).trim().replace(/\s+/g, " ");
  facts.forEach((fact) => {
    const article = node("article", "fact");
    const factText = fact.text || "Recorded fact";
    const factKey = evidenceKey(factText);
    if (!renderedFactTexts.has(factKey)) {
      article.append(node("p", "fact-text", factText));
      renderedFactTexts.add(factKey);
    }
    list(fact.evidence_quotes).forEach((quote) => {
      const evidenceText = typeof quote === "string" ? quote : textValue(quote.quote || quote.text);
      const key = evidenceKey(evidenceText);
      if (key && !renderedEvidence.has(key) && key !== factKey) {
        article.append(node("blockquote", "evidence-quote", evidenceText));
        renderedEvidence.add(key);
      }
    });
    const details = list(fact.details);
    if (details.length) {
      const fields = node("details", "payload-tree fact-fields");
      fields.append(node("summary", "", `Recorded fields (${details.length})`));
      const values = node("div");
      details.forEach((detail) => {
        values.append(detailGrid([[detail.name || "Detail", detail.value]]));
        if (detail.evidence_quote) {
          const key = evidenceKey(detail.evidence_quote);
          if (key && !renderedEvidence.has(key) && key !== factKey) {
            values.append(node("blockquote", "evidence-quote", detail.evidence_quote));
            renderedEvidence.add(key);
          }
        }
      });
      fields.append(values);
      article.append(fields);
    }
    const keys = [...new Set([fact.source_key, ...list(fact.source_keys)].filter(Boolean))];
    keys.forEach((key) => article.append(sourceButton(key, returnToActivity)));
    if (fact.fact_id) article.append(node("p", "fact-id", `Fact ${fact.fact_id}`));
    factsSection.append(article);
  });
  body.append(factsSection);
  const knowledge = list(activity.knowledge)
    .map((item) => ({ ...item, url: item.url || item.source?.url }))
    .filter((item) => safeKnowledgeUrl(item.url));
  if (knowledge.length) {
    const section = drawerSection("Understand this part of your care");
    knowledge.forEach((item) => {
      const link = node("a", "knowledge-link");
      link.href = safeKnowledgeUrl(item.url);
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.append(node("strong", "", item.displayTitle || item.title || "Read more"));
      const language = item.sourceLanguage || item.source_language || item.source?.sourceLanguage;
      const languageCode = String(language || "").toLowerCase().split(/[-_]/)[0];
      const languageName = { en: "English", fi: "Finnish", sv: "Swedish" }[languageCode] || language;
      link.append(node("span", "", [languageName, item.version ? `Version ${item.version}` : null, "Opens in a new tab ↗"].filter(Boolean).join(" · ")));
      section.append(link);
    });
    body.append(section);
  }
  const keys = list(activity.source_keys);
  if (keys.length) {
    const section = drawerSection("Linked source records");
    keys.forEach((key) => section.append(sourceButton(key, returnToActivity)));
    body.append(section);
  }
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

function openSource(key, back) {
  if (document.body.dataset.presentation === "patient" && typeof PatientUI !== "undefined") { PatientUI.openSource(key, back); return; }
  const source = state.sources.find((item) => item.key === key);
  showDrawer(source ? sourceTitle(source) : "Source record", "Clinical source");
  const body = elements["drawer-body"];
  if (back) {
    const button = node("button", "text-button drawer-back", "← Back to previous view");
    button.type = "button";
    button.addEventListener("click", back);
    body.append(button);
  }
  if (!source) { body.append(node("p", "drawer-empty", `Source ${key} is linked to this step but is not available in the received source library.`)); return; }
  const payload = source.sourcePayload || source.source_payload || {};
  body.append(detailGrid([["Source key", source.key], ["Source system", source.identity?.systemId], ["Patient at source", source.identity?.sourcePatientId], ["Record ID", source.identity?.recordId], ["Revision", source.revisionId], ["Previous revision", source.predecessorRevisionId], ["Operation", human(source.operation)], ["Author role", human(source.authorRole || source.author_role)], ["Clinical time", formatDate(source.clinicalTime || source.clinical_time)], ["Authored", formatDate(source.authoredAt || source.authored_at)], ["Received", formatDate(source.received_at || source.receivedAt)], ["Revision effective", formatDate(source.revisionEffectiveAt)], ["Current revision", source.is_head === undefined ? null : source.is_head ? "Yes" : "No"], ["Active record", source.active === undefined ? null : source.active ? "Yes" : "No"], ["Organisation", source.organizationId], ["Unit", source.unitId]]));
  const documentSection = drawerSection("Source document");
  const content = payload.content || payload.text || payload.body || payload.note;
  if (typeof content === "string") documentSection.append(node("div", "source-content", content));
  else if (Array.isArray(content)) content.forEach((part) => documentSection.append(node("p", "source-content", textValue(part.text || part.content || part))));
  else documentSection.append(node("p", "drawer-empty", "This source was received as structured clinical data. Expand its fields below to inspect the original values."));
  const fields = node("details", "payload-tree");
  fields.append(node("summary", "", "Original source fields"), node("pre", "", JSON.stringify(payload, null, 2)));
  documentSection.append(fields);
  body.append(documentSection);
}

async function refreshPatient({ quiet = false, automatic = false } = {}) {
  if (!state.patientId) return;
  if (automatic && state.refreshingPatient === state.patientId) return;
  const refreshingId = state.patientId;
  state.refreshingPatient = refreshingId;
  const token = ++state.loadToken;
  const previousVersion = state.view?.version || state.lastPublishedVersion;
  const id = encodeURIComponent(state.patientId);
  elements["pathway-content"].setAttribute("aria-busy", "true");
  try {
    const sourceEndpoint = state.role === "patient" ? "published-sources" : "sources";
    const requests = [api(`/api/patients/${id}/pathway${state.role === "patient" ? "?audience=patient" : ""}`), api(`/api/patients/${id}/${sourceEndpoint}`)];
    if (state.role !== "patient") requests.push(api(`/api/patients/${id}/review`));
    const results = await Promise.allSettled(requests);
    if (token !== state.loadToken) return;
    if (results[0].status === "rejected") throw results[0].reason;
    state.view = results[0].value;
    if (state.selectedCase?._record_kind && state.view?.patient_name) {
      state.selectedCase.name = state.view.patient_name;
      renderStoryOptions();
    }
    state.sources = results[1].status === "fulfilled" ? list(results[1].value.sources) : [];
    state.review = state.role !== "patient" && results[2]?.status === "fulfilled" ? results[2].value : null;
    state.reviewError = state.role !== "patient" && results[2]?.status === "rejected" ? results[2].reason : null;
    state.lastPublishedVersion = state.view?.version || state.lastPublishedVersion;
    const renderSignature = JSON.stringify([state.view?.version, state.view?.summary?.presentation_version, state.lastKnowledgeVersion, state.view?.status, state.view?.review_pending, state.view?.update_status, state.review?.proposal?.proposal_id, state.mode, state.patientId]);
    if (!automatic || state.renderSignature !== renderSignature) {
      renderPathway();
      state.renderSignature = renderSignature;
    } else {
      elements["pathway-content"].setAttribute("aria-busy", "false");
    }
    updateControls();
    if (automatic && state.lastPublishedVersion && previousVersion !== state.lastPublishedVersion) {
      if (state.role === "patient") elements["page-meta"].append(node("strong", "patient-new-information", " · New update"));
      else notice("Your care pathway has just been updated.");
      announce("Your care pathway has just been updated.");
    }
    if (state.view?.status === "partial") notice(state.role === "patient" ? "Some care information is not available yet. The information shown here is still available." : "Some received records could not be read. Select Receive next update to retry; the available evidence is shown below.", true);
    if (results[1].status === "rejected") notice(state.role === "patient" ? "Your care pathway is available, but original records cannot be opened right now. Please try Refresh." : `The pathway is available, but its source library could not be loaded. ${results[1].reason.message}`, true);
    if (!quiet) announce("Care pathway refreshed.");
    return true;
  } catch (error) {
    if (token !== state.loadToken) return;
    elements["pathway-content"].setAttribute("aria-busy", "false");
    if (!state.view) elements["pathway-content"].replaceChildren(emptyState("The record could not be opened.", "Use Refresh to reconnect to the care record."));
    notice(error.message, true);
    return false;
  } finally {
    if (state.refreshingPatient === refreshingId) state.refreshingPatient = null;
  }
}

function selectCase(id) {
  state.mode = state.role === "clinician" ? "review" : "patient";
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
  renderCaseControls();
  applyRoleChrome();
  renderLoading();
  notice("");
  refreshPatient({ quiet: true });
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

async function submitPathwayJob(endpoint, body, { message = "Preparing a pathway update.", importedName = null } = {}) {
  if (state.busy) return null;
  state.busy = true;
  notice("");
  updateControls();
  displayJob({ status: "queued", progress: { message } });
  announce("Preparing a pathway update. The patient view changes after confirmation.");
  try {
    const created = await api(endpoint, { method: "POST", body: JSON.stringify(body) });
    if (!created.job_id) throw new Error("The server did not return a processing job. Refresh the patient record before trying again.");
    state.job = created.job_id;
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
    await refreshRecordCatalogs();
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
      state.mode = "review";
      renderStoryOptions();
    }
    if (resultPatientId) state.patientId = resultPatientId;
    rememberStorySelection();
    try { state.patients = list((await api("/api/patients")).patients); } catch { /* The current patient remains available if the index is temporarily unavailable. */ }
    renderCaseControls();
    const refreshed = await refreshPatient({ quiet: true });
    const message = reviewProposal()
      ? "New information has arrived. A pathway update is ready for clinician review; the patient view has not changed."
      : result.message || "The clinical record has been received. The proposed pathway is ready for review.";
    if (refreshed) {
      const partial = state.view?.status === "partial";
      const outcome = partial ? "Some received records could not be read. Select Receive next update to retry; the available evidence is shown below." : message;
      notice(outcome, partial); announce(outcome);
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
    state.job = null;
    elements["job-panel"].hidden = true;
    updateControls();
  }
}

async function playSequence() {
  if (state.playing) {
    state.playing = false;
    updateControls();
    announce("Sequence paused.");
    return;
  }
  if (!hasNextDelivery()) return;
  state.playing = true;
  updateControls();
  announce("Playing the care sequence.");
  try {
    while (state.playing && hasNextDelivery()) {
      const result = await startJob("advance");
      if (!result) break;
      if (state.playing && hasNextDelivery()) await new Promise((resolve) => window.setTimeout(resolve, 950));
    }
  } finally {
    state.playing = false;
    updateControls();
    if (state.view?.scenario_progress?.complete || (state.view?.delivery_progress && !hasNextDelivery())) announce("The care sequence is complete.");
  }
}

async function resetPatient() {
  if (state.busy || !state.patientId) return;
  if (!await askConfirmation({
    title: "Reset this case?",
    message: "This clears the current demo story and its saved versions so the care journey can begin again.",
    confirmLabel: "Reset this case",
  })) return;
  state.playing = false;
  state.busy = true;
  const imported = isImportedStory();
  updateControls();
  try {
    const endpoint = isRecordTrial() ? `/api/record-trials/${encodeURIComponent(state.selectedCase.id)}/reset`
      : isImportedStory() ? `/api/record-imports/${encodeURIComponent(state.patientId)}/reset`
      : `/api/patients/${encodeURIComponent(state.patientId)}/reset`;
    await api(endpoint, { method: "POST", body: JSON.stringify({}) });
    state.view = null;
    state.sources = [];
    state.review = null;
    state.reviewError = null;
    if (imported) {
      state.selectedCase = null;
      state.patientId = null;
      state.lastPublishedVersion = null;
      rememberStorySelection();
    }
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
  const results = await Promise.allSettled([api("/api/cases"), api("/api/patients"), api("/api/health"), api("/api/record-trials"), api("/api/record-imports")]);
  if (results[2].status === "fulfilled") {
    const health = results[2].value;
    const configured = health.configured === true;
    elements["service-status"].textContent = configured ? "Care records ready" : "Care records need attention";
    elements["service-dot"].classList.add(configured ? "ready" : "unavailable");
  } else {
    elements["service-status"].textContent = "Care records unavailable";
    elements["service-dot"].classList.add("unavailable");
  }
  if (results[1].status === "fulfilled") state.patients = list(results[1].value.patients);
  if (results[0].status === "rejected") {
    elements["case-select"].replaceChildren(node("option", "", "Care stories unavailable"));
    elements["pathway-content"].setAttribute("aria-busy", "false");
    elements["pathway-content"].replaceChildren(emptyState("Care records are unavailable.", "Refresh this page later to check your care pathway."));
    notice(results[0].reason.message, true);
    return;
  }
  state.cases = list(results[0].value.cases);
  if (results[3].status === "fulfilled") state.recordTrials = list(results[3].value.trials).map((trial) => ({ ...trial, _record_kind: "trial" }));
  if (results[4].status === "fulfilled") state.recordImports = list(results[4].value.imports).map((record) => ({ ...record, id: record.patient_id, _record_kind: "import", description: "Original source records, organized into a pathway for review." }));
  renderRecordCatalogControls();
  if (!careStories().length) {
    elements["pathway-content"].setAttribute("aria-busy", "false");
    elements["pathway-content"].replaceChildren(emptyState("No care stories are available.", "Add a case to the generator server to inspect its pathway here."));
    return;
  }
  const routeCase = state.role === "patient" && routePatientId
    ? careStories().find((item) => (item.patient_id || item.patientId) === routePatientId)
    : null;
  if (state.role === "patient" && routePatientId && !routeCase) {
    state.patientId = routePatientId;
    const patient = state.patients.find((item) => patientId(item) === routePatientId);
    state.selectedCase = { id: routePatientId, patient_id: routePatientId, name: patient?.name || "Your care pathway", _record_kind: "external" };
    renderCaseControls();
    applyRoleChrome();
    renderLoading();
    await refreshPatient({ quiet: true });
  } else {
    let remembered;
    try { remembered = sessionStorage.getItem(`pathway-${state.role}-story`); } catch { /* Optional browser preference. */ }
    const previous = state.role !== "patient" && careStories().find((item) => item.id === remembered);
    selectCase((routeCase || previous || careStories()[0]).id);
  }
  startPatientPolling();
}

function startPatientPolling() {
  if (state.role === "clinician") {
    if (state.pollTimer) window.clearInterval(state.pollTimer);
    state.pollTimer = window.setInterval(() => {
      if (!state.busy && document.visibilityState !== "hidden" && typeof PatientUI !== "undefined") PatientUI.clinicianContacts();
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
        state.lastKnowledgeVersion = knowledgeVersion;
        if (typeof PatientUI !== "undefined") PatientUI.refreshExplanations(knowledgeVersion);
        const signature = JSON.stringify([status.version, status.review_pending, status.update_status, status.presentation_version, knowledgeVersion]);
        const current = JSON.stringify([state.view?.version, state.view?.review_pending, state.view?.update_status, state.view?.summary?.presentation_version, state.lastKnowledgeVersion]);
        if (!state.view || signature !== current || knowledgeChanged) await refreshPatient({ quiet: true, automatic: true });
      } catch { /* Keep the confirmed care information visible during a temporary connection gap. */ }
      finally { state.pollInProgress = false; }
      if (typeof PatientUI !== "undefined") PatientUI.loadContacts(true);
    }
  }, 3000);
}

elements["case-select"].addEventListener("change", (event) => selectCase(event.target.value));
elements["patient-select"].addEventListener("change", (event) => {
  state.patientId = event.target.value;
  const matchingCase = careStories().find((item) => (item.patient_id || item.patientId) === state.patientId);
  if (matchingCase && matchingCase.id !== state.selectedCase?.id) {
    state.selectedCase = matchingCase;
    elements["case-select"].value = matchingCase.id;
    rememberStorySelection();
    renderCaseControls();
  }
  state.view = null;
  state.sources = [];
  state.activeTrack = null;
  renderLoading();
  notice("");
  refreshPatient({ quiet: true });
});
elements["scenario-select"].addEventListener("change", updateControls);
$("record-trial-select").addEventListener("change", renderRecordTrialChoice);
$("record-trial-button").addEventListener("click", () => {
  if (!state.busy) selectCase($("record-trial-select").value);
});
$("record-import-target").addEventListener("change", () => { recordImportError(""); updateRecordImportControls(); });
$("record-import-file").addEventListener("change", readImportFile);
$("record-import-form").addEventListener("submit", submitRecordImport);
elements["advance-button"].addEventListener("click", () => startJob("advance"));
elements["play-button"].addEventListener("click", playSequence);
elements["import-button"].addEventListener("click", () => startJob("import"));
elements["scenario-button"].addEventListener("click", () => startJob("scenario"));
elements["reset-button"].addEventListener("click", resetPatient);
elements["refresh-button"].addEventListener("click", () => { notice(""); refreshPatient(); });
elements["patient-view-button"].addEventListener("click", () => { state.mode = "patient"; renderPathway(); });
elements["review-view-button"].addEventListener("click", () => { state.mode = "review"; renderPathway(); });
elements["sources-button"].addEventListener("click", (event) => openSources(event.currentTarget));
elements["dismiss-notice"].addEventListener("click", () => notice(""));
elements["close-drawer"].addEventListener("click", () => elements["detail-dialog"].close());
elements["detail-dialog"].addEventListener("click", (event) => { if (event.target === elements["detail-dialog"] && event.clientX < elements["detail-dialog"].getBoundingClientRect().left) elements["detail-dialog"].close(); });
elements["detail-dialog"].addEventListener("close", () => { document.body.style.overflow = ""; state.returnFocus?.focus(); });
elements["confirmation-cancel"].addEventListener("click", () => elements["confirmation-dialog"].close("cancel"));
elements["confirmation-confirm"].addEventListener("click", () => elements["confirmation-dialog"].close("confirm"));
initialize();
