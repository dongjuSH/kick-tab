"""Puts the review terms of 2027-01-16 into the published documents (run once, that day, after
`social_terms_release.py` put the 2026-12-29 version in and the video change of 2026-12-30): `backend/.venv/Scripts/python
docs/review_terms_release.py` from `apps`. The texts come from `review-moderation-drafts.md`.
Every place has to be found exactly once, or nothing is written. Prints what is left to do.

`--root <folder>` works on a copy (rehearsal).
"""

import re
import sys
from pathlib import Path

DAY, VERSION, BEFORE = "2027년 1월 16일", "2027-01-16", "2026-12-30"
DRAFTS = (Path(__file__).parent / "review-moderation-drafts.md").read_text(encoding="utf-8")


def quoted(after: str) -> str:
    """The block quote that follows this text in the drafts."""
    assert DRAFTS.count(after) == 1, after
    lines = DRAFTS.split(after)[1].splitlines()[1:]
    while not lines[0].startswith(">"):
        lines.pop(0)
    block = []
    while lines and lines[0].startswith(">"):
        block.append(lines.pop(0)[2:])
    return "\n".join(block).replace("{시행일}", DAY)


def coded(after: str) -> str:
    """The `text` right after this text in the drafts."""
    assert DRAFTS.count(after) == 1, after
    return re.match(r"\s*`([^`]+)`", DRAFTS.split(after)[1])[1]


class Document:
    def __init__(self, path: Path) -> None:
        self.path = path
        raw = path.read_bytes().decode("utf-8")
        self.newline = "\r\n" if "\r\n" in raw else "\n"
        self.text = raw.replace("\r\n", "\n")

    def swap(self, old: str, new: str) -> None:
        assert self.text.count(old) == 1, f"{self.path.name}: {self.text.count(old)} x {old[:60]}"
        self.text = self.text.replace(old, new)

    def line(self, start: str) -> str:
        found = [line for line in self.text.split("\n") if line.startswith(start)]
        assert len(found) == 1, f"{self.path.name}: {len(found)} lines start with {start[:60]}"
        return found[0]

    def end_notice(self, notice: str) -> None:
        self.swap(self.line(notice) + "\n\n", "")
        memo = self.line("> 편집 메모")
        ended = re.sub(rf" {VERSION} 시행 버전 공지 중\(.*?drafts\.md\)\.", "", memo)
        assert ended != memo and "공지 중" not in ended, f"{self.path.name}: the memo"
        self.swap(memo, f"{ended} {VERSION} 시행(경기 평가 확인·조치, 2026-12-16 공지).")

    def save(self) -> None:
        self.path.write_bytes(self.text.replace("\n", self.newline).encode("utf-8"))


def terms(path: Path) -> Document:
    d = Document(path)
    d.end_notice("**약관 변경 안내(경기 평가):**")
    d.swap(
        d.line("5. 운영자가 게시물을 삭제하면"),
        quoted("**제8조 5항(바꿈)**") + "\n" + quoted("**제8조 6항·7항·8항(더함)**"),
    )
    fourth = d.line("4. 이용 제한 중에도")
    d.swap(fourth, f"{fourth}\n" + quoted("**제9조 5항(더함, 4항 뒤)**"))
    last = d.line("4. 바뀐 약관은 2026년 12월 29일부터")
    d.swap(last, f"{last}\n" + quoted("**부칙(바꿈)**"))
    return d


def privacy(path: Path) -> Document:
    d = Document(path)
    d.end_notice("**개인정보 처리방침 변경 안내(경기 평가):**")
    purpose = d.line("2. 서비스 제공: 관심 팀 저장과")
    d.swap(purpose, purpose + coded("**제1조 2호 끝에 더함:**"))
    d.swap(
        " 이용 통계는 화면 맨 아래의 '쿠키 설정' 등",
        f" {coded('**제1조 처리 근거에 더함:**')} 이용 통계는 화면 맨 아래의 '쿠키 설정' 등",
    )
    made = "이용약관 제9조에 따른 평가 작성 제한 기간(해당 회원만)"
    d.swap(made, f"{made}, " + coded("**제2조 '서비스 이용 중 자동 생성'에 더함:**"))
    d.swap(
        "10. 기간이 지난 기록은 매일 1회",
        f"10. {coded('**제3조에 더함:**')}\n11. 기간이 지난 기록은 매일 1회",
    )
    d.swap(
        "해당 이메일의 인증 기록을 함께 삭제하며",
        "해당 이메일의 인증 기록, "
        + coded("**제4조 3항의 탈퇴 시 삭제 목록에 더함:**")
        + "을 함께 삭제하며",
    )
    for name, old in (
        ("이전 항목", "이메일 주소, 인증번호가 담긴 메일 내용"),
        ("이전 시기와 방법", "인증번호를 요청할 때 암호화된 메일 전송(STARTTLS)"),
        ("이용 목적", "인증 메일 발송"),
    ):
        new = re.findall(rf"^\| {name} \| (.+?) \|$", DRAFTS, re.M)
        assert len(new) == 1, name
        d.swap(f"| {old} |", f"| {new[0]} |")
    d.swap(
        "운영 통지(게시물 삭제·이용 제한 안내)",
        coded("**제6조 Gmail 행의 '운영 통지' 설명(바꿈):**"),
    )
    changed = d.line("위탁 업무의 내용이나 수탁자가 바뀌면")
    d.swap(changed, f"{coded('**제6조 국외 이전 근거(더함):**')}\n\n{changed}")
    d.swap(
        "국외로 이전되는 것은 인증 메일 발송(Resend)",
        "국외로 이전되는 것은 인증·조치 안내 메일 발송(Resend)",
    )
    d.swap(
        "게시물 삭제·이용 제한 안내는 서비스 운영에 필요한 통지이므로 "
        "회원에게 가입 이메일로 보냅니다.",
        quoted("**제6조 국외 이전 거부 문단:**"),
    )
    agent = d.line("4. 법정대리인이나 위임을")
    d.swap(agent, f"{agent}\n" + quoted("**제7조 5항(더함):**"))
    d.swap(
        "직접 로그아웃하면 즉시 삭제",
        "직접 로그아웃하면 즉시 삭제" + coded("**제9조 2항의 초안 설명에 더함:**"),
    )
    d.swap(
        "이 개인정보 처리방침은 2026년 12월 30일부터 시행합니다.",
        f"이 개인정보 처리방침은 {DAY}부터 시행합니다.",
    )
    row = d.line(f"| {BEFORE} | {BEFORE} |")
    added = coded("변경 이력에")
    d.swap(row, f"{row}\n| {VERSION} | {VERSION} | {added} 추가 |")
    return d


def consent(path: Path) -> Document:
    d = Document(path)
    refuse = d.line("**동의를 거부할 권리와 불이익:**")
    d.swap(refuse, quoted("앞에 별도 안내를 더한다.") + "\n\n" + refuse)
    memo = d.line("> 편집 메모")
    d.swap(memo, f"{memo} {VERSION} 시행(동의 항목은 그대로, 동의가 아닌 안내 추가).")
    return d


def main() -> None:
    root = Path(sys.argv[2]) if sys.argv[1:2] == ["--root"] else Path(__file__).parents[1]
    legal = root / "frontend/content/legal"
    config = Document(root / "backend/app/config.py")
    config.swap(f'terms_version: str = "{BEFORE}"', f'terms_version: str = "{VERSION}"')
    done = [
        terms(legal / "terms-of-service.md"),
        privacy(legal / "privacy-policy.md"),
        consent(legal / "privacy-consent.md"),
        config,
    ]
    assert not any("{시행일}" in d.text or "{거부 기한}" in d.text for d in done)
    for d in done:
        d.save()
    print(f"{len(done)} files changed. Left: the server's TERMS_VERSION, switches, start date")


if __name__ == "__main__":
    main()
