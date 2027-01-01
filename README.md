# photo-kit

Turns a folder of real photos into ready-to-use images for ads, social posts and websites.

- **One command, every size:** Google Ads, Google Business Profile and LinkedIn, or website images in AVIF and WebP.
- **Better photos, still your photos:** it straightens leaning walls and corrects colour and light. Nothing is generated or retouched by AI, and hidden data such as location is removed.
- **[Try it in your browser](https://r3app3r.github.io/photo-kit/):** nothing to install, and the photos stay on your computer.

![A cathedral before and after: the leaning facade is straight, the colours are cooler and clearer](examples/cathedral.jpg)

Everything here was done by the script. [See all three example photos](examples/before_after.jpg).

## Installation

You need Python 3.10 or newer. As a Claude skill:

```bash
git clone https://github.com/R3app3r/photo-kit ~/.claude/skills/photo-kit
pip install -r ~/.claude/skills/photo-kit/requirements.txt
pip install pillow-heif   # optional: reads iPhone HEIC photos
```

Then open a new session and ask: "Use photo-kit to prepare the photos in ./shoot for Google Ads and LinkedIn." The script does the work and the model only reads short reports, so a small model is enough.

It is also a Claude Code plugin: `/plugin marketplace add R3app3r/photo-kit`, then `/plugin install photo-kit@photo-kit`. You still need the packages from `requirements.txt`.

## Use it without Claude

```bash
cd ~/.claude/skills/photo-kit/scripts
python photo_kit.py doctor                               # is everything installed?
python photo_kit.py process ~/shoot ~/shoot-out          # ad and social sizes
python photo_kit.py process ~/shoot ~/shoot-out --profile web   # website images
python photo_kit.py verify ~/shoot-out                   # no hidden data left?
```

You get one folder per photo and a before/after sheet to check. If a photo needs something else, such as another crop, you write one line for it and run only that photo again.

With your logo, font and colours in a small file (`--config my-brand.json`), it also makes cards with a headline for LinkedIn and Business Profile. Everything else, including all settings: [GUIDE.md](GUIDE.md).

## Good to know

- Start from the original files. Copies from chat apps are often too small, and the report says so.
- Look at the results before you publish them. This is an everyday helper, not a replacement for a retoucher.
- Do not publish `report.json`: it says where the photos are on your computer.
- The browser version is about three times slower, downloads about 22 MB on the first visit and cannot make AVIF files.

## Working over SSH

It runs without a screen, and `--json` works with every command. Copy the sheets to your own computer first, then the rest:

```bash
scp -r me@server:shoot-out/_review .
scp -r me@server:shoot-out .
```

Changes: [CHANGELOG.md](CHANGELOG.md).

## Author

Marton Rozsas, marton.rozsas@gmail.com. Feedback and issue reports are welcome.

## License

MIT, see [LICENSE](LICENSE).
