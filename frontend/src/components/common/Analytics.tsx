import Script from "next/script";
import { GA_MEASUREMENT_ID } from "@/lib/analytics";

/**
 * Loads gtag.js after the page is interactive, so it never delays the first paint. Renders
 * nothing without a measurement ID. The CSP (server Caddyfile) allows the Google tag hosts.
 */
export function Analytics() {
  if (!GA_MEASUREMENT_ID) return null;
  const id = JSON.stringify(GA_MEASUREMENT_ID);
  return (
    <>
      <Script src={`https://www.googletagmanager.com/gtag/js?id=${encodeURIComponent(GA_MEASUREMENT_ID)}`} strategy="afterInteractive" />
      <Script id="ga4-init" strategy="afterInteractive">
        {`window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}window.gtag=gtag;gtag('js',new Date());gtag('config',${id});`}
      </Script>
    </>
  );
}
