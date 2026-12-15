"""Official YouTube channels read for match videos (chat 04, 2026-12-14).

Order of preference on a match page: domestic Korean highlights > domestic key moments >
overseas official. Domestic rights 2026-27 (official announcements and the broadcasters'
schedules, checked 2026-12-14): Coupang Play — Premier League, LaLiga, Bundesliga, Ligue 1;
SPOTV — UEFA club competitions (to 2026-27) and Serie A. Club channels are not read: about
100 channels would cost ~2,400 units a day for one page an hour (over the 2,000 cap).

`handle` is resolved to the channel id with channels.list (1 unit) when the channel is
registered (`python -m app.video_admin register`); only `channel_id` is stored and used.

All eight start published (user decision 2026-12-14, after the private trial: 180 links, none
wrong). Publication only matters once VIDEO_LINKS_ENABLED is on; `publish <channel> off`
stops one, and registering again never turns a stopped channel back on.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ChannelSeed:
    key: str
    handle: str
    tier: str  # domestic / overseas
    language: str
    competition_ids: tuple[int, ...]
    publish: bool = True
    # Plays in other sites' players. Checked 2026-12-14 from a local page with the same embed
    # as KickTab (youtube-nocookie, Referer origin): LaLiga 12/12 and Ligue 1 12/12 videos
    # blocked (player error 150), UEFA 9/10; the other five 0 of 2-6.
    embed: bool = True


CHANNELS: tuple[ChannelSeed, ...] = (
    ChannelSeed("coupangplay", "@coupangplaysports", "domestic", "ko", (39, 140, 78, 61)),
    ChannelSeed("spotv", "@SPOTV", "domestic", "ko", (2, 3, 848, 135)),
    ChannelSeed("premierleague", "@premierleague", "overseas", "en", (39,)),
    ChannelSeed("laliga", "@LaLiga", "overseas", "es", (140,), embed=False),
    ChannelSeed("bundesliga", "@bundesliga", "overseas", "en", (78,)),
    ChannelSeed("seriea", "@SerieA", "overseas", "en", (135,)),
    ChannelSeed("ligue1", "@Ligue1", "overseas", "fr", (61,), embed=False),
    ChannelSeed("uefa", "@UEFA", "overseas", "en", (2, 3, 848), embed=False),
)
