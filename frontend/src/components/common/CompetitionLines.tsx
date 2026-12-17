import type { CompetitionRef } from "@/lib/api/types";
import { competitionName } from "@/lib/format/match";
import { ratingText, statText } from "@/lib/format/stats";

export interface CompetitionLine {
  competition: CompetitionRef;
  appearances: number | null;
  goals: number | null;
  assists: number | null;
  rating: string | number | null;
}

/** A player's season, one row per competition (Figma 469:6642): shared by the team page's
 * squad dialog and the match detail's player window. */
export function CompetitionLines({ lines, caption }: { lines: CompetitionLine[]; caption: string }) {
  return (
    <table className="w-full border-collapse text-label">
      <caption className="sr-only">{caption}</caption>
      <thead>
        <tr className="text-small text-fg-secondary">
          <th scope="col" className="py-2 text-left font-medium">대회</th>
          <th scope="col" className="w-12 py-2 text-center font-medium">출전</th>
          <th scope="col" className="w-12 py-2 text-center font-medium">득점</th>
          <th scope="col" className="w-12 py-2 text-center font-medium">도움</th>
          <th scope="col" className="w-12 py-2 text-center font-medium">평점</th>
        </tr>
      </thead>
      <tbody>
        {lines.map((line) => (
          <tr key={line.competition.id} className="border-t border-line">
            <th scope="row" className="py-3 text-left font-normal text-fg">
              {competitionName(line.competition)}
            </th>
            <td className="py-3 text-center tabular-nums">{statText(line.appearances)}</td>
            <td className="py-3 text-center tabular-nums">{statText(line.goals)}</td>
            <td className="py-3 text-center tabular-nums">{statText(line.assists)}</td>
            <td className="py-3 text-center tabular-nums">{ratingText(line.rating)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function RatingNote() {
  return <p className="text-caption text-fg-muted">평점은 대회별 제공값입니다.</p>;
}
