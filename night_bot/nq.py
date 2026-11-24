"""Even Research — 나스닥100 선물(NQ) 업데이트. CME 거래일(한국 08:00~익일 07:00) 기준, 야간선물과 같은 디자인.
  python3 nq.py build | python3 nq.py send [--dry]
데이터: Yahoo Finance NQ=F (CME E-mini Nasdaq-100 최근월물, 1분봉). 등락 기준 = 직전 거래일 정산가.
"""
import sys, os, json, datetime as dt
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import night as N
import requests

OUT = os.path.join(BASE, 'out'); SENT = os.path.join(BASE, 'sent_nq.json')
MON = dict(Mar=3, Jun=6, Sep=9, Dec=12)


def build():
    """CME 거래일 1개(미 동부 전일 18:00 ~ 당일 17:00 = 한국 08:00 ~ 익일 07:00, 서머타임 시 1시간 앞당김)."""
    import yfinance as yf
    from zoneinfo import ZoneInfo
    ET = ZoneInfo('America/New_York')
    now = dt.datetime.now(N.KST); ne = now.astimezone(ET)
    s_et = ne.replace(hour=18, minute=0, second=0, microsecond=0)
    if ne < s_et: s_et -= dt.timedelta(days=1)
    td = (s_et + dt.timedelta(hours=23)).date()              # 거래일(ET)
    if td.weekday() >= 5:
        print('NO_SESSION 주말'); return
    start = s_et.astimezone(N.KST); end = start + dt.timedelta(hours=23)
    t = yf.Ticker('NQ=F'); info = t.info
    h = t.history(period='3d', interval='1m', prepost=True)['Close'].dropna()
    h.index = h.index.tz_convert(N.KST)
    w = h[(h.index >= start) & (h.index <= min(now, end))]
    if w.empty:
        print('NO_SESSION 해당 거래일 체결 없음(휴장 추정)'); return
    pts = [(i.to_pydatetime(), float(v)) for i, v in w.items()]
    px = pts[-1][1]
    # 직전 거래일 정산가: 시세정보 전일종가 우선. 야후 일봉은 진행 중 세션에 전일 날짜를 붙이는 경우가 있어 보조로만 사용
    base = None
    for k in ('regularMarketPreviousClose', 'previousClose'):
        v = info.get(k)
        if v and float(v) > 0 and abs(float(v) - px) / px < 0.15:
            base = float(v); break
    if base is None:
        d1 = t.history(period='15d', interval='1d')[['Close', 'Volume']].dropna()
        d1 = d1[[i.date() < td for i in d1.index]]
        med = d1['Volume'].median()
        d1 = d1[(d1['Close'] != px) & (d1['Volume'] >= med * 0.3)]   # 진행 중 세션으로 보이는 행 제외
        base = float(d1['Close'].iloc[-1])
    chg = px - base; pct = chg / base * 100
    hi, lo = max(v for _, v in pts), min(v for _, v in pts)
    closed = now >= end
    stamp = end if closed else pts[-1][0]
    p = info.get('shortName', '').split()                    # 예: Nasdaq 100 Dec 26
    ctr = f"20{p[-1]}년 {MON[p[-2]]}월물" if len(p) >= 2 and p[-2] in MON else ''
    sub = ' · '.join(x for x in ['E-mini Nasdaq-100 (NQ)', ctr, f"{stamp:%m/%d %H:%M} {'마감' if closed else '기준'}"] if x)
    N.draw(pts, px, chg, pct, base, start, os.path.join(OUT, 'nq.png'), stamp, closed, title='나스닥100 선물', sub=sub,
           base_label='전일 정산가', yfmt=',.0f', span_h=23, tick_h=3,
           source=f"자료: Yahoo Finance (CME, 지연시세)  ·  CME 거래일 {start:%H:%M}~익일 {end:%H:%M} (KST)")
    sgn = '▲' if chg > 0 else '▼' if chg < 0 else '–'
    cap = '\n'.join([
        f"🇺🇸 <b>나스닥100 선물</b> | {stamp:%m/%d %H:%M} {'마감' if closed else '기준'}", '',
        f"<b>{px:,.2f}  {sgn} {abs(chg):,.2f} ({pct:+.2f}%)</b>",
        f"전일 정산가 {base:,.2f} · 고가 {hi:,.2f} · 저가 {lo:,.2f}", '',
        'Telegram: https://t.me/evenresearch', '',
        '#나스닥선물 #NQ'])
    slot = f"{td:%Y%m%d}-{os.environ.get('SLOT_HOUR') or format(now, '%H')}"
    json.dump({'slot': slot, 'image': 'out/nq.png', 'caption': cap, 'n_points': len(pts)},
              open(os.path.join(OUT, 'latest_nq.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    print(cap); print('SLOT', slot, 'POINTS', len(pts), 'WINDOW', start, end)


def send(dry=False):
    P = json.load(open(os.path.join(OUT, 'latest_nq.json'), encoding='utf-8'))
    S = json.load(open(SENT)) if os.path.exists(SENT) else {}
    if P['slot'] in S:
        print('SKIP 이미 발송한 슬롯', P['slot']); return
    if dry:
        print('DRY', P['slot']); return
    with open(os.path.join(BASE, P['image']), 'rb') as fp:
        r = requests.post(f"https://api.telegram.org/bot{N.E['TELEGRAM_BOT_TOKEN']}/sendPhoto",
                          data={'chat_id': N.E['TELEGRAM_CHAT_ID'], 'caption': P['caption'], 'parse_mode': 'HTML'},
                          files={'photo': fp}, timeout=60).json()
    print('ok', r.get('ok'), r.get('description', ''), r.get('result', {}).get('message_id'))
    if r.get('ok'):
        S[P['slot']] = r['result']['message_id']; json.dump(S, open(SENT, 'w'), indent=1)


if __name__ == '__main__':
    build() if sys.argv[1] == 'build' else send('--dry' in sys.argv)
