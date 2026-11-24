#!/usr/bin/env bash
# 개인 텔레그램으로 알림 전송 (채널에는 올라가지 않음). 사용: scripts/alert.sh "메시지"
# 필요 env: TELEGRAM_BOT_TOKEN, ALERT_CHAT_ID (없으면 조용히 종료)
[ -n "${ALERT_CHAT_ID:-}" ] && [ -n "${TELEGRAM_BOT_TOKEN:-}" ] || { echo "알림 설정 없음(ALERT_CHAT_ID)"; exit 0; }
curl -s -m 20 "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
  --data-urlencode "chat_id=${ALERT_CHAT_ID}" --data-urlencode "text=$1" \
  --data-urlencode "disable_web_page_preview=true" | head -c 200; echo
