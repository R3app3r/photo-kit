#!/usr/bin/env python3
"""Check a skill folder's SKILL.md before it ships.

Usage:  python .github/scripts/validate_skill.py [SKILL_DIR] [--quiet]

Standard library only. Exit codes: 0 valid, 1 problems found, 2 usage error.

Checks
- The frontmatter is strict YAML in the small subset skills use: `key: value` lines, quoted or
  block (`>-`, `|`) scalars, and one level of nesting (metadata). A plain value may not contain
  ": " or " #", which YAML reads as a nested mapping or a comment.
- name and description are present; name is lowercase letters, digits and hyphens, at most
  64 characters, without "anthropic" or "claude"; description is at most 1024 characters
  and has no angle brackets.
- Only known keys: the Agent Skills keys, plus the Claude Code keys listed in CODE_KEYS (accepted,
  reported as a note because claude.ai uploads drop them).
- SKILL.md is at most 500 lines.
- Relative Markdown links, and backticked paths under scripts/, references/, examples/ or assets/,
  in SKILL.md and references/*.md point at files that exist.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Dict, List, Tuple

SPEC_KEYS = ("name", "description", "license", "allowed-tools", "metadata", "compatibility")
CODE_KEYS = ("model", "disable-model-invocation", "user-invocable", "argument-hint")
MAX_NAME, MAX_DESC, MAX_LINES = 64, 1024, 500
NAME_RX = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
PLAIN_START = set("[]{}&*!|>'\"%@`,?:-#")


def parse_scalar(raw: str, lineno: int, errors: List[str]) -> str:
    v = raw.strip()
    if v[:1] in "\"'":
        q = v[0]
        if len(v) < 2 or not v.endswith(q):
            errors.append("line %d: unterminated %s-quoted value" % (lineno, "double" if q == '"' else "single"))
            return v.strip(q)
        inner = v[1:-1]
        if q == "'":
            if re.search(r"(?<!')'(?!')", inner):
                errors.append("line %d: a single quote inside a single-quoted value must be doubled ('')" % lineno)
            return inner.replace("''", "'")
        if re.search(r'(?<!\\)"', inner):
            errors.append('line %d: an unescaped " inside a double-quoted value' % lineno)
        return inner.replace('\\"', '"')
    if v[:1] in PLAIN_START and v not in ("-",):
        errors.append("line %d: a plain value cannot start with %r; quote it" % (lineno, v[0]))
    if ": " in v or v.endswith(":"):
        errors.append("line %d: plain value contains ': ' (YAML reads it as a mapping); quote the value or use >-" % lineno)
    if " #" in v:
        errors.append("line %d: plain value contains ' #' (YAML reads the rest as a comment); quote the value" % lineno)
    return v


def parse_frontmatter(lines: List[str], errors: List[str]) -> Dict[str, object]:
    """Parse the lines between the --- markers (line numbers are 1-based in the file)."""
    data: Dict[str, object] = {}
    i = 0
    while i < len(lines):
        ln, no = lines[i], i + 2
        if not ln.strip() or ln.lstrip().startswith("#"):
            i += 1
            continue
        m = re.match(r"([A-Za-z][\w-]*):(?:\s+(.*))?$", ln)
        if not m or ln[0].isspace():
            errors.append("line %d: expected 'key: value' at the start of the line" % no)
            i += 1
            continue
        key, val = m.group(1), (m.group(2) or "").rstrip()
        if key in data:
            errors.append("line %d: duplicate key %r" % (no, key))
        i += 1
        if re.fullmatch(r"[>|][+-]?", val):
            block = []
            while i < len(lines) and (not lines[i].strip() or lines[i][:1].isspace()):
                block.append(lines[i].strip())
                i += 1
            joiner = " " if val[0] == ">" else "\n"
            data[key] = joiner.join(b for b in block if b).strip()
        elif val == "":
            sub: Dict[str, str] = {}
            items: List[str] = []
            while i < len(lines) and (not lines[i].strip() or lines[i][:1].isspace()):
                s, sno = lines[i].strip(), i + 2
                i += 1
                if not s or s.startswith("#"):
                    continue
                if s.startswith("- "):
                    items.append(parse_scalar(s[2:], sno, errors))
                    continue
                sm = re.match(r"([A-Za-z][\w.-]*):\s+(.*)$", s)
                if not sm:
                    errors.append("line %d: expected an indented 'key: value' or '- item'" % sno)
                    continue
                sub[sm.group(1)] = parse_scalar(sm.group(2), sno, errors)
            data[key] = items if items and not sub else sub
        else:
            data[key] = parse_scalar(val, no, errors)
    return data


def check_paths(skill_dir: str, rel: str, text: str, errors: List[str]) -> None:
    base = os.path.dirname(os.path.join(skill_dir, rel))
    for m in re.finditer(r"\]\(([^)\s]+)\)", text):
        target = m.group(1).split("#")[0]
        if not target or re.match(r"[a-z][\w+.-]*:", target, re.I):
            continue
        if not os.path.exists(os.path.normpath(os.path.join(base, target))):
            errors.append("%s: link target not found: %s" % (rel, m.group(1)))
    for m in re.finditer(r"`((?:scripts|references|examples|assets)/[\w./-]+)`", text):
        target = m.group(1)
        if "*" in target or "<" in target:
            continue
        if not os.path.exists(os.path.join(skill_dir, target)):
            errors.append("%s: path not found: %s" % (rel, target))


def validate(skill_dir: str) -> Tuple[List[str], List[str]]:
    """Return (errors, notes) for the skill folder."""
    errors: List[str] = []
    notes: List[str] = []
    path = os.path.join(skill_dir, "SKILL.md")
    if not os.path.isfile(path):
        return ["SKILL.md not found in %s" % skill_dir], notes
    with open(path, encoding="utf-8") as fh:
        text = fh.read().replace("\r\n", "\n")
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return ["SKILL.md must start with a '---' frontmatter line"], notes
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return ["frontmatter has no closing '---' line"], notes
    fm = parse_frontmatter(lines[1:end], errors)

    for key in fm:
        if key in CODE_KEYS:
            notes.append("key %r is a Claude Code key; claude.ai uploads drop it" % key)
        elif key not in SPEC_KEYS:
            errors.append("unknown frontmatter key %r (allowed: %s, %s)" % (key, ", ".join(SPEC_KEYS), ", ".join(CODE_KEYS)))
    name, desc = fm.get("name"), fm.get("description")
    if not isinstance(name, str) or not name:
        errors.append("name is missing")
    else:
        if not NAME_RX.fullmatch(name) or len(name) > MAX_NAME:
            errors.append("name %r must be lowercase letters, digits and single hyphens, at most %d characters" % (name, MAX_NAME))
        if re.search(r"anthropic|claude", name):
            errors.append("name %r may not contain 'anthropic' or 'claude'" % name)
        folder = os.path.basename(os.path.abspath(skill_dir))
        if folder != name:
            notes.append("folder %r differs from name %r; install the skill into a folder named %s" % (folder, name, name))
    if not isinstance(desc, str) or not desc:
        errors.append("description is missing")
    else:
        if len(desc) > MAX_DESC:
            errors.append("description is %d characters (max %d)" % (len(desc), MAX_DESC))
        if "<" in desc or ">" in desc:
            errors.append("description may not contain angle brackets")
    if "metadata" in fm and not isinstance(fm["metadata"], dict):
        errors.append("metadata must be a mapping of key: value pairs")
    if len(lines) > MAX_LINES:
        errors.append("SKILL.md has %d lines (max %d); move detail into references/" % (len(lines), MAX_LINES))

    check_paths(skill_dir, "SKILL.md", text, errors)
    ref_dir = os.path.join(skill_dir, "references")
    if os.path.isdir(ref_dir):
        for fn in sorted(os.listdir(ref_dir)):
            if fn.endswith(".md"):
                with open(os.path.join(ref_dir, fn), encoding="utf-8") as fh:
                    check_paths(skill_dir, "references/" + fn, fh.read(), errors)
    return errors, notes


def main(argv: List[str]) -> int:
    args = [a for a in argv if not a.startswith("-")]
    quiet = "--quiet" in argv
    if any(a.startswith("-") and a != "--quiet" for a in argv) or len(args) > 1:
        sys.stderr.write(__doc__.split("\n\n")[1] + "\n")
        return 2
    skill_dir = args[0] if args else "."
    if not os.path.isdir(skill_dir):
        sys.stderr.write("error: not a folder: %s\n" % skill_dir)
        return 2
    errors, notes = validate(skill_dir)
    for e in errors:
        print("error: " + e)
    if not quiet:
        for n in notes:
            print("note: " + n)
    if not errors and not quiet:
        print("ok: SKILL.md is valid")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
