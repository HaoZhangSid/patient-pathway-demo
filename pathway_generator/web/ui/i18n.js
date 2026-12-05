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
    return LANGUAGES[stored] ? stored : "en";
  }

  const lang = chooseLanguage();
  const info = LANGUAGES[lang];
  const strings = () => (globalThis.PathwayI18nStrings || {})[lang] || {};
  const patterns = () => ((globalThis.PathwayI18nStrings || {}).patterns || {})[lang] || [];

  let content = {};
  let contentUsed = false;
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
        // $1… 填回原句里的变量（日期、数量、病历名称）；{t:…} 表示这一段再按界面词表翻译。
        const filled = replacement.replace(/\$(\d)/g, (_, index) => match[Number(index)] ?? "");
        const result = filled.replace(/\{t:([^}]*)\}/g, (_, inner) =>
          Object.prototype.hasOwnProperty.call(table, inner) ? table[inner] : inner);
        return text.replace(trimmed, result);
      }
    }
    recordMissing(trimmed);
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
    t: translate,
    setContent(map) { content = map && typeof map === "object" ? map : {}; },
    contentCount() { return Object.keys(content).length; },
    resetContentUse() { contentUsed = false; },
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
