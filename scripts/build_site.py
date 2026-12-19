"""
Assemble the showcase site into one directory, ready to serve or deploy.

    scripts/build_wasm.sh                        # C++ order book -> site/assets/wasm/
    python -m scripts.paper_site                 # paper-trading data -> site/data/paper.json
    python -m scripts.build_site                 # writes _site/
    python -m http.server -d _site 8000          # preview at localhost:8000

Copies site/ (without its tests) and the files the site shares with the rest
of the repository, so each exists in one place only. The CI workflow runs the
same script and deploys its output to GitHub Pages.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"

# Repository files the site serves, mapped to their path inside the site.
SHARED = {
    ROOT / "docs" / "architecture.svg": Path("assets") / "architecture.svg",
}

REQUIRED = ["index.html", "assets/site.css", "assets/js/app.js",
            "data/strategy.json", "data/engine.json", "data/engineering.json", "data/sweep.json",
            "data/attribution.json", "data/itch.json",
            # Built from the paper-ledger branch by scripts/paper_site.py, not committed.
            "data/paper.json",
            # Built by scripts/build_wasm.sh, not committed.
            "assets/wasm/orderbook.mjs", "assets/wasm/orderbook.wasm"]


def build(out: Path) -> None:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(SITE, out, ignore=shutil.ignore_patterns("tests", "package.json", ".DS_Store"))
    for src, rel in SHARED.items():
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    missing = [p for p in REQUIRED if not (out / p).exists()]
    if missing:
        hint = " (run scripts/build_wasm.sh first)" if any("wasm" in p for p in missing) else ""
        if "data/paper.json" in missing:
            hint += " (run python -m scripts.paper_site first)"
        raise SystemExit(f"site build is missing: {', '.join(missing)}{hint}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "_site")
    args = parser.parse_args()
    build(args.out)
    n = sum(1 for p in args.out.rglob("*") if p.is_file())
    print(f"built {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out} ({n} files)")


if __name__ == "__main__":
    main()
