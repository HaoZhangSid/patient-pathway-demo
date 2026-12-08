"use strict";

/* 患者可读时间按分钟显示；专业来源时间可保留秒级原始精度。 */
globalThis.PathwayFormat = (() => {
  function textValue(value, fallback = "") {
    if (value === null || value === undefined || value === "") return fallback;
    if (typeof value === "object") return textValue(value.text || value.title || value.label || value.name || value.stage, fallback);
    return String(value);
  }
  function patientTimeParts(value, compact = false, {includeSeconds = false} = {}) {
    if (!value) return {date:"", day:"", clock:""};
    const raw = textValue(value);
    const match = raw.match(/^(\d{4})(?:-(\d{2})(?:-(\d{2})(?:T(\d{2}):(\d{2})(?::(\d{2})(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?)?)?)?$/);
    const unknown = {date:"Date and time need checking", day:"", clock:""};
    if (!match) return unknown;
    const [, year, month, day, hour, minute, second, fraction, offset] = match;
    const calendar = `${year}-${month || "01"}-${day || "01"}`;
    // 先核对书面日期，避免浏览器把无效的二月日期自动滚到三月。
    const local = new Date(`${calendar}T${hour || "00"}:${minute || "00"}:${second || "00"}${fraction || ""}Z`);
    if (!Number(year) || Number.isNaN(local.getTime()) || local.toISOString().slice(0, 10) !== calendar
      || Number(hour || 0) > 23 || Number(minute || 0) > 59 || Number(second || 0) > 59) return unknown;
    // 未附时区的临床时间已经是芬兰墙钟；UTC仅用来承载其日期和钟点。
    const date = offset ? new Date(raw) : local;
    if (Number.isNaN(date.getTime())) return unknown;
    const timeZone = offset ? "Europe/Helsinki" : "UTC";
    const options = {year:"numeric", timeZone};
    if (month) options.month = compact ? "short" : "long";
    if (day) options.day = "numeric";
    if (hour) options.weekday = compact ? "short" : "long";
    const parts = Object.fromEntries(new Intl.DateTimeFormat("en-GB", options).formatToParts(date).map((part) => [part.type, part.value]));
    let label = [parts.weekday, parts.day, parts.month, (!compact || !day) ? parts.year : ""].filter(Boolean).join(" ");
    // 其他界面语言用该语言自己的日期写法（数字仍用 0–9，和病历内容一致）。
    const i18n = globalThis.PathwayI18n;
    if (i18n && !i18n.isDefault) {
      const localOptions = {...options};
      if (compact && day) delete localOptions.year;
      label = new Intl.DateTimeFormat(i18n.locale, localOptions).format(date);
    }
    let clock = "";
    if (hour) {
      const showSeconds = includeSeconds && (Number(second || 0) !== 0 || Number(fraction || 0) !== 0);
      // 按团队 Figma：小时不补零（9:20、8:15）。
      clock = new Intl.DateTimeFormat("en-GB", {hour:"numeric", minute:"2-digit",
        ...(showSeconds ? {second:"2-digit"} : {}), hourCycle:"h23", timeZone}).format(date);
      if (includeSeconds && Number(fraction || 0)) clock += fraction;
    }
    const localDay = new Intl.DateTimeFormat("en-CA", {year:"numeric", month:"2-digit", day:"2-digit", timeZone}).format(date);
    return {date:label, day:day ? localDay : "", clock};
  }
  // 英文写“… at 09:20”，其他语言统一用“ · ”连接日期和时间，避免逐语言处理介词。
  const joiner = (compact) => compact || (globalThis.PathwayI18n && !globalThis.PathwayI18n.isDefault) ? " · " : " at ";
  function formatDate(value, compact = false) {
    const parts = patientTimeParts(value, compact, {includeSeconds:true});
    return parts.clock ? `${parts.date}${joiner(compact)}${parts.clock}` : parts.date;
  }
  // 患者不需要来源记录的秒级精度；日期字段和原始时间值保持不变。
  function formatPatientDate(value, compact = false) {
    const parts = patientTimeParts(value, compact);
    return parts.clock ? `${parts.date}${joiner(compact)}${parts.clock}` : parts.date;
  }
  // 紧凑历史卡片按界面规范显示“11 Feb 2026 · 10:00”：不带星期、保留年份；详情页仍用完整形式。
  function formatCardDate(value) {
    const raw = textValue(value);
    const parts = patientTimeParts(raw, false);
    if (!parts.day) return parts.date;
    // 卡片短日期按芬兰写法“日.月.年”，后接时间（团队 Figma：“4.2.2026 8:15”）。
    const [year, month, day] = parts.day.split("-");
    const label = `${Number(day)}.${Number(month)}.${year}`;
    return parts.clock ? `${label} ${parts.clock}` : label;
  }
  function formatSystemTime(value, {includeYear = false, prefix = "Finland time ", suffix = "", style = "numeric"} = {}) {
    const raw = textValue(value).replace(" ", "T");
    if (!raw) return "Time not recorded";
    const unknown = style === "readable" ? "Date and time need checking" : "Time not recorded";
    if (style === "readable" && /^\d{4}(?:-\d{2}(?:-\d{2})?)?$/.test(raw)) {
      const parts = patientTimeParts(raw);
      if (!parts.date || parts.date === "Date and time need checking") return unknown;
      const missing = raw.length === 10 ? "time not recorded" : "exact date and time not recorded";
      return `${prefix}${parts.date} · ${missing}${suffix}`;
    }
    const match = raw.match(/^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)(Z|[+-]\d{2}:\d{2})?$/);
    if (!match) return unknown;
    // 此入口只接收系统时间：SQLite未附偏移的时间按UTC解释，临床时间不走这里。
    const instant = match[2] ? raw : `${raw}Z`;
    const parts = patientTimeParts(instant);
    if (!parts.clock) return unknown;
    if (style === "readable") {
      const clock = new Intl.DateTimeFormat("en-GB", {timeZone:"Europe/Helsinki",hour:"2-digit",
        minute:"2-digit",hourCycle:"h23"}).format(new Date(instant));
      return `${prefix}${parts.date}${joiner(false)}${clock}${suffix}`;
    }
    const shown = new Intl.DateTimeFormat("en-GB", {timeZone:"Europe/Helsinki",
      ...(includeYear ? {year:"numeric"} : {}), month:"2-digit", day:"2-digit",
      hour:"2-digit", minute:"2-digit", hourCycle:"h23"}).format(new Date(instant));
    return `${prefix}${shown}${suffix}`;
  }
  return Object.freeze({patientTimeParts, formatDate, formatPatientDate, formatCardDate, formatSystemTime});
})();
