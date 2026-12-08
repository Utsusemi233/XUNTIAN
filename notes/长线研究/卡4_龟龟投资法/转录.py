"""Use the six public episodes in the creator's collection; transcribe locally."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import os, sys, json, requests, re, time
OUT=Path(__file__).resolve().parent
B=OUT.parents[2]/'private/research/tool-assessment/20261104_qq922829084/bilibili_learning'
sys.path.insert(0,str(B/'av_compat'))
MEDIA=Path.home()/'Documents/videos/龟龟投资组合理论'
TRANS=OUT/'转录'
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36'
def page(bid):
    url='https://www.bilibili.com/video/'+bid+'/'
    r=requests.get(url,headers={'User-Agent':UA},timeout=30);r.raise_for_status()
    def js(name):
        marker='window.'+name+'='
        start=r.text.index(marker)+len(marker)
        return json.JSONDecoder().raw_decode(r.text[start:])[0]
    return url,js
from yt_dlp.extractor.bilibili import BiliBiliIE
from threading import local
streamlist=local()
extract_formats=BiliBiliIE.extract_formats
def retain_sources(self,playinfo,*args,**kwargs):
    streamlist.audio=(playinfo.get('dash') or {}).get('audio',[])
    return extract_formats(self,playinfo,*args,**kwargs)
BiliBiliIE.extract_formats=retain_sources
def prepare(ep):
    bid=ep['bvid'];audio=MEDIA/(bid+'.m4a')
    if audio.exists():return audio
    url,js=page(bid);vd=js('__INITIAL_STATE__')['videoData']
    if vd['owner']['name']!='史诗级韭菜': raise ValueError('作者不符')
    from yt_dlp import YoutubeDL
    opts=dict(format='ba/b',noplaylist=True,quiet=True,noprogress=True,socket_timeout=25)
    with YoutubeDL(opts) as ydl:
        info=ydl.extract_info(url,download=False)
    headers=info['http_headers']
    stream=next(a for a in streamlist.audio if str(a['id'])==info['format_id'])
    sources=[*(stream.get('backupUrl') or []),info['url']]
    source_no=0
    # The CDN truncates long responses. Each validated byte range can be retried independently.
    part=audio.with_suffix('.ranges'); pos=part.stat().st_size if part.exists() else 0
    total=None
    with requests.Session() as session, part.open('ab') as out:
        while total is None or pos<total:
            for attempt in range(6):
                size=512*1024//(2**attempt)
                stop=pos+size-1 if total is None else min(total-1,pos+size-1)
                try:
                    with session.get(sources[source_no%len(sources)],headers={**headers,'Range':f'bytes={pos}-{stop}'},timeout=(8,12),stream=True) as resp:
                        resp.raise_for_status()
                        bounds=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',resp.headers.get('Content-Range',''))
                        if not bounds or int(bounds[1])!=pos:raise IOError('范围响应不符')
                        total=int(bounds[3])
                        for chunk in resp.iter_content(16384):
                            if pos+len(chunk)>int(bounds[2])+1:raise IOError('范围超出')
                            out.write(chunk);pos+=len(chunk)
                        if pos!=int(bounds[2])+1:raise IOError('分段提前结束')
                    break
                except (requests.RequestException,OSError):
                    source_no+=1
                    if attempt==5:raise
                    time.sleep(.25)
    part.replace(audio);return audio
def clock(s):
    tenths=int(round(s*10));return f'{tenths//36000:02}:{tenths//600%60:02}:{tenths//10%60:02}.{tenths%10}'
def main():
    MEDIA.mkdir(parents=True,exist_ok=True);TRANS.mkdir(exist_ok=True)
    _,js=page('BV1EDJWzNEXn')
    series=js('__INITIAL_STATE__')['videoData']['ugc_season']
    episodes=[ep for section in series['sections'] for ep in section['episodes']]
    dll=[]
    for folder in ('nvidia/cublas/bin','nvidia/cuda_nvrtc/bin','ctranslate2'):
        d=B/'runtime/Lib/site-packages'/folder
        if d.exists():
            dll.append(os.add_dll_directory(str(d)));os.environ['PATH']=str(d)+os.pathsep+os.environ['PATH']
    from faster_whisper import WhisperModel,BatchedInferencePipeline
    local=next((B/'model_cache').glob('*turbo/snapshots/*/model.bin')).parent
    pipe=BatchedInferencePipeline(model=WhisperModel(str(local),device='cuda',compute_type='float16',local_files_only=True))
    with ThreadPoolExecutor(2) as pool:
        jobs=[pool.submit(prepare,ep) for ep in episodes]
        errors=[]
        for i,(ep,job) in enumerate(zip(episodes,jobs),1):
            bid=ep['bvid'];target=TRANS/(bid+'.txt')
            if target.exists():continue
            try:
                audio=job.result()
                segs,info=pipe.transcribe(str(audio),language='zh',beam_size=3,batch_size=12,vad_filter=True,condition_on_previous_text=False)
                print(i,bid,ep['title'],round(info.duration),flush=True)
                tmp=target.with_suffix('.part')
                with tmp.open('w',encoding='utf8') as f:
                    f.write(ep['title']+'\nhttps://www.bilibili.com/video/'+bid+'/\n')
                    for seg in segs:f.write(f'[{clock(seg.start)}–{clock(seg.end)}] {seg.text.strip()}\n')
                tmp.replace(target)
            except Exception as exc:
                errors.append(bid);print('未完成',bid,type(exc).__name__,str(exc).split(' for url:')[0][:120],flush=True)
        if errors:raise SystemExit('未完成 '+','.join(errors))
if __name__=='__main__':main()

