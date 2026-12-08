"""Finite anonymous calls to the already used sources; never touches an account."""
import hashlib
import json
from pathlib import Path
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode

from .replay import dt
from .source_contracts import POLICY
from .storage import TZ, digest, now, write_json


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def capture_once(symbol,end_at,output,kind="bundle"):
    if kind not in ("bundle","minute","book","bands","l1"):
        raise ValueError("UNKNOWN_FINITE_CAPTURE_KIND")
    from .forward import source_code
    code=source_code(symbol);end=dt(end_at).astimezone(TZ)
    directory=Path(output)/now().replace(":","").replace("+","_")
    directory.mkdir(parents=True,exist_ok=False)
    jobs={
        "minute":("https://api.zizizaizai.com/v3/market/kline/minute/"+code,
                  {"freq":"1min","count":"10","start_time":end.strftime("%Y%m%d"),"end_time":end.strftime("%Y%m%d"),"candle_mode":"0"}),
        "book":("https://hq.sinajs.cn/list="+("sh" if symbol.endswith(".XSHG") else "sz")+code[:6],{}),
        "bands":("https://api.zizizaizai.com/v3/market/kline/realtime",{"ts_code":code,"fields":"all"}),
    }
    # L1 consumes the fresh book last. Taking bands after the book adds the
    # inter-request delay to its receipt age before the caller can use it.
    # This only builds a receipt group; source/model/account gates remain.
    names=["bands","book"] if kind=="l1" else list(jobs) if kind=="bundle" else [kind]
    refs={};summaries=[]
    opener=urllib.request.build_opener(NoRedirect())
    for index,name in enumerate(names):
        endpoint,query=jobs[name]
        url=endpoint+("?"+urlencode(query) if query else "")
        record=dict(startedAt=now(),url=url,request=dict(method="GET",endpoint=endpoint,query=query),
                    sourcePolicyVersion=POLICY,retryCount=0,purpose="FINITE_SOURCE_CAPTURE_NOT_AN_EXECUTION_COMMAND")
        headers={"Accept":"application/json, text/plain, */*"}
        if name=="book":headers["Referer"]="https://finance.sina.com.cn/"
        else:headers["sdk-key"]="anonymous"
        try:
            with opener.open(urllib.request.Request(url,headers=headers),timeout=12) as response:
                record["httpStatus"]=response.status;raw=response.read(2_000_001)
            if len(raw)>2_000_000:raise ValueError("SOURCE_BODY_TOO_LARGE")
            raw_path=directory/(name+"_raw.bin")
            raw_path.write_bytes(raw)
            record["rawEntitySha256"]=hashlib.sha256(raw).hexdigest()
            record["rawResponseFile"]={"path":str(raw_path.resolve()),"sha256":record["rawEntitySha256"]}
            if name!="book":record["response"]=json.loads(raw)
            else:record["sourceEncoding"]="gb18030"
        except urllib.error.HTTPError as exc:
            record["httpStatus"]=exc.code;record["errorType"]=type(exc).__name__
        except Exception as exc:
            record["errorType"]=type(exc).__name__;record["error"]=str(exc)[:180]
        record["completedAt"]=now()
        receipt_path=directory/(name+".json");write_json(receipt_path,record)
        refs[name]={"path":str(receipt_path.resolve()),"sha256":digest(receipt_path.read_bytes())}
        summaries.append(dict(kind=name,httpStatus=record.get("httpStatus"),error=record.get("errorType")))
        if record.get("httpStatus") in (401,403,429):break
        if index+1<len(names):time.sleep(2.1)
    output_record=dict(symbol=symbol,endAt=end_at,sourcePolicyVersion=POLICY,requests=len(summaries),summaries=summaries,
                       refs=refs,accountTouched=False,executionAttempted=False)
    if all(k in refs for k in ("minute","book","bands")):
        output_record["observationEntrySkeleton"]={"symbol":symbol,"endAt":end_at,"minuteReceipt":refs["minute"],
            "currentSnapshotReceipt":{"book":refs["book"],"bands":refs["bands"]}}
    if kind=="l1":
        complete=(len(summaries)==2 and all(s["httpStatus"]==200 and not s["error"] for s in summaries))
        output_record.update(receiptGroupComplete=complete,sourceQualification="NOT_EVALUATED",minuteRequested=False)
        if complete:
            output_record["quoteReceipt"]={"book":refs["book"],"bands":refs["bands"]}
    write_json(directory/"capture.json",output_record)
    return dict(output_record,directory=str(directory))
