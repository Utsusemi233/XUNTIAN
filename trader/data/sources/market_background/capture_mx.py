"""Archive narrow MX data responses for a dated market-background package."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import time

TZ=timezone(timedelta(hours=8))
ROOT=Path(__file__).resolve().parents[2]/'daily_snapshots'
SKILL=Path('C:/Users/Utsusemi/.codex/skills/mx-data/mx_data.py')
QUERIES={
 'overseas':'纳斯达克综合指数、费城半导体指数2026年11月5日收盘点位和涨跌幅，以及韩国综合指数KOSPI 2026年11月6日收盘点位和涨跌幅',
 'etf_shares':'510300.SH、510050.SH、510500.SH、588000.SH、588200.SH、588170.SH、159915.SZ，2026年11月5日和11月6日各日基金总份额及收盘价',
 'bank_tech':'中证银行指数、中证全指信息技术指数2026年11月6日收盘点位和涨跌幅',
 'margin':'2026年11月6日沪深两市融资余额、融券余额和融资融券余额',
 'turnover':'2026年11月6日上海证券交易所和深圳证券交易所股票成交额以及两市合计成交额',
}


def capture():
    # This is the fixed 11/6 probe, not a recurring collector. Preserve the
    # first attempt, including throttling, rather than silently querying again.
    for previous in ROOT.glob('*/market_background/*/manifest.json'):
        packet=json.loads(previous.read_text(encoding='utf8'))
        if any(e.get('query') in QUERIES.values() for e in packet.get('entries',[])):
            raise ValueError('fixed probe already recorded: '+str(previous))
    spec=importlib.util.spec_from_file_location('mx_data',SKILL)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    client=mod.MXData()
    now=datetime.now(TZ);root=ROOT/now.date().isoformat()/'market_background'/now.strftime('%Y%m%dT%H%M%S%f%z')
    root.mkdir(parents=True,exist_ok=False)
    def one(item):
        key,query=item;started=datetime.now(TZ)
        entry={'kind':key,'query':query,'requested_at':started.isoformat()}
        try:
            result=client.query(query);received=datetime.now(TZ)
            payload=json.dumps(result,ensure_ascii=False,indent=2).encode('utf8')
            raw=root/(key+'.json');raw.write_bytes(payload)
            entry.update(observed_at=received.isoformat(), raw_file=raw.name,
                         sha256=sha256(payload).hexdigest(), provider_status=result.get('status'))
            inner=result.get('data') or {}
            if inner.get('status') not in (None,0):
                entry.update(status='provider_error',provider_code=inner.get('code'),
                             message=inner.get('message'))
                return entry
            tables,_,rows,error=mod.MXData.parse_result(result)
            entry.update(status='ok' if not error else 'provider_error_or_empty',observed_at=received.isoformat(),
                         raw_file=raw.name,sha256=sha256(payload).hexdigest(),rows=rows,
                         provider_status=result.get('status'),message=error,
                         table_names=[x.get('source_title',x['sheet_name']) for x in tables])
        except Exception as exc:
            entry.update(status='request_error',observed_at=datetime.now(TZ).isoformat(),error_type=type(exc).__name__)
        return entry
    entries=[]
    for item in QUERIES.items():
        entry=one(item);entries.append(entry)
        print(json.dumps({k:entry.get(k) for k in ('kind','status','rows','message','error_type')},ensure_ascii=False),flush=True)
        if entry.get('provider_code') == 503 or '频繁' in str(entry.get('message','')):
            break
        time.sleep(3)
    manifest={'captured_at':now.isoformat(),'finished_at':datetime.now(TZ).isoformat(),
              'provider':'东方财富妙想金融数据（MX）','entries':entries,
              'scope':'保留供应商返回及本地取得钟；历史日期不代表当时已获得；美股本次只请求已经收盘的11月5日。'}
    (root/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    return {'run':str(root),'entries':len(entries)}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.parse_args()
    print(json.dumps(capture(),ensure_ascii=False),flush=True)
