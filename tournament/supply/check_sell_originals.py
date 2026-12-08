"""Read the already identified sell-plan issuer originals, without paid data."""
from pathlib import Path
import json,re
import pandas as pd
import requests
from pypdf import PdfReader

HERE=Path(__file__).resolve().parent
rows=pd.read_csv(HERE/'observed-plan-inventory.csv.gz',dtype={'id':str})
rows=rows[(rows.source=='B_500_first3pages')&(rows.category=='减持')]
(HERE/'sell-original-pdf').mkdir(exist_ok=True);(HERE/'sell-original-text').mkdir(exist_ok=True)
out=[]
for r in rows.itertuples():
    pdf=HERE/'sell-original-pdf'/f'{r.id}.pdf';dest=HERE/'sell-original-text'/f'{r.id}.json'
    try:
        if not pdf.exists():
            response=requests.get(r.url,headers={'User-Agent':'Mozilla/5.0'},timeout=(8,40))
            response.raise_for_status()
            if not response.content.startswith(b'%PDF'):raise ValueError('not PDF')
            pdf.write_bytes(response.content)
        if not dest.exists():
            reader=PdfReader(str(pdf))
            pages=[{'page':i+1,'text':p.extract_text() or ''} for i,p in enumerate(reader.pages)]
            dest.write_text(json.dumps({'pages':pages},ensure_ascii=False),encoding='utf8')
        pages=json.loads(dest.read_text(encoding='utf8'))['pages'];candidates=[]
        for page in pages:
            text=re.sub(r'\s+','',page['text'])
            for m in re.finditer(r'不超过|不高于|上限|减持价格|价格区间|拟减持',text):
                context=text[max(0,m.start()-45):m.start()+110]
                if re.search('股|元|价格',context):candidates.append({'page':page['page'],'text':context})
        out.append(dict(id=r.id,symbol=r.symbol,title=r.title,url=r.url,status='ok',pages=len(pages),
                        repeat='再次披露' in r.title,candidates=candidates))
    except Exception as error:
        out.append(dict(id=r.id,symbol=r.symbol,title=r.title,url=r.url,status=type(error).__name__))
(HERE/'sell-original-candidates.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf8')
print('downloaded',sum(x['status']=='ok' for x in out),'of',len(out),'repeat_titles',sum(x.get('repeat',False) for x in out),flush=True)
