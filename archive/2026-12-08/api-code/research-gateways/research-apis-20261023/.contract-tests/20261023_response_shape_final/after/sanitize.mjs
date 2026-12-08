export function sanitize(value,keys=[],field=''){
 if(typeof value==='string'){
  if(/^(token|access_token|refresh_token|api_key|authorization|key_base64|_session)$/i.test(field))return '[REDACTED_OPAQUE_TOKEN]';
  try{if(/^[\s]*[\[{]/.test(value))return JSON.stringify(sanitize(JSON.parse(value),keys));}catch{}
  for(const key of keys)if(key)value=value.replaceAll(key,'[REDACTED]');
  return value.replace(/(?:sk-(?:proj-|fuyao-)?[A-Za-z0-9_-]{12,}|em_[A-Za-z0-9]{12,})/g,'[REDACTED_KEYLIKE]');
 }
 if(Array.isArray(value))return value.map(x=>sanitize(x,keys));
 if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).map(([k,v])=>[k,sanitize(v,keys,k)]));
 return value;
}
