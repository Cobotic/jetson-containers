#!/usr/bin/env python3
"""
Create a nested directory tree for local Docker images.

Each image becomes a directory, and child images are nested under their parent.
The tree is written under /tmp by default.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional


def run(cmd: List[str]) -> str:
    result = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return result.stdout


def sanitize(name: str) -> str:
    name = name.strip()
    if not name:
        return "untagged"
    # Keep names readable but filesystem-safe
    name = name.replace("/", "__")
    name = name.replace(":", "__")
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
    return name[:180]


def primary_label(repo_tags: Optional[List[str]], image_id: str) -> str:
    if repo_tags:
        # Prefer non-<none> tags when available
        for tag in repo_tags:
            if "<none>" not in tag:
                return tag
        return "untagged"
    return "untagged"


def inspect_images() -> List[Dict]:
    # Use -a so untagged/dangling/intermediate images are included.
    ids_raw = run(["docker", "image", "ls", "-a", "--no-trunc", "--quiet"])
    ids = sorted(set([line.strip() for line in ids_raw.splitlines() if line.strip()]))
    if not ids:
        return []
    data = run(["docker", "image", "inspect", *ids])
    return json.loads(data)


def build_tree(images: List[Dict], output_dir: Path, dry_run: bool = False) -> int:
    by_id: Dict[str, Dict] = {img["Id"]: img for img in images}
    children: Dict[str, List[str]] = defaultdict(list)
    roots: List[str] = []
    orphans: List[str] = []

    for img in images:
        img_id = img["Id"]
        parent = img.get("Parent") or ""
        if not parent:
            roots.append(img_id)
        elif parent in by_id:
            children[parent].append(img_id)
        else:
            # Parent exists but isn't local; keep these out of top-level roots.
            orphans.append(img_id)

    seen_names: Dict[str, int] = defaultdict(int)

    def unique_dir_name(label: str) -> str:
        base = sanitize(label)
        seen_names[base] += 1
        if seen_names[base] == 1:
            return base
        return f"{base}__{seen_names[base]}"

    created_count = 0

    def walk(image_id: str, parent_path: Path) -> None:
        nonlocal created_count
        img = by_id[image_id]
        label = primary_label(img.get("RepoTags"), image_id)
        dirname = unique_dir_name(label)
        node_path = parent_path / dirname

        if not dry_run:
            node_path.mkdir(parents=True, exist_ok=True)
        created_count += 1

        for child_id in sorted(children.get(image_id, [])):
            walk(child_id, node_path)

    for root_id in sorted(roots):
        walk(root_id, output_dir)

    if orphans:
        orphan_root = output_dir / "_orphans"
        if not dry_run:
            orphan_root.mkdir(parents=True, exist_ok=True)
        for orphan_id in sorted(orphans):
            walk(orphan_id, orphan_root)

    return created_count


def main() -> int:
    timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    parser = argparse.ArgumentParser(
        description="Create a nested directory tree of local Docker images under /tmp."
    )
    parser.add_argument(
        "-o",
        "--output",
        default=f"/tmp/docker-image-tree-{timestamp}",
        help="Output directory (default: /tmp/docker-image-tree-<timestamp>)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Delete output directory first if it already exists.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show summary only; do not create directories.",
    )
    args = parser.parse_args()

    out = Path(args.output).resolve()
    if out.exists():
        if args.overwrite:
            shutil.rmtree(out)
        elif not args.dry_run:
            print(f"error: output path already exists: {out}", file=sys.stderr)
            print("use --overwrite or choose a different --output path", file=sys.stderr)
            return 2

    try:
        images = inspect_images()
    except FileNotFoundError:
        print("error: docker command not found", file=sys.stderr)
        return 127
    except subprocess.CalledProcessError as e:
        stderr = (e.stderr or "").strip()
        print(f"error: failed to query docker images: {stderr}", file=sys.stderr)
        return e.returncode or 1

    if not images:
        print("No local docker images found.")
        return 0

    if not args.dry_run:
        out.mkdir(parents=True, exist_ok=True)

    count = build_tree(images, out, dry_run=args.dry_run)
    mode = "Dry-run" if args.dry_run else "Created"
    print(f"{mode} tree for {count} images")
    print(f"Output: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
