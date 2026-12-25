/**
 * The names Korean fans search by (SEO 1단계, docs/seo-improve-plan.md), where they differ from the
 * name the service shows. One per team, only spellings seen in search queries (크리스탈 팰리스,
 * 에버튼 …) or in wide use (맨유, PSG …); each is an alias of the same team in
 * backend/app/seed/team_aliases.json (checked by tests/seo.test.mjs).
 */
const TEAM_ALIASES: Readonly<Record<number, string>> = {
  33: "맨유",
  42: "아스날",
  45: "에버튼",
  50: "맨시티",
  52: "크리스탈 팰리스",
  65: "노팅엄 포레스트",
  66: "아스톤 빌라",
  85: "PSG",
  496: "유베",
  505: "인테르",
  529: "FC 바르셀로나",
  530: "AT 마드리드",
};

const COMPETITION_ALIASES: Readonly<Record<number, string>> = { 39: "EPL", 2: "챔스" };

/** "맨체스터 유나이티드(맨유)"; a name that already holds the shown one stands alone ("FC 바르셀로나"). */
function withAlias(name: string, alias: string | null): string {
  if (!alias || name.includes(alias)) return name;
  return alias.includes(name) ? alias : `${name}(${alias})`;
}

export function teamAlias(id: number): string | null {
  return TEAM_ALIASES[id] ?? null;
}

export function searchTeamName(id: number, name: string): string {
  return withAlias(name, teamAlias(id));
}

export function searchCompetitionName(id: number, name: string): string {
  return withAlias(name, COMPETITION_ALIASES[id] ?? null);
}

/** Team page description: the league first, so the name keeps its one bracket
 *  ("프리미어리그 맨체스터 시티(맨시티)의 …", not "맨체스터 시티(맨시티)(프리미어리그)의 …"). */
export function teamDescription(name: string, league: string): string {
  return `${league} ${name}의 경기 일정·결과·선수단을 킥탭에서 확인하세요.`;
}
