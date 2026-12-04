import type { ReactNode } from "react";
import { cx } from "@/components/ui/cx";

/**
 * The one line above a table that scrolls sideways on phones and tablets (below lg, or md for a table that fits a tablet): the same
 * arrow, wording, size and colour everywhere (2026-12-04 사용자 검수). `extra` adds what else
 * the table allows ("열 제목을 눌러 정렬"); `fitsFrom`: the width from which the table fits and the
 * line is not shown.
 */
export function ScrollHint({ extra, fitsFrom = "lg" }: { extra?: ReactNode; fitsFrom?: "md" | "lg" }) {
  return (
    <p className={cx("text-small text-fg-muted", fitsFrom === "md" ? "md:hidden" : "lg:hidden")}>
      <span aria-hidden>↔ </span>좌우로 밀어 전체 기록 보기
      {extra && <> · {extra}</>}
    </p>
  );
}
