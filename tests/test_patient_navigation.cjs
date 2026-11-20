/* 患者导航的实际 DOM 行为检查；不启动服务、浏览器或数据库。
 * 通过 NODE_PATH 使用系统临时目录中的 jsdom。
 * jsdom 没有布局；此文件检查显隐状态、焦点和地址，不证明断点视觉通过。
 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");

const web = path.join(__dirname, "..", "pathway_generator", "web");
const read = (name) => fs.readFileSync(path.join(web, name), "utf8");
const originalApp = read("app.js");
assert.match(originalApp, /\binitialize\(\);\s*$/);
const appSource = originalApp.replace(/\binitialize\(\);\s*$/, "");
const clone = (value) => JSON.parse(JSON.stringify(value));
const pages = ["home", "care", "appointments", "reports", "history", "profile", "updates", "contact"];

function view(version = 1) {
  const text = "Follow the instructions shared by your care team.";
  return {
    patient_id: "navigation-patient", patient_name: "Navigation Patient", version,
    publication_id: `publication-${version}`, status: "ready", as_of: "2026-02-04T12:00:00+02:00",
    summary: { presentation_version: "navigation-check", knowledge_snapshot_id: "empty" },
    tracks: [{ id: "general", title: "Current care", status: "active", activities: [{
      id: "care-record", track_id: "general", activity_type: "care", title: "Recorded care", status: "active",
      source_keys: ["care-source"],
      facts: [{ fact_id: "care-fact", source_key: "care-source", fact_type: "instruction", status: "active", text }],
      patient_display: { patient_title: "Recorded care", patient_text: text, preparation: [], contact: {} },
    }] }],
    source_documents: {}, report_history: [],
    patient_summary: {
      overview: { kind: "care", headline: "Your recorded care", description: text, actions: [], arrangements: [], next_arrangement: null },
      sections: {}, results: [], today: [], arrangements: [], recent_completed: [],
    },
  };
}

function notifications(count = 3) {
  return {
    unread_count: count,
    items: Array.from({ length: Math.min(count, 3) }, (_, index) => ({
      notification_id: `notice-${index}`, title: `Care information ${index + 1}`, body: "Your care team shared this information.",
      priority: "routine", kind: "care", available_at: "2026-02-04T12:00:00+02:00",
      target: { route: "care", activity_id: "care-record" },
    })),
  };
}

async function runtime({ compact = true, page = "home", unread = 3, playback = null, readFailure = false, preview = null } = {}) {
  const route = playback
    ? `/patient/navigation-patient/playback?step=${playback.step}&mode=${playback.mode}&playback_id=${encodeURIComponent(playback.id)}&review_session=review-session`
    : `/patient/navigation-patient${page === "home" ? "" : `/${page}`}${preview ? `?preview_proposal=${encodeURIComponent(preview.id)}&preview_edits=${encodeURIComponent(preview.edits)}` : ""}`;
  const dom = new JSDOM(read("patient.html"), { url: `http://localhost${route}`, runScripts: "outside-only", pretendToBeVisual: true });
  const { window } = dom, context = dom.getInternalVMContext();
  let serverView = view(), serverNotifications = notifications(unread);
  const errors = [], requests = [], listeners = new Set();
  const media = {
    matches: compact, media: "(max-width: 79.999rem)",
    addEventListener(type, listener) { if (type === "change") listeners.add(listener); },
    removeEventListener(type, listener) { if (type === "change") listeners.delete(listener); },
  };
  window.matchMedia = () => media;
  window.setInterval = () => 1;
  window.clearInterval = () => {};
  window.scrollTo = () => {};
  window.HTMLElement.prototype.scrollIntoView = function () {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  window.addEventListener("error", (event) => errors.push(event.error || event.message));
  window.fetch = async (url, options = {}) => {
    const endpoint = new URL(String(url), window.location.origin).pathname;
    const method = options.method || "GET";
    requests.push({ endpoint, method });
    let payload;
    if (method === "POST" && endpoint.includes("/notifications/")) {
      if (readFailure) return { ok: false, status: 503, json: async () => ({ detail: "The update could not be marked as read." }) };
      const readAt = "2026-02-04T12:10:00+02:00";
      if (endpoint.endsWith("/read-all")) {
        serverNotifications.items.forEach((item) => { item.read_at = readAt; });
        serverNotifications.unread_count = 0;
        payload = { read_at: readAt, unread_count: 0 };
      } else {
        const id = decodeURIComponent(endpoint.split("/").at(-2));
        const item = serverNotifications.items.find((entry) => entry.notification_id === id);
        assert.ok(item, "只能标记已有消息");
        item.read_at = readAt;
        serverNotifications.unread_count -= 1;
        payload = { notification: item, unread_count: serverNotifications.unread_count };
      }
    } else if (method !== "GET") throw new Error(`未约定的模拟写入：${endpoint}`);
    else if (endpoint.endsWith("/notifications")) payload = serverNotifications;
    else if (endpoint.endsWith("/contacts")) payload = { routes: [], requests: [], urgent_contacts: [] };
    else if (endpoint.includes("patient-explanations")) payload = { entries: [], sources: [], snapshotId: "empty" };
    else if (endpoint.endsWith("/published-sources")) payload = { sources: [] };
    else if (endpoint.endsWith("/pathway")) payload = serverView;
    else throw new Error(`未约定的模拟读取：${endpoint}`);
    return { ok: true, status: 200, json: async () => clone(payload) };
  };
  vm.runInContext(read("ui/format.js"), context, { filename: "ui/format.js" });
  vm.runInContext(read("patient-ui.js"), context, { filename: "patient-ui.js" });
  vm.runInContext(appSource, context, { filename: "app.js" });
  const run = (source) => vm.runInContext(source, context);
  window.__navigationView = clone(serverView);
  window.__navigationNotifications = clone(serverNotifications);
  window.__navigationInitial = { page, playback };
  run(`state.patientId="navigation-patient";
    state.selectedCase={id:"navigation-case",patient_id:"navigation-patient",name:"Navigation Patient"};
    state.view=__navigationView; state.sources=[]; state.notifications=__navigationNotifications;
    state.patientPage=__navigationInitial.page;
    if (__navigationInitial.playback) {
      state.playbackReadOnly=true; state.playbackMode=true;
      state.playbackStep=__navigationInitial.playback.step;
      state.playbackKind=__navigationInitial.playback.mode;
      state.playbackManifest={playback_id:__navigationInitial.playback.id};
      bindPlaybackHistory();
    }
    PatientUI.render();`);
  const settle = async () => {
    await new Promise((resolve) => setTimeout(resolve, 15));
    assert.deepEqual(errors, [], "页面操作不能抛出错误");
  };
  await settle();
  return {
    window, document: window.document, run, requests, settle,
    toggle: () => window.document.getElementById("patient-menu-toggle"),
    navigation: () => window.document.getElementById("patient-navigation"),
    link: (name) => window.document.querySelector(`.patient-page-nav a[data-patient-page="${name}"]`),
    resize(nextCompact) {
      if (media.matches === nextCompact) return;
      media.matches = nextCompact;
      for (const listener of listeners) listener({ matches: nextCompact, media: media.media });
    },
    refresh: async ({ count = serverNotifications.unread_count } = {}) => {
      serverView = view(serverView.version + 1); serverNotifications = notifications(count);
      assert.equal(await run("refreshPatient({quiet:true,automatic:true})"), true, "正式页面读取应成功");
      await settle();
    },
    close: () => window.close(),
  };
}

function assertBadges(runtime, count) {
  const menu = runtime.toggle(), updates = runtime.link("updates");
  for (const badge of [menu.querySelector("[data-menu-unread]"), updates.querySelector(".patient-nav-badge")]) {
    assert.equal(badge.hidden, count === 0);
    assert.equal(badge.textContent, count > 99 ? "99+" : String(count));
    assert.equal(badge.getAttribute("aria-hidden"), "true");
  }
  assert.equal(menu.getAttribute("aria-label"), count ? `Menu, ${count} unread care updates` : "Menu");
  assert.equal(updates.getAttribute("aria-label"), count ? `New information, ${count} unread` : "New information");
}

test("紧凑导航初始收起，原生按钮控制完整八入口及其可访问状态", async (t) => {
  const r = await runtime(); t.after(r.close);
  const menu = r.toggle(), navigation = r.navigation();
  assert.equal(menu.tagName, "BUTTON", "Enter和Space使用原生按钮行为，不模拟不存在的jsdom默认按键动作");
  assert.equal(menu.type, "button");
  assert.equal(menu.getAttribute("aria-controls"), navigation.id);
  assert.equal(menu.getAttribute("aria-expanded"), "false");
  assert.equal(navigation.hidden, true);
  assert.equal(navigation.querySelectorAll("a").length, 8);
  assert.equal(navigation.querySelector('[role="menu"], [role="menuitem"]'), null);
  menu.focus(); menu.click();
  assert.equal(menu.getAttribute("aria-expanded"), "true");
  assert.equal(navigation.hidden, false);
  assert.equal(r.document.activeElement, menu, "展开时不抢走用户焦点");
  menu.click();
  assert.equal(navigation.hidden, true);
  assert.equal(menu.getAttribute("aria-expanded"), "false");
});

test("菜单内Escape收起并回到Menu，正文Escape不影响菜单", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.toggle().click(); r.link("reports").focus();
  const escape = new r.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
  r.link("reports").dispatchEvent(escape);
  assert.equal(escape.defaultPrevented, true);
  assert.equal(r.navigation().hidden, true);
  assert.equal(r.document.activeElement, r.toggle());
  r.toggle().click();
  const title = r.document.getElementById("page-title"); title.focus();
  title.dispatchEvent(new r.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  assert.equal(r.navigation().hidden, false, "正文和详情关闭键不能被导航全局拦截");
  assert.equal(r.document.activeElement, title);
});

test("宽导航缩窄时保留正在访问的入口，焦点在正文时默认收起", async (t) => {
  const r = await runtime({ compact: false, page: "care" }); t.after(r.close);
  assert.equal(r.navigation().hidden, false);
  const reports = r.link("reports"); reports.focus(); r.resize(true);
  assert.equal(r.navigation().hidden, false);
  assert.equal(r.toggle().getAttribute("aria-expanded"), "true");
  assert.equal(r.document.activeElement, reports);
  r.resize(false);
  r.document.getElementById("page-title").focus(); r.resize(true);
  assert.equal(r.navigation().hidden, true);
  assert.equal(r.toggle().getAttribute("aria-expanded"), "false");
});

test("Menu持焦点时切到宽导航，焦点交给当前页而非隐藏按钮", async (t) => {
  const r = await runtime({ page: "reports" }); t.after(r.close);
  r.toggle().focus(); r.resize(false);
  assert.equal(r.navigation().hidden, false);
  assert.equal(r.document.activeElement, r.link("reports"));
  assert.equal(r.link("reports").getAttribute("aria-current"), "page");
  assert.equal(r.navigation().querySelectorAll('[aria-current="page"]').length, 1);
});

test("背景刷新保持原导航节点、菜单展开与正在访问的对象焦点", async (t) => {
  const r = await runtime(); t.after(r.close);
  const navigation = r.navigation(), nav = navigation.querySelector("nav"), menu = r.toggle();
  const links = pages.map((page) => r.link(page));
  menu.click(); const contact = r.link("contact"); contact.focus();
  await r.refresh({ count: 2 });
  assert.equal(r.navigation(), navigation);
  assert.equal(navigation.querySelector("nav"), nav);
  pages.forEach((page, index) => assert.equal(r.link(page), links[index]));
  assert.equal(r.toggle(), menu);
  assert.equal(navigation.hidden, false);
  assert.equal(menu.getAttribute("aria-expanded"), "true");
  assert.equal(r.document.activeElement, contact);
  assertBadges(r, 2);
  menu.click(); menu.click();
  assert.equal(navigation.hidden, false, "刷新后不能重复绑定click导致一次点击翻转两次");
});

test("未读数更新同步两个入口，超过99仍读出真实数量", async (t) => {
  const r = await runtime({ unread: 123 }); t.after(r.close);
  assertBadges(r, 123);
  await r.refresh({ count: 1 }); assertBadges(r, 1);
  await r.refresh({ count: 0 }); assertBadges(r, 0);
  await r.refresh({ count: 4 }); assertBadges(r, 4);
});

test("实际打开一条消息标记已读后，菜单和通知入口立即同步且不换节点", async (t) => {
  const r = await runtime({ page: "updates" }); t.after(r.close);
  const updates = r.link("updates"), menu = r.toggle();
  r.document.querySelector('.patient-notification-card[data-notification-id="notice-0"] .patient-notification-action').click();
  await r.settle();
  assert.ok(r.requests.some((request) => request.method === "POST" && request.endpoint.endsWith("/notice-0/read")));
  assertBadges(r, 2);
  assert.equal(r.link("updates"), updates);
  assert.equal(r.toggle(), menu);
  assert.equal(r.document.getElementById("detail-dialog").open, true, "已读操作仍打开原消息关联的护理内容");
});

test("全部标记已读后两个徽标同时消失，菜单展开状态保留", async (t) => {
  const r = await runtime({ page: "updates" }); t.after(r.close);
  r.toggle().click();
  r.document.querySelector(".patient-notifications-mark-all").click();
  await r.settle();
  assert.ok(r.requests.some((request) => request.method === "POST" && request.endpoint.endsWith("/notifications/read-all")));
  assertBadges(r, 0);
  assert.equal(r.navigation().hidden, false);
  assert.equal(r.toggle().getAttribute("aria-expanded"), "true");
});

test("标记已读失败时保留两个未读提示，不假装消息已处理", async (t) => {
  const r = await runtime({ page: "updates", readFailure: true }); t.after(r.close);
  r.document.querySelector(".patient-notification-action").click(); await r.settle();
  assertBadges(r, 3);
  assert.equal(r.document.getElementById("detail-dialog").open, true, "保存已读失败不能阻止患者阅读原来关联的信息");
  assert.match(r.document.querySelector(".patient-notification-read-error").textContent, /still unread/);
  assert.match(r.document.getElementById("live-status").textContent, /Update opened\./, "打开结果由全局播报，未读错误与对应消息关联显示");
});

test("八个正常页面和品牌始终使用当前患者地址，选中态随实际页面更新", async (t) => {
  const r = await runtime(); t.after(r.close);
  for (const page of pages) {
    const expected = `/patient/navigation-patient${page === "home" ? "" : `/${page}`}`;
    assert.equal(new URL(r.link(page).href).pathname, expected);
    r.window.__navigationPage = page;
    r.run("state.patientPage=__navigationPage; PatientUI.render();");
    assert.equal(r.link(page).getAttribute("aria-current"), "page");
    assert.equal(r.navigation().querySelectorAll('[aria-current="page"]').length, 1);
  }
  assert.equal(new URL(r.document.querySelector(".patient-brand-inner .brand").href).pathname, "/patient/navigation-patient");
});

test("正常患者页点品牌回首页时页内切换并保留当前患者", async (t) => {
  const r = await runtime({ compact: false, page: "contact" }); t.after(r.close);
  r.requests.length = 0;
  const brand = r.document.querySelector(".patient-brand-inner .brand");
  brand.click(); await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient");
  assert.equal(r.document.getElementById("page-title").textContent, "Hello, Navigation Patient");
  assert.equal(r.requests.length, 0, "返回首页不应重新读取患者路径");
});

test("患者切换页面不重新读取大份路径、来源或通知数据", async (t) => {
  const r = await runtime({ compact: false, page: "care" }); t.after(r.close);
  r.requests.length = 0;
  r.link("history").click();
  await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/history");
  assert.equal(r.document.getElementById("page-title").textContent, "Care history");
  assert.equal(r.link("history").getAttribute("aria-current"), "page");
  assert.equal(r.document.activeElement, r.document.getElementById("page-title"));
  assert.deepEqual(r.requests, [], "同一患者已有资料时，切页只重画当前内容，不请求5MB路径等数据");
});

test("同一份路径绘制复用活动索引，换步骤或新路径后正确重建", async (t) => {
  const r = await runtime({ compact: false, page: "care" }); t.after(r.close);
  const first = r.run("activeActivities()");
  assert.equal(first.length, 1);
  assert.equal(r.run("findActivity('care-record')"), first[0], "编号查找使用同一索引中的活动对象");
  assert.equal(r.run("activeActivities()"), first, "重复绘制不重新展开所有轨道");

  r.run("state.view = { ...state.view, tracks: [{ ...state.view.tracks[0], activities: [{ ...state.view.tracks[0].activities[0], id: 'new-care-record', title: 'Updated care' }] }] }; state.patientPage='care'; PatientUI.render();");
  const second = r.run("activeActivities()");
  assert.notEqual(second, first, "替换路径对象后建立新索引");
  assert.equal(second.length, 1);
  assert.equal(r.run("findActivity('care-record')"), undefined, "旧步骤活动不留在新路径索引");
  assert.equal(r.run("findActivity('new-care-record').title"), "Updated care");
});

test("浏览器前进和后退按原地址切页，不重新读取患者路径", async (t) => {
  const r = await runtime({ compact: false, page: "care" }); t.after(r.close);
  await new Promise((resolve) => setTimeout(resolve, 40));
  r.requests.length = 0;
  r.link("reports").click(); await r.settle();
  assert.equal(r.document.getElementById("page-title").textContent, "Test reports");
  const back = new Promise((resolve) => r.window.addEventListener("popstate", resolve, { once: true }));
  r.window.history.back(); await back; await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/care");
  assert.equal(r.document.getElementById("page-title").textContent, "My care");
  const forward = new Promise((resolve) => r.window.addEventListener("popstate", resolve, { once: true }));
  r.window.history.forward(); await forward; await r.settle();
  assert.equal(r.document.getElementById("page-title").textContent, "Test reports");
  assert.deepEqual(r.requests, [], "前进和后退也复用已加载内容");
});

test("只读回看切换患者页面时保留当前步骤和回看身份且不读取新资料", async (t) => {
  const playback = { step: 4, mode: "source", id: "navigation-patient:source-history:123" };
  const r = await runtime({ compact: false, page: "care", playback }); t.after(r.close);
  r.requests.length = 0;
  r.link("history").click(); await r.settle();
  const url = new URL(r.window.location.href);
  assert.equal(url.pathname, "/patient/navigation-patient/playback");
  assert.equal(url.searchParams.get("step"), "4");
  assert.equal(url.searchParams.get("mode"), "source");
  assert.equal(url.searchParams.get("playback_id"), playback.id);
  assert.equal(url.searchParams.get("review_session"), "review-session");
  assert.equal(url.searchParams.get("section"), "history");
  assert.equal(r.document.getElementById("page-title").textContent, "Care history");
  assert.deepEqual(r.requests, []);
});

test("回看中的浏览器前进和后退可以切换页面且不丢失回看步骤", async (t) => {
  const playback = { step: 4, mode: "source", id: "navigation-patient:source-history:123" };
  const r = await runtime({ compact: false, page: "care", playback }); t.after(r.close);
  r.requests.length = 0;
  r.link("history").click(); await r.settle();
  assert.equal(new URL(r.window.location.href).searchParams.get("section"), "history");
  const back = new Promise((resolve) => r.window.addEventListener("popstate", resolve, { once: true }));
  r.window.history.back(); await back; await r.settle();
  assert.equal(new URL(r.window.location.href).searchParams.get("section"), null);
  assert.equal(r.document.getElementById("page-title").textContent, "Hello, Navigation Patient");
  const forward = new Promise((resolve) => r.window.addEventListener("popstate", resolve, { once: true }));
  r.window.history.forward(); await forward; await r.settle();
  const url = new URL(r.window.location.href);
  assert.equal(url.searchParams.get("section"), "history");
  assert.equal(url.searchParams.get("step"), "4");
  assert.equal(url.searchParams.get("mode"), "source");
  assert.equal(url.searchParams.get("playback_id"), playback.id);
  assert.equal(url.searchParams.get("review_session"), "review-session");
  assert.deepEqual(r.requests, []);
});

test("打开专页时不构建首页和完整历史内容", async (t) => {
  const r = await runtime({ compact: false, page: "reports" }); t.after(r.close);
  assert.ok(r.document.querySelector("#patient-navigation .patient-page-nav"), "提前渲染专页时导航仍保留");
  assert.ok(r.link("reports"), "专页导航在切换后仍可继续使用");
  assert.ok(r.document.querySelector(".patient-page-reports"));
  assert.equal(r.document.querySelector(".patient-overview"), null);
  assert.equal(r.document.querySelector(".patient-page-history"), null);
  assert.equal(r.document.querySelector(".patient-records"), null);
});

test("正文里的页面入口也使用同页导航", async (t) => {
  const r = await runtime({ compact: false, page: "care" }); t.after(r.close);
  r.requests.length = 0;
  const link = r.document.querySelector('a[data-patient-page="contact"]');
  assert.ok(link, "页面入口保留可复制的真实地址");
  link.click(); await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/contact");
  assert.equal(r.document.getElementById("page-title").textContent, "Contact your care team");
  assert.deepEqual(r.requests, []);
});

test("回看各入口和品牌保持步号、模式、历史身份、会话；换步后使用新上下文", async (t) => {
  const playback = { step: 4, mode: "source", id: "navigation-patient:source-history:123" };
  const r = await runtime({ page: "reports", playback }); t.after(r.close);
  const nav = r.navigation().querySelector("nav");
  function checkContext(expected) {
    for (const [page, link] of [...pages.map((page) => [page, r.link(page)]), ["home", r.document.querySelector(".patient-brand-inner .brand")]]) {
      const url = new URL(link.href);
      assert.equal(url.pathname, "/patient/navigation-patient/playback");
      assert.equal(url.searchParams.get("step"), String(expected.step));
      assert.equal(url.searchParams.get("mode"), expected.mode);
      assert.equal(url.searchParams.get("playback_id"), expected.id);
      assert.equal(url.searchParams.get("review_session"), "review-session");
      assert.equal(url.searchParams.get("section"), page === "home" ? null : page);
    }
  }
  checkContext(playback);
  r.toggle().click(); const reports = r.link("reports"); reports.focus();
  const next = { step: 2, mode: "published", id: "navigation-patient:publication-history:456" };
  r.window.__nextNavigationContext = next;
  r.run("state.playbackStep=__nextNavigationContext.step; state.playbackKind=__nextNavigationContext.mode; state.playbackManifest={playback_id:__nextNavigationContext.id}; PatientUI.render();");
  checkContext(next);
  assert.equal(r.navigation().querySelector("nav"), nav);
  assert.equal(r.document.activeElement, reports);
  assert.equal(r.navigation().hidden, false);
  assert.equal(r.requests.some((request) => request.method !== "GET"), false, "查看回看导航不得写入患者状态");
});

test("从联系页点品牌首页时按页内导航处理，不重载并保留配对回看步号", async (t) => {
  const playback = { step: 12, mode: "source", id: "navigation-patient:source-history:123" };
  const r = await runtime({ compact: false, playback }); t.after(r.close);
  r.requests.length = 0;
  r.link("contact").click(); await r.settle();
  let url = new URL(r.window.location.href);
  assert.equal(url.searchParams.get("step"), "12");
  assert.equal(url.searchParams.get("section"), "contact");

  const brand = r.document.querySelector(".patient-brand-inner .brand");
  assert.equal(brand.dataset.patientPage, "home", "品牌首页必须走同一页内导航处理器");
  brand.click(); await r.settle();
  url = new URL(r.window.location.href);
  assert.equal(url.pathname, "/patient/navigation-patient/playback");
  assert.equal(url.searchParams.get("step"), "12");
  assert.equal(url.searchParams.get("mode"), "source");
  assert.equal(url.searchParams.get("playback_id"), playback.id);
  assert.equal(url.searchParams.get("review_session"), "review-session");
  assert.equal(url.searchParams.get("section"), null);
  assert.equal(r.document.getElementById("page-title").textContent, "Hello, Navigation Patient");
  assert.deepEqual(r.requests, [], "页内返回首页不应重载资料或触发回看重连");
});

test("未发布预览的所有患者页入口保留同一提案及编辑版，不跳到正式患者页面", async(t)=>{
  const r=await runtime({page:"care",unread:0,preview:{id:"scope-proposal / original",edits:0}});t.after(r.close);
  for(const [page,link] of [...pages.map(page=>[page,r.link(page)]),["home",r.document.querySelector(".patient-brand-inner .brand")]]) {
    const url=new URL(link.href);
    assert.equal(url.pathname,`/patient/navigation-patient${page==="home"?"":`/${page}`}`);
    assert.equal(url.searchParams.get("preview_proposal"),"scope-proposal / original");
    assert.equal(url.searchParams.get("preview_edits"),"0");assert.equal(url.searchParams.get("mode"),null);
  }
  r.requests.length = 0;
  r.document.querySelector(".patient-brand-inner .brand").click(); await r.settle();
  const home = new URL(r.window.location.href);
  assert.equal(home.pathname, "/patient/navigation-patient");
  assert.equal(home.searchParams.get("preview_proposal"), "scope-proposal / original");
  assert.equal(home.searchParams.get("preview_edits"), "0");
  assert.equal(r.document.getElementById("page-title").textContent, "Hello, Navigation Patient");
  assert.equal(r.requests.length, 0, "未发布预览返回首页不能跳出提案或重新读取路径");
  assert.equal(r.requests.some(request=>request.method!=="GET"),false);
});
