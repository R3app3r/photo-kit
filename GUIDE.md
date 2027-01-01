# photo-kit guide

Photo pipeline for ads, social posts and website images · deterministic batch processing · reusable for any brand

> [!NOTE]
> **In one line:** put real project photos in a folder, run one command, get straightened and colour-corrected photos in every platform size or as a website image set (metadata stripped), a before/after review sheet, and branded post cards. Every decision is written to a report, so review and fixes need only small text edits, no image editing.

## 1. Where it lives

| Path | What |
|---|---|
| `~/.claude/skills/photo-kit/SKILL.md` | Instructions Claude follows (runs on a small model: `model: haiku`) |
| `…/scripts/photo_kit.py` | The tool: `process`, `cards`, `verify`, `doctor` |
| `…/config.default.json` | All defaults (sizes, correction strengths, card layout) |
| `…/GUIDE.md` | This guide |
| `…/examples/` | A review sheet plus the config, overrides and cards files that made it |
| `…/web/` | The browser version (section 14), published at https://r3app3r.github.io/photo-kit/ |
| `…/tests/` | Tests on synthetic images: `python -m unittest discover -s tests` (about 30 s) |
| project config JSON | Brand-specific overrides (logo, fonts, colours, url), deep-merged with defaults |
| `~/.cache/photo_kit/` | Fonts converted from woff2 to ttf (made automatically) |

A skill is picked up when a Claude Code session starts: open a new session to call it as `/photo-kit` or have Claude use it automatically. The script itself works any time from any terminal.

## 2. Dependencies

| Package | Tested version | Used for |
|---|---|---|
| Python | 3.14 and 3.10 (CI: 3.10 to 3.14, Linux and Windows) | runs everything |
| Pillow | 13.0 (12.3 on Python 3.10, the last release for it; both write AVIF). Older versions have known security holes in reading image files | load/save, colour profiles (ImageCms), resize (Lanczos), unsharp mask, drawing cards, WebP and AVIF |
| numpy | 2.5 | pixel maths (white balance, levels, vibrance) |
| opencv-python-headless | 5.0 | line detection (Canny + Hough), perspective warp, denoising, Sobel/Laplacian |
| fontTools + brotli | 4.67 / 1.2.1 (older brotli has a security hole) | convert web fonts (woff2) to ttf; read which characters a font covers |
| pillow-heif (optional) | 1.9 | read HEIC/HEIF photos (iPhone originals); without it they are skipped with a warning. Not in `requirements.txt`: its wheels bundle libheif and an HEVC codec under (L)GPL licences, so installing it is your choice: `pip install pillow-heif` |

```
python -m pip install -r requirements.txt
```

## 3. Use cases

- Google Ads image assets (1.91:1, 1:1, 4:5) from real job photos, plain (Google forbids logos, text and frames on them).
- Business Profile post photos (4:3), light correction only.
- LinkedIn feed photos (4:5, 1:1, 1.91:1) and branded LinkedIn cards with a headline.
- Website images: each photo in several widths as AVIF and WebP with a JPEG fallback, ready `srcset` strings and a byte budget (`--profile web`).
- Straightening phone shots of rooms and furniture (converging verticals) in bulk.
- Cleaning chat-app or re-saved JPEGs (compression blocks) before publishing.
- Ranking a photo library: the report scores sharpness and resolution so the best candidates surface first (section 15).
- Any brand: supply a project config with logo, fonts and colours.

## 4. Workflow

1. **Collect** originals into a folder (sub-folders become name prefixes, e.g. `in/kitchen/photo-3.jpg` → `kitchen__photo-3`). Ask for original files, not chat-app copies. The output folder must be outside it, or the next run would process its own exports.
2. **Process**: `python photo_kit.py process IN OUT --config <project config>` (add `--profile web` for website images, `--profile platforms,web` for both)
3. **Review text first**: console summary, `report.json`, `manifest.csv` flags. Then look at `_review/before_after_NN.jpg`.
4. **Fix by overrides**: write `OUT/overrides.json`, rerun only those photos with `--only stem1,stem2` (the other photos' rows are kept).
5. **Cards**: write `cards.json` with approved headlines; `python photo_kit.py cards OUT cards.json --config …`
6. **Verify**: `python photo_kit.py verify OUT` must say `clean` (no Exif, XMP, ICC or C2PA left; web files present, at their stated size and within the byte budget).
7. **Human audit** of every file, then upload. Never publish `report.json`: it records where the source photos are.

## 5. Commands

| Command | Arguments |
|---|---|
| `process IN OUT` | `--config` project JSON · `--overrides` per-photo JSON · `--only` comma-separated photo names: the report name (`WA_13-52-03`) or the file name with or without its extension (`WA_13.52.03.jpeg`, `WA_13.52.03`), any case · `--profile` `platforms` (default), `web` or `platforms,web` |
| `cards OUT CARDS.json` | `--config`. Reads `OUT/<stem>/00_master.png` |
| `verify OUT` | exit code 1 if any file still carries metadata, or a web file is missing, has another size than `web-manifest.json` says, or is over its byte budget |
| `doctor` | `--config`. Python and library versions, AVIF, WebP and HEIC support, brand files, the card font and whether it has accented letters, and the age of `platforms_checked`. Problems exit 1; warnings (no AVIF or HEIC, a missing brand file, a card font without accents, sizes checked more than 6 months ago) do not |
| `--json` | on any command: one JSON summary on stdout instead of the progress lines (`process`: photos, unreadable files, exports, flagged files, sheets; `cards`: cards made, missing masters; `verify`: metadata and web problems; `doctor`: versions, problems, warnings). Every summary lists the run's `warnings` |
| `--version` | prints the script version |

Exit codes: 0 ok, 1 problems found (`verify` findings, `cards` with a missing master, `doctor` problems), 2 bad arguments, config or overrides: a missing or empty input folder, an output folder inside the input folder, an `--only` name that matches no photo, a run in which no photo could be read, a value of the wrong type (`"rotate": "abc"`). Unknown keys in the config or the overrides, and overrides for photos that are not in the run, are warnings (on stderr, and in the `--json` summary), with the nearest known name: `unknown key 'rotat' is ignored (did you mean 'rotate'?)`. A photo that cannot be read (empty, truncated, or not really a JPEG, PNG, WebP, TIFF or HEIC, whatever its name says) is skipped with a warning and the rest of the batch runs; its exports from an earlier run are kept.

## 6. What comes out

| File in `OUT/<stem>/` | Size | Destination |
|---|---|---|
| `00_master.png` | long edge ≤ 3000 | corrected master, lossless (source for cards); not for upload |
| `gads-landscape_1200x628.jpg` | 1.91:1 | Google Ads image asset |
| `gads-square_1200x1200.jpg` | 1:1 | Google Ads image asset |
| `gads-portrait_960x1200.jpg` | 4:5 | Google Ads image asset |
| `gbp-post_1200x900.jpg` | 4:3 | Google Business Profile post |
| `li-portrait_1080x1350.jpg` | 4:5 | LinkedIn feed (largest on mobile) |
| `li-square_1200x1200.jpg` | 1:1 | LinkedIn feed |
| `li-landscape_1200x627.jpg` | 1.91:1 | LinkedIn feed / link image |
| `card_<id>_<format>_WxH.jpg` | see card formats | branded LinkedIn card (Business Profile card only on request) |

Plus in `OUT/`: `manifest.csv` (file, platform, size, crop box, flag), `report.json` (every decision), `_review/before_after_NN.jpg` (4 photos per sheet; reruns write `rerun_before_after_NN.jpg`).

| Flag | Meaning |
|---|---|
| *(empty)* | the crop had at least the output's pixels |
| `UPSCALED x1.0–1.25` | slightly enlarged: fine |
| `TOO SMALL xN: replace source` | enlarged more than `max_upscale`: get the original or exclude that size |

### Website images (`--profile web`)

| File | What |
|---|---|
| `OUT/<stem>/web/<stem>-<width>.avif` and `.webp` | one per width in `web.widths` that is not wider than the photo (never upscaled) |
| `OUT/<stem>/web/<stem>-<width>.jpg` | one fallback JPEG at the largest width up to `web.fallback.width` |
| `OUT/web-manifest.json` | per photo: `width`, `height`, `sizes`, `srcset` per format, `src` (the fallback), `files` (format, width, height, bytes, budget, flag), `notes` |

The manifest gives everything a `<picture>` element needs:

```html
<picture>
  <source type="image/avif" srcset="[srcset.avif]" sizes="[sizes]">
  <source type="image/webp" srcset="[srcset.webp]" sizes="[sizes]">
  <img src="[src]" width="[width]" height="[height]" alt="[describe the photo]">
</picture>
```

A file over `web.max_bytes` is flagged `OVER BUDGET` in the console and the manifest, and fails `verify`.
A run of one profile leaves the other profile's files, `manifest.csv` rows and report entries alone.

## 7. Processing order (per photo)

1. Rotate by Exif, convert any embedded colour profile (phones: Display P3) to sRGB, shrink to `master_long_edge`. A profile that cannot be used (CMYK, damaged) gives a warning. Without LittleCMS, as in the browser, the script converts matrix profiles itself.
2. Optional manual rotation (override).
3. **Denoise**: measure noise, remove JPEG blocks and grain only when they are there.
4. **Verticals**: find near-vertical lines; skip when they already lean less than `verticals_min_gain`; compute their vanishing point, warp so they become vertical, crop to the valid area, re-measure; revert unless the mean lean drops by at least `verticals_min_gain` degrees and by `verticals_min_gain_share` of what it was, so a crop always buys a clear gain.
5. **White balance** from bright near-neutral pixels, gains capped, never brighter than before.
6. **Levels**: percentile black/white points with a capped stretch, then a mild midtone gamma.
7. **Clarity** (off by default): local contrast on lightness only.
8. **Vibrance**: boosts low-saturation colours most.
9. Per platform: best crop (most detail, centre-weighted, or your focus point and region) → Lanczos resize → brightness-only sharpening scaled to the resize → JPEG.
10. Web profile: optional crop to `web.ratio` (same crop logic) → per width: Lanczos resize → the same sharpening → AVIF, WebP, fallback JPEG.

## 8. Config reference

`config.default.json`; a project config lists only what differs (deep-merged).

### Top level

| Key | Default | Meaning |
|---|---|---|
| `platforms_checked` | "2026-10" | month (YYYY-MM) the `platforms` sizes were last compared with the upload screens; `doctor` warns after 6 months. Update it when you check |
| `master_long_edge` | 3000 | masters are shrunk to this; enough for every 1200 px output |
| `jpeg_quality` | 95 | exports and cards (4:4:4 chroma, progressive); review sheets use 85 |
| `max_upscale` | 1.25 | above this an export is flagged TOO SMALL |
| `platforms[]` | 7 entries | `id`, `label`, `w`, `h` (section 6). Add or remove sizes here. |

### `web`

| Key | Default | Meaning |
|---|---|---|
| `widths` | [480, 800, 1200, 1600] | output widths; any wider than the photo is skipped |
| `formats` | ["avif", "webp"] | `srcset` formats (also `jpeg`) |
| `fallback` | jpeg at 1200 | one extra file for `<img src>`, at the largest width up to this; `null` for none |
| `quality` | avif 55 · webp 78 · jpeg 82 | per format |
| `ratio` | null | crop the web set to this width/height ratio; null keeps the photo's shape |
| `sizes` | "100vw" | copied into the manifest; set it to how wide the image shows on the page |
| `url_prefix` | "" | put before every file name in `srcset` and `src`, e.g. `/images/` |
| `max_bytes` | 300000 | budget per file; above it the file is flagged and `verify` fails; null = no budget |

### `correction`

| Key | Default | Meaning |
|---|---|---|
| `denoise_k` / `denoise_max` | 0.9 / 5 | strength = measured noise × k, capped; below 1 it is skipped |
| `verticals` | true | straighten converging verticals |
| `verticals_strength` | 0.9 | 1 = fully vertical; 0.9 looks more natural |
| `verticals_max_deg` | 13 | refuse corrections that need more (wide-angle, wrong lines) |
| `verticals_search_deg` | 20 | lines within this angle of vertical are candidates |
| `verticals_min_line` | 0.12 | minimum line length as a share of the short edge |
| `verticals_min_lines` | 4 | fewer lines → skip |
| `verticals_min_gain` | 0.5 | degrees: a mean lean under this is left alone, and a correction must remove at least this much |
| `verticals_min_gain_share` | 0.3 | a correction must also remove this share of the lean (10.5° → 10.3° on a curved stair is reverted) |
| `verticals_max_crop` | 0.2 | skip when straightening would crop more than this share of the width or height |
| `wb_strength` | 0.8 | how much of the measured cast to remove |
| `wb_max_gain` | 0.12 | max ±12 % per channel |
| `wb_max_chroma` | 0.10 | a pixel counts as neutral below this colourfulness |
| `wb_min_share` | 0.02 | need at least 2 % neutral pixels, else skip |
| `wb_luma_from_pct` | 55 | only pixels brighter than this percentile are sampled |
| `levels_clip_low` / `levels_clip_high` | 0.3 / 99.7 | percentiles used as black / white points |
| `levels_max_black` | 0.12 | black point never above this |
| `levels_min_white` | 0.80 | white point never below this (protects dim photos) |
| `levels_max_scale` | 1.35 | maximum contrast stretch |
| `levels_target_median` | 0.5 | midtone target |
| `levels_gamma_range` | [0.85, 1.15] | midtone change limits |
| `clarity` | 0 | 0 = off; 0.3–0.5 gives local contrast to a flat photo |
| `vibrance` | 0.15 | 0 = off; above ~0.25 wood and skin turn orange |
| `sharpen` | radius 0.9, percent 80, threshold 3 | full strength after a ≥1.5× downscale; ×0.8 radius / ×0.7 amount at 1–1.5×; ×0.7 / ×0.35 when enlarged |

### `brand`

| Key | Meaning |
|---|---|
| `logo` | PNG with transparency (recoloured automatically); optional |
| `font` | one path or a list; list every subset file (e.g. latin + latin-ext woff2). Not set: the first of Noto Sans, DejaVu Sans, Liberation Sans, Arial or Segoe UI found in the system font folders. Pillow's own font has ASCII only, so `cards` and `doctor` warn about letters no font has (they would be boxes) |
| `swatch` / `swatch_fade` | optional real material photo as card background, faded toward `background` by 0.35 |
| `primary` / `on_primary` | band colour / text and logo on it |
| `accent` / `accent_light` | thin rule under the photo / subline colour |
| `background` | card frame colour |
| `url` | default subline |

### `card_formats`

| Format | Size | margin · band · logo · text (fractions) |
|---|---|---|
| `li-portrait-card` | 1080×1350 | 0.06 · 0.16 · 0.34 · 0.20 |
| `li-square-card` | 1200×1200 | 0.055 · 0.17 · 0.34 · 0.19 |
| `gbp-card` | 1200×900 | 0.045 · no band (small logo in the frame) |

`margin` = share of width around the photo; `band` = share of height for the colour band; `logo` / `text` = share of the band height.

## 9. Per-photo overrides (`OUT/overrides.json`)

```json
{ "kitchen__photo-8": {"exclude": ["gads-square", "gads-portrait"]},
  "team": {"verticals": false},
  "attic": {"region": [0, 0.1, 0.947, 1], "focus": [0.47, 0.1]},
  "kitchen-2": {"correction": {"verticals_max_deg": 15}, "vibrance": 0.08} }
```

| Key | Effect |
|---|---|
| `skip` | true: ignore this photo |
| `exclude` | list of platform ids not to export |
| `web_ratio` | crop ratio for this photo's web set (replaces `web.ratio`) |
| `focus` | [x, y] 0–1 of the master: crops centre on it, so each ratio lands at a different edge |
| `region` | [x0, y0, x1, y1] 0–1 of the master: every crop stays inside this box. With `focus` on the box's edge, all ratios hold that edge |
| `rotate` | degrees, + = clockwise, before everything else |
| `verticals` | false: no straightening |
| `wb` | false: no white balance (fog, snow, deliberate colour mood) |
| `vibrance` | number replacing the default |
| `correction` | any key of `correction` for this photo only |

A photo may be keyed by its report name or its file name (`WA_13.52.03` and `WA_13-52-03` both work). Unknown keys and photos warn; a wrong type stops the run with exit 2.

## 10. Cards (`cards.json`)

```json
[ {"id": "example", "source": "kitchen__photo-9",
   "headline": "Approved headline here",
   "subline": "example.com",
   "formats": ["li-portrait-card", "li-square-card"], "fit": "whole"} ]
```

| Key | Meaning |
|---|---|
| `id` | part of the file name |
| `source` | a stem from `process` |
| `headline` | approved copy only; shrinks until it fits two lines (min 14 px); ~45 characters max |
| `subline` | small line under it (default: brand url) |
| `formats` | card formats to render (default: all) |
| `fit` | `"whole"`: show the entire photo, the frame grows around it (best for portrait photos on portrait cards) |
| `focus` | [x, y]: steer the crop instead |
| `region` | [x0, y0, x1, y1]: keep the crop inside this box |

## 11. Constants inside the script (change only with a test batch)

| Where | Value |
|---|---|
| Input types | .jpg .jpeg .png .webp .tif .tiff, plus .heic .heif with pillow-heif; folders named `_kit` are skipped |
| Line detection | work copy 1000 px long edge · Gaussian blur 5×5 · Canny 40/120 · Hough: 1 px, 0.5°, threshold 60, max gap 8 px |
| Vanishing point | length-weighted least squares (SVD); treated as parallel beyond 1e6 px; skipped if inside 0.5× image height |
| Straightening limits | Lanczos warp, reflective border; the crop and gain limits are config keys (`verticals_max_crop`, `verticals_min_gain`, `verticals_min_gain_share`); revert when no lines are left to check the result |
| Noise estimate | median absolute Laplacian ÷ 0.6745 ÷ 2; non-local means template 5, search 15, colour strength 0.8× |
| Smart crop | edge energy (Sobel) on a 400 px copy, blur σ 6, centre weight exp(−d²/0.18), weight 0.5 + centre |
| Quality score | Laplacian variance on a 1200 px copy (higher = more detail), plus source size and short edge |
| Review sheet | row height 420 px, 4 photos per sheet, notes wrap to 3 lines |
| Cards | accent rule = 18 % of the photo width, ≥ 3 px tall; line height 1.18; subline 0.62× headline |
| Metadata check | JPEG, PNG, WebP and AVIF: no exif / icc / xmp / photoshop / comment fields; no "Exif", XMP, "c2pa", "jumb" bytes |
| Web encoding | WebP method 6; AVIF on one thread, so the same input gives the same bytes |

## 12. Rules that never change

- Google Ads images: plain exports only (no logo, text, frame, border); the logo is its own asset.
- Business Profile: light correction only; plain `gbp-post` by default.
- Never change the product: no recolouring, no added texture, no defect removal, no AI fill. Cropping clutter is fine.
- Only the organisation's own photos; no client faces or house numbers; nothing with a third-party photographer credit.
- Card headlines only from approved copy. Originals are never overwritten.

## 13. Test results

| Batch | Result |
|---|---|
| 8 interior photos | 7 sizes each in ~15 s; verticals fixed on 6 (e.g. 4.1° → 0.2°, 7.3° → 0.6°); a panorama and a photo of people correctly left alone |
| Quality fix (v1 → v2) | v1 looked fuzzy and ragged (sharpening amplified JPEG blocks). v2: noise-adaptive denoise, Lanczos warp, brightness-only sharpening scaled to the resize, JPEG 95, PNG masters → clean surfaces and edges, files 20–40 % larger (still far under 5 MB) |
| 47 candidates | ~3 min; ranked per topic by quality score; chat-app copies and narrow crops flagged TOO SMALL for square and portrait |
| 3 photos (2 buildings, 1 miniature) | see `examples/`: cathedral verticals 5.1° → 0.2°, a green backdrop cast removed; the ornate square found no long edges until `{"correction": {"verticals_min_line": 0.08}}` (5.6° → 2.3°) |
| Web profile, 1 phone photo | ~8 s; master 2000×3047; 4 widths × AVIF (22–130 KB) and WebP (32–186 KB) plus a 1200 px JPEG fallback (279 KB), all under the 300 KB budget |
| Browser version, the 3 example photos and one 27 MP photo | about 12 s per photo with the page in front (the CLI takes about 4 s, AVIF included); the 27 MP photo processed without memory trouble; square and miniature exports within 1 level of 255 of the CLI's on average; the cathedral straightened 4.9° → 0.3° (CLI: 5.1° → 0.5°) because OpenCV finds slightly different lines in WebAssembly |
| Automated tests | 46 tests on synthetic images (keystone, tilt, colour cast, noise, crops, every platform size, metadata, determinism, web profile, cards, JSON summaries, `doctor`, the browser page's files, bad input and settings, unreadable and mislabelled files, colour profiles with and without LittleCMS, card fonts, the straightening gain rule, HEIC when pillow-heif is installed); changing any correction limit makes one fail |

## 14. Browser version

`web/` is a static page that runs `photo_kit.py` unchanged, in Pyodide (Python compiled to WebAssembly), inside a Web Worker so the page stays responsive. Photos are written to Pyodide's in-memory file system and never leave the computer. The page runs the same commands as the CLI (`process` with `--only` for reruns, `cards`, `verify`) and offers the output folder as a zip.

| File | What |
|---|---|
| `web/index.html`, `web/style.css` | The page: photos, review, cards, download |
| `web/app.js` | Form, previews, per-photo overrides (the crop point and box come from clicks and drags on the corrected master, or from number fields that work with the keyboard) |
| `web/worker.js` | Loads Pyodide v314.0.8 and its Pillow, numpy, OpenCV, fontTools and brotli from jsDelivr, then runs the script |

Differences from the CLI: no AVIF (Pyodide's Pillow has no AVIF encoder, so web exports are WebP plus the JPEG fallback); about three times slower; about 22 MB on the first visit, cached after that; one woff2 or ttf font file for cards (the CLI also takes a list of subsets). Straightening can differ by a fraction of a degree, because OpenCV finds slightly different lines in WebAssembly; the other exports are the same to within rounding.

Run it locally (the page loads the script and the defaults from its own folder):

```
mkdir -p _site && cp web/* scripts/photo_kit.py config.default.json _site/ && python -m http.server -d _site 8000
```

`.github/workflows/pages.yml` builds the same folder and publishes it to GitHub Pages on every push to `main` that changes `web/`, the script or the defaults.

## 15. Ranking a photo library (pick candidates for the human)
Run `process` on a folder with one sub-folder per topic (`in/<topic>/...`; stems become `<topic>__<file>`). In
`report.json` every photo has `quality`: `source_px`, `sharpness` (Laplacian variance at 1200 px; higher = more
detail) and `short_edge`. Rank per topic by `sharpness × min(1, short_edge/1200)`, penalise photos with `TOO SMALL`
flags, then look at a contact sheet of the top 4–5 per topic and drop weak compositions. Report the shortlist with
reasons; the human chooses.

## 16. Tuning (human decision, then edit the project config, not the script)
`correction.vibrance` (default 0.15), `wb_strength` (0.8), `verticals_strength` (0.9), `verticals_max_deg` (13),
`sharpen`, `clarity` (0 = off; 0.3–0.5 gives local contrast to a flat photo); card layout in `card_formats` (margin,
band height, logo and text size as fractions).
A dull photo (median lightness ~50/100, whites below ~80) gets a per-photo override, e.g.
`{"stem": {"correction": {"levels_target_median": 0.6, "levels_clip_high": 99.0, "clarity": 0.5}, "vibrance": 0.3}}`;
on a test photo this lifted the median from 51 to 60 and the whites from 76 to 85. `--only` takes a file name or a
`folder__name` stem.

---

Author: Marton Rozsas · marton.rozsas@gmail.com
