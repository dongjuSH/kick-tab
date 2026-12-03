"use client";

import { useQuery, type QueryKey, type UseQueryOptions } from "@tanstack/react-query";
import { useDeferredValue, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { StateMessage } from "@/components/ui/DataState";
import { Icon } from "@/components/ui/Icon";
import { Skeleton } from "@/components/ui/Skeleton";
import { cx } from "@/components/ui/cx";

/** Words shown by one search (team search, '이미지 출처' player search). */
export interface SearchWords {
  /** Hidden label when no visible label/description is shown. */
  srLabel: string;
  placeholder: string;
  busy: string;
  errorTitle: string;
  noMatch: string;
  choose: string;
  listLabel: string;
}

/**
 * Search field with autocomplete (Figma 225:1086 field, 57:58 candidates, 225:2374 no match),
 * shared by the team search and the '이미지 출처' player search so both look and behave alike:
 * label → help 4px → field 8px, magnifier, small ×, candidates under the field (↑ ↓ Enter,
 * Escape). Picking a candidate hands it to `onSelect`; clearing the text clears it. Enter
 * without a highlighted candidate hands the typed words to `onSubmitText` when given.
 */
export function SearchCombobox<T, K extends QueryKey = QueryKey>({
  words,
  query: makeQuery,
  itemKey,
  itemText,
  renderItem,
  selected,
  onSelect,
  label,
  description,
  candidates,
  defaultText,
  onSubmitText,
}: {
  words: SearchWords;
  /** Candidates for the typed words (enabled only while the list is open). */
  query: (q: string) => UseQueryOptions<T[], Error, T[], K>;
  itemKey: (item: T) => string | number;
  /** The text put in the field when an item is picked. */
  itemText: (item: T) => string;
  renderItem: (item: T) => ReactNode;
  selected: T | null;
  /** A picked candidate, or null when the search is cleared (× or deleting the text). */
  onSelect: (item: T | null) => void;
  /** Visible label over the field (shown with `description`). */
  label?: string;
  description?: string;
  candidates?: (item: T) => boolean;
  /** The text search in effect when nothing is selected (URL `q`). */
  defaultText?: string;
  onSubmitText?: (text: string) => void;
}) {
  const [text, setText] = useState(selected ? itemText(selected) : (defaultText ?? ""));
  // Something to clear: a picked item or a text search in effect.
  const searching = selected !== null || Boolean(defaultText);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const query = useDeferredValue(text.trim());
  const search = useQuery({ ...makeQuery(query), enabled: open && query.length > 0 });
  const results = (search.data ?? []).filter((item) => candidates?.(item) ?? true);

  // Follow outside changes (reset, favourite button, URL) without fighting the user's typing.
  const selectedKey = selected ? `item:${itemKey(selected)}` : `text:${defaultText ?? ""}`;
  const [syncedKey, setSyncedKey] = useState(selectedKey);
  if (syncedKey !== selectedKey) {
    setSyncedKey(selectedKey);
    setText(selected ? itemText(selected) : (defaultText ?? ""));
    setOpen(false);
  }

  useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent) => {
      if (!boxRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [open]);

  const pick = (item: T) => {
    onSelect(item);
    setText(itemText(item));
    setOpen(false);
  };

  const clear = () => {
    setText("");
    setOpen(false);
    if (searching) onSelect(null);
    inputRef.current?.focus();
  };

  const showList = open && query.length > 0;
  const optionId = (index: number) => `${listId}-option-${index}`;

  return (
    <div ref={boxRef} className="relative">
      {/* Label, help and field read as one group (Figma 49:57 '팀 일정 검색', 2026-11-24): label
          → help 4px, help → field 8px. */}
      {description && (
        <div className="mb-2 flex flex-col gap-1">
          <label htmlFor={`${listId}-input`} className="text-body font-bold">{label}</label>
          <p id={`${listId}-help`} className="text-small text-fg-secondary">{description}</p>
        </div>
      )}
      <div className="relative flex items-center">
        <SearchGlyph />
        <label className="flex min-h-11 min-w-0 flex-1 items-center">
          {!description && <span className="sr-only">{words.srLabel}</span>}
          <input
            ref={inputRef}
            id={`${listId}-input`}
            type="search"
            role="combobox"
            aria-expanded={showList}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-describedby={description ? `${listId}-help` : undefined}
            aria-activedescendant={showList && results.length ? optionId(active) : undefined}
            autoComplete="off"
            placeholder={words.placeholder}
            maxLength={40}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              // Deleting the whole search term ends the selection (policy 2026-11-02).
              if (!event.target.value.trim() && searching) onSelect(null);
              setActive(0);
              setOpen(true);
            }}
            onFocus={() => text.trim() && !selected && setOpen(true)}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                setOpen(false);
              } else if (event.key === "ArrowDown" && results.length) {
                event.preventDefault();
                setOpen(true);
                setActive((i) => (i + 1) % results.length);
              } else if (event.key === "ArrowUp" && results.length) {
                event.preventDefault();
                setActive((i) => (i - 1 + results.length) % results.length);
              } else if (event.key === "Enter" && showList && results[active]) {
                event.preventDefault();
                pick(results[active]);
              } else if (event.key === "Enter" && onSubmitText) {
                event.preventDefault();
                setOpen(false);
                // The picked item's own name is that pick, not a word search ('렌' would
                // widen Rennes to every team whose name contains it, Codex 지적 1).
                if (!(selected && text.trim() === itemText(selected))) onSubmitText(text.trim());
              }
            }}
            className="h-12 w-full rounded-control border border-line-strong bg-surface pl-[39px] pr-11 text-body text-fg placeholder:text-fg-muted [&::-webkit-search-cancel-button]:hidden"
          />
        </label>
        {text && (
          // 44px target; the hover fill stays a circle around the icon so it never covers the
          // typed text or the field border.
          <button
            type="button"
            aria-label="검색어 지우기"
            onClick={clear}
            className="group absolute right-0 inline-flex size-11 items-center justify-center rounded-control"
          >
            <span className="inline-flex size-[30px] items-center justify-center rounded-full group-hover:bg-subtle">
              <Icon name="x" size={16} />
            </span>
          </button>
        )}
      </div>

      {showList && (
        <div className="absolute inset-x-0 top-full z-20 mt-1 rounded-control border border-line bg-surface p-3 shadow-lg">
          {search.isPending ? (
            <div className="flex flex-col gap-2" aria-busy>
              <Skeleton className="h-6 w-2/3" />
              <Skeleton className="h-6 w-1/2" />
              <span className="sr-only">{words.busy}</span>
            </div>
          ) : search.isError ? (
            <StateMessage tone="error" title={words.errorTitle} description="잠시 후 다시 시도해 주세요." className="p-2" />
          ) : results.length === 0 ? (
            <p role="status" className="rounded-control bg-canvas px-3 py-2 text-label text-fg-secondary">
              {words.noMatch}
            </p>
          ) : (
            <>
              {results.length > 1 && <p className="mb-2 text-small text-fg-muted">{words.choose}</p>}
              <ul id={listId} role="listbox" aria-label={words.listLabel} className="flex flex-col">
                {results.map((item, index) => (
                  <li
                    key={itemKey(item)}
                    id={optionId(index)}
                    role="option"
                    aria-selected={index === active}
                    onPointerDown={(event) => event.preventDefault()}
                    onClick={() => pick(item)}
                    onMouseEnter={() => setActive(index)}
                    className={cx(
                      "flex min-h-11 cursor-pointer items-center gap-3 rounded-control px-2",
                      index === active && "bg-subtle",
                    )}
                  >
                    {renderItem(item)}
                    <Icon name="chevron-right" />
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** Magnifier drawn inline at its display size, so the stroke stays crisp (no image scaling). */
function SearchGlyph() {
  return (
    <svg
      aria-hidden
      width="19"
      height="19"
      viewBox="0 0 18 18"
      fill="none"
      className="pointer-events-none absolute left-3 text-fg-muted"
    >
      <circle cx="8" cy="8" r="5.5" stroke="currentColor" strokeWidth="1.75" />
      <path d="m12.25 12.25 3.5 3.5" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
    </svg>
  );
}
