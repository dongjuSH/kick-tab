import type { Metadata } from "next";
import { Suspense } from "react";
import { SectionSkeleton } from "@/features/schedule/ScheduleSection";
import { TeamsSection } from "@/features/teams/TeamsSection";
import { firstParam } from "@/lib/api/search-params";
import { teamsIndexing } from "@/lib/seo/indexing";
import { pageMetadata } from "@/lib/seo/metadata";

/** League and page are pages of their own; a search or a picked team is not (SEO C). */
export async function generateMetadata({ searchParams }: PageProps<"/teams">): Promise<Metadata> {
  const params = await searchParams;
  return pageMetadata({
    title: "해외 축구 팀 목록",
    description: "프리미어리그·라리가·세리에 A·분데스리가·리그 1 팀을 킥탭에서 찾아보세요.",
    indexing: teamsIndexing((key) => firstParam(params, key)),
  });
}

/**
 * `/teams?league=&q=&team=&page=` team browse (chat 07, Figma 52:624 / 52:949). Like the other
 * pages, the visible page starts with the filters (no title or intro, LEAG-003 rule 1); the
 * page heading stays for screen readers. The conditions are read from the URL inside
 * Suspense, so the page shell is static.
 */
export default function TeamsPage() {
  return (
    <div className="kt-container flex-1 py-4 lg:pt-8 lg:pb-12">
      <h1 className="sr-only">팀 탐색</h1>
      <Suspense fallback={<SectionSkeleton />}>
        <TeamsSection />
      </Suspense>
    </div>
  );
}
