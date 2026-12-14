#!/usr/bin/env python3
"""예약이 아예 시작되지 않았거나 허용 시간 안에 성공하지 못한 슬롯을 찾아 알린다.
각 워크플로의 첫 번째 분(예: '3,13,23'의 3분)을 기준 슬롯으로 보고, 40~75분 전 슬롯만 점검(슬롯당 1회 알림)."""
import os, re, sys, json, subprocess, datetime as dt
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.dirname(__file__))
from slot_guard import _field

WF = {'night': ('night.yml', 90), 'nq': ('nq.yml', 90), 'fear': ('fear.yml', 180), '52w': ('52w.yml', 240), 'issue': ('issue.yml', 120), 'close': ('close.yml', 120)}
NOW = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
KST = ZoneInfo('Asia/Seoul')


def slots(yml):
    out = []
    for cron in re.findall(r"cron:\s*'([^']+)'", open(f'.github/workflows/{yml}', encoding='utf-8').read()):
        mi, hr, dom, mon, dow = cron.split()
        m0 = min(_field(mi, 0, 59)); H = _field(hr, 0, 23)
        W = {x % 7 for x in _field(dow, 0, 7)}
        for back in range(40, 76):
            t = NOW - dt.timedelta(minutes=back)
            if t.minute == m0 and t.hour in H and (t.isoweekday() % 7) in W and t.day in _field(dom, 1, 31) and t.month in _field(mon, 1, 12):
                out.append(t)
    return out


def runs(yml):
    r = subprocess.run(['gh', 'run', 'list', '--workflow', yml, '--limit', '40', '--json', 'createdAt,conclusion,event,status'],
                       capture_output=True, text=True)
    return json.loads(r.stdout or '[]')


def main():
    if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'PAUSED')):
        print('⏸ 전체 일시중지 상태 → 점검 안 함'); return
    if '--test' in sys.argv:
        print('TEST 알림'); alert('✅ 알림 테스트 — 이 메시지가 보이면 실패·누락 알림이 정상 작동합니다.'); return
    miss = []
    for name, (yml, late) in WF.items():
        rs = [(dt.datetime.fromisoformat(x['createdAt'].replace('Z', '+00:00')), x) for x in runs(yml)]
        for f in slots(yml):
            ok = any(f - dt.timedelta(minutes=2) <= c <= f + dt.timedelta(minutes=late) and x['conclusion'] == 'success'
                     or (f - dt.timedelta(minutes=2) <= c and x['status'] in ('in_progress', 'queued', 'pending'))
                     for c, x in rs)
            print(name, f.astimezone(KST).strftime('%m/%d %H:%M'), 'OK' if ok else 'MISSING')
            if not ok:
                miss.append(f'{name} {f.astimezone(KST):%m/%d %H:%M} KST')
    if miss:
        alert('⚠️ 예약 누락 의심\n' + '\n'.join(miss) + '\nActions에서 Run workflow로 직접 실행해 주세요.')


def alert(msg):
    subprocess.run([os.path.join(os.path.dirname(__file__), 'alert.sh'), msg])


main()
