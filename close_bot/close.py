"""Even Research — 미국·아시아 증시 마감시황 (텍스트 게시물)
사용법
  python close.py us [--dry] [--force]          # 06:40 KST  미국 직전 거래일 종가
  python close.py asia [--dry] [--force]        # 16:20 KST  아시아 마감 (홍콩은 장중 값으로 먼저 발송)
  python close.py asia-edit [--dry]             # 17:30 KST  같은 게시물을 홍콩 종가(+미확정 시장)로 수정
데이터
  - 한국(KOSPI·KOSDAQ): 한국투자증권 API 업종지수 (키 없거나 실패 시 Yahoo)
  - 그 외: Yahoo Finance 일봉 종가 (분봉·시세의 전일종가는 종가 경매 전 값이라 쓰지 않음)
  - 종가 확정 판정: Yahoo 메타데이터의 regularMarketTime ≥ 정규장 종료 시각
"""
import os, sys, json, time, html, datetime as dt
from zoneinfo import ZoneInfo
import requests

BASE = os.path.dirname(os.path.abspath(__file__))
SENT = os.environ.get('CLOSE_STATE') or os.path.join(BASE, 'sent.json')   # 테스트 모드는 별도 상태 파일
KST = ZoneInfo('Asia/Seoul')
LINK = 'https://t.me/evenresearch'
WD = '월화수목금토일'

# (표시명, 헤드라인용 약칭, Yahoo 티커, KIS 업종코드, 국기)
US = [('S&P 500', 'S&P', '^GSPC', None, ''), ('나스닥 종합', '나스닥', '^IXIC', None, ''),
      ('나스닥 100', '나스닥100', '^NDX', None, ''), ('러셀 2000', '러셀', '^RUT', None, ''),
      ('다우존스', '다우', '^DJI', None, ''), ('필라델피아 반도체', '반도체', '^SOX', None, ''),
      ('VIX', 'VIX', '^VIX', None, '')]
ASIA = [('KOSPI', 'KOSPI', '^KS11', '0001', '🇰🇷'), ('KOSDAQ', 'KOSDAQ', '^KQ11', '1001', '🇰🇷'),
        ('닛케이 225', '닛케이', '^N225', None, '🇯🇵'), ('가권지수', '가권', '^TWII', None, '🇹🇼'),
        ('상해종합', '상해', '000001.SS', None, '🇨🇳'), ('항셍', '항셍', '^HSI', None, '🇭🇰'),
        ('H지수', 'H지수', '^HSCE', None, '🇭🇰')]
MAJORS = ('S&P 500', '나스닥 종합', '다우존스')


def log(*a):
    print(dt.datetime.now(KST).strftime('%H:%M:%S'), *a, flush=True)


# ───────────────────────── 데이터 ─────────────────────────
def yahoo(ticker):
    """Yahoo 일봉 → 최근 거래일 종가·전일 종가·확정 여부."""
    import yfinance as yf
    for i in range(3):
        try:
            tk = yf.Ticker(ticker)
            h = tk.history(period='15d', interval='1d', auto_adjust=False)['Close'].dropna()
            md = tk.history_metadata or {}
            if len(h) >= 2:
                break
        except Exception as e:
            log('Yahoo 재시도', ticker, str(e)[:80])
        time.sleep(3 * (i + 1))
    else:
        raise RuntimeError(f'Yahoo 데이터 없음: {ticker}')
    tz = ZoneInfo(md.get('exchangeTimezoneName') or 'UTC')
    reg = (md.get('currentTradingPeriod') or {}).get('regular') or {}
    end, rt = reg.get('end'), md.get('regularMarketTime')
    to_dt = lambda v: v.to_pydatetime() if hasattr(v, 'to_pydatetime') else (dt.datetime.fromtimestamp(v, dt.timezone.utc) if isinstance(v, (int, float)) else v)
    end, rt = to_dt(end), to_dt(rt)
    d = h.index[-1].date()
    now_local = dt.datetime.now(tz)
    if d < now_local.date():
        final = True                                        # 지난 거래일 → 확정
    else:
        # 홍콩은 종가 경매 체결 시각(16:08 HKT 전후)이 Yahoo 정규장 종료 시각보다 앞서 찍혀 위 조건을 끝내 못 넘는다.
        # 종료 후 20분이 지났고 마지막 시세가 종료 15분 전 이후에 찍혔으면 종가로 확정한다.
        final = bool(end and rt and (rt >= end - dt.timedelta(minutes=1)
                     or (now_local >= end + dt.timedelta(minutes=20) and rt >= end - dt.timedelta(minutes=15))))
    c, p = float(h.iloc[-1]), float(h.iloc[-2])
    rp = md.get('regularMarketPrice')
    if d == now_local.date() and rp and abs(float(rp) / c - 1) > 0.0005:   # 일봉 행이 늦게 갱신되는 경우 시세값 우선
        log(f'{ticker} 일봉 {c:,.2f} → 시세 {float(rp):,.2f} 사용'); c = float(rp)
    return dict(date=d, close=c, prev=p, final=final, src='yahoo',
                rt=rt.astimezone(KST).strftime('%m/%d %H:%M') if rt else '-')


def kis(code):
    """한국투자증권 업종지수: 현재지수(장 종료 후 = 종가)와 일별 이력의 최근 영업일."""
    sys.path.insert(0, os.path.join(BASE, '..', 'night_bot'))
    import night as N
    o = N.get('/uapi/domestic-stock/v1/quotations/inquire-index-price', 'FHPUP02100000',
              {'FID_COND_MRKT_DIV_CODE': 'U', 'FID_INPUT_ISCD': code}).get('output') or {}
    today = dt.datetime.now(KST)
    rows = N.get('/uapi/domestic-stock/v1/quotations/inquire-index-daily-price', 'FHPUP02120000',
                 {'FID_COND_MRKT_DIV_CODE': 'U', 'FID_INPUT_ISCD': code, 'FID_INPUT_DATE_1': today.strftime('%Y%m%d'),
                  'FID_PERIOD_DIV_CODE': 'D'}).get('output2') or []
    rows = sorted((x for x in rows if x.get('stck_bsop_date') and x.get('bstp_nmix_prpr')), key=lambda x: x['stck_bsop_date'])
    if not o.get('bstp_nmix_prpr') or len(rows) < 2:
        raise RuntimeError(f'KIS 업종지수 응답 이상: {code} {json.dumps(o, ensure_ascii=False)[:200]}')
    last = dt.datetime.strptime(rows[-1]['stck_bsop_date'], '%Y%m%d').date()
    if last == today.date():                               # 오늘 거래일: 현재지수(장 종료 후 = 종가), 전일 종가는 일별 이력
        c, p = float(o['bstp_nmix_prpr']), float(rows[-2]['bstp_nmix_prpr'])
        if abs(float(rows[-1]['bstp_nmix_prpr']) / c - 1) > 0.001:
            log(f'⚠ KIS {code} 현재지수 {c:,.2f} ≠ 일별 이력 {float(rows[-1]["bstp_nmix_prpr"]):,.2f}')
    else:                                                   # 오늘 휴장 → 최근 영업일 종가
        c, p = float(rows[-1]['bstp_nmix_prpr']), float(rows[-2]['bstp_nmix_prpr'])
    final = last < today.date() or today.time() >= dt.time(15, 31)
    return dict(date=last, close=c, prev=p, final=final, src='kis', rt=today.strftime('%m/%d %H:%M'))


def fetch(item):
    name, _, yt, kc, _ = item
    if kc and os.environ.get('KIS_APP_KEY'):
        try:
            r = kis(kc)
            try:                                            # 교차 확인용 기록 (발송에는 KIS 값 사용)
                y = yahoo(yt)
                if y['date'] == r['date'] and abs(y['close'] / r['close'] - 1) > 0.003 and y['final']:
                    log(f'⚠ {name} KIS {r["close"]:,.2f} vs Yahoo {y["close"]:,.2f} 차이')
            except Exception:
                pass
            return r
        except Exception as e:
            log('KIS 실패 → Yahoo 사용', name, str(e)[:120])
    return yahoo(yt)


# ───────────────────────── 렌더 ─────────────────────────
def arrow(v):
    return '▲' if v > 0 else '▼' if v < 0 else '–'


def row_text(item, r, session):
    name, _, _, _, flag = item
    head = f'{flag} ' if flag else ''
    if r is None or r['date'] != session:
        return f'{head}<b>{html.escape(name)}</b>  휴장'
    chg = r['close'] - r['prev']; pct = chg / r['prev'] * 100
    live = '' if r['final'] else '  <i>(장중)</i>'
    return f'{head}<b>{html.escape(name)}</b>  {r["close"]:,.2f}  {arrow(chg)} {abs(chg):,.2f} ({pct:+.2f}%){live}'


def pct(r):
    return (r['close'] / r['prev'] - 1) * 100


def headline_us(rows):
    p = {n: pct(r) for n, r in rows.items() if r}
    maj = [p[m] for m in MAJORS if m in p]
    if maj and all(x > 0 for x in maj): lead = '3대 지수 동반 상승'
    elif maj and all(x < 0 for x in maj): lead = '3대 지수 동반 하락'
    else: lead = '3대 지수 혼조'
    short = {i[0]: i[1] for i in US}
    eq = {n: v for n, v in p.items() if n != 'VIX'}
    parts = [lead]
    if eq:
        top = max(eq, key=lambda n: abs(eq[n]))
        parts.append(f'{short[top]} {eq[top]:+.2f}% 최대폭')
    if 'VIX' in p:
        parts.append(f'VIX {rows["VIX"]["close"]:.2f} ({p["VIX"]:+.2f}%)')
    return ' · '.join(parts)


def headline_asia(rows):
    short = {i[0]: i[1] for i in ASIA}
    p = {n: pct(r) for n, r in rows.items() if r}
    if not p:
        return '아시아 주요 증시 휴장'
    hi, lo = max(p, key=p.get), min(p, key=p.get)
    if all(v > 0 for v in p.values()):
        return f'아시아 전 지수 상승 · {short[hi]} {p[hi]:+.2f}% 최대'
    if all(v < 0 for v in p.values()):
        return f'아시아 전 지수 하락 · {short[lo]} {p[lo]:+.2f}% 최대'
    return f'혼조 · 최강 {short[hi]} {p[hi]:+.2f}% / 최약 {short[lo]} {p[lo]:+.2f}%'


def render(kind, session, rows, items):
    title = '🇺🇸 <b>미국 증시 마감</b>' if kind == 'us' else '<b>아시아 증시 마감</b>'
    prov = [i for i in items if rows.get(i[0]) and rows[i[0]]['date'] == session and not rows[i[0]]['final']]
    note = '' if not prov else (' (홍콩 장중)' if all(i[4] == '🇭🇰' for i in prov) else ' (일부 장중)')
    stamp = f'{session:%m/%d}({WD[session.weekday()]}) ' + ('종가' if not prov else '마감' + note)
    act = {n: r for n, r in rows.items() if r and r['date'] == session}
    head = headline_us(act) if kind == 'us' else headline_asia(act)
    lines = [f'{title} | {stamp}', '', f'<b>{html.escape(head)}</b>', '']
    lines += [row_text(i, rows.get(i[0]), session) for i in items]
    tag = '#미국증시 #마감시황' if kind == 'us' else '#아시아증시 #마감시황'
    lines += ['', f'Telegram: {LINK}', '', tag]
    return '\n'.join(lines)


# ───────────────────────── 텔레그램 ─────────────────────────
def tg(method, **data):
    r = requests.post(f'https://api.telegram.org/bot{os.environ["TELEGRAM_BOT_TOKEN"]}/{method}',
                      data=dict(parse_mode='HTML', disable_web_page_preview='true', **data), timeout=30).json()
    if not r.get('ok') and 'message is not modified' not in r.get('description', ''):
        raise RuntimeError(f'텔레그램 {method} 실패: {r.get("description")}')
    return r


def state():
    return json.load(open(SENT, encoding='utf-8')) if os.path.exists(SENT) else {}


def save(S):
    json.dump(S, open(SENT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def collect(items, need_final, wait_min=0):
    """need_final 시장이 모두 확정될 때까지 최대 wait_min분 대기(1분 간격)."""
    wait_min = float(os.environ.get('CLOSE_WAIT_MIN') or wait_min)
    deadline = time.time() + wait_min * 60
    while True:
        rows = {}
        for it in items:
            try:
                rows[it[0]] = fetch(it)
            except Exception as e:
                log('수집 실패', it[0], str(e)[:120]); rows[it[0]] = None
        pend = [n for n in need_final if rows.get(n) and not rows[n]['final']]
        for n, r in rows.items():
            log(f'{n:10s}', (f'{r["date"]} {r["close"]:,.2f} prev {r["prev"]:,.2f} final={r["final"]} {r["src"]} t={r["rt"]}' if r else '없음'))
        if not pend or time.time() >= deadline:
            return rows, pend
        log('미확정 대기:', ', '.join(pend)); time.sleep(60)


# ───────────────────────── 명령 ─────────────────────────
def run_us(dry, force):
    rows, pend = collect(US, [i[0] for i in US], wait_min=10)
    sp = rows.get('S&P 500')
    if not sp:
        sys.exit('S&P 500 데이터 없음')
    session = sp['date']
    if pend:
        sys.exit(f'미국 종가 미확정: {pend} → 다음 시도에서 재확인')
    key = f'us|{session}'
    S = state()
    if key in S and not force:
        log('이미 발송한 거래일(또는 휴장):', key); return
    text = render('us', session, rows, US)
    print(text)
    if dry:
        log('DRY', key); return
    r = tg('sendMessage', chat_id=os.environ['TELEGRAM_CHAT_ID'], text=text)
    S[key] = dict(id=r['result']['message_id']); save(S); log('발송 완료', key)


def run_asia(dry, force):
    today = dt.datetime.now(KST).date()
    key = f'asia|{today}'
    S = state()
    if key in S and not force:
        log('이미 발송:', key); return
    non_hk = [i[0] for i in ASIA if i[4] != '🇭🇰']
    rows, pend = collect(ASIA, non_hk, wait_min=12)
    if not any(r and r['date'] == today for r in rows.values()):
        log('아시아 전 시장 휴장 → 발송 안 함'); S[key] = dict(id=None, holiday=True)
        if not dry: save(S)
        return
    text = render('asia', today, rows, ASIA)
    print(text)
    prov = [n for n, r in rows.items() if r and r['date'] == today and not r['final']]
    if dry:
        log('DRY', key, '미확정:', prov); return
    r = tg('sendMessage', chat_id=os.environ['TELEGRAM_CHAT_ID'], text=text)
    S[key] = dict(id=r['result']['message_id'], provisional=prov); save(S); log('발송 완료', key, '미확정:', prov)


def run_asia_edit(dry, force=False):
    today = dt.datetime.now(KST).date()
    key = f'asia|{today}'
    S = state()
    ent = S.get(key)
    if not ent or not ent.get('id'):
        log('수정할 오늘 게시물 없음:', key); return
    if not ent.get('provisional') and not force:
        log('이미 전부 종가 확정:', key); return
    rows, pend = collect(ASIA, ent.get('provisional') or [], wait_min=12)
    if pend and not force:
        sys.exit(f'아직 미확정: {pend} → 다음 시도에서 재확인')
    text = render('asia', today, rows, ASIA)
    print(text)
    if dry:
        log('DRY 수정', key); return
    tg('editMessageText', chat_id=os.environ['TELEGRAM_CHAT_ID'], message_id=ent['id'], text=text)
    ent['provisional'] = pend; ent['edited'] = dt.datetime.now(KST).isoformat(timespec='minutes'); save(S)
    log('수정 완료', key)


START = dt.date(2026, 12, 1)   # 예약 실행 시작일 (그 전에는 수동 실행으로만 점검)

if __name__ == '__main__':
    if os.environ.get('GITHUB_EVENT_NAME') == 'schedule' and dt.datetime.now(KST).date() < START:
        log('예약 실행 시작 전:', START); sys.exit(0)
    a = sys.argv[1:]
    cmd, dry, force = a[0], '--dry' in a, '--force' in a
    {'us': lambda: run_us(dry, force), 'asia': lambda: run_asia(dry, force),
     'asia-edit': lambda: run_asia_edit(dry, force)}[cmd]()
