#!/usr/bin/env python3
"""photo_kit: batch-correct marketing photos, export every platform size, build a before/after sheet and branded cards.

Deterministic on purpose: every decision is made by the code and written to report.json, so a reviewer (human or a
small model) only reads the report and the sheets and edits overrides.json, never the pixels.

  python photo_kit.py process IN_DIR OUT_DIR [--config cfg.json] [--overrides overrides.json] [--only stem,stem]
                                             [--profile platforms|web|platforms,web]
  python photo_kit.py cards OUT_DIR CARDS.json [--config cfg.json]      (uses OUT_DIR/<stem>/00_master.png)
  python photo_kit.py verify OUT_DIR       (no metadata left; web files match web-manifest.json and its byte budget)
  python photo_kit.py doctor [--config cfg.json]   (libraries, AVIF/WebP support, brand files, platform-size age)

Every command takes --json: the progress lines are dropped and one JSON summary is printed instead.
Exit codes: 0 ok, 1 problems found (verify: metadata or web file problems; cards: missing masters;
doctor: a problem, not a warning), 2 bad arguments or an unreadable config.

Profiles: platforms (default) = the ad and social sizes in `platforms`; web = site images in `web` (several widths,
AVIF and WebP plus a JPEG fallback, web-manifest.json with srcset strings).
Requires: Pillow (11.2+ for AVIF), numpy, opencv-python-headless; fontTools + brotli only for woff2 fonts.
"""
import argparse, contextlib, csv, datetime, io, json, math, os, platform, struct, sys
from pathlib import Path

import numpy as np
import cv2
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageFont, ImageOps, features

__version__ = "1.4.1"
HERE = Path(__file__).resolve().parent  # <skill-folder>/scripts
DEFAULTS = HERE.parent / "config.default.json"
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}
HEIF_EXTS = {".heic", ".heif"}   # iPhone originals; read when pillow-heif is installed
# Pillow goes by a file's content, not its name: without this list an EPS renamed to photo.jpg reaches Ghostscript.
# "JPEG" includes the multi-picture files (MPO) of phones and cameras.
PHOTO_FORMATS = ("JPEG", "PNG", "WEBP", "TIFF", "HEIF")
OUTPUT_FORMATS = ("JPEG", "PNG", "WEBP", "AVIF")
# What Pillow raises for a file it cannot decode: not an image, truncated, corrupt, or over the pixel limit
UNREADABLE = (OSError, ValueError, EOFError, SyntaxError, Image.DecompressionBombError)
PROFILES = ("platforms", "web")
WEB_EXT = {"avif": ".avif", "webp": ".webp", "jpeg": ".jpg"}
WEB_MANIFEST = "web-manifest.json"
WARNINGS = []   # this run's warnings: printed on stderr and listed in the --json summary


# ---------------------------------------------------------------- config

def deep_merge(a, b):
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def usage_error(msg):
    """Bad arguments, config or overrides: message on stderr, exit code 2."""
    sys.stderr.write(f"error: {msg}\n")
    sys.exit(2)


def warn(msg):
    WARNINGS.append(msg)
    sys.stderr.write(f"warning: {msg}\n")


def did_you_mean(word, options):
    import difflib
    close = difflib.get_close_matches(str(word), [str(o) for o in options], n=1)
    return f" (did you mean '{close[0]}'?)" if close else ""


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def check_config(user, defaults, where, label="config"):
    """Typos warn (the key would be ignored); a wrong type is an error, because the run would crash or mislead later.
    `platforms` and `card_formats` are free-form lists and maps, so only their values' types are not checked."""
    for key, val in user.items():
        if key.startswith("_"):
            continue
        path = f"{where}.{key}" if where else key
        if key not in defaults:
            warn(f"{label}: unknown key '{path}' is ignored{did_you_mean(key, defaults)}")
            continue
        ref = defaults[key]
        if key in ("platforms", "card_formats"):
            continue
        if isinstance(ref, dict):
            if not isinstance(val, dict):
                usage_error(f"{label}: '{path}' must be an object, got {val!r}")
            check_config(val, ref, path, label)
        elif isinstance(ref, bool):
            if not isinstance(val, bool):
                usage_error(f"{label}: '{path}' must be true or false, got {val!r}")
        elif is_num(ref) and not is_num(val):
            usage_error(f"{label}: '{path}' must be a number, got {val!r}")


def load_config(path):
    cfg = json.loads(DEFAULTS.read_text(encoding="utf-8"))
    if path:
        p = Path(path)
        try:
            user = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            usage_error(f"cannot read the config {p}: {e}")
        if not isinstance(user, dict):
            usage_error(f"the config {p} must be a JSON object")
        check_config(user, cfg, "")
        cfg = deep_merge(cfg, user)
        cfg["_base"] = str(p.parent)   # relative brand paths resolve against the project config
    else:
        cfg["_base"] = str(Path.cwd())
    return cfg


OVERRIDE_KEYS = ("skip", "exclude", "web_ratio", "focus", "region", "rotate", "verticals", "wb", "vibrance",
                 "correction")


def check_overrides(ovs, cfg, stems):
    """overrides.json: unknown photos and keys warn (they would be ignored); wrong values stop the run (exit 2)."""
    if not isinstance(ovs, dict):
        usage_error("overrides must be a JSON object: {\"photo-name\": {...}}")
    corr = cfg["correction"]
    ids = [p["id"] for p in cfg["platforms"]]
    for stem, ov in ovs.items():
        if stem.startswith("_"):
            continue
        if stem.lower() not in {s.lower() for s in stems}:
            warn(f"overrides: no photo named '{stem}' in this run{did_you_mean(stem, stems)}")
        if not isinstance(ov, dict):
            usage_error(f"overrides for '{stem}' must be an object, got {ov!r}")
        bad = lambda key, what: usage_error(f"overrides for '{stem}': {key} must be {what}, got {ov[key]!r}")
        for key in ov:
            if key not in OVERRIDE_KEYS:
                warn(f"overrides for '{stem}': unknown key '{key}' is ignored{did_you_mean(key, OVERRIDE_KEYS)}")
        for key in ("skip", "verticals", "wb"):
            if key in ov and not isinstance(ov[key], bool):
                bad(key, "true or false")
        for key in ("rotate", "vibrance", "web_ratio"):
            if key in ov and not is_num(ov[key]):
                bad(key, "a number")
        if "web_ratio" in ov and ov["web_ratio"] <= 0:
            bad("web_ratio", "above 0")
        if "focus" in ov and not (isinstance(ov["focus"], list) and len(ov["focus"]) == 2
                                  and all(is_num(v) and 0 <= v <= 1 for v in ov["focus"])):
            bad("focus", "[x, y] with both between 0 and 1")
        if "region" in ov and not (isinstance(ov["region"], list) and len(ov["region"]) == 4
                                   and all(is_num(v) for v in ov["region"])):
            bad("region", "[x0, y0, x1, y1] between 0 and 1")
        if "exclude" in ov:
            if not isinstance(ov["exclude"], list):
                bad("exclude", "a list of platform ids")
            for pid in ov["exclude"]:
                if pid not in ids:
                    warn(f"overrides for '{stem}': exclude names no platform '{pid}'{did_you_mean(pid, ids)}")
        if "correction" in ov:
            if not isinstance(ov["correction"], dict):
                bad("correction", "an object")
            check_config(ov["correction"], corr, "correction", f"overrides for '{stem}'")


def heif_support():
    """Registers the HEIC/HEIF reader when pillow-heif is installed; False when it is not."""
    try:
        import pillow_heif
    except ImportError:
        return False
    # in the browser (Pyodide) libheif cannot start threads: decode on the calling thread there
    threads = 0 if sys.platform == "emscripten" else pillow_heif.options.DECODE_THREADS
    pillow_heif.register_heif_opener(decode_threads=threads)
    return True


def rel(cfg, p):
    if not p:
        return None
    q = Path(p).expanduser()
    return q if q.is_absolute() else Path(cfg["_base"]) / q


# ---------------------------------------------------------------- load / colour

def open_image(path, formats=PHOTO_FORMATS):
    """Image.open limited to the formats this tool works with (those this Pillow has a reader for)."""
    Image.init()
    return Image.open(path, formats=[f for f in formats if f in Image.OPEN])


# linear sRGB -> XYZ (D50), the matrix of the standard sRGB ICC profile
SRGB_TO_XYZ = np.array([[0.4360747, 0.3850649, 0.1430804], [0.2225045, 0.7168786, 0.0606169],
                        [0.0139322, 0.0971045, 0.7141733]])


def icc_curve(data):
    """An ICC tone curve ('curv' or 'para' tag) as 256 linear values, one per 8-bit level."""
    x = np.linspace(0, 1, 256)
    if data[:4] == b"curv":
        n = struct.unpack(">I", data[8:12])[0]
        if n == 0:
            return x
        v = np.array(struct.unpack(f">{n}H", data[12:12 + 2 * n]), dtype=np.float64)
        return x ** (v[0] / 256) if n == 1 else np.interp(x, np.linspace(0, 1, n), v / 65535)
    if data[:4] != b"para":
        raise ValueError("unknown curve type")
    kind = struct.unpack(">H", data[8:10])[0]
    if kind > 4:
        raise ValueError("unknown parametric curve")
    n = (1, 3, 4, 5, 7)[kind]
    v = [i / 65536 for i in struct.unpack(f">{n}i", data[12:12 + 4 * n])]
    g, a, b, c, d, e, f = v + [1, 0, 0, 0, 0, 0][n - 1:]
    if kind in (1, 2):   # below -b/a the curve is flat, at c
        d, e, f, c = (-b / a if a else 0), c, c, 0
    return np.where(x >= d, np.clip(a * x + b, 0, None) ** g + e, c * x + f)


def matrix_to_srgb(im, icc):
    """RGB image -> sRGB through a matrix profile (Display P3, Adobe RGB ...), for a Pillow without LittleCMS, as in
    the browser. Relative colorimetric with clipping, as LittleCMS does it. ValueError for any other profile."""
    if icc[16:24] != b"RGB XYZ ":
        raise ValueError("not an RGB matrix profile")
    try:
        tags = {}
        for i in range(struct.unpack(">I", icc[128:132])[0]):
            sig, off, size = struct.unpack(">4sII", icc[132 + 12 * i:144 + 12 * i])
            tags[sig] = icc[off:off + size]
        to_xyz = np.array([[v / 65536 for v in struct.unpack(">3i", tags[t][8:20])]
                           for t in (b"rXYZ", b"gXYZ", b"bXYZ")]).T
        curves = [icc_curve(tags[t]).astype(np.float32) for t in (b"rTRC", b"gTRC", b"bTRC")]
    except (KeyError, IndexError, struct.error) as e:
        raise ValueError(f"not an RGB matrix profile ({type(e).__name__})") from e
    m = (np.linalg.inv(SRGB_TO_XYZ) @ to_xyz).astype(np.float32)
    lin = np.linspace(0, 1, 65536)
    encode = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055)
    encode = np.round(encode * 255).astype(np.uint8)
    src = np.asarray(im)
    out = np.empty_like(src)
    for y in range(0, src.shape[0], 256):   # in strips: a 48 MP photo as one float array would need over 500 MB
        strip = src[y:y + 256]
        rgb = np.stack([curves[c][strip[..., c]] for c in range(3)], axis=-1) @ m.T
        out[y:y + 256] = encode[np.clip(rgb * 65535 + 0.5, 0, 65535).astype(np.uint16)]
    return Image.fromarray(out, "RGB")


def to_srgb(im, icc):
    """RGB image -> sRGB from its embedded profile. Raises ValueError when the profile cannot be used."""
    if not features.check("littlecms2"):
        return matrix_to_srgb(im, icc)
    try:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        return ImageCms.profileToProfile(im, src, ImageCms.createProfile("sRGB"), outputMode="RGB")
    except (ImageCms.PyCMSError, OSError, TypeError) as e:
        raise ValueError(str(e)) from e


def load_rgb(path, long_edge, warn_as=None):
    """The photo upright, in sRGB, at most long_edge long, as floats 0..1. warn_as: name for a warning when its
    colour profile cannot be used."""
    im = open_image(path)
    im = ImageOps.exif_transpose(im)
    icc = im.info.get("icc_profile")
    if im.mode not in ("RGB", "RGBA", "L"):
        im = im.convert("RGB")
    if icc:  # phones often shoot Display P3: convert to sRGB before any maths
        im = im.convert("RGB")
        try:
            im = to_srgb(im, icc)
        except ValueError:
            if warn_as and icc[16:20] != b"GRAY":
                space = icc[16:20].decode("latin-1").strip()
                warn(f"{warn_as}: its {space} colour profile could not be converted to sRGB, so its colours may be off")
    im = im.convert("RGB")
    if max(im.size) > long_edge:
        s = long_edge / max(im.size)
        im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    return np.asarray(im).astype(np.float32) / 255.0


def to_img(a):
    return Image.fromarray(np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")  # fresh image: no metadata


def luma(a):
    return a[..., 0] * 0.2126 + a[..., 1] * 0.7152 + a[..., 2] * 0.0722


# ---------------------------------------------------------------- corrections

def white_balance(a, c, log):
    L = luma(a)
    chroma = a.max(axis=2) - a.min(axis=2)
    lo, hi = np.percentile(L, c["wb_luma_from_pct"]), np.percentile(L, 99.5)
    mask = (L >= lo) & (L <= hi) & (chroma < c["wb_max_chroma"])
    share = float(mask.mean())
    if share < c["wb_min_share"]:
        log["wb"] = f"skipped (neutral area {share:.1%} < {c['wb_min_share']:.0%})"
        return a
    m = a[mask].mean(axis=0)
    gains = m.mean() / np.maximum(m, 1e-4)
    gains = np.clip(gains, 1 - c["wb_max_gain"], 1 + c["wb_max_gain"])
    gains = 1 + (gains - 1) * c["wb_strength"]
    gains /= gains.max()  # never push a channel above its old ceiling (whites must not clip)
    log["wb"] = "gains R%.3f G%.3f B%.3f (neutral area %.0f%%)" % (*gains, share * 100)
    return a * gains


def levels(a, c, log):
    L = luma(a)
    lo = float(np.percentile(L, c["levels_clip_low"]))
    hi = float(np.percentile(L, c["levels_clip_high"]))
    lo = min(lo, c["levels_max_black"])
    hi = max(hi, c["levels_min_white"])
    scale = min(1.0 / max(hi - lo, 1e-3), c["levels_max_scale"])
    a = np.clip((a - lo) * scale, 0, 1)
    med = float(np.median(luma(a)))
    gamma = 1.0
    if 0.05 < med < 0.95:
        gamma = float(np.clip(math.log(c["levels_target_median"]) / math.log(med), *c["levels_gamma_range"]))
        a = np.power(a, gamma)
    log["levels"] = f"black {lo:.3f} white {hi:.3f} scale {scale:.2f} gamma {gamma:.2f} (median {med:.2f})"
    return a


def vibrance(a, c, log):
    v = c["vibrance"]
    if v <= 0:
        return a
    L = luma(a)[..., None]
    s = (a.max(axis=2) - a.min(axis=2))[..., None]
    a = np.clip(L + (a - L) * (1 + v * (1 - np.clip(s * 2, 0, 1))), 0, 1)  # low-saturation colours gain most
    log["vibrance"] = f"+{v:.2f}"
    return a


def clarity(a, c, log):
    k = c.get("clarity", 0)
    if k <= 0:
        return a
    lab = cv2.cvtColor(a.astype(np.float32), cv2.COLOR_RGB2LAB)  # L 0..100
    L = lab[..., 0].copy()
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    Lc = clahe.apply(np.clip(L * 2.55, 0, 255).astype(np.uint8)).astype(np.float32) / 2.55
    lab[..., 0] = L + (Lc - L) * k  # blend: 0 = off, 1 = full local contrast
    log["clarity"] = f"+{k:.2f}"
    return np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)


def detect_vertical_lines(gray8, c):
    h, w = gray8.shape
    s = 1000 / max(h, w)
    small = cv2.resize(gray8, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else gray8
    s = small.shape[1] / w
    edges = cv2.Canny(cv2.GaussianBlur(small, (5, 5), 0), 40, 120)
    min_len = c["verticals_min_line"] * min(small.shape)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 360, threshold=60, minLineLength=min_len, maxLineGap=8)
    out = []
    if lines is None:
        return out
    for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):  # OpenCV 4: (N,1,4), OpenCV 5: (N,4)
        dx, dy = x2 - x1, y2 - y1
        ang = math.degrees(math.atan2(dx, dy))  # 0 = vertical
        ang = (ang + 90) % 180 - 90
        if abs(ang) <= c["verticals_search_deg"]:
            out.append((x1 / s, y1 / s, x2 / s, y2 / s, math.hypot(dx, dy) / s, ang))
    return out


def vanishing_point(lines, w, h):
    """Weighted least-squares intersection of near-vertical lines, centred coords; None = parallel."""
    cx, cy = w / 2, h / 2
    rows, wts = [], []
    for x1, y1, x2, y2, ln, _ in lines:
        p, q = np.array([x1 - cx, y1 - cy, 1.0]), np.array([x2 - cx, y2 - cy, 1.0])
        l = np.cross(p, q)
        n = math.hypot(l[0], l[1])
        if n == 0:
            continue
        rows.append(l / n)
        wts.append(ln)
    A = np.array(rows) * np.sqrt(np.array(wts))[:, None]
    _, _, vt = np.linalg.svd(A)
    v = vt[-1]
    if abs(v[2]) < 1e-9:
        return None
    return v[0] / v[2], v[1] / v[2]


def verticals(a, c, log, force=None):
    if force is False or not c["verticals"]:
        log["verticals"] = "off"
        return a
    h, w = a.shape[:2]
    gray8 = (luma(a) * 255).astype(np.uint8)
    lines = detect_vertical_lines(gray8, c)
    if len(lines) < c["verticals_min_lines"]:
        log["verticals"] = f"skipped ({len(lines)} vertical lines found)"
        return a
    before = float(np.average([abs(l[5]) for l in lines], weights=[l[4] for l in lines]))
    if before < c["verticals_min_gain"]:   # a fraction of a degree is not worth a crop
        log["verticals"] = f"skipped (already straight: mean lean {before:.2f} deg)"
        return a
    vp = vanishing_point(lines, w, h)
    cx, cy = w / 2, h / 2
    if vp is None or abs(vp[1]) > 1e6:
        # verticals already parallel: only remove a tilt
        tilt = float(np.average([l[5] for l in lines], weights=[l[4] for l in lines]))
        H = np.array([[1, -math.tan(math.radians(tilt)), 0], [0, 1, 0], [0, 0, 1.0]])  # shear against the lean
        kind = f"tilt {tilt:+.2f} deg"
    else:
        vx, vy = vp
        # implied lean at the image corners; refuse huge corrections (wide-angle shots, wrong lines)
        lean = max(abs(math.degrees(math.atan2(vx - x, vy - y))) for x in (-cx, cx) for y in (-cy, cy))
        lean = min(lean, 180 - lean)
        if lean > c["verticals_max_deg"]:
            log["verticals"] = f"skipped (needs {lean:.1f} deg > max {c['verticals_max_deg']}; check by hand)"
            return a
        if abs(vy) < 0.5 * h:
            log["verticals"] = "skipped (vanishing point inside the frame: not a vertical set)"
            return a
        k = c["verticals_strength"]
        H = np.array([[1, -k * vx / vy, 0], [0, 1, 0], [0, -k / vy, 1.0]])
        kind = f"keystone (vp {vx:+.0f},{vy:+.0f} px, lean {lean:.1f} deg)"
    T = np.array([[1, 0, cx], [0, 1, cy], [0, 0, 1.0]])
    Ti = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1.0]])
    M = T @ H @ Ti
    corners = np.array([[0, 0, 1], [w, 0, 1], [w, h, 1], [0, h, 1]], float).T
    wc = M @ corners
    wc = (wc[:2] / wc[2]).T
    minx, miny = wc.min(axis=0)
    S = np.array([[1, 0, -minx], [0, 1, -miny], [0, 0, 1.0]])
    M2 = S @ M
    ow, oh = int(math.ceil(wc[:, 0].max() - minx)), int(math.ceil(wc[:, 1].max() - miny))
    warped = cv2.warpPerspective(a, M2, (ow, oh), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT)
    tl, tr, br, bl = wc - [minx, miny]
    x0, x1 = math.ceil(max(tl[0], bl[0])), math.floor(min(tr[0], br[0]))
    y0, y1 = math.ceil(max(tl[1], tr[1])), math.floor(min(bl[1], br[1]))
    crop = warped[y0:y1, x0:x1]
    max_crop = c["verticals_max_crop"]
    if crop.size == 0 or crop.shape[0] < (1 - max_crop) * h or crop.shape[1] < (1 - max_crop) * w:
        log["verticals"] = f"skipped ({kind}: would crop more than {max_crop:.0%})"
        return a
    # self-check: the verticals must get clearly straighter, enough to pay for the crop; otherwise keep the original
    after_lines = detect_vertical_lines((luma(np.clip(crop, 0, 1)) * 255).astype(np.uint8), c)
    if not after_lines:
        log["verticals"] = f"reverted ({kind}: no lines left to check the result)"
        return a
    after = float(np.average([abs(l[5]) for l in after_lines], weights=[l[4] for l in after_lines]))
    need = max(c["verticals_min_gain"], c["verticals_min_gain_share"] * before)
    if before - after < need:
        log["verticals"] = f"reverted ({kind}: mean lean {before:.2f} -> {after:.2f} deg, a gain under {need:.2f} deg)"
        return a
    lost = max(0.0, 1 - min(crop.shape[1] / w, crop.shape[0] / h))
    log["verticals"] = (f"{kind}; mean lean {before:.2f} -> {after:.2f} deg; kept {crop.shape[1]}x{crop.shape[0]} "
                        f"({lost:.0%} cropped)")
    return np.clip(crop, 0, 1)


def denoise(a, c, log):
    """Remove JPEG blocking/noise before anything amplifies it. Strength follows the measured noise."""
    if c.get("denoise_max", 0) <= 0:
        return a
    u8 = np.clip(a * 255 + 0.5, 0, 255).astype(np.uint8)
    g = cv2.cvtColor(u8, cv2.COLOR_RGB2GRAY).astype(np.float32)
    lap = cv2.Laplacian(g, cv2.CV_32F)
    sigma = float(np.median(np.abs(lap - np.median(lap))) / 0.6745 / 2.0)
    h = float(np.clip(sigma * c["denoise_k"], 0, c["denoise_max"]))
    if h < 1.0:
        log["denoise"] = f"skipped (noise {sigma:.1f})"
        return a
    out = cv2.fastNlMeansDenoisingColored(u8, None, h, h * 0.8, 5, 15)
    log["denoise"] = f"h {h:.1f} (noise {sigma:.1f})"
    return out.astype(np.float32) / 255.0


def correct(a, c, ov, log):
    c = deep_merge(c, ov.get("correction", {}))  # per-photo settings, e.g. {"verticals_max_deg": 15}
    a = denoise(a, c, log)
    if ov.get("rotate"):
        img = to_img(a).rotate(-float(ov["rotate"]), resample=Image.BICUBIC, expand=False)
        a = np.asarray(img).astype(np.float32) / 255.0
        log["rotate"] = f"{ov['rotate']} deg (override)"
    a = verticals(a, c, log, force=ov.get("verticals"))
    if ov.get("wb", True):
        a = white_balance(a, c, log)
    a = levels(a, c, log)
    a = clarity(a, c, log)
    a = vibrance(a, deep_merge(c, {"vibrance": ov.get("vibrance", c["vibrance"])}), log)
    return np.clip(a, 0, 1)


# ---------------------------------------------------------------- crops / exports

def energy_map(a):
    g = (luma(a) * 255).astype(np.uint8)
    s = 400 / max(g.shape)
    g = cv2.resize(g, (max(1, round(g.shape[1] * s)), max(1, round(g.shape[0] * s))), interpolation=cv2.INTER_AREA)
    e = np.hypot(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    e = cv2.GaussianBlur(e, (0, 0), 6)
    yy, xx = np.mgrid[0:e.shape[0], 0:e.shape[1]]
    centre = np.exp(-(((xx / e.shape[1] - 0.5) ** 2) + ((yy / e.shape[0] - 0.5) ** 2)) / 0.18)
    return e * (0.5 + centre), s


def best_crop(a, ratio, focus=None, energy=None, region=None):
    """Largest window of the given ratio; slides along the free axis to keep the most detail (or the focus point).
    `region` [x0, y0, x1, y1] (0-1 of the master) keeps every window inside that box. A focus on the box's edge pins
    all ratios to that edge, which one focus alone cannot do: it centres the window, so each ratio lands elsewhere."""
    h, w = a.shape[:2]
    rx0, ry0, rx1, ry1 = 0, 0, w, h
    if region:
        if len(region) != 4 or not 0 <= region[0] < region[2] <= 1 or not 0 <= region[1] < region[3] <= 1:
            usage_error(f"region must be [x0, y0, x1, y1] with 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1, got {region}")
        rx0, ry0, rx1, ry1 = round(region[0] * w), round(region[1] * h), round(region[2] * w), round(region[3] * h)
    rw, rh = rx1 - rx0, ry1 - ry0
    if rw / rh > ratio:
        cw, ch = round(rh * ratio), rh
    else:
        cw, ch = rw, round(rw / ratio)
    if focus:
        fx, fy = focus[0] * w, focus[1] * h
        x0 = int(np.clip(fx - cw / 2, rx0, rx1 - cw)); y0 = int(np.clip(fy - ch / 2, ry0, ry1 - ch))
        return x0, y0, cw, ch
    e, s = energy
    e = e[round(ry0 * s):round(ry1 * s), round(rx0 * s):round(rx1 * s)]
    if cw < rw:
        col = e.sum(axis=0); win = max(1, round(cw * s))
        cs = np.concatenate([[0], np.cumsum(col)])
        sums = cs[win:] - cs[:-win] if win < len(col) else np.array([cs[-1]])
        x0 = rx0 + int(round(int(np.argmax(sums)) / s)); x0 = min(max(x0, rx0), rx1 - cw)
        return x0, ry0, cw, ch
    if ch < rh:
        row = e.sum(axis=1); win = max(1, round(ch * s))
        cs = np.concatenate([[0], np.cumsum(row)])
        sums = cs[win:] - cs[:-win] if win < len(row) else np.array([cs[-1]])
        y0 = ry0 + int(round(int(np.argmax(sums)) / s)); y0 = min(max(y0, ry0), ry1 - ch)
        return rx0, y0, cw, ch
    return rx0, ry0, rw, rh


def sharpen(img, c, shrink):
    """Unsharp mask on brightness only (no colour fringes). `shrink` = source px per output px: strong after a big
    downscale, gentle at 1:1, very light when the photo was enlarged (it would only sharpen artefacts)."""
    sh = c["sharpen"]
    if shrink >= 1.5:
        radius, pct = sh["radius"], sh["percent"]
    elif shrink >= 1.0:
        radius, pct = sh["radius"] * 0.8, sh["percent"] * 0.7
    else:
        radius, pct = sh["radius"] * 0.7, sh["percent"] * 0.35
    y, cb, cr = img.convert("YCbCr").split()
    y = y.filter(ImageFilter.UnsharpMask(radius=radius, percent=round(pct), threshold=sh["threshold"]))
    return Image.merge("YCbCr", (y, cb, cr)).convert("RGB")


def save_image(img, path, fmt, q):
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = Image.frombytes("RGB", img.size, img.convert("RGB").tobytes())  # drops every info/exif/icc/xmp field
    if fmt == "jpeg":
        clean.save(path, "JPEG", quality=q, optimize=True, progressive=True, subsampling=0)
    elif fmt == "webp":
        clean.save(path, "WEBP", quality=q, method=6)
    elif fmt == "avif":
        clean.save(path, "AVIF", quality=q, max_threads=1)  # one thread: same input, same bytes
    else:
        usage_error(f"unknown image format '{fmt}' (use avif, webp or jpeg)")


def save_jpeg(img, path, q):
    save_image(img, path, "jpeg", q)


def export_all(a, stem, out, cfg, ov, rep):
    corr = cfg["correction"]
    energy = energy_map(a)
    rows = []
    skip = set(ov.get("exclude", []))
    for p in cfg["platforms"]:
        if p["id"] in skip:
            continue
        x0, y0, cw, ch = best_crop(a, p["w"] / p["h"], ov.get("focus"), energy, ov.get("region"))
        img = to_img(a[y0:y0 + ch, x0:x0 + cw])
        up = p["w"] / cw
        img = img.resize((p["w"], p["h"]), Image.LANCZOS)
        img = sharpen(img, corr, cw / p["w"])
        name = f"{p['id']}_{p['w']}x{p['h']}.jpg"
        save_jpeg(img, out / stem / name, cfg["jpeg_quality"])
        flag = "" if up <= 1.0 else ("UPSCALED x%.2f" % up if up <= cfg["max_upscale"] else "TOO SMALL x%.2f: replace source" % up)
        rows.append({"file": f"{stem}/{name}", "platform": p["label"], "size": f"{p['w']}x{p['h']}",
                     "crop": f"{x0},{y0},{cw}x{ch}", "flag": flag})
    rep["exports"] = rows
    return rows


def export_web(a, stem, out, cfg, ov, rep):
    """Site images: each width (never wider than the photo) in each format, one fallback JPEG, srcset strings."""
    web = cfg["web"]
    ratio = ov.get("web_ratio", web.get("ratio"))
    if ratio:
        x0, y0, cw, ch = best_crop(a, float(ratio), ov.get("focus"), energy_map(a), ov.get("region"))
        a = a[y0:y0 + ch, x0:x0 + cw]
    h, w = a.shape[:2]
    base = to_img(a)
    widths = sorted({int(x) for x in web["widths"] if x <= w}) or [w]
    formats = [f for f in web["formats"] if f != "avif" or features.check("avif")]
    notes = [f"{x} px skipped (photo is {w} px wide)" for x in sorted(web["widths"]) if x > w]
    if len(formats) < len(web["formats"]):
        notes.append("avif skipped: this Pillow build has no AVIF encoder (the official Pillow 11.2+ wheels have one)")
    fb = web.get("fallback") or {}
    fb_width = max([x for x in widths if x <= fb.get("width", w)] or [widths[0]]) if fb else None
    folder, budget, prefix = out / stem / "web", web.get("max_bytes"), web.get("url_prefix", "")
    files = []
    for width in widths:
        height = round(h * width / w)
        img = base if width == w else base.resize((width, height), Image.LANCZOS)
        img = sharpen(img, cfg["correction"], w / width)
        jobs = [(f, False) for f in formats]
        if fb and width == fb_width and fb["format"] not in formats:
            jobs.append((fb["format"], True))
        for fmt, fallback in jobs:
            name = f"{stem}-{width}{WEB_EXT[fmt]}"
            save_image(img, folder / name, fmt, web["quality"][fmt])
            size = (folder / name).stat().st_size
            files.append({"file": f"{stem}/web/{name}", "format": fmt, "width": width, "height": height,
                          "bytes": size, "max_bytes": budget, "fallback": fallback,
                          "flag": f"OVER BUDGET {size} > {budget} bytes" if budget and size > budget else ""})
    srcset = {fmt: ", ".join(f"{prefix}{Path(f['file']).name} {f['width']}w" for f in files
                             if f["format"] == fmt and not f["fallback"]) for fmt in formats}
    src = next((f for f in files if f["fallback"]), None) or \
        next((f for f in files if f["width"] == fb_width and f["format"] == fb.get("format")), None)
    entry = {"width": w, "height": h, "sizes": web.get("sizes", "100vw"), "srcset": srcset,
             "src": prefix + Path(src["file"]).name if src else None, "files": files, "notes": notes}
    rep["web"] = f"{len(files)} files, widths {','.join(map(str, widths))}, formats {','.join(formats)}" + \
        (f" + {fb['format']} fallback" if src and src["fallback"] else "") + (f"; {'; '.join(notes)}" if notes else "")
    return entry


# ---------------------------------------------------------------- fonts / sheet

_CMAPS = {}


def _ttf(fp):
    """woff/woff2 -> cached ttf (Pillow cannot read woff2); returns (path, set of covered codepoints)."""
    if fp.suffix.lower() in (".woff2", ".woff"):
        cache = Path.home() / ".cache" / "photo_kit" / (fp.stem + ".ttf")
        if not cache.exists():
            from fontTools.ttLib import TTFont
            cache.parent.mkdir(parents=True, exist_ok=True)
            f = TTFont(str(fp)); f.flavor = None; f.save(str(cache))
        fp = cache
    if str(fp) not in _CMAPS:
        try:
            from fontTools.ttLib import TTFont
            _CMAPS[str(fp)] = set(TTFont(str(fp)).getBestCmap())
        except Exception:
            _CMAPS[str(fp)] = None  # unknown coverage: assume all
    return fp, _CMAPS[str(fp)]


# Used when brand.font is not set, or lacks a character. Pillow's built-in font (Aileron) has ASCII only, so
# without one of these every accented letter (á, ő, č ...) would be drawn as a box.
SYSTEM_FONTS = {
    False: ["NotoSans-Regular.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf", "segoeui.ttf"],
    True: ["NotoSans-SemiBold.ttf", "NotoSans-Bold.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf",
           "Arial Bold.ttf", "arialbd.ttf", "segoeuib.ttf"],
}
FONT_DIRS = ["%WINDIR%/Fonts", "%LOCALAPPDATA%/Microsoft/Windows/Fonts", "/usr/share/fonts", "/usr/local/share/fonts",
             "~/.local/share/fonts", "~/.fonts", "/System/Library/Fonts/Supplemental", "/Library/Fonts",
             "~/Library/Fonts"]
LATIN_SAMPLE = "áéíóöőúüűÁÉÍÓÖŐÚÜŰàâçèêëîïôùûñäßčćđšžłńśźżășț"
_SYSFONT = {}


def system_font(bold=False):
    """The first font of SYSTEM_FONTS found on this computer (cached), or None."""
    if bold not in _SYSFONT:
        index = {}
        for d in FONT_DIRS:
            d = Path(os.path.expanduser(os.path.expandvars(d)))
            if "%" in str(d) or not d.is_dir():
                continue
            for f in d.rglob("*"):
                if f.suffix.lower() in (".ttf", ".otf"):
                    index.setdefault(f.name.lower(), f)
        found = next((index[n.lower()] for n in SYSTEM_FONTS[bold] if n.lower() in index), None)
        _SYSFONT[bold] = found if found or not bold else system_font(False)
    return _SYSFONT[bold]


def _default_font(size):
    """Pillow's built-in font and the characters it has (cached)."""
    ft = ImageFont.load_default(size=size)
    if "_builtin" not in _CMAPS:
        try:
            from fontTools.ttLib import TTFont
            _CMAPS["_builtin"] = set(TTFont(io.BytesIO(ft.font_bytes)).getBestCmap())
        except Exception:
            _CMAPS["_builtin"] = None
    return ft, _CMAPS["_builtin"]


class Fonts:
    """A font stack: web fonts are often split into subsets (latin / latin-ext), so each character is drawn with
    the first file that has it. After the brand fonts come a system font with wide coverage, then Pillow's own."""
    def __init__(self, cfg, size, weight):
        paths = cfg["brand"].get("font") or []
        paths = [paths] if isinstance(paths, str) else paths
        paths = [rel(cfg, p) for p in paths]
        paths = [p for p in paths if p and p.exists()]
        self.names = [p.name for p in paths]
        sysfont = system_font(weight >= 600)
        if sysfont:
            paths.append(sysfont)
            self.names.append(sysfont.name)
        self.stack = []
        for fp in paths:
            fp, cov = _ttf(fp)
            ft = ImageFont.truetype(str(fp), size)
            try:
                ft.set_variation_by_axes([weight])
            except Exception:
                pass
            self.stack.append((ft, cov))
        self.stack.append(_default_font(size))
        self.names.append("Pillow built-in (ASCII only)")

    def runs(self, text):
        out = []
        for ch in text:
            ft = next((f for f, cov in self.stack if cov is None or ord(ch) in cov or ch == " "), self.stack[-1][0])
            if out and out[-1][0] is ft:
                out[-1][1] += ch
            else:
                out.append([ft, ch])
        return out

    def missing(self, text):
        """Characters no font in the stack has: they would be drawn as boxes."""
        return sorted({ch for ch in text if not ch.isspace()
                       and not any(cov is None or ord(ch) in cov for _, cov in self.stack)})

    def width(self, draw, text):
        return sum(draw.textlength(t, font=f) for f, t in self.runs(text))

    def draw(self, draw, xy, text, fill):
        x, y = xy
        for f, t in self.runs(text):
            draw.text((x, y), t, font=f, fill=fill)
            x += draw.textlength(t, font=f)


def font(cfg, size, weight=500):
    return Fonts(cfg, size, weight)


SHEET_H = 420


def sheet_thumb(a):
    """A photo at review-sheet height. Made as soon as a photo is done, so a long batch keeps only small images."""
    img = to_img(a)
    return img.resize((round(img.width * SHEET_H / img.height), SHEET_H))


def before_after_sheets(items, out, cfg, prefix=""):
    H, pad = SHEET_H, 16
    rows_per = 4
    pages = [items[i:i + rows_per] for i in range(0, len(items), rows_per)]
    f, fs = font(cfg, 22, 600), font(cfg, 17, 400)
    paths = []
    for n, page in enumerate(pages, 1):
        blocks = [(it, it["before"], it["after"]) for it in page]
        width = max(b.width + aimg.width for _, b, aimg in blocks) + pad * 3
        height = sum(H + 110 for _ in blocks) + pad
        sheet = Image.new("RGB", (width, height), "#f4f4f2")
        d = ImageDraw.Draw(sheet)
        y = pad
        for it, b, aimg in blocks:
            f.draw(d, (pad, y), f"{it['stem']}   BEFORE  |  AFTER", "#222")
            sheet.paste(b, (pad, y + 34)); sheet.paste(aimg, (pad * 2 + b.width, y + 34))
            notes = " · ".join(f"{k}: {v}" for k, v in it["log"].items() if k in ("verticals", "wb", "levels"))
            for i, ln in enumerate(wrap(d, notes, fs, width - pad * 2)[:3]):
                fs.draw(d, (pad, y + 40 + H + i * 22), ln, "#555")
            y += H + 110
        p = out / "_review" / f"{prefix}before_after_{n:02d}.jpg"
        save_jpeg(sheet, p, 85)
        paths.append(p)
    return paths


# ---------------------------------------------------------------- commands

def parse_profiles(value):
    profiles = [p.strip() for p in (value or "platforms").split(",") if p.strip()]
    bad = [p for p in profiles if p not in PROFILES]
    if bad or not profiles:
        usage_error(f"--profile must be {', '.join(PROFILES)} or both comma-separated, got '{value}'")
    return profiles


def photo_stem(p, src):
    """The report name of a photo: sub-folder prefix, then anything but letters, digits, - and _ becomes -."""
    stem = (p.parent.name + "__" + p.stem) if p.parent != src else p.stem
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in stem)[:80]


def photo_names(p, src):
    """Every name --only and overrides.json accept for a photo, lower case: the report name, the file name with and
    without its extension, and both with the sub-folder prefix (WA_13.52.03.jpeg, WA_13.52.03, WA_13-52-03)."""
    names = {photo_stem(p, src), p.stem, p.name}
    if p.parent != src:
        names |= {f"{p.parent.name}__{p.stem}", f"{p.parent.name}__{p.name}", f"{p.parent.name}/{p.name}"}
    return {n.lower() for n in names}


def cmd_process(args):
    cfg = load_config(args.config)
    profiles = parse_profiles(getattr(args, "profile", None))
    ovs = {}
    if args.overrides:
        try:
            ovs = json.loads(Path(args.overrides).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            usage_error(f"cannot read the overrides {args.overrides}: {e}")
    src, out = Path(args.input), Path(args.output)
    if not src.is_dir():
        usage_error(f"input folder not found: {src}")
    if out.resolve() == src.resolve() or src.resolve() in out.resolve().parents:
        usage_error(f"the output folder {out} is inside the input folder {src}: the next run would process its own "
                    f"exports. Choose an output folder outside it.")
    heif = heif_support()
    exts = EXTS | (HEIF_EXTS if heif else set())
    found = sorted(p for p in src.rglob("*") if p.is_file() and "_kit" not in p.parts)
    files = [p for p in found if p.suffix.lower() in exts]
    heic = [p for p in found if p.suffix.lower() in HEIF_EXTS] if not heif else []
    if heic:
        msg = f"{len(heic)} HEIC/HEIF file(s) skipped: pip install pillow-heif to read iPhone originals"
        if not files:
            usage_error(f"no photos to process in {src}: {msg}")
        warn(msg)
    if not files:
        usage_error(f"no photos to process in {src} (looked for {', '.join(sorted(exts))})")
    stems = {p: photo_stem(p, src) for p in files}
    if args.only:
        keep = [k.strip() for k in args.only.split(",") if k.strip()]
        names = {p: photo_names(p, src) for p in files}
        unknown = [k for k in keep if not any(k.lower() in n for n in names.values())]
        if unknown:
            usage_error(f"--only: no photo named {', '.join(unknown)}{did_you_mean(unknown[0], stems.values())}; "
                        f"names are the report names ({', '.join(list(stems.values())[:8])}"
                        f"{', ...' if len(stems) > 8 else ''}) or the file names")
        files = [p for p in files if any(k.lower() in names[p] for k in keep)]
    aliases = {}   # an override may use the report name or the file name
    for p in stems:
        for n in photo_names(p, src):
            aliases.setdefault(n, stems[p])
    check_overrides(ovs, cfg, set(stems.values()) | set(aliases))
    ovs = {aliases.get(k.lower(), k): v for k, v in ovs.items()}
    report, manifest, sheet_items, web_entries, unreadable = {}, [], [], {}, []
    for p in files:
        stem = stems[p]
        ov = ovs.get(stem, {})
        if ov.get("skip"):
            continue
        log = {"source": str(p)}
        try:   # read before anything is deleted: a file that cannot be read keeps its earlier exports
            with open_image(p) as _src:
                src_w, src_h = ImageOps.exif_transpose(_src).size
            orig = load_rgb(p, cfg["master_long_edge"], warn_as=p.name)
        except UNREADABLE as e:
            why = "not a JPEG, PNG, WebP, TIFF or HEIC photo" if type(e).__name__ == "UnidentifiedImageError" else str(e)
            warn(f"{p.name} skipped: cannot read it as an image ({why})")
            unreadable.append(p.name)
            continue
        # a rerun replaces this photo's exports of the profiles it runs (cards and the other profile are kept)
        stale = list((out / stem).glob("00_master.*"))
        if "platforms" in profiles:
            stale += [f for f in (out / stem).glob("*.jpg") if not f.name.startswith("card_")]
        if "web" in profiles:
            stale += [f for f in (out / stem / "web").glob("*") if f.is_file()]
        for old in stale:
            old.unlink()
        fixed = correct(orig.copy(), cfg["correction"], ov, log)
        master = to_img(fixed)
        (out / stem).mkdir(parents=True, exist_ok=True)
        Image.frombytes("RGB", master.size, master.tobytes()).save(out / stem / "00_master.png", optimize=False)
        log["master"] = f"{master.width}x{master.height}"
        # quality signals for ranking candidates: source size, sharpness at a common 1200 px scale, worst upscale
        g = cv2.cvtColor(np.asarray(master.resize((1200, round(1200 * master.height / master.width)) if master.width >= master.height else (round(1200 * master.width / master.height), 1200), Image.LANCZOS)), cv2.COLOR_RGB2GRAY)
        sharp = float(cv2.Laplacian(g, cv2.CV_64F).var())
        log["quality"] = {"source_px": f"{src_w}x{src_h}", "sharpness": round(sharp), "short_edge": min(master.size)}
        if "platforms" in profiles:
            manifest += export_all(fixed, stem, out, cfg, ov, log)
        if "web" in profiles:
            web_entries[stem] = export_web(fixed, stem, out, cfg, ov, log)
        report[stem] = log
        sheet_items.append({"stem": stem, "before": sheet_thumb(orig), "after": sheet_thumb(fixed), "log": log})
        print(f"{stem}: {log.get('verticals')} | {log.get('wb')}")
    if unreadable and not report:
        usage_error(f"none of the photos could be read ({', '.join(unreadable[:8])}{', ...' if len(unreadable) > 8 else ''})")
    # merge with an earlier run so --only reruns keep the other photos' rows, and a run of one profile keeps the
    # other profile's results
    done = set(report)
    rp, mp, wp = out / "report.json", out / "manifest.csv", out / WEB_MANIFEST
    if rp.exists():
        old = json.loads(rp.read_text(encoding="utf-8"))
        for stem in done & set(old):
            for key, profile in (("exports", "platforms"), ("web", "web")):
                if profile not in profiles and key in old[stem]:
                    report[stem][key] = old[stem][key]
        report = {**{k: v for k, v in old.items() if k not in done}, **report}
    if "platforms" in profiles or mp.exists():
        replaced = done if "platforms" in profiles else set()
        if mp.exists():
            with open(mp, encoding="utf-8") as fh:
                manifest = [r for r in csv.DictReader(fh) if r["file"].split("/")[0] not in replaced] + manifest
        with open(mp, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["file", "platform", "size", "crop", "flag"])
            w.writeheader(); w.writerows(sorted(manifest, key=lambda r: r["file"]))
    web_files = []
    if "web" in profiles:
        old_web = json.loads(wp.read_text(encoding="utf-8")).get("images", {}) if wp.exists() else {}
        images = dict(sorted({**{k: v for k, v in old_web.items() if k not in done}, **web_entries}.items()))
        wp.write_text(json.dumps({"version": 1, "images": images}, ensure_ascii=False, indent=1), encoding="utf-8")
        web_files = [f for e in images.values() for f in e["files"]]
    rp.write_text(json.dumps(dict(sorted(report.items())), ensure_ascii=False, indent=1), encoding="utf-8")
    sheets = before_after_sheets(sheet_items, out, cfg, prefix="rerun_" if args.only else "")
    flags = [m for m in manifest + web_files if m["flag"]]
    counts = f"{len(manifest)} exports" + (f", {len(web_files)} web files" if web_files else "")
    warned = f", {len(WARNINGS)} warning(s) above" if WARNINGS else ""
    print(f"\n{len(report)} photos, {counts}, {len(flags)} flagged{warned}; sheets: {[str(s) for s in sheets]}")
    for m in flags:
        print("  FLAG", m["file"], m["flag"])
    return {"command": "process", "photos": len(report), "processed": sorted(done), "unreadable": unreadable,
            "profiles": profiles,
            "exports": len(manifest), "web_files": len(web_files),
            "flagged": [{"file": m["file"], "flag": m["flag"]} for m in flags],
            "sheets": [str(s) for s in sheets], "report": str(rp)}, 0


def recolor_logo(path, color, height):
    im = Image.open(path).convert("RGBA")
    alpha = im.split()[3]
    if alpha.getextrema() == (255, 255):  # no transparency: use darkness as alpha
        alpha = ImageOps.invert(im.convert("L"))
    bbox = alpha.getbbox()
    alpha = alpha.crop(bbox)
    solid = Image.new("RGBA", alpha.size, color); solid.putalpha(alpha)
    s = height / solid.height
    return solid.resize((round(solid.width * s), height), Image.LANCZOS)


def wrap(draw, text, ft, width):
    words, lines, cur = text.split(), [], ""
    for wd in words:
        t = (cur + " " + wd).strip()
        if ft.width(draw, t) <= width:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    return lines


def card(master, spec, fmt, cfg):
    b = cfg["brand"]; L = cfg["card_formats"][fmt]
    W, Hh = L["w"], L["h"]
    m = round(W * L["margin"])
    canvas = Image.new("RGB", (W, Hh), b["background"])
    logo_path = rel(cfg, b.get("logo"))
    logo_path = logo_path if logo_path and logo_path.exists() else None  # no logo: cards render without one
    sw = rel(cfg, b.get("swatch"))
    if sw and sw.exists():  # real material swatch as the frame, toned down so the photo leads
        tex = ImageOps.fit(Image.open(sw).convert("RGB"), (W, Hh), Image.LANCZOS)
        canvas = Image.blend(tex, Image.new("RGB", (W, Hh), b["background"]), b.get("swatch_fade", 0.35))
    d = ImageDraw.Draw(canvas)
    band_h = round(Hh * L["band"]) if L["band"] else 0
    photo_box = (m, m, W - m, Hh - band_h - (m if not band_h else round(m * 0.6)))
    pw, ph = photo_box[2] - photo_box[0], photo_box[3] - photo_box[1]
    if spec.get("fit") == "whole":
        # show the entire photo (nothing cropped away); the frame grows around it instead
        s = min(pw / master.width, ph / master.height)
        nw, nh = round(master.width * s), round(master.height * s)
        photo = master.resize((nw, nh), Image.LANCZOS)
        photo_box = (photo_box[0] + (pw - nw) // 2, photo_box[1], photo_box[0] + (pw - nw) // 2 + nw, photo_box[1] + nh)
        pw, ph = nw, nh
    else:
        a = np.asarray(master).astype(np.float32) / 255.0
        x0, y0, cw, ch = best_crop(a, pw / ph, spec.get("focus"), energy_map(a), spec.get("region"))
        photo = master.crop((x0, y0, x0 + cw, y0 + ch)).resize((pw, ph), Image.LANCZOS)
    photo = sharpen(photo, cfg["correction"], master.width / max(pw, 1))
    canvas.paste(photo, photo_box[:2])
    # thin accent rule under the photo: the only ornament
    d.rectangle((photo_box[0], photo_box[3] + 1, photo_box[0] + round(pw * 0.18), photo_box[3] + max(3, round(Hh * 0.004))), fill=b["accent"])
    if band_h:
        y_top = Hh - band_h
        d.rectangle((0, y_top, W, Hh), fill=b["primary"])
        tx = m
        if logo_path:
            logo = recolor_logo(logo_path, b["on_primary"], round(band_h * L["logo"]))
            canvas.paste(logo, (m, y_top + (band_h - logo.height) // 2), logo)
            tx = m + logo.width + round(m * 0.9)
        tw = W - tx - m
        head = spec.get("headline", "")
        if head and tw > 200:
            size = round(band_h * L["text"])
            ft = font(cfg, size, 600)
            lines = wrap(d, head, ft, tw)
            while len(lines) > 2 and size > 14:
                size -= 2; ft = font(cfg, size, 600); lines = wrap(d, head, ft, tw)
            sub = spec.get("subline", b.get("url", ""))
            fsub = font(cfg, round(size * 0.62), 400)
            total = len(lines) * round(size * 1.18) + (round(size * 0.9) if sub else 0)
            y = y_top + (band_h - total) // 2
            for ln in lines:
                ft.draw(d, (tx, y), ln, b["on_primary"]); y += round(size * 1.18)
            if sub:
                fsub.draw(d, (tx, y + round(size * 0.12)), sub, b["accent_light"])
    elif logo_path:
        logo = recolor_logo(logo_path, b["primary"], round(m * 0.55))
        canvas.paste(logo, (W - m - logo.width, Hh - m + (m - logo.height) // 2), logo)
    return canvas


def cmd_cards(args):
    cfg = load_config(args.config)
    out = Path(args.output)
    try:
        specs = json.loads(Path(args.cards).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        usage_error(f"cannot read the cards file {args.cards}: {e}")
    if not isinstance(specs, list) or not all(isinstance(s, dict) and s.get("source") for s in specs):
        usage_error('the cards file must be a list of objects with a "source" photo: [{"source": "...", ...}]')
    for spec in specs:
        for fmt in spec.get("formats", []):
            if fmt not in cfg["card_formats"]:
                usage_error(f"cards: unknown format '{fmt}'{did_you_mean(fmt, cfg['card_formats'])}")
    made, missing = [], []
    for spec in specs:
        mp = out / spec["source"] / "00_master.png"
        if not mp.exists():
            missing.append(str(mp))
            print("missing master (run process first):", mp); continue
        boxes = font(cfg, 40, 600).missing(spec.get("headline", "")) + \
            font(cfg, 40, 400).missing(spec.get("subline", cfg["brand"].get("url", "")))
        if boxes:
            warn(f"card '{spec.get('id', 'x')}' for {spec['source']}: no font has {' '.join(sorted(set(boxes)))}, "
                 f"so they show as boxes: set brand.font to a font that has them (for example Noto Sans)")
        master = open_image(mp).convert("RGB")
        for fmt in spec.get("formats", list(cfg["card_formats"])):
            img = card(master, spec, fmt, cfg)
            L = cfg["card_formats"][fmt]
            p = out / spec["source"] / f"card_{spec.get('id', 'x')}_{fmt}_{L['w']}x{L['h']}.jpg"
            save_jpeg(img, p, cfg["jpeg_quality"])
            made.append(str(p))
            print("card:", p)
    return {"command": "cards", "cards": made, "missing_masters": missing}, (1 if missing else 0)


def cmd_verify(args):
    out = Path(args.output)
    if not out.is_dir():
        print("verify: not a folder:", out)
        return {"command": "verify", "error": f"not a folder: {out}"}, 2
    metadata, unreadable, web = [], [], []
    files = sorted(p for ext in ("*.jpg", "*.png", "*.webp", "*.avif") for p in out.rglob(ext))
    for p in files:
        raw = p.read_bytes()
        try:
            with open_image(p, OUTPUT_FORMATS) as im:
                info = dict(im.info)
        except Exception as e:  # e.g. AVIF on a Pillow build without it: the byte scan below still runs
            info = {}
            unreadable.append(str(p))
            print("UNREADABLE", p, type(e).__name__)
        leaks = [k for k in ("exif", "icc_profile", "xmp", "photoshop", "comment", "XML:com.adobe.xmp") if info.get(k)]
        leaks += [t.decode("latin-1") for t in (b"Exif\x00", b"http://ns.adobe.com/xap", b"c2pa", b"jumb") if t in raw]
        if leaks:
            metadata.append({"file": str(p), "found": leaks}); print("METADATA", p, leaks)
    wp = out / WEB_MANIFEST
    if wp.exists():  # web files: present, the size the manifest says, within the byte budget
        for stem, entry in json.loads(wp.read_text(encoding="utf-8")).get("images", {}).items():
            for f in entry["files"]:
                p = out / f["file"]
                if not p.exists():
                    web.append({"file": str(p), "problem": "missing"}); print("MISSING", p); continue
                try:
                    with open_image(p, OUTPUT_FORMATS) as im:
                        size = im.size
                except Exception:
                    size = None
                if size and size != (f["width"], f["height"]):
                    why = f"{size[0]}x{size[1]} != {f['width']}x{f['height']}"
                    web.append({"file": str(p), "problem": "size " + why}); print("SIZE", p, why)
                nbytes = p.stat().st_size
                if f.get("max_bytes") and nbytes > f["max_bytes"]:
                    why = f"{nbytes} > {f['max_bytes']} bytes"
                    web.append({"file": str(p), "problem": "over budget " + why}); print("OVER BUDGET", p, why)
    msg = [f"{len(metadata)} files with metadata"] if metadata else []
    msg += [f"{len(web)} web file problems"] if web else []
    print("verify:", "; ".join(msg) if msg else "clean")
    return {"command": "verify", "files": len(files), "clean": not (metadata or web), "metadata": metadata,
            "web_problems": web, "unreadable": unreadable}, (1 if metadata or web else 0)


def months_between(ym: str, today: datetime.date) -> int:
    y, m = (int(x) for x in ym.split("-")[:2])
    return (today.year - y) * 12 + today.month - m


def cmd_doctor(args):
    """Check the setup: Python, libraries, AVIF/WebP support, the config, brand files and how old the platform
    sizes are. Problems stop a run (exit 1); warnings are worth fixing but do not."""
    problems, warnings = [], []
    import PIL
    info = {"python": platform.python_version(), "pillow": PIL.__version__, "numpy": np.__version__,
            "opencv": cv2.__version__, "avif": bool(features.check("avif")), "webp": bool(features.check("webp"))}
    try:
        import fontTools  # noqa: F401
        info["fonttools"] = True
    except ImportError:
        info["fonttools"] = False
    if sys.version_info < (3, 10):
        problems.append(f"Python {info['python']}: photo_kit needs 3.10 or later")
    cfg = load_config(args.config)   # an unreadable config or a wrong value exits 2
    warnings += WARNINGS             # unknown config keys
    info["heic"] = heif_support()
    if not info["heic"]:
        warnings.append("HEIC/HEIF photos (iPhone originals) are skipped: pip install pillow-heif")
    fonts = Fonts(cfg, 20, 600)
    info["card_font"] = fonts.names[0]
    boxes = fonts.missing(LATIN_SAMPLE)
    if boxes:
        warnings.append(f"card text: no font has {' '.join(boxes)}, so accented letters show as boxes: set brand.font "
                        f"to a font that has them (for example Noto Sans)")
    if "avif" in cfg.get("web", {}).get("formats", []) and not info["avif"]:
        warnings.append("this Pillow build cannot write AVIF, so web exports skip it: pip install -U \"pillow>=11.2\"")
    if not info["webp"]:
        problems.append("this Pillow build cannot write WebP: reinstall Pillow from the official wheels")
    for key in ("logo", "font", "swatch"):
        vals = cfg.get("brand", {}).get(key) or []
        for v in [vals] if isinstance(vals, str) else vals:   # brand.font may list several subset files
            p = rel(cfg, v)
            if p and not p.exists():
                warnings.append(f"brand.{key} not found: {p}")
            elif p and key == "font" and p.suffix.lower() in (".woff", ".woff2") and not info["fonttools"]:
                problems.append("brand.font is a woff/woff2 file: pip install fonttools brotli")
    checked = str(cfg.get("platforms_checked") or "")
    today = datetime.date.fromisoformat(args.today) if args.today else datetime.date.today()
    info["platforms_checked"] = checked or None
    if not checked:
        warnings.append("platforms_checked is not set: add the month the platform sizes were last checked (YYYY-MM)")
    else:
        try:
            age = months_between(checked, today)
        except ValueError:
            problems.append(f"platforms_checked must be YYYY-MM, not {checked!r}")
        else:
            if age > 6:
                warnings.append(f"platform sizes last checked {checked} ({age} months ago): compare them with the "
                                f"upload screens, then update platforms_checked")
    for k, v in info.items():
        print(f"{k:18} {v}")
    for w in warnings:
        print("WARN", w)
    for p in problems:
        print("PROBLEM", p)
    print("doctor:", "ok" if not problems else f"{len(problems)} problem(s)", f"({len(warnings)} warning(s))" if warnings else "")
    return {"command": "doctor", **info, "problems": problems, "warnings": warnings}, (1 if problems else 0)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("process"); a.add_argument("input"); a.add_argument("output")
    a.add_argument("--config"); a.add_argument("--overrides"); a.add_argument("--only")
    a.add_argument("--profile", default="platforms", help="platforms (default), web, or platforms,web")
    b = sub.add_parser("cards"); b.add_argument("output"); b.add_argument("cards"); b.add_argument("--config")
    c = sub.add_parser("verify"); c.add_argument("output")
    d = sub.add_parser("doctor"); d.add_argument("--config"); d.add_argument("--today", help="YYYY-MM-DD (tests)")
    for p in (a, b, c, d):
        p.add_argument("--json", action="store_true", help="print one JSON summary instead of progress lines")
    args = ap.parse_args(argv)
    WARNINGS.clear()
    fn = {"process": cmd_process, "cards": cmd_cards, "verify": cmd_verify, "doctor": cmd_doctor}[args.cmd]
    if args.json:
        with contextlib.redirect_stdout(io.StringIO()):
            summary, code = fn(args)
        summary.setdefault("warnings", list(WARNINGS))
        print(json.dumps(summary, ensure_ascii=False, indent=1))
    else:
        summary, code = fn(args)
    if code:
        sys.exit(code)


if __name__ == "__main__":
    main()
