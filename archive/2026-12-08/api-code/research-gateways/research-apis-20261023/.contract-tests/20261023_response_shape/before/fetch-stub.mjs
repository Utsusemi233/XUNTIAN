
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const here=path.dirname(fileURLToPath(import.meta.url));
let calls=0;
globalThis.fetch=async (input,options)=>{
 if(String(input)!=='https://contract-fixture.invalid/v1/query2data') throw Error('TEST_ONLY_NETWORK_BLOCKED');
 calls++;
 if(calls!==1) throw Error('TEST_ONLY_EXTRA_REQUEST_BLOCKED');
 await fs.writeFile(path.join(here,'fetch-receipt.json'),JSON.stringify({calls,networkUsed:false,syntheticResponse:true}));
 return new Response(JSON.stringify({status_code:0,datas:[],columns:{unexpected:true}}),{status:200,headers:{'content-type':'application/json'}});
};
