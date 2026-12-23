// Run the actual workbench form using Web Crypto and a disposable server challenge.
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import vm from 'node:vm';

const challenge = JSON.parse(readFileSync(0, 'utf8'));
const fields = [];
const buttons = {};
const calls = [];
const sample = challenge.testValue || 'dummy-credential-for-interop';
const env = challenge.kind === 'env';
const context = {
  crypto: globalThis.crypto, btoa, atob, TextEncoder, isSecureContext: true, S: {},
  add(_, tag) {
    const field = {tag, setAttribute() {}, replaceChildren() {}};
    fields.push(field);
    return field;
  },
  click(_, label, onclick) {
    return buttons[label] = {onclick};
  },
  async tool(name, args) {
    assert.ok(!JSON.stringify(args).includes(sample));
    calls.push({name, args});
    if (name === 'studio_credential_begin') return challenge;
    return {saved: true};
  },
};
const form = vm.runInNewContext(readFileSync(new URL('../mcp/ui/credential-entry.js', import.meta.url), 'utf8') +
  '\ncredentialEntry', context);
let refreshed = false;
form({}, 'main', {kind:challenge.kind, ref:challenge.ref}, {'test-api': {kind:'api', name:'Cloud', address:challenge.address}}, () => {refreshed = true;});
buttons[env ? '授权环境变量' : '录入 API Key'].onclick();
const input = fields.find(f => f.tag === 'input');
const select = fields.find(f => f.tag === 'select');
assert.equal(input.type, 'password');
assert.equal(input.disabled, true);
select.value = 'test-api';
select.onchange();
input.value = sample;
await buttons[env ? '加密核对并授权' : '加密保存并授权'].onclick();
assert.equal(input.value, '');
assert.ok(refreshed);
assert.equal(calls[0].args.endpoint, 'test-api');
assert.equal(calls[1].name, 'studio_credential_save');
process.stdout.write(JSON.stringify(calls[1].args));
