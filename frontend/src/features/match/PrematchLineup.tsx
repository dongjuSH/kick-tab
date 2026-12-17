"use client";

import { useQuery } from "@tanstack/react-query";
import { Skeleton } from "@/components/ui/Skeleton";
import { Button } from "@/components/ui/Button";
import type { MatchInfo } from "@/lib/api/types";
import { teamName } from "@/lib/format/match";
import { prematchRefetchDelay } from "./lineup";
import { LineupState, LineupsView } from "./LineupPitch";
import { matchRecordsQuery } from "./queries";

const CARD = "flex min-w-0 flex-col gap-4 rounded-card border border-line bg-surface kt-card-pad";

/**
 * Official lineup before kickoff (04 8, Figma 838:19035 PC / 894:1154 mobile). The server
 * collects it 40/30/20/10/0 minutes before kickoff (`prematch_lineups`); this card only
 * reads the stored record, one minute after each check — the browser never asks the provider.
 * States (838:19030): waiting for the lineup, or the last check failed with nothing stored.
 */
export function PrematchLineup({ info }: { info: MatchInfo }) {
  const query = useQuery({
    ...matchRecordsQuery(info.match),
    refetchInterval: () => prematchRefetchDelay(info.match.kickoffAt, Date.now()),
    refetchIntervalInBackground: false,
    // Back on the tab after a hidden spell (timers pause): read the stored lineup at once.
    refetchOnWindowFocus: true,
  });
  const names = { home: teamName(info.match.home), away: teamName(info.match.away) };
  const block = query.data?.data.lineups;
  return (
    <section className={CARD} aria-labelledby="prematch-lineup-title">
      <h2 id="prematch-lineup-title" className="text-subtitle font-bold">공식 발표 라인업</h2>
      {block?.data?.length && (query.isError || block.refreshFailed) ? (
        <p role="alert" className="text-small text-warning">
          라인업을 갱신하지 못했습니다. 마지막으로 확인한 명단을 보여줍니다.
          <Button variant="secondary" onClick={() => void query.refetch()}>다시 확인</Button>
        </p>
      ) : null}
      <LineupsView
        lineups={block?.status === "available" ? (block.data ?? []) : []}
        match={{ id: info.match.id, seasonLabel: info.seasonLabel }}
        names={names}
        prematch
        empty={
          query.isPending ? (
            <Skeleton className="h-24 w-full" />
          ) : (
            <LineupState
              status={query.isError ? "unavailable" : block?.status === "unavailable" ? "unavailable" : "not_yet"}
              onRetry={() => void query.refetch()}
            />
          )
        }
      />
    </section>
  );
}
