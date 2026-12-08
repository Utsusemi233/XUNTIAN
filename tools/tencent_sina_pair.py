"""One new research pair using existing Sina capture + explicit Tencent bands.

This is a source-integration probe. It does not register an execution codec,
alter a model or freeze, call an account, retry, or schedule another request.
"""
from datetime import datetime, timedelta
from decimal import Decimal
import argparse,json
from pathlib import Path
import sys

import tencent_daily_bands as tencent

sys.path.insert(0,str(tencent.WORKSPACE/'private/runtime/PaperTradingLab/src'))
from paperlab.capture import capture_once
from paperlab.forward import ReceiptReader
from paperlab.source_contracts import sina_book,raw_entity
from paperlab.market_rules import normal_limit_rule


def compare_fields(sina_row, bands, band_received, book_received, target, maximum_age=120):
    """Keep both source clocks and corroborate the same reference and rule."""
    source=datetime.fromisoformat(bands['sourceTime'])
    if (source>band_received or max(band_received,book_received)>target
            or source.date()!=target.date()
            or (target-source).total_seconds()>maximum_age):
        raise ValueError('TENCENT_SOURCE_CLOCK_NOT_QUALIFIED_FOR_NEW_PAIR')
    if abs((band_received-book_received).total_seconds())>10:
        raise ValueError('CROSS_SOURCE_RECEIPT_JOIN_TOO_WIDE')
    previous=Decimal(str(sina_row['pre_close']))
    if previous!=Decimal(bands['previousCloseObserved']):
        raise ValueError('CROSS_SOURCE_REFERENCE_CLOSE_MISMATCH')
    symbol=sina_row['ts_code'].replace('.SH','.XSHG').replace('.SZ','.XSHE')
    upper,lower=normal_limit_rule(symbol).bands(sina_row['pre_close'])
    if (Decimal(bands['priceCeilingObserved']),Decimal(bands['priceFloorObserved']))!=(Decimal(str(upper)),Decimal(str(lower))):
        raise ValueError('NONSTANDARD_OR_EXRIGHTS_REFERENCE_BAND')
    row=dict(sina_row,high_limit=float(upper),low_limit=float(lower),
             bandBasis='TENCENT_EXPLICIT_BANDS_CORROBORATED_WITH_SINA_REFERENCE_AND_NORMAL_RULE')
    return row


def read_pair(sina_ref,tencent_ref,symbol,target):
    reader=ReceiptReader(target)
    row,book_received,book_source=sina_book(reader,sina_ref,symbol,target,120)
    record,band_received=reader.load(tencent_ref,'TENCENT_HS_DAY_BANDS_RESEARCH')
    code=('sh' if symbol.endswith('.XSHG') else 'sz')+symbol[:6]
    if (record.get('url')!='https://qt.gtimg.cn/q='+code
            or record.get('sourcePolicyVersion')!=tencent.POLICY
            or record.get('httpStatus')!=200
            or record.get('transport',{}).get('exitCode')!=0
            or record.get('transport',{}).get('sslVerifyResult')!=0):
        raise ValueError('TENCENT_SOURCE_IDENTITY_OR_TRANSPORT_MISMATCH')
    bands=tencent.parse_daily_bands(raw_entity(record),code,band_received)
    row=compare_fields(row,bands,band_received,book_received,target)
    return {'row':row,'sourceClocks':{'sina':book_source.isoformat(),'tencent':bands['sourceTime']},
            'receiptClocks':{'sina':book_received.isoformat(),'tencent':band_received.isoformat()},
            'readerUsed':reader.used,'executionEligible':False,'modelCodecRegistered':False,
            'tickFreshnessForExistingL1ModelQualified':False,'cacheLifetimeQualified':False}


def run(symbol,output):
    if not tencent.SYMBOL.fullmatch(symbol):raise ValueError('UNSUPPORTED_SYMBOL')
    started=datetime.now(tencent.TZ)
    directory=output/started.strftime('%Y%m%dT%H%M%S%f%z');directory.mkdir(parents=True,exist_ok=False)
    report={'startedAt':started.isoformat(),'symbol':symbol,'maximumSourceRequests':2,
            'sourceRequests':0,'retryCount':0,'accountTouched':False,'executionEligible':False,
            'adapterSHA256':tencent.digest(Path(__file__).read_bytes()),
            'tencentAdapterSHA256':tencent.digest(Path(tencent.__file__).read_bytes())}
    try:
        tp,tc=tencent.capture(symbol,directory/'tencent');report['sourceRequests']+=1
        report['tencentCapture']={'path':str(tp),'sha256':tencent.digest(tp.read_bytes())}
        if not tc['dataAcquired']:raise ValueError('TENCENT_SOURCE_FAILED_NO_RETRY')
        native_symbol=symbol[2:]+('.XSHG' if symbol.startswith('sh') else '.XSHE')
        group=capture_once(native_symbol,datetime.now(tencent.TZ).isoformat(),directory/'sina','book')
        report['sourceRequests']+=group['requests']
        report['sinaCapture']=group['refs']['book']
        target=datetime.now(tencent.TZ)
        report['sourceCheckTargetAt']=target.isoformat()
        report['corroborated']=read_pair(report['sinaCapture'],report['tencentCapture'],native_symbol,target)
        report['status']='NEW_PAIR_RESEARCH_CORROBORATION_PASSED_NOT_MODEL_ADOPTED'
    except Exception as exc:
        report.update(status='NEW_PAIR_FAILED_NO_RETRY',errorType=type(exc).__name__,reason=str(exc)[:250])
    report['completedAt']=datetime.now(tencent.TZ).isoformat()
    path=directory/'pair.json';tencent._write_new(path,report)
    return path,report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--symbol',required=True);p.add_argument('--output-dir',type=Path,required=True)
    a=p.parse_args();path,report=run(a.symbol,a.output_dir)
    print(json.dumps({'out':str(path),'status':report['status'],'sourceRequests':report['sourceRequests'],'executionEligible':False},ensure_ascii=False))
    raise SystemExit(0 if 'PASSED' in report['status'] else 2)
