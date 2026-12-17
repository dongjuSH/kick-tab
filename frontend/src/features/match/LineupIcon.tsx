import { SoccerBall } from "@/components/common/SoccerBall";

export type LineupIconKind = "goal" | "assist" | "yellow" | "red" | "captain" | "subOut" | "subIn";

const CIRCLE =
  "M7 13.3438C10.5036 13.3438 13.3438 10.5036 13.3438 7C13.3438 3.49644 10.5036 0.65625 7 0.65625C3.49644 0.65625 0.65625 3.49644 0.65625 7C0.65625 10.5036 3.49644 13.3438 7 13.3438Z";
const CARD =
  "M9.1875 1.75H4.8125C4.20844 1.75 3.71875 2.23969 3.71875 2.84375V11.1562C3.71875 11.7603 4.20844 12.25 4.8125 12.25H9.1875C9.79156 12.25 10.2812 11.7603 10.2812 11.1562V2.84375C10.2812 2.23969 9.79156 1.75 9.1875 1.75Z";

function shapes(kind: Exclude<LineupIconKind, "goal">) {
  switch (kind) {
    case "assist":
      return (
        <>
          <path d={CIRCLE} fill="#EFF6FF" stroke="#2563EB" strokeWidth="1.05" />
          <path d="M4.725 10.0625L7 3.9375L9.275 10.0625M5.5125 8.05H8.4875" stroke="#2563EB" strokeWidth="1.225" strokeLinecap="round" strokeLinejoin="round" />
        </>
      );
    case "yellow":
    case "red":
      return <path d={CARD} fill={kind === "yellow" ? "#EAB308" : "#DC2626"} />;
    case "captain":
      return (
        <>
          <path d={CIRCLE} fill="#0F172A" />
          <path d="M9.1 5.075A2.62 2.62 0 1 0 9.1 8.925" stroke="#fff" strokeWidth="1.4" strokeLinecap="round" />
        </>
      );
    case "subOut":
    case "subIn":
      return (
        <>
          <path d={CIRCLE} fill="#fff" />
          <path
            d={
              kind === "subOut"
                ? "M10.587 6.9992H3.587M6.212 4.1992L3.412 6.9992L6.212 9.7992"
                : "M3.412 6.9992H10.412M7.787 4.1992L10.587 6.9992L7.787 9.7992"
            }
            stroke={kind === "subOut" ? "#DC2626" : "#047857"}
            strokeWidth="1.575"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </>
      );
  }
}

/** Lineup event icons, 14px (Figma KickTab/Lineup Event Icon 836:8464), used on the pitch, in
 * the substitutes and in the record window. Decorative: the accessible name or the text next
 * to them says the same. */
export function LineupIcon({ kind, className }: { kind: LineupIconKind; className?: string }) {
  if (kind === "goal") return <SoccerBall size={14} />;
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 14 14"
      fill="none"
      aria-hidden
      focusable="false"
      className={`shrink-0 ${className ?? ""}`}
    >
      {shapes(kind)}
    </svg>
  );
}
