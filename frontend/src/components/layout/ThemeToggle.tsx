"use client";

import { Icon } from "@/components/ui/Icon";
import { cx } from "@/components/ui/cx";
import { setTheme, useTheme } from "@/lib/theme";

const LABEL = { light: "라이트", dark: "다크" } as const;

/**
 * Theme button (Figma 834:8390): one press switches light ↔ dark at once — no menu, no
 * "device setting" entry. 44px, surface fill, default border, 8px corners; a sun while light
 * and a moon while dark. The icon follows the root's data-theme through `dark:`, so the
 * server HTML already shows the right one; the accessible name says the current mode and the
 * one it switches to. Pressing keeps focus here (the element is not replaced) and leaves an
 * open menu open.
 */
export function ThemeToggle({ className }: { className?: string }) {
  const theme = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  const label = theme
    ? `화면 모드: ${LABEL[theme]}, 누르면 ${LABEL[next]} 모드로 바뀝니다`
    : "화면 모드 바꾸기";
  return (
    <button
      type="button"
      aria-label={label}
      onClick={() => setTheme(next)}
      className={cx(
        "inline-flex size-11 shrink-0 items-center justify-center rounded-control border border-line bg-surface hover:bg-subtle",
        className,
      )}
    >
      <Icon name="sun" className="dark:hidden" />
      <Icon name="moon" className="hidden dark:block" />
    </button>
  );
}
