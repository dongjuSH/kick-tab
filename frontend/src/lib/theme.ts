"use client";

import { useSyncExternalStore } from "react";
import { THEME_STORAGE_KEY } from "./theme-script";

/**
 * Light / dark mode (§3.2 ②, Figma 834:8390). The first visit follows the device setting; the
 * theme button flips light ↔ dark and the choice is kept in this browser only (no account
 * setting). The root element's `data-theme` is the single source: the inline script
 * (`theme-script.ts`, in app/layout.tsx) sets it before the first paint, and this module reads
 * and changes it.
 */
export type Theme = "light" | "dark";

function current(): Theme {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

function subscribe(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => observer.disconnect();
}

/** The mode on screen, or null while rendering on the server (unknown until the script ran). */
export function useTheme(): Theme | null {
  return useSyncExternalStore(subscribe, current, () => null);
}

/** Switches to `theme` at once and remembers it in this browser (if storage is available). */
export function setTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Storage unavailable: the switch still applies to this page view.
  }
}
