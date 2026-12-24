---
name: photo-kit
description: Batch-prepare real project photos for ads and social posts. Corrects white balance, levels, converging verticals and vibrance, exports every platform size (Google Ads 1.91:1/1:1/4:5, Business Profile 4:3, LinkedIn 4:5/1:1/1.91:1) from one master with metadata stripped, builds before/after review sheets, and renders branded LinkedIn / Business Profile cards (logo, brand colours, brand font, quiet frame). Also exports website images (several widths in AVIF and WebP with a JPEG fallback, srcset strings, a byte budget). Use when the user wants photos edited, resized, straightened, turned into post/ad creatives, or prepared for a website. Deterministic script; the model only reviews reports and writes small JSON overrides, so a small model can run it.
model: haiku
license: MIT
metadata:
  author: Marton Rozsas
  version: "1.4.1"
---

# photo-kit

All pixel decisions are made by `scripts/photo_kit.py`. Your job is: run it, read `report.json` and the review
sheets, write overrides for the few photos that need them, rerun only those, then hand the folder to the human.
Do not edit images any other way. Do not rewrite the script unless a check below fails twice.

## Setup (once per project)
- Python 3.10+ and `pip install -r requirements.txt` (Pillow 13+, or 12.3 on Python 3.10; numpy, opencv-python-headless,
  fontTools, brotli).
- A project config (only what differs from `config.default.json`): brand logo, font file(s), colours, url, optional
  `swatch` (a REAL photo of a material the organisation uses; never a manufacturer's render, never invented texture).
  Web fonts are often split into subsets: list every file (`latin` and `latin-ext`) in `brand.font`.
  `examples/project-config.json` shows the shape.

## Run
```
python <skill-folder>/scripts/photo_kit.py process IN_DIR OUT_DIR --config <project config> [--overrides OUT_DIR/overrides.json] [--only stem1,stem2] [--profile platforms|web|platforms,web]
python <skill-folder>/scripts/photo_kit.py cards OUT_DIR cards.json --config <project config>
python <skill-folder>/scripts/photo_kit.py verify OUT_DIR
python <skill-folder>/scripts/photo_kit.py doctor [--config <project config>]
```
Run `doctor` first on a new machine or project: it reports problems (exit 1) and warnings, such as no AVIF
support, a missing brand file, or platform sizes last checked more than 6 months ago. Add `--json` to any command
for one JSON summary instead of the progress lines. Exit codes: 0 ok, 1 problems found, 2 bad arguments or config.
Output: `OUT_DIR/<stem>/00_master.png` (lossless), `<platform>_<w>x<h>.jpg`, `card_<id>_<format>_<w>x<h>.jpg`;
`manifest.csv` (file, platform, size, crop, flag), `report.json` (every decision), `_review/before_after_NN.jpg`.
`--profile web` (website images instead of the platform sizes; `platforms,web` for both) writes
`<stem>/web/<stem>-<width>.avif|.webp` plus one fallback `.jpg`, and `web-manifest.json` with each photo's `srcset`
per format, `src`, `sizes`, `width`/`height` and every file's bytes. A run of one profile keeps the other's files.
Never write OUT_DIR inside the input folder or a website's source tree. `report.json` records the source paths,
so never publish it.

## Review loop (read text first, look at images last)
1. Read the console summary and `report.json`. Per photo, act only on these signals:

| Signal in report | Action |
|---|---|
| `verticals: keystone ... lean A -> B` with B < 1 | fine |
| `verticals: skipped (needs X deg > max)` | look at that row of the sheet; if walls clearly lean, override `{"correction": {"verticals_max_deg": X+1}}`, rerun, and check the result looks natural; if not, remove the override and note it for the human |
| a pure tilt the detector missed | override `{"rotate": d}` (degrees, + = clockwise) |
| `verticals: reverted` / `skipped (N lines)` / `already straight` | fine (no strong verticals, e.g. people, panoramas, curved stairs; or the gain would not pay for the crop) |
| `skipped (N lines)` on furniture or a building whose edges clearly lean | ornament or handles break the edges up: override `{"correction": {"verticals_min_line": 0.08}}`, rerun, check the sheet |
| people in the photo and vertical correction applied | look at the sheet; if faces or bodies look stretched, override `{"verticals": false}` |
| `wb: skipped` | fine unless the sheet shows a colour cast; then tell the human (do not guess gains) |
| fog, snow or a deliberate colour mood shifted by `wb` | override `{"wb": false}` |
| manifest `TOO SMALL` | override `{"exclude": ["<platform id>"]}` or ask for the original file (chat-app copies are small) |
| manifest `UPSCALED x1.0–1.25` | fine |
| web `OVER BUDGET` | lower `web.quality` for that format or drop the widest width in the project config, rerun; tell the human if it stays over |
| web notes `N px skipped (photo is W px wide)` | fine: widths are never upscaled; ask for a larger original if the site needs that width |

2. Open the `_review` sheets once (they are small). Check: horizon and verticals straight, whites still white, no
   orange cast on wood or skin, nothing important cut off. For a bad crop, set `{"focus": [x, y]}` (0–1 of the
   master's width/height) on that stem. The automatic crop follows detail, so a patterned floor or tiles out-score
   plain surfaces and pull every size down onto them: check portrait photos of plain or white subjects. `focus`
   centres the window, so one point cannot hold the same edge across ratios. To keep something at an edge of the
   photo in every size, or cut clutter out of all of them, add `"region": [x0, y0, x1, y1]` (crops stay inside that
   box) and put `focus` on the box's edge, e.g. `{"region": [0, 0.1, 0.947, 1], "focus": [0.47, 0.1]}` pins every
   size to 10% from the top. Check the 1.91:1 size afterwards: a portrait photo may not fill it usefully; if so,
   `exclude` it or choose another photo for that size.
3. Write `OUT_DIR/overrides.json` as `{ "<stem>": {...}, ... }` and rerun with `--only` those stems.
4. Cards: write `cards.json` as a list of `{"id", "source": "<stem>", "headline", "subline"?, "formats": [...],
   "fit"?: "whole", "focus"?: [x, y], "region"?: [x0, y0, x1, y1]}`. Use `"fit": "whole"` for portrait photos on
   portrait cards (nothing cropped), a `focus` point for landscape cards (`region` works as in step 2). Headlines
   come ONLY from copy the human approved; max ~45 characters so it stays on two lines.
5. Run `verify` (must print `clean`; for web files it also checks presence, pixel size and the byte budget), then
   report: folder path, what each platform folder is for, flags left, and any photo you could not fix. For web images
   give the `srcset`/`src`/`sizes` from `web-manifest.json`, with `width` and `height` for the `<img>` tag; the
   site's `sizes` value is a human decision (the default `100vw` suits full-width images only). A per-photo
   `"web_ratio": 1.5` override crops the web set to one ratio. The human audits everything before it goes out.

## Ranking a photo library (pick candidates for the human)
Run `process` on a folder with one sub-folder per topic (`in/<topic>/...`; stems become `<topic>__<file>`). In
`report.json` every photo has `quality`: `source_px`, `sharpness` (Laplacian variance at 1200 px; higher = more
detail) and `short_edge`. Rank per topic by `sharpness × min(1, short_edge/1200)`, penalise photos with `TOO SMALL`
flags, then look at a contact sheet of the top 4–5 per topic and drop weak compositions. Report the shortlist with
reasons; the human chooses.

## Docs
- `GUIDE.md`: full reference (every setting, constant and output).
- Quality history: v1 sharpened JPEG blocks into ragged edges; v2 (current) denoises adaptively first, warps with
  Lanczos, sharpens brightness only and scales sharpening to the resize, writes JPEG 95 and PNG masters.

## Rules that never change
- Google Ads images: the plain exports only. No logo, text, frame or border on them (Google's image policy); the
  logo is uploaded as its own asset.
- Business Profile: light correction only (Google asks for no heavy filters or alterations); the plain `gbp-post`
  export is the default, the `gbp-card` only if the human asks.
- Never change the product: no recolouring, no added texture, no removing defects, no AI fill. Cropping out clutter
  is fine.
- Only the organisation's own photos. No faces of clients, no house numbers, nothing with a third-party
  photographer credit in its metadata.
- Keep originals; outputs are always new files.

## Tuning (human decision, then edit the project config, not the script)
`correction.vibrance` (default 0.15), `wb_strength` (0.8), `verticals_strength` (0.9), `verticals_max_deg` (13),
`sharpen`, `clarity` (0 = off; 0.3–0.5 gives local contrast to a flat photo); card layout in `card_formats` (margin,
band height, logo and text size as fractions).
A dull photo (median lightness ~50/100, whites below ~80) gets a per-photo override, e.g.
`{"stem": {"correction": {"levels_target_median": 0.6, "levels_clip_high": 99.0, "clarity": 0.5}, "vibrance": 0.3}}`;
on a test photo this lifted the median from 51 to 60 and the whites from 76 to 85. `--only` takes a file name or a
`folder__name` stem.
