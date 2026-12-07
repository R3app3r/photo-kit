# Changelog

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
