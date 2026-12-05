"use strict";

/* 患者端界面语言。界面文字以英文原句为查找钥匙：有译文就显示译文，没有就保持英文，
   因此可以逐页补译而不会出现空白。病历内容不经过这里：它们要走“核对过的翻译”，
   不能用界面词表替换。 */
globalThis.PathwayI18n = (() => {
  const LANGUAGES = Object.freeze({
    en: {name: "English", locale: "en-GB", dir: "ltr"},
    ar: {name: "العربية", locale: "ar-u-nu-latn", dir: "rtl"},
    uk: {name: "Українська", locale: "uk-UA", dir: "ltr"},
    zh: {name: "中文", locale: "zh-CN", dir: "ltr"},
    bn: {name: "বাংলা", locale: "bn-u-nu-latn", dir: "ltr"},
  });
  const STORAGE_KEY = "pathway-patient-language";
  const MISSING_KEY = "pathway-i18n-missing";

  function storedLanguage() {
    try { return localStorage.getItem(STORAGE_KEY); } catch { return null; }
  }
  function chooseLanguage() {
    const requested = new URLSearchParams(globalThis.location?.search || "").get("lang");
    if (LANGUAGES[requested]) {
      try { localStorage.setItem(STORAGE_KEY, requested); } catch { /* 隐私模式下不记忆 */ }
      return requested;
    }
    const stored = storedLanguage();
    if (LANGUAGES[stored]) return stored;
    // 第一次打开：按手机或浏览器的语言选；不支持的语言用英文。之后以患者账号上保存的语言为准。
    const device = (globalThis.navigator?.languages || [globalThis.navigator?.language || ""])
      .map((value) => String(value || "").toLowerCase().split("-")[0]).find((code) => LANGUAGES[code]);
    return device || "en";
  }

  const requestedInUrl = Boolean(LANGUAGES[new URLSearchParams(globalThis.location?.search || "").get("lang")]);
  const lang = chooseLanguage();
  const info = LANGUAGES[lang];
  const strings = () => (globalThis.PathwayI18nStrings || {})[lang] || {};
  const patterns = () => ((globalThis.PathwayI18nStrings || {}).patterns || {})[lang] || [];

  let content = {};
  let onDemand = {};
  let contentUsed = false;
  let renderMisses = new Set();
  const ORIGINAL_KEY = "pathway-show-original";
  function showOriginal() {
    try { return sessionStorage.getItem(ORIGINAL_KEY) === "1"; } catch { return false; }
  }

  // 收集还没有译文的界面文字，便于逐页补译（只存在本标签页的会话里）。
  function recordMissing(text) {
    try {
      const seen = new Set(JSON.parse(sessionStorage.getItem(MISSING_KEY) || "[]"));
      if (!seen.has(text)) { seen.add(text); sessionStorage.setItem(MISSING_KEY, JSON.stringify([...seen])); }
    } catch { /* 无法记录时忽略 */ }
  }

  function translate(text) {
    if (lang === "en" || typeof text !== "string") return text;
    const trimmed = text.trim();
    if (!trimmed || !/[A-Za-z]/.test(trimmed)) return text;
    const table = strings();
    if (Object.prototype.hasOwnProperty.call(table, trimmed)) {
      return text.replace(trimmed, table[trimmed]);
    }
    // 病历内容：只用服务器核对通过的整句译文；患者选择“查看原文”时不替换。
    if (!showOriginal() && Object.prototype.hasOwnProperty.call(content, trimmed)) {
      contentUsed = true;
      return text.replace(trimmed, content[trimmed]);
    }
    for (const [pattern, replacement] of patterns()) {
      const match = trimmed.match(pattern instanceof RegExp ? pattern : new RegExp(pattern));
      if (match) {
        // $1… 填回原句里的变量（日期、数量、病历名称）；{t:…} 表示这一段再整体翻译一次：
        // 先查界面词表、核对过的病历译文和句式，都没有时记为未翻译，交给页面按需补翻。
        const filled = replacement.replace(/\$(\d)/g, (_, index) => match[Number(index)] ?? "");
        const result = filled.replace(/\{t:([^}]*)\}/g, (_, inner) => translate(inner));
        return text.replace(trimmed, result);
      }
    }
    recordMissing(trimmed);
    renderMisses.add(trimmed);
    return text;
  }

  function applyDocumentLanguage() {
    const root = document.documentElement;
    root.lang = lang === "zh" ? "zh-Hans" : lang;
    root.dir = info.dir;
  }
  if (globalThis.document) applyDocumentLanguage();

  return Object.freeze({
    lang, locale: info.locale, dir: info.dir, languages: LANGUAGES,
    isDefault: lang === "en",
    requestedInUrl,
    t: translate,
    // 页面重新加载已发布内容的译文时，保留按需补翻得到的句子（通知、消息等不在已发布内容清单里），
    // 否则刚补上的译文会被整表替换掉，同一句又不会再请求，页面就一直停在英文。
    setContent(map) { content = {...onDemand, ...(map && typeof map === "object" ? map : {})}; },
    mergeContent(map) {
      if (!map || typeof map !== "object") return;
      onDemand = {...onDemand, ...map};
      content = {...content, ...map};
    },
    takeRenderMisses() { const misses = [...renderMisses]; renderMisses = new Set(); return misses; },
    contentCount() { return Object.keys(content).length; },
    resetContentUse() { contentUsed = false; renderMisses = new Set(); },
    contentWasUsed() { return contentUsed; },
    showingOriginal: showOriginal,
    toggleOriginal() {
      try { sessionStorage.setItem(ORIGINAL_KEY, showOriginal() ? "0" : "1"); } catch { /* ignore */ }
    },
    missing() { try { return JSON.parse(sessionStorage.getItem(MISSING_KEY) || "[]"); } catch { return []; } },
    clearMissing() { try { sessionStorage.removeItem(MISSING_KEY); } catch { /* ignore */ } },
    setLanguage(next) {
      if (!LANGUAGES[next]) return;
      try { localStorage.setItem(STORAGE_KEY, next); } catch { /* ignore */ }
      const url = new URL(globalThis.location.href);
      url.searchParams.set("lang", next);
      globalThis.location.assign(url.toString());
    },
  });
})();
