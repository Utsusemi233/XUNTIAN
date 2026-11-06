"""#25-A: collect dated method evidence and draft cards with ordinary MiMo Pro."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler

from data_pipeline import HERE, UID, UIN, DB, TZ, jsonl, stamp, write

sys.path.insert(0,str(HERE.parent))
from trader.teaching_context import read_teaching_context

OUT = HERE / 'data/methods'
KEYWORDS = re.compile(r'焚诀|焚决|模式|教你们|记住|主题思想|预案')


def videos(public=False):
    import imageio_ffmpeg
    import numpy as np
    import wave
    from PIL import Image, ImageDraw
    handles = []
    for package in ('cublas', 'cudnn', 'cuda_nvrtc'):
        p = HERE.parent / 'private/runtime/video-learning-20261025/Lib/site-packages/nvidia' / package / 'bin'
        if p.exists():
            handles.append(os.add_dll_directory(str(p)))
            os.environ['PATH'] = str(p) + os.pathsep + os.environ.get('PATH', '')
    from faster_whisper import WhisperModel
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    groups = defaultdict(list)
    for row in jsonl(HERE / 'data/j_media.jsonl'):
        if row.get('path') and row['path'].lower().endswith('.mp4'):
            groups[row['path']].append(row)
    if public:
        groups.clear()
        for p in (OUT/'bilibili').glob('BV*.mp4'):
            meta = json.loads(p.with_name(p.stem+'-ytdlp.json').read_text('utf-8-sig'))
            groups[str(p)] = [dict(type='forwarded_reference',filename=p.name,
                time=datetime.fromtimestamp(meta['timestamp'],TZ).isoformat(),
                uploader=meta.get('uploader'),title=meta.get('title'),url='https://www.bilibili.com/video/'+p.stem+'/')]
    model = None
    panels = []
    results = []
    for i, (path, bindings) in enumerate(groups.items(), 1):
        target = OUT / ('public_videos' if public else 'videos') / Path(path).stem
        target.mkdir(parents=True, exist_ok=True)
        cached = target / 'transcript.json'
        if cached.exists():
            result = json.loads(cached.read_text('utf8'))
        else:
            probe = subprocess.run([ffmpeg, '-i', path], capture_output=True, text=True, encoding='utf8', errors='replace')
            match = re.search(r'Duration: (\d+):(\d+):(\d+\.\d+)', probe.stderr)
            if not match:
                raise ValueError('video duration unavailable')
            duration = sum(float(t) * m for t, m in zip(match.groups(), (3600, 60, 1)))
            wav = target / 'audio.wav'
            subprocess.run([ffmpeg, '-v', 'error', '-i', path, '-vn', '-ac', '1', '-ar', '16000', '-y', str(wav)], check=True)
            if model is None:
                model = WhisperModel(str(HERE.parent / 'private/runtime/video-learning-20261025/models/whisper-turbo'), device='cuda', compute_type='float16')
            with wave.open(str(wav), 'rb') as f:
                audio = np.frombuffer(f.readframes(f.getnframes()), np.int16).astype(np.float32) / 32768
            segments, info = model.transcribe(audio, language='zh', beam_size=5, vad_filter=True)
            result = dict(path=path, duration=duration, bindings=bindings,
                          transcribed_at=datetime.now(TZ).isoformat(), model='local-whisper-turbo',
                          segments=[dict(start=s.start, end=s.end, text=s.text) for s in segments])
            write(cached, result)
        duration = result['duration']
        panel = Image.new('RGB', (960, 350), 'white')
        draw = ImageDraw.Draw(panel)
        draw.text((8, 4), f"{i} {bindings[0]['time']} {duration:.2f}s", fill='black')
        frames = []
        for j, second in enumerate((0.3, duration * .45, max(.4, duration - 1))):
            frame = target / f'frame-{j}.jpg'
            if not frame.exists():
                subprocess.run([ffmpeg, '-v', 'error', '-ss', str(second), '-i', path, '-frames:v', '1', '-q:v', '3', '-y', str(frame)], check=True)
            with Image.open(frame) as im:
                im.thumbnail((310, 305))
                panel.paste(im, (j * 320 + (320 - im.width) // 2, 30))
            draw.text((j * 320 + 8, 334), f'{second:.1f}s', fill='black')
            frames.append(dict(second=second, path=str(frame)))
        result['frames'] = frames
        write(cached, result)
        panels.append(panel)
        results.append(result)
        print(json.dumps(dict(video=i, published_at=bindings[0]['time'], duration=duration,
                              transcript=' '.join(s['text'] for s in result['segments'])), ensure_ascii=False), flush=True)
    sheet = Image.new('RGB', (960, 350 * len(panels)), 'white')
    for i, panel in enumerate(panels):
        sheet.paste(panel, (0, i * 350))
    sheet.save(OUT / ('public_videos' if public else 'videos') / 'contact.jpg')
    write(OUT / ('public_videos' if public else 'videos') / 'index.json', results)


def prepare():
    OUT.mkdir(parents=True, exist_ok=True)
    chats = list(jsonl(HERE / 'data/chat_all.jsonl'))
    grouped = defaultdict(list)
    for row in chats:
        grouped[row['gid']].append(row)
    for rows in grouped.values():
        rows.sort(key=lambda r: (stamp(r['time']), r['id']))
    # The failed source chunks remain unavailable; this task does not retry them.
    excluded = set()
    for p in (HERE / 'data/label_parts').glob('*.json'):
        for failure in json.loads(p.read_text('utf8')).get('failures', []):
            excluded.update(failure.get('source_ids', []))
    chosen = {}
    hits = []
    teaching_ids = set()
    for row in jsonl(HERE / 'teach/教学段.jsonl'):
        teaching_ids.update(row['source_ids'])
    for rows in grouped.values():
        for i, row in enumerate(rows):
            key = row['gid'] + ':' + row['id']
            if row['sender_uid'] == UID and KEYWORDS.search(row.get('text', '')):
                hits.append(key)
                for r in rows[max(0, i-10):i+11]:
                    chosen[r['gid'] + ':' + r['id']] = r
            if key in teaching_ids:
                chosen[key] = row
    asr = {(r['gid'] + ':' + r['id']):r for r in jsonl(HERE / 'data/voice_asr.jsonl') if r.get('status') == 'completed'}
    captions = {(r['gid'] + ':' + r['id']):r for r in jsonl(HERE / 'data/image_captions.jsonl') if r.get('status') == 'completed'}
    # Media descriptions accompany their actual J message, including images outside keyword windows.
    for r in chats:
        key = r['gid'] + ':' + r['id']
        if r['sender_uid'] == UID and (key in asr or key in captions):
            chosen[key] = r
    evidence = []
    seen = {}
    for key, row in sorted(chosen.items(), key=lambda x: (stamp(x[1]['time']), x[0])):
        if key in excluded:
            continue
        text = row.get('text', '')
        kind = 'original_text'
        if key in asr:
            text += '\n[自动语音转写，非逐字核听] ' + asr[key]['text']
            kind = 'text_and_whisper'
        if key in captions:
            caption = captions[key].get('caption', '')
            if re.search('表情|猫|狗|卡通|宠物|无股票|非行情|聊天截图', caption) and not re.search('股票|指数|K线|均线|行情|成交', caption):
                if key not in teaching_ids and key not in hits:
                    continue
            text += '\n[既有图像描述，不能作J原话] ' + caption
            kind = 'text_and_image_description'
        if not text.strip():
            continue
        speaker = 'J' if row['sender_uid'] == UID else 'member'
        # Collapse relays, while preserving all private source bindings.
        normalized = re.sub(r'\s+', '', text)
        dedup_key = (stamp(row['time']).astimezone(TZ).date().isoformat(), speaker, normalized)
        if dedup_key in seen:
            evidence[seen[dedup_key]]['source_ids'].append(key)
            continue
        seen[dedup_key] = len(evidence)
        evidence.append(dict(ref=f'E{len(evidence)+1:05}', published_at=stamp(row['time']).astimezone(TZ).isoformat(),
                             speaker=speaker, text=text, kind=kind, source_ids=[key]))
    write(OUT / 'evidence.json', evidence)
    batches = defaultdict(list)
    for row in evidence:
        # Month partitions keep source quotes manageable and methods learnable in dated stages.
        month = row['published_at'][:7]
        batches[month].append({k:v for k,v in row.items() if k != 'source_ids'})
    for month, rows in batches.items():
        write(OUT / f'input-{month}.json', rows)
    coverage = dict(prepared_at=datetime.now(TZ).isoformat(), teaching_candidates=330,
                    keyword_hits=len(hits), excluded_prior_failed_source_ids=len(excluded),
                    excluded_selected_source_ids=len(set(chosen) & excluded), evidence=len(evidence),
                    months={m:dict(rows=len(rs),characters=sum(len(r['text']) for r in rs)) for m,rs in batches.items()})
    write(OUT / 'coverage.json', coverage)
    print(json.dumps(coverage, ensure_ascii=False), flush=True)


def capture_media():
    """One-off J-only historical exports through the existing QCE backend."""
    config = json.loads((DB.parent / 'runtime-config.json').read_text('utf8'))
    token = json.loads(Path(config['qceSecurityPath']).read_text('utf-8-sig'))['accessToken']
    opener = build_opener(ProxyHandler({}))
    def request(route, body=None):
        req = Request('http://127.0.0.1:40653' + route, data=json.dumps(body).encode('utf8') if body is not None else None,
                      headers={'Authorization':'Bearer ' + token, 'Content-Type':'application/json'})
        with opener.open(req, timeout=40) as f:
            result = json.load(f)
        if not result.get('success'):
            raise RuntimeError('QCE request failed')
        return result['data']
    target = OUT / 'media_capture.json'
    state = json.loads(target.read_text('utf8')) if target.exists() else {}
    for row in jsonl(HERE / 'data/j_media.jsonl'):
        if row['type'] not in ('video','file') or row.get('path'):
            continue
        key = row.get('filename') or row['gid'] + ':' + row['id']
        current = state.get(key, {})
        if current.get('status') in ('completed','failed','cancelled'):
            continue
        if not current.get('task_id'):
            at = int(stamp(row['time']).timestamp())
            body = dict(peer=dict(chatType=2,peerUid=row['gid'],peerUin=row['gid'],guildId=''),
                        sessionName='J方法补采_' + datetime.now(TZ).strftime('%Y%m%dT%H%M%S'), format='JSON',
                        filter=dict(startTime=at-2,endTime=at+2,includeUserUins=[UIN],includeRecalled=True),
                        options=dict(batchSize=5000,includeResourceLinks=True,includeSystemMessages=False,
                                     filterPureImageMessages=False,prettyFormat=True,preferGroupMemberName=True,
                                     skipDownloadResourceTypes=['image','audio'],outputDir=str(OUT/'media_exports')))
            task = request('/api/messages/export', body)
            current = dict(task_id=task['taskId'], status='running', source=row,
                           requested_at=datetime.now(TZ).isoformat())
            state[key] = current
            write(target, state)
        print(json.dumps(dict(filename=key, status='polling_existing_task')), flush=True)
        deadline = time.monotonic()+600
        while time.monotonic()<deadline:
            result = request('/api/tasks/' + current['task_id'])
            status = result.get('status')
            if status in ('completed','failed','cancelled'):
                current.update(status=status, finished_at=datetime.now(TZ).isoformat(), result=result)
                write(target, state)
                print(json.dumps(dict(filename=key,status=status)), flush=True)
                break
            time.sleep(2)
        else:
            print(json.dumps(dict(filename=key,status='still_running_reuse_handle')), flush=True)
            return


SYSTEM = '''你是J方法库研究员。只从输入证据整理可教给交易员的方法，不评估收益、不编造交易或参数。
输入每项含ref、原始发布时间、speaker、text。speaker=member只作提问/语境，不能变成J观点。
只摘取可逐字核对的J原始文字作为quotes；自动语音转写/图像描述不能冒充原话。
把同一方法不同说法合并；保留不同日期的矛盾与适用边界，不能为了统一而删掉。
每卡1至3条原话，quote必须是相应text中连续原文，标ref和published_at。
环境(情绪、指数、主线)、触发、买点、卖点、仓位、J自述失败/反例均需有据；缺项明确写未说明。
区分J明确规则和研究者的程序化提案，禁止自行补写止损比例、持仓天数、仓位数字。
“预案”中只是单日股票推荐、报喜或聊天，不独立设方法；需要可重复的决策步骤。不要把转发研报当J教学。
最新#29要求学经验、看环境与同学问答，不甄别账户和成交。讲心态和仓位的经验也可成卡，标出守则修改建议；
讲看盘/看环境的经验标为环境报告建议；不能因为无法程序化而漏掉。另提取同学提问—J回答的完整案例。
输出JSON对象：cards数组，每卡含id(英文短名)、name、decision_helped、destination(模式库/守则建议/环境报告)、quotes([{ref,published_at,quote}])、
environment({emotion,index,mainline})、trigger、buy、sell、position、failures([{ref,published_at,description}])、
contradictions([{refs,description}])、programmable(bool)、draft({trigger,entry,exit_rules,requires,unresolved_parameters})、
evidence_refs数组、limits。另含discussion_cases数组(问题ref、回答ref、误区、J如何纠正、交易员应学什么)、
glossary数组(term、suggested_meaning、refs、status固定为待Owner确认)、deferred数组(不能成卡的候选及原因)。全部中文内容简明具体。
programmable仅表示可以提出研究规则，仍需回测；缺关键量化定义时写false并注明缺口。'''


def records(value):
    if isinstance(value,dict):
        return [value] if 'name' in value else [r for r in value.values() if isinstance(r,dict)]
    return [r for r in value if isinstance(r,dict)] if isinstance(value,list) else []


def draft(month, bounded=False, retry_schema=False):
    from model_io import call, PRO_MODEL
    suffix = month + ('-bounded' if bounded else '')
    target = OUT / f'draft-{suffix}.json'
    failure = OUT / f'failure-{suffix}.json'
    previous = OUT / f'failure-{month}.json'
    if bounded and previous.exists():
        details=json.loads(previous.read_text('utf8')).get('details',{})
        if details.get('reason')=='provider_content_filter':
            raise ValueError('内容过滤的原批次不重复提交')
    recoverable_schema_failure=False
    if failure.exists():
        recoverable_schema_failure=json.loads(failure.read_text('utf8')).get('error_type') in ('AttributeError','TypeError')
    if target.exists() or (failure.exists() and not (retry_schema and recoverable_schema_failure)):
        print(json.dumps(dict(month=month, status='existing_result_or_failure_not_retried')), flush=True)
        return
    inputs = json.loads((OUT / f'input-{month}.json').read_text('utf8'))
    started = datetime.now(TZ).isoformat()
    print(json.dumps(dict(month=month, status='calling_ordinary_pro', started_at=started, rows=len(inputs))), flush=True)
    try:
        owner_path = HERE.parent / 'trader/带教/J解读本.md'
        source_day=max(r['published_at'][:10] for r in inputs)
        owner = read_teaching_context(owner_path,datetime.now(TZ),decision_day=source_day)['body'] if owner_path.exists() else 'Owner解读本尚未建立；所有黑话只列原句和待确认问题，不自行定义。'
        content = '北京时间。每行格式为 ref|published_at|speaker|text，text中的换行用\\n表示。\n' + '\n'.join(
            '|'.join((r['ref'], r['published_at'], r['speaker'], r['text'].replace('\n', '\\n'))) for r in inputs)
        limit = '\n交付长度硬约束：只挑最有代表性的最多8张卡，每卡不超过500中文字；最多6个同学问答，每案不超过200字；黑话最多12项，只列term和refs，不定义含义；deferred最多6项。所有数组有限，合计JSON不超过18000字。不复写输入，不逐条列举无关发言，不重复卡片。' if bounded else ''
        result, usage = call(SYSTEM + limit + '\nOwner带教（最高解释优先级）：\n' + owner, content, max_tokens=48000, model_id=PRO_MODEL)
        payload = dict(model=PRO_MODEL, started_at=started, generated_at=datetime.now(TZ).isoformat(), usage=usage,
                       quote_errors=None, result=result)
        # Preserve the paid answer before schema handling can fail.
        write(target,payload)
        lookup = {r['ref']:r for r in inputs}
        errors = []
        for card in records(result.get('cards', [])):
            for q in card.get('quotes', []):
                source = lookup.get(q.get('ref'))
                if not source or source['speaker'] != 'J' or q.get('quote','') not in source['text'] or q.get('published_at') != source['published_at']:
                    errors.append(dict(card=card.get('id'), quote=q))
        payload['quote_errors']=errors
        write(target, payload)
        print(json.dumps(dict(month=month, cards=len(result.get('cards', [])), quote_errors=len(errors), usage=usage)), flush=True)
    except Exception as e:
        if getattr(e,'partial_text',None):
            (OUT/f'partial-{suffix}.txt').write_text(e.partial_text,'utf8')
        write(failure, dict(started_at=started, failed_at=datetime.now(TZ).isoformat(), error_type=type(e).__name__,
                            input_refs=[r['ref'] for r in inputs],
                            details=getattr(e, 'details', {})))
        print(json.dumps(dict(month=month, status='failed_no_automatic_retry', error_type=type(e).__name__)), flush=True)
        raise


def forecasts():
    """Reuse existing annotations as hypotheses, preserving publication clocks."""
    native = {r['gid']+':'+r['id']:r for r in jsonl(HERE/'data/chat_all.jsonl') if r['sender_uid']==UID}
    available = datetime.now(TZ).isoformat()
    rows = []
    for path in sorted((HERE/'labels').glob('*.json')):
        label = json.loads(path.read_text('utf8'))
        for n, item in enumerate(label.get('可检验预判',[]),1):
            sources = [native[k] for k in item.get('source_ids',[]) if k in native]
            if not sources:
                continue
            # A multi-message interpretation cannot predate its final supporting message.
            published = max(stamp(r['time']) for r in sources).astimezone(TZ).isoformat()
            rows.append(dict(id=f'J-{path.stem}-{n:03}',speaker='J',published_at=published,
                             generated_at=available,available_at=available,
                             source_ids=item.get('source_ids',[]),
                             original_messages=[dict(published_at=stamp(r['time']).astimezone(TZ).isoformat(),text=r['text']) for r in sources],
                             target=item.get('target'),claim=item.get('claim'),horizon=item.get('horizon'),
                             annotation_model=label.get('model'),status='待Owner释义及行情对齐',
                             outcome=None,outcome_note='仅复用已有标注；未把发言视为成交，未填未经结算的对错。'))
    OUT.mkdir(parents=True,exist_ok=True)
    with (OUT/'马前炮候选.jsonl').open('w',encoding='utf8') as f:
        for row in rows:
            f.write(json.dumps(row,ensure_ascii=False)+'\n')
    print(json.dumps(dict(candidates=len(rows),source='existing dated labels',new_model_calls=0)),flush=True)


def reading():
    """Owner teaching sheet; quotations are evidence, meanings stay unconfirmed."""
    rows = list(jsonl(OUT/'马前炮候选.jsonl'))
    by_day = defaultdict(list)
    for r in rows:
        if any(w in str(r.get('claim','')) for w in ('明天','后天','下周','反弹','修复','分歧','跌','上涨','见底')):
            by_day[r['published_at'][:10]].append(r)
    days = sorted(by_day)
    selected = []
    for i in range(min(15,len(days))):
        day = days[round(i*(len(days)-1)/14)]
        candidates = by_day[day]
        r = min(candidates,key=lambda x:abs(sum(len(m['text']) for m in x['original_messages'])-90))
        selected.append(dict(kind='马前炮候选',published_at=r['published_at'],
                             text=' / '.join(dict.fromkeys(m['text'] for m in r['original_messages'])),
                             source_ids=r['source_ids'],original_record=r['id'],
                             question='请界定对象、方向、期限与失效条件；是可检验的判断还是语境表达？'))
    native = [r for r in jsonl(HERE/'data/chat_all.jsonl') if r['sender_uid']==UID and not r.get('forwarded')]
    terms = ['大跌表态','量化模式','不要追高','仓位','空仓','预期差','分歧','高潮','五日线','先手','主线','均线','缩量','买点','预案']
    seen = {r['text'] for r in selected}
    for term in terms:
        candidates = [r for r in native if term in r.get('text','') and 35<=len(r['text'])<=350 and r['text'] not in seen
                      and not re.search(r'维持.{0,15}评级|目标价|高盛|摩根|研报摘要',r['text'])]
        candidates.sort(key=lambda r:(-sum(w in r['text'] for w in ['因为','所以','如果','就是','不要','模式','阶段','环境','只要','买','卖']),stamp(r['time'])))
        if not candidates:
            continue
        r=candidates[0];seen.add(r['text'])
        selected.append(dict(kind='经验分享候选',published_at=stamp(r['time']).astimezone(TZ).isoformat(),
                             text=r['text'],source_ids=[r['gid']+':'+r['id']],
                             question=f'原句涉及“{term}”：请解释其具体对象、适用环境、触发与失效。'))
    if len(selected)!=30:
        raise ValueError(f'30条代表材料未凑齐：{len(selected)}；不以重复句填数')
    for i,r in enumerate(selected,1):r['number']=i
    write(OUT/'带读30条.json',dict(generated_at=datetime.now(TZ).isoformat(),owner_explanations_received=False,records=selected))
    md=['# 带读30条：请Owner讲给交易员听','',
        '这是15条马前炮候选与15条经验分享原句，均未当作已确认解释或已应验信号。时间为北京时间；跨句判断采用最后一条支撑原话的时间，不能提前使用。',
        '','请逐条讲清：在说谁、希望交易员做哪个决定、什么情况下成立、什么情况下失效。讲解写入 `trader/带教/J解读本.md` 后才作为解释依据。',
        '',f'本页生成于 {datetime.now(TZ).isoformat()}。长句在表中节选；逐条全文、原消息ID及提问在 `j-brain/data/methods/带读30条.json`。','',
        '| 条 | 类型 | 原话时间 | 原句（长句节选） |','|---:|---|---|---|']
    for r in selected:
        text=r['text'].replace('\n',' ').replace('|','｜')
        excerpt=text if len(text)<=110 else text[:110]+'…'
        md.append(f"| {r['number']:02} | {'马前炮' if r['kind']=='马前炮候选' else '经验'} | {r['published_at'][5:19].replace('T',' ')} | {excerpt} |")
    (HERE/'methods/带读30条.md').write_text('\n'.join(md)+'\n','utf8')
    glossary=[]
    for term in ['量化模式','套利','先手','活口','表态','回流','弱转强','高潮','分歧','退潮','一字','深水','地板','中军','卡位','穿越','冰点','做T','右侧','左侧',
                 '二分','2分','1分','队友','补票','杂毛','反杀板','0轴','1c','1','池子','汪汪队','反核','翘板']:
        hits=[r for r in native if (r.get('text','').strip()=='1' if term=='1' else term in r.get('text','') and 8<=len(r['text'])<=220)]
        if not hits:continue
        r=sorted(hits,key=lambda r:stamp(r['time']))[0]
        glossary.append(dict(term=term,status='待Owner确认',meaning=None,published_at=stamp(r['time']).astimezone(TZ).isoformat(),
                             original=r['text'],source_id=r['gid']+':'+r['id']))
    write(OUT/'黑话词典.json',glossary)
    md=['# 黑话词典初稿','',
        '全部条目均为 **待Owner确认**。只记录J实际用词和原句，不按常见股市含义替J解释；Owner确认后再填释义、适用条件与反例。','',
        '| 用词 | 状态 | 首条所选原句时间 | 原句（长句节选） | Owner释义 |','|---|---|---|---|---|']
    for r in glossary:
        text=r['original'].replace('\n',' ').replace('|','｜')
        md.append(f"| {r['term']} | 待Owner确认 | {r['published_at'][5:19].replace('T',' ')} | {text[:120]}{'…' if len(text)>120 else ''} | 待填写 |")
    (HERE/'methods/黑话词典.md').write_text('\n'.join(md)+'\n','utf8')
    print(json.dumps(dict(reading=len(selected),glossary=len(glossary),owner_confirmed=0)),flush=True)


def render():
    """Deliver reviewed quotations; preserve the original paid responses unchanged."""
    generated=datetime.now(TZ).isoformat()
    evidence = {r['ref']:r for r in json.loads((OUT/'evidence.json').read_text('utf8'))}
    def original(ref):
        r=evidence[ref]
        return re.split(r'\n\[(?:自动语音转写|既有图像描述)',r['text'])[0]
    cards=[];cases=[];corrections=[];rejected=[]
    for path in sorted(OUT.glob('draft-*.json')):
        doc=json.loads(path.read_text('utf8'))
        if path.stem+'-bounded' in {p.stem for p in OUT.glob('draft-*.json')}:
            continue
        for c in records(doc['result'].get('cards',[])):
            accepted=[]
            for q in c.get('quotes',[]):
                source=evidence.get(q.get('ref'))
                if not source or source['speaker']!='J' or not q.get('quote'):
                    rejected.append(q);continue
                text=original(q['ref'])
                if q['quote'] not in text:
                    if re.sub(r'\s+','',q['quote'])==re.sub(r'\s+','',text):
                        corrections.append(dict(kind='restore_original_whitespace',before=q.copy()))
                        q['quote']=text
                    else:
                        rejected.append(q);continue
                if q.get('published_at')!=source['published_at']:
                    corrections.append(dict(kind='restore_source_timestamp',before=q.copy()))
                    q['published_at']=source['published_at']
                accepted.append(q)
            if not 1<=len(accepted)<=3:
                rejected.append(dict(card=c.get('id'),reason='not 1–3 source-verified quotes'));continue
            c['quotes']=accepted
            c['model_generated_at']=doc['generated_at']
            c['generated_at']=generated;c['available_at']=generated
            c['model']=doc['model'];c['owner_confirmed']=False
            c['card_id']='j-'+c['id'].replace('_','-')
            # Editorial corrections follow the cited source, not an inferred
            # definition of slang, an account classification or a performance claim.
            if c['id']=='fan-he-floor-buy':
                c['position']='原话为“1c不到”；c的单位与边界待Owner确认，不转换为10%上限。'
            if c['id']=='er-fen-ma5-ma10':
                c['trigger']='板块“二分”（含义待Owner确认）；原话对象为2进3失败的分支核心，观察MA5/MA10。'
            if c['id']=='bottom-zone-dip-t':
                c['name']='急跌与缓跌分开安排，抄底与做T分开'
                c['buy']='原话以588170为案例：快跌急跌考虑加；慢跌缓跌到14点40多再找低点。'
                c['draft']['entry']='以原话588170为案例设计条件；做T须已有可卖旧仓，不能当日卖出刚买入的份额。'
            if c['id']=='friday-new-theme':
                c['sell']='J说周一有高溢价；本卡统一卖出时点未说明。周一兑现只列为待测草案。'
            if c['id']=='second-strengthening-theme':
                for f in c.get('failures',[]):
                    f['description']='J提到两日首个题材表现不佳作为解释，未构成总体胜率验证。'
            if c['id']=='risk-bottom-line-3674':
                c['contradictions']=[dict(refs=['E06974','E07501'],description='10月19日“破了清仓”与10月22日“回到熊市打法、盘中看到了再做”并列保留；不能据此推断分账户处理。')]
                c['draft']['unresolved_parameters']='“破”是盘中还是收盘未统一；适用持仓范围与仓位比例未说明。'
                c['limits']='3674是当时行情的具体底线，不写成永久点位规则；不甄别或推定J的账户。'
            if c['id'] in ('volume-position-signal','broken-chart-memory','profit-diffusion-path'):
                c['destination']='环境报告建议'
            if c['id'] in ('secondary_opportunity_needs_cost_efficiency','plan_and_intraday_response',
                            'batch_entry_first_move','sell_in_stages_hangdian'):
                c['destination']='守则建议'
            merge_into={'er-fen-ma5-ma10':'quant_ma5_ma10_pullback','limit-chase-price':'no_chase_high'}.get(c['id'])
            if merge_into:
                base=next((x for x in cards if x['id']==merge_into),None)
                if base:
                    if merge_into=='quant_ma5_ma10_pullback':
                        base['quotes']=[base['quotes'][0],*c['quotes'][:2]]
                        base['contradictions'].append(dict(refs=['E04350','E06618'],description='9月4日讲量化调整的MA5/MA10；10月14日补充分支核心、2进3失败的具体筛选。“二分”仍待Owner确认，不能把10月场景当成所有均线买点的统一前提。'))
                    else:
                        base['quotes']=[*base['quotes'][:2],c['quotes'][-1]]
                        base['contradictions'].append(dict(refs=['E05023','E06085'],description='9月11日称行情差时-5也算追高；10月8日另给新题材日内3以内、埋伏-3以下的口径。环境和机会类型不同，不能合成永久涨跌幅门槛。'))
                    base['programmable']=True
                    base['model_generated_at']=max(base['model_generated_at'],c['model_generated_at'])
                    base['destination']='模式库'
                    base.setdefault('variants',[]).append(dict(name=c['name'],draft=c['draft'],limits=c['limits']))
                    base['evidence_refs'].extend(c.get('evidence_refs',[]))
                    continue
            # Keep separate uses of an MA as one card with dated evidence.
            if c['id']=='ma_line_selection':
                base=next((x for x in cards if x['id']=='quant_ma5_ma10_pullback'),None)
                if base:
                    base['quotes']=[base['quotes'][0],*c['quotes'][:2]]
                    base['contradictions'].extend(c.get('contradictions',[]))
                    base['variants']=[dict(name=c['name'],draft=c['draft'],limits=c['limits'])]
                    continue
            cards.append(c)
        for case in doc['result'].get('discussion_cases',[]):
            qrefs=case.get('question_refs') or re.findall(r'E\d+',case.get('question_ref',''))
            arefs=case.get('answer_refs') or re.findall(r'E\d+',case.get('answer_ref',''))
            qs=[r for r in qrefs if r in evidence and evidence[r]['speaker']=='member']
            ans=[r for r in arefs if r in evidence and evidence[r]['speaker']=='J']
            if qs and ans:
                case['question_refs']=qs;case['answer_refs']=ans
                if all(original(r).strip()=='1' for r in ans):
                    case['j_correction']='J在该段只回复“1”；指向与含义待Owner确认，不能据此生成交易动作。'
                    case['trader_lesson']='先确认回复对象和含义，不能把单字回复自动解释成买卖指令。'
                case['case_kind']='跨段对照' if (max(stamp(evidence[r]['published_at']) for r in ans)-min(stamp(evidence[r]['published_at']) for r in qs)).days else '同段对话'
                case['generated_at']=doc['generated_at'];cases.append(case)
    if not cards:
        raise ValueError('No reviewed Pro cards to deliver')
    write(OUT/'accepted_cards.json',dict(cards=cards,discussion_cases=cases,quote_corrections=corrections,rejected_quotes=rejected))
    counts=defaultdict(int)
    for c in cards:counts[c.get('destination','待分流')]+=1
    md=['# J经验库：第一批','',
        f'本批{len(cards)}张经验卡、{len(cases)}个同学问答案例，归纳使用普通 mimo-v2.6-pro。最直接的决定改进是：先有预案再出手、低吸看结构、仓位随风险承受能力安排、看盘先核事实。它们还没有结算成绩。',
        '',f'本页整理时间：{generated}。每卡原话时间与实际生成/可用时间分列；历史原话不等于规则当时已经存在。全部卡片待Owner带读，守则修改只作建议；规则草稿交inbox后由评分负责人定义、考试。',
        '',f'分流：'+ '；'.join(f'{k}{v}张' for k,v in counts.items())+'。',
        '', '马前炮：已复用52日标注中的517条候选，见 `data/methods/马前炮候选.jsonl`；预测时间取原消息，跨句解释不早于最后一条支撑消息。未甄别账户或成交，未另算命中率；分钟走势由行情负责人继续对齐。',
        '', '同学判断：本地另列3名持续发言同学的11条未来判断候选，见 `data/methods/同学判断候选.jsonl`。只以至少3日有分析句筛入观察，未认定谁长期有见地，也未另建预测者。',
        '', '带教入口：`methods/带读30条.md`、`methods/黑话词典.md`。尚未收到Owner确认释义；收到后先读 `trader/带教/J解读本.md` 再更新判断。',
        '', '材料边界：330段教学候选、114条关键词及各前后10条、既有语音/图像描述已建立证据索引。8月整批遇接口过滤，未重发；11月首次输出截断，限量重做。这里交付已经完成且核到原话的批次，未覆盖的部分不算已经学完。',
        '', '媒体：7段已有本地视频均为短片/调侃；3个缺失视频定向补采返回0条。8条原始B站分享消息对应2个J动态、2个第三方硬件视频（短链接存在重复）；第三方视频已本地Whisper转写、看关键帧，不冒充J本人教学。9月30日承诺的“新版焚诀”教学原件尚未找到。',
        '', '以下“归纳”是Pro提出的经验解释；“J原话”逐字核对来源。原话中的收益和看法按J自述保留，不写成我们的实测结果。','']
    def plain(value):
        if isinstance(value,list):return '；'.join(plain(x) for x in value) if value else '未说明'
        if isinstance(value,dict):return '；'.join(f'{k}：{plain(v)}' for k,v in value.items())
        text=str(value) if value not in (None,'') else '未说明'
        # Keep source IDs with the quotations; prose reads as prose.
        text=re.sub(r'[（(](?:见)?E\d{4,6}(?:[、,\-—]E?\d{4,6})*[)）]','',text)
        return text
    for i,c in enumerate(cards,1):
        md += ['---','',f"## {i:02}｜{c['name']}",'',f"改善的决定：{c['decision_helped']}。去向：{c.get('destination','待分流')}。",'',
               f"原答最晚生成：{c['model_generated_at']}；本卡整理/可用：{c['available_at']}。卡号：{c['card_id']}。",'','J原话：','']
        for q in c['quotes']:
            md += [f"> {q['published_at']}（{q['ref']}）：{q['quote']}",'']
        env=c.get('environment',{})
        md += [f"归纳环境：情绪—{env.get('emotion','未说明')}；指数—{env.get('index','未说明')}；主线—{env.get('mainline','未说明')}。",'',
               f"触发：{plain(c.get('trigger'))}",f"买：{plain(c.get('buy'))}",f"卖：{plain(c.get('sell'))}",f"仓位：{plain(c.get('position'))}",'']
        failures=[]
        for f in c.get('failures',[]):
            ref=f.get('ref');src=evidence.get(ref,{})
            failures.append(f"{src.get('published_at',f.get('published_at','时间待核'))} {f.get('description','')}（{ref}，J自述/案例，非实测）")
        md += ['失败/反例：'+('；'.join(failures) if failures else '本批未见J说明。'),'']
        differences=[]
        for v in c.get('contradictions',[]):
            dates='、'.join(evidence[r]['published_at'] for r in v.get('refs',[]) if r in evidence)
            differences.append(v.get('description','')+'（'+dates+'）')
        md += ['不同说法与边界：'+('；'.join(differences) if differences else '本批未见需并列的说法。'),'']
        draft=c.get('draft',{})
        md += ['程序化草稿：触发—'+plain(draft.get('trigger'))+'；入场—'+plain(draft.get('entry'))+'；退出—'+plain(draft.get('exit_rules')), 
               '定义缺口：'+plain(draft.get('unresolved_parameters')),
               '适用边界：'+plain(c.get('limits')),'']
        for v in c.get('variants',[]):
            md += ['同类口径合并：'+v['name']+'；'+v['limits'],'']
    md += ['---','','## 同学讨论与问答：已核出处的案例','']
    for i,case in enumerate(cases,1):
        md += [f"### 案例{i:02}｜{case['case_kind']}",'']
        for label,refs in [('同学原话',case['question_refs']),('J相关原话',case['answer_refs'])]:
            for ref in refs:
                s=evidence[ref];text=original(ref)
                if re.fullmatch(r'\[(?:图片|语音|回复消息)[^\]]*\]',text.strip()):
                    text='原件为媒体，本页不将既有图像描述当作逐字问答。'
                md += [f"{label} {s['published_at']}（{ref}）：{text}",'']
        md += ['归纳：'+plain(case.get('误区') or case.get('misconception')),
               '问答解释（待Owner确认）：'+plain(case.get('j_correction') or case.get('J如何纠正')),
               '给交易员的建议：'+plain(case.get('trader_lesson') or case.get('交易员应学什么')),
               '状态：待Owner带读；问答可能跨时段，原始时间如上，不视为即时一对一回复。','']
    (HERE/'methods/J经验库.md').write_text('\n'.join(md)+'\n','utf8')
    # Inbox contains proposals only; the active playbook loader reads its root.
    import yaml
    inbox=HERE.parent/'trader/playbook/inbox';inbox.mkdir(parents=True,exist_ok=True)
    selected={'plan_and_intraday_response':'j-plan-membership-gate','quant_ma5_ma10_pullback':'j-quant-ma5-ma10',
              'no_chase_high':'j-price-entry-bounds','friday-new-theme':'j-friday-new-theme',
              'second-strengthening-theme':'j-second-strengthening-theme',
              'bottom-zone-dip-t':'j-bottom-zone-dip-t','fan-he-floor-buy':'j-floor-buy'}
    for c in cards:
        if c['id'] not in selected:continue
        gate=c['id']=='plan_and_intraday_response'
        rule=dict(version='j-learning-proposal-20261106',pattern_id=selected[c['id']],name=c['name'],
                  status='proposal_not_active',sleeve='short',source_card_id=c['card_id'],
                  source_published_at=[q['published_at'] for q in c['quotes']],
                  source_generated_at=c['model_generated_at'],generated_at=generated,available_at=generated,
                  source_library='j-brain/methods/J经验库.md',model=c['model'],owner_confirmed=False,
                  development=None,exam=None,
                  parameter_policy='#29-5: prior three years then following quarter; undefined J parameters remain null; no performance claim',
                  trigger=({'entry_style':'chase','symbol_in_dated_plan':False} if gate else {'candidate_pool':'point-in-time quant stock pool, definition pending','moving_averages':[5,10],'structure':'adjustment toward moving average; rebound then second decline not covered'}),
                  entry='require_recorded_plan_update_before_chase' if gate else 'intraday_limit_pending_definition',
                  max_open_gap=None,max_holding_sessions=None,take_profit_pct=None,stop_loss_pct=None,target_weight=None,
                  fee_per_side=.001,entry_opening_limit='void',
                  exit_clock='inherit originating trade plan; A-share T+1; apply #29-4 before any replay',
                  exit_rules=[] if gate else ['not supplied by J; inherit only after explicit research definition'],
                  requires=['dated plan and its actual available_at','recorded intraday plan amendments'] if gate else ['point-in-time stock pool','intraday bars','Owner definition of adjustment and quant stock','exit and position definitions'],
                  unresolved_parameters=c['draft'].get('unresolved_parameters'),
                  evaluation_scope='plan compliance gate, not standalone return strategy' if gate else 'setup proposal; no filled orders until definitions and rolling exam')
        if c['id']=='quant_ma5_ma10_pullback':
            rule['related_existing_pattern']='mainline-ma-pullback'
        elif not gate:
            rule['trigger']={'description':c['draft'].get('trigger'),'definitions_complete':False}
            rule['requires']=c['draft'].get('requires')
            rule['entry']=c['draft'].get('entry')
            rule['exit_rules']=[c['draft'].get('exit_rules')]
            rule['unresolved_parameters']=c['draft'].get('unresolved_parameters')
            rule['evaluation_scope']='dated scenario proposal; definitions and rolling exam required; never presume performance'
        if c['id']=='no_chase_high':
            rule['trigger']={'scenario_date':'2026-10-08','new_theme_intraday_max_return':.03,'ambush_max_return':-.03,'return_reference':None,'environment_definition':None}
            rule['entry']='conditional price filter only; define return reference and scenario before replay'
        if c['id']=='fan-he-floor-buy':
            rule['target_weight']=None
            rule['position_note']='1c不到：单位和边界待Owner确认，不能转写为10%'
        (inbox/(rule['pattern_id']+'.yaml')).write_text(yaml.safe_dump(rule,allow_unicode=True,sort_keys=False),'utf8')
    print(json.dumps(dict(cards=len(cards),cases=len(cases),quote_corrections=len(corrections),rejected_quotes=len(rejected),destinations=counts),ensure_ascii=False),flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('videos','public-videos','prepare','draft','capture-media','forecasts','reading','render'))
    parser.add_argument('--month')
    parser.add_argument('--bounded',action='store_true')
    parser.add_argument('--retry-schema',action='store_true')
    args = parser.parse_args()
    {'videos':videos, 'public-videos':lambda:videos(True), 'prepare':prepare, 'draft':lambda:draft(args.month,args.bounded,args.retry_schema), 'capture-media':capture_media, 'forecasts':forecasts,'reading':reading,'render':render}[args.action]()
