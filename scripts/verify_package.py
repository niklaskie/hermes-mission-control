#!/usr/bin/env python3
"""Validate the standalone Mission Control package without network access."""

from __future__ import annotations

import json
import py_compile
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ID = "mission-control"
ALLOWED_IMPORTS = {"@hermes/plugin-sdk", "react", "react/jsx-runtime"}
SKIP_PARTS = {
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".venv", "venv", "node_modules", "dist", "build", ".next",
}
BINARY_SUFFIXES = {
    ".db", ".gif", ".gz", ".ico", ".jpeg", ".jpg", ".mov", ".mp4",
    ".otf", ".pdf", ".png", ".pyc", ".sqlite", ".tar", ".ttf", ".webp",
    ".woff", ".woff2", ".zip",
}
FORBIDDEN_FILES = {"agents.md", "claude.md", "next_phase.md"}
FORBIDDEN_DIRS = {"logs", "sessions", "runtime", "runtime-state", "uploads", "review-packages", "tmp", "temp"}


def fail(message: str) -> None:
    raise AssertionError(message)


def text_files(root: Path = ROOT):
    for path in root.rglob("*"):
        if not path.is_file() or any(part in SKIP_PARTS for part in path.parts):
            continue
        if path.suffix.lower() in BINARY_SUFFIXES:
            continue
        with path.open("rb") as handle:
            if b"\0" in handle.read(8192):
                continue
        yield path


def check_identity(root: Path = ROOT) -> None:
    manifest = json.loads((root / "dashboard" / "manifest.json").read_text())
    yaml_text = (root / "plugin.yaml").read_text()
    match = re.search(r"^name:\s*([^\s#]+)", yaml_text, re.MULTILINE)
    if not match or match.group(1) != PLUGIN_ID:
        fail("plugin.yaml name must be mission-control")
    if manifest.get("name") != PLUGIN_ID:
        fail("dashboard manifest name must be mission-control")
    api = manifest.get("api")
    if not isinstance(api, str) or not (root / "dashboard" / api).is_file():
        fail("dashboard manifest api must point to an existing file")


def check_desktop_imports(root: Path = ROOT) -> None:
    source = (root / "desktop" / "plugin.js").read_text()
    match = re.search(r"const ID = ['\"]([^'\"]+)['\"]", source)
    if not match or match.group(1) != PLUGIN_ID:
        fail("desktop plugin ID must be mission-control")
    imports = set(re.findall(r"from\s+['\"]([^'\"]+)['\"]", source))
    unexpected = imports - ALLOWED_IMPORTS
    if unexpected:
        fail(f"desktop plugin imports are not allowed: {sorted(unexpected)}")


def check_python(root: Path = ROOT) -> None:
    for path in root.rglob("*.py"):
        if any(part in SKIP_PARTS for part in path.parts):
            continue
        py_compile.compile(str(path), doraise=True)


def check_public_tree(root: Path = ROOT) -> None:
    prefixes = [
        "sk" + "-",
        "lin" + "_api_",
        "ntn" + "_",
        "ghp" + "_",
        "github" + "_pat_",
        "xoxb" + "-",
        "xoxp" + "-",
        "AK" + "IA",
        "AI" + "za",
    ]
    prefix_patterns = [re.compile(r"(?<![A-Za-z0-9])" + re.escape(prefix), re.IGNORECASE) for prefix in prefixes]
    private_markers = [
        "/Users/" + "mero/",
        "/Users/" + "macbook/",
        "ni" + "klas.env",
        "ki" + "etaibl",
        "buzz." + "immoautomation.com",
    ]
    private_domains = re.compile(r"https?://[^\s/]+(?:\.local|\.internal)(?:[/:]|$)", re.IGNORECASE)
    private_ipv4 = re.compile(r"https?://(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})(?:[/:]|$)")
    absolute_home = re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+/", re.IGNORECASE)
    private_key_header = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
    long_hex = re.compile(r"(?<![0-9a-f])[0-9a-f]{48,}(?![0-9a-f])", re.IGNORECASE)
    names: dict[str, list[Path]] = defaultdict(list)
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if any(part in SKIP_PARTS for part in relative.parts):
            continue
        casefolded = str(relative).casefold()
        names[casefolded].append(relative)
        lowered_parts = {part.casefold() for part in relative.parts}
        if path.name.casefold() in FORBIDDEN_FILES or path.name.casefold().startswith(".env"):
            fail(f"forbidden public filename: {relative}")
        if lowered_parts & FORBIDDEN_DIRS:
            fail(f"forbidden public directory: {relative}")
        if path.is_symlink():
            fail(f"symbolic links are not allowed in the public snapshot: {relative}")
    collisions = [items for items in names.values() if len(items) > 1]
    if collisions:
        fail(f"case-insensitive path collision: {collisions[0]}")
    for path in text_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(pattern.search(text) for pattern in prefix_patterns):
            fail(f"known secret prefix found in {path.relative_to(root)}")
        if any(marker.casefold() in text.casefold() for marker in private_markers):
            fail(f"personal or setup-specific marker found in {path.relative_to(root)}")
        if absolute_home.search(text):
            fail(f"absolute user home path found in {path.relative_to(root)}")
        if private_domains.search(text) or private_ipv4.search(text):
            fail(f"private host or domain found in {path.relative_to(root)}")
        if private_key_header.search(text):
            fail(f"private key material found in {path.relative_to(root)}")
        if long_hex.search(text):
            fail(f"long identifier-like hex value found in {path.relative_to(root)}")


def main() -> int:
    checks = [check_identity, check_desktop_imports, check_python, check_public_tree]
    for check in checks:
        check()
        print(f"PASS {check.__name__}")
    print(f"PASS package ({len(list(text_files()))} text files checked)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        raise SystemExit(1)
