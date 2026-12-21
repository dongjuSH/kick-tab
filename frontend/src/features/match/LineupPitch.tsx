"use client";

import { useId, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { cx } from "@/components/ui/cx";
import type { BlockStatus, LineupPlayer, TeamLineup } from "@/lib/api/types";
import { MISSING } from "@/lib/format/kst";
import { LineupIcon } from "./LineupIcon";
import { PlayerRecordDialog, type RecordMatch } from "./PlayerRecordDialog";
import {
  type Kit,
  absenceText,
  lineupGridOk,
  pitchPlayers,
  playerKey,
  ratingTier,
  recordButtonLabel,
  shirtOutline,
  slotPosition,
  substituteTimes,
  substitutionsOf,
  teamKits,
} from "./lineup";
import { minuteText, positionText } from "./model";

type Side = "home" | "away";
interface Names {
  home: string;
  away: string;
}

// ---- small parts (Figma components: Lineup Shirt, Rating Badge) -----------------------------

/** Our own shirt drawing in the team colour (no real kit images, Figma KickTab/Lineup Shirt). */
function Shirt({ kit, number }: { kit: Kit; number: number | null }) {
  // 30px with an 11.5px number on mobile (836:24588), 36px with 14px on PC (836:8465).
  return (
    <span aria-hidden className="relative block size-[30px] shrink-0 lg:size-9">
      <svg viewBox="0 0 36 36" className="absolute inset-0 size-full" focusable="false">
        <path
          d="M12 3L6 5.5L1.5 12L6.5 16L9 14V33H27V14L29.5 16L34.5 12L30 5.5L24 3C23 6 21 7.5 18 7.5C15 7.5 13 6 12 3Z"
          fill={kit.primary}
          stroke={shirtOutline(kit)}
          strokeWidth="1.2"
          strokeLinejoin="round"
        />
      </svg>
      <span
        className="absolute inset-x-0 top-[11.5px] text-center text-[11.5px] leading-[13px] font-bold lg:top-[14px] lg:text-[14px] lg:leading-4"
        style={{ color: kit.number }}
      >
        {number ?? ""}
      </span>
    </span>
  );
}

const TIER_CLASS = {
  top: "bg-action",
  good: "bg-live",
  fair: "bg-warning",
  low: "bg-error",
} as const;

/** Provider rating, 11px bold on its tier colour; "—" when not provided (Figma Rating Badge). */
export function RatingBadge({ rating }: { rating: number | null }) {
  if (rating === null) {
    return (
      <span className="rounded-[4px] bg-subtle px-1 text-[11px] leading-4 font-bold text-fg-secondary">{MISSING}</span>
    );
  }
  return (
    <span className={cx("rounded-[4px] px-1 text-[11px] leading-4 font-bold text-fg-inverse", TIER_CLASS[ratingTier(rating)])}>
      {rating.toFixed(1)}
    </span>
  );
}

// ---- pitch ---------------------------------------------------------------------------------

interface PitchEntry {
  side: Side;
  player: LineupPlayer;
  x: number;
  y: number;
  rowSize: number;
}

/** Opens the record window of a player; the button gets the focus back when it closes. */
type OpenRecord = (side: Side, player: LineupPlayer) => void;

function openFrom(event: MouseEvent<HTMLButtonElement>, open: () => void) {
  // Safari does not focus a clicked button: the dialog returns to whatever is focused now.
  event.currentTarget.focus();
  open();
}

/** An event icon; two or more of a kind are one group with the real count. */
function CountedIcon({ kind, count }: { kind: "goal" | "assist"; count: number }) {
  if (count < 2) return <LineupIcon kind={kind} />;
  return (
    <span
      className={cx(
        "flex h-3.5 shrink-0 items-center gap-px rounded-control pr-1 text-[10px] leading-none font-bold tabular-nums",
        kind === "goal" ? "bg-white text-[#0f172a]" : "bg-[#eff6ff] text-[#2563eb]",
      )}
    >
      <LineupIcon kind={kind} />
      {count}
    </span>
  );
}

/** Width of the icon row in px (14px icons, 22px groups, 2px gaps). A mobile slot in a row of
 * five is 47px wide on a 320px screen: what does not fit there goes beside the shirt. */
const MOBILE_ROW = 46;

/**
 * One starter on the pitch (Figma 1013:23737 PC / 1013:23738 mobile): goals, assists and
 * cards above the shirt, substitutions on its right shoulder, then the rating and the name
 * with the captain mark. The whole slot opens the player's record window.
 */
function PitchPlayer({
  entry,
  kit,
  prematch,
  onOpen,
}: {
  entry: PitchEntry;
  kit: Kit;
  /** Before kickoff (Figma 1013:23739): no rating or event icons exist yet. */
  prematch: boolean;
  onOpen: OpenRecord;
}) {
  const { player } = entry;
  const { stats } = player;
  const goals = stats.goals ?? 0;
  const assists = stats.assists ?? 0;
  const cards: ("yellow" | "red")[] = [];
  if (stats.yellowCards) cards.push("yellow");
  if (stats.redCards) cards.push("red");
  const widths = [goals, assists].filter(Boolean).map((n) => (n > 1 ? 22 : 14)).concat(cards.map(() => 14));
  const crowded = widths.reduce((sum, width) => sum + width + 2, -2) > MOBILE_ROW;
  // The last two at most: off on the left, back on at the right for a returning starter.
  const subs = substitutionsOf(player).slice(-2);
  return (
    <div
      className={cx(
        // Fixed by the shirt, not by the middle of the slot: a two-line name or a missing
        // rating must not move one shirt out of its row.
        "absolute flex -translate-x-1/2 justify-center",
        prematch ? "-translate-y-6 lg:-translate-y-7" : "-translate-y-[41px] lg:-translate-y-11",
      )}
      style={{
        left: `${entry.x * 100}%`,
        top: `${entry.y * 100}%`,
        width: `min(var(--kt-slot), calc(100% / ${entry.rowSize} - 4px))`,
      }}
    >
      <button
        type="button"
        data-player={playerKey(entry.side, player)}
        aria-label={recordButtonLabel(player)}
        aria-haspopup="dialog"
        onClick={(event) => openFrom(event, () => onOpen(entry.side, player))}
        className="relative flex w-full cursor-pointer flex-col items-center gap-0.5 rounded-[7px] focus-visible:shadow-[0_0_0_5px_#fff] focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-action"
      >
        {!prematch && (
          <span aria-hidden className="flex h-3.5 w-full items-center justify-center gap-0.5">
            {goals > 0 && <CountedIcon kind="goal" count={goals} />}
            {assists > 0 && <CountedIcon kind="assist" count={assists} />}
            {cards.length > 0 && (
              <span className={cx("gap-0.5", crowded ? "hidden lg:flex" : "flex")}>
                {cards.map((card) => <LineupIcon key={card} kind={card} />)}
              </span>
            )}
          </span>
        )}
        <span aria-hidden className="relative flex w-full justify-center">
          <Shirt kit={kit} number={player.number} />
          {crowded && cards.length > 0 && (
            <span className="absolute right-[calc(50%+9px)] bottom-0 flex flex-col lg:hidden">
              {cards.map((card) => <LineupIcon key={card} kind={card} />)}
            </span>
          )}
          {subs.length > 0 && (
            <span
              className={cx(
                "absolute top-0 flex",
                subs.length > 1 ? "right-0 lg:right-auto lg:left-[calc(50%+9px)]" : "left-[calc(50%+9px)]",
              )}
            >
              {subs.map((event, index) => (
                <LineupIcon key={index} kind={event.kind === "sub_in" ? "subIn" : "subOut"} />
              ))}
            </span>
          )}
        </span>
        <span aria-hidden className="flex w-full flex-col items-center gap-0.5">
          {stats.rating !== null && <RatingBadge rating={stats.rating} />}
          <span className="line-clamp-2 w-full text-center text-small leading-4 font-medium break-words break-keep text-white">
            {stats.captain && <LineupIcon kind="captain" className="mr-[3px] inline-block align-[-2px]" />}
            {player.name}
          </span>
        </span>
      </button>
    </div>
  );
}

/** Pitch slot size per breakpoint: 64px mobile, 112px PC (narrower when a row is crowded).
 * The mobile pitch is 1120px high: names wrap to two lines at 64px and the rows of a back
 * four + three need ~100px each not to cover each other. */
const SLOT_VARS = "[--kt-slot:64px] lg:[--kt-slot:112px]";

/** The pitch drawing: grass stripes, lines, penalty and goal areas (Figma 1013:23737). The
 * areas are 10% and 4% of the whole pitch height: the frame is 12px inside it, so they are
 * sized from the pitch, not from the frame. With `half`, only that team's half shows (the
 * full drawing, clipped). */
function PitchLines({ half, prematch }: { half: Side | null; prematch: boolean }) {
  const area = "absolute left-1/2 -translate-x-1/2 border-[1.25px] border-[#9cbfa9]";
  return (
    <div aria-hidden className="absolute inset-0 overflow-hidden rounded-control">
      <div className={cx("absolute inset-x-0", half ? "h-[200%]" : "h-full", half === "away" ? "-top-full" : "top-0")}>
        {Array.from({ length: 5 }, (_, i) => (
          <div key={i} className="absolute inset-x-0 h-[10%] bg-[#29694a]" style={{ top: `${(2 * i + 1) * 10}%` }} />
        ))}
        <div className="absolute inset-3 border-[1.25px] border-[#9cbfa9]" />
        <div className="absolute inset-x-3 top-1/2 h-[1.25px] -translate-y-1/2 bg-[#9cbfa9]" />
        <div
          className={cx(
            "absolute top-1/2 left-1/2 -translate-1/2 rounded-full border-[1.25px] border-[#9cbfa9] lg:size-[110px]",
            prematch ? "size-[42px]" : "size-[72px]",
          )}
        />
        <div className="absolute inset-x-3 inset-y-0">
          <div className={cx(area, "top-3 h-[10%] w-[60%]")} />
          <div className={cx(area, "top-3 h-[4%] w-[28%]")} />
          <div className={cx(area, "bottom-3 h-[10%] w-[60%]")} />
          <div className={cx(area, "bottom-3 h-[4%] w-[28%]")} />
        </div>
      </div>
    </div>
  );
}

function Pitch({
  entries,
  kits,
  names,
  prematch,
  onOpen,
}: {
  entries: PitchEntry[];
  kits: Record<Side, Kit>;
  names: Names;
  prematch: boolean;
  onOpen: OpenRecord;
}) {
  const sides = [...new Set(entries.map((e) => e.side))];
  // One team only (the other is listed): its half of the pitch, half as high (no Figma frame;
  // an empty half would only push the list down).
  const half = sides.length === 1 ? sides[0] : null;
  const place = (entry: PitchEntry) =>
    half === null ? entry : { ...entry, y: half === "home" ? entry.y * 2 : (entry.y - 0.5) * 2 };
  return (
    <div
      role="group"
      aria-label={`선발 위치: ${sides.map((side) => names[side]).join(", ")}`}
      className={cx(
        "relative rounded-control bg-[#246044]",
        // Before kickoff the slots have no rating row: mobile 880px (Figma 894:1163).
        prematch
          ? half ? "h-[440px] lg:h-[550px]" : "h-[880px] lg:h-[1100px]"
          : half ? "h-[560px] lg:h-[550px]" : "h-[1120px] lg:h-[1100px]",
        SLOT_VARS,
      )}
    >
      <PitchLines half={half} prematch={prematch} />
      {entries.map((entry, index) => (
        <PitchPlayer
          key={`${playerKey(entry.side, entry.player)}-${index}`}
          entry={place(entry)}
          kit={kits[entry.side]}
          prematch={prematch}
          onOpen={onOpen}
        />
      ))}
    </div>
  );
}

// ---- team header, substitutes, roster ------------------------------------------------------

/** Both teams above the pitch (Figma 1013:23737): home on the left, away on the right, each
 * half of the width at most so that two long names wrap instead of meeting. */
function TeamHeaders({ lineups, names }: { lineups: TeamLineup[]; names: Names }) {
  return (
    <div className="grid grid-cols-2 gap-4 text-caption leading-4 font-medium break-keep [overflow-wrap:anywhere] text-fg-secondary">
      {lineups.map((lineup) => (
        <div
          key={lineup.side}
          className={cx("flex min-w-0 flex-col gap-0.5", lineup.side === "away" && "col-start-2 text-right")}
        >
          <h3>
            {names[lineup.side]}
            {/* "4-2-3-1" never breaks at its hyphens. */}
            {lineup.formation && <> · <span className="whitespace-nowrap">{lineup.formation}</span></>}
          </h3>
          <p>{`감독 ${lineup.coach ?? MISSING}`}</p>
        </div>
      ))}
    </div>
  );
}

const ROW =
  "flex w-full cursor-pointer items-center rounded-control text-left hover:bg-surface";

/** Number, name, position, when he came on (and went off), rating or why there is none.
 * Rows are 36px (user decision 2026-12-21): at 44px the players stood further apart than the team name above them. */
function SubstituteRow({ side, player, onOpen }: { side: Side; player: LineupPlayer; onOpen: OpenRecord }) {
  const absence = absenceText(player);
  return (
    <li>
      <button
        type="button"
        data-player={playerKey(side, player)}
        aria-label={recordButtonLabel(player)}
        aria-haspopup="dialog"
        onClick={(event) => openFrom(event, () => onOpen(side, player))}
        className={cx(ROW, "min-h-9 gap-1.5 py-0.5")}
      >
        <span className="w-5 shrink-0 text-center text-label font-medium text-fg-muted">{player.number ?? MISSING}</span>
        <span className={cx("min-w-0 flex-1 truncate text-body font-medium", absence ? "text-fg-secondary" : "text-fg")}>
          {player.name}
        </span>
        <span className="w-[22px] shrink-0 text-small text-fg-muted">{positionText(player.position)}</span>
        {absence === null ? (
          <>
            <span className="flex w-[54px] shrink-0 flex-col gap-0.5 text-small leading-4 text-fg-secondary tabular-nums">
              {substituteTimes(player).map((event, index) => (
                <span key={index} className="flex items-center gap-1 whitespace-nowrap">
                  <LineupIcon kind={event.kind === "sub_in" ? "subIn" : "subOut"} />
                  {minuteText(event)}
                </span>
              ))}
            </span>
            <span className="flex w-8 shrink-0 justify-end">
              {player.stats.rating === null ? (
                <span className="pr-2 text-small text-fg-muted">{MISSING}</span>
              ) : (
                <RatingBadge rating={player.stats.rating} />
              )}
            </span>
          </>
        ) : (
          // "출전 없음" ends where the ratings end; the empty time column gives longer texts room.
          <span className="w-[92px] shrink-0 text-right text-small text-fg-muted">{absence}</span>
        )}
      </button>
    </li>
  );
}

/** Substitutes of one team (Figma 1013:23737): the ones who came on first. */
function Substitutes({ lineup, name, onOpen }: { lineup: TeamLineup; name: string; onOpen: OpenRecord }) {
  const subs = [...lineup.substitutes].sort((a, b) => Number(absenceText(a) !== null) - Number(absenceText(b) !== null));
  return (
    <section className="flex min-w-0 flex-col rounded-[12px] bg-subtle px-3 pt-3 pb-2 lg:px-4">
      <h4 className="text-body font-bold break-keep [overflow-wrap:anywhere] text-fg">{name}</h4>
      {subs.length ? (
        <ul className="mt-2.5">
          {subs.map((player, index) => (
            <SubstituteRow
              key={`${playerKey(lineup.side, player)}-${index}`}
              side={lineup.side}
              player={player}
              onOpen={onOpen}
            />
          ))}
        </ul>
      ) : (
        <p className="py-2 text-small text-fg-muted">교체 명단이 제공되지 않았습니다.</p>
      )}
    </section>
  );
}

/** Starters of a team without trustworthy slots, as a list (Figma 838:19526). Ratings show
 * "—" when missing. */
function Roster({
  lineup,
  name,
  prematch,
  onOpen,
}: {
  lineup: TeamLineup;
  name: string;
  prematch: boolean;
  onOpen: OpenRecord;
}) {
  return (
    <section className="flex min-w-0 flex-col gap-3 rounded-[12px] bg-subtle p-4">
      <div className="flex flex-col gap-1">
        <h4 className="text-lead font-bold break-keep [overflow-wrap:anywhere] text-fg">{name}</h4>
        <p className="text-small text-action">{`선발 ${lineup.startXi.length}명 · ${lineup.formation ?? "포메이션 미제공"}`}</p>
      </div>
      <ol className="flex flex-col border-t border-line pt-2">
        {lineup.startXi.map((player, index) => (
          <li key={`${playerKey(lineup.side, player)}-${index}`}>
            <button
              type="button"
              data-player={playerKey(lineup.side, player)}
              aria-label={recordButtonLabel(player)}
              aria-haspopup="dialog"
              onClick={(event) => openFrom(event, () => onOpen(lineup.side, player))}
              className={cx(ROW, "min-h-11 gap-2 py-1 text-body")}
            >
              <span className="w-6 shrink-0 text-center text-small text-fg-muted">{player.number ?? MISSING}</span>
              <span className="min-w-0 flex-1 break-keep [overflow-wrap:anywhere] text-fg">{player.name}</span>
              <span className="shrink-0 text-small text-fg-muted">{positionText(player.position)}</span>
              {!prematch && <RatingBadge rating={player.stats.rating} />}
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}

// ---- states and the tab panel --------------------------------------------------------------

/** Lineup states (Figma 838:19030, KickTab/Lineup Data State 868:7908). */
export function LineupState({ status, onRetry }: { status: BlockStatus; onRetry: () => void }) {
  const [title, description] =
    status === "not_yet"
      ? ["공식 라인업을 기다리고 있습니다", "공개 여부는 대회·경기별로 다를 수 있습니다."]
      : status === "unavailable"
        ? ["라인업을 불러오지 못했습니다", "잠시 후 다시 시도해 주세요."]
        : ["이 경기의 라인업을 제공하지 않습니다", "제공된 경기 정보는 계속 확인할 수 있습니다."];
  return (
    <div className="flex flex-col items-start gap-2 rounded-control bg-subtle p-4" role={status === "unavailable" ? "alert" : undefined}>
      <p className="text-lead font-bold text-fg">{title}</p>
      <p className="text-body text-fg-secondary">{description}</p>
      {status === "unavailable" && (
        <Button variant="secondary" className="w-28" onClick={onRetry}>
          다시 시도
        </Button>
      )}
    </div>
  );
}

function Note({ children }: { children: ReactNode }) {
  return <p className="text-small text-fg-muted">{children}</p>;
}

/**
 * Lineup tab (04 stage 2, Figma 1013:23736): both teams' formation and coach, the pitch (home
 * on top), the substitutes, and one record window for whichever player is chosen. A team whose
 * slots fail `lineupGridOk` is listed instead, alone. What each player did comes decided from
 * the server (`participation`, `events`, `stats`); nothing is worked out from minutes here.
 */
export function LineupsView({
  lineups,
  match,
  names,
  empty = null,
  prematch = false,
}: {
  lineups: TeamLineup[];
  /** Shown instead while there is no lineup. This view stays mounted for it, so an answer
   * without the lineup does not take an open record window away (Codex N7). */
  empty?: ReactNode;
  match: RecordMatch;
  names: Names;
  /** The official lineup before kickoff (Figma 1013:23739): starters only, no ratings, icons
   * or substitutes. */
  prematch?: boolean;
}) {
  const id = useId();
  // The chosen player by key: a live update changes the records under an open window, not
  // the window (its focus and scroll stay). `player` is the last record seen: an answer that
  // leaves the player out for a moment neither takes the window away nor opens it again.
  const [record, setRecord] = useState<{ side: Side; player: LineupPlayer; open: boolean } | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const onOpen: OpenRecord = (side, player) => setRecord({ side, player, open: true });
  const chosenKey = record && playerKey(record.side, record.player);
  const listing = lineups.find((lineup) => lineup.side === record?.side);
  const latest =
    listing && [...listing.startXi, ...listing.substitutes].find((p) => playerKey(listing.side, p) === chosenKey);
  if (record && latest && latest !== record.player) setRecord({ ...record, player: latest });
  // The player's button is a new one after such an answer, or still missing.
  const focusAfterRecord = () =>
    [...(root.current?.querySelectorAll<HTMLElement>("[data-player]") ?? [])].find(
      (button) => button.dataset.player === chosenKey,
    ) ?? root.current;

  const of = (side: Side) => lineups.find((l) => l.side === side) ?? null;
  const kits = teamKits(of("home")?.colors ?? null, of("away")?.colors ?? null);
  const onPitch = lineups.filter((lineup) => lineupGridOk(lineup));
  const listed = lineups.filter((lineup) => !lineupGridOk(lineup));
  const entries: PitchEntry[] = onPitch.flatMap((lineup) =>
    pitchPlayers(lineup).map(({ player, slot, rowCount, rowSize }) => ({
      side: lineup.side,
      player,
      rowSize,
      ...slotPosition(slot, rowCount, rowSize, lineup.side),
    })),
  );
  const body = lineups.length === 0 ? empty : (
    <>
      <TeamHeaders lineups={lineups} names={names} />
      {entries.length > 0 && (
        <Pitch entries={entries} kits={kits} names={names} prematch={prematch} onOpen={onOpen} />
      )}
      {listed.length > 0 && (
        <div className="grid gap-4 sm:grid-cols-2 sm:items-start">
          {listed.map((lineup) => (
            <Roster key={lineup.side} lineup={lineup} name={names[lineup.side]} prematch={prematch} onOpen={onOpen} />
          ))}
        </div>
      )}
      {!prematch && (
        <>
          <h3 className="pt-1 text-lead font-bold text-fg lg:text-subtitle">교체 명단</h3>
          <div className="grid gap-3 sm:grid-cols-2 sm:items-start sm:gap-4">
            {lineups.map((lineup) => (
              <Substitutes key={lineup.side} lineup={lineup} name={names[lineup.side]} onOpen={onOpen} />
            ))}
          </div>
        </>
      )}
      <div id={`${id}-note`}>
        {prematch && <Note>공식 발표된 선발 명단입니다.</Note>}
        <Note>선수를 선택하면 이 경기와 시즌 기록을 볼 수 있습니다.</Note>
        {listed.length > 0 && (
          <Note>
            {prematch
              ? "위치 정보가 없는 팀은 명단으로 표시합니다."
              : "위치 정보가 없는 팀은 명단으로 표시합니다. 평점이 없으면 —로 표시합니다."}
          </Note>
        )}
      </div>
    </>
  );
  return (
    <div
      ref={root}
      tabIndex={-1}
      className="flex flex-col gap-3 outline-none"
      aria-describedby={lineups.length ? `${id}-note` : undefined}
    >
      {body}
      {record && (
        <PlayerRecordDialog
          open={record.open}
          onClose={() => setRecord({ ...record, open: false })}
          player={record.player}
          team={names[record.side]}
          match={match}
          fallbackFocus={focusAfterRecord}
        />
      )}
    </div>
  );
}
