"""Reuse downloaded public-data shards, with the authorised channel for gaps."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import io,json,tarfile
import pandas as pd
from .tushare_channel.packages import ROOT as ARCHIVE,OUT as PACKAGES
from .tushare_channel.adapter import Channel,dump

OUT=Path(__file__).resolve().parent/'research_context'

class ResearchSources:
    def __init__(self):self.archives={};self.channel=None
    def close(self):
        for value in self.archives.values():value.close()
    def archive(self,api):
        if api in self.archives:return self.archives[api]
        path=ARCHIVE/api/(api+'.tar.gz')
        if not path.exists():return None
        expected=Path(str(path)+'.sha256').read_text('utf8').split()[0]
        identity=dict(path=str(path),bytes=path.stat().st_size,mtime_ns=path.stat().st_mtime_ns,expected_sha256=expected)
        cache=OUT/(api+'-archive.json');prior=json.loads(cache.read_text('utf8')) if cache.exists() else {}
        if prior.get('source')!=identity:
            digest=sha256()
            with path.open('rb') as stream:
                for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
            if digest.hexdigest()!=expected:raise ValueError('Archive source integrity failed: '+api)
            dump(cache,dict(source=identity,sha256_verified=True))
        self.archives[api]=tarfile.open(path,'r:gz');return self.archives[api]
    def table(self,api,*,day=None,code=None):
        label='trade_date='+day.replace('-','') if day else 'ts_code='+code
        cache=OUT/api/(label+'.parquet')
        if cache.exists():return pd.read_parquet(cache)
        if api in ('top_list','top_inst') and day:
            meta=PACKAGES/api/'source.json'
            if meta.exists() and json.loads(meta.read_text('utf8'))['last_day']>=day.replace('-',''):
                return pd.read_parquet(PACKAGES/api/'data.parquet',filters=[('trade_date','==',day.replace('-',''))])
        archive=self.archive(api);member=None
        if archive:
            try:member=archive.getmember(api+'/data/'+api+'__'+label+'.parquet')
            except KeyError:pass
        if member:
            frame=pd.read_parquet(io.BytesIO(archive.extractfile(member).read()))
            cache.parent.mkdir(parents=True,exist_ok=True);frame.to_parquet(cache,index=False)
            dump(cache.with_suffix('.source.json'),dict(api=api,archive=str(ARCHIVE/api/(api+'.tar.gz')),member=member.name))
            return frame
        if self.channel is None:self.channel=Channel()
        fields={'daily_basic':'ts_code,trade_date,circ_mv,pe_ttm','fina_indicator':'ts_code,ann_date,end_date,netprofit_yoy,tr_yoy','fut_daily':'ts_code,trade_date,close,settle,vol,oi'}.get(api,'')
        params=dict(trade_date=day.replace('-','')) if day else dict(ts_code=code)
        frame,meta=self.channel.fetch(api,label,folder=OUT/api,fields=fields,**params)
        return frame
    def financial(self,code,decision_at):
        frame=self.table('fina_indicator',code=code)
        clocks=frame.get('_downloaded_at',pd.Series(dtype=str)).dropna().astype(str) if frame is not None else pd.Series(dtype=str)
        if len(clocks) and clocks.min()[:10]>=decision_at[:10]:return frame
        # June's archive cannot establish the latest disclosed quarter in Q4.
        # Refresh the symbol snapshot, then let the disclosure clock filter it.
        if self.channel is None:self.channel=Channel()
        fresh,meta=self.channel.fetch('fina_indicator',code+'-through-'+decision_at[:10],folder=OUT/'fina_indicator/current',
            fields='ts_code,ann_date,end_date,netprofit_yoy,tr_yoy',ts_code=code)
        if fresh is None:
            return pd.DataFrame()  # Do not label a stale archived quarter "latest".
        return fresh
    def contracts(self,day=None,required_codes=()):
        archive=self.archive('fut_basic')
        combined=None
        if archive:
            parts=[pd.read_parquet(io.BytesIO(archive.extractfile(m).read())) for m in archive.getmembers() if m.isfile() and m.name.endswith('.parquet')]
            if parts:combined=pd.concat(parts,ignore_index=True).drop_duplicates()
        if combined is not None:
            if not day:return combined
            d=day.replace('-','');active=combined[combined.ts_code.str.match(r'IF\d{4}\.CFX')&combined.list_date.astype(str).le(d)&combined.delist_date.astype(str).ge(d)]
            if not active.empty and set(required_codes)<=set(combined.ts_code):return combined
        if self.channel is None:self.channel=Channel()
        frame,_=self.channel.fetch('fut_basic','CFFEX-through-'+str(day),folder=OUT/'fut_basic',exchange='CFFEX')
        return frame
    def northbound(self,day):
        archive=self.archive('moneyflow_hsgt')
        if archive is None:return dict(status='缺北向日资金源',value=None)
        parts=[pd.read_parquet(io.BytesIO(archive.extractfile(m).read())) for m in archive.getmembers() if m.isfile() and m.name.endswith('.parquet')]
        frame=pd.concat(parts,ignore_index=True);g=frame[frame.trade_date.astype(str).eq(day.replace('-',''))]
        if g.empty:return dict(status='缺同日北向资金原记录',value=None)
        values=pd.to_numeric(g.north_money,errors='coerce').dropna().unique()
        if len(values)!=1:return dict(status='缺唯一有效同日北向值',value=None)
        return dict(status='缺已核北向净流入口径，north_money仅留原记录',value=None,raw_reported_value=float(values[0]),
            scope='该字段不足以证明净买入/净流入或资金身份；不作为可用方向性资金特征')
