export function classify(rec){
 const s={transport:rec.error?'FAILED':'COMPLETED',httpStatus:rec.result?.http??null,protocol:'NOT_APPLICABLE',business:'NOT_EVALUATED',nonempty:false,sourceTime:null,dataDates:[],sourceTimeMeaning:null,coverage:'Single bounded response; not full-market coverage',dataAcquired:false};
 if(rec.error){s.reason=rec.error;return s;}
 if(rec.command==='catalog'){s.protocol='SDK_COMPLETED';s.business='CATALOG_ONLY';s.nonempty=!!rec.catalog?.tools?.length;return s;}
 let result=rec.result;
 if(result?.http!==undefined){if(result.http<200||result.http>=300){s.transport='HTTP_ERROR';s.reason='HTTP non-2xx';return s;}result=result.payload;}
 else{s.protocol='SDK_COMPLETED_HTTP_STATUS_NOT_EXPOSED';if(result?.isError||result?.error){s.business='ERROR';return s;}if(result?.structuredContent)result=result.structuredContent;else{const text=(result?.content||[]).filter(x=>x.type==='text').map(x=>x.text).join('\n');try{result=JSON.parse(text);}catch{result={unparsedText:text};}}}
 if(result?.error){s.business='ERROR';return s;}
 const p=rec.provider;
 if(p==='iwencai'){
  s.business=result?.status_code===0?'SUCCESS':'ERROR';s.nonempty=Array.isArray(result?.datas)&&result.datas.length>0;s.rowCount=result?.datas?.length??0;
  s.dataDates=[...new Set((result?.columns||[]).map(x=>x.timestamp).filter(Boolean))];s.sourceTimeMeaning='Column data dates only; QTime is not source publication time';
 }else if(p==='mimo'){
  s.business='SUCCESS';s.modelServiceOutput=Array.isArray(result?.choices);
  s.nonempty=s.modelServiceOutput?result.choices.some(c=>typeof c.message?.content==='string'&&c.message.content.trim().length>0):Array.isArray(result?.data)&&result.data.length>0;
  if(s.modelServiceOutput){s.finishReasons=result.choices.map(c=>c.finish_reason??null);s.outputTruncated=s.finishReasons.includes('length');s.outputComplete=result.choices.length>0&&s.finishReasons.every(x=>x==='stop');s.usableCompleteOutput=s.nonempty&&s.outputComplete;s.tokenUsage=result.usage??null;}
  s.sourceTimeMeaning='Model generation/catalog; not a market fact source';s.dataAcquired=false;return s;
 }else if(p==='eastmoney'){
  s.business=Array.isArray(result?.data)?'SUCCESS':'ERROR';s.nonempty=(result?.data||[]).some(t=>Array.isArray(t.items)&&t.items.length>0);
  s.dataDates=[...new Set((result?.data||[]).flatMap(t=>(t.columns||[]).flatMap(v=>String(v).match(/\d{4}-\d{2}-\d{2}/g)||[])))];s.sourceTimeMeaning='Data date text available; precise publication time unknown';
 }else if(p==='jin10'){
  s.business=result?.status===200?'SUCCESS':'ERROR';const d=result?.data;s.nonempty=!!d&&typeof d==='object'&&Object.keys(d).length>0;if(Array.isArray(d?.items))s.nonempty=d.items.length>0;if(Array.isArray(d?.klines))s.nonempty=d.klines.length>0;s.sourceTime=d?.time??null;s.sourceTimeMeaning='Provider quote time when supplied; list-item times retained in raw response';
 }else if(p?.startsWith('fuyao')){
  s.business=result?.code===0?'SUCCESS':'ERROR';const d=result?.data;s.nonempty=Array.isArray(d?.item)?d.item.length>0:Array.isArray(d)?d.length>0:!!d&&Object.keys(d).length>0;s.responseAssemblyTimestamp=d?.timestamp??null;s.sourceTimeMeaning='Top-level timestamp unverified; not certified last-trade time';
 }else{s.business='UNSUPPORTED_SCHEMA';}
 s.dataAcquired=s.business==='SUCCESS'&&s.nonempty;return s;
}
