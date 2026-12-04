"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import { cx } from "@/components/ui/cx";

/**
 * The one line above a table that scrolls sideways: the same arrow, wording, size and colour
 * everywhere (2026-12-04 사용자 검수). It is shown only while a table next to it (an element
 * marked `data-scroll-x` in the same parent) is actually wider than its box — the column it
 * sits in, not the screen, decides (1024px puts a side column beside the squad). Before it
 * is measured, phones and tablets below lg show it. `extra` adds what else the table allows
 * ("열 제목을 눌러 정렬").
 */
export function ScrollHint({ extra }: { extra?: ReactNode }) {
  const ref = useRef<HTMLParagraphElement>(null);
  const [overflow, setOverflow] = useState<boolean | null>(null);

  useEffect(() => {
    const scope = ref.current?.parentElement;
    if (!scope) return;
    const check = () =>
      setOverflow(
        Array.from(scope.querySelectorAll<HTMLElement>("[data-scroll-x]")).some(
          (box) => box.scrollWidth > box.clientWidth + 1,
        ),
      );
    check();
    const observer = new ResizeObserver(check);
    observer.observe(scope);
    scope.querySelectorAll("[data-scroll-x]").forEach((box) => {
      observer.observe(box);
      if (box.firstElementChild) observer.observe(box.firstElementChild);
    });
    return () => observer.disconnect();
  }, []);

  return (
    <p
      ref={ref}
      className={cx("text-small text-fg-muted", overflow === null ? "lg:hidden" : !overflow && "hidden")}
    >
      <span aria-hidden>↔ </span>좌우로 밀어 전체 기록 보기
      {extra && <> · {extra}</>}
    </p>
  );
}
