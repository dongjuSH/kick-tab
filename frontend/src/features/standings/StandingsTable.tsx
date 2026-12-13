"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { RecentForm, formItem } from "@/components/common/RecentForm";
import { TeamCrest } from "@/components/common/TeamCrest";
import { Button } from "@/components/ui/Button";
import { DataState, StateMessage } from "@/components/ui/DataState";
import { cx } from "@/components/ui/cx";
import { ListSkeleton } from "@/features/schedule/ScheduleSection";
import { isApiError } from "@/lib/api/errors";
import type { TableRow } from "@/lib/api/types";
import { teamName } from "@/lib/format/match";
import { type Band, bandOf, dataStatus, numberText, rangeText, signed, tableBands } from "./model";
import { standingsQuery } from "./queries";
import { useCompetitionLabel } from "./useCompetitionLabel";
import { ScrollHint } from "@/components/common/ScrollHint";

/**
 * Column orders (Figma 53:1353 PC / 53:2047 mobile): PC 순위·팀·경기·승·무·패·득실·승점·
 * 최근 5경기; mobile 순위·팀·승점·최근 5경기·경기·승·무·패·득실 in a sideways-scrolling table.
 * Cells stay in the PC order in the DOM (read order) and `order-*` moves them on phones.
 */
const GRID =
  // Phones: the team is 128 (Figma 53:2047 108) so six-syllable words such as 프랑크푸르트
  // stay whole and 아인트라흐트 프랑크푸르트 fits the two-line clamp (Codex, 2026-12-13).
  "grid items-center grid-cols-[36px_128px_44px_148px_40px_36px_36px_36px_48px] " +
  // Tablets (768px+): the same order without sideways scrolling; the team takes the rest.
  "md:grid-cols-[40px_minmax(0,1fr)_48px_148px_44px_40px_40px_40px_52px] " +
  // 1024px: numbers 38 (Figma 44) so the longest names (아우크스부르크 103px) stay whole
  // and two-word names keep one word a line (Codex N2, 2026-12-13).
  "lg:grid-cols-[44px_minmax(0,1fr)_repeat(6,38px)_160px] " +
  "xl:grid-cols-[44px_minmax(0,1fr)_repeat(6,56px)_160px]";
const ORDER = {
  played: "order-5 lg:order-none",
  win: "order-6 lg:order-none",
  draw: "order-7 lg:order-none",
  lose: "order-8 lg:order-none",
  diff: "order-9 lg:order-none",
  points: "order-3 lg:order-none",
  recent: "order-4 lg:order-none",
};
const HEAD_BASE = "whitespace-nowrap px-1.5 py-2.5 text-small font-medium text-fg-secondary";
const CELL_BASE = "px-1.5 text-body tabular-nums";
const HEAD = `${HEAD_BASE} lg:px-2.5`;
const CELL = `${CELL_BASE} lg:px-2.5`;
// The team column keeps Figma 842:27886's 8px sides at 1024px (Codex N2, 2026-12-13).
const HEAD_TEAM = `${HEAD_BASE} lg:px-2 xl:px-2.5`;
const CELL_TEAM = `${CELL_BASE} min-w-0 lg:px-2 xl:px-2.5`;
// The numbers (경기·승·무·패·득실·승점) sit centred in equal columns (2026-12-03 사용자 결정),
// narrower at 1024px so team names keep their room.
const HEAD_NUM = "whitespace-nowrap px-0.5 py-2.5 text-center text-small font-medium text-fg-secondary";
const CELL_NUM = "px-0.5 text-center text-body tabular-nums";

/** Left border of a row and its legend bar by band (Figma 53:1353 · 61:1653, `--kt-band-*`). */
const BAND_BORDER: Record<Band["tone"], string> = {
  direct: "border-l-band-direct",
  playoff: "border-l-band-playoff",
  out: "border-l-band-out",
  relegation: "border-l-band-relegation",
};
const BAND_BAR: Record<Band["tone"], string> = {
  direct: "bg-band-direct",
  playoff: "bg-band-playoff",
  out: "bg-band-out",
  relegation: "bg-band-relegation",
};

/** Row frame: a 3px left border, coloured only inside a band. */
export function bandRowClass(band: Band | null): string {
  return cx("border-l-[3px]", band ? BAND_BORDER[band.tone] : "border-l-transparent");
}

/**
 * The bands named once under a table (LEAG-002 rules 5·6): "18–20위 · 강등권". Colour is never
 * the only cue — each row also carries its band in its accessible name.
 */
export function BandLegend({ bands }: { bands: readonly Band[] }) {
  if (bands.length === 0) return null;
  return (
    <ul aria-label="순위 구간" className="flex flex-wrap gap-x-4 gap-y-1 text-caption text-fg-secondary">
      {bands.map((band) => (
        <li key={band.key} className="flex items-center gap-1.5">
          <span aria-hidden className={cx("h-3 w-[3px] rounded-full", BAND_BAR[band.tone])} />
          {rangeText(band)} · {band.label}
        </li>
      ))}
    </ul>
  );
}

/** "현재 순위 기준" while matches remain, "확정 결과" once the table is complete. */
export function BasisNote({ complete }: { complete: boolean }) {
  return <p className="text-small text-fg-secondary">{complete ? "확정 결과" : "현재 순위 기준"}</p>;
}

/**
 * League table of one season (LEAG-002; Figma 53:1353 / 53:2047, states 57:599). Rows are the
 * provider's order and values. Relegation bands come from the row's position (`tableBands`,
 * rule 5): a left border on the row, named once in the legend and in the row's accessible
 * name — a zone while the season runs, the result once it is over. They are separate from
 * "팀 상세 미제공" (the current allow set). An unknown membership never hides a band; its link
 * waits until it is confirmed.
 */
export function StandingsTable({ league, season }: { league: number; season: number | null }) {
  const table = useQuery(standingsQuery(league, season));
  const label = useCompetitionLabel();
  const data = table.data?.data;
  const heading = `${label(league)} 순위`;
  const rows = data?.groups.flatMap((g) => g.rows) ?? [];
  const unconfirmed = rows.some((r) => r.team.detailAvailable === null);
  const notices = [
    (table.data?.meta.refreshFailed || table.isError) &&
      "최신 순위로 갱신하지 못해 마지막으로 확인한 순위를 표시합니다.",
    unconfirmed && "현재 소속을 확인하지 못한 팀은 팀 링크를 잠시 보류합니다.",
  ].filter(Boolean);
  const emptyTitle = "순위 데이터가 아직 없습니다";
  const emptyDescription = "이 시즌의 리그 순위가 제공되면 표시합니다.";
  const pastTeams = rows.some((r) => r.team.detailAvailable === false);

  return (
    <section aria-labelledby="standings-table-title" className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-col gap-1">
        <h2 id="standings-table-title" className="text-subtitle font-bold">
          {heading}
        </h2>
        {data && rows.length > 0 && <BasisNote complete={data.complete} />}
      </div>
      <DataState
        status={dataStatus(table, rows.length === 0, notices.length > 0)}
        loadingFallback={<ListSkeleton />}
        error={table.error}
        // 404 = an unsupported league or season: asking again cannot help.
        onRetry={isApiError(table.error) && table.error.status === 404 ? undefined : () => table.refetch()}
        emptyTitle={emptyTitle}
        emptyDescription={emptyDescription}
        partialNotice={notices.join(" ")}
        // Figma 57:599 membership-error: the stored table stays; asking again re-reads the
        // current allow set with it. A server-side refresh failure is not helped by a click.
        partialAction={
          unconfirmed || table.isError ? (
            <Button className="min-h-9" onClick={() => table.refetch()}>
              다시 확인
            </Button>
          ) : undefined
        }
      >
        {rows.length === 0 || !data ? (
          // The last confirmed table had no rows and a later refresh failed (partial).
          <StateMessage title={emptyTitle} description={emptyDescription} />
        ) : (
          <div className="flex flex-col gap-3">
            <ScrollHint />
            {data.groups.map((group) => {
              const bands = tableBands(league, group.rows.length, data.complete);
              return (
                <div key={group.name} className="flex flex-col gap-2">
                  {data.groups.length > 1 && <h3 className="text-label font-bold text-fg">{group.name}</h3>}
                  <StandingsGrid rows={group.rows} bands={bands} caption={`${heading} ${group.name}`} />
                  <BandLegend bands={bands} />
                </div>
              );
            })}
            {pastTeams && (
              <p className="rounded-control bg-subtle px-3 py-2.5 text-small text-fg-secondary">
                강등·승강 플레이오프 표시와 현재 팀 상세 제공 여부는 별개입니다. 현재 상세 미제공 팀도 과거
                경기 결과를 볼 수 있습니다.
              </p>
            )}
          </div>
        )}
      </DataState>
    </section>
  );
}

/** The standings grid shared by league tables and the UEFA league phase (same columns). */
export function StandingsGrid({ rows, bands, caption }: { rows: readonly TableRow[]; bands: readonly Band[]; caption: string }) {
  return (
    // Phones scroll the table sideways inside the area (guide §6.6); the page never scrolls.
    <div data-scroll-x className="-mx-4 overflow-x-auto px-4 md:mx-0 md:px-0" tabIndex={0} aria-label={`${caption} 표`}>
      <div role="table" aria-label={caption} className="min-w-[552px] md:min-w-0">
        <div role="rowgroup">
          <div role="row" className={cx(GRID, bandRowClass(null), "rounded-control bg-subtle")}>
            <span role="columnheader" className={HEAD}>순위</span>
            <span role="columnheader" className={HEAD_TEAM}>팀</span>
            <span role="columnheader" className={cx(HEAD_NUM, ORDER.played)}>경기</span>
            <span role="columnheader" className={cx(HEAD_NUM, ORDER.win)}>승</span>
            <span role="columnheader" className={cx(HEAD_NUM, ORDER.draw)}>무</span>
            <span role="columnheader" className={cx(HEAD_NUM, ORDER.lose)}>패</span>
            <span role="columnheader" className={cx(HEAD_NUM, ORDER.diff)}>득실</span>
            <span role="columnheader" className={cx(HEAD_NUM, ORDER.points)}>승점</span>
            <span role="columnheader" className={cx(HEAD, ORDER.recent)}>최근 5경기</span>
          </div>
        </div>
        <div role="rowgroup">
          {rows.map((row) => {
            const band = bandOf(bands, row.rank);
            return (
              <div key={row.team.id} role="row" className={cx(GRID, bandRowClass(band), "min-h-[46px] border-b border-b-line py-1.5")}>
                <span role="cell" className={CELL}>
                  {row.rank}
                  {band && <span className="sr-only">, {band.label}</span>}
                </span>
                <span role="rowheader" className={CELL_TEAM}>
                  <TeamCell row={row} />
                </span>
                <span role="cell" className={cx(CELL_NUM, ORDER.played)}>{numberText(row.played)}</span>
                <span role="cell" className={cx(CELL_NUM, ORDER.win)}>{numberText(row.win)}</span>
                <span role="cell" className={cx(CELL_NUM, ORDER.draw)}>{numberText(row.draw)}</span>
                <span role="cell" className={cx(CELL_NUM, ORDER.lose)}>{numberText(row.lose)}</span>
                <span role="cell" className={cx(CELL_NUM, ORDER.diff)}>{signed(row.goalsDiff)}</span>
                <span role="cell" className={cx(CELL_NUM, ORDER.points, "font-bold")}>{numberText(row.points)}</span>
                <span role="cell" className={cx(CELL, ORDER.recent)}>
                  <RecentForm matches={row.recent.map(formItem)} teamName={teamName(row.team)} />
                </span>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

/** Crest, name (a link only for a current team) and "팀 상세 미제공" (Figma 449:6462). */
export function TeamCell({ row }: { row: TableRow }) {
  const name = teamName(row.team);
  return (
    <span className="flex min-w-0 items-center gap-2">
      <TeamCrest src={row.team.crestUrl} name={name} size={20} />
      {/* The name never runs past its column (Codex 1차 지적 3, 1024px): the column takes the
          rest of the cell and the name is capped at its width before clamping or truncating. */}
      <span className="flex min-w-0 flex-1 flex-col items-start gap-0.5">
        {row.team.detailAvailable === true ? (
          <Link
            href={`/teams/${row.team.id}`}
            prefetch={false}
            className="line-clamp-2 max-w-full font-bold break-keep text-fg [overflow-wrap:anywhere] hover:text-action hover:underline xl:truncate"
          >
            {name}
          </Link>
        ) : (
          <span className="line-clamp-2 max-w-full font-bold break-keep text-fg [overflow-wrap:anywhere] xl:truncate">{name}</span>
        )}
        {row.team.detailAvailable === false && <span className="text-caption text-fg-muted">팀 상세 미제공</span>}
      </span>
    </span>
  );
}
