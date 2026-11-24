#!/usr/bin/env bash
# 중복 발송 방지용 상태 파일(sent.json 등)만 커밋·푸시. 다른 워크플로·병렬 실행과 겹쳐 충돌하면 내용을 병합해 재시도.
#  - *.json(딕셔너리): 양쪽 키를 합침(같은 키는 내 값 우선)
#  - *.csv: 첫 열(날짜) 기준으로 합침(같은 날짜는 빈 칸을 상대 값으로 채움)
set -euo pipefail
git config user.name "even-research-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -- "$@" 2>/dev/null || true
if git diff --cached --quiet; then echo "상태 변경 없음"; exit 0; fi
git commit -q -m "state: ${GITHUB_WORKFLOW} $(TZ=Asia/Seoul date '+%Y-%m-%d %H:%M') KST"
REF="${GITHUB_REF_NAME}"
for i in 1 2 3 4 5; do
  git fetch -q origin "$REF"
  if ! git rebase -q "origin/$REF" 2>/dev/null; then
    # 충돌: 파일별로 병합(ours=origin 쪽, theirs=내 커밋) 후 계속
    for f in $(git diff --name-only --diff-filter=U); do
      git show ":2:$f" > /tmp/m_theirs_origin 2>/dev/null || : > /tmp/m_theirs_origin
      git show ":3:$f" > /tmp/m_mine 2>/dev/null || : > /tmp/m_mine
      python3 - "$f" <<'PY'
import sys, json, csv, io
f = sys.argv[1]
a, b = open('/tmp/m_theirs_origin', encoding='utf-8').read(), open('/tmp/m_mine', encoding='utf-8').read()
if f.endswith('.json'):
    try:
        da, db = json.loads(a or '{}'), json.loads(b or '{}')
    except Exception:
        da, db = {}, {}
    if isinstance(da, dict) and isinstance(db, dict):
        da.update(db); out = json.dumps(da, indent=1, ensure_ascii=False)
    else:
        out = b or a
elif f.endswith('.csv'):
    ra, rb = list(csv.reader(io.StringIO(a))), list(csv.reader(io.StringIO(b)))
    head = ra[0] if ra else rb[0]
    rows = {}
    for r in ra[1:] + rb[1:]:
        if not r: continue
        cur = rows.setdefault(r[0], [''] * len(head))
        for k, v in enumerate(r[:len(head)]):
            if v != '': cur[k] = v
    buf = io.StringIO(); w = csv.writer(buf, lineterminator='\n'); w.writerow(head)
    for k in sorted(rows): w.writerow(rows[k])
    out = buf.getvalue()
else:
    out = b or a
open(f, 'w', encoding='utf-8').write(out)
PY
      git add -- "$f"
    done
    GIT_EDITOR=true git rebase --continue >/dev/null 2>&1 || { git rebase --abort 2>/dev/null || true; sleep $((i * 3)); continue; }
  fi
  git push -q origin "HEAD:$REF" && { echo "상태 커밋 완료"; exit 0; }
  sleep $((i * 3))
done
echo "상태 커밋 실패" >&2; exit 1
