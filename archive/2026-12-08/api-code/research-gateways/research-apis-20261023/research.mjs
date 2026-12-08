import fs from 'node:fs/promises';import path from 'node:path';import crypto from 'node:crypto';import {fileURLToPath} from 'node:url';
import {Client} from '@modelcontextprotocol/sdk/client/index.js';
import {StreamableHTTPClientTransport} from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import {sanitize} from './sanitize.mjs';import {classify} from './response-contract.mjs';
import {approveResource,readResourceInto,classifyResource,resourceExitCode} from './mcp-resource.mjs';
const R=path.dirname(fileURLToPath(import.meta.url));const cfg=JSON.parse(await fs.readFile(path.join(R,'providers.json'),'utf8'));const creds=JSON.parse(await fs.readFile(cfg.credentialsPath,'utf8'));const keys=Object.values(creds).map(x=>x.api_key).filter(Boolean);
const safe=v=>sanitize(v,keys);const approved=JSON.parse(await fs.readFile(path.join(R,'approved-read-only-tools.json'),'utf8'));
const [command,provider,tool,argsFile]=process.argv.slice(2);
if(!['catalog','call','resource-read','iwencai','iwencai-index','mimo-models','mimo-once'].includes(command)){
 console.log('catalog PROVIDER | call PROVIDER TOOL ARGS_JSON_FILE | resource-read jin10 quote://codes | iwencai QUERY_TEXT_FILE | iwencai-index QUERY_TEXT_FILE | mimo-models | mimo-once PROMPT_TEXT_FILE [MODEL [MAX_TOKENS<=1024]]. Finite read-only calls only.');process.exit(0);
}
const out=path.join(cfg.outputRoot,'direct_'+Date.now()+'_'+crypto.randomBytes(3).toString('hex')+'.json');
const rec={startedAt:new Date().toISOString(),command,provider,executionEligible:false,notHistoricalFrozenV2Input:true,originalCollectorOrLedgerTouched:false};
async function http(url,headers,body){
 const r=await fetch(url,{method:body===undefined?'GET':'POST',headers,body:body===undefined?undefined:JSON.stringify(body),signal:AbortSignal.timeout(60000)});const text=await r.text();let data;try{data=JSON.parse(text);}catch{data={nonJSON:text.slice(0,2000)};}return {http:r.status,payload:data};
}
try{
 if(command==='catalog'||command==='call'||command==='resource-read'){
  if(command==='resource-read')approveResource(provider,tool,argsFile);
  const p=cfg.mcp.find(x=>x.id===provider);if(!p)throw Error('Unknown provider');
  if(command==='call'&&!approved[provider]?.includes(tool))throw Error('Provider-specific read-only allowlist rejected');
  const client=new Client({name:'xuntian-independent-research',version:'1.0.0'});const transport=new StreamableHTTPClientTransport(new URL(p.url),{requestInit:{headers:{[p.header]:p.prefix+creds[p.credential].api_key}}});
  try{
   rec.accessPhase={operation:'connect',state:'ENTERED'};
   await client.connect(transport,{timeout:30000});rec.accessPhase={operation:'connect',state:'RETURNED'};
   if(command==='resource-read'){rec.endpoint=p.url;await readResourceInto(client,rec,provider,tool);}else{
   rec.accessPhase={operation:'listTools',state:'ENTERED'};
   const list=await client.listTools({}, {timeout:30000});rec.accessPhase={operation:'listTools',state:'RETURNED'};rec.catalog=list;rec.endpoint=p.url;
   if(command==='call'){if(!list.tools.some(x=>x.name===tool))throw Error('Tool absent in actual catalog');rec.tool=tool;rec.arguments=JSON.parse(await fs.readFile(path.resolve(argsFile),'utf8'));rec.accessPhase={operation:'callTool',state:'ENTERED'};rec.result=await client.callTool({name:tool,arguments:rec.arguments},undefined,{timeout:60000});rec.accessPhase={operation:'callTool',state:'RETURNED'};}
   }
  }finally{await client.close().catch(()=>{});}
 }else if(command==='iwencai'||command==='iwencai-index'){
  rec.provider='iwencai';
  const skillId=command==='iwencai-index'?'hithink-zhishu-query':'hithink-astock-selector';rec.iwencaiSkillId=skillId;
  const query=await fs.readFile(path.resolve(provider),'utf8');
  rec.result=await http(cfg.iwencai.baseUrl+'/v1/query2data',{'Content-Type':'application/json',Authorization:'Bearer '+creds.iwencai.api_key,'X-Claw-Call-Type':'normal','X-Claw-Skill-Id':skillId,'X-Claw-Skill-Version':'1.0.0','X-Claw-Plugin-Id':'none','X-Claw-Plugin-Version':'none','X-Claw-Trace-Id':crypto.randomBytes(32).toString('hex')},{query,page:'1',limit:'10',is_cache:'1',expand_index:'true'});
 }else if(command==='mimo-models'){rec.provider='mimo';rec.result=await http(cfg.mimo.baseUrl+'/models',{[cfg.mimo.header]:creds.mimo.api_key});}
 else{
  const prompt=await fs.readFile(path.resolve(provider),'utf8');const max=Number(argsFile||256);if(!Number.isInteger(max)||max<1||max>1024||prompt.length>16000)throw Error('Finite single call limit exceeded');
  rec.provider='mimo';rec.singleExplicitPaidCall=true;rec.model=tool||'mimo-v2.6-pro';rec.result=await http(cfg.mimo.baseUrl+'/chat/completions',{'Content-Type':'application/json',[cfg.mimo.header]:creds.mimo.api_key},{model:rec.model,messages:[{role:'user',content:prompt}],max_completion_tokens:max,stream:false,thinking:{type:'disabled'}});
 }
}catch(e){rec.error=String(e);rec.errorCause={name:e?.cause?.name,code:e?.cause?.code,message:e?.cause?.message,syscall:e?.cause?.syscall};}
rec.completedAt=new Date().toISOString();rec.assessment=command==='resource-read'?classifyResource(rec):classify(rec);await fs.mkdir(cfg.outputRoot,{recursive:true});const data=JSON.stringify(safe(rec),null,2);await fs.writeFile(out,data,{flag:'wx'});
console.log(JSON.stringify(safe({out,error:rec.error,tool:rec.tool,catalogToolCount:rec.catalog?.tools?.length,assessment:rec.assessment,recordFileSHA256:crypto.createHash('sha256').update(data).digest('hex')})));
if(command==='resource-read')process.exitCode=resourceExitCode(rec);else if(rec.error)process.exitCode=1;else if(command==='call'||command==='iwencai'||command==='iwencai-index'){if(!rec.assessment.dataAcquired)process.exitCode=2;}else if(command==='mimo-once'&&!rec.assessment.usableCompleteOutput)process.exitCode=2;else if(!rec.assessment.nonempty)process.exitCode=2;
