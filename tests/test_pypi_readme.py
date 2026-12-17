"""The README works on the PyPI project page: the release workflow pins its relative links to the tag.

PyPI resolves relative links against pypi.org, where they break, so scripts/pypi_readme.py makes
them absolute before the release is built. These tests also fail if the README links to a file
that does not exist.
"""

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
GITHUB = "https://github.com/pkanna000/cedar-parity"
RAW = "https://raw.githubusercontent.com/pkanna000/cedar-parity"


def load():
    spec = importlib.util.spec_from_file_location("pypi_readme", REPO / "scripts" / "pypi_readme.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def outside_code_blocks(text):
    kept, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            kept.append(line)
    return "\n".join(kept)


def test_every_readme_link_is_absolute_once_pinned():
    pypi_readme = load()
    before = outside_code_blocks((REPO / "README.md").read_text(encoding="utf-8"))
    after = outside_code_blocks(pypi_readme.rewrite((REPO / "README.md").read_text(encoding="utf-8"), "v9.9.9"))
    relative = [t for _, _, t in pypi_readme.LINK.findall(before) if not pypi_readme.SCHEME.match(t)]
    targets = [t for _, _, t in pypi_readme.LINK.findall(after)]
    assert len(relative) > 40  # the README links to its evidence: this test must see those links
    assert len(targets) == len(pypi_readme.LINK.findall(before))
    assert all(t.startswith(("https://", "mailto:")) for t in targets)
    assert sum(t.startswith(f"{RAW}/v9.9.9/docs/charts/") for t in targets) == 2


def test_files_folders_images_anchors_and_absolute_links():
    out = load().rewrite(
        "[m](METHODOLOGY.md#threats-to-validity) [d](results/published/) [e](./SECURITY.md) "
        "[n](results/published/2026-12-10-ergo-bedrock/#notes) "
        "![chart](docs/charts/parity-by-suite.svg) [a](#limitations) [w](https://example.com/x)\n",
        "v1.2.3",
    )
    assert f"[m]({GITHUB}/blob/v1.2.3/METHODOLOGY.md#threats-to-validity)" in out
    assert f"[d]({GITHUB}/tree/v1.2.3/results/published)" in out
    assert f"[e]({GITHUB}/blob/v1.2.3/SECURITY.md)" in out
    assert f"[n]({GITHUB}/tree/v1.2.3/results/published/2026-12-10-ergo-bedrock#notes)" in out
    assert f"![chart]({RAW}/v1.2.3/docs/charts/parity-by-suite.svg)" in out
    assert f"[a]({GITHUB}/blob/v1.2.3/README.md#limitations)" in out
    assert "[w](https://example.com/x)" in out


def test_a_link_to_a_missing_file_stops_the_release():
    with pytest.raises(FileNotFoundError, match="no/such/file.md"):
        load().rewrite("[x](no/such/file.md)\n", "v1.2.3")


def test_code_blocks_are_left_alone():
    text = "```bash\necho '[x](no/such/file.md)'\n```\n"
    assert load().rewrite(text, "v1.2.3") == text


def test_it_only_takes_a_release_tag():
    pypi_readme = load()
    with pytest.raises(SystemExit):
        pypi_readme.main(["pypi_readme.py", "main"])
    with pytest.raises(SystemExit):
        pypi_readme.main(["pypi_readme.py"])
