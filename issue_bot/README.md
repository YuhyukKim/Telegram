# issue_bot — 텔레그램 심층 분석 Report

## 최초 설정 (1회)
1. `.env`(작업 폴더 공용)에 추가
   ```
   TG_API_ID=숫자
   TG_API_HASH=문자열
   ANTHROPIC_API_KEY=sk-ant-...
   ```
2. 패키지 설치: `pip install -r requirements.txt`
3. 로그인: `python issue.py login` → 전화번호(+8210...) 입력 → 텔레그램 앱으로 온 코드 입력(2단계 인증 비밀번호 있으면 입력)
   → `issue.session` 생성. **이 파일은 계정 로그인 상태와 같으므로 외부 공유 금지.**
4. 폴더 확인: `python issue.py folders` → "수집용"이 보이는지 확인
5. 시험 실행: `python issue.py run --dry` (발송 없이 화면 출력)

## 자동 실행 (07·10·13·16·19·22시)
관리자 권한 없이 명령 프롬프트에서:
```
schtasks /create /tn "EvenResearch_issue_bot" /tr "\"D:\1. Blog\2. 주식\2. 텔레채널 운영(Claude)\issue_bot\run_issue_bot.bat\"" /sc daily /st 07:00 /ri 180 /du 15:01 /f
```
- 로그: `logs\run.log`, 결과 원본: `data\*_raw.json`, 분석 결과: `data\*_report.json`
- 같은 시각 슬롯은 중복 발송하지 않음 (`sent.json`)

## 조정 (config.json)
- `folder`: 수집할 텔레그램 폴더 이름
- `weight_*`: 인기도 = 조회수×w + 공유×w + 리액션×w
- `top_posts`, `top_stocks`, `top_keywords`: 표시 개수
- `model_extract`(게시글별 추출, 저가 모델) / `model_summary`(요약·근거 작성)
