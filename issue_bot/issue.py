"""텔레그램 심층 분석 Report (issue_bot)

텔레그램 폴더(config.json의 folder)에 담긴 채널들의 오늘(KST 00시~) 게시글을 수집해
센티먼트·요약·Top 키워드·주목 종목·인기 게시글 TOP N을 정리하고 @evenresearch에 발송한다.

  python issue.py login            # 최초 1회: 텔레그램 계정 로그인 → issue.session 생성
  python issue.py folders          # 내 텔레그램 폴더 목록과 채널 수 확인
  python issue.py collect          # 수집만 → data/YYYYMMDD_HHMM_raw.json
  python issue.py run --dry        # 수집+분석, 발송 대신 화면 출력
  python issue.py run              # 수집+분석+발송 (같은 시각 슬롯 중복 발송 안 함)
  python issue.py run --force      # 중복 체크 무시하고 발송

필요한 .env 키(작업 폴더 공용 .env):
  TG_API_ID, TG_API_HASH            # my.telegram.org > API development tools
  ANTHROPIC_API_KEY                 # 분석용
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  # 발송용(기존 봇과 동일)
"""
import sys, os, json, re, math, asyncio, html, datetime as dt
from collections import defaultdict, Counter
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
try:
    KST = ZoneInfo('Asia/Seoul')
except Exception:                      # Windows에 tzdata가 없을 때
    KST = dt.timezone(dt.timedelta(hours=9), 'KST')
SESSION = os.path.join(BASE, 'issue')          # → issue.session
DATA = os.path.join(BASE, 'data')
os.makedirs(DATA, exist_ok=True)
SENT = os.path.join(BASE, 'sent.json')
os.makedirs(DATA, exist_ok=True)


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
CFG = json.load(open(os.path.join(BASE, 'config.json'), encoding='utf-8'))


def log(*a):
    print(dt.datetime.now(KST).strftime('[%H:%M:%S]'), *a, flush=True)


# ───────────────────────── 1. 수집 (Telethon, 본인 계정) ─────────────────────────
def _client():
    from telethon import TelegramClient
    if 'TG_API_ID' not in E or 'TG_API_HASH' not in E:
        sys.exit('.env에 TG_API_ID / TG_API_HASH가 없습니다 (my.telegram.org > API development tools).')
    sess = SESSION
    if E.get('TG_SESSION'):                     # GitHub Actions: Secrets의 StringSession 사용
        from telethon.sessions import StringSession
        sess = StringSession(E['TG_SESSION'])
    return TelegramClient(sess, int(E['TG_API_ID']), E['TG_API_HASH'])


def _title(f):
    t = getattr(f, 'title', None)
    return getattr(t, 'text', t)          # Telethon 신버전: TextWithEntities


async def _get_filters(client):
    from telethon import functions
    res = await client(functions.messages.GetDialogFiltersRequest())
    return [f for f in getattr(res, 'filters', res) if _title(f)]


async def _login():
    async with _client() as c:
        me = await c.get_me()
        log(f'로그인 완료: {me.first_name} (@{me.username}) → {SESSION}.session')


async def _folders():
    async with _client() as c:
        for f in await _get_filters(c):
            log(f'폴더 "{_title(f)}": 지정 채팅 {len(getattr(f, "include_peers", []))}개')


async def _collect():
    from telethon import types
    now = dt.datetime.now(KST)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    async with _client() as c:
        filters = await _get_filters(c)
        target = next((f for f in filters if _title(f).strip() == CFG['folder']), None)
        if not target:
            sys.exit(f'폴더 "{CFG["folder"]}"를 찾지 못했습니다. 현재 폴더: {[_title(f) for f in filters]}')
        peers, seen = [], set()
        for p in list(getattr(target, 'pinned_peers', [])) + list(getattr(target, 'include_peers', [])):
            key = getattr(p, 'channel_id', None) or getattr(p, 'chat_id', None) or getattr(p, 'user_id', None)
            if key not in seen:
                seen.add(key); peers.append(p)

        posts, n_ch = [], 0
        for p in peers:
            try:
                ent = await c.get_entity(p)
            except Exception as e:
                log('채널 조회 실패', p, e); continue
            if not isinstance(ent, types.Channel):
                continue                      # 개인 대화·그룹방(Chat)은 제외
            n_ch += 1
            uname = getattr(ent, 'username', None) or (ent.usernames[0].username if getattr(ent, 'usernames', None) else None)
            async for m in c.iter_messages(ent, limit=400):
                if m.date.astimezone(KST) < start:
                    break
                text = (m.message or '').strip()
                if not text:
                    continue
                reac = sum(r.count for r in m.reactions.results) if getattr(m, 'reactions', None) and m.reactions.results else 0
                posts.append(dict(
                    channel=ent.title, username=uname, channel_id=ent.id, msg_id=m.id,
                    date=m.date.astimezone(KST).isoformat(), text=text,
                    views=m.views or 0, forwards=m.forwards or 0, reactions=reac,
                    link=f'https://t.me/{uname}/{m.id}' if uname else f'https://t.me/c/{ent.id}/{m.id}',
                ))
    out = dict(collected_at=now.isoformat(), folder=CFG['folder'], channels=n_ch, posts=posts)
    path = os.path.join(DATA, now.strftime('%Y%m%d_%H%M') + '_raw.json')
    json.dump(out, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    log(f'{n_ch}개 채널, 오늘 게시글 {len(posts)}개 수집 → {os.path.basename(path)}')
    return out


# ───────────────────────── 2. 인기 게시글 ─────────────────────────
def _norm(t):
    return re.sub(r'[\W_]+', '', re.sub(r'https?://\S+', '', t))[:80]


def popularity(p):
    return CFG['weight_views'] * p['views'] + CFG['weight_forwards'] * p['forwards'] + CFG['weight_reactions'] * p['reactions']


def top_posts(posts):
    """같은 내용이 여러 채널에 퍼진 경우 1건으로 묶고 '외 N개 채널'로 표기."""
    groups = defaultdict(list)
    for p in posts:
        groups[_norm(p['text']) or f"{p['channel_id']}_{p['msg_id']}"].append(p)
    best = []
    for g in groups.values():
        b = max(g, key=popularity)
        best.append(dict(b, dup=len({x['channel_id'] for x in g}) - 1))
    return sorted(best, key=popularity, reverse=True)[:CFG['top_posts']]


# ───────────────────────── 3. 분석 (Claude API) ─────────────────────────
EXTRACT_PROMPT = """아래는 한국 주식 텔레그램 채널들의 오늘 게시글이다. 게시글마다 다음을 JSON으로 추출하라.

규칙
- sent: 해당 글이 시장에 대해 주는 심리 (-100 매우 부정 ~ 0 중립 ~ +100 매우 긍정). 단순 일정 공지·광고는 0.
- entities: 글의 핵심 대상으로 언급된 종목·기업·자산. 지나가듯 나열된 것은 제외. 최대 5개.
  - name 표기 통일: 미국 상장주는 티커(NVDA, GOOGL, AVGO, MU), 한국 상장주는 한글 종목명(삼성전자, SK하이닉스),
    비상장 기업은 통용 영문명(Anthropic, OpenAI), 가상자산은 영문명(Bitcoin, Ethereum), 지수는 KOSPI·KOSDAQ·S&P500·NASDAQ.
    '엔비디아/NVIDIA/엔비' → NVDA처럼 반드시 하나로 정규화.
  - type: stock(상장주) | company(비상장) | crypto | index | etf
  - stance: 그 대상에 대한 글의 논조 (-100 ~ +100)
- event: 글이 다루는 핵심 사건·이슈를 20자 이내 명사구로(예: '엔비디아 회계조사', '증시안정펀드 가동'). 같은 사건이면 채널이 달라도 같은 표현을 쓴다. 특정 사건이 없으면 빈 문자열.
- kind: fact(공시·수치·확정 보도) | view(의견·해석·전망) | rumor(미확인·추측·찌라시).
- keywords: 글의 핵심 주제 키워드 최대 4개 (예: AI, 금리, 연준, 반도체, HBM, 환율, 유가, IPO). entities의 name도 같은 표기로 포함 가능.
  일반어(시장, 주식, 증시, 오늘)는 제외.

출력: emit 도구의 rows에 게시글마다 1건씩 담아 제출한다. i는 게시글 태그의 i 값 그대로.
entities의 fact에는 그 게시글이 해당 종목에 대해 직접 말하는 구체적 사실(수치·이벤트)만 40자 이내로 쓴다. 시장 전체 이야기를 종목 사실로 옮기지 않는다.

게시글:
"""

SUMMARY_PROMPT = """너는 증권사 리서치센터 시황 애널리스트다. 아래는 텔레그램 주식 채널들의 오늘 게시글에서 집계한 데이터다.

[전체 센티먼트] {sent} (−100~+100, 게시글 인기도 가중평균)
[Top 키워드] {kw}
[주목 종목 — 언급 게시글 수, 논조 점수, 대표 게시글 발췌]
{ents}

emit 도구로 다음을 제출하라.
- summary: 오늘 시장 분위기를 만든 핵심 원인 2~3가지를 한 문장으로 (70자 이내, 명사형 종결 '~확산', '~부각' 등)
- reasons: 주목 종목마다 {{name, reason}} 1건. name은 위 주목 종목 이름을 그대로 쓰고,
  reason은 논조의 근거가 된 구체적 사실 (수치·이벤트 중심, 45자 이내, 쉼표로 2~3개 사실 나열 가능).
- reason은 해당 종목 줄의 [종목 직접 사실]에서만 고른다. 시장 전체·다른 종목 이야기를 그 종목의 근거로 옮겨 쓰지 않는다.
  [직접 사실 없음]이면 reason은 빈 문자열로 둔다. 발췌에 없는 사실은 쓰지 않는다. 추측·전망 표현 금지.
"""


EXTRACT_SCHEMA = {'type': 'object', 'required': ['rows'], 'properties': {'rows': {'type': 'array', 'items': {
    'type': 'object', 'required': ['i', 'sent', 'entities', 'keywords'], 'properties': {
        'i': {'type': 'integer'}, 'sent': {'type': 'integer'},
        'event': {'type': 'string'}, 'kind': {'type': 'string', 'enum': ['fact', 'view', 'rumor']},
        'entities': {'type': 'array', 'items': {'type': 'object', 'required': ['name', 'type', 'stance'], 'properties': {
            'name': {'type': 'string'}, 'type': {'type': 'string', 'enum': ['stock', 'company', 'crypto', 'index', 'etf']},
            'stance': {'type': 'integer'},
            'fact': {'type': 'string', 'description': '이 게시글이 해당 종목에 대해 직접 말하는 구체적 사실(수치·이벤트), 40자 이내. 종목에 대한 직접 언급이 없으면 빈 문자열'}}}},
        'keywords': {'type': 'array', 'items': {'type': 'string'}}}}}}}
SUMMARY_SCHEMA = {'type': 'object', 'required': ['summary', 'reasons'], 'properties': {
    'summary': {'type': 'string'},
    'reasons': {'type': 'array', 'items': {'type': 'object', 'required': ['name', 'reason'], 'properties': {
        'name': {'type': 'string'}, 'reason': {'type': 'string'}}}}}}


def _llm(model, prompt, schema, max_tokens=8000, tries=2):
    """도구 호출(tool_use)로 스키마에 맞는 결과를 강제 → 따옴표·쉼표 깨진 JSON 문제 제거. 실패 시 재시도."""
    import anthropic
    if 'ANTHROPIC_API_KEY' not in E:
        sys.exit('.env에 ANTHROPIC_API_KEY가 없습니다.')
    cli = anthropic.Anthropic(api_key=E['ANTHROPIC_API_KEY'], max_retries=3)
    tool = {'name': 'emit', 'description': '분석 결과를 구조화해 제출한다.', 'input_schema': schema}
    err = None
    forced = True   # 일부 모델(Sonnet 5.5 등)은 tool_choice 강제를 지원하지 않음 → auto로 전환
    for k in range(tries + 1):
        try:
            tc = {'type': 'tool', 'name': 'emit'} if forced else {'type': 'auto'}
            pr = prompt if forced else prompt + '\n\n반드시 emit 도구를 호출해 결과를 제출하라.'
            r = cli.messages.create(model=model, max_tokens=max_tokens, tools=[tool],
                                    tool_choice=tc, messages=[{'role': 'user', 'content': pr}])
            if r.stop_reason == 'max_tokens':
                raise ValueError('출력 길이 초과(max_tokens)')
            for b in r.content:
                if b.type == 'tool_use':
                    return b.input
            raise ValueError(f'도구 결과 없음 (stop_reason={r.stop_reason})')
        except Exception as e:
            err = e
            if forced and 'tool_choice' in str(e):
                forced = False; continue
            if k + 1 < tries:
                log(f'재시도 {k + 1}: {repr(e)[:150]}')
    raise err


def _extract(chunk, offset, lim):
    """배치 추출. 실패하면 절반으로 나눠 한 번 더 시도."""
    body = '\n\n'.join(f'<post i="{offset + k}" ch="{p["channel"]}">\n{p["text"][:lim]}\n</post>' for k, p in enumerate(chunk))
    try:
        return _llm(CFG['model_extract'], EXTRACT_PROMPT + body, EXTRACT_SCHEMA, 12000)['rows']
    except Exception as e:
        if len(chunk) <= 5:
            log(f'추출 실패 (i={offset}~{offset + len(chunk) - 1}):', repr(e)[:150]); return []
        h = len(chunk) // 2
        log(f'추출 실패 → 반으로 나눠 재시도 (i={offset}~):', repr(e)[:120])
        return _extract(chunk[:h], offset, lim) + _extract(chunk[h:], offset + h, lim)


def _num(v, lo=-100, hi=100):
    """모델이 숫자 대신 리스트·문자열을 돌려줘도 안전하게 숫자로 변환."""
    if isinstance(v, (list, tuple)):
        v = v[0] if v else 0
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return 0


def _clean(row):
    ents = []
    for e in row.get('entities') or []:
        if isinstance(e, dict) and isinstance(e.get('name'), str) and e['name'].strip():
            ents.append(dict(name=e['name'], type=e.get('type'), stance=_num(e.get('stance')),
                             fact=str(e.get('fact') or '').strip()[:80]))
    kws = [k for k in (row.get('keywords') or []) if isinstance(k, str)]
    kind = row.get('kind') if row.get('kind') in ('fact', 'view', 'rumor') else 'view'
    return dict(i=row.get('i'), sent=_num(row.get('sent')), entities=ents, keywords=kws,
                event=str(row.get('event') or '').strip()[:40], kind=kind)

# ───────────────────────── Even Research 집계 방식 ─────────────────────────
METHOD = dict(
    kind_weight=dict(fact=1.0, view=0.7, rumor=0.4),   # 사실·의견·미확인 신뢰도 가중
    reach_clip=(0.3, 3.0),                             # 채널 평소 대비 도달 배율 범위
    spread_bonus=0.5,                                  # 같은 사건이 여러 채널로 퍼질 때 가산 (ln 채널수 × 값)
    neutral_band=15,                                   # 긍정·부정 판정 밴드(±)
    shrink_k=2.0,                                      # 종목 점수 수축 강도(중앙 이슈 가중치의 몇 배)
    consensus=(25, 45),                                # 표준편차 기준 합의/엇갈림/양극화
    stock_delta_min=10,                                # 종목 점수 변화 표시 최소폭
)


def _med(v):
    v = sorted(v); n = len(v)
    return 0 if not n else (v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2)


def _evkey(ev):
    k = re.sub(r'[^0-9A-Za-z가-힣]', '', (ev or '').lower())
    return k if len(k) >= 3 else ''


def aggregate(posts, ext, cfg=None, top_kw=5):
    """게시글별 추출값 → 이슈(사건) 단위 집계.
    ① 가중치 = (1+ln(1+인기도)) × 채널 평소 대비 도달^0.5 × 정보성격(사실/의견/미확인)
    ② 같은 사건(event)은 1개 이슈로 묶어 1회만 반영 (채널 수 ln만큼 소폭 가산)
    ③ 텔레그램 분위기 = 이슈 가중평균 + 긍정/부정 비중 + 합의도(표준편차)
    ④ 종목 점수 = 이슈 가중평균을 0 쪽으로 수축(Σw/(Σw+k)) — 소수 글로 극단 점수가 나오는 것 방지"""
    M = {**METHOD, **(cfg or {})}
    by_ch = defaultdict(list)
    for p in posts:
        by_ch[p['channel_id']].append(p['views'])
    med = {c: _med(v) for c, v in by_ch.items() if len(v) >= 3 and _med(v) > 0}
    lo, hi = M['reach_clip']
    w = {}
    for i, row in ext.items():
        p = posts[i]
        rel = p['views'] / med[p['channel_id']] if p['channel_id'] in med else 1.0
        w[i] = (1 + math.log1p(popularity(p))) * (min(max(rel, lo), hi) ** 0.5) * M['kind_weight'].get(row.get('kind'), M['kind_weight']['view'])

    groups = {}
    for i, row in ext.items():
        ev = _evkey(row.get('event'))
        groups.setdefault(('e', ev) if ev else ('p', i), []).append(i)
    cl = []
    for g in groups.values():
        sw = sum(w[i] for i in g)
        chs = {posts[i]['channel_id'] for i in g}
        cl.append(dict(idx=g, w=max(w[i] for i in g) * (1 + M['spread_bonus'] * math.log(len(chs))),
                       sent=sum(ext[i]['sent'] * w[i] for i in g) / sw if sw else 0))
    tw = sum(c['w'] for c in cl) or 1
    S = sum(c['w'] * c['sent'] for c in cl) / tw
    band = M['neutral_band']
    pos = sum(c['w'] for c in cl if c['sent'] >= band) / tw
    neg = sum(c['w'] for c in cl if c['sent'] <= -band) / tw
    sd = math.sqrt(sum(c['w'] * (c['sent'] - S) ** 2 for c in cl) / tw)
    cons = '합의' if sd < M['consensus'][0] else '의견 엇갈림' if sd < M['consensus'][1] else '양극화'

    kw = Counter()
    for row in ext.values():
        kw.update({k.strip() for k in row.get('keywords', []) if k.strip()})

    ent = defaultdict(lambda: dict(ws=0.0, w=0.0, ncl=0, n=0, posts=[], facts=[]))
    for c in cl:
        per = defaultdict(lambda: dict(ws=0.0, w=0.0, posts=[], facts=[]))
        for i in c['idx']:
            for e in ext[i].get('entities', []):
                if e.get('type') not in ('stock', 'company', 'crypto', 'etf'):
                    continue
                d = per[e['name'].strip()]
                d['ws'] += e.get('stance', 0) * w[i]; d['w'] += w[i]; d['posts'].append(i)
                if e.get('fact'):
                    d['facts'].append((w[i], e['fact']))
        for name, d in per.items():
            t = ent[name]
            t['ws'] += c['w'] * d['ws'] / d['w']; t['w'] += c['w']; t['ncl'] += 1
            t['n'] += len(d['posts']); t['posts'] += d['posts']; t['facts'] += d['facts']
    kmed = _med([c['w'] for c in cl]) or 1
    stocks = []
    for name, d in ent.items():
        sc = round(d['ws'] / (d['w'] + M['shrink_k'] * kmed) / 5) * 5
        attn = d['ncl'] * (0.5 + abs(sc) / 100) * (0.6 if d['ncl'] == 1 else 1)
        stocks.append(dict(name=name, n=d['n'], issues=d['ncl'], score=int(sc), attn=attn, posts=d['posts'], facts=d['facts']))
    return dict(sentiment=round(S), keywords=kw.most_common(top_kw),
                breadth=dict(pos=round(pos * 100), neg=round(neg * 100), neu=100 - round(pos * 100) - round(neg * 100),
                             consensus=cons, issues=len(cl), spread=round(sd)),
                stocks=sorted(stocks, key=lambda x: x['attn'], reverse=True))


def analyze(posts):
    lim = CFG['max_chars_per_post']
    ext = {}
    for s in range(0, len(posts), CFG['batch_size']):
        chunk = posts[s:s + CFG['batch_size']]
        for row in _extract(chunk, s, lim):
            try:
                i = int(row['i'])
            except (KeyError, TypeError, ValueError):
                continue
            if 0 <= i < len(posts):
                ext[i] = _clean(row)
        log(f'추출 {min(s + CFG["batch_size"], len(posts))}/{len(posts)}')

    agg = aggregate(posts, ext, CFG.get('method'), CFG['top_keywords'])
    overall, top_kw = agg['sentiment'], agg['keywords']
    stocks = agg['stocks'][:CFG['top_stocks']]

    ents_txt = []
    for s in stocks:
        sample = sorted(s['posts'], key=lambda i: popularity(posts[i]), reverse=True)[:4]
        facts, seen = [], set()
        for _, f in sorted(s['facts'], key=lambda t: t[0], reverse=True):
            if f not in seen:
                seen.add(f); facts.append(f)
            if len(facts) >= 5: break
        if facts:
            ex = '[종목 직접 사실] ' + ' / '.join(facts)
        else:
            ex = '[직접 사실 없음] ' + ' / '.join(posts[i]['text'][:160].replace('\n', ' ') for i in sample[:2])
        ents_txt.append(f'- {s["name"]} | 이슈 {s["issues"]}건 | {s["score"]:+d} | {ex}')
    summ = {'summary': '', 'reasons': {}}
    if stocks:
        try:
            r = _llm(CFG['model_summary'], SUMMARY_PROMPT.format(
                sent=overall, kw=', '.join(f'{k}({v})' for k, v in top_kw), ents='\n'.join(ents_txt)), SUMMARY_SCHEMA, 3000)
            summ = {'summary': (r.get('summary') or '').strip(),
                    'reasons': {x.get('name', '').strip(): (x.get('reason') or '').strip() for x in r.get('reasons', [])}}
        except Exception as e:
            log('요약 실패:', repr(e)[:200])
    for s in stocks:
        s['reason'] = summ.get('reasons', {}).get(s['name'], '')
        s.pop('posts'); s.pop('attn'); s.pop('facts', None)
    return dict(sentiment=overall, summary=summ.get('summary', ''), keywords=top_kw, stocks=stocks, n_analyzed=len(ext),
                breadth=agg['breadth'])


# ───────────────────────── 4. 리포트 작성·발송 ─────────────────────────
def label(s):
    return '극단적 공포' if s <= -80 else '공포' if s <= -20 else '중립' if s < 20 else '탐욕' if s < 80 else '극단적 탐욕'


def headline(text, n=38):
    """게시글 첫머리를 제목으로. 공시 정리 채널 형식(기업명/보고서명)은 '[공시] 기업 · 보고서'로 축약."""
    m = re.search(r'기업명\s*:\s*([^(\n]+).*?보고서명\s*:\s*([^\n]+?)(?:\s+[가-힣]+\s*:|$)', text, re.S)
    if m:
        t = f'[공시] {m.group(1).strip()} · {m.group(2).strip()}'
    else:
        t = re.sub(r'https?://\S+', '', text)
        t = re.sub(r'^[\s*\-•▶️■◆★📮💡🔹\[\]]*\d{4}[.\-]\d{1,2}[.\-]\d{1,2}[\s\d:]*', '', t)
        t = re.sub(r'^[\s*\-•▶️■◆★📮💡🔹]+', '', t)
    t = re.sub(r'\s+', ' ', re.sub(r'[-=─━]{3,}.*', '', t, flags=re.S)).strip()
    return (t, False) if len(t) <= n else (t[:n].rstrip(' ,.:;·-'), True)


def render(raw, an, tops):
    h = html.escape
    t = dt.datetime.fromisoformat(raw['collected_at'])
    brand = h(CFG.get('brand', 'Even Research'))

    def head(n=None):
        no = f' ({n})' if n else ''
        return [f'❗<b>[{brand}] 텔레그램 이슈 리포트{no}</b> | {t:%m/%d %H:%M} 기준',
                f'- {raw["channels"]}개 채널 · 게시글 {len(raw["posts"]):,}개', '', '']
    tail = ['', '', f'Telegram: {CFG["channel_link"]}'] if CFG.get('channel_link') else []

    ps = an.get('prev_sentiment')
    dtxt = f' · 전회 대비 {an["sentiment"] - ps:+d}' if ps is not None and abs(an['sentiment'] - ps) >= 3 else ''
    br = an.get('breadth')
    btxt = [f'- 긍정 {br["pos"]}% · 중립 {br["neu"]}% · 부정 {br["neg"]}% / {br["consensus"]}'] if br else []
    body1 = [f'<b>■ 텔레그램 분위기</b> {label(an["sentiment"])} ({an["sentiment"]:+d}){dtxt}', *btxt,
             *([f'- {h(an["summary"])}'] if an.get('summary') else []), '',
             '<b>■ 주요 키워드</b>',
             '- ' + ' · '.join(f'{h(k)} {v}' for k, v in an['keywords']), '',
             '<b>■ 주목 종목</b>']
    for s in an['stocks']:
        dl = s.get('delta')
        dtx = f' ({"↑" if dl > 0 else "↓"}{abs(dl)})' if dl is not None and abs(dl) >= METHOD.get('stock_delta_min', 10) else ''
        body1.append(f'{"▲" if s["score"] >= 0 else "▼"} <b>{h(s["name"])}</b> {s["score"]:+d}{dtx}')
        if s['reason']:
            body1.append(h(s['reason']))

    body2 = [f'<b>■ 인기 게시글 TOP {len(tops)}</b>']
    for k, p in enumerate(tops, 1):
        title, cut = headline(p['text'])
        dup = f' 외 {p["dup"]}' if p['dup'] else ''
        body2 += [f'{k}. <a href="{p["link"]}">{h(title)}</a>' + ('…' if cut else ''),
                  f'- {h(p["channel"][:20])}{dup} · 조회 {p["views"]:,} · 공유 {p["forwards"]:,}', '']
    body2.append(f'인기도 = 조회 + 공유×{CFG["weight_forwards"]} + 반응×{CFG["weight_reactions"]} / 동일 내용은 1건 집계')

    # 한 메시지(텔레그램 한도 4,096자)에 들어가면 1개로, 넘치면 (1)(2)로 분할
    one = '\n'.join(head() + body1 + ['', ''] + body2 + tail)
    if len(re.sub(r'<[^>]+>', '', one)) <= 3900:
        return [one]
    return ['\n'.join(head(1) + body1 + tail), '\n'.join(head(2) + body2 + tail)]


def send_msgs(msgs):
    import requests
    for m in msgs:
        r = requests.post(f'https://api.telegram.org/bot{E["TELEGRAM_BOT_TOKEN"]}/sendMessage',
                          data=dict(chat_id=E['TELEGRAM_CHAT_ID'], text=m, parse_mode='HTML',
                                    disable_web_page_preview='true'), timeout=30)
        r.raise_for_status()


HISTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'history.json')


def _hist():
    try:
        return json.load(open(HISTORY, encoding='utf-8'))
    except Exception:
        return []


def _apply_prev(an):
    """직전 회차 대비 변화(심리·종목 점수)를 분석 결과에 붙인다."""
    h = _hist()
    if not h:
        return
    prev = h[-1]
    an['prev_sentiment'] = prev.get('sentiment')
    for st in an['stocks']:
        if st['name'] in prev.get('stocks', {}):
            st['delta'] = st['score'] - prev['stocks'][st['name']]


def _save_hist(an, now):
    h = _hist()
    h.append(dict(t=now.isoformat(timespec='minutes'), sentiment=an['sentiment'],
                  stocks={st['name']: st['score'] for st in an['stocks']}))
    json.dump(h[-30:], open(HISTORY, 'w', encoding='utf-8'), ensure_ascii=False)


def run(dry=False, force=False):
    now = dt.datetime.now(KST)
    slot = os.environ.get('SLOT_STAMP') or now.strftime('%Y%m%d_%H')
    sent = json.load(open(SENT)) if os.path.exists(SENT) else {}
    if not dry and not force and sent.get('last') == slot:
        log('이미 발송한 슬롯:', slot); return
    raw = asyncio.run(_collect())
    if not raw['posts']:
        log('오늘 게시글이 없어 종료'); return
    an = analyze(raw['posts'])
    _apply_prev(an)
    tops = top_posts(raw['posts'])
    json.dump(dict(analysis=an, top_posts=tops), open(os.path.join(DATA, now.strftime('%Y%m%d_%H%M') + '_report.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    msgs = render(raw, an, tops)
    if dry:
        print('\n\n──────────\n\n'.join(msgs)); return
    send_msgs(msgs)
    json.dump(dict(last=slot), open(SENT, 'w'))
    _save_hist(an, now)
    log('발송 완료', slot)


# ───────────────────────── B 방식: Claude 예약 작업용 ─────────────────────────
def _latest_raw(max_age_min=60):
    import glob
    fs = sorted(glob.glob(os.path.join(DATA, '*_raw.json')))
    if not fs:
        sys.exit('NO_RAW: 수집 파일 없음')
    f = fs[-1]
    age = (dt.datetime.now().timestamp() - os.path.getmtime(f)) / 60
    if age > max_age_min:
        sys.exit(f'STALE_RAW: 최신 수집 파일이 {age:.0f}분 전 것 ({os.path.basename(f)}) — PC 수집이 실행되지 않은 것으로 보임')
    return f


def prep():
    """최신 수집 파일 → 분석용 요약본(prep.txt) 출력. 인기도 순, 20자 미만 글 제외."""
    f = _latest_raw()
    raw = json.load(open(f, encoding='utf-8'))
    P = raw['posts']
    idx = sorted(range(len(P)), key=lambda i: -popularity(P[i]))
    out = [f'FILE {os.path.basename(f)} | {raw["channels"]}개 채널 | 게시글 {len(P)}개 | 수집 {raw["collected_at"]}',
           'idx|조회/공유|채널|본문(앞 170자)']
    for i in idx:
        t = re.sub(r'\s+', ' ', re.sub(r'https?://\S+', '', P[i]['text'])).strip()
        if len(t) < 20:
            continue
        out.append(f"{i}|{P[i]['views']}/{P[i]['forwards']}|{P[i]['channel'][:14]}|{t[:170]}")
    path = os.path.join(DATA, 'prep.txt')
    open(path, 'w', encoding='utf-8').write('\n'.join(out))
    print(f'{path} ({len(out) - 2}개 게시글)')


def publish(analysis_path, dry=False, force=False):
    """Claude가 작성한 analysis JSON + 최신 수집 파일 → 렌더링 → 채널 발송.
    analysis JSON 형식:
      {"sentiment": -10, "summary": "...",
       "keywords": [{"name": "AI", "pattern": "(?<![A-Za-z])AI(?![A-Za-z])|인공지능"}, ...],   # 언급 게시글 수는 코드가 정규식으로 셈
       "stocks": [{"name": "Anthropic", "score": 60, "reason": "..."}, ...]}"""
    f = _latest_raw(90)
    raw = json.load(open(f, encoding='utf-8'))
    a = json.load(open(analysis_path, encoding='utf-8'))
    P = raw['posts']
    kw = []
    for k in a['keywords']:
        n = sum(1 for p in P if re.search(k['pattern'], p['text'], re.I))
        kw.append((k['name'], n))
    kw = sorted(kw, key=lambda x: -x[1])[:CFG['top_keywords']]
    an = dict(sentiment=int(a['sentiment']), summary=a['summary'], keywords=kw,
              stocks=[dict(name=s['name'], score=int(s['score']), reason=s.get('reason', '')) for s in a['stocks']][:CFG['top_stocks']])
    tops = top_posts([p for p in P if len(re.sub(r'\s+', '', p['text'])) >= 20])
    stem = os.path.basename(f).replace('_raw.json', '')
    json.dump(dict(analysis=an, top_posts=tops), open(os.path.join(DATA, stem + '_report.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    msgs = render(raw, an, tops)
    if dry:
        print('\n\n──────────\n\n'.join(msgs)); return
    slot = stem[:11]                      # YYYYMMDD_HH (수집 시각 기준)
    sent = json.load(open(SENT)) if os.path.exists(SENT) else {}
    if not force and sent.get('last') == slot:
        sys.exit(f'ALREADY_SENT: {slot}')
    send_msgs(msgs)
    json.dump(dict(last=slot), open(SENT, 'w'))
    log('발송 완료', slot)


if __name__ == '__main__':
    a = sys.argv[1:] or ['run']
    if a[0] == 'login':
        asyncio.run(_login())
    elif a[0] == 'folders':
        asyncio.run(_folders())
    elif a[0] == 'collect':
        asyncio.run(_collect())
    elif a[0] == 'prep':
        prep()
    elif a[0] == 'publish':
        publish(a[1], dry='--dry' in a, force='--force' in a)
    elif a[0] == 'run':
        run(dry='--dry' in a, force='--force' in a)
    else:
        print(__doc__)
