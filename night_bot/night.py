"""Even Research — KOSPI200 야간선물 업데이트 (한국투자증권 Open API)
사용법
  python3 night.py probe          # 키 확인 + 최근월물 코드 탐색 + 응답 필드 덤프 (최초 1회)
  python3 night.py build          # 현재가·분봉 수집 → 차트 PNG + 캡션 → out/latest.json
  python3 night.py send [--dry]   # 텔레그램 sendPhoto (같은 슬롯 중복 발송 안 함)
.env(상위 폴더): KIS_APP_KEY, KIS_APP_SECRET, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
야간장: 18:00 ~ 익일 06:00 KST. 등락 기준 = 당일 정규장 종가(KIS 전일대비 필드).
"""
import sys, os, json, time, string, datetime as dt
from zoneinfo import ZoneInfo
import requests

BASE = os.path.dirname(os.path.abspath(__file__))
OUT, TOK, CFG, SENT = [os.path.join(BASE, x) for x in ('out', '.kis_token.json', 'config.json', 'sent.json')]
HOST = 'https://openapi.koreainvestment.com:9443'
KST = ZoneInfo('Asia/Seoul')
NIGHT_MKT = 'CM'          # KIS 시장구분: F 지수선물(주간), CM 야간선물


def env():
    """작업 폴더 .env(로컬 PC) + 환경변수(GitHub Actions Secrets). 환경변수가 우선."""
    d = {}
    for fn in ('.env', 'kis_keys.txt'):
        p = os.path.join(BASE, '..', fn)
        if os.path.exists(p):
            for l in open(p, encoding='utf-8-sig'):
                if '=' in l and not l.lstrip().startswith('#'):
                    k, v = l.strip().split('=', 1)
                    if v.strip(): d[k.strip()] = v.strip()
    d.update({k: v for k, v in os.environ.items() if v})
    return d


E = env()


def token():
    if os.path.exists(TOK):
        t = json.load(open(TOK))
        if t['exp'] > time.time() + 600:
            return t['tok']
    for i in range(4):                            # 발급 제한(1분당 1회, EGW00133) → 최대 3회 대기 후 재시도
        r = requests.post(f'{HOST}/oauth2/tokenP', json={'grant_type': 'client_credentials', 'appkey': E['KIS_APP_KEY'],
                          'appsecret': E['KIS_APP_SECRET']}, timeout=20).json()
        if r.get('error_code') != 'EGW00133' or i == 3:
            break
        print('토큰 발급 대기(1분당 1회 제한) → 65초 후 재시도'); time.sleep(65)
    if 'access_token' not in r:
        sys.exit(f"토큰 발급 실패: {r.get('error_code')} {r.get('error_description')}")
    json.dump({'tok': r['access_token'], 'exp': time.time() + int(r.get('expires_in', 86400))}, open(TOK, 'w'))
    return r['access_token']


def get(path, tr, params):
    h = {'authorization': f'Bearer {token()}', 'appkey': E['KIS_APP_KEY'], 'appsecret': E['KIS_APP_SECRET'],
         'tr_id': tr, 'custtype': 'P', 'content-type': 'application/json; charset=utf-8'}
    for _ in range(3):
        r = requests.get(HOST + path, headers=h, params=params, timeout=20).json()
        if r.get('msg_cd') == 'EGW00201':        # 초당 호출 제한
            time.sleep(1.1); continue
        return r
    return r


def price(mkt, code):
    return get('/uapi/domestic-futureoption/v1/quotations/inquire-price', 'FHMIF10000000',
               {'FID_COND_MRKT_DIV_CODE': mkt, 'FID_INPUT_ISCD': code})


def minutes(mkt, code, date, hhmmss, unit='60'):
    return get('/uapi/domestic-futureoption/v1/quotations/inquire-time-fuopchartprice', 'FHKIF03020200',
               {'FID_COND_MRKT_DIV_CODE': mkt, 'FID_INPUT_ISCD': code, 'FID_HOUR_CLS_CODE': unit,
                'FID_PW_DATA_INCU_YN': 'Y', 'FID_FAKE_TICK_INCU_YN': 'N',
                'FID_INPUT_DATE_1': date, 'FID_INPUT_HOUR_1': hhmmss})


def num(d, *keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, ''):
            try: return float(v)
            except ValueError: pass
    return None


def candidates():
    now = dt.datetime.now(KST)
    yy = []
    for m in (3, 6, 9, 12):                       # 분기 결제월, 가까운 순
        y = now.year if (m > now.month or (m == now.month and now.day <= 14)) else now.year + 1
        yy.append((y, m))
    yy = sorted(set(yy))[:2]
    out = []
    for y, m in yy:                               # 단축코드 101 + 연도문자 + 월 (연도문자는 probe로 실제 확인)
        out += [f'101{c}{m:02d}' for c in string.ascii_uppercase]
    return out


def probe():
    print('토큰', '정상' if token() else '실패')
    code, nm = front_code(); print('최근월물', code, nm)
    q = price(NIGHT_MKT, code).get('output1') or {}
    print('야간 현재가', q.get('futs_prpr'), q.get('futs_prdy_vrss'), q.get('futs_prdy_ctrt'))
    now = dt.datetime.now(KST)
    print('직전 야간장 분봉', len(collect(code, session_start(now), now)), '건')
    json.dump({'code': code, 'probed': now.isoformat()}, open(CFG, 'w'))


def session_start(now):
    """현재(또는 직전) 야간장 시작 시각."""
    s = now.replace(hour=18, minute=0, second=0, microsecond=0)
    return s if now >= s else s - dt.timedelta(days=1)


def collect(code, start, now):
    """KIS 야간 분봉: 영업일자 = 야간장 시작일, 시각 = 18:00~30:00(익일 06:00) 표기."""
    d = start.strftime('%Y%m%d')
    off = min(now - start, dt.timedelta(hours=12))
    h = 18 * 3600 + int(off.total_seconds())
    q = f"{h // 3600:02d}{h % 3600 // 60:02d}00"
    pts = {}
    for _ in range(12):                           # 1회 102건, 12시간 1분봉 ≈ 720건
        rows = minutes(NIGHT_MKT, code, d, q).get('output2') or []
        mine = [x for x in rows if x.get('stck_bsop_date') == d and x.get('stck_cntg_hour', '') >= '180000']
        for x in mine:
            hh = x['stck_cntg_hour']; p = num(x, 'futs_prpr')
            if p is None: continue
            pts[start + dt.timedelta(hours=int(hh[:2]) - 18, minutes=int(hh[2:4]))] = p
        if len(mine) < len(rows) or not mine: break
        last = min(x['stck_cntg_hour'] for x in mine)
        if last <= '180000': break
        t = int(last[:2]) * 60 + int(last[2:4]) - 1
        q = f"{t // 60:02d}{t % 60:02d}00"
        time.sleep(0.06)
    return sorted(pts.items())


def front_codes():
    """시세판 월물 목록(가까운 순)."""
    r = get('/uapi/domestic-futureoption/v1/quotations/display-board-futures', 'FHPIF05030200',
            {'FID_COND_MRKT_DIV_CODE': 'F', 'FID_COND_SCR_DIV_CODE': '20503', 'FID_COND_MRKT_CLS_CODE': ''})
    rows = [x for x in (r.get('output') or []) if x.get('futs_shrn_iscd')]
    if not rows:
        sys.exit('선물 시세판 조회 실패: ' + str(r.get('msg1')))
    return [(x['futs_shrn_iscd'], x.get('hts_kor_isnm')) for x in rows]


def front_code():
    return front_codes()[0]


def build():
    now = dt.datetime.now(KST)
    start = session_start(now)
    if start.weekday() >= 5:
        print('NO_SESSION 주말 — 야간장 없음'); return
    # 만기일(분기 둘째 목요일) 야간장에는 만기 월물이 거래되지 않아 시세가 빈 값({})으로 온다 → 다음 월물로 넘어감
    for code, nm in front_codes()[:2]:
        q = price(NIGHT_MKT, code).get('output1') or {}
        if num(q, 'futs_prpr') is not None:
            break
        print(f'{code} {nm} 야간 현재가 없음 → 다음 월물 시도')
    px, chg, pct = num(q, 'futs_prpr'), num(q, 'futs_prdy_vrss'), num(q, 'futs_prdy_ctrt')
    if px is None:
        sys.exit('야간 현재가 없음: ' + json.dumps(q, ensure_ascii=False)[:300])
    base = px - chg if chg is not None else None
    pts = collect(code, start, now)
    if not pts:
        print('NO_SESSION 야간 체결 데이터 없음(휴장 추정)'); return
    hi = num(q, 'futs_hgpr') or max([p for _, p in pts] + [px])     # 고·저가는 KIS 체결 기준값 우선
    lo = num(q, 'futs_lwpr') or min([p for _, p in pts] + [px])
    closed = now >= start + dt.timedelta(hours=12)
    stamp = (start + dt.timedelta(hours=12)) if closed else now
    draw(pts, px, chg, pct, base, start, os.path.join(OUT, 'night.png'), stamp, closed, nm or '')
    sgn = lambda v: '▲' if v > 0 else '▼' if v < 0 else '–'
    cap = '\n'.join([
        f"🌙 <b>KOSPI200 야간선물</b> | {stamp:%m/%d %H:%M} {'마감' if closed else '기준'}", '',
        f"<b>{px:,.2f}  {sgn(chg)} {abs(chg):.2f} ({pct:+.2f}%)</b>",
        f"정규장 종가 {base:,.2f} · 야간 고가 {hi:,.2f} · 저가 {lo:,.2f}" if base else f"야간 고가 {hi:,.2f} · 저가 {lo:,.2f}",
        '', 'Telegram: https://t.me/evenresearch', '',
        '#야간선물 #KOSPI200'])
    slot = f"{start:%Y%m%d}-{'close' if closed else (os.environ.get('SLOT_HOUR') or now.strftime('%H'))}"
    json.dump({'slot': slot, 'image': 'out/night.png', 'caption': cap, 'n_points': len(pts)},
              open(os.path.join(OUT, 'latest.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    print(cap); print('SLOT', slot, 'POINTS', len(pts))


def draw(pts, px, chg, pct, base, start, path, stamp=None, closed=False, nm='', title='KOSPI200 야간선물',
         sub=None, base_label='정규장 종가', source='자료: 한국투자증권 Open API  ·  야간장 18:00~06:00 (KST)', yfmt='%.1f',
         span_h=12, tick_h=2):
    import matplotlib; matplotlib.use('Agg')
    import matplotlib.pyplot as plt, matplotlib.dates as mdates, numpy as np
    from matplotlib import font_manager as fm
    for fp in ('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'):
        if os.path.exists(fp): fm.fontManager.addfont(fp)
    plt.rcParams['font.family'] = 'Noto Sans CJK JP' if any(f.name == 'Noto Sans CJK JP' for f in fm.fontManager.ttflist) else 'sans-serif'
    os.makedirs(OUT, exist_ok=True)
    BG, GRID, SUB, TXT = '#0E1117', '#232833', '#7D8590', '#E6EDF3'
    up = (chg or 0) >= 0
    C = '#FF5A5F' if up else '#4C8DFF'                         # 국내 관례: 상승 빨강, 하락 파랑
    f = plt.figure(figsize=(7.2, 8.0), dpi=150, facecolor=BG)
    ax = f.add_axes([.06, .115, .765, .575], facecolor=BG)
    t = [x for x, _ in pts]; y = np.array([p for _, p in pts]) if pts else np.array([px])
    ys = list(y) + [px] + ([base] if base else [])
    lo_, hi_ = min(ys), max(ys); pad = max((hi_ - lo_) * .14, px * .002)
    ax.set_ylim(lo_ - pad, hi_ + pad); ax.set_xlim(start, start + dt.timedelta(hours=span_h))
    if pts:
        ax.fill_between(t, y, lo_ - pad, color=C, alpha=.10, lw=0)
        ax.fill_between(t, y, lo_ - pad, where=None, color=C, alpha=.06, lw=0, interpolate=True)
        ax.plot(t, y, color=C, lw=2.0, solid_capstyle='round')
        ax.scatter([t[-1]], [y[-1]], s=160, color=C, alpha=.25, zorder=5, lw=0)
        ax.scatter([t[-1]], [y[-1]], s=28, color=C, zorder=6, lw=0)
        i_h, i_l = int(np.argmax(y)), int(np.argmin(y))
        for i, va, dy in ((i_h, 'bottom', 6), (i_l, 'top', -6)):
            fr = (t[i] - start) / dt.timedelta(hours=span_h)        # 가장자리면 정렬 바꿔 잘림 방지
            ha = 'left' if fr < .06 else 'right' if fr > .94 else 'center'
            ax.annotate(f"{y[i]:,.2f}", (t[i], y[i]), xytext=(0, dy), textcoords='offset points',
                        ha=ha, va=va, color=SUB, fontsize=9)
    if base:
        ax.axhline(base, color=SUB, lw=1, ls=(0, (2, 3)))
    ax.yaxis.tick_right(); ax.yaxis.set_label_position('right')
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: format(v, yfmt.replace('%', '')) if '%' not in yfmt else yfmt % v))
    ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(6))
    ax.set_xticks([start + dt.timedelta(hours=h) for h in range(0, span_h + 1, tick_h)])
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M', tz=KST))
    ax.grid(axis='y', color=GRID, lw=.9); ax.grid(axis='x', visible=False)
    ax.tick_params(colors=SUB, labelsize=10, length=0, pad=6)
    for k, sp in ax.spines.items(): sp.set_visible(k == 'bottom'); sp.set_color(GRID)
    # 현재가 라벨(우측 축)
    ax.annotate(f' {px:,.2f} ', xy=(1, px), xycoords=('axes fraction', 'data'), xytext=(6, 0),
                textcoords='offset points', ha='left', va='center', color='white', fontsize=10, weight='bold',
                bbox=dict(boxstyle='round,pad=0.3', fc=C, ec='none'), zorder=7)
    # 헤더
    st = stamp or dt.datetime.now(KST)
    f.text(.06, .935, title, color=TXT, fontsize=19, weight='bold', va='center')
    f.text(.06, .895, sub if sub else f"{nm.replace('F ', '')[:4]}년 {int(nm.replace('F ', '')[4:6])}월물  ·  {st:%m/%d %H:%M} {'마감' if closed else '기준'}"
           if nm else f"{st:%m/%d %H:%M} {'마감' if closed else '기준'}", color=SUB, fontsize=10.5, va='center')
    f.text(.06, .81, f'{px:,.2f}', color=TXT, fontsize=36, weight='bold', va='center')
    arrow = '▲' if chg > 0 else '▼' if chg < 0 else '–'
    f.text(.06, .755, f'{arrow} {abs(chg):.2f}  ({pct:+.2f}%)', color=C, fontsize=15, weight='bold', va='center')
    if base: f.text(.06, .718, f'{base_label} {base:,.2f} 대비', color=SUB, fontsize=9.5, va='center')
    # 푸터
    f.add_artist(plt.Line2D([.06, .94], [.055, .055], color=GRID, lw=.8, transform=f.transFigure))
    f.text(.06, .03, source, color=SUB, fontsize=8.5, va='center')
    f.text(.94, .03, 'Even Research', color=TXT, fontsize=9.5, weight='bold', ha='right', va='center')
    f.savefig(path, facecolor=BG); plt.close(f)


def send(dry=False):
    P = json.load(open(os.path.join(OUT, 'latest.json'), encoding='utf-8'))
    S = json.load(open(SENT)) if os.path.exists(SENT) else {}
    if P['slot'] in S:
        print('SKIP 이미 발송한 슬롯', P['slot']); return
    if dry:
        print('DRY', P['slot']); return
    with open(os.path.join(BASE, P['image']), 'rb') as fp:
        r = requests.post(f"https://api.telegram.org/bot{E['TELEGRAM_BOT_TOKEN']}/sendPhoto",
                          data={'chat_id': E['TELEGRAM_CHAT_ID'], 'caption': P['caption'], 'parse_mode': 'HTML'},
                          files={'photo': fp}, timeout=60).json()
    print('ok', r.get('ok'), r.get('description', ''), r.get('result', {}).get('message_id'))
    if r.get('ok'):
        S[P['slot']] = r['result']['message_id']; json.dump(S, open(SENT, 'w'), indent=1)


if __name__ == '__main__':
    if 'KIS_APP_KEY' not in E and sys.argv[1] != 'send':
        sys.exit('NO_KEY .env에 KIS_APP_KEY/KIS_APP_SECRET 없음')
    {'probe': probe, 'build': build, 'send': lambda: send('--dry' in sys.argv)}[sys.argv[1]]()
