"""Build appendix-seven second-batch previews for the next exam only."""
from pathlib import Path
import argparse,json,sys
from datetime import datetime,timedelta
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1];sys.path[:0]=[str(HERE),str(WORK)]
from model_exam_minutes import named_bundle
from observation import atomic_json
from training_account import TZ
from trader.additional_context import build as shared_context

OUT=HERE/'daily_exam_v2/model-v31-real-supp7-next-inputs'

def build(day,symbols):
    bundle=named_bundle();t=bundle['days'].index(day);decision=(datetime.fromisoformat(bundle['execution_calendar'][t+1])-timedelta(days=1)).replace(hour=21,minute=5,tzinfo=TZ).isoformat()
    result=shared_context(bundle,t,symbols,decision)
    result['scope']='第二批下一轮输入预览；未注入正在运行的supp7冻结输入，做T另走实际账本控制器'
    OUT.mkdir(parents=True,exist_ok=True);atomic_json(OUT/(day+'.json'),result);return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--day',default='2026-01-05');p.add_argument('--symbols',nargs='+',default=['SZ300058','SZ002347','SH603278']);a=p.parse_args()
    result=build(a.day,a.symbols);print(json.dumps(dict(day=a.day,attributes=len(result['attributes']),analogues=result['analogues']['rows'],futures=result['futures'],northbound=result['northbound']),ensure_ascii=False))
