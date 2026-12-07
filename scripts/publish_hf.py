"""Publish Watchman Benchmark datasets & verified results to Hugging Face Hub.

Prerequisites:
    pip install -U huggingface_hub
    hf auth login

Usage:
    python scripts/publish_hf.py --repo-id incordai/watchman-benchmarks
"""

from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload watchman-benchmarks datasets to Hugging Face Hub")
    parser.add_argument("--repo-id", default="incordai/watchman-benchmarks")
    parser.add_argument("--private", action="store_true")
    args = parser.parse_args()

    try:
        from huggingface_hub import HfApi  # type: ignore
    except ImportError as exc:
        raise SystemExit("Install huggingface_hub first: pip install -U huggingface_hub") from exc

    api = HfApi()
    api.create_repo(repo_id=args.repo_id, repo_type="dataset", private=args.private, exist_ok=True)
    api.upload_file(
        path_or_fileobj=str(ROOT / "huggingface" / "README.md"),
        path_in_repo="README.md",
        repo_id=args.repo_id,
        repo_type="dataset",
    )
    api.upload_folder(
        folder_path=str(ROOT / "datasets"),
        path_in_repo="datasets",
        repo_id=args.repo_id,
        repo_type="dataset",
    )
    api.upload_folder(
        folder_path=str(ROOT / "results"),
        path_in_repo="results",
        repo_id=args.repo_id,
        repo_type="dataset",
    )
    print(f"Published dataset to https://huggingface.co/datasets/{args.repo_id}")


if __name__ == "__main__":
    main()
