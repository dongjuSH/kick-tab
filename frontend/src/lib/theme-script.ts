/**
 * Light / dark mode before the first paint (§3.2 ②). Kept apart from the client hooks in
 * `theme.ts` so the server layout can put the script text in <head>.
 */

/** localStorage key of the visitor's choice (absent = follow the device setting). */
export const THEME_STORAGE_KEY = "kt-theme";

/**
 * Runs in <head> before the page is painted, so a stored or device dark mode never flashes
 * light. While nothing is stored it keeps following the device setting, and it picks up a
 * choice made in another tab, or that tab clearing its storage (event key null, Codex N3).
 * Storage errors (private mode, blocked site data) fall back to the device setting. Allowed by the production CSP (`script-src 'self' 'unsafe-inline'`).
 */
export const THEME_SCRIPT = `(()=>{var d=document.documentElement,m=matchMedia("(prefers-color-scheme: dark)"),k=${JSON.stringify(THEME_STORAGE_KEY)};function s(){try{var v=localStorage.getItem(k);return v==="light"||v==="dark"?v:null}catch(e){return null}}function a(){d.dataset.theme=s()||(m.matches?"dark":"light")}a();m.addEventListener("change",function(){if(!s())a()});addEventListener("storage",function(e){if(e.key===k||e.key===null)a()})})()`;
