import fs from 'node:fs/promises';
import path from 'node:path';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {Client} from '@modelcontextprotocol/sdk/client/index.js';
import {StreamableHTTPClientTransport} from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import {sanitize} from './sanitize.mjs';

// One documented, read-only registry resource. No arbitrary URI or polling mode.
if (process.argv.length !== 2) throw new Error('This finite reader takes no arguments');
const root = path.dirname(fileURLToPath(import.meta.url));
const cfg = JSON.parse(await fs.readFile(path.join(root, 'providers.json'), 'utf8'));
const credentials = JSON.parse(await fs.readFile(cfg.credentialsPath, 'utf8'));
const provider = cfg.mcp.find(item => item.id === 'jin10');
if (!provider) throw new Error('Configured jin10 provider missing');
const keys = Object.values(credentials).map(item => item?.api_key).filter(Boolean);
const record = {
  startedAt: new Date().toISOString(), provider: 'jin10', command: 'read-single-documented-resource',
  endpoint: provider.url, uri: 'quote://codes',
  sourceBinding: 'Actual current tool catalog get_kline/get_quote inputSchema.properties.code.description',
  executionEligible: false, marketQuoteAcquired: false,
  originalCollectorOrLedgerTouched: false, retries: 0,
};
const client = new Client({name: 'xuntian-jin10-codes-readonly', version: '1.0.0'});
const transport = new StreamableHTTPClientTransport(new URL(provider.url), {
  requestInit: {headers: {[provider.header]: provider.prefix + credentials[provider.credential].api_key}},
});
try {
  await client.connect(transport, {timeout: 30000});
  record.result = await client.readResource({uri: record.uri}, {timeout: 30000});
} catch (error) {
  record.error = {name: error?.name, message: String(error?.message || error)};
} finally {
  await client.close().catch(() => {});
}
record.completedAt = new Date().toISOString();
record.httpStatus = null; // This SDK path does not expose an HTTP status to this caller.
await fs.mkdir(cfg.outputRoot, {recursive: true});
const output = path.join(cfg.outputRoot, `jin10_codes_${Date.now()}_${crypto.randomBytes(3).toString('hex')}.json`);
const data = JSON.stringify(sanitize(record, keys), null, 2);
await fs.writeFile(output, data, {flag: 'wx'});
console.log(JSON.stringify({out: output, error: sanitize(record.error, keys),
  contents: record.result?.contents?.map(item => ({uri: item.uri, mimeType: item.mimeType,
    textBytes: typeof item.text === 'string' ? Buffer.byteLength(item.text) : null})),
  recordFileSHA256: crypto.createHash('sha256').update(data).digest('hex'), marketQuoteAcquired: false}));
if (record.error) process.exitCode = 1;
