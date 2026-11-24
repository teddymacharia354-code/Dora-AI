// Dora UI translations. Strings live in /static/locales/<lang>.json, never inside the app code.
//
// Language choice, in order:
//   1. the language the user picked in Dora (user menu -> Language)
//   2. the language of what the user is writing (Chrome's on-device LanguageDetector, else a small word heuristic)
//   3. the browser's languages
//   4. English
// Model replies follow the language the user writes in (the system prompt says so); these strings cover
// everything Dora says WITHOUT a model: errors, offline notices, status, login and navigation.

export const SUPPORTED = ["en", "fr", "it", "sw", "es", "de", "pt"];
const dicts = {};
let detected = null;
const listeners = new Set();

const base = (l) => String(l || "").toLowerCase().split(/[-_]/)[0];
const pick = (l) => (SUPPORTED.includes(base(l)) ? base(l) : null);

export function chosen() { return localStorage.dora_lang && localStorage.dora_lang !== "auto" ? localStorage.dora_lang : "auto"; }
export function lang() {
  return pick(chosen() !== "auto" && chosen()) || detected || (navigator.languages || [navigator.language]).map(pick).find(Boolean) || "en";
}

async function load(l) {
  if (dicts[l]) return dicts[l];
  try {
    const r = await fetch(`/static/locales/${l}.json`);
    if (r.ok) dicts[l] = await r.json();
  } catch { /* offline and not cached: fall back to English */ }
  return dicts[l] || null;
}

export async function ready() {
  await load("en");
  await load(lang());
  return lang();
}

export function t(key, vars = {}, l = lang()) {
  const s = (dicts[l] && dicts[l][key]) ?? (dicts.en && dicts.en[key]) ?? key;
  return s.replace(/\{(\w+)\}/g, (_, k) => (vars[k] ?? `{${k}}`));
}

export async function setLang(l) {
  localStorage.dora_lang = l === "auto" ? "auto" : pick(l) || "auto";
  await ready();
  listeners.forEach((f) => { try { f(lang()); } catch {} });
}
export function onChange(f) { listeners.add(f); return () => listeners.delete(f); }

// --- language detection from the user's own words (fallback when no language is chosen) ---
const WORDS = {
  fr: "le la les des est une pour pas que qui dans avec mon mes je vous nous bonjour merci serveur créer",
  it: "il lo gli che non per una sono con mio miei voglio ciao grazie della questo come puoi crea",
  sw: "na ya wa kwa ni la za katika nataka tafadhali habari asante hii yangu wangu kuna sana gani unda",
  es: "el los las que una para por con mis quiero hola gracias esto cómo puedes está crear servidor",
  de: "der die das und ist nicht ich ein eine mit für mein bitte danke wie kannst erstelle server",
  pt: "o os as que uma para com meu minha quero olá obrigado isso como você está criar servidor não",
  en: "the and is are you my what how can please hello thanks create server this that with for",
};
const SETS = Object.fromEntries(Object.entries(WORDS).map(([k, v]) => [k, new Set(v.split(" "))]));

export function guess(text) {
  const words = String(text || "").toLowerCase().split(/[^\p{L}]+/u).filter(Boolean);
  if (words.length < 3) return null;
  let best = null, top = 0, second = 0;
  for (const [l, set] of Object.entries(SETS)) {
    const n = words.reduce((s, w) => s + (set.has(w) ? 1 : 0), 0);
    if (n > top) { second = top; top = n; best = l; } else if (n > second) second = n;
  }
  return top >= 2 && top > second ? best : null;
}

let detectorUnavailable = false; // checked once per page load
let detector = null;
// Raw language of the text (any BCP 47 base code, not limited to Dora's UI languages). Used to decide whether
// Gemini Nano can answer offline; a language Dora's UI does not translate is still reported as itself.
async function rawDetect(text) {
  try {
    if (typeof LanguageDetector === "undefined") return null;
    if (!detector) {
      if (detectorUnavailable) return null;
      if ((await LanguageDetector.availability()) !== "available") { detectorUnavailable = true; return null; }
      detector = await LanguageDetector.create();
    }
    const [top] = await detector.detect(text);
    return top && top.confidence > 0.7 ? base(top.detectedLanguage) : null;
  } catch { return null; }
}
const SCRIPTS = [[/[\u3040-\u30ff]/, "ja"], [/[\uac00-\ud7af]/, "ko"], [/[\u4e00-\u9fff]/, "zh"], [/[\u0400-\u04ff]/, "ru"],
                 [/[\u0600-\u06ff]/, "ar"], [/[\u0900-\u097f]/, "hi"], [/[\u0e00-\u0e7f]/, "th"], [/[\u0370-\u03ff]/, "el"]];
export async function detect(text) {
  const t = String(text || "");
  const chrome = await rawDetect(t);
  if (chrome) return chrome;
  for (const [re, l] of SCRIPTS) if (re.test(t)) return l; // kana before Han: Japanese text usually mixes both
  return guess(t) || lang();
}
async function chromeDetect(text) { return pick(await rawDetect(text)); }

// Call with each message the user sends. Returns the language to use for Dora's own notices about that message.
export async function observe(text) {
  const l = (await chromeDetect(text)) || guess(text);
  if (l && l !== detected) {
    detected = l;
    if (chosen() === "auto") { await load(l); listeners.forEach((f) => { try { f(lang()); } catch {} }); }
  }
  return chosen() !== "auto" ? lang() : (l || lang());
}

export function ago(iso, l = lang()) {
  if (!iso) return t("snapshot.never", {}, l);
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return t("time.just_now", {}, l);
  if (s < 3600) return t("time.min", { n: Math.floor(s / 60) }, l);
  if (s < 86400) return t("time.hour", { n: Math.floor(s / 3600) }, l);
  return t("time.day", { n: Math.floor(s / 86400) }, l);
}

export function names() { return SUPPORTED.map((l) => ({ code: l, name: (dicts[l] && dicts[l]._name) || l })); }
export async function loadAll() { await Promise.all(SUPPORTED.map(load)); }

const I18n = { SUPPORTED, t, lang, chosen, setLang, ready, observe, detect, guess, ago, onChange, names, loadAll };
window.DoraI18n = I18n;
window.dispatchEvent(new Event("dora:i18n-ready"));
export default I18n;
