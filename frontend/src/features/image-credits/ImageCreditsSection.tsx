"use client";

import { useQuery } from "@tanstack/react-query";
import { useRef, useState, type ReactNode } from "react";
import { SearchCombobox, type SearchWords } from "@/components/common/SearchCombobox";
import { Button } from "@/components/ui/Button";
import { DataState, StateMessage } from "@/components/ui/DataState";
import { Pagination, usePageHref } from "@/components/ui/Pagination";
import { ListSkeleton } from "@/features/schedule/ScheduleSection";
import { dataStatus } from "@/features/standings/model";
import type { CreditPlayer, PhotoCredit } from "@/lib/api/types";
import { creditPlayerSearchQuery, imageCreditsQuery } from "./queries";
import { useImageCreditsParams, type InvalidCondition } from "./useImageCreditsParams";

const CARD = "flex min-w-0 flex-col gap-4 rounded-card border border-line bg-surface kt-card-pad";
const INVALID_LABELS: Record<InvalidCondition, string> = { q: "검색어", player: "선수", page: "페이지" };
const SEARCH_WORDS: SearchWords = {
  srLabel: "선수 이름 검색",
  // Same form as the team search: Korean, Korean, English.
  placeholder: "예: 홀란, 킬리안 음바페, Harry Kane",
  busy: "선수를 찾는 중",
  errorTitle: "선수를 찾지 못했습니다",
  noMatch: "일치하는 선수가 없습니다. 사진이 표시되는 선수만 찾을 수 있습니다.",
  choose: "후보 중 원하는 선수를 선택하세요.",
  listLabel: "선수 후보",
};

/** Korean name when the sources give one, else the API-Football name. */
function playerName(player: { name: string; nameKo: string | null }): string {
  return player.nameKo ?? player.name;
}

/**
 * '이미지 출처' (chat 01, image decision 2026-12-01; Figma proposal 815:20645 / 815:20983, built
 * with the common card, search and pagination). Who owns the crests and photos, how they are
 * used, and the credit of every player photo on screen: author (and uploader when another
 * person), license with its link, changes and the Commons original. The photos themselves are
 * not repeated here: they are shown only next to the player's own records.
 */
export function ImageCreditsSection() {
  return (
    <div className="flex flex-col kt-section-gap">
      <section aria-labelledby="image-credits-title" className={CARD}>
        <h1 id="image-credits-title" className="text-subtitle font-bold">이미지 출처</h1>
        <p className="text-body text-fg-secondary">
          KickTab은 각 구단·리그·선수와 관계없는 비공식 서비스입니다. 구단 엠블럼과 상표, 선수 사진의 권리는 각
          권리자에게 있습니다. 이미지에 관한 문의나 삭제 요청은 아래 &lsquo;문의&rsquo;로 보내 주세요. 확인 후 해당
          이미지를 내리고 팀·선수 이름과 기록은 그대로 둡니다.
        </p>
      </section>
      <section aria-labelledby="image-credits-crests" className={CARD}>
        <h2 id="image-credits-crests" className="text-subtitle font-bold">구단 엠블럼 · 국기</h2>
        <p className="text-body text-fg-secondary">
          팀과 국적을 알아보기 쉽도록 API-Football이 제공하는 구단 엠블럼과 국기를 가공하지 않고 팀·국적 이름 옆에
          표시합니다. 엠블럼은 KickTab의 로고나 홍보에 쓰지 않습니다. 권리자 요청으로 내린 엠블럼 자리에는 회색 원이
          표시됩니다.
        </p>
      </section>
      <PhotoCredits />
    </div>
  );
}

function PhotoCredits() {
  const params = useImageCreditsParams();
  const listTop = useRef<HTMLParagraphElement>(null);
  const [picked, setPicked] = useState<CreditPlayer | null>(null);
  const readable = params.invalid.length === 0;
  const credits = useQuery({
    ...imageCreditsQuery({ q: params.q, player: params.player, page: params.page }),
    enabled: readable,
  });

  const pageHref = usePageHref();
  const goToPage = (page: number) => {
    params.update({ page });
    listTop.current?.scrollIntoView({ block: "start" });
  };
  const clearSearch = () => params.update({ q: null, player: null });

  const total = credits.data?.meta.total ?? 0;
  const size = credits.data?.meta.size ?? 20;
  const pages = Math.max(1, Math.ceil(total / size));
  const items = credits.data?.data ?? [];
  const searching = params.player !== null || params.q !== null;
  const shownPlayer = items.find((item) => item.playerId === params.player);
  const selected: CreditPlayer | null =
    params.player === null
      ? null
      : picked?.playerId === params.player
        ? picked
        : shownPlayer
          ? { playerId: shownPlayer.playerId, name: shownPlayer.playerName, nameKo: shownPlayer.playerNameKo }
          : null;
  const searchWords = params.player !== null ? (selected ? playerName(selected) : null) : params.q;

  let body: ReactNode;
  if (!readable) {
    body = (
      <StateMessage
        tone="error"
        title="조회 조건을 확인할 수 없습니다"
        description={`주소의 ${params.invalid.map((key) => INVALID_LABELS[key]).join("·")} 조건이 올바르지 않습니다. 전체 목록으로 바꿔 보여주지 않습니다.`}
        action={<Button onClick={params.reset}>검색 초기화</Button>}
      />
    );
  } else {
    const emptyTitle = searching ? "일치하는 선수가 없습니다" : "표시할 사진 출처가 없습니다";
    const emptyDescription = "사진이 표시되는 선수만 찾을 수 있습니다.";
    const emptyAction = searching ? <Button onClick={clearSearch}>검색어 지우기</Button> : undefined;
    const retry = () => credits.refetch();
    body = (
      <DataState
        status={dataStatus(credits, total === 0, credits.isError)}
        loadingFallback={<ListSkeleton />}
        onRetry={retry}
        emptyTitle={emptyTitle}
        emptyDescription={emptyDescription}
        emptyAction={emptyAction}
        partialNotice="사진 출처를 다시 확인하지 못했습니다. 마지막으로 확인한 목록입니다."
        partialAction={<Button onClick={retry}>다시 확인</Button>}
      >
        {total === 0 ? (
          <StateMessage title={emptyTitle} description={emptyDescription} action={emptyAction} />
        ) : items.length === 0 ? (
          <StateMessage
            title="이 페이지에는 사진 출처가 없습니다"
            description={`${searching ? "검색 결과는" : "사진 출처는"} ${pages}페이지까지입니다.`}
            action={<Button onClick={() => goToPage(pages)}>마지막 페이지로</Button>}
          />
        ) : (
          <div className="flex flex-col gap-4">
            <CreditTable items={items} />
            <CreditList items={items} />
            <Pagination page={params.page} pages={pages} onChange={goToPage} href={pageHref} label="사진 출처 페이지" />
          </div>
        )}
      </DataState>
    );
  }

  return (
    <section aria-labelledby="image-credits-photos" className={CARD}>
      <h2 id="image-credits-photos" className="text-subtitle font-bold">선수 사진</h2>
      <p className="text-body text-fg-secondary">
        선수 사진은 Wikimedia Commons에서 라이선스(CC BY·CC BY-SA·CC0)와 저작자를 확인한 사진만 씁니다. 사진은 그
        선수의 기록·명단 옆에만 표시하며, 120px로 줄이고 원형으로 잘라 보여 줍니다. 사진이 없는 선수는 기본 이미지로
        표시합니다.
      </p>
      <SearchCombobox
        words={SEARCH_WORDS}
        query={creditPlayerSearchQuery}
        itemKey={(player) => player.playerId}
        itemText={playerName}
        renderItem={(player) => (
          <span className="min-w-0 flex-1 truncate text-body text-fg">
            {playerName(player)}
            {player.nameKo && <span className="ml-2 text-small text-fg-muted">{player.name}</span>}
          </span>
        )}
        label="선수 이름 검색"
        description="한글·영문 이름으로 선수를 찾습니다."
        selected={selected}
        defaultText={params.player === null ? (params.q ?? undefined) : undefined}
        onSelect={(player) => {
          setPicked(player);
          params.update(player ? { player: player.playerId, q: null } : { player: null, q: null });
        }}
        onSubmitText={(text) => {
          if ((text || null) === params.q && params.player === null) return;
          params.update({ q: text || null, player: null });
        }}
      />
      <p ref={listTop} className="scroll-mt-40 text-label text-fg-secondary">
        {readable && credits.data
          ? searchWords
            ? `'${searchWords}' 검색 결과 ${total.toLocaleString("ko-KR")}장`
            : // Ordered by the API-Football (English) name, the one every photo has.
              `사진 ${total.toLocaleString("ko-KR")}장 · 영문 이름순`
          : "선수 사진 출처"}
      </p>
      {body}
    </section>
  );
}

function NameCell({ item }: { item: PhotoCredit }) {
  return (
    <>
      <span className="font-medium text-fg">{item.playerNameKo ?? item.playerName}</span>
      {item.playerNameKo && <span className="block text-small text-fg-muted">{item.playerName}</span>}
    </>
  );
}

function AuthorCell({ item }: { item: PhotoCredit }) {
  return (
    <>
      <span className="break-words text-fg-secondary">{item.author}</span>
      {item.uploader && <span className="block text-small text-fg-muted">업로더 {item.uploader}</span>}
    </>
  );
}

function LicenseLink({ item }: { item: PhotoCredit }) {
  const { name, version, url } = item.license;
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={`${name} ${version} 라이선스(새 창)`}
      className="text-action hover:underline"
    >
      {name} {version}
    </a>
  );
}

function SourceLink({ item }: { item: PhotoCredit }) {
  return (
    <a
      href={item.sourcePage}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={`${item.playerNameKo ?? item.playerName} 사진 원본(Wikimedia Commons, 새 창)`}
      className="font-medium text-action hover:underline"
    >
      Commons 원본
    </a>
  );
}

/** PC: one row per photo, like the other tables (grey header, line under each row). */
function CreditTable({ items }: { items: PhotoCredit[] }) {
  return (
    <table className="hidden w-full border-collapse text-label lg:table">
      <caption className="sr-only">선수 사진 출처</caption>
      <thead>
        <tr className="bg-subtle text-small text-fg-secondary">
          <th scope="col" className="w-56 px-2 py-2 text-left font-medium">선수</th>
          <th scope="col" className="px-2 py-2 text-left font-medium">저작자</th>
          <th scope="col" className="w-36 px-2 py-2 text-left font-medium">라이선스</th>
          <th scope="col" className="w-60 px-2 py-2 text-left font-medium">변경</th>
          <th scope="col" className="w-32 px-2 py-2 text-left font-medium">원본</th>
        </tr>
      </thead>
      <tbody>
        {items.map((item) => (
          <tr key={item.playerId} className="border-b border-line align-top">
            <th scope="row" className="px-2 py-2 text-left font-normal"><NameCell item={item} /></th>
            <td className="px-2 py-2"><AuthorCell item={item} /></td>
            <td className="px-2 py-2"><LicenseLink item={item} /></td>
            <td className="px-2 py-2 text-fg-secondary">{item.changes}</td>
            <td className="px-2 py-2"><SourceLink item={item} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Mobile: name, then author, then license · original · changes (Figma 815:20638). */
function CreditList({ items }: { items: PhotoCredit[] }) {
  return (
    <ul className="flex flex-col lg:hidden" aria-label="선수 사진 출처">
      {items.map((item) => (
        <li key={item.playerId} className="flex flex-col gap-1 border-b border-line py-3 text-label">
          <span><NameCell item={item} /></span>
          <span className="text-fg-secondary">
            저작자 {item.author}
            {item.uploader && ` · 업로더 ${item.uploader}`}
          </span>
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <LicenseLink item={item} />
            <SourceLink item={item} />
            <span className="text-small text-fg-muted">{item.changes}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}
