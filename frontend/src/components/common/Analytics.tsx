"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";
import { beginPageView, trackPageView } from "@/lib/analytics";

/** A page whose title never arrives is still counted, with whatever title it has by then. */
const TITLE_LIMIT_MS = 3000;

/**
 * Sends a page view on the first load and on every route change (path only — query changes
 * such as a tab or filter are the same page). Renders nothing; the root layout keeps it in
 * Suspense because it reads the path (pages with a runtime param keep a prerendered shell).
 *
 * The view waits for the page title: on a first visit to a page with a runtime param the title
 * streams in after the route change, so it is empty at first (Codex 10 N9).
 */
export function Analytics() {
  const pathname = usePathname();
  const previous = useRef<string | null>(null);

  useEffect(() => {
    const view = beginPageView();
    let done = false;
    const send = () => {
      if (done) return;
      done = true;
      cleanup();
      if (trackPageView(previous.current, view)) previous.current = pathname;
    };
    const observer = new MutationObserver(() => {
      if (document.title) send();
    });
    const limit = window.setTimeout(send, TITLE_LIMIT_MS);
    // After this render's head updates are in place.
    const first = window.setTimeout(() => {
      if (document.title) send();
      else observer.observe(document.head, { childList: true, subtree: true, characterData: true });
    }, 0);
    function cleanup() {
      observer.disconnect();
      window.clearTimeout(limit);
      window.clearTimeout(first);
    }
    return () => {
      done = true;
      cleanup();
    };
  }, [pathname]);

  return null;
}
