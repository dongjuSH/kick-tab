# 경기 영상(YouTube) — 약관·처리방침 확정 문안과 CSP (2026-12-14, 04 채팅)

> **확정(사용자 결정 2026-12-14):** 약관·처리방침을 고치고 영상 스위치 두 개(링크·플레이어)를 모두 켠다. 운영자 표기 변경(버전 2026-12-21, 12/13 공지)과 따로 **버전 2026-12-22**로, 2026-12-14 공지 → **2026-12-22(화) 시행**(초일 불산입으로 7일을 넉넉히 채우려고 12/21과 하루 차이를 둠 — 사용자 결정). 기존 권리·의무를 줄이지 않는 새 기능 추가라 30일이 아닌 7일, 재동의 없음. 제10조(면책)는 고치지 않는다.

## 0. 2026-12-22 할 일(순서대로, 12/21 운영자 표기 2단계가 먼저 반영된 뒤)

1. `frontend/content/legal/terms-of-service.md`
   - 편집 메모의 "2026-12-22 시행 버전 공지 중(…)" 문장과 맨 위 **약관 변경 안내(영상)** 문단을 지운다. 편집 메모 버전을 2026-12-22로.
   - 제5조 1항 목록 '뉴스' 줄 아래에 추가: `   - 경기 상세 '영상' 탭: 공식 채널이 YouTube에 올린 경기 영상 연결·재생`
   - 제5조 끝에 6항 추가(아래 2의 문단을 `6. `으로 시작).
   - 부칙에 `3. 바뀐 약관은 2026년 12월 22일부터 적용합니다(버전 2026-12-22, 제5조 경기 영상 항목 추가).` 추가.
2. `frontend/content/legal/privacy-policy.md`
   - 편집 메모의 2026-12-22 공지 문장과 **개인정보 처리방침 변경 안내(영상)** 문단을 지운다. 편집 메모 버전을 2026-12-22로.
   - 제2조 마지막 문단(IP 주소 …) 아래에 아래 3의 'YouTube API 서비스 사용 고지' 문단 추가.
   - 제6조 표 마지막 행 아래에 아래 3의 Google LLC (YouTube) 행 추가. '국외 이전을 거부하는 방법과 그 영향' 문단의 "방문 통계(Google Analytics)입니다." → "방문 통계(Google Analytics), 영상 재생(YouTube)입니다."로 바꾸고, 문단 끝 "…계속 이용할 수 있습니다." 앞에 아래 3의 국외 이전 거부 문장을 넣는다.
   - 제9조 끝에 5항 추가(아래 3).
   - 제13조: 시행 문장을 "2026년 12월 22일부터 시행합니다."로, 이력 표에 `| 2026-12-22 | 2026-12-22 | 경기 영상(YouTube) — 제2조 YouTube API 서비스 사용 고지, 제6조 Google LLC(YouTube) 국외 이전, 제9조 YouTube 플레이어 저장 정보와 거부 방법 추가 |`.
3. 버전: `frontend/src/features/legal/documents.ts` 머리 주석, 백엔드 `config.py` `terms_version` 기본값, 서버 `backend/.env` `TERMS_VERSION`(사용자가 원본 수정)을 2026-12-22로.
4. 서버 `backend/.env` 원본에 `VIDEO_LINKS_ENABLED=true`·`VIDEO_PLAYER_ENABLED=true`(사용자가 원본 수정, 사본 금지).
5. Caddyfile CSP `frame-src https://challenges.cloudflare.com` → `frame-src https://challenges.cloudflare.com https://www.youtube-nocookie.com` → `caddy validate`·reload. `Referrer-Policy`는 이미 `strict-origin-when-cross-origin`(2026-12-14 확인)이라 그대로.
6. 커밋·push → 서버 pull → `frontend-build.sh build`·`swap`·프런트 재시작 → 실행 중 수집 0·진행 중 경기 없음·정각 아님 확인 후 백엔드 재시작.
7. 확인: `/terms`·`/privacy`에 공지 문단 0·새 조항 표시, 끝난 경기에서 '영상' 탭 표시·재생 전 YouTube 요청 0·재생 후 nocookie 프레임 재생(CSP 위반 0), 영상 없는 경기는 탭 없음, 새 가입 동의 버전 2026-12-22. `docs/personal-data-inventory.md` 국외 이전 표에도 YouTube 행 추가.

## 1. 근거 — YouTube API 서비스 개발자 정책(2026-12-14 확인)

| 조항 | 요구 | KickTab 대응 |
| --- | --- | --- |
| III.A.1 | YouTube 서비스 약관 링크를 보여 주고, 자체 약관에 "이용자는 YouTube 서비스 약관에 동의함"을 적는다 | 이용약관 제5조에 항 추가(아래 2) |
| III.A.2 | 처리방침에 ① YouTube API 서비스 사용 고지 ② Google 개인정보처리방침 링크 ③ 기기 저장(쿠키 등)과 제3자가 그렇게 하도록 허용하는지 고지 ④ 제3자 콘텐츠 제공 고지 | 처리방침 제2조·제6조·제9조(아래 3) |
| III.A.2 h·i | 인증 데이터(사용자 계정 연동) 쓸 때만 | 해당 없음 — 공개 API 키만 씀 |
| III.E.4 4항 | 인증되지 않은 데이터(영상 ID·제목·공개·삽입·지역 상태)는 30일 넘게 보관 불가 → 삭제 또는 다시 확인 | 연결 영상은 하루 한 번 다시 확인, 30일간 확인되지 않은 행과 보류·대기 행은 30일 뒤 삭제(`videos` 작업) |
| III.E.4 5·6항 | 저장 데이터를 최신과 맞추려 노력, 가장 최신 데이터 표시 | 재확인 때 제목·상태 갱신, 삭제·비공개는 행 삭제 |
| III.E.4 10항 | 삽입 영상마다 아동용(Made for Kids) 여부 확인, 아동용은 추적 끄기·COPPA | 아동용 영상은 삽입하지 않고 공식 원문 링크만(`madeForKids` → 삽입 불가 처리) |
| III.E.1 | 영상 자체를 내려받거나 저장 금지 | ID·메타데이터만 저장, 재업로드 없음 |
| III.F.2 | YouTube가 출처임을 분명히, 플레이어 안 표시를 가리지 않음 | 플레이어 위에 아무것도 겹치지 않음, 출처 줄 표시 |
| III.F.3 | 재생 버튼 누르기 외 조건으로 재생을 막지 않음, 시청 보상 금지 | 재생 버튼 한 번만 |
| 필수 최소 기능 | 플레이어 최소 200×200px, 자동 재생은 플레이어 절반 이상 보일 때만, 플레이어 앞 겹침 금지, Referer 헤더로 식별 | 320px에서 254×200, 탭을 여는 것만으로는 재생 안 함(누른 뒤에만 프레임 로드), `strict-origin-when-cross-origin` |
| III.G.1 c·d | 플레이어 안·위 광고 판매 금지. YouTube 데이터가 있는 화면의 광고는 YouTube 아닌 자체 콘텐츠가 함께 있을 때만 | 현재 광고 없음. 광고를 붙일 때 경기 상세는 자체 기록·평가가 함께 있어 조건 충족(01-02 방향 결정 때 다시 확인) |
| III.H | YouTube가 사용 감사 가능, 접근을 숨기지 말 것 | 해당 프로젝트·키는 KickTab 전용 하나 |
| III.D.4 | 90일 사용 없으면 접근 제한될 수 있음 | 시간당 수집이 돌면 해당 없음 |

확인하지 못한 것: 정책 IV(정의)에서 '인증되지 않은 데이터' 범위 원문, III.I~III.L. 플레이어가 공개 화면을 열 때 동의를 먼저 받아야 하는지(III.A.2 "기능 이용 전 처리방침에 동의") — KickTab은 공개 화면은 동의 없이 고지만 하고 있어, 회원 가입 동의와 같은 방식(처리방침 고지 + '쿠키 설정')으로 충분한지 Codex 검토를 권한다.

## 2. 이용약관 문안(확정)

**제5조(서비스의 내용) 6항**

> 경기 상세의 '영상' 탭은 YouTube API 서비스를 이용해 공식 채널이 YouTube에 올린 경기 영상을 연결하거나 재생합니다. 이용자는 이 기능을 이용하면서 YouTube 서비스 약관(https://www.youtube.com/t/terms)에 동의하고 그 약관을 따르게 됩니다. 영상과 영상 안의 내용·광고는 YouTube와 해당 채널이 제공하며, 운영자는 영상을 저장하거나 고치지 않습니다. 운영자는 연결이 잘못된 영상을 내릴 수 있고, 영상이 삭제·비공개·국내 재생 제한되면 연결을 바꾸거나 표시하지 않습니다.

제10조(면책)는 고치지 않는다(면책을 넓히는 변경은 불리한 변경으로 볼 여지가 있어 30일 공지가 필요해짐).

## 3. 개인정보 처리방침 문안(확정)

**제2조 마지막 문단 아래 — YouTube API 서비스 사용 고지**

> 서비스는 경기 영상을 찾고 보여 주기 위해 YouTube API 서비스를 이용합니다. 운영자가 YouTube API로 받는 것은 공식 채널 영상의 공개 정보(영상 ID·제목·설명·공개 상태 등)뿐이며, 이용자 개인정보를 YouTube API로 보내거나 받지 않습니다. YouTube의 개인정보 처리는 Google 개인정보처리방침(https://policies.google.com/privacy)을 따릅니다.

**제6조 표에 행 추가**

| 받는 자 | 이전 국가 | 이전 항목 | 이전 시기와 방법 | 이용 목적 | 보유·이용 기간 |
| --- | --- | --- | --- | --- | --- |
| Google LLC (YouTube), 연락처 https://support.google.com/policies?p=privpol_privts | 미국 등 Google 데이터센터 소재 국가 | IP 주소, 브라우저·기기 정보, 영상 재생 기록, 접속한 KickTab 주소(경로 제외 출처 — Referer), YouTube 플레이어가 기기에 저장하는 값 | 경기 상세 '영상' 탭에서 이용자가 '재생'을 누를 때, 암호화된 네트워크(HTTPS)로 전송 | 영상 재생(YouTube 플레이어) | Google 개인정보처리방침에 따름 |

> 국외 이전 거부 문단에 넣을 문장: "영상 재생을 위한 국외 이전은 '재생'을 누르지 않거나 '공식 원문에서 보기'로 YouTube에서 직접 보면 KickTab을 통해 일어나지 않습니다. 재생을 누르지 않아도 다른 서비스 이용에는 영향이 없습니다."

**제9조 5항**

> 5. 경기 상세 '영상' 탭에서 '재생'을 누르면 YouTube 플레이어(개인정보 보호 강화 모드, youtube-nocookie.com)를 불러오며, YouTube가 재생과 서비스 운영을 위해 이용자 기기에 정보를 저장하거나 읽을 수 있습니다(브라우저 저장소 등). '재생'을 누르기 전에는 YouTube로 아무 요청도 보내지 않고 아무것도 저장하지 않습니다. 저장되는 항목과 기간은 Google 개인정보처리방침을 따르며, 브라우저 설정에서 사이트 데이터를 지우거나 거부할 수 있습니다. KickTab은 이 정보를 받지 않습니다.

'쿠키 설정' 화면은 바꾸지 않는다(재생 전 YouTube 요청이 없고 거부 방법은 '재생을 누르지 않기'라 설정 항목이 필요 없음).

## 4. 네트워크·쿠키·저장소 기록(2026-12-14, 로컬 개발 서버, 시험 영상 `M7lc1UVf-VE`)

| 시점 | youtube.com 삽입 | youtube-nocookie.com 삽입 |
| --- | --- | --- |
| '영상' 탭을 열고 재생 전 | YouTube 요청 0, iframe 0, KickTab 쪽 쿠키·저장소 변화 없음 | 같음 |
| 재생 후 KickTab 페이지 | 요청 주소 `www.youtube.com`(프레임 문서), KickTab 쿠키 변화 없음, localStorage는 기존 `kt-theme`만 | 같음(주소만 `www.youtube-nocookie.com`) |
| Referer | `strict-origin-when-cross-origin`으로 전송, 재생 정상 | 같음, 재생 정상 |
| Referer 없이 직접 열기 | "오류 153"(플레이어 구성 오류) | 같음 — Referer가 반드시 필요함을 확인 |
| YouTube 쪽 저장소(해당 출처로 직접 연 상태) | localStorage `ytidb::LAST_RESULT_ENTRY_KEY`, IndexedDB `LogsDatabaseV2:…`·`YtIdbMeta`, 스크립트가 읽을 수 있는 쿠키 없음 | localStorage `ytidb::LAST_RESULT_ENTRY_KEY`, IndexedDB `YtIdbMeta`(로그 DB 없음), 읽을 수 있는 쿠키 없음 |

확인하지 못한 것: 프레임 안 제3자 쿠키(httpOnly 포함)와 재생 중 프레임 내부 요청은 이 브라우저 도구로 볼 수 없었다. 처리방침 확정 전에 크롬 개발자 도구(애플리케이션 탭, 서드파티 쿠키 표시)로 한 번 더 확인하길 권한다.

## 5. Caddy CSP 변경 제안(배포 때만 서버에서)

현재 `frame-src https://challenges.cloudflare.com` → 플레이어를 켤 때:

```
frame-src https://challenges.cloudflare.com https://www.youtube-nocookie.com
```

- 재생 전에는 프레임이 없으므로 `script-src`·`img-src`·`connect-src`는 바꿀 필요 없다(플레이어 내부 요청은 프레임 문서의 CSP를 따른다).
- 썸네일 이미지를 쓰지 않으므로 `img-src`에 `i.ytimg.com`도 필요 없다.
- `Referrer-Policy`는 지금 값이 `no-referrer`이면 플레이어가 오류 153을 낸다. 서버 값을 배포 전에 확인하고, `strict-origin-when-cross-origin`이 아니면 iframe 속성(`referrerPolicy`)이 우선하는지 운영 도메인에서 재생으로 확인한다.
- 영상 링크만 켜고 플레이어를 끄면 CSP 변경은 필요 없다.
