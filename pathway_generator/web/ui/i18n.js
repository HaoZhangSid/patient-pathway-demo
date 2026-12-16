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
  // 译文 → 英文原句：页面上已翻译的文字仍能按原文匹配（例如“解释这些词”的医学原词）。
  const sourceOf = new Map();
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

  // 已经是目标语言文字的片段（中文、阿拉伯文、乌克兰文、孟加拉文）：只在整句里还夹着英文时才再查一次句式，不记为漏译。
  const OTHER_SCRIPT = /[Ѐ-ӿ؀-ۿঀ-৿぀-ヿ㐀-鿿＀-￯]/;
  function translate(text) {
    const result = translateOnce(text);
    if (typeof text === "string" && result !== text) {
      const shown = result.trim();
      if (shown && !sourceOf.has(shown)) sourceOf.set(shown, text.trim());
    }
    return result;
  }
  // 只查整句：界面词表或核对过的病历译文，没有就返回 null（不记漏译）。
  function exactLookup(trimmed) {
    const table = strings();
    if (Object.prototype.hasOwnProperty.call(table, trimmed)) return table[trimmed];
    if (!showOriginal() && Object.prototype.hasOwnProperty.call(content, trimmed)) { contentUsed = true; return content[trimmed]; }
    return null;
  }
  // 页面显示记录类型名时会把连字符换成空格、或改大小写（“Same-day …” → “Same day …”）：
  // 精确查不到时，按忽略连字符、空格和大小写的写法再查一次。
  const looseKey = (value) => value.replace(/[\s_-]+/g, " ").trim().toLowerCase();
  let looseIndex = null, looseSource = null, looseStrings = null;
  function looseLookup(trimmed) {
    if (trimmed.length > 200) return null;
    const table = strings();
    if (looseSource !== content || looseStrings !== table) {
      looseIndex = new Map();
      Object.entries(table).forEach(([key, value]) => { if (key.length <= 200) looseIndex.set(looseKey(key), {value, content:false}); });
      Object.entries(content).forEach(([key, value]) => { const k = looseKey(key); if (key.length <= 200 && !looseIndex.has(k)) looseIndex.set(k, {value, content:true}); });
      looseSource = content; looseStrings = table;
    }
    const hit = looseIndex.get(looseKey(trimmed));
    if (!hit || (hit.content && showOriginal())) return null;
    if (hit.content) contentUsed = true;
    return hit.value;
  }
  function translateOnce(text) {
    if (lang === "en" || typeof text !== "string") return text;
    const trimmed = text.trim();
    if (!trimmed || !/[A-Za-z]/.test(trimmed)) return text;
    const mixed = OTHER_SCRIPT.test(trimmed);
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
    if (mixed) return text;
    const loose = looseLookup(trimmed);
    if (loose !== null) return text.replace(trimmed, loose);
    // 同一时刻到达的几份记录用“ + ”连成一个名称（如回看的步骤名）：整串没有译文时逐个翻译再连回。
    const parts = trimmed.split(" + ");
    if (parts.length > 1) {
      const translated = parts.map((part) => translate(part));
      if (translated.some((value, index) => value !== parts[index])) return text.replace(trimmed, translated.join(" + "));
    }
    // 页面有时把几句病历内容拼成一段显示：整段没有译文时逐句翻译再拼回，缺的句子各自补翻。
    const sentences = trimmed.split(/(?<=[.!?])\s+(?=[A-Z0-9"“(])/);
    if (sentences.length > 1) {
      // 译文按服务器收到的单位缓存，一个单位可能是连着的两三句：从每个位置起先找最长的一段整体译文，
      // 找不到才逐句翻译。否则“已译的两句 + 已译的一句”拼成的段落会因为单句查不到而停在英文。
      const translated = [], originals = [];
      for (let start = 0; start < sentences.length;) {
        let end = sentences.length, found = null;
        for (; end > start + 1; end -= 1) {
          found = exactLookup(sentences.slice(start, end).join(" "));
          if (found !== null) break;
        }
        const piece = sentences.slice(start, end).join(" ");
        translated.push(found !== null ? found : translate(piece));
        originals.push(piece);
        start = end;
      }
      if (translated.some((value, index) => value !== originals[index])) {
        return text.replace(trimmed, translated.join(lang === "zh" ? "" : " "));
      }
      // 一句都没有译文：整段也交给页面补翻（界面上写死的多句提示只认整段）。
      recordMissing(trimmed);
      renderMisses.add(trimmed);
      return text;
    }
    recordMissing(trimmed);
    renderMisses.add(trimmed);
    return text;
  }

  // 页面画完后再扫一遍：直接写进页面、没经过 t() 的文字，以及读屏用的 aria-label、输入框提示等，
  // 仍是英文的就换成译文；没有译文的记下来交给页面按需补翻。人名、地名等由服务器译文规则保留原样。
  const SKIP_SWEEP = "script,style,textarea,input,select,code,pre,[data-no-translate],[translate='no'],[contenteditable='true']";
  const SWEEP_ATTRIBUTES = ["aria-label", "placeholder", "title", "alt"];
  function translateTree(root) {
    if (lang === "en" || !root || !globalThis.document) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let current = root; current; current = walker.nextNode()) {
      if (current.nodeType === 3) {
        const value = current.nodeValue;
        if (!value || !/[A-Za-z]{2}/.test(value) || current.parentElement?.closest(SKIP_SWEEP)) continue;
        const result = translate(value);
        if (result !== value) current.nodeValue = result;
      } else if (current.nodeType === 1) {
        if (current.matches?.(SKIP_SWEEP)) continue;
        for (const name of SWEEP_ATTRIBUTES) {
          const value = current.getAttribute(name);
          if (!value || !/[A-Za-z]{2}/.test(value)) continue;
          const result = translate(value);
          if (result !== value) current.setAttribute(name, result);
        }
      }
    }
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
    translateTree,
    sourceText(value) { const shown = String(value || "").trim(); return sourceOf.get(shown) || value; },
    // 页面重新加载已发布内容的译文时，保留按需补翻得到的句子（通知、消息等不在已发布内容清单里），
    // 否则刚补上的译文会被整表替换掉，同一句又不会再请求，页面就一直停在英文。
    setContent(map) { content = {...onDemand, ...(map && typeof map === "object" ? map : {})}; },
    mergeContent(map) {
      if (!map || typeof map !== "object") return;
      onDemand = {...onDemand, ...map};
      content = {...content, ...map};
    },
    takeRenderMisses() { const misses = [...renderMisses]; renderMisses = new Set(); return misses; },
    // 只看不取：页面据此判断这一页是否还有等着翻译的英文。
    pendingMisses() { return [...renderMisses]; },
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
