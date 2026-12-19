import { searchCompetitionName } from "@/lib/seo/names";
import { isUefa, rankingLabel, stageLabel, type StandingsUrl } from "./model";

/**
 * What a standings address shows, for the page title and the page heading alike: "프리미어리그(EPL)
 * 순위 2026-27", a ranking type or a UEFA stage named when the address chooses one. The player
 * ranking is the competition's whole season, never a stage's.
 */
export function standingsTitle(url: StandingsUrl & { league: number }, name: string, season: string): string {
  const base = searchCompetitionName(url.league, name);
  const type = url.typeInvalid || url.type === "goals" ? null : rankingLabel(url.type);
  const stage = standingsStage(url);
  if (stage) return type ? `${base} ${stage} 대진·시즌 ${type} 순위 ${season}` : `${base} ${stage} 대진 ${season}`;
  return type ? `${base} 순위·${type} 순위 ${season}` : `${base} 순위 ${season}`;
}

/** The knockout stage the address shows; null for a league table or the league phase. */
export function standingsStage(url: StandingsUrl): string | null {
  return url.league !== null && isUefa(url.league) && !url.stageInvalid && url.stage !== "league" ? stageLabel(url.stage) : null;
}
