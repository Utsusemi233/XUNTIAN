import csv
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

root = Path(__file__).resolve().parent
calendar = Path('E:/XUNTIAN/workspace/private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider/calendars/day.txt')
endpoint = 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
params = {'secid':'1.510300','klt':'101','beg':'20201201','end':'20261030','lmt':'10000','fields1':'f1,f2,f3,f4,f5,f6','fields2':'f51,f52,f53,f54,f55,f56,f57'}
tz = timezone(timedelta(hours=8))
expected = {x.strip() for x in calendar.read_text(encoding='utf-8').splitlines() if '2020-12-01' <= x.strip() <= '2026-10-30'}
outputs = {}
datasets = {}
for label, fqt in [('unadjusted', '0'), ('forward-adjusted', '1')]:
    query = dict(params, fqt=fqt)
    request = Request(endpoint + '?' + urlencode(query), headers={'User-Agent':'Mozilla/5.0'})
    with urlopen(request, timeout=30) as response:
        raw = response.read()
        received = datetime.now(tz).isoformat()
        status = response.status
    body = json.loads(raw)
    data = body.get('data') or {}
    if status != 200 or body.get('rc') != 0 or data.get('code') != '510300' or data.get('market') != 1 or not data.get('klines'):
        raise ValueError('Source did not return the requested Shanghai ETF: ' + label)
    rows = [line.split(',') for line in data['klines']]
    dates = [row[0] for row in rows]
    if len(dates) != len(set(dates)) or dates != sorted(dates) or any(len(row) != 7 for row in rows):
        raise ValueError('Invalid date or row structure: ' + label)
    for d, o, c, h, l, volume, amount in rows:
        o,c,h,l,volume,amount = map(float, (o,c,h,l,volume,amount))
        if not (0 < l <= min(o,c) <= max(o,c) <= h and volume > 0 and amount > 0):
            raise ValueError('Invalid OHLCV: ' + label + ' ' + d)
    out = root / ('ETF510300-' + label + '.csv')
    with out.open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(['date','open_cny','close_cny','high_cny','low_cny','volume_lots_100_shares','turnover_cny'])
        writer.writerows(rows)
    outputs[label] = {'path':str(out), 'sha256':hashlib.sha256(out.read_bytes()).hexdigest(), 'received_at_utc_plus_8':received, 'source_response_sha256':hashlib.sha256(raw).hexdigest(), 'source_parameters':query, 'instrument_code':data['code'], 'market':data['market'], 'instrument_name':data['name'], 'rows':len(rows), 'first_date':dates[0], 'last_date':dates[-1], 'missing_trading_dates':sorted(expected-set(dates)), 'dates_not_in_local_calendar':sorted(set(dates)-expected)}
    datasets[label] = rows
rawrows, adjusted = datasets['unadjusted'], datasets['forward-adjusted']
if [r[0] for r in rawrows] != [r[0] for r in adjusted]:
    raise ValueError('Adjusted and unadjusted date sets differ')
volume_outside = [r[0] for r in rawrows if not (float(r[4]) - .001 <= float(r[6])/(float(r[5])*100) <= float(r[3]) + .001)]
meta = {'source':'Eastmoney historical daily kline', 'endpoint':endpoint, 'instrument_reference':'https://fund.eastmoney.com/data/xininfo_510300.html', 'calendar_path':str(calendar), 'calendar_sha256':hashlib.sha256(calendar.read_bytes()).hexdigest(), 'expected_exchange_trading_days':len(expected), 'date_requested_start':'2020-12-01','date_requested_end':'2026-10-30', 'field_order':'date, open, close, high, low, volume, turnover', 'units':{'prices':'CNY per fund share','volume':'lots of 100 fund shares; checked using turnover / (volume * 100) against daily low/high on unadjusted rows', 'turnover':'CNY'}, 'unit_check_dates_outside_price_range':volume_outside, 'adjustment_note':'fqt=1 is provider forward-adjusted OHLC as retrieved; it is not established to equal a cash-dividend-reinvested total-return series. Adjustment is as of retrieval, not necessarily point-in-time as of the historical end date.', 'series_price_difference_days':sum(a[1:5]!=b[1:5] for a,b in zip(rawrows,adjusted)), 'outputs':outputs}
(root/'ETF510300-source.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps(meta,ensure_ascii=True,indent=2))
