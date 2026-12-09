"use strict";

/* 只比较已有字段，不重新判断医疗事项；审核页只显示患者能看到的变化。 */
window.ClinicianReview = (() => {
  const array = (value) => Array.isArray(value) ? value : [];
  const copy = (value) => value === null || value === undefined ? "" : typeof value === "object"
    ? Array.isArray(value) ? value.map(copy).join("\n") : value.text || value.label || value.name || JSON.stringify(value)
    : String(value);
  const canonical = (value) => copy(value).replace(/\s+/g, " ").trim();
  const keyFor = (patient, proposal, activity) => [patient, proposal, activity].map(encodeURIComponent).join(":");
  function fields(activity) {
    const values = new Map();
    if (!activity) return values;
    const display = activity.patient_display || {};
    const add = (key, label, value, date = false) => {
      if (value !== undefined && value !== null && canonical(value)) values.set(key, {label, value:copy(value), date});
    };
    add("title", "Title", display.patient_title || activity.title);
    add("type", "Type of care", activity.activity_type);
    add("status", "Status", activity.status);
    add("phase", "Care phase", activity.phase);
    add("clinical", "Recorded care time", activity.clinical_time, true);
    add("start", "Time", activity.planned_start || activity.scheduled_start, true);
    add("end", "Ends", activity.planned_end || activity.scheduled_end, true);
    add("arrival", "Arrival time", activity.arrival_time, true);
    add("performed", "Actual start", activity.performed_start, true);
    add("finished", "Actual end", activity.performed_end, true);
    add("location", "Place", display.location || activity.location);
    add("contact-mode", "How", display.contact?.mode);
    add("contact-direction", "Who contacts whom", display.contact?.who_contacts_whom);
    add("contact-period", "When", display.contact?.period_label);
    add("preparation", "Preparation", display.preparation);
    add("explanation", "Explanation", display.patient_text || activity.patient_explanation || activity.patientExplanation);
    const medicine = activity.medicine_summary || display.medicine_summary;
    if (medicine) {
      for (const [key,label] of Object.entries({named_medicine:"Medicine", strength:"Strength", dose:"Dose", first_day:"First day", regular:"Regular use", course:"Course", precautions:"Medicine precautions"})) add(`medicine:${key}`,label,medicine[key]);
    }
    const grouped = new Map();
    array(activity.facts).forEach((fact) => {
      array(fact.details).forEach((detail) => {
        if (!detail.name || !canonical(detail.value)) return;
        if (!grouped.has(detail.name)) grouped.set(detail.name, new Set());
        grouped.get(detail.name).add(copy(detail.value));
      });
    });
    grouped.forEach((entries,name) => add(`detail:${name}`, name.replace(/_/g," "), [...entries].sort().join("\n")));
    // 来源修订可能改变事实编号；比较完整值的集合，不能只找编号相同的事实。
    const facts = [...new Set(array(activity.facts).map((fact) => display.fact_copy?.[fact.fact_id] || fact.patient_text || fact.text).filter(Boolean))].sort();
    add("recorded", "Information shown", facts);
    add("source-facts", "Source facts", [...new Set(array(activity.facts).map((fact) => fact.text).filter(Boolean))].sort());
    add("fact-titles", "Patient information titles", [...new Set(array(activity.facts).map((fact) => fact.patient_title).filter(Boolean))].sort());
    const responsibilities = [...new Set(array(activity.facts).map((fact) => fact.responsibility_text || (fact.responsible_party && fact.responsible_party !== "unknown" ? fact.responsible_party : "")).filter(Boolean))].sort();
    add("responsibility", "Who is responsible", responsibilities);
    const definitions = new Map();
    const terms = (entry) => array(entry?.language_explanations).forEach((term) => { if (term.term_id || term.term) definitions.set(term.term_id || term.term,term); });
    terms(display); array(activity.facts).forEach((fact) => terms(display.fact_language?.[fact.fact_id]));
    definitions.forEach((term,key) => {
      add(`term:${key}`,`Word explanation: ${term.term || key}`,term.explanation);
      add(`term-source:${key}`,`Explanation source: ${term.term || key}`,[term.source_title || term.publisher,term.source_url].filter(Boolean).join(" · "));
    });
    return values;
  }
  // 这些是内部记录字段，患者页不显示；审核摘要里不列出来，免得干扰判断。
  const internal = (key) => ["type", "phase", "clinical", "source-facts"].includes(key) || key.startsWith("term-source:");
  function comparison(previous, proposed, {formatDate = copy, statusLabel = copy, kind = "updated", patientVisible = false} = {}) {
    const before = fields(previous), after = fields(proposed);
    return [...new Set([...before.keys(),...after.keys()])].filter((key) => !patientVisible || !internal(key)).flatMap((key) => {
      const old = before.get(key), next = after.get(key);
      if (canonical(old?.value) === canonical(next?.value)) return [];
      if (key === "source-facts" && canonical(old?.value) === canonical(before.get("recorded")?.value)
          && canonical(next?.value) === canonical(after.get("recorded")?.value)) return [];
      const readable = (value) => value.split(/(https?:\/\/[^\s]+)/g).map((part) => /^https?:\/\//.test(part) ? part
        : part.replace(/\b\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?\b/g,(time) => formatDate(time))).join("");
      const render = (field) => !field ? "Not recorded" : field.date ? formatDate(field.value)
        : key === "status" ? statusLabel(field.value) : readable(field.value);
      return [{label:next?.label || old.label,
        before: !previous && kind === "added" ? "Not previously in the patient pathway" : old ? render(old) : "(none)",
        proposed: !proposed && kind === "removed" ? "Not included in this proposed pathway" : next ? render(next) : "(removed)"}];
    });
  }
  function decisionNote(patient,proposal,value) {
    const key = `pathway-review-reason:${keyFor(patient,proposal,"")}`;
    try {
      if (value === undefined) return sessionStorage.getItem(key) || "";
      if (value) sessionStorage.setItem(key,value); else sessionStorage.removeItem(key);
    } catch { /* 理由仍保留在当前表单。 */ }
    return value || "";
  }
  return Object.freeze({comparison,decisionNote});
})();
