import type { Metadata } from "next";
import { Suspense } from "react";
import { AdminPage } from "@/features/admin/AdminPage";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";

export const metadata: Metadata = pageMetadata({ title: "관리", indexing: NOINDEX });

/**
 * `/admin` (user decision 2026-12-15): the operator account only; anyone else reads the same
 * "not found" screen as for an unknown address. The server guards every request by itself.
 */
export default function AdminRoute() {
  return (
    <div className="kt-container kt-page-y flex flex-1 flex-col">
      <Suspense>
        <AdminPage />
      </Suspense>
    </div>
  );
}
