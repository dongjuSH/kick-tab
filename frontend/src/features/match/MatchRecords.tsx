"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { PlayerPhoto, TeamCrest } from "@/components/common/TeamCrest";
import { Button } from "@/components/ui/Button";
import { DataState, StateMessage } from "@/components/ui/DataState";
import { Skeleton } from "@/components/ui/Skeleton";
import { Tabs, tabId, tabPanelId, type TabItem } from "@/components/ui/Tabs";
import { cx } from "@/components/ui/cx";
import type {
  BlockStatus,
  MatchEvent,
  MatchInfo,
  MatchRecords as Records,
  PlayerRating,
  StatRow,
  TeamRef,
} from "@/lib/api/types";
import { MISSING, formatKstTime } from "@/lib/format/kst";
import { teamName } from "@/lib/format/match";
import { EventIcon, KickIcon } from "./icons";
import {
  eventKind,
  eventParts,
  eventText,
  hasShootoutScore,
  minuteText,
  statLabel,
  statShares,
  statValue,
  timelineRows,
  type ShootoutKick,
  type ShootoutRound,
} from "./model";
import { LineupState, LineupsView } from "./LineupPitch";
import { MatchVideoPanel, type DirectOpen } from "./MatchVideoPanel";
import { matchRecordsQuery } from "./queries";

// Tab order (2026-12-14, Figma 963:21865): lineup, timeline, team stats, video. Player ratings
// live in the lineup tab; the video tab is drawn while videos are on, open only with a video.
export const RECORD_TABS = [
  { value: "lineups", label: "라인업" },
  { value: "timeline", label: "타임라인" },
  { value: "stats", label: "팀 통계" },
  { value: "video", label: "영상" },
] as const;
export type RecordTab = (typeof RECORD_TABS)[number]["value"];
type BlockTab = Exclude<RecordTab, "video">;

/** The tabs a match shows (2026-12-22, Codex N3): the video tab wherever the server draws it
 * (switch on, live or finished), dimmed unless a video can be shown (normal finish, a published
 * video). A server from before then sends only `videoAvailable`. */
export function recordTabsFor(info: MatchInfo): TabItem<RecordTab>[] {
  const drawn = info.videoTabShown ?? info.videoAvailable;
  return RECORD_TABS.flatMap((item): TabItem<RecordTab>[] =>
    item.value !== "video" ? [{ ...item }] : drawn ? [{ ...item, disabled: !info.videoAvailable }] : [],
  );
}

/** A `?tab=` that may be shown: in the list and not dimmed (a dimmed tab never opens by address). */
export function openRecordTab(tabs: readonly TabItem<RecordTab>[], tab: RecordTab | null): tab is RecordTab {
  return tab !== null && tabs.some((item) => item.value === tab && !item.disabled);
}

const NOTE = "pt-4 break-keep text-small text-fg-muted";
const NOTE_LINK = "underline underline-offset-2";

/** Under the record tabs (Figma 963:21860): why the video tab is dimmed (focus never reaches
 * it), or, without consent buttons, what opening it does (privacy policy 2026-12-30, 6.5 N1). */
function VideoNote({ info, tabs }: { info: MatchInfo; tabs: readonly TabItem<RecordTab>[] }) {
  const video = tabs.find((item) => item.value === "video");
  if (!video) return null;
  if (video.disabled) return <p className={NOTE}>영상: 공개된 공식 영상이 없습니다</p>;
  if (!info.videoDirectOpen) return null;
  return (
    <p className={NOTE}>
      &lsquo;영상&rsquo; 탭을 열면 YouTube 플레이어를 불러오며, Google이 이용 정보를 직접 수집할 수 있습니다. 영상
      탭을 여는 것은{" "}
      <a href="https://www.youtube.com/t/terms" target="_blank" rel="noopener noreferrer" className={NOTE_LINK}>
        YouTube 서비스 약관
      </a>
      과{" "}
      <Link href="/privacy#article-6" className={NOTE_LINK}>
        KickTab 개인정보 처리방침(제6조)
      </Link>
      에 동의하는 것으로 봅니다.
    </p>
  );
}

/** Without a usable `?tab=`: the lineup when it is provided, otherwise the timeline. */
export function defaultRecordTab(records: Records): RecordTab {
  return records.lineups.status === "available" && records.lineups.data?.length ? "lineups" : "timeline";
}

const BLOCK_OF: Record<BlockTab, keyof Records> = {
  timeline: "events",
  stats: "statistics",
  lineups: "lineups",
};
const BLOCK_NAME: Record<BlockTab, string> = {
  timeline: "타임라인",
  stats: "팀 통계",
  lineups: "라인업",
};

const CARD = "flex flex-col gap-4 rounded-card border border-line bg-surface kt-card-pad";

interface Names {
  home: string;
  away: string;
}

interface Teams {
  home: TeamRef;
  away: TeamRef;
}

function BlockMessage({ tab, status, onRetry }: { tab: BlockTab; status: BlockStatus; onRetry: () => void }) {
  if (status === "unavailable") {
    return (
      <StateMessage
        tone="error"
        title="기록을 불러오지 못했습니다"
        description="잠시 후 다시 확인해 주세요. 다른 영역은 계속 볼 수 있습니다."
        action={<Button onClick={onRetry}>다시 확인</Button>}
      />
    );
  }
  if (status === "not_yet") return <StateMessage title="경기 시작 후 제공됩니다" />;
  return (
    <StateMessage
      title="제공되지 않는 정보입니다"
      description={`이 경기는 데이터 제공사가 ${BLOCK_NAME[tab]} 정보를 제공하지 않습니다.`}
    />
  );
}

// Home column | minute on the centre line (56px) | away column (MAT-002, Figma 161:4161 /
// 52:151, mobile 161:5190 / 52:404). The rows are 52px high at least, items centred.
const SIDE = "flex min-h-[52px] min-w-0 flex-1 items-center gap-2";
const CENTRE = "relative flex w-14 shrink-0 flex-col items-center justify-center bg-surface text-center";

// Head row: each team centred in its column — crest above the name (13px) on mobile, beside
// it (14px) on PC (Figma 52:404 / 52:151).
function TimelineTeam({ team }: { team: TeamRef }) {
  const name = teamName(team);
  return (
    <span className="flex min-w-0 flex-1 flex-col items-center justify-center gap-1 lg:flex-row">
      <TeamCrest src={team.crestUrl} name={name} size={20} />
      <span className="min-w-0 text-center text-label break-keep text-fg [overflow-wrap:anywhere] lg:text-body">
        {name}
      </span>
    </span>
  );
}

function EventBody({ event, align }: { event: MatchEvent; align: "end" | "start" }) {
  const icon = (
    <span className="grid size-4 shrink-0 place-items-center">
      <EventIcon kind={eventKind(event)} />
    </span>
  );
  // Korean names wrap by word (break-keep); the people part is one inline block, so when the
  // row is too narrow the whole name moves below "종류 ·" (04 4, Figma 52:404). A single word
  // wider than the column still breaks inside it (overflow-wrap:anywhere).
  const { kind, people } = eventParts(event);
  const text = (
    <span
      className={cx(
        "min-w-0 text-label break-keep text-fg [overflow-wrap:anywhere]",
        align === "end" ? "flex-1 text-right" : "flex-1",
      )}
    >
      {kind && people ? (
        <>
          {`${kind} · `}
          <span className="inline-block max-w-full">{people}</span>
        </>
      ) : (
        // Nothing to split (no kind or no people, e.g. an empty provider detail): the joined
        // sentence, so a name given alone is never dropped (Codex N1).
        eventText(event)
      )}
    </span>
  );
  return align === "end" ? (
    <>
      {text}
      {icon}
    </>
  ) : (
    <>
      {icon}
      {text}
    </>
  );
}

function Minute({ minute, note }: { minute: string; note?: string }) {
  return (
    <span className={CENTRE}>
      <span className="whitespace-nowrap text-body text-action">{minute}</span>
      {note && <span className="w-14 text-[10px] leading-5 text-fg">{note}</span>}
    </span>
  );
}

const KICKER = "flex min-w-0 flex-1 items-center gap-2";

/** One side of a round: the icon next to the round number, the name outside it. The result is
 * read out; a kick without a name shows its icon only, a side without a kick stays empty. */
function Kicker({ kick, side, team }: { kick: ShootoutKick | null; side: "home" | "away"; team: string }) {
  if (!kick) return <span className={KICKER} />;
  const home = side === "home";
  return (
    <span className={cx(KICKER, !home && "flex-row-reverse")}>
      <span
        className={cx(
          "min-w-0 flex-1 text-label break-keep text-fg [overflow-wrap:anywhere]",
          home && "text-right",
        )}
      >
        <span className="sr-only">{`${team}, `}</span>
        {kick.player}
        <span className="sr-only">{`${kick.player ? " " : "선수 이름 미제공 "}${kick.scored ? "성공" : "실축"}, `}</span>
      </span>
      <span className="grid size-4 shrink-0 place-items-center">
        <KickIcon scored={kick.scored} />
      </span>
    </span>
  );
}

/** The shootout apart from the match (Figma 1064:32550, mobile 1064:33326): its score and one
 * line per round, latest on top; the score with a note when there is no whole record of kicks. */
function Shootout({ score, rounds, over, teams }: {
  score: string | null;
  rounds: ShootoutRound[];
  over: boolean;
  teams: Teams;
}) {
  return (
    <div className="flex flex-col items-center gap-1 rounded-control bg-subtle p-3">
      <p className="text-body font-bold text-fg">{score ? `승부차기 ${score}` : "승부차기"}</p>
      {rounds.length > 0 ? (
        <ol className="flex w-full flex-col gap-1">
          {rounds.map(({ round, home, away }) => (
            <li key={round} className="flex min-h-8 items-center gap-2">
              <span className="sr-only">{`${round}번째 키커, `}</span>
              <Kicker kick={home} side="home" team={teamName(teams.home)} />
              <span aria-hidden className="w-6 shrink-0 text-center text-small text-fg-muted">
                {round}
              </span>
              <Kicker kick={away} side="away" team={teamName(teams.away)} />
            </li>
          ))}
        </ol>
      ) : (
        over && <p className="text-center text-small break-keep text-fg-secondary">세부 기록이 제공되지 않았습니다</p>
      )}
    </div>
  );
}

/**
 * Timeline, latest first: home events left (icon toward the centre line), away events
 * right, the minute on the centre line, and period rows (status on top, '전반 종료', …)
 * on the line (`timelineRows`). An event whose team the provider did not give stays in
 * the middle as '소속 미확인' — it is never assigned to a side (MAT-002). Each row names
 * its team for screen readers, since the column alone carries it.
 */
function Timeline({ events, info, teams }: { events: MatchEvent[]; info: MatchInfo; teams: Teams }) {
  // Without events the period rows (e.g. '45′ 전반 종료') still show (user decision 2026-11-22).
  const rows = timelineRows(events, info);
  if (rows.length === 0) return <StateMessage title="아직 기록된 이벤트가 없습니다" />;
  return (
    <div className="flex flex-col">
      <div aria-hidden className="flex min-h-11 items-center gap-1 lg:min-h-7">
        <TimelineTeam team={teams.home} />
        <span className="w-14 shrink-0 text-center text-body text-fg">시간</span>
        <TimelineTeam team={teams.away} />
      </div>
      <ol className="relative">
        <span aria-hidden className="absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-line" />
        {rows.map((row, index) => {
          if (row.kind === "period") {
            return (
              <li key={index} className="relative flex min-h-[52px] justify-center">
                <Minute minute={row.minute} note={row.label} />
              </li>
            );
          }
          if (row.kind === "shootout") {
            return (
              <li key={index} className="relative">
                <Shootout
                  score={row.score}
                  rounds={row.rounds}
                  over={info.match.status === "finished"}
                  teams={teams}
                />
              </li>
            );
          }
          const { event } = row;
          if (!event.side) {
            // Figma 52:151: only the minute and '소속 미확인' on the line; the event is read out.
            return (
              <li key={index} className="relative flex min-h-[52px] justify-center">
                <span className="sr-only">{`소속 미확인, ${eventText(event)}, `}</span>
                <Minute minute={minuteText(event)} note="소속 미확인" />
              </li>
            );
          }
          const home = event.side === "home";
          return (
            // Minute and text share one centre line however many lines the text takes, with
            // room between long rows (2026-12-04 사용자 검수; 1024px wraps them too).
            <li key={index} className="relative flex items-center gap-2 py-1">
              <span className="sr-only">{`${teamName(teams[event.side])}, `}</span>
              <span className={cx(SIDE, "justify-end")}>{home && <EventBody event={event} align="end" />}</span>
              <span className="flex min-h-[52px] items-center">
                <Minute minute={minuteText(event)} />
              </span>
              <span className={SIDE}>{!home && <EventBody event={event} align="start" />}</span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function StatBar({ row }: { row: StatRow }) {
  const shares = statShares(row);
  if (!shares) return null;
  return (
    <div aria-hidden className="flex h-1 gap-1">
      <div className="rounded-full bg-action" style={{ flexGrow: shares.home, flexBasis: 0 }} />
      <div className="rounded-full bg-line-strong" style={{ flexGrow: shares.away, flexBasis: 0 }} />
    </div>
  );
}

function Statistics({ rows, names }: { rows: StatRow[]; names: Names }) {
  return (
    <div className="flex flex-col gap-4">
      <div className="flex justify-between text-small font-bold">
        <span className="break-keep [overflow-wrap:anywhere] text-action">{names.home}</span>
        <span className="break-keep [overflow-wrap:anywhere] text-fg">{names.away}</span>
      </div>
      <dl className="flex flex-col gap-4">
        {rows.map((row) => (
          <div key={row.key} className="flex flex-col gap-2">
            <div className="flex items-center gap-2">
              <dd className="w-16 text-body font-bold text-action">{statValue(row.home, row.percent)}</dd>
              <dt className="min-w-0 flex-1 text-center text-small text-fg-secondary">{statLabel(row)}</dt>
              <dd className="w-16 text-right text-body font-bold text-fg">{statValue(row.away, row.percent)}</dd>
            </div>
            <StatBar row={row} />
          </div>
        ))}
      </dl>
    </div>
  );
}

/**
 * Lineup tab (04 7): the pitch and lists when the lineup is there; otherwise its state
 * (Figma 838:19030) and, when the provider still gave ratings, the ratings by team.
 */
function LineupsPanel({
  info,
  records,
  names,
  onRetry,
}: {
  info: MatchInfo;
  records: Records;
  names: Names;
  onRetry: () => void;
}) {
  const lineups = records.lineups.status === "available" ? (records.lineups.data ?? []) : [];
  const match = { id: info.match.id, seasonLabel: info.seasonLabel };
  const ratings = records.players.status === "available" ? (records.players.data ?? []) : [];
  const empty = (
    <div className="flex flex-col gap-4">
      <LineupState status={records.lineups.status} onRetry={onRetry} />
      {ratings.length > 0 && <Ratings players={ratings} names={names} />}
    </div>
  );
  return <LineupsView lineups={lineups} match={match} names={names} empty={empty} />;
}

function RatingCard({ name, players }: { name: string; players: PlayerRating[] }) {
  return (
    <section className="flex min-w-0 flex-col rounded-control bg-canvas p-3">
      <div className="flex items-baseline justify-between gap-2 pb-2">
        <h3 className="min-w-0 text-body font-bold break-keep [overflow-wrap:anywhere] text-fg">{name}</h3>
        <span className="text-caption text-fg-muted" aria-hidden>평점</span>
      </div>
      {players.length ? (
        <ol aria-label={`${name} 선수 평점, 높은 순`}>
          {players.map((player, index) => (
            <li
              key={`${player.playerId}-${index}`}
              className="flex items-center gap-2 border-b border-line py-1.5 text-body last:border-b-0"
            >
              <PlayerPhoto src={player.photoUrl} name={player.name} size={20} />
              <span className="min-w-0 flex-1 break-keep [overflow-wrap:anywhere] text-fg">{player.name}</span>
              <span className="font-bold text-action">
                <span className="sr-only">평점 </span>
                {player.rating === null ? MISSING : player.rating.toFixed(1)}
              </span>
            </li>
          ))}
        </ol>
      ) : (
        <p className="py-1.5 text-small text-fg-muted">제공된 선수 평점이 없습니다.</p>
      )}
    </section>
  );
}

/** Provider player ratings by team, home left and away right on PC (Figma 94:4418). */
function Ratings({ players, names }: { players: PlayerRating[]; names: Names }) {
  const sides = ["home", "away"] as const;
  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 lg:grid-cols-2 lg:items-start">
        {sides.map((side) => (
          <RatingCard key={side} name={names[side]} players={players.filter((p) => p.side === side)} />
        ))}
      </div>
      <p className="text-small text-fg-muted">미제공 평점은 —로 표시합니다.</p>
    </div>
  );
}

function Panel({
  tab,
  info,
  records,
  names,
  teams,
  onRetry,
  direct = null,
}: {
  tab: RecordTab;
  info: MatchInfo;
  records: Records;
  names: Names;
  teams: Teams;
  onRetry: () => void;
  direct?: DirectOpen | null;
}) {
  if (tab === "video") return <MatchVideoPanel fixtureId={info.match.id} direct={direct} />;
  if (tab === "lineups") return <LineupsPanel info={info} records={records} names={names} onRetry={onRetry} />;
  const block = records[BLOCK_OF[tab]];
  // A shootout score is the match's own: it shows even when no event was provided (Codex N17).
  if (tab === "timeline" && block.status === "not_provided" && hasShootoutScore(info)) {
    return <Timeline events={[]} info={info} teams={teams} />;
  }
  if (block.status !== "available" || !block.data) {
    return <BlockMessage tab={tab} status={block.status} onRetry={onRetry} />;
  }
  switch (tab) {
    case "timeline":
      return <Timeline events={records.events.data ?? []} info={info} teams={teams} />;
    default:
      return <Statistics rows={records.statistics.data ?? []} names={names} />;
  }
}

const loading = (
  <div className="flex flex-col gap-3">
    <Skeleton className="h-11 w-80 max-w-full" />
    <Skeleton className="h-5 w-full" />
    <Skeleton className="h-5 w-4/5" />
  </div>
);

/**
 * Match records (MAT-002·004, Figma 52:151 / 161:4161, mobile 52:404 / 161:5190).
 * Live and finished matches: three tabs (ratings inside the lineup tab); abandoned matches: timeline only. A missing block
 * says so in its tab (domestic cups often have goals only). Shown from kickoff on only:
 * before kickoff there is no lineup area and no request (MAT-004 rule 4). While live the
 * header shows when the records were last updated.
 *
 * Refresh follows the match query only (`infoUpdatedAt` = its last successful update):
 * one read per update while live, one read when the status changes (kickoff, finish,
 * stop, resume). There is no second timer, so a finish never reads the record twice.
 */
export function MatchRecords({
  info,
  infoUpdatedAt,
  tab,
  onTab,
  onTabReset,
}: {
  info: MatchInfo;
  infoUpdatedAt: number;
  /** From `?tab=`; null when the URL names no tab (or an unknown one). */
  tab: RecordTab | null;
  onTab: (tab: RecordTab) => void;
  /** Drops `?tab=` from the address (replace), leaving the other parameters. */
  onTabReset: () => void;
}) {
  const query = useQuery(matchRecordsQuery(info.match));
  const status = info.match.status;
  const seen = useRef({ status, infoUpdatedAt });
  const { refetch } = query;
  useEffect(() => {
    const before = seen.current;
    if (before.status === status && before.infoUpdatedAt === infoUpdatedAt) return;
    seen.current = { status, infoUpdatedAt };
    if (before.status !== status) {
      // Keep the cached blocks visible; a read already running may predate the change.
      void refetch();
    } else if (status === "live") {
      void refetch({ cancelRefetch: false });
    }
  }, [status, infoUpdatedAt, refetch]);
  const idBase = useId();
  const names = { home: teamName(info.match.home), away: teamName(info.match.away) };
  const teams = { home: info.match.home, away: info.match.away };
  const retry = () => void query.refetch();
  // The default tab is decided once, from the first records shown (the tabs are drawn only
  // then, so no other tab ever flashes first); a lineup arriving later never moves it.
  const [firstDefault, setFirstDefault] = useState<RecordTab | null>(null);
  const records0 = query.data?.data;
  if (records0 && firstDefault === null) setFirstDefault(defaultRecordTab(records0));

  // Without consent buttons the player loads only for a tab the visitor picked here (6.5 N1):
  // the tabs then select on Enter, Space or a click, never on an arrow key.
  const [pickedVideo, setPickedVideo] = useState(false);
  const pick = (value: RecordTab) => {
    setPickedVideo(value === "video");
    onTab(value);
  };
  const direct: DirectOpen | null = info.videoDirectOpen
    ? { picked: pickedVideo, onOpen: () => setPickedVideo(true) }
    : null;
  const activation = info.videoDirectOpen ? "manual" : "auto";
  // `?tab=video` with no video to show — by address, or the one being watched was taken down or
  // the switch turned off (Codex N3): the address loses only that value and, when focus was in
  // the card (the now dimmed tab or the panel that went away), it returns to the selected tab.
  const videoClosed = tab === "video" && !info.videoAvailable;
  const watched = useRef(false);
  const card = useRef<HTMLElement>(null);
  useEffect(() => {
    if (tab === "video" && info.videoAvailable) watched.current = true;
    if (!videoClosed) return;
    onTabReset();
    const active = watched.current ? document.activeElement : undefined;
    if (active !== undefined && (!active || active === document.body || card.current?.contains(active))) {
      card.current?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus();
    }
    watched.current = false;
  }, [tab, info.videoAvailable, videoClosed, onTabReset]);

  if (!query.data) {
    const failure = (
      <DataState
        status={query.isPending ? "loading" : "error"}
        error={query.error}
        onRetry={retry}
        errorTitle="경기 기록을 불러오지 못했습니다"
        loadingFallback={loading}
      />
    );
    // Codex N7: a records failure stays inside the record tabs; the video tab still opens.
    if (query.isPending || !info.videoAvailable || info.match.status === "abandoned") {
      return <section className={CARD}>{failure}</section>;
    }
    const failedTabs = recordTabsFor(info);
    const failedShown: RecordTab = openRecordTab(failedTabs, tab) ? tab : "timeline";
    return (
      <section ref={card} className={cx(CARD, "gap-0")} aria-labelledby={`${idBase}-title`}>
        <h2 id={`${idBase}-title`} className="pb-3 text-subtitle font-bold">경기 기록</h2>
        <Tabs
          items={failedTabs}
          value={failedShown}
          onChange={pick}
          label="경기 기록"
          idBase={idBase}
          fill="mobile"
          activation={activation}
        />
        <div
          role="tabpanel"
          id={tabPanelId(idBase, failedShown)}
          aria-labelledby={tabId(idBase, failedShown)}
          tabIndex={0}
          className="pt-4"
        >
          {failedShown === "video" ? <MatchVideoPanel fixtureId={info.match.id} direct={direct} /> : failure}
        </div>
        <VideoNote info={info} tabs={failedTabs} />
      </section>
    );
  }
  const records = query.data.data;

  // MAT-001: a stopped match exposes its provided timeline, not the other record tabs.
  if (info.match.status === "abandoned") {
    return (
      <section className={CARD} aria-label="경기 기록">
        <h2 className="text-subtitle font-bold">타임라인</h2>
        {query.isError && <RefreshFailure onRetry={retry} />}
        <Panel tab="timeline" info={info} records={records} names={names} teams={teams} onRetry={retry} />
      </section>
    );
  }

  const tabs = recordTabsFor(info);
  const fallback = firstDefault ?? defaultRecordTab(records);
  const shown: RecordTab = openRecordTab(tabs, tab) ? tab : fallback;

  const statuses = [records.events, records.statistics, records.lineups, records.players].map((b) => b.status);
  if (statuses.every((s) => s === "not_provided") && !info.videoAvailable && !hasShootoutScore(info)) {
    return (
      <section className="flex flex-col gap-2 rounded-card bg-surface kt-card-pad">
        {query.isError && <RefreshFailure onRetry={retry} />}
        <h2 className="text-lead font-bold">경기 기록 미제공</h2>
        <p className="text-body text-fg-secondary">제공되지 않은 타임라인·통계·라인업·선수 평점은 표시하지 않습니다.</p>
      </section>
    );
  }
  const partial = statuses.some((s) => s === "not_provided");
  const updatedAt = query.data.meta.updatedAt;

  return (
    <section ref={card} className={cx(CARD, "gap-0")} aria-labelledby={`${idBase}-title`}>
      <div className="flex items-baseline justify-between gap-3 pb-3">
        <h2 id={`${idBase}-title`} className="text-subtitle font-bold">경기 기록</h2>
        {info.match.status === "live" && updatedAt && (
          <p className="text-small text-fg-muted">{`마지막 갱신 ${formatKstTime(updatedAt)}`}</p>
        )}
      </div>
      <Tabs
        items={tabs}
        value={shown}
        onChange={pick}
        label="경기 기록"
        idBase={idBase}
        fill="mobile"
        activation={activation}
      />
      {query.isError && <RefreshFailure onRetry={retry} />}
      {partial && (
        <p className="mt-4 rounded-control bg-subtle px-3 py-2 text-small text-fg-secondary">
          일부 기록이 제공되지 않습니다. 확인된 정보는 계속 볼 수 있습니다.
        </p>
      )}
      <div
        role="tabpanel"
        id={tabPanelId(idBase, shown)}
        aria-labelledby={tabId(idBase, shown)}
        tabIndex={0}
        className="pt-4"
      >
        <Panel tab={shown} info={info} records={records} names={names} teams={teams} onRetry={retry} direct={direct} />
      </div>
      <VideoNote info={info} tabs={tabs} />
    </section>
  );
}

function RefreshFailure({ onRetry }: { onRetry: () => void }) {
  return (
    <div role="alert" className="mt-3 rounded-control bg-warning-bg p-3 text-small text-warning">
      최신 기록으로 갱신하지 못했습니다. 마지막으로 확인한 기록을 보여줍니다.
      <Button variant="secondary" onClick={onRetry}>다시 확인</Button>
    </div>
  );
}
