#!/usr/bin/env python3
"""예약 실행 지각 검사 + 슬롯 식별.
GitHub cron은 지연·누락이 잦아 같은 슬롯을 10분 간격으로 중복 등록한다.
이 스크립트는 이번 실행의 cron(SCHEDULE)에서 '직전 예정 시각'을 구해
  - 허용 지각(--max-late 분)을 넘겼으면 skip=true (오래된 슬롯을 뒤늦게 올리지 않음)
  - 슬롯 시각(KST)을 slot_hour / slot_stamp 로 출력 → 중복 발송 판정 키가 실행 시각이 아닌 예정 시각 기준이 됨
수동 실행(SCHEDULE 비어 있음)은 항상 통과."""
import os, sys, datetime as dt
from zoneinfo import ZoneInfo


def _field(spec, lo, hi):
    out = set()
    for part in spec.split(','):
        step = 1
        if '/' in part:
            part, s = part.split('/'); step = int(s)
        if part == '*':
            a, b = lo, hi
        elif '-' in part:
            a, b = map(int, part.split('-'))
        else:
            a = int(part); b = hi if step > 1 else a
        out |= set(range(a, b + 1, step))
    return out


def prev_fire(cron, now):
    mi, hr, dom, mon, dow = cron.split()
    M, H = _field(mi, 0, 59), _field(hr, 0, 23)
    D, N = _field(dom, 1, 31), _field(mon, 1, 12)
    W = {x % 7 for x in _field(dow, 0, 7)}
    t = now.replace(second=0, microsecond=0)
    for _ in range(9 * 1440):
        if (t.minute in M and t.hour in H and t.day in D and t.month in N and (t.isoweekday() % 7) in W):
            return t
        t -= dt.timedelta(minutes=1)
    return None


def main():
    max_late = int(sys.argv[sys.argv.index('--max-late') + 1]) if '--max-late' in sys.argv else 120
    cron = os.environ.get('SCHEDULE', '').strip()
    now = dt.datetime.now(dt.timezone.utc)
    out = dict(skip='false', late='0', slot_hour='', slot_stamp='')
    if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'PAUSED')) and os.environ.get('MANUAL') != 'true':
        print('⏸ 자동 예약 일시중지 상태(scripts/PAUSED) → 실행하지 않음 (수동 실행은 manual 체크)')
        out['skip'] = 'true'
        gh = os.environ.get('GITHUB_OUTPUT')
        if gh:
            with open(gh, 'a') as fp:
                for k, v in out.items():
                    fp.write(f'{k}={v}\n')
        return
    if cron:
        f = prev_fire(cron, now)
        if f:
            late = int((now - f).total_seconds() // 60)
            k = f.astimezone(ZoneInfo('Asia/Seoul'))
            out.update(late=str(late), slot_hour=f'{k:%H}', slot_stamp=f'{k:%Y%m%d_%H}',
                       skip='true' if late > max_late else 'false')
            print(f'cron "{cron}" 직전 예정 {k:%m/%d %H:%M} KST, 지각 {late}분 (허용 {max_late}분) → {"SKIP" if out["skip"] == "true" else "실행"}')
    else:
        print('수동 실행 → 통과')
    gh = os.environ.get('GITHUB_OUTPUT')
    if gh:
        with open(gh, 'a') as fp:
            for k, v in out.items():
                fp.write(f'{k}={v}\n')


if __name__ == '__main__':
    main()
