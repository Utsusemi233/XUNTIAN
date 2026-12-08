"""Independent four-API snapshot entry; no scheduler, strategy, or ledger writes."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parent))

from adapter import Channel, DATA, HERE, TZ, VALIDATION, dump, brief


def snapshot(day, cached_only=False):
    channel = None if cached_only else Channel()
    out = DATA / 'daily_snapshots' / day / 'tushare_channel'
    requested = day.replace('-', '')
    profiles = [
        ('daily', dict(ts_code='000001.SZ', trade_date=requested)),
        ('limit_list_d', dict(trade_date=requested, limit_type='U')),
        ('kpl_list', dict(trade_date=requested, tag='涨停')),
        ('kpl_concept_cons', dict(trade_date=requested)),
    ]
    rows = []
    for api, selection in profiles:
        if cached_only:
            matches=[]
            for path in VALIDATION.rglob('*.meta.json'):
                record=json.loads(path.read_text('utf8'))
                if record.get('api')==api and record.get('selection')==selection:
                    matches.append((record,path))
            if not matches:
                frame,meta=None,dict(api=api,status='not_sampled')
            else:
                meta,path=max(matches,key=lambda pair:(pair[0].get('status') in ('ok','empty'),pair[0].get('observed_at','')))
                data_path=path.with_name(path.name.replace('.meta.json','.parquet'))
                frame=pd.read_parquet(data_path) if meta.get('status') in ('ok','empty') and data_path.exists() else None
        else:
            frame, meta = channel.fetch(api, api + '-' + requested, folder=out, **selection)
        if frame is not None:
            # Raw samples are separated from a released complete-market dataset.
            out.mkdir(parents=True, exist_ok=True)
            frame.to_parquet(out / (api + '.parquet'), index=False)
        rows.append(dict(brief(meta), observed_at=meta.get('observed_at'), selection=selection,
                         availability='actual_receipt_only', dataset_released=False,
                         completeness='single_stock_sample' if api=='daily' else 'not_yet_validated'))
    result = dict(day=day, generated_at=datetime.now(TZ).isoformat(), status='validation_only_not_released',
                  apis=rows, formal_backfill_allowed=False,
                  release_gate=str(HERE/'validation.json'))
    dump(out/'status.json',result)
    print(json.dumps(result,ensure_ascii=False))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--day',required=True)
    parser.add_argument('--cached-only',action='store_true')
    args=parser.parse_args()
    result=snapshot(args.day,args.cached_only)
    raise SystemExit(2 if any(r['status']=='error' for r in result['apis']) else 0)
