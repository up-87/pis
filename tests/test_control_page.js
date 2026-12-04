const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const html = fs.readFileSync(path.join(__dirname, '../wall-display/scripts/led/control.html'), 'utf8');
assert.ok(!/type=["']password["']/i.test(html));
assert.ok(/<script src="\/image-crop\.js"><\/script>/.test(html));
assert.ok(!/innerHTML/.test(html));
assert.ok(!/id="rotate"/.test(html), 'rotate lives in the crop toolbar now');
// `label { display: block }` would otherwise override the hidden attribute.
assert.ok(/\[hidden\]\s*\{\s*display:\s*none\s*!important;?\s*\}/.test(html), 'hidden must win over display rules');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

const PICTURE_BYTES = 128 * 64 * 3;
const drawn = [];
const ctx = {
  getImageData: () => {
    const data = new Uint8ClampedArray(128 * 64 * 4);
    for (let i = 0; i < data.length; i += 4) data.set([1, 2, 3, 255], i);
    return {data};
  },
  createImageData: (w, h) => ({data: new Uint8ClampedArray(w * h * 4)}),
  putImageData: image => drawn.push(image),
  drawImage: () => {},
  clearRect: () => {}
};

function makeElement(tag, id) {
  return {
    tagName: String(tag).toUpperCase(), id, value: '', textContent: '', hidden: false, disabled: false,
    checked: false, open: false, files: [], children: [], parent: null, dataset: {}, style: {},
    className: '', classList: {add() {}, remove() {}, toggle() {}},
    append(...nodes) { for (const n of nodes) { n.parent = this; this.children.push(n); } },
    appendChild(n) { this.append(n); return n; },
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); },
    remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this); this.parent = null; },
    setAttribute(k, v) { this[k] = v; },
    getContext: () => ctx,
    showModal() { this.open = true; },
    close() { this.open = false; }
  };
}

const elements = {};
const document = {
  getElementById: id => elements[id] || (elements[id] = makeElement('div', id)),
  createElement: tag => makeElement(tag)
};
const el = id => document.getElementById(id);
const fire = (element, type, extra) => element['on' + type](
  Object.assign({preventDefault() {}, stopPropagation() {}, target: element}, extra));
const flush = async () => { for (let i = 0; i < 10; i++) await new Promise(resolve => setImmediate(resolve)); };

const crops = [];
const ImageCrop = {
  create(container, options) {
    const crop = {container, options, loaded: null, rotations: 0,
      load: async file => { crop.loaded = file; options.onChange(); },
      rotate() { crop.rotations++; options.onChange(); },
      hasImage: () => crop.loaded !== null,
      clear() { crop.loaded = null; },
      toCanvas: () => makeElement('canvas')};
    crops.push(crop);
    return crop;
  }
};

const ids = ['a'.repeat(16), 'b'.repeat(16)];
const pixels = Buffer.alloc(PICTURE_BYTES, 7).toString('base64');
const requests = [];
let override = null;
function route(url, options) {
  if (override) return override;
  const method = options.method;
  if (url === '/api/wall/status') return {ok: true, status: 200, data: {enabled: true, brightness: 33}};
  if (url === '/api/wall/gallery') return {ok: true, status: 200, data: {pictures: ids}};
  if (url.startsWith('/api/wall/gallery/') && method === 'GET') return {ok: true, status: 200, data: {pixels}};
  if (url === '/api/wall/gallery/delete') return {ok: true, status: 200, data: {deleted: true}};
  if (url === '/api/wall/brightness') return {ok: true, status: 200, data: JSON.parse(options.body)};
  if (url === '/api/wall/picture') {
    const body = JSON.parse(options.body);
    return {ok: true, status: 200, data: {picture: true, seconds: body.seconds, saved: body.save ? ids[0] : null}};
  }
  if (url.endsWith('/message')) return {ok: true, status: 202, data: {queued: true}};
  return {ok: true, status: 200, data: {enabled: false}};
}
const context = {
  document, ImageCrop, btoa: s => Buffer.from(s, 'binary').toString('base64'),
  atob: s => Buffer.from(s, 'base64').toString('binary'),
  fetch: async (url, options) => {
    requests.push({url, options});
    const r = route(url, options);
    return {ok: r.ok, status: r.status, json: async () => r.data};
  }
};
el('seconds').value = '30';
vm.runInNewContext(script, context);
const last = () => requests[requests.length - 1];
const body = request => JSON.parse(request.options.body);

(async () => {
  // Loading the page reads the wall status to initialise the brightness slider.
  await flush();
  assert.strictEqual(requests[0].url, '/api/wall/status');
  assert.strictEqual(el('brightness').value, '33');
  assert.strictEqual(el('brightness-number').value, '33');
  // Until a picture is picked, only "Choose picture" (and "Gallery") show.
  assert.strictEqual(el('picture-controls').hidden, true);
  assert.strictEqual(crops.length, 1);
  assert.strictEqual(crops[0].container, el('crop'));
  assert.deepStrictEqual([crops[0].options.width, crops[0].options.height], [128, 64]);
  assert.strictEqual(el('show-picture').disabled, true);

  // The display is chosen with tabs; Wall starts selected.
  assert.ok(!/<select id="target"/.test(html));
  assert.ok(/role="tablist"/.test(html));
  assert.strictEqual(el('tab-wall')['aria-selected'], 'true');
  assert.strictEqual(el('tab-matrix')['aria-selected'], 'false');
  // Wall-only sections follow the selected tab.
  fire(el('tab-matrix'), 'click');
  assert.strictEqual(el('tab-matrix')['aria-selected'], 'true');
  assert.strictEqual(el('tab-wall')['aria-selected'], 'false');
  assert.strictEqual(el('picture-section').hidden, true);
  assert.strictEqual(el('brightness-section').hidden, true);
  fire(el('tab-wall'), 'click');
  assert.strictEqual(el('picture-section').hidden, false);
  assert.strictEqual(el('brightness-section').hidden, false);

  // Existing mode and message controls go to the selected display.
  fire(el('tab-matrix'), 'click');
  await el('off').onclick();
  assert.strictEqual(last().url, '/api/matrix/mode');
  assert.strictEqual(last().options.headers['X-Display-Token'], undefined);
  assert.deepStrictEqual(body(last()), {enabled: false});
  assert.strictEqual(el('result').textContent, 'Normal mode is off.');
  el('message').value = 'Hello <world>';
  let prevented = false;
  el('message-form').onsubmit({preventDefault: () => { prevented = true; }});
  await flush();
  assert.ok(prevented);
  assert.strictEqual(last().url, '/api/matrix/message');
  assert.deepStrictEqual(body(last()), {text: 'Hello <world>'});
  assert.strictEqual(el('result').textContent, 'Message queued.');
  fire(el('tab-wall'), 'click');
  override = {ok: false, status: 500, data: {error: '<script>failed</script>'}};
  await el('status').onclick();
  assert.strictEqual(el('result').textContent, 'Error: <script>failed</script>');
  override = null;

  // Brightness posts on change.
  el('brightness').value = '40';
  await fire(el('brightness'), 'change');
  assert.strictEqual(last().url, '/api/wall/brightness');
  assert.deepStrictEqual(body(last()), {brightness: 40});
  assert.strictEqual(el('result').textContent, 'Brightness 40.');
  assert.strictEqual(el('brightness-number').value, '40');

  // Dragging the slider updates the percent field live, without sending.
  const sentBefore = requests.length;
  el('brightness').value = '47';
  fire(el('brightness'), 'input');
  assert.strictEqual(el('brightness-number').value, '47');
  assert.strictEqual(requests.length, sentBefore);

  // The percent field is editable and sends on change.
  el('brightness-number').value = '55';
  await fire(el('brightness-number'), 'change');
  assert.deepStrictEqual(body(last()), {brightness: 55});
  assert.strictEqual(el('brightness').value, '55');
  assert.strictEqual(el('result').textContent, 'Brightness 55.');
  const sentValid = requests.length;
  el('brightness-number').value = '150';
  await fire(el('brightness-number'), 'change');
  assert.strictEqual(requests.length, sentValid);
  assert.ok(el('result').textContent.startsWith('Error:'));
  assert.strictEqual(el('brightness-number').value, '55');

  // Upload, crop, rotate and send with a duration and saving.
  const file = {name: 'photo.jpg'};
  el('picture-file').files = [file];
  el('picture-file').value = 'C:\fakepath\photo.jpg';
  await fire(el('picture-file'), 'change');
  assert.strictEqual(crops[0].loaded, file);
  assert.strictEqual(el('picture-controls').hidden, false);
  assert.strictEqual(el('picture-file').value, '', 'choosing the same file again must fire change');
  assert.strictEqual(el('show-picture').disabled, false);
  el('seconds').value = '45';
  el('save').checked = true;
  await fire(el('show-picture'), 'click');
  assert.strictEqual(last().url, '/api/wall/picture');
  const sent = body(last());
  assert.deepStrictEqual(Object.keys(sent).sort(), ['pixels', 'save', 'seconds']);
  assert.strictEqual(sent.seconds, 45);
  assert.strictEqual(sent.save, true);
  const raw = Buffer.from(sent.pixels, 'base64');
  assert.strictEqual(raw.length, PICTURE_BYTES);
  assert.deepStrictEqual([...raw.subarray(0, 6)], [1, 2, 3, 1, 2, 3]);
  assert.strictEqual(el('result').textContent, 'Picture shown for 45 s. Saved to gallery.');

  // Keep until the next control sends null and disables the seconds field.
  el('save').checked = false;
  el('keep').checked = true;
  fire(el('keep'), 'change');
  assert.strictEqual(el('seconds').disabled, true);
  await fire(el('show-picture'), 'click');
  assert.deepStrictEqual([body(last()).seconds, body(last()).save], [null, false]);
  assert.strictEqual(el('result').textContent, 'Picture shown until the next control.');
  el('keep').checked = false;
  fire(el('keep'), 'change');

  // Invalid duration is caught before sending.
  const count = requests.length;
  el('seconds').value = '0';
  await fire(el('show-picture'), 'click');
  assert.strictEqual(requests.length, count);
  assert.ok(el('result').textContent.startsWith('Error:'));
  el('seconds').value = '30';

  // A full gallery explains what to do.
  el('save').checked = true;
  override = {ok: false, status: 409, data: {error: 'gallery full'}};
  await fire(el('show-picture'), 'click');
  assert.strictEqual(el('result').textContent, 'Error: Gallery full. Delete a picture first.');
  override = null;
  el('save').checked = false;

  // Gallery: open, tiles drawn from raw pixels, pick one and send it.
  await fire(el('gallery-open'), 'click');
  await flush();
  assert.strictEqual(el('gallery').hidden, false);
  const grid = el('gallery-grid');
  assert.strictEqual(grid.children.length, 2);
  assert.ok(requests.some(r => r.url === '/api/wall/gallery/' + ids[1]));
  const firstDrawn = drawn[drawn.length - 1].data;
  assert.deepStrictEqual([...firstDrawn.subarray(0, 4)], [7, 7, 7, 255]);
  const tile = grid.children[0];
  fire(tile, 'click');
  assert.strictEqual(el('save-row').hidden, true);
  assert.strictEqual(el('show-picture').disabled, false);
  el('seconds').value = '10';
  await fire(el('show-picture'), 'click');
  assert.deepStrictEqual(body(last()), {gallery: ids[0], seconds: 10});
  assert.strictEqual(el('result').textContent, 'Picture shown for 10 s.');

  // Tapping the selected tile again returns to the cropped upload.
  fire(tile, 'click');
  assert.strictEqual(el('crop-area').hidden, false);
  assert.strictEqual(el('save-row').hidden, false);
  assert.strictEqual(el('show-picture').disabled, false);
  fire(tile, 'click');
  assert.strictEqual(el('crop-area').hidden, true);

  // Delete asks in the page first; cancel sends nothing.
  const deleteButton = tile.children.find(child => child.tagName === 'BUTTON');
  const before = requests.length;
  fire(deleteButton, 'click');
  assert.strictEqual(el('delete-dialog').open, true);
  assert.strictEqual(requests.length, before);
  fire(el('delete-cancel'), 'click');
  assert.strictEqual(el('delete-dialog').open, false);
  assert.strictEqual(requests.length, before);
  fire(deleteButton, 'click');
  await fire(el('delete-confirm'), 'click');
  assert.strictEqual(last().url, '/api/wall/gallery/delete');
  assert.deepStrictEqual(body(last()), {id: ids[0]});
  assert.strictEqual(el('delete-dialog').open, false);
  assert.strictEqual(grid.children.length, 1);
  // Deleting the selected picture falls back to the cropped upload, still sendable.
  assert.strictEqual(el('crop-area').hidden, false);
  assert.strictEqual(el('show-picture').disabled, false);

  // Choosing a new file returns to upload mode.
  await fire(el('picture-file'), 'change');
  assert.strictEqual(el('save-row').hidden, false);
  console.log('Control page behavior: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
