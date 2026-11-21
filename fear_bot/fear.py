"""Even Research — 한·미 공포탐욕지수 아침 브리핑 (게이지 이미지)
사용법
  1) VKOSPI는 한투 API, CNN F&G는 cnn_fetch()가 자동 수집 (실패 시 inputs.json 사용)
  2) python3 fear.py build   # 한국 지수 계산 + VIX 수집 + 게이지 이미지·캡션 → out/
  3) python3 fear.py send    # 텔레그램 채널 sendPhoto (같은 기준일 중복 발송 안 함)
한국 공포탐욕지수(Even Research 산출, 0~100)
  시장 모멘텀 25%  코스피 / 125일 이동평균 괴리율의 3년 백분위
  주가 강도   25%  52주 신고가 3% 이내 종목 / (신고가 근접 + 신저가 근접)  [코스피+코스닥 전종목]
  시장 폭     25%  상승 종목 비중, 50% 중립 기준 1.5배 확대
  변동성      15%  코스피 20일 실현변동성 / 30일 평균 (높을수록 공포)
  안전자산    10%  원/달러 / 20일 평균 괴리율의 3년 백분위 (원화 약세일수록 공포)
"""
import sys, os, json, time, datetime as dt
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
HIST, SENT, OUT = [os.path.join(BASE, x) for x in ('history.csv', 'sent.json', 'out')]
KST, ET = ZoneInfo('Asia/Seoul'), ZoneInfo('America/New_York')
WD = '월화수목금토일'
THEME = 'light'          # 게이지 테마: 'light' | 'dark'
W = dict(momentum=.25, strength=.25, breadth=.25, volatility=.15, safehaven=.10)
NAME = dict(momentum='모멘텀', strength='주가강도', breadth='시장폭', volatility='변동성', safehaven='안전자산')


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


def zone(s):
    return '극단적 공포' if s < 25 else '공포' if s < 45 else '중립' if s <= 55 else '탐욕' if s <= 75 else '극단적 탐욕'


def zone_en(s):
    return 'Extreme Fear' if s < 25 else 'Fear' if s < 45 else 'Neutral' if s <= 55 else 'Greed' if s <= 75 else 'Extreme Greed'


def close(t, period):
    import yfinance as yf
    h = yf.Ticker(t).history(period=period)['Close'].dropna()
    h.index = h.index.tz_localize(None).normalize()
    return h


def pctl(s, x):
    return float((s.dropna() <= x).mean() * 100)


def korea():
    import yfinance as yf
    from yfinance import EquityQuery as Q
    k = close('^KS11', '4y')
    gap = k / k.rolling(125).mean() - 1
    momentum = pctl(gap.iloc[-756:], gap.iloc[-1])
    rv = np.log(k).diff().rolling(20).std() * np.sqrt(252)
    volatility = float(np.clip(50 - (rv.iloc[-1] / rv.iloc[-30:].mean() - 1) * 100, 0, 100))
    fx = close('KRW=X', '4y')
    fgap = fx / fx.rolling(20).mean() - 1
    safehaven = 100 - pctl(fgap.iloc[-756:], fgap.iloc[-1])
    q = Q('and', [Q('eq', ['region', 'kr']), Q('is-in', ['exchange', 'KSC', 'KOE'])])
    rows, off = [], 0
    while True:
        r = yf.screen(q, offset=off, size=250, sortField='intradaymarketcap', sortAsc=False)
        qs = r.get('quotes', []); rows += qs; off += len(qs)
        if not qs or off >= r.get('total', 0):
            break
        time.sleep(0.3)
    up = sum((z.get('regularMarketChangePercent') or 0) > 0 for z in rows)
    dn = sum((z.get('regularMarketChangePercent') or 0) < 0 for z in rows)
    ok = [z for z in rows if z.get('regularMarketPrice') and z.get('fiftyTwoWeekHigh') and z.get('fiftyTwoWeekLow')]
    hi = sum(z['regularMarketPrice'] >= .97 * z['fiftyTwoWeekHigh'] for z in ok)
    lo = sum(z['regularMarketPrice'] <= 1.03 * z['fiftyTwoWeekLow'] for z in ok)
    strength = hi / (hi + lo) * 100 if hi + lo else 50.0
    breadth = float(np.clip(50 + (up / (up + dn) - .5) * 150, 0, 100)) if up + dn else 50.0
    comp = dict(momentum=momentum, strength=strength, breadth=breadth, volatility=volatility, safehaven=safehaven)
    score = sum(comp[c] * W[c] for c in W)
    return dict(score=score, comp=comp, date=k.index[-1].date().isoformat(), kospi=float(k.iloc[-1]),
                raw=dict(up=up, dn=dn, hi=hi, lo=lo, n=len(rows)))


def vix():
    h = close('^VIX', '5d')
    return dict(close=float(h.iloc[-1]), prev=float(h.iloc[-2]), date=h.index[-1].date().isoformat())


def upsert(df, d, col, v):
    d = pd.Timestamp(d)
    if (df['date'] == d).any():
        df.loc[df['date'] == d, col] = v
    else:
        df = pd.concat([df.dropna(axis=1, how='all'), pd.DataFrame([{'date': d, col: v}])], ignore_index=True)
    return df


def lookup(df, col, date, days):
    t = pd.Timestamp(date) - pd.Timedelta(days=days)
    s = df[(df['date'] <= t) if days else (df['date'] < pd.Timestamp(date))][['date', col]].dropna()
    if s.empty or (days and (t - s['date'].iloc[-1]).days > 4):
        return None
    return float(s[col].iloc[-1])


# ---------------- 게이지 ----------------
SEG = [(0, 25), (25, 45), (45, 55), (55, 75), (75, 100)]
SEG_LB = ['Extreme\nFear', 'Fear', 'Neutral', 'Greed', 'Extreme\nGreed']
ACT = ['#E5484D', '#F28C5B', '#B9BBC0', '#7CC47F', '#2E9E5B']


def gauge(ax, score, title, sub, foot, minimal=False):
    from matplotlib.patches import Wedge, Polygon, Circle
    ax.set_xlim(-1.25, 1.25); ax.set_ylim(-.56 if minimal else -1.0, 1.35); ax.set_aspect('equal'); ax.axis('off')
    a = lambda v: np.radians(180 - v * 1.8)
    for i, (s0, s1) in enumerate(SEG):
        on = s0 <= score < s1 or (i == 4 and score >= 100)
        ax.add_patch(Wedge((0, 0), 1.0, 180 - s1 * 1.8 + .9, 180 - s0 * 1.8 - .9, width=.34,
                           fc=ACT[i] if on else '#E8E8E8', ec='none'))
        m = a((s0 + s1) / 2)
        ax.text(.83 * np.cos(m), .83 * np.sin(m), SEG_LB[i], ha='center', va='center', fontsize=9.5, weight='bold',
                color='white' if on and i != 2 else '#444', rotation=np.degrees(m) - 90, linespacing=.9)
    for v in (0, 25, 50, 75, 100):
        m = a(v)
        ax.text(.56 * np.cos(m), .56 * np.sin(m), str(v), ha='center', va='center', fontsize=9, color='#999')
    m = a(score); p = np.array([np.cos(m), np.sin(m)]); n = np.array([-p[1], p[0]])
    ax.add_patch(Polygon([p * .92, n * .045, -n * .045], fc='#222', ec='none', zorder=5))
    ax.add_patch(Circle((0, 0), .07, fc='#333', zorder=6))
    ax.text(0, 1.25, title, ha='center', va='center', fontsize=17, weight='bold', color='#333')
    ax.text(0, -.33, f"{score:.0f}", ha='center', va='center', fontsize=46, weight='bold', color='#222')
    if minimal: return
    ax.text(0, -.6, f"{zone(score)}  {zone_en(score)}", ha='center', va='center', fontsize=12.5, weight='bold',
            color=ACT[[i for i, (s0, s1) in enumerate(SEG) if s0 <= min(score, 99.9) < s1][0]])
    ax.text(0, -.77, sub, ha='center', va='center', fontsize=10, color='#666')
    ax.text(0, -.92, foot, ha='center', va='center', fontsize=9, color='#2AA198')


def draw(kr, us, path, today):
    import matplotlib; matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as fm
    for fp in ('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'):
        if os.path.exists(fp): fm.fontManager.addfont(fp)
    fams = {f.name for f in fm.fontManager.ttflist}
    plt.rcParams['font.family'] = next((n for n in ('Noto Sans CJK KR', 'Noto Sans CJK JP', 'Malgun Gothic') if n in fams), 'sans-serif')
    f, (a1, a2) = plt.subplots(1, 2, figsize=(12, 6.2), dpi=150)
    f.patch.set_facecolor('white')
    gauge(a1, kr['score'], 'Korea Fear & Greed Index', kr['sub'], kr['foot'])
    gauge(a2, us['score'], 'US Fear & Greed Index', us['sub'], us['foot'])
    f.text(.5, .955, f"한·미 공포탐욕지수  |  {today.year}.{today.month:02d}.{today.day:02d}({WD[today.weekday()]})",
           ha='center', fontsize=13, color='#555')
    f.text(.985, .02, 'Even Research', ha='right', fontsize=9, color='#AAA')
    f.text(.015, .02, '한국: Even Research 산출(모멘텀·주가강도·시장폭·변동성·안전자산)  ·  미국: CNN Business',
           ha='left', fontsize=8, color='#AAA')
    plt.subplots_adjust(left=.02, right=.98, top=.9, bottom=.06, wspace=.05)
    f.savefig(path, facecolor='white'); plt.close(f)


def fmt_prev(cur, items):
    return ' · '.join(f"{k} {v:.0f}" for k, v in items if v is not None) or '이력 누적 중'


def build():
    I = json.load(open(os.path.join(BASE, 'inputs.json'), encoding='utf-8'))
    VK, C = I['vkospi'], I['cnn']
    K, V = korea(), vix()
    df = pd.read_csv(HIST, parse_dates=['date']) if os.path.exists(HIST) else pd.DataFrame(columns=['date'])
    for c in ('vkospi', 'vix', 'fg', 'kfg'):
        if c not in df: df[c] = np.nan
    prev = dict(d1=lookup(df, 'kfg', K['date'], 0), w1=lookup(df, 'kfg', K['date'], 7), m1=lookup(df, 'kfg', K['date'], 30))
    df = upsert(df, K['date'], 'kfg', round(K['score'], 2))
    df = upsert(df, VK['date'], 'vkospi', VK['close'])
    df = upsert(df, V['date'], 'vix', V['close'])
    df = upsert(df, C['date'], 'fg', C['score'])
    df.sort_values('date').to_csv(HIST, index=False, date_format='%Y-%m-%d')

    today = dt.datetime.now(KST).date()
    md = lambda s: f"{int(s[5:7])}/{int(s[8:10])}"
    cts = C.get('timestamp')
    us_foot = (f"Last updated {dt.datetime.fromisoformat(cts).astimezone(ET):%b %d %I:%M %p} ET" if cts else f"기준 {md(C['date'])}")
    kr = dict(score=K['score'], foot=f"{md(K['date'])} 장마감 기준",
              sub=fmt_prev(K['score'], [('전일', prev['d1']), ('1주 전', prev['w1']), ('1개월 전', prev['m1'])]))
    us = dict(score=C['score'], foot=us_foot,
              sub=fmt_prev(C['score'], [('전일', C['prev_close']), ('1주 전', C['week']), ('1개월 전', C['month'])]))
    os.makedirs(OUT, exist_ok=True)
    img = os.path.join(OUT, f"{today:%Y%m%d}.png")
    draw(kr, us, img, today)

    pk = lambda c: f"{c:.2f} ({c - VK['prev_close']:+.2f}, {(c / VK['prev_close'] - 1) * 100:+.1f}%)"
    comp = ' · '.join(f"{NAME[c]} {K['comp'][c]:.0f}" for c in W)
    kd = '' if prev['d1'] is None else f", 전일 {prev['d1']:.0f}"
    cap = '\n'.join([
        f"😨 <b>한·미 공포탐욕지수</b> | {today.month}/{today.day}({WD[today.weekday()]})", '',
        f"🇰🇷 한국 <b>{K['score']:.0f}</b> {zone(K['score'])}{kd}",
        f"🇺🇸 미국 <b>{C['score']:.0f}</b> {zone(C['score'])}, 전일 {C['prev_close']:.0f}", '',
        f"VKOSPI {pk(VK['close'])} · VIX {V['close']:.2f} ({V['close'] - V['prev']:+.2f}, {(V['close'] / V['prev'] - 1) * 100:+.1f}%)",
        '',
        'Telegram: https://t.me/evenresearch', '',
        '#공포탐욕지수 #VKOSPI #VIX #FearAndGreed'])
    key = f"{K['date']}|{V['date']}"
    json.dump({'key': key, 'image': os.path.relpath(img, BASE), 'caption': cap}, open(os.path.join(OUT, 'latest.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    print(cap); print('RAW', K['raw'], {c: round(v, 1) for c, v in K['comp'].items()}); print('KEY', key, 'IMG', img)


def send(dry=False):
    import requests
    P = json.load(open(os.path.join(OUT, 'latest.json'), encoding='utf-8'))
    S = json.load(open(SENT, encoding='utf-8')) if os.path.exists(SENT) else {}
    if P['key'] in S:
        print('SKIP 같은 기준일 데이터 이미 발송', P['key'], S[P['key']]); return
    if dry:
        print('DRY', P['key']); return
    E = env()
    with open(os.path.join(BASE, P['image']), 'rb') as f:
        r = requests.post(f"https://api.telegram.org/bot{E['TELEGRAM_BOT_TOKEN']}/sendPhoto",
                          data={'chat_id': E['TELEGRAM_CHAT_ID'], 'caption': P['caption'], 'parse_mode': 'HTML'},
                          files={'photo': f}, timeout=60).json()
    print('ok', r.get('ok'), r.get('description', ''), r.get('result', {}).get('message_id'))
    if r.get('ok'):
        S[P['key']] = r['result']['message_id']
        json.dump(S, open(SENT, 'w', encoding='utf-8'), indent=1)





# ================= 한국·미국 분리 발송 (게이지 1개씩) =================
def vkospi_kis():
    """한국투자증권 API: VKOSPI(업종코드 0503) 현재가/전일대비 + 일별 이력."""
    sys.path.insert(0, os.path.join(BASE, '..', 'night_bot'))
    import night as N
    o = N.get('/uapi/domestic-stock/v1/quotations/inquire-index-price', 'FHPUP02100000',
              {'FID_COND_MRKT_DIV_CODE': 'U', 'FID_INPUT_ISCD': '0503'}).get('output') or {}
    today = dt.datetime.now(KST).strftime('%Y%m%d')
    rows = N.get('/uapi/domestic-stock/v1/quotations/inquire-index-daily-price', 'FHPUP02120000',
                 {'FID_COND_MRKT_DIV_CODE': 'U', 'FID_INPUT_ISCD': '0503', 'FID_INPUT_DATE_1': today,
                  'FID_PERIOD_DIV_CODE': 'D'}).get('output2') or []
    hist = pd.Series({pd.Timestamp(x['stck_bsop_date']): float(x['bstp_nmix_prpr']) for x in rows if x.get('bstp_nmix_prpr')}).sort_index()
    close, chg = float(o['bstp_nmix_prpr']), float(o['bstp_nmix_prdy_vrss'])
    return dict(close=close, prev_close=close - chg, pct=float(o['bstp_nmix_prdy_ctrt']),
                date=hist.index[-1].date().isoformat() if len(hist) else today, hist=hist)


def cnn_fetch():
    """CNN Fear & Greed 직접 수집 → inputs.json의 cnn 항목 갱신. 실패하면 None(기존 inputs.json 사용)."""
    import requests
    try:
        r = requests.get('https://production.dataviz.cnn.io/index/fearandgreed/graphdata', timeout=20,
                         headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
                                  'Accept': 'application/json', 'Referer': 'https://edition.cnn.com/', 'Origin': 'https://edition.cnn.com'})
        r.raise_for_status()
        f = r.json()['fear_and_greed']
        ts = dt.datetime.fromisoformat(f['timestamp'].replace('Z', '+00:00'))
        C = dict(score=float(f['score']), prev_close=float(f['previous_close']), week=float(f['previous_1_week']),
                 month=float(f['previous_1_month']), year=float(f['previous_1_year']),
                 date=ts.astimezone(ET).date().isoformat(), timestamp=ts.isoformat(timespec='seconds'))
    except Exception as e:
        print('CNN 수집 실패 → 기존 inputs.json 사용:', repr(e)[:200]); return None
    p = os.path.join(BASE, 'inputs.json')
    I = json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}
    I['cnn'] = C
    json.dump(I, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('CNN', C['score'], C['date'], C['timestamp'])
    return C


def draw_one(score, title, sub, foot, src, path, today, theme=None):
    """클린 게이지: 단일 호(5구간 그라데이션) + 슬림 바늘 + 큰 숫자."""
    import matplotlib; matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Wedge, Circle, Polygon
    from matplotlib import font_manager as fm
    for fp in ('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'):
        if os.path.exists(fp): fm.fontManager.addfont(fp)
    fams = {f.name for f in fm.fontManager.ttflist}
    plt.rcParams['font.family'] = next((n for n in ('Noto Sans CJK KR', 'Noto Sans CJK JP') if n in fams), 'sans-serif')
    COL = ['#E5484D', '#F5915A', '#C9CCD1', '#8BCB73', '#2F9E5B']
    theme = theme or THEME
    dark = theme == 'dark'
    BG, TX, SUBC, LBL, TCK, NDL, IN_A = (('#0E1117', '#E6EDF3', '#7D8590', '#6E7681', '#545B66', '#E6EDF3', .16) if dark
                                       else ('white', '#1F2328', '#8B9098', '#A3A8B0', '#B5B9C0', '#2B2F36', .22))
    if dark: COL[2] = '#8B949E'
    LB = ['Extreme Fear', 'Fear', 'Neutral', 'Greed', 'Extreme Greed']
    sc = min(max(score, 0), 100)
    act = next(i for i, (a0, a1) in enumerate(SEG) if a0 <= min(sc, 99.99) < a1)
    ang = lambda v: 180 - v * 1.8
    f = plt.figure(figsize=(6.4, 4.6), dpi=170, facecolor=BG)
    ax = f.add_axes([0, 0, 1, .80], facecolor=BG); ax.set_xlim(-1.5, 1.5); ax.set_ylim(-.62, 1.22); ax.set_aspect('equal'); ax.axis('off')
    R, Wd = 1.0, .17
    for i, (a0, a1) in enumerate(SEG):
        on = i == act
        ax.add_patch(Wedge((0, 0), R + (.03 if on else 0), ang(a1) + .7, ang(a0) - .7, width=Wd + (.03 if on else 0),
                           fc=COL[i], alpha=1 if on else IN_A, ec='none'))
        m = np.radians(ang((a0 + a1) / 2)); rr = R + .11
        ha = 'right' if i < 2 else 'left' if i > 2 else 'center'      # 좌·우 라벨은 호 바깥쪽으로 정렬
        ax.text(rr * np.cos(m), rr * np.sin(m), LB[i], ha=ha, va='bottom' if i == 2 else 'center',
                fontsize=9 if on else 8.5,
                color=COL[i] if on else LBL, weight='bold' if on else 'normal')
    for v in (0, 25, 50, 75, 100):
        m = np.radians(ang(v)); r0 = R - Wd - .07
        ax.text(r0 * np.cos(m), r0 * np.sin(m), str(v), ha='center', va='center', fontsize=8, color=TCK)
    m = np.radians(ang(sc)); p = np.array([np.cos(m), np.sin(m)]); n = np.array([-p[1], p[0]])
    ax.add_patch(Polygon([p * (R - Wd - .16), n * .028, -n * .028], fc=NDL, ec='none', zorder=5))
    ax.add_patch(Circle((0, 0), .065, fc=NDL, zorder=6)); ax.add_patch(Circle((0, 0), .028, fc=BG, zorder=7))
    ax.text(0, -.36, f"{score:.0f}", ha='center', va='center', fontsize=50, weight='bold', color=TX)
    f.text(.5, .93, title, ha='center', va='center', fontsize=18, weight='bold', color=TX)
    f.text(.5, .865, f"{today.year}.{today.month:02d}.{today.day:02d}({WD[today.weekday()]})", ha='center', va='center',
           fontsize=10.5, color=SUBC)
    f.savefig(path, facecolor=BG); plt.close(f)


def build_split(which=('kr', 'us')):
    """which에 든 쪽만 계산해 out/latest_split.json의 해당 항목만 교체(다른 쪽 준비분은 유지)."""
    df = pd.read_csv(HIST, parse_dates=['date']) if os.path.exists(HIST) else pd.DataFrame(columns=['date'])
    for c in ('vkospi', 'vix', 'fg', 'kfg'):
        if c not in df: df[c] = np.nan
    today = dt.datetime.now(KST).date(); md = lambda s: f"{int(s[5:7])}/{int(s[8:10])}"
    os.makedirs(OUT, exist_ok=True)
    LP = os.path.join(OUT, 'latest_split.json')
    old = json.load(open(LP, encoding='utf-8')) if os.path.exists(LP) else []
    posts = {p['key'].split('|')[0]: p for p in old}
    if 'kr' in which:
        K, VK = korea(), vkospi_kis()
        prev = dict(d1=lookup(df, 'kfg', K['date'], 0), w1=lookup(df, 'kfg', K['date'], 7), m1=lookup(df, 'kfg', K['date'], 30))
        df = upsert(df, K['date'], 'kfg', round(K['score'], 2)); df = upsert(df, VK['date'], 'vkospi', VK['close'])
        ksub = fmt_prev(K['score'], [('전일', prev['d1']), ('1주 전', prev['w1']), ('1개월 전', prev['m1'])])
        kd_ = dt.date.fromisoformat(K['date'])
        draw_one(K['score'], 'Korea Fear & Greed Index', ksub, f"{md(K['date'])} 장마감 기준",
                 'Even Research 산출: 모멘텀·주가강도·시장폭·변동성·안전자산', os.path.join(OUT, 'kr.png'), kd_)
        kd = '' if prev['d1'] is None else f" (전일 {prev['d1']:.0f})"
        kcap = '\n'.join([f"🇰🇷 <b>Korea Fear &amp; Greed Index</b> | {md(K['date'])} 장마감", '',
                          f"<b>{K['score']:.0f} · {zone(K['score'])}</b>{kd}",
                          f"VKOSPI {VK['close']:.2f} ({VK['close'] - VK['prev_close']:+.2f}, {VK['pct']:+.2f}%)",
                          '', 'Telegram: https://t.me/evenresearch', '', '#공포탐욕지수 #VKOSPI'])
        posts['kr'] = dict(key=f"kr|{K['date']}", image='out/kr.png', caption=kcap, vkospi_date=VK['date'],
                           built_at=dt.datetime.now(KST).isoformat(timespec='seconds'))
        print('RAW', K['raw'], {c: round(v, 1) for c, v in K['comp'].items()}, 'VKOSPI_DATE', VK['date'])
    if 'us' in which:
        C = cnn_fetch() or json.load(open(os.path.join(BASE, 'inputs.json'), encoding='utf-8'))['cnn']
        V = vix()
        df = upsert(df, V['date'], 'vix', V['close']); df = upsert(df, C['date'], 'fg', C['score'])
        cts = C.get('timestamp')
        ufoot = f"Last updated {dt.datetime.fromisoformat(cts).astimezone(ET):%b %d %I:%M %p} ET" if cts else f"기준 {md(C['date'])}"
        usub = fmt_prev(C['score'], [('전일', C['prev_close']), ('1주 전', C['week']), ('1개월 전', C['month'])])
        draw_one(C['score'], 'US Fear & Greed Index', usub, ufoot, '자료: CNN Business', os.path.join(OUT, 'us.png'), today)
        ucap = '\n'.join([f"🇺🇸 <b>US Fear &amp; Greed Index</b> | CNN, {md(C['date'])} 기준", '',
                          f"<b>{C['score']:.0f} · {zone(C['score'])}</b> (전일 {C['prev_close']:.0f} · 1주 전 {C['week']:.0f} · 1개월 전 {C['month']:.0f})",
                          f"VIX {V['close']:.2f} ({V['close'] - V['prev']:+.2f}, {(V['close'] / V['prev'] - 1) * 100:+.1f}%)",
                          '', 'Telegram: https://t.me/evenresearch', '', '#공포탐욕지수 #VIX #FearAndGreed'])
        posts['us'] = dict(key=f"us|{C['date']}|{V['date']}", image='out/us.png', caption=ucap,
                           built_at=dt.datetime.now(KST).isoformat(timespec='seconds'))
    df.sort_values('date').to_csv(HIST, index=False, date_format='%Y-%m-%d')
    json.dump([posts[k] for k in ('kr', 'us') if k in posts], open(LP, 'w', encoding='utf-8'), ensure_ascii=False)
    for k in which:
        p = posts[k]; print(p['caption']); print('KEY', p['key']); print('---')


def send_split(which=('kr', 'us'), dry=False, force=False):
    import requests
    S = json.load(open(SENT, encoding='utf-8')) if os.path.exists(SENT) else {}
    E = env()
    for P in json.load(open(os.path.join(OUT, 'latest_split.json'), encoding='utf-8')):
        if P['key'].split('|')[0] not in which: continue
        if P['key'] in S and not force:
            print('SKIP', P['key']); continue
        if dry:
            print('DRY', P['key']); continue
        with open(os.path.join(BASE, P['image']), 'rb') as fp:
            r = requests.post(f"https://api.telegram.org/bot{E['TELEGRAM_BOT_TOKEN']}/sendPhoto",
                              data={'chat_id': E['TELEGRAM_CHAT_ID'], 'caption': P['caption'], 'parse_mode': 'HTML'},
                              files={'photo': fp}, timeout=60).json()
        print(P['key'], 'ok', r.get('ok'), r.get('description', ''), r.get('result', {}).get('message_id'))
        if r.get('ok'):
            S[P['key']] = r['result']['message_id']; json.dump(S, open(SENT, 'w', encoding='utf-8'), indent=1)


if __name__ == '__main__':
    a = sys.argv[1]
    if a == 'build': build()
    elif a == 'send': send(dry='--dry' in sys.argv)
    elif a == 'build-split':
        build_split(tuple(x for x in ('kr', 'us') if x in sys.argv[2:]) or ('kr', 'us'))
    elif a == 'send-split':
        w = tuple(x for x in ('kr', 'us') if x in sys.argv[2:]) or ('kr', 'us')
        send_split(w, dry='--dry' in sys.argv, force='--force' in sys.argv)
