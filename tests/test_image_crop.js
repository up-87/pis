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
