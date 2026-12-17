"use client";

import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { CompetitionLines, RatingNote } from "@/components/common/CompetitionLines";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Skeleton } from "@/components/ui/Skeleton";
import { cx } from "@/components/ui/cx";
import type { LineupPlayer, PlayerEvent, PlayerSeasonData } from "@/lib/api/types";
import { MISSING, formatDotDate } from "@/lib/format/kst";
import { statText } from "@/lib/format/stats";
import { LineupIcon, type LineupIconKind } from "./LineupIcon";
import { playerTitle, substitutionsOf } from "./lineup";
import { minuteText } from "./model";
import { playerSeasonQuery } from "./queries";

/** The match the window belongs to; `seasonLabel` as the API gives it ("2026-27"). */
export interface RecordMatch {
  id: number;
  seasonLabel: string;
}

// ---- this match ----------------------------------------------------------------------------

/** Said instead of (or above) the numbers when the player has not played, as far as known. */
const STATE_TEXT: Partial<Record<LineupPlayer["participation"], string>> = {
  not_started: "경기 시작 전입니다. 이 경기 기록은 아직 없습니다.",
  waiting: "아직 출전하지 않았습니다.",
  unused: "이 경기에 출전하지 않았습니다.",
  unknown: "이 선수의 출전 여부를 확인할 수 없습니다.",
};

const EVENT: Record<PlayerEvent["kind"], { label: string; icon: LineupIconKind }> = {
  goal: { label: "득점", icon: "goal" },
  own_goal: { label: "자책골", icon: "goal" },
  assist: { label: "도움", icon: "assist" },
  sub_in: { label: "교체 투입", icon: "subIn" },
  sub_out: { label: "교체 아웃", icon: "subOut" },
  yellow: { label: "경고", icon: "yellow" },
  red: { label: "퇴장", icon: "red" },
};

/** One row per kind with every minute; substitutions one row each, in the order they happened
 * (off and on again must stay readable). */
export function eventRows(player: Pick<LineupPlayer, "events">): { kind: PlayerEvent["kind"]; times: string }[] {
  const time = (event: PlayerEvent) => (event.elapsed === null ? "시각 미제공" : minuteText(event));
  const grouped = (kind: PlayerEvent["kind"]) => {
    const times = player.events.filter((event) => event.kind === kind).map(time);
    return times.length ? [{ kind, times: times.join(" · ") }] : [];
  };
  return [
    ...grouped("goal"),
    ...grouped("own_goal"),
    ...grouped("assist"),
    ...substitutionsOf(player).map((event) => ({ kind: event.kind, times: time(event) })),
    ...grouped("yellow"),
    ...grouped("red"),
  ];
}

const RULE = "border-t border-line pt-3.5";

function MatchRecord({ player }: { player: LineupPlayer }) {
  const { stats } = player;
  const rows = eventRows(player);
  const numbers = [
    ["출전", statText(stats.minutes)],
    ["득점", statText(stats.goals)],
    ["도움", statText(stats.assists)],
    ["평점", stats.rating === null ? MISSING : stats.rating.toFixed(1)],
    ["경고", statText(stats.yellowCards)],
  ];
  const state = STATE_TEXT[player.participation];
  // A goal or card can be confirmed for a player whose part in the match is not.
  const counted = numbers.some(([, value]) => value !== MISSING);
  const eventsOnly = stats.minutes === null && stats.rating === null;
  return (
    <section className={cx("flex flex-col gap-2.5", RULE)} aria-labelledby="player-match-title">
      <h3 id="player-match-title" className="text-lead font-bold text-fg">이 경기 기록</h3>
      {state && <p className="text-label text-fg-secondary">{state}</p>}
      {(!state || counted) && (
        <>
          {eventsOnly && <p className="text-label text-fg-secondary">확인된 항목만 수치로 표시합니다.</p>}
          <dl className="grid grid-cols-5 text-center">
            {numbers.map(([label, value]) => (
              <div key={label} className="flex flex-col">
                <dt className="text-small text-fg-secondary">{label}</dt>
                <dd className="text-body font-bold text-fg tabular-nums">
                  {value}
                  {label === "출전" && value !== MISSING && <span className="sr-only">분</span>}
                  {label === "경고" && value !== MISSING && <span className="sr-only">회</span>}
                </dd>
              </div>
            ))}
          </dl>
        </>
      )}
      {rows.length > 0 && (
        <ul className="flex flex-col gap-0.5 border-t border-line pt-2">
          {rows.map(({ kind, times }, index) => (
            <li key={index} className="flex items-start gap-1.5 text-small">
              <span className="flex h-5 items-center">
                <LineupIcon kind={EVENT[kind].icon} />
              </span>
              <span className={cx("shrink-0", kind === "red" ? "font-medium text-error" : "text-fg")}>
                {EVENT[kind].label}
              </span>
              <span className="min-w-0 flex-1 text-right font-medium text-fg tabular-nums">{times}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// ---- season --------------------------------------------------------------------------------

const NO_SEASON: Record<Exclude<PlayerSeasonData["status"], "available">, string> = {
  no_team_records: "이 팀의 해당 시즌 기록이 없습니다.",
  no_player_records: "해당 시즌 이 선수의 기록이 없습니다.",
  not_collected: "이 대회의 시즌 기록을 아직 수집하지 않았습니다.",
};

/** The same states when a competition the team has played has no record yet: that is not "no
 * record" (Codex N3). */
const NO_SEASON_YET: Partial<typeof NO_SEASON> = {
  no_team_records: "이 팀이 경기를 치른 대회의 시즌 기록이 아직 없습니다.",
  no_player_records: "확인된 대회에는 이 선수의 기록이 없습니다. 일부 대회의 기록은 아직 없습니다.",
};

function SeasonBlock({ label, updatedAt, children }: { label: string; updatedAt?: string | null; children: ReactNode }) {
  return (
    <section className={cx("flex flex-col gap-1.5", RULE)} aria-labelledby="player-season-title">
      <div className="flex items-baseline justify-between gap-2">
        <h3 id="player-season-title" className="text-lead font-bold text-fg">시즌 기록</h3>
        {updatedAt && <p className="text-caption text-fg-muted">{`마지막 갱신 ${formatDotDate(updatedAt)}`}</p>}
      </div>
      <p className="text-small text-fg-secondary">{label}</p>
      {children}
    </section>
  );
}

function SeasonText({ children }: { children: ReactNode }) {
  return <p className="text-label text-fg-secondary">{children}</p>;
}

/** Asked only here, when the window is open. Its failure never touches the match record. */
function SeasonRecord({ matchId, playerId, name, label }: { matchId: number; playerId: number; name: string; label: string }) {
  const query = useQuery(playerSeasonQuery(matchId, playerId));
  if (!query.data) {
    return (
      <SeasonBlock label={label}>
        {/* One live region for both, so the change from loading to failed is read out. */}
        <div role="status" className="flex flex-col items-start gap-1.5">
          {query.isError && !query.isFetching ? (
            <SeasonText>시즌 기록을 불러오지 못했습니다.</SeasonText>
          ) : (
            <>
              <SeasonText>시즌 기록을 불러오는 중입니다.</SeasonText>
              <span className="grid w-full grid-cols-4 gap-2">
                {[0, 1, 2, 3].map((bar) => <Skeleton key={bar} className="h-2" />)}
              </span>
            </>
          )}
        </div>
        {query.isError && !query.isFetching && (
          <Button variant="secondary" className="w-49 self-start" onClick={() => void query.refetch()}>
            다시 시도
          </Button>
        )}
      </SeasonBlock>
    );
  }
  const { data, meta } = query.data;
  if (data.status !== "available") {
    return (
      <SeasonBlock label={label}>
        <SeasonText>{(data.partial && NO_SEASON_YET[data.status]) || NO_SEASON[data.status]}</SeasonText>
      </SeasonBlock>
    );
  }
  return (
    <SeasonBlock label={label} updatedAt={meta.updatedAt}>
      {data.partial && <SeasonText>제공된 대회 기록만 표시합니다.</SeasonText>}
      <CompetitionLines lines={data.competitions} caption={`${name} 대회별 기록`} />
      <RatingNote />
    </SeasonBlock>
  );
}

// ---- window --------------------------------------------------------------------------------

/**
 * Record window of one lineup player (Figma 1014:24883 PC / 1014:24946 mobile, states
 * 1014:25038): the match record from the page's own data, which keeps following live updates,
 * and the season read on opening. Title and close stay put; the body scrolls.
 */
export function PlayerRecordDialog({
  open,
  onClose,
  player,
  team,
  match,
  fallbackFocus,
}: {
  open: boolean;
  onClose: () => void;
  /** Where focus goes when the player's button is gone by the time the window closes. */
  fallbackFocus?: () => HTMLElement | null;
  player: LineupPlayer;
  team: string;
  match: RecordMatch;
}) {
  const season = match.seasonLabel.replace("-", "–");
  const label = `${season} · ${team} 기록`;
  return (
    <Dialog open={open} onClose={onClose} title={playerTitle(player)} width={352} tight scrollArea initialFocus="close" fallbackFocus={fallbackFocus}>
      <div className="flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto overscroll-contain">
        <p className="text-small font-medium text-fg-secondary">{`경기 기준 · ${team} · ${season}`}</p>
        <MatchRecord player={player} />
        {player.playerId === null ? (
          <SeasonBlock label={label}>
            <SeasonText>이 선수의 시즌 기록은 제공되지 않습니다.</SeasonText>
          </SeasonBlock>
        ) : (
          <SeasonRecord
            key={player.playerId}
            matchId={match.id}
            playerId={player.playerId}
            name={player.name}
            label={label}
          />
        )}
      </div>
    </Dialog>
  );
}
