"use client";

import { useQuery } from "@tanstack/react-query";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { DataState, StateMessage } from "@/components/ui/DataState";
import { Skeleton } from "@/components/ui/Skeleton";
import type { MatchInfo, PastMeeting } from "@/lib/api/types";
import { MISSING } from "@/lib/format/kst";
import { competitionName, teamName } from "@/lib/format/match";
import { headToHeadQuery } from "./queries";

const CARD = "flex min-w-0 flex-col gap-4 rounded-card border border-line bg-surface kt-card-pad";

/** Score from this match's point of view: this match's home team first. */
function score(meeting: PastMeeting): string {
  const flip = !meeting.homeIsCurrentHome;
  const pair = (a: number | null, b: number | null) =>
    a === null || b === null ? null : flip ? `${b} : ${a}` : `${a} : ${b}`;
  const base = pair(meeting.scoreHome, meeting.scoreAway) ?? MISSING;
  const penalty = pair(meeting.penaltyHome, meeting.penaltyAway);
  return penalty ? `${base} (PK ${penalty.replaceAll(" ", "")})` : base;
}

/**
 * Before kickoff only (MAT-005, Figma 63:1909 PC / 63:2116 mobile): last official meetings
 * (friendlies excluded, up to five, no links to past matches) with win/draw/loss chips below.
 * Fetched once and refreshed only after a new meeting.
 */
export function HeadToHeadSection({ info }: { info: MatchInfo }) {
  const query = useQuery(headToHeadQuery(info.match.id));
  const home = teamName(info.match.home);
  const away = teamName(info.match.away);

  const data = query.data?.data;
  const meetings = data?.meetings;
  const list = meetings?.status === "available" ? (meetings.data ?? []) : [];
  const retry = () => void query.refetch();

  return (
    <section className={CARD} aria-labelledby="h2h-title">
      <div className="flex flex-col gap-1">
        <h2 id="h2h-title" className="text-subtitle font-bold">상대 전적</h2>
        {data && <p className="text-small text-fg-secondary">
          {`친선 제외 · 최근 공식 맞대결 ${list.length}경기`}
        </p>}
      </div>
      {query.isError && data && (
        <p role="alert" className="text-small text-warning">
          최신 상대 전적으로 갱신하지 못했습니다. 마지막으로 확인한 정보를 보여줍니다.
          <Button variant="secondary" onClick={retry}>다시 확인</Button>
        </p>
      )}
      {!data ? (
        <DataState
          status={query.isPending ? "loading" : "error"}
          error={query.error}
          onRetry={retry}
          errorTitle="상대 전적을 불러오지 못했습니다"
          loadingFallback={<Skeleton className="h-40 w-full" />}
        />
      ) : list.length ? (
        <>
          {/* PC [날짜 110 | 대회 180 | 결과], mobile [날짜·대회 94 | 결과] (Figma 63:1909 / 63:2116).
              This match's home team is always left, with the score turned to match. */}
          <table className="w-full table-fixed text-left text-label text-fg">
            <caption className="sr-only">{`최근 공식 맞대결, 스코어는 ${home} 기준`}</caption>
            <thead className="bg-subtle text-small font-medium text-fg-muted">
              <tr>
                <th scope="col" className="w-[94px] p-2.5 font-medium lg:w-[110px]">날짜</th>
                <th scope="col" className="hidden w-[180px] p-2.5 font-medium lg:table-cell">대회</th>
                <th scope="col" className="p-2.5 text-center font-medium">결과</th>
              </tr>
            </thead>
            <tbody>
              {list.map((meeting, index) => {
                const competition = competitionName({
                  nameKo: meeting.competition,
                  shortName: meeting.competition,
                });
                return (
                  <tr key={index} className="border-line not-last:border-b">
                    <td className="h-14 px-2.5 py-1 align-middle">
                      <span className="block whitespace-nowrap">
                        {meeting.kickoffDateKst.replaceAll("-", ".")}
                      </span>
                      <span className="block break-keep [overflow-wrap:anywhere] lg:hidden">{competition}</span>
                    </td>
                    <td className="hidden h-14 px-2.5 py-1 align-middle break-keep lg:table-cell">{competition}</td>
                    <td className="h-14 px-2.5 py-1 text-center align-middle font-bold break-keep text-action [overflow-wrap:anywhere]">
                      {`${home} ${score(meeting)} ${away}`}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {meetings?.summary && (
            <ul className="flex flex-wrap gap-x-2 gap-y-1.5" aria-label="맞대결 요약">
              <li><Badge>{`${home} ${meetings.summary.homeWins}승`}</Badge></li>
              <li><Badge>{`${meetings.summary.draws}무`}</Badge></li>
              <li><Badge>{`${away} ${meetings.summary.awayWins}승`}</Badge></li>
            </ul>
          )}
        </>
      ) : meetings?.status === "unavailable" ? (
        <StateMessage
          tone="error"
          title="상대 전적을 불러오지 못했습니다"
          description="잠시 후 다시 확인해 주세요."
          action={<Button onClick={retry}>다시 확인</Button>}
        />
      ) : (
        <StateMessage title="맞대결 기록이 없습니다" description="두 팀의 최근 공식 맞대결이 없습니다." />
      )}
    </section>
  );
}
