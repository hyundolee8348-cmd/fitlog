"""시장 지표를 받아 market.json을 만든다. 일부가 실패하면 직전 게시 값을 유지한다."""
import csv, io, json, os, sys, urllib.request
from datetime import date, datetime, timedelta, timezone

SINCE = date.today() - timedelta(days=30)

def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'fitlog-market/1.0'})
    with urllib.request.urlopen(req, timeout=40) as r:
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

SOURCES = {'kospi': kospi, 'fx': fx, 'btc': btc, 'nasdaq': nasdaq,
           'us10': lambda since=SINCE: treasury('10 Yr', since),
           'us2': lambda since=SINCE: treasury('2 Yr', since)}

# 과거 데이터 시작일 (history.json)
START = {'kospi': date(1980, 1, 4), 'fx': date(1999, 1, 4), 'btc': date(2015, 1, 1), 'nasdaq': date(1971, 2, 5),
         'us10': date(1990, 1, 2), 'us2': date(1990, 1, 2)}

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
        try:
            have.update(load(since))
        except Exception as e:
            print(f'::warning::{name} 과거 데이터 실패 ({type(e).__name__})')
        if have:
            series[name] = sorted(have.items())
            print(f'{name} 과거 데이터: {len(have)}건 ({series[name][0][0]}부터)')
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
            s = sorted(load())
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
