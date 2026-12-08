"""从本人本机公众号推送库发现文章；有限下载正文，不读取聊天以外账号。"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone,timedelta
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urlparse,parse_qsl,urlencode,urlunparse
import xml.etree.ElementTree as ET
from replica_backend import ROOT,connect,pin_existing_snapshots


def canonical(url):
    parsed=urlparse(url)
    if parsed.hostname!='mp.weixin.qq.com':return ''
    query=[(k,v) for k,v in parse_qsl(parsed.query,keep_blank_values=True)
           if k not in ('uin','key','pass_ticket','poc_token','wxtoken')]
    return urlunparse(('https',parsed.netloc,parsed.path,'',urlencode(query),''))


def article_id(url):
    """忽略入口跟踪参数，同一公众号文章只算一次。"""
    parsed=urlparse(canonical(url))
    values=dict(parse_qsl(parsed.query,keep_blank_values=True))
    if values.get('__biz') and values.get('mid'):
        return (values['__biz'],values['mid'],values.get('idx','1'))
    return (parsed.path,urlencode(sorted(values.items())))


def cached_ok(entry):
    result=entry.get('result',{})
    path=Path(result.get('saved_path',''))
    if not result.get('ok') or not path.is_file():return False
    expected=entry.get('sha256')
    return not expected or hashlib.sha256(path.read_bytes()).hexdigest()==expected


def discover():
    r=pin_existing_snapshots(connect())
    contact=r._contact_conn()
    names={x[0]:x[1] or x[0] for x in contact.execute('SELECT username,nick_name FROM contact')}
    contact.close()
    c=r._open(r'message\biz_message_0.db')
    mapping={x[0]:x[1] for x in c.execute('SELECT rowid,user_name FROM Name2Id')}
    tables={x[0] for x in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    found={}
    for uid in mapping.values():
        table='Msg_'+hashlib.md5(uid.encode()).hexdigest()
        if table not in tables:continue
        for row in c.execute('SELECT local_type,create_time,message_content,compress_content FROM ['+table+'] ORDER BY create_time DESC LIMIT 15'):
            content=row[2]
            if isinstance(content,bytes):content=r._friendly_content(content,'文件/链接/卡片')
            if not content and row[3]:content=r._friendly_content(row[3],'文件/链接/卡片')
            if not isinstance(content,str) or '<' not in content:continue
            try:xml=ET.fromstring(content[content.find('<'):])
            except ET.ParseError:continue
            items=xml.findall('.//item')
            if not items:
                appmsg=xml.find('.//appmsg')
                items=[appmsg if appmsg is not None else xml]
            for item in items:
                url=canonical(item.findtext('url') or item.findtext('content_url') or '')
                if not url:continue
                title=item.findtext('title') or ''
                found[url]={'account_id':uid,'account_name':names.get(uid,uid),'title':title,'url':url,
                            'source_push_ts':int(row[1]),'source':'本人本机公众号推送库，最近每会话最多15条推送'}
    c.close()
    records=sorted(found.values(),key=lambda x:x['source_push_ts'],reverse=True)
    (ROOT/'articles'/'discovered_feed.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
    return records


def fetch_selected(records,limit):
    from wechatdownload.app import App
    from wechatdownload.http import UrllibTransport
    app=App(ROOT/'articles'/'downloaded',transport=UrllibTransport(timeout=15))
    finance_names=re.compile('第一财经|财联社|雪球|金融我闻|中新经纬|金石杂谈|每日经济新闻|证券时报|华尔街|宏观|投资|财经|财闻|付鹏|李大霄|反者')
    finance_titles=re.compile('股|债|经济|利率|降息|央行|金融|黄金|市场|科技|小米|恒生|牛市|熊市|估值|行情')
    selected=[x for x in records if finance_names.search(x['account_name']) and finance_titles.search(x['title'])]
    # 保留累计清单与接收方的阅读标记，跳过已验证的正文，不反复下载同一批。
    manifest=ROOT/'articles'/'fetch_manifest.json'
    results=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else []
    positions={article_id(x['url']):i for i,x in enumerate(results)}
    completed={article_id(x['url']) for x in results if cached_ok(x)}
    chosen=[];seen=set();chosen_ids=set()
    for x in selected:
        identity=article_id(x['url'])
        if identity in completed or identity in chosen_ids or x['account_name'] in seen:continue
        chosen.append(x);seen.add(x['account_name']);chosen_ids.add(identity)
        if len(chosen)>=limit:break
    for x in chosen:
        try:answer=app.download_one(x['url'])
        except Exception as exc:answer={'ok':False,'error':str(exc)[:300]}
        entry=dict(x,obtained_at=datetime.now(timezone(timedelta(hours=8))).isoformat(),result=answer,
                   learning_status='UNREAD_PENDING_CODEX' if answer.get('ok') else 'FETCH_FAILED')
        if answer.get('saved_path'):
            p=Path(answer['saved_path'])
            if p.is_file():
                entry['sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
                if p.suffix.lower()=='.html':
                    from bs4 import BeautifulSoup
                    html=p.read_text(encoding='utf-8')
                    body=BeautifulSoup(html,'html.parser').select_one('#js_content')
                    body_chars=len(body.get_text('\n',strip=True)) if body else 0
                    entry['independent_validation']={'html_has_js_content':body is not None,
                        'body_chars':body_chars,'body_actual_read':'UNREAD_PENDING_CODEX'}
                    fields=re.findall(r'(?:var\s+ct\s*=|[\"\x27]create_time[\"\x27]\s*:)\s*[\"\x27]?(\d{10})',html)
                    if fields:
                        entry['published_at']=datetime.fromtimestamp(int(fields[0]),timezone(timedelta(hours=8))).isoformat()
                    if not body_chars:
                        entry['result']={**answer,'ok':False,'error':'未取得js_content正文；可能为验证页或不支持页面'}
                        entry['learning_status']='FETCH_FAILED'
        identity=article_id(x['url'])
        if identity in positions:
            prior=results[positions[identity]]
            entry['previous_attempts']=prior.get('previous_attempts',[])+[
                {k:prior[k] for k in ('obtained_at','result','sha256') if k in prior}]
            results[positions[identity]]=entry
        else:
            positions[identity]=len(results);results.append(entry)
        print(json.dumps({'account':x['account_name'],'title':x['title'],'ok':entry['result'].get('ok'),'error':entry['result'].get('error','')},ensure_ascii=False),flush=True)
        if '429' in str(answer) or '验证码' in str(answer):break
        time.sleep(1)
    temporary=manifest.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(manifest)
    return results


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--fetch',type=int,default=0);args=p.parse_args()
    records=discover()
    print(json.dumps({'discovered_articles':len(records),'accounts':len({r['account_id'] for r in records})},ensure_ascii=False),flush=True)
    if args.fetch:fetch_selected(records,max(1,min(12,args.fetch)))
