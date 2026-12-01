import type { Metadata } from "next";
import { Suspense } from "react";
import { ImageCreditsSection } from "@/features/image-credits/ImageCreditsSection";
import { SectionSkeleton } from "@/features/schedule/ScheduleSection";

export const metadata: Metadata = { title: "이미지 출처" };

/**
 * `/image-credits?q=&player=&page=` (chat 01, image decision 2026-12-01): rights notice and the
 * credit of every shown player photo, linked from the footer. The search conditions are read
 * from the URL inside Suspense, so the page shell is static.
 */
export default function ImageCreditsPage() {
  return (
    <div className="kt-container flex-1 py-6 lg:py-8">
      <Suspense fallback={<SectionSkeleton />}>
        <ImageCreditsSection />
      </Suspense>
    </div>
  );
}
