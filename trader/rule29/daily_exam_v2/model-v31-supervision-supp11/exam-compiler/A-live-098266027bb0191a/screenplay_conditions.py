"""Causal single-symbol and at-least-N screenplay recognition clauses."""
from datetime import datetime,time
import re
from . import conditions
from .recognition import match_member

INDICES={'SH000300','SZ399006'}
MARKET='$market'
COUNT_FIELDS={'limit_up_count','limit_down_count'}

def leaf_clauses(rows):
    for row in rows:
        if isinstance(row,dict) and 'any_of' in row:yield from leaf_clauses(row['any_of'])
        else:yield row

def clause_members(rows):
    return [member for row in leaf_clauses(rows) if not row.get('clock_only') for member in row.get('members',[row])]


def validate(rows,allowed,fields,required=False):
    if not isinstance(rows,list) or required and not rows:raise ValueError('认法须为带时刻的可观测条件')
    allowed=set(allowed)|INDICES|{MARKET}|{m['symbol'] for m in clause_members(rows) if isinstance(m.get('symbol'),str) and m['symbol'].startswith('$theme:')}
    for clause in rows:
        if 'any_of' in clause:
            if set(clause)!={'any_of'} or not isinstance(clause['any_of'],list) or not clause['any_of']:raise ValueError('any_of须为非空完整认法列表')
            validate(clause['any_of'],allowed,fields,required=True);continue
        if not all(re.fullmatch(r'\d{2}:\d{2}',clause.get(k,'')) for k in ('at','until')):raise ValueError('认法时刻用HH:MM')
        start,end=conditions.clock(clause['at']),conditions.clock(clause['until'])
        if not time(9,15)<=start<=end<=time(15):raise ValueError('认法时段错误')
        if clause.get('clock_only') is True:
            if set(clause)-{'at','until','clock_only'}:raise ValueError('默认时段认法不得混入未实现条件')
            continue
        if clause.get('mode','current') not in ('current','ever'):raise ValueError('时间窗口模式须为current/ever')
        if clause.get('duration_minutes') is not None and (type(clause['duration_minutes']) is not int or not 1<=clause['duration_minutes']<=240):raise ValueError('持续分钟须为1—240整数')
        members=clause.get('members')
        if members is not None:
            if not isinstance(members,list) or not members or type(clause.get('count_at_least')) is not int or not 1<=clause['count_at_least']<=len(members):raise ValueError('至少N只认法须提供有效成员与整数门槛')
            symbols=[m.get('symbol') for m in members]
            if len(set(symbols))!=len(symbols):raise ValueError('同一证券不能重复计数')
        else:members=[clause]
        for member in members:
            symbol=member.get('symbol')
            if symbol not in allowed:raise ValueError('认法标的不在本次输入')
            if not member.get('conditions'):raise ValueError('认法缺可观测条件')
            for predicate in member['conditions']:
                conditions.predicate(predicate)
                if predicate['field'] not in fields:raise ValueError('不可观测认法字段')
                if symbol==MARKET and predicate['field'] not in COUNT_FIELDS:raise ValueError('市场计数只支持已发生涨跌停数')
                if symbol!=MARKET and predicate['field'] in COUNT_FIELDS:raise ValueError('全市场计数须明确使用$market')


def match(rows,observations,day,visible,any_clause=False):
    result=[]
    for clause in rows:
        if 'any_of' in clause:
            values=[match([child],observations,day,visible,any_clause=any_clause) for child in clause['any_of']]
            result.append(True if True in values else None if None in values else False);continue
        start=datetime.fromisoformat(day+'T'+clause['at']+':00+08:00')
        stop=min(datetime.fromisoformat(day+'T'+clause['until']+':00+08:00'),visible)
        if clause.get('clock_only') is True:
            finish=datetime.fromisoformat(day+'T'+clause['until']+':00+08:00')
            result.append(start<=visible<=finish);continue
        if visible<start:
            result.append(False if any_clause else None);continue
        values=[]
        for member in clause.get('members',[clause]):
            observation=observations.get(member['symbol'])
            stamp=datetime.fromisoformat(observation['end_at']) if observation else None
            # Only completed bars known by this decision enter any count.
            values.append(None if visible<start else match_member(member,observation,start,stop,visible,clause))
        need=clause.get('count_at_least',len(values));yes=sum(v is True for v in values);unknown=sum(v is None for v in values)
        result.append(True if yes>=need else False if yes+unknown<need else None)
    if any_clause:return True if True in result else None if None in result else False
    return False if False in result else None if None in result else True
def require_rule_objects(rules,field='recognition'):
    """Shared A/B guard introduced by A's 11/9 revision repair."""
    if not isinstance(rules,list) or not all(isinstance(rule,dict) for rule in rules):
        raise ValueError(field+' 须为带 at、until、quote 的条件对象数组，请将原文转写成结构化条件')
    return rules

