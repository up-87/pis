/*
 * ImageCrop: a small, dependency-free image crop and scale selector.
 *
 * A fixed frame with the output's aspect ratio; the user drags the picture
 * under it and zooms with pinch, mouse wheel or a slider. The picture always
 * covers the frame. Works with touch and mouse (Pointer Events).
 *
 *   const crop = ImageCrop.create(container, {width: 128, height: 64, onChange});
 *   // Options: maxZoom (8), maxSource (2048 px), rotate (true: show a ↻ button).
 *   await crop.load(file);  crop.rotate();  crop.toCanvas();  // width x height
 *
 * Browser: classic <script>, exposes window.ImageCrop. Node: module.exports
 * (geometry only is usable without a DOM).
 */
(function (root) {
  'use strict';

  function clamp(value, min, max) {
    return Math.min(Math.max(value, min), max);
  }

  // Frame pixels per source pixel at zoom 1 ("just covers the frame").
  function coverScale(srcW, srcH, frameW, frameH) {
    return Math.max(frameW / srcW, frameH / srcH);
  }

  function rotatedSize(width, height, quarterTurns) {
    return quarterTurns % 2 ? {width: height, height: width} : {width: width, height: height};
  }

  function visibleSize(zoom, srcW, srcH, frameW, frameH) {
    const scale = coverScale(srcW, srcH, frameW, frameH) * zoom;
    return {width: Math.min(frameW / scale, srcW), height: Math.min(frameH / scale, srcH)};
  }

  // view = {x, y, zoom}: x/y are the source coordinates of the frame centre.
  function clampOffset(view, srcW, srcH, frameW, frameH, maxZoom) {
    const zoom = clamp(view.zoom, 1, maxZoom);
    const size = visibleSize(zoom, srcW, srcH, frameW, frameH);
    return {
      x: clamp(view.x, size.width / 2, srcW - size.width / 2),
      y: clamp(view.y, size.height / 2, srcH - size.height / 2),
      zoom: zoom
    };
  }

  function sourceRect(view, srcW, srcH, frameW, frameH) {
    const size = visibleSize(view.zoom, srcW, srcH, frameW, frameH);
    return {
      sx: clamp(view.x - size.width / 2, 0, srcW - size.width),
      sy: clamp(view.y - size.height / 2, 0, srcH - size.height),
      sw: size.width,
      sh: size.height
    };
  }

  // Zoom by factor keeping the source point at frame fraction (fx, fy) in place.
  function zoomAt(view, factor, fx, fy, srcW, srcH, frameW, frameH, maxZoom) {
    const before = sourceRect(view, srcW, srcH, frameW, frameH);
    const px = before.sx + fx * before.sw;
    const py = before.sy + fy * before.sh;
    const zoom = clamp(view.zoom * factor, 1, maxZoom);
    const size = visibleSize(zoom, srcW, srcH, frameW, frameH);
    return clampOffset({
      x: px - fx * size.width + size.width / 2,
      y: py - fy * size.height + size.height / 2,
      zoom: zoom
    }, srcW, srcH, frameW, frameH, maxZoom);
  }

  const STYLE = '.imgcrop-frame{display:block;width:100%;touch-action:none;cursor:grab;' +
    'background:#000;border-radius:6px;user-select:none;-webkit-user-select:none}' +
    '.imgcrop-frame:active{cursor:grabbing}.imgcrop-tools{display:flex;align-items:center;gap:.5rem;margin-top:.5rem}' +
    '.imgcrop-zoom{flex:1;min-width:0;margin:0}.imgcrop-rotate{flex:none;margin:0;min-width:2.75rem;' +
    'min-height:2.75rem;font-size:1.3rem;line-height:1;cursor:pointer}';

  function injectStyle(doc) {
    if (doc.getElementById('imgcrop-style')) return;
    const style = doc.createElement('style');
    style.id = 'imgcrop-style';
    style.textContent = STYLE;
    doc.head.appendChild(style);
  }

  async function decode(blob) {
    if (typeof createImageBitmap === 'function') {
      try {
        return await createImageBitmap(blob, {imageOrientation: 'from-image'});
      } catch (error) { /* fall back to <img> */ }
    }
    const url = URL.createObjectURL(blob);
    try {
      const img = new Image();
      img.decoding = 'async';
      await new Promise((resolve, reject) => {
        img.onload = resolve;
        img.onerror = () => reject(new Error('Unsupported image'));
        img.src = url;
      });
      return img;
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  function create(container, options) {
    const opts = Object.assign({maxZoom: 8, maxSource: 2048, rotate: true, onChange: null}, options);
    const outW = opts.width;
    const outH = opts.height;
    if (!(outW > 0 && outH > 0)) throw new Error('width and height are required');
    const doc = container.ownerDocument;
    injectStyle(doc);

    const frame = doc.createElement('canvas');
    frame.className = 'imgcrop-frame';
    frame.style.aspectRatio = outW + ' / ' + outH;
    const slider = doc.createElement('input');
    slider.type = 'range';
    slider.className = 'imgcrop-zoom';
    slider.min = '1';
    slider.max = String(opts.maxZoom);
    slider.step = '0.01';
    slider.value = '1';
    slider.disabled = true;
    slider.setAttribute('aria-label', 'Zoom');
    const tools = doc.createElement('div');
    tools.className = 'imgcrop-tools';
    tools.append(slider);
    let rotateButton = null;
    if (opts.rotate) {
      rotateButton = doc.createElement('button');
      rotateButton.type = 'button';
      rotateButton.className = 'imgcrop-rotate';
      rotateButton.textContent = '↻';
      rotateButton.title = 'Rotate 90° clockwise';
      rotateButton.setAttribute('aria-label', rotateButton.title);
      rotateButton.disabled = true;
      tools.append(rotateButton);
    }
    container.append(frame, tools);

    let base = null;      // downscaled, unrotated picture
    let source = null;    // base rotated by quarterTurns
    let quarterTurns = 0;
    let view = null;
    let previewStrength = 100;
    const pointers = new Map();
    let pinch = null;

    function geometryArgs() {
      return [source.width, source.height, outW, outH];
    }

    function draw() {
      const cssW = frame.clientWidth;
      if (!cssW) return;
      const ratio = root.devicePixelRatio || 1;
      const w = Math.round(cssW * ratio);
      const h = Math.round(cssW * outH / outW * ratio);
      if (frame.width !== w || frame.height !== h) {
        frame.width = w;
        frame.height = h;
      }
      const ctx = frame.getContext('2d');
      ctx.clearRect(0, 0, w, h);
      if (!source) return;
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(renderOutput(previewStrength), 0, 0, w, h);
    }

    function renderOutput(antiAliasStrength) {
      const out = doc.createElement('canvas');
      out.width = outW;
      out.height = outH;
      if (!source) return out;
      const value = Number(antiAliasStrength);
      const strength = Number.isFinite(value) ? clamp(value, 0, 100) : 0;
      const ctx = out.getContext('2d');
      const r = sourceRect(view, ...geometryArgs());
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(source, r.sx, r.sy, r.sw, r.sh, 0, 0, outW, outH);
      if (!strength) return out;

      const sample = doc.createElement('canvas');
      sample.width = outW * 4;
      sample.height = outH * 4;
      const sampleCtx = sample.getContext('2d');
      sampleCtx.imageSmoothingEnabled = true;
      sampleCtx.imageSmoothingQuality = 'high';
      sampleCtx.drawImage(source, r.sx, r.sy, r.sw, r.sh, 0, 0, sample.width, sample.height);
      const samples = sampleCtx.getImageData(0, 0, sample.width, sample.height).data;
      const image = ctx.getImageData(0, 0, outW, outH);
      const mix = strength / 100;
      for (let y = 0; y < outH; y++) for (let x = 0; x < outW; x++) {
        const i = (y * outW + x) * 4;
        let alpha = 0, red = 0, green = 0, blue = 0;
        for (let sy = 0; sy < 4; sy++) for (let sx = 0; sx < 4; sx++) {
          const j = ((y * 4 + sy) * sample.width + x * 4 + sx) * 4;
          const a = samples[j + 3];
          alpha += a; red += samples[j] * a; green += samples[j + 1] * a; blue += samples[j + 2] * a;
        }
        const originalAlpha = image.data[i + 3];
        const resultAlpha = originalAlpha * (1 - mix) + alpha / 16 * mix;
        const channels = [red, green, blue];
        for (let c = 0; c < 3; c++) {
          image.data[i + c] = resultAlpha ?
            (image.data[i + c] * originalAlpha * (1 - mix) + channels[c] / 16 * mix) / resultAlpha : 0;
        }
        image.data[i + 3] = resultAlpha;
      }
      ctx.putImageData(image, 0, 0);
      return out;
    }

    function update(next) {
      view = clampOffset(next, ...geometryArgs(), opts.maxZoom);
      slider.value = String(view.zoom);
      draw();
      if (opts.onChange) opts.onChange();
    }

    function rebuildSource() {
      const size = rotatedSize(base.width, base.height, quarterTurns);
      source = doc.createElement('canvas');
      source.width = size.width;
      source.height = size.height;
      const ctx = source.getContext('2d');
      ctx.translate(size.width / 2, size.height / 2);
      ctx.rotate(quarterTurns * Math.PI / 2);
      ctx.drawImage(base, -base.width / 2, -base.height / 2);
      update({x: size.width / 2, y: size.height / 2, zoom: 1});
    }

    function zoomBy(factor, fx, fy) {
      if (!source) return;
      update(zoomAt(view, factor, fx, fy, ...geometryArgs(), opts.maxZoom));
    }

    function framePoint(event) {
      const rect = frame.getBoundingClientRect();
      return {fx: (event.clientX - rect.left) / rect.width, fy: (event.clientY - rect.top) / rect.height};
    }

    function onPointerDown(event) {
      if (!source) return;
      frame.setPointerCapture(event.pointerId);
      pointers.set(event.pointerId, {x: event.clientX, y: event.clientY});
      pinch = null;
    }

    function onPointerMove(event) {
      const last = pointers.get(event.pointerId);
      if (!last || !source) return;
      event.preventDefault();
      pointers.set(event.pointerId, {x: event.clientX, y: event.clientY});
      if (pointers.size === 1) {
        const rect = frame.getBoundingClientRect();
        const r = sourceRect(view, ...geometryArgs());
        update({
          x: view.x - (event.clientX - last.x) * r.sw / rect.width,
          y: view.y - (event.clientY - last.y) * r.sh / rect.height,
          zoom: view.zoom
        });
      } else if (pointers.size === 2) {
        const [a, b] = Array.from(pointers.values());
        const distance = Math.hypot(a.x - b.x, a.y - b.y);
        const rect = frame.getBoundingClientRect();
        const fx = ((a.x + b.x) / 2 - rect.left) / rect.width;
        const fy = ((a.y + b.y) / 2 - rect.top) / rect.height;
        if (pinch && pinch.distance > 0) zoomBy(distance / pinch.distance, fx, fy);
        pinch = {distance: distance};
      }
    }

    function onPointerUp(event) {
      pointers.delete(event.pointerId);
      pinch = null;
    }

    function onWheel(event) {
      if (!source) return;
      event.preventDefault();
      const point = framePoint(event);
      zoomBy(Math.exp(-event.deltaY * 0.0015), point.fx, point.fy);
    }

    function onSlider() {
      if (source) zoomBy(Number(slider.value) / view.zoom, 0.5, 0.5);
    }

    frame.addEventListener('pointerdown', onPointerDown);
    frame.addEventListener('pointermove', onPointerMove);
    frame.addEventListener('pointerup', onPointerUp);
    frame.addEventListener('pointercancel', onPointerUp);
    frame.addEventListener('lostpointercapture', onPointerUp);
    frame.addEventListener('wheel', onWheel, {passive: false});
    slider.addEventListener('input', onSlider);
    const resizeObserver = typeof ResizeObserver === 'function' ? new ResizeObserver(draw) : null;
    if (resizeObserver) resizeObserver.observe(frame);

    function setEnabled(enabled) {
      slider.disabled = !enabled;
      if (rotateButton) rotateButton.disabled = !enabled;
    }

    const instance = {
      async load(blob) {
        const image = await decode(blob);
        const width = image.naturalWidth || image.width;
        const height = image.naturalHeight || image.height;
        if (!width || !height) throw new Error('Unsupported image');
        const scale = Math.min(1, opts.maxSource / Math.max(width, height));
        base = doc.createElement('canvas');
        base.width = Math.max(1, Math.round(width * scale));
        base.height = Math.max(1, Math.round(height * scale));
        const ctx = base.getContext('2d');
        ctx.imageSmoothingQuality = 'high';
        ctx.drawImage(image, 0, 0, base.width, base.height);
        if (image.close) image.close();
        quarterTurns = 0;
        setEnabled(true);
        rebuildSource();
      },
      rotate() {
        if (!base) return;
        quarterTurns = (quarterTurns + 1) % 4;
        rebuildSource();
      },
      toCanvas(antiAliasStrength) {
        return renderOutput(antiAliasStrength === undefined ? 100 : antiAliasStrength);
      },
      setAntiAliasStrength(strength) {
        previewStrength = strength;
        draw();
      },
      hasImage() {
        return source !== null;
      },
      clear() {
        base = source = view = null;
        pointers.clear();
        slider.value = '1';
        setEnabled(false);
        draw();
        if (opts.onChange) opts.onChange();
      },
      destroy() {
        if (resizeObserver) resizeObserver.disconnect();
        slider.removeEventListener('input', onSlider);
        frame.remove();
        tools.remove();
        base = source = view = null;
      }
    };
    if (rotateButton) rotateButton.addEventListener('click', () => instance.rotate());
    return instance;
  }

  const api = {
    create: create,
    geometry: {coverScale: coverScale, rotatedSize: rotatedSize, clampOffset: clampOffset,
               sourceRect: sourceRect, zoomAt: zoomAt}
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ImageCrop = api;
})(typeof window !== 'undefined' ? window : this);
