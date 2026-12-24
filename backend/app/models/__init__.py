"""ORM models. Import every model here so Alembic sees the full metadata."""

from app.models.api_quota import ApiQuotaDay, ApiSendPace
from app.models.feedback import Feedback
from app.models.fixture import Fixture
from app.models.image_asset import ImageAsset
from app.models.lineup_records import (
    CoachNameByName,
    CoachNameKo,
    LineupRecordDay,
    LineupTeamStat,
    LineupTeamSync,
)
from app.models.match_detail import FixtureDetail, FixtureEvent, HeadToHead, TeamForm
from app.models.moderation import (
    AdminConfirmation,
    ClosingNotice,
    ReviewMailSend,
    ReviewModerationLog,
    ReviewRemoval,
    ReviewStrike,
)
from app.models.name_ko import PlayerName, PlayerNameBatch, TeamNameKo
from app.models.news import NewsArticle, NewsArticleTeam
from app.models.player_photo import PlayerNameAlias, PlayerPhoto
from app.models.reference import (
    Competition,
    CompetitionSeason,
    Team,
    TeamAlias,
    TeamCompetitionSeason,
)
from app.models.review import Review, ReviewReaction
from app.models.social import KakaoUnlinkNotice, SocialSignup
from app.models.standings import (
    LeagueSync,
    Player,
    PlayerRanking,
    PlayerSeasonStat,
    Standing,
)
from app.models.sync_run import SyncRun
from app.models.team_detail import (
    SquadMember,
    TeamCoach,
    TeamPlayerStat,
    TeamSeasonStat,
    TeamSync,
    Transfer,
)
from app.models.top_matches import Top5Attempt, Top5Publication, Top5Week, WeeklyTopMatch
from app.models.user import (
    AuthIdentity,
    EmailVerification,
    MemberFavorite,
    RefreshToken,
    TermsAgreement,
    User,
)
from app.models.video import VideoCandidate, VideoChannel, YouTubeUnits

__all__ = [
    "AdminConfirmation",
    "ApiQuotaDay",
    "ApiSendPace",
    "AuthIdentity",
    "EmailVerification",
    "MemberFavorite",
    "RefreshToken",
    "TermsAgreement",
    "User",
    "ClosingNotice",
    "CoachNameByName",
    "CoachNameKo",
    "Competition",
    "CompetitionSeason",
    "Feedback",
    "Fixture",
    "FixtureDetail",
    "FixtureEvent",
    "HeadToHead",
    "ImageAsset",
    "KakaoUnlinkNotice",
    "LeagueSync",
    "LineupRecordDay",
    "LineupTeamStat",
    "LineupTeamSync",
    "NewsArticle",
    "NewsArticleTeam",
    "Player",
    "PlayerName",
    "PlayerNameBatch",
    "PlayerNameAlias",
    "PlayerPhoto",
    "PlayerRanking",
    "PlayerSeasonStat",
    "Review",
    "ReviewMailSend",
    "ReviewModerationLog",
    "ReviewReaction",
    "ReviewRemoval",
    "ReviewStrike",
    "SocialSignup",
    "SquadMember",
    "Standing",
    "SyncRun",
    "Team",
    "TeamAlias",
    "TeamCoach",
    "TeamCompetitionSeason",
    "TeamForm",
    "TeamNameKo",
    "TeamPlayerStat",
    "TeamSeasonStat",
    "TeamSync",
    "Top5Attempt",
    "Transfer",
    "VideoCandidate",
    "VideoChannel",
    "YouTubeUnits",
    "Top5Publication",
    "Top5Week",
    "WeeklyTopMatch",
]
