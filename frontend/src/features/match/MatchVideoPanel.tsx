"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { Button, buttonClass } from "@/components/ui/Button";
import { DataState } from "@/components/ui/DataState";
import { Skeleton } from "@/components/ui/Skeleton";
import { isApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query-keys";
import type { MatchVideo } from "@/lib/api/types";
import { matchVideoQuery } from "./queries";

const KIND_LABEL: Record<MatchVideo["kind"], string> = {
  highlight: "하이라이트",
  key_moments: "주요 장면",
};
const LANGUAGE: Record<string, string> = { ko: "한국어", en: "영어", es: "스페인어", fr: "프랑스어", it: "이탈리아어", de: "독일어" };

/** Kind badge and "YouTube · channel · language" (Figma 963:21991): highlights blue, key
 * moments grey. YouTube is named as the source next to the content (Codex N6, brand rules). */
function Source({ video }: { video: MatchVideo }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span
        className={
          video.kind === "highlight"
            ? "rounded-control bg-subtle px-2 py-1 text-caption font-medium text-action"
            : "rounded-control bg-subtle px-2 py-1 text-caption font-medium text-fg-secondary"
        }
      >
        {KIND_LABEL[video.kind]}
      </span>
      <p className="min-w-0 flex-1 break-keep text-small text-fg-muted [overflow-wrap:anywhere]">
        {`YouTube · ${video.channelTitle} · ${LANGUAGE[video.language] ?? video.language}`}
      </p>
    </div>
  );
}

const BOX = "relative aspect-video min-h-[200px] w-full min-w-[200px] overflow-hidden rounded-control bg-slate-900";
const LINK = "underline underline-offset-2";
const GOOGLE_PRIVACY_CONTACT = "https://support.google.com/policies?p=privpol_privts";

/** What the visitor agreed to, for one video id: showing its YouTube data and link ("link"),
 * or that plus loading the player ("play"). Never stored. */
export type VideoConsent = { videoId: string; scope: "link" | "play" } | null;
export type VideoStep = "empty" | "gate-play" | "gate-link" | "player" | "link" | "cue";

/** VIDEO_DIRECT_OPEN (from 2026-12-30): `picked` = the visitor chose the video tab on this page
 * (click, Enter or Space); not when it opened from the address, a reload or a return. */
export type DirectOpen = { picked: boolean; onOpen: () => void };

/**
 * Which screen a video gets (Codex R1·S1): consent belongs to one video id and one scope. A
 * link-only video that becomes embeddable asks again before the player; another id asks again;
 * consent is dropped when the video disappears (the panel clears it on `null`).
 */
export function videoStep(consent: VideoConsent, video: MatchVideo | null): VideoStep {
  if (!video) return "empty";
  const agreed = consent?.videoId === video.videoId ? consent.scope : null;
  if (video.playable) return agreed === "play" ? "player" : "gate-play";
  return agreed ? "link" : "gate-link";
}

/**
 * Without consent buttons (privacy policy 2026-12-30, docs/youtube-video-drafts.md 6.5 N1):
 * opening the tab is the consent the records card announces, so the player loads only when the
 * visitor chose the tab; arriving on it by address shows a play button in the player's place
 * first ("cue"). A link-only video loads nothing from YouTube either way.
 */
export function directStep(direct: DirectOpen, video: MatchVideo | null): VideoStep {
  if (!video) return "empty";
  if (!video.playable) return "link";
  return direct.picked ? "player" : "cue";
}

/**
 * Consent before the feature (Codex N1·R1·S1 and YouTube policy III.A.1·A.2):
 * nothing that came from the YouTube API — no title, channel or link — and nothing from YouTube
 * before the visitor agrees. The notice names what goes where, when and how, the receiver and
 * its contact, why, how long and what refusing means, and that pressing the button is agreeing
 * to it and to the privacy policy.
 */
function ConsentGate({ playable, onConsent }: { playable: boolean; onConsent: () => void }) {
  const noticeId = useId();
  return (
    <div className="flex flex-col gap-3">
      <div className={`${BOX} flex flex-col items-center justify-center gap-2.5 p-4`}>
        <p className="text-label font-medium text-white">YouTube 공식 영상</p>
        <Button onClick={onConsent} aria-describedby={noticeId}>
          {playable ? "동의하고 재생" : "동의하고 보기"}
        </Button>
      </div>
      <div id={noticeId} className="flex flex-col gap-2 break-keep text-small text-fg-secondary">
        {playable ? (
          <p>
            &lsquo;동의하고 재생&rsquo;을 누르면 KickTab이 YouTube API 서비스로 받은 영상 정보를 표시하고
            YouTube 플레이어를 불러옵니다. 플레이어를 불러오고 재생하는 동안 IP 주소, 브라우저·기기 정보, 재생
            기록, KickTab 사이트의 출처 주소(https://kicktab.app)를 Google LLC(미국 등 Google 데이터센터 소재
            국가)가 이용자 브라우저에서 HTTPS로 직접 수집할 수 있습니다. KickTab은 회원 정보를 플레이어에 전달하지 않으며, Google로부터
            플레이어의 수집 기록이나 저장값을 받지 않습니다. 브라우저 설정에 따라 쿠키 등 식별자가 전송되거나
            브라우저 저장소의 정보가 사용·저장될 수 있습니다. 개인정보 보호 강화 모드에서 이 시청은 YouTube
            맞춤 설정에 쓰이지 않고, 광고가 표시되면 비맞춤형입니다. Google 계정에 저장된 시청 기록은 이용자가
            지우거나 자동 삭제 기간이 지날 때까지 보관됩니다. 그 밖의 정보와 처리 국가에 관한 내용은 개인정보
            처리방침 제6조에서 확인할 수 있습니다. 재생은 플레이어 안의 재생 버튼으로 시작합니다.
          </p>
        ) : (
          <p>
            &lsquo;동의하고 보기&rsquo;를 누르면 KickTab이 YouTube API 서비스로 받은 영상 정보(제목·채널)와
            링크를 표시합니다. 링크를 열면 YouTube로 이동하며 YouTube의 개인정보 처리방침이 적용됩니다. 이
            영상을 여기서 재생할 수 있게 되면 재생 전에 다시 동의를 받습니다.
          </p>
        )}
        <p>
          버튼을 누르면 위 내용과{" "}
          <Link href="/privacy" className={LINK}>
            KickTab 개인정보 처리방침
          </Link>
          에 동의하는 것으로 봅니다. 영상 이용에는{" "}
          <a href="https://www.youtube.com/t/terms" target="_blank" rel="noopener noreferrer" className={LINK}>
            YouTube 서비스 약관
          </a>
          이 적용됩니다. 동의하지 않아도 영상 외의 기능은 그대로 이용할 수 있습니다. 동의는 영상마다 받고
          저장하지 않습니다.{" "}
          <Link href="/privacy#article-6" className={LINK}>
            제6조 YouTube 정보 처리
          </Link>
          {" · "}
          <a href={GOOGLE_PRIVACY_CONTACT} target="_blank" rel="noopener noreferrer" className={LINK}>
            Google 개인정보 문의
          </a>
        </p>
      </div>
    </div>
  );
}

const PLAYER_ORIGIN = "https://www.youtube-nocookie.com";
/** Player errors that mean "never here" (IFrame API): 100 removed or private; 101 and 150 the
 * owner does not allow it in other sites' players (LaLiga, Ligue 1 and most UEFA videos,
 * checked 2026-12-14). */
export type PlayerBlock = "gone" | "owner";
const NOT_HERE: Record<number, PlayerBlock> = { 100: "gone", 101: "owner", 150: "owner" };

/**
 * The official player (Figma 963:21987), drawn only after "play" consent for this very video.
 * The privacy-enhanced embed (youtube-nocookie.com) with the Referer YouTube requires
 * (strict-origin-when-cross-origin). No autoplay: the visitor starts it with the player's own
 * button (Codex N6 — an autoplay request sent with the frame cannot be taken back). 16:9, at
 * least 200×200px (254×200 on a 320px screen).
 *
 * A channel can block other sites' players, which the API's `embeddable` does not say: the
 * player reports it on load (error 150) through its message channel (`enablejsapi`, our origin
 * named), and the tab switches to the video's YouTube link (`onBlocked`). No script is loaded
 * from YouTube for this — only the frame's own messages are read.
 */
function Player({ video, onBlocked }: { video: MatchVideo; onBlocked: (why: PlayerBlock) => void }) {
  const frameId = `yt-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const frame = useRef<HTMLIFrameElement>(null);
  const origin = typeof window === "undefined" ? "" : window.location.origin;
  useEffect(() => {
    if (typeof window === "undefined") return;
    let heard = false;
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== PLAYER_ORIGIN || event.source !== frame.current?.contentWindow) return;
      let data: { event?: string; id?: string; info?: unknown };
      try {
        data = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
      } catch {
        return;
      }
      if (data?.id !== frameId) return;
      heard = true;
      const why = data.event === "onError" ? NOT_HERE[Number(data.info)] : undefined;
      if (why) onBlocked(why);
    };
    window.addEventListener("message", onMessage);
    // The frame answers once told we listen; told again for a minute until it does (it may still be loading).
    let tries = 0;
    const timer = window.setInterval(() => {
      if (heard || ++tries > 240) return window.clearInterval(timer);
      frame.current?.contentWindow?.postMessage(
        JSON.stringify({ event: "listening", id: frameId, channel: "widget" }),
        PLAYER_ORIGIN,
      );
    }, 250);
    return () => {
      window.removeEventListener("message", onMessage);
      window.clearInterval(timer);
    };
  }, [frameId, onBlocked]);
  return (
    <div className={BOX}>
      <iframe
        ref={frame}
        id={frameId}
        className="absolute inset-0 size-full"
        src={`${PLAYER_ORIGIN}/embed/${encodeURIComponent(video.videoId)}?rel=0&enablejsapi=1&origin=${encodeURIComponent(origin)}`}
        title={video.title}
        allow="encrypted-media; picture-in-picture; fullscreen"
        allowFullScreen
        referrerPolicy="strict-origin-when-cross-origin"
      />
    </div>
  );
}

/**
 * Video tab (2026-12-14, Figma 963:21860): after consent, the official player; or, when the
 * video may not be embedded, its official page on YouTube; or "no official video". The tab only
 * exists for a normal finish while the video switch is on (`info.videoAvailable`).
 */
export function MatchVideoPanel({ fixtureId, direct = null }: { fixtureId: number; direct?: DirectOpen | null }) {
  const query = useQuery(matchVideoQuery(fixtureId));
  const [consent, setConsent] = useState<VideoConsent>(null);
  // Video whose player said it may not play here, and why: the channel blocks other sites (its
  // YouTube link instead) or it was removed / made private (nothing to link to).
  const [blocked, setBlocked] = useState<{ videoId: string; why: PlayerBlock } | null>(null);
  // Gone also when the video switch was turned off meanwhile (404); a 5xx is not "gone" (N3).
  const switchedOff = isApiError(query.error) && query.error.status === 404;
  const video = switchedOff ? null : query.data?.data.video;
  const queryClient = useQueryClient();
  // Gone since the page loaded: earlier consent ends, so a video coming back asks again (S1).
  // Adjusted while rendering (React's pattern for state that follows new data).
  if (video === null && consent !== null) setConsent(null);
  // ... and so does a player's "not here": a video coming back gets a fresh player (Codex 4).
  if (video === null && blocked !== null) setBlocked(null);
  useEffect(() => {
    // ... and the match info is read again to drop the tab (Codex R7).
    if (video === null) {
      void queryClient.invalidateQueries({ queryKey: queryKeys.matches.info(fixtureId), exact: true });
    }
  }, [video, queryClient, fixtureId]);
  if (video === undefined) {
    return (
      <DataState
        status={query.isPending ? "loading" : "error"}
        error={query.error}
        onRetry={() => void query.refetch()}
        errorTitle="영상 정보를 불러오지 못했습니다"
        loadingFallback={<Skeleton className="aspect-video min-h-[200px] w-full" />}
      />
    );
  }
  const step = direct ? directStep(direct, video) : videoStep(consent, video);
  if (step === "empty" || !video) {
    return (
      <p className="rounded-control bg-subtle p-4 text-body text-fg-secondary">공개된 공식 영상이 없습니다</p>
    );
  }
  if (step === "gate-play" || step === "gate-link") {
    return (
      <ConsentGate
        playable={step === "gate-play"}
        onConsent={() => setConsent({ videoId: video.videoId, scope: step === "gate-play" ? "play" : "link" })}
      />
    );
  }
  const youtubeLink = (
    <a href={video.url} target="_blank" rel="noopener noreferrer" className={buttonClass("secondary")}>
      YouTube에서 보기
    </a>
  );
  const why = blocked?.videoId === video.videoId ? blocked.why : null;
  if (why === "gone") {
    return (
      <p className="rounded-control bg-subtle p-4 text-body text-fg-secondary">
        이 영상은 삭제되었거나 비공개로 바뀌어 볼 수 없습니다
      </p>
    );
  }
  if (step === "cue") {
    return (
      <div className="flex flex-col items-start gap-4">
        <div className={`${BOX} flex flex-col items-center justify-center gap-2.5 p-4`}>
          <p className="text-center text-label font-medium break-keep text-white">
            재생 단추를 누르면 YouTube 플레이어를 불러옵니다
          </p>
          <Button onClick={direct?.onOpen}>재생</Button>
        </div>
        <Source video={video} />
        {youtubeLink}
      </div>
    );
  }
  if (step === "link" || why === "owner") {
    return (
      <div className="flex flex-col items-start gap-3">
        <Source video={video} />
        <p className="text-body text-fg">
          {step === "link" ? "이 영상은 여기서 재생할 수 없습니다." : "채널 설정으로 이 영상은 여기서 재생할 수 없습니다."}
        </p>
        {youtubeLink}
      </div>
    );
  }
  return (
    <div className="flex flex-col items-start gap-4">
      <Player key={video.videoId} video={video} onBlocked={(reason) => setBlocked({ videoId: video.videoId, why: reason })} />
      <Source video={video} />
      {youtubeLink}
    </div>
  );
}
