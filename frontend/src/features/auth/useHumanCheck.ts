"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Cloudflare Turnstile for '인증번호 받기' (10 deploy): the backend refuses to mail a code
 * without a fresh token, so automated callers cannot spend the daily mail quota.
 *
 * Nothing reaches Cloudflare until the visitor presses the button (Codex 10 N4 — the privacy
 * policy says the check runs when a code is requested): `getToken()` loads the script,
 * renders a widget for that one request and removes it once the single-use token arrives.
 * The widget stays invisible unless Cloudflare needs an interaction (`interaction-only`),
 * uses the compact size below 300px of room (N2), and every wait has a time limit (N6).
 * Without a site key (local development) nothing is loaded and no token is sent.
 */
const SITE_KEY = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY ?? "";
const SCRIPT_URL = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
/** Long enough to solve an interactive challenge; a stuck script or widget ends here. */
const CHECK_TIMEOUT_MS = 120_000;
/** The flexible widget needs at least 300px; below that the compact one (150px) fits. */
const FLEXIBLE_MIN_WIDTH = 300;

type TurnstileOptions = {
  sitekey: string;
  action?: string;
  appearance?: "always" | "execute" | "interaction-only";
  theme?: "light" | "dark" | "auto";
  size?: "normal" | "flexible" | "compact";
  language?: string;
  callback?: (token: string) => void;
  "error-callback"?: () => boolean | void;
  "timeout-callback"?: () => void;
  "unsupported-callback"?: () => void;
};

declare global {
  interface Window {
    turnstile?: {
      render: (container: HTMLElement, options: TurnstileOptions) => string | undefined;
      remove: (widgetId: string) => void;
    };
  }
}

let scriptPromise: Promise<void> | null = null;
let scriptAttempt = 0;

function widgetReady(): boolean {
  return typeof window.turnstile?.render === "function" && typeof window.turnstile?.remove === "function";
}

function loadTurnstile(): Promise<void> {
  if (widgetReady()) return Promise.resolve();
  scriptPromise ??= new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    // A unique, supported onload callback also gives each retry a different URL: browsers
    // otherwise reuse the old, still-pending download even after its script was removed.
    const callbackName = `__kicktabTurnstileReady${++scriptAttempt}`;
    const callbacks = window as unknown as Record<string, (() => void) | undefined>;
    let settled = false;
    let loaded = false;
    const finish = (ready: boolean) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      scriptPromise = null;
      // Keep a timed-out download's callback harmless until its eventual load/error event.
      if (ready || loaded) delete callbacks[callbackName];
      if (ready) resolve();
      else {
        script.remove();
        reject(new Error("turnstile script"));
      }
    };
    const timer = setTimeout(() => finish(false), CHECK_TIMEOUT_MS);
    callbacks[callbackName] = () => {
      delete callbacks[callbackName];
      finish(widgetReady());
    };
    script.src = `${SCRIPT_URL}&onload=${callbackName}`;
    script.async = true;
    script.onload = () => {
      loaded = true;
      if (settled) delete callbacks[callbackName];
      else if (!widgetReady()) finish(false);
    };
    script.onerror = () => {
      loaded = true;
      delete callbacks[callbackName];
      finish(false);
    };
    document.head.appendChild(script);
  });
  return scriptPromise;
}

export class HumanCheckError extends Error {}

export interface HumanCheck {
  /** False in local development without a site key: send without a token. */
  enabled: boolean;
  /** Put this on an always-rendered element where the widget may appear. */
  attach: (element: HTMLDivElement | null) => void;
  /** Run one check and return its single-use token; rejects with HumanCheckError. */
  getToken: () => Promise<string>;
}

export function useHumanCheck(action: string): HumanCheck {
  const enabled = SITE_KEY !== "";
  const [container, setContainer] = useState<HTMLDivElement | null>(null);
  const active = useRef<string | null>(null);
  const cancel = useRef<(() => void) | null>(null);

  const removeActive = useCallback(() => {
    const id = active.current;
    active.current = null;
    if (id && window.turnstile) {
      try {
        window.turnstile.remove(id);
      } catch {
        // Already gone with its container.
      }
    }
  }, []);

  useEffect(() => () => {
    cancel.current?.();
    removeActive();
  }, [removeActive]);

  const getToken = useCallback(
    () => {
      cancel.current?.();
      return new Promise<string>((resolve, reject) => {
        let settled = false;
        let widgetId: string | null = null;
        const finish = (outcome: () => void) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          if (cancel.current === fail) cancel.current = null;
          // Remove after Turnstile's callback returns, without touching a later widget.
          setTimeout(() => {
            if (widgetId && active.current === widgetId) removeActive();
          }, 0);
          outcome();
        };
        const fail = () => finish(() => reject(new HumanCheckError("human check failed")));
        cancel.current = fail;
        const timer = setTimeout(fail, CHECK_TIMEOUT_MS);
        if (!container) {
          fail();
          return;
        }
        removeActive();
        loadTurnstile()
          .then(() => {
            const api = window.turnstile;
            if (settled) return;
            if (!api) {
              fail(); // the script ran but the widget API never appeared (N6)
              return;
            }
            const room = container.parentElement?.clientWidth ?? container.clientWidth;
            widgetId = api.render(container, {
              sitekey: SITE_KEY,
              action,
              appearance: "interaction-only",
              // The site's mode (theme button), not only the device setting (§3.2 ②).
              theme: document.documentElement?.dataset.theme === "dark" ? "dark" : "light",
              size: room < FLEXIBLE_MIN_WIDTH ? "compact" : "flexible",
              language: "ko",
              callback: (token) => finish(() => resolve(token)),
              "error-callback": () => {
                fail();
                return true; // handled here; no console error from the widget
              },
              "timeout-callback": fail,
              "unsupported-callback": fail,
            }) ?? null;
            if (!widgetId) fail();
            else active.current = widgetId;
          })
          .catch(fail);
      });
    },
    [container, action, removeActive],
  );

  return { enabled, attach: setContainer, getToken };
}
