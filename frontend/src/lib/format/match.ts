import type { MatchSummary, TeamRef } from "@/lib/api/types";
import { MISSING, formatKstTime } from "./kst";

/**
 * Display rules shared by every match list (guide §6.4 status table, LIVE-001·002):
 * schedule cards, favourite schedule and TOP 5.
 */

/** Stage names that read the same in every competition. */
const ROUNDS: Record<string, string> = {
  "Round of 64": "64강",
  "Round of 32": "32강",
  "Round of 16": "16강",
  "8th Finals": "16강",
  "Quarter-finals": "8강",
  "Semi-finals": "4강",
  Final: "결승",
};

const UEFA_ROUNDS: Record<string, string> = {
  "Play-offs": "예선 플레이오프",
  "Playoff round": "예선 플레이오프",
  "Round of 32": "플레이오프",
};

/** Read before `ROUNDS`, by competition id: the provider gives one name to different stages and
 * renames a stage between seasons (Figma 1092:25497). */
const COMPETITION_ROUNDS: Record<number, Record<string, string>> = {
  // Champions League, Europa League, Conference League
  2: UEFA_ROUNDS,
  3: UEFA_ROUNDS,
  848: UEFA_ROUNDS,
  // Ligue 1, Bundesliga
  61: { Final: "승강 플레이오프" },
  78: { Final: "승강 플레이오프" },
  // FA Cup
  45: {
    "Extra Preliminary Round": "추가 예비 예선",
    "Preliminary Round": "예비 예선",
    "1/128-finals": "1라운드",
    "Round of 128": "2라운드",
  },
  // EFL Cup
  48: {
    "Preliminary Round": "예선",
    "1st Round": "1라운드",
    "Round of 128": "1라운드",
    "2nd Round": "2라운드",
    "Round of 64": "2라운드",
    "3rd Round": "32강",
    "4th Round": "16강",
  },
  // Coupe de France
  66: { "1/128-finals": "7라운드", "Round of 128": "8라운드" },
  // DFB Pokal
  81: { "1st Round": "64강", "2nd Round": "32강" },
  // Coppa Italia
  137: {
    "Preliminary Round": "예선",
    "Round of 128": "예선",
    "1st Round": "1라운드",
    "Round of 64": "1라운드",
    "2nd Round": "2라운드",
    "Round of 32": "2라운드",
    "3rd Round": "16강",
  },
  // Copa del Rey
  143: { "1/128-finals": "예선", "Round of 128": "1라운드", "Round of 64": "2라운드" },
};

const NUMBERED_ROUNDS: [RegExp, (n: string) => string][] = [
  [/^Regular Season - (\d+)$/, (n) => `${n}라운드`],
  [/^League Stage - (\d+)$/, (n) => `리그 페이즈 ${n}차전`],
  [/^Group Stage - (\d+)$/, (n) => `조별리그 ${n}차전`],
  [/^(\d+)(?:st|nd|rd|th) (?:Qualifying Round|Round Qualifying)$/, (n) => `예선 ${n}라운드`],
];

const REPLAYS = " Replays";

function koreanRound(round: string, competitionId: number): string | null {
  const named = COMPETITION_ROUNDS[competitionId]?.[round] ?? ROUNDS[round];
  if (named) return named;
  for (const [pattern, text] of NUMBERED_ROUNDS) {
    const match = pattern.exec(round);
    if (match) return text(match[1]);
  }
  return null;
}

/** The provider's round name in Korean. A name without a rule is never guessed: it stays as the
 * provider wrote it, "Replays" included. */
export function roundText(round: string | null, competitionId: number): string | null {
  if (!round) return null;
  if (round.endsWith(REPLAYS)) {
    const replayed = koreanRound(round.slice(0, -REPLAYS.length), competitionId);
    return replayed ? `${replayed} 재경기` : round;
  }
  return koreanRound(round, competitionId) ?? round;
}

export function teamName(team: TeamRef): string {
  return team.nameKo ?? team.nameEn;
}

/** The one competition name shown everywhere (COM-003): name_ko as stored, e.g. "UEFA 챔피언스리그", "리그 1". */
export function competitionName(competition: { nameKo: string | null; shortName: string }): string {
  return competition.nameKo ?? competition.shortName;
}

/**
 * "VS" only between the teams of a scheduled match (MatchCard rule, 2026-11-19); any other
 * match without a score (postponed, cancelled, a missing provider score) reads "—", never 0:0.
 */
export function scoreText(match: MatchSummary): string {
  if (match.status === "scheduled") return "VS";
  const { home, away } = match.score;
  return home === null || away === null ? MISSING : `${home} : ${away}`;
}

/** "레알 마드리드 3 : 1 PSV": one line naming a match beside a review (my page, operator). */
export function matchTitle(match: MatchSummary): string {
  return `${teamName(match.home)} ${scoreText(match)} ${teamName(match.away)}`;
}

/** "PK 4:2" under the score of a shoot-out (regular/extra-time score stays separate). */
export function penaltyText(match: MatchSummary): string | null {
  const { penaltyHome, penaltyAway } = match.score;
  return penaltyHome === null || penaltyAway === null ? null : `PK ${penaltyHome}:${penaltyAway}`;
}

/** Kickoff time in KST as HH:mm, "시간 미정" while the provider has not fixed it (TBD / postponed). */
export function kickoffTime(match: MatchSummary): string {
  return match.timeConfirmed ? formatKstTime(match.kickoffAt) : "시간 미정";
}

/** Postponed / cancelled / abandoned / decided by a ruling: shown in the warning colour. */
export function isChanged(match: MatchSummary): boolean {
  return (
    match.status === "postponed" ||
    match.status === "cancelled" ||
    match.status === "abandoned" ||
    match.finishType === "awarded" ||
    match.finishType === "walkover"
  );
}

/** Short status word: badges and TOP 5 strip summaries. */
export function statusWord(match: MatchSummary): string {
  if (match.finishType === "awarded" || match.finishType === "walkover") return "행정 종료";
  switch (match.status) {
    case "scheduled":
      return "예정";
    case "live":
      // A break is still a live match: the half-time / pre-extra-time break is named.
      if (match.liveBreak === "half_time") return "하프타임";
      if (match.liveBreak === "extra_time") return "연장 전 휴식";
      return "진행 중";
    case "finished":
      return "종료";
    case "postponed":
      return "연기";
    case "cancelled":
      return "취소";
    case "abandoned":
      return "경기 중단";
    default:
      return "확인 필요";
  }
}

/**
 * Kickoff time has passed but the stored status is still "scheduled": the provider has not
 * confirmed the start yet (live sync pending), so the screen says 상태 확인 중, not 예정.
 */
export function awaitingStatus(match: MatchSummary, now: number): boolean {
  return match.status === "scheduled" && match.timeConfirmed && Date.parse(match.kickoffAt) <= now;
}

/**
 * Notes under a status badge: the abandoned-score notice and the provider's reason, both kept
 * when both apply (e.g. "중단 시점 스코어" + "기상 악화로 경기 중단").
 */
export function statusNotes(match: MatchSummary): string[] {
  const notes = match.status === "abandoned" ? ["중단 시점 스코어"] : [];
  if (match.statusReason) notes.push(match.statusReason);
  return notes;
}
