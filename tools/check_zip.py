#!/usr/bin/env python3
"""Check that nano-image-skill.zip and nano-image.zip match the nano-image/ skill folder.

  python3 tools/check_zip.py          check (exit 1 on any problem)
  python3 tools/check_zip.py --build  rebuild both zips from the folder, then check

nano-image.zip        the skill as a plugin: .claude-plugin/plugin.json and
                      skills/nano-image/... (plugin.json takes its name from SKILL.md,
                      and its description (500 characters at most), version and
                      other details from .claude-plugin/marketplace.json)
nano-image-skill.zip  the skill alone: nano-image/SKILL.md, nano-image/scripts/...
                      (for the claude.ai Skills upload)

Checks:
  - each zip holds exactly the expected files (the files in nano-image/ minus .env,
    caches and OS files, plus plugin.json for the plugin zip), with identical contents
  - SKILL.md has a frontmatter name matching the folder and a description
  - marketplace.json lists the plugin with the same name and points at nano-image/
  - no .env file and no Google API key-like strings are in either zip

Standard library only.
"""

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "nano-image"
ZIP_PATH = ROOT / "nano-image-skill.zip"
PLUGIN_ZIP_PATH = ROOT / "nano-image.zip"
MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"
PLUGIN_FIELDS = ("version", "author", "homepage", "repository", "license", "keywords")
MAX_PLUGIN_DESCRIPTION = 500  # the Claude apps refuse a plugin whose description is longer

EXCLUDED_NAMES = {".env", ".DS_Store"}
EXCLUDED_DIRS = {"__pycache__"}
KEY_PATTERN = re.compile(rb"AIza[0-9A-Za-z_-]{30,}")
FIXED_DATE = (2026, 1, 1, 0, 0, 0)  # stable timestamps so rebuilds are byte-identical


def skill_files():
    """Map of archive name -> bytes for every file that belongs in the zip."""
    files = {}
    for path in sorted(SKILL_DIR.rglob("*")):
        rel = path.relative_to(ROOT)
        if not path.is_file():
            continue
        if path.name in EXCLUDED_NAMES or path.suffix == ".pyc":
            continue
        if EXCLUDED_DIRS.intersection(rel.parts):
            continue
        files[rel.as_posix()] = path.read_bytes()
    return files


def skill_meta():
    """name and description from the SKILL.md frontmatter (one line each)."""
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    front = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not front:
        return {}
    meta = dict(line.split(":", 1) for line in front.group(1).splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in meta.items()}


def marketplace_entry():
    data = json.loads(MARKETPLACE.read_text(encoding="utf-8"))
    for plugin in data.get("plugins", []):
        if plugin.get("name") == SKILL_DIR.name:
            return plugin
    return None


def plugin_json():
    # The SKILL.md description is long (it tells Claude when to use the skill), so the
    # plugin uses the short description from marketplace.json.
    meta, entry = skill_meta(), marketplace_entry() or {}
    manifest = {"name": meta.get("name", ""), "description": entry.get("description", "")}
    manifest.update({k: entry[k] for k in PLUGIN_FIELDS if k in entry})
    return (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def plugin_files():
    """Map of archive name -> bytes for the plugin zip."""
    files = {".claude-plugin/plugin.json": plugin_json()}
    for name, data in skill_files().items():
        files[f"skills/{name}"] = data
    return files


def write_zip(path, files):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
    print(f"Built {path.name}")


def build():
    write_zip(ZIP_PATH, skill_files())
    write_zip(PLUGIN_ZIP_PATH, plugin_files())


def check_zip(path, expected, skill_prefix):
    problems = []
    if not path.is_file():
        return [f"{path.name} is missing"]

    with zipfile.ZipFile(path) as zf:
        bad = zf.testzip()
        if bad:
            problems.append(f"{path.name}: corrupt entry: {bad}")
        actual = {
            info.filename: zf.read(info)
            for info in zf.infolist()
            if not info.is_dir()
        }

    for name in actual:
        if Path(name).name == ".env":
            problems.append(f"{path.name} contains a .env file: {name}")
        if KEY_PATTERN.search(actual[name]):
            problems.append(f"{path.name}: key-like string (AIza...) found in {name}")
    for name in sorted(expected.keys() - actual.keys()):
        problems.append(f"{path.name}: missing {name}")
    for name in sorted(actual.keys() - expected.keys()):
        problems.append(f"{path.name}: unexpected entry {name}")
    for name in sorted(expected.keys() & actual.keys()):
        if expected[name] != actual[name]:
            problems.append(f"{path.name}: outdated {name}")

    skill_md = actual.get(f"{skill_prefix}SKILL.md", b"").decode("utf-8", "replace")
    if not re.match(r"---\n(.*?)\n---\n", skill_md, re.S):
        problems.append(f"{path.name}: SKILL.md has no YAML frontmatter")
    return problems


def check():
    problems = []
    meta = skill_meta()
    if meta.get("name") != SKILL_DIR.name:
        problems.append(f"SKILL.md name is '{meta.get('name', '')}', expected '{SKILL_DIR.name}'")
    if not meta.get("description"):
        problems.append("SKILL.md has no description")

    entry = marketplace_entry()
    if entry is None:
        problems.append(f"{MARKETPLACE.name} does not list a plugin named '{SKILL_DIR.name}'")
    elif f"./{SKILL_DIR.name}" not in entry.get("skills", []):
        problems.append(f"{MARKETPLACE.name}: skills should list ./{SKILL_DIR.name}")
    elif not entry.get("version"):
        problems.append(f"{MARKETPLACE.name}: the plugin has no version")
    elif not 0 < len(entry.get("description", "")) <= MAX_PLUGIN_DESCRIPTION:
        problems.append(f"{MARKETPLACE.name}: the plugin description must be 1 to "
                        f"{MAX_PLUGIN_DESCRIPTION} characters (now {len(entry.get('description', ''))})")

    problems += check_zip(ZIP_PATH, skill_files(), f"{SKILL_DIR.name}/")
    problems += check_zip(PLUGIN_ZIP_PATH, plugin_files(), f"skills/{SKILL_DIR.name}/")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--build", action="store_true", help="rebuild both zips first")
    args = parser.parse_args()
    if args.build:
        build()

    problems = check()
    if problems:
        print(f"The zips do not match {SKILL_DIR.name}/:")
        for p in problems:
            print(f"  - {p}")
        print("Fix: python3 tools/check_zip.py --build, then commit both zips")
        return 1
    n = len(skill_files())
    print(f"{ZIP_PATH.name} OK ({n} files), {PLUGIN_ZIP_PATH.name} OK ({n} files + plugin.json)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
