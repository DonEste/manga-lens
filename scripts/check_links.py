"""Checks that relative links and images in the repository's Markdown files point to files that exist.

    python scripts/check_links.py

External links (http, https, mailto) and in-page anchors are not checked. Exits with 1 and lists the broken links.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)


def markdown_files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [ROOT / p for p in out.splitlines()]
    except (OSError, subprocess.CalledProcessError):
        return [p for p in ROOT.rglob("*.md") if ".venv" not in p.parts and "node_modules" not in p.parts]


def broken_links(path: Path) -> list[str]:
    text = CODE.sub("", path.read_text(encoding="utf-8"))
    bad = []
    for target in LINK.findall(text):
        if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE) or target.startswith("#"):
            continue
        file_part = unquote(target.split("#", 1)[0])
        if file_part and not (path.parent / file_part).exists():
            bad.append(target)
    return bad


def main() -> int:
    failures = 0
    for md in markdown_files():
        for target in broken_links(md):
            print(f"{md.relative_to(ROOT)}: broken link {target}")
            failures += 1
    print(f"{failures} broken link(s)" if failures else "all relative links resolve")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
