// A finite metadata-resource read. Returned text is never executed or priced.
export const MAX_RESOURCE_TEXT_BYTES = 8 * 1024 * 1024;

export function approveResource(provider, uri, extraArgument) {
 if (provider !== 'jin10' || uri !== 'quote://codes' || extraArgument !== undefined) {
  throw Error('EXPLICIT_APPROVED_METADATA_RESOURCE_REQUIRED');
 }
}

export async function readResourceInto(client, record, provider, uri) {
 approveResource(provider, uri);
 record.resourceURI = uri;
 record.requestedMcpMethod = 'resources/read';
 record.explicitResourceReadAttempts = 1;
 record.accessPhase = {operation:'readResource', state:'ENTERED'};
 record.result = await client.readResource({uri}, {timeout:60000});
 record.accessPhase = {operation:'readResource', state:'RETURNED'};
}

export function classifyResource(record) {
 const s = {resourceContractVersion:1, transport:record.error?'FAILED':'COMPLETED',
  httpStatus:null, protocol:'MCP_RESOURCE_HTTP_STATUS_NOT_EXPOSED',
  business:'NOT_EVALUATED', nonempty:false, resourceContentReceived:false,
  dataAcquired:false, codesValidated:false, executionEligible:false,
  sourceTime:null, dataDates:[],
  sourceTimeMeaning:'Resource receipt clock is not a quote publication clock',
  coverage:'One explicit metadata URI; text contents are not business-schema or contract validation'};
 if (record.error) {s.reason=record.error;return s;}
 try {approveResource(record.provider, record.resourceURI);} catch {
  s.business='INVALID_RESOURCE_REQUEST';return s;
 }
 const result=record.result;
 if (result?.isError || result?.error) {s.business='ERROR';return s;}
 if (!Array.isArray(result?.contents) || result.contents.length>32) {
  s.business='UNSUPPORTED_RESOURCE_RESPONSE';return s;
 }
 let bytes=0;
 for (const item of result.contents) {
  if (item?.uri !== record.resourceURI) {s.business='RESOURCE_URI_MISMATCH';return s;}
  if (typeof item.text !== 'string' || item.blob !== undefined) {
   s.business='UNSUPPORTED_BINARY_OR_MIXED_RESOURCE';return s;
  }
  bytes += Buffer.byteLength(item.text,'utf8');
  if (bytes>MAX_RESOURCE_TEXT_BYTES) {s.business='RESOURCE_TEXT_LIMIT_EXCEEDED';return s;}
 }
 s.resourceContentBytes=bytes;
 s.nonempty=result.contents.some(item=>item.text.trim().length>0);
 s.resourceContentReceived=s.nonempty;
 s.business=s.nonempty?'RESOURCE_CONTENT_ONLY':'EMPTY_RESOURCE_CONTENT';
 return s;
}

export function resourceExitCode(record) {
 if (record.error) return 1;
 return record.assessment?.business==='RESOURCE_CONTENT_ONLY' &&
  record.assessment?.resourceContentReceived===true ? 0 : 2;
}
