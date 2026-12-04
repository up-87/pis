const assert = require('assert');
const path = require('path');

const enc = require(path.join(__dirname, '../wall-display/scripts/led/video-encode.js'));
const bytes = arr => Array.from(arr);

assert.strictEqual(enc.supported(), false, 'no WebCodecs in Node');
assert.strictEqual(typeof enc.convert, 'function');

// Centre crop to 2:1 for common shapes.
const g = enc.geometry;
assert.deepStrictEqual(g.coverRect(1920, 1080, 128, 64), {sx: 0, sy: 60, sw: 1920, sh: 960});
assert.deepStrictEqual(g.coverRect(1080, 1920, 128, 64), {sx: 0, sy: 690, sw: 1080, sh: 540});
assert.deepStrictEqual(g.coverRect(640, 480, 128, 64), {sx: 0, sy: 80, sw: 640, sh: 320});
assert.deepStrictEqual(g.coverRect(300, 100, 128, 64), {sx: 50, sy: 0, sw: 200, sh: 100});
assert.deepStrictEqual(g.coverRect(256, 128, 128, 64), {sx: 0, sy: 0, sw: 256, sh: 128});

// EBML sizes: the all-ones value of each length is reserved.
const e = enc.ebml;
assert.deepStrictEqual(bytes(e.size(1)), [0x81]);
assert.deepStrictEqual(bytes(e.size(126)), [0xfe]);
assert.deepStrictEqual(bytes(e.size(127)), [0x40, 0x7f]);
assert.deepStrictEqual(bytes(e.size(16383)), [0x20, 0x3f, 0xff]);
assert.deepStrictEqual(bytes(e.uint(0)), [0]);
assert.deepStrictEqual(bytes(e.uint(1000000)), [0x0f, 0x42, 0x40]);
assert.deepStrictEqual(bytes(e.float(1)), [0x3f, 0xf0, 0, 0, 0, 0, 0, 0]);
assert.deepStrictEqual(bytes(e.element(0x4286, e.uint(1))), [0x42, 0x86, 0x81, 0x01]);
assert.deepStrictEqual(bytes(e.element(0x1a45dfa3, new Uint8Array(0))), [0x1a, 0x45, 0xdf, 0xa3, 0x80]);

// Muxer output structure.
function find(haystack, needle, from = 0) {
  outer: for (let i = from; i <= haystack.length - needle.length; i++) {
    for (let j = 0; j < needle.length; j++) if (haystack[i + j] !== needle[j]) continue outer;
    return i;
  }
  return -1;
}
const ascii = s => Array.from(Buffer.from(s, 'ascii'));
const chunks = [
  {timestampMs: 0, key: true, data: new Uint8Array([1, 2, 3])},
  {timestampMs: 40, key: false, data: new Uint8Array([4, 5])}
];
const webm = enc.muxMatroska({width: 128, height: 64, codecId: 'V_VP8', durationMs: 80, chunks});
assert.deepStrictEqual(bytes(webm.slice(0, 4)), [0x1a, 0x45, 0xdf, 0xa3]);
assert.ok(find(webm, [0x42, 0x82, 0x84, ...ascii('webm')]) > 0, 'DocType webm');
assert.ok(find(webm, [0x86, 0x85, ...ascii('V_VP8')]) > 0, 'CodecID');
assert.ok(find(webm, [0xb0, 0x81, 128]) > 0, 'PixelWidth');
assert.ok(find(webm, [0xba, 0x81, 64]) > 0, 'PixelHeight');
assert.ok(find(webm, [0x18, 0x53, 0x80, 0x67]) > 0, 'Segment');
assert.ok(find(webm, [0x1f, 0x43, 0xb6, 0x75]) > 0, 'Cluster');
const first = find(webm, [0xa3, 0x87, 0x81, 0x00, 0x00, 0x80, 1, 2, 3]);
const second = find(webm, [0xa3, 0x86, 0x81, 0x00, 0x28, 0x00, 4, 5]);
assert.ok(first > 0 && second > first, 'two SimpleBlocks, keyframe flag only on the first');
assert.strictEqual(find(webm, ascii('matroska')), -1);

const avc = enc.muxMatroska({width: 128, height: 64, codecId: 'V_MPEG4/ISO/AVC',
  codecPrivate: new Uint8Array([9, 9, 9]), durationMs: 40, chunks: chunks.slice(0, 1)});
assert.ok(find(avc, [0x42, 0x82, 0x88, ...ascii('matroska')]) > 0, 'DocType matroska for AVC');
assert.ok(find(avc, [0x63, 0xa2, 0x83, 9, 9, 9]) > 0, 'CodecPrivate');

// A new cluster starts at every keyframe, so relative timecodes stay small.
const long = enc.muxMatroska({width: 128, height: 64, codecId: 'V_VP8', durationMs: 4000, chunks: [
  {timestampMs: 0, key: true, data: new Uint8Array([1])},
  {timestampMs: 2000, key: true, data: new Uint8Array([2])}]});
const c1 = find(long, [0x1f, 0x43, 0xb6, 0x75]);
const c2 = find(long, [0x1f, 0x43, 0xb6, 0x75], c1 + 1);
assert.ok(c2 > c1, 'second cluster');
assert.ok(find(long, [0xe7, 0x82, 0x07, 0xd0], c2) > c2, 'cluster timecode 2000');

assert.throws(() => enc.muxMatroska({width: 128, height: 64, codecId: 'V_VP8', durationMs: 0, chunks: []}));

console.log('video-encode tests passed');
