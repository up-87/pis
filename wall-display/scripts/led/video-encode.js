/*
 * VideoEncode: a small, dependency-free video clip converter.
 *
 * Plays a video file hidden and faster than real time, centre-crops every
 * frame to the output's aspect ratio, scales it down, encodes it with
 * WebCodecs and wraps the result in a Matroska/WebM file.
 *
 *   if (VideoEncode.supported()) {
 *     const {blob, thumbnail, seconds, truncated} = await VideoEncode.convert(file,
 *       {width: 128, height: 64, maxSeconds: 60, maxFps: 30, onProgress: f => {}});
 *   }
 *
 * Codec: VP8 if the browser can encode it, else VP9, else H.264. There is no
 * real-time fallback for browsers without WebCodecs.
 *
 * Browser: classic <script>, exposes window.VideoEncode. Node: module.exports
 * (geometry, EBML and the muxer are usable without a DOM).
 */
(function (root) {
  'use strict';

  function coverRect(srcW, srcH, outW, outH) {
    const aspect = outW / outH;
    if (srcW / srcH > aspect) {
      const sw = Math.round(srcH * aspect);
      return {sx: Math.round((srcW - sw) / 2), sy: 0, sw: sw, sh: srcH};
    }
    const sh = Math.round(srcW / aspect);
    return {sx: 0, sy: Math.round((srcH - sh) / 2), sw: srcW, sh: sh};
  }

  // --- EBML ------------------------------------------------------------

  function concat(parts) {
    let length = 0;
    for (const part of parts) length += part.length;
    const out = new Uint8Array(length);
    let offset = 0;
    for (const part of parts) { out.set(part, offset); offset += part.length; }
    return out;
  }

  function uint(n) {
    const out = [];
    do { out.unshift(n % 256); n = Math.floor(n / 256); } while (n > 0);
    return new Uint8Array(out);
  }

  function size(n) {
    // A length of k bytes carries 7k bits; the all-ones value means "unknown".
    for (let k = 1; k <= 8; k++) {
      if (n < Math.pow(2, 7 * k) - 1) {
        const out = new Uint8Array(k);
        let rest = n;
        for (let i = k - 1; i >= 0; i--) { out[i] = rest % 256; rest = Math.floor(rest / 256); }
        out[0] |= 0x80 >> (k - 1);
        return out;
      }
    }
    throw new Error('EBML size too large');
  }

  function float(x) {
    const out = new Uint8Array(8);
    new DataView(out.buffer).setFloat64(0, x);
    return out;
  }

  function text(s) {
    return new Uint8Array(Array.from(s, c => c.charCodeAt(0) & 0x7f));
  }

  function element(id, payload) {
    return concat([uint(id), size(payload.length), payload]);
  }

  function elements(id, children) {
    return element(id, concat(children));
  }

  // --- Matroska --------------------------------------------------------

  function simpleBlock(relativeMs, key, data) {
    const header = new Uint8Array(4);
    header[0] = 0x81;  // track number 1
    new DataView(header.buffer).setInt16(1, relativeMs);
    header[3] = key ? 0x80 : 0;
    return element(0xa3, concat([header, data]));
  }

  function muxMatroska(options) {
    const chunks = options.chunks;
    if (!chunks.length || !chunks[0].key) throw new Error('clip must start with a keyframe');
    const webm = options.codecId === 'V_VP8' || options.codecId === 'V_VP9';
    const header = elements(0x1a45dfa3, [
      element(0x4286, uint(1)), element(0x42f7, uint(1)), element(0x42f2, uint(4)),
      element(0x42f3, uint(8)), element(0x4282, text(webm ? 'webm' : 'matroska')),
      element(0x4287, uint(webm ? 2 : 4)), element(0x4285, uint(2))]);
    const info = elements(0x1549a966, [
      element(0x2ad7b1, uint(1000000)), element(0x4489, float(options.durationMs)),
      element(0x4d80, text('wall-video')), element(0x5741, text('wall-video'))]);
    const track = [
      element(0xd7, uint(1)), element(0x73c5, uint(1)), element(0x83, uint(1)),
      element(0x9c, uint(0)), element(0x86, text(options.codecId))];
    if (options.codecPrivate) track.push(element(0x63a2, options.codecPrivate));
    track.push(elements(0xe0, [element(0xb0, uint(options.width)), element(0xba, uint(options.height))]));
    const tracks = elements(0x1654ae6b, [elements(0xae, track)]);
    const clusters = [];
    let cluster = null;
    for (const chunk of chunks) {
      if (chunk.key || chunk.timestampMs - cluster.start > 30000) {
        cluster = {start: chunk.timestampMs, parts: [element(0xe7, uint(chunk.timestampMs))]};
        clusters.push(cluster);
      }
      cluster.parts.push(simpleBlock(chunk.timestampMs - cluster.start, chunk.key, chunk.data));
    }
    const segment = elements(0x18538067, [info, tracks].concat(
      clusters.map(c => elements(0x1f43b675, c.parts))));
    return concat([header, segment]);
  }

  // --- Browser conversion ----------------------------------------------

  const CODECS = [
    {codecId: 'V_VP8', config: {codec: 'vp8'}},
    {codecId: 'V_VP9', config: {codec: 'vp09.00.10.08'}},
    {codecId: 'V_MPEG4/ISO/AVC', config: {codec: 'avc1.42001f', avc: {format: 'avc'}}}
  ];

  function supported() {
    return typeof root.VideoEncoder === 'function' && typeof root.VideoFrame === 'function' &&
      typeof root.HTMLVideoElement === 'function' &&
      'requestVideoFrameCallback' in root.HTMLVideoElement.prototype;
  }

  async function pickCodec(o) {
    for (const candidate of CODECS) {
      const config = Object.assign({width: o.width, height: o.height, bitrate: 400000,
                                    framerate: o.maxFps}, candidate.config);
      try {
        const result = await root.VideoEncoder.isConfigSupported(config);
        if (result.supported) return {codecId: candidate.codecId, config: config};
      } catch (e) { /* try the next codec */ }
    }
    throw new Error('no supported video codec');
  }

  function waitFor(target, event) {
    return new Promise((resolve, reject) => {
      target.addEventListener(event, resolve, {once: true});
      target.addEventListener('error', () => reject(new Error('video could not be read')), {once: true});
    });
  }

  async function convert(file, options) {
    const o = Object.assign({width: 128, height: 64, maxSeconds: 60, maxFps: 30,
                             onProgress: function () {}}, options);
    const codec = await pickCodec(o);
    const doc = root.document;
    const video = doc.createElement('video');
    video.muted = true;
    video.playsInline = true;
    video.preload = 'auto';
    const url = root.URL.createObjectURL(file);
    video.src = url;
    const canvas = doc.createElement('canvas');
    canvas.width = o.width;
    canvas.height = o.height;
    const ctx = canvas.getContext('2d', {willReadFrequently: true});
    ctx.imageSmoothingQuality = 'high';
    const chunks = [];
    let description = null;
    let failure = null;
    const encoder = new root.VideoEncoder({
      output: (chunk, meta) => {
        const data = new Uint8Array(chunk.byteLength);
        chunk.copyTo(data);
        chunks.push({timestampMs: Math.round(chunk.timestamp / 1000), key: chunk.type === 'key', data: data});
        if (meta && meta.decoderConfig && meta.decoderConfig.description) {
          const d = meta.decoderConfig.description;
          description = new Uint8Array(d.buffer ? d.buffer.slice(d.byteOffset, d.byteOffset + d.byteLength) : d);
        }
      },
      error: e => { failure = e; }
    });
    try {
      await waitFor(video, 'loadedmetadata');
      encoder.configure(codec.config);
      const truncated = video.duration > o.maxSeconds;
      const end = Math.min(isFinite(video.duration) ? video.duration : o.maxSeconds, o.maxSeconds);
      const rect = coverRect(video.videoWidth, video.videoHeight, o.width, o.height);
      let lastTime = -Infinity, lastKey = -Infinity, lastPresented = null, drops = 0, rate = 4;
      let thumbnail = null, thumbDistance = Infinity;
      await new Promise((resolve, reject) => {
        let done = false;
        const finish = () => { if (!done) { done = true; video.pause(); resolve(); } };
        const onFrame = (now, meta) => {
          if (done) return;
          if (failure) { done = true; reject(failure); return; }
          const t = meta.mediaTime;
          if (t >= end) { finish(); return; }
          if (lastPresented !== null && meta.presentedFrames - lastPresented > 1 && ++drops > 2 && rate > 1) {
            rate /= 2;  // the browser is skipping frames: slow down
            video.playbackRate = rate;
            drops = 0;
          }
          lastPresented = meta.presentedFrames;
          if (t - lastTime >= 1 / o.maxFps - 0.001) {
            ctx.drawImage(video, rect.sx, rect.sy, rect.sw, rect.sh, 0, 0, o.width, o.height);
            const frame = new root.VideoFrame(canvas, {timestamp: Math.round(t * 1e6)});
            const key = t - lastKey >= 2;
            encoder.encode(frame, {keyFrame: key});
            frame.close();
            if (key) lastKey = t;
            lastTime = t;
            if (Math.abs(t - 1) < thumbDistance) {
              thumbDistance = Math.abs(t - 1);
              thumbnail = ctx.getImageData(0, 0, o.width, o.height);
            }
            o.onProgress(Math.min(t / end, 1));
          }
          video.requestVideoFrameCallback(onFrame);
        };
        video.requestVideoFrameCallback(onFrame);
        video.addEventListener('ended', finish, {once: true});
        video.addEventListener('error', () => { done = true; reject(new Error('video could not be read')); },
                               {once: true});
        video.playbackRate = rate;
        video.play().catch(reject);
      });
      await encoder.flush();
      if (failure) throw failure;
      if (!chunks.length) throw new Error('no frames');
      const durationMs = chunks[chunks.length - 1].timestampMs + Math.round(1000 / o.maxFps);
      const bytes = muxMatroska({width: o.width, height: o.height, codecId: codec.codecId,
                                 codecPrivate: description, durationMs: durationMs, chunks: chunks});
      const type = codec.codecId === 'V_MPEG4/ISO/AVC' ? 'video/x-matroska' : 'video/webm';
      o.onProgress(1);
      return {blob: new root.Blob([bytes], {type: type}), thumbnail: thumbnail,
              seconds: durationMs / 1000, truncated: truncated};
    } finally {
      if (encoder.state !== 'closed') encoder.close();
      video.removeAttribute('src');
      root.URL.revokeObjectURL(url);
    }
  }

  const api = {
    supported: supported,
    convert: convert,
    muxMatroska: muxMatroska,
    geometry: {coverRect: coverRect},
    ebml: {size: size, uint: uint, float: float, element: element}
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.VideoEncode = api;
})(typeof window !== 'undefined' ? window : this);
