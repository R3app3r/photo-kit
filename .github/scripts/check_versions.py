#!/usr/bin/env python3
"""Check that every place a repository states its version agrees, and match a release tag.

A version drifts when one file is bumped and the others are forgotten. This script reads all
of them and fails when they disagree:

  - SKILL.md frontmatter `metadata.version`
  - `__version__ = "..."` in scripts/*.py
  - .claude-plugin/plugin.json `version`, .claude-plugin/marketplace.json `metadata.version`
    and the `version` of any plugin entry whose source is "./"
  - the first `## X.Y.Z` heading of CHANGELOG.md

Usage:  python .github/scripts/check_versions.py [REPO_DIR] [--tag vX.Y.Z] [--print] [--notes]
  --tag     also require the tag to be "v" + the version (a release workflow passes $GITHUB_REF_NAME)
  --print   print the version only
  --notes   print the CHANGELOG.md section of that version (release notes)
Exit codes: 0 consistent, 1 mismatch or not X.Y.Z, 2 no version found or bad arguments.
Standard library only; the same file is used in every repository.
"""
import argparse
import json
import re
import sys
from pathlib import Path

SEMVER = re.compile(r"\d+\.\d+\.\d+")


def skill_version(root):
    path = root / "SKILL.md"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return []
    block = re.search(r"^metadata:\s*\n((?:[ \t]+.*\n?)+)", m.group(1) + "\n", re.M)
    found = re.search(r"^[ \t]+version:\s*[\"']?([^\"'\n]+?)[\"']?\s*$", block.group(1), re.M) if block else None
    return [("SKILL.md metadata.version", found.group(1))] if found else []


def script_versions(root):
    out = []
    for path in sorted((root / "scripts").glob("*.py")):
        m = re.search(r"^__version__\s*=\s*[\"']([^\"']+)[\"']", path.read_text(encoding="utf-8"), re.M)
        if m:
            out.append((f"scripts/{path.name} __version__", m.group(1)))
    return out


def manifest_versions(root):
    out = []
    plugin = root / ".claude-plugin" / "plugin.json"
    if plugin.is_file():
        data = json.loads(plugin.read_text(encoding="utf-8"))
        if "version" in data:
            out.append((".claude-plugin/plugin.json version", str(data["version"])))
    market = root / ".claude-plugin" / "marketplace.json"
    if market.is_file():
        data = json.loads(market.read_text(encoding="utf-8"))
        if "version" in data.get("metadata", {}):
            out.append((".claude-plugin/marketplace.json metadata.version", str(data["metadata"]["version"])))
        for entry in data.get("plugins", []):
            if entry.get("source") in ("./", ".") and "version" in entry:
                out.append((f".claude-plugin/marketplace.json plugins[{entry.get('name')}].version",
                            str(entry["version"])))
    return out


def changelog(root):
    path = root / "CHANGELOG.md"
    if not path.is_file():
        return None, {}
    sections, current = {}, None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^##\s+v?(\S+)", line)
        if m:
            current = m.group(1)
            sections[current] = []
        elif current:
            sections[current].append(line)
    first = next(iter(sections), None)
    return first, {k: "\n".join(v).strip() + "\n" for k, v in sections.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root", nargs="?", default=".", help="repository folder (default: .)")
    ap.add_argument("--tag", help="release tag that must equal v<version>")
    ap.add_argument("--print", action="store_true", dest="print_only", help="print the version only")
    ap.add_argument("--notes", action="store_true", help="print the CHANGELOG.md section of the version")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    root = Path(args.root)
    found = skill_version(root) + script_versions(root) + manifest_versions(root)
    first, sections = changelog(root)
    if first:
        found.append(("CHANGELOG.md first heading", first))
    if not found:
        print(f"error: no version found in {root.resolve()}", file=sys.stderr)
        return 2
    versions = {v for _, v in found}
    problems = []
    if len(versions) > 1:
        problems.append("versions disagree")
    problems += [f"'{v}' is not X.Y.Z" for v in sorted(versions) if not SEMVER.fullmatch(v)]
    version = found[0][1]
    if args.tag and args.tag != f"v{version}":
        problems.append(f"tag '{args.tag}' is not 'v{version}'")
    if problems:
        for where, value in found:
            print(f"  {value:10} {where}", file=sys.stderr)
        print("error: " + "; ".join(problems), file=sys.stderr)
        return 1
    if args.notes:
        sys.stdout.write(sections.get(version) or f"Version {version}.\n")
    elif args.print_only:
        print(version)
    else:
        print(f"ok: version {version} in {len(found)} places" + (f", tag {args.tag}" if args.tag else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
