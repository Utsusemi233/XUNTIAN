"""Three independent, fixed interpretations of public EasyK reviews. No fitted cutoffs.

Sources: https://easyk.work/articles/weekly-review-2026-11-01 (turnover/breadth);
https://easyk.work/articles/weekly-review-2026-10-18 (bank/growth rotation);
https://easyk.work/articles/weekly-review-2026-09-13 (Seres/auto transmission).
They are our A-share proxies; EasyK does not disclose its proprietary formulas.
"""
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
import json
import sqlite3
import sys

import numpy as np
import pandas as pd

from market import Market
from scoreboard import _metrics

ROOT = Path(__file__).resolve().parent
DB = ROOT / "tournament.sqlite"
TZ = timezone(timedelta(hours=8))
RULES = {
    "rule-lead-cooling": "科技成交占比与上涨家数占比双双低于前五日均值；看弱次日市场宽度、电子行业强势延续。",
    "rule-bank-growth": "银行强于沪深300而科创板股票弱于沪深300（五日）；看弱沪深300五日净收益。",
    "rule-seres-auto": "赛力斯五日弱于汽车行业其他公司，且汽车行业弱于全A；看弱汽车次日行业题。",
}


class Signals:
    def __init__(self, market):
        self.m = market
        self.days = market.calendar
        self.snap = lru_cache(maxsize=12)(self._snapshot)

    def _snapshot(self, day):
        if not self.m.ready(day):
            return None
        f = self.m.frame(day)
        f = f.loc[(f.volume > 0) & (f.prev_close > 0) & (f.close > 0)]
        # Industry membership comes from the last dated snapshot visible on this day.
        sec = f.industry.fillna('')
        tech, bank = sec.str.startswith('C39'), sec.str.startswith('J66')
        star, auto = f.index.str.startswith('SH688'), sec.str.startswith('C36')
        r = f.close / f.prev_close - 1.
        a = f.amount.where(f.amount > 0)
        idx = self.m.index_bar(day, 'SH000300') or {}
        return dict(share=a[tech].sum(min_count=1)/a.sum(min_count=1),
                    breadth=(r > 0).mean(), bank=r[bank].mean(), star=r[star].mean(),
                    auto=r[auto & (f.index != 'SH601127')].mean(), all_a=r.mean(),
                    leader=r.get('SH601127',np.nan), idx=idx.get('close',np.nan))

    def for_day(self, day):
        end = bisect_right(self.days, day)
        if end < 6 or self.days[end-1] != day:
            return set()
        snap = [self.snap(d) for d in self.days[end-6:end]]
        if any(x is None for x in snap):
            return set()
        s = pd.DataFrame(snap, dtype=float)
        ret = (1+s[['bank','star','auto','leader','all_a']].iloc[1:]).prod(min_count=5)-1
        hs = s.idx.iloc[-1]/s.idx.iloc[0]-1 if s.idx.iloc[0] > 0 else np.nan
        prior = s[['share','breadth']].iloc[:5]
        hits = set()
        if (prior.count()==5).all() and (s[['share','breadth']].iloc[-1] < prior.mean()).all():
            hits.add('rule-lead-cooling')
        if ret.bank > hs > ret.star:
            hits.add('rule-bank-growth')
        if ret.leader < ret.auto < ret.all_a:
            hits.add('rule-seres-auto')
        return hits


def eligible(family, template, subject, hits):
    if 'rule-lead-cooling' in hits and (template=='breadth_over_half' or
            (family=='sector' and subject.startswith('C39'))):
        yield 'rule-lead-cooling'
    if 'rule-bank-growth' in hits and template=='hs300_positive_5d':
        yield 'rule-bank-growth'
    if 'rule-seres-auto' in hits and family=='sector' and subject.startswith('C36'):
        yield 'rule-seres-auto'


def record(db, mode, day, signals, now=None):
    hits=signals.for_day(day)
    at = (now or datetime.now(TZ)).isoformat(timespec='microseconds')
    predictions=[]
    for qid,f,t,sub,created,base in db.execute("""SELECT qid,family,template,subject,created_at,base_rate
            FROM questions WHERE mode=? AND day=? AND family IN ('state','sector')
            AND base_rate IS NOT NULL""",(mode,day)):
        for name in eligible(f,t,sub,hits):
            # The trigger is bearish. A fixed ten-point discount to the same-question prior.
            predictions.append((mode,qid,name,max(.01,float(base)-.10) if base>=.01 else float(base),
                                created if mode=='replay' else at,
                                '本地代理触发；同题已知基准减10个百分点，未触发不答。',0))
    with db:
        db.executemany('INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?,?)',predictions)
    return len(predictions)


def skill_table(db):
    out=['# EasyK 公开思路的三条本地程序规则：历史回放','',
         '只在事先定义的看弱条件触发时答题；在同题基准概率上减 0.10。与同日已记录的 baseline 配对；以结算日整组重抽给出 95% 区间。无参数搜索。这不是 EasyK 外部预测者的成绩。','',
         '|本地规则|已结算配对数|结算日数|技能分|95% 区间|','|---|---:|---:|---:|---|']
    summary={}
    for name in RULES:
        pairs=[]
        for d,y,p,b in db.execute("""SELECT q.resolve_date,q.outcome,f.prob,b.prob FROM forecasts f
            JOIN questions q ON q.mode=f.mode AND q.qid=f.qid
            JOIN forecasts b ON b.mode=q.mode AND b.qid=q.qid AND b.forecaster_id='baseline'
            WHERE f.forecaster_id=? AND f.mode='replay' AND q.status='resolved'
              AND f.made_at<q.resolved_at AND b.made_at<q.resolved_at""",(name,)):
            pairs.append((d,(p-y)**2,(b-y)**2,p,y))
        m=_metrics(pairs)
        ci=m['skill_ci95']
        fmt=lambda x:'—' if x is None else f'{x:.4f}'
        out.append(f"|{name}|{m['n']}|{m['n_settlement_days']}|{fmt(m['skill'])}|{', '.join(map(fmt,ci)) if ci else '—'}|")
        summary[name]={k:m[k] for k in ('n','skill','skill_ci95')}
    out+=['','口径：C39 电子行业成交额占当日有效全 A 成交额衡量科技主线温度，J66 / 科创板使用当日等权组合，汽车行业 C36 计算时剔除赛力斯。用 5 个连续交易日、日复利计算传导；篇中未披露窗口和概率幅度，两项为自定近似。','',
          *[f'- {k}：{v}' for k,v in RULES.items()],'',
          '来源：[主线成交温度](https://easyk.work/articles/weekly-review-2026-11-01)；[银行与成长](https://easyk.work/articles/weekly-review-2026-10-18)；[赛力斯与汽车](https://easyk.work/articles/weekly-review-2026-09-13)。']
    (ROOT/'replay-easyk-rules.md').write_text('\n'.join(out)+'\n','utf8')
    return summary


def main(mode):
    if mode not in ('replay','forward'): raise ValueError(mode)
    with sqlite3.connect(DB,timeout=60) as db:
        with db:
            db.executemany('INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)',
                           [(k,'rule','1',v) for k,v in RULES.items()])
        if mode=='forward':
            now=datetime.now(TZ)
            day=now.date().isoformat()
            published=db.execute("SELECT published_at FROM daily_runs WHERE mode='forward' AND day=?",(day,)).fetchone()
            if not published or not (datetime.fromisoformat(published[0])<=now and now.hour>=15):
                return {'status':'no live issue today'}
            return {'matched':record(db,mode,day,Signals(Market(mode)))}
        # Only the three new predictors visit existing questions. Existing forecasts never change.
        days=[r[0] for r in db.execute("SELECT day FROM daily_runs WHERE mode='replay' ORDER BY day")]
        s=Signals(Market(mode))
        for day in days:
            record(db,mode,day,s)
        return skill_table(db)


if __name__=='__main__':
    print(json.dumps(main(sys.argv[1]),ensure_ascii=False))
