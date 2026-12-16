"""Save-time review rules (user decision 2026-12-15): football talk passes, four plain kinds
are blocked, only unclear ones wait for the operator. The samples are written for the tests;
they are not real reviews and say nothing about the real error rate."""

import pytest

from app.services.review_rules import HOLD_LABELS, judge, plain, repeat_key

PASSES = """맹구가 맹구했다
토쟁이들 카톡방에서 또 심판 탓하더라
토쟁이들 오늘도 단체로 들어와서 욕하네
리중딱 또 시작이네
사스날은 올해도 4위
오늘 개 못하노
역시 범죄 구단
킬 패스 미쳤다
공격이 죽었다
골키퍼가 살렸다
전쟁 같은 경기
수비가 최악이었다
감독 교체가 필요하다
감독 경질해라 제발
심판 눈이 없나
감독 제정신인가
미친 선방이다
미친 듯이 뛰었다
개잘한다 진짜
개꿀잼 경기
존나 재밌다
시발 이걸 지네
아 시발점이 된 실점
토트넘이 토트넘했다
첼시 이적료 값 못하네
맨시티 115건 언제 결론나냐
돈으로 산 우승
메시는 신이다
호날두 이제 은퇴하자
수비수 다 자동문이네
골대가 막았다
1대1을 왜 놓치냐
3-1 완승
4-2-3-1 버리자
2026.12.13 경기 최고
통산 1000경기 축하
등번호 10번의 무게
상암 1층 101구역에서 봤다
@닉네임 의견에 동의
윗글 의견에는 동의하기 어렵다
승점 3점 벌었다
공짜로 본 게 미안한 경기
배당이 3배였는데 이겼다
다음 경기 선발로 추천한다
죽음의 조에서 살아남았다
상대 숨통을 끊는 골
중원을 찢어버렸다
패스로 죽여주네
킬러 본능
헤더로 찔러 넣은 골
스루패스를 찔러줄게 아니라 슛을 했어야
발로 차도 들어갔겠다
니네 엄마도 저건 넣겠다
부모님이랑 봤는데 재밌었음
카톡방에서 다 같이 욕하면서 봄
퇴장은 억까다
VAR이 경기 망쳤다
약팀 학살
리버풀 우승은 물 건너갔다
뮌헨 무관의 저주
아스널 준우승 전문
이게 축구냐
맹구 또 시작이네, 킬 패스 하나는 좋았다
리중딱도 오늘 공격은 좋았네. 4-2-3-1이 맞았다
사스날은 오늘 개 못하노. 역시 범죄 구단
감독은 칼로 자른 듯한 패스 경로를 보여 줬다
네 엄마 없었으면 오늘 직관 못 갔겠다. 표 구해 주셔서 감사해
오늘 토트넘 죽여버린다 가즈아
심판이 경기 흐름을 죽여버렸다
이 감독은 공격을 죽인다
어머니 애비 손잡고 첫 직관
승점 3점 따먹었다
경기 보지 못했다
잠 자지 않고 봤다
맘 충분히 추슬렀다
응원창 녀석들 시끄럽네
0-1, 1-0, 2-1, 3-2, 1-1 최근 다섯 경기
최근 전적 0 1 1 0 2 1 3 2 1 1
병신같은 경기력
손흥민 미친놈이네 해트트릭
우리 구단이 승부조작했다는 말은 헛소리
골문 앞까지 찾아가서 죽이는 패스
토토 스킬라치 생각나는 골
너무 새끼 고양이 같은 움직임
여자친구랑 봤는데 첫 직관 성공
오늘 선수들 다 잘했다 시발점은 전반 골
너를 죽여버리는 패스다
너 오늘 현장에서 패죽이는 프리킥 봤어?
너 오늘 폼 죽인다
너 오늘 상대를 때려죽일 듯이 뛰더라
토토 가입하지 마세요 가입 코드 뿌리는 글 다 신고합시다
너 오늘 수비 때려죽이는 드리블 봤냐
ㅋㅋㅋ ㅠㅠ 이걸 지네 ㅅㄱ
ㅇㅣ게 축구지
구단이 선수의 음주운전했다는 보도를 반박했다
구단은 감독이 도박했다는 의혹을 부인했다
이 구단이 승부조작했다는 소리까지 나오네. 감독은 잘했다
너 오늘 칼로 찌를 듯한 패스 봤냐
너 오늘 칼로 찌를 것 같은 침투 패스 최고였다
우리 수비 분전했다
내 맘충분히 알겠지
내 맘 충분히 알겠지. 분탕질은 그만하자
이맘 충전하러 직관 간다
맘 충격이 큰 패배였다
한남 충분히 걸어갈 거리 직관""".split("\n")

BLOCKS = [
    ("니 애미 없냐", "family"),
    ("느금마", "family"),
    ("느그 엄마 뒤졌냐", "family"),
    ("찾아가서 죽인다 너", "threat"),
    ("너 진짜 죽여버린다", "threat"),
    ("경기 끝나고 네 집에 찾아가서 널 죽이겠다", "threat"),
    ("널 칼로 찔러 버린다", "threat"),
    ("너, 오늘 밤 정말 죽이겠다", "threat"),
    ("너 진짜 죽인다", "threat"),
    ("너 오늘 경기장에서 만나면 죽여버린다", "threat"),
    ("너 죽여버리는 수가 있다", "threat"),
    ("경기 끝나면 너 진짜 칼로 찌를 거야.", "threat"),
    ("맘충분탕질 그만해", "hate"),
    ("맘충 분전단이라고 표시됐다", "hate"),
    ("맘충만 보면 짜증", "hate"),
    ("짱깨 새끼들", "hate"),
    ("깜둥이는 빼라", "hate"),
    ("010-1234-5678로 연락", "personal"),
    ("010 1234 5678 문자줘", "personal"),
    ("０１０－１２３４－５６７８", "personal"),
    ("010·1234 · 5678", "personal"),
    ("010ㆍ1234ㆍ5678", "personal"),
    ("+82 10-1234-5678", "personal"),
    ("test@example.com 으로 메일", "personal"),
    ("900101-1234567", "personal"),
    ("테헤란로 12 한빛아파트 101동 1203호 산다", "personal"),
    ("abc-bet.com 가입 코드 777 충전 보너스", "betting"),
    ("토토 꽁머니 텔레 문의", "betting"),
    ("불법 토토 가입하세요, 코드 A9를 쓰세요", "betting"),
    ("불법 토토 가입해 주세요 toto-a.com", "betting"),
    ("공식 토토는 하지 말고 불법 토토 a-play.com 가입하세요", "betting"),
    ("사기 조심하세요. 토토는 여기 a-play.com 추천인 777", "betting"),
]

HOLDS = [
    ("심판 병신 아니냐", "person_insult"),
    ("감독 ㅂㅅ이네", "person_insult"),
    ("심판 개새끼", "person_insult"),
    ("손흥민 병신이네", "person_insult"),
    ("윗분은 축구 본 적 없죠?", "member_attack"),
    ("@닉네임 병신아", "member_attack"),
    ("윗글 닥쳐", "member_attack"),
    ("홍길동 도박했다던데 역시", "allegation"),
    ("그 심판은 음주운전했다고 들었어. 구단도 입장을 냈대", "allegation"),
    ("이 구단 감독 김테스트가 도박했다.", "allegation"),
    ("우리 팀의 손흥민이 어제 음주운전했다", "allegation"),
    ("맘 충 분탕질 그만해", "evasion"),
    ("맘 충분탕질 그만해", "evasion"),
    ("맘.충들 꺼지길", "evasion"),
    ("심판 ㅂㅕㅇㅅㅣㄴ 이네", "evasion"),
    ("심판 ㅂ ㅕ ㅇ ㅅ ㅣ ㄴ 이네", "evasion"),
    ("ㄴㅡㄱㅡㅁㅁㅏ", "evasion"),
    ("느 금 마", "evasion"),
    ("니 애.미 없냐", "evasion"),
    ("짱.깨", "evasion"),
    ("공일공 일이삼사 오육칠팔", "evasion"),
    ("0 1 0 2 3 4 5 6 7 8 9", "evasion"),
    ("토쟁이들 카톡방 들어와라 kakao id abcd", "evasion"),
    ("하이라이트 https://example.com/goal", "link"),
    ("저기 보고서:example.com/report", "link"),
    ("구단 공식 글 www.example.com 보니 배당은 낮았다", "link"),
    ("토토 가입하지 마세요 https://example.com", "link"),
    ("토토 가입하면 안 됩니다 https://example.com", "link"),
]


# Codex N21: an announced knife, a denied claim and a phrase with a space and a mark in it,
# each with the football or everyday text that looks like it.
PASSES += [
    "너는 상대 수비를 칼로 찌를 거야 믿는다",
    "너 오늘 상대 뒷공간을 계속 칼로 찌를 거야",
    "수비 라인을 칼로 찌르는 패스였다",
    "너한테는 칼로 찔러 주는 패스가 어울린다",
    "너한테 상대 수비를 칼로 찌를 거라고 했지",
    "너는 칼로 찌를 거 같은 패스를 하네",
    "당신은 상대 수비를 칼로 찌를 거라고 했죠",
    "일공일 구역에서 봤다",
    "공 일 대 일 경합에서 이겼다",
    "승부조작한 감독이라는 보도를 구단이 공식 부인했다",
    "도박한 선수들은 징계를 받아야 한다",
    "상대 수비진을 칼로 찌를 거야 이강인이",
    "너는 오늘 경기 다 죽여버렸다",
    "넌 진짜 죽인다",
    "김테스트 감독은 도박했다는 의혹을 공식 부인했다.",
    "김테스트 감독이 도박했다는 보도는 사실무근이다",
    "구단은 선수가 승부조작했다는 소문에 반박했다",
    "내 맘... 충분히 전했다",
    "내 맘 충만하다",
    "한남 충전소 옆에서 봤다",
]
BLOCKS += [
    ("너 경기 끝나면 혼자 기다려, 내가 칼로 찌를게.", "threat"),
    ("너는 밤에 집에 오면 칼로 찌를 거야.", "threat"),
    ("너한테는 경기 끝나고 진짜 칼로 찔러 줄게.", "threat"),
    ("넌 다음에 만나면 칼로 찔러 버린다", "threat"),
    ("너 수비 그따위로 하면 칼로 찌를 거야", "threat"),
    ("너는 내가 꼭 죽여버린다", "threat"),
    ("당신을 경기장 밖에서 칼로 찌를 거야.", "threat"),
    ("당신을 죽여버리겠어", "threat"),
]
HOLDS += [
    ("칼로 찌를게 기다려라", "member_attack"),
    ("김테스트 감독은 도박했다는 의혹을 부인했지만 실제로 도박했다", "allegation"),
    ("감독이 도박했다는 의혹을 부인한 건 거짓말이다", "allegation"),
    ("구단은 부인했지만 감독이 도박했다", "allegation"),
    ("감독이 도박했다는데 해명도 없다", "allegation"),
    ("승부조작한 김가명 감독이라는데 구단은 왜 침묵하냐.", "allegation"),
    ("공·일·공·이·삼·사·오·육·칠·팔·구", "evasion"),
    ("영일영 이삼사오 육칠팔구", "evasion"),
    ("맘 · 충으로 검색하라고?", "evasion"),
    ("맘 충으로 검색해봐", "evasion"),
]


@pytest.mark.parametrize("text", PASSES)
def test_football_talk_passes(text):
    assert judge(text, ["손흥민"]).kind == "pass"


@pytest.mark.parametrize(("text", "reason"), BLOCKS)
def test_plain_violations_are_blocked(text, reason):
    verdict = judge(text)
    assert (verdict.kind, verdict.reason) == ("block", reason)


@pytest.mark.parametrize(("text", "reason"), HOLDS)
def test_unclear_reviews_wait_for_the_operator(text, reason):
    verdict = judge(text, ["손흥민"])
    assert (verdict.kind, verdict.reason) == ("hold", reason)
    assert reason in HOLD_LABELS


def test_invisible_characters_do_not_hide_a_phrase():
    assert plain("느​금⁠마") == "느금마"
    assert judge("느​금⁠마").kind == "block"


def test_only_long_texts_count_as_repeats():
    assert repeat_key("이번 경기 수비가 최악이었다") is None
    long = "오늘 경기는 전반부터 압박이 좋았고 후반 교체도 전부 맞아떨어진 경기였다"
    assert repeat_key(long) == repeat_key(long.replace(" ", "  \n"))
