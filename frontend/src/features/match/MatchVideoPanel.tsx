"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button, buttonClass } from "@/components/ui/Button";
import { DataState } from "@/components/ui/DataState";
import { Skeleton } from "@/components/ui/Skeleton";
import type { MatchVideo } from "@/lib/api/types";
import { matchVideoQuery } from "./queries";

const KIND_LABEL: Record<MatchVideo["kind"], string> = {
  highlight: "하이라이트",
  key_moments: "주요 장면",
};
const LANGUAGE: Record<string, string> = { ko: "한국어", en: "영어", es: "스페인어", fr: "프랑스어", it: "이탈리아어", de: "독일어" };

/** Kind badge and "channel · language" (Figma 963:21991): highlights blue, key moments grey. */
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
        {`${video.channelTitle} · ${LANGUAGE[video.language] ?? video.language}`}
      </p>
    </div>
  );
}

/**
 * The official player (Figma 963:21987). Nothing from YouTube loads until the visitor presses
 * play: before that only our own dark box and button are drawn (no frame, no cookie, no
 * request). Then the privacy-enhanced embed (youtube-nocookie.com: in the 2026-12-14 check it
 * left less storage than youtube.com) loads with autoplay so one press starts the video; the
 * Referer goes with it (strict-origin-when-cross-origin), as the YouTube embed requires.
 * 16:9 with at least 200×200px, so a 320px screen still gets a 254×200 player (measured).
 */
function Player({ video }: { video: MatchVideo }) {
  const [started, setStarted] = useState(false);
  const box = "relative aspect-video min-h-[200px] w-full min-w-[200px] overflow-hidden rounded-control bg-slate-900";
  if (started) {
    return (
      <div className={box}>
        <iframe
          className="absolute inset-0 size-full"
          src={`https://www.youtube-nocookie.com/embed/${encodeURIComponent(video.videoId)}?autoplay=1&rel=0`}
          title={video.title}
          allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
          allowFullScreen
          referrerPolicy="strict-origin-when-cross-origin"
        />
      </div>
    );
  }
  return (
    <div className={`${box} flex flex-col items-center justify-center gap-2.5 p-4`}>
      <p className="text-label font-medium text-white">공식 플레이어</p>
      <Button onClick={() => setStarted(true)} aria-label={`재생: ${video.title}`}>
        재생
      </Button>
    </div>
  );
}

/**
 * Video tab (2026-12-14, Figma 963:21860): the official player; or, when the video may not be
 * embedded, its official page on YouTube; or "no official video". The tab only exists for a
 * normal finish while the video switch is on (`info.videoAvailable`).
 */
export function MatchVideoPanel({ fixtureId }: { fixtureId: number }) {
  const query = useQuery(matchVideoQuery(fixtureId));
  if (!query.data) {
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
  const video = query.data.data.video;
  if (!video) {
    return (
      <p className="rounded-control bg-subtle p-4 text-body text-fg-secondary">공개된 공식 영상이 없습니다</p>
    );
  }
  if (!video.playable) {
    return (
      <div className="flex flex-col items-start gap-3">
        <Source video={video} />
        <p className="text-body text-fg">이 영상은 여기서 재생할 수 없습니다.</p>
        <a href={video.url} target="_blank" rel="noopener noreferrer" className={buttonClass("secondary")}>
          공식 원문에서 보기
        </a>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      <Player video={video} />
      <Source video={video} />
    </div>
  );
}
