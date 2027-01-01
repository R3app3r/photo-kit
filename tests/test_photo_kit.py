"""Tests for scripts/photo_kit.py on synthetic images (no photos ship with the repo).
Run: python -m unittest discover -s tests
"""
import contextlib
import csv
import io
import json
import re
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
from PIL import Image, ImageCms, features

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import photo_kit as pk  # noqa: E402

CFG = pk.load_config(None)
CORR = CFG["correction"]
AVIF = features.check("avif")


# ---------------------------------------------------------------- synthetic images

def facade(top_scale=1.0, tilt=0.0, w=1200, h=1600, seed=1):
    """Light wall with nine dark verticals. top_scale < 1 pulls their tops together (camera tilted up);
    tilt leans them all the same way (camera rotated)."""
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 0.82, np.float32) + rng.normal(0, 0.01, (h, w, 3)).astype(np.float32)
    cx = w / 2
    for x in np.linspace(0.08, 0.92, 9) * w:
        xt, xb = cx + (x - cx) * top_scale - tilt * h / 2, x + tilt * h / 2
        cv2.line(img, (int(xt), 0), (int(xb), h - 1), (0.15, 0.15, 0.15), 6, cv2.LINE_AA)
    for y in np.linspace(0.1, 0.9, 6) * h:
        cv2.line(img, (0, int(y)), (w - 1, int(y)), (0.4, 0.4, 0.4), 3)
    return np.clip(img, 0, 1)


def scene(w=1000, h=750, seed=2):
    """A busy, slightly warm picture with structure everywhere (for crops, exports and determinism)."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.stack([0.45 + 0.3 * xx / w, 0.4 + 0.25 * yy / h, 0.35 + 0.1 * np.sin(xx / 37)], axis=2)
    for _ in range(40):
        x, y, r = int(rng.integers(0, w)), int(rng.integers(0, h)), int(rng.integers(8, 60))
        cv2.circle(img, (x, y), r, tuple(float(v) for v in rng.uniform(0.1, 0.9, 3)), -1, cv2.LINE_AA)
    return np.clip(img + rng.normal(0, 0.01, img.shape).astype(np.float32), 0, 1)


def save_with_metadata(a, path, orientation=None):
    """JPEG with camera EXIF and an ICC profile, as a phone would write it."""
    exif = Image.Exif()
    exif[0x010F] = "TestCam"         # Make
    exif[0x0131] = "TestFirmware"    # Software
    if orientation:
        exif[0x0112] = orientation
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    pk.to_img(a).save(path, "JPEG", quality=92, exif=exif.tobytes(), icc_profile=icc)


P3 = ((0.51512, 0.24120, -0.00105), (0.29198, 0.69225, 0.04189), (0.15710, 0.06657, 0.78407))   # XYZ, D50
SRGB_CURVE = b"para" + struct.pack(">IHH5i", 0, 3, 0, *(round(v * 65536) for v in (
    2.4, 1 / 1.055, 0.055 / 1.055, 1 / 12.92, 0.04045)))


def rgb_profile(primaries=P3, curve=SRGB_CURVE):
    """A minimal ICC matrix profile, Display P3 unless told otherwise."""
    def xyz(v):
        return b"XYZ " + struct.pack(">I3i", 0, *(round(x * 65536) for x in v))
    text = b"desc" + struct.pack(">II", 0, 5) + b"test\0" + bytes(79)
    tags = [(b"desc", text), (b"cprt", b"text" + bytes(4) + b"none\0"), (b"wtpt", xyz((0.9642, 1.0, 0.8249)))]
    tags += [(t, xyz(v)) for t, v in zip((b"rXYZ", b"gXYZ", b"bXYZ"), primaries)]
    tags += [(t, curve) for t in (b"rTRC", b"gTRC", b"bTRC")]
    table, body, off = b"", b"", 132 + 12 * len(tags)
    for sig, data in tags:
        table += struct.pack(">4sII", sig, off + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    head = struct.pack(">I4sI4s4s4s", off + len(body), bytes(4), 0x02100000, b"mntr", b"RGB ", b"XYZ ")
    head += struct.pack(">6H4s", 2026, 1, 1, 0, 0, 0, b"acsp")
    head = head.ljust(68, b"\0") + struct.pack(">3i", 63190, 65536, 54061)
    return head.ljust(128, b"\0") + struct.pack(">I", len(tags)) + table + body


def leans(log):
    m = re.search(r"mean lean ([\d.]+) -> ([\d.]+) deg", log["verticals"])
    return (float(m.group(1)), float(m.group(2))) if m else None


def run(*argv):
    """Run the CLI in-process; returns (exit code, stdout)."""
    buf, code = io.StringIO(), 0
    with contextlib.redirect_stdout(buf):
        try:
            pk.main([str(a) for a in argv])
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (0 if e.code is None else 2)
    return code, buf.getvalue()


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def config(self, **extra):
        cfg = {"master_long_edge": 1400, **extra}
        path = self.tmp / "cfg.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        return path


# ---------------------------------------------------------------- corrections

class Verticals(unittest.TestCase):
    def test_keystone_is_corrected(self):
        for scale in (0.9, 0.8, 0.7):
            with self.subTest(top_scale=scale):
                log = {}
                out = pk.verticals(facade(scale), CORR, log)
                self.assertIn("keystone", log["verticals"])
                before, after = leans(log)
                self.assertLess(after, 0.5)
                self.assertLess(after, before)
                self.assertGreaterEqual(min(out.shape[:2]), 0.8 * 1200)  # never crops more than 20%

    def test_tilt_is_corrected_both_ways(self):
        # A plain tilt once had the wrong sign: the self-check reverted it, so rotated photos stayed rotated.
        for tilt in (0.03, -0.03, 0.06):
            with self.subTest(tilt=tilt):
                log = {}
                pk.verticals(facade(tilt=tilt), CORR, log)
                self.assertIn("tilt", log["verticals"])
                self.assertNotIn("reverted", log["verticals"])
                self.assertLess(leans(log)[1], 0.5)

    def test_correction_is_bounded(self):
        log = {}
        out = pk.verticals(facade(0.3), CORR, log)  # needs about 15 deg: more than verticals_max_deg (13)
        self.assertIn("> max 13", log["verticals"])
        self.assertEqual(out.shape, (1600, 1200, 3))
        log = {}
        pk.verticals(facade(0.5), CORR, log)  # allowed angle, but the crop would lose more than 20%
        self.assertIn("would crop more than 20%", log["verticals"])

    def test_no_lines_and_off(self):
        flat = np.full((800, 600, 3), 0.5, np.float32)
        log = {}
        self.assertIs(pk.verticals(flat, CORR, log), flat)
        self.assertIn("skipped (0 vertical lines", log["verticals"])
        log = {}
        pk.verticals(facade(0.8), CORR, log, force=False)
        self.assertEqual(log["verticals"], "off")


class WhiteBalance(unittest.TestCase):
    @staticmethod
    def expected_gains(rgb, max_gain=0.12, strength=0.8):  # the defaults, written out on purpose
        m = np.array(rgb, np.float64)
        g = np.clip(m.mean() / m, 1 - max_gain, 1 + max_gain)
        g = 1 + (g - 1) * strength
        return g / g.max()

    def check(self, rgb):
        a = np.empty((200, 200, 3), np.float32)
        a[:] = rgb
        log = {}
        out = pk.white_balance(a, CORR, log)
        np.testing.assert_allclose(out[0, 0] / a[0, 0], self.expected_gains(rgb), atol=2e-3)
        return out, log

    def test_mild_cast_is_neutralised(self):
        out, log = self.check((0.74, 0.70, 0.66))
        self.assertIn("gains", log["wb"])
        spread_before, spread_after = 0.08, float(out[0, 0].max() - out[0, 0].min())
        self.assertLess(spread_after, spread_before / 3)
        self.assertLessEqual(out.max(), 0.74 + 1e-6)  # whites never pushed past their old ceiling

    def test_strong_cast_is_capped(self):
        out, _ = self.check((0.30, 0.25, 0.21))  # needs more than wb_max_gain: corrected only partly
        self.assertGreater(float(out[0, 0, 0] - out[0, 0, 2]), 0.02)

    def test_colourful_image_is_left_alone(self):
        a = np.empty((100, 100, 3), np.float32)
        a[:] = (0.9, 0.3, 0.2)
        log = {}
        self.assertIs(pk.white_balance(a, CORR, log), a)
        self.assertIn("skipped (neutral area", log["wb"])


class LevelsAndDenoise(unittest.TestCase):
    def test_levels_stretch_is_capped(self):
        a = np.repeat(np.linspace(0.4, 0.6, 256, dtype=np.float32)[None, :, None], 3, axis=2).repeat(50, axis=0)
        log = {}
        out = pk.levels(a, CORR, log)
        self.assertIn("black 0.120 white 0.800 scale 1.35", log["levels"])  # levels_max_black/min_white/max_scale
        self.assertGreaterEqual(out.min(), 0.0)
        self.assertLessEqual(out.max(), 1.0)
        self.assertGreater(np.ptp(out), np.ptp(a))

    def test_denoise_follows_the_noise(self):
        rng = np.random.default_rng(3)
        flat = np.full((300, 300, 3), 0.5, np.float32)
        log = {}
        pk.denoise(flat, CORR, log)
        self.assertIn("skipped", log["denoise"])
        noisy = np.clip(flat + rng.normal(0, 0.03, flat.shape).astype(np.float32), 0, 1)
        log = {}
        out = pk.denoise(noisy, CORR, log)
        h = float(re.match(r"h ([\d.]+)", log["denoise"]).group(1))
        self.assertTrue(1.0 <= h <= 5.0, log["denoise"])
        self.assertLess(out.std(), noisy.std() / 2)
        very = np.clip(flat + rng.normal(0, 0.12, flat.shape).astype(np.float32), 0, 1)
        log = {}
        pk.denoise(very, CORR, log)
        self.assertTrue(log["denoise"].startswith("h 5.0"), log["denoise"])  # capped at denoise_max


class Crops(unittest.TestCase):
    def test_ratio_region_and_focus(self):
        a = scene(1000, 750)
        energy = pk.energy_map(a)
        for ratio in (1.91, 1.0, 0.8, 4 / 3):
            with self.subTest(ratio=ratio):
                x0, y0, cw, ch = pk.best_crop(a, ratio, energy=energy)
                self.assertAlmostEqual(cw / ch, ratio, delta=0.01)
                self.assertTrue(0 <= x0 and 0 <= y0 and x0 + cw <= 1000 and y0 + ch <= 750)
                x0, y0, cw, ch = pk.best_crop(a, ratio, energy=energy, region=[0.5, 0.2, 1.0, 1.0])
                self.assertTrue(x0 >= 500 and y0 >= 150 and x0 + cw <= 1000 and y0 + ch <= 750)
        self.assertEqual(pk.best_crop(a, 1.0, focus=[0.0, 0.5]), (0, 0, 750, 750))
        with self.assertRaises(SystemExit):
            pk.best_crop(a, 1.0, energy=energy, region=[0.6, 0, 0.4, 1])


# ---------------------------------------------------------------- commands

class Process(TempDir):
    """One processed batch is shared; each test works on its own copy of it."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp())
        cls.src, cls.base_out = cls.base / "in", cls.base / "out"
        cls.src.mkdir()
        save_with_metadata(scene(), cls.src / "kitchen.jpg")
        save_with_metadata(scene(1000, 750, seed=5), cls.src / "hall.jpg", orientation=6)  # shot on its side
        pk.to_img(facade(0.85, w=900, h=1200)).save(cls.src / "facade.png")
        cfg = cls.base / "cfg.json"
        cfg.write_text(json.dumps({"master_long_edge": 1400}), encoding="utf-8")
        code, text = run("process", cls.src, cls.base_out, "--config", cfg)
        if code:
            raise RuntimeError(text)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, True)

    def setUp(self):
        super().setUp()
        self.out = self.tmp / "out"
        shutil.copytree(self.base_out, self.out)

    def process(self, *extra, out=None):
        code, text = run("process", self.src, out or self.out, "--config", self.config(), *extra)
        self.assertEqual(code, 0, text)
        return text

    def test_platform_sizes_metadata_and_report(self):
        stems = ["facade", "hall", "kitchen"]
        for stem in stems:
            for p in CFG["platforms"]:
                path = self.out / stem / f"{p['id']}_{p['w']}x{p['h']}.jpg"
                with self.subTest(file=path.name, stem=stem), Image.open(path) as im:
                    self.assertEqual(im.size, (p["w"], p["h"]))
                    self.assertNotIn("exif", im.info)
                    self.assertNotIn("icc_profile", im.info)
        with Image.open(self.out / "hall" / "00_master.png") as im:
            self.assertGreater(im.height, im.width)  # EXIF orientation applied, then dropped
        report = json.loads((self.out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(report), stems)
        self.assertIn("keystone", report["facade"]["verticals"])
        with open(self.out / "manifest.csv", encoding="utf-8") as fh:
            self.assertEqual(len(list(csv.DictReader(fh))), 3 * len(CFG["platforms"]))
        self.assertTrue((self.out / "_review" / "before_after_01.jpg").is_file())
        self.assertEqual(run("verify", self.out)[0], 0)

    def test_deterministic(self):
        self.process(out=self.tmp / "again")
        first = sorted(p.relative_to(self.out) for p in self.out.rglob("*") if p.is_file())
        second = sorted(p.relative_to(self.tmp / "again") for p in (self.tmp / "again").rglob("*") if p.is_file())
        self.assertEqual(first, second)
        for rel in first:
            if rel.name == "report.json":
                continue  # holds the output-independent source path only, but compare the rest byte for byte
            with self.subTest(file=str(rel)):
                self.assertEqual((self.out / rel).read_bytes(), (self.tmp / "again" / rel).read_bytes())

    def test_verify_catches_metadata(self):
        save_with_metadata(scene(200, 150), self.out / "kitchen" / "leaked.jpg")
        code, text = run("verify", self.out)
        self.assertEqual(code, 1)
        self.assertIn("METADATA", text)

    def test_overrides_and_only_rerun(self):
        overrides = self.tmp / "overrides.json"
        overrides.write_text(json.dumps({"kitchen": {"exclude": ["gads-square"], "verticals": False},
                                         "hall": {"skip": True}}), encoding="utf-8")
        self.process("--overrides", overrides, "--only", "kitchen")
        self.assertFalse(list((self.out / "kitchen").glob("gads-square_*")))
        report = json.loads((self.out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["kitchen"]["verticals"], "off")
        self.assertIn("facade", report)  # the other photos' rows survive an --only rerun
        with open(self.out / "manifest.csv", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 3 * len(CFG["platforms"]) - 1)
        self.assertTrue((self.out / "_review" / "rerun_before_after_01.jpg").is_file())

    def test_cards(self):
        cards = self.tmp / "cards.json"
        cards.write_text(json.dumps([{"id": "t", "source": "kitchen", "headline": "A sample headline"},
                                     {"id": "w", "source": "facade", "fit": "whole", "formats": ["gbp-card"]}]),
                         encoding="utf-8")
        code, text = run("cards", self.out, cards, "--config", self.config())
        self.assertEqual(code, 0, text)
        for name, fmt in [("kitchen/card_t_" + f, f) for f in CFG["card_formats"]] + [("facade/card_w_gbp-card", "gbp-card")]:
            spec = CFG["card_formats"][fmt]
            with self.subTest(card=name), Image.open(self.out / f"{name}_{spec['w']}x{spec['h']}.jpg") as im:
                self.assertEqual(im.size, (spec["w"], spec["h"]))
        self.assertEqual(run("verify", self.out)[0], 0)

    def test_json_summaries(self):
        code, text = run("process", self.src, self.out, "--config", self.config(), "--only", "kitchen", "--json")
        self.assertEqual(code, 0)
        s = json.loads(text)   # nothing but the JSON on stdout
        self.assertEqual((s["command"], s["photos"], s["processed"]), ("process", 3, ["kitchen"]))
        self.assertEqual(s["exports"], 3 * len(CFG["platforms"]))
        code, text = run("verify", self.out, "--json")
        self.assertEqual((code, json.loads(text)["clean"]), (0, True))
        save_with_metadata(scene(200, 150), self.out / "kitchen" / "leaked.jpg")
        code, text = run("verify", self.out, "--json")
        v = json.loads(text)
        self.assertEqual((code, v["clean"], len(v["metadata"])), (1, False, 1))
        cards = self.tmp / "cards.json"
        cards.write_text(json.dumps([{"id": "x", "source": "nothing-here"}]), encoding="utf-8")
        code, text = run("cards", self.out, cards, "--config", self.config(), "--json")
        self.assertEqual((code, json.loads(text)["cards"]), (1, []))


class Doctor(TempDir):
    def doctor(self, *extra):
        code, text = run("doctor", "--json", *extra)
        return code, json.loads(text) if text.strip() else {}

    def test_setup_is_reported(self):
        code, d = self.doctor("--today", "2026-11-15")
        self.assertEqual(code, 0)
        self.assertEqual(d["problems"], [])
        self.assertTrue(d["webp"])
        self.assertEqual(d["platforms_checked"], CFG["platforms_checked"])
        self.assertFalse([w for w in d["warnings"] if "platform sizes" in w])

    def test_old_platform_sizes_warn(self):
        cfg = self.tmp / "cfg.json"
        cfg.write_text(json.dumps({"platforms_checked": "2026-01"}), encoding="utf-8")
        code, d = self.doctor("--config", cfg, "--today", "2026-12-07")
        self.assertEqual(code, 0)   # a warning, not a problem
        self.assertTrue(any("last checked 2026-01 (11 months ago)" in w for w in d["warnings"]))

    def test_missing_brand_file_and_bad_config(self):
        cfg = self.tmp / "cfg.json"
        cfg.write_text(json.dumps({"brand": {"logo": "nope/logo.png"}}), encoding="utf-8")
        code, d = self.doctor("--config", cfg)
        self.assertTrue(any(w.startswith("brand.logo not found") for w in d["warnings"]))
        cfg.write_text(json.dumps({"brand": {"font": ["a-latin.woff2", "b-latin-ext.woff2"]}}), encoding="utf-8")
        code, d = self.doctor("--config", cfg)   # a list of font subsets: each file checked
        self.assertEqual(len([w for w in d["warnings"] if w.startswith("brand.font not found")]), 2)
        bad = self.tmp / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        self.assertEqual(run("doctor", "--config", bad)[0], 2)
        cfg.write_text(json.dumps({"platforms_checked": "October"}), encoding="utf-8")
        code, d = self.doctor("--config", cfg)
        self.assertEqual(code, 1)


class WebProfile(TempDir):
    def setUp(self):
        super().setUp()
        self.src, self.out = self.tmp / "in", self.tmp / "out"
        self.src.mkdir()
        save_with_metadata(scene(1300, 900), self.src / "room.jpg")

    def process(self, *extra, **cfg):
        code, text = run("process", self.src, self.out, "--config", self.config(**cfg), *extra)
        return code, text

    def manifest(self):
        return json.loads((self.out / pk.WEB_MANIFEST).read_text(encoding="utf-8"))["images"]

    def test_widths_formats_srcset(self):
        code, text = self.process("--profile", "web")
        self.assertEqual(code, 0, text)
        entry = self.manifest()["room"]
        formats = ["avif", "webp"] if AVIF else ["webp"]
        self.assertEqual(sorted(entry["srcset"]), sorted(formats))
        widths = [480, 800, 1200]  # 1600 is wider than the 1300 px photo: skipped, never upscaled
        self.assertIn("1600 px skipped", " ".join(entry["notes"]))
        for fmt in formats:
            self.assertEqual(entry["srcset"][fmt], ", ".join(f"room-{w}{pk.WEB_EXT[fmt]} {w}w" for w in widths))
        self.assertEqual(entry["src"], "room-1200.jpg")
        self.assertEqual(len(entry["files"]), len(widths) * len(formats) + 1)
        for f in entry["files"]:
            with self.subTest(file=f["file"]), Image.open(self.out / f["file"]) as im:
                self.assertEqual(im.size, (f["width"], f["height"]))
                self.assertAlmostEqual(f["width"] / f["height"], entry["width"] / entry["height"], delta=0.01)
                self.assertNotIn("exif", im.info)
        self.assertFalse(list((self.out / "room").glob("gads-*")))  # web only: no platform files
        self.assertEqual(run("verify", self.out)[0], 0)

    def test_ratio_prefix_and_fallback_width(self):
        code, text = self.process("--profile", "web", web={"ratio": 1.5, "url_prefix": "/img/", "widths": [400, 640],
                                                           "fallback": {"format": "jpeg", "width": 2000}})
        self.assertEqual(code, 0, text)
        entry = self.manifest()["room"]
        self.assertAlmostEqual(entry["width"] / entry["height"], 1.5, delta=0.01)
        self.assertTrue(entry["srcset"]["webp"].startswith("/img/room-400.webp 400w"))
        self.assertEqual(entry["src"], "/img/room-640.jpg")

    def test_budget(self):
        code, text = self.process("--profile", "web", web={"max_bytes": 5000})
        self.assertIn("OVER BUDGET", text)
        code, text = run("verify", self.out)
        self.assertEqual(code, 1)
        self.assertIn("OVER BUDGET", text)

    def test_verify_checks_sizes_and_presence(self):
        self.process("--profile", "web")
        path = self.out / pk.WEB_MANIFEST
        data = json.loads(path.read_text(encoding="utf-8"))
        data["images"]["room"]["files"][0]["width"] += 1
        path.write_text(json.dumps(data), encoding="utf-8")
        (self.out / data["images"]["room"]["files"][1]["file"]).unlink()
        code, text = run("verify", self.out)
        self.assertEqual(code, 1)
        self.assertIn("SIZE", text)
        self.assertIn("MISSING", text)

    def test_profiles_keep_each_other(self):
        self.process()                       # platforms
        self.process("--profile", "web")     # must not delete the platform files or rows
        platform_files = list((self.out / "room").glob("gads-*.jpg"))
        self.assertEqual(len(platform_files), 3)
        with open(self.out / "manifest.csv", encoding="utf-8") as fh:
            self.assertEqual(len(list(csv.DictReader(fh))), len(CFG["platforms"]))
        self.process()                       # and a platforms rerun keeps the web files
        self.assertTrue((self.out / "room" / "web" / "room-480.webp").is_file())
        report = json.loads((self.out / "report.json").read_text(encoding="utf-8"))["room"]
        self.assertIn("exports", report)
        self.assertIn("web", report)
        code, _ = self.process("--profile", "platforms,web")
        self.assertEqual(code, 0)

    def test_bad_profile(self):
        code, _ = self.process("--profile", "print")
        self.assertNotEqual(code, 0)


class Inputs(TempDir):
    """Bad input stops with exit 2 and a message; typos warn. Each case once crashed or was ignored silently."""

    def setUp(self):
        super().setUp()
        self.src = self.tmp / "in"
        self.src.mkdir()
        pk.to_img(scene(400, 300)).save(self.src / "WA_13.52.03.jpeg")

    def process(self, *extra, src=None, out=None):
        code, text = run("process", src or self.src, out or self.tmp / "out", "--config", self.config(), "--json",
                         *extra)
        return code, (json.loads(text) if code == 0 else None)

    def overrides(self, data):
        path = self.tmp / "overrides.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_nothing_to_process(self):
        (self.tmp / "empty").mkdir()
        self.assertEqual(self.process(src=self.tmp / "empty")[0], 2)
        self.assertEqual(self.process(src=self.tmp / "missing")[0], 2)
        (self.tmp / "heic").mkdir()
        (self.tmp / "heic" / "IMG_1.HEIC").write_bytes(b"not read")
        with mock.patch.object(pk, "heif_support", return_value=False):
            self.assertEqual(self.process(src=self.tmp / "heic")[0], 2)
            (self.tmp / "heic" / "IMG_2.jpg").write_bytes((self.src / "WA_13.52.03.jpeg").read_bytes())
            code, s = self.process(src=self.tmp / "heic")
        self.assertEqual(code, 0)
        self.assertTrue(any("HEIC" in w for w in s["warnings"]))

    def test_unreadable_files_are_skipped_with_a_warning(self):
        good = (self.src / "WA_13.52.03.jpeg").read_bytes()
        (self.src / "empty.jpg").write_bytes(b"")
        (self.src / "notes.png").write_bytes(b"not an image")
        (self.src / "cut.jpg").write_bytes(good[:len(good) // 3])
        code, s = self.process()
        self.assertEqual(code, 0)
        self.assertEqual(s["processed"], ["WA_13-52-03"])
        self.assertEqual(sorted(s["unreadable"]), ["cut.jpg", "empty.jpg", "notes.png"])
        self.assertEqual(sum("cannot read" in w for w in s["warnings"]), 3)
        # a file that breaks between runs keeps the exports of the run that could read it
        out = self.tmp / "out"
        before = sorted(f.name for f in (out / "WA_13-52-03").glob("*"))
        (self.src / "WA_13.52.03.jpeg").write_bytes(good[:200])
        code, s = self.process()
        self.assertEqual(code, 2)   # nothing could be read
        self.assertEqual(sorted(f.name for f in (out / "WA_13-52-03").glob("*")), before)

    def test_the_content_decides_the_format_not_the_name(self):
        (self.src / "photo.jpg").write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 80 60\n%%EndComments\n"
                                             b"showpage\n%%EOF\n")
        with mock.patch("PIL.EpsImagePlugin.Ghostscript", side_effect=AssertionError("Ghostscript was called")):
            code, s = self.process()
        self.assertEqual((code, s["unreadable"], s["processed"]), (0, ["photo.jpg"], ["WA_13-52-03"]))
        two = [pk.to_img(scene(400, 300, seed)) for seed in (1, 2)]   # phones write multi-picture JPEGs
        two[0].save(self.src / "phone.jpg", "MPO", save_all=True, append_images=two[1:])
        with Image.open(self.src / "phone.jpg") as im:
            self.assertEqual(im.format, "MPO")
        self.assertIn("phone", self.process()[1]["processed"])

    def test_output_inside_input(self):
        self.assertEqual(self.process(out=self.src / "out")[0], 2)
        self.assertEqual(self.process(out=self.src)[0], 2)

    def test_only_accepts_file_and_report_names(self):
        for name in ("WA_13.52.03", "WA_13.52.03.jpeg", "WA_13-52-03", "wa_13.52.03"):
            with self.subTest(only=name):
                code, s = self.process("--only", name)
                self.assertEqual((code, s["processed"]), (0, ["WA_13-52-03"]))
        self.assertEqual(self.process("--only", "kitchen")[0], 2)

    def test_overrides_checked(self):
        code, s = self.process("--overrides", self.overrides(
            {"WA_13.52.03": {"verticals": False, "rotat": 2, "correction": {"verticals_min_lin": 0.08}},
             "squre": {}}))
        self.assertEqual(code, 0)
        text = " ".join(s["warnings"])
        for part in ("'rotat'", "did you mean 'rotate'", "verticals_min_lin", "'squre'"):
            self.assertIn(part, text)
        report = json.loads((self.tmp / "out" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["WA_13-52-03"]["verticals"], "off")   # keyed by the file name, still applied
        for bad in ({"rotate": "abc"}, {"focus": [2, 0.5]}, {"wb": "no"}, {"correction": {"vibrance": "high"}}):
            with self.subTest(override=bad):
                self.assertEqual(self.process("--overrides", self.overrides({"WA_13-52-03": bad}))[0], 2)

    def test_config_checked(self):
        cfg = self.tmp / "typo.json"
        cfg.write_text(json.dumps({"correction": {"vibrence": 0.2}}), encoding="utf-8")
        code, text = run("process", self.src, self.tmp / "out", "--config", cfg, "--json")
        self.assertEqual(code, 0)
        self.assertIn("did you mean 'vibrance'", " ".join(json.loads(text)["warnings"]))
        cfg.write_text(json.dumps({"jpeg_quality": "high"}), encoding="utf-8")
        self.assertEqual(run("process", self.src, self.tmp / "out", "--config", cfg)[0], 2)

    @unittest.skipUnless(pk.heif_support(), "pillow-heif not installed")
    def test_heic_is_read(self):
        pk.to_img(scene(400, 300)).save(self.src / "phone.heic", format="HEIF", quality=90)
        code, s = self.process()
        self.assertEqual(code, 0)
        self.assertIn("phone", s["processed"])
        self.assertEqual(run("verify", self.tmp / "out")[0], 0)


class ColourProfiles(TempDir):
    """Phone photos are Display P3. Pillow in the browser has no LittleCMS, so the script converts them itself."""

    def without_lcms(self):
        real = features.check
        return mock.patch.object(pk.features, "check", side_effect=lambda f: f != "littlecms2" and real(f))

    def test_p3_colours_without_littlecms(self):
        a = np.zeros((60, 90, 3), np.uint8)
        for i, c in enumerate(((204, 77, 51), (77, 153, 64), (217, 166, 77))):
            a[:, i * 30:(i + 1) * 30] = c
        path = self.tmp / "p3.png"
        Image.fromarray(a).save(path, icc_profile=rgb_profile())
        with self.without_lcms():
            out = pk.load_rgb(path, 1400) * 255
        for x, want in ((15, (221, 64, 37)), (45, (38, 155, 48)), (75, (226, 163, 55))):
            np.testing.assert_allclose(out[30, x], want, atol=1.5)

    @unittest.skipUnless(features.check("littlecms2"), "needs LittleCMS to compare with")
    def test_same_as_littlecms(self):
        im = Image.fromarray(np.random.default_rng(3).integers(0, 256, (300, 300, 3), np.uint8))
        srgb = tuple(tuple(c) for c in pk.SRGB_TO_XYZ.T)
        table = [round(65535 * (i / 255) ** 1.8) for i in range(256)]
        for name, profile in {
            "P3": rgb_profile(),
            "gamma 2.2": rgb_profile(curve=b"curv" + struct.pack(">IIH", 0, 1, 563)),
            "table": rgb_profile(curve=b"curv" + struct.pack(">II256H", 0, 256, *table)),
            "para 0": rgb_profile(curve=b"para" + struct.pack(">IHHi", 0, 0, 0, round(2.2 * 65536))),
            "sRGB": rgb_profile(srgb),
        }.items():
            with self.subTest(profile=name):
                lcms, own = (np.asarray(f(im, profile)).astype(int) for f in (pk.to_srgb, pk.matrix_to_srgb))
                self.assertLessEqual(np.abs(lcms - own).max(), 2)
                if name == "P3":
                    self.assertGreater(np.abs(lcms - np.asarray(im)).mean(), 5)   # it was really converted

    def test_unusable_profile_warns(self):
        src = self.tmp / "in"
        src.mkdir()
        cmyk = rgb_profile().replace(b"RGB XYZ ", b"CMYKLab ", 1)
        for name, icc in (("cmyk", cmyk), ("cut", rgb_profile()[:200]), ("junk", b"no profile")):
            pk.to_img(scene(400, 300)).save(src / f"{name}.jpg", icc_profile=icc)
        for lcms in (True, False):
            with self.subTest(lcms=lcms), (contextlib.nullcontext() if lcms else self.without_lcms()):
                code, text = run("process", src, self.tmp / "out", "--config", self.config(), "--json")
                s = json.loads(text)
                self.assertEqual((code, len(s["processed"])), (0, 3))
                self.assertEqual(sum("colour profile" in w for w in s["warnings"]), 3)


class CardText(TempDir):
    """Pillow's own font has ASCII only: accented letters need a brand font or a system font, or they are boxes."""
    TEXT = "Árvíztűrő tükörfúrógép, čćđšž"

    def test_system_font_covers_accents(self):
        if not pk.system_font():
            self.skipTest("no system font from SYSTEM_FONTS on this machine")
        self.assertEqual(pk.font(CFG, 30, 600).missing(self.TEXT), [])

    def test_missing_letters_warn(self):
        with mock.patch.dict(pk._SYSFONT, {False: None, True: None}):
            self.assertIn("ő", pk.font(CFG, 30, 600).missing(self.TEXT))
            code, text = run("doctor", "--json")
            self.assertTrue(any("boxes" in w for w in json.loads(text)["warnings"]))


class StraighteningGuard(unittest.TestCase):
    """A crop must buy a clear gain: a curved stair once lost a fifth of its width for 0.2 degrees."""

    def test_already_straight(self):
        log = {}
        out = pk.verticals(facade(tilt=0.004), CORR, log)   # about 0.2 degrees
        self.assertIn("already straight", log["verticals"])
        self.assertEqual(out.shape, (1600, 1200, 3))

    def test_small_gain_is_reverted(self):
        log = {}
        pk.verticals(facade(0.8), {**CORR, "verticals_min_gain_share": 1.0}, log)   # demands a perfect result
        self.assertIn("reverted", log["verticals"])
        self.assertIn("a gain under", log["verticals"])


class WebPage(unittest.TestCase):
    """web/: the page's own files exist, the worker fetches files the Pages build copies, one Pyodide version."""

    def test_files_and_pyodide_version(self):
        web = REPO / "web"
        html = (web / "index.html").read_text(encoding="utf-8")
        linked = re.findall(r'(?:src|href)="([\w.-]+\.(?:js|css))"', html)
        self.assertEqual(sorted(linked), ["app.js", "style.css"])
        for name in linked:
            self.assertTrue((web / name).is_file(), name)
        worker = (web / "worker.js").read_text(encoding="utf-8")
        self.assertEqual(len(set(re.findall(r"pyodide/(v[\d.]+)/", worker))), 1)
        fetched = re.findall(r'fetch\("([\w.]+)"\)', worker)
        self.assertEqual(sorted(fetched), ["config.default.json", "photo_kit.py"])

        script = (web / "app.js").read_text(encoding="utf-8")
        for field in re.findall(r'<(?:textarea|input type="text") id="([\w-]+)"', html):   # every text field has a label
            self.assertRegex(html, rf'<label for="{field}">|<label>[^<]*<input[^>]*id="{field}"', field)
        for key in ("fx", "fy", "x0", "y0", "x1", "y1"):   # the crop point and box work without a mouse
            self.assertIn(f'spot("{key}", ', script)

    def test_sheet_thumb_height(self):
        img = pk.sheet_thumb(np.zeros((300, 600, 3), np.float32))
        self.assertEqual(img.size, (pk.SHEET_H * 2, pk.SHEET_H))


if __name__ == "__main__":
    unittest.main()
