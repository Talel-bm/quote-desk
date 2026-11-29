"""Stage exactly what the Hugging Face Space gets, then upload it with the `hf` tool.

    uv run python -m quote_desk.deploy.space --stage <new folder>
    uvx --from huggingface_hub hf upload TBM99/quote-desk <folder> . --repo-type space

What is uploaded is an explicit ALLOW-LIST (never .env, generated data or caches); the
Space builds the image from the Dockerfile and generates the synthetic data itself.
The Space's README is the repo README with Hugging Face's header in front, so GitHub
shows the README without it. (Pattern from the author's CoverageCheck project.)
"""

import argparse
import shutil
import subprocess
from pathlib import Path

from quote_desk import config

SPACE_PORT = 7860  # Hugging Face's default app_port; the Dockerfile's PORT matches

UPLOAD = (
    "Dockerfile",
    ".dockerignore",
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    "src/quote_desk/**/*.py",
    "src/quote_desk/**/*.sql",
    "src/quote_desk/py.typed",
    "data/raw/*",
    "policy/*.yaml",
    "docs/policy/*.md",
    "evals/*.yaml",
    "evals/results/*.json",
    "web/package.json",
    "web/package-lock.json",
    "web/index.html",
    "web/components.json",
    "web/vite.config.ts",
    "web/tsconfig*.json",
    "web/src/**/*",
    "web/public/**/*",
)
NEVER = ("__pycache__", ".env", "node_modules", "generated")

HEADER = """---
title: QuoteDesk
emoji: 📄
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: {port}
pinned: false
short_description: AI quote desk for a fictional electrical maker
---

"""


def files_to_upload(root: Path) -> list[str]:
    """Every file the Space gets (besides its README), as sorted POSIX paths."""
    found = set()
    for pattern in UPLOAD:
        for path in root.glob(pattern):
            relative = path.relative_to(root)
            if path.is_file() and not any(n in part for part in relative.parts for n in NEVER):
                found.add(relative.as_posix())
    return sorted(found)


def space_readme(readme: str, port: int = SPACE_PORT) -> str:
    return HEADER.format(port=port) + readme


def clean_tree(root: Path) -> str:
    """The commit being deployed; refuses uncommitted changes so the Space runs git code."""
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, check=True
    ).stdout
    if status.strip():
        raise SystemExit("the working tree has uncommitted changes: commit them first")
    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def stage(root: Path, dest: Path, commit: str = "uncommitted") -> list[str]:
    """Copy exactly what would be uploaded (and the Space README) into a new folder."""
    dest.mkdir(parents=True)
    files = files_to_upload(root)
    for name in files:
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, dest / name)
    readme = space_readme((root / "README.md").read_text(encoding="utf-8"))
    (dest / "README.md").write_bytes(readme.encode("utf-8"))
    (dest / "VERSION").write_text(commit, encoding="utf-8")  # no git inside the image
    return [*files, "README.md", "VERSION"]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--stage", type=Path, required=True, help="a new folder to fill")
    parser.add_argument("--allow-dirty", action="store_true", help="skip the git check")
    args = parser.parse_args(argv)
    commit = "uncommitted" if args.allow_dirty else clean_tree(config.ROOT)
    files = stage(config.ROOT, args.stage, commit)
    size = sum((args.stage / f).stat().st_size for f in files)
    print(f"staged {len(files)} files ({size / 1e6:.1f} MB) from {commit} into {args.stage}")


if __name__ == "__main__":
    main()
