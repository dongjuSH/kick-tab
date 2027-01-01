import type { components, paths } from "./schema";

/** Named aliases over the generated OpenAPI types. Never redeclare these by hand. */
type Schemas = components["schemas"];

export type TeamRef = Schemas["TeamRef"];
export type CompetitionRef = Schemas["CompetitionRef"];
export type MatchScore = Schemas["MatchScore"];
export type MatchSummary = Schemas["MatchSummary"];
export type MatchStatus = MatchSummary["status"];

export type TopMatches = Schemas["TopMatches"];
export type TopMatchItem = Schemas["TopMatchItem"];
export type TopMatchesMeta = Schemas["TopMatchesMeta"];
export type TopMatchesVersion = Schemas["TopMatchesVersion"];

export type MatchInfo = Schemas["MatchInfo"];
export type UpdatedMeta = Schemas["UpdatedMeta"];
export type MatchRecords = Schemas["MatchRecords"];
export type BlockStatus = MatchRecords["events"]["status"];
export type MatchEvent = Schemas["MatchEvent"];
export type StatRow = Schemas["StatRow"];
export type TeamLineup = Schemas["TeamLineup"];
export type LineupPlayer = Schemas["LineupPlayer"];
export type PlayerEvent = Schemas["PlayerEvent"];
export type PlayerSeasonData = Schemas["PlayerSeasonData"];
export type PlayerRating = Schemas["PlayerRating"];
export type KitColors = Schemas["KitColors"];
export type HeadToHead = Schemas["HeadToHead"];
export type MatchVideo = Schemas["MatchVideo"];
export type MatchVideoData = Schemas["MatchVideoData"];
export type PastMeeting = Schemas["PastMeeting"];
export type MatchContext = Schemas["MatchContext"];
export type ContextResult = Schemas["ContextResult"];
export type MatchTable = Schemas["MatchTable"];
export type ReviewList = Schemas["ReviewList"];
export type ReviewItem = Schemas["ReviewItem"];
export type ReviewSort = NonNullable<
  NonNullable<NonNullable<paths["/api/v1/fixtures/{fixture_id}/reviews"]["get"]["parameters"]["query"]>["sort"]>
>;

export type CompetitionItem = Schemas["CompetitionItem"];
export type CompetitionGroup = CompetitionItem["group"];
export type SeasonItem = Schemas["SeasonItem"];
export type ResultsPage = Schemas["ResultsPage"];
export type ResultsMeta = Schemas["ResultsMeta"];
export type LeagueStandings = Schemas["LeagueStandings"];
export type StandingRow = Schemas["StandingRow"];
export type TableRow = Schemas["TableRow"];
export type RecentMatch = Schemas["RecentMatch"];
export type KnockoutRound = Schemas["KnockoutRound"];
export type KnockoutTie = Schemas["KnockoutTie"];
export type KnockoutLeg = Schemas["KnockoutLeg"];
export type KnockoutTeamSlot = Schemas["KnockoutTeamSlot"];
export type KnockoutStage = KnockoutRound["stage"];
export type StandingsMeta = Schemas["StandingsMeta"];
export type StandingsSummary = Schemas["StandingsSummary"];
export type PlayerRankings = Schemas["PlayerRankings"];
export type PlayerRankItem = Schemas["PlayerRankItem"];
export type RankingType = PlayerRankings["type"];
export type BrowseTeam = Schemas["BrowseTeam"];
export type TeamsMeta = Schemas["TeamsMeta"];
export type TeamOverview = Schemas["TeamOverview"];
export type TeamFixtures = Schemas["TeamFixtures"];
export type TeamFixturesMeta = Schemas["TeamFixturesMeta"];
export type TeamSquad = Schemas["TeamSquad"];
export type SquadPlayer = Schemas["SquadPlayer"];
export type TeamSeasonStats = Schemas["TeamSeasonStats"];
export type TeamSeasonRecord = Schemas["TeamSeasonRecord"];
export type HomeAway = Schemas["HomeAway"];
export type TeamTransfers = Schemas["TeamTransfers"];
export type TransferHalf = Schemas["TransferHalf"];
export type TransferGroup = Schemas["TransferGroup"];
export type TeamSyncMeta = Schemas["TeamSyncMeta"];
export type ScheduleMeta = Schemas["ScheduleMeta"];
export type FixtureAvailability = Schemas["FixtureAvailability"];
export type FavoriteSchedule = Schemas["FavoriteSchedule"];
export type TeamSchedule = Schemas["TeamSchedule"];
export type NewsItem = Schemas["NewsItem"];
export type NewsBadge = NonNullable<NewsItem["badge"]>;
export type NewsMeta = Schemas["NewsMeta"];
export type NewsLink = Schemas["NewsLink"];

export type FeedbackCreate = Schemas["FeedbackCreate"];
export type FeedbackType = NonNullable<FeedbackCreate["type"]>;
export type FeedbackReceipt = Schemas["FeedbackReceipt"];

export type PhotoCredit = Schemas["PhotoCredit"];
export type ImageCreditsMeta = Schemas["ImageCreditsMeta"];
export type CreditPlayer = Schemas["CreditPlayer"];

export type ErrorResponse = Schemas["ErrorResponse"];

export type Member = Schemas["Member"];
export type MemberFavorites = Schemas["MemberFavorites"];
export type MyReview = Schemas["MyReview"];
export type ReviewRemovalItem = Schemas["ReviewRemovalItem"];
export type PasswordChange = Schemas["PasswordChangeRequest"];
export type SocialOptions = Schemas["SocialOptions"];
export type SocialPending = Schemas["SocialPending"];
export type WithdrawalPending = Schemas["WithdrawalPending"];
export type EmailCodeSent = Schemas["EmailCodeSent"];
export type EmailCodeVerified = Schemas["EmailCodeVerified"];
export type VerificationPurpose = Schemas["EmailCodeRequest"]["purpose"];

// The operator's page (review moderation).
export type AdminSession = Schemas["AdminSession"];
export type AdminReviews = Schemas["AdminReviews"];
export type HeldReview = Schemas["HeldReview"];
export type NoticeProblem = Schemas["NoticeProblem"];
export type RemovalOutcome = Schemas["RemovalOutcome"];
export type RemovalReason = Schemas["RemoveRequest"]["reason"];

// SEO C sitemap list (GET /sitemap).
export type SitemapData = Schemas["SitemapData"];
export type SitemapResponse = Schemas["SitemapResponse"];
