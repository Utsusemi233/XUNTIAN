from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json, os, tempfile, time, requests
import numpy as np
import pandas as pd
OUT=Path(__file__).resolve().parent
WORK=OUT.parents[2]
P=WORK/'private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider'
cache=Path(tempfile.gettempdir())/'xuntian_v32_market'
cache.mkdir(exist_ok=True)
def ts(api, fields, **params):
    key=api+'_'+('_'.join(str(v) for v in params.values()))+'_'+fields.replace(',','-')
    target=cache/(key+'.json')
    if not target.exists():
        for attempt in range(6):
            try:
                resp=requests.post(os.environ['TUSHARE_API_URL'],json=dict(api_name=api,token=os.environ['TUSHARE_TOKEN'],params=params,fields=fields),timeout=(8,32))
                if resp.status_code==429:
                    time.sleep(4*(attempt+1))
                resp.raise_for_status()
                result=resp.json()
                if result['code']: raise ValueError(str(result.get('msg',''))[:100])
                target.write_text(json.dumps(result['data'],ensure_ascii=False),encoding='utf8')
                break
            except (ValueError,requests.RequestException) as exc:
                if attempt==5: raise
                time.sleep(1+attempt)
    data=json.loads(target.read_text('utf8'))
    return pd.DataFrame(data['items'],columns=data['fields'])

import re
JROOT=WORK/'private/research/speaker-edge-20261105'
I=pd.DataFrame(json.loads((JROOT/'scoring/market/industry-20260727.json').read_text('utf8')))
I=I[I.code.str.match(r'^(sh\.6|sz\.[03])') & I.industry.ne('')].copy()
I['sym']=I.code.str.replace('.','',regex=False).str.upper()
def market():
    # Actual exchange ceilings handle ST, board-specific limits, and ex-right dates.
    cal=pd.DatetimeIndex(pd.to_datetime((P/'calendars/day_future.txt').read_text().split())).unique().sort_values()
    cal=cal[(cal>='2026-07-22')&(cal<='2026-11-13')]
    def daily(day):
        d=day.strftime('%Y%m%d')
        def get(api,fields):
            df=ts(api,'ts_code,'+fields,trade_date=d,limit=5000)
            if len(df)==5000:
                extra=ts(api,'ts_code,'+fields,trade_date=d,limit=5000,offset=len(df))
                df=pd.concat([df,extra]).drop_duplicates('ts_code')
            if df.ts_code.duplicated().any():raise ValueError('分页股票重复')
            return df.set_index('ts_code')
        raw=get('daily','open,high,low,close').join(get('stk_limit','up_limit')).join(get('adj_factor','adj_factor'))
        raw=raw[raw.index.str.match(r'^(6\d{5}\.SH|[03]\d{5}\.SZ)$')].copy()
        raw['sealed']=np.isclose(raw.close,raw.up_limit,rtol=0,atol=.001)
        raw['locked']=raw.sealed & raw.low.eq(raw.high)
        raw['op']=raw.open*raw.adj_factor;raw['cl']=raw.close*raw.adj_factor
        raw['sym']=raw.index.str[-2:]+raw.index.str[:6];raw['day']=day
        return raw[['sym','day','locked','sealed','op','cl']]
    with ThreadPoolExecutor(4) as pool: return pd.concat(pool.map(daily,cal),ignore_index=True)

def signals():
    chat={}
    for s in (WORK/'j-brain/data/chat_all.jsonl').open(encoding='utf8'):
        r=json.loads(s)
        if r['sender_uid']=='u_y3zSTwG2cZaAx40SC9cebg' and not any(r.get(k) for k in ('forwarded','recalled','system','text_conflict')):
            chat[r['gid']+':'+r['id']]=r
    rows=[]
    def add(who,at,sym,uid,kind,source,quote):
        stamp=pd.Timestamp(at).tz_convert('Asia/Shanghai').tz_localize(None)
        rows.append(dict(speaker=who,at=stamp,sym=sym,id=uid,kind=kind,source=source,quote=quote))
    names=dict(zip(I.sym,I.code_name))
    aliases={sym:[s for s in [n,n[:2],n[-2:]] if len(s)>=2] for sym,n in names.items()}
    exclusions={'股份','科技','信息','集团','发展','银行','能源','电子','材料','工业','文化','生物','传媒','电气','智能','医药','汽车','电力','环保','控股','高科','机电','股份','重工','投资','软件','光电','通信','股份','装备','建设','医疗','新材','新能','国际','教育','证券','置业','制药','地产','机器','机器人'}
    def explicit(sym,q):
        return sym[2:] in q or any(a in q for a in aliases.get(sym,[]) if a not in exclusions)
    reviewed=JROOT/'j/judgments.jsonl'
    for s in reviewed.read_text('utf8').splitlines():
        r=json.loads(s);sym=r['symbol']
        if sym in names and r['direction']=='up' and explicit(sym,r['quote']):
            add('J',r['published_at'],sym,r['message_id'],'已审看涨',str(reviewed.relative_to(WORK)),r['quote'])
    labels=WORK/'j-brain/labels'
    partdir=WORK/'j-brain/data/label_parts'
    for f in sorted(list(labels.glob('*.json'))+[f for f in partdir.glob('*.json') if not (labels/f.name).exists()]):
        data=json.loads(f.read_text('utf8'))
        parts=[(data,None)] if f.parent==labels else [(p['value'],p['source_ids']) for p in data.get('parts',[]) if p.get('value')]
        for obj,lookup in parts:
            for key in ('动作','可检验预判','未定期判断'):
                for e in obj.get(key,[]):
                    ids=e.get('source_ids',[]); ids=[x for x in ids if isinstance(x,str)]
                    if lookup:
                        # Part-local J numbers are not message IDs. Match the quoted native text in this part instead.
                        ids=[i for i in lookup if i in chat and len(chat[i]['text'].strip())>=3 and chat[i]['text'].strip() in e.get('quote','')]
                    src=[(i,chat[i]) for i in ids if i in chat]
                    if not src: continue
                    src.sort(key=lambda pair:pair[1]['time'])
                    raw=' / '.join(r['text'] for _,r in src)
                    q=e.get('quote','');target=e.get('target',e.get('stock','')) or ''
                    if key=='动作':
                        if e.get('action') not in ('buy','plan','call'):continue
                        if e.get('action')=='buy' and e.get('action_date') not in (None,'',f.stem): continue
                        sym=str(e.get('code','')).upper()
                        syms=[sym] if sym in names else []
                    else:
                        syms=[s for s,n in names.items() if n in target or s[2:] in target]
                    for sym in syms:
                        if not explicit(sym,raw) or not explicit(sym,q):continue
                        add('J',src[-1][1]['time'],sym,src[-1][0],key,str(f.relative_to(WORK)),q)
    # Positive calls manually read against the speaker's original message and preceding context.
    chosen={('09-18',1887):'中际旭创',('09-21',3988):'近岸蛋白',('09-22',4650):'特发信息',('09-23',5890):'近岸蛋白',
        ('09-30',7850):'吉鑫科技',('10-15',13116):'果麦文化',('10-23',6109):'新北洋',('10-26',7296):'大业股份',('10-28',9003):'海洋王',('10-23',6011):'利亚德',('10-29',10284):'东方嘉盛',('10-30',11202):'桂林三金',('11-09',19415):'城市传媒',
        ('11-10',20217):'日出东方',('11-11',22154):'大晟文化'}
    snap=WORK/'private/data_feeds/wechat/wechat-20261114T230153620323+0800/jsonl/yangshen.jsonl'
    for s in snap.open(encoding='utf8'):
        r=json.loads(s);k=(r['source_time_local'][5:10],r['local_id']);n=chosen.get(k)
        if n and r['sender_username']=='wxid_nf5k2dvy7boh12':
            match=I[I.code_name.str.replace(r'^(\*?ST)','',regex=True)==n]
            if len(match)==1:add('yang',r['source_time_local'],match.sym.iloc[0],r['server_id'],'明确原话',str(snap.relative_to(WORK)),r['content'])
    return pd.DataFrame(rows).drop_duplicates(['speaker','id','sym']).sort_values(['at','sym']).reset_index(drop=True)

# Source-only adjudication; use message ID and stock, not row positions, for repeatability.
APPROVED=set("""928263807:7680753388308518459@SH603918
928263807:7680753388308518459@SZ002195
1094025868:7704628652607722116@SZ300663
1094025868:7680755213561651503@SZ300996
1094025868:7680755209234559601@SH603580
1094025868:7680755209234559668@SZ300133
928263807:7680753294684303556@SH603859
1094025868:7680755159193473801@SZ003032
928263807:7680753238921956331@SH603039
928263807:7680753238921956331@SZ002131
1094025868:7704628528772030820@SZ002131
928263807:7680753182533380233@SH603580
1094025868:7680754989892872314@SH603039
1094025868:7680754981310728228@SZ002425
1094025868:7680754981310728171@SZ002131
1094025868:7680754904291009709@SZ002475
928263807:7680752959294655569@SZ003032
928263807:7680752959294655483@SH605179
1094025868:7704628244639828825@SZ300308
928263807:7680752933528654097@SZ301205
928263807:7680752877087788104@SH600588
928263807:7680752877087788104@SH601858
928263807:7680752877087788104@SZ002474
928263807:7680752877087788104@SZ300996
928263807:7680752877087788132@SZ300996
928263807:7680752869606341284@SZ300996
1094025868:7680754269093609180@SZ002721
928263807:7680752636619645354@SH603106
928263807:7680752636619645354@SZ002721
928263807:7680774507847138860@SZ300996
928263807:7680755884078467491@SH603106
928263807:7680755884078467491@SZ002721
928263807:7680752528904829842@SH603636
928263807:7680774039078933960@SZ300862
1094025868:7680753696936346411@SZ300862
928263807:7680774039078933596@SH603031
928263807:7680755703240969996@SH603031
928263807:7680752490396117277@SZ000597
928263807:7680774026780380928@SZ000597
1094025868:7704627577698808587@SH600613
1094025868:7704627569839802272@SZ002900
928263807:7680777564864652442@SZ301080
928263807:7680774013342131339@SZ300189
928263807:7680774009857839024@SH600313
1094025868:7704627398694576335@SH603228
928263807:7680755562230603011@SH688825
1094025868:7680753462544964955@SZ001367
928263807:7678230624380322931@SZ000628
928263807:7678241674494257968@SH688256
928263807:7678244555912016643@SH600613
1094025868:7704627303386126523@SZ002491
1094025868:7678538590044683087@SZ002886
928263807:7680009007031384752@SH603618
928263807:7680064901570006158@SH603618
928263807:7680770117492906121@SH600613
928263807:7680770100377297150@SH600664
928263807:7680770079671090843@SH603179
928263807:7680770079671090843@SH605288
928263807:7681136142464247794@SH600127
928263807:7681505588574945427@SH600506
928263807:7681541725620980552@SH600127
928263807:7681558657055833022@SH688256
928263807:7681562057323794904@SZ002536
928263807:7682620216794729084@SZ000070
928263807:7682671847396323951@SZ300413
146329994:7683525816043163977@SH688256
146329994:7683525816043163977@SZ300308
928263807:7682998115345096060@SH605577
928263807:7683027776685113480@SH601999
928263807:7683075599686423187@SH688256
146329994:7683525808095781022@SH601869
146329994:7683525808095781028@SH601869
146329994:7704628897935609342@SZ300308
928263807:7683525335420837417@SZ301357
928263807:7683424187459154997@SH600105
928263807:7683424187459154997@SH600172
928263807:7683424187459154997@SH603083
928263807:7683446638681430029@SH600825
928263807:7683447712959108173@SH601999
928263807:7683802515186285901@SH600105
928263807:7683802515186285901@SH603083
928263807:7683802378430587461@SH600105
928263807:7684177212912706450@SZ002902
928263807:7684117852306262239@SH600105
928263807:7684177156635662081@SH603083
928263807:7684177075089481924@SH600105
928263807:7684176001960807462@SZ300476
928263807:7685411864809262987@SH603083
928263807:7685411834465533152@SZ000823
928263807:7685411826334005448@SH603083
928263807:7685773569107884451@SZ002902
928263807:7686143877290038074@SH688256
928263807:7686428904619644986@SH600176
146329994:7704628881028121396@SZ300394
928263807:7686712552681989029@SH600176
928263807:7686712552681989029@SZ002080
6257737981519602531@SZ300308
928263807:7686743557231902291@SZ000410
928263807:7686754815584831313@SZ000410
928263807:7686762094265530302@SH600176
332996812215650513@SH688137
8085213535611186152@SZ000070
860316836:7688159227693733591@SH600770
1794907445684631136@SH688137
860316836:7688625887137052583@SZ002080
860316836:7688626038735495944@SZ002080
860316836:7688908543251913710@SH600184
860316836:7688908543251913710@SZ000045
146329994:7704628861798607880@SH688361
146329994:7704628849244651692@SZ300308
146329994:7704628845430923338@SZ300308
146329994:7704628840634546817@SH688795
860316836:7694536904723992820@SH600621
860316836:7694536904723992820@SH601519
860316836:7694553208889298128@SH605287
860316836:7696165402582571218@SZ301218
860316836:7696325712674575324@SZ002242
860316836:7696721140552294833@SH601811
860316836:7696721140552294833@SH603230
146329994:7704628793932817985@SH688361
860316836:7697489201515767041@SH603230
146329994:7704628785444991879@SH688825
146329994:7704628785444992000@SH688825
146329994:7704628777473829516@SZ300308
146329994:7704628777473829374@SZ300308
146329994:7698580171252870199@SZ301205
860316836:7698940092825739191@SZ002343
860316836:7698963664202898394@SZ301159
146329994:7704628769397581400@SZ300308
146329994:7704628769397581093@SZ300308
860316836:7699299565391388155@SH600487
860316836:7699317577202980399@SH600487
860316836:7699331118917611730@SH600487
860316836:7699335561325962855@SZ002249
860316836:7699479874802348335@SH600487
5046770191599438247@SZ300296
860316836:7700815306070886429@SH603331
146329994:7700843712040824102@SH688795
860316836:7700880662469925869@SZ002724
860316836:7701161419057641949@SZ002376
860316836:7701163134258986897@SH603089
860316836:7701183912539783971@SZ002009
860316836:7701528274872803077@SH603528
860316836:7701557794067993766@SZ000678
1808706110565710512@SZ002889
860316836:7702280130113674302@SZ000058
860316836:7702280130113674302@SZ000678
860316836:7702288277408318628@SZ002708
860316836:7702295535390631789@SZ002948
5464006449887666045@SZ002275
146329994:7702368322660423787@SZ300308
1046236037:7703741891382774971@SZ002242
1046236037:7704935977988126134@SZ002275
4129389506401393429@SH600229
4154462769680078005@SH603366
2545059625726151730@SH600892""".split())
def run():
    x=signals()
    x=x[(x.speaker=='yang') | (x.id+'@'+x.sym).isin(APPROVED)].copy()
    x['speech_day']=x['at'].dt.normalize()
    x=x.sort_values('at').drop_duplicates(['speaker','speech_day','sym']).copy()
    cached=cache/'v32_call_market.pkl'
    raw=pd.read_pickle(cached) if cached.exists() else market()
    closes=raw.pivot(index='day',columns='sym',values='cl').sort_index()
    op=raw.pivot(index='day',columns='sym',values='op').reindex_like(closes)
    locked=raw.pivot(index='day',columns='sym',values='locked').reindex_like(closes)
    sealed=raw.pivot(index='day',columns='sym',values='sealed').reindex_like(closes).eq(True)
    prior=sealed.shift(1).rolling(5,min_periods=5).max().eq(1)
    calendar=closes.index
    industries=I.set_index('sym').industry.reindex(closes.columns)
    # Anchor Tushare's November extension to each stock's last overlapping Qlib close.
    days=pd.DatetimeIndex(pd.to_datetime((P/'calendars/day.txt').read_text().split()))
    common=calendar.intersection(days)
    for sym in closes.columns:
        folder=P/'features'/sym.lower()
        if not (folder/'close.day.bin').is_file():continue
        def local(field):
            v=np.fromfile(folder/(field+'.day.bin'),'<f4')
            return pd.Series(v[1:],index=days[int(v[0]):int(v[0])+len(v)-1]).reindex(common)
        cp=local('close');opening=local('open')
        matched=(cp>0) & closes.loc[common,sym].gt(0)
        if not matched.any():continue
        anchor=matched[matched].index[-1]
        scale=cp[anchor]/closes.at[anchor,sym]
        tail=calendar[calendar>common[-1]]
        closes.loc[tail,sym]*=scale
        op.loc[tail,sym]*=scale
        closes.loc[common,sym]=cp.to_numpy();op.loc[common,sym]=opening.to_numpy()
    ff=closes.ffill(); rows=[]
    for event in x.to_dict('records'):
        t=event['at']; s=event['sym']
        i=(calendar+pd.Timedelta(hours=9,minutes=30)).searchsorted(t,side='right')
        if i>=len(calendar):rows.append(dict(**event,status='未到开盘'));continue
        day=calendar[i]; event['entry']=day
        if s not in op or pd.isna(op.loc[day,s]):rows.append(dict(**event,status='停牌或无开盘'));continue
        if locked.loc[day,s]:rows.append(dict(**event,status='一字涨停'));continue
        event['status']='可买'
        peers=industries.eq(industries[s])
        can=op.loc[day].notna() & ~locked.loc[day].eq(True)
        industry=peers & can; hot=industry & prior.loc[day]
        event.update(industry=industries[s],industry_n=int(industry.sum()),hot_n=int(hot.sum()),fallback=not hot.any())
        for h in (1,3,5):
            # Next-day close is the first legal exit after buying at the open.
            j=i+(1 if h==1 else h-1)
            if j>=len(calendar):continue
            ret=ff.iloc[j].div(op.iloc[i])*.998-1
            event['exit'+str(h)]=calendar[j]
            event['r'+str(h)]=ret[s]
            for key,mask in [('全体',can),('行业',industry),('涨停同行',hot if hot.any() else industry)]:
                bench=ret[mask].mean()
                event[key+str(h)]=bench
                event['ex'+key+str(h)]=ret[s]-bench
        rows.append(event)
    detail=pd.DataFrame(rows); detail['month']=detail.speech_day.dt.strftime('%Y-%m')
    detail.drop(columns='quote').to_csv(OUT/'发言明细.csv',index=False,encoding='utf-8-sig',float_format='%.8g')
    def stat(g,col):
        valid=g.dropna(subset=[col]);v=valid[col].sort_values()
        by=valid.groupby('speech_day')[col].mean()
        t=by.mean()/(by.std(ddof=1)/np.sqrt(len(by))) if len(by)>1 and by.std(ddof=1)>0 else np.nan
        keep=max(1,int(np.floor(.95*len(v))))
        return [len(v),v.mean(),v.median(),(v>0).mean() if len(v) else np.nan,t,v.iloc[:keep].mean()]
    tables=[];conclusions=[]; lines=[]
    def val(y,d=1):return f'{y:.{d}f}' if pd.notna(y) else '—'
    for who,g in detail.groupby('speaker',sort=False):
        total=stat(g,'ex涨停同行5');n,mean,_,_,t,_=total
        result='有优势' if n>=100 and mean>0 and t>2 else '看不出优势'
        conclusions.append(f'{who} {result}（五日有效 {n} 条，平均超额 {mean:+.2%}，t={val(t,2)}）')
        for month,k in [('合计',g),*g.groupby('month')]:
            cells=[who+' '+month,f"{len(k)} / {(k.status=='可买').mean():.1%}"]
            for h in (1,3,5):
                for cmp in ('全体','行业','涨停同行'):
                    metrics=stat(k,'ex'+cmp+str(h));n,m,md,w,t,trim=metrics
                    tables.append(dict(人=who,月份=month,期限=h,基准=cmp,总条数=len(k),可买=(k.status=='可买').sum(),有效=n,平均超额=m,中位超额=md,胜率=w,t=t,去最好百分之五=trim))
                    if cmp=='涨停同行':cells.append(f'{n} / '+ ' / '.join([val(100*m),val(100*md),val(100*w),val(t,2),val(100*trim)]))
            lines.append('| '+' | '.join(cells)+' |')
    tab=pd.DataFrame(tables);tab.to_csv(OUT/'分月成绩.csv',index=False,encoding='utf-8-sig',float_format='%.8g')
    other=[]
    for (who,cmp),g in tab[(tab.月份=='合计')&(tab.基准!='涨停同行')].groupby(['人','基准']):
        other.append(who+' 对'+cmp+' '+ ' / '.join(f'{z*100:+.2f}%' for z in g.平均超额))
    st=detail.status.value_counts()
    text='；'.join(conclusions)+'。把握低。\n\n'
    text+='表内基准为开盘前五个交易日曾收涨停的同行，空组退回同行业。每格依次为有效条数 / 平均超额% / 中位超额% / 胜率% / 按发言日聚合的 t / 去掉最好 5% 后的均值%。\n\n|讲者与发言月|条数 / 可买率|次日收盘|第 3 日收盘|第 5 日收盘|\n|---|---|---|---|---|\n'+'\n'.join(lines)+'\n\n'
    text+='另外两个对照的次日 / 3 日 / 5 日平均超额为'+'；'.join(other)+'。三种对照的全部指标见《分月成绩.csv》。\n\n'
    text+=f"""我选了同一讲者、发言日、股票只计最早一条，因为跨群转述或当天重复提及会放大同一决定。仅收原话点名且方向可辨的看涨判断、买入计划或当日买入自述；条件未成就、复盘转述和事后解谜排除。发言后第一个市场开盘买，次日指买入后下一交易日，3、5 日含买入日。个股和基准都按复权开盘到复权收盘扣 0.2%。同业采用 7 月 27 日已知的证监会行业。Qlib 日线至 11 月 4 日，此后按两源最后共同收盘价衔接 Tushare 复权行情；涨停采用交易所当日涨停价。

局限：① J 使用现有逐日标签与已审台账，yang 使用本人微信原话台账（9 月 17 日起）；语音、未解暗示、直播及聊天缺档限制覆盖。② {st.get('一字涨停',0)} 条一字涨停、{st.get('停牌或无开盘',0)} 条无开盘；行情截至 11 月 13 日，未到退出日的持有期留空。③ 样本集中在 2026 年数月；同日发言聚合后，相邻日的持有期仍可重叠。
"""
    (OUT/'结果.md').write_text(text,encoding='utf8');print(text.splitlines()[0])
if __name__=='__main__':run()

