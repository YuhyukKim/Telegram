# Even Research 텔레그램 봇 (GitHub Actions)

PC가 꺼져 있어도 GitHub 서버에서 정해진 시각에 실행되어 @evenresearch 채널로 발송한다.

| 워크플로 | 내용 | 실행 시각 (KST) | 외부 연결 |
|---|---|---|---|
| `fear` | 한국 공포탐욕지수 | 월~금 16:37 계산 → 화~토 07:20 발송 | 한투 API(VKOSPI), Yahoo |
| `fear` | 미국 공포탐욕지수 | 화~토 10:37 (CNN·VIX 기준일 불일치 시 20분 후 재시도) | CNN, Yahoo |
| `night` | KOSPI200 야간선물 | 21:03 · 00:03 · 03:03 · 06:03(마감) | 한투 API |
| `nq` | 나스닥100 선물 | 월~금 08:30 · 11:30 · 14:30 · 17:30 · 20:30 · 23:30 | Yahoo |
| `52w` | 52주 신고가 (차트 + Company Brief) | 한국·일본 월~금 16:07 / 미국 월~금 07:07 (금요일분은 월요일) | Yahoo, 한투 API(한글명), Claude API(Haiku 5.5) |
| `close` | 미국·아시아 증시 마감시황 (텍스트) | 미국 화~토 06:40 / 아시아 월~금 16:20 (홍콩은 장중 → 17:30 종가로 수정) | 한투 API(KOSPI·KOSDAQ), Yahoo |
| `issue` | 텔레그램 이슈 리포트 | 매일 08:47 · 14:47 (09시·15시 회차) | Telethon(본인 계정), Claude API(Haiku 추출 + Sonnet 요약) |
| `apt` | 서울 아파트 신고가 (별도 채널, 텍스트 요약) | 자동 예약 꺼짐 — 수동 실행 또는 외부 스케줄러 호출 (하루 1건) | 국토부 실거래가 API(공공데이터포털) |

GitHub 예약 실행은 몇 분~수십 분 늦게 시작될 수 있다. 정각 대신 3·5·7분 등으로 시각을 비틀어 두었다.

## 처음 설정 (1회)

### 1. Secrets 등록
저장소 **Settings → Secrets and variables → Actions → Secrets → New repository secret**

| 이름 | 값 (PC 작업 폴더 기준) |
|---|---|
| `TELEGRAM_BOT_TOKEN` | `.env`의 같은 이름 값 |
| `TELEGRAM_CHAT_ID` | `.env`의 같은 이름 값 |
| `KIS_APP_KEY` | `kis_keys.txt`의 같은 이름 값 |
| `KIS_APP_SECRET` | `kis_keys.txt`의 같은 이름 값 |
| `TG_API_ID` | `.env`의 같은 이름 값 |
| `TG_API_HASH` | `.env`의 같은 이름 값 |
| `ANTHROPIC_API_KEY` | Claude Console에서 발급한 API 키 (52w Company Brief, issue 분석) |
| `TG_SESSION` | 아래 2번에서 만드는 문자열 (issue 전용) |
| `MOLIT_API_KEY` | 공공데이터포털 "국토교통부_아파트 매매 실거래가 상세 자료" 일반 인증키 (apt 전용) |
| `APT_CHAT_ID` | 신고가 전용 채널 ID — 공개 채널은 `@채널아이디`, 비공개는 `-100…` 숫자 (apt 전용, @Jayden88_bot을 관리자로 추가) |
| `APT_BOT_TOKEN` | 신고가 채널 전용 봇(@Jayden88_bot) 토큰 — BotFather 발급 (apt 전용, 없으면 기존 봇으로 발송) |

### 2. issue용 텔레그램 로그인 문자열 (TG_SESSION)
PC 작업 폴더에서 실행:
```
pip install telethon
python tools/new_tg_session.py
```
전화번호와 텔레그램 앱으로 온 코드를 넣으면 긴 문자열이 출력된다. 그 문자열을 `TG_SESSION` Secret에 붙여넣는다.
PC의 `issue.session`과는 별개의 새 로그인이라 서로 충돌하지 않는다. 텔레그램 앱 → 설정 → 기기에서 "EvenResearch GitHub Actions"로 보이며, 거기서 종료하면 즉시 무효화된다.

### 3. 테스트 (발송 없음)
**Actions 탭 → 워크플로 선택 → Run workflow** (**dry 체크** = 발송 없는 테스트, 체크 해제 = 실제 발송)
→ 로그에 캡션과 `DRY`가 찍히면 정상이다. 수동 실행으로 시험할 때 확인할 것:
- `night`: 한투 API가 해외(GitHub) 서버 접속을 허용하는지 (토큰 발급 실패 메시지 여부)
- `fear`: `CNN 수집 실패` 메시지 여부 (실패하면 저장소의 `inputs.json` 값으로 대체됨)
- `52w`: `브리프 토큰` 로그와 국문 3줄
- `issue`: 텔레그램 로그인과 수집 건수

### 4. 실발송 전환
1. PC 작업 스케줄러의 해당 작업을 끈다. 끄지 않으면 같은 글이 두 번 나간다.
2. **Settings → Secrets and variables → Actions → Variables → New repository variable**: `LIVE` = `true`

`LIVE`가 `true`가 아니면 예약 실행도 모두 `--dry`(발송 없음)로 돈다. 문제가 생기면 이 값만 `false`로 바꾸면 전체가 즉시 멈춘다.

## 운영 메모
- **중복 발송 방지 파일**: 발송 후 `sent.json`·`history.csv`·`52w_bot/runs/*/posts.json`을 봇이 자동 커밋한다. `state:`로 시작하는 커밋이 그것이다.
- **한투 토큰**: Actions 캐시에 보관해 하루 1회만 새로 발급받는다.
- **모델**: 52w 브리프는 저장소 변수 `BRIEF_MODEL`로 바꿀 수 있다 (기본 `claude-haiku-5-5`). issue는 `issue_bot/config.json`의 `model_extract`·`model_summary`를 쓴다.
- **비밀값 커밋 금지**: `.env`, `kis_keys.txt`, `*.session`, `.kis_token.json`은 `.gitignore`로 막혀 있다.
- **PC에서 그대로 실행 가능**: 코드는 `.env` 파일이 있으면 그것을, 없으면 환경변수를 읽는다.

## apt — 서울 아파트 신고가 (별도 채널)
- **판정**: 단지(aptSeq)+전용면적(㎡ 절사) 단위로, 새로 신고된 거래가 2006.01 이후 기존 거래 최고가를 초과하면 신고가. 기존 거래 3건 미만 단위·해제 거래·동일가는 제외 (`apt_bot/apt.py` 상단 `MIN_PRIOR`).
- **신규 신고분 판별**: API에 신고일이 없어, 최근 3개 계약월(25개 구)을 매일 다시 받아 전날까지 본 목록(`apt_bot/state/seen_*.csv`)과 비교한다.
- **기준 최고가**: `apt_bot/state/base.csv` (창 이전 달까지). 첫 실행에서 2006.01부터 자동 구축(약 6,300회 호출)하며, 일일 호출 한도에 걸리면 저장 후 다음 실행에서 이어간다. 구축이 끝난 실행은 현재 공개분을 기준선으로만 등록하고, 그다음 실행부터 발송한다.
- **수동 실행**: `mode=preview` + `to_me` 체크 → 최근 N일 계약분을 신규로 가정한 게시물을 개인 텔레그램으로 미리 받아 볼 수 있다(상태 변경 없음). `mode=probe`는 API 응답 필드 확인용.
- 저장소 변수 `LIVE=false`이면 예약 실행이 발송 없이 돈다.

## quick — 서울 대단지 급매 포착
- 리치고 평형별 최저 호가(전용 59·84㎡)가 저층 급매 기준 이하이면서, 국토부 최근 3개 계약월 중개거래 평균보다 10% 이상 낮고 최저 실거래가보다도 낮으면 포착한다(거래 3건 미만은 추정 시세 −12%). 한 번 알린 평형은 호가가 더 내릴 때만 다시 알린다.
- 자동 예약 없음. 신고가(apt)와 같은 채널·봇(`APT_CHAT_ID`·`APT_BOT_TOKEN`)으로 발송하고, 포착이 없으면 보내지 않는다. `mode=test`(상위 20곳) → `mode=full`(1,000세대 이상, `quick_bot/targets.csv`).
- 광고 문구, 최저가 매물의 동·층은 리치고가 제공하지 않는다.
