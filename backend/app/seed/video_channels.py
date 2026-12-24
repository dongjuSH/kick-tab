"""Official YouTube channels read for match videos (chat 04, 2026-12-14).

Order of preference on a match page: domestic Korean highlights > overseas highlights >
key moments. Domestic rights 2026-27 (official announcements and the broadcasters'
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
    # Titles made of a headline and the round, read by their own rule (`_ROUND_HEADLINE`).
    round_headlines: bool = False
    # What "Supercup" alone means in its titles ("Supercup 2026", Codex N10).
    own_super_cup: int | None = None


# Cups (2026-12-24): until then only the leagues and UEFA cups were listed and every cup video was
# held (the Italian super cup of 2026-12-22). A cup's video links only when its title names the
# cup (`UNNAMED_COMPETITIONS`), so a cup is listed once the broadcaster shows it: the title is
# the proof that the channel posted it.
_COUPANG = (39, 140, 78, 61, 45, 48, 528, 143, 556, 81, 529, 66, 526)
_SPOTV = (2, 3, 848, 135, 531, 137, 547)

CHANNELS: tuple[ChannelSeed, ...] = (
    ChannelSeed("coupangplay", "@coupangplaysports", "domestic", "ko", _COUPANG),
    ChannelSeed("spotv", "@SPOTV", "domestic", "ko", _SPOTV),
    ChannelSeed("premierleague", "@premierleague", "overseas", "en", (39,)),
    ChannelSeed("laliga", "@LaLiga", "overseas", "es", (140,), embed=False),
    ChannelSeed("bundesliga", "@bundesliga", "overseas", "en", (78, 529), own_super_cup=529),
    ChannelSeed("seriea", "@SerieA", "overseas", "en", (135, 137, 547)),
    ChannelSeed(
        "ligue1", "@Ligue1", "overseas", "fr", (61, 526), embed=False, round_headlines=True
    ),
    ChannelSeed("uefa", "@UEFA", "overseas", "en", (2, 3, 848, 531), embed=False),
)

# What a broadcaster showed in each season, by handle: a match is judged by its own season, so
# rights that move later never unlink an older season's videos. 2025-26 (checked 2026-12-22):
# Coupang Play had the Premier League from that season on, with LaLiga, Bundesliga and Ligue 1;
# SPOTV the UEFA club competitions and Serie A. A season not listed, and every league / UEFA
# channel, uses the stored channel's `competition_ids`.
SEASON_COMPETITIONS: dict[str, dict[int, frozenset[int]]] = {
    "@coupangplaysports": {
        2025: frozenset(_COUPANG),
        2026: frozenset(_COUPANG),
    },
    "@SPOTV": {
        2025: frozenset(_SPOTV),
        2026: frozenset(_SPOTV),
    },
}
ROUND_HEADLINE_HANDLES = frozenset(c.handle for c in CHANNELS if c.round_headlines)
OWN_SUPER_CUPS = {c.handle: c.own_super_cup for c in CHANNELS if c.own_super_cup}
