# Changelog

## 1.5.0

- Browser version: the crop point and the crop box can be set with number fields (arrow keys change them), not only with the mouse, and the keyboard focus stays on the photo after a rerun. The settings field has a label.
- SKILL.md is about a quarter shorter, so a run by an agent costs fewer tokens: the review table lists only what needs action, and ranking and tuning moved to GUIDE.md sections 15 and 16.
- README: working over SSH.

## 1.4.1

- Fixed: the browser version left photos in Display P3 (iPhones), Adobe RGB and other wide-gamut profiles unconverted, so their colours came out dull: Pillow has no colour management there, and the script skipped the step without a word. It now converts matrix profiles itself when LittleCMS is missing, within 1 level of 255 of the command line. Results of the command line are unchanged.
- A photo whose colour profile cannot be used (CMYK, damaged) gets a warning that its colours may be off; it used to pass silently.
- Security: a file is only opened as JPEG, PNG, WebP, TIFF or HEIC, whatever its name says. An EPS file renamed to `photo.jpg` used to be handed to Ghostscript when that is installed; it is now skipped with a warning. `requirements.txt` now asks for Pillow 13.0.0 (12.3.0 on Python 3.10, which gets no later release) and Brotli 1.2.1, which fix security holes in reading damaged or hostile files: run `pip install -U -r requirements.txt`. The browser version gets them when Pyodide ships them.

## 1.4.0

- Browser version in `web/`, published at https://r3app3r.github.io/photo-kit/: the same `photo_kit.py` runs in the page through Pyodide, so photos stay on the computer and nothing needs installing. Process, review each photo (click for a crop point, drag a box, change a setting and rerun it), make cards with an uploaded logo and font, run `verify`, and download everything as a zip in the command-line layout with the `overrides.json` used. No AVIF there: Pyodide's Pillow has no AVIF encoder.
- Review sheets are built from small copies made as each photo finishes, so a long batch no longer keeps every photo at full size until the end. The sheets are byte for byte the same.
- The note for a skipped AVIF says the Pillow build has no AVIF encoder.
- GitHub Pages workflow that publishes `web/` with the script and the defaults.
- Fixed: card text without `brand.font` drew every accented letter (á, ő, č ...) as a box, because Pillow's own font has ASCII only. Cards now fall back to a system font (Noto Sans, DejaVu Sans, Liberation Sans, Arial or Segoe UI; Noto Sans in the browser), and `cards` and `doctor` warn about any letter no font has.
- Fixed: an empty or missing input folder, a folder of HEIC files only, or an `--only` that matches nothing ended in a traceback with exit 1; they now stop with a message and exit 2, as documented.
- Fixed: an output folder inside the input folder is refused (the next run would have processed its own exports).
- Fixed: straightening kept crops that bought almost nothing (a curved stair lost 19 % of its width for 0.2°). A mean lean under `verticals_min_gain` (0.5°) is left alone, a correction must remove at least that and `verticals_min_gain_share` (30 %) of the lean, and the crop limit is the `verticals_max_crop` key. A result with no lines left to check is reverted.
- Fixed: typos in the config or overrides were ignored silently, and a wrong type (`"rotate": "abc"`) crashed. Unknown keys and photos now warn with the nearest known name; wrong types exit 2. Unreadable overrides and cards files exit 2 too.
- Fixed: `--only` and overrides now accept a photo's file name with or without its extension as well as its report name, so `WA_13.52.03.jpeg` matches as `WA_13.52.03`; a name that matches nothing stops with the list of names.
- Fixed: one empty, truncated or non-image file ended the whole batch with a traceback. It is now skipped with a warning (listed under `unreadable` in the `--json` summary) and its exports from an earlier run are kept; a run in which no photo can be read exits 2.
- HEIC and HEIF photos are read when pillow-heif is installed (optional, also in the browser); without it they are skipped with a warning instead of silently.

## 1.3.1

- Fixed: `doctor` crashed when `brand.font` lists several files (font subsets such as `latin` and `latin-ext`); each file is now checked.
- SKILL.md: a `skipped (N lines)` result on a facade or furniture whose edges clearly lean is worth a `verticals_min_line` override, as in the README example.

## 1.3.0

- `doctor`: Python and library versions, AVIF and WebP support, brand files and the age of the platform sizes. Problems exit 1; warnings (no AVIF, a missing brand file, sizes checked more than 6 months ago) do not.
- `platforms_checked` in the config: the month the platform sizes were last compared with the upload screens (2026-10 for the defaults).
- `--json` on every command prints one JSON summary instead of the progress lines. Exit codes are the same everywhere: 0 ok, 1 problems found (`verify` findings, `cards` with a missing master, `doctor` problems), 2 bad arguments, config or overrides (an unreadable config used to end in a traceback).
- Trigger evals for the skill description (`evals/`, run with `.github/scripts/trigger_eval.py`; not part of CI because it calls the model).
- New example in the README: three photos (two buildings, one miniature), with a per-photo `correction` override for a facade whose edges are too broken up to be found at the default line length.

## 1.2.0

- Website images: `process --profile web` writes each photo in several widths (default 480, 800, 1200, 1600; never upscaled) as AVIF and WebP plus one fallback JPEG, into `<stem>/web/`, and `web-manifest.json` with `srcset` strings per format, `src`, `sizes`, `width`, `height` and every file's bytes. Config group `web` (widths, formats, fallback, quality, ratio, sizes, url_prefix, max_bytes); per-photo `web_ratio` override. `--profile platforms,web` runs both; a run of one profile keeps the other's files.
- `verify` also scans WebP and AVIF files, and checks web files against the manifest: present, the stated pixel size, within the byte budget.
- Fixed: a pure tilt (parallel verticals leaning one way) was sheared the wrong way, so the self-check always reverted it and the photo stayed tilted. It is now corrected in both directions.
- `--version`.
- Tests on synthetic images (keystone, tilt, colour cast, noise, crops, platform sizes, metadata removal, determinism, overrides and reruns, cards, the web profile). CI runs them on Python 3.10 to 3.14 (Ubuntu) and 3.10 and 3.13 (Windows).
- Packaging: Claude Code plugin (`.claude-plugin/plugin.json` and a one-plugin `marketplace.json`). One version in `SKILL.md`, the script, the manifests and this file, checked in CI; a `vX.Y.Z` tag publishes a GitHub release with that version's notes. CI actions pinned to commit SHAs, read-only permissions, Dependabot for actions and pip.

## 1.1.0

- `region` crops for every size, a review-signal table in `SKILL.md`, a fuller guide.

## 1.0.0

- First public version, with a before/after example.
