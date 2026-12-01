"use client";

import { queryOptions } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import type { TeamRef } from "@/lib/api/types";
import { teamName } from "@/lib/format/match";
import { SearchCombobox, type SearchWords } from "./SearchCombobox";
import { TeamCrest } from "./TeamCrest";

function teamSearchQuery(q: string, season: number | null) {
  return queryOptions({
    queryKey: queryKeys.teams.search(q, season),
    queryFn: async ({ signal }) =>
      (await apiFetch<TeamRef[]>("/teams/search", { query: season === null ? { q } : { q, season }, signal }))
        .data,
    staleTime: 10 * 60_000,
  });
}

const WORDS: SearchWords = {
  srLabel: "팀 검색",
  placeholder: "예: 맨시티, 레알 마드리드, Bayern Munich",
  busy: "팀을 찾는 중",
  errorTitle: "팀을 찾지 못했습니다",
  noMatch: "일치하는 팀이 없습니다. 다른 팀으로 바꿔 보여주지 않습니다.",
  choose: "후보 중 원하는 팀을 선택하세요.",
  listLabel: "팀 후보",
};

/**
 * Team search with autocomplete (SCH-006, Figma 225:1086 field, 57:58 candidates, 225:2374
 * no match). Korean/English aliases resolve on the server; an alias naming several teams
 * lists them all ("후보 중 원하는 팀을 선택하세요"). Nothing is ever replaced by another team.
 * Clearing the text (× beside the field) clears the selection.
 * `season` (past results, chat 05) searches that season's teams, including teams without a
 * current team detail; without it the current season is searched.
 * Team browse (07 개선) also searches by the typed words: Enter without a highlighted
 * candidate hands the text to `onSubmitText`, and `defaultText` shows that search again.
 */
export function TeamSearch({
  selected,
  onSelect,
  description,
  label = "팀 일정 검색",
  season = null,
  candidates,
  defaultText,
  onSubmitText,
}: {
  selected: TeamRef | null;
  /** A picked candidate, or null when the search is cleared (× or deleting the text). */
  onSelect: (team: TeamRef | null) => void;
  description?: string;
  /** Visible label over the field (shown with `description`). */
  label?: string;
  season?: number | null;
  /** Narrows the candidates (main favourites: teams that can be registered and are not yet). */
  candidates?: (team: TeamRef) => boolean;
  /** The text search in effect when no team is selected (team browse URL `q`). */
  defaultText?: string;
  /** Enter with no highlighted candidate: search by the typed words instead. */
  onSubmitText?: (text: string) => void;
}) {
  return (
    <SearchCombobox
      words={WORDS}
      query={(q) => teamSearchQuery(q, season)}
      itemKey={(team) => team.id}
      itemText={teamName}
      renderItem={(team) => (
        <>
          <TeamCrest src={team.crestUrl} name={teamName(team)} size={24} />
          <span className="min-w-0 flex-1 truncate text-body text-fg">
            {teamName(team)}
            {team.nameKo && <span className="ml-2 text-small text-fg-muted">{team.nameEn}</span>}
          </span>
        </>
      )}
      selected={selected}
      onSelect={onSelect}
      label={label}
      description={description}
      candidates={candidates}
      defaultText={defaultText}
      onSubmitText={onSubmitText}
    />
  );
}
