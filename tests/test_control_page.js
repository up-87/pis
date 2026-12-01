const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const html = fs.readFileSync(path.join(__dirname, '../wall-display/scripts/led/control.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const elements = {};
for (const id of ['result', 'token', 'target', 'message', 'status', 'on', 'off', 'message-form']) {
  elements[id] = {value: '', textContent: ''};
}
elements.token.value = 'test-secret';
elements.target.value = 'matrix';
elements.message.value = 'Hello <world>';
const requests = [];
let response = {ok: true, json: async () => ({enabled: false})};
const context = {
  document: {getElementById: id => elements[id]},
  fetch: async (url, options) => {
    requests.push({url, options});
    return response;
  }
};
vm.runInNewContext(script, context);

(async () => {
  await elements.off.onclick();
  assert.strictEqual(requests[0].url, '/api/matrix/mode');
  assert.strictEqual(requests[0].options.headers['X-Display-Token'], 'test-secret');
  assert.deepStrictEqual(JSON.parse(requests[0].options.body), {enabled: false});
  assert.strictEqual(elements.result.textContent, 'Normal mode is off.');

  response = {ok: true, json: async () => ({queued: true})};
  let prevented = false;
  elements['message-form'].onsubmit({preventDefault: () => { prevented = true; }});
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(prevented);
  assert.strictEqual(requests[1].url, '/api/matrix/message');
  assert.deepStrictEqual(JSON.parse(requests[1].options.body), {text: 'Hello <world>'});
  assert.strictEqual(elements.result.textContent, 'Message queued.');

  response = {ok: false, json: async () => ({error: '<script>failed</script>'})};
  await elements.status.onclick();
  assert.strictEqual(elements.result.textContent, 'Error: <script>failed</script>');
  console.log('Control page behavior: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });