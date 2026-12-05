import type { NextConfig } from "next";

// Server-only origin of the FastAPI backend. The browser always calls same-origin /api/*.
const backendOrigin = (process.env.BACKEND_ORIGIN ?? "http://localhost:8000").replace(/\/+$/, "");

/**
 * Crawlers and link-preview bots that get the page metadata in <head> before the page streams
 * (SEO C). Setting this replaces Next's own list, so that list (Next 16.4.6
 * `HTML_LIMITED_BOT_UA_RE`: Google crawlers, Bing, Yeti, link previews ...) is kept in full and
 * the search crawlers it leaves to streaming are added: Googlebot itself (Google and Naver
 * both ask for the canonical in <head>), Daum and Kakao link previews. Only named bots: a
 * loose "bot" would also catch phones such as "Cubot" and slow their first paint.
 */
const HTML_LIMITED_BOTS =
  /[\w-]+-Google|Google-[\w-]+|Chrome-Lighthouse|Slurp|DuckDuckBot|baiduspider|yandex|sogou|bitlybot|tumblr|vkShare|quora link preview|redditbot|ia_archiver|Bingbot|BingPreview|applebot|facebookexternalhit|facebookcatalog|Twitterbot|LinkedInBot|Slackbot|Discordbot|WhatsApp|SkypeUriPreview|Yeti|googleweblight|Googlebot|Daum(?:oa)?\/|kakaotalk-scrap|TelegramBot/i;

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  htmlLimitedBots: HTML_LIMITED_BOTS,
  // The proxy (src/proxy.ts) sees the address the router itself compares rewrites with. Without
  // this, `next start --hostname 127.0.0.1` behind HTTPS gives the proxy https://localhost:…, the
  // router https://127.0.0.1:…, and the not-found rewrite leaves as an outside request (500).
  skipProxyUrlNormalize: true,
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${backendOrigin}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
