"""시장 지표를 받아 market.json을 만든다. 일부가 실패하면 직전 게시 값을 유지한다."""
import csv, io, json, os, sys, urllib.request
from datetime import date, timedelta

SINCE = date.today() - timedelta(days=30)

def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'fitlog-market/1.0'})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode('utf-8-sig')

_treasury = {}

def treasury(column):
    """미국 재무부 일별 국채 금리(CSV). 연초에는 전년도 파일도 읽는다."""
    for year in sorted({SINCE.year, date.today().year}):
        if year not in _treasury:
            _treasury[year] = list(csv.DictReader(io.StringIO(get(
                'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
                f'daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve'
                f'&field_tdr_date_value={year}&page&_format=csv'))))
    out = []
    for rows in _treasury.values():
        for r in rows:
            if r.get(column):
                m, d, y = r['Date'].split('/')
                out.append((f'{y}-{m}-{d}', float(r[column])))
    return out

def nasdaq():
    key = os.environ.get('FRED_KEY', '').strip()
    if not key:
        raise RuntimeError('FRED_KEY 없음')
    j = json.loads(get('https://api.stlouisfed.org/fred/series/observations?series_id=NASDAQCOM'
        f'&file_type=json&observation_start={SINCE}&api_key={key}'))
    return [(o['date'], float(o['value'])) for o in j['observations'] if o['value'] not in ('', '.')]

def fx():
    j = json.loads(get(f'https://api.frankfurter.dev/v1/{SINCE}..?base=USD&symbols=KRW'))
    return sorted((d, float(v['KRW'])) for d, v in j['rates'].items())

def kospi():
    key = os.environ.get('ECOS_KEY', '').strip()
    if not key:
        raise RuntimeError('ECOS_KEY 없음')
    j = json.loads(get('https://ecos.bok.or.kr/api/StatisticSearch/'
        f'{key}/json/kr/1/100/802Y001/D/{SINCE:%Y%m%d}/{date.today():%Y%m%d}/0001000'))
    return [(f"{r['TIME'][:4]}-{r['TIME'][4:6]}-{r['TIME'][6:]}", float(r['DATA_VALUE']))
            for r in j['StatisticSearch']['row']]

SOURCES = {'kospi': kospi, 'fx': fx, 'nasdaq': nasdaq,
           'us10': lambda: treasury('10 Yr'), 'us2': lambda: treasury('2 Yr')}

def main(out):
    try:
        old = json.loads(get(os.environ['SITE_URL'].rstrip('/') + '/market.json'))['items']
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

if __name__ == '__main__':
    main(sys.argv[1])
