import type { Metadata } from "next";
import { Suspense } from "react";
import { ResultsSection } from "@/features/results/ResultsSection";
import { SectionSkeleton } from "@/features/schedule/ScheduleSection";
import { firstParam } from "@/lib/api/search-params";
import { resultsIndexing } from "@/lib/seo/indexing";
import { pageMetadata } from "@/lib/seo/metadata";
import { currentSeason, readCompetitions, readSeasons } from "@/lib/seo/reads";

/** A season the service offers (with at most one of its competitions) and its pages; other
 * filters and unsupported conditions are not indexed (SEO C, Codex N1). */
export async function generateMetadata({ searchParams }: PageProps<"/results">): Promise<Metadata> {
  const params = await searchParams;
  const get = (key: string) => firstParam(params, key);
  const [seasons, competitions] = await Promise.all([readSeasons(), readCompetitions()]);
  const offered = {
    current: currentSeason(seasons),
    seasons: seasons?.map((item) => item.season) ?? null,
    competitions,
  };
  return pageMetadata({
    title: "지난 경기 결과",
    description: "해외 축구 지난 경기 결과를 시즌·대회별로 킥탭에서 확인하세요.",
    indexing: resultsIndexing(get, offered),
  });
}

/**
 * `/results` past results (chat 05, Figma 61:883 / 53:995). Like the main page, the visible
 * page starts with the season and filters (no intro text, HIST-001 rule 4); the page heading
 * stays for screen readers. The filters are read from the URL inside Suspense, so the page
 * shell is static and the section renders per request.
 */
export default function ResultsPage() {
  return (
    <div className="kt-container flex-1 py-6 lg:py-8">
      <h1 className="sr-only">지난 경기</h1>
      <Suspense fallback={<SectionSkeleton />}>
        <ResultsSection />
      </Suspense>
    </div>
  );
}
