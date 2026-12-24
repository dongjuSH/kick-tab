"""Operator CLI for the terms (articles 8 and 9). Everyday work is on the admin page; these
are the steps that must not be reachable from the web, and a fallback for the page:

  uv run python -m app.moderation grant-admin <email>          one operator account only
  uv run python -m app.moderation revoke-admin <email>
  uv run python -m app.moderation history <email>              counts, notices, removal ids
  uv run python -m app.moderation release-review <review_id>
  uv run python -m app.moderation hide-review <review_id>      a rights request, 30 days at most
  uv run python -m app.moderation rights                       who has to be told of what
  uv run python -m app.moderation rights-told <measure> requester|author
  uv run python -m app.moderation remove-review <review_id> --reason <reason>
  uv run python -m app.moderation overturn <removal_id>        an accepted appeal
  uv run python -m app.moderation corrected <email> <violation>:<facts> ...
                                                               told these corrected facts
  uv run python -m app.moderation notice-text <violation>      a notice to send by hand, read
                                                               right before sending it
  uv run python -m app.moderation confirm-delivery <email> --event delivered|bounced
      --mail-id <id on the Resend page> --at "2027-02-01 09:30"                       (KST)
  uv run python -m app.moderation closing-notice <email> --reason <reason>
      --proof reply|delivery-record --mail-id <Message-ID> --arrived "2027-02-01 09:30"
      --violation <id>:<facts> | --separate
                       the fourth step it announces (as `notice-text` shows it), or a serious
                       violation apart from the count
  uv run python -m app.moderation cancel-closing-notice <email>
  uv run python -m app.moderation appeal <email> open|done
  uv run python -m app.moderation close-account <email> --confirm
  uv run python -m app.moderation withdrawals                  leaving, waiting for Kakao
  uv run python -m app.moderation finish-withdrawal <email> --confirm
                                                               after ending the link by hand in
                                                               Kakao's console
  uv run python -m app.moderation restrict <email> --days 7|30
  uv run python -m app.moderation lift <email>                 the one set by hand only
  uv run python -m app.moderation review-terms <email> applied|old|refused
                                                               old, refused: also ends every
                                                               counted violation

<email> may also be the nickname that the admin page shows.

Notices of counted removals are mailed by the server (`services/review_mail.py`), four per
member at most. Past them the admin page asks for a notice by hand: send `notice-text` from
the operator's mailbox, then press '직접 보냄'; before closing the account, record it with
`closing-notice`, which then stands only as long as that step does. A serious
violation has no counted steps: the operator writes its notice and records it with
`closing-notice` once it is known to have arrived. `close-account` needs a notice that arrived
seven whole days ago, no open explanation and no mail left to correct, for both kinds.
"""

import argparse
import sys
from datetime import UTC, datetime

from app.core.kst import KST
from app.db.session import get_sessionmaker
from app.models.moderation import REMOVAL_REASONS
from app.services import moderation, withdrawal


def _kst(value: str) -> datetime:
    for pattern in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, pattern).replace(tzinfo=KST)
        except ValueError:
            continue
    raise argparse.ArgumentTypeError("use YYYY-MM-DD or 'YYYY-MM-DD HH:MM' (KST)")


def _facts(value: str) -> tuple[int, int]:
    violation, _, facts = value.partition(":")
    if not (violation.isdecimal() and facts.isdecimal()):
        raise argparse.ArgumentTypeError("use <violation>:<facts> as `history` shows them")
    return int(violation), int(facts)


def _show(moment: datetime | None) -> str:
    return f"{moment.astimezone(KST):%Y-%m-%d %H:%M} KST" if moment else "-"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.moderation",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def member(name: str, text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text)
        command.add_argument("email")
        return command

    member("grant-admin", "make this account the operator")
    member("revoke-admin", "take the operator rights away")
    member("history", "confirmed violations, notices and removals")
    member("restrict", "block writing/editing reviews by hand").add_argument(
        "--days", type=int, required=True, choices=moderation.RESTRICTION_DAYS
    )
    member("lift", "end a restriction set by hand now")
    member("corrected", "the member was told the corrected count and restriction").add_argument(
        "told", nargs="+", type=_facts, metavar="violation:facts", help="as `history` shows them"
    )
    member("review-terms", "whether the changed review terms apply").add_argument(
        "state", choices=moderation.TERMS_STATES
    )
    delivery = member("confirm-delivery", "what Resend shows for the closing notice")
    delivery.add_argument("--event", required=True, choices=("delivered", "bounced"))
    delivery.add_argument("--mail-id", required=True)
    delivery.add_argument("--at", type=_kst, required=True)
    notice = member("closing-notice", "record a closing notice written by hand that arrived")
    notice.add_argument("--reason", required=True, choices=REMOVAL_REASONS)
    notice.add_argument("--proof", required=True, choices=moderation.PROOFS)
    notice.add_argument("--mail-id", required=True)
    notice.add_argument("--arrived", type=_kst, required=True)
    about = notice.add_mutually_exclusive_group(required=True)
    about.add_argument("--violation", type=_facts, help="violation id:facts (see notice-text)")
    about.add_argument("--separate", action="store_true", help="not about the fourth step")
    member("cancel-closing-notice", "its explanation was accepted")
    member("appeal", "an explanation is being looked at").add_argument(
        "state", choices=("open", "done")
    )
    close = member("close-account", "delete the account (as withdrawal)")
    close.add_argument("--confirm", action="store_true", help="required: cannot be undone")
    commands.add_parser("withdrawals", help="members leaving whose Kakao link has not ended")
    hand = member("finish-withdrawal", "delete a leaving member after ending the link at Kakao")
    hand.add_argument("--confirm", action="store_true", help="required: cannot be undone")

    text = commands.add_parser("notice-text", help="address and text of a notice to send by hand")
    text.add_argument("violation_id", type=int)
    commands.add_parser("rights", help="measures someone was not told of yet")
    told = commands.add_parser("rights-told", help="told the requester or the author")
    told.add_argument("measure_id", type=int, help="as `rights` shows it")
    told.add_argument("who", choices=moderation.TOLD)
    release = commands.add_parser("release-review", help="show a hidden review again")
    release.add_argument("review_id", type=int)
    hide = commands.add_parser("hide-review", help="hide it while a rights request is judged")
    hide.add_argument("review_id", type=int)
    remove = commands.add_parser("remove-review", help="delete a review")
    remove.add_argument("review_id", type=int)
    remove.add_argument("--reason", required=True, choices=REMOVAL_REASONS)
    overturn = commands.add_parser("overturn", help="an accepted appeal")
    overturn.add_argument("removal_id", type=int)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command in ("close-account", "finish-withdrawal") and not args.confirm:
        print(f"{args.command} deletes the account for good; add --confirm", file=sys.stderr)
        return 2
    now = datetime.now(UTC)
    with get_sessionmaker()() as db:
        try:
            _run(db, args, now)
        except moderation.ModerationError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    return 0


def _run(db, args: argparse.Namespace, now: datetime) -> None:
    match args.command:
        case "grant-admin" | "revoke-admin":
            granted = args.command == "grant-admin"
            moderation.set_admin(db, args.email, granted)
            print("Operator rights granted" if granted else "Operator rights revoked")
        case "history":
            user, strikes, removals, notice = moderation.history(db, args.email)
            print(
                f"Restricted until: {_show(user.review_restricted_until)} "
                f"(by hand: {_show(user.review_manual_until)}); "
                f"closing: {user.review_closing}; review terms: {user.review_terms}; "
                f"automatic mails: {user.review_mail_count}; address: {user.email}"
            )
            if notice is not None:
                print(
                    f"closing notice by hand: {notice.reason}, arrived {_show(notice.arrived_at)} "
                    f"({notice.proof}, {notice.mail_ref}"
                    + (f", for violation {notice.strike_id})" if notice.strike_id else ")")
                    + (", appeal open" if notice.appeal_open else "")
                )
            outdated = {s.id for s in moderation.to_correct(db, user.id)}
            for s in strikes:
                state = "overturned" if s.voided_at else f"step {s.step}"
                print(
                    f"violation {s.id}: {state}, {_show(s.confirmed_at)}, mail {s.mail_state}, "
                    f"accepted {_show(s.mail_accepted_at)}, "
                    f"{s.mail_event or 'delivered'} {_show(s.mail_event_at)}"
                    + (", appeal open" if s.appeal_open else "")
                    + (
                        ", of earlier facts"
                        if s.mail_accepted_at and s.mail_told != s.mail_facts
                        else ""
                    )
                    + (
                        f", THE MAIL NEEDS A CORRECTION ({s.id}:{s.mail_facts})"
                        if s.id in outdated
                        else ""
                    )
                )
            for r in removals:
                print(
                    f"removal {r.id}: match {r.fixture_id}, {r.reason}, {_show(r.removed_at)}, "
                    f"violation {r.strike_id or '-'}, seen {_show(r.seen_at)}"
                    + (", overturned" if r.overturned_at else "")
                )
        case "release-review":
            moderation.release_review(db, args.review_id)
            print("Review shown again")
        case "hide-review":
            moderation.hide_review(db, args.review_id, now)
            print(
                "Review hidden. Tell the requester and the author, then run `rights-told` for "
                "each with the number that `rights` shows. Decide within 30 days: after that "
                "the hold ends by itself"
            )
        case "rights":
            waiting = moderation.rights_to_tell(db)
            for m in waiting:
                print(
                    f"measure {m.id}: review {m.review_id} {m.action} {_show(m.at)}, "
                    f"tell the {' and the '.join(m.untold)}"
                )
            if not waiting:
                print("Nobody left to tell")
        case "rights-told":
            moderation.mark_told(db, args.measure_id, args.who, now)
            print("Recorded")
        case "remove-review":
            removed = moderation.remove_review(db, args.review_id, args.reason, now)
            outcome = removed.outcome
            print(f"Removal {removed.removal_id} (match {removed.fixture_id})")
            if outcome.step is None:
                print(f"Not counted ({outcome.uncounted}); no mail. Author: {removed.author_email}")
                if outcome.uncounted == "terms":
                    print(
                        "Tell the author the match and the reason by mail: the earlier terms ask it"
                    )
            else:
                print(
                    f"Step {outcome.step}; restricted until {_show(outcome.restricted_until)}; "
                    + (
                        "write the notice by hand (see the admin page in about ten minutes)"
                        if outcome.by_hand
                        else "the notice goes out about ten minutes after the first removal"
                    )
                )
        case "overturn":
            strikes = moderation.overturn_removal(db, args.removal_id, now)
            print(f"Overturned; {len(strikes)} violation(s) remain. Answer the member by mail.")
            print(
                "If `history` says that a notice mail needs a correction, give the corrected count "
                "and restriction in that answer, then run `corrected` with the numbers shown there"
            )
        case "corrected":
            moderation.mark_corrected(db, args.email, dict(args.told))
            print(f"{len(args.told)} notice(s) marked as corrected")
        case "notice-text":
            by_hand = moderation.notice_to_write(db, args.violation_id, now)
            if by_hand.replaces:
                print(
                    "An earlier notice is out, or may be: say in this mail that it replaces "
                    "the earlier one.\n"
                )
            print(f"Violation and facts: {args.violation_id}:{by_hand.facts}")
            print(f"To: {by_hand.to}\nSubject: {by_hand.subject}\n\n{by_hand.text}")
        case "confirm-delivery":
            earliest = moderation.confirm_delivery(
                db, args.email, args.event, args.mail_id, args.at, now
            )
            if earliest is None:
                print("Recorded; the member did not get it, so the account cannot be closed")
            else:
                print(f"Recorded; the account may be closed from {_show(earliest)}")
        case "closing-notice":
            earliest = moderation.record_closing_notice(
                db,
                args.email,
                args.reason,
                args.proof,
                args.mail_id,
                args.arrived,
                now,
                announces=None if args.separate else args.violation,
            )
            print(f"Recorded; the account may be closed from {_show(earliest)}")
        case "cancel-closing-notice":
            moderation.cancel_closing_notice(db, args.email)
            print("Closing notice cancelled")
        case "review-terms":
            ended, shown = moderation.set_review_terms(db, args.email, args.state, now)
            print(f"Review terms: {args.state}")
            if ended or shown:
                print(
                    f"{ended} violation(s) no longer count and {shown} hidden review(s) are shown "
                    "again. Tell the member by mail; `history` shows which notices need a "
                    "correction, and the earlier terms ask for the reason of each removal"
                )
        case "appeal":
            moderation.set_appeal(db, args.email, args.state == "open")
            print(f"Appeal {args.state}")
        case "restrict":
            until = moderation.restrict_reviews(db, args.email, args.days, now)
            print(f"Reviews restricted until {_show(until)}")
        case "lift":
            left = moderation.lift_restriction(db, args.email)
            print(f"Lifted; a counted one runs until {_show(left)}" if left else "Lifted")
        case "close-account":
            if moderation.close_account(db, args.email, now):
                print("Account closed")
            else:
                print(
                    "Every session is over, but Kakao did not end its link yet: the account is "
                    "deleted by the daily clean-up once it has (see `withdrawals`)"
                )
        case "withdrawals":
            for user in withdrawal.waiting(db):
                state = user.withdrawal_state or {}
                print(
                    f"{user.email}: since {_show(user.withdrawal_started_at)}, by "
                    f"{state.get('by')}, {state.get('failures', 0)} failed attempt(s)"
                )
        case "finish-withdrawal":
            user = moderation._member(db, args.email)
            if not withdrawal.finish_by_hand(db, user):
                raise moderation.ModerationError("This member is not leaving")
            print("Account deleted")


if __name__ == "__main__":
    raise SystemExit(main())
