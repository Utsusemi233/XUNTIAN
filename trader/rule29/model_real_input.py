"""Semantic, named inputs for the five-session appendix-four review."""
from datetime import datetime,timedelta
from pathlib import Path
import io,json,tarfile,hashlib,re
import numpy as np
import pandas as pd
from model_exam_input import HistoricalInput,scalar
from model_exam_support import compact
from training_account import EXCLUDED,TZ
from trader.data.sources.market_background.reader import read_history
from kpl_exam import PAIRS

HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
OUT=HERE/'daily_exam_v2/model-v31-real'
ARCH=Path('D:/ADownload/baidu/tushare_15000_history_by_api_packages_20260627')
BOARD='领头/表率：先表态且带动同线，不能只凭先涨。主升洗盘回封：已走出主升背景，开板交换后回封，承接不等于已知洗盘意图。补涨：与事前核心比身位和启动先后。跟风：依附核心而无带动。出货：已知拿货后借反弹退出、控异动/出监管兑现、席位崇拜等证据，一律不打。换手：看涨停价以下真实交换和同线响应，不唯换手率。一字：封死买不到，观察指引；开板另判。'


def verified_archive(kind):
    p=ARCH/kind/(kind+'.tar.gz');expected=Path(str(p)+'.sha256').read_text('utf8').split()[0]
    if hashlib.sha256(p.read_bytes()).hexdigest()!=expected:raise ValueError('Archive identity changed: '+kind)
    return tarfile.open(p,'r:gz')


class RealInput(HistoricalInput):
    def selected(self,day):
        # The old mechanical exam ended October30. Its Q4 winner was already
        # fitted using data through September30, so the same quarter's unseen
        # November tail uses that choice without another fit or selection.
        quarter=str(pd.Period(day,freq='Q'))
        match=next((f for f in self.fits if f['quarter']==quarter and f['train_end']<day and f['test_start']<=day),None)
        if match is None:raise ValueError('No prior-trained choice for named exam quarter: '+quarter)
        p=match['selected'];return PAIRS.index((p['startup_confirmation'],p['retreat_share_drop']))

    def __init__(self,b,cutoff,root=OUT):
        super().__init__(b,cutoff);self.root=Path(root)
        self.background=read_history(cutoff,'2025-11-01',b['days'][-1]);self.fact_registry={};self.evidence={}
        self.name_tar=verified_archive('namechange');self.name_members={m.name.split('ts_code=',1)[1][:9]:m for m in self.name_tar.getmembers() if m.isfile() and 'ts_code=' in m.name and m.name.endswith('.parquet')};self.name_cache={}
        body=(WORK/'trader/带教/剧本形成法.md').read_text('utf8')
        self.formation=body.split('## 一页版：',1)[1].split('---',1)[0].strip()
        self.templates=[]
        for line in body.splitlines():
            if re.match(r'\| \d+ \|',line):
                cells=[c.strip() for c in line.strip('|').split('|')]
                self.templates.append(dict(id=int(cells[0]),name=cells[1],premise=cells[2],path=cells[3],action=cells[4]))
        self.news=json.loads((self.root/'source-news/mx-headlines.json').read_text('utf8'))
        primary=self.root/'source-news/primary-headlines.json'
        if primary.exists():self.news+=json.loads(primary.read_text('utf8'))
        for path in (WORK/'trader/data/daily_snapshots/2026-11-08/kpl_features').glob('*/manifest.json'):
            manifest=json.loads(path.read_text('utf8'))
            for entry in manifest.get('entries',[]):
                if entry.get('kind')!='historical_live_stream' or entry.get('status')!='nonempty':continue
                day=entry['request_params'].get('Date');raw=path.parent/entry['response_file']
                if day not in ('2025-12-31','2026-01-05','2026-01-06','2026-01-07','2026-01-08'):continue
                for r in json.loads(raw.read_text('utf8')).get('List',[]):
                    published=datetime.fromtimestamp(int(r['Time']),TZ)
                    if published.date().isoformat()!=day:raise ValueError('Historical news date differs from its item clock')
                    title=re.split('[。；\n]',r['Comment'])[0]
                    self.news.append(dict(title=title,published_at=published.isoformat(),source='KPL盘面快讯',raw=str(raw)))

    def stock_name(self,symbol,day):
        code=symbol[2:]+'.'+symbol[:2]
        if code not in self.name_cache:
            m=self.name_members.get(code)
            self.name_cache[code]=pd.read_parquet(io.BytesIO(self.name_tar.extractfile(m).read())) if m else pd.DataFrame()
        f=self.name_cache[code];key=day.replace('-','')
        if len(f):
            f=f.loc[f.start_date.astype(str).le(key)&(f.end_date.isna()|f.end_date.astype(str).ge(key))]
            if len(f):return str(f.sort_values('start_date').iloc[-1]['name'])
        for d in sorted((d for d in self.packets if d<=day),reverse=True):
            row=self.packets[d]['rows'].get(symbol[2:])
            if row and row.get('name'):return row['name']
        return symbol

    def market_background(self,s,decision):
        h=self.background;day=self.b['days'][s];lag=self.b['days'][s-1];result={};sources={}
        for name,frame in h['overseas'].items():
            # A US date completes on the following Beijing morning; Korea is
            # complete by the same evening. Read dates, never future closes.
            ceiling=(decision.date()-timedelta(days=1)).isoformat() if name!='kospi' else decision.date().isoformat()
            f=frame.loc[frame.day.le(ceiling)].sort_values('day').tail(2)
            result[name]=dict(day=f.iloc[-1]['day'],close=round(float(f.iloc[-1]['close']),2),change_pct=round(float(f.iloc[-1]['close']/f.iloc[-2]['close']-1)*100,2)) if len(f)==2 else '缺'
        f=h['bank_tech'];result['银行科技']=[dict(day=r.day,index='银行' if r.symbol=='SZ399986' else '信息技术',close=round(float(r.close),2),change_pct=round(float(r.return_pct),2)) for r in f.loc[f.day.eq(day)].itertuples()]
        index=self.index.loc[self.index.index<=day].tail(5)
        result['沪深300近五收盘(点)']=[[str(d),round(float(r['close']),2)] for d,r in index.iterrows()]
        volume=h['stock_turnover'].loc[h['stock_turnover'].date.eq(day)]
        result['市场量能']=dict(day=day,turnover_万亿元=round(float(volume.iloc[-1]['turnover_yuan'])/1e12,3) if len(volume) else None,turnover_ratio60=scalar(self.b['volume_ratio'][s]))
        # Publication time is not established for these later-acquired series:
        # apply an extra complete domestic session of lag, and show the date.
        f=h['etf_flows'];dates=f.trade_date.astype(str);ceiling=lag.replace('-','');f=f.loc[dates.le(ceiling)]
        etfs=[]
        for code,g in f.groupby('ts_code'):
            r=g.sort_values('trade_date').iloc[-1]
            if r['status']=='available' and pd.notna(r['share_change_units']):etfs.append([code,str(r['trade_date']),round(float(r['share_change_units'])/1e8,4),round(float(r['estimated_net_subscriptions_cny'])/1e8,3)])
        result['ETF净申赎代理']={'列':['ETF','所属日','份额变化亿份','金额估算亿元'],'行':etfs,'含义':'份额代理，不识别国家队身份；至少滞后一完整交易日'}
        f=h['margin'];f=f.loc[f.trade_date.astype(str).le(ceiling)&f.exchange_id.isin(['SSE','SZSE'])]
        latest=max(f.trade_date.astype(str),default=None);f=f.loc[f.trade_date.astype(str).eq(latest)] if latest else f
        result['两融']=dict(day=latest,total_亿元=round(float(f.rzrqye.sum())/1e8,2),exchanges=sorted(set(f.exchange_id))) if len(set(f.exchange_id))==2 else '缺完整沪深同日余额'
        sources.update(manifest=h['manifest_path'],mode=h['mode'],publication='历史值事后取得；经济日期截断，ETF/两融额外滞后一交易日，非逐项历史首发快照')
        return result,sources

    def build(self,s,state,nextday,review=None):
        original,key=super().build(s,state,nextday,review)
        day=self.b['days'][s];decision=datetime.fromisoformat(nextday).replace(tzinfo=TZ)-timedelta(days=1)
        decision=decision.replace(hour=21,minute=5);D=self.b['data'];held={l['symbol'] for l in state['lots']}
        valid=[j for j,a in enumerate(self.b['symbols']) if a not in EXCLUDED and a.startswith(('SH','SZ','BJ')) and D['amount'][s,j]>0 and D['close'][s,j]>0]
        top=sorted(valid,key=lambda j:-float(D['amount'][s,j]))[:30];top_symbols=[self.b['symbols'][j] for j in top]
        assets=set(top_symbols)|set(key['candidate_symbols'])|held
        nav=state['cash']+sum(l['quantity']*state['marks'].get(l['symbol'],{}).get('price',0) for l in state['lots'])+sum(c['amount'] for c in state['claims'].values())
        key.update(assets={a:a for a in assets},scales={a:1. for a in assets},themes={t:t for t in self.topic_aliases},candidate_symbols=sorted(assets-held|set(key['candidate_symbols'])),source_mode='named_retrospective',decision_at=decision.isoformat())
        registry={};rows=[];packet=self.packets.get(day,{}).get('rows',{})
        for a in sorted(assets,key=lambda a:(a not in top_symbols,-float(D['amount'][s,self.names[a]]))):
            j=self.names[a];factor=float(D['factor'][s,j]);kpl=packet.get(a[2:],{})
            ma5=scalar(self.b['ma5'][s,j]/factor);ma10=scalar(self.b['ma10'][s,j]/factor)
            facts=dict(name=self.stock_name(a,day),close=round(float(D['close'][s,j]/factor),2),ma5=round(ma5,2) if ma5 is not None else None,ma10=round(ma10,2) if ma10 is not None else None,height=int(self.b['height'][s,j]),amount=round(float(D['amount'][s,j])/1e8,2))
            amounts=D['amount'][s-4:s+1,j];mean=float(np.mean(amounts)) if len(amounts)==5 and np.isfinite(amounts).all() and (amounts>0).all() else None
            facts.update(mean_amount5=round(mean/1e8,2) if mean is not None else None,capacity_weight=round(mean*.02/nav,5) if mean is not None else None)
            registry[a]=facts;rows.append([a,facts['name'],facts['close'],facts['ma5'],facts['ma10'],facts['height'],facts['amount'],facts['mean_amount5'],round(facts['capacity_weight']*100,2) if facts['capacity_weight'] is not None else None])
        background,source=self.market_background(s,decision)
        eligible=[r for r in self.news if datetime.fromisoformat(r['published_at']).replace(tzinfo=TZ)<=decision and datetime.fromisoformat(r['published_at']).date()>=(decision-timedelta(days=7)).date()]
        # Published agency headlines first; contemporary KPL tape fills the
        # remaining slots. Never take later search results as earlier news.
        agency=[r for r in eligible if r.get('source') in ('新华网','财联社','证券时报网')]
        tape=[r for r in eligible if r.get('source')=='KPL盘面快讯' and r['published_at'][:10]==day]
        news=sorted(agency,key=lambda r:r['published_at'],reverse=True)[:3]
        news+=sorted(tape,key=lambda r:r['published_at'],reverse=True)[:5-len(news)]
        chosen=[];templates={r['id']:r for r in self.templates}
        if original['前三题材']['groups']:chosen.append(dict(templates[18],已知='多个收盘题材候选，盘中加强先后尚待观察'))
        if any(r['height']>=1 for r in registry.values()):chosen.append(dict(templates[14],已知='有已收盘涨停强股，明日观察能否延续；追入者真实成本未知'))
        chosen.append(dict(templates[6],已知='提供银行与科技日收盘对照；盘中节点需再识别'))
        if held:chosen.append(dict(templates[20],已知='已有持仓，先手兑现须按该仓买型和卖法'))
        payload={'交易日':nextday,'决定时刻':decision.isoformat(),'事实截止收盘':day,
            '今日事实':original['今日事实'],'指数与外围、ETF、两融':background,'打法反馈':original['打法反馈'],
            '题材':original['前三题材']['groups'],
            '个股事实':dict(列=['代码','名称','收盘元','MA5元','MA10元','连续涨停高度','当日成交额亿元','前五日日均成交额亿元','2%容量占本账户权益百分数_100表示100%'],行=rows,成交额前30=top_symbols),
            'KPL涨停原因':[[a,packet[a[2:]].get('name'),packet[a[2:]].get('tags'),str(packet[a[2:]].get('supplier_reason_raw') or '')[:55]] for a in key['candidate_symbols'] if a[2:] in packet],
            '持仓成本':dict(original['持仓成本'],账户净资产元=round(nav,2),可用现金元=round(state['cash'],2)),'昨日对账':review or {},'新闻标题':[[r['published_at'],r['source'],r['title'][:75]] for r in news],
            '形成法一页版':self.formation,'候选模板':chosen[:5],'板的分类摘要':BOARD,
            '执行可观察范围':'原生股票已完成栏price/open/high/low/previous_close/gap_pct/amount_yuan/volume_shares及是否在涨跌停价；指数沪深300/创业板指price/gap_pct（源缺明确未知）；一组股票至少N只满足；已发生涨跌停数。每个剧本至少写1条可编译认法。其它条件逐条标仅人工参考，不作整支失效理由。新买股票最早下一交易日卖。',
            '资料范围':'实名历史回放；后取得历史值按经济时点截断；方法模板事后形成且只给一般条件，不含J当日/后来原话、个股实例或考试成绩。'}
        self.fact_registry=registry;self.evidence=dict(day=day,decision_at=decision.isoformat(),background=source,news=news,kpl_source=self.packets.get(day,{}).get('source'),names='按namechange起止日期取名，缺时仅查此前KPL名称',facts=registry)
        if len(BOARD.encode('utf8'))>1000:raise ValueError('Board summary exceeds1KB')
        return payload,key
