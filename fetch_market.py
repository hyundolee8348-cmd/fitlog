"""시장 지표를 받아 market.json을 만든다. 일부가 실패하면 직전 게시 값을 유지한다."""
import csv, io, json, os, re, signal, sys, urllib.request, zipfile
from datetime import date, datetime, timedelta, timezone

try:
    sys.stdout.reconfigure(line_buffering=True)  # 진행 상황이 바로 로그에 보이게
except Exception:
    pass

def limited(load, since=None, sec=120):
    """한 항목이 sec초를 넘기면 포기한다(멈춰서 전체가 늦어지는 것을 막는다)."""
    def stop(*a):
        raise TimeoutError('시간 초과')
    signal.signal(signal.SIGALRM, stop)
    signal.alarm(sec)
    try:
        return load() if since is None else load(since)
    finally:
        signal.alarm(0)

SINCE = date.today() - timedelta(days=30)

def get(url, ua='fitlog-market/1.0', timeout=40):
    req = urllib.request.Request(url, headers={'User-Agent': ua})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8-sig')

_treasury = {}

def treasury(column, since=SINCE):
    """미국 재무부 일별 국채 금리(CSV). 연초에는 전년도 파일도 읽는다."""
    years = range(since.year, date.today().year + 1)
    for year in years:
        if year not in _treasury:
            _treasury[year] = list(csv.DictReader(io.StringIO(get(
                'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
                f'daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve'
                f'&field_tdr_date_value={year}&page&_format=csv'))))
    out = []
    for year in years:
        for r in _treasury[year]:
            if r.get(column):
                m, d, y = r['Date'].split('/')
                out.append((f'{y}-{m}-{d}', float(r[column])))
    return out

def nasdaq(since=SINCE):
    key = os.environ.get('FRED_KEY', '').strip()
    if not key:
        raise RuntimeError('FRED_KEY 없음')
    j = json.loads(get('https://api.stlouisfed.org/fred/series/observations?series_id=NASDAQCOM'
        f'&file_type=json&observation_start={since}&api_key={key}'))
    return [(o['date'], float(o['value'])) for o in j['observations'] if o['value'] not in ('', '.')]

def fx(since=SINCE):
    out = {}
    for year in range(since.year, date.today().year + 1):  # 긴 기간은 연도별로 나눠 일별 값을 받는다
        a, b = max(since, date(year, 1, 1)), min(date.today(), date(year, 12, 31))
        j = json.loads(get(f'https://api.frankfurter.dev/v1/{a}..{b}?base=USD&symbols=KRW'))
        out.update((d, float(v['KRW'])) for d, v in j['rates'].items())
    return sorted(out.items())

def kospi(since=SINCE):
    key = os.environ.get('ECOS_KEY', '').strip()
    if not key:
        raise RuntimeError('ECOS_KEY 없음')
    j = json.loads(get('https://ecos.bok.or.kr/api/StatisticSearch/'
        f'{key}/json/kr/1/100000/802Y001/D/{since:%Y%m%d}/{date.today():%Y%m%d}/0001000'))
    return [(f"{r['TIME'][:4]}-{r['TIME'][4:6]}-{r['TIME'][6:]}", float(r['DATA_VALUE']))
            for r in j['StatisticSearch']['row']]

def btc(since=SINCE):
    """비트코인 달러 일별 종가(코인베이스, 인증키 불필요). 한 번에 300일씩 받는다."""
    out, a = {}, max(since, date(2015, 1, 1))
    while a <= date.today():
        b = min(a + timedelta(days=299), date.today())
        j = json.loads(get('https://api.exchange.coinbase.com/products/BTC-USD/candles'
            f'?granularity=86400&start={a}T00:00:00Z&end={b}T23:59:59Z'))
        for c in j:  # [시각, 저가, 고가, 시가, 종가, 거래량]
            out[datetime.fromtimestamp(c[0], timezone.utc).date().isoformat()] = float(c[4])
        a = b + timedelta(days=1)
    return sorted(out.items())

def yahoo(symbol, since=SINCE):
    """야후 파이낸스 일별 종가(인증키 불필요)."""
    p1 = int(datetime(since.year, since.month, since.day, tzinfo=timezone.utc).timestamp())
    p2 = int(datetime.now(timezone.utc).timestamp()) + 86400
    j = json.loads(get(f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}'
        f'?period1={p1}&period2={p2}&interval=1d'))['chart']['result'][0]
    out = {}
    for t, v in zip(j['timestamp'], j['indicators']['quote'][0]['close']):
        if v is not None:
            out[datetime.fromtimestamp(t, timezone.utc).date().isoformat()] = float(v)
    return sorted(out.items())

def stooq(symbol, since=SINCE):
    rows = csv.DictReader(io.StringIO(get(
        f'https://stooq.com/q/d/l/?s={symbol}&d1={since:%Y%m%d}&d2={date.today():%Y%m%d}&i=d')))
    return [(r['Date'], float(r['Close'])) for r in rows if r.get('Close')]

def first(*loaders):
    """앞의 출처가 실패하면 다음 출처로 넘어간다."""
    def load(since=SINCE):
        err = None
        for f in loaders:
            try:
                s = f(since)
                if s:
                    return s
            except Exception as e:
                err = e
        raise err or RuntimeError('데이터 없음')
    return load

def sp500(since=SINCE):
    key = os.environ.get('FRED_KEY', '').strip()
    if not key:
        raise RuntimeError('FRED_KEY 없음')
    j = json.loads(get('https://api.stlouisfed.org/fred/series/observations?series_id=SP500'
        f'&file_type=json&observation_start={since}&api_key={key}'))
    return [(o['date'], float(o['value'])) for o in j['observations'] if o['value'] not in ('', '.')]

BROWSER = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'

_fred_dead = False

def m2_fed_zip(since):
    """연준 데이터 내려받기(H.6 전체 묶음, XML)에서 월간 M2를 꺼낸다. 1959년부터 있다."""
    import xml.etree.ElementTree as ET
    req = urllib.request.Request('https://www.federalreserve.gov/datadownload/Output.aspx?rel=H6&filetype=zip',
                                 headers={'User-Agent': BROWSER})
    with urllib.request.urlopen(req, timeout=60) as r:
        z = zipfile.ZipFile(io.BytesIO(r.read()))
    print('M2 연준 묶음 파일:', [n for n in z.namelist()][:6])
    cands = []
    for name in z.namelist():
        low = name.lower()
        if low.endswith('.csv'):  # 혹시 CSV이면 기존 방식
            rows = list(csv.reader(io.StringIO(z.read(name).decode('utf-8-sig', 'replace'))))
            head = {r[0].strip().lower(): r for r in rows[:8] if r}
            desc = head.get('series description')
            for c in range(1, len(desc or [])):
                obs = [(r[0].strip() + '-01', float(r[c])) for r in rows if len(r) > c and re.fullmatch(r'\d{4}-\d{2}', r[0].strip()) and re.fullmatch(r'[\d.]+', r[c].strip())]
                if obs:
                    cands.append((desc[c], obs))
        elif low.endswith('.xml') and 'struct' not in low:
            for _, el in ET.iterparse(io.BytesIO(z.read(name))):
                if el.tag.split('}')[-1] != 'Series':
                    continue
                obs = []
                for o in el:
                    if o.tag.split('}')[-1] == 'Obs':
                        t, v = o.get('TIME_PERIOD', ''), o.get('OBS_VALUE', '')
                        if re.fullmatch(r'\d{4}-\d{2}(-\d{2})?', t) and re.fullmatch(r'-?[\d.]+', v):
                            obs.append((t[:7] + '-01', float(v)))
                if obs:
                    cands.append((' '.join(str(x) for x in el.attrib.values()), obs))
                el.clear()
    good = []
    for desc, obs in cands:
        obs.sort()
        months = {x[0][:7] for x in obs}
        if len(months) >= 600 and 15000 < obs[-1][1] < 40000 and len(obs) == len(months):
            good.append((desc, obs))
    print('M2 연준 묶음 후보:', [(d[:60], len(o), o[-1][1]) for d, o in good][:6])
    if not good:
        return []
    def score(x):
        d = x[0].lower()
        return (('not seasonally' in d or 'nsa' in d or '.n' in d) , 'm2' not in d)
    desc, obs = sorted(good, key=score)[0]
    return [x for x in obs if x[0] >= str(since)]

def m2(since=date.today() - timedelta(days=150)):
    """미국 M2 통화량(FRED M2SL, 월간, 10억 달러). FRED 공개 파일이 느려서 시간을 넉넉히 주고 두 주소를 두 번씩 시도한다."""
    def parse_csv(t):
        rows = list(csv.reader(io.StringIO(t)))[1:]
        return [(r[0], float(r[1])) for r in rows if len(r) > 1 and r[1] not in ('', '.')]
    def parse_txt(t):
        return [(m.group(1), float(m.group(2))) for m in re.finditer(r'^(\d{4}-\d{2}-\d{2})\s+([\d.]+)\s*$', t, re.M)]
    urls = [(f'https://fred.stlouisfed.org/graph/fredgraph.csv?id=M2SL&cosd={since}', parse_csv),
            ('https://fred.stlouisfed.org/data/M2SL.txt', parse_txt),
            ('https://fred.stlouisfed.org/series/M2SL/downloaddata/M2SL.csv', parse_csv)]
    global _fred_dead
    for url, parse in ([] if _fred_dead else urls):
        if True:
            try:
                out = [x for x in parse(get(url, BROWSER, 15)) if x[0] >= str(since)]
                if out:
                    return out
                print('M2 공개 파일에 값이 없음:', url.split('/')[-1][:20])
            except Exception as e:
                print('M2 공개 파일 실패:', url.split('/')[-1][:20], repr(e)[:120])
                if isinstance(e, (TimeoutError, OSError)):
                    _fred_dead = True
                    break
    key = os.environ.get('FRED_KEY', '').strip()
    if key:  # 키가 있으면 전체 기간을 주는 공식 API를 먼저 쓴다
        try:
            j = json.loads(get('https://api.stlouisfed.org/fred/series/observations?series_id=M2SL'
                f'&file_type=json&observation_start={since}&api_key={key}', timeout=30))
            out = [(o['date'], float(o['value'])) for o in j['observations'] if o['value'] not in ('', '.')]
            if out:
                return out
        except Exception as e:
            print('M2 FRED API 실패:', repr(e)[:120])
    try:  # 연준 데이터 내려받기 묶음(전체 기간)
        out = m2_fed_zip(since)
        if out:
            return out
    except Exception as e:
        print('M2 연준 묶음 실패:', repr(e)[:120])
    try:  # 연준 H.6 발표 페이지(최근 1년 안팎만 있어 마지막 보루로만 쓴다)
        t = re.sub(r'<[^>]+>', ' ', get('https://www.federalreserve.gov/releases/h6/current/default.htm', BROWSER, 60))
        mon = {m: i + 1 for i, m in enumerate(['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'])}
        out = {}
        for m in re.finditer(r'\b([A-Z][a-z]{2})[a-z]*\.?\s+(\d{4})\s+([\d,]{6,}\.\d)\s+([\d,]{6,}\.\d)', t):
            m1, m2v = float(m.group(3).replace(',', '')), float(m.group(4).replace(',', ''))
            if m.group(1) in mon and 5000 < m1 < m2v < 60000:
                out[f'{m.group(2)}-{mon[m.group(1)]:02d}-01'] = m2v
        out = [x for x in sorted(out.items()) if x[0] >= str(since)]
        if out:
            return out
        print('M2 연준 페이지에서 값을 못 찾음')
    except Exception as e:
        print('M2 연준 페이지 실패:', repr(e)[:120])
    key = os.environ.get('FRED_KEY', '').strip()
    if not key:
        raise RuntimeError('M2: 공개 파일 실패, FRED_KEY 없음')
    j = json.loads(get('https://api.stlouisfed.org/fred/series/observations?series_id=M2SL'
        f'&file_type=json&observation_start={since}&api_key={key}'))
    return [(o['date'], float(o['value'])) for o in j['observations'] if o['value'] not in ('', '.')]

def ecos_code(table, name, fallback):
    """ECOS 항목 목록에서 이름으로 항목 코드를 찾는다(코드를 외우지 않아도 되도록)."""
    key = os.environ.get('ECOS_KEY', '').strip()
    try:
        j = json.loads(get(f'https://ecos.bok.or.kr/api/StatisticItemList/{key}/json/kr/1/300/{table}'))
        rows = j['StatisticItemList']['row']
        hit = [r for r in rows if r['ITEM_NAME'].replace(' ', '') == name] or [r for r in rows if name in r['ITEM_NAME'].replace(' ', '')]
        return hit[0]['ITEM_CODE'] if hit else fallback
    except Exception:
        return fallback

def ecos_series(table, code, since):
    """ECOS 일별 값. 일별이 없는 표는 월별로 받는다."""
    key = os.environ.get('ECOS_KEY', '').strip()
    if not key:
        raise RuntimeError('ECOS_KEY 없음')
    for cyc, a, b, cut in (('D', f'{since:%Y%m%d}', f'{date.today():%Y%m%d}', 8), ('M', f'{since:%Y%m}', f'{date.today():%Y%m}', 6)):
        try:
            j = json.loads(get(f'https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/100000/{table}/{cyc}/{a}/{b}/{code}'))
            rows = j['StatisticSearch']['row']
        except Exception:
            continue
        out = []
        for r in rows:
            t = r['TIME']
            d = f'{t[:4]}-{t[4:6]}-{t[6:8]}' if cut == 8 else f'{t[:4]}-{t[4:6]}-01'
            if r['DATA_VALUE'] not in ('', None):
                out.append((d, float(r['DATA_VALUE'])))
        if out:
            return out
    raise RuntimeError('ECOS 값 없음')

def changes(s):
    """정책금리는 값이 바뀐 날만 남긴다(파일 크기를 줄인다). 마지막 날은 항상 남긴다."""
    s = sorted(s)
    if not s:
        return s
    out = [s[0]]
    for r in s[1:]:
        if r[1] != out[-1][1]:
            out.append(r)
    if out[-1] != s[-1]:
        out.append(s[-1])
    return out

def kr1y(since=SINCE):
    return ecos_series('817Y002', ecos_code('817Y002', '국고채(1년)', '010190000'), since)

def krbase(since=SINCE):
    return changes(ecos_series('722Y001', ecos_code('722Y001', '한국은행기준금리', '0101000'), since))

def fred_daily(series, since):
    key = os.environ.get('FRED_KEY', '').strip()
    if key:
        j = json.loads(get(f'https://api.stlouisfed.org/fred/series/observations?series_id={series}'
            f'&file_type=json&observation_start={since}&api_key={key}'))
        return [(o['date'], float(o['value'])) for o in j['observations'] if o['value'] not in ('', '.')]
    rows = list(csv.reader(io.StringIO(get(f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={since}', BROWSER, 30))))[1:]
    return [(r[0], float(r[1])) for r in rows if len(r) > 1 and r[1] not in ('', '.')]

def ffr(since=SINCE):
    """미국 연방기금 실효금리(FRED DFF, 일별)."""
    return changes(fred_daily('DFF', since))

SOURCES = {'kospi': first(kospi, lambda s: yahoo('%5EKS11', s)), 'fx': fx, 'btc': btc,
           'gold': first(lambda s: yahoo('GC=F', s), lambda s: stooq('xauusd', s)),
           'dxy': first(lambda s: yahoo('DX-Y.NYB', s), lambda s: yahoo('DX=F', s)),
           'sp500': first(sp500, lambda s: yahoo('%5EGSPC', s)), 'nasdaq': first(nasdaq, lambda s: yahoo('%5EIXIC', s)),
           'us10': lambda since=SINCE: treasury('10 Yr', since),
           'us2': lambda since=SINCE: treasury('2 Yr', since), 'm2': m2,
           'us3m': lambda since=SINCE: treasury('3 Mo', since), 'ffr': ffr, 'kr1y': kr1y, 'krbase': krbase}

# 과거 데이터 시작일 (history.json)
START = {'kospi': date(1980, 1, 4), 'fx': date(1999, 1, 4), 'btc': date(2015, 1, 1), 'gold': date(2000, 9, 1), 'dxy': date(1971, 1, 4), 'sp500': date(1990, 1, 2), 'nasdaq': date(1971, 2, 5),
         'us10': date(1990, 1, 2), 'us2': date(1990, 1, 2), 'm2': date(1990, 1, 1),
         'us3m': date(1990, 1, 2), 'ffr': date(1990, 1, 1), 'kr1y': date(2000, 10, 1), 'krbase': date(1999, 5, 6)}

def gold_old():
    """1950~2000년 금값(달러/온스, 월간). 일별 자료가 있는 2000년 9월 이전만 쓴다."""
    rows = csv.DictReader(io.StringIO(get('https://raw.githubusercontent.com/datasets/gold-prices/main/data/monthly.csv')))
    return [(r['Date'] + '-01', float(r['Price'])) for r in rows
            if r.get('Price') and '1950-01' <= r['Date'] < '2000-09']

def published(name):
    return json.loads(get(os.environ['SITE_URL'].rstrip('/') + '/' + name))

def history(out):
    """처음에는 전체 기간을, 이후에는 직전 게시본 뒤의 값만 받아 합친다."""
    try:
        old = published('history.json')['series']
    except Exception:
        old = {}
    series = {}
    for name, load in SOURCES.items():
        have = dict(old.get(name, []))
        since = date.fromisoformat(max(have)) - timedelta(days=10) if have else START[name]
        if name == 'm2' and have and min(have) > '1991':  # 최근 값만 있으면 전체 기간을 다시 받는다
            since = START[name]
        try:
            print(f'{name} 과거 데이터 받는 중...'); have.update(limited(load, since, 150))
        except Exception as e:
            print(f'::warning::{name} 과거 데이터 실패 ({type(e).__name__})')
        if have:
            series[name] = sorted(have.items())
            print(f'{name} 과거 데이터: {len(have)}건 ({series[name][0][0]}부터)')
    try:
        series['gold_old'] = old.get('gold_old') or gold_old()
        print(f"gold_old 과거 데이터: {len(series['gold_old'])}건")
    except Exception as e:
        print(f'::warning::gold_old 과거 데이터 실패 ({type(e).__name__})')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump({'series': series}, f, separators=(',', ':'))

def main(out):
    try:
        old = published('market.json')['items']
    except Exception:
        old = {}
    items, fresh = {}, 0
    for name, load in SOURCES.items():
        try:
            print(f'{name} 받는 중...'); s = sorted(limited(load))
            items[name] = {'date': s[-1][0], 'v': s[-1][1], 'prev': s[-2][1] if len(s) > 1 else 0}
            fresh += 1
            print(f'{name}: {items[name]}')
        except Exception as e:  # 인증키가 로그에 남지 않도록 오류 종류만 출력
            print(f'::warning::{name} 가져오기 실패 ({type(e).__name__})')
            if name in old:
                items[name] = old[name]
    with open(out, 'w', encoding='utf-8') as f:
        json.dump({'items': items}, f)
    print(f'{fresh}/{len(SOURCES)}개 갱신')
    history(os.path.join(os.path.dirname(out) or '.', 'history.json'))

if __name__ == '__main__':
    main(sys.argv[1])
