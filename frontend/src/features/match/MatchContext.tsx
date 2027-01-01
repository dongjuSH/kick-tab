"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import type { ReactNode } from "react";
import { RESULT_LABEL, RESULT_TONE } from "@/components/common/RecentForm";
import { DataState } from "@/components/ui/DataState";
import { Skeleton } from "@/components/ui/Skeleton";
import { cx } from "@/components/ui/cx";
import type { ContextResult, MatchContext, MatchInfo, MatchSummary, MatchTable, TeamRef } from "@/lib/api/types";
import { MISSING, formatKstTime, parseIsoDate } from "@/lib/format/kst";
import { competitionName, statusWord, teamName } from "@/lib/format/match";
import { isUefa } from "@/features/standings/model";
import { matchContextQuery } from "./queries";

const CARD = "flex min-w-0 flex-col gap-4 rounded-card border border-line bg-surface kt-card-pad";
const TEAM_LINK = "self-start rounded-control text-body font-bold text-action hover:underline";

/** "12.28" */
function dayText(iso: string): string {
  return iso.slice(5).replace("-", ".");
}

/** "01.02 (토) 21:30 · 프리미어리그"; a live match says so instead of its time. */
function scheduleText(match: MatchSummary): string {
  const date = parseIsoDate(match.kickoffDateKst);
  const time = match.status === "live" ? statusWord(match)
    : match.timeConfirmed ? formatKstTime(match.kickoffAt) : "시간 미정";
  return `${dayText(match.kickoffDateKst)}${date ? ` (${date.weekday})` : ""} ${time} · ${competitionName(match.competition)}`;
}

/** The team's name, a link to its page where there is one (D-15, as on the scoreboard). */
function TeamTitle({ team }: { team: TeamRef }) {
  return team.detailAvailable
    ? <Link href={`/teams/${team.id}`} className={TEAM_LINK}>{teamName(team)}</Link>
    : <span className="text-body font-bold text-fg">{teamName(team)}</span>;
}

function ResultRow({ item, linked }: { item: ContextResult; linked: boolean }) {
  const row = (
    <>
      <span className="w-10 shrink-0 text-fg-secondary tabular-nums">{dayText(item.kickoffDateKst)}</span>
      <span className="w-7 shrink-0 text-small text-fg-secondary">{item.venue === "home" ? "홈" : "원정"}</span>
      <span className="min-w-0 flex-1 break-keep [overflow-wrap:anywhere]">{item.opponentName}</span>
      <span className="sr-only">{item.competition}</span>
      <span className={cx("shrink-0 font-bold tabular-nums", linked && "text-action group-hover:underline")}>
        {`${item.goalsFor} : ${item.goalsAgainst}`}
      </span>
      <span
        className={cx(
          "inline-flex size-6 shrink-0 items-center justify-center rounded-badge text-caption font-bold",
          RESULT_TONE[item.result],
        )}
      >
        {RESULT_LABEL[item.result]}
      </span>
    </>
  );
  const layout = "flex items-center gap-2 py-1.5 text-label text-fg";
  return (
    <li>
      {linked
        ? <Link href={`/matches/${item.fixtureId}`} className={cx(layout, "group rounded-control")}>{row}</Link>
        : <div className={layout}>{row}</div>}
    </li>
  );
}

function TeamResults({ matchId, team, items }: { matchId: number; team: TeamRef; items: readonly ContextResult[] }) {
  return (
    <div className="flex flex-col gap-1">
      <TeamTitle team={team} />
      {items.length ? (
        <ul className="flex flex-col gap-1" aria-label={`${teamName(team)} 최근 ${items.length}경기, 최신순`}>
          {items.map((item) => (
            // No link where the service has no page, and none to the match already open.
            <ResultRow key={item.fixtureId} item={item} linked={item.pageAvailable && item.fixtureId !== matchId} />
          ))}
        </ul>
      ) : <p className="text-small text-fg-secondary">최근 공식 경기 기록이 없습니다.</p>}
    </div>
  );
}

function RecentCard({ info, context }: { info: MatchInfo; context: MatchContext }) {
  const { id, home, away } = info.match;
  return (
    <section className={CARD} aria-labelledby="recent-title">
      <div className="flex flex-col gap-1">
        <h2 id="recent-title" className="text-subtitle font-bold">최근 5경기</h2>
        <p className="text-small text-fg-secondary">공식 경기 기준 · 최신순</p>
      </div>
      <TeamResults matchId={id} team={home} items={context.home.recent} />
      <TeamResults matchId={id} team={away} items={context.away.recent} />
    </section>
  );
}

const number = (value: number | null) => (value === null ? MISSING : String(value));

function TableCard({ table }: { table: MatchTable }) {
  const league = competitionName(table.league);
  const phase = isUefa(table.league.id) ? " 리그 페이즈" : "";
  const cell = "p-2.5 text-right tabular-nums";
  return (
    <section className={CARD} aria-labelledby="table-title">
      <div className="flex flex-col gap-1">
        <h2 id="table-title" className="text-subtitle font-bold">리그 순위</h2>
        <p className="text-small text-fg-secondary">{`${league}${phase} · ${table.seasonLabel}`}</p>
      </div>
      <table className="w-full table-fixed text-left text-label text-fg">
        <caption className="sr-only">{`${league}${phase} ${table.seasonLabel} 두 팀 순위`}</caption>
        <thead className="bg-subtle text-small text-fg-secondary">
          <tr>
            <th scope="col" className="w-12 px-2.5 py-2 font-medium">순위</th>
            <th scope="col" className="px-2.5 py-2 font-medium">팀</th>
            <th scope="col" className="w-12 px-2.5 py-2 text-right font-medium">경기</th>
            <th scope="col" className="w-12 px-2.5 py-2 text-right font-medium">득실</th>
            <th scope="col" className="w-12 px-2.5 py-2 text-right font-medium">승점</th>
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row) => (
            <tr key={row.team.id} className="border-line not-last:border-b">
              <td className="p-2.5 font-bold tabular-nums">{row.rank}</td>
              <th scope="row" className="p-2.5 font-bold break-keep [overflow-wrap:anywhere]">
                {row.team.detailAvailable
                  ? <Link href={`/teams/${row.team.id}`} className="rounded-control text-action hover:underline">{teamName(row.team)}</Link>
                  : teamName(row.team)}
              </th>
              <td className={cell}>{number(row.played)}</td>
              <td className={cell}>{row.goalsDiff !== null && row.goalsDiff > 0 ? `+${row.goalsDiff}` : number(row.goalsDiff)}</td>
              <td className={cx(cell, "font-bold")}>{number(row.points)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <Link
        href={`/standings?league=${table.league.id}&season=${table.season}`}
        className="self-start rounded-control text-label font-medium text-action hover:underline"
      >
        {`${league} 전체 순위 보기 ›`}
      </Link>
    </section>
  );
}

function NextCard({ info, context }: { info: MatchInfo; context: MatchContext }) {
  const { home, away, status } = info.match;
  // A return match between the same two teams is the next match of both: shown once.
  const same = context.home.next !== null && context.home.next.id === context.away.next?.id;
  const rows = [{ team: home, match: context.home.next }, ...(same ? [] : [{ team: away, match: context.away.next }])];
  return (
    <section className={CARD} aria-labelledby="next-title">
      <div className="flex flex-col gap-1">
        <h2 id="next-title" className="text-subtitle font-bold">다음 경기</h2>
        <p className="text-small text-fg-secondary">
          {status === "scheduled" ? "이 경기 이후 가장 가까운 일정" : "오늘 이후 가장 가까운 일정"}
        </p>
      </div>
      <ul>
        {rows.map(({ team, match }) => (
          <li key={team.id} className="border-line not-last:border-b">
            {match ? (
              <Link href={`/matches/${match.id}`} className="group flex items-center gap-2 rounded-control py-2.5">
                <span className="flex min-w-0 flex-1 flex-col gap-1">
                  <span className="text-body font-bold break-keep text-action group-hover:underline">
                    {`${teamName(match.home)} 대 ${teamName(match.away)}`}
                  </span>
                  <span className="text-small text-fg-secondary">{scheduleText(match)}</span>
                </span>
                <span aria-hidden className="text-body font-medium text-fg-secondary">›</span>
              </Link>
            ) : (
              <div className="flex flex-col gap-1 py-2.5">
                <span className="text-body font-bold text-fg">{teamName(team)}</span>
                <span className="text-small text-fg-secondary">예정된 경기가 없습니다.</span>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Both teams' places for the scoreboard: a national league only. A UEFA league-phase place
 * beside a knockout match would read as the tie's own standing. */
export function useLeagueRanks(id: number): ReadonlyMap<number, number> | undefined {
  const table = useQuery(matchContextQuery(id)).data?.data.table;
  return table && !isUefa(table.league.id) ? new Map(table.rows.map((row) => [row.team.id, row.rank])) : undefined;
}

/**
 * Around the match (10 SEO, docs/seo-improve-plan.md §7.2, Figma 1083:28): both teams' last five
 * official results, their rows in the match's table and their next matches, each linking to its
 * page. Stored data only, in the first HTML. Before kickoff they stand beside the head-to-head
 * (`column`: the right column on PC, one column on phones), under the records otherwise.
 * `afterRecent`: the card a phone shows after the results (the official lineup), placed here in
 * the markup too so that Tab and reading follow the screen.
 */
export function MatchContextCards({ info, column, afterRecent }: {
  info: MatchInfo;
  column: boolean;
  afterRecent?: ReactNode;
}) {
  const query = useQuery(matchContextQuery(info.match.id));
  const context = query.data?.data;
  const place = column
    ? "flex min-w-0 flex-col kt-section-gap"
    : "grid items-start kt-section-gap lg:grid-cols-[minmax(0,1fr)_minmax(0,444px)]";
  if (!context) {
    return (
      <div className={place}>
        <section className={cx(CARD, !column && "lg:col-span-2")} aria-labelledby="recent-title">
          <h2 id="recent-title" className="text-subtitle font-bold">최근 5경기·순위</h2>
          <DataState
            status={query.isPending ? "loading" : "error"}
            error={query.error}
            onRetry={() => void query.refetch()}
            errorTitle="최근 경기와 순위를 불러오지 못했습니다"
            loadingFallback={<Skeleton className="h-40 w-full" />}
          />
        </section>
        {afterRecent}
      </div>
    );
  }
  return (
    <div className={place}>
      <RecentCard info={info} context={context} />
      {afterRecent}
      <div className="flex min-w-0 flex-col kt-section-gap">
        {context.table && <TableCard table={context.table} />}
        <NextCard info={info} context={context} />
      </div>
    </div>
  );
}
