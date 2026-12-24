"""Puts the Kakao/Google sign-in terms of 2026-12-29 into the published documents (run once, that
day, after the 2026-12-21 and 2026-12-22 versions are in and before `review_terms_release.py`):
`backend/.venv/Scripts/python docs/social_terms_release.py` from `apps`. Every place has to be
found exactly once, or nothing is written. Prints what is left to do.

`--root <folder>` works on a copy (rehearsal).
"""

import re
import sys
from pathlib import Path

from review_terms_release import Document

DAY, VERSION, BEFORE = "2026년 12월 29일", "2026-12-29", "2026-12-22"
BEFORE_DAY = "2026년 12월 22일"


def end_notice(d: Document, notice: str) -> None:
    d.swap(d.line(notice) + "\n\n", "")
    memo = d.line("> 편집 메모")
    ended = re.sub(rf" {VERSION} 시행 버전 공지 중\(.*?release\.py\)\.", "", memo)
    assert ended != memo, f"{d.path.name}: the memo"
    d.swap(memo, f"{ended} {VERSION} 시행(카카오·Google 로그인, 2026-12-21 공지).")


def terms(path: Path) -> Document:
    d = Document(path)
    end_notice(d, "**약관 변경 안내(카카오·Google 로그인):**")
    d.swap(
        "'회원'은 이메일 인증을 거쳐 계정을 만든 이용자를 말합니다.",
        "'회원'은 이메일 인증이나 카카오·Google 로그인을 거쳐 계정을 만든 이용자를 말합니다.",
    )
    d.swap(
        d.line("1. 회원 가입은 이메일 인증번호 확인"),
        "1. 회원 가입은 이메일, 카카오, Google 중 한 가지 방법으로 합니다. 어느 방법이든 서비스 "
        "이용약관 동의·개인정보 수집·이용 동의·만 14세 이상 확인을 모두 마쳐야 완료되며, "
        "방법별로 "
        "다음이 더 필요합니다.\n"
        "   - 이메일: 이메일 인증번호 확인, 닉네임·비밀번호 입력\n"
        "   - 카카오: 카카오 로그인, 카카오가 확인한 이메일 제공, 닉네임 입력\n"
        "   - Google: Google 로그인, Google이 확인한 이메일 제공, 닉네임 입력. 이메일 주소에 따라 "
        "KickTab 인증번호 확인이 필요할 수 있습니다.",
    )
    d.swap(
        "4. 회원은 비밀번호를 스스로 관리해야 하며",
        "4. 회원은 비밀번호나 가입에 쓴 카카오·Google 계정을 스스로 관리해야 하며",
    )
    d.swap(
        d.line("5. 카카오·구글 등 다른 계정을 이용한 가입은"),
        "5. 이메일 주소 하나로 계정 하나만 만들 수 있고, 가입할 때 쓴 방법으로만 로그인할 수 "
        "있습니다. 이미 가입한 이메일과 주소가 같은 카카오·Google 계정을 자동으로 연결하지 "
        "않습니다.",
    )
    d.swap(
        "1. 회원은 마이페이지에서 언제든 탈퇴할 수 있으며, 운영자는 즉시 처리합니다.",
        "1. 회원은 마이페이지에서 언제든 탈퇴할 수 있으며, 운영자는 즉시 처리합니다. 카카오로 "
        "가입한 "
        "회원은 카카오와의 연결을 끊은 뒤 계정을 삭제합니다. 연결을 바로 끊지 못하면 로그인을 막고 "
        "매일 다시 시도하며, 7일 안에 끝나지 않으면 운영자가 직접 처리합니다. 회원이 카카오에서 "
        "KickTab과의 연결을 끊거나 카카오계정을 탈퇴하면 회원 탈퇴로 처리합니다.",
    )
    last = d.line(f"3. 바뀐 약관은 {BEFORE_DAY}부터")
    d.swap(
        last,
        f"{last}\n4. 바뀐 약관은 {DAY}부터 적용합니다(버전 {VERSION}, 제2조·제4조 카카오·Google "
        "가입과 로그인, 제9조 카카오 회원의 탈퇴 처리 추가).",
    )
    return d


def privacy(path: Path) -> Document:
    d = Document(path)
    end_notice(d, "**개인정보 처리방침 변경 안내(카카오·Google 로그인):**")
    # 제1조
    d.swap(
        "1. 회원 가입과 관리: 이메일 인증을 통한 본인 이메일 확인, 회원 식별, 로그인·로그인 유지, "
        "비밀번호 찾기·변경, 회원 탈퇴 처리,",
        "1. 회원 가입과 관리: 본인 이메일 확인(이메일 인증, 카카오·Google이 확인한 이메일), 회원 "
        "식별, "
        "로그인(카카오·Google 로그인 포함)·로그인 유지, 비밀번호 찾기·변경(이메일로 가입한 "
        "회원), "
        "회원 "
        "탈퇴 처리와 카카오 연결 해제,",
    )
    basis = d.line("**처리 근거:**")
    d.swap(
        basis,
        f"{basis} 카카오·Google 로그인 버튼을 눌러 시작한 가입의 대기 정보는 가입 화면에서 동의를 "
        "받기 전에 생기며, 이용자가 요청한 가입 절차를 진행하기 위해(같은 법 제15조 제1항 제4호) "
        "처리합니다.",
    )
    # 제2조
    d.swap("| 회원 가입(필수) | 이메일 주소, 닉네임,", "| 이메일 가입(필수) | 이메일 주소, 닉네임,")
    code = d.line("| 이메일 인증(필수) |")
    d.swap(
        code,
        "| 카카오·Google 가입(필수) | 카카오·Google에서 받는 항목: 회원 식별 "
        "번호(카카오·Google이 "
        "발급), 이메일 주소와 그 확인 여부. 가입 화면에서 입력하는 항목: 닉네임, 서비스 이용약관 "
        "동의·개인정보 수집·이용 동의·만 14세 이상 확인 여부와 그 시각·문서 버전. 가입 대기 "
        "정보로만 "
        "보관하는 항목(보관 기간은 제3조): 돌아갈 화면 경로, 시작·만료 시각 | 카카오·Google "
        "로그인 버튼을 누르고 그 "
        "서비스에서 로그인·동의할 때, 가입 화면 |\n"
        "| 카카오 연결 해제 알림(카카오로 가입했거나 가입하려던 이용자) | 회원 식별 번호(카카오가 "
        "발급), "
        "연결 해제 사유, 받은 시각, 처리 결과 | 이용자가 카카오에서 연결을 끊거나 카카오계정을 "
        "탈퇴할 "
        "때 카카오가 알림 |\n"
        "| 이메일 인증(이메일 가입·비밀번호 찾기, Google 이메일 주소에 따라 필요한 경우) |"
        + code.removeprefix("| 이메일 인증(필수) |"),
    )
    d.swap(
        "가입일, 로그인 방식, 이용약관 제9조에",
        "가입일, 로그인 방식, 탈퇴 처리 시작 시각과 진행 상태(카카오 회원의 탈퇴를 처리하는 "
        "동안만), "
        "이용약관 제9조에",
    )
    ids = d.line("생년월일, 성별, 전화번호")
    d.swap(
        ids,
        f"{ids}\n\n카카오·Google에서 이름, 프로필 사진, 친구 목록 등은 요청하지 않으며, "
        "카카오·Google "
        "비밀번호는 KickTab에 전달되지 않습니다. 로그인할 때 카카오·Google에서 받는 접근 토큰은 "
        "본인 "
        "확인에만 쓰고 저장하지 않습니다.",
    )
    # 제3조
    d.swap(
        d.line("1. 회원 정보(이메일"),
        "1. 회원 정보(이메일, 닉네임, 비밀번호, 카카오·Google 회원 식별 번호, 필수 확인 기록, "
        "로그인 "
        "세션, 관심 팀, 경기 평가, 반응): 회원 탈퇴 시까지. 탈퇴하면 지체 없이 파기합니다. "
        "카카오로 "
        "가입한 회원은 카카오와의 연결을 끊은 뒤 파기합니다. 연결을 바로 끊지 못하면 로그인을 막고 "
        "연결이 끊길 때까지 보관하면서 매일 다시 시도합니다. 7일 안에 끝나지 않으면 운영자가 직접 "
        "확인해 처리한 뒤 파기합니다.",
    )
    d.swap(
        "8. 기간이 지난 기록은 매일 1회",
        "8. 카카오·Google 가입 대기 정보: 15분 동안만 유효합니다. 가입을 마치지 않으면 유효 "
        "시간이 "
        "지난 "
        "뒤 첫 정리(매일 03:30) 때, 가입을 마치면 하루가 지난 뒤 첫 정리 때 파기합니다. 끝나지 "
        "않은 "
        "카카오 가입의 연결 해제에 실패하면 카카오 회원 식별 번호와 시각 등 재시도에 필요한 기록만 "
        "연결 해제가 완료되거나, 최초 기록 후 7일이 지난 뒤 처음 실행되는 정리 때까지 보관합니다.\n"
        "9. 카카오 연결 해제 알림: 처리를 마친 알림은 받은 날부터 30일.\n"
        "10. 기간이 지난 기록은 매일 1회",
    )
    # 제4조
    d.swap(
        "3. 회원 탈퇴 시 계정, 필수 확인 기록,",
        "3. 회원 탈퇴 시 계정, 카카오·Google 회원 식별 번호, 필수 확인 기록,",
    )
    d.swap(
        "새 계정으로 처리되고 이전 정보는 복구되지 않습니다.",
        "새 계정으로 처리되고 이전 정보는 복구되지 않습니다. 카카오에서 KickTab과의 연결을 끊거나 "
        "카카오계정을 탈퇴한 경우에도 회원 탈퇴와 같이 삭제합니다. Google 계정에 남는 KickTab "
        "연결은 "
        "이용자가 Google 계정의 '타사 연결'에서 직접 해제할 수 있습니다.",
    )
    # 제6조
    changed = d.line("위탁 업무의 내용이나 수탁자가 바뀌면")
    d.swap(
        changed,
        "**카카오·Google 로그인에서 오가는 정보:** 로그인 버튼을 누르면 카카오나 Google의 "
        "화면으로 "
        "이동하며, 그 화면에서 입력하는 정보와 접속 정보는 각 회사가 자신의 개인정보 처리방침에 "
        "따라 "
        "직접 처리합니다. KickTab은 로그인을 확인할 때 카카오·Google에 일회용 확인 코드와 그 "
        "검증값, 서비스 식별 정보, 로그인 뒤 돌아올 KickTab 주소만 보내며, 닉네임·이메일 등 회원 "
        "정보는 보내지 않습니다. 탈퇴하거나 가입을 마치지 "
        "않은 "
        "이용자의 카카오 연결을 끊고 연결 상태를 확인할 때는 카카오가 발급한 회원 식별 번호를 "
        "주식회사 카카오(대한민국)에 보냅니다. Google 로그인을 이용하면 위 확인 정보는 로그인할 "
        "때 암호화된 통신으로 Google LLC(미국 등 Google 데이터센터 소재 국가)에 전송되며, 원하지 "
        f"않으면 Google 로그인 대신 다른 가입 방법을 이용할 수 있습니다.\n\n{changed}",
    )
    d.swap(
        "다만 인증번호는 위 업체를 통해서만 확인·발송하므로, 거부하면 회원 가입과 회원 기능(관심 "
        "팀 "
        "계정 저장, 경기 평가)을 이용할 수 없습니다.",
        "인증번호는 위 업체를 통해서만 확인·발송하므로, 거부하면 이메일 가입과 비밀번호 찾기를 "
        "이용할 "
        "수 없고, 인증번호 확인이 필요한 이메일 주소로는 Google 가입도 할 수 없습니다. 카카오 "
        "가입과 "
        "Gmail 등 인증번호가 필요 없는 주소의 Google 가입은 이 두 이전 없이 할 수 있습니다. 회원 "
        "기능(관심 팀 계정 저장, 경기 평가)은 가입해야 이용할 수 있습니다.",
    )
    # 제9조
    refresh = d.line("   - `kt_refresh`:")
    d.swap(
        refresh,
        f"{refresh}\n"
        "   - `kt_social_tx`: 카카오·Google 로그인 버튼을 누를 때 요청을 확인하고 돌아갈 화면을 "
        "기억(최대 10분, 로그인 화면에서 돌아오면 삭제)\n"
        "   - `kt_social_signup`: 카카오·Google 첫 가입을 마칠 때까지 가입 정보를 확인(최대 15분, "
        "가입을 마치면 삭제)",
    )
    # 제13조
    d.swap(
        f"이 개인정보 처리방침은 {BEFORE_DAY}부터 시행합니다.",
        f"이 개인정보 처리방침은 {DAY}부터 시행합니다.",
    )
    row = d.line(f"| {BEFORE} | {BEFORE} |")
    d.swap(
        row,
        f"{row}\n| {VERSION} | {VERSION} | 카카오·Google 로그인 — 제1조~제4조 수집 "
        f"항목·목적·보관 "
        "기간과 탈퇴 처리, 제6조 오가는 정보와 가입 방법별 국외 이전 거부 안내, 제9조 로그인 쿠키 "
        "추가 |",
    )
    return d


def consent(path: Path) -> Document:
    d = Document(path)
    memo = d.line("> 편집 메모")
    d.swap(memo, f"{memo} {VERSION} 시행(카카오·Google 가입 항목 추가).")
    email = d.line("| 이메일 주소, 닉네임, 비밀번호 |")
    d.swap(
        email,
        "| [이메일 가입]" + email.removeprefix("|") + "\n"
        "| [카카오·Google 가입] 카카오·Google에서 받는 회원 식별 번호와 이메일 주소(확인 여부 "
        "포함), "
        "닉네임 | 회원 식별, 이메일 확인, 로그인, 경기 평가 작성자 표시, 탈퇴할 때 카카오 연결 "
        "해제 | "
        "회원 탈퇴 시까지. 카카오 연결 해제가 늦어지면 끝날 때까지(7일 안에 끝나지 않으면 "
        "운영자가 직접 확인해 처리한 뒤 파기). 받은 항목은 이 동의 전에 가입 대기 정보로 보관하며, "
        "가입을 마치지 않으면 15분 뒤 무효가 되고 다음 정리(매일 03:30) 때 "
        "파기하고, 가입을 마치면 하루가 지난 뒤 첫 정리 때 파기(끝나지 않은 카카오 가입의 연결 "
        "해제에 실패하면 회원 식별 번호와 시각 등 재시도에 필요한 기록만 연결 해제가 완료되거나, "
        "최초 기록 후 7일이 지난 뒤 처음 실행되는 정리 때까지 보관) |",
    )
    d.swap("| 인증번호 발송·확인 기록 |", "| [인증번호를 받는 경우] 인증번호 발송·확인 기록 |")
    d.swap(
        "인증 메일 발송(Resend — 미국에 보관, 일본 도쿄에서 발송)을 위해 이메일 주소가,",
        "인증번호를 받는 경우(이메일 가입·비밀번호 찾기, 이메일 주소에 따라 확인이 필요한 Google "
        "가입)에는 인증 메일 발송(Resend — 미국에 보관, 일본 도쿄에서 발송)을 위해 이메일 주소가,",
    )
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
    for d in done:
        d.save()
    print(
        f"{len(done)} files changed. Left: documents.ts, the server's TERMS_VERSION, then the "
        "switch"
    )


if __name__ == "__main__":
    main()
