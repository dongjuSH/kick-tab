# KickTab 파일별 기능 지도

어느 폴더가 무슨 일을 하고, 그 안의 파일이 각각 어떤 기능을 맡는지 한눈에 보기 위한 문서다.

**쓰는 법**
- 파일을 새로 만들거나, 지우거나, 역할이 바뀌었을 때만 고친다.
- 변경 날짜·담당 채팅·검수 이력은 쓰지 않는다. 그것은 `daily-work-log.md`와 커밋에 남긴다.
- 설명은 "무엇을 하는 파일인지" 한 줄로 쓴다. 세부 규칙은 코드 주석과 `guide.md`를 본다.

## 전체 구조

```text
apps/
├─ backend/        FastAPI 서버 — API, DB, 외부 데이터 수집, TOP 5 AI 선정
│  ├─ app/
│  │  ├─ api/          HTTP 입구: 라우터, 인증 쿠키, CSRF·요청 제한, 오류 형식
│  │  ├─ models/       DB 표 정의(SQLAlchemy)
│  │  ├─ schemas/      API 요청·응답 형식(Pydantic, camelCase)
│  │  ├─ services/     기능별 업무 규칙(조회·저장·판정)
│  │  ├─ sync/         정기 수집 작업과 실행기·스케줄러
│  │  ├─ providers/    외부 API 클라이언트(API-Football·Brave Search·Gemini)
│  │  ├─ notifications/ 디스코드 알림
│  │  ├─ seed/         고정 기준 데이터(대회·팀 별칭·국가·TOP 5 기준)
│  │  ├─ core/         시간대·잠금·요청 제한 같은 공용 도구
│  │  └─ db/           DB 연결·세션
│  ├─ migrations/   DB 구조 변경 이력(Alembic)
│  └─ tests/        백엔드 테스트(DB 연동 테스트는 KICKTAB_DB_TESTS=1일 때만)
├─ frontend/       Next.js 화면
│  ├─ src/app/        페이지 경로(URL 하나 = 폴더 하나)
│  ├─ src/components/ 여러 화면이 함께 쓰는 UI(ui: 기본 부품, common: 축구 공용 부품, layout: 헤더·푸터)
│  ├─ src/features/   기능별 화면과 상태(기능 하나 = 폴더 하나)
│  ├─ src/lib/        API 호출·표기 형식·공용 훅
│  ├─ public/         아이콘·로고·대체 이미지
│  ├─ content/legal/  사이트에 공개하는 이용약관·처리방침·동의 문구 원문(문서 페이지가 빌드 때 읽음)
│  └─ tests/          프런트 테스트(Node 테스트 실행기)
└─ docs/           작업 문서(가이드·일별 작업 내역·이 문서·개인정보 처리 목록) — 배포 서버에 올리지 않음
```

## 화면별 빠른 찾기

한 화면을 고칠 때 함께 볼 파일이다. 프런트 경로는 `frontend/src/`, 백엔드 경로는 `backend/app/` 기준이다.

| 화면 | 프런트 | API 라우트 | 서비스 | 수집 작업 |
| --- | --- | --- | --- | --- |
| 메인 경기 일정 `/` | `features/schedule/`, `features/favorites/`, `features/news/`, `features/standings/MainStandings.tsx` | `routes/schedule.py`, `routes/standings.py` | `services/fixtures.py`, `news.py`, `standings.py` | `sync/fixtures.py`, `news.py`, `standings.py` |
| TOP 5 띠 | `features/top5/` | `routes/top_matches.py` | `services/top_matches.py`, `top5_selection.py` | `sync/top5.py` |
| 경기 상세 `/matches/[id]` | `features/match/`(영상 탭 `MatchVideoPanel.tsx`) | `routes/matches.py`, `routes/reviews.py` | `services/match_detail.py`, `lineup_facts.py`(교체·출전 판정), `player_season.py`(선수 시즌 기록), `head_to_head.py`, `match_context.py`, `reviews.py`, `match_videos.py`(영상 매칭 규칙), `video_read.py`(공개 영상 선택) | `sync/fixtures.py`(진행 중·종료 기록, 경기 전 공식 라인업 `prematch_lineups`), `sync/videos.py`(YouTube 공식 영상, 매시 43분), `sync/lineup_records.py`(5대 리그 밖 팀의 선수 기록) |
| 지난 경기 `/results` | `features/results/` | `routes/results.py` | `services/results.py` | `sync/fixtures.py`(시즌 전체) |
| 리그 순위 `/standings` | `features/standings/` | `routes/standings.py` | `services/standings.py`, `knockouts.py` | `sync/standings.py` |
| 팀 탐색 `/teams` | `features/teams/` | `routes/teams.py` | `services/team_browse.py`, `team_search.py` | `sync/reference.py` |
| 팀 상세 `/teams/[id]` | `features/team-detail/` | `routes/teams.py` | `services/team_detail.py` | `sync/team_detail.py` |
| 로그인·회원가입·비밀번호 찾기 | `features/auth/` | `routes/auth.py`, `api/auth.py` | `services/accounts.py`, `auth_security.py`, `mailer.py` | `sync/retention.py`(보관 기간 정리) |
| 카카오·구글 로그인, 첫 가입 `/signup/social` | `features/auth/` | `routes/social.py`, `api/social_cookies.py` | `services/social.py`, `withdrawal.py`, `providers/social_login.py` | `sync/retention.py`(대기 정리·카카오 연결 해제 재시도) |
| 마이페이지 `/mypage` | `features/mypage/` | `routes/me.py`, `routes/reviews.py` | `services/accounts.py`, `member_favorites.py`, `reviews.py` | — |
| 관리 `/admin`(운영자 전용) | `features/admin/` | `routes/admin.py` | `services/moderation.py`, `review_mail.py`, `admin_access.py` | `sync/review_notices.py`(메일 발송·임시조치 30일 종료·운영 알림) |
| 의견 보내기(푸터) | `features/feedback/` | `routes/feedback.py` | `services/feedback.py`, `notifications/discord.py` | — |
| 이미지 출처 `/image-credits`(푸터) | `features/image-credits/` | `routes/image_credits.py`, `routes/images.py` | `services/image_credits.py`, `images.py`, `player_photos.py` | `sync/images.py`, `player_photos.py` |
| 헤더·푸터·공통 UI | `components/layout/`, `components/ui/`, `components/common/` | — | — | — |

## 백엔드 `backend/`

### 설정·실행

| 파일 | 기능 |
| --- | --- |
| `pyproject.toml`, `uv.lock` | 의존성과 ruff·pytest 설정, 잠금 파일 |
| `.python-version`, `.gitignore` | Python 3.12 지정, 백엔드 커밋 제외 목록 |
| `alembic.ini` | 마이그레이션 설정(접속 주소는 `.env`에서 읽음) |
| `certs/supabase-ca.crt` | Supabase TLS 검증용 공개 CA 인증서 |
| `app/main.py` | FastAPI 앱 생성, 오류 처리·CORS·`/api/v1` 라우터·`/health`, 스케줄러 시작·종료 |
| `app/config.py` | 환경 변수 설정(`.env`) — CORS, 스케줄러, API 한도, 현재 시즌, 비밀 값, TOP 5 모델, 뉴스 대회별 갱신 주기(경기 있는 날·없는 날)·하루 호출 상한·월 사용액 기준 |
| `app/database.py`, `app/check_database.py` | psycopg 직접 연결(검증 TLS), `python -m app.check_database` 연결 확인 |
| `app/moderation.py` | 운영 명령 `python -m app.moderation` — 관리자 권한, 평가 숨김·해제·삭제, 권리침해 통지 기록, 이의 인용과 정정 확인, 직접 보낼 안내문, 해지 예고 메일 전달 확인, 직접 보낸 해지 예고, 작성 제한, 회원별 약관 적용, 계정 해지, 끝나지 않은 카카오 탈퇴 목록·마무리 |
| `app/coach_names.py` | 운영 명령 `python -m app.coach_names` — 감독 한글명 후보 목록(Wikidata, 저장 없음), 사용자가 확정한 목록 반영 |
| `app/sync/news.py`의 `news_expire` | 매시 30분, 보관 기간 지난 뉴스 삭제(외부 호출 없음) |
| `app/video_admin.py` | 운영 명령 `python -m app.video_admin` — 영상 채널 등록·공개·수집 켜고 끄기, 잘못 연결된 영상 내리기, 채널별 연결·보류 수 |
| `app/video_trial.py` | 영상 매칭 비공개 시험 `python -m app.video_trial`(DB 쓰기 없음, 채널별 결과·CSV) |
| `app/video_backfill.py`, `app/sync/video_backfill.py` | 운영 명령 `python -m app.video_backfill` — 지난 경기 영상 채우기(시즌별 `run`, `status`, 표본 CSV `sample`, 검수 뒤 공개 `approve`, 최근 실행 `undo`). 승인 전에는 공개되지 않음, 예약 없음, 하루 공유 사용량 1,500단위에서 멈춤 |
| `app/services/youtube_units.py` | YouTube 공유 사용량(태평양 날짜별, 요청 직전 원자적 차감) — 수집·운영 명령·시험·채우기 공통 |
| `app/news_purge.py` | 운영 명령 `python -m app.news_purge` — 저장 뉴스·팀 연결 전부 삭제(Brave 계약 종료 때만, 확인 문구 입력 필수, 예약 없음) |

### `app/core/` 공용 도구

| 파일 | 기능 |
| --- | --- |
| `kst.py` | 한국 시간(KST) 오늘·날짜 계산 |
| `locks.py` | 같은 보충 조회를 한 번으로 합치는 잠금(`single_flight`) |
| `rate_limit.py` | 요청 횟수 제한기(분·일 단위), 신뢰 프록시 기준 클라이언트 IP, 제한 키(IPv6는 /64 회선 단위로 묶음) |
| `access_log.py` | 백엔드 접속 기록에서 인증 API(`/api/v1/auth/*`)의 쿼리 숨김(소셜 로그인 콜백의 코드·`state`) |

### `app/db/` DB 연결

| 파일 | 기능 |
| --- | --- |
| `base.py` | 모델 공통 `Base`, 제약 이름 규칙 |
| `session.py` | 엔진·세션 생성, 요청마다 세션을 주는 `get_db` |

### `app/api/` HTTP 입구

| 파일 | 기능 |
| --- | --- |
| `router.py` | `/api/v1` 라우터 묶음, 모든 변경 요청에 CSRF 검사 |
| `deps.py` | CSRF(헤더·Origin) 검사, 클라이언트별·전체 요청 제한 `RateLimit`, 저장 데이터 전용 요청 판정(`X-KickTab-Stored-Only`, 서버 렌더링) |
| `auth.py` | 로그인 쿠키(`kt_access`·`kt_refresh`) 읽기·쓰기, 현재 회원 확인 |
| `social_cookies.py` | 소셜 로그인 쿠키 — 요청 확인(`kt_social_tx`, 10분)·가입 대기(`kt_social_signup`, 15분) |
| `errors.py` | 공통 오류 형식, 예외 처리기(미처리 예외는 500, 로그에 내용 미노출) |

### `app/api/routes/` API 목록

| 파일 | 기능 |
| --- | --- |
| `schedule.py` | 대회·시즌 목록, 날짜별 경기, 관심 팀 경기, 팀 일정, 팀 검색, 뉴스, 뉴스 원문 확인 |
| `matches.py` | 경기 정보·상세 기록·상대 전적·평가 목록·평가 작성 |
| `results.py` | 지난 경기(시즌·대회·팀·페이지) |
| `standings.py` | 리그 순위, 메인 간소 순위, 선수 순위, UEFA 토너먼트 대진 |
| `teams.py` | 팀 탐색 목록, 팀 상세(개요·경기·선수단·시즌 기록·이적) |
| `page_status.py` | 페이지 존재 확인(`/page-status`, 팀·경기·순위 — 각 페이지 API와 같은 규칙, 프런트 Proxy가 렌더링 전에 404·503 결정) |
| `sitemap.py` | 사이트맵 목록(`/sitemap`, DB 전용 일괄 조회 — 공개 팀, 표가 있는 대회×시즌, 보이는 기록 종류, 저장 경기가 있는 UEFA 단계, 팀 목록 미수집은 `partial`, DB 오류 503) |
| `images.py` | 엠블럼·국기·선수 사진 파일 제공(우리 주소, 디스크 캐시, 내린 파일 거부) |
| `image_credits.py` | 이미지 출처 목록·선수 검색 후보 |
| `top_matches.py` | 이번 주 TOP 5 공개 결과·공개 버전 |
| `auth.py` | 인증번호 발송·확인, 가입, 로그인·갱신·로그아웃, 비밀번호 찾기, 세션 확인 |
| `social.py` | 카카오·구글 로그인 시작·콜백, 첫 가입(조회·인증번호·완료), 카카오 연결 해제 웹훅 |
| `me.py` | 회원 관심 팀, 내 평가, 비밀번호 변경, 회원 탈퇴 |
| `reviews.py` | 평가 수정·삭제, 좋아요·싫어요 |
| `feedback.py` | 의견 보내기(요청 제한·허니팟·중복 거부) |

### `app/models/` DB 표

| 파일 | 기능 |
| --- | --- |
| `reference.py` | 대회·대회 시즌·팀·대회 참가·팀 별칭 |
| `fixture.py` | 경기(킥오프·상태·스코어) |
| `match_detail.py` | 경기 상세 기록(통계·라인업·선수), 이벤트, 상대 전적, 팀 최근 경기 |
| `standings.py` | 리그 순위, 선수, 선수 순위, 선수 시즌 기록, 리그 수집 상태 |
| `team_detail.py` | 감독, 선수단, 팀 시즌 기록, 팀 선수 기록, 이적, 팀 수집 상태 |
| `news.py` | 뉴스 기사와 팀 연결 |
| `video.py` | YouTube 영상 채널, 영상 후보(연결·대기·보류·재생 불가), 공유 사용량(`youtube_units`) |
| `review.py` | 경기 평가, 평가 반응 |
| `user.py` | 회원, 인증번호, 갱신 토큰, 약관 확인 기록, 회원 관심 팀 |
| `social.py` | 소셜 가입 대기(`social_signups`, 15분), 카카오 연결 해제 알림(`kakao_unlink_notices`) |
| `top_matches.py` | TOP 5 주간 상태·선정 시도·공개 버전·주간 결과 |
| `feedback.py` | 의견 |
| `sync_run.py` | 수집 작업 실행 기록 |
| `api_quota.py` | API-Football 공유 예산(UTC 날짜·단계별 사용량, 다음 전송 가능 시각) |
| `image_asset.py` | 화면용 이미지 자산(엠블럼·국기·선수 사진, 해시·내림 상태) |
| `player_photo.py` | 선수 사진 대조·출처(Wikidata·Commons·라이선스), 선수 검색 이름(한글·영문·별칭) |
| `name_ko.py` | 선수·팀 한글 이름(`player_names`·`team_names_ko` — 출처·상태·잠금), Gemini 일괄 요청 장부(`player_name_batches`) |
| `lineup_records.py` | 라인업에 나온 5대 리그 밖 팀의 선수 기록·수집 상태·하루 사용량, 감독 한글명(번호 기준 `coach_names_ko`·이름 기준 `coach_names_by_name`) |
| `__init__.py` | 모든 모델 import(마이그레이션 인식용) |

### `app/schemas/` API 형식

| 파일 | 기능 |
| --- | --- |
| `common.py` | 공통 응답 `{ data, meta }`·오류 형식, camelCase 변환 |
| `match.py` | 경기 요약·팀·대회·스코어 공통 형식 |
| `schedule.py` | 대회·시즌·일정·지난 경기·뉴스 응답 |
| `match_detail.py` | 경기 상세 블록·상대 전적·평가 응답 |
| `standings.py` | 순위·선수 순위·대진 응답 |
| `teams.py`, `team_detail.py` | 팀 탐색, 팀 상세 응답 |
| `top_matches.py` | TOP 5 응답 |
| `auth.py` | 인증·가입·로그인·비밀번호 요청과 회원 응답 |
| `feedback.py` | 의견 요청·접수 응답 |

### `app/services/` 업무 규칙

| 파일 | 기능 |
| --- | --- |
| `reference.py` | 대회·팀·참가 저장, 별칭 시드 적용, 팀 상세 제공 여부 |
| `fixtures.py` | 경기 저장, 날짜별·관심 팀·팀 일정 조회, 공통 경기일 기간 |
| `match_status.py` | 제공사 경기 상태를 서비스 상태로 변환 |
| `match_detail.py` | 경기 상세 기록 저장·조회, 요청 시 1회 보충 |
| `head_to_head.py` | 상대 전적·최근 경기 흐름 조회·보충 |
| `match_context.py` | 경기 페이지의 두 팀 최근 5경기·순위·다음 경기(저장 데이터만, SEO B안) |
| `results.py` | 지원 시즌, 시즌 적재 상태, 지난 경기 조회 |
| `standings.py` | 순위·선수 순위 파싱과 조회, 선방 자체 집계, 순위 구간 |
| `knockouts.py` | UEFA 토너먼트 단계별 대진 구성 |
| `team_search.py` | 팀 이름·별칭 검색 |
| `team_browse.py` | 팀 탐색 목록(현재 시즌 5대 리그 팀) |
| `team_detail.py` | 팀 상세 파싱·저장·조회, 선수단 합계, 이적 정리·주요 이동 판정 |
| `news.py`, `news_classify.py` | 뉴스 조회(제목·출처·시각·링크, 설명 없음), 규칙 기반 대회·팀 분류 |
| `news_link.py` | 뉴스 원문 주소가 살아 있는지 확인(공개 주소만) |
| `reviews.py` | 평가 목록·작성 가능 판정·작성·반응 |
| `accounts.py` | 인증번호, 가입, 로그인·세션 회전, 비밀번호 찾기·변경, 계정 삭제 |
| `social.py` | 소셜 로그인 판정(기존 회원·거부·첫 가입), 가입 대기와 인증번호, 카카오 연결 해제 알림 처리, 매일 정리 |
| `withdrawal.py` | 탈퇴 단계 처리 — 카카오는 연결을 끊은 뒤 삭제, 실패하면 처리 중으로 두고 재시도, 회원번호별 잠금 |
| `auth_security.py` | 비밀번호 해시, 접근 토큰, 인증번호 해시, 닉네임·비밀번호 규칙·금칙어 |
| `mailer.py` | 인증번호 메일 발송(Resend SMTP, 텍스트 본문 + 사이트 디자인 HTML — 로고는 `public/brand/logo-mail.png`) |
| `turnstile.py` | 인증번호 요청 전 Cloudflare Turnstile 토큰 확인(Siteverify, 비밀 키가 없으면 로컬은 건너뛰고 운영은 거절) |
| `member_favorites.py` | 회원 관심 팀 조회·등록(10팀)·해제 |
| `moderation.py` | 경기 평가 검수 — 숨김·해제·삭제, 위반 횟수와 제한, 이의, 해지 조건, 마이페이지 삭제 안내 |
| `review_rules.py` | 저장할 때 쓰는 판정 규칙(통과·차단·검토)과 검토 사유 이름 |
| `review_policy.py` | 검수 스위치와 시행일 확인 |
| `review_mail.py` | 조치 안내 메일 4종의 양식과 발송 작업 |
| `mail_quota.py` | 인증·조치 메일이 함께 쓰는 발송 한도 |
| `admin_access.py` | 관리 페이지 권한과 로그인 세션별 추가 인증 |
| `retention.py` | 보관 기간이 지난 인증·세션·의견 기록 정리 |
| `feedback.py` | 의견 저장, 중복 확인 |
| `top_matches.py` | TOP 5 공개 결과 선택, 공개 버전 |
| `top5_selection.py` | TOP 5 주간 선정(후보·근거 수집, Gemini 요청, 검증, 게시) |
| `images.py` | 이미지 자산 저장(Supabase Storage 비공개 버킷, 교체·내림 경합에도 원자적)·디스크 캐시·내리기, 이미지 내려받기(형식 먼저 확인, 2MB 넘으면 즉시 중단 `fetch_image`), 응답용 주소 목록(`crest_image`·`flag_image`·`player_image`) |
| `player_photos.py` | Wikidata 대조, Commons 라이선스 판정, 썸네일·이름(한글·영문·위키백과 넘겨주기) 조회 클라이언트 |
| `image_credits.py` | 화면에 나오는 사진 목록, 선수 이름 검색(팀 검색과 같은 순서) |
| `name_ko.py` | 한글 이름 조회(화면 노출 선수 `shown_players`, 표시 상태), AI 요청 프롬프트·응답 검사(등록명·이니셜 규칙) |
| `lineup_facts.py`, `player_season.py`, `lineup_records.py`, `coach_names.py` | 라인업 선수별 이벤트·출전 상태 판정(승부차기 킥 구분 `in_shootout`, 이름 없는 남는 골 숨김), 기록 창의 시즌 기록 조회, 5대 리그 밖 팀 기록의 수집 대상·저장·하루 한도, 감독 한글명 조회·저장 |
| `provider_corrections.py` | 규칙으로 가릴 수 없는 공급사 오류의 경기별 정정(골 1건·스코어 1건, 출처 포함) |

### `app/sync/` 정기 수집

| 파일 | 기능 |
| --- | --- |
| `registry.py`, `runner.py` | 작업 등록, 실행(잠금·`sync_runs` 기록·일부 실패 요약, 작업이 남긴 기록 `ctx.recorded`를 `params`에 저장), 작업 이름으로 API-Football 예산 단계 결정(`job_bucket`) |
| `api_quota.py` | 공유 예산을 공급사 `/status`와 대조(`api_quota_seed`, 전환 때 수동·매시 50분 자동, 자정 앞뒤 2분 제외) |
| `scheduler.py` | 자동 실행 일정(`SCHEDULER_ENABLED`일 때 한 서버에서만) |
| `__main__.py`, `jobs.py` | 수동 실행 명령 `python -m app.sync <작업>`, 작업 모듈 모음 |
| `reference.py` | 대회·팀 기준 데이터, 팀 별칭 |
| `fixtures.py` | 경기 일정(30분), 진행 중 경기(1분), 시즌 전체 경기, 종료 경기 상세 |
| `standings.py` | 리그 순위, 선수 순위, 선수 시즌 기록 |
| `team_detail.py` | 팀 상세(감독·선수단·시즌 기록), 이적, 팀 선수 기록 |
| `news.py` | Brave 뉴스(매시 확인, 대회별 경기 있는 날·없는 날 주기로 때가 된 검색어만 호출, 일시 오류 1회 재시도, 검색어 8개), 하루(KST) 호출 상한·월(UTC) 사용액 중지와 알림, 원문 주소 정규화, 제목 꼬리 정리(`headline`)·제목 기준 축구 여부 판정과 저장 기사 재적용 |
| `top5.py` | TOP 5 월요일 자동 선정·수동 복구·중단 정리 |
| `retention.py` | 보관 기간 정리 작업 |
| `images.py` | 엠블럼·국기 복사(매일, 공급사 대체 그림 내리기), 이미지 내리기·되돌리기(수동) |
| `player_photos.py` | 선수 사진 대조·저장과 검색 이름 조회(매일, 생년월일 40개 묶음마다 저장까지 마침, `audit=1` 보이는 사진 재점검, `before=` 멈춘 재점검 이어서 실행) |
| `name_ko.py` | 선수 이름 한글화 — 선수 프로필(`player_profiles`), Wikidata 한글명(`player_names_wikidata`), Gemini 일괄 음역 승인·제출·수집(`player_names_ai`), 매일 신규 선수·감독(`player_names_daily`, 16:20 KST), 운영자 지정(`player_name_set`), 이벤트 선수 ID 보강(`fixture_event_ids`) |
| `lineup_records.py` | 5대 리그 밖 팀의 선수 시즌 기록(`lineup_team_records`, 11:37·17:37 KST, 스위치 기본 꺼짐, 팀 지정 수동 실행) |

### `app/providers/`, `app/notifications/` 외부 연동

| 파일 | 기능 |
| --- | --- |
| `providers/social_login.py` | 카카오·구글 로그인 주소, 코드 교환, 구글 ID 토큰 검증, 카카오 회원 정보·연결 해제·연결 상태 조회 |
| `providers/api_football.py` | API-Football 호출(공유 예산 확인 뒤 전송, 인증·한도 오류 시 중단, 페이지 보충용 `view_client`) |
| `providers/api_quota.py` | API-Football 공유 예산 — 모든 프로세스가 DB에서 함께 세는 하루 예산·단계별 정지선·전송 간격(테스트용 `MemoryQuota`) |
| `providers/brave_news.py` | Brave Search API 뉴스 검색(키·요금제·한도 오류 시 그 실행의 호출 중지, 시간 초과·연결·5xx는 재시도 가능 오류로 구분, 요청 간격 대기 `pace`), 출처 목록 26곳(`NEWS_SOURCES`, Goggles) |
| `providers/gemini.py` | Gemini 구조화 응답 요청 |
| `providers/gemini_batch.py` | Gemini 일괄 요청(이름 음역 — 제출은 재시도하지 않고 표시 이름으로 작업을 다시 찾음) |
| `notifications/discord.py` | 의견 도착·TOP 5 지연·뉴스 수집 중지/연속 실패 디스코드 알림 |

### `app/seed/` 기준 데이터

| 파일 | 기능 |
| --- | --- |
| `competitions.py` | 지원 대회 21개(한국어 이름·그룹·순서) |
| `team_aliases.json` | 5대 리그 팀 한국어 이름·검색 별칭 |
| `uefa_team_names.json` | UEFA 참가 팀 한국어 이름 |
| `countries.json` | 국가명 → 국기 이미지 |
| `top5_curation.json` | TOP 5 판단 기준(더비·팀 관심도) |
| `video_channels.py` | 경기 영상을 읽는 공식 YouTube 채널과 우선순위 |

### `migrations/` DB 구조 변경

| 파일 | 기능 |
| --- | --- |
| `env.py`, `script.py.mako` | 마이그레이션 실행 설정, 새 리비전 양식(RLS 활성화 포함) |
| `versions/0001`~`0002` | 수집 기록·의견 |
| `versions/0003`~`0005` | 기준 데이터·경기·뉴스 |
| `versions/0006`~`0008` | 경기 상세·평가·TOP 5 |
| `versions/0009`~`0010` | 경기 수집 범위·시즌 전체 경기 |
| `versions/0011` | 순위·선수 순위 |
| `versions/0012`~`0014` | 팀 상세·이적 고유 키 |
| `versions/0015` | 평가를 텍스트 전용으로 |
| `versions/0016` | 팀 선수 기록 |
| `versions/0017` | 대회 그룹(21개 대회) |
| `versions/0018`, `0021` | 이적 판정용 이전 팀 확인 표 추가 → 삭제 |
| `versions/0019`~`0020` | 회원·인증·관심 팀, 평가 작성 제한 |
| `versions/0022`~`0024` | 이미지 자산, 선수 사진 출처, 선수 검색 이름 |
| `versions/0025` | 뉴스 `description` 열 삭제(Brave 전환) |
| `versions/0026` | API-Football 공유 예산(`api_quota_days`, `api_send_pace`) |
| `versions/0027`~`0028` | 선수·팀 한글 이름, 이벤트 선수 ID 열, 이름 일괄 요청 장부 |
| `versions/0029` | 수집 실행 생존 신호(`heartbeat_at`) |
| `versions/0030`~`0032` | 경기 영상 채널·후보, YouTube 공유 사용량, 영상 설명 열 삭제 |
| `versions/0033` | 경기 평가 검수(공개 여부, 위반 횟수·안내 메일, 삭제 기록, 관리자 인증) |
| `versions/0034`~`0035` | 라인업 팀 기록·감독 한글명 표, 이름 기준 감독 한글명·AI 출처 |
| `versions/…_0036_social_signups` | 소셜 가입 대기·카카오 연결 해제 알림 표, 탈퇴 처리 중 열 |

### `tests/` 백엔드 테스트

| 파일 | 기능 |
| --- | --- |
| `conftest.py` | 실제 외부 호출 차단 |
| `test_setup.py`, `test_db.py`, `test_server_logging.py` | 설정·DB 연결·모델 구조, 오류 로그 미노출 |
| `test_api_foundation.py`, `test_rate_limit.py` | 응답·오류 형식, CSRF, 요청 제한, 의견 |
| `test_api_football.py`, `test_sync_runner.py`, `test_feedback_notifications.py` | 외부 API 클라이언트·공유 예산 규칙, 수집 실행기, 디스코드 알림 |
| `test_api_quota_db.py` | 공유 예산 동시성·전송 간격(DB, 임시 스키마에서만 — `KICKTAB_DB_TESTS=1`) |
| `test_schedule_rules.py`, `test_schedule_sources.py`, `test_schedule_db.py` | 경기 일정·뉴스 |
| `test_match_detail.py`, `test_review_window.py`, `test_review_regressions.py` | 경기 상세, 평가 가능 판정, TOP 5·상세 회귀 |
| `test_lineup_facts.py`, `test_lineup_records_db.py`, `test_coach_names.py` | 교체·출전 판정, 시즌 기록 읽기·수집 한도와 저장본 유지·유니폼 색·감독 이름(격리 DB), 감독 이름 후보·확정 목록 |
| `test_results_db.py` | 지난 경기 |
| `test_standings.py`, `test_standings_db.py` | 리그 순위·선수 순위 |
| `test_teams_rules.py`, `test_teams_db.py` | 팀 탐색 |
| `test_team_detail.py`, `test_team_detail_db.py` | 팀 상세·이적, 서버 렌더링 조회가 공급사를 부르지 않음 |
| `test_page_status.py`, `test_page_status_db.py` | 페이지 존재 확인(오류 503, 형식 오류, 각 페이지 API와 같은 결과) |
| `test_sitemap.py`, `test_sitemap_db.py` | 사이트맵 목록(오류 503·partial, 목록과 각 페이지 API 양방향 일치, 경기 집합 비교·지난 경기 첫 쪽) |
| `test_server_render_reads_db.py` | 서버 렌더가 부르는 조회(경기·경기 주변 정보·지난 경기·시즌·대회·사이트맵)의 공급사 호출 시도 0회(SEO D) |
| `test_top5.py`, `test_top5_db.py` | TOP 5 선정·공개 |
| `test_auth_rules.py`, `test_auth_db.py`, `test_retention_db.py` | 회원·인증, 보관 기간 정리 |
| `test_social_rules.py`, `test_social_db.py`, `social_fakes.py` | 카카오·구글 로그인, 탈퇴 단계·웹훅·정리(제공자는 흉내 냄) |
| `test_review_rules.py`, `test_review_moderation_db.py` | 평가 판정 문장, 검수·횟수·메일·관리자 접근 |
| `test_name_ko.py`, `test_name_ko_db.py` | 이름 한글화(프로필 해석, 일괄 요청 제출·정산·상한, 매일 작업, 표시) |
| `test_match_videos.py`, `test_youtube_units_db.py` | 경기 영상 매칭·선택·스위치, YouTube 공유 사용량(임시 스키마) |
| `test_images.py`, `test_images_db.py`, `test_player_photos.py` | 이미지 저장·제공·내리기, 출처 목록·검색, 사진 대조·라이선스 판정 |

## 프런트엔드 `frontend/`

### 설정

| 파일 | 기능 |
| --- | --- |
| `package.json`, `package-lock.json` | 스크립트(`dev`·`build`·`lint`·`test`·`test:render`·`gen:api`)와 의존성 |
| `src/proxy.ts` | 팀·경기·순위 주소를 렌더링 전에 확인 — 없는 주소 404, 백엔드 오류·시간 초과 503(`Retry-After`, 짧은 안내 HTML), 라우터 미리 불러오기는 제외 |
| `next.config.ts` | Next 설정, `/api/*`를 백엔드로 보내는 같은 출처 연결 |
| `scripts/gen-api.mjs` | 백엔드 OpenAPI로 `src/lib/api/schema.d.ts` 생성 |
| `tsconfig.json`, `eslint.config.mjs`, `postcss.config.mjs`, `.gitignore`, `AGENTS.md` | TypeScript·ESLint·Tailwind 설정, 에이전트 안내 |

### `src/app/` 페이지 경로

| 파일 | 기능 |
| --- | --- |
| `layout.tsx`, `providers.tsx`, `globals.css` | 전체 틀(헤더·본문·푸터)·사이트 기본 메타데이터(제목 틀 `| 킥탭`, 소유 확인 태그), 데이터 조회 클라이언트, 색·글자 토큰과 공용 스타일 |
| `page.tsx` | `/` 메인 — 경기 일정·관심 팀·주요 뉴스·리그 순위(관심 팀 외 서버 렌더링) |
| `results/page.tsx` | `/results` 지난 경기 |
| `standings/page.tsx` | `/standings` 리그 순위(주소의 대회·시즌·단계·기록 종류로 서버 렌더링) |
| `teams/page.tsx` | `/teams` 팀 탐색 |
| `teams/[id]/page.tsx` | `/teams/[id]` 팀 상세(팀 정보·경기 탭 서버 렌더링) |
| `matches/[id]/page.tsx` | `/matches/[id]` 경기 상세 |
| `mypage/page.tsx` | `/mypage` 마이페이지 |
| `admin/page.tsx` | `/admin` 관리(검색 제외, 운영자가 아니면 404 화면) |
| `login`·`signup`·`signup/social`·`password-reset/page.tsx` | 로그인·회원가입·소셜 첫 가입·비밀번호 찾기 |
| `news/original/page.tsx` | 뉴스 원문 확인 후 이동 |
| `terms`·`privacy`·`privacy/consent/page.tsx` | `/terms`·`/privacy`·`/privacy/consent` 약관·처리방침·동의 문구(`LegalPage`, 공개 전에는 개발 환경에서만 열리고 운영 빌드는 404) |
| `image-credits/page.tsx` | `/image-credits` 이미지 출처(권리 안내·선수 사진 출처·검색) |
| `not-found.tsx`, `favicon.ico`, `icon.png`, `apple-icon.png` | 없는 주소 안내, 파비콘(ICO 16·32px 탭용, PNG 192px 검색 결과 사이트 아이콘, 180px iOS 홈 화면 — 같은 승인 디자인) |
| `opengraph-image.png`, `opengraph-image.alt.txt` | 링크 공유 미리보기 이미지(1200×630, 카카오톡·메신저), 대체 문구 — 주소는 `layout.tsx`의 `metadataBase` 기준, 페이지 메타데이터(`pageMetadata`)도 같은 이미지를 명시 |
| `robots.ts`, `sitemap.xml/route.ts` | `/robots.txt`(전체 허용 + 사이트맵 주소), `/sitemap.xml`(백엔드 목록으로 만들고 1시간 보관, 목록이 없으면 503) |

각 페이지는 `generateMetadata` 또는 `metadata`로 제목·설명·canonical·색인 여부를 정한다(SEO C, guide §10.6 'C 구현').

### `src/components/ui/` 기본 부품

| 파일 | 기능 |
| --- | --- |
| `Button.tsx` | 버튼 4종(주요·보조·텍스트·위험)·링크 버튼·아이콘 버튼 |
| `Dialog.tsx` | 팝업·하단 시트(포커스 가두기·복귀) |
| `DataState.tsx` | 로딩·빈 결과·일부 미제공·실패·다시 확인 상태 표시 |
| `Pagination.tsx` | 페이지 이동 « ‹ 번호 › » — `href`를 주면 실제 링크(`pageHref`·`usePageHref`, SEO D) |
| `Tabs.tsx` | 탭(`fill`: 좁은 칸에서 탭을 같은 폭으로 — 선수 순위 유형) |
| `Badge.tsx`, `chip.tsx` | 배지, 필터 칩 |
| `Icon.tsx`, `Skeleton.tsx`, `cx.ts` | 선 아이콘(화살표·메뉴·닫기·검색·정보, 인라인 SVG — 2026-12-03 파일 아이콘 대체), 로딩 자리, 클래스 결합 |

### `src/components/common/` 축구 공용 부품

| 파일 | 기능 |
| --- | --- |
| `MatchCard.tsx`, `MatchStatusBadge.tsx` | 경기 카드, 경기 상태 배지 |
| `TeamCrest.tsx` | 팀 엠블럼(없으면 회색 원)·선수 사진(없으면 실루엣, 위쪽 기준 원형 자르기) |
| `ScrollHint.tsx` | 가로로 밀리는 표 위 안내 '↔ 좌우로 밀어 전체 기록 보기'(같은 부모의 `data-scroll-x` 표가 실제로 넘칠 때만 표시 — 리그 순위·UEFA 리그 페이즈·선수단) |
| `RecentForm.tsx` | 최근 5경기 승무패(순위표·팀 화면) |
| `SearchCombobox.tsx` | 공용 검색 입력·후보 목록(팀 검색·선수 검색이 같이 씀) |
| `TeamSearch.tsx` | 팀 검색 입력(별칭·후보) |
| `CompetitionFilter.tsx`, `SeasonSelect.tsx` | 대회 선택창, 시즌 선택 |
| `NewsCard.tsx` | 뉴스 카드(배지·제목·출처·시각, 설명 없음) |
| `Logo.tsx` | 헤더 로고(인라인 SVG, brand 토큰으로 라이트·다크 색) |
| `Analytics.tsx` | 경로가 바뀔 때마다 제목을 기다려(최대 3초) GA 페이지 조회를 한 번 보냄(루트 레이아웃의 Suspense 안) |
| `SoccerBall.tsx`, `CompetitionLines.tsx` | 축구공(헤더·라인업·타임라인 공용), 대회별 선수 기록 표(팀 상세·선수 기록 창 공용) |

### `src/components/layout/` 헤더·푸터

| 파일 | 기능 |
| --- | --- |
| `SiteHeader.tsx`, `MainNav.tsx`, `MobileMenu.tsx`, `nav.ts` | 고정 헤더, PC 메뉴, 모바일 메뉴, 메뉴 목록 |
| `HeaderAuth.tsx` | 헤더 로그인·회원가입 / 마이페이지·로그아웃 |
| `HeaderHeight.tsx` | 실제 헤더 높이를 CSS 변수로 동기화 |
| `ThemeToggle.tsx` | 화면 모드 버튼(라이트↔다크, PC 헤더 계정 메뉴·모바일 메뉴 시트) |
| `StickyPanel.tsx` | PC 오른쪽 패널 스크롤 고정 |
| `SiteFooter.tsx` | 푸터(정책·'쿠키 설정'·이미지 출처 링크·운영자 안내·비공식 서비스 안내·의견 보내기) |

### `src/features/` 기능별 화면

| 폴더 | 파일 | 기능 |
| --- | --- | --- |
| `schedule/` | `ScheduleSection.tsx`, `DateBar.tsx`, `MatchCalendar.tsx`, `calendar.ts`, `ScheduleNotice.tsx`, `useScheduleParams.ts`, `model.ts`, `queries.ts` | 메인 경기 일정 — 날짜 막대, 경기일 달력(PC 팝오버·모바일 시트)과 달력 날짜 계산, 대회 필터, 팀 일정, 안내 상자, URL 조건, 서버·브라우저 공통 날짜 규칙, 조회 |
| `favorites/` | `FavoriteSchedule.tsx` | 메인 관심 팀 패널(팀 칩·가까운 경기) |
| | `FavoriteStar.tsx`, `FavoriteToggle.tsx`, `FavoriteTeamButtons.tsx` | 경기·팀 카드 별, 팀 상세 등록 버튼, 검색 아래 관심 팀 버튼 |
| | `store.ts`, `useFavorites.ts`, `nextMatches.ts` | 비회원(브라우저 5팀)·회원(서버 10팀) 관심 팀 상태, 팀별 다음 경기 선택 |
| `news/` | `MainNews.tsx`, `OriginalRedirect.tsx`, `queries.ts` | 메인 주요 뉴스, 원문 이동, 조회 |
| `top5/` | `Top5Strip.tsx`, `Top5List.tsx`, `model.ts`, `queries.ts` | 헤더 아래 TOP 5 띠와 펼친 목록 |
| `match/` | `MatchDetail.tsx`, `Scoreboard.tsx`, `StatusNotice.tsx`, `meta.ts` | 경기 상세 조립(기록·전적·후기는 하이드레이션 뒤), 상단 점수판, 연기·중단 안내, 경기 페이지 제목·설명(SEO D) |
| | `MatchContext.tsx` | 최근 5경기·리그 순위·다음 경기 카드와 링크(첫 HTML에 포함), 점수판 순위 |
| | `MatchRecords.tsx`, `HeadToHeadSection.tsx`, `icons.tsx` | 경기 기록 탭(라인업·타임라인·팀 통계·영상 — 평점은 라인업 안, 타임라인 끝의 승부차기 영역은 순번별 한 줄·'PK' 표기 `model.ts`), 상대 전적, 이벤트 아이콘 |
| | `LineupPitch.tsx`, `LineupIcon.tsx`, `PlayerRecordDialog.tsx`, `lineup.ts`, `PrematchLineup.tsx` | 라인업 아이콘, 선수 기록 창(이 경기·시즌), 라인업 피치·교체 명단·명단 전환·상태 카드, 피치 규칙(grid 판정·위치·유니폼 색·아이콘·재조회 시각), 예정 경기 공식 발표 라인업 카드 |
| | `ReviewSection.tsx`, `ReviewComposer.tsx`, `ReviewTextForm.tsx`, `ReviewGuidance.tsx`, `ReviewLoginNotice.tsx`, `ReviewRestriction.tsx`, `heldReview.ts` | 경기 평가 목록·작성·입력 폼·주의사항·로그인 안내·작성 제한, 작성자에게만 보이는 '검토 중' 문구 |
| | `model.ts`, `queries.ts` | 표기 규칙(타임라인 문장 `eventText`와 종류·사람 나누기 `eventParts` — 이름 줄바꿈 ④), 조회 |
| `results/` | `ResultsSection.tsx`, `useResultsParams.ts`, `url.ts`, `queries.ts` | 지난 경기 화면, URL 조건(주소 해석은 `url.ts` — 화면·메타데이터 공통), 조회 |
| `standings/` | `StandingsSection.tsx`, `StandingsTable.tsx`, `LeaguePhaseTable.tsx`, `KnockoutStage.tsx`, `PlayerRankings.tsx` | 리그 순위 화면, 리그 순위표, UEFA 리그 페이즈, 토너먼트 대진, 선수 순위 |
| | `MainStandings.tsx`, `ChipRow.tsx`, `StageTabs.tsx` | 메인 간소 순위, 대회 칩 줄, UEFA 단계 탭 |
| | `model.ts`, `useStandingsParams.ts`, `useCompetitionLabel.ts`, `queries.ts` | 구간·표기 규칙·주소 해석(서버 공통), URL 조건, 대회명, 조회 |
| `teams/` | `TeamsSection.tsx`, `useTeamsParams.ts`, `url.ts`, `queries.ts` | 팀 탐색 화면, URL 조건(주소 해석은 `url.ts` — 화면·메타데이터 공통), 조회 |
| `image-credits/` | `ImageCreditsSection.tsx`, `useImageCreditsParams.ts`, `url.ts`, `queries.ts` | 이미지 출처 화면(안내 카드·선수 검색·출처 표/목록), URL 조건, 조회 |
| `team-detail/` | `TeamDetail.tsx`, `TeamMatches.tsx`, `SquadTable.tsx`, `SeasonRecords.tsx`, `TeamNews.tsx` | 팀 상세 조립, 경기, 선수단 표, 시즌 기록·이적, 팀 뉴스 |
| | `model.ts`, `queries.ts` | 정렬·표기 규칙, 조회 |
| `auth/` | `LoginForm.tsx`, `SignupForm.tsx`, `PasswordResetForm.tsx`, `EmailCodeStep.tsx`, `useHumanCheck.ts`(Turnstile 위젯·토큰), `AuthForm.tsx` | 로그인, 회원가입, 비밀번호 찾기, 이메일 인증번호, 공용 카드·입력칸 |
| | `SocialButtons.tsx`, `SocialSignupForm.tsx`, `SignupParts.tsx`, `social.ts` | 카카오·구글 버튼, 소셜 첫 가입, 두 가입 화면 공용(필수 확인·완료), 시작 주소와 `?error=` 문구 |
| | `session.ts`, `AuthSync.tsx`, `returnTo.ts`, `rules.ts` | 로그인 상태·자동 갱신, 로그인 후 돌아갈 곳, 입력 규칙·닉네임 금칙어 |
| `mypage/` | `MyPage.tsx`, `FavoriteTeams.tsx`, `MyReviews.tsx`, `AccountPanel.tsx` | 마이페이지 조립, 관심 팀·팀별 다음 경기, 내 평가, 계정 관리 |
| | `PasswordDialog.tsx`, `WithdrawDialog.tsx`, `MyCard.tsx`, `model.ts`, `queries.ts` | 비밀번호 변경 창, 탈퇴 확인 창, 영역 카드, 화면 규칙, 조회 |
| | `ReviewRemovals.tsx` | 운영자가 삭제한 내 평가 안내(경기·사유·날짜, 처음 본 날부터 이의 기간) |
| `admin/` | `AdminPage.tsx`, `AdminCodeCard.tsx`, `AdminReviewList.tsx`, `RemoveReviewDialog.tsx`, `model.ts`, `queries.ts` | 관리 페이지 조립, 인증번호 확인, 검수·메일 확인 목록, 삭제 창(경기 상세와 공용) |
| `feedback/` | `FeedbackProvider.tsx`, `FeedbackButton.tsx`, `FeedbackDialog.tsx`, `draft.ts` | 의견 보내기 창과 임시 저장 |
| `legal/` | `documents.ts`, `LegalLink.tsx`, `LegalPage.tsx`, `markdown.ts`, `CookieSettings.tsx` | 약관·개인정보 문서 목록(`published`·원문 파일)과 링크(공개 전 '준비 중'), 문서 페이지(빌드 때 `frontend/content/legal/*.md`를 읽어 표시 — 실행 중인 `next dev`는 읽은 내용을 캐시하므로 원문을 고친 뒤에는 개발 서버를 다시 시작해야 화면에 반영됨), 문서가 쓰는 마크다운 일부(제목·목록·표·굵게·코드·링크) 해석, 푸터 '쿠키 설정' 대화상자(필수 쿠키·방문 통계 켜고 끄기) |

### `src/lib/` 공용 도구

| 파일 | 기능 |
| --- | --- |
| `api/client.ts`, `api/errors.ts` | API 호출(CSRF 헤더·세션 갱신 후 재시도, 서버에서는 `server-get.ts`로), 오류 변환 |
| `api/server-get.ts` | 서버 렌더링 조회 — GET만, 저장 데이터 전용 헤더, 쿠키 없음, 캐시 없음, 3초 시간 초과는 503, 한 렌더링 안에서 같은 주소는 1회(React `cache` — 메타데이터·본문 공유). `limitServerReads`는 한 요청의 조회 전체 한도(홈 1.5초) |
| `seo/metadata.ts`, `seo/indexing.ts`, `seo/reads.ts`, `seo/sitemap.ts` | 페이지 메타데이터 공통(제목·설명·OG·Twitter·canonical·noindex), 주소별 canonical·색인 규칙, 메타데이터용 저장 데이터 읽기(실패는 null), 사이트맵 주소·XML·보관 규칙 |
| `api/query-client.ts`, `api/ServerData.tsx`, `api/search-params.ts` | 조회 클라이언트 설정, 서버 조회 결과(실패 포함)를 브라우저 캐시로 넘기기·서버 기준 오늘 날짜, 페이지 주소 값 읽기 |
| `seo/names.ts` | 팬이 쓰는 팀·대회 이름(맨유, EPL, 챔스 등) — 제목·h1·팀 화면 머리글에 함께 표기 |
| `page-check.ts` | Proxy가 확인할 주소 규칙(형식이 틀린 id는 바로 404) |
| `api/query-keys.ts` | 조회 캐시 키 규칙 |
| `api/schema.d.ts`, `api/types.ts` | 백엔드에서 생성한 타입, 자주 쓰는 타입 이름 |
| `format/kst.ts`, `format/match.ts`, `format/stats.ts` | 한국 시간 표기, 경기 표기(팀명·대회명·스코어·상태), 선수 기록 수치·평점 표기 |
| `hooks/useMediaQuery.ts`, `useHydrated.ts`, `useNow.ts`, `useScrollRow.ts` | PC/모바일 판정, 하이드레이션 완료, 현재 시각, 가로 스크롤 줄 |
| `site.ts` | 푸터 운영자 정보 설정값 |
| `theme-script.ts`, `theme.ts` | 첫 화면 전 화면 모드 적용 스크립트(저장 키 `kt-theme`, 없으면 기기 설정), 현재 모드 읽기·전환 |
| `analytics.ts` | GA4 불러오기·페이지 조회·메뉴 클릭 이벤트(주소는 쿼리 없이), GPC·'쿠키 설정' 거부 처리(즉시 중지·수집 요청 차단·`_ga` 삭제, 다시 켜면 다음 화면부터) |

### `public/` 정적 파일

| 파일 | 기능 |
| --- | --- |
| `brand/google-g.png` | Google 공식 버튼 자산(`signin-assets.zip`, Light @4x)에서 변형 없이 잘라낸 G(80×80, 화면 20px) |
| `brand/logo-header.svg`, `brand/logo-mail.png` | 헤더 로고, 메일 로고(308×72, 투명 배경) |
| `placeholder.svg` | 엠블럼·사진이 없을 때의 대체 이미지 |

### `tests/` 프런트 테스트

| 파일 | 기능 |
| --- | --- |
| `top5.test.mjs` | TOP 5 띠·목록 |
| `theme.test.mjs` | 화면 모드 스크립트(저장값·기기 설정·저장소 오류·다른 탭) |
| `match-regressions.test.mjs` | 경기 상세·평가·타임라인 |
| `schedule-calendar.test.mjs` | 경기일 달력 날짜 계산, 날짜 막대 그리기 범위 |
| `results.test.mjs`, `standings.test.mjs`, `teams.test.mjs`, `team-detail.test.mjs` | 지난 경기·리그 순위·팀 탐색·팀 상세 |
| `auth.test.mjs`, `auth-session.test.mjs`, `social-login.test.mjs`, `mypage.test.mjs` | 회원 입력 규칙·세션, 카카오·구글 로그인 화면, 마이페이지 |
| `admin.test.mjs` | 관리 페이지와 삭제 창 |
| `legal.test.mjs` | 실제 `content/legal` 문서를 문서 페이지 해석기로 읽어 조항·표·중첩 목록 확인 |
| `analytics.test.mjs` | GA 주소 정제·페이지 조회와 이벤트 주소, GPC·거부·재허용·다른 탭·제목 대기 중 설정 변경, 수집 요청 차단 |
| `human-check.test.mjs` | 인증번호 요청의 Turnstile 확인 흐름(스크립트 재시도, 화면 이탈 정리, 늦은 응답 무시) |
| `server-render.test.mjs` | 서버 렌더링 규칙(주소 확인, 메인 기본 날짜, 순위 주소, 서버 조회 헤더, 실패 전달) |
| `seo.test.mjs` | SEO C 규칙(주소별 canonical·색인, 제목·OG·공유 이미지, 사이트맵 주소·XML·보관 캐시, 검색봇 목록) |
| `server-render/run.mjs` | 운영 빌드 통합 확인(`npm run build` 뒤 `npm run test:render`, 로컬 백엔드 필요) — 사람·Googlebot·Yeti HTML 내용, 404·503·시간 초과, 영역별 오류, 쿠키·저장 전용 헤더, SEO C(봇 `<head>` 메타데이터·noindex·조회 1회·실패 대체·JSON-LD·robots·사이트맵 전 주소 확인) |

## 문서 `docs/`

| 파일 | 기능 |
| --- | --- |
| `guide.md` | 작업할 때 지킬 규칙과 공통 설계, 진행 상태, 배포 확인 목록 |
| `daily-work-log.md` | 날짜별 작업 내역 |
| `file-feature-map.md` | 이 문서 — 폴더·파일별 기능 |
| `youtube-video-drafts.md` | 경기 영상 약관·처리방침 문안과 2026-12-22 시행 순서 |
| `social_terms_release.py` | 카카오·구글 로그인 약관·처리방침·가입 동의 문안, 2026-12-29 시행일 문서 적용 스크립트 |
| `review-moderation-drafts.md`, `review_terms_release.py` | 평가 검수 문안·구현 기준, 2027-01-16 시행일 문서 적용 스크립트 |
| `social-login-plan.md` | 소셜 로그인(카카오·구글)과 운영자 계정 2차 인증(TOTP) 작업안·결정·준비물(2026-12-18 확정, Codex 2차 반영) |
| `personal-data-inventory.md` | 코드 기준 개인정보 처리 목록(무엇을 어느 표에 얼마나 보관하는지, 외부 업체에 무엇을 보내는지) — 처리방침의 근거 |

`docs/`에는 문서 파일만 두고 하위 폴더를 만들지 않는다(2026-11-28 사용자 결정, `legal/` 폴더 삭제). 사이트에 공개되는 이용약관·처리방침·동의 문구는 `frontend/content/legal/`에 있다. `docs/`는 Git에는 올리지만 배포 서버에는 올리지 않는다.
