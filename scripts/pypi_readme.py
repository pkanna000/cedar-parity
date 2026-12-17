"""Point README.md's relative links at one release on GitHub, for the PyPI project page.

PyPI shows README.md as the project description, but it resolves relative links against
pypi.org, where they break. The release workflow runs this in its own checkout, before it builds:

    python scripts/pypi_readme.py v0.4.3

Files then open at github.com/<repo>/blob/<tag>/..., folders at .../tree/<tag>/..., images come
from raw.githubusercontent.com, and in-page anchors go to the README on GitHub. Links inside
fenced code blocks are left alone. If any link points at a path that does not exist, it stops
with an error and changes nothing. The README in the repository itself keeps its relative links.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = "pkanna000/cedar-parity"
ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)\)")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
TAG = re.compile(r"v[0-9][0-9A-Za-z.+-]*")


def absolute(target: str, tag: str, image: bool, root: Path = ROOT) -> str:
    """The URL a relative README link should have on PyPI, pinned to ``tag``."""
    if SCHEME.match(target):  # already absolute: https:, http:, mailto:
        return target
    path, hashmark, anchor = target.partition("#")
    if not path:  # a section of the README itself
        return f"https://github.com/{REPO}/blob/{tag}/README.md#{anchor}"
    path = path.removeprefix("./")
    if not (root / path).exists():
        raise FileNotFoundError(f"README.md links to {target}, which does not exist in the repository")
    if image:
        return f"https://raw.githubusercontent.com/{REPO}/{tag}/{path}"
    if (root / path).is_dir():  # GitHub answers 400 to a folder URL that ends in "/"
        return f"https://github.com/{REPO}/tree/{tag}/{path.rstrip('/')}{hashmark}{anchor}"
    return f"https://github.com/{REPO}/blob/{tag}/{path}{hashmark}{anchor}"


def rewrite(text: str, tag: str, root: Path = ROOT) -> str:
    """``text`` with every relative link outside fenced code blocks made absolute."""
    out, fenced = [], False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            line = LINK.sub(lambda m: f"{m[1]}[{m[2]}]({absolute(m[3], tag, bool(m[1]), root)})", line)
        out.append(line)
    return "".join(out)


def main(argv: list[str]) -> None:
    if len(argv) != 2 or not TAG.fullmatch(argv[1]):
        sys.exit("usage: python scripts/pypi_readme.py <release tag, such as v0.4.3>")
    readme = ROOT / "README.md"
    readme.write_text(rewrite(readme.read_text(encoding="utf-8"), argv[1]), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv)
