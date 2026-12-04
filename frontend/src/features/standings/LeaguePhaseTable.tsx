"use client";

import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { DataState, StateMessage } from "@/components/ui/DataState";
import { ListSkeleton } from "@/features/schedule/ScheduleSection";
import { isApiError } from "@/lib/api/errors";
import { dataStatus, tableBands } from "./model";
import { standingsQuery } from "./queries";
import { BandLegend, BasisNote, StandingsGrid } from "./StandingsTable";
import { useCompetitionLabel } from "./useCompetitionLabel";
import { ScrollHint } from "@/components/common/ScrollHint";

/**
 * UEFA league phase (LEAG-002 rule 6; Figma 61:1653 PC / 61:2355 mobile): all 36 teams in the
 * provider's order with the league tables' columns (경기·승·무·패·득실 added 2026-12-04,
 * 사용자 결정). Each row's band is a left border — 1–8 to the round of 16, 9–24 the play-offs,
 * 25–36 out — named once in the legend and in the row's accessible name. While league-phase
 * matches remain the bands are zones ("현재 순위 기준"); once every league-phase match is over
 * they are results ("확정 결과"). Recent matches are league-phase matches of the season only
 * (rule 4).
 */
export function LeaguePhaseTable({ league, season }: { league: number; season: number | null }) {
  const table = useQuery(standingsQuery(league, season));
  const label = useCompetitionLabel();
  const data = table.data?.data;
  const name = label(league);
  const rows = data?.groups.flatMap((g) => g.rows) ?? [];
  const unconfirmed = rows.some((r) => r.team.detailAvailable === null);
  const notices = [
    (table.data?.meta.refreshFailed || table.isError) &&
      "최신 순위로 갱신하지 못해 마지막으로 확인한 순위를 표시합니다.",
    unconfirmed && "현재 소속을 확인하지 못한 팀은 팀 링크를 잠시 보류합니다.",
  ].filter(Boolean);
  const emptyTitle = "리그 페이즈 순위가 아직 없습니다";
  const bands = tableBands(league, rows.length, data?.complete ?? false);

  return (
    <section aria-labelledby="league-phase-title" className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-col gap-1">
        <h2 id="league-phase-title" className="text-subtitle font-bold">
          {name} 리그 페이즈 순위
        </h2>
        {data && rows.length > 0 && <BasisNote complete={data.complete} />}
      </div>
      <DataState
        status={dataStatus(table, rows.length === 0, notices.length > 0)}
        loadingFallback={<ListSkeleton />}
        error={table.error}
        onRetry={isApiError(table.error) && table.error.status === 404 ? undefined : () => table.refetch()}
        emptyTitle={emptyTitle}
        partialNotice={notices.join(" ")}
        partialAction={
          unconfirmed || table.isError ? (
            <Button className="min-h-9" onClick={() => table.refetch()}>
              다시 확인
            </Button>
          ) : undefined
        }
      >
        {rows.length === 0 ? (
          <StateMessage title={emptyTitle} />
        ) : (
          <div className="flex flex-col gap-3">
            <ScrollHint fitsFrom="md" />
            <StandingsGrid rows={rows} bands={bands} caption={`${name} 리그 페이즈 순위`} />
            <BandLegend bands={bands} />
          </div>
        )}
      </DataState>
    </section>
  );
}
