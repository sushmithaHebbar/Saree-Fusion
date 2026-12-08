// Makes a repeat tile whose opposite edges continue into each other, so joins
// between repeats are hard to see:
// 1. crop the photo's plain backdrop, if it has one;
// 2. even out the tone drift between opposite edges;
// 3. per axis, find the overlap where the pattern best lines up with itself and
//    join along the path of least difference, with a narrow feather. A wide
//    fade would ghost sharp motifs.
const MAX = 480;

/** Pixel bounds of the fabric inside a photo with a flat backdrop. */
export function fabricBounds(d, W, H) {
  const full = { x0: 0, y0: 0, x1: W, y1: H };
  const k = Math.max(2, Math.round(Math.min(W, H) / 60));
  const ch = [[], [], []];
  for (const [X, Y] of [[0, 0], [W - k, 0], [0, H - k], [W - k, H - k]]) {
    for (let y = Y; y < Y + k; y++) for (let x = X; x < X + k; x++) for (let c = 0; c < 3; c++) ch[c].push(d[(y * W + x) * 4 + c]);
  }
  const bg = ch.map((a) => a.sort((p, q) => p - q)[a.length >> 1]);
  const near = (x, y) => {
    const i = (y * W + x) * 4;
    return Math.hypot(d[i] - bg[0], d[i + 1] - bg[1], d[i + 2] - bg[2]) < 32;
  };
  const share = (n, at) => { let s = 0; for (let j = 0; j < n; j++) if (at(j)) s++; return s / n; };
  const walk = (max, n, at) => { let i = 0; while (i < max && share(n, (j) => at(i, j)) > 0.35) i++; return i; };
  const mx = Math.round(W * 0.2), my = Math.round(H * 0.2);
  const cut = [walk(mx, H, (i, j) => near(i, j)), walk(mx, H, (i, j) => near(W - 1 - i, j)),
    walk(my, W, (i, j) => near(j, i)), walk(my, W, (i, j) => near(j, H - 1 - i))];
  // Reaching the limit means the fabric itself has this colour: not a backdrop
  if (cut[0] >= mx || cut[1] >= mx || cut[2] >= my || cut[3] >= my) return full;
  const inX = Math.round(W * 0.025), inY = Math.round(H * 0.025);   // frayed, shadowed edge
  const e = (v, inset) => (v ? v + inset : 0);
  return { x0: e(cut[0], inX), x1: W - e(cut[1], inX), y0: e(cut[2], inY), y1: H - e(cut[3], inY) };
}

// Join the right edge into the left one; returns a narrower, x-periodic image
function wrapX(px, W, H) {
  const diff = (xa, xb, y) => {
    let s = 0;
    for (let c = 0; c < 4; c++) { const v = px[(y * W + xa) * 4 + c] - px[(y * W + xb) * 4 + c]; s += v * v; }
    return s;
  };
  const lo = Math.max(2, Math.round(W * 0.05)), hi = Math.max(lo + 1, Math.round(W * 0.4));
  const sy = Math.max(1, H >> 7);
  let best = Infinity, ov = lo;
  for (let o = lo; o <= hi; o++) {
    let s = 0, n = 0;
    for (let y = 0; y < H; y += sy) for (let x = 0; x < o; x += 2) { s += diff(x, W - o + x, y); n++; }
    // Slight preference for keeping more of the image
    const score = (s / n) * (1 + 0.5 * (o - lo) / W);
    if (score < best) { best = score; ov = o; }
  }
  const w = W - ov;
  // Least-difference path down the overlap
  const cost = new Float64Array(ov * H);
  for (let y = 0; y < H; y++) for (let x = 0; x < ov; x++) {
    let m = 0;
    if (y) m = Math.min(cost[(y - 1) * ov + x], x ? cost[(y - 1) * ov + x - 1] : Infinity, x < ov - 1 ? cost[(y - 1) * ov + x + 1] : Infinity);
    cost[y * ov + x] = m + diff(x, w + x, y);
  }
  const path = new Int32Array(H);
  for (let y = H - 1; y >= 0; y--) {
    const a = y === H - 1 ? 0 : Math.max(0, path[y + 1] - 1), b = y === H - 1 ? ov - 1 : Math.min(ov - 1, path[y + 1] + 1);
    path[y] = a;
    for (let x = a; x <= b; x++) if (cost[y * ov + x] < cost[y * ov + path[y]]) path[y] = x;
  }
  const f = Math.min(2.5, ov / 4);
  const out = new Float32Array(w * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < w; x++) {
    const o = (y * w + x) * 4, i = (y * W + x) * 4;
    let k = 1;
    if (x < ov) {
      k = Math.max(0, Math.min(1, (x - path[y] + f) / (2 * f)));
      // Whatever the path, the tile's outer columns must match their neighbour
      k = Math.min(k, (x + 0.5) / f > 1 ? 1 : (x + 0.5) / f / 2);
      k = Math.max(k, (ov - x) <= f ? 1 - (ov - x - 0.5) / f / 2 : 0);
    }
    for (let c = 0; c < 4; c++) out[o + c] = px[i + c] * k + (k < 1 ? px[i + w * 4 + c] * (1 - k) : 0);
  }
  return { px: out, w };
}

const transpose = (px, W, H) => {
  const t = new Float32Array(px.length);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) for (let c = 0; c < 4; c++) t[(x * H + y) * 4 + c] = px[(y * W + x) * 4 + c];
  return t;
};

// Pure: RGBA pixels in, periodic RGBA tile out. xOnly joins left to right only,
// for borders: their top and bottom edges are part of the design.
export function wrapPixels(src, W, H, xOnly = false) {
  const px = Float32Array.from(src);
  const strip = Math.max(1, Math.round(Math.min(W, H) * 0.06));
  const mean = (x0, x1, y0, y1) => {
    const s = [0, 0, 0]; let n = 0;
    for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++, n++) for (let c = 0; c < 3; c++) s[c] += px[(y * W + x) * 4 + c];
    return s.map((v) => v / n);
  };
  const l = mean(0, strip, 0, H), r = mean(W - strip, W, 0, H);
  const t = mean(0, W, 0, strip), b = mean(0, W, H - strip, H);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) for (let c = 0; c < 3; c++) {
    px[(y * W + x) * 4 + c] -= (r[c] - l[c]) * (x / W - 0.5) + (xOnly ? 0 : (b[c] - t[c]) * (y / H - 0.5));
  }
  const a = wrapX(px, W, H);
  if (xOnly) return { data: Uint8ClampedArray.from(a.px), w: a.w, h: H };
  const v = wrapX(transpose(a.px, a.w, H), H, a.w);
  return { data: Uint8ClampedArray.from(transpose(v.px, v.w, a.w)), w: a.w, h: v.w };
}

const cache = new WeakMap(), rowCache = new WeakMap();

/** Tile to repeat for a prepared motif. A cut-out single motif has no edge to hide. */
export function seamlessTile(motif, xOnly = false) {
  if (!motif || motif.single) return motif;
  const store = xOnly ? rowCache : cache;
  if (store.has(motif)) return store.get(motif);
  let out = motif;
  try {
    const k = Math.min(1, MAX / Math.max(motif.width, motif.height));
    const W = Math.round(motif.width * k), H = Math.round(motif.height * k);
    if (Math.min(W, H) >= 16) {
      const c = document.createElement('canvas');
      c.width = W; c.height = H;
      const ctx = c.getContext('2d', { willReadFrequently: true });
      ctx.drawImage(motif.src, 0, 0, W, H);
      const f = fabricBounds(ctx.getImageData(0, 0, W, H).data, W, H);
      const fw = f.x1 - f.x0, fh = f.y1 - f.y0;
      const r = wrapPixels(ctx.getImageData(f.x0, f.y0, fw, fh).data, fw, fh, xOnly);
      c.width = r.w; c.height = r.h;
      ctx.putImageData(new ImageData(r.data, r.w, r.h), 0, 0);
      out = { ...motif, src: c, width: r.w, height: r.h };
    }
  } catch { /* unreadable (cross-origin) image: tile it as uploaded */ }
  store.set(motif, out);
  return out;
}
