/* Patient presentation. Clinical claims come from the published projection;
   this module only arranges them and supplies ordinary interface language. */
"use strict";

const PatientUI = (() => {
  const node = (tag, className = "", content = null) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (content !== null && content !== undefined) element.textContent = String(content);
    return element;
  };
  const list = (value) => Array.isArray(value) ? value : [];
  const safeKnowledgeUrl = (value) => {
    try { const url = new URL(value, window.location.origin); return ["https:", "http:"].includes(url.protocol) ? url.href : null; }
    catch { return null; }
  };
  let contactData = null;
  let contactPatient = null;
  let contactVersion = null;
  let contactLoading = false;
  let clinicianContactSignature = null;
  let explanations = null;
  let explanationsLoading = false;
  let queuedExplanationVersion = null;
  let lastExplanationAttempt = 0;
  const expanded = new Set();

  function icon(name, size = 22) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    for (const [key, value] of Object.entries({width:size, height:size, viewBox:"0 0 24 24", fill:"none", stroke:"currentColor", "stroke-width":"1.8", "stroke-linecap":"round", "stroke-linejoin":"round", "aria-hidden":"true"})) svg.setAttribute(key, value);
    const paths = {
      check: ["m5 12 4 4L19 6"], clock: ["M12 8v4l3 2", "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0"],
      calendar: ["M5 5h14v15H5z", "M8 3v4m8-4v4M5 10h14"], pin: ["M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 0 1 14 0Z", "M14 10a2 2 0 1 1-4 0 2 2 0 0 1 4 0"],
      phone: ["M7 3H4c-1 0-1 3-1 4 1 7 7 13 14 14 1 0 4 0 4-1v-3l-5-2-2 2c-3-1-6-4-7-7l2-2Z"],
      report: ["M6 3h8l4 4v14H6z", "M14 3v5h4M9 12h6m-6 4h6"], arrow: ["M5 12h14m-5-5 5 5-5 5"], chevron: ["m9 5 7 7-7 7"],
      info: ["M12 11v6m0-10v.1", "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0"], care: ["M4 6h5l3 6 3-6h5M4 18h5l3-6 3 6h5", "M4 6v12m16-12v12"],
    };
    (paths[name] || paths.info).forEach((d) => { const p = document.createElementNS(svg.namespaceURI, "path"); p.setAttribute("d", d); svg.append(p); });
    return svg;
  }
  function button(label, handler, className = "patient-link") {
    const b = node("button", className, label); b.type = "button";
    b.addEventListener("click", () => handler(b)); return b;
  }
  function display(item) {
    const activity = item?.facts ? item : findActivity(item?.activity_id);
    const merged = item?.facts ? {...item, ...(activity?.patient_display || {})}
      : {...(activity?.patient_display || {}), ...item};
    merged.activity_id ||= activity?.id;
    merged.patient_title ||= activity?.patient_display?.patient_title || item?.title || activity?.title;
    merged.patient_text ||= activity?.patient_display?.patient_text || item?.detail || item?.text;
    merged.location ||= activity?.patient_display?.location || actionLocation(activity);
    // A resolved empty list means no preparation is currently applicable.
    // Falling back here would bring an expired clause back from its parent.
    merged.preparation = merged.preparation_resolved
      ? list(merged.preparation)
      : list(merged.preparation).length ? merged.preparation : list(activity?.patient_display?.preparation);
    merged.contact = {...(activity?.patient_display?.contact || {}), ...(item?.contact || {})};
    merged.scheduled_start ||= item?.planned_start || activity?.planned_start;
    merged.scheduled_end ||= item?.planned_end || activity?.planned_end;
    merged.arrival_time ||= activity?.arrival_time;
    return merged;
  }
  function hasUncertainPatientInstructions(item) {
    const scope = item?.applicability;
    if (scope?.state !== "unknown" || scope.reason === "scope_not_recorded") return false;
    const activities = item.facts ? [item] : [...new Set([item.activity_id, ...list(item.activity_ids)].filter(Boolean))].map(findActivity).filter(Boolean);
    const included = new Set([...list(item.fact_ids), item.fact_id].filter(Boolean));
    return activities.some((activity) => list(activity.facts).some((fact) => {
      const patientOrder = fact.fact_type === "order" && ["care", "measurement", "medication"].includes(fact.activity_type || activity.activity_type);
      return (!included.size || included.has(fact.fact_id)) && fact.instruction_scope
        && (["instruction", "work_plan"].includes(fact.fact_type) || patientOrder)
        && (fact.patient_action || fact.responsible_party === "patient")
        && !["care_team", "caregiver"].includes(fact.responsible_party)
        && activity.instruction_applicability?.[fact.fact_id]?.state === "unknown";
    }));
  }
  function dateDay(value) {
    if (!value) return "";
    if (!String(value).includes("T")) return formatDate(value);
    return new Intl.DateTimeFormat("en-GB", {weekday:"short", day:"numeric", month:"short", year:"numeric", timeZone:"Europe/Helsinki"}).format(new Date(value));
  }
  function clock(value) {
    if (!value || !String(value).includes("T")) return "";
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? "" : new Intl.DateTimeFormat("en-GB", {hour:"2-digit", minute:"2-digit", timeZone:"Europe/Helsinki"}).format(d);
  }
  function timeLabel(item) {
    const start = item.scheduled_start || item.planned_start;
    const end = item.scheduled_end || item.planned_end;
    if (!start) return "";
    let label = dateDay(start);
    const startClock = clock(start) || item.local_start_time, endClock = clock(end) || item.local_end_time;
    if (startClock) label += ` · ${startClock}`;
    if (endClock && endClock !== startClock) label += !end || dateDay(start) === dateDay(end) ? `–${endClock}` : ` – ${dateDay(end)} · ${endClock}`;
    if (/^\d{4}-\d{2}$/.test(start)) label += " · time to be confirmed";
    return label;
  }
  function row(kind, label, text) {
    if (!text) return null;
    const r = node("div", "patient-info-row");
    const copy = node("div");
    if (label) copy.append(node("span", "patient-info-label", label));
    copy.append(node("span", "patient-info-value", text));
    r.append(icon(kind), copy); return r;
  }
  function rememberedDetails(key, title, body, className = "patient-more") {
    const scopedKey = JSON.stringify([state.view?.patient_id || state.patientId || "", key]);
    const details = node("details", className); details.dataset.patientSection = scopedKey;
    details.open = expanded.has(scopedKey);
    details.append(node("summary", "", title), body);
    details.addEventListener("toggle", () => { if (details.open) expanded.add(scopedKey); else expanded.delete(scopedKey); });
    return details;
  }
  function entityKey(item = {}) {
    const keys = [...new Set(list(item.source_keys))].sort();
    const sources = keys.map((key) => {
      const meta = state.view?.source_documents?.[key] || {};
      const source = state.sources.find((entry) => entry.key === key) || {};
      return [key, meta.source_revision || source.revisionId || source.revision_id || ""];
    });
    return JSON.stringify([item.report_id || item.message_id || item.group_id || item.id || item.activity_id || "record",
      item.report_revision || item.source_revision || item.revision || "", sources]);
  }
  function listText(items, className = "patient-bullets") {
    const ul = node("ul", className);
    [...new Set(items.map((x) => textValue(x)).filter(Boolean))].forEach((x) => ul.append(node("li", "", x)));
    return ul;
  }
  function sourceDisclosure(keys, back) {
    const links = node("div", "patient-source-links");
    [...new Set(list(keys))].forEach((key) => {
      const source = state.sources.find((x) => x.key === key);
      links.append(button(source ? sourceTitle(source) : "Care record", () => openSource(key, back)));
    });
    return rememberedDetails(`source-links-${entityKey({source_keys: keys})}`, "Where this information comes from", links);
  }
  function explanationIds(item, audience = "patient") {
    if (!item) return [];
    const activities = item.facts ? [item] : [...new Set([item.activity_id, ...list(item.activity_ids)].filter(Boolean))].map(findActivity).filter(Boolean);
    const ids = (value) => [...list(value?.explanation_ids_by_audience?.[audience]),
      ...list(value?.patient_display?.explanation_ids_by_audience?.[audience]),
      ...(audience === "patient" ? [...list(value?.explanation_ids), ...list(value?.patient_display?.explanation_ids)] : [])];
    return [...new Set([...ids(item), ...activities.flatMap(ids)])];
  }
  function knowledgeSlot(item, compact = false, shown = null, supportOnly = false) {
    const byAudience = {};
    ["patient", "caregiver", "professional"].forEach((audience) => {
      let ids = explanationIds(item, audience);
      ids = ids.filter((id) => !shown?.has(audience === "patient" ? id : `${audience}:${id}`));
      if (compact && shown) {
        ids = ids.slice(0, audience === "patient" ? 1 : 3);
        ids.forEach((id) => shown.add(audience === "patient" ? id : `${audience}:${id}`));
      }
      byAudience[audience] = ids;
    });
    if (!Object.values(byAudience).some((ids) => ids.length)) return null;
    const slot = node("div", "patient-knowledge-slot");
    slot.dataset.explanationIds = byAudience.patient.join(" ");
    slot.dataset.explanationAudiences = JSON.stringify(byAudience);
    slot.dataset.patientComparableIds = explanationIds(item, "patient").join(" ");
    slot.dataset.entityKey = entityKey(item);
    slot.dataset.compact = String(compact); slot.dataset.supportOnly = String(supportOnly);
    fillKnowledge(slot); return slot;
  }
  function knowledgeBlocks(entry, audience) {
    if (!list(entry.audiences || ["patient"]).includes(audience)) return [];
    return list(entry.contentBlocks || entry.content_blocks)
      .filter((block) => list(block.audiences || entry.audiences || ["patient"]).includes(audience))
      .sort((a, b) => Number(a.displayOrder || 0) - Number(b.displayOrder || 0));
  }
  function knowledgeEntries(ids, audience) {
    return list(ids).map((id) => list(explanations?.entries).find((entry) => entry.explanationId === id))
      .filter((entry) => entry && list(entry.audiences || ["patient"]).includes(audience) &&
        (knowledgeBlocks(entry, audience).length || (!list(entry.contentBlocks || entry.content_blocks).length && entry.body)));
  }
  function knowledgeSection(entries, audience, compact, catalog = explanations || {sources: []}) {
    const section = node("section", `patient-knowledge${compact ? " patient-knowledge-compact" : ""}${audience !== "patient" ? " patient-knowledge-for-carers" : ""}`);
    if (audience === "patient") section.append(node("p", "patient-knowledge-label", "About this step · General information"));
    else section.append(node("p", "patient-knowledge-label", "General information about this step"));
    entries.slice(0, compact && audience === "patient" ? 1 : 3).forEach((entry) => {
      const article = node("div", "patient-knowledge-entry");
      article.append(node(compact ? "h4" : "h3", "", entry.title));
      const content = compact ? node("div") : article;
      const blocks = knowledgeBlocks(entry, audience);
      const previewBlock = blocks.find((block) => block.type === "text" && block.text);
      const preview = previewBlock?.text ||
        (!list(entry.contentBlocks || entry.content_blocks).length ? entry.body : "");
      if (compact && preview) article.append(node("p", "", preview));
      if (blocks.length) {
        blocks.forEach((block) => {
          const type = String(block.type || "text").toLowerCase();
          if (type === "text") {
            if (block.text && (!compact || block !== previewBlock)) content.append(node("p", "", block.text));
            return;
          }
          const rawUrl = block.url || block.path;
          const url = typeof rawUrl === "string" && rawUrl.startsWith("/knowledge-media/") ? new URL(rawUrl, window.location.origin).href : safeKnowledgeUrl(rawUrl);
          if (type === "image" && url) {
            const figure = node("figure", "patient-knowledge-media");
            const image = document.createElement("img"); image.src = url; image.alt = block.altText || block.caption || "";
            image.loading = "lazy"; figure.append(image);
            if (block.caption) figure.append(node("figcaption", "", block.caption));
            content.append(figure); return;
          }
          if (type === "video" || type === "audio") {
            content.append(node("h4", "patient-knowledge-media-title", block.title || (type === "video" ? "Explanation video" : "Audio explanation")));
            const language = {en:"English", fi:"Finnish", sv:"Swedish"}[String(block.language || "").split(/[-_]/)[0]] || block.language;
            if (block.publisherDisplay || language) content.append(node("p", "patient-knowledge-media-text", [block.publisherDisplay, language].filter(Boolean).join(" · ")));
            const alternative = block.summary || block.transcript || block.altText;
            if (alternative) content.append(node("p", "patient-knowledge-media-text", alternative));
            if (block.transcript && block.summary) {
              const transcript = node("details", "patient-knowledge-transcript"); transcript.append(node("summary", "", "Read the transcript"), node("p", "patient-knowledge-media-text", block.transcript)); content.append(transcript);
            }
            if (type === "video" && block.embedUrl) {
              const embed = safeKnowledgeUrl(block.embedUrl);
              let host = ""; try { host = new URL(embed || "").hostname; } catch { /* Invalid embed is handled by the link fallback. */ }
              if (embed && /(^|\.)youtube(?:-nocookie)?\.com$/i.test(host)) {
                const frame = document.createElement("iframe"); frame.className = "patient-knowledge-video";
                frame.src = embed; frame.title = block.title || "Patient information video"; frame.loading = "lazy";
                frame.allow = "accelerometer; clipboard-write; encrypted-media; gyroscope; picture-in-picture";
                frame.allowFullscreen = true; content.append(frame);
              }
            }
            if (url) {
              const link = document.createElement("a"); link.className = "patient-knowledge-source"; link.href = url;
              link.target = "_blank"; link.rel = "noopener noreferrer";
              link.textContent = type === "video" && /youtube/i.test(url) ? "Open on YouTube ↗" : block.title || "Open the audio";
              content.append(link);
            }
            return;
          }
          if (type === "document" && url) {
            const link = document.createElement("a"); link.className = "patient-knowledge-source"; link.href = url;
            link.target = "_blank"; link.rel = "noopener noreferrer";
            link.textContent = block.title || "Open the information sheet"; content.append(link);
          }
        });
      } else if (!compact && entry.body) content.append(node("p", "", entry.body));
      const linkedUrls = new Set(blocks.filter((b) => ["document", "video", "audio"].includes(b.type)).map((b) => safeKnowledgeUrl(b.url)).filter(Boolean));
      const sourceIds = blocks.length ? [...new Set(blocks.flatMap((block) => list(block.sourceIds ?? entry.sourceIds)))] : list(entry.sourceIds);
      const sources = list(catalog?.sources).filter((source) => sourceIds.includes(source.sourceId) && !linkedUrls.has(safeKnowledgeUrl(source.url)));
      sources.forEach((source) => {
        const url = safeKnowledgeUrl(source.url); if (!url) return;
        const a = node("a", "patient-knowledge-source"); a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer";
        const uk = /^(GB|GBR|UK)$|United Kingdom|Great Britain/i.test(source.jurisdiction || "") && !/\bUK\b/.test(source.publisherDisplay || "") ? " (UK)" : "";
        const language = String(source.sourceLanguage || "").split(/[-_]/)[0];
        a.textContent = `Read more: ${sources.length > 1 && source.title ? `${source.title} · ` : ""}${source.publisherDisplay || source.title || "Source"}${uk}${language && language !== "en" ? ` · ${{fi:"Finnish", sv:"Swedish"}[language] || source.sourceLanguage}` : ""} ↗`;
        a.setAttribute("aria-label", `${a.textContent.replace(" ↗", "")} (opens in a new tab)`); content.append(a);
      });
      if (compact && content.childNodes.length) { const more = node("details", "patient-knowledge-more"); more.append(node("summary", "", blocks.some((b) => b.type === "video") ? "Learn more or watch a video" : "Learn more"), content); article.append(more); }
      section.append(article);
    });
    return section;
  }
  function renderKnowledgePreview(entry, audience = "patient", catalog = null) {
    return knowledgeSection([entry], audience, false, catalog || explanations || {sources: []});
  }
  function fillKnowledge(slot) {
    let byAudience;
    try { byAudience = JSON.parse(slot.dataset.explanationAudiences || "{}"); } catch { byAudience = {}; }
    const patient = knowledgeEntries(byAudience.patient || (slot.dataset.explanationIds || "").split(" "), "patient");
    const patientComparable = knowledgeEntries((slot.dataset.patientComparableIds || "").split(" "), "patient");
    const compact = slot.dataset.compact === "true";
    slot.replaceChildren();
    if (patient.length && slot.dataset.supportOnly !== "true") slot.append(knowledgeSection(patient, "patient", compact));
    ["caregiver", "professional"].forEach((audience) => {
      // Shared patient explanations remain in the normal knowledge card.
      // Only distinct content needs a second audience-specific entrance.
      const entries = knowledgeEntries(byAudience[audience], audience).filter((entry) => {
        if (!patientComparable.some((shown) => shown.explanationId === entry.explanationId)) return true;
        return JSON.stringify(knowledgeBlocks(entry, audience)) !== JSON.stringify(knowledgeBlocks(entry, "patient"));
      });
      if (!entries.length) return;
      const key = `${slot.dataset.entityKey}-${audience}-${entries.map((entry) => `${entry.explanationId}:${entry.revisionId || entry.version || ""}`).join("-")}`;
      const label = audience === "caregiver" ? "For family and carers" : "For nurses and other care professionals";
      slot.append(rememberedDetails(key, label, knowledgeSection(entries, audience, false), "patient-more patient-audience-help"));
    });
  }
  async function refreshExplanations(expectedVersion) {
    if (explanationsLoading) {
      if (expectedVersion) queuedExplanationVersion = expectedVersion;
      return;
    }
    if (explanations && (!expectedVersion || explanations.snapshotId === expectedVersion || explanations.version === expectedVersion)) return;
    if ((!expectedVersion || explanations?.snapshotId === expectedVersion) && Date.now() - lastExplanationAttempt < 15000) return;
    explanationsLoading = true; lastExplanationAttempt = Date.now();
    try {
      const query = expectedVersion ? `?snapshot_id=${encodeURIComponent(expectedVersion)}` : "";
      const data = await api(`/api/patient-explanations${query}`);
      if (!Array.isArray(data.entries) || !Array.isArray(data.sources)) return;
      explanations = data;
      document.querySelectorAll(".patient-knowledge-slot").forEach(fillKnowledge);
    } catch { /* Existing records and original publisher links remain available. */ }
    finally {
      explanationsLoading = false;
      const queuedVersion = queuedExplanationVersion;
      queuedExplanationVersion = null;
      if (queuedVersion && explanations?.snapshotId !== queuedVersion) {
        window.setTimeout(() => refreshExplanations(queuedVersion), 0);
      }
    }
  }
  function responsibleFor(item, options = {}) {
    if (!item.responsibility_label) return null;
    const labelText = options.responsibilityLabel || (item.responsibility_label === "You" ? "For you to do" : item.responsibility_label);
    const label = node("p", "patient-responsibility", labelText);
    return label;
  }
  function appointmentCard(raw, heading = "Next arrangement", primary = false, options = {}) {
    const item = display(raw);
    const activity = findActivity(item.activity_id);
    const card = node("section", "patient-arrangement");
    if (heading) { const top = node("div", "patient-section-title"); top.append(icon("calendar"), node(primary ? "h2" : "h3", "", heading)); card.append(top); }
    card.append(node(primary ? "h3" : "h4", "patient-action-title", item.patient_title || "Care appointment"));
    const timing = timeLabel(item);
    if (timing) card.append(row("clock", item.contact.period_label || "When", timing));
    if (item.arrival_time || item.local_arrival_time) card.append(row("clock", "Please arrive", clock(item.arrival_time) || item.local_arrival_time || formatDate(item.arrival_time)));
    const who = item.contact.who_contacts_whom;
    if (who) card.append(row("phone", "How it happens", who));
    if (item.contact.modality_note) card.append(row("info", "To be confirmed", item.contact.modality_note));
    if (item.location && !/^telephone\s*$/i.test(item.location)) card.append(row("pin", "Where", item.location));
    else if (item.contact?.mode === "in_person") card.append(row("pin", "Where", "The care record does not include a location."));
    const operations = activity?.source_operations || {};
    if (Object.values(operations).includes("reschedule")) {
      card.append(node("p", "patient-change-note", "This replaces the earlier appointment. The earlier time is no longer active."));
    } else if (Object.values(operations).includes("correct")) {
      card.append(node("p", "patient-change-note", "This is the corrected appointment time. The earlier time was entered incorrectly and is no longer active."));
    }
    if (list(item.preparation).length) {
      const prep = node("div", "patient-preparation");
      prep.append(node("strong", "", "Before this step"), listText(item.preparation)); card.append(prep);
    }
    if (!options.suppressInlineContact && (item.patient_missed_call_text || (heading && item.contact?.mode === "phone"))) {
      const inlineContact = node("div", "patient-inline-contact");
      inlineContact.dataset.inlineContact = "true";
      inlineContact.dataset.activityId = activity?.id || item.activity_id || "";
      inlineContact.dataset.message = item.patient_missed_call_text || "";
      card.append(inlineContact);
    }
    if (!timing && item.patient_text) card.append(node("p", "patient-body", item.patient_text));
    if (activity) card.append(button("View appointment details", (b) => openActivity(activity, b)));
    const explanation = knowledgeSlot(item, true, null, !primary); if (explanation) card.append(explanation);
    return card;
  }
  function publishedMedicineSummary(activity) {
    const summary = state.view?.patient_summary || {};
    const parentIds = new Set(list(activity?.facts).map((fact) => fact.fact_id));
    Object.values(activity?.temporal_instructions || {}).forEach((bundle) => list(bundle.items).forEach((item) => {
      if (item.prescription_scope?.parent_order_fact_id) parentIds.add(item.prescription_scope.parent_order_fact_id);
    }));
    const cards = [...list(summary.today), ...list(summary.sections?.now), ...list(summary.sections?.ongoing)];
    const card = cards.find((item) => item.medicine_summary && (
      item.activity_id === activity?.id || list(item.activity_ids).includes(activity?.id)
      || item.medicine_summary.prescription_fact_id && parentIds.has(item.medicine_summary.prescription_fact_id)));
    return card?.medicine_summary || activity?.patient_display?.medicine_summary || null;
  }
  function medicineInstructions(item) {
    const medicine = item.medicine_summary;
    if (!medicine) return listText(item.instruction_lines);
    const section = node("div", "patient-medicine-instructions");
    const schedule = node("dl", "patient-medicine-schedule");
    const entry = (label, text) => { if (text) { const line = node("div"); line.append(node("dt", "", label), node("dd", "", text)); schedule.append(line); } };
    entry("Medicine", [medicine.named_medicine, medicine.strength].filter(Boolean).join(" · "));
    entry("Dose", medicine.dose);
    const timing = (period) => period ? [period.date_label, list(period.times).join(" · ")].filter(Boolean).join(" — ") || period.text : "";
    if (list(medicine.schedules).length) {
      medicine.schedules.filter((period) => ["current", "upcoming"].includes(period.state)).forEach((period) => {
        const label = period.state === "upcoming"
          ? ({first_day:"First doses", regular:"Following days"}[period.kind] || "Planned dose times")
          : period.kind === "first_day" ? "First day" : "When to take it";
        entry(label, period.text || timing(period));
      });
    } else {
      entry("First day", timing(medicine.first_day));
      entry("After the first day", timing(medicine.regular));
    }
    if (medicine.course) entry("Course", medicine.course.start_label && medicine.course.end_label ? `${medicine.course.start_label} – last doses ${medicine.course.end_label}` : medicine.course.text);
    if (schedule.childNodes.length) section.append(schedule);
    if (list(medicine.precautions).length) {
      section.append(node("strong", "patient-medicine-note-title", "When taking this medicine"), listText(medicine.precautions));
    }
    const earlier = list(medicine.schedules).filter((period) => period.state === "ended");
    if (earlier.length) {
      const record = node("div");
      record.append(node("p", "patient-section-intro", "These dose times are kept as a record. They are not doses to take now."), listText(earlier.map((period) => period.text || timing(period))));
      section.append(rememberedDetails(`medicine-earlier-${entityKey(item)}-${medicine.prescription_fact_id || ""}`, "Earlier dose times", record));
    }
    const unclear = list(medicine.schedules).filter((period) => !["current", "upcoming", "ended"].includes(period.state));
    if (unclear.length) {
      const record = node("div");
      record.append(node("p", "patient-section-intro", "The record does not confirm when these dose instructions apply."), listText(unclear.map((period) => period.text || timing(period))));
      section.append(rememberedDetails(`medicine-unclear-${entityKey(item)}-${medicine.prescription_fact_id || ""}`, "Dose instructions with unclear timing", record));
    }
    if (!section.childNodes.length) section.append(listText(item.instruction_lines));
    return section;
  }
  function actionList(items, title, className = "", limit = 3, options = {}) {
    if (!list(items).length) return null;
    const section = node("section", `patient-section ${className}`);
    if (options.heading !== false) section.append(node("h3", "", title));
    if (options.intro) section.append(node("p", "patient-section-intro", options.intro));
    const taskPrefix = `patient-task-${`${title}-${className}`.toLowerCase().replace(/[^a-z0-9]+/g,"-")}`;
    const hasMedicine = items.some((item) => item.medicine_summary);
    if (hasMedicine && items.length >= 3) {
      const quick = node("nav", "patient-instruction-nav"); quick.setAttribute("aria-label", "Find a care instruction");
      quick.append(node("span", "", "Find an instruction:"));
      items.slice(0, limit).forEach((raw, index) => {
        const item = display(raw), a = node("a", "", item.patient_title || item.title || "Care instruction");
        a.href = `#${taskPrefix}-${index}`; quick.append(a);
      }); section.append(quick);
    }
    let itemIndex = 0;
    const renderItem = (raw) => {
      const item = display(raw), activity = findActivity(item.activity_id);
      const article = node("article", "patient-task");
      article.id = `${taskPrefix}-${itemIndex++}`;
      article.append(node("h4", "", item.patient_title || item.title || "Care instruction"));
      const responsibility = responsibleFor(item, options); if (responsibility) article.append(responsibility);
      if (!options.suppressUncertainty && hasUncertainPatientInstructions(item)) {
        article.append(node("p", "patient-section-intro", "The record does not make clear when these instructions apply. Ask your care team if you are unsure."));
      }
      const text = item.patient_text || item.detail || item.text;
      if (item.medicine_summary) article.append(medicineInstructions(item));
      else if (list(item.instruction_lines).length) article.append(listText(item.instruction_lines));
      else if (text && text !== item.patient_title) article.append(node("p", "patient-body", text));
      if (item.needs_medication_confirmation) {
        const contact = node("div", "patient-inline-contact");
        contact.dataset.inlineContact = "true";
        contact.dataset.activityId = activity?.id || item.activity_id || "";
        contact.dataset.message = "Need to check which medicine or dose to use?";
        article.append(contact);
      }
      const timing = item.hide_activity_time ? "" : timeLabel(item);
      if (timing) article.append(node("p", "patient-task-time", timing));
      if (activity) article.append(button("Read full instructions", (b) => openAction(item, b)));
      const support = knowledgeSlot(item, true, null, true);
      if (support) article.append(support);
      return article;
    };
    items.slice(0, limit).forEach((item) => section.append(renderItem(item)));
    if (items.length > limit) {
      const rest = node("div"); items.slice(limit).forEach((x) => rest.append(renderItem(x)));
      section.append(rememberedDetails(`more-${title}`, title === "What to do now" ? "Other instructions for now" : title === "What you are waiting for" ? "Other things your care team is arranging" : `More ${title.toLowerCase()}`, rest));
    }
    return section;
  }
  function inlineQuestion(activityId, message = "") {
    if (!activityId || !findActivity(activityId)) return null;
    const slot = node("div", "patient-inline-contact");
    slot.dataset.inlineContact = "true"; slot.dataset.activityId = activityId; slot.dataset.message = message;
    return slot;
  }
  function currentInformationGaps(summary, field = "current_information_gaps", title = "Details to check for your current care") {
    const gaps = list(summary[field]);
    if (!gaps.length) return null;
    const section = node("section", "patient-section patient-current-gaps");
    section.append(node("h3", "", title));
    gaps.forEach((gap) => {
      const article = node("article", "patient-task");
      article.append(node("h4", "", gap.patient_title || "Care details need checking"));
      if (gap.patient_text) article.append(node("p", "patient-body", gap.patient_text));
      const contact = inlineQuestion(gap.contact_activity_id || gap.activity_id, "");
      if (contact) article.append(contact);
      const relatedIds = [...new Set([gap.activity_id, ...list(gap.related_current_activity_ids)].filter(Boolean))];
      relatedIds.forEach((id) => {
        const activity = findActivity(id);
        if (activity) article.append(button(relatedIds.length === 1 ? "View the related care details" : display(activity).patient_title || activity.title || "Related care details", (b) => openActivity(activity, b)));
      });
      section.append(article);
    });
    return section;
  }
  function recordedInformation(summary) {
    const groups = list(summary.information_groups);
    const endedInstructions = list(summary.ended_instructions);
    const covered = [...groups.flatMap((group) => list(group.items)), ...list(summary.current_information_gaps)];
    const coveredFacts = new Set(covered.flatMap((item) => list(item.fact_ids)));
    const coveredActivities = new Set(covered.flatMap((item) => [item.activity_id, ...list(item.activity_ids)]).filter(Boolean));
    const remaining = list(summary.sections?.information).filter((item) => {
      const ids = list(item.fact_ids);
      return ids.length ? !ids.every((id) => coveredFacts.has(id)) : !coveredActivities.has(item.activity_id);
    });
    if (!groups.length && !remaining.length && !endedInstructions.length) return null;
    const section = node("section", "patient-recorded-information");
    if (endedInstructions.length) {
      section.append(node("h3", "", "Instructions that have ended"),
        node("p", "patient-section-intro", "The care record says these instructions ended. They are kept here for your history, not as tasks to do now."));
      endedInstructions.forEach((item) => {
        const entry = node("div", "patient-original-record-group");
        entry.append(node("h4", "", item.patient_title || "Earlier care instruction"));
        if (item.applicability?.resolved_at) {
          entry.append(node("p", "patient-recorded-date", `Ended: ${formatDate(item.applicability.resolved_at)}`));
        }
        if (item.patient_text) entry.append(node("p", "patient-body", item.patient_text));
        const activity = findActivity(item.activity_id);
        if (activity) entry.append(button("View the original care record", (b) => openActivity(activity, b)));
        section.append(entry);
      });
    }
    if (groups.length) {
      section.append(node("h3", "", "Earlier care notes"), node("p", "patient-section-intro", "These notes are from earlier visits. The record does not say if they still apply. Your current plan is above. Ask your care team before acting on one."));
      groups.forEach((group) => {
        const contents = actionList(list(group.items), group.patient_title || "Recorded instructions", "", Infinity, {heading:false, suppressUncertainty:true});
        if (!contents) return;
        const contact = inlineQuestion(group.contact_activity_id, "");
        if (contact) contents.append(contact);
        const details = rememberedDetails(`information-${entityKey(group)}`, "", contents, "patient-more patient-information-topic");
        const heading = details.querySelector("summary");
        heading.append(node("strong", "", group.patient_title || "Recorded instructions"));
        if (group.recorded_at) heading.append(node("span", "patient-recorded-date", `${group.recorded_time_label || "Recorded"}: ${formatDate(group.recorded_at)}`));
        section.append(details);
      });
    }
    // Older published snapshots may not yet have grouped display fields.
    // Keep their complete cards reachable without guessing timing or identity.
    if (remaining.length) {
      const details = actionList(remaining, "Information from your care record", "", Infinity, {heading:false});
      section.append(rememberedDetails("other-recorded-information", "Other information from your care records", details));
    }
    return section;
  }
  function careTeamRecordsFor(activity, factIds = null) {
    if (!activity?.id) return [];
    const requested = factIds === null ? null : new Set(factIds);
    return list(state.view?.patient_summary?.care_team_records).filter((record) => record.activity_id === activity.id).flatMap((record) => {
      const included = new Set(list(record.fact_ids).filter((id) => requested === null || requested.has(id)));
      const facts = list(activity.facts).filter((fact) => included.has(fact.fact_id));
      if (!facts.length) return [];
      return [{...record, fact_ids:facts.map((fact) => fact.fact_id),
        source_keys:[...new Set(facts.map((fact) => fact.source_key).filter(Boolean))]}];
    });
  }
  function careTeamRole(record, activity, fact) {
    return activity?.record_roles?.[fact.fact_id]?.record_role || record.record_roles?.[fact.fact_id]?.record_role || record.record_role;
  }
  function careTeamState(activity, factIds = null) {
    const records = careTeamRecordsFor(activity, factIds);
    if (!records.length) return null;
    const ids = factIds === null ? list(activity.facts).map((fact) => fact.fact_id) : factIds;
    const covered = new Set(records.flatMap((record) => record.fact_ids));
    if (ids.some((id) => !covered.has(id))) return "Care record";
    const roles = new Set(records.flatMap((record) => list(activity.facts).filter((fact) => record.fact_ids.includes(fact.fact_id)).map((fact) => careTeamRole(record, activity, fact))));
    return roles.size === 1 && roles.has("implementation_receipt") ? "Implementation recorded"
      : roles.size === 1 && roles.has("care_team_plan") ? "Care-team plan recorded" : "Care record";
  }
  function combinedCareTeamRecord(activity, records) {
    const included = new Set(records.flatMap((record) => record.fact_ids));
    const facts = list(activity.facts).filter((fact) => included.has(fact.fact_id));
    const dates = [...new Set(records.map((record) => record.recorded_at).filter(Boolean))];
    return {...records[0], activity_id:activity.id, fact_ids:facts.map((fact) => fact.fact_id),
      source_keys:[...new Set(facts.map((fact) => fact.source_key).filter(Boolean))],
      recorded_at:dates.length === 1 ? dates[0] : null};
  }
  function careTeamEventContext(event, byId) {
    const included = new Set(list(event.fact_ids));
    const activities = list(event.activity_ids).map((id) => byId.get(id)).filter(Boolean);
    const selected = activities.flatMap((activity) => list(activity.facts).filter((fact) => !included.size || included.has(fact.fact_id))
      .map((fact) => ({activity, fact})));
    const records = activities.flatMap((activity) => careTeamRecordsFor(activity, selected.filter((row) => row.activity.id === activity.id).map((row) => row.fact.fact_id)));
    const only = selected.length > 0 && selected.every(({activity, fact}) => records.some((record) => record.activity_id === activity.id && record.fact_ids.includes(fact.fact_id)));
    const states = new Set(records.map((record) => careTeamState(byId.get(record.activity_id), record.fact_ids)));
    return {records, only, state:only ? states.size === 1 ? [...states][0] : "Care record" : null};
  }
  function careTeamRecordedDates(record, activity) {
    if (record.recorded_at) return [record.recorded_at];
    const included = new Set(list(record.fact_ids));
    return [...new Set(list(activity?.facts).filter((fact) => included.has(fact.fact_id)).map((fact) => fact.authored_at).filter(Boolean))];
  }
  function renderCareTeamRecords(summary) {
    const contents = node("div", "patient-team-records");
    contents.append(node("p", "patient-section-intro", "Records of care your team planned or carried out. Open a record to read what the team recorded."));
    list(summary.care_team_records).forEach((record) => {
      const activity = findActivity(record.activity_id);
      const exact = careTeamRecordsFor(activity, record.fact_ids).find((item) => item.fact_ids.some((id) => list(record.fact_ids).includes(id)));
      if (!exact) return;
      const entry = node("article", "patient-team-record-entry");
      entry.append(button(record.patient_title || record.title || "Care-team record", (b) => openCareTeamRecord(exact, b)));
      entry.append(node("span", "patient-status", careTeamState(activity, exact.fact_ids) || "Care record"));
      const dates = careTeamRecordedDates(exact, activity);
      if (dates.length) entry.append(node("p", "patient-recorded-date", `Recorded: ${dates.map((date) => formatDate(date)).join(" · ")}`));
      contents.append(entry);
    });
    return contents.children.length > 1 ? rememberedDetails("care-team-records", "Care records from your team", contents) : null;
  }
  function openCareTeamRecord(record, trigger, options = {}) {
    const activity = findActivity(record.activity_id);
    const included = new Set(list(record.fact_ids));
    const facts = list(activity?.facts).filter((fact) => included.has(fact.fact_id));
    showDrawer(record.patient_title || record.title || "Care-team record", "Care records from your team", trigger);
    const body = elements["drawer-body"];
    if (options.back) body.append(button("Back to care details", options.back, "patient-link patient-back"));
    body.append(node("span", "patient-status", careTeamState(activity, record.fact_ids) || "Care record"));
    body.append(node("p", "patient-detail-note", "The care-team sections below record what your team planned or carried out."));
    const dates = careTeamRecordedDates(record, activity);
    if (dates.length) body.append(row("calendar", "Recorded", dates.map((date) => formatDate(date)).join(" · ")));
    // Other facts are an explicit part of the caller's selection, never
    // borrowed from an unrelated activity or inferred from a shared title.
    const otherFacts = list(options.otherFacts).filter((fact) => !included.has(fact.fact_id));
    if (otherFacts.length) {
      const other = drawerSection("Other information in this care record");
      appendRecordedFacts(other, {...activity, facts:otherFacts}, otherFacts); body.append(other);
    }
    const byRole = new Map();
    facts.forEach((fact) => {
      const role = careTeamRole(record, activity, fact);
      if (!byRole.has(role)) byRole.set(role, []); byRole.get(role).push(fact);
    });
    byRole.forEach((rows, role) => {
      const section = drawerSection(role === "implementation_receipt" ? "Recorded implementation" : role === "care_team_plan" ? "Recorded care-team plan" : "What your care team recorded");
      rows.forEach((fact) => section.append(node("p", "patient-body", activity?.patient_display?.fact_copy?.[fact.fact_id] || fact.patient_text || fact.text)));
      body.append(section);
    });
    if (!facts.length) body.append(node("p", "patient-body", "This care record is not available here right now. Your other published care information remains available."));
    const sourceKeys = [...new Set([...list(record.source_keys), ...otherFacts.map((fact) => fact.source_key)].filter(Boolean))];
    body.append(sourceDisclosure(sourceKeys, () => openCareTeamRecord(record, null, options)));
    if (activity && contactServiceFor(activity)) body.append(button("Ask your care team about this record", () => showContact(activity)));
  }
  function appendCareTeamRecordLinks(body, records, back) {
    if (!records.length) return;
    const section = drawerSection("Care-team records");
    records.forEach((record) => {
      const activity = findActivity(record.activity_id);
      const entry = node("div", "patient-team-record-entry");
      entry.append(node("span", "patient-status", careTeamState(activity, record.fact_ids) || "Care record"));
      entry.append(button(record.patient_title || record.title || "View care-team record", (b) => openCareTeamRecord(record, b, {back})));
      section.append(entry);
    });
    body.append(section);
  }
  function resultCard(result, prominent = false) {
    const card = node("section", `patient-result${prominent ? " patient-result-prominent" : ""}`);
    const head = node("div", "patient-section-title"); head.append(icon("report"), node("h3", "", result.patient_title || result.title || "Your test result"));
    card.append(head);
    if (result.source_label) card.append(node("p", "patient-result-source", result.source_label));
    if (result.report_time || result.clinical_time) card.append(node("p", "patient-completed-date", `${result.report_time_label || "Recorded"}: ${formatDate(result.report_time || result.clinical_time)}`));
    if (result.status === "reported") card.append(node("p", "patient-result-review", result.status_label || "Result recorded"));
    // Lead with the checked plain-language summary. The report's technical
    // lines remain available in the details drawer, where they cannot be
    // mistaken for a second result.
    if (result.patient_text) card.append(node("p", "patient-body", result.patient_text));
    const review = resultReviewText(result);
    if (review) card.append(node("p", "patient-result-review", review));
    const b = button("View result", (trigger) => openReport(result, trigger), prominent ? "patient-primary" : "patient-link"); b.append(icon("arrow", 18)); card.append(b);
    return card;
  }
  function resultReviewText(result) {
    return result.review_summary_text || "Whether this result was discussed with you is not recorded here.";
  }
  function reportForActivity(activityId, reportId = null) {
    const results = list(state.view?.patient_summary?.results);
    if (reportId) return results.find((result) => result.report_id === reportId) || null;
    const associations = state.view?.patient_summary?.activity_report_ids;
    if (associations && Object.hasOwn(associations, activityId)) {
      const ids = list(associations[activityId]);
      return ids.length === 1 ? results.find((result) => result.report_id === ids[0]) || null : null;
    }
    const matches = results.filter((result) => result.activity_id === activityId || list(result.activity_ids).includes(activityId));
    // An activity may carry more than one source report. Let its care details
    // retain that context instead of guessing which report the patient meant.
    return matches.length === 1 ? matches[0] : null;
  }
  function overviewResponsibility(home, summary) {
    const group = node("div", "patient-now-responsibilities");
    const action = home.action, waiting = home.waiting;
    // The server chooses the source-backed action/waiting state. The browser
    // must not turn a report into a promised call or an order into a booking.
    if (action?.kind === "recorded" && action.text) {
      const item = list(summary.today).find((entry) => entry.activity_id === action.activity_id || list(entry.activity_ids).includes(action.activity_id));
      const copy = action.text.length <= 250 ? action.text : item?.patient_title;
      if (copy && copy !== home.description) {
        const line = node("p", "patient-now-action");
        line.append(node("strong", "", "For you: "), node("span", "", copy)); group.append(line);
      }
    }
    if (waiting?.text && waiting.text !== home.description) {
      const line = node("p", "patient-now-action");
      line.append(node("strong", "", "Waiting: "), node("span", "", waiting.text)); group.append(line);
    }
    if (waiting?.responsibility_text && waiting.responsibility_text !== waiting.text) {
      group.append(node("p", "patient-waiting-owner", waiting.responsibility_text));
    }
    return group.childNodes.length ? group : null;
  }

  function nextContactSummary(arrangement) {
    const item = display(arrangement);
    if (item.contact?.mode !== "phone" || !timeLabel(item)) return null;
    const box = node("div", "patient-home-next-contact");
    // Say "call" explicitly so a tired patient does not have to infer the
    // contact method from the sentence below.
    box.append(node("strong", "", "Next call"));
    const who = item.contact.who_contacts_whom || "Your care team will call you.";
    box.append(node("p", "", `${who} ${timeLabel(item)}.`));
    if (item.patient_missed_call_text) box.append(node("p", "patient-home-next-contact-help", item.patient_missed_call_text));
    // Keep the recovery route beside the call window on short screens. The
    // existing contact loader fills this slot with the real, source-backed
    // callback route; it stays empty when no route was shared.
    const callback = node("div", "patient-home-next-contact-action");
    callback.dataset.inlineContact = "true";
    callback.dataset.activityId = item.activity_id || "";
    // The call-window sentence above already explains when to ask for help;
    // add only the actionable button here, so the same instruction is not
    // repeated on a small screen.
    callback.dataset.message = "";
    box.append(callback);
    return box;
  }

  function renderHome(summary, tracks) {
    const home = summary.overview || summary.home || {};
    const label = node("div", "patient-now-label"); label.append(node("span", "", "Your care now"));
    const focus = tracks.find((t) => t.id === (home.track_id || summary.current_stage?.track_id));
    if (focus || home.stage_label) {
      const stage = home.stage_label || ({preparation:"Preparing for your procedure", procedure_complete:"After your procedure", home_care:"Care at home"}[home.kind] || stageLabel(focus));
      const short = (value) => String(value || "").replace(/^Your\s+/i, "").toLowerCase();
      if (short(stage) !== short(home.headline)) label.append(node("span", "patient-stage-tag", stage));
    }
    if (home.kind === "arranged" && summary.next_arrangement) {
      const arranged = appointmentCard(summary.next_arrangement, "Your next step", true);
      arranged.classList.add("patient-next-step"); arranged.id = "patient-next-arrangement";
      arranged.prepend(label);
      // A booked call does not mean a pending test result has arrived. Keep
      // the source-backed waiting state visible beside the next arrangement.
      if (home.waiting?.text) {
        const waiting = node("p", "patient-now-description patient-arrangement-waiting", home.waiting.text);
        label.after(waiting);
      }
      return arranged;
    }
    const panel = node("section", "patient-now");
    panel.append(label, node("h2", "", home.headline || (focus ? `Your care: ${stageLabel(focus).toLowerCase()}` : "Your care pathway")));
    if (home.kind === "corrected") {
      // A change notice is only useful when the patient can immediately read
      // what the corrected report now says. This is the published report text.
      const correctedResult = list(summary.assessment_alerts).find((alert) => alert.current_result)?.current_result;
      if (correctedResult) panel.append(node("p", "patient-now-result", correctedResult));
      panel.append(node("p", "patient-now-description", "A doctor needs to review this corrected report. No new care decision is recorded yet."));
    }
    let shownResultText = "";
    if (home.kind === "result") {
      const result = reportForActivity(home.activity_id, home.report_id);
      if (result) {
        if (result.patient_text) { shownResultText = result.patient_text; panel.append(node("p", "patient-now-result", result.patient_text)); }
        panel.append(button("View test result", (b) => openReport(result, b), "patient-link patient-home-result-link"));
        const review = resultReviewText(result);
        if (review) panel.append(node("p", "patient-result-review", review));
      }
    }
    // Keep the patient's recorded action ahead of secondary waiting and
    // contact information. The server still chooses what that action is.
    const nextContact = nextContactSummary(summary.next_arrangement);
    if (home.description && home.description !== shownResultText) panel.append(node("p", "patient-now-description", home.description));
    const responsibility = home.kind === "corrected" ? null : overviewResponsibility(home, summary);
    if (responsibility) panel.append(responsibility);
    // A corrected report still leaves the patient waiting for the next
    // clinician decision. Keep the recorded call beside that explanation so
    // a short phone screen does not hide who will move the care forward.
    const contactSummaryKinds = ["assessment", "care", "waiting", "corrected"];
    if (nextContact && (contactSummaryKinds.includes(home.kind) || home.kind === "result")) panel.append(nextContact);
    if (home.kind === "corrected") {
      const report = home.report_id ? reportForActivity(home.activity_id, home.report_id)
        : list(summary.results).find((r) => r.corrected);
      if (report) panel.append(button("View corrected test result", (b) => openReport(report, b), "patient-link patient-home-result-link"));
    }
    // The detailed arrangement card is rendered beside the action list below.
    // Keeping a second compact link here made discharge pages show the same
    // nurse visit twice, forcing a patient to decide whether they were two
    // appointments. The exceptional `arranged` state returns earlier with its
    // appointment as the whole current-care panel.
    const otherCare = tracks.filter((t) => t.id !== "general" && t.id !== focus?.id && list(t.activities).length);
    if (otherCare.length) {
      const links = node("div", "patient-other-care");
      links.append(node("span", "", "Also part of your care:"));
      otherCare.forEach((track) => links.append(button(track.title || human(track.id), () => {
        const tab = [...document.querySelectorAll(".patient-care-tabs [role=tab]")].find((el) => el.dataset.track === track.id);
        tab?.click(); document.getElementById("patient-journey")?.scrollIntoView(); tab?.focus({preventScroll:true});
      })));
      panel.append(links);
    }
    const alerts = list(summary.assessment_alerts);
    alerts.forEach((alert) => {
      const box = node("aside", "patient-correction"); box.append(icon("info"));
      const text = node("div"); if (alert.title !== home.headline) text.append(node("strong", "", alert.title)); text.append(node("p", "", alert.message)); box.append(text); panel.append(box);
    });
    return panel;
  }
  function renderUpdates(summary) {
    const updates = list(summary.updates);
    if (!updates.length) return null;
    const section = node("section", "patient-updates");
    section.append(node("h3", "", "What changed"));
    const important = (item) => ["rescheduled", "cancelled", "corrected", "updated"].includes(item.kind);
    const ordered = [...updates.filter(important), ...updates.filter((item) => !important(item))];
    const changeLine = (item, index) => {
      const line = node("div", "patient-update-line"); line.append(icon("info", 20));
      const copy = node("div");
      if (item.patient_title || item.title) copy.append(node("strong", "", item.patient_title || item.title));
      if (item.patient_text || item.message || item.text || item.description) copy.append(node("p", "", item.patient_text || item.message || item.text || item.description));
      if (item.previous_start && item.scheduled_start && (item.previous_start !== item.scheduled_start || item.previous_end !== item.scheduled_end)) {
        const times = node("div", "patient-changed-times");
        times.append(node("span", "patient-old-time", `Previous: ${timeLabel({scheduled_start:item.previous_start,scheduled_end:item.previous_end})}`), node("strong", "", `Now: ${timeLabel(item)}`)); copy.append(times);
      }
      if (item.arrival_time && item.previous_arrival_time && item.arrival_time !== item.previous_arrival_time) {
        copy.append(node("p", "patient-new-arrival", `Please arrive: ${formatDate(item.arrival_time)} (previously ${formatDate(item.previous_arrival_time)}).`));
      }
      if (item.previous_text && item.current_text && item.previous_text !== item.current_text) {
        const comparison = node("div", "patient-change-comparison");
        comparison.append(node("p", "", `Earlier record: ${item.previous_text}`), node("p", "", `Current record: ${item.current_text}`));
        copy.append(rememberedDetails(`change-comparison-${entityKey(item)}-${item.previous_start || item.previous_source_key || ""}`, "Read the earlier and current information", comparison));
      }
      const activity = findActivity(item.activity_id);
      const report = item.kind === "corrected" ? reportForActivity(item.activity_id, item.report_id) : null;
      if (report) copy.append(button("View this report", (b) => openReport(report, b)));
      else if (activity) copy.append(button("View this care step", (b) => openActivity(activity, b)));
      line.append(copy); return line;
    };
    // Keep the latest explanation beside current care without burying today's
    // action beneath a batch of record updates. No change is silently dropped.
    const visibleCount = Math.max(1, ordered.filter(important).length);
    ordered.slice(0, visibleCount).forEach((item, index) => section.append(changeLine(item, index)));
    if (ordered.length > visibleCount) {
      const more = node("div");
      ordered.slice(visibleCount).forEach((item, index) => more.append(changeLine(item, index + visibleCount)));
      const count = ordered.length - visibleCount;
      section.append(rememberedDetails("more-published-changes", `See ${count} more ${count === 1 ? "update" : "updates"}`, more, "patient-more patient-updates-more"));
    }
    return section;
  }
  function renderCompleted(summary) {
    const items = list(summary.recent_completed);
    if (!items.length) return null;
    const section = node("section", "patient-section patient-completed"); section.append(node("h3", "", "Recently completed"));
    const ul = node("ul");
    items.slice(0, 3).forEach((raw) => {
      const item = display(raw), activity = findActivity(item.activity_id);
      const li = node("li"); li.append(icon("check", 20));
      const copy = node("div");
      if (list(item.result_lines).length) copy.append(button(item.patient_title || item.title, (b) => openReport(item, b)));
      else if (activity) copy.append(button(item.patient_title || item.title, (b) => openActivity(activity, b)));
      else copy.append(node("span", "", item.patient_title || item.title));
      if (item.clinical_time) copy.append(node("span", "patient-completed-date", formatDate(item.clinical_time)));
      li.append(copy); ul.append(li);
    }); section.append(ul); return section;
  }
  function activityRow(activity) {
    const item = display(activity);
    const facts = list(activity.facts);
    const negative = facts.length > 0 && facts.every((fact) => fact.is_negated);
    const label = negative && facts.length === 1 ? facts[0].text : item.patient_title || activity.title;
    const teamStatus = careTeamState(activity);
    const status = teamStatus || activity.patient_display?.status_label || (activity.status === "confirmed" && (negative || activity.activity_type !== "diagnosis") ? "Recorded by your care team" : statusLabel(activity.status));
    const li = node("li", "patient-event");
    const report = reportForActivity(activity.id);
    const b = button("", (trigger) => report && !teamStatus ? openReport(report, trigger) : openActivity(activity, trigger), "patient-event-button");
    const top = node("span", "patient-event-heading");
    top.append(node("strong", "", label), node("span", `patient-status${teamStatus ? "" : ` ${statusClass(activity.status)}`}`, status));
    b.append(top);
    const actual = ["completed", "performed", "final"].includes(activity.status);
    const recordDates = careTeamRecordsFor(activity).flatMap((record) => careTeamRecordedDates(record, activity));
    const time = teamStatus ? [...new Set(recordDates)].map((date) => `Recorded: ${formatDate(date)}`).join(" · ")
      : actual ? formatDate(activity.performed_start || activity.clinical_time) : timeLabel(item) || formatDate(activity.clinical_time);
    if (time) b.append(node("span", "patient-event-time", time));
    b.append(icon("chevron", 18)); li.append(b); return li;
  }
  function renderJourney(tracks) {
    const section = node("section", "patient-journey"); section.id = "patient-journey";
    section.append(node("h2", "", "Your care pathway"), node("p", "patient-section-intro", "What happened, what your care team found, and what is planned next."));
    const useful = tracks.filter((t) => t.id !== "general");
    const ordered = [...useful, ...tracks.filter((t) => t.id === "general")];
    if (!ordered.some((t) => t.id === state.activeTrack)) state.activeTrack = state.view?.patient_summary?.home?.track_id || state.view?.patient_summary?.current_stage?.track_id || ordered[0]?.id;
    if (!ordered.some((t) => t.id === state.activeTrack)) state.activeTrack = ordered[0]?.id;
    const tabs = node("div", "patient-care-tabs"); tabs.setAttribute("role", "tablist"); tabs.setAttribute("aria-label", "Your care pathways");
    const panel = node("div", "patient-journey-panel"); panel.setAttribute("role", "tabpanel"); panel.id = "patient-journey-panel";
    function selectTrack(track) {
      state.activeTrack = track.id; panel.replaceChildren();
      [...tabs.children].forEach((tab) => { const active = tab.dataset.track === track.id; tab.setAttribute("aria-selected", String(active)); tab.tabIndex = active ? 0 : -1; if (active) panel.setAttribute("aria-labelledby", tab.id); });
      if (track.id === "general") panel.append(node("p", "patient-section-intro", "Background information recorded by your care team."));
      const byId = new Map(list(track.activities).map((a) => [a.id, a]));
      const events = Array.isArray(track.journey) ? track.journey : list(track.steps).map((step) => ({
        ...step, title:step.patient_title || step.title,
        highlights:list(step.activity_ids).flatMap((id) => list(byId.get(id)?.facts).map((fact) => ({text:fact.text, activity_id:id, fact_ids:[fact.fact_id]}))).slice(0, 2),
      }));
      const timeline = node("ol", "patient-story-list");
      const shownExplanations = new Set();
      events.forEach((event) => timeline.append(journeyCard(event, byId, shownExplanations)));
      if (events.length) panel.append(timeline);
      else { const ul = node("ol", "patient-event-list"); list(track.activities).forEach((a) => ul.append(activityRow(a))); panel.append(ul); }
    }
    ordered.forEach((track, index) => {
      const label = track.id === "general" ? "Your background" : track.title || human(track.id);
      const tab = button(label, () => selectTrack(track), "patient-care-tab"); tab.id = `patient-care-tab-${index}`; tab.dataset.track = track.id;
      tab.setAttribute("role", "tab"); tab.setAttribute("aria-controls", panel.id);
      tab.addEventListener("keydown", (event) => {
        let target = event.key === "ArrowRight" ? (index + 1) % ordered.length : event.key === "ArrowLeft" ? (index - 1 + ordered.length) % ordered.length : event.key === "Home" ? 0 : event.key === "End" ? ordered.length - 1 : null;
        if (target !== null) { event.preventDefault(); tabs.children[target].click(); tabs.children[target].focus(); }
      }); tabs.append(tab);
    });
    selectTrack(ordered.find((t) => t.id === state.activeTrack));
    section.append(tabs, panel); return section;
  }
  function journeyCard(event, byId, shownExplanations) {
    const li = node("li", `patient-story-event${event.kind ? ` patient-story-${event.kind}` : ""}`);
    const card = node("article", "patient-story-card");
    const top = node("div", "patient-story-top");
    const when = journeyTiming(event);
    if (when) top.append(node("span", "patient-story-date", when));
    const assessmentNote = journeyAssessmentNote(event, byId);
    const teamContext = careTeamEventContext(event, byId);
    if (teamContext.state || event.status_label) top.append(node("span", "patient-status", teamContext.state || (assessmentNote ? "Earlier assessment" : event.status_label)));
    card.append(top, node("h3", "", event.title || event.patient_title || "Your care"));
    if (assessmentNote) card.append(node("p", "patient-detail-note", assessmentNote));
    if (event.status_note) card.append(node("p", "patient-detail-note", event.status_note));
    const highlights = list(event.highlights).filter((item) => item.text).filter((item) => {
      // The relationship note already explains the old suspicion without
      // presenting that assessment as the current result or diagnosis.
      return !(event.status_note && /later (?:assessment confirmed it|test)/i.test(event.status_note) && item.kind === "diagnosis");
    });
    const body = node("div", "patient-story-highlights");
    highlights.slice(0, 3).forEach((item) => {
      const row = node("div", "patient-story-highlight");
      const factIds = list(item.fact_ids);
      const activity = byId.get(item.activity_id);
      const records = careTeamRecordsFor(activity, factIds);
      const teamIds = new Set(records.flatMap((record) => record.fact_ids));
      if (factIds.length && factIds.every((id) => teamIds.has(id))) {
        const record = combinedCareTeamRecord(activity, records);
        if (item.title && item.title !== event.title) row.append(node("p", "", item.title));
        row.append(node("span", "patient-story-item-status", careTeamState(activity, factIds) || "Care record"));
        row.append(button("View care-team record", (b) => openCareTeamRecord(record, b)));
        body.append(row); return;
      }
      const checkedCopy = factIds.length === 1 ? byId.get(item.activity_id)?.patient_display?.fact_copy?.[factIds[0]] : null;
      row.append(node("p", "", checkedCopy || item.text));
      const itemStatus = careTeamRecordsFor(activity).length ? "Recorded information" : item.status_label;
      const repeatedReportStatus = itemStatus === "Report available";
      if (itemStatus && !repeatedReportStatus && itemStatus !== event.status_label && !["Recorded", "Recorded by your care team"].includes(itemStatus)) row.append(node("span", "patient-story-item-status", assessmentNote && /diagnosis/i.test(itemStatus) ? "Assessment recorded at the time" : itemStatus));
      body.append(row);
    });
    card.append(body);
    if (event.timing_note && event.kind !== "reported_history") card.append(node("p", "patient-story-timing-note", event.timing_note));
    if (["planned", "earlier_plan"].includes(event.kind)) {
      if (event.contact?.who_contacts_whom) card.append(node("p", "patient-story-arrangement", event.contact.who_contacts_whom));
      if (event.location && !/^telephone\s*$/i.test(event.location)) card.append(node("p", "patient-story-arrangement", event.location));
    }
    card.append(button("View details", (trigger) => openJourney(event, byId, trigger)));
    const explanation = knowledgeSlot(event, true, shownExplanations); if (explanation) card.append(explanation);
    li.append(card); return li;
  }
  function journeyTiming(event) {
    if (event.scheduled_start) return timeLabel(event);
    const start = event.clinical_time || event.clinical_date;
    const end = event.latest_clinical_time;
    const day = (value) => String(value || "").split("T")[0];
    if (start && end && day(start) !== day(end)) return `${dateDay(start)} – ${dateDay(end)}`;
    return formatDate(start);
  }
  function journeyAssessmentNote(event, byId) {
    const pendingCorrection = list(state.view?.patient_summary?.assessment_alerts).some((alert) => alert.kind === "corrected_report_pending_clinician_assessment" && byId.has(alert.activity_id));
    if (!pendingCorrection) return "";
    const diagnoses = new Set(list(state.view?.summary?.current_diagnoses).map((item) => item.activity_id));
    return list(event.activity_ids).some((id) => diagnoses.has(id)) ? "This assessment was recorded before the test report was corrected. A doctor's review of the corrected report is not yet recorded." : "";
  }
  function appendRecordedFacts(section, activity, facts) {
    const wording = (fact) => activity.patient_display?.fact_copy?.[fact.fact_id] || fact.text;
    const temporalFacts = facts.filter((fact) => activity.temporal_instructions?.[fact.fact_id]?.resolved);
    if (temporalFacts.length) {
      const earlier = node("div"), uncertain = node("div"), upcoming = node("div"), conditional = node("div");
      temporalFacts.forEach((fact) => {
        const temporal = activity.temporal_instructions[fact.fact_id];
        const current = list(temporal.current_lines);
        if (current.length) section.append(listText(current));
        list(temporal.context_items).forEach((item) => {
          const target = item.state === "ended" ? earlier : item.state === "upcoming" ? upcoming : item.state === "conditional" ? conditional : uncertain;
          const record = node("div", "patient-temporal-record");
          if (item.source_recorded_at) record.append(node("p", "patient-completed-date", `Recorded: ${formatDate(item.source_recorded_at)}`));
          // Use the source-anchored date here too. The exact original wording
          // is retained in the item's evidence and the original care record.
          record.append(node("p", "patient-body", item.display_text || item.exact_quote));
          target.append(record);
        });
      });
      if (earlier.childNodes.length) section.append(rememberedDetails(`temporal-${entityKey(activity)}-earlier`, "Earlier time-specific instructions — kept as a record", earlier));
      if (upcoming.childNodes.length) section.append(rememberedDetails(`temporal-${entityKey(activity)}-upcoming`, "Instructions for a later time", upcoming));
      if (conditional.childNodes.length) section.append(rememberedDetails(`temporal-${entityKey(activity)}-conditional`, "Instructions for specific situations", conditional));
      if (uncertain.childNodes.length) {
        uncertain.prepend(node("p", "patient-record-context", "The record does not confirm when these instructions apply. Ask your care team if you are unsure."));
        section.append(rememberedDetails(`temporal-${entityKey(activity)}-unclear`, "Instructions with unclear timing", uncertain));
      }
      facts = facts.filter((fact) => !temporalFacts.includes(fact));
    }
    const earlierScoped = facts.filter((fact) => activity.instruction_applicability?.[fact.fact_id]?.state === "ended"
      && (fact.instruction_scope || ["instruction", "order", "work_plan"].includes(fact.fact_type))
      && !["completed", "performed", "final"].includes(fact.status));
    if (earlierScoped.length) {
      section.append(node("p", "patient-record-context", "Earlier care instructions — kept as a record of that stage, not a current task."), listText(earlierScoped.map(wording)));
      facts = facts.filter((fact) => !earlierScoped.includes(fact));
    }
    const uncertainScoped = facts.filter((fact) => fact.instruction_scope
      && activity.instruction_applicability?.[fact.fact_id]?.state === "unknown"
      && ["instruction", "order", "work_plan"].includes(fact.fact_type)
      && !["completed", "performed", "final"].includes(fact.status));
    if (uncertainScoped.length) {
      const earlierActivity = ["completed", "performed", "final", "stopped", "cancelled", "refuted"].includes(activity.status);
      const note = earlierActivity
        ? "This earlier instruction is kept as a record, not a new task. The record does not say whether it still applies. Ask your care team before treating it as current."
        : "The record does not say whether this instruction applies now. It is shown for information, not as a new task. Ask your care team before treating it as current.";
      section.append(node("p", "patient-record-context", note), listText(uncertainScoped.map(wording)));
      facts = facts.filter((fact) => !uncertainScoped.includes(fact));
    }
    const actual = ["completed", "performed", "final"].includes(activity.status);
    const earlier = actual ? facts.filter((fact) => ["planned", "requested"].includes(fact.status)) : [];
    const completionNotes = actual ? facts.filter((fact) => /Completion record:/i.test(fact.text || "")) : [];
    const historical = new Set([...earlier, ...completionNotes]);
    const current = facts.filter((fact) => !historical.has(fact));
    if (actual) current.sort((a, b) => Number(b.status === "performed") - Number(a.status === "performed"));
    if (current.length) section.append(listText(current.map(wording)));
    if (earlier.length) section.append(node("p", "patient-record-context", "Earlier plan — kept here as part of your care history"), listText(earlier.map(wording)));
    if (completionNotes.length) section.append(node("p", "patient-record-context", "The plan and its completion note"), listText(completionNotes.map(wording)));
  }
  function appendChangedBookingFacts(section, activity, facts) {
    const operations = activity.source_operations || {};
    const change = Object.values(operations).includes("reschedule") ? "reschedule" : Object.values(operations).includes("correct") ? "correct" : null;
    if (!change) return false;
    const current = facts.filter((fact) => fact.fact_type === "appointment" && operations[fact.source_key] === change);
    const previous = facts.filter((fact) => fact.fact_type === "appointment" && fact.source_key && operations[fact.source_key] !== change);
    if (!current.length || !previous.length) return false;
    const wording = (fact) => activity.patient_display?.fact_copy?.[fact.fact_id] || fact.text;
    section.append(node("p", "patient-record-context", "Current arrangement"), listText(current.map(wording)));
    section.append(node("p", "patient-record-context", change === "correct" ? "Earlier record · entered incorrectly" : "Earlier arrangement · no longer active"), listText(previous.map(wording)));
    const appointmentFacts = new Set([...current, ...previous]);
    const otherFacts = facts.filter((fact) => !appointmentFacts.has(fact));
    if (otherFacts.length) {
      const currentFacts = otherFacts.filter((fact) => operations[fact.source_key] === change);
      const previousFacts = otherFacts.filter((fact) => operations[fact.source_key] !== change);
      const wordingFor = (fact) => activity.patient_display?.fact_copy?.[fact.fact_id] || fact.text;
      if (currentFacts.length) {
        section.append(
          node("p", "patient-record-context", currentFacts.some((fact) => fact.fact_type === "instruction") ? "Current instructions" : "Current care record"),
          listText(currentFacts.map(wordingFor)),
        );
      }
      if (previousFacts.length) {
        section.append(
          node("p", "patient-record-context", previousFacts.some((fact) => fact.fact_type === "instruction")
            ? "Earlier care instructions — kept as a record of that stage, not a current task."
            : "Earlier care record"),
          listText(previousFacts.map(wordingFor)),
        );
      }
    }
    return true;
  }
  function appendRescheduledBookingFacts(section, activity, facts) {
    return appendChangedBookingFacts(section, activity, facts);
  }
  function openJourney(event, byId, trigger) {
    const teamContext = careTeamEventContext(event, byId);
    const teamActivityIds = [...new Set(teamContext.records.map((record) => record.activity_id))];
    if (teamContext.only && teamActivityIds.length === 1) {
      openCareTeamRecord(combinedCareTeamRecord(byId.get(teamActivityIds[0]), teamContext.records), trigger); return;
    }
    showDrawer(event.title || event.patient_title || "Your care", "Your care pathway", trigger);
    const body = elements["drawer-body"];
    const assessmentNote = journeyAssessmentNote(event, byId);
    if (teamContext.state || event.status_label) body.append(node("span", "patient-status", teamContext.state || (assessmentNote ? "Earlier assessment" : event.status_label)));
    if (assessmentNote) body.append(node("p", "patient-detail-note", assessmentNote));
    if (event.status_note) body.append(node("p", "patient-detail-note", event.status_note));
    const when = journeyTiming(event);
    if (when) body.append(row("calendar", event.kind === "reported_history" ? "Reported history" : "When", when));
    if (event.timing_note) body.append(node("p", "patient-body", event.timing_note));
    const included = new Set(list(event.fact_ids));
    const seen = new Set();
    const primary = list(event.primary_activity_ids);
    const activities = [...primary, ...list(event.activity_ids).filter((id) => !primary.includes(id))].map((id) => byId.get(id)).filter(Boolean);
    const teamIds = new Set(teamContext.records.flatMap((record) => record.fact_ids));
    if (activities.some((activity) => list(activity.facts).some((fact) => (!included.size || included.has(fact.fact_id)) && !teamIds.has(fact.fact_id) && ["instruction", "order", "work_plan"].includes(fact.fact_type)))) {
      body.append(node("p", "patient-detail-note", "These instructions were recorded at this point in your care. See Overview for your current tasks."));
    }
    activities.forEach((activity) => {
      const facts = list(activity.facts).filter((fact) => (!included.size || included.has(fact.fact_id)) && !teamIds.has(fact.fact_id) && fact.text && !seen.has(fact.text));
      facts.forEach((fact) => seen.add(fact.text));
      if (!facts.length) return;
      const eventState = event.activity_states?.[activity.id];
      const scoped = eventState ? {...activity, facts, status: eventState.status} : activity;
      const title = activities.length === 1 ? "What was recorded" : eventState?.patient_title || display(activity).patient_title || activity.title;
      const section = drawerSection(title);
      if (!appendRescheduledBookingFacts(section, scoped, facts)) appendRecordedFacts(section, scoped, facts);
      const status = careTeamRecordsFor(activity).length ? "Care record" : eventState ? eventState.status_label : activity.patient_display?.status_label;
      if (status && status !== event.status_label) section.prepend(node("span", "patient-status", assessmentNote && /diagnosis/i.test(status) ? "Assessment recorded at the time" : status));
      body.append(section);
    });
    appendCareTeamRecordLinks(body, teamContext.records, () => openJourney(event, byId));
    list(event.related_records).forEach((record) => {
      const activity = byId.get(record.activity_id);
      if (!activity) return;
      const included = new Set(list(record.fact_ids));
      const records = careTeamRecordsFor(activity, record.fact_ids);
      const staffIds = new Set(records.flatMap((item) => item.fact_ids));
      appendCareTeamRecordLinks(body, records, () => openJourney(event, byId));
      const facts = list(activity.facts).filter((fact) => included.has(fact.fact_id) && !staffIds.has(fact.fact_id) && fact.text);
      if (!facts.length) return;
      const section = drawerSection("Later update");
      if (record.patient_title) section.append(node("p", "patient-body", record.patient_title));
      if (record.clinical_time) section.append(row("calendar", "When", formatDate(record.clinical_time)));
      if (record.status_label) section.append(node("span", "patient-status", careTeamRecordsFor(activity).length ? "Care record" : record.status_label));
      appendRecordedFacts(section, {...activity, facts, status: record.status}, facts);
      section.append(sourceDisclosure(record.source_keys, () => openJourney(event, byId)));
      body.append(section);
    });
    const explanation = knowledgeSlot(event); if (explanation) body.append(explanation);
    const knowledge = activities.flatMap((a) => list(a.knowledge)).map((x) => ({...x, url:safeKnowledgeUrl(x.url || x.source?.url)})).filter((x) => x.url);
    if (knowledge.length) {
      const section = drawerSection("Understand this part of your care");
      const urls = new Set();
      knowledge.forEach((item) => { if (urls.has(item.url)) return; urls.add(item.url); const a = node("a", "knowledge-link"); a.href = item.url; a.target = "_blank"; a.rel = "noopener noreferrer"; const language = String(item.sourceLanguage || item.source_language || item.source?.sourceLanguage || "").split(/[-_]/)[0]; a.append(node("strong", "", item.displayTitle || item.title || "Read about this step"), node("span", "", `${{fi:"Finnish", sv:"Swedish", en:"English"}[language] || "External information"} · Opens in a new tab`)); section.append(a); });
      body.append(section);
    }
    const applicabilitySources = activities.flatMap((activity) => list(activity.facts)
      .filter((fact) => !included.size || included.has(fact.fact_id))
      .flatMap((fact) => list(activity.instruction_applicability?.[fact.fact_id]?.source_keys)));
    body.append(sourceDisclosure([...new Set([...list(event.source_keys), ...applicabilitySources])], () => openJourney(event, byId)));
    if (activities.length && contactData?.routes?.length) body.append(button("Ask about this part of your care", () => showContact(activities[0])));
  }
  function render() {
    if (contactPatient !== state.patientId) { contactData = null; contactVersion = null; }
    const content = elements["pathway-content"];
    const previousScroll = window.scrollY;
    const focused = document.activeElement;
    const focusLabel = content.contains(focused) ? focused?.textContent : null;
    const wrapper = node("div", "patient-page");
    const tracks = list(state.view?.tracks);
    const summary = state.view?.patient_summary || {};
    const knownPatientId = state.selectedCase?.patient_id || state.selectedCase?.patientId;
    const patientName = state.view?.patient_name || (knownPatientId === state.patientId ? state.selectedCase.name : "") || "Your care";
    elements["page-title"].textContent = patientName;
    elements["page-meta"].textContent = state.view?.as_of ? `Updated ${formatDate(state.view.as_of)}` : "Your care information";
    elements["record-version"].textContent = "All times are local to Finland.";
    elements["source-count"].textContent = String(state.sources.length);
    updateMeter();
    const nav = node("nav", "patient-page-nav"); nav.setAttribute("aria-label", "On this page");
    [["Overview", "patient-overview"], ["Care pathway", "patient-journey"], ["Contact", "patient-contact"]].forEach(([label, id]) => { const a = node("a", "", label); a.href = `#${id}`; nav.append(a); });
    wrapper.append(nav);
    if (!tracks.some((t) => list(t.activities).length)) {
      const pending = state.view?.review_pending || state.view?.status === "awaiting_review";
      const processing = state.view?.status === "updating";
      const title = pending ? "Your first care information is being checked"
        : processing ? "Your care information is being prepared"
        : "No care information has been shared here yet";
      const description = pending
        ? "Your care team needs to review your first care information before it appears here."
        : processing ? "Your care information is being prepared for your care team to review."
        : "Your appointments and care instructions have not been shared on this page.";
      const empty = emptyState(title, description);
      empty.id = "patient-overview";
      empty.append(node("p", "patient-body", "Follow any instructions already given by your care team. This page cannot yet tell you what to do next."));
      empty.append(node("p", "patient-body", "If you are unsure about an appointment or your care, contact the service caring for you using the contact details they gave you."));
      if (pending || processing) empty.append(node("p", "patient-detail-note", "This page will update when your care information is shared. A sharing time is not available here."));
      wrapper.append(empty);
    } else {
      const overview = node("div", "patient-overview"); overview.id = "patient-overview";
      if (state.view?.review_pending || state.view?.update_status === "under_review") overview.append(node("p", "patient-pending", "Your care team is checking new information. The confirmed arrangements below still apply."));
      overview.append(renderHome(summary, tracks));
      const gaps = currentInformationGaps(summary); if (gaps) overview.append(gaps);
      const main = node("div", "patient-priority-grid");
      const todayColumn = node("div", "patient-today-column");
      const results = list(summary.results);
      const currentResult = results.find((r) => r.review_status === "awaiting_discussion");
      if (currentResult && summary.home?.kind !== "result") todayColumn.append(resultCard(currentResult, true));
      const today = list(summary.today).length ? summary.today : list(summary.sections?.now);
      const correctionPending = summary.home?.kind === "corrected";
      const todayPanel = actionList(today, correctionPending ? "Recorded care instructions" : "What to do now", "patient-today", 3,
        correctionPending ? {intro: "These instructions were recorded before the report was corrected. No newer care decision is recorded yet.", responsibilityLabel: "Earlier recorded plan"} : {});
      if (todayPanel) todayColumn.append(todayPanel);
      const waiting = list(summary.sections?.waiting).filter((raw) => {
        const item = display(raw), home = summary.home || {};
        return !(home.kind === "waiting" && item.patient_title === home.headline && item.patient_text === home.description);
      });
      const waitPanel = actionList(waiting, "What you are waiting for", "patient-waiting", 2);
      if (waitPanel) todayColumn.append(waitPanel);
      const arrangements = Array.isArray(summary.arrangements) ? summary.arrangements : [
        summary.next_arrangement,
        ...(summary.primary_next_action?.bucket === "scheduled" ? [summary.primary_next_action] : []),
        ...list(summary.sections?.scheduled),
      ].filter(Boolean).filter((item, index, items) => !item.activity_id || items.findIndex((other) => other.activity_id === item.activity_id) === index);
      const bookedArrangements = arrangements.filter((item) => display(item).schedule_role !== "care_note_date");
      const careNoteDates = [...list(summary.care_note_dates), ...arrangements.filter((item) => display(item).schedule_role === "care_note_date")]
        .filter((item, index, items) => !item.activity_id || items.findIndex((other) => other.activity_id === item.activity_id) === index);
      const next = summary.next_arrangement && display(summary.next_arrangement).schedule_role !== "care_note_date"
        ? summary.next_arrangement : bookedArrangements[0];
      const nextIsInHome = summary.home?.kind === "arranged" && summary.next_arrangement;
      if (!todayColumn.childNodes.length && next) overview.classList.add("patient-overview-split");
      if (next && !nextIsInHome) {
        const nextItem = display(next);
        // The compact next-call summary is only rendered for these home states.
        // In correction, discharge, and other states the appointment card is
        // the only nearby place where the patient can ask for a callback, so
        // suppressing its inline action would leave the call without a usable
        // recovery route on a short screen.
        const hasVisibleContactSummary = ["result", "assessment", "care", "waiting", "corrected"].includes(summary.home?.kind)
          && nextItem.contact?.mode === "phone" && Boolean(timeLabel(nextItem));
        const appointment = appointmentCard(next, "Next arrangement", false, {suppressInlineContact: hasVisibleContactSummary});
        appointment.id = "patient-next-arrangement"; main.append(appointment);
      }
      // DOM, keyboard and phone reading order all reach the next arrangement
      // before the longer instruction list. Desktop columns use this order too.
      if (todayColumn.childNodes.length) main.append(todayColumn);
      if (nextIsInHome) overview.classList.remove("patient-overview-split");
      if (main.childNodes.length) overview.append(main);
      const unresolvedGaps = currentInformationGaps(summary, "unresolved_information_gaps", "Medicine instructions to check");
      if (unresolvedGaps) overview.append(unresolvedGaps);
      const updates = renderUpdates(summary); if (updates) overview.append(updates);
      const recent = renderCompleted(summary); if (recent) overview.append(recent);
      const teamRecords = renderCareTeamRecords(summary); if (teamRecords) overview.append(teamRecords);
      const later = bookedArrangements.filter((x) => x.activity_id !== next?.activity_id);
      if (later.length) {
        const section = node("section", "patient-later-arrangements"); section.append(node("h3", "", "Later arrangements"));
        later.slice(0, 2).forEach((item) => section.append(appointmentCard(item, "")));
        if (later.length > 2) { const rest = node("div"); later.slice(2).forEach((item) => rest.append(appointmentCard(item, ""))); section.append(rememberedDetails("later-arrangements", "Other planned appointments", rest)); }
        overview.append(section);
      }
      if (careNoteDates.length) {
        const notes = node("div");
        notes.append(node("p", "patient-section-intro", "These dates are mentioned in care notes. Open a note to read what was recorded."));
        careNoteDates.forEach((raw) => {
          const item = display(raw), entry = node("article", "patient-task");
          entry.append(node("h4", "", item.patient_title || item.title || "Follow-up note"));
          const when = timeLabel(item);
          if (when) entry.append(row("calendar", "Recorded follow-up date", when));
          entry.append(button("Read this care note", (b) => openCareNoteDate(raw, b)));
          notes.append(entry);
        });
        overview.append(rememberedDetails("care-note-dates", "Follow-up dates in care notes", notes));
      }
      const followUpNotes = list(summary.follow_up_information);
      if (followUpNotes.length) {
        const notes = actionList(followUpNotes, "Follow-up notes", "", 2);
        notes.prepend(node("p", "patient-body", "Booked appointments are listed above. These are additional notes from your care records."));
        overview.append(rememberedDetails("follow-up-notes", "Follow-up notes from your care records", notes));
      }
      const information = recordedInformation(summary); if (information) overview.append(information);
      const availableReports = results.filter((result, index) => !result.report_id || results.findIndex((other) => other.report_id === result.report_id && other.report_revision === result.report_revision) === index);
      if (availableReports.length) {
        const body = node("div"); availableReports.slice(0, 4).forEach((r) => body.append(resultCard(r)));
        if (availableReports.length > 4) {
          const earlier = node("div"); availableReports.slice(4).forEach((r) => earlier.append(resultCard(r)));
          body.append(rememberedDetails("earlier-reports", "View earlier reports", earlier));
        }
        overview.append(rememberedDetails("results", "Your results", body));
      }
      const ongoing = list(summary.sections?.ongoing).filter((x) => !today.some((a) => a.activity_id === x.activity_id));
      if (ongoing.length) {
        const groups = new Map();
        ongoing.forEach((item) => {
          const trackId = item.track_id || findActivity(item.activity_id)?.track_id || "general";
          if (!groups.has(trackId)) groups.set(trackId, []); groups.get(trackId).push(item);
        });
        groups.forEach((items, trackId) => {
          const track = tracks.find((t) => t.id === trackId);
          const title = trackId !== "general" && track?.title ? `Ongoing ${track.title.toLowerCase()}` : "Other ongoing care";
          const panel = actionList(items, title, "", 3, {heading:false});
          overview.append(rememberedDetails(`ongoing-${trackId}`, title, panel));
        });
      }
      const conditions = actionList(list(summary.sections?.conditional), "Instructions for specific situations", "", 3,
        {intro:"Each instruction applies only in the situation described below."});
      if (conditions) overview.append(rememberedDetails("conditions", "Instructions for specific situations", conditions));
      wrapper.append(overview, renderJourney(tracks));
    }
    wrapper.append(contactSection());
    content.replaceChildren(wrapper); content.setAttribute("aria-busy", "false");
    attachInlineCallbackActions();
    if (focusLabel) [...content.querySelectorAll("button, summary, a")].find((el) => el.textContent === focusLabel)?.focus({preventScroll:true});
    if (previousScroll) window.scrollTo({top:previousScroll, behavior:"instant"});
    updatePageNavigation();
    loadContacts(); refreshExplanations(state.view?.summary?.knowledge_snapshot_id);
  }
  function updatePageNavigation() {
    const hash = ["#patient-journey", "#patient-contact"].includes(window.location.hash) ? window.location.hash : "#patient-overview";
    document.querySelectorAll(".patient-page-nav a").forEach((a) => {
      if (a.getAttribute("href") === hash) a.setAttribute("aria-current", "location"); else a.removeAttribute("aria-current");
    });
  }
  function reportCareDetails(item, result, trigger) {
    showDrawer(item.patient_title || "Care instructions", "Related care", trigger);
    const body = elements["drawer-body"];
    const back = node("div", "patient-report-back");
    back.append(button("Back to test report", () => openReport(result), "patient-link")); body.append(back);
    if (item.kind === "conditional") body.append(node("span", "patient-status", "Only if needed"));
    if (result.care_context?.track_title) body.append(node("p", "patient-record-context", result.care_context.track_title));
    if (item.scheduled_start) body.append(row("calendar", item.contact?.period_label || "When", timeLabel(item)));
    if (item.contact?.who_contacts_whom) body.append(row("phone", "How it happens", item.contact.who_contacts_whom));
    if (item.location && !/^telephone\s*$/i.test(item.location)) body.append(row("pin", "Where", item.location));
    const lines = list(item.instruction_lines);
    if (lines.length) body.append(listText(lines));
    if (list(item.preparation).length) {
      const preparation = drawerSection("How to prepare"); preparation.append(listText(item.preparation)); body.append(preparation);
    }
    body.append(sourceDisclosure(item.source_keys, () => reportCareDetails(item, result)));
    const activity = findActivity(item.activity_id);
    const service = activity && contactServiceFor(activity);
    if (service) body.append(button(service.label || "Ask your care team about this step", () => showContact(activity)));
  }
  function reportCareList(items, result, title, trigger) {
    if (items.length === 1) { reportCareDetails(items[0], result, trigger); return; }
    showDrawer(title, "Related care", trigger);
    const body = elements["drawer-body"];
    const back = node("div", "patient-report-back");
    back.append(button("Back to test report", () => openReport(result), "patient-link")); body.append(back);
    items.forEach((item) => {
      const section = drawerSection(item.patient_title || "Care instructions");
      if (item.kind === "conditional") section.append(node("span", "patient-status", "Only if needed"));
      if (item.patient_text) section.append(node("p", "patient-body", item.patient_text));
      section.append(button("Read full instructions", (b) => reportCareDetails(item, result, b)));
      body.append(section);
    });
  }
  function appendReportCare(body, result) {
    const context = result.care_context;
    if (!context) return;
    const section = drawerSection("What happens now");
    if (context.track_title) section.append(node("p", "patient-report-care-scope", context.track_title));
    const actions = list(context.actions).filter((item) => list(item.fact_ids).length && findActivity(item.activity_id));
    const care = actions.filter((item) => item.kind === "care");
    const arrangements = actions.filter((item) => item.kind === "arrangement");
    const conditional = actions.filter((item) => item.kind === "conditional");
    if (context.kind === "complete" || context.kind === "unknown") section.append(node("p", "patient-body", context.text));
    if (care.length === 1) section.append(node("p", "patient-body", care[0].patient_text));
    if (care.length) {
      const title = context.track_title ? `${context.track_title} instructions` : "Care instructions";
      section.append(button(`View ${title}`, (b) => reportCareList(care, result, title, b)));
    }
    const next = arrangements[0];
    if (next) {
      section.append(node("p", "patient-body", next.patient_title));
      if (next.scheduled_start) section.append(row("calendar", next.contact?.period_label || "When", timeLabel(next)));
      if (next.contact?.who_contacts_whom) section.append(node("p", "patient-body", next.contact.who_contacts_whom));
      section.append(button(next.contact?.mode === "phone" ? "View call details" : "View appointment details", (b) => reportCareDetails(next, result, b)));
    }
    if (conditional.length) {
      const title = conditional.length === 1 && /^contact\s/i.test(conditional[0].patient_title)
        ? "When to ask for help"
        : "Advice for specific situations";
      section.append(button(title, (b) => reportCareList(conditional, result, title, b)));
    }
    body.append(section);
  }
  function reportOriginalRecords(result) {
    const contents = node("div", "patient-report-originals");
    const shown = new Set();
    const appendSources = (keys, label, recordedAt = null, title = null) => {
      const available = list(keys).filter((key) => key && !shown.has(key));
      if (!available.length) return;
      const group = node("section", "patient-original-record-group");
      group.append(node("h4", "", label));
      available.forEach((key) => {
        shown.add(key);
        const source = state.sources.find((entry) => entry.key === key);
        const meta = state.view?.source_documents?.[key] || {};
        const date = recordedAt || meta.clinical_time || source?.clinicalTime || source?.clinical_time;
        const recordTitle = title || (source ? sourceTitle(source) : "Original care record");
        const caption = [recordTitle, date ? formatDate(date) : ""].filter(Boolean).join(" · ");
        if (source) group.append(button(caption, () => openSource(key, () => openReport(result))));
        else group.append(node("p", "patient-body", `${caption}. The original record is not available here right now. The published result remains above.`));
      });
      contents.append(group);
    };
    const reportKeys = list(result.report_source_keys).length ? result.report_source_keys : list(result.source_keys);
    appendSources(reportKeys,
      result.source_kind === "formal_report" ? "Current report" : "Current result record", result.report_time || result.clinical_time,
      result.source_document_title || null);
    list(result.related_messages).forEach((message) => appendSources(message.source_keys,
      message.related_to_earlier_revision ? "Message or note about the earlier result" : message.source_kind === "patient_message" ? "Care-team message record" : "Care-note record", message.sent_at));
    const reportIdentities = new Set(reportKeys.map((key) => state.view?.source_documents?.[key]?.source_identity)
      .filter(Boolean).map((identity) => JSON.stringify(identity)));
    const historyKeys = list(state.view?.report_history).filter((entry) => reportIdentities.has(JSON.stringify(entry.identity))
      && !list(entry.source_keys).some((key) => reportKeys.includes(key))).flatMap((entry) => list(entry.source_keys));
    const earlierKeys = [...new Set([...historyKeys, ...list(result.result_changes).map((change) => change.previous_source_key)].filter(Boolean))];
    appendSources(earlierKeys, "Earlier report version — kept as a record");
    if (!contents.childNodes.length) contents.append(node("p", "patient-body", "The original record is not available here right now. Your published result remains above."));
    return rememberedDetails(`report-originals-${entityKey(result)}`, "Original report and record details", contents);
  }
  function openReport(result, trigger) {
    showDrawer(result.patient_title || result.title || "Your test result", result.source_kind === "formal_report" ? "Test report" : "Result in your care record", trigger);
    const body = elements["drawer-body"];
    const section = drawerSection("Your result");
    section.classList.add("patient-report-result");
    if (result.corrected) {
      section.append(node("p", "patient-change-note", result.correction_kind === "amendment"
        ? "This report's information was updated. The current result is shown below."
        : "This report was corrected. The current result is shown below."));
      const changes = list(result.result_changes);
      if (changes.length) {
        const comparison = node("div", "patient-report-comparison");
        changes.forEach((change) => {
          comparison.append(node("p", "patient-report-old", `Earlier result: ${change.previous_text}`));
          comparison.append(node("p", "patient-report-current", `Current result: ${change.current_text}`));
        });
        section.append(comparison);
      }
    }
    if (result.patient_text) section.append(node("p", "patient-body", result.patient_text));
    const detailLines = list(result.patient_detail_lines || result.result_lines).filter((line) => line && line !== result.patient_text);
    if (!section.childNodes.length) section.append(listText([result.patient_text]));
    body.append(section);
    if (result.status === "reported") body.append(node("p", "patient-detail-note", result.status_label || "Result recorded"));
    if (result.corrected && result.correction_does_not_change_plan) body.append(node("p", "patient-detail-note", "This report correction does not itself change your diagnosis, medicines, or appointments."));
    body.append(node("p", "patient-detail-note", resultReviewText(result)));
    appendReportCare(body, result);
    const details = drawerSection("Report details");
    if (result.source_label) details.append(node("p", "patient-body", result.source_label));
    if (result.report_time || result.clinical_time) details.append(node("p", "patient-body", `${result.report_time_label || "Recorded"}: ${formatDate(result.report_time || result.clinical_time)}`));
    if (result.corrected_at) details.append(node("p", "patient-body", `Corrected: ${formatDate(result.corrected_at)}`));
    if (detailLines.length) details.append(rememberedDetails(`report-findings-${entityKey(result)}`, "Full result details", listText(detailLines)));
    if (details.childNodes.length > 1) body.append(details);
    const messages = list(result.related_messages);
    if (messages.length) {
      const related = node("div", "patient-report-messages");
      messages.forEach((message) => {
        const isMessage = message.source_kind === "patient_message";
        const entry = node("div", "patient-report-message");
        entry.append(node("strong", "", message.related_to_earlier_revision ? "Message about the earlier result" : message.patient_title || (isMessage ? "Care-team message" : "Care note")));
        if (message.sent_at) entry.append(node("p", "patient-completed-date", `${isMessage ? "Sent" : "Recorded"}: ${formatDate(message.sent_at)}`));
        if (message.related_to_earlier_revision) entry.append(node("p", "patient-detail-note", "This refers to the result before it was corrected."));
        entry.append(button(isMessage ? "Read this message" : "Read this care note", (b) => openReportMessage(message, result, b)));
        related.append(entry);
      });
      body.append(rememberedDetails(`report-messages-${entityKey(result)}`, "Messages and notes about this result", related));
    }
    body.append(reportOriginalRecords(result));
    const explanation = knowledgeSlot(result); if (explanation) body.append(explanation);
  }
  function openReportMessage(message, result, trigger) {
    const isMessage = message.source_kind === "patient_message";
    showDrawer(message.patient_title || (isMessage ? "Care-team message" : "Care note"), isMessage ? "Message about your result" : "Care note about your result", trigger);
    const body = elements["drawer-body"];
    if (message.sent_at) body.append(row("clock", isMessage ? "Sent" : "Recorded", formatDate(message.sent_at)));
    if (message.related_to_earlier_revision) {
      body.append(node("p", "patient-change-note", "The result mentioned here is from before the report was corrected. The current result is in the test report."));
      body.append(button("View the current result", () => openReport(result)));
    }
    if (message.patient_text || message.text) body.append(node("p", "patient-body", message.patient_text || message.text));
    const activity = findActivity(message.activity_id);
    if (activity) body.append(button(isMessage ? "View the full message record" : "View the full care note", (b) => openActivity(activity, b)));
    body.append(sourceDisclosure(message.source_keys, () => openReportMessage(message, result)));
    body.append(button("Back to test result", () => openReport(result)));
  }
  function openCareNoteDate(raw, trigger) {
    const activity = findActivity(raw.activity_id || raw.id);
    const item = display(raw);
    showDrawer(item.patient_title || item.title || "Follow-up note", "Care note", trigger);
    const body = elements["drawer-body"];
    body.append(node("p", "patient-detail-note", "This follow-up date was mentioned in a care note."));
    const when = timeLabel(item);
    if (when) body.append(row("calendar", "Recorded follow-up date", when));
    const facts = list(activity?.facts);
    if (facts.length) {
      const recorded = drawerSection("What your care team recorded");
      appendRecordedFacts(recorded, activity, facts); body.append(recorded);
    } else if (item.patient_text || item.text) body.append(node("p", "patient-body", item.patient_text || item.text));
    body.append(sourceDisclosure(list(raw.source_keys).length ? raw.source_keys : list(activity?.source_keys), () => openCareNoteDate(raw)));
  }
  function openActivity(activity, trigger) {
    if (display(activity).schedule_role === "care_note_date") { openCareNoteDate(activity, trigger); return; }
    const teamRecords = careTeamRecordsFor(activity);
    if (teamRecords.length) {
      const record = combinedCareTeamRecord(activity, teamRecords);
      const staffIds = new Set(record.fact_ids);
      openCareTeamRecord(record, trigger, {otherFacts:list(activity.facts).filter((fact) => !staffIds.has(fact.fact_id))}); return;
    }
    const item = display(activity);
    showDrawer(item.patient_title || activity.title || "Care details", "Your care", trigger);
    const body = elements["drawer-body"];
    const scope = item.applicability || {};
    const earlierInstructions = scope.state === "ended";
    const unconfirmedScope = hasUncertainPatientInstructions(item);
    const negative = list(activity.facts).length && list(activity.facts).every((f) => f.is_negated);
    const label = activity.patient_display?.status_label || (activity.status === "confirmed" && (negative || activity.activity_type !== "diagnosis") ? "Recorded by your care team" : statusLabel(activity.status));
    body.append(node("span", `patient-status ${statusClass(activity.status)}`, earlierInstructions ? "Earlier care instructions" : label));
    if (earlierInstructions) body.append(node("p", "patient-detail-note", "These instructions were for an earlier part of your care. They are kept here as a record."));
    else if (unconfirmedScope) body.append(node("p", "patient-detail-note", "These instructions were recorded for a specific part of your care. This record does not confirm whether they apply now."));
    else if (scope.state === "conditional") body.append(node("p", "patient-detail-note", "These instructions apply only under the condition described below."));
    const medicine = publishedMedicineSummary(activity);
    const when = medicine ? "" : timeLabel(item);
    if (when) body.append(row("clock", item.contact.period_label || "When", when));
    else if (activity.performed_start || activity.clinical_time) body.append(row("calendar", "Date", formatDate(activity.performed_start || activity.clinical_time)));
    if (item.arrival_time || item.local_arrival_time) body.append(row("clock", "Please arrive", clock(item.arrival_time) || item.local_arrival_time || formatDate(item.arrival_time)));
    if (item.contact.who_contacts_whom) body.append(row("phone", "How it happens", item.contact.who_contacts_whom));
    if (item.contact.modality_note) body.append(row("info", "To be confirmed", item.contact.modality_note));
    if (item.location) body.append(row("pin", "Where", item.location));
    if (item.preparation.length && !earlierInstructions && !unconfirmedScope && !["completed", "performed", "final", "stopped", "cancelled", "refuted"].includes(activity.status)) { const s = drawerSection("How to prepare"); s.append(listText(item.preparation)); body.append(s); }
    const responsibility = responsibleFor(item); if (responsibility && !earlierInstructions && !unconfirmedScope && !["completed", "performed", "final", "stopped", "cancelled", "refuted"].includes(activity.status)) body.append(responsibility);
    if (medicine) {
      const prescribed = drawerSection("Your prescribed medicine");
      prescribed.append(medicineInstructions({...item, medicine_summary:medicine})); body.append(prescribed);
    }
    const wording = textValue(activity.patient_explanation || activity.patientExplanation);
    if (wording) { const s = drawerSection("About this step"); s.append(node("p", "patient-body", wording)); body.append(s); }
    const facts = list(activity.patient_display?.facts_text).length ? activity.patient_display.facts_text : list(activity.facts).map((f) => f.text);
    if (facts.length) {
      const s = drawerSection("What your care team recorded");
      const mixedHistory = ["completed", "performed", "final"].includes(activity.status) && list(activity.facts).some((fact) => ["planned", "requested"].includes(fact.status) || /Completion record:/i.test(fact.text || ""));
      const changedBooking = appendRescheduledBookingFacts(s, activity, list(activity.facts));
      if (!changedBooking) {
        const scopedInstructions = list(activity.facts).some((fact) => fact.instruction_scope && ["ended", "unknown"].includes(activity.instruction_applicability?.[fact.fact_id]?.state));
        if (mixedHistory || scopedInstructions || Object.keys(activity.temporal_instructions || {}).length) appendRecordedFacts(s, activity, list(activity.facts)); else s.append(listText(facts));
      }
      const bookingFacts = list(activity.facts).filter((fact) => fact.fact_type === "appointment" && !fact.is_historical && !fact.is_negated);
      const bookingDetailsAlreadyVisible = bookingFacts.length && when && !mixedHistory && !changedBooking;
      if (bookingDetailsAlreadyVisible) {
        const otherFacts = list(activity.facts).filter((fact) => !bookingFacts.includes(fact));
        const copy = (fact) => activity.patient_display?.fact_copy?.[fact.fact_id] || fact.text;
        if (otherFacts.length) {
          const instructions = drawerSection("What your care team recorded");
          appendRecordedFacts(instructions, activity, otherFacts); body.append(instructions);
        }
        const booking = drawerSection("Appointment record"); booking.append(listText(bookingFacts.map(copy)));
        body.append(rememberedDetails(`recorded-${entityKey(activity)}`, "Full appointment record", booking, "patient-more patient-record-details"));
      } else if (medicine) body.append(rememberedDetails(`prescription-record-${entityKey(activity)}`, "Recorded prescription and instructions", s));
      else body.append(s);
    }
    const explanation = knowledgeSlot(activity); if (explanation) body.append(explanation);
    const knowledge = list(activity.knowledge).map((x) => ({...x, url:x.url || x.source?.url})).filter((x) => safeKnowledgeUrl(x.url));
    if (knowledge.length) {
      const s = drawerSection("Understand this part of your care");
      knowledge.forEach((item) => {
        const a = node("a", "knowledge-link"); a.href = safeKnowledgeUrl(item.url); a.target = "_blank"; a.rel = "noopener noreferrer";
        const language = String(item.sourceLanguage || item.source_language || item.source?.sourceLanguage || "").split(/[-_]/)[0];
        a.append(node("strong", "", item.displayTitle || item.title || "Read about this step"), node("span", "", `${{fi:"Finnish", sv:"Swedish", en:"English"}[language] || "External information"} · Opens in a new tab`)); s.append(a);
      }); body.append(s);
    }
    body.append(sourceDisclosure([...new Set([...list(activity.source_keys), ...list(scope.source_keys)])], () => openActivity(activity)));
    if (contactServiceFor(activity)) body.append(button("Contact your care team about this step", () => showContact(activity)));
  }
  function openAction(raw, trigger) {
    const item = display(raw);
    const ids = list(item.activity_ids).length ? item.activity_ids : [item.activity_id];
    if (ids.length < 2 && !list(item.instruction_lines).length && !item.medicine_summary) { const activity = findActivity(item.activity_id); if (activity) openActivity(activity, trigger); return; }
    showDrawer(item.patient_title || item.title || "Your care instructions", "Your care", trigger);
    const body = elements["drawer-body"];
    if (item.responsibility) body.append(node("p", "patient-detail-note", item.responsibility));
    const instructions = drawerSection(item.medicine_summary ? "Your prescribed medicine" : "Your instructions");
    instructions.append(item.medicine_summary ? medicineInstructions(item) : listText(list(item.instruction_lines).length ? item.instruction_lines : item.texts)); body.append(instructions);
    if (item.medicine_summary && list(item.instruction_lines).length) body.append(rememberedDetails(`prescription-wording-${entityKey(item)}`, "Recorded prescription and instructions", listText(item.instruction_lines)));
    if (list(item.care_team_instruction_lines).length) body.append(rememberedDetails(`nurse-dressing-instructions-${entityKey(item)}`, "Instructions for your nurse", listText(item.care_team_instruction_lines)));
    const explanation = knowledgeSlot(item); if (explanation) body.append(explanation);
    const related = drawerSection("Related care details");
    ids.forEach((id) => { const a = findActivity(id); if (a) related.append(button(display(a).patient_title || a.title, (b) => openActivity(a, b))); });
    body.append(item.medicine_summary ? rememberedDetails(`prescription-related-${entityKey(item)}`, "Related prescription records", related) : related);
    body.append(sourceDisclosure(item.source_keys, () => openAction(item)));
    const activity = findActivity(item.activity_id); if (activity && contactServiceFor(activity)) body.append(button("Ask about these instructions", () => showContact(activity)));
  }
  function openSource(key, back) {
    const source = state.sources.find((x) => x.key === key);
    showDrawer(source ? sourceTitle(source) : "Care record", "Original care record");
    const body = elements["drawer-body"];
    if (back) body.append(button("Back to care details", back, "patient-link patient-back"));
    if (!source) { body.append(node("p", "patient-body", "This original record is not available right now. Your care details remain available.")); return; }
    const payload = source.sourcePayload || source.source_payload || {};
    const date = source.clinicalTime || source.clinical_time;
    if (date) body.append(row("calendar", "Date", formatDate(date)));
    const text = payload.content || payload.text || payload.body || payload.note;
    if (typeof text === "string") body.append(node("div", "patient-original-note", text));
    else if (Array.isArray(text)) text.forEach((part) => body.append(node("p", "patient-body", textValue(part))));
    else {
      const values = Object.entries(payload).filter(([name, value]) => typeof value === "string" && !/id$|hash|resource|schema|endpoint|url|key|version/i.test(name));
      body.append(detailGrid(values.map(([key, value]) => [human(key), value])));
    }
  }
  function contactSection() {
    const section = node("section", "patient-contact"); section.id = "patient-contact";
    section.append(icon("phone", 26), node("h2", "", "Questions about your care?"));
    const slot = node("div", "patient-contact-slot"); slot.id = "patient-contact-slot"; section.append(slot);
    fillContacts(slot); return section;
  }
  function fillContacts(slot) {
    slot.replaceChildren();
    if (!contactData) { slot.append(node("p", "patient-body", "Contact details will appear here when your care team shares them.")); return; }
    const services = list(contactData.routes);
    if (services.length) {
      slot.append(node("p", "patient-body", "For a non-urgent question, ask your care team to call you back."));
      services.forEach((s) => slot.append(button(s.label || "Request a nurse callback", () => showContact(null, s), "patient-contact-button")));
    } else slot.append(node("p", "patient-body", "No direct contact option has been shared in this care record yet."));
    const requests = list(contactData.requests);
    requests.slice(0, 3).forEach((request) => {
      const line = node("div", "patient-request-status");
      line.append(icon(request.status === "handled" ? "check" : "clock", 20), node("span", "", request.status === "handled" ? "Your care team marked your callback request as handled." : "Your callback request has been received. It is waiting for your care team.")); slot.append(line);
    });
    const urgent = list(contactData.urgent_contacts);
    if (urgent.length) {
      const box = node("div", "patient-urgent"); box.append(node("strong", "", "Need urgent help?"));
      urgent.forEach((c) => {
        const line = node("p", "", c.label || c.text || c.description || "");
        if (c.number) { const a = node("a", "", c.number); a.href = `tel:${String(c.number).replace(/[^+\d]/g, "")}`; line.append(document.createTextNode(" "), a); }
        box.append(line);
      }); slot.append(box);
    }
  }
  async function loadContacts(force = false) {
    if (!state.patientId || contactLoading || (!force && contactPatient === state.patientId && contactVersion === state.view?.version && contactData)) return;
    contactLoading = true;
    try {
      const currentId = state.patientId;
      const currentVersion = state.view?.version;
      const fresh = await api(`/api/patients/${encodeURIComponent(currentId)}/contacts`);
      if (currentId !== state.patientId || currentVersion !== state.view?.version) return;
      const changed = JSON.stringify(fresh) !== JSON.stringify(contactData) || contactPatient !== currentId;
      contactData = fresh; contactPatient = currentId; contactVersion = currentVersion;
      const slot = document.getElementById("patient-contact-slot"); if (slot && changed) fillContacts(slot);
      attachInlineCallbackActions();
    } catch { /* The care record remains useful if the contact service is unavailable. */ }
    finally { contactLoading = false; }
  }
  function contactServiceFor(activity) {
    return list(contactData?.routes).find((route) => !activity || (activity.track_id === "foot" ? route.route_id === "wound-nurse" : activity.track_id === "diabetes" ? route.route_id === "diabetes-nurse" : route.route_id === "health-centre-nurse"));
  }
  function attachInlineCallbackActions() {
    document.querySelectorAll("[data-inline-contact='true']").forEach((slot) => {
      if (slot.childElementCount) return;
      const activity = findActivity(slot.dataset.activityId);
      const service = contactServiceFor(activity);
      if (!service) return;
      const message = slot.dataset.message || "";
      if (message) slot.append(node("p", "patient-follow-up-action", message));
      slot.append(button(service.label || "Request a callback", () => showContact(activity, service), "patient-contact-button"));
    });
  }
  function showContact(activity, service = null) {
    service ||= contactServiceFor(activity);
    if (!service) return;
    showDrawer("Ask your care team to call", "Non-urgent contact");
    const body = elements["drawer-body"];
    body.append(node("p", "patient-body", "Tell your care team what you need help with. They can review your request and arrange a callback."));
    body.append(node("h3", "patient-contact-service", service.label || "Your care team"));
    if (service.hours) body.append(node("p", "patient-body", service.hours));
    if (activity) body.append(node("p", "patient-body", `About: ${display(activity).patient_title || activity.title}`));
    const urgent = list(contactData?.urgent_contacts);
    if (urgent.length) {
      const warning = node("div", "patient-urgent");
      urgent.forEach((c) => {
        if (!c.number) return;
        const p = node("p", "", `${c.label}: `); const a = node("a", "", c.number); a.href = `tel:${String(c.number).replace(/[^+\d]/g, "")}`; p.append(a); warning.append(p);
      }); body.append(warning);
    }
    const form = node("form", "patient-contact-form");
    const label = node("label", "", "What would you like help with?"); label.htmlFor = "callback-reason";
    const input = node("textarea"); input.id = "callback-reason"; input.name = "reason"; input.rows = 4; input.maxLength = 1000; input.required = true;
    const helper = node("p", "patient-form-hint", "For example, a question about an appointment or instructions. Please do not use this for urgent help."); input.setAttribute("aria-describedby", "callback-hint"); helper.id = "callback-hint";
    const submit = node("button", "patient-primary", "Send callback request"); submit.type = "submit";
    const feedback = node("p", "patient-form-feedback"); feedback.setAttribute("role", "status");
    form.append(label, helper, input, submit, feedback); body.append(form);
    form.addEventListener("submit", async (event) => {
      event.preventDefault(); if (!input.value.trim()) return; submit.disabled = true; feedback.textContent = "Sending your request…";
      try {
        await api(`/api/patients/${encodeURIComponent(state.patientId)}/contacts`, {method:"POST", body:JSON.stringify({route_id:service.route_id, message:input.value.trim(), activity_id:activity?.id || null})});
        await loadContacts(true); body.replaceChildren();
        body.append(icon("check", 36), node("h3", "", "Your request has been received"), node("p", "patient-body", "Your care team can now see your request. You can check its status under Contact on your care page."), button("Back to your care", () => elements["detail-dialog"].close(), "patient-primary"));
      } catch { feedback.textContent = "Your request could not be sent. Please try again."; submit.disabled = false; }
    });
  }
  async function clinicianContacts() {
    if (!state.patientId) return;
    const currentId = state.patientId;
    try {
      const data = await api(`/api/patients/${encodeURIComponent(currentId)}/contacts`);
      if (currentId !== state.patientId || document.body.dataset.presentation !== "clinician") return;
      const requests = list(data.requests);
      let panel = document.getElementById("clinician-callbacks");
      if (!requests.length) { panel?.remove(); return; }
      const signature = JSON.stringify([currentId, requests]);
      if (panel && signature === clinicianContactSignature) return;
      clinicianContactSignature = signature;
      if (!panel) { panel = node("section", "clinician-callbacks"); panel.id = "clinician-callbacks"; elements["pathway-content"].prepend(panel); }
      panel.replaceChildren(node("h2", "", "Patient callback requests"));
      requests.forEach((request) => {
        const article = node("article", "clinician-callback-item");
        article.append(node("strong", "", request.service_name || "Care team"), node("span", "clinician-callback-state", request.status === "handled" ? "Handled" : "Waiting for your team"));
        if (request.activity_id) article.append(node("p", "", `About: ${findActivity(request.activity_id)?.title || "Care pathway step"}`));
        if (request.message) article.append(node("p", "clinician-callback-message", request.message));
        article.append(node("p", "clinician-callback-time", `Received ${formatDate(request.created_at)}`));
        if (request.status !== "handled") article.append(button("Mark as handled", async (b) => {
          b.disabled = true;
          try { await api(`/api/patients/${encodeURIComponent(currentId)}/contacts/${encodeURIComponent(request.request_id)}/complete`, {method:"POST", body:"{}"}); await clinicianContacts(); }
          catch { b.disabled = false; notice("The callback status could not be saved. Please try again.", true); }
        }, "clinician-callback-button"));
        panel.append(article);
      });
    } catch { /* Contact status is independent of the clinical projection. */ }
  }
  window.addEventListener("hashchange", updatePageNavigation);
  return {render, openActivity, openSource, loadContacts, clinicianContacts, refreshExplanations, renderKnowledgePreview};
})();

window.PatientUI = PatientUI;
