"""Advisory tactics for the evening author. Position sizing stays with the trader."""
from datetime import datetime
import json
from pathlib import Path
import re
import gzip
import math

from .screenplay import compact

FIRST_EVENING = '2026-11-11'
PHASES = ('冰点', '启动', '主升', '高潮', '退潮', '修复')
TACTICS = ('领头板', '换手回封', '分歧低吸', '核心低吸', '主升趋势', '尾盘低吸', '转折试错', '已有可卖仓做T')
SYSTEM = ('你是环境官，只定打法，独立于立场和仓位。依据当日冻结资料，风格只作避险旁证。'
          '输出不超过1024个UTF-8字节的JSON。只写四项：阶段理由（以输入阶段开头，加一句理由，缺计算值照写未知），'
          '指数与赚钱效应（写同步或背离及方向，资料不足写未知），开放打法（从给定清单选一至三项），'
          '转向条件（写明具体指标及数值）。不得建议空仓、暂停交易或总仓位。')
GUIDANCE = '环境官意见仅供选择打法，可独立判断；在推演里说明采用的打法，意见不同时写明依据。仓位仍按自己的立场映射。'
KEYS = ('阶段理由', '指数与赚钱效应', '开放打法', '转向条件')
TRADER = Path(__file__).resolve().parent
PHASE_DIR = TRADER/'rule29/style_feedback/market_phase'
HORIZONS = ('次日验证','五日观察')
HORIZON_SYSTEM = (' 保留前四项，开放打法专指明天。另写次日验证、五日观察两个对象。'
    '每个对象写盯谁（输入观察股里的一个证券代码）、判断（一句话）、改判条件（收盘>=或收盘<=）、价位（正数）、改判后（一句话）。'
    '次日验证解释明天打法成立的前提；五日观察写未来约五个交易日的主线或核心和改判前提。均用未复权收盘元价。')


def collect_phase(day, journal, source=PHASE_DIR):
    """Reuse B's published row, or its same frozen classifier for a new close."""
    import pandas as pd
    from .rule29.observation import atomic_json
    from .market_phase import COMMIT, classify
    frame=pd.read_parquet(source/'by_day.parquet',filters=[('day','==',day)])
    if frame.empty:
        from .rule29.market_phase_backfill import features
        config=json.loads((source/'thresholds-2021-2023.json').read_text('utf8'))
        if config['source_commit']!=COMMIT:raise ValueError('阶段计算器版本与阈值不一致')
        frame=classify(features(day),config['thresholds'])
        frame=frame[frame.day==day]
    if len(frame)!=1:raise ValueError('未收到当日阶段输入')
    row=frame.iloc[0]
    from .screenplay import TZ
    fields=('phase_label','first_board','max_consecutive','ge2_count','seal_rate','promo_rate','source','local_available_at')
    item=json.loads(row[list(fields)].to_json(force_ascii=False))
    item.update(day=day,observed_at=datetime.now(TZ).isoformat(),source_commit=COMMIT)
    atomic_json(Path(journal)/(day+'-market-phase.json'),item)


def available(path, day, cutoff):
    if not path.is_file():return None
    try:
        row=json.loads(path.read_text('utf8'))
        if row['day']==day and all(datetime.fromisoformat(row[key])<=cutoff for key in ('observed_at','local_available_at') if key in row) and row.get('observed_at'):
            return row
    except (ValueError,KeyError,TypeError,OSError):
        pass
    return None


def validate(value, phase, watch=None):
    if isinstance(value,dict) and watch is not None and value.get('观察股')==watch and len(compact(value).encode('utf8'))<=1024:
        value={k:v for k,v in value.items() if k!='观察股'}
    if not isinstance(value, dict) or set(value) != set(KEYS if watch is None else KEYS+HORIZONS):
        raise ValueError('环境官须完整提供四项')
    for key in (KEYS[0], KEYS[1], KEYS[3]):
        if not isinstance(value[key], str) or not value[key].strip():
            raise ValueError('环境官缺少'+key)
    tactics = value['开放打法']
    if watch is not None:
        for key in HORIZONS:
            h=value[key]
            if isinstance(h,dict):
                symbol=re.fullmatch(r'((?:SH|SZ|BJ)\d{6})\s*[（(][^()（）\d]*[）)]',str(h.get('盯谁','')))
                if symbol and symbol[1] in watch:
                    h=dict(h,盯谁=symbol[1])
                    value=dict(value,**{key:h})
                match=re.fullmatch(r'收盘\s*(>=|<=|≥|≤)\s*(\d+(?:\.\d+)?)',str(h.get('改判条件','')))
                if match and float(match[2])==h.get('价位'):
                    direction={'≥':'>=','≤':'<='}.get(match[1],match[1])
                    h=dict(h,改判条件='收盘'+direction)
                    value=dict(value,**{key:h})
            if not isinstance(h,dict) or h.get('盯谁') not in watch or h.get('改判条件') not in ('收盘>=','收盘<='):
                raise ValueError(key+'缺可观察对象或收盘价比较方向')
            price=h.get('价位')
            if type(price) not in (float,int) or not math.isfinite(price) or price<=0 or not all(
                    isinstance(h.get(k),str) and h[k].strip() for k in ('判断','改判后')):
                raise ValueError(key+'缺判断、改判结论或价位')
    if not isinstance(tactics, list) or not 1 <= len(tactics) <= 3 or any(t not in TACTICS for t in tactics):
        raise ValueError('环境官须给可用打法')
    text = compact(value)
    if len(text.encode('utf8')) > 1024 or re.search(r'空仓|仓位|清仓|零仓|不(?:买入|交易|出手|开仓)|暂停交易|仅?观望|全.{0,2}现金|不开新仓|不参与|保持现金|不做交易', text):
        raise ValueError('环境官越过打法范围或输出超长')
    if (not value[KEYS[0]].startswith(phase) or not value[KEYS[0]][len(phase):].strip('，。 ：:；')
            or not any(x in value[KEYS[1]] for x in ('同步','背离','未知','都弱','普涨扩散','权重托指数'))
            or not re.search(r'\d', value[KEYS[3]])):
        raise ValueError('阶段与计算值不符或转向缺数值')
    return value


def advise(root, context, data, invoke):
    from .rule29.observation import atomic_json
    day = context['day']
    identity = day+'-environment-pro'+context.get('environment_run_suffix',context.get('author_run_suffix',''))
    archive = Path(root)/(day+'-environment.json')
    if archive.is_file():
        previous=json.loads(archive.read_text('utf8'))
        if identity in (previous.get('call_identity'),previous.get('first_call_identity')) or not context.get('author_run_suffix'):
            if not (previous.get('status')=='unavailable' and ('HTTP 402' in previous.get('reason','') or previous.get('call_identity') in (identity+'-format',identity+'-brief'))):
                return previous
    facts = data['今日事实']
    feedback = data.get('打法反馈') or {}
    cutoff=datetime.fromisoformat(context['information_cutoff'])
    cycle=available(Path(root)/(day+'-market-phase.json'),day,cutoff) or {}
    phase = cycle.get('phase_label')
    if phase not in PHASES:
        phase = '未知'
    style=available(Path(root)/(day+'-defensive-style.json'),day,cutoff)
    payload = dict(交易日=day, 阶段=phase, 收盘=facts.get('numbers'), 指数=data['指数量能护盘银行'].get('index'),
                   打法反馈=feedback.get('values') if feedback.get('day') == day else None,
                   阶段依据={k:cycle[k] for k in ('first_board','max_consecutive','ge2_count','seal_rate','promo_rate') if k in cycle},
                   防御风格=style or '未知', 可选打法=list(TACTICS))
    if facts.get('行情缺项'):payload['行情缺项']=facts['行情缺项']
    if facts.get('收盘交叉核验'):payload['收盘交叉核验']=facts['收盘交叉核验']
    system=SYSTEM
    if day>='2026-11-12':
        system=SYSTEM.replace('只写四项','前四项')+HORIZON_SYSTEM
        payload['观察股']={r['symbol']:r['close'] for g in data['前三题材'] for r in g['front'] if r.get('close')}
    size = len((system+compact(payload)).encode('utf8'))
    result = dict(mode='advisory', model='mimo-v2.6-pro',thinking='enabled',input_bytes=size,call_identity=identity)
    record={}
    try:
        raw=Path(root)/'calls'/(identity+'.json')
        if raw.exists():
            record=json.loads(raw.read_text('utf8'))
            result['input_bytes']=record['input_bytes']
            if record.get('error_type')=='InsufficientBalanceError':
                body,record=invoke(root,identity,system,payload,model_id='mimo-v2.6-pro')
            elif record['status']!='complete':raise ValueError('已有环境官调用：'+record['status'])
            else:body=record['response']
            phase=record['payload']['阶段']
        else:
            body, record = invoke(root, identity, system, payload, model_id='mimo-v2.6-pro')
        watch=record.get('payload',payload).get('观察股')
        try:opinion=validate(body,phase,watch)
        except ValueError as problem:
            if not watch:raise
            correction=identity+'-format'
            prompt=system+' 请修正上一份输出：'+str(problem)+'。盯谁只填观察股原代码，改判条件只填收盘>=或收盘<=，价位单列。'
            request=dict(payload,上次输出=body)
            body,record=invoke(root,correction,prompt,request,model_id='mimo-v2.6-pro')
            result.update(call_identity=correction,first_call_identity=identity,
                          input_bytes=len((prompt+compact(request)).encode('utf8')))
            try:opinion=validate(body,phase,watch)
            except ValueError:
                correction=identity+'-brief'
                prompt=(system+f' 阶段理由的头两个字必须是“{phase}”，后接逗号。所有理由、判断及改判后各不超过15个汉字；'
                        '转向条件保留阈值不超过35字。保留原来的观察股、阈值、比较方向和打法。总JSON约650字节。')
                request=dict(阶段=phase,观察股=watch,待精简意见=body)
                body,record=invoke(root,correction,prompt,request,model_id='mimo-v2.6-pro')
                result.update(call_identity=correction,input_bytes=len((prompt+compact(request)).encode('utf8')))
                opinion=validate(body,phase,watch)
        result.update(opinion=opinion,status='complete')
    except Exception as exc:
        result.update(status='unavailable', reason=str(exc)[:200])
        if type(exc).__name__=='InsufficientBalanceError':
            atomic_json(archive,result)
            raise
    result.update({k:record[k] for k in ('input_bytes','usage','reasoning_tokens','finished_at','timeout_seconds') if k in record})
    atomic_json(archive,result)
    return result


def close_receipt(day,symbol,at,source):
    for path in sorted(source.glob(day+'T*.json.gz'),reverse=True):
        with gzip.open(path,'rt',encoding='utf8') as stream:packet=json.load(stream)
        stamp=packet.get('observed_at','')
        if packet.get('day')!=day or not packet.get('session') or not day+'T15:00'<=stamp<=at.isoformat():continue
        quote=packet.get('quotes',{}).get(symbol,{})
        if (quote.get('volume') or 0)>0 and (quote.get('close') or 0)>0:
            return dict(day=day,price=quote['close'],observed_at=stamp,source=str(path))


def reconcile(day,at,calendar,journal,orders,source=None):
    source=source or TRADER.parent/'private/research/market-patterns-20261105/forward/observations'
    days=sorted(d for d in calendar if d<=day)
    rows=[]
    if not days or days[-1]!=day:return rows
    for n,key in ((1,HORIZONS[0]),(5,HORIZONS[1])):
        if len(days)<=n:continue
        issued=days[-n-1]
        path=Path(journal)/(issued+'-environment.json')
        if issued<'2026-11-12' or not path.is_file():continue
        record=json.loads(path.read_text('utf8')); opinion=record.get('opinion') or {}
        if record.get('status')!='complete' or key not in opinion:continue
        if not record.get('finished_at') or record['finished_at']>=days[-n]+'T09:15':continue
        hypothesis=opinion[key]
        evidence=[close_receipt(d,hypothesis['盯谁'],at,source) for d in days[-n:]]
        crossed=next((q for q in evidence if q and (q['price']>=hypothesis['价位'] if hypothesis['改判条件']=='收盘>='
            else q['price']<=hypothesis['价位'])),None)
        result=dict(来源日=issued,到期日=day,尺度=key,原判断=hypothesis,回执=str(path),收盘观测=evidence,
            结论=hypothesis['改判后'] if crossed else ('缺收盘回执，待核' if None in evidence else '未触及改判条件'),
            首次可证实改判日=crossed['day'] if crossed else None)
        if n==1:
            result['开放打法']=opinion['开放打法']
            buys=[r for r in orders if r.get('side')=='buy']
            result['当日逐单执行']=[{k:r.get(k) for k in ('order_id','tactic','entry_type','buy_reason','quantity','pnl')} for r in buys]
            result['打法对账']={}
            for tactic in opinion['开放打法']:
                selected=[r for r in buys if r.get('tactic')==tactic]
                filled=[r for r in selected if r.get('quantity')]
                result['打法对账'][tactic]=dict(排单数=len(selected),成交笔数=len(filled),
                    逐单盈亏=[(r['order_id'],r['pnl']) for r in filled],
                    状态='有当日成交' if filled else '有单未成交' if selected else '无该打法的执行证据')
        rows.append(result)
    return rows


if __name__=='__main__':
    import sys
    collect_phase(sys.argv[1],TRADER/'journal')
