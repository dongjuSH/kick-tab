import type { MetadataRoute } from "next";
import { SITE_ORIGIN } from "@/lib/seo/metadata";

/**
 * robots.txt (SEO C): everything may be crawled. Pages that must not appear in search say so
 * with noindex (a blocked page could never show it), and the API and build files stay open so
 * a crawler that renders pages sees what people see; the provider is protected by the shared
 * budget (SEO A), not here.
 */
export default function robots(): MetadataRoute.Robots {
  return { rules: { userAgent: "*", allow: "/" }, sitemap: `${SITE_ORIGIN}/sitemap.xml` };
}
