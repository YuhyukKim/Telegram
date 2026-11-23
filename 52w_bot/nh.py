"""Even Research — 52주 신고가 텔레그램 봇
사용법
  python nh.py build kr jp      # 스캔·검증 → runs/YYYYMMDD_kr/posts.json (상위 5종목)
  (Claude가 posts.json의 display_name, overview_ko 작성)
  python nh.py send runs/YYYYMMDD_kr   # 차트 생성 + 텔레그램 발송 (이미 보낸 종목은 건너뜀)
규칙: 당일 52주 신고가 종목 중 시가총액 상위 5개(한국 10개)(5개 미만이면 전부), 0개면 아무것도 발송하지 않음.
"""
import sys, os, json, time, datetime as dt
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd, yfinance as yf
from yfinance import EquityQuery as Q

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from sector_ko import SECTOR_KO, INDUSTRY_KO

MKT = {
    'kr': dict(region='kr', ex=['KSC', 'KOE'], mcap=50e9, tz='Asia/Seoul', probe='005930.KS', flag='🇰🇷', cur='KRW', topn=10),
    'jp': dict(region='jp', ex=['JPX'], mcap=10e9, tz='Asia/Tokyo', probe='7203.T', flag='🇯🇵', cur='JPY'),
    'us': dict(region='us', ex=['NMS', 'NYQ', 'NGM', 'NCM', 'ASE'], mcap=300e6, tz='America/New_York', probe='AAPL', flag='🇺🇸', cur='USD'),
}
TOPN = 5
EXNAME = {'KSC': 'KOSPI', 'KOE': 'KOSDAQ', 'JPX': 'TSE', 'NMS': 'NASDAQ', 'NGM': 'NASDAQ', 'NCM': 'NASDAQ', 'NYQ': 'NYSE', 'ASE': 'NYSE American'}


def qdate(ts, tz):
    return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).astimezone(ZoneInfo(tz)).date()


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


def fx():
    r = {'KRW': 1.0}
    for k, t in [('USD', 'KRW=X'), ('JPY', 'JPYKRW=X')]:
        r[k] = float(yf.Ticker(t).history(period='5d')['Close'].dropna().iloc[-1])
    return r


def screen(m):
    c = MKT[m]
    q = Q('and', [Q('eq', ['region', c['region']]), Q('is-in', ['exchange', *c['ex']]), Q('gt', ['intradaymarketcap', c['mcap']])])
    rows, off = [], 0
    while True:
        r = None
        for k in range(5):                       # 야후 스크리너 타임아웃·일시 오류 대비 재시도 (최대 5회, 점증 대기)
            try:
                r = yf.screen(q, offset=off, size=250, sortField='intradaymarketcap', sortAsc=False)
                break
            except Exception as e:
                print(f'screen 재시도 {k + 1}/5 (offset {off}):', repr(e)[:120])
                if k == 4: raise
                time.sleep(5 * (k + 1))
        qs = r.get('quotes', [])
        rows += qs
        off += len(qs)
        if not qs or off >= r.get('total', 0):
            break
        time.sleep(0.4)
    return rows


def streak_and_flags(h):
    """h: 일봉 고가 Series(오래된→최신). 당일 신고가 여부, 연속 경신일수."""
    prior = h.shift(1).rolling(251, min_periods=240).max()
    isnew = (h >= prior) & prior.notna()
    n = 0
    for v in isnew.values[::-1]:
        if v: n += 1
        else: break
    return bool(isnew.iloc[-1]), n


def build(markets):
    today_kst = dt.datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d')
    for m in markets:
        c = MKT[m]
        out = os.path.join(BASE, 'runs', f'{today_kst}_{m}')
        os.makedirs(out, exist_ok=True)
        sess = dt.datetime.now(ZoneInfo(c['tz'])).date()
        pinfo = yf.Ticker(c['probe']).info
        last_trade = qdate(pinfo['regularMarketTime'], c['tz'])
        meta = dict(market=m, session=str(last_trade), built_at=dt.datetime.now(ZoneInfo('Asia/Seoul')).isoformat(timespec='seconds'))
        if m == 'us' and last_trade != sess and sess.weekday() >= 5 and 0 < (sess - last_trade).days <= 2:
            print(f'us 주말 실행 → 직전 거래일 {last_trade} 종가 기준')   # 월요일 아침(KST) = 미국 일요일 → 금요일 세션
            sess = last_trade
        if last_trade != sess:
            meta['status'] = f'휴장 (마지막 거래일 {last_trade}, 기준일 {sess})'
            json.dump(dict(meta=meta, posts=[]), open(os.path.join(out, 'posts.json'), 'w'), ensure_ascii=False, indent=1)
            print(m, meta['status']); continue
        rows = screen(m)
        cand = []
        for x in rows:
            s = x.get('symbol', '')
            if x.get('quoteType') not in (None, 'EQUITY'): continue
            if m == 'kr' and not s[:6].endswith('0'): continue      # 우선주 제외
            hi, h52, t = x.get('regularMarketDayHigh'), x.get('fiftyTwoWeekHigh'), x.get('regularMarketTime')
            if not (hi and h52 and t) or qdate(t, c['tz']) != sess: continue
            if hi >= h52 * 0.999:
                cand.append(x)
        cand.sort(key=lambda x: x.get('marketCap') or 0, reverse=True)
        print(m, 'universe', len(rows), 'quote-candidates', len(cand))
        posts = []
        for x in cand:
            if len(posts) >= c.get('topn', TOPN): break
            s = x['symbol']
            tk = yf.Ticker(s)
            full = tk.history(period='max', auto_adjust=False).dropna(subset=['Open', 'High', 'Low', 'Close'])
            if len(full) < 241: continue                          # 상장 1년 미만 제외
            full.index = full.index.tz_localize(None)
            full = full[(full[['Open', 'High', 'Low', 'Close']] > 0).all(axis=1)]     # 0·결측 봉 제거(야후 당일 봉 Open=0 등)
            fixed_chg = None
            if full.index[-1].date() < sess:                       # 당일 봉 누락 시 시세로 보정
                prev_c = float(full['Close'].iloc[-1])
                pc_ = x.get('regularMarketPreviousClose') or prev_c       # 시세의 전일 종가(이력이 부실한 종목 대비)
                c_ = x.get('regularMarketPrice') or pc_
                o_ = x.get('regularMarketOpen') or pc_                    # 시가가 0/None이면 전일 종가로 대체
                h_ = max(x.get('regularMarketDayHigh') or 0, o_, c_)
                l_ = min(v for v in (x.get('regularMarketDayLow'), o_, c_) if v and v > 0)   # 시세 Low가 0/None이면 제외
                full.loc[pd.Timestamp(sess)] = [o_, h_, l_, c_, c_, x.get('regularMarketVolume') or 0] + [0] * (full.shape[1] - 6)
                fixed_chg = x.get('regularMarketChangePercent') or (c_ / pc_ - 1) * 100
            if full.index[-1].date() != sess: continue
            isnew, streak = streak_and_flags(full['High'])
            if not isnew: continue
            ath = bool(full['High'].iloc[-1] >= full['High'].iloc[:-1].max())
            info = tk.info
            if info.get('industry') == 'Shell Companies': continue
            last = full.iloc[-1]
            posts.append(dict(
                sym=s, code=s.split('.')[0], exchange=EXNAME.get(x.get('exchange'), x.get('exchange')), market=m,
                name_en=info.get('shortName') or x.get('shortName'), long_name=info.get('longName'),
                display_name='', overview_ko=[],
                price=float(last.Close),
                chg=float(fixed_chg if fixed_chg is not None else (x.get('regularMarketChangePercent') or (last.Close / full['Close'].iloc[-2] - 1) * 100)),
                day_high=float(last.High),
                h52=float(full['High'].iloc[-252:].max()), streak=streak, ath=ath,
                mcap=float(x.get('marketCap') or info.get('marketCap') or 0), turnover=float(last.Close * last.Volume),
                cur=info.get('currency') or c['cur'], sector=info.get('sector'), industry=info.get('industry'),
                summary_en=info.get('longBusinessSummary', '')))
            full.iloc[-252:].to_csv(os.path.join(out, f"{s}.csv"))
        meta['status'] = f'{len(posts)}종목'
        pj = os.path.join(out, 'posts.json')
        if os.path.exists(pj):     # 같은 날 재실행: 이미 발송한 종목의 message_id·개요를 이어받아 중복 발송 방지
            try:
                old = {q['sym']: q for q in json.load(open(pj, encoding='utf-8')).get('posts', [])}
                for q in posts:
                    o = old.get(q['sym'])
                    if o:
                        for k in ('message_id', 'caption'):
                            if o.get(k): q[k] = o[k]
                        for k in ('display_name', 'overview_ko'):
                            if o.get(k) and not q.get(k): q[k] = o[k]
            except Exception as e:
                print('이전 posts.json 병합 실패:', repr(e)[:100])
        json.dump(dict(meta=meta, posts=posts), open(pj, 'w'), ensure_ascii=False, indent=1)
        print(m, sess, [p['sym'] for p in posts], '->', out)


def build_date(markets, date):
    """지정일(YYYY-MM-DD) 기준 재현: 시총 큰 순으로 일봉을 받아 신고가 종목을 위에서부터 5개 채움."""
    sess = pd.Timestamp(date).date()
    for m in markets:
        c = MKT[m]
        out = os.path.join(BASE, 'runs', f"{sess:%Y%m%d}_{m}")
        os.makedirs(out, exist_ok=True)
        rows = [x for x in screen(m) if x.get('quoteType') in (None, 'EQUITY')]
        if m == 'kr': rows = [x for x in rows if x['symbol'][:6].endswith('0')]
        rows.sort(key=lambda x: x.get('marketCap') or 0, reverse=True)
        posts, end = [], (pd.Timestamp(sess) + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        for i in range(0, len(rows), 100):
            chunk = rows[i:i + 100]
            d = yf.download([x['symbol'] for x in chunk], start=(pd.Timestamp(sess) - pd.Timedelta(days=400)).strftime('%Y-%m-%d'),
                            end=end, progress=False, group_by='ticker', auto_adjust=False, threads=True)
            for x in chunk:
                s = x['symbol']
                try: h = d[s].dropna(subset=['Open', 'High', 'Low', 'Close'])
                except KeyError: continue
                h.index = pd.to_datetime(h.index).tz_localize(None)
                if len(h) < 241 or h.index[-1].date() != sess: continue
                isnew, streak = streak_and_flags(h['High'])
                if not isnew: continue
                tk = yf.Ticker(s); info = tk.info
                if info.get('industry') == 'Shell Companies': continue
                full = tk.history(period='max', end=end, auto_adjust=False).dropna(subset=['High'])
                ath = bool(h['High'].iloc[-1] >= full['High'].iloc[:-1].max()) if len(full) > 1 else False
                last, prev = h.iloc[-1], h['Close'].iloc[-2]
                posts.append(dict(sym=s, code=s.split('.')[0], exchange=EXNAME.get(x.get('exchange'), x.get('exchange')), market=m,
                    name_en=info.get('shortName') or x.get('shortName'), long_name=info.get('longName'), display_name='', overview_ko=[],
                    price=float(last.Close), chg=float((last.Close / prev - 1) * 100), day_high=float(last.High),
                    h52=float(h['High'].iloc[-252:].max()), streak=streak, ath=ath,
                    mcap=float(x.get('marketCap') or 0) * float(last.Close) / float(x.get('regularMarketPrice') or last.Close),
                    turnover=float(last.Close * last.Volume), cur=info.get('currency') or c['cur'],
                    sector=info.get('sector'), industry=info.get('industry'), summary_en=info.get('longBusinessSummary', '')))
                h.iloc[-252:].to_csv(os.path.join(out, f"{s}.csv"))
                if len(posts) >= c.get('topn', TOPN): break
            if len(posts) >= c.get('topn', TOPN): break
        meta = dict(market=m, session=str(sess), built_at=dt.datetime.now(ZoneInfo('Asia/Seoul')).isoformat(timespec='seconds'),
                    status=f'{len(posts)}종목 (지정일 재현)')
        json.dump(dict(meta=meta, posts=posts), open(os.path.join(out, 'posts.json'), 'w'), ensure_ascii=False, indent=1)
        print(m, sess, [p['sym'] for p in posts], '->', out)


# ---------- 렌더링 ----------
def krw(v):
    return f'{v/1e12:,.1f}조' if v >= 1e12 else f'{v/1e8:,.0f}억'


def money(v, cur, F):
    if cur == 'KRW':
        return f'{krw(v)}원'
    s = {'USD': '$', 'JPY': '¥'}[cur]
    f = f'{s}{v/1e12:,.2f}T' if v >= 1e12 else (f'{s}{v/1e9:,.1f}B' if v >= 1e9 else f'{s}{v/1e6:,.0f}M')
    return f'{f} ({krw(v*F[cur])}원)'


def pfmt(v, cur):
    return f'{v:,.0f}원' if cur == 'KRW' else (f'¥{v:,.0f}' if cur == 'JPY' else f'${v:,.2f}')


def chart(p, csv, out, asof):
    import matplotlib, mplfinance as mpf
    matplotlib.use('Agg')
    import glob
    from matplotlib import font_manager as fm
    for f in glob.glob('/usr/share/fonts/**/NotoSansCJK*', recursive=True) + glob.glob('/usr/share/fonts/**/NotoSansKR*', recursive=True):
        try: fm.fontManager.addfont(f)
        except Exception: pass
    names = {f.name for f in fm.fontManager.ttflist}
    cjk = next((n for n in ['Noto Sans CJK KR', 'Noto Sans KR', 'Noto Sans CJK JP', 'Noto Sans CJK SC'] if n in names), 'DejaVu Sans')
    FAM = [cjk, 'DejaVu Sans']
    matplotlib.rcParams['font.family'] = FAM
    x = pd.read_csv(csv, index_col=0, parse_dates=True)
    bad = ~(x[['Open', 'High', 'Low', 'Close']] > 0).all(axis=1)       # 0·결측 값이 있는 봉은 종가로 대체
    for col in ('Open', 'High', 'Low'):
        x.loc[bad, col] = x.loc[bad, 'Close']
    x = x[x['Close'] > 0]
    dec = 0 if p['cur'] in ('KRW', 'JPY') else 2
    h52, last, chg = x['High'].max(), x['Close'].iloc[-1], p['chg']
    UP, DN = '#16a34a', '#dc2626'
    mc = mpf.make_marketcolors(up=UP, down=DN, edge='inherit', wick='inherit', volume='#d1d5db')
    st = mpf.make_mpf_style(marketcolors=mc, facecolor='white', figcolor='white', gridstyle='-', gridcolor='#f1f3f5', gridaxis='horizontal',
        y_on_right=True, mavcolors=['#f59e0b'], rc={'font.family': FAM, 'xtick.labelsize': 8.5,
        'ytick.labelsize': 8.5, 'xtick.color': '#6b7280', 'ytick.color': '#6b7280', 'axes.edgecolor': 'white', 'axes.linewidth': 0})
    fig, ax = mpf.plot(x, type='candle', style=st, volume=True, mav=(20,), datetime_format='%y.%m', xrotation=0, figsize=(9, 5.6),
        returnfig=True, ylabel='', ylabel_lower='', panel_ratios=(4, 1),
        update_width_config=dict(candle_linewidth=0.8, candle_width=0.6, volume_width=0.6),
        scale_padding=dict(left=0.35, right=0.9, top=1.5, bottom=0.5))
    pa = ax[0]
    pa.axhline(h52, color='#2563eb', lw=0.9, ls=(0, (4, 3)))
    pa.annotate(f'52W High {h52:,.{dec}f}', xy=(0.0, h52), xycoords=('axes fraction', 'data'), xytext=(4, 4),
        textcoords='offset points', fontsize=8, color='#2563eb')
    pa.annotate(f'{last:,.{dec}f}', xy=(1.0, last), xycoords=('axes fraction', 'data'), xytext=(3, 0), textcoords='offset points',
        va='center', ha='left', fontsize=8, color='white', fontweight='bold',
        bbox=dict(boxstyle='square,pad=0.25', fc=UP if chg >= 0 else DN, ec='none'), annotation_clip=False)
    for a in ax:
        a.yaxis.offsetText.set_visible(False); a.set_ylabel(''); a.tick_params(length=0)
        for sp in a.spines.values(): sp.set_visible(False)
    for c_ in list(ax[2].collections) + list(ax[2].patches): c_.remove()
    vc = np.where(x['Close'].values >= x['Open'].values, '#86efac', '#fca5a5')
    ax[2].bar(np.arange(len(x)), x['Volume'].values, width=0.7, color=vc, linewidth=0)
    ax[2].set_ylim(0, x['Volume'].max() * 1.05); ax[2].set_yticks([])
    pa.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:,.0f}'))
    lo, hi = pa.get_ylim()
    pa.set_yticks([t for t in pa.get_yticks() if lo <= t <= hi and abs(t - h52) > (hi - lo) * .04 and abs(t - last) > (hi - lo) * .04])
    sign = '+' if chg >= 0 else ''
    fig.text(0.04, 0.95, p['display_name'] or p['name_en'], ha='left', va='center', fontsize=15, fontweight='bold', color='#111827')
    fig.text(0.04, 0.905, f"{p['exchange']} {p['code']}  ·  {asof}  ·  {sign}{chg:.1f}%  ·  1Y Daily, MA20", ha='left', va='center',
        fontsize=9, color='#6b7280')
    fig.text(0.985, 0.02, 'Even Research  |  Data: Yahoo Finance', ha='right', fontsize=7, color='#9ca3af')
    fig.savefig(out, dpi=140, facecolor='white')
    matplotlib.pyplot.close(fig)


from html import escape as esc


def caption(p, F):
    name = p['display_name'] or p['name_en']
    sign = '+' if p['chg'] >= 0 else ''
    sec, ind = p.get('sector') or '-', p.get('industry') or '-'
    sk, ik = SECTOR_KO.get(sec, p.get('sector_ko') or sec), INDUSTRY_KO.get(ind, p.get('industry_ko') or ind)
    if p['ath']:
        hl = '상장 이후 최고가 돌파'
    elif p['streak'] >= 2:
        hl = f"52주 신고가 {p['streak']}거래일 연속"
    else:
        hl = '52주 신고가 첫 돌파'
    if p['ath'] and p['streak'] >= 2:
        hl += f" ({p['streak']}거래일 연속)"
    import re
    tag = re.sub(r'[^0-9A-Za-z가-힣]', '', name)
    lines = [
        f"<b>{esc(name)}</b> <code>{p['code']}</code>",
        f"{MKT[p['market']]['flag']} {p['exchange']}  |  {pfmt(p['price'], p['cur'])}  ({sign}{p['chg']:.1f}%)",
        '',
        f"<b>‼️{hl}</b>",
        '',
        f"업종 : {esc(sk)} <i>{esc(sec)}</i>",
        f"섹터 : {esc(ik)} <i>{esc(ind)}</i>",
        f"시가총액 : {money(p['mcap'], p['cur'], F)}",
        f"거래대금 : {money(p['turnover'], p['cur'], F)}",
    ]
    if p.get('overview_ko'):
        lines += ['', '<b>[Company Brief]</b>'] + [f'· {esc(b)}' for b in p['overview_ko']]
    lines += ['', '', 'Telegram: https://t.me/evenresearch', '', f"#52주신고가 #{tag}"]
    return '\n'.join(lines)


def send(rundir, dry=False):
    import requests
    path = os.path.join(rundir, 'posts.json')
    D = json.load(open(path, encoding='utf-8'))
    posts = D['posts']
    if not posts:
        print('신고가 종목 없음 또는 휴장 → 발송 안 함:', D['meta'].get('status')); return
    E, F = env(), fx()
    asof = D['meta']['session']
    for p in posts:
        if p.get('message_id'):
            print('이미 발송:', p['sym']); continue
        png = os.path.join(rundir, f"{p['sym']}.png")
        chart(p, os.path.join(rundir, f"{p['sym']}.csv"), png, asof)
        cap = caption(p, F)
        p['caption'] = cap
        if dry:
            print(cap, '\n---'); continue
        with open(png, 'rb') as f:
            r = requests.post(f"https://api.telegram.org/bot{E['TELEGRAM_BOT_TOKEN']}/sendPhoto",
                data={'chat_id': E['TELEGRAM_CHAT_ID'], 'caption': cap, 'parse_mode': 'HTML'}, files={'photo': f}, timeout=60).json()
        p['message_id'] = (r.get('result') or {}).get('message_id')
        print(p['sym'], r.get('ok'), r.get('description', ''), p['message_id'])
        json.dump(D, open(path, 'w'), ensure_ascii=False, indent=1)
        time.sleep(1.5)
    json.dump(D, open(path, 'w'), ensure_ascii=False, indent=1)



# ───────────── Company Brief 자동 작성 (Claude API, 기본 Haiku 5.5) ─────────────
BRIEF_PROMPT = """너는 증권사 리서치센터 애널리스트다. 아래 종목들의 사업개요(summary)만 근거로 텔레그램 게시용 기업 브리프를 작성하라.

규칙
- overview_ko: 정확히 3줄, 각 줄 35자 이내, 명사형 종결(마침표 없음).
  1줄: 회사 정체성(업종 내 위상·그룹·상장 형태). 2줄: 주요 사업·제품 '~ 영위'. 3줄: 실적을 좌우하는 변수 '~가 실적 변수'.
- display_name: 한국 종목은 한글 종목명, 일본·미국 종목은 통용 영문명(Inc, Co Ltd, Corporation, Holdings 등 접미사 제거).
- summary는 영문 사업개요이거나, 한국 종목은 [DART 사업보고서 사업의 개요]·[네이버 금융 기업개요] 발췌일 수 있다. 출처가 여럿이면 DART를 우선하고 네이버는 보조로 참고한다.
- summary에 없는 수치·사실·전망은 쓰지 않는다. 추측 금지.

예시
{"sym": "180640.KS", "display_name": "한진칼", "overview_ko": ["한진그룹 지주회사, 대한항공 최대주주", "항공 관련 자회사 지배와 호텔·관광·부동산 임대 영위", "대한항공 지분가치와 자회사 실적이 실적 변수"]}
{"sym": "4503.T", "display_name": "Astellas Pharma", "overview_ko": ["일본 대형 제약사, 글로벌 전문의약품 기업", "전립선암 치료제 XTANDI 등 항암제 중심 사업 영위", "주력 신약 매출 성장, 특허 만료 영향이 실적 변수"]}

출력: JSON 배열만, 설명 없이. [{"sym": "...", "display_name": "...", "overview_ko": ["...", "...", "..."]}, ...]

종목:
"""


def kr_name(code):
    """한투 API 종목기본정보로 한글 약칭 조회 (실패 시 None)."""
    try:
        sys.path.insert(0, os.path.join(BASE, '..', 'night_bot'))
        import night as N
        o = N.get('/uapi/domestic-stock/v1/quotations/search-stock-info', 'CTPF1002R',
                  {'PRDT_TYPE_CD': '300', 'PDNO': code}).get('output') or {}
        return (o.get('prdt_abrv_name') or '').strip() or None
    except BaseException as e:
        print('한글명 조회 실패', code, repr(e)[:120]); return None


def brief(rundir):
    import re
    path = os.path.join(rundir, 'posts.json')
    D = json.load(open(path, encoding='utf-8'))
    todo = [p for p in D['posts'] if not p.get('overview_ko')]
    if not todo:
        print('브리프 작성 대상 없음'); return
    E = env()
    for p in todo:
        if p['market'] == 'kr' and not p.get('display_name'):
            p['display_name'] = kr_name(p['code']) or ''
    # 한국 종목: 야후 영문 개요가 없거나 짧으면 DART 사업의 개요 + 네이버 기업개요로 보강
    try:
        import kr_profile
        for p in todo:
            if p['market'] == 'kr' and len((p.get('summary_en') or '').strip()) < 200:
                fb = kr_profile.fallback_text(p['code'], E.get('DART_API_KEY'))
                if fb:
                    p['summary_en'] = ((p.get('summary_en') or '') + '\n' + fb).strip()
                    print('개요 보강(DART/네이버):', p['sym'], len(fb), '자')
                else:
                    print('개요 보강 실패(원문 없음):', p['sym'])
    except Exception as e:
        print('개요 보강 오류:', repr(e)[:120])
    if 'ANTHROPIC_API_KEY' not in E:
        print('ANTHROPIC_API_KEY 없음 → 브리프 없이 발송')
    else:
        import anthropic
        items = [dict(sym=p['sym'], market=p['market'], name_en=p['name_en'], long_name=p.get('long_name'),
                      kr_name=p.get('display_name') or None, sector=p.get('sector'), industry=p.get('industry'),
                      summary=(p.get('summary_en') or '')[:2200]) for p in todo]
        try:
            r = anthropic.Anthropic(api_key=E['ANTHROPIC_API_KEY']).messages.create(
                model=E.get('BRIEF_MODEL', 'claude-haiku-5-5'), max_tokens=3000,
                messages=[{'role': 'user', 'content': BRIEF_PROMPT + json.dumps(items, ensure_ascii=False, indent=1)}])
            t = ''.join(b.text for b in r.content if b.type == 'text')
            out = {x['sym']: x for x in json.loads(re.search(r'\[.*\]', t, re.S).group(0))}
            print('브리프 토큰', r.usage.input_tokens, r.usage.output_tokens)
        except Exception as e:
            print('브리프 작성 실패 → 브리프 없이 발송:', repr(e)[:200]); out = {}
        for p in todo:
            x = out.get(p['sym'])
            if not x: continue
            if not p.get('display_name'):
                p['display_name'] = (x.get('display_name') or '').strip()
            p['overview_ko'] = [str(b).strip() for b in (x.get('overview_ko') or [])][:3]
    json.dump(D, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    for p in todo:
        print(p['sym'], p.get('display_name'), p.get('overview_ko'))


def run(markets, dry=False):
    """build → brief → send (GitHub Actions용 한 번에 실행)."""
    build(markets)
    today_kst = dt.datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d')
    for m in markets:
        rd = os.path.join(BASE, 'runs', f'{today_kst}_{m}')
        if not os.path.exists(os.path.join(rd, 'posts.json')): continue
        brief(rd)
        send(rd, dry=dry)


if __name__ == '__main__':
    cmd = sys.argv[1]
    if cmd == 'build':
        build(sys.argv[2:])
    elif cmd == 'build-date':
        build_date(sys.argv[3:], sys.argv[2])
    elif cmd == 'send':
        send(sys.argv[2], dry='--dry' in sys.argv)
    elif cmd == 'brief':
        brief(sys.argv[2])
    elif cmd == 'run':
        run([m for m in sys.argv[2:] if m in MKT], dry='--dry' in sys.argv)
