"""Archive selected KPL content endpoints using the authorized local session."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError

if __package__:
    from .login import authorized_post
else:
    from login import authorized_post

ROOT=Path(__file__).resolve().parent.parent/'daily_snapshots'
TZ=timezone(timedelta(hours=8))
BASE={'PhoneOSNew':'1','VerSion':'6.2.20.2','Red':'0','apiv':'w47'}
ARTICLE='https://apparticle.longhuvip.com/w1/api/index.php'
THEME='https://applhb.longhuvip.com/w1/api/index.php'
NOTICE='https://apphis.longhuvip.com/w1/api/index.php?apiv=w47&PhoneOSNew=1&VerSion=6.2.20.2'
HQ='https://apphwhq.longhuvip.com/w1/api/index.php'
SENSITIVE_KEYS={'token','userid','deviceid','cookie','authorization','password'}


def request_spec(kind, keyword='', theme_id='', stock_id='', notice_id='', plate_id='', focus_date='', article_id='', topic_id='', tag_id=''):
    hk_actions={'hk_company':'GetCompanyInfo','hk_business':'GetBusinessAnalysis','hk_indicators':'GetLatestCoreIndicators','hk_news':'getNewsList','hk_notices':'GetAnnouncementList'}
    if kind in hk_actions:
        if len(stock_id)!=5 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('Hong Kong feature requires a five-digit --stock-id')
        controller='HongKongNews' if kind in ('hk_news','hk_notices') else 'HongKongStockF10Basic'
        params=dict(BASE,c=controller,a=hk_actions[kind],StockID=stock_id)
        if kind in ('hk_news','hk_notices'):params.update(page='1',page_size='20')
        if kind=='hk_notices':params['tag']=tag_id or '0'
        return ARTICLE,params
    f10={'f10_company':'GetCompanyInfo','f10_overview':'GetIndex',
         'f10_concepts':'GetConceptw23','f10_topics':'GetConceptTopic',
         'f10_selected_plates':'GetConceptJXBKw23'}
    if kind in f10:
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('F10 requires a six-digit --stock-id')
        return ARTICLE,dict(BASE,c='StockF10Basic',a=f10[kind],StockID=stock_id)
    if kind in ('f10_indicators','f10_pe','f10_dividends'):
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('F10 requires a six-digit --stock-id')
        if kind=='f10_indicators':return ARTICLE,dict(BASE,c='StockF10Basic',a='GetMainIndicators',StockID=stock_id,Type='0')
        if kind=='f10_dividends':return ARTICLE,dict(BASE,c='StockF10Basic',a='GetDividends',StockID=stock_id,hidden='0',Index='0',st='30')
        return ARTICLE,dict(BASE,c='StockF10Basic',a='GetValuation',StockID=stock_id,year='1',key='PE')
    if kind in ('f10_shareholders','f10_research_summary'):
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('F10 requires a six-digit --stock-id')
        if kind=='f10_shareholders':return NOTICE,dict(BASE,c='YiDianCangWei',a='GetGuDong',StockID=stock_id,Type='2')
        return NOTICE,dict(BASE,c='CompanyNotice',a='ResearchFieldExcel',StockID=stock_id)
    financial_tabs={'f10_financials':'0','f10_profit':'4','f10_balance':'5','f10_cashflow':'6'}
    if kind in financial_tabs:
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('F10 requires a six-digit --stock-id')
        return ARTICLE,dict(BASE,c='StockF10Basic',a='GetFinanceInfo',StockID=stock_id,State=financial_tabs[kind],Type='1',DL='0')
    if kind=='theme_search':
        return THEME,dict(BASE,a='InfoSearch',c='Theme',key=keyword)
    if kind=='theme_detail':
        if not theme_id:raise ValueError('theme_detail requires --theme-id from an observed result')
        return THEME,dict(BASE,a='InfoGet',c='Theme',ID=theme_id)
    if kind=='discussion_detail':
        if not topic_id.isdigit():raise ValueError('discussion_detail requires --topic-id from an observed Topic list')
        return THEME,dict(BASE,a='InfoGet',c='Topic',ID=topic_id)
    if kind=='discussion_search':
        if not keyword:raise ValueError('discussion_search requires --keyword')
        return THEME,dict(BASE,a='SearchTopic',c='Topic',KeyWord=keyword)
    if kind=='theme_news_search':
        if not keyword:raise ValueError('theme_news_search requires --keyword')
        return ARTICLE,dict(BASE,c='ThemeNews',a='GetSearch',KeyWord=keyword,st='20',Index='0')
    if kind in ('article_search','flash_search'):
        if not keyword:raise ValueError('search requires --keyword')
        if kind=='article_search':return ARTICLE,dict(BASE,c='ForumsMsgJX',a='SearchArticle',search=keyword,st='20',Index='0')
        return ARTICLE,dict(BASE,c='NewsFlash',a='searchNewsFlash',Type='0',keyWord=keyword,st='20',Index='0')
    if kind=='article_columns':
        return ARTICLE,dict(BASE,c='ForumsMsgColumn',a='GetList',Index='0',st='20')
    if kind=='article_column_content':
        if not article_id.isdigit():raise ValueError('article_column_content requires --article-id from article_columns')
        return ARTICLE,dict(BASE,c='ForumsMsgColumn',a='GetEvnArt',ColumnID=article_id)
    if kind=='plate_themes':
        if len(plate_id)!=6 or not plate_id.isascii() or not plate_id.isdigit():raise ValueError('plate_themes requires a six-digit --plate-id')
        return THEME,dict(BASE,c='Theme',a='InfoBKR',ZSCode=plate_id)
    if kind=='stock_interactions':
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('stock_interactions requires a six-digit --stock-id')
        return ARTICLE,dict(BASE,c='InteractData',a='GetStockData',StockID=stock_id,KeyWord=keyword,TID='',IsSource='0',Index='0',st='20')
    if kind=='discussion_summary':
        if not topic_id.isdigit():raise ValueError('discussion_summary requires --topic-id from an observed Topic list')
        return THEME,dict(BASE,c='Topic',a='InfoJiYao',ID=topic_id)
    if kind=='plate_news':
        if len(plate_id)!=6 or not plate_id.isascii() or not plate_id.isdigit():raise ValueError('plate_news requires a six-digit --plate-id')
        return ARTICLE,dict(BASE,c='APPComplexData',a='GetPlateNewsList',PlateID=plate_id,Index='0',st='20')
    if kind in ('stock_flash','stock_corporate_news','stock_research_grades'):
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('stock feature requires a six-digit --stock-id')
        url,controller,action=(ARTICLE,'APPComplexData','GetStockFlash') if kind=='stock_flash' else (NOTICE,'CompanyNotice','CorporateNewsStockList' if kind=='stock_corporate_news' else 'ResearchFieldGrades')
        return url,dict(BASE,c=controller,a=action,StockID=stock_id,Index='0',st='20')
    if kind=='stock_news_count':
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('stock_news_count requires a six-digit --stock-id')
        return NOTICE,dict(BASE,c='CompanyNotice',a='GetCompanyCount',StockID=stock_id)
    if kind in ('stock_news_reports','stock_research_reports'):
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('stock reports require a six-digit --stock-id')
        action,report_type=('CompanyNewsReportList','8') if kind=='stock_news_reports' else ('ResearchFieldList','2')
        return NOTICE,dict(BASE,c='CompanyNotice',a=action,StockID=stock_id,Type=report_type,Index='0',st='25')
    if kind in ('sentiment_live_news','review_sectors','review_market'):
        controller,action={'sentiment_live_news':('MarketSentiment','GetLiveNews'),'review_sectors':('FuPanLa','GetYTFP_BKHX'),'review_market':('FuPanLa','GetYTFP_SCTD')}[kind]
        return 'https://apphq.longhuvip.com/w1/api/index.php',dict(BASE,c=controller,a=action)
    if kind=='interaction_hot':
        return ARTICLE,dict(BASE,a='GetHotSearch',c='InteractData',Type='1')
    if kind=='interaction_search':
        return ARTICLE,dict(BASE,a='GetSearchData',c='InteractData',KeyWord=keyword,st='15',Index='0',Type='0')
    if kind=='flash_headline':
        return ARTICLE,dict(BASE,c='PCNewsFlash',a='GetTopList',Index='0',st='1')
    if kind in ('flash_important','flash_ai'):
        return ARTICLE,dict(BASE,c='PCNewsFlash',a='GetList',Index='0',st='20',Date='',Type='1' if kind=='flash_important' else '2')
    if kind=='review_bright':
        return HQ,dict(BASE,c='FuPanLa',a='GetPMSL_PMLD',Index='0',st='30')
    if kind=='review_drawdown':
        return HQ,dict(BASE,c='FuPanLa',a='GetPMSL_KQXY')
    if kind=='review_longhu':
        return HQ,dict(BASE,c='FuPanLa',a='GetYTFP_LHBDX')
    if kind=='live_stream':
        return 'https://apphq.longhuvip.com/w1/api/index.php',dict(BASE,c='ConceptionPoint',a='ZhiBoContent',index='0')
    if kind=='live_points':
        return 'https://apphq.longhuvip.com/w1/api/index.php',dict(BASE,c='ConceptionPoint',a='GetPoint')
    if kind in ('historical_live_stream','historical_live_points'):
        if not focus_date:raise ValueError('historical live content requires --focus-date')
        datetime.strptime(focus_date,'%Y-%m-%d')
        params=dict(BASE,c='HisConceptionPoint',Date=focus_date)
        if kind=='historical_live_stream':params.update(a='ZhiBoContent',index='0',st='25')
        else:params['a']='GetPoint'
        return NOTICE,params
    if kind in ('stock_message','stock_limit_reasons','stock_news'):
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('stock feature requires a six-digit --stock-id')
        if kind=='stock_message':return 'https://apphq.longhuvip.com/w1/api/index.php',dict(BASE,c='StockMessageBar',a='MessageBarInfo',StockID=stock_id)
        if kind=='stock_limit_reasons':return NOTICE,dict(BASE,c='HisLimitResumption',a='GetDayZhangTing',StockID=stock_id,Index='0',st='25')
        return NOTICE,dict(BASE,c='CompanyNotice',a='GetList',StockID=stock_id,Index='0',st='34',Type='1')
    if kind=='stock_news_detail':
        if not notice_id:raise ValueError('stock_news_detail requires --notice-id from stock_news')
        return NOTICE,dict(BASE,c='CompanyNotice',a='GetContentNew',iid=notice_id,Type='1',isZhiShu='0')
    if kind=='review_search':
        if not focus_date or not tag_id.isdigit():raise ValueError('review_search requires --focus-date and observed --tag-id')
        date_str=datetime.strptime(focus_date,'%Y-%m-%d').strftime('%Y%m%d')
        return NOTICE,dict(BASE,c='FuPanLa',a='SearchAll',StartD=date_str,EndD=date_str,Tag=tag_id,Index='0',st='30')
    simple={
        'review_tags':(HQ,'FuPanLa','GetFPL_AllTag'),
        'commodity_articles':(HQ,'XianHuoData','XianHuo_Article'),
        'commodity_hot':(HQ,'XianHuoData','XianHuo_Hot'),
        'sentiment_tip':(HQ,'MarketSentiment','GetSentimentTip'),
        'broadcast_top':(HQ,'ConceptionPoint','TopContent'),
        'community_hot_search':(ARTICLE,'ForumsTuyere','GetHotSearch'),
        'article_tags':(ARTICLE,'ForumsMsgJX','GetTagList'),
        'block_trade_hot_search':(THEME,'DaZongJiaoYi','GetHotSearch'),
        'limit_reason_hot_search':(NOTICE,'HisLimitResumption','GetHotSearch'),
        'search_popularity':(HQ,'Index','GetRQZ_Data'),
        'community_tags':(ARTICLE,'ForumsTuyere','GetTagList'),
        'interaction_ai_tags':(ARTICLE,'InteractDataAi','GetTagList'),
        'global_indices':(HQ,'GlobalIndex','AllGlobaIndex'),
        'trading_holidays':(NOTICE,'YiDongKanPan','GetHoliday'),
        'northbound_holidays':(HQ,'HomeDingPan','GetNorthboundFundsCloseDate'),
        'southbound_holidays':(HQ,'HomeDingPan','GetSouthboundFundsCloseDate'),
    }
    if kind in simple:
        url,controller,action=simple[kind]
        return url,dict(BASE,c=controller,a=action)
    if kind=='commodity_article_detail':
        if not article_id.isdigit():raise ValueError('commodity_article_detail requires --article-id from commodity_articles')
        return ARTICLE,dict(BASE,c='ForumsMsgJX',a='GetInfo',MsgID=article_id,Tag='1')
    if kind in ('commodity_groups','commodity_selected'):
        if not focus_date:raise ValueError('commodity query requires --focus-date')
        datetime.strptime(focus_date,'%Y-%m-%d')
        if kind=='commodity_groups':
            return HQ,dict(BASE,c='XianHuoData',a='XianHuo_Group',Index='0',st='10',Type='1',Order='1',DStart=focus_date,DEnd=focus_date)
        return HQ,dict(BASE,c='XianHuoData',a='AllXianHuo',Index='0',st='11',Type='2',Order='2',IsJX='1',DStart=focus_date,DEnd=focus_date)
    if kind=='notice_list':
        if len(stock_id)!=6 or not stock_id.isascii() or not stock_id.isdigit():raise ValueError('notice_list requires a six-digit --stock-id')
        return NOTICE,dict(BASE,c='CompanyNotice',a='GetList',StockID=stock_id,Index='0',st='36',Type='3')
    if kind=='notice_detail':
        if not notice_id:raise ValueError('notice_detail requires --notice-id from an observed result')
        return NOTICE,dict(BASE,c='AnnouncementList',a='GGDetail',iid=notice_id)
    if kind=='notice_center':
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetIndex')
    categories={
        'notice_merger':dict(Type='0',Index='0',st='20'),
        'notice_dividend':dict(Type='2',Index='0',st='30',Tag='0',Quart='',Statu='0',Order='0'),
        'notice_transfer':dict(Type='3',Index='0',st='20'),
        'notice_contract':dict(Type='5',Index='0',st='20'),
        'notice_increase':dict(Type='6',Index='0',st='20',Tag='1'),
        'notice_decrease':dict(Type='6',Index='0',st='20',Tag='0'),
    }
    if kind in categories:
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetNoticesData',**categories[kind])
    if kind=='notice_focus_dates':
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetTodayFocus')
    if kind=='notice_latest':
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetLatestData')
    if kind=='notice_calendar':
        if not focus_date:raise ValueError('notice_calendar requires --focus-date from notice_latest Quart')
        datetime.strptime(focus_date,'%Y-%m-%d')
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetDisclosureCalendarAll',quart=focus_date)
    if kind=='notice_hot_themes':
        if not focus_date:raise ValueError('notice_hot_themes requires --focus-date from notice_latest Quart')
        datetime.strptime(focus_date,'%Y-%m-%d')
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetHotThemes',quart=focus_date)
    if kind=='global_common':
        return HQ,dict(BASE,c='GlobalIndex',a='GlobalCommon',View='1,2,3,4,5,6')
    if kind=='notice_hot_plates':
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetHotPlateByMonth')
    if kind=='notice_relation':
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetRelation')
    if kind=='notice_earnings':
        if not focus_date:raise ValueError('notice_earnings requires --focus-date from notice_latest')
        datetime.strptime(focus_date,'%Y-%m-%d')
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetNoticesYJPL',Type='4',Index='0',st='100',Tag='1',Quart=focus_date,Statu='0',Selec='all,all')
    if kind=='notice_focus':
        if not focus_date:raise ValueError('notice_focus requires --focus-date from notice_focus_dates')
        datetime.strptime(focus_date,'%Y-%m-%d')
        return ARTICLE,dict(BASE,c='StockDataCenter',a='GetTodayFocus',Date=focus_date)
    if kind in ('plate_tags','plate_tags_intraday'):
        if len(plate_id)!=6 or not plate_id.isascii() or not plate_id.isdigit():raise ValueError('plate_tags requires a six-digit --plate-id')
        return HQ,dict(BASE,c='ZhiShuRanking',a='GetGPCPHBTS_Tag',PlateID=plate_id,isKLine='0' if kind=='plate_tags_intraday' else '1')
    raise ValueError('unknown feature')


def without_identity(value):
    """The API may return identity fields; never persist session-like fields."""
    if isinstance(value,dict):
        return {k:without_identity(v) for k,v in value.items() if k.lower() not in SENSITIVE_KEYS}
    if isinstance(value,list):return [without_identity(v) for v in value]
    return value


def collect(kinds, keyword, theme_id, stock_id='', notice_id='', plate_id='', focus_date='', article_id='', topic_id='', offset=None, tag_id='', page=None):
    specs=[]
    for kind in kinds:
        url,params=request_spec(kind,keyword,theme_id,stock_id,notice_id,plate_id,focus_date,article_id,topic_id,tag_id)
        if offset is not None:
            if offset<0 or 'Index' not in params:raise ValueError('offset requires a paginated endpoint and must be nonnegative')
            params['Index']=str(offset)
        if page is not None:
            if page<1 or 'page' not in params:raise ValueError('page requires a page-based endpoint and must be positive')
            params['page']=str(page)
        specs.append((kind,url,params))
    started=datetime.now(TZ)
    day=started.date().isoformat()
    target=ROOT/day/'kpl_features'/started.strftime('%Y%m%dT%H%M%S%f%z')
    target.mkdir(parents=True,exist_ok=False)
    entries=[]
    manifest={'day':day,'started_at':started.isoformat(),'source':'开盘啦授权会话，非官方接口映射',
              'storage':'响应为会话函数解析后的JSON；递归移除会话类身份字段，非原始HTTP字节',
              'entries':entries}
    manifest_path=target/'manifest.json'
    def save_manifest():
        temporary=target/'manifest.tmp'
        temporary.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        temporary.replace(manifest_path)
    for kind,url,params in specs:
        entry={'kind':kind,'source_url':url,'request_params':params,'requested_at':datetime.now(TZ).isoformat(),'status':'started'}
        entries.append(entry)
        save_manifest()
        try:
            original=authorized_post(url,params)
            received=datetime.now(TZ).isoformat()
            data=without_identity(original)
            entry['observed_at']=received
            entry['errcode']=data.get('errcode')
            entry['response_keys']=list(data)
            entry['collection_counts']={k:len(v) for k,v in data.items() if isinstance(v,(list,dict))}
            message=str(data.get('errmsg',''))
            if any(s in message for s in ('登录状态失效','请登录','需要登录','未登录','登录后')):
                entry['status']='login_required'
            elif str(data.get('errcode','0'))!='0':entry['status']='upstream_error'
            elif kind=='notice_center':
                entry['status']='nonempty' if data.get('GongGao') or any(isinstance(data.get(k),dict) and data[k].get('List') for k in ('BGCZ','YJPL','FHSZ','ZCJC','GQZR','ZBHZ')) else 'empty_or_scalar'
            elif kind=='notice_relation':
                entry['status']='nonempty' if data.get('Title') or data.get('Mess') else 'empty_or_scalar'
            elif kind in ('sentiment_tip','broadcast_top'):
                entry['status']='nonempty' if data.get('tip') or data.get('Tip') else 'empty_or_scalar'
            elif kind=='discussion_detail':
                entry['status']='nonempty' if data.get('Title') or data.get('Content') else 'empty_or_scalar'
            elif kind=='stock_news_detail':
                entry['status']='nonempty' if data.get('title') or data.get('content') else 'empty_or_scalar'
            elif kind=='stock_news_count':
                entry['status']='nonempty' if any(k in data for k in ('news','report','announcement')) else 'empty_or_scalar'
            elif kind in ('notice_earnings','notice_merger','notice_dividend','notice_transfer','notice_contract','notice_increase','notice_decrease','notice_focus','plate_tags','plate_tags_intraday'):
                entry['status']='nonempty' if data.get('List') else 'empty_or_scalar'
            elif kind in ('notice_calendar','notice_hot_plates','f10_pe','f10_dividends'):
                entry['status']='nonempty' if data.get('list') else 'empty_or_scalar'
            elif any(entry['collection_counts'].values()):entry['status']='nonempty'
            else:entry['status']='empty_or_scalar'
            response_path=target/(kind+'.json')
            response_path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
            entry['response_file']=response_path.name
            entry['response_bytes']=response_path.stat().st_size
            entry['response_sha256']=hashlib.sha256(response_path.read_bytes()).hexdigest()
            entry['source_published_at']=None
            entry['time_note']='保留响应中的原始时间字段；未确认其含义时不推测发布时间'
        except Exception as exc:
            entry.update(status='request_error',error_type=type(exc).__name__,observed_at=datetime.now(TZ).isoformat())
            if isinstance(exc,HTTPError):entry['http_status']=exc.code
            if isinstance(exc,UnicodeDecodeError):entry['error_detail']={'reason':exc.reason,'start':exc.start,'end':exc.end}
            if isinstance(exc,json.JSONDecodeError):entry['error_detail']={'line':exc.lineno,'column':exc.colno}
            if isinstance(exc,URLError) and not isinstance(exc,HTTPError):entry['error_detail']={'reason_type':type(exc.reason).__name__}
        save_manifest()
    return {'path':str(target),'entries':[{k:e.get(k) for k in ('kind','status','errcode','collection_counts')} for e in entries]}


def read_snapshot(day,kind,as_of,stock_id='',notice_id='',plate_id='',focus_date='',article_id='',topic_id='',offset=None,tag_id='',keyword='',page=None):
    """Whole response is available only from its actual observation time."""
    cutoff=datetime.fromisoformat(as_of)
    if cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    folder=ROOT/day/'kpl_features'
    if not folder.exists():return None
    for p in sorted(folder.glob('*/manifest.json'),reverse=True):
        manifest=json.loads(p.read_text(encoding='utf-8'))
        for entry in manifest['entries']:
            if entry['kind']!=kind or entry['status']!='nonempty':continue
            if stock_id and entry['request_params'].get('StockID')!=stock_id:continue
            if notice_id and entry['request_params'].get('iid')!=notice_id:continue
            if article_id and entry['request_params'].get('MsgID',entry['request_params'].get('ColumnID'))!=article_id:continue
            if topic_id and entry['request_params'].get('ID')!=topic_id:continue
            if tag_id and entry['request_params'].get('Tag',entry['request_params'].get('tag'))!=tag_id:continue
            if keyword and not any(entry['request_params'].get(k)==keyword for k in ('KeyWord','keyWord','key','search')):continue
            if offset is not None and entry['request_params'].get('Index')!=str(offset):continue
            if page is not None and entry['request_params'].get('page')!=str(page):continue
            if plate_id and entry['request_params'].get('PlateID',entry['request_params'].get('ZSCode'))!=plate_id:continue
            if focus_date:
                req=entry['request_params']
                requested_date=req.get('Date',req.get('Quart',req.get('quart',req.get('DStart'))))
                if requested_date is None and req.get('StartD')==focus_date.replace('-',''):requested_date=focus_date
                if requested_date!=focus_date:continue
            if datetime.fromisoformat(entry['observed_at'])>cutoff:continue
            return {'kind':kind,'request_params':entry['request_params'],'observed_at':entry['observed_at'],'source_published_at':entry['source_published_at'],
                    'source_path':str(p),'data':json.loads((p.parent/entry['response_file']).read_text(encoding='utf-8'))}
    return None


def main():
    parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest='command',required=True)
    c=sub.add_parser('collect');kinds_arg=c.add_argument('--kinds',nargs='+',required=True,choices=['theme_search','theme_detail','discussion_detail','interaction_hot','interaction_search','interaction_ai_tags','flash_headline','flash_important','flash_ai','review_bright','review_drawdown','review_longhu','review_tags','review_search','commodity_articles','commodity_article_detail','commodity_hot','commodity_groups','commodity_selected','sentiment_tip','broadcast_top','community_hot_search','community_tags','global_indices','global_common','trading_holidays','northbound_holidays','southbound_holidays','article_tags','block_trade_hot_search','limit_reason_hot_search','search_popularity','notice_list','notice_detail','notice_center','notice_merger','notice_dividend','notice_transfer','notice_contract','notice_increase','notice_decrease','notice_focus_dates','notice_focus','notice_latest','notice_earnings','notice_calendar','notice_hot_plates','notice_hot_themes','notice_relation','plate_tags','plate_tags_intraday','f10_company','f10_overview','f10_concepts','f10_topics','f10_selected_plates','f10_indicators','f10_pe','f10_dividends','f10_shareholders','f10_research_summary','f10_financials','f10_profit','f10_balance','f10_cashflow']);c.add_argument('--keyword',default='');c.add_argument('--theme-id',default='');c.add_argument('--topic-id',default='');c.add_argument('--stock-id',default='');c.add_argument('--notice-id',default='');c.add_argument('--plate-id',default='');c.add_argument('--focus-date',default='');c.add_argument('--article-id',default='');c.add_argument('--tag-id',default='')
    r=sub.add_parser('read');r.add_argument('--day',required=True);r.add_argument('--kind',required=True);r.add_argument('--as-of',required=True);r.add_argument('--stock-id',default='');r.add_argument('--notice-id',default='');r.add_argument('--plate-id',default='');r.add_argument('--focus-date',default='');r.add_argument('--article-id',default='');r.add_argument('--topic-id',default='');r.add_argument('--keyword',default='')
    # Extra content endpoints share the same snapshot reader and authentication.
    kinds_arg.choices.extend(['hk_company','hk_business','hk_indicators','hk_news','hk_notices','discussion_search','discussion_summary','theme_news_search','article_search','flash_search','article_columns','article_column_content','plate_themes','stock_interactions','stock_news_count','stock_news_reports','stock_research_reports','plate_news','stock_flash','stock_corporate_news','stock_research_grades','sentiment_live_news','review_sectors','review_market','live_stream','live_points','historical_live_stream','historical_live_points','stock_message','stock_limit_reasons','stock_news','stock_news_detail'])
    c.add_argument('--offset',type=int);r.add_argument('--offset',type=int);r.add_argument('--tag-id',default='');c.add_argument('--page',type=int);r.add_argument('--page',type=int)
    args=parser.parse_args()
    result=collect(args.kinds,args.keyword,args.theme_id,args.stock_id,args.notice_id,args.plate_id,args.focus_date,args.article_id,args.topic_id,args.offset,args.tag_id,args.page) if args.command=='collect' else read_snapshot(args.day,args.kind,args.as_of,args.stock_id,args.notice_id,args.plate_id,args.focus_date,args.article_id,args.topic_id,args.offset,args.tag_id,args.keyword,args.page)
    print(json.dumps(result,ensure_ascii=False))
    if args.command=='collect' and any(e['status'] in ('login_required','upstream_error','request_error') for e in result['entries']):sys.exit(1)


if __name__=='__main__':main()
