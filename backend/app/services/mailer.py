"""Mail in the site's look (guide §6.2, P-01): an `EmailSender` with an SMTP implementation,
shared by the verification codes and the review notices (`review_mail.py`).

With SMTP settings (host + username) every environment, local included, sends real mail
through STARTTLS (Resend: smtp.resend.com:587, user "resend", API key as the password,
from an address on the verified kicktab.app domain). Without them nothing is
sent and the request fails (503): no code is ever written to a log. Automatic tests inject
their own recording sender instead.
"""

import html
import logging
import smtplib
import socket
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr
from typing import Protocol

from app.config import settings

logger = logging.getLogger(__name__)

SUBJECTS = {
    "signup": "[KickTab] 회원가입 인증번호",
    "password_reset": "[KickTab] 비밀번호 찾기 인증번호",
    "admin": "[KickTab] 관리자 확인 인증번호",
}
PURPOSE_TEXT = {"signup": "회원가입", "password_reset": "비밀번호 찾기", "admin": "관리자 확인"}
SITE_URL = "https://kicktab.app"
CONTACT_EMAIL = "kicktab.auth@gmail.com"
# A PNG (mail clients do not show SVG) served by the frontend (public/brand).
LOGO_URL = f"{SITE_URL}/brand/logo-mail.png"
VALIDITY = "인증번호는 10분 동안 유효하며, 다시 받으면 이전 번호는 사용할 수 없습니다."
IGNORE = "요청하지 않으셨다면 이 메일을 무시해 주세요."


class EmailSendError(Exception):
    """The message could not be handed to the mail server.

    `uncertain`: the connection broke after the message was on its way, so the server may
    have accepted it. Otherwise it certainly was not sent."""

    def __init__(self, *, uncertain: bool = False) -> None:
        super().__init__("uncertain" if uncertain else "not sent")
        self.uncertain = uncertain


class EmailSender(Protocol):
    def send_code(self, to: str, purpose: str, code: str) -> None: ...
    def send_raw(self, to: str, message: bytes) -> None: ...


def code_message(sender: str, to: str, purpose: str, code: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = SUBJECTS[purpose]
    message["From"] = formataddr(("KickTab", sender))
    message["To"] = to
    message.set_content(
        f"KickTab {PURPOSE_TEXT[purpose]} 인증번호입니다.\n\n"
        f"인증번호: {code}\n\n"
        f"{VALIDITY}\n{IGNORE}\n\nKickTab · {SITE_URL}\n"
    )
    message.add_alternative(code_html(purpose, code), subtype="html")
    return message


def code_html(purpose: str, code: str) -> str:
    """The same message in the site's look (2026-12-04 사용자 요청): logo, a white card on the
    canvas colour, the code in the action blue. Tables and inline styles only — what mail
    clients keep; the text part stays for clients without HTML."""
    purpose_text = html.escape(PURPOSE_TEXT[purpose])
    return mail_html(
        f"{PURPOSE_TEXT[purpose]} 인증번호",
        f"KickTab {purpose_text} 인증번호입니다. 아래 번호를 화면에 입력해 주세요.",
        f"""<tr><td style="padding:20px 28px 0;">
<div style="background:#EFF6FF;border:1px solid #DBEAFE;border-radius:8px;padding:18px 0;
 text-align:center;font-size:32px;line-height:40px;font-weight:700;letter-spacing:8px;
 color:#2563EB;">{html.escape(code)}</div>
</td></tr>
<tr><td style="padding:16px 28px 0;font-size:13px;line-height:20px;color:#64748B;">
{html.escape(VALIDITY)}<br>{html.escape(IGNORE)}
</td></tr>""",
    )


def mail_html(title: str, intro_html: str, rows_html: str) -> str:
    """The shared card. `title` is plain text; the other two are HTML the caller escaped."""
    title = html.escape(title)
    font = (
        "'Noto Sans KR','Apple SD Gothic Neo','Malgun Gothic',-apple-system,'Segoe UI',sans-serif"
    )
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title></head>
<body style="margin:0;padding:0;background:#F8FAFC;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
 style="background:#F8FAFC;">
<tr><td align="center" style="padding:32px 16px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
 style="max-width:480px;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:12px;
 border-top:4px solid #2563EB;font-family:{font};color:#0F172A;">
<tr><td style="padding:28px 28px 0;">
<a href="{SITE_URL}" style="text-decoration:none;"><img src="{LOGO_URL}" width="154"
 height="36" alt="KickTab"
 style="display:block;border:0;font-size:22px;font-weight:700;color:#0F172A;"></a>
</td></tr>
<tr><td style="padding:24px 28px 0;">
<h1 style="margin:0;font-size:20px;line-height:28px;font-weight:700;color:#0F172A;">{title}</h1>
<p style="margin:8px 0 0;font-size:15px;line-height:24px;color:#475569;">
{intro_html}</p>
</td></tr>
{rows_html}
<tr><td style="padding:24px 28px 28px;">
<div style="border-top:1px solid #E2E8F0;padding-top:16px;font-size:12px;line-height:18px;
 color:#94A3B8;">해외 축구의 모든 순간, 한 탭에서 ·
<a href="{SITE_URL}" style="color:#2563EB;text-decoration:none;">kicktab.app</a></div>
</td></tr>
</table>
</td></tr>
</table>
</body></html>
"""


class _Smtp(smtplib.SMTP):
    """One connection with one deadline from its first packet on: connecting, the greeting, TLS
    and the mail. (Only the name lookup is the system's to end.)"""

    def __init__(self, host: str, port: int, timeout: float, until: float) -> None:
        self._until = until
        self._plain: socket.socket | None = None
        self._cut = threading.Timer(max(0.0, until - time.monotonic()), self._cut_off)
        self._cut.daemon = True
        self._cut.start()
        try:
            super().__init__(host, port, timeout=timeout)
        except BaseException:
            self.close()
            raise

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        failed: OSError = TimeoutError()
        for *_, address in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
            left = self._until - time.monotonic()
            if left <= 0:
                raise TimeoutError
            try:
                connection = socket.create_connection(address[:2], min(timeout, left))
            except OSError as exc:
                failed = exc
                continue
            try:
                connection.settimeout(timeout)
                # A second handle of the same connection: it still ends it while TLS is set up.
                self._plain = connection.dup()
                if time.monotonic() >= self._until:
                    raise TimeoutError
            except BaseException:
                connection.close()
                raise
            return connection
        raise failed

    def _cut_off(self) -> None:
        """End the connection under a waiting read, which then fails like a lost connection."""
        if self._plain is not None:
            try:
                self._plain.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self) -> None:
        self._cut.cancel()
        try:
            super().close()
        finally:
            if self._plain is not None:
                self._plain.close()


@dataclass(frozen=True)
class SmtpSender:
    host: str
    port: int
    username: str
    password: str
    sender: str
    # For one answer of the server, and for the whole sending: a notice is sent while the
    # member's row is locked, so a server that answers slowly must not hold it for long.
    timeout: float = 20.0
    total_timeout: float = 60.0

    def send_code(self, to: str, purpose: str, code: str) -> None:
        message = code_message(self.sender, to, purpose, code)
        self._send("Verification", lambda smtp: smtp.send_message(message))

    def send_raw(self, to: str, message: bytes) -> None:
        self._send("Notice", lambda smtp: smtp.sendmail(self.sender, [to], message))

    def _send(self, label: str, hand_over: Callable[[smtplib.SMTP], object]) -> None:
        accepted = started = False
        until = time.monotonic() + self.total_timeout
        try:
            with _Smtp(self.host, self.port, self.timeout, until) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                smtp.login(self.username, self.password)
                if time.monotonic() >= until:
                    raise TimeoutError
                started = True
                hand_over(smtp)
                accepted = True
        except (smtplib.SMTPException, OSError) as exc:
            if accepted:
                # DATA was accepted already. A failed QUIT/close must not invalidate the
                # code or refund the provider quota for a message that was sent.
                logger.warning("SMTP close failed after mail acceptance: %s", type(exc).__name__)
                return
            # The exception text may echo server replies; log its type only.
            logger.warning("%s mail failed: %s", label, type(exc).__name__)
            # A refusal is an answer; a broken connection after the hand-over began is not.
            refusals = (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused)
            answered = isinstance(exc, refusals)
            raise EmailSendError(uncertain=started and not answered) from None


class UnconfiguredSender:
    """SMTP is not set up: refuse instead of pretending the mail went out."""

    def send_code(self, to: str, purpose: str, code: str) -> None:
        logger.error("Verification mail not sent: SMTP is not configured")
        raise EmailSendError

    def send_raw(self, to: str, message: bytes) -> None:
        logger.error("Notice mail not sent: SMTP is not configured")
        raise EmailSendError


def smtp_configured() -> bool:
    return bool(settings.smtp_host and settings.smtp_username)


def get_email_sender() -> EmailSender:
    """FastAPI dependency. Tests override it with a recording sender."""
    if not smtp_configured():
        return UnconfiguredSender()
    return SmtpSender(
        host=settings.smtp_host,
        port=settings.smtp_port,
        username=settings.smtp_username,
        password=settings.smtp_password.get_secret_value().strip(),
        sender=settings.email_from or settings.smtp_username,
    )
