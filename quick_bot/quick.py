"""서울 대단지 급매 포착 (리치고 매물 호가 × 국토부 실거래) → 신고가와 같은 텔레그램 채널로 발송
사용법
  python quick.py test [--send]     # 세대수 상위 20곳만 (접속·매칭·포착 확인)
  python quick.py full [--send]     # targets.csv 전체 (1,000세대 이상)
포착 기준 (전용 58~60.5㎡·83~85.5㎡, 매물 3건 이상)
  대단지는 최저 호가가 실거래 평균보다 9~13% 낮은 것이 보통이라(2026-12-22 상위 20곳 점검) 아래를 모두 만족해야 포착한다.
  ① 최저 호가 ≤ 리치고 '저층' 급매 기준가  — 최저가 매물의 층을 알 수 없어 가장 낮은 저층 기준을 쓴다
  ② 최근 3개 계약월 중개거래 평균보다 10% 이상 낮고, 그 기간 최저 실거래가보다도 낮음
     (거래 3건 미만이면 리치고 추정 시세보다 12% 이상 낮음)
  한 번 알린 평형은 최저 호가가 더 내려갈 때만 다시 알린다.
비교: apt_bot/state/seen_*.csv(최근 3개 계약월 국토부 신고분)의 중개거래 평균
상태(quick_bot/state)는 저장소에 커밋하지 않고 Actions 캐시에만 둔다.
"""
import os, sys, re, csv, glob, json, time, html, datetime as dt, urllib.request, urllib.error
from collections import defaultdict
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.environ.get('QUICK_STATE') or os.path.join(BASE, 'state')
SEEN = os.environ.get('QUICK_SEEN') or os.path.join(BASE, '..', 'apt_bot', 'state')
KST = ZoneInfo('Asia/Seoul')
URL = 'https://m.richgo.ai/api/mcp'
GAP = 1.3
SIZES = [(58.0, 60.5), (83.0, 85.5)]
MIN_LIST, MIN_TRADES, CUT, CUT_EST, SUSPECT, TOP = 3, 3, 0.10, 0.12, 0.15, 20
GU = {'11110': '종로구', '11140': '중구', '11170': '용산구', '11200': '성동구', '11215': '광진구', '11230': '동대문구',
      '11260': '중랑구', '11290': '성북구', '11305': '강북구', '11320': '도봉구', '11350': '노원구', '11380': '은평구',
      '11410': '서대문구', '11440': '마포구', '11470': '양천구', '11500': '강서구', '11530': '구로구', '11545': '금천구',
      '11560': '영등포구', '11590': '동작구', '11620': '관악구', '11650': '서초구', '11680': '강남구', '11710': '송파구', '11740': '강동구'}
_sid, _n = None, 0


def log(*a):
    print(dt.datetime.now(KST).strftime('%H:%M:%S'), *a, flush=True)


# ───────────── 리치고 MCP ─────────────
def rpc(method, params=None, notify=False):
    global _sid, _n
    _n += 1
    body = {'jsonrpc': '2.0', 'method': method}
    if params is not None: body['params'] = params
    if not notify: body['id'] = _n
    h = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
    if _sid: h['Mcp-Session-Id'] = _sid
    with urllib.request.urlopen(urllib.request.Request(URL, json.dumps(body).encode(), h), timeout=40) as r:
        _sid = r.headers.get('Mcp-Session-Id') or _sid
        raw = r.read().decode('utf-8', 'replace')
    if notify or not raw.strip(): return None
    msg = json.loads(raw) if raw.lstrip().startswith('{') else json.loads([l[5:].strip() for l in raw.splitlines() if l.startswith('data:')][-1])
    if 'error' in msg: raise RuntimeError(msg['error'])
    return msg.get('result')


def connect():
    rpc('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {}, 'clientInfo': {'name': 'quick-bot', 'version': '1'}})
    rpc('notifications/initialized', notify=True)


def tool(name, args):
    for i in range(3):
        try:
            res = rpc('tools/call', {'name': name, 'arguments': args})
            time.sleep(GAP)
            txt = ''.join(c.get('text', '') for c in (res or {}).get('content', []) if c.get('type') == 'text')
            return json.loads(txt) if txt.strip().startswith('{') else None
        except Exception as e:
            if i == 2:
                log(f'  ! {name} {args}: {type(e).__name__} {str(e)[:120]}'); return None
            time.sleep(GAP * (3 + 4 * i))


# ───────────── 단지 매칭 ─────────────
def norm(s):
    return re.sub(r'(아파트|\s|\(.*?\))', '', s or '')


def find(t):
    """국토부 단지 → 리치고 단지. 같은 구 결과만 받고, 이름이 여럿 걸리면 완전 일치만 인정."""
    gu, n = GU[t['sgg']], t['name']
    base = re.sub(r'\(.*?\)', '', n).strip()
    for q in dict.fromkeys([n, base, re.sub(r'\d+단지$', '', base).strip(), f"{t['dong']} {base}"]):
        hits = [h for h in (tool('search_apartments', {'query': q[:40]}) or {}).get('results', []) if gu in (h.get('address') or '')]
        same = [h for h in hits if norm(h['name']) in (norm(n), norm(q))]
        pick = same if len(same) == 1 else (hits if len(hits) == 1 else [])
        if pick: return pick[0]['danji_id']
    return None


def same_place(ts, ov):
    """동 이름과 세대수로 매칭을 다시 확인 (다른 단지에 잘못 붙는 것 방지)."""
    jibun, hh = (ov.get('address') or {}).get('jibun') or '', ov.get('households') or 0
    return any(t['dong'] in jibun and abs(hh - int(t['hh'])) <= 0.3 * int(t['hh']) for t in ts)


# ───────────── 실거래 ─────────────
def load_trades():
    T = defaultdict(list)
    for f in glob.glob(os.path.join(SEEN, 'seen_*.csv')):
        for r in list(csv.reader(open(f, encoding='utf-8')))[1:]:
            p = r[0].split('|')
            if len(p) == 7 and p[6] == 'A':                         # 중개거래만
                T[p[0]] += [(float(p[2]), int(p[4]), int(p[5]))] * int(r[1])
    return T


def recent(T, seqs, lo, hi):
    x = [(ymd, amt) for s in seqs for a, ymd, amt in T.get(s, []) if lo - 0.5 <= a <= hi + 0.5]
    return (round(sum(a for _, a in x) / len(x)), len(x), min(a for _, a in x)) if x else (None, 0, None)


# ───────────── 포착 ─────────────
def rng(s):
    v = [float(x) for x in re.findall(r'\d+(?:\.\d+)?', s or '')]
    return (min(v), max(v)) if v else None


def cheap(low, est, avg, cnt, tmin):
    """실거래(부족하면 추정 시세) 대비 충분히 낮은가"""
    if cnt >= MIN_TRADES: return low <= avg * (1 - CUT) and low < tmin
    return bool(est) and low <= est * (1 - CUT_EST)


def scan(targets, S, T):
    ids, told = S.setdefault('ids', {}), S.setdefault('told', {})
    groups, miss = defaultdict(list), []
    for t in targets:
        if t['aptSeq'] not in ids: ids[t['aptSeq']] = find(t)
        if ids[t['aptSeq']]: groups[ids[t['aptSeq']]].append(t)
        else: miss.append(t)
    hits, n_ok, n_sz, asof, place, seen, still = [], 0, 0, '', {}, set(), set()
    for did, ts in groups.items():
        ov = tool('get_apartment_overview', {'danji_id': did})
        if not ov: continue
        if not same_place(ts, ov):
            miss += ts
            for t in ts: ids[t['aptSeq']] = None
            continue
        n_ok += 1
        for t in ts: place[t['dong'], t['hh']] = did
        # 한 단지가 국토부에 여러 이름으로 나뉜 경우(미륭·미성·삼호3 등): 동·세대수가 같으면 같은 단지로 보고 실거래를 합친다
        ts = [t for t in targets if (t['dong'], t['hh']) in {(x['dong'], x['hh']) for x in ts}]
        for u in ov.get('pyeongs', []):
            r, sl, est = rng(u.get('private_area_m2')), u.get('sale_listings') or {}, u.get('richgo_sale_price_manwon')
            low = sl.get('asking_min_manwon')
            if not r or not any(a <= r[0] and r[1] <= b for a, b in SIZES) or not low or (sl.get('count') or 0) < MIN_LIST: continue
            n_sz += 1
            asof = max(asof, sl.get('as_of') or '')
            k = f"{did}|{int(r[0])}"
            avg, cnt, tmin = recent(T, [t['aptSeq'] for t in ts], *r)
            seen.add(k)
            if not cheap(low, est, avg, cnt, tmin): continue
            still.add(k)
            if told.get(k) and low >= told[k]: continue               # 이미 알린 가격이면 반복하지 않음
            fa = tool('get_fair_asking_price', {'danji_id': did, 'pyeong': u['pyeong']}) or {}
            band = next((b for b in (fa.get('fair_asking_price') or {}).get('bands', []) if b['band'] == '저층'), {}) if fa.get('pyeong') == u['pyeong'] else {}
            quick = band.get('quick_sale_from_manwon')
            if not quick or low > quick: continue
            hits.append(dict(did=did, name=ov['name'], gu=GU[ts[0]['sgg']], dong=ts[0]['dong'], hh=ov['households'], py=u['pyeong'], ar=int(r[0]),
                             low=low, quick=quick, est=est, n=sl['count'], avg=avg, cnt=cnt, tmin=tmin, prev=told.get(k)))
            told[k] = low
    for k in seen - still: told.pop(k, None)      # 싼 매물이 사라진 면적은 다음에 다시 나오면 새로 알림
    miss = [t['name'] for t in miss if (t['dong'], t['hh']) not in place]
    hits.sort(key=lambda h: h['low'] / (h['avg'] if h['cnt'] >= MIN_TRADES else h['est']))
    return hits, dict(danji=len(groups), ok=n_ok, sizes=n_sz, miss=miss, asof=asof)


# ───────────── 게시물 ─────────────
def won(v):
    return f'{v / 10000:.2f}'.rstrip('0').rstrip('.') + '억'


def render(hits, st, today):
    e = html.escape
    out = [f"🔻 <b>서울 대단지 급매 포착</b> | {today:%m.%d}({'월화수목금토일'[today.weekday()]})\n"
           f"- {st['ok']}개 단지 · {st['sizes']}개 평형 점검, <b>{len(hits)}건 포착</b>"]
    for h in hits[:TOP]:
        if h['cnt'] >= MIN_TRADES:
            cmp_ = f"실거래 평균 {won(h['avg'])}({h['cnt']}건) 대비 <b>{(h['low'] / h['avg'] - 1) * 100:.1f}%</b> · 최저 실거래 {won(h['tmin'])}"
        else:
            cmp_ = f"리치고 추정 시세 {won(h['est'])} 대비 <b>{(h['low'] / h['est'] - 1) * 100:.1f}%</b> (최근 실거래 {h['cnt']}건)"
        s = (f"▼ <b>{e(h['name'])}</b> {h['py']}평(전용 {h['ar']}㎡) 최저 호가 <b>{won(h['low'])}</b>" + (f" (이전 {won(h['prev'])})" if h['prev'] else '') +
             f"\n   {h['gu']} {e(h['dong'])} · {h['hh']:,}세대 · 매물 {h['n']}건\n   {cmp_}\n"
             f"   급매 기준(저층) {won(h['quick'])} · <a href=\"https://m.richgo.ai/realty/danji/{h['did']}?pyeongType={h['py']}\">단지 보기</a>")
        if h['low'] < h['est'] * (1 - SUSPECT): s += '\n   ⚠️ 추정 시세보다 15% 이상 낮음 — 세 낀 매물·특수 조건·입력 오류 확인'
        out.append(s)
    if len(hits) > TOP: out.append(f'외 {len(hits) - TOP}건은 할인율이 낮아 생략')
    out.append(f"※ 호가·급매 기준: 리치고(m.richgo.ai, 매물 {st['asof'] or '-'} 기준, 급매 기준은 추정치) · 실거래: 국토부 최근 3개 계약월 중개거래 · 최저가 매물의 동·층은 미확인")
    msgs, cur = [], ''
    for b in out:
        if cur and len(cur) + len(b) > 3500: msgs.append(cur); cur = ''
        cur = f'{cur}\n\n{b}' if cur else b
    return msgs + [cur]


def chat_id(raw):
    """apt_bot/apt.py의 chat_id와 같은 규칙: '#', 공백, 따옴표를 걷어내고 -100… 형식으로 맞춘다."""
    c = (raw or '').strip().strip('\'"')
    d = ''.join(ch for ch in c if ch.isdigit())
    if c.startswith('@') or not d: return c
    return '-' + d if d.startswith('100') and len(d) >= 13 else '-100' + d


def send(msgs):
    tok, chat = (os.environ.get('APT_BOT_TOKEN') or '').strip(), chat_id(os.environ.get('APT_CHAT_ID'))
    if not (tok and chat): raise SystemExit('APT_BOT_TOKEN·APT_CHAT_ID 없음')
    ids = []
    for m in msgs:
        body = json.dumps(dict(chat_id=chat, text=m, parse_mode='HTML', disable_web_page_preview=True)).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(f'https://api.telegram.org/bot{tok}/sendMessage', body, {'Content-Type': 'application/json'}), timeout=30) as r:
                ids.append(json.loads(r.read())['result']['message_id'])
        except urllib.error.HTTPError as ex:
            raise SystemExit('텔레그램 발송 실패: ' + ex.read().decode('utf-8', 'replace')[:200])
        time.sleep(1.2)
    return ids


def main(mode, do_send):
    try:
        connect()
    except Exception as ex:
        raise SystemExit(f'리치고 접속 실패: {type(ex).__name__} {str(ex)[:200]}')
    log('리치고 접속 성공')
    targets = list(csv.DictReader(open(os.path.join(BASE, 'targets.csv'), encoding='utf-8')))
    if mode == 'test': targets = targets[:20]
    sp = os.path.join(STATE, 'state.json')
    S = json.load(open(sp, encoding='utf-8')) if mode == 'full' and os.path.exists(sp) else {}
    t0 = time.time()
    hits, st = scan(targets, S, load_trades())
    log(f"대상 {len(targets)} · 리치고 단지 {st['danji']} · 확인 {st['ok']} · 평형 {st['sizes']} · 포착 {len(hits)} · 매물 기준일 {st['asof']} · 호출 {_n} · {time.time() - t0:.0f}초")
    log('매칭 실패:', ', '.join(st['miss']) or '없음')
    log('포착:', ', '.join(f"{h['name']} {h['py']}평" for h in hits) or '없음')
    if not st['ok']: raise SystemExit('조회된 단지가 없습니다')
    if not hits: log('새로 포착된 급매 없음 → 발송 없음')
    elif do_send: log('채널 발송 완료 · 메시지 번호', send(render(hits, st, dt.datetime.now(KST).date())))
    if mode == 'full':
        os.makedirs(STATE, exist_ok=True)
        json.dump(S, open(sp, 'w', encoding='utf-8'), ensure_ascii=False)


if __name__ == '__main__':
    a = sys.argv[1:]
    if not a or a[0] not in ('test', 'full'): raise SystemExit(__doc__)
    main(a[0], '--send' in a)
