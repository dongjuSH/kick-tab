import { cx } from "./cx";

/**
 * Line icons drawn inline (2026-12-03). They used to be Figma-exported files shown with
 * <img>: centred at a half pixel (e.g. the empty-state magnifier at x 300.5) the browser
 * resampled the bitmap and the icon looked smeared, the exports had mismatched stroke widths
 * (1.25–3) and `preserveAspectRatio="none"` stretched them in a non-square box. Inline paths
 * are drawn at the final position, share one 24-unit grid with a 2-unit stroke (1.33px at
 * 16px, 1.5px at 18px, 2px at 24px) and take their colour from the text colour.
 */
export type IconName =
  | "chevron-down"
  | "chevron-left"
  | "chevron-right"
  | "chevrons-left"
  | "chevrons-right"
  | "menu"
  | "x"
  | "search"
  | "info"
  | "sun"
  | "moon"
  | "calendar";

const PATHS: Record<IconName, string> = {
  "chevron-down": "M6 9l6 6 6-6",
  "chevron-left": "M15 18l-6-6 6-6",
  "chevron-right": "M9 18l6-6-6-6",
  "chevrons-left": "M11 17l-5-5 5-5M18 17l-5-5 5-5",
  "chevrons-right": "M6 17l5-5-5-5M13 17l5-5-5-5",
  menu: "M4 6h16M4 12h16M4 18h16",
  x: "M18 6L6 18M6 6l12 12",
  search: "M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0ZM20 20l-4.05-4.05",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 16v-4M12 8h.01",
  // Theme button (Figma 834:8384 / 834:8388, drawn on a 20 grid; same shapes at 24).
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41",
  moon: "M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z",
  // Calendar open button (Figma 834:22492, drawn on an 18 grid; same shapes at 24).
  calendar: "M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM16 2v4M8 2v4M3 10h18",
};

// Sizes and colours of the Figma icons they replace.
const NATURAL_SIZE: Record<IconName, number> = {
  "chevron-down": 16,
  "chevron-left": 18,
  "chevron-right": 18,
  "chevrons-left": 18,
  "chevrons-right": 18,
  menu: 18,
  x: 18,
  search: 24,
  info: 24,
  sun: 20,
  moon: 20,
  calendar: 18,
};

const COLOR: Partial<Record<IconName, string>> = {
  search: "text-fg-muted",
  info: "text-error",
};

interface IconProps {
  name: IconName;
  size?: number;
  className?: string;
}

/** Decorative icon. Give the surrounding button an aria-label when it has no text. */
export function Icon({ name, size = NATURAL_SIZE[name], className }: IconProps) {
  return (
    <svg
      aria-hidden
      focusable="false"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={cx("shrink-0", COLOR[name] ?? "text-fg-secondary", className)}
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
