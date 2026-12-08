const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const asArray = value => Array.isArray(value) ? value : [];
const metadataFields = new Set([
 'timestamp','time','date','date_ms','trade_date','report_date','report_type',
 'code','thscode','ticker','name','id','request_id','message','status','success',
 'total','count','stock_count','has_more','next_cursor','offset','limit','pagination','window','stage',
]);

function hasRows(value) {
 return Array.isArray(value) && value.some(row => {
  if (isObject(row)) return Object.keys(row).length > 0;
  if (Array.isArray(row)) return hasRows(row);
  return row !== null && row !== undefined && (typeof row !== 'string' || row.trim().length > 0);
 });
}

// For object-shaped indicator/auction payloads, identifiers, counts and clocks
// alone are not observations. Zero-valued measurements remain valid data.
function hasSubstance(value, depth = 0) {
 if (depth > 16 || value === null || value === undefined) return false;
 if (Array.isArray(value)) return hasRows(value);
 if (isObject(value)) return Object.entries(value).some(([key, child]) =>
  !metadataFields.has(key) && hasSubstance(child, depth + 1));
 return typeof value === 'string' ? value.trim().length > 0 :
  typeof value === 'number' ? Number.isFinite(value) : typeof value === 'boolean';
}

function hasQuotePrice(value) {
 return (typeof value === 'number' || (typeof value === 'string' && value.trim().length > 0))
  && Number.isFinite(Number(value));
}

function jin10HasData(tool, data) {
 if (tool === 'get_quote') return isObject(data) && hasQuotePrice(data.close);
 if (tool === 'get_kline') return isObject(data) && hasRows(data.klines);
 if (tool === 'list_calendar') return hasRows(data);
 if (['list_flash','list_news','search_flash','search_news'].includes(tool)) {
  return isObject(data) && hasRows(data.items);
 }
 return (isObject(data) || Array.isArray(data)) && hasSubstance(data);
}

function fuyaoDailyDateMetadata(provider, tool, data) {
 const knownHistory =
  (provider === 'fuyao-a-share' && tool === 'get_a_share_prices_historical') ||
  (provider === 'fuyao-a-share-index' && tool === 'get_a_share_index_prices_historical');
 if (!knownHistory || !isObject(data) || data.interval !== '1d' || !Array.isArray(data.item)) return null;
 const rawDates = data.item.map(row => isObject(row) ? row.date_ms : undefined);
 const validDates = rawDates.filter(value => Number.isSafeInteger(value) && Math.abs(value) <= 8640000000000000);
 return {
  dataDates: [...new Set(validDates)],
  dataDatesEncoding: 'unix_epoch_milliseconds',
  dataDatesField: 'data.item[].date_ms',
  dataDateInvalidRows: rawDates.length - validDates.length,
  dataDateMeaning: 'Raw historical daily-bar labels; no timezone conversion; not publication or last-trade time',
 };
}

export function classify(rec) {
 rec = isObject(rec) ? rec : {error:'INVALID_RESEARCH_RECORD'};
 const s = {contractVersion:3,transport:rec.error?'FAILED':'COMPLETED',
  httpStatus:rec.result?.http??null,protocol:'NOT_APPLICABLE',business:'NOT_EVALUATED',
  nonempty:false,sourceTime:null,dataDates:[],sourceTimeMeaning:null,
  coverage:'Single bounded response; not full-market coverage',dataAcquired:false};
 if (rec.error) {s.reason=rec.error;return s;}
 if (rec.command === 'catalog') {
  s.protocol='SDK_COMPLETED';s.business='CATALOG_ONLY';
  s.nonempty=asArray(rec.catalog?.tools).length>0;return s;
 }
 let result = rec.result;
 if (result?.http !== undefined) {
  if (result.http<200 || result.http>=300) {s.transport='HTTP_ERROR';s.reason='HTTP non-2xx';return s;}
  result=result.payload;
 } else {
  s.protocol='SDK_COMPLETED_HTTP_STATUS_NOT_EXPOSED';
  if (result?.isError || result?.error) {s.business='ERROR';return s;}
  if (result?.structuredContent !== undefined && result?.structuredContent !== null) {
   result=result.structuredContent;
  } else {
   const text=asArray(result?.content).filter(x=>x?.type==='text' && typeof x.text==='string')
    .map(x=>x.text).join('\n');
   try {result=JSON.parse(text);} catch {result={unparsedText:text};}
  }
 }
 if (result?.error) {s.business='ERROR';return s;}
 const p=rec.provider;
 if (p === 'iwencai') {
  s.business=result?.status_code===0?'SUCCESS':'ERROR';
  s.nonempty=hasRows(result?.datas);s.rowCount=asArray(result?.datas).length;
  s.dataDates=[...new Set(asArray(result?.columns).map(x=>x?.timestamp).filter(Boolean))];
  s.sourceTimeMeaning='Column data dates only; QTime is not source publication time';
 } else if (p === 'mimo') {
  s.business='SUCCESS';s.modelServiceOutput=Array.isArray(result?.choices);
  s.nonempty=s.modelServiceOutput
   ? result.choices.some(c=>typeof c?.message?.content==='string' && c.message.content.trim().length>0)
   : hasRows(result?.data);
  if (s.modelServiceOutput) {
   s.finishReasons=result.choices.map(c=>c?.finish_reason??null);
   s.outputTruncated=s.finishReasons.includes('length');
   s.outputComplete=result.choices.length>0 && s.finishReasons.every(x=>x==='stop');
   s.usableCompleteOutput=s.nonempty && s.outputComplete;s.tokenUsage=result.usage??null;
  }
  s.sourceTimeMeaning='Model generation/catalog; not a market fact source';return s;
 } else if (p === 'eastmoney') {
  s.business=Array.isArray(result?.data)?'SUCCESS':'ERROR';
  const tables=asArray(result?.data);
  s.nonempty=tables.some(t=>hasRows(t?.items));
  s.dataDates=[...new Set(tables.flatMap(t=>asArray(t?.columns)
   .flatMap(v=>typeof v==='string'?(v.match(/\d{4}-\d{2}-\d{2}/g)||[]):[])))];
  s.sourceTimeMeaning='Data date text available; precise publication time unknown';
 } else if (p === 'jin10') {
  s.business=result?.status===200?'SUCCESS':'ERROR';
  const data=result?.data;s.nonempty=jin10HasData(rec.tool,data);
  s.sourceTime=data?.time??null;
  s.sourceTimeMeaning='Provider quote time when supplied; list-item times retained in raw response';
 } else if (typeof p === 'string' && p.startsWith('fuyao')) {
  s.business=result?.code===0?'SUCCESS':'ERROR';const data=result?.data;
  s.nonempty=isObject(data)
   ? (Object.hasOwn(data,'item') ? hasRows(data.item) : hasSubstance(data))
   : hasRows(data);
  s.responseAssemblyTimestamp=data?.timestamp??null;
  s.sourceTimeMeaning='Top-level timestamp unverified; not certified last-trade time';
  const dateMetadata=fuyaoDailyDateMetadata(p,rec.tool,data);
  if (dateMetadata) Object.assign(s,dateMetadata);
 } else {s.business='UNSUPPORTED_SCHEMA';}
 s.dataAcquired=s.business==='SUCCESS' && s.nonempty;
 if (s.business==='SUCCESS' && !s.nonempty) s.reason='EMPTY_OR_UNRECOGNIZED_DATA';
 return s;
}
