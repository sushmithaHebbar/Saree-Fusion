"""Offline wearable drape: maps the exact uploaded swatches onto the mannequin.

100% local (OpenCV / NumPy). No API keys, no network.

The mannequin photo is fixed, so the parts of its saree are traced here once:
each border band as a list of cross-sections, the pallu as a four-corner panel.
Everything else inside the garment is body.

1. Crops each swatch photo to the fabric itself and blends its opposite edges,
   so repeats show no joins.
2. Takes the drape outline from the photo (garment against white backdrop).
3. Bends the border swatch along every band and sets the pallu in perspective.
4. Re-applies the photo's own folds and light, read from each part's ground
   colour so the old print does not show through.
"""

import os

import cv2
import numpy as np

# Geometry, in pixels of the mannequin photo
PHOTO_SIZE = (1024, 680)    # height, width
OUTLINE = [(205, 199), (227, 179), (267, 158), (329, 133), (386, 129), (408, 145), (424, 200),
           (444, 290), (460, 400), (490, 560), (504, 712), (530, 800), (556, 930), (580, 976),
           (480, 990), (300, 990), (196, 978), (140, 958), (160, 894), (182, 780), (188, 700),
           (188, 620), (194, 560), (195, 480), (199, 400), (210, 300), (208, 245)]
# Border bands: cross-sections (first edge, second edge) in order along the band
BANDS = [
    # shoulder
    [((206, 199), (228, 275)), ((229, 180), (252, 241)), ((268, 159), (285, 215)),
     ((329, 134), (333, 191)), ((385, 129), (378, 175)), ((408, 146), (410, 169))],
    # pleat band, running down to the left hip
    [((302, 398), (302, 475)), ((278, 420), (280, 493)), ((252, 449), (262, 512)),
     ((228, 480), (246, 531)), ((210, 516), (230, 562)), ((202, 552), (224, 580))],
    # hem
    [((163, 895), (145, 964)), ((205, 906), (204, 981)), ((264, 914), (262, 988)),
     ((308, 911), (308, 986))],
    # front fall (drawn last: it lies over the others)
    [((295, 310), (353, 297)), ((299, 470), (361, 470)), ((302, 640), (366, 640)),
     ((304, 820), (369, 820)), ((306, 990), (373, 990))],
]
PALLU = [(366, 722), (497, 713), (582, 980), (372, 990)]
# (hue, hue range, min sat, max sat) of each part's ground colour in the photo
GROUND = {1: (95, 10, 150, 255), 2: (170, 12, 120, 255), 3: (11, 9, 60, 175)}

SHADE_RANGE = (0.55, 1.18)  # clamp so swatch colours are not crushed / blown
BODY_TILE_FRAC = 0.16       # body motif tile height as a fraction of image height
FOLD_SHIFT_PX = 14          # how far the print bends into a fold


def _crop_by_texture(img, pad_frac=0.06):
    """Fallback crop: fabric is detailed (weave, motifs), a backdrop is plain."""
    h, w = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    mag = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    k = max(9, (min(h, w) // 25) | 1)
    busy = cv2.blur(mag, (k, k))
    fg = (busy > 0.35 * np.percentile(busy, 90)).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    if n <= 1:
        return img
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, bw, bh = stats[i, :4]
    if bw * bh < 0.25 * h * w:
        return img
    px, py = int(bw * pad_frac), int(bh * pad_frac)
    return img[y + py:y + bh - py, x + px:x + bw - px]


def _crop_fabric(img, pad_frac=0.06):
    """Crop a swatch photo to the fabric, dropping a uniform studio background.

    The background colour is estimated from the image corners; the largest
    region that differs from it is the fabric. A small inset removes the
    frayed / shadowed edge. Returns the image unchanged when no clear
    background is found (e.g. an edge-to-edge fabric scan).
    """
    h, w = img.shape[:2]
    c = max(2, min(h, w) // 40)
    corners = np.concatenate([img[:c, :c].reshape(-1, 3), img[:c, -c:].reshape(-1, 3),
                              img[-c:, :c].reshape(-1, 3), img[-c:, -c:].reshape(-1, 3)])
    bg = np.median(corners, axis=0)
    if corners.astype(np.float32).std(axis=0).mean() > 18:
        return _crop_by_texture(img, pad_frac)        # textured / uneven backdrop
    diff = np.linalg.norm(img.astype(np.float32) - bg, axis=2)
    fg = (diff > 38).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    if n <= 1:
        return _crop_by_texture(img, pad_frac)
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, bw, bh = stats[i, :4]
    if bw * bh < 0.25 * h * w:
        return _crop_by_texture(img, pad_frac)
    px, py = int(bw * pad_frac), int(bh * pad_frac)
    return img[y + py:y + bh - py, x + px:x + bw - px]


def _flatten_lighting(img):
    """Remove the photo's slow lighting gradient so tiles join without steps.

    Divides out a heavily blurred luminance and restores the mean, so the
    swatch's pattern and average colour are unchanged.
    """
    f = img.astype(np.float32)
    lum = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    low = cv2.GaussianBlur(lum, (0, 0), max(img.shape[:2]) / 6)
    gain = (lum.mean() / np.maximum(low, 1.0))[:, :, None]
    f = f * gain
    # Residual row / column drift of the GROUND (what makes tile joins
    # visible). Medians track the ground and ignore zari motifs; smoothed
    # over more than one motif spacing so motifs themselves are untouched.
    sig = max(img.shape[:2]) / 18
    for axis in (1, 0):
        lum2 = f.mean(axis=2)
        prof = np.median(lum2, axis=axis).astype(np.float32).reshape(-1, 1)
        prof = cv2.GaussianBlur(prof, (1, 0), sigmaX=0.1, sigmaY=sig).ravel()
        g = float(np.median(prof)) / np.maximum(prof, 1.0)
        f = f * (g[:, None, None] if axis == 1 else g[None, :, None])
    return np.clip(f, 0, 255).astype(np.uint8)


def _tile(swatch, h, w, tile_h):
    """Tile a swatch across (h, w) at tile height tile_h, aspect preserved."""
    sh, sw = swatch.shape[:2]
    tile_h = max(8, int(round(tile_h)))
    tile_w = max(8, int(round(tile_h * sw / max(1, sh))))
    tile = cv2.resize(swatch, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
    reps_y = h // tile_h + 2
    reps_x = w // tile_w + 2
    return np.tile(tile, (reps_y, reps_x, 1))[:h, :w]


def _wrap_axis(img, axis):
    """Join one pair of opposite edges: overlap where they match best, cross-fade."""
    a = np.swapaxes(img, 0, 1) if axis == 0 else img
    a = a.astype(np.float32)
    w = a.shape[1]
    lo, hi = max(2, w // 20), max(3, w // 4)
    ov = min(range(lo, hi), key=lambda o: np.mean((a[:, :o] - a[:, w - o:]) ** 2), default=lo)
    out = a[:, :w - ov].copy()
    k = np.linspace(0, 1, ov, dtype=np.float32)[None, :, None]
    out[:, :ov] = out[:, :ov] * k + a[:, w - ov:] * (1 - k)
    out = out.astype(np.uint8)
    return np.swapaxes(out, 0, 1) if axis == 0 else out


def _cover(swatch, box_h, box_w):
    """Resize to cover (box_h, box_w) with aspect preserved, centre-cropped."""
    sh, sw = swatch.shape[:2]
    k = max(box_h / max(1, sh), box_w / max(1, sw))
    rs = cv2.resize(swatch, (max(1, int(np.ceil(sw * k))), max(1, int(np.ceil(sh * k)))),
                    interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    y0 = (rs.shape[0] - box_h) // 2
    x0 = (rs.shape[1] - box_w) // 2
    return rs[y0:y0 + box_h, x0:x0 + box_w]


def _band_layer(border, shape):
    """Border swatch bent along each traced band, and the band mask."""
    h, w = shape
    layer = np.zeros((h, w, 3), np.uint8)
    mask = np.zeros((h, w), np.uint8)
    for band in BANDS:
        pts = np.float32(band)
        thick = float(np.mean(np.linalg.norm(pts[:, 0] - pts[:, 1], axis=1)))
        th = int(round(thick * 2))
        tw = max(8, int(round(th * border.shape[1] / border.shape[0])))
        tile = cv2.resize(border, (tw, th), interpolation=cv2.INTER_AREA)
        along = 0.0
        for i in range(len(pts) - 1):
            (a0, b0), (a1, b1) = pts[i], pts[i + 1]
            length = float(np.linalg.norm((a1 + b1) - (a0 + b0))) / 2
            span = max(2.0, length * th / thick)
            start = along % tw
            strip = np.tile(tile, (1, int((start + span) // tw) + 2, 1))
            src = np.float32([(start, 0), (start + span, 0), (start + span, th), (start, th)])
            dst = np.float32([a0, a1, b1, b0])
            warped = cv2.warpPerspective(strip, cv2.getPerspectiveTransform(src, dst), (w, h),
                                         flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            piece = np.zeros((h, w), np.uint8)
            cv2.fillConvexPoly(piece, np.int32(np.round(dst)), 1)
            piece = cv2.dilate(piece, np.ones((2, 2), np.uint8))    # no hairline joins
            layer[piece > 0] = warped[piece > 0]
            mask |= piece
            along += span
    return layer, mask


def _pallu_layer(pallu, shape):
    """Pallu swatch covering its panel once, in the panel's perspective."""
    h, w = shape
    quad = np.float32(PALLU)
    bw = int(np.linalg.norm(quad[2] - quad[3]))
    bh = int(np.linalg.norm(quad[3] - quad[0]))
    src = np.float32([(0, 0), (bw, 0), (bw, bh), (0, bh)])
    layer = cv2.warpPerspective(_cover(pallu, bh, bw), cv2.getPerspectiveTransform(src, quad),
                                (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    mask = np.zeros(shape, np.uint8)
    cv2.fillConvexPoly(mask, np.int32(PALLU), 1)
    return layer, mask


def _silhouette(base):
    """The garment's outline: everything but white backdrop within OUTLINE."""
    hsv = cv2.cvtColor(base, cv2.COLOR_BGR2HSV)
    cloth = ((255 - base.min(axis=2).astype(np.int16) > 24) | (hsv[:, :, 1] > 40)).astype(np.uint8)
    area = np.zeros(cloth.shape, np.uint8)
    cv2.fillPoly(area, [np.int32(OUTLINE)], 1)
    cloth = cv2.morphologyEx(cloth & area, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(cloth, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    sil = np.zeros_like(cloth)
    cv2.drawContours(sil, [max(contours, key=cv2.contourArea)], -1, 1, thickness=cv2.FILLED)
    return sil


def _shading(base, labels):
    """Folds and light of the photo, 1.0 = flat cloth, read per part.

    Only pixels of a part's ground colour are sampled (motifs and zari are
    skipped), at the finest blur that finds enough of them, so pleats stay
    sharp while the old print disappears.
    """
    hsv = cv2.cvtColor(base, cv2.COLOR_BGR2HSV)
    hue, sat = hsv[:, :, 0].astype(np.int16), hsv[:, :, 1]
    value = hsv[:, :, 2].astype(np.float32)
    shade = np.ones(labels.shape, np.float32)
    for part, (h0, rng, s0, s1) in GROUND.items():
        region = labels == part
        dist = np.minimum(np.abs(hue - h0), 180 - np.abs(hue - h0))
        ground = (region & (dist <= rng) & (sat >= s0) & (sat <= s1)).astype(np.float32)
        if ground.sum() < 100:
            continue
        light = value / float(np.percentile(value[ground > 0], 65))
        filled = np.ones_like(light)
        for sigma in (24, 8, 3, 1.2):                       # coarse to fine
            weight = cv2.GaussianBlur(ground, (0, 0), sigma)
            local = cv2.GaussianBlur(light * ground, (0, 0), sigma) / np.maximum(weight, 1e-6)
            trust = np.clip(weight / 0.25, 0, 1)
            filled = filled * (1 - trust) + local * trust
        shade[region] = filled[region]
    return np.clip(shade, *SHADE_RANGE)


def _find_base(assets_dir, demo_dir):
    path = os.path.join(assets_dir, "mannequin_base.jpg")
    return path if os.path.exists(path) else os.path.join(demo_dir, "wearable_output.jpg")


def render_wearable(body_path, pallu_path, border_path, out_path, assets_dir, demo_dir):
    """Compose the wearable image. Returns True on success."""
    base = cv2.imread(_find_base(assets_dir, demo_dir))
    body = cv2.imread(body_path)
    pallu = cv2.imread(pallu_path)
    border = cv2.imread(border_path)
    if base is None or body is None or pallu is None or border is None:
        print("Wearable drape: missing mannequin base or swatch.")
        return False
    if base.shape[:2] != PHOTO_SIZE:
        print("Wearable drape: mannequin photo differs from the traced one.")
        return False
    h, w = PHOTO_SIZE
    body, border, pallu = _crop_fabric(body), _crop_fabric(border), _crop_fabric(pallu)

    sil = _silhouette(base)
    border_layer, border_mask = _band_layer(_wrap_axis(_flatten_lighting(border), 1), PHOTO_SIZE)
    pallu_layer, pallu_mask = _pallu_layer(pallu, PHOTO_SIZE)
    labels = sil.copy()                                      # 1 = body
    labels[(pallu_mask > 0) & (sil > 0)] = 3
    labels[(border_mask > 0) & (sil > 0)] = 2
    shade = _shading(base, labels)

    # Body print, shifted slightly where the cloth turns into a fold
    tile = _wrap_axis(_wrap_axis(_flatten_lighting(body), 1), 0)
    body_layer = _tile(tile, h, w, h * BODY_TILE_FRAC)
    xs, ys = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    shift = (cv2.GaussianBlur(shade, (0, 0), 4) - 1.0) * FOLD_SHIFT_PX
    body_layer = cv2.remap(body_layer, xs + shift, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)

    fabric = np.zeros((h, w, 3), np.float32)
    total = np.zeros((h, w), np.float32)
    for part, layer in ((1, body_layer), (2, border_layer), (3, pallu_layer)):
        alpha = cv2.GaussianBlur((labels == part).astype(np.float32), (0, 0), 0.7)
        fabric += layer.astype(np.float32) * alpha[:, :, None]
        total += alpha
    fabric /= np.maximum(total, 1e-6)[:, :, None]

    outer = cv2.GaussianBlur(cv2.dilate(sil, np.ones((3, 3), np.uint8)).astype(np.float32), (0, 0), 0.7)
    # The dilated rim has no fabric of its own: borrow the nearest part's colour
    rim = ((outer > 0) & (total < 0.5)).astype(np.uint8)
    fabric = cv2.inpaint(np.clip(fabric, 0, 255).astype(np.uint8), rim, 3, cv2.INPAINT_TELEA)
    fabric = fabric.astype(np.float32) * shade[:, :, None]
    out = base.astype(np.float32) * (1.0 - outer[:, :, None]) + fabric * outer[:, :, None]
    return bool(cv2.imwrite(out_path, np.clip(out, 0, 255).astype(np.uint8)))
