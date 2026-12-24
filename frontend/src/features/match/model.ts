import type { FormItem } from "@/components/common/RecentForm";
import type { FormMatch, MatchEvent, MatchInfo, StatRow } from "@/lib/api/types";
import { MISSING } from "@/lib/format/kst";

/**
 * Display rules of the match detail (MAT-002·004·005). Only provider values are shown:
 * no event, statistic or rating is derived or filled in; missing values read "—".
 */

/** "12′", "45+2′"; "PK" for a shootout kick; "—" when the provider gave no minute. */
export function minuteText(event: Pick<MatchEvent, "elapsed" | "extra"> & { shootout?: boolean }): string {
  if (event.shootout) return SHOOTOUT;
  if (event.elapsed === null) return MISSING;
  return event.extra ? `${event.elapsed}+${event.extra}′` : `${event.elapsed}′`;
}

// Record names follow MAT-002 / Figma 52:151 (골·교체·경고·퇴장·골 취소).
const GOALS: Record<string, string> = {
  "Normal Goal": "골",
  "Own Goal": "자책골",
  Penalty: "페널티킥 골",
  "Missed Penalty": "페널티킥 실축",
};
const CARDS: Record<string, string> = {
  "Yellow Card": "경고",
  "Red Card": "퇴장",
  "Second Yellow card": "경고 누적 퇴장",
};
const VAR: Record<string, string> = {
  "Goal cancelled": "골 취소",
  "Goal confirmed": "골 인정",
  "Penalty confirmed": "페널티킥 인정",
  "Penalty cancelled": "페널티킥 취소",
  "Card upgrade": "카드 상향",
};

export type EventKind = "goal" | "missed" | "subst" | "yellow" | "red" | "cancelled" | "var" | "other";

/** Icon of a timeline record: goal, substitution, yellow card, red card, cancelled goal. */
export function eventKind(event: Pick<MatchEvent, "type" | "detail">): EventKind {
  switch (event.type) {
    case "goal":
      return event.detail === "Missed Penalty" ? "missed" : "goal";
    case "subst":
      return "subst";
    case "card":
      return event.detail === "Yellow Card" ? "yellow" : event.detail ? "red" : "other";
    case "var":
      return event.detail === "Goal cancelled" ? "cancelled" : "var";
    default:
      return "other";
  }
}

/** "골 · 비니시우스 (도움 벨링엄)", "교체 · A → B" (A off, B on), "골 취소 · 비니시우스".
 * The team is shown by the timeline column (home left, away right), not in the text. */
export function eventText(event: MatchEvent): string {
  const { kind, people } = eventParts(event);
  return [kind, people].filter(Boolean).join(" · ");
}

const join = (...parts: (string | null | undefined)[]) => parts.filter(Boolean).join(" · ") || null;

/**
 * The two halves of `eventText`: the record kind ("골", "VAR · 페널티킥 인정") and the people
 * ("A (도움 B)", "A → B"). The timeline draws them apart so a long Korean name moves to the
 * next line as a whole instead of breaking after the kind (04 4, Figma 52:404).
 */
export function eventParts(event: MatchEvent): { kind: string | null; people: string | null } {
  if (event.shootout && event.type === "goal") {
    const kind = event.detail === "Missed Penalty" ? "승부차기 실축" : "승부차기 성공";
    return { kind, people: event.player };
  }
  switch (event.type) {
    case "goal": {
      const kind = GOALS[event.detail ?? ""] ?? "골";
      const assist = event.assist && kind !== "페널티킥 실축" ? ` (도움 ${event.assist})` : "";
      return { kind, people: event.player ? `${event.player}${assist}` : null };
    }
    case "card":
      return { kind: CARDS[event.detail ?? ""] ?? "카드", people: event.player };
    case "subst":
      return { kind: "교체", people: `${event.player ?? MISSING} → ${event.assist ?? MISSING}` };
    case "var":
      if (event.detail === "Goal cancelled") return { kind: VAR["Goal cancelled"]!, people: event.player };
      return { kind: join("VAR", VAR[event.detail ?? ""] ?? event.detail), people: event.player };
    default:
      return { kind: event.detail, people: event.player };
  }
}

const STAT_LABELS: Record<string, string> = {
  "Ball Possession": "점유율",
  "Total Shots": "전체 슈팅",
  "Shots on Goal": "유효 슈팅",
  "Corner Kicks": "코너킥",
  Fouls: "파울",
  Offsides: "오프사이드",
  "Free Kicks": "프리킥",
  "Total passes": "패스",
  "Shots off Goal": "빗나간 슈팅",
  "Blocked Shots": "막힌 슈팅",
  "Shots insidebox": "박스 안 슈팅",
  "Shots outsidebox": "박스 밖 슈팅",
  "Goalkeeper Saves": "골키퍼 선방",
  "Passes accurate": "정확한 패스",
  "Passes %": "패스 성공률",
  "Yellow Cards": "경고",
  "Red Cards": "퇴장",
  expected_goals: "기대 득점(xG)",
  goals_prevented: "실점 방지",
};

export function statLabel(row: StatRow): string {
  return STAT_LABELS[row.key] ?? row.key;
}

export function statValue(value: number | null, percent: boolean): string {
  if (value === null) return MISSING;
  const text = Number.isInteger(value) ? String(value) : String(Number(value.toFixed(2)));
  return percent ? `${text}%` : text;
}

/** Bar share of each side; null when a side has no value (no bar is drawn then). */
export function statShares(row: StatRow): { home: number; away: number } | null {
  if (row.home === null || row.away === null) return null;
  const total = row.home + row.away;
  if (total <= 0) return { home: 0.5, away: 0.5 };
  return { home: row.home / total, away: row.away / total };
}

const POSITIONS: Record<string, string> = { G: "GK", D: "DF", M: "MF", F: "FW" };

export function positionText(position: string | null): string {
  return position ? (POSITIONS[position] ?? position) : MISSING;
}

/** Normal results and rulings (awarded / walkover). */
export function isRuling(info: MatchInfo): boolean {
  return info.match.finishType === "awarded" || info.match.finishType === "walkover";
}

/** Areas of the page by state (MAT-001 table). Before kickoff there is no lineup or
 * review area (MAT-004 rule 4, REV-001): only head-to-head and recent form. */
export function areasOf(info: MatchInfo) {
  const status = info.match.status;
  const reviews = info.reviewsAvailable;
  return {
    // Timeline / team stats / lineups / player ratings tabs.
    records: status === "live" || status === "finished" || status === "abandoned",
    headToHead: info.headToHeadAvailable,
    // Live and normally finished matches, decided by the server (`review_open`).
    reviews,
    // PC: live and finished matches put the reviews in a narrow column right of the records
    // (Figma 52:151; user decision 2026-11-22 for live too). Mobile always stacks.
    reviewsBeside: reviews && (status === "live" || status === "finished"),
  };
}

/**
 * A team's recent official results (MAT-005, newest first from the API) as the shared
 * recent-five row: oldest first, each with its home and away side (06 개선 2026-11-20).
 */
export function formItems(teamName: string, matches: readonly FormMatch[]): FormItem[] {
  return matches
    .map((match, index): FormItem => {
      const home = match.venue === "home";
      return {
        key: `${match.kickoffDateKst}-${index}`,
        date: match.kickoffDateKst,
        competition: match.competition,
        home: home ? teamName : match.opponentName,
        away: home ? match.opponentName : teamName,
        goalsHome: home ? match.goalsFor : match.goalsAgainst,
        goalsAway: home ? match.goalsAgainst : match.goalsFor,
        result: match.result,
      };
    })
    .reverse();
}

/** One kick of a shootout: `player` is null when the provider left the name out. */
export interface ShootoutKick {
  player: string | null;
  scored: boolean;
}

/** The nth kick of each side; null = that side has no such kick (yet). */
export interface ShootoutRound {
  round: number;
  home: ShootoutKick | null;
  away: ShootoutKick | null;
}

/** A timeline row: one provider event, a period row on the centre line (Figma 161:4161), or the
 * shootout as one block (Figma 1064:32550). */
export type TimelineRow =
  | { kind: "event"; event: MatchEvent }
  | { kind: "shootout"; score: string | null; rounds: ShootoutRound[] }
  | { kind: "period"; minute: string; label: string };

// Status row at the top: where the match is now (live) or how it ended. Half time (HT) is
// the '45′ 전반 종료' row itself, so that half-time substitutions sit above it.
const STATUS_ROW: Record<string, string> = {
  "1H": "전반 진행 중",
  "2H": "후반 진행 중",
  BT: "연장 전 휴식",
  ET: "연장 진행 중",
  P: "승부차기 진행 중",
  SUSP: "경기 중단",
  INT: "경기 중단",
  FT: "경기 종료",
  AET: "경기 종료",
  PEN: "경기 종료",
};
const PAST_FIRST_HALF = new Set(["HT", "2H", "BT", "ET", "P", "FT", "AET", "PEN"]);
const EXTRA_TIME = new Set(["ET", "P", "AET", "PEN"]);
const REGULAR_END: Record<string, number> = { FT: 90, AET: 120 };
const isPenalty = (event: MatchEvent) =>
  event.type === "goal" && (event.detail === "Penalty" || event.detail === "Missed Penalty");
/** In place of the minute for a shootout: its kicks have none (the provider counts on from 90). */
export const SHOOTOUT = "PK";

/**
 * Half-time substitutions: the provider files them at 45′ with no stoppage minute, after
 * every first-half event. A substitution at exactly 45′ followed by no other first-half
 * event is made in the break, so it belongs above '전반 종료'.
 */
function halfTimeSubstitutions(events: MatchEvent[]): Set<MatchEvent> {
  const subs = new Set<MatchEvent>();
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    if (event.elapsed === null || event.elapsed > 45) continue;
    if (event.type !== "subst" || event.elapsed !== 45 || event.extra) break;
    subs.add(event);
  }
  return subs;
}

/** A kick that can stand in a round: a goal event of the shootout with its team known. */
const isKick = (event: MatchEvent) => Boolean(event.shootout && event.type === "goal" && event.side);

/**
 * Whether the shootout's records can be trusted as a whole: the sides take turns, every record
 * is a kick with a known team and result, and after the match the goals make the provider's
 * score. A missing kick would give the later ones a wrong round number (Codex N18).
 */
function kicksAreWhole(records: readonly MatchEvent[], score: MatchInfo["match"]["score"], over: boolean): boolean {
  if (!records.every((event, index) => isKick(event) && isPenalty(event) && event.side !== records[index - 1]?.side)) {
    return false;
  }
  if (!over || score.penaltyHome === null || score.penaltyAway === null) return true;
  const goals = (side: "home" | "away") =>
    records.filter((event) => event.side === side && event.detail === "Penalty").length;
  return goals("home") === score.penaltyHome && goals("away") === score.penaltyAway;
}

/** Whether the match has a shootout score to show even when no event was provided (Codex N17). */
export function hasShootoutScore(info: Pick<MatchInfo, "statusCode"> & { match: Pick<MatchInfo["match"], "score"> }): boolean {
  const { penaltyHome, penaltyAway } = info.match.score;
  return (info.statusCode === "P" || info.statusCode === "PEN") && penaltyHome !== null && penaltyAway !== null;
}

/** The kicks paired by their order within each side, latest round first. */
export function shootoutRounds(kicks: readonly MatchEvent[]): ShootoutRound[] {
  const of = (side: "home" | "away") =>
    kicks
      .filter((event) => event.side === side)
      .map((event): ShootoutKick => ({ player: event.player, scored: event.detail !== "Missed Penalty" }));
  const home = of("home");
  const away = of("away");
  return Array.from({ length: Math.max(home.length, away.length) }, (_, index) => ({
    round: index + 1,
    home: home[index] ?? null,
    away: away[index] ?? null,
  })).reverse();
}

/**
 * Timeline rows, latest first: the events with period rows on the centre line — '전반 종료'
 * from half time on (half-time substitutions above it), '후반 종료' before extra time, and
 * the match status on top. With no event yet the period rows still show. The provider gives
 * no stoppage minutes of a finished period (`periods`/`extra` are empty), so a period end
 * shows its regular minute (45′, 90′); the top row takes the status minute, or the latest
 * event's minute when that is later (e.g. 90+3′).
 * Shootout kicks come after the match and have no minute: they form one block between the end
 * row and the last period, under the provider's shootout score (never counted from the kicks).
 * A score without kicks still makes the block; with neither there is none. Kicks that are not
 * whole (`kicksAreWhole`) are left out like missing ones. Extra time shows as played ('120′
 * 연장 종료') only when an event of it is stored other than a penalty (which may be a kick the
 * provider did not mark): many cups go from 90 minutes straight to the
 * shootout, and the provider's score and status do not tell them apart.
 */
export function timelineRows(
  all: MatchEvent[],
  info: Pick<MatchInfo, "statusCode"> & { match: Pick<MatchInfo["match"], "elapsed" | "score"> },
): TimelineRow[] {
  const code = info.statusCode;
  const elapsed = info.match.elapsed;
  const events = all.filter((event) => !event.shootout);
  const kicks = all.filter(isKick);
  const marks: { after: number; minute: string; label: string }[] = [];
  if (PAST_FIRST_HALF.has(code) || ((code === "SUSP" || code === "INT") && (elapsed ?? 0) > 45)) {
    marks.push({ after: 45, minute: "45′", label: "전반 종료" });
  }
  if (EXTRA_TIME.has(code)) marks.push({ after: 90, minute: "90′", label: "후반 종료" });
  if ((code === "P" || code === "PEN") && events.some((event) => (event.elapsed ?? 0) > 90 && !isPenalty(event))) {
    marks.push({ after: 120, minute: "120′", label: "연장 종료" });
  }
  const breakSubs = marks.length ? halfTimeSubstitutions(events) : new Set<MatchEvent>();
  const rows: TimelineRow[] = [];
  let next = 0;
  for (const event of events) {
    while (
      next < marks.length &&
      ((event.elapsed !== null && event.elapsed > marks[next].after) ||
        (marks[next].after === 45 && breakSubs.has(event)))
    ) {
      const { minute, label } = marks[next++];
      rows.push({ kind: "period", minute, label });
    }
    rows.push({ kind: "event", event });
  }
  for (const { minute, label } of marks.slice(next)) rows.push({ kind: "period", minute, label });
  if (code === "P" || code === "PEN" || kicks.length > 0) {
    const { penaltyHome, penaltyAway } = info.match.score;
    const score = penaltyHome !== null && penaltyAway !== null ? `${penaltyHome} : ${penaltyAway}` : null;
    const whole = kicksAreWhole(all.filter((event) => event.shootout), info.match.score, code === "PEN");
    if (score || kicks.length > 0) {
      rows.push({ kind: "shootout", score, rounds: shootoutRounds(whole ? kicks : []) });
    }
  }
  // A shootout record without a team (or not a kick) belongs to no round: it keeps its own row.
  for (const event of all) if (event.shootout && !isKick(event)) rows.push({ kind: "event", event });
  const label = STATUS_ROW[code];
  if (label && (code === "P" || code === "PEN")) {
    rows.push({ kind: "period", minute: SHOOTOUT, label });
  } else if (label) {
    // The API sends `elapsed` for live matches only: a finished match ends at its regular minute.
    const fixed = code === "BT" ? 90 : (elapsed ?? REGULAR_END[code] ?? null);
    let minute = fixed === null ? MISSING : `${fixed}′`;
    const last = events.at(-1);
    if (fixed !== null && last?.elapsed === fixed && last.extra) minute = minuteText(last);
    rows.push({ kind: "period", minute, label });
  }
  return rows.reverse();
}
