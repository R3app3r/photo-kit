# photo-kit

Deterministic batch photo pipeline for marketing assets. One command produces platform-sized, metadata-free images, a review sheet, and optional branded cards. The model only reads reports and writes small JSON overrides.

> [!TIP]
> **Built to be cheap to run, for everyday use.**
>
> All pixel work is done by a plain Python script, not by the model. Claude only runs commands, reads short text reports and writes small JSON files, so the skill runs well on a small, inexpensive model (`haiku`) and uses few tokens: no images are generated, and review sheets are read once, after the text reports.
>
> It is a practical everyday helper for small businesses and personal projects, not a replacement for professional photo-editing software or a retoucher. Always check the results before you publish them.

## In the browser
[r3app3r.github.io/photo-kit](https://r3app3r.github.io/photo-kit/) runs the same script inside the page (through [Pyodide](https://pyodide.org/)), so nothing needs installing and the photos are not uploaded anywhere. Choose photos, review each one (click for a crop point, drag a box, change a setting, rerun it), add branded cards, and download a zip with the same folders as the command-line output plus the `overrides.json` you made, ready for a rerun with the script.

Compared with the command-line version: no AVIF website images (the browser's Pillow has no AVIF encoder), about three times slower (around 12 s per photo), about 22 MB to download on the first visit, and a straightened photo can come out a fraction of a degree different, because OpenCV finds slightly different lines in WebAssembly. The other exports match the command-line ones to within rounding. More in [GUIDE.md](GUIDE.md#14-browser-version).

## Main description
A Claude skill that wraps a deterministic Python script (`photo_kit.py`) for preparing real project photos for Google Ads, Google Business Profile, LinkedIn and websites. It handles colour correction, straightening of converging verticals, export to multiple platform sizes, website image sets (AVIF and WebP in several widths, with `srcset` strings and a byte budget), metadata stripping, before/after review sheets, and optional branded post cards. All pixel decisions stay in the script; the model only reviews text reports and writes small JSON overrides.

## Example
The review sheet `process` writes for three photos (two street photos at 2000×1500, a painted miniature at 1400×1200), with the settings in [examples/project-config.json](examples/project-config.json):

![Before/after review sheet for three photos](examples/before_after.jpg)

- **Cathedral:** a low, wide shot with converging verticals. The facade is straightened (mean lean 5.1° → 0.2°), the warm cast is removed and the stone gets its contrast back.
- **Miniature:** the green tint of the backdrop is removed and the background brightened. Nothing is straightened, because a figure has no long vertical edges. At 1400 px wide the photo is too small for the LinkedIn portrait size, so that export is flagged `UPSCALED`.
- **Square:** the first run skipped the straightening (`0 vertical lines found`): the ornament breaks every edge into short pieces. This is what the review step is for: one line in [examples/overrides.json](examples/overrides.json) (`{"square": {"correction": {"verticals_min_line": 0.08}}}`) and a rerun with `--only square` straightens it (5.6° → 2.3°). The sheet shows the rerun.

The notes under each pair are the decisions written to `report.json`. [examples/cards.json](examples/cards.json) shows the card input used for the same run.

## Use cases
- Preparing Google Ads image assets (1.91:1, 1:1, 4:5) from real job photos.
- Creating Google Business Profile post images (4:3) with light correction.
- Generating LinkedIn feed images and branded cards with logo, brand colours, and approved headlines.
- Website images: each photo in 480 to 1600 px widths as AVIF and WebP with a JPEG fallback, plus ready `srcset` strings in `web-manifest.json`, checked against a byte budget.
- Straightening phone photos of rooms and furniture in bulk.
- Cleaning compressed or re-saved JPEGs before publishing.
- Ranking a photo library by sharpness and resolution so the best candidates surface first.
- Keeping the subject at the same edge in every size, or cutting clutter out of all of them, with one `region` box per photo.
- Reusing the same pipeline for any brand by supplying a project-specific config.

## Best practices
- Always start from original files, not chat-app copies.
- Review `report.json` and the before/after sheets before looking at individual images.
- Use `--only` for reruns so other photos stay untouched.
- Keep brand assets (logo, fonts, colours) in a project-specific config that deep-merges with `config.default.json`.
- Run `verify` and do a final human audit before any upload.
- Never publish `report.json`: it records where the source photos are on your computer. The images themselves are clean.
- Prefer the skill on a smaller model (`haiku`); the script does the pixel work.
- Never change the product itself (no recolouring, no AI fill, no defect removal). Cropping clutter is fine.
- Card headlines must come only from approved copy.

## Installation
Clone into your Claude skills folder and install the dependencies (Python 3.10+; AVIF output needs Pillow 11.2+, which current wheels include):

```bash
git clone https://github.com/R3app3r/photo-kit ~/.claude/skills/photo-kit
pip install -r ~/.claude/skills/photo-kit/requirements.txt
pip install pillow-heif   # optional: read HEIC photos (iPhone originals)
```

The skill is picked up when the next Claude Code session starts. Everything it needs is in this folder; no network access or API keys are used.

Or install it as a Claude Code plugin (the repository is a one-plugin marketplace), then the same dependencies:

```bash
claude plugin marketplace add R3app3r/photo-kit
claude plugin install photo-kit@photo-kit
pip install "pillow>=13.0.0" numpy opencv-python-headless fonttools "brotli>=1.2.1"   # Python 3.10: "pillow>=12.3.0"
```

Inside Claude Code the same is `/plugin marketplace add R3app3r/photo-kit`, then `/plugin install photo-kit@photo-kit`.

## Quick start
In Claude Code, ask for example: *"Use photo-kit to prepare the photos in ./shoot for Google Ads and LinkedIn."*  
Or run the script yourself:

```bash
python ~/.claude/skills/photo-kit/scripts/photo_kit.py doctor                        # check the setup first
python ~/.claude/skills/photo-kit/scripts/photo_kit.py process ./shoot ./shoot-out
python ~/.claude/skills/photo-kit/scripts/photo_kit.py process ./shoot ./shoot-out --profile web   # website images
python ~/.claude/skills/photo-kit/scripts/photo_kit.py verify ./shoot-out
```

Add `--config my-brand.json` (logo, fonts, colours, url) for branded cards. [GUIDE.md](GUIDE.md) is the full reference: commands, config keys, overrides and card format.

Tests: `python -m unittest discover -s tests` (synthetic images, about 30 s; CI runs them on Python 3.10 to 3.14, Linux and Windows). Changes are listed in [CHANGELOG.md](CHANGELOG.md). Trigger evals for the skill description: [evals/README.md](evals/README.md).

## Working over SSH
Everything runs without a screen. The results are in the output folder you name; look at the small review sheets first and copy the rest when they are right. Run the `scp` lines on your own computer:

```bash
python ~/.claude/skills/photo-kit/scripts/photo_kit.py process ./shoot ./shoot-out --json   # one JSON summary instead of progress lines
scp -r me@server:project/shoot-out/_review .    # before/after sheets
scp -r me@server:project/shoot-out .            # everything
```

`--json` works with every command, and the exit codes (0 ok, 1 problems found, 2 bad input) tell a script how it went.

## Author
Marton Rozsas · marton.rozsas@gmail.com  
Feedback and issue reports are welcome.

## License
MIT, see [LICENSE](LICENSE). Provided as is, without warranty.
