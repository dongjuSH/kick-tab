"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { flushSync } from "react-dom";
import { IconButton } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Icon } from "@/components/ui/Icon";
import { cx } from "@/components/ui/cx";
import { parseIsoDate } from "@/lib/format/kst";
import { DESKTOP_QUERY, useMediaQuery } from "@/lib/hooks/useMediaQuery";
import type { DateAvailability } from "./DateBar";
import { addDays, addMonths, calendarStart, clampDate, monthKey, monthWeeks } from "./calendar";

const NOTE = "점이 있는 날만 고를 수 있습니다. 지난 경기는 최근 3개 경기일까지, 앞으로의 경기는 시즌 끝까지 표시합니다.";
const WEEKDAYS = ["일", "월", "화", "수", "목", "금", "토"];
const STATUS = { unknown: "확인 필요", partial: "일부 확인" } as const;
const REASON = {
  loading: "경기일을 불러오는 중이라 달력을 아직 열 수 없습니다.",
  failed: "경기일을 불러오지 못해 달력을 열 수 없습니다. 잠시 후 다시 시도해 주세요.",
} as const;

export type CalendarState = "ready" | "loading" | "failed";

/**
 * Match-day calendar (post-launch ⑤, Figma `KickTab/Match Calendar` 835:8729, open button
 * 834:22491, PC 835:22626 / mobile 835:23093). The same dates as the date bar: the display
 * period's match days under the current competition filter are the only ones with a dot and the
 * only ones that can be picked; the months run from the period's first to its last month.
 * PC (1024px and up): a popover under the button, right edges aligned. Narrower: a bottom sheet
 * (`Dialog`). Picking a day closes it and hands the day to the date view; focus goes back to the
 * button. While the period cannot be read the button stays (not usable) and says why.
 */
export function MatchCalendar({
  periodDates,
  dates,
  availability,
  selected,
  today,
  state,
  onPick,
}: {
  /** Every date of the display period (month range). */
  periodDates: readonly string[];
  /** The dates that can be picked (the date bar's dates). */
  dates: readonly string[];
  availability: ReadonlyMap<string, DateAvailability>;
  selected: string | null;
  today: string;
  state: CalendarState;
  onPick: (date: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const desktop = useMediaQuery(DESKTOP_QUERY);
  const button = useRef<HTMLButtonElement>(null);
  const popover = useRef<HTMLDivElement>(null);
  const reasonId = useId();
  const usable = state === "ready" && periodDates.length > 0;
  const shown = open && usable;

  // A failed refresh while it is open closes it (the button then says why).
  if (open && !usable) setOpen(false);

  // However it closed, focus that was inside it (now removed) comes back to the button instead
  // of falling to the page (Codex ⑤ N2). A close that moved focus elsewhere is left alone.
  const wasShown = useRef(false);
  useEffect(() => {
    const closed = wasShown.current && !shown;
    wasShown.current = shown;
    if (!closed) return;
    const active = document.activeElement;
    if (active === null || active === document.body) button.current?.focus();
  }, [shown]);

  const close = (restoreFocus: boolean) => {
    setOpen(false);
    if (restoreFocus && desktop) button.current?.focus();
  };
  const pick = (date: string) => {
    close(true);
    onPick(date);
  };

  // PC popover: a press outside it or focus leaving it closes it (it is not modal).
  useEffect(() => {
    if (!shown || !desktop) return;
    const outside = (target: EventTarget | null) =>
      !(target instanceof Node && (popover.current?.contains(target) || button.current?.contains(target)));
    const onPointer = (event: PointerEvent) => {
      if (outside(event.target)) setOpen(false);
    };
    const onFocus = (event: FocusEvent) => {
      if (outside(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("focusin", onFocus);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("focusin", onFocus);
    };
  }, [shown, desktop]);

  const grid = (
    <CalendarGrid
      periodDates={periodDates}
      dates={dates}
      availability={availability}
      selected={selected}
      today={today}
      onPick={pick}
      compact={desktop}
    />
  );

  return (
    <div
      className="relative shrink-0"
      // Esc closes the PC popover from inside it and from the button (focus can go back there
      // with Shift+Tab while it stays open; Codex ⑤ N1). The sheet closes itself (native dialog).
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !shown || !desktop) return;
        event.stopPropagation();
        close(true);
      }}
    >
      <button
        ref={button}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={shown}
        aria-disabled={!usable || undefined}
        aria-describedby={usable ? undefined : reasonId}
        title={usable ? undefined : REASON[state === "failed" ? "failed" : "loading"]}
        onClick={() => usable && setOpen((value) => !value)}
        className={cx(
          "inline-flex h-11 w-20 items-center gap-1.5 rounded-control border border-line bg-surface pr-3.5 pl-3 text-body font-medium",
          usable ? "text-fg hover:bg-canvas" : "cursor-not-allowed text-fg-disabled",
        )}
      >
        <Icon name="calendar" className={usable ? undefined : "text-fg-disabled"} />
        달력
      </button>
      {!usable && (
        <span id={reasonId} className="sr-only">
          {REASON[state === "failed" ? "failed" : "loading"]}
        </span>
      )}
      {desktop ? (
        shown && (
          <div
            ref={popover}
            role="dialog"
            aria-label="날짜 선택"
            className="absolute top-full right-0 z-30 mt-1 w-[328px] rounded-card border border-line-strong bg-surface p-3 shadow-[0_12px_16px_rgba(15,23,41,0.14)]"
          >
            {grid}
          </div>
        )
      ) : (
        <Dialog open={shown} onClose={() => close(false)} title="날짜 선택" layout="sheet" handle>
          {grid}
        </Dialog>
      )}
    </div>
  );
}

/**
 * Month view, Sunday first (Figma 835:8411 / 835:8567). One date is in the tab order (the
 * selected date, else today or the first match day); arrows move a day/week, Home/End to the
 * week's ends, PageUp/PageDown a month, Enter picks. Days without a match can be focused but
 * not picked (aria-disabled), so the keyboard walks the calendar like any date grid.
 */
function CalendarGrid({
  periodDates,
  dates,
  availability,
  selected,
  today,
  onPick,
  compact,
}: {
  periodDates: readonly string[];
  dates: readonly string[];
  availability: ReadonlyMap<string, DateAvailability>;
  selected: string | null;
  today: string;
  onPick: (date: string) => void;
  compact: boolean;
}) {
  const min = periodDates[0];
  const max = periodDates[periodDates.length - 1];
  const pickable = new Set(dates);
  const [cursor, setCursor] = useState(() => calendarStart(min, max, selected, today, dates));
  const [month, setMonth] = useState(() => monthKey(cursor));
  const table = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const focusDate = (date: string) =>
    table.current?.querySelector<HTMLElement>(`[data-date="${date}"]`)?.focus();

  // Open on the start date, after the sheet has focused itself (mount only: the start date is
  // the cursor's first value).
  const [start] = useState(cursor);
  useEffect(() => {
    const frame = requestAnimationFrame(() => focusDate(start));
    return () => cancelAnimationFrame(frame);
  }, [start]);

  const firstMonth = monthKey(min);
  const lastMonth = monthKey(max);
  const goMonth = (delta: 1 | -1) => {
    const next = addMonths(`${month}-01`, delta).slice(0, 7);
    if (next < firstMonth || next > lastMonth) return;
    setMonth(next);
    // The tab stop moves into the shown month: its first match day, else its first day.
    const inMonth = dates.find((date) => date.startsWith(next));
    setCursor(clampDate(inMonth ?? `${next}-01`, min, max));
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!(event.target as HTMLElement).dataset.date) return;
    const parts = parseIsoDate(cursor)!;
    const weekday = new Date(Date.UTC(parts.year, parts.month - 1, parts.day)).getUTCDay();
    const step: Record<string, () => string> = {
      ArrowLeft: () => addDays(cursor, -1),
      ArrowRight: () => addDays(cursor, 1),
      ArrowUp: () => addDays(cursor, -7),
      ArrowDown: () => addDays(cursor, 7),
      Home: () => addDays(cursor, -weekday),
      End: () => addDays(cursor, 6 - weekday),
      PageUp: () => addMonths(cursor, -1),
      PageDown: () => addMonths(cursor, 1),
    };
    const move = step[event.key];
    if (!move) return;
    event.preventDefault();
    const next = clampDate(move(), `${firstMonth}-01`, lastDayOf(lastMonth));
    // Drawn now and focused at once: a new month replaces the focused button, and a held key's
    // next press must already land on the moved-to day.
    flushSync(() => {
      setCursor(next);
      setMonth(monthKey(next));
    });
    focusDate(next);
  };

  const label = (() => {
    const [year, mon] = month.split("-").map(Number);
    return `${year}년 ${mon}월`;
  })();
  const cell = compact ? "h-11" : "h-12";

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center">
        <IconButton
          icon="chevron-left"
          label="이전 달"
          className="disabled:opacity-40 disabled:hover:bg-transparent"
          disabled={month <= firstMonth}
          onClick={() => goMonth(-1)}
        />
        <p id={titleId} aria-live="polite" className="flex-1 text-center text-lead font-bold">
          {label}
        </p>
        <IconButton
          icon="chevron-right"
          label="다음 달"
          className="disabled:opacity-40 disabled:hover:bg-transparent"
          disabled={month >= lastMonth}
          onClick={() => goMonth(1)}
        />
      </div>
      <div ref={table} role="group" aria-labelledby={titleId} onKeyDown={onKeyDown} className="flex flex-col gap-0.5">
        <div className="grid grid-cols-7" aria-hidden>
          {WEEKDAYS.map((day) => (
            <span key={day} className="flex h-7 items-center justify-center text-caption text-fg-muted">
              {day}
            </span>
          ))}
        </div>
        {monthWeeks(month).map((week, row) => (
          <div key={row} className="grid grid-cols-7">
            {week.map((date, col) => {
              if (date === null) return <span key={col} className={cell} />;
              const parts = parseIsoDate(date)!;
              const enabled = pickable.has(date);
              const isSelected = date === selected;
              const state = availability.get(date);
              const status = state === "unknown" || state === "partial" ? STATUS[state] : null;
              // Days of the first/last month outside the period were never looked up: they are
              // not "no match" days (Codex ⑤ N3).
              const outside = date < min || date > max;
              const name = [
                `${parts.month}월 ${parts.day}일 ${parts.weekday}요일`,
                date === today ? "오늘" : null,
                enabled ? (status ?? "경기 있음") : outside ? "표시 기간 밖" : "경기 없음",
              ].filter(Boolean).join(" · ");
              return (
                <div key={date} className={cx("flex items-center justify-center", cell)}>
                  <button
                    type="button"
                    data-date={date}
                    tabIndex={date === cursor ? 0 : -1}
                    aria-label={name}
                    aria-pressed={enabled ? isSelected : undefined}
                    aria-disabled={!enabled || undefined}
                    aria-current={date === today ? "date" : undefined}
                    title={status ?? undefined}
                    onClick={() => enabled && onPick(date)}
                    onFocus={() => setCursor(date)}
                    className={cx(
                      "flex size-10 flex-col items-center justify-center gap-0.5 rounded-control text-body",
                      !enabled && "cursor-default font-normal text-fg-muted",
                      enabled && isSelected && "bg-action font-medium text-fg-inverse",
                      enabled && !isSelected && "font-medium text-fg hover:bg-subtle",
                    )}
                  >
                    <span className={cx("leading-[22px]", !enabled && "opacity-45")}>{parts.day}</span>
                    {enabled && (
                      <span aria-hidden className={cx("size-1 rounded-full", isSelected ? "bg-fg-inverse" : "bg-action")} />
                    )}
                  </button>
                </div>
              );
            })}
          </div>
        ))}
      </div>
      <p className="text-caption text-fg-muted">{NOTE}</p>
    </div>
  );
}

function lastDayOf(month: string): string {
  return addDays(addMonths(`${month}-01`, 1), -1);
}
