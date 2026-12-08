"""B19 finite Midea propagation from retained B05/B12 files; no network/model IO."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xuntian.company import run_company_case
from xuntian.experience import build_research_packet
from xuntian.propagation import build_propagation


WORKSPACE=Path(__file__).resolve().parents[2]
DEFAULT_INPUT=WORKSPACE/'private/research/blueprint-20261105'
PERIOD={'year':2026,'kind':'H1','start':'2026-01-01','end':'2026-06-30'}
NORMALIZED='B19:midea:2026H1:normalized-inputs:v1'
COMPANY='B19:midea:2026H1:company-consumer:v1'


def now():return datetime.now(timezone.utc).isoformat()


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def scope(metric,basis='consolidated_operating',unit='CNY_thousand',**changes):
    value=dict(object='SZ000333',period=deepcopy(PERIOD),currency='CNY',basis=basis,unit=unit,metric=metric)
    value.update(changes)
    return value


def source(identity,text,locator,refs,acquired_at,generated_at,facts):
    return dict(id=identity,kind='derived_financial_facts',source_uri='local-derived://'+identity,
                locator=locator,author_id='B19-financial-technician',author_name='金融技术员B19提取/计算',
                event_at=None,published_at=None,acquired_at=acquired_at,generated_at=generated_at,
                source_refs=refs,text=text,coverage={'scope':'2026H1 retained Midea source slice; no pre-event forecast'},facts=facts)


def node(identity,metric,*,field=None,ref=NORMALIZED,basis='consolidated_operating',kind='fact',**changes):
    value=dict(id=identity,label=identity,kind=kind,scope=scope(metric,basis))
    if field is not None:value['selector']={'source_ref':ref,'field':field}
    value.update(changes)
    return value


def link(parent,child,direction='positive',claim='arithmetic',unit='CNY_thousand'):
    return dict(id=parent+'->'+child,**{'from':parent,'to':child},direction=direction,claim_type=claim,
                unit=unit,conditions=[],falsifiers=[],source_refs=[],
                lag={'seconds':0,'basis':'same-period accounting identity'} if claim=='arithmetic'
                    else {'seconds':None,'basis':'economic mechanism lag not established'})


def make_specification(generated_at):
    aftertax='parent_after_tax'
    nodes=[
        node('revenue','operating_revenue',field='operating_revenue'),
        node('cost','operating_cost',field='operating_cost'),
        node('gross_profit','gross_profit',kind='calculation',operation='sum'),
        node('company_gross_profit','gross_profit',field='gross_profit',ref=COMPANY),
        node('gross_company_check','gross_profit_company_check',kind='calculation',operation='equal',
             scope=scope('gross_profit_company_check',unit='boolean',currency=None)),
        node('recurring_parent','recurring_parent_net_profit',field='recurring_parent_net_profit',basis=aftertax),
        node('nonrecurring_parent','nonrecurring_parent_net_profit',field='nonrecurring_parent_net_profit',basis=aftertax),
        node('parent_profit_bridge','parent_net_profit',kind='calculation',operation='sum',basis=aftertax),
        node('reported_parent','parent_net_profit',field='reported_parent_net_profit',basis=aftertax),
        node('parent_report_check','parent_profit_report_check',kind='calculation',operation='equal',basis=aftertax,
             scope=scope('parent_profit_report_check',basis=aftertax,unit='boolean',currency=None)),
        node('reported_fx_pnl','reported_exchange_gain_loss',field='reported_exchange_gain_loss',basis='consolidated_pretax_pnl'),
        node('fx_only_derivative','fx_only_derivative_gain_loss',field='fx_only_derivative_gain_loss',basis='consolidated_pretax_pnl'),
        node('operating_channel','operating_volume_price_mix_contribution',kind='unquantified',
             unknown_reason='No same-basis sales-volume/price/product-mix and cost attribution bridge; gross profit is not this mechanism estimate.'),
        node('pure_fx_channel','parent_aftertax_pure_fx_contribution',kind='unquantified',basis=aftertax,
             unknown_reason='Reported exchange P&L is not pure net FX: derivative purpose, net exposure, classification, tax and minority mapping remain unestablished.'),
        node('prior_expectation','expected_parent_net_profit',field='contemporaneous_market_expectation',basis=aftertax,
             required_role='prior_expectation'),
        node('earnings_expectation_gap','parent_earnings_expectation_gap',kind='calculation',operation='sum',basis=aftertax),
        node('market_feedback','event_window_price_feedback',field='qualified_market_feedback',
             scope=scope('event_window_price_feedback',basis='unestablished_event_window',unit='ratio',currency=None,period=None)),
        node('priced_in_fraction','priced_in_fraction',kind='unquantified',
             scope=scope('priced_in_fraction',basis='unestablished_valuation_bridge',unit='ratio',currency=None,period=None),
             unknown_reason='No contemporaneous expectation, exact disclosure/event window, qualified price feedback or valuation bridge; no priced-in percentage is estimated.',
             next_observations=[{'question':'先取得原披露精确时钟、同时点可用预期记录及匹配事件窗价格反馈，再评是否能识别价格已反映部分。'}]),
    ]
    edges=[link('revenue','gross_profit'),link('cost','gross_profit','negative'),
           link('gross_profit','gross_company_check','unknown'),link('company_gross_profit','gross_company_check','unknown'),
           link('recurring_parent','parent_profit_bridge'),link('nonrecurring_parent','parent_profit_bridge'),
           link('parent_profit_bridge','parent_report_check','unknown'),link('reported_parent','parent_report_check','unknown'),
           link('gross_profit','operating_channel','unknown','hypothesis'),
           link('reported_fx_pnl','pure_fx_channel','unknown','hypothesis'),
           link('fx_only_derivative','pure_fx_channel','unknown','hypothesis'),
           link('reported_parent','earnings_expectation_gap'),link('prior_expectation','earnings_expectation_gap','negative'),
           link('earnings_expectation_gap','priced_in_fraction','unknown','hypothesis'),
           link('market_feedback','priced_in_fraction','unknown','hypothesis',unit='ratio')]
    branches=[dict(id='operating',claim_type='hypothesis',outputs=['gross_profit','operating_channel'],
        label='销量、价格、结构与成本的经营机制',conditions=[],falsifiers=[],source_refs=[],
        next_observations=[{'id':'volume-price-mix','operation':'verify','distinguishes':['operating','financial'],
            'question':'取得同口径销量、均价、产品结构和成本桥，核实经营贡献，而不是把毛利额增长直接归因于经营改善。'}]),
        dict(id='financial',claim_type='hypothesis',outputs=['gross_profit','reported_fx_pnl','pure_fx_channel'],
        label='金融损益、套保及分类的机制',conditions=[],falsifiers=[],source_refs=[],
        next_observations=[{'id':'net-fx-and-classification','operation':'verify','distinguishes':['operating','financial'],
            'question':'取得纯FX/非FX衍生用途、净敞口、非经常桶跨期分类及税/少数股东桥，区分金融拖累、套保补偿和经营机制。'}])]
    return dict(id='B19-midea-report-propagation',version='v1',generated_at=generated_at,
                nodes=nodes,edges=edges,branches=branches)


def build_demo(input_root,output):
    input_root,output=Path(input_root),Path(output)
    if output.exists():raise FileExistsError('NEW_PROPAGATION_OUTPUT_DIRECTORY_REQUIRED')
    output.mkdir(parents=True)
    paths={name:input_root/name for name in ('company-evidence/fields.json','company-evidence/sources.json','public-events/sources.json')}
    raw={name:path.read_bytes() for name,path in paths.items()}
    acquired=now()
    fields=json.loads(raw['company-evidence/fields.json'])
    b12=json.loads(raw['company-evidence/sources.json'])
    b05=json.loads(raw['public-events/sources.json'])
    originals={s['id']:s for s in [*b05,*b12]}
    selected_ids=['public:midea:2026H1:report','public:midea:2026H1:financials',
                  'public:midea:2026H1:b12:income-cost','public:midea:2026H1:b12:financial-pnl',
                  'public:midea:2026H1:b12:nonrecurring']
    sources=[deepcopy(originals[i]) for i in selected_ids]
    index=next(i for i,x in enumerate(fields['product_income_cost']) if x['id']=='consolidated')
    income=fields['product_income_cost'][index]['2026H1']
    old_fin=originals['public:midea:2026H1:financials']['facts']['parent_net_profit']
    facts={
        'operating_revenue':dict(value=income['revenue'],**scope('operating_revenue')),
        'operating_cost':dict(value=income['cost'],**scope('operating_cost')),
        'recurring_parent_net_profit':dict(value=fields['financial']['recurring_net_parent']['2026H1'],
            **scope('recurring_parent_net_profit','parent_after_tax')),
        'nonrecurring_parent_net_profit':dict(value=fields['financial']['nonrecurring_2026H1']['parent_aftertax_total'],
            **scope('nonrecurring_parent_net_profit','parent_after_tax')),
        'reported_parent_net_profit':dict(value=old_fin['value'],**scope('parent_net_profit','parent_after_tax')),
        'reported_exchange_gain_loss':dict(value=fields['financial']['finance_income_components']['exchange_gain_loss']['2026H1'],
            **scope('reported_exchange_gain_loss','consolidated_pretax_pnl')),
        'fx_only_derivative_gain_loss':dict(value=fields['financial']['unavailable']['fx_only_derivative_gain_loss'],
            **scope('fx_only_derivative_gain_loss','consolidated_pretax_pnl')),
    }
    for fact in facts.values():
        fact['symbol']=fact['object']  # Existing company consumer uses this field.
    assert old_fin['symbol']=='SZ000333' and old_fin['period']==PERIOD and old_fin['unit']==fields['unit']=='CNY_thousand'
    locator={'inputs':[{'path':str(p.resolve()),'sha256':hashlib.sha256(raw[n]).hexdigest()} for n,p in paths.items()],
             'original_pdf_sha256':originals['public:midea:2026H1:b12:income-cost']['locator']['pdf_sha256'],
             'fact_pointers':{
                 'operating_revenue':f'fields.json#/product_income_cost/{index}/2026H1/revenue',
                 'operating_cost':f'fields.json#/product_income_cost/{index}/2026H1/cost',
                 'recurring_parent_net_profit':'fields.json#/financial/recurring_net_parent/2026H1',
                 'nonrecurring_parent_net_profit':'fields.json#/financial/nonrecurring_2026H1/parent_aftertax_total',
                 'reported_parent_net_profit':'public-events/sources.json#public:midea:2026H1:financials/facts/parent_net_profit',
                 'reported_exchange_gain_loss':'fields.json#/financial/finance_income_components/exchange_gain_loss/2026H1',
                 'fx_only_derivative_gain_loss':'fields.json#/financial/unavailable/fx_only_derivative_gain_loss'},
             'normalization':'New object/currency/basis/metric labels document retained consolidated or parent-aftertax line meaning; amounts are copied, not inferred.'}
    normalized_at=now()
    sources.append(source(NORMALIZED,'B19 normalization of retained B12 fields and B05 reported parent profit.',locator,
                          selected_ids[1:],acquired,normalized_at,facts))
    case={'id':'B19-exact-reported-consolidated-base','symbol':'SZ000333','base_period':PERIOD,'output_unit':'CNY_thousand',
          'segments':[{'id':'consolidated','revenue':{'source_ref':NORMALIZED,'field':'operating_revenue'},
                                       'cost':{'source_ref':NORMALIZED,'field':'operating_cost'}}],
          'assumptions':{'generated_at':now(),'years_ahead':1,'segments':{'consolidated':{
              'annual_revenue_growth':0,'annual_gross_margin_change_pp':0}},
              'basis':'Only base.actual is consumed by B19; zero-growth future scenario is not a forecast or judgment.'}}
    case_cutoff=now()
    company=run_company_case(case,sources,cutoff=case_cutoff,generated_at=now())
    if company['base']['status']!='computed':raise RuntimeError(company['base']['reasons'])
    save(output/'company_case.json',case);save(output/'company_result.json',company)
    company_read=now()
    gp=company['base']['actual']['total']['gross_profit']
    consumer_file=WORKSPACE/'blueprint/xuntian/company.py'
    company_source=source(COMPANY,'Actual run_company_case base.actual.total result; future scenarios are not used.',
        {'consumer_path':str(consumer_file),'consumer_sha256':sha(consumer_file),
         'case_path':str((output/'company_case.json').resolve()),'case_sha256':sha(output/'company_case.json'),
         'result_path':str((output/'company_result.json').resolve()),'result_sha256':sha(output/'company_result.json'),
         'result_pointer':'/base/actual/total/gross_profit'},[NORMALIZED],company_read,now(),
        {'gross_profit':dict(value=gp,**scope('gross_profit'))})
    sources.append(company_source)
    packet=build_research_packet(now(),sources)
    spec=make_specification(now())
    result=build_propagation(packet,spec,generated_at=now())
    for name,value in [('sources.json',sources),('packet.json',packet),('specification.json',spec),('result.json',result)]:save(output/name,value)
    indexed={n['id']:n for n in result['nodes']}
    assert indexed['gross_company_check']['value'] is True and indexed['parent_report_check']['value'] is True
    assert indexed['gross_profit']['value']==65675719 and indexed['parent_profit_bridge']['value']==26446037
    assert all(indexed[k]['value'] is None for k in ('operating_channel','pure_fx_channel','prior_expectation','priced_in_fraction'))
    # New fact extraction cannot be seen at the original B12 boundary.
    old_packet=build_research_packet('2026-11-05T00:44:15.257200+00:00',sources)
    old_result=build_propagation(old_packet,spec,generated_at=now())
    save(output/'old_cutoff_result.json',old_result)
    assert NORMALIZED not in {s['id'] for s in old_packet['sources']}
    assert {n['id']:n for n in old_result['nodes']}['gross_profit']['value'] is None
    assert all(path.read_bytes()==raw[name] for name,path in paths.items())
    summary={'generated_at':now(),'packet_id':packet['id'],'cutoff':packet['cutoff'],
        'new_sources':[NORMALIZED,COMPANY],'source_count':len(sources),
        'computed':{key:indexed[key]['value'] for key in ('gross_profit','gross_company_check','parent_profit_bridge','parent_report_check')},
        'unknown':{key:indexed[key]['reasons'] for key in ('operating_channel','pure_fx_channel','prior_expectation','earnings_expectation_gap','market_feedback','priced_in_fraction')},
        'branches':[{k:b[k] for k in ('id','status','aggregate_across_competing_branches','next_observations')} for b in result['branches']],
        'new_fact_acquired_at':acquired,'new_fact_generated_at':normalized_at,
        'company_fact_acquired_at':company_read,'company_fact_generated_at':company_source['generated_at'],
        'old_cutoff_new_fact_visible':False,'original_input_bytes_unchanged':True,
        'input_provenance':locator,'market_requests':0,'model_requests':0,'account_actions':0,'pdf_downloads':0}
    save(output/'summary.json',summary)
    print(json.dumps({k:summary[k] for k in ('source_count','computed','new_fact_acquired_at','new_fact_generated_at','old_cutoff_new_fact_visible')},ensure_ascii=False))
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-root',type=Path,default=DEFAULT_INPUT)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();build_demo(args.input_root,args.output)


if __name__=='__main__':main()
