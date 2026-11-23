"""한국 종목 사업개요 대체 출처 — 야후 longBusinessSummary가 비거나 짧을 때 사용.
 1) DART 사업보고서 「사업의 개요」 (DART_API_KEY 필요, 무료 발급)
 2) 네이버 금융(wisereport) 기업개요 (키 불필요)
모든 함수는 실패해도 예외를 밖으로 내지 않고 빈 문자열을 반환한다."""
import io, os, re, json, zipfile, datetime as dt
import requests

UA = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36'}
TMP = os.environ.get('TMPDIR', '/tmp')


def _tags(s):
    s = re.sub(r'<br\s*/?>', ' ', s, flags=re.I)
    s = re.sub(r'<[^>]+>', ' ', s)
    s = s.replace('&nbsp;', ' ').replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&quot;', '"')
    return re.sub(r'\s+', ' ', s).strip()


def parse_naver(html):
    """wisereport 기업개요 HTML → 문장 리스트를 이어붙인 텍스트."""
    lis = re.findall(r'<li[^>]*class="dot_cmp"[^>]*>(.*?)</li>', html, re.S | re.I)
    txt = ' '.join(_tags(x) for x in lis)
    if len(txt) < 30:
        m = re.search(r'class="cmp_comment"[^>]*>(.*?)</div>', html, re.S | re.I)
        txt = _tags(m.group(1)) if m else ''
    return txt.strip()


def naver_overview(code):
    try:
        r = requests.get('https://navercomp.wisereport.co.kr/v2/company/c1020001.aspx',
                         params={'cmp_cd': code}, headers=UA, timeout=20)
        r.encoding = r.apparent_encoding or 'utf-8'
        return parse_naver(r.text)
    except Exception as e:
        print('네이버 기업개요 실패', code, repr(e)[:100]); return ''


def _corp_map(key):
    path = os.path.join(TMP, 'dart_corp_map.json')
    if os.path.exists(path) and dt.datetime.now().timestamp() - os.path.getmtime(path) < 7 * 86400:
        return json.load(open(path, encoding='utf-8'))
    r = requests.get('https://opendart.fss.or.kr/api/corpCode.xml', params={'crtfc_key': key}, timeout=60)
    z = zipfile.ZipFile(io.BytesIO(r.content))
    xml = z.read(z.namelist()[0]).decode('utf-8', 'replace')
    m = {}
    for blk in re.findall(r'<list>(.*?)</list>', xml, re.S):
        cc = re.search(r'<corp_code>(\d+)</corp_code>', blk)
        sc = re.search(r'<stock_code>\s*(\d{6})\s*</stock_code>', blk)
        if cc and sc:
            m[sc.group(1)] = cc.group(1)
    json.dump(m, open(path, 'w', encoding='utf-8'))
    return m


def parse_dart_business(xml_text, limit=1500):
    """사업보고서 본문 텍스트에서 「사업의 개요」 이후 본문(목차 제외) 발췌."""
    text = _tags(xml_text)
    best, best_sc = None, 2
    for m in re.finditer(r'사업의\s*개요', text):
        seg = text[m.end(): m.end() + limit + 600]
        sc = len(re.findall(r'(?:다|음|함|임)\.', seg[:900]))    # 목차는 문장이 거의 없다
        if sc >= best_sc:
            best, best_sc = seg, sc
    return best[:limit].strip() if best else ''


def dart_business(code, key):
    if not key:
        return ''
    try:
        corp = _corp_map(key).get(code)
        if not corp:
            return ''
        bgn = (dt.date.today() - dt.timedelta(days=800)).strftime('%Y%m%d')
        r = requests.get('https://opendart.fss.or.kr/api/list.json', params={
            'crtfc_key': key, 'corp_code': corp, 'bgn_de': bgn, 'pblntf_ty': 'A', 'page_count': 100}, timeout=30).json()
        rows = [x for x in r.get('list', []) if '사업보고서' in x.get('report_nm', '')]
        if not rows:
            return ''
        rows.sort(key=lambda x: x['rcept_dt'], reverse=True)
        d = requests.get('https://opendart.fss.or.kr/api/document.xml',
                         params={'crtfc_key': key, 'rcept_no': rows[0]['rcept_no']}, timeout=90)
        z = zipfile.ZipFile(io.BytesIO(d.content))
        name = max(z.namelist(), key=lambda n: z.getinfo(n).file_size)
        raw = z.read(name)
        for enc in ('utf-8', 'euc-kr'):
            try:
                return parse_dart_business(raw.decode(enc), 1500)
            except UnicodeDecodeError:
                continue
        return parse_dart_business(raw.decode('utf-8', 'replace'), 1500)
    except Exception as e:
        print('DART 사업의 개요 실패', code, repr(e)[:100]); return ''


def fallback_text(code, key, max_total=2200):
    """DART(우선) + 네이버 기업개요 → 하나의 근거 텍스트 (출처 라벨 포함)."""
    parts = []
    d = dart_business(code, key)
    if d:
        parts.append('[DART 사업보고서 사업의 개요] ' + d)
    n = naver_overview(code)
    if n:
        parts.append('[네이버 금융 기업개요] ' + n[:900])
    return ('\n'.join(parts))[:max_total]
