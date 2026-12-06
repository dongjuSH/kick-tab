import type { Metadata } from "next";
import { Suspense } from "react";
import { ImageCreditsSection } from "@/features/image-credits/ImageCreditsSection";
import { SectionSkeleton } from "@/features/schedule/ScheduleSection";
import { firstParam } from "@/lib/api/search-params";
import { imageCreditsIndexing } from "@/lib/seo/indexing";
import { pageMetadata } from "@/lib/seo/metadata";

/** The list and its pages; a search or a picked player is not indexed (SEO C). */
export async function generateMetadata({ searchParams }: PageProps<"/image-credits">): Promise<Metadata> {
  const params = await searchParams;
  return pageMetadata({
    title: "이미지 출처",
    description: "킥탭에 쓰인 선수 사진의 출처와 이용 조건입니다.",
    indexing: imageCreditsIndexing((key) => firstParam(params, key)),
  });
}

/**
 * `/image-credits?q=&player=&page=` (chat 01, image decision 2026-12-01): rights notice and the
 * credit of every shown player photo, linked from the footer. The search conditions are read
 * from the URL inside Suspense, so the page shell is static.
 */
export default function ImageCreditsPage() {
  return (
    <div className="kt-container flex-1 py-4 lg:pt-8 lg:pb-12">
      <Suspense fallback={<SectionSkeleton />}>
        <ImageCreditsSection />
      </Suspense>
    </div>
  );
}
