"""서울 아파트 신고가 알림 (국토부 실거래가 공개 API → 텔레그램 별도 채널)
사용법
  python apt.py daily [--dry] [--force]      # 매일: 기준 최고가 동기화 → 신규 신고분 판별 → 요약 게시물 발송
  python apt.py backfill                     # 2006.01~ 기준 최고가만 쌓기 (발송 없음, 중단돼도 이어서 진행)
  python apt.py preview --days 7 [--send]    # 최근 N일 계약분을 '신규'로 가정한 미리보기 (상태 저장 안 함)
  python apt.py probe                        # API 응답 필드 확인 (강남구 당월 1건)
  python apt.py check                        # 국토부 API 서버 접속 가능 여부(종료코드 0/3)
판정 기준
  - 단위: 단지(aptSeq) + 전용면적(㎡ 소수점 절사)
  - 신고가: 새로 신고된 거래의 금액이 2006.01 이후 같은 단위의 모든 기존 거래 최고가를 초과(동일가는 제외)
  - 기존 거래가 MIN_PRIOR건 미만인 단위는 제외(신축·희소 평형의 무의미한 신고가 방지)
  - 해제(취소) 신고된 거래는 기준 최고가·신규 판별 모두에서 제외
  - '새로 신고된 거래' = 최근 3개 계약월을 매일 다시 받아 전날까지 본 목록과 비교해 새로 나타난 건
    (API에 신고일 항목이 없어 계약일이 아닌 '공개 시점' 기준으로 잡는다)
환경변수: MOLIT_API_KEY(공공데이터포털 일반 인증키), APT_CHAT_ID, APT_BOT_TOKEN(신고가 채널 전용 봇, 없으면 TELEGRAM_BOT_TOKEN),
          [TELEGRAM_BOT_TOKEN + ALERT_CHAT_ID: 개인 알림은 기존 봇으로 발송]
"""
import os, sys, csv, json, time, html, datetime as dt
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote
from zoneinfo import ZoneInfo
import requests

BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.environ.get('APT_STATE') or os.path.join(BASE, 'state')
KST = ZoneInfo('Asia/Seoul')
URL = 'https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev'
START_YM = 200601          # 실거래가 공개 시작
WINDOW = 3                 # 매일 다시 받는 계약월 수 (당월 포함)
MIN_PRIOR = 3              # 기존 거래 최소 건수
WD = '월화수목금토일'
GU = {'11110': '종로구', '11140': '중구', '11170': '용산구', '11200': '성동구', '11215': '광진구',
      '11230': '동대문구', '11260': '중랑구', '11290': '성북구', '11305': '강북구', '11320': '도봉구',
      '11350': '노원구', '11380': '은평구', '11410': '서대문구', '11440': '마포구', '11470': '양천구',
      '11500': '강서구', '11530': '구로구', '11545': '금천구', '11560': '영등포구', '11590': '동작구',
      '11620': '관악구', '11650': '서초구', '11680': '강남구', '11710': '송파구', '11740': '강동구'}
CALLS = 0


class Quota(Exception):
    pass


def log(*a):
    print(dt.datetime.now(KST).strftime('%H:%M:%S'), *a, flush=True)


def load_env():
    p = os.path.join(BASE, '..', '.env')          # PC 실행용: .env가 있으면 빈 환경변수만 채움
    if os.path.exists(p):
        for l in open(p, encoding='utf-8'):
            if '=' in l and not l.lstrip().startswith('#'):
                k, v = l.strip().split('=', 1)
                os.environ.setdefault(k, v)


# ───────────────────────── 월 계산 ─────────────────────────
def ym_add(ym, n):
    y, m = divmod(ym, 100)
    k = y * 12 + (m - 1) + n
    return (k // 12) * 100 + k % 12 + 1


def window(today):
    cur = today.year * 100 + today.month
    return [ym_add(cur, -i) for i in range(WINDOW - 1, -1, -1)]


# ───────────────────────── 국토부 API ─────────────────────────
def _key():
    k = (os.environ.get('MOLIT_API_KEY') or os.environ.get('DATA_GO_KR_KEY') or '').strip()
    if not k:
        raise SystemExit('MOLIT_API_KEY 없음 — 공공데이터포털 "국토교통부_아파트 매매 실거래가 상세 자료" 인증키를 Secret으로 등록하세요')
    return unquote(k) if '%' in k else k          # 인코딩 키가 들어와도 이중 인코딩되지 않게


class _LegacyTLS(requests.adapters.HTTPAdapter):
    """공공데이터포털 서버는 구형 TLS 설정이라 최신 OpenSSL(깃허브 러너)에서 핸드셰이크가 거부될 수 있다 → 보안 수준을 낮춰 접속."""
    def init_poolmanager(self, *a, **k):
        import ssl
        ctx = ssl.create_default_context()
        try:
            ctx.set_ciphers('DEFAULT@SECLEVEL=1')
        except ssl.SSLError:
            pass
        ctx.options |= getattr(ssl, 'OP_LEGACY_SERVER_CONNECT', 0x4)
        k['ssl_context'] = ctx
        return super().init_poolmanager(*a, **k)


SES = requests.Session()
SES.mount('https://', _LegacyTLS(pool_maxsize=10))
SES.headers['User-Agent'] = 'Mozilla/5.0 (apt-bot)'


def _safe(e):
    """오류 문구에서 주소·인증키를 지운다(공개 저장소 로그에 키가 남지 않게)."""
    c = e
    while getattr(c, '__cause__', None) or getattr(c, '__context__', None):
        c = c.__cause__ or c.__context__
    reason = getattr(getattr(e, 'args', [None])[0] if e.args else None, 'reason', None) or c
    txt = f'{type(e).__name__}: {type(reason).__name__} {reason}'
    k = os.environ.get('MOLIT_API_KEY') or ''
    for bad in (k, unquote(k), requests.utils.quote(unquote(k), safe='')):
        if bad:
            txt = txt.replace(bad, '***')
    import re
    return re.sub(r'serviceKey=[^&\s)]+', 'serviceKey=***', txt)[:300]


def _get(params):
    return SES.get(URL, params=params, timeout=(15, 60))


def run_check():
    """이 실행 환경에서 국토부 API 서버에 접속되는지 확인. 깃허브 러너는 IP 대역에 따라 접속이 막히는 경우가 있다.
    접속되면 종료코드 0, 막혀 있으면 3."""
    import socket
    for i in range(3):
        try:
            socket.create_connection(('apis.data.go.kr', 443), timeout=8).close()
            log('국토부 API 서버 접속 가능'); return
        except OSError as e:
            log(f'접속 시도 {i + 1}/3 실패: {type(e).__name__}')
            time.sleep(3)
    log('BLOCKED 이 러너에서는 apis.data.go.kr 접속 불가')
    sys.exit(3)


def _page(gu, ym, page):
    global CALLS
    last = None
    for i in range(5):
        try:
            CALLS += 1
            r = _get(dict(serviceKey=_key(), LAWD_CD=gu, DEAL_YMD=ym, pageNo=page, numOfRows=1000))
            if r.status_code == 429:
                raise Quota('일일 호출 한도 초과 (HTTP 429)')
            if r.status_code in (401, 403):
                raise SystemExit(f'국토부 API 인증 오류 (HTTP {r.status_code}) — 인증키·활용신청 상태를 확인하세요')
            root = ET.fromstring(r.content)
            code = (root.findtext('.//resultCode') or root.findtext('.//returnReasonCode') or '').strip()
            msg = (root.findtext('.//resultMsg') or root.findtext('.//returnAuthMsg') or root.findtext('.//errMsg') or '').strip()
            if code in ('000', '00'):
                return root
            if code == '22' or 'LIMITED_NUMBER' in msg.upper():
                raise Quota(f'일일 호출 한도 초과 ({code} {msg})')
            if code in ('20', '30', '31', '32'):
                raise SystemExit(f'국토부 API 인증 오류 ({code} {msg}) — 인증키·활용신청 상태를 확인하세요')
            last = f'{code} {msg}'
        except (requests.RequestException, ET.ParseError) as e:
            last = _safe(e)
        time.sleep(2 * (i + 1))
    raise RuntimeError(f'국토부 API 실패 {gu} {ym} p{page}: {last}')


def _t(it, name):
    return (it.findtext(name) or '').strip()


def parse(it, gu):
    amt = _t(it, 'dealAmount').replace(',', '')
    area = _t(it, 'excluUseAr')
    y, m, d = _t(it, 'dealYear'), _t(it, 'dealMonth'), _t(it, 'dealDay')
    if not (amt.isdigit() and area and y and m and d):
        return None
    ai = int(float(area))
    apt, umd = _t(it, 'aptNm'), _t(it, 'umdNm')
    seq = _t(it, 'aptSeq') or f"{gu}-{umd}-{_t(it, 'jibun')}-{apt}"
    floor = _t(it, 'floor')
    gbn = _t(it, 'dealingGbn')
    ymd = int(y) * 10000 + int(m) * 100 + int(d)
    key = f'{seq}|{ai}'
    return dict(key=key, sgg=gu, umd=umd, apt=apt, by=_t(it, 'buildYear'), ai=ai, floor=floor, ymd=ymd, amt=int(amt),
                direct=('직' in gbn), cancel=bool(_t(it, 'cdealType') or _t(it, 'cdealDay')),
                # 동(aptDong)·등기일은 나중에 채워지는 항목이라 거래 식별키에서 뺀다
                tkey=f'{key}|{area}|{floor}|{ymd}|{amt}|{"D" if "직" in gbn else "A"}')


def fetch(gu, ym):
    out, page = [], 1
    while True:
        root = _page(gu, ym, page)
        items = root.findall('.//item')
        out += [t for t in (parse(it, gu) for it in items) if t]
        total = int(root.findtext('.//totalCount') or 0)
        if not items or page * 1000 >= total:
            return out
        page += 1


def fetch_month(ym):
    with ThreadPoolExecutor(5) as ex:
        res = list(ex.map(lambda g: fetch(g, ym), GU))
    return [t for r in res for t in r]


# ───────────────────────── 상태 ─────────────────────────
HEAD = ['key', 'sgg', 'umd', 'apt', 'by', 'amt', 'ymd', 'floor', 'n']


def p(name):
    return os.path.join(STATE, name)


def load_meta():
    return json.load(open(p('meta.json'), encoding='utf-8')) if os.path.exists(p('meta.json')) else {}


def save_meta(M):
    os.makedirs(STATE, exist_ok=True)
    json.dump(M, open(p('meta.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def load_base():
    B = {}
    if os.path.exists(p('base.csv')):
        for r in csv.DictReader(open(p('base.csv'), encoding='utf-8')):
            r['amt'], r['ymd'], r['n'] = int(r['amt']), int(r['ymd']), int(r['n'])
            B[r['key']] = r
    return B


def save_base(B):
    os.makedirs(STATE, exist_ok=True)
    with open(p('base.csv'), 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(HEAD)
        for k in sorted(B):
            w.writerow([B[k][h] for h in HEAD])


def fold(B, trades):
    for t in trades:
        if t['cancel']:
            continue
        b = B.get(t['key'])
        if b is None:
            B[t['key']] = dict(key=t['key'], sgg=t['sgg'], umd=t['umd'], apt=t['apt'], by=t['by'], amt=t['amt'], ymd=t['ymd'], floor=t['floor'], n=1)
        else:
            b['n'] += 1
            if t['amt'] > b['amt']:
                b.update(amt=t['amt'], ymd=t['ymd'], floor=t['floor'], apt=t['apt'] or b['apt'])


def sync_base(B, M, target, minutes=150):
    """기준 최고가(base)를 target 계약월까지 한 달씩 전진. 한도·시간 초과 시 저장하고 False."""
    ym = ym_add(M['base_through'], 1) if M.get('base_through') else START_YM
    if ym > target:
        return True
    log(f'기준 최고가 동기화 {ym} → {target}')
    deadline, dirty = time.time() + minutes * 60, 0
    try:
        while ym <= target:
            if time.time() > deadline:
                log('시간 한도 → 다음 실행에서 이어서 진행'); return False
            fold(B, fetch_month(ym))          # 한 달 단위로만 반영(중간 실패 시 그 달은 버림)
            M['base_through'] = ym
            dirty += 1
            if dirty % 12 == 0:
                save_base(B); save_meta(M); log(f'  {ym}까지 완료 · 단위 {len(B):,} · 호출 {CALLS:,}')
            ym = ym_add(ym, 1)
        return True
    except Quota as e:
        log(f'{e} → {M.get("base_through")}까지 저장, 다음 실행에서 이어서 진행'); return False
    finally:
        if dirty:
            save_base(B); save_meta(M)


def load_seen(months):
    S = Counter()
    for ym in months:
        if os.path.exists(p(f'seen_{ym}.csv')):
            for r in csv.reader(open(p(f'seen_{ym}.csv'), encoding='utf-8')):
                if len(r) == 2 and r[1].isdigit():
                    S[r[0]] = int(r[1])
    return S


def save_seen(cur_by_month, months):
    os.makedirs(STATE, exist_ok=True)
    for f in os.listdir(STATE):                   # 창에서 벗어난 달 정리
        if f.startswith('seen_') and int(f[5:11]) not in months:
            os.remove(p(f))
    for ym in months:
        with open(p(f'seen_{ym}.csv'), 'w', encoding='utf-8', newline='') as f:
            w = csv.writer(f, lineterminator='\n')
            w.writerow(['tkey', 'count'])
            for k, v in sorted(cur_by_month.get(ym, {}).items()):
                w.writerow([k, v])


# ───────────────────────── 판정 ─────────────────────────
def detect(B, trades, is_new):
    """trades: 창 안의 유효 거래. is_new(t, i번째 동일건) → 신규 여부. 반환: (신규 건수, 신고가 목록)"""
    by_key, order = defaultdict(lambda: dict(old=[], new=[])), Counter()
    for t in trades:
        i = order[t['tkey']]; order[t['tkey']] += 1
        by_key[t['key']]['new' if is_new(t, i) else 'old'].append(t)
    n_new, recs = 0, []
    for key, g in by_key.items():
        if not g['new']:
            continue
        n_new += len(g['new'])
        b = B.get(key)
        prior = [(b['amt'], b['ymd'], b['floor'])] if b else []
        prior += [(t['amt'], t['ymd'], t['floor']) for t in g['old']]
        n_prior = (b['n'] if b else 0) + len(g['old'])
        if n_prior < MIN_PRIOR:
            continue
        pm = max(prior)
        c = max(g['new'], key=lambda t: (t['amt'], t['ymd']))
        if c['amt'] > pm[0]:
            recs.append(dict(c, p_amt=pm[0], p_ymd=pm[1], n_prior=n_prior, diff=c['amt'] - pm[0], rate=(c['amt'] / pm[0] - 1) * 100))
    return n_new, recs


# ───────────────────────── 게시물 ─────────────────────────
def won(v, sign=False):
    s = ('+' if v >= 0 else '-') if sign else ''
    v = abs(v)
    if v >= 10000:
        return s + f'{v / 10000:.2f}'.rstrip('0').rstrip('.') + '억'
    return s + f'{v:,}만'


def render(today, n_new, recs):
    e = html.escape
    by_gu = defaultdict(list)
    for r in recs:
        by_gu[r['sgg']].append(r)
    gus = sorted(by_gu, key=lambda g: (-len(by_gu[g]), g))
    top, up = max(recs, key=lambda r: r['amt']), max(recs, key=lambda r: r['rate'])
    name = lambda r: f"{GU[r['sgg']]} {r['apt']} {r['ai']}㎡"
    gl = ' · '.join(f"{GU[g][:-1]} {len(by_gu[g])}" for g in gus[:6]) + (f' 외 {len(gus) - 6}개 구' if len(gus) > 6 else '')
    blocks = ['\n'.join([
        f"❗ <b>서울 아파트 신고가</b> | {today:%m.%d}({WD[today.weekday()]}) 집계",
        f"- 신규 신고 {n_new:,}건 중 <b>신고가 {len(recs):,}건</b> ({len(recs) / n_new * 100:.1f}%)",
        f"- 구별: {gl}",
        f"- 최고가: {e(name(top))} {won(top['amt'])}",
        f"- 최대 상승: {e(name(up))} {won(up['diff'], True)} ({up['rate']:+.1f}%)"])]
    for g in gus:
        lines = [f"■ <b>{GU[g]}</b> ({len(by_gu[g])}건)"]
        for r in sorted(by_gu[g], key=lambda r: -r['amt']):
            d, pd = str(r['ymd']), str(r['p_ymd'])
            lines.append(f"▲ <b>{e(r['apt'])}</b> {r['ai']}㎡ {r['floor']}층 <b>{won(r['amt'])}</b> ({won(r['diff'], True)}, {r['rate']:+.1f}%)\n"
                         f"   {e(r['umd'])} · {d[4:6]}.{d[6:]} 계약 · 직전 {won(r['p_amt'])}({pd[2:4]}.{pd[4:6]})" + (' · 직거래' if r['direct'] else ''))
        blocks.append('\n'.join(lines))
    blocks.append('※ 국토부 실거래가 신고분 기준 · 단지·전용면적별 2006년 이후 최고가 경신 · 해제 거래 제외')
    # 4096자 제한 → 구 단위(길면 줄 단위)로 나눠 담기
    msgs, cur = [], ''
    for b in blocks:
        parts = [b] if len(b) <= 3800 else _split(b)
        for q in parts:
            if cur and len(cur) + len(q) + 2 > 3800:
                msgs.append(cur); cur = ''
            cur = f'{cur}\n\n{q}' if cur else q
    return msgs + [cur]


def _split(block):
    head, *rows = block.split('\n▲ ')
    out, cur = [], head
    for r in rows:
        if len(cur) + len(r) + 3 > 3800:
            out.append(cur); cur = head.replace('</b> (', '</b> 계속 (')
        cur += '\n▲ ' + r
    return out + [cur]


def tg(chat, text, token=None):
    token = token or os.environ['TELEGRAM_BOT_TOKEN']
    for i in range(4):
        try:
            r = requests.post(f'https://api.telegram.org/bot{token}/sendMessage',
                              data=dict(chat_id=chat, text=text, parse_mode='HTML', disable_web_page_preview='true'), timeout=30).json()
            if r.get('ok'):
                return r['result']['message_id']
            if r.get('error_code') == 429:
                time.sleep(r.get('parameters', {}).get('retry_after', 5) + 1); continue
            raise RuntimeError(f'텔레그램 발송 실패: {r.get("description")}')
        except requests.RequestException as ex:
            if i == 3:
                raise
            log('텔레그램 재시도', str(ex)[:80]); time.sleep(3 * (i + 1))
    raise RuntimeError('텔레그램 발송 실패(재시도 초과)')


def notify(msg):
    if os.environ.get('ALERT_CHAT_ID') and os.environ.get('TELEGRAM_BOT_TOKEN'):
        try:
            tg(os.environ['ALERT_CHAT_ID'], html.escape(msg))
        except Exception as ex:
            log('개인 알림 실패', str(ex)[:80])


def chat_id(raw):
    """채널 ID 정리: 주소창에서 복사하며 섞인 '#', 공백, 따옴표 등을 걷어내고 -100… 형식으로 맞춘다. @아이디는 그대로."""
    c = (raw or '').strip().strip('\'"')
    if not c or c.startswith('@'):
        return c
    d = ''.join(ch for ch in c if ch.isdigit())
    if not d:
        return c
    return '-' + d if d.startswith('100') and len(d) >= 13 else '-100' + d


def send(msgs, dry):
    if dry:
        for m in msgs:
            print('─' * 40 + f' DRY ({len(m)}자)\n' + m)
        return []
    chat = chat_id(os.environ.get('APT_CHAT_ID'))
    if not chat:
        raise SystemExit('APT_CHAT_ID 없음 — 신고가 채널 ID(@아이디 또는 -100…)를 Secret으로 등록하세요')
    ids = []
    for m in msgs:
        ids.append(tg(chat, m, os.environ.get('APT_BOT_TOKEN') or None)); time.sleep(1.2)
    return ids


# ───────────────────────── 실행 ─────────────────────────
def window_trades(months):
    trades = []
    for ym in months:
        trades += fetch_month(ym)
    return [t for t in trades if not t['cancel']]


def run_daily(dry, force):
    today = dt.datetime.now(KST).date()
    months = window(today)
    B, M = load_base(), load_meta()
    if not sync_base(B, M, ym_add(months[0], -1)):
        print('::warning::기준 최고가(2006~) 구축이 아직 끝나지 않아 발송하지 않습니다. 다음 실행에서 이어집니다.')
        return
    if M.get('last_sent') == str(today) and not force:
        log('SKIP 오늘 이미 발송'); return
    trades = window_trades(months)
    cur = Counter(t['tkey'] for t in trades)
    cur_by_month = defaultdict(dict)
    for t in trades:
        cur_by_month[t['ymd'] // 100][t['tkey']] = cur[t['tkey']]
    log(f'창 {months[0]}~{months[-1]} 유효 거래 {len(trades):,}건 · 기준 단위 {len(B):,} · 호출 {CALLS:,}')
    if not M.get('seeded'):
        if not dry:
            save_seen(cur_by_month, months); M['seeded'] = str(today); save_meta(M)
            notify(f'✅ 서울 아파트 신고가 봇 초기화 완료 — 기준 최고가 {len(B):,}개 단위(2006.01~{M["base_through"]}), 현재 공개분 {len(trades):,}건 등록. 다음 실행부터 새로 신고된 거래만 판별해 발송합니다.')
        log('초기화: 현재 공개분을 기준선으로 등록(발송 없음)'); return
    seen = load_seen(months)
    n_new, recs = detect(B, trades, lambda t, i: i >= seen[t['tkey']])
    log(f'신규 신고 {n_new:,}건 · 신고가 {len(recs):,}건')
    if not n_new:
        log('신규 신고분 없음(주말·공휴일 또는 미갱신) → 발송 없음'); return
    ids = send(render(today, n_new, recs), dry) if recs else []
    if dry:
        return
    save_seen(cur_by_month, months)
    if recs:
        M['last_sent'] = str(today); M['last_ids'] = ids; M['last_count'] = [n_new, len(recs)]
    save_meta(M)
    log('발송 완료' if recs else '신고가 0건 → 발송 없음(기준선만 갱신)', ids)


def run_backfill():
    today = dt.datetime.now(KST).date()
    B, M = load_base(), load_meta()
    ok = sync_base(B, M, ym_add(window(today)[0], -1))
    log(f'백필 {"완료" if ok else "진행 중"} · {M.get("base_through")}까지 · 단위 {len(B):,} · 호출 {CALLS:,}')


def run_preview(days, do_send):
    today = dt.datetime.now(KST).date()
    months = window(today)
    B, M = load_base(), load_meta()
    if (M.get('base_through') or 0) < ym_add(months[0], -1):
        raise SystemExit('기준 최고가 구축 전 — 먼저 backfill(또는 daily)을 실행하세요')
    cut = int((today - dt.timedelta(days=days)).strftime('%Y%m%d'))
    n_new, recs = detect(B, window_trades(months), lambda t, i: t['ymd'] >= cut)
    log(f'[미리보기] 최근 {days}일 계약 {n_new:,}건 · 신고가 {len(recs):,}건')
    if recs:
        msgs = render(today, n_new, recs)
        msgs[0] = f'[미리보기 — 최근 {days}일 계약분 기준]\n' + msgs[0]
        send(msgs, not do_send)


def run_probe():
    root = _page('11680', window(dt.datetime.now(KST).date())[-1], 1)
    it = root.find('.//item')
    print('totalCount', root.findtext('.//totalCount'))
    print({c.tag: (c.text or '').strip() for c in it} if it is not None else '항목 없음')
    print('parse →', parse(it, '11680') if it is not None else None)


def run_diag():
    """텔레그램 설정 점검: 어떤 봇으로 보내는지, 채널 ID 형식, 봇이 채널을 볼 수 있는지 (비밀값은 출력하지 않음)."""
    tok_src = 'APT_BOT_TOKEN' if os.environ.get('APT_BOT_TOKEN') else 'TELEGRAM_BOT_TOKEN(기존 봇)'
    tok = (os.environ.get('APT_BOT_TOKEN') or os.environ.get('TELEGRAM_BOT_TOKEN') or '')
    chat = os.environ.get('APT_CHAT_ID') or ''
    print('토큰 출처:', tok_src, '| 앞뒤 공백:', tok != tok.strip(), '| 형식(숫자:문자열):', ':' in tok and tok.split(':')[0].isdigit())
    c = chat.strip()
    kind = '@아이디' if c.startswith('@') else ('-100 숫자' if c.startswith('-100') and c[1:].isdigit() else ('음수 숫자(-100 없음)' if c.startswith('-') and c[1:].isdigit() else ('양수 숫자(마이너스 없음)' if c.isdigit() else '그 외(문자·따옴표 포함)')))
    print('채널 ID: 길이', len(chat), '| 앞뒤 공백·줄바꿈:', chat != c, '| 형식:', kind)
    api = lambda m, **d: requests.post(f'https://api.telegram.org/bot{tok.strip()}/{m}', data=d, timeout=30).json()
    me = api('getMe')
    print('getMe:', ('@' + me['result']['username'] + ' id ' + str(me['result']['id'])) if me.get('ok') else me.get('description'))
    if not me.get('ok'):
        return
    print('숫자 아닌 문자 수:', sum(1 for ch in c if not ch.isdigit()), '| 첫 글자가 # :', c.startswith('#'), '| 숫자 자릿수:', sum(ch.isdigit() for ch in c))
    for label, cid in [('입력값 그대로', chat), ('자동 정리 후(실제 발송에 쓰는 값)', chat_id(chat))]:
        g = api('getChat', chat_id=cid)
        print(f'getChat[{label}]:', (g['result'].get('type') + ' · 제목 ' + str(g['result'].get('title'))) if g.get('ok') else g.get('description'))
        if g.get('ok'):
            m = api('getChatMember', chat_id=cid, user_id=me['result']['id'])
            r = m.get('result', {})
            print('  봇 권한:', r.get('status'), '| 게시 가능:', r.get('can_post_messages')) if m.get('ok') else print('  getChatMember:', m.get('description'))


if __name__ == '__main__':
    load_env()
    a = sys.argv[1:]
    cmd = a[0] if a else 'daily'
    if cmd == 'daily':
        run_daily('--dry' in a, '--force' in a)
    elif cmd == 'backfill':
        run_backfill()
    elif cmd == 'preview':
        run_preview(int(a[a.index('--days') + 1]) if '--days' in a else 7, '--send' in a)
    elif cmd == 'probe':
        run_probe()
    elif cmd == 'check':
        run_check()
    elif cmd == 'diag':
        run_diag()
    else:
        raise SystemExit(__doc__)
