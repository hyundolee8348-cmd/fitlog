"""보유 ETF 종가를 받아 prices.json을 만든다. 종목 코드만 공개 파일에 있고, 수량·금액은 앱 안에만 있다.
한 곳이 막히면 다음 곳을 쓰고, 모두 실패하면 직전 게시 값을 유지한다."""
import json, os, re, sys
from datetime import date, datetime, timedelta, timezone
from fetch_market import get, limited, published

CODES = ['133690', '302190', '453850', '476550', '219480', '289670', '304660', '329750', '266360']

def naver_chart(code):
    """네이버 증권 일봉(인증키 불필요). 행 형식: ["20261208", 시가, 고가, 저가, 종가, 거래량, ...]"""
    a = date.today() - timedelta(days=14)
    t = get(f'https://api.finance.naver.com/siseJson.naver?symbol={code}&requestType=1'
            f'&startTime={a:%Y%m%d}&endTime={date.today():%Y%m%d}&timeframe=day', ua='Mozilla/5.0')
    rows = re.findall(r'\[\s*["\'](\d{8})["\']\s*,\s*[\d.]+\s*,\s*[\d.]+\s*,\s*[\d.]+\s*,\s*([\d.]+)', t)
    if not rows:
        raise ValueError('행 없음')
    d, c = sorted(rows)[-1]
    return f'{d[:4]}-{d[4:6]}-{d[6:]}', float(c)

def naver_mobile(code):
    j = json.loads(get(f'https://m.stock.naver.com/api/stock/{code}/price?pageSize=5&page=1', ua='Mozilla/5.0'))
    r = j[0]
    return r['localTradedAt'][:10], float(str(r['closePrice']).replace(',', ''))

def yahoo_last(code):
    j = json.loads(get(f'https://query1.finance.yahoo.com/v8/finance/chart/{code}.KS?range=10d&interval=1d',
                       ua='Mozilla/5.0'))['chart']['result'][0]
    pts = [(t, v) for t, v in zip(j['timestamp'], j['indicators']['quote'][0]['close']) if v is not None]
    t, v = pts[-1]
    return datetime.fromtimestamp(t, timezone(timedelta(hours=9))).date().isoformat(), float(v)

def main(out):
    try:
        old = published('prices.json')['p']
    except Exception:
        old = {}
    p, fresh = {}, 0
    for code in CODES:
        for name, f in (('naver', naver_chart), ('naver-m', naver_mobile), ('yahoo', yahoo_last)):
            try:
                d, c = limited(lambda: f(code), None, 40)
                if c > 0:
                    p[code] = {'d': d, 'c': c}; fresh += 1
                    print(f'{code}: {d} {c:g} ({name})'); break
            except Exception as e:
                print(f'::warning::{code} {name} 실패 ({type(e).__name__})')
        else:
            if code in old:
                p[code] = old[code]
    with open(out, 'w', encoding='utf-8') as f:
        json.dump({'updated': datetime.now(timezone.utc).isoformat(timespec='minutes'), 'p': p}, f, separators=(',', ':'))
    print(f'{fresh}/{len(CODES)}개 갱신')

if __name__ == '__main__':
    main(sys.argv[1])
