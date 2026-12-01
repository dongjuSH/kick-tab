"use client";

import Image from "next/image";
import { useState } from "react";
import { cx } from "@/components/ui/cx";

/** Player placeholder (Figma 55:26, person silhouette). */
const PLAYER_PLACEHOLDER = "/placeholder.svg";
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

/** Player photo (round). Commons portraits are mostly upright, so the crop keeps the top. */
export function PlayerPhoto({ src, name, size = 20, className }: RemoteImageProps) {
  const [usable, onError] = useUsableSrc(src);
  return (
    <Image
      src={usable ?? PLAYER_PLACEHOLDER}
      alt={usable ? name : ""}
      width={size}
      height={size}
      unoptimized
      onError={onError}
      style={{ width: size, height: size }}
      className={cx("shrink-0 rounded-full object-cover object-[50%_15%]", className)}
    />
  );
}
