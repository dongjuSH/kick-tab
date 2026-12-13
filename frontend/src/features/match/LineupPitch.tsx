"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { cx } from "@/components/ui/cx";
import type { BlockStatus, LineupPlayer, PlayerRating, TeamLineup } from "@/lib/api/types";
import { MISSING } from "@/lib/format/kst";
import {
  type Kit,
  type LineupIcon as Icon,
  type PlayerFacts,
  lineupGridOk,
  pitchPlayers,
  playerFacts,
  ratingTier,
  shirtOutline,
  slotPosition,
  teamKits,
} from "./lineup";
import { positionText } from "./model";

type Side = "home" | "away";
interface Names {
  home: string;
  away: string;
}

// ---- small parts (Figma components: Lineup Event Icon, Lineup Shirt, Rating Badge) ----------

/** Lineup event icons, 14px (Figma KickTab/Lineup Event Icon). Decorative: the player's
 * accessible name or the list text says the same. */
function LineupIcon({ kind }: { kind: Icon }) {
  const box = { width: 14, height: 14, viewBox: "0 0 14 14", fill: "none", "aria-hidden": true, focusable: false } as const;
  const circle = "M7 13.3438C10.5036 13.3438 13.3438 10.5036 13.3438 7C13.3438 3.49644 10.5036 0.65625 7 0.65625C3.49644 0.65625 0.65625 3.49644 0.65625 7C0.65625 10.5036 3.49644 13.3438 7 13.3438Z";
  const card = "M9.1875 1.75H4.8125C4.20844 1.75 3.71875 2.23969 3.71875 2.84375V11.1562C3.71875 11.7603 4.20844 12.25 4.8125 12.25H9.1875C9.79156 12.25 10.2812 11.7603 10.2812 11.1562V2.84375C10.2812 2.23969 9.79156 1.75 9.1875 1.75Z";
  switch (kind) {
    case "goal":
      return (
        <svg {...box}>
          <circle cx="7" cy="7" r="6.125" fill="#fff" />
          <circle cx="7" cy="7" r="5.47" stroke="#0F172A" strokeWidth="1.3125" />
          <path d="M7 4.55 9.275 6.2125 8.4 8.8375H5.6L4.725 6.2125Z" fill="#0F172A" />
        </svg>
      );
    case "assist":
      return (
        <svg {...box}>
          <path d={circle} fill="#fff" stroke="#0F172A" strokeWidth="1.05" />
          <path d="M4.725 10.0625 7 3.9375 9.275 10.0625M5.5125 8.05H8.4875" stroke="#0F172A" strokeWidth="1.225" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    case "yellow":
    case "red":
      return (
        <svg {...box}>
          <path d={card} fill={kind === "yellow" ? "#EAB308" : "#DC2626"} />
        </svg>
      );
    case "captain":
      return (
        <svg {...box}>
          <path d={circle} fill="#0F172A" />
          <path d="M9.1 5.075A2.62 2.62 0 1 0 9.1 8.925" stroke="#fff" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      );
    case "subOut":
    case "subIn":
      return (
        <svg {...box}>
          <path d={circle} fill="#fff" />
          <path
            d={kind === "subOut" ? "M7 3.0625V10.0625M4.2 7.4375 7 10.2375 9.8 7.4375" : "M7 10.9375V3.9375M4.2 6.5625 7 3.7625 9.8 6.5625"}
            stroke={kind === "subOut" ? "#DC2626" : "#047857"}
            strokeWidth="1.575"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
  }
}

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

function ratingLabel(rating: number | null): string {
  return rating === null ? "평점 없음" : `평점 ${rating.toFixed(1)}`;
}

const ICON_LABEL: Record<Icon, string> = {
  goal: "골",
  assist: "도움",
  yellow: "경고",
  red: "퇴장",
  captain: "주장",
  subOut: "교체 아웃",
  subIn: "교체 투입",
};

function iconsLabel(icons: Icon[]): string {
  const counts = new Map<Icon, number>();
  for (const icon of icons) counts.set(icon, (counts.get(icon) ?? 0) + 1);
  return [...counts].map(([icon, n]) => (n > 1 ? `${ICON_LABEL[icon]} ${n}` : ICON_LABEL[icon])).join(", ");
}

// ---- pitch ---------------------------------------------------------------------------------

interface PitchEntry {
  side: Side;
  player: LineupPlayer;
  x: number;
  y: number;
  rowSize: number;
  facts: PlayerFacts | undefined;
}

/**
 * One starter on the pitch (Figma KickTab/Lineup Player 836:8465 PC / 836:24588 mobile):
 * icons above the shirt, the rating below it and the name (12px, two lines at most) under
 * the rating. The whole slot is a button: its accessible name has the full name, number and
 * rating, and hovering, focusing or tapping it shows the full name in a popover.
 */
function PitchPlayer({
  entry,
  kit,
  prematch,
  open,
  onOpen,
  onClose,
}: {
  entry: PitchEntry;
  kit: Kit;
  /** Before kickoff (Figma 838:19035): no rating or event icons exist yet. */
  prematch: boolean;
  open: boolean;
  onOpen: () => void;
  onClose: () => void;
}) {
  const { player, facts } = entry;
  const icons = prematch ? [] : (facts?.icons.filter((icon) => icon !== "subIn") ?? []);
  const rating = facts?.rating ?? null;
  const label = [
    player.name,
    player.number !== null ? `${player.number}번` : null,
    prematch ? null : ratingLabel(rating),
    icons.length ? iconsLabel(icons) : null,
  ]
    .filter(Boolean)
    .join(", ");
  return (
    <div
      className="absolute flex -translate-x-1/2 -translate-y-1/2 justify-center"
      style={{
        left: `${entry.x * 100}%`,
        top: `${entry.y * 100}%`,
        width: `min(var(--kt-slot), calc(100% / ${entry.rowSize} - 4px))`,
      }}
    >
      <button
        type="button"
        aria-label={label}
        aria-expanded={open}
        onClick={() => (open ? onClose() : onOpen())}
        onPointerEnter={(event) => event.pointerType === "mouse" && onOpen()}
        onPointerLeave={(event) => event.pointerType === "mouse" && onClose()}
        // Keyboard focus opens it; a tap is handled by the click (focus from a tap is not :focus-visible).
        onFocus={(event) => event.currentTarget.matches(":focus-visible") && onOpen()}
        onBlur={onClose}
        className="flex w-full flex-col items-center gap-0.5 rounded-control px-0.5 py-0.5 focus-visible:outline-white"
      >
        <span aria-hidden className="flex h-3.5 w-full items-center justify-center gap-0.5 overflow-hidden">
          {icons.map((icon, index) => (
            <LineupIcon key={`${icon}-${index}`} kind={icon} />
          ))}
        </span>
        <Shirt kit={kit} number={player.number} />
        <span aria-hidden className="flex w-full flex-col items-center gap-0.5">
          {!prematch && <RatingBadge rating={rating} />}
          <span className="line-clamp-2 w-full text-center text-small leading-4 font-medium break-words break-keep text-white">
            {player.name}
          </span>
        </span>
      </button>
      {open && (
        <span
          aria-hidden
          className={cx(
            "pointer-events-none absolute top-full z-10 mt-1 w-max max-w-56 rounded-control bg-fg px-2 py-1 text-center text-small break-keep [overflow-wrap:anywhere] text-surface shadow-lg",
            // Kept inside the pitch: edge players open towards the middle.
            entry.x < 0.3 ? "left-0" : entry.x > 0.7 ? "right-0" : "left-1/2 -translate-x-1/2",
          )}
        >
          {player.number !== null ? `${player.number} ${player.name}` : player.name}
        </span>
      )}
    </div>
  );
}

/** Pitch slot size per breakpoint: 64px mobile, 112px PC (narrower when a row is crowded).
 * The mobile pitch is 1120px high instead of Figma's 960px: names wrap to two lines at 64px
 * and the rows of a back four + three need ~100px each not to cover each other. */
const SLOT_VARS = "[--kt-slot:64px] lg:[--kt-slot:112px]";

/** The pitch drawing: grass stripes, lines, penalty and goal areas (Figma 836:23623). With
 * `half`, only that team's half shows (the full drawing, clipped). */
function PitchLines({ half }: { half: Side | null }) {
  return (
    <div aria-hidden className="absolute inset-0 overflow-hidden rounded-control">
      <div className={cx("absolute inset-x-0", half ? "h-[200%]" : "h-full", half === "away" ? "-top-full" : "top-0")}>
      {Array.from({ length: 5 }, (_, i) => (
        <div key={i} className="absolute inset-x-0 h-[10%] bg-[#29694a]" style={{ top: `${(2 * i + 1) * 10}%` }} />
      ))}
      <div className="absolute inset-3 border-[1.25px] border-[#9cbfa9]">
        <div className="absolute inset-x-0 top-1/2 h-[1.25px] -translate-y-1/2 bg-[#9cbfa9]" />
        <div className="absolute top-1/2 left-1/2 size-[72px] -translate-1/2 rounded-full border-[1.25px] border-[#9cbfa9] lg:size-[110px]" />
        <div className="absolute top-0 left-1/2 h-[13%] w-[60%] -translate-x-1/2 border-[1.25px] border-t-0 border-[#9cbfa9]" />
        <div className="absolute top-0 left-1/2 h-[5%] w-[28%] -translate-x-1/2 border-[1.25px] border-t-0 border-[#9cbfa9]" />
        <div className="absolute bottom-0 left-1/2 h-[13%] w-[60%] -translate-x-1/2 border-[1.25px] border-b-0 border-[#9cbfa9]" />
        <div className="absolute bottom-0 left-1/2 h-[5%] w-[28%] -translate-x-1/2 border-[1.25px] border-b-0 border-[#9cbfa9]" />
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
}: {
  entries: PitchEntry[];
  kits: Record<Side, Kit>;
  names: Names;
  prematch: boolean;
}) {
  const [open, setOpen] = useState<number | null>(null);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (open === null) return;
    const close = (event: Event) => {
      if (event instanceof KeyboardEvent ? event.key === "Escape" : !root.current?.contains(event.target as Node)) {
        setOpen(null);
      }
    };
    document.addEventListener("keydown", close);
    document.addEventListener("pointerdown", close);
    return () => {
      document.removeEventListener("keydown", close);
      document.removeEventListener("pointerdown", close);
    };
  }, [open]);
  const sides = [...new Set(entries.map((e) => e.side))];
  // One team only (the other is listed): its half of the pitch, half as high (no Figma frame;
  // an empty half would only push the list down).
  const half = sides.length === 1 ? sides[0] : null;
  const place = (entry: PitchEntry) =>
    half === null ? entry : { ...entry, y: half === "home" ? entry.y * 2 : (entry.y - 0.5) * 2 };
  return (
    <div
      ref={root}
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
      <PitchLines half={half} />
      {entries.map((entry, index) => (
        <PitchPlayer
          key={`${entry.side}-${entry.player.playerId ?? entry.player.name}-${index}`}
          entry={place(entry)}
          kit={kits[entry.side]}
          prematch={prematch}
          open={open === index}
          onOpen={() => setOpen(index)}
          onClose={() => setOpen((current) => (current === index ? null : current))}
        />
      ))}
    </div>
  );
}

// ---- team header, substitutes, roster ------------------------------------------------------

function TeamHeader({ lineup, name, kit }: { lineup: TeamLineup; name: string; kit: Kit }) {
  return (
    <div className="flex items-center gap-2">
      <span aria-hidden className="size-2.5 shrink-0 rounded-full border lg:size-3" style={{ backgroundColor: kit.primary, borderColor: kit.border }} />
      <h3 className="min-w-0 text-body font-bold break-keep [overflow-wrap:anywhere] text-fg lg:text-lead">{name}</h3>
      {lineup.formation && <span className="shrink-0 text-small text-fg-secondary lg:text-body">{lineup.formation}</span>}
      <span className="ml-auto shrink-0 text-small text-fg-muted">{`감독 ${lineup.coach ?? MISSING}`}</span>
    </div>
  );
}

function SubstituteRow({ player, facts }: { player: LineupPlayer; facts: PlayerFacts | undefined }) {
  const played = facts?.played ?? false;
  const position = positionText(player.position);
  return (
    <li className="flex min-h-10 items-center gap-2 py-1">
      <span className="w-5 shrink-0 text-right text-label text-fg-muted">{player.number ?? MISSING}</span>
      {played && <LineupIcon kind="subIn" />}
      <span className={cx("min-w-0 truncate text-body font-medium", played ? "text-fg" : "text-fg-secondary")}>
        {player.name}
      </span>
      <span className="shrink-0 text-small text-fg-muted">{played ? `${position} · 교체 투입` : position}</span>
      <span className="ml-auto shrink-0">
        {played ? <RatingBadge rating={facts?.rating ?? null} /> : <span className="text-small text-fg-muted">출전 없음</span>}
      </span>
    </li>
  );
}

/** Substitutes of one team (Figma 836:24514): came on first with the sub-in icon and rating. */
function Substitutes({ lineup, name, facts }: { lineup: TeamLineup; name: string; facts: Map<number, PlayerFacts> }) {
  const factsOf = (p: LineupPlayer) => (p.playerId === null ? undefined : facts.get(p.playerId));
  const subs = [...lineup.substitutes].sort((a, b) => Number(factsOf(b)?.played ?? false) - Number(factsOf(a)?.played ?? false));
  return (
    <section className="flex min-w-0 flex-col rounded-[12px] bg-subtle px-3 pt-3 pb-2 lg:px-4">
      <h4 className="text-body font-bold break-keep [overflow-wrap:anywhere] text-fg">{`교체 명단 · ${name}`}</h4>
      {subs.length ? (
        <ul>
          {subs.map((player, index) => (
            <SubstituteRow key={`${player.playerId ?? player.name}-${index}`} player={player} facts={factsOf(player)} />
          ))}
        </ul>
      ) : (
        <p className="py-2 text-small text-fg-muted">교체 명단이 제공되지 않았습니다.</p>
      )}
    </section>
  );
}

/** A team without trustworthy slots, as a list (Figma 838:19526). Ratings show "—" when missing. */
function Roster({
  lineup,
  name,
  facts,
  prematch,
}: {
  lineup: TeamLineup;
  name: string;
  facts: Map<number, PlayerFacts>;
  prematch: boolean;
}) {
  const rating = (p: LineupPlayer) => (p.playerId === null ? null : (facts.get(p.playerId)?.rating ?? null));
  const subs = lineup.substitutes.map((p) => (p.number === null ? p.name : `${p.number}`));
  return (
    <section className="flex min-w-0 flex-col gap-3 rounded-[12px] bg-subtle p-4">
      <div className="flex flex-col gap-1">
        <h3 className="text-lead font-bold break-keep [overflow-wrap:anywhere] text-fg">{name}</h3>
        <p className="text-small text-action">{`선발 ${lineup.startXi.length}명 · ${lineup.formation ?? "포메이션 미제공"}`}</p>
      </div>
      <ol className="flex flex-col border-t border-line pt-2">
        {lineup.startXi.map((player, index) => (
          <li key={`${player.playerId ?? player.name}-${index}`} className="flex items-center gap-2 py-1.5 text-body">
            <span className="w-6 shrink-0 text-right text-small text-fg-muted">{player.number ?? MISSING}</span>
            <span className="min-w-0 flex-1 break-keep [overflow-wrap:anywhere] text-fg">{player.name}</span>
            <span className="shrink-0 text-small text-fg-muted">{positionText(player.position)}</span>
            {!prematch && <RatingBadge rating={rating(player)} />}
          </li>
        ))}
      </ol>
      <div className="flex flex-col gap-1 border-t border-line pt-3 text-small break-keep [overflow-wrap:anywhere] text-fg-secondary">
        <p>
          <span className="text-fg-muted">교체 명단 </span>
          {subs.length ? subs.join(" · ") : MISSING}
        </p>
        <p>
          <span className="text-fg-muted">감독 정보 </span>
          {lineup.coach ?? MISSING}
        </p>
      </div>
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
 * Lineup tab (04 7): the pitch with both teams (home on top), team rows with the shirt
 * colour, formation and coach, the substitutes and the provider ratings. A team whose slots
 * fail `lineupGridOk` is listed instead, alone; a match without lineups still shows its
 * ratings when it has them (`fallback`).
 */
export function LineupsView({
  lineups,
  ratings,
  names,
  prematch = false,
}: {
  lineups: TeamLineup[];
  ratings: PlayerRating[];
  names: Names;
  /** The official lineup before kickoff (04 8, Figma 838:19035): starters only, no
   * ratings, icons or substitutes. */
  prematch?: boolean;
}) {
  const id = useId();
  const of = (side: Side) => lineups.find((l) => l.side === side) ?? null;
  const kits = teamKits(of("home")?.colors ?? null, of("away")?.colors ?? null);
  const facts = new Map(lineups.map((lineup) => [lineup.side, playerFacts(lineup, ratings)]));
  const onPitch = lineups.filter((lineup) => lineupGridOk(lineup));
  const listed = lineups.filter((lineup) => !lineupGridOk(lineup));
  const entries: PitchEntry[] = onPitch.flatMap((lineup) =>
    pitchPlayers(lineup).map(({ player, slot, rowCount, rowSize }) => ({
      side: lineup.side,
      player,
      rowSize,
      ...slotPosition(slot, rowCount, rowSize, lineup.side),
      facts: player.playerId === null ? undefined : facts.get(lineup.side)?.get(player.playerId),
    })),
  );
  const home = onPitch.find((l) => l.side === "home");
  const away = onPitch.find((l) => l.side === "away");
  return (
    <div className="flex flex-col gap-3" aria-describedby={`${id}-note`}>
      {home && <TeamHeader lineup={home} name={names.home} kit={kits.home} />}
      {away && !home && <TeamHeader lineup={away} name={names.away} kit={kits.away} />}
      {entries.length > 0 && <Pitch entries={entries} kits={kits} names={names} prematch={prematch} />}
      {away && home && <TeamHeader lineup={away} name={names.away} kit={kits.away} />}
      {!prematch && onPitch.length > 0 && (
        <div className="grid gap-3 sm:grid-cols-2 sm:items-start sm:gap-4">
          {onPitch.map((lineup) => (
            <Substitutes key={lineup.side} lineup={lineup} name={names[lineup.side]} facts={facts.get(lineup.side)!} />
          ))}
        </div>
      )}
      {listed.length > 0 && (
        <div className="grid gap-4 sm:grid-cols-2 sm:items-start">
          {listed.map((lineup) => (
            <Roster
              key={lineup.side}
              lineup={lineup}
              name={names[lineup.side]}
              facts={facts.get(lineup.side)!}
              prematch={prematch}
            />
          ))}
        </div>
      )}
      <div id={`${id}-note`}>
        {prematch ? (
          <Note>공식 발표된 선발 명단입니다.</Note>
        ) : (
          entries.length > 0 && <Note>선수 이름을 선택하면 전체 이름을 확인할 수 있습니다.</Note>
        )}
        {listed.length > 0 && (
          <Note>
            {prematch
              ? "위치 정보가 없는 팀은 명단으로 표시합니다."
              : "위치 정보가 없는 팀은 명단으로 표시합니다. 평점이 없으면 —로 표시합니다."}
          </Note>
        )}
      </div>
    </div>
  );
}
