const assert = require('assert');
const path = require('path');

const crop = require(path.join(__dirname, '../wall-display/scripts/led/image-crop.js'));
const g = crop.geometry;
const round = rect => Object.fromEntries(Object.entries(rect).map(([k, v]) => [k, Math.round(v * 1e6) / 1e6]));

assert.strictEqual(typeof crop.create, 'function');
assert.strictEqual(g.coverScale(400, 400, 128, 64), 0.32);
assert.strictEqual(g.coverScale(100, 20, 128, 64), 3.2);
assert.deepStrictEqual(g.rotatedSize(3000, 4000, 1), {width: 4000, height: 3000});
assert.deepStrictEqual(g.rotatedSize(3000, 4000, 2), {width: 3000, height: 4000});
assert.deepStrictEqual(g.rotatedSize(3000, 4000, 4), {width: 3000, height: 4000});

// Portrait photo, three turns, zoom past max, dragged far past the edge: still fully covered.
const {width: w, height: h} = g.rotatedSize(3000, 4000, 3);
const v = g.clampOffset({x: -1e6, y: 1e6, zoom: 99}, w, h, 128, 64, 8);
assert.strictEqual(v.zoom, 8);
const r = g.sourceRect(v, w, h, 128, 64);
assert.ok(r.sx >= 0 && r.sy >= 0 && r.sx + r.sw <= w + 1e-9 && r.sy + r.sh <= h + 1e-9, JSON.stringify(r));
assert.ok(Math.abs(r.sw / r.sh - 2) < 1e-9);

// Zoom below 1 clamps to "just covers"; offset clamps to the nearest valid edge.
const z = g.clampOffset({x: 0, y: 0, zoom: 0.1}, 400, 400, 128, 64, 8);
assert.strictEqual(z.zoom, 1);
assert.deepStrictEqual(round(g.sourceRect(z, 400, 400, 128, 64)), {sx: 0, sy: 0, sw: 400, sh: 200});

// A centred view stays centred.
const c = g.clampOffset({x: 200, y: 200, zoom: 1}, 400, 400, 128, 64, 8);
assert.deepStrictEqual(round(g.sourceRect(c, 400, 400, 128, 64)), {sx: 0, sy: 100, sw: 400, sh: 200});

// Zooming at a point keeps that source point under the pointer.
const before = g.clampOffset({x: 200, y: 200, zoom: 1}, 400, 400, 128, 64, 8);
const after = g.zoomAt(before, 2, 0.25, 0.5, 400, 400, 128, 64, 8);
const rb = g.sourceRect(before, 400, 400, 128, 64);
const ra = g.sourceRect(after, 400, 400, 128, 64);
assert.ok(Math.abs((rb.sx + 0.25 * rb.sw) - (ra.sx + 0.25 * ra.sw)) < 1e-9);
assert.strictEqual(after.zoom, 2);

console.log('Image crop geometry: OK');

// Minimal fake DOM to drive pointer handling.
function fakeElement() {
  const listeners = {};
  const draws = [];
  const smoothings = [];
  const qualities = [];
  const puts = [];
  let element;
  const context = {
    imageSmoothingEnabled: true, imageSmoothingQuality: 'low',
    clearRect() {}, translate() {}, rotate() {},
    drawImage(...args) { draws.push(args); smoothings.push(this.imageSmoothingEnabled); qualities.push(this.imageSmoothingQuality); },
    createImageData(w, h) { return {data: new Uint8ClampedArray(w * h * 4)}; },
    getImageData() {
      const data = new Uint8ClampedArray(element.width * element.height * 4);
      for (let y = 0; y < element.height; y++) for (let x = 0; x < element.width; x++) {
        // A simulated one-pixel stripe pattern aliases to black when reduced
        // without filtering, but averages to gray when prefiltered.
        const value = element.width === 512 ? (this.imageSmoothingEnabled ? 50 : 0) : 20;
        data.set([value, value, value, 255], (y * element.width + x) * 4);
      }
      return {data};
    },
    putImageData(image) { puts.push(image); }
  };
  element = {
    style: {}, listeners, draws, smoothings, qualities, puts, width: 0, height: 0, clientWidth: 256,
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    removeEventListener() {}, setAttribute() {}, remove() {}, setPointerCapture() {}, append() {},
    getBoundingClientRect: () => ({left: 0, top: 0, width: 256, height: 128}),
    getContext: () => context
  };
  return element;
}
const created = [];
const doc = {
  getElementById: () => null,
  head: {appendChild() {}},
  createElement: () => { const e = fakeElement(); created.push(e); return e; }
};
global.createImageBitmap = async () => ({width: 400, height: 400});
const dispatch = (target, type, event) => (target.listeners[type] || []).forEach(fn => fn(
  Object.assign({preventDefault() {}}, event)));

(async () => {
  let changes = 0;
  const instance = crop.create({ownerDocument: doc, append() {}},
                               {width: 128, height: 64, onChange: () => { changes++; }});
  const frame = created[1];
  await instance.load({});
  const sy = () => { const out = instance.toCanvas(); return out.draws[0][2]; };
  assert.strictEqual(sy(), 100);
  const defaultCanvas = instance.toCanvas();
  assert.deepStrictEqual([...defaultCanvas.puts[0].data.subarray(0, 4)], [50, 50, 50, 255], 'default is full anti-aliasing');
  const crispCanvas = instance.toCanvas(0);
  assert.strictEqual(crispCanvas.smoothings[0], false, 'zero strength uses nearest-neighbor rendering');
  const smoothCanvas = instance.toCanvas(100);
  assert.deepStrictEqual([...smoothCanvas.puts[0].data.subarray(0, 4)], [50, 50, 50, 255]);
  const blendedCanvas = instance.toCanvas(50);
  assert.deepStrictEqual([...blendedCanvas.puts[0].data.subarray(0, 4)], [35, 35, 35, 255]);
  instance.setAntiAliasStrength(50);
  assert.strictEqual(frame.draws[frame.draws.length - 1][0].puts[0].data[0], 35,
                     'the large crop frame displays the same blended pixels');
  // Capture lost without pointerup (e.g. the frame was hidden mid-drag).
  dispatch(frame, 'pointerdown', {pointerId: 1, clientX: 100, clientY: 50});
  dispatch(frame, 'lostpointercapture', {pointerId: 1});
  // The next one-finger drag must pan, not be treated as a pinch.
  dispatch(frame, 'pointerdown', {pointerId: 2, clientX: 100, clientY: 50});
  dispatch(frame, 'pointermove', {pointerId: 2, clientX: 100, clientY: 90});
  assert.strictEqual(sy(), 37.5);
  console.log('Image crop pointers: OK');

  // A text-free rotate button sits in the toolbar next to the zoom slider.
  const rotate = created.find(e => e.type === 'button');
  assert.ok(rotate, 'rotate button exists');
  assert.strictEqual(rotate.textContent, '↻');
  assert.strictEqual(rotate.title, 'Rotate 90° clockwise');
  const before = changes;
  dispatch(rotate, 'click', {});
  assert.strictEqual(changes, before + 1);
  const noRotate = crop.create({ownerDocument: doc, append() {}}, {width: 128, height: 64, rotate: false});
  assert.ok(noRotate);
  console.log('Image crop toolbar: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
