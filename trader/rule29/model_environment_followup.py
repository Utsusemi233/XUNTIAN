"""Priority 5, after the officer trial: raw-receipt perturbation and auction groups.

Audit method adapted from TSP 9b85efb backend/app/backtest/evidence.py;
production recognition/matching is reused in an in-memory database only.
"""
from pathlib import Path
from copy import deepcopy
from contextlib import closing
from datetime import datetime,timedelta
from hashlib import sha256
from unittest.mock import patch
import gzip,json,sqlite3,sys
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(WORK),str(HERE)]
from trader import intraday,screenplay
from trader.ledger import Ledger,SCHEMA
from trader.data.sources.live_market import native_minutes
from observation import atomic_json


def raw_variant(value,point,mode):
    if not isinstance(value,list):return deepcopy(value)
    result=[]
    for original in value:
        row=deepcopy(original);stamp=row.get('received_at') or row.get('supplier_time') if isinstance(row,dict) else None
        future=stamp and datetime.fromisoformat(stamp)>point
        if future and mode=='truncate':continue
        if future and mode=='perturb':
            for field in ('open','high','low','close','last_price','previous_close','upper','lower','bid_price1','ask_price1','volume','amount_yuan','amount_raw'):
                if isinstance(row.get(field),(float,int)) and not isinstance(row[field],bool):row[field]*=1.731
        result.append(row)
    return result


def replay(ledger,opening,actions,day,point,mode):
    state=deepcopy(opening);fills=[];wanted=screenplay.symbols(state['screenplay_plan']);start=datetime.fromisoformat(day+'T09:31:00+08:00')
    original=native_minutes._archived
    def archive(path):return raw_variant(original(path),point,mode)
    source_cut=point if mode=='truncate' else datetime.fromisoformat(day+'T15:30:00+08:00')
    with closing(sqlite3.connect(':memory:')) as scratch,patch.object(native_minutes,'_archived',side_effect=archive),patch.object(ledger,'write',side_effect=RuntimeError('audit禁止写正式账本')):
        scratch.executescript(SCHEMA);scratch.executemany('INSERT INTO actions VALUES(?,?)',actions)
        for visible,events,_ in native_minutes.polls(day,source_cut,wanted,since=start):
            if visible>point:break
            clocks=[dict(symbol=o['symbol'],day=day,kind='clock',end_at=visible.isoformat()) for o in state['orders'] if o['execute_day']==day and o['status']=='pending']
            traded,_=intraday.match_book(ledger,scratch,state,events+clocks,visible,replay=True);fills.extend(traded)
    signature=dict(recognition=[{k:r.get(k) for k in ('branch','at')} for r in state.get('screenplay_log',[]) if 'observations' in r],orders=[{k:o.get(k) for k in ('id','symbol','status','filled_at','actual_quantity','reason','last_wait_reason')} for o in state['orders'] if o['execute_day']==day],trades=[{k:t.get(k) for k in ('order_id','symbol','side','quantity','price','day','recorded_at')} for t in fills])
    return signature


def audit(out,day):
    path=WORK/'trader/books.sqlite'
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute("SELECT state FROM history WHERE at>=? AND at<? ORDER BY at DESC,seq DESC LIMIT 1",(day+'T09:30:00+08:00',day+'T09:31:00+08:00')).fetchone()
        if not row:return dict(status='missing_opening_state',passed=False)
        opening=json.loads(row[0]);book=opening['portfolio_id'];actions=db.execute('SELECT id,body FROM actions').fetchall();cfg=dict(db.execute('SELECT key,value FROM config'))
        actual=[json.loads(r[0]) for r in db.execute('SELECT body FROM trades WHERE book=? AND day=?',(book,day))]
    # Ledger.__init__ writes schema/config. Avoid it; initialize the same
    # immutable engine context from the existing read-only config instead.
    ledger=Ledger.__new__(Ledger);ledger.path=path.resolve();ledger.calendar=json.loads(cfg['calendar']);ledger.mode='paper'
    from trader.ledger import ACCOUNT_DIRECTORY
    ledger.account_directory=ACCOUNT_DIRECTORY
    recorded=[t.get('recorded_at') or t.get('at') for t in actual];recorded=sorted(x for x in recorded if x)
    reconciliation=json.loads((WORK/'trader/journal'/f'{day}-screenplay-reconciliation.json').read_text('utf8'))
    recognised=[r['at'] for r in reconciliation.get('recognition',[]) if r.get('at')]
    cuts=sorted(set(([recognised[0]] if recognised else [])+([recorded[0],recorded[-1]] if recorded else [])))
    if len(cuts)<3:cuts=sorted(set(cuts+[day+'T10:00:00+08:00',day+'T14:45:00+08:00']))[:3]
    results=[]
    for text in cuts:
        point=datetime.fromisoformat(text);base=replay(ledger,opening,actions,day,point,'baseline')
        for mode in ('truncate','perturb'):
            compared=replay(ledger,opening,actions,day,point,mode);same=base==compared
            results.append(dict(cutoff=text,mode=mode,passed=same,recognition=len(base['recognition']),trades=len(base['trades']),baseline_sha256=sha256(json.dumps(base,sort_keys=True).encode()).hexdigest(),changed_parts=[k for k in base if base[k]!=compared[k]]))
    result=dict(day=day,passed=all(r['passed'] for r in results),checks=results,actual_trade_count=len(actual),account_writes=0,model_calls=0,scope='固定当时预案/开盘库存；归档接收时钟后的原始价量截断/扰动，经同一polls与共享撮合器比较截止前认法、订单、成交；不声称检验模型训练知识或当时预案本身')
    atomic_json(out/'replay-audit.json',result);return result


def auction(out,day):
    journal=WORK/'trader/journal';source=journal/f'{day}-auction-0925.json'
    if not source.exists():return dict(day=day,status='missing_native_auction',groups=[])
    receipt=json.loads(source.read_text('utf8'));reconciliation=json.loads((journal/f'{day}-screenplay-reconciliation.json').read_text('utf8'))
    correct={k for k,v in reconciliation.get('recognition_assessment',{}).items() if v=='observed_conditions_matched'}
    with closing(sqlite3.connect((WORK/'trader/books.sqlite').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute("SELECT state FROM history WHERE at>=? AND at<? ORDER BY at DESC,seq DESC LIMIT 1",(day+'T15:00:00+08:00',day+'T16:00:00+08:00')).fetchone()
        if not row:return dict(day=day,status='missing_close_state',groups=[])
        state=json.loads(row[0]);trades=[json.loads(r[0]) for r in db.execute('SELECT body FROM trades WHERE book=? AND day=?',(state['portfolio_id'],day))]
    wanted={o['symbol'] for o in state['orders'] if o['execute_day']==day and o.get('screenplay_branch') in correct and o['action'] in ('buy','add')}
    bought={t['symbol'] for t in trades if t['side']=='buy'};groups=[]
    for symbol in sorted(wanted):
        event=receipt.get('rows',{}).get(symbol)
        if not event or not event.get('auction_price_verified'):continue
        groups.append(dict(symbol=symbol,group='认对且买' if symbol in bought else '认对未买',auction_price=event['price'],auction_amount=event.get('auction_amount_yuan'),received_at=event['observed_at'],next_close_return=None))
    dates=[];observations=WORK/'private/research/market-patterns-20261105/forward/observations'
    for path in sorted(observations.glob('*.json.gz')):
        if path.name[:10]<=day:continue
        with gzip.open(path,'rt',encoding='utf8') as stream:batch=json.load(stream)
        if batch.get('session') and batch.get('quotes'):dates.append(batch)
    next_batch=dates[0] if dates else None
    if next_batch:
        for row in groups:
            q=next_batch['quotes'].get(row['symbol'],{})
            if q.get('close',0)>0:row['next_close_return']=q['close']/row['auction_price']-1
    result=dict(day=day,status='complete' if next_batch else 'pending_next_session_close',next_session=next_batch.get('day') if next_batch else None,groups=groups,missing_auction=sorted(wanted-{r['symbol'] for r in groups}),definition='认对=当日认法匹配且收盘未失效，不等于故事因果为真；使用自存09:25验证回执，未以9:31开盘代理填缺',account_writes=0)
    atomic_json(out/'auction-comparison.json',result);return result


def run(out,day):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    result=dict(replay=audit(out,day),auction=auction(out,day));atomic_json(out/'summary.json',result);return result
