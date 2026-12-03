"""Operator CLI: delete every stored news article and its team links (Brave terms 13(c)).

  uv run python -m app.news_purge

For the end of the Brave Search API agreement: stored search results are deleted after it
ends. Manual only (never scheduled). It shows the row counts and deletes only after the
operator types the confirmation phrase; anything else, or no terminal input, changes
nothing. The deletion cannot be undone. Stop the news collection first (NEWS_SCHEDULER_ENABLED
/ SCHEDULER_ENABLED off, or no Brave key), or the next refresh stores new rows.
"""

import argparse
import sys
from collections.abc import Callable

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.news import NewsArticle, NewsArticleTeam

CONFIRM_PHRASE = "delete all news"


def news_counts(session: Session) -> tuple[int, int]:
    articles = session.scalar(select(func.count()).select_from(NewsArticle)) or 0
    links = session.scalar(select(func.count()).select_from(NewsArticleTeam)) or 0
    return articles, links


def purge_news(session: Session) -> tuple[int, int]:
    """Delete all news rows (links first); the caller commits. Returns (articles, links)."""
    links = session.execute(delete(NewsArticleTeam)).rowcount
    articles = session.execute(delete(NewsArticle)).rowcount
    return articles, links


def main(
    argv: list[str] | None = None,
    *,
    session_factory: Callable[[], Session] | None = None,
    ask: Callable[[str], str] = input,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.news_purge",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.parse_args(argv)
    if session_factory is None:
        from app.db.session import get_sessionmaker

        session_factory = get_sessionmaker()

    with session_factory() as db:
        articles, links = news_counts(db)
        print(f"Stored news: {articles} articles, {links} team links. This cannot be undone.")
        try:
            answer = ask(f"Type '{CONFIRM_PHRASE}' to delete them all: ")
        except EOFError:
            answer = ""
        if answer.strip() != CONFIRM_PHRASE:
            print("Nothing deleted.", file=sys.stderr)
            return 2
        deleted = purge_news(db)
        db.commit()
        print(f"Deleted {deleted[0]} articles and {deleted[1]} team links.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
