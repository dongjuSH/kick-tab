from datetime import date
from pathlib import Path

from pydantic import SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_env: str = "local"
    # Browser origins allowed for CORS and for the CSRF Origin check.
    cors_origins: list[str] = ["http://localhost:3000"]
    # X-Forwarded-For is trusted only when the direct peer is one of these (the local
    # Next.js rewrite proxy by default).
    trusted_proxies: list[str] = ["127.0.0.1", "::1"]

    # Only one instance may run the in-process scheduler (guide §6.5).
    scheduler_enabled: bool = False
    # Run only news on an instance that should not start the other collection/AI jobs.
    news_scheduler_enabled: bool = False
    # Paid daily name run (`player_names_daily`, Gemini): off until the user approves it; even
    # then it runs only in its 12:20 KST slot, never as a start-up catch-up (⑥ 2026-12-12).
    names_daily_enabled: bool = False

    # Season records of lineup teams outside the five leagues (`lineup_team_records`, 04
    # 2026-12-17): scheduled runs stay off until switched on; a run by hand needs no switch.
    # The limit is per UTC day, every attempt counted, inside the shared scheduled line.
    lineup_records_enabled: bool = False
    lineup_records_daily_limit: int = 1000

    # API-Football protection (Pro plan: 7,500/day, 300/min).
    api_football_base_url: str = "https://v3.football.api-sports.io"
    # Shared by every process through api_quota_days / api_send_pace (10 SEO A, 2026-12-04):
    # the whole day may use `api_football_daily_budget`; each lower priority stops once the
    # day's total reaches its line, and two of them also have a cap of their own (a cap is a
    # ceiling, not a promise: the line can stop a bucket first).
    api_football_daily_budget: int = 7000  # live (fixtures_live, TOP 5) may use up to here
    api_football_per_minute: int = 250  # one shared send every 60/250 s = 0.24 s
    api_quota_scheduled_stop: int = 6000  # other collection jobs, manual and force runs
    api_quota_view_stop: int = 4500  # supplements while a visitor opens a match or team
    api_quota_view_cap: int = 300
    api_quota_view_max_wait: float = 3.0  # seconds a page waits for a send slot at most
    api_quota_backfill_stop: int = 3000  # filling past match records (later job)
    api_quota_backfill_cap: int = 1500

    # Current season as the API season value (2026 = 2026-27, CMP-003). Main schedule,
    # team search and the team-detail allow set use it.
    current_season: int = 2026
    # First season kept for past results and standings (2025 = 2025-26, HIST-003). Every
    # season from here to current_season is managed; a new season adds a row, never removes.
    first_season: int = 2025
    # Public images (chat 01, image decision 2026-12-01): files are kept in a private Supabase
    # Storage bucket and served from our own address through a disk cache on each server, so
    # browsers never load provider or Wikimedia URLs. The key stays on the backend only.
    supabase_url: str = ""
    supabase_storage_key: SecretStr = SecretStr("")
    image_bucket: str = "kicktab-images"
    image_cache_dir: Path = BACKEND_DIR / "media"
    # How long a server reuses its list of chosen assets before reading it again.
    image_index_ttl_seconds: int = 60
    # How long collected news metadata is kept and shown (V-09 decides the final value).
    news_retention_hours: int = 72
    # News from the Brave Search API (P-08, 2026-12-01; per-competition refresh 2026-12-03).
    # The job runs every hour on the hour and sends one request per query (competition) that
    # is due. Hours between refreshes of one query, counted from 00:00 KST: on a day its
    # competition has a match (KST date) NEWS_MATCHDAY_INTERVAL_HOURS, otherwise
    # NEWS_OFFDAY_INTERVAL_HOURS. Both divide 24. Local: once a day (00:00 KST);
    # production 4 (00·04·08·12·16·20) and 8 (00·08·16).
    news_matchday_interval_hours: int = 24
    news_offday_interval_hours: int = 24
    # Requests allowed per KST day, retries and failed requests included; the run stops
    # before going over (local: one refresh of the 8 queries; production 48 = 8 × 6).
    news_daily_request_limit: int = 8
    # Monthly spend stop for the Brave billing month (UTC): our own request count × the price
    # per 1,000 requests, without the provider's free monthly credit (counted conservatively).
    news_monthly_budget_usd: float = 11.0
    news_cost_per_1000_usd: float = 10.0
    # Operator alerts for a stopped (limit) or repeatedly failing news collection. Empty =
    # logged only.
    news_alert_discord_webhook_url: SecretStr = SecretStr("")

    # Official match videos from YouTube (chat 04, 2026-12-14). The key is restricted to the
    # YouTube Data API v3 and the server's addresses; never logged. The collection job only
    # reads channel upload lists and video states (no search.list). Self-imposed daily cap in
    # quota units (Pacific day, like the provider's own reset); the run stops before going over.
    youtube_api_key: SecretStr = SecretStr("")
    youtube_daily_unit_limit: int = 2000
    # Both off until the terms that mention YouTube take effect (user decision 2026-12-14):
    # links shows the video tab (official link only); player also loads the embedded player
    # after the visitor presses play.
    video_links_enabled: bool = False
    video_player_enabled: bool = False
    # 2026-12-30 (privacy policy of that day, docs/youtube-video-drafts.md 6.5): no consent
    # buttons; the player loads when the visitor opens the video tab. Off: the consent screen.
    video_direct_open: bool = False

    api_football_key: SecretStr = SecretStr("")
    brave_search_api_key: SecretStr = SecretStr("")
    database_url: SecretStr = SecretStr("")
    # Discord channel webhook for new feedback. The URL contains a token: keep it secret.
    # Empty = notifications off (feedback is still stored).
    feedback_discord_webhook_url: SecretStr = SecretStr("")

    # AI weekly TOP 5 (chat 04, TOP 5 policy in the planning docs). The key goes straight
    # to the SDK client; GOOGLE_API_KEY is never read. Free tier: public match data only.
    gemini_api_key: SecretStr = SecretStr("")
    # The only TOP 5 model: Gemini 4 Neon on the paid tier (user decision 2026-11-23 after a
    # one-request comparison with Hydrogen). No lower fallback model (2026-11-19: its
    # reasons were too weak to show); transient errors are retried within the attempt.
    top5_llm_model: str = "gemini-4-neon"
    # Thinking limit sent with the request (minimal/low/medium/high; empty = model default).
    # "low" keeps the answer within the attempt's time limit (93 s observed with default).
    top5_llm_thinking_level: str = "low"
    # Time limit of one attempt (evidence + model requests). The automatic attempt is also
    # cut at Monday 00:12 KST (the selection window); a manual recovery uses the full limit.
    top5_attempt_timeout_seconds: int = 720
    # Separate Discord channel for operator alerts (failed selection). Empty = alerts off.
    top5_alert_discord_webhook_url: SecretStr = SecretStr("")

    # Member auth (chat 02, guide §6.2). The JWT secret signs access tokens and keys the
    # verification-code hashes; empty = member features answer 503 instead of signing.
    auth_jwt_secret: SecretStr = SecretStr("")
    # Mail for verification codes (P-01): Resend SMTP (smtp.resend.com:587, STARTTLS, user
    # "resend", password = API key). Without a host and username nothing is sent (503).
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    email_from: str = ""
    # Service-wide verification mails, kept under the provider quota (Resend free tier:
    # 100/day). Raise both when the plan changes; per-IP and per-address limits stay.
    email_daily_limit: int = 90
    email_hourly_limit: int = 30
    # Review moderation (user decision 2026-12-15). Both switches stay off until the terms that
    # describe them take effect, and neither does anything before `review_rules_start` (a KST
    # date, the day those terms apply; empty = never). Violations are counted from that day.
    # checks: block/hide at save time. admin: the operator's page, counts and notice mails.
    review_checks_enabled: bool = False
    review_admin_enabled: bool = False
    review_rules_start: date | None = None
    # Notice mails in any 24 hours, inside the limits above (sign-up codes must keep room).
    review_mail_daily_limit: int = 20
    # Stops the notice mails alone (a fault in them); whatever waits goes out afterwards.
    review_mails_paused: bool = False
    # Kakao and Google sign-in (docs/social-login-plan.md). Off = no buttons, and starting,
    # finishing or signing up that way answers 404; leaving, ending Kakao's link and Kakao's
    # own notices work either way. The callback address is built from the base below only.
    social_login_enabled: bool = False
    social_redirect_base: str = "http://localhost:3000"
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    kakao_rest_api_key: str = ""
    kakao_client_secret: SecretStr = SecretStr("")
    # The app's primary admin key: ends links, and is what Kakao shows us in its notices.
    kakao_admin_key: SecretStr = SecretStr("")
    kakao_app_id: str = ""
    # Cloudflare Turnstile secret for the human check before a code is mailed (10 deploy).
    # Empty = no check in local/test; outside local the request is refused instead (503).
    turnstile_secret_key: SecretStr = SecretStr("")
    # Version recorded in terms_agreements (P-12): the published documents' version
    # (2026-12-03 release). Change it together with the documents' version.
    terms_version: str = "2026-12-22"

    @field_validator("review_rules_start", mode="before")
    @classmethod
    def _empty_start_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator(
        "news_matchday_interval_hours",
        "news_offday_interval_hours",
        "news_daily_request_limit",
        "news_monthly_budget_usd",
        "news_cost_per_1000_usd",
        mode="before",
    )
    @classmethod
    def _empty_news_value_is_default(cls, value: object, info: ValidationInfo) -> object:
        # `.env.example` lists these names with empty values: empty = the default here.
        if isinstance(value, str) and not value.strip():
            return cls.model_fields[info.field_name].default
        return value

    @field_validator("news_matchday_interval_hours", "news_offday_interval_hours")
    @classmethod
    def _whole_day_divisor(cls, value: int, info: ValidationInfo) -> int:
        # Fixed hours of the KST day keep a restart from pushing the next refresh back.
        if value <= 0 or 24 % value:
            raise ValueError(
                f"{(info.field_name or '').upper()} must divide 24 (1, 2, 3, 4, 6, 8, 12, 24)"
            )
        return value

    @property
    def secure_cookies(self) -> bool:
        """Auth cookies carry Secure outside local development (§10.5)."""
        return self.app_env not in ("local", "development", "test")


settings = Settings()
