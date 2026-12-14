"use client";

import Image from "next/image";
import { useState } from "react";
import { cx } from "@/components/ui/cx";

/** Crest placeholder: a plain circle in the player placeholder's grey (no silhouette). */
const CREST_PLACEHOLDER_COLOR = "#D9DCDF";

interface RemoteImageProps {
  src: string | null | undefined;
  /** Name used for alt text, e.g. the team or player name. */
  name: string;
  size?: number;
  className?: string;
}

/**
 * Image from the API: always our own address (`/api/v1/images/…`, image decision
 * 2026-12-01). Null means none is kept or it was taken down; a failed load is treated the
 * same, and the screen shows the placeholder — never a provider image.
 */
function useUsableSrc(src: string | null | undefined) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  return [src && src !== failedSrc ? src : null, () => setFailedSrc(src ?? null)] as const;
}

/** Team emblem (API-Football original, unmodified, ratio kept). */
export function TeamCrest({ src, name, size = 20, className }: RemoteImageProps) {
  const [usable, onError] = useUsableSrc(src);
  if (!usable) {
    return (
      <span
        aria-hidden
        style={{ width: size, height: size, backgroundColor: CREST_PLACEHOLDER_COLOR }}
        className={cx("inline-block shrink-0 rounded-full", className)}
      />
    );
  }
  return (
    <Image
      src={usable}
      alt={name}
      width={size}
      height={size}
      // Our own files, already small; no optimisation proxy.
      unoptimized
      onError={onError}
      // Fixed box: the global img reset (height: auto) would otherwise warn and reflow.
      style={{ width: size, height: size }}
      className={cx("shrink-0 object-contain", className)}
    />
  );
}

/**
 * Player placeholder (Figma 55:26, person silhouette), drawn inline: as an <img> file it was
 * scaled from 48px and resampled at half-pixel positions, which blurred it (2026-12-14).
 */
function PlayerPlaceholder({ size, className }: { size: number; className?: string }) {
  return (
    <svg
      aria-hidden
      width={size}
      height={size}
      viewBox="0 0 48 48"
      className={cx("shrink-0 rounded-full", className)}
    >
      <circle cx="24" cy="24" r="24" fill="#D9DCDF" />
      <circle cx="24" cy="18.75" r="8.25" fill="#B4B9BE" />
      <path d="M9 40.5C11.25 33 17.25 28.5 24 28.5C30.75 28.5 36.75 33 39 40.5Z" fill="#B4B9BE" />
    </svg>
  );
}

/** Player photo (round). Commons portraits are mostly upright, so the crop keeps the top. */
export function PlayerPhoto({ src, name, size = 20, className }: RemoteImageProps) {
  const [usable, onError] = useUsableSrc(src);
  if (!usable) return <PlayerPlaceholder size={size} className={className} />;
  return (
    <Image
      src={usable}
      alt={name}
      width={size}
      height={size}
      unoptimized
      onError={onError}
      style={{ width: size, height: size }}
      className={cx("shrink-0 rounded-full object-cover object-[50%_15%]", className)}
    />
  );
}
