#!/usr/bin/env bash
# 중복 발송 방지용 상태 파일(sent.json 등)만 커밋·푸시. 다른 워크플로와 동시에 끝나도 재시도로 흡수.
set -euo pipefail
git config user.name "even-research-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -- "$@" 2>/dev/null || true
if git diff --cached --quiet; then echo "상태 변경 없음"; exit 0; fi
git commit -q -m "state: ${GITHUB_WORKFLOW} $(TZ=Asia/Seoul date '+%Y-%m-%d %H:%M') KST"
for i in 1 2 3 4 5; do
  git pull -q --rebase origin "${GITHUB_REF_NAME}" && git push -q origin "HEAD:${GITHUB_REF_NAME}" && { echo "상태 커밋 완료"; exit 0; }
  sleep $((i * 3))
done
echo "상태 커밋 실패" >&2; exit 1
