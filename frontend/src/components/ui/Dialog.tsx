"use client";

import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { IconButton } from "./Button";
import { cx } from "./cx";

/**
 * Modal built on the native <dialog> (focus containment, Escape, top layer).
 * Focus returns to the element that opened it (Figma 55:27, guide §6.6).
 *
 * layout:
 * - "center": centred card on every screen size.
 * - "sheet": bottom sheet on every screen size.
 * - "responsive": bottom sheet below 1024px, centred card from 1024px.
 */
export type DialogLayout = "center" | "sheet" | "responsive";

interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  children: ReactNode;
  layout?: DialogLayout;
  /** Max width of the centred card in px (Figma: 520 for feedback). */
  width?: number;
  closeLabel?: string;
  /**
   * Compact sheet (Figma TOP 5 sheet 159:924 mobile): drag handle, 16px padding, 16px
   * title, and the sheet never grows past its max height: children decide what scrolls.
   */
  compact?: boolean;
  /** Drag handle on the bottom sheet only (Figma competition picker 187:1372, 2026-11-02). */
  handle?: boolean;
  /** Below 1024px 16px at the sides (24px top and bottom), 24px all round above; no handle (09 password sheet, Figma 643:755 · 639:7683). */
  sheetInset?: boolean;
  /** Tight record window (04 player record, Figma 1014:24883 / 1014:24946): 16px below 1024px
   * (20px at the bottom), 20px above, 14px gaps and an 18px title. */
  tight?: boolean;
  /**
   * Header X button (default). false when the content's own buttons close it (03
   * competition picker, Figma 2026-11-09: cancel · apply at the bottom); Escape and the
   * backdrop still close.
   */
  closeButton?: boolean;
  /** Header X shown but not usable (09 password change while saving, Figma 639:7607). */
  closeDisabled?: boolean;
  /**
   * The content owns the scroll area (03 competition picker, Figma 308:4628): the dialog keeps
   * its height limit without scrolling as a whole, so fixed rows (count, buttons) stay put and
   * only the child marked `min-h-0 flex-1 overflow-y-auto` scrolls. Below 500px of screen
   * height the dialog scrolls as a whole instead.
   */
  scrollArea?: boolean;
  /** Where focus starts on open: the dialog itself (default) or its close button. */
  initialFocus?: "dialog" | "close";
  /** Focus on closing when the element that opened it has left the page. */
  fallbackFocus?: () => HTMLElement | null;
  id?: string;
  className?: string;
}

const SHEET = "mt-auto mb-0 w-full max-w-none rounded-b-none";
const CENTER = "m-auto w-[calc(100%-32px)] max-h-[calc(100dvh-32px)]";
const LAYOUTS: Record<DialogLayout, string> = {
  sheet: SHEET,
  center: CENTER,
  responsive: cx(SHEET, "lg:m-auto lg:w-[calc(100%-32px)] lg:rounded-b-card lg:max-h-[calc(100dvh-32px)]"),
};

export function Dialog({
  open,
  onClose,
  title,
  children,
  layout = "responsive",
  width = 520,
  closeLabel = "닫기",
  compact = false,
  handle = false,
  sheetInset = false,
  tight = false,
  closeButton = true,
  closeDisabled = false,
  scrollArea = false,
  initialFocus = "dialog",
  fallbackFocus,
  id,
  className,
}: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const returnFocus = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  const fallbackFocusRef = useRef(fallbackFocus);
  // Content is mounted from the first open render until a closing dialog has finished its exit
  // transition (TOP 5 sheet slides down with the same list and scroll position); dialogs
  // without an exit transition drop it right away.
  const [shown, setShown] = useState(open);
  if (open && !shown) setShown(true);

  useEffect(() => {
    onCloseRef.current = onClose;
    fallbackFocusRef.current = fallbackFocus;
  }, [onClose, fallbackFocus]);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      returnFocus.current = document.activeElement as HTMLElement | null;
      dialog.showModal();
      // Default: start on the dialog itself so no control shows a focus ring until the user tabs.
      const close = initialFocus === "close" ? dialog.querySelector<HTMLElement>("[data-dialog-close]") : null;
      (close ?? dialog).focus();
      document.documentElement.style.overflow = "hidden";
    } else if (!open && dialog.open) {
      dialog.close();
      const exit = Math.max(0, ...getComputedStyle(dialog).transitionDuration.split(",").map(parseFloat)) * 1000;
      const timer = window.setTimeout(() => setShown(false), exit);
      return () => window.clearTimeout(timer);
    }
  }, [open, initialFocus]);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const handleClose = () => {
      // A queued close event can arrive after the dialog has reopened.
      if (dialog.open) return;
      if (!document.querySelector("dialog:modal")) {
        document.documentElement.style.overflow = "";
        const opener = returnFocus.current;
        (opener && !opener.isConnected ? fallbackFocusRef.current?.() : opener)?.focus?.();
      }
      returnFocus.current = null;
    };
    // Escape fires "cancel": let the parent own the open state.
    const handleCancel = (event: Event) => {
      event.preventDefault();
      onCloseRef.current();
    };
    dialog.addEventListener("close", handleClose);
    dialog.addEventListener("cancel", handleCancel);
    return () => {
      dialog.removeEventListener("close", handleClose);
      dialog.removeEventListener("cancel", handleCancel);
      if (dialog.open) dialog.close();
      if (!document.querySelector("dialog:modal")) document.documentElement.style.overflow = "";
    };
  }, []);

  return (
    <dialog
      ref={ref}
      id={id}
      // Not interactive while it animates out.
      inert={!open}
      tabIndex={-1}
      aria-labelledby={titleId}
      style={{ "--kt-dialog-width": `${width}px` } as CSSProperties}
      className={cx(
        "overscroll-contain rounded-card border border-line bg-surface p-0 text-fg outline-none",
        // The compact sheet never scrolls as a whole: a flex <dialog> reports extra scroll
        // height even when its content fits, so its body scrolls inside instead.
        compact || scrollArea ? "overflow-clip" : "overflow-y-auto",
        scrollArea && "open:flex open:flex-col",
        // A short screen (200% zoom, landscape phone) leaves no room for the fixed rows: the
        // whole dialog scrolls instead so the list and the buttons stay reachable (Codex N6).
        scrollArea && "[@media(max-height:500px)]:open:block [@media(max-height:500px)]:overflow-y-auto",
        "backdrop:bg-overlay lg:max-w-(--kt-dialog-width)",
        // The dim closes it: show that with the pointer, like the TOP 5 panel's dim (desktop
        // review 2026-11-24). Not while closing is blocked (a request still running).
        !closeDisabled && "backdrop:cursor-pointer",
        layout === "center" && "max-w-(--kt-dialog-width)",
        // Sheet height: 85% of the screen; the compact sheet stops at the bottom of the sticky
        // header + TOP 5 strip instead (Figma 128:4408).
        layout !== "center" &&
          (compact ? "open:flex open:flex-col max-h-[calc(100dvh-var(--kt-header-height))]" : "max-h-[85dvh]"),
        LAYOUTS[layout],
        className,
      )}
      onClick={(event) => {
        // A click on the backdrop targets the <dialog> element itself.
        if (event.target === event.currentTarget) onClose();
      }}
    >
      {shown && (
        <div
          className={cx(
            "flex flex-col",
            compact ? "min-h-0 gap-3 overflow-y-auto p-4" : handle ? "gap-3 p-4 lg:gap-4 lg:p-6" : sheetInset ? "gap-4 px-4 py-6 lg:p-6" : tight ? "gap-3.5 px-4 pt-4 pb-5 lg:p-5" : "gap-4 p-6",
            scrollArea && "min-h-0 flex-1",
          )}
        >
          {(compact || (handle && layout !== "center")) && (
            <span
              aria-hidden
              className={cx(
                "mx-auto h-1 w-8 shrink-0 rounded-full bg-line-strong",
                !compact && layout === "responsive" && "lg:hidden",
              )}
            />
          )}
          <div className="flex items-center gap-2">
            <h2 id={titleId} className={cx("min-w-0 flex-1 font-bold", compact ? "text-lead" : tight ? "text-subtitle" : "text-title")}>
              {title}
            </h2>
            {closeButton && (
              <IconButton
                icon="x"
                label={closeLabel}
                onClick={onClose}
                disabled={closeDisabled}
                className="disabled:cursor-not-allowed disabled:opacity-35 disabled:hover:bg-transparent"
                data-dialog-close
              />
            )}
          </div>
          {children}
        </div>
      )}
    </dialog>
  );
}

/** Bottom sheet (mobile TOP 5 list, mobile menu). */
export function BottomSheet(props: Omit<DialogProps, "layout">) {
  return <Dialog {...props} layout="sheet" />;
}
