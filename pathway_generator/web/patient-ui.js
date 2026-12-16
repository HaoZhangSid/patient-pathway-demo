/* Patient presentation. Clinical claims come from the published projection;
   this module only arranges them and supplies ordinary interface language. */
"use strict";

const PatientUI = (() => {
  const {patientTimeParts, formatPatientDate:formatDate, formatCardDate, formatSystemTime} = window.PathwayFormat;
  // 界面文字统一经过语言表；病历内容不在表里，保持原文。
  const t = (text) => globalThis.PathwayI18n ? globalThis.PathwayI18n.t(text) : text;
  const node = (tag, className = "", content = null) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (content !== null && content !== undefined) element.textContent = t(String(content));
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
  let contactFailurePatient = null;
  let explanations = null;
  let explanationsLoading = false;
  let queuedExplanationVersion = null;
  let lastExplanationAttempt = 0;
  // 已确认不存在的知识版本（例如回看的旧版本在知识库重建后已删除），改用当前版本，不反复请求。
  const missingExplanationVersions = new Set();
  const expanded = new Set();
  const selectedCareTracks = new Map();
  let expandedReadNotificationsPatient = null;
  // 没有未读时已读列表默认展开；记住患者主动收起的选择。
  let collapsedReadNotificationsPatient = null;

  const patientPages = new Set(["home", "care", "history", "contact", "reports", "appointments", "profile", "updates", "update-detail", "detail", "my-profile", "assessment", "step", "assistant", "learn-instructions", "learn-general", "language"]);
  const patientDetailTypes = new Set(["activity", "action", "journey", "report", "report-message", "report-care", "report-care-list", "patient-event", "care-note", "notification-report", "notification-record", "care-team", "source"]);
  // 底部五个主栏目按团队 Figma；网址路径沿用原页面名，旧链接继续可用。
  // Updates 不占底部栏目，改为页头带未读数的入口。
  const patientNavigationItems = [["Home", "home", "home"], ["Pathway", "history", "conversion_path"], ["Learn", "care", "import_contacts"],
    ["Contact", "contact", "forum"], ["Profile", "my-profile", "person"]];
  // 底部导航图标与团队 Figma 相同：Google Material Symbols Outlined（fonts.google.com/icons，Apache License 2.0）。
  // 每项 [线框版, 实心版]；当前栏目显示实心版。键名即 Figma 图层名。
  const patientNavIcons = {
    home: ["M240-200h120v-240h240v240h120v-360L480-740 240-560v360Zm-80 80v-480l320-240 320 240v480H520v-240h-80v240H160Zm320-350Z", "M160-120v-480l320-240 320 240v480H560v-280H400v280H160Z"],
    conversion_path: ["M760-120q-39 0-70-22.5T647-200H440q-66 0-113-47t-47-113q0-66 47-113t113-47h80q33 0 56.5-23.5T600-600q0-33-23.5-56.5T520-680H313q-13 35-43.5 57.5T200-600q-50 0-85-35t-35-85q0-50 35-85t85-35q39 0 69.5 22.5T313-760h207q66 0 113 47t47 113q0 66-47 113t-113 47h-80q-33 0-56.5 23.5T360-360q0 33 23.5 56.5T440-280h207q13-35 43.5-57.5T760-360q50 0 85 35t35 85q0 50-35 85t-85 35ZM228.5-691.5Q240-703 240-720t-11.5-28.5Q217-760 200-760t-28.5 11.5Q160-737 160-720t11.5 28.5Q183-680 200-680t28.5-11.5Z", "M760-120q-39 0-70-22.5T647-200H440q-66 0-113-47t-47-113q0-66 47-113t113-47h80q33 0 56.5-23.5T600-600q0-33-23.5-56.5T520-680H313q-13 35-43.5 57.5T200-600q-50 0-85-35t-35-85q0-50 35-85t85-35q39 0 69.5 22.5T313-760h207q66 0 113 47t47 113q0 66-47 113t-113 47h-80q-33 0-56.5 23.5T360-360q0 33 23.5 56.5T440-280h207q13-35 43.5-57.5T760-360q50 0 85 35t35 85q0 50-35 85t-85 35ZM228.5-691.5Q240-703 240-720t-11.5-28.5Q217-760 200-760t-28.5 11.5Q160-737 160-720t11.5 28.5Q183-680 200-680t28.5-11.5Z"],
    import_contacts: ["M260-320q47 0 91.5 10.5T440-278v-394q-41-24-87-36t-93-12q-36 0-71.5 7T120-692v396q35-12 69.5-18t70.5-6Zm260 42q44-21 88.5-31.5T700-320q36 0 70.5 6t69.5 18v-396q-33-14-68.5-21t-71.5-7q-47 0-93 12t-87 36v394Zm-40 118q-48-38-104-59t-116-21q-42 0-82.5 11T100-198q-21 11-40.5-1T40-234v-482q0-11 5.5-21T62-752q46-24 96-36t102-12q58 0 113.5 15T480-740q51-30 106.5-45T700-800q52 0 102 12t96 36q11 5 16.5 15t5.5 21v482q0 23-19.5 35t-40.5 1q-37-20-77.5-31T700-240q-60 0-116 21t-104 59ZM280-494Z", "M520-278q44-21 88.5-31.5T700-320q36 0 70.5 6t69.5 18v-396q-33-14-68.5-21t-71.5-7q-47 0-93 12t-87 36v394Zm-40 118q-48-38-104-59t-116-21q-42 0-82.5 11T100-198q-21 11-40.5-1T40-234v-482q0-11 5.5-21T62-752q47-23 96.5-35.5T260-800q58 0 113.5 15T480-740q51-30 106.5-45T700-800q52 0 101.5 12.5T898-752q11 5 16.5 15t5.5 21v482q0 23-19.5 35t-40.5 1q-37-20-77.5-31T700-240q-60 0-116 21t-104 59Z"],
    forum: ["M880-80 720-240H320q-33 0-56.5-23.5T240-320v-40h440q33 0 56.5-23.5T760-440v-280h40q33 0 56.5 23.5T880-640v560ZM160-473l47-47h393v-280H160v327ZM80-280v-520q0-33 23.5-56.5T160-880h440q33 0 56.5 23.5T680-800v280q0 33-23.5 56.5T600-440H240L80-280Zm80-240v-280 280Z", "M280-240q-17 0-28.5-11.5T240-280v-80h520v-360h80q17 0 28.5 11.5T880-680v600L720-240H280ZM80-280v-560q0-17 11.5-28.5T120-880h520q17 0 28.5 11.5T680-840v360q0 17-11.5 28.5T640-440H240L80-280Z"],
    person: ["M367-527q-47-47-47-113t47-113q47-47 113-47t113 47q47 47 47 113t-47 113q-47 47-113 47t-113-47ZM160-160v-112q0-34 17.5-62.5T224-378q62-31 126-46.5T480-440q66 0 130 15.5T736-378q29 15 46.5 43.5T800-272v112H160Zm80-80h480v-32q0-11-5.5-20T700-306q-54-27-109-40.5T480-360q-56 0-111 13.5T260-306q-9 5-14.5 14t-5.5 20v32Zm296.5-343.5Q560-607 560-640t-23.5-56.5Q513-720 480-720t-56.5 23.5Q400-673 400-640t23.5 56.5Q447-560 480-560t56.5-23.5ZM480-640Zm0 400Z", "M367-527q-47-47-47-113t47-113q47-47 113-47t113 47q47 47 47 113t-47 113q-47 47-113 47t-113-47ZM160-160v-112q0-34 17.5-62.5T224-378q62-31 126-46.5T480-440q66 0 130 15.5T736-378q29 15 46.5 43.5T800-272v112H160Z"],
  };
  function patientNavIcon(name, variant) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    for (const [key, value] of Object.entries({width:24, height:24, viewBox:"0 -960 960 960", fill:"currentColor", "aria-hidden":"true", class:`patient-nav-icon patient-nav-icon-${variant}`})) svg.setAttribute(key, value);
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", patientNavIcons[name][variant === "filled" ? 1 : 0]);
    svg.append(path);
    return svg;
  }

  function ensurePatientNavigation(wrapper) {
    const navigation = document.getElementById("patient-navigation");
    const host = navigation || wrapper;
    if (!host.querySelector(".patient-page-nav")) {
      const nav = node("nav", "patient-page-nav"); nav.setAttribute("aria-label", "Your care pages");
      patientNavigationItems.forEach(([label, target, iconName]) => {
        const link = node("a", ""); link.dataset.patientPage = target;
        link.append(patientNavIcon(iconName, "outline"), patientNavIcon(iconName, "filled"), node("span", "patient-nav-label", label));
        nav.append(link);
      });
      host.append(nav);
    }
    const actions = document.querySelector(".page-header .header-actions");
    if (actions && !actions.querySelector(".patient-updates-link")) {
      const link = node("a", "icon-button patient-updates-link"); link.dataset.patientPage = "updates";
      link.title = "Updates";
      const badge = node("span", "patient-nav-badge has-unread"); badge.setAttribute("aria-hidden", "true");
      link.append(icon("bell", 20), badge);
      actions.prepend(link);
    }
  }
  function currentPatientPage() {
    let page = patientPages.has(state.patientPage) ? state.patientPage : "home";
    const legacy = {"#patient-overview":"home", "#patient-journey":"history", "#patient-records":"history", "#patient-contact":"contact"}[window.location.hash];
    if (page === "home" && legacy && legacy !== "home") {
      page = legacy;
      state.patientPage = page;
      if (state.patientId) {
        window.history.replaceState(null, "", patientPageHref(page));
      }
    }
    return page;
  }
  function patientPageHref(page) {
    if (!state.patientId) return "/patient";
    if (state.playbackReadOnly) {
      const query = new URLSearchParams({step: String(state.playbackStep || 0)});
      if (page !== "home") query.set("section", page);
      if (page === "step" && state.patientContentEventId) query.set("event_id", state.patientContentEventId);
      if (state.playbackKind) query.set("mode", state.playbackKind);
      if (state.playbackManifest?.playback_id) query.set("playback_id", state.playbackManifest.playback_id);
      const session = new URLSearchParams(window.location.search).get("review_session");
      if (session) query.set("review_session", session);
      return `/patient/${encodeURIComponent(state.patientId)}/playback?${query.toString()}`;
    }
    const preview = new URLSearchParams(window.location.search);
    if (preview.get("preview_proposal")) {
      const query = new URLSearchParams({preview_proposal:preview.get("preview_proposal")});
      if (preview.has("preview_edits")) query.set("preview_edits", preview.get("preview_edits"));
      if (["detail", "update-detail"].includes(page)) query.set("section", page);
      return `/patient/${encodeURIComponent(state.patientId)}${page === "home" ? "" : `/${page}`}?${query.toString()}`;
    }
    if (["detail", "update-detail"].includes(page)) return `/patient/${encodeURIComponent(state.patientId)}?section=${encodeURIComponent(page)}`;
    if (page === "home") return `/patient/${encodeURIComponent(state.patientId)}`;
    return `/patient/${encodeURIComponent(state.patientId)}/${page}`;
  }
  function patientPageFromUrl(value) {
    let url;
    try { url = value instanceof URL ? value : new URL(value, window.location.href); }
    catch { return null; }
    if (url.origin !== window.location.origin) return null;
    const parts = url.pathname.split("/").filter(Boolean);
    if (parts[0] !== "patient" || !parts[1]) return null;
    let patient;
    try { patient = decodeURIComponent(parts[1]); } catch { return null; }
    if (patient !== state.patientId) return null;
    const playback = parts[2] === "playback";
    if (playback !== Boolean(state.playbackReadOnly)) return null;
    const pathPage = playback ? parts[3] : parts[2];
    const queryPage = url.searchParams.get("section");
    const page = patientPages.has(pathPage) ? pathPage
      : patientPages.has(queryPage) ? queryPage : "home";
    const detailRoute = page === "detail" ? readPatientDetailRoute(url.searchParams.get("detail_route")) : null;
    const returnRoute = page === "detail" ? readPatientDetailRoute(url.searchParams.get("return_route")) : null;
    return {page, url,
      assessmentEventId:page === "assessment" ? url.searchParams.get("event_id") : null,
      patientContentEventId:page === "step" ? url.searchParams.get("event_id") : null,
      detailRoute, returnRoute,
      returnTo:patientPages.has(url.searchParams.get("return_to")) ? url.searchParams.get("return_to") : "home"};
  }
  function readPatientDetailRoute(value) {
    try {
      const route = JSON.parse(value || "null");
      return route && typeof route === "object" && patientDetailTypes.has(route.type) ? route : null;
    } catch { return null; }
  }
  function navigatePatientPage(page, scrollTop = 0, assessmentEventId = null, patientContentEventId = null, returnTo = "home", detailRoute = null, returnRoute = null) {
    if (page !== state.patientPage && elements["detail-dialog"].open) resetDetails();
    patientPageVisit += 1;
    if (!elements["detail-dialog"].open) {
      contactSessions.forEach((session) => {session.active = false;}); contactSessions.clear();
    }
    state.patientPage = page;
    state.patientAssessmentEventId = page === "assessment" ? assessmentEventId : null;
    state.patientContentEventId = page === "step" ? patientContentEventId : null;
    state.patientDetailReturnTo = patientPages.has(returnTo) ? returnTo : "home";
    state.patientDetailRoute = page === "detail" ? detailRoute : null;
    state.patientDetailReturnRoute = page === "detail" ? returnRoute : null;
    render();
    window.scrollTo({top:scrollTop, behavior:"instant"});
    if (!scrollTop) scrollToCurrentPathwayStep();
    if (state.playbackReadOnly && state.playbackManifest?.playback_id) {
      state.playbackContext = {key:JSON.stringify([state.patientId, state.playbackKind,
        state.playbackManifest.playback_id, state.playbackStep, page]), url:window.location.href};
    }
    const title = elements["page-title"];
    title.setAttribute("tabindex", "-1");
    title.focus({preventScroll:true});
    announce(pageTitle(page, state.view?.patient_name || "Your care"));
  }
  function navigatePatientLink(event, link) {
    if (state.role !== "patient" || !state.patientId || event.defaultPrevented
        || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey
        || link.hasAttribute("download") || (link.target && link.target !== "_self")) return;
    const target = patientPageFromUrl(link.href);
    if (!target) return;
    event.preventDefault();
    if (target.url.href === window.location.href) {
      if (elements["detail-dialog"].contains(link) && elements["detail-dialog"].open) elements["detail-dialog"].close();
      return;
    }
    const previous = window.history.state && typeof window.history.state === "object" ? window.history.state : {};
    const destination = target.url.pathname + target.url.search + target.url.hash;
    // 要去的正是来时那一页（页面“返回”，或消息里的“查看当前结果”）时真正后退：
    // 浏览器恢复滚动位置，返回链保持完整，历史不会来回循环。
    // 底部导航等普通跳转仍按新页面处理；只有页面“返回”或回到某份详情时才后退。
    const returning = link.classList.contains("patient-step-back") || target.page === "detail";
    if (returning && previous.patientFromKey && previous.patientFromKey === patientLocationKey(target)) {
      window.history.back();
      return;
    }
    rememberPatientDeparture(link);
    window.history.pushState({patientPage:target.page,patientScrollY:0,patientFromKey:currentPatientLocationKey()}, "", destination);
    navigatePatientPage(target.page, 0, target.assessmentEventId, target.patientContentEventId, target.returnTo, target.detailRoute, target.returnRoute);
  }
  // 同一页的身份只看页面和它显示的那份内容，不看返回参数。
  function patientLocationKey(target) {
    if (!target) return "";
    return JSON.stringify([target.page,
      target.detailRoute ? detailRouteKey({...cloneRoute(target.detailRoute), patientId:state.patientId}) : "",
      target.assessmentEventId || "", target.patientContentEventId || ""]);
  }
  function currentPatientLocationKey() {
    return patientLocationKey(patientPageFromUrl(window.location.href));
  }
  function rememberPatientDeparture(element) {
    // 在离开的这一页记下滚动位置和患者点的入口，退回来时恢复。
    const content = elements["pathway-content"];
    const focus = element && content?.contains(element) && element.matches(pageControls)
      ? {key:pageControlKey(element), scope:pageControlScope(element, content)} : null;
    const previous = window.history.state && typeof window.history.state === "object" ? window.history.state : {};
    window.history.replaceState({...previous, patientScrollY:window.scrollY, patientFocusControl:focus?.key ? focus : null}, "", window.location.href);
  }
  function restorePatientDepartureFocus(saved) {
    if (!saved?.key) return;
    const content = elements["pathway-content"];
    let matches = [...content.querySelectorAll(pageControls)].filter((entry) => pageControlKey(entry) === saved.key);
    if (matches.length > 1) matches = matches.filter((entry) => pageControlScope(entry, content) === saved.scope);
    if (matches.length !== 1) return;
    const target = matches[0];
    for (let parent = target.parentElement; parent; parent = parent.parentElement) {
      if (parent.tagName === "DETAILS" && !parent.querySelector(":scope > summary")?.contains(target)) parent.open = true;
    }
    target.focus({preventScroll:true});
  }
  function handlePatientPageClick(event) {
    const link = event.target?.closest?.("a[data-patient-page]");
    if (link) navigatePatientLink(event, link);
  }
  function handlePatientPagePopState(event) {
    // Read-only playback commits its page and step together after the requested
    // snapshot loads. app.js owns that history transition; changing the page
    // here first would expose a new section beside the previous step on failure.
    if (state.role !== "patient" || !state.patientId || state.playbackReadOnly) return;
    const target = patientPageFromUrl(window.location.href);
    if (!target) return;
    navigatePatientPage(target.page, Math.max(0, Number(event.state?.patientScrollY) || 0), target.assessmentEventId,
      target.patientContentEventId, target.returnTo, target.detailRoute, target.returnRoute);
    restorePatientDepartureFocus(event.state?.patientFocusControl);
  }
  function pageLink(label, page) {
    const link = node("a", "patient-link", label);
    link.dataset.patientPage = page;
    link.href = patientPageHref(page);
    link.append(icon("arrow", 18));
    return link;
  }
  // “Who is arranging this”只回答由谁安排。responsibility_text 是支撑责任判断的原文；
  // 责任在患者本人时，它通常就是给患者的指示句，已由到达时间和准备事项显示，不能当成“谁”。
  function arrangerText(item) {
    const text = String(item?.responsibility_text || "").trim().replace(/[\s,;:]+$/, "");
    if (!text || /^you$/i.test(String(item?.responsibility_label || "").trim())) return "";
    return text;
  }
  function pageTitle(page, patientName) {
    return t(page === "home" ? (patientName === "Your care" ? "Your care" : `Hello, ${patientName.trim().split(/\s+/)[0]}`)
      : ({care:"Learn", history:"Your current care pathway", contact:"Contact", reports:"Test reports", appointments:"Appointments", profile:"Health profile", updates:"Updates", "update-detail":"Updates", detail:"Care details", "my-profile":"Profile", assessment:"Doctor’s appointment", step:"Care details", assistant:"Ask about your care", language:"Language", "learn-instructions":"Your care instructions", "learn-general":page === "learn-general" ? learnGeneralTitle() : ""}[page] || "Your care"));
  }

  // Current details keep an address into the published view, never a second
  // clinical snapshot. Original documents are deliberately pinned history.
  let detailRoute = null;
  let renderingDetail = false;
  const detailFrames = [];
  const contactSessions = new Map();
  let contactSequence = 0;
  // 每次进入一个患者页面（含整页详情）就换一个编号。叠在整页详情上的联系表单
  // 只在同一次停留中保留草稿、发送中和已收到状态，离开该页即清空。
  let patientPageVisit = 0;
  // 整页详情在同一次停留中的正文记录：医护发布新内容使正文变化时，显示“已更新”提示，
  // 直到离开该页。联系入口加载等非医疗变化通过 suppressDetailUpdateNotice 排除。
  let detailPageReading = {visitKey:"", text:"", notice:false};
  let suppressDetailUpdateNotice = false;
  let detailPageRenderedView = "";
  function detailViewKey() {
    return JSON.stringify([state.patientId, state.view?.version, state.view?.publication_id,
      state.view?.summary?.presentation_version]);
  }
  let detailOrigin = null;
  let closedDetailOrigin = null;
  const originalDocuments = new Map();
  // 通知保存当时分享的报告；当前报告仍由实时报告入口负责。
  const notificationReports = new Map();
  const notificationDetails = new Map();
  const notificationDetailKey = (notificationId) => JSON.stringify([state.patientId, notificationId]);
  const sortedIds = (values) => [...new Set(list(values).filter(Boolean))].sort();
  const cloneRoute = (route) => route ? JSON.parse(JSON.stringify(route)) : null;
  function itemIdentity(item = {}) {
    const partIds = sortedIds(item.applicability?.temporal_item_ids);
    const factIds = sortedIds([item.fact_id, ...list(item.fact_ids)]);
    // 同一条来源说明从未来或当前进入历史时，只是适用状态改变。
    // 用精确的事实和条款编号定位；显示类型、分区和活动标签不是医疗身份。
    if (partIds.length && factIds.length) return ["temporal-instruction", factIds, partIds];
    if (item.medicine_summary?.prescription_fact_id) return ["prescription", item.medicine_summary.prescription_fact_id];
    if (item.preparation_binding) return ["preparation", item.preparation_binding];
    if (item.group_id || item.id) return ["item", item.group_id || item.id];
    return ["facts", item.track_id || "", sortedIds([item.activity_id, ...list(item.activity_ids)]),
      sortedIds([item.fact_id, ...list(item.fact_ids)]), item.item_type || item.display_kind || item.kind || "", item.preparation_kind || ""];
  }
  function sameIdentity(left, right) { return JSON.stringify(left) === JSON.stringify(right); }
  function stableContent(value) {
    if (Array.isArray(value)) return value.map(stableContent);
    if (value && typeof value === "object") return Object.fromEntries(Object.keys(value).sort().map((key) => [key, stableContent(value[key])]));
    return value;
  }
  function uniqueItem(items, identity) {
    const matches = items.filter((item) => sameIdentity(itemIdentity(item), identity));
    if (!matches.length) return null;
    // The same source-backed item may appear in several page sections. The
    // section name does not change its identity; today's copy may additionally
    // carry a resolved applicability. Never discard conflicting clinical text,
    // times, or two explicitly different applicability decisions.
    const content = (item) => {
      const {bucket, applicability, ...rest} = item;
      return JSON.stringify(stableContent(rest));
    };
    if (new Set(matches.map(content)).size !== 1) return null;
    const scoped = matches.filter((item) => item.applicability);
    if (new Set(scoped.map((item) => JSON.stringify(stableContent(item.applicability)))).size > 1) return null;
    return scoped[0] || matches[0];
  }
  function summaryItems() {
    const summary = state.view?.patient_summary || {};
    return [...list(summary.overview?.actions), ...list(summary.home?.actions), ...list(summary.today), ...Object.values(summary.sections || {}).flatMap(list),
      ...list(summary.arrangements), ...list(summary.follow_up_information), ...list(summary.ended_instructions), ...list(summary.upcoming_instructions),
      ...list(summary.care_note_dates), ...list(summary.information_groups).flatMap((group) => list(group.items)),
      summary.next_arrangement, summary.primary_next_action].filter(Boolean);
  }
  function reportRoute(result) { return {type:"report", reportId:result.report_id || reportForActivity(result.activity_id)?.report_id || null}; }
  function reportCareItems(result) {
    const general = list(result.care_context?.actions);
    // The dedicated arrangement can also occur in the care context for older
    // callers. Keep one current object, so every return route resolves it.
    const specific = list(result.report_follow_up?.arrangements);
    return [...general.filter((item) => !specific.some((other) => sameIdentity(itemIdentity(item), itemIdentity(other)))), ...specific];
  }
  function activityFromRoute(route) {
    const direct = route.activityId ? findActivity(route.activityId) : null;
    if (direct) return direct;
    const aliases = new Set(list(route.activityAliases).filter((alias) => !alias.startsWith("record|")));
    if (!aliases.size) return null;
    const matches = activeActivities().filter((activity) => list(activity.identity_aliases).some((alias) => aliases.has(alias)));
    return matches.length === 1 ? matches[0] : null;
  }
  function detailRouteKey(route) {
    if (!route) return "";
    // Lookup hints and display metadata must not change the item's identity.
    const addresses = {
      report:[route.reportId], "report-message":[route.reportId, route.messageId],
      "report-care":[route.reportId, route.identity],
      "report-care-list":[route.reportId, list(route.identities).map((item) => JSON.stringify(stableContent(item))).sort()],
      activity:[route.activityId], "care-note":[route.activityId], action:[route.identity],
      journey:[route.trackId, route.eventId], "care-team":[route.activityId, route.factIds, route.otherFactIds],
      "patient-event":[route.eventId, route.eventRevision],
      "notification-report":[route.notificationId],
      "notification-record":[route.notificationId],
      source:[route.documentKey], contact:[route.sessionId],
    };
    return JSON.stringify(stableContent([route.patientId || state.patientId, route.type, addresses[route.type] || []]));
  }
  function detailScroller() { return elements["drawer-body"]; }
  function updateDetailNavigation() {
    const back = document.getElementById("drawer-back");
    if (!back) return;
    back.hidden = detailFrames.length < 2;
    back.setAttribute("aria-label", "Back to the previous details");
  }
  function focusDetailTitle() {
    const title = elements["drawer-title"];
    title.setAttribute("tabindex", "-1"); title.focus({preventScroll:true});
  }
  function captureDetailReading(trigger = null) {
    const body = elements["drawer-body"], scroller = detailScroller();
    const active = body.contains(trigger) ? trigger : document.activeElement;
    const focusKey = body.contains(active) ? detailFocusKey(active) : null;
    const sections = [...body.querySelectorAll("details")];
    const title = (entry) => entry.querySelector(":scope > summary")?.textContent?.trim() || "";
    const anchor = [...body.querySelectorAll("h3,h4,p,summary")]
      .find((entry) => !entry.closest("#drawer-heading,.patient-detail-update")
        && entry.getBoundingClientRect().top >= scroller.getBoundingClientRect().top + 24);
    const session = detailRoute?.type === "contact" && contactSessions.get(detailRoute.sessionId);
    const input = body.querySelector("#callback-reason");
    if (session && input) {
      session.message = input.value;
      session.selection = [input.selectionStart, input.selectionEnd, input.selectionDirection];
    }
    const reading = {scroll:scroller.scrollTop, focusKey,
      focusSection:active?.closest("details")?.dataset.patientSection || "",
      focusWasUnique:focusKey && [...body.querySelectorAll("button,a,summary,input,textarea,select")]
        .filter((entry) => detailFocusKey(entry) === focusKey).length === 1,
      sectionStates:sections.map((entry) => ({key:entry.dataset.patientSection, title:title(entry), open:entry.open,
        uniqueTitle:Boolean(title(entry)) && sections.filter((other) => title(other) === title(entry)).length === 1})),
      anchorText:anchor?.textContent, anchorTop:anchor?.getBoundingClientRect().top,
      selection:body.contains(active) && typeof active.selectionStart === "number"
        ? [active.selectionStart, active.selectionEnd, active.selectionDirection] : null};
    if (session) session.reading = reading;
    return reading;
  }
  function restoreDetailReading(reading, {focus = true} = {}) {
    if (!reading) { if (focus) focusDetailTitle(); return; }
    const body = elements["drawer-body"], scroller = detailScroller();
    const sections = [...body.querySelectorAll("details")];
    const title = (entry) => entry.querySelector(":scope > summary")?.textContent?.trim() || "";
    sections.forEach((entry) => {
      const exact = reading.sectionStates.filter((saved) => saved.key && saved.key === entry.dataset.patientSection);
      const label = reading.sectionStates.filter((saved) => saved.uniqueTitle && saved.title === title(entry));
      if (exact.length === 1) entry.open = exact[0].open;
      else if (label.length === 1 && sections.filter((other) => title(other) === title(entry)).length === 1) entry.open = label[0].open;
    });
    if (focus && reading.focusKey) {
      const matches = [...body.querySelectorAll("button,a,summary,input,textarea,select")]
        .filter((entry) => detailFocusKey(entry) === reading.focusKey);
      const exact = matches.filter((entry) => (entry.closest("details")?.dataset.patientSection || "") === reading.focusSection);
      const target = exact.length === 1 ? exact[0] : reading.focusWasUnique && matches.length === 1 ? matches[0] : null;
      if (target) {
        target.focus({preventScroll:true});
        if (reading.selection && typeof target.setSelectionRange === "function") target.setSelectionRange(...reading.selection);
      } else focusDetailTitle();
    } else if (focus) focusDetailTitle();
    scroller.scrollTop = reading.scroll;
    if (reading.scroll && reading.anchorText) {
      const anchors = [...body.querySelectorAll("h3,h4,p,summary")].filter((entry) => entry.textContent === reading.anchorText);
      if (anchors.length === 1) scroller.scrollTop += anchors[0].getBoundingClientRect().top - reading.anchorTop;
    }
  }
  function openDetail(route, trigger) {
    // Read-only medical details and source evidence use the same addressable
    // page reader. The drawer remains for forms that need live interaction state.
    if (document.body.dataset.presentation === "patient" && patientDetailTypes.has(route?.type)
        && !elements["detail-dialog"].open) {
      navigatePatientDetail(route, trigger);
      return;
    }
    const incoming = {...cloneRoute(route), patientId:state.patientId};
    const redirecting = renderingDetail && detailFrames.length > 0;
    let reading = null;
    if (renderingDetail && detailFrames.length) {
      // Compatibility redirects change the renderer of the same layer.
      detailFrames[detailFrames.length - 1].route = incoming;
    } else if (elements["detail-dialog"].open && detailFrames.length && detailRoute?.patientId === state.patientId) {
      detailFrames[detailFrames.length - 1].reading = captureDetailReading(trigger);
      const index = detailFrames.findIndex((frame) => detailRouteKey(frame.route) === detailRouteKey(incoming));
      if (index >= 0) {
        reading = detailFrames[index].reading;
        detailFrames.splice(index + 1);
        detailFrames[index].route = incoming;
      } else detailFrames.push({route:incoming, reading:null});
    } else {
      detailFrames.length = 0;
      const opener = trigger || document.activeElement;
      detailOrigin = {patientId:state.patientId, route:cloneRoute(incoming), element:opener,
        address:opener?.dataset.patientDetailAddress || "", contactAddress:opener?.dataset.patientContactAddress || "",
        notificationId:opener?.closest("[data-notification-id]")?.dataset.notificationId || "",
        detailsSection:opener?.closest("details[data-patient-section]")?.dataset.patientSection || "",
        section:opener?.closest("section[id],#patient-contact,#patient-journey,#patient-overview")?.id || "patient-overview"};
      closedDetailOrigin = null;
      detailFrames.push({route:incoming, reading:null});
    }
    if (!reading && incoming.type === "contact") reading = contactSessions.get(incoming.sessionId)?.reading || null;
    detailRoute = incoming;
    renderDetail(trigger); updateDetailNavigation();
    if (!redirecting) restoreDetailReading(reading);
  }
  function backDetails() {
    if (!detailFrames.length) return false;
    if (detailFrames.length === 1) { elements["detail-dialog"].close(); return true; }
    detailFrames[detailFrames.length - 1].reading = captureDetailReading();
    detailFrames.pop();
    const frame = detailFrames[detailFrames.length - 1];
    detailRoute = cloneRoute(frame.route);
    renderDetail(); updateDetailNavigation(); restoreDetailReading(frame.reading);
    return true;
  }
  function restoreDetailsOrigin() {
    const origin = detailOrigin || closedDetailOrigin;
    closedDetailOrigin = null;
    if (!origin || origin.patientId !== state.patientId) return false;
    let target = origin.element?.isConnected ? origin.element : null;
    if (!target) {
      let route = origin.route;
      if (["activity", "care-note"].includes(route.type)) {
        const activity = activityFromRoute(route);
        if (activity) route = {...route, activityId:activity.id};
      }
      const address = origin.address ? detailRouteKey(route) : "";
      const candidates = [...elements["pathway-content"].querySelectorAll("button,a,summary")]
        .filter((entry) => (address && entry.dataset.patientDetailAddress === address)
          || (origin.contactAddress && entry.dataset.patientContactAddress === origin.contactAddress)
          || (origin.notificationId && entry.matches(".patient-notification-action")
            && entry.closest("[data-notification-id]")?.dataset.notificationId === origin.notificationId));
      const scoped = candidates.filter((entry) => origin.detailsSection
        ? entry.closest("details[data-patient-section]")?.dataset.patientSection === origin.detailsSection
        : entry.closest("section[id],#patient-contact,#patient-journey,#patient-overview")?.id === origin.section);
      target = scoped.length === 1 ? scoped[0] : candidates.length === 1 ? candidates[0] : null;
    }
    if (!target) target = document.getElementById(origin.section) || document.getElementById("patient-overview");
    if (!target) return false;
    if (!target.matches("button,a,summary,input,textarea,select,[tabindex]")) target.setAttribute("tabindex", "-1");
    for (let parent = target.parentElement; parent; parent = parent.parentElement) if (parent.matches("details")) parent.open = true;
    target.focus({preventScroll:true});
    return document.activeElement === target;
  }
  function closeDetails(options = {}) {
    // 联系表单叠在整页详情上时，关闭它等于回到这一页：保留这次停留中的联系会话，
    // 再打开时看到原来的草稿、“正在发送”或“已收到”，不会出现空白表单而重复发送。
    // 其它情况（离开页面、换患者、从普通页面打开）仍照旧全部清空。
    const keepPageContacts = Boolean(options.keepPageContacts) && currentPatientPage() === "detail";
    if (keepPageContacts && detailRoute?.type === "contact" && contactSessions.has(detailRoute.sessionId)) {
      const session = contactSessions.get(detailRoute.sessionId);
      const input = elements["drawer-body"].querySelector("#callback-reason");
      captureDetailReading();
      // 关闭时焦点已回到页面上的入口，按表单自己记录的位置恢复输入框焦点。
      if (session.reading && input && session.lastFocus === "input") {
        session.reading.focusKey = detailFocusKey(input); session.reading.focusWasUnique = true;
      }
    }
    if (detailOrigin) closedDetailOrigin = detailOrigin;
    detailOrigin = null;
    detailRoute = null; originalDocuments.clear(); notificationReports.clear();
    detailFrames.length = 0;
    contactSessions.forEach((session, id) => {
      if (keepPageContacts && session.overDetailPage && session.pageVisit === patientPageVisit) return;
      session.active = false; contactSessions.delete(id);
    });
    updateDetailNavigation();
  }
  function resetDetails() {
    // A different historical context must not inherit details or return links.
    closeDetails();
    closedDetailOrigin = null;
    state.returnFocus = null;
    if (elements["detail-dialog"].open) elements["detail-dialog"].close();
    elements["drawer-body"].replaceChildren();
    document.body.style.overflow = "";
  }
  function showDetailUnavailable(route) {
    const current = currentPatientPage() === "detail";
    const title = "This information has changed";
    showDrawer(title, "Your care");
    if (current && state.patientDetailPageHeading) state.patientDetailPageHeading.textContent = title;
    const body = elements["drawer-body"];
    body.append(node("p", "patient-body", route.type === "report" || route.reportId
      ? "These details are no longer available in the current report. Check the current report and care arrangements below."
      : "This step has changed and cannot be shown in the same way. Check your current care information below."));
    if (route.reportId && reportForActivity(null, route.reportId)) {
      const link = current ? patientDetailPageLink("View the current test report", {type:"report", reportId:route.reportId})
        : button("View the current test report", (b) => openDetail({type:"report", reportId:route.reportId}, b));
      body.append(link);
    }
    if (!current) body.append(button("Back to your care", () => elements["detail-dialog"].close(), "patient-primary"));
  }
  function renderDetail(trigger) {
    const route = detailRoute;
    if (!route) return;
    const wasRendering = renderingDetail;
    renderingDetail = true;
    try {
      if (route.patientId !== state.patientId) { elements["detail-dialog"].close(); closeDetails(); return; }
      if (route.type === "contact") {
        const session = contactSessions.get(route.sessionId);
        if (session?.active && session.patientId === state.patientId) { renderContactSession(session); return; }
      }
      if (route.type === "notification-report") { renderNotificationReport(route, trigger); return; }
      if (route.type === "notification-record" && route.notification) {
        renderNotificationRecord(route.notification, trigger, route); return;
      }
      if (route.type === "patient-event") {
        const event = patientContentEvent(route.eventId);
        if (event && (route.eventRevision == null || String(route.eventRevision) === String(event.event_revision))) {
          renderPatientEventDetails(event, trigger); return;
        }
      }
      const report = route.reportId ? reportForActivity(null, route.reportId) : null;
      if (route.type === "report" && report) { renderReport(report, trigger); return; }
      if (route.type === "report-message" && report) {
        const message = list(report.related_messages).find((entry) => entry.message_id === route.messageId);
        if (message) { renderReportMessage(message, report, trigger); return; }
      }
      if (route.type === "report-care" && report) {
        const item = uniqueItem(reportCareItems(report), route.identity);
        if (item) { renderReportCareDetails(item, report, trigger); return; }
        const current = activityFromRoute(route);
        if (current?.arrangement_context?.is_current_arrangement === false) {
          renderActivity(current, trigger);
          const back = detailFrames.length < 2 ? backToReportControl(report) : null;
          if (back) elements["drawer-body"].append(back);
          return;
        }
      }
      if (route.type === "report-care-list" && report) {
        const items = reportCareItems(report).filter((item) => route.identities.some((identity) => sameIdentity(itemIdentity(item), identity)));
        if (items.length === route.identities.length) { renderReportCareList(items, report, route.title, trigger); return; }
      }
      const activity = activityFromRoute(route);
      if (route.type === "activity" && activity) { renderActivity(activity, trigger); return; }
      if (route.type === "care-note" && activity) { renderCareNoteDate(activity, trigger); return; }
      if (route.type === "action") {
        const item = uniqueItem(summaryItems(), route.identity);
        if (item) { renderAction(item, trigger); return; }
      }
      if (route.type === "journey") {
        const track = list(state.view?.tracks).find((entry) => entry.id === route.trackId);
        const event = journeyEvents(track).find((entry) => entry.id === route.eventId);
        if (event) { renderJourneyDetails(event, new Map(activeActivities().map((item) => [item.id, item])), trigger, track.id); return; }
        if (activity) { renderActivity(activity, trigger); return; }
      }
      if (route.type === "care-team" && activity) {
        const records = careTeamRecordsFor(activity, route.factIds);
        const available = new Set(records.flatMap((record) => record.fact_ids));
        if (route.factIds.length && route.factIds.every((id) => available.has(id))) {
          renderCareTeamRecord(combinedCareTeamRecord(activity, records), trigger, {
            back:route.back ? () => openDetail(route.back) : null,
            otherFacts:list(activity.facts).filter((fact) => route.otherFactIds.includes(fact.fact_id)),
          }); return;
        }
      }
      if (route.type === "source") {
        let source = sourceForRoute(route);
        let sourceStatus = "ready";
        if (route.historicalReport && !source) {
          const entry = ensureNotificationReport(route);
          sourceStatus = entry.status;
          if (entry.status === "ready") source = sourceFromNotificationReport(route, entry.data);
        }
        renderSource(route.sourceKey, route.back ? () => openDetail(route.back) : null, source, sourceStatus);
        return;
      }
      if (route.notificationFallback) {
        renderNotificationRecord(route.notificationFallback, trigger); return;
      }
      showDetailUnavailable(route);
    } finally {
      if (route.notificationReadError && route.patientId === state.patientId && elements["detail-dialog"].open
        && !elements["drawer-body"].querySelector(".patient-notification-read-error")) {
        const note = node("p", "patient-detail-note patient-notification-read-error", route.notificationReadError);
        note.setAttribute("role", "status");
        const heading = elements["drawer-body"].querySelector("#drawer-heading");
        if (heading) heading.after(note); else elements["drawer-body"].prepend(note);
      }
      renderingDetail = wasRendering;
    }
  }
  function detailFocusKey(element) {
    if (!element) return null;
    return JSON.stringify([element.tagName, element.id || "", element.getAttribute("name") || "",
      element.getAttribute("href") || "", element.getAttribute("aria-label") || "",
      element.closest("details")?.querySelector(":scope > summary")?.textContent?.trim() || "", element.textContent?.trim() || ""]);
  }
  function refreshDetails({notify = true} = {}) {
    if (currentPatientPage() === "update-detail") { render(); return true; }
    if (currentPatientPage() === "detail") {
      // 发布后 app.js 通常已按新版本重画过整页详情（内容变化时会显示提示）；
      // 同一版本不再重画，避免重复播报。联系入口等非医疗变化（notify=false）重画但不算内容更新。
      if (notify && detailPageRenderedView === detailViewKey()) return false;
      suppressDetailUpdateNotice = !notify;
      try { render(); } finally { suppressDetailUpdateNotice = false; }
      return true;
    }
    const dialog = elements["detail-dialog"], body = elements["drawer-body"];
    if (!dialog.open || !detailRoute) return false;
    if (detailRoute.patientId !== state.patientId) { dialog.close(); closeDetails(); return false; }
    // Patient-authored drafts and submission feedback must survive a publish.
    if (["contact", "source"].includes(detailRoute.type)) return false;
    const reading = captureDetailReading();
    if (detailFrames.length) detailFrames[detailFrames.length - 1].reading = reading;
    const previousUpdate = body.querySelector(".patient-detail-update")?.textContent || "";
    const before = `${elements["drawer-title"].textContent}\n${body.textContent.replace(previousUpdate, "")}`;
    renderDetail();
    if (!dialog.open) return false;
    const changed = before !== `${elements["drawer-title"].textContent}\n${body.textContent}`;
    if ((notify && changed) || (!notify && previousUpdate)) {
      const update = node("p", "patient-detail-note patient-detail-update", previousUpdate || "The care details you are reading have been updated.");
      update.setAttribute("role", "status");
      const heading = body.querySelector("#drawer-heading");
      if (heading) heading.after(update); else body.prepend(update);
    }
    updateDetailNavigation(); restoreDetailReading(reading, {focus:Boolean(reading.focusKey)});
    return changed;
  }
  function releaseDetails() {
    // Shared drawer owners (including the contact form) explicitly take over
    // instead of leaving a previous report's refresh callback attached.
    if (!renderingDetail) closeDetails();
  }
  function openReport(result, trigger) { openDetail(reportRoute(result), trigger); }
  function reportCareDetails(item, result, trigger) {
    const activity = findActivity(item.activity_id);
    openDetail({...reportRoute(result), type:"report-care", identity:itemIdentity(item),
      activityId:activity?.id, activityAliases:list(activity?.identity_aliases)}, trigger);
  }
  function reportCareList(items, result, title, trigger) { openDetail({...reportRoute(result), type:"report-care-list", identities:items.map(itemIdentity), title}, trigger); }
  function openReportMessage(message, result, trigger) { openDetail({...reportRoute(result), type:"report-message", messageId:message.message_id}, trigger); }
  function openActivity(activity, trigger) { openDetail({type:"activity", activityId:activity.id, activityAliases:list(activity.identity_aliases)}, trigger); }
  function openAction(item, trigger) { openDetail({type:"action", identity:itemIdentity(item)}, trigger); }
  function openCareNoteDate(item, trigger) { openDetail({type:"care-note", activityId:item.activity_id || item.id}, trigger); }
  function assessmentEventContext(eventId, tracks = list(state.view?.tracks)) {
    if (!eventId) return null;
    for (const track of tracks) {
      const event = journeyEvents(track).find((item) => item.id === eventId);
      if (!event) continue;
      const byId = new Map(list(track.activities).map((activity) => [activity.id, activity]));
      const activities = list(event.activity_ids).map((id) => byId.get(id)).filter(Boolean);
      return {event, track, activities, byId};
    }
    return null;
  }
  function isAssessmentVisit(event, activities) {
    if (event?.kind !== "recorded_visit") return false;
    const facts = activities.flatMap((activity) => list(activity.facts));
    const hasMeasurements = facts.some((fact) => fact.fact_type === "measurement");
    const hasClinicalAssessment = facts.some((fact) => ["diagnosis", "outcome"].includes(fact.fact_type))
      && facts.some((fact) => ["order", "appointment"].includes(fact.fact_type));
    return hasMeasurements && hasClinicalAssessment;
  }
  function assessmentEventForPatientRecord(record, tracks = list(state.view?.tracks)) {
    const requestedSources = new Set(list(record?.source_keys).filter(Boolean));
    const requestedFacts = new Set(list(record?.fact_ids).filter(Boolean));
    if (!requestedSources.size || !requestedFacts.size) return null;
    const candidates = [];
    tracks.forEach((track) => {
      const byId = new Map(list(track.activities).map((activity) => [activity.id, activity]));
      journeyEvents(track).forEach((event) => {
        if (!isAssessmentVisit(event, list(event.activity_ids).map((id) => byId.get(id)).filter(Boolean))
            || !list(event.source_keys).some((key) => requestedSources.has(key))) return;
        const assessmentFacts = list(event.activity_ids).map((id) => byId.get(id)).filter(Boolean)
          .flatMap((activity) => list(activity.facts)
            .filter((fact) => ["diagnosis", "measurement", "outcome"].includes(fact.fact_type))
            .map((fact) => fact.fact_id));
        if (assessmentFacts.some((factId) => requestedFacts.has(factId))) candidates.push(event);
      });
    });
    return candidates.length === 1 ? candidates[0] : null;
  }
  function assessmentPageHref(eventId, returnPage = currentPatientPage()) {
    const url = new URL(patientPageHref("assessment"), window.location.origin);
    url.searchParams.set("event_id", eventId);
    url.searchParams.set("return_to", ["history", "home"].includes(returnPage) ? returnPage : "home");
    return `${url.pathname}${url.search}`;
  }
  function assessmentPageLink(label, event, returnPage, className = "patient-link") {
    const link = node("a", className, label);
    link.dataset.patientPage = "assessment";
    link.href = assessmentPageHref(event.id, returnPage);
    if (label) link.append(icon("arrow", 18));
    return link;
  }
  function journeyRoute(event, byId, trackId) {
    const matches = list(state.view?.tracks).filter((entry) => (!trackId || entry.id === trackId)
      && event.id && journeyEvents(entry).some((item) => item.id === event.id));
    const track = matches.length === 1 ? matches[0] : null;
    const ids = list(event.activity_ids);
    const activity = ids.length === 1 ? byId.get(ids[0]) : null;
    if (!track) return activity ? activityRoute(activity) : null;
    return {type:"journey", trackId:track.id, eventId:event.id,
      activityId:activity?.id, activityAliases:list(activity?.identity_aliases)};
  }
  function openJourney(event, byId, trigger, trackId) {
    const route = journeyRoute(event, byId, trackId); if (route) openDetail(route, trigger);
  }
  function patientContentEvent(eventId) {
    return list(state.view?.patient_content?.events).find((event) => event.event_id === eventId) || null;
  }
  function homePatientRecord(summary) {
    const home = summary.home || summary.overview || {};
    const selected = home.selection || {};
    const related = [home, selected, home.action, home.waiting].filter(Boolean);
    return {
      fact_ids: [...new Set(related.flatMap((item) => list(item.fact_ids)).filter(Boolean))],
      source_keys: [...new Set(related.flatMap((item) => list(item.source_keys)).filter(Boolean))],
    };
  }
  function homePatientContentEvent(summary) {
    const record = homePatientRecord(summary);
    if (!record.fact_ids.length) return null;
    const facts = new Set(record.fact_ids);
    const matches = list(state.view?.patient_content?.events)
      .filter((event) => list(event.fact_ids).some((factId) => facts.has(factId)));
    return matches.length === 1 ? matches[0] : null;
  }
  function patientEventRoute(event) {
    return {type:"patient-event", eventId:event.event_id, eventRevision:event.event_revision};
  }
  function patientEventPageHref(eventId, returnPage = currentPatientPage()) {
    const url = new URL(patientPageHref("step"), window.location.origin);
    url.searchParams.set("event_id", eventId);
    url.searchParams.set("return_to", ["history", "home", "contact"].includes(returnPage) ? returnPage : "home");
    return `${url.pathname}${url.search}`;
  }
  function patientEventPageLink(label, event, returnPage = currentPatientPage(), className = "patient-link") {
    if (!event?.event_id) return null;
    const link = node("a", className, label);
    link.dataset.patientPage = "step";
    link.href = patientEventPageHref(event.event_id, returnPage);
    if (label) link.append(icon("arrow", 18));
    link.addEventListener("click", (clickEvent) => navigatePatientLink(clickEvent, link));
    return link;
  }
  function patientDetailPageHref(route, returnPage = currentPatientPage(), returnRoute = null) {
    const url = new URL(patientPageHref("detail"), window.location.origin);
    url.searchParams.set("detail_route", JSON.stringify(route));
    url.searchParams.set("return_to", patientPages.has(returnPage) ? returnPage : "home");
    if (returnRoute) url.searchParams.set("return_route", JSON.stringify(returnRoute));
    if (returnPage === "update-detail") {
      const current = new URL(window.location.href);
      const notificationId = current.searchParams.get("notification_id");
      if (notificationId) url.searchParams.set("return_notification_id", notificationId);
      const notificationReturnPage = current.searchParams.get("return_to");
      if (notificationReturnPage) url.searchParams.set("return_notification_page", notificationReturnPage);
    }
    return `${url.pathname}${url.search}`;
  }
  function patientDetailReturnRoute(route) {
    if (!route || typeof route !== "object") return null;
    const value = cloneRoute(route);
    // Notifications can include a full fallback copy of the update. It is
    // already addressable by its own notification URL, so do not duplicate
    // that medical text inside a nested detail URL.
    delete value.notificationFallback;
    return value;
  }
  function patientDetailPageLink(label, route, returnPage = currentPatientPage(), className = "patient-link", returnRoute = null) {
    // Details opened from another detail page keep the page that opened them
    // as the return destination. This keeps report -> care note -> report
    // navigation on the same full-page reader instead of reopening a drawer.
    if (returnPage === "detail" && state.patientDetailReturnTo) {
      returnRoute = returnRoute || patientDetailReturnRoute(state.patientDetailRoute);
      returnPage = state.patientDetailReturnTo;
    }
    const link = node("a", className, label);
    link.dataset.patientPage = "detail";
    link.href = patientDetailPageHref(route, returnPage, returnRoute);
    link.dataset.patientDetailAddress = detailRouteKey({...cloneRoute(route), patientId:state.patientId});
    link.addEventListener("click", (clickEvent) => navigatePatientLink(clickEvent, link));
    return link;
  }
  function navigatePatientDetail(route, trigger) {
    const previousRoute = currentPatientPage() === "detail"
      ? route?.type === "source" ? patientDetailReturnRoute(state.patientDetailRoute) : state.patientDetailRoute
      : null;
    const returnPage = currentPatientPage() === "detail" ? state.patientDetailReturnTo : currentPatientPage();
    const url = new URL(patientDetailPageHref(route, returnPage, previousRoute), window.location.origin);
    const previousState = window.history.state && typeof window.history.state === "object" ? window.history.state : {};
    if (previousState.patientFromKey && previousState.patientFromKey === patientLocationKey({page:"detail", detailRoute:route})) {
      window.history.back();
      if (trigger) trigger.removeAttribute("aria-busy");
      return;
    }
    rememberPatientDeparture(trigger);
    window.history.pushState({patientPage:"detail",patientScrollY:0,patientFromKey:currentPatientLocationKey()}, "", url.pathname + url.search);
    navigatePatientPage("detail", 0, null, null, returnPage, route, previousRoute);
    if (trigger) trigger.removeAttribute("aria-busy");
  }
  function openPatientEvent(event, trigger) { openDetail(patientEventRoute(event), trigger); }
  function careTeamRoute(record, options = {}) {
    return {type:"care-team", activityId:record.activity_id, factIds:sortedIds(record.fact_ids),
      otherFactIds:sortedIds(list(options.otherFacts).map((fact) => fact.fact_id)), back:options.back ? cloneRoute(detailRoute) : null};
  }
  function openCareTeamRecord(record, trigger, options = {}) {
    openDetail(careTeamRoute(record, options), trigger);
  }
  function sourceRoute(key) {
    const source = state.sources.find((entry) => entry.key === key);
    const metadata = state.view?.source_documents?.[key] || {};
    const revision = metadata.source_revision || source?.revisionId || source?.source_revision || source?.revision_id || "";
    return {type:"source", sourceKey:key, sourceRevision:String(revision),
      documentKey:JSON.stringify([state.patientId, key, revision])};
  }
  function openSource(key, back, trigger) {
    const source = state.sources.find((entry) => entry.key === key), route = sourceRoute(key);
    if (source && !originalDocuments.has(route.documentKey)) originalDocuments.set(route.documentKey, JSON.parse(JSON.stringify(source)));
    openDetail(document.body.dataset.presentation === "patient" ? route
      : {...route, back:back ? cloneRoute(detailRoute) : null}, trigger);
  }

  function icon(name, size = 22) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    for (const [key, value] of Object.entries({width:size, height:size, viewBox:"0 0 24 24", fill:"none", stroke:"currentColor", "stroke-width":"1.8", "stroke-linecap":"round", "stroke-linejoin":"round", "aria-hidden":"true"})) svg.setAttribute(key, value);
    const paths = {
      home: ["m3 10.5 9-7.5 9 7.5M5.5 9.5V21h13V9.5M9 21v-7h6v7"],
      message: ["M20 11.5a7.5 7.5 0 0 1-7.5 7.5H7l-4 2 1.5-4A7.5 7.5 0 1 1 20 11.5Z", "M8 11h8M8 14h5"],
      person: ["M20 21a8 8 0 0 0-16 0", "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8"],
      check: ["m5 12 4 4L19 6"], clock: ["M12 8v4l3 2", "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0"],
      help: ["M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0", "M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6v.6", "M12 17h.01"],
      stethoscope: ["M6 3v6a4 4 0 0 0 8 0V3", "M10 13v3a5 5 0 0 0 10 0v-2", "M20 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4"],
      calendar: ["M5 5h14v15H5z", "M8 3v4m8-4v4M5 10h14"], pin: ["M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 0 1 14 0Z", "M14 10a2 2 0 1 1-4 0 2 2 0 0 1 4 0"],
      phone: ["M7 3H4c-1 0-1 3-1 4 1 7 7 13 14 14 1 0 4 0 4-1v-3l-5-2-2 2c-3-1-6-4-7-7l2-2Z"],
      pulse: ["M3 12h4l3-8 4 16 3-8h4"],
      report: ["M6 3h8l4 4v14H6z", "M14 3v5h4M9 12h6m-6 4h6"], arrow: ["M5 12h14m-5-5 5 5-5 5"], chevron: ["m9 5 7 7-7 7"],
      info: ["M12 11v6m0-10v.1", "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0"],
      expand: ["M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"], collapse: ["M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"],
      close: ["M6 6l12 12M18 6 6 18"],
      pathway: ["M6 3a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z", "M18 17a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z", "M8 5h7a3 3 0 0 1 0 6H9a3 3 0 0 0 0 6h7"],
      book: ["M4 5.5A2.5 2.5 0 0 1 6.5 3H12v16H6.5A2.5 2.5 0 0 0 4 21.5Z", "M20 5.5A2.5 2.5 0 0 0 17.5 3H12v16h5.5a2.5 2.5 0 0 1 2.5 2.5Z"],
      bell: ["M6 16V11a6 6 0 1 1 12 0v5l1.5 2h-15Z", "M10 20a2 2 0 0 0 4 0"],
      mail: ["M3 6h18v12H3z", "m3 7 9 6 9-6"],
      care: ["M4 6h5l3 6 3-6h5M4 18h5l3-6 3 6h5", "M4 6v12m16-12v12"],
    };
    (paths[name] || paths.info).forEach((d) => { const p = document.createElementNS(svg.namespaceURI, "path"); p.setAttribute("d", d); svg.append(p); });
    // 指向“前进／返回”的图标在从右往左的语言里需要镜像。
    if (["arrow", "chevron"].includes(name)) svg.classList.add("patient-icon-directional");
    return svg;
  }
  function button(label, handler, className = "patient-link") {
    const b = node("button", className, label); b.type = "button";
    b.addEventListener("click", () => handler(b)); return b;
  }
  function navigationButton(label, route, className = "patient-link") {
    if (document.body.dataset.presentation === "patient" && route) {
      return patientDetailPageLink(label, route, currentPatientPage(), className);
    }
    const b = button(label, (trigger) => openDetail(route, trigger), className);
    b.dataset.patientDetailAddress = detailRouteKey({...cloneRoute(route), patientId:state.patientId});
    return b;
  }
  function activityRoute(activity) { return {type:"activity", activityId:activity.id, activityAliases:list(activity.identity_aliases)}; }
  function contactButton(label, activity, service = null, report = null, medicationGap = null, className = "patient-link") {
    const b = button(label, (trigger) => showContact(activity, service, report, medicationGap, trigger), className);
    b.dataset.patientContactAddress = contactAddress(activity, service || contactServiceFor(activity), report, medicationGap);
    if (state.playbackReadOnly) {
      b.disabled = true;
      b.title = "Playback view — no contact request can be sent";
      b.setAttribute("aria-label", `${label}. Playback view; contact requests are disabled.`);
    }
    return b;
  }
  function sourceLink(label, key, back = null) {
    const route = sourceRoute(key);
    if (document.body.dataset.presentation === "patient") {
      const returnRoute = currentPatientPage() === "detail"
        ? patientDetailReturnRoute(state.patientDetailRoute) : null;
      return patientDetailPageLink(label, route, currentPatientPage(), "patient-link", returnRoute);
    }
    const b = button(label, (trigger) => openSource(key, back, trigger));
    b.dataset.patientDetailAddress = detailRouteKey({...sourceRoute(key), patientId:state.patientId});
    return b;
  }
  function patientSourceTitle(source) {
    const payload = source?.sourcePayload || source?.source_payload || {};
    const candidates = [
      payload.title, source?.title, source?.document_title,
      payload.documentType, payload.document_type, payload.recordType, payload.kind,
    ].map((value) => textValue(value).trim()).filter(Boolean);
    const key = textValue(source?.key).trim();
    const value = candidates.find((candidate) => candidate !== key);
    if (!value) return "Care record";
    const knownTypes = {
      HospitalArrangement: "Appointment record",
      ClinicalNote: "Care note",
      ClinicalDocument: "Care record",
      RadiologyReport: "Imaging report",
      LaboratoryReport: "Laboratory report",
    };
    return knownTypes[value] || human(value);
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
  function languageHelp(raw, facts = null) {
    const item = display(raw);
    const selected = facts ? facts.map((fact) => item.fact_language?.[fact.fact_id]).filter(Boolean) : [item];
    const definitions = new Map();
    selected.forEach((entry) => list(entry.language_explanations).forEach((term) => definitions.set(term.term_id, term)));
    const needsHelp = selected.some((entry) => entry.language_status?.status === "needs_review");
    if (!definitions.size && !needsHelp) return null;
    const section = node("aside", "patient-word-help");
    section.setAttribute("aria-label", "Help with words in this record");
    if (definitions.size) {
      section.append(node("h4", "", "Words used here"));
      const words = node("dl");
      definitions.forEach((term) => {
        words.append(node("dt", "", term.term), node("dd", "", term.explanation));
      });
      section.append(words);
      const sources = node("details");
      sources.append(node("summary", "", "Where these explanations come from"));
      const seen = new Set();
      definitions.forEach((term) => {
        const url = safeKnowledgeUrl(term.source_url);
        if (!url || seen.has(url)) return;
        seen.add(url);
        const a = node("a", "knowledge-link", term.source_title || term.publisher || "Read the source");
        a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer"; sources.append(a);
      });
      if (seen.size) section.append(sources);
    } else if (needsHelp) {
      section.append(node("p", "patient-record-context", "This section keeps some of the wording used in your care record."));
    }
    return section;
  }
  function compactLanguageHelp(item, key, visibleTexts) {
    // Summary cards may carry definitions for their full, hidden record.
    // Offer help only for a term the patient can read in this card now.
    const normalize = (value) => textValue(value).toLowerCase().replace(/[‐‑–—]/g, "-").replace(/\s+/g, " ").trim();
    const visible = visibleTexts.map(normalize).filter(Boolean).join(" ");
    const terms = list(item?.language_explanations).filter((term) => {
      const word = normalize(term.term);
      return word && visible.includes(word);
    });
    if (!terms.length) return null;
    // Do not merge an owning activity here: its other facts are not on screen.
    const words = languageHelp({language_explanations:terms});
    return rememberedDetails(`word-help-${key}`, "Explain these words", words, "patient-more patient-word-help-toggle");
  }
  function hasUncertainPatientInstructions(item) {
    const scope = item?.applicability;
    if (!["unknown", "uncertain"].includes(scope?.state)) return false;
    const activities = item.facts ? [item] : [...new Set([item.activity_id, ...list(item.activity_ids)].filter(Boolean))].map(findActivity).filter(Boolean);
    const included = new Set([...list(item.fact_ids), item.fact_id].filter(Boolean));
    return activities.some((activity) => list(activity.facts).some((fact) => {
      const patientOrder = fact.fact_type === "order" && ["care", "measurement", "medication"].includes(fact.activity_type || activity.activity_type);
      return (!included.size || included.has(fact.fact_id)) && fact.instruction_scope
        && !activity.recorded_arrangement_summaries?.[fact.fact_id]?.verified
        && (["instruction", "work_plan"].includes(fact.fact_type) || patientOrder)
        && (fact.patient_action || fact.responsible_party === "patient")
        && !["care_team", "caregiver"].includes(fact.responsible_party)
        && activity.instruction_applicability?.[fact.fact_id]?.state === "unknown";
    }));
  }
  function dateDay(value) {
    return patientTimeParts(value).date;
  }
  function clock(value) {
    return patientTimeParts(value).clock;
  }
  function timeLabel(item, compact = false) {
    const start = item.scheduled_start || item.planned_start;
    const end = item.scheduled_end || item.planned_end;
    if (!start) return "";
    const from = patientTimeParts(start, compact), to = patientTimeParts(end, compact);
    const startClock = from.clock || item.local_start_time, endClock = to.clock || item.local_end_time;
    const separator = compact || (globalThis.PathwayI18n && !globalThis.PathwayI18n.isDefault) ? " · " : " at ";
    let label = from.date + (startClock ? separator + startClock : "");
    const sameDay = !end || (from.day && from.day === to.day);
    if (endClock && (!sameDay || endClock !== startClock)) label += sameDay
      ? `–${endClock}` : ` – ${to.date}${separator}${endClock}`;
    if (/^\d{4}-\d{2}$/.test(start)) label += " · time to be confirmed";
    return label;
  }
  function row(kind, label, text) {
    if (!text) return null;
    const r = node("div", "patient-info-row");
    r.dataset.infoKind = kind;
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
      links.append(sourceLink(source ? patientSourceTitle(source) : "Care record", key, back));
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
  // “解释这些词”：保留医学原词，对本页可见文字匹配维护中的词条，逐条给出一般解释和公开来源。
  let termHelpTerms = null;
  let termHelpRequest = null;
  function loadTermHelp() {
    if (!termHelpRequest) {
      termHelpRequest = api("/api/term-help").then((data) => { termHelpTerms = list(data?.terms); })
        .catch(() => { termHelpTerms = []; termHelpRequest = null; });
    }
    return termHelpRequest;
  }
  function termHelpSlot(scope, key) {
    const slot = node("div", "patient-term-help-slot");
    loadTermHelp().then(() => {
      if (!slot.isConnected) return;
      // 页面已译成别的语言时，按英文原句匹配词条（词条认的是病历里的医学原词）。
      const i18n = globalThis.PathwayI18n;
      let text = scope.textContent || "";
      if (i18n && !i18n.isDefault && i18n.sourceText) {
        const parts = [];
        const walker = document.createTreeWalker(scope, NodeFilter.SHOW_TEXT);
        for (let current = walker.nextNode(); current; current = walker.nextNode()) parts.push(i18n.sourceText(current.nodeValue));
        text = parts.join(" ");
      }
      const found = [];
      list(termHelpTerms).forEach((term) => {
        try {
          const match = text.match(new RegExp(`(?<![\\w-])(?:${term.pattern})(?![\\w-])`, "i"));
          if (!match || (term.context_pattern && !new RegExp(term.context_pattern, "i").test(text))) return;
          // 同一个词（如 PCR）在词库里可能有两条解释，页面上只列一次，用先匹配到的那条。
          if (!found.some((item) => item.term.term_id === term.term_id || item.word.toLowerCase() === match[0].toLowerCase())) found.push({term, word: match[0]});
        } catch { /* 词条格式不对时跳过 */ }
      });
      if (!found.length) { slot.remove(); return; }
      // 2026-12-08 与 Clinical Notes 同一种白色折叠卡：每个词一段，词名、解释，下面一行是来源和“结合我的情况解释”。
      const listNode = node("dl", "patient-term-help-list");
      found.forEach(({term, word}) => {
        const definition = node("dd", "");
        definition.append(node("p", "", term.explanation));
        const actions = node("div", "patient-term-help-actions");
        if (term.source?.url) {
          const link = document.createElement("a");
          link.href = term.source.url; link.target = "_blank"; link.rel = "noopener noreferrer";
          link.className = "patient-term-help-source";
          link.textContent = `Source: ${term.source.publisher || term.source.title}`;
          if (term.source.title) link.title = [term.source.publisher, term.source.title].filter(Boolean).join(" · ");
          actions.append(link);
        }
        {
          // 固定解释立即显示；需要时再请助手结合这位患者的病历解释这个词（回看里也可以，按这一步的内容解释）。
          const askWord = node("button", "patient-term-help-ask"); askWord.type = "button";
          askWord.append(icon("message", 18), node("span", "", "Explain this for my situation"));
          askWord.addEventListener("click", () => {
            const base = currentPatientPage() === "step" ? assistantContextForEvent(patientContentEvent(state.patientContentEventId)) : null;
            const context = {...(base || {}), type:"term", term:word, title:base?.title || word};
            // 自动发送的问题用界面语言（和推荐按钮上显示的一样），助手也就用界面语言回答。
            openAssistantSheet(context, t(contextSuggestions(context)[0]));
          });
          actions.append(askWord);
        }
        if (actions.childElementCount) definition.append(actions);
        const entry = node("div", "patient-term-help-entry");
        entry.append(node("dt", "", word), definition);
        listNode.append(entry);
      });
      listNode.append(node("p", "patient-term-help-note", "General explanations from public health sources. They are not advice about your own care."));
      const details = rememberedDetails(`term-help-${key}`, "Explain these words", listNode, "patient-clinical-notes patient-term-help");
      const summary = details.querySelector(":scope > summary");
      summary.className = "patient-clinical-notes-summary";
      summary.textContent = "";
      summary.append(node("span", "", "Explain these words"), icon("chevron", 20));
      slot.replaceWith(details);
    });
    return slot;
  }
  function knowledgeSlot(item, compact = false, shown = null, supportOnly = false, showAll = false) {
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
    if (showAll) slot.dataset.showAll = "true";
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
  function knowledgeSection(entries, audience, compact, catalog = explanations || {sources: []}, limit = 3) {
    const section = node("section", `patient-knowledge${compact ? " patient-knowledge-compact" : ""}${audience !== "patient" ? " patient-knowledge-for-carers" : ""}`);
    if (audience === "patient") section.append(node("p", "patient-knowledge-label", "About this step · General information"));
    else section.append(node("p", "patient-knowledge-label", "General information about this step"));
    entries.slice(0, compact && audience === "patient" ? 1 : limit).forEach((entry) => {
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
            if (block.title) content.append(node("h4", "patient-knowledge-media-title", block.title));
            if (block.summary) content.append(node("p", "patient-knowledge-media-text", block.summary));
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
              link.textContent = t(type === "video" && /youtube/i.test(url) ? "Open on YouTube ↗" : block.title || "Open the audio");
              content.append(link);
            }
            return;
          }
          if (type === "document" && url) {
            const link = document.createElement("a"); link.className = "patient-knowledge-source"; link.href = url;
            link.target = "_blank"; link.rel = "noopener noreferrer";
            link.textContent = t(block.title || "Open the information sheet"); content.append(link);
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
        a.textContent = t(`Read more: ${sources.length > 1 && source.title ? `${source.title} · ` : ""}${source.publisherDisplay || source.title || "Source"}${uk}${language && language !== "en" ? ` · ${{fi:"Finnish", sv:"Swedish"}[language] || source.sourceLanguage}` : ""} ↗`);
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
  function renderKnowledgeLinkPreview(entry, source = null) {
    const url = safeKnowledgeUrl(entry.url || source?.url || entry.source?.url);
    if (!url) return null;
    const link = node("a", "knowledge-link");
    link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer";
    const language = String(entry.sourceLanguage || entry.source_language || source?.sourceLanguage || entry.source?.sourceLanguage || "").split(/[-_]/)[0];
    link.append(node("strong", "", entry.displayTitle || entry.title || "Read about this step"),
      node("span", "", `${{fi:"Finnish",sv:"Swedish",en:"English"}[language] || "External information"} · Opens in a new tab`));
    return link;
  }
  function fillKnowledge(slot) {
    let byAudience;
    try { byAudience = JSON.parse(slot.dataset.explanationAudiences || "{}"); } catch { byAudience = {}; }
    let patient = knowledgeEntries(byAudience.patient || (slot.dataset.explanationIds || "").split(" "), "patient");
    const showAll = slot.dataset.showAll === "true";
    // “了解”里的病情专页：讲病情本身的文章排最前，和页面标题对应；其余按路径顺序。
    if (showAll) patient = [...patient.filter((entry) => list(entry.topicTags).includes("condition")),
      ...patient.filter((entry) => !list(entry.topicTags).includes("condition"))];
    const patientComparable = knowledgeEntries((slot.dataset.patientComparableIds || "").split(" "), "patient");
    const compact = slot.dataset.compact === "true";
    slot.replaceChildren();
    if (patient.length && slot.dataset.supportOnly !== "true") slot.append(knowledgeSection(patient, "patient", compact, undefined, showAll ? Infinity : 3));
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
    if (missingExplanationVersions.has(expectedVersion)) expectedVersion = undefined;
    if (explanationsLoading) {
      if (expectedVersion) queuedExplanationVersion = expectedVersion;
      return;
    }
    if (explanations && (!expectedVersion || explanations.snapshotId === expectedVersion || explanations.version === expectedVersion)) return;
    if ((!expectedVersion || explanations?.snapshotId === expectedVersion) && Date.now() - lastExplanationAttempt < 15000) return;
    explanationsLoading = true; lastExplanationAttempt = Date.now();
    try {
      const query = expectedVersion ? `?snapshot_id=${encodeURIComponent(expectedVersion)}` : "";
      let data;
      try { data = await api(`/api/patient-explanations${query}`); }
      catch (error) {
        if (!expectedVersion || error?.status !== 404) throw error;
        missingExplanationVersions.add(expectedVersion);
        data = await api("/api/patient-explanations");
      }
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
    if (!item.responsibility_label && !options.responsibilityLabel) return null;
    const scope = item.applicability?.state;
    const patientLabel = (scope === "conditional" || (!scope && (item.conditional || item.status === "conditional")))
      ? "Only in the situation described below" : "For you to do";
    const labelText = options.responsibilityLabel || (item.responsibility_label === "You" ? "What you need to do" : item.responsibility_label);
    const label = node("p", "patient-responsibility", labelText);
    return label;
  }
  function appointmentCard(raw, heading = "Next arrangement", primary = false, options = {}) {
    const item = display(raw);
    const activity = findActivity(item.activity_id);
    const card = node("section", `patient-arrangement${options.featured ? " patient-next-card" : ""}${options.home ? " patient-home-arrangement" : ""}`);
    if (options.statusLabel) {
      const statusClass = options.statusTone ? ` status-${options.statusTone}` : "";
      card.append(node("span", `patient-status${statusClass}`, options.statusLabel));
    }
    if (options.featured && heading) {
      const label = node("p", "patient-card-eyebrow"); label.append(icon(item.contact?.mode === "phone" ? "phone" : "calendar", 20), node("span", "", heading)); card.append(label);
    } else if (heading) { const top = node("div", "patient-section-title"); top.append(icon("calendar"), node(primary ? "h2" : "h3", "", heading)); card.append(top); }
    card.append(node(primary ? "h3" : "h4", "patient-action-title", item.patient_title || "Care appointment"));
    const facts = options.home ? node("div", "patient-arrangement-facts") : card;
    const timing = timeLabel(item, options.compactTime === undefined ? !options.featured : options.compactTime);
    if (timing) facts.append(row("clock", item.contact.period_label || "When", timing));
    if (item.arrival_time || item.local_arrival_time) facts.append(row("clock", "Please arrive", clock(item.arrival_time) || item.local_arrival_time || formatDate(item.arrival_time)));
    const who = item.contact.who_contacts_whom;
    if (who) facts.append(row("phone", "How it happens", who));
    const arranger = arrangerText(item);
    if (options.featured && arranger && arranger !== who && !options.responsibilityShown && !options.context?.toLowerCase().includes(arranger.toLowerCase())) facts.append(row("info", "Who is arranging this", arranger));
    if (item.contact.modality_note) facts.append(row("info", "To be confirmed", item.contact.modality_note));
    if (item.location && !/^telephone\s*$/i.test(item.location)) facts.append(row("pin", "Where", item.location));
    else if (item.contact?.mode === "in_person") facts.append(row("pin", "Where", "The care record does not include a location."));
    if (options.home && facts.childNodes.length) card.append(facts);
    if (options.featured && options.context && options.context !== who) card.append(node("p", "patient-next-context", options.context));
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
    if (activity) {
      const link = navigationButton("View appointment details", activityRoute(activity), options.featured ? "patient-next-details" : "patient-link"); link.append(icon("arrow", 18)); card.append(link);
    }
    if (!options.featured && !options.suppressKnowledge) { const explanation = knowledgeSlot(item, true, null, !primary); if (explanation) card.append(explanation); }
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
  function instructionContext(item, headingTag = null) {
    const lines = list(item.instruction_context?.context_items).map((entry) => entry.patient_text).filter(Boolean);
    if (!lines.length) return null;
    const section = headingTag ? node("section", "patient-instruction-safety") : drawerSection("Safety and when to ask for help");
    if (headingTag) section.append(node(headingTag, "", "Safety and when to ask for help"));
    section.append(listText(lines));
    return section;
  }
  function actionList(items, title, className = "", limit = 3, options = {}) {
    if (!list(items).length) return null;
    const section = node("section", `patient-section ${className}`);
    if (options.heading !== false) section.append(node(options.headingTag || "h3", "", title));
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
      article.append(node(options.itemHeadingTag || "h4", "", item.patient_title || item.title || "Care instruction"));
      const responsibility = responsibleFor(item, options); if (responsibility) article.append(responsibility);
      if (!options.suppressUncertainty && hasUncertainPatientInstructions(item)) {
        article.append(node("p", "patient-section-intro", "The record does not make clear when these instructions apply. Ask your care team if you are unsure."));
      }
      const text = item.patient_text || item.detail || item.text;
      if (item.medicine_summary) article.append(medicineInstructions(item));
      else if (list(item.instruction_lines).length) article.append(listText(item.instruction_lines));
      else if (text && text !== item.patient_title) article.append(node("p", "patient-body", text));
      if (options.showInstructionContext) {
        const safety = instructionContext(item, "h4");
        if (safety) article.append(safety);
      }
      if (item.needs_medication_confirmation) {
        const contact = node("div", "patient-inline-contact");
        contact.dataset.inlineContact = "true";
        contact.dataset.activityId = activity?.id || item.activity_id || "";
        contact.dataset.message = "Need to check which medicine or dose to use?";
        article.append(contact);
      }
      const timing = item.hide_activity_time ? "" : timeLabel(item);
      if (timing) article.append(node("p", "patient-task-time", timing));
      if (activity) article.append(navigationButton("Read full instructions", {type:"action", identity:itemIdentity(raw)}));
      const support = options.suppressKnowledge ? null : knowledgeSlot(item, true, null, true);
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
  function currentInformationGaps(summary, field = "current_information_gaps", title = "Details to check for your current care", options = {}) {
    const gaps = list(summary[field]);
    if (!gaps.length) return null;
    const section = node("section", "patient-section patient-current-gaps");
    section.append(node(options.headingTag || "h3", "", title));
    gaps.forEach((gap) => {
      const article = node("article", "patient-task");
      article.append(node(options.itemHeadingTag || "h4", "", gap.question_context?.instruction_title || gap.patient_title || "Care details need checking"));
      if (gap.patient_text) article.append(node("p", "patient-body", gap.patient_text));
      if (gap.question_context) {
        article.dataset.medicationGapId = gap.question_context.gap_id;
        if (gap.question_context.recorded_at) article.append(node("p", "patient-recorded-date", `Recorded: ${formatDate(gap.question_context.recorded_at)}`));
        const contact = node("div", "patient-inline-contact");
        contact.dataset.medicationContact = gap.question_context.gap_id; article.append(contact);
      }
      const relatedIds = [...new Set([gap.activity_id, ...list(gap.related_current_activity_ids)].filter(Boolean))];
      relatedIds.forEach((id) => {
        const activity = findActivity(id);
        if (activity) article.append(navigationButton(relatedIds.length === 1 ? "View the related care details" : display(activity).patient_title || activity.title || "Related care details", activityRoute(activity)));
      });
      section.append(article);
    });
    return section;
  }
  function distinctCareItems(items) {
    const groups = new Map();
    list(items).forEach((item) => {
      const key = JSON.stringify(itemIdentity(item));
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(item);
    });
    return [...groups.values()].flatMap((group) => {
      const single = uniqueItem(group, itemIdentity(group[0]));
      // 身份相同但内容有冲突时保留，不能用活动编号吞掉另一条事实。
      return single ? [single] : [...new Map(group.map((item) => [JSON.stringify(stableContent(item)), item])).values()];
    });
  }
  // Learn 页按团队 Figma：只放两张入口卡——医护给的护理说明、一般健康知识；
  // 用户 2026-12-07 要求保持设计稿的简洁，点卡片进入各自的独立页面，内容本身不删减。
  function learnCard(title, meta, page, iconName) {
    const link = node("a", "patient-learn-card"); link.dataset.patientPage = page;
    link.href = patientPageHref(page);
    const copy = node("span", "patient-learn-card-copy");
    copy.append(node("strong", "", title), node("span", "", meta));
    link.append(icon(iconName, 22), copy, icon("chevron", 20));
    return link;
  }
  function renderLearnIntro(hasGeneral) {
    const intro = node("div", "patient-learn-intro");
    intro.append(node("p", "patient-learn-subtitle", "For your current care pathway"));
    const events = publishedPatientEvents() || [];
    // 卡片日期跟点进去的页面一致：取页面实际列出的说明（最近的居家护理说明、现行用药说明）中最晚的一步；
    // 不能取任意带待办的步骤，否则还没发生的预约（比如回访电话的准备事项）会把日期带到未来。
    const shown = [events.findLast((event) => homeCareStep(event)), ...currentMedicineEvents(events)].filter(Boolean);
    const latest = shown.sort((a, b) => events.indexOf(a) - events.indexOf(b))[shown.length - 1];
    const when = latest ? patientEventTime(latest).replace(/^[A-Za-z]+day /, "").replace(/ at .*$/, "") : "";
    intro.append(learnCard("Your care instructions", when && when !== "Date and time not recorded" ? `From your care team · ${when}` : "From your care team",
      "learn-instructions", "report"));
    if (hasGeneral) intro.append(learnCard(learnGeneralTitle(), "General information", "learn-general", "info"));
    return intro;
  }
  // 设计稿第二张卡写 “About influenza”：取知识库里与这次照护关联、标为 condition 的条目的主题名；
  // 没有或不止一个时仍写 “About your condition”，不猜。
  function learnGeneralTitle() {
    const ids = [...new Set(activeActivities().flatMap((activity) => explanationIds(activity)))];
    const names = [...new Set(knowledgeEntries(ids, "patient")
      .filter((entry) => list(entry.topicTags).includes("condition"))
      .map((entry) => list(entry.topicTags).find((tag) => tag !== "condition"))
      .filter((tag) => /^[a-z][a-z0-9_]*$/.test(tag || "")))];
    return names.length === 1 ? `About ${names[0].replace(/_/g, " ")}` : "About your condition";
  }
  // 设计稿 “Home care instructions”：取医护最近一次给出居家护理说明的那一步（不含预约、消息、用药说明），
  // 先写这一步的说明，再列要做的事；以 “If …” 开头的情况说明和记录里的条件性说明放进 “When to seek help”。
  // 句子原样显示，只按开头分组；用药说明、待核对的说明仍在下面原有的分区里。
  // 设计稿的“何时求助”：几条“Contact your health centre if …”合成一句引导加列表；112、116117 等其它求助句各成一段，号码加粗。
  function seekHelpNodes(help, textClass, listClass) {
    const lead = /^Contact (?:your|the) health cent(?:re|er) if (.+)$/i;
    const grouped = help.filter((text) => lead.test(text));
    const rest = grouped.length > 1 ? help.filter((text) => !lead.test(text)) : help;
    const nodes = [];
    if (grouped.length > 1) {
      const ul = node("ul", listClass);
      grouped.forEach((text) => { const tail = text.match(lead)[1]; ul.append(node("li", "", tail.charAt(0).toUpperCase() + tail.slice(1))); });
      nodes.push(node("p", textClass, "Contact your health centre if:"), ul);
    }
    rest.forEach((text) => {
      const p = node("p", textClass);
      text.split(/\b(112|116117)\b/).forEach((part, index) => p.append(index % 2 ? node("strong", "", part) : document.createTextNode(part)));
      nodes.push(p);
    });
    return nodes;
  }
  // 求助句：条件句、“联系/请求回电/拨打 … if …”，以及任何提到拨打 112 / 116117 的句子（AI 可能把它写成 “For severe …, call 112.”）。
  const SEEK_HELP_TEXT = /^\s*(?:If\b|In case of\b|(?:Contact|Request|Call|Phone|Seek|Ask for)\b.*\bif\b|For (?:urgent|a life-threatening)\b|Call (?:112|116117)\b)|\bcall (?:112|116117)\b/i;
  // 预约步骤里只有通用的求助句（联系卫生中心、请求回电、112、116117）属于整个护理计划；
  // “没接到电话就……”这类只管这次预约的句子留在预约详情。
  const GENERAL_SEEK_HELP_TEXT = /^\s*(?:(?:Contact|Request|Call|Phone|Seek|Ask for)\b.*\bif\b|In case of\b|Call (?:112|116117)\b)|\bcall (?:112|116117)\b/i;
  function careActionTexts(event) {
    return patientEventItems(event, "actions").map((item) => textValue(item.text).trim()).filter(Boolean);
  }
  // 居家护理说明步骤：不是预约、消息或用药，说明仍有效，且至少有一条不是“何时求助”的护理要点。
  // 首页“现在”卡、它的按钮、详情页的小标签和 Learn 的护理说明都用这一个判断。
  function homeCareStep(event) {
    return Boolean(event) && !["appointment", "message", "medication"].includes(event.kind) && !event.instruction_ended_at
      && careActionTexts(event).some((text) => !SEEK_HELP_TEXT.test(text));
  }
  // 一个护理步骤的说明内容：开头用这一步审核过的概述，要点是它自己的护理句；
  // “何时求助”取它及其后各步的原句；都没有时才用摘要里的条件性说明，避免同一句换个说法出现两次。
  function homeCareParts(events, source, summary) {
    const index = events.indexOf(source);
    const home = careActionTexts(source).filter((text) => !SEEK_HELP_TEXT.test(text));
    let help = events.slice(Math.max(index, 0))
      .filter((event) => !["message", "medication"].includes(event.kind) && !event.instruction_ended_at)
      .flatMap((event) => careActionTexts(event).filter((text) => (event.kind === "appointment" ? GENERAL_SEEK_HELP_TEXT : SEEK_HELP_TEXT).test(text)));
    if (!help.length) help = list(summary?.sections?.conditional).flatMap((raw) => {
      const item = display(raw);
      return list(item.texts).length ? list(item.texts) : [item.patient_text || item.text];
    }).map((text) => textValue(text).trim()).filter(Boolean);
    return {intro:textValue(source.summary?.text).trim(), home, help:[...new Set(help)], medicines:currentMedicineEvents(events)};
  }
  // 现在仍有效的用药说明步骤（还没过有效期、有要点）。过期的只在 Pathway 和 Earlier care 里。
  function currentMedicineEvents(events) {
    return list(events).filter((event) => event.kind === "medication" && !event.instruction_ended_at
      && !["cancelled", "stopped"].includes(event.status) && careActionTexts(event).length);
  }
  // 用药说明里的用法句（不含“有效时间”那句），原样取自这一步。
  function medicineDoseTexts(event) {
    return patientEventItems(event, "actions").filter((item) => !/^This instruction appl/i.test(textValue(item.text)))
      .map((item) => textValue(item.text).trim()).filter(Boolean);
  }
  // 首页护理卡里的黄框：现行用药说明明确替换了以前的说法时，提示“用药说明已更新”，给出新用法和入口。
  function homeMedicineUpdateBox(events) {
    const event = currentMedicineEvents(events).findLast((item) => list(item.replaces_instructions).length);
    if (!event) return null;
    const box = node("div", "patient-change-box patient-home-medicine-update"); box.setAttribute("role", "note");
    box.append(node("p", "patient-change-title", "Medicine instructions updated"));
    const dose = medicineDoseTexts(event)[0];
    if (dose) box.append(node("p", "patient-change-text", dose));
    const link = patientEventPageLink("View medicine instructions", event, "home", "patient-link patient-change-link");
    box.append(link);
    return box;
  }
  // 设计稿 “Home care instructions” 的正文：概述一段，要点列表，再是 “When to seek help”。句子原样显示，只按开头分组。
  function appendHomeCareParts(parent, parts) {
    if (parts.intro) parent.append(node("p", "patient-home-care-text", parts.intro));
    if (parts.home.length) {
      if (parts.home.length > 1) parent.append(node("p", "patient-home-care-text", "Here are some instructions to help you recover:"));
      const ul = node("ul", "patient-home-care-list");
      parts.home.forEach((text) => ul.append(node("li", "", text)));
      parent.append(ul);
    }
    // 现行用药说明：有效时间和用法句原样列出，放在“何时求助”之前。
    list(parts.medicines).forEach((event, index) => {
      if (!index) parent.append(node("h2", "", "Medicines"));
      if (textValue(event.summary?.text)) parent.append(node("p", "patient-home-care-text", textValue(event.summary.text)));
      const ul = node("ul", "patient-home-care-list");
      careActionTexts(event).forEach((text) => ul.append(node("li", "", text)));
      parent.append(ul);
    });
    if (parts.help.length) {
      parent.append(node("h2", "", "When to seek help"), ...seekHelpNodes(parts.help, "patient-home-care-text", "patient-home-care-list"));
    }
  }
  function renderHomeCareProse(summary) {
    const events = publishedPatientEvents() || [];
    // 来源步骤：最近一个居家护理说明步骤。
    const source = events.findLast((event) => homeCareStep(event));
    if (!source) return null;
    const section = node("section", "patient-home-care");
    section.append(node("h2", "", "Home care instructions"));
    appendHomeCareParts(section, homeCareParts(events, source, summary));
    const when = patientEventTime(source).replace(/^[A-Za-z]+day /, "").replace(/ at .*$/, "");
    section.append(node("p", "patient-home-care-source", `From: ${source.title || "your care team"} · ${when}`));
    return section;
  }
  function renderLearnGeneral() {
    const ids = [...new Set(activeActivities().flatMap((activity) => explanationIds(activity)))];
    if (!ids.length) return null;
    const slot = knowledgeSlot({explanation_ids:ids}, false, null, false, true);
    if (!slot) return null;
    const section = node("section", "patient-learn-general"); section.id = "learn-general";
    section.append(slot);
    return section;
  }
  function renderCarePage(summary) {
    const page = node("div", "patient-care-content");
    const home = summary.home || {};
    const actions = Object.hasOwn(home, "actions") ? list(home.actions)
      : Object.hasOwn(summary, "today") ? list(summary.today) : list(summary.sections?.now);
    const current = [], conditional = [], later = [], uncertain = [];
    distinctCareItems([...actions, ...list(summary.sections?.ongoing), ...list(summary.sections?.conditional),
      ...list(summary.upcoming_instructions)]).forEach((raw) => {
      const item = display(raw), scope = item.applicability?.state;
      if (["ended", "replaced"].includes(scope) || ["stopped", "cancelled", "refuted"].includes(item.status)) return;
      // 分区和原始conditional是旧展示信息，不能覆盖当前适用判断。
      if (["unknown", "uncertain"].includes(scope) || item.needs_medication_confirmation
        || (!scope && (Object.hasOwn(item, "applicability") || item.conditional || item.status === "conditional"))) uncertain.push(raw);
      else if (scope === "upcoming" || scope === "future") later.push(raw);
      else if (scope === "conditional") conditional.push(raw);
      else current.push(raw);
    });
    const medicines = current.filter((raw) => {
      const item = display(raw);
      return item.medicine_summary || (item.activity_type || findActivity(item.activity_id)?.activity_type) === "medication";
    });
    const care = current.filter((item) => !medicines.includes(item));
    const complete = home.kind === "complete" && !current.length;
    if (complete) {
      const note = node("div", "patient-care-intro patient-care-ended");
      note.append(node("p", "patient-body", home.headline || "This care episode is complete."));
      if (home.description) note.append(node("p", "patient-section-intro", home.description));
      page.append(note);
    }
    const blocks = [];
    const add = (panel, id, label) => { if (panel) { panel.id = id; blocks.push({panel, id, label}); } };
    const gapList = distinctCareItems([...list(summary.current_information_gaps), ...list(summary.unresolved_information_gaps)]);
    const check = currentInformationGaps({...summary, current_information_gaps:gapList}, "current_information_gaps", "Instructions to check", {headingTag:"h2", itemHeadingTag:"h3"});
    const unclear = actionList(uncertain, "Instructions to check", "", Infinity, {
      heading:!check, headingTag:"h2", itemHeadingTag:"h3", responsibilityLabel:"Check with your care team", showInstructionContext:true,
      intro:"The record does not confirm when these instructions apply. Ask your care team if you are unsure.",
    });
    if (check && unclear) check.append(...unclear.childNodes);
    add(check || unclear, "care-check", "Instructions to check");
    const corrected = home.kind === "corrected";
    const currentOptions = {headingTag:"h2", itemHeadingTag:"h3", showInstructionContext:true,
      ...(corrected ? {intro:"These instructions were recorded before the report was corrected. No newer care decision is recorded yet.", responsibilityLabel:"Earlier recorded plan"} : {})};
    add(actionList(medicines, "Current medicines", "patient-care-medicines", Infinity, currentOptions), "care-medicines", "Current medicines");
    add(actionList(care, "Current care", "patient-care-instructions", Infinity, currentOptions), "care-instructions", "Current care");
    if (!current.length && !complete) {
      page.append(node("p", "patient-detail-note patient-care-empty", "No routine care instructions are listed here for now. Follow any instructions your care team has already given you. Ask them if you are unsure; an empty list does not mean you should stop treatment."));
    }
    const conditions = distinctCareItems(conditional);
    if (conditions.length) {
      const section = node("section", "patient-care-conditions");
      section.append(node("h2", "", "Only in these situations"), node("p", "patient-section-intro", "These are conditional instructions, not tasks to do now. Read the situation described before using one."));
      conditions.forEach((raw) => {
        const item = display(raw);
        const body = node("div", "patient-conditional-details");
        if (item.medicine_summary) body.append(medicineInstructions(item));
        else if (list(item.instruction_lines).length && item.instruction_lines.join(" ") !== item.patient_text) body.append(listText(item.instruction_lines));
        const safety = instructionContext(item, "h4"); if (safety) body.append(safety);
        if (item.clinical_time) body.append(node("p", "patient-recorded-date", `Recorded: ${formatDate(item.clinical_time)}`));
        if (findActivity(item.activity_id)) body.append(navigationButton("Read full instructions", {type:"action", identity:itemIdentity(raw)}));
        const support = knowledgeSlot(item, true, null, true); if (support) body.append(support);
        const details = rememberedDetails(`care-condition-${JSON.stringify(itemIdentity(raw))}`, "", body, "patient-more patient-care-condition");
        const heading = details.querySelector("summary");
        heading.append(node("h3", "", item.patient_title || item.title || "Conditional care instruction"));
        if (item.patient_text) heading.append(node("span", "patient-condition-summary", item.patient_text));
        heading.append(node("span", "patient-condition-open", "Full instructions and care record"));
        section.append(details);
      });
      add(section, "care-conditions", "Only in these situations");
    }
    add(actionList(distinctCareItems(later), "Instructions for later", "", Infinity, {
      headingTag:"h2", itemHeadingTag:"h3", intro:"These instructions have not started yet. Use them only at the time and in the situation shown.",
      responsibilityLabel:"Starts later", suppressUncertainty:true, showInstructionContext:true,
    }), "care-later", "Instructions for later");
    if (blocks.length > 3 || current.length > 4) {
      const nav = node("nav", "patient-care-jump"); nav.setAttribute("aria-label", "On this care page");
      blocks.forEach(({id, label}) => { const link = node("a", "patient-link", label); link.href = `#${id}`; nav.append(link); });
      page.append(nav);
    }
    blocks.forEach(({panel}) => page.append(panel));
    const earlier = node("section", "patient-care-earlier");
    earlier.append(node("h2", "", "Earlier care"), node("p", "patient-section-intro", "Earlier care, instructions that have ended and original records are in your care history."), pageLink("View care history", "history"));
    page.append(earlier);
    const links = node("div", "patient-page-links patient-care-related");
    links.append(pageLink("Test reports", "reports"), pageLink("Health profile", "profile"), pageLink("Ask your care team", "contact"));
    page.append(links);
    return page;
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
      const ended = node("div");
      ended.append(node("p", "patient-section-intro", "These earlier instructions have ended or been replaced. They are kept here for your history, not as tasks to do now."));
      endedInstructions.forEach((item) => {
        const entry = node("div", "patient-original-record-group");
        entry.append(node("h4", "", item.patient_title || "Earlier care instruction"));
        const replaced = item.applicability?.reason === "recorded_instruction_replaced";
        if (replaced) entry.append(node("p", "patient-record-context", "Replaced by a later instruction. Use the later instruction instead of this earlier note."));
        if (item.applicability?.resolved_at) {
          entry.append(node("p", "patient-recorded-date", `${replaced ? "Replacement recorded" : "Ended"}: ${formatDate(item.applicability.resolved_at)}`));
        }
        if (item.patient_text) entry.append(node("p", "patient-body", item.patient_text));
        const activity = findActivity(item.activity_id);
        if (activity) entry.append(navigationButton("Read earlier instructions", {type:"action", identity:itemIdentity(item)}));
        ended.append(entry);
      });
      section.append(rememberedDetails("ended-instructions", `Past instructions that have ended (${endedInstructions.length})`, ended, "patient-more patient-history-topic"));
    }
    if (groups.length) {
      const earlier = node("div");
      const intro = node("p", "patient-section-intro", "These notes are from earlier visits. The record does not say if they still apply. Your current plan is above. Ask your care team before acting on one.");
      let earlierCount = 0;
      groups.forEach((group) => {
        const contents = actionList(list(group.items), group.patient_title || "Recorded instructions", "", Infinity, {heading:false, suppressUncertainty:true});
        if (!contents) return;
        earlierCount += list(group.items).length;
        const contact = inlineQuestion(group.contact_activity_id, "");
        if (contact) contents.append(contact);
        const details = rememberedDetails(`information-${entityKey(group)}`, "", contents, "patient-more patient-information-topic");
        const heading = details.querySelector("summary");
        heading.append(node("strong", "", group.patient_title || "Recorded instructions"));
        if (group.recorded_at) heading.append(node("span", "patient-recorded-date", `${group.recorded_time_label || "Recorded"}: ${formatDate(group.recorded_at)}`));
        earlier.append(details);
      });
      if (earlierCount) {
        earlier.prepend(intro);
        section.append(rememberedDetails("earlier-care-notes", `Earlier care notes (${earlierCount})`, earlier, "patient-more patient-history-topic"));
      }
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
  function careTeamClosureFor(activity) {
    if (!activity?.id || activity.status !== "stopped") return null;
    const closures = list(state.view?.tracks).flatMap((track) => list(track.activities)).filter((candidate) =>
      candidate.id !== activity.id && list(candidate.relationships).some((relation) =>
        relation.relation === "closes-plan" && relation.activity_id === activity.id));
    return closures.length === 1 ? closures[0] : null;
  }
  function careTeamClosureNotice(activity) {
    const closure = careTeamClosureFor(activity);
    if (!closure) return null;
    const endedAt = closure.clinical_time || closure.clinical_date;
    return `This care plan ended${endedAt ? ` on ${formatDate(endedAt)}` : ""}. It is kept here for your history, not as a task to do now.`;
  }
  function careTeamEventClosureNotice(context, byId) {
    if (!context?.only || !context.records.length) return null;
    const notices = context.records.map((record) => careTeamClosureNotice(byId.get(record.activity_id)));
    if (notices.some((notice) => !notice)) return null;
    return new Set(notices).size === 1 ? notices[0] : null;
  }
  function earlierCareTeamPlan(record, activity, fact) {
    return careTeamRole(record, activity, fact) === "care_team_plan"
      && activity?.instruction_applicability?.[fact.fact_id]?.state === "ended";
  }
  function careTeamState(activity, factIds = null) {
    const records = careTeamRecordsFor(activity, factIds);
    if (!records.length) return null;
    const ids = factIds === null ? list(activity.facts).map((fact) => fact.fact_id) : factIds;
    const covered = new Set(records.flatMap((record) => record.fact_ids));
    if (ids.some((id) => !covered.has(id))) return "Care record";
    const roles = new Set(records.flatMap((record) => list(activity.facts).filter((fact) => record.fact_ids.includes(fact.fact_id)).map((fact) => careTeamRole(record, activity, fact))));
    const selected = list(activity.facts).filter((fact) => ids.includes(fact.fact_id));
    const earlier = selected.length > 0 && selected.every((fact) => records.some((record) => record.fact_ids.includes(fact.fact_id) && earlierCareTeamPlan(record, activity, fact)));
    const endedImplementation = roles.size === 1 && roles.has("implementation_receipt") && careTeamClosureFor(activity);
    return endedImplementation ? "Earlier care-team record"
      : roles.size === 1 && roles.has("implementation_receipt") ? "Implementation recorded"
        : roles.size === 1 && roles.has("care_team_plan") ? earlier ? "Earlier care-team plan" : "Care-team plan recorded" : "Care record";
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
      entry.append(navigationButton(record.patient_title || record.title || "Care-team record", careTeamRoute(exact)));
      entry.append(node("span", "patient-status", careTeamState(activity, exact.fact_ids) || "Care record"));
      const dates = careTeamRecordedDates(exact, activity);
      if (dates.length) entry.append(node("p", "patient-recorded-date", `Recorded: ${dates.map((date) => formatDate(date)).join(" · ")}`));
      contents.append(entry);
    });
    return contents.children.length > 1 ? rememberedDetails("care-team-records", "Care records from your team", contents) : null;
  }
  function renderCareTeamRecord(record, trigger, options = {}) {
    const activity = findActivity(record.activity_id);
    const included = new Set(list(record.fact_ids));
    const facts = list(activity?.facts).filter((fact) => included.has(fact.fact_id));
    showDrawer(record.patient_title || record.title || "Care-team record", "Care records from your team", trigger);
    const body = elements["drawer-body"];
    if (options.back && detailFrames.length < 2) body.append(button("Back to care details", options.back, "patient-link patient-back"));
    body.append(node("span", "patient-status", careTeamState(activity, record.fact_ids) || "Care record"));
    const closureNotice = careTeamClosureNotice(activity);
    if (closureNotice) body.append(node("p", "patient-detail-note", closureNotice));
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
      const key = JSON.stringify([role, earlierCareTeamPlan(record, activity, fact)]);
      if (!byRole.has(key)) byRole.set(key, []); byRole.get(key).push(fact);
    });
    byRole.forEach((rows, key) => {
      const [role, earlier] = JSON.parse(key);
      const section = drawerSection(earlier ? "Earlier care-team plan" : role === "implementation_receipt" ? "Recorded implementation" : role === "care_team_plan" ? "Recorded care-team plan" : "What your care team recorded");
      if (earlier) {
        const notes = [...new Set(rows.map((fact) => activity?.instruction_applicability?.[fact.fact_id]?.history_note).filter(Boolean))];
        if (!notes.length) notes.push("This earlier plan is kept as a record. It is no longer a current task.");
        notes.forEach((note) => section.append(node("p", "patient-record-context", note)));
      }
      rows.forEach((fact) => section.append(node("p", "patient-body", activity?.patient_display?.fact_copy?.[fact.fact_id] || fact.patient_text || fact.text)));
      body.append(section);
    });
    const words = languageHelp(activity, facts); if (words) body.append(words);
    if (!facts.length) body.append(node("p", "patient-body", "This care record is not available here right now. Your other published care information remains available."));
    const sourceKeys = [...new Set([...list(record.source_keys), ...otherFacts.map((fact) => fact.source_key)].filter(Boolean))];
    body.append(sourceDisclosure(sourceKeys, () => openCareTeamRecord(record, null, options)));
    if (activity && contactServiceFor(activity)) body.append(contactButton("Ask your care team about this record", activity));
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
  function reportMetadata(result) {
    const meta = node("div", "patient-report-meta");
    const title = result.patient_title || result.title;
    if (result.source_label && result.source_label !== title) meta.append(node("p", "patient-result-source", result.source_label));
    if (result.report_time || result.clinical_time) meta.append(node("p", "patient-completed-date", `${result.report_time_label || "Recorded"}: ${formatDate(result.report_time || result.clinical_time)}`));
    if (result.corrected_at) meta.append(node("p", "patient-completed-date", `${result.correction_kind === "amendment" ? "Updated" : "Corrected"}: ${formatDate(result.corrected_at)}`));
    if (result.status === "reported") meta.append(node("span", "patient-status", result.status_label || "Result recorded"));
    return meta;
  }
  function resultCard(result, prominent = false) {
    const card = node("section", `patient-result${prominent ? " patient-result-prominent" : ""}`);
    const head = node("div", "patient-result-heading");
    const mark = node("span", "patient-result-icon"); mark.append(icon("report"));
    const title = node("div");
    title.append(node("p", "patient-result-kind", result.source_kind === "formal_report" ? "Test report" : "Result in a care record"), node("h3", "", result.patient_title || result.title || "Your test result"));
    head.append(mark, title);
    card.append(head);
    card.append(reportMetadata(result));
    if (result.corrected) card.append(node("p", "patient-report-card-notice", result.correction_kind === "amendment" ? "Updated report — current result below" : "Corrected report — current result below"));
    // Lead with the checked plain-language summary. The report's technical
    // lines remain available in the details drawer, where they cannot be
    // mistaken for a second result.
    if (result.patient_text) card.append(node("p", "patient-body patient-result-copy", result.patient_text));
    const review = resultReviewText(result);
    if (review) {
      const recorded = node("div", "patient-result-review");
      recorded.append(node("p", "patient-result-review-label", "Review and explanation"), node("p", "", review)); card.append(recorded);
    }
    const words = compactLanguageHelp(result, `result-${entityKey(result)}`,
      [result.patient_title || result.title, result.patient_text, review]);
    if (words) card.append(words);
    const b = navigationButton("View result", reportRoute(result), prominent ? "patient-primary" : "patient-link"); b.append(icon("arrow", 18)); card.append(b);
    return card;
  }
  function reportItems(summary) {
    const results = list(summary?.results);
    return results.filter((result, index) => !result.report_id
      || results.findIndex((other) => other.report_id === result.report_id
        && other.report_revision === result.report_revision) === index);
  }
  function reportDirectoryDate(result) {
    const value = result.report_time || result.clinical_time;
    if (!value) return {key:"", label:"Date not available", date:"Date not recorded"};
    const parts = patientTimeParts(value);
    // Use the Finland calendar day for instants at UTC month boundaries.
    // Month/year-only records retain their precision; no day is invented.
    const key = parts.day ? parts.day.slice(0, 7)
      : parts.date !== "Date and time need checking" && /^\d{4}(?:-\d{2})?$/.test(String(value)) ? String(value) : "";
    return {key, label:key ? formatDate(key) : "Date not available", date:formatDate(value)};
  }
  function reportDirectoryEntry(result) {
    const entry = node("li", "patient-report-entry");
    const title = result.patient_title || result.title || "Your test result";
    const kind = result.source_kind === "formal_report" ? "Test report" : "Result in a care record";
    const when = reportDirectoryDate(result);
    const body = node("div", "patient-report-entry-body");
    body.append(node("h3", "", title));
    const meta = node("div", "patient-report-entry-meta");
    meta.append(node("p", "patient-result-kind", kind));
    if (result.source_label && result.source_label !== title && result.source_label !== kind && result.source_label !== "Care record") {
      meta.append(node("p", "patient-result-source", result.source_label));
    }
    meta.append(node("p", "patient-completed-date", `${result.report_time_label || "Recorded"}: ${when.date}`));
    body.append(meta);
    if (result.corrected) body.append(node("p", "patient-report-card-notice", result.correction_kind === "amendment" ? "Updated report — current result below" : "Corrected report — current result below"));
    if (result.corrected_at) body.append(node("p", "patient-completed-date", `${result.correction_kind === "amendment" ? "Updated" : "Corrected"}: ${formatDate(result.corrected_at)}`));
    if (result.patient_text) body.append(node("p", "patient-result-copy", result.patient_text));
    const open = navigationButton("View result and explanation", reportRoute(result), "patient-link patient-report-entry-link");
    open.setAttribute("aria-label", `View result and explanation: ${title}. ${kind}. ${result.report_time_label || "Recorded"}: ${when.date}`);
    open.append(icon("arrow", 18));
    entry.append(body, open);
    return entry;
  }
  function renderReportsPage(summary) {
    const section = node("section", "patient-reports-page");
    const items = reportItems(summary);
    if (!items.length) {
      section.append(emptyState("No test reports have been shared", "A report will appear here when your care team publishes it. This does not mean that no test was done."));
      return section;
    }
    const groups = new Map();
    items.forEach((result) => {
      const {key, label} = reportDirectoryDate(result);
      if (!groups.has(key)) groups.set(key, {key, label, items:[]});
      groups.get(key).items.push(result);
    });
    [...groups.values()].sort((a, b) => b.key.localeCompare(a.key)).forEach((group) => {
      const month = node("section", "patient-report-month");
      month.append(node("h2", "", group.label));
      const entries = node("ul", "patient-report-directory");
      group.items.forEach((result) => entries.append(reportDirectoryEntry(result)));
      month.append(entries);
      section.append(month);
    });
    return section;
  }
  function appointmentItems(summary) {
    const recordedArrangements = [summary.next_arrangement, ...list(summary.arrangements)].filter(Boolean);
    const recordedIds = new Set(recordedArrangements.map((item) => item.activity_id).filter(Boolean));
    const candidates = [
      ...activeActivities(),
      ...recordedArrangements,
      ...list(summary.sections?.scheduled),
    ];
    const byActivity = new Map();
    candidates.forEach((raw) => {
      const activity = raw?.facts ? raw : findActivity(raw?.activity_id);
      const item = display(raw);
      const context = item.arrangement_context;
      const type = item.activity_type || activity?.activity_type;
      const sourceText = [...list(item.facts_text), item.patient_title, item.patient_text].join(" ").toLowerCase();
      const negative = /no (further )?(appointment|booking)|no appointment|not arranged|without an appointment/.test(sourceText);
      const appointmentSignal = /appointment|visit|review|follow-up|follow up|clinic|call|booking|contact/.test(sourceText);
      const formalType = ["contact", "test", "administrative"].includes(type);
      const formalArrangement = Boolean(context) && (formalType || Boolean(item.contact?.mode) || Boolean(item.scheduled_start));
      if (!item.activity_id || !context || !formalArrangement) return;
      if (!recordedIds.has(item.activity_id) && (negative || !appointmentSignal)) return;
      if (item.schedule_role === "care_note_date") return;
      const previous = byActivity.get(item.activity_id);
      const isCurrent = context.is_current_arrangement === true;
      if (!previous || (isCurrent && previous.arrangement_context?.is_current_arrangement !== true)) byActivity.set(item.activity_id, item);
    });
    // “No further appointment is arranged”是关于预约的说明，不是一个预约。
    const negativeOnly = (item) => {
      const activity = findActivity(item.activity_id);
      const appointmentFacts = list(activity?.facts).filter((fact) => fact.fact_type === "appointment");
      return appointmentFacts.length > 0 && appointmentFacts.every((fact) => /^\s*no\b/i.test(textValue(fact.text)));
    };
    const values = [...byActivity.values()].filter((item) => !negativeOnly(item));
    // 日期已经早于这一版内容的预约不再算“即将到来”（例如导入的去年复诊），归入以前，标“以前的计划”。
    const asOfDay = textValue(state.view?.as_of).slice(0, 10);
    const pastDated = (item) => {
      const day = textValue(item.scheduled_start).slice(0, 10);
      return Boolean(asOfDay && /^\d{4}-\d{2}-\d{2}$/.test(day) && day < asOfDay);
    };
    values.forEach((item) => {
      if (item.arrangement_context?.is_current_arrangement === true && pastDated(item)) {
        item.arrangement_context = {...item.arrangement_context, is_current_arrangement:false, status_label:"Earlier plan", state:"past_plan"};
      }
    });
    const current = values.filter((item) => item.arrangement_context?.is_current_arrangement === true);
    const history = values.filter((item) => item.arrangement_context?.is_current_arrangement !== true);
    const order = (left, right) => String(left.scheduled_start || "9999").localeCompare(String(right.scheduled_start || "9999"));
    current.sort(order);
    history.sort((left, right) => String(right.scheduled_start || "0000").localeCompare(String(left.scheduled_start || "0000")));
    return {current, history};
  }
  function appointmentStatus(item) {
    const context = item.arrangement_context || {};
    return {
      label: context.status_label || (context.is_current_arrangement ? "Planned" : "Recorded"),
      tone: context.state === "completed" ? "complete" : context.state === "scheduled" ? "planned" : context.state === "cancelled" ? "stopped" : "active",
    };
  }
  function renderAppointmentList(items) {
    const listNode = node("div", "patient-appointment-list");
    items.forEach((item) => {
      const status = appointmentStatus(item);
      listNode.append(appointmentCard(item, "", false, {
        statusLabel: status.label,
        statusTone: status.tone,
        compactTime: false,
        suppressKnowledge: true,
        suppressInlineContact: true,
      }));
    });
    return listNode;
  }
  function renderAppointmentsPage(summary) {
    const section = node("section", "patient-appointments-page");
    // 页标题已是 Appointments，正文直接从说明开始，不再重复同义大标题。
    section.append(node("p", "patient-section-intro", "Appointments and calls that have been booked for you."));
    const groups = appointmentItems(summary);
    if (groups.current.length) {
      const current = node("section", "patient-appointment-group");
      current.append(node("h2", "", "Upcoming or being arranged"),
        node("p", "patient-section-intro", "Planned now. If only a month is known, or no time is set yet, that is how it is shown."),
        renderAppointmentList(groups.current));
      section.append(current);
    } else {
      section.append(emptyState("No appointment is currently recorded", "Your care record does not include a future appointment at the moment. This does not mean you should stop following your care instructions."));
    }
    if (groups.history.length) {
      const history = node("section", "patient-appointment-group patient-appointment-history");
      history.append(node("h2", "", "Previous appointments and calls"),
        node("p", "patient-section-intro", "These appointments or calls are kept as part of your care history. They are not new tasks for you."),
        renderAppointmentList(groups.history));
      section.append(history);
    }
    const noteDates = list(summary.care_note_dates).filter((item) => display(item).schedule_role === "care_note_date");
    if (noteDates.length) {
      const notes = node("section", "patient-appointment-notes");
      notes.append(node("h2", "", "Dates mentioned in care notes"),
        node("p", "patient-section-intro", "These dates were mentioned in a care note. They are not shown as confirmed appointments."));
      noteDates.forEach((raw) => {
        const item = display(raw), entry = node("article", "patient-appointment-note");
        entry.append(node("strong", "", item.patient_title || "Date in care note"));
        const when = timeLabel(item); if (when) entry.append(row("calendar", "Recorded date", when));
        if (raw.activity_id) entry.append(navigationButton("Read this care note", {type:"care-note", activityId:raw.activity_id}));
        notes.append(entry);
      });
      section.append(notes);
    }
    return section;
  }
  function renderProfilePage(summary) {
    const section = node("section", "patient-profile-page");
    section.append(node("p", "patient-section-intro", "Health information shared by your care team."));
    const items = list(summary?.profile_items);
    if (!items.length) {
      section.append(emptyState("No health profile information has been shared", "Your care team has not shared a health profile item here yet. This does not mean that a condition, device or allergy is absent from your medical record."));
      return section;
    }
    const groups = new Map([
      ["condition", "Long-term conditions"],
      ["device", "Devices used in your care"],
      ["allergy", "Medication allergies"],
      ["care_relevant_note", "Important for your care"],
    ]);
    const grouped = new Map();
    items.forEach((item) => {
      const key = groups.has(item.category) ? item.category : "care_relevant_note";
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(item);
    });
    grouped.forEach((groupItems, key) => {
      const group = node("section", "patient-profile-group");
      group.append(node("h2", "", groups.get(key)));
      const listNode = node("div", "patient-profile-list");
      groupItems.forEach((item) => {
        const card = node("article", "patient-profile-card");
        const heading = node("div", "patient-profile-card-heading");
        const title = item.title || "Health information";
        // 分组只有一项且标题与分组名相同时，不在紧接的位置重复同一标题。
        const repeatsGroup = groupItems.length === 1 && title.trim().toLowerCase() === groups.get(key).toLowerCase();
        if (!repeatsGroup) heading.append(node("h3", "", title));
        if (item.status_label) heading.append(node("span", "patient-status", item.status_label));
        card.append(heading);
        if (item.patient_text) card.append(node("p", "patient-body", item.patient_text));
        if (item.historical) card.append(node("p", "patient-record-context", "This is kept as a past record and may not describe your current care."));
        if (item.recorded_at) card.append(node("p", "patient-recorded-date", `Recorded: ${formatDate(item.recorded_at)}`));
        if (list(item.source_keys).length) card.append(sourceDisclosure(item.source_keys));
        listNode.append(card);
      });
      group.append(listNode); section.append(group);
    });
    const note = node("p", "patient-detail-note");
    note.append("For your care instructions and medicines, go to ", pageLink("Learn", "care"),
      ". Ask your care team if anything here is unclear or needs updating.");
    section.append(note);
    return section;
  }
  // Profile 目录按团队 Figma 分两组 11 行；没有对应功能的行只展开一句说明，不跳空页面。
  // 图标与团队 Figma 相同，取自 Google Material Symbols Outlined（fonts.google.com/icons，Apache License 2.0），
  // 键名就是 Figma 图层名和图标库里的名字；实心路径，viewBox 0 -960 960 960。
  const profileRowIcons = {
    route: "M247-167q-47-47-47-113v-327q-35-13-57.5-43.5T120-720q0-50 35-85t85-35q50 0 85 35t35 85q0 39-22.5 69.5T280-607v327q0 33 23.5 56.5T360-200q33 0 56.5-23.5T440-280v-400q0-66 47-113t113-47q66 0 113 47t47 113v327q35 13 57.5 43.5T840-240q0 50-35 85t-85 35q-50 0-85-35t-35-85q0-39 22.5-70t57.5-43v-327q0-33-23.5-56.5T600-760q-33 0-56.5 23.5T520-680v400q0 66-47 113t-113 47q-66 0-113-47Zm-7-513q17 0 28.5-11.5T280-720q0-17-11.5-28.5T240-760q-17 0-28.5 11.5T200-720q0 17 11.5 28.5T240-680Zm480 480q17 0 28.5-11.5T760-240q0-17-11.5-28.5T720-280q-17 0-28.5 11.5T680-240q0 17 11.5 28.5T720-200ZM240-720Zm480 480Z",
    calendar_clock: "M200-640h560v-80H200v80Zm0 0v-80 80Zm0 560q-33 0-56.5-23.5T120-160v-560q0-33 23.5-56.5T200-800h40v-80h80v80h320v-80h80v80h40q33 0 56.5 23.5T840-720v227q-19-9-39-15t-41-9v-43H200v400h252q7 22 16.5 42T491-80H200Zm378.5-18.5Q520-157 520-240t58.5-141.5Q637-440 720-440t141.5 58.5Q920-323 920-240T861.5-98.5Q803-40 720-40T578.5-98.5ZM787-145l28-28-75-75v-112h-40v128l87 87Z",
    experiment: "M200-120q-51 0-72.5-45.5T138-250l222-270v-240h-40q-17 0-28.5-11.5T280-800q0-17 11.5-28.5T320-840h320q17 0 28.5 11.5T680-800q0 17-11.5 28.5T640-760h-40v240l222 270q32 39 10.5 84.5T760-120H200Zm80-120h400L544-400H416L280-240Zm-80 40h560L520-492v-268h-80v268L200-200Zm280-280Z",
    health_metrics: "M280-80v-200H80v-400h200v-200h400v200h200v400H680v200H280ZM160-520h200q10 0 19 5t14 13l35 52 54-162q4-12 14.5-20t23.5-8q10 0 19 5t14 13l68 102h179v-80H600v-200H360v200H160v80Zm200 360h240v-200h200v-80H600q-10 0-19-5t-15-13l-34-52-54 162q-4 12-15 20t-24 8q-10 0-19-5t-14-13l-68-102H160v80h200v200Zm120-320Z",
    id_card: "M560-440h200v-80H560v80Zm0-120h200v-80H560v80ZM200-320h320v-22q0-45-44-71.5T360-440q-72 0-116 26.5T200-342v22Zm216.5-183.5Q440-527 440-560t-23.5-56.5Q393-640 360-640t-56.5 23.5Q280-593 280-560t23.5 56.5Q327-480 360-480t56.5-23.5ZM160-160q-33 0-56.5-23.5T80-240v-480q0-33 23.5-56.5T160-800h640q33 0 56.5 23.5T880-720v480q0 33-23.5 56.5T800-160H160Zm0-80h640v-480H160v480Zm0 0v-480 480Z",
    translate: "m476-80 182-480h84L924-80h-84l-43-122H603L560-80h-84ZM160-200l-56-56 202-202q-35-35-63.5-80T190-640h84q20 39 40 68t48 58q33-33 68.5-92.5T484-720H40v-80h280v-80h80v80h280v80H564q-21 72-63 148t-83 116l96 98-30 82-122-125-202 201Zm468-72h144l-72-204-72 204Z",
    settings_accessibility: "M423.5-823.5Q400-847 400-880t23.5-56.5Q447-960 480-960t56.5 23.5Q560-913 560-880t-23.5 56.5Q513-800 480-800t-56.5-23.5ZM360-200v-480q-60-5-122-15t-118-25l20-80q78 21 166 30.5t174 9.5q86 0 174-9.5T820-800l20 80q-56 15-118 25t-122 15v480h-80v-240h-80v240h-80ZM291.5-11.5Q280-23 280-40t11.5-28.5Q303-80 320-80t28.5 11.5Q360-57 360-40t-11.5 28.5Q337 0 320 0t-28.5-11.5Zm160 0Q440-23 440-40t11.5-28.5Q463-80 480-80t28.5 11.5Q520-57 520-40t-11.5 28.5Q497 0 480 0t-28.5-11.5Zm160 0Q600-23 600-40t11.5-28.5Q623-80 640-80t28.5 11.5Q680-57 680-40t-11.5 28.5Q657 0 640 0t-28.5-11.5Z",
    article: "M280-280h280v-80H280v80Zm0-160h400v-80H280v80Zm0-160h400v-80H280v80Zm-80 480q-33 0-56.5-23.5T120-200v-560q0-33 23.5-56.5T200-840h560q33 0 56.5 23.5T840-760v560q0 33-23.5 56.5T760-120H200Zm0-80h560v-560H200v560Zm0-560v560-560Z",
    verified_user: "m438-338 226-226-57-57-169 169-84-84-57 57 141 141Zm42 258q-139-35-229.5-159.5T160-516v-244l320-120 320 120v244q0 152-90.5 276.5T480-80Zm0-84q104-33 172-132t68-220v-189l-240-90-240 90v189q0 121 68 220t172 132Zm0-316Z",
    help: "M513.5-254.5Q528-269 528-290t-14.5-35.5Q499-340 478-340t-35.5 14.5Q428-311 428-290t14.5 35.5Q457-240 478-240t35.5-14.5ZM442-394h74q0-33 7.5-52t42.5-52q26-26 41-49.5t15-56.5q0-56-41-86t-97-30q-57 0-92.5 30T342-618l66 26q5-18 22.5-39t53.5-21q32 0 48 17.5t16 38.5q0 20-12 37.5T506-526q-44 39-54 59t-10 73Zm38 314q-83 0-156-31.5T197-197q-54-54-85.5-127T80-480q0-83 31.5-156T197-763q54-54 127-85.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 83-31.5 156T763-197q-54 54-127 85.5T480-80Zm0-80q134 0 227-93t93-227q0-134-93-227t-227-93q-134 0-227 93t-93 227q0 134 93 227t227 93Zm0-320Z",
    info: "M440-280h80v-240h-80v240Zm68.5-331.5Q520-623 520-640t-11.5-28.5Q497-680 480-680t-28.5 11.5Q440-657 440-640t11.5 28.5Q463-600 480-600t28.5-11.5ZM480-80q-83 0-156-31.5T197-197q-54-54-85.5-127T80-480q0-83 31.5-156T197-763q54-54 127-85.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 83-31.5 156T763-197q-54 54-127 85.5T480-80Zm0-80q134 0 227-93t93-227q0-134-93-227t-227-93q-134 0-227 93t-93 227q0 134 93 227t227 93Zm0-320Z",
  };
  function profileRowIcon(name) {
    if (!profileRowIcons[name]) return icon("info", 24);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    for (const [key, value] of Object.entries({width:24, height:24, viewBox:"0 -960 960 960", fill:"currentColor", "aria-hidden":"true"})) svg.setAttribute(key, value);
    const path = document.createElementNS(svg.namespaceURI, "path"); path.setAttribute("d", profileRowIcons[name]);
    svg.append(path);
    return svg;
  }
  function profileRowCopy(label, description) {
    const copy = node("span", "patient-profile-hub-copy");
    copy.append(node("strong", "", label), node("span", "", description));
    return copy;
  }
  // 行内展开：语言选择和“暂不可用”说明都在原行下方打开，重绘后保持患者的展开选择。
  function profileExpandableRow(key, label, description, iconName, panel, className = "") {
    const row = node("li", className);
    const scopedKey = JSON.stringify([state.view?.patient_id || state.patientId || "", `profile-row-${key}`]);
    const panelId = `patient-profile-panel-${key}`;
    const trigger = node("button", "patient-profile-hub-link"); trigger.type = "button";
    trigger.setAttribute("aria-controls", panelId);
    trigger.append(profileRowIcon(iconName), profileRowCopy(label, description), icon("chevron", 20));
    panel.id = panelId; panel.classList.add("patient-profile-hub-panel");
    const setOpen = (open) => {
      trigger.setAttribute("aria-expanded", String(open)); panel.hidden = !open;
      if (open) expanded.add(scopedKey); else expanded.delete(scopedKey);
    };
    setOpen(expanded.has(scopedKey));
    trigger.addEventListener("click", () => setOpen(panel.hidden));
    row.append(trigger, panel);
    return row;
  }
  function renderProfileHub() {
    const section = node("section", "patient-profile-hub");
    const unavailable = () => node("p", "patient-profile-hub-note", "This is not available in this app yet.");
    // [标题, 说明, 目标页面或行类型, 图标]。Pathway、Contact 也在底部栏目，这里按设计稿再给一个入口。
    const groups = [
      {title:"Health information", rows:[
        ["Past Care Pathways", "View previous care journeys and treatments.", "history", "route"],
        ["Upcoming appointments", "View upcoming appointments and visit details.", "appointments", "calendar_clock"],
        ["Test Results", "View laboratory and other test results.", "reports", "experiment"],
        ["Health profile", "View health information and medical details.", "profile", "health_metrics"],
      ]},
      {title:"Application settings", rows:[
        ["Account Settings", "Personal details and account information.", null, "id_card"],
        ["Language", "Choose your preferred language.", "language", "translate"],
        ["Accessibility", "Text size, contrast and display preferences.", null, "settings_accessibility"],
        ["Terms & Conditions", "Terms of use and service information.", null, "article"],
        ["Privacy Policy", "How personal data is collected and used.", null, "verified_user"],
        ["Help & Support", "Get help and contact support.", "contact", "help"],
        ["About", "App version and information", null, "info"],
      ]},
    ];
    groups.forEach(({title, rows}) => {
      const group = node("section", "patient-profile-hub-group");
      group.append(node("h2", "", title));
      const listNode = node("ul", "patient-profile-hub-list");
      rows.forEach(([label, description, target, iconName]) => {
        if (!target) {
          listNode.append(profileExpandableRow(iconName, label, description, iconName, unavailable(), "is-unavailable"));
          return;
        }
        const link = node("a", "patient-profile-hub-link");
        link.dataset.patientPage = target;
        link.href = patientPageHref(target);
        link.append(profileRowIcon(iconName), profileRowCopy(label, description), icon("chevron", 20));
        const row = node("li"); row.append(link); listNode.append(row);
      });
      group.append(listNode);
      section.append(group);
    });
    return section;
  }
  // 界面语言独立成页（设计师要求从 Profile 的 Language 行打开新页面）：每种语言一行，
  // 用它自己的写法显示名字，下面用当前界面语言写出它叫什么；选中后保存到患者账号并整页按新语言重新打开。
  const languageEnglishNames = {en:"English", ar:"Arabic", uk:"Ukrainian", zh:"Chinese", bn:"Bengali"};
  function renderLanguagePage() {
    const i18n = globalThis.PathwayI18n;
    const page = node("div", "patient-page-content patient-language-page");
    page.append(detailBackLink(pageLink("Back to Profile", "my-profile")));
    page.append(node("p", "patient-section-intro", "Choose the language for this app."));
    if (!i18n) return page;
    const options = node("ul", "patient-profile-hub-list patient-language-list");
    options.setAttribute("role", "radiogroup");
    options.setAttribute("aria-label", t("Language"));
    Object.entries(i18n.languages).forEach(([code, info]) => {
      const current = code === i18n.lang;
      const choice = document.createElement("button");
      choice.type = "button";
      choice.className = `patient-language-row${current ? " is-current" : ""}`;
      choice.setAttribute("role", "radio");
      choice.setAttribute("aria-checked", String(current));
      const copy = node("span", "patient-language-row-copy");
      // 语言名按各自的写法显示，页面翻译扫描不能把 English 改成当前语言。
      // 名字用 bdi 隔开书写方向：阿拉伯语按自己的方向排字，整行仍和其它语言对齐。
      const own = node("strong"); const name = document.createElement("bdi");
      name.textContent = info.name; name.lang = code; name.dir = info.dir; name.setAttribute("translate", "no");
      own.append(name); copy.append(own);
      // 第二行用当前界面语言写出这种语言的名字；和自称相同（如英文界面里的 English）就不重复。
      const english = languageEnglishNames[code];
      if (english && t(english) !== info.name) copy.append(node("span", "", english));
      const mark = node("span", "patient-language-row-mark");
      if (current) mark.append(icon("check", 20));
      choice.append(copy, mark);
      choice.addEventListener("click", () => {
        if (code === i18n.lang) return;
        choice.setAttribute("aria-busy", "true");
        if (typeof savePatientLanguage === "function") savePatientLanguage(code); else i18n.setLanguage(code);
      });
      const row = node("li"); row.append(choice); options.append(row);
    });
    page.append(options);
    page.append(node("p", "patient-language-note", "Page text and care information are translated automatically. Sentences that could not be checked stay in English."));
    return page;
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
  function renderHomePriorities(summary) {
    const home = summary.home || {};
    const group = node("div", "patient-home-priorities");
    // 明确的空列表也是当前结论，不能从旧分区复活任务。
    const actions = Object.hasOwn(home, "actions") ? list(home.actions)
      : list(summary.today).length ? summary.today : list(summary.sections?.now);
    const corrected = home.kind === "corrected";
    const tasks = actionList(actions, corrected ? "Earlier recorded care instructions" : "What to do now", "patient-home-tasks", Infinity,
      {suppressKnowledge:true, ...(corrected ? {
        intro:"These instructions were recorded before the report was corrected. No newer care decision is recorded yet.",
        responsibilityLabel:"Earlier recorded plan",
      } : {})});
    if (tasks) group.append(tasks);
    // 兼容只有单项行动的旧发布结果；明确 actions:[] 时仍不回退。
    if (!Object.hasOwn(home, "actions") && !actions.length && home.action?.kind === "recorded" && home.action.text) {
      const panel = node("section", "patient-section patient-home-tasks");
      panel.append(node("h3", "", corrected ? "Earlier recorded care instructions" : "What to do now"), node("p", "patient-body", home.action.text));
      if (corrected) panel.prepend(node("p", "patient-section-intro", "These instructions were recorded before the report was corrected. No newer care decision is recorded yet."));
      const activity = findActivity(home.action.activity_id);
      if (activity) panel.append(navigationButton("Read full instructions", activityRoute(activity)));
      group.append(panel);
    }
    const gaps = currentInformationGaps(summary); if (gaps) group.append(gaps);
    const unresolved = currentInformationGaps(summary, "unresolved_information_gaps", "Medicine instructions to check");
    if (unresolved) group.append(unresolved);
    const waiting = home.waiting;
    if (waiting?.text) {
      const panel = node("section", "patient-section patient-home-waiting");
      panel.append(node("h3", home.kind === "waiting" ? "sr-only" : "", "What you are waiting for"), node("p", "patient-body", waiting.text));
      if (waiting.responsibility_text) panel.append(node("p", "patient-waiting-owner", waiting.responsibility_text));
      group.append(panel);
    }
    // 旧 sections.waiting 未经过当前适用性筛选，不能把它重新当作当前等待。
    return group.childNodes.length ? group : null;
  }

  function appendArrangementNotes(container, notes) {
    list(notes).forEach((note) => {
      if (!note.notice) return;
      const section = node("div", "patient-detail-note");
      section.append(node("p", "", note.notice));
      const activity = findActivity(note.activity_id);
      if (activity) section.append(navigationButton("View the earlier call arrangement", activityRoute(activity)));
      container.append(section);
    });
  }
  function renderHome(summary, tracks) {
    const home = summary.home || {};
    const focus = tracks.find((t) => t.id === (home.track_id || summary.current_stage?.track_id));
    const panel = node("section", "patient-now");
    panel.append(node("p", "patient-now-label", "What’s next"),
      node("h2", "", home.headline || home.stage_label || (focus ? `Your care: ${stageLabel(focus).toLowerCase()}` : "Your care pathway")));
    const contents = node("div", "patient-now-content");
    let shownResultText = "";
    if (home.kind === "corrected") {
      const correctedResult = list(summary.assessment_alerts).find((alert) => alert.current_result)?.current_result;
      if (correctedResult) contents.append(node("p", "patient-now-result", correctedResult));
      contents.append(node("p", "patient-now-description", "A doctor needs to review this corrected report. No new care decision is recorded yet."));
    }
    if (home.kind === "result") {
      const result = reportForActivity(home.activity_id, home.report_id);
      if (result) {
        if (result.patient_text) { shownResultText = result.patient_text; contents.append(node("p", "patient-now-result", result.patient_text)); }
        const review = resultReviewText(result);
        if (review) contents.append(node("p", "patient-now-review", review));
        const link = navigationButton("View test result", reportRoute(result), "patient-link patient-home-result-link"); link.append(icon("arrow", 18)); contents.append(link);
      }
    }
    // 预约全文移到同一预约卡。优先按稳定事项身份去重；旧发布结果有时
    // 使用不同的活动身份，但如果当前说明与下一安排的患者文字完全相同，
    // 仍然是同一段已经完整显示的预约说明。只有完全相同才收起，避免
    // 把带有额外病情背景的当前情况误删。
    const nextArrangement = summary.next_arrangement;
    const normalizePatientText = (value) => textValue(value).replace(/\s+/g, " ").trim();
    const nextArrangementText = nextArrangement ? normalizePatientText(display(nextArrangement).patient_text || nextArrangement.text) : "";
    const repeatedArrangementText = Boolean(home.description && nextArrangementText
      && normalizePatientText(home.description) === nextArrangementText);
    const description = (home.kind === "arranged" && home.activity_id && home.activity_id === nextArrangement?.activity_id)
      || repeatedArrangementText
      || (home.kind === "waiting" && home.waiting?.text === home.description) ? null : home.description;
    if (description && description !== shownResultText) contents.append(node("p", "patient-now-description", description));
    if (home.assessment_context?.text) {
      contents.append(rememberedDetails(`assessment-context-${home.activity_id || home.kind}`,
        "Why you were assessed", node("p", "patient-now-description", home.assessment_context.text), "patient-now-context"));
    }
    appendArrangementNotes(contents, home.arrangement_notes || summary.arrangement_notes);
    if (home.kind === "corrected") {
      const report = home.report_id ? reportForActivity(home.activity_id, home.report_id) : list(summary.results).find((r) => r.corrected);
      if (report) contents.append(navigationButton("View corrected test result", reportRoute(report), "patient-link patient-home-result-link"));
    }
    list(summary.assessment_alerts).forEach((alert) => {
      const box = node("aside", "patient-correction"); box.append(icon("info"));
      const text = node("div"); if (alert.title !== home.headline) text.append(node("strong", "", alert.title)); text.append(node("p", "", alert.message)); box.append(text); contents.append(box);
    });
    panel.append(contents); return panel;
  }
  function currentSummary(raw) {
    const home = raw.overview || raw.home || {};
    // 当前概览中的空值也是结论；不能混入另一套旧安排。
    const currentArrangements = Boolean(raw.overview) || Object.hasOwn(home, "next_arrangement") || Object.hasOwn(home, "arrangements");
    return {...raw, home,
      next_arrangement: currentArrangements ? home.next_arrangement || null : raw.next_arrangement,
      arrangements: currentArrangements ? list(home.arrangements).length ? home.arrangements : home.next_arrangement ? [home.next_arrangement] : [] : raw.arrangements};
  }
  function samePatientArrangement(left, right) {
    if (!left || !right) return false;
    if (left.activity_id && left.activity_id === right.activity_id) return true;
    const leftFacts = new Set(list(left.fact_ids).filter(Boolean));
    const rightFacts = new Set(list(right.fact_ids).filter(Boolean));
    if (leftFacts.size && rightFacts.size && leftFacts.size === rightFacts.size
        && [...leftFacts].every((factId) => rightFacts.has(factId))) return true;
    const leftStart = left.scheduled_start || left.planned_start || "";
    const rightStart = right.scheduled_start || right.planned_start || "";
    if (!leftStart || leftStart !== rightStart) return false;
    const leftSources = new Set(list(left.source_keys).filter(Boolean));
    const rightSources = new Set(list(right.source_keys).filter(Boolean));
    const sharedSource = [...leftSources].some((key) => rightSources.has(key));
    const leftTitle = textValue(left.patient_title || left.title).trim().toLowerCase();
    const rightTitle = textValue(right.patient_title || right.title).trim().toLowerCase();
    return sharedSource && leftTitle && leftTitle === rightTitle;
  }
  function uniquePatientArrangements(items) {
    const unique = [];
    list(items).forEach((item) => {
      if (!unique.some((existing) => samePatientArrangement(existing, item))) unique.push(item);
    });
    return unique;
  }
  function patientNotifications() {
    if (state.notifications?.patient_id && state.notifications.patient_id !== state.patientId) return [];
    return list(state.notifications?.items || state.notifications?.notifications);
  }
  function notificationIsUnread(item) {
    return !item.read_at && item.read !== true && item.is_read !== true;
  }
  function notificationUnreadCount() {
    if (state.notifications?.patient_id && state.notifications.patient_id !== state.patientId) return 0;
    const reported = Number(state.notifications?.unread_count);
    return Number.isFinite(reported) ? reported : patientNotifications().filter(notificationIsUnread).length;
  }
  function notificationsUnavailable() {
    return state.notifications?.status === "unavailable"
      && (!state.notifications.patient_id || state.notifications.patient_id === state.patientId);
  }
  function notificationReportContext() {
    return JSON.stringify([notificationContext(), state.view?.publication_ref || null,
      state.view?.publication_id || null, state.view?.version ?? null]);
  }
  function notificationReportKey(route) { return JSON.stringify([state.patientId, route.notificationId]); }
  function notificationReportResponseMatches(data, route, patientId) {
    return data && data.patient_id === patientId && data.notification_id === route.notificationId
      && (!route.notificationPublicationId || data.publication_id === route.notificationPublicationId)
      && ["available", "unavailable"].includes(data.status)
      && (data.status !== "available" || (data.report && data.report.source_kind === "formal_report"
        && (!route.reportId || data.report.report_id === route.reportId)
        && (route.reportRevision == null || String(data.report.report_revision) === String(route.reportRevision))));
  }
  function notificationReportIsCurrent(route) {
    const active = state.patientDetailRoute;
    return currentPatientPage() === "detail" && active?.type === "source" && active.historicalReport
      && active.notificationId === route.notificationId && active.sourceKey === route.sourceKey
      && String(active.sourceRevision || "") === String(route.sourceRevision || "");
  }
  function ensureNotificationReport(route) {
    const key = notificationReportKey(route), context = notificationReportContext();
    let entry = notificationReports.get(key);
    if (entry?.context === context) return entry;
    entry = {context, status:"loading", data:null};
    notificationReports.set(key, entry);
    const patientId = state.patientId;
    const ownsRequest = () => notificationReports.get(key) === entry
      && state.patientId === patientId && notificationReportContext() === context && !state.playbackReadOnly;
    api(`/api/patients/${encodeURIComponent(patientId)}/notifications/${encodeURIComponent(route.notificationId)}/report`)
      .then((data) => {
        if (!ownsRequest()) return;
        if (!notificationReportResponseMatches(data, route, patientId)) throw Error("The report response does not match this update.");
        entry.status = "ready"; entry.data = data;
      }).catch(() => { if (ownsRequest()) entry.status = "error"; })
      .finally(() => {
        if (!ownsRequest()) return;
        if (notificationDetailIsCurrent(route.notificationId)) { render(); return; }
        if (notificationReportIsCurrent(route)) { render(); return; }
        if (elements["detail-dialog"].open && ["notification-report", "source"].includes(detailRoute?.type)
            && detailRoute.notificationId === route.notificationId) {
          const reading = captureDetailReading(); renderDetail(); updateDetailNavigation();
          restoreDetailReading(reading, {focus:Boolean(reading.focusKey)});
        }
      });
    return entry;
  }
  function sourceRevision(source) {
    return source?.revisionId || source?.source_revision || source?.revision_id || "";
  }
  function sourceRevisionFromRoute(route) {
    if (route.sourceRevision != null && route.sourceRevision !== "") return String(route.sourceRevision);
    try {
      const [patientId, sourceKey, revision] = JSON.parse(route.documentKey || "[]");
      return patientId === state.patientId && sourceKey === route.sourceKey && revision != null ? String(revision) : "";
    } catch { return ""; }
  }
  function sourceMatchesRoute(source, route) {
    if (!source || source.key !== route.sourceKey) return false;
    const expectedRevision = sourceRevisionFromRoute(route);
    return !expectedRevision || String(sourceRevision(source)) === expectedRevision;
  }
  function sourceFromNotificationReport(route, data) {
    if (!data || data.status !== "available") return null;
    const rows = route.notificationRecordKind === "withdrawal" ? list(data.control_records) : list(data.original_records);
    const matches = rows.filter((source) => sourceMatchesRoute(source, route));
    return matches.length === 1 ? matches[0] : null;
  }
  function sourceForRoute(route) {
    const remembered = originalDocuments.get(route.documentKey);
    if (sourceMatchesRoute(remembered, route)) return remembered;
    if (route.historicalReport) {
      const entry = notificationReports.get(notificationReportKey(route));
      return entry?.context === notificationReportContext() && entry.status === "ready"
        ? sourceFromNotificationReport(route, entry.data) : null;
    }
    const matches = state.sources.filter((source) => sourceMatchesRoute(source, route));
    if (matches.length !== 1) return null;
    // 原始记录按版本固定：第一次打开就保存这一版，之后的发布即使不再附带它，
    // 正在阅读的原文也不会消失或被替换。
    if (route.documentKey) originalDocuments.set(route.documentKey, JSON.parse(JSON.stringify(matches[0])));
    return matches[0];
  }
  function notificationReportSource(source, route, trigger, recordKind = "report") {
    const revision = source.revisionId || source.source_revision || source.revision_id || "";
    const documentKey = JSON.stringify([state.patientId, route.notificationId, route.notificationPublicationId,
      source.key, revision, recordKind]);
    originalDocuments.set(documentKey, JSON.parse(JSON.stringify(source)));
    openDetail({type:"source", sourceKey:source.key, sourceRevision:String(revision), documentKey,
      historicalReport:true, notificationId:route.notificationId, notificationPublicationId:route.notificationPublicationId,
      reportId:route.reportId, reportRevision:route.reportRevision,
      notificationRecordKind:recordKind, back:cloneRoute(route)}, trigger);
  }
  function appendNotificationCurrentReport(body, current) {
    const relationship = current?.relationship;
    // 普通文字链接即可：pageLink 套上 patient-primary 的深色底后文字看不见，成了空按钮。
    void relationship;
    body.append(pageLink("Open current reports", "reports"));
  }
  function renderNotificationReport(route, trigger) {
    showDrawer("Test result shared with you", "Report from this update", trigger);
    const body = elements["drawer-body"];
    if (state.playbackReadOnly) {
      body.append(node("p", "patient-body", "Report updates are available from the current patient page. This journey review stays read-only."));
      const exit = node("a", "patient-link", "Exit review"); exit.href = `/patient/${encodeURIComponent(state.patientId)}/updates`; body.append(exit); return;
    }
    const entry = ensureNotificationReport(route);
    if (entry.status === "loading") {
      const loading = node("p", "patient-body", "Loading the report shared with this update…"); loading.setAttribute("role", "status"); body.append(loading); return;
    }
    if (entry.status === "error") {
      body.append(node("p", "patient-body", "The report shared with this update could not be loaded."), button("Try loading this report again", () => {
        notificationReports.delete(notificationReportKey(route));
        if (notificationDetailIsCurrent(route.notificationId)) render();
        else { renderDetail(); updateDetailNavigation(); focusDetailTitle(); }
      }, "patient-primary"));
      return;
    }
    const data = entry.data, report = data.report;
    if (data.change_kind === "withdrawn") showDrawer("Report withdrawn", "Report change", trigger);
    const sharedAt = data.case_shared_at || data.available_at;
    if (sharedAt) body.append(node("p", "patient-completed-date", `Shared: ${formatSystemTime(sharedAt, {style:"readable", prefix:""})}`));
    const relation = data.current?.relationship;
    const relationshipText = {same:"This is the report shared with this update.",
      newer:"This report was updated after this notice. Check the current report for the latest result.",
      different:"The report in your current reports differs from the one shared here.",
      withdrawn:data.status === "available" && report
        ? "Your care team withdrew this report. The earlier result is kept below as a record."
        : "Your care team withdrew this report.",
      unavailable:"This report is not available in your current reports."}[relation]
      || "The current version of this report could not be confirmed.";
    body.append(node("p", relation === "same" ? "patient-detail-note" : "patient-change-note", relationshipText));
    if (data.status === "available" && report) {
      const result = drawerSection(data.change_kind === "withdrawn" ? "Earlier result — kept as a record" : "Result shared at the time"); result.classList.add("patient-report-result");
      if (report.patient_title || report.title) result.append(node("p", "patient-result-kind", report.patient_title || report.title));
      result.append(reportMetadata(report));
      if (report.patient_text) result.append(node("p", "patient-body", report.patient_text));
      const lines = list(report.patient_detail_lines || report.result_lines).filter((line) => line && line !== report.patient_text);
      if (lines.length) result.append(rememberedDetails(`notification-report-lines-${route.notificationId}`, "Full result details", listText(lines)));
      body.append(result);
    } else body.append(node("p", "patient-body", "The report shared with this update is not available here."));
    appendNotificationCurrentReport(body, data.current);
    const records = list(data.original_records);
    if (records.length) {
      const originals = node("div", "patient-report-originals");
      records.forEach((source) => originals.append(button(patientSourceTitle(source), (b) => notificationReportSource(source, route, b))));
      body.append(rememberedDetails(`notification-report-originals-${route.notificationId}`, "Original report from this update", originals));
    } else if (data.status === "available") body.append(node("p", "patient-detail-note", "The original report is not available here right now."));
    const controls = list(data.control_records);
    if (controls.length) {
      const withdrawal = node("div", "patient-report-originals");
      controls.forEach((source) => withdrawal.append(button(patientSourceTitle(source), (b) => notificationReportSource(source, route, b, "withdrawal"))));
      body.append(rememberedDetails(`notification-report-withdrawal-${route.notificationId}`, "Withdrawal record", withdrawal));
    }
    body.append(pageLink("See current instructions in Learn", "learn-instructions"));
  }
  function notificationIdentity(item) {
    const object = (value) => value && typeof value === "object" && !Array.isArray(value) ? value : {};
    const target = object(item.target);
    let identity = target.identity ?? item.target_identity;
    if (typeof identity === "string") {
      try { const parsed = JSON.parse(identity); if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) identity = parsed; }
      catch { /* Store also supplies plain identifiers, including numeric-looking strings. */ }
    }
    const typed = {...object(identity), ...target};
    return {
      schema:typed.schema, targetType:typed.type,
      route:String(typed.route || item.target_route || "").toLowerCase(),
      reportId:typed.report_id ?? typed.reportId ?? item.report_id ?? item.target_report_id,
      reportRevision:typed.report_revision ?? typed.reportRevision,
      // 旧活动通知的event_id可能是活动ID；新报告通知则是报告变化身份，
      // 两者都不能因为字段同名就冒认为PatientEvent。
      eventId:typed.event_id ?? typed.eventId,
      eventRevision:typed.event_revision ?? typed.eventRevision,
      activityId:typed.activity_id ?? typed.activityId ?? item.activity_id ?? item.target_activity_id,
      plainIdentity:typeof identity === "string" ? identity : null,
    };
  }
  function notificationActivity(target, item) {
    if (target.activityId) return findActivity(target.activityId) || null;
    // Store supplies this exact activity ID even when its plain target is a fact alias.
    const storedActivity = item.event_id ? findActivity(item.event_id) : null;
    if (storedActivity) return storedActivity;
    for (const identity of [target.plainIdentity]) {
      if (!identity) continue;
      const matches = activeActivities().filter((activity) => activity.id === identity
        || list(activity.identity_aliases).includes(identity)
        || list(activity.facts).some((fact) => fact.explicit_id === identity));
      if (matches.length === 1) return matches[0];
      if (matches.length > 1) return null;
    }
    return null;
  }
  function notificationTargetRoute(item) {
    const target = notificationIdentity(item);
    // 新契约即使缺版或类型异常也只能核对这条通知，不能偷换成当前报告。
    if (target.schema === "notification-target-1") return {type:"notification-report", notificationId:item.notification_id,
      notificationPublicationId:item.publication_id, reportId:target.reportId, reportRevision:target.reportRevision};
    if (target.eventId) {
      const event = patientContentEvent(target.eventId);
      return event && (target.eventRevision == null || String(target.eventRevision) === String(event.event_revision))
        ? {type:"patient-event", eventId:target.eventId, eventRevision:target.eventRevision} : null;
    }
    if (target.reportId) return reportForActivity(null, target.reportId) ? {type:"report", reportId:target.reportId} : null;
    const activity = notificationActivity(target, item);
    if (target.route.includes("report") || item.kind === "result") {
      const report = target.plainIdentity ? reportForActivity(null, target.plainIdentity) : null;
      const related = report || (activity ? reportForActivity(activity.id) : null);
      return related ? {type:"report", reportId:related.report_id} : null;
    }
    return activity ? activityRoute(activity) : null;
  }
  function notificationTargetPage(item) {
    const target = notificationIdentity(item);
    if (target.eventId) return "history";
    if (target.reportId) return "reports";
    if (target.route) {
      if (target.route.includes("report")) return "reports";
      if (target.route.includes("appointment")) return "appointments";
      if (target.route.includes("contact")) return "contact";
      if (target.route.includes("care")) return "learn-instructions";
      return "history";
    }
    return ({result:"reports", appointment:"appointments", message:"contact", care:"learn-instructions"}[item.kind] || "history");
  }
  function appendNotificationActivitySnapshot(body, snapshot, heading, alreadyShown = []) {
    if (!snapshot) return;
    // 同一句话只出现一次：通知正文、事项说明和要点常常是同一句已发布原文。
    const sameText = (value) => String(value || "").replace(/\s+/g, " ").trim().toLowerCase();
    const shown = new Set(list(alreadyShown).map(sameText).filter(Boolean));
    const section = drawerSection(heading);
    if (snapshot.title) section.append(node("h3", "patient-subheading", snapshot.title));
    if (snapshot.status_label) section.append(node("span", "patient-status", snapshot.status_label));
    if (snapshot.explanation && !shown.has(sameText(snapshot.explanation))) section.append(node("p", "patient-body", snapshot.explanation));
    if (snapshot.explanation) shown.add(sameText(snapshot.explanation));
    const when = timeLabel(snapshot);
    if (when) section.append(row("clock", snapshot.contact?.period_label || "When", when));
    else if (snapshot.performed_start || snapshot.clinical_time) section.append(row("calendar", "Date", formatDate(snapshot.performed_start || snapshot.clinical_time)));
    if (snapshot.arrival_time) section.append(row("clock", "Please arrive", clock(snapshot.arrival_time) || formatDate(snapshot.arrival_time)));
    if (snapshot.contact?.who_contacts_whom) section.append(row("phone", "How it happens", snapshot.contact.who_contacts_whom));
    const snapshotArranger = arrangerText(snapshot);
    if (snapshotArranger) section.append(row("info", "Who is arranging this", snapshotArranger));
    if (snapshot.contact?.modality_note) section.append(row("info", "To be confirmed", snapshot.contact.modality_note));
    if (snapshot.location) section.append(row("pin", "Where", snapshot.location));
    if (list(snapshot.preparation).length) {
      const preparation = node("div", "patient-preparation");
      preparation.append(node("strong", "", "Before this step"), listText(snapshot.preparation));
      section.append(preparation);
    }
    const facts = list(snapshot.facts).filter((fact) => !shown.has(sameText(fact)));
    if (facts.length) section.append(listText(facts));
    body.append(section);
  }
  function renderNotificationRecord(item, trigger, options = {}) {
    if (options.activitySnapshotStatus === "loading") {
      showDrawer(item.title || item.patient_title || "New information", "New information", trigger);
      elements["drawer-body"].append(node("p", "patient-body", "Loading the information shared in this update…"));
      return;
    }
    if (options.activitySnapshotStatus === "current") {
      showDrawer("Current care details", "My care", trigger);
      const body = elements["drawer-body"];
      body.append(node("p", "patient-detail-note", "This is the current published information checked for this notice."));
      appendNotificationActivitySnapshot(body, options.activitySnapshot, "Current details");
      body.append(pageLink("Open My care", "learn-instructions"));
      return;
    }
    const title = item.title || item.patient_title || "New information from your care team";
    showDrawer(title, "New information", trigger);
    const body = elements["drawer-body"];
    const stamp = notificationDate(item);
    body.append(node("p", "patient-completed-date", `${stamp.label}: ${stamp.text}`));
    const text = item.body || item.patient_text || item.text || item.message;
    body.append(node("p", "patient-body", text || "The details of this update are not available."));
    const snapshot = options.activitySnapshot;
    if (options.activitySnapshotStatus === "changed" && snapshot) {
      body.append(node("p", "patient-detail-note", "This care step was updated after this notice. The details below are from the earlier published version."));
      appendNotificationActivitySnapshot(body, snapshot, "Details shared then", [text]);
      if (options.currentActivitySnapshot) appendNotificationActivitySnapshot(body, options.currentActivitySnapshot, "Current details");
      else body.append(pageLink("Check current care instructions", "learn-instructions"));
    } else {
      const unavailable = ["unavailable", "unresolved", "removed"].includes(options.activitySnapshotStatus);
      const note = options.activitySnapshotStatus === "removed"
        ? "This step is no longer in your current pathway. This notice is kept as a record."
        : unavailable
          ? "This is what your care team shared at the time. We could not check whether the details have since changed."
          : "This is what your care team shared at the time. It may not be your current care information.";
      body.append(node("p", "patient-detail-note", note));
      const page = notificationTargetPage(item);
      const label = ({reports:"Check current test reports", appointments:"Check current appointments", care:"Check current care instructions",
        contact:"Open care team contact", history:"Open care history"})[page] || "Open care history";
      body.append(pageLink(label, page));
    }
  }
  function notificationContext() {
    return JSON.stringify([state.patientId, currentPatientPage(), state.playbackReadOnly ? [state.playbackKind, state.playbackManifest?.playback_id, state.playbackStep] : "live"]);
  }
  function notificationDetailHref(notificationId, returnPage = "updates") {
    const url = new URL(patientPageHref("update-detail"), window.location.origin);
    url.searchParams.set("notification_id", notificationId);
    url.searchParams.set("return_to", patientPages.has(returnPage) ? returnPage : "updates");
    return `${url.pathname}${url.search}`;
  }
  // 页面开着时新发布带来的更新，用顶部通知卡模拟手机推送（设计稿 “Push notification · Appointment time changed”）。
  // 点开与列表中的通知相同：标记已读并进入详情。15 秒后或点 × 自动收起；只显示，不改任何资料。
  function showPushBanner(previousVersion) {
    const items = patientNotifications().filter((item) => !(item.read_at || item.read || item.is_read)
      && (!previousVersion || Number(item.publication_version) > Number(previousVersion)));
    const item = items.sort((a, b) => String(b.available_at || "").localeCompare(String(a.available_at || "")))[0];
    if (!item || state.playbackReadOnly) return;
    document.querySelector(".patient-push-banner")?.remove();
    const banner = node("div", "patient-push-banner"); banner.setAttribute("role", "status");
    const open = node("button", "patient-push-open"); open.type = "button";
    const head = node("span", "patient-push-app"); head.append(icon("bell", 16), node("span", "", "Pathway · now"));
    open.append(head, node("strong", "", item.title || "New update"), node("span", "patient-push-body", item.body || ""));
    open.addEventListener("click", () => { banner.remove(); openNotification(item, open); });
    const close = node("button", "patient-push-close", "×"); close.type = "button"; close.setAttribute("aria-label", "Dismiss notification");
    close.addEventListener("click", () => banner.remove());
    banner.append(open, close);
    document.body.append(banner);
    setTimeout(() => banner.remove(), 15000);
  }
  function navigateToNotificationDetail(notificationId, trigger) {
    const url = new URL(notificationDetailHref(notificationId), window.location.origin);
    rememberPatientDeparture(trigger);
    window.history.pushState({patientPage:"update-detail",patientScrollY:0,patientFromKey:currentPatientLocationKey()}, "", url.pathname + url.search);
    navigatePatientPage("update-detail", 0, null, null, "updates");
    if (trigger) trigger.removeAttribute("aria-busy");
  }
  function notificationInteractionActive(interaction) {
    const active = document.activeElement;
    return active === interaction.trigger || active === interaction.focus
      || (active?.matches(".patient-notification-action")
        && active.closest("[data-notification-id]")?.dataset.notificationId === interaction.notificationId);
  }
  function notificationSnapshotKey() {
    return JSON.stringify([state.notifications?.publication_ref, state.notifications?.unread_count,
      patientNotifications().map((entry) => [entry.notification_id, entry.read_at, entry.read, entry.is_read])]);
  }
  async function markNotificationRead(item, interaction) {
    if (!item?.notification_id || state.playbackReadOnly || !notificationIsUnread(item)) return true;
    const patientId = state.patientId;
    const previousCount = notificationUnreadCount();
    const snapshot = notificationSnapshotKey();
    try {
      const response = await api(`/api/patients/${encodeURIComponent(patientId)}/notifications/${encodeURIComponent(item.notification_id)}/read`, {method:"POST", body:"{}"});
      if (notificationContext() !== interaction.context || state.patientId !== patientId || state.playbackReadOnly) return false;
      const updated = response.notification || response;
      if (!updated?.read_at || (updated.notification_id && updated.notification_id !== item.notification_id)
        || (updated.patient_id && updated.patient_id !== patientId)) return false;
      const sameSnapshot = snapshot === notificationSnapshotKey();
      const currentItems = patientNotifications().filter((entry) => entry.notification_id === item.notification_id);
      // The list may be refreshed while the read response is in flight. The
      // notification we opened is still the user's requested content, so a
      // missing replacement card must not turn the click into a no-op.
      if (!currentItems.length) { interaction.stopFocusWatch?.(); return true; }
      const wasUnread = currentItems.some(notificationIsUnread);
      const currentCount = notificationUnreadCount();
      item.read_at = updated.read_at;
      currentItems.forEach((entry) => { entry.read_at = updated.read_at; });
      if (sameSnapshot && response && Number.isFinite(Number(response.unread_count))) state.notifications.unread_count = Number(response.unread_count);
      else state.notifications.unread_count = Math.max(0, (sameSnapshot ? previousCount : currentCount) - Number(wasUnread));
      // Rendering replaces the clicked button and can move focus. That is an
      // internal refresh, not the patient abandoning the detail they asked to
      // read. Stop watching focus before the refresh; openNotification will
      // still check the patient/page context after this request completes.
      interaction.stopFocusWatch?.();
      render();
      announce("This update is marked as read.");
      return true;
    } catch { return false; }
  }
  async function openNotification(item, trigger) {
    if (trigger.dataset.notificationOpening === "true") return;
    if (item.patient_id && item.patient_id !== state.patientId) { announce("This update belongs to another patient. Refresh to check this patient's updates."); return; }
    const interaction = {context:notificationContext(), patientId:state.patientId, trigger, focus:document.activeElement, notificationId:item.notification_id, interrupted:false};
    const focusWatcher = () => {
      if (!notificationInteractionActive(interaction)) interaction.interrupted = true;
    };
    interaction.stopFocusWatch = () => document.removeEventListener("focusin", focusWatcher, true);
    document.addEventListener("focusin", focusWatcher, true);
    // Keep the focused control in place while saving; disabling it can blur it.
    trigger.dataset.notificationOpening = "true"; trigger.setAttribute("aria-busy", "true");
    let read;
    try { read = await markNotificationRead(item, interaction); }
    finally {
      interaction.stopFocusWatch?.();
      delete trigger.dataset.notificationOpening; trigger.removeAttribute("aria-busy");
    }
    if (interaction.context !== notificationContext()) return;
    const currentCard = [...elements["pathway-content"].querySelectorAll("[data-notification-id]")]
      .find((entry) => entry.dataset.notificationId === item.notification_id);
    const currentTrigger = currentCard?.querySelector(".patient-notification-action") || (trigger.isConnected ? trigger : elements["page-title"]);
    const route = notificationTargetRoute(item);
    const failure = "This update could not be marked as read. It is still unread. You can read the information below.";
    let activitySnapshot = null;
    if (route?.type === "activity") {
      try {
        const snapshot = await api(`/api/patients/${encodeURIComponent(state.patientId)}/notifications/${encodeURIComponent(item.notification_id)}/activity`);
        if (snapshot?.patient_id === state.patientId && snapshot.notification_id === item.notification_id) activitySnapshot = snapshot;
      } catch { activitySnapshot = null; }
      if (interaction.context !== notificationContext() || state.patientId !== interaction.patientId) return;
    }
    if (interaction.interrupted || (!read && !notificationInteractionActive(interaction))) {
      if (!read && currentCard) {
        currentCard.querySelector(".patient-notification-read-error")?.remove();
        currentCard.append(node("p", "patient-notification-read-error", "This update could not be marked as read. It is still unread."));
      }
      return;
    }
    notificationDetails.set(notificationDetailKey(item.notification_id), {
      item:cloneRoute(item), targetRoute:cloneRoute(route),
      activitySnapshot:activitySnapshot?.status === "changed" ? activitySnapshot.historical_activity : null,
      currentActivitySnapshot:activitySnapshot?.status === "changed" ? activitySnapshot.current_activity : null,
      activitySnapshotStatus:route?.type === "activity" ? activitySnapshot?.status || "unavailable" : null,
      readError:read ? null : failure,
    });
    navigateToNotificationDetail(item.notification_id, currentTrigger);
    announce(read ? "Update opened." : failure);
  }
  function notificationDate(item) {
    const present = (value) => value !== null && value !== undefined && value !== "";
    // 演示病例的“分享于”用病例里的时间（case_shared_at），和页头“Updated …”同一个时钟。
    const shared = [item.case_shared_at, item.available_at, item.published_at].find(present);
    // 发布时间与医疗事件时间含义不同；已有坏值不能用另一种时间悄悄掩盖。
    const recorded = shared === undefined && present(item.occurred_at);
    const value = recorded ? item.occurred_at : shared;
    const shown = recorded ? formatDate(value) : formatSystemTime(value, {style:"readable",prefix:""});
    const text = shown === "Time not recorded" ? "time not recorded"
      : shown === "Date and time need checking" ? "date and time need checking" : shown;
    const dateTime = typeof value === "string" && value.length >= 7
      && !["Time not recorded", "Date and time need checking"].includes(shown) ? value : null;
    return {label:recorded ? "Recorded" : "Shared",text,dateTime};
  }
  function notificationCard(item) {
    // 2026-12-08 按 Figma 消息卡（337-3276）：白卡、左侧图标，右边依次是标题、日期、一句说明；整张卡点开。
    const article = node("article", `patient-notification-card${notificationIsUnread(item) ? " is-unread" : ""}`);
    if (item.notification_id) article.dataset.notificationId = item.notification_id;
    const action = button("", (trigger) => openNotification(item, trigger), "patient-notification-action");
    // 整张卡是按钮，文字随内容更正而变；重绘后按通知身份找回焦点。
    if (item.notification_id) action.dataset.patientFocusKey = `notification:${item.notification_id}`;
    const glyph = node("span", "patient-notification-icon");
    const iconName = {result:"report", appointment:"calendar", care:"care", message:"mail", correction:"info"}[item.kind] || "mail";
    glyph.append(icon(iconName, 28));
    const copy = node("span", "patient-notification-copy");
    copy.append(node("span", "patient-notification-title", item.title || item.patient_title || "New information from your care team"));
    const stamp = notificationDate(item);
    // “Shared/Recorded” 区分分享时间与医疗发生时间，不能省。
    const time = node("time", "patient-notification-date", `${stamp.label} ${stamp.text}`);
    if (stamp.dateTime) time.dateTime = stamp.dateTime;
    copy.append(time);
    const body = item.body || item.patient_text || item.text || item.message;
    if (body) copy.append(node("span", "patient-notification-body", body));
    if (notificationIsUnread(item)) copy.append(node("span", "sr-only", "New"));
    action.append(glyph, copy);
    article.append(action);
    // 同一预约或同一份报告的较早通知折叠在最新一条里，不在列表里重复出现。
    const earlier = list(item.earlier);
    if (earlier.length) {
      const past = node("div", "patient-notification-earlier");
      earlier.forEach((old) => {
        const entry = node("div", "patient-notification-earlier-item");
        const oldStamp = notificationDate(old);
        entry.append(node("p", "patient-notification-earlier-title", old.title || "Earlier update"),
          node("p", "patient-notification-date", `${oldStamp.label} ${oldStamp.text}`));
        if (old.body) entry.append(node("p", "patient-notification-body", old.body));
        past.append(entry);
      });
      article.append(rememberedDetails(`notification-earlier-${item.notification_id}`,
        earlier.length === 1 ? "1 earlier update about this" : `${earlier.length} earlier updates about this`, past));
    }
    return article;
  }
  function notificationDetailReturnPage() {
    const requested = new URLSearchParams(window.location.search).get("return_to");
    return patientPages.has(requested) ? requested : "updates";
  }
  function notificationDetailReturnLabel(page) {
    return ({home:"Back to Home", updates:"Back to updates", care:"Back to Learn", history:"Back to pathway", contact:"Back to Contact",
      appointments:"Back to appointments", reports:"Back to test reports", profile:"Back to health profile", "my-profile":"Back to profile"}[page]
      || "Back to updates");
  }
  function notificationDetailIsCurrent(notificationId) {
    return currentPatientPage() === "update-detail"
      && new URLSearchParams(window.location.search).get("notification_id") === notificationId;
  }
  function loadNotificationActivitySnapshot(item) {
    const notificationId = item.notification_id;
    const detailKey = notificationDetailKey(notificationId);
    const existing = notificationDetails.get(detailKey) || {item:cloneRoute(item), targetRoute:notificationTargetRoute(item)};
    if (existing.activityRequestStarted || existing.activitySnapshotStatus && existing.activitySnapshotStatus !== "loading") return;
    existing.activityRequestStarted = true;
    existing.activitySnapshotStatus = "loading";
    notificationDetails.set(detailKey, existing);
    const patientId = state.patientId;
    const context = notificationContext();
    api(`/api/patients/${encodeURIComponent(patientId)}/notifications/${encodeURIComponent(notificationId)}/activity`)
      .then((snapshot) => {
        if (state.patientId !== patientId || !notificationDetails.has(detailKey)) return;
        if (snapshot?.patient_id === patientId && snapshot.notification_id === notificationId
            && ["unchanged", "changed", "unavailable", "unresolved", "removed"].includes(snapshot.status)) {
          existing.activitySnapshot = snapshot.status === "changed" ? snapshot.historical_activity : null;
          existing.currentActivitySnapshot = snapshot.status === "changed" ? snapshot.current_activity : null;
          existing.activitySnapshotStatus = snapshot.status;
        } else existing.activitySnapshotStatus = "unavailable";
      }).catch(() => {
        if (state.patientId === patientId && notificationDetails.has(detailKey)) existing.activitySnapshotStatus = "unavailable";
      }).finally(() => {
        if (state.patientId !== patientId || !notificationDetails.has(detailKey)) return;
        notificationDetails.set(detailKey, existing);
        if (notificationDetailIsCurrent(notificationId)) render();
      });
  }
  // 患者整页详情共用的外壳、返回链接和页头；各详情类型只提供内容。
  function detailPage(extraClass = "") {
    return node("article", `patient-page-content patient-step-page${extraClass ? ` ${extraClass}` : ""}`);
  }
  function detailBackLink(link) {
    link.classList.add("patient-step-back");
    link.querySelector("svg")?.remove();
    link.prepend(icon("arrow", 18));
    return link;
  }
  function detailPageHeader(title, {status = null, time = "", notice = ""} = {}) {
    const header = node("header", "patient-step-heading");
    const heading = node("h1", "", title);
    const meta = node("div", "patient-step-meta");
    if (status) meta.append(status);
    if (time) meta.append(node("time", "patient-story-date", time));
    header.append(heading, meta);
    if (notice) header.append(node("p", "patient-story-notice", notice));
    return {header, heading, meta};
  }
  // 旧弹窗渲染把状态和时间放在正文开头；整页时移到页头同一行，与 step 页位置一致。
  // 只移动正文最前面的状态、时间行和报告元数据行，其余内容位置不变。
  function liftDetailStatus(body, meta) {
    let first = body.firstElementChild;
    if (first?.classList.contains("patient-report-meta")) {
      const items = [...first.children];
      meta.append(...items.filter((item) => item.classList.contains("patient-status")),
        ...items.filter((item) => !item.classList.contains("patient-status")));
      first.remove();
      return;
    }
    if (first?.classList.contains("patient-status")) { meta.append(first); first = body.firstElementChild; }
    while (first?.classList.contains("patient-completed-date")) { meta.append(first); first = body.firstElementChild; }
  }
  function patientEventForNotification(item) {
    const refs = list(item?.source_refs);
    if (!refs.length) return null;
    const events = list(state.view?.patient_content?.events).filter((event) => refs.some((ref) => list(event.source_keys).includes(ref)));
    if (!events.length) return null;
    // 同一份来源可能出现在几步里：优先和更新同类的那一步，再取最新的一步。
    const kindMatch = {message:"message", appointment:"appointment"}[item.kind];
    return events.filter((event) => !kindMatch || event.kind === kindMatch).pop() || events[events.length - 1];
  }
  function renderNotificationDetailPage() {
    const page = detailPage("patient-update-detail-page");
    const params = new URLSearchParams(window.location.search);
    const notificationId = params.get("notification_id");
    const detailKey = notificationDetailKey(notificationId);
    const returnPage = notificationDetailReturnPage();
    page.append(detailBackLink(pageLink(notificationDetailReturnLabel(returnPage), returnPage)));
    const item = patientNotifications().find((entry) => entry.notification_id === notificationId)
      || notificationDetails.get(detailKey)?.item;
    if (!item) {
      page.append(detailPageHeader("This update is no longer available").header,
        node("p", "patient-body", "Return to updates to see the information currently available."));
      return page;
    }
    // 更新对应到路径上的某一步（来源记录相同）时，直接显示那一步的患者步骤页，返回 Updates；
    // 不再把原始记录摊开给患者看。对不上的更新才用下面的通用详情。
    const matchedEvent = patientEventForNotification(item);
    if (matchedEvent && returnPage === "updates") {
      state.patientContentEventId = matchedEvent.event_id;
      return renderPatientEventPage();
    }
    const {header, heading, meta} = detailPageHeader(item.title || item.patient_title || "New information from your care team");
    page.append(header);
    const body = node("div", "patient-step-content patient-detail-content patient-content-event-content patient-update-detail-content");
    page.append(body);
    const saved = notificationDetails.get(detailKey) || {item:cloneRoute(item), targetRoute:notificationTargetRoute(item)};
    saved.item = cloneRoute(item);
    const target = saved.targetRoute || notificationTargetRoute(item);
    saved.targetRoute = cloneRoute(target);
    notificationDetails.set(detailKey, saved);
    if (target?.type === "activity" && !saved.activitySnapshotStatus) loadNotificationActivitySnapshot(item);

    let renderRoute;
    if (target?.type === "activity" && saved.activitySnapshotStatus === "loading") {
      renderRoute = {type:"notification-record", notificationId, notification:item, activitySnapshotStatus:"loading"};
    } else if (target?.type === "activity" && saved.activitySnapshotStatus !== "unchanged") {
      renderRoute = {type:"notification-record", notificationId, notification:item,
        activitySnapshot:saved.activitySnapshot, activitySnapshotStatus:saved.activitySnapshotStatus || "unavailable",
        currentActivitySnapshot:saved.currentActivitySnapshot};
    } else if (target) renderRoute = {...cloneRoute(target), notificationFallback:item};
    else renderRoute = {type:"notification-record", notificationId, notification:item,
      activitySnapshotStatus:"unresolved"};

    const previousBody = elements["drawer-body"];
    const previousRoute = detailRoute;
    const previousStateBody = state.patientDetailPageBody;
    const previousStateHeading = state.patientDetailPageHeading;
    elements["drawer-body"] = body;
    state.patientDetailPageBody = body;
    state.patientDetailPageHeading = heading;
    detailRoute = {...renderRoute, patientId:state.patientId,
      notificationReadError:saved.readError || null};
    renderDetail();
    liftDetailStatus(body, meta);
    if (saved.readError && !body.querySelector(".patient-notification-read-error")) {
      const note = node("p", "patient-detail-note patient-notification-read-error", saved.readError);
      note.setAttribute("role", "status"); body.prepend(note);
    }
    elements["drawer-body"] = previousBody;
    state.patientDetailPageBody = previousStateBody;
    state.patientDetailPageHeading = previousStateHeading;
    detailRoute = previousRoute;
    return page;
  }
  function noteDetailPageUpdate(visitKey, heading, body) {
    const copy = body.cloneNode(true);
    copy.querySelectorAll(".patient-knowledge-slot,.patient-detail-update").forEach((entry) => entry.remove());
    const text = `${heading.textContent}
${copy.textContent}`;
    let announce = false;
    if (detailPageReading.visitKey !== visitKey) detailPageReading = {visitKey, text, notice:false};
    else {
      if (detailPageReading.text !== text && !suppressDetailUpdateNotice) { detailPageReading.notice = true; announce = true; }
      detailPageReading.text = text;
    }
    if (!detailPageReading.notice) return;
    const update = node("p", "patient-detail-note patient-detail-update", "The care details you are reading have been updated.");
    // 只在内容刚变化的那一次播报；之后同一次停留中的重画仍显示提示但不再播报。
    if (announce) update.setAttribute("role", "status");
    body.prepend(update);
  }
  // 院区资料（虚构机构目录）：预约详情按预约来源系统显示地址、入口、服务点、文字路线和楼层图。
  // 按产品经理评论 #4、#10、#11：文字在前，楼层图放最后；只看文字也能找到入口。读取失败时不影响页面。
  let providerSites = null;
  let providerSitesRequest = null;
  function loadProviderSites() {
    if (providerSites) return Promise.resolve(providerSites);
    if (!providerSitesRequest) {
      providerSitesRequest = Promise.resolve().then(() => fetch("/api/provider-sites"))
        .then((response) => response?.ok ? response.json() : {sites_by_system:{}})
        .then((data) => { providerSites = data?.sites_by_system || {}; return providerSites; })
        .catch(() => { providerSitesRequest = null; return {}; });
    }
    return providerSitesRequest;
  }
  function appointmentSite(activity, sites) {
    // 电话、视频或消息联系不用去现场：不显示地址、路线和楼层图，免得患者以为本该到场。
    const mode = activity?.patient_display?.contact?.mode || activity?.contact?.mode;
    const place = String(activity?.patient_display?.location || activity?.location || "");
    if (["phone", "video", "message"].includes(mode) || /^(?:by )?(?:tele)?phone\b|^video\b|^remote\b/i.test(place)) return null;
    const documents = state.view?.source_documents || {};
    const systems = new Set(list(activity?.facts).filter((fact) => fact.fact_type === "appointment")
      .map((fact) => list(documents[fact.source_key]?.source_identity)[0]).filter(Boolean));
    const matches = [...systems].map((system) => sites?.[system]).filter(Boolean);
    return matches.length === 1 && list(matches[0].sites).length === 1 ? matches[0].sites[0] : null;
  }
  // 楼层图：点图或右下角的放大按钮，在本页全屏查看；可双指缩放，也可点图在“适合屏幕”和“放大”之间切换。
  function floorPlanFigure(src, alt) {
    const figure = node("figure", "patient-site-plan");
    const image = node("img"); image.src = src; image.loading = "lazy"; image.alt = alt.replace(/\s+/g, " ");
    const zoom = node("button", "patient-site-plan-zoom"); zoom.type = "button";
    zoom.setAttribute("aria-label", "View larger floor plan"); zoom.append(icon("expand", 18));
    const open = () => openFloorPlanViewer(src, image.alt, zoom);
    image.addEventListener("click", open); zoom.addEventListener("click", open);
    figure.append(image, zoom);
    return figure;
  }
  function openFloorPlanViewer(src, alt, returnFocus) {
    const viewer = node("div", "patient-plan-viewer");
    viewer.setAttribute("role", "dialog"); viewer.setAttribute("aria-modal", "true"); viewer.setAttribute("aria-label", alt);
    const close = node("button", "patient-plan-viewer-close"); close.type = "button";
    close.setAttribute("aria-label", "Close floor plan"); close.append(icon("close", 22));
    const stage = node("div", "patient-plan-viewer-stage");
    const image = node("img"); image.src = src; image.alt = alt;
    image.addEventListener("click", () => viewer.classList.toggle("is-zoomed"));
    stage.append(image);
    const done = () => { viewer.remove(); document.removeEventListener("keydown", onKey); document.body.classList.remove("patient-plan-viewer-open"); returnFocus?.focus(); };
    const onKey = (event) => { if (event.key === "Escape") done(); };
    close.addEventListener("click", done);
    document.addEventListener("keydown", onKey);
    viewer.append(close, stage);
    document.body.append(viewer); document.body.classList.add("patient-plan-viewer-open");
    close.focus();
  }
  function fillAppointmentSite(slot, activity, addressNode = null, place = {}) {
    loadProviderSites().then((sites) => {
      if (!slot.isConnected) return;
      const site = appointmentSite(activity, sites);
      if (!site) { slot.remove(); return; }
      if (addressNode) {
        // 设计稿预约详情：Where 小节里地点名下面直接是街道地址，最后是楼层图（点开放大）。
        addressNode.textContent = [site.streetAddress, [site.postalCode, site.city].filter(Boolean).join(" ")].filter(Boolean).join(", ");
        // 入口、楼层、服务点用机构目录里的标准写法（设计稿：Main Entrance A · Ground floor · Respiratory Desk R）；
        // 只在记录里的地点确实提到目录中的入口和服务点时替换，否则保留记录原文。
        const location = textValue(place.location).toLowerCase();
        const entrance = list(site.entrances).find((item) => item.label && location.includes(item.label.toLowerCase()));
        const point = list(site.servicePoints).find((item) => item.label && item.label.toLowerCase() !== "reception" && location.includes(item.label.toLowerCase()));
        if (place.detail && entrance && point) place.detail.textContent = [entrance.label, point.floor, point.label].filter(Boolean).join(" · ");
        const plan = list(site.floorPlans).find((item) => typeof item.asset === "string" && item.asset.startsWith("/ui/sites/"));
        if (!plan) { slot.remove(); return; }
        slot.replaceChildren(floorPlanFigure(plan.asset,
          `${site.name || "Site"} ${plan.floor || ""} plan. The written place details above describe the same route.`));
        return;
      }
      const where = node("div", "patient-site-where");
      where.append(node("p", "patient-info-label", "Address"),
        node("p", "patient-site-name", site.name || ""),
        node("p", "patient-body", [site.streetAddress, [site.postalCode, site.city].filter(Boolean).join(" ")].filter(Boolean).join(", ")));
      slot.replaceChildren(node("h2", "", "Finding the place"), where);
      const points = list(site.servicePoints).filter((point) => point.directions);
      if (points.length) {
        const directions = node("div", "patient-site-directions");
        directions.append(node("p", "patient-info-label", "How to get there"));
        points.forEach((point) => directions.append(node("p", "patient-body", `${point.label}: ${point.directions}`)));
        list(site.entrances).filter((entrance) => entrance.note).forEach((entrance) => directions.append(node("p", "patient-body", entrance.note)));
        slot.append(directions);
      }
      const plan = list(site.floorPlans).find((item) => typeof item.asset === "string" && item.asset.startsWith("/ui/sites/"));
      if (plan) {
        const figure = floorPlanFigure(plan.asset,
          `${site.name || "Site"} ${plan.floor || ""} plan. The written directions above describe the same route.`);
        figure.append(node("figcaption", "", `${plan.floor || "Floor plan"} · tap the image to enlarge`));
        slot.append(figure);
      }
    });
  }
  function renderPatientDetailPage() {
    const page = detailPage("patient-generic-detail-page");
    const returnPage = patientPages.has(state.patientDetailReturnTo) ? state.patientDetailReturnTo : "home";
    const returnParams = new URLSearchParams(window.location.search);
    const back = state.patientDetailReturnRoute
      ? patientDetailPageLink("Back to previous details", state.patientDetailReturnRoute, returnPage, "patient-step-back")
      : returnPage === "update-detail" && returnParams.get("return_notification_id")
        ? pageLink("Back to the update", "update-detail")
      : pageLink(({home:"Back to your care",updates:"Back to updates",care:"Back to Learn",history:"Back to pathway",contact:"Back to Contact",
        reports:"Back to test reports",appointments:"Back to appointments",profile:"Back to health profile", "my-profile":"Back to profile"}[returnPage]
        || "Back to your care"), returnPage);
    if (returnPage === "update-detail" && returnParams.get("return_notification_id")) {
      back.href = notificationDetailHref(returnParams.get("return_notification_id"),
        returnParams.get("return_notification_page") || "updates");
    }
    page.append(detailBackLink(back));
    const {header, heading, meta} = detailPageHeader("Care details");
    const body = node("div", "patient-step-content patient-detail-content patient-content-event-content patient-generic-detail-content");
    page.append(header, body);
    const route = state.patientDetailRoute || readPatientDetailRoute(new URLSearchParams(window.location.search).get("detail_route"));
    if (!route) {
      heading.textContent = "This care detail is no longer available";
      body.append(node("p", "patient-body", "Return to your care information and choose a current item."));
      return page;
    }
    const previousBody = elements["drawer-body"];
    const previousRoute = detailRoute;
    const previousStateBody = state.patientDetailPageBody;
    const previousStateHeading = state.patientDetailPageHeading;
    elements["drawer-body"] = body;
    state.patientDetailPageBody = body;
    state.patientDetailPageHeading = heading;
    detailRoute = {...cloneRoute(route), patientId:state.patientId};
    renderDetail();
    liftDetailStatus(body, meta);
    // 设计稿预约详情在标题上方有 “APPOINTMENT DETAILS” 小标签；只在确为预约时加。
    const routeActivity = route.type === "activity" ? findActivity(route.activityId) : null;
    if (routeActivity && (returnPage === "appointments" || routeActivity.activity_type === "appointment")) {
      header.prepend(node("p", "patient-detail-eyebrow", "Appointment details"));
      const siteSlot = node("section", "patient-site-slot");
      body.append(siteSlot);
      fillAppointmentSite(siteSlot, routeActivity);
    }
    noteDetailPageUpdate(`${patientPageVisit}:${detailRouteKey(detailRoute)}`, heading, body);
    detailPageRenderedView = detailViewKey();
    if (detailRoute?.notificationReadError && !body.querySelector(".patient-notification-read-error")) {
      const note = node("p", "patient-detail-note patient-notification-read-error", detailRoute.notificationReadError);
      note.setAttribute("role", "status"); body.prepend(note);
    }
    elements["drawer-body"] = previousBody;
    state.patientDetailPageBody = previousStateBody;
    state.patientDetailPageHeading = previousStateHeading;
    detailRoute = previousRoute;
    return page;
  }
  async function markAllNotificationsRead(trigger) {
    const patientId = state.patientId;
    const context = notificationContext();
    const itemIds = new Set(patientNotifications().map((item) => item.notification_id));
    trigger.disabled = true;
    try {
      const response = await api(`/api/patients/${encodeURIComponent(patientId)}/notifications/read-all`, {method:"POST", body:"{}"});
      if (context !== notificationContext()) return;
      const acknowledged = response.read_at || (Number.isInteger(response.updated) && response.updated >= 0);
      if (!acknowledged || (response.patient_id && response.patient_id !== patientId)) throw new Error("Read status was not confirmed.");
      const confirmedAt = response.read_at || new Date().toISOString();
      patientNotifications().filter((item) => itemIds.has(item.notification_id)).forEach((item) => { item.read_at = item.read_at || confirmedAt; });
      const loadedUnread = patientNotifications().filter(notificationIsUnread).length;
      state.notifications.unread_count = Number.isInteger(response.unread_count) && response.unread_count >= 0
        ? Math.max(loadedUnread, response.unread_count) : loadedUnread;
      render();
      announce(state.notifications.unread_count ? "The earlier updates are marked as read. Newer unread updates are still shown." : "All updates are marked as read.");
    } catch (error) {
      if (context === notificationContext()) { trigger.disabled = false; announce("The updates could not be marked as read. Try again."); }
    }
  }
  function markAllNotificationsButton() {
    const markAll = button("Mark all as read", markAllNotificationsRead, "patient-link patient-notifications-mark-all");
    markAll.dataset.patientFocusKey = "notifications-mark-all-read";
    return markAll;
  }
  function renderNotificationSummary() {
    const count = notificationUnreadCount();
    if (!count && !notificationsUnavailable()) return null;
    const section = node("section", "patient-notification-summary");
    const label = count ? `${count} ${notificationsUnavailable() ? "previously unread" : "unread"} ${count === 1 ? "update" : "updates"}` : "Open updates";
    section.append(pageLink(label, "updates"));
    if (notificationsUnavailable()) section.append(notificationLoadNotice());
    return section;
  }
  function notificationLoadNotice() {
    const box = node("div", "patient-notification-load-error"); box.setAttribute("role", "status");
    box.append(node("p", "", patientNotifications().length
      ? "Updates could not be checked. The previously loaded updates are shown below; their read status may have changed. Your loaded care information is still available."
      : "Updates could not be checked. This does not mean there are no updates. Your loaded care information is still available."));
    if (!state.playbackReadOnly) box.append(button("Try loading updates again", async (trigger) => { trigger.disabled = true; await refreshPatient({quiet:true}); if (trigger.isConnected) trigger.disabled = false; }));
    return box;
  }
  function renderNotificationsPage() {
    const page = node("section", "patient-updates-page");
    if (state.notifications?.status === "not_in_snapshot") {
      page.append(emptyState("Updates are not part of this view", "You can see the care recorded at this step in Care history."));
      page.append(pageLink("View care history", "history"));
      return page;
    }
    const items = patientNotifications().slice().sort((a, b) => Number(notificationIsUnread(b)) - Number(notificationIsUnread(a)) || String(b.available_at || b.published_at || "").localeCompare(String(a.available_at || a.published_at || "")));
    const unread = notificationUnreadCount();
    page.append(node("p", "patient-page-intro", "Earlier updates may describe care that has changed."));
    const toolbar = node("div", "patient-notifications-toolbar"); toolbar.append(pageLink("See current instructions in Learn", "learn-instructions")); page.append(toolbar);
    if (notificationsUnavailable()) page.append(notificationLoadNotice());
    if (unread && !state.playbackReadOnly) toolbar.append(markAllNotificationsButton());
    if (!items.length && !notificationsUnavailable()) {
      const empty = emptyState("No updates yet", "Messages from your care team, and changes to information already shared with you (such as a moved appointment or a corrected result), will appear here.");
      empty.classList.add("patient-notifications-empty"); page.append(empty); return page;
    }
    const groups = [[true, "Unread updates"], [false, "Read updates"]];
    groups.forEach(([isUnread, heading]) => {
      const groupItems = items.filter((item) => notificationIsUnread(item) === isUnread);
      if (!groupItems.length) return;
      const group = isUnread ? node("section", "patient-notification-group") : node("details", "patient-notification-group patient-notification-group-read");
      if (isUnread) group.append(node("h2", "patient-notification-group-title", heading));
      else {
        group.open = expandedReadNotificationsPatient === state.patientId
          || (!unread && collapsedReadNotificationsPatient !== state.patientId);
        group.addEventListener("toggle", () => {
          const patientId = state.patientId;
          if (group.open) {
            if (collapsedReadNotificationsPatient === patientId) collapsedReadNotificationsPatient = null;
            // 无未读时的自动展开不记成患者的选择。
            if (unread) expandedReadNotificationsPatient = patientId;
          } else {
            collapsedReadNotificationsPatient = patientId;
            if (expandedReadNotificationsPatient === patientId) expandedReadNotificationsPatient = null;
          }
        });
        group.append(node("summary", "patient-notification-group-title", `${heading} (${groupItems.length})`));
      }
      groupItems.forEach((item) => group.append(notificationCard(item)));
      page.append(group);
    });
    return page;
  }
  function renderResultConversations(summary) {
    const items = list(summary.result_conversations);
    if (!items.length) return null;
    const section = node("section", "patient-section patient-result-conversations");
    section.append(node("h3", "", "Conversations about your results"));
    const appendConversation = (container, item) => {
      const entry = node("article", "patient-team-record-entry");
      const when = item.occurred_at || item.clinical_time;
      if (when) entry.append(node("p", "patient-completed-date", formatDate(when)));
      entry.append(node("p", "patient-body", item.patient_text));
      entry.append(node("p", "patient-detail-note", item.object_identified
        ? "The discussion is recorded here. A matching report is not available to open."
        : item.reason === "report_object_not_identified"
          ? "The note does not say which report was discussed."
          : "This note cannot be matched to a specific report shown here."));
      const sourceKeys = [...new Set(list(item.source_keys))];
      sourceKeys.forEach((sourceKey) => {
        const source = state.sources.find((record) => record.key === sourceKey);
        if (source) {
          const payload = source.sourcePayload || source.source_payload || {};
          const label = payload.completionSourceId ? "Read completion confirmation" : "Read the care note";
          entry.append(sourceLink(label, sourceKey));
        }
        else entry.append(node("p", "patient-body", "The original care note is not available here right now."));
      });
      container.append(entry);
    };
    items.slice(0, 2).forEach((item) => appendConversation(section, item));
    if (items.length > 2) {
      const more = node("div"); items.slice(2).forEach((item) => appendConversation(more, item));
      section.append(rememberedDetails("earlier-result-conversations", "Earlier conversations about results", more));
    }
    return section;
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
    const b = navigationButton("", report && !teamStatus ? reportRoute(report) : activityRoute(activity), "patient-event-button");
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
  function journeyEvents(track) {
    if (!track) return [];
    if (Array.isArray(track.journey)) return track.journey;
    const byId = new Map(list(track.activities).map((activity) => [activity.id, activity]));
    return list(track.steps).map((step) => ({...step, title:step.patient_title || step.title,
      highlights:list(step.activity_ids).flatMap((id) => list(byId.get(id)?.facts)
        .map((fact) => ({text:fact.text, activity_id:id, fact_ids:[fact.fact_id]}))).slice(0, 2)}));
  }
  function patientEventTime(event, {compact = false} = {}) {
    // 尚未发生的预约以预约时间为准；occurred_time 只是“预约是何时订的”，不能当成就诊时间显示。
    const upcomingAppointment = event.kind === "appointment" && ["planned", "waiting"].includes(event.status) && event.planned_time?.value;
    const occurred = upcomingAppointment ? null : event.occurred_time?.value;
    const planned = event.planned_time?.value;
    const value = occurred || planned;
    if (!value) return "Date and time not recorded";
    const label = compact ? formatCardDate(value) : formatDate(value);
    if (!label) return "Date and time not recorded";
    const precision = occurred ? event.occurred_time?.precision : event.planned_time?.precision;
    return precision === "month" || precision === "year" ? `${label} · time to be confirmed` : label;
  }
  // 电话、视频联系没有“地点”：记录里的 location 常写着 “Telephone”，显示成“地点：电话”会让人困惑。
  // 改为“方式”一行，优先用记录里“谁联系谁”的说法（如 “The nurse will call you.”）。
  function appointmentPlaceRow(activity, rowFn) {
    if (!activity) return null;
    const contact = display(activity).contact || activity.contact || {};
    const where = textValue(display(activity).location || activity.location);
    const phone = contact.mode === "phone" || /^(?:by )?(?:tele)?phone$/i.test(where.trim());
    const video = contact.mode === "video" || /^video(?: call)?$/i.test(where.trim());
    if (phone) return rowFn("phone", "How it happens", textValue(contact.who_contacts_whom) || "By phone");
    if (video) return rowFn("phone", "How it happens", textValue(contact.who_contacts_whom) || "By video call");
    return where ? rowFn("pin", "Where", where) : null;
  }
  // 预约记录写了结束时间（如电话时段 10:00–11:00）时显示整个时段，不只显示开始时间。
  function appointmentWindowRow(event, activity, rowFn, label) {
    const plannedStart = textValue(event.planned_time?.value).slice(0, 16);
    const fact = list(activity?.facts).filter((item) => item.fact_type === "appointment" && list(event.fact_ids).includes(item.fact_id))
      .find((item) => textValue(item.scheduled_start).slice(0, 16) === plannedStart && item.scheduled_end);
    if (!fact) return null;
    const contact = display(activity).contact || activity.contact || {};
    return rowFn("clock", contact.period_label || label, timeLabel(fact));
  }
  function patientEventStatusClass(status) {
    return ["completed", "planned", "waiting", "cancelled", "ended"].includes(status) ? `patient-event-status-${status}` : "";
  }
  function patientEventClosureNotice(event, events) {
    const closures = list(events).filter((candidate) => candidate.event_id !== event.event_id
      && list(candidate.relations).some((relation) => relation.kind === "closes-plan"
        && relation.target_event_id === event.event_id
        && relation.target_event_revision === event.event_revision));
    if (!closures.length) return null;
    const endedAt = closures.length === 1 ? patientEventTime(closures[0]) : "";
    const date = endedAt && endedAt !== "Date and time not recorded" ? ` on ${endedAt}` : "";
    return `This plan ended${date}. It is kept here for your history, not as a task to do now.`;
  }
  function patientEventItems(event, key) {
    return list(event[key]).filter((item) => item && item.text);
  }
  // 这一步的细节句子中只由“开检查/开医嘱”事实支撑的那些。
  function patientEventOrderItems(event) {
    return patientEventTypedItems(event, ["claims", "detail_sections"], ["order"]);
  }
  // 一步里只由某几类事实支撑的句子（按事实类型挑，不看措辞）。
  function patientEventTypedItems(event, fields, types) {
    const facts = new Map(activeActivities().flatMap((activity) => list(activity.facts)).map((fact) => [fact.fact_id, fact]));
    return fields.flatMap((field) => patientEventItems(event, field)).filter((item) => {
      const ids = list(item.fact_ids);
      return ids.length && ids.every((id) => types.includes(facts.get(id)?.fact_type));
    });
  }
  function patientEventNarrative(event) {
    if (event?.summary?.text) return [event.summary];
    if (event?.wording_edited) return [];
    return patientEventItems(event, "claims");
  }
  function patientEventListSection(parent, heading, items, className = "patient-event-copy") {
    const values = patientEventItems(items, "items");
    if (!values.length) return;
    const section = node("section", className);
    // 只有一句时按普通段落显示（设计稿 Overview 是段落），多句才用列表。
    section.append(node("h4", "", heading), values.length === 1 ? node("p", "patient-body", values[0].text) : listText(values.map((item) => item.text)));
    parent.append(section);
  }
  // Pathway 页按团队 Figma（ITERATION3）：从早到晚，当前一步在已完成步骤之后；每步只显示状态、日期和标题，点整张卡片进入详情页。
  // “当前一步”：还有已安排、尚未发生的步骤时取最早的一个；否则取最新的一步。
  // 设计稿的黄色变化框：这一步有已审核的变化说明（改期、更正、取消）时，在卡片和详情里先说清改了什么。
  function patientEventChangeBox(event) {
    const changes = patientEventItems(event, "changes");
    const schedule = event.schedule_change;
    if (!changes.length && !schedule?.current_start) return null;
    const box = node("div", "patient-change-box"); box.setAttribute("role", "note");
    if (schedule?.current_start && event.status !== "cancelled") {
      // 设计稿：Appointment time updated / New time 10:00 / Previously 09:20 / Date unchanged。
      const clock = (value) => textValue(value).slice(11, 16).replace(/^0/, "");
      const onlyTime = schedule.time_changed && !schedule.date_changed;
      box.append(node("p", "patient-change-title", onlyTime ? "Appointment time updated" : schedule.time_changed ? "Appointment date and time updated" : "Appointment date updated"));
      const now = node("p", "patient-change-new");
      now.append(node("span", "", onlyTime ? "New time" : "New date"), node("strong", "", onlyTime ? clock(schedule.current_start) : patientEventTime({planned_time:{value:schedule.current_start}}, {compact:true})));
      box.append(now, node("p", "patient-change-text", `Previously ${onlyTime ? clock(schedule.previous_start) : patientEventTime({planned_time:{value:schedule.previous_start}}, {compact:true})}`));
    } else {
      box.append(node("p", "patient-change-title", event.status === "cancelled" ? "Cancelled" : "Updated"));
    }
    changes.forEach((item) => box.append(node("p", "patient-change-text", item.text)));
    return box;
  }
  function currentPatientEventIndex(events) {
    const upcoming = events.findIndex((event) => ["planned", "waiting"].includes(event.status));
    return upcoming >= 0 ? upcoming : events.length - 1;
  }
  // 记录明确写了这次就诊过程已结束（首页状态 complete），且没有还没发生的步骤时，路径算已结束。
  function patientPathwayEnded(events) {
    return state.view?.patient_summary?.home?.kind === "complete"
      && !events.some((event) => ["planned", "waiting"].includes(event.status));
  }
  function renderPathwayEnd(events) {
    const end = node("section", "patient-pathway-ended");
    end.setAttribute("aria-label", "This care pathway has ended");
    end.append(node("p", "patient-pathway-eyebrow", "Pathway ended"), node("h2", "", "This care pathway has ended"));
    const description = textValue(state.view?.patient_summary?.home?.description);
    if (description) end.append(node("p", "patient-body", description));
    const actions = patientEventItems(events[events.length - 1], "actions");
    if (actions.length) {
      end.append(node("h3", "", "When to contact your care team"));
      // 和护理说明页一样：多句 “Contact your health centre if …” 合成一句引导加短列表，不逐行重复开头。
      const texts = actions.map((item) => textValue(item.text).trim()).filter(Boolean);
      end.append(...seekHelpNodes(texts, "patient-body", "patient-pathway-ended-list"));
    }
    end.append(pageLink("Contact your care team", "contact"));
    return end;
  }
  let pathwayAutoScrollVisit = -1;
  // 打开路径页时直接看到当前这一步（或结束卡），不用从最早的记录往下翻；返回时浏览器恢复原位置，不再跳。
  function scrollToCurrentPathwayStep() {
    if (currentPatientPage() !== "history" || pathwayAutoScrollVisit === patientPageVisit) return;
    const target = document.querySelector(".patient-pathway-current") || document.querySelector(".patient-pathway-ended");
    if (!target) return;
    pathwayAutoScrollVisit = patientPageVisit;
    target.scrollIntoView({block:"center", behavior:"instant"});
  }
  const PATHWAY_DONE_STATUSES = new Set(["completed", "recorded", "ended"]);
  // “需要时用药”说的是药怎么用，不是这一步的状态：医护已经给出说明（记录有发生时间）的这一步算已完成。
  function pathwayStepDone(event) {
    return PATHWAY_DONE_STATUSES.has(event?.status) || (event?.status === "conditional" && Boolean(event?.occurred_time?.value));
  }
  function pathwayStepLabel(event) {
    const status = event?.status;
    if (pathwayStepDone(event)) return "Completed step";
    return {planned:"Upcoming step", waiting:"Upcoming step", cancelled:"Cancelled", active:"Ongoing",
      in_progress:"Ongoing", conditional:"Only if needed"}[status] || "Earlier step";
  }
  function renderPatientContentHistory(patientContent) {
    const events = list(patientContent?.events);
    if (!events.length) return null;
    const section = node("section", "patient-journey patient-content-history");
    section.id = "patient-content-history";
    section.setAttribute("aria-label", "Your care timeline");
    const ended = patientPathwayEnded(events);
    const currentIndex = ended ? -1 : currentPatientEventIndex(events);
    const timeline = node("ol", "patient-story-list patient-content-event-list patient-pathway-list");
    events.map((event, index) => ({event, index})).forEach(({event, index}) => {
      const current = index === currentIndex;
      const completed = pathwayStepDone(event);
      const upcoming = ["planned", "waiting"].includes(event.status);
      const li = node("li", `patient-story-event patient-content-event${current ? " patient-pathway-current" : ""}${upcoming && !current ? " patient-pathway-upcoming" : ""}`);
      const marker = node("span", `patient-story-marker${current ? " patient-story-marker-current" : completed ? " patient-story-marker-complete" : upcoming ? " patient-story-marker-planned" : ""}`);
      marker.setAttribute("aria-hidden", "true");
      if (!current) marker.append(icon(completed ? "check" : upcoming ? "clock" : "report", 18));
      // 有统一步骤内容的一步（含医生就诊）都开标准步骤页（设计稿每页同一结构）；旧评估页只留给没有步骤内容的记录。
      const assessment = event.event_id ? null : assessmentEventForPatientRecord(event);
      const className = "patient-story-card patient-content-event-card patient-pathway-card";
      const card = assessment ? assessmentPageLink("", assessment, "history", className)
        : event.event_id ? patientEventPageLink("", event, "history", className)
        : navigationButton("", patientEventRoute(event), className);
      // 用户 2026-12-07：Pathway 卡片主要只用 Current step / Completed step。已发生的记录算 Completed step；
      // 还没发生、已取消、进行中或没写结果的步骤不能说成“已完成”，各用一个简短说法。
      const label = current ? "Current step" : pathwayStepLabel(event);
      const top = node("div", "patient-story-top");
      top.append(node("span", "patient-pathway-eyebrow", label),
        node("span", "patient-story-date", patientEventTime(event, {compact:true})));
      const copy = node("span", "patient-pathway-card-copy");
      copy.append(top, node("h3", "", event.title || "Care record"));
      const closureNotice = patientEventClosureNotice(event, events);
      if (closureNotice) copy.append(node("p", "patient-story-notice", closureNotice));
      // 设计稿：箭头在标题这一行右侧，黄色变化框在下面占满卡片宽度。
      card.append(copy, icon("arrow", 20));
      const change = current ? patientEventChangeBox(event) : null; if (change) card.append(change);
      li.append(marker, card); timeline.append(li);
    });
    if (ended) {
      section.append(timeline, renderPathwayEnd(events));
      return section;
    }
    const possible = renderPossibleNextSteps(patientContent?.possible_next);
    section.append(timeline);
    if (possible) section.append(possible);
    return section;
  }
  // “可能的下一步”（Figma 2026-12-09）：后台按维护中的一般就医流程算好（patient_content.possible_next），
  // 只用已收到的记录判断病人走到了哪一步；这是一般知识，不是为你安排的计划，页面写明还没确定。
  function renderPossibleNextSteps(possible) {
    const steps = list(possible?.steps);
    if (!steps.length) return null;
    const group = node("section", "patient-possible-steps");
    group.append(node("h2", "patient-possible-title", "Possible next steps"));
    group.append(node("p", "patient-possible-note", "These steps may be recommended later. They are not confirmed and are not a plan made for you."));
    const items = node("ol", "patient-possible-list");
    steps.forEach((step) => {
      const li = node("li", "patient-possible-item");
      li.append(node("strong", "", step.title));
      if (step.description) li.title = step.description;
      items.append(li);
    });
    group.append(items);
    if (possible.source_url) {
      const source = node("a", "patient-possible-source", possible.source_label || "Source");
      source.href = possible.source_url; source.target = "_blank"; source.rel = "noopener noreferrer";
      const line = node("p", "patient-possible-note"); line.append("General information · ", source); group.append(line);
    }
    return group;
  }
  // 说明写了有效期且已经过了：先说清它已结束，再列出当时的说明，免得患者以为现在仍照此做。
  function appendEndedInstructionNotice(parent, event) {
    if (!event?.instruction_ended_at) return;
    const notice = node("p", "patient-detail-note patient-instruction-ended");
    notice.textContent = `This instruction applied until ${formatDate(event.instruction_ended_at)}. It is no longer current. Ask your care team before following it again.`;
    parent.append(notice);
  }
  // 医护写给患者的消息原样显示（不经 AI 改写或简化）；其它语言由页面逐句直接翻译。题库的说法统一检查跳过这里的原话。
  function appendVerbatimMessage(parent, event) {
    const message = event?.verbatim_message;
    if (!message || !list(message.lines).length) return;
    const section = node("section", "patient-event-copy patient-verbatim-message");
    section.append(node("h4", "", "The message"));
    section.append(node("p", "patient-detail-note", "This is the message exactly as your care team wrote it."));
    const quote = node("blockquote", "patient-verbatim-body");
    quote.dataset.verbatim = "true";
    [message.from_line, message.subject_line].filter(Boolean).forEach((line) => quote.append(node("p", "patient-verbatim-header", line)));
    list(message.lines).forEach((line) => quote.append(node("p", "", line)));
    section.append(quote);
    parent.append(section);
  }
  function appendPatientEventDetails(parent, event, options = {}) {
    if (options.includeMetadata !== false) {
      parent.append(node("p", "patient-detail-note", event.status_label || "Status not recorded"));
      parent.append(row("calendar", "When", patientEventTime(event)));
    }
    const closureNotice = patientEventClosureNotice(event, state.view?.patient_content?.events);
    if (closureNotice && options.includeClosureNotice !== false) parent.append(node("p", "patient-detail-note", closureNotice));
    patientEventListSection(parent, "What happened", {items:patientEventNarrative(event)});
    appendEndedInstructionNotice(parent, event);
    appendVerbatimMessage(parent, event);
    patientEventListSection(parent, event.instruction_ended_at ? "What the instruction said" : "What you need to do", {items:patientEventItems(event, "actions")});
    patientEventListSection(parent, "What you are waiting for", {items:patientEventItems(event, "waiting")});
    patientEventListSection(parent, "Earlier plan details", {items:patientEventItems(event, "historical_plan_details")});
    patientEventListSection(parent, "More details", {items:patientEventItems(event, "detail_sections")});
    const missing = list(event.missing_fields).filter((item) => item?.field || item?.reason);
    if (missing.length) patientEventListSection(parent, "Not recorded in this care record", {items:missing.map((item) => ({text:item.reason || item.field}))}, "patient-event-copy patient-event-missing");
    if (event.legacy_detail_route) parent.append(navigationButton("Open related care details", event.legacy_detail_route));
    const explanation = knowledgeSlot(event); if (explanation) parent.append(explanation);
    if (list(event.source_keys).length) parent.append(sourceDisclosure(event.source_keys, () => openPatientEvent(event)));
  }
  function renderPatientEventDetails(event, trigger) {
    showDrawer(event.title || "Care record", "Care history", trigger);
    appendPatientEventDetails(elements["drawer-body"], event);
  }
  function renderPatientEventPage() {
    const page = detailPage();
    const requestedReturn = new URLSearchParams(window.location.search).get("return_to");
    const returns = ["history", "home", "contact", "updates"];
    const returnPage = returns.includes(requestedReturn)
      ? requestedReturn : returns.includes(state.patientDetailReturnTo) ? state.patientDetailReturnTo : "home";
    const event = patientContentEvent(state.patientContentEventId);
    // 医护消息不论从哪里打开都是同一个消息页（发信人在上，原话逐行在下）。
    if (event?.kind === "message" && list(event.verbatim_message?.lines).length) {
      page.append(detailBackLink(pageLink({contact:"Back to messages", history:"Back to pathway", updates:"Back to updates"}[returnPage] || "Back to Home", returnPage)));
      return renderOpenMessage(page, event, returnPage);
    }
    page.append(detailBackLink(pageLink({history:"Back to pathway", contact:"Back to Contact", updates:"Back to updates"}[returnPage] || "Back to Home", returnPage)));
    if (!event) {
      page.append(emptyState("This care step is no longer available", "Return to your care pathway to choose another step."));
      return page;
    }
    // 设计稿步骤页：与 Pathway 页同一套状态（当前一步为 Current，做完的为 Completed），胶囊标签加 “4 February 2026 · 8:15”。
    const allEvents = list(state.view?.patient_content?.events);
    // 与 Pathway 页同一判断：路径已结束时没有“当前一步”，最后一步也标 Completed。
    const isCurrent = !patientPathwayEnded(allEvents) && allEvents[currentPatientEventIndex(allEvents)]?.event_id === event.event_id;
    const badgeText = isCurrent ? "Current" : {"Completed step":"Completed", "Upcoming step":"Upcoming", "Earlier step":"Earlier"}[pathwayStepLabel(event)] || pathwayStepLabel(event);
    const badgeClass = isCurrent ? "patient-step-badge-current" : pathwayStepDone(event) ? "patient-step-badge-completed" : "";
    // 设计稿 2026-12-09：从首页 “View care instructions” 打开居家护理说明步骤时，整页就是 “Home care instructions”
    // （与 Learn 同一份内容）；从 Pathway 打开仍是这一步自己的步骤页。
    const careParts = returnPage === "home" && homeCareStep(event) ? homeCareParts(allEvents, event, state.view?.patient_summary) : null;
    const {header} = detailPageHeader(careParts ? "Home care instructions" : event.title || "Care record", {
      status:node("span", `patient-story-status patient-step-badge ${badgeClass}`, badgeText),
      time:patientEventTime(event).replace(/^[A-Z][a-z]+day /, "").replace(/ at (\d)/, " · $1"),
      notice:patientEventClosureNotice(event, state.view?.patient_content?.events),
    });
    page.append(header);
    // 来源记录被修订或更正过：如实写一行“谁在什么时候更新了这份记录”（后端固定句式），不用黄框打扰；
    // 是否值得另发通知由通知规则按患者能看到的内容判断。
    list(event.record_updates).forEach((item) => { if (textValue(item?.text)) page.append(node("p", "patient-record-update", textValue(item.text))); });
    const content = node("div", "patient-step-content patient-detail-content patient-content-event-content");
    // 尚未发生的预约按设计稿“预约详情”排（apptB）：小标签、右上角关闭，再按图标小节列出
    // 预约时间、要带的东西、怎么准备、医护人员、地点和楼层图；为什么约、原始记录收进 Clinical Notes。
    const appointment = event.kind === "appointment" && ["planned", "waiting"].includes(event.status) ? patientEventActivity(event) : null;
    // 设计稿的“详情”样式：右上角关闭、小标签、不放返回链接和状态胶囊。即将到来的预约总是这样；
    // 其它步骤从首页打开时也这样（设计稿 homeCare），从 Pathway 打开时保留状态和日期。
    const asDetail = (eyebrow) => {
      page.querySelector(":scope > .patient-step-back")?.remove();
      const close = pageLink("", returnPage);
      close.className = "patient-detail-close";
      close.querySelector("svg")?.remove();
      close.append(icon("close", 22));
      close.setAttribute("aria-label", {history:"Close and go back to pathway", contact:"Close and go back to Contact", updates:"Close and go back to updates"}[returnPage] || "Close and go back to Home");
      header.prepend(close, node("p", "patient-detail-eyebrow", eyebrow));
      header.querySelector(".patient-step-meta")?.remove();
      header.classList.add("patient-appointment-heading");
    };
    if (appointment) {
      // 从 Pathway 打开时按设计稿步骤页（influenza-more details-step2 upcoming）：保留返回链接、Current 标签和日期，
      // 先 Overview，再预约小节；从首页等处打开仍是“预约详情”样式（右上角关闭）。
      const stepPage = returnPage === "history";
      if (!stepPage) asDetail("Appointment details");
      appendAppointmentSections(content, event, appointment);
      appendPatientStepSections(content, event, {appointment:true, stepPage});
    } else {
      if (returnPage === "home") asDetail(patientEventEyebrow(event));
      appendPatientStepSections(content, event, {careParts});
    }
    page.append(content);
    return page;
  }
  // 从首页打开的步骤详情上方的小标签（设计稿：APPOINTMENT DETAILS / CARE INSTRUCTIONS）。
  function patientEventEyebrow(event) {
    if (event.kind === "appointment") return "Appointment details";
    if (event.kind === "medication") return "Medicine details";
    if (event.kind === "message") return "Message";
    if (["result", "test", "report"].includes(event.kind)) return "Test details";
    return homeCareStep(event) ? "Care instructions" : "Step details";
  }
  // 预约详情的一个图标小节：大写小标题，下面是一段文字或要点列表。
  function appointmentSection(iconName, label, ...children) {
    const section = node("section", "patient-appointment-section");
    const heading = node("h2", "patient-appointment-label");
    heading.append(icon(iconName, 20), node("span", "", label));
    section.append(heading, ...children.filter(Boolean));
    return section;
  }
  function appointmentBullets(items) {
    const ul = node("ul", "patient-appointment-list");
    items.forEach((item) => ul.append(node("li", "", textValue(item.text))));
    return ul;
  }
  // 把这一步“要做的事”按设计稿小节归类。只按固定说法的开头分组，句子本身原样显示，不拆不改；
  // 已在时间、地点小节里显示的固定句（到达时间、地点、“已预约”状态句）不重复。
  function appointmentActionGroups(event) {
    const bring = [], prepare = [], questions = [], help = [];
    patientEventItems(event, "actions").forEach((item) => {
      const text = textValue(item.text).trim();
      if (item.phrase === "appointment" && /^(?:Please arrive at|Place:|.+: (?:booked|confirmed|planned)\.$)/.test(text)) return;
      (/^Bring\b/i.test(text) ? bring
        : /^For (?:booking )?changes\b|^For .*questions\b|^If no (?:call|message)\b|\bif (?:you have not|no call|the call has not)\b/i.test(text) ? questions
        : /^(?:Contact\b.*\bif\b|In case of\b|Call (?:112|116117)\b|If\b)|\bcall (?:112|116117)\b/i.test(text) ? help
        : prepare).push(item);
    });
    return {bring, prepare, questions, help};
  }
  // 预约记录里写明的医护人员（如 “General practitioner Dr Matti Korhonen”）；没写就不显示这一节。
  function appointmentClinician(event) {
    const ids = new Set(list(event.fact_ids));
    const names = activeActivities().flatMap((activity) => list(activity.facts))
      .filter((fact) => ids.has(fact.fact_id))
      .flatMap((fact) => list(fact.details).filter((detail) => /^(?:clinician|practitioner|performer)$/i.test(textValue(detail.name))).map((detail) => textValue(detail.value).trim()))
      .filter(Boolean);
    return [...new Set(names)][0] || "";
  }
  // 设计稿的医护人员写法：“Doctor Matti Korhonen”“Nurse Laura Korhonen”——职称和 “Dr” 只留一个通俗称呼。
  function plainClinicianName(text) {
    // “名字, 职务”（如 “Laura Korhonen, registered nurse”“Dr Matti Korhonen, general practitioner”）写成通俗称呼。
    const value = textValue(text).trim();
    const named = value.match(/^(?:dr\.?\s+)?([^,]+?),\s*(registered nurse|nurse|general practitioner|physician|doctor)$/i);
    if (named) return `${/nurse/i.test(named[2]) ? "Nurse" : "Doctor"} ${named[1].trim()}`;
    return value
      .replace(/^(?:general practitioner|physician|doctor)\s+(?:dr\.?\s+)?/i, "Doctor ")
      .replace(/^dr\.?\s+/i, "Doctor ")
      .replace(/^(?:registered\s+)?nurse\s+/i, "Nurse ");
  }
  function appendAppointmentSections(content, event, appointment) {
    const change = patientEventChangeBox(event); if (change) content.append(change);
    const plannedStart = textValue(event.planned_time?.value).slice(0, 16);
    // 设计稿：电话、视频和到场的预约，时间小节都叫 “Appointment time”（电话、视频写出整个时段）。
    const windowRow = appointmentWindowRow(event, appointment, (iconName, label, value) => ({label, value}), "Appointment time");
    // 到达时间取这一步最新那版预约事实自己的到达时间；旧版本的到达时间不当作现在的安排。
    const latestFact = list(appointment.facts).filter((fact) => fact.fact_type === "appointment" && list(event.fact_ids).includes(fact.fact_id))
      .find((fact) => textValue(fact.scheduled_start).slice(0, 16) === plannedStart);
    const arrive = latestFact?.arrival_time ? formatDate(latestFact.arrival_time).replace(/^.* at /, "") : "";
    // 设计稿预约详情一律叫 “Appointment time”（电话预约也是），时段原样写出。
    const timeSection = appointmentSection("clock", "Appointment time",
      node("p", "patient-appointment-value", windowRow?.value || patientEventTime(event)),
      arrive ? node("p", "patient-appointment-arrive", `Please arrive at ${arrive}.`) : null);
    content.append(timeSection);
    const groups = appointmentActionGroups(event);
    // 预约系统给了结构化的“携带物品 / 准备事项”时，以它为准（短条目），不再列出意思相同的长句。
    const structured = (name) => {
      const raw = list(latestFact?.details).find((detail) => textValue(detail.name) === name)?.value;
      try { const items = JSON.parse(textValue(raw)); return Array.isArray(items) ? items.map((text) => ({text})) : []; }
      catch { return []; }
    };
    const bring = structured("bringItems").length ? structured("bringItems") : groups.bring;
    const prepare = structured("preparationItems").length ? structured("preparationItems") : groups.prepare;
    const questions = groups.questions;
    if (bring.length) content.append(appointmentSection("info", "Bring with you", appointmentBullets(bring)));
    if (prepare.length) content.append(appointmentSection("help", "How to prepare for the appointment", appointmentBullets(prepare)));
    const clinician = textValue(list(latestFact?.details).find((detail) => textValue(detail.name) === "clinician")?.value).trim()
      || appointmentClinician(event);
    if (clinician) content.append(appointmentSection("stethoscope", "Healthcare professional", node("p", "patient-appointment-value", plainClinicianName(clinician))));
    const place = appointmentPlaceRow(appointment, (iconName, label, value) => ({iconName, label, value:textValue(value)}));
    if (place) {
      const parts = place.label === "Where" ? place.value.split(",").map((part) => part.trim()).filter(Boolean) : [place.value];
      const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);
      // 设计稿：电话、视频预约也放在最后的 “Where” 里，写 “Phone appointment”；记录里“谁联系谁”的原句在下一行。
      const remote = place.label !== "Where";
      const remoteName = /video/i.test(place.value) ? "Video appointment" : "Phone appointment";
      const section = remote
        ? appointmentSection("phone", "Where", node("p", "patient-appointment-place", remoteName),
          /^By (?:phone|video call)$/i.test(place.value) ? null : node("p", "patient-appointment-value", place.value))
        : appointmentSection(place.iconName, place.label, node("p", "patient-appointment-place", parts[0]));
      const address = node("p", "patient-appointment-address");
      if (!remote) section.append(address);
      const detail = !remote && parts.length > 1 ? node("p", "patient-appointment-value", parts.slice(1).map(capital).join(" · ")) : null;
      if (detail) section.append(detail);
      content.append(section);
      if (place.label === "Where") {
        const siteSlot = node("div", "patient-site-slot patient-appointment-site");
        section.append(siteSlot);
        fillAppointmentSite(siteSlot, appointment, address, {detail, location: place.value});
      }
    }
    // 电话、视频预约的详情按设计稿不放“何时求助”（这些句子在护理说明里）；到场的预约仍保留。
    if (groups.help.length && (!place || place.label === "Where")) content.append(appointmentSection("pulse", "When to seek help",
      ...seekHelpNodes(groups.help.map((item) => textValue(item.text).trim()), "patient-appointment-value", "patient-appointment-list")));
    if (questions.length) content.append(appointmentSection("phone", "Changes or questions", appointmentBullets(questions)));
  }

  // 一个步骤对应的预约活动：含这一步预约事实的唯一活动；找不到或不唯一时不猜。
  function patientEventActivity(event) {
    const ids = new Set(list(event.fact_ids));
    const matches = activeActivities().filter((activity) => list(activity.facts)
      .some((fact) => ids.has(fact.fact_id) && fact.fact_type === "appointment"));
    if (matches.length === 1) return matches[0];
    // 同一步也可能引用“已预约的医生”这类附带事实（另一条活动）：只留预约时间与这一步计划时间相同的那条。
    const plannedStart = textValue(event.planned_time?.value).slice(0, 16);
    const timed = plannedStart ? matches.filter((activity) => list(activity.facts).some((fact) => ids.has(fact.fact_id)
      && fact.fact_type === "appointment" && textValue(fact.scheduled_start).slice(0, 16) === plannedStart)) : [];
    return timed.length === 1 ? timed[0] : null;
  }
  // Clinical Notes 的结构化分节（服务端按名称表从结构化事实排好，见 clinical_notes.py）：
  // 标签-数值表格、结果标签、✓/✗ 决定列表、检查目标列表。标题是界面固定句子。
  const NOTE_SECTION_HEADINGS = {
    measurements:"Measurements", tests_ordered:"Tests ordered", sample_tested_for:"What was the sample tested for?",
    why_test:"Why was the test taken?", sample_information:"Sample information", test_results:"Test results",
    treatment_decision:"What was decided about your treatment?"};
  function noteSectionFactIds(event, keys = null) {
    return new Set(list(event.note_sections).filter((section) => !keys || keys.includes(section.key))
      .flatMap((section) => list(section.fact_ids)));
  }
  function appendNoteSection(parent, section) {
    const heading = NOTE_SECTION_HEADINGS[section.key];
    if (!heading) return;
    const box = node("section", `patient-event-copy patient-note-section patient-note-${section.type}`);
    box.append(node("h4", "", heading));
    if (section.intro) box.append(node("p", "patient-body", section.intro));
    if (section.text) box.append(node("p", "patient-body", section.text));
    if (section.type === "list" && list(section.items).length) box.append(listText(list(section.items)));
    if (section.type === "table" || section.type === "results") {
      const table = node("dl", "patient-note-table");
      list(section.rows).forEach((row) => {
        const line = node("div", "patient-note-row");
        const value = node("dd", "");
        if (section.type === "results") value.append(node("span", `patient-result-badge patient-result-${row.tone === "positive" ? "positive" : "neutral"}`, row.value));
        else value.textContent = textValue(row.value);
        line.append(node("dt", "", row.label), value);
        table.append(line);
      });
      box.append(table);
    }
    if (section.type === "decisions") {
      const ul = node("ul", "patient-note-decisions");
      list(section.rows).forEach((row) => {
        const li = node("li", `patient-note-decision patient-note-decision-${row.tone === "yes" ? "yes" : "no"}`);
        li.append(icon(row.tone === "yes" ? "check" : "close", 18), node("span", "", row.text));
        ul.append(li);
      });
      box.append(ul);
    }
    if (section.note) box.append(node("p", "patient-body", section.note));
    if (section.image?.url) {
      const img = node("img", "patient-note-image");
      img.src = section.image.url; img.alt = textValue(section.image.alt); img.loading = "lazy";
      box.append(img);
    }
    parent.append(box);
  }
  // 步骤详情页（2026-12-03 按团队 Figma）：先 Overview，再本人要做的事和接下来会发生什么；
  // 其余记录内容收进 “Clinical Notes” 折叠区，来源入口也放在里面。内容本身不删减。
  function appendPatientStepSections(parent, event, options = {}) {
    // Overview 放审核过的概述；没有概述时取前两句记录（设计稿 Overview 为两三句），
    // 连记录句也没有时取第一条细节。用过的句子不在 Clinical Notes 里重复，其余内容不丢。
    // 预约状态句（“Doctor's appointment, …: completed.”）不进 Overview：状态和时间已在标题下的标签里（设计稿）。
    const statusLine = (item) => item?.phrase === "appointment" && /: (?:completed|booked)\.$/.test(textValue(item.text));
    const shownWaiting = new Set();
    // 已排进 Clinical Notes 表格或“接下来”的句子（测量值、开出的检查）不拿来做 Overview。
    const inTables = noteSectionFactIds(event, ["measurements", "tests_ordered", "sample_tested_for"]);
    const tabledLine = (item) => !event?.summary?.text && list(item?.fact_ids).length && list(item.fact_ids).every((id) => inTables.has(id));
    let narrative = patientEventNarrative(event).filter((item) => !statusLine(item) && !tabledLine(item)).slice(0, event?.summary?.text ? 1 : 2);
    // 已完成的步骤优先用依据“已执行”事实的那条细节，避免用“已预约”的旧句概括一件已经做完的事。
    const factStatus = new Map(activeActivities().flatMap((activity) => list(activity.facts)).map((fact) => [fact.fact_id, fact.status]));
    const details = patientEventItems(event, "detail_sections");
    const performed = event.status === "completed"
      ? details.find((item) => list(item.fact_ids).some((id) => ["performed", "completed", "final"].includes(factStatus.get(id)))) : null;
    const detailLead = !narrative.length && !event.wording_edited ? (performed ? [performed] : details.slice(0, 1)) : [];
    narrative = narrative.length ? narrative : detailLead;
    let overview = narrative.length > 1 ? [{text:narrative.map((item) => textValue(item.text).trim()).join(" ")}] : narrative;
    // 医生确诊并决定居家护理的一步：Overview 用固定的两句概述（设计稿 “The doctor confirmed influenza A …”），
    // 原来的概述移进 Clinical Notes 的 “What was recorded”，内容不丢。
    const fullSummary = event.care_summary && !options.careParts ? overview : [];
    if (event.care_summary && !options.careParts) overview = [{text:event.care_summary}];
    // 居家护理说明页（options.careParts）：概述、要做的事、何时求助按 “Home care instructions” 排，
    // 不再另列 Overview 和 “What you need to do”；记录原文仍在下面的 Clinical Notes。
    const care = options.careParts;
    if (care) {
      const change = patientEventChangeBox(event); if (change) parent.append(change);
      const prose = node("section", "patient-home-care patient-step-care");
      // 没有审核过的概述时，开头用与 Overview 相同的记录句，内容不因换排法而丢失。
      appendHomeCareParts(prose, {...care, intro:care.intro || overview.map((item) => textValue(item.text).trim()).join(" ")});
      parent.append(prose);
    } else if (!options.appointment) {
      const change = patientEventChangeBox(event); if (change) parent.append(change);
      patientEventListSection(parent, "Overview", {items:overview});
    } else if (options.stepPage) {
      // 步骤页样式的预约：Overview 放在最前（变化黄框之后），不再收进 Clinical Notes。
      const lead = node("div");
      patientEventListSection(lead, "Overview", {items:overview});
      const change = parent.querySelector(":scope > .patient-change-box");
      if (change) change.after(...lead.childNodes); else parent.prepend(...lead.childNodes);
    }
    // 检查结果按设计稿放在页面上（不收进 Clinical Notes）：每项一行，右边是检出与否的标签。
    if (!options.appointment && !care) list(event.note_sections).filter((section) => section.key === "test_results").forEach((section) => appendNoteSection(parent, section));
    appendEndedInstructionNotice(parent, event);
    appendVerbatimMessage(parent, event);
    // 医生给出治疗决定的一步（设计稿 Doctor Confirms Influenza A）：要做的事分成“在家怎么护理”和“什么时候联系卫生中心”，
    // 句子原样，只按开头分组（与首页护理说明同一判断）。
    const decided = list(event.note_sections).some((section) => section.key === "treatment_decision");
    if (!options.appointment && !care && decided && !event.instruction_ended_at) {
      const texts = careActionTexts(event);
      patientEventListSection(parent, "How should you care for yourself at home?", {items:texts.filter((text) => !SEEK_HELP_TEXT.test(text)).map((text) => ({text}))});
      const help = texts.filter((text) => SEEK_HELP_TEXT.test(text));
      if (help.length) {
        const section = node("section", "patient-event-copy");
        section.append(node("h4", "", "When should you contact the health centre?"), ...seekHelpNodes(help, "patient-body", "patient-bullets"));
        parent.append(section);
      }
    } else if (!options.appointment && !care) patientEventListSection(parent, event.instruction_ended_at ? "What the instruction said" : "What you need to do", {items:patientEventItems(event, "actions")});
    // 预约详情页的时间小节已说明在等什么，不再重复 “What happens next?”。
    // 已完成的一步没有“在等什么”时，按设计稿（医生就诊 → 采集 PCR 样本）用这一步记录里开出的检查说明接下来的事；
    // 只取本步骤自己的 order 事实所对应的句子，不另写内容。这些句子不再在 Clinical Notes 里重复。
    // 只用于评估这一步：检查是评估的结果；取样等步骤里的“已开检查”是在这一步之前发生的，不算“接下来”。
    const ordered = event.kind === "assessment" && !patientEventItems(event, "waiting").length && pathwayStepDone(event)
      ? patientEventOrderItems(event) : [];
    const resultNext = (event.kind === "result" || event.step_key === "specimen_collection") && pathwayStepDone(event) && !patientEventItems(event, "waiting").length
      ? pendingWorkPlan(list(state.view?.patient_content?.events), event).map((text) => ({text})) : [];
    if (!options.appointment) patientEventListSection(parent, "What happens next?", {items:patientEventItems(event, "waiting").length ? patientEventItems(event, "waiting") : ordered.length ? ordered : resultNext});
    // 设计稿 “What happens while you wait?”：医生就诊时写下的“看完报告会怎样联系你”这类工作安排，
    // 原样取自记录（只认 work_plan 事实），不再收在 Earlier plan details 里。
    const whileWaiting = event.kind === "assessment" && !options.appointment ? patientEventTypedItems(event, ["historical_plan_details", "detail_sections"], ["work_plan"]) : [];
    patientEventListSection(parent, "What happens while you wait?", {items:whileWaiting});
    whileWaiting.forEach((item) => shownWaiting.add(textValue(item.text)));    const notes = node("details", "patient-clinical-notes");
    const stableKey = JSON.stringify([state.view?.patient_id || state.patientId, "clinical-notes", event.event_id, event.event_revision || ""]);
    notes.dataset.patientSection = stableKey;
    notes.open = expanded.has(stableKey);
    notes.addEventListener("toggle", () => { if (notes.open) expanded.add(stableKey); else expanded.delete(stableKey); });
    const summary = node("summary", "patient-clinical-notes-summary");
    summary.append(node("span", "", "Clinical Notes"), icon("chevron", 20));
    notes.append(summary);
    const body = node("div", "patient-clinical-notes-body");
    if (options.appointment && !options.stepPage) patientEventListSection(body, "Why this appointment", {items:overview});
    // 结构化分节在前；用进分节的事实，其原句不再在下面的列表里重复。
    list(event.note_sections).filter((section) => section.key !== "test_results").forEach((section) => appendNoteSection(body, section));
    const tabled = noteSectionFactIds(event);
    const covered = (item) => list(item.fact_ids).length && list(item.fact_ids).every((id) => tabled.has(id));
    const shown = new Set(narrative.map((item) => textValue(item?.text)));
    // 人工清空过说明时，旧自动文字不能从这里回来。
    // 审核过的概述取代自动生成的记录句，二者不并列显示。
    const recorded = event.wording_edited || event.summary?.text ? []
      : patientEventItems(event, "claims").filter((item) => !shown.has(textValue(item.text)) && !covered(item) && !statusLine(item));
    patientEventListSection(body, event.kind === "assessment" && list(event.note_sections).length ? "Clinical observations" : "What was recorded", {items:[...fullSummary, ...recorded]});
    ordered.forEach((item) => shown.add(textValue(item.text)));
    patientEventListSection(body, "More details", {items:patientEventItems(event, "detail_sections").filter((item) => !shown.has(textValue(item.text)) && !covered(item))});
    patientEventListSection(body, "Earlier plan details", {items:patientEventItems(event, "historical_plan_details").filter((item) => !shownWaiting.has(textValue(item.text)))});
    const missing = list(event.missing_fields).filter((item) => item?.field || item?.reason);
    if (missing.length) patientEventListSection(body, "Not recorded in this care record", {items:missing.map((item) => ({text:item.reason || item.field}))}, "patient-event-copy patient-event-missing");
    if (event.legacy_detail_route) body.append(navigationButton("Open related care details", event.legacy_detail_route));
    if (list(event.source_keys).length) body.append(sourceDisclosure(event.source_keys, () => openPatientEvent(event)));
    if (body.childNodes.length) { notes.append(body); parent.append(notes); }
    parent.append(termHelpSlot(parent, event.event_id || event.title || "step"));
    const explanation = knowledgeSlot(event); if (explanation) parent.append(explanation);
  }
  function renderJourney(tracks) {
    const section = node("section", "patient-journey"); section.id = "patient-journey";
    section.append(node("p", "patient-card-eyebrow", "Your journey"), node("h2", "", "Your care pathway"),
      node("p", "patient-section-intro", "See what happened in your care. Open a step to read more."));
    const useful = tracks.filter((t) => t.id !== "general");
    const ordered = [...useful, ...tracks.filter((t) => t.id === "general")];
    const patientKey = state.view?.patient_id || state.patientId;
    const current = currentSummary(state.view?.patient_summary || {});
    state.activeTrack = selectedCareTracks.get(patientKey) || current.home.track_id || current.current_stage?.track_id || ordered[0]?.id;
    if (!ordered.some((t) => t.id === state.activeTrack)) state.activeTrack = ordered[0]?.id;
    const tabs = node("div", "patient-care-tabs"); tabs.setAttribute("role", "tablist"); tabs.setAttribute("aria-label", "Your care pathways");
    const panel = node("div", "patient-journey-panel"); panel.setAttribute("role", "tabpanel"); panel.id = "patient-journey-panel";
    function selectTrack(track) {
      state.activeTrack = track.id; selectedCareTracks.set(patientKey, track.id); panel.replaceChildren();
      [...tabs.children].forEach((tab) => { const active = tab.dataset.track === track.id; tab.setAttribute("aria-selected", String(active)); tab.tabIndex = active ? 0 : -1; if (active) panel.setAttribute("aria-labelledby", tab.id); });
      if (track.id === "general") panel.append(node("p", "patient-section-intro", "Background information recorded by your care team."));
      const byId = new Map(list(track.activities).map((a) => [a.id, a]));
      const events = journeyEvents(track);
      const timeline = node("ol", "patient-story-list");
      const shownExplanations = new Set();
      events.forEach((event) => timeline.append(journeyCard(event, byId, shownExplanations, track.id)));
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
  function journeyCard(event, byId, shownExplanations, trackId) {
    const li = node("li", `patient-story-event${event.kind ? ` patient-story-${event.kind}` : ""}`);
    const card = node("article", "patient-story-card");
    const disclosure = node("details", "patient-story-disclosure");
    const stableKey = event.id ? JSON.stringify([state.view?.patient_id || state.patientId, "journey", trackId, event.id]) : null;
    if (stableKey) {
      disclosure.dataset.patientSection = stableKey;
      disclosure.open = expanded.has(stableKey);
      disclosure.addEventListener("toggle", () => {
        // Detached cards can emit a delayed toggle after a fresh render. They
        // must not overwrite the patient's latest choice for the same event.
        if (!disclosure.isConnected) return;
        if (disclosure.open) expanded.add(stableKey); else expanded.delete(stableKey);
      });
    }
    const summary = node("summary", "patient-story-summary");
    const top = node("div", "patient-story-top");
    const when = journeyTiming(event);
    const assessmentNote = journeyAssessmentNote(event, byId);
    const teamContext = careTeamEventContext(event, byId);
    const closureNotice = careTeamEventClosureNotice(teamContext, byId);
    const status = teamContext.state || (assessmentNote ? "Earlier assessment" : event.status_label);
    const completed = !teamContext.state && !assessmentNote && event.kind === "completed";
    const planned = !teamContext.state && !assessmentNote && ["planned", "scheduled"].includes(event.kind);
    const tone = completed ? "complete" : planned ? "planned" : "recorded";
    const marker = node("span", `patient-story-marker patient-story-marker-${tone}`); marker.setAttribute("aria-hidden", "true");
    marker.append(icon(completed ? "check" : planned ? "calendar" : "report", 18));
    const badge = node("span", `patient-story-status patient-story-status-${tone}`, status || "Care record");
    if (completed) badge.prepend(icon("check", 14));
    top.append(badge);
    if (when) { const date = node("span", "patient-story-date"); date.append(icon("calendar", 15), node("span", "", when)); top.append(date); }
    summary.append(top, node("h3", "", event.title || event.patient_title || "Your care"));
    if (closureNotice) summary.append(node("p", "patient-story-notice", closureNotice));
    if (assessmentNote) summary.append(node("p", "patient-story-notice", assessmentNote));
    if (event.status_note && event.status_note !== assessmentNote) summary.append(node("p", "patient-story-notice", event.status_note));
    const highlights = list(event.highlights).filter((item) => item.text).filter((item) => {
      // The relationship note already explains the old suspicion without
      // presenting that assessment as the current result or diagnosis.
      return !(event.status_note && /later (?:assessment confirmed it|test)/i.test(event.status_note) && item.kind === "diagnosis");
    });
    const body = node("div", "patient-story-content");
    let bodyBuilt = false;
    let summaryWords = null;
    let firstCareTeamRecord = null;
    const renderHighlight = (item, index) => {
      const row = node("div", "patient-story-highlight");
      const factIds = list(item.fact_ids);
      const activity = byId.get(item.activity_id);
      const records = careTeamRecordsFor(activity, factIds);
      const teamIds = new Set(records.flatMap((record) => record.fact_ids));
      if (factIds.length && factIds.every((id) => teamIds.has(id))) {
        const record = combinedCareTeamRecord(activity, records);
        if (item.title && item.title !== event.title) row.append(node("p", "", item.title));
        const words = compactLanguageHelp(item, `journey-${entityKey(event)}-${entityKey(item)}-${sortedIds(factIds).join("|")}`,
          [item.title && item.title !== event.title ? item.title : ""]);
        if (words) { if (index === 0) summaryWords = words; else row.append(words); }
        row.append(node("span", "patient-story-item-status", careTeamState(activity, factIds) || "Care record"));
        return {row, record};
      }
      const factId = factIds.length === 1 ? factIds[0] : null;
      const fact = list(activity?.facts).find((entry) => entry.fact_id === factId);
      // The event may describe a completed/replaced arrangement or an earlier
      // assessment. Its scoped wording must not be overwritten by the owning
      // activity's broader, current wording.
      const eventCopy = item.kind === "appointment" || activity?.recorded_arrangement_references?.[factId]
        || activity?.recorded_assessment_references?.[factId] || /Completion record:/i.test(fact?.text || "");
      const checkedCopy = !eventCopy && factId ? activity?.patient_display?.fact_copy?.[factId] : null;
      row.append(node("p", "", checkedCopy || item.text));
      const words = compactLanguageHelp(item, `journey-${entityKey(event)}-${entityKey(item)}-${sortedIds(factIds).join("|")}`,
        [checkedCopy || item.text]);
      if (words) { if (index === 0) summaryWords = words; else row.append(words); }
      const itemStatus = careTeamRecordsFor(activity).length ? "Recorded information" : item.status_label;
      const repeatedReportStatus = itemStatus === "Report available";
      if (itemStatus && !repeatedReportStatus && itemStatus !== event.status_label && !["Recorded", "Recorded by your care team"].includes(itemStatus)) {
        const oldInstruction = itemStatus === "No longer current" && item.kind === "instruction";
        row.prepend(node("span", `patient-story-item-status${oldInstruction ? " patient-story-item-status-history" : ""}`,
          oldInstruction ? "Earlier instruction · No longer current" : assessmentNote && /diagnosis/i.test(itemStatus) ? "Assessment recorded at the time" : itemStatus));
      }
      return {row, record: null};
    };
    const firstHighlight = highlights[0] ? renderHighlight(highlights[0], 0) : null;
    if (firstHighlight) {
      summary.append(firstHighlight.row);
      firstCareTeamRecord = firstHighlight.record;
    }
    if (event.timing_note && event.kind !== "reported_history") summary.append(node("p", "patient-story-timing-note", event.timing_note));
    if (["planned", "earlier_plan"].includes(event.kind)) {
      if (event.contact?.who_contacts_whom) summary.append(node("p", "patient-story-arrangement", event.contact.who_contacts_whom));
      if (event.location && !/^telephone\s*$/i.test(event.location)) summary.append(node("p", "patient-story-arrangement", event.location));
    }
    const toggle = node("span", "patient-story-toggle");
    toggle.append(node("span", "patient-story-show", "More about this step"), node("span", "patient-story-hide", "Show less"), icon("chevron", 18)); summary.append(toggle);
    const buildBody = () => {
      if (bodyBuilt) return;
      bodyBuilt = true;
      if (firstCareTeamRecord) body.append(button("View care-team record", (b) => openCareTeamRecord(firstCareTeamRecord, b)));
      const remaining = node("div", "patient-story-highlights");
      highlights.slice(1, 3).forEach((item, offset) => {
        const rendered = renderHighlight(item, offset + 1);
        if (rendered.record) rendered.row.append(button("View care-team record", (b) => openCareTeamRecord(rendered.record, b)));
        remaining.append(rendered.row);
      });
      if (remaining.childNodes.length) body.append(remaining);
      const route = journeyRoute(event, byId, trackId);
      if (isAssessmentVisit(event, list(event.activity_ids).map((id) => byId.get(id)).filter(Boolean))) {
        body.append(assessmentPageLink("View details", event, "history"));
      } else if (route) body.append(navigationButton("View details", route));
      const explanation = knowledgeSlot(event, true, shownExplanations); if (explanation) body.append(explanation);
    };
    disclosure.addEventListener("toggle", () => {
      if (!disclosure.isConnected) return;
      if (disclosure.open) buildBody();
    });
    disclosure.append(summary, body); card.append(disclosure);
    if (summaryWords) card.append(summaryWords);
    if (disclosure.open) buildBody();
    li.append(marker, card); return li;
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
  function appendArrangementSummaries(section, activity, facts, earlierRecord) {
    const summaries = activity.recorded_arrangement_summaries || {};
    const selected = facts.filter((fact) => summaries[fact.fact_id]?.verified);
    if (!selected.length) return facts;
    const consumed = new Set(), shown = new Set();
    selected.forEach((fact) => {
      const summary = summaries[fact.fact_id];
      consumed.add(fact.fact_id);
      if (summary.duplicate_appointment_fact_id) consumed.add(summary.duplicate_appointment_fact_id);
      list(summary.supporting_fact_ids).forEach((id) => {
        if (id !== summary.parent_fact_id || id === summary.duplicate_appointment_fact_id) consumed.add(id);
      });
      const identity = `${summary.parent_fact_id}|${summary.exact_quote}`;
      if (shown.has(identity)) return;
      shown.add(identity);
      const block = node("div", "patient-arrangement-record");
      if (earlierRecord) block.append(node("p", "patient-record-context", "Earlier recorded arrangement — kept as part of your care history."));
      const parts = list(summary.parts), emitted = new Set();
      for (const state of ["recorded", "current", "conditional", "upcoming", "ended"]) {
        const group = parts.filter((part) => part.state === state && !emitted.has(part.fact_id));
        if (!group.length) continue;
        group.forEach((part) => emitted.add(part.fact_id));
        const teamPlan = state === "current" && group.every((part) => part.responsible_party === "care_team");
        const label = ({recorded:"Recorded plan", current:teamPlan ? "Your care team's plan" : "Current instructions",
          conditional:"Only if needed", upcoming:"Planned for later", ended:"Earlier part of this plan"})[state];
        block.append(node("p", "patient-record-context", label), listText(group.map((part) =>
          part.kind === "recorded_context" ? part.display_text
            : activity.patient_display?.fact_copy?.[part.fact_id] || part.display_text)));
      }
      const original = node("div");
      original.append(node("p", "patient-record-context", "This paragraph records the whole arrangement. Its separate items and conditions are shown above."),
        node("p", "patient-body", summary.exact_quote));
      block.append(rememberedDetails(`arrangement-summary-${entityKey(activity)}-${fact.fact_id}`, "Original arrangement summary", original));
      section.append(block);
    });
    return facts.filter((fact) => !consumed.has(fact.fact_id));
  }
  function appendRecordedFacts(section, activity, facts, {earlierRecord = false} = {}) {
    const words = languageHelp(activity, facts);
    const wording = (fact) => activity.patient_display?.fact_copy?.[fact.fact_id] || fact.text;
    facts = appendArrangementSummaries(section, activity, facts, earlierRecord);
    const arrangement = activity.arrangement_context || activity.patient_display?.arrangement_context;
    if (arrangement?.historical || arrangement?.is_current_arrangement === false) {
      // 预约结束不代表同卡的长期护理也结束。每条说明仍交给其适用状态判断。
      const earlierArrangement = facts.filter((fact) => fact.fact_type === "appointment"
        && !["completed", "performed", "final", "cancelled", "stopped"].includes(fact.status));
      if (earlierArrangement.length) {
        section.append(node("p", "patient-record-context", "Earlier arrangement and preparation — recorded at the time, not a new task."), listText(earlierArrangement.map(wording)));
        facts = facts.filter((fact) => !earlierArrangement.includes(fact));
      }
    }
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
    // 取消、停止本身是这条安排的最新状态，不是“以前的说明”；照常显示。
    const earlierScoped = facts.filter((fact) => activity.instruction_applicability?.[fact.fact_id]?.state === "ended"
      && (fact.instruction_scope || ["instruction", "order", "work_plan"].includes(fact.fact_type))
      && !["completed", "performed", "final", "cancelled", "stopped"].includes(fact.status));
    if (earlierScoped.length) {
      section.append(node("p", "patient-record-context", "Earlier care instructions — kept as a record of that stage, not a current task."), listText(earlierScoped.map(wording)));
      facts = facts.filter((fact) => !earlierScoped.includes(fact));
    }
    const uncertainScoped = facts.filter((fact) => activity.instruction_applicability?.[fact.fact_id]?.state === "unknown"
      && ["instruction", "order", "work_plan"].includes(fact.fact_type)
      && !["completed", "performed", "final"].includes(fact.status));
    if (uncertainScoped.length) {
      const earlierActivity = earlierRecord || ["completed", "performed", "final", "stopped", "cancelled", "refuted"].includes(activity.status);
      const note = earlierActivity
        ? "Instructions from this earlier step — kept as a record, not a new task."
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
    if (words) section.append(words);
  }
  function appendChangedBookingFacts(section, activity, facts) {
    const operations = activity.source_operations || {};
    const change = Object.values(operations).includes("reschedule") ? "reschedule" : Object.values(operations).includes("correct") ? "correct" : null;
    if (!change) return false;
    const current = facts.filter((fact) => fact.fact_type === "appointment" && operations[fact.source_key] === change);
    const previous = facts.filter((fact) => fact.fact_type === "appointment" && fact.source_key && operations[fact.source_key] !== change);
    if (!current.length || !previous.length) return false;
    const wording = (fact) => activity.patient_display?.fact_copy?.[fact.fact_id] || fact.text;
    const arrangement = activity.arrangement_context || activity.patient_display?.arrangement_context;
    const historical = arrangement?.historical || arrangement?.is_current_arrangement === false;
    section.append(node("p", "patient-record-context", historical ? "Updated arrangement — kept as an earlier record" : "Current arrangement"), listText(current.map(wording)));
    section.append(node("p", "patient-record-context", change === "correct" ? "Earlier record · entered incorrectly" : "Earlier arrangement · no longer active"), listText(previous.map(wording)));
    const appointmentFacts = new Set([...current, ...previous]);
    const otherFacts = facts.filter((fact) => !appointmentFacts.has(fact));
    if (otherFacts.length) {
      const currentFacts = otherFacts.filter((fact) => operations[fact.source_key] === change);
      const previousFacts = otherFacts.filter((fact) => operations[fact.source_key] !== change);
      if (currentFacts.length) {
        const instructions = currentFacts.filter((fact) => ["instruction", "order", "work_plan"].includes(fact.fact_type)
          && !activity.recorded_arrangement_summaries?.[fact.fact_id]?.verified);
        const other = currentFacts.filter((fact) => !instructions.includes(fact));
        for (const state of ["current", "conditional", "upcoming", "unknown", "ended"]) {
          const selected = instructions.filter((fact) => (activity.instruction_applicability?.[fact.fact_id]?.state || "unknown") === state);
          if (!selected.length) continue;
          const label = ({current:"Current instructions", conditional:"Instructions only if needed", upcoming:"Instructions for a later time",
            unknown:"Instructions that need checking", ended:"Earlier instructions — kept as history"})[state];
          section.append(node("p", "patient-record-context", label));
          appendRecordedFacts(section, activity, selected, {earlierRecord:historical});
        }
        if (other.length) {
          section.append(node("p", "patient-record-context", historical ? "Earlier care record" : "Current care record"));
          appendRecordedFacts(section, activity, other, {earlierRecord:historical});
        }
      }
      if (previousFacts.length) {
        section.append(node("p", "patient-record-context", "Earlier care record"));
        // 来源较早不等于其中所有护理都已结束。每条说明继续使用自己的
        // 适用状态；旧未知说明留在历史旁提示，不给整张预约借状态。
        appendRecordedFacts(section, activity, previousFacts, {earlierRecord:true});
      }
    }
    return true;
  }
  function appendRescheduledBookingFacts(section, activity, facts) {
    return appendChangedBookingFacts(section, activity, facts);
  }
  function renderJourneyDetails(event, byId, trigger, trackId) {
    const teamContext = careTeamEventContext(event, byId);
    const teamActivityIds = [...new Set(teamContext.records.map((record) => record.activity_id))];
    if (teamContext.only && teamActivityIds.length === 1) {
      renderCareTeamRecord(combinedCareTeamRecord(byId.get(teamActivityIds[0]), teamContext.records), trigger); return;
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
    appendCareTeamRecordLinks(body, teamContext.records, () => openJourney(event, byId, undefined, trackId));
    list(event.related_records).forEach((record) => {
      const activity = byId.get(record.activity_id);
      if (!activity) return;
      const included = new Set(list(record.fact_ids));
      const records = careTeamRecordsFor(activity, record.fact_ids);
      const staffIds = new Set(records.flatMap((item) => item.fact_ids));
      appendCareTeamRecordLinks(body, records, () => openJourney(event, byId, undefined, trackId));
      const facts = list(activity.facts).filter((fact) => included.has(fact.fact_id) && !staffIds.has(fact.fact_id) && fact.text);
      if (!facts.length) return;
      const section = drawerSection("Later update");
      if (record.patient_title) section.append(node("p", "patient-body", record.patient_title));
      if (record.clinical_time) section.append(row("calendar", "When", formatDate(record.clinical_time)));
      if (record.status_label) section.append(node("span", "patient-status", careTeamRecordsFor(activity).length ? "Care record" : record.status_label));
      appendRecordedFacts(section, {...activity, facts, status: record.status}, facts);
      section.append(sourceDisclosure(record.source_keys, () => openJourney(event, byId, undefined, trackId)));
      body.append(section);
    });
    const explanation = knowledgeSlot(event); if (explanation) body.append(explanation);
    const knowledge = activities.flatMap((a) => list(a.knowledge)).map((x) => ({...x, url:safeKnowledgeUrl(x.url || x.source?.url)})).filter((x) => x.url);
    if (knowledge.length) {
      const section = drawerSection("Understand this part of your care");
      const urls = new Set();
      knowledge.forEach((item) => { if (urls.has(item.url)) return; urls.add(item.url); const link=renderKnowledgeLinkPreview(item);if(link)section.append(link); });
      body.append(section);
    }
    const applicabilitySources = activities.flatMap((activity) => list(activity.facts)
      .filter((fact) => !included.size || included.has(fact.fact_id))
      .flatMap((fact) => list(activity.instruction_applicability?.[fact.fact_id]?.source_keys)));
    body.append(sourceDisclosure([...new Set([...list(event.source_keys), ...applicabilitySources])], () => openJourney(event, byId, undefined, trackId)));
    if (activities.length && contactData?.routes?.length) body.append(contactButton("Ask about this part of your care", activities[0]));
  }
  const pageControls = "button,summary,a,input,textarea,select,[tabindex]";
  function pageControlKey(element) {
    if (element.dataset.patientFocusKey) return `command:${element.dataset.patientFocusKey}`;
    if (element.dataset.patientDetailAddress) return `detail:${element.dataset.patientDetailAddress}`;
    if (element.dataset.patientContactAddress) return `contact:${element.dataset.patientContactAddress}`;
    if (element.dataset.track) return `track:${element.dataset.track}`;
    if (element.id) return `id:${element.id}`;
    if (element.tagName === "SUMMARY" && element.parentElement?.dataset.patientSection) return `summary:${element.parentElement.dataset.patientSection}`;
    if (element.getAttribute("href")) return `link:${element.getAttribute("href")}`;
    const owner = element.closest("[data-notification-id],[data-medication-gap-id],[data-patient-section]");
    const identity = owner?.dataset.notificationId || owner?.dataset.medicationGapId || owner?.dataset.patientSection;
    // A unique label is not evidence that the same object survived an update.
    return identity ? JSON.stringify(["owned-command", identity, element.tagName,
      element.getAttribute("aria-label") || element.textContent?.trim() || ""]) : null;
  }
  function pageControlScope(element, content) {
    const scope = [];
    for (let parent = element.parentElement; parent && parent !== content; parent = parent.parentElement) {
      if (parent.dataset.patientSection) scope.push(`disclosure:${parent.dataset.patientSection}`);
      else if (parent.id) scope.push(`id:${parent.id}`);
    }
    return JSON.stringify(scope);
  }
  function sectionTitle(details) {
    return details?.querySelector(":scope > summary")?.textContent?.trim() || "";
  }
  function capturePageReading(content) {
    const active = document.activeElement;
    const focus = content.contains(active) && active.matches(pageControls) ? active : null;
    const key = focus ? pageControlKey(focus) : null;
    const scope = focus ? pageControlScope(focus, content) : null;
    const matches = key ? [...content.querySelectorAll(pageControls)].filter((entry) => pageControlKey(entry) === key) : [];
    const sectionList = [...content.querySelectorAll("details[data-patient-section]")];
    const titles = sectionList.map(sectionTitle);
    const uniqueTitle = (title) => Boolean(title) && titles.filter((other) => other === title).length === 1;
    const focusSummaryTitle = focus?.tagName === "SUMMARY" ? sectionTitle(focus.parentElement) : "";
    return {context:content.firstElementChild?.dataset.patientReadingContext,
      sections:sectionList.map((entry, index) => ({key:entry.dataset.patientSection, open:entry.open,
        title:titles[index], uniqueTitle:uniqueTitle(titles[index])})),
      focus:focus ? {key, scope, scoped:matches.length !== 1,
        summaryTitle:uniqueTitle(focusSummaryTitle) ? focusSummaryTitle : "",
        unique:matches.length === 1 || matches.filter((entry) => pageControlScope(entry, content) === scope).length === 1,
        selection:typeof focus.selectionStart === "number" ? [focus.selectionStart, focus.selectionEnd, focus.selectionDirection] : null} : null};
  }
  function restorePageReading(content, reading) {
    if (!reading.context) return;
    const sameContext = reading.context === content.firstElementChild?.dataset.patientReadingContext;
    const sections = [...content.querySelectorAll("details[data-patient-section]")];
    const newTitles = sections.map(sectionTitle);
    // 内容更正会换掉折叠区的版本编号；编号对不上时，只在前后都唯一的同名折叠区之间沿用展开状态。
    const titleMatch = (entry, index) => {
      const title = newTitles[index];
      if (!title || newTitles.filter((other) => other === title).length !== 1) return null;
      if (reading.sections.some((saved) => saved.key === entry.dataset.patientSection)) return null;
      const saved = reading.sections.filter((item) => item.uniqueTitle && item.title === title);
      return saved.length === 1 ? saved[0] : null;
    };
    if (sameContext) {
      sections.forEach((entry, index) => {
        const matches = reading.sections.filter((saved) => saved.key === entry.dataset.patientSection);
        if (matches.length === 1 && sections.filter((other) => other.dataset.patientSection === entry.dataset.patientSection).length === 1) entry.open = matches[0].open;
        else if (!matches.length) { const byTitle = titleMatch(entry, index); if (byTitle) entry.open = byTitle.open; }
      });
    }
    if (!reading.focus) return;
    const saved = reading.focus;
    let matches = sameContext && saved.unique ? [...content.querySelectorAll(pageControls)]
      .filter((entry) => pageControlKey(entry) === saved.key && (!saved.scoped || pageControlScope(entry, content) === saved.scope)) : [];
    if (!matches.length && sameContext && saved.summaryTitle) {
      const index = sections.findIndex((entry, position) => newTitles[position] === saved.summaryTitle && titleMatch(entry, position));
      const summary = index >= 0 ? sections[index].querySelector(":scope > summary") : null;
      if (summary) matches = [summary];
    }
    if (matches.length === 1 && !matches[0].disabled && !matches[0].closest("[hidden],[inert]")) {
      const target = matches[0];
      for (let parent = target.parentElement; parent && parent !== content; parent = parent.parentElement) {
        if (parent.tagName === "DETAILS" && !parent.querySelector(":scope > summary")?.contains(target)) parent.open = true;
      }
      target.focus({preventScroll:true});
      if (document.activeElement === target) {
        if (saved.selection && typeof target.setSelectionRange === "function") target.setSelectionRange(...saved.selection);
        target.scrollIntoView({block:"nearest", inline:"nearest", behavior:"instant"});
        return;
      }
    }
    // Never move to another same-named item after deletion or a context change.
    const title = elements["page-title"];
    title.setAttribute("tabindex", "-1"); title.focus();
    if (sameContext) {
      const message = "The page has updated. Check the current information below.";
      content.firstElementChild?.prepend(node("p", "patient-detail-note patient-focus-update", message));
      elements["live-status"].textContent = globalThis.PathwayI18n?.t?.(message) ?? message;
    }
  }
  function renderPatientRecords(summary) {
    const records = node("section", "patient-records"); records.id = "patient-records";
    records.append(node("p", "patient-card-eyebrow", "Your care information"), node("h2", "", "Notes, results and instructions"));
    const resultConversations = renderResultConversations(summary); if (resultConversations) records.append(resultConversations);
    const teamRecords = renderCareTeamRecords(summary); if (teamRecords) records.append(teamRecords);
    const arrangements = uniquePatientArrangements(Array.isArray(summary.arrangements) ? summary.arrangements : [summary.next_arrangement,
      ...(summary.primary_next_action?.bucket === "scheduled" ? [summary.primary_next_action] : []),
      ...list(summary.sections?.scheduled)].filter(Boolean));
    const careNoteDates = [...list(summary.care_note_dates), ...arrangements.filter((item) => display(item).schedule_role === "care_note_date")]
      .filter((item, index, items) => !item.activity_id || items.findIndex((other) => other.activity_id === item.activity_id) === index);
    if (careNoteDates.length) {
      const notes = node("div");
      notes.append(node("p", "patient-section-intro", "These dates are mentioned in care notes. Open a note to read what was recorded."));
      careNoteDates.forEach((raw) => {
        const item = display(raw), entry = node("article", "patient-task");
        entry.append(node("h4", "", item.patient_title || item.title || "Follow-up note"));
        const when = timeLabel(item);
        if (when) entry.append(row("calendar", "Recorded follow-up date", when));
        entry.append(navigationButton("Read this care note", {type:"care-note", activityId:raw.activity_id || raw.id}));
        notes.append(entry);
      });
      records.append(rememberedDetails("care-note-dates", "Follow-up dates in care notes", notes));
    }
    const followUpNotes = list(summary.follow_up_information);
    if (followUpNotes.length) {
      const notes = actionList(followUpNotes, "Follow-up notes", "", 2);
      notes.prepend(node("p", "patient-body", "Booked appointments are listed above. These are additional notes from your care records."));
      records.append(rememberedDetails("follow-up-notes", "Follow-up notes from your care records", notes));
    }
    const information = recordedInformation(summary); if (information) records.append(information);
    const reports = reportItems(summary);
    if (reports.length) {
      const body = node("div"); reports.slice(0, 4).forEach((result) => body.append(resultCard(result)));
      if (reports.length > 4) {
        const earlier = node("div"); reports.slice(4).forEach((result) => earlier.append(resultCard(result)));
        body.append(rememberedDetails("earlier-reports", "View earlier reports", earlier));
      }
      records.append(rememberedDetails("results", "Your results", body));
    }
    return records;
  }
  // 首页当前情况卡（2026-12-03 按团队 Figma）：有已发布步骤时，卡片就是 Pathway 标出的“当前一步”，
  // 两处不会说法不一。尚未发生的预约显示时间与地点；都已发生时显示当前处境和何时联系（评论 #16）。
  function publishedPatientEvents() {
    const events = list(state.view?.patient_content?.events);
    return state.view?.patient_content?.schema_version && events.length && events.every((event) => event?.event_id) ? events : null;
  }
  function homeStepRow(iconName, label, value) {
    const row = node("div", "patient-now-row");
    row.append(icon(iconName, 20));
    const copy = node("div", "patient-now-row-copy");
    copy.append(node("p", "patient-now-row-label", label));
    if (value instanceof Node) copy.append(value); else copy.append(node("p", "patient-now-row-value", value));
    row.append(copy); return row;
  }
  // 首页卡（队友意见第 1、2、9 条）：“当前一步”跟着后台算出的首页状态（patient_summary.home），
  // 而不是简单地取“第一个还没发生的步骤”。
  // - 后台说正在等结果（waiting）且没有将来的步骤：显示“等结果”，不把做完的取样当成当前一步；
  // - 有将来的安排，但后台说的当前情况不是这个安排（不是 arranged）：深色卡是现在的情况，
  //   下面另起一张白色 “Next step” 卡（设计稿 2026-12-09）；
  // - 没有将来的步骤、最近的安排被取消：上面是现在的情况，下面说明这个安排已取消。
  // 深色卡下面的白卡（设计稿 2026-12-09）依次取：已约好的下一步（有时间和按钮）→ 一般流程里
  // “可能的下一步”（写明还没确定）→ 路径结束时“没有待办的预约或事项”。
  // 返回 {main: 深色卡里的内容, next: 深色卡下面单独的下一步卡或 null}。
  function renderHomeStepCard(summary, events) {
    const home = summary?.home || {};
    const index = currentPatientEventIndex(events);
    const event = events[index];
    const upcoming = ["planned", "waiting"].includes(event.status);
    const only = (main) => ({main, next:null});
    const pathway = homePathwayStatus(events);
    if (pathway !== "active") return {main:homeNoPathwayPanel(pathway), next:homeNoNextStepCard()};
    if (upcoming) {
      // 只有预约、还没开始任何护理时，那次预约就是当前步骤（设计稿“约了看医生”那屏）。
      // 记录里写明了正在进行的护理（如“居家护理到康复”）时，当前步骤仍是它，预约是下一步。
      const now = (home.kind && home.kind !== "arranged") || currentCareSetting()
        ? homeNowEvent(summary, events.slice(0, index)) : null;
      if (now) return {main:homeStepPanel(summary, now, {brief:true, title:currentCareSetting()}), next:homeNextStepCard(summary, event)};
      const later = events.slice(index + 1).find((item) => ["planned", "waiting"].includes(item.status));
      return {main:homeStepPanel(summary, event), next:later ? homeNextStepCard(summary, later) : homePossibleStepCard()};
    }
    if (home.kind === "waiting") return {main:homeWaitingPanel(home, events, event), next:homePossibleStepCard()};
    const lastDone = events.findLastIndex((item) => pathwayStepDone(item));
    const cancelled = events.findLastIndex((item) => item.status === "cancelled" && item.kind === "appointment");
    if (cancelled > lastDone) {
      const now = homeNowEvent(summary, events.filter((item, position) => position !== cancelled));
      if (now) return only(homePanels(homeStepPanel(summary, now, {brief:true, title:currentCareSetting()}),
        homeStepPanel(summary, events[cancelled], {label:"Cancelled", secondary:true, cancelled:true})));
    }
    // 没有已约的下一步，也没有可能的下一步：如实说没有待办的预约或任务。
    const pending = events.some((item) => ["planned", "waiting"].includes(item.status));
    // 用药补充说明不是“现在的处境”（与 homeNowEvent 同一规则）：它是最后一步时，当前卡仍是护理说明那一步，用药更新在卡里的黄框中。
    const now = event.kind === "medication" ? homeNowEvent(summary, events) : null;
    if (now) return {main:homeStepPanel(summary, now, {brief:true, title:currentCareSetting()}), next:homePossibleStepCard() || (pending ? null : homeNoNextStepCard())};
    return {main:homeStepPanel(summary, event), next:homePossibleStepCard() || (pending ? null : homeNoNextStepCard())};
  }
  // 设计稿“没有进行中的路径”首页的两种状态：
  // - "ended"：记录明确写了路径结束（首页状态 complete），结束后 30 天内；
  // - "none"：结束已超过 30 天，或患者从来没有过路径（一条护理记录都没有）。
  // “现在”在回看里取这一步的时间（页面的 as_of），实时页面取当前时间。结束时间不明时按刚结束处理。
  const RECENTLY_ENDED_MS = 30 * 24 * 60 * 60 * 1000;
  function homePathwayStatus(events) {
    const home = state.view?.patient_summary?.home || {};
    if (home.kind === "none") return "none";
    if (!patientPathwayEnded(list(events))) return "active";
    const ended = Date.parse(textValue(home.ended_at));
    const now = state.playbackReadOnly ? Date.parse(textValue(state.view?.as_of)) : Date.now();
    return Number.isFinite(ended) && Number.isFinite(now) && now - ended > RECENTLY_ENDED_MS ? "none" : "ended";
  }
  function homeNoPathwayPanel(pathway) {
    const panel = node("section", "patient-now patient-now-step patient-now-no-pathway");
    panel.append(node("p", "patient-now-label", "Pathway completed"),
      node("h2", "", pathway === "ended" ? "Your care pathway has ended" : "You have no active care pathways"));
    if (pathway === "ended") {
      const contents = node("div", "patient-now-content");
      contents.append(node("p", "patient-now-description", "A healthcare professional has marked the care pathway as ended."));
      panel.append(contents);
    }
    return panel;
  }
  // 记录里明确写的、当前有效的护理场所或阶段（如医生记录 “Care plan: Home care until recovery”）：
  // 首页“现在”卡用它的名字做标题；没有这类记录时仍用那一步自己的名字。
  function currentCareSetting() {
    const settings = activeActivities().flatMap((activity) => list(activity.facts))
      .filter((fact) => fact.fact_type === "care_transition" && ["planned", "active"].includes(fact.status) && !fact.is_negated)
      // “等结果期间先回家”是临时安排，不当作现在的护理场所（与 clinical_notes.INTERIM_CARE 同一规则）。
      .filter((fact) => !/\b(?:while|until)\b[^.]*\bresults?\b[^.]*\b(?:pending|available|back|ready)\b/i.test(textValue(fact.text)))
      .sort((left, right) => textValue(left.authored_at || left.clinical_time).localeCompare(textValue(right.authored_at || right.clinical_time)));
    const latest = settings.at(-1);
    return textValue(latest?.patient_title || latest?.activity_name).trim();
  }
  // 现在的情况：后台首页状态对应的那一步（已发生的）；对不上时用最近一个已发生的步骤。
  function homeNowEvent(summary, candidates) {
    const facts = new Set(homePatientRecord(summary).fact_ids);
    // 医护消息和用药补充说明不是“现在的处境”：消息在首页另有“未读消息”卡，用药说明并入护理说明。
    const done = [...candidates].reverse().filter((item) => pathwayStepDone(item) && !["message", "medication"].includes(item.kind));
    const matching = done.filter((item) => list(item.fact_ids).some((factId) => facts.has(factId)));
    // 同一状态对应几步时（医生看结果、护士转达的消息），优先给出现在要照做的护理说明的那一步。
    const picked = matching.find((item) => patientEventItems(item, "actions").length) || matching[0] || done[0] || null;
    // 后台状态停在更早的一步（如检测结果）时，之后医生给出的居家护理说明才是“现在要照做的”；
    // 这之后又有新的一步（如新结果）时，仍以那一步为准。
    const care = done.find((item) => homeCareStep(item));
    return care && (!picked || candidates.indexOf(care) > candidates.indexOf(picked)) ? care : picked;
  }
  // 等结果、结果刚出时“谁会怎样联系你”：取这一步及之前记录里写下的工作安排原句（work_plan 事实，
  // 如医生就诊时写的 “Your doctor will review the report and send the result …”）。
  // 这一步之后已有医生看过结果的一步时，这句话已经兑现，不再显示。
  function pendingWorkPlan(events, event) {
    const position = events.findIndex((item) => item.event_id === event?.event_id);
    if (position < 0 || events.slice(position + 1).some((item) => item.step_key === "doctor_reviewed_result")) return [];
    const earlier = events.slice(0, position + 1).reverse();
    for (const item of earlier) {
      const lines = patientEventTypedItems(item, ["waiting", "historical_plan_details", "detail_sections"], ["work_plan"]);
      if (lines.length) return [...new Set(lines.map((line) => textValue(line.text).trim()))];
    }
    return [];
  }
  function homePanels(...panels) {
    const group = document.createDocumentFragment();
    group.append(...panels);
    return group;
  }
  function homeWaitingPanel(home, events, event) {
    const panel = node("section", "patient-now patient-now-step patient-now-waiting");
    panel.append(node("p", "patient-now-label", "Current step"), node("h2", "", textValue(home.headline) || "Waiting for your result"));
    const contents = node("div", "patient-now-content");
    // 先说做了什么（这一步的概述），再说在等什么、谁负责（各步骤记录的 waiting）；都没有时用后台的说明。
    // 预约系统的状态句（“…appointment…: completed.”）只说明预约做完了；等结果时先说实际做了什么（“采了鼻咽样本”）。
    const claims = patientEventItems(event, "claims");
    const lead = textValue(event.summary?.text) || (claims.find((item) => item.phrase !== "appointment") || claims[0])?.text;
    let waiting = [...new Set(events.flatMap((item) => patientEventItems(item, "waiting")).map((item) => textValue(item.text).trim()))];
    // 记录没写“在等什么”时，用之前写下的“医生看完会怎样联系你”（设计稿 “Your doctor will contact you …”）。
    if (!waiting.length) waiting = pendingWorkPlan(events, event);
    const lines = [lead, ...waiting].filter(Boolean);
    (lines.length ? lines : [textValue(home.description)]).filter(Boolean)
      .forEach((text) => contents.append(node("p", "patient-now-description", text)));
    const link = patientEventPageLink("View details", event, "home", "patient-next-details");
    link.querySelector("svg")?.remove();
    contents.append(link);
    panel.append(contents); return panel;
  }
  function homeStepPanel(summary, event, options = {}) {
    const upcoming = ["planned", "waiting"].includes(event.status);
    const panel = node("section", `patient-now patient-now-step${options.secondary ? " patient-now-secondary" : ""}`);
    // 设计稿：医生确诊并给出居家护理说明的当天，首页卡叫 “Diagnosis and care instructions”，正文是固定的两句概述；
    // 之后的日子（护理仍在进行）叫 “Recovering at home”，正文是护理要点原句。
    const careStage = !options.secondary && event.care_summary && homeCareStep(event) ? homeCareStage(event) : null;
    panel.append(node("p", "patient-now-label", options.label || "Current step"),
      node("h2", "", careStage === "diagnosis" ? "Diagnosis and care instructions" : careStage === "recovering" ? "Recovering at home" : options.title || event.title || "Your care"));
    const contents = node("div", "patient-now-content");
    const change = patientEventChangeBox(event); if (change) contents.append(change);
    if (options.brief && homeCareStep(event)) {
      const medicine = homeMedicineUpdateBox(publishedPatientEvents()); if (medicine) contents.append(medicine);
    }
    if (upcoming) {
      contents.append(...homeUpcomingRows(summary, event, homeStepRow));
    } else {
      // 首页卡只放开头一两句（后端按整句截取的 brief），全文在“View details”的步骤详情里。
      // 标题是护理场所（如 Home care）时，正文给这一步的前两条护理要点原句，与标题说的是同一件事。
      const carePoints = options.brief && options.title && homeCareStep(event)
        ? careActionTexts(event).filter((text) => !SEEK_HELP_TEXT.test(text)).slice(0, 2).join(" ") : "";
      // 预约状态句（“Doctor's appointment, …: completed.”）不当作首页正文，状态已在卡片标签里。
      const notStatus = (text) => !/: (?:completed|booked)\.$/.test(textValue(text).trim()) && textValue(text);
      const lead = (careStage === "diagnosis" ? textValue(event.care_summary) : "") || carePoints || notStatus(event.summary?.brief) || notStatus(event.summary?.text)
        || patientEventItems(event, "claims").map((item) => item.text).find(notStatus);
      if (lead) contents.append(node("p", "patient-now-description", lead));
      // 结果刚出、医生还没看时，说明接下来谁会联系你（设计稿 “Your doctor will contact you about the treatment.”）。
      if (event.kind === "result") pendingWorkPlan(list(state.view?.patient_content?.events), event)
        .forEach((text) => contents.append(node("p", "patient-now-description", text)));
      if (options.cancelled) contents.append(node("p", "patient-now-description", "This arrangement was cancelled. No new time has been shared yet."));
      const actions = options.brief || options.cancelled ? [] : patientEventItems(event, "actions");
      if (actions.length) {
        const help = node("ul", "patient-now-alerts");
        actions.forEach((item) => { const li = node("li", "", ""); li.append(node("span", "patient-now-alert-mark", "!"), node("span", "", item.text)); help.append(li); });
        contents.append(help);
      }
    }
    const assessment = event.event_id ? null : assessmentEventForPatientRecord(event);
    const label = upcoming && event.kind === "appointment" ? "View appointment details"
      : options.brief && homeCareStep(event) ? "View care instructions" : "View details";
    contents.append(homeStepLink(label, event, assessment));
    panel.append(contents); return panel;
  }
  // 首页“现在”是医生给出说明的当天（芬兰时间）还是之后：回看里取这一步的时间，实时页面取当前时间。
  function homeCareStage(event) {
    const day = (value) => {
      const time = Date.parse(textValue(value));
      return Number.isFinite(time) ? new Intl.DateTimeFormat("en-CA", {timeZone:"Europe/Helsinki"}).format(new Date(time)) : "";
    };
    const given = day(event.occurred_time?.value);
    const now = day(state.playbackReadOnly ? state.view?.as_of : new Date().toISOString());
    if (!given || !now) return null;
    return now > given ? "recovering" : "diagnosis";
  }
  function homeStepLink(label, event, assessment = null) {
    const link = assessment ? assessmentPageLink(label, assessment, "home", "patient-next-details")
      : patientEventPageLink(label, event, "home", "patient-next-details");
    link.querySelector("svg")?.remove();
    return link;
  }
  // 尚未发生的一步在首页上的时间和进行方式；row(iconName, label, value) 决定每行怎么排。
  function homeUpcomingRows(summary, event, row) {
    const rows = [];
    const planned = event.planned_time?.value;
    const next = summary.next_arrangement;
    const sameTime = next && planned && textValue(next.scheduled_start).slice(0, 16) === textValue(planned).slice(0, 16);
    const own = patientEventActivity(event);
    const timeName = event.kind === "appointment" ? "Appointment time" : "When";
    if (planned) rows.push((own && appointmentWindowRow(event, own, row, timeName))
      || row("clock", timeName, patientEventTime({planned_time:event.planned_time})));
    // 设计稿首页卡的 Where 只写地点名（如 North Health Centre）；入口、楼层等完整指引在预约详情页。
    const place = appointmentPlaceRow(own || (sameTime ? next : null),
      (iconName, name, value) => row(iconName, name, name === "Where" ? textValue(value).split(",")[0].trim() : value));
    if (place) rows.push(place);
    const waiting = patientEventItems(event, "waiting")[0];
    if (!planned && waiting) rows.push(node("p", "patient-now-description", waiting.text));
    return rows;
  }
  // 设计稿 2026-12-09 “NEXT STEP”：现在的情况之外另起一张白卡。时间和进行方式各一行（不加图标和小标签），
  // 按钮打开这一步的详情。
  function homeNextStepCard(summary, event) {
    const card = node("section", "patient-home-next-step");
    card.append(node("p", "patient-home-next-step-label", "Next step"), node("h2", "", event.title || "Your next step"));
    // 改期、改动后的预约在首页也直接显示黄框（新时间／原来时间），与预约详情页同一个框。
    const change = patientEventChangeBox(event); if (change) card.append(change);
    const line = (iconName, label, value) => node("p", "patient-home-next-step-line",
      label === "Where" ? textValue(value) : textValue(value).replace(/ at (\d)/, ", $1"));
    card.append(...homeUpcomingRows(summary, event, line));
    card.append(homeStepLink(event.kind === "appointment" ? "View appointment details" : "View details", event));
    return card;
  }
  // 没有已约好的下一步时：后台按一般就医流程算出的紧接着的一步（只取通常都会有的步骤），写明还没确定。
  function homePossibleStepCard() {
    const step = list(state.view?.patient_content?.possible_next?.steps)[0];
    if (!step?.usual) return null;
    const card = node("section", "patient-home-next-step patient-home-possible-step");
    card.append(node("p", "patient-home-next-step-label", "Next possible step"), node("h2", "", step.title),
      node("p", "patient-home-next-step-line", "This step has not been confirmed. You will get more information from your healthcare professional."));
    return card;
  }
  function homeNoNextStepCard() {
    const card = node("section", "patient-home-next-step patient-home-no-next-step");
    card.append(node("p", "patient-home-next-step-label", "Next step"),
      node("p", "patient-home-next-step-line", "You have no upcoming appointments or tasks."));
    return card;
  }
  function finishHomePage(pageContent, summary) {
    // 首页按团队 Figma 只保留当前情况卡、这次的变化和去往 Pathway、Learn 的入口；
    // 时间线在 Pathway 页，通知列表在页头 Updates，联系在 Contact 栏目，不在首页重复堆放。
    if (state.view?.review_pending || state.view?.update_status === "under_review") pageContent.append(node("p", "patient-pending", state.view?.review_kind === "wording"
      ? "Your care team is checking clearer explanations. Your confirmed care plan still applies."
      : "Your care team is checking new information. Follow the confirmed plan shown here."));
    // 用户 2026-12-07 要求首页不放“几条未读更新”和“What changed”：改期等变化在当前情况卡的黄框里说明，
    // 其余更新看页头铃铛。只有查不到更新状态时才留一条说明，不能让人以为没有更新。
    if (notificationsUnavailable()) pageContent.append(renderNotificationSummary());
    const entries = node("nav", "patient-home-entries"); entries.setAttribute("aria-label", "More about your care");
    // 设计稿 2026-12-09：路径入口下面再给一个去 Contact 页的入口；没有进行中的路径时，路径入口是“以前的路径”。
    const pathway = homePathwayStatus(publishedPatientEvents());
    entries.append(homeEntryLink(pathway === "active" ? "View current pathway" : "View past pathways", "history"),
      homeEntryLink("Contact health centre", "contact"));
    pageContent.append(entries);
    const unreadMessage = renderHomeUnreadMessage(); if (unreadMessage) pageContent.append(unreadMessage);
    return pageContent;
  }
  function renderHomePage(summary, tracks) {
    const pageContent = node("div", "patient-page-content patient-page-home");
    const overview = node("div", "patient-overview patient-home-next"); overview.id = "patient-overview";
    const stepEvents = publishedPatientEvents();
    if (!stepEvents && homePathwayStatus([]) === "none") {
      // 一条记录都没有（回看第一步，或从来没有过路径的患者）：只有设计稿“没有进行中的路径”两张卡。
      overview.append(homeNoPathwayPanel("none"));
      pageContent.append(overview, homeNoNextStepCard());
      return finishHomePage(pageContent, summary);
    }
    if (stepEvents) {
      const {main, next} = renderHomeStepCard(summary, stepEvents);
      overview.append(main);
      pageContent.append(overview);
      if (next) pageContent.append(next);
      return finishHomePage(pageContent, summary);
    }
    overview.append(renderHome(summary, tracks));
    pageContent.append(overview);
    const priorities = renderHomePriorities(summary); if (priorities) overview.append(priorities);
    const arrangements = Array.isArray(summary.arrangements) ? summary.arrangements : [summary.next_arrangement,
      ...(summary.primary_next_action?.bucket === "scheduled" ? [summary.primary_next_action] : []),
      ...list(summary.sections?.scheduled)].filter(Boolean);
    const booked = arrangements.filter((item) => display(item).schedule_role !== "care_note_date");
    const next = summary.next_arrangement && display(summary.next_arrangement).schedule_role !== "care_note_date"
      ? summary.next_arrangement : booked[0];
    const appointmentLinks = node("div", "patient-home-arrangements");
    if (next) {
      const context = summary.home?.kind === "arranged" && summary.home.activity_id === next.activity_id ? summary.home.description : null;
      const appointment = appointmentCard(next, summary.home?.kind === "arranged" ? "" : "Next arrangement", true,
        {featured:true, home:true, context});
      appointment.id = "patient-next-arrangement"; overview.append(appointment);
      appointmentLinks.append(pageLink("View all appointments", "appointments"));
      const later = uniquePatientArrangements(booked.filter((item) => !samePatientArrangement(item, next)));
      if (later.length) {
        const cards = node("div", "patient-home-additional-appointments");
        later.forEach((item) => cards.append(appointmentCard(item, "", false, {home:true, suppressKnowledge:true})));
        appointmentLinks.append(rememberedDetails("other-appointments", "Later arrangements", cards));
      }
    } else if (!overview.querySelector("button")) {
      const activity = findActivity(summary.home.activity_id);
      if (activity) {
        const currentRecord = homePatientRecord(summary);
        const assessment = assessmentEventForPatientRecord(currentRecord);
        const event = homePatientContentEvent(summary);
        if (event) overview.append(patientEventPageLink("View details", event, "home", "patient-next-details"));
        else if (assessment) overview.append(assessmentPageLink("View details", assessment, "home", "patient-next-details"));
        else overview.append(patientDetailPageLink("View details", activityRoute(activity), "home", "patient-next-details"));
      }
    }
    finishHomePage(pageContent, summary);
    if (appointmentLinks.childNodes.length) pageContent.append(appointmentLinks);
    return pageContent;
  }
  function homeEntryLink(label, page) {
    const link = pageLink(label, page);
    link.className = "patient-home-entry";
    link.querySelector("svg")?.remove();
    link.append(icon("chevron", 20));
    return link;
  }
  function renderHistoryPage(summary, tracks) {
    const pageContent = node("div", "patient-page-content patient-page-history");
    const historyLinks = node("div", "patient-page-links");
    historyLinks.append(pageLink("View test reports", "reports"), pageLink("View appointments", "appointments"));
    const patientContent = state.view?.patient_content?.schema_version && list(state.view?.patient_content?.events).length
      ? state.view.patient_content : null;
    if (patientContent) pageContent.append(renderPatientContentHistory(patientContent));
    else if (!list(tracks).some((track) => list(track.activities).length)) {
      // 一条护理记录都没有时（回看第一步、从没有过路径的患者）没有可列的路径。
      pageContent.append(node("p", "patient-body", "You have no care pathways yet."));
    } else {
      const journey = renderJourney(tracks); if (journey) pageContent.append(journey);
      const records = renderPatientRecords(summary);
      if (records.children.length > 2) pageContent.append(records);
    }
    // 报告和预约列表是次要入口，放在时间线之后，不挤占设计稿中路径的首屏。
    pageContent.append(historyLinks);
    return pageContent;
  }
  function assessmentFactText(activity, fact) {
    return textValue(activity?.patient_display?.fact_copy?.[fact.fact_id] || fact.patient_text).trim();
  }
  function assessmentApprovedCopy(event, facts) {
    const patientEvents = list(state.view?.patient_content?.events);
    if (!patientEvents.length) return null;
    const factIds = new Set(facts.map(({fact}) => fact.fact_id).filter(Boolean));
    const sourceKeys = new Set(list(event.source_keys));
    const candidates = patientEvents.filter((contentEvent) =>
      list(contentEvent.source_keys).some((sourceKey) => sourceKeys.has(sourceKey))
      && list(contentEvent.fact_ids).some((factId) => factIds.has(factId)))
      .map((contentEvent) => ({
        event:contentEvent,
        score:list(contentEvent.fact_ids).filter((factId) => factIds.has(factId)).length,
      }));
    if (!candidates.length) return null;
    const highestScore = Math.max(...candidates.map((candidate) => candidate.score));
    const best = candidates.filter((candidate) => candidate.score === highestScore);
    return best.length === 1 ? best[0].event : null;
  }
  function assessmentCopyItems(copy, key, facts) {
    const factIds = new Set(facts.map(({fact}) => fact.fact_id));
    return list(copy?.[key]).filter((item) => item?.text
      && list(item.fact_ids).length
      && list(item.fact_ids).every((factId) => factIds.has(factId)));
  }
  function assessmentFactGroups(facts, types) {
    const allowed = new Set(types);
    return facts.filter(({fact}) => allowed.has(fact.fact_type));
  }
  function assessmentSection(title, content) {
    const section = node("section", "patient-assessment-section");
    section.append(node("h2", "", title), content);
    return section;
  }
  function appendAssessmentCopy(page, title, items) {
    const texts = [...new Set(items.map((item) => textValue(item?.text).trim()).filter(Boolean))];
    if (!texts.length) return;
    const content = texts.length === 1 ? node("p", "patient-body", texts[0]) : listText(texts);
    page.append(assessmentSection(title, content));
  }
  function assessmentPageDate(value) {
    const label = formatDate(value);
    return label.replace(/^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+/i, "")
      .replace(/ at /, " · ");
  }
  function renderAssessmentPage(summary, tracks) {
    const page = detailPage("patient-detail-content patient-assessment-page");
    const returnPage = ["history", "home"].includes(new URLSearchParams(window.location.search).get("return_to"))
      ? new URLSearchParams(window.location.search).get("return_to") : "home";
    page.append(detailBackLink(pageLink("Back to pathway", returnPage)));

    const context = assessmentEventContext(state.patientAssessmentEventId, tracks);
    if (!context || !isAssessmentVisit(context.event, context.activities)) {
      page.append(emptyState("This assessment is no longer available", "Return to the care pathway to choose another step."));
      return page;
    }

    const {event, activities} = context;
    const facts = activities.flatMap((activity) => list(activity.facts).map((fact) => ({activity, fact})));
    const approvedCopy = assessmentApprovedCopy(event, facts);
    page.append(detailPageHeader(event.title || "Care assessment", {
      status:event.status_label ? node("span", "patient-status", event.status_label) : null,
      time:assessmentPageDate(event.clinical_time || event.clinical_date),
    }).header);

    const summaryFactIds = new Set(list(approvedCopy?.summary?.fact_ids));
    const hasApprovedSummary = approvedCopy?.summary?.text
      && [...summaryFactIds].every((factId) => facts.some(({fact}) => fact.fact_id === factId));
    const overviewItems = hasApprovedSummary
      ? [approvedCopy.summary, ...assessmentCopyItems(approvedCopy, "claims", facts)
        .filter((item) => !list(item.fact_ids).every((factId) => summaryFactIds.has(factId)))]
      : assessmentCopyItems(approvedCopy, "claims", facts);
    if (!overviewItems.length) {
      const reasonFacts = assessmentFactGroups(facts, ["symptom", "diagnosis"])
        .filter(({fact}) => !fact.is_negated);
      const patientTexts = reasonFacts.map(({activity, fact}) => ({
        fact_ids:[fact.fact_id], text:assessmentFactText(activity, fact),
      })).filter((item) => item.text);
      overviewItems.push(...patientTexts);
    }
    appendAssessmentCopy(page, "Overview", overviewItems);

    const measurementFacts = assessmentFactGroups(facts, ["measurement"]);
    const measurementRows = measurementFacts.flatMap(({fact}) => list(fact.details).map((detail) => {
      const label = textValue(detail?.name).trim();
      const value = textValue(detail?.value).trim().replace(/\s+C$/i, " °C");
      if (!label || !value) return null;
      const row = node("div", "patient-info-row patient-assessment-measurement");
      row.append(node("span", "patient-info-label", label), node("span", "patient-info-value", value));
      return row;
    }).filter(Boolean));
    if (measurementRows.length) {
      const measurements = node("div", "patient-assessment-measurements");
      measurements.append(...measurementRows);
      page.append(assessmentSection("Measurements", measurements));
    } else {
      appendAssessmentCopy(page, "Measurements", measurementFacts.map(({activity, fact}) => ({text:assessmentFactText(activity, fact)})));
    }

    const diagnosisFactIds = new Set(overviewItems.flatMap((item) => list(item.fact_ids)));
    const observationTypes = new Set(["outcome", "diagnosis"]);
    const observationItems = assessmentCopyItems(approvedCopy, "detail_sections", facts).filter((item) => {
      const itemFacts = list(item.fact_ids).map((factId) => facts.find(({fact}) => fact.fact_id === factId)?.fact).filter(Boolean);
      return itemFacts.length && itemFacts.every((fact) => observationTypes.has(fact.fact_type))
        && itemFacts.some((fact) => fact.fact_type === "outcome" || fact.is_negated)
        && !list(item.fact_ids).some((factId) => diagnosisFactIds.has(factId));
    });
    if (!observationItems.length) {
      observationItems.push(...facts.filter(({fact}) => fact.fact_type === "outcome" || fact.fact_type === "diagnosis" && fact.is_negated)
        .map(({activity, fact}) => ({fact_ids:[fact.fact_id], text:assessmentFactText(activity, fact)}))
        .filter((item) => item.text && !diagnosisFactIds.has(item.fact_ids[0])));
    }
    appendAssessmentCopy(page, "Clinical observations", observationItems);

    const testTypes = new Set(["order", "test", "procedure", "medication"]);
    const testItems = assessmentCopyItems(approvedCopy, "detail_sections", facts).filter((item) => {
      const itemFacts = list(item.fact_ids).map((factId) => facts.find(({fact}) => fact.fact_id === factId)?.fact).filter(Boolean);
      return itemFacts.length && itemFacts.every((fact) => testTypes.has(fact.fact_type));
    });
    if (!testItems.length) {
      testItems.push(...facts.filter(({fact}) => testTypes.has(fact.fact_type))
        .map(({activity, fact}) => ({fact_ids:[fact.fact_id], text:assessmentFactText(activity, fact)}))
        .filter((item) => item.text));
    }
    appendAssessmentCopy(page, "Tests and care", testItems);

    const contextHighlights = list(event.highlights).filter((item) => item.kind === "context" && item.text);
    appendAssessmentCopy(page, "What happened?", contextHighlights);

    const nextItems = assessmentCopyItems(approvedCopy, "waiting", facts);
    // 全局的“当前首要待办”只在它就属于这次评估时才放进来；否则会把别的时间点的事贴到这一步上。
    const ownActivityIds = new Set(activities.map((activity) => activity.id));
    if (summary.primary_next_action?.text && ownActivityIds.has(summary.primary_next_action.activity_id)) nextItems.push({text:summary.primary_next_action.text});
    appendAssessmentCopy(page, "What happens next?", nextItems);

    page.append(termHelpSlot(page, event.id || event.event_id || "assessment"));
    const explanation = knowledgeSlot(event);
    if (explanation) page.append(explanation);

    const sources = [...new Set(list(event.source_keys))];
    if (sources.length) page.append(sourceDisclosure(sources, () => openActivity(activities[0])));
    return page;
  }
  // 页面上仍是英文的病历内容句子：交给服务器核对（必须出自该患者已发布内容）后翻译，回来再显示一次。
  const requestedTranslations = new Set();
  // 请求过但没拿到译文的句子（模型服务忙、超时）：过一会儿再请求，最多 3 次；不再永远停在英文。
  // 服务器对已确认不通过检查的句子不会再调用模型，所以重试很便宜。
  const translationAttempts = new Map();
  const TRANSLATION_RETRY_MS = 8000;
  let translationRetriesWaiting = 0;
  function allowTranslationRetry(texts) {
    const retry = texts.filter((text) => {
      const attempts = (translationAttempts.get(text) || 0) + 1;
      translationAttempts.set(text, attempts);
      return attempts < 3;
    });
    if (!retry.length) return;
    translationRetriesWaiting += 1;
    setTimeout(() => {
      translationRetriesWaiting -= 1;
      retry.forEach((text) => requestedTranslations.delete(text)); scheduleTranslationSweep();
    }, TRANSLATION_RETRY_MS);
  }
  let translationRequestActive = false;
  function requestPageTranslations() {
    const i18n = globalThis.PathwayI18n;
    // 上一轮还没回来时先不取走漏译句子，等这一轮结束再一起补。
    if (translationRequestActive) return;
    const misses = i18n?.takeRenderMisses?.() || [];
    if (!i18n || i18n.isDefault || i18n.showingOriginal() || state.playbackReadOnly || translationRequestActive || !state.patientId) return;
    const texts = misses.filter((text) => !requestedTranslations.has(text) && text.length > 1).slice(0, 120);
    if (!texts.length) return;
    texts.forEach((text) => requestedTranslations.add(text));
    translationRequestActive = true;
    syncTranslationNotice();
    api(`/api/patients/${encodeURIComponent(state.patientId)}/translations/on-demand`, {method:"POST",
      body:JSON.stringify({lang:i18n.lang, texts})})
      .then((result) => {
        translationRequestActive = false;
        // 只重试服务器说“这次没译成、可以再试”的句子；检查没通过的句子按设计显示英文，不再等。
        allowTranslationRetry(list(result?.retry_later).filter((text) => texts.includes(text)));
        texts.filter((text) => !Object.prototype.hasOwnProperty.call(result?.translations || {}, text)
          && !list(result?.retry_later).includes(text)).forEach((text) => translationAttempts.set(text, 3));
        if (Object.keys(result?.translations || {}).length) {
          i18n.mergeContent(result.translations);
          // 弹出的详情框不随 render() 重画，先就地换掉已显示的英文。
          i18n.translateTree(document.body);
          render();
        }
        syncTranslationNotice();
        // 请求进行中新出现的漏译句子，等这一轮结束后再补。
        scheduleTranslationSweep();
      })
      .catch(() => { translationRequestActive = false; syncTranslationNotice(); allowTranslationRetry(texts); });
  }
  // “正在翻译”提示只看这一页的实际情况：页面上还有等着翻译的英文、或正在请求译文时才显示，只显示一条，
  // 翻完就收起。以前按整份病历是否译完来显示，页面早已全部译好时提示还挂着一分多钟，而且两条叠在一起。
  // 试过 3 次仍没有译文的句子（检查没通过，按设计显示英文）不再算“正在翻译”。
  function syncTranslationNotice() {
    const i18n = globalThis.PathwayI18n;
    const page = elements["pathway-content"]?.querySelector(".patient-page");
    if (!page) return;
    const waiting = !!i18n && !i18n.isDefault && !i18n.showingOriginal() && !state.playbackReadOnly && (translationRequestActive || translationRetriesWaiting > 0
      || list(i18n.pendingMisses?.()).some((text) => text.length > 1 && (translationAttempts.get(text) || 0) < 3));
    const existing = page.querySelector(".patient-translation-progress");
    if (!waiting) { existing?.remove(); return; }
    if (existing) return;
    const notice = node("p", "patient-translation-note patient-translation-progress", i18n.contentWasUsed()
      ? "Some care information is still being translated. It will appear in your language in about a minute."
      : "Preparing your care information in your language. This usually takes about a minute. Until then it is shown in English.");
    notice.setAttribute("role", "status");
    page.prepend(notice);
  }
  // 页面任何地方出现新内容（重画、详情框、异步载入的消息和知识讲解）后统一扫一遍，
  // 不依赖每段文字都记得经过 t()。
  let translationSweepQueued = false;
  function scheduleTranslationSweep() {
    const i18n = globalThis.PathwayI18n;
    if (!i18n || i18n.isDefault || translationSweepQueued) return;
    translationSweepQueued = true;
    setTimeout(() => {
      translationSweepQueued = false;
      i18n.translateTree(document.body);
      requestPageTranslations();
      syncTranslationNotice();
    }, 60);
  }
  function watchUntranslatedText() {
    if (!globalThis.PathwayI18n || globalThis.PathwayI18n.isDefault || !document.body || typeof MutationObserver !== "function") return;
    new MutationObserver(scheduleTranslationSweep).observe(document.body, {
      childList:true, subtree:true, characterData:true, attributes:true, attributeFilter:["aria-label", "placeholder", "title", "alt"]});
    scheduleTranslationSweep();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", watchUntranslatedText, {once:true});
  else watchUntranslatedText();
  // 页面用了病历内容译文时，说明这是自动翻译、以英文原文为准，并可随时切换查看原文。
  function machineTranslationNote() {
    const i18n = globalThis.PathwayI18n;
    if (!i18n || i18n.isDefault || !i18n.contentCount()) return null;
    const original = i18n.showingOriginal();
    if (!original && !i18n.contentWasUsed()) return null;
    const note = node("div", "patient-translation-note");
    note.append(node("p", "", original ? "Care information on this page is shown in the original English."
      : "Care information on this page was translated automatically from English. The English original is the official record."));
    const toggle = node("button", "patient-link", original ? "Show translation" : "Show original");
    toggle.type = "button";
    toggle.addEventListener("click", () => { i18n.toggleOriginal(); render(); });
    note.append(toggle);
    return note;
  }
  function render() {
    globalThis.PathwayI18n?.resetContentUse?.();
    if (state.playbackReadOnly) contactData = {routes: [], requests: [], urgent_contacts: []};
    if (contactPatient !== state.patientId) { contactData = null; contactVersion = null; }
    if (state.playbackReadOnly) contactData = {routes: [], requests: [], urgent_contacts: []};
    const content = elements["pathway-content"];
    const previousScroll = window.scrollY;
    const reading = capturePageReading(content);
    const wrapper = node("div", "patient-page");
    const tracks = list(state.view?.tracks);
    const summary = currentSummary(state.view?.patient_summary || {});
    const knownPatientId = state.selectedCase?.patient_id || state.selectedCase?.patientId;
    const patientName = state.view?.patient_name || (knownPatientId === state.patientId ? state.selectedCase.name : "") || "Your care";
    const page = currentPatientPage();
    wrapper.dataset.patientReadingContext = JSON.stringify([state.patientId, page,
      page === "assessment" ? state.patientAssessmentEventId : page === "step" ? state.patientContentEventId : null,
      state.playbackReadOnly ? [state.playbackKind, state.playbackManifest?.playback_id, state.playbackStep] : "live"]);
    document.getElementById("main-content")?.classList.toggle("patient-home-main", page === "home");
    document.getElementById("main-content")?.classList.toggle("patient-profile-main", page === "profile");
    document.getElementById("main-content")?.classList.toggle("patient-profile-hub-main", page === "my-profile" || page === "language");
    document.getElementById("main-content")?.classList.toggle("patient-care-main", ["care", "learn-instructions", "learn-general"].includes(page));
    document.getElementById("main-content")?.classList.toggle("patient-reports-main", page === "reports");
    document.getElementById("main-content")?.classList.toggle("patient-updates-main", page === "updates");
    document.getElementById("main-content")?.classList.toggle("patient-assessment-main", page === "assessment");
    document.getElementById("main-content")?.classList.toggle("patient-step-main", page === "step" || page === "update-detail" || page === "detail");
    elements["page-title"].textContent = pageTitle(page, patientName);
    const identity = document.getElementById("patient-name");
    if (identity) identity.textContent = patientName;
    const initials = document.getElementById("patient-initials");
    // 只用真实姓名的首字母；还没读到姓名时留空，不用占位文字（否则会出现 “Yc” 这样的英文缩写）。
    const realName = state.view?.patient_name || (knownPatientId === state.patientId ? state.selectedCase?.name : "") || "";
    if (initials) initials.textContent = realName.split(/\s+/).filter(Boolean).map((part) => part[0]).slice(0, 2).join("");
    // 用户 2026-12-07 要求患者页页头不显示“Updated …”更新时间。
    elements["page-meta"].textContent = "";
    if (state.role !== "patient" && elements["source-count"]) elements["source-count"].textContent = String(state.sources.length);
    updateMeter();
    ensurePatientNavigation(wrapper);
    updatePageNavigation();
    // 已发布、但一条护理记录都没有（首页状态 none）：照常显示各页，首页是设计稿“没有进行中的路径”。
    const noPathway = state.view?.patient_summary?.home?.kind === "none" && !state.view?.review_pending
      && !["awaiting_review", "updating"].includes(state.view?.status);
    if (["my-profile", "language", "assessment", "step", "update-detail", "detail"].includes(page) || noPathway || tracks.some((track) => list(track.activities).length)) {
      if (page === "my-profile") wrapper.append(renderProfileHub());
      else if (page === "language") wrapper.append(renderLanguagePage());
      else if (page === "home") wrapper.append(renderHomePage(summary, tracks));
      else if (page === "history") wrapper.append(renderHistoryPage(summary, tracks));
      else if (page === "assessment") wrapper.append(renderAssessmentPage(summary, tracks));
      else if (page === "step") wrapper.append(renderPatientEventPage());
      else if (page === "update-detail") wrapper.append(renderNotificationDetailPage());
      else if (page === "detail") wrapper.append(renderPatientDetailPage());
      else if (page === "care") {
        const pageContent = node("div", "patient-page-content patient-page-care");
        pageContent.append(renderLearnIntro(Boolean(renderLearnGeneral())));
        wrapper.append(pageContent);
      } else if (page === "learn-instructions" || page === "learn-general") {
        const pageContent = node("div", "patient-page-content patient-page-care patient-learn-subpage");
        pageContent.append(detailBackLink(pageLink("Back to Learn", "care")));
        if (page === "learn-instructions") {
          const instructions = node("section", "patient-learn-instructions"); instructions.id = "learn-care-instructions";
          const prose = renderHomeCareProse(summary);
          const care = renderCarePage(summary);
          if (prose) {
            // 设计稿护理说明页只有说明文字：“在这些情况下”已并入 When to seek help，相关链接由底部导航提供。
            care.querySelector(".patient-care-conditions")?.remove();
            care.querySelector(".patient-care-jump")?.remove();
            care.querySelector(".patient-care-related")?.remove();
            care.querySelector(".patient-care-empty")?.remove();
            instructions.append(prose);
          }
          instructions.append(care); pageContent.append(instructions);
        } else {
          pageContent.append(renderLearnGeneral() || node("p", "patient-detail-note", "No general information is linked to your current care yet."));
        }
        wrapper.append(pageContent);
      } else if (page === "reports") {
        const pageContent = node("div", "patient-page-content patient-page-reports");
        pageContent.append(renderReportsPage(summary)); wrapper.append(pageContent);
      } else if (page === "appointments") {
        const pageContent = node("div", "patient-page-content patient-page-appointments");
        pageContent.append(renderAppointmentsPage(summary)); wrapper.append(pageContent);
      } else if (page === "profile") {
        const pageContent = node("div", "patient-page-content patient-page-profile");
        pageContent.append(renderProfilePage(summary)); wrapper.append(pageContent);
      } else if (page === "updates") wrapper.append(renderNotificationsPage());
      else if (page === "contact") { wrapper.append(assistantEntryCard()); const messages = renderContactMessages(); if (messages) wrapper.append(messages); const urgent = urgentSection(); wrapper.append(urgent, healthCentreSection(), contactSection(urgent)); }
      else if (page === "assistant") wrapper.append(renderAssistantPage());
      const askCard = askAboutPageCard(page); if (askCard) wrapper.append(askCard);
      // “本页为自动翻译”放在页面最下面、一行小字：以前在每页最上面占一大块，还排在“返回”前面。
      const translationNote = machineTranslationNote(); if (translationNote) wrapper.append(translationNote);
      content.replaceChildren(wrapper); content.setAttribute("aria-busy", "false");
      attachInlineCallbackActions();
      if (previousScroll) window.scrollTo({top:previousScroll, behavior:"instant"});
      restorePageReading(content, reading);
      if (!previousScroll) scrollToCurrentPathwayStep();
      updatePageNavigation();
      if (!state.playbackReadOnly) loadContacts();
      refreshExplanations(state.view?.summary?.knowledge_snapshot_id);
      requestPageTranslations();
      return;
    }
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
    wrapper.append(page === "updates" ? renderNotificationsPage() : empty);
    if (page === "contact") wrapper.append(contactSection());
    content.replaceChildren(wrapper); content.setAttribute("aria-busy", "false");
    attachInlineCallbackActions();
    if (previousScroll) window.scrollTo({top:previousScroll, behavior:"instant"});
    restorePageReading(content, reading);
    updatePageNavigation();
    if (!state.playbackReadOnly) loadContacts();
      refreshExplanations(state.view?.summary?.knowledge_snapshot_id);
  }
  // 详情页属于打开它的主栏目：从 Home 来标 Home，从 Updates 来标 Updates，从 Profile 下各页来标 Profile。
  // 从另一份详情进入时沿用上一层的主栏目；直接打开地址且无来源时退回 Home。
  let lastPrimarySection = null;
  // 页面归属的底部栏目；报告和预约从 Pathway 进入，健康档案从 Profile 进入，Updates 不属于底部栏目。
  const primarySectionOfPage = {home:"home", history:"history", reports:"history", appointments:"history",
    care:"care", "learn-instructions":"care", "learn-general":"care", contact:"contact", assistant:"contact", "my-profile":"my-profile", language:"my-profile", profile:"my-profile", updates:null, "update-detail":null};
  function primarySectionForPage(page) {
    if (Object.hasOwn(primarySectionOfPage, page)) return primarySectionOfPage[page];
    const origin = new URLSearchParams(window.location.search).get("return_to");
    if (Object.hasOwn(primarySectionOfPage, origin)) return primarySectionOfPage[origin];
    return lastPrimarySection?.patientId === state.patientId ? lastPrimarySection.section : "home";
  }
  function updatePageNavigation() {
    const page = currentPatientPage();
    const count = Math.max(0, notificationUnreadCount());
    const activePage = primarySectionForPage(page);
    lastPrimarySection = {patientId:state.patientId, section:activePage};
    const brand = document.querySelector(".patient-brand-inner .brand");
    if (brand && state.patientId) brand.href = patientPageHref("home");
    document.querySelectorAll(".patient-page-nav a, .patient-updates-link").forEach((a) => {
      a.href = patientPageHref(a.dataset.patientPage);
      const current = a.dataset.patientPage === "updates" ? ["updates", "update-detail"].includes(page) && "page" : a.dataset.patientPage === activePage && (activePage === page ? "page" : "location");
      if (current) a.setAttribute("aria-current", current);
      else a.removeAttribute("aria-current");
      if (a.dataset.patientPage === "contact") a.classList.toggle("has-unread-message", Boolean(unreadMessageEvent()));
      if (a.dataset.patientPage === "updates") {
        const badge = a.querySelector(".patient-nav-badge");
        badge.textContent = count > 99 ? "99+" : String(count);
        badge.hidden = !count;
        a.setAttribute("aria-label", notificationsUnavailable() ? `Updates, could not be checked${count ? `, ${count} previously unread` : ""}`
          : count ? `Updates, ${count} unread` : "Updates");
      }
      // 设计稿只在首页右上角放 Updates 图标；其它页面顶部不放按钮。
      if (a.classList.contains("patient-updates-link")) a.hidden = page !== "home";
    });
  }
  function backToReportControl(result) {
    // 整页详情已有页头“返回”，不再在正文重复；旧弹窗流程仍保留回到报告的按钮。
    if (document.body.dataset.presentation === "patient" && currentPatientPage() === "detail") return null;
    return button("Back to test report", () => openReport(result));
  }
  function renderReportCareDetails(item, result, trigger) {
    showDrawer(item.patient_title || "Care instructions", "Related care", trigger);
    const body = elements["drawer-body"];
    const back = detailFrames.length < 2 ? backToReportControl(result) : null;
    if (back) body.append(back);
    if (item.kind === "conditional") body.append(node("span", "patient-status", "Only if needed"));
    if (item.scope_text) body.append(node("p", "patient-record-context", item.scope_text));
    if (result.care_context?.track_title) body.append(node("p", "patient-record-context", result.care_context.track_title));
    if (item.scheduled_start) body.append(row("calendar", item.contact?.period_label || "When", timeLabel(item)));
    if (item.contact?.who_contacts_whom) body.append(row("phone", "How it happens", item.contact.who_contacts_whom));
    if (item.patient_missed_call_text) body.append(node("p", "patient-body", item.patient_missed_call_text));
    if (item.location && !/^telephone\s*$/i.test(item.location)) body.append(row("pin", "Where", item.location));
    const lines = list(item.instruction_lines);
    if (lines.length) body.append(listText(lines));
    if (list(item.preparation).length) {
      const preparation = drawerSection("How to prepare"); preparation.append(listText(item.preparation)); body.append(preparation);
    }
    body.append(sourceDisclosure(item.source_keys, () => reportCareDetails(item, result)));
    const activity = findActivity(item.activity_id);
    const service = activity && contactServiceFor(activity);
    if (service) body.append(contactButton(service.label || "Ask your care team about this step", activity));
  }
  function renderReportCareList(items, result, title, trigger) {
    if (items.length === 1) { reportCareDetails(items[0], result, trigger); return; }
    showDrawer(title, "Related care", trigger);
    const body = elements["drawer-body"];
    const back = detailFrames.length < 2 ? backToReportControl(result) : null;
    if (back) body.append(back);
    items.forEach((item) => {
      const section = drawerSection(item.patient_title || "Care instructions");
      if (item.kind === "conditional") section.append(node("span", "patient-status", "Only if needed"));
      if (item.patient_text) section.append(node("p", "patient-body", item.patient_text));
      section.append(button("Read full instructions", (b) => reportCareDetails(item, result, b)));
      body.append(section);
    });
  }
  function appendReportFollowUp(body, result) {
    const followUp = result.report_follow_up;
    const section = drawerSection("Contact about this result");
    section.classList.add("patient-report-follow-up");
    if (followUp?.text) section.append(node("p", "patient-body", followUp.text));
    list(followUp?.arrangements).filter((item) => list(item.fact_ids).length && findActivity(item.activity_id))
      .forEach((item) => appendReportArrangement(section, item, result));
    appendReportQuestion(section, result);
    body.append(section);
  }
  function appendReportCare(body, result) {
    const context = result.care_context;
    const followUp = result.report_follow_up;
    if (!context) return;
    const actions = list(context.actions).filter((item) => item.scope !== "report_follow_up" && list(item.fact_ids).length && findActivity(item.activity_id));
    const setting = context.care_setting;
    const hasSetting = setting?.text && setting.kind !== "unknown";
    if (followUp && !actions.length && !hasSetting && !list(context.arrangement_notes).length && context.kind === "unknown") return;
    const section = drawerSection(followUp ? "Your other care" : "Your recorded care");
    section.classList.add("patient-report-other-care");
    if (context.track_title) section.append(node("p", "patient-report-care-scope", context.track_title));
    const care = actions.filter((item) => item.kind === "care");
    const arrangements = actions.filter((item) => item.kind === "arrangement");
    const conditional = actions.filter((item) => item.kind === "conditional");
    if (hasSetting && !(setting.kind === "complete" && context.kind === "complete")) section.append(node("p", "patient-body", setting.text));
    if (context.text && (context.kind !== "unknown" || (!setting?.text && !actions.length))) {
      if (context.text !== setting?.text) section.append(node("p", "patient-body", context.text));
    }
    appendArrangementNotes(section, context.arrangement_notes);
    if (care.length === 1) section.append(node("p", "patient-body", care[0].patient_text));
    if (care.length) {
      const title = context.track_title ? `${context.track_title} instructions` : "Care instructions";
      section.append(button(`View ${title}`, (b) => reportCareList(care, result, title, b)));
    }
    arrangements.forEach((item) => appendReportArrangement(section, item, result));
    if (conditional.length) {
      if (conditional.length === 1 && conditional[0].patient_text) section.append(node("p", "patient-body", conditional[0].patient_text));
      const title = conditional.length === 1 && /^contact\s/i.test(conditional[0].patient_title)
        ? "When to ask for help"
        : "Advice for specific situations";
      section.append(button(title, (b) => reportCareList(conditional, result, title, b)));
    }
    body.append(section);
  }
  function appendReportArrangement(section, item, result) {
    const entry = node("div", "patient-report-arrangement");
    entry.append(node("h4", "", item.patient_title || "Care arrangement"));
    if (item.scope_text) entry.append(node("p", "patient-record-context", item.scope_text));
    if (item.scheduled_start) entry.append(row("calendar", item.contact?.period_label || "When", timeLabel(item)));
    else {
      if (item.patient_text) entry.append(node("p", "patient-body", item.patient_text));
      entry.append(row("calendar", "When", "The time has not been recorded."));
    }
    if (item.contact?.who_contacts_whom) entry.append(node("p", "patient-body", item.contact.who_contacts_whom));
    if (item.responsibility_text) entry.append(node("p", "patient-body", item.responsibility_text));
    if (item.patient_missed_call_text) entry.append(node("p", "patient-body", item.patient_missed_call_text));
    entry.append(button(item.contact?.mode === "phone" ? "View call details" : "View appointment details", (b) => reportCareDetails(item, result, b)));
    section.append(entry);
  }
  function reportContactActivity(result) {
    const candidates = [result.activity_id, ...list(result.activity_ids)].map(findActivity)
      .filter((activity) => activity && activity.track_id === result.track_id);
    return candidates[0] || null;
  }
  function appendReportQuestion(section, result) {
    const slot = node("div", "patient-report-question");
    slot.dataset.reportContact = result.report_id || "";
    section.append(slot); fillReportQuestion(slot, result);
  }
  function fillReportQuestion(slot, result) {
    slot.replaceChildren();
    if (!contactData || contactPatient !== state.patientId || contactVersion !== state.view?.version) {
      slot.append(node("p", "patient-body", "Checking contact options…")); return;
    }
    const activity = reportContactActivity(result);
    const service = activity && contactServiceFor(activity);
    if (!service) {
      slot.append(node("p", "patient-body", "An online contact option for questions about this result has not been shared here.")); return;
    }
    slot.append(node("p", "patient-body", `Have a question? You can ask the ${service.service_name || "care team"}.`));
    if (service.hours) slot.append(node("p", "patient-contact-hours", service.hours));
    slot.append(contactButton("Ask about this result", activity, service, result, null, "patient-primary"));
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
        const recordTitle = title || (source ? patientSourceTitle(source) : "Original care record");
        const caption = [recordTitle, date ? formatDate(date) : ""].filter(Boolean).join(" · ");
        if (source) group.append(sourceLink(caption, key, () => openReport(result)));
        else group.append(node("p", "patient-body", `${caption}. The original record is not available here right now. The published result remains above.`));
      });
      contents.append(group);
    };
    const reportKeys = list(result.report_source_keys).length ? result.report_source_keys : list(result.source_keys);
    appendSources(reportKeys,
      result.source_kind === "formal_report" ? "Current report" : "Current result record", result.report_time || result.clinical_time,
      result.source_document_title || null);
    [result.clinical_review, result.patient_discussion, result.result_contact,
      ...list(result.result_contacts),
      ...list(result.partial_reviews), ...list(result.partial_discussions),
      ...list(result.references), ...list(result.report_events)].filter(Boolean)
      .forEach((event) => appendSources(event.source_keys, "Care records about this result", event.occurred_at));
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
  function renderReport(result, trigger) {
    showDrawer(result.patient_title || result.title || "Your test result", result.source_kind === "formal_report" ? "Test report" : "Result in your care record", trigger);
    const body = elements["drawer-body"];
    body.append(reportMetadata(result));
    const section = drawerSection("Your result");
    section.classList.add("patient-report-result");
    if (result.corrected) {
      section.append(node("p", "patient-change-note", result.correction_kind === "amendment"
        ? "This report's information was updated. The current result is shown below."
        : "This report was corrected. The current result is shown below."));
    }
    if (result.patient_text) section.append(node("p", "patient-body", result.patient_text));
    const words = languageHelp(result);
    if (words) section.append(rememberedDetails(`report-words-${entityKey(result)}`, "Explain words in this report", words, "patient-more patient-word-help-toggle"));
    const detailLines = list(result.patient_detail_lines || result.result_lines).filter((line) => line && line !== result.patient_text);
    if (result.corrected && list(result.result_changes).length) {
      const comparison = node("div", "patient-report-comparison");
      list(result.result_changes).forEach((change) => {
        const pair = node("div", "patient-report-change-pair");
        pair.append(node("p", "patient-report-current", `Current result: ${change.current_text}`), node("p", "patient-report-old", `Earlier result: ${change.previous_text}`));
        comparison.append(pair);
      });
      section.append(rememberedDetails(`report-comparison-${entityKey(result)}`, "What was corrected", comparison));
    }
    body.append(section);
    if (result.corrected && result.correction_does_not_change_plan) body.append(node("p", "patient-detail-note", "This report correction does not itself change your diagnosis, medicines, or appointments."));
    const review = drawerSection("Review and explanation");
    review.classList.add("patient-report-review-section");
    review.append(node("p", "patient-report-review", resultReviewText(result))); body.append(review);
    appendReportFollowUp(body, result);
    if (detailLines.length) {
      const details = drawerSection("Report details"); details.classList.add("patient-report-details");
      details.append(rememberedDetails(`report-findings-${entityKey(result)}`, "Full result details", listText(detailLines))); body.append(details);
    }
    appendReportCare(body, result);
    if (list(result.references).length) {
      const notes = node("div", "patient-report-notes");
      const seenNotes = new Set();
      list(result.references).forEach((reference) => {
        const key = JSON.stringify([...list(reference.source_keys)].sort());
        if (seenNotes.has(key)) return;
        seenNotes.add(key);
        const entry = node("div", "patient-team-record-entry");
        if (reference.occurred_at) entry.append(node("p", "patient-completed-date", formatDate(reference.occurred_at)));
        entry.append(node("p", "patient-body", reference.patient_text || "Your care note refers to this result."));
        const sourceKeys = [...new Set(list(reference.source_keys))];
        sourceKeys.forEach((sourceKey) => {
          const source = state.sources.find((item) => item.key === sourceKey);
          if (source) entry.append(sourceLink(sourceKeys.length === 1 ? "Read this care note" : patientSourceTitle(source),
            sourceKey, () => openReport(result)));
          else entry.append(node("p", "patient-body", "The original care note is not available here right now."));
        });
        notes.append(entry);
      });
      body.append(rememberedDetails(`report-notes-${entityKey(result)}`, "Mentioned in your care notes", notes));
    }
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
  function renderReportMessage(message, result, trigger) {
    const isMessage = message.source_kind === "patient_message";
    showDrawer(message.patient_title || (isMessage ? "Care-team message" : "Care note"), isMessage ? "Message about your result" : "Care note about your result", trigger);
    const body = elements["drawer-body"];
    const meta = node("div", "patient-message-meta");
    meta.append(node("span", "patient-message-kind", isMessage ? "Care-team message" : "Care note"));
    if (message.sent_at) meta.append(node("p", "patient-completed-date", `${isMessage ? "Sent" : "Recorded"}: ${formatDate(message.sent_at)}`));
    body.append(meta);
    if (message.related_to_earlier_revision) {
      body.append(node("p", "patient-change-note", "The result mentioned here is from before the report was corrected. The current result is in the test report."));
      body.append(button("View the current result", () => openReport(result)));
    }
    if (message.patient_text || message.text) {
      const content = node("section", "patient-message-content");
      content.append(node("h3", "", isMessage ? "In this message" : "What was recorded"), node("p", "patient-body", message.patient_text || message.text));
      body.append(content);
    }
    const words = languageHelp(message); if (words) body.append(words);
    const related = drawerSection("Related test report");
    related.append(node("p", "patient-body", "For the current result and any explanation from your care team, open the report."), navigationButton("View the test report", reportRoute(result)));
    body.append(related);
    const activity = findActivity(message.activity_id);
    if (activity) body.append(button(isMessage ? "View the full message record" : "View the full care note", (b) => openActivity(activity, b)));
    body.append(sourceDisclosure(message.source_keys, () => openReportMessage(message, result)));
    // 整页详情已有页头“返回”和上方“View the test report”，不再重复第三个入口。
    if (detailFrames.length < 2 && currentPatientPage() !== "detail") body.append(button("Back to test result", () => openReport(result)));
  }
  function renderCareNoteDate(raw, trigger) {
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
  const appointmentCopyFillers = new Set([
    "a", "an", "and", "appointment", "arranged", "at", "be", "between", "booked", "booking",
    "by", "date", "expected", "for", "from", "have", "in", "is", "it", "of", "on", "or",
    "planned", "scheduled", "the", "this", "time", "to", "was", "were", "will", "with", "would",
    "you", "your",
  ]);
  const appointmentWordNumbers = new Map([
    ["one", "1"], ["two", "2"], ["three", "3"], ["four", "4"], ["five", "5"],
    ["six", "6"], ["seven", "7"], ["eight", "8"], ["nine", "9"], ["ten", "10"],
    ["eleven", "11"], ["twelve", "12"],
  ]);
  function appointmentCopyTokens(value) {
    let text = textValue(value).toLowerCase()
      .replace(/\bnoon\s+(?:and|to|until)\s+(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b/g,
        (_, hourText) => `12:00 ${(Number(appointmentWordNumbers.get(hourText)) % 12) + 12}:00`)
      .replace(/\bnoon\b/g, "12:00")
      .replace(/\bmidnight\b/g, "00:00")
      .replace(/\bphysician\b/g, "doctor")
      .replace(/\b(contact|contacts|contacted|contacting|phone|phones|phoned|telephones?|called|calling|calls|ring|rings|rang)\b/g, "call");
    text = text.replace(/\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(am|pm)\b/g,
      (_, hourText, meridiem) => {
        const hour = Number(appointmentWordNumbers.get(hourText));
        return String((hour % 12) + (meridiem === "pm" ? 12 : 0));
      });
    text = text.replace(/\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b/g, (_, hourText, minuteText = "00", meridiem) => {
      const hour = Number(hourText);
      return `${String((hour % 12) + (meridiem === "pm" ? 12 : 0))} ${minuteText}`;
    });
    text = text.replace(/\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b/g,
      (word) => appointmentWordNumbers.get(word));
    return text.split(/[^a-z0-9]+/).filter(Boolean).map((token) => {
      if (["calls", "called", "calling", "rings", "rang"].includes(token)) return "call";
      if (["phones", "phoned", "telephone", "telephones"].includes(token)) return "phone";
      return token;
    });
  }
  // 只比较详情中实际显示的字段，不凭活动类型猜患者已经看到了什么。
  function appointmentCopyRepeatsVisibleDetails(copy, item, visibleStatus = "") {
    const visible = [
      item.patient_title, timeLabel(item), item.arrival_time, item.local_arrival_time,
      item.contact.who_contacts_whom, item.historical_contact_text, item.contact.modality_note,
      item.location, visibleStatus, ...list(item.preparation),
    ];
    const statusTokens = appointmentCopyTokens(visibleStatus);
    const completedStatus = statusTokens.some((token) => ["complete", "completed", "finished", "done"].includes(token));
    const comparedCopy = completedStatus ? textValue(copy).replace(/\b(took place|happened|occurred|was held)\b/gi, "completed") : copy;
    const visibleTokens = new Set(visible.flatMap(appointmentCopyTokens));
    const uniqueTokens = appointmentCopyTokens(comparedCopy).filter((token) => !appointmentCopyFillers.has(token));
    return uniqueTokens.length > 0 && uniqueTokens.every((token) => visibleTokens.has(token));
  }
  function isShortAppointmentCopy(value) {
    const text = textValue(value).trim();
    return text.length <= 220 && text.split(/\s+/).length <= 28;
  }
  function renderActivity(activity, trigger) {
    const completeInstructions = summaryItems().filter((item) => item.activity_id === activity.id
      && item.instruction_context && list(item.instruction_lines).length);
    if (completeInstructions.length && new Set(completeInstructions.map((item) => JSON.stringify(item.instruction_context))).size === 1) {
      renderAction(completeInstructions[0], trigger); return;
    }
    if (display(activity).schedule_role === "care_note_date") { renderCareNoteDate(activity, trigger); return; }
    const teamRecords = careTeamRecordsFor(activity);
    if (teamRecords.length) {
      const record = combinedCareTeamRecord(activity, teamRecords);
      const staffIds = new Set(record.fact_ids);
      renderCareTeamRecord(record, trigger, {otherFacts:list(activity.facts).filter((fact) => !staffIds.has(fact.fact_id))}); return;
    }
    const item = display(activity);
    showDrawer(item.patient_title || activity.title || "Care details", "Your care", trigger);
    const body = elements["drawer-body"];
    const scope = item.applicability || {};
    const arrangement = item.arrangement_context;
    const historicalArrangement = Boolean(arrangement?.historical || arrangement?.is_current_arrangement === false);
    const appointmentRecord = list(activity.facts).some((fact) => fact.fact_type === "appointment"
      && !fact.is_historical && !fact.is_negated);
    const earlierInstructions = !appointmentRecord && scope.state === "ended";
    const unconfirmedScope = !appointmentRecord && hasUncertainPatientInstructions(item);
    const negative = list(activity.facts).length && list(activity.facts).every((f) => f.is_negated);
    const label = activity.patient_display?.status_label || (activity.status === "confirmed" && (negative || activity.activity_type !== "diagnosis") ? "Recorded by your care team" : statusLabel(activity.status));
    const status = node("span", `patient-status ${statusClass(activity.status)}`, ["past_unconfirmed", "completion_unconfirmed"].includes(arrangement?.state) ? arrangement.status_label : earlierInstructions ? "Earlier care instructions" : label);
    body.append(status);
    const medicine = publishedMedicineSummary(activity);
    const when = medicine ? "" : timeLabel(item);
    if (historicalArrangement && arrangement.notice) body.append(node("p", "patient-detail-note", arrangement.notice));
    else if (earlierInstructions) body.append(node("p", "patient-detail-note", scope.history_note || "These instructions were for an earlier part of your care. They are kept here as a record."));
    else if (unconfirmedScope) body.append(node("p", "patient-detail-note", "These instructions were recorded for a specific part of your care. This record does not confirm whether they apply now."));
    else if (!appointmentRecord && scope.state === "conditional") body.append(node("p", "patient-detail-note", "These instructions apply only under the condition described below."));
    if (when) body.append(row("clock", historicalArrangement ? "Recorded planned time" : item.contact.period_label || "When", when));
    else if (activity.performed_start || activity.clinical_time) body.append(row("calendar", "Date", formatDate(activity.performed_start || activity.clinical_time)));
    if (item.arrival_time || item.local_arrival_time) body.append(row("clock", historicalArrangement ? "Recorded arrival instruction" : "Please arrive", clock(item.arrival_time) || item.local_arrival_time || formatDate(item.arrival_time)));
    if (item.contact.who_contacts_whom) body.append(row("phone", historicalArrangement ? "Recorded contact" : "How it happens", item.contact.who_contacts_whom));
    if (item.historical_contact_text) body.append(row("phone", "Earlier contact plan", item.historical_contact_text));
    if (item.contact.modality_note) body.append(row("info", "To be confirmed", item.contact.modality_note));
    // 电话、视频联系的“地点”写的是联系方式（Telephone），上面“已记录的联系”已经说明，不再当作地点显示。
    if (item.location && !/^(?:by )?(?:tele)?phone$|^video(?: call)?$/i.test(String(item.location).trim()))
      body.append(row("pin", historicalArrangement ? "Recorded location" : "Where", item.location));
    if (item.preparation.length && !historicalArrangement && !earlierInstructions && !unconfirmedScope && !["completed", "performed", "final", "stopped", "cancelled", "refuted"].includes(activity.status)) { const s = drawerSection("How to prepare"); s.append(listText(item.preparation)); body.append(s); }
    if (list(item.historical_preparation).length) {
      const earlier = node("div", "patient-appointment-preparation-history-body");
      earlier.append(node("p", "patient-record-context", "Recorded for this appointment · kept as history, not as a new task"), listText(item.historical_preparation));
      body.append(rememberedDetails(`arrangement-preparation-${entityKey(activity)}`, "Earlier preparation instructions", earlier, "patient-more patient-appointment-preparation-history"));
    }
    const responsibility = responsibleFor(item); if (responsibility && !historicalArrangement && !earlierInstructions && !unconfirmedScope && !["completed", "performed", "final", "stopped", "cancelled", "refuted"].includes(activity.status)) body.append(responsibility);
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
      const bookingFacts = list(activity.facts).filter((fact) => fact.fact_type === "appointment" && !fact.is_historical && !fact.is_negated);
      const visibleAppointmentDetails = Boolean(when || activity.performed_start || activity.clinical_time || item.arrival_time
        || item.local_arrival_time || item.contact.who_contacts_whom || item.contact.modality_note || item.location
        || list(item.preparation).length);
      const projectAppointmentFacts = bookingFacts.length && visibleAppointmentDetails && !historicalArrangement && !changedBooking;
      if (!changedBooking && projectAppointmentFacts) {
        const copy = (fact) => activity.patient_display?.fact_copy?.[fact.fact_id] || fact.text;
        const otherFacts = list(activity.facts).filter((fact) => !bookingFacts.includes(fact));
        if (otherFacts.length) {
          const instructions = drawerSection("What your care team recorded");
          const scopedInstructions = otherFacts.some((fact) => ["instruction", "order", "work_plan"].includes(fact.fact_type)
            && ["ended", "unknown"].includes(activity.instruction_applicability?.[fact.fact_id]?.state));
          if (mixedHistory || scopedInstructions || Object.keys(activity.temporal_instructions || {}).length) appendRecordedFacts(instructions, activity, otherFacts);
          else instructions.append(listText(otherFacts.map(copy)));
          body.append(instructions);
        }
        const normalizeRecordText = (value) => textValue(value).replace(/\s+/g, " ").trim().toLowerCase();
        const summaryCopies = new Set([
          item.patient_text,
          ...list(activity.patient_display?.facts_text),
        ].map(normalizeRecordText).filter(Boolean));
        const additionalBookingCopies = [...new Set(bookingFacts.map(copy).map(textValue).map((value) => value.trim()).filter(Boolean))]
          .filter((value) => !summaryCopies.has(normalizeRecordText(value)) && !appointmentCopyRepeatsVisibleDetails(value, item, label));
        const directCopies = additionalBookingCopies.filter(isShortAppointmentCopy);
        const supportingCopies = additionalBookingCopies.filter((value) => !isShortAppointmentCopy(value));
        if (directCopies.length) {
          const booking = drawerSection("Additional appointment information");
          booking.append(listText(directCopies)); body.append(booking);
        }
        if (supportingCopies.length) {
          const booking = drawerSection("Further details from your care record");
          booking.append(listText(supportingCopies));
          body.append(rememberedDetails(`recorded-${entityKey(activity)}`, "Further appointment details", booking, "patient-more patient-record-details"));
        }
      } else if (!changedBooking) {
        const scopedInstructions = list(activity.facts).some((fact) => ["instruction", "order", "work_plan"].includes(fact.fact_type)
          && ["ended", "unknown"].includes(activity.instruction_applicability?.[fact.fact_id]?.state));
        if (historicalArrangement || mixedHistory || scopedInstructions || Object.keys(activity.temporal_instructions || {}).length) appendRecordedFacts(s, activity, list(activity.facts));
        else s.append(listText(facts));
      }
      if (changedBooking) body.append(s);
      else if (!projectAppointmentFacts && medicine) body.append(rememberedDetails(`prescription-record-${entityKey(activity)}`, "Recorded prescription and instructions", s));
      else if (!projectAppointmentFacts) body.append(s);
    }
    if (!body.querySelector(".patient-word-help")) { const words = languageHelp(activity); if (words) body.append(words); }
    const explanation = knowledgeSlot(activity); if (explanation) body.append(explanation);
    const knowledge = list(activity.knowledge).map((x) => ({...x, url:x.url || x.source?.url})).filter((x) => safeKnowledgeUrl(x.url));
    if (knowledge.length) {
      const s = drawerSection("Understand this part of your care");
      knowledge.forEach((item) => {
        const link=renderKnowledgeLinkPreview(item);if(link)s.append(link);
      }); body.append(s);
    }
    body.append(sourceDisclosure([...new Set([...list(activity.source_keys), ...list(scope.source_keys)])], () => openActivity(activity)));
    if (contactServiceFor(activity)) body.append(contactButton("Contact your care team about this step", activity));
  }
  function renderAction(raw, trigger) {
    const historicalInstruction = raw.history_only === true && raw.applicability?.state === "ended";
    const item = historicalInstruction ? {...display(raw), ...raw, medicine_summary:null,
      care_team_instruction_lines:[], responsibility:null, contact:{}, preparation:[]} : display(raw);
    const ids = list(item.activity_ids).length ? item.activity_ids : [item.activity_id];
    if (!historicalInstruction && ids.length < 2 && (item.arrangement_context?.historical || item.arrangement_context?.is_current_arrangement === false)) { const activity = findActivity(item.activity_id); if (activity) openActivity(activity, trigger); return; }
    if (ids.length < 2 && !list(item.instruction_lines).length && !item.medicine_summary) { const activity = findActivity(item.activity_id); if (activity) openActivity(activity, trigger); return; }
    showDrawer(item.patient_title || item.title || "Your care instructions", "Your care", trigger);
    const body = elements["drawer-body"];
    if (historicalInstruction) {
      const replaced = raw.applicability.reason === "recorded_instruction_replaced";
      body.append(node("span", "patient-status", replaced ? "Replaced by a later instruction" : "Earlier care instructions"));
      body.append(node("p", "patient-detail-note", raw.applicability.history_note || (replaced
        ? "A later instruction replaced this earlier note. This note is kept for your history, not as something to do now."
        : "These instructions have ended. They are kept here as a record, not as something to do now.")));
      if (raw.applicability.resolved_at) body.append(row("calendar", replaced ? "Replacement recorded" : "Ended", formatDate(raw.applicability.resolved_at)));
      const replacements = list(raw.applicability.replacement_activity_ids).map(findActivity).filter(Boolean);
      if (replaced && replacements.length === 1) body.append(button("Read the later instruction", (b) => openActivity(replacements[0], b)));
    } else if (raw.applicability?.state === "upcoming") {
      body.append(node("span", "patient-status", "Starts later"));
      body.append(node("p", "patient-detail-note", "These instructions start later. Follow the time and conditions shown below."));
    } else if (["unknown", "uncertain"].includes(item.applicability?.state)
      || (!item.applicability?.state && (Object.hasOwn(item, "applicability") || item.conditional || item.status === "conditional"))) {
      body.append(node("span", "patient-status", "Needs checking"));
      body.append(node("p", "patient-detail-note", "The record does not confirm when these instructions apply. Ask your care team if you are unsure."));
    } else if (item.responsibility) body.append(node("p", "patient-detail-note", item.responsibility));
    const instructions = drawerSection(historicalInstruction ? "Earlier instructions" : item.medicine_summary ? "Your prescribed medicine" : "Your instructions");
    instructions.append(item.medicine_summary ? medicineInstructions(item) : listText(list(item.instruction_lines).length ? item.instruction_lines : item.texts)); body.append(instructions);
    const context = instructionContext(item); if (context) body.append(context);
    const words = languageHelp(item); if (words) body.append(words);
    if (item.medicine_summary && list(item.instruction_lines).length) body.append(rememberedDetails(`prescription-wording-${entityKey(item)}`, "Recorded prescription and instructions", listText(item.instruction_lines)));
    if (list(item.care_team_instruction_lines).length) body.append(rememberedDetails(`nurse-dressing-instructions-${entityKey(item)}`, "Instructions for your nurse", listText(item.care_team_instruction_lines)));
    const explanation = knowledgeSlot(item); if (explanation) body.append(explanation);
    const related = drawerSection("Related care details");
    ids.forEach((id) => { const a = findActivity(id); if (a) related.append(button(display(a).patient_title || a.title, (b) => openActivity(a, b))); });
    body.append(item.medicine_summary ? rememberedDetails(`prescription-related-${entityKey(item)}`, "Related prescription records", related) : related);
    body.append(sourceDisclosure(item.source_keys, () => openAction(raw)));
    const activity = findActivity(item.activity_id); if (activity && contactServiceFor(activity)) body.append(contactButton("Ask about these instructions", activity));
  }
  function renderSource(key, back, source, sourceStatus = "ready") {
    const pageMode = Boolean(state.patientDetailPageBody && state.patientDetailPageHeading);
    const title = source ? patientSourceTitle(source) : "Care record";
    showDrawer(title, "Original care record");
    const body = elements["drawer-body"];
    if (pageMode) {
      const heading = state.patientDetailPageHeading;
      heading.textContent = title;
      heading.classList.add("patient-source-detail-heading");
      const category = node("p", "patient-source-kind", "Original care record");
      heading.before(category);
    } else if (back && detailFrames.length < 2) body.append(button("Back to care details", back, "patient-link patient-back"));
    if (sourceStatus === "loading") {
      const loading = node("p", "patient-body", "Loading the original record from this update…");
      loading.setAttribute("role", "status"); body.append(loading); return;
    }
    if (sourceStatus === "error") {
      body.append(node("p", "patient-body", "The original record could not be loaded right now."), button("Try loading this record again", () => {
        notificationReports.delete(notificationReportKey(detailRoute));
        if (currentPatientPage() === "detail") render(); else renderDetail();
      }, "patient-primary"));
      return;
    }
    if (!source) { body.append(node("p", "patient-body", "This original record is not available right now. Your care details remain available.")); return; }
    body.append(node("p", pageMode ? "patient-detail-note patient-source-note" : "patient-detail-note", detailRoute?.notificationRecordKind === "withdrawal"
      ? "This is the record withdrawing the report, kept as written. Go back to the update for the report and its current status."
      : detailRoute?.historicalReport ? "This is the original report from this update, kept as written. Go back to the update to check whether a newer report is available."
      : "This is the original record, kept as written. Use your care pages for current information."));
    const payload = source.sourcePayload || source.source_payload || {};
    const date = source.clinicalTime || source.clinical_time;
    const metadata = node("div", "patient-original-metadata");
    if (date) metadata.append(row("calendar", "Date in the original record", formatDate(date)));
    const written = source.authoredAt || source.authored_at || payload.authoredAt;
    if (written && written !== date) metadata.append(row("clock", "Record written", formatDate(written)));
    const author = source.authorRole || source.author_role || payload.authorRole;
    if (author) metadata.append(row("info", "Recorded by", author));
    if (payload.organizationContext) metadata.append(row("pin", "Service recorded in the document", payload.organizationContext));
    if (metadata.childNodes.length) body.append(metadata);
    if (payload.completionQuote && payload.completionEvidenceClinicalTime) {
      body.append(row("calendar", "Completion evidence dated", formatDate(payload.completionEvidenceClinicalTime)));
    }
    const text = payload.content || payload.text || payload.body || payload.note;
    if (typeof text === "string") {
      // 逐行放进页面：每行单独翻译和核对；版面仍按原文换行显示。
      const note = node("div", "patient-original-note");
      text.split("\n").forEach((line, index) => {
        if (index) note.append("\n");
        if (line.trim()) note.append(node("span", "", line)); else note.append(line);
      });
      body.append(note);
    }
    else if (Array.isArray(text)) text.forEach((part) => body.append(node("p", "patient-body", textValue(part))));
    else {
      const values = Object.entries(payload).filter(([name, value]) => typeof value === "string" && !/id$|hash|resource|schema|endpoint|url|key|version/i.test(name));
      body.append(detailGrid(values.map(([key, value]) => [human(key), value])));
    }
  }
  // Contact 页（2026-12-03 按团队 Figma）：先列医护发来的消息（已发布的消息类步骤，新的在上），
  // 点开是这条消息的详情页；下面是联系方式和紧急求助。
  function messageHeader(event) {
    const documents = list(event.source_keys).map((key) => state.view?.source_documents?.[key]).filter(Boolean);
    const message = documents.find((doc) => /\b(?:message|letter)\b/i.test(textValue(doc.documentType)));
    const content = textValue(message?.content);
    const from = content.match(/^From:\s*(.+)$/m)?.[1]?.trim() || "";
    const subject = content.match(/^Subject:\s*(.+)$/m)?.[1]?.trim() || "";
    return {from, subject, role: documents.map((doc) => doc.author_role).find(Boolean) || ""};
  }
  // 设计稿把发信人分两行：姓名，下面一行职位和单位。只按原文 From 行的第一个逗号分开，不改字。
  function messageSender(header) {
    const from = textValue(header.from).trim();
    const comma = from.indexOf(",");
    if (comma < 0) return {name:from, role:textValue(header.role)};
    const role = from.slice(comma + 1).trim();
    return {name:from.slice(0, comma).trim(), role:role.charAt(0).toUpperCase() + role.slice(1)};
  }
  // 设计稿“打开的消息”（Prototype MESSAGES-message open）：返回链接，下面一张白卡，
  // 先是发信人姓名和职位，再逐行原样显示医护写的消息。
  function renderOpenMessage(page, event, returnPage) {
    const message = event.verbatim_message;
    const header = messageHeader(event);
    const sender = messageSender(header.from ? header : {from:textValue(message.from_line).replace(/^From:\s*/i, ""), role:header.role});
    const card = node("article", "patient-message-open");
    const who = node("header", "patient-message-open-sender");
    who.append(node("h1", "", sender.name || event.title || "Message from your care team"));
    if (sender.role) who.append(node("p", "", sender.role));
    const body = node("div", "patient-message-open-body");
    body.dataset.verbatim = "true";
    list(message.lines).forEach((line) => body.append(node("p", "", line)));
    card.append(who, body);
    page.append(card);
    return page;
  }
  function messageCard(event, returnPage) {
    const link = patientEventPageLink("", event, returnPage, "patient-message-card");
    if (!link) return null;
    const copy = node("span", "patient-message-copy");
    // 设计稿消息卡：发信人、日期、主题。只从消息类原文自带的 “From:” “Subject:” 行读取，读不到时用作者角色，不猜姓名。
    const header = messageHeader(event);
    const date = patientEventTime(event).replace(/^[A-Za-z]+day /, "").replace(/ at .*$/, "");
    copy.append(node("strong", "", messageSender(header).name || event.title || "Message from your care team"),
      node("span", "patient-message-date", header.from ? date : header.role ? `From: ${header.role} · ${date}` : date));
    if (header.subject) copy.append(node("span", "patient-message-subject", header.subject));
    link.append(icon("mail", 28), copy);
    return link;
  }
  // 设计稿首页：有医护发来的未读消息时显示 “You have an unread message” 和这条消息的卡片。
  function unreadMessageEvent() {
    const messages = (publishedPatientEvents() || []).filter((event) => event.kind === "message");
    // 回看里没有已读记录：消息从送达起、到当天结束前都按“未读”显示（芬兰当地日期），之后不再提示。
    if (state.playbackReadOnly) {
      const day = (value) => textValue(value).slice(0, 10);
      const today = day(state.view?.as_of);
      return [...messages].reverse().find((event) => today
        && day(event.occurred_time?.value || event.recorded_at) === today) || null;
    }
    const unread = patientNotifications().filter((item) => notificationIsUnread(item) && item.kind === "message");
    for (const item of unread.reverse()) {
      const target = notificationIdentity(item);
      let match = messages.find((event) => target.eventId && event.event_id === target.eventId);
      // 通知常只带活动 ID：按这条活动所属的消息步骤或同一份来源原文找回消息。
      const activity = !match && notificationActivity(target, item);
      if (activity) {
        const keys = new Set(list(activity.facts).map((fact) => fact.source_key).filter(Boolean));
        match = messages.find((event) => list(event.activity_ids).includes(activity.id))
          || messages.find((event) => list(event.source_keys).some((key) => keys.has(key)));
      }
      if (match) return match;
    }
    return null;
  }
  function renderHomeUnreadMessage() {
    const event = unreadMessageEvent();
    const card = event && messageCard(event, "home");
    if (!card) return null;
    const section = node("section", "patient-home-unread-message");
    section.append(node("h2", "", "You have an unread message"), card);
    return section;
  }
  function renderContactMessages() {
    const messages = (publishedPatientEvents() || []).filter((event) => event.kind === "message").reverse();
    if (!messages.length) return null;
    const section = node("section", "patient-contact-messages");
    section.append(node("h2", "", "Messages"));
    const listNode = node("ul", "patient-message-list");
    messages.forEach((event) => {
      const link = messageCard(event, "contact");
      if (!link) return;
      const li = node("li"); li.append(link); listNode.append(li);
    });
    section.append(listNode);
    return section;
  }
  // 智能助手：讲解已发布病历、回答一般健康问题；不给医疗建议。聊天只存在本标签页，不传到服务器保存。
  // 一段对话按“话题”自动分段：从哪张卡片、哪个词点进来就是一个话题；换话题、闲置 30 分钟或病历更新后自动开新话题，
  // 发给模型的只有当前话题。总量最多保留最近 3 个话题、30 条消息。
  // 就诊流程回顾里也能问助手：助手只依据回看当前这一步的内容回答；每一步各自一段对话，和正式页面的对话分开保存，
  // 免得后面才收到的结果混进前面步骤的对话。
  function assistantPlayback() {
    if (!state.playbackReadOnly) return null;
    return {mode:state.playbackKind || "source", step:Number(state.playbackStep || 0), playback_id:state.playbackManifest?.playback_id || null};
  }
  function assistantScope() {
    const playback = assistantPlayback();
    return playback ? `${state.patientId}:review:${playback.mode}:${playback.playback_id || ""}:${playback.step}` : state.patientId;
  }
  const assistantStorageKey = () => `pathway-assistant:${assistantScope()}`;
  const ASSISTANT_IDLE_MS = 30 * 60 * 1000;
  function assistantStore() {
    try {
      const raw = JSON.parse(sessionStorage.getItem(assistantStorageKey()) || "null");
      if (Array.isArray(raw)) {
        // 旧格式（只有消息列表）：整体当作一个已结束的话题。
        return {topics:raw.length ? [{id:"t-old", key:"general", title:"", version:null, started_at:0}] : [],
          messages:raw.map((message) => ({...message, topic_id:message.topic_id || "t-old", at:message.at || 0}))};
      }
      return raw && Array.isArray(raw.messages) ? {topics:list(raw.topics), messages:raw.messages} : {topics:[], messages:[]};
    } catch { return {topics:[], messages:[]}; }
  }
  function writeAssistantStore(store) {
    // 已发给医护的消息不会因此丢失：它们在“联系”页的回电请求里另有记录。
    const topics = store.topics.slice(-3);
    const keep = new Set(topics.map((topic) => topic.id));
    const messages = store.messages.filter((message) => keep.has(message.topic_id)).slice(-30);
    try { sessionStorage.setItem(assistantStorageKey(), JSON.stringify({v:2, topics, messages})); } catch { /* 隐私模式 */ }
  }
  function assistantMessages() { return assistantStore().messages; }
  function saveAssistantMessages(messages) { writeAssistantStore({...assistantStore(), messages}); }
  function clearAssistantHistory() { try { sessionStorage.removeItem(assistantStorageKey()); } catch { /* 隐私模式 */ } }
  function assistantTopicKey(context) {
    if (!context) return "general";
    return context.term ? `term:${context.step_id || ""}:${context.term}` : `step:${context.step_id || context.title || ""}`;
  }
  function assistantTopicStale(topic, messages) {
    if (!topic) return true;
    const last = messages.filter((message) => message.topic_id === topic.id)
      .reduce((latest, message) => Math.max(latest, message.at || 0), topic.started_at || 0);
    return Date.now() - last > ASSISTANT_IDLE_MS || assistantTopicOutdated(topic);
  }
  // 病历在这段对话之后更新过：旧回答可能已经过时。
  function assistantTopicOutdated(topic) {
    return topic?.version != null && state.view?.version != null && topic.version !== state.view.version;
  }
  function ensureAssistantTopic(context) {
    const store = assistantStore();
    const current = store.topics[store.topics.length - 1];
    const key = assistantTopicKey(context);
    if (current && current.key === key && !assistantTopicStale(current, store.messages)) return current;
    const topic = {id:`t-${Date.now()}`, key, title:context?.term ? `“${context.term}”` : context?.title || "",
      started_at:Date.now(), version:state.view?.version ?? null};
    writeAssistantStore({...store, topics:[...store.topics, topic]});
    return topic;
  }
  function assistantTopicDivider(topic) {
    return node("p", "patient-assistant-topic", topic?.title ? `New topic: ${topic.title}` : "New conversation");
  }
  function assistantClearButton() {
    const clear = node("button", "patient-link patient-assistant-clear", "Clear chat history"); clear.type = "button";
    clear.addEventListener("click", () => {
      if (!window.confirm(t("Clear this chat? The messages on this device will be deleted. Requests you sent to your care team are kept."))) return;
      clearAssistantHistory(); assistantDraft = ""; rerenderAssistant();
    });
    return clear;
  }
  let assistantBusy = false;
  function assistantEntryCard() {
    const card = node("a", "patient-assistant-entry");
    card.href = patientPageHref("assistant"); card.dataset.patientPage = "assistant";
    const copy = node("span", "patient-assistant-entry-copy");
    copy.append(node("strong", "", "Ask about your care"), node("span", "", "Get your care record explained in plain words."));
    card.append(icon("message", 24), copy, icon("chevron", 20));
    return card;
  }
  // 推荐问题按患者自己的病历生成（服务器给英文原句，页面按界面语言显示）。
  let assistantSuggestions = null;
  let assistantSuggestionsPatient = null;
  let assistantDraft = "";
  let assistantInputFocused = false;
  let assistantFeedbackFocus = null;
  function loadAssistantSuggestions() {
    if (assistantSuggestionsPatient === assistantScope() || !state.patientId) return;
    assistantSuggestionsPatient = assistantScope();
    const playback = assistantPlayback();
    const query = playback ? `?${new URLSearchParams({step:String(playback.step), mode:playback.mode, ...(playback.playback_id ? {playback_id:playback.playback_id} : {})})}` : "";
    api(`/api/patients/${encodeURIComponent(state.patientId)}/assistant/suggestions${query}`)
      .then((result) => { assistantSuggestions = list(result?.suggestions); if (currentPatientPage() === "assistant") render(); })
      .catch(() => { assistantSuggestions = []; });
  }
  function renderAssistantPage() { return buildAssistantChat(); }
  // 助手对话界面：“联系”页的完整页面和底部滑出面板共用一份对话记录。
  // 面板带着“正在问哪一部分”（context），推荐问题按这部分给出，提问时一起发给助手。
  function buildAssistantChat({context = null, sheet = false} = {}) {
    const section = node("section", `patient-assistant ${sheet ? "patient-assistant-in-sheet" : "patient-assistant-page"}`);
    const store = assistantStore();
    const current = store.topics[store.topics.length - 1];
    // 换了在问的内容（从另一步、另一个词点进来）就是新话题：上一段对话收进“之前的对话”，不显示成当前对话。
    const currentId = current && !assistantTopicStale(current, store.messages) && current.key === assistantTopicKey(context) ? current.id : null;
    const messages = currentId ? store.messages.filter((message) => message.topic_id === currentId) : [];
    const input = node("textarea", "patient-assistant-input"); input.rows = 1; input.maxLength = 1500; input.dir = "auto";
    const chipsFor = (texts) => {
      const chips = node("div", "patient-assistant-suggestions");
      texts.forEach((text) => {
        const chip = node("button", "patient-assistant-suggestion", text); chip.type = "button";
        // 点推荐问题时发送界面上显示的那句（界面语言）；推荐按钮发送后会消失，先把焦点放到输入框。
        chip.addEventListener("click", () => { assistantInputFocused = true; input.focus(); sendAssistantMessage(chip.textContent, context); });
        chips.append(chip);
      });
      return chips;
    };
    if (store.messages.length && !assistantBusy) {
      const tools = node("div", "patient-assistant-tools"); tools.append(assistantClearButton()); section.append(tools);
    }
    const log = node("div", "patient-assistant-log"); log.setAttribute("aria-live", "polite");
    const earlier = store.topics.filter((topic) => topic.id !== currentId
      && store.messages.some((message) => message.topic_id === topic.id));
    if (earlier.length) {
      const box = node("div", "patient-assistant-earlier");
      earlier.forEach((topic) => {
        box.append(assistantTopicDivider(topic));
        if (assistantTopicOutdated(topic)) box.append(node("p", "patient-assistant-outdated", "This conversation took place before your care record was updated. Check the current page for the latest information."));
        store.messages.filter((message) => message.topic_id === topic.id).forEach((message) => box.append(assistantBubble(message)));
      });
      log.append(rememberedDetails(`assistant-earlier-${earlier.map((topic) => topic.id).join(",")}`,
        `Earlier conversation (${earlier.length} ${earlier.length === 1 ? "topic" : "topics"})`, box, "patient-assistant-earlier-toggle"));
    }
    if (!messages.length && !assistantBusy) log.append(assistantWelcome(context));
    else if (currentId && messages.length) log.append(assistantTopicDivider(current));
    messages.forEach((message) => log.append(assistantBubble(message)));
    if (assistantBusy) log.append(assistantLiveBubble());
    section.append(log);
    // 底部固定区：推荐问题（横向一排）+ 输入框和发送按钮，始终贴在底部。
    const dock = node("div", "patient-assistant-dock");
    if (!assistantBusy) {
      let next = [];
      if (context) {
        // 已经问过的不再推荐；词语的问题问过后，换成这一步的一般问题。
        const asked = new Set(messages.filter((item) => item.role === "user").map((item) => String(item.content).trim()));
        const fresh = (items) => items.filter((text) => !asked.has(t(text).trim()) && !asked.has(text));
        next = fresh(contextSuggestions(context));
        if (!next.length && context.type === "term") next = fresh(contextSuggestions({...context, type:"step"}));
      } else {
        // 回答后也继续给还没问过的推荐问题，患者不用自己想下一句。
        loadAssistantSuggestions();
        const ready = assistantSuggestionsPatient === assistantScope() && Array.isArray(assistantSuggestions) && assistantSuggestions.length;
        const asked = new Set(messages.filter((item) => item.role === "user").map((item) => String(item.content).trim()));
        next = (ready ? assistantSuggestions : ["What happens next in my care?"])
          .filter((text) => !asked.has(text) && !asked.has(t(text).trim())).slice(0, messages.length ? 2 : 3);
      }
      if (next.length) dock.append(chipsFor(next));
    }
    const form = node("form", "patient-assistant-form");
    // 页面会因为轮询到更新而重画：保留患者正在输入的内容和光标，不能清空。
    input.value = assistantDraft;
    input.dataset.patientFocusKey = sheet ? "assistant-question-sheet" : "assistant-question";
    const grow = () => { input.style.height = "auto"; input.style.height = `${Math.min(input.scrollHeight, 140)}px`; };
    const send = node("button", "patient-assistant-send"); send.type = "submit";
    send.append(icon("arrow", 20)); send.setAttribute("aria-label", t("Send"));
    send.dataset.patientFocusKey = sheet ? "assistant-send-sheet" : "assistant-send";
    const sync = () => { send.disabled = assistantBusy || !input.value.trim(); };
    input.addEventListener("input", () => { assistantDraft = input.value; grow(); sync(); });
    input.addEventListener("focus", () => { assistantInputFocused = true; });
    input.addEventListener("blur", () => { if (input.isConnected) assistantInputFocused = false; });
    requestAnimationFrame(() => {
      if (!input.isConnected) return;
      grow();
      if (assistantInputFocused) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
    });
    input.placeholder = t(assistantBusy ? "The assistant is answering…" : "Ask a question about your care");
    input.setAttribute("aria-label", t("Your question"));
    sync();
    form.append(input, send);
    form.addEventListener("submit", (event) => { event.preventDefault(); sendAssistantMessage(input.value, context); });
    input.addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); sendAssistantMessage(input.value, context); } });
    dock.append(form);
    section.append(dock);
    return section;
  }
  // 还没开始对话时的开场：简短问候和边界说明，推荐问题在底部。
  function assistantWelcome(context) {
    const box = node("div", "patient-assistant-welcome");
    const badge = node("span", "patient-assistant-avatar"); badge.append(icon("message", 26));
    box.append(badge,
      node("p", "patient-assistant-welcome-title", context ? "What would you like to know about this?" : "Hello! I can explain your care record in plain words."),
      node("p", "patient-assistant-welcome-note", "I cannot diagnose or give advice about medicines. In an emergency, call 112."));
    return box;
  }
  // 正在回答的气泡：先是“正在查看你的病历”的跳动圆点，文字开始生成后逐字出现，并标明“正在核对”。
  let assistantLive = null;
  // 模型服务有时要等很久：按已等的时间换说明，让患者知道没有卡住，也知道不想等时可以找谁。
  // 只在说明换档时重画（读屏软件不会每秒播报一次）。
  const ASSISTANT_WAIT_TEXT = [
    "Looking at your care record…",
    "Still working on it. Answers usually take 10 to 30 seconds.",
    "This is taking longer than usual. You can keep waiting, or contact your care team from the Contact page.",
  ];
  let assistantWaitTimer = null;
  function assistantWaitStage() {
    const waited = assistantLive?.started ? Date.now() - assistantLive.started : 0;
    return waited >= 40000 ? 2 : waited >= 15000 ? 1 : 0;
  }
  function startAssistantWaitTimer() {
    clearInterval(assistantWaitTimer);
    let stage = 0;
    assistantWaitTimer = setInterval(() => {
      if (!assistantBusy || assistantLive?.text) { clearInterval(assistantWaitTimer); return; }
      const next = assistantWaitStage();
      if (next !== stage) { stage = next; updateAssistantLiveBubbles(); }
    }, 1000);
  }
  function assistantLiveBubble() {
    const bubble = node("div", "patient-assistant-message patient-assistant-assistant patient-assistant-live");
    fillAssistantLiveBubble(bubble);
    return bubble;
  }
  function fillAssistantLiveBubble(bubble) {
    bubble.replaceChildren();
    if (!assistantLive?.text) {
      const dots = node("span", "patient-assistant-typing"); dots.append(node("i"), node("i"), node("i"));
      const waiting = node("div", "patient-assistant-typing-row"); waiting.append(dots, node("span", "", ASSISTANT_WAIT_TEXT[assistantWaitStage()]));
      bubble.append(waiting);
      return;
    }
    bubble.append(markOwnLanguage(renderAssistantMarkdown(assistantLive.text), assistantLive.lang));
    bubble.append(node("p", "patient-assistant-checking", "Checking against your record…"));
  }
  function scrollAssistantToBottom(force = false) {
    const body = assistantSheet?.classList.contains("open") ? assistantSheet.querySelector(".patient-assistant-sheet-body") : null;
    if (body) {
      if (force || body.scrollHeight - body.scrollTop - body.clientHeight < 160) body.scrollTop = body.scrollHeight;
      return;
    }
    if (currentPatientPage() === "assistant") {
      const doc = document.scrollingElement || document.documentElement;
      if (force || doc.scrollHeight - doc.scrollTop - window.innerHeight < 220) window.scrollTo({top:doc.scrollHeight});
    }
  }
  function updateAssistantLiveBubbles() {
    document.querySelectorAll(".patient-assistant-live").forEach(fillAssistantLiveBubble);
    scrollAssistantToBottom();
  }
  // 按这部分内容给推荐问题（英文原句，经界面词表显示成患者的语言）。
  function contextSuggestions(context) {
    if (context?.type === "term") return [`In my record, what does “${context.term}” mean?`];
    return ({
      result: ["What does this result mean for me?", "Do I need any more tests?"],
      medicine: ["Can I still take this medicine now?", "How much can I take, and how often?"],
      appointment: ["What should I bring or prepare?", "How do I get there?"],
      "cancelled-appointment": ["When will I get a new appointment?", "What should I do until then?"],
      page: ["What does this page mean for me?", "What do I need to do next?"],
    })[context?.kind] || ["What does this step mean?", "What do I need to do next?"];
  }
  // 只有真正的用药说明（写了药名、剂量、片数）才问“对用药说明有疑问？”；“按讨论的方式缓解症状”不算。
  const dosingWords = /\b(?:tablet|tablets|dose|doses|paracetamol|ibuprofen|insulin|antibiotic course)\b|\bmg\b(?!\s*\/)/i;
  function assistantContextForEvent(event) {
    if (!event) return null;
    // “不需要抗病毒药”这类否定句不是用药说明，不能因此出现“对用药说明有疑问？”。
    const notNeeded = /\b(?:not|no|never|without)\b[^.]*\b(?:needed|required|necessary|prescribed|started)\b|\bno need\b|\bdo(?:es)? not need\b/i;
    const texts = [event.title, event.summary?.text, ...list(event.actions).map((item) => item?.text),
      ...list(event.claims).map((item) => item?.text)].filter(Boolean).join(" ")
      .split(/(?<=[.!?])\s+/).filter((sentence) => event.kind === "medication" || !notNeeded.test(sentence)).join(" ");
    // 已取消或已完成的预约不再问“带什么、怎么去”。
    const kind = event.kind === "result" ? "result"
      : event.kind === "appointment" && event.status === "cancelled" ? "cancelled-appointment"
      : event.kind === "appointment" && !["completed", "ended"].includes(event.status) ? "appointment"
      : event.kind === "medication" || dosingWords.test(texts) ? "medicine" : "step";
    return {type:"step", step_id:event.event_id, title:event.title || "Care record", kind};
  }
  // 页头“问助手”按钮：当前看的是步骤页就带上这一步；报告和其他详情页带上页面标题。
  function assistantContextForPage() {
    const page = currentPatientPage();
    if (page === "step") return assistantContextForEvent(patientContentEvent(state.patientContentEventId));
    if (!["detail", "update-detail", "assessment"].includes(page)) return null;
    const heading = document.querySelector(".patient-step-heading h1, .patient-page h1")?.textContent?.trim()
      || elements["page-title"]?.textContent?.trim() || "";
    const route = state.patientDetailRoute;
    const kind = route && /report/.test(String(route.type || "")) ? "result" : "page";
    return heading ? {type:"page", title:heading, kind} : null;
  }
  // 底部滑出的半屏面板：不离开当前页面，原页面还在后面可以对照；可拉成全屏。
  let assistantSheet = null;
  let assistantSheetContext = null;
  let assistantSheetFull = false;
  let assistantSheetOpener = null;
  function openAssistantSheet(context, question = "") {
    if (!state.patientId) return;
    assistantSheetOpener = document.activeElement;
    assistantSheetContext = context || assistantContextForPage();
    if (!assistantSheet) {
      assistantSheet = document.createElement("div");
      assistantSheet.className = "patient-assistant-sheet";
      assistantSheet.addEventListener("click", (event) => { if (event.target === assistantSheet) closeAssistantSheet(); });
      document.addEventListener("keydown", (event) => { if (event.key === "Escape" && assistantSheet?.classList.contains("open")) closeAssistantSheet(); });
      document.body.append(assistantSheet);
    }
    assistantSheet.classList.add("open"); document.body.classList.add("patient-sheet-open");
    assistantInputFocused = !question;
    refreshAssistantSheet();
    if (question) sendAssistantMessage(question, assistantSheetContext);
  }
  function closeAssistantSheet() {
    if (!assistantSheet) return;
    assistantSheet.classList.remove("open"); document.body.classList.remove("patient-sheet-open");
    assistantSheetContext = null; assistantInputFocused = false; assistantSheetFull = false;
    assistantSheet.replaceChildren();
    // 关闭后焦点回到打开面板的那个按钮（不在了就回到页头按钮），读屏和键盘用户不会迷路。
    const back = assistantSheetOpener?.isConnected ? assistantSheetOpener : document.querySelector(".patient-ask-page-button");
    assistantSheetOpener = null; back?.focus();
  }
  function refreshAssistantSheet() {
    if (!assistantSheet?.classList.contains("open")) return;
    const previousBody = assistantSheet.querySelector(".patient-assistant-sheet-body");
    const keepBottom = !previousBody || previousBody.scrollHeight - previousBody.scrollTop - previousBody.clientHeight < 160;
    const panel = node("div", `patient-assistant-sheet-panel${assistantSheetFull ? " full" : ""}`);
    panel.setAttribute("role", "dialog"); panel.setAttribute("aria-modal", "true"); panel.setAttribute("aria-label", t("Ask about your care"));
    const handle = node("span", "patient-assistant-sheet-handle"); handle.setAttribute("aria-hidden", "true");
    const head = node("div", "patient-assistant-sheet-head");
    const titles = node("div", "patient-assistant-sheet-titles");
    titles.append(node("h2", "", "Ask about your care"));
    if (assistantSheetContext?.title) titles.append(node("p", "patient-assistant-sheet-context", `About: ${assistantSheetContext.title}`));
    head.append(titles);
    const grow = node("button", "icon-button patient-assistant-sheet-grow"); grow.type = "button";
    grow.append(icon(assistantSheetFull ? "collapse" : "expand", 18));
    grow.setAttribute("aria-label", t(assistantSheetFull ? "Smaller" : "Full screen"));
    grow.addEventListener("click", () => { assistantSheetFull = !assistantSheetFull; refreshAssistantSheet(); });
    const close = node("button", "icon-button patient-assistant-sheet-close"); close.type = "button";
    close.append(icon("close", 18)); close.setAttribute("aria-label", t("Close"));
    close.addEventListener("click", closeAssistantSheet);
    head.append(grow, close);
    const body = node("div", "patient-assistant-sheet-body");
    body.append(buildAssistantChat({context:assistantSheetContext, sheet:true}));
    panel.append(handle, head, body);
    assistantSheet.replaceChildren(panel);
    requestAnimationFrame(() => { if (keepBottom) body.scrollTop = body.scrollHeight; });
  }
  function rerenderAssistant() { render(); refreshAssistantSheet(); }
  // 就这一页提问的入口放在页面内容末尾（设计稿页头没有按钮）：只在步骤、详情这类有明确主题的页面出现。
  function askAboutPageCard(page) {
    if (!state.patientId || !["step", "detail", "update-detail", "assessment"].includes(page)) return null;
    const card = node("section", "patient-ask-page");
    const button = node("button", "patient-ask-page-button"); button.type = "button";
    const copy = node("span", "patient-ask-page-copy");
    copy.append(node("strong", "", "Questions about this page?"), node("span", "", "Ask the assistant to explain it in plain words."));
    button.append(icon("message", 24), copy, icon("chevron", 20));
    button.addEventListener("click", () => openAssistantSheet(assistantContextForPage()));
    card.append(button);
    return card;
  }
  // 助手回答里允许的少量格式：段落、**加粗**、*强调*、分点、编号步骤和小标题。
  // 只生成这些元素并用 textContent 填字，不解析任何 HTML。
  function appendInlineMarkdown(parent, text) {
    const pattern = /\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*/g;
    let last = 0; let match;
    while ((match = pattern.exec(text))) {
      if (match.index > last) parent.append(text.slice(last, match.index));
      const element = document.createElement(match[1] !== undefined ? "strong" : "em");
      element.textContent = match[1] !== undefined ? match[1] : match[2];
      parent.append(element);
      last = pattern.lastIndex;
    }
    if (last < text.length) parent.append(text.slice(last));
  }
  function renderAssistantMarkdown(text) {
    const root = document.createElement("div"); root.className = "patient-assistant-answer";
    let listNode = null; let listType = "";
    const paragraph = [];
    const flush = () => {
      if (!paragraph.length) return;
      const p = document.createElement("p"); appendInlineMarkdown(p, paragraph.join(" ")); root.append(p); paragraph.length = 0;
    };
    String(text || "").split(/\r?\n/).forEach((raw) => {
      const line = raw.trim();
      const bullet = line.match(/^[-*•]\s+(.*)$/);
      const numbered = line.match(/^(\d+)[.)]\s+(.*)$/);
      const heading = line.match(/^#{1,6}\s+(.*)$/);
      if (bullet || numbered) {
        flush();
        const type = bullet ? "ul" : "ol";
        if (!listNode || listType !== type) {
          listNode = document.createElement(type); listType = type;
          if (numbered && numbered[1] !== "1") listNode.start = Number(numbered[1]);
          root.append(listNode);
        }
        const item = document.createElement("li"); appendInlineMarkdown(item, bullet ? bullet[1] : numbered[2]); listNode.append(item);
        return;
      }
      if (!line) { flush(); listNode = null; return; }
      listNode = null;
      if (heading) { flush(); const h = document.createElement("h3"); appendInlineMarkdown(h, heading[1]); root.append(h); return; }
      paragraph.push(line);
    });
    flush();
    return root;
  }
  const rtlLanguages = new Set(["ar", "fa", "he", "ur"]);
  function markOwnLanguage(element, lang) {
    // 助手回答和患者原话已经是各自的语言：不经过界面翻译，书写方向按该语言。
    element.dataset.noTranslate = "";
    if (lang) element.lang = lang;
    element.dir = lang ? (rtlLanguages.has(lang) ? "rtl" : "ltr") : "auto";
    return element;
  }
  function assistantBubble(message) {
    const bubble = node("div", `patient-assistant-message patient-assistant-${message.role}${message.kind ? ` patient-assistant-kind-${message.kind}` : ""}`);
    if (message.role === "assistant" && message.kind === "general") bubble.append(node("span", "patient-assistant-tag", "General information"));
    if (message.role === "assistant" && message.kind === "mixed") bubble.append(node("span", "patient-assistant-tag", "From your record and general information"));
    if (message.role === "assistant" && message.kind !== "error") {
      bubble.append(markOwnLanguage(renderAssistantMarkdown(message.content), message.lang));
    } else {
      if (message.role === "user" && message.about?.title) bubble.append(node("span", "patient-assistant-tag patient-assistant-about", `About: ${message.about.title}`));
      const text = document.createElement("p"); text.textContent = message.content;
      bubble.append(message.role === "user" ? markOwnLanguage(text, "") : text);
    }
    if (list(message.key_facts).length) {
      const facts = markOwnLanguage(document.createElement("dl"), message.lang); facts.className = "patient-assistant-facts";
      message.key_facts.forEach((fact) => {
        const row = document.createElement("div");
        const label = document.createElement("dt"); label.textContent = fact.label;
        const value = document.createElement("dd"); value.textContent = fact.value;
        row.append(label, value); facts.append(row);
      });
      bubble.append(facts);
    }
    if (message.kind === "urgent") {
      const actions = node("div", "patient-assistant-urgent-actions");
      [["112", "Call 112"], ["116117", "Call 116117"]].forEach(([number, label]) => {
        const link = node("a", "patient-primary", label); link.href = `tel:${number}`; actions.append(link);
      });
      bubble.append(actions);
    }
    if (list(message.sources).length) {
      const sources = node("div", "patient-assistant-sources");
      sources.append(node("span", "", "From your record:"));
      message.sources.forEach((source) => {
        const event = list(state.view?.patient_content?.events).find((item) => item.event_id === source.step_id);
        if (event) sources.append(patientEventPageLink(event.title || source.title || "Care step", event, "assistant", "patient-assistant-source"));
      });
      bubble.append(sources);
    }
    if (message.role === "assistant" && message.care_team_message && !message.forwarded) bubble.append(assistantFeedbackCard(message));
    // 助手暂时连不上：最后一条失败的回答下面给“再试一次”，重发刚才的问题，不用重新输入。
    if (message.kind === "error" && message.retry_text && !assistantBusy) {
      const stored = assistantMessages();
      if (stored[stored.length - 1]?.id === message.id) {
        const retry = node("button", "patient-link patient-assistant-retry", "Try again"); retry.type = "button";
        retry.addEventListener("click", () => {
          saveAssistantMessages(stored.slice(0, -2));
          sendAssistantMessage(message.retry_text, message.retry_about || null);
        });
        bubble.append(retry);
      }
    }
    if (message.forwarded) {
      const sent = node("div", "patient-assistant-forwarded");
      sent.append(node("p", "", "Sent to your care team. They will call you back."));
      if (message.forwarded_finnish) {
        const finnish = markOwnLanguage(document.createElement("p"), "fi"); finnish.className = "patient-assistant-forwarded-text";
        finnish.textContent = message.forwarded_finnish;
        sent.append(rememberedDetails(`assistant-sent-${message.id}`, "What your care team received (in Finnish)", finnish));
      }
      bubble.append(sent);
    }
    return bubble;
  }
  // 助手起草、患者确认后才发送：先显示可修改的消息，点“发送给医护团队”才发出。
  // 医护收到芬兰语版本，附患者原话（服务器负责翻译和核对数字）。
  function updateStoredAssistantMessage(id, changes) {
    saveAssistantMessages(assistantMessages().map((item) => item.id === id ? {...item, ...changes} : item));
  }
  function assistantFeedbackCard(message) {
    const box = node("div", "patient-assistant-forward");
    box.append(node("p", "patient-assistant-forward-title", "Send this to your care team?"),
      node("p", "patient-detail-note", "You can change the message before sending. Your care team receives it in Finnish, together with your own words."));
    const input = markOwnLanguage(document.createElement("textarea"), message.lang);
    input.className = "patient-assistant-forward-text"; input.rows = 4; input.maxLength = 1000;
    input.dataset.patientFocusKey = `assistant-feedback-${message.id}`;
    input.value = message.care_team_draft ?? message.care_team_message;
    input.setAttribute("aria-label", t("Message to your care team"));
    input.addEventListener("input", () => { message.care_team_draft = input.value; updateStoredAssistantMessage(message.id, {care_team_draft:input.value}); });
    // 页面重画时保留正在修改的消息的光标位置。
    input.addEventListener("focus", () => { assistantFeedbackFocus = message.id; });
    input.addEventListener("blur", () => { if (input.isConnected) assistantFeedbackFocus = null; });
    if (assistantFeedbackFocus === message.id) requestAnimationFrame(() => {
      if (!input.isConnected) return;
      input.focus(); input.setSelectionRange(input.value.length, input.value.length);
    });
    const route = list(contactData?.routes)[0];
    const sendButton = node("button", "patient-primary", "Send to my care team"); sendButton.type = "button";
    sendButton.disabled = !route || state.playbackReadOnly;
    // 回看是演示：可以看到助手起草的消息，但不会发给医护，也不会产生回电请求。
    if (state.playbackReadOnly) {
      box.append(input, sendButton, node("p", "patient-detail-note", "Journey review is a demonstration. This message is not sent to your care team."));
      return box;
    }
    const status = node("p", "patient-detail-note"); status.setAttribute("role", "status");
    sendButton.addEventListener("click", async () => {
      const text = input.value.trim();
      if (!text) { input.focus(); return; }
      sendButton.disabled = true; input.readOnly = true; status.textContent = t("Sending…");
      try {
        const result = await api(`/api/patients/${encodeURIComponent(state.patientId)}/assistant/feedback`, {method:"POST",
          body:JSON.stringify({message:text})});
        updateStoredAssistantMessage(message.id, {forwarded:true, forwarded_text:text, forwarded_finnish:result?.finnish || ""});
        // 发送后这张卡片会换成“已发送”：焦点回到提问输入框。
        assistantFeedbackFocus = null; assistantInputFocused = true; document.querySelector(".patient-assistant-input")?.focus();
        loadContacts(true); rerenderAssistant();
      } catch {
        sendButton.disabled = false; input.readOnly = false;
        status.textContent = t("The message could not be sent. Please try again or use Request a nurse callback.");
      }
    });
    box.append(input, sendButton, status);
    if (!route) box.append(node("p", "patient-detail-note", "Loading contact options…"));
    return box;
  }
  async function sendAssistantMessage(raw, context = null) {
    const text = String(raw || "").trim();
    const preview = typeof previewRequested !== "undefined" && previewRequested;
    if (!text || assistantBusy || preview) return;
    assistantDraft = "";
    // 从某张卡片、某个词点进来的提问，带上“问的是哪一部分”，助手先围绕这部分回答。
    const about = context ? {title:context.title || "", step_id:context.step_id || "", kind:context.kind || "", term:context.term || ""} : null;
    const topic = ensureAssistantTopic(context);
    const messages = [...assistantMessages(), {id:`u-${Date.now()}`, role:"user", content:text, about, topic_id:topic.id, at:Date.now()}];
    saveAssistantMessages(messages); assistantBusy = true; assistantLive = {text:"", lang:"", started:Date.now()};
    startAssistantWaitTimer();
    rerenderAssistant(); scrollAssistantToBottom(true);
    const topicMessages = messages.filter((message) => message.topic_id === topic.id && message.kind !== "error");
    let reply = null;
    try {
      const lang = globalThis.PathwayI18n?.lang || "en";
      // 边生成边显示：服务器每行送一个事件；draft 是还没核对的文字，final 是核对后的结果。
      const response = await fetch(`/api/patients/${encodeURIComponent(state.patientId)}/assistant/stream`, {method:"POST",
        headers:{"Content-Type":"application/json", Accept:"application/x-ndjson"},
        body:JSON.stringify({lang, messages:topicMessages.slice(-10).map(({role, content}) => ({role, content})), context:about,
          ...(assistantPlayback() ? {playback:assistantPlayback()} : {})})});
      if (!response.ok || !response.body) throw new Error("assistant_unavailable");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const {value, done} = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, {stream:true});
        let newline;
        while ((newline = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, newline).trim();
          buffer = buffer.slice(newline + 1);
          if (!line) continue;
          const event = JSON.parse(line);
          if (event.type === "draft") { assistantLive = {...assistantLive, text:event.text, lang:event.reply_language || ""}; updateAssistantLiveBubbles(); }
          else if (event.type === "final") reply = event;
          else if (event.type === "error") throw new Error(event.error || "assistant_unavailable");
        }
      }
      if (!reply) throw new Error("assistant_unavailable");
      messages.push({id:`a-${Date.now()}`, topic_id:topic.id, at:Date.now(), role:"assistant", content:reply.reply, kind:reply.kind,
        lang:reply.reply_language || "", key_facts:list(reply.key_facts), sources:list(reply.sources),
        care_team_message:reply.care_team_message || ""});
    } catch {
      messages.push({id:`a-${Date.now()}`, topic_id:topic.id, at:Date.now(), role:"assistant", kind:"error", retry_text:text, retry_about:context,
        content:t("The assistant is not available right now. You can still request a nurse callback.")});
    }
    assistantBusy = false; assistantLive = null; clearInterval(assistantWaitTimer); saveAssistantMessages(messages); rerenderAssistant(); scrollAssistantToBottom(true);
    requestAnimationFrame(() => (assistantSheet?.classList.contains("open") ? assistantSheet : document)
      .querySelector(".patient-assistant-form textarea")?.focus());
  }
  function contactSection(urgentSlot = null) {
    const section = node("section", "patient-contact"); section.id = "patient-contact";
    section.append(icon("phone", 26), node("h2", "", "Questions about your care?"));
    if (state.playbackReadOnly) section.append(node("p", "patient-detail-note", "This is a read-only playback of published information. Contact requests are disabled here."));
    const slot = node("div", "patient-contact-slot"); slot.id = "patient-contact-slot"; section.append(slot);
    slot.urgentSlot = urgentSlot;
    fillContacts(slot); return section;
  }
  function fillContacts(slot) {
    slot.replaceChildren();
    if (contactFailurePatient === state.patientId) {
      const retry = node("div", "patient-contact-retry");
      retry.append(node("p", "", contactData
        ? "Contact details could not be updated. The last shared details are still shown below."
        : "Contact details could not be loaded. Your shared care information is still available."),
        button("Try loading contact details again", () => loadContacts(true)));
      slot.append(retry);
    }
    if (!contactData) {
      if (contactFailurePatient !== state.patientId) slot.append(node("p", "patient-body", "Loading the contact details shared by your care team…"));
      return;
    }
    const services = list(contactData.routes);
    if (services.length) {
      slot.append(node("p", "patient-body", "For a non-urgent question, ask your care team to call you back."));
      const routes = node("div", "patient-contact-routes");
      services.forEach((s) => {
        const route = node("section", "patient-contact-route");
        route.append(node("h3", "", s.service_name || "Your care team"));
        if (s.hours) route.append(node("p", "patient-contact-hours", s.hours));
        route.append(contactButton(s.label || "Request a nurse callback", null, s, null, null, "patient-contact-button"));
        routes.append(route);
      }); slot.append(routes);
    } else slot.append(node("p", "patient-body", "No direct contact option has been shared in this care record yet."));
    // 我的回电请求：写明什么时候发的、关于哪一项、自己写了什么、现在的状态。
    // 等待处理的可以撤回（医护端会看到“患者已撤回”）；已处理和已撤回的收进“之前的请求”。
    const requests = list(contactData.requests);
    const requestCard = (request) => {
      const line = node("div", `patient-request-status patient-request-${request.status}`);
      const text = node("div", "patient-request-text");
      text.append(node("p", "patient-contact-hours", `Sent ${formatSystemTime(request.created_at, {style:"readable", prefix:""})}`));
      if (request.report_context) {
        text.append(node("strong", "", request.report_context.patient_title || "Test result"));
        if (request.report_context.report_time) text.append(node("p", "patient-contact-hours", formatDate(request.report_context.report_time)));
      }
      if (request.medication_context) appendMedicineQuestionContext(text, request.medication_context);
      if (!request.report_context && !request.medication_context && request.activity_id) {
        const activity = findActivity(request.activity_id);
        if (activity) text.append(node("strong", "", display(activity).patient_title || activity.title || "Care pathway step"));
      }
      if (request.patient_text) {
        const own = node("blockquote", "patient-request-message");
        own.dataset.noTranslate = ""; own.dir = "auto"; own.textContent = request.patient_text;
        text.append(node("p", "patient-request-label", "What you wrote:"), own);
      }
      text.append(node("p", "patient-request-state", request.status === "handled" ? "Your care team marked your callback request as handled."
        : request.status === "withdrawn" ? "You withdrew this request."
        : "Your callback request has been received. It is waiting for your care team."));
      if (request.medication_context && request.status === "handled") text.append(node("p", "patient-contact-hours", "This request status does not confirm that the medicine instructions have been clarified."));
      if (request.status === "requested" && !state.playbackReadOnly) {
        const withdraw = node("button", "patient-link patient-request-withdraw", "Withdraw this request"); withdraw.type = "button";
        withdraw.addEventListener("click", async () => {
          if (!window.confirm(t("Withdraw this callback request? Your care team will see that you withdrew it and will not call you about it."))) return;
          withdraw.disabled = true;
          try {
            await api(`/api/patients/${encodeURIComponent(state.patientId)}/contacts/${encodeURIComponent(request.request_id)}/withdraw`, {method:"POST", body:"{}"});
            await loadContacts(true); render();
          } catch {
            withdraw.disabled = false;
            window.alert(t("The request could not be withdrawn. Please try again."));
          }
        });
        text.append(withdraw);
      }
      line.append(icon(request.status === "requested" ? "clock" : "check", 20), text);
      return line;
    };
    const waiting = requests.filter((request) => request.status === "requested");
    // 撤回的请求只在患者端留 24 小时，让患者确认撤回成功；之后不再显示（医护端和数据库仍保留记录）。
    const withdrawnLongAgo = (request) => request.status === "withdrawn" && request.handled_at
      && Date.now() - new Date(request.handled_at).getTime() > 24 * 60 * 60 * 1000;
    const earlier = requests.filter((request) => request.status !== "requested" && !withdrawnLongAgo(request));
    if (waiting.length) {
      const box = node("section", "patient-requests");
      box.append(node("h3", "", "Your callback requests"));
      waiting.forEach((request) => box.append(requestCard(request)));
      slot.append(box);
    }
    if (earlier.length) {
      const old = node("div", "patient-requests-earlier");
      earlier.forEach((request) => old.append(requestCard(request)));
      slot.append(rememberedDetails("earlier-callback-requests", `Earlier requests (${earlier.length})`, old, "patient-more patient-requests-more"));
    }
    const urgent = list(contactData.urgent_contacts);
    // 联系页上紧急求助是独立一节（设计稿顺序：消息、紧急求助、卫生站）；其它页面仍放在联系区块里。
    const urgentSlot = slot.urgentSlot || null;
    if (urgentSlot) urgentSlot.replaceChildren();
    if (urgent.length) {
      // 设计稿：每张卡左边是名称和用途说明，右边是可直接拨打的号码按钮（带电话图标）。
      // 芬兰全国号码 116117、112 用设计稿的固定名称和说明；其它号码沿用记录里的名称。
      const fixed = {"116117":["Medical Helpline", "When you need urgent care after hours"], "112":["Emergency", "When you need emergency help"]};
      const box = node("div", "patient-urgent"); box.append(node(urgentSlot ? "h2" : "strong", "", "Need urgent help?"));
      urgent.forEach((c) => {
        const digits = String(c.number || "").replace(/[^+\d]/g, "");
        const [label, description] = fixed[digits] || [c.label || c.text || "Urgent help", c.description && c.description !== c.label ? c.description : ""];
        const line = node("div", "patient-urgent-row");
        const copy = node("div", "patient-urgent-copy");
        copy.append(node("p", "patient-urgent-label", label));
        if (description) copy.append(node("p", "patient-urgent-description", description));
        line.append(copy);
        if (c.number) line.append(phoneButton(c.number, "patient-urgent-call"));
        box.append(line);
      });
      (urgentSlot || slot).append(box);
    }
  }
  // 可直接拨打（或发短信）的号码按钮：电话图标 + 号码（设计稿青绿按钮）。
  function phoneButton(number, className = "patient-phone-button", channel = "tel") {
    const a = node("a", className);
    a.href = `${channel === "sms" ? "sms" : "tel"}:${String(number).replace(/[^+\d]/g, "")}`;
    a.setAttribute("aria-label", `${channel === "sms" ? "Send a text message to" : "Call"} ${number}`);
    a.append(icon("phone", 18), node("span", "", number));
    return a;
  }
  function urgentSection() {
    const section = node("section", "patient-urgent-section"); section.id = "patient-urgent-slot";
    return section;
  }
  // 设计稿 “Contact information for health centers”：先选城市，再列该城市卫生站的开放时间和电话。
  // 目录是公共联系信息（data/synthetic/health-centre-contacts.json），不是病历内容。
  let healthCentres = null;
  let healthCentresRequest = null;
  let selectedHealthCity = "";
  function loadHealthCentres() {
    if (healthCentres) return Promise.resolve(healthCentres);
    if (!healthCentresRequest) {
      healthCentresRequest = Promise.resolve().then(() => fetch("/api/health-centre-contacts"))
        .then((response) => response?.ok ? response.json() : {cities:[]})
        .then((data) => { healthCentres = list(data?.cities); return healthCentres; })
        .catch(() => { healthCentresRequest = null; return []; });
    }
    return healthCentresRequest;
  }
  function healthCentreSection() {
    const section = node("section", "patient-health-centres"); section.id = "patient-health-centres";
    loadHealthCentres().then((cities) => {
      if (!section.isConnected && !section.parentNode) return;
      if (!cities.length) { section.remove(); return; }
      if (!cities.some((city) => city.cityId === selectedHealthCity)) selectedHealthCity = cities[0].cityId;
      section.append(node("h2", "", "Contact information for health centers"));
      const label = node("label", "patient-health-city-label", "Choose a city");
      label.htmlFor = "patient-health-city";
      const picker = node("div", "patient-health-city");
      const select = node("select"); select.id = "patient-health-city";
      cities.forEach((city) => { const option = node("option", "", city.name); option.value = city.cityId; select.append(option); });
      select.value = selectedHealthCity;
      picker.append(icon("pin", 20), select, icon("chevron", 18));
      const listNode = node("ul", "patient-health-list");
      const fill = () => {
        const city = cities.find((item) => item.cityId === select.value) || cities[0];
        listNode.replaceChildren(...list(city.services).map((service) => {
          const li = node("li", "patient-health-card");
          // 卫生站的正式名称（数据里标了 nameIsProperName）各语言照原样显示：以前一部分被机器翻译、一部分没有，标点也不统一。
          // “取消预约”这类服务说明不是名称，照常翻译。
          let name;
          if (service.nameIsProperName) { name = document.createElement("h3"); name.textContent = service.name; name.dataset.noTranslate = ""; name.translate = false; }
          else name = node("h3", "", service.name);
          li.append(name);
          if (list(service.openingHours).length) {
            const hours = node("p", "patient-health-hours");
            hours.append(node("span", "", "Opening hours"));
            list(service.openingHours).forEach((line) => hours.append(node("span", "", line)));
            li.append(hours);
          }
          if (service.note) li.append(node("p", "patient-health-hours", service.note));
          list(service.phones).forEach((phone) => {
            if (phone.label) li.append(node("p", "patient-health-phone-label", phone.label));
            li.append(phoneButton(phone.number, "patient-phone-button", phone.channel));
          });
          return li;
        }));
      };
      select.addEventListener("change", () => { selectedHealthCity = select.value; fill(); });
      fill();
      section.append(label, picker, listNode);
    });
    return section;
  }
  async function loadContacts(force = false) {
    if (!state.patientId || contactLoading || (!force && contactPatient === state.patientId && contactVersion === state.view?.version && contactData)) return;
    contactLoading = true;
    const currentId = state.patientId;
    const currentVersion = state.view?.version;
    try {
      const fresh = await api(`/api/patients/${encodeURIComponent(currentId)}/contacts`);
      if (currentId !== state.patientId || currentVersion !== state.view?.version) return;
      const changed = JSON.stringify(fresh) !== JSON.stringify(contactData) || contactPatient !== currentId || contactFailurePatient === currentId;
      contactFailurePatient = null;
      contactData = fresh; contactPatient = currentId; contactVersion = currentVersion;
      const slot = document.getElementById("patient-contact-slot"); if (slot && changed) fillContacts(slot);
      attachInlineCallbackActions();
      // Contact options can arrive after the medical details are opened. Fill
      // their controls without claiming that the care record has changed.
      if (changed) refreshDetails({notify:false});
    } catch {
      if (currentId !== state.patientId || currentVersion !== state.view?.version) return;
      contactFailurePatient = currentId;
      const contactSlot = document.getElementById("patient-contact-slot");
      if (contactSlot) fillContacts(contactSlot);
      document.querySelectorAll("[data-report-contact], [data-medication-contact]").forEach((slot) => {
        slot.replaceChildren(node("p", "patient-body", "Contact options could not be loaded."),
          button("Try loading contact options again", () => loadContacts(true)));
      });
    }
    finally { contactLoading = false; }
  }
  function contactServiceFor(activity) {
    // 回电服务适用于提到它的记录所在的病程线（后端按原文给出 track_ids）；同一病程线有几项时取范围最窄的一项。
    const routes = list(contactData?.routes);
    if (!activity) return routes[0];
    const matching = routes.filter((route) => list(route.track_ids).includes(activity.track_id))
      .sort((a, b) => list(a.track_ids).length - list(b.track_ids).length);
    return matching[0];
  }
  function medicationGapFor(identifier) {
    const summary = state.view?.patient_summary || {};
    return [...list(summary.current_information_gaps), ...list(summary.unresolved_information_gaps)]
      .find((gap) => gap.question_context?.gap_id === identifier);
  }
  function medicineMissingText(context) {
    return list(context.missing_fields).map((field) => ({medicine_name:"medicine name", dose:"dose"}[field])).filter(Boolean).join(" and ");
  }
  function appendMedicineQuestionContext(container, context) {
    container.append(node("strong", "", context.instruction_title || context.patient_title || "Medicine instructions"));
    if (context.record_title) container.append(node("p", "patient-contact-hours", context.record_title));
    if (context.recorded_at) container.append(node("p", "patient-contact-hours", `Recorded: ${formatDate(context.recorded_at)}`));
    container.append(node("p", "patient-body", `Not recorded: ${medicineMissingText(context)}.`));
    if (context.scope === "unknown") container.append(node("p", "patient-body", "It is unclear whether these instructions apply now."));
  }
  function attachInlineCallbackActions() {
    document.querySelectorAll("[data-report-contact]").forEach((slot) => {
      const result = reportForActivity(null, slot.dataset.reportContact);
      if (result) fillReportQuestion(slot, result);
    });
    document.querySelectorAll("[data-inline-contact='true']").forEach((slot) => {
      const message = slot.dataset.message || "";
      if (message && !slot.querySelector(".patient-follow-up-action")) slot.append(node("p", "patient-follow-up-action", message));
      if (slot.querySelector(".patient-contact-button")) return;
      const activity = findActivity(slot.dataset.activityId);
      const service = contactServiceFor(activity);
      if (!service) return;
      slot.append(contactButton(service.label || "Request a callback", activity, service, null, null, "patient-contact-button"));
    });
    document.querySelectorAll("[data-medication-contact]").forEach((slot) => {
      slot.replaceChildren();
      const gap = medicationGapFor(slot.dataset.medicationContact);
      if (!gap) return;
      if (state.playbackReadOnly) {
        slot.append(node("p", "patient-body", "Contact requests are disabled in journey review."), pageLink("View contact information", "contact")); return;
      }
      if (!contactData || contactPatient !== state.patientId) {
        slot.append(node("p", "patient-body", "Loading contact options…")); return;
      }
      const activity = findActivity(gap.activity_id);
      const service = activity && contactServiceFor(activity);
      if (!service) {
        slot.append(node("p", "patient-body", "No online contact option has been shared for this medicine note. Open Contact for any other ways to get help."), pageLink("View contact information", "contact"));
        return;
      }
      slot.append(node("p", "patient-contact-hours", [service.service_name || service.label, service.hours].filter(Boolean).join(" · ")),
        contactButton("Ask about this medicine note", activity, service, null, gap, "patient-contact-button"));
    });
  }
  function contactAddress(activity, service, report = null, medicationGap = null) {
    return JSON.stringify([state.patientId, service?.route_id, activity?.id || null,
      report?.report_id || null, report?.report_revision || report?.revision || null,
      medicationGap?.question_context?.gap_id || null, medicationGap?.question_context?.gap_revision || null]);
  }
  function showContact(activity, service = null, report = null, medicationGap = null, trigger = null) {
    service ||= contactServiceFor(activity);
    if (!service) return;
    const address = contactAddress(activity, service, report, medicationGap);
    let session = [...contactSessions.values()].find((entry) => entry.active && entry.address === address
      && entry.pageVisit === patientPageVisit);
    if (!session) {
      // This is the fixed question context, not a second clinical projection.
      // A later publication must not silently retarget an unsent question.
      session = {id:`contact-${++contactSequence}`, active:true, patientId:state.patientId, address,
        pageVisit:patientPageVisit, overDetailPage:currentPatientPage() === "detail",
        activityId:activity?.id || null, activityTitle:activity ? display(activity).patient_title || activity.title : null,
        service:JSON.parse(JSON.stringify(service)),
        report:report ? Object.fromEntries(["report_id","report_revision","revision","patient_title","title","report_time","clinical_time","report_time_label"]
          .filter((key) => report[key] !== undefined).map((key) => [key, report[key]])) : null,
        medicationGap:medicationGap ? {question_context:JSON.parse(JSON.stringify(medicationGap.question_context || {})),
          question_message:medicationGap.question_message} : null,
        message:medicationGap ? medicationGap.question_message || "Please explain this medicine note to me."
          : report ? "Please explain this result to me." : "",
        phase:"draft", feedback:"", blocked:false, selection:null};
      contactSessions.set(session.id, session);
    }
    if (trigger) trigger.dataset.patientContactAddress = address;
    openDetail({type:"contact", sessionId:session.id}, trigger);
  }
  function renderContactSession(session) {
    const {service, report, medicationGap, patientId} = session;
    const medicineContext = medicationGap?.question_context;
    const ownsSession = () => session.active && contactSessions.get(session.id) === session && patientId === state.patientId;
    const ownsForm = () => ownsSession() && detailRoute?.type === "contact" && detailRoute.sessionId === session.id && elements["detail-dialog"].open;
    showDrawer(medicationGap ? "Check your medicine instructions" : report ? "Ask about your result" : "Ask your care team to call", "Non-urgent contact");
    const body = elements["drawer-body"];
    if (session.phase === "received") {
      // 顺序：已收到 → 询问的是哪条说明（带框单独一块）→ 尚未澄清的提醒 → 返回按钮单独一行放最后。
      body.append(icon("check", 36), node("h3", "", "Your request has been received"), node("p", "patient-body", "Your care team can now see your request. You can check its status under Contact on your care page."));
      if (medicineContext) {
        const about = node("section", "patient-contact-received-about");
        about.append(node("p", "patient-info-label", "Your question is about"));
        appendMedicineQuestionContext(about, medicineContext);
        body.append(about, node("p", "patient-body", "This confirms your question was received. It does not mean the medicine instructions have been clarified yet."));
      }
      const actions = node("div", "patient-contact-received-actions");
      actions.append(button("Back to your care", () => elements["detail-dialog"].close(), "patient-primary"));
      body.append(actions);
      return;
    }
    body.append(node("h3", "patient-contact-service", service.service_name || service.label || "Your care team"));
    if (service.hours) body.append(node("p", "patient-body", service.hours));
    if (medicineContext) appendMedicineQuestionContext(body, medicineContext);
    else if (report) {
      body.append(node("p", "patient-body", `About: ${report.patient_title || report.title || "Test result"}`));
      if (report.report_time || report.clinical_time) body.append(node("p", "patient-body", `${report.report_time_label || "Recorded"}: ${formatDate(report.report_time || report.clinical_time)}`));
    } else if (session.activityTitle) body.append(node("p", "patient-body", `About: ${session.activityTitle}`));
    const urgent = list(contactData?.urgent_contacts);
    const form = node("form", "patient-contact-form");
    const label = node("label", "", "What would you like help with?"); label.htmlFor = "callback-reason";
    const input = node("textarea"); input.id = "callback-reason"; input.name = "reason"; input.rows = report || medicationGap ? 3 : 4; input.maxLength = 1000; input.required = true;
    input.value = session.message;
    if (session.selection) input.setSelectionRange(...session.selection);
    input.addEventListener("input", () => {session.message = input.value;});
    // 记住患者最后是否在输入框里，关闭后再打开时把光标放回去接着写。
    input.addEventListener("focus", () => {session.lastFocus = "input";});
    form.addEventListener("focusin", (event) => {if (event.target !== input) session.lastFocus = "other";});
    const helper = node("p", "patient-form-hint", report || medicationGap
      ? "You can change the question below."
      : "For example, an appointment or care instructions.");
    input.setAttribute("aria-describedby", "callback-hint"); helper.id = "callback-hint";
    const submit = node("button", "patient-primary", "Send callback request"); submit.type = "submit";
    const feedback = node("p", "patient-form-feedback"); feedback.setAttribute("role", "status");
    submit.disabled = session.phase === "pending" || session.blocked;
    feedback.textContent = session.feedback;
    form.append(label, helper, input, submit, feedback); body.append(form);
    if (report || medicationGap) {
      if (!medicationGap && currentPatientPage() === "detail") {
        // 表单叠在整页报告上：关闭表单就回到下面的报告（草稿保留），不在弹窗里再开一份报告。
        body.append(button("Back to test report", () => elements["detail-dialog"].close(), "patient-link"));
      } else if (medicationGap || detailFrames.length < 2) body.append(button(medicationGap ? "Back to current instructions" : "Back to test report", async () => {
        if (!medicationGap) { openDetail(reportRoute(report)); return; }
        await refreshPatient({quiet:true, automatic:true});
        if (!ownsForm()) return;
        elements["detail-dialog"].close();
        const target = [...document.querySelectorAll("[data-medication-gap-id]")]
          .find((entry) => entry.dataset.medicationGapId === medicineContext.gap_id) || document.getElementById("patient-overview");
        target?.scrollIntoView({block:"start"});
      }, "patient-link"));
    }
    if (urgent.length) {
      const warning = node("div", "patient-urgent");
      warning.append(node("strong", "", "Need urgent help?"));
      urgent.forEach((c) => {
        if (!c.number) return;
        const p = node("p", "", `${c.label}: `); const a = node("a", "", c.number);
        a.href = `tel:${String(c.number).replace(/[^+\d]/g, "")}`; p.append(a); warning.append(p);
      }); body.append(warning);
    }
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!ownsForm() || session.phase === "pending" || session.phase === "received" || session.blocked || !input.value.trim()) return;
      session.message = input.value;
      session.phase = "pending"; session.feedback = "Sending your request…";
      submit.disabled = true; feedback.textContent = session.feedback;
      try {
        await api(`/api/patients/${encodeURIComponent(patientId)}/contacts`, {method:"POST", body:JSON.stringify({route_id:service.route_id, message:session.message.trim(), activity_id:session.activityId,
          ...(report ? {report_id:report.report_id, report_revision:report.report_revision || report.revision} : {}),
          ...(medicineContext ? {medication_gap_id:medicineContext.gap_id, medication_gap_revision:medicineContext.gap_revision} : {})})});
        if (!ownsSession()) return;
        session.phase = "received"; session.feedback = "";
        if (patientId === state.patientId) await loadContacts(true);
        if (ownsForm()) { renderDetail(); updateDetailNavigation(); focusDetailTitle(); }
      } catch (error) { if (ownsSession()) {
        const message = error.message || "";
        const contactChanged = (report || medicationGap) && [
          "This contact option is not available in the published care information.",
          "This contact service does not match the selected report.",
          "This contact service does not match the selected medicine note.",
        ].includes(message);
        const medicineChanged = medicationGap && /This medicine note/.test(message);
        session.phase = "error";
        session.feedback = medicationGap && (contactChanged || medicineChanged)
          ? 'The medicine note or contact option has changed. Your request was not sent. Select "Back to current instructions" to check the current information. Your question is still here.'
          : contactChanged
          ? 'This contact option has changed. Your request was not sent. Go back to the test report to check the current contact options. Your question is still here.'
          : report && /result has changed|report.*(?:changed|available)|result.*(?:changed|available)/i.test(message)
            ? message : "Your request could not be sent. Please try again.";
        session.blocked = Boolean(contactChanged || medicineChanged);
        if (ownsForm()) {
          const currentForm = elements["drawer-body"].querySelector(".patient-contact-form");
          const currentFeedback = currentForm?.querySelector(".patient-form-feedback");
          if (currentFeedback) currentFeedback.textContent = session.feedback;
          const currentSubmit = currentForm?.querySelector("button[type='submit']");
          if (currentSubmit) currentSubmit.disabled = session.blocked;
        }
      } }
    });
  }
  window.addEventListener("hashchange", updatePageNavigation);
  if (document.body.dataset.role === "patient") {
    document.addEventListener("click", handlePatientPageClick);
    window.addEventListener("popstate", handlePatientPagePopState);
  }
  return {render, openActivity, openSource, loadContacts, refreshExplanations, renderKnowledgePreview, renderKnowledgeLinkPreview,
    refreshDetails, closeDetails, resetDetails, releaseDetails, backDetails, restoreDetailsOrigin, showPushBanner};
})();

window.PatientUI = PatientUI;
