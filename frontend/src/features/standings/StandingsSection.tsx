"use client";

import { useQuery } from "@tanstack/react-query";
import { SeasonSelect } from "@/components/common/SeasonSelect";
import { Button } from "@/components/ui/Button";
import { StateMessage } from "@/components/ui/DataState";
import { Skeleton } from "@/components/ui/Skeleton";
import { seasonsQuery } from "@/features/results/queries";
import { ChipRow } from "./ChipRow";
import { KnockoutStage } from "./KnockoutStage";
import { LeaguePhaseTable } from "./LeaguePhaseTable";
import { LEAGUES, UEFA } from "./model";
import { PlayerRankings } from "./PlayerRankings";
import { StageTabs } from "./StageTabs";
import { StandingsTable } from "./StandingsTable";
import { standingsTitle } from "./title";
import { useCompetitionLabel } from "./useCompetitionLabel";
import { useStandingsParams } from "./useStandingsParams";

/**
 * League standings page (LEAG-002·004, UF-10; Figma 53:1353 / 53:2047, UEFA 61:1653 / 61:2355,
 * knockouts 451:20753 / 451:20778): one white area holding the season dropdown, the
 * competition chips (five leagues | UEFA, DB names), the UEFA stage chips and the content.
 * The table — or the UEFA league phase / knockout stage — sits beside (PC) or above (mobile)
 * the player rankings; UEFA player rankings cover the whole competition season whatever stage
 * is chosen (LEAG-004). A UEFA competition opens on its league phase and every stage stays
 * selectable. A new season or competition keeps the ranking type and starts the player list
 * at ten again. An unsupported competition, season or stage is reported and never replaced.
 */
export function StandingsSection() {
  const params = useStandingsParams();
  const seasons = useQuery(seasonsQuery);
  const label = useCompetitionLabel();

  const unsupportedSeason =
    params.seasonInvalid ||
    (params.season !== null && seasons.isSuccess && !seasons.data.some((s) => s.season === params.season));
  const seasonValue = unsupportedSeason
    ? null
    : (params.season ?? seasons.data?.find((s) => s.current)?.season ?? null);

  const seasonLabel = seasons.data?.find((s) => s.season === seasonValue)?.label;
  // The page heading (assistive technology only) names the table shown, like the page title.
  const heading =
    params.league !== null && seasonLabel
      ? standingsTitle({ ...params, league: params.league }, label(params.league), seasonLabel)
      : "리그 순위";

  let content;
  if (params.league === null) {
    content = (
      <StateMessage
        tone="error"
        title="지원하지 않는 대회입니다"
        description="5대 리그와 UEFA 3개 대회 중에서 골라 주세요."
      />
    );
  } else if (unsupportedSeason) {
    content = (
      <StateMessage
        tone="error"
        title="지원하지 않는 시즌입니다"
        description="시즌 선택에서 조회할 시즌을 골라 주세요. 다른 시즌으로 바꿔 보여주지 않습니다."
      />
    );
  } else if (params.uefa && params.stageInvalid) {
    content = (
      <StateMessage
        tone="error"
        title="조회 조건을 확인할 수 없습니다"
        description="주소의 단계가 올바르지 않습니다. 위에서 단계를 골라 주세요."
      />
    );
  } else {
    const main = !params.uefa ? (
      <StandingsTable league={params.league} season={params.season} />
    ) : params.stage === "league" ? (
      <LeaguePhaseTable league={params.league} season={params.season} />
    ) : (
      <KnockoutStage league={params.league} season={params.season} stage={params.stage} />
    );
    // Remounted per competition and season: the player list starts at ten again (UF-10).
    content = (
      // Figma 53:1353 (1920): table · 24 · line · 24 · rankings 268 (its 292px frame holds a
      // 24px left padding). Figma 842:27886 (1024) keeps 292 with 20px gaps; the rankings take
      // 268 there too so team names get room (Codex N2, 2026-12-13 사용자 결정).
      <div
        key={`${params.league}-${params.season}`}
        className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_1px_268px] lg:gap-5 xl:gap-6"
      >
        <div className="min-w-0">{main}</div>
        <div aria-hidden className="hidden bg-line lg:block" />
        <div className="min-w-0 border-t border-line pt-6 lg:border-t-0 lg:pt-0">
          <PlayerRankings
            league={params.league}
            season={params.season}
            type={params.type}
            typeInvalid={params.typeInvalid}
            onTypeChange={params.selectType}
          />
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3 rounded-card border border-line bg-surface kt-card-pad">
      <h1 className="sr-only">{heading}</h1>
      {seasons.data ? (
        <SeasonSelect seasons={seasons.data} value={seasonValue} onChange={(season) => params.select({ season })} />
      ) : seasons.isError ? (
        <p className="flex items-center gap-2 text-small text-error">
          시즌 목록을 불러오지 못했습니다.
          <Button className="min-h-9" onClick={() => seasons.refetch()}>
            다시 확인
          </Button>
        </p>
      ) : (
        <Skeleton className="h-11 w-full sm:w-[220px]" />
      )}
      {/* The UEFA stage tabs sit 10px under the competition chips (2026-11-24). */}
      <div data-competition-choices className="flex flex-col gap-2.5">
        <ChipRow
          items={[
            ...LEAGUES.map((l) => ({ value: String(l.id), label: label(l.id) })),
            ...UEFA.map((c, index) => ({ value: String(c.id), label: label(c.id), groupStart: index === 0 })),
          ]}
          value={params.league === null ? null : String(params.league)}
          onChange={(league) => params.select({ league: Number(league) })}
          label="대회"
        />
        {params.uefa && (
          <StageTabs
            value={params.stageInvalid ? null : params.stage}
            onChange={(stage) => params.select({ stage })}
            firstUefa={LEAGUES.length}
          />
        )}
      </div>
      <div className="mt-3 border-t border-line pt-6">{content}</div>
    </div>
  );
}
