import type { KitColors, LineupPlayer, PlayerEvent, TeamLineup } from "@/lib/api/types";

/**
 * Lineup pitch rules (04 7, Figma 836:23341 / 837:18521, implementation note 96:412).
 * Everything here comes from the stored lineup and player blocks: nothing is guessed from
 * names, and a team whose slots cannot be trusted is shown as a list instead.
 */

export interface Slot {
  row: number;
  column: number;
}

/** "2:4" -> { row: 2, column: 4 }; anything else -> null. */
export function parseGrid(grid: string | null): Slot | null {
  const match = grid ? /^(\d{1,2}):(\d{1,2})$/.exec(grid) : null;
  if (!match) return null;
  const row = Number(match[1]);
  const column = Number(match[2]);
  return row >= 1 && column >= 1 ? { row, column } : null;
}

/**
 * Whether one team's provider slots can be drawn on the pitch. The team falls back to the
 * list (Figma 838:19526) when any of these holds:
 * - not exactly 11 starters, or a starter without a slot ("row:column" missing or malformed);
 * - two starters on the same slot;
 * - row 1 is not exactly one goalkeeper slot, rows skip a number, or more than 6 rows;
 * - a row's columns are not 1..n without gaps (a column outside the row);
 * - the formation, when given as numbers ("4-2-3-1"), does not match the outfield rows.
 */
export function lineupGridOk(lineup: Pick<TeamLineup, "startXi" | "formation">): boolean {
  const players = lineup.startXi;
  if (players.length !== 11) return false;
  const slots = players.map((player) => parseGrid(player.grid));
  if (slots.some((slot) => slot === null)) return false;
  const rows = new Map<number, number[]>();
  for (const slot of slots as Slot[]) {
    const columns = rows.get(slot.row) ?? [];
    if (columns.includes(slot.column)) return false;
    columns.push(slot.column);
    rows.set(slot.row, columns);
  }
  const rowCount = Math.max(...rows.keys());
  if (rowCount < 2 || rowCount > 6 || rows.size !== rowCount) return false;
  if ((rows.get(1) ?? []).length !== 1) return false;
  // Missing positions still use the trusted grid; an explicit outfield position in
  // the keeper slot (or a keeper elsewhere) contradicts it and must be listed.
  if (players.some((player, i) => player.position !== null &&
    (slots[i]!.row === 1 ? player.position !== "G" : player.position === "G"))) return false;
  for (const columns of rows.values()) {
    const sorted = [...columns].sort((a, b) => a - b);
    if (sorted.some((column, index) => column !== index + 1)) return false;
  }
  const shape = formationRows(lineup.formation);
  if (shape) {
    const outfield = Array.from({ length: rowCount - 1 }, (_, i) => rows.get(i + 2)?.length ?? 0);
    if (shape.length !== outfield.length || shape.some((count, i) => count !== outfield[i])) return false;
  }
  return true;
}

/** "4-2-3-1" -> [4, 2, 3, 1]; not a plain number formation -> null (not checked). */
function formationRows(formation: string | null): number[] | null {
  if (!formation || !/^\d+(-\d+)+$/.test(formation.trim())) return null;
  return formation.trim().split("-").map(Number);
}

/**
 * Position of a starter on the vertical pitch as fractions of its size (0..1), home on the
 * top half attacking down, away on the bottom half attacking up (Figma 836:23341). Column 1 is
 * the team's left: on the screen that is the right for the home team and the left for away.
 * The goalkeeper sits near his goal line; the other rows spread evenly towards half way.
 */
export function slotPosition(slot: Slot, rowCount: number, rowSize: number, side: "home" | "away") {
  const GOALKEEPER = 0.055;
  const FIRST = 0.17;
  const LAST = 0.435;
  const outfieldRows = rowCount - 1;
  const depth =
    slot.row === 1
      ? GOALKEEPER
      : outfieldRows === 1
        ? (FIRST + LAST) / 2
        : FIRST + ((LAST - FIRST) * (slot.row - 2)) / (outfieldRows - 1);
  const across = (slot.column - 0.5) / rowSize;
  return side === "home" ? { x: 1 - across, y: depth } : { x: across, y: 1 - depth };
}

// ---- shirt colours ---------------------------------------------------------------------

export interface Kit {
  primary: string;
  number: string;
  border: string;
}

/** Default shirts when the provider gives no colour (Figma 836:23341: white home, red away). */
export const DEFAULT_HOME: Kit = { primary: "#ffffff", number: "#0f172a", border: "#0f172a59" };
export const DEFAULT_AWAY: Kit = { primary: "#dc2626", number: "#ffffff", border: "#0f172a59" };
const DEFAULT_ALTERNATE: Kit = { primary: "#1e3a8a", number: "#ffffff", border: "#0f172a59" };
/** Pitch grass (Figma 836:23623): a shirt this close gets a white outline to stay visible. */
export const PITCH = "#246044";

function rgb(hex: string): [number, number, number] {
  const value = hex.replace("#", "").slice(0, 6);
  return [0, 2, 4].map((i) => parseInt(value.slice(i, i + 2), 16)) as [number, number, number];
}

/** Rough perceptual distance between two colours (redmean). */
export function colourDistance(a: string, b: string): number {
  const [r1, g1, b1] = rgb(a);
  const [r2, g2, b2] = rgb(b);
  const mean = (r1 + r2) / 2;
  const dr = r1 - r2;
  const dg = g1 - g2;
  const db = b1 - b2;
  return Math.sqrt((2 + mean / 256) * dr * dr + 4 * dg * dg + (2 + (255 - mean) / 256) * db * db);
}

/** Two shirts read as the same colour below this distance. */
const CLASH = 120;

function luminance(hex: string): number {
  const [r, g, b] = rgb(hex).map((c) => {
    const v = c / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

function readableOn(primary: string): string {
  return contrast(primary, "#0f172a") >= contrast(primary, "#ffffff") ? "#0f172a" : "#ffffff";
}

function fromProvider(colors: KitColors): Kit {
  const number = colors.number && contrast(colors.number, colors.primary) >= 3 ? colors.number : readableOn(colors.primary);
  return { primary: colors.primary, number, border: colors.border ?? "#0f172a59" };
}

/**
 * Shirts of both teams (user decision 2026-12-06): the provider colour first (the goalkeeper
 * wears it too); a team without one wears the default home shirt; only when the two teams
 * would look the same does the away team change to the default away shirt (or a third one
 * when that also clashes with the home shirt). The number colour falls back to whichever of
 * dark or white reads better on the shirt.
 */
export function teamKits(home: KitColors | null, away: KitColors | null): { home: Kit; away: Kit } {
  const homeKit = home ? fromProvider(home) : DEFAULT_HOME;
  let awayKit = away ? fromProvider(away) : DEFAULT_HOME;
  if (colourDistance(homeKit.primary, awayKit.primary) < CLASH) {
    awayKit = colourDistance(homeKit.primary, DEFAULT_AWAY.primary) < CLASH ? DEFAULT_ALTERNATE : DEFAULT_AWAY;
  }
  return { home: homeKit, away: awayKit };
}

/** A shirt that would melt into the grass gets a white outline (light and dark mode alike). */
export function shirtOutline(kit: Kit): string {
  return colourDistance(kit.primary, PITCH) < CLASH ? "#ffffff" : kit.border;
}

// ---- ratings and player facts -------------------------------------------------------------------

export type RatingTier = "top" | "good" | "fair" | "low";

/** Rating badge colour (Figma Rating Badge): 8.0+ blue, 7.0–7.9 green, 6.0–6.9 amber, below red. */
export function ratingTier(rating: number): RatingTier {
  if (rating >= 8) return "top";
  if (rating >= 7) return "good";
  if (rating >= 6) return "fair";
  return "low";
}

/** A player's substitutions in the order they happened. */
export function substitutionsOf(player: Pick<LineupPlayer, "events">): PlayerEvent[] {
  return player.events.filter((event) => event.kind === "sub_in" || event.kind === "sub_out");
}

/** A substitute's row: one who played came on first, so a missing coming-on event is a row
 * without a time, never left out (Codex N2). */
export function substituteTimes(player: Pick<LineupPlayer, "events">): PlayerEvent[] {
  const events = substitutionsOf(player);
  return events[0]?.kind === "sub_in" ? events : [{ kind: "sub_in", elapsed: null, extra: null }, ...events];
}

const STATE_LABEL: Record<LineupPlayer["participation"], string | null> = {
  not_started: null,
  starter: "선발",
  played: "교체 출전",
  waiting: "대기 중",
  unused: "출전 없음",
  unknown: "출전 정보 없음",
};

/** The text of a substitute who has no match record to show; null for one who played. */
export function absenceText(player: Pick<LineupPlayer, "participation">): string | null {
  return player.participation === "played" ? null : STATE_LABEL[player.participation];
}

/** "17번 다비드 선수 기록 열기, 교체 출전, 골 2회, 도움 2회" (Figma 1014:25038). */
export function recordButtonLabel(player: LineupPlayer): string {
  const { stats, participation } = player;
  const counted = (label: string, count: number | null) => (count ? `${label} ${count}회` : null);
  const subs = substitutionsOf(player).map((event) => (event.kind === "sub_in" ? "교체 투입" : "교체 아웃"));
  return [
    `${playerTitle(player)} 선수 기록 열기`,
    STATE_LABEL[participation],
    stats.captain ? "주장" : null,
    counted("골", stats.goals),
    counted("도움", stats.assists),
    counted("경고", stats.yellowCards),
    counted("퇴장", stats.redCards),
    // A substitute's first coming on is already said by the state.
    ...(participation === "played" && subs[0] === "교체 투입" ? subs.slice(1) : subs),
    stats.rating === null ? null : `평점 ${stats.rating.toFixed(1)}`,
  ]
    .filter(Boolean)
    .join(", ");
}

/** "17번 다비드"; only the name when the provider gave no number. */
export function playerTitle(player: Pick<LineupPlayer, "name" | "number">): string {
  return player.number === null ? player.name : `${player.number}번 ${player.name}`;
}

/** One player of a match for as long as the page is open: live updates keep the window on
 * the same player. */
export function playerKey(side: TeamLineup["side"], player: Pick<LineupPlayer, "playerId" | "number" | "name">): string {
  return `${side}:${player.playerId ?? `${player.number}-${player.name}`}`;
}

/** Starters with their parsed slot, in provider order (only for a team whose grid is ok). */
export function pitchPlayers(lineup: TeamLineup): { player: LineupPlayer; slot: Slot; rowCount: number; rowSize: number }[] {
  const slots = lineup.startXi.map((player) => ({ player, slot: parseGrid(player.grid)! }));
  const rowCount = Math.max(...slots.map((s) => s.slot.row));
  return slots.map(({ player, slot }) => ({
    player,
    slot,
    rowCount,
    rowSize: slots.filter((s) => s.slot.row === slot.row).length,
  }));
}

// ---- official lineup before kickoff (04 8) ---------------------------------------------

/** Server checks, minutes before kickoff (backend `PREMATCH_CHECKS`). */
export const PREMATCH_CHECKS = [40, 30, 20, 10, 0];
/** The page reads the stored lineup this long after each server check (DB only). */
const READ_AFTER = 60_000;

/**
 * When a scheduled match's page should next read its stored lineup: one minute after each
 * server check (T−39, −29, −19, −9, +1 min), never in between and never long before the
 * first check. `false` once the last check has passed (the match then turns live and the
 * live records take over).
 */
export function prematchRefetchDelay(kickoffAt: string, now: number): number | false {
  const kickoff = Date.parse(kickoffAt);
  for (const minutes of PREMATCH_CHECKS) {
    const readAt = kickoff - minutes * 60_000 + READ_AFTER;
    if (readAt > now) return readAt - now;
  }
  return false;
}
