"""Daily phase history and held-out J comparison; never writes an account."""
from pathlib import Path
from datetime import datetime,timezone,timedelta
import argparse,gzip,json,re,sys
import importlib.util,bisect
import numpy as np
import pandas as pd
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(WORK),str(HERE),str(WORK/'j-brain')]
from trader.market_phase import calibrate,classify,COMMIT,LABELS
from model_exam_minutes import named_bundle

OUT=HERE/'style_feedback/market_phase'
TZ=timezone(timedelta(hours=8))


def stock(symbol):return bool(re.fullmatch(r'SH(?:60|68)\d{4}|SZ(?:00|30)\d{4}|BJ\d{6}',symbol))


def warmup(bundle):
    """Reuse the established dated-ST/limit-price reader, before 2020 only."""
    metadata=json.loads((WORK/'private/research/market-patterns-20261105/market-cache.json').read_text('utf8'));provider=Path(metadata['provider'])
    calendar=(provider/'calendars/day.txt').read_text('utf-8-sig').splitlines();start=bisect.bisect_left(calendar,'2019-10-01');stop=bisect.bisect_left(calendar,bundle['days'][0])+1
    path=WORK/'private/research/market-patterns-20261105/grid/grid_stats.py';spec=importlib.util.spec_from_file_location('phase_existing_grid',path);grid=importlib.util.module_from_spec(spec);spec.loader.exec_module(grid)
    symbols=bundle['symbols'];days=np.array(calendar[start:stop]);shape=(len(days),len(symbols));close=np.full(shape,np.nan);factor=np.full(shape,np.nan);volume=np.full(shape,np.nan)
    for j,symbol in enumerate(symbols):
        if not stock(symbol):continue
        for name,target in [('close',close),('factor',factor),('volume',volume)]:target[:,j]=grid.partial_bin(provider/'features'/symbol.lower()/(name+'.day.bin'),start,stop)
    with np.errstate(invalid='ignore',divide='ignore'):raw=np.rint(close/factor*100)
    bands=grid.regime_bands(days,np.array(symbols),(WORK/'private/research/market-patterns-20261105/inputs/hf-st.txt').read_text('utf-8-sig').splitlines())
    valid=np.isfinite(raw)&(raw>0)&np.isfinite(volume)&(volume>0)&(factor>0);state=np.full(len(symbols),-1,dtype='int16')
    for i in range(1,len(days)-1):
        known=valid[i]&valid[i-1]&(np.abs(factor[i]-factor[i-1])<np.abs(factor[i])*1e-6)
        upper=np.floor((raw[i-1]*(100+bands[i])+50)/100)
        up=known&(raw[i]==upper);state=np.where(~known,-1,np.where(~up,0,np.where(state>=0,state+1,-1))).astype('int16')
    # Only accept a continuing streak if the cross-source Jan2 theoretical
    # upper limit agrees exactly; otherwise retain explicit unknown.
    predicted=np.floor((raw[-2]*(100+bands[-1])+50)/100)
    target=np.rint(bundle['data']['upper'][0]/bundle['data']['factor'][0]*100)
    compatible=(predicted==target)&np.isfinite(target)
    state=np.where((state>=1)&~compatible,-1,state).astype('int16')
    return state,dict(start=str(days[0]),last=str(days[-2]),provider=str(provider),reader=str(path),known=int((state>=0).sum()),unknown=int((state<0).sum()),continuing_streaks=int((state>=1).sum()),cross_source_limit_validation=True)


def daily_row(day,symbols,up,touched,prior,active,source,received):
    heights=np.where(up,np.where(prior>=0,prior+1,-1),0).astype('int16')
    pool=prior>=1;missing=int((pool&~active).sum());ok=int((pool&up&(heights==prior+1)).sum());n=int(pool.sum())
    unknown=int((up&(heights<0)).sum());height=int(heights.max(initial=0));rungs=len(set(heights[heights>=2]))
    result=dict(day=day,market_closed_at=day+'T15:00:00+08:00',local_available_at=received,source=source,stock_count=int(active.sum()),max_consecutive=height,first_board=int((heights==1).sum()),ge2_count=int((heights>=2).sum()),ge3_count=int((heights>=3).sum()),ge5_count=int((heights>=5).sum()),rungs_filled=rungs,ladder_completeness=round(rungs/(height-1),4) if height>=3 else 0.,promo_pool=n,promo_ok=ok,promo_missing=missing,promo_rate=ok/n if n>=10 and not missing else None,seal_rate=float(up.sum()/touched.sum()) if touched.any() else None,limit_up_count=int(up.sum()),touched_count=int(touched.sum()),height_unknown=unknown,height_complete=unknown==0,seal_scope='日高触板/收盘封板价格代理，不把盘后席位或资金身份补进历史')
    return result,heights


def features(through):
    bundle=named_bundle();D=bundle['data'];symbols=bundle['symbols'];mask=np.array([stock(a) for a in symbols]);previous,warmup_evidence=warmup(bundle);rows=[]
    generated=datetime.now(TZ).isoformat();last={}
    for i,day in enumerate(bundle['days']):
        if day>through:break
        active=mask&(D['amount'][i]>0)&np.isfinite(D['close'][i])&(D['close'][i]>0)&np.isfinite(D['high'][i])&(D['high'][i]>0)&(D['upper'][i]>0)&(D['factor'][i]>0)
        up=active&(np.abs(D['close'][i]-D['upper'][i])<=np.abs(D['factor'][i])*.0051)
        touched=active&(D['high'][i]>=D['upper'][i]-np.abs(D['factor'][i])*.0051)
        row,previous=daily_row(day,symbols,up,touched,previous,active,'fixed extended-inputs/bundle.pkl',generated);rows.append(row)
    last=dict(zip(symbols,previous.tolist()));observations=WORK/'private/research/market-patterns-20261105/forward/observations';selected={}
    for path in sorted(observations.glob('*.json.gz')):
        if path.name[:10]<=rows[-1]['day'] or path.name[:10]>through:continue
        with gzip.open(path,'rt',encoding='utf8') as stream:batch=json.load(stream)
        day=batch.get('day');received=batch.get('observed_at','')
        if not batch.get('session') or day!=path.name[:10] or received<day+'T15:00':continue
        if day not in selected or received>selected[day][1]['observed_at']:selected[day]=(path,batch)
    for day,(path,batch) in sorted(selected.items()):
        quotes={a:q for a,q in batch['quotes'].items() if stock(a)};symbols=list(dict.fromkeys([*last,*quotes]));up=[];touched=[];active=[]
        for a in symbols:
            q=quotes.get(a,{})
            valid=all(isinstance(q.get(k),(int,float)) and q[k]>0 for k in ('close','high','upper','volume'))
            active.append(valid);up.append(bool(valid and abs(q['close']-q['upper'])<=.0051));touched.append(bool(valid and q['high']>=q['upper']-.0051))
        row,h=daily_row(day,symbols,np.array(up),np.array(touched),np.array([last.get(a,-1) for a in symbols]),np.array(active),str(path),batch['observed_at']);rows.append(row);last=dict(zip(symbols,h.tolist()))
    result=pd.DataFrame(rows);result.attrs['warmup']=warmup_evidence;return result


def compare_j(phases,source,out):
    table=phases.set_index('day');days=sorted(table.index);details=[];wanted={'冰点','退潮','主升','高潮'}
    quotes=[];verified={}
    for line in Path(source).read_text('utf8').splitlines():
        record=json.loads(line)
        for quote in record.get('J的剧本原话',[]):
            verified[quote['消息键']]=quote;quotes.append(quote)
    # C's verified exact message IDs identify J. Do not infer J from nickname,
    # forwarded content, or a classmate using the same vocabulary.
    raw=WORK/'j-brain/data/chat_all.jsonl';uids=set()
    if raw.exists():
        for line in raw.read_text('utf8').splitlines():
            row=json.loads(line)
            if str(row['gid'])+':'+str(row['id']) in verified:uids.add(row['sender_uid'])
        seen=set(verified)
        with raw.open(encoding='utf8') as stream:
            for line in stream:
                row=json.loads(line);identity=str(row['gid'])+':'+str(row['id'])
                if identity in seen or row['sender_uid'] not in uids or any(row.get(k) for k in ('forwarded','recalled','system','text_conflict')):continue
                if not re.search('冰点|退潮|主升|高潮',row.get('text','')):continue
                seen.add(identity);stamp=datetime.fromisoformat(row['time'].replace('Z','+00:00')).astimezone(TZ).isoformat()
                quotes.append(dict(消息键=identity,时间=stamp,原话=row['text']))
    for quote in quotes:
            text=quote['原话'];terms=set(re.findall('冰点|退潮|主升|高潮',text));stamp=quote['时间'];day=stamp[:10]
            if not terms:continue
            explicit=bool(re.search(r'市场|大盘|情绪|今天|今日|现在|这轮|这一轮|整体|全场',text))
            contextual=bool(re.search(r'明天|明日|下周|昨天|昨日|历史|去年|如果|一旦|若是|假如|不是|不算|并非|高不高潮|还没|还未|等冰点|要看到.*冰点|差一次.*退潮|都在喊|高潮点位',text))
            thematic=bool(re.search(r'这个板块|其他的板块|现在应用',text)) and not bool(re.search(r'整体|全场|大盘',text))
            eligible=len(terms)==1 and explicit and not contextual and not thematic and day in table.index
            expected=next(iter(terms)) if len(terms)==1 else None
            prior=[d for d in days if d<day or d==day and stamp[11:16]>='15:00'];asof=prior[-1] if prior else None
            actual=table.loc[day,'phase_label'] if day in table.index else None
            causal=table.loc[asof,'phase_label'] if asof else None
            details.append(dict(day=day,published_at=stamp,message_id=quote['消息键'],quote=text,j_phase=expected,phase_at_same_close=actual,asof_closed_day=asof,phase_known_at_message=causal,eligible=eligible,same_close_match=eligible and actual==expected,causal_match=eligible and causal==expected,exclusion=None if eligible else '多阶段/个股题材/问句/转述/未来等待/历史或否定语境，保留原句待C线判读'))
    detail=pd.DataFrame(details);detail.to_csv(out/'J逐句对照.csv',index=False,encoding='utf-8-sig');summary=[]
    labels_by_day={}
    for r in details:
        if r['eligible']:labels_by_day.setdefault(r['day'],set()).add(r['j_phase'])
    for label in ['冰点','退潮','主升','高潮']:
        quotes=[r for r in details if r['eligible'] and r['j_phase']==label];selected={r['day']:r for r in quotes if len(labels_by_day[r['day']])==1};selected=list(selected.values());n=len(selected)
        summary.append(dict(J阶段=label,句数=len(quotes),天数=n,同日收盘吻合=sum(r['same_close_match'] for r in selected),同日吻合率=sum(r['same_close_match'] for r in selected)/n if n else None,当时可见吻合=sum(r['causal_match'] for r in selected),当时可见吻合率=sum(r['causal_match'] for r in selected)/n if n else None))
    pd.DataFrame(summary).to_csv(out/'J吻合率.csv',index=False,encoding='utf-8-sig')
    lines=['| J阶段 | 原句 / 去重交易日 | 同日收盘吻合率 | 经济时点可计算吻合率 |','|---|---:|---:|---:|']
    for r in summary:lines.append(f"| {r['J阶段']} | {r['句数']} / {r['天数']} | {r['同日吻合率']:.1%} | {r['当时可见吻合率']:.1%} |" if r['天数'] else f"| {r['J阶段']} | {r['句数']} / 0 | 缺样本 | 缺样本 |")
    (out/'J吻合率.md').write_text('\n'.join(lines)+'\n\n同日收盘列为事后描述；盘中原话只对照此前已收盘行情。同日多阶段原话不进日吻合分母。历史数据事后取得，不冒充当时实收快照；原句不进入校准或交易员输入。\n',encoding='utf8')
    return dict(quotes=len(details),eligible=sum(r['eligible'] for r in details),training_quotes_used=0,identity_source=str(source),raw_source=str(raw),verified_sender_identities=len(uids))


def run(through,out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True);daily=features(through);calibration=calibrate(daily);(out/'thresholds-2021-2023.json').write_text(json.dumps(calibration,ensure_ascii=False,indent=2),encoding='utf8');(out/'warmup.json').write_text(json.dumps(daily.attrs['warmup'],ensure_ascii=False,indent=2),encoding='utf8')
    result=classify(daily,calibration['thresholds']);result['source_commit']=COMMIT;result.to_parquet(out/'by_day.parquet',index=False);result.to_csv(out/'by_day.csv',index=False,encoding='utf-8-sig')
    j=compare_j(result,WORK/'trader/带教/同日剧本对照材料.jsonl',out)
    summary=dict(rows=len(result),first=result.day.min(),last=result.day.max(),missing_phase=int(result.phase.isna().sum()),training_rows=calibration['n'],latest=result.iloc[-1].where(pd.notna(result.iloc[-1]),None).to_dict(),J=j,source_commit=COMMIT,model_calls=0,account_writes=0)
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,default=str),encoding='utf8');print(json.dumps(summary,ensure_ascii=False,default=str));return summary

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--through',default=datetime.now(TZ).date().isoformat());a=p.parse_args();run(a.through)
