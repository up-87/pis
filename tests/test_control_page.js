const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const html = fs.readFileSync(path.join(__dirname, '../wall-display/scripts/led/control.html'), 'utf8');
assert.ok(!/type=["']password["']/i.test(html));
assert.ok(/<script src="\/image-crop\.js"><\/script>/.test(html));
assert.ok(/<script src="\/video-encode\.js"><\/script>/.test(html));
assert.ok(!/innerHTML/.test(html));
assert.ok(!/\bconfirm\(/.test(html), 'confirmations use the in-page dialog, not the browser confirm()');
assert.ok(!/id="rotate"/.test(html), 'rotate lives in the crop toolbar now');
assert.ok(!/id="text-invert"/.test(html), 'the page does not expose Matrix text inversion');
assert.ok(/\.mode-controls #reset\s*\{\s*margin-left:\s*auto;/.test(html),
          'Reset is right aligned beside the mode buttons');
assert.ok(html.indexOf('id="off"') < html.indexOf('id="reset"'), 'Reset follows Turn off');
assert.ok(html.indexOf('id="reset"') < html.indexOf('id="shutdown"'), 'Shut down sits next to Reset');
assert.ok(!html.includes('id="preview"'), 'the crop frame shows the result; no separate preview canvas');
// `label { display: block }` would otherwise override the hidden attribute.
assert.ok(/\[hidden\]\s*\{\s*display:\s*none\s*!important;?\s*\}/.test(html), 'hidden must win over display rules');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

const PICTURE_BYTES = 128 * 64 * 3;
const drawn = [];
let rgbaPixel = [1, 2, 3, 255];
const ctx = {
  getImageData: () => {
    const data = new Uint8ClampedArray(128 * 64 * 4);
    for (let i = 0; i < data.length; i += 4) data.set(rgbaPixel, i);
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
    const crop = {container, options, loaded: null, rotations: 0, strengths: [],
      load: async file => { crop.loaded = file; if (options.onChange) options.onChange(); },
      rotate() { crop.rotations++; if (options.onChange) options.onChange(); },
      hasImage: () => crop.loaded !== null,
      clear() { crop.loaded = null; },
      setAntiAliasStrength(strength) { crop.frameStrength = strength; },
      toCanvas: strength => { crop.strengths.push(strength); return makeElement('canvas'); }};
    crops.push(crop);
    return crop;
  }
};

const ids = ['a'.repeat(16), 'b'.repeat(16)];
const clipId = 'c'.repeat(16);
const pixels = Buffer.alloc(PICTURE_BYTES, 7).toString('base64');
const requests = [];
let override = null;
let statusVideo = null, statusError = null;
function route(url, options) {
  if (override) return override;
  const method = options.method;
  if (url.endsWith('/reset')) return {ok: true, status: 200, data: {rebooting: true}};
  if (url.endsWith('/shutdown')) return {ok: true, status: 202, data: {shuttingDown: true}};
  if (url === '/api/wall/status') {
    return {ok: true, status: 200, data: {enabled: true, brightness: 33,
      drawers: {up87: true, youtube_up87: false, youtube_freizeitparks: false, clock: true},
      video: statusVideo, videoError: statusError}};
  }
  if (url === '/api/wall/drawers') return {ok: true, status: 200, data: JSON.parse(options.body)};
  if (url === '/api/wall/gallery') {
    return {ok: true, status: 200, data: {pictures: ids, items: [
      {id: ids[0], type: 'picture'}, {id: ids[1], type: 'picture'}, {id: clipId, type: 'clip'}]}};
  }
  if (url === '/api/wall/video') {
    const sent = JSON.parse(options.body);
    if (sent.youtube !== undefined) return {ok: true, status: 202, data: {video: 'starting'}};
    return {ok: true, status: 200, data: {video: 'playing', loop: sent.loop, saved: sent.save ? clipId : null}};
  }
  if (url === '/api/wall/video/stop') return {ok: true, status: 200, data: {video: null}};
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
// Stub converter: reports progress, returns a tiny Matroska blob and a thumbnail.
let encodeSupported = true, truncated = false;
const conversions = [], progressTexts = [], timers = [], revoked = [];
const clipBytes = Buffer.concat([Buffer.from([0x1a, 0x45, 0xdf, 0xa3]), Buffer.alloc(2044, 5)]);
const VideoEncode = {
  supported: () => encodeSupported,
  async convert(file, options) {
    conversions.push({file, options});
    options.onProgress(0.5);
    progressTexts.push(el('result').textContent);
    const data = new Uint8ClampedArray(128 * 64 * 4);
    for (let i = 0; i < data.length; i += 4) data.set([9, 8, 7, 255], i);
    const blob = {size: clipBytes.length, arrayBuffer: async () => clipBytes.buffer.slice(
      clipBytes.byteOffset, clipBytes.byteOffset + clipBytes.length)};
    return {blob, thumbnail: {data}, seconds: truncated ? 60 : 18.4, truncated};
  }
};
const context = {
  document, ImageCrop, VideoEncode,
  URL: {createObjectURL: () => 'blob:clip', revokeObjectURL: url => revoked.push(url)},
  setTimeout: (fn, ms) => { timers.push({fn, ms}); return timers.length; },
  btoa: s => Buffer.from(s, 'binary').toString('base64'),
  atob: s => Buffer.from(s, 'base64').toString('binary'),
  fetch: async (url, options) => {
    requests.push({url, options});
    const r = route(url, options);
    return {ok: r.ok, status: r.status, json: async () => r.data};
  }
};
el('seconds').value = '30';
el('picture-effect').value = 'none';
el('antialias-strength').value = '0';
el('bar-visible').checked = true;
vm.runInNewContext(script, context);
const last = () => requests[requests.length - 1];
const lastTo = url => requests.filter(r => r.url === url).pop();
const body = request => JSON.parse(request.options.body);

(async () => {
  // Loading the page reads the wall status to initialise the brightness slider.
  await flush();
  assert.strictEqual(requests[0].url, '/api/wall/status');
  assert.strictEqual(el('brightness').value, '33');
  assert.strictEqual(el('brightness-number').value, '33');

  // Drawer tick boxes follow the wall status; the last one ticked cannot be cleared.
  assert.ok(html.indexOf('id="brightness"') < html.indexOf('id="drawer-up87"') &&
            html.indexOf('id="drawer-clock"') < html.indexOf('</section>'), 'drawers sit in the wall-only section');
  const drawerNames = ['up87', 'youtube_up87', 'youtube_freizeitparks', 'clock'];
  assert.ok(html.includes('YouTube subscribers: UP87<') && html.includes('YouTube subscribers: UP87 Freizeitparks<'),
            'each YouTube channel has its own tick box');
  assert.deepStrictEqual(drawerNames.map(n => el('drawer-' + n).checked), [true, false, false, true]);
  assert.deepStrictEqual(drawerNames.map(n => el('drawer-' + n).disabled), [false, false, false, false]);
  el('drawer-up87').checked = false;
  await fire(el('drawer-up87'), 'change');
  assert.strictEqual(last().url, '/api/wall/drawers');
  assert.deepStrictEqual(body(last()),
                         {drawers: {up87: false, youtube_up87: false, youtube_freizeitparks: false, clock: true}});
  assert.strictEqual(el('drawer-clock').disabled, true, 'the only drawer left on is locked');
  assert.strictEqual(el('drawer-up87').disabled, false);
  assert.strictEqual(el('result').textContent, 'Wall rotation updated.');
  el('drawer-youtube_freizeitparks').checked = true;
  await fire(el('drawer-youtube_freizeitparks'), 'change');
  assert.deepStrictEqual(body(last()),
                         {drawers: {up87: false, youtube_up87: false, youtube_freizeitparks: true, clock: true}});
  assert.strictEqual(el('drawer-clock').disabled, false);
  override = {ok: false, status: 400, data: {error: 'invalid request'}};
  el('drawer-clock').checked = false;
  await fire(el('drawer-clock'), 'change');
  override = null;
  assert.strictEqual(el('drawer-clock').checked, true, 'a rejected change reverts to the saved state');
  assert.strictEqual(el('result').textContent, 'Error: invalid request');
  // Until a picture is picked, only "Choose picture" (and "Gallery") show.
  assert.strictEqual(el('picture-controls').hidden, true);
  assert.strictEqual(crops.length, 1);
  assert.strictEqual(crops[0].container, el('crop'));
  assert.deepStrictEqual([crops[0].options.width, crops[0].options.height], [128, 64]);
  assert.strictEqual(el('show-picture').disabled, true);

  assert.ok(html.indexOf('id="result"') < html.indexOf('id="content-tabs"'),
            'content tabs must follow the Check Mode info text');
  assert.strictEqual(el('content-tab-message')['aria-selected'], 'true');
  assert.strictEqual(el('message-section').hidden, false);
  assert.strictEqual(el('picture-section').hidden, true);
  assert.strictEqual(el('video-section').hidden, true);
  fire(el('content-tab-picture'), 'click');
  assert.strictEqual(el('content-tab-picture')['aria-selected'], 'true');
  assert.strictEqual(el('picture-section').hidden, false);
  assert.strictEqual(el('message-section').hidden, true);
  fire(el('content-tab-video'), 'click');
  assert.strictEqual(el('video-section').hidden, false);
  assert.strictEqual(el('picture-section').hidden, true);
  fire(el('content-tab-message'), 'click');
  assert.strictEqual(el('message-section').hidden, false);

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
  assert.strictEqual(el('wall-text-options').hidden, true);
  assert.strictEqual(el('text-size').disabled, true);
  assert.strictEqual(el('content-tab-picture').hidden, true);
  assert.strictEqual(el('content-tab-video').hidden, true);
  assert.strictEqual(el('content-tab-message')['aria-selected'], 'true');
  assert.strictEqual(el('message-section').hidden, false);
  assert.strictEqual(el('picture-section').hidden, true);
  assert.strictEqual(el('video-section').hidden, true);
  fire(el('tab-wall'), 'click');
  assert.strictEqual(el('content-tab-picture').hidden, false);
  assert.strictEqual(el('picture-section').hidden, true);
  assert.strictEqual(el('brightness-section').hidden, false);
  assert.strictEqual(el('wall-text-options').hidden, false);
  assert.strictEqual(el('text-size').disabled, false);

  // Reset and Shut down ask in the page first; cancel sends nothing.
  const beforeCancelledReset = requests.length;
  fire(el('reset'), 'click');
  assert.strictEqual(el('power-dialog').open, true);
  assert.ok(el('power-message').textContent.includes('entire wall Raspberry Pi'));
  assert.strictEqual(el('power-confirm').textContent, 'Reset');
  fire(el('power-cancel'), 'click');
  assert.strictEqual(el('power-dialog').open, false);
  await el('power-confirm').onclick();
  assert.strictEqual(requests.length, beforeCancelledReset, 'cancel leaves the Raspberry Pi running');
  fire(el('reset'), 'click');
  await el('power-confirm').onclick();
  assert.strictEqual(el('power-dialog').open, false);
  assert.strictEqual(last().url, '/api/wall/reset');
  assert.deepStrictEqual(body(last()), {});
  assert.ok(el('result').textContent.includes('may disconnect'));
  fire(el('tab-matrix'), 'click');
  fire(el('reset'), 'click');
  assert.ok(el('power-message').textContent.includes('entire matrix Raspberry Pi'));
  await el('power-confirm').onclick();
  assert.strictEqual(last().url, '/api/matrix/reset');
  fire(el('tab-wall'), 'click');

  const beforeCancelledShutdown = requests.length;
  fire(el('shutdown'), 'click');
  assert.strictEqual(el('power-dialog').open, true);
  assert.ok(el('power-message').textContent.includes('shut down the entire wall Raspberry Pi'));
  assert.ok(el('power-message').textContent.includes('power'), 'warns that restarting needs power cycling');
  assert.strictEqual(el('power-confirm').textContent, 'Shut down');
  fire(el('power-cancel'), 'click');
  assert.strictEqual(requests.length, beforeCancelledShutdown, 'cancel leaves the Raspberry Pi running');
  fire(el('shutdown'), 'click');
  await el('power-confirm').onclick();
  assert.strictEqual(last().url, '/api/wall/shutdown');
  assert.deepStrictEqual(body(last()), {});
  assert.ok(el('result').textContent.includes('Shutdown requested'));
  fire(el('tab-matrix'), 'click');
  fire(el('shutdown'), 'click');
  assert.ok(el('power-message').textContent.includes('shut down the entire matrix Raspberry Pi'));
  await el('power-confirm').onclick();
  assert.strictEqual(last().url, '/api/matrix/shutdown');
  fire(el('tab-wall'), 'click');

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
  assert.deepStrictEqual(body(last()), {text: 'Hello <world>', loop: false});
  assert.strictEqual(el('result').textContent, 'Message queued.');
  el('message-loop').checked = true;
  fire(el('message-form'), 'submit');
  await flush();
  assert.deepStrictEqual(body(last()), {text: 'Hello <world>', loop: true});
  fire(el('tab-wall'), 'click');
  el('message-loop').checked = true;
  el('text-size').value = '30';
  // Color swatches are sized explicitly (text padding would squash them) and show their hex value.
  assert.ok(/input\[type=color\]\s*\{[^}]*height:/.test(html), 'color inputs need an explicit height');
  assert.ok(/<output id="text-color-value"[^>]*>#000000<\/output>/.test(html));
  assert.ok(/<output id="bar-color-value"[^>]*>#ffffff<\/output>/.test(html));
  el('text-color').value = '#123456';
  fire(el('text-color'), 'input');
  el('bar-color').value = '#abcdef';
  fire(el('bar-color'), 'input');
  assert.strictEqual(el('text-color-value').textContent, '#123456');
  assert.strictEqual(el('bar-color-value').textContent, '#abcdef');
  el('bar-visible').checked = false;
  fire(el('message-form'), 'submit');
  await flush();
  assert.deepStrictEqual(body(last()), {text: 'Hello <world>', loop: true, size: 30, text_color: '#123456', bar_color: '#abcdef', bar_visible: false});
  await fire(el('stop-text'), 'click');
  assert.strictEqual(last().url, '/api/wall/message/stop');
  assert.deepStrictEqual(body(last()), {});
  fire(el('tab-matrix'), 'click');
  await fire(el('stop-text'), 'click');
  assert.strictEqual(last().url, '/api/matrix/message/stop');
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
  assert.strictEqual(crops[0].frameStrength, 0, 'the newly revealed crop frame is rendered at the selected strength');
  assert.ok(/id="antialias-strength"[^>]*type="range"/.test(html));
  assert.ok(/id="antialias-strength"[^>]*value="100"/.test(html));
  const requestsBeforeAntialias = requests.length;
  el('antialias-strength').value = '40';
  fire(el('antialias-strength'), 'input');
  assert.strictEqual(crops[0].frameStrength, 40);
  assert.strictEqual(el('antialias-value').textContent, '40%');
  assert.strictEqual(requests.length, requestsBeforeAntialias, 'strength adjustment does not send a request');
  el('seconds').value = '45';
  el('save').checked = true;
  // Effects are offered as a select; None is the default.
  for (const effect of ['none', 'scan', 'shine', 'glitch']) {
    assert.ok(new RegExp('<option value="' + effect + '"').test(html), effect);
  }
  assert.ok(/<select id="picture-effect">\s*<option value="none" selected>/.test(html));
  el('picture-effect').value = 'scan';
  await fire(el('show-picture'), 'click');
  assert.strictEqual(last().url, '/api/wall/picture');
  const sent = body(last());
  assert.strictEqual(crops[0].strengths[crops[0].strengths.length - 1], 40, 'the selected strength is used when sending');
  assert.deepStrictEqual(Object.keys(sent).sort(), ['effect', 'pixels', 'save', 'seconds']);
  assert.strictEqual(sent.effect, 'scan');
  el('picture-effect').value = 'none';
  assert.strictEqual(sent.seconds, 45);
  assert.strictEqual(sent.save, true);
  const raw = Buffer.from(sent.pixels, 'base64');
  assert.strictEqual(raw.length, PICTURE_BYTES);
  assert.deepStrictEqual([...raw.subarray(0, 6)], [1, 2, 3, 1, 2, 3]);
  assert.strictEqual(el('result').textContent, 'Picture shown for 45 s. Saved to gallery.');

  rgbaPixel = [200, 100, 50, 128];
  await fire(el('show-picture'), 'click');
  assert.deepStrictEqual([...Buffer.from(body(last()).pixels, 'base64').subarray(0, 3)], [100, 50, 25],
                         'transparent pixels are composited onto the preview background');
  rgbaPixel = [1, 2, 3, 255];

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
  assert.strictEqual(grid.children.length, 3);
  assert.ok(requests.some(r => r.url === '/api/wall/gallery/' + ids[1]));
  const firstDrawn = drawn[drawn.length - 1].data;
  assert.deepStrictEqual([...firstDrawn.subarray(0, 4)], [7, 7, 7, 255]);
  const tile = grid.children[0];
  fire(tile, 'click');
  assert.strictEqual(el('save-row').hidden, true);
  assert.strictEqual(el('crop-area').hidden, true, 'gallery pictures hide upload-only crop controls');
  assert.strictEqual(el('show-picture').disabled, false);
  el('seconds').value = '10';
  el('picture-effect').value = 'glitch';
  await fire(el('show-picture'), 'click');
  assert.deepStrictEqual(body(last()), {gallery: ids[0], seconds: 10, effect: 'glitch'});
  el('picture-effect').value = 'none';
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
  assert.strictEqual(grid.children.length, 2);
  assert.strictEqual(el('result').textContent, 'Picture deleted.');
  // Deleting the selected picture falls back to the cropped upload, still sendable.
  assert.strictEqual(el('crop-area').hidden, false);
  assert.strictEqual(el('show-picture').disabled, false);

  // Choosing a new file returns to upload mode.
  await fire(el('picture-file'), 'change');
  assert.strictEqual(el('save-row').hidden, false);

  // Video is Wall-only and selected with its content tab.
  fire(el('tab-matrix'), 'click');
  assert.strictEqual(el('video-section').hidden, true);
  assert.strictEqual(el('content-tab-video').hidden, true);
  fire(el('tab-wall'), 'click');
  fire(el('content-tab-video'), 'click');
  assert.strictEqual(el('video-section').hidden, false);
  assert.strictEqual(el('video-controls').hidden, true);
  assert.strictEqual(el('play-video').disabled, true);

  // Without WebCodecs the page says so and converts nothing.
  encodeSupported = false;
  el('video-file').files = [{name: 'clip.mp4'}];
  await fire(el('video-file'), 'change');
  await flush();
  assert.strictEqual(el('result').textContent, "This browser can't convert videos.");
  assert.strictEqual(conversions.length, 0);
  assert.strictEqual(el('play-video').disabled, true);
  encodeSupported = true;

  // Converting shows progress, then a preview and the clip size.
  el('video-file').value = 'C:\fakepath\clip.mp4';
  await fire(el('video-file'), 'change');
  await flush();
  assert.strictEqual(el('video-file').value, '');
  assert.deepStrictEqual(conversions[0].options.width, 128);
  assert.deepStrictEqual([conversions[0].options.height, conversions[0].options.maxSeconds,
                          conversions[0].options.maxFps], [64, 60, 30]);
  assert.deepStrictEqual(progressTexts, ['Converting… 50 %']);
  assert.strictEqual(el('result').textContent, 'Clip ready (18 s, 2 KB).');
  assert.strictEqual(el('video-controls').hidden, false);
  assert.strictEqual(el('video-save-row').hidden, false);
  assert.strictEqual(el('video-preview').src, 'blob:clip');
  assert.strictEqual(el('play-video').disabled, false);

  // Sending an uploaded clip: Matroska bytes, RGB thumbnail, loop and save flags.
  el('video-loop').checked = true;
  el('video-save').checked = true;
  await fire(el('play-video'), 'click');
  await flush();
  // Saving reloads the open gallery, so look for the video request itself.
  const videoIndex = requests.indexOf(lastTo('/api/wall/video'));
  assert.ok(requests.slice(videoIndex).some(r => r.url === '/api/wall/gallery'), 'gallery reloaded after save');
  const clipSent = body(requests[videoIndex]);
  assert.deepStrictEqual(Object.keys(clipSent).sort(), ['clip', 'loop', 'save', 'thumb']);
  assert.deepStrictEqual(Buffer.from(clipSent.clip, 'base64'), clipBytes);
  const thumb = Buffer.from(clipSent.thumb, 'base64');
  assert.strictEqual(thumb.length, PICTURE_BYTES);
  assert.deepStrictEqual([...thumb.subarray(0, 6)], [9, 8, 7, 9, 8, 7]);
  assert.deepStrictEqual([clipSent.loop, clipSent.save], [true, true]);
  assert.strictEqual(el('result').textContent, 'Video playing (loops until the next control). Saved to gallery.');
  el('video-loop').checked = false;
  el('video-save').checked = false;
  await fire(el('play-video'), 'click');
  await flush();
  assert.deepStrictEqual([body(last()).loop, body(last()).save], [false, false]);
  assert.strictEqual(el('result').textContent, 'Video playing once.');

  // A long source is cut to the first 60 s, and the page says so.
  truncated = true;
  await fire(el('video-file'), 'change');
  await flush();
  assert.strictEqual(el('result').textContent, 'Clip ready (60 s, 2 KB). Only the first 60 s were converted.');
  assert.deepStrictEqual(revoked, ['blob:clip'], 'previous preview URL is released');
  truncated = false;

  // YouTube: starting, then the status poll reports playing or an error.
  el('youtube-url').value = ' https://youtu.be/dQw4w9WgXcQ ';
  await fire(el('play-youtube'), 'click');
  await flush();
  assert.deepStrictEqual(body(last()), {youtube: 'https://youtu.be/dQw4w9WgXcQ', loop: false});
  assert.strictEqual(el('result').textContent, 'Starting YouTube video…');
  assert.strictEqual(timers.length, 1);
  assert.strictEqual(timers[0].ms, 2000);
  statusVideo = {state: 'starting', loop: false, source: 'youtube'};
  timers.shift().fn();
  await flush();
  assert.strictEqual(el('result').textContent, 'Starting YouTube video…');
  statusVideo = {state: 'playing', loop: false, source: 'youtube'};
  timers.shift().fn();
  await flush();
  assert.strictEqual(el('result').textContent, 'Video playing once.');
  assert.strictEqual(timers.length, 0, 'polling stops once playing');
  el('video-loop').checked = true;
  await fire(el('play-youtube'), 'click');
  await flush();
  statusVideo = null;
  statusError = 'YouTube link could not be played';
  timers.shift().fn();
  await flush();
  assert.strictEqual(el('result').textContent, 'Error: YouTube link could not be played');
  assert.strictEqual(timers.length, 0);
  statusError = null;
  el('video-loop').checked = false;
  const beforeEmpty = requests.length;
  el('youtube-url').value = '  ';
  await fire(el('play-youtube'), 'click');
  assert.strictEqual(requests.length, beforeEmpty);
  assert.ok(el('result').textContent.startsWith('Error:'));

  // Stop video.
  await fire(el('stop-video'), 'click');
  assert.strictEqual(last().url, '/api/wall/video/stop');
  assert.deepStrictEqual(body(last()), {});
  assert.strictEqual(el('result').textContent, 'Video stopped.');

  // Gallery clip tiles carry a ▶ badge; picking one plays it from the gallery.
  const clipTile = grid.children.find(child => child.className.includes('clip'));
  assert.ok(clipTile.children.some(child => child.textContent === '▶'));
  fire(clipTile, 'click');
  assert.strictEqual(el('video-save-row').hidden, true);
  assert.strictEqual(el('play-video').disabled, false);
  el('video-loop').checked = true;
  await fire(el('play-video'), 'click');
  await flush();
  assert.deepStrictEqual(body(last()), {gallery: clipId, loop: true});
  assert.strictEqual(el('result').textContent, 'Video playing (loops until the next control).');

  // Deleting the selected clip falls back to the converted upload.
  fire(clipTile.children.find(child => child.tagName === 'BUTTON'), 'click');
  await fire(el('delete-confirm'), 'click');
  assert.deepStrictEqual(body(last()), {id: clipId});
  assert.strictEqual(el('result').textContent, 'Clip deleted.');
  assert.strictEqual(el('video-save-row').hidden, false);
  assert.strictEqual(el('play-video').disabled, false);
  console.log('Control page behavior: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
