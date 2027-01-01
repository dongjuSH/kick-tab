import type { MatchInfo } from "@/lib/api/types";
import { formatKstTime, parseIsoDate } from "@/lib/format/kst";
import { competitionName, penaltyText, roundText, teamName } from "@/lib/format/match";
import { searchTeamName } from "@/lib/seo/names";

/**
 * Title and description of a match page (SEO D, guide §10.6 Q3), from its stored basic
 * information. Short titles (long ones are cut in search results): a finished match with a
 * score is "{홈} 2-1 {원정} 경기 결과" — the score of normal or extra time; a shoot-out is told in
 * the description, never mixed into the score. Any other match is "{홈} vs {원정} 경기 일정"
 * (scheduled or postponed) or "… 경기"; a scheduled match whose time the provider fixed adds its KST
 * day ("경기 일정 12월 20일"). Competition, round, the KST date (and time only when
 * the provider fixed it) and the status go to the description, which also names the teams as fans search them ("맨유").
 */
export function matchTitle(info: MatchInfo): string {
  const { match } = info;
  const home = teamName(match.home);
  const away = teamName(match.away);
  const { home: h, away: a } = match.score;
  if (match.status === "finished") {
    return h !== null && a !== null ? `${home} ${h}-${a} ${away} 경기 결과` : `${home} vs ${away} 경기 결과`;
  }
  const day = match.status === "scheduled" && match.timeConfirmed ? parseIsoDate(match.kickoffDateKst) : null;
  if (day) return `${home} vs ${away} 경기 일정 ${day.month}월 ${day.day}일`;
  if (match.status === "scheduled" || match.status === "postponed") return `${home} vs ${away} 경기 일정`;
  return `${home} vs ${away} 경기`;
}

const STATUS: Partial<Record<MatchInfo["match"]["status"], string>> = {
  live: "진행 중",
  postponed: "연기",
  cancelled: "취소",
  abandoned: "중단",
};

export function matchDescription(info: MatchInfo): string {
  const { match } = info;
  const date = match.kickoffDateKst.replaceAll("-", ".");
  const when = match.timeConfirmed ? `${date} ${formatKstTime(match.kickoffAt)}` : date;
  const where = [competitionName(match.competition), roundText(info.round, match.competition.id)].filter(Boolean).join(" ");
  const teams = `${searchTeamName(match.home.id, teamName(match.home))} 대 ${searchTeamName(match.away.id, teamName(match.away))}`;
  const { home: h, away: a } = match.score;
  let state: string;
  if (match.status === "finished" && h !== null && a !== null) {
    const penalty = penaltyText(match);
    state = `경기 결과 ${h}:${a}${penalty ? `(승부차기 ${penalty.replace("PK ", "")})` : ""}`;
  } else if (match.status === "finished") {
    state = "경기 결과";
  } else if (match.status === "scheduled") {
    state = "경기 일정";
  } else {
    state = STATUS[match.status] ? `경기(${STATUS[match.status]})` : "경기";
  }
  return `${when} ${where} ${teams} ${state}. 경기 기록과 후기를 킥탭에서 확인하세요.`;
}
