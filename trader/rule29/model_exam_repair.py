"""B-line 11/9 policy: trim optional inputs and count prose warnings."""
from copy import deepcopy
from model_exam_support import compact


class JSONConversionFailure(ValueError):
    """Two attempts failed to produce an executable JSON plan."""


class ComparisonStopped(RuntimeError):pass


def trim_optional(payload,system,budget=15000):
    p=deepcopy(payload);removed=list(p.get('输入裁剪',[]))
    def size():return len((system+compact(p)).encode('utf8'))
    # These are the Owner's priority order, before reducing any candidates.
    for name in ('历史对标','做T可卖旧仓','龙虎榜'):
        if size()<=budget:break
        if name in p:
            value=p.pop(name)
            if name=='龙虎榜' and isinstance(value,dict) and isinstance(value.get('行'),list):
                p[name]=dict(列=['代码','前日记录','前五日覆盖完整'],行=[r[:3] for r in value['行']],口径='席位明细因预算裁剪；保留记录及覆盖标记')
            removed.append('龙虎榜明细' if name=='龙虎榜' else name)
    if removed:p['输入裁剪']=list(dict.fromkeys(removed))
    return p


def fit_input(payload,key,state,system,budget=15000):
    """Retain owned inventory; trim optional fields, then the candidate tail."""
    p=trim_optional(payload,system,budget);k=deepcopy(key)
    held={l['symbol'] for l in state.get('lots',[])}
    original=list(k.get('candidate_symbols',[]))
    def size():return len((system+compact(p)).encode('utf8'))
    selected=set(k.get('assets',{}))
    for symbol in reversed(original):
        if size()<=budget:break
        if symbol in held or len(selected-held)<=2:continue
        selected.discard(symbol)
        p.setdefault('输入裁剪',[]).append('候选:'+symbol)
        for field in ('个股事实','个股属性','龙虎榜','竞价参考','压力支撑'):
            table=p.get(field,{})
            if isinstance(table,dict):
                if isinstance(table.get('行'),list):table['行']=[r for r in table['行'] if r[0] in selected]
                elif isinstance(table.get('行'),dict):table['行']={a:r for a,r in table['行'].items() if a in selected or a in ('SH000300','SZ399006')}
        p['KPL涨停原因']=[r for r in p.get('KPL涨停原因',[]) if r[0] in selected]
        for group in p.get('题材',[]):
            group['front']=[a for a in group.get('front',[]) if a in selected]
            if group.get('core') not in selected:group['core']=None
    k['assets']={a:v for a,v in k.get('assets',{}).items() if a in selected}
    k['scales']={a:v for a,v in k.get('scales',{}).items() if a in selected}
    k['candidate_symbols']=[a for a in original if a in selected]
    # Large reconciliation detail is optional; actual positions remain intact.
    for name in ('昨日对账','候选模板','压力支撑','个股属性','其他资金','竞价参考','新闻标题','认法词典','形成法一页版'):
        if size()<=budget:break
        if name in p:p.pop(name);p.setdefault('输入裁剪',[]).append(name)
    return p,k
